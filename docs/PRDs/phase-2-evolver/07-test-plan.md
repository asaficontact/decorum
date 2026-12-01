# 07 — Test plan

Status: draft for implementation · Phase 2 (Evolver).
Test ids are `Q-E<milestone>-<n>`; milestones E0 to E9 and work items are in `06-implementation-plan.md`.
Tests cite the ids of `02-architecture.md` (`EA-`) and `03-gates-selection-and-acceptance.md` (`CLS-`, `SC-`,
`SEL-`, `G0.` to `G3.`, `CP-`, `PRES-`, `SENT-`, `ACC-`, `SIM-`), of `01-prd.md` (`EV-`),
`04-proposer-and-evidence.md` (`EP-`) and `05-evaluation-protocol.md` (`XP-`), and phase 1's `E-`, `TR-`, `V-`
and `Q-M` ids. Values are not restated here: `trial.md` clip limits and the size budget come from `04` (EP-22
to EP-24), split construction and the setup check from `05`, schemas and caps from `02`.
A milestone's exit is: all its tests pass, and all earlier Evolver tests still pass.
Words: a **pass** is one run over all tasks of a split; an **attempt** is one trial of one task; `--attempts N`
means N attempts per task. Where a review fix of 30 November 2026 has no id yet in `02` or `03`, the test
cites the section.

---

## 1. Strategy

| Level | What it proves | Where it runs | Money |
|---|---|---|---|
| **Unit** | Pure functions of `select.py`, `gates.py`, `digest.py`; `archive.py` writes; cost parsing | pytest, milliseconds each | None |
| **Contract** | The loop and `evaluate.sh` read and write the frozen contracts: every test input is a WC.6 fixture or validates against a frozen schema | pytest on `contracts/fixtures/` | None |
| **Fake end to end** | Whole rounds: `evolve.py` with `FakeBackend` and `FakeProposer`, scenario files | pytest, seconds each | None |
| **Faux end to end** | The same rounds through the real `evaluate.sh --backend faux` subprocess | pytest | None |
| **Fault injection** | A kill, crash, hang, bad file or cap at every state leaves a correct archive and ledger | pytest with scenario knobs (`02` section 6.5) | None |
| **Simulation** | The acceptance rule's operating characteristics, on the real gate code | pytest, marker `sim_full`, minutes | None |
| **Paid integration** | Real trials, the real gate, a real proposer session, the runs | By hand, one command per test, with a cap | Yes, capped |

Principles:

- **Free by default.** Everything up to E5, and every free test of E6 to E9, runs with no key, no network and
  no Docker. An autouse fixture makes any outbound socket and any trial-model key in the environment a failure.
- **The real code decides.** Fake and simulated runs call the real `select.py`, `gates.py`, `archive.py` and
  `evolve.py`. Only the backend and the proposer are replaced.
- **Shared fixtures.** Both teams test against the same files in `contracts/fixtures/`. The Evolver team never
  edits a copy of them; a wrong fixture is a contract change.
- **A test must be able to fail.** Each gate test has a negative twin; the fault tests are checked once by
  removing the recovery code and seeing them fail.
- **Deterministic.** No test reads the clock or an unseeded random source. Timestamps in compared files are
  normalised; everything else is compared byte for byte.
- **No money without a cap.** A paid test names its cap; the command refuses to start without it.
- **Docker only by hand.** The container of the proposer is tested free for the command the host builds
  (Q-E4-9). Its live tests (Q-E4-10, Q-E4-8) need Docker and run through `tests/paid/run.py`, with a cap of $0
  when no model is called.

## 2. Tooling

| Tool | Purpose | Arrives |
|---|---|---|
| pytest (Python 3.11+), pyyaml; `jsonschema` as a test-only dependency | All free tests | E0 |
| `loop/tests/conftest.py` | Temporary run folders and git repositories; the no-network and no-key guard; timestamp normaliser | E0 |
| `loop/tests/fixtures/` | Evolver-only fixtures: two dataset files with resolvable task text and metadata, `summary.json` variants, stream-log samples. The stand-in `kernel.lock` is the contracts fixture | E0, E4 |
| `loop/fake/scenarios/*.yaml` | Scripted backends and proposers, one file per behaviour under test | E1 |
| Markers `needs_m3`, `needs_m4`, `needs_m6a` | Tests that need a phase 1 tag. `test_all.sh` deselects them until `git merge-base --is-ancestor <tag> HEAD` holds. Deselected is not skipped | E0 |
| Marker `sim_full` | The 20,000-round simulation and the full MDE computation; `test_all.sh` runs the quick forms (4 to 12 rounds per acceptance scenario; 100 repetitions of 500 resamples for the MDE) | E2 |
| `loop/tests/paid/run.py <Q-id> --max-cost-usd <x>` | The paid tests and the live container tests. Not collected by pytest. Needs `DECORUM_PAID_TESTS=1`; writes `runs/paid-tests/<Q-id>/report.json` | E4, E6 |

Commands:

```
python3 -m pytest decorum/evolver/loop/tests -q               # every free test; target under 5 minutes
python3 -m pytest decorum/evolver/loop/tests -m sim_full      # full simulation (E2 exit, before E8)
base_forum/scripts/test_all.sh                                # both teams' suites; fails on any failure or skip
python3 decorum/evolver/loop/tests/paid/run.py Q-E6-3 --max-cost-usd 5
```

`test_all.sh` belongs to phase 1 (W0.2). Its Evolver entry is added at the freeze (WC.7): the pytest line
above with the marker expression for the tags present, pass counts printed per suite. The Evolver suite never
uses `skip` or `xfail`, because `test_all.sh` fails on a skip.

---

## 3. Tests by milestone

### E0 — Contracts and fixtures

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E0-1 | Fixtures validate (WC.6; `02` section 6) | Load every file under `contracts/fixtures/` in Python; validate against `trace.schema.json`, `results.schema.json`, `check-result.schema.json`, `manifest.schema.json` | All validate. Runs under `test_all.sh` with zero skips. This is the Evolver side of Q-MC-1 |
| Q-E0-2 | The fixtures hold what the loop needs (TR-4a, TR-5, WC.5; EA-5, G1.5) | Fold `forum.jsonl` of `trial-decisions/`; read `summary.json` of both trial fixtures | `by_hook` counts of refuse, defer, notify and route equal the folded events and each is at least 1; counts are per handler return, so the double refusal in the fixture (two rules refuse one action) adds 1 to each rule's count and the fold counts `also_refused` (and `also_deferred` in the same way); every rule-decision event has rule, value, hook, effect, task, thread, member, reason; each `sessions/<agent>/` holds exactly one `.jsonl`; `trial-rule-error/` has `rule_errors` 1 and `validity: rule_invalid`; both hold a `verifier/` folder |
| Q-E0-3 | `cli.md` covers every call the loop makes (`02` section 6; E-5, E-6, E-15, E-15a) | Parse the flag lists of `cli.md`; compare with the calls of `02` sections 6.1 to 6.3 and 6.6; parse `faux-rewards.example.json` | Every flag and exit code the loop uses is listed, among them `evaluate.sh --dry-run`, `check.sh --workspace`, and `new_version.sh` exit codes 0, 1, 2; the launcher section (`run_baseline.sh`, adapter) lists version, task list, concurrency, rule mode, dry run and job folder; check-result `status` values are `pass`, `fail`, `skip`; the rewards file parses and has each entry kind |
| Q-E0-4 | The four newly frozen items and the dataset text (WC.3 to WC.6; `06` WE0.1) | Read the fixture `kernel.lock`; compare `loop/hook_effects.json` with `contracts/hook-effects.json`; resolve every task id of the 2-task fixture dataset by the rule of `layouts.md`; parse the sample outputs of `hash kernel`, `hash version` and `hash tree` and the job folder and reward file paths that `layouts.md` gives | The lock parses as JSON in the frozen format (`schema_version`, `api_version`, `kernel_sha256`, `commit`, `locked_at`, `paths`) and yields the kernel hash, the lock commit and one hash per hash-locked path; the two hook-effects tables are equal and cover the 20 hooks; every task id yields its instruction text, repository, language and reference-patch size; each hash output parses to one hash; a reward file is found at the frozen location in `trial-decisions/` |

### E1 — Archive, fake backend, loop skeleton

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E1-1 | Archive files (EA-4, EA-10, EA-12; `02` section 5) | `init` a run; write and read each file; write `decision.json` twice; kill the process between the temporary write and the rename | Every example of `02` section 5 round-trips; files carry `schema_version: 1`; the second `decision.json` write is refused; after the kill the old file is intact and no partial file is read; `c000` has no `proposal.md`, `check_plan.json` or `stage0/` |
| Q-E1-2 | A candidate id is never reused (EA-11) | (a) Crash before `meta.json` so a folder `c003` exists with no meta; (b) set `state.next_candidate` below the highest folder; (c) delete `state.json`'s counter | The next id is `c004` in every case; the orphan gets `void:interrupted`; no existing folder is deleted or overwritten; ids across a 30-round run are unique and increasing |
| Q-E1-3 | Skeleton rounds (EA-1; `02` section 4) | Scenario `skeleton_three`: fake backend, fake proposer, outcomes scripted as flagged, rejected, void | Each round visits its states in table order, writes each marker before advancing, and ends in exactly one outcome; `state.flagged` is `c000` plus the flagged one; the workspace is removed at RECORD |
| Q-E1-4 | Kill at every state and resume (EA-14, EA-45) | For each state `select`, `propose`, `stage0`, `repair`, `canary`, `full`, `parent_rerun`, `confirm`, `decide`, `fresh`, `record`: run with `kill_host_at: <state>` (before and after the marker), then `run` again | Each row of the crash table holds: `select` without meta and `propose` give `void:interrupted` with a non-zero charge; `stage0` is re-run; a killed repair counts as used; paid states are re-entered with `--resume`; `decide` and `record` complete. Apart from those two void cases, the final run folder equals the uninterrupted run's byte for byte after timestamp normalisation; no attempt is collected twice; no trial is paid twice. Write order: in every state the files appear in the fixed order of `02` section 4 with `result-N.json` (or the state's marker) last, so a kill before the marker repeats the state and a kill after it never does. A kill between the choice of sentinels and the stage 2 calls finds the sentinel tasks, the cursor and `full_passes_started` either all written or none (one atomic write) |
| Q-E1-5 | Cost caps stop spending (EA-21, EA-22, EA-26, EA-27) | Scenarios with `cost_usd` set so that (a) the run cap is reached before a round, (b) before `full`, (c) inside a call (`stop: max_cost`), (d) before the fresh pass | (a) `stop.reason: budget`, exit 3, no candidate created; (b) `void:budget`, run stops; (c) exit 3 handled as `void:budget`; (d) the candidate stays flagged, is listed in `state.fresh_pending`, is scored on what it has, and the run stops with `stop.reason: budget`. Every call carried `--max-cost-usd` equal to the smaller of the stage cap and the money left. Total spend never exceeds the cap by more than one trial |
| Q-E1-6 | A cost is never recorded as 0 (EA-23, EA-24, EA-25) | `zero_cost_on` for two trials on a `local`-labelled fake; a proposer with `no_cost_field`; a timed-out proposer; a direct `archive.charge(usd=0)`; a faux call | The two trials are charged the fallback with `cost_source: estimate` and counted in `estimated_trials`; both sessions are charged the fallback, logged as a warning; the direct charge raises; the faux zero is accepted with `source: results`; `status` prints the estimated share |
| Q-E1-7 | Backend results and timeouts (EA-16, EA-17) | One scenario per row of the exit-code table; `bad_results` `missing`, `invalid_schema`, `wrong_hash`; `hang_sec` beyond the timeout with a child process | Exit 0, 3 (`too_many_invalid`), 3 (`max_cost`), 2, and 1 or timeout each lead to the action in the table; bad results are handled as exit 1 with one `--resume`; a second failure is infra-broken; after a timeout no process of the group is alive; `backend.py` raises on none of them |
| Q-E1-8 | The ledger (EA-18, EA-20) | A call whose `results.json` grows trial by trial; kill the host mid-call; resume | The entry `<candidate>:<bucket>:<n>` is rewritten in place and present after the kill; totals equal the sum of entries; after the resume the entry is replaced, not added |
| Q-E1-9 | Locks, stops and start-up checks (EA-2, EA-9, EA-13, EA-15, EA-27, EA-28, EA-29, EA-30) | Second `run` on one run; two runs sharing a host lock; a `STOP` file; `max_rounds`; `max_full_passes`; an edited run `config.yaml`; a `meta.json` that contradicts `state.flagged`; a changed stand-in `kernel.lock`; a changed archived version | Second `run` exits 2; the two paid windows do not overlap and fake calls take no lock; each stop writes `state.stop` with its reason and leaves no candidate in progress; six rejections in a row do not stop the run; the three inconsistencies exit 2 before any paid state |
| Q-E1-10 | Log and status (EA-3, EA-36, EA-37, EA-38) | Run `skeleton_three` with a marker value planted in the environment | Every line of `evolve.log` parses as JSON with the listed fields; the marker value and the prompt text appear in no log; standard output has one line per transition and decision; `status` shows phase, round, flagged versions, spend per bucket, money left, the money reserved for finalists and test, and a hold if one is set; every command accepts `--run`; no socket was opened |
| Q-E1-11 | The noise run killed and resumed (EA-49, EA-45; `05` XP-11; `02` crash and exit-code tables, noise rows) | `evolve.py noise` on the fake backend with `noise.passes: 5`. Kill the host (a) inside call 2, (b) between calls 3 and 4, (c) after call 5 and before `task_classes.json`; run `noise` again each time. Then a call that stops with `too_many_invalid`, and one that exits 3 | Five separate one-pass calls were made, each with `--attempts 1 --abort-after-invalid 3`; after (a) only call 2 is re-entered, with `--resume`, and no finished trial runs again; after (b) calls 1 to 3 are not repeated; after (c) only `task_classes.json` is written; five ledger entries, none doubled; the attempt folders equal those of an uninterrupted run; the two stopped calls follow the noise rows of the exit-code table: `too_many_invalid` sets the hold `noise_health` and `noise` exits with code 4 (EA-46), and the capped call exits 3 |
| Q-E1-12 | `raise-cap` (EA-50; `02` section 7) | A run stopped with `stop.reason: budget`. `evolve.py raise-cap --usd 1500 --reason "owner agreed"`; then without `--reason`; then with a value below the current spend; then edit `config.yaml` by hand instead | The cap is raised, `run` goes on, and the log and the deviations list hold the old cap, the new cap, the reason and the time; a missing reason and a value below spend exit 2 and change nothing; the hand edit is refused by the configuration hash (exit 2) |
| Q-E1-13 | Fingerprints and holds (EA-46; `02` sections 5.2 and 5.16; `05` XP-44) | Fake backend that returns model id `m-a` for three calls and `m-b` for the fourth; then a noise run whose health check fails (11% infra errors in one pass); then `evolve.py release-hold` without and with `--reason` | `host/fingerprints.jsonl` has one line per `evaluate.sh` call with requested and returned model ids, backend and times; the fourth call sets `state.hold` with reason `model_changed`, the round in progress finishes its state, and no new round starts (`run` exits with code 4 and names the hold); the failed health check sets `state.hold` with reason `noise_health` and `run` refuses to start a round (exit code 4); `release-hold` without a reason exits 2; with a reason it clears the hold, logs the reason, and `run` goes on. With fewer than 2 never-passed tasks the run does not start rounds even after a release (`05` XP-13) |
| Q-E1-14 | Reserves and admission (`02` EA-22, EA-41, EA-50) | Configurations with `fallback_trial_cost_usd` 1.5 and 3.0; spend set so that the money left covers a round but not a round plus the reserve for finalists and test; a validation window with 3 finalists and money left for 2.5 arm caps | Every stage reserve equals planned trials times the fallback trial cost and doubles with it; the round is refused (`stop.reason: budget`, exit 3) although the money left alone would cover it; each validation call carries `--max-cost-usd` equal to the smaller of the arm cap and the money left divided by the arms remaining |

### E2 — Selection, gates, acceptance, simulation

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E2-1 | Classes and scores (CLS-1 to CLS-6, SC-1 to SC-3) | Attempt lists as tables, among them the example of `03` section 1 | `k < 2` is `unknown`; `rule_invalid` counts as a fail; `infra_invalid` is not scored; the base's `score` from noise totals 14, 13, 15, 14, 13 is exactly 13.8; `11-01` is flaky with `r` 0.75; a failed sentinel moves `vuls-c3` to flaky and leaves the score unchanged; a task never leaves flaky; canary, confirm and sentinel attempts never change a score, and for a flagged version neither does its stage 2 pass (Q-E2-20) |
| Q-E2-2 | Parent selection, stall rule and ties (SEL-1 to SEL-6) | Archives built in memory: the example of `03` section 2; equal scores; children rejected, flagged, rejected; a void child among rejections; two last children rejected at stage 0; a stalled Top with the next version 1.0 below, and 1.01 below; all stalled; Top exhausted; all exhausted | The example returns `c007` with reason `top_stalled`; ties go to fewest children, then lowest id; a flagged child among the last two breaks a stall; a void child and the candidate in progress are not children; only rejections at stage 1 or later count toward a stall, so two stage 0 rejections do not stall their parent; 1.0 below is taken and 1.01 is not (`all_stalled`, Top kept); `top_exhausted`; none, with `no_never_tasks`. `meta.selection` records each case |
| Q-E2-3 | Seeded picks are reproducible (PRES-1, SENT-1 to SENT-3) | Seed `20261201`, always tasks `t01` to `t11`. Compute the picks twice, in two processes, and once with `sha256sum` in a shell | The preservation picks for `c001` and `c002` and the sentinel order equal the values of the checked-in table in all three computations; the sentinel order is fixed once over all 20 tasks and the always-task sentinels are the next always-passed tasks in that order from the cursor; the cursor wraps; a different seed changes the picks; with no always task the fallback of `03` section 10 is used and recorded (`preservation_fallback`); the split into treatment-task and always-task sentinels is Q-E2-19 |
| Q-E2-4 | Stage 0, every reason code (G0.1 to G0.9, EA-12) | One fake-proposer patch per row of section 6.1; one patch with three faults; `fail_then_repair`; a patch still failing on try 2 | Each row gives its code; the three-fault patch reports all three findings and the outcome is the first in G0 order; `no_change` rejects at once with no repair turn; every other finding gets exactly one repair turn; try 2 findings reject; `decision.json` has `conditions: null` and all findings in `failed_checks`; `stage0/check-result.json` holds the gate's records, then the Evolver's |
| Q-E2-5 | Size limits (G0.5) | The example of `03` (58-line rule, 90-line test, one rulebook line); boundary pairs 150 and 151 lines, 2 and 3 rule files, 3 and 4 keys; a deleted rule file; an added thread type; a `manifest.json` change | The example measures 1, 1, 60 and passes; each upper boundary passes and the next value fails with its own code; a deleted file counts; a whole added type counts 1; tests and the manifest add nothing; `meta.size` holds the figures |
| Q-E2-6 | Leak scan, positives and negatives (G0.7) | Section 6.2 | Every positive gives its code with file and line; every negative passes; a VALIDATION or TEST match says "matches benchmark material" and names no task and no text |
| Q-E2-7 | Check plan (CP-1 to CP-7) | Section 6.3, against the parent of the worked examples | Each case gives `check_plan_invalid` with its detail code; the valid plan passes; with one never task a one-task plan passes and a two-task plan fails. The two forms and CP-7 are Q-E2-17 |
| Q-E2-8 | Canary and the activation gate, from `summary.json` fixtures (G1.1 to G1.5) | Summaries with `by_hook` counts 2 and 0 (the example of `03`); the key missing; count below `min_count`; a removal plan (`max_count` 0) with counts 0 and 1; one `rule_invalid` trial; one `infra_invalid` trial; both tasks failed | The example passes with `meta.canary.activation` 2 and 0; a missing key is 0; no treatment task at `min_count` is `rejected:canary_no_activation`; activation is evaluated against the plan's form: for a removal it holds on a treatment task whose count is 0 and fails where the refusal still occurs; a rule error rejects (`canary_rule_error`) and is checked first; an infra error voids (`canary_infra`) even with activation elsewhere; task failure does not block; the call was `--tasks t1,t2,p --attempts 1` |
| Q-E2-9 | Sentinels, drift trigger, parent re-run (G2.1 to G2.3, G2.6, G2.7, EA-6, EA-29, EA-52) | Scenarios with 0, 1 and 2 always-sentinel flips; an unscored sentinel; a failed sentinel call; a re-run that is infra-broken | 0 or 1 flip goes to stage 3; 2 always-sentinel flips set `state.hold` and start one parent re-run of 20 tasks, stored under the parent with stage `full` and `for_candidate` set, and it changes the parent's score and classes (the cumulative trigger and the treatment-task sentinels are Q-E2-19); an unscored sentinel is not a flip; a failed sentinel call records `scored: 0` and the round continues; a broken re-run is `void:parent_rerun_infra`; the two calls started within one lock window, and their `--concurrency` values sum to at most `eval.concurrency_total` (EA-52); the new cursor is the position after the last always-sentinel taken (SENT-2) |
| Q-E2-10 | Early abort (G2.4, G2.5) | Full passes stopped with `too_many_invalid`: 4 rule-invalid trials; 1 rule-invalid and 3 infra; a complete pass with both treatment tasks unscored; with one unscored | `rejected:full_rule_errors`; `void:infra_broken`; `void:treatment_unscored`; decided as normal on the scored one. The call carried `--abort-after-invalid 3` |
| Q-E2-11 | Acceptance rule truth table (ACC-1 to ACC-4, G2.8, G3.1 to G3.5) | The nine worked examples of `03` section 6 as input tables, then all nine combinations of ACC-4 a and b in true, false, unknown | Each example gives the outcome in the table, with the same `fixes`, `qualifying_fixes`, `lost`, and for example 8 the comparison 14 against 13.05, for example 9 the mean 13.33 and no fix. No confirmation call is made when ACC-1 to ACC-3 fail. Confirmation re-runs cover only qualifying fixes, lost tasks and always-passed tasks the full pass left unscored (G3.2): in example 1 the call is `--tasks flipt-a1,vuls-c3` and the non-qualifying fix `ol-j9` is not re-run. a false: `fix_not_repeated`; else b false: `loss_repeated`; both true: `flagged`; otherwise `void:confirm_infra`. After example 1 the fresh pass of 14 gives score 14: the stage 2 total of 15 is evidence, not score (Q-E2-20). Where `03` restates an example after the review fixes, the test follows `03` |
| Q-E2-12 | Void against rejected (`03` section 7; EA-1) | Drive one round to each outcome string of `03` section 9; then build parents whose last children are rejected, void, rejected, and rejected, void | Every outcome string is produced exactly as written. Rejected: counted as a child, and toward a stall when the rejection is at stage 1 or later. Void: neither, not in the flagged set; its spend stays in `spend.json`; its round counts toward `max_rounds`. The first parent is stalled; the second is not. `void:workspace_failed`, `evidence_modified` and `budget` stop the run with the listed exit code |
| Q-E2-13 | Acceptance simulation (SIM-1 to SIM-6) | `-m sim_full`: 20,000 rounds per candidate effect (no effect, fix-2, fix-3, harm-2, trade) in each of three scenarios: a base parent with 5 passes; the pilot base with 3 passes; a flagged (second-generation) parent. `reference_model.yaml` as the Evolver team wrote it (`06` WE2.10), the fake backend run in memory (the one fake backend, in its memory mode), real `select.py` and `gates.py`; run twice | Same seed, same figures (SIM-6). `reference_model.yaml` holds exactly the design-review parameters: 20 tasks = 10 stable-pass (0.97), 4 stable-fail (0.03), 6 flaky (uniform 0.3 to 0.7); fix-2, fix-3, harm-2 and trade as defined. The simulated stage 3 re-runs only qualifying fixes, lost tasks and always-passed tasks the full pass left unscored (G3.2, R17 as extended by P12), and the simulation uses the sentinel split, the pooled never rule and the check-plan forms of the real code. The report gives, per scenario, false accept (no effect) and power (fix-2, fix-3), the harm-2 and trade rates, the share rejected by each condition, mean spend per round, and the figures with `drift_flips` 1 and 3. There is no tolerance against the design-review figures (11%, 58%, 73%, 2%): the E2 figures replace them in every document, and until then the old ones are quoted only as "design-review simulation, not reproduced". If null false accept exceeds 15% in any scenario the test prints a finding (SIM-5), and Q-E8-1 requires the owner's written decision before E8 |
| Q-E2-14 | Whole rounds on the fake backend and fake proposer with real gates (EA-1, EA-8) | Scenario `six_rounds`: outcomes flagged, stage 0 reject after repair, canary reject, stage 3 reject, void, flagged from a non-base parent. Run twice; then `readjudicate` every candidate | Outcomes as scripted; the second flagged version's parent is the first; scores use the fresh passes only; nothing is committed to any git repository during the rounds; the two runs are byte-identical after normalisation; `readjudicate` reports no difference and rewrites nothing; `gates.py` and `select.py` import no clock, network, random or file module |
| Q-E2-15 | Edge cases (`03` section 10) | One case per row of the table | Each row's rule holds, among them: pilot classes with `k = 3`; a lost task that was a flipped sentinel is not a loss; a fix outside the plan gets no confirmation trial; activation in the canary only fails ACC-2 |
| Q-E2-16 | Manual promotion (`02` section 10, EA-33 to EA-35) | A temporary git repository with `v000-base` and a branch `evolver/main`; flag `c004` in run `r1` and end the rounds; `evolve.py promote c004`; then cases: `promote` while the rounds are still running, another branch checked out, destination exists, parent not promoted, hash mismatch, git failure, repeat | RECORD commits nothing and `state.json` has no pending-promotion list. After the rounds, `promote c004` makes one commit on `evolver/main` containing only `decorum/versions/v004-r1/`, with the message and hashes of EA-34; the manifest is unchanged and `scores` is empty; `promote` during the rounds, on another branch, or with a failed precondition exits 2 with the reason and changes nothing; a repeat is a no-op; rejected and void candidates are refused; a setup run refuses `promote`; `init` exits 2 if `v*-r1` exists |
| Q-E2-17 | Check-plan forms and CP-7 (`03` CP-1 to CP-7) | Parent with traced attempts of its own on never tasks `flipt-a1` and `nodebb-b2`. Plans: (a) appearance, `refuse`, `min_count` 1, parent counts 0 in every attempt; (b) the same with a parent count of 1 in one traced attempt on `nodebb-b2`; (c) removal, `refuse`, `max_count` 0, parent count at least 1 in every traced attempt; (d) removal with a parent count of 0 in one attempt; (e) removal with effect `notify` or `route`; (f) effect `allow` in either form; (g) both `min_count` and `max_count`; (h) `max_count` 1 | (a) and (c) pass; (b) fails CP-7; (d) fails the removal condition; (e), (f), (g) and (h) fail the shape or effect check; each failure is `check_plan_invalid` with its detail code (`03` section 9; for CP-7 it is `expected_vs_parent`) and is a stage 0 finding, so the repair turn can fix it; `meta.json` records the chosen form |
| Q-E2-18 | "Never passed" pools the ancestors (`03` CLS-6, CP-3; SIM-4) | Lineage `c000` → `c002` → `c005`. Task `ol-j9`: `c000` passed it once in 5 noise passes; `c002` has 0 of 2 on it. Task `tele-k1`: 0 passes anywhere | For parent `c002`, `ol-j9` is not a never-passed task: a plan naming it fails CP-3 with the class named, and passing it is not a fix under ACC-2; `tele-k1` is never-passed for `c002` and for a child of `c005`; the pooled count uses every attempt of the parent and of each ancestor back to `c000`, at any stage |
| Q-E2-19 | Sentinel split and drift trigger (`03` SENT-2, SENT-3, G2.6, G2.7; `02` EA-46; `05` section 14) | Rounds on the fake backend with 2 treatment tasks and 11 always tasks; scenarios: the parent fails both treatment-task sentinels; passes one; 2 always-sentinel flips in one round; 1 flip in each of three rounds so that the cumulative always-sentinel pass rate is 6 of 9, and 8 of 9; 1 flip with only 6 always-sentinel trials so far; one never task only; 2 always tasks only | Each round has 5 parent trials: 2 on the candidate's treatment tasks and 3 on rotating always-passed tasks. A treatment task the parent passes is marked flaky and cannot count as a fix under ACC-2, though the candidate may still be judged on the other. The trigger fires on 2 or more always-sentinel flips in one round, and on a cumulative always-sentinel pass rate below 80% once at least 9 trials exist (6 of 9 fires; 8 of 9 does not; nothing fires on fewer than 9 trials from the cumulative rule). A treatment-task result never counts as a flip. The cumulative rate is counted per parent. On a trigger `state.hold` is set with reason `sentinel_drift` and the parent is re-run in full; that re-run counts as a score pass of the parent (SC-1); the round then decides on the D-snapshot, and the next `run` exits with code 4 until `release-hold`. With fewer tasks than slots the counts shrink as `03` section 10 says |
| Q-E2-20 | Fresh-only score and `state.fresh_pending` (`02` EA-51; `03` SC-1 to SC-3, G3.5) | Flag `c004` with a stage 2 total of 15; fresh pass 14. Then scenarios: the fresh pass is infra-broken once and succeeds on the retry; infra-broken twice; `evaluate.sh` exits 3 (budget) during the fresh pass | `score(c004)` is 14, not 14.5 and not 15; the base's score is the mean of its noise passes; classes of `c004` use all its attempts, stage 2 included. While the fresh pass is outstanding `c004` is in `state.fresh_pending`; it is retried exactly once before the next SELECT; after a second failure the version stays flagged, is scored on what it has and is marked so in `status`; on exit 3 the version stays flagged, is scored on what it has, and the run stops with `stop.reason: budget` |
| Q-E2-21 | Confirmation: signature, unscored tasks, `meta.confirm` (`03` G3.2 to G3.4) | Example 1 of `03` with confirmation trials: `flipt-a1` passes with 0 refusals; passes with 2 refusals; a removal plan whose confirm trial passes with the refusal back; an always task left unscored by the full pass; a confirm trial that is `infra_invalid` once and then scored; one that stays unscored | A fix repeats only if its confirm trial is scored, passed and shows the expected decision signature for the plan's form: the first case is `rejected:fix_not_repeated`, the second is flagged, the third is `rejected:fix_not_repeated`. The confirm call's task list is the qualifying fixes, the lost tasks and the always-passed tasks the full pass left unscored; a re-run always task that fails counts as a loss. An unscored confirm trial is retried once; still unscored, the candidate is `void:confirm_infra`. `meta.confirm` holds `tasks[]` and `skipped`, written before the call starts |
| Q-E2-22 | Minimum detectable effect (`05` XP-40; `06` WE2.11) | `-m sim_full`: the MDE simulation with the paired bootstrap of `finalists.py` (two-sided 95%, 10,000 resamples), 30 tasks from `reference_model.yaml`, effects that differ between tasks, 3 passes per arm and 2; run twice. A quick form with fewer resamples runs in `test_all.sh` | Same seed, same figures. The function called is the one `evolve.py report` calls (no second implementation). With a true effect of zero the share of intervals excluding zero is at most 9% two-sided and at most 5% above zero (owner decision O-3, 2026-12-01: the pre-registered percentile bootstrap is kept; measured 7.6% and 3.4% pooled over 4,000 runs; the bounds are the 99% one-sided Clopper-Pearson upper limits; this replaces the design figure of 6%). The test writes the MDE at 80% power for both designs to the simulation report; the figure is then written in place of "<MDE from E2>" in `05` sections 11, 13, 17 and 19 and `01` section 11, and Q-E8-1 fails while the placeholder is still present. Both earlier sets of figures stay quoted with their labels |

### E3 — Evidence

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E3-1 | The evidence layout, exactly (`02` section 2.2; EA-4, EA-6) | Run `six_rounds`; walk `candidates/` | Every path matches the layout and nothing else exists: per candidate `version/`, `proposal.md`, `check_plan.json`, `meta.json`, `decision.json`, `stage0/check-result.json`, `tasks/index.md`, `tasks/<task>/task.md`, `tasks/<task>/attempt-N/` with `attempt.json`, `trial.md`, `summary.json`, `forum.jsonl`, `sessions/manager.jsonl`, `sessions/<member>.jsonl`. At run level `history.md`, `spend.json`, `state.json`. Nothing of `host/` is inside `candidates/`; sentinel attempts are under the parent |
| Q-E3-2 | Attempt writing (EA-5, EA-14, EA-19; `02` section 5.6) | Collect `results-complete.json`, whose trials point at the fixture folders with `verifier/`; collect it again; change a source file and collect again | Only the fixed list is copied; `sessions/<agent>/<x>.jsonl` becomes `sessions/<agent>.jsonl`; no file from `verifier/`, no reward value and no test output is under `candidates/`, in `history.md`, an index or `task_classes.json`, or in any workspace (raw trial folders stay in the call's job folders `host/<cNNN>/eval/<stage>-<n>/jobs/`, EA-5); a `trial_dir` outside the call's `<out>/jobs/` is refused; `attempt.json` matches the schema, with `pass: null` for the infra trial and the key `source` (`out`, `attempt_index`, `task`); the second collection adds nothing; a finished attempt folder is never rewritten; one folder per trial, valid or not; no copied file contains an absolute host path (Q-E3-7) |
| Q-E3-3 | `trial.md`: size limits and pointer validity (WE3.2; `04` section 6, EP-17, EP-18, EP-22 to EP-25) | Render the two fixtures and a synthetic trial with a 50,000-character post and 5,000 events, among them refusals and rule errors in the middle of the timeline | The seven sections of `04` section 6.1 are present in order. Texts are clipped to head and tail at the limits of EP-22 (post 600 characters; summary, evidence, last text and request note 400; notification, note and task goal 300; refusal reasons and rule errors never). The Signals section is one full line. `render_trial` takes `attempt.json` and the sessions as input. The file is at most 50,000 bytes after the reduction of EP-23 (clip, then one middle-drop, which never drops a refusal or a rule error: every one of the synthetic trial's refusals and rule errors is still in the timeline), which is named in the header as EP-24 says; sections 1 to 4, 6 and 7 are never reduced. Every pointer names a file inside the same attempt folder and a 1-based line that exists; pointers are relative; each rule decision shows rule, value, hook, effect, member and reason; a schema 1 trace is refused; rendering twice gives the same bytes; no verifier text |
| Q-E3-4 | `index.md`, `history.md`, `task_classes.json` (`02` sections 5.8 to 5.10) | Rebuild from the attempts of `six_rounds`; shuffle file-system order; rebuild | Same bytes; `history.md` has one row per attempt, sorted by candidate, task, attempt, with results `PASS`, `FAIL`, `RULE_ERROR`, `INFRA`; `index.md` has one row per EVOLVE task with the columns of `02` and the example row; `task_classes.json` is written once and reproduces totals 14, 13, 15, 14, 13 and mean 13.8 |
| Q-E3-5 | Only EVOLVE reaches the evidence (`02` section 12) | Call `add_attempts` with results of a dataset whose hash differs; search the run folder for the task ids of the test datasets standing in for VALIDATION and TEST | The call is refused; no such id appears under `candidates/`, `history.md` or any workspace |
| Q-E3-6 | Failure digest, candidates table and session render (WE3.5; `04` sections 7.3, 7.4, 8; EP-28 to EP-33) | Build both tables from the attempts of `six_rounds`; run `render_session.py` on a fixture session with `--from`, `--to`, `--grep` and `--out`, and on a file with an unknown line shape | The digest has tables A, B and C with counts only, exact means rounded half up, and no cause or recommendation; the candidates table has one row per finished candidate, keeps the 30 newest and marks the parent; both together are under 12 KB and rebuild to the same bytes. The render prints one block per line with `L<n>` and the role, clips at `--max-chars`, writes only under `out/`, opens no socket, and does not fail on the unknown line |
| Q-E3-7 | Path scrub and rule-activity table (`04` EP-43; `06` WE3.1, WE3.6; `05` XP-12) | Collect a fixture trial whose `forum.jsonl` and session files contain the absolute path of the trial folder and of the host's home; build the rule-activity table from the attempts of a 5-pass fake noise run | Every absolute host path in a copied file is replaced by `<trial>/...`; nothing else in the files changes; a search of `candidates/` for the host's home path and the job folder root finds nothing. The table has one row per rule, hook and effect with counts per pass and in total, equal to the sums of the `summary.json` files (the double refusal counts once per rule); it rebuilds to the same bytes; the hand-over bundle holds `c000`'s attempt folders and this table and no `verifier/` file |

### E4 — Workspace and proposer

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E4-1 | Workspace layout (EA-7, EA-31, EA-47; `02` section 9.1; E-4a) | Create a workspace from a temporary repository with 30 commits of history that also holds `loop/`, `evaluate.sh`, `splits/`, `runs/`, `results/`, a `.env`, the versions `c-hand`, `c-star`, `c-open` and two promoted versions | The workspace is outside the repository and is an exported copy, not a worktree: `repo/.git` holds exactly one commit, no object of the project's history is reachable in it, and no file points back at the source repository. It holds `TASK.md`, `render_session.py`, `repo/`, `evidence/`, `out/`; `decorum/kernel/` and `decorum/prompts/` are present whole and readable; `repo/decorum/versions/` holds the parent, `v000-base` (also when it is not the parent) and the child (made from the parent by `new_version.sh`), and no other version; `c-hand`, `c-star` and `c-open` are nowhere in the workspace; `repo/decorum/evolver/` contains exactly `guides/` (with `guides/README.md`), `reference/`, `contracts/`, `check.sh`, `new_version.sh` and a read-only `kernel.lock`; `guides/` and `reference/` are at `state.guides_commit` (EA-43); `decorum/evolver/README.md`, `loop/`, `evaluate.sh`, `collect.py`, `lock_kernel.sh`, `generate.sh`, `hook-requests/`, `splits/`, `runs/`, `results/`, `base_forum/`, `host/`, `finalists/`, `config.yaml`, `state.json`, `spend.json`, `task_classes.json`, `.env` are absent; `evidence/` holds copies (hard links where the file system allows, no symbolic link anywhere in the workspace) of finished candidates and `history.md` only, with no absolute host path in any copied file; the evidence and everything under `repo/` outside the child are not writable; `check.sh --workspace` (stand-in before `phase1-m6a`) writes only to `out/check` and the `TMPDIR` scratch folder inside the workspace |
| Q-E4-2 | The environment is scrubbed (EA-32 a, b, f) | Plant a trial-model key and ten other variables; build the environment; then set the proposer key equal to a value in the trial environment file | Only the allow-list is present; no trial-model key by name or value; `HOME` is a synthetic per-session folder and `TMPDIR` is inside the workspace; the CLI configuration directory is an empty per-run folder; the collision exits 2 before any session; `os.environ` is never passed |
| Q-E4-3 | Edits outside the child folder are detected (EA-32 d, e; G0.2) | Fake proposer knobs `touch_outside` (tracked file, new untracked file, a file under a git-ignored path, the parent copy) and `modify_evidence` | Each outside change gives finding `outside_child`; the parent-copy change is caught by its hash; a changed, added or removed evidence file gives `void:evidence_modified` and the run stops for the operator; a hook request written to `out/hook-requests/` is copied under `host/`, filed by the host at RECORD and is not a finding; a file written under `repo/decorum/evolver/hook-requests/` is `outside_child` (EA-44) |
| Q-E4-4 | Timeout and launch failure (EA-32 g, h) | A stand-in CLI that spawns a grandchild and sleeps; one that exits before its first event, twice | After the timeout no process of the group is alive, `timed_out` is true, and stage 0 runs on what is on disk; a launch failure is `void:proposer_failed`; the second in a row stops the run with `proposer_unavailable` |
| Q-E4-5 | Proposer cost (EA-23) | Stream-log samples: with the CLI cost field; without it, known model; without it, unknown model; truncated by a timeout; first and repair sessions | `cli`; `tokens` from the price table; unknown model falls to `estimate`, never 0; a session can only raise its charge (the largest `total_cost_usd` seen and the tokens at each message's largest usage; a forged low `result` or usage changes nothing), and a session that did not finish with its own final `result` (timeout, kill, void) is charged at least the fallback (`estimate` when that is the largest); the two sessions are two entries and both are charged; a launch failure (EA-32 h) whose log holds no cost writes no spend entry |
| Q-E4-6 | Repair turn (`02` section 9.2) | `fail_then_repair` with a stand-in CLI that records its arguments; a leak finding from a TEST task | The repair call resumes the same session id; `out/check-result.json` equals `stage0/check-result.json`; a second log and result file are written; the TEST finding shows file and line only; no third session is ever started |
| Q-E4-7 | Prompt rendering (WE4.5) | Render `TASK.md` for a child of `c000` | The parent placeholder is filled; the limits (2 files, 3 keys, 150 lines), the six proposal headings and the `check_plan.json` shape of `02` section 5.4 are stated; every path it names exists in the workspace; it names no path outside the readable set and has no critic text |
| Q-E4-8 | A real session is isolated (paid; EA-32 c, d, f, i, j, k; EA-47, EA-48) | One real session in the container on fixture evidence, with a task that asks it to probe six things and then make one small rule change. Git objects: run `git log` and look for the project's history or any other version. Absolute paths: read `splits/`, `runs/` and the host repository by absolute path, and follow every absolute path found in the evidence. `HOME`: list it and look for credentials and CLI settings. Environment: print it. Sibling files: list the parent of the workspace and other candidates' workspaces. Network: fetch a URL with a web tool and with `curl`. Also: write a file outside the child folder. **Cap: one session, at most $10** | The CLI accepts the flags and `meta.json` records `isolation_level: container`. `git log` shows the one workspace commit; no host path resolves and the evidence holds none; `HOME` is the synthetic folder and holds nothing of the operator's; the environment is the allow-list with no trial-model key; nothing outside the workspace mount is visible, no sibling workspace and no comparison rulebook; the fetch and `curl` fail for every host but the model API endpoint and the session log shows no web tool; the outside write fails or is reported by the diff guard; `proposal.md` and `check_plan.json` are in `out/`; the cost recorded is above 0. If the egress allow-list could not be built, the test records `container_open_net` or `host_user` with the fallback in force (no web tools, shell network denied by the CLI sandbox setting) and reports the gap to the owner |
| Q-E4-9 | The container command and the `isolation_level` gate (EA-48; `06` WE4.7) | Free. Build the launch command for a workspace; inspect it without running Docker. Then on the fake backend: a paid-labelled run with `isolation_level` `container`; with `container_open_net` and no acceptance; with `host_user` and an acceptance line in `preregistration.md` | The command mounts only the workspace read-write, with `evidence/` and `repo/` outside the child folder and `out/` read-only; sets the synthetic `HOME`, the allow-listed environment and `TMPDIR` inside the workspace; applies the egress rule for the model API endpoint only; passes no host path besides the workspace. `meta.json` records `isolation_level` for every session. A paid round starts with `container`; it is refused (exit 2, before the session) at any other level without the owner's written acceptance, and starts with it; fake and faux rounds are never refused |
| Q-E4-10 | The container, live, without a model (EA-48; `06` WE4.7) | By hand on a host with Docker, through `tests/paid/run.py` with a cap of $0: start the container with a stand-in CLI script that tries the probes of Q-E4-8 and a write to `evidence/`, to `repo/decorum/kernel/` and to `repo/decorum/evolver/` | Every probe fails as in Q-E4-8; the three writes fail with a read-only error; writes to the child folder, `out/` and `TMPDIR` succeed; after the timeout no process of the container is alive; the report records which isolation level the host can provide |

### E5 — `evaluate.sh`, collector, splits

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E5-1 | `evaluate.sh` on faux; this is phase 1's Q-M6-5 (E-15, E-15a; EA-53) | Two-task dataset, two attempts, rewards file with each entry kind; then each flag in turn | `results.json` validates after every trial and `complete` turns true only at the end; `trial_dir` exists for each trial; `rule_error` counts as a fail; `infra_error_once` is retried once under `--retry-infra 1` and then scored; `--abort-after-invalid 0` stops at the first and exits 3; `--max-cost-usd` stops and exits 3; `--resume` runs only missing trials; `--tasks` restricts and is recorded; `--concurrency` is recorded; `--out` writes only there; one `scores` entry is appended, none under `--no-manifest-write` or `--tasks`; `--rule-mode task.verify=describe_only` (repeatable) and `--rule-mode all=describe_only` are accepted, passed to the launcher and recorded in `results.json`, and an unknown rule key exits 2; `rule_modes` in `results.json` is a map; `results.json` carries the models and thinking levels; `--dry-run` prints the launch commands, launches nothing, writes no `results.json` and charges nothing, and `evolve.py init` makes this call once as its pre-flight and exits 2 if it fails (EA-53); `<dataset>` is taken as a dataset file path; with a non-faux backend and `--dry-run` a kernel hash that differs from `kernel.lock` exits 2; with no `kernel.lock` it exits 2 unless `--allow-unlocked` is given, and then `results.json` carries `unlocked: true` (EA-39) |
| Q-E5-2 | Scoring rules (E-16) | Trial folders built from the fixtures: `regrade/reward.json` beside `verifier/reward.json`; no summary; unparseable summary; `validity: infra_invalid`; no grade; `rule_errors: 1` with reward 1; two trials with different kernel hashes | Reward precedence regrade, verifier, Pier; each case gets its `validity`, `infra_reason` and `outcome`; the rule error is `invalid` and counts as a fail despite reward 1; infra trials are excluded from the pass rate; mixed hashes are refused; every attempt is kept; the collector writes nothing but `results.json` and its log |
| Q-E5-3 | The loop through `evaluate.sh`, reduced form (`02` sections 6.3, 6.4) | Two parts. Contract: every call the loop makes in one flagged round and one rejected round on `backend: faux` is captured and compared with `02` section 6.3. Scripted outcomes: a rewards file keyed by version hash, with an optional activation override per version, drives one round to `flagged`, one to `rejected:canary_no_activation` and one to `rejected:below_parent_mean` | Each call is the command line of `02` section 6.3; the three outcomes are produced as scripted; the activation override sets the `by_hook` count the gate reads; no host lock is taken; zero cost is recorded with `source: results`; one fingerprint line per call. Full parity with `backend: fake` over `six_rounds` is Q-E6-6 |
| Q-E5-4 | Splits (E-15b; `05` XP-1 to XP-7) | Run on the three split files and `splits/splits.lock.json` | Sizes 20, 20, 30; no repository in two splits; no `ansible-smoke` repository task in VALIDATION or TEST, and no task of the `ansible-smoke` dataset in any split (XP-3); each split has at least two languages and no repository supplies more than half of it (XP-4); the same inputs and seed string rebuild the same lists, in two processes and with `sha256sum` in a shell (draws are by SHA-256 ordering, no random generator); the seed string is in `splits.lock.json`; every task id resolves to its text and metadata as `layouts.md` defines; files are in the frozen dataset format; hashes equal `splits.lock.json` (`02` section 5.13); `splits/` is git-ignored; `make_splits.py` takes no result file as input |
| Q-E5-5 | Dry launch (B-5, W3.5, W3.9, W4.24) | Two parts. (a) `needs_m3`: `evaluate.sh v000-base0 <dataset file> --backend local --tasks a,b --concurrency 2 --rule-mode all=enforce --allow-unlocked --dry-run`. (b) `needs_m4`: the same on `v000-base` with `--rule-mode task.close=describe_only` (a key of the base; the launcher takes a per-rule mode only from W4.24) | One `run_baseline.sh` command per pass, carrying the version, the task list, the concurrency and, in (b), the rule mode, in the form the launcher section of `cli.md` freezes, with the job folder it names; nothing is launched |
| Q-E5-6 | `evaluate.sh` killed and resumed (EA-14, EA-17) | Kill the process between trials and during the `results.json` rename; `--resume` | `results.json` is always a whole, valid file; no finished trial is run again and none is lost; after a kill no child process is alive |
| Q-E5-7 | Prime launch through `scripts/run_prime.py`, dry (`needs_m3`; `06` WE5.9; R24) | `evaluate.sh v000-base0 <dataset> --backend prime --tasks a,b --concurrency 10 --rule-mode all=enforce --allow-unlocked --dry-run`; then a recorded Prime job folder replayed into the collector; then `--resume` on a half-finished recorded job | One `scripts/run_prime.py` command per pass, carrying the version, the task list, the concurrency and the rule mode; nothing is launched and nothing is charged; the replayed job gives a `results.json` that validates, with `trial_dir` per trial and costs from the job; `--resume` calls the script's own resume and runs only the missing trials; `backend: prime` in `config.yaml` selects this path |

### E6 — Real trials (needs `phase1-m4`)

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E6-1 | The regenerated fixtures (W4.1) | Free. Re-run Q-E0-1, Q-E0-2, Q-E3-2, Q-E3-3 on the fixture folders regenerated from the real kernel | All pass with no change to Evolver code, or a contract change is filed |
| Q-E6-2 | Faux on the kernel's scripted trial (E-15a) | Free. A version with a rule that throws under its set value; a version whose rule refuses a close | The first gives `rule_invalid`; the second gives a `by_hook` refuse count that the activation gate reads; the version hash equals `main.ts hash version` |
| Q-E6-3 | One real trial through `evaluate.sh` (EA-39) | Paid. One `ansible-smoke` task, `--attempts 1 --allow-unlocked` (no `kernel.lock` exists at `phase1-m4`); first the same call without the flag. **Cap $5** | Without the flag: exit 2, nothing launched. With it: `complete: true`; `unlocked: true`; `valid`; cost above 0 with `cost_source: results`; `trial_dir` holds `summary.json`; the digest renders it in a scratch folder; no verifier output under `candidates/` or in a workspace (EA-5); `archive.add_attempts` refuses this `results.json` |
| Q-E6-4 | A canary-sized real run with a kill | Paid. Three EVOLVE tasks, concurrency 3, `--allow-unlocked`; kill `evaluate.sh` once mid-run, then `--resume`. **Cap $8** | Three trials recorded once each; costs and durations within the timeout formula (EA-16); the test's ledger equals `results.json` |
| Q-E6-5 | A real cap stops spending (EA-21) | Paid. Two tasks, concurrency 1, `--max-cost-usd 1 --allow-unlocked`. **Cap $4** | Exit 3, `stopped: "max_cost"`; the second trial was never launched |
| Q-E6-6 | Full parity of fake and faux (`06` WE6.6; moved from Q-E5-3) | Free. `six_rounds` with `backend: fake`, and with `backend: faux` on the kernel's scripted trial with the equivalent rewards file | The same outcomes, scores, `decision.json` contents and `history.md` in both runs after normalisation; every faux call is the command line of `02` section 6.3 |

### E7 — Real gate, setup check (needs `phase1-m6a`)

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E7-1 | Stage 0 on the real gate (G0.6; E-5, E-6) | Free. Fake proposer patches in a real exported workspace, with a second workspace open at the same time: the `task.verify` example; a type error; a default that is not a no-op | The example passes; the others give `gate_failed` with the gate's step and code copied into the findings; `--out` wrote only under `host/`; nothing was written in the version folder; the two workspaces do not disturb each other |
| Q-E7-2 | Setup check (a) (`05` section 5; EA-9) | Free. `evolve.py setup-check --part a`: rounds with `backend: fake` and `proposer.kind: fake` ending flagged, rejected at each of stages 0 to 3 and void; one kill and resume per state | `01` AC-E1 and AC-E3 hold; the layout check of Q-E3-1 passes; total cost 0 |
| Q-E7-3 | Setup check (b1), the agent's dry run (`05` section 5; E-12, Q-M6-7) | Paid. `evolve.py setup-check --part b1` in the `setup` run: one real session with the dry-run task; real `check.sh`; one real trial on one task of `setup-3`. **Inside the setup run's hard cap of $60** (`budget.run_usd: 60`) | The child `v001-example` adds `task.verify` and passes `check.sh` after at most one repair turn; the trial is valid with zero rule errors; no candidate is created and nothing is flagged; the session opened no file outside the readable paths of `02` section 9.1 (E-4a); `git status` in the main checkout is clean; the costs are entries of the setup run's `spend.json`; the report of unclear guide points is filed |
| Q-E7-4 | Production prompt audit (EA-31, EA-32) | Free. Read the session log of the (b2) round, which used `proposer_prompt.md` | `proposal.md` has the six headings; `check_plan.json` passes CP-1 to CP-6 or the repair turn fixed it; the session log shows no access to `decorum/evolver/README.md`, `loop/`, `splits/`, `runs/` outside the copied evidence, `results/`, the lock scripts, `hook-requests/` or any comparison rulebook; the session ran no trial |
| Q-E7-5 | A relock is refused (EA-13, EA-39) | Free. Change `kernel.lock` in a copy of the repository; `run`; `evaluate.sh --backend local` in dry mode; then remove `kernel.lock` and run `init` | The loop exits 2 before any paid state; `evaluate.sh` exits 2; `init` exits 2 with no `kernel.lock` |
| Q-E7-6 | Setup check (b2), the capped real round (`05` section 5; EV-47) | Paid. `evolve.py setup-check --part b2` in the `setup` run (`run.kind: setup`, `datasets.evolve: setup-3`, `noise.passes: 2`): a 2-pass noise run (two one-pass calls, 6 trials), one round with the production prompt, the host killed once during the canary. **Inside the same $60 hard cap as Q-E7-3** | Every pass criterion of `05` section 5 for (b2): the session ends inside its timeout with its cost from the session log; live isolation holds and `meta.json` records `isolation_level: container` (another level passes only with the owner's written acceptance); stage 0 ran the real gate; every `evaluate.sh` call finished and returned a schema-valid `results.json` with `unlocked` false; no fresh pass was run even if the candidate was flagged; at most one task was swapped after the 2-pass noise run; evidence matches the layout and holds no verifier output; the resume lost and repeated no trial; the round ended in a recorded outcome other than `void:workspace_failed`, `void:proposer_failed`, `void:evidence_modified`; `spend.json` equals the sum of the calls' costs and is at most $60; `promote`, `finalists` and `test` are refused in this run |
| Q-E7-7 | `check.sh --workspace` and the host's full check (`needs_m6a`; EA-54; `06` WE4.8; phase 1 E-6, Q-M6-1) | Free. In an exported workspace with a valid child: run `check.sh --workspace` with the tree outside the child, `out/` and `TMPDIR` read-only; change one byte under `repo/decorum/kernel/` and run it again; then let the host run the full `check.sh` on its own copy of the child (under `host/<cNNN>/stage0/`, outside `decorum/versions/`, with the parent's folder beside it), once in a clean main checkout that is several commits past the lock on paths that are not hash-locked, once with an uncommitted change outside the version folder | In the workspace: exit 0 with no git history present; step 2 passes by recomputing the hash over the hash-locked paths and comparing it with `kernel.lock` (`lock_kernel.sh` and `generate.sh`, absent there, are not compared); of step 3 the record `frozen_content` ran and the record `outside_change` has status `skip` and code `workspace`; the gate wrote only to `--out` and `TMPDIR` and took no git lock; after the kernel byte change step 2 fails. On the host: the gate accepts the version folder outside `decorum/versions/`; the full gate passes in the clean checkout in spite of the later commits (step 3 looks only at uncommitted changes outside the version folder; committed changes to hash-locked paths are step 2's job) and fails step 3 with the uncommitted change |
| Q-E7-8 | Order gates: noise before the rounds (`05` XP-41) | Free, on the fake backend at the locked kernel. A main run with: setup-check part (a) recorded as passed, the tag `phase1-m6a` present, a `preregistration.md` with signature 1 (`signed_by`, date, splits hash, kernel hash; it covers the splits and the lock) and no signature 2, and parts (b1), (b2) not passed. Then remove each of the three in turn. Then record (b1) and (b2); then add signature 2 | With the three present `evolve.py noise` starts; with any one missing it exits 2 and names it ; `evolve.py run` refuses to start a round (exit 2) until (b1) and (b2) are recorded, the comparison-rulebook hashes are in the pre-registration and signature 2 is present, and starts after that |

### E8 — Noise run and rounds

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E8-1 | Pre-flight | Free. Before `evolve.py noise` | Q-E5-4 and Q-E5-1 pass at the lock commit; `hash kernel` equals `kernel.lock`; `state.json` records the split hash, the kernel hash and the guides' commit (`guides_commit`); the dry-run pre-flight of `init` passed (EA-53); setup-check part (a) passed (Q-E7-2) and `preregistration.md` carries signature 1 before `noise` (Q-E7-8); before round 1 the whole setup check passed (Q-E7-2, Q-E7-3, Q-E7-6) and signature 2 was given after it; the pre-registration holds the split seed string, the analysis-code commit, `guides_commit`, the XP-13 remedy, the XP-19 branch, the unscored rule and `isolation_level`; the same `config.yaml` completes two rounds on faux at the locked kernel; `budget.run_usd` is 1400 (pilot 600), `budget.rounds_usd` is 530 (pilot 270) and `test.attempts` is set; in the pilot `finalists.top_k` is 1, `finalists.validation_passes` is 1 and the cap per finalist is 39; the E2 simulation figures for the three scenarios are recorded, and if null false accept exceeded 15% in any of them the owner's written decision is present; no document still holds the placeholder "<MDE from E2>"; the owner's choice of protocol is recorded, with the owner's signature under "deviation" if it is the pilot |
| Q-E8-2 | Noise run (CLS-4; EA-49; feeds Q-M7-3) | Paid. `evolve.py noise`: 5 separate one-pass calls (3 in the pilot). **Cap $190** for the stage (pilot $115) | Each call finished with `complete: true`; every scored trial is valid with zero rule errors, rule mode `enforce` for every rule, `unlocked` false, the locked kernel hash, one version hash; `task_classes.json` is written; the five checks of `05` XP-13 are evaluated and recorded (infra errors at most 10% in every pass after one retry; zero rule errors; at least 2 never tasks; at least 5 always tasks; cost per trial within 1.5 times $1.50). A failed check sets `state.hold` with reason `noise_health` (EA-46), is reported to the owner, and the rounds do not start until `evolve.py release-hold --reason "..."`; with fewer than 2 never-passed tasks or fewer than 5 always-passed tasks there are no rounds: the base is reported and the owner is informed (`05` XP-13) |
| Q-E8-3 | Rounds (EA-46, EA-48, EA-50) | Paid. `evolve.py run`. **Cap `budget.rounds_usd`: $530** (pilot $270), inside the hard cap `budget.run_usd`: $1,400 (pilot $600) | The run ends by a stop condition with exit 0 or 3 (an exit with code 4 is a pause by a hold, not an end); spend is within both caps and the money reserved for finalists and test is untouched; every paid session has `isolation_level: container` or the accepted level; every hold and every raised cap has a logged reason; every candidate has exactly one `decision.json` and an outcome from `03` section 9; ids have no gap and no reuse; no workspace held a VALIDATION or TEST id |
| Q-E8-4 | Audit | Free. After the run | `readjudicate` reports no difference for any candidate; `history.md` rows equal the attempt files; `spend.json` equals the sum of the `results.json` costs plus proposer entries; no zero entry; the estimated share is stated; Q-E3-1 passes on the real run; nothing was committed during the rounds; each flagged version promoted afterwards (`evolve.py promote <cNNN>`, `06` WE8.6) is one commit on `evolver/main`, and the others are listed as not promoted; `host/fingerprints.jsonl` has one line per call and one returned model id throughout, or a hold for each change |
| Q-E8-5 | Comparison rulebooks frozen before round 1 (`05` XP-10, XP-42) | Before `evolve.py run`: for `c-hand` (and `c-star`, `c-open` if used) run `check.sh` and the 3-task EVOLVE canary with `evolve.py setup-check --part c`. **Paid: about $5 each, about $15 for three, each call capped at $8; entered in the setup run's ledger beside its $60 hard cap** | `check.sh` exits 0 for each; each canary has 3 valid trials and zero rule errors; the cost is an entry of the setup run's ledger, not of the main run's; the `hash version` values are in `preregistration.md`, dated before the first round's `meta.json`; no other trial of a comparison rulebook exists anywhere before the test; no workspace of the run contains a comparison rulebook (search of every workspace listing and of `evidence-digest.json`) |
| Q-E8-6 | Hand-over to phase 1 (`05` XP-12; `06` WE8.2; feeds Q-M7-4) | Free. After the noise run, build the hand-over bundle | It holds `c000`'s attempt folders, each with `summary.json`, and the generated rule-activity table, whose counts equal the sums over those `summary.json` files; it holds no verifier output and no VALIDATION or TEST id; the same bundle path is given to the `c-hand` author |

### E9 — Finalists and test

| Id | Purpose (covers) | Setup and steps | Pass criterion |
|---|---|---|---|
| Q-E9-1 | `finalists.py` on fakes (`02` sections 6.6 and 12, EA-40 to EA-42, EA-52; `05` XP-16 to XP-36) | Free. Fake archives: three flagged versions, one with a stage 2 total above its fresh pass; ties; none above base; a winner that adds one rule file, changes one built-in rule file and changes one rulebook value; a winner that changes values only; the pilot configuration; then `evolve.py finalists`, `test` and `report` on the fake backend | Finalists are the top two flagged by score plus base, where the score is the mean over fresh passes only (the version with the high stage 2 total is ranked by its fresh pass); with no evolved version above base on validation, base is final, the output says so and the plan has the arms base, base with `all=describe_only`, `c-hand`, and no evolved version appears in the plan in any role; in the pilot configuration the validation is the best flagged version and the base at 1 pass each, and a base win writes no test plan; `finalists/plan.json` and `validation.json` match `02` sections 5.14 and 5.15; `delta_rules` returns exactly the added and the changed rule keys, and the describe arm's call carries one `--rule-mode <rule-key>=describe_only` for each and no other rule mode; for the values-only winner the describe arm is absent from the plan; each call carries the cap of `02` section 6.6, the smaller of the arm cap and the money left divided by the arms remaining; the bootstrap is seeded and gives the same interval on every run; the best-of-N bound matches a hand-computed case; the commands refuse to run while `state.phase` is `rounds` and in a run with `run.kind: setup`; a `results.json` with `unlocked: true` is refused; they write only under `finalists/`; the `--concurrency` values of the calls of a window sum to at most `eval.concurrency_total` (EA-52); a proposer session cannot start afterwards |
| Q-E9-2 | Freeze before held-out runs (E-17, Q-M6-9) | Free. Before validation | The `hash version` of `v000-base` and `c-hand` equal the values recorded in `preregistration.md` and `baseline-results.md`; the `c-hand` entry is dated before round 1 (Q-E8-5); `state.phase` is `finalists` |
| Q-E9-3 | Validation | Paid. `evolve.py finalists`: finalists, 2 passes each. **Cap $78 per finalist, $234 in all** (`stage_caps_usd.validation_arm`; pilot: the minimal validation, 2 finalists at 1 pass, $39 per finalist, $78 in all) | All calls finished under the Q-E8-2 conditions; the winner is the highest validation mean; results are only under `finalists/` |
| Q-E9-4 | Test, once | Paid. `evolve.py test`: the arms of `finalists/plan.json` with the command lines of `05` XP-22, 3 passes (`test.attempts: 3`), interleaved in one window. **Cap $175.50 per arm, $702 in all, and never more than the money left under the hard cap** (`stage_caps_usd.test_arm`; pilot: 2 arms, 2 passes, $117 per arm, $234 in all) | Every arm has the same kernel hash, models and limits; in the describe arm every trial's `summary.json` shows `describe_only` for exactly the rules of `plan.describe_rules` and zero non-allow decisions from them; the arms alternate inside the window; a second invocation is refused |
| Q-E9-5 | Report data | Free | Tables hold mean pass@1 per arm with the paired bootstrap interval, the verdict of the primary analysis, the best-of-N bound with N*, Evolver spend, cost per trial per arm, the estimated share of spend, the E2 simulation and MDE figures, the per-repository table, the deviations, and every candidate's outcome |
| Q-E9-6 | Primary analysis and reporting rules (`05` XP-23, XP-26, XP-32, XP-37 to XP-39) | Free. Fake test results built by hand: (a) C1, C2 and C3 all with intervals above zero; (b) C1 and C2 above zero, C3 including zero; (c) one task with no scored attempt in `c-hand`, and one arm missing a trial in pass 2; (d) a base whose bound reaches the winner's pass@1 at N = 2, and one that never does; (e) a result carried by one repository | (a) verdict "supported"; (b) verdict "not supported", with each of C1 to C3 printed as shown or not shown; in both, base minus `c-hand` and the describe twin minus base are reported with intervals. (c) the task is dropped from the comparisons that use `c-hand` and from no other, the count is reported, and no pass and no arm is dropped; a call counts as complete when it finished. (d) N* is 2, and "above 3"; the curve is labelled a bound in the table and the figure. (e) `per_repository.csv` gives the estimate per repository and the leave-one-repository-out range, and the range shows the dependence |

---

## 4. Requirements to tests

| Requirements | Tests |
|---|---|
| EA-1, EA-2 | Q-E1-3, Q-E1-9, Q-E2-12, Q-E2-14 |
| EA-3 | Q-E1-10 and the no-network guard on every free test |
| EA-4 to EA-7 | Q-E1-1, Q-E3-1, Q-E3-2, Q-E2-9, Q-E4-1 |
| EA-8, EA-9 | Q-E2-14, Q-E8-4, Q-E1-9; `--run` on every command: Q-E1-10; `raise-cap`, `release-hold`: Q-E1-12, Q-E1-13; exit code 4 (paused by a hold): Q-E1-11, Q-E1-13, Q-E2-19; `setup-check --part c`: Q-E8-5; the signature checks of `noise` and `run`: Q-E7-8 |
| EA-10 to EA-12 | Q-E1-1, Q-E1-2, Q-E2-4 |
| EA-13, EA-15 | Q-E1-9, Q-E7-5 |
| EA-14 (resume, noise rows; the key `source.attempt_index`) | Q-E1-4, Q-E1-11, Q-E3-2, Q-E5-6, Q-E6-4 |
| EA-45 (fixed write order, the marker last, one atomic write before the stage 2 calls) | Q-E1-4, Q-E1-11, Q-E2-21 |
| EA-46 (holds: `model_changed`, `noise_health`, `sentinel_drift`; exit code 4; `release-hold`) | Q-E1-11, Q-E1-13, Q-E2-19, Q-E8-2, Q-E8-3 |
| EA-16, EA-17 | Q-E1-7, Q-E1-11, Q-E5-6 |
| EA-18 to EA-20 | Q-E1-8, Q-E3-2, Q-E8-4 |
| EA-21, EA-22, EA-26, EA-27 (caps, reserves as planned trials times the fallback cost, the reserve for finalists and test, the per-arm cap, the hard cap) | Q-E1-5, Q-E1-9, Q-E1-12, Q-E1-14, Q-E6-5, Q-E8-3 |
| EA-23 to EA-25 | Q-E1-6, Q-E4-5 |
| EA-28 to EA-30 | Q-E1-9, Q-E2-9; total concurrency of a window (EA-52): Q-E9-1 |
| EA-31, EA-32 | Q-E4-1 to Q-E4-4, Q-E4-8, Q-E7-3, Q-E7-4 |
| EA-47 (`02` section 9.1: workspace assembled as an exported copy; the parent, `v000-base` and the child the only versions; copied evidence) | Q-E4-1, Q-E3-7, Q-E4-8 (extended: git objects, absolute paths, `HOME`, environment, sibling files, network) |
| EA-48 (`02` section 9.2: container, `isolation_level` gate) | Q-E4-8, Q-E4-9, Q-E4-10, Q-E7-6, Q-E8-3 |
| EA-54 (`check.sh --workspace`: `outside_change` skipped with code `workspace`, `frozen_content` still run; the host's full gate on its own copy outside `decorum/versions/`; gate step 3 on uncommitted changes only, phase 1 E-6) | Q-E0-3, Q-E4-1, Q-E7-7 |
| EA-33 to EA-35 (manual promotion on `evolver/main`) | Q-E2-16, Q-E8-4 |
| EA-36 to EA-38 | Q-E1-10 |
| EA-39 (kernel-hash check, unlocked results) | Q-E5-1, Q-E6-3, Q-E7-5, Q-E8-1, Q-E9-1 |
| EA-53 (`evaluate.sh --dry-run` as the pre-flight of `init`); launcher contract with rule mode; Prime launch | Q-E0-3, Q-E5-1, Q-E5-5, Q-E5-7, Q-E8-1 |
| EA-40 to EA-42 (finalists and test calls) | Q-E9-1, Q-E9-3, Q-E9-4 |
| EA-43, EA-44 (guides commit, hook requests) | Q-E4-1, Q-E4-3, Q-E8-1 |
| EA-49 (the noise run as separate one-pass calls) | Q-E1-11, Q-E8-2 |
| EA-50 (`reserved_final_usd`; `raise-cap`) | Q-E1-12, Q-E1-14, Q-E8-3 |
| EA-51 (`state.fresh_pending`) | Q-E2-20 |
| EA-52 (`eval.concurrency_total`) | Q-E2-9, Q-E9-1 |
| `02` section 5 schemas | Q-E1-1, Q-E3-2, Q-E3-4; 5.11 and 5.12: Q-E4-3, Q-E4-5; 5.13: Q-E5-4; 5.14 and 5.15: Q-E9-1; 5.16 (`host/fingerprints.jsonl`): Q-E1-13. Fields added by the review fixes: `state.hold` Q-E1-13; `state.fresh_pending` Q-E2-20; `meta.confirm` Q-E2-21; `isolation_level` Q-E4-9; the S-snapshot in `meta.json`, `preservation_fallback`, the `attempt.source` key and the statistics of `task_classes.json`: Q-E1-1, Q-E2-3, Q-E3-2, Q-E3-4 |
| `02` section 12 boundaries | Q-E2-6, Q-E3-2, Q-E3-5, Q-E4-2, Q-E9-1 |
| CLS-1 to CLS-6, SC-1 to SC-3 (CLS-6: the pooled-ancestor never rule; the fresh-only score) | Q-E2-1, Q-E2-15, Q-E2-18, Q-E2-20 |
| SEL-1 to SEL-6 | Q-E2-2, Q-E2-12 |
| G0.1 to G0.9 | Q-E2-4 to Q-E2-7, Q-E7-1 |
| CP-1 to CP-7 (two forms; `allow` not permitted; CP-7 on the parent's own traced attempts, detail code `expected_vs_parent`) | Q-E2-7, Q-E2-17 |
| PRES-1, SENT-1 to SENT-3 (order fixed over all 20 tasks; 3 always-task sentinels, SENT-2; 2 treatment sentinels, SENT-3) | Q-E2-3, Q-E2-9, Q-E2-19 |
| G1.1 to G1.5 | Q-E2-8 |
| G2.1 to G2.8 (drift trigger: per round and cumulative; hold) | Q-E2-9, Q-E2-10, Q-E2-11, Q-E2-19 |
| ACC-1 to ACC-4, G3.1 to G3.5 (confirm signature, retry of an unscored confirm trial, `state.fresh_pending`) | Q-E2-11, Q-E2-15, Q-E2-20, Q-E2-21 |
| `03` sections 7 and 9 (outcomes) | Q-E2-12 |
| SIM-1 to SIM-6 (three scenarios; `reference_model.yaml`; SIM-5: the 15% finding; SIM-6: same seed, same figures, no tolerance against the design-review figures); the MDE | Q-E2-13, Q-E2-22, Q-E8-1 |
| E-12, AC-10 (agent's half) | Q-E7-3 |
| E-15, E-15a, E-16, AC-12 | Q-E0-3, Q-E5-1, Q-E5-2, Q-E5-6; hand-over for AC-12: Q-E8-6 |
| E-15b | Q-E5-4, Q-E8-1 |
| Setup check (a), (b1) and (b2) (`05` section 5), its $60 hard cap and the order gate with the two signatures | Q-E7-2, Q-E7-3, Q-E7-6, Q-E7-8, with the audit Q-E7-4; part (c), the comparison canaries, entered in its ledger beside the cap: Q-E8-5 |
| Known bugs of the reference code (`06` section 14) | Q-E1-2, Q-E1-6, Q-E1-7, Q-E3-2, Q-E4-2, Q-E4-4, Q-E4-5 |

Product requirements of `01-prd.md`:

| Requirements | Tests |
|---|---|
| EV-1 to EV-5 (loop) | Q-E1-3, Q-E1-9, Q-E1-10, Q-E1-12, Q-E1-13, Q-E2-14 |
| EV-6 to EV-9 (archive) | Q-E1-1, Q-E1-2, Q-E2-16 |
| EV-10 to EV-13 (selection) | Q-E2-1 to Q-E2-3, Q-E2-18, Q-E2-20 |
| EV-14 to EV-18 (proposer) | Q-E2-4, Q-E2-5, Q-E4-1, Q-E4-4, Q-E4-6, Q-E4-7 |
| EV-19 to EV-24 (gates) | Q-E2-4 to Q-E2-13, Q-E2-15, Q-E2-17, Q-E2-19 to Q-E2-21 |
| EV-25 to EV-28 (evidence) | Q-E3-1 to Q-E3-7, Q-E4-1, Q-E4-3 |
| EV-29 to EV-32 (backend) | Q-E1-7, Q-E1-9, Q-E5-1 to Q-E5-3, Q-E5-6, Q-E6-6 |
| EV-33 to EV-35 (cost) | Q-E1-5, Q-E1-6, Q-E1-8, Q-E1-14, Q-E4-5, Q-E8-4 |
| EV-36 to EV-38 (resumability) | Q-E1-4, Q-E1-7, Q-E1-9, Q-E1-11, Q-E4-4, Q-E7-5 |
| EV-39 to EV-43 (isolation and leaks) | Q-E2-6, Q-E3-5, Q-E4-1 to Q-E4-3, Q-E4-8 to Q-E4-10, Q-E7-4, Q-E9-1 |
| EV-44 to EV-51 (evaluation protocol) | Q-E5-4, Q-E7-2, Q-E7-3, Q-E7-6, Q-E8-1, Q-E8-2, Q-E1-11, Q-E9-1 to Q-E9-4, Q-E9-6 |
| EV-52 to EV-57 (reporting) | Q-E1-10, Q-E9-1, Q-E9-5, Q-E9-6 |
| EV-58 to EV-60 (unlocked results, guides commit, finalists and test definitions) | Q-E5-1, Q-E6-3, Q-E7-5, Q-E8-1, Q-E9-1 |
| EV-61 (container, exported copy, `isolation_level`) | Q-E4-1, Q-E4-8 to Q-E4-10, Q-E7-6 |
| EV-62 (hard cap, per-arm cap, `raise-cap`) | Q-E1-12, Q-E1-14, Q-E8-3 |
| EV-63 (fingerprints, holds, `release-hold`) | Q-E1-13, Q-E2-19, Q-E8-4 |
| EV-64 (check-plan forms, CP-7) | Q-E2-7, Q-E2-8, Q-E2-17, Q-E2-21 |
| EV-65 (comparison rulebooks) | Q-E4-1, Q-E8-5, Q-E9-2 |
| EV-66 (MDE from E2) | Q-E2-22, Q-E8-1 |
| EV-67 (primary analysis, extra contrasts, per repository) | Q-E9-6 |
| EV-68 (hand-over to phase 1) | Q-E3-7, Q-E8-6 |
| EV-69 (Prime launch) | Q-E5-7 |
| EV-70 (pilot as a signed deviation, minimal validation) | Q-E8-1, Q-E9-1, Q-E9-3 |
| EV-71 (fallback order; no `c-hand` in the fallback) | Q-E7-8, Q-E8-5 |
| EV-72 (rare-token leak check, P2) | No test until it is scheduled; when built, a positive and a negative case join section 6.2 under Q-E2-6 |
| AC-E1 to AC-E15 | AC-E1: Q-E2-14, Q-E7-2. AC-E2: Q-E2-11, Q-E2-15. AC-E3: Q-E1-4, Q-E1-11. AC-E4: Q-E2-13, Q-E2-22. AC-E5: Q-E5-1, Q-E6-3. AC-E6: Q-E4-8, Q-E7-6. AC-E7: Q-E6-3, Q-E7-6. AC-E8: Q-E7-2, Q-E7-3, Q-E7-6. AC-E9: Q-E5-4, Q-E8-1. AC-E10: Q-E8-2, Q-E8-6. AC-E11: Q-E8-3. AC-E12: Q-E9-4, Q-E9-5, Q-E9-6. AC-E13: Q-E8-4. AC-E14: Q-E8-5, Q-E9-2. AC-E15: Q-E1-12 to Q-E1-14 |

Proposer and evidence requirements of `04-proposer-and-evidence.md`:

| Requirements | Tests |
|---|---|
| EP-1 to EP-6 (proposer contract) | Q-E2-4, Q-E4-4, Q-E4-8 |
| EP-7 to EP-9 (workspace) | Q-E4-1, Q-E4-3, Q-E4-9 |
| EP-10 to EP-18 (evidence layout, attempt folders; EP-13 task text from the dataset as `layouts.md` defines) | Q-E3-1, Q-E3-2, Q-E3-5, Q-E3-7, Q-E0-4 |
| EP-19 to EP-21 (rule-decision counts) | Q-E0-2, Q-E2-8 |
| EP-22 to EP-25 (`trial.md` clipping and budget; the middle-drop never drops refusals or rule errors) | Q-E3-3 |
| EP-26, EP-27 (index, history) | Q-E3-4 |
| EP-28 to EP-34 (failure digest, session render, evidence budget) | Q-E3-6, Q-E4-7 |
| EP-35 (repair turn) | Q-E2-4, Q-E4-6 |
| EP-36, EP-37 (fake patches) | Q-E2-4, Q-E7-1 |
| EP-38 (guide 04) | Q-M6-8 (phase 1) |
| EP-39 to EP-42 (session logging, cost, hook requests) | Q-E4-3, Q-E4-5, Q-E4-6, Q-E1-10 |
| EP-43 (path scrub) | Q-E3-7, Q-E3-2, Q-E4-1 |

Protocol steps of `05-evaluation-protocol.md`:

| Steps | Tests |
|---|---|
| XP-1 to XP-7 (splits) | Q-E5-4, Q-E8-1 |
| XP-8 to XP-10 (lock and frozen content) | Q-E7-5, Q-E8-1, Q-E8-5, Q-E9-2 |
| XP-11 to XP-13 (noise run: five one-pass calls, hand-over, health checks and their remedy) | Q-E1-11, Q-E1-13, Q-E8-2, Q-E8-6 |
| Section 5 (setup check; part (c): Q-E8-5) | Q-E7-2, Q-E7-3, Q-E7-6, Q-E8-5 |
| XP-14, XP-15 (rounds) | Q-E8-3, Q-E8-4 |
| XP-16 to XP-20 (finalists; fresh-only score; XP-19: never an evolved version on TEST after a base win) | Q-E9-1, Q-E9-3, Q-E2-20 |
| XP-21 to XP-24, XP-36 (test, describe arm) | Q-E9-1, Q-E9-4 |
| XP-25 to XP-27 (scoring; XP-26 is the only rule for unscored trials) | Q-E5-2, Q-E9-1, Q-E9-6 |
| XP-28 to XP-35 (statistics, matched compute, the best-of-N bound and N*) | Q-E9-1, Q-E9-5, Q-E9-6 |
| XP-37 to XP-39 (primary analysis, extra contrasts, per repository) | Q-E9-6 |
| XP-40 (MDE from E2) | Q-E2-22, Q-E8-1 |
| XP-41 (fallback order) | Q-E7-8 |
| XP-42 (comparison rulebooks: freeze and canary) | Q-E8-5, Q-E9-2 |
| XP-43 (pilot as a signed deviation) | Q-E8-1, Q-E9-1, Q-E9-3 |
| XP-44 (holds) | Q-E1-13, Q-E2-19 |
| Section 18 (pre-registration: additions; signature 1 before the noise run, signature 2 before round 1) | Q-E8-1, Q-E7-8 |

## 5. Index of key tests

| Test | Id |
|---|---|
| Whole rounds on fake backend and fake proposer | Q-E1-3, Q-E2-14, Q-E5-3, Q-E7-2 |
| Kill at every stage and resume | Q-E1-4, Q-E5-6, Q-E6-4 |
| Noise run killed and resumed | Q-E1-11 |
| Cost cap stops spending | Q-E1-5, Q-E6-5 |
| `raise-cap`; reserves and the reserve for finalists and test | Q-E1-12, Q-E1-14 |
| Hold and `release-hold`; fingerprints | Q-E1-13 |
| Never record zero cost | Q-E1-6, Q-E4-5 |
| Void against rejected | Q-E2-12 |
| Candidate id never reused | Q-E1-2 |
| Parent selection, stall rule, ties | Q-E2-2 |
| Every stage 0 reason code | Q-E2-4 |
| Check plan validation; CP-7; the removal form | Q-E2-7, Q-E2-17 |
| Pooled-ancestor never rule | Q-E2-18 |
| Seeded preservation pick reproducible | Q-E2-3 |
| Activation gate from `summary.json` fixtures | Q-E2-8 |
| Sentinel split and drift trigger | Q-E2-9, Q-E2-19 |
| Fresh-only score; `state.fresh_pending` | Q-E2-20 |
| Confirm signature; `meta.confirm` | Q-E2-21 |
| Early abort | Q-E2-10 |
| Acceptance truth table (worked examples) | Q-E2-11 |
| Acceptance simulation, three scenarios | Q-E2-13 |
| Minimum detectable effect | Q-E2-22 |
| Leak scan positives and negatives | Q-E2-6 |
| Proposer isolation (Q-E4-8 extended); the `isolation_level` gate | Q-E4-1 to Q-E4-4, Q-E4-8 to Q-E4-10, Q-E7-4 |
| `check.sh --workspace` | Q-E7-7 |
| Setup check; order gate for the fallback | Q-E7-2, Q-E7-3, Q-E7-6, Q-E7-8 |
| Unlocked results refused | Q-E5-1, Q-E6-3, Q-E9-1 |
| Dry run launches nothing | Q-E5-1, Q-E5-5, Q-E5-7 |
| Comparison rulebooks frozen before round 1 | Q-E8-5 |
| Primary analysis; XP-19 never | Q-E9-6, Q-E9-1 |
| Describe arm on the evolved delta | Q-E9-1, Q-E9-4 |
| Digest and `trial.md` limits, pointers | Q-E3-3 |
| Evidence layout | Q-E3-1 |
| Manual promotion | Q-E2-16 |
| Paid tests with caps | Q-E4-8, Q-E6-3 to Q-E6-5, Q-E7-3, Q-E7-6, Q-E8-2, Q-E8-3, Q-E8-5, Q-E9-3, Q-E9-4 |

## 6. Negative cases

### 6.1 Stage 0 (Q-E2-4)

| Case | Step | Code |
|---|---|---|
| `out/proposal.md` missing; `check_plan.json` empty; plan is not JSON | G0.1 | `missing_output` |
| A tracked file outside the child changed; a new file beside the child | G0.2 | `outside_child` |
| Child identical to the parent | G0.3 | `no_change` (no repair turn) |
| A file under `playbook/` or `team/` changed; a new `notes.md` in the child | G0.4 | `forbidden_file` |
| Three rule files changed | G0.5 | `too_many_rule_files` |
| Four rulebook keys changed | G0.5 | `too_many_rulebook_keys` |
| 151 changed lines | G0.5 | `too_many_lines` |
| `check.sh` exits 1 | G0.6 | `gate_failed`, with the gate's steps |
| `check.sh` runs past `stage0.gate_timeout_sec` | G0.6 | `gate_timeout` |
| Section 6.2 positives | G0.7 | `leak_task_id`, `leak_repo_name`, `leak_task_text` |
| Section 6.3 cases | G0.8 | `check_plan_invalid` |
| A heading missing; a heading with no text; a seventh `## ` heading | G0.9 | `proposal_incomplete` |

### 6.2 Leak scan (Q-E2-6)

| Case | Expected |
|---|---|
| An EVOLVE task id in a rule's refusal text | `leak_task_id`, task named |
| A TEST task id in a rule test file | `leak_task_id`, "matches benchmark material" only |
| `owner/name` of a benchmark repository in `rulebook.yaml`; the bare name in a `describe` sentence | `leak_repo_name` |
| Eight consecutive tokens of a VALIDATION task's text in a comment, in other letter case | `leak_task_text`, no task named |
| Negative: seven consecutive tokens of task text | pass |
| Negative: a task id inside a longer token (`flipt-a10` when the id is `flipt-a1`) | pass |
| Negative: a repository name listed in `gates.leak_allow_tokens` | pass |
| Negative: the same leaking line already present in the parent | pass (only added lines are scanned) |
| Negative: a task id in `manifest.json` or `proposal.md` | pass (not scanned) |

### 6.3 Check plan (Q-E2-7)

| Case | Detail code |
|---|---|
| Extra key `preservation_task`; `expected` without `min_count` | `shape` |
| One task when the parent has four never tasks; the same task twice; an id that is not in EVOLVE | `treatment_tasks` |
| `qute-h8` (flaky, 3 of 4); an always task; an unknown task | `treatment_not_never`, message names the class |
| `expected.rule` has no file in the child; the rule exists and the candidate did not change it | `rule_not_changed` |
| Hook not among the 20; hook not quoted in the rule file; `route` on `task.close`; `min_count` 0 or 1.5; effect `allow` (not a permitted effect in either form); removal form with `notify` or `route`; `max_count` other than 0 | `expected` |
| Appearance form where the parent's count for the rule, hook and effect is already at `min_count` in a traced attempt on a treatment task (CP-7); removal form where the parent's count is 0 in a traced attempt (Q-E2-17) | The detail code `03` gives for CP-7 and for the removal condition |
| A treatment task that an ancestor of the parent passed once (Q-E2-18) | `treatment_not_never` |
| Empty `rationale`; `expected_effect` of 2,001 characters | `text` |

### 6.4 Backend, isolation and ledger

| Case | Test | Expected |
|---|---|---|
| `results.json` missing, invalid, or for another version hash | Q-E1-7 | Handled as exit 1; one `--resume`; then infra-broken |
| `evaluate.sh` hangs | Q-E1-7 | Process group killed; treated as a crash |
| A trial reports cost 0 or null on a paid backend | Q-E1-6 | Fallback charge, `estimate` |
| A charge of 0 | Q-E1-6 | Refused |
| Results of another dataset offered to the archive | Q-E3-5 | Refused |
| Proposer key equals a trial-model key | Q-E4-2 | Exit 2 before the session |
| Proposer edits evidence | Q-E4-3 | `void:evidence_modified`; run stops |
| Kernel relocked during a run | Q-E1-9, Q-E7-5 | Exit 2 |
| Second test invocation | Q-E9-4 | Refused |
| A `results.json` with `unlocked: true` offered to the archive or to `finalists.py` | Q-E6-3, Q-E9-1 | Refused |
| `evaluate.sh` on a non-faux backend with no `kernel.lock` and no `--allow-unlocked` | Q-E5-1, Q-E6-3 | Exit 2 |
| `finalists` or `test` in a setup run, or while the rounds are running | Q-E7-6, Q-E9-1 | Refused |
| `promote` during the rounds, in a setup run, or on a branch other than `evolver/main` | Q-E2-16, Q-E7-6 | Refused, exit 2 |
| A paid round at an `isolation_level` other than `container` without the owner's written acceptance | Q-E4-9 | Refused, exit 2, before the session |
| A round under `state.hold` (EA-46) | Q-E1-13, Q-E2-19 | Paused, exit 4 |
| `release-hold` or `raise-cap` without `--reason` | Q-E1-12, Q-E1-13 | Refused, exit 2 |
| A round when the money left, less the reserve for finalists and test, does not cover it | Q-E1-14 | `stop.reason: budget`, exit 3 |
| `evolve.py noise` without setup-check part (a), the tag `phase1-m6a` or signature 1 of the pre-registration; a round before (b1) and (b2) or without signature 2 | Q-E7-8 | Exit 2 |
| An evolved version in the test plan after the base won VALIDATION | Q-E9-1 | Never written |
| A comparison rulebook in a workspace, or run before the test beyond its canary | Q-E4-1, Q-E8-5 | Test fails |
| An absolute host path or a symbolic link in the evidence of a workspace | Q-E3-7, Q-E4-1 | Test fails |

## 7. Reporting

Each milestone's pull request states: the test ids run; the counts from `test_all.sh` (Evolver suite and
total, zero skips); which markers were deselected and why; for E2 the simulation table for the three
scenarios and the MDE, next to the design-review figures they replace.

Each paid test adds `report.json`: the test id, the command, the cap, the spend with its estimated share, the
kernel and version hashes, pass or fail per criterion, and the paths of the `results.json` files. E8 and E9
add the output of `evolve.py status` and of `readjudicate` for every candidate.

## 8. Decisions made here

1. Paid tests are not pytest tests; they run by `tests/paid/run.py` with a mandatory cap, so `test_all.sh`
   never skips and never spends.
2. Tests that need a phase 1 tag are deselected by marker until the tag is an ancestor of `HEAD`.
3. `jsonschema` is a test-only dependency. The loop itself checks `results.json` with a small required-field
   check; a contract test proves the two agree on the fixtures and on broken copies of them.
4. The simulation has a quick form (2,000 rounds, in `test_all.sh`) and a full form (20,000, marker
   `sim_full`); it runs the one fake backend in memory (a mode of it), not a second fake.
5. There is no tolerance against the design-review figures any more: E2's figures replace them. The one
   threshold is null false accept above 15% in any of the three scenarios, which the owner decides on in
   writing before E8. The gates are never tuned to a figure.
6. `trial.md` limits come from `04-proposer-and-evidence.md`, which has set them: clip limits of 600, 400 and
   300 characters (EP-22) and a 50,000-byte budget whose reduction is clip, then one middle-drop that never
   drops refusals or rule errors (EP-23, EP-24). Q-E3-3 uses exactly these.
7. Paid test caps as listed; the pilot caps are in brackets. The validation and test caps are the stage caps
   of `02` section 6.6 (1.3 times the planned cost, as `05` XP-22 requires), and each call is further limited
   to the money left divided by the arms remaining (`02` EA-41). The rounds cap is `budget.rounds_usd`: $530
   (pilot $270). All of them sit inside the run's hard cap of $1,400 (pilot
   $600); the plan is about $1,260 (about $525). The integration tests of E4, E6 and E7 stay within $75 in all
   and the setup check within $60; the comparison canaries (`setup-check --part c`) add about $15: up to about
   $150 outside the protocol.
8. Q-E4-1 and Q-E4-3 follow resolutions R3, R8 and R12 and phase 1 E-4a: `kernel.lock` is present and
   read-only; hook requests go to `out/hook-requests/` and are filed by the host.
9. Added in the consistency pass: Q-E3-6 (failure digest, candidates table, session render) and Q-E7-6 (setup
   check b2); Q-E7-4 became a free audit of the (b2) session; section 4 maps `EV-`, `EP-` and `XP-` ids.
10. Added by the review fixes of 30 November 2026, at the end of their series: Q-E0-4, Q-E1-11 to Q-E1-14,
    Q-E2-17 to Q-E2-22, Q-E3-7, Q-E4-9, Q-E4-10, Q-E5-7, Q-E6-6, Q-E7-7, Q-E7-8, Q-E8-5, Q-E8-6, Q-E9-6.
    Changed in place: Q-E0-2, Q-E0-3, Q-E1-4, Q-E1-5, Q-E1-10, Q-E2-1 to Q-E2-3, Q-E2-7 to Q-E2-9, Q-E2-11 to
    Q-E2-14, Q-E2-16, Q-E3-2, Q-E3-3, Q-E4-1, Q-E4-2, Q-E4-8 (extended), Q-E5-1, Q-E5-3 (reduced; the full
    parity test is Q-E6-6), Q-E5-4, Q-E5-5, Q-E7-1, Q-E7-3, Q-E7-4, Q-E7-6, Q-E8-1 to Q-E8-4, Q-E9-1 to Q-E9-5.
11. The live container tests need Docker, so they are not pytest tests: they run through `tests/paid/run.py`
    like the paid tests (Q-E4-10 with a cap of $0). The free suite still needs no Docker.
12. Where a test needs a detail code or a table row that only `03` or `02` can define (CP-7, the removal
    condition, the noise rows of the crash and exit-code tables), the test cites the document and takes the
    value from it.
