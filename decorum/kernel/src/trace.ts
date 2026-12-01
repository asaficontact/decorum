// The trial's trace as the runtime writes it: summary.json and runtime.log lines (forum.jsonl is written by forum.ts;
// the pi session files by pi). 02-architecture.md section 2; moved from runtime.ts unchanged.

import { relative } from "node:path";
import type { Usage } from "./agents.ts";
import { modelId } from "./agents.ts";
import { VERSION } from "./constants.ts";
import type { Actor, HookName, IsoTime, JoinCause, MemberState, PlanChangeKind, PostKind, RuleValue, RulebookView, TaskState } from "./api.ts";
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
// Forum v2 trace: schema 2 events and summary (M4 S0 stubs; stream D implements). Shapes follow
// kernel/test/trace.schema.json ($defs.ev_* and $defs.summary); the JSON schema is the authority.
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

/** $defs.rulebook: the resolved rulebook as the trace writes it (RulebookView without `description`). */
export type TraceRulebook = Pick<RulebookView, "name" | "limits" | "forum" | "thread_types" | "norms">;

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

type WithSeq<T> = T extends unknown ? T & { seq: number; at: IsoTime } : never;
/** One schema 2 trace event as written to forum.jsonl ($defs.event). */
export type Schema2Event = WithSeq<NewSchema2Event>;
export type Schema2Kind = Schema2Event["kind"];

/**
 * Forum mode's trace log (TR-1..TR-7): numbers events (`seq` from 1, `trial_started` first), stamps `at` from the
 * kernel clock, appends one JSON line to forum.jsonl, and tells subscribers. Construction is inert (no file is
 * touched until the first emit).
 */
export class TraceLog {
	readonly events: Schema2Event[] = [];
	readonly opts: { readonly logPath?: string; readonly now?: () => Date };
	constructor(opts: { readonly logPath?: string; readonly now?: () => Date } = {}) {
		this.opts = opts;
	}
	emit<E extends NewSchema2Event>(_ev: E): WithSeq<E> {
		throw new Error("not implemented (stream D)");
	}
	subscribe(_listener: (ev: Schema2Event) => void): () => void {
		throw new Error("not implemented (stream D)");
	}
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
	manager?: { name: "manager"; session_file: string | null; usage: UsageEntry; system_prompt_sha256: string | null; rule_text_chars: number };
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
}

/** Forum mode's summary.json (schema 2), equal to the fold of forum.jsonl (TR-5). Stream D. */
export function buildSummary2(_rt: ForumRuntime, _x: { startedIso: string; baseSha: string | null; endReason: EndReason2; autoCommitted: boolean; commitsUndone: number }): Summary2 {
	throw new Error("not implemented (stream D)");
}
