// The hook bus (P1 03 sections 2 and 3; W1.3). The kernel asks the rules of the version folder at the seven hooks
// that hook-status.md marks "raised from M1"; every rule decision leaves the engine through here.
//
// - Events (section 2.1): the call site gives the actor, thread, task and the hook's own fields; the bus adds
//   `hook`, `seq` (monotonic per trial), `at` (the kernel clock) and `approved` (null in M1: nothing defers yet).
// - Dispatch (F-6): every rule with a handler for the hook and a value for the event (registry `resolveValue`; a
//   key the rulebook does not set takes the rule's default, R-3), in ascending rule-key order. Each handler runs in
//   its rule's sandbox context (sandbox.ts); the state view is serialised once per raise, and only when an active
//   rule handles the hook.
// - Resolution (F-7 to F-11, F-13): any refuse -> refuse, with the first refusing rule's reason and the others
//   in `alsoRefused`; else any defer -> defer; else allow. Notifications are collected from every handler
//   whatever the outcome. An effect the hook does not accept is discarded as rule error `effect_not_accepted`;
//   `allow()` is never discarded. Texts are truncated to RULE_TEXT_MAX_CHARS (sandbox.ts `acceptEffects`).
// - `evaluate` computes an outcome and changes nothing; `record` applies it: rule errors, then the decision row
//   of a refusal (today's `refusal` row, `also_refused` only when not empty) with its `state.decisions` entry,
//   then the notifications. `raise` = evaluate + record. `probe` (F-13a) = evaluate, logging only rule errors:
//   no decision row, notifications dropped. The split exists for `trial.end` (manager_loop.ts), which checks the
//   wake limit between the two.
// - Rule errors (F-11, F-12, and the asynchronous ones sandbox.ts reports through `takeAsyncRuleErrors`) are
//   written to forum.jsonl as a `note` from `kernel` whose text starts `rule_error <rule> <hook> <code>`
//   (`ruleErrorText`), and to runtime.log, only when one happens: a trial with working rules writes exactly the
//   trace it wrote before M1, and no reader of today's traces meets a new event kind. summary.json is unchanged
//   in M1 (its rule counts come with the trace format of M4).
// - Defer and notify in M1: no v000-base0 rule defers or notifies. A defer resolves per F-8, but no request
//   exists before M4: `record` treats it as allow and logs a rule error. A notification is a forum `note` from
//   `kernel` delivered to the named agents' inboxes (replaced by the M4 notification path).
//
// K-11: in the kernel only this module imports sandbox.ts. The rules are loaded once, at trial start, in forum mode
// only (single, vote and peer review raise no hooks and load no rules, K-6).

import { isAbsolute, join, relative } from "node:path";
import type { Actor, DecisionView, HookEvents, HookName, RulebookView, ThreadRef, ToolCallRecord } from "./api.ts";
import { HOOKS } from "./api.ts";
import { LEGACY_THREAD_TYPE, STATE_HISTORY_MAX } from "./constants.ts";
import { deliver } from "./delivery.ts";
import type { ForumEvent } from "./forum.ts";
import { AUTHORITY } from "./prompts.ts";
import { KERNEL_OPTION_SPECS } from "./options.ts";
import { checkVersionDir, loadRegistry, resolveValue } from "./registry.ts";
import { acceptEffects, loadRuleFile, takeAsyncRuleErrors, type RuleErrorCode, type SandboxRule } from "./sandbox.ts";
import { buildStateData, type StateData } from "./state.ts";
import { log } from "./trace.ts";
import type { ForumRuntime } from "./trial.ts";

// ---------------------------------------------------------------------------------------------------------
// Hooks, actors, version folder
// ---------------------------------------------------------------------------------------------------------

/** The hooks the kernel raises from M1 (contracts/hook-status.md). Raising any other hook throws. */
export const RAISED_HOOKS = ["trial.end", "task.close", "member.spawn", "member.resume", "thread.read", "thread.post", "tool.call"] as const satisfies readonly HookName[];
export type RaisedHook = (typeof RAISED_HOOKS)[number];

/** The kernel's root folder (decorum/kernel). */
const KERNEL_ROOT = join(import.meta.dirname, "..");

/**
 * The version folder the kernel loads its rules from until M3: `decorum/versions/v000-base0`. The environment
 * variable DECORUM_VERSION_DIR overrides it, for the mutation test and the rule-sandbox tests only; it is read
 * here and nowhere else, and is removed in M3 by `--version-dir` (brief risk 4).
 */
export function versionDir(): string {
	return process.env.DECORUM_VERSION_DIR || join(KERNEL_ROOT, "..", "versions", "v000-base0");
}

/** Loads every rule of a version folder through the sandbox, sorted by key. Throws RuleConfigError naming the file. */
export function loadRules(dir: string = versionDir()): SandboxRule[] {
	return [...loadRegistry(dir, loadRuleFile).rules];
}

/**
 * `rulebook check --version-dir <dir>` (R-24, K-8): loads every rule file of the folder through the sandbox and
 * checks rulebook.yaml's values against the rules and the kernel options. Throws RuleConfigError naming the file.
 */
export function checkVersion(dir: string): { readonly rules: readonly string[]; readonly rulebook: string } {
	const { registry, rulebook } = checkVersionDir(dir, loadRuleFile, KERNEL_OPTION_SPECS);
	return { rules: registry.rules.map((r) => r.info.key), rulebook: rulebook.name };
}

/** The actor of an agent's action: the authority is the manager (S-2), every other agent a member. */
export function actorOf(name: string): Actor {
	return { name, role: name === AUTHORITY ? "manager" : "member" };
}

/** The actor of what the kernel does on its own (resuming a member). */
export const KERNEL_ACTOR: Actor = { name: "kernel", role: "kernel" };

/** A thread reference for an event: every thread has the legacy type until M4. */
export function threadRef(id: string): ThreadRef {
	return { id, type: LEGACY_THREAD_TYPE };
}

/** pi's tools whose input names a path (H-17 `paths`; empty for bash and forum tools). */
const PATH_TOOLS = ["read", "write", "edit", "grep", "find", "ls"];

/** H-17: the repository-relative paths in a tool's input (relative to the agent's checkout), and whether it mutates. */
export function toolPaths(tool: string, input: unknown, cwd: string): { paths: string[]; mutating: boolean } {
	const mutating = tool === "write" || tool === "edit";
	if (!PATH_TOOLS.includes(tool) || typeof input !== "object" || input === null) return { paths: [], mutating };
	const p = (input as { path?: unknown }).path;
	if (typeof p !== "string" || p === "") return { paths: [], mutating };
	const rel = isAbsolute(p) ? relative(cwd, p) : p;
	return { paths: [rel === "" ? "." : rel], mutating };
}

// ---------------------------------------------------------------------------------------------------------
// The bus
// ---------------------------------------------------------------------------------------------------------

/** What a call site gives: the event without the fields the bus sets. */
export type HookFields<H extends HookName> = Omit<HookEvents[H], "hook" | "seq" | "at" | "approved">;

/** A rule error (F-11, F-12). `hook` is null for an asynchronous error from loading. */
export interface RuleError {
	readonly rule: string;
	readonly hook: HookName | null;
	readonly code: RuleErrorCode;
	readonly message: string;
}

/** A notification a rule returned (F-4). */
export interface Notification {
	readonly rule: string;
	readonly agents: readonly string[];
	readonly text: string;
}

/** The resolved outcome of one event (F-7 to F-10). */
export interface Outcome<H extends HookName = HookName> {
	readonly event: HookEvents[H];
	readonly effect: "allow" | "refuse" | "defer";
	/** The first refusing (or, with no refusal, the first deferring) rule; null on allow. */
	readonly rule: string | null;
	/** The refusal reason, or the defer question; null on allow. */
	readonly reason: string | null;
	readonly alsoRefused: readonly string[];
	readonly alsoDeferred: readonly string[];
	readonly notifications: readonly Notification[];
	readonly errors: readonly RuleError[];
}

/** Where a decision is logged: the acting agent and the tool (or pseudo-tool `end_turn`). */
export interface RecordAt {
	readonly agent: string;
	readonly tool: string;
}

/** What the bus needs from the trial. The kernel's is `forumHookHost`; tests pass their own. */
export interface HookHost {
	/** The manager's agent name (S-2; the F-17 approver). */
	readonly manager: string;
	/** The kernel clock, in ms. */
	now(): number;
	/** The resolved rulebook the rules' values come from. */
	rulebook(): RulebookView;
	/** The state view's data now, with these decisions (S-9). */
	stateData(decisions: readonly DecisionView[]): StateData;
	/** Writes a decision row (today's `refusal` row); returns its trace `seq` and `at`. */
	refusal(agent: string, tool: string, rule: string, reason: string, alsoRefused: readonly string[]): { readonly seq: number; readonly at: string };
	/** Writes a rule error. `agent` is the actor of the event. */
	ruleError(agent: string, error: RuleError): void;
	/** Delivers a rule's notification to the named agents (F-4; M1: a note from `kernel`). */
	notify(agents: readonly string[], text: string): void;
}

/**
 * One handler evaluation, as the bus reports it to observers (W4.9 hook coverage, W6.2 corpus; M4 S0 interface).
 * Stream B calls the observers once per handler call, real raises and probes alike.
 */
export interface HookObservation {
	readonly hook: HookName;
	/** The hook-event seq (EventBase.seq). */
	readonly seq: number;
	readonly probe: boolean;
	readonly rule: string;
	readonly value: unknown;
	/** The effects the handler returned, accepted or not (`allow` when it returned none). */
	readonly effects: readonly ("allow" | "refuse" | "defer" | "notify" | "route")[];
	readonly errors: readonly RuleErrorCode[];
	readonly ms: number;
	/** The event as the handler saw it. */
	readonly event: HookEvents[HookName];
}

export type HookObserver = (o: HookObservation) => void;

export class HookBus {
	/** The hooks raised so far, probes included (Q-M1-3 counts these across the suite). */
	readonly raised = new Set<HookName>();
	/** Observers of every handler evaluation (W4.9, W6.2). Registration works; calls are made from M4 stream B on. */
	readonly observers: HookObserver[] = [];

	/** Add an observer; returns its removal. */
	observe(o: HookObserver): () => void {
		this.observers.push(o);
		return () => {
			const i = this.observers.indexOf(o);
			if (i >= 0) this.observers.splice(i, 1);
		};
	}
	/**
	 * The last STATE_HISTORY_MAX real refusals, oldest first (S-9; each carries `effect`, never `outcome`). A
	 * decision's `seq` is the TRACE seq: the `seq` of its `refusal` row in forum.jsonl (HookHost.refusal), not the
	 * `seq` of the hook event that was refused (the bus's own counter, `HookBus.seq`). The two spaces differ.
	 */
	readonly decisions: DecisionView[] = [];
	/** The rules, in rule-key order (F-6). */
	readonly rules: readonly SandboxRule[];
	private readonly host: HookHost;
	/** The hook-event seq space: `EventBase.seq`, monotonic per trial over every raise and probe (not the trace's seq). */
	private seq = 0;

	constructor(rules: readonly SandboxRule[], host: HookHost) {
		this.rules = [...rules].sort((a, b) => (a.info.key < b.info.key ? -1 : a.info.key > b.info.key ? 1 : 0));
		this.host = host;
	}

	/** Resolves one event (F-6 to F-11). Changes nothing in the trial. Throws for a hook not raised in M1. */
	evaluate<H extends RaisedHook>(hook: H, fields: HookFields<H>): Outcome<H> {
		if (!(RAISED_HOOKS as readonly string[]).includes(hook))
			throw new Error(`hooks: ${JSON.stringify(hook)} is ${(HOOKS as readonly string[]).includes(hook) ? "declared, raised from M4" : "not a hook"}; the kernel raises only ${RAISED_HOOKS.join(", ")} (hook-status.md)`);
		this.raised.add(hook);
		const errors: RuleError[] = this.asyncErrors();
		const event = { hook, seq: ++this.seq, at: new Date(this.host.now()).toISOString(), ...fields, approved: null } as unknown as HookEvents[H];
		const rulebook = this.host.rulebook();
		const active: Array<{ readonly rule: SandboxRule; readonly value: unknown }> = [];
		for (const rule of this.rules) {
			if (!rule.info.hooks.includes(hook)) continue;
			let value: unknown = resolveValue(rule.info, event, rulebook);
			// A key the (legacy) rulebook does not set takes the rule's default (R-3); a thread_type-only rule is
			// still not called for an event with no thread (R-8a).
			if (value === undefined && !Object.hasOwn(rulebook.forum, rule.info.key) && (rule.info.scope.includes("forum") || event.thread !== null)) value = rule.info.default;
			if (value !== undefined) active.push({ rule, value });
		}
		const refusers: Array<{ readonly key: string; readonly reason: string }> = [];
		const deferrers: Array<{ readonly key: string; readonly question: string | null }> = [];
		const notifications: Notification[] = [];
		if (active.length > 0) {
			const eventJson = JSON.stringify(event);
			const stateJson = JSON.stringify(this.host.stateData(this.decisions));
			const ctx = { hook, actor: event.actor, approved: event.approved, cause: (event as { cause?: unknown }).cause };
			for (const { rule, value } of active) {
				const key = rule.info.key;
				const raw = rule.call(hook, eventJson, stateJson, JSON.stringify(value));
				for (const e of raw.errors) errors.push({ rule: key, hook, code: e.code, message: e.message });
				const { accepted, errors: rejected } = acceptEffects(ctx, raw.effects, this.host.manager);
				for (const e of rejected) errors.push({ rule: key, hook, code: e.code, message: e.message });
				let refused = false;
				let deferred = false;
				for (const e of accepted) {
					if (e.effect === "refuse" && !refused) {
						refused = true;
						refusers.push({ key, reason: e.reason });
					} else if (e.effect === "defer" && !deferred) {
						deferred = true;
						deferrers.push({ key, question: e.question });
					} else if (e.effect === "notify") notifications.push({ rule: key, agents: e.agents, text: e.text });
				}
			}
		}
		errors.push(...this.asyncErrors());
		const base = { event, notifications, errors };
		if (refusers.length > 0)
			return { ...base, effect: "refuse", rule: refusers[0]!.key, reason: refusers[0]!.reason, alsoRefused: refusers.slice(1).map((r) => r.key), alsoDeferred: deferrers.map((d) => d.key) };
		if (deferrers.length > 0)
			return { ...base, effect: "defer", rule: deferrers[0]!.key, reason: deferrers[0]!.question, alsoRefused: [], alsoDeferred: deferrers.slice(1).map((d) => d.key) };
		return { ...base, effect: "allow", rule: null, reason: null, alsoRefused: [], alsoDeferred: [] };
	}

	/**
	 * Applies an outcome: logs its rule errors, then (unless `decision` is false) the decision row of a refusal
	 * with its `state.decisions` entry, then delivers its notifications. A defer has no request before M4: it is
	 * treated as allow and logged as a rule error. An allow logs nothing.
	 */
	record(outcome: Outcome, at: RecordAt, opts: { readonly decision?: boolean } = {}): void {
		const hook = outcome.event.hook;
		for (const e of outcome.errors) this.host.ruleError(outcome.event.actor.name, e);
		if (outcome.effect === "defer")
			this.host.ruleError(outcome.event.actor.name, {
				rule: outcome.rule!,
				hook,
				code: "effect_not_accepted",
				message: `${hook}: defer opens a request from M4 on; until then the action is allowed (F-8)`,
			});
		if (outcome.effect === "refuse" && opts.decision !== false) {
			const row = this.host.refusal(at.agent, at.tool, outcome.rule!, outcome.reason!, outcome.alsoRefused);
			this.decisions.push({
				seq: row.seq,
				at: row.at,
				rule: outcome.rule!,
				hook,
				effect: "refuse",
				actor: outcome.event.actor,
				task: outcome.event.task,
				thread: outcome.event.thread?.id ?? null,
			});
			if (this.decisions.length > STATE_HISTORY_MAX) this.decisions.splice(0, this.decisions.length - STATE_HISTORY_MAX);
		}
		for (const n of outcome.notifications) this.host.notify(n.agents, n.text);
	}

	/** A real raise: evaluate, then record. */
	raise<H extends RaisedHook>(hook: H, fields: HookFields<H>, at: RecordAt): Outcome<H> {
		const outcome = this.evaluate(hook, fields);
		this.record(outcome, at);
		return outcome;
	}

	/** A probe (F-13a): the rules' answer with no action taken. Logs rule errors only; drops notifications. */
	probe<H extends RaisedHook>(hook: H, fields: HookFields<H>): Outcome<H> {
		const outcome = this.evaluate(hook, fields);
		for (const e of outcome.errors) this.host.ruleError(outcome.event.actor.name, e);
		return { ...outcome, notifications: [] };
	}

	private asyncErrors(): RuleError[] {
		return takeAsyncRuleErrors().map((e) => ({ rule: e.key ?? e.file ?? "(unknown rule)", hook: e.hook, code: e.code, message: e.message }));
	}
}

/**
 * A rule error as the M1 trace writes it: a forum `note` from `kernel` (no new event kind before the trace format
 * of M4, so readers of today's traces need no change), e.g.
 * `rule_error budget.max_live_workers member.spawn timeout (actor authority): ran longer than 1000 ms`.
 */
export function ruleErrorText(actor: string, e: RuleError): string {
	return `rule_error ${e.rule} ${e.hook ?? "load"} ${e.code} (actor ${actor}): ${e.message}`;
}

/** The refusal of an outcome as a forum tool reports it (today's text, byte for byte). */
export function refusalText(outcome: Outcome): string {
	return `Refused by the rulebook (${outcome.rule}): ${outcome.reason}`;
}

// ---------------------------------------------------------------------------------------------------------
// The forum runtime as the bus's host
// ---------------------------------------------------------------------------------------------------------

/** The host of the kernel's bus: the trial's forum, agents, clock and rulebook. */
export function forumHookHost(rt: ForumRuntime): HookHost {
	return {
		manager: AUTHORITY,
		now: () => rt.o.now(),
		rulebook: () => rt.rulebookView,
		stateData: (decisions) =>
			buildStateData({
				nowMs: rt.o.now(),
				startedAtMs: rt.startedAtMs,
				manager: AUTHORITY,
				rulebook: rt.rulebookView,
				threads: rt.forum.threads(),
				posts: (id) => rt.forum.posts(id),
				assignments: rt.forum.assignments(),
				agents: rt.agents,
				decisions,
				toolCalls: rt.toolCalls,
			}),
		refusal: (agent, tool, rule, reason, alsoRefused) => {
			const ev = rt.forum.refusal(agent, tool, rule, reason, alsoRefused);
			return { seq: ev.seq, at: ev.at };
		},
		ruleError: (agent, e) => {
			const text = ruleErrorText(agent, e);
			rt.forum.note(KERNEL_ACTOR.name, text);
			log(rt, text);
		},
		notify: (agents, text) => {
			const ev: ForumEvent = rt.forum.note(KERNEL_ACTOR.name, text);
			for (const a of new Set(agents)) deliver(rt, a, ev);
		},
	};
}

/**
 * Records a tool call an agent makes (S-10b), once the `tool.call` hook allowed it. The record's `seq` (and `at`)
 * are those of the `tool.call` hook event (agents.ts passes `o.event.seq`): the HOOK-EVENT seq space of
 * `HookBus.seq`, not the trace seq that `DecisionView.seq` uses. A tool call writes no trace row of its own.
 */
export function recordToolCall(rt: ForumRuntime, agent: string, callId: string, record: ToolCallRecord): void {
	let list = rt.toolCalls.get(agent);
	if (list === undefined) rt.toolCalls.set(agent, (list = []));
	list.push(record);
	if (list.length > STATE_HISTORY_MAX) list.splice(0, list.length - STATE_HISTORY_MAX);
	rt.pendingToolCalls.set(callId, record);
}

/**
 * The exit code of a `bash` call as pi reports it (spike-rule-sandbox.md, question 3): pi gives no structured code;
 * a non-zero exit is an error result whose text ends "Command exited with code N", and a success is exit 0. An error
 * without that line (a timeout, an abort) has no code: null.
 */
export function bashExitCode(isError: boolean, result: unknown): number | null {
	if (!isError) return 0;
	const content = (result as { content?: unknown } | null | undefined)?.content;
	const text = Array.isArray(content)
		? content.map((c) => (c && typeof c === "object" && "text" in c && typeof c.text === "string" ? c.text : "")).join("\n")
		: typeof content === "string" ? content : "";
	const m = /Command exited with code (\d+)\s*$/.exec(text);
	return m ? Number(m[1]) : null;
}

/** Completes a recorded tool call with its result (pi's `tool_execution_end`). */
export function recordToolResult(rt: ForumRuntime, callId: string, isError: boolean, result: unknown): void {
	const record = rt.pendingToolCalls.get(callId);
	if (record === undefined) return;
	rt.pendingToolCalls.delete(callId);
	const done: ToolCallRecord = { ...record, is_error: isError, exit_code: record.tool === "bash" ? bashExitCode(isError, result) : null };
	for (const list of rt.toolCalls.values()) {
		const i = list.lastIndexOf(record);
		if (i >= 0) {
			list[i] = done;
			return;
		}
	}
}
