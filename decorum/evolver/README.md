# `decorum/evolver/`: the Evolver interface

Draft (phase 1, W6.9; revised in M6b, W6.6). This file is for people. The Evolver's proposer cannot read it: it
starts at [`guides/README.md`](guides/README.md), and the guides and `reference/` are complete without this file.

This folder is everything the Evolver (phase 2) is handed: what a version may change, the gate a version must pass
(`check.sh`), how a version is made (`new_version.sh`), the locked kernel hashes (`kernel.lock`), the guides the
proposer reads, and the evaluation command. The specification is
`docs/PRDs/phase-1-kernel-rules-rulebook/07-evolver-interface.md`; the frozen formats are in `contracts/`.

## Who owns what

| Path | Owner | Holds |
|---|---|---|
| `contracts/` | Both teams; changed only by the contract procedure (`contracts/CHANGELOG.md`) | `cli.md`, `layouts.md`, `hook-status.md`, `hook-effects.json`, the JSON schemas, `fixtures/` |
| `README.md`, `guides/`, `reference/` | Phase 1 | This file, the proposer's guides, the reference pages. Not hash-locked: fixed without a relock |
| `hook-requests/` | Phase 1 decides; the Evolver's host or a person files | Requests for hooks the kernel lacks (`07` E-11) |
| `check.sh`, `new_version.sh`, `lock_kernel.sh`, `generate.sh`, `kernel.lock` | Phase 1 | The gate, the version script and the kernel lock. The first four are hash-locked |
| `tests/` | Phase 1 | The gate's temporary-tree tests and the documentation test (`test_all.sh gate`) |
| `evaluate.sh`, `collect.py` | Evolver team | The evaluation command and its collector (`07` E-15, E-16) |
| `loop/` | Evolver team | The search loop (`docs/PRDs/phase-2-evolver/`) |
| `splits/`, `runs/`, `results/` | Git-ignored | The dataset splits, Evolver runs, gate and evaluation output |

The seven hash-locked paths are `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `check.sh`,
`new_version.sh`, `lock_kernel.sh` and `generate.sh`. `generate.sh` is a stub that exits 2: the generated references
are deferred (owner decision, cut 2), so the four pages under `reference/` are written by hand and marked so.

## Commands a person runs

All from the repository root. None of the commands in this section needs a key unless it is marked
`# needs a key`. Commands marked `# pending:` depend on a part not finished when this draft was written.

### Make a version and check it

```sh
decorum/evolver/new_version.sh v000-base v001-example
node decorum/kernel/src/main.ts rulebook check --version-dir decorum/versions/v001-example
node decorum/kernel/src/main.ts hash version decorum/versions/v001-example
```

`new_version.sh` writes the locked kernel hash, read from `kernel.lock` (written by `lock_kernel.sh` at tag
`phase1-m6a`); without the lock it exits 2 with `kernel.lock missing`. The full gate, as the Evolver's host runs
it (results go to `decorum/evolver/results/<version>/check-result.json`):

```sh
decorum/evolver/check.sh decorum/versions/v000-base
decorum/evolver/check.sh decorum/versions/v000-base --out "$(mktemp -d)/check" --workspace
```

### Run one scripted trial (free)

The kernel's scripted forum trial: scripted agents, no model, no key, no Docker. It needs a git repository to work
in and an output folder:

```sh
repo="$(mktemp -d)/repo" && mkdir -p "$repo" && git -C "$repo" init -q && echo "scratch" > "$repo/README.md"
git -C "$repo" add -A && git -C "$repo" -c user.name=docs -c user.email=docs@example.invalid commit -qm init
out="$(mktemp -d)/trial"
node decorum/kernel/src/main.ts run --version-dir decorum/versions/v000-base --instruction "Write smoke files." \
  --repo "$repo" --out "$out" --work-dir "$(mktemp -d)" --faux smoke
ls "$out"
```

`--faux deadlock` runs the second script (members waiting on each other). Rule tests run scripted trials of their
own through `kernel/src/testing.ts` (guide 02).

### Run one real task

Through the local launcher, on the one-task `ansible-smoke` dataset. A dry run checks every setting and prints the
plan and the Pier command without Docker, network or key:

```sh
DRY_RUN=1 VERSION=v000-base DATASET=base_forum/tasks/datasets/ansible-smoke.json base_forum/scripts/run_baseline.sh
```

```sh
# needs a key: Docker, a model key in the launcher's env file, and money
VERSION=v000-base DATASET=base_forum/tasks/datasets/ansible-smoke.json base_forum/scripts/run_baseline.sh
```

The job folder is printed as `job: <path>`; each trial's trace is in `<trial>/agent/decorum/` (`summary.json`,
`forum.jsonl`, `sessions/`). `RULE_MODE="all=describe_only"` or `RULE_MODE="<rule-key>=describe_only"` sets the
rule mode. The gate's step 11 runs one such task with `check.sh <version-dir> --real-smoke`.

### Lock the kernel

Only a person runs it, after a reviewed kernel change, in a clean checkout. It runs the kernel tests, regenerates
the forum goldens, the event corpus and the root's frozen copy, refuses while a hash-locked path is not committed,
and writes `kernel.lock`. With `--relock-versions` it also updates every manifest's `kernel_sha256` and re-runs the
gate on every version.

```sh
# not run: writes the real kernel.lock (a person's action after a reviewed kernel change)
decorum/evolver/lock_kernel.sh
decorum/evolver/lock_kernel.sh --relock-versions
```

A guide or reference fix needs no relock. The Evolver records the guides' commit when a run starts, so a fix
reaches later runs only.

### File a hook request

When a rule cannot be written with the hooks that exist, a person adds the request directly as
`decorum/evolver/hook-requests/<date>-<slug>.md` (the content is described in guide 05). The Evolver's host files
its proposer's requests there itself. The kernel team decides; extending the kernel bumps `API_VERSION` only when an
existing type changes.

### Test the documentation

`tests/docs_commands.py` runs every shell block of this file, the guides and the references in a throw-away copy
of the repository and fails on a non-zero exit (Q-M6-8); `tests/test_docs_commands.py` adds the textual checks of
Q-M6-8. Blocks whose first line is `# needs a key`, `# pending: ...` or `# not run: ...` are skipped by rule and
listed. `DOCS_TEST_TRY_PENDING=1` also tries the pending ones and reports their exit codes.

```sh
# not run: these are the documentation test itself
python3 decorum/evolver/tests/docs_commands.py
base_forum/scripts/test_all.sh gate
```

## Evaluating a version: `evaluate.sh`

Text supplied by the Evolver team (WE5.8, part A). `evaluate.sh` and `collect.py` reach this branch with the
Evolver team's merge; until then the commands below are marked pending.

`decorum/evolver/evaluate.sh` scores every trial of every experiment the same way. One call evaluates one version
on one dataset file: it launches attempt k of the requested tasks as one launcher job, watches the job folder,
classifies each trial as it finishes, and rewrites `results.json` after every trial. It is a thin wrapper around
`decorum/evolver/collect.py`; the contract is `decorum/evolver/contracts/cli.md` section 5.

```text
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
  by a later `--resume`, in a new job. On `prime` and `faux` the job is instead ended once the trials running at
  the cap have finished; on `prime` a trial the launcher started after the cap is ended with it, its cost
  unrecorded, and a `--resume` runs it again (until `run_prime.py` supports the stop file).
  `--abort-after-invalid n` stops once more than n trials are `invalid` or `infra_error` after their retries (the
  running job is ended at once). Both exit 3.
- `--retry-infra n` re-runs an `infra_error` trial up to n times (only the last run is scored; its cost is the sum).
  While a call runs, an `infra_error` trial is recorded as soon as it finishes; its retry run replaces it (the
  earlier entry is removed and the new one appended, since trials are listed in the order they finished).
- `--resume --out <dir>` finishes a call that crashed or was stopped: it collects every trial that finished, runs
  only the missing ones and never re-runs a finished trial. Without `--resume`, an out folder that already holds a
  `results.json` is refused (exit 2).
- `--dry-run` checks everything, prints one `launch:` line per job, runs the launcher's own dry run, and writes
  nothing.
- With `local` or `prime` the kernel must match `decorum/evolver/kernel.lock`; before the lock exists such a call
  needs `--allow-unlocked`, and its `results.json` says `unlocked: true` (such results are never used by the
  Evolver).

Exit codes: `0` complete; `3` stopped by a cap; `2` usage or environment error (also a refused kernel hash, or
trials that cannot be combined); `1` crash, or ended by a signal (`SIGTERM`, `SIGINT`, `SIGHUP`; the running
launcher job is ended first). A crash, a signal or a cap stop is followed by the same call with `--resume`.

Try it, free:

```sh
# pending: evaluate.sh, collect.py and loop/tests/fixtures reach this branch with the Evolver team's merge (E5)
out="$(mktemp -d)/eval" && DECORUM_FAUX_REWARDS=decorum/evolver/contracts/fixtures/faux-rewards.example.json \
  decorum/evolver/evaluate.sh decorum/evolver/contracts/fixtures/v900-fixture \
  decorum/evolver/loop/tests/fixtures/datasets/fixture-2.json --backend faux --attempts 2 --retry-infra 1 \
  --no-manifest-write --out "$out" && cat "$out/results.json"
decorum/evolver/evaluate.sh decorum/evolver/contracts/fixtures/v900-fixture \
  decorum/evolver/loop/tests/fixtures/datasets/fixture-2.json --backend faux --attempts 3 --dry-run
```

A real evaluation (needs Docker or Prime and a model key; costs money):

```sh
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
  `--resume` started while the first still runs) exits 2. It is removed when the call ends; after a call that was
  killed outright the file may stay, but it no longer locks, and the next call takes it. A `--dry-run` takes no
  lock.
- `launcher.json`, while a `local` or `prime` job runs: it names the launcher's process group, so that a `--resume`
  after `evaluate.sh` itself was killed outright ends a launcher that outlived it before collecting (a
  `--resume --dry-run` refuses instead). It is removed when the job ends.

A `local` job folder that a cost cap stopped also holds the empty file `STOP`; it stays there (a job folder is
never launched into again).

Without `--no-manifest-write`, a complete call on a whole dataset (no `--tasks`) also appends one entry to the
version's `manifest.json` `scores`.

### `results.json`

Schema: `decorum/evolver/contracts/results.schema.json`. It is first written just before the first job starts and
rewritten (atomically) when a job starts, after every finished trial and when the call ends, so it is always a
whole, valid file; a missing `results.json` means nothing was launched. The one call that writes it without
launching is `--max-cost-usd 0`: once, with `stopped: "max_cost"` and `attempts: []`.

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
- **Pass rate** of an attempt: passed / (passed + failed + invalid), null when the attempt has no such trial;
  `mean` is the mean over the attempts that have a rate.
- Trials that name another kernel hash, version hash, rule mode, models or limits than the call are never
  combined: the call stops with exit 2.

### The splits

`decorum/evolver/loop/make_splits.py` builds the three frozen splits once (phase 2 `05` section 2), from the
whole-benchmark dataset file; it writes `evolve-20.json`, `validation-20.json`, `test-30.json` and
`splits.lock.json` under `decorum/evolver/splits/` (git-ignored). Run it once, with the pre-registered seed:

```sh
# not run: once, by the person who builds the splits; the values are placeholders
python3 decorum/evolver/loop/make_splits.py --seed "<seed string>" --dataset-revision "<SWE-bench Pro revision>" \
  --env-faults <file of task ids whose environment is broken>   # once, by the person who builds the splits; add
  # --dev-tasks <dataset file> for every set of tasks run during development (default: the October hard set)
```

A repository whose runnable tasks (after the XP-3 exclusions, environment faults included) cannot fill the smallest
XP-4 quota of any split is left out of all three and listed as its own row of `exclusions` ("too few runnable
tasks for an XP-4 quota"); this clarifies `05` XP-4, which assumed every repository could be placed.

## State of this draft

Parts not finished when the draft was written, each marked in the text where a command depends on it:

- `evaluate.sh`, `collect.py` and `loop/` arrive with the Evolver team's merge; the commands that use them are
  marked `# pending:`.

The gate (every step of `check.sh`), the forum-v2 kernel behind the scripted trials of rule tests, and the kernel
lock (`kernel.lock`, tag `phase1-m6a`) are finished; their commands run in the documentation test.
