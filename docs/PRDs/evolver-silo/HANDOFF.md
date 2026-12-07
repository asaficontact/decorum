# Hand-off: finish porting the Evolver's tests to Silo-Bench (2026-12-06)

**Status (2026-12-07, end of the third pass): the port is done, and the open items of the second pass are fixed**,
the replay (`try-proposer.sh`) included: it replays an earlier Evolver run of this arm, the user's choice. Every test
file passes, the free end-to-end runs pass their audits, two free replays reach the end of stage 0, and the scratch
worktree is removed. What is left is under "Known open items".

Read this whole file before you change anything. Nothing here is committed; do not commit or push unless the user
asks.

## What this is

`asaficontact/decorum` has a staged Evolver whose proposer is a coding agent (Codex or Claude Code). It was built
for SWE-bench Pro (`decorum/evolver_prompt/`). We cloned it and added a new arm, `decorum/evolver_silo/`, that
evolves a Silo-Bench team's **rules and wiring** instead of a lead agent's prompt.

- Clone (branch `silo-bench`): `/Users/alrightsettledownwethroughtoday/Desktop/Coding/AllanLLM/third_party/silo-bench/decorum`
  - Untracked: `decorum/evolver_silo/`, `docs/PRDs/evolver-silo/`. Modified: `.gitignore`, `base_forum/scripts/test_all.sh`.
- Silo-Bench fork (branch `decorum-phase1`): `/Users/alrightsettledownwethroughtoday/Desktop/Coding/AllanLLM/third_party/silo-bench`
  - Bridge: `src/decorum_bridge.py` (`trial <job.json>`, `check <version> --out D [--no-smoke]`, `hash`,
    `task-text`), tests in `tests/test_decorum_bridge.py`. The bridge has a scripted model stand-in
    (`settings.model == "scripted"`), smoke task `benchmarks/I-01_n5.json`, 6 rounds. Engine `rules_mode` is
    `enforce` or `announce` (the arm's `describe_only` maps to `announce`).
- Design and decisions: `docs/PRDs/evolver-silo/PLAN.md`. User-facing docs: `decorum/evolver_silo/README.md`.

A Silo version is `rulebook.py` + `wiring.json` + `manifest.json`. The base is `versions/v000-silo-base`, hash
`ad56167246cb160832f882223f4d27df244f865ec145fbb662503a7d01e4cae0`. The arm's `hash version` is the reference
digest of `rulebook.py` and `wiring.json`, not the kernel's.

Decisions already made with the user (do not reopen): reward is success 0/1; both hooks on; `surface.arm` is
`rules`, `topology` or `both`; phase 1's `kernel.lock` stays as the tree's lock and the Silo engine hash is recorded
per job; a $0 cost read from results is a real cost (`source: results`); one shared key for team and proposer is
allowed with a warning (`allow_shared_trial_key`); the faux backend copies a fixture trial unless
`DECORUM_FAUX_TRIAL=engine`, which runs the real engine's scripted smoke under the version.

## Rules

- Never call a model or a paid API from a test, never build Docker images. Free runs only (fake/faux backend, or
  the scripted team). Before spending on any metered API, ask the user for a budget.
- Do not edit hash-locked paths: `decorum/kernel`, `decorum/prompts`, `decorum/evolver/` (including its contracts),
  `check.sh`, `new_version.sh`, `lock_kernel.sh`, `generate.sh`, and all of `decorum/evolver_prompt/`.
- Never leave a `.venv` or `uv.lock` inside `third_party/silo-bench` (it is rsynced to a server with `--delete`).
  Keep venvs and temporary files in your own scratch folder.
- Keys live only on the server (Alan). Never write a key into the repo, memory, notes or a command line.
- The laptop disk is nearly full (about 3 GB free). Delete test temp folders after each run.

## How to run tests

From the clone root, one file at a time (the whole suite takes about 40 minutes):

```bash
cd /Users/alrightsettledownwethroughtoday/Desktop/Coding/AllanLLM/third_party/silo-bench/decorum
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --with pytest --with jsonschema --with pyyaml -- \
  python -m pytest decorum/evolver_silo/loop/tests/test_e7_setup_check.py -q -p no:cacheprovider \
  --basetemp=<scratch>/tmp-one -m "not sim_full"
```

Tests marked `needs_silo_bench` run Silo-Bench's bridge (no model). They are deselected unless the checkout is found
and a Python with Silo-Bench's dependencies is named. Set `SILO_PYTHON=<python outside the checkout>`. An old venv
may still exist at
`/private/tmp/claude-501/-Users-alrightsettledownwethroughtoday--claude-spares-spare-8oFOQl/e31591dd-460e-4115-8dfb-8411e4f47e8a/scratchpad/silo-venv/bin/python`
(Python 3.13). If it is gone, make one in your scratch folder with Silo-Bench's dependencies: `openai>=2.8.1`,
`pydantic>=2.0.0`, `pyyaml>=6.0`, `srsly>=2.5.2`, `tenacity>=9.1.4`, `gepa>=0.1.4`. Silo-Bench's own tests:
`cd third_party/silo-bench && <that python> -m pytest tests/test_decorum_bridge.py -q -p no:cacheprovider`.

Other markers: `needs_m4`, `needs_m6a` (need a phase 1 tag that is an ancestor of HEAD; `test_all.sh` deselects
them), `sim_full` (run by hand).

## State of the test port

**Done** (2026-12-07, third pass). Every one of the 77 test files passes, each run alone with
`SILO_BENCH_DIR`/`SILO_PYTHON` set and `-m "not sim_full"`: 1369 tests (the second pass: 1352; the third pass's new
and rewritten tests are listed in its notes). `test_replay.py` and the files that use the replay's pieces
(`test_explore.py`, `test_e5_collector.py`, `test_e6_parity.py`, `test_e6_faux_engine.py`, `test_silo_launch.py`,
`test_e8_configs.py`) were run again after the replay port. Silo-Bench's `tests/test_decorum_bridge.py`: 18 passed. The two deselected tests
are `needs_phase1_jobs` (they read phase 1's base-1 job folders, absent here). During the full run `uv` lost DNS for
the last 11 files; they were run again with `UV_OFFLINE=1` and passed.

The port rule was: keep a test if it passes on the Silo surface; rewrite it to the Silo surface if its subject still
exists; delete it only if its subject does not exist in this arm. Every deletion and replacement is in the notes
below (first pass, then second pass).

| File | Passed |
|---|---|
| `test_behaviour.py` | 21 |
| `test_credits.py` | 39 |
| `test_docker_wake.py` | 5 |
| `test_e0_contracts.py` | 14 |
| `test_e1_archive.py` | 8 |
| `test_e1_backend.py` | 15 |
| `test_e1_noise.py` | 4 |
| `test_e1_review_fixes.py` | 19 |
| `test_e1_rounds.py` | 25 |
| `test_e1_run_control.py` | 10 |
| `test_e1_spend.py` | 10 |
| `test_e2_acceptance.py` | 36 |
| `test_e2_behaviour_activity.py` | 3 |
| `test_e2_canary_stage2.py` | 22 |
| `test_e2_check_plan.py` | 41 |
| `test_e2_edge_cases.py` | 23 |
| `test_e2_leak.py` | 14 |
| `test_e2_loop_e1_findings.py` | 9 |
| `test_e2_loop_e9_commands.py` | 2 |
| `test_e2_loop_outcomes.py` | 37 |
| `test_e2_loop_promote.py` | 2 |
| `test_e2_loop_rounds.py` | 8 |
| `test_e2_loop_six_rounds.py` | 7 |
| `test_e2_select.py` | 23 |
| `test_e2_stage0.py` | 55 |
| `test_e3_digest.py` | 8 |
| `test_e3_e2e.py` | 13 |
| `test_e3_render_session.py` | 5 |
| `test_e4_codex.py` | 39 |
| `test_e4_container.py` | 26 |
| `test_e4_prompt.py` | 12 |
| `test_e4_proposer.py` | 61 |
| `test_e4_workspace.py` | 56 |
| `test_e5_collector.py` | 34 |
| `test_e5_evaluate.py` | 58 |
| `test_e5_launch.py` | 24 |
| `test_e5_paid_harness_budget.py` | 10 |
| `test_e5_resume_cut_short.py` | 6 |
| `test_e5_splits.py` | 13 |
| `test_e5_stopfile.py` | 6 |
| `test_e6_calibrate.py` | 3 |
| `test_e6_faux_engine.py` | 7 |
| `test_e6_hashes.py` | 16 |
| `test_e6_paid_harness.py` | 4 |
| `test_e6_parity.py` | 3 |
| `test_e7_commands.py` | 6 |
| `test_e7_order_gate.py` | 42 |
| `test_e7_real_gate.py` | 3 |
| `test_e7_real_lock.py` | 3 |
| `test_e7_relock.py` | 4 |
| `test_e7_setup_check.py` | 17 |
| `test_e8_audit.py` | 6 |
| `test_e8_configs.py` | 20 |
| `test_e8_handover.py` | 5 |
| `test_e8_preflight.py` | 9 |
| `test_e9_analysis.py` | 14 |
| `test_e9_audit.py` | 4 |
| `test_e9_finalists.py` | 31 |
| `test_e9_resume.py` | 2 |
| `test_evidence_tests.py` | 14 (+1 deselected) |
| `test_explore.py` | 22 |
| `test_explore_core.py` | 32 |
| `test_explore_finalists.py` | 20 |
| `test_explore_overnight.py` | 16 |
| `test_explore_retest.py` | 8 |
| `test_explore_scoring.py` | 14 |
| `test_fake_silo.py` | 35 |
| `test_fix_loop.py` | 14 |
| `test_integration_e4.py` | 13 |
| `test_integration_e5.py` | 9 |
| `test_integration_review.py` | 8 |
| `test_package.py` | 2 |
| `test_replay.py` | 10 (+1 deselected) |
| `test_silo_digest.py` | 36 |
| `test_silo_keys.py` | 18 |
| `test_silo_launch.py` | 10 |
| `test_silo_surface.py` | 66 |

## Known open items (not fixed)

- `make_splits.py` still makes SWE-bench Pro splits; this arm's splits come from `silo/make_datasets.py`.
- `explore_finalists.run_stage` prints launch lines with `--max-cost-usd 0.0000` (the launched request has the real
  cap). Same in the prompt arm.
- `loop/grading.py`: a Silo-Bench trial has no `verifier/` folder, so this arm writes no `tests.md` and the leak
  scan's test-output part has nothing to read. Kept; `test_evidence_tests.py` still covers the reader.
- The fixture folder `swebench-pro` and the SWE-bench-shaped `fixture-20` are still what most loop tests use (the
  README's free run now uses the Silo fixture `silo-fixture-6`). `summary-variants` is read by no test of this arm.
- The Q-E4-10 probe (`loop/tests/fixtures/e4/probe_cli.js`, `loop/tests/paid/run.py`) was rewritten to this arm's
  paths but never run: it is a paid test that needs Docker and the proposer's model.
- The engine-hash signature (`silo_sha256`) and the splits lock are tested with the stand-in bridge's `hash` and
  made-up lock values; no real `sets.json` has been locked yet.

## When the tests are done

Done again on 2026-12-07 (third pass), each run audited with `evolve.py audit --run <folder>` (every check
passed):

- fake backend on `silo-fixture-6` (six Silo-Bench tasks), 2 rounds: c001 and c002 flagged (6/6 against the base's
  4/6; fixes `I-01_s0`, `I-02_s0`); sentinels ok; nothing promoted.
- scripted team, `--arm topology` and `--arm rules`: the same outcomes as the second pass below (stage 0
  `forbidden_file`; a full pass of 24 team runs, 6/12 against 6/12, `rejected:too_many_losses`).
- The ledgers hold only the fake proposer's $4.00 per session (`source: cli`) and $0 team runs
  (`source: results`). No money was spent.
- The replay, after the port: a base-only run (`--rounds 0`) of the scripted team for each arm, then
  `try-proposer.sh --run <it> --proposer fake` (from the worktree, with `--tasks-dir`, `--silo-bench-dir`,
  `--python`, `--workspace-root`). Both noise calls (12 trials each) equal the earlier run's in outcome, reward, team
  models and thinking, and the task classes match (6 always, 6 never). `--arm rules`: stage 0 passed (Silo-Bench's
  check 3 pass; the report's next step is the full pass). `--arm topology`: stage 0 `forbidden_file` and
  `surface_not_changed`, a repairable finding, as in a real round. The replays were not audited (a replay stops
  inside round 1).

Outcome of the second pass (2026-12-06), on the same recipe with the fake run on `fixture-20`:

- fake backend, 2 rounds: c001 and c002 flagged (20/20 against the base's 18/20); nothing promoted.
- scripted team, `--arm topology`, 1 round: base 6/12 on real team runs; c001 refused at stage 0, `forbidden_file`
  (the fake proposer's patch edits `rulebook.py`; only `wiring.json` and the manifest may change in this arm).
- scripted team, `--arm rules`, 1 round: c001 passed stage 0 and its full pass (24 team runs), 6/12 against the
  base's 6/12, `rejected:too_many_losses` (3 losses, 2 qualifying fixes).
- The ledgers hold only the fake proposer's $4.00 per session (`source: cli`); every team run is $0 read from its
  `results.json` (`source: results`). No money was spent.

The recipe, kept for the next time:

1. Run every test file once, one at a time, and fix anything red. Run Silo-Bench's bridge tests too.
2. Run the two free end-to-end runs again. The loop exports committed files with `git archive`, so run it from a
   scratch git worktree that holds only `decorum/` and `.gitignore`, synced from the clone and committed there
   (detached). `sync_e2e.sh` in the old scratch folder (path above, without `silo-venv/bin/python`) does this. Then,
   from the worktree:
   - fake backend: `SILO_TASKS_DIR=$F/silo-tasks decorum/evolver_silo/evolve-start.sh --dataset $F/datasets/silo-fixture-6.json --backend fake --proposer fake --workspace-root <scratch>/ws --rounds 2 --full-attempts 2 --base-passes 2`
     (until the third pass: `SWEPRO_DIR=$F/swebench-pro ... --dataset $F/datasets/fixture-20.json`)
     with `F=decorum/evolver_silo/loop/tests/fixtures`;
   - scripted team through the real launcher, for `--arm topology` and `--arm rules`: make a split with
     `python3 decorum/evolver_silo/silo/make_datasets.py --instances <12 benchmarks/*_n5.json> --name smoke-12 --out <scratch>/splits --tasks-dir <scratch>/tasks --force`,
     then `evolve-start.sh --dataset <scratch>/splits/smoke-12.json --tasks-dir <scratch>/tasks --silo-bench-dir <silo-bench> --python <venv python> --model scripted/scripted --scripted-pass-rate 0.55 --max-rounds 12 --backend local --proposer fake --arm <arm> --base-passes 2 --full-attempts 2 --parallel 6 --rounds 1 --trial-cost-usd 0.01 --workspace-root <scratch>/ws`.
   Then run the arm's audit on each run folder. For the replay: the scripted-team command with `--rounds 0`, then
   `decorum/evolver_silo/try-proposer.sh --run <that run> --proposer fake --tasks-dir <scratch>/tasks --silo-bench-dir <silo-bench> --python <venv python> --workspace-root <scratch>/ws-replay`
   (the replay's kept workspace has read-only files: `chmod -R u+w` before removing it).
3. Update `PLAN.md` sections 8 and 9 and the README's test notes for the port (deleted and replaced tests, the
   faux engine source, the shared-key policy).
4. Remove the scratch worktree:
   `git -C /Users/alrightsettledownwethroughtoday/Desktop/Coding/AllanLLM/third_party/silo-bench/decorum worktree remove --force /private/tmp/claude-501/-Users-alrightsettledownwethroughtoday--claude-spares-spare-8oFOQl/e31591dd-460e-4115-8dfb-8411e4f47e8a/scratchpad/decorum-e2e`
   (or `git worktree prune` if the folder is already gone).
5. Report to the user: counts per file, every deleted or replaced test, every non-test change, open items.

## Port notes, first pass

### Deleted files
- `test_digest_changes.py` (7 tests): code-change reconstruction (`changes.md`, `## Final change`) no longer
  exists in `digest.py`.
- `test_e6_faux_kernel.py`: replaced by `test_e6_faux_engine.py` (the faux backend now runs the Silo engine, not
  the kernel).

### Deleted or replaced tests inside kept files
- `test_behaviour.py`: the 7 old tests (spawn/command/fork signatures on the lead fixture) replaced by 8 Silo tests
  (22 cases).
- `test_e2_canary_stage2.py`: `test_q_e2_8_the_lead_fixture_trial` → `test_q_e2_8_the_silo_fixture_trial`.
- `test_e2_check_plan.py`: `test_q_e2_17_cp7_reads_the_role_and_fork_of_the_signature` →
  `..._reads_the_rule_and_the_pair...`.
- `test_e2_stage0.py`: `test_q_e2_4_template_finding_names_the_line` deleted (no prompt templates); cases
  "template syntax", "jinja comment", "rule file changed", "member playbook changed", "team changed" replaced by
  Silo rows.
- `test_e3_digest.py`: the old lead-trial digest file (27 tests) is superseded by `test_silo_digest.py`; replaced by
  8 counterpart tests (9 cases) for what `test_silo_digest` lacks.
- `test_evidence_tests.py`: 4 tests of `tests.md` in an attempt folder → 1 counterpart test.
- `test_fix_loop.py::test_l2_a_dry_run_launch_failure_without_a_cost_records_no_spend` deleted: it tests setup-check
  part (b1) through `e7_support`, which needs phase 1's `check.sh`/`new_version.sh` in the tree. Revisit once
  `setup_check.py` is ported.
- `test_e8_audit.py::test_q_e8_4_zero_entries_only_on_fake_or_faux` →
  `..._a_zero_entry_is_a_problem_only_as_an_estimate` (follows the audit change: $0 from results is real).
- `test_explore_overnight.py`: `test_the_default_parallel_is_tasks_times_attempts_on_prime` →
  `..._on_the_fake_and_fixed_on_a_model_server`; `test_prime_prints_the_parallel_and_prime_max_concurrency` →
  `test_the_parallel_line_names_what_a_whole_full_pass_holds`;
  `test_the_scripts_export_prime_max_concurrency_keeping_a_value_set` deleted (no Prime in this arm).
- `test_explore_finalists.py`: conditions `silo-evolved`/`silo-base`, launch settings from the run's trials block,
  no `BUDGET_USD`; `test_the_test_calls_carry_phase_ones_per_trial_cap` →
  `test_the_test_calls_carry_the_runs_own_launch_settings`; new
  `test_the_splits_default_to_the_one_file_of_each_pattern`.
- `test_e6_hashes.py`: kernel-vs-reference test kept for the contract fixtures; new framing test for the arm's own
  hash; node-fallback test uses the Silo base.
- `test_e5_paid_harness_budget.py`: `TRIAL_LEAD_COST` → `STUB_TRIAL_COST`; new
  `test_q_e6_4_kills_only_once_a_team_runs`.
- Kept unchanged (pass): `test_e9_audit.py`, `test_docker_wake.py`, `test_e0_contracts.py`, `test_e2_select.py`,
  `test_package.py`, `test_e6_calibrate.py`, `test_e6_paid_harness.py`. Promote/finalists command tests pass with
  fixture names changed.

### Non-test changes made during the port
- `loop/fake/scenarios/six_rounds.yaml`: v003–v006 activations now `{metric: rule_blocks, rule: read_before_post}`;
  comments in `every_state.yaml`, `skeleton_three.yaml`; docstring in `loop/fake/scenario.py`.
- `loop/explore.py`: `BASE_RESULTS_REFUSED` message and module docstring reworded for Silo; `--parallel` help
  ("fake: tasks x"); `share_one_key` (shared-key warning and `allow_shared_trial_key`).
- `loop/proposer.py`: `resolve_key` follows `SILO_API_KEY=env:NAME` when comparing keys.
- `loop/credits.py`: `team_key`; server checks use the team key.
- `collect.py` (the arm's top folder): faux engine source (`DECORUM_FAUX_TRIAL=engine`, `run_engine_trial`).
- `evaluate.sh` header usage; stale docstrings in `evolve.py`, `workspace.py`, `audit.py`.
- Silo-Bench bridge: a smoke skip record now has code `not_requested` (or `static_failed` when the format check
  failed), as `check-result.schema.json` requires.
- `loop/tests/paid/run.py`: E6 checks are now Silo team runs (see its docstring table).

## Port notes, second pass (2026-12-06)

The half-edited files were diffed against `decorum/evolver_prompt/` and kept: the helpers' changes were Silo-correct
and only needed finishing (wording, the arm's own paths, the dry run's child version).

### Deleted files
- `test_fake_lead.py`: its subject (the fake's lead trial, `LEAD_BASE_MD` and the lead patches) is gone. Replaced by
  `test_fake_silo.py` (33 cases): the fixture trial with models (checked with `e5_support.validate_results`, since
  `mode: silo` is outside the frozen schema's list), the 9 behaviour activations (rule blocks, wiring blocks,
  messages, actions) and their bounds, version and call activations, memory mode, 6 malformed activations, the
  rule-error knob, the patches (null, good, broken, non_activating, oversize, leaking: only `rulebook.py` and the
  manifest change), the plan against `BASE_SCENARIO`, and the stage 0 knobs.
- `loop/tests/fixtures/trial-lead/`: identical to the prompt arm's, read by no test once `test_fake_lead.py` went.
  `fixtures/README.md` now lists `trial-silo` and `silo-bench-stand-in` instead.

### Deleted or replaced tests inside kept files
- `test_e5_splits.py::test_q_e5_4_real_benchmark_and_datasets_py_save` deleted: it needs a SWE-bench Pro clone and
  tests `make_splits.py`, which is not ported to this arm (PLAN.md section 8).
- `test_e6_parity.py`: `..._on_the_kernel_s_scripted_trial` → `..._on_the_engines_scripted_trial`
  (`needs_silo_bench`, `DECORUM_FAUX_TRIAL=engine`). Passes after the `six_rounds.yaml` change below.
- `test_e7_commands.py`: `test_smoke_command_environment_records_and_log` →
  `test_the_check_command_environment_records_and_log`;
  `test_a_failed_or_invalid_smoke_is_exit_1_and_a_timeout_is_timed_out` →
  `test_a_failed_step_is_exit_1_and_a_timeout_is_timed_out`;
  `test_a_kernel_that_never_ran_a_trial_is_an_environment_failure` →
  `test_a_check_that_never_judged_the_version_is_an_environment_failure` (the stage 0 command is the bridge's
  `check`, not the kernel's smoke).
- `test_e7_setup_check.py`: `test_c_is_refused_by_the_prompt_evolver` → `test_c_is_refused_by_the_silo_bench_evolver`;
  new `test_a_real_backend_needs_the_silo_bench_checkout`; the rest kept with the arm's paths, the Silo base and the
  dry-run child `v001-example` (no `gate_scripts`: this arm has no `check.sh`).
- `test_e7_order_gate.py`: names unchanged; the arm's own `preregistration.md`, `splits.lock.json` path and wording;
  no `gate_scripts`. The tag `phase1-m6a` stays in the order gate.
- `test_e7_real_gate.py`: whole file rewritten, marker `needs_m6a` → `needs_silo_bench`. The three kernel-smoke
  tests (`test_q_e7_1_the_faux_lead_smoke_passes_on_the_lead_base`,
  `test_q_e7_1_a_version_the_kernel_refuses_fails_the_smoke`, `test_q_e7_7_the_smoke_timeout_is_smoke_timeout`) →
  `test_q_e7_1_the_check_passes_on_the_silo_base`, `test_q_e7_1_a_wiring_the_validators_refuse_fails_the_check`,
  `test_q_e7_7_the_check_timeout_is_smoke_timeout` (the real bridge `check` with the scripted team).
- `test_e7_real_lock.py::test_q_e7_5...`: the dry run now evaluates `v000-silo-base` on the local backend (it gave
  the prompt arm's base, which `evaluate.sh` refused with a usage error before reaching the kernel refusal).
- `test_e8_configs.py`: `test_prompt_surface_keys` → `test_silo_surface_keys` (mode `silo`, base version, limits,
  `surface.arm: both`, stage 0 smoke).
- `test_e8_handover.py`: the summed behaviour table is the Silo profile (team runs, messages delivered).
- `test_e9_analysis.py`: names unchanged; the run under test evolves `rulebook.py` (a `hear_before_finalize` rule),
  the report wording is the Silo-Bench Evolver's, and `test_behaviour_activity_of_an_arm` reads the `trial-silo`
  fixture.
- `test_e9_finalists.py`: `test_arms_are_winner_and_base_in_lead_mode` →
  `test_arms_are_winner_and_base_in_silo_mode`; versions are rulebooks, mode `silo`.
- `test_replay.py`: `test_the_replay_is_refused_by_the_prompt_evolver` →
  `test_the_replay_is_refused_by_the_silo_bench_evolver`.
- `test_fix_loop.py::test_l2_a_dry_run_launch_failure_without_a_cost_records_no_spend`: restored (deleted in the
  first pass) in its Silo form, now that `setup_check.py` is ported: part (b1) with a proposer whose launch fails
  records `exit 1` and no proposer spend.

### Non-test changes of the second pass
- `loop/setup_check.py`, `loop/order_gate.py`, `loop/finalists.py`, `loop/tests/e7_support.py`: the helpers' port,
  reviewed and finished (the arm's `preregistration.md` and `dry-run-task.md`, `BASE_VERSION` from `workspace`, the
  dry run's child `v001-example`, the check and report constants, activation `rule_blocks hear_before_finalize`,
  Silo-Bench problems on real backends, mode `silo` and the arms of the finalists, behaviour activity from
  `decisions.behaviour_rows`). The docstrings no longer claim that `--lock` writes `splits.lock.json`: no command of
  this arm writes it yet. One helper change was reverted: `e7_support.write_splits_lock` had been changed to write a
  `split_sha256` key (a lock format no command of this arm has), which broke
  `test_e8_preflight.py::test_q_e8_1_everything_the_tree_can_show_passes` (preflight reads `seed_string`); it writes
  the prompt arm's `seed_string` again.
- New docs: `docs/PRDs/evolver-silo/dry-run-task.md`, `docs/PRDs/evolver-silo/preregistration-template.md`.
- `loop/fake/scenarios/six_rounds.yaml`: round 2 is now
  `{proposer: {patch: non_activating, extra_line: "# written for __TREATMENT_1__ of __REPO_1__"}}` instead of the
  `leak` knob. The leak knob builds on the `good` patch, which adds the same rule as c001, so the engine's
  validators refused the duplicate (`rulebook_invalid`) where the fake stopped at the leak check; both now stop at
  `rejected:leak_task_id`.
- `loop/handover.py`: module docstring and the README text of the bundle (no c-hand author; the attempt folder's
  files; the behaviour measures).
- Comments only: `loop/config.yaml` (c000 is the Silo base; the trials block's team model and `SILO_*` variables),
  `loop/configs/pilot.yaml`, `full.yaml`, `setup.yaml` (the Silo surface; stage 0 is the bridge's check, then its
  scripted smoke). Prime comments left as they were.
- `loop/tests/fixtures/README.md`: rows for `trial-silo` and `silo-bench-stand-in`; `summary-variants` noted as kept
  from the clone and read by no test of this arm.
- `docs/PRDs/evolver-silo/PLAN.md`: decision 5 reworded; sections 8 and 9 rewritten for the port.
- `decorum/evolver_silo/README.md`: "Not ported" and "Tests" sections.

## Port notes, third pass (2026-12-07)

The open items of the second pass, done at the user's request ("let's do them all"). The splits lock follows the
user's choice: it names Silo-Bench's own frozen split.

### Non-test changes of the third pass

- Splits lock: `silo/make_datasets.py --sets <sets.json> --lock` writes `splits/splits.lock.json` once, after the
  datasets: `split_sha256` (from `sets.json`), `sets_sha256` (the bytes of `sets.json`), `sets_file`, `n_agents`, the
  training and held-out task types, the generator seeds, `--limit`, `script_commit`, `created_at`, and per split the
  dataset file's name, hash and size. Refused without `--sets`, with `--only`, when the lock exists (also with
  `--force`), when `split_sha256` is not 64 hex, and when a locked set is empty.
- `loop/preflight.py`: the lock's `split_sha256` and `sets_sha256` must be 64 lowercase hex; `preregistration.md`
  must state the lock's `split_sha256` (with `guides_commit`).
- `loop/order_gate.py`: `silo_sha256` in both signatures (`SIGNATURE_KEYS`); `signature_problems(..., env=)` compares
  it with `silo.bridge.engine_hash(env)` and reports a hash it cannot read. `preregistration-template.md` has the
  `silo_sha256` lines, the A2 header names `make_datasets.py --lock`, the A3 row is `silo_sha256`.
- Kernel leftovers in the proposer: `proposer.py` has no `DEPS`, no `DECORUM_NODE_MODULES`, no `Launch.node_modules`;
  `kernel_mount_point` became `after_session(cleanup_fn=None)`; `container_command(cfg, ws, inner, *, env_file,
  network, egress_ip)`. `evolve.py` and `setup_check.py` build `Launch` without it; `workspace.py` lost
  `KERNEL_PACKAGES`. The Q-E4-10 probe (`loop/tests/fixtures/e4/probe_cli.js`, `loop/tests/paid/run.py`) writes to
  the guides, the evolver and the parent version (check key `writes_to_evidence_guides_evolver_parent_fail_read_only`).
- `loop/promote.py`: Silo text; the parent is looked up only in `decorum/evolver_silo/versions/`.
- `collect.py`: `Evaluation.adopt_or_compare_engine` refuses trials or a job record naming another Silo-Bench engine
  (`summary.silo.sha256`, the job config's `decorum.silo.sha256`; a zero hash, `NO_ENGINE`, is ignored). With
  `DECORUM_FAUX_TRIAL=engine` a fixture copy (a `"rule_error"` entry) now names no engine (`NO_ENGINE`): the full
  run showed the fixture's recorded hash differs from the engine the call's other trials ran on, so the new check
  refused the call. Prime resume removed:
  `plan(attempt)` returns `(job, tasks)`, `start` and `run_job` lost the Prime argument; comments reworded. The
  launcher variables of the other arms are still dropped from a job's environment.
- Fake backend: the trial knob `rule_invalid_on` and the scenario code `V` give a rule-invalid trial (reward 0,
  `valid: false`, `validity: rule_invalid`, `rule_errors: 1`, outcome `invalid`, no activations), the same as a faux
  rewards entry `"rule_error"`; `rewards.py` maps it to that entry, and its stale lead paragraph is replaced.
- Prime removed: `evolve.validate_config` refuses `backend: prime` ("backend must be local, faux or fake");
  `backend.py`'s results check; `explore.py` (`PRIME_CONCURRENCY_ENV` gone, `say_parallel`, the replay label is
  `local`), `explore_finalists.py` (`sandbox_h` is always 0, kept for the CSV format), `supervise.py`; the Prime
  comments of `config.yaml` and `configs/*.yaml`; conftest's unused `needs_prime` marker.
- Docstrings: `evolve.py` (module, `Stage0Context`, `_request`, `_st_stage0`: Silo-Bench's stage 0 check, `--mode
  silo`), `explore.py` usage line, `explore_finalists.py` (`test`, `_repo_of`), `grading.py` (no `tests.md` here).
- New fixture: `loop/tests/fixtures/datasets/silo-fixture-6.json` and `silo-tasks/` (made by `make_datasets.py
  --instances` from Silo-Bench's `benchmarks/<type>_n5.json` for I-01, I-02, II-11, II-12, III-21, III-22);
  `explore_smoke.yaml` makes the base fail `I-01_s0` and `I-02_s0` and pass the rest; the README's free fake run uses
  it with `SILO_TASKS_DIR` instead of `SWEPRO_DIR`. (Four tasks were too few: an explore run's noise health needs
  `gates.sentinels_always`, 3, always-pass tasks.)
- `loop/replay.py` and `try-proposer.sh`, the user's choice of source (an earlier Evolver run): the refusal and
  phase 1's forum replay are replaced by the replay of an earlier run of this arm (`--run`, PLAN.md section 8).
  `load_source` reads the run (`state.json`, `config.yaml`, `task_classes.json`, its noise calls `noise-1` ..
  `noise-<n>`, each complete and not stopped, and `candidates/c000/version`); `recorded_trials` takes each call's
  trials from its `results.json` (re-rooted under the call's `jobs/`) and the team's models and thinking.
  `ReplayBackend` takes trials per call (`calls`) and per-call model variables (`call_env`), replays every attempt
  of a call, and runs collect.py's `check_summary` and the engine check on each trial; the list form that
  `explore.py --base-results` uses still works. The configuration is the earlier run's (`build_config(base, args)`;
  `DEFAULT_CONFIG` gone); `host/explore/base.json` and `settings.json` are copied; the noise remedy uses
  `decisions.class_minimums`. The stub session runs `silo/check_version.py`. The report gains the size table,
  Silo-Bench's stage 0 check and the replayed calls with their engines.
- Docs: `PLAN.md` sections 1, 7, 8, 9, 10; the README's datasets, free runs, "Not ported" and "Tests"; the fixtures
  README.

### Tests added or changed in the third pass

- `test_silo_surface.py`: `test_make_datasets_lock_records_the_silo_bench_split_and_the_files`,
  `test_make_datasets_lock_needs_the_whole_sets` (parametrized), `test_make_datasets_lock_refuses_sets_without_a_frozen_split`.
- `test_e7_order_gate.py`: runs with the stand-in bridge; `GOOD1` has `silo_sha256`; malformed cases "missing
  silo_sha256" and a short one; `test_signature_silo_sha256_must_be_the_engines`.
- `test_e8_preflight.py`: the stand-in bridge and a Silo lock; `test_q_e8_1_a_lock_that_names_no_silo_bench_split_fails`.
- `test_e7_real_lock.py`: Q-E7-2 uses the stand-in bridge. `e7_support.py`: `SPLIT_SHA256`, a Silo lock,
  `silo_sha256` in `sig1`. `conftest.py`: `STAND_IN_ENGINE_HASH`.
- `test_e5_collector.py`: an engine case in the summary parametrize;
  `test_q_e5_2_a_job_record_naming_another_engine_is_refused`. `test_e6_faux_engine.py`: the rewards-file test
  checks that the fixture copy names no engine and the engine's trial names `bridge.engine_hash()`.
- `test_fake_silo.py`: `test_the_rule_invalid_knob_gives_what_a_raised_rule_gives` (fake and faux).
  `test_e6_parity.py`: the rewards builder maps `rule_invalid_on` and `V` to `"rule_error"`.
- `test_e6_calibrate.py`: `test_calibrate_measures_silo_team_runs`.
- `node_modules` removed from `test_e4_codex.py`, `test_e4_proposer.py`, `test_e4_container.py`,
  `test_explore_core.py`, `test_silo_keys.py`, `test_e4_workspace.py` (Q-E4-3 uses `proposer.after_session`).
- `test_replay.py`: rewritten for the earlier-run replay. Kept: the two `select_trials` tests and the
  `needs_phase1_jobs` test (explore.py's `--base-results` still uses those pieces). Gone:
  `test_the_replay_is_refused_by_the_silo_bench_evolver` and the old configuration test. New or rewritten:
  `test_the_earlier_runs_noise_trials_become_the_replays_noise_run_and_round_1_reaches_the_end_of_stage_0` (a
  fake-backend run replayed with the stand-in bridge; the earlier run's files are unchanged),
  `test_an_earlier_run_without_a_complete_noise_run_is_refused`,
  `test_a_trial_of_another_silo_bench_engine_is_refused_by_the_collector`,
  `test_the_noise_calls_must_be_the_ones_the_earlier_configuration_makes`,
  `test_an_earlier_run_with_too_few_never_passed_tasks_starts_no_round` (05 XP-13),
  `test_codex_is_refused_until_the_proposer_module_supports_it` (`codex_supported` forced off),
  `test_config_is_the_earlier_runs_with_the_replays_proposer`, `test_the_stub_session_runs_this_arms_check_version`.
- Prime: `test_e8_configs.py` `test_only_the_backend_line_differs_from_prime` →
  `test_the_configs_run_on_the_local_backend_and_prime_is_refused`; `test_explore_core.py` expects `prime` refused;
  `test_e5_launch.py` calls `run_job` without the Prime argument.
