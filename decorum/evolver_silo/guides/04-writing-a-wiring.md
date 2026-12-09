# Writing a wiring

`wiring.json` says which pairs of agents may message each other and gives some agents extra instruction text. Unlike
a rule it names particular agents, and it fixes the network before the task is seen. The format, its validator and
the text it adds to prompts are in `repo/silo-bench/src/wiring.py`.

```json
{
  "edges": [[0, 1], [1, 2], [2, 3], [3, 4]],
  "prompt_changes": {
    "0": "You are the collector. Ask your neighbor for the running result, combine it with yours, and pass the final answer back down the line.",
    "4": "Send your partial result to your neighbor in round 1 without waiting to be asked."
  },
  "note": "optional: what was changed and why"
}
```

## The three keys

| Key | What it is |
|---|---|
| `edges` | Required. A list of pairs of agent numbers from 0 to 4. A pair lets those two agents message each other, in both directions. |
| `prompt_changes` | Optional. An object keyed by agent number written as a string (`"0"` to `"4"`), each value the extra instruction text for that agent. Agents not listed get none. At most 1,200 characters per agent. |
| `note` | Optional text for your change note. The agents never see it. |

No other key is allowed. The base wiring holds all ten pairs and no prompt change: under it a message is never
blocked and nothing is added to any prompt.

## What the validator requires

- The file is one JSON object, and its keys are among the three above.
- `edges` is present and is a list. Every edge is a list of exactly two whole numbers, both from 0 to 4 and
  different from each other. No pair is listed twice; `[1, 0]` is the same pair as `[0, 1]`.
- **The network is connected**: every agent can be reached from agent 0 over the edges. A run passes only if every
  agent gets what it needs, so an agent that is cut off is rejected. With five agents this takes at least four
  pairs; ten is all of them.
- Every key of `prompt_changes` is an agent number from 0 to 4 in plain form (`"3"`, not `"03"`), and every value is
  a non-empty text of at most 1,200 characters.
- `note`, when present, is a text.

`check_version.py` gives the validator's reason for a rejected file, for example `the network is not connected:
agent 4 cannot reach agent 0`, `the pair [0, 1] is listed twice`, `unknown key(s) ['prompts']`, or `the prompt
change for agent 2 is 1290 characters; the limit is 1200`. For an accepted file it prints, per agent, whom that agent
can message; read those five lines every time, they are the network you built.

## What the agents see because of it

Two parts can be added to an agent's system prompt, after the benchmark's own text and before the rules' statements.
The benchmark's prompt, the agent's data and the list of tools are never replaced.

When at least one pair is not connected, **every** agent gets its neighbour list:

```text
**Who you can message:**
You can message agent 0. Messages to any other agent are blocked.
```

An agent with a prompt change gets it under a fixed heading, with the white space around your text removed:

```text
**Additional instructions:**
Agent 0 is the team's collector. In your first reply send agent 0 what it needs from your data, ...
```

To print both parts for each agent of your child (`-B` keeps Python from writing cache files into `repo/`):

```sh
python3 -B -c 'import sys, pathlib
sys.path.insert(0, "repo/silo-bench")
from src.wiring import load_wiring
w = load_wiring(pathlib.Path(sys.argv[1], "wiring.json").read_text(encoding="utf-8"))
for agent in range(5):
    print(f"--- agent {agent}"); print(w.prompt_additions(agent, 5))' repo/decorum/versions/<child>
```

When an agent posts to an agent it is not connected to, the message is not delivered and is not kept, and the sender
is shown, at its next turn:

```text
BLOCKED: you cannot message agent 4. You can message agent 0.
```

**This block never expires.** There is no `max_blocks` for the wiring: the same pair is blocked every time, for the
whole run. The block does not end the turn; the other calls of the reply still run. A reply that held only blocked
posts has achieved nothing in that round.

## What the agents already have

Read these before you write a prompt change, because your text sits beside them:

- The benchmark's system prompt (`repo/silo-bench/src/utils/prompts.py`) tells every agent to work out a
  communication strategy, to keep communication low, to reach the same answer, and that every agent, not only a
  leader, must submit.
- The task text, the agent's first user message, describes the task and usually ends with the benchmark's own
  suggestion of a communication pattern (the "Communication Protocol" part of `task.md`). Your wiring may contradict
  it: the agent then holds two instructions, and the pairs you removed are blocked whatever the task text says. The
  suggestion differs between task types, and you cannot see those of the types outside the evidence.
- Agent `i` holds slice `i` of the data. On some task types the slices are consecutive parts of one sequence, so
  neighbours in number are neighbours in the data.

The agents do not know the task before the run, and **the same wiring runs on every task type**. A prompt change
may say who does what, when, and whom to send what. It must not say what the task computes.

## Rounds: what an edge is worth

A message posted in round t is returned by a read in round t+1 and can be used in the reply of round t+2 (guide 01).
Every relay therefore adds two rounds:

| Plan | Fastest possible run |
|---|---|
| every agent sends its part to every other agent, all read, all finalize | 3 rounds |
| four agents send to a collector, it returns each agent's answer, they finalize | 5 rounds |
| a part travels over k relays before it is used | 2 more rounds per relay |

Real agents are slower than the fastest possible run. Compare your plan's rounds with what the parent's runs use and
with the round limit (`rounds: N of M allowed` in each `trial.md`).

A prompt change may give a timetable by reply ("in your first reply ...", "in your second reply ..."): an agent
that can still act writes exactly one reply per round, so its k-th reply is round k. A reply the engine could not
read still uses up its round.

## What a good wiring is

1. **Connected and economical**: every agent can get what it needs, and no agent has to relay more than it can keep
   track of.
2. **Usable by the agents**: a prompt change tells an agent exactly what its part is and whom to send what.
3. **Free of obvious failure modes**: it does not depend on one agent doing everything right, and it does not make a
   run that was going well slower.
4. **General**: it would make sense on a task type you have not seen.
5. **Readable**: a person can tell the plan from the edges and the prompt changes.

Prefer few prompt changes, and remove one that does not earn its place. Change one thing: add or remove an edge or
two that serve one plan, or add, edit or remove the prompt changes that one plan needs.

## Known risks

- **A relay that fails breaks the run.** When an edge is missing, some agent must pass things on. If that agent
  loses a turn to an unreadable reply, runs out of context, passes on something wrong, or simply does not do it,
  every agent behind it fails, and the run with them.
- **A relay that finalizes stops relaying.** A finalized agent takes no more turns and reads nothing more. A
  collector that submits before it has sent the others what they need leaves them without it for good. Tell a relay
  to send first and submit afterwards.
- **Fewer edges mean more rounds** (the table above), and more rounds mean more runs that end at the round limit
  with an agent that has not finalized.
- **The collector's context fills first.** Everything a relay reads stays in its conversation; an agent whose
  context is full is halted for the rest of the run (guide 01).
- **A plan that fits one kind of task can break another.** On a segmented task every agent owes its own part, so a
  collector has to work out and send five different answers. On a task whose text suggests another pattern, your
  network blocks what the text asks for.
- **Agents try unconnected pairs.** In earlier baseline runs (1 December 2026,
  `repo/silo-bench/prompts/agents_profile.md`; possibly out of date) under fixed networks whose agents were *not*
  told their neighbours, about 7 messages per run were blocked, the next message after a block went to another
  unconnected agent about half the time, only 19% of the runs were solved and 43% of the agents never finalized.
  The neighbour list is now in every agent's prompt; check the wiring blocks in the evidence to see whether the
  agents heed it.
- **A prompt change that only fits the evidence tasks is worthless.** No data, no answer, no method that belongs to
  one task type.

## Worked examples

Both pass the validator. They show the format and the reasoning, not a recommendation.

### 1. Prompt changes only: every pair stays connected

```json
{
  "edges": [[0, 1], [0, 2], [0, 3], [0, 4], [1, 2], [1, 3], [1, 4], [2, 3], [2, 4], [3, 4]],
  "prompt_changes": {
    "0": "Work to this timetable. Reply 1: send each other agent what the team needs from your data, complete and exact, then wait. Reply 2: call receive_messages and nothing else. Reply 3: if you now hold what you need from all four others, call submit_result on its own; if a part is missing, ask its owner for it and wait.",
    "1": "Work to this timetable. Reply 1: send each other agent what the team needs from your data, complete and exact, then wait. Reply 2: call receive_messages and nothing else. Reply 3: if you now hold what you need from all four others, call submit_result on its own; if a part is missing, ask its owner for it and wait.",
    "2": "Work to this timetable. Reply 1: send each other agent what the team needs from your data, complete and exact, then wait. Reply 2: call receive_messages and nothing else. Reply 3: if you now hold what you need from all four others, call submit_result on its own; if a part is missing, ask its owner for it and wait.",
    "3": "Work to this timetable. Reply 1: send each other agent what the team needs from your data, complete and exact, then wait. Reply 2: call receive_messages and nothing else. Reply 3: if you now hold what you need from all four others, call submit_result on its own; if a part is missing, ask its owner for it and wait.",
    "4": "Work to this timetable. Reply 1: send each other agent what the team needs from your data, complete and exact, then wait. Reply 2: call receive_messages and nothing else. Reply 3: if you now hold what you need from all four others, call submit_result on its own; if a part is missing, ask its owner for it and wait."
  },
  "note": "Every pair stays connected; all five agents get the same three-reply timetable."
}
```

Nothing is blocked and no "Who you can message" part is added, because all ten pairs are connected. The whole
change is text: the same timetable for all five agents, built on the fastest plan of the table above, with the
read and the answer in separate replies so that the answer is written after the messages were seen. It names no
relay, so no single agent can break it, and it says nothing about what the task computes. Its weak points: it adds
twenty messages to round 1 and four incoming messages to every context, an agent may judge "what the team needs"
wrongly, and the text takes the same space in every agent's prompt whether or not it is followed. Each prompt change
is one line of the file, so this change costs few changed lines and about 1,600 bytes.

### 2. A star: one collector

```json
{
  "edges": [[0, 1], [0, 2], [0, 3], [0, 4]],
  "prompt_changes": {
    "0": "You are the team's collector. The four other agents send you their parts in their first reply. Call receive_messages in every reply until you hold all four parts; if one is still missing after two tries, ask its owner for it. Then work out the result and, in one reply, send each agent the exact answer that agent has to submit. Call submit_result with your own answer in the reply after that.",
    "1": "Agent 0 is the team's collector. In your first reply send agent 0 what it needs from your data, complete and exact, then wait. From then on call receive_messages in every reply. When agent 0 has sent you the answer you have to submit, call submit_result with it in your next reply.",
    "2": "Agent 0 is the team's collector. In your first reply send agent 0 what it needs from your data, complete and exact, then wait. From then on call receive_messages in every reply. When agent 0 has sent you the answer you have to submit, call submit_result with it in your next reply.",
    "3": "Agent 0 is the team's collector. In your first reply send agent 0 what it needs from your data, complete and exact, then wait. From then on call receive_messages in every reply. When agent 0 has sent you the answer you have to submit, call submit_result with it in your next reply.",
    "4": "Agent 0 is the team's collector. In your first reply send agent 0 what it needs from your data, complete and exact, then wait. From then on call receive_messages in every reply. When agent 0 has sent you the answer you have to submit, call submit_result with it in your next reply."
  },
  "note": "A star: agent 0 collects the four other parts, works out the result and tells each agent what to submit."
}
```

Six pairs are removed, so every agent gets a neighbour list, and a message between two of agents 1 to 4 is blocked
for the whole run. The prompt changes give each agent its part: four senders, one collector that sends before it
submits. The fastest run is five rounds: parts out in round 1, read by the collector in round 2, answers out in
round 3, read in round 4, submitted in round 5. The plan stands or falls with agent 0: one lost turn there delays
everyone, a wrong result is submitted by all five, and a halted or early-finalized collector fails the run. All four
parts land in one context. On a segmented task the collector must produce five different answers. Before choosing
such a plan, check in the parent's traces that single agents do work out the right result once they hold every
part, and that the runs have rounds to spare.

A milder form of the same idea keeps all ten pairs and gives the roles by prompt change alone: nothing is blocked,
and an agent can still reach another directly when the collector fails.

## How a wiring shows up in a trace

- `trial.md`, "Wiring": either `Every pair of the 5 agents may message each other (10 pairs).` or the connected
  pairs (`4 of the 10 pairs of agents may message each other, in both directions: 0-1, 0-2, 0-3, 0-4. ...`), then
  the agents that have a prompt change. The text of a prompt change is not repeated there: read it in
  `evidence/candidates/<id>/version/wiring.json`, or at the end of the agent's system prompt, line 2 of its session
  file (`python3 render_session.py <session file> --from 2 --to 2 --max-chars 20000`).
- "Signals": `blocks by the wiring: N (sender->recipient: 3->4 2, ...)` and `messages delivered: N`. The "Agents"
  table counts each agent's wiring blocks.
- "Rounds": a blocked message is marked and shows what the sender was told:

```text
- `L17` agent 3 posts to 4: "..." · **BLOCKED** by the wiring (3->4), shown: "BLOCKED: you cannot message agent 4. You can message agent 0."
```

- `summary.json`: `wiring` holds the `edges`, `complete` (true when all pairs are connected) and the agents with a
  prompt change; `team.blocks.by_pair` counts the blocked messages per `"<sender>-><recipient>"`, and
  `team.messages.by_pair` the delivered ones.
- `transcript.jsonl`: the blocked post has `"ok": false` and `"blocked": {"hook": "wiring", "name": "3-4"}`.
- `rule_log.jsonl` has nothing about the wiring: it records rules only.

When you read an earlier candidate's wiring in the evidence, follow the plan through a run: did each agent do its
part in the round the plan needs it, what did the relay hold when it sent, who was blocked and what did that agent
do in its next turn, and did the last agent finalize before the round limit?

## Before you finish

- `python3 repo/decorum/evolver_silo/silo/check_version.py repo/decorum/versions/<child>` accepts the file, and the
  five "You can message ..." lines are the network you meant.
- Every agent can get what it needs, and you know how many rounds the plan takes at best.
- Each prompt change says what that agent does, when, and whom it sends what, in the tool names the agents know
  (`send_message`, `receive_messages`, `wait`, `submit_result`), and nothing about what the task computes.
- No prompt change and no `note` names a task, a task type, data or an answer, or repeats a sentence of a task text
  (the stock sentences about what each agent submits are in every task text).
- `manifest.json` has a `prompt` entry for `wiring.json` (guide 05).
