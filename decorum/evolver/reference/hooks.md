# Reference: hooks

Not generated: written by hand from `decorum/kernel/src/api.ts` (API version 1), because the generated references
are deferred. If this page and `api.ts` ever differ, `api.ts` is right. The same table of accepted effects is frozen
as data in `decorum/evolver/contracts/hook-effects.json`.

## Every event

| Field | Type | Meaning |
|---|---|---|
| `hook` | hook name | One of the 20 below |
| `seq` | integer | Rises by one per trial |
| `at` | ISO time | From the kernel clock |
| `actor` | `{ name, role }` | `role` is `manager`, `member` or `kernel` |
| `thread` | `{ id, type }` or null | The thread the action concerns (below) |
| `task` | task id or null | The task the action concerns |
| `approved` | `{ by, request }` or null | Set when the kernel raises the hook again after the manager approved a deferral |

`thread`: for `tool.call`, `tool.result`, `usage.update`, `member.spawn`, `member.resume` and `member.idle` it is the
thread of the actor's current task (null when it has none, or for the manager). It is always null for
`trial.start`, `trial.end`, `plan.submit`, `plan.amend`, `clock.tick` and `thread.create` (the requested type of a
new thread is `event.type`).

**Before** hooks are raised before the action and may stop it. **After** hooks report what already happened and may
only notify. Every hook accepts `allow()`, which is the same as returning nothing. An effect a hook does not accept
is discarded and logged as a rule error (`effect_not_accepted`).

## The 20 hooks

| # | Hook | Kind | Raised when | Extra event fields | Effects accepted |
|---|---|---|---|---|---|
| H-1 | `trial.start` | after | Setup is done, before the manager's first turn | none | notify |
| H-2 | `trial.end` | before | The manager ends its turn with no member working or waiting and an empty inbox | `open_tasks` (ids neither closed nor cancelled) | allow, refuse, notify |
| H-3 | `plan.submit` | before | The manager calls `submit_plan` and the plan is structurally valid | `plan`: `{ tasks, team, threads }` | allow, refuse, notify |
| H-4 | `plan.amend` | before | Anyone adds, updates, cancels or reopens a task, or adds a team entry; once per change | `change`: `{ kind, ... }` (below) | allow, refuse, defer, notify |
| H-5 | `task.assign` | before | A task is given an owner (`assign_task`, an owner in a plan) or claimed (`claim_task`) | `assignee`, `previous_owner` (or null), `claim` (true for `claim_task`) | allow, refuse, defer, notify |
| H-6 | `task.start` | before | The kernel is about to hand a member the brief for an assigned task (actor `kernel`) | `member`, `open_dependencies` (ids neither closed nor cancelled) | allow, refuse, notify |
| H-7 | `task.close` | before | `close_task` is called | `summary`, `evidence` (or null), `owner` (or null) | allow, refuse, defer, notify |
| H-8 | `member.spawn` | before | The kernel is about to create a member's session | `members` (team entries), `count`, `cause` (`task` or `upfront`) | allow, refuse, notify |
| H-9 | `member.resume` | before | The kernel is about to wake an idle member | `member`, `cause` (the kind of the event that would wake it, e.g. `post`) | allow, refuse, notify |
| H-10 | `member.idle` | after | A member's turn ended while it still has a task in progress | `member`, `consecutive` (idle turns in a row, from 1), `last_text` | notify |
| H-11 | `thread.create` | before | `open_thread` is called, or a plan carries threads | `type`, `title`, `goal`, `tasks` | allow, refuse, defer, notify |
| H-12 | `thread.join` | before | An agent is about to become a participant | `member`, `cause` (`self`, `assignment`, `auto`, `post`) | allow, refuse, defer (cause `self` only), notify |
| H-13 | `thread.read` | before | `read_thread` is called; also probed for routing and listing | none | allow, refuse, notify |
| H-14 | `thread.post` | before | `post` is called | `text`, `mentions`, `kind` | allow, refuse, notify |
| H-15 | `thread.close` | before | `close_thread` is called | `summary` | allow, refuse, notify |
| H-16 | `message.route` | before | The kernel is about to deliver a forum event to agents | `message` (below), `routing`: `{ deliver, queue }` | route |
| H-17 | `tool.call` | before | Any tool call by any agent, forum tools included | `tool`, `input`, `paths`, `mutating` | allow, refuse, notify |
| H-18 | `tool.result` | after | A tool call returned | `tool`, `input`, `paths`, `paths_exact`, `is_error`, `output_head` (first 2,000 characters) | notify |
| H-19 | `usage.update` | after | A model response was accounted | `delta_usd` | notify |
| H-20 | `clock.tick` | after | Every 30 s of trial time; none after the trial stops | `elapsed_sec` | notify |

## Notes per hook

- **`trial.end`** refused: the manager is sent back with the reason; each refusal counts one wake toward the limit
  of 60.
- **`plan.submit`** is atomic: after it the kernel probes `thread.create` for every planned thread and
  `task.assign` for every owned task; if anything refuses, nothing is created and every refusal is listed.
- **`plan.amend`** change kinds: `{ kind: "add_task", task }` (a planned task: `id`, `title`, `goal`,
  `instructions`, `owner`, `collaborators`, `depends_on`, `files`, `labels`); `{ kind: "update_task", task, fields }`
  (`fields` may set `title`, `goal`, `instructions`, `collaborators`, `depends_on`, `files`, `labels`);
  `{ kind: "cancel_task", task, reason }`; `{ kind: "reopen_task", task, reason }`; `{ kind: "add_member", member }`
  (a team entry `{ name, role_card, persona }`). Reopening is a plan change; there is no reopen hook. The manager's
  own changes are always allowed by `plan.amend` in the base.
- **`task.start`** is raised only by the kernel, when a task has an owner who has no task in progress and the task
  is `pending`. A refusal leaves it `pending` and is logged once per distinct reason; the kernel raises the hook
  again whenever a task closes, the plan changes or a member becomes idle.
- **`task.close`** deferred: the task is `close_pending` and its owner waits; on approval it closes, otherwise it
  returns to `in_progress` and the owner is told why.
- **`member.spawn`** is raised once per member (count 1); a refusal leaves the member's task `pending` and is retried
  like `task.start`.
- **`member.resume`** refused: the waking message stays in the member's inbox; the hook is raised again when another
  member becomes idle or closes a task.
- **`member.idle`**: the kernel nudges the member itself and, at `member.idle_turns`, marks the task `stalled`,
  tells the manager and frees the member. A rule here can only add notices.
- **`thread.join`** with cause `post`: an agent posts in a thread it is not in. A refusal refuses the join only,
  not the post; `thread.post` decides the post.
- **`message.route`**: `message` is `{ kind: "post", seq, thread, post }` (post metadata: `id`, `author`, `at`,
  `kind`, `mentions`, `chars`; no text), `{ kind, seq, task, thread, by }` for `task_assigned`, `task_closed`,
  `task_stalled`, `task_reopened`, `task_cancelled`, or `{ kind: "thread_closed", seq, thread, by }`. Handlers run in
  key order; each receives the routing so far and may replace it with `route({ deliver, queue })`. Unknown agents are
  dropped; an agent in both lists is delivered. Requests, decision outcomes and kernel notices are never routed.
  After routing, a recipient that may not read the thread (by `thread.read`) gets only "You were mentioned in
  <thread>, which you may not read".
- **`tool.call`**: `paths` are the repository-relative paths the kernel finds in the input of `read`, `write`,
  `edit`, `grep`, `find` and `ls`; empty for `bash`. `mutating` is true for `write` and `edit` only. A `bash`
  command that writes files cannot be prevented.
- **`tool.result`** for `bash`: `paths` lists the files the command changed (from `git status` before and after);
  `paths_exact` is false when another agent had an edit in flight in the same checkout. Notices from this hook are
  queued, not delivered.
- **`usage.update`**: notices from this hook are queued, not delivered.

## Effects

| Effect | Constructor | What the kernel does |
|---|---|---|
| allow | `allow()` or return nothing | The action proceeds |
| refuse | `refuse(reason)` | The action does not happen; `reason` (cut at 500 characters) is the tool's error text; a `decision` event is logged |
| defer | `defer(approver, question?)` | Held as a request for the manager (any other approver, or the manager's own action: discarded). Only `plan.amend`, `task.assign`, `task.close`, `thread.create`, `thread.join` (cause `self`) |
| notify | `notify(agents, text)` | A notice from `kernel` to each agent (text cut at 500 characters), within the caps; may accompany any other effect |
| route | `route({ deliver, queue })` | Replaces the routing of the message; `message.route` only |

A handler may return one effect, an array, or nothing. For one event every rule's handler is called in ascending
key order. Any refuse: refused, with the first refusing rule's reason, the others listed in `also_refused`. Else any
defer: deferred to the first deferring rule, the others listed in `also_deferred`. Else allowed. Notices from every
handler are applied whatever the outcome. On the raise after an approval, defers are ignored and refusals still
apply (the request then closes as `approved_then_refused`).
