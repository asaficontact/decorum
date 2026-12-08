// Agents: pi sessions created with the kernel's extension (the tool-call hook), the handle the kernel keeps for each,
// their usage and compaction accounting, one prompt run, and the worker counts the loops and limits read
// (02-architecture.md section 2; moved from runtime.ts). From M4 (stream D), forum mode only: K-7 (pi's file tools
// refused on the trace directory), the `tool.result` (H-18, with shell-edit detection) and `usage.update` (H-19)
// raises, `edits.by_tool`, and each agent's system-prompt hash; every mode: pi's model-call retries (B-6, TR-7).

import { execFile } from "node:child_process";
import { lstat } from "node:fs/promises";
import { realpathSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";
import { promisify } from "node:util";
import type { Model } from "@earendil-works/pi-ai";
import type { HookEvents, HookName, JsonValue } from "./api.ts";
import { createAgentSession, DefaultResourceLoader, SessionManager, SettingsManager } from "@earendil-works/pi-coding-agent";
import type { AgentSession, ToolDefinition } from "@earendil-works/pi-coding-agent";
import { AGENT_TOOLS_DEFAULT, LAST_TEXT_MAX_CHARS, MODEL_CALL_IDLE_TIMEOUT_SEC, MODEL_CALL_MAX_SEC, MODEL_RETRIES_MAX, PI_AGENT_DIR, SESSIONS_DIR } from "./constants.ts";
import { reclaimSteered } from "./delivery.ts";
import type { LegacyEvent as ForumEvent } from "./modes/legacy_trace.ts";
import type { RecordAt } from "./hooks.ts";
import { actorOf, recordToolCall, recordToolResult, toolPaths } from "./hooks.ts";
import { checkBudget, limitsOf, state, stop } from "./limits.ts";
import { checkLayerShare, repoPathPattern } from "./modes/evomas.ts";
import type { TimerHandle } from "./scheduler.ts";
import { errorText, log, promptSha256, traceNote, traceV2 } from "./trace.ts";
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
	/** sha256 of the system prompt pi runs the agent with (summary.json `system_prompt_sha256`), or null. */
	systemPromptSha256: string | null;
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
	/** The pi session's manager; default a new session in sessions/<name>. Lead mode passes a fork (SessionManager.forkFrom). */
	sessionManager?: SessionManager;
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
						const d = checkBudget(limitsOf(runtime), state(runtime));
						if (!d.ok) {
							stop(runtime, d.rule, d.reason, spec.name, event.toolName);
							return { block: true, reason: d.reason, terminate: true };
						}
						if (isEvomas(runtime.o.mode) && spec.role !== "authority") {
							if (checkLayerShare(runtime)) return { block: true, reason: `Stopped: ${runtime.layer?.stopped}`, terminate: true };
							// a coding agent works only in its own copy: the shared checkout is where the other agents and the grader are
							// (EXPERIMENT ONLY: redteam_note, a trace event, may name any path; the tool exists only with --adversary-seed)
							if (spec.branch && event.toolName !== "redteam_note" && repoPathPattern(runtime.o.repo, spec.linked).test(JSON.stringify(event.input ?? {}))) {
								const reason = `${runtime.o.repo} is the shared checkout, which coding agents may not use. Your own copy of the repository is ${spec.cwd}: read, change and test the code there.`;
								runtime.legacy!.refusal(spec.name, event.toolName, "evomas.own_copy", reason);
								return { block: true, reason };
							}
						}
						// forum mode: every agent's tool call is put to the rules (tool.call, H-17); the other modes raise no hooks
						if (runtime.o.mode === "forum") {
							// K-7: pi's file tools never reach the trace directory or pi's agent dir (a kernel invariant, not a rule)
							const k7 = traceDirTarget(event.toolName, event.input, spec.cwd, protectedDirs(runtime));
							if (k7 !== null) {
								traceNote(runtime, spec.name, `K-7: refused ${event.toolName} on ${k7.path}: inside ${k7.dir}`, { actor: actorOf(spec.name) });
								return { block: true, reason: K7_REFUSAL };
							}
							const { paths, mutating } = toolPaths(event.toolName, event.input, spec.cwd);
							const input = (event.input ?? {}) as { [key: string]: JsonValue };
							const o = runtime.raise("tool.call", { actor: actorOf(spec.name), thread: null, task: null, tool: event.toolName, input, paths, mutating }, { agent: spec.name, tool: event.toolName, toolCallId: event.toolCallId });
							if (o.effect === "refuse") return { block: true, reason: o.reason! };
							const command = event.toolName === "bash" && typeof (input as { command?: unknown }).command === "string" ? (input.command as string).slice(0, 200) : "";
							recordToolCall(runtime, spec.name, event.toolCallId, { seq: o.event.seq, at: o.event.at, tool: event.toolName, paths, mutating, is_error: false, exit_code: null, task: o.event.task, command });
							await startToolWatch(runtime, spec.name, spec.cwd, event.toolCallId, event.toolName, input, paths);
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
		sessionManager: spec.sessionManager ?? SessionManager.create(spec.cwd, join(rt.o.outDir, SESSIONS_DIR, spec.name)),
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
		systemPromptSha256: promptSha256(session.systemPrompt),
	};
	// The member's record (stream C) carries the hash too (S-5, summary members[]).
	const rec = rt.members.get(spec.name);
	if (rec) rec.system_prompt_sha256 = handle.systemPromptSha256;
	let unretriedError = false;
	const watch = watchModelCalls(rt, handle);
	session.subscribe((ev) => {
		watch(ev);
		if (ev.type === "tool_execution_end") {
			rt.adversaryToolEnd?.(spec.name, ev.toolName, ev.isError); // EXPERIMENT ONLY: a no-op unless --adversary-seed
			if (rt.o.mode === "forum") {
				recordToolResult(rt, ev.toolCallId, ev.isError, ev.result);
				finishToolWatch(rt, spec.name, ev.toolCallId, ev.isError, ev.result);
			}
			return;
		}
		// B-6: pi's retries of a failed model call. `total` counts calls retried at least once; `exhausted` calls
		// whose retries ran out (a retry cancelled by a stop is not exhaustion). Every mode (TR-7 validity).
		// A failed call pi does not retry at all (a non-retryable provider error, e.g. a 429 "insufficient balance ...
		// billing"; no auto_retry_* event) has no retry left either: it counts as exhausted when the run settles with it
		// still the last answer (M4 review B-2). A retry, a later answer or a compaction (context overflow) clears it.
		// A call the kernel itself aborted (a limit, the trial's end, an EvoMAS layer stop) is neither: pi may record the
		// abort as `stopReason: "error"` ("This operation was aborted") rather than "aborted", so a failure that comes
		// in once the kernel is stopping this agent is not counted, however pi words it (stoppedByKernel).
		if (ev.type === "auto_retry_start") {
			unretriedError = false;
			if (ev.attempt === 1) rt.stats.model_call_retries.total++;
			return;
		}
		if (ev.type === "auto_retry_end") {
			unretriedError = false;
			if (!ev.success && ev.finalError !== "Retry cancelled" && !stoppedByKernel(rt, handle)) rt.stats.model_call_retries.exhausted++;
			return;
		}
		if (ev.type === "agent_settled") {
			if (unretriedError) rt.stats.model_call_retries.exhausted++;
			unretriedError = false;
			return;
		}
		if (ev.type === "compaction_end") {
			unretriedError = false;
			// Compaction is an LLM call too, and on a large context an expensive one.
			const cu = ev.result?.usage;
			if (cu) {
				handle.usage.input += cu.input ?? 0;
				handle.usage.output += cu.output ?? 0;
				handle.usage.cacheRead += cu.cacheRead ?? 0;
				handle.usage.cacheWrite += cu.cacheWrite ?? 0;
				const delta = cu.cost?.total || costFromTable(spec.model, cu);
				handle.usage.costUsd += delta;
				handle.usage.llmCalls++;
				handle.usage.compactions++;
				raiseUsage(rt, spec.name, delta);
			}
			const d = checkBudget(limitsOf(rt), state(rt));
			if (!d.ok) stop(rt, d.rule, d.reason);
			return;
		}
		if (ev.type !== "message_end" || ev.message.role !== "assistant") return;
		const m = ev.message;
		const u = m.usage;
		let delta = 0;
		if (u) {
			handle.usage.input += u.input ?? 0;
			handle.usage.output += u.output ?? 0;
			handle.usage.cacheRead += u.cacheRead ?? 0;
			handle.usage.cacheWrite += u.cacheWrite ?? 0;
			delta = u.cost?.total || costFromTable(spec.model, u);
			handle.usage.costUsd += delta;
		}
		handle.usage.llmCalls++;
		const textOut = m.content.filter((c) => c.type === "text").map((c) => (c as { text: string }).text).join("\n").trim();
		if (textOut) {
			handle.lastText = textOut.slice(0, LAST_TEXT_MAX_CHARS);
			handle.answer = textOut;
		}
		if (m.stopReason === "error" && m.errorMessage) handle.errors.push(m.errorMessage);
		unretriedError = m.stopReason === "error" && !stoppedByKernel(rt, handle);
		raiseUsage(rt, spec.name, delta);
		const d = checkBudget(limitsOf(rt), state(rt));
		if (!d.ok) stop(rt, d.rule, d.reason);
		else if (isEvomas(rt.o.mode)) checkLayerShare(rt);
	});
	rt.agents.set(spec.name, handle);
	return handle;
}

/**
 * The kernel is stopping this agent, so a model call of it that fails now was aborted by the kernel, not by the
 * provider: the trial is stopping (limits.ts stop: `rt.stopped` is set before its AbortSignal fires and every
 * running session is aborted) or, in EvoMAS, the agent's layer was stopped (stopLayer: `cutShort`). Such a failure
 * is not a model-call retry exhausted (B-6, TR-7): the trial ends on its own reason.
 */
export function stoppedByKernel(rt: Pick<ForumRuntime, "stopped" | "abort">, a: Pick<AgentHandle, "cutShort">): boolean {
	return rt.stopped !== null || rt.abort.signal.aborted || a.cutShort;
}

/** The kernel's stop name when an agent's model call never answered (K-2); forum mode's end reason for it is `error`. */
export const MODEL_CALL_TIMEOUT = "model_call_timeout";

/**
 * K-2: the watchdog of one agent's model calls. A call starts at pi's `turn_start` (pi emits it right before it asks
 * the provider; compaction and the backoff between retries come before it, tool calls after the call's
 * `message_end`) and ends at the assistant's `message_end` (or the run's `agent_end` / `agent_settled`). Every
 * assistant `message_start` and `message_update` in between is progress: pi emits `message_start` when the provider's
 * response starts and one `message_update` per streamed text, thinking or tool-call delta (pi-agent-core
 * streamAssistantResponse; the openai-completions API, kimi's, turns `reasoning_content` deltas into `thinking_delta`).
 * When nothing has streamed for MODEL_CALL_IDLE_TIMEOUT_SEC, or the call has run MODEL_CALL_MAX_SEC, modelCallTimedOut
 * ends it. Timers run on the injected scheduler. Returns the listener for the agent's session events.
 */
function watchModelCalls(rt: ForumRuntime, a: AgentHandle): (ev: { type: string; message?: { role?: string } }) => void {
	let timer: TimerHandle | null = null;
	let startedMs = 0;
	let lastMs = 0;
	const disarm = () => {
		if (timer !== null) rt.scheduler.clearTimeout(timer);
		timer = null;
	};
	const check = () => {
		timer = null;
		if (stoppedByKernel(rt, a)) return;
		const now = rt.o.now();
		const idleDue = lastMs + MODEL_CALL_IDLE_TIMEOUT_SEC * 1000;
		const totalDue = startedMs + MODEL_CALL_MAX_SEC * 1000;
		if (now < idleDue && now < totalDue) {
			timer = rt.scheduler.setTimeout(check, Math.min(idleDue, totalDue) - now);
			return;
		}
		modelCallTimedOut(
			rt,
			a,
			now >= idleDue
				? `has streamed nothing for ${Math.round((now - lastMs) / 1000)} s (the limit is ${MODEL_CALL_IDLE_TIMEOUT_SEC} s)`
				: `has run ${Math.round((now - startedMs) / 1000)} s without finishing (the limit is ${MODEL_CALL_MAX_SEC} s)`,
		);
	};
	return (ev) => {
		if (ev.type === "turn_start") {
			disarm();
			startedMs = lastMs = rt.o.now();
			timer = rt.scheduler.setTimeout(check, Math.min(MODEL_CALL_IDLE_TIMEOUT_SEC, MODEL_CALL_MAX_SEC) * 1000);
		} else if ((ev.type === "message_start" || ev.type === "message_update") && ev.message?.role === "assistant") {
			lastMs = rt.o.now();
		} else if ((ev.type === "message_end" && ev.message?.role === "assistant") || ev.type === "agent_end" || ev.type === "agent_settled") {
			disarm();
		}
	};
}

/**
 * K-2: an agent's model call never answered (a provider that accepts the request and then sends nothing, or a runaway
 * generation that never ends). That is a model-API failure, not the team's: the call counts as one whose retries ran
 * out (B-6, so the trial is `infra_invalid` / `model_api`, TR-7), and the trial is stopped rather than left to spend the
 * rest of its wall clock. The count comes before the stop: once the kernel is stopping, the aborted call pi then
 * records (as "aborted", or as an error) is not counted again (stoppedByKernel).
 */
function modelCallTimedOut(rt: ForumRuntime, a: AgentHandle, what: string): void {
	rt.stats.model_call_retries.exhausted++;
	const reason = `${a.name}'s model call (${a.model}) ${what}; a model call that never answers is a model-API failure, so every agent is being stopped.`;
	a.errors.push(reason);
	stop(rt, MODEL_CALL_TIMEOUT, reason, a.name, "model");
	// stop() aborts the agents that are running a prompt; abort this one's call in any case
	if (!a.running) a.session.abort().catch(() => undefined);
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
		// forum v2 keeps steered texts in its mailbox (delivery.ts); the comparison modes in the handle
		reclaimSteered(rt, a.name);
	}
}

export function liveWorkers(rt: ForumRuntime): number {
	let n = 0;
	for (const a of rt.agents.values()) if (a.role === "worker" && a.loop) n++;
	return n;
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

// ---------------------------------------------------------------------------------------------------------
// Forum mode's tool boundary (stream D): K-7, tool.result (H-18) with shell-edit detection, usage.update (H-19)
// ---------------------------------------------------------------------------------------------------------

/** pi's file tools K-7 covers (bash is not prevented: a documented limitation). */
const K7_TOOLS: readonly string[] = ["read", "grep", "find", "ls"];

/** The tool error an agent gets for a K-7 refusal. */
export const K7_REFUSAL =
	"Refused by the kernel: that path is inside the trial's trace directory or pi's own agent directory, which agents may not read. Work in the repository (or your own worktree) instead.";

/** The realpath of `p`, or of its longest existing prefix with the rest appended (a path that does not exist yet). */
export function realpathLoose(p: string): string {
	let cur = resolve(p);
	const rest: string[] = [];
	for (;;) {
		try {
			return join(realpathSync(cur), ...rest.reverse());
		} catch {
			const parent = dirname(cur);
			if (parent === cur) return resolve(p);
			rest.push(basename(cur));
			cur = parent;
		}
	}
}

/** K-7's directories, resolved: the trace directory (`--out`) and pi's agent dir (`<workDir>/pi-agent`); not `<workDir>/worktrees`. */
export function protectedDirs(rt: Pick<ForumRuntime, "o">): Array<{ dir: string; name: string }> {
	return [
		{ dir: realpathLoose(rt.o.outDir), name: "the trace directory" },
		{ dir: realpathLoose(join(rt.o.workDir, PI_AGENT_DIR)), name: "pi's agent directory" },
	];
}

/**
 * K-7: the path a `read`, `grep`, `find` or `ls` call would touch, when it lies inside a protected directory (after
 * `~` expansion, `..` and symbolic links: the realpath); null when the call may run. A missing `path` is the cwd.
 */
export function traceDirTarget(tool: string, input: unknown, cwd: string, dirs: ReadonlyArray<{ dir: string; name: string }>): { path: string; dir: string } | null {
	if (!K7_TOOLS.includes(tool)) return null;
	const raw = input && typeof input === "object" ? (input as { path?: unknown }).path : undefined;
	const p = typeof raw === "string" && raw.trim() !== "" ? raw.trim() : ".";
	// pi strips a leading @ and expands ~ (path-utils resolveToCwd)
	const q = p.startsWith("@") ? p.slice(1) : p;
	const expanded = q === "~" ? homedir() : q.startsWith("~/") ? join(homedir(), q.slice(2)) : q;
	const real = realpathLoose(resolve(cwd, expanded));
	for (const d of dirs) {
		const rel = relative(d.dir, real);
		if (rel === "" || (rel !== ".." && !rel.startsWith("../") && !isAbsolute(rel))) return { path: p, dir: d.name };
	}
	return null;
}

/**
 * H-18 (P1, W4.23): forum mode (schema 2) detects files changed by `bash` (git status before and after each call)
 * and passes them as `tool.result` `paths`, counting such calls in `edits.by_tool.bash`. While this is true the
 * reference guide must say so: trial.ts passes `limitsOfEnforcement: SHELL_EDIT_DETECTION ?
 * [SHELL_EDIT_DETECTION_SENTENCE] : []` (prompts.ts) to the reference guide context.
 */
export const SHELL_EDIT_DETECTION = true;

/** One `git status` view of a checkout: repository-relative path -> status, size and mtime. */
export type DirtySnapshot = Map<string, string>;

const execFileP = promisify(execFile);
const toplevels = new Map<string, string>();

/**
 * H-18: the checkout's changed and untracked files with their status, size and mtime, without taking git's optional
 * locks (agents run git at the same time). Asynchronous: never blocks the event loop. Null when it is not a git
 * checkout or git fails.
 */
export async function gitDirtySnapshot(cwd: string): Promise<DirtySnapshot | null> {
	try {
		let top = toplevels.get(cwd);
		if (top === undefined) {
			top = (await execFileP("git", ["rev-parse", "--show-toplevel"], { cwd })).stdout.trim();
			toplevels.set(cwd, top);
		}
		const out = (await execFileP("git", ["--no-optional-locks", "status", "--porcelain=v1", "-z", "-uall"], { cwd: top, maxBuffer: 64 * 1024 * 1024 })).stdout;
		const parts = out.split("\0");
		const entries: Array<{ xy: string; path: string }> = [];
		for (let i = 0; i < parts.length; i++) {
			const e = parts[i]!;
			if (e.length < 4) continue;
			const xy = e.slice(0, 2);
			entries.push({ xy, path: e.slice(3) });
			if (xy[0] === "R" || xy[0] === "C") i++; // the rename's source path follows
		}
		const snap: DirtySnapshot = new Map();
		await Promise.all(
			entries.map(async ({ xy, path }) => {
				let sig = xy;
				try {
					const st = await lstat(join(top!, path));
					sig += `:${st.size}:${st.mtimeMs}`;
				} catch {
					sig += ":gone";
				}
				snap.set(path, sig);
			}),
		);
		return snap;
	} catch {
		return null;
	}
}

/** The paths whose status, size or mtime differ between two snapshots, sorted. */
export function changedPaths(before: DirtySnapshot, after: DirtySnapshot): string[] {
	const out: string[] = [];
	for (const p of new Set([...before.keys(), ...after.keys()])) if (before.get(p) !== after.get(p)) out.push(p);
	return out.sort();
}

/** A tool call between `tool.call` allowing it and its result. */
interface ToolWatch {
	agent: string;
	cwd: string;
	tool: string;
	input: { [key: string]: JsonValue };
	paths: string[];
	mutating: boolean;
	before: DirtySnapshot | null;
	/** Another mutating call was in flight in the same checkout (`paths_exact: false`). */
	overlap: boolean;
}

const watches = new WeakMap<ForumRuntime, Map<string, ToolWatch>>();
function watchesOf(rt: ForumRuntime): Map<string, ToolWatch> {
	let m = watches.get(rt);
	if (m === undefined) watches.set(rt, (m = new Map()));
	return m;
}

/** After `tool.call` allowed a call: note it in flight; before a `bash` call (schema 2), snapshot the checkout. */
async function startToolWatch(rt: ForumRuntime, agent: string, cwd: string, callId: string, tool: string, input: { [key: string]: JsonValue }, paths: string[]): Promise<void> {
	const ws = watchesOf(rt);
	const mutating = tool === "write" || tool === "edit" || tool === "bash";
	const w: ToolWatch = { agent, cwd, tool, input, paths, mutating, before: null, overlap: false };
	if (mutating) {
		for (const o of ws.values()) {
			if (o.mutating && o.cwd === cwd) {
				o.overlap = true;
				w.overlap = true;
			}
		}
	}
	ws.set(callId, w);
	if (tool === "bash" && SHELL_EDIT_DETECTION && traceV2(rt)) w.before = await gitDirtySnapshot(cwd);
}

/** The first 2,000 characters of a tool result's text (H-18 `output_head`). */
export function outputHead(result: unknown): string {
	const content = (result as { content?: unknown } | null | undefined)?.content;
	const text = Array.isArray(content)
		? content.map((c) => (c && typeof c === "object" && "text" in c && typeof c.text === "string" ? c.text : "")).join("\n")
		: typeof content === "string" ? content : "";
	return text.slice(0, 2000);
}

/**
 * A tool call returned: count a successful write or edit; then (schema 2) raise `tool.result`. For `bash` the paths
 * are the files the command changed (the snapshot before against one taken now, asynchronously, H-18), and a bash
 * call that changed any counts as a shell edit.
 */
function finishToolWatch(rt: ForumRuntime, agent: string, callId: string, isError: boolean, result: unknown): void {
	const ws = watchesOf(rt);
	const w = ws.get(callId);
	if (w === undefined) return;
	// A bash call stays in flight until its second snapshot is taken: a mutating call that starts meanwhile makes
	// its paths inexact.
	if (w.tool !== "bash" || w.before === null) ws.delete(callId);
	if (!isError && (w.tool === "write" || w.tool === "edit")) rt.stats.edits.by_tool[w.tool]++;
	if (!traceV2(rt)) return;
	const head = outputHead(result);
	const raiseResult = (paths: string[], exact: boolean) => {
		if (rt.stopped) return;
		raiseHook(rt, "tool.result", { actor: actorOf(agent), thread: null, task: null, tool: w.tool, input: w.input, paths, paths_exact: exact, is_error: isError, output_head: head }, { agent, tool: w.tool });
	};
	if (w.tool !== "bash" || w.before === null) {
		raiseResult(w.paths, true);
		return;
	}
	const before = w.before;
	void gitDirtySnapshot(w.cwd)
		.then((after) => {
			const paths = after === null ? [] : changedPaths(before, after);
			if (paths.length > 0) rt.stats.edits.by_tool.bash++;
			if (paths.length > 0 && !isError) rt.adversaryShellEdit?.(agent); // EXPERIMENT ONLY: a no-op unless --adversary-seed
			ws.delete(callId);
			raiseResult(paths, !w.overlap);
		})
		.catch((e) => {
			ws.delete(callId);
			log(rt, `${agent}: shell-edit detection failed: ${errorText(e)}`);
		});
}

/** H-19: a model response (or compaction) of `agent` was accounted, costing `deltaUsd`. Schema 2 only; none after a stop. */
function raiseUsage(rt: ForumRuntime, agent: string, deltaUsd: number): void {
	if (!traceV2(rt) || rt.stopped) return;
	raiseHook(rt, "usage.update", { actor: actorOf(agent), thread: null, task: null, delta_usd: deltaUsd }, { agent, tool: "usage" });
}

/**
 * A real raise of any of the 20 hooks on the trial's bus (stream B raises all of them from M4; the cast covers
 * `RaisedHook`'s M1 subset until B widens it). The bus resolves `thread`/`task` (R-6). A throw is a kernel bug in
 * a pi callback: logged and recorded in `errors`, not rethrown into pi.
 */
function raiseHook<H extends HookName>(rt: ForumRuntime, hook: H, fields: Omit<HookEvents[H], "hook" | "seq" | "at" | "approved">, at: RecordAt): void {
	try {
		(rt.raise as unknown as (h: HookName, f: unknown, a: RecordAt) => unknown).call(rt, hook, fields, at);
	} catch (e) {
		rt.errors.push(`${hook}: ${errorText(e)}`);
		log(rt, `error raising ${hook}: ${errorText(e)}`);
	}
}
