# Reading a team trace

Each attempt folder `evidence/candidates/<id>/tasks/<task>/attempt-N/` holds one team run:

| File | What it is |
|---|---|
| `attempt.json` | The result (`pass`), `validity`, `end_reason`, cost, duration, and the `stage` the loop ran it in |
| `trial.md` | The run rendered for reading (below). Start here |
| `summary.json` | What the run was and how it went, in counts. No task data and no answer |
| `transcript.jsonl` | One line per action, in the order the engine applied them |
| `rule_log.jsonl` | One line per block by a rule, with the counts its check saw. Empty when no rule blocked |
| `sessions/agent-<i>/agent-<i>.jsonl` | Agent i's prompt, every reply in full and every tool result |

An attempt whose run left no usable output (an infrastructure failure) has only `attempt.json` and a three-line
`trial.md` that says why. Beside the attempts, `tasks/<task>/task.md` holds the task's id, its task type and what
the agents are asked, without any agent's data.

In `attempt.json`, `pass` is true, false, or null for a run that is not scored. `validity` is `valid`,
`rule_invalid` (a rule check raised an error or returned a non-boolean during the run: scored as a fail, whatever
the team did) or `infra_invalid` (not scored; set it aside). `stage` is `noise` (the repeated
runs of the base version that measured run-to-run noise), `canary`, `full`, `confirm`, `sentinel` (the parent run
again during a child's round; `for_candidate` names the child) or `fresh` (a kept version run once more).

## `trial.md`

- **Heading and status line**: `# <task> · <candidate> · attempt <n>`, then the stage, `PASS`, `FAIL`,
  `RULE_ERROR` or `INFRA`, the validity, the end reason, cost, duration and the version's name. `reduced: ...` at
  the end of the line means the Rounds section was shortened to fit (see below).
- **Signals**: one line each for the result; the team (number of agents, task type, and whether each agent submits
  the same answer or its own part); how the run ended, in words; the rounds used and allowed; how many agents
  finalized and how many were halted; the share of agents with the right answer; the partial score; the failure
  labels with their meaning; the messages delivered; the blocks by rule, in total and per rule; the blocks by the
  wiring, in total and per `sender->recipient`; the replies and how many held no readable tool call (a lost turn
  each); the rule checks that failed; the tokens.
- **Rules in force**: the rule mode and a table of the rules the run ran under: name, the action each guards,
  `max blocks`, statement. The messages are in `evidence/candidates/<id>/version/rulebook.py`.
- **Wiring**: which pairs could message each other, and which agents had a prompt change. The text of a prompt
  change is in `version/wiring.json` and at the end of the agent's system prompt (line 2 of its session file).
- **Agents**: one row per agent: messages it sent that were delivered, messages it read, times it was blocked (by
  rules and by the wiring), the round its answer was accepted in, and that answer. `-` means it never finalized.
- **Rounds**: under `### Round <r>`, one line per action in the order the engine applied them. `` `L<n>` `` is the
  action's line in `transcript.jsonl`. The lines read:

```text
- `L12` agent 3 posts to 0: "<the message>"
- `L13` agent 3 waits
- `L20` agent 0 reads 3 messages from 1, 3 (x2)
- `L21` agent 0 finalizes with <the answer> · **ACCEPTED**
- `L22` agent 2 finalizes with <the answer> · **BLOCKED** by rule <name>, shown: "BLOCKED by rule <name>: ..."
- `L23` agent 4 posts to 1: "..." · **BLOCKED** by the wiring (4->1), shown: "BLOCKED: you cannot message agent 1. ..."
- `L24` agent 1 finalizes with null · no effect: "<what the agent was told>"
- agent 1 replies with no readable tool call and loses the turn (finish reason length) · sessions/agent-1/agent-1.jsonl:L9: "<start of the reply>"
- agent 4 is **HALTED**: its model call failed (kind context, status -) · sessions/agent-4/agent-4.jsonl:L31: "<the error>"
- a check of rule <name> failed on a finalize of agent 0 and did not block it · rule_log.jsonl:L2: "<the error>"
```

  A finalize without `**ACCEPTED**` recorded no answer. `no effect` marks an action that was not blocked and still
  did nothing: a finalize that carried no answer, a post to a number that is no agent, a call to an unknown tool.
  The last three forms are notes taken from the session files and the rule log; they stand after the actions of
  their round. `(x2)` after a sender means two messages from it. Long texts are clipped with
  `... [N chars cut] ...`. On a long run the middle of the section is replaced by lines of the form
  `[N entries omitted, rounds a-b, transcript.jsonl Lx-Ly: ... posts, ... reads, ...; ... blocked]`; accepted
  finalizes and halted agents are never omitted, and the full run is always in `transcript.jsonl`.
- **Files**: the raw files with their line counts.

Within a round, each agent's actions stand together and in the order it wrote them; the order of the agents is the
order the engine processed them and means nothing, because no agent sees another's actions of the same round.

## `summary.json`

Top level: `validity` (`valid` or `infra_invalid`) and `infra_reason`; `end_reason`; `cost_usd`; `duration_sec`;
`rule_mode` (`enforce`, or `describe_only` when the statements were shown and nothing was blocked); `version` (name
and hash); `silo` (`max_rounds`, the round limit; `context_limit`, the context limit in tokens or null; the model
settings); `task` (`id`, `task_type`, `seed`, `n_agents`, `segmented`, `attempt`); `rules` (name, `applies_to`,
`max_blocks` and statement of each rule in force); `wiring` (`edges`, `complete`, and the agents with a prompt
change); `rule_errors` (the rule checks that raised an error or returned a non-boolean: the `"kind": "error"` lines
of `rule_log.jsonl`; one or more makes the attempt `rule_invalid`); and `team`.

`end_reason` is one of: `all_finalized` (every agent submitted an answer, right or wrong), `round_limit` (the limit
was reached before every agent had submitted), `agents_halted` (the run ended early because the agents that had not
submitted were halted), `stopped` (it ended before every agent had submitted for another reason),
`model_server_lost` (not valid, not scored).

Every key of `team`:

| Key | Meaning |
|---|---|
| `success` | True when every agent finalized the correct answer: the run passed. |
| `agents_correct` | The share of agents whose finalized answer is correct, from 0 to 1. An agent that never finalized is not correct. 1 is a pass. It says how many were right, not which. |
| `partial_score` | The benchmark's partial score, from 0 to 1: a softer measure whose definition depends on the kind of task (agents close to the right value, right elements of an agent's part, or how much of an answer is in the right order). |
| `agents_finalized` | Agents whose answer was accepted. |
| `rounds` | Rounds the run took. |
| `timed_out` | True when the round limit was reached with an agent that had not finalized. |
| `halted_agents` | Agents that were halted: the context limit, or a model call that failed or was refused. |
| `failure_labels` | The labels below. Empty for a passed run, and for a failed run that fits none. |
| `tokens_in`, `tokens_out` | Prompt tokens and reply tokens, summed over every model call of the team. |
| `llm_calls` | Model calls made. |
| `replies` | Replies the engine kept (a reply discarded at the context limit is not one). |
| `unparsed_replies` | Replies in which the engine found no tool call: lost turns. |
| `actions` | `post`, `read`, `wait`, `finalize`, `other`: the actions the engine read, blocked ones and ones without effect included. `other` is a call to an unknown tool. |
| `messages` | `sent`: messages delivered. `by_pair`: the same per directed pair, keyed `"<sender>-><recipient>"`. |
| `blocks` | `total`: all blocked actions. `by_rule`: blocks per rule name. `by_pair`: messages the wiring blocked, per `"<sender>-><recipient>"`. |

These are the counts `behaviour.py`, the failure digest in `TASK.md` and the check plan use (guide 05).

## `transcript.jsonl`

One JSON object per line, for every tool call the engine read, in the order applied.

| Field | Meaning |
|---|---|
| `seq` | The action's number in the run, from 0. Line n of the file has `seq` n-1. |
| `round` | The round, from 1. |
| `agent` | The acting agent's number. |
| `action` | `post`, `read`, `wait`, `finalize`, or `other` for an unknown tool. |
| `tool` | The tool name the agent wrote: `send_message`, `receive_messages`, `wait`, `submit_result`, or the unknown name. |
| `to` | For a post, the recipient's number (null if none could be read). Null otherwise. |
| `text` | For a post, the message. Null otherwise. |
| `answer` | For a finalize, the answer given. Null otherwise. |
| `ok` | The action took effect: the message was delivered, the read returned its list, the answer was accepted. False for a blocked action and for one without effect. |
| `blocked` | Null, or what blocked it: `{"hook": "rule", "name": "<rule>"}` or `{"hook": "wiring", "name": "<sender>-<recipient>"}`. |
| `senders` | For a read that took effect, the sender of each message it returned, one entry per message. Empty otherwise. |
| `result` | What the agent was shown as the result of the call. For a blocked action it holds the `BLOCKED ...` text. |

Every count of a rule's view is made from these lines alone (guide 03), so you can work out from a transcript what
a check would have seen at any action.

## `rule_log.jsonl`

One line per block by a rule: `kind` `block`, `round`, `agent`, `rule`, `action`, `event` (`round`, `is_reply`,
`is_first_contact`) and `view`, all eleven counts as the check saw them (`blocks_by_this_rule` is the number before
this block). A rule check that raised an error or returned a non-boolean leaves a line with `kind` `error`, the
rule and the error; that action went through. Checks that allowed an action leave no line, and the wiring's blocks
are not here: they are in the transcript and in `team.blocks.by_pair`.

## The session files and `render_session.py`

One JSON object per line:

| Line | `type` | What it holds |
|---|---|---|
| 1 | `session` | The agent's name and the model. |
| 2 | `message`, round 0 | The system prompt: the benchmark's text, then what the version added (guide 01). |
| 3 | `message`, round 0 | The first user message: the task text with this agent's own data. |
| then, per turn | `message` | The reply (`role` `assistant`): its text as the engine received it, `usage` (`input`, `output`, `reasoning` tokens) and `finish_reason`. |
| | `tool_call` | One per call the engine read in the reply: `tool` and `parameters`. |
| | `blocked` | After a blocked call: `by` (`rule:<name>` or `wiring:<sender>-<recipient>`) and `reason`. |
| | `tool_result` | The result the agent was shown for that call. |
| | `error` | A model call that failed: `kind` (`context`, `rejected` or `server`), `status`, `error`. The agent is halted from here on. |
| | `rule_error` | A failed rule check, when the engine logged one with the agent: `rule`, `error`. |

A reply that no `tool_call` line follows is a lost turn: the engine found no tool call in it. `usage.input` is the
size of the agent's whole conversation at that turn; it grows every round, and set against `silo.context_limit` it
shows how close the agent was to being halted. When the model server returns the model's reasoning apart from its
reply, the reasoning is not kept, only its token count.

```sh
python3 render_session.py <session file>                      # every line, one block each
python3 render_session.py <session file> --from 4 --to 13     # lines 4 to 13
python3 render_session.py <session file> --grep submit_result # lines holding the text, and one line each side
python3 render_session.py <session file> --from 2 --to 3 --max-chars 20000   # the two prompts in full
```

Each block is headed `### L<line> · round <r> · <kind>` and clipped at 1,500 characters unless `--max-chars` says
otherwise. Use it to read what an agent wrote and why at the round `trial.md` points to: the agents explain
themselves in their replies.

## The failure labels, exactly

A failed run gets zero or more labels (`failure_labels` in `repo/silo-bench/src/transcript.py`). They are working
definitions and a first hint, not a diagnosis.

| Label | Exactly when |
|---|---|
| `premature_submission` | For at least one accepted finalize, at the moment of that finalize the agent had `unread > 0` or `peers_heard_from == 0`, counted as a rule's view counts them (guide 03). |
| `consensus_failure` | Not on segmented tasks. The accepted answers of the agents that finalized hold two or more different values. |
| `computation_error` | Every agent finalized, the run failed, and (unless the task is segmented) all answers are the same value. |

Read them with their limits in mind:

- `premature_submission` does not fire for an agent whose read, in the same reply as its finalize, returned the
  waiting messages, although that answer was written before the agent saw them; and it does fire for an agent that
  knew everything but had one late message waiting. In earlier baseline runs (1 December 2026,
  `repo/silo-bench/prompts/agents_profile.md`) 40% of all finalizes happened with messages unread, and a rule against
  that would have blocked in 23 of 30 failed runs and in 11 of 12 solved ones.
- `computation_error` says that the team agreed (or, on a segmented task, that all finished) and the result was
  wrong. It does not say that every agent had what it needed: a part can have been wrong or missing on the way.
- A run that ended at the round limit with the finalized agents in agreement has no label at all. Reaching the
  round limit is not a label: see `timed_out` and `end_reason`.

## The tables around the traces

- `evidence/candidates/<id>/tasks/index.md`: a first line with the number of tasks per class and the candidate's
  score, then one row per task: `class` for this version (`always`: every scored attempt passed; `never`: no pass
  by this version or by any version it descends from; `flaky`: passes and fails; `unknown`: too few attempts),
  `parent_class`, `attempts` (scored/all), `passed`, `results`, `cost_usd`, `end_reasons` and `role` (`treatment`,
  `preservation`, `fix`, `lost`). A result is two letters, the stage (`n` noise, `c` canary, `f` full, `k`
  confirm, `s` sentinel, `r` fresh) and the outcome (`P` pass, `F` fail, `E` rule error, `I` infrastructure).
- `evidence/history.md`: one row per attempt of every candidate: candidate, version, parent, task, attempt, stage,
  result, cost, seconds, end reason.
- The failure digest in `TASK.md` (counts only): A, per task, the means per attempt of rounds, messages, blocks,
  lost turns and agents finalized, the attempts that timed out and the failure labels; B, each count in failed
  against passed attempts, as a mean and as the number of attempts showing it; C, the end reasons.

## Finding where a failed run went wrong

Counts show what happened, not why. For each failed valid attempt, follow the run:

1. **How did it end?** (Signals.) There are three shapes. Not every agent finalized: the question is who did not,
   and what that agent was doing. Everyone finalized and the answers differ: the question is which agent stands
   apart and what it knew when it finalized. Everyone finalized and the run still failed: the question is whether a
   part was missing, late or wrong on its way, or whether the calculation was wrong.
2. **Who stands out?** (Agents table.) The agent with another answer, no answer, many blocks, or nothing read.
3. **Who knew what, when?** For that agent, list every message addressed to it with the round it was sent, and
   every read with its round and senders. An agent knows a message only from the reply *after* the read that
   returned it (guide 01). Then look at the round of its finalize:
   - a read by the same agent on the line just before its finalize, in the same round: the answer was written before
     that read's messages were seen;
   - a message sent to it in or after the round of its last read: it never saw it;
   - a part that no one sent it, or that was sent to an agent after that agent had finalized: lost;
   - a message blocked by the wiring or a rule that the sender never sent again.
4. **For an agent that never finalized**, read its last rounds: does it wait, and for what; does it ask an agent
   that had already finalized and can no longer answer; was its finalize blocked until the rounds ran out; did it
   lose turns to unreadable replies; was it halted; did its finalize carry no answer (`no effect`)?
5. **Name the first point**: the earliest event after which the run could no longer pass. Usually it is the first
   accepted wrong answer (a finalize is final), a halt, or, in a run that timed out, the first round in which an
   agent held all it needed and still did not finalize.
6. **Read the agent's own words** at that point with `render_session.py`: what it believed, and why it acted.
7. **Coordination or calculation?** If the agent had read everything it needed before the reply in which it
   answered and still answered wrong, the calculation failed, and no rule or wiring repairs that. If a part was
   missing, late or unread, the team's coordination failed, and that is yours to change.

One agent's part in a run, from the transcript (its own actions and every message addressed to it; here agent 2):

```sh
python3 -c 'import sys, json
who = int(sys.argv[2])
for line in open(sys.argv[1]):
    e = json.loads(line)
    if who in (e["agent"], e["to"]):
        print(e["round"], e["agent"], e["action"], e["to"], e["ok"], (e["blocked"] or {}).get("name"), e["senders"])
' evidence/candidates/<id>/tasks/<task>/attempt-1/transcript.jsonl 2
```

## Comparing with a passed run

Before you blame a behaviour, find a passed run of the same task (a `flaky` task has both) or of the same task type
(the part of the task id before `_s`), and read it the same way. Compare the round by which every agent had read
every part it needed, how many reads each agent made before it finalized, whether answers were written in the reply
of a read, the messages sent, the blocks, and the rounds used against the limit. What the passing team did
differently at the point where the failing team went wrong is your candidate cause.

Then count it. A habit that is about as common in passed runs explains nothing. This example counts, for every
attempt of a candidate, the accepted answers and how many of them were written in the same reply as a read; adapt
the condition to your habit and state both counts in the proposal:

```sh
python3 -c 'import sys, json, glob
for f in sorted(glob.glob(f"evidence/candidates/{sys.argv[1]}/tasks/*/attempt-*/transcript.jsonl")):
    ev = [json.loads(line) for line in open(f)]
    reads = {(e["round"], e["agent"]) for e in ev if e["action"] == "read" and e["ok"]}
    done = [e for e in ev if e["action"] == "finalize" and e["ok"]]
    blind = sum((e["round"], e["agent"]) in reads for e in done)
    result = json.load(open(f.replace("transcript.jsonl", "attempt.json")))["pass"]
    print(f, {True: "pass", False: "fail", None: "unscored"}[result], "finalized", len(done), "with a read", blind)
' <parent-id>
```

## What you cannot see

- **The expected answers.** They are not in the workspace. A trace tells you whether the run passed, what share of
  the agents were right and what each agent submitted; it never says which answer was right. Do not try to work
  the answers out: a rule or a wiring cannot use them.
- **The engine's own files of a run**, which hold the answers, and the grading itself.
- **The model's reasoning**, when the server returns it apart from the reply.
- **Other tasks.** The evidence is a sample. The version that survives is scored on held-out instances, some of
  task types that are not in the evidence, and you see none of them.
- **The next run.** The same version can pass and fail the same instance; what one trace shows is one draw.
