# 01: How a trial runs

Draft (phase 1, W6.9). A trial is one attempt by the forum to solve one task. This guide follows a trial from the
first prompt to grading and shows where each of the 20 hooks fires. Exact event fields are in
[`../reference/hooks.md`](../reference/hooks.md); the state a rule sees is in [`../reference/state.md`](../reference/state.md).

## The agents

| Agent | Name | What it does |
|---|---|---|
| Manager | `manager` | Reads the task, writes the plan, assigns tasks, follows the work, answers requests, verifies, ends the trial. One per trial |
| Member | chosen in the plan (`[a-z][a-z0-9-]{0,23}`, never `manager`, `all` or `kernel`); default `m1`, `m2`, ... | Owns tasks and works on them, one at a time. Each member is one model session for the whole trial |
| Kernel | `kernel` | Not a model: raises hooks on its own (`task.start`, the clock), nudges idle members, sends notices |

A member may be given a **role card** from the version's `team/` folder (`implementer`, `tester`, `reviewer`,
`investigator`): a persona and two settings, `tools` (`inherit` or `no_edit`, enforced by the rule `role.tools`) and
`thread_types` (advice to the manager only). Member states are `unspawned`, `working` (in a model turn), `waiting`
(inside `wait`, or its task awaits the manager's approval), `idle` (no task in progress) and `stopped`. A member is
**live** while it has a task in progress (`working` or `waiting`); `team.max_live` bounds live members.

## Plan, tasks, threads

- The **plan** is a list of tasks and a team. The manager submits it once with `submit_plan`; afterwards it changes
  through `amend_plan`, `reopen_task` and the members' `propose_task`. Every agent can see the plan (`list_tasks`).
- A **task** has ids `K1`, `K2`, ... and one **owner** (briefed, held to its rules, closes it) and any number of
  **collaborators** (joined to its thread). It may list `depends_on`, `files` (globs) and `labels` (free strings
  rules may read). Task states: `pending`, `in_progress`, `close_pending` (a close waits for the manager),
  `closed`, `cancelled`, `stalled`. "Blocked" is a pending task with an open dependency (a cancelled dependency is
  satisfied; a stalled one is open).
- A **thread** (`T1`, `T2`, ...) is a conversation of **posts** (`P1`, ...) with participants. Every thread has
  exactly one **thread type**, a name from the rulebook's `thread_types`. A type bundles the values of the
  thread-scoped keys. The base has two: `general` (opened by the kernel at the start, everyone in it) and `work`
  (opened for tasks, its participants are their owners and the manager).
- A **request** (`R1`, ...) is an action a rule deferred to the manager; the manager answers it with `decide`.

## The tools

Every agent has pi's coding tools: `read`, `bash`, `edit`, `write`, `grep`, `find`, `ls`. The forum tools:

| Tool | Who | Hook it raises |
|---|---|---|
| `post` (thread, text, kind) | both | `thread.post`; then `thread.join` (cause `post`) if the author is not a participant; then `message.route` |
| `read_thread` | both | `thread.read` |
| `list_threads` | both | `thread.read` per thread, as a probe, to decide what to show |
| `list_tasks` | both | none: the plan is visible to everyone |
| `open_thread` | both | `thread.create` |
| `join_thread` | both | `thread.join` (cause `self`) |
| `wait` | both | none |
| `submit_plan` | manager | `plan.submit`; then `thread.create` and `task.assign` for what the plan holds |
| `amend_plan` | manager | `plan.amend`, once per change |
| `assign_task` | manager | `task.assign` |
| `reopen_task` | manager | `plan.amend` (change kind `reopen_task`) |
| `close_thread` | manager | `thread.close` |
| `decide` | manager | re-raises the deferred hook on approve |
| `merge_member` | manager, only under `workspace: isolated` | none |
| `claim_task` | member | `task.assign` (with `claim: true`) |
| `close_task` | member (the manager may close any task too) | `task.close` |
| `propose_task` | member | `plan.amend` (change kind `add_task`) |

Every tool call, forum tools included, first raises `tool.call`, and when it returns, `tool.result`. Which tools an
agent has never depends on a rule: rules refuse calls, they do not add or remove tools. A refusal reaches the agent
as the tool's error text, starting with `Refused by the rulebook (<rule key>): `.

## The timeline, with the hooks

1. **Setup.** The kernel loads the version (a broken rule file stops the trial before any agent starts), builds
   the prompts from the templates, the playbook and the rulebook's `describe` sentences, and opens the thread type
   with `auto_open: true` (the `general` thread). Hook: **`trial.start`** (after; notify only).
2. **The manager reads the task** with the coding tools. Every call: **`tool.call`** (before) and
   **`tool.result`** (after). Every model response: **`usage.update`** (after). Every 30 seconds of trial time:
   **`clock.tick`** (after).
3. **The plan.** `submit_plan` raises **`plan.submit`**. Before accepting it the kernel probes `thread.create` for
   each planned thread and `task.assign` for each owned task; if anything refuses, nothing is created and every
   refusal is listed. Then threads open (**`thread.create`**), owners are set (**`task.assign`**), participants join
   (**`thread.join`**, cause `assignment` or `auto`).
4. **A task starts.** When an owner is free and its task is `pending`, the kernel raises **`member.spawn`** (if the
   member has no session yet; with `team.spawn: on_assign` that is when its first task starts) and
   **`task.start`** (actor `kernel`). If allowed, the member gets the brief. A refused `task.start` leaves the task
   `pending`; the kernel tries again whenever a task closes, the plan changes or a member becomes idle.
5. **Members work.** Coding tools (`tool.call`, `tool.result`), posts (**`thread.post`**, then
   **`message.route`** before the post is delivered: rules may change who is woken and who only gets it in the
   inbox), reading (**`thread.read`**), new threads (**`thread.create`**), joining (**`thread.join`**), claiming
   and proposing (`task.assign`, `plan.amend`).
6. **A member's turn ends with its task still in progress.** The kernel raises **`member.idle`** (after) and nudges
   the member. After `member.idle_turns` such turns in a row (base: 3) the kernel marks the task `stalled`, tells the
   manager and frees the member. An idle member that is sent a message is woken through **`member.resume`**; a
   refusal keeps the message in its inbox until a place frees.
7. **A task closes.** `close_task` raises **`task.close`**. Allowed: the task is `closed`, the close is routed to the
   manager, and the member gets its next task or becomes idle. Deferred: the task is `close_pending` until the
   manager decides. The manager may send work back with `reopen_task` (**`plan.amend`**), cancel or add tasks with
   `amend_plan` (**`plan.amend`**), reassign with `assign_task` (**`task.assign`**), and close threads
   (**`thread.close`**).
8. **Requests.** A rule that defers an action creates a request for the manager; the requester is told at once and
   is never blocked. On `decide` approve the hook is raised again with `approved` set (deferrals are then ignored,
   refusals still apply); reject or a timeout (`request.timeout_sec`, base 600) closes it.
9. **The end.** When the manager ends its turn with no member working or waiting and an empty inbox, the kernel
   raises **`trial.end`**. Refused: the manager is sent back with the reason (each counts one wake; at 60 wakes the
   trial ends with `manager_wake_limit`). Allowed: the trial ends with `manager_done`. A trial also ends at its
   limits (`limits.usd_per_trial`, `limits.wall_clock_sec`), on a signal or on an error.
10. **After the trial.** The kernel commits the work (or leaves it, per the benchmark's commit policy) and writes
    `summary.json`. The task's hidden tests then grade the repository: pass or fail. Nothing in a trial, and no
    rule, sees the tests or the grade.

When no agent is in a model turn, nothing is undelivered and at least one member is `waiting`, the kernel wakes the
manager once ("Every live member is waiting and no agent is working"), so a team blocked on itself always comes back
to the manager.

## The fixed frame every rulebook shares

Some policy is the kernel's and no rulebook can change it. Name it in any account of a result:

- A member has at most one task `in_progress` or `close_pending`; its other tasks wait in assignment order.
- Task closes are routed to the manager.
- The plan is visible to every agent.
- Only the manager approves requests; a rule can defer only to the manager.
- The manager wake limit (60) and the trial's limits (`usd_per_trial`, `wall_clock_sec`), which are fixed per
  experiment.
- Notification caps: per rule and recipient at most one notice per 60 s and 20 per trial; notices from
  `tool.result` and `usage.update` are queued, not delivered; requests, decisions and kernel notices cannot be
  rerouted.
- The playbook, the role cards and the norms are frozen.

## The base rulebook

`decorum/versions/v000-base/rulebook.yaml` (name `base-1`): a manager-led forum. Every key, with its base value
(sentences for every value in [`../reference/rulebook.md`](../reference/rulebook.md)):

| Key | Base | Kind |
|---|---|---|
| `manager.edits` | `false` | rule |
| `workspace` | `shared` | kernel option |
| `team.min` / `team.max` / `team.max_live` | `3` / `6` / `4` | rules |
| `team.spawn` | `on_assign` | kernel option |
| `plan.amend` | `manager` | rule |
| `task.assign` / `task.start` / `task.close` / `task.files` | `manager` / `any` / `self` / `none` | rules |
| `thread.create` / `thread.read` / `thread.post` | `manager` / `all` / `all` | rules (also settable per thread type) |
| `member.idle` | `quiet` | rule |
| `member.idle_turns` / `request.timeout_sec` | `3` / `600` | kernel options |
| `trial.end` / `role.tools` | `manager` / `enforce` | rules |
| per type: `auto_open` / `auto_join` | `general`: `true` / `true`; `work`: `false` / `false` | kernel options |
| per type: `thread.join` | `general`: `open`; `work`: `assigned` | rule |
| per type: `thread.notify` | `general`: `mentions`; `work`: `all` | rule |
| per type: `thread.tools` / `thread.max_members` | `inherit` / `null` in both | rules |

A **kernel option** is a key whose behaviour lives in the kernel because it needs actions a rule cannot take
(making a worktree, opening a thread). You may change its value; you cannot add options. Its rulebook entry looks
like a rule's.

## Which value a rule receives

A rule declares `scope`: `forum`, `thread_type`, or both.

- For an event with a thread, a rule with `thread_type` scope receives the value under that thread's type if the
  type sets it, otherwise the `forum` value. For `thread.create` the requested type is used; for `task.assign`,
  `task.start` and `task.close` the task's thread (or none).
- For `tool.call`, `tool.result`, `usage.update`, `member.spawn`, `member.resume` and `member.idle`, the thread is
  the one of the actor's current task (none for the manager).
- `trial.start`, `trial.end`, `plan.submit`, `plan.amend` and `clock.tick` always use the `forum` value.
- A rule with only `thread_type` scope is not called for an event with no thread. A `forum`-only key may not appear
  under a thread type.

Rules for one event are called in ascending order of key. If any rule refuses, the action is refused (the first
refusing rule's reason is used, and the others are listed); otherwise if any defers, it is deferred; otherwise it
proceeds. Notices from every rule are sent whatever the outcome.
