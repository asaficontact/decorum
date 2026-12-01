# Reference: the state view

Not generated: written by hand from `decorum/kernel/src/api.ts` (`StateView`, API version 1), because the generated
references are deferred. If this page and `api.ts` ever differ, `api.ts` is right.

Every handler receives the same `state`, a deeply frozen snapshot of the trial. Lists of history keep at most the
last 200 entries, oldest first. Helpers are pure.

## Fields

| Field | Type | Content |
|---|---|---|
| `state.clock` | `{ now, started_at, elapsed_sec }` | The only clock a rule may read (ISO times; seconds since the start) |
| `state.manager` | string | The manager's name, `"manager"` |
| `state.limits` | `{ usd_per_trial, wall_clock_sec, spent_usd, remaining_usd, remaining_sec }` | The rulebook's limits (null = no cap) and what is left (null when uncapped) |
| `state.plan` | `{ revision, submitted, tasks }` | `revision` is 0 before the plan, 1 once accepted, rising with each accepted change; `tasks` maps a task id to a task (below) |
| `state.members` | map of name to member | Every member (the manager is not a member) |
| `state.threads` | map of id to thread | Every thread |
| `state.usage` | `{ trial, by_member, by_task }` | Each `{ usd, llm_calls, elapsed_sec }`; `by_member` includes the manager |
| `state.requests` | list of `{ id, hook, requester, approver, rule, opened_at }` | Pending requests (deferrals awaiting the manager) |
| `state.decisions` | list of `{ seq, at, rule, hook, effect, actor, task, thread }` | The last 200 non-allow decisions of every rule; the field `effect` is `refuse`, `defer`, `notify` or `route`, the same word the trace uses |
| `state.rulebook` | `{ name, description, limits, forum, thread_types, norms }` | The resolved rulebook, every value, so a rule can read another rule's value: `state.rulebook.forum["task.close"]`, `state.rulebook.thread_types.work["thread.join"]` |

A **task** (`state.plan.tasks[id]`, `state.task(id)`): `id`, `title`, `goal`, `labels`, `owner` (or null),
`collaborators`, `depends_on`, `files` (globs), `thread` (id or null), `state` (`pending`, `in_progress`,
`close_pending`, `closed`, `cancelled`, `stalled`), `created_by`, `started_at`, `closed_at`, `closed_by`,
`summary`, `evidence` (each null until set), `reopened` (times reopened).

A **member** (`state.members[name]`, `state.member(name)`): `name`, `role_card` (`{ name, tools, thread_types }` or
null; `tools` is `inherit` or `no_edit`), `persona`, `state` (`unspawned`, `working`, `waiting`, `idle`, `stopped`),
`current_task` (its `in_progress` or `close_pending` task, or null), `tasks_done`, `tasks_touched`,
`files_touched` (paths of its successful `write` and `edit` calls), `spawned_at`, `last_active_at`, `idle_turns`.

A **thread** (`state.threads[id]`, `state.thread(id)`): `id`, `type`, `title`, `goal`, `owner`, `participants`,
`tasks`, `status` (`open` or `closed`), `posts` (count), `posts_by` (count per author), `last_post_at`, `opened_at`.

## Functions

| Function | Returns |
|---|---|
| `state.posts(threadId)` | Post metadata of a thread, at most the last 200: `{ id, author, at, kind, mentions, chars }`. No text. Empty for an unknown thread |
| `state.toolCalls(member)` | That agent's last 200 tool calls: `{ seq, at, tool, paths, mutating, is_error, exit_code, task, command }`. `task` is the task in progress at the call; `command` is the first 200 characters of a `bash` command (empty for other tools); `exit_code` is set for `bash` when known, else null. Empty for an unknown agent |
| `state.effects(ruleKey)` | The last 200 effects that rule produced: `{ seq, at, hook, effect, recipients, task, thread }`. How a stateless rule knows what it already did |
| `state.task(id)` | The task, or null |
| `state.thread(id)` | The thread, or null |
| `state.member(name)` | The member, or null (also null for the manager) |
| `state.tasksOf(name)` | The tasks this agent owns, in creation order |
| `state.dependentsOf(taskId)` | The tasks that depend on this task |
| `state.openDependencies(taskId)` | The dependencies of this task that are neither closed nor cancelled |
| `state.ownersOfFile(path)` | The owners of tasks whose `files` globs match this repository-relative path |
| `state.minutesSince(time)` | Minutes (fractional) from `time` to `state.clock.now` |

## What the state view does not hold

The text of posts (only the `thread.post` event carries the text of the post being made), the content of files,
tool outputs other than the head in the `tool.result` event, the task's tests or grade, and anything about other
trials.
