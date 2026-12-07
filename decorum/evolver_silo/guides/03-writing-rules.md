# Writing rules

`rulebook.py` holds up to eight rules. A rule guards one action and decides, from counts about the acting agent and
the team, whether that action may go ahead. Rules apply to every agent alike. The format, its limits, the validator
and the rule check are in `repo/silo-bench/src/rules.py`; how each count is made is in
`repo/silo-bench/src/transcript.py` (`History.situation`).

```python
from decorum_rules import rule


@rule(
    applies_to="finalize",
    max_blocks=3,
    statement="Do not finalize before you have heard from at least two other agents.",
    message="You have heard from {peers_heard_from} agent(s). Read your messages or ask the others before finalizing.",
)
def hear_before_finalize(event, view):
    return view.peers_heard_from >= 2
```

The file is: an optional note in triple quotes at the top, the one import line, then the rule functions. Nothing
else may stand at the top level. A file with no rule function is a valid, empty rulebook.

## The parts of a rule

| Part | What it is |
|---|---|
| name | The function's name. Unique in the file, not starting with an underscore. Traces and check plans use it. |
| `applies_to` | The one action the rule guards: `"post"`, `"read"`, `"wait"` or `"finalize"`. Exactly one. |
| `max_blocks` | How many times the rule may block the same agent in one run: a whole number from 1 to 5. |
| `statement` | One plain sentence saying what the rule requires. Every agent reads it in its system prompt from the first turn. At most 200 characters. |
| `message` | What a blocked agent is shown. At most 300 characters. It may quote view fields in braces. |
| check | The function body. It returns `True` to allow the action and `False` to block it. At most 15 lines. |

The four decorator parts must be given by keyword and written out as constants: no variable, no `+`, no f-string.
Two string constants written one after the other (as in the examples below) count as one constant, which lets you
break a long message over two lines. The function must be defined exactly as `def name(event, view):`.

The agents know the actions as `send_message`, `receive_messages`, `wait` and `submit_result`; `post`, `read` and
`finalize` are the rulebook's names for the first, second and fourth. Write statements and messages in the agents'
words.

## When a check runs and what a block does

For every action an agent takes, the engine first applies the wiring (a message to an unconnected agent is blocked
there and never reaches the rules), then runs the rules whose `applies_to` is this action, in the order of the file.
A rule that has already blocked this agent `max_blocks` times is skipped. The first check that returns `False`
blocks the action; the rules after it are not run for this action.

A blocked action is not carried out. In its place the agent gets
`{"success": false, "blocked": true, "message": "BLOCKED by rule <name>: <your message>"}`, which it reads at its
next turn, together with the results of the other calls of the same reply. What the block costs depends on the
action:

| Blocked action | Effect |
|---|---|
| `finalize` | No answer is recorded and the turn ends. The agent loses the round and must finalize again later. The blocked answer still counts as that agent's proposal (`finalize_attempts`, `matching_attempts`). |
| `wait` | The turn ends, exactly as the wait would have ended it. The block costs no round; it only delivers your message. |
| `post` | The message is not delivered and is not kept: the agent has to send it again. The later calls of the same reply still run. |
| `read` | The agent gets no messages. The later calls of the same reply still run. |

A rule cannot make an agent do anything. It can refuse an action and say why; what the agent does next is up to the
model.

## What a check may read

`event` is the action about to happen. `view` holds counts about the acting agent and the team. Neither holds the
agent's number, any message text, the task or an answer.

| Field | Exact meaning |
|---|---|
| `event.round` | The current round, counting from 1. |
| `event.is_reply` | For a post: the recipient sent this agent a message in an earlier round (whether or not this agent has read it). `False` for every other action. |
| `event.is_first_contact` | For a post: this agent has not yet sent that recipient a delivered message. `False` for every other action. |
| `event.action` | The action's name. It always equals the rule's `applies_to`. It may only be compared, as in `event.action == "post"`. |
| `view.n_agents` | The team size. |
| `view.posts_sent` | Messages this agent has sent that were delivered. Blocked or refused posts are not counted. |
| `view.posts_read` | Messages this agent has received through its reads (messages, not read calls). |
| `view.unread` | Messages sent to this agent in earlier rounds that none of its reads has returned yet. |
| `view.peers_heard_from` | Different agents from whom this agent has received at least one message through a read. |
| `view.peers_posted_to` | Different agents to whom this agent has sent a delivered message. |
| `view.rounds_since_read` | The current round minus the round of this agent's last read. 0 when it read earlier in this same reply; equal to `event.round` when it has never read. A read that returned no message counts as a read. |
| `view.finalized` | Other agents whose answer was accepted in an earlier round. |
| `view.finalize_attempts` | Agents that have tried to finalize at least once, whether accepted or blocked by a rule: the others in earlier rounds, this agent at any time, this action included when it is a finalize. |
| `view.matching_attempts` | For a finalize: 1 for this agent, plus the other agents whose latest attempt in an earlier round gave the same answer as this one. 0 for every other action. |
| `view.blocks_by_this_rule` | Times this rule has already blocked this agent in this run. |

Timing, which decides what a rule can and cannot know:

- **Counts about the acting agent are current.** They include what the agent did earlier in the same reply. After
  `receive_messages` in a reply, a later call of that reply sees `unread == 0` and `rounds_since_read == 0`.
- **Counts about the other agents cover earlier rounds only.** What another agent posts or finalizes in the current
  round is not visible to a check, as it is not visible to the agent. The view does not depend on the order in which
  the agents of a round are processed.
- **A read counts when it is carried out, not when the agent has seen its result.** An agent sees a result only at
  its next turn (guide 01). So `rounds_since_read == 0` on a finalize means: this answer was written before the
  agent saw what its read returned. `peers_heard_from` and `unread` cannot tell that case from a careful agent;
  `rounds_since_read` can.
- **Answers are compared as values** (`_key` in `repo/silo-bench/src/vote.py`): a string that reads as a number
  equals that number. A check never sees an answer, only how many proposals match. On a segmented task every agent
  owes a different part, so proposals do not match by design and `matching_attempts` stays at 1.
- A finalize that the tool itself refused because it carried no answer is not an attempt.

## What a check may contain

Statements: `return` with a value; `if`, `elif`, `else`; assignment to a plain local name (`x = ...`, `x += ...`);
`pass`; a docstring as the first statement.

Expressions: the fields above; your own variables; whole numbers up to 1,000,000, decimals, `True`, `False`, `None`;
`+ - * / // %`; unary `-` and `not`; `and`, `or`; comparisons (`== != < <= > >=`, chained ones such as
`1 <= x < 3`, `in` and `not in` against a tuple of constants, `is`); `a if c else b`; and calls of `min`, `max`,
`abs`, `len`, `bool` and `int` with plain arguments.

**Every path through a check must return a real `True` or `False`.** This is the most common mistake:

| Written | What happens |
|---|---|
| `return view.unread == 0` | accepted |
| `return not view.unread` | accepted (`not` gives a boolean) |
| `return view.unread` | rejected: returns a number |
| `return view.posts_read and view.unread == 0` | rejected: returns `0` when `posts_read` is 0 |
| an `if` with a `return` inside and nothing after it | rejected: the other path returns `None` |
| `return view.posts_read / view.posts_sent > 1` | rejected: divides by zero for an agent that has sent nothing |

## What is rejected

The validator reads the file without running it, then runs every check on 50 made-up situations: an agent that has
done nothing in round 1, a busy agent in round 30, and random ones in teams of 2, 3, 5 and 8 agents. It stops at the
first problem and names it: with the line for a problem of form, with the situation for a check that failed when
run. Rejected:

- any import except exactly `from decorum_rules import rule`, given once and without `as`; a rule function in a file
  that lacks that line;
- anything at the top level except the optional leading note, the import and decorated rule functions: no constant,
  no helper function, no class;
- more than 8 rules; two rules with one name; a name that starts with an underscore; a function with any decorator
  other than one `@rule(...)`, or with other parameters than `(event, view)`;
- a decorator with a positional argument, a missing, repeated or unknown part, or a part that is not a constant;
  `applies_to` that is not one of the four names (the tool names are rejected); `max_blocks` outside 1 to 5; an
  empty statement or message, or one over its limit;
- in a message, braces around anything that is not a view field: `{round}`, `{}` and `{unread:d}` are rejected.
  Write `{{` and `}}` for literal braces. The statement is shown as written and takes no placeholders;
- in a check: loops and comprehensions, `try`, `with`, `lambda`, `global`, `nonlocal`, an import, a nested function
  or class, `raise`, `assert`, `del`; a bare expression as a statement; an annotated assignment (`x: int = 0`);
  assignment to anything but a plain name, or to `event`, `view`, `rule`, one of the six callable names or a name
  that starts with an underscore; any other call, and keyword or starred arguments; subscripts, lists, sets,
  dictionaries, f-strings, a tuple outside a comparison or a tuple that holds a field; `**`, bit operators and `:=`;
  a field that is not listed above, or any attribute that starts with an underscore; `event` or `view` used bare; a
  name that is neither a field nor your own variable; a whole number above 1,000,000; text anywhere but in a
  comparison; `return` without a value; a check longer than 15 lines, counted from its first statement to its last
  line, blank and comment lines between them included;
- when run: a check that raises an error (a division by zero, a variable used before it was set, `len` of a
  number) or returns something other than `True` or `False` in any of the 50 situations; a message that cannot be
  filled in; checks that take more than 20 seconds together.

Because the made-up teams have 2 to 8 agents, write `view.n_agents` and never assume 5. During a real run a check
that raises or returns a non-boolean lets the action through and is recorded as a failed rule check. One such check
makes the whole run count as a fail (`rule_invalid`), and the loop rejects the version for it (`smoke_failed` at the
free checks, `canary_rule_error` at the canary).

To see what the agents will read and to try a check on a situation of your own (`-B` keeps Python from writing
cache files into `repo/`; the last argument of `check_rules` is how often each rule has already blocked the agent):

```sh
python3 -B -c 'import sys, pathlib
sys.path.insert(0, "repo/silo-bench")
from src.rules import load_rulebook, rules_section, check_rules, Event
rules = load_rulebook(pathlib.Path(sys.argv[1], "rulebook.py").read_text(encoding="utf-8"))
print(rules_section(rules))
view = dict(n_agents=5, posts_sent=4, posts_read=0, unread=3, peers_heard_from=0, peers_posted_to=4,
            rounds_since_read=4, finalized=0, finalize_attempts=0, matching_attempts=0)
block, errors = check_rules(rules, Event(action="wait", round=4), view, {})
print(block.text if block else "allowed", errors)' repo/decorum/versions/<child>
```

## `max_blocks`

After a rule has blocked an agent `max_blocks` times, it no longer applies to that agent: every later action of that
kind by that agent goes through, whatever the check would say. This is what keeps a rule from freezing the team.

- The count is per rule and per agent, over the whole run. It is not per situation: blocks spent early are gone when
  the rule matters later. Write the check so that it is `False` only at the moment you care about.
- The largest value is 5. For a rule on `finalize`, `max_blocks` is the number of rounds the rule can cost each
  agent.
- Give the smallest value that makes the point. An agent that ignores the message twice will rarely heed it a third
  time.

## Statement and message

The **statement** is in every agent's system prompt from the first turn, under `**Rules in force:**`, numbered in
file order after the line "Every agent in this team works under these rules. An action that breaks one is not
carried out, and you are told why." It is an instruction in its own right. Agents that follow it are never blocked,
and that is the best outcome for the team; remember it when you choose a behaviour signature (guide 05).

The **message** is shown only to a blocked agent, after `BLOCKED by rule <name>: `. It should say what was not done
and exactly what to do next, in the tool names the agent knows. A view field in braces is replaced by its value at
the moment of the block: `{unread} message(s) are waiting` becomes `3 message(s) are waiting`. Only view fields can
be quoted, not `event.round`.

## What a good rule is

1. **Enforceable**: a check over the listed fields and nothing else.
2. **Usable by the agents**: the message tells a blocked agent exactly what to do next.
3. **Free of obvious failure modes**: it cannot stall the team, and it does not block runs that were going well.
4. **General**: it would make sense on a task type you have not seen. It may not single out an agent, and it cannot
   see message text, task data or answers.
5. **Readable**: a person can tell what it does from its one-sentence statement.

Before you write a rule, count on the parent's traces how often its check would have been `False`, in failed runs
and in passed runs (guide 02 shows how to read the actions of a run). A rule that would block as many passed runs as
failed ones costs rounds and fixes nothing. Prefer a short rulebook; remove a rule that does not earn its place.

## Known risks

The figures below are from earlier baseline runs of these agents (1 December 2026,
`repo/silo-bench/prompts/agents_profile.md`). They may be out of date; the evidence of your run outranks them.

- **A rule that blocks `finalize` can run the team out of rounds.** Each block costs the agent a round. In those
  runs a rule that blocked finalizing until three agents had proposed the same answer blocked about 3 finalizes per
  run; more runs reached the round limit (64% against 43%) and fewer were solved (24% against 50%). Three versions
  of that rule, with other numbers and wording, all did worse than no rule. Blocked agents did not converge faster.
  Check how many rounds the parent's passed runs use against the round limit before you block a finalize.
- **A blocked agent often repeats the blocked action.** The message must say what to do instead, and `max_blocks`
  must be small enough that repeating is affordable.
- **The obvious condition may not discriminate.** In those runs 40% of all finalizes happened while messages were
  waiting unread, in solved runs as in failed ones: a rule against it would have blocked in 23 of 30 failed runs and
  in 11 of 12 solved ones.
- **Agreement rules misfire on segmented tasks.** `matching_attempts` cannot rise above 1 when every agent owes a
  different answer, so a rule that waits for matching proposals blocks every agent until `max_blocks` is used up.
  The same rulebook runs on every task type.
- **A rule that waits for the others can wait for nobody.** If nobody may finalize before somebody else has
  (`view.finalized >= 1`), only `max_blocks` breaks the tie, after every agent has lost that many rounds.
- **A rule can ask for what the wiring forbids.** `peers_heard_from >= 3` cannot be met by an agent with one
  neighbour.
- **A blocked post is a lost message**, and a blocked read withholds what the agent needs. Rules on `post` and
  `read` remove information from a team whose problem is usually too little of it.
- **More exchange fills the context.** A rule that makes agents read and send more brings the context limit closer;
  an agent whose context is full stops for the rest of the run.

## Worked examples

Each of these passes the validator when it stands below the import line. They show the format and the reasoning,
not a recommendation: whether one helps your parent is for its traces to say.

### 1. A rule on `wait`: a nudge that costs no round

```python
@rule(
    applies_to="wait",
    max_blocks=2,
    statement="Do not wait while messages are waiting for you: call receive_messages first.",
    message="{unread} message(s) are waiting for you. Start your next reply with receive_messages.",
)
def read_before_waiting(event, view):
    return view.unread == 0
```

It acts when an agent ends its turn with `wait` although messages were sent to it in earlier rounds and it has not
read them. A wait that follows a `receive_messages` in the same reply is allowed, since `unread` is then 0. The
blocked wait ends the turn as the wait would have, so the rule costs no round: its whole effect is the statement and
at most two messages per agent. It does nothing about an agent that neither waits nor reads.

### 2. A rule on `finalize`: the answer must come after the read

```python
@rule(
    applies_to="finalize",
    max_blocks=2,
    statement="Call submit_result only in a reply after one in which you called receive_messages, never in the same reply.",
    message="Not submitted: you have not yet seen the result of a receive_messages call. If you called it in "
            "your last reply, its result is above. Use it, then call submit_result on its own in your next reply.",
)
def see_messages_before_finalizing(event, view):
    never_read = view.rounds_since_read == event.round
    read_in_this_reply = view.rounds_since_read == 0
    if never_read or read_in_this_reply:
        return False
    return True
```

It blocks an answer written before the agent saw any message: either it never read, or it read in this very reply.
The two local variables use the exact meaning of `rounds_since_read`. The message can say "is above" because the
agent reads the block together with the result of the read, which stands before it. Cost: one round per block, so
each agent can lose up to two rounds. After a block for reading in the same reply, a reply holding only
`submit_result` passes (`rounds_since_read` is then 1); an agent that never reads is blocked twice and then let
through. The risk is the first one in the list above: count the finalizes that share a round with a read of the
same agent in the parent's failed and passed runs first.

### 3. A rule on `post`: the event fields

```python
@rule(
    applies_to="post",
    max_blocks=2,
    statement="Before you message an agent for the first time, read the messages that are waiting for you.",
    message="Not sent: {unread} message(s) are waiting for you and you have heard from {peers_heard_from} agent(s). "
            "Call receive_messages first; send this message again next turn if it is still needed.",
)
def read_before_first_contact(event, view):
    if event.is_reply or not event.is_first_contact:
        return True
    return view.unread == 0
```

It leaves replies and continued exchanges alone and blocks only the opening of a new exchange by an agent that has
unread messages. In round 1 nothing is unread, so the first round of messages is never blocked. The blocked message
is lost, which is why the text tells the agent to send it again; the other calls of the reply still run. It can
block at most two posts per agent in a run, so an agent that writes to three new agents in one reply gets two of
them blocked and the third through.

## How a rule shows up in a trace

- `trial.md`: the rule is listed under "Rules in force"; "Signals" has `blocks by rule: N (<name> k, ...)`; the
  "Agents" table counts each agent's blocks; under "Rounds" a blocked action is marked and shows what the agent was
  told:

```text
- `L41` agent 2 waits · **BLOCKED** by rule read_before_waiting, shown: "BLOCKED by rule read_before_waiting: 3 message(s) are waiting for you. Start your next reply with receive_messages."
```

- `summary.json`: `team.blocks.by_rule` maps each rule that blocked to its count; `rules` lists the rules in force.
- `transcript.jsonl`: the action's line has `"ok": false` and `"blocked": {"hook": "rule", "name": "<name>"}`.
- `rule_log.jsonl`: one line per block, with the event and the whole view the check saw (one line in the file,
  wrapped here):

```json
{"kind": "block", "round": 4, "agent": 2, "rule": "read_before_waiting", "action": "wait",
 "event": {"round": 4, "is_reply": false, "is_first_contact": false},
 "view": {"n_agents": 5, "posts_sent": 4, "posts_read": 0, "unread": 3, "peers_heard_from": 0,
          "peers_posted_to": 4, "rounds_since_read": 4, "finalized": 0, "finalize_attempts": 0,
          "matching_attempts": 0, "blocks_by_this_rule": 0}}
```

A check that raised or returned a non-boolean leaves a line with `"kind": "error"`, the rule and the error instead;
the action went through. Checks that allowed an action leave no line.

When you read an earlier candidate's rule in the evidence, look at the turn after each block: did the agent do what
the message said, repeat the action, or do something else? That, and whether the rule's blocks fell in runs that
then passed, is what its trace can tell you.

## Before you finish

- `python3 repo/decorum/evolver_silo/silo/check_version.py repo/decorum/versions/<child>` accepts the file.
- The rule guards one action, reads only the listed fields, and its message says what to do next.
- You know what each block costs (the table above) and how many rounds the rule can add per agent.
- Nothing in the statement, the message, a comment or the note names a task, a task type, data or an answer.
- `manifest.json` has a `rule` entry for `rulebook.py` (guide 05).
