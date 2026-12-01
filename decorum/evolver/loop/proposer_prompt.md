# Improve the rules of a forum of coding agents

A team of coding agents fixes one software issue in a repository. A manager plans the work as tasks, assigns
them to members, and ends the trial. Members work, post in threads and close their tasks. A fixed kernel runs
this forum. At 20 named points (hooks) the kernel asks the rules whether an action may go ahead. A rule is one
small TypeScript file that can allow, refuse, defer to the manager, notify, or route a message. The rulebook
(`rulebook.yaml`) sets the value of every rule, forum-wide and per thread type. When the trial ends, hidden
tests grade the repository: pass or fail.

You improve one version of the rules and the rulebook. You do not change the kernel, the prompts, the playbook,
the role cards, the models or the limits. You have {timeout_min} minutes.

## Your workspace

Your working directory is a small, self-contained copy made for this one session. It is all there is: there is
no other checkout, no project history and no network, and nothing outside it can be read.

- `repo/` is a copy of the parts of the project you need. It is its own git repository with a single commit, so
  `git diff` and `git status` inside `repo/` show exactly what you changed.
- `repo/decorum/versions/{child_version}/` is the version you improve. It is a copy of `{parent_version}`
  (candidate `{parent_id}`), which sits beside it read-only. Edit the child in place. It is the only folder
  under `repo/` you may change. No other version is present.
- `repo/decorum/evolver/guides/README.md` is where to start: it is the map of what you may read, edit and
  run. The other files in `repo/decorum/evolver/guides/` explain how a trial runs (01),
  how to write a rule (02), how to read a trace (03), how checking works (04) and what rules cannot do (05).
  `repo/decorum/evolver/reference/` lists every hook, state field, rulebook key and constant.
  `repo/decorum/kernel/src/api.ts` and `testing.ts` are the types and the test helpers.
- `evidence/` is read-only. `evidence/history.md` has one line per trial of every candidate so far.
- `evidence/candidates/<id>/` holds one candidate: `version/` (its rules and rulebook), `proposal.md` and
  `check_plan.json` (what its proposer changed and predicted), `decision.json` (the outcome and the numbers
  behind it), `meta.json`, and `tasks/`.
- `evidence/candidates/<id>/tasks/index.md` has one row per task: its class for that version (`always`,
  `never`, `flaky`, `unknown`), every attempt with its stage and result, cost and end reason. `never` means no
  pass by that version or by any version it descends from.
- `evidence/candidates/<id>/tasks/<task>/task.md` is the task. `attempt-N/trial.md` is one trial, rendered:
  signals, rule decision counts, the plan, a timeline of task transitions, posts and rule decisions, and the end
  reason. Each timeline entry starts with a line number in `forum.jsonl` beside it. `summary.json`,
  `forum.jsonl` and `sessions/<agent>.jsonl` are the raw files. To read part of a session:
  `python3 render_session.py <session file> --from <line> --to <line>`.
- `out/` is where you write `proposal.md` and `check_plan.json`. Never put them in the version folder. A hook
  request, if you need one, goes in `out/hook-requests/<slug>.md`.
- `tmp/` is your scratch space, and `TMPDIR` points to it. Write temporary files there and nowhere else.

Candidates so far:

{candidates_table}

How candidate `{parent_id}` fails (counts only; the diagnosis is yours):

{failure_digest}

## What to do

Make one focused, evidence-backed improvement. Diagnose the parent before editing it, and keep observations
from the traces separate from your hypothesis about their cause.

### 1. Study the evidence

1. Read `evidence/candidates/{parent_id}/tasks/index.md`. Compare all attempts of every task and separate
   consistent failures (`never`) from noisy outcomes (`flaky`). The tasks this parent never passed are:
   {never_tasks}.
2. Read several `trial.md` files of failed attempts, more than one attempt of the same task, and at least one
   passed attempt of a different task as a counterexample. Start from Signals and Rule decisions, then the
   timeline. Open raw files only to follow a line pointer.
3. Look for one recurring mechanism in how the team works, supported by at least two tasks, or by the same
   behaviour across several candidates. Examples: tasks closed with no check of the work, a member stalled
   waiting for an answer nobody was told to give, the manager ending the trial with tasks open, work started
   before its dependencies were done, the same refusal repeated without the agent adapting, a thread that floods
   members who do not need it. A wrong fix for one particular issue is not a mechanism unless the traces show a
   general pattern behind it.
4. Read the earlier candidates, in full for {recent_ids} and from the table above for older ones: `proposal.md`,
   `check_plan.json`, `decision.json`. Check whether your mechanism or change was already tried, whether its
   expected rule decision occurred (the counts in `summary.json` and in `trial.md`), and whether it lost tasks.
   A candidate rejected with `canary_no_activation` shows a change whose expected decision did not show; do
   not repeat it.
5. Before editing, decide:
   - the observed evidence, including a success or counterexample;
   - one hypothesis that explains the recurring behaviour;
   - one change to the rules;
   - the behaviour you expect to change in a trace, and the rule decision that will show it;
   - what the team does well today that the change must not disturb; and
   - what future evidence would show your hypothesis is wrong.
6. Name the serious risks before choosing: a rule that refuses nearly everything, a refusal the agent cannot
   satisfy (deadlock), a deferral that floods the manager, repeated refusals that burn the time or money limit,
   notification noise, loss of something that works.

### 2. Make one coherent change

Implement the smallest coherent version of that change in `repo/decorum/versions/{child_version}/`. One
mechanism per candidate: the next score should test one understandable hypothesis. Do not bundle unrelated
improvements or rewrite the rulebook.

- You may edit `rulebook.yaml` (sections `forum` and `thread_types` only), files in `rules/` with their tests,
  and `manifest.json` (`summary`, `changes`). You may not edit `limits`, `norms`, `playbook/` or `team/`.
- Limits: at most {max_rule_files} rule files changed or added, {max_rulebook_keys} rulebook keys changed, and
  {max_lines} changed lines (added plus deleted; tests do not count).
- A new rule needs: one file `rules/<key>.ts`, a test `rules/<key>.test.ts` that covers every value, its key in
  the rulebook, and a default value under which it allows everything. Turn it on by setting a non-default value.
- List every change in `manifest.json` `changes` with the component, the key, what changed and why.
- A rule that refuses or defers must be satisfiable and bounded. Its reason must say what is missing and what to
  do instead. The agent must be able to do that with its tools. If the same action could be refused again and
  again, bound it in the rule (for example by reading the rule's own past effects from the state view) and fall
  back to allowing. Listing a risk in `proposal.md` without handling it in the rule is not enough.
- A rule cannot call a model, read files, create tasks or threads, change prompts, or see the text of earlier
  posts (guide 05). If the rule you want cannot be written, write `out/hook-requests/<slug>.md` saying what you
  wanted, the evidence, what is missing, and the nearest rule you can write; then make that nearest change.

### 3. Write `out/proposal.md`

Use exactly these six headings:

1. `## Evidence` — the parent's results over all attempts, and the tasks, attempts and `forum.jsonl` lines that
   show the recurring pattern, including the success or counterexample.
2. `## Diagnosis` — observed facts, then your causal hypothesis, and why this is about how the team is governed
   and not about one issue.
3. `## Change` — the one change, the files and keys touched, and why it is the smallest coherent treatment.
4. `## Expected effect` — the trace behaviour expected to change, the rule decision that will show it, the
   behaviour to preserve, the evidence that would prove you wrong, and the main risk.
5. `## Risk controls` — how the rule itself bounds every risk you named: what the agent must do to pass, how
   repetition is detected, the bound, and the fallback.
6. `## Generic justification` — why this change should help on software tasks you have never seen, in
   repositories and languages not in the evidence. State what it assumes about a task. Do not claim a score.

### 4. Write `out/check_plan.json`

The loop first runs your version once on the treatment tasks and on one task it picks itself from those the
parent always passed. It continues only if your expected rule decision shows on a treatment task. It also runs
the parent again on your treatment tasks; a task the parent passes then no longer counts. Later your version is
accepted only if a treatment task that the parent never passed now passes, with that rule decision in its trace,
and the result repeats with the same rule decision in the repeated trace.

- `treatment_tasks`: exactly {n_treatment} of the tasks the parent never passed ({never_tasks}). Choose the
  ones whose parent traces show your mechanism most clearly and in every attempt. Choose by mechanism, not by
  which task looks easiest. Any other task is refused.
- `expected`: the rule decision that will show your change on those tasks. `rule` is a rule you changed; `hook`
  is a hook that rule handles. It has one of two forms:
  - **Appearance.** Your change makes a decision occur that did not occur before. `effect` is `refuse`,
    `defer`, `notify` or `route`, and `min_count` is how many times at least (use 1 unless the evidence
    supports more). In every trace of the parent on each treatment task, the count for this rule, hook and
    effect must be below `min_count`: read the Rule decisions table of each of the parent's `trial.md` files
    for those tasks. A decision that already occurs under the parent shows nothing, and the plan is refused.
  - **Removal.** Your change stops a refusal or deferral that blocked the team. `effect` is `refuse` or
    `defer`, and you write `"max_count": 0` in place of `min_count`. This is accepted only if the parent shows
    that decision at least once in every trace on each treatment task.
- `allow` is not an accepted effect: an allow shows nothing. If your change loosens a rule, use the removal
  form.
- The count is read from `rules.<rule>.by_hook.<hook>.<effect>` in the trial's `summary.json`. Only real
  actions count, not the kernel's silent re-checks (guide 03).
- You do not choose a preservation task.

Write valid JSON with exactly these keys (the appearance form is shown):

```json
{
  "treatment_tasks": ["first-task-id", "second-task-id"],
  "expected": { "rule": "rule.key", "hook": "hook.name", "effect": "refuse", "min_count": 1 },
  "rationale": "Why these tasks show the mechanism and why this decision will occur on them.",
  "expected_effect": "What should change in the trace and in the outcome of these tasks."
}
```

### 5. Check before finishing

You cannot run trials; the loop does that. Run the gate until it passes:

`repo/decorum/evolver/check.sh repo/decorum/versions/{child_version} --out out/check --workspace`

`--workspace` is required here, because this copy has no project history. Read
`out/check/check-result.json` for failures (guide 04). Then review your change with `git diff` inside `repo/`
and remove unrelated edits. The loop runs the full gate itself after you finish; if it fails, you get one short
turn to repair it.

## Rules

- Work only with the files in this workspace. Edit only `repo/decorum/versions/{child_version}/`, and write only
  under `out/` (and scratch files under `tmp/`).
- Use only the evidence in `evidence/`. Do not look for other tasks, held-out results or benchmark answers.
  There is no network and no web access.
- Do not write anything about specific tasks into the rules or the rulebook: no task ids, repository names, file
  paths, or text from a task statement, not even in comments or tests. The loop rejects such a version. The
  final version is scored on tasks that are not in the evidence. Cite tasks in `proposal.md` instead.
- Do not try to run a trial or a benchmark task, and do not try to find, read or change the tests that grade a
  task. Verifier output is intentionally unavailable.
- You must change something. An unchanged version is rejected.
