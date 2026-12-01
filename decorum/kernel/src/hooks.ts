// The hook bus (P1 03 sections 2 and 3; W1.3, M4 W4.5..W4.8, bus part of W4.13). The kernel asks the rules of the
// version folder at every one of the 20 hooks; every rule decision leaves the engine through here.
//
// - Events (section 2.1): the call site gives the actor, thread, task and the hook's own fields; the bus adds
//   `hook`, `seq` (monotonic per trial, its own space: not the trace seq), `at` (the kernel clock) and `approved`
//   (set on the re-raise after an approval, F-19). R-6: for tool.call, tool.result, usage.update, member.spawn,
//   member.resume and member.idle the bus sets `thread` (and `task`, when the call site gave none) from the
//   actor's current task (for a kernel actor: the member the event is about); null for the manager.
// - Dispatch (F-6): every rule with a handler for the hook and a value for the event (registry `resolveValue`,
//   R-5..R-8b; R-18 guarantees completeness, so there is no default fallback: a rule with no value is not called),
//   in ascending rule-key order, except rules in `describe_only` mode (K-7a): not called, no count, no event.
// - Resolution (F-7 to F-11, F-13): any refuse -> refuse, the first refusing rule's reason, the others in
//   `alsoRefused` and every deferrer in `alsoDeferred`; else any defer -> defer; else allow. Notifications are
//   collected from every handler whatever the outcome. Unaccepted effects are rule errors (sandbox `acceptEffects`).
// - `evaluate` computes an outcome and changes nothing; `record` applies it: counts (TR-5, per handler return),
//   rule_error events, the `decision` event of a refuse or defer (a defer opens a request, requests.ts), then the
//   notifications (delivery.ts `notify`: caps, `notification` events, delivery). `raise` = evaluate + record.
//   `probe` (F-13a) = evaluate, logging rule errors only and counting `probe_evaluations`; `promote` turns a probe
//   whose refusal the kernel reports into a real recorded raise (brief resolution 2). `route` is the
//   message.route raise (F-27): handlers chained in key order, each seeing the routing produced so far.
// - Observers (W4.9 coverage, W6.2 corpus) are called once per handler call, real raises and probes alike.
//
// K-11: in the kernel only this module imports sandbox.ts. Rules load once, at trial start, in forum mode only.

import { basename, isAbsolute, relative } from "node:path";
import type {
	Actor,
	Approval,
	DecisionEffectName,
	DecisionView,
	Effect,
	EffectRecord,
	HookEvents,
	HookName,
	PostKind,
	RoutedMessage,
	Routing,
	RuleValue,
	RulebookView,
	ThreadRef,
	ToolCallRecord,
} from "./api.ts";
import { HOOKS } from "./api.ts";
import { LEGACY_AUTHORITY, LEGACY_THREAD_TYPE, MANAGER, STATE_HISTORY_MAX } from "./constants.ts";
import { deliverTo, notify as deliverNotification, threadInfo } from "./delivery.ts";
import { KERNEL_OPTION_SPECS } from "./options.ts";
import type { RuleModes } from "./registry.ts";
import { checkVersionDir, loadRegistry, resolveValue, RULE_KEY_PATTERN } from "./registry.ts";
import type { RequestHandlers, Requests } from "./requests.ts";
import { acceptEffects, loadRuleFile, takeAsyncRuleErrors, type RuleErrorCode, type SandboxRule } from "./sandbox.ts";
import { buildStateData, type StateData, type StateExtras, type StateSource } from "./state.ts";
import type { HookCounts, NewSchema2Event, RuleStats, Schema2Event, TrialStats } from "./trace.ts";
import { log } from "./trace.ts";
import type { ForumRuntime } from "./trial.ts";

// ---------------------------------------------------------------------------------------------------------
// Hooks, actors, version folder
// ---------------------------------------------------------------------------------------------------------

/** Every hook is raisable from M4 (W4.13; the M1 subset is gone). Kept as a name for callers of the M1 API. */
export const RAISED_HOOKS: readonly HookName[] = HOOKS;
export type RaisedHook = HookName;

/** R-6: hooks with no thread of their own; the bus resolves `event.thread` from the actor's current task. */
export const ACTOR_THREAD_HOOKS: readonly HookName[] = ["tool.call", "tool.result", "usage.update", "member.spawn", "member.resume", "member.idle"];

/** Loads every rule of a version folder through the sandbox, sorted by key. Throws RuleConfigError naming the file. */
export function loadRules(dir: string): SandboxRule[] {
	return [...loadRegistry(dir, loadRuleFile).rules];
}

/**
 * Loads one rule file through the sandbox, with the static checks of R-10, R-11 and R-16f and the declaration checks
 * (key = file name included). Throws RuleConfigError naming the file. For the gate (gate.ts: step 4's rule source
 * checks, step 8's default check); K-11 keeps sandbox.ts behind this module.
 */
export function loadRule(file: string): SandboxRule {
	return loadRuleFile(file);
}

/**
 * `rulebook check --version-dir <dir>` (R-24, K-8): loads every rule file of the folder through the sandbox and
 * checks rulebook.yaml's values against the rules and the kernel options. Throws RuleConfigError naming the file.
 */
export function checkVersion(dir: string): { readonly rules: readonly string[]; readonly rulebook: string } {
	const { registry, rulebook } = checkVersionDir(dir, loadRuleFile, KERNEL_OPTION_SPECS);
	return { rules: registry.rules.map((r) => r.info.key), rulebook: rulebook.name };
}

/** The actor of an agent's action: the manager (S-2; `authority` in the pre-M4 forum) or a member. */
export function actorOf(name: string): Actor {
	return { name, role: name === MANAGER || name === LEGACY_AUTHORITY ? "manager" : "member" };
}

/** The actor of what the kernel does on its own (task.start, spawning, resuming a member). */
export const KERNEL_ACTOR: Actor = { name: "kernel", role: "kernel" };

/** A thread reference for an event (`type` defaults to the pre-M4 legacy type). */
export function threadRef(id: string, type: string = LEGACY_THREAD_TYPE): ThreadRef {
	return { id, type };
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
// Types
// ---------------------------------------------------------------------------------------------------------

/** What a call site gives: the event without the fields the bus sets. */
export type HookFields<H extends HookName> = Omit<HookEvents[H], "hook" | "seq" | "at" | "approved">;

/** A rule error (F-11, F-12). `hook` is always a hook (asynchronous errors map to the hook being raised). */
export interface RuleError {
	readonly rule: string;
	readonly hook: HookName;
	readonly code: RuleErrorCode;
	readonly message: string;
}

/** A notification a rule returned (F-4). */
export interface Notification {
	readonly rule: string;
	/** The rule's value for the event (TR-4a `value`). */
	readonly value: RuleValue;
	readonly agents: readonly string[];
	readonly text: string;
}

/** One handler call of an evaluation. */
export interface HandlerRun {
	readonly rule: string;
	readonly value: RuleValue;
	/** The accepted effects (allow included; a defer ignored on an approved re-raise is not here). */
	readonly accepted: readonly Effect[];
	/** Its own errors: threw, timeout, effect_not_accepted. */
	readonly errors: readonly RuleError[];
	readonly ms: number;
}

/** The resolved outcome of one event (F-7 to F-10). */
export interface Outcome<H extends HookName = HookName> {
	readonly event: HookEvents[H];
	readonly effect: "allow" | "refuse" | "defer";
	/** The first refusing (or, with no refusal, the first deferring) rule; null on allow. */
	readonly rule: string | null;
	/** That rule's value for the event; null on allow. */
	readonly value: RuleValue;
	/** The refusal reason, or the defer question; null on allow. */
	readonly reason: string | null;
	readonly alsoRefused: readonly string[];
	readonly alsoDeferred: readonly string[];
	/** Empty on a probe (F-13a: a probe's notifications are dropped). */
	readonly notifications: readonly Notification[];
	/** Every rule error of the evaluation: the handlers' and asynchronous ones found meanwhile. */
	readonly errors: readonly RuleError[];
	readonly handlers: readonly HandlerRun[];
	readonly probe: boolean;
	/** The request a recorded defer opened (F-15), else null. */
	readonly request: string | null;
}

/** Where a decision is logged: the acting agent, the tool (or pseudo-tool `end_turn`) and its call id. */
export interface RecordAt {
	readonly agent: string;
	readonly tool: string;
	readonly toolCallId?: string | null;
	/** What to do if the outcome is a defer and the manager decides (F-19..F-22; requests.ts). */
	readonly request?: RequestHandlers;
}

/** A notification as delivery.ts receives it from the bus. */
export interface NotifyFrom {
	readonly hook: HookName;
	readonly value: RuleValue;
	/** The event whose handler notified (TR-4a action fields). */
	readonly event?: HookEvents[HookName];
}

/** What the bus needs from the trial. The kernel's is `forumHookHost`; tests pass their own. */
export interface HookHost {
	/** The manager's agent name (S-2; the F-17 approver). */
	readonly manager: string;
	/** The kernel clock, in ms. */
	now(): number;
	/** The resolved rulebook the rules' values come from. */
	rulebook(): RulebookView;
	/** --rule-mode (K-7a): read per raise. */
	ruleModes(): RuleModes;
	/** The trial's counters (rt.stats): `rules`, `rule_errors`. */
	stats(): TrialStats;
	/** The state view's data now, with the bus's own histories (S-9, S-10c, usage.by_task). */
	stateData(extras: StateExtras): StateData;
	/** R-6: the agent's current (in_progress or close_pending) task and its thread, or null. */
	currentTask(agent: string): { readonly id: string; readonly thread: ThreadRef | null } | null;
	/** Appends a schema 2 trace event (rt.trace.emit). */
	emit(ev: NewSchema2Event): Schema2Event;
	/** A runtime.log line. */
	log(line: string): void;
	/** Applies a rule's notification (delivery.ts notify): caps, `notification` event, delivery. Returns the event. */
	notify(n: Notification, from: NotifyFrom): Schema2Event | null;
	/** The trial's requests (F-15), or null when this host cannot defer. */
	requests(): Requests | null;
	/** Adds rule-authored characters that reached an agent (summary `members[].rule_text_chars`, brief 4.5). */
	textChars(agent: string, n: number): void;
}

/** One handler evaluation, as the bus reports it to observers (W4.9 hook coverage, W6.2 corpus). */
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
	/** The state view's data as the handler received it: the JSON text of a StateData (state.ts; W6.2 corpus). */
	readonly stateJson: string;
}

export type HookObserver = (o: HookObservation) => void;

/** The bus's usage per task (S-7 `usage.by_task`), from usage.update raises. */
export interface TaskUsage {
	usd: number;
	llm_calls: number;
}

const zeroCounts = (): HookCounts => ({ evaluations: 0, allow: 0, refuse: 0, defer: 0, notify: 0, route: 0, errors: 0 });

/** The trace's `member` of a rule-decision event: the agent whose action was judged, null for a kernel actor. */
const memberOf = (actor: Actor): string | null => (actor.role === "kernel" ? null : actor.name);

/** The action fields (TR-4a, $defs.action_fields) of an event. */
export function actionFieldsOf(event: HookEvents[HookName]): { actor: Actor; task: string | null; thread: string | null; thread_type: string | null } {
	const type = event.thread?.type ?? (event.hook === "thread.create" ? (event as HookEvents["thread.create"]).type : null);
	return { actor: event.actor, task: event.task, thread: event.thread?.id ?? null, thread_type: type };
}

/** A routing's normal form (F-27): known agents only, no repeats, and an agent in both lists is delivered. */
export function normaliseRouting(r: Routing, known: (name: string) => boolean): Routing {
	const deliver = [...new Set(r.deliver)].filter(known);
	const queue = [...new Set(r.queue)].filter((a) => known(a) && !deliver.includes(a));
	return { deliver, queue };
}

export const sameRouting = (a: Routing, b: Routing): boolean =>
	a.deliver.length === b.deliver.length && a.queue.length === b.queue.length && a.deliver.every((x) => b.deliver.includes(x)) && a.queue.every((x) => b.queue.includes(x));

// ---------------------------------------------------------------------------------------------------------
// The bus
// ---------------------------------------------------------------------------------------------------------

export class HookBus {
	/** The hooks raised so far, probes included. */
	readonly raised = new Set<HookName>();
	/** Observers of every handler evaluation (W4.9, W6.2). */
	readonly observers: HookObserver[] = [];
	/** The last STATE_HISTORY_MAX non-allow decisions, oldest first (S-9). `seq` is the trace seq of the event. */
	readonly decisions: DecisionView[] = [];
	/** Rule key to its last STATE_HISTORY_MAX effects (S-10c). */
	readonly effects = new Map<string, EffectRecord[]>();
	/** Task id to usage accounted by usage.update while it was the actor's current task (S-7). */
	readonly usageByTask = new Map<string, TaskUsage>();
	/** The rules, in rule-key order (F-6). */
	readonly rules: readonly SandboxRule[];
	private readonly host: HookHost;
	/** The hook-event seq space: `EventBase.seq`, monotonic per trial over every raise and probe (not the trace's seq). */
	private seq = 0;
	/** Probe outcomes and their dropped notifications (for `promote`). */
	private readonly probed = new WeakMap<Outcome, readonly Notification[]>();
	private readonly recorded = new WeakSet<Outcome>();

	constructor(rules: readonly SandboxRule[], host: HookHost) {
		this.rules = [...rules].sort((a, b) => (a.info.key < b.info.key ? -1 : a.info.key > b.info.key ? 1 : 0));
		this.host = host;
	}

	/** Add an observer; returns its removal. */
	observe(o: HookObserver): () => void {
		this.observers.push(o);
		return () => {
			const i = this.observers.indexOf(o);
			if (i >= 0) this.observers.splice(i, 1);
		};
	}

	/** K-7a: a rule in describe_only mode is not called. */
	isDescribeOnly(key: string): boolean {
		const m = this.host.ruleModes();
		return m.rule_mode === "describe_only" || m.rule_modes[key] === "describe_only";
	}

	/** Resolves one event (F-6 to F-11). Changes nothing in the trial (observers are told). */
	evaluate<H extends HookName>(hook: H, fields: HookFields<H>, opts: { readonly approved?: Approval | null; readonly probe?: boolean } = {}): Outcome<H> {
		if (!(HOOKS as readonly string[]).includes(hook)) throw new Error(`hooks: ${JSON.stringify(hook)} is not a hook`);
		this.raised.add(hook);
		const errors: RuleError[] = this.asyncErrors(hook);
		const event = this.makeEvent(hook, fields, opts.approved ?? null);
		const active = this.activeRules(hook, event);
		const handlers: HandlerRun[] = [];
		const refusers: Array<{ readonly key: string; readonly value: RuleValue; readonly reason: string }> = [];
		const deferrers: Array<{ readonly key: string; readonly value: RuleValue; readonly question: string | null }> = [];
		const notifications: Notification[] = [];
		if (active.length > 0) {
			const eventJson = JSON.stringify(event);
			const stateJson = JSON.stringify(this.stateData());
			for (const { rule, value } of active) {
				const run = this.callRule(rule, value, event, eventJson, stateJson, opts.probe === true);
				handlers.push(run);
				errors.push(...run.errors);
				let refused = false;
				let deferred = false;
				for (const e of run.accepted) {
					if (e.effect === "refuse" && !refused) {
						refused = true;
						refusers.push({ key: run.rule, value, reason: e.reason });
					} else if (e.effect === "defer" && !deferred) {
						deferred = true;
						deferrers.push({ key: run.rule, value, question: e.question });
					} else if (e.effect === "notify") notifications.push({ rule: run.rule, value, agents: e.agents, text: e.text });
				}
			}
		}
		errors.push(...this.asyncErrors(hook));
		const base = { event, notifications, errors, handlers, probe: opts.probe === true, request: null };
		if (refusers.length > 0) {
			const first = refusers[0]!;
			return { ...base, effect: "refuse", rule: first.key, value: first.value, reason: first.reason, alsoRefused: refusers.slice(1).map((r) => r.key), alsoDeferred: deferrers.map((d) => d.key) };
		}
		if (deferrers.length > 0) {
			const first = deferrers[0]!;
			return { ...base, effect: "defer", rule: first.key, value: first.value, reason: first.question, alsoRefused: [], alsoDeferred: deferrers.slice(1).map((d) => d.key) };
		}
		return { ...base, effect: "allow", rule: null, value: null, reason: null, alsoRefused: [], alsoDeferred: [] };
	}

	/**
	 * Applies an outcome of a real raise: counts every handler return (TR-5), logs its rule errors, then the
	 * `decision` event of a refuse or defer (a defer opens a request, F-15), then applies its notifications. Returns
	 * the outcome with `request` set when a request was opened. `decision: false` (the trial.end wake-limit path)
	 * logs the rule errors only and counts nothing else.
	 */
	record<H extends HookName>(outcome: Outcome<H>, at: RecordAt, opts: { readonly decision?: boolean } = {}): Outcome<H> {
		if (this.recorded.has(outcome)) throw new Error(`hooks: an outcome of ${outcome.event.hook} was recorded twice`);
		this.recorded.add(outcome);
		const event = outcome.event;
		const hook = event.hook;
		const errorsLogged = outcome.probe; // a promoted probe logged its errors already
		if (opts.decision === false) {
			if (!errorsLogged) for (const e of outcome.errors) this.logRuleError(event, e);
			return outcome;
		}
		this.countReal(outcome);
		if (!errorsLogged) for (const e of outcome.errors) this.logRuleError(event, e);
		let request: string | null = null;
		if (outcome.effect === "refuse" || outcome.effect === "defer") request = this.logDecision(outcome, at);
		if (hook === "usage.update" && event.task !== null) {
			const u = this.usageByTask.get(event.task) ?? { usd: 0, llm_calls: 0 };
			u.usd += (event as HookEvents["usage.update"]).delta_usd;
			u.llm_calls += 1;
			this.usageByTask.set(event.task, u);
		}
		const notifications = outcome.probe ? (this.probed.get(outcome) ?? []) : outcome.notifications;
		for (const n of notifications) {
			const ev = this.host.notify(n, { hook, value: n.value, event });
			if (ev !== null && ev.kind === "notification") {
				this.statsFor(n.rule).chars += ev.text_chars;
				this.remember(ev, hook, "notify", event.actor, event.task, event.thread?.id ?? null, [{ rule: n.rule, recipients: ev.recipients }]);
			}
		}
		return request === null ? outcome : { ...outcome, request };
	}

	/** A real raise: evaluate, then record. `approved` is set on the re-raise after an approval (F-19). */
	raise<H extends HookName>(hook: H, fields: HookFields<H>, at: RecordAt, opts: { readonly approved?: Approval | null } = {}): Outcome<H> {
		return this.record(this.evaluate(hook, fields, { approved: opts.approved ?? null }), at);
	}

	/**
	 * A probe (F-13a): the rules' answer with no action taken. Logs rule errors only; counts `probe_evaluations`;
	 * its notifications are dropped (kept aside in case the probe is promoted).
	 */
	probe<H extends HookName>(hook: H, fields: HookFields<H>): Outcome<H> {
		const outcome = this.evaluate(hook, fields, { probe: true });
		for (const run of outcome.handlers) this.statsFor(run.rule).probe_evaluations++;
		for (const e of outcome.errors) this.logRuleError(outcome.event, e);
		const dropped: Outcome<H> = { ...outcome, notifications: [] };
		this.probed.set(dropped, outcome.notifications);
		return dropped;
	}

	/**
	 * Brief resolution 2: a probe whose refusal the kernel reports to an agent (submit_plan's listed refusals)
	 * becomes a real recorded raise: its handler calls move from `probe_evaluations` to the per-hook counts, and its
	 * decision event and notifications are logged as for a raise.
	 */
	promote<H extends HookName>(probe: Outcome<H>, at: RecordAt): Outcome<H> {
		if (!probe.probe) throw new Error("hooks: promote takes a probe's outcome");
		for (const run of probe.handlers) this.statsFor(run.rule).probe_evaluations--;
		return this.record(probe, at);
	}

	/**
	 * H-16 `message.route` as a real raise (F-27): handlers run in rule-key order, each with the routing produced so
	 * far in `event.routing`; a `route` effect replaces it (normalised: unknown agents dropped, deliver wins). Each
	 * route that changed the routing it received is logged as a `routing` event. Returns the final routing.
	 */
	route(msg: RoutedMessage, fields: { readonly actor: Actor; readonly thread: ThreadRef | null; readonly task: string | null }, routing: Routing, known: (name: string) => boolean): Routing {
		const hook = "message.route";
		this.raised.add(hook);
		const before = this.asyncErrors(hook);
		let current = normaliseRouting(routing, known);
		const first = this.makeEvent(hook, { ...fields, message: msg, routing: current }, null);
		for (const e of before) this.logRuleError(first, e);
		const active = this.activeRules(hook, first);
		if (active.length === 0) return current;
		this.ensureStats();
		const stateJson = JSON.stringify(this.stateData());
		for (const { rule, value } of active) {
			const event = { ...first, routing: current } as HookEvents["message.route"];
			const run = this.callRule(rule, value, event, JSON.stringify(event), stateJson, false);
			const c = this.countsFor(run.rule, hook);
			c.evaluations++;
			for (const e of run.errors) this.logRuleError(event, e);
			const r = run.accepted.find((e) => e.effect === "route");
			const next = r === undefined || r.effect !== "route" ? null : normaliseRouting({ deliver: r.deliver, queue: r.queue }, known);
			// A route that leaves the routing as it was is logged nowhere (F-27: `routing` only for a change), so it
			// counts as allow: summary == fold of forum.jsonl (TR-5).
			if (next === null || sameRouting(next, current)) {
				c.allow++;
				continue;
			}
			c.route++;
			current = next;
			const ev = this.host.emit({
				kind: "routing",
				...actionFieldsOf(event),
				rule: run.rule,
				value,
				hook,
				effect: "route",
				member: memberOf(event.actor),
				reason: null,
				message_seq: msg.seq,
				deliver: [...current.deliver],
				queue: [...current.queue],
			});
			this.remember(ev, hook, "route", event.actor, event.task, event.thread?.id ?? null, [{ rule: run.rule, recipients: [...current.deliver, ...current.queue] }]);
		}
		for (const e of this.asyncErrors(hook)) this.logRuleError(first, e);
		return current;
	}

	// ---- internals ----

	private makeEvent<H extends HookName>(hook: H, fields: HookFields<H>, approved: Approval | null): HookEvents[H] {
		let thread = fields.thread;
		let task = fields.task;
		if (ACTOR_THREAD_HOOKS.includes(hook) && thread === null) {
			const f = fields as unknown as { actor: Actor; member?: unknown; members?: ReadonlyArray<{ name: string }> };
			const who =
				f.actor.role === "member" ? f.actor.name
				: f.actor.role === "kernel" ? (typeof f.member === "string" ? f.member : (f.members?.[0]?.name ?? null))
				: null;
			const cur = who === null ? null : this.host.currentTask(who);
			if (cur !== null) {
				thread = cur.thread;
				if (task === null) task = cur.id;
			}
		}
		return { hook, seq: ++this.seq, at: new Date(this.host.now()).toISOString(), ...fields, thread, task, approved } as unknown as HookEvents[H];
	}

	private activeRules(hook: HookName, event: HookEvents[HookName]): Array<{ readonly rule: SandboxRule; readonly value: RuleValue }> {
		const rulebook = this.host.rulebook();
		const active: Array<{ readonly rule: SandboxRule; readonly value: RuleValue }> = [];
		for (const rule of this.rules) {
			if (!rule.info.hooks.includes(hook) || this.isDescribeOnly(rule.info.key)) continue;
			const value = resolveValue(rule.info, event, rulebook);
			if (value !== undefined) active.push({ rule, value });
		}
		return active;
	}

	private callRule(rule: SandboxRule, value: RuleValue, event: HookEvents[HookName], eventJson: string, stateJson: string, probe: boolean): HandlerRun {
		const key = rule.info.key;
		const hook = event.hook;
		const raw = rule.call(hook, eventJson, stateJson, JSON.stringify(value));
		const errors: RuleError[] = raw.errors.map((e) => ({ rule: key, hook, code: e.code, message: e.message }));
		const ctx = { hook, actor: event.actor, approved: event.approved, cause: (event as { cause?: unknown }).cause };
		const { accepted, errors: rejected } = acceptEffects(ctx, raw.effects, this.host.manager);
		for (const e of rejected) errors.push({ rule: key, hook, code: e.code, message: e.message });
		const stats = this.statsFor(key);
		if (raw.ms > stats.max_handler_ms) stats.max_handler_ms = raw.ms;
		if (this.observers.length > 0) {
			const observation: HookObservation = {
				hook,
				seq: event.seq,
				probe,
				rule: key,
				value,
				effects: raw.effects.length === 0 ? ["allow"] : raw.effects.map((e) => e.effect),
				errors: errors.map((e) => e.code),
				ms: raw.ms,
				event,
				stateJson,
			};
			for (const o of [...this.observers]) o(observation);
		}
		return { rule: key, value, accepted, errors, ms: raw.ms };
	}

	/** TR-5: per handler return on a real raise. */
	private countReal(outcome: Outcome): void {
		this.ensureStats();
		const hook = outcome.event.hook;
		for (const run of outcome.handlers) {
			const c = this.countsFor(run.rule, hook);
			c.evaluations++;
			const has = (e: string) => run.accepted.some((x) => x.effect === e);
			const refuse = has("refuse");
			const defer = has("defer");
			const route = has("route");
			if (refuse) c.refuse++;
			if (defer) c.defer++;
			if (route) c.route++;
			c.notify += run.accepted.filter((x) => x.effect === "notify").length;
			if (!refuse && !defer && !route) c.allow++;
		}
	}

	/** Logs the decision event of a refuse or defer; opens the request of a defer. Returns the request id or null. */
	private logDecision(outcome: Outcome, at: RecordAt): string | null {
		const event = outcome.event;
		const hook = event.hook;
		const reason = outcome.reason;
		const textChars = reason?.length ?? 0;
		let request: string | null = outcome.effect === "refuse" ? (event.approved?.request ?? null) : null;
		let requests: Requests | null = null;
		if (outcome.effect === "defer") {
			requests = this.host.requests();
			if (requests === null) throw new Error(`hooks: ${hook} deferred, but this host has no requests (F-15)`);
			request = requests.nextId();
		}
		const fields = actionFieldsOf(event);
		const ev = this.host.emit({
			kind: "decision",
			...fields,
			rule: outcome.rule!,
			value: outcome.value,
			hook,
			effect: outcome.effect as "refuse" | "defer",
			member: memberOf(event.actor),
			reason,
			text_chars: textChars,
			tool: at.tool,
			tool_call_id: at.toolCallId ?? null,
			request,
			also_refused: [...outcome.alsoRefused],
			also_deferred: [...outcome.alsoDeferred],
		});
		this.statsFor(outcome.rule!).chars += textChars;
		if (textChars > 0 && event.actor.role !== "kernel") this.host.textChars(event.actor.name, textChars);
		const effect = outcome.effect as "refuse" | "defer";
		const recipients = event.actor.role === "kernel" ? [] : [event.actor.name];
		this.remember(ev, hook, effect, event.actor, event.task, fields.thread, [
			{ rule: outcome.rule!, recipients, effect },
			...outcome.alsoRefused.map((rule) => ({ rule, recipients, effect: "refuse" as const })),
			...outcome.alsoDeferred.map((rule) => ({ rule, recipients, effect: "defer" as const })),
		]);
		if (requests !== null) {
			const { hook: _h, seq: _s, at: _a, approved: _ap, actor: _ac, thread: _th, task: _t, ...rest } = event as unknown as Record<string, unknown>;
			requests.open(
				{
					id: request!,
					hook,
					requester: event.actor.name,
					approver: this.host.manager,
					rule: outcome.rule!,
					question: reason,
					opened_at: new Date(this.host.now()).toISOString(),
					task: event.task,
					thread: fields.thread,
					thread_type: fields.thread_type,
					actor: event.actor,
					fields: rest,
					at: { agent: at.agent, tool: at.tool, toolCallId: at.toolCallId ?? null },
				},
				at.request,
			);
		}
		return request;
	}

	/** S-9 and S-10c: remember a non-allow decision. */
	private remember(
		ev: Schema2Event,
		hook: HookName,
		effect: DecisionEffectName,
		actor: Actor,
		task: string | null,
		thread: string | null,
		byRule: ReadonlyArray<{ readonly rule: string; readonly recipients: readonly string[]; readonly effect?: DecisionEffectName }>,
	): void {
		const first = byRule[0];
		if (first === undefined) return;
		this.decisions.push({ seq: ev.seq, at: ev.at, rule: first.rule, hook, effect, actor, task, thread });
		if (this.decisions.length > STATE_HISTORY_MAX) this.decisions.splice(0, this.decisions.length - STATE_HISTORY_MAX);
		for (const b of byRule) {
			let list = this.effects.get(b.rule);
			if (list === undefined) this.effects.set(b.rule, (list = []));
			list.push({ seq: ev.seq, at: ev.at, hook, effect: b.effect ?? effect, recipients: [...b.recipients], task, thread });
			if (list.length > STATE_HISTORY_MAX) list.splice(0, list.length - STATE_HISTORY_MAX);
		}
	}

	/** Logs a rule error as a `rule_error` event and a runtime.log line, and counts it (`rule_errors`, the rule's `errors`). */
	private logRuleError(event: HookEvents[HookName], e: RuleError): void {
		// Every logged rule error counts once in the trial total, the rule's total and its hook's `errors` (probes and
		// asynchronous errors included), so the summary equals the fold of forum.jsonl (TR-5).
		this.host.stats().rule_errors++;
		this.statsFor(e.rule).errors++;
		this.countsFor(e.rule, e.hook).errors++;
		this.host.emit({ kind: "rule_error", ...actionFieldsOf(event), member: memberOf(event.actor), rule: e.rule, hook: e.hook, code: e.code, message: e.message });
		this.host.log(ruleErrorText(event.actor.name, e));
	}

	private stateData(): StateData {
		return this.host.stateData({ decisions: this.decisions, effects: this.effects, usageByTask: this.usageByTask });
	}

	/** Every rule has an entry with zero counts for each hook it handles (TR-5; describe_only rules stay at zero). */
	private ensureStats(): void {
		for (const r of this.rules) {
			const s = this.statsFor(r.info.key);
			for (const h of r.info.hooks) s.by_hook[h] ??= zeroCounts();
		}
	}

	private statsFor(key: string): RuleStats {
		const all = this.host.stats().rules;
		let s = all[key];
		if (s === undefined) {
			const rule = this.rules.find((r) => r.info.key === key);
			s = all[key] = { enforcement: rule?.info.enforcement ?? "prevented", chars: 0, max_handler_ms: 0, errors: 0, probe_evaluations: 0, by_hook: {} };
		}
		return s;
	}

	private countsFor(key: string, hook: HookName): HookCounts {
		const s = this.statsFor(key);
		return (s.by_hook[hook] ??= zeroCounts());
	}

	/** Asynchronous rule errors (sandbox.ts), mapped to a key-pattern rule and the hook being raised. */
	private asyncErrors(hook: HookName): RuleError[] {
		return takeAsyncRuleErrors().map((e) => {
			const fromFile = e.file === null ? null : basename(e.file).replace(/\.ts$/, "");
			const rule = [e.key, fromFile].find((k): k is string => typeof k === "string" && RULE_KEY_PATTERN.test(k)) ?? "unknown";
			return { rule, hook: e.hook ?? hook, code: e.code, message: e.message };
		});
	}
}

/** A rule error as runtime.log writes it, e.g. `rule_error team.max_live member.spawn timeout (actor manager): ...`. */
export function ruleErrorText(actor: string, e: RuleError): string {
	return `rule_error ${e.rule} ${e.hook} ${e.code} (actor ${actor}): ${e.message}`;
}

/** The refusal of an outcome as a forum tool reports it (T-2). */
export function refusalText(outcome: Outcome): string {
	return `Refused by the rulebook (${outcome.rule}): ${outcome.reason}`;
}

// ---------------------------------------------------------------------------------------------------------
// The forum runtime as the bus's host
// ---------------------------------------------------------------------------------------------------------

/** Rule-authored characters that reached each agent, manager included (brief 4.5; summary `rule_text_chars`). */
const textCharsByRuntime = new WeakMap<object, Map<string, number>>();

/** The rule-authored characters that reached `name` in this trial (decisions on its actions plus notifications to it). */
export function ruleTextChars(rt: object, name: string): number {
	return textCharsByRuntime.get(rt)?.get(name) ?? 0;
}

/** Adds rule-authored characters that reached `agent` (and to its MemberRecord's `rule_text_chars`). */
export function addRuleTextChars(rt: ForumRuntime, agent: string, n: number): void {
	let m = textCharsByRuntime.get(rt);
	if (m === undefined) textCharsByRuntime.set(rt, (m = new Map()));
	m.set(agent, (m.get(agent) ?? 0) + n);
	const rec = rt.members.get(agent);
	if (rec !== undefined) rec.rule_text_chars += n;
}

/** The host of the kernel's bus: the trial's trace, plan, members, forum, clock and rulebook. Also binds `rt.requests`. */
export function forumHookHost(rt: ForumRuntime): HookHost {
	const manager = MANAGER;
	const rulebook = (): RulebookView => rt.registry?.rulebook ?? rt.rulebookView;
	const host: HookHost = {
		manager,
		now: () => rt.o.now(),
		rulebook,
		ruleModes: () => rt.ruleModes,
		stats: () => rt.stats,
		stateData: (extras) => buildStateData(stateSourceOf(rt, manager, extras)),
		currentTask: (agent) => {
			const t = rt.plan.currentTaskOf(agent);
			if (t === null) return null;
			return { id: t.id, thread: t.thread === null ? null : threadRef(t.thread, threadInfo(rt, t.thread)?.type ?? LEGACY_THREAD_TYPE) };
		},
		emit: (ev) => rt.trace.emit(ev),
		log: (line) => log(rt, line),
		notify: (n, from) => deliverNotification(rt, n, from),
		requests: () => rt.requests,
		textChars: (agent, n) => addRuleTextChars(rt, agent, n),
	};
	rt.requests.bind({
		manager,
		now: () => rt.o.now(),
		timeoutSec: () => {
			const v = rulebook().forum["request.timeout_sec"];
			return typeof v === "number" ? v : 600;
		},
		setTimeout: (fn, ms) => rt.scheduler.setTimeout(fn, ms),
		clearTimeout: (h) => rt.scheduler.clearTimeout(h),
		emit: (ev) => rt.trace.emit(ev),
		tell: (agent, ev, line) => deliverTo(rt, agent, { seq: ev.seq, kind: ev.kind, line, event: ev }),
		reraise: (r) =>
			rt.bus().raise(
				r.hook,
				{ ...(r.fields as object), actor: r.actor, thread: r.thread === null ? null : threadRef(r.thread, r.thread_type ?? LEGACY_THREAD_TYPE), task: r.task } as HookFields<HookName>,
				{ agent: r.at.agent, tool: r.at.tool, toolCallId: r.at.toolCallId },
				{ approved: { by: manager, request: r.id } },
			),
	});
	return host;
}

/** The trial as the state view reads it (state.ts StateSource). Reads the forum's thread records through threadInfo. */
function stateSourceOf(rt: ForumRuntime, manager: string, extras: StateExtras): StateSource {
	const cards = rt.registry?.roleCards;
	return {
		nowMs: rt.o.now(),
		startedAtMs: rt.startedAtMs,
		manager,
		rulebook: rt.registry?.rulebook ?? rt.rulebookView,
		plan: rt.plan.view(),
		members: [...rt.members.values()].map((m) => {
			const card = m.role_card === null ? undefined : cards?.get(m.role_card);
			return {
				name: m.name,
				role_card: m.role_card === null ? null : { name: m.role_card, tools: card?.tools ?? "inherit", thread_types: [...(card?.thread_types ?? [])] },
				persona: m.persona ?? "",
				state: m.state,
				current_task: m.current_task,
				tasks_done: [...m.tasks_done],
				tasks_touched: [...m.tasks],
				files_touched: [...m.files_touched],
				spawned_at: m.spawned_at,
				last_active_at: m.last_active_at,
				idle_turns: m.idle_turns,
			};
		}),
		threads: rt.forum.threads().flatMap((t) => {
			const info = threadInfo(rt, t.id);
			return info === null ? [] : [info];
		}),
		posts: (id) => rt.forum.posts(id).map((p) => ({ id: p.id, author: p.author, at: p.at, kind: (p as { kind?: PostKind }).kind ?? "note", mentions: p.mentions, chars: p.text.length })),
		usage: new Map([...rt.agents].map(([name, a]) => [name, { usd: a.usage.costUsd, llm_calls: a.usage.llmCalls }])),
		requests: rt.requests.pending(),
		toolCalls: rt.toolCalls,
		...extras,
	};
}

/**
 * Records a tool call an agent makes (S-10b), once the `tool.call` hook allowed it. The record's `seq` (and `at`)
 * are those of the `tool.call` hook event (the HOOK-EVENT seq space of `HookBus.seq`, not the trace seq).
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
