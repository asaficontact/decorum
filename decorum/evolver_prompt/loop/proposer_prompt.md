# Improve the prompt of a lead coding agent

A coding agent called the lead fixes one software issue in a repository. It has the full coding tools and a team:
it can start subagents (coding agents that work on their own in the same checkout and report back) with
`spawn_subagent`, fresh or as a fork of an existing session, and send a finished subagent a follow-up with
`message_subagent`. A fixed kernel runs the trial and a fixed frame prompt tells the lead about its tools and caps.
After the frame comes the lead's own prompt, `playbook/lead.md`. When the lead ends its turn, hidden tests grade the
repository: pass or fail.

You improve one version of `playbook/lead.md`. You do not change the kernel, the frames, the rulebook, the rules, the
role cards, the models or the limits. You have {timeout_min} minutes.

**Your goal is a lead that solves more software tasks it has never seen**, in other repositories and languages. The
tasks in the evidence are a sample to learn from, not the target: the version that survives is finally scored on
held-out tasks. Find a weakness in how the lead works (how it understands the issue, delegates, instructs its
subagents, checks their work, and decides it is done) that recurs across tasks, and fix it with the smallest prompt
change that can work. A change that only fits the evidence tasks is worthless.

Work autonomously until you are done. Nobody will answer a question or confirm a plan, and your final chat message
is not read: only the files you leave count. Your session can be stopped at any moment by its time or cost limit,
and what is on disk is then judged as it is (see "Time" at the end).

## How your candidate is judged

The host does all of this after your session; you cannot run it.

1. **Free checks.** Only `playbook/lead.md` and `manifest.json` of your child may differ from the parent; the prompt
   must be UTF-8, within the size limits, with no template syntax (two braces, a brace and a percent sign, a brace
   and a hash), and contain no text from any benchmark task; the child must still run (a free scripted lead trial);
   `out/proposal.md` and `out/check_plan.json` must be valid. If this fails you get one short repair turn.
2. **Canary.** Your version runs once on your treatment tasks and on one task the parent always passed. The
   behaviour you named in the check plan must show on at least one treatment task, or the version is rejected
   (`canary_no_activation`).
3. **Full pass.** Your version runs once on every evidence task. It is kept only if all of these hold: it passes at
   least as many tasks as the parent does on average; at least one treatment task the parent never passed now
   passes, with your behaviour in its trace; it loses almost none of the tasks the parent always passed; and in a
   repeat trial that fix passes again with the behaviour again in its trace, while no lost task fails again.

So the change must (a) plausibly turn a consistently failing task into a pass, through a behaviour of the lead or
its subagents that reliably shows on it, and (b) not break what already works. Every instruction costs model calls
from the same budget and clock, so process that does not pay for itself turns passes into budget stops.

## Your workspace

Your working directory is a small, self-contained copy made for this one session. It is all there is: there is no
other checkout, no project history and no network, and nothing outside it can be read.

- `repo/` is a copy of the parts of the project you need. It is its own git repository with a single commit, so
  `git -C repo diff` and `git -C repo status --short` show exactly what you changed.
- `repo/decorum/versions/{child_version}/` is the version you improve, a copy of `{parent_version}` (candidate
  `{parent_id}`), which sits beside it read-only. Edit only its `playbook/lead.md` and `manifest.json`: a change to
  any other file of it rejects the candidate. The run's base version may also sit beside them, read-only.
- `repo/decorum/evolver_prompt/guides/README.md` is the map of what you may read, edit and run. The other guides in
  that folder explain how a lead trial runs (`01-how-a-lead-trial-runs.md`), how to read a lead trace
  (`02-reading-a-lead-trace.md`) and how to write the lead prompt and its behaviour signature
  (`03-writing-the-lead-prompt.md`). The frames are `repo/decorum/prompts/lead.md.j2` (the lead's; your prompt follows
  it) and `repo/decorum/prompts/subagent.md.j2` (each subagent's); the team logic is
  `repo/decorum/kernel/src/modes/lead.ts`. The role cards a lead may give are in the child's `team/` folder.
- `evidence/` is read-only. `evidence/history.md` has one line per trial of every candidate so far.
- `evidence/candidates/<id>/` holds one candidate: `version/` (its `playbook/lead.md` is the prompt it ran),
  `proposal.md` and `check_plan.json` (what its proposer changed and predicted), `decision.json` (the outcome and the
  numbers behind it), `meta.json`, and `tasks/`.
- `evidence/candidates/<id>/tasks/index.md` has one row per task: its class for that version (`always`, `never`,
  `flaky`, `unknown`), every attempt with its stage and result, cost and end reason. `never` means no pass by that
  version or by any version it descends from.
- `evidence/candidates/<id>/tasks/<task>/task.md` is the task as the lead received it. `attempt-N/trial.md` is one
  trial, rendered: the test result, signals, a delegation table, the lead's timeline (its reasoning, each spawn and
  follow-up with the task text and the report, each command with its exit code), each subagent's tasks, commands and
  edits, and the final change. Each timeline entry starts with its line in the session file. `summary.json`,
  `sessions/lead/lead.jsonl` and `sessions/sub-N/sub-N.jsonl` are the raw files; `changes.md` is the final diff. To
  read part of a session: `python3 render_session.py <session file> --from <line> --to <line>` (also
  `--grep <text>`).
- `attempt-N/tests.md` is the hidden tests' verdict on that trial: passed or failed, the required and passed counts,
  the required tests that did not pass (failed, errored, or never ran after a build failure), and short excerpts of
  the failure messages.
- `behaviour.py` counts behaviours in a trial folder (the counts the check plan uses; guide 02).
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
wc -c repo/decorum/versions/{child_version}/playbook/lead.md
python3 render_session.py evidence/candidates/{parent_id}/tasks/<task>/attempt-1/sessions/lead/lead.jsonl --grep spawn_subagent
```

To count a behaviour signature in every trial of the parent (the count the check plan uses):

```sh
python3 -c 'import sys, json, glob, pathlib, behaviour
x = json.loads(sys.argv[2])
for f in sorted(glob.glob(f"evidence/candidates/{sys.argv[1]}/tasks/*/attempt-*/")):
    print(f, behaviour.count(pathlib.Path(f), x))' {parent_id} '{"metric": "spawns", "role": "tester", "min_count": 1}'
```

## What to do

Make one focused, evidence-backed improvement. Diagnose the parent before editing, and keep what the traces show
apart from your hypothesis about why.

### 1. Study the evidence

1. Read `evidence/candidates/{parent_id}/tasks/index.md` and the failure digest above. Compare all attempts of every
   task and separate consistent failures (`never`) from noisy outcomes (`flaky`). The tasks this parent never passed
   are: {never_tasks}. Set aside attempts that failed for reasons outside the lead's control: an `infra_invalid`
   trial, a model call that hung, a broken environment.
2. **Find out why each failure failed before you choose anything.** A behaviour that is merely more frequent in
   failures is not a cause. For every failed valid attempt of the parent, trace each concrete requirement of the
   task through this chain:
   - **the task**: `task.md` is the full issue text the lead received. List its concrete requirements: names,
     signatures and arguments, defaults, when a value is read, exact outputs and messages;
   - **the lead's understanding**: what it read and concluded before acting (its `THINKS` and `SAYS` lines and the
     commands it ran);
   - **the task texts**: what each subagent was told (the `**SPAWN**` and `**FOLLOW-UP**` lines, and the first user
     message of each subagent session). A fresh subagent knows only its task text;
   - **the final change**: `changes.md` and the Final change section of `trial.md`;
   - **the checks**: the test commands and their exit codes, any review, and what the lead knew when it wrote its
     `**FINAL**` text and ended the trial;
   - **the test result**: `tests.md`. Use the failing tests and their messages only as a pointer to the behaviour
     that went wrong, then walk back along the chain (requirement → the lead's understanding → task texts →
     subagents' work → checks and review → finish) to the first point where the delegation diverged.
   Study how the lead worked, not the code: what it read, what it delegated and how, what it checked, and how that
   produced this test result. Find the first link where each missed requirement was dropped, narrowed, reworded or
   replaced, classify the failure by that link, and say how sure you are. Never target a specific test, file,
   repository or error message: the final version is scored on held-out tasks from other repositories with other
   tests, so a change that does not generalise will not be selected. Classes: requirement misread, requirement
   missed, task text narrowed or misstated it, wrong interface detail, incomplete integration, conflicting edits in
   the shared checkout, unchecked finish, time or budget exhaustion, infra.
3. **Target the dominant cause class.** Find the habit of the lead that let that class through, supported by at
   least two tasks, or by the same behaviour across several candidates. Check that it discriminates: count the
   attempts showing it among failures and among passes, and state both; a habit about as common in passes explains
   nothing. For at least two failures, write how your change would plausibly have flipped them. Examples: the lead
   finishes without rerunning the tests after the last edit; task texts paraphrase or drop the issue's exact
   requirements; parallel subagents edit the same file; subagents redo an investigation the lead already did; the
   lead accepts a report without reading the diff; nobody reviews the change against the issue; the budget goes on
   many subagents that duplicate work; the lead works alone on a task that needed parallel investigation. A wrong fix
   for one particular issue is not a habit unless the traces show a general pattern behind it.
4. Read the earlier candidates, in full for {recent_ids} and from the table above for older ones: `proposal.md`,
   `check_plan.json`, `decision.json` and the diff of their `playbook/lead.md` against their parent's. Check whether
   your idea was already tried, whether its expected behaviour showed, and whether it lost tasks. A candidate
   rejected with `canary_no_activation` shows a change whose behaviour did not show; do not repeat it. Build on what
   was learned.
5. Before editing, decide:
   - the observed evidence, with counts, including a success or counterexample;
   - one hypothesis that explains the recurring behaviour;
   - one change to the prompt;
   - the behaviour you expect to change in a trace, and the signature that will show it;
   - what the lead does well today that the change must not disturb; and
   - what future evidence would show your hypothesis is wrong.
6. Name the serious risks before choosing: more model calls than the budget and clock allow (check the end reasons
   and costs in the index), more subagents than the caps allow, parallel edits that collide, an instruction the lead
   cannot follow with its tools, loss of something that works.

Spend about a third of your time here, then commit to the best-supported habit.

### 2. Make one coherent change

Edit `repo/decorum/versions/{child_version}/playbook/lead.md`. One idea per candidate: the next score should test
one understandable hypothesis. It may touch a few lines in different places (a step, a rule of thumb for task texts,
a check before finishing), but never unrelated improvements bundled together, and never a rewrite unless the
evidence shows the whole approach fails.

- Limits: `playbook/lead.md` at most {prompt_bytes} bytes, and at most {changed_lines} changed lines (added plus
  deleted). The limits are a ceiling, not a target: every sentence is read by the lead in every trial.
- Write instructions the lead can act on at a specific moment ("before you end your turn, ...", "in every task text
  for a subagent, ..."), not general advice ("be careful"), which a lead that believes it complies ignores.
- The frame already explains the tools, fresh, fork and follow-up, the caps, the shared checkout and finishing; do
  not repeat it. Read `repo/decorum/prompts/lead.md.j2` so your text fits after it and does not contradict it.
- Subagents see only their task text (and their role card when given a role). If your change needs them to do
  something, the prompt must tell the lead to write it into the task text.
- Keep it general. Name behaviours, never facts about one codebase: no task ids, repository names, file paths,
  function names or text from a task statement, not even as an example. Ask: would this sentence make sense if
  written before seeing any of these tasks?
- No template syntax: two opening braces, or a brace followed by a percent sign or a hash, are rejected.
- Update `manifest.json`: `summary`, and `changes` with exactly one entry
  `{ "component": "prompt", "key": "playbook/lead.md", "what": "...", "why": "..." }`, where `why` names the
  failure pattern.

### 3. Write `out/proposal.md`

Use exactly these six headings:

1. `## Evidence` — the parent's results over all attempts; a table with one row per failed attempt (task,
   requirement or event concerned, first link where it diverged, cause class, how sure you are); then the attempts
   and session lines that show the habit, with its counts in failed and passed attempts, including the
   counterexample.
2. `## Diagnosis` — observed facts, then your causal hypothesis, and why this is about how the lead works and not
   about one issue.
3. `## Change` — the change to `playbook/lead.md` (quote the added and removed lines), and why it is the smallest
   coherent treatment.
4. `## Expected effect` — the trace behaviour expected to change, the signature that will show it, the behaviour to
   preserve, the evidence that would prove you wrong, and the main risk.
5. `## Risk controls` — how the wording bounds every risk you named: what keeps the lead within budget, time and
   caps, and what it does when the new step cannot be done.
6. `## Generic justification` — why this change should help on software tasks you have never seen, in repositories
   and languages not in the evidence. State what it assumes about a task. Do not claim a score.

Be concise and specific; cite attempts and lines rather than retelling them.

### 4. Write `out/check_plan.json`

The plan names the tasks your change should fix and the behaviour that proves it acted; the canary and the
acceptance rule above read it. The loop also runs the parent again on your treatment tasks, and a task the parent
passes then no longer counts as never passed.

- `treatment_tasks`: exactly {n_treatment} of the tasks the parent never passed ({never_tasks}). Choose the ones whose
  parent traces show your habit most clearly and in every attempt, and where the traces suggest the team could solve
  the issue once the habit changes. Choose by habit, not by which task looks easiest. Any other task is refused.
- `expected`: the behaviour signature that will show your change on those tasks (guide 03). `metric` is `spawns`
  (accepted `spawn_subagent` calls; optional `role`, a role card name or `general`, and `fork`, true or false) or
  `commands` (`bash` calls whose command matches `pattern`, a Python regular expression, in `scope` `lead`,
  `subagents` or `all`). Pick one that follows from your change in nearly every run of those tasks, because a fix
  counts only when the task passes and the signature holds, twice. It must also be falsifiable: a behaviour the
  parent already shows proves nothing. It has one of two forms:
  - **Appearance.** Your change makes a behaviour happen. Write `min_count` (use 1 unless the evidence supports more).
    In every trial of the parent on each treatment task the count must be below `min_count`; check it with the count
    command above, or the plan is refused.
  - **Removal.** Your change stops a behaviour that hurt. Write `"max_count": 0` in place of `min_count`. This is
    accepted only if the parent shows the behaviour at least once in every trial on each treatment task.
- No other key in `expected`.

Write valid JSON with exactly these keys (the appearance form is shown):

```json
{
  "treatment_tasks": ["first-task-id", "second-task-id"],
  "expected": { "metric": "commands", "pattern": "\\bpytest\\b", "scope": "lead", "min_count": 1 },
  "rationale": "Why these tasks show the habit and why this behaviour will occur on them.",
  "expected_effect": "What should change in the trace and in the outcome of these tasks."
}
```

`rationale` and `expected_effect` are each at most 2,000 characters.

### 5. Check before finishing

You cannot run trials; the loop does that, after its own free checks. Then:

- review your change with `git -C repo diff` and `git -C repo status --short`: only `playbook/lead.md` and
  `manifest.json` of your child may differ, and no stray files;
- check the size with `wc -c` and the changed lines with `git -C repo diff --numstat`;
- confirm that `manifest.json` `changes` has the one `prompt` entry;
- re-run the count command for your signature on the treatment tasks of the parent;
- re-read every line you added for task-specific text and template syntax.

If the loop's checks fail, you get one short turn to repair them.

## Rules

- Work only with the files in this workspace. Edit only `playbook/lead.md` and `manifest.json` of
  `repo/decorum/versions/{child_version}/`, and write only under `out/` (and scratch files under `tmp/`).
- Use only the evidence in `evidence/`. Do not look for other tasks, held-out results or benchmark answers. There is
  no network and no web access.
- Do not write anything about specific tasks into the prompt: no task ids, repository names, file paths, or text from
  a task statement. The loop scans every added line against every benchmark task and rejects a match. Cite tasks in
  `proposal.md` instead.
- Do not try to run a trial or a benchmark task, and do not try to find, read or change the tests that grade a task.
  `tests.md` is all the grading output you get; the leak scan rejects a prompt that quotes a test name or failure
  message from it, just as it rejects task text.
- You must change something. An unchanged prompt is rejected.

## Time

You have {timeout_min} minutes, and the session may also be stopped by its cost limit. A stopped session is judged
on what is on disk, and a missing `out/proposal.md` or `out/check_plan.json` fails at once. So, as soon as you have
chosen the change, write a first version of both files; then edit the prompt and check it; then refine both files.
Aim to be done with about a quarter of the time left.
