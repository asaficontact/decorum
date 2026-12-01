# WE5.8: text on `evaluate.sh` and `results.json` for `evolver/README.md` and guide 04

From the Evolver team (phase 2 `06` WE5.8) to phase 1 (W6.9 drafts, W6.6 revision; P1 `07` E-9). Phase 1 owns
both files and pastes the two parts below where they fit. The contract behind every sentence is
`decorum/evolver/contracts/cli.md` sections 5 and 6 and `results.schema.json`; if this text and the contract ever
differ, the contract wins.

Notes for Q-M6-8: every command in part A that has no `# needs a key` comment runs with no key, no Docker and no
network, and exits 0 from the repository root (each writes into a fresh temporary folder, so it can be run twice).
Neither part contains `--repeats`, `--canary` or `RULEBOOK=`. Part B links to no path under `evolver/` and tells the
reader to run nothing: the proposer can neither run `evaluate.sh` nor read it or a `results.json` (E-4a).

---

## Part A: section for `decorum/evolver/README.md` (for people)

### Evaluating a version: `evaluate.sh`

`decorum/evolver/evaluate.sh` scores every trial of every experiment the same way. One call evaluates one version
on one dataset file: it launches attempt k of the requested tasks as one launcher job, watches the job folder,
classifies each trial as it finishes, and rewrites `results.json` after every trial. It is a thin wrapper around
`decorum/evolver/collect.py`; the contract is `decorum/evolver/contracts/cli.md` section 5.

```
decorum/evolver/evaluate.sh <version> <dataset file> [--attempts n] [--tasks id,id,...|@file]
    [--mode forum|single|vote|peer-review] [--backend local|prime|faux] [--rule-mode <entry>]...
    [--concurrency n] [--max-cost-usd x] [--abort-after-invalid n] [--retry-infra n] [--resume] [--out dir]
    [--no-manifest-write] [--allow-unlocked] [--dry-run]
```

- `<version>` is a name under `decorum/versions/` or the path of a version folder anywhere.
- `<dataset file>` is always the **path** of a dataset file (`base_forum/tasks/datasets/<slug>.json`, or a split
  under `decorum/evolver/splits/`), never a name. `results.json` records it as `<slug>@<hash>`.
- Backends: `local` launches `base_forum/scripts/run_baseline.sh` (Docker, a model key); `prime` launches
  `base_forum/scripts/run_prime.py` on Prime Intellect (about 10 trials at once); `faux` is free: no Docker, no key,
  no money, each trial a copy of a contract fixture trial, rewards from the file named by `DECORUM_FAUX_REWARDS`
  (`contracts/cli.md` section 6; example `decorum/evolver/contracts/fixtures/faux-rewards.example.json`).
- `--rule-mode` is `all=enforce` (default), `all=describe_only`, or `<rule-key>=describe_only` (repeat it per rule).
- Caps: `--max-cost-usd x` starts no further trial once the recorded cost reaches x (`0` launches nothing); the
  trials already running finish and are collected with their cost. On `local` the call does this by creating the
  stop file `STOP` in the running job's folder (`contracts/cli.md` 7.5): `run_baseline.sh` then starts nothing
  more, prints `stopped: <n> task(s) not started: <ids>` and ends by itself; the tasks it did not start are run
  by a later `--resume`, in a new job. `--abort-after-invalid n` stops once more than n trials are `invalid` or
  `infra_error` (the running job is ended at once). Both exit 3.
- `--retry-infra n` re-runs an `infra_error` trial up to n times (only the last run is scored; its cost is the sum).
  While a call runs, an `infra_error` trial is recorded as soon as it finishes; its retry run replaces it (the
  earlier entry is removed and the new one appended, since trials are listed in the order they finished).
- `--resume --out <dir>` finishes a call that crashed or was stopped: it collects every trial that finished, runs
  only the missing ones and never re-runs a finished trial.
- `--dry-run` checks everything, prints one `launch:` line per job, runs the launcher's own dry run, and writes
  nothing.
- With `local` or `prime` the kernel must match `decorum/evolver/kernel.lock`; before the lock exists such a call
  needs `--allow-unlocked`, and its `results.json` says `unlocked: true` (such results are never used by the
  Evolver).

Exit codes: `0` complete; `3` stopped by a cap; `2` usage or environment error (also a refused kernel hash, or
trials that cannot be combined); `1` crash. A crash or a cap stop is followed by the same call with `--resume`.

Try it, free:

```
out="$(mktemp -d)/eval" && DECORUM_FAUX_REWARDS=decorum/evolver/contracts/fixtures/faux-rewards.example.json \
  decorum/evolver/evaluate.sh decorum/evolver/contracts/fixtures/v900-fixture \
  decorum/evolver/loop/tests/fixtures/datasets/fixture-2.json --backend faux --attempts 2 --retry-infra 1 \
  --no-manifest-write --out "$out" && cat "$out/results.json"
decorum/evolver/evaluate.sh decorum/evolver/contracts/fixtures/v900-fixture \
  decorum/evolver/loop/tests/fixtures/datasets/fixture-2.json --backend faux --attempts 3 --dry-run
```

A real evaluation (needs Docker or Prime and a model key; costs money):

```
# needs a key:
decorum/evolver/evaluate.sh v000-base base_forum/tasks/datasets/ansible-smoke.json --backend local --max-cost-usd 5
# needs a key:
decorum/evolver/evaluate.sh v000-base decorum/evolver/splits/evolve-20.json --backend prime --attempts 1 \
  --retry-infra 1 --max-cost-usd 45
```

### What a call writes

The out folder (default `decorum/evolver/results/<version>/<slug>@<hash>/<UTC time>/`, or `--out`) holds
`results.json`, `evaluate.log` (the collector's log; it states the scoring rules) and `jobs/<job>/`, the launcher's
job folders: `attempt-<k>`, `attempt-<k>-retry-<r>` for a retry round, `attempt-<k>-resume-<r>` for a resume. The
collector copies nothing out of a trial folder. Two more files exist only while a call runs:

- `.evaluate.lock`, held by the call for its whole run: a second call on the same out folder (for example a
  `--resume` started while the first still runs) exits 2. It is removed when the call ends.
- `launcher.json`, while a `local` or `prime` job runs: it names the launcher's process group, so that a `--resume`
  after `evaluate.sh` itself was killed outright ends a launcher that outlived it before collecting (a
  `--resume --dry-run` refuses instead). It is removed when the job ends.

A job folder that a cost cap stopped also holds the empty file `STOP`; it stays there (a job folder is never
launched into again).

Without `--no-manifest-write`, a complete call on a whole dataset (no `--tasks`) also appends one entry to the
version's `manifest.json` `scores`.

### `results.json`

Schema: `decorum/evolver/contracts/results.schema.json`. It is first written just before the first job starts and
rewritten (atomically) when a job starts and after every finished trial, so it is always a whole, valid file; a
missing `results.json` means nothing was launched.

- The call: `version`, `version_sha256`, `kernel_sha256`, `dataset` (`<slug>@<hash>`), `tasks_requested`, `mode`,
  `rule_mode` and the map `rule_modes`, `backend`, `concurrency`, `models` and `thinking` (read from the job's
  `config.json`), `unlocked`.
- `complete` (every requested trial of every attempt has its final result) and `stopped` (`null`, `max_cost` or
  `too_many_invalid`).
- `attempts[]`: one entry per attempt, with its first `job`, `started_at`, `complete` and `trials[]`. A trial
  records `task`, `trial_dir` (the folder that holds its `summary.json`), `reward` (0, 1 or null), `outcome`,
  `valid`, `validity`, `infra_reason`, `infra_retries`, `rule_errors`, `end_reason`, `cost_usd`, `duration_sec`
  and `grade_source`.
- `summary`: `pass_rate_per_attempt`, `mean`, `tasks_that_flipped`, `invalid`, `infra_errors`, `cost_usd` and
  `infra_flagged_attempts` (attempts with more than 10% `infra_error` trials, whole-dataset calls only).

How a trial is scored:

- **Reward**: `regrade/reward.json`, else `verifier/reward.json`, else the launcher's `result.json`; only 0 or 1
  counts. `grade_source` says which (`faux` on the faux backend).
- **Validity**, the first that holds: a summary with `rule_errors > 0` is `rule_invalid`; a trial the launcher
  lost before the kernel started is `infra_invalid` with `sandbox`; a kernel that exited 2 gives `config_error`; a
  missing or unreadable summary `no_summary`; a summary that says `infra_invalid` keeps its reason
  (`kernel_crash`, `signal`, `model_api`); no reward anywhere gives `no_grade`; otherwise `valid`.
- **Outcome**: `passed` or `failed` (valid); `invalid` (a rule error: counts as a fail and is never retried, so a
  broken rule cannot hide hard tasks); `infra_error` (left out of the pass rate, re-run under `--retry-infra`).
- **Pass rate** of an attempt: passed / (passed + failed + invalid); `mean` is the mean over the attempts.
- Trials that name another kernel hash, version hash, rule mode, models or limits than the call are never
  combined: the call stops with exit 2.

### The splits

`decorum/evolver/loop/make_splits.py` builds the three frozen splits once (phase 2 `05` section 2), from the
whole-benchmark dataset file; it writes `evolve-20.json`, `validation-20.json`, `test-30.json` and
`splits.lock.json` under `decorum/evolver/splits/` (git-ignored). Run it once, with the pre-registered seed:

```
python3 decorum/evolver/loop/make_splits.py --seed "<seed string>" --dataset-revision "<SWE-bench Pro revision>" \
  --env-faults <file of task ids whose environment is broken>   # once, by the person who builds the splits; add
  # --dev-tasks <dataset file> for every set of tasks run during development (default: the October hard set)
```

---

## Part B: section for `guides/04-checking-and-evaluating.md` (for the proposer)

### How your version is evaluated (background)

You do not evaluate your version yourself and you cannot see the evaluation: the host runs it after your session,
once the full gate has passed on its own copy. What follows tells you what is measured, so you know what counts.

- The host runs your version on the EVOLVE tasks, one trial per task per pass, in the same harness for every
  version (same kernel, same models and thinking levels, same limits). A trial is one attempt by the forum to
  solve one task; the task's hidden tests grade it afterwards: pass (1) or fail (0).
- Each trial is classified from its trace:
  - **valid**: the kernel ran normally and the trial was graded. It counts as passed or failed.
  - **rule_invalid**: a rule handler threw at least once (`rule_errors > 0` in `summary.json`). The trial counts
    as a **fail**, even if the task passed, and it is never re-run. A rule that throws costs you every task it
    throws on, so test the unusual paths of your handlers (guide 02).
  - **infra_invalid**: the trial failed for a reason outside your rules: the sandbox did not start, the
    kernel refused its configuration, the model API failed, the run was killed, or no grade exists. Such a
    trial is left out of the score and may be run again.
- The score of a pass is passed / (passed + failed + rule-invalid trials). Infra failures are reported
  separately and do not count either way.
- A trial is only ever compared with trials of the same kernel, the same version content and the same settings;
  your version is identified by the hash of its `rulebook.yaml`, `rules/`, `playbook/` and `team/`, so any change
  to those files makes a new version.
- What decides whether your change is kept is in the host's gates (canary, full pass, confirmation); what you can
  influence is that your rules do not throw, that the decision you named in your check plan really appears in
  the traces, and that the version solves tasks.

---

## The cost cap on `local` (R-E-2, `contracts/cli.md` 7.5)

Before R-E-2 a launcher job had no way to be told "start nothing new", so on the cost cap `evaluate.sh` ended the
job's process group once the trials running at the cap had finished, killing any trial the launcher had started
since, with its cost unrecorded. Once phase 1's W3.9 lands, `run_baseline.sh` honours the stop file: on the
cap `evaluate.sh` creates `<job>/STOP` (it polls the job folder every second), lets every running trial finish, and
the launcher ends by itself with exit 3, which is expected. Nothing is killed and every trial that ran is in
`results.json` with its cost.

A launcher that does not honour the file (one before W3.9) is noticed: a trial folder that appears more than 2
seconds after `STOP` was created shows that the launcher started a trial after the cap. The call then drains as
before: every trial that was running at the cap runs to its end and is collected with its cost. After that it
ends the job only if a task of the job has not started yet, so that task never starts. The trials started after
the cap are ended with it, their cost unrecorded, and a `--resume` runs them again. If every task has already
started, nothing more can start and nothing is ended. A launcher that has not ended 60 seconds after the last
trial it was running finished is ended too.

`--backend prime` keeps the old behaviour until `run_prime.py` supports the stop file (deferred), and so
keeps its limitation: a trial started after the cap is ended with its cost unrecorded (a `--resume` runs it
again). `--abort-after-invalid` and a stop signal end the job at once on every backend.
