# Reference: the rulebook of `v000-base`

Not generated: written by hand from the registry of `decorum/versions/v000-base/` (its 19 rule files and the six
kernel options of `decorum/kernel/src/options.ts`), because the generated references are deferred. If this page and
the files ever differ, the files are right. For another version, read its `rules/` and run the commands below.

Each key below lists its scope, its values, its default, its value in `v000-base`, its enforcement class (rules
only), the hooks it handles and the file that implements it, then the `describe` sentence of each value: the sentence
every agent reads in its prompt when that value is in force. Defaults matter in two places only: `rulebook complete`
fills a missing key with it, and the gate's default and base-equivalence checks use it. In a rulebook a missing key
is an error. The built-in rules may restrict at their default (`manager.edits: false`, `team.min: 3`); a rule added
later must not.

```sh
node decorum/kernel/src/main.ts rulebook check --version-dir decorum/versions/v000-base
node decorum/kernel/src/main.ts rulebook complete --version-dir decorum/versions/v000-base
```

`rulebook check` validates without running a trial: unknown sections or keys, values outside a key's schema, missing
keys, a `forum`-only key under a thread type, sentence caps (200 characters; a thread type's `description` 300),
thread type names (`[a-z][a-z0-9_-]{0,23}`, at most 8 types, at most one with `auto_open: true`), `team.min` at most
`team.max`, `team.max_live` at least 1. `rulebook complete` prints the rulebook with every missing key filled from its
default, in canonical order. Both take `--set <section>.<key>=<value>` (for example `--set forum.task.start=deps_done`
or `--set thread_types.work.thread.notify=digest`) to try a value without editing the file.

## The layout of `rulebook.yaml`

| Section | Content | You may change it |
|---|---|---|
| `name`, `description` | The rulebook's name (`base-1`) and a description | Yes |
| `limits` | `usd_per_trial` (10), `wall_clock_sec` (9000) | No |
| `forum` | One value per key with `forum` scope: the 15 forum rules below and four kernel options | Yes |
| `thread_types` | Per type (`general`, `work`): `description` (at most 300 characters), `auto_open`, `auto_join`, every `thread_type`-only key, and optionally any key with both scopes (`task.close`, `thread.create`, `thread.read`, `thread.post`) | Yes |
| `norms` | Prompt-only text every agent reads (`""`) | No |

The two thread types of `v000-base`:

| Type | `description` |
|---|---|
| `general` | Whole-team channel for questions, notices and requests. Opened at the start; everyone is in it. |
| `work` | Discussion of one or more tasks between their owners and the manager. |

## Rules: forum keys

### `manager.edits` (BR-1)

Scope `forum`. Values: `true`, `false`. Default `false`. In `v000-base`: `false`.
Enforcement `prevented`. Hooks: `tool.call`. File: `decorum/versions/v000-base/rules/manager.edits.ts`.

| Value | Sentence |
|---|---|
| `true` | Editing: the manager may write and edit files itself. |
| `false` | Editing: the manager does not write or edit files; it assigns every change to a member. |

### `team.min` (BR-2)

Scope `forum`. Values: an integer ≥ 0. Default `3`. In `v000-base`: `3`.
Enforcement `prevented`. Hooks: `trial.end`. File: `decorum/versions/v000-base/rules/team.min.ts`.

| Value | Sentence |
|---|---|
| `0` | Team size: the trial may end with any number of members started. |
| `3` | Team size: the trial ends only after at least 3 members have been started. |

For another number above 0 the sentence has the same form with that number.

### `team.max` (BR-3)

Scope `forum`. Values: an integer ≥ 0, or `null` (no cap). Default `6`. In `v000-base`: `6`.
Enforcement `prevented`. Hooks: `member.spawn`, `plan.submit`, `plan.amend`. File: `decorum/versions/v000-base/rules/team.max.ts`.

| Value | Sentence |
|---|---|
| `6` | Team size: the team has at most 6 members; a larger plan, team addition or start is refused. |
| `null` | Team size: the team may have any number of members. |

For another number the sentence has the same form with that number.

### `team.max_live` (BR-4)

Scope `forum`. Values: an integer ≥ 1. Default `4`. In `v000-base`: `4`.
Enforcement `prevented`. Hooks: `member.spawn`, `member.resume`. File: `decorum/versions/v000-base/rules/team.max_live.ts`.

| Value | Sentence |
|---|---|
| `4` | Live members: at most 4 members work on tasks at the same time; others wait for a free place. |

For another number the sentence has the same form with that number.

### `plan.amend` (BR-5)

Scope `forum`. Values: `manager`, `propose`, `any`. Default `manager`. In `v000-base`: `manager`.
Enforcement `prevented`. Hooks: `plan.amend`. File: `decorum/versions/v000-base/rules/plan.amend.ts`.

| Value | Sentence |
|---|---|
| `manager` | Plan changes: only the manager changes the plan; a member's change is refused. |
| `propose` | Plan changes: a member's change to the plan is sent to the manager, who approves or rejects it. |
| `any` | Plan changes: anyone may change the plan. |

### `task.assign` (BR-6)

Scope `forum`. Values: `manager`, `self_claim`. Default `manager`. In `v000-base`: `manager`.
Enforcement `prevented`. Hooks: `task.assign`. File: `decorum/versions/v000-base/rules/task.assign.ts`.

| Value | Sentence |
|---|---|
| `manager` | Assignment: the manager assigns every task; members do not claim tasks. |
| `self_claim` | Assignment: a member may claim a pending task that has no owner; the manager assigns the others. |

### `task.start` (BR-7)

Scope `forum`. Values: `any`, `deps_done`. Default `any`. In `v000-base`: `any`.
Enforcement `prevented`. Hooks: `task.start`. File: `decorum/versions/v000-base/rules/task.start.ts`.

| Value | Sentence |
|---|---|
| `any` | Starting: a task starts as soon as its owner is free. |
| `deps_done` | Starting: a task starts only when every task it depends on is closed or cancelled. |

### `task.close` (BR-8)

Scope `forum` and `thread_type`. Values: `self`, `evidence`, `manager`. Default `self`. In `v000-base`: `self`.
Enforcement `prevented`. Hooks: `task.close`. File: `decorum/versions/v000-base/rules/task.close.ts`.

| Value | Sentence |
|---|---|
| `self` | Closing: an owner closes its own task with a summary. |
| `evidence` | Closing: a task closes only with evidence: the commands run to check the work and what they printed. |
| `manager` | Closing: only the manager closes a task; an owner's close is sent to the manager for approval. |

### `task.files` (BR-9)

Scope `forum`. Values: `none`, `owned`. Default `none`. In `v000-base`: `none`.
Enforcement `prevented`. Hooks: `tool.call`. File: `decorum/versions/v000-base/rules/task.files.ts`.

| Value | Sentence |
|---|---|
| `none` | Files: a member may write and edit any file. |
| `owned` | Files: a member writes and edits only the files its current task lists, when the task lists files. |

### `thread.create` (BR-10)

Scope `forum` and `thread_type`. Values: `manager`, `request`, `open`. Default `manager`. In `v000-base`: `manager`.
Enforcement `prevented`. Hooks: `thread.create`. File: `decorum/versions/v000-base/rules/thread.create.ts`.

| Value | Sentence |
|---|---|
| `manager` | Threads: only the manager opens threads; a member's request to open one is refused. |
| `request` | Threads: a member may ask to open a thread; the manager approves or rejects it. |
| `open` | Threads: anyone may open a thread. |

### `thread.read` (BR-15)

Scope `forum` and `thread_type`. Values: `all`, `participants`. Default `all`. In `v000-base`: `all`.
Enforcement `prevented`. Hooks: `thread.read`. File: `decorum/versions/v000-base/rules/thread.read.ts`.

| Value | Sentence |
|---|---|
| `all` | Reading: anyone may read these threads. |
| `participants` | Reading: a thread is read by its participants and the manager. |

### `thread.post` (BR-16)

Scope `forum` and `thread_type`. Values: `all`, `participants`. Default `all`. In `v000-base`: `all`.
Enforcement `prevented`. Hooks: `thread.post`. File: `decorum/versions/v000-base/rules/thread.post.ts`.

| Value | Sentence |
|---|---|
| `all` | Posting: anyone may post in these threads. |
| `participants` | Posting: a thread takes posts from its participants only. |

### `member.idle` (BR-11)

Scope `forum`. Values: `quiet`, `tell_manager`. Default `quiet`. In `v000-base`: `quiet`.
Enforcement `detected`. Hooks: `member.idle`. File: `decorum/versions/v000-base/rules/member.idle.ts`.

| Value | Sentence |
|---|---|
| `quiet` | Idle members: the kernel reminds a member whose turn ends with its task open; nobody else is told. |
| `tell_manager` | Idle members: from a member's second idle turn in a row, the manager is told it is not progressing. |

### `trial.end` (BR-12)

Scope `forum`. Values: `manager`, `all_tasks_closed`. Default `manager`. In `v000-base`: `manager`.
Enforcement `prevented`. Hooks: `trial.end`. File: `decorum/versions/v000-base/rules/trial.end.ts`.

| Value | Sentence |
|---|---|
| `manager` | Ending: the manager decides when the trial ends. |
| `all_tasks_closed` | Ending: the trial ends only when every task is closed or cancelled. |

### `role.tools` (BR-13)

Scope `forum`. Values: `enforce`, `ignore`. Default `enforce`. In `v000-base`: `enforce`.
Enforcement `prevented`. Hooks: `tool.call`. File: `decorum/versions/v000-base/rules/role.tools.ts`.

| Value | Sentence |
|---|---|
| `enforce` | Roles: a member whose role card says tools: no_edit does not write or edit files. |
| `ignore` | Roles: role cards are advice only; any member may write and edit files. |

## Rules: thread-type keys

### `thread.join` (BR-14)

Scope `thread_type`. Values: `assigned`, `request`, `open`. Default `assigned`. In `v000-base`: `general`: `open`; `work`: `assigned`.
Enforcement `prevented`. Hooks: `thread.join`. File: `decorum/versions/v000-base/rules/thread.join.ts`.

| Value | Sentence |
|---|---|
| `assigned` | Joining: an agent joins a thread of this type only by being assigned one of its tasks. |
| `request` | Joining: an agent may ask to join a thread of this type with join_thread; the manager approves or rejects it. |
| `open` | Joining: anyone may join a thread of this type. |

### `thread.notify` (BR-17)

Scope `thread_type`. Values: `all`, `mentions`, `digest`. Default `all`. In `v000-base`: `general`: `mentions`; `work`: `all`.
Enforcement `prevented`. Hooks: `message.route`. File: `decorum/versions/v000-base/rules/thread.notify.ts`.

| Value | Sentence |
|---|---|
| `all` | Notices: a post in a thread of this type reaches every participant, as the kernel routes it by default. |
| `mentions` | Notices: a post in a thread of this type reaches only the agents it mentions; @all mentions every participant. |
| `digest` | Notices: a post in a thread of this type wakes the agents it mentions; the other participants read it at their next turn. |

### `thread.tools` (BR-18)

Scope `thread_type`. Values: `inherit`, `no_edit`. Default `inherit`. In `v000-base`: `general` and `work`: `inherit`.
Enforcement `prevented`. Hooks: `tool.call`. File: `decorum/versions/v000-base/rules/thread.tools.ts`.

| Value | Sentence |
|---|---|
| `inherit` | Tools: a member working on a task of this thread type uses every tool its role allows. |
| `no_edit` | Tools: a member working on a task of this thread type does not write or edit files. |

### `thread.max_members` (BR-19)

Scope `thread_type`. Values: an integer ≥ 1, or `null` (no cap). Default `null`. In `v000-base`: `general` and `work`: `null`.
Enforcement `prevented`. Hooks: `thread.join`. File: `decorum/versions/v000-base/rules/thread.max_members.ts`.

| Value | Sentence |
|---|---|
| `null` | Thread size: a thread of this type takes any number of participants. |

For another number the sentence has the same form with that number.

## Kernel options

### `workspace` (kernel option)

Scope `forum`. Values: `shared`, `isolated`. Default `shared`. In `v000-base`: `shared`.
Behaviour in the kernel (`decorum/kernel/src/options.ts`); no rule file.

| Value | Sentence |
|---|---|
| `shared` | Workspace: every agent works in the one shared checkout of the task. |
| `isolated` | Workspace: each member works in its own git worktree and branch; the manager merges them. |

### `team.spawn` (kernel option)

Scope `forum`. Values: `on_assign`, `upfront`. Default `on_assign`. In `v000-base`: `on_assign`.
Behaviour in the kernel (`decorum/kernel/src/options.ts`); no rule file.

| Value | Sentence |
|---|---|
| `on_assign` | Starting members: a member starts when its first task starts. |
| `upfront` | Starting members: every member of the plan starts when the plan is accepted. |

### `member.idle_turns` (kernel option)

Scope `forum`. Values: an integer ≥ 1. Default `3`. In `v000-base`: `3`.
Behaviour in the kernel (`decorum/kernel/src/options.ts`); no rule file.

| Value | Sentence |
|---|---|
| `3` | Idle turns: when a member ends 3 turns in a row with its task in progress, the kernel marks the task stalled, tells the manager and frees the member. |

For another number the sentence has the same form with that number.

### `request.timeout_sec` (kernel option)

Scope `forum`. Values: an integer ≥ 30. Default `600`. In `v000-base`: `600`.
Behaviour in the kernel (`decorum/kernel/src/options.ts`); no rule file.

| Value | Sentence |
|---|---|
| `600` | Requests: a request the manager has not answered within 600 seconds expires. |

For another number the sentence has the same form with that number.

### `auto_open` (kernel option)

Scope `thread_type`. Values: `true`, `false`. Default `false`. In `v000-base`: `general`: `true`; `work`: `false`.
Behaviour in the kernel (`decorum/kernel/src/options.ts`); no rule file.

| Value | Sentence |
|---|---|
| `true` | Opening: the kernel opens one thread of this type at the start, owned by the manager. |
| `false` | Opening: threads of this type are opened with open_thread or in the plan. |

### `auto_join` (kernel option)

Scope `thread_type`. Values: `true`, `false`. Default `false`. In `v000-base`: `general`: `true`; `work`: `false`.
Behaviour in the kernel (`decorum/kernel/src/options.ts`); no rule file.

| Value | Sentence |
|---|---|
| `true` | Members: every member joins the open threads of this type when it starts. |
| `false` | Members: no one is added to threads of this type automatically. |
