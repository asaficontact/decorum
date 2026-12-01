# 06 — Implementation plan

Status: draft for implementation · Phase 2 (Evolver).
Each milestone ends with every listed test green and a git tag `evolver-e<N>`. Test ids (`Q-E<N>-<n>`) are
defined in `07-test-plan.md`. Work-item ids are `WE<N>.<n>`. Requirement ids (`EA-`, `CLS-`, `SEL-`, `G0.` to
`G3.`, `CP-`, `ACC-`, `SIM-`) are those of `02-architecture.md` and `03-gates-selection-and-acceptance.md`;
`EV-` ids are the product requirements of `01-prd.md`, `EP-` ids those of `04-proposer-and-evidence.md`, and
`XP-` ids the protocol steps of `05-evaluation-protocol.md`. This plan defines no schema, no clip limit and no
protocol rule: `02` is the source for schemas, commands and keys, `04` for `trial.md`, `05` for the splits,
the setup check and the test. Phase 1 ids (`M`, `W`, `WC`, `Q-M`, `E-`) are those of
`../phase-1-kernel-rules-rulebook/`. How the two teams split and join is in `../parallel-work-plan.md`.

File paths are relative to `decorum/evolver/` unless they start with another folder. Reference code:
**HW2** = `ai4ai-homework-2`, **HW1** = `hw1/part2 - alphaevolve`, **HE** = `HarnessEvolution` (full paths, line
ranges and known bugs in `08-reference-code.md`). COPY = take as is; ADAPT = take and change; NEW = no source.
Estimates are engineer-days for someone who has read `02` and `03`. They are estimates from the size of the
work and the reuse map, not measurements. Dollar figures are planned figures unless a line says "cap",
"hard cap" or "at most"; the caps themselves are in `02` section 7.

Words: a **pass** is one run over all tasks of a split; an **attempt** is one trial of one task; `--attempts N`
means N attempts per task.

---

## 0. Order and dependencies

```
                 +--> E2 gates, select, simulation ---+
E0 ---> E1 ------+--> E3 digest, render --------------+--> E6 --------> E7 --------> E8 --------> E9
(= MC)  archive, +--> E4 workspace, real proposer ----+   real trials   real gate,   noise run,   finalists,
joint   fake,    +--> E5 evaluate.sh, collector, -----+   (phase1-m4)   setup check  rounds       test
        skeleton      splits (dry launch: phase1-m3)                    (phase1-m6a) (phase1-m6a) (phase1-m6)
```

| Step | Outcome | Needs from phase 1 | Costs money |
|---|---|---|---|
| E0 | Contracts and fixtures frozen (joint; the same milestone as MC) | Done together | No |
| E1 | Archive, fake backend, fake proposer, loop skeleton with resume, caps, holds and `raise-cap` | `phase1-contracts` | No |
| E2 | Selection, all gates, acceptance rule, manual promotion, acceptance simulation, minimum detectable effect | `phase1-contracts` | No |
| E3 | Evidence: attempts, `trial.md`, index, history, rule-activity table | `phase1-contracts` | No |
| E4 | Proposer workspace as an exported copy, container isolation, real session, prompt | `phase1-contracts` (gate and version script stubbed) | One session, at most $10 |
| E5 | `evaluate.sh`, `collect.py`, the Prime launch, splits, the loop on the faux backend | `phase1-contracts`; `phase1-m3` for the dry launches (Q-E5-5 (a), Q-E5-7) and for the real split files (the whole-benchmark dataset file and `datasets.py save --dir`, W3.9); `phase1-m4` for Q-E5-5 (b) | No |
| E6 | Integration with real trials (unlocked results, EA-39); full parity of fake and faux | `phase1-m4` | At most $25 |
| E7 | Integration with the real gate; the setup check, which includes the agent's dry run | `phase1-m6a`; the tagged artefact "draft guides, Q-M6-8 green" | Integration at most $40; setup check at most $60 (hard cap); comparison canaries about $15 (run in E8) |
| E8 | Noise run, comparison rulebooks frozen, rounds, manual promotion | `phase1-m6a`; kernel locked; Q-M6-5 green; `c-hand` from W6.7 before round 1 | About $150 + $390 (pilot: about $90 + $195) |
| E9 | Finalists, test, report data | `phase1-m6`; `describe_only` | About $180 + $540 (pilot: about $60 + $180) |

- E2, E3, E4 and E5 touch different files and run in parallel after E1.
- The Evolver runs only against `phase1-m4` or later. Before that it runs on fixtures, the fake backend and the
  faux backend.
- The Evolver team does not edit the kernel, the prompts, `run_baseline.sh`, `datasets.py`, the Pier adapter,
  `check.sh`, `new_version.sh` or the contract files. It requests changes (`../parallel-work-plan.md` section 7).

Rules for every milestone:

1. A milestone is tagged only when its tests pass and all earlier Evolver tests still pass.
2. Every free test runs under `base_forum/scripts/test_all.sh` with no key, no network and no Docker. No test
   is skipped: tests that need a later phase 1 tag are deselected by marker until that tag is merged (`07`
   section 2). The container of E4 is tested free for the command it builds; its live tests need Docker and
   run by hand like the paid tests, with a cap of $0 where no model is called.
3. A paid test runs only by its own command, with the cost cap stated in `07`, and its spend is reported.

---

## E0 — Contracts and fixtures (days 1–2, joint; = phase 1 MC)

**Goal.** Freeze every contract the two teams share, with fixtures both test against. **Entry:** none.

The joint group is the kernel owner and Evolver engineer A. The work items are phase 1's WC.1 to WC.7; the
table lists the Evolver team's part of each. Engineer B starts WE0.5 and WE1.1 on day 1: they need only the
schemas of `02`.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE0.1 | Review `trace.schema.json` (WC.1) as its consumer. Confirm it carries what the loop reads: `validity`, `rule_errors`, `rule_mode`, `rules.<key>.by_hook.<hook>.{evaluations, allow, refuse, defer, notify, route, errors}` (TR-5), the TR-4a fields on every rule-decision event, and one `.jsonl` per `sessions/<agent>/` (WC.5). Counts are per handler return, and the fold counts `also_refused` and `also_deferred`. Review `contracts/layouts.md` (WC.3, WC.5) and `contracts/hook-status.md` (WC.2) the same way. In `layouts.md` check the items the loop builds on: how a task id resolves to its instruction text and metadata (repository, language, reference-patch size); the `kernel.lock` format; the output of `hash kernel` and `hash version`; the job folder and reward file locations; and `contracts/hook-effects.json`, the hook-to-effects table | none (review of `decorum/kernel/test/trace.schema.json`, `contracts/layouts.md`, `contracts/hook-effects.json`) | `03` G1.5; `02` EA-5; `04` EP-13, EP-19 to EP-21 | 0.75 | Q-MC-1, Q-E0-2, Q-E0-4 |
| WE0.2 | Write `results.schema.json` and the `evaluate.sh` and faux-backend sections of `cli.md` (WC.4): every flag of E-15 (among them the per-rule `--rule-mode`, `--allow-unlocked` and `--dry-run`), exit codes, the incremental `results.json` with its `unlocked` field, its models and thinking levels and the source of `infra_reason`, the faux rewards file (keyed by version hash, with an optional activation override, WE5.7). `<dataset>` is a dataset file path. Check that every call in `02` sections 6.3 and 6.6 and in `05` XP-22 is expressible. Review phase 1's launcher section of `cli.md` (`run_baseline.sh` and the adapter: version, task list, concurrency, rule mode, dry run, job folder) and its `check.sh --workspace` text | `contracts/results.schema.json`, `contracts/cli.md` (two sections) | E-15, E-15a, E-16 | 0.75 | Q-MC-1, Q-E0-3 |
| WE0.3 | Contribute fixtures (table below) and check all of them against the schemas | `contracts/fixtures/` | NEW | 0.5 | Q-E0-1, Q-E0-2 |
| WE0.4 | Skeleton (WC.7): `loop/` and `loop/tests/` with a `conftest.py`; the pytest line in `test_all.sh`; CODEOWNERS rows for `evaluate.sh`, `collect.py`, `loop/`, `splits/`; `.gitignore` check | `loop/`, `loop/tests/conftest.py` | NEW | 0.25 | Q-E0-1 |
| WE0.5 | Evolver-only test fixtures, not contracts: two dataset files in the frozen format (2 and 20 tasks, made-up ids, with task text and metadata resolvable as `layouts.md` says), `summary.json` variants for the activation gate. The stand-in `kernel.lock` takes its format from the contracts fixture `kernel.lock`; a test that runs faux writes it with `kernel_sha256` = `hash kernel` of its tree (`contracts/cli.md` section 6) | `loop/tests/fixtures/` | NEW | 0.5 | used from Q-E1-3 on |

Fixtures the Evolver team contributes or checks (WC.6; all under `contracts/fixtures/`):

| Fixture | Content | Written by | Evolver team's check |
|---|---|---|---|
| `trial-decisions/` | A whole trial folder: `agent/decorum/summary.json`, `forum.jsonl`, `sessions/manager/<x>.jsonl`, `sessions/<member>/<x>.jsonl`, with a refusal, a deferral, a notification, a routing change and one double refusal (two rules refuse the same action) | Kernel owner | `by_hook` counts equal the folded events; adds `verifier/reward.json` and a decoy `verifier/test-output.txt` used to prove that verifier output is never copied |
| `trial-rule-error/` | The same layout with one `rule_error`, `rule_errors: 1`, `validity: rule_invalid` | Kernel owner | As above |
| `results-complete.json` | Two tasks, two attempts, `complete: true`, one `passed`, one `failed`, one `invalid`, one `infra_error` with `infra_retries: 1` | Engineer A | Validates; `trial_dir` values point at the two trial fixtures |
| `results-incomplete.json` | The same call after its first trial: `complete: false`, `stopped: null` | Engineer A | Validates |
| `check-result.json` | One gate result with a passed step and a failed static step carrying `file`, `line`, `key` | Kernel owner | It is a usable repair-turn input (`02` section 9.2) |
| `v900-fixture/` | One version folder that satisfies V-1 and `manifest.schema.json` | Kernel owner | Loads in the fake backend |
| `faux-rewards.example.json` | The rewards file of E-15a | Engineer A | Parsed by Q-E0-3 |
| `kernel.lock` | A fixture lock file in the frozen format | Kernel owner | Read by the loop's stand-in and by Q-E0-4 |
| `../hook-effects.json` (in `contracts/`, not a fixture) | The hook-to-effects table for the 20 hooks | Kernel owner | `loop/hook_effects.json` is generated from it and a test compares the two (Q-E0-4) |

Faux backend behaviour agreed at E0 and written into `cli.md`:

- Before `phase1-m4` each trial is a copy of `trial-decisions/`; a trial marked `rule_error` is a copy of
  `trial-rule-error/`. From `phase1-m4` it is the kernel's scripted trial with the given version (E-15a).
- `DECORUM_FAUX_REWARDS` names a JSON file keyed by version hash (or `"*"` for any version), then task id to a
  list with one entry per attempt (format frozen in `contracts/cli.md` section 6). An entry is `1`, `0`,
  `"rule_error"`, `"infra_error"` (every run of that trial) or `"infra_error_once"` (the first run only, so
  `--retry-infra` can be tested). A task or attempt that is not listed gets `1`.
- `cost_usd: 0`, `grade_source: "faux"`, no kernel-hash refusal, no host lock. `results.json` has the frozen
  schema and is rewritten after each trial, as for a real backend. The kernel-hash refusal and
  `--allow-unlocked` concern non-faux backends only (EA-39).

**Exit:** Q-MC-1 and Q-E0-1 to Q-E0-4. Tag `phase1-contracts` (the one tag both teams branch from).
**Runnable:** validation of every fixture. **Cost:** none.

---

## E1 — Archive, fake backend, loop skeleton

**Goal.** A loop that runs whole rounds on fakes, survives a kill at any state, cannot overspend, and stops
for a hold. Gate outcomes are scripted by the scenario until E2. **Entry:** `phase1-contracts`.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE1.1 | `Archive`: `allocate` by directory scan and `state.next_candidate` (EA-11), atomic writes (EA-10), `meta.json`, `state.json`, `decision.json` written once (EA-12), `add_attempts` with the idempotency key (EA-14), EVOLVE-only guard | `loop/archive.py` | HW2 `hw2/loop.py` `Archive` (ADAPT; its id is a count of meta files: do not inherit); HE `orchestration.py` `_write_json_atomic` (COPY); HE `session.py` `_next_loop_index` (ADAPT) | 1.0 | Q-E1-1, Q-E1-2 |
| WE1.2 | Configuration and `evolve.py init`: load `config.yaml`, freeze the copy and its hash, write `state.json`, seed `c000` (EA-4, EA-33) | `loop/config.yaml`, `loop/evolve.py` | NEW | 0.5 | Q-E1-1, Q-E1-9 |
| WE1.3 | `Backend` interface: `EvalRequest`, `EvalResult`, process-group runner with timeout (EA-16), exit-code table (EA-17), `results.json` reader with a required-field check, `host_lock` (EA-28), `evaluate_pair` (EA-29), a cap on the total concurrency of the calls of one window (EA-52), and one line appended to `host/fingerprints.jsonl` after every `evaluate.sh` call (`02` section 5.16; it feeds the hold `model_changed`, EA-46) | `loop/backend.py` | HW2 `hw2/evaluate.py` `evaluate` (ADAPT; drop `check=True`); HE `gate.py` `EvaluateFn` (ADAPT) | 1.0 | Q-E1-7, Q-E1-9, Q-E1-13 |
| WE1.4 | `FakeBackend` with every knob of `02` section 6.5 and the scenario files. The simulation runs this same class in memory (a mode of it), not a second fake | `loop/fake/backend.py`, `loop/fake/scenarios/*.yaml` | HE `gate.py` `EvaluateFn` seam; HW1 `oe_support.py` `MockLLM` (INSPIRATION) | 1.0 | Q-E1-3, Q-E1-7 |
| WE1.5 | `FakeProposer` with its knobs (`no_change`, `oversize`, `leak`, `bad_plan`, `missing_heading`, `touch_outside`, `modify_evidence`, `fail_then_repair`, `timeout`, `no_cost_field`, `launch_failure`) and the six patches of `04` section 13 (EP-36, EP-37) | `loop/fake/proposer.py`, `loop/fake/patches/` | HW1 `MockLLM` (INSPIRATION) | 0.5 | Q-E1-3 |
| WE1.6 | The round state machine of `02` section 4: states, markers, `run` that always resumes, the crash table (EA-14) with its noise rows, the checks before paid states (EA-13), start-up consistency (EA-15), stop conditions (EA-27), run lock (EA-30). Every state writes its files in a fixed order, with `result-N.json` (or the state's marker) last (EA-45). Before the stage 2 calls start, the sentinel tasks, the cursor and `full_passes_started` are persisted in one atomic write (`full_start`, EA-45). The noise run is `noise.passes` separate one-pass calls (EA-49). A run paused by a hold exits with code 4 (EA-46). Every command takes `--run` | `loop/evolve.py` | HW2 `evolve.py` `main` (ADAPT); HE `session.py` `step` and HW1 `evaluator.py` `cascade_evaluate` (INSPIRATION); HE `orchestration.py` `run_evolution` crash handling (ADAPT) | 1.5 | Q-E1-3, Q-E1-4, Q-E1-9 |
| WE1.7 | Spend: `archive.charge` with entry replacement and the never-zero rule (EA-20, EA-25), trial cost fallback (EA-24), admission and caps (EA-21, EA-22, EA-26), polling during a call (EA-18). Every stage reserve is the planned number of trials times `fallback_trial_cost_usd` (1.5), not a fixed dollar figure. The money for the finalists and the test is reserved before the rounds: a round is admitted only if the money left, less that reserve, covers the round's reserve (`reserved_final_usd`, EA-50). A validation or test call is capped at the smaller of its arm cap and the money left divided by the arms remaining (EA-41) | `loop/archive.py`, `loop/evolve.py` | HE `orchestration.py` `_CostTracker` (ADAPT); HW2 `loop.py` `spent` (ADAPT; it omits canary cost) | 0.75 | Q-E1-5, Q-E1-6, Q-E1-8 |
| WE1.8 | `evolve.log`, standard output lines, `status` (EA-36 to EA-38), which also shows a hold and the reserved money | `loop/evolve.py` | NEW | 0.25 | Q-E1-10 |
| WE1.9 | Holds and caps as commands (EA-46, EA-50). `state.hold {reason}`: set when a fingerprint shows a returned model id that differs from the recorded one (`model_changed`), when a noise-run health check fails (`noise_health`), and when the drift trigger fires (`sentinel_drift`, WE2.7); checked before every round and before the states the table of EA-46 names; a paused run exits with code 4; cleared only by `evolve.py release-hold --reason "..."`. `evolve.py raise-cap --usd X --reason "..."`: the only way to raise the run cap (`state.run_cap_usd`) after `init`; it writes the new cap and the reason to the log and to the list of deviations | `loop/evolve.py`, `loop/archive.py` | NEW | 0.5 | Q-E1-12, Q-E1-13 |

**Exit:** Q-E1-1 to Q-E1-14. **Runnable:** `evolve.py init`, `run`, `status`, `raise-cap`, `release-hold` on
`backend: fake` and `proposer.kind: fake`; kill it anywhere and run again. **Cost:** none.

---

## E2 — Selection, gates, acceptance, simulation

**Goal.** Every decision of `03` as pure, tested code, wired into the loop. **Entry:** E1.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE2.1 | `classes`, `score`, `select_parent` with the stall and exhaustion rules (CLS-1 to CLS-6, SC-1 to SC-3, SEL-1 to SEL-6); exact fractions. "Never passed" for a treatment task pools all attempts of the parent and of all its ancestors (CLS-6). A flagged version's score is the mean over its fresh passes only; the base's is the mean of its noise passes; a drift re-run of a parent counts as a score pass of it (SC-1). Only rejections at stage 1 or later count toward a stall | `loop/select.py` | HW2 `evolve.py` `select_parent` (ADAPT; no source has a stall rule) | 0.75 | Q-E2-1, Q-E2-2 |
| WE2.2 | `pick_preservation`, `pick_sentinels` with the cursor (PRES-1, SENT-1 to SENT-3): 5 parent trials, 2 on the candidate's treatment tasks and 3 on rotating always-passed tasks, from an order fixed once over all 20 tasks | `loop/select.py` | NEW | 0.25 | Q-E2-3, Q-E2-19 |
| WE2.3 | Stage 0 driver and the structural checks: G0.1 to G0.5 and G0.9, all findings reported, first-finding order, one repair turn, merged `check-result.json` | `loop/gates.py` | HW2 `evolve.py` `_changed_text` (ADAPT: skip tests, add the rulebook key diff); HW2 `loop.py` `unchanged` (ADAPT) | 0.75 | Q-E2-4, Q-E2-5 |
| WE2.4 | Leak scan G0.7 over added lines. `leak.py` loads the task text of all three splits on the host, resolving each task id as `contracts/layouts.md` defines, and never returns held-out text: VALIDATION and TEST matches get the reduced message. The rare-token check (`01` EV-72) is P2 and is not scheduled here | `loop/gates.py`, `loop/leak.py` | HE `evolvers/shared/leakage_audit.py` `audit`, `parse_added_lines`, `_token_spans` (ADAPT: the module's whitespace tokeniser and boundary class are replaced by the G0.7 tokeniser, lowercase runs of `[a-z0-9_]`); HE `orchestration.py` `_collect_recoverable_spans` (ADAPT: task text only) | 0.75 | Q-E2-6 |
| WE2.5 | `validate_check_plan` (CP-1 to CP-7). Two forms and no other: appearance (effect `refuse`, `defer`, `notify` or `route`, `min_count` at least 1, and by CP-7 the parent's count for that rule, hook and effect below `min_count` in every traced attempt of the parent itself on each treatment task; detail code `expected_vs_parent`) and removal (effect `refuse` or `defer`, `max_count` 0, valid only if the parent's count is at least 1 in every traced attempt on that task). `allow` is refused. `loop/hook_effects.json` is generated from `contracts/hook-effects.json` and checked against it | `loop/gates.py`, `loop/hook_effects.json` | HW2 `evolve.py` `check` lines 302–334 (ADAPT: no `preservation_task`, 0 of k for both tasks) | 0.75 | Q-E2-7, Q-E2-17 |
| WE2.6 | Canary gate and `activation` (G1.1 to G1.5), evaluated against the plan's form | `loop/gates.py` | HW2 `evolve.py` `check` lines 336–353 (ADAPT) | 0.25 | Q-E2-8 |
| WE2.7 | Stage 2: sentinel call, early abort, drift trigger, parent re-run, `pair` (G2.1 to G2.8). A treatment task the parent passes as a sentinel is marked flaky and cannot be a fix (SENT-3). Drift trigger on the always-task sentinels (G2.6): 2 or more flips in one round, or a cumulative pass rate, counted per parent, below 80% after at least 9 trials; it sets `state.hold` with reason `sentinel_drift` (WE1.9, EA-46) and starts the full re-run of the parent | `loop/gates.py`, `loop/evolve.py` | HE `gate.py` `_task_passed`, `_passed_strict`, `_paired`, the cannot-decide guard of `run_gate` (ADAPT) | 1.0 | Q-E2-9, Q-E2-10, Q-E2-19 |
| WE2.8 | `decide`: ACC-1 to ACC-4 with unknowns, G3.1 to G3.5, every outcome string of `03` section 7, the `summary` sentence. ACC-2 against the plan's form. A fix repeats only if its confirmation trial passes and shows the expected decision signature. The confirm call also re-runs always-passed tasks left unscored by the full pass; an unscored confirm trial is retried once before the candidate is voided; `meta.confirm {tasks[], skipped}` records the call | `loop/gates.py` | HE `gate.py` `_stage2_doc` (ADAPT into `decision.json`); HE `attribution.py` `attribute_prior_manifest` (ADAPT for ACC-2) | 1.0 | Q-E2-11, Q-E2-12, Q-E2-15, Q-E2-21 |
| WE2.9 | Replace the scripted outcomes of E1 with the real gates; the fresh pass with `state.fresh_pending` (EA-51), one retry, and exit 3 during it handled as: the version stays flagged, is scored on what it has, and the run stops with reason `budget`; `readjudicate` (EA-8); the manual command `evolve.py promote <cNNN>` (`02` section 10, EA-33 to EA-35): no commit at RECORD, no pending list, a commit on branch `evolver/main` after the rounds; refused with exit 2 while the rounds are running | `loop/evolve.py`, `loop/archive.py` | HE `worktree.py` commit and pin code (INSPIRATION) | 1.0 | Q-E2-14, Q-E2-16, Q-E2-20 |
| WE2.10 | Acceptance simulation. The Evolver team creates `reference_model.yaml` with the design-review parameters: 20 tasks, of which 10 stable-pass (p = 0.97), 4 stable-fail (p = 0.03) and 6 flaky (p drawn uniformly from 0.3 to 0.7); fix-2 raises one stable-fail and one flaky task to 0.9; fix-3 adds a second stable-fail task; harm-2 drops two stable-pass tasks to 0.3; trade is fix-2 with harm-2. The Monte Carlo runs on the real `select.py` and `gates.py` and reports false accept and power for three scenarios: a base parent with 5 passes; the pilot base with 3 passes; a flagged (second-generation) parent. It models stage 3 exactly as G3.2 (R17), the sentinel split and the two check-plan forms; the report of SIM-4; the 15% finding of SIM-5; same seed, same figures, with no tolerance against the design-review figures (SIM-6) | `loop/tests/sim/`, `loop/tests/sim/reference_model.yaml` | NEW | 1.25 | Q-E2-13 |
| WE2.11 | Minimum detectable effect. Write the paired bootstrap of `loop/finalists.py` now (the two-sided 95% percentile interval of `05` section 11; moved forward from WE9.3) and a simulation that uses it: 30 tasks drawn from `reference_model.yaml`, effects that differ between tasks, 3 passes per arm and the pilot's 2, 80% power. The figure replaces the placeholder "<MDE from E2>" in `05` sections 11, 13, 17 and 19, in `01` section 11 and wherever else the MDE is quoted | `loop/finalists.py` (bootstrap only), `loop/tests/sim/` | NEW; ADAS `bootstrap_confidence_interval` (INSPIRATION, `08` section 4) | 0.75 | Q-E2-22 |

**Exit:** Q-E2-1 to Q-E2-22. **Runnable:** whole rounds with real decisions on the fake backend;
`readjudicate`; `promote` in a scratch repository; the simulation and the MDE. Their figures go to the project
owner and replace the design-review figures (11%, 58%, 73%, 2%; 11 and 14 points) in every document; until
then those are quoted only as "design-review simulation, not reproduced". If null false accept exceeds 15% in
any of the three scenarios, the owner decides before E8. Done for the acceptance figures (Q-E2-13, seed
20261201, 20,000 rounds per cell, `loop/tests/sim/reports/acceptance.json`): null false accept 2.2% (A), 5.9%
(B), 0.3% (C), none above 15%; power 55.4%, 56.5%, 40.1% (fix-2) and 79.0%, 73.7%, 58.4% (fix-3); harm-2 0.4%,
1.2%, 0.1%; trade 13.4%, 12.5%, 7.7% (`03` section 8). **Cost:** none.

---

## E3 — Evidence: digest and render

**Goal.** The evidence layout of `02` section 2.2, exactly, from trial folders. **Entry:** E1.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE3.1 | `write_attempt`: copy only `summary.json`, `forum.jsonl` and each agent's one `.jsonl` (flattened to `sessions/<agent>.jsonl`); scrub absolute host paths from the copied files (replaced by `<trial>/...`; `04` EP-43), because the evidence is copied into the workspace; write `attempt.json` with `source.attempt_index` (EA-5, EA-14, EA-19) | `loop/digest.py` | HW2 `hw2/evaluate.py` `collect` (ADAPT: every attempt, no `tests.txt`) | 0.75 | Q-E3-2, Q-E3-7 |
| WE3.2 | `render_trial(attempt.json, sessions)`: `trial.md` with the seven sections of `04` section 6.1, the Signals section printed as one full line; the clip limits of EP-22 (600, 400 and 300 characters), the 50,000-byte budget and its reduction (clip, then one middle-drop; EP-23, EP-24), and the line pointers of `04` section 6.2 | `loop/digest.py` | HW2 `hw2/trace.py` `render_markdown` and `clip` (ADAPT to schema 2) | 1.0 | Q-E3-3 |
| WE3.3 | `write_task_md`, `write_index`, `write_history`, `write_task_classes`; rebuilt from disk, same input same bytes | `loop/digest.py` | HW2 `loop.py` `write_summary` (ADAPT); HE `history.py` (INSPIRATION) | 0.75 | Q-E3-4 |
| WE3.4 | Layout checker used by tests and by `status`; refusal of any dataset other than EVOLVE | `loop/digest.py`, `loop/archive.py` | NEW | 0.25 | Q-E3-1, Q-E3-5 |
| WE3.5 | `failure_digest` and `candidates_table` (`04` sections 7.3 and 7.4; EP-28, EP-32, EP-33), and the on-demand session render `render_session.py` (`04` section 8; EP-29 to EP-31) | `loop/digest.py`, `loop/render_session.py` | HW2 `hw2/trace.py` `clip` (ADAPT) | 0.5 | Q-E3-6 |
| WE3.6 | `write_rule_activity`: a table of rule decisions by rule, hook and effect, per pass and in total, generated from the `summary.json` files of a version's attempt folders. Used for the hand-over to phase 1 (WE8.2) and for report table T11 | `loop/digest.py` | NEW | 0.25 | Q-E3-7 |

**Exit:** Q-E3-1 to Q-E3-7. **Runnable:** a fake run produces evidence a person can read. **Cost:** none.

---

## E4 — Workspace and real proposer

**Goal.** A real proposer session that can do its job and nothing else: an exported copy of the repository,
inside a container. The git-worktree design is dropped. **Entry:** E1. `new_version.sh` and `check.sh` do not
exist before `phase1-m6a`; until then `Backend.new_version` and `Backend.check` use the fake implementations
behind the frozen CLI contract.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE4.1 | `create`: the workspace as an exported copy assembled by the host (`02` section 9.1, EA-47). `git archive` of the lock commit for `decorum/kernel`, `decorum/prompts` and the readable `decorum/evolver` paths (`guides/` and `reference/` taken at `state.guides_commit`, frozen at `init`, EA-43; `contracts/`, `check.sh`, `new_version.sh`, `kernel.lock`); the parent's version folder, and `v000-base` when it is not the parent (the gate needs both), copied under `decorum/versions/`; the child made from the parent by `new_version.sh`; then `git init` and one commit, so the proposer and the host can diff. Not in it: the project's git history, any other `versions/` folder except those in the evidence, the comparison rulebooks (`c-hand`, `c-star`, `c-open`), loop code, splits, runs. `evidence/` is a copy of the finished candidates (hard links where the file system allows, never symbolic links). `out/`, `TASK.md`, `render_session.py`; `remove` | `loop/workspace.py` | HE `worktree.py` `_git` (COPY); `create_sparse_harness_worktree` (INSPIRATION for the remove-on-failure block only); HW2 `loop.py` `fill_workspace` (ADAPT) | 1.0 | Q-E4-1 |
| WE4.2 | `changed_paths` on the workspace's own one-commit repository, `diff_guard`, `evidence_digest`, `snapshot` (EA-32 e); `collect_hook_requests` from `out/hook-requests/` and filing by the host at RECORD (EA-44, EP-41), as files under `hook-requests/` on branch `evolver/main` | `loop/workspace.py` | HE `worktree.py` `changed_paths` (COPY), `validate_harness_only` (ADAPT) | 0.75 | Q-E4-3 |
| WE4.3 | `build_env` from an allow-list with a synthetic `HOME` and `TMPDIR` inside the workspace, key-collision check, `build_command`, `run` in its own process group with timeout, `repair` by resuming the same session (EA-32 a, b, g, h) | `loop/proposer.py` | HW2 `loop.py` `run_claude_code` (ADAPT; it passes all of `os.environ` and kills only the direct child); HE `orchestration.py` `_run_editor` (ADAPT) | 1.0 | Q-E4-2, Q-E4-4, Q-E4-6 |
| WE4.4 | `parse_cost`: CLI field, then tokens with the price table, then the fallback; never 0 (EA-23) | `loop/proposer.py` | HW2 `loop.py` `claude_code_cost` (ADAPT; it prices unknown models at 0) | 0.5 | Q-E4-5 |
| WE4.5 | `proposer_prompt.md` and its rendering to `TASK.md` (`04` section 11), the repair-turn prompt (`04` section 12) | `loop/proposer_prompt.md`, `loop/proposer.py` | HW2 `proposer_prompt.md` (adapted; `loop/proposer_prompt.md` is normative, `04` section 11); no critic text | 0.75 | Q-E4-7 |
| WE4.6 | Confirm the CLI flag spellings and the shell sandbox; one real session in the container against fixture evidence, probing git objects, absolute paths, `HOME`, the environment, sibling files and the network | `loop/proposer.py`, `loop/config.yaml` | `02` section 9.2 | 0.5 | Q-E4-8 |
| WE4.7 | Container isolation (Docker, already a project dependency; EA-48). The session runs in a container with only the workspace mounted read-write; inside it `evidence/` and every repository path other than the child folder and `out/` are read-only; synthetic `HOME`; the allow-listed environment; `TMPDIR` inside the workspace; network egress limited to the model API endpoint. If the egress allow-list cannot be built, the fallback is: no `WebFetch` or `WebSearch` tools and shell network denied by the CLI sandbox setting. `meta.json` records `isolation_level` (`container`, `container_open_net` or `host_user`). A paid round is refused unless the level is `container` or `preregistration.md` holds the owner's written acceptance of the level in use | `loop/proposer.py`, `loop/workspace.py`, `loop/container/` (image definition and egress rules) | NEW; RoboPhD `build_evolution_env` and Meta-Harness `build_command` (INSPIRATION, `08` section 4) | 1.25 | Q-E4-9, Q-E4-10, Q-E4-8 |
| WE4.8 | The gate in the workspace (EA-54). The proposer's own run inside the workspace calls `check.sh --workspace`: step 2 recomputes the hash over the hash-locked paths and compares it with `kernel.lock` (no git history is needed; `lock_kernel.sh` and `generate.sh` are absent there and are not compared), and of step 3 the record `frozen_content` still runs while `outside_change` is skipped with code `workspace`, because the host's diff guard (`03` G0.2) enforces it. The host then runs the full `check.sh` of the main checkout on its own copy of the child under `host/<cNNN>/stage0/`, a version folder outside `decorum/versions/` that `cli.md` accepts. `check.sh` writes only to `--out` and `$TMPDIR`, which the host points at a scratch folder inside the workspace. Faked until `phase1-m6a` | `loop/backend.py`, `loop/workspace.py` | `contracts/cli.md` | 0.25 | Q-E4-1, Q-E7-7 |

**Exit:** Q-E4-1 to Q-E4-10. **Runnable:** a real coding-agent session in a container, in a real exported
workspace over fake evidence, with stage 0 on the fake gate. **Cost:** Q-E4-8 only, one session, at most $10.

---

## E5 — `evaluate.sh`, collector, splits

**Goal.** The one evaluation command (E-15, E-16), free to test, its launch on Prime, and the three frozen
splits. This work moved here from phase 1 (W6.5, W7.1). **Entry:** `phase1-contracts`; the tests of WE5.5 and
WE5.9 need `phase1-m3`. The launcher contract (the `run_baseline.sh` and adapter section of `cli.md`) is owned
by phase 1 (WC.4); this step consumes it and changes no launcher file.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE5.1 | `evaluate.sh`: a thin wrapper that calls `collect.py evaluate`; argument parsing to `cli.md`; exit codes 0, 1, 2, 3; with a non-faux backend the kernel-hash refusal, `--allow-unlocked` when no `kernel.lock` exists, and `unlocked: true` in `results.json` (EA-39) | `evaluate.sh`, `collect.py` | NEW (HW2's Harbor command is not copied) | 0.5 | Q-E5-1 |
| WE5.2 | `--backend faux`: fixture replay and the rewards file, as agreed at E0 | `collect.py` | E-15a | 0.75 | Q-E5-1 |
| WE5.3 | Collector: reward precedence, `validity` and `infra_reason`, `outcome`, the `summary` block, refusal to combine differing hashes, models, limits or rule mode; `results.json` rewritten atomically after each trial, carrying the models and thinking levels; every attempt kept; trials found in the job folder and rewards in the reward file locations that `layouts.md` freezes | `collect.py` | HW2 `hw2/evaluate.py` `collect`, `INFRA_ERRORS` (ADAPT; it keeps first attempts only and copies verifier output), `read_split` (COPY) | 1.0 | Q-E5-2 |
| WE5.4 | `--tasks`, `--attempts`, `--concurrency`, `--retry-infra`, `--abort-after-invalid`, `--max-cost-usd`, `--resume`, `--out`, `--no-manifest-write`, the per-rule `--rule-mode` (`all=enforce`, `all=describe_only`, `<rule-key>=describe_only`; `rule_modes` is a map everywhere), `--dry-run` (print the launch commands, launch nothing, write no results; `init` uses it as its pre-flight, EA-53), the manifest `scores` entry | `collect.py` | E-15, E-16 | 1.0 | Q-E5-1, Q-E5-6 |
| WE5.5 | `--backend local`: one `run_baseline.sh` job per pass with `VERSION`, the task list, the concurrency and the rule mode, as the launcher section of `cli.md` defines them (W3.5); trials located in the job folder and passed to the collector | `collect.py` | `contracts/cli.md` | 0.75 | Q-E5-5 (needs `phase1-m3`) |
| WE5.6 | The three splits, repository-disjoint, built exactly by `05` section 2 (XP-1 to XP-7, the single source for split construction): draws by SHA-256 ordering with a fixed seed string that goes into `preregistration.md`; task text and metadata resolved as `layouts.md` defines. This item also fills in the path of the October hard set (under `docs/` or a datasets path) in `05` XP-3. Saved with `datasets.py save`; hashes recorded in `splits/splits.lock.json` (`02` section 5.13) and copied into `preregistration.md` | `loop/make_splits.py`, `splits/` (git-ignored), `splits/splits.lock.json` | HW2 `read_split` (COPY) | 0.75 | Q-E5-4 |
| WE5.7 | `Backend` over the real `evaluate.sh` subprocess, with the fingerprint line per call (WE1.3); the loop on `backend: faux`. In E5 this is proven in a reduced form: the contract of every call, and scripted outcomes through a rewards file keyed by version hash with an optional activation override. Full parity with `backend: fake` over `six_rounds` is WE6.6 | `loop/backend.py` | WE1.3 | 0.5 | Q-E5-3 |
| WE5.8 | The text on `evaluate.sh` and `results.json` for `evolver/README.md` and guide 04, sent to phase 1 (W6.6) | none (text handed over) | E-9 | 0.25 | Q-M6-8 (phase 1) |
| WE5.9 | `--backend prime`: paid runs launch on Prime Intellect, at about 10 trials in parallel by default (R24), through the existing `scripts/run_prime.py` (in `base_forum/scripts/`). One Prime job per pass with the version, the task list, the concurrency and the rule mode; `--resume` maps to the script's own resume; trials and costs are read back into `results.json` exactly as for `local`. `backend: prime` in `config.yaml` is then a real backend, not a label | `collect.py` | `contracts/cli.md`; phase 1 B-4, W3.4 | 0.75 | Q-E5-7 (needs `phase1-m3`) |

**Exit:** Q-E5-1 to Q-E5-4 and Q-E5-6; Q-E5-5 and Q-E5-7 when `phase1-m3` is merged. Q-E5-1 is phase 1's
Q-M6-5. **Runnable:** `evaluate.sh --backend faux`; `evaluate.sh --dry-run` for `local` and `prime`; the loop
through faux in the reduced form of Q-E5-3. **Cost:** none.

---

## E6 — Integration with real trials

**Goal.** Real trials through `evaluate.sh`, collected and rendered. **Entry:** `phase1-m4` merged; E3, E5.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE6.1 | Run the contract and digest tests on the fixture trial folders phase 1 regenerated from the real kernel (W4.1) | `loop/tests/` | Q-E0-2, Q-E3-2 | 0.25 | Q-E6-1 |
| WE6.2 | Switch the faux backend to the kernel's scripted trial (E-15a, W4.18); take the version hash from `main.ts hash version` everywhere | `collect.py`, `loop/workspace.py` | E-15a | 0.75 | Q-E6-2 |
| WE6.3 | First real trials: one `ansible-smoke` task, then three EVOLVE tasks. No `kernel.lock` exists yet, so every call passes `--allow-unlocked` and its `results.json` carries `unlocked: true`; these results never enter a run (EA-39) | none (fixes as found) | Q-M4-24 | 1.0 | Q-E6-3, Q-E6-4 |
| WE6.4 | Real cap and resume drills | none (fixes as found) | EA-17 | 0.5 | Q-E6-4, Q-E6-5 |
| WE6.5 | Calibrate from the measurements: `fallback_trial_cost_usd` (which every reserve is computed from), `trial_margin_sec`, concurrency values and the total concurrency cap, stage caps. File contract change requests for anything that does not fit | `loop/config.yaml` | `02` section 5.1 | 0.5 | Q-E6-3 |
| WE6.6 | Full parity of the two free backends: `six_rounds` on `backend: fake` and on `backend: faux` over the kernel's scripted trial gives the same outcomes, scores and `history.md` (moved here from E5, where only the reduced form of WE5.7 runs) | `loop/tests/` | WE5.7, WE6.2 | 0.5 | Q-E6-6 |

**Exit:** Q-E6-1 to Q-E6-6. **Runnable:** a real 3-task evaluation with evidence. **Cost:** at most $25,
outside the run budget.

---

## E7 — Integration with the real gate; setup check; agent dry run

**Goal.** The loop is proven end to end at the locked kernel before any money is spent on a run.
**Entry:** `phase1-m6a` merged (kernel locked); the tagged artefact "draft guides, Q-M6-8 green", due from
phase 1 with `phase1-m6a` (the dry run and every proposer read the guides, so they are a gate of this step even
though they are not hash-locked); E4, E6.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE7.1 | Use the real `new_version.sh` and `check.sh` (`02` sections 6.1, 6.2): `check.sh --workspace` inside the exported workspace, the full `check.sh` on the host's own copy (WE4.8); remove the fakes from the real path | `loop/backend.py`, `loop/workspace.py` | E-5, E-6 | 0.75 | Q-E7-1, Q-E7-5, Q-E7-7 |
| WE7.2 | `evolve.py setup-check` and its part (a), as `05` section 5 defines it: whole rounds with `backend: fake` and `proposer.kind: fake` (flagged, rejected at each stage, void; one kill and resume per state). The rehearsal on the faux backend at the locked kernel is part of the pre-flight (WE8.1) | `loop/evolve.py` | Q-E1-4, Q-E2-14 | 0.5 | Q-E7-2 |
| WE7.3 | Setup check (b1), which is the agent's half of the dry run (E-12): in the `setup` run, one real session in the real workspace with the dry-run task, real `check.sh`, then one real trial of `v001-example` on one task of `setup-3`. Files under `runs/setup/host/dry-run/`; not a candidate, so it cannot flag | `loop/evolve.py`, `loop/proposer_prompt.md` (dry-run variant) | E-12; `02` section 9; `05` section 5 | 0.5 | Q-E7-3 |
| WE7.4 | Audit of the (b2) session, which uses the production prompt: what it opened, and that it reached nothing outside the readable set. No extra session | none | Q-E4-8 | 0.25 | Q-E7-4 |
| WE7.5 | File the agent's dry-run report with phase 1; re-run stage 0 after phase 1's guide fixes | report in `docs/PRDs/phase-1-kernel-rules-rulebook/` | Q-M6-7 | 0.5 | Q-M6-7 (agent's half) |
| WE7.6 | Setup check (b2): dataset `setup-3`, a 2-pass noise run on it (two one-pass calls, 6 trials), then one real round with the production prompt through every state the outcome allows, with one kill and resume during the canary; no fresh pass; at most one task swap. The setup run's configuration is the complete one printed in `02` section 5.1 (`run.kind: setup`, `datasets.evolve: setup-3`, `noise.passes: 2`, `budget.run_usd: 60`). The round must record `isolation_level: container`. The same command also proves the order gate of `05` XP-41: `noise` is admitted after part (a), the tag and signature 1 of the pre-registration; a round only after (b1), (b2) and signature 2 | `loop/evolve.py`, `splits/setup-3` | `05` section 5 | 0.5 | Q-E7-6, Q-E7-8 |

**Exit:** Q-E7-1 to Q-E7-8. **Runnable:** everything except a paid run. **Cost:** the setup run at most $60,
by its hard cap, for parts (b1) and (b2). Later the canaries of the comparison rulebooks (WE8.5,
`evolve.py setup-check --part c`, about $5 each, about $15 for three) are entered in the same ledger beside that
cap. Beside it an integration allowance of at most $40 for paid tries made while wiring the real gate and
workspace and for re-runs after guide fixes (WE7.5), each started by its own command with a cap. Both are
outside the run budget.

---

## E8 — Noise run and rounds

**Goal.** The baseline and the search. **Entry:** E7 (the setup check passed); Q-M6-5 green at the lock
commit; splits frozen; `preregistration.md` signed in two steps (`05` section 18): signature 1 (tier, splits,
lock) before the noise run, signature 2 (the full checklist, after the whole setup check passed) before round
1; the project owner
has chosen full protocol or pilot, and signed the pilot as a deviation if that is the choice (phase 1 open
item O-5; `01` O-E1, O-E3).

Fallback entry for the noise run alone (`05` XP-41): if parts (b1) and (b2) of the setup check are late,
`evolve.py noise` (WE8.1, WE8.2) may start after setup-check part (a), the tag `phase1-m6a` and signature 1 of
the pre-registration, which covers the splits and the lock. The rounds (WE8.3) still wait for (b1), (b2), WE8.5
and signature 2 on the full checklist.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE8.1 | Pre-flight: record split hashes, write the run's `config.yaml` (full: `backend: prime`, `budget.run_usd: 1400`, `budget.rounds_usd: 530`, `test.attempts: 3`; pilot values as listed in `02` section 5.1: `run.tier: pilot`, `noise.passes: 3`, `stop.max_full_passes: 3`, `budget.run_usd: 600`, `budget.rounds_usd: 270`, `budget.stage_caps_usd.noise: 115`, `finalists.top_k: 1`, `finalists.validation_passes: 1`, `budget.stage_caps_usd.validation_arm: 39` (the cap per finalist), `test.attempts: 2`, `test.arms: [winner, base]`, `budget.stage_caps_usd.test_arm: 117`), `init` (which records `guides_commit` and runs the dry-run pre-flight, EA-53), signature 1 in `preregistration.md` before `noise`, a free rehearsal of the same configuration on faux at the locked kernel | run folder | `02` section 5.1 | 0.5 | Q-E8-1 |
| WE8.2 | Noise run: `evolve.py noise`, which makes 5 separate one-pass `evaluate.sh` calls (3 in the pilot), each with `--abort-after-invalid 3`, each resumed on its own after a kill; `task_classes.json`; the health checks of `05` XP-13, a failed one setting `state.hold` with reason `noise_health` (EA-46). Hand-over to phase 1 for `baseline-results.md` (W7.4): `c000`'s attempt folders, each with its `summary.json`, and the generated rule-activity table (WE3.6), because `results.json` carries no rule-activity fields. The same folders go to the `c-hand` author (W6.7) | run folder | `02` section 6.3, EA-49 | 0.5 | Q-E8-2, Q-E8-6 |
| WE8.3 | Rounds: `evolve.py run`, watched by an operator for the first round; restarts go through `run`; a hold is cleared only by `release-hold`, a cap raised only by `raise-cap`, both with a written reason; a paused `run` exits with code 4; round 1 needs signature 2 | run folder | `02` section 4, EA-46, EA-50 | 1.5 | Q-E8-3 |
| WE8.4 | Audit of the archive and the ledger | run folder | EA-8, EA-20 | 0.25 | Q-E8-4 |
| WE8.5 | Comparison rulebooks, after the noise run and before round 1: receive `c-hand` (and `c-star`, `c-open` if used) from phase 1 (W6.7); run `check.sh` on each; run each on a 3-task EVOLVE canary with `evolve.py setup-check --part c` and require zero rule errors (about $5 each, about $15 for three, entered in the setup run's ledger beside its $60 cap and counted in the spend outside the protocol); write their hashes, dated, into `preregistration.md`. This is the only run they get before TEST, and they never enter a workspace | `runs/setup/`, `preregistration.md` | `05` XP-42; `02` EA-9 | 0.25 | Q-E8-5 |
| WE8.6 | Manual promotion after the rounds: `evolve.py promote <cNNN>` for each flagged version worth keeping, parents before children. The commits are made on branch `evolver/main`, in the main checkout of that branch, and reach `main` by pull request after the run. The host may also add the filed hook requests under `hook-requests/` there | `decorum/versions/`, `decorum/evolver/hook-requests/` | `02` section 10 | 0.5 | Q-E8-4, Q-E2-16 |

**Exit:** Q-E8-1 to Q-E8-6. **Cost, planned:** noise about $150; rounds about $330 and fresh passes about $60
(pilot: about $90, $165 and $30). The caps are separate figures: $190 for the noise stage, $530 for
`budget.rounds_usd` (pilot $115 and $270), all inside the run's hard cap of $1,400 (pilot $600), from which
the money for the finalists and the test is reserved before the rounds. On Prime at about 10 trials in
parallel: about 7 hours for the noise run and 2 to 4 hours per round that reaches stage 2 (one local host, the
fallback: about 25 hours and 8 to 13 hours).

---

## E9 — Finalists, test, report data

**Goal.** One validation, one test, the numbers for the report. **Entry:** E8 stopped; `phase1-m6` merged
(the base content frozen with hashes, Q-M6-9; `c-hand` was frozen before round 1, WE8.5). The code items WE9.1 to WE9.3 need only E5 and are
written while waiting for `phase1-m4`.

| Id | Work item | Files | Start from | Days | Exit tests |
|---|---|---|---|---|---|
| WE9.1 | `pick_finalists` (top 2 flagged by score, plus base; the score of a flagged version is the mean over its fresh passes only; XP-16), `run_validation` (XP-17; in the pilot the minimal validation of the best flagged version and the base, 1 pass each), the winner rule (XP-18, XP-19: if the base wins, no evolved version is written into the plan, ever), `delta_rules` (XP-36) and `write_plan` (`finalists/plan.json`, `finalists/validation.json`); the command `evolve.py finalists` (EA-9, `02` section 6.6) | `loop/finalists.py`, `loop/evolve.py` | HW2 `loop.py` `best` (ADAPT; its tie rule differs) | 1.0 | Q-E9-1 |
| WE9.2 | `run_test`: the arms of `plan.json` with the command lines of `05` XP-22, interleaved in one window, run once; the describe arm with one `--rule-mode <rule-key>=describe_only` per rule of the evolved delta; the command `evolve.py test`; each call capped at the smaller of the arm cap and the money left divided by the arms remaining; fingerprints come from `backend.py` (WE1.3) | `loop/finalists.py`, `loop/evolve.py` | NEW | 0.75 | Q-E9-1 |
| WE9.3 | Statistics (`05` sections 11 and 12): mean pass@1, pass@k, pass^k, the paired bootstrap over tasks (written in WE2.11), the primary analysis (XP-37: supported only if C1, C2 and C3 all exclude zero), the two extra contrasts (XP-38: base minus `c-hand`; the describe twin minus base), per-repository estimates and the leave-one-repository-out range (XP-39), per-task dropping as the only rule for unscored trials over all planned main arms (XP-26), the best-of-N bound from the base's attempts with N* (XP-32), spend and cost per trial per arm; the command `evolve.py report` | `loop/finalists.py` | HE `gate.py` `mcnemar_exact` (COPY, reporting only); the rest NEW | 1.0 | Q-E9-1, Q-E9-6 |
| WE9.4 | Run validation (pilot: the minimal validation) | `runs/<run-id>/finalists/` | `05` | 0.25 | Q-E9-2, Q-E9-3 |
| WE9.5 | Run the test | `runs/<run-id>/finalists/` | `05` | 0.25 | Q-E9-4 |
| WE9.6 | Report data bundle: every table and figure of `05` section 16, by `evolve.py report` | `runs/<run-id>/finalists/analysis/` | HW2 `report.md` tables (INSPIRATION) | 0.5 | Q-E9-5 |

**Exit:** Q-E9-1 to Q-E9-6. **Cost, planned:** validation about $180, test about $540 (pilot: validation
about $60, test about $180). On Prime: about 8 hours for validation and 25 for the test (pilot: about 3 and
8). One local host, the fallback: about 30 and 90 hours (pilot: about 10 and 30).

---

## 10. Summary

| Step | Engineer-days | Blocked on phase 1 | On the critical path | Money (planned unless marked) |
|---|---|---|---|---|
| E0 | 2.75 | Joint | Yes | 0 |
| E1 | 7.0 | No | No | 0 |
| E2 | 8.5 | No | No | 0 |
| E3 | 3.5 | No | No, if done by `phase1-m4` | 0 |
| E4 | 6.0 | No | No, if done by `phase1-m6a` | at most $10 |
| E5 | 6.25 | Only Q-E5-5 and Q-E5-7 (`phase1-m3`) | No, if done by `phase1-m4` | 0 |
| E6 | 3.5 | **`phase1-m4`** | Yes | at most $25 |
| E7 | 3.0 | **`phase1-m6a`**; draft guides | Yes | integration at most $40; setup check at most $60 (hard cap) |
| E8 | 3.5 (plus run hours) | **`phase1-m6a`**; `c-hand` before round 1 | Yes | about $540 (pilot about $285) |
| E9 | 3.75 (plus run hours) | **`phase1-m6`** for the runs; code is free | Yes | about $720 (pilot about $240) |
| **Total** | **47.75** | | | about $1,260 planned in the run (hard cap $1,400), plus up to about $150 outside it |

**Budget.** The full protocol is planned at about $1,260. The run's hard cap (`budget.run_usd`) is $1,400; the
difference is contingency for early-rejected rounds and drift re-runs, not planned spend. Up to about $150 of
integration, setup-check and comparison-canary spend is outside that total (E4, E6 and E7 integration at most
$75; setup check at most $60, a hard cap; the 3-task canaries of the three comparison rulebooks, about $5 each,
about $15). The pilot is planned at about $525 with a hard cap of $600, plus the same.

- **Critical path:** MC = E0, then phase 1's M0, M1, M2, M3, M4 and M6a (one kernel owner), then the Evolver's E6
  (at `phase1-m4`), E7 (at `phase1-m6a`), E8 and E9; phase 1's M7 follows the noise run. The Evolver's build (E1
  to E5) is off the critical path as long as E3 and E5 end by `phase1-m4` and E4 by `phase1-m6a`.
  The waits are the long part: E0 to E5 need about 34 engineer-days (17 working days for two people); phase
  1's own estimate puts `phase1-m4` at working day 17 to 26.
- **Not blocked:** all of E1 to E5 except two dry-launch tests, and the code of E9. That is about 37 of the 48
  days.
- The review fixes of 30 November 2026 added 7.0 engineer-days to the earlier 40.75: E0 +0.25, E1 +1.0, E2
  +1.75, E3 +0.5, E4 +1.5, E5 +0.75, E6 +0.5, E8 +0.5, E9 +0.25.
- Run hours: paid runs use Prime Intellect at about 10 trials in parallel (R24; 83 minutes per 20-task pass),
  one paid window at a time (EA-28). Full protocol: about 65 hours. Pilot: about 28. The fallback is one local
  host at about 5 hours per 20-task pass and 7.5 per 30-task pass (phase 1 PRD, section 12): about 210 hours
  and about 90.

## 11. What each milestone leaves runnable

| After | You can run | Money | You cannot yet |
|---|---|---|---|
| E0 | Fixture validation | No | Anything in the loop |
| E1 | Rounds with scripted outcomes; kill and resume; caps, `raise-cap`, holds and `release-hold` | No | Real decisions |
| E2 | Rounds with real gates on the fake backend; `promote` in a scratch repository; the simulation for three scenarios; the MDE | No | Evidence a proposer could read |
| E3 | The full evidence folder from fake trials | No | A real proposer |
| E4 | A real proposer session in a container, in an exported workspace, with `isolation_level` recorded | One session | Real trials |
| E5 | `evaluate.sh --backend faux`; the loop through it in the reduced form; `--dry-run` for `local` and `prime`; the splits | No | Real trials |
| E6 | Real trials, collected and rendered; full parity of fake and faux | Yes, capped | The real gate |
| E7 | The setup check, all three parts (a, b1, b2) | Yes, capped | A run that counts |
| E8 | The noise run, the comparison canaries, the rounds, manual promotion | Yes | The held-out comparison |
| E9 | Validation, the test, the report tables | Yes | n/a |

## 12. First ten working days (team of two)

Day 1 is Tuesday 1 December 2026. A = evaluation side, B = loop side.

| Day | Date | Engineer A | Engineer B | Ends the day |
|---|---|---|---|---|
| 1 | Tue 1 Dec | E0 with the kernel owner: WE0.1, WE0.2 | WE0.5; WE1.1 | Schemas drafted |
| 2 | Wed 2 Dec | WE0.3, WE0.4; Q-MC-1, Q-E0-1 to 3; sign the tag | WE1.1 done; WE1.2 | **E0**, tag `phase1-contracts` |
| 3 | Thu 3 Dec | WE1.3 | WE1.6 | |
| 4 | Fri 4 Dec | WE1.4 | WE1.6 done; WE1.7 started | First fake round runs |
| 5 | Mon 7 Dec | WE1.5; WE2.3 started | WE1.7 done; WE1.8; WE1.9 | |
| 6 | Tue 8 Dec | WE2.3 done; WE2.4 | E1 exit tests; WE2.1 | **E1** |
| 7 | Wed 9 Dec | WE2.5; WE3.1 started | WE2.2; WE2.6; WE2.7 started | Stage 0 complete |
| 8 | Thu 10 Dec | WE3.1 done; WE3.2 started | WE2.7 done; WE2.8 started | |
| 9 | Fri 11 Dec | WE3.2 done; WE3.3 started | WE2.8 done with the worked examples; WE2.9 started | Acceptance rule complete |
| 10 | Mon 14 Dec | WE3.3 done; WE3.4; WE3.5 | WE2.9 done; Q-E2-14; WE2.10 started | Rounds with real gates; the evidence layout |

After day 10. A: WE3.6 and the E3 exit tests on day 11 (**E3**, Tue 15 Dec), then E5 to about day 17 (Wed 23
Dec). B: WE2.10 and WE2.11 to day 12 (**E2**, Wed 16 Dec; simulation and MDE figures to the owner), then E4 to
about day 18 (Thu 24 Dec), then WE9.1 to WE9.3. So E3 and E5, which E6 needs, end about day 17, the earliest
date of `phase1-m4`; E4, which E7 needs, ends about day 18, before the earliest `phase1-m6a` (day 19). The
review fixes used up the slack the earlier plan had (it ended E1 to E5 about day 15): in phase 1's best case
the build now has none, and in every other case it is still off the critical path. If a day is short, WE5.9
(the Prime launch) moves behind E6's first local trials and WE9.1 to WE9.3 move after E7; neither moves the
schedule position below.

**Position against 13 December 2026.**

**Schedule position (estimates; an open decision for the owner).** Estimates say no real trial is possible
before `phase1-m4` (working day 17 to 26, counted from 1 December 2026) and `phase1-m6a` (working day 19 to
28). By 11 December 2026 only fake-backend work can be complete. Pilot results are estimated for about 4 to 15
January 2027 and the full protocol for about 12 to 25 January 2027. These are estimates, not measurements or
commitments. The 13 December report therefore cannot contain Evolver results unless the owner changes scope;
this is the owner's open decision (phase 1 O-5, Evolver O-E3).

13 December is a Sunday. Nine working days come before it; day 10 is after it. If the estimates hold, with no
slack:

| By Friday 11 December | State |
|---|---|
| Done | E0, E1. Of E2: every gate and the acceptance rule as tested functions (WE2.1 to WE2.8). Of E3: attempt writing and `trial.md` |
| Runnable, free | Whole rounds on the fake backend with the fake proposer and scripted outcomes; kill at every state and resume; cost caps, `raise-cap`, holds; the gates and the acceptance rule on the worked examples |
| Not done | The real gates wired into the loop (WE2.9, day 10); the simulation and the MDE (WE2.10, WE2.11, days 10 to 12); the rest of E3 (days 10 and 11); E4 (workspace, container, real proposer); E5 (`evaluate.sh`, Prime launch, splits) |
| Impossible by this date | E6 to E9: any real trial, the noise run, any round, any result. They need `phase1-m4` (day 17 at the earliest) and `phase1-m6a` (day 19 at the earliest) |

So no measured Evolver result can exist on 13 December, under either protocol. The pilot shortens the runs, not
the wait for the kernel.

**Fallback (resolutions R5, R6).**

- The schedule fallback is the pilot protocol on the `phase1-m4` plus `phase1-m6a` kernel: 3 noise passes, 3
  rounds, a minimal validation (the best flagged version and the base, 1 pass each), 2 test arms (the winner
  and the base) with 2 passes, planned at about $525 (hard cap $600) and about 28 run hours on Prime (about 90
  on one local host); `describe_only` is the first arm added if money remains (R11). The pilot is a deviation
  from the agreed protocol that the owner must sign (`05` XP-43). The earlier idea of evolving on the
  `phase1-m3` kernel is withdrawn.
- Earliest finish, counting weekdays only and ignoring holidays: pilot about day 25 (Mon 4 Jan 2027) to day 34
  (Fri 15 Jan); full protocol about day 31 (Tue 12 Jan) to day 40 (Mon 25 Jan). The range is phase 1's range
  for M1 and M4.
- What a 13 December report can state from this team: the design, the acceptance figures of the E2
  simulation (Q-E2-13, `03` section 8), the design-review simulation figures that remain labelled "not
  reproduced", and the fake rounds. It must say that no candidate has been evaluated.
- If E7 or E8 slip, phase 1 does not wait: M6b closes on the person's half of the dry run, M7 reports the
  baseline, `c-star` and `c-open` on EVOLVE only, and the Evolver's results follow when E8 and E9 end. The
  mechanics of this fallback:
  - `c-hand` is excluded from it. `c-hand` gets no run before the test except its 3-task canary (WE8.5), so
    the fallback report cannot contain it.
  - Cost: about $30 per EVOLVE pass of `c-star` and of `c-open`, outside the protocol budget. The baseline
    itself is the noise run, which is inside it.
  - The noise run is reachable: `evolve.py noise` may start after setup-check part (a), the tag `phase1-m6a`
    and signature 1 of the pre-registration, which covers the splits and the lock; parts (b1) and (b2) and
    signature 2 gate only the rounds (`05` XP-41).
  - The Evolver team, as owner of `evaluate.sh`, launches these passes; if the Evolver team is unavailable the
    research lead runs the same `evaluate.sh` commands (R10).
- Full protocol or pilot is the project owner's decision (phase 1 open item O-5; `01` O-E1 and O-E3). It must
  be taken before WE8.1, because the two differ in `config.yaml`, which is frozen at `init`.

## 13. Ownership

| Area | Owner | Reviewer |
|---|---|---|
| E0 contracts: `results.schema.json`, `cli.md` sections on `evaluate.sh` and faux, the results fixtures | Engineer A | Kernel owner; both leads sign |
| `loop/backend.py`, `loop/fake/`, `loop/digest.py`, `loop/render_session.py`, `evaluate.sh`, `collect.py`, `loop/make_splits.py`, `splits/` | Engineer A | Engineer B |
| `loop/archive.py`, `loop/evolve.py`, `loop/select.py`, `loop/gates.py`, `loop/leak.py`, `loop/hook_effects.json`, `loop/tests/sim/` | Engineer B | Engineer A |
| `loop/workspace.py`, `loop/proposer.py`, `loop/proposer_prompt.md`, `loop/container/` | Engineer B | Engineer A |
| `loop/finalists.py` | Engineer B | Engineer A; research lead for the statistics |
| Paid runs (E6 to E9) and their spend | Evolver lead, with a named operator per run | Project owner approves each budget |
| The agent's dry-run report (WE7.5) | Engineer B | Phase 1 guide owner |
| Requests to phase 1 (launcher, contracts). The launcher contract itself (the `run_baseline.sh` and adapter section of `cli.md`, rule mode passed through) is owned by phase 1 | Evolver lead | Phase 1 lead |
| Hand-over of `c000`'s attempt folders and the rule-activity table to phase 1 and to the `c-hand` author (WE8.2) | Engineer A | Phase 1 lead |
| Manual promotion on `evolver/main` and its pull request to `main` (WE8.6) | Evolver lead | Phase 1 lead |

## 14. Definition of done

A work item is done when:

1. its exit tests pass under `test_all.sh` with zero skips, and no earlier Evolver test fails;
2. it adds no dependency beyond the standard library and pyyaml (pytest and jsonschema for tests only);
3. no paid call can start without a cap, and no cost can be recorded as 0 outside faux and fake;
4. no known bug of the reference code is inherited (zero cost for unknown models or timed-out sessions; ids
   from a count of files; the full environment passed to the proposer; `check=True`; first-attempt-only
   collection; verifier output copied; a timeout that kills only the direct child);
5. it was reviewed by the other engineer, and any contract question went through the change procedure.

The Evolver is done when E0 to E9 are tagged, Q-E8-4 and Q-E9-5 pass, and the report data names its spend,
the estimated share of that spend, the deviations (raised caps, released holds, the pilot tier, an accepted
isolation level), and the simulation and MDE figures E2 obtained.

## 15. Risks to the plan

| Risk | Likelihood | Effect | Response |
|---|---|---|---|
| `phase1-m4` or `phase1-m6a` is late | High | E6 to E9 move day for day | E1 to E5 and the E9 code do not wait; pilot protocol; R6 fallback for phase 1 |
| A contract turns out wrong at E6 (first real trials) | Medium | Rework in `collect.py`, `digest.py`, gates | Fixtures regenerated at W4.1 are tested at once (Q-E6-1); change procedure; faux on the real scripted trial from E6 |
| The container's egress allow-list cannot be built, or the CLI cannot scope writes as `02` EA-32 requires | Medium | Isolation weaker than specified | Q-E4-8 to Q-E4-10 on day 13 to 18, before E7; the fallback (no web tools, shell network denied by the CLI sandbox setting) is recorded as `isolation_level`; paid rounds then need the owner's written acceptance; the diff guard and the scrubbed environment hold regardless |
| E2's figures differ from the design-review figures, or null false accept exceeds 15% in a scenario | Medium | A decision for the owner before E8 | E2's figures replace the design-review ones in every document; gates are not tuned |
| Estimates are low (E1, E2, E4 and E5 are the largest) | Medium | E3 and E5 end after day 17, or E4 after day 18 | No slack against phase 1's best case; WE5.9 and WE9.1 to WE9.3 are the first to move; E6 can start on `--backend local` |
| Real trials are slower or dearer than $1.50 and 15 minutes | Medium | Caps stop a run early | WE6.5 calibrates before any run; reserves follow the calibrated trial cost; caps are per call; the hard cap leaves $140 of contingency and moves only by `raise-cap` |
| A relock after `phase1-m6a` | Low | Voids the noise run and every candidate | No kernel or contract commit after the lock until E9 ends; EA-13 stops the run |
| A paid run dies overnight | Medium | Lost hours | `run` always resumes; `--resume`; an operator is named per run |
| One engineer is unavailable | Medium | A and B are single owners | Review pairs above; every module has a second reader from day 3 |

## 16. Decisions made here

Where the agreed design, `02` and `03` are silent, the simplest option was chosen.

1. Tags `evolver-e<N>`; work-item ids `WE<N>.<n>`.
2. The Evolver team's E0 share is WE0.1 to WE0.5; fixture names under `contracts/fixtures/` as listed; the
   trial fixtures are whole trial folders that also hold a `verifier/` folder.
3. Faux rewards file entries: `1`, `0`, `"rule_error"`, `"infra_error"`, `"infra_error_once"` (to be confirmed
   in `cli.md` at E0).
4. `evaluate.sh` is a thin wrapper around `collect.py evaluate`; all logic is in Python.
5. Small files beside the agreed modules: `loop/leak.py` (the copied leak audit), `loop/make_splits.py`
   (a one-off tool), `loop/hook_effects.json` (the hook-to-effects table, checked against `api.ts` by a
   test) and `loop/render_session.py` (`04` section 8). Resolution R22 accepts them; they are in the module
   list of `02` section 3.
6. Before `phase1-m6a`, `new_version.sh` and `check.sh` are replaced by fakes behind the frozen contract; the
   version hash comes from `main.ts hash version` from E6 (a Python stand-in before).
7. The setup check is the one of `05` section 5 (R20). Part (a) is free, on the fake backend and fake
   proposer. Parts (b1) and (b2) share the run folder `setup` and its $60 hard cap. The canaries of the comparison rulebooks (WE8.5) are
   part (c): about $15, entered in the same ledger beside that cap. (b1) is the agent's dry
   run: its child is made directly with `new_version.sh` as `v001-example` (E-12) and is not a candidate.
   (b2) is a real round on `setup-3` after a 2-pass noise run, with the production prompt, so no separate
   rehearsal session is needed (WE7.4 audits that session).
8. Spend before the main run is kept outside its planned $1,260 (R21, R25, as amended): integration at most
   $75 (E4 at most $10, E6 at most $25, E7 at most $40), reported by the paid tests; and the setup check at
   most $60, in the ledger of the `setup` run; and the comparison canaries (`setup-check --part c`), about $15.
   Together up to about $150.
9. Pilot configuration values in WE8.1.
10. `finalists.py` code is written before E6, in the wait for `phase1-m4`.
11. Settled by R19 and written into `cli.md` at E0: with a non-faux backend `evaluate.sh` refuses a kernel hash
    that differs from `kernel.lock`; while no `kernel.lock` exists (before `phase1-m6a`) it runs only with
    `--allow-unlocked` and marks `results.json` with `unlocked: true`. E6 runs this way; unlocked results are
    never used for the noise run, the rounds, the finalists or the test.
12. Added in the consistency pass: WE3.5 (failure digest, candidates table, session render) and WE7.6 (setup
    check b2). The total was then 40.75 engineer-days.
13. Added by the review fixes of 30 November 2026, at the end of their series: WE1.9 (holds, `raise-cap`,
    `release-hold`), WE2.11 (MDE), WE3.6 (rule-activity table), WE4.7 (container isolation), WE4.8
    (`check.sh --workspace`), WE5.9 (Prime launch through `scripts/run_prime.py`), WE6.6 (full parity test),
    WE8.5 (comparison rulebooks), WE8.6 (manual promotion). Reworded in place: WE0.1, WE0.2, WE0.5, WE1.3,
    WE1.4, WE1.6 to WE1.8, WE2.1, WE2.2, WE2.4 to WE2.10, WE3.1, WE3.2, WE4.1 to WE4.3, WE4.6, WE5.3 to WE5.7,
    WE6.5, WE7.1, WE7.6, WE8.1 to WE8.4, WE9.1 to WE9.4. The total is 47.75 engineer-days, and the day-by-day
    plan of section 12 moved: E1 ends on day 6, E3 on day 11, E2 on day 12, E5 about day 17, E4 about day 18.
    The schedule position (R23, R24) is unchanged.
14. Money columns give planned figures. Caps are named as caps and live in `02` section 7: the run's hard cap
    is $1,400 (pilot $600) over a plan of about $1,260 (about $525).
15. The container's image definition and egress rules live in `loop/container/`; its free test checks the
    command the host builds, and its live tests run by hand on a host with Docker (`07` Q-E4-9, Q-E4-10).
16. The pilot's validation values in WE8.1 (`finalists.top_k: 1`, `finalists.validation_passes: 1`) are this
    plan's reading of "best flagged and base, 1 pass each"; `02` section 5.1 is the source if it differs.
