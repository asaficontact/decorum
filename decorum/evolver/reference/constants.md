# Reference: kernel constants

Not generated: written by hand from `decorum/kernel/src/constants.ts`, because the generated references are
deferred. If this page and the file ever differ, the file is right. No rule and no rulebook can change a constant;
two former constants are rulebook kernel options instead, because they are policy: `member.idle_turns` (default 3)
and `request.timeout_sec` (default 600) ([`rulebook.md`](rulebook.md)).

## Constants that shape what agents and rules can do

| Constant | Value | Meaning |
|---|---|---|
| `MANAGER_WAKES_MAX` | 60 | How many times the manager may be sent back after ending its turn (a refused `trial.end` counts one); at the limit the trial ends with `manager_wake_limit` |
| `WAIT_MIN_SEC`, `WAIT_MAX_SEC`, `WAIT_DEFAULT_SEC` | 10, 1800, 600 | The bounds and the default of the `wait` tool's timeout, in seconds |
| `TICK_SEC` | 30 | `clock.tick` is raised every this many seconds of trial time |
| `NOTIFY_MIN_GAP_SEC` | 60 | Per rule and recipient, at most one notice per this many seconds of trial time |
| `NOTIFY_MAX_PER_TRIAL` | 20 | Per rule and recipient, at most this many notices per trial; a notice over either cap is logged with `dropped: true` and counted |
| `RULE_TEXT_MAX_CHARS` | 500 | Refusal reasons and notice texts are cut to this many characters |
| `DESCRIBE_MAX_CHARS` | 200 | Each `describe` sentence is at most this many characters (checked at load) |
| `TYPE_DESCRIPTION_MAX_CHARS` | 300 | A thread type's `description` is at most this many characters |
| `THREAD_TYPES_MAX` | 8 | A rulebook declares at most this many thread types |
| `MEMBER_NAME_RE` | `^[a-z][a-z0-9-]{0,23}$` | A member's name: lowercase letters, digits and `-`, starting with a letter, at most 24 characters |
| `RESERVED_MEMBER_NAMES` | `manager`, `all`, `kernel` | Names a member may not take |
| `MANAGER` | `manager` | The manager's name and role in forum mode |
| member default names | `m1`, `m2`, ... | Names given to team entries that name none |
| `AGENT_TOOLS_DEFAULT` | `read`, `bash`, `edit`, `write`, `grep`, `find`, `ls` | The coding tools every agent has |
| `MODEL_RETRIES_MAX` | 4 | Retries of a failed model call; when they are exhausted the trial is `infra_invalid` (`model_api`) |
| `MODEL_CALL_IDLE_TIMEOUT_SEC` | 600 | A model call from which nothing has streamed for this many seconds is aborted and counted as exhausted; the trial stops (kernel note `stopping: model_call_timeout`, `end_reason` `error`) and is `infra_invalid` (`model_api`) |
| `MODEL_CALL_MAX_SEC` | 900 | The same for a model call that has run this many seconds in all, streaming or not (a runaway generation). Neither of these two is listed in `summary.json` `kernel.constants` (that would change the contract fixtures) |
| `LAST_TEXT_MAX_CHARS` | 2000 | How much of an agent's last text is kept (the `last_text` of `member.idle` and `task_stalled`) |

## Constants of the rule machinery

| Constant | Value | Meaning |
|---|---|---|
| `HANDLER_TIMEOUT_MS` | 1000 | A handler running longer is stopped and logged as a rule error with code `timeout` |
| `RULE_LOAD_TIMEOUT_MS` | 2000 | Loading one rule file (its top-level code and the factory call) is stopped after this; a load error stops the trial before it starts |
| `STATE_HISTORY_MAX` | 200 | History lists of the state view (`state.decisions`, `state.posts`, `state.toolCalls`, `state.effects`) keep at most this many entries, the latest |

## Constants of the trace

| Constant | Value | Meaning |
|---|---|---|
| `FORUM_LOG_FILE` | `forum.jsonl` | The event log of a trial |
| `SUMMARY_FILE` | `summary.json` | The trial's summary |
| `SESSIONS_DIR` | `sessions` | One folder per agent, each holding that agent's one session file |
| `VERSION` | `0.1.0` | The kernel's version string, recorded in `summary.json` |

The agents' system prompts end with a marker line, `<!-- decorum-agent: <name> role: <role> -->`, by which the
scripted agents of tests identify themselves; it carries no policy.
