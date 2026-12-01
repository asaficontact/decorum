// The rule-test harness (P1 03 R-15; P1 04 C-11a; P1 07 E-9 guide 02 and E-12).
//
// Frozen signatures, API_VERSION 1 (milestone MC, WC.2). The exported signatures are unchanged since the
// freeze (M4 added the field `ScriptTurn.made` and the helpers `readScriptedTrial` and `scriptedTrialModule`);
// W1.4 (M1) implemented the handler level, W4.18 (M4) the scripted-trial level. A rule's sibling test file
// `<key>.test.ts` imports from here and runs under `node --test`.
//
// Handler level: `callHandler` on a natively imported factory (or a Rule from `loadRule`) runs the handler
// natively, with deeply frozen inputs, using the same effect constructors, state helpers, result
// normalisation and effect acceptance as the kernel (state.ts part 1, sandbox.ts). `loadRuleFile` loads the
// file through the rule sandbox, as the kernel does at trial start; `callHandler` on its Rule calls into the
// sandbox (HANDLER_TIMEOUT_MS applies). A natively called handler cannot be interrupted; one that runs longer
// than HANDLER_TIMEOUT_MS is reported as `timeout` after it returns.
//
// Import closure: no bare npm import (the gate type-checks this file with no node_modules); the YAML parser
// is loaded with createRequire by registry.ts, only when a rulebook is read.
//
// Two levels:
//   1. Handler level: build an event and a state view, call one handler of a rule with a value, and assert
//      the effects it returned.
//   2. Scripted-trial level: run a whole forum trial with scripted agents against a version folder, then
//      assert on its trace (forum.jsonl events) and summary.json. The trial machinery (faux.ts, trial.ts, pi) is
//      loaded by a dynamic import() with a computed specifier only when a scripted trial runs, so this file's
//      static import closure stays the rule machinery's (lint.test.ts) and the handler level needs no node_modules.

import type {
	AcceptedEffect,
	Actor,
	ClockView,
	DecisionEffectName,
	DecisionView,
	DeferEffect,
	EffectRecord,
	EventBase,
	HookEvents,
	HookName,
	JsonValue,
	LimitsView,
	MemberView,
	NotifyEffect,
	PostMeta,
	RefuseEffect,
	RequestView,
	RouteEffect,
	Routing,
	Rule,
	RuleFactory,
	RulebookView,
	RuleValue,
	StateView,
	TaskView,
	ThreadView,
	ToolCallRecord,
	UsageByScope,
} from "./api.ts";
import { AssertionError } from "node:assert";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Effect, Scope } from "./api.ts";
import { HOOKS } from "./api.ts";
import { FORUM_LOG_FILE, HANDLER_TIMEOUT_MS, LEGACY_THREAD_TYPE, RULE_TEXT_MAX_CHARS, STATE_HISTORY_MAX, SUMMARY_FILE } from "./constants.ts";
import {
	RuleConfigError,
	readRulebookView,
	resolveValue as resolveRuleValue,
	validateDeclaration,
	valueProblem,
	valuesOfSpec,
	type RuleDeclaration,
	type RuleInfo,
} from "./registry.ts";
import {
	acceptEffects,
	loadRuleFile as loadSandboxedRuleFile,
	normalizeResult,
	thrownText,
	type RuleFault,
	type SandboxRule,
} from "./sandbox.ts";
import { deepFreeze, makeEffectConstructors, stateViewFromData, type StateData } from "./state.ts";

// ---------------------------------------------------------------------------------------------------------
// Loading a rule
// ---------------------------------------------------------------------------------------------------------

/** Thrown when a rule declaration is invalid; `message` names the problem as the registry does (R-16). */
export class RuleLoadError extends Error {
	readonly file: string | null;
	readonly key: string | null;
	constructor(message: string, file: string | null = null, key: string | null = null) {
		super(message);
		this.name = "RuleLoadError";
		this.file = file;
		this.key = key;
	}
}

/**
 * Calls the factory with the kernel's effect constructors and validates the declaration as the registry
 * does: key, scope, enforcement, value spec, default in the spec, a `describe` sentence per enum value
 * within DESCRIBE_MAX_CHARS (kernel/src/constants.ts, W1.2), and only known hook names in `on` (R-12 to R-14, R-16). Throws RuleLoadError.
 */
export function loadRule<V extends RuleValue>(factory: RuleFactory<V>): Rule<V> {
	return resolveFactory(factory as unknown as RuleFactory<RuleValue>).rule as unknown as Rule<V>;
}

/**
 * Loads a rule file the way the kernel does at trial start: as text, through the rule sandbox (R-16b), with
 * the static checks of R-10 and R-11. Use it to prove the file loads in the sandbox, not only under Node.
 * Throws RuleLoadError naming the file.
 */
export function loadRuleFile(path: string | URL): Rule {
	let sandbox: SandboxRule;
	try {
		sandbox = loadSandboxedRuleFile(path);
	} catch (e) {
		throw asLoadError(e);
	}
	const info = sandbox.info;
	const on: { [hook: string]: (event: unknown, state: StateView, value: RuleValue) => readonly Effect[] } = {};
	for (const hook of info.hooks)
		on[hook] = (event, state, value) => {
			const r = sandbox.call(hook, JSON.stringify(event), JSON.stringify(dataOf(state)), JSON.stringify(value ?? null));
			if (r.errors.length > 0) throw new Error(`${info.key} ${hook}: ${r.errors.map((e) => `${e.code}: ${e.message}`).join("; ")}`);
			return r.effects;
		};
	const rule = deepFreeze({
		key: info.key,
		scope: info.scope,
		enforcement: info.enforcement,
		value: info.value,
		default: info.default,
		describe: info.describe ?? ((value: RuleValue) => sandbox.describe(value)),
		on,
	}) as unknown as Rule;
	loaded.set(rule, { rule, info, sandbox });
	return rule;
}

// ---------------------------------------------------------------------------------------------------------
// Level 1: events, state views and handler calls
// ---------------------------------------------------------------------------------------------------------

/**
 * Fields a test sets on an event. Everything not given takes a default: `seq` 1, `at` the harness clock,
 * `actor` `{ name: "m1", role: "member" }`, `thread`, `task` and `approved` null, list fields empty, strings
 * empty, booleans false, numbers 0.
 */
export type EventInit<H extends HookName> = Partial<Omit<HookEvents[H], "hook">>;

/** Builds a deeply frozen event for hook H (section 2.1 common fields plus the hook's own fields). */
export function makeEvent<H extends HookName>(hook: H, fields?: EventInit<H>): HookEvents[H] {
	if (!(HOOKS as readonly string[]).includes(hook)) throw new TypeError(`makeEvent: unknown hook ${JSON.stringify(hook)}`);
	const event = {
		hook,
		seq: 1,
		at: HARNESS_NOW,
		actor: member("m1"),
		thread: null,
		task: null,
		approved: null,
		...hookDefaults(hook),
		...(fields ?? {}),
	};
	(event as { hook: string }).hook = hook;
	return deepFreeze(structuredClone(event)) as unknown as HookEvents[H];
}

/** Shorthand for the actor of an event. */
export function member(name: string): Actor {
	return Object.freeze({ name, role: "member" as const });
}
/** The manager actor, `{ name: "manager", role: "manager" }`. */
export function manager(): Actor {
	return Object.freeze({ name: "manager", role: "manager" as const });
}
/** The kernel actor, `{ name: "kernel", role: "kernel" }`. */
export function kernel(): Actor {
	return Object.freeze({ name: "kernel", role: "kernel" as const });
}

/** A task for a state view: `id` is required, every other field defaults (state `pending`, owner null). */
export type TaskInit = Partial<TaskView> & { readonly id: string };
/** A member for a state view: `name` is required; state defaults to `working`, spawned now. */
export type MemberInit = Partial<MemberView> & { readonly name: string };
/** A thread for a state view: `id` is required; type defaults to the first thread type of the rulebook. */
export type ThreadInit = Partial<ThreadView> & { readonly id: string };
/** A tool call for a state view: `tool` is required; `seq` and `at` default in order. */
export type ToolCallInit = Partial<ToolCallRecord> & { readonly tool: string };

/** What a test sets on a state view; everything else takes the default of an empty trial at its start. */
export interface StateInit {
	readonly clock?: Partial<ClockView>;
	/** Defaults to "manager". */
	readonly manager?: string;
	readonly limits?: Partial<LimitsView>;
	readonly plan?: { readonly revision?: number; readonly submitted?: boolean; readonly tasks?: readonly TaskInit[] };
	readonly members?: readonly MemberInit[];
	readonly threads?: readonly ThreadInit[];
	readonly usage?: Partial<UsageByScope>;
	readonly requests?: readonly RequestView[];
	readonly decisions?: readonly DecisionView[];
	/**
	 * Defaults to the resolved rulebook of the version folder the test file lies in (`../rulebook.yaml`),
	 * or to v000-base's when there is none. Values given here are merged over it.
	 */
	readonly rulebook?: Partial<RulebookView>;
	/** Thread id to post metadata, oldest first (S-10a). */
	readonly posts?: { readonly [threadId: string]: readonly PostMeta[] };
	/** Member name to tool calls, oldest first (S-10b). */
	readonly toolCalls?: { readonly [member: string]: readonly ToolCallInit[] };
	/** Rule key to effect records, oldest first (S-10c). */
	readonly effects?: { readonly [ruleKey: string]: readonly EffectRecord[] };
}

/** Builds a deeply frozen state view with working helpers (S-1 to S-11). */
export function makeState(init?: StateInit): StateView {
	const data = stateDataFrom(init ?? {});
	const view = stateViewFromData(data, Date.parse);
	stateData.set(view, data);
	return view;
}

/** Why a handler's return was discarded, as the kernel logs it (F-11, F-12). */
export interface HandlerError {
	readonly code: "effect_not_accepted" | "threw" | "timeout";
	readonly message: string;
}

/** The result of one handler call. */
export interface HandlerOutcome<H extends HookName> {
	/** False when the rule has no handler for the hook, or its scope excludes the event (R-8a). */
	readonly called: boolean;
	/** The accepted effects, normalised to a list; empty when the handler returned nothing. */
	readonly effects: readonly AcceptedEffect<H>[];
	/** This handler alone resolved as the kernel would (F-7 to F-9). */
	readonly outcome: "allow" | "refuse" | "defer";
	/** The refusal reason, after truncation to RULE_TEXT_MAX_CHARS (kernel/src/constants.ts, W1.2) (F-13), or null. */
	readonly reason: string | null;
	readonly refusal: RefuseEffect | null;
	readonly deferral: DeferEffect | null;
	readonly notifications: readonly NotifyEffect[];
	readonly routing: RouteEffect | null;
	/** Effects discarded under F-11 or F-17, a throw, or a timeout (HANDLER_TIMEOUT_MS (kernel/src/constants.ts, W1.2)). */
	readonly errors: readonly HandlerError[];
	readonly ms: number;
}

/**
 * Calls the rule's handler for `hook` inside the rule sandbox, with the given event, state and value, and
 * returns what the kernel would make of it. A value outside the rule's value spec throws.
 */
export function callHandler<H extends HookName, V extends RuleValue>(
	rule: Rule<V> | RuleFactory<V>,
	hook: H,
	event: HookEvents[H] | EventInit<H>,
	state: StateView | StateInit,
	value: V,
): HandlerOutcome<H> {
	const l = resolveAny(rule);
	if (!(HOOKS as readonly string[]).includes(hook)) throw new TypeError(`callHandler: unknown hook ${JSON.stringify(hook)}`);
	const problem = valueProblem(l.info.value, value);
	if (problem !== null) throw new RangeError(`callHandler: ${JSON.stringify(value)} is outside the value spec of ${l.info.key}: ${problem}`);
	const ev = (isFullEvent(event) ? deepFreeze(structuredClone(event)) : makeEvent(hook, event as EventInit<H>)) as HookEvents[H];
	if (ev.hook !== hook) throw new TypeError(`callHandler: the event is for ${ev.hook}, not ${hook}`);
	const view = isStateView(state) ? state : makeState(state as StateInit);
	if (!l.info.hooks.includes(hook) || !inScope(l.info, ev)) return summarize<H>(false, [], [], 0);
	let raw: { readonly effects: readonly Effect[]; readonly errors: readonly RuleFault[]; readonly ms: number };
	if (l.sandbox !== null) {
		raw = l.sandbox.call(hook, JSON.stringify(ev), JSON.stringify(dataOf(view)), JSON.stringify(value));
	} else {
		const handler = (l.rule.on as { readonly [h: string]: (e: unknown, s: StateView, v: unknown) => unknown })[hook]!;
		const frozenValue = deepFreeze(structuredClone(value));
		const t0 = performance.now();
		let result: { effects: readonly Effect[]; errors: readonly RuleFault[] };
		try {
			result = normalizeResult(handler(ev, view, frozenValue), RULE_TEXT_MAX_CHARS);
		} catch (e) {
			result = { effects: [], errors: [{ code: "threw", message: thrownText(e, RULE_TEXT_MAX_CHARS) }] };
		}
		const ms = performance.now() - t0;
		raw = ms > HANDLER_TIMEOUT_MS ? { effects: [], errors: [{ code: "timeout", message: `ran longer than ${HANDLER_TIMEOUT_MS} ms` }], ms } : { ...result, ms };
	}
	const accepted = acceptEffects(
		{ hook, actor: ev.actor, approved: ev.approved, cause: (ev as { cause?: unknown }).cause },
		raw.effects,
		view.manager,
	);
	return summarize<H>(true, accepted.accepted, [...raw.errors, ...accepted.errors], raw.ms);
}

/**
 * The value a rule receives for an event under a rulebook, by the scope rules R-5 to R-8b; undefined when
 * the rule is not called (a thread-type-only rule and a null thread).
 */
export function resolveValue<V extends RuleValue>(
	rule: Rule<V> | RuleFactory<V>,
	event: EventBase<HookName>,
	rulebook: RulebookView,
): V | undefined {
	return resolveRuleValue(resolveAny(rule).info, event, rulebook) as V | undefined;
}

/** Every value a test should cover: each enum value, true and false, or for int the bounds, the default and null if nullable. */
export function valuesOf<V extends RuleValue>(rule: Rule<V> | RuleFactory<V>): readonly V[] {
	const info = resolveAny(rule).info;
	return Object.freeze(valuesOfSpec(info.value, info.default)) as readonly V[];
}

/** The `describe` sentence for a value, as the reference guide prints it. */
export function describeValue<V extends RuleValue>(rule: Rule<V> | RuleFactory<V>, value: V): string {
	const l = resolveAny(rule);
	const problem = valueProblem(l.info.value, value);
	if (problem !== null) throw new RangeError(`describeValue: ${JSON.stringify(value)} is outside the value spec of ${l.info.key}: ${problem}`);
	if (l.info.describe !== null) return l.info.describe[String(value)]!;
	if (l.sandbox !== null) return l.sandbox.describe(value);
	return String((l.rule.describe as (v: RuleValue) => unknown)(value));
}

// Assertions. Each throws an AssertionError (node:assert) with the outcome in its message.

/** The outcome is allow and no effect other than allow was returned (notify included). */
export function assertAllows<H extends HookName>(outcome: HandlerOutcome<H>, message?: string): void {
	if (outcome.outcome !== "allow" || outcome.effects.some((e) => e.effect !== "allow") || outcome.errors.length > 0)
		fail(message ?? "expected allow with no other effect and no handler error", outcome, "allow");
}
/** The outcome is refuse, optionally with a reason equal to or matching `reason`. */
export function assertRefuses<H extends HookName>(outcome: HandlerOutcome<H>, reason?: string | RegExp): void {
	if (outcome.outcome !== "refuse") fail("expected refuse", outcome, "refuse");
	if (reason !== undefined && !matches(outcome.reason ?? "", reason)) fail(`expected the refusal reason to ${describeMatch(reason)}`, outcome, String(reason));
}
/** The outcome is defer, optionally to this approver. */
export function assertDefers<H extends HookName>(outcome: HandlerOutcome<H>, approver?: string): void {
	if (outcome.outcome !== "defer") fail("expected defer", outcome, "defer");
	if (approver !== undefined && outcome.deferral?.approver !== approver) fail(`expected a deferral to ${approver}`, outcome, approver);
}
/** At least one notify effect, optionally to exactly these recipients and with a text equal to or matching `text`. */
export function assertNotifies<H extends HookName>(outcome: HandlerOutcome<H>, recipients?: readonly string[], text?: string | RegExp): void {
	if (outcome.notifications.length === 0) fail("expected at least one notify effect", outcome, "notify");
	const same = (a: readonly string[], b: readonly string[]) => a.length === b.length && [...a].sort().join("\u0000") === [...b].sort().join("\u0000");
	const ok = outcome.notifications.some(
		(n) => (recipients === undefined || same(n.agents, recipients)) && (text === undefined || matches(n.text, text)),
	);
	if (!ok) fail(`expected a notify${recipients !== undefined ? ` to ${JSON.stringify(recipients)}` : ""}${text !== undefined ? ` whose text would ${describeMatch(text)}` : ""}`, outcome, "notify");
}
/** A route effect, optionally with exactly this routing (order-insensitive). */
export function assertRoutes<H extends HookName>(outcome: HandlerOutcome<H>, routing?: Partial<Routing>): void {
	if (outcome.routing === null) fail("expected a route effect", outcome, "route");
	const r = outcome.routing!;
	const same = (a: readonly string[], b: readonly string[]) => a.length === b.length && [...a].sort().join("\u0000") === [...b].sort().join("\u0000");
	if (routing?.deliver !== undefined && !same(r.deliver, routing.deliver)) fail(`expected deliver ${JSON.stringify(routing.deliver)}`, outcome, "route");
	if (routing?.queue !== undefined && !same(r.queue, routing.queue)) fail(`expected queue ${JSON.stringify(routing.queue)}`, outcome, "route");
}
/** No handler error (F-11, F-12). */
export function assertNoErrors<H extends HookName>(outcome: HandlerOutcome<H>): void {
	if (outcome.errors.length > 0) fail("expected no handler error", outcome, "no errors");
}

/** One event and state view to try a rule's default on. */
export type NoOpCase = {
	readonly [H in HookName]: { readonly hook: H; readonly event?: EventInit<H>; readonly state?: StateInit };
}[HookName];

/**
 * R-3 and R-15 for a rule added after v000-base: every handler, called under the rule's default value,
 * returns allow (or nothing) and no other effect. Each hook the rule handles is tried with a default event
 * and an empty state, then with every case given.
 */
export function assertNoOpDefault<V extends RuleValue>(rule: Rule<V> | RuleFactory<V>, cases?: readonly NoOpCase[]): void {
	const l = resolveAny(rule);
	for (const hook of l.info.hooks)
		assertAllows(callHandler(rule, hook, {}, {}, l.info.default as V), `${l.info.key}: the default must allow ${hook} with no other effect (R-3)`);
	for (const c of cases ?? [])
		assertAllows(
			callHandler(rule, c.hook, (c.event ?? {}) as EventInit<HookName>, c.state ?? {}, l.info.default as V),
			`${l.info.key}: the default must allow ${c.hook} with no other effect (R-3)`,
		);
}

// ---------------------------------------------------------------------------------------------------------
// Level 2: scripted trials (from M4, W4.18)
// ---------------------------------------------------------------------------------------------------------

/** One tool call a scripted agent makes. */
export interface ScriptedCall {
	readonly tool: string;
	readonly input: { readonly [key: string]: JsonValue };
}

/** What a scripted agent answers on one model call: tool calls (run in parallel, as pi does) or final text. */
export type ScriptAction = { readonly calls: readonly ScriptedCall[] } | { readonly text: string };

/** What a scripted agent knows when it is asked for its next action. */
export interface ScriptTurn {
	/** The agent's name, read from its marker line (TP-10). */
	readonly agent: string;
	readonly role: "manager" | "member";
	/** Assistant messages this agent has produced so far in its session. */
	readonly step: number;
	/** Every message's text in the agent's context, joined (prompts, tool results, delivered forum lines). */
	readonly seen: string;
	/** The text of the last tool results it received, in call order (empty on the first step). */
	readonly lastResults: readonly { readonly tool: string; readonly text: string; readonly isError: boolean }[];
	/** Every tool call this agent has made so far in its session, in order (added in M4; lets a script stay stateless). */
	readonly made: readonly ScriptedCall[];
}

/** A scripted agent. It decides from what it has been sent, never from timing. */
export type AgentScript = (turn: ScriptTurn) => ScriptAction;

/** One tool call as an action. */
export function call(tool: string, input?: { readonly [key: string]: JsonValue }): ScriptAction {
	return { calls: [{ tool, input: input ?? {} }] };
}
/** Several tool calls in one model response. */
export function calls(...items: readonly ScriptedCall[]): ScriptAction {
	return { calls: items };
}
/** A final text answer (ends the agent's turn). */
export function say(text: string): ScriptAction {
	return { text };
}

/** Options of a scripted trial. */
export interface ScriptedTrialOptions {
	/** The version folder to run (e.g. `new URL("..", import.meta.url)` from a rule test). */
	readonly versionDir: string | URL;
	/** Rulebook overrides as `--set` takes them, e.g. `{ "forum.task.verify": "test_run" }` (R-25). */
	readonly set?: { readonly [sectionKey: string]: RuleValue };
	/** Rule modes as `--rule-mode` takes them (K-7a); absent means `all=enforce`. */
	readonly ruleModes?: { readonly [ruleKeyOrAll: string]: "enforce" | "describe_only" };
	/** The manager's script. */
	readonly manager: AgentScript;
	/** Member name to script; the key "*" answers for any member without its own script. */
	readonly members?: { readonly [name: string]: AgentScript };
	/** Files of the scratch git repository the trial runs in. Default: a README. */
	readonly repoFiles?: { readonly [path: string]: string };
	/** The task instruction. Default: "Do the task." */
	readonly instruction?: string;
	/** Trial wall clock in seconds (default 120). */
	readonly wallClockSec?: number;
	/** Commit policy (default "commit"). */
	readonly commitPolicy?: "commit" | "leave";
}

/** A schema 2 trace event (`forum.jsonl`); the full shapes are in kernel/test/trace.schema.json. */
export interface TraceEvent {
	readonly seq: number;
	readonly at: string;
	readonly kind: string;
	readonly [field: string]: unknown;
}

/** A rule-decision event: `decision`, `notification` or `routing` (TR-4a). */
export interface RuleDecisionEvent extends TraceEvent {
	readonly kind: "decision" | "notification" | "routing";
	readonly rule: string;
	readonly value: RuleValue;
	readonly hook: HookName;
	readonly effect: DecisionEffectName;
	readonly task: string | null;
	readonly thread: string | null;
	readonly thread_type: string | null;
	readonly member: string | null;
	readonly reason: string;
}

/** A `rule_error` event. */
export interface RuleErrorEvent extends TraceEvent {
	readonly kind: "rule_error";
	readonly rule: string;
	readonly hook: HookName;
	readonly code: string;
	readonly message: string;
}

/** The parts of a schema 2 `summary.json` a rule test usually reads; the rest is in trace.schema.json. */
export interface TrialSummary {
	readonly valid: boolean;
	readonly validity: "valid" | "rule_invalid" | "infra_invalid";
	readonly rule_errors: number;
	readonly end_reason: string;
	readonly [field: string]: unknown;
}

/** Filter for rule-decision events; every field given must match. */
export interface DecisionFilter {
	readonly rule?: string;
	readonly hook?: HookName;
	readonly effect?: DecisionEffectName;
	readonly member?: string;
	readonly task?: string;
}

/** A finished scripted trial. */
export interface ScriptedTrial {
	/** The trial folder (holds `summary.json`, `forum.jsonl`, `sessions/`). */
	readonly outDir: string;
	/** The scratch repository after the trial. */
	readonly repo: string;
	/** Every `forum.jsonl` event, in order. */
	readonly events: readonly TraceEvent[];
	readonly summary: TrialSummary;
	/** Rule-decision events matching the filter, in order. */
	decisions(filter?: DecisionFilter): readonly RuleDecisionEvent[];
	/** `rule_error` events, in order. */
	ruleErrors(): readonly RuleErrorEvent[];
	/** Events of one kind, in order. */
	eventsOf(kind: string): readonly TraceEvent[];
}

/**
 * Runs one forum trial with scripted agents on pi's faux provider against the version folder, in a scratch
 * git repository and a scratch output folder, and returns its trace. The kernel's own scripted smoke trial
 * (`--faux smoke`, C-10) uses the same machinery.
 */
export async function runScriptedTrial(options: ScriptedTrialOptions): Promise<ScriptedTrial> {
	const versionDir = options.versionDir instanceof URL ? fileURLToPath(options.versionDir) : resolve(options.versionDir);
	if (!existsSync(join(versionDir, "rulebook.yaml"))) throw new Error(`runScriptedTrial: ${versionDir} is not a version folder (no rulebook.yaml)`);
	const machinery = (await import(scriptedTrialModule())) as ScriptedTrialMachinery;
	const { outDir, repo } = await machinery.runFauxTrial({
		versionDir,
		set: setArguments(options.set ?? {}),
		ruleModes: ruleModeArguments(options.ruleModes),
		scripts: { manager: options.manager, ...(options.members !== undefined ? { members: options.members } : {}) },
		repoFiles: options.repoFiles ?? { "README.md": "A scratch repository for a scripted trial.\n" },
		instruction: options.instruction ?? "Do the task.",
		wallClockSec: options.wallClockSec ?? 120,
		commitPolicy: options.commitPolicy ?? "commit",
	});
	return scriptedTrialOf(outDir, repo);
}

/**
 * Reads a finished trial folder (`forum.jsonl`, `summary.json`) as a ScriptedTrial. Exported for tests that run a
 * forum trial another way (the CLI's `--faux smoke`) and want the same accessors.
 */
export function readScriptedTrial(outDir: string, repo: string): ScriptedTrial {
	return scriptedTrialOf(outDir, repo);
}

// ---------------------------------------------------------------------------------------------------------
// Implementation (not exported)
// ---------------------------------------------------------------------------------------------------------

/** The harness clock: every default time (event `at`, `clock.now`, `spawned_at`, ...). */
const HARNESS_NOW = "2026-12-02T12:00:00.000Z";

interface Loaded {
	readonly rule: Rule;
	readonly info: RuleInfo;
	/** Set for a Rule from loadRuleFile: its handlers run in the sandbox. */
	readonly sandbox: SandboxRule | null;
}

/** Factory or Rule object -> its validated form. */
const loaded = new WeakMap<object, Loaded>();
/** State views built by makeState -> the plain data behind them (what the sandbox receives). */
const stateData = new WeakMap<object, StateData>();

function asLoadError(e: unknown): RuleLoadError {
	if (e instanceof RuleLoadError) return e;
	if (e instanceof RuleConfigError) return new RuleLoadError(e.message, e.file, e.key);
	return new RuleLoadError(`rule: ${e instanceof Error ? e.message : String(e)}`);
}

/** A natively built rule as the plain declaration the registry validates. */
function nativeDeclaration(rule: unknown): RuleDeclaration {
	const r = (typeof rule === "object" && rule !== null ? rule : {}) as { readonly [k: string]: unknown };
	const on = r.on;
	const onIsObject = typeof on === "object" && on !== null && !Array.isArray(on);
	const hooks: string[] = [];
	const bad: string[] = [];
	if (onIsObject) for (const [k, h] of Object.entries(on)) (typeof h === "function" ? hooks : bad).push(k);
	return {
		key: r.key,
		scope: r.scope,
		enforcement: r.enforcement,
		value: r.value,
		default: r.default,
		describe: typeof r.describe === "function" ? null : r.describe,
		describe_is_function: typeof r.describe === "function",
		on_is_object: onIsObject,
		hooks,
		bad_handlers: bad,
	};
}

function registerNative(rule: unknown): Loaded {
	if (typeof rule !== "object" || rule === null) throw new RuleLoadError("rule: the factory did not return a rule declaration object");
	let info: RuleInfo;
	try {
		info = validateDeclaration(nativeDeclaration(rule), null, (v) => ((rule as Rule).describe as (value: RuleValue) => unknown)(v));
	} catch (e) {
		throw asLoadError(e);
	}
	const l: Loaded = { rule: rule as Rule, info, sandbox: null };
	loaded.set(rule, l);
	return l;
}

function resolveFactory(factory: RuleFactory<RuleValue> | ((...args: never[]) => unknown)): Loaded {
	const known = loaded.get(factory);
	if (known !== undefined) return known;
	let rule: unknown;
	try {
		rule = (factory as RuleFactory<RuleValue>)(makeEffectConstructors());
	} catch (e) {
		throw new RuleLoadError(`rule: the factory threw: ${thrownText(e, RULE_TEXT_MAX_CHARS)}`);
	}
	const l = registerNative(rule);
	loaded.set(factory, l);
	return l;
}

function resolveAny<V extends RuleValue>(rule: Rule<V> | RuleFactory<V>): Loaded {
	if (typeof rule === "function") return resolveFactory(rule as unknown as RuleFactory<RuleValue>);
	return loaded.get(rule) ?? registerNative(rule);
}

/** R-8a and R-7: a thread_type-only rule is not called for an event that resolves to no thread type. */
function inScope(info: { readonly scope: readonly Scope[] }, event: EventBase<HookName>): boolean {
	if (info.scope.includes("forum")) return true;
	if (["trial.start", "trial.end", "plan.submit", "plan.amend", "clock.tick"].includes(event.hook)) return false;
	if (event.hook === "thread.create") return true;
	return event.thread !== null;
}

function isFullEvent(event: unknown): boolean {
	return typeof event === "object" && event !== null && typeof (event as { hook?: unknown }).hook === "string";
}

function isStateView(state: unknown): state is StateView {
	return typeof state === "object" && state !== null && typeof (state as { posts?: unknown }).posts === "function";
}

/** The plain data behind a state view (exact for makeState's views; rebuilt through the helpers otherwise). */
function dataOf(view: StateView): StateData {
	const known = stateData.get(view);
	if (known !== undefined) return known;
	const posts: { [id: string]: readonly PostMeta[] } = {};
	const toolCalls: { [name: string]: readonly ToolCallRecord[] } = {};
	for (const id of Object.keys(view.threads)) posts[id] = view.posts(id);
	for (const name of [view.manager, ...Object.keys(view.members)]) toolCalls[name] = view.toolCalls(name);
	return {
		clock: view.clock,
		manager: view.manager,
		limits: view.limits,
		plan: view.plan,
		members: view.members,
		threads: view.threads,
		usage: view.usage,
		requests: view.requests,
		decisions: view.decisions,
		rulebook: view.rulebook,
		posts,
		tool_calls: toolCalls,
		effects: {},
	};
}

function summarize<H extends HookName>(called: boolean, effects: readonly Effect[], errors: readonly RuleFault[], ms: number): HandlerOutcome<H> {
	const refusal = (effects.find((e) => e.effect === "refuse") as RefuseEffect | undefined) ?? null;
	const deferral = (effects.find((e) => e.effect === "defer") as DeferEffect | undefined) ?? null;
	const routing = (effects.find((e) => e.effect === "route") as RouteEffect | undefined) ?? null;
	return deepFreeze({
		called,
		effects: [...effects] as AcceptedEffect<H>[],
		outcome: refusal !== null ? "refuse" : deferral !== null ? "defer" : "allow",
		reason: refusal?.reason ?? null,
		refusal,
		deferral,
		notifications: effects.filter((e): e is NotifyEffect => e.effect === "notify"),
		routing,
		errors: [...errors],
		ms,
	});
}

/** The hook's own event fields, at their defaults (strings empty, lists empty, booleans false, numbers 0). */
function hookDefaults(hook: HookName): { readonly [field: string]: unknown } {
	switch (hook) {
		case "trial.end":
			return { open_tasks: [] };
		case "plan.submit":
			return { plan: { tasks: [], team: [], threads: [] } };
		case "plan.amend":
			return {
				change: {
					kind: "add_task",
					task: { id: "", title: "", goal: "", instructions: "", owner: null, collaborators: [], depends_on: [], files: [], labels: [] },
				},
			};
		case "task.assign":
			return { assignee: "", previous_owner: null, claim: false };
		case "task.start":
			return { member: "", open_dependencies: [] };
		case "task.close":
			return { summary: "", evidence: null, owner: null };
		case "member.spawn":
			return { members: [], count: 0, cause: "task" };
		case "member.resume":
			return { member: "", cause: "" };
		case "member.idle":
			return { member: "", consecutive: 0, last_text: "" };
		case "thread.create":
			return { type: "", title: "", goal: "", tasks: [] };
		case "thread.join":
			return { member: "", cause: "self" };
		case "thread.post":
			return { text: "", mentions: [], kind: "note" };
		case "thread.close":
			return { summary: "" };
		case "message.route":
			return {
				message: { kind: "post", seq: 0, thread: "", post: { id: "", author: "", at: HARNESS_NOW, kind: "note", mentions: [], chars: 0 } },
				routing: { deliver: [], queue: [] },
			};
		case "tool.call":
			return { tool: "", input: {}, paths: [], mutating: false };
		case "tool.result":
			return { tool: "", input: {}, paths: [], paths_exact: false, is_error: false, output_head: "" };
		case "usage.update":
			return { delta_usd: 0 };
		case "clock.tick":
			return { elapsed_sec: 0 };
		default:
			return {};
	}
}

/** The base rulebook of P1 03 section 9, used when no version rulebook can be found (StateInit.rulebook). */
const BASE_RULEBOOK: RulebookView = {
	name: "base-1",
	description:
		"Manager-led forum with a plan of tasks, a general thread and work threads. The manager plans, assigns and verifies and does not edit files; members own tasks.",
	limits: { usd_per_trial: 10, wall_clock_sec: 9000 },
	forum: {
		"manager.edits": false,
		workspace: "shared",
		"team.min": 3,
		"team.max": 6,
		"team.max_live": 4,
		"team.spawn": "on_assign",
		"plan.amend": "manager",
		"task.assign": "manager",
		"task.start": "any",
		"task.close": "self",
		"task.files": "none",
		"thread.create": "manager",
		"thread.read": "all",
		"thread.post": "all",
		"member.idle": "quiet",
		"member.idle_turns": 3,
		"request.timeout_sec": 600,
		"trial.end": "manager",
		"role.tools": "enforce",
	},
	thread_types: {
		general: {
			description: "Whole-team channel for questions, notices and requests. Opened at the start; everyone is in it.",
			auto_open: true,
			auto_join: true,
			"thread.join": "open",
			"thread.notify": "mentions",
			"thread.tools": "inherit",
			"thread.max_members": null,
		},
		work: {
			description: "Discussion of one or more tasks between their owners and the manager.",
			auto_open: false,
			auto_join: false,
			"thread.join": "assigned",
			"thread.notify": "all",
			"thread.tools": "inherit",
			"thread.max_members": null,
		},
	},
	norms: "",
};

const THIS_FILE = fileURLToPath(import.meta.url);
const rulebookCache = new Map<string, RulebookView>();

/** The file of the first stack frame outside this module (the test file, or a helper beside it). */
function callerFile(): string | null {
	const stack = new Error().stack ?? "";
	for (const line of stack.split("\n").slice(1)) {
		const m = /\(?((?:file:\/\/)?\/[^():]+):\d+:\d+\)?\s*$/.exec(line.trim());
		if (m === null) continue;
		const file = m[1]!.startsWith("file://") ? fileURLToPath(m[1]!) : m[1]!;
		if (file !== THIS_FILE) return file;
	}
	return process.argv[1] ?? null;
}

/** The default rulebook of a state view: `../rulebook.yaml` of the test file, else v000-base's, else section 9's. */
function defaultRulebook(): RulebookView {
	const caller = callerFile();
	const candidates = [
		...(caller !== null ? [join(dirname(caller), "..", "rulebook.yaml")] : []),
		join(dirname(THIS_FILE), "..", "..", "versions", "v000-base", "rulebook.yaml"),
	];
	for (const file of candidates) {
		if (!existsSync(file)) continue;
		let view = rulebookCache.get(file);
		if (view === undefined) {
			view = readRulebookView(file);
			rulebookCache.set(file, view);
		}
		return view;
	}
	return BASE_RULEBOOK;
}

function mergeRulebook(base: RulebookView, over: Partial<RulebookView> | undefined): RulebookView {
	if (over === undefined) return structuredClone(base);
	const types: { [t: string]: RulebookView["thread_types"][string] } = { ...structuredClone(base.thread_types) };
	for (const [t, v] of Object.entries(over.thread_types ?? {})) types[t] = { ...(types[t] ?? {}), ...v };
	return {
		name: over.name ?? base.name,
		description: over.description ?? base.description,
		limits: { ...base.limits, ...(over.limits ?? {}) },
		forum: { ...structuredClone(base.forum), ...(over.forum ?? {}) },
		thread_types: types,
		norms: over.norms ?? base.norms,
	};
}

const last = <T>(list: readonly T[] | undefined): T[] => (list ?? []).slice(-STATE_HISTORY_MAX);

/** The plain data of makeState: an empty trial at its start, with what the test sets. */
function stateDataFrom(init: StateInit): StateData {
	const rulebook = mergeRulebook(defaultRulebook(), init.rulebook);
	const clock = { now: HARNESS_NOW, started_at: HARNESS_NOW, elapsed_sec: 0, ...(init.clock ?? {}) };
	const now = clock.now;
	const manager = init.manager ?? "manager";
	const spent = init.limits?.spent_usd ?? 0;
	const usd = init.limits?.usd_per_trial !== undefined ? init.limits.usd_per_trial : rulebook.limits.usd_per_trial;
	const wall = init.limits?.wall_clock_sec !== undefined ? init.limits.wall_clock_sec : rulebook.limits.wall_clock_sec;
	const limits: LimitsView = {
		usd_per_trial: usd,
		wall_clock_sec: wall,
		spent_usd: spent,
		remaining_usd: usd === null ? null : usd - spent,
		remaining_sec: wall === null ? null : Math.max(0, wall - clock.elapsed_sec),
		...(init.limits ?? {}),
	};
	const tasks: { [id: string]: TaskView } = {};
	for (const t of init.plan?.tasks ?? [])
		tasks[t.id] = {
			title: "",
			goal: "",
			labels: [],
			owner: null,
			collaborators: [],
			depends_on: [],
			files: [],
			thread: null,
			state: "pending",
			created_by: manager,
			started_at: null,
			closed_at: null,
			closed_by: null,
			summary: null,
			evidence: null,
			reopened: 0,
			...t,
		};
	const members: { [name: string]: MemberView } = {};
	for (const m of init.members ?? [])
		members[m.name] = {
			role_card: null,
			persona: "",
			state: "working",
			current_task: null,
			tasks_done: [],
			tasks_touched: [],
			files_touched: [],
			spawned_at: now,
			last_active_at: now,
			idle_turns: 0,
			...m,
		};
	const posts: { [id: string]: PostMeta[] } = {};
	for (const [id, list] of Object.entries(init.posts ?? {})) posts[id] = last(list);
	const firstType = Object.keys(rulebook.thread_types)[0] ?? LEGACY_THREAD_TYPE;
	const threads: { [id: string]: ThreadView } = {};
	for (const t of init.threads ?? []) {
		const all = init.posts?.[t.id] ?? [];
		const postsBy: { [author: string]: number } = {};
		for (const p of all) postsBy[p.author] = (postsBy[p.author] ?? 0) + 1;
		threads[t.id] = {
			type: firstType,
			title: "",
			goal: "",
			owner: manager,
			participants: [],
			tasks: [],
			status: "open",
			posts: all.length,
			posts_by: postsBy,
			last_post_at: all.length > 0 ? all[all.length - 1]!.at : null,
			opened_at: now,
			...t,
		};
	}
	const toolCalls: { [name: string]: ToolCallRecord[] } = {};
	for (const [name, list] of Object.entries(init.toolCalls ?? {}))
		toolCalls[name] = last(
			list.map((c, i) => ({ seq: i + 1, at: now, paths: [], mutating: false, is_error: false, exit_code: null, task: null, command: "", ...c })),
		);
	const effects: { [key: string]: EffectRecord[] } = {};
	for (const [key, list] of Object.entries(init.effects ?? {})) effects[key] = last(list);
	const zero = { usd: 0, llm_calls: 0, elapsed_sec: 0 };
	return structuredClone({
		clock,
		manager,
		limits,
		plan: { revision: init.plan?.revision ?? 0, submitted: init.plan?.submitted ?? false, tasks },
		members,
		threads,
		usage: { trial: zero, by_member: {}, by_task: {}, ...(init.usage ?? {}) },
		requests: [...(init.requests ?? [])],
		decisions: last(init.decisions),
		rulebook,
		posts,
		tool_calls: toolCalls,
		effects,
	});
}

// ---- scripted trials (level 2)

/** What the scripted-trial machinery (faux.ts runFauxTrial) is called with; faux.ts FauxTrialOptions mirrors it. */
interface ScriptedTrialMachinery {
	runFauxTrial(o: {
		readonly versionDir: string;
		readonly set: readonly string[];
		readonly ruleModes: readonly string[];
		readonly scripts: { readonly manager: AgentScript; readonly members?: { readonly [name: string]: AgentScript } };
		readonly repoFiles: { readonly [path: string]: string };
		readonly instruction: string;
		readonly wallClockSec: number;
		readonly commitPolicy: "commit" | "leave";
	}): Promise<{ readonly outDir: string; readonly repo: string }>;
}

/**
 * The module that runs scripted trials (faux.ts, which reaches trial.ts, pi and the rest of the runtime). The
 * specifier is computed at run time on purpose: the lints read only literal specifiers, so testing.ts's import
 * closure (no package import, type-checks without node_modules) and the rule machinery's (sandbox, registry,
 * state, api, testing and constants only) stay as they are; the trial is loaded only when a scripted trial runs.
 */
export function scriptedTrialModule(): string {
	return new URL(["faux", "ts"].join("."), import.meta.url).href;
}

/** A rulebook value as `--set` takes it: a YAML scalar (a string that would read as another type is quoted). */
function setValueText(value: RuleValue): string {
	if (value === null || typeof value === "boolean" || typeof value === "number") return String(value);
	if (typeof value === "object") return JSON.stringify(value);
	const plain = value !== "" && !/^(?:null|~|true|false|yes|no|on|off|y|n)$/i.test(value) && !/^[-+.\d]/.test(value) && !/[:#{}[\],&*!|>'"%@`]/.test(value) && value.trim() === value;
	return plain ? value : JSON.stringify(value);
}

function setArguments(set: { readonly [sectionKey: string]: RuleValue }): string[] {
	return Object.entries(set).map(([key, value]) => `${key}=${setValueText(value)}`);
}

function ruleModeArguments(modes: ScriptedTrialOptions["ruleModes"]): string[] {
	if (modes === undefined) return [];
	return Object.entries(modes).map(([key, mode]) => `${key}=${mode}`);
}

function readJsonLines(file: string): TraceEvent[] {
	if (!existsSync(file)) return [];
	return readFileSync(file, "utf8")
		.split("\n")
		.filter((l) => l.trim() !== "")
		.map((l) => JSON.parse(l) as TraceEvent);
}

const DECISION_KINDS = new Set(["decision", "notification", "routing"]);

function scriptedTrialOf(outDir: string, repo: string): ScriptedTrial {
	const events = Object.freeze(readJsonLines(join(outDir, FORUM_LOG_FILE)));
	const summaryFile = join(outDir, SUMMARY_FILE);
	if (!existsSync(summaryFile)) throw new Error(`runScriptedTrial: the trial wrote no ${SUMMARY_FILE} in ${outDir}`);
	const summary = JSON.parse(readFileSync(summaryFile, "utf8")) as TrialSummary;
	const matchesFilter = (e: RuleDecisionEvent, f: DecisionFilter): boolean =>
		(f.rule === undefined || e.rule === f.rule) &&
		(f.hook === undefined || e.hook === f.hook) &&
		(f.effect === undefined || e.effect === f.effect) &&
		(f.member === undefined || e.member === f.member) &&
		(f.task === undefined || e.task === f.task);
	return {
		outDir,
		repo,
		events,
		summary,
		decisions: (filter) => events.filter((e): e is RuleDecisionEvent => DECISION_KINDS.has(e.kind)).filter((e) => matchesFilter(e, filter ?? {})),
		ruleErrors: () => events.filter((e): e is RuleErrorEvent => e.kind === "rule_error"),
		eventsOf: (kind) => events.filter((e) => e.kind === kind),
	};
}

function brief<H extends HookName>(outcome: HandlerOutcome<H>): string {
	return JSON.stringify({ called: outcome.called, outcome: outcome.outcome, reason: outcome.reason, effects: outcome.effects, errors: outcome.errors });
}

function fail<H extends HookName>(message: string, outcome: HandlerOutcome<H>, expected: string): never {
	throw new AssertionError({ message: `${message}; got ${brief(outcome)}`, actual: outcome.outcome, expected, operator: "outcome" });
}

function matches(text: string, pattern: string | RegExp): boolean {
	return typeof pattern === "string" ? text === pattern : pattern.test(text);
}

function describeMatch(pattern: string | RegExp): string {
	return typeof pattern === "string" ? `equal ${JSON.stringify(pattern)}` : `match ${String(pattern)}`;
}
