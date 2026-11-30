// The rule-test harness (P1 03 R-15; P1 04 C-11a; P1 07 E-9 guide 02 and E-12).
//
// Frozen signatures, API_VERSION 1 (milestone MC, WC.2). This file declares the exported surface only; the
// kernel implements it in W1.4 (handler level, from M1) and W4.18 (scripted-trial level, from M4). A rule's
// sibling test file `<key>.test.ts` imports from here and runs under `node --test`.
//
// Two levels:
//   1. Handler level: build an event and a state view, call one handler of a rule with a value, and assert
//      the effects it returned.
//   2. Scripted-trial level: run a whole forum trial with scripted agents against a version folder, then
//      assert on its trace (forum.jsonl events) and summary.json.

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

// ---------------------------------------------------------------------------------------------------------
// Loading a rule
// ---------------------------------------------------------------------------------------------------------

/** Thrown when a rule declaration is invalid; `message` names the problem as the registry does (R-16). */
export declare class RuleLoadError extends Error {
	readonly file: string | null;
	readonly key: string | null;
}

/**
 * Calls the factory with the kernel's effect constructors and validates the declaration as the registry
 * does: key, scope, enforcement, value spec, default in the spec, a `describe` sentence per enum value
 * within DESCRIBE_MAX_CHARS (kernel/src/constants.ts, W1.2), and only known hook names in `on` (R-12 to R-14, R-16). Throws RuleLoadError.
 */
export declare function loadRule<V extends RuleValue>(factory: RuleFactory<V>): Rule<V>;

/**
 * Loads a rule file the way the kernel does at trial start: as text, through the rule sandbox (R-16b), with
 * the static checks of R-10 and R-11. Use it to prove the file loads in the sandbox, not only under Node.
 * Throws RuleLoadError naming the file.
 */
export declare function loadRuleFile(path: string | URL): Rule;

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
export declare function makeEvent<H extends HookName>(hook: H, fields?: EventInit<H>): HookEvents[H];

/** Shorthand for the actor of an event. */
export declare function member(name: string): Actor;
/** The manager actor, `{ name: "manager", role: "manager" }`. */
export declare function manager(): Actor;
/** The kernel actor, `{ name: "kernel", role: "kernel" }`. */
export declare function kernel(): Actor;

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
export declare function makeState(init?: StateInit): StateView;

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
export declare function callHandler<H extends HookName, V extends RuleValue>(
	rule: Rule<V> | RuleFactory<V>,
	hook: H,
	event: HookEvents[H] | EventInit<H>,
	state: StateView | StateInit,
	value: V,
): HandlerOutcome<H>;

/**
 * The value a rule receives for an event under a rulebook, by the scope rules R-5 to R-8b; undefined when
 * the rule is not called (a thread-type-only rule and a null thread).
 */
export declare function resolveValue<V extends RuleValue>(
	rule: Rule<V> | RuleFactory<V>,
	event: EventBase<HookName>,
	rulebook: RulebookView,
): V | undefined;

/** Every value a test should cover: each enum value, true and false, or for int the bounds, the default and null if nullable. */
export declare function valuesOf<V extends RuleValue>(rule: Rule<V> | RuleFactory<V>): readonly V[];

/** The `describe` sentence for a value, as the reference guide prints it. */
export declare function describeValue<V extends RuleValue>(rule: Rule<V> | RuleFactory<V>, value: V): string;

// Assertions. Each throws an AssertionError (node:assert) with the outcome in its message.

/** The outcome is allow and no effect other than allow was returned (notify included). */
export declare function assertAllows<H extends HookName>(outcome: HandlerOutcome<H>, message?: string): void;
/** The outcome is refuse, optionally with a reason equal to or matching `reason`. */
export declare function assertRefuses<H extends HookName>(outcome: HandlerOutcome<H>, reason?: string | RegExp): void;
/** The outcome is defer, optionally to this approver. */
export declare function assertDefers<H extends HookName>(outcome: HandlerOutcome<H>, approver?: string): void;
/** At least one notify effect, optionally to exactly these recipients and with a text equal to or matching `text`. */
export declare function assertNotifies<H extends HookName>(outcome: HandlerOutcome<H>, recipients?: readonly string[], text?: string | RegExp): void;
/** A route effect, optionally with exactly this routing (order-insensitive). */
export declare function assertRoutes<H extends HookName>(outcome: HandlerOutcome<H>, routing?: Partial<Routing>): void;
/** No handler error (F-11, F-12). */
export declare function assertNoErrors<H extends HookName>(outcome: HandlerOutcome<H>): void;

/** One event and state view to try a rule's default on. */
export type NoOpCase = {
	readonly [H in HookName]: { readonly hook: H; readonly event?: EventInit<H>; readonly state?: StateInit };
}[HookName];

/**
 * R-3 and R-15 for a rule added after v000-base: every handler, called under the rule's default value,
 * returns allow (or nothing) and no other effect. Each hook the rule handles is tried with a default event
 * and an empty state, then with every case given.
 */
export declare function assertNoOpDefault<V extends RuleValue>(rule: Rule<V> | RuleFactory<V>, cases?: readonly NoOpCase[]): void;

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
}

/** A scripted agent. It decides from what it has been sent, never from timing. */
export type AgentScript = (turn: ScriptTurn) => ScriptAction;

/** One tool call as an action. */
export declare function call(tool: string, input?: { readonly [key: string]: JsonValue }): ScriptAction;
/** Several tool calls in one model response. */
export declare function calls(...items: readonly ScriptedCall[]): ScriptAction;
/** A final text answer (ends the agent's turn). */
export declare function say(text: string): ScriptAction;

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
export declare function runScriptedTrial(options: ScriptedTrialOptions): Promise<ScriptedTrial>;
