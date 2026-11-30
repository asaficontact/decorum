// The rule API: everything a rule author needs from the kernel (P1 03 section 5.5).
//
// Frozen at API_VERSION 1 in milestone MC (WC.2). This file is complete: all 20 hooks with one event type
// each (H-1 to H-20, P1 03 section 2.2), the 5 effects (F-1 to F-5, section 3.1) and the full state view
// (S-1 to S-11, section 4). Milestones M1 to M3 implement a subset; which hooks are raised when is listed in
// decorum/evolver/contracts/hook-status.md. A handler for a hook the kernel does not raise yet loads and is
// not called.
//
// Types only, apart from API_VERSION and the two name lists HOOKS and EFFECTS. Rule files import from this
// file with `import type` only (R-10), so the name lists exist for the kernel and its tests, not for rules.
// Erasable syntax only (R-11): no enums, no namespaces, no parameter properties.
//
// Changing an existing type here bumps API_VERSION; adding a hook or a state field does not (E-11).

/** The rule API version this file defines. A version's manifest.json records it as `api_version` (V-2, V-4). */
export const API_VERSION = 1;

// ---------------------------------------------------------------------------------------------------------
// Hook and effect names
// ---------------------------------------------------------------------------------------------------------

/** The 20 hooks, in the order of the hook table (H-1 to H-20). */
export const HOOKS = [
	"trial.start",
	"trial.end",
	"plan.submit",
	"plan.amend",
	"task.assign",
	"task.start",
	"task.close",
	"member.spawn",
	"member.resume",
	"member.idle",
	"thread.create",
	"thread.join",
	"thread.read",
	"thread.post",
	"thread.close",
	"message.route",
	"tool.call",
	"tool.result",
	"usage.update",
	"clock.tick",
] as const;

/** The 5 effects (F-1 to F-5), in canonical order. */
export const EFFECTS = ["allow", "refuse", "defer", "notify", "route"] as const;

/** One of the 20 hook names. */
export type HookName = (typeof HOOKS)[number];

/** One of the 5 effect names. */
export type EffectName = (typeof EFFECTS)[number];

/** The effects that are logged as rule-decision events (TR-4a) and appear in `state.decisions` (S-9). */
export type DecisionEffectName = Exclude<EffectName, "allow">;

/**
 * The effects each hook accepts: the "Effects accepted" column of the hook table (P1 03 section 2.2).
 * One line per hook; `decorum/evolver/contracts/hook-effects.json` holds the same table as data and a
 * contract test compares the two. An effect a hook does not accept is discarded and logged as `rule_error`
 * with code `effect_not_accepted` (F-11); the handler types below reject it at type-check time already.
 * Returning nothing is accepted by every hook and means allow (F-1). Because `allow()` is the same as returning
 * nothing (F-1), an explicit `allow()` is accepted by every hook too, also where this table does not list it: it is
 * never discarded under F-11 (MC decision, contracts/CHANGELOG.md).
 */
export interface HookAccepts {
	"trial.start": "notify";
	"trial.end": "allow" | "refuse" | "notify";
	"plan.submit": "allow" | "refuse" | "notify";
	"plan.amend": "allow" | "refuse" | "defer" | "notify";
	"task.assign": "allow" | "refuse" | "defer" | "notify";
	"task.start": "allow" | "refuse" | "notify";
	"task.close": "allow" | "refuse" | "defer" | "notify";
	"member.spawn": "allow" | "refuse" | "notify";
	"member.resume": "allow" | "refuse" | "notify";
	"member.idle": "notify";
	"thread.create": "allow" | "refuse" | "defer" | "notify";
	"thread.join": "allow" | "refuse" | "defer" | "notify";
	"thread.read": "allow" | "refuse" | "notify";
	"thread.post": "allow" | "refuse" | "notify";
	"thread.close": "allow" | "refuse" | "notify";
	"message.route": "route";
	"tool.call": "allow" | "refuse" | "notify";
	"tool.result": "notify";
	"usage.update": "notify";
	"clock.tick": "notify";
}

/** "before" hooks are raised before the action and may stop it; "after" hooks report what happened (section 2.2). */
export type HookKind = "before" | "after";

// ---------------------------------------------------------------------------------------------------------
// Shared value types
// ---------------------------------------------------------------------------------------------------------

/** ISO 8601 time from the kernel clock, UTC, e.g. "2026-12-02T12:00:00.000Z". */
export type IsoTime = string;

/** Plain JSON data, as tool inputs arrive. */
export type JsonValue = string | number | boolean | null | readonly JsonValue[] | { readonly [key: string]: JsonValue };

/** An agent's role. `kernel` is the actor of hooks the kernel raises on its own (for example `task.start`). */
export type ActorRole = "manager" | "member" | "kernel";

/** Who performs the action an event is about (section 2.1). */
export interface Actor {
	readonly name: string;
	readonly role: ActorRole;
}

/** The thread an event concerns (section 2.1). */
export interface ThreadRef {
	readonly id: string;
	/** The thread type name from the rulebook. */
	readonly type: string;
}

/** Set when the kernel re-raises a hook after the manager approved a deferred request (F-19). */
export interface Approval {
	/** The approver (the manager in phase 1, F-17). */
	readonly by: string;
	/** The request id, e.g. "R1". */
	readonly request: string;
}

/** Task states (section 4). "Blocked" is derived: a pending task with an open dependency. */
export type TaskState = "pending" | "in_progress" | "close_pending" | "closed" | "cancelled" | "stalled";

/** Member states (section 4). A member is live while `working` or `waiting`. */
export type MemberState = "unspawned" | "working" | "waiting" | "idle" | "stopped";

/** Thread status. */
export type ThreadStatus = "open" | "closed";

/** The `kind` tag of a post (`post` tool, P1 04 T-1.2). The kernel attaches no meaning to it. */
export type PostKind = "note" | "question" | "answer" | "objection" | "approval" | "decision";

/** A role card's `tools` value (P1 04 C-5). `no_edit` is enforced by rule `role.tools`. */
export type RoleCardTools = "inherit" | "no_edit";

// ---------------------------------------------------------------------------------------------------------
// Events (section 2.1 common fields, section 2.2 extra fields)
// ---------------------------------------------------------------------------------------------------------

/** The fields every event carries (section 2.1). */
export interface EventBase<H extends HookName> {
	readonly hook: H;
	/** Monotonic per trial. */
	readonly seq: number;
	readonly at: IsoTime;
	readonly actor: Actor;
	/**
	 * The thread the action concerns, or null. For hooks with no thread of their own (`tool.call`,
	 * `tool.result`, `usage.update`, `member.spawn`, `member.resume`, `member.idle`) it is the thread of the
	 * actor's current in-progress task, or null if it has none or the actor is the manager (R-6). Always null
	 * for `trial.start`, `trial.end`, `plan.submit`, `plan.amend`, `clock.tick` (R-7) and for `thread.create`
	 * (the thread does not exist yet; its requested type is `event.type`).
	 */
	readonly thread: ThreadRef | null;
	/** The task the action concerns, if any (task id, e.g. "K3"). */
	readonly task: string | null;
	/** Set when the kernel re-raises a hook after a `defer` was approved (F-19). */
	readonly approved: Approval | null;
}

/** A task as submitted in a plan or added by an amendment (`submit_plan`, `amend_plan`, `propose_task`). */
export interface PlannedTask {
	/** The id the task gets if the action proceeds (`K1`, `K2`, ... in creation order, P-2). */
	readonly id: string;
	readonly title: string;
	readonly goal: string;
	readonly instructions: string;
	readonly owner: string | null;
	readonly collaborators: readonly string[];
	readonly depends_on: readonly string[];
	readonly files: readonly string[];
	readonly labels: readonly string[];
}

/** A team entry (P-3). */
export interface TeamEntry {
	/** The member name (given, or the default `m1`, `m2`, ... resolved by the kernel). */
	readonly name: string;
	/** A file name in the version's `team/` folder, without `.md`, or null. */
	readonly role_card: string | null;
	/** Overrides or replaces the card's persona; null when the card's persona is used unchanged. */
	readonly persona: string | null;
}

/** A thread requested in a plan. */
export interface PlannedThread {
	readonly type: string;
	readonly title: string;
	readonly goal: string;
	/** Task ids. */
	readonly tasks: readonly string[];
}

/** The plan carried by `plan.submit` (structurally valid, P-4). */
export interface PlanSubmission {
	readonly tasks: readonly PlannedTask[];
	readonly team: readonly TeamEntry[];
	readonly threads: readonly PlannedThread[];
}

/** The fields of a task an `update_task` change may set. */
export interface TaskUpdate {
	readonly title?: string;
	readonly goal?: string;
	readonly instructions?: string;
	readonly collaborators?: readonly string[];
	readonly depends_on?: readonly string[];
	readonly files?: readonly string[];
	readonly labels?: readonly string[];
}

/** A plan change kind (H-4). */
export type PlanChangeKind = "add_task" | "update_task" | "cancel_task" | "reopen_task" | "add_member";

/** One plan change (H-4). Reopening is a plan amendment; there is no separate reopen hook. */
export type PlanChange =
	| { readonly kind: "add_task"; readonly task: PlannedTask }
	| { readonly kind: "update_task"; readonly task: string; readonly fields: TaskUpdate }
	| { readonly kind: "cancel_task"; readonly task: string; readonly reason: string }
	| { readonly kind: "reopen_task"; readonly task: string; readonly reason: string }
	| { readonly kind: "add_member"; readonly member: TeamEntry };

/** Why members are being spawned (H-8). `assign_workers` only until M4. */
export type SpawnCause = "task" | "upfront" | "assign_workers";

/** Why an agent is about to join a thread (H-12). */
export type JoinCause = "self" | "assignment" | "auto" | "post";

/** Post metadata, without text (S-10a). */
export interface PostMeta {
	readonly id: string;
	readonly author: string;
	readonly at: IsoTime;
	readonly kind: PostKind;
	/** The @names in the post, in order, without repeats; `all` means every participant. */
	readonly mentions: readonly string[];
	/** Length of the text in characters. */
	readonly chars: number;
}

/** A routing: who is woken (`deliver`) and who only receives it in the inbox (`queue`) (F-26). */
export interface Routing {
	readonly deliver: readonly string[];
	readonly queue: readonly string[];
}

/**
 * A forum event the kernel is about to deliver (H-16). `kind` is the trace event kind. Requests, the answers to requests
 * and kernel notifications are not routable, so they never appear here (F-28).
 */
export type RoutedMessage =
	| {
			readonly kind: "post";
			/** The trace `seq` of the message. */
			readonly seq: number;
			readonly thread: string;
			readonly post: PostMeta;
	  }
	| {
			readonly kind: "task_assigned" | "task_closed" | "task_stalled" | "task_reopened" | "task_cancelled";
			readonly seq: number;
			readonly task: string;
			readonly thread: string | null;
			/** Who caused it (`kernel` for a stall). */
			readonly by: string;
	  }
	| {
			readonly kind: "thread_closed";
			readonly seq: number;
			readonly thread: string;
			readonly by: string;
	  };

/** H-1 `trial.start` (after): setup is done, before the manager's first turn. Accepts: notify. */
export interface TrialStartEvent extends EventBase<"trial.start"> {}

/**
 * H-2 `trial.end` (before): the manager ends its turn with no member working or waiting and an empty inbox.
 * Accepts: allow, refuse, notify. A refusal sends the manager back with the reason (after the wake-limit check).
 */
export interface TrialEndEvent extends EventBase<"trial.end"> {
	/** Ids of tasks that are neither closed nor cancelled. */
	readonly open_tasks: readonly string[];
}

/**
 * H-3 `plan.submit` (before): the manager calls `submit_plan` and the plan is structurally valid.
 * Accepts: allow, refuse, notify.
 */
export interface PlanSubmitEvent extends EventBase<"plan.submit"> {
	readonly plan: PlanSubmission;
}

/**
 * H-4 `plan.amend` (before): anyone adds, updates, cancels or reopens a task, or adds a team entry. Raised
 * once per change. Accepts: allow, refuse, defer, notify.
 */
export interface PlanAmendEvent extends EventBase<"plan.amend"> {
	readonly change: PlanChange;
}

/**
 * H-5 `task.assign` (before): a task is given an owner (`assign_task`, an owner in a plan) or claimed
 * (`claim_task`). Accepts: allow, refuse, defer, notify.
 */
export interface TaskAssignEvent extends EventBase<"task.assign"> {
	readonly assignee: string;
	readonly previous_owner: string | null;
	/** True for `claim_task`. */
	readonly claim: boolean;
}

/**
 * H-6 `task.start` (before): the kernel is about to hand a member the brief for an assigned task. Raised by
 * the kernel only (`actor.role` is `kernel`). A refusal leaves the task pending. Accepts: allow, refuse, notify.
 */
export interface TaskStartEvent extends EventBase<"task.start"> {
	readonly member: string;
	/** Dependencies that are neither closed nor cancelled (a stalled one is open). */
	readonly open_dependencies: readonly string[];
}

/** H-7 `task.close` (before): `close_task` is called. Accepts: allow, refuse, defer, notify. */
export interface TaskCloseEvent extends EventBase<"task.close"> {
	readonly summary: string;
	/** Null when not given (`evidence` is always optional in the tool schema, T-4). */
	readonly evidence: string | null;
	/** The task's owner, or null if it has none. */
	readonly owner: string | null;
}

/**
 * H-8 `member.spawn` (before): the kernel is about to create one or more member sessions. Raised once per
 * action with every member it would spawn, so a refusal is all-or-nothing; from M4 `count` is 1.
 * Accepts: allow, refuse, notify.
 */
export interface MemberSpawnEvent extends EventBase<"member.spawn"> {
	readonly members: readonly TeamEntry[];
	readonly count: number;
	readonly cause: SpawnCause;
}

/**
 * H-9 `member.resume` (before): the kernel is about to wake an idle member. A refusal keeps the triggering
 * message in the member's inbox; the hook is raised again when another member becomes idle or closes a
 * task. Accepts: allow, refuse, notify.
 */
export interface MemberResumeEvent extends EventBase<"member.resume"> {
	readonly member: string;
	/** The kind of the forum event that would wake it (a trace event kind, e.g. "post"). */
	readonly cause: string;
}

/**
 * H-10 `member.idle` (after): a member's turn ended while it still has an in-progress task. The kernel nudges
 * the member itself and stalls the task at `member.idle_turns`. Accepts: notify.
 */
export interface MemberIdleEvent extends EventBase<"member.idle"> {
	readonly member: string;
	/** Consecutive idle turns, from 1. */
	readonly consecutive: number;
	/** The member's last text output. */
	readonly last_text: string;
}

/**
 * H-11 `thread.create` (before): `open_thread` is called, or a plan carries threads. Scope resolves with the
 * requested `type` (R-5). Accepts: allow, refuse, defer, notify.
 */
export interface ThreadCreateEvent extends EventBase<"thread.create"> {
	readonly type: string;
	readonly title: string;
	readonly goal: string;
	readonly tasks: readonly string[];
}

/**
 * H-12 `thread.join` (before): an agent is about to become a participant. With cause `post`, a refusal
 * refuses the join only, not the post. Accepts: allow, refuse, defer (defer with cause `self` only, F-14), notify.
 */
export interface ThreadJoinEvent extends EventBase<"thread.join"> {
	/** The agent that would join. */
	readonly member: string;
	readonly cause: JoinCause;
}

/** H-13 `thread.read` (before): `read_thread` is called; also probed for routing and listing (F-29, F-30). Accepts: allow, refuse, notify. */
export interface ThreadReadEvent extends EventBase<"thread.read"> {}

/** H-14 `thread.post` (before): `post` is called. Accepts: allow, refuse, notify. */
export interface ThreadPostEvent extends EventBase<"thread.post"> {
	/** The text being posted (the only place post text reaches a rule). */
	readonly text: string;
	readonly mentions: readonly string[];
	readonly kind: PostKind;
}

/** H-15 `thread.close` (before): `close_thread` is called. Accepts: allow, refuse, notify. */
export interface ThreadCloseEvent extends EventBase<"thread.close"> {
	readonly summary: string;
}

/**
 * H-16 `message.route` (before): the kernel is about to deliver a forum event to agents. Handlers run in
 * rule-key order; each receives the routing produced so far and may replace it (F-27). Accepts: route.
 */
export interface MessageRouteEvent extends EventBase<"message.route"> {
	readonly message: RoutedMessage;
	readonly routing: Routing;
}

/**
 * H-17 `tool.call` (before): any tool call by any agent, forum tools included. `write` and `edit` can be
 * prevented; a `bash` command cannot (the kernel does not parse shell commands). Accepts: allow, refuse, notify.
 */
export interface ToolCallEvent extends EventBase<"tool.call"> {
	readonly tool: string;
	readonly input: { readonly [key: string]: JsonValue };
	/** Repository-relative paths from the input of pi's read, write, edit, grep, find and ls; empty for bash. */
	readonly paths: readonly string[];
	/** True for `write` and `edit` only. */
	readonly mutating: boolean;
}

/**
 * H-18 `tool.result` (after): a tool call returned. For `bash`, `paths` lists the files the command changed
 * (shell-edit detection, P1 priority). Notifications from this hook are queued, never delivered (F-24a).
 * Accepts: notify.
 */
export interface ToolResultEvent extends EventBase<"tool.result"> {
	readonly tool: string;
	readonly input: { readonly [key: string]: JsonValue };
	readonly paths: readonly string[];
	/** False when another agent had a mutating call in flight in the same checkout. */
	readonly paths_exact: boolean;
	readonly is_error: boolean;
	/** The first 2,000 characters of the output. */
	readonly output_head: string;
}

/**
 * H-19 `usage.update` (after): a model response was accounted. Notifications from this hook are queued,
 * never delivered (F-24a). Accepts: notify.
 */
export interface UsageUpdateEvent extends EventBase<"usage.update"> {
	readonly delta_usd: number;
}

/** H-20 `clock.tick` (after): every 30 s of trial time (TICK_SEC in kernel/src/constants.ts, W1.2); none after the trial stops. Accepts: notify. */
export interface ClockTickEvent extends EventBase<"clock.tick"> {
	readonly elapsed_sec: number;
}

/** The event type of each hook. */
export interface HookEvents {
	"trial.start": TrialStartEvent;
	"trial.end": TrialEndEvent;
	"plan.submit": PlanSubmitEvent;
	"plan.amend": PlanAmendEvent;
	"task.assign": TaskAssignEvent;
	"task.start": TaskStartEvent;
	"task.close": TaskCloseEvent;
	"member.spawn": MemberSpawnEvent;
	"member.resume": MemberResumeEvent;
	"member.idle": MemberIdleEvent;
	"thread.create": ThreadCreateEvent;
	"thread.join": ThreadJoinEvent;
	"thread.read": ThreadReadEvent;
	"thread.post": ThreadPostEvent;
	"thread.close": ThreadCloseEvent;
	"message.route": MessageRouteEvent;
	"tool.call": ToolCallEvent;
	"tool.result": ToolResultEvent;
	"usage.update": UsageUpdateEvent;
	"clock.tick": ClockTickEvent;
}

/** Any event. */
export type HookEvent = HookEvents[HookName];

// ---------------------------------------------------------------------------------------------------------
// Effects (section 3)
// ---------------------------------------------------------------------------------------------------------

/** F-1: the action proceeds. Same as returning nothing. */
export interface AllowEffect {
	readonly effect: "allow";
}

/** F-2: the action does not happen; `reason` is returned to the actor as the tool's error text (max 500 chars, F-13). */
export interface RefuseEffect {
	readonly effect: "refuse";
	readonly reason: string;
}

/** F-3: the action is held as a pending request for `approver`, which MUST be the manager in phase 1 (F-17). */
export interface DeferEffect {
	readonly effect: "defer";
	readonly approver: string;
	readonly question: string | null;
}

/** F-4: a forum note from `kernel` to each named agent, subject to the caps of section 3.4. May accompany any other effect. */
export interface NotifyEffect {
	readonly effect: "notify";
	readonly agents: readonly string[];
	readonly text: string;
}

/** F-5: replaces the routing of the message being routed. Valid on `message.route` only. */
export interface RouteEffect {
	readonly effect: "route";
	readonly deliver: readonly string[];
	readonly queue: readonly string[];
}

/** Any effect. */
export type Effect = AllowEffect | RefuseEffect | DeferEffect | NotifyEffect | RouteEffect;

/** The effects hook H accepts, plus `allow`, which every hook accepts because it equals returning nothing (F-1). */
export type AcceptedEffect<H extends HookName> = AllowEffect | Extract<Effect, { readonly effect: HookAccepts[H] }>;

/** What a handler for hook H may return: one effect, an array of effects, or nothing (= allow). */
export type HandlerResult<H extends HookName> = AcceptedEffect<H> | readonly AcceptedEffect<H>[] | undefined | void;

/** The effect constructors a rule factory receives (section 3.1). */
export interface EffectConstructors {
	/** F-1. */
	allow(): AllowEffect;
	/** F-2. */
	refuse(reason: string): RefuseEffect;
	/** F-3. `approver` is an agent name; in phase 1 it must be `state.manager`. */
	defer(approver: string, question?: string): DeferEffect;
	/** F-4. One agent name or a list. */
	notify(agents: string | readonly string[], text: string): NotifyEffect;
	/** F-5. */
	route(routing: Routing): RouteEffect;
}

// ---------------------------------------------------------------------------------------------------------
// State view (section 4)
// ---------------------------------------------------------------------------------------------------------

/** S-1. */
export interface ClockView {
	readonly now: IsoTime;
	readonly started_at: IsoTime;
	readonly elapsed_sec: number;
}

/** S-3. The rulebook's limits (null = no cap) and what is left of them. */
export interface LimitsView {
	readonly usd_per_trial: number | null;
	readonly wall_clock_sec: number | null;
	readonly spent_usd: number;
	/** Null when `usd_per_trial` is null. */
	readonly remaining_usd: number | null;
	/** Null when `wall_clock_sec` is null. */
	readonly remaining_sec: number | null;
}

/** One task (S-4). */
export interface TaskView {
	readonly id: string;
	readonly title: string;
	readonly goal: string;
	readonly labels: readonly string[];
	readonly owner: string | null;
	readonly collaborators: readonly string[];
	readonly depends_on: readonly string[];
	/** Repository-relative globs. */
	readonly files: readonly string[];
	/** Thread id, or null. */
	readonly thread: string | null;
	readonly state: TaskState;
	readonly created_by: string;
	readonly started_at: IsoTime | null;
	readonly closed_at: IsoTime | null;
	readonly closed_by: string | null;
	readonly summary: string | null;
	readonly evidence: string | null;
	/** How many times the task was reopened (0 if never). */
	readonly reopened: number;
}

/** S-4. */
export interface PlanView {
	/** Starts at 1 when the plan is accepted; 0 before. */
	readonly revision: number;
	readonly submitted: boolean;
	/** Task id to task. */
	readonly tasks: { readonly [id: string]: TaskView };
}

/** A member's role card as the state view shows it (S-5). */
export interface RoleCardView {
	readonly name: string;
	readonly tools: RoleCardTools;
	readonly thread_types: readonly string[];
}

/** One member (S-5). The manager is not a member. */
export interface MemberView {
	readonly name: string;
	readonly role_card: RoleCardView | null;
	readonly persona: string;
	readonly state: MemberState;
	/** Task id of its `in_progress` or `close_pending` task, or null. */
	readonly current_task: string | null;
	readonly tasks_done: readonly string[];
	readonly tasks_touched: readonly string[];
	/** Paths from this member's successful `write` and `edit` calls. */
	readonly files_touched: readonly string[];
	readonly spawned_at: IsoTime | null;
	readonly last_active_at: IsoTime | null;
	/** Consecutive idle turns (H-10). */
	readonly idle_turns: number;
}

/** One thread (S-6). */
export interface ThreadView {
	readonly id: string;
	readonly type: string;
	readonly title: string;
	readonly goal: string;
	readonly owner: string;
	readonly participants: readonly string[];
	/** Task ids linked to the thread. */
	readonly tasks: readonly string[];
	readonly status: ThreadStatus;
	/** Number of posts. */
	readonly posts: number;
	/** Number of posts per author. */
	readonly posts_by: { readonly [author: string]: number };
	readonly last_post_at: IsoTime | null;
	readonly opened_at: IsoTime;
}

/** Usage of one scope (S-7). */
export interface UsageView {
	readonly usd: number;
	readonly llm_calls: number;
	readonly elapsed_sec: number;
}

/** S-7. */
export interface UsageByScope {
	readonly trial: UsageView;
	/** Agent name (manager included) to usage. */
	readonly by_member: { readonly [name: string]: UsageView };
	/** Task id to usage. */
	readonly by_task: { readonly [task: string]: UsageView };
}

/** A pending request (S-8). */
export interface RequestView {
	readonly id: string;
	readonly hook: HookName;
	readonly requester: string;
	readonly approver: string;
	/** The deferring rule's key. */
	readonly rule: string;
	readonly opened_at: IsoTime;
}

/** A non-allow decision (S-9). `effect` uses the trace's word (TR-4a). */
export interface DecisionView {
	readonly seq: number;
	readonly at: IsoTime;
	readonly rule: string;
	readonly hook: HookName;
	readonly effect: DecisionEffectName;
	readonly actor: Actor;
	readonly task: string | null;
	readonly thread: string | null;
}

/** A scalar rulebook value. */
export type ScalarValue = string | number | boolean | null;

/** A rulebook value: a scalar, or an object of scalars for an `object` value spec (R-12). */
export type RuleValue = ScalarValue | { readonly [field: string]: ScalarValue };

/** A thread type's values in the resolved rulebook (section 6.1). */
export interface ThreadTypeValues {
	readonly description: string;
	readonly auto_open: boolean;
	readonly auto_join: boolean;
	/** Every other key is a rule or kernel option key whose scope includes `thread_type`. */
	readonly [key: string]: RuleValue;
}

/** The resolved rulebook (S-10): every value, so a rule can read another rule's value. */
export interface RulebookView {
	readonly name: string;
	readonly description: string;
	readonly limits: {
		readonly usd_per_trial: number | null;
		readonly wall_clock_sec: number | null;
	};
	/** Key to value for every forum-scoped key (rules and kernel options). */
	readonly forum: { readonly [key: string]: RuleValue };
	/** Thread type name to its values. */
	readonly thread_types: { readonly [type: string]: ThreadTypeValues };
	readonly norms: string;
}

/** One tool call in a member's history (S-10b). */
export interface ToolCallRecord {
	readonly seq: number;
	readonly at: IsoTime;
	readonly tool: string;
	readonly paths: readonly string[];
	readonly mutating: boolean;
	readonly is_error: boolean;
	/** Set for `bash` when pi reports it, otherwise null. */
	readonly exit_code: number | null;
	/** The task in progress when the call was made, or null. */
	readonly task: string | null;
	/** The first 200 characters of a `bash` command; empty for other tools. */
	readonly command: string;
}

/** One effect a rule produced (S-10c). */
export interface EffectRecord {
	readonly seq: number;
	readonly at: IsoTime;
	readonly hook: HookName;
	readonly effect: DecisionEffectName;
	/** The agents the effect addressed (notify recipients, route targets, the actor of a refused or deferred action). */
	readonly recipients: readonly string[];
	readonly task: string | null;
	readonly thread: string | null;
}

/**
 * The state view (section 4): a read-only snapshot of the trial passed to every handler, deeply frozen.
 * Lists are capped at STATE_HISTORY_MAX (200; kernel/src/constants.ts, W1.2) entries. Helpers are pure.
 */
export interface StateView {
	/** S-1. The only clock a rule may read (R-1). */
	readonly clock: ClockView;
	/** S-2. The manager's agent name ("manager"). */
	readonly manager: string;
	/** S-3. */
	readonly limits: LimitsView;
	/** S-4. */
	readonly plan: PlanView;
	/** S-5. Member name to member. */
	readonly members: { readonly [name: string]: MemberView };
	/** S-6. Thread id to thread. */
	readonly threads: { readonly [id: string]: ThreadView };
	/** S-7. */
	readonly usage: UsageByScope;
	/** S-8. Pending requests. */
	readonly requests: readonly RequestView[];
	/** S-9. The last 200 non-allow decisions, oldest first. */
	readonly decisions: readonly DecisionView[];
	/** S-10. */
	readonly rulebook: RulebookView;
	/** S-10a. Post metadata of a thread, oldest first, at most the last 200. No text. Empty for an unknown thread. */
	posts(threadId: string): readonly PostMeta[];
	/** S-10b. That member's last 200 tool calls, oldest first. Empty for an unknown agent. */
	toolCalls(member: string): readonly ToolCallRecord[];
	/** S-10c. The last 200 effects that rule produced, oldest first. */
	effects(ruleKey: string): readonly EffectRecord[];
	/** S-11. The task, or null. */
	task(id: string): TaskView | null;
	/** S-11. The thread, or null. */
	thread(id: string): ThreadView | null;
	/** S-11. The member, or null (also null for the manager). */
	member(name: string): MemberView | null;
	/** S-11. Tasks this agent owns, in creation order. */
	tasksOf(name: string): readonly TaskView[];
	/** S-11. Tasks that depend on this task. */
	dependentsOf(taskId: string): readonly TaskView[];
	/** S-11. Dependencies of this task that are neither closed nor cancelled. */
	openDependencies(taskId: string): readonly TaskView[];
	/** S-11. Owners of tasks whose `files` globs match this repository-relative path. */
	ownersOfFile(path: string): readonly string[];
	/** S-11. Minutes from `time` to `clock.now` (fractional). */
	minutesSince(time: IsoTime): number;
}

// ---------------------------------------------------------------------------------------------------------
// Rules (section 5)
// ---------------------------------------------------------------------------------------------------------

/** Where a rule's value is set (section 2.4). */
export type Scope = "forum" | "thread_type";

/** How a rule acts (R-13a). */
export type Enforcement = "prevented" | "detected" | "prompt";

/** R-12: one of a fixed list of strings. */
export interface EnumValueSpec {
	readonly kind: "enum";
	readonly values: readonly string[];
}

/** R-12: true or false. */
export interface BoolValueSpec {
	readonly kind: "bool";
}

/** R-12: an integer in [min, max]; null for min or max means unbounded; `nullable` also allows null. */
export interface IntValueSpec {
	readonly kind: "int";
	readonly min: number | null;
	readonly max: number | null;
	readonly nullable?: boolean;
}

/** A scalar value spec. */
export type ScalarValueSpec = EnumValueSpec | BoolValueSpec | IntValueSpec;

/** R-12: several scalar parameters (no nesting). */
export interface ObjectValueSpec {
	readonly kind: "object";
	readonly fields: { readonly [name: string]: ScalarValueSpec };
}

/** The values a rule key may take (R-12). */
export type ValueSpec = ScalarValueSpec | ObjectValueSpec;

/**
 * R-13: one sentence per enum value (at most 200 characters each), or a function of the value for the
 * other kinds. It is what agents read in the reference guide.
 */
export type Describe<V extends RuleValue = RuleValue> = { readonly [value: string]: string } | ((value: V) => string);

/** A handler: a pure, synchronous function of (event, state, value) (R-1). */
export type Handler<H extends HookName, V extends RuleValue = RuleValue> = (
	event: HookEvents[H],
	state: StateView,
	value: V,
) => HandlerResult<H>;

/** R-14: hook name to handler. A key that is not a hook name is a load error. */
export type Handlers<V extends RuleValue = RuleValue> = { readonly [H in HookName]?: Handler<H, V> };

/** A rule declaration (section 5.1). */
export interface Rule<V extends RuleValue = RuleValue> {
	/** The rulebook key; equals the file name without `.ts` (R-9). */
	readonly key: string;
	/** `["forum"]`, `["thread_type"]` or both (section 2.4). */
	readonly scope: readonly Scope[];
	readonly enforcement: Enforcement;
	readonly value: ValueSpec;
	/** Must be a value of `value` (R-16). For a rule not in v000-base it must be a no-op (R-3). */
	readonly default: V;
	readonly describe: Describe<V>;
	readonly on: Handlers<V>;
}

/**
 * The default export of a rule file (R-9). The kernel calls it once with the effect constructors and
 * validates the declaration it returns (R-16).
 */
export type RuleFactory<V extends RuleValue = RuleValue> = (effects: EffectConstructors) => Rule<V>;
