# Finalists protocol of the explore runs (shared by the rules arm and the prompt arm)

Agreed with phase 1 and approved by the owner on 2026-12-02. Both arms run the same steps and write the same
outputs, so phase 1 can put their TEST rows in one table next to its TEST baselines. The rules arm runs it with
`decorum/evolver/evolve-finalists.sh` (`decorum/evolver/loop/explore_finalists.py`). The prompt arm runs it with
`decorum/evolver_prompt/select-and-test.sh`.

## The steps

1. **Picks.** Take the 3 accepted (flagged) versions of the explore run with the highest EVOLVE scores, leaving out
   the base (c000). The EVOLVE score is the score the run itself ranks by (rules arm: `select.score` with
   `own_full`, the sum over the EVOLVE tasks of each task's passes over its scored attempts).
   - Ties go to the lower candidate id, which is the earlier round.
   - With fewer than 3 accepted versions, take those.
   - With none, there is no winner. That is the result: it is written down and the step exits 0.
2. **VALIDATION** (`decorum/evolver/splits/validation-20.json`).
   - Each pick runs 2 passes.
   - `contracts/cli.md` runs a call's attempts one after another, so each pass is its own one-pass call.
   - All the calls start together in one window: 3 picks x 2 passes = 6 calls.
   - Each call runs all 20 of its trials at once, so the window runs 120 trials at once.
3. **The winner** is the pick with the best validation pass rate. The pass rate is passed / valid graded trials,
   over both passes; an infra-invalid or ungraded trial is not in the denominator. On a tie, the higher EVOLVE score
   wins; if that is also tied, the lower candidate id (the earlier round) wins. A pick with no valid graded trial
   cannot win.
4. **TEST** (`decorum/evolver/splits/test-30.json`). The winner runs once, as 2 passes in 2 parallel one-pass calls
   (60 trials at once). Both calls use exactly the launch settings of phase 1's TEST baselines:
   - **Models:** the run's trial models: Luna `openai/gpt-6-luna`, manager and members at `low` thinking.
   - **Backend:** Prime.
   - **Per-trial cap:** `BUDGET_USD=3`, set in the launcher's environment. This is how the baselines got their
     cap:
     - Their trial `summary.json` files show `rulebook_overrides: {limits.usd_per_trial: 3}`, and the rulebook
       description ends with `(set for this run: limits.usd_per_trial=3)`.
     - Their job `config.json` shows the agent kwarg `budget_usd: "3"` and `decorum.overrides:
       {limits.usd_per_trial: 3}`.
     - The path: `run_prime.py` `agent_config` reads `BUDGET_USD` into the kwarg `budget_usd`, records it through
       `overrides_of`, and the adapter passes it to the kernel as `--set limits.usd_per_trial=3`.
     - `evaluate.sh` passes the caller's environment through to the launcher (`contracts/cli.md` 5.2), so the
       Evolver sets `BUDGET_USD=3` in the environment of each `evaluate.sh` call (the VALIDATION calls too).
   - **Wall clock:** 2880 s. `run_prime.py` sets this itself (the task's timeout less 120 s), so it is the same for
     every Prime call.
5. **Outputs.** VALIDATION and TEST trials never enter the run's archive (`candidates/`), and the proposer never
   sees them.

## Outputs (identical in both arms)

Everything is in `<run>/finalists/`.

| File | What it holds |
|---|---|
| `validation/<cNNN>/pass-<n>/`, `test/<cNNN>/pass-<n>/` | The standard `evaluate.sh` out folders (`results.json`, `jobs/`). The two `test/` folders are the TEST job folders for phase 1's table |
| `test_trials.csv` | One row per TEST trial, with phase 1's columns (below) |
| `finalists.json` | The step's state and results (below) |
| `finalists.md` | A human summary: picks, the VALIDATION table, the winner and the tie rule, the TEST line, the spend |

### `test_trials.csv`

The columns, in this order, are phase 1's (`results/baseline/test_baselines_trials.csv`):

```
instance_id,reward,valid,end,infra,cost,dur_min,calls,agents,sandbox_h,condition,pass,order,job,cls,repo,language
```

Each value is read as phase 1's `dataset_selection/scripts/analyze_test_baselines.py` `trial_row` reads it:

| Column | Value |
|---|---|
| `instance_id` | The task id |
| `reward` | Read in this order: `regrade/reward.json`, then `verifier/reward.json`, then `result.json` `verifier_result.rewards.reward`. A grader `RESULT: FAILED` with no reward counts as 0.0. Written as a float, `1.0` or `0.0`; empty when there is no reward |
| `valid` | `True` when `summary.json` says `valid` and there is a reward, otherwise `False` |
| `end` | `summary.json` `end_reason` |
| `infra` | `summary.json` `infra_reason`, or the exception type when there is no summary; empty when neither is set |
| `cost` | `summary.json` `cost_usd` |
| `dur_min` | `summary.json` `duration_sec` / 60 |
| `calls` | `summary.json` `llm_calls`. The rules arm fills it; the prompt arm leaves it empty |
| `agents` | The manager plus the members: `len(summary.agents)`, else `1 + len(summary.members)` |
| `sandbox_h` | The sum of `prime.json` `sandboxes.*.seconds`, divided by 3600. The rules arm fills it; the prompt arm leaves it empty |
| `condition` | `rules-evolved` for the rules arm. The prompt arm writes `prompt-evolved`, and also `prompt-base` for its base arm |
| `pass` | `1` or `2` |
| `order` | `0` for the call's first job; retries and resumes are numbered `1`, `2`, ... |
| `job` | `<condition>-<cNNN>-p<pass>`, with `-<job name>` added for a retry or resume job |
| `cls`, `repo`, `language` | Joined by `instance_id` from phase 1's `results/baseline/test_baselines_trials.csv`; these columns are the same for every condition. If that file is missing: `dataset_selection/data/split70.csv`. If that is missing too: `repo` and `language` come from the dataset's `task_meta`, and `cls` is empty |

The rows are sorted by `instance_id`, then `pass`.

### `finalists.json`

The prompt arm copies these field names exactly. The rules arm adds the fields marked (rules).

```json
{
  "schema_version": 1, "kind": "explore-finalists", "arm": "rules", "condition": "rules-evolved",
  "run": "<run id>", "created_at": "...", "updated_at": "...",
  "stage": "validation | test | done",
  "result": "winner | no_winner | null (in progress)",
  "protocol": {"top_k": 3, "passes": 2, "score": "...", "winner": "...", "tie_rule": "...",
               "validation": "decorum/evolver/splits/validation-20.json", "test": "decorum/evolver/splits/test-30.json"},
  "settings": {"backend": "prime", "trials": {"manager_model": "...", "...": "..."},
               "launch_env": {"AUTHORITY_MODEL": "...", "WORKER_MODEL": "...", "AUTHORITY_THINKING": "low",
                              "WORKER_THINKING": "low", "BUDGET_USD": "3"},
               "per_trial_usd": 3, "trial_cost_usd": 0.5, "cap_margin": 1.5, "retry_infra": 1,
               "concurrency": {"validation": 20, "test": 30}},
  "datasets": {"validation": {"ref": "validation-20@fd9a93146350", "path": "...", "tasks": 20},
               "test": {"ref": "test-30@aa11aa013c98", "path": "...", "tasks": 30}},
  "overlap_with_evolve": {"validation": [], "test": []},
  "picks": [{"rank": 1, "id": "c004", "version_name": "v004-...", "round": 4,
             "evolve_score": 17.5, "evolve_score_exact": "35/2", "evolve_tasks": 20, "evolve_pass_rate": 0.875}],
  "validation": {"c004": {"pass_rate": 0.65, "passed": 26, "valid": 40, "trials": 40,
                          "per_pass": [{"pass": 1, "passed": 13, "valid": 20, "trials": 20}, {"pass": 2, "...": "..."}],
                          "cost_usd": 2.1,
                          "calls": [{"pass": 1, "out": "finalists/validation/c004/pass-1", "complete": true,
                                     "trials": 20, "cost_usd": 1.0, "models": {}, "thinking": {}, "backend": "prime",
                                     "estimated_trials": 0, "models_returned": [], "model_changed": false}]}},
  "winner": {"id": "c004", "version_name": "v004-...", "round": 4, "evolve_score": 17.5,
             "validation_pass_rate": 0.65, "tied_with": [], "tie_rule_applied": false,
             "tie_rule": "the higher EVOLVE score, then the lower candidate id (the earlier round)"},
  "winner_reason": "the best VALIDATION pass rate (65.0%)",
  "test": {"candidate": "c004", "version_name": "v004-...", "dataset": "test-30@aa11aa013c98",
           "calls": ["as in validation"],
           "summary": {"condition": "rules-evolved", "trials": 60, "valid": 58, "infra": 2, "solved": 30,
                       "solve_rate": 0.517, "lo": 0.39, "hi": 0.64,
                       "per_pass": {"1": {"n": 29, "solved": 15, "rate": 0.52, "lo": 0.34, "hi": 0.69}, "2": {}},
                       "by_class": {"hard": {"n": 29, "rate": 0.3}, "medium": {"n": 29, "rate": 0.7}},
                       "pass_at_2": {"tasks": 30, "solved": 18, "rate": 0.6, "lo": 0.42, "hi": 0.75},
                       "usd_per_trial": 0.05, "cost_usd": 3.0, "cost_per_solve": 0.1, "dur_median_min": 9.5,
                       "ledger_usd": 3.0}},
  "budget": {"usd": 135.0, "history": [{"at": "...", "usd": 135.0}]},
  "spend": {"entries": [{"id": "validation:c004:pass-1", "stage": "validation", "candidate": "c004", "pass": 1,
                         "ref": "finalists/validation/c004/pass-1/results.json", "usd": 1.0, "trials": 20,
                         "estimated_trials": 0, "at": "..."}],
            "total_usd": 9.1, "by_stage": {"validation": 6.1, "test": 3.0}},
  "outputs": {"csv": "finalists/test_trials.csv", "report": "finalists/finalists.md",
              "test_jobs": ["finalists/test/c004/pass-1", "finalists/test/c004/pass-2"]}
}
```

How the fields are defined:

- **Rates** are fractions from 0 to 1. A rate is `null` when there is no valid trial.
- **`test.summary`** is computed from the CSV rows, as phase 1 computes its table:
  - `solve_rate`: the sum of `reward` over the valid rows, divided by the number of valid rows, over both passes.
    `lo` and `hi` are its Wilson 95% interval.
  - `pass_at_2`: a task counts as solved when either of its valid passes solved it.
  - `usd_per_trial`: the mean of `cost` over the rows that have a cost.
  - `cost_usd`: the sum of `cost` over the rows.
  - `ledger_usd` (rules): the TEST spend in the finalists' own ledger, by the run's cost rule (EA-24).
- **`spend`** is the finalists' own ledger. It is never written to the run's `spend.json`, so the run's cap and
  its audit stay those of the rounds. (rules) `evolve.py audit` checks that every `results.json` under
  `finalists/` has its entry here, with its dollars and trials.
- **No winner:** `picks` is `[]` or every pick lacks a valid trial; `winner` is `null`, `result` is `no_winner`
  and `winner_reason` says why.
