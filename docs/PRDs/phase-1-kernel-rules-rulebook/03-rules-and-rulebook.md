# 03 — Rules and rulebook specification

Status: draft for implementation · Phase 1 · Normative unless marked "informative".
Read after `02-architecture.md`. Requirement ids here start with `H-` (hooks), `F-` (effects), `S-` (state view),
`R-` (rule files and rulebook) and `BR-` (built-in rules).

This document defines the contract between the fixed kernel and the evolvable rule files: the hooks the kernel
raises, the effects a rule may return, the state a rule may read, what a rule file contains, the rulebook file, and
every rule that ships in the base version.

---

## 1. Concepts

| Term | Meaning |
|---|---|
| **Hook** | A named point in the kernel where rules are consulted. The kernel builds an *event* and asks every active rule that has a handler for that hook. |
| **Rule** | One TypeScript file in `versions/<v>/rules/`. It declares one rulebook key, the values that key may take, and a handler per hook it cares about. |
| **Kernel option** | A rulebook key whose behaviour is implemented inside the kernel because it needs actions a rule cannot take (creating a worktree, opening a thread). The Evolver may change its value but cannot add options. |
| **Rulebook** | `versions/<v>/rulebook.yaml`. The value of every rule and kernel option, forum-wide and per thread type. |
| **Effect** | What a handler returns: `allow`, `refuse`, `defer`, `notify` or `route`. |
| **State view** | A read-only snapshot of the trial passed to every handler. |
| **Thread type** | A named bundle of values for thread-scoped keys. Every thread has exactly one type. |

Design rules that hold everywhere:

- **R-1** A rule handler is a pure, synchronous function of `(event, state, value)`. It performs no I/O, keeps no
  state of its own between calls, calls no model, and reads no clock other than `state.clock`. Purity is enforced
  by mechanism, not by convention: handlers run in the rule sandbox (section 5.4).
- **R-2** Everything a rule does to the trial happens through a returned effect. A rule cannot mutate the event or
  the state view (both are deeply frozen).
- **R-3** Every key has a default. For every key that does not exist in `v000-base` (that is, every rule added
  later), the default MUST be a value under which every handler returns `allow` with no other effect (a "no-op
  default"). Built-in rules are exempt: several of them restrict at their base value by design
  (`manager.edits: false`, `team.min: 3`).
- **R-4** No behaviour may depend on rule code alone: a handler must branch on `value`. For added rules the check
  gate verifies the no-op default (R-3); for changed built-in rules it verifies that behaviour under the parent's
  rulebook is unchanged (base equivalence, `07-evolver-interface.md`).

---

## 2. Hooks

### 2.1 Common event fields

Every event carries:

| Field | Type | Notes |
|---|---|---|
| `hook` | string | One of the 20 names below. |
| `seq` | integer | Monotonic per trial. |
| `at` | ISO time | From the kernel clock. |
| `actor` | `{ name, role }` | `role` is `manager`, `member` or `kernel`. |
| `thread` | `{ id, type } \| null` | The thread the action concerns; see 2.4 for hooks with no thread. |
| `task` | task id \| null | The task the action concerns, if any. |
| `approved` | `{ by, request } \| null` | Set when the kernel re-raises a hook after a `defer` was approved. |

### 2.2 The 20 hooks

"Before" hooks are raised before the action and may stop it. "After" hooks report something that already
happened and may only `notify`. Every hook except `message.route` accepts `notify` (F-4, F-10), and every hook
accepts `allow`, which is the same as returning nothing (F-1); the column below lists `allow` only where the hook
can also stop the action. This table is frozen as `decorum/evolver/contracts/hook-effects.json` (MC decision of
1 December 2026, contracts `CHANGELOG.md`).

| # | Hook | Kind | Raised when | Extra event fields | Effects accepted |
|---|---|---|---|---|---|
| H-1 | `trial.start` | after | Setup is done, before the manager's first turn | none | notify |
| H-2 | `trial.end` | before | The manager ends its turn with no member working or waiting and an empty inbox | `open_tasks[]` | allow, refuse, notify |
| H-3 | `plan.submit` | before | The manager calls `submit_plan` and the plan is structurally valid | `plan` (tasks, team, threads) | allow, refuse, notify |
| H-4 | `plan.amend` | before | Anyone adds, updates, cancels or reopens a task, or adds a team entry | `change { kind, ... }` | allow, refuse, defer, notify |
| H-5 | `task.assign` | before | A task is given an owner (`assign_task`, an owner in a plan) or claimed (`claim_task`) | `assignee`, `previous_owner`, `claim` (bool) | allow, refuse, defer, notify |
| H-6 | `task.start` | before | The kernel is about to hand a member the brief for an assigned task | `member`, `open_dependencies[]` | allow, refuse, notify |
| H-7 | `task.close` | before | `close_task` is called | `summary`, `evidence`, `owner` | allow, refuse, defer, notify |
| H-8 | `member.spawn` | before | The kernel is about to create one or more member sessions | `members[]`, `count`, `cause` (`task`, `upfront`, or `assign_workers` until M4) | allow, refuse, notify |
| H-9 | `member.resume` | before | The kernel is about to wake an idle member | `member`, `cause` (event kind) | allow, refuse, notify |
| H-10 | `member.idle` | after | A member's turn ended while it still has an in-progress task | `member`, `consecutive` (count), `last_text` | notify |
| H-11 | `thread.create` | before | `open_thread` is called, or a plan carries threads | `type`, `title`, `goal`, `tasks[]` | allow, refuse, defer, notify |
| H-12 | `thread.join` | before | An agent is about to become a participant | `member`, `cause` (`self`, `assignment`, `auto`, `post`) | allow, refuse, defer (cause `self` only), notify |
| H-13 | `thread.read` | before | `read_thread` is called | none | allow, refuse, notify |
| H-14 | `thread.post` | before | `post` is called | `text`, `mentions[]`, `kind` | allow, refuse, notify |
| H-15 | `thread.close` | before | `close_thread` is called | `summary` | allow, refuse, notify |
| H-16 | `message.route` | before | The kernel is about to deliver a forum event to agents | `message { kind, ... }`, `routing { deliver[], queue[] }` | route |
| H-17 | `tool.call` | before | Any tool call by any agent, forum tools included | `tool`, `input`, `paths[]`, `mutating` (bool) | allow, refuse, notify |
| H-18 | `tool.result` | after | A tool call returned | `tool`, `input`, `paths[]`, `is_error`, `output_head` (first 2,000 characters) | notify |
| H-19 | `usage.update` | after | A model response was accounted | `delta_usd` | notify |
| H-20 | `clock.tick` | after | Every 30 s of trial time | `elapsed_sec` | notify |

Notes that implementers need:

- **H-6 `task.start`** is raised by the kernel only, with `actor.role = kernel`, when a task has an owner, that
  owner has no in-progress task, and the task is `pending`. No tool raises it. A refusal leaves the task `pending`
  and is logged once per distinct reason. The kernel raises the hook again for every such task whenever a task
  closes, the plan is amended, or a member becomes idle. `open_dependencies` lists dependencies that are not
  `closed` or `cancelled`: a cancelled dependency is satisfied; a stalled one is open.
- **H-4 `plan.amend`** change kinds: `add_task`, `update_task`, `cancel_task`, `reopen_task`, `add_member`.
  Reopening is a plan amendment; there is no separate reopen hook. A reopened task whose owner is busy queues
  behind that owner's current task.
- **H-10 `member.idle`**: nudging is the kernel's job, not a rule's. When a member's turn ends with its task
  still in progress, the kernel raises the hook, then re-prompts the member with `nudge.md.j2`, exempt from the
  notification caps. When `consecutive` reaches the kernel option `member.idle_turns` (default 3) the kernel
  instead marks the task `stalled`, tells the manager, and frees the member. This reproduces today's "two nudges,
  then stopped" (`workerLoop`, three model calls) and guarantees the member is always freed. A rule on this hook
  can only add notices to other agents.
- **H-8 `member.spawn`** is raised once per action, with every member that action would spawn, so a refusal is
  all-or-nothing. This preserves today's `assign_workers` behaviour (`checkSpawn` runs once per batch under
  `assignLock`). After M4 the kernel spawns one member at a time and `count` is 1; a refusal leaves that
  member's task `pending` and the hook is raised again as for H-6.
- **H-2 `trial.end`** is raised when the manager ends its turn, its inbox is empty, and no member is `working`
  or `waiting`. Refused: the kernel first checks the manager wake limit (`MANAGER_WAKES_MAX`, 60), then logs the
  decision with pseudo-tool `end_turn`, counts one wake, and re-prompts the manager with the reason, as
  `authorityLoop` does today.
- **H-9 `member.resume`** refused means the triggering message stays in the member's inbox. The kernel raises the
  hook again whenever another member becomes idle or closes a task. This reproduces today's live-cap behaviour
  (`revive` and `onWorkerIdle` in `runtime.ts`).
- **H-12 `thread.join`** with cause `post` is raised when an agent posts in a thread it does not participate in
  (today posting makes the author a participant, `Forum.post`). A refusal with cause `post` refuses the join
  only, not the post; `thread.post` decides the post.
- **H-16 `message.route`** is described in section 3.5.
- **H-17 `tool.call`**: `paths` is the list of repository-relative paths the kernel can extract from the tool's
  input for pi's `read`, `write`, `edit`, `grep`, `find` and `ls`. It is empty for `bash`. `mutating` is true for
  `write` and `edit` only. The kernel does not parse shell commands, so a `bash` command that writes files cannot
  be *prevented* by a rule. Rules cannot change a tool's parameter schema either (today `finish` makes `evidence`
  required when `closing: evidence`; after phase 1 `evidence` is always optional in the schema and the rule
  refuses when it is missing).
- **H-18 `tool.result`** for `bash`: `paths` lists the files the command changed, found by comparing
  `git status --porcelain` before and after the call (priority P1, see the PRD). The comparison runs
  asynchronously after the tool returns and before the hook is raised, never inside the synchronous step of
  F-12a, so a large repository does not block other agents. This makes shell edits
  *detected* after the fact. When another agent had a mutating call in flight in the same checkout, the event
  carries `paths_exact: false`. Every rule's documentation states whether it prevents or only detects.
- **Enforcement honesty.** `write` and `edit` are prevented; `bash` edits are detected (P1) or invisible (if P1
  is cut); reading the trace directory through `bash` is not prevented (the kernel refuses pi's file tools on the
  trace directory, see `02-architecture.md`). These limits MUST be stated in the reference guide, the Evolver
  guides and any write-up of results.
- **H-20 `clock.tick`** uses the kernel clock (injectable in tests). No tick is raised after the trial stops.

### 2.2a Hooks and the comparison modes

Rules apply in forum mode only. In `single`, `vote` and `peer-review` mode the kernel raises no hooks and loads
no rule files; those modes read `limits` and `forum.team.max_live` from the rulebook through a kernel accessor
and keep their own hard-coded checks (`evomas.own_copy`, layer shares). Their behaviour and trace format are
frozen in phase 1; their `summary.json` gains only the validity fields of TR-7.

### 2.3 Hooks the kernel never raises

No hook exists for: changing a tool's input or output, editing prompt text, model selection, or the trial limits.
A rule that needs one of these is out of scope; the Evolver's proposer writes a hook request to its output
folder and the host files it (E-11 in `07-evolver-interface.md`).

### 2.4 Scope: which value a handler receives

Each rule declares `scope`: `forum`, `thread_type`, or both.

- **R-5** For an event with `thread` set, a rule with `thread_type` scope receives the value set under that
  thread's type in the rulebook if present, otherwise the value under `forum`. The completeness rule (R-18)
  guarantees one of the two exists. For `thread.create` the thread does not exist yet, so the kernel resolves
  with the requested type (`event.type`). For task hooks (`task.assign`, `task.start`, `task.close`) the thread
  is the task's thread, or `null` if it has none.
- **R-6** For hooks that have no thread of their own (`tool.call`, `tool.result`, `usage.update`, `member.spawn`,
  `member.resume`, `member.idle`), the kernel sets `event.thread` to the thread of the actor's current
  in-progress task, or `null` if it has none or the actor is the manager. Resolution then follows R-5.
- **R-7** Hooks with no actor thread at all (`trial.start`, `trial.end`, `plan.submit`, `plan.amend`,
  `clock.tick`) always resolve to the `forum` value.
- **R-8** A rule with only `forum` scope may not appear under a thread type; the rulebook is refused at load.
- **R-8a** A rule with only `thread_type` scope is not called for an event whose `thread` is `null`.
- **R-8b** Any key whose scope includes both may be overridden under any thread type.

---

## 3. Effects

### 3.1 The five effects

| Id | Effect | Constructor | Kernel action |
|---|---|---|---|
| F-1 | allow | `allow()` or returning nothing | The action proceeds. |
| F-2 | refuse | `refuse(reason)` | The action does not happen. The reason is returned to the actor as the tool's error text and a `decision` event is logged. |
| F-3 | defer | `defer(approver, question?)` | The action is held as a pending request for `approver` (an agent name). See 3.3. |
| F-4 | notify | `notify(agents, text)` | A forum note from `kernel` is delivered to each named agent, subject to the caps in 3.4. May accompany any other effect. |
| F-5 | route | `route({ deliver, queue })` | Replaces the routing of the message being routed. Valid on `message.route` only. |

A handler may return one effect, an array of effects, or nothing.

### 3.2 Resolution

- **F-6** For one event the kernel calls every active rule's handler for that hook, in ascending order of rule key
  (plain string comparison). Order is therefore deterministic and independent of file system order.
- **F-7** If any handler returns `refuse`, the outcome is refuse. The reason of the first refusing rule in order
  is used. One `decision` event is logged, naming that rule and listing any other refusing rules in
  `also_refused`, so the number of refusal rows matches today's (one per refused action). Every handler is
  still called, and the summary counts each handler return: a rule listed in `also_refused` has that refusal
  in its own `by_hook` count (TR-5). A rule that returned `defer` for the refused action is listed in
  `also_deferred`.
- **F-8** Otherwise, if any handler returns `defer`, the outcome is defer, using the first deferring rule in order.
  Any other deferring rule is listed in the `decision` event's `also_deferred` and counted (TR-5).
- **F-9** Otherwise the outcome is allow.
- **F-10** `notify` effects from all handlers are applied whatever the outcome.
- **F-11** An effect not accepted by the hook (table in 2.2) is discarded and logged as `rule_error` with code
  `effect_not_accepted`; it is never silently converted to another effect. `allow()` is never discarded: it is
  the same as returning nothing (F-1) and every hook accepts it.
- **F-12** A handler that throws, or runs longer than `HANDLER_TIMEOUT_MS` (1,000), is stopped. The kernel logs
  `rule_error` with the rule key, hook and message (code `threw` or `timeout`), and treats that handler as having
  returned nothing. `summary.json` counts rule errors per rule and hook and in total (`rule_errors`), and sets
  `valid: false` with `validity: rule_invalid` on the trial when the count is above zero (TR-5), so a broken
  rule is never read as "the rule did not help". The check gate fails on any
  rule error in the smoke trial.
- **F-12a** Resolving a hook and applying its outcome is one synchronous step: the kernel does not `await`
  between computing the outcome and mutating forum, plan or member state. pi runs one message's tool calls in
  parallel (the reason `assignLock` exists today), so actions that need asynchronous work (spawning a session)
  go through one kernel action queue.
- **F-13** `refuse` reasons and `notify` texts are truncated to 500 characters. This bounds how much prompt text a
  rule can inject into an agent's context.
- **F-13a Probes.** The kernel sometimes needs a rule's answer without an action taking place: retrying a held
  `member.resume`, re-trying `task.start`, checking read permission for routing (F-29) and listing (F-30), and
  dry-running the assignments and threads inside a plan before accepting it. These evaluations are probes: they
  log no `decision` event and their `notify` effects are discarded. A probe's refusal is logged only when the
  kernel reports it to an agent. In `summary.json` probes are counted in `probe_evaluations`, not in the
  per-hook `evaluations` and effect counts (TR-5).

### 3.3 Defer

- **F-14** Deferrable hooks: `plan.amend`, `task.assign`, `task.close`, `thread.create`, and `thread.join` with
  cause `self`. `defer` on any other hook falls under F-11.
- **F-15** On defer the kernel creates a request `{ id (R1, R2, ...), hook, event, requester, approver, rule,
  question, state: pending }`, logs `request_opened`, returns to the requester's tool call at once with
  "Request R1 sent to <approver> for approval; you will be told the answer", and delivers the request to the
  approver as a forum message that wakes it.
- **F-16** The requester is never blocked. It may continue other work.
- **F-17** In phase 1 the approver MUST be the manager. `defer(approver)` with any other name, or a defer on an
  action the manager itself took, is discarded under F-11 and the outcome falls through to allow. Rule tests must
  cover this. (Member approvers are a later extension; they raise the live-cap and unspawned-approver problems.)
- **F-18** The manager answers with the `decide` tool (`request`, `approve` or `reject`, optional `note`).
- **F-19** On approve the kernel re-raises the same hook with `event.approved` set. In that pass `defer` effects
  are ignored and `refuse` effects still apply. If the outcome is allow the kernel performs the action as the
  requester. If a rule now refuses (the state moved while the request waited), the request closes as
  `approved_then_refused`, and both the requester and the manager are told the reason.
- **F-20** On reject the request closes as `rejected` and the requester is told, with the manager's note.
- **F-21** A request pending longer than the kernel option `request.timeout_sec` (default 600) closes as `expired`, and both parties are
  told. Requests still pending when the trial ends close as `expired`. No rule is needed for either.
- **F-22** While a `task.close` is deferred the task is in state `close_pending`: its owner receives no new brief
  and is `waiting`. On approval the task closes; on any other outcome it returns to `in_progress`
  and its owner is woken with the reason.

### 3.4 Notification caps

After-the-fact hooks fire often, so the kernel bounds what rules can send:

- **F-23** For each `(rule, recipient)` pair, at most one `notify` per 60 s of trial time and at most 20 per
  trial. Excess notifications are dropped and counted in `summary.json`.
- **F-24** A notification never wakes an agent more than once: if the recipient already has an undelivered
  notification from the same rule, the new text replaces the old.
- **F-24a** Notifications raised from `tool.result` and `usage.update` are queued, never delivered: they are read
  at the recipient's next wake. Otherwise a notification causes a model turn, which raises `usage.update`, which
  can notify again. Notifications from every other hook are delivered.
- **F-24b** Every rule-authored string that reaches an agent (refusal reason, notification, defer question) is
  logged in the trace with the rule key and its length, so the amount of text a rulebook injects can be measured
  and compared between versions.
- **F-24c** Every refuse, defer, notify and route a rule produces on a real raise is logged as a rule-decision
  event with the fields of TR-4a (`rule`, `value`, `hook`, `effect`, `task`, `thread`, `thread_type`, `member`,
  `reason`), and `summary.json` counts evaluations and each effect per rule and hook (TR-5). The counts are
  per handler return: a rule named only in `also_refused` or `also_deferred` (F-7, F-8) is counted too.
  Allows are counted, not logged.
  **Rule-decision logging.** Every refuse, defer, notify and route decision is one event in `forum.jsonl` (rule,
  hook, effect, task, thread, member, reason). Allow decisions are counted (evaluations and allows per rule and
  hook in `summary.json`) but not logged one by one. Rule errors are logged as events. This is what "the kernel
  logs every rule decision" means in all documents.
  A rule in `describe_only` mode (K-7a) is not evaluated, so it produces no event and no count.

### 3.5 Routing

When a forum event should reach agents, the kernel first computes the default routing, then raises
`message.route` so rules can change it.

- **F-25** Default routing (today's behaviour, `ForumRuntime.route`):
  - a post: every participant of its thread plus every mentioned agent, minus the author. A recipient goes in
    `deliver` if it is the manager, is `working` or `waiting`, is mentioned, or the author is the thread's owner
    or the manager; an `idle` member that is none of these goes in `queue`. (Today a finished worker is woken
    only by the thread owner's post or a mention, `wakesFinished`; peers' posts wait in its inbox.)
  - a task closing: the manager, in `deliver`;
  - a thread closing: every participant except the closer, in `deliver`;
  - an assignment, a request, a decision outcome, a notification: the named agent, in `deliver`.
- **F-26** `deliver` means: put in the agent's inbox and wake it (steer it if it is mid-turn, return from its
  `wait`, or resume it if idle, subject to `member.resume`). `queue` means: put in its inbox without waking it;
  it reads the message at its next wake.
- **F-27** Handlers for `message.route` run in rule-key order; each receives the routing produced so far in
  `event.routing` and may return `route(...)` to replace it. Agents that are not known are dropped. An agent may
  not be both delivered and queued; `deliver` wins.
- **F-28** Requests, decision outcomes and kernel notifications are not routable: the kernel does not raise
  `message.route` for them, so a rule cannot hide an approval request or a refusal.
- **F-29** Read permission holds across routing. After routing is final, for each recipient that is not a
  participant of the post's thread the kernel resolves `thread.read` as that recipient. If it is refused the
  recipient receives "You were mentioned in <thread>, which you may not read" without the post's text. (Today a
  mention delivers the text to any named agent, which would defeat `thread.read: participants`.)
- **F-30** `list_threads` shows, for a thread the caller may not read, its id, type and status only.

---

## 4. State view

Every handler receives the same `state` object. It is rebuilt (or structurally shared) per event and deeply
frozen.

| Id | Field | Content |
|---|---|---|
| S-1 | `state.clock` | `{ now, started_at, elapsed_sec }` |
| S-2 | `state.manager` | The manager's agent name (`"manager"`). |
| S-3 | `state.limits` | `{ usd_per_trial, wall_clock_sec }` and `{ spent_usd, remaining_usd, remaining_sec }`. |
| S-4 | `state.plan` | `{ revision, submitted }` and `tasks`: map of task id to `{ id, title, goal, labels[], owner, collaborators[], depends_on[], files[], thread, state, created_by, started_at, closed_at, closed_by, summary, evidence, reopened }`. |
| S-5 | `state.members` | Map of name to `{ name, role_card ({ name, tools, thread_types } or null), persona, state (unspawned, working, waiting, idle, stopped), current_task, tasks_done[], tasks_touched[], files_touched[], spawned_at, last_active_at, idle_turns }`. `files_touched` lists paths from this member's successful `write` and `edit` calls. |
| S-6 | `state.threads` | Map of id to `{ id, type, title, goal, owner, participants[], tasks[], status, posts, posts_by{}, last_post_at, opened_at }`. |
| S-7 | `state.usage` | `trial`, `by_member{}` and `by_task{}`, each `{ usd, llm_calls, elapsed_sec }`. |
| S-8 | `state.requests` | Pending requests: `{ id, hook, requester, approver, rule, opened_at }`. |
| S-9 | `state.decisions` | The last 200 non-allow decisions: `{ seq, at, rule, hook, effect, actor, task, thread }`. `effect` is `refuse`, `defer`, `notify` or `route`, the same word the trace uses (TR-4a). |
| S-10 | `state.rulebook` | The resolved rulebook (all values), so a rule can read another rule's value. |
| S-10a | `state.posts(threadId)` | Post metadata, oldest first, at most the last 200: `{ id, author, at, kind, mentions[], chars }`. No text. |
| S-10b | `state.toolCalls(member)` | That member's last 200 tool calls: `{ seq, at, tool, paths[], mutating, is_error, exit_code, task, command }`, where `command` is the first 200 characters of a `bash` command and empty otherwise, and `exit_code` is set for `bash` when pi reports it (M1 verifies that a non-zero exit sets `is_error`). |
| S-10c | `state.effects(ruleKey)` | The last 200 effects that rule produced: `{ seq, at, hook, effect, recipients[], task, thread }`. This is how a stateless rule knows what it already did. |
| S-11 | helper functions | `state.task(id)`, `state.thread(id)`, `state.member(name)`, `state.tasksOf(name)`, `state.dependentsOf(taskId)`, `state.openDependencies(taskId)`, `state.ownersOfFile(path)` (owners of tasks whose `files` globs match), `state.minutesSince(time)`. All pure. |

Post text is not in the state view except through events (`thread.post` carries the text being posted). A rule
sees who posted when, and which tools ran with what result, but not what was said; this keeps handlers cheap and
keeps rules about conduct, not content.

Member states are `unspawned`, `working` (in a model turn), `waiting` (inside the `wait` tool, or its task is
`close_pending`), `idle` (no task in progress) and `stopped`. A member is **live** while it has a task in
progress, whether `working` or `waiting`; `team.max_live` bounds live members, as it bounds workers with a
running loop today. The cap is applied when a member is spawned or resumed.

Quiescence: when no agent is in a model turn, nothing is undelivered, and at least one member is `waiting`, the
kernel wakes the manager once with "Every live member is waiting and no agent is working" and logs
`quiescent`. This is what guarantees a team blocked on each other, or on an idle member the live cap keeps
asleep, always comes back to the manager (requirement N-4).

Task states are `pending`, `in_progress`, `close_pending`, `closed`, `cancelled` and `stalled`. "Blocked" is
derived: a pending task with an open dependency. A task has exactly one `owner`, who is briefed, held to its
rules and closes it, and any number of `collaborators`, who are joined to its thread and receive its messages.

---

## 5. Rule file contract

### 5.1 Shape

```ts
// versions/v000-base/rules/task.close.ts
import type { RuleFactory } from "../../../kernel/src/api.ts";   // type-only import, erased at run time

const rule: RuleFactory = ({ allow, refuse, defer, notify }) => ({
  key: "task.close",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["self", "evidence", "manager"] },
  default: "self",
  describe: {
    self: "Closing: an owner closes its own task with a summary.",
    evidence: "Closing: a task closes only with evidence: the commands run to check the work and what they printed.",
    manager: "Closing: only the manager closes a task; an owner's close is sent to the manager for approval.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (event.actor.role === "member" && event.actor.name !== event.owner)
        return refuse("Only the task's owner or the manager can close it.");
      if (value === "evidence" && (event.evidence ?? "").trim().length < 20)
        return refuse("Give the commands you ran to check the work and what they printed (at least a line).");
      if (value === "manager" && event.actor.role !== "manager" && !event.approved)
        return defer(state.manager, `Close ${event.task}?`);
      return allow();
    },
  },
});
export default rule;
```

### 5.2 Requirements

- **R-9** One rule per file; the file name is `<key>.ts`. The default export is a `RuleFactory`.
- **R-10** A rule file contains no `import` other than `import type`, and its only export is the default
  export, written as the file's last statement (`export default rule;`). It uses no global other than
  deterministic ECMAScript built-ins. The sandbox (5.4) removes `process`, `require`, `fetch`, timers, dynamic
  `import()`, `eval`, `Function`, `Date` and `Math.random` from the handler's scope; the check gate also rejects
  these identifiers statically so the author gets an early, clear error.
- **R-11** Rule files use only TypeScript syntax that Node 24 can strip (no `enum`, no `namespace`, no parameter
  properties), because the sandbox runs TypeScript directly with no build step.
- **R-12** `value` is one of: `{ kind: "enum", values: string[] }`, `{ kind: "bool" }`,
  `{ kind: "int", min, max, nullable? }`, or `{ kind: "object", fields: { <name>: <one of the three scalar
  kinds> } }` for a rule that needs more than one parameter (for example a count and a window). No nesting.
- **R-13** `describe` gives one sentence per enum value (or a function of the value for other kinds). The
  sentence is what agents read in the reference guide, in the same words the refusal uses. Each sentence is at
  most 200 characters; a thread type's `description` is at most 300. Both are checked at load.
- **R-13a** A rule declares `enforcement`: `"prevented"` (the kernel stops the action), `"detected"` (the rule
  learns after the fact and can only notify), or `"prompt"` (the rule only adds text). The reference guide and
  the rulebook reference print it, and `summary.json` reports counts per class.
- **R-14** `on` maps hook names to handlers. A handler for a hook the kernel does not know is a load error.
- **R-15** Each rule file has a sibling test file `<key>.test.ts` that runs under `node --test` with the kernel's
  rule-test harness (`kernel/src/testing.ts`). The harness offers two levels: build an event and a state view and
  assert the handler's effect; and run a scripted trial with given agent scripts against a version folder and
  assert on its trace. The test MUST cover every value. For a rule added after `v000-base` it MUST also assert
  that every handler allows under the default.
- **R-16** The kernel loads `rules/*.ts` except `*.test.ts`, calls each factory with the effect constructors, and
  validates the result. A duplicate key, a malformed declaration, or a default not in `value` stops the trial
  before any agent starts (exit code 2, the offending file named).

### 5.3 Per-hook fixture rules

- **R-16a** No hook, effect or value ships untested. Every hook has at least one kernel test that raises it with
  a fixture rule (`kernel/test/fixtures/rules/`) and asserts each effect the hook accepts. Every value of every
  built-in rule is exercised by that rule's own test.

### 5.4 The rule sandbox

- **R-16b** The kernel loads each rule file as text, strips its types (`module.stripTypeScriptTypes`), rewrites
  the final `export default <name>;` statement to an assignment the loader can read (a `vm.Script` cannot parse
  `export`), and evaluates the result in a `node:vm` context whose globals are a frozen allow-list (ECMAScript
  built-ins minus the identifiers in R-10) plus the kernel's state-helper prelude. Loading itself runs under a
  time limit, so a loop at the top level of a rule file is a load error.
- **R-16c** Each handler is called by a script inside the context, so `HANDLER_TIMEOUT_MS` applies to it. The
  event and state view are passed in as deeply frozen plain data created inside the context, and the returned
  effect is copied out as plain data (no getters, proxies or functions survive), so a handler cannot reach
  kernel objects and a hostile return value cannot run code in the kernel.
- **R-16d** A synchronous infinite loop in a rule must not stall the trial: today the wall-clock limit is a
  `setTimeout` in the same process, which a looping handler would block. The sandbox timeout is what protects the
  trial limits.
- **R-16e** Milestone M1 begins with a short spike proving this loading path on Node 24 in the task sandbox
  image. If `vm` proves unworkable the fallback is one worker thread for rule evaluation with a synchronous
  `Atomics.wait` timeout; the rule file contract does not change either way.
- **R-16f** (added at M1 from the spike, 1 December 2026) Rule code is synchronous: a rule file that contains
  the keywords `async` or `await` (outside comments, strings and regular expressions) or a dynamic `import()` is a
  load error naming the file, and `Promise` is not among the sandbox globals. A timeout that interrupts a promise
  job inside a `vm` context aborts the whole Node process when async hooks are enabled, so promises cannot be
  allowed in rule code. A handler returns its effect directly; a thenable result is a `threw` rule error. A rule
  that exhausts memory crashes its trial (`vm` cannot cap memory; `spike-rule-sandbox.md`, decision). To make the
  check exact, the loader also refuses, as load errors naming the file and line: a backslash or a non-ASCII
  character in code (identifiers must be ASCII; strings, template text, regular expressions and comments may hold any
  character), the HTML-like comments `<!--` and `-->`, and a `/` whose reading as division or regular expression is
  ambiguous (put the expression in parentheses). The R-10 identifiers are refused at load the same way.

### 5.5 API surface

`kernel/src/api.ts` is the only kernel file a rule author needs. It exports types: `RuleFactory`, `Rule`,
`HookName`, one event type per hook, `StateView`, `Effect`. Its only values are three constants: `API_VERSION`
(an integer) and the name lists `HOOKS` and `EFFECTS`, for the kernel and its tests; a rule file never imports a
value (type imports only). The file is
written and frozen at `API_VERSION = 1` in milestone MC (WC.2), with the exported signatures of
`kernel/src/testing.ts`, so the Evolver team can build against it before the kernel implements it. A version's
`manifest.json` records the API version it was written for; the kernel refuses a version whose API version it
does not support.

The frozen file is complete: all 20 hooks with their event types, the 5 effects and the full state view of
section 4. Milestones M1 to M3 implement a subset of it (the hooks today's rules need, and the state fields
that exist today). A hook the kernel does not raise yet is still a valid key of `on`: a handler for it loads
and is not called. `decorum/evolver/contracts/hook-status.md` lists each hook as "raised from M1" or
"declared, raised from M4". The Evolver runs only against M4 or later.

---

## 6. Rulebook file

### 6.1 Structure

```yaml
name: <string>                # required
description: <string>         # optional

limits:                       # kernel-enforced; fixed per experiment
  usd_per_trial: <number | null>
  wall_clock_sec: <number | null>

forum:                        # forum-wide value of every forum-scoped key
  <key>: <value>

thread_types:                 # at least one type
  <type name>:
    description: <string>     # required; shown to agents choosing a type
    auto_open: <bool>         # kernel option
    auto_join: <bool>         # kernel option
    <key>: <value>            # any key whose scope includes thread_type

norms: <string>               # prompt-only text every agent reads; frozen in phase 1
```

### 6.2 Validation (all errors name the file and the key)

- **R-17** Unknown top-level section, unknown key, or a value outside the key's schema: refused.
- **R-18** Completeness: every registered key with `forum` scope MUST appear under `forum`. Every thread type MUST
  set `description`, `auto_open`, `auto_join` and every key whose scope is `thread_type` only. A key with both
  scopes is optional under a thread type. A missing key is an error, not a default. (The `default` in a rule file
  is used only by the `rulebook complete` command and by the gate's default and base-equivalence checks.)
- **R-19** A `forum`-only key under a thread type: refused (R-8).
- **R-20** Thread type names match `[a-z][a-z0-9_-]{0,23}`. At most 8 thread types.
- **R-21** At most one thread type has `auto_open: true` in phase 1 (the general thread).
- **R-22** Cross-key checks owned by the kernel: `team.min <= team.max` when `team.max` is not null;
  `team.max_live >= 1`.
- **R-23** `limits` values in the rulebook are the experiment's defaults. The launcher may tighten them per run
  (benchmark time limit, spend cap); it never loosens `wall_clock_sec` beyond the benchmark's. The Evolver may
  not edit `limits`; the check gate compares it with the parent version.
- **R-24** `node kernel/src/main.ts rulebook complete --version-dir <dir>` prints the rulebook with any missing key filled from the rule's
  default, in canonical key order. `node kernel/src/main.ts rulebook check --version-dir <dir>` validates without running a trial. Both
  are CLI subcommands of the kernel.

### 6.3 Run-time overrides

- **R-25** The CLI accepts `--set <section>.<key>=<value>` (repeatable), for example `--set forum.team.max=4`.
  Overrides are validated like the file, recorded in `summary.json` under `rulebook_overrides`, and appended to
  the rulebook's description. The existing flags `--min-workers`, `--max-workers`, `--max-live-workers` and
  `--budget-usd` remain as aliases for `forum.team.min`, `forum.team.max`, `forum.team.max_live` and
  `limits.usd_per_trial`. Evaluation runs for the experiment MUST have no overrides other than limits.

---

## 7. Kernel options

Behaviour implemented in the kernel, value chosen in the rulebook.

| Key | Section | Values | Behaviour |
|---|---|---|---|
| `workspace` | forum | `shared`, `isolated` | `shared`: every agent works in the task checkout. `isolated`: each member gets a git worktree on branch `decorum/<name>`, created when it is spawned; the manager gets `merge_member`; closing a task commits the member's worktree. Same as today's rule. |
| `team.spawn` | forum | `on_assign`, `upfront` | `on_assign`: a member's session is created when its first task starts. `upfront`: every team entry is spawned when the plan is accepted (each still passes `member.spawn`). |
| `member.idle_turns` | forum | int ≥ 1 (3) | Consecutive idle turns after which a member's task is marked stalled (H-10). Today: 3 (two nudges, then stopped). |
| `request.timeout_sec` | forum | int ≥ 30 (600) | How long a deferred request waits for the manager before it expires (F-21). |
| `auto_open` | thread type | bool | The kernel opens one thread of this type at `trial.start`, owned by the manager, titled by the type name. |
| `auto_join` | thread type | bool | Every member becomes a participant of every open thread of this type when it is spawned (raising `thread.join` with cause `auto`). |

Kernel options are declared in `kernel/src/options.ts` with the same `value`, `default` and `describe` fields as
rules, so the registry, the completeness check and the reference guide treat rules and options uniformly.

---

## 8. Built-in rules (ship in `v000-base/rules/`)

Nineteen rule files. For each: key, scope, values (default first), the hooks it handles and exactly what it does.
"Refuse" always carries a reason that says what is missing and what to do instead.

### 8.1 Forum-scoped (`task.close` and `thread.create` also thread type)

| Id | Key | Values | Hooks | Behaviour |
|---|---|---|---|---|
| BR-1 | `manager.edits` | `false`, `true` | `tool.call` | `false`: refuse the manager's `write` and `edit` ("assign the change to a member"). Ports `checkAuthorityTool`. |
| BR-2 | `team.min` | int ≥ 0 (3) | `trial.end` | Refuse while fewer than the value of members have been spawned. Ports `checkFinishTrial`. |
| BR-3 | `team.max` | int ≥ 0 or null (6) | `member.spawn`, `plan.submit`, `plan.amend` | Refuse a spawn that would exceed the value; refuse a plan or a team addition whose team is larger than the value. Ports `checkSpawn` (total). |
| BR-4 | `team.max_live` | int ≥ 1 (4) | `member.spawn`, `member.resume` | Refuse when the number of live members (working or waiting on a task in progress) is already the value. Ports `checkSpawn` (live) and `checkResume`. |
| BR-5 | `plan.amend` | `manager`, `propose`, `any` | `plan.amend` | `manager`: refuse a change by a member. `propose`: defer a member's change to the manager. `any`: allow. The manager's own changes are always allowed. |
| BR-6 | `task.assign` | `manager`, `self_claim` | `task.assign` | `manager`: refuse a claim. `self_claim`: allow a member to claim a pending task that has no owner. The manager's assignments are always allowed. |
| BR-7 | `task.start` | `any`, `deps_done` | `task.start` | `deps_done`: refuse while `open_dependencies` is not empty. |
| BR-8 | `task.close` | `self`, `evidence`, `manager` | `task.close` | As in 5.1. In all values, refuse a close by a member that is not the task's owner. |
| BR-9 | `task.files` | `none`, `owned` | `tool.call` | `owned`: refuse a member's `write` or `edit` when any path is outside the `files` globs of its current task, if that task declares files. Does not see `bash`. |
| BR-10 | `thread.create` | `manager`, `request`, `open` | `thread.create` | `manager`: refuse a member. `request`: defer a member's creation to the manager. `open`: allow. Scope: forum and thread type, so a type can be made manager-only. |
| BR-11 | `member.idle` | `quiet`, `tell_manager` | `member.idle` | `quiet`: nothing (the kernel nudges the member itself, H-10). `tell_manager`: from the second consecutive idle turn, notify the manager that the member is not progressing. |
| BR-12 | `trial.end` | `manager`, `all_tasks_closed` | `trial.end` | `all_tasks_closed`: refuse while any task is neither closed nor cancelled, listing them. |
| BR-13 | `role.tools` | `enforce`, `ignore` | `tool.call` | `enforce`: refuse `write` and `edit` by a member whose role card sets `tools: no_edit`. |

### 8.2 Thread-scoped (`thread_type`, and `forum` as fallback where noted)

| Id | Key | Scope | Values | Hooks | Behaviour |
|---|---|---|---|---|---|
| BR-14 | `thread.join` | thread type | `assigned`, `request`, `open` | `thread.join` | Causes `assignment` and `auto` are always allowed. Cause `self` or `post`: `assigned` refuses; `request` defers a `self` join to the manager and refuses a `post` join; `open` allows. |
| BR-15 | `thread.read` | both | `all`, `participants` | `thread.read` | `participants`: refuse a non-participant. The manager always may. Ports `checkRead`. |
| BR-16 | `thread.post` | both | `all`, `participants` | `thread.post` | `participants`: refuse a non-participant. Ports `checkPost`. |
| BR-17 | `thread.notify` | thread type | `all`, `mentions`, `digest` | `message.route` | Applies to posts only. `all`: keep the default. `mentions`: deliver to mentioned agents only (`@all` means every participant); queue for nobody. `digest`: deliver to mentioned agents; queue for the other participants. |
| BR-18 | `thread.tools` | thread type | `inherit`, `no_edit` | `tool.call` | `no_edit`: refuse `write` and `edit` by a member whose current task's thread has this type. Does not see `bash`. |
| BR-19 | `thread.max_members` | thread type | int ≥ 1 or null | `thread.join` | Refuse a join that would take participants (the owner excluded) past the value. |

### 8.3 Rules deliberately not in the base

Post caps, stall escalation, per-task spending shares, a required test run before closing, and debate threads
are left for the Evolver. `07-evolver-interface.md` uses the test-run rule (`task.verify`) as the worked example
and as the dry-run acceptance exercise. A reviewer-approval rule needs a member as approver and is not
expressible in phase 1 (F-17).

---

## 9. The base rulebook

`versions/v000-base/rulebook.yaml`:

```yaml
name: base-1
description: >-
  Manager-led forum with a plan of tasks, a general thread and work threads. The manager plans, assigns and
  verifies and does not edit files; members own tasks.

limits:
  usd_per_trial: 10
  wall_clock_sec: 9000

forum:
  manager.edits: false        # false | true
  workspace: shared           # shared | isolated            (kernel option)
  team.min: 3                 # integer >= 0
  team.max: 6                 # integer >= 0 | null
  team.max_live: 4            # integer >= 1
  team.spawn: on_assign       # on_assign | upfront          (kernel option)
  plan.amend: manager         # manager | propose | any
  task.assign: manager        # manager | self_claim
  task.start: any             # any | deps_done
  task.close: self            # self | evidence | manager
  task.files: none            # none | owned
  thread.create: manager      # manager | request | open
  thread.read: all            # all | participants
  thread.post: all            # all | participants
  member.idle: quiet          # quiet | tell_manager
  member.idle_turns: 3        # integer >= 1                 (kernel option)
  request.timeout_sec: 600    # integer >= 30                (kernel option)
  trial.end: manager          # manager | all_tasks_closed
  role.tools: enforce         # enforce | ignore

thread_types:
  general:
    description: Whole-team channel for questions, notices and requests. Opened at the start; everyone is in it.
    auto_open: true
    auto_join: true
    thread.join: open         # assigned | request | open
    thread.notify: mentions   # all | mentions | digest
    thread.tools: inherit     # inherit | no_edit
    thread.max_members: null  # integer >= 1 | null
  work:
    description: Discussion of one or more tasks between their owners and the manager.
    auto_open: false
    auto_join: false
    thread.join: assigned
    thread.notify: all
    thread.tools: inherit
    thread.max_members: null

norms: ""
```

Nineteen forum keys (four of them kernel options) and, per thread type, a description, two kernel options and
four rule keys. Any key with both scopes (`thread.read`, `thread.post`, `thread.create`, `task.close`) may also
be set under a thread type.

---

## 10. What the Evolver may change (informative; normative version in `07-evolver-interface.md`)

| Change | Allowed in phase 1 |
|---|---|
| A value of any rule or kernel option under `forum` or a thread type | Yes |
| Add, remove or rename a thread type; edit its description | Yes |
| Add a rule file with its test and its key in the rulebook | Yes |
| Change or delete a built-in rule file | Yes, with its test updated; the base-equivalence check still applies |
| `limits`, `norms`, `playbook/`, `team/` | No |
| Anything under `kernel/`, `prompts/`, `evolver/` | No. A hook request is written to the proposer's output folder; the host files it under `evolver/hook-requests/` (E-11) |
