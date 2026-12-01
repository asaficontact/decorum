// The trial's trace as the runtime writes it: summary.json and runtime.log lines; from M4 (stream D) forum mode's
// schema 2 trace: forum.jsonl through TraceLog (TR-1..TR-4a), summary.json schema 2 (buildSummary2, TR-5), validity
// (TR-5, TR-7), and the fold of forum.jsonl the summary's counts must equal. kernel/test/trace.schema.json is the
// authority on every shape here. The comparison modes' trace is frozen in modes/legacy_trace.ts (W4.19).
// 02-architecture.md section 6.

import { createHash } from "node:crypto";
import { appendFileSync, mkdirSync, readFileSync } from "node:fs";
import { basename, dirname, join, relative } from "node:path";
import type { Usage } from "./agents.ts";
import { modelId } from "./agents.ts";
import {
	DESCRIBE_MAX_CHARS,
	HANDLER_TIMEOUT_MS,
	MANAGER,
	MANAGER_WAKES_MAX,
	MODEL_RETRIES_MAX,
	NOTIFY_MAX_PER_TRIAL,
	NOTIFY_MIN_GAP_SEC,
	RULE_LOAD_TIMEOUT_MS,
	RULE_TEXT_MAX_CHARS,
	STATE_HISTORY_MAX,
	THREAD_TYPES_MAX,
	TICK_SEC,
	TYPE_DESCRIPTION_MAX_CHARS,
	VERSION,
	WAIT_DEFAULT_SEC,
	WAIT_MAX_SEC,
	WAIT_MIN_SEC,
} from "./constants.ts";
import type { Actor, HookName, IsoTime, JoinCause, MemberState, PlanChangeKind, PostKind, RuleValue, RulebookView, TaskState } from "./api.ts";
import { API_VERSION } from "./api.ts";
import { EMPTY_SHA256, hashKernel, hashVersion } from "./hash.ts";
import { parseManifest } from "./manifest.ts";
import type { ForumRuntime, Summary } from "./trial.ts";
import { headSha } from "./workspace.ts";

/** The comparison modes' summary.json (frozen in modes/legacy_trace.ts, W4.19). */
export { buildLegacySummary } from "./modes/legacy_trace.ts";
export type { LegacySummary, LegacySummaryInputs } from "./modes/legacy_trace.ts";

export function buildSummary(rt: ForumRuntime, x: { startedIso: string; baseSha: string | null; endReason: string; autoCommitted: boolean; commitsUndone: number }): Summary {
	const agents = [...rt.agents.values()];
	const sum = (f: (u: Usage) => number) => agents.reduce((s, a) => s + f(a.usage), 0);
	const refusals = rt.forum.events.flatMap((e) => (e.kind === "refusal" ? [{ agent: e.agent, tool: e.tool, rule: e.rule, reason: e.reason, at: e.at }] : []));
	const endMs = rt.o.now();
	return {
		decorum_version: VERSION,
		mode: rt.o.mode,
		rulebook: rt.rulebook,
		models: {
			authority: modelId(rt.o.authorityModel),
			worker: rt.o.mode === "single" ? null : modelId(rt.o.workerModel),
			authority_thinking: rt.o.authorityThinking,
			worker_thinking: rt.o.mode === "single" ? null : rt.o.workerThinking,
		},
		repo: rt.o.repo,
		started_at: x.startedIso,
		ended_at: new Date(endMs).toISOString(),
		duration_sec: Math.round((endMs - rt.startedAtMs) / 100) / 10,
		end_reason: x.endReason,
		base_sha: x.baseSha,
		final_sha: headSha(rt.o.repo),
		auto_committed: x.autoCommitted,
		commit_policy: rt.o.commitPolicy,
		commits_undone: x.commitsUndone,
		cost_usd: sum((u) => u.costUsd),
		tokens: { input: sum((u) => u.input), output: sum((u) => u.output), cache_read: sum((u) => u.cacheRead), cache_write: sum((u) => u.cacheWrite) },
		llm_calls: sum((u) => u.llmCalls),
		authority_wakes: rt.authorityWakes,
		agents: agents.map((a) => {
			const asg = a.role !== "authority" ? rt.forum.assignmentOf(a.name) : undefined;
			return {
				name: a.name,
				role: a.role,
				model: a.model,
				thinking: a.thinking,
				cwd: a.cwd,
				branch: a.branch ?? null,
				session_file: a.session.sessionFile ? relative(rt.o.outDir, a.session.sessionFile) : null,
				usage: a.usage,
				assignment: asg ? { thread: asg.thread, persona: asg.persona, instructions: asg.instructions, status: asg.status, summary: asg.summary, evidence: asg.evidence } : null,
				errors: a.errors,
			};
		}),
		forum: {
			threads: rt.forum.threads().length,
			posts: rt.forum.events.filter((e) => e.kind === "post").length,
			assignments: rt.forum.assignments().length,
			refusals: refusals.length,
			events: rt.forum.events.length,
		},
		refusals,
		evomas: rt.evomas,
		errors: rt.errors,
	};
}

export function log(rt: ForumRuntime, line: string): void {
	rt.o.log(`[${new Date(rt.o.now()).toISOString()}] ${line}`);
}

export function errorText(e: unknown): string {
	return e instanceof Error ? e.message : String(e);
}

// =========================================================================================================
// Forum v2 trace: schema 2 events and summary (stream D). Shapes follow kernel/test/trace.schema.json
// ($defs.ev_* and $defs.summary); the JSON schema is the authority (test/trace-schema.test.ts checks it).
// =========================================================================================================

/** The `effect` words of the trace (TR-4a). */
export type TraceEffect = "allow" | "refuse" | "defer" | "notify" | "route";
export type RequestState = "pending" | "approved" | "rejected" | "approved_then_refused" | "expired";
export type ValidityName = "valid" | "rule_invalid" | "infra_invalid";
export type InfraReason = "kernel_crash" | "signal" | "model_api";
export type EndReason2 = "manager_done" | "manager_wake_limit" | "limits.usd_per_trial" | "limits.wall_clock_sec" | "signal" | "error";

/** $defs.task: a task as the trace and summary.json write it. */
export interface TraceTask {
	id: string;
	title: string;
	goal?: string;
	instructions?: string;
	labels?: string[];
	owner: string | null;
	collaborators?: string[];
	depends_on: string[];
	files?: string[];
	thread: string | null;
	state: TaskState;
	created_by?: string;
	created_at?: IsoTime;
	started_at?: IsoTime | null;
	closed_at?: IsoTime | null;
	closed_by?: string | null;
	summary?: string | null;
	evidence?: string | null;
	reopened?: number;
}

/** $defs.plan. */
export interface TracePlan {
	revision: number;
	tasks: TraceTask[];
	team: Array<{ name: string; role_card: string | null; persona: string | null }>;
	threads?: Array<{ type: string; title: string; goal: string; tasks: string[] }>;
}

/** $defs.thread. */
export interface TraceThread {
	id: string;
	type: string;
	title: string;
	goal?: string;
	owner: string;
	participants: string[];
	tasks: string[];
	status: "open" | "closed";
	opened_at?: IsoTime;
	closed_at?: IsoTime | null;
	closing_summary?: string | null;
}

/** $defs.post. */
export interface TracePost {
	id: string;
	thread: string;
	author: string;
	text: string;
	kind: PostKind;
	mentions: string[];
	at?: IsoTime;
}

/** $defs.rulebook: the resolved rulebook as the trace writes it (its `description` too, as the fixture trials carry it). */
export type TraceRulebook = Pick<RulebookView, "name" | "limits" | "forum" | "thread_types" | "norms"> & { description?: string };

/** $defs.action_fields: who acted, on which task and thread (all optional in the schema). */
export interface ActionFields {
	actor?: Actor;
	task?: string | null;
	thread?: string | null;
	thread_type?: string | null;
}

/** $defs.rule_decision_fields (TR-4a). */
export interface RuleDecisionFields {
	rule: string;
	value: RuleValue;
	hook: HookName;
	effect: TraceEffect;
	task: string | null;
	thread: string | null;
	thread_type: string | null;
	member: string | null;
	reason: string | null;
	actor?: Actor;
}

/** One schema 2 trace event (forum.jsonl), without `seq` and `at` (TraceLog sets them). */
export type NewSchema2Event =
	| { kind: "trial_started"; schema: 2; mode: "forum"; version: { name: string; sha256: string }; kernel: { version: string; sha256: string; api_version: number }; rulebook: TraceRulebook }
	| (ActionFields & { kind: "plan_submitted"; plan: TracePlan })
	| (ActionFields & { kind: "plan_amended"; revision: number; change: { kind: PlanChangeKind; [field: string]: unknown } })
	| { kind: "thread_opened" | "thread_closed"; thread: TraceThread; actor?: Actor; task?: string | null; thread_type?: string | null }
	| (Omit<ActionFields, "thread"> & { kind: "thread_joined"; thread: string; member: string; cause: JoinCause })
	| (ActionFields & { kind: "post"; post: TracePost })
	| (Omit<ActionFields, "task"> & { kind: "task_assigned"; task: string; assignee: string; previous_owner: string | null; claim: boolean })
	| (ActionFields & { kind: "member_spawned"; member: string; role_card: string | null; cwd: string; branch: string | null; spawned_by: string | null })
	| (Omit<ActionFields, "task"> & { kind: "task_started"; task: string; member: string })
	| (Omit<ActionFields, "task"> & { kind: "task_closed"; task: string; by: string; summary: string; evidence: string | null })
	| (Omit<ActionFields, "task"> & { kind: "task_stalled"; task: string; member: string; last_text: string })
	| (Omit<ActionFields, "task"> & { kind: "task_reopened" | "task_cancelled"; task: string; by: string; reason: string })
	| (RuleDecisionFields & { kind: "decision"; effect: "refuse" | "defer"; text_chars: number; tool: string | null; tool_call_id: string | null; request: string | null; also_refused: string[]; also_deferred: string[] })
	| (RuleDecisionFields & { kind: "notification"; effect: "notify"; reason: string; recipients: string[]; text: string; text_chars: number; queued: boolean; dropped: boolean })
	| (RuleDecisionFields & { kind: "routing"; hook: "message.route"; effect: "route"; message_seq: number; deliver: string[]; queue: string[] })
	| { kind: "quiescent"; waiting: string[] }
	| (ActionFields & { kind: "request_opened" | "request_closed"; request: string; state: RequestState; note: string | null; hook?: HookName; requester?: string; approver?: string; rule?: string; question?: string | null })
	| (ActionFields & { kind: "rule_error"; rule: string; hook: HookName; code: "threw" | "timeout" | "effect_not_accepted"; message: string; member?: string | null })
	| { kind: "limit_stop"; limit: string; reason: string }
	| (ActionFields & { kind: "note"; agent: string; text: string });

export type WithSeq<T> = T extends unknown ? T & { seq: number; at: IsoTime } : never;
/** One schema 2 trace event as written to forum.jsonl ($defs.event). */
export type Schema2Event = WithSeq<NewSchema2Event>;
export type Schema2Kind = Schema2Event["kind"];
/** The new event of one kind (also for the members of the union whose `kind` is a pair, e.g. `thread_closed`). */
export type EventOf<K extends Schema2Kind> = NewSchema2Event extends infer E ? (E extends { kind: infer EK } ? (K extends EK ? E & { kind: K } : never) : never) : never;
/** The kinds whose events carry $defs.action_fields (the decision kinds carry them as rule_decision_fields). */
const ACTION_KINDS: ReadonlySet<string> = new Set([
	"plan_submitted", "plan_amended", "thread_opened", "thread_closed", "thread_joined", "post", "task_assigned", "member_spawned",
	"task_started", "task_closed", "task_stalled", "task_reopened", "task_cancelled", "request_opened", "request_closed", "rule_error", "note",
]);
const ACTION_FIELD_NAMES = ["task", "thread", "thread_type"] as const;

/**
 * Forum mode's trace log (TR-1..TR-7): numbers events (`seq` from 1, `trial_started` first), stamps `at` from the
 * kernel clock, appends one JSON line to forum.jsonl, and tells subscribers. Construction is inert (no file is
 * touched until the first emit).
 */
export class TraceLog {
	readonly events: Schema2Event[] = [];
	readonly opts: { readonly logPath?: string; readonly now?: () => Date };
	private readonly listeners: Array<(ev: Schema2Event) => void> = [];
	private dirMade = false;
	constructor(opts: { readonly logPath?: string; readonly now?: () => Date } = {}) {
		this.opts = opts;
	}
	/** True once `trial_started` was emitted: the trial writes schema 2. */
	get started(): boolean {
		return this.events.length > 0;
	}
	/**
	 * Appends one event: `seq` is the next number from 1, `at` the kernel clock. TR-1: the first event is
	 * `trial_started`, and there is exactly one; anything else throws (a kernel bug, not a trial outcome).
	 */
	emit<E extends NewSchema2Event>(ev: E): WithSeq<E> {
		if (this.events.length === 0 && ev.kind !== "trial_started") throw new Error(`trace: the first event must be trial_started (TR-1), got ${ev.kind}`);
		if (this.events.length > 0 && ev.kind === "trial_started") throw new Error("trace: trial_started is emitted once, first (TR-1)");
		const at = (this.opts.now ?? (() => new Date()))().toISOString();
		const full = { seq: this.events.length + 1, at, ...ev } as unknown as WithSeq<E>;
		// $defs.action_fields: an action event always carries `task`, `thread` and `thread_type`, null when none applies
		// (the frozen fixture trials have them on every action event; W4.1 keeps every field).
		if (ACTION_KINDS.has(ev.kind)) for (const f of ACTION_FIELD_NAMES) if ((full as { [k: string]: unknown })[f] === undefined) (full as { [k: string]: unknown })[f] = null;
		this.events.push(full as unknown as Schema2Event);
		if (this.opts.logPath !== undefined) {
			if (!this.dirMade) {
				mkdirSync(dirname(this.opts.logPath), { recursive: true });
				this.dirMade = true;
			}
			appendFileSync(this.opts.logPath, JSON.stringify(full) + "\n");
		}
		for (const l of [...this.listeners]) l(full as unknown as Schema2Event);
		return full;
	}
	/** Calls `listener` with every event emitted from now on; returns the unsubscription. */
	subscribe(listener: (ev: Schema2Event) => void): () => void {
		this.listeners.push(listener);
		return () => {
			const i = this.listeners.indexOf(listener);
			if (i >= 0) this.listeners.splice(i, 1);
		};
	}
}

/**
 * Whether this trial writes schema 2 now: forum mode once `trial_started` is out. Until forum mode switches over
 * (stream C emits `trial_started` at trial start), forum mode still writes the base-0 trace through `rt.forum`; the
 * stream D call sites (limits.ts, agents.ts) branch on this, so they work on both sides of the switch. The
 * integrator may drop the base-0 branches once forum.ts no longer has them.
 */
export function traceV2(rt: Pick<ForumRuntime, "legacy" | "trace">): boolean {
	return rt.legacy === null && rt.trace.started;
}

/**
 * A kernel `note` (TR-4: a tool error that is not a rule decision; K-7 refusals; kernel messages): schema 2 once the
 * trace started, the base-0 forum's note row before that, nothing in the comparison modes (their trace is frozen).
 * `agent` is the agent the note is about, or `kernel`.
 */
export function traceNote(rt: ForumRuntime, agent: string, text: string, fields: ActionFields = {}): void {
	if (traceV2(rt)) rt.trace.emit({ kind: "note", agent, text, ...fields });
	else if (rt.legacy === null) rt.forum.note(agent, text);
}

// ---------------------------------------------------------------------------------------------------------
// Identity: the version and the kernel a trial ran (TR-1 trial_started; TR-5 summary version and kernel)
// ---------------------------------------------------------------------------------------------------------

export interface TrialIdentity {
	version: { name: string; parent: string | null; sha256: string };
	kernel: { version: string; sha256: string; api_version: number };
}

const identities = new WeakMap<object, TrialIdentity>();

/**
 * The version folder's name and parent (manifest.json), its `hash version`, and the running kernel's `hash kernel`;
 * computed once per trial. A folder without a readable manifest (a test fixture) is named after the folder.
 */
export function trialIdentity(rt: Pick<ForumRuntime, "versionDir">): TrialIdentity {
	const known = identities.get(rt);
	if (known) return known;
	const dir = rt.versionDir;
	let name = dir === null ? "(none)" : basename(dir);
	let parent: string | null = null;
	let vsha = EMPTY_SHA256;
	if (dir !== null) {
		try {
			const m = parseManifest(readFileSync(join(dir, "manifest.json"), "utf8"), join(dir, "manifest.json"));
			name = m.name;
			parent = m.parent;
		} catch {
			/* no manifest: keep the folder's name */
		}
		try {
			vsha = hashVersion(dir);
		} catch {
			/* not hashable (a fixture with links): the empty hash */
		}
	}
	let ksha = EMPTY_SHA256;
	try {
		ksha = hashKernel();
	} catch {
		/* a partial kernel tree: the empty hash */
	}
	const id: TrialIdentity = { version: { name, parent, sha256: vsha }, kernel: { version: VERSION, sha256: ksha, api_version: API_VERSION } };
	identities.set(rt, id);
	return id;
}

/** The trial's limits (K-3): the rulebook's, with the wall clock the tighter of the rulebook's and the launcher's. */
export function trialLimits(rt: Pick<ForumRuntime, "registry" | "rulebook" | "o">): { usd_per_trial: number | null; wall_clock_sec: number | null } {
	// The legacy rulebook already holds the effective wall clock (trial.ts constructor).
	if (rt.registry === null) return { usd_per_trial: rt.rulebook.budget.usd_per_trial, wall_clock_sec: rt.rulebook.budget.wall_clock_sec };
	const { usd_per_trial, wall_clock_sec } = rt.registry.rulebook.limits;
	const launcher = (rt.o as { wallClockSec?: number }).wallClockSec;
	const wall = typeof launcher === "number" ? (wall_clock_sec === null ? launcher : Math.min(wall_clock_sec, launcher)) : wall_clock_sec;
	return { usd_per_trial, wall_clock_sec: wall };
}

/** The resolved rulebook as the trace writes it ($defs.rulebook): the loaded version's (else the legacy view), limits effective. */
export function traceRulebook(rt: ForumRuntime): TraceRulebook {
	const rb = rt.registry?.rulebook ?? rt.rulebookView;
	return { name: rb.name, description: rb.description, limits: trialLimits(rt), forum: rb.forum, thread_types: rb.thread_types, norms: rb.norms };
}

/** TR-1: the first event of a forum trial; at trial start, `rt.trace.emit(trialStartedEvent(rt))`. */
export function trialStartedEvent(rt: ForumRuntime): Extract<NewSchema2Event, { kind: "trial_started" }> {
	const id = trialIdentity(rt);
	return { kind: "trial_started", schema: 2, mode: "forum", version: { name: id.version.name, sha256: id.version.sha256 }, kernel: id.kernel, rulebook: traceRulebook(rt) };
}

/** K-5: the kernel constants of 02 section 9 (and pi's retry count), by name: summary.json `kernel.constants`. */
export function kernelConstants(rt?: Pick<ForumRuntime, "o">): { [name: string]: number } {
	return {
		MANAGER_WAKES_MAX: rt?.o.maxAuthorityWakes ?? MANAGER_WAKES_MAX,
		WAIT_MIN_SEC,
		WAIT_MAX_SEC,
		WAIT_DEFAULT_SEC,
		TICK_SEC,
		HANDLER_TIMEOUT_MS,
		RULE_LOAD_TIMEOUT_MS,
		NOTIFY_MIN_GAP_SEC,
		NOTIFY_MAX_PER_TRIAL,
		RULE_TEXT_MAX_CHARS,
		DESCRIBE_MAX_CHARS,
		TYPE_DESCRIPTION_MAX_CHARS,
		STATE_HISTORY_MAX,
		THREAD_TYPES_MAX,
		MODEL_RETRIES_MAX,
	};
}

/** $defs.usage (the pi usage the kernel keeps per agent; agents.ts Usage). */
export type UsageEntry = Usage;

/** $defs.hook_counts (TR-5). */
export interface HookCounts { evaluations: number; allow: number; refuse: number; defer: number; notify: number; route: number; errors: number }
/** $defs.rule_stats (TR-5). */
export interface RuleStats {
	enforcement: "prevented" | "detected" | "prompt";
	chars: number;
	max_handler_ms: number;
	errors: number;
	probe_evaluations: number;
	by_hook: { [hook: string]: HookCounts };
}
/** $defs.member_entry (summary `members[]`; built by member_loop.ts finalizeMembers). */
export interface MemberEntry {
	name: string;
	role_card: string | null;
	state: MemberState;
	tasks: string[];
	spawned_by: string | null;
	usage: UsageEntry;
	session_file: string | null;
	system_prompt_sha256: string | null;
	rule_text_chars: number;
}

/**
 * The counters a forum trial accumulates for summary.json (ForumRuntime.stats). Writers: hooks.ts (rules,
 * rule_errors: stream B), delivery.ts (notifications_dropped: B), member_loop/forum (peak_live_members: C),
 * agents.ts (model_call_retries, edits: D). Readers: buildSummary2 (D).
 */
export interface TrialStats {
	rules: { [key: string]: RuleStats };
	rule_errors: number;
	notifications_dropped: number;
	peak_live_members: number;
	edits: { by_tool: { write: number; edit: number; bash: number } };
	model_call_retries: { total: number; exhausted: number };
}

/** Zeroed counters (the inert initial value of ForumRuntime.stats). */
export function emptyStats(): TrialStats {
	return { rules: {}, rule_errors: 0, notifications_dropped: 0, peak_live_members: 0, edits: { by_tool: { write: 0, edit: 0, bash: 0 } }, model_call_retries: { total: 0, exhausted: 0 } };
}

/** Zeroed counts of one rule on one hook. */
export function emptyHookCounts(): HookCounts {
	return { evaluations: 0, allow: 0, refuse: 0, defer: 0, notify: 0, route: 0, errors: 0 };
}

/** Zeroed stats of one rule. */
export function emptyRuleStats(enforcement: RuleStats["enforcement"]): RuleStats {
	return { enforcement, chars: 0, max_handler_ms: 0, errors: 0, probe_evaluations: 0, by_hook: {} };
}

/** $defs.summary: forum mode's summary.json, schema 2 (TR-5..TR-7). */
export interface Summary2 {
	schema_version: 2;
	mode: "forum";
	valid: boolean;
	validity: ValidityName;
	infra_reason: InfraReason | null;
	rule_mode: "enforce" | "describe_only" | "per_rule";
	rule_modes: { [key: string]: "describe_only" };
	version: { name: string; parent: string | null; sha256: string };
	kernel: { version: string; sha256: string; api_version: number; constants: { [name: string]: unknown } };
	rulebook: TraceRulebook;
	rulebook_overrides: { [key: string]: unknown };
	plan: { revision: number; tasks: TraceTask[] };
	members: MemberEntry[];
	manager?: { name: "manager"; model: string; thinking: string; session_file: string | null; usage: UsageEntry; system_prompt_sha256: string | null; rule_text_chars: number };
	peak_live_members: number;
	rules: { [key: string]: RuleStats };
	rule_errors: number;
	notifications_dropped: number;
	requests: { opened: number; approved: number; rejected: number; expired: number; approved_then_refused: number };
	edits: { by_tool: { write: number; edit: number; bash: number } };
	models: { manager: string; member: string; manager_thinking: string; member_thinking: string };
	manager_wakes: number;
	end_reason: EndReason2;
	started_at: IsoTime;
	ended_at: IsoTime;
	duration_sec: number;
	cost_usd: number;
	tokens?: { input: number; output: number; cache_read: number; cache_write: number };
	llm_calls?: number;
	model_call_retries: { total: number; exhausted: number };
	// Additive (objects are open): the repository's git outcome and the kernel's errors, as schema 1 has them.
	repo?: string;
	base_sha?: string | null;
	final_sha?: string | null;
	auto_committed?: boolean;
	commit_policy?: string;
	commits_undone?: number;
	errors?: string[];
}

// ---------------------------------------------------------------------------------------------------------
// End reasons and validity (TR-5, TR-7; D-5 rename)
// ---------------------------------------------------------------------------------------------------------

/**
 * Forum mode's `end_reason` (D-5, TR-5): the kernel's internal stop names (today's `authority_*` and `budget.*`, kept by
 * the comparison modes) in schema 2's words. Anything unknown is `error`.
 */
export function forumEndReason(reason: string): EndReason2 {
	switch (reason) {
		case "authority_done":
		case "manager_done":
			return "manager_done";
		case "authority_wake_limit":
		case "manager_wake_limit":
			return "manager_wake_limit";
		case "budget.usd_per_trial":
		case "limits.usd_per_trial":
			return "limits.usd_per_trial";
		case "budget.wall_clock_sec":
		case "limits.wall_clock_sec":
			return "limits.wall_clock_sec";
		case "signal":
			return "signal";
		default:
			return "error";
	}
}

/** A limit's name in schema 2 (`limit_stop.limit`): `budget.<x>` becomes `limits.<x>`. */
export function limitName(rule: string): string {
	return rule.startsWith("budget.") ? `limits.${rule.slice("budget.".length)}` : rule;
}

export interface Validity {
	valid: boolean;
	validity: ValidityName;
	infra_reason: InfraReason | null;
}

/**
 * TR-5 / TR-7: `rule_invalid` when a rule erred (takes precedence); `infra_invalid` when the trial ended on `error`
 * (`kernel_crash`) or `signal`, or a model call ran out of retries (`model_api`); else `valid`. The comparison modes
 * pass `ruleErrors: 0` (they load no rule file), so they are never `rule_invalid`.
 */
export function validityOf(x: { ruleErrors: number; endReason: string; retriesExhausted: number }): Validity {
	if (x.ruleErrors > 0) return { valid: false, validity: "rule_invalid", infra_reason: null };
	if (x.endReason === "error") return { valid: false, validity: "infra_invalid", infra_reason: "kernel_crash" };
	if (x.endReason === "signal") return { valid: false, validity: "infra_invalid", infra_reason: "signal" };
	if (x.retriesExhausted > 0) return { valid: false, validity: "infra_invalid", infra_reason: "model_api" };
	return { valid: true, validity: "valid", infra_reason: null };
}

// ---------------------------------------------------------------------------------------------------------
// The fold of forum.jsonl (TR-5: every count of the summary but evaluations, allow and probe_evaluations)
// ---------------------------------------------------------------------------------------------------------

export interface TraceFold {
	/** Per rule and hook: the counts the events give (`evaluations` and `allow` stay 0: they have no events). */
	rules: { [key: string]: { chars: number; errors: number; by_hook: { [hook: string]: HookCounts } } };
	rule_errors: number;
	notifications_dropped: number;
	requests: { opened: number; approved: number; rejected: number; expired: number; approved_then_refused: number };
	/** Brief resolution 5: per agent, text_chars of decisions on its actions plus notifications to it. */
	rule_text_chars: { [agent: string]: number };
	/** Decision events (one per refused or deferred action). */
	decisions: number;
	notifications: number;
	routings: number;
}

/**
 * Folds a schema 2 trace into the summary's counts (TR-5). A `decision` counts once for its `rule` and once more for
 * each rule in `also_refused` (as refuse) and `also_deferred` (as defer); its `text_chars` go to its own rule only.
 * A notification counts `notify` (dropped ones included) and its chars; a routing counts `route`; a rule error
 * counts `errors` for its rule and hook.
 */
export function foldTrace(events: readonly Schema2Event[]): TraceFold {
	const f: TraceFold = {
		rules: {},
		rule_errors: 0,
		notifications_dropped: 0,
		requests: { opened: 0, approved: 0, rejected: 0, expired: 0, approved_then_refused: 0 },
		rule_text_chars: {},
		decisions: 0,
		notifications: 0,
		routings: 0,
	};
	const rule = (key: string) => (f.rules[key] ??= { chars: 0, errors: 0, by_hook: {} });
	const counts = (key: string, hook: string) => (rule(key).by_hook[hook] ??= emptyHookCounts());
	const chars = (agent: string | null | undefined, n: number) => {
		if (agent) f.rule_text_chars[agent] = (f.rule_text_chars[agent] ?? 0) + n;
	};
	for (const ev of events) {
		switch (ev.kind) {
			case "decision": {
				f.decisions++;
				const eff = ev.effect;
				counts(ev.rule, ev.hook)[eff]++;
				rule(ev.rule).chars += ev.text_chars;
				for (const k of ev.also_refused) counts(k, ev.hook).refuse++;
				for (const k of ev.also_deferred) counts(k, ev.hook).defer++;
				chars(ev.member, ev.text_chars);
				break;
			}
			case "notification":
				f.notifications++;
				counts(ev.rule, ev.hook).notify++;
				rule(ev.rule).chars += ev.text_chars;
				if (ev.dropped) f.notifications_dropped++;
				for (const r of new Set(ev.recipients)) chars(r, ev.text_chars);
				break;
			case "routing":
				f.routings++;
				counts(ev.rule, ev.hook).route++;
				break;
			case "rule_error":
				f.rule_errors++;
				counts(ev.rule, ev.hook).errors++;
				rule(ev.rule).errors++;
				break;
			case "request_opened":
				f.requests.opened++;
				break;
			case "request_closed":
				if (ev.state !== "pending") f.requests[ev.state]++;
				break;
			default:
				break;
		}
	}
	return f;
}

/**
 * Where a summary's counts differ from the fold of its trace (TR-5, Q-M4-20); empty when they agree. Compares, per rule
 * and hook, refuse, defer, notify, route and errors; per rule, chars and errors; and the trial totals.
 */
export function foldDiffs(summary: Pick<Summary2, "rules" | "rule_errors" | "notifications_dropped" | "requests" | "members">, events: readonly Schema2Event[]): string[] {
	const f = foldTrace(events);
	const out: string[] = [];
	const eq = (what: string, s: number, t: number) => {
		if (s !== t) out.push(`${what}: summary ${s}, fold ${t}`);
	};
	for (const key of [...new Set([...Object.keys(summary.rules), ...Object.keys(f.rules)])].sort()) {
		const s = summary.rules[key];
		const t = f.rules[key] ?? { chars: 0, errors: 0, by_hook: {} };
		eq(`rules.${key}.chars`, s?.chars ?? 0, t.chars);
		eq(`rules.${key}.errors`, s?.errors ?? 0, t.errors);
		for (const hook of [...new Set([...Object.keys(s?.by_hook ?? {}), ...Object.keys(t.by_hook)])].sort()) {
			const a = s?.by_hook[hook] ?? emptyHookCounts();
			const b = t.by_hook[hook] ?? emptyHookCounts();
			for (const k of ["refuse", "defer", "notify", "route", "errors"] as const) eq(`rules.${key}.by_hook.${hook}.${k}`, a[k], b[k]);
		}
	}
	eq("rule_errors", summary.rule_errors, f.rule_errors);
	eq("notifications_dropped", summary.notifications_dropped, f.notifications_dropped);
	for (const k of ["opened", "approved", "rejected", "expired", "approved_then_refused"] as const) eq(`requests.${k}`, summary.requests[k], f.requests[k]);
	for (const m of summary.members) eq(`members.${m.name}.rule_text_chars`, m.rule_text_chars, f.rule_text_chars[m.name] ?? 0);
	return out;
}

// ---------------------------------------------------------------------------------------------------------
// summary.json, schema 2
// ---------------------------------------------------------------------------------------------------------

export interface Summary2Inputs {
	startedIso: string;
	baseSha: string | null;
	/** The kernel's stop name (`authority_done`, `budget.*`, `signal`, `error`, ... or schema 2's own); mapped by forumEndReason. */
	endReason: EndReason2 | string;
	autoCommitted: boolean;
	commitsUndone: number;
	/** member_loop.ts finalizeMembers(rt); default: built from rt.members and rt.agents. */
	members?: MemberEntry[];
}

/** sha256 of an agent's system prompt as pi holds it (null when it has none). */
export function promptSha256(text: string | undefined | null): string | null {
	return typeof text === "string" && text.length > 0 ? createHash("sha256").update(text).digest("hex") : null;
}

function sessionFileOf(rt: ForumRuntime, name: string): string | null {
	const a = rt.agents.get(name);
	return a?.session.sessionFile ? relative(rt.o.outDir, a.session.sessionFile) : null;
}

function zeroUsage(): Usage {
	return { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, costUsd: 0, llmCalls: 0, compactions: 0 };
}

/** summary.json `members[]` from the runtime when finalizeMembers' result is not given. */
function membersFromRuntime(rt: ForumRuntime): MemberEntry[] {
	return [...rt.members.values()].map((m) => {
		const a = rt.agents.get(m.name);
		return {
			name: m.name,
			role_card: m.role_card,
			state: m.state,
			tasks: [...m.tasks],
			spawned_by: m.spawned_by,
			usage: a ? { ...a.usage } : zeroUsage(),
			session_file: sessionFileOf(rt, m.name),
			system_prompt_sha256: m.system_prompt_sha256,
			rule_text_chars: m.rule_text_chars,
		};
	});
}

/**
 * Forum mode's summary.json, schema 2 (TR-5): identity and validity, the plan, members, rule counts (B's per-handler
 * counts from `rt.stats.rules`, with a zero entry for every rule of the version), the trial totals as the fold of the
 * trace, edits, models, end reason, cost and model-call retries.
 */
export function buildSummary2(rt: ForumRuntime, x: Summary2Inputs): Summary2 {
	const fold = foldTrace(rt.trace.events);
	const id = trialIdentity(rt);
	const agents = [...rt.agents.values()];
	const sum = (f: (u: Usage) => number) => agents.reduce((s, a) => s + f(a.usage), 0);
	const endMs = rt.o.now();
	const endReason = forumEndReason(x.endReason);
	const rules: { [key: string]: RuleStats } = {};
	for (const r of rt.registry?.registry.rules ?? []) rules[r.info.key] = emptyRuleStats(r.info.enforcement);
	for (const [k, s] of Object.entries(rt.stats.rules)) rules[k] = s;
	const members = (x.members ?? membersFromRuntime(rt)).map((m) => ({
		...m,
		system_prompt_sha256: m.system_prompt_sha256 ?? rt.agents.get(m.name)?.systemPromptSha256 ?? null,
		rule_text_chars: fold.rule_text_chars[m.name] ?? 0,
	}));
	const mgr = rt.agents.get(MANAGER);
	const v = validityOf({ ruleErrors: fold.rule_errors, endReason, retriesExhausted: rt.stats.model_call_retries.exhausted });
	return {
		schema_version: 2,
		mode: "forum",
		...v,
		rule_mode: rt.ruleModes.rule_mode,
		rule_modes: { ...rt.ruleModes.rule_modes },
		version: id.version,
		kernel: { ...id.kernel, constants: kernelConstants(rt) },
		rulebook: traceRulebook(rt),
		rulebook_overrides: { ...(rt.registry?.overrides ?? {}) },
		plan: { revision: rt.plan.revision, tasks: rt.plan.submitted ? rt.plan.traceTasks() : [] },
		members,
		...(mgr
			? {
					manager: {
						name: "manager" as const,
						model: mgr.model,
						thinking: mgr.thinking,
						session_file: sessionFileOf(rt, MANAGER),
						usage: { ...mgr.usage },
						system_prompt_sha256: mgr.systemPromptSha256,
						rule_text_chars: fold.rule_text_chars[MANAGER] ?? 0,
					},
				}
			: {}),
		peak_live_members: rt.stats.peak_live_members,
		rules,
		rule_errors: fold.rule_errors,
		notifications_dropped: fold.notifications_dropped,
		requests: fold.requests,
		edits: { by_tool: { ...rt.stats.edits.by_tool } },
		models: {
			manager: modelId(rt.o.authorityModel),
			member: modelId(rt.o.workerModel),
			manager_thinking: rt.o.authorityThinking,
			member_thinking: rt.o.workerThinking,
		},
		manager_wakes: rt.authorityWakes,
		end_reason: endReason,
		started_at: x.startedIso,
		ended_at: new Date(endMs).toISOString(),
		duration_sec: Math.max(0, Math.round((endMs - rt.startedAtMs) / 100) / 10),
		cost_usd: sum((u) => u.costUsd),
		tokens: { input: sum((u) => u.input), output: sum((u) => u.output), cache_read: sum((u) => u.cacheRead), cache_write: sum((u) => u.cacheWrite) },
		llm_calls: sum((u) => u.llmCalls),
		model_call_retries: { ...rt.stats.model_call_retries },
		repo: rt.o.repo,
		base_sha: x.baseSha,
		final_sha: headSha(rt.o.repo),
		auto_committed: x.autoCommitted,
		commit_policy: rt.o.commitPolicy,
		commits_undone: x.commitsUndone,
		errors: [...rt.errors],
	};
}
