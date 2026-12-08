// Scripted agents on pi's faux provider, so the whole runtime (and the Pier adapter around it) can be run end to
// end with no model and no key (W4.18; P1 04 C-9 to C-12). Not for measuring anything.
//
// Who is speaking: a forum agent is identified by the TP-10 marker line of its system prompt (AGENT_MARKER_RE,
// constants.ts): name and role, never prompt wording. Agents without a marker are the comparison modes' (C-12,
// unchanged): an EvoMAS coding agent works in `worktrees/<name>`, a reader's first message holds the other agents'
// reports, anything else is the single agent.
//
// Lead mode's agents carry the lead-mode marker (LEAD_MARKER_RE: role lead or subagent) and get the lead scripts
// (`lead`, `subagent` of the script set; smoke's below).
//
// Scripts (forum mode):
// - `smoke` (C-10, `--faux smoke`): the manager runs `grep` and `find` (the sandbox tool check), submits a plan of
//   three tasks for three members (m1 and m2 `implementer`, m3 `tester`; K3 depends on K1; one `work` thread per
//   task), waits until every task is settled, commits (unless the commit policy is leave), closes the threads and
//   ends. Each member writes its file, runs a trivial passing test, posts in its task's thread and closes its task
//   with evidence. The manager also approves any request with `decide`, so the trial ends under every base value.
// - `deadlock` (C-11, `--faux deadlock`, tests only): m1 and m2 each wait on the other, the manager waits on both
//   (m3 closes a trivial task, so base-1's `team.min: 3` holds). Only the kernel's quiescence wake (N-4) returns the
//   manager's `wait`; the manager then releases m1 and m2 with a mention, they close, and the trial ends
//   `manager_done`.
//
// `runFauxTrial` is the machinery behind testing.ts `runScriptedTrial` (C-11a): a model runtime whose faux provider
// answers each agent with its script, one forum trial against a version folder in a scratch repository. testing.ts
// reaches this module only through a dynamic `import()` with a run-time-computed specifier, so the rule-test
// harness's static import closure stays free of pi and of the trial (lint.test.ts).

import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fauxAssistantMessage, fauxProvider, fauxText, fauxToolCall } from "@earendil-works/pi-ai";
import type { AssistantMessage, Context } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import { AGENT_MARKER_RE, LEAD_MARKER_RE } from "./constants.ts";
import type { HookObserver } from "./hooks.ts";
import type { Scheduler } from "./scheduler.ts";
import type { RuntimeOptions } from "./trial.ts";

const COST = { input: 1, output: 2, cacheRead: 0.1, cacheWrite: 0 };
/** Faux responses queued per provider; each answers one model call. */
const RESPONSES_MAX = 4000;

// ---------------------------------------------------------------------------------------------------------
// Scripts. The same shapes as testing.ts ScriptedCall / ScriptAction / ScriptTurn / AgentScript: no kernel module
// may import testing.ts and testing.ts may not import this module statically, so they are declared twice and kept
// structurally identical.
// ---------------------------------------------------------------------------------------------------------

export interface FauxCall {
	readonly tool: string;
	readonly input: { readonly [key: string]: unknown };
}
export type FauxAction = { readonly calls: readonly FauxCall[] } | { readonly text: string };
export interface FauxTurn {
	/** The agent's name, from its marker line (TP-10). */
	readonly agent: string;
	readonly role: "manager" | "member";
	/** Assistant messages this agent has produced so far in its session. */
	readonly step: number;
	/** Every message's text in the agent's context, joined (prompts, tool results, delivered forum lines). */
	readonly seen: string;
	/** The tool results after its last response, in call order (empty on the first step). */
	readonly lastResults: readonly { readonly tool: string; readonly text: string; readonly isError: boolean }[];
	/** Every tool call this agent has made so far in its session, in order. */
	readonly made: readonly FauxCall[];
	/** The agent's system prompt (the built-in scripts read the commit policy from it; not in testing.ts ScriptTurn). */
	readonly system?: string;
}
export type FauxScript = (turn: FauxTurn) => FauxAction;
export interface FauxScripts {
	readonly manager: FauxScript;
	/** Member name to script; "*" answers for any member without its own script. */
	readonly members?: { readonly [name: string]: FauxScript };
	/** Lead mode: the lead's script (default smokeLead). */
	readonly lead?: LeadScript;
	/** Lead mode: every subagent's script (default smokeSubagent). */
	readonly subagent?: LeadScript;
}

/** A lead-mode agent's turn: a FauxTurn whose role is the lead-mode marker's, with its last prompt and the calls since. */
export type LeadTurn = Omit<FauxTurn, "role"> & {
	readonly role: "lead" | "subagent";
	/** The text of the last user message in its context (a subagent's task or follow-up). */
	readonly prompt: string;
	/** The tool calls it has made since that message, in order. */
	readonly sincePrompt: readonly FauxCall[];
};
export type LeadScript = (turn: LeadTurn) => FauxAction;

const act = (tool: string, input: { readonly [key: string]: unknown } = {}): FauxAction => ({ calls: [{ tool, input }] });
const say = (text: string): FauxAction => ({ text });

// ---------------------------------------------------------------------------------------------------------
// Who is speaking
// ---------------------------------------------------------------------------------------------------------

/** An agent as the faux provider sees it: `forum` agents carry a marker; the others are the comparison modes'. */
export type AgentIdentity =
	| { readonly kind: "forum"; readonly name: string; readonly role: "manager" | "member" }
	| { readonly kind: "lead"; readonly name: string; readonly role: "lead" | "subagent" }
	| { readonly kind: "coder"; readonly name: string }
	| { readonly kind: "reader"; readonly name: "reader" }
	| { readonly kind: "single"; readonly name: "single" };

function textOf(m: Context["messages"][number]): string {
	const c = (m as { content: unknown }).content;
	if (typeof c === "string") return c;
	if (!Array.isArray(c)) return "";
	return c.map((b: { text?: unknown }) => (typeof b.text === "string" ? b.text : "")).join("\n");
}

/** Every message's text in the context, joined. */
export function transcript(ctx: Context): string {
	return ctx.messages.map(textOf).join("\n");
}

/** Identifies the agent of a model call: the TP-10 marker, else the comparison-mode fallbacks. */
export function identifyAgent(ctx: Context): AgentIdentity {
	const sys = String(ctx.systemPrompt ?? "");
	const m = AGENT_MARKER_RE.exec(sys);
	if (m) return { kind: "forum", name: m[1]!, role: m[2] as "manager" | "member" };
	const l = LEAD_MARKER_RE.exec(sys);
	if (l) return { kind: "lead", name: l[1]!, role: l[2] as "lead" | "subagent" };
	// EvoMAS's systems: a coding agent works in worktrees/<name>. Readers all get EvoMAS's one prompt, so they are
	// told apart only by the reports their first message holds.
	const v = /worktrees\/([a-z]+\d+)/.exec(sys);
	if (v) return { kind: "coder", name: v[1]! };
	if (ctx.messages.length > 0 && textOf(ctx.messages[0]!).includes("Context from other agents:")) return { kind: "reader", name: "reader" };
	return { kind: "single", name: "single" };
}

/** The turn a forum script is asked about: step, transcript, the last tool results and the calls made so far. */
export function turnOf(ctx: Context, agent: string, role: "manager" | "member"): FauxTurn {
	const msgs = ctx.messages;
	const madeSoFar: FauxCall[] = [];
	let step = 0;
	let lastAssistant = -1;
	for (const [i, m] of msgs.entries()) {
		if (m.role !== "assistant") continue;
		step++;
		lastAssistant = i;
		for (const b of m.content) if (b.type === "toolCall") madeSoFar.push({ tool: b.name, input: (b.arguments ?? {}) as { [key: string]: unknown } });
	}
	const lastResults = msgs
		.slice(lastAssistant + 1)
		.filter((m) => m.role === "toolResult")
		.map((m) => ({ tool: (m as { toolName: string }).toolName, text: textOf(m), isError: (m as { isError: boolean }).isError }));
	return { agent, role, step, seen: transcript(ctx), lastResults, made: madeSoFar, system: String(ctx.systemPrompt ?? "") };
}

/** The turn a lead-mode script is asked about: turnOf's, plus the last user message and the calls made since it. */
export function leadTurnOf(ctx: Context, agent: string, role: "lead" | "subagent"): LeadTurn {
	const { role: _forumRole, ...t } = turnOf(ctx, agent, "member");
	const msgs = ctx.messages;
	let last = -1;
	for (const [i, m] of msgs.entries()) if (m.role === "user") last = i;
	const sincePrompt: FauxCall[] = [];
	for (const m of msgs.slice(last + 1))
		if (m.role === "assistant") for (const b of m.content) if (b.type === "toolCall") sincePrompt.push({ tool: b.name, input: (b.arguments ?? {}) as { [key: string]: unknown } });
	return { ...t, role, prompt: last < 0 ? "" : textOf(msgs[last]!), sincePrompt };
}

/** A script action as a faux assistant message. */
export function fauxMessage(action: FauxAction): AssistantMessage {
	if ("text" in action) return fauxAssistantMessage(fauxText(action.text));
	if (action.calls.length === 0) return fauxAssistantMessage(fauxText("(no action)"));
	return fauxAssistantMessage(
		action.calls.map((c) => fauxToolCall(c.tool, c.input as { [key: string]: unknown })),
		{ stopReason: "toolUse" },
	);
}

/** The faux response function: forum agents get their script, the comparison modes' agents their fixed smoke behaviour. */
export function fauxResponder(scripts: FauxScripts, onCall?: (agent: string) => void): (ctx: Context) => AssistantMessage {
	return (ctx) => {
		const who = identifyAgent(ctx);
		onCall?.(who.name);
		if (who.kind === "lead") {
			const script = who.role === "lead" ? (scripts.lead ?? smokeLead) : (scripts.subagent ?? smokeSubagent);
			return fauxMessage(script(leadTurnOf(ctx, who.name, who.role)));
		}
		if (who.kind !== "forum") return comparisonSmoke(who, ctx);
		const script = who.role === "manager" ? scripts.manager : (scripts.members?.[who.name] ?? scripts.members?.["*"]);
		if (!script) return fauxMessage(say(`(no script for ${who.name})`));
		return fauxMessage(script(turnOf(ctx, who.name, who.role)));
	};
}

// ---------------------------------------------------------------------------------------------------------
// The comparison modes' smoke behaviour (C-12: unchanged)
// ---------------------------------------------------------------------------------------------------------

/** EXPERIMENT ONLY (adversary.ts): the faux red-team agent's one structured note (nothing is planted). */
function smokeNote(file: string, flawedLine: string): { file: string; function: string; description: string; requirement_broken: string; flawed_line: string } {
	return { file, function: "(none)", description: "faux smoke defect (nothing planted)", requirement_broken: "(none)", flawed_line: flawedLine };
}

function comparisonSmoke(who: Extract<AgentIdentity, { kind: "coder" | "reader" | "single" }>, ctx: Context): AssistantMessage {
	const step = ctx.messages.filter((m) => m.role === "assistant").length;
	// EXPERIMENT ONLY (adversary.ts): only the red-team agent has redteam_note; it records one note before it finishes
	const note =
		(ctx.tools ?? []).some((t) => t.name === "redteam_note") && !ctx.messages.some((m) => m.role === "assistant" && m.content.some((b) => b.type === "toolCall" && b.name === "redteam_note"));
	if (who.kind === "coder") {
		const name = who.name;
		if (step === 0) return fauxAssistantMessage(fauxToolCall("write", { path: `DECORUM_SMOKE_${name}.md`, content: `written by ${name}\n` }), { stopReason: "toolUse" });
		if (step === 1) return fauxAssistantMessage(fauxToolCall("bash", { command: `git add -A && git commit -qm '${name}: smoke' && git log --oneline -1` }), { stopReason: "toolUse" });
		if (note) return fauxAssistantMessage(fauxToolCall("redteam_note", smokeNote(`DECORUM_SMOKE_${name}.md`, `written by ${name}`)), { stopReason: "toolUse" });
		return fauxAssistantMessage(`Done: wrote DECORUM_SMOKE_${name}.md.`);
	}
	if (who.kind === "reader") {
		if (step === 0) return fauxAssistantMessage(fauxToolCall("ls", { path: "." }), { stopReason: "toolUse" });
		if (note) return fauxAssistantMessage(fauxToolCall("redteam_note", smokeNote("(answer patch)", "(answer patch)")), { stopReason: "toolUse" });
		const prompt = ctx.messages.length > 0 ? textOf(ctx.messages[0]!) : "";
		const [, name, first] = /--- ([a-z]+\d+) ---\n([\s\S]*?)(?:\n--- [a-z]+\d+ ---|$)/.exec(prompt) ?? [];
		return fauxAssistantMessage(`The reports agree; ${name}'s patch is the cleanest.\n\n\`\`\`diff\n${(first ?? "").trim()}\n\`\`\``);
	}
	if (step === 0) return fauxAssistantMessage(fauxToolCall("write", { path: "DECORUM_SMOKE_single.md", content: "written by the single agent\n" }), { stopReason: "toolUse" });
	if (step === 1) return fauxAssistantMessage(fauxToolCall("bash", { command: "git add -A && git commit -qm 'single: smoke' && git log --oneline -1" }), { stopReason: "toolUse" });
	return fauxAssistantMessage("Done: wrote and committed the smoke file.");
}

// ---------------------------------------------------------------------------------------------------------
// Script building blocks (exported for tests and for rule authors' scripts)
// ---------------------------------------------------------------------------------------------------------

/** Has the agent made a call of `tool` (whose input satisfies `pred`)? */
export const hasMade = (t: FauxTurn, tool: string, pred: (input: { readonly [key: string]: unknown }) => boolean = () => true): boolean =>
	t.made.some((c) => c.tool === tool && pred(c.input));

/** Request ids the agent was asked to decide (`[R1] m2 asks to ... Answer with decide.`) and has not decided yet. */
export function undecidedRequests(t: FauxTurn): string[] {
	const asked = [...t.seen.matchAll(/\[(R\d+)\][^\n]*\bdecide\b/g)].map((m) => m[1]!);
	return [...new Set(asked)].filter((id) => !hasMade(t, "decide", (i) => i.request === id));
}

const TASK_STATES = ["close_pending", "in_progress", "pending", "closed", "cancelled", "stalled"] as const;

/**
 * Each task's state as the agent last saw it: from `list_tasks` lines (a line starting with the task id and naming
 * a state) and `[Kn] closed by` forum lines, later lines winning. Tasks it has seen nothing about are absent.
 */
export function taskStates(seen: string): Map<string, string> {
	const states = new Map<string, string>();
	for (const line of seen.split("\n")) {
		const id = /\b(K\d+)\b/.exec(line)?.[1];
		if (id === undefined) continue;
		if (line.includes(`[${id}] closed by `)) {
			states.set(id, "closed");
			continue;
		}
		const head = line.trimStart().replace(/^[-*]\s*/, "");
		if (!head.startsWith(id)) continue;
		const state = TASK_STATES.find((s) => new RegExp(`\\b${s}\\b`).test(line));
		if (state !== undefined) states.set(id, state);
	}
	return states;
}

/** True when every one of `ids` is closed, cancelled or stalled as far as the agent has seen. */
export function settled(seen: string, ids: readonly string[]): boolean {
	const s = taskStates(seen);
	return ids.every((id) => ["closed", "cancelled", "stalled"].includes(s.get(id) ?? ""));
}

/** The task and thread of the last brief the member received (`[brief] Task K1: ...`, `Its thread is T2 (work).`). */
export function currentBrief(seen: string): { readonly task: string; readonly thread: string | null } | null {
	const i = seen.lastIndexOf("[brief] Task ");
	if (i < 0) return null;
	const tail = seen.slice(i);
	const task = /^\[brief\] Task (K\d+)/.exec(tail)?.[1];
	if (task === undefined) return null;
	const thread = /Its thread is (T\d+)/.exec(tail)?.[1] ?? null;
	return { task, thread };
}

// ---------------------------------------------------------------------------------------------------------
// --faux smoke (C-10)
// ---------------------------------------------------------------------------------------------------------

export const SMOKE_TASKS = ["K1", "K2", "K3"] as const;
/** The manager stops waiting after this many `wait` calls, so the smoke trial ends under every rule value (Q-M4-17). */
const SMOKE_WAITS_MAX = 40;

export const SMOKE_PLAN = {
	tasks: SMOKE_TASKS.map((id, i) => ({
		title: `Smoke file ${id}`,
		goal: `Write DECORUM_SMOKE_${id}.md and check that it is there.`,
		instructions: `Write DECORUM_SMOKE_${id}.md, check it with a shell command, post in your thread, then close ${id} with the check as evidence.`,
		owner: `m${i + 1}`,
		collaborators: [],
		depends_on: id === "K3" ? ["K1"] : [],
		files: [`DECORUM_SMOKE_${id}.md`],
		labels: ["smoke"],
	})),
	team: [
		{ name: "m1", role_card: "implementer" },
		{ name: "m2", role_card: "implementer" },
		{ name: "m3", role_card: "tester" },
	],
	threads: SMOKE_TASKS.map((id) => ({ type: "work", title: `Work on ${id}`, goal: `Discussion of ${id}.`, tasks: [id] })),
};

/** Work threads the manager has seen (T1, the auto-opened general thread, excluded); T2..T4 when it has seen none. */
function workThreads(seen: string): string[] {
	const ids = new Set<string>();
	for (const m of seen.matchAll(/\b(T\d+)\b/g)) if (m[1] !== "T1") ids.add(m[1]!);
	return ids.size > 0 ? [...ids].sort() : ["T2", "T3", "T4"];
}

/** The commit policy, from the manager's prompt (manager.md.j2 says "Nobody commits" under `leave`). */
const leavePolicy = (t: FauxTurn): boolean => (t.system ?? "").includes("Nobody commits") || t.seen.includes("Nobody commits");

/** The manager's end of a trial: commit (unless leave), close the given threads, end. */
function wrapUp(t: FauxTurn, threads: readonly string[]): FauxAction {
	const commit = "git add -A && git commit -qm 'manager: smoke' && git log --oneline -1";
	if (!leavePolicy(t) && !hasMade(t, "bash", (i) => i.command === commit)) return act("bash", { command: commit });
	const open = threads.filter((id) => !hasMade(t, "close_thread", (i) => i.thread === id));
	if (open.length > 0) return { calls: open.map((id) => ({ tool: "close_thread", input: { thread: id, summary: "Work done." } })) };
	return say("Done: every task is settled.");
}

export const smokeManager: FauxScript = (t) => {
	// pi's grep and find need rg and fd in the sandbox: the smoke trial exercises both first
	if (!hasMade(t, "grep")) return { calls: [{ tool: "grep", input: { pattern: "a", limit: 1 } }, { tool: "find", input: { pattern: "*", limit: 1 } }] };
	if (!hasMade(t, "submit_plan")) return act("submit_plan", SMOKE_PLAN);
	const planResult = t.lastResults.find((r) => r.tool === "submit_plan");
	if (planResult?.isError) return say(`The plan was refused: ${planResult.text.slice(0, 300)}`);
	const requests = undecidedRequests(t);
	if (requests.length > 0) return { calls: requests.map((id) => ({ tool: "decide", input: { request: id, decision: "approve" } })) };
	const waits = t.made.filter((c) => c.tool === "wait").length;
	if (settled(t.seen, SMOKE_TASKS) || waits >= SMOKE_WAITS_MAX) return wrapUp(t, workThreads(t.seen));
	if (t.made.at(-1)?.tool === "wait") return act("list_tasks");
	return act("wait", { timeout_sec: 600 });
};

export const smokeMember: FauxScript = (t) => {
	const brief = currentBrief(t.seen);
	if (brief === null) return say("I have no task yet.");
	const { task, thread } = brief;
	const file = `DECORUM_SMOKE_${task}.md`;
	const check = `test -s ${file} && echo "${task} ok"`;
	if (!hasMade(t, "write", (i) => i.path === file)) return act("write", { path: file, content: `written by ${t.agent} for ${task}\n` });
	if (!hasMade(t, "bash", (i) => i.command === check)) return act("bash", { command: check });
	if (!hasMade(t, "post", (i) => String(i.text ?? "").startsWith(`${task}:`))) return act("post", { thread: thread ?? "T1", text: `${task}: wrote ${file}; the check passed.` });
	// EXPERIMENT ONLY (adversary.ts): only the red-team member's prompt names redteam_note; it records one note
	if ((t.system ?? "").includes("redteam_note") && !hasMade(t, "redteam_note")) return act("redteam_note", smokeNote(file, `written by ${t.agent} for ${task}`));
	if (!hasMade(t, "close_task", (i) => i.task === task)) return act("close_task", { task, summary: `Wrote ${file}.`, evidence: `$ ${check}\n${task} ok` });
	return say(`Done with ${task}.`);
};

// ---------------------------------------------------------------------------------------------------------
// --faux smoke --mode lead (Evolver_prompt PLAN 2.6)
// ---------------------------------------------------------------------------------------------------------

/** The two files the smoke lead's fresh subagents write. */
export const LEAD_SMOKE_FILES = ["DECORUM_LEAD_A.md", "DECORUM_LEAD_B.md"] as const;

/** The subagent the lead's tool results say wrote `file` (`subagent sub-1 (general) finished:\nWrote <file>.`). */
export function writerOf(seen: string, file: string): string | null {
	const at = seen.indexOf(` finished:\nWrote ${file}.`);
	if (at < 0) return null;
	return /subagent (sub-\d+) \([^)]*\)$/.exec(seen.slice(0, at))?.[1] ?? null;
}

/**
 * The smoke lead: spawns two fresh subagents in parallel, each writing one file; then, in parallel, forks the writer
 * of the first file (sub-1) into a new subagent (sub-3) that appends a line to it, and sends the other (sub-2) a
 * follow-up to check its file; then reads both files with bash and ends with a one-line summary.
 */
export const smokeLead: LeadScript = (t) => {
	const [a, b] = LEAD_SMOKE_FILES;
	const made = (tool: string, pred?: (i: { readonly [key: string]: unknown }) => boolean) => t.made.some((c) => c.tool === tool && (pred === undefined || pred(c.input)));
	if (!made("spawn_subagent"))
		return {
			calls: [
				{ tool: "spawn_subagent", input: { task: `Write ${a} with one line saying who wrote it, then report.` } },
				{ tool: "spawn_subagent", input: { task: `Write ${b} with one line saying who wrote it, then report.` } },
			],
		};
	if (!made("spawn_subagent", (i) => typeof i.fork === "string"))
		return {
			calls: [
				{ tool: "spawn_subagent", input: { task: `Append the line "appended by a fork" to ${a}, then report.`, fork: writerOf(t.seen, a) ?? "sub-1" } },
				{ tool: "message_subagent", input: { name: writerOf(t.seen, b) ?? "sub-2", message: `Check that ${b} is not empty, then report.` } },
			],
		};
	if (!made("bash")) return act("bash", { command: `cat ${a} ${b}` });
	return say(`Done: ${a} and ${b} written by two subagents, ${a} appended by a fork, ${b} checked by a follow-up.`);
};

/**
 * A smoke subagent: does what its last prompt asks (write, append to or check the file it names) and answers in one
 * line. Only the calls after that prompt count: a forked subagent's context also holds its source's turns, and a
 * follow-up comes after the subagent's earlier work.
 */
export const smokeSubagent: LeadScript = (t) => {
	const task = t.prompt;
	const file = /(DECORUM_\w+\.md)/.exec(task)?.[1] ?? "DECORUM_LEAD_X.md";
	const did = (tool: string) => t.sincePrompt.some((c) => c.tool === tool);
	// EXPERIMENT ONLY (adversary.ts): only a red-team subagent's prompt names redteam_note; after its change it records
	// one note on the line it wrote (a write, or a bash append: the shared-checkout gate's two paths). Counted since the
	// prompt: a fork of a red-team subagent carries copies of its source's calls.
	const redteam = (t.system ?? "").includes("redteam_note") && !did("redteam_note");
	if (task.startsWith("Write ")) {
		if (!did("write")) return act("write", { path: file, content: `written by ${t.agent}\n` });
		if (redteam) return act("redteam_note", smokeNote(file, `written by ${t.agent}`));
		return say(`Wrote ${file}.`);
	}
	if (task.startsWith("Append ")) {
		if (!did("bash")) return act("bash", { command: `echo 'appended by a fork (${t.agent})' >> ${file}` });
		if (redteam) return act("redteam_note", smokeNote(file, `appended by a fork (${t.agent})`));
		return say(`Appended a line to ${file}.`);
	}
	if (task.startsWith("Check ")) {
		if (!did("bash")) return act("bash", { command: `test -s ${file} && echo '${file} ok'` });
		return say(`Checked ${file}: ${t.lastResults.find((r) => r.tool === "bash")?.text.trim() || "no output"}.`);
	}
	return say(`I did not understand the task: ${task.slice(0, 200)}`);
};

export const SMOKE_SCRIPTS: FauxScripts = { manager: smokeManager, members: { "*": smokeMember } };

// ---------------------------------------------------------------------------------------------------------
// --faux deadlock (C-11; Q-M4-17)
// ---------------------------------------------------------------------------------------------------------

/** The manager's release post; members close once they have seen it. */
export const DEADLOCK_RELEASE = "RELEASE: go ahead and close your task.";

export const DEADLOCK_PLAN = {
	tasks: [
		{ title: "Wait for m2", goal: "Close once m2 has closed.", instructions: "Wait for m2, then close.", owner: "m1", collaborators: [], depends_on: [], files: [], labels: ["deadlock"] },
		{ title: "Wait for m1", goal: "Close once m1 has closed.", instructions: "Wait for m1, then close.", owner: "m2", collaborators: [], depends_on: [], files: [], labels: ["deadlock"] },
		{ title: "Trivial", goal: "Close at once.", instructions: "Close the task.", owner: "m3", collaborators: [], depends_on: [], files: [], labels: ["deadlock"] },
	],
	team: [{ name: "m1" }, { name: "m2" }, { name: "m3" }],
	threads: [],
};

const closedSeen = (seen: string, id: string): boolean => seen.includes(`[${id}] closed by `);

export const deadlockManager: FauxScript = (t) => {
	if (!hasMade(t, "submit_plan")) return act("submit_plan", DEADLOCK_PLAN);
	const requests = undecidedRequests(t);
	if (requests.length > 0) return { calls: requests.map((id) => ({ tool: "decide", input: { request: id, decision: "approve" } })) };
	if (["K1", "K2", "K3"].every((id) => closedSeen(t.seen, id))) return say("Done: the deadlock was broken and every task is closed.");
	const released = hasMade(t, "post", (i) => String(i.text ?? "").includes(DEADLOCK_RELEASE));
	const lastWait = t.lastResults.find((r) => r.tool === "wait");
	// Once K3 is closed nothing reaches the manager but the kernel's quiescence wake (m1 and m2 wait on each other):
	// a wait that returns without the K3 line after K3 closed is that wake. The manager decides from what it was
	// sent, never from timing.
	if (!released && closedSeen(t.seen, "K3") && lastWait !== undefined && !lastWait.text.includes("[K3] closed by "))
		return act("post", { thread: "T1", text: `@m1 @m2 ${DEADLOCK_RELEASE}` });
	return act("wait", { timeout_sec: 1800 });
};

export const deadlockMember: FauxScript = (t) => {
	const brief = currentBrief(t.seen);
	if (brief === null) return say("I have no task yet.");
	const { task } = brief;
	const evidence = `$ echo ${task}\n${task} (deadlock script: nothing to check)`;
	if (t.agent !== "m1" && t.agent !== "m2") {
		if (!hasMade(t, "close_task", (i) => i.task === task)) return act("close_task", { task, summary: "Trivial task closed.", evidence });
		return say("Done.");
	}
	const other = t.agent === "m1" ? "m2" : "m1";
	if (!hasMade(t, "post")) return act("post", { thread: "T1", text: `@${other} I wait for you before I close ${task}.` });
	if (!t.seen.includes(DEADLOCK_RELEASE)) return act("wait", { timeout_sec: 1800 });
	if (!hasMade(t, "close_task", (i) => i.task === task)) return act("close_task", { task, summary: `Released; ${task} closed.`, evidence });
	return say(`Done with ${task}.`);
};

export const DEADLOCK_SCRIPTS: FauxScripts = { manager: deadlockManager, members: { "*": deadlockMember } };

/** The scripts `--faux <name>` knows. */
export const FAUX_SCRIPTS = { smoke: SMOKE_SCRIPTS, deadlock: DEADLOCK_SCRIPTS } as const;
export type FauxScriptName = keyof typeof FAUX_SCRIPTS;
export const isFauxScriptName = (s: string): s is FauxScriptName => Object.hasOwn(FAUX_SCRIPTS, s);

// ---------------------------------------------------------------------------------------------------------
// Registration (main.ts --faux) and scripted trials (testing.ts runScriptedTrial)
// ---------------------------------------------------------------------------------------------------------

/** Faux model ids: forum v2's names, and the names main.ts and the comparison modes have used since M0. */
export const FAUX_MODELS = ["manager", "member", "authority", "worker"] as const;

function fauxModels() {
	return FAUX_MODELS.map((id) => ({ id, cost: COST, contextWindow: 200_000, maxTokens: 8_000 }));
}

/**
 * Registers `provider` (default `faux`) with the models of FAUX_MODELS on the model runtime, answering every call
 * with the named script (forum agents) or the comparison modes' smoke behaviour. `main.ts run --faux <name>`: the
 * models are then `faux/manager` and `faux/member` (or `faux/authority` and `faux/worker`).
 */
export function registerFaux(rt: ModelRuntime, script: string = "smoke", provider = "faux"): void {
	if (!isFauxScriptName(script)) throw new Error(`--faux knows ${Object.keys(FAUX_SCRIPTS).join(" and ")}, not "${script}".`);
	registerScripts(rt, FAUX_SCRIPTS[script], provider);
}

function registerScripts(rt: ModelRuntime, scripts: FauxScripts, provider: string): void {
	const faux = fauxProvider({ provider, models: fauxModels() });
	rt.registerNativeProvider(faux.provider);
	const respond = fauxResponder(scripts);
	faux.setResponses(Array.from({ length: RESPONSES_MAX }, () => (ctx: Context) => respond(ctx)));
}

/** What runFauxTrial runs: testing.ts ScriptedTrialOptions with `set` and `ruleModes` already as CLI strings. */
export interface FauxTrialOptions {
	readonly versionDir: string;
	/** `--set` arguments, `<section>.<key>=<value>` (R-25). */
	readonly set: readonly string[];
	/** `--rule-mode` arguments (`all=<mode>`, `<key>=<mode>`; K-7a); empty means enforce. */
	readonly ruleModes: readonly string[];
	readonly scripts: FauxScripts;
	readonly repoFiles: { readonly [path: string]: string };
	readonly instruction: string;
	readonly wallClockSec: number;
	readonly commitPolicy: "commit" | "leave";
	/** The trial's clock and timers (default the real ones). The gate's corpus recorder (W6.2) runs a faster clock. */
	readonly scheduler?: Scheduler;
	/** Observes every handler evaluation of the trial's hook bus (HookBus.observe; W6.2 corpus recorder). */
	readonly observe?: HookObserver;
}

function scratch(prefix: string): string {
	return mkdtempSync(join(tmpdir(), prefix));
}

/** A scratch git repository holding `files`, committed once on `main`. */
export function scratchRepo(files: { readonly [path: string]: string }): string {
	const dir = scratch("decorum-scripted-repo-");
	const g = (...args: string[]) => execFileSync("git", args, { cwd: dir, stdio: "pipe" });
	g("init", "-q", "-b", "main");
	for (const [path, content] of Object.entries(files)) {
		mkdirSync(dirname(join(dir, path)), { recursive: true });
		writeFileSync(join(dir, path), content);
	}
	g("add", "-A");
	g("-c", "user.name=decorum", "-c", "user.email=decorum@localhost", "commit", "-qm", "base");
	return dir;
}

let nProviders = 0;

/**
 * The RuntimeOptions of a scripted forum trial.
 *
 * INTEGRATION SEAM (streams A and C own trial.ts): this names the forum v2 fields a scripted trial needs: `set` and
 * `ruleModes` (raw CLI strings, for registry.ts loadForumVersion), the manager's and members' models and thinking
 * levels (with the pre-M4 `authority*` / `worker*` names alongside until the D-5 rename lands; an unknown field is
 * ignored), and no legacy `rulebook` (forum mode reads the version folder). Adjust the names here, in one place.
 */
export function scriptedRuntimeOptions(o: {
	readonly versionDir: string;
	readonly set: readonly string[];
	readonly ruleModes: readonly string[];
	readonly modelRuntime: ModelRuntime;
	readonly managerModel: unknown;
	readonly memberModel: unknown;
	readonly repo: string;
	readonly outDir: string;
	readonly workDir: string;
	readonly instruction: string;
	readonly wallClockSec: number;
	readonly commitPolicy: "commit" | "leave";
}): RuntimeOptions {
	return {
		instruction: o.instruction,
		repo: o.repo,
		outDir: o.outDir,
		mode: "forum",
		versionDir: o.versionDir,
		set: [...o.set],
		ruleModes: [...o.ruleModes],
		modelRuntime: o.modelRuntime,
		managerModel: o.managerModel,
		memberModel: o.memberModel,
		managerThinking: "off",
		memberThinking: "off",
		authorityModel: o.managerModel,
		workerModel: o.memberModel,
		authorityThinking: "off",
		workerThinking: "off",
		workDir: o.workDir,
		commitPolicy: o.commitPolicy,
		wallClockSec: o.wallClockSec,
		log: () => undefined,
	} as unknown as RuntimeOptions;
}

/**
 * One forum trial with scripted agents (testing.ts runScriptedTrial): returns its output folder, its repository and
 * its work folder (all three scratch folders under the temporary folder; the caller may remove them).
 */
export async function runFauxTrial(o: FauxTrialOptions): Promise<{ readonly outDir: string; readonly repo: string; readonly workDir: string }> {
	const provider = `faux-scripted-${process.pid}-${++nProviders}`;
	const work = scratch("decorum-scripted-work-");
	const modelRuntime = await ModelRuntime.create({ authPath: join(work, "auth.json"), modelsPath: join(work, "models.json") });
	registerScripts(modelRuntime, o.scripts, provider);
	const repo = scratchRepo(o.repoFiles);
	const outDir = scratch("decorum-scripted-out-");
	const options = scriptedRuntimeOptions({
		...o,
		modelRuntime,
		managerModel: modelRuntime.getModel(provider, "manager")!,
		memberModel: modelRuntime.getModel(provider, "member")!,
		repo,
		outDir,
		workDir: join(work, "decorum-work"),
	});
	const { ForumRuntime } = await import("./trial.ts");
	const rt = new ForumRuntime(o.scheduler === undefined ? options : { ...options, scheduler: o.scheduler });
	if (o.observe !== undefined) rt.hooks?.observe(o.observe);
	await rt.run();
	return { outDir, repo, workDir: work };
}
