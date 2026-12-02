# Reading a lead trace

Each attempt folder `evidence/candidates/<id>/tasks/<task>/attempt-N/` holds:

| File | What it is |
|---|---|
| `attempt.json` | The result (`pass`), validity, end reason, cost, duration, stage |
| `trial.md` | The trial rendered for reading (below) |
| `changes.md` | The team's final change to the repository, as diffs |
| `summary.json` | The kernel's summary: validity, end reason, cost, tokens, agents, and `lead` (below) |
| `sessions/lead/lead.jsonl` | The lead's full session: one JSON object per line |
| `sessions/sub-N/sub-N.jsonl` | Each subagent's full session |

Untraced attempts (an infrastructure failure before the kernel wrote anything) have only `attempt.json` and a
three-line `trial.md`.

## trial.md

- **Heading and status line**: task, candidate, attempt; stage, `PASS` / `FAIL` / `INFRA`, validity, end reason,
  cost, duration.
- **Signals**: one line of counts: spawns (fresh and forks), follow-ups, refused team calls (a cap, an unknown role
  or name), subagents done, failed and stopped, the caps, bash commands and test runs of the lead and of the
  subagents, model calls, kernel errors.
- **Delegation**: one row per subagent: role, `fork_of`, tasks (the spawn plus each follow-up), final status, cost,
  its bash commands, test runs, files it edited, and the start of its first task.
- **Lead timeline**: the lead's session in order. Each entry starts with its line in `sessions/lead/lead.jsonl`
  (`L42`) and the time since the start. `THINKS` and `SAYS` are the lead's reasoning and messages (clipped);
  `**SPAWN** sub-N (role, fork of X) · task: "..."` and `**FOLLOW-UP** sub-N · message: "..."` are followed by
  `-> done|failed|stopped|refused (<cap>)|error: "<first lines of the report>"`; `` `$ <command>` · exit N `` is a
  bash call, with `[test]` when the command runs tests; `tools: read 3, edit 1 · edited: a.py` sums a run of other
  tool calls. `**FINAL** SAYS` is the lead's last text: its claim of what was done. On a long trial the middle of the
  timeline is replaced by `[N entries omitted, ...]` lines; spawns and follow-ups are never omitted.
- **Subagents**: per subagent, its task and each follow-up (with the line in its own session), the report it gave
  back, its bash commands with exit codes and test markers, and the files it edited. A fork's session starts with
  the copied context of its source; those lines are skipped and named (`fork of sub-1: L1-L7 are its copied
  context`).
- **End**: end reason, subagents that did not finish, kernel errors, and the attempt's result as JSON.
- **Final change**: the files changed with their line counts; the full diff is in `changes.md`. It comes from the
  recorded final diff when there is one, otherwise it is rebuilt from the agents' edit and write calls and the
  `git diff` outputs they printed (shell edits may be missing).
- **Files**: the raw files and their line counts.

## The session files

Each line is one entry: a `session` header (the working folder, and for a fork `parentSession`), model and thinking
changes, and `message` entries. A message has a `role`:

- `user`: the prompt. For the lead, the task text; for a subagent, the lead's task, then each follow-up.
- `assistant`: `content` holds `thinking`, `text` and `toolCall` parts (`name`, `arguments`).
- `toolResult`: the result of one call (`toolCallId`, `content`, `isError`). A failing bash command ends with
  `Command exited with code N`.

`render_session.py <file> --from L --to L` prints lines as readable blocks; `--grep TEXT` finds lines. To see what a
subagent really did, read its session around the lines `trial.md` names; to see what the lead knew when it decided
to finish, read the reports just before its `**FINAL**` line.

## summary.json `lead`

```json
"lead": {"max_subagents": 6, "max_live": 4, "spawns": 3, "messages": 1,
         "subagents": [{"name": "sub-1", "role": null, "fork_of": null, "tasks": 1, "status": "done",
                        "cost_usd": 0.0035}, ...]}
```

`spawns` counts accepted spawns (refused calls are not there), `messages` accepted follow-ups; `role` null means no
role (shown as `general`); `fork_of` is null, `"lead"` or a subagent's name; `status` is `done`, `failed` or
`stopped`.

## Behaviour counts

The failure digest in `TASK.md`, the activity tables and the check plan use the same counts (`behaviour.py`):

| Count | Read from |
|---|---|
| spawns, fresh spawns, forks, spawns per role | `summary.json` `lead.subagents` |
| follow-ups | `summary.json` `lead.messages` |
| bash commands, test runs (lead, subagents) | the `bash` tool calls in the session files; a test run is a command that runs a test tool (pytest, go test, npm test, jest, cargo test, ...) |
| failed or stopped subagents | `summary.json` `lead.subagents[].status` |

A fork's session file repeats its source's lines, so commands in a fork's copied context count once more for the
fork. `python3 -c 'import sys, pathlib, behaviour; print(behaviour.profile(pathlib.Path(sys.argv[1])))' <attempt>`
prints one attempt's counts.

## Reading for causes

Counts show what happened, not why a task failed. For a failed attempt, follow each requirement of `task.md`: did the
lead's task texts carry it to the subagents, did the final change meet it, and did anyone check it (a test run, a
review) before the lead finished? Compare with passed attempts of the same and other tasks before you blame a
behaviour: one that is as common in passes explains nothing.
