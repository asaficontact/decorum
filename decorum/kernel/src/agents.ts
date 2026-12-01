// Agents: pi sessions created with the kernel's extension (the tool-call hook), the handle the kernel keeps for each,
// their usage and compaction accounting, one prompt run, and the worker counts the loops and limits read
// (02-architecture.md section 2; moved from runtime.ts unchanged).

import { join } from "node:path";
import type { Model } from "@earendil-works/pi-ai";
import type { JsonValue } from "./api.ts";
import { createAgentSession, DefaultResourceLoader, SessionManager, SettingsManager } from "@earendil-works/pi-coding-agent";
import type { AgentSession, ToolDefinition } from "@earendil-works/pi-coding-agent";
import { AGENT_TOOLS_DEFAULT, LAST_TEXT_MAX_CHARS, MODEL_RETRIES_MAX, PI_AGENT_DIR, SESSIONS_DIR } from "./constants.ts";
import { reclaimSteers } from "./delivery.ts";
import type { ForumEvent } from "./forum.ts";
import { actorOf, recordToolCall, recordToolResult, toolPaths } from "./hooks.ts";
import { checkBudget, state, stop } from "./limits.ts";
import { checkLayerShare, repoPathPattern } from "./modes/evomas.ts";
import { errorText, log } from "./trace.ts";
import type { ForumRuntime, ThinkingLevel } from "./trial.ts";
import { isEvomas } from "./trial.ts";

export interface Usage {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
	costUsd: number;
	llmCalls: number;
	compactions: number;
}

/** authority and worker in the forum; worker, creator, reviewer, reviser and aggregator in EvoMAS's systems. */
export type AgentRole = string;

export interface AgentHandle {
	name: string;
	role: AgentRole;
	session: AgentSession;
	model: string;
	thinking: ThinkingLevel;
	cwd: string;
	branch?: string;
	running: boolean;
	waiting: ((events: ForumEvent[]) => void) | null;
	inbox: ForumEvent[];
	finished: boolean;
	loop: Promise<void> | null;
	nudges: number;
	usage: Usage;
	errors: string[];
	lastText: string;
	/** The whole text of the last assistant message that had text: an aggregator's answer. */
	answer: string;
	/** EvoMAS's systems: stopped mid-turn because its layer's share was spent (its answer may be cut short). */
	cutShort: boolean;
	/** Forum messages handed to pi's steering queue in the current run, so any pi never delivered can be put back. */
	steered: Array<{ text: string; events: ForumEvent[] }>;
}

export async function createAgent(rt: ForumRuntime, spec: {
	name: string;
	role: AgentRole;
	cwd: string;
	branch?: string;
	model: Model<any>;
	thinking: ThinkingLevel;
	appendPrompt: string;
	customTools: (name: string) => ToolDefinition[];
	/** pi's built-in tools for this agent; default all of read, bash, edit, write, grep, find, ls. */
	tools?: readonly string[];
	/** A worktree's entries linked from the checkout (node_modules, .venv): paths into them are not the shared checkout. */
	linked?: string[];
}): Promise<AgentHandle> {
	const agentDir = join(rt.o.workDir, PI_AGENT_DIR);
	const runtime = rt;
	const loader = new DefaultResourceLoader({
		cwd: spec.cwd,
		agentDir,
		noSkills: true,
		noPromptTemplates: true,
		noThemes: true,
		appendSystemPrompt: spec.appendPrompt ? [spec.appendPrompt] : [],
		extensionFactories: [
			{
				name: "decorum-rulebook",
				factory: (pi) => {
					pi.on("tool_call", async (event) => {
						if (runtime.stopped) return { block: true, reason: `The trial is stopping: ${runtime.stopReason}`, terminate: true };
						const d = checkBudget(runtime.rulebook, state(runtime));
						if (!d.ok) {
							stop(runtime, d.rule, d.reason, spec.name, event.toolName);
							return { block: true, reason: d.reason, terminate: true };
						}
						if (isEvomas(runtime.o.mode) && spec.role !== "authority") {
							if (checkLayerShare(runtime)) return { block: true, reason: `Stopped: ${runtime.layer?.stopped}`, terminate: true };
							// a coding agent works only in its own copy: the shared checkout is where the other agents and the grader are
							if (spec.branch && repoPathPattern(runtime.o.repo, spec.linked).test(JSON.stringify(event.input ?? {}))) {
								const reason = `${runtime.o.repo} is the shared checkout, which coding agents may not use. Your own copy of the repository is ${spec.cwd}: read, change and test the code there.`;
								runtime.legacy!.refusal(spec.name, event.toolName, "evomas.own_copy", reason);
								return { block: true, reason };
							}
						}
						// forum mode: every agent's tool call is put to the rules (tool.call, H-17); the other modes raise no hooks
						if (runtime.o.mode === "forum") {
							const { paths, mutating } = toolPaths(event.toolName, event.input, spec.cwd);
							const input = (event.input ?? {}) as { [key: string]: JsonValue };
							const o = runtime.raise("tool.call", { actor: actorOf(spec.name), thread: null, task: null, tool: event.toolName, input, paths, mutating }, { agent: spec.name, tool: event.toolName });
							if (o.effect === "refuse") return { block: true, reason: o.reason! };
							const command = event.toolName === "bash" && typeof (input as { command?: unknown }).command === "string" ? (input.command as string).slice(0, 200) : "";
							recordToolCall(runtime, spec.name, event.toolCallId, { seq: o.event.seq, at: o.event.at, tool: event.toolName, paths, mutating, is_error: false, exit_code: null, task: null, command });
						}
						return undefined;
					});
				},
			},
		],
	});
	await loader.reload();
	const customTools = spec.customTools(spec.name);
	const { session } = await createAgentSession({
		cwd: spec.cwd,
		agentDir,
		model: spec.model,
		thinkingLevel: spec.thinking,
		modelRuntime: rt.o.modelRuntime,
		resourceLoader: loader,
		tools: [...(spec.tools ?? AGENT_TOOLS_DEFAULT), ...customTools.map((t) => t.name)],
		customTools,
		sessionManager: SessionManager.create(spec.cwd, join(rt.o.outDir, SESSIONS_DIR, spec.name)),
		settingsManager: SettingsManager.inMemory({ compaction: { enabled: true }, retry: { enabled: true, maxRetries: MODEL_RETRIES_MAX } }),
	});
	const handle: AgentHandle = {
		name: spec.name,
		role: spec.role,
		session,
		model: modelId(spec.model),
		thinking: spec.thinking,
		cwd: spec.cwd,
		branch: spec.branch,
		running: false,
		waiting: null,
		inbox: [],
		finished: false,
		loop: null,
		nudges: 0,
		usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, costUsd: 0, llmCalls: 0, compactions: 0 },
		errors: [],
		lastText: "",
		answer: "",
		cutShort: false,
		steered: [],
	};
	session.subscribe((ev) => {
		if (ev.type === "tool_execution_end") {
			if (rt.o.mode === "forum") recordToolResult(rt, ev.toolCallId, ev.isError, ev.result);
			return;
		}
		if (ev.type === "compaction_end") {
			// Compaction is an LLM call too, and on a large context an expensive one.
			const cu = ev.result?.usage;
			if (cu) {
				handle.usage.input += cu.input ?? 0;
				handle.usage.output += cu.output ?? 0;
				handle.usage.cacheRead += cu.cacheRead ?? 0;
				handle.usage.cacheWrite += cu.cacheWrite ?? 0;
				handle.usage.costUsd += cu.cost?.total || costFromTable(spec.model, cu);
				handle.usage.llmCalls++;
				handle.usage.compactions++;
			}
			const d = checkBudget(rt.rulebook, state(rt));
			if (!d.ok) stop(rt, d.rule, d.reason);
			return;
		}
		if (ev.type !== "message_end" || ev.message.role !== "assistant") return;
		const m = ev.message;
		const u = m.usage;
		if (u) {
			handle.usage.input += u.input ?? 0;
			handle.usage.output += u.output ?? 0;
			handle.usage.cacheRead += u.cacheRead ?? 0;
			handle.usage.cacheWrite += u.cacheWrite ?? 0;
			handle.usage.costUsd += u.cost?.total || costFromTable(spec.model, u);
		}
		handle.usage.llmCalls++;
		const textOut = m.content.filter((c) => c.type === "text").map((c) => (c as { text: string }).text).join("\n").trim();
		if (textOut) {
			handle.lastText = textOut.slice(0, LAST_TEXT_MAX_CHARS);
			handle.answer = textOut;
		}
		if (m.stopReason === "error" && m.errorMessage) handle.errors.push(m.errorMessage);
		const d = checkBudget(rt.rulebook, state(rt));
		if (!d.ok) stop(rt, d.rule, d.reason);
		else if (isEvomas(rt.o.mode)) checkLayerShare(rt);
	});
	rt.agents.set(spec.name, handle);
	return handle;
}

export async function runPrompt(rt: ForumRuntime, a: AgentHandle, text: string): Promise<void> {
	a.running = true;
	try {
		await a.session.prompt(text);
	} catch (e) {
		a.errors.push(errorText(e));
		log(rt, `${a.name}: prompt failed: ${errorText(e)}`);
	} finally {
		a.running = false;
		reclaimSteers(rt, a);
	}
}

export function liveWorkers(rt: ForumRuntime): number {
	let n = 0;
	for (const a of rt.agents.values()) if (a.role === "worker" && a.loop) n++;
	return n;
}

export function workerStatusLine(rt: ForumRuntime): string {
	const ws = [...rt.agents.values()].filter((a) => a.role === "worker");
	if (!ws.length) return "Workers: none.";
	return `Workers: ${ws.map((w) => `${w.name} ${w.loop ? "working" : (rt.forum.assignmentOf(w.name)?.status ?? "idle")}`).join(", ")}.`;
}

export function modelId(m: Model<any>): string {
	return `${m.provider}/${m.id}`;
}

/** Dollars from the model's price table, for a provider that reports tokens but no cost. */
function costFromTable(m: Model<any>, u: { input?: number; output?: number; cacheRead?: number; cacheWrite?: number }): number {
	const c = m.cost;
	if (!c) return 0;
	return ((u.input ?? 0) * c.input + (u.output ?? 0) * c.output + (u.cacheRead ?? 0) * c.cacheRead + (u.cacheWrite ?? 0) * c.cacheWrite) / 1e6;
}
