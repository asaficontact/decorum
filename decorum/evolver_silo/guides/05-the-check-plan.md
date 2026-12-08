# The check plan, the proposal and the manifest

Besides the version you leave three records: `out/check_plan.json` (which tasks your change should fix and which
behaviour proves it acted), `out/proposal.md` (what you changed and why) and the `changes` of the child's
`manifest.json`. The loop checks all three before it pays for a team run, and the plan decides how your version is
judged afterwards. The signature code is `behaviour.py` in your workspace root; you can import it.

## `out/check_plan.json`

Valid JSON with exactly these four keys:

```json
{
  "treatment_tasks": ["first-task-id", "second-task-id"],
  "expected": { "metric": "rule_blocks", "rule": "name_of_your_rule", "min_count": 1 },
  "rationale": "Why these tasks show the habit and why this behaviour will occur on them.",
  "expected_effect": "What should change in the trace and in the outcome of these tasks."
}
```

| Key | What it must be |
|---|---|
| `treatment_tasks` | A list of task ids, as many as `TASK.md` asks for (two, or one when the parent has a single never-passed task), all different. Each is a task of the evidence that the parent never passed: class `never` in the parent's `tasks/index.md`. `TASK.md` lists them. When `TASK.md` says the run also targets the tasks the parent passed only sometimes (class `flaky`), those may be chosen too. |
| `expected` | The behaviour signature, below. |
| `rationale` | A non-empty text of at most 2,000 characters. |
| `expected_effect` | A non-empty text of at most 2,000 characters. |

Choose the treatment tasks whose parent traces show your habit most clearly and in every attempt, and where the
traces suggest the team could solve the task once the habit changes. Choose by habit, not by which task looks
easiest.

## The behaviour signature

`expected` names one count, read from a trial's `summary.json`, and one bound on it.

| `metric` | What is counted in one trial | Read from `summary.json` | Narrowed by |
|---|---|---|---|
| `rule_blocks` | actions that a rule blocked | `team.blocks.by_rule` | `rule`: the blocks of that rule only (its function name) |
| `wiring_blocks` | messages that the wiring blocked | `team.blocks.by_pair` | `from`, `to` |
| `messages` | messages that were delivered | `team.messages.by_pair` | `from`, `to` |
| `actions` | actions of one kind the agents took | `team.actions` | `action` (required): `post`, `read`, `wait` or `finalize` |

Exact meanings:

- `rule_blocks` without `rule` is the sum over all rules. A rule that checked an action and allowed it is not
  counted, nor is a rule that never ran.
- `by_pair` has one entry per directed pair, `"<sender>-><recipient>"`. `from` and `to` are agent numbers. With
  `from` alone the count is everything that sender sent (or had blocked), with `to` alone everything addressed to
  that recipient, with both the one direction: `{"from": 4, "to": 0}` does not count messages from 0 to 4. The two
  may not name the same agent. Without either, the count is the total.
- `messages` counts posts that took effect. A message to an agent that had already finalized counts; a blocked one
  does not.
- `actions` counts every call of that kind the engine read, including blocked ones and ones that had no effect
  (a finalize that carried no answer, a post to a number that is no agent). So `{"action": "finalize"}` counts
  finalize attempts, not accepted answers, and it rises by one with every blocked finalize.
- Every count is over the whole run of one trial. A signature cannot express order or time ("in round 1", "before
  finalizing") or anything about message text.

The bound is exactly one of two forms, and `expected` may hold no key besides the metric, its narrowing keys and the
bound:

- **Appearance**: `"min_count": N`, a whole number of at least 1. Your change makes a behaviour happen. The
  signature holds in a trial when the count is at least N. Use 1 unless the evidence supports more.
- **Removal**: `"max_count": 0`, in place of `min_count`. Your change stops a behaviour. The signature holds in a
  trial when the count is 0. No other value of `max_count` is accepted.

```json
{"metric": "rule_blocks", "rule": "read_before_waiting", "min_count": 1}
{"metric": "wiring_blocks", "from": 3, "min_count": 1}
{"metric": "messages", "from": 4, "to": 0, "max_count": 0}
{"metric": "actions", "action": "read", "min_count": 12}
```

## New against the parent

A behaviour the parent already shows proves nothing, so the plan is refused unless the signature separates your
version from the parent **on your treatment tasks**. The loop looks at every attempt of the parent itself on each
treatment task that has a trace (`evidence/candidates/<parent>/tasks/<task>/attempt-N/` with a `summary.json`):

- appearance: the count must be **below `min_count` in every one** of those attempts;
- removal: the count must be **at least 1 in every one** of those attempts;
- a treatment task on which the parent has no traced attempt of its own is refused, because nothing can be shown.

What follows for the choice:

- The blocks of a rule you add are new by construction: the parent has none. But they only appear when an agent
  breaks the rule. If the agents simply follow the statement, the team may improve and the count stays 0; choose
  `rule_blocks` when the parent's traces show the guarded action in the blocked situation in every attempt on the
  treatment tasks.
- A removed edge fits the removal form: once a pair is unconnected, no message between the two can be delivered, so
  `messages` from one to the other is 0 in every run. It is accepted only if the parent delivers at least one
  message in that direction in every traced attempt on each treatment task. A removed rule fits it the same way
  (`rule_blocks` with its name).
- For a prompt change, or a rule expected to work through its statement, use a count that the new behaviour must
  move: `actions` or `messages` with a `min_count` above every count the parent reached on the treatment tasks. Set
  it too high and your own version will miss it; look at the spread of the parent's counts first.
- Pick a signature that follows from your change in nearly every run of those tasks. The canary runs each treatment
  task once, and a fix counts only when the task passes **and** the signature holds in that same trial.

## Counting with `behaviour.py`

The count the loop uses, for every attempt of a candidate (put your parent's id and your signature):

```sh
python3 -c 'import sys, json, glob, pathlib, behaviour
x = json.loads(sys.argv[2])
for f in sorted(glob.glob(f"evidence/candidates/{sys.argv[1]}/tasks/*/attempt-*/")):
    print(f, behaviour.count(pathlib.Path(f), x))' <parent-id> '{"metric": "rule_blocks", "min_count": 1}'
```

Read the lines of your treatment tasks: every count must be below `min_count` (appearance) or at least 1 (removal).
An attempt folder without a `summary.json` counts 0 here and is not looked at by the loop.

Whether the signature itself is well formed (prints the problems, or `valid`):

```sh
python3 -c 'import sys, json, behaviour
print(behaviour.problems(json.loads(sys.argv[1])) or "valid")' '{"metric": "messages", "from": 4, "to": 0, "max_count": 0}'
```

All counts of one trial at once, to see what there is to choose from:

```sh
python3 -c 'import sys, pathlib, behaviour; print(behaviour.profile(pathlib.Path(sys.argv[1])))' <attempt folder>
```

The failure digest in `TASK.md` gives the same counts as means per task and in failed against passed attempts.

## Why a plan is refused

A refused plan gives the finding `check_plan_invalid`; its message starts with one of these details.

| Detail | Meaning | What to do |
|---|---|---|
| `shape` | The plan is not a JSON object with exactly the four keys, `treatment_tasks` is not a list of texts, or `expected` is not an object. | Use the form above; no extra key. |
| `treatment_tasks` | The number of tasks is not the number asked for, a task is listed twice, or an id is not a task of the evidence. | Take the ids from the never-passed list in `TASK.md`. |
| `treatment_not_never` | A treatment task is not `never` for the parent (the class is pooled over the parent and the versions it descends from). | Choose a task whose class is `never` in the parent's `tasks/index.md`. |
| `surface_not_changed` | Your child changed none of the files this run lets you change. | Make the change in the right file. |
| `expected` | The signature is not valid: an unknown metric, both or neither of `min_count` and `max_count`, `min_count` below 1 or not a whole number, `max_count` not 0, `rule` not a function name, `from` or `to` not an agent number or both the same, `action` missing or not one of the four, or a key the metric does not take. | The message says which; `behaviour.problems` shows it. |
| `text` | `rationale` or `expected_effect` is missing, empty, not a text, or over 2,000 characters. | Shorten or fill it. |
| `expected_vs_parent` | The signature is not new against the parent: the message names the task, the parent's attempt and its count, or says that the parent has no traced attempt on the task. | Choose a signature or tasks for which the condition holds, and count again. |

## How the plan is used

The host does all of this after your session.

1. **Canary** (when the run has it switched on). Your version runs once on the treatment tasks and on one task the
   parent always passed. A rule check that failed during it rejects the version (`canary_rule_error`). Otherwise the
   signature must hold on at least one treatment task, or the version is rejected (`canary_no_activation`). Whether
   the tasks pass does not matter at this step.
2. **Full pass.** Your version runs on every evidence task. It is kept only if, in this order: it passes at least
   as many tasks as the parent does on average on the same tasks (`below_parent_mean` otherwise); it has at least
   one **qualifying fix**, a treatment task the parent never passed that your version passes with the signature
   holding in the passing trial (`no_qualifying_fix`); and it loses at most one of the tasks the parent always
   passed (`too_many_losses`).
3. **Confirmation** (in runs that have this step). The qualifying fixes and the lost tasks are run once more. A fix
   must pass again with the signature (`fix_not_repeated`), and a lost task must not fail again (`loss_repeated`).

The loop also runs the parent again on your treatment tasks. A task the parent passes then is no longer one it
never passed, so it cannot become your qualifying fix; that is why tasks that fail in every attempt for a reason
you can see are the ones to choose.

When `TASK.md` says the run also targets tasks the parent passed only sometimes, such a treatment task is a fix only
when your version passes it in every attempt of the full pass; with the signature in a passing trial it is a
qualifying fix. Passing it once is what the parent already did, so it proves nothing.

In the evidence, a candidate's `decision.json` records how this went: `outcome` is `flagged` (kept),
`rejected:<code>` (a stage 0 code of the README or one of the codes above) or `void:<reason>` (the round did not
count, usually for an infrastructure failure); `summary` gives the numbers in a sentence; `conditions`, `fixes`,
`qualifying_fixes` and `lost` give the detail. `meta.json` holds the canary's count per treatment task
(`canary.activation`). A candidate rejected with `canary_no_activation` shows a change whose behaviour did not
show: read why before proposing something similar.

## `out/proposal.md`

Exactly these six `## ` headings, in this order, each with text under it. Another `## ` heading anywhere, a missing
one or an empty one is the finding `proposal_incomplete`. Lines inside a fenced code block are not read as
headings, and `###` headings are free for your own structure.

1. `## Evidence`: the parent's results over all attempts; a table with one row per failed attempt (task, how the
   run ended, the first point it went wrong, cause, how sure you are); then the attempts and rounds that show the
   habit, with its counts in failed and passed attempts, including the counterexample.
2. `## Diagnosis`: observed facts, then your causal hypothesis, and why this is about how the team coordinates and
   not about one task.
3. `## Change`: the change, with the added and removed lines quoted, and why it is the smallest coherent treatment.
4. `## Expected effect`: the trace behaviour expected to change, the signature that will show it, the behaviour to
   preserve, the evidence that would prove you wrong, and the main risk.
5. `## Risk controls`: how the change bounds every risk you named: what keeps the team within the round limit and
   the agents' context, and what an agent does when the new step cannot be done.
6. `## Generic justification`: why the change should help on tasks you have never seen, of types not in the
   evidence, and what it assumes about a task. Do not claim a score.

Be concise and specific; cite attempts and rounds rather than retelling them. Task ids belong here, never in the
version.

## `manifest.json`

In your child's `manifest.json` update `summary` (one or a few sentences saying what the version now is) and add to
`changes` one entry for each file you changed. Leave the other members as they are.

```json
"changes": [
  { "component": "rule", "key": "rulebook.py:read_before_waiting",
    "what": "Added a rule that blocks a wait while messages are unread, at most twice per agent.",
    "why": "Agents waited for several rounds on messages that had already arrived." },
  { "component": "prompt", "key": "wiring.json:prompt_changes",
    "what": "Gave all five agents the same three-reply timetable.",
    "why": "Agents finalized in the reply in which they first read their messages." }
]
```

- For `rulebook.py` the `component` is `rule` and the `key` is `rulebook.py`, alone or followed by `:` and the
  rule's name.
- For `wiring.json` the `component` is `prompt` and the `key` is `wiring.json`, alone or followed by `:` and the
  part changed (`edges` or `prompt_changes`).
- Every entry has exactly the four members `component`, `key`, `what` and `why`, the last two non-empty. `why`
  names the failure pattern the change addresses.
- A file you changed with no entry that names it, or an entry without `what` or `why`, is the finding
  `version_invalid`. In a rules or topology run you change one file, so one entry is enough; several entries for
  one file are allowed.

## Before you finish

- `out/check_plan.json` parses, has the four keys, and names treatment tasks from the never-passed list.
- You ran the count command: on every traced attempt of the parent on the treatment tasks the count is below
  `min_count`, or at least 1 for a removal.
- You can say why your version will show the signature in nearly every run of those tasks.
- `out/proposal.md` has the six headings with text under each.
- `manifest.json` is valid JSON and its `changes` names every file you changed.
