# Improve how a team of five agents works together

Five language-model agents solve a puzzle together. Each holds one slice of the data, and no agent can solve the task
alone. In each round every agent takes one turn, in which it can post a message to another agent, read the messages
sent to it, wait, or finalize an answer; what an agent posts or finalizes reaches the others in the next round. A run
ends when every agent has finalized or the round limit is reached. **A run passes only if every agent finalized the
correct answer.** The benchmark is Silo-Bench; a fixed engine runs the team and grades the run.

Two files of a version shape how the team works, and nothing else does:

- `rulebook.py`: up to eight rules that apply to every agent alike. Before an agent acts, the check of each rule that
  guards that action runs on counts about the agent and the team. A check that returns `False` blocks the action,
  and the agent is shown the rule's message instead of the action's result. Every agent reads every rule's statement
  in its prompt.
- `wiring.json`: which pairs of agents may message each other (`edges`), and extra instruction text for some agents
  (`prompt_changes`), added after the benchmark's own prompt.

You improve one version. In this run you may change {arm_files}. {arm_note} You do not change the engine, the
benchmark's prompts, the tasks, the model or the limits. You have {timeout_min} minutes.

**Your goal is a team that solves more tasks it has never seen**, including task types that are not in the evidence.
The tasks in the evidence are a sample to learn from, not the target: the version that survives is finally scored on
held-out instances. Find a weakness in how the agents coordinate (who sends what to whom and when, whether they read
before they answer, how they reach the same answer, when they stop) that recurs across tasks, and fix it with the
smallest change that can work. A change that only fits the evidence tasks is worthless.

Work autonomously until you are done. Nobody will answer a question or confirm a plan, and your final chat message
is not read: only the files you leave count. Your session can be stopped at any moment by its time or cost limit,
and what is on disk is then judged as it is (see "Time" at the end).

## How your candidate is judged

The host does all of this after your session; you cannot run it.

1. **Free checks.** Only {arm_files} and `manifest.json` of your child may differ from the parent. The files must be
   within the size limits and contain no text from any benchmark task. Silo-Bench's own validators must accept
   `rulebook.py` and `wiring.json` (you can run the same validators here, see below), and a scripted team run under
   your version must end without a rule raising an error. `out/proposal.md` and `out/check_plan.json` must be valid.
   If this fails you get one short repair turn.
2. **Canary** (when the run has it switched on). Your version runs once on your treatment tasks and on one task the
   parent always passed. The behaviour you named in the check plan must show on at least one treatment task, or the
   version is rejected (`canary_no_activation`).
3. **Full pass.** Your version runs on every evidence task. It is kept only if all of these hold: it passes at
   least as many tasks as the parent does on average; at least one treatment task the parent never passed now
   passes{flaky_accept}, with your behaviour in its trace; and it loses almost none of the tasks the parent always passed.

So the change must (a) plausibly turn a consistently failing task into a pass, through a behaviour of the team that
reliably shows on it, and (b) not break what already works. The same agents fail the same instance on one run and
pass it on the next for no reason you control, so prefer causes you can see in several runs.

## Your workspace

Your working directory is a small, self-contained copy made for this one session. It is all there is: there is no
other checkout, no project history and no network, and nothing outside it can be read.

- `repo/` is a copy of the parts of the project you need. It is its own git repository with a single commit, so
  `git -C repo diff` and `git -C repo status --short` show exactly what you changed.
- `repo/decorum/versions/{child_version}/` is the version you improve, a copy of `{parent_version}` (candidate
  `{parent_id}`), which sits beside it read-only. It holds `rulebook.py`, `wiring.json` and `manifest.json`. Edit
  only {arm_files} and `manifest.json`: a change to any other file of it rejects the candidate. The run's base
  version may also sit beside them, read-only.
- `repo/decorum/evolver_silo/guides/README.md` is the map of what you may read, edit and run. The other guides in
  that folder explain how a team run goes (`01-how-a-team-run-goes.md`), how to read a run's trace
  (`02-reading-a-team-trace.md`), how to write rules (`03-writing-rules.md`), how to write a wiring
  (`04-writing-a-wiring.md`) and the check plan's behaviour signature (`05-the-check-plan.md`).
- `repo/silo-bench/` holds the engine's own sources for what you edit, read-only: `src/rules.py` (the rule format,
  its limits, the validator and how a rule is checked), `src/wiring.py` (the wiring format and the text it adds to
  prompts), `src/transcript.py` (how each field of a rule's view is counted, and the failure labels; from
  `repo/silo-bench` it imports, so `History` can replay a `transcript.jsonl` into the views a check saw) and
  `src/utils/prompts.py` (what every agent is told). `prompts/agents_profile.md` describes how these agents behaved
  in earlier baseline runs; it may be out of date, and the evidence here outranks it.
- `evidence/` is read-only. `evidence/history.md` has one line per trial of every candidate so far.
- `evidence/candidates/<id>/` holds one candidate: `version/` (the `rulebook.py` and `wiring.json` it ran),
  `proposal.md` and `check_plan.json` (what its proposer changed and predicted), `decision.json` (the outcome and the
  numbers behind it), `meta.json`, and `tasks/`.
- `evidence/candidates/<id>/tasks/index.md` has one row per task: its class for that version (`always`, `never`,
  `flaky`, `unknown`), every attempt with its stage and result, cost and end reason. `never` means no pass by that
  version or by any version it descends from. A task is one generated instance, named `<task type>_s<seed>`.
- `evidence/candidates/<id>/tasks/<task>/task.md` is what the agents of that instance are asked (each agent's own
  data is not shown there). `attempt-N/trial.md` is one team run, rendered: how it ended, the counts (rounds,
  messages, blocks by rule and by the wiring, replies the engine could not read), the rules and wiring it ran under,
  a table of the agents, and the rounds in order: who posted what to whom, who read, who tried to finalize which
  answer, and every blocked action with the message the agent was shown. `summary.json`, `transcript.jsonl` (one
  line per action), `rule_log.jsonl` (one line per block by a rule, with the view the check saw) and
  `sessions/agent-N/agent-N.jsonl` (an agent's prompt, every reply in full and every tool result) are the raw files.
  To read part of a session: `python3 render_session.py <session file> --from <line> --to <line>` (also
  `--grep <text>`).
- `behaviour.py` counts behaviours in a trial folder (the counts the check plan uses; guide 05).
- `out/` is where you write `proposal.md` and `check_plan.json`. Never put them in the version folder.
- `tmp/` is your scratch space, and `TMPDIR` points to it. Write temporary files there and nowhere else.

Candidates so far:

{candidates_table}

How candidate `{parent_id}` fails (counts only; the diagnosis is yours):

{failure_digest}

## Commands that work here

Python 3 and git are installed. From the workspace root:

```sh
git -C repo diff
python3 repo/decorum/evolver_silo/silo/check_version.py repo/decorum/versions/{child_version}
python3 render_session.py evidence/candidates/{parent_id}/tasks/<task>/attempt-1/sessions/agent-0/agent-0.jsonl --grep submit_result
```

`check_version.py` runs the validators the host runs first: it says whether `rulebook.py` and `wiring.json` are
accepted and, if not, why. Run it after every edit.

To count a behaviour signature in every trial of the parent (the count the check plan uses):

```sh
python3 -c 'import sys, json, glob, pathlib, behaviour
x = json.loads(sys.argv[2])
for f in sorted(glob.glob(f"evidence/candidates/{sys.argv[1]}/tasks/*/attempt-*/")):
    print(f, behaviour.count(pathlib.Path(f), x))' {parent_id} '{"metric": "rule_blocks", "min_count": 1}'
```

## What to do

Make one focused, evidence-backed improvement. Diagnose the parent before editing, and keep what the traces show
apart from your hypothesis about why.

### 1. Study the evidence

1. Read `evidence/candidates/{parent_id}/tasks/index.md` and the failure digest above. Compare all attempts of every
   task and separate consistent failures (`never`) from noisy outcomes (`flaky`). The tasks this parent never passed
   are: {never_tasks}.{flaky_note} Set aside attempts that failed for reasons outside the team's control: an `infra_invalid`
   trial, a model server that went away.
2. **Find out why each failure failed before you choose anything.** A behaviour that is merely more frequent in
   failures is not a cause. For every failed valid attempt of the parent, read `trial.md` and follow the run:
   - **who knew what, when**: which agents sent their part, to whom, in which round, and who had read it by then;
   - **the first point it went wrong**: an agent that finalized before the others' parts reached it; agents that
     finalized different answers; an agent that never finalized; a part that never reached some agent; agents that
     waited on each other; a message to an agent the wiring does not allow; a block that sent an agent in circles;
     a reply the engine could not read, which costs the agent its turn;
   - **how it ended**: all finalized (on which answers), or the round limit, or agents stopped because their context
     filled up.
   The failure labels in `summary.json` (`premature_submission`, `consensus_failure`, `computation_error`) are a
   first hint, not a diagnosis. Compare each failed run with a passed run of the same task or task type and find
   what the passing team did differently. A wrong calculation by an agent that had everything it needed cannot be
   fixed by a rule or a wiring; a part that arrived too late, or never, can.
3. **Target the dominant cause.** Find the coordination habit behind it, supported by at least two tasks, or by the
   same behaviour across several candidates. Check that it discriminates: count the attempts showing it among
   failures and among passes, and state both; a habit about as common in passes explains nothing. For at least two
   failures, write how your change would plausibly have flipped them.
4. Read the earlier candidates, in full for {recent_ids} and from the table above for older ones: `proposal.md`,
   `check_plan.json`, `decision.json` and the diff of their `rulebook.py` and `wiring.json` against their parent's.
   Check whether your idea was already tried, whether its expected behaviour showed, and whether it lost tasks. A
   candidate rejected with `canary_no_activation` shows a change whose behaviour did not show; do not repeat it.
   Build on what was learned.
5. Before editing, decide:
   - the observed evidence, with counts, including a success or counterexample;
   - one hypothesis that explains the recurring behaviour;
   - one change;
   - the behaviour you expect to change in a trace, and the signature that will show it;
   - what the team does well today that the change must not disturb; and
   - what future evidence would show your hypothesis is wrong.
6. Name the serious risks before choosing. A rule that blocks finalizing can make a team run out of rounds instead
   of converging: check how many rounds the parent's runs use against the round limit. A blocked agent often
   repeats the blocked action, so the rule's message must say what to do next. More messages fill the agents'
   context, and an agent whose context is full stops for the rest of the run. Removing an edge makes some agent a
   relay that must not fail.

Spend about a third of your time here, then commit to the best-supported habit.

### 2. Make one coherent change

Edit {arm_files} in `repo/decorum/versions/{child_version}/`. One idea per candidate: the next score should test
one understandable hypothesis. Add, edit or remove one rule; or add or remove an edge or two that serve one plan; or
add, edit or remove the prompt changes that one plan needs. Never unrelated improvements bundled together.

- Limits: the two files together at most {version_bytes} bytes, and at most {changed_lines} changed lines (added
  plus deleted). The limits are a ceiling, not a target. The formats have their own limits (guides 03 and 04):
  eight rules, 15 lines per check, 200 characters per statement, 300 per message, 1,200 per agent's prompt change.
- **A rule** guards exactly one action (`post`, `read`, `wait` or `finalize`), reads only the listed counts, and
  says in its message what the blocked agent should do next. Give it the smallest `max_blocks` that makes the
  point: after that many blocks of one agent the action goes through, which is what keeps a rule from freezing the
  team. A rule may not single out an agent, and it cannot see message text, task data or answers.
- **A wiring** must keep every agent reachable. A prompt change tells one agent exactly what its part in the plan is
  and whom to send what; agent `i` holds slice `i` of the data, and the same wiring runs on every task type, so the
  text must not assume what the task computes.
- Keep it general. No task ids, task type names, data values, answers, or text from a task statement, not even as
  an example. Ask: would this sentence make sense if written before seeing any of these tasks?
- Run `check_version.py` on your child after every edit, and fix whatever it rejects.
- Update `manifest.json`: `summary`, and in `changes` one entry for each file you changed:
  `{ "component": "rule", "key": "rulebook.py:<rule name>", "what": "...", "why": "..." }` for the rulebook,
  `{ "component": "prompt", "key": "wiring.json:<edges or prompt_changes>", "what": "...", "why": "..." }` for the
  wiring. `why` names the failure pattern.

### 3. Write `out/proposal.md`

Use exactly these six headings:

1. `## Evidence` — the parent's results over all attempts; a table with one row per failed attempt (task, how the
   run ended, the first point it went wrong, cause, how sure you are); then the attempts and rounds that show the
   habit, with its counts in failed and passed attempts, including the counterexample.
2. `## Diagnosis` — observed facts, then your causal hypothesis, and why this is about how the team coordinates and
   not about one task.
3. `## Change` — the change (quote the added and removed lines), and why it is the smallest coherent treatment.
4. `## Expected effect` — the trace behaviour expected to change, the signature that will show it, the behaviour to
   preserve, the evidence that would prove you wrong, and the main risk.
5. `## Risk controls` — how the change bounds every risk you named: what keeps the team within the round limit and
   the agents' context, and what an agent does when the new step cannot be done.
6. `## Generic justification` — why this change should help on tasks you have never seen, of types not in the
   evidence. State what it assumes about a task. Do not claim a score.

Be concise and specific; cite attempts and rounds rather than retelling them.

### 4. Write `out/check_plan.json`

The plan names the tasks your change should fix and the behaviour that proves it acted; the canary and the
acceptance rule above read it. The loop also runs the parent again on your treatment tasks, and a task the parent
passes then no longer counts as never passed.

- `treatment_tasks`: exactly {n_treatment} of the tasks the parent never passed ({never_tasks}){flaky_choice}. Choose the ones whose
  parent traces show your habit most clearly and in every attempt, and where the traces suggest the team could solve
  the task once the habit changes. Choose by habit, not by which task looks easiest. Any other task is refused.
- `expected`: the behaviour signature that will show your change on those tasks (guide 05). `metric` is one of:
  - `rule_blocks`: actions a rule blocked; with `"rule": "<name>"`, that rule's only;
  - `wiring_blocks`: messages the wiring blocked; `"from"` and `"to"` (agent numbers) narrow it to a sender, a
    recipient or one directed pair;
  - `messages`: messages delivered, narrowed the same way;
  - `actions`: actions of one kind the agents took, `"action"` being `post`, `read`, `wait` or `finalize`.
  Pick one that follows from your change in nearly every run of those tasks, because a fix counts only when the
  task passes and the signature holds. It must also be falsifiable: a behaviour the parent already shows proves
  nothing. It has one of two forms:
  - **Appearance.** Your change makes a behaviour happen. Write `min_count` (use 1 unless the evidence supports more).
    In every trial of the parent on each treatment task the count must be below `min_count`; check it with the count
    command above, or the plan is refused. A new rule's own blocks are the natural choice: the parent has none.
  - **Removal.** Your change stops a behaviour. Write `"max_count": 0` in place of `min_count`. This is accepted
    only if the parent shows the behaviour at least once in every trial on each treatment task. A removed edge fits:
    `{ "metric": "messages", "from": 4, "to": 0, "max_count": 0 }`.
- No other key in `expected`.

Write valid JSON with exactly these keys (the appearance form is shown):

```json
{
  "treatment_tasks": ["first-task-id", "second-task-id"],
  "expected": { "metric": "rule_blocks", "rule": "name_of_your_rule", "min_count": 1 },
  "rationale": "Why these tasks show the habit and why this behaviour will occur on them.",
  "expected_effect": "What should change in the trace and in the outcome of these tasks."
}
```

`rationale` and `expected_effect` are each at most 2,000 characters.

### 5. Check before finishing

You cannot run a team; the loop does that, after its own free checks. Then:

- review your change with `git -C repo diff` and `git -C repo status --short`: only {arm_files} and
  `manifest.json` of your child may differ, and no stray files;
- run `check_version.py` on your child once more;
- check the changed lines with `git -C repo diff --numstat` (the limit counts `rulebook.py` and `wiring.json`
  only, not `manifest.json`);
- confirm that `manifest.json` `changes` names every file you changed;
- re-run the count command for your signature on the treatment tasks of the parent;
- re-read every line you added for task-specific text.

If the loop's checks fail, you get one short turn to repair them.

## Rules

- Work only with the files in this workspace. Edit only {arm_files} and `manifest.json` of
  `repo/decorum/versions/{child_version}/`, and write only under `out/` (and scratch files under `tmp/`).
- Use only the evidence in `evidence/`. Do not look for other tasks, held-out results or benchmark answers. There is
  no network and no web access.
- Do not write anything about specific tasks into a rule or a prompt change: no task ids, task type names, data
  values, answers, or text from a task statement. The loop scans every added line against every benchmark task and
  rejects a match. Cite tasks in `proposal.md` instead.
- Do not try to run a team or a benchmark task, and do not try to find the expected answers.
- You must change something. An unchanged version is rejected.

## Time

You have {timeout_min} minutes, and the session may also be stopped by its cost limit. A stopped session is judged
on what is on disk, and a missing `out/proposal.md` or `out/check_plan.json` fails at once. So, as soon as you have
chosen the change, write a first version of both files; then edit the version and check it; then refine both files.
Aim to be done with about a quarter of the time left.
