# How a team run goes

A fixed engine runs every team run. Its round loop is not in your workspace; this page describes it. The parts you
can read are in `repo/silo-bench/`: `src/utils/prompts.py` (what every agent is told), `src/rules.py` (how a rule is
checked), `src/wiring.py` (how a wiring is read) and `src/transcript.py` (what a run records).

## The team and what each agent is told

Five agents, numbered 0 to 4, all the same model. Each has its own conversation and sees nothing of the others
except the messages addressed to it.

An agent's **system prompt** is the benchmark's own text, the same for every task (`generate_system_prompt` and
`MSG_TOOLS_DOC` in `prompts.py`; the other tool lists in that file belong to protocols this arm does not use). It
gives the agent its number and the team size, tells it to work with the others, to keep communication low, to reach
the same answer, and that **every** agent must submit; then it lists the four tools and their call syntax. After
that text the version adds up to three parts, in this order:

1. `**Who you can message:**` and the agent's neighbours, only when the wiring leaves some pair unconnected;
2. `**Additional instructions:**` and the agent's prompt change, only when `wiring.json` has one for this agent;
3. `**Rules in force:**` and the numbered statements of all rules, the same for every agent, only when
   `rulebook.py` has rules.

Under the base version (no rules, every pair connected, no prompt changes) nothing is added.

The agent's first **user message** is the task text with its own slice of the data: agent `i` holds slice `i`. This is
the first time the agent learns what the task is. Your version is fixed before the task is known, and **the same
version runs on every task type**, including types that are not in the evidence. The task text usually ends with the
benchmark's own suggestion of a communication pattern (its "Communication Protocol" part in `task.md`), which the
agents may follow or ignore.

The agents are not told the round limit, and the engine never tells an agent which round it is (a message it reads
carries only the round it was sent in). An agent that can still act takes exactly one turn per round, so its k-th
reply is its turn in round k.

## Rounds and turns

A run is a sequence of rounds, numbered from 1. In a round every agent that can still act takes one **turn**, and a
turn is **one model call**:

1. the model reads the agent's whole conversation so far and writes one reply;
2. the engine reads the tool calls in the reply and carries them out in the order written, up to and including the
   first `wait` or `submit_result`; calls written after that one are dropped;
3. the results of the calls are added to the conversation as one message, which the agent reads at its next turn,
   in the next round.

Two things follow, and both matter for every change you make:

- **An agent cannot react within a turn.** The whole reply is written before any of its calls runs. A reply that
  calls `receive_messages` and then `submit_result` submits an answer chosen before the agent saw what the read
  returned.
- **The agents of one round do not see each other.** What an agent posts or finalizes in round t exists for the
  others from round t+1. The order in which the agents of a round appear in a transcript is the order the engine
  happened to process them and means nothing.

## The four actions

The agents know the actions by their tool names. A rulebook and the traces use four generic names.

| Tool (what agents call) | Name in rules and traces | Parameters | What it returns when it takes effect |
|---|---|---|---|
| `send_message` | `post` | `target_id`, `content` | `{"success": true, "message": "Message sent to agent 3"}` |
| `receive_messages` | `read` | none | `{"messages": [{"from": 2, "content": "...", "timestamp": 1}, ...]}` |
| `wait` | `wait` | none | `{"status": "waiting"}` |
| `submit_result` | `finalize` | `answer` | `{"status": "submitted"}` |

- **post**: one message to one agent; there is no broadcast, so telling four agents is four calls. The message can
  be read from the next round on. A message to a number that is no agent, or to the sender itself, returns
  `"success": false` and is not sent. A message to an agent that has already finalized is accepted and never read;
  the sender is not told.
- **read**: returns every message that was sent to this agent in an earlier round and that no earlier read of it
  returned, oldest round first, and marks them as read; each message is returned once. `timestamp` is the round the
  message was sent in. With nothing waiting it returns an empty list. Messages sent in the current round are not
  there yet.
- **wait**: does nothing and ends the turn.
- **finalize**: records the agent's answer and ends the turn. The agent is then done for the rest of the run: it
  takes no more turns, cannot change its answer, and reads and answers nothing sent to it later. A call that carries
  no answer returns `"status": "rejected"`: nothing is recorded, the turn still ends, and the agent may try again in
  the next round.

A call is written as `<tool_call><tool>name</tool><parameters>...</parameters></tool_call>` (the exact form is in
`prompts.py`). **A reply in which the engine finds no tool call costs the agent its turn**: nothing happens in that
round, and the agent is told to use the format. A call to a tool name that does not exist returns an error and is
recorded as the action `other`.

When the wiring or a rule **blocks** an action, the action is not carried out and the agent is shown, in place of
the result, `{"success": false, "blocked": true, "message": "BLOCKED ..."}` with the reason. A blocked `wait` or
`submit_result` still ends the turn. Like every result, the agent reads the block at its next turn.

## When a message arrives: two rounds per hop

Because results are read one turn later, information moves slowly:

| Round | What happens |
|---|---|
| t | A posts a message to B |
| t+1 | B's read returns it (if B reads in this round) |
| t+2 | B writes its first reply that can use it: answer, pass it on, or finalize |

So one hop costs two rounds at best, and more whenever the recipient does not read at once. With every pair
connected, the fastest fully informed run takes three rounds: everyone posts its part to everyone in round 1, reads
in round 2, and finalizes in round 3. If the parts must first go to one agent and its result must come back, the
fastest run takes five rounds. Every further relay adds two. Real agents are slower than this: in earlier baseline
runs (measured on 1 December 2026, see `repo/silo-bench/prompts/agents_profile.md`; the evidence of this run
outranks it) half of all finalizes came between rounds 7 and 14.

## How a run ends and how it is graded

A run ends when every agent has finalized or can no longer act, or at the end of the round in which the round limit
is reached, whichever comes first. The limit of a run is in its `summary.json` (`silo.max_rounds`).

**A run passes only if every agent finalized the correct answer.**

- For most task types every agent must finalize the same answer. For **segmented** task types each agent owes its
  own part of the result, so correct answers differ between agents. `task.md` says which kind a task is ("Each
  agent submits the same answer" or "its own part of the result"), and so does `task.segmented` in `summary.json`.
- An agent that never finalized counts as wrong. One wrong or missing answer fails the run; there is no vote and no
  partial credit in pass or fail.
- Answers are compared as values, not as text: a string that reads as a number is compared as that number, and a
  string that reads as a JSON list or object as that list or object.
- The team is never told whether an answer was right.

## What stops an agent

- **The round limit.** An agent that has not finalized when the run ends counts as wrong.
- **The context limit.** An agent's conversation only grows: every reply, every tool result, every message it read
  and every block text stays in it. When the prompt of a model call reaches the run's context limit
  (`silo.context_limit` in `summary.json`, when the run sets one), or the model server refuses the prompt as too
  long, the reply is discarded and the agent is **halted**: it takes no more turns and never finalizes, so the run
  fails. Longer messages, more messages and more rounds all bring this closer.
- **A lost model server.** The run is then not valid (`infra_invalid`), is not scored, and says nothing about the
  team.

## Where your version acts

Every action passes two checks before it is carried out, in this order:

1. **The wiring**, for a post only: a message between two agents that are not connected is blocked. This never
   expires: the same pair is blocked every time.
2. **The rules** that guard this action, in the order of the file: the first rule whose check returns `False`
   blocks the action, unless that rule has already blocked this agent `max_blocks` times, in which case it is
   skipped.

A check sees counts only (guide 03). Counts about the acting agent include what it did earlier in the same reply;
counts about the other agents cover earlier rounds only.

Besides blocking, a version acts through text: the rules' statements and the wiring's two prompt parts are in the
agent's system prompt from the first turn on. A statement that the agents follow changes the run without a single
block.

## Run-to-run noise

The same team can pass an instance on one run and fail it on the next, with nothing changed. The evidence therefore
gives every task a class per version: `always`, `never`, `flaky` or `unknown` (`tasks/index.md`). One failed run is
not a pattern; prefer causes that show in several runs, and compare with passed runs before blaming a behaviour.

From the same earlier baseline runs (1 December 2026, the unconstrained team; its tool-call reader has since been
repaired, so the team now does somewhat better): the team solved 38% of runs; in another 38% the round limit was
reached before every agent had finalized, and about one agent in five never finalized; the answer most agents
proposed was correct in 68% of runs; a single agent given all five slices solved these task types nearly every
time. In those runs the calculation was not the hard part: getting every slice to every agent, and every agent to
an answer in time, was. Check each of these against the evidence of your parent before you rely on it.

## What this means for a change

- You have two levers and no others: text in the system prompt (statements, prompt changes, the neighbour list) and
  blocks (rules, missing edges).
- Every block of a `finalize` costs that agent a round, and every relay costs two. Count rounds against the limit
  before you add either.
- A finalize is final. An agent that finalizes a wrong answer has failed the run, and nothing after it can help.
- An agent that never finalizes fails the run just as surely. A change that makes agents more careful must still
  let all five finish in time.
- A wrong calculation by an agent that had everything it needed cannot be fixed by a rule or a wiring. A part that
  arrived too late, or never, can.
