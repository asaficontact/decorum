# 02 — Architecture

Status: draft for implementation · Phase 2 (Evolver).
Read after `01-prd.md`. Requirement ids here start with `EA-`. Gate, selection and acceptance algorithms (ids
`CLS-`, `SEL-`, `G0.` to `G3.`, `CP-`, `ACC-`) are in `03-gates-selection-and-acceptance.md`. Phase 1 ids (`E-`,
`TR-`, `V-`, `K-`, `R-`) refer to the phase 1 docs as amended by the contract freeze (milestone MC).
`EP-` ids are in `04-proposer-and-evidence.md`, `XP-` ids in `05-evaluation-protocol.md`. `R1` to `R25` are the
resolutions added to the agreed design on 30 November 2026. `D1` to `D12` and `P1` to `P12` are the decisions
taken on the three independent reviews, and "sync row n" is a row of the phase 1 sync review; they override the
resolutions where the two differ.
Every schema the Evolver writes is defined in section 5 of this document and nowhere else.

Terms: **version** = a version folder (V-1). **Candidate** = a version produced in a run, with archive id `cNNN`.
**Flagged** = passed acceptance. **Parent** = the flagged version a candidate was copied from. **Proposer** = the
coding agent. **Host** = the loop code. **Void** = a candidate that could not be judged; it is kept but is neither
rejected nor a child. **Pass** = one run over all tasks of a split. **Attempt** = one trial of one task; the flag
`--attempts N` means N attempts per task (sync row 18).

---

## 1. Overview

The Evolver is a staged greedy loop over an append-only archive. Each round the host picks a parent, one proposer
session edits a copy of it, and the copy passes through gates of rising cost. The host makes every decision with
deterministic code. No model judges a candidate.

```
          +------------------------------ one round ------------------------------------------+
          |                                                                                   |
 SELECT --> PROPOSE --> STAGE 0 --> STAGE 1 --> STAGE 2 ----------> STAGE 3 --> FRESH --> RECORD --> next round
 parent     45 min      free        canary      full pass           confirm     pass      index,
 (host)     session     checks      3 trials    20 trials           re-runs,    20        history
            in a        |  ^        ~$5         + 5 parent          decide      trials
            container   v  | once               sentinels ~$30      ~$3         ~$30
            |           REPAIR                  |                   |           (flagged
            |           15 min                  v (drift trigger)   |            only)
            |                                   HOLD + PARENT       |
            v                                   RE-RUN 20 trials    v
      rejected / void  <--- any stage may end the round with rejected:<code> or void:<reason> ---> RECORD
```

The 5 parent sentinels are 2 trials on the candidate's treatment tasks and 3 on rotating always-passed tasks
(`03` section 5). A flagged version is not promoted by the loop: promotion is a manual command after the rounds
(section 10).

- **EA-1** A round ends in exactly one outcome: `flagged`, `rejected:<code>` or `void:<reason>` (codes in
  `03` section 9). Every outcome is recorded; nothing is deleted.
- **EA-2** The loop stops when a cap is reached (section 7), `max_full_passes` or `max_rounds` is reached, a file
  `STOP` exists in the run folder, or no flagged version has a never-passed task (SEL-6). It does not stop on
  consecutive rejections. A hold (`state.hold`, EA-46) pauses it without stopping it.
- **EA-3** The host never calls a model. The only model spend is the proposer session and trials run through
  `evaluate.sh`.

---

## 2. Layout

### 2.1 Repository

```
decorum/evolver/
  check.sh new_version.sh lock_kernel.sh generate.sh kernel.lock guides/ reference/ contracts/   (phase 1 team)
  evaluate.sh collect.py                                                                         (Evolver team)
  loop/                          (Evolver team; Python 3.11+, standard library + pyyaml; tests with pytest)
    evolve.py archive.py backend.py workspace.py proposer.py gates.py select.py digest.py finalists.py
    leak.py make_splits.py render_session.py hook_effects.json
    proposer_prompt.md config.yaml
    fake/      backend.py proposer.py scenarios/*.yaml patches/<name>/        (the one fake backend, section 6.5)
    tests/     unit tests, loop tests on the fake backend, fixtures/, sim/ (acceptance simulation), paid/
  splits/      dataset files evolve-20, validation-20, test-30, setup-3; splits.lock.json
                                                                                (git-ignored; hashes recorded)
  runs/        one folder per run                                               (git-ignored)
  results/     output of manual gate and evaluation runs                        (git-ignored)
decorum/versions/<name>/         v000-base, comparison rulebooks, promoted flagged versions (section 10)
```

`loop/hook_effects.json` is generated from `contracts/hook-effects.json` and checked against it by a test (sync
row 9). `backend: prime` is a real backend of `evaluate.sh`: it launches through the existing
`scripts/run_prime.py` (R24, D12; work item in `06` step E5).

Contract files under `contracts/` (frozen at MC = E0; the names are the same in phase 1 `05` WC.1 to WC.7, in
`06` step E0 and in `../parallel-work-plan.md` section 3): `cli.md`, `layouts.md`, `hook-status.md`,
`hook-effects.json`, `manifest.schema.json`, `check-result.schema.json`, `results.schema.json`, `CHANGELOG.md`,
and under `fixtures/`: `trial-decisions/`, `trial-rule-error/`, `results-complete.json`,
`results-incomplete.json`, `check-result.json`, `kernel.lock`, `v900-fixture/`, `faux-rewards.example.json`.
Sync row 9 adds to the freeze: the `kernel.lock` format (a JSON file: `schema_version`, `api_version`,
`kernel_sha256`, `commit`, `locked_at`, and `paths` with one hash per hash-locked path; phase 1 E-7; with the
fixture), the output of `hash kernel`, `hash version` and `hash tree <path>`, the job folder and reward file locations, and the hook-to-effects table `hook-effects.json`.
`layouts.md` also defines how a task id resolves to its instruction text and metadata (repository, language,
reference-patch size; sync row 2). `cli.md` defines `check.sh --workspace` (D2), `evaluate.sh --dry-run` (sync
row 12), the launcher contract with its rule-mode pass-through (sync row 1), that `<dataset>` is a dataset file
path, and the `new_version.sh` exit codes 0 ok, 1 usage, 2 failure (sync row 14).

### 2.2 A run

`candidates/` is the evidence the proposer sees and has exactly the agreed layout. Everything else the host needs
is under `host/`, which is never copied into a workspace.

```
decorum/evolver/runs/<run-id>/
  config.yaml                    copy of the configuration, frozen at `init`
  state.json  spend.json  history.md  task_classes.json            STOP (optional, made by the operator)
  candidates/<cNNN>/
    version/                     the version folder (rulebook.yaml, rules/, playbook/, team/, manifest.json)
    proposal.md  check_plan.json  meta.json  decision.json
    stage0/check-result.json     merged result of the last stage 0 try
    tasks/index.md
    tasks/<task-name>/task.md
    tasks/<task-name>/attempt-N/ attempt.json  trial.md  summary.json  forum.jsonl
                                 sessions/manager.jsonl  sessions/<member>.jsonl
  host/
    evolve.log
    fingerprints.jsonl           one line per evaluate.sh call, written by backend.py (section 5.16)
    c000/eval/noise-<n>/         the --out folder of noise call n (EA-49)
    <cNNN>/proposer/             TASK.md  failure-digest.md  session-1.jsonl  session-2.jsonl
                                 evidence-digest.json  workspace.diff  diff-guard-1.json  diff-guard-2.json
                                 hook-requests/ (copied from the workspace's out/hook-requests/)
                                 result-1.json  result-2.json  (each written last, EA-45)
    <cNNN>/stage0/try-1/ try-2/  the host's own copy of the version as tried (<version_name>/, with the
                                 parent's folder beside it), the raw output of the full check.sh (EA-54) and
                                 tmp/, the gate's TMPDIR (kept as the gate leaves it)
    <cNNN>/eval/<stage>-<n>/     the --out folder of one evaluate.sh call (results.json, stdout.log) and its
                                 job folders jobs/<job>/ with the raw trial folders (EA-5)
    <cNNN>/decision-inputs.json  how many attempts of each lineage member and task `decide` read (EA-8)
    rule-activity.md             the noise run's rule-activity table (06 WE3.6), for the hand-over to phase 1
    <cNNN>/proposer/workspace-baseline.json   the stand-in for E4's baseline commit (EA-47 step 5): a hash of
                                 every file under the workspace's repo/ before the session; written until the
                                 E4 workspace is integrated
  .lock                          the run lock (EA-30), held while a command runs
  finalists/                     exists only after the last round (05; section 6.6)
    plan.json  validation.json   the frozen plan and the validation scores (sections 5.14, 5.15)
    validation/<cNNN>/           the --out folder of one finalist's validation call
    test/<arm>/                  the --out folder of one test arm
    analysis/                    tables and figures written by `evolve.py report` (05 section 16)
```

- A candidate's `version/` is written by PROPOSE's snapshot (EA-45). A void candidate whose round ended before
  it (`void:interrupted` in select or propose, `proposer_failed`, `workspace_failed`, `evidence_modified`, or
  `budget` before the session) has none, nor has a candidate still in `select` or `propose`; the layout check
  (`digest.check_layout`) accepts that and nothing else.
- **EA-4** `c000` is the base version: `candidates/c000/version/` is a copy of `decorum/versions/v000-base/` and
  its attempts are the noise-run passes. It has no `proposal.md`, `check_plan.json` or `stage0/`.
- **EA-5** Raw trial folders stay in the job folders of the call that ran them, `<out>/jobs/<job>/` as `cli.md`
  fixes it, so for a call of the loop under `host/<cNNN>/eval/<stage>-<n>/jobs/`; `evaluate.sh` reports each as
  `trial_dir`. They hold verifier output and rewards, and none of that is ever copied or linked into what the
  proposer or the evidence reader sees: `candidates/`, `history.md`, `tasks/index.md`, `task_classes.json` or any
  workspace. `host/` is never copied into a workspace (section 2.2, EA-47). `digest.py` copies only
  `summary.json`, `forum.jsonl` and the one `.jsonl` of each `sessions/<agent>/` folder (TR-6) into an attempt
  folder, and scrubs absolute host paths from them as it copies (`04` EP-43); `archive.add_attempts` reads a trial
  only when its `trial_dir` lies inside the call's `<out>/jobs/`.
- **EA-6** Sentinel trials (on treatment tasks and on always-passed tasks alike) and a drift re-run are attempts
  of the parent. They are stored in the parent's `tasks/` folder; their `--out` folder is under the child's
  `host/` folder.
- **EA-7** Workspaces live outside the repository: `<workspace.root>/<run-id>/<cNNN>/` (section 9). A workspace
  is an exported copy, not a checkout of the project repository (EA-47).

---

## 3. Modules of `decorum/evolver/loop/`

| Module | Responsibility | Public functions | Must not |
|---|---|---|---|
| `evolve.py` | CLI and the round state machine; stop conditions; holds; spend admission; logging | `main(argv) -> int`; `run_round(ctx) -> Decision`; `run_noise(ctx) -> None`; `resume(ctx) -> None`; `should_stop(ctx) -> str \| None`; `admit(ctx, bucket, trials) -> float`; `set_hold(ctx, reason, detail)`; `release_hold(ctx, reason)`; `raise_cap(ctx, usd, reason)`; `promote(ctx, id)` | Contain gate, selection or scoring logic; start a subprocess directly; promote without being asked |
| `archive.py` | The only reader and writer of `runs/<run-id>/` | `Archive(run_dir)`; `allocate() -> str`; `get(id) -> Meta`; `all() -> list[Meta]`; `update(id, **fields)`; `advance(id, stage)`; `write_decision(id, decision)`; `add_attempts(id, results, stage, dataset) -> list[Path]`; `attempts(id) -> list[Attempt]`; `lineage(id) -> list[str]`; `charge(entry)`; `spent(bucket=None) -> float`; `state() -> State`; `write_json_atomic(path, obj)` | Overwrite `decision.json`; reuse an id; store results of a dataset other than EVOLVE under `candidates/`; copy verifier output |
| `backend.py` | Run `evaluate.sh`, `check.sh`, `new_version.sh`; hold the host lock; read `results.json`; append one line to `host/fingerprints.jsonl` per `evaluate.sh` call (section 5.16) | `Backend.evaluate(req: EvalRequest) -> EvalResult`; `Backend.evaluate_pair(a, b) -> tuple[EvalResult, EvalResult]`; `Backend.dry_run(req) -> int`; `Backend.check(version_dir, out_dir, env, workspace=False) -> CheckResult`; `Backend.new_version(parent, name, dest, cwd) -> None`; `fingerprint(req, result) -> dict`; `host_lock(path)` (context manager) | Raise on a non-zero exit (it returns it); decide outcomes; read anything under a trial folder except through `trial_dir` |
| `workspace.py` | Build and remove a proposer workspace as an exported copy (EA-47); copy the evidence; diff guard; snapshot the child; collect hook requests | `create(ctx, child, parent) -> Workspace`; `copy_evidence(ws, finished) -> None`; `changed_paths(ws) -> list[str]`; `diff_guard(ws) -> list[Finding]`; `evidence_digest(ws) -> str`; `snapshot(ws, dest) -> str` (returns the version hash); `collect_hook_requests(ws, dest) -> list[Path]`; `remove(ws)` | Export any project git history; put a version other than the parent and the child under `repo/`; copy `host/`, `splits/`, `finalists/`, `config.yaml`, `state.json`, `spend.json` or `task_classes.json`; make a link that leaves the workspace; write inside `candidates/` |
| `proposer.py` | Launch the session and the repair turn in a container; scrub the environment; record the isolation level; parse cost | `build_env(cfg, ws) -> dict`; `build_command(cfg, ws, resume=None) -> list[str]`; `container_command(cfg, ws, inner) -> list[str]`; `probe_isolation(cfg) -> str`; `run(ws, cfg) -> ProposerResult`; `repair(ws, cfg, session_id, check_result) -> ProposerResult`; `parse_cost(log_path, cfg) -> tuple[float, str]` | Pass `os.environ` through; mount anything but the workspace and the dependency folder; return a cost of 0; leave a container or child process alive after a timeout |
| `gates.py` | Pure functions for stage 0 to stage 3 | `stage0(inputs: Stage0Inputs) -> Stage0Result` (findings in G0 order, `size`, `form`, `repair`, `outcome`); `check_result(gate_records, findings) -> list[dict]`; `validate_check_plan(plan, *, classes, evolve_tasks, parent_files, child_files, parent_traces, hook_effects) -> list[Finding]`; `leak_scan(parent_files, child_files, corpus) -> list[Finding]`; `activation(summary, expected) -> int`; `signature(summary, expected) -> bool`; `canary_gate(trials, plan) -> CanaryResult`; `full_pass_outcome(full, treatment, *, abort_after_invalid) -> str \| None`; `sentinel_record(parent_attempts, candidate, treatment, always, *, call_broken, drift_flips, drift_rate_trials, drift_rate_min) -> dict`; `drift(flips, trials, passes, *, drift_flips, drift_rate_trials, drift_rate_min) -> str \| None`; `pair(full, classes, plan) -> Pairing`; `stage2_conditions(pairing, mean) -> tuple[str \| None, dict]`; `confirm_record(pairing, failed) -> dict`; `retry_tasks(first, tasks) -> list[str]`; `decide(inputs: DecisionInputs) -> dict` | Read the clock, the network or a random source; read or write files; call `backend` |
| `select.py` | Task classes, scores, parent choice, seeded picks | `classes(attempts, ancestor_attempts, tasks) -> dict[str, str]`; `score(attempts, tasks) -> Fraction`; `provisional(attempts, tasks) -> bool`; `parent_mean(attempts, scored_tasks) -> Fraction`; `select_parent(metas, attempts_by_id, tasks) -> Selection`; `pick_preservation(always, seed, child, rates, treatment) -> tuple[str, bool]`; `sentinel_order(tasks, seed) -> list[str]`; `pick_sentinels(order, always, treatment, cursor, n_always) -> tuple[list[str], list[str], int]` | Use `random` without the given seed; read files |
| `digest.py` | Turn trial folders into evidence | `write_attempt(trial, dest, stage, n) -> None`; `scrub_paths(text, prefixes) -> str` (`04` EP-43); `render_trial(attempt, forum_jsonl, summary, sessions) -> str` (`attempt` is the `attempt.json` content, `sessions` the copied session files by agent name); `write_task_md(task, dest)`; `write_index(id)`; `write_history(run_dir)`; `write_task_classes(run_dir)`; `failure_digest(parent_id) -> str`; `candidates_table(run_dir) -> str` (`04` sections 7.3, 7.4) | Include verifier output, rewards beyond pass/fail, any non-EVOLVE task, or an absolute host path |
| `finalists.py` | Validation and test runs, bootstrap, tables (see `05`; section 6.6) | `pick_finalists(...)`; `run_validation(...)`; `delta_rules(winner_dir, base_dir) -> list[str]`; `write_plan(...)`; `run_test(...)`; `analyse(...)` | Run while `state.phase` is `rounds`; write under `candidates/`; start a second test |
| `leak.py` | The leak audit used by `gates.leak_scan` (G0.7). It loads, on the host, the task text of all three splits (EVOLVE, VALIDATION, TEST) through the dataset text field of `contracts/layouts.md` (D8) | `load_corpus(datasets, *, span, allow) -> Corpus`; `audit(hunks, corpus) -> list[Leak]` | Print, log or return held-out task ids or text; be importable from a workspace |
| `version_dir.py` | Read a version folder into memory for stage 0, so that `gates.py` touches no file | `read_version(dir) -> dict[str, bytes]` | Write anything |
| `make_splits.py` | One-off tool that builds the three splits (`05` section 2) | `main(argv) -> int` | Read any agent result; be copied into a workspace |
| `render_session.py` | Standard-library script, copied to the workspace root, that renders part of a session file (`04` section 8) | command line only | Read anything but the file it is given; write outside `out/` |
| `hook_effects.json` | Data: the effects each of the 20 hooks accepts (H-1 to H-20), read by CP-5. Generated from `contracts/hook-effects.json` (sync row 9) | none | Differ from `contracts/hook-effects.json` (a test compares them) |
| `fake/` | The fake backend and the fake proposer (section 6.5); `patches/` holds the fake proposer's canned edits (`04` section 13). There is one fake backend; the acceptance simulation uses the same class | `FakeBackend(scenario)`; `FakeProposer(scenario)` | Be imported by non-test code paths unless `backend: fake` or `proposer.kind: fake` |

- **EA-8** `gates.py` and `select.py` are pure: same inputs, same outputs. `evolve.py readjudicate <cNNN>` rebuilds
  `DecisionInputs` from disk, calls `decide`, and prints any difference from the stored `decision.json`. It never
  rewrites it. Later rounds add attempts to the parent and its ancestors, so `decide` records, before
  `decision.json`, the highest attempt number per lineage member and task it read
  (`host/<cNNN>/decision-inputs.json`), and `readjudicate` reads no further.
- **EA-9** `evolve.py` commands. Every command takes `--run <id>` (D12): `init --run <id> [--config f]`, `noise`,
  `run [--rounds n]`, `status`, `readjudicate <cNNN>`, `promote <cNNN>`, `setup-check [--part a|b1|b2|c]`,
  `finalists`, `test`, `report`, `raise-cap --usd X --reason "..."`, `release-hold --reason "..."`.
  `run` and `noise` always resume. Exit codes: 0 stopped normally; 1 crash; 2 usage or environment (kernel
  relocked, missing key, bad config, isolation level not met); 3 stopped by a cap; 4 paused by a hold (EA-46).

  | Command | What it does |
  |---|---|
  | `init` | Creates the run folder; freezes `config.yaml`; records `kernel_sha256`, `lock_commit`, `guides_commit`, `harness_commit`, the measured `isolation_level` (EA-48), the dataset, `run_cap_usd` and `reserved_final_usd` (EA-50); runs the dry-run pre-flight (EA-53). Exits 2 when `kernel.lock` is missing (EA-39) |
  | `noise` | The noise run of the base version as `noise.passes` separate one-pass calls (EA-49), then `task_classes.json` and the health checks of `05` XP-13. It may start after setup-check part (a) has passed, the tag `phase1-m6a` exists and `preregistration.md` carries signature 1 (`signed_by`, date, splits hash, kernel hash: the pre-registration of the splits and the lock); the host checks this and exits 2 without it. Parts b1 and b2 of the setup check gate only the rounds (sync row 5) |
  | `run` | The rounds (section 4). Needs a complete noise run, a passed setup check (parts a, b1, b2), signature 2 in `preregistration.md` (the full checklist of `05` section 15, signed after the setup check passed and before round 1; the host exits 2 without it) and no hold |
  | `promote <cNNN>` | Manual promotion of a flagged candidate to `decorum/versions/` on branch `evolver/main` (section 10). Allowed once `state.stop` is set; refused (exit 2) while the rounds are running. The main checkout must be on branch `evolver/main`. The loop never promotes by itself |
  | `raise-cap --usd X --reason "..."` | Sets `state.run_cap_usd` to `X` (it must be above the present value), appends `{ at, from_usd, to_usd, reason }` to `state.cap_raises` and logs it. The frozen `config.yaml` is not changed. It does not itself restart anything: the owner starts `run` again, which re-checks admission (EA-50) |
  | `release-hold --reason "..."` | Clears `state.hold`, appends the hold and the reason to `state.holds_released` and logs it. It is the only way a hold is cleared (EA-46) |
  | `finalists` | Allowed once `state.stop` is set and `state.hold` is null. Moves `state.phase` to `finalists`, picks the finalists (XP-16), runs VALIDATION (XP-17; skipped when `finalists.validation_passes` is 0 or nothing is flagged), writes `finalists/validation.json`, fixes the winner (XP-18, XP-19) and writes `finalists/plan.json` (section 6.6) |
  | `test` | Needs `finalists/plan.json`. Moves `state.phase` to `test` and runs the arms of the plan once in one window (XP-21, XP-22). It resumes an incomplete test with `--resume`; once `plan.test.completed_at` is set a further invocation is refused (exit 2) |
  | `report` | Runs `finalists.analyse`: every table and figure of `05` section 16 into `finalists/analysis/`. Free; may be repeated |
  | `setup-check` | The setup check, defined once in `05` section 5. Part `a`: whole rounds with `backend: fake` and `proposer.kind: fake` in a temporary run folder (free). Parts `b1` (the agent's dry run) and `b2` (a 2-pass noise run and one real round on dataset `setup-3`) run in the run folder `setup`, whose complete configuration is printed in section 5.1 (`run.kind: setup`, `budget.run_usd: 60`). The setup run never starts a fresh pass, and allows at most one task swap. Part `c` is the 3-task canary of each frozen comparison rulebook (`05` XP-42, P9): one `evaluate.sh` call per rulebook on 3 EVOLVE tasks, 1 attempt each, about $5 each (about $15 for three), entered in the setup run's ledger under bucket `canary` and counted in the spend outside the protocol beside the $60 of parts b1 and b2: the $60 cap bounds b1 and b2, and each part `c` call carries `--max-cost-usd` of the canary stage cap ($8). Part `c` runs only when named, after the noise run and before round 1. With no `--part` it runs a, b1, b2 in order and stops at the first failure. Nothing in it can be flagged in the real run |

  A run with `run.kind: setup` refuses `promote`, `finalists` and `test`, skips state `fresh`, and its archive is
  never a source of parents for another run. A resumed `run` after `raise-cap` first clears a `state.stop` whose
  reason is `budget` if admission now passes; no other stop reason is ever cleared.

---

## 4. The round as a state machine

`meta.json` `stage` holds the current state of a candidate; `status` is `in_progress` until RECORD. A state is
**done** when its marker exists. The host writes the marker atomically and last (EA-45), then advances `stage`.

| State (`stage`) | Work | Marker (written at the transition out) | Next |
|---|---|---|---|
| `select` | Retry a pending fresh pass first (EA-51). SEL-1 to SEL-6. `state.json` `next_candidate` is incremented and written first; then the folder and `meta.json` (`stage: select`, parent, selection record, `s_snapshot` of the parent's classes) | `meta.json` | `propose` |
| `propose` | Build the workspace as an exported copy (EA-47: archive, guides, parent, `new_version.sh`, baseline commit), copy the evidence, write `evidence-digest.json`, run the session in the container (EA-48) | `host/<id>/proposer/result-1.json`, written after the spend entry, the snapshot to `candidates/<id>/version/`, `proposal.md` and `check_plan.json` copied from `out/`, `workspace.diff` and the hook requests | `stage0` |
| `stage0` | G0.1 to G0.9; the host runs the full `check.sh` on its own copy (EA-54) | `stage0/check-result.json` (and `host/<id>/stage0/try-n/`) | pass: `canary`; fail on try 1: `repair`; else `record` |
| `repair` | Resume the same session with the check result (once) | `result-2.json`, written after the spend entry and the new snapshot | `stage0` (try 2) |
| `canary` | Pick the preservation task (PRES-1); one `evaluate.sh` call; G1.1 to G1.5 | `results.json` with `complete: true`; attempts collected; `meta.canary` | pass: `full`; else `record` |
| `full` | Pick the sentinels and persist them with the cursor and the pass counter in one write (G2.1, EA-45). Candidate full pass and parent sentinels in one window (G2.2 to G2.6) | both `results.json` complete or stopped; attempts collected; `meta.sentinel` | `parent_rerun`, `confirm`, or `record` |
| `parent_rerun` | Set `state.hold` (`sentinel_drift`); full pass of the parent (G2.7), at most once per round | `results.json` complete; attempts collected in the parent | `confirm` or `record` |
| `confirm` | Pairing (G2.8); ACC-1 to ACC-3 on the D-snapshot. `meta.confirm { tasks[], skipped }` is written before any call. If the conditions hold, re-run qualifying fixes, lost tasks and unscored always-passed tasks (G3.1 to G3.3), with one retry call for trials that stay unscored | `results.json` complete (of the retry call too, when there is one); attempts collected | `decide` |
| `decide` | `decide()`; write `decision.json` | `decision.json` | flagged: `fresh`; else `record` |
| `fresh` | One fresh full pass of the flagged version (G3.5, EA-51). Skipped in a run with `run.kind: setup` | `results.json` complete; attempts collected; `meta.fresh` | `record` |
| `record` | Set `status`; rebuild `tasks/index.md` (candidate and parent), `history.md`; update `state.json` (`flagged`, counters, `current: null`); file hook requests (EA-44); remove the workspace. Nothing is promoted here (section 10) | `meta.stage: done` | next round, or exit 4 when a hold is set |

The noise run is not a round. It has its own small state machine (EA-49): for `n` = 1 to `noise.passes`, one
`evaluate.sh` call with `--out host/c000/eval/noise-<n>`; the marker of pass `n` is that call's `results.json`
with `complete: true` and its attempts collected under `c000`. When all passes are done the host writes
`task_classes.json` once and runs the health checks.

Rules:

- **EA-10 Atomic writes.** Every JSON and Markdown file under `runs/` is written to `<name>.tmp` and renamed
  (`os.replace`). Files in a finished attempt folder are never rewritten.
- **EA-11 Ids.** `allocate()` takes the larger of `state.next_candidate` and one more than the highest
  `^c([0-9]{3})$` folder present. An id is never reused, even when its candidate crashed before `meta.json`.
- **EA-12 Early ends.** A gate failure writes `decision.json` at once (`conditions: null` for stages 0 and 1) and
  goes to `record`. `decision.json` is written exactly once per candidate.
- **EA-13 Checks before every paid state.** `hash kernel` equals `state.kernel_sha256` and `kernel.lock`
  (otherwise exit 2: a relock voids the run, phase 1 M6a); the version hash of `candidates/<id>/version/` equals
  `meta.version_sha256`; the spend admission of section 7 passes; no `STOP` file; no hold that blocks the state
  (EA-46).
- **EA-14 Resume.** `run` reads `state.json`. If `current` names a candidate, it re-enters that candidate's
  `stage`: if the marker exists it advances, otherwise it applies the table below. Collecting attempts is
  idempotent: an attempt whose `source` key (`out`, `attempt_index`, `task`; section 5.6) is already recorded is skipped.
- **EA-45 Fixed write order (D5).** Inside a state the host writes in a fixed order and the marker last, so a
  marker that exists proves that everything before it exists.

  | State | Order of writes |
  |---|---|
  | `propose`, `repair` | 1 the spend entry; 2 the snapshot `candidates/<id>/version/` and `meta.version_sha256`; 3 `proposal.md` and `check_plan.json`; 4 `workspace.diff`, `diff-guard-N.json` (the diff guard's records and the changed paths, read by stage 0 try N so a rebuilt workspace loses no finding) and `hook-requests/`; 5 `meta.proposer` and `meta.isolation_level`; 6 `result-N.json`, last, as the stage marker |
  | `full` | Before either call starts, ONE atomic write of `state.json` that carries `full_start { candidate, sentinel_treatment[], sentinel_always[] }`, the advanced `sentinel_cursor` and the incremented `full_passes_started`. On resume, a `full_start` that names the current candidate is reused: nothing is picked or counted twice |
  | `confirm` | `meta.confirm { tasks[], skipped }` is written before the call (with `skipped: true` and no call when ACC-1 to ACC-3 do not all hold); a retry call writes `meta.confirm.retry_tasks` before it starts |
  | any state that collects | 1 the spend entry (final value); 2 the attempt folders; 3 the `meta.json` block of the state; 4 `tasks/index.md` and `history.md`; 5 `meta.stage` advanced |

| Crash inside | Recovery |
|---|---|
| `noise` (pass `n` has no complete `results.json`) | Passes before `n` are kept. If `noise-<n>/` exists, call `evaluate.sh` again with the same arguments plus `--resume`; otherwise start pass `n`. Then collect and continue with `n + 1`. A kill at any point of `noise` loses no trial and repeats none |
| `noise` (all passes complete, no `task_classes.json`) | Write it and run the health checks |
| `select` before `meta.json` | The folder exists with no meta: write `meta.json` with `void:interrupted`; start a new round |
| `propose` (no `result-1.json`) | The session cannot be trusted or resumed: `void:interrupted`. Charge the cost found in `session-1.jsonl`, else the fallback (EA-23). The container, if still alive, is killed by name |
| `stage0` | Free and deterministic: run the try again (it needs no workspace: the diff guard's record is `diff-guard-N.json`). If the repair turn finds the workspace gone, it is built again (EA-47) and `version/` copied back; its `home/` is new, so the CLI's `--resume` cannot find the session: the turn runs without its history or fails to launch (`void:proposer_failed`), and the host warns |
| `repair` (no `result-2.json`) | The repair turn counts as used. Charge as above; snapshot what is on disk; run stage 0 try 2 |
| `full` before the calls | `state.full_start` decides: absent or for another candidate, pick and write it; present, reuse it |
| `canary`, `full`, `parent_rerun`, `confirm`, `fresh` | Call `evaluate.sh` again with the same arguments plus `--resume`; in `full`, each of the two calls separately; in `confirm`, the task list is read from `meta.confirm`, never recomputed. Then collect |
| `decide` | No `decision.json`: compute and write it. Present: keep it |
| `record` | Run it again; every step is a rebuild from disk or a guarded action |

- **EA-15** At start-up the host rebuilds the flagged list and child counts from the `meta.json` files and exits 2
  if they disagree with `state.json` in any way other than the in-progress candidate.
- **EA-46 Holds (D11, P5).** `state.hold` is null or `{ reason, at, detail }`. A hold is set by the host and
  cleared only by `evolve.py release-hold --reason "..."`. While a blocking hold is set, the command exits 4
  and leaves everything resumable.

  | `reason` | Set when | Blocks |
  |---|---|---|
  | `model_changed` | A line of `host/fingerprints.jsonl` has `model_changed: true`: the provider returned for a call a model id outside `state.models_baseline` (set by the first paid call of the run) or outside what the call requested (section 5.16; a requested model that never answered is no change) | Every paid state from the next one on (the candidate stays `in_progress`), the next noise call, `finalists`. During `test` it does not stop the window; the fact is reported per attempt (`05` section 14) |
  | `noise_health` | A health check of `05` XP-13 fails after the noise run, or a noise call stops with `too_many_invalid` | `run` (the rounds do not start), `finalists` |
  | `sentinel_drift` | The drift trigger of `03` G2.6 fires | Nothing in the round in progress: the parent re-run (G2.7) and the round run to RECORD. Then the next SELECT, and `finalists` |

  Setting and releasing a hold are logged (`hold_set`, `hold_released`). Tests cover both a model-id change and
  a failed noise-run health check (`07`).

---

## 5. Schemas

All files carry `schema_version: 1`. Times are ISO 8601 UTC. Money is US dollars, rounded to 4 decimals when
written. Task ids, hashes and figures in the examples are placeholders.

### 5.1 `config.yaml`

```yaml
run: { slug: r1, seed: 20261201, kind: main,    # kind: main | setup (EA-9)
       tier: full }                             # tier: full | pilot (05 section 13; the pilot is a signed deviation, P1)
datasets: { evolve: evolve-20, validation: validation-20, test: test-30 }   # dataset files under decorum/evolver/splits/
backend: local                                  # local | prime | faux (backends of evaluate.sh) | fake (loop/fake/)
eval: { concurrency_full: 4, concurrency_sentinel: 1, concurrency_small: 3,   # full/noise/fresh/re-run; sentinels; canary/confirm
        concurrency_total: 5,                   # cap on the sum over all calls of one window (EA-52); about 10 on prime
        retry_infra: 1, abort_after_invalid: 3, trial_margin_sec: 600,
        fallback_trial_cost_usd: 1.50, lock_path: ~/.decorum/evaluate.lock }
proposer: { kind: claude_code,                  # claude_code (a real CLI session) | fake
            cli: codex,                         # claude | codex: the coding-agent CLI (owner decision O-6)
            model: gpt-6.2-sol, key_env: OPENAI_API_KEY, timeout_sec: 2700, repair_timeout_sec: 900,
            prices: { gpt-6.2-sol: { input: 4.00, output: 15.00, cache_read: 0.20, cache_write: 10.00 } },
                                                # model id -> USD per million tokens (long-context, standard tier)
            fallback_cost_usd: 10.00,           # also each session's cost cap (the live cost guard, EA-23)
            max_usd_per_min: 10.00,             # the time bound of a session whose usage cannot be read (EA-23)
            isolation_level: container,         # the level this run requires: container | container_open_net | host_user
            isolation_accepted: false,          # true only with the owner's written acceptance in preregistration.md
            container_image: <image>, api_host: api.openai.com }              # EA-48
limits: { rule_files: 3, rulebook_keys: 5, changed_lines: 400 }
gates: { sentinels_treatment: 2, sentinels_always: 3,        # 5 parent trials per round (SENT-2, SENT-3)
         drift_flips: 2, drift_rate_min: 0.80, drift_rate_trials: 9,          # drift trigger (G2.6)
         stall_children: 2, stall_window_tasks: 1.0, min_attempts_for_class: 2,
         leak_span_tokens: 8, leak_allow_tokens: [] }
budget: { run_usd: 1400,                        # hard cap on everything in spend.json; the plan is about 1,260 (D3)
          rounds_usd: 530,                      # buckets proposer .. fresh; pilot 270
          stage_caps_usd: { canary: 8, full: 45, sentinel: 12, parent_rerun: 45, confirm: 12, fresh: 45, noise: 190,
                            validation_arm: 78, test_arm: 175.5 } }   # per finalist; per test arm (section 6.6)
stop: { max_full_passes: 6, max_rounds: 12 }
noise: { passes: 5 }                            # run as 5 separate one-pass calls (EA-49)
finalists: { top_k: 2, validation_passes: 2 }   # pilot: top_k: 1, validation_passes: 1 (best flagged + base, P1)
test: { attempts: 3, arms: [winner, base, winner-describe, c-hand],   # pilot: attempts: 2, arms: [winner, base]
        optional_arms: [],                      # any of c-star, c-open, single; 1 attempt per task each
        comparison_version: c-hand }
stats: { bootstrap_resamples: 10000, ci_level: 0.95 }
workspace: { root: ~/decorum-evolver-work, keep: false }
stage0: { gate_timeout_sec: 1800 }
```

| Field | Meaning |
|---|---|
| `run.slug` | `[a-z0-9-]+`; used in version names (EA-33). `run.seed` seeds every random pick (PRES-1, SENT-1), the order in which test arms start (XP-21) and the bootstrap (`05` section 11) |
| `run.kind` | `main`, or `setup` for the setup check's run (EA-9) |
| `run.tier` | `full` or `pilot`. Copied to `finalists/plan.json`. The pilot is a deviation from the agreed protocol that the owner signs (P1) |
| `datasets.*` | The three splits (`05` section 2), each a dataset file (sync row 14). `archive.add_attempts` accepts only `datasets.evolve`; results of `validation` and `test` are read and written by `finalists.py` only. The one other reader of all three is `leak.py`, which loads their task text on the host for the leak scan of G0.7 and never returns held-out text (D8) |
| `backend` | Passed to `evaluate.sh --backend`, except `fake`, which selects `fake/backend.py`. `prime` is real: it launches through `scripts/run_prime.py` (R24) |
| `eval.*` | Flags for `evaluate.sh` (section 6), the total concurrency cap (EA-52) and the fallback cost of a trial that reports none (EA-24). Every reserve of section 7 is a number of planned trials times `eval.fallback_trial_cost_usd` (D1) |
| `proposer.*` | Section 9 and EA-23. `isolation_level`, `isolation_accepted`, `container_image` and `api_host` are EA-48. `cli` (added by owner decision O-6, 1 December 2026) chooses the coding-agent CLI: `claude` (Claude Code) or `codex` (the Codex CLI, `codex exec`); the run uses `codex` with `gpt-6.2-sol`. `prices` holds OpenAI's long-context standard-tier rates of `gpt-6.2-sol` (input above 272K tokens; the 12-hour cache write; short context is $2.00, $10.00, $0.10, $2.50 and $5.00), an upper bound for every request; the Fast tier ($8, $30) is switched off in the CLI. `max_usd_per_min` (added with O-6) is the most a session can plausibly spend in a minute, the time bound of EA-23 |
| `limits.*` | Size limits of G0.5 |
| `gates.*` | Constants of `03`; changing one after `init` is refused |
| `budget.*`, `stop.*` | Section 7. `budget.run_usd` is the hard cap at `init`; the cap in force is `state.run_cap_usd`, which only `evolve.py raise-cap` changes. There is no fixed-dollar round reserve (D1) |
| `finalists.*`, `test.*`, `stats.*` | Section 6.6 and `05` sections 8, 9 and 11. `test.arms` and `test.attempts` are the planned arms and the attempts per task; `finalists/plan.json` records the arms actually run (for example when the base wins, XP-19) |
| `workspace.keep` | Keep the workspace after RECORD (debugging) |

The run's copy is read-only after `init`; `run` refuses to start if it differs from the hash in `state.json`.
There is no promotion key: promotion is always manual (section 10).

Planned cost and caps (D3). The figures in the right column are caps, not plans.

| Tier | Plan | `budget.run_usd` (hard cap) | What the difference is for |
|---|---|---|---|
| Full | about $1,260 | 1400 | Contingency for early-rejected rounds and drift re-runs |
| Pilot | about $525 | 600 | The same |

Pilot values (`06` WE8.1): `run.tier: pilot`, `noise.passes: 3`, `stop.max_full_passes: 3`,
`budget.run_usd: 600`, `budget.rounds_usd: 270`, `budget.stage_caps_usd.noise: 115`, `finalists.top_k: 1`,
`finalists.validation_passes: 1`, `budget.stage_caps_usd.validation_arm: 39`, `test.attempts: 2`,
`test.arms: [winner, base]`, `budget.stage_caps_usd.test_arm: 117`. The pilot's minimal validation is the best
flagged version and the base, 1 pass each (about $60, P1).

The complete configuration of the setup run (`evolve.py setup-check`, parts b1 and b2, and later part c; D1). Keys not shown keep
the values of the main run's configuration:

```yaml
run: { slug: setup, seed: 20261201, kind: setup, tier: full }
datasets: { evolve: setup-3 }                   # 3 EVOLVE tasks; no validation or test dataset is named
noise: { passes: 2 }                            # 2 one-pass calls, 6 trials
stop: { max_full_passes: 1, max_rounds: 1 }
budget: { run_usd: 60,                          # hard cap of parts b1 and b2 (part c: EA-9); raise-cap is refused in a setup run
          rounds_usd: 40,
          stage_caps_usd: { canary: 8, full: 8, sentinel: 8, parent_rerun: 8, confirm: 8, fresh: 0, noise: 12 } }
```

In the setup run no fresh pass is ever started (`fresh: 0`; state `fresh` is skipped), `finalists` and `test`
are refused, and at most one task of `setup-3` may be swapped (`05` section 5). Spend outside the protocol total
is therefore up to about $150: integration at most $75, setup check at most $60, and the 3-task canaries of the
three comparison rulebooks about $15 (`setup-check --part c`, EA-9; D1; this replaces the earlier figure of R21
and R25).

### 5.2 `state.json`

| Field | Type | Meaning |
|---|---|---|
| `run_id`, `created_at`, `config_sha256` | string | Identity |
| `phase` | `init`, `noise`, `rounds`, `finalists`, `test`, `closed` | Only moves forward |
| `kernel_sha256`, `lock_commit` | string | From `kernel.lock` at `init`. `init` exits 2 when `kernel.lock` does not exist (EA-39) |
| `guides_commit` | string | The git commit, recorded at `init`, from which `decorum/evolver/guides/` and `reference/` are exported into every workspace of this run (EA-43). Guides are frozen at `init`: a later guide fix does not reach this run. The value goes into `preregistration.md` (P10) |
| `harness_commit` | string | The commit of the main checkout at `init`; a change is a deviation (`05` XP-9) |
| `isolation_level` | `container`, `container_open_net`, `host_user` | The level measured by the probe at `init` (EA-48); recorded in `preregistration.md` (P10) |
| `dataset` | `{ name, hash, tasks[] }` | The EVOLVE split; the only dataset `archive.add_attempts` accepts |
| `next_candidate` | integer | Next archive number (EA-11) |
| `round` | integer | Rounds started |
| `current` | id or null | Candidate in progress |
| `flagged` | list of ids | Cache, rebuilt from `meta.json` (EA-15) |
| `full_passes_started` | integer | Stage 2 passes started (stop condition) |
| `sentinel_cursor` | `{ <parent id>: n }` | Rotation position in the fixed sentinel order (SENT-2) |
| `full_start` | null or `{ candidate, sentinel_treatment[], sentinel_always[] }` | The sentinel picks of the stage 2 in progress, written in one atomic write with `sentinel_cursor` and `full_passes_started` before the calls start (EA-45) |
| `fresh_pending` | list of ids | Flagged versions whose fresh pass did not complete and still have their one retry (EA-51) |
| `hold` | null or `{ reason, at, detail }` | `model_changed`, `noise_health`, `sentinel_drift` (EA-46). Cleared only by `evolve.py release-hold` |
| `holds_released` | list of `{ reason, at, detail, released_at, release_reason }` | History of holds |
| `models_baseline` | list of strings | The distinct model ids the provider returned in the first paid call of the run (EA-46) |
| `run_cap_usd` | number | The hard cap in force: `budget.run_usd` at `init`, later only raised by `evolve.py raise-cap` |
| `cap_raises` | list of `{ at, from_usd, to_usd, reason }` | One entry per `raise-cap` |
| `stop` | null or `{ reason, at }` | `budget`, `max_full_passes`, `max_rounds`, `stop_file`, `no_never_tasks` (SEL-6), `proposer_unavailable`, `noise_remedy` (the remedy of `05` XP-13: the noise run found fewer than 2 never-passed or fewer than 5 always-passed tasks, so no round starts and the base is the result) |

```json
{ "schema_version": 1, "run_id": "r1", "phase": "rounds", "kernel_sha256": "ab12...", "lock_commit": "9f3c...",
  "guides_commit": "51d0...", "harness_commit": "0c7e...", "isolation_level": "container",
  "dataset": { "name": "evolve-20", "hash": "8d02c6a1daca", "tasks": ["flipt-a1", "nodebb-b2"] },
  "next_candidate": 4, "round": 3, "current": "c003", "flagged": ["c000", "c002"], "full_passes_started": 2,
  "sentinel_cursor": { "c000": 11 },
  "full_start": { "candidate": "c003", "sentinel_treatment": ["flipt-a1", "nodebb-b2"],
                  "sentinel_always": ["vuls-c3", "ansible-d4", "gin-e5"] },
  "fresh_pending": [], "hold": null, "holds_released": [], "models_baseline": ["<model id>"],
  "run_cap_usd": 1400, "cap_raises": [], "stop": null, "config_sha256": "77aa..." }
```

### 5.3 `meta.json`

| Field | Type | Meaning |
|---|---|---|
| `id` | `cNNN` | Archive id |
| `version_name`, `version_sha256` | string | Folder name per E-5 and `hash version` (V-3) of the last snapshot |
| `parent`, `parent_version_name`, `parent_sha256` | string or null | Null for `c000` |
| `round`, `created_at`, `updated_at` | | |
| `stage` | section 4 state, or `done` | |
| `status` | `in_progress`, `flagged`, `rejected`, `void` | |
| `outcome` | null or the outcome string | Same as `decision.json` `outcome` |
| `selection` | `{ top, stalled[], exhausted[], reason }` | SEL record |
| `s_snapshot` | `{ never[], always[], flaky[], unknown[] }` | The parent's classes at SELECT (CLS-5), `never` in the pooled sense of CLS-6. Null for `c000` |
| `isolation_level` | `container`, `container_open_net`, `host_user` | The level the proposer session of this candidate actually ran at (EA-48). Null for `c000` |
| `proposer` | `{ model, session_id, timed_out, repaired, duration_sec, baseline_commit }` | `baseline_commit` is the one commit of the workspace repository, taken by the host before the session (EA-47) |
| `size` | `{ rule_files, rulebook_keys, changed_lines }` | Measured by G0.5 |
| `canary` | `{ preservation_task, preservation_fallback, tasks[], form, activation: { <task>: n } }` | `preservation_fallback` is true when the parent had no always-passed task (`03` section 10). `form` is `appearance` or `removal` (CP-5); `activation` holds the counts of G1.5 |
| `sentinel` | `{ treatment[], always[], scored, treatment_passes[], flips[], cumulative: { trials, passes }, trigger, drift_rerun }` | `flips` are failed always-sentinels; `treatment_passes` are treatment tasks the parent passed in its sentinel trial; `trigger` is null, `flips` or `rate` (G2.6) |
| `confirm` | `{ tasks[], skipped, retry_tasks[] }` | The tasks of the confirmation call, written before it starts; `skipped: true` when no call was bought; `retry_tasks` are the trials retried once (G3.3) |
| `fresh` | `{ state: none \| pending \| done \| failed \| skipped, tries }` | EA-51 |
| `costs` | `{ proposer, repair, canary, full, sentinel, parent_rerun, confirm, fresh, total }` | Sums of this candidate's spend entries |
| `promotion` | `{ state: none \| done, commit }` | Set by `evolve.py promote` (section 10) |

```json
{ "schema_version": 1, "id": "c003", "version_name": "v003-r1", "version_sha256": "c41d...", "parent": "c000",
  "parent_version_name": "v000-base", "parent_sha256": "02ee...", "round": 3, "stage": "done",
  "status": "rejected", "outcome": "rejected:below_parent_mean",
  "selection": { "top": "c000", "stalled": [], "exhausted": [], "reason": "top" },
  "s_snapshot": { "never": ["flipt-a1", "nodebb-b2"], "always": ["vuls-c3", "..."], "flaky": ["qute-h8"], "unknown": [] },
  "isolation_level": "container",
  "proposer": { "model": "<model id>", "session_id": "6f0e...", "timed_out": false, "repaired": true,
                "duration_sec": 1820, "baseline_commit": "7be1..." },
  "size": { "rule_files": 1, "rulebook_keys": 1, "changed_lines": 64 },
  "canary": { "preservation_task": "vuls-c3", "preservation_fallback": false,
              "tasks": ["flipt-a1", "nodebb-b2", "vuls-c3"], "form": "appearance",
              "activation": { "flipt-a1": 2, "nodebb-b2": 0 } },
  "sentinel": { "treatment": ["flipt-a1", "nodebb-b2"], "always": ["vuls-c3", "ansible-d4", "gin-e5"], "scored": 5,
                "treatment_passes": [], "flips": [], "cumulative": { "trials": 9, "passes": 9 }, "trigger": null,
                "drift_rerun": false },
  "confirm": { "tasks": [], "skipped": true, "retry_tasks": [] },
  "fresh": { "state": "none", "tries": 0 },
  "costs": { "proposer": 4.10, "repair": 0.90, "canary": 4.62, "full": 29.80, "sentinel": 7.10, "parent_rerun": 0,
             "confirm": 0, "fresh": 0, "total": 46.52 },
  "promotion": { "state": "none", "commit": null } }
```

### 5.4 `check_plan.json` (written by the proposer; validated by CP-1 to CP-7)

| Field | Type | Meaning |
|---|---|---|
| `treatment_tasks` | list of 2 distinct EVOLVE task ids (1 when the parent has only one never-passed task) | Tasks the change should fix |
| `expected.rule` | rule key | A rule this candidate changed |
| `expected.hook` | one of the 20 hooks (H-1 to H-20) | Where the decision is expected |
| `expected.effect` | appearance form: `refuse`, `defer`, `notify`, `route`. Removal form: `refuse`, `defer` | `allow` is not a permitted effect (P2) |
| `expected.min_count` | integer >= 1 | Appearance form only: the decision must occur at least this often on a treatment task, and the parent's count must be below it (CP-7) |
| `expected.max_count` | 0 | Removal form only: the decision must not occur, and the parent's count must be at least 1 (CP-7) |
| `rationale`, `expected_effect` | non-empty strings, at most 2,000 characters each | |

`expected` carries exactly one of `min_count` and `max_count`; which one it carries is the **form** of the plan
(`appearance` or `removal`). The canary's activation (G1.5), the qualifying fix (ACC-2) and the confirmation
(ACC-4) are all evaluated against that form (`03` section 3).

```json
{ "treatment_tasks": ["flipt-a1", "nodebb-b2"],
  "expected": { "rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1 },
  "rationale": "Both tasks closed with no test run and failed.", "expected_effect": "Closes are refused until tests ran." }
```

A removal plan: `"expected": { "rule": "manager.edits", "hook": "tool.call", "effect": "refuse", "max_count": 0 }`.

### 5.5 `decision.json`

| Field | Type | Meaning |
|---|---|---|
| `id`, `decided_at` | | |
| `outcome` | `flagged`, `rejected:<code>`, `void:<reason>` | Codes in `03` section 9 |
| `stage` | state in which the round ended | |
| `summary` | string | One sentence with the numbers that drove the outcome |
| `failed_checks` | list of `{ id, code, message }` | Stage 0 and stage 1 findings (all of them) |
| `parent` | `{ id, passes, mean, never[], always[], flaky[], unknown[] }` | The D-snapshot (CLS-5). `passes` and `mean` are the parent's score passes and score (SC-1, SC-2); `never` is pooled over the parent and its ancestors (CLS-6) |
| `full` | `{ scored[], passed[], total, parent_mean_on_scored, rule_invalid[], infra_invalid[] }` | Null before stage 2 |
| `conditions` | `{ c1..c4: { pass, ... } }` | ACC-1 to ACC-4; `pass` is true, false or null (not evaluated or unknown) |
| `fixes`, `qualifying_fixes`, `lost` | lists of task ids | ACC definitions |
| `late_losses` | list of task ids | Always-passed tasks unscored in the full pass that failed when re-run in the confirmation call (G3.2); they are also in `lost` |
| `confirm` | `{ <task>: "pass" \| "fail" \| "unscored" }` | After the one retry of G3.3 |
| `confirm_signature` | `{ <qualifying fix>: true \| false \| null }` | Whether the confirmation trial shows the expected decision signature (ACC-4); null when the trial is unscored |
| `sentinel` | copy of `meta.sentinel` | |

```json
{ "schema_version": 1, "id": "c004", "outcome": "flagged", "stage": "decide", "decided_at": "2026-12-12T09:10:00Z",
  "summary": "Total 15 >= parent mean 13.8; fix flipt-a1 (task.verify refuse x2) repeated with the signature; 1 loss, not repeated.",
  "failed_checks": [],
  "parent": { "id": "c000", "passes": 5, "mean": 13.8, "never": ["flipt-a1", "nodebb-b2"], "always": ["vuls-c3"],
              "flaky": ["qute-h8"], "unknown": [] },
  "full": { "scored": ["..."], "passed": ["..."], "total": 15, "parent_mean_on_scored": 13.8,
            "rule_invalid": [], "infra_invalid": [] },
  "conditions": { "c1": { "pass": true, "total": 15, "parent_mean": 13.8 },
                  "c2": { "pass": true, "qualifying_fixes": ["flipt-a1"] },
                  "c3": { "pass": true, "lost": ["vuls-c3"] },
                  "c4": { "pass": true, "fix_repeats": ["flipt-a1"], "loss_repeats": [] } },
  "fixes": ["flipt-a1"], "qualifying_fixes": ["flipt-a1"], "lost": ["vuls-c3"], "late_losses": [],
  "confirm": { "flipt-a1": "pass", "vuls-c3": "pass" }, "confirm_signature": { "flipt-a1": true },
  "sentinel": { "treatment": ["flipt-a1", "nodebb-b2"], "always": ["..."], "scored": 5, "treatment_passes": [],
                "flips": [], "cumulative": { "trials": 12, "passes": 12 }, "trigger": null, "drift_rerun": false } }
```

### 5.6 `attempt.json`

| Field | Type | Meaning |
|---|---|---|
| `candidate`, `task`, `attempt` | | `attempt` is N, counted per candidate and task in collection order |
| `stage` | `noise`, `canary`, `full`, `confirm`, `sentinel`, `fresh` | A drift re-run of the parent is `full` with `for_candidate` set |
| `for_candidate` | id or null | The child whose round caused a `sentinel` or drift re-run attempt |
| `sentinel_kind` | `treatment`, `always` or null | For stage `sentinel`: whether the task was one of the child's treatment tasks or a rotating always-passed task (SENT-2, SENT-3) |
| `pass` | true, false, null | Null when `validity` is `infra_invalid` |
| `valid`, `validity` | bool; `valid`, `rule_invalid`, `infra_invalid` | From `results.json` (E-16) |
| `scored` | bool | True unless `infra_invalid` (CLS-1) |
| `rule_errors`, `end_reason`, `infra_reason`, `infra_retries` | | From `results.json` (the source of `infra_reason` is fixed in `cli.md`, sync row 14) |
| `cost_usd`, `cost_source`, `duration_sec` | | `cost_source` is `results` or `estimate` (EA-24) |
| `version_sha256`, `kernel_sha256` | | Must equal the candidate's and the run's |
| `source` | `{ out, attempt_index, task, job }` | Idempotency key of EA-14: (`out`, `attempt_index`, `task`). `out` is the call's out folder relative to the run folder; `attempt_index` is the index of this task's attempt inside that call (1 in every call of the noise run and the rounds, which all use `--attempts 1`); `task` is the task id; `job` is the job name, for people |

```json
{ "schema_version": 1, "candidate": "c004", "task": "flipt-a1", "attempt": 2, "stage": "full",
  "for_candidate": null, "sentinel_kind": null, "pass": true, "valid": true, "validity": "valid", "scored": true,
  "rule_errors": 0, "end_reason": "manager_done", "infra_reason": null, "infra_retries": 0, "cost_usd": 1.42,
  "cost_source": "results", "duration_sec": 912, "version_sha256": "c41d...", "kernel_sha256": "ab12...",
  "source": { "out": "host/c004/eval/full-1", "attempt_index": 1, "task": "flipt-a1", "job": "<job name>" } }
```

### 5.7 `spend.json`

| Field | Type | Meaning |
|---|---|---|
| `caps` | `{ run_usd, rounds_usd }` | `run_usd` is `state.run_cap_usd` (so a `raise-cap` shows here); `rounds_usd` is copied from the configuration |
| `reserved_final_usd` | number | The money kept for VALIDATION and TEST while the phase is `noise` or `rounds` (EA-50) |
| `total_usd`, `by_bucket` | number; `{ <bucket>: usd }` | Always recomputed from `entries` |
| `entries[]` | `{ id, at, bucket, candidate, usd, source, trials, estimated_trials, ref }` | One per charge; a later entry with the same `id` replaces the earlier one |

Buckets: `noise`, `proposer`, `repair`, `canary`, `full`, `sentinel`, `parent_rerun`, `confirm`, `fresh`,
`validation`, `test`. `source` is `cli`, `tokens`, `results` or `estimate`. Entry ids are
`<candidate>:<bucket>:<n>` (for example `c004:full:1`; the noise calls are `c000:noise:1` to `c000:noise:5`). A VALIDATION call is `<finalist>:validation:1`; a TEST arm has no candidate id, so its entry uses the
arm name in the `candidate` field (`winner:test:1`, `c-hand:test:1`).

```json
{ "schema_version": 1, "caps": { "run_usd": 1400, "rounds_usd": 530 }, "reserved_final_usd": 720.0,
  "total_usd": 196.52,
  "by_bucket": { "noise": 150.0, "proposer": 4.10, "repair": 0.90, "canary": 4.62, "full": 29.80, "sentinel": 7.10 },
  "entries": [ { "id": "c003:full:1", "at": "2026-12-11T14:02:11Z", "bucket": "full", "candidate": "c003",
                 "usd": 29.80, "source": "results", "trials": 20, "estimated_trials": 0,
                 "ref": "host/c003/eval/full-1/results.json" } ] }
```

### 5.8 `history.md`

A Markdown table rebuilt from the attempt files after every state that collects attempts. One header, then one
row per attempt, sorted by candidate, task, attempt number. Same input, same bytes.

```
| candidate | version | parent | task | attempt | stage | result | cost_usd | sec | end_reason |
|---|---|---|---|---|---|---|---|---|---|
| c000 | v000-base | - | flipt-a1 | 1 | noise | FAIL | 1.38 | 880 | manager_done |
| c004 | v004-r1 | c000 | flipt-a1 | 2 | full | PASS | 1.42 | 912 | manager_done |
```

`result` is `PASS`, `FAIL`, `RULE_ERROR` (`rule_invalid`, counted as a fail) or `INFRA` (`infra_invalid`, not
scored). Cost has two decimals.

### 5.9 `tasks/index.md`

One row per EVOLVE task, sorted by task id, rebuilt at RECORD and after each collection.

| Column | Content |
|---|---|
| `task` | Task id (also the folder name) |
| `class` | This version's class: `always`, `never`, `flaky`, `unknown` (CLS-2), with `never` in the pooled sense of CLS-6 (no pass by this version or any ancestor) |
| `parent_class` | The parent's class at the S-snapshot (`meta.s_snapshot`); `-` for `c000` |
| `attempts` | Scored attempts / all attempts |
| `passed` | Passes among scored attempts |
| `results` | One token per attempt in order, `<stage letter><P\|F\|E\|I>`; stage letters `n c f k s r` (noise, canary, full, confirm, sentinel, fresh) |
| `cost_usd` | Sum over attempts |
| `end_reasons` | One per attempt, in order |
| `role` | `treatment`, `preservation`, `fix`, `lost`, or empty |

```
| flipt-a1 | unknown | never | 3/3 | 2 | cF fP kP | 4.21 | manager_done, manager_done, manager_done | treatment, fix |
```

### 5.10 `task_classes.json` (the noise run)

Written once when the noise run completes; never updated. It is the frozen record for the report and for phase 1's
baseline, and it carries every statistic of `05` XP-12. Live classes are always recomputed from attempts (CLS-3).

| Field | Meaning |
|---|---|
| `version`, `version_sha256`, `kernel_sha256`, `dataset` | What was measured |
| `passes`, `totals[]`, `mean`, `sd` | Number of passes, total per pass, their mean and their standard deviation (sample, n - 1) |
| `tasks { <task>: { class, scored, passed, pattern } }` | `pattern` has one character per pass: `1`, `0`, `E` (rule error), `-` (not scored) |
| `counts { always, never, flaky, unknown }` | |
| `flipped` | Number of tasks whose pattern holds both a `1` and a `0` or `E` |
| `validity { valid, rule_invalid, infra_invalid }` | Trial counts over all passes; `infra_rate_per_pass[]` is the share of `infra_invalid` trials (after the one retry) in each pass |
| `cost_usd { total, per_trial_mean, per_trial_max }`, `duration_sec { per_trial_mean, per_trial_max }` | Over all trials; the per-trial values themselves are in the attempt files |
| `end_reasons { <reason>: n }` | Over all trials |
| `rule_decisions { <rule>: { <hook>: { <effect>: n } } }` | Sums of `summary.json` `rules.<key>.by_hook` over all traced trials (refuse, defer, notify, route) |
| `health { checks[], passed }` | One `{ check, value, threshold, pass }` per row of `05` XP-13. `passed: false` sets `state.hold` with reason `noise_health` (EA-46) |

```json
{ "schema_version": 1, "version": "v000-base", "dataset": "evolve-20@8d02c6a1daca", "passes": 5,
  "totals": [14, 13, 15, 14, 13], "mean": 13.8, "sd": 0.84,
  "tasks": { "flipt-a1": { "class": "never", "scored": 5, "passed": 0, "pattern": "00000" },
             "qute-h8": { "class": "flaky", "scored": 4, "passed": 3, "pattern": "11-01" } },
  "counts": { "always": 11, "never": 4, "flaky": 5, "unknown": 0 }, "flipped": 5,
  "validity": { "valid": 99, "rule_invalid": 0, "infra_invalid": 1 }, "infra_rate_per_pass": [0, 0, 0.05, 0, 0],
  "cost_usd": { "total": 150.0, "per_trial_mean": 1.5, "per_trial_max": 2.9 },
  "duration_sec": { "per_trial_mean": 900, "per_trial_max": 1790 },
  "end_reasons": { "manager_done": 96, "limit_stop": 3, "infra": 1 },
  "rule_decisions": { "manager.edits": { "tool.call": { "refuse": 41 } } },
  "health": { "checks": [ { "check": "never_tasks", "value": 4, "threshold": 2, "pass": true } ], "passed": true } }
```

### 5.11 `result-N.json` (one proposer session)

`host/<cNNN>/proposer/result-1.json` is the marker of state `propose`; `result-2.json` of state `repair`. Each
is the last file its state writes (EA-45).

| Field | Type | Meaning |
|---|---|---|
| `session_id` | string | Chosen by the host and passed to the CLI (Claude Code), or chosen by the CLI and read from its first event (Codex, `thread.started`) (EP-39) |
| `model` | string | `proposer.model` |
| `started_at`, `ended_at`, `duration_sec` | | |
| `exit_code` | integer or null | Null when the process group was killed |
| `timed_out`, `launch_failed` | bool | EA-32 g, h |
| `isolation_level` | `container`, `container_open_net`, `host_user` | The level this session ran at (EA-48) |
| `cost_usd`, `cost_source` | number; `cli`, `tokens`, `estimate` | EA-23; never 0 |
| `log` | path | `session-N.jsonl`, relative to the run folder |

```json
{ "schema_version": 1, "session_id": "6f0e...", "model": "<model id>", "started_at": "2026-12-11T10:00:00Z",
  "ended_at": "2026-12-11T10:30:20Z", "duration_sec": 1820, "exit_code": 0, "timed_out": false,
  "launch_failed": false, "isolation_level": "container", "cost_usd": 4.10, "cost_source": "cli",
  "log": "host/c003/proposer/session-1.jsonl" }
```

### 5.12 `evidence-digest.json`

Written before a session and compared after it (EA-32 e).

| Field | Meaning |
|---|---|
| `files[]` | `{ path, size, mtime_ns }` for every file under the workspace's `evidence/` folder (copies; hard links where the file system allows, EA-47), sorted by path; `path` is relative to `evidence/` |
| `sha256` | SHA-256 of the canonical JSON of `files` |

### 5.13 `splits/splits.lock.json`

Written once by `make_splits.py` (`05` XP-5). It is git-ignored with the rest of `splits/`; its three content
hashes are copied into `preregistration.md`.

| Field | Meaning |
|---|---|
| `dataset_revision`, `seed_string`, `script_commit`, `created_at` | What built the splits. The draw follows `05` XP-4: whole repository assignments, then tasks, are ordered by SHA-256 of the fixed `seed_string` and the candidate; the string is recorded in `preregistration.md` (D12, P10) |
| `repositories { <repo>: { split, language, tasks } }` | The repository assignment; `tasks` is a count |
| `splits { evolve, validation, test: { name, hash, tasks } }` | Dataset slug in `name` (the split file's stem, not the human name), the 12-character content hash, task count; the ref is `<name>@<hash>` (`contracts/layouts.md` section 6.2) |
| `exclusions[]` | `{ what, from, reason, count }`, one per row of XP-3 |

### 5.14 `finalists/plan.json`

Written by `evolve.py finalists` and frozen before the first TEST trial; only its `test` block is updated later.

| Field | Type | Meaning |
|---|---|---|
| `tier` | `full`, `pilot` | `run.tier` |
| `finalists` | list of ids | XP-16; empty when VALIDATION was not run. In the pilot: the best flagged version and the base (P1) |
| `winner`, `winner_is_base` | id; bool | XP-18, XP-19. When the base wins VALIDATION, no evolved version goes to TEST (P3) |
| `describe_rules` | list of rule keys | The evolved delta: rule keys whose `rules/<key>.ts` is added or differs between the winner and `c000` (XP-36). Empty when the base won |
| `arms[]` | `{ name, version, version_sha256, mode, rule_modes, attempts, concurrency, cap_usd, out }` | One per arm, in the seeded start order. `rule_modes` is a map from rule key (or `all`) to mode, for example `{ "all": "enforce" }`; each entry becomes one `--rule-mode <key>=<mode>` flag (E-15, sync row 18). `attempts` is the attempts per task |
| `kernel_sha256`, `harness_commit`, `seed` | | What every arm must share (XP-27) |
| `test` | `{ started_at, completed_at }` | Both null until `evolve.py test`; a set `completed_at` refuses another test |

```json
{ "schema_version": 1, "tier": "full", "finalists": ["c004", "c002", "c000"], "winner": "c004",
  "winner_is_base": false, "describe_rules": ["task.verify"],
  "arms": [ { "name": "winner-describe", "version": "candidates/c004/version", "version_sha256": "c41d...",
              "mode": "forum", "rule_modes": { "task.verify": "describe_only" }, "attempts": 3, "concurrency": 1,
              "cap_usd": 175.5, "out": "finalists/test/winner-describe" } ],
  "kernel_sha256": "ab12...", "harness_commit": "0c7e...", "seed": 20261201,
  "test": { "started_at": null, "completed_at": null } }
```

### 5.15 `finalists/validation.json`

| Field | Meaning |
|---|---|
| `dataset` | `validation-20@<hash>` |
| `finalists { <id>: { version_sha256, evolve_score, totals[], scored, score } }` | `totals` has one entry per pass; `score` is the validation score of XP-18 |
| `winner`, `winner_is_base` | As in `plan.json` |

### 5.16 `host/fingerprints.jsonl`

One JSON object per `evaluate.sh` call, appended by `backend.py` when the call ends (D11; `05` section 14).
Calls on `faux` and `fake` write a line too, so the tests can drive it.

| Field | Meaning |
|---|---|
| `out`, `bucket`, `candidate` | The call (out folder relative to the run folder), its spend bucket, the candidate or arm |
| `backend`, `started_at`, `ended_at` | |
| `models_requested`, `thinking_levels`, `models_returned[]` | The model ids and thinking levels asked for (from `results.json`, sync row 14), and the distinct ids the provider returned in the session files |
| `model_changed` | True when `models_returned` holds an id it should not: one outside `state.models_baseline`, or (when the call's requested ids are in the baseline's form) one outside the requested ids. Returned ids within both are no change, also when a requested model never answered. It sets `state.hold` with reason `model_changed` (EA-46). `backend.models_changed` is the one rule; the hold and the per-pass report of `05` section 14 use it too |
| `harness_commit`, `kernel_sha256` | |

---

## 6. Backend interface

The host uses three phase 1 commands, with the flags frozen at MC (`contracts/cli.md`; E-5, E-6, E-15, E-16).
`backend.py` starts each in its own process group, sends stdout and stderr to `stdout.log` in the out folder,
and returns the exit code. It never raises on a non-zero exit.

### 6.1 `new_version.sh` (state `propose`)

```
cd <ws>/repo && decorum/evolver/new_version.sh <parent version name> <child version name> --dest <ws>/repo/decorum/versions
```

Run by the host, on the host, inside the exported copy and before its baseline commit (EA-47). Timeout 60 s.
Exit codes (sync row 14): 0 ok, 1 usage, 2 failure. Any non-zero exit: `void:workspace_failed`, and the run stops
with exit 2 (a host fault).

### 6.2 `check.sh`

There are two invocations. Both never pass `--real-smoke`.

By the proposer, inside the workspace (allowed, never required):

```
repo/decorum/evolver/check.sh repo/decorum/versions/<child> --out out/check --workspace
```

By the host (state `stage0`, step G0.6), in full, on its own copy:

```
DECORUM_NODE_MODULES=<main checkout>/decorum/kernel/node_modules TMPDIR=<run>/host/<cNNN>/stage0/try-<n>/tmp \
<main checkout>/decorum/evolver/check.sh <run>/host/<cNNN>/stage0/try-<n>/<version_name> --out <run>/host/<cNNN>/stage0/try-<n>
```

- **EA-54 The gate in a workspace and on the host (D2).** The workspace is an exported copy with no project
  history, so `check.sh --workspace` behaves as follows (defined in `contracts/cli.md` and phase 1 `07` E-6,
  with tests there): step 2 recomputes the hash over the hash-locked paths and compares it with `kernel.lock`,
  which needs no git history, and does not compare `lock_kernel.sh` and `generate.sh`, which are absent there;
  step 3 writes two check-result records: `frozen_content` still runs, and `outside_change` (changes outside the
  version folder) is recorded with status `skip` and code `workspace`, because the host's diff guard (`03` G0.2)
  enforces it. `check.sh` writes only to `--out` and
  `$TMPDIR` and takes no git locks (sync row 6), so it runs in a tree that is otherwise read-only. The
  proposer's own gate run decides nothing. For G0.6 the host copies the snapshot of the child to
  `host/<cNNN>/stage0/try-<n>/<version_name>/`, with the parent's version folder beside it, and runs the main
  checkout's `check.sh` on that copy without `--workspace`: all steps, with step 3 as amended by sync row 7
  (only uncommitted changes outside the version folder; committed changes to hash-locked paths are step 2's
  job). `cli.md` must therefore accept a version folder that is not under `decorum/versions/`, as it already
  does for `evaluate.sh`.

Timeout `stage0.gate_timeout_sec`. Exit 0: pass. Exit 1: fail; findings are read from `check-result.json`,
whose records have an open string `step` and a `status` of `pass`, `fail` or `skip` (sync row 13). Exit 2: run
once more; again 2 stops the run with exit 2. Timeout: finding `gate_timeout`.

### 6.3 `evaluate.sh`

Common flags on every call: `--mode forum --rule-mode all=enforce --backend <backend> --retry-infra 1
--no-manifest-write --max-cost-usd <x> --out <run>/host/<cNNN>/eval/<stage>-<n>` (a row below that names its own
`--out` uses that one instead; `--out` is given once), where `<x>` is the smaller of
the stage cap and the money left (EA-26). `--rule-mode` takes the per-rule form of phase 1 K-7a and E-15:
`all=enforce` (the default), `all=describe_only`, or `<rule-key>=describe_only`, repeated; the launcher passes
the rule mode through (sync row 1). Every call of the noise run and the rounds uses `all=enforce`; only the
test's describe arm uses another value (section 6.6). The host never passes `--allow-unlocked` (EA-39). `<V>` is
`<run>/candidates/<cNNN>/version`, `<P>` the same path for the parent, `<D>` the path of the EVOLVE dataset
file, `decorum/evolver/splits/<datasets.evolve>` (a dataset argument is always a file path, sync row 14).
`--attempts N` means N attempts per task; every call below uses 1.

| State | Call |
|---|---|
| noise, pass `n` (once for each `n` from 1 to `noise.passes`) | `evaluate.sh <run>/candidates/c000/version <D> --attempts 1 --concurrency <full> --abort-after-invalid 3 --out <run>/host/c000/eval/noise-<n>` |
| `canary` | `evaluate.sh <V> <D> --tasks <t1>,<t2>,<p> --attempts 1 --concurrency <small>` |
| `full` (a) | `evaluate.sh <V> <D> --attempts 1 --concurrency <full> --abort-after-invalid 3` |
| `full` (b) | `evaluate.sh <P> <D> --tasks <t1>,<t2>,<s1>,<s2>,<s3> --attempts 1 --concurrency <sentinel>` (the 2 treatment tasks and 3 always-passed tasks, SENT-2, SENT-3) |
| `parent_rerun` | `evaluate.sh <P> <D> --attempts 1 --concurrency <full> --abort-after-invalid 3` |
| `confirm` | `evaluate.sh <V> <D> --tasks <qualifying fixes, lost tasks, unscored always-passed tasks> --attempts 1 --concurrency <small>`; then, only if a trial is still unscored, one retry call `--tasks <those tasks>` with `--out .../confirm-2` (G3.3) |
| `fresh` | `evaluate.sh <V> <D> --attempts 1 --concurrency <full> --abort-after-invalid 3` |
| any, after a crash or timeout | the same call plus `--resume` |
| pre-flight at `init` | `evaluate.sh <run>/candidates/c000/version <D> --dry-run` and the common flags (EA-53) |

- **EA-49 The noise run is `noise.passes` separate calls (D6).** Each call is one pass (`--attempts 1`) with its
  own out folder, its own spend entry (`c000:noise:<n>`), its own `--resume` and its own
  `--abort-after-invalid 3`. The calls run one after another inside one host lock window. Collection stores the
  attempts of call `n` with stage `noise`; pass `n` of `task_classes.json` is call `n`. `--max-cost-usd` of a
  call is the smallest of `stage_caps_usd.full`, the remainder of `stage_caps_usd.noise` and the money left.
  Start conditions are in EA-9 (sync row 5). After the last pass the host writes `task_classes.json` and its
  `health` block; a failed check sets the hold `noise_health` (EA-46).
- **EA-53 Dry-run pre-flight (sync row 12).** `evolve.py init` calls `evaluate.sh ... --dry-run` once: it
  validates the arguments, the dataset file, the backend and the kernel hash against `kernel.lock`, prints the
  planned trials and starts none. A non-zero exit makes `init` exit 2. A dry run costs nothing, takes no host
  lock and writes no fingerprint line.
- **EA-16 Timeout** of a call: `ceil(trials * (1 + retry_infra) / concurrency) * (wall_clock_sec +
  trial_margin_sec)`, with `wall_clock_sec` from the version's rulebook `limits`. On timeout the host sends
  SIGTERM to the process group, SIGKILL after 30 s, and treats the call as a crash.
- **EA-17 Exit codes.**

  | Exit | `results.json` | Host action |
  |---|---|---|
  | 0 | `complete: true` | Validate against `results.schema.json`; check `version_sha256` and `kernel_sha256`; collect |
  | 3 | `stopped: "too_many_invalid"` | Collect what finished; the gate decides (G2.4). In a noise call: collect, do not start the next pass, set the hold `noise_health` and exit 4. In `fresh`: the fresh pass is pending (EA-51) |
  | 3 | `stopped: "max_cost"` | Collect; `void:budget`; stop the run (exit 3). In a noise call: collect and stop the run with `stop.reason: budget` (no candidate is void). In `fresh`: collect; the version stays flagged and is scored on what it has; the run stops with `stop.reason: budget` (EA-51) |
  | 2 | any | Stop the run with exit 2; the candidate stays `in_progress` for a later resume. In a noise call the pass stays incomplete and is resumed |
  | 1 or timeout | any | One `--resume` call. The resume is counted by exits, persisted in `host/<cNNN>/eval/<stage>-<n>.exits.json`: it is used up only when a run exits with a failure, so a host kill during a run re-issues the same run and a killed and restarted state reaches the decision of an uninterrupted one. If that also fails: the call is **infra-broken** (the gate maps it to a void outcome). An infra-broken noise call stops `noise` with exit 1 and is resumed by the next `evolve.py noise`; an infra-broken fresh call makes the fresh pass pending (EA-51) |

  A `results.json` that is missing, fails the schema, or names a different version or kernel hash is handled as
  exit 1. A `results.json` with `unlocked: true` is never collected: it stops the run with exit 2 (EA-39).
- **EA-18** While a call runs, the host reads `results.json` every 60 s and rewrites the call's spend entry, so a
  crash of the host loses no recorded cost.
- **EA-19** `collect` writes one attempt folder per trial, valid or not, through `digest.write_attempt`, in the
  order of the call's attempt index, then task id. When a call ends, `backend.py` appends its line to
  `host/fingerprints.jsonl` (section 5.16).
- **EA-39 Kernel-hash check and unlocked results (R19).** With a backend other than `faux`, `evaluate.sh`
  refuses to start (exit 2) when `hash kernel` differs from `kernel.lock`. Before `kernel.lock` exists (the
  integration at `phase1-m4`, step E6) it runs only with `--allow-unlocked`, and `results.json` then carries
  `unlocked: true`. Unlocked results are never used for the noise run, the rounds, the finalists or the test:
  `evolve.py init` exits 2 when `kernel.lock` is missing, the host never passes `--allow-unlocked`, and
  `archive.add_attempts` and `finalists.py` refuse a `results.json` whose `unlocked` is true. Only the paid
  integration tests of E6 pass the flag (`07` Q-E6-3 to Q-E6-5).

### 6.4 The `faux` backend of `evaluate.sh`

`backend: faux` runs the real command line with `--backend faux` (E-15a): fixture replay before phase 1 M4, the
kernel's scripted trial afterwards (the switch is work item WE6.2; phase 1 W4.18 provides the scripted trial). Rewards and infra marks come from the file named by `DECORUM_FAUX_REWARDS`.
The rewards file is keyed by version hash, then task, and an entry may carry an optional activation override
(rule, hook, effect, count) that is written into the trial's `summary.json`, so scripted outcomes can drive the
gates (D9).
It costs nothing, takes no host lock, and its zero trial cost is recorded as `cost_source: results` with
`usd: 0` (the only case where 0 is legal, EA-24).

### 6.5 The fake backend and fake proposer (`loop/fake/`)

`FakeBackend` implements `Backend` inside the host process, with no subprocess, Docker or model. It exists from
E1, before `evaluate.sh` does, and drives the loop tests and the acceptance simulation. It is the only fake
backend: there is no second, lighter implementation for the simulation (D12). Per trial it copies a WC.6
fixture trial folder, patches `summary.json` (`validity`, `rule_errors`, `rules.<key>.by_hook`), and writes a
`results.json` that validates against the frozen schema, one trial at a time. It appends fingerprint lines like
the real backend. With `proposer.kind: fake` no container is started and `isolation_level` is recorded as the
configured value.

A scenario file (`fake/scenarios/*.yaml`) sets, per version name or hash and per task:

| Knob | Effect |
|---|---|
| `p_pass` or `rewards: [1, 0, ...]` | Pass probability (seeded by scenario seed, version, task, attempt index) or a fixed list per attempt |
| `activation: { rule, hook, effect, count }` | Count written into `summary.json`; settable per version, task and attempt, so the parent's counts (CP-7) and a confirmation trial without the signature (ACC-4) can be scripted |
| `models_returned: [[call index, [ids]]]` | Model ids written to the fingerprint line of a call (tests the hold `model_changed`, EA-46) |
| `rule_error_on: [[task, attempt]]` | Trial is `rule_invalid` |
| `infra_error_on: [[task, attempt, times]]` | Trial is `infra_invalid` for the first `times` runs (tests `--retry-infra`) |
| `cost_usd`, `zero_cost_on` | Cost per trial; trials reporting 0 or null (tests EA-24) |
| `crash_after_trials: n`, `exit_code` | Stop with the exit code, leaving `complete: false` (tests `--resume`) |
| `hang_sec` | Sleep, to test timeouts and process-group kill |
| `stop: max_cost` | Honour `--max-cost-usd` and exit 3 |
| `bad_results: missing \| invalid_schema \| wrong_hash` | Tests EA-17 |
| `check: { exit, findings[] }`, `new_version: { exit }` | Results of the gate and version commands; the fake gate records whether `--workspace` was passed |
| `kill_host_at: <state>` | Raises in the host at that state (tests EA-14) |

`FakeProposer` applies a named patch from the scenario to the child folder and writes `out/proposal.md` and
`out/check_plan.json`. The six patches (`good`, `null`, `broken`, `non_activating`, `oversize`, `leaking`) are
folders under `fake/patches/` and are defined in `04` section 13. Knobs: `no_change`, `oversize`, `leak` (these
three select the patches `null`, `oversize` and `leaking`), `bad_plan`, `missing_heading`, `touch_outside`,
`modify_evidence`, `fail_then_repair`, `timeout`, `no_cost_field`, `launch_failure`.

### 6.6 Validation and test calls (`finalists.py`)

The protocol is `05` sections 8 and 9; the per-arm command lines are those of `05` XP-22 and are not repeated
here. This section fixes the keys, caps and files those calls use.

| Item | VALIDATION (`evolve.py finalists`) | TEST (`evolve.py test`) |
|---|---|---|
| Versions | The finalists of XP-16, by their archived `candidates/<cNNN>/version` path. Pilot: the best flagged version and the base (P1) | The arms of `finalists/plan.json` |
| Dataset | The `datasets.validation` file | The `datasets.test` file |
| `--attempts` | `finalists.validation_passes` (2; pilot 1) | `test.attempts` (3; pilot 2); optional arms 1 |
| `--rule-mode` | `all=enforce` | One flag per entry of the arm's `rule_modes` map: `all=enforce`; the describe arm: `<rule-key>=describe_only` for each key of `plan.describe_rules`, or `all=describe_only` when the base won (XP-19, XP-36) |
| `--concurrency` | `floor(eval.concurrency_total / calls started)`, at least 1 (EA-52) | The same |
| `--max-cost-usd` | Per-arm cap (EA-41) with arm cap `stage_caps_usd.validation_arm` | Per-arm cap (EA-41) with arm cap `stage_caps_usd.test_arm` x attempts / `test.attempts` |
| Other flags | `--mode forum --backend <backend> --retry-infra 1 --no-manifest-write`; no `--tasks`, no `--abort-after-invalid` | The same; `--mode single` for the optional `single` arm |
| `--out` | `<run>/finalists/validation/<cNNN>` | `<run>/finalists/test/<arm>` |
| Spend bucket | `validation` | `test` |
| Window | One host lock; all calls started within 60 s (EA-28) | One host lock; all arms started within 60 s in the seeded order (XP-21) |

The stage caps are 1.3 times the planned cost at $1.50 a trial: a finalist is 2 x 20 trials ($60, cap $78; in
the pilot 1 x 20 trials, $30, cap $39); a main test arm is 3 x 30 trials ($135, cap $175.50); a pilot arm is
2 x 30 trials ($90, cap $117).

- **EA-40** `finalists` and `test` refuse to start while `state.phase` is `init`, `noise` or `rounds` with no
  `state.stop`, while a hold is set (EA-46), and in a run with `run.kind: setup`. Results are written only under
  `finalists/`; nothing of them is ever copied under `candidates/` (section 12).
- **EA-41** Admission (EA-22) for these two states uses the planned trials of all calls of the window times
  `eval.fallback_trial_cost_usd` as the reserve: 40 trials ($60) per finalist (pilot 20 trials, $30), 90 trials
  ($135) per main arm (pilot 60 trials, $90), 30 trials ($45) per optional arm. If the money left is below the
  reserve the command stops with exit 3 and starts no call; the owner decides (XP-23) and may use
  `evolve.py raise-cap`. **Per-arm cap (D3):** the `--max-cost-usd` of an arm is
  `min(arm cap, left / arms remaining)`, where `left` is the money left less the caps already granted in this
  window and `arms remaining` counts the arms not yet started, so no arm can spend another arm's money. During VALIDATION `left` excludes the TEST share of `reserved_final_usd` (EA-50).
- **EA-42** Before each call `finalists.py` checks the kernel hash (EA-13) and that `hash version` of every
  version it runs equals the hash in `plan.json` (XP-27). A crash or timeout is followed by the same call with
  `--resume` (EA-17).

---

## 7. Cost accounting and caps

- **EA-20 One ledger.** Every charge is an entry in `spend.json`, written when the cost is known and before the
  state's marker. Totals are recomputed from entries; replacing an entry by id cannot double count.
- **EA-21 Caps.** `state.run_cap_usd` (`budget.run_usd` at `init`: 1,400 for the full protocol, whose plan is
  about $1,260; 600 for the pilot, whose plan is about $525) bounds the sum of all buckets, `validation` and
  `test` included; `budget.rounds_usd` bounds `proposer` to `fresh`. Each paid call also gets
  `--max-cost-usd`. Integration and setup-check spend is outside the cap of the main run: the setup check has
  its own run folder and ledger with a hard cap of $60 (EA-9, section 5.1), and the paid integration tests
  write their own reports (`07` section 2). Outside-protocol spend is up to about $150 (integration at most
  $75, setup at most $60, comparison canaries about $15; D1).
- **EA-22 Admission (D1).** Every reserve is a number of planned trials times `eval.fallback_trial_cost_usd`
  (1.50); there are no fixed-dollar reserves. Before a round, the money left for rounds (EA-26) must be at
  least the **round reserve**: `proposer.fallback_cost_usd` plus the planned trials of one round up to its
  decision (canary 3, full pass 20, sentinels 5, confirmation 3: 31 trials) times 1.50, that is $56.50 with the
  defaults. Otherwise the run stops (`stop.reason: budget`, exit 3). Before each paid state: the money left
  must be at least that state's reserve, otherwise the candidate is `void:budget` and the run stops.

  | State | Planned trials | Reserve (must be available) | `--max-cost-usd` |
  |---|---|---|---|
  | `propose`, `repair` | none | `proposer.fallback_cost_usd` (10) | none; the timeout bounds it |
  | noise, per call | 20 | 30 | min(45, remainder of the noise cap, left) (EA-49) |
  | `canary` | 3 (2 with one treatment task) | 4.50 | min(8, left) |
  | `full` + sentinels | 20 + 5 | 30 + 7.50 | min(45, left) and min(12, left after the full-pass cap) |
  | `parent_rerun` | 20 | 30 | min(45, left) |
  | `confirm` | the tasks in `meta.confirm.tasks` (at most 6); a retry call: its tasks | 1.50 each (at most 9) | min(12, left) |
  | `fresh` | 20 | 30 | min(45, left) |
  | validation (per finalist) | 40 (pilot 20) | 60 (pilot 30) | per-arm cap with arm cap 78 (pilot 39) (section 6.6, EA-41) |
  | test (per arm) | 90 (pilot 60; optional arm 30) | 135 (pilot 90; optional arm 45) | per-arm cap with arm cap 175.50 (pilot 117; optional arm 58.50) |

  A flagged candidate whose fresh pass is not admitted stays flagged and is scored on what it has; the run
  stops with `stop.reason: budget` (EA-51).
- **EA-50 Money for the finalists and the test is reserved before the rounds (D3).** At `init` the host
  computes `reserved_final_usd` = 1.50 x (planned VALIDATION trials + planned TEST trials), from the
  configuration and the split sizes: full protocol (3 finalists x 2 passes x 20 tasks + 4 arms x 3 attempts x
  30 tasks) x 1.50 = $720; pilot (2 x 1 x 20 + 2 x 2 x 30) x 1.50 = $240; optional arms add 30 trials each. It
  is stored in `spend.json`. While `state.phase` is `noise` or `rounds`, a noise call, a round or a paid state
  of a round is admitted only if `(left - reserved_final_usd) >=` its reserve, where `left` is
  `state.run_cap_usd` minus the ledger total. When the phase becomes `finalists` the VALIDATION share is
  released to the validation calls, and when it becomes `test` the rest is released.
  `evolve.py raise-cap --usd X --reason "..."` raises `state.run_cap_usd` and is logged in `state.cap_raises`
  and `evolve.log`; it is the only way the cap changes, and a setup run refuses it. A raise cannot be undone, so
  it refuses a cap above 10 x `budget.run_usd` (a larger cap needs a new run).
- **EA-51 Fresh pass pending (D4).** `state.fresh_pending` lists flagged versions whose fresh pass did not
  complete. A fresh call that is infra-broken or stops with `too_many_invalid` sets `meta.fresh.state` to
  `pending` and adds the id; the round goes on to RECORD. Before the next SELECT, and before the run stops for
  any reason other than `budget` or the operator's `STOP` file (so the finalists are not scored provisionally
  for want of a retry), the host retries each pending fresh pass once (the same call with `--resume`). A complete retry sets `done`; a second failure sets `failed`,
  removes the id, and the pass is not tried again. A fresh pass that is not admitted, or that stops with exit 3
  `max_cost`, leaves the version flagged and pending, scored on what it has (`03` SC-2), and stops the run with
  `stop.reason: budget`; its retry is still available if the cap is raised. A pending or failed fresh pass
  never removes the flag.
- **EA-23 Proposer cost**, per session (first and repair are separate entries), in this order:
  1. `cli`: the cost field of the last `result` event in the stream log (`total_cost_usd`), if present and > 0.
  2. `tokens`: the sum of token usage over the log's assistant events, priced with `proposer.prices`. A model
     missing from the table makes this step fail; it is never priced at 0.
  3. `estimate`: `proposer.fallback_cost_usd`. Used when both steps fail, including a timed-out or interrupted
     session with no usable log. Logged at level `warning`.

  Amended with owner decision O-6 (1 December 2026), raise-only: the charge is the largest of every `result`'s
  `total_cost_usd` and the priced usage (Claude Code: each message at its largest usage; Codex: its turns and, live,
  the cumulative `token_count` records of its rollouts under `$CODEX_HOME/sessions/`, whose reading never falls); a
  model missing from the table is priced at the table's highest prices and makes the fallback a floor. A session
  that did not finish cleanly (a timeout, a kill, the cost cap, a crash, a void; any output line holding an event
  that is not a clean line of its own) is charged at least the fallback and its reading plus one request in flight
  (10 seconds of `proposer.max_usd_per_min`); when its usage cannot be read (a garbled line, or for Codex a rollout
  that is missing, shrinks, holds a garbled line or shows no usage after 2 minutes) also at least the elapsed minutes
  times `proposer.max_usd_per_min`. While the session runs, the host's live cost guard computes the same reading
  every half second and ends the session at its cap (`proposer.fallback_cost_usd`; a paid test's own cap) exactly as
  at a timeout, recorded `timed_out`. `max_usd_per_min` = 10.00 is derived from the long-context prices and a
  plausible maximum throughput of one sequential agent (sub-agents are disabled): at most 6 requests a minute (each
  takes 10 s or more with a long context), each with at most 100,000 uncached input tokens ($0.40), all of them also
  written to the cache at the 12-hour rate ($1.00), 300,000 cached ($0.06) and 8,000 output and reasoning tokens
  ($0.12): $1.58 a request, $9.48 a minute, rounded up. The hard
  backstop is a per-run provider key with a provider-side spend limit, a precondition of paid rounds.
- **EA-24 Trial cost.** A trial's cost is `cost_usd` from `results.json`. If it is null or 0 on a backend other
  than `faux` and `fake`, the trial is charged `eval.fallback_trial_cost_usd` with `cost_source: estimate`, and
  the spend entry counts it in `estimated_trials`.
- **EA-25 Never 0 silently.** `archive.charge` refuses an entry with `usd <= 0` unless `source` is `results` and
  the backend is `faux` or `fake`. Every report of spend prints the share that is estimated.
- **EA-26** "Money left" is computed from `spend.json` at the moment of the call. For the noise run:
  `state.run_cap_usd` minus the total minus `reserved_final_usd`. For a round and its states: the smaller of
  that figure and the remainder of `budget.rounds_usd`. For VALIDATION and TEST: `state.run_cap_usd` minus the
  total (minus the TEST share during VALIDATION).
- **EA-27 Stop conditions**, checked before each round: caps (EA-22, EA-50); `full_passes_started >=
  max_full_passes`; `round >= max_rounds`; `STOP` file; SEL-6. A stop writes `state.stop` and leaves no
  candidate in progress. A hold is not a stop: it pauses the run with exit 4 and writes no `state.stop`
  (EA-46).

---

## 8. Concurrency

- **EA-28 Host lock.** At most one paid evaluation window runs per host. `backend.host_lock` takes an exclusive
  `fcntl.flock` on `eval.lock_path` and holds it for the whole window; the operating system releases it if the
  host dies, so there are no stale locks. A second run on the same host waits, polling every 30 s and logging
  once per 10 minutes. The lock applies to every paid call: noise, canary, full, re-run, confirm, fresh,
  validation, test. `faux` and `fake` take no lock.
- **EA-29 One window for stage 2.** `evaluate_pair` takes the lock once and starts the candidate's full pass and
  the parent's sentinel call within 60 s of each other, as two `evaluate.sh` processes. Their concurrency values
  (`concurrency_full`, `concurrency_sentinel`) add up to at most `eval.concurrency_total`. The host waits for
  both; an early stop of one does not stop the other.
- **EA-30** One round at a time per run. `run` takes a second lock on `runs/<run-id>/.lock` and exits 2 if it is
  held. Stage 0 needs no lock (E-6: two gate runs may run at once).
- **EA-52 Total concurrency is capped (D12).** In any window the `--concurrency` values of all calls started
  add up to at most `eval.concurrency_total` (5 on one local host; about 10 on Prime, R24). `init` exits 2 when
  `concurrency_full + concurrency_sentinel`, or `concurrency_small`, exceeds it, or when a VALIDATION or TEST
  window would start more calls than it. The values of section 6.6 follow from it.

---

## 9. Isolation of the proposer

### 9.1 Workspace

The workspace is an exported copy assembled by the host (D2). It is not a checkout of the project repository:
it holds no project git history, no version other than the parent, `v000-base` and the child, no comparison
rulebook, no loop code, no splits and no runs.

```
<workspace.root>/<run-id>/<cNNN>/           the session's working directory; /work inside the container
  TASK.md                                   rendered proposer_prompt.md
  render_session.py                         copied from loop/ by the host (04 section 8); read, run
  repo/                                     the exported copy; its own git repository with exactly one commit
    decorum/kernel/ decorum/prompts/        `git archive` of the lock commit; read
    decorum/evolver/                        only these six entries, all read-only:
                                            guides/ (start at guides/README.md) reference/   at state.guides_commit
                                            contracts/ check.sh new_version.sh kernel.lock   at the lock
    decorum/versions/<parent>/              copied from candidates/<parent>/version; read-only
    decorum/versions/v000-base/             copied from candidates/c000/version when it is not the parent; read-only
    decorum/versions/<child>/               made by new_version.sh; the only editable folder
  evidence/                                 read-only copies (hard links where the file system allows)
    history.md                              copy of <run>/history.md
    candidates/<cNNN>/                      one copied folder per finished candidate (status not in_progress)
  out/                                      proposal.md, check_plan.json, hook-requests/<slug>.md (optional),
                                            check/ (the proposer's own check.sh output), sessions/ (renders);
                                            on a repair turn also check-result.json
  tmp/                                      TMPDIR of the session (scratch; removed with the workspace)
  home/                                     synthetic HOME; holds the CLI's empty configuration directory
```

This tree is the definition of the proposer workspace (R7, R12, D2); phase 1 `07` E-4a and `04` section 2 refer
to it. Under `repo/decorum/evolver/` the workspace contains only `guides/`, `reference/`, `contracts/`,
`check.sh`, `new_version.sh` and `kernel.lock` (R3, R8). The whole of `decorum/kernel/` and `decorum/prompts/`
is present and readable (sync row 10). `kernel.lock` is physically present and read-only because `check.sh`
reads it. The proposer's starting point for the guides is `repo/decorum/evolver/guides/README.md`;
`decorum/evolver/README.md` is for people and is not in the workspace (R14).

- **EA-47 Assembly (D2).** `workspace.create` does these steps on the host, in order:
  1. `git archive <state.lock_commit>` of `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`,
     `decorum/evolver/check.sh` and `decorum/evolver/new_version.sh`, unpacked into `repo/`; `kernel.lock` is
     copied from the main checkout, where `init` verified it.
  2. `git archive <state.guides_commit>` of `decorum/evolver/guides` and `decorum/evolver/reference`, unpacked
     into `repo/` (EA-43).
  3. The parent's version folder is copied from `candidates/<parent>/version/` to
     `repo/decorum/versions/<parent version name>/`, for `c000` too. `v000-base` is copied from
     `candidates/c000/version/` when it is not the parent, because gate steps need it (phase 1 E-6). No other
     version is copied, and never a comparison rulebook (`c-hand`, `c-star`, `c-open`; P9).
  4. `new_version.sh` makes the child from the parent (section 6.1).
  5. `git init` in `repo/` and one commit of everything in it. The commit id is stored as
     `meta.proposer.baseline_commit`. The proposer can run `git diff` and `git status`; the host diffs against
     this id from its own record, so a rewritten workspace history cannot hide a change.
  6. `evidence/` is filled with copies of `history.md` and of every finished candidate folder. Hard links are
     used where the file system allows and the session runs in a container that mounts `evidence/` read-only;
     otherwise the files are real copies. No link of any kind points out of the workspace. The copied files
     hold no absolute host path: `digest.py` scrubbed them when it wrote the archive (`04` EP-43).
  7. `out/`, `tmp/` and `home/` are created empty; `TASK.md` and `render_session.py` are written; file modes
     outside the child folder, `out/`, `tmp/` and `home/` are set read-only.
- **EA-43 Guides are frozen at `init`.** `guides/` and `reference/` are not hash-locked (R1, R9). Every workspace
  of a run exports them at `state.guides_commit`, the commit recorded at `init`; everything else under `repo/`
  comes from the lock commit. A guide fixed after `init` does not reach a running run: it needs a new run. The
  commit is written into `preregistration.md` (P10). All workspaces of one run show the same guides.
- **EA-44 Hook requests.** The proposer writes a hook request to `out/hook-requests/<slug>.md` and never under
  `decorum/evolver/`. After the last turn the host copies the files to `host/<cNNN>/proposer/hook-requests/`
  and at RECORD files each as `decorum/evolver/hook-requests/<date>-<slug>.md` in the main checkout, which is
  the checkout of branch `evolver/main` (E-11, EP-41). Phase 1's gate step 3 allows files the host adds under
  `hook-requests/` (sync row 17); they are committed on `evolver/main` with the next `evolve.py promote` or by
  the operator. A hook request is never a stage 0 finding.

- **EA-31 Not in the workspace:** any git object of the project repository, `decorum/evolver/README.md`,
  `decorum/evolver/loop/`, `evaluate.sh`, `collect.py`, `lock_kernel.sh`, `generate.sh`, `hook-requests/`,
  `splits/`, `runs/` (other than the copies under `evidence/`), `results/`, `base_forum/`, `host/`,
  `finalists/`, `config.yaml`, `state.json`, `spend.json`, `task_classes.json`, any `.env` file, any version
  folder other than the parent and the child, and every comparison rulebook. Nothing is excluded by a filter
  that could fail open: the workspace holds only what steps 1 to 7 of EA-47 put there.
- The proposer may run `repo/decorum/evolver/check.sh repo/decorum/versions/<child> --out out/check
  --workspace` (EA-54). `proposal.md` and `check_plan.json` go in `out/`, never in the version folder (V-1).

### 9.2 The session

The session runs in a Docker container (Docker is already a project dependency). The command the host starts:

```
docker run --rm --name decorum-proposer-<run-id>-<cNNN> --network <egress-limited network> --user <uid>:<gid>
       --cap-drop ALL --env-file <allow-list file> -w /work
       -v <ws>:/work:ro
       -v <ws>/repo/decorum/versions/<child>:/work/repo/decorum/versions/<child>:rw
       -v <ws>/out:/work/out:rw  -v <ws>/tmp:/work/tmp:rw  -v <ws>/home:/work/home:rw
       -v <main checkout>/decorum/kernel/node_modules:/deps/node_modules:ro
       <proposer.container_image>
       claude -p "<fixed sentence + TASK.md>" --model <proposer.model> --output-format stream-json --verbose
              --permission-mode acceptEdits --allowedTools Read,Glob,Grep,Write,Edit,Bash
              --disallowedTools WebFetch,WebSearch,Agent --session-id <uuid>
              <flags that ignore the operator's settings, CLAUDE.md, skills, plugins, hooks and MCP servers>
repair turn: the same container command, with --resume <uuid> and the prompt
             "Stage 0 failed. Read out/check-result.json, fix, finish."

with proposer.cli: codex, the command after the image is (codex-cli 0.170.0):
       codex exec --json --skip-git-repo-check --ignore-user-config --ignore-rules
              -c approval_policy="never" -c web_search="disabled" -c mcp_servers={} -m <proposer.model>
              --disable multi_agent --disable multi_agent_v2 --disable hooks --disable memories
              --disable fast_mode --disable ultrafast_mode <and the image, app, plugin, browser tools>
              --dangerously-bypass-approvals-and-sandbox -- "<fixed sentence + TASK.md>"
repair turn: codex exec resume <the same flags> -- <session id> "<repair prompt>", with a fresh $CODEX_HOME that
             holds only a copy of the first session's sessions/ folder
```

For Codex the container is the sandbox at level `container` (`--dangerously-bypass-approvals-and-sandbox` is Codex's
flag for externally sandboxed environments); below it Codex's own `workspace-write` sandbox runs without network
and without `/tmp` (`exclude_slash_tmp`).
Codex has no spending cap of its own: the host's live cost guard (EA-23) ends a session at its cap, the time limit
bounds it, and a per-run key with a provider-side spend limit is the owner's hard backstop. Its stream reports token
usage once, at the end of its one turn (`turn.completed`), and no cost; the per-request usage is in its rollouts, so
its charge is `tokens` or `estimate` (EA-23), with the session's model priced from `proposer.prices`. A Codex session
that reports no valid `thread.started` cannot be resumed: the candidate is void (`void:proposer_failed`).

Flag spellings are confirmed against the installed CLI and Docker version in E4; the behaviour below is what is
required.

- **EA-48 Container and isolation level (D2).**
  - The image (`proposer.container_image`) holds the coding-agent CLI, Node for `check.sh`, git and Python 3.
    It holds no project file and no key.
  - Mounts: the workspace, read-only, at `/work`; over it, read-write, only the child folder, `out/`, `tmp/`
    and `home/`; the kernel's `node_modules`, read-only, at `/deps/node_modules`. Nothing else of the host is
    mounted: no home directory, no Docker socket, no project checkout.
  - Environment: the allow-list of EA-32 a, with `HOME=/work/home` (synthetic), `TMPDIR=/work/tmp` (inside the
    workspace, sync row 6) and `DECORUM_NODE_MODULES=/deps/node_modules`.
  - Network: the container's network allows egress only to the model API endpoint (`proposer.api_host`, port
    443). If that allow-list cannot be built on the host, the fallback is: no WebFetch or WebSearch tool, and
    shell network access denied by the CLI's sandbox setting.
  - Before each session, and before every other paid state and at `init`, `proposer.probe_isolation` measures
    the level (with `proposer.kind: fake`, the configured level, section 6.5), `isolation_refusal` applies the rule
    below (exit 2), and the host records it in
    `meta.isolation_level` and `result-N.json` (and, at `init`, in `state.isolation_level`):

    | `isolation_level` | Meaning |
    |---|---|
    | `container` | Container as above, with the egress allow-list in force: a connection from the container to any other host fails |
    | `container_open_net` | Container as above, but the egress allow-list could not be built; the fallback (no web tools, shell network denied by the CLI sandbox) is in force |
    | `host_user` | No container: the session runs on the host under the operator's user, with the scrubbed environment, the synthetic HOME, the CLI sandbox and the diff guard only |

  - Paid rounds (a backend other than `fake` and `faux`) require `container`. A measured level weaker than
    `proposer.isolation_level` makes the host exit 2 before the session starts. A run may configure a weaker
    level only with `proposer.isolation_accepted: true`, which stands for the owner's written acceptance in
    `preregistration.md`; `init` exits 2 without it.
- **EA-32 Required behaviour**, each with a test in `07-test-plan.md` (Q-E4-8 covers, in a real session: git
  objects, absolute paths, HOME, the environment, sibling files and the network):

  | # | Requirement | Mechanism |
  |---|---|---|
  | a | The environment is built from an allow-list: `PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM`, `TMPDIR`, `DECORUM_NODE_MODULES`, the proposer key (from `proposer.key_env`, passed under the name the CLI expects: `ANTHROPIC_API_KEY` for Claude Code, `CODEX_API_KEY` for `codex exec`, which with no `auth.json` ignores `OPENAI_API_KEY`), and the CLI's configuration directory set to an empty folder under the synthetic `HOME` | `proposer.build_env`; `os.environ` is never passed; the container gets only the allow-list file |
  | b | No trial-model key is present. The trial-model keys are the key variables of the trial models' providers, as phase 1's launcher reads them (`AUTHORITY_MODEL`, `WORKER_MODEL`, launcher defaults when unset; `moonshotai` is `MOONSHOT_API_KEY`, `openrouter` `OPENROUTER_API_KEY`, `kimi-coding` `KIMI_API_KEY`, any other provider `<PROVIDER>_API_KEY`). The host exits 2 before the session if the proposer key equals the value of a trial-model key (in the trial environment file or the host environment), or if a trial-model key variable is in the built environment. Other values of the file do not count (amended by owner decision O-6: the file also holds the proposer's own `OPENAI_API_KEY`). The host reads the proposer key by the name `proposer.key_env` from its environment, else from the trial environment file; the file itself is never passed on | `build_env` |
  | c | No web access: the web tools are not available, and a shell command that opens a connection to any host but the model API endpoint fails | Tool lists; the container's egress allow-list (level `container`), or the CLI's shell sandbox (weaker levels). Test: `curl https://example.com` from the session's shell must fail |
  | d | Writes succeed only under `repo/decorum/versions/<child>/`, `out/` (hook requests go to `out/hook-requests/`, EA-44), `tmp/` and `home/` | Read-only mount of the workspace with read-write mounts for those four folders; read-only file modes; the diff guard (e) |
  | e | Post-run diff guard: `changed_paths` (the diff of the working tree against `meta.proposer.baseline_commit`, tracked and untracked) lists nothing under `repo/` outside `decorum/versions/<child>/`; the baseline commit still exists; the parent copy's hash is unchanged; the evidence digest (section 5.12: path, size, modification time of every file under `evidence/`) is unchanged | `workspace.diff_guard`. Outside change or missing baseline: finding `outside_child` (G0.2). Evidence changed: `void:evidence_modified`, and the run stops for the operator |
  | f | It cannot run trials: no `evaluate.sh`, no adapter, no model key, no network | a, b, c, EA-31 |
  | g | A timeout stops the container (`docker kill` by name) and kills the whole process group. `timed_out` is recorded and stage 0 runs on what is on disk | `start_new_session=True`, `os.killpg`, `docker kill` |
  | h | A launch failure (Docker or the CLI is missing, or the CLI exits before its first event) is `void:proposer_failed`; two in a row stop the run (`proposer_unavailable`) | `proposer.run` |
  | i | No project history: `git log` in `repo/` shows one commit, and no object of the project repository can be read from the workspace | EA-47 steps 1, 2 and 5 |
  | j | No absolute host path: no file under the workspace names a path of the host outside `/work`; `HOME` is `/work/home`; reading the host's home, the project checkout, `splits/` or `runs/` by absolute path finds nothing | The mounts; the path scrub of `04` EP-43 |
  | k | No sibling files: no other workspace, no other run and no version folder other than the parent, `v000-base` and the child is reachable | One mount per session; EA-47 step 3 |

- The repair turn's input is `stage0/check-result.json`, copied to `out/check-result.json`. Findings that come
  from validation or test material name the file and line only (G0.7).
- Sessions of two runs never share a workspace, a container or a configuration directory.

---

## 10. Promotion of a flagged candidate

Promotion is manual (D12). The loop never commits anything; there is no automatic promotion and no pending list.

- **EA-33 Naming.** A candidate's version folder is named `v<NNN>-<run.slug>` where `NNN` is the archive number
  (`c004` in run `r1` is `v004-r1`), which satisfies E-5's pattern. `init` exits 2 if any
  `decorum/versions/v*-<run.slug>` already exists.
- **EA-34 What is promoted.** After the rounds (`state.stop` is set) the operator runs
  `evolve.py promote <cNNN> --run <id>` for each flagged candidate to keep, parents before children. The main
  checkout must be on branch `evolver/main`. The command copies `candidates/<cNNN>/version/` to
  `decorum/versions/<version_name>/` and makes one commit on `evolver/main` that contains that folder (and any
  hook-request files the host filed, EA-44):

  ```
  git add decorum/versions/v004-r1
  git commit --only decorum/versions/v004-r1 -m "evolver: flag v004-r1 (c004, parent v000-base, run r1)" \
      -m "version_sha256: <hash>  parent_sha256: <hash>  kernel_sha256: <hash>  score: 14 (1 fresh pass)"
  ```

  Preconditions: `state.stop` is set (while the rounds are running the command is refused with exit 2); the
  candidate's status is `flagged`; the branch is `evolver/main`; the destination does not
  exist; the parent's folder exists in the checkout and `hash version` of it equals `manifest.parent_sha256`
  (a flagged parent is promoted before its children; `v000-base` is tracked); `hash version` of the copy equals
  `meta.version_sha256`. The manifest is copied unchanged: `parent` and `parent_sha256` are those written by
  `new_version.sh`, and `scores` stays empty because every call uses `--no-manifest-write`. Scores live in the
  archive. The commits reach `main` by a pull request after the run (sync row 17).
- **EA-35** A failed precondition or git error makes the command exit 2 and changes nothing;
  `meta.promotion.state` stays `none` and the operator runs the command again. If the folder and the commit
  already exist with the same hash, the command sets `promotion.state: done` and exits 0. Rejected and void
  candidates are never committed. The commit touches no path that gate step 2 compares with the lock commit
  (the hash-locked paths of phase 1 E-6: `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`,
  `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh`,
  `decorum/evolver/generate.sh`). Because nothing is promoted during the rounds, a child of a flagged parent
  is built and evaluated from the archive (`candidates/<parent>/version/`), never from `decorum/versions/`.

---

## 11. Logging

- **EA-36** `host/evolve.log`: one JSON object per line, `{ at, level, run, round, candidate, state, event, ... }`.
  Events: `transition` (state change, marker written), `call` (command, exit code, seconds, out folder), `charge`
  (spend entry), `decision` (outcome and summary), `hold_set`, `hold_released`, `raise_cap`, `promote`. Standard output carries one line per transition and decision,
  for example `r3 c003 full -> decide  rejected:below_parent_mean  total 12 < 13.8  $46.52`.
- **EA-37** Subprocess output goes to files (`stdout.log`, `session-N.jsonl`), never to the host's log. No
  environment value is ever logged; commands are logged without the prompt text.
- **EA-38** `evolve.py status` prints the phase, round, flagged versions with scores (and any pending fresh
  pass), the current candidate and state, the hold if one is set, spend per bucket with the estimated share,
  the cap in force, the money reserved for the finalists and the test, and money left.

---

## 12. Security and leak boundaries

| Boundary | Rule | Enforced by |
|---|---|---|
| Validation and test task lists | Never inside a workspace or `candidates/` | EA-31, EA-47: the workspace is assembled from a fixed list, and `splits/` is not on it |
| Validation and test results | Written only under `finalists/`, and only when `state.phase` is `finalists` or later (EA-40). No proposer session starts once the phase has left `rounds` | `archive.add_attempts` refuses a dataset whose hash is not `state.dataset.hash`; `proposer.run` checks the phase |
| Validation and test task text | Loaded by `leak.py` on the host only, for the leak scan; a match is reported without the task id or the text, and held-out text is never returned, logged or written under `runs/` (D8) | G0.7 |
| Verifier output | Never copied; attempts carry pass or fail only | EA-5; `digest.py` copies a fixed list of files |
| Trial-model keys | Never in the proposer's environment | EA-32 a, b |
| Benchmark identifiers in rules | No task id, repository name or 8-token span of task text in rule code, rule text or the rulebook | G0.7 |
| Operator's files | The session sees only its workspace; it cannot write outside the child folder, `out/`, `tmp/` and `home/`, and its changes elsewhere are detected | EA-48; EA-32 d, e, j, k |
| Project history and other versions | No git object of the project, no version but the parent, `v000-base` and the child, no comparison rulebook | EA-47; EA-32 i, k |
| Host paths | No absolute host path in any evidence file | `04` EP-43; EA-32 j |
| Network | Egress only to the model API endpoint; a weaker level is recorded and needs the owner's written acceptance | EA-48; EA-32 c |
| Unlocked results | A `results.json` with `unlocked: true` never enters a run | EA-39 |
| Kernel | A changed kernel hash stops the run | EA-13 |
| Model identity | A changed returned model id sets a hold | EA-46 |

---

## 13. Decisions made here

Where the agreed design is silent, the simplest option was chosen.

1. Host-only files live under `runs/<run-id>/host/`, so `candidates/` keeps exactly the agreed evidence layout.
2. `evaluate.sh` is given the archived `version/` path, not a name. The host's gate run uses its own copy under
   `host/<cNNN>/stage0/`; the workspace copy is used only by the proposer (EA-54).
3. Version folder name: `v<NNN>-<run.slug>`, chosen by the host.
4. Sentinel and drift re-run attempts are stored under the parent, with `for_candidate` and, for sentinels,
   `sentinel_kind`; a drift re-run has stage `full`.
5. An interrupted proposer session is `void:interrupted`, not resumed. A crashed repair turn counts as used.
6. Repair turn timeout: 15 minutes. Gate timeout: 30 minutes. Evaluation timeout formula EA-16.
7. Every reserve is planned trials times $1.50 (EA-22, D1); the round reserve is the proposer fallback plus 31
   planned trials ($56.50); stage caps of section 5.1, with the confirmation cap at $12 because the call may now
   hold up to 6 trials; `max_rounds: 12` beside `max_full_passes: 6`; a `STOP` file.
8. Proposer cost order: CLI field, then tokens with a price table, then a fixed fallback of $10. A trial with no
   cost is charged $1.50.
9. Host lock is `fcntl.flock` on `~/.decorum/evaluate.lock`; full pass and sentinels get separate concurrency
   values (4 + 1 by default) under a total cap (EA-52).
10. A workspace is an exported copy outside the repository, used inside a container (D2; this replaces the
    earlier design of a git worktree with linked evidence). Evidence is a copy of each finished candidate plus
    `history.md`, hard-linked where the file system allows.
11. "No network" is specified as behaviour (a shell connection to any host but the model API endpoint must
    fail) with the container's egress allow-list as the mechanism and the CLI's sandbox as the recorded
    fallback; three isolation levels are recorded; the `Agent` tool is disallowed. Flag and setting names are
    confirmed in E4.
12. Promotion is manual: `evolve.py promote <cNNN>` after the rounds, one `git commit --only` on branch
    `evolver/main`, merged to `main` by pull request. Nothing is promoted by the loop, so children are always
    built from the archive.
13. `stage0/check-result.json` is the merged result of the last try (phase 1 gate records plus Evolver records
    in the same record shape); earlier tries are kept under `host/`.
14. `task_classes.json` is a frozen record of the noise run with the statistics of XP-12 and the health checks
    of XP-13; live classes are computed from attempts.
15. Added in the consistency pass of 30 November 2026 (R12, R15, R18, R19, R20, R22): the workspace tree of
    section 9.1 with EA-43 and EA-44; schemas 5.11 to 5.16; the modules `leak.py`, `make_splits.py`,
    `render_session.py` and `hook_effects.json`; the commands `finalists`, `test`, `report` and the parts of
    `setup-check`; the keys `run.kind`, `datasets.validation`, `datasets.test`, `finalists.*`, `test.*`,
    `stats.*` and the two arm caps; section 6.6; EA-39 to EA-44.
16. Guides in a workspace are exported at `state.guides_commit` and are frozen at `init` (EA-43, D12). A guide
    fixed after `init` reaches the proposer only in a new run.
17. Added after the three independent reviews (D1 to D12, P1 to P12, sync rows 1 to 18):
    - requirements EA-45 (fixed write order), EA-46 (holds), EA-47 (workspace assembly), EA-48 (container and
      isolation level), EA-49 (noise run as separate calls), EA-50 (money reserved for the finalists and the
      test; `raise-cap`), EA-51 (fresh pass pending), EA-52 (total concurrency), EA-53 (dry-run pre-flight),
      EA-54 (`check.sh --workspace` and the host's full gate run); EA-32 rows i, j, k;
    - commands `evolve.py raise-cap`, `evolve.py release-hold`, a manual `evolve.py promote`, `--run` on every
      command, and exit code 4 (paused by a hold);
    - configuration keys `run.tier`, `eval.concurrency_total`, `proposer.isolation_level`,
      `proposer.isolation_accepted`, `proposer.container_image`, `proposer.api_host`,
      `gates.sentinels_treatment`, `gates.sentinels_always`, `gates.drift_rate_min`,
      `gates.drift_rate_trials`; `test.repeats` is renamed `test.attempts`; `gates.sentinels`,
      `budget.round_reserve_usd` and the promotion key are removed; `budget.run_usd` is 1400 (pilot 600) and the
      setup cap is 60;
    - `state.json` fields `harness_commit`, `isolation_level`, `full_start`, `fresh_pending`, `hold`,
      `holds_released`, `models_baseline`, `run_cap_usd`, `cap_raises` (the pending-promotion list is removed);
    - `meta.json` fields `s_snapshot`, `isolation_level`, `proposer.baseline_commit`,
      `canary.preservation_fallback`, `canary.form`, the new `sentinel` block, `confirm`, `fresh`;
    - `check_plan.json` `expected.max_count` (removal form) and no `allow` effect; `decision.json`
      `late_losses` and `confirm_signature`; `attempt.json` `sentinel_kind`, `source.task` and `source.attempt_index` (renamed from `source.pass`); `spend.json`
      `reserved_final_usd`; `result-N.json` `isolation_level`; the statistics and `health` block of
      `task_classes.json`; `splits.lock.json` `seed_string`; `plan.json` `rule_modes` as a map;
      `fingerprints.jsonl` `thinking_levels` and `model_changed`.
18. Choices made where the review decisions are silent, each the simplest that satisfies them: which states a
    hold blocks (table of EA-46); exit code 4 for a pause; the formula of `reserved_final_usd`; what the round
    reserve counts; the per-arm cap formula of EA-41; the stage caps of the setup run; that the host's full gate
    run uses the main checkout's `check.sh` on a copy under `host/`; that `budget.rounds_usd` is 530 (pilot
    270): the run cap less `reserved_final_usd` and the planned noise run, so that the contingency of D3 is usable
    by the rounds.
