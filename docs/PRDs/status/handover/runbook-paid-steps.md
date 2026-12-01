# Runbook: the paid steps of the Evolver (E4 to E9, pilot)

For the operator. Every step below spends money and is **awaiting owner approval**: none is started until the owner
says so for that step. Each step names its command, what must hold first, its hard cap, what it proves, and how to
resume after a kill. Figures are checked against `02-architecture.md` section 7 (EA-21, EA-22, EA-41, EA-50),
`05-evaluation-protocol.md` sections 4, 5 and 17, `06-implementation-plan.md` E4 to E9 and `07-test-plan.md`
Q-E4-8 to Q-E9-4, at the pilot values (phase 1 notice P1-N3).

Some commands do not exist yet: `tests/paid/run.py` knows Q-E4-8 and Q-E4-10 today (branch
`evolver/e4-workspace`) and gains Q-E6-3 to Q-E6-5 in E6; `evolve.py setup-check` arrives in E7 and
`evolve.py finalists`, `test` and `report` in E9 (branch `evolver/e9-finalists`). The spelling here follows EA-9 and
`07` section 2; check it against `--help` once the code is merged.

## Prime is deferred: everything runs with `--backend local`

Phase 1 notice P1-N1 (2026-12-01): `scripts/run_prime.py` does not gain the launcher obligations of `cli.md` section 7
until one evolution run works locally. So every paid call goes through `evaluate.sh --backend local`: the run
configurations `decorum/evolver/loop/configs/{setup,pilot,full}.yaml` set `backend: local` (switching back is that one
line, plus `eval.concurrency_total` of about 10). Wall clock on one local host (06 section 10, 05 section 4): about
**5 hours per 20-task pass** and 7.5 hours per 30-task pass, against about 83 minutes on Prime. For the pilot:

| Stage | Trials planned | On Prime | One local host |
|---|---|---|---|
| Noise run (3 passes of 20) | 60 | about 4 h | about 15 h |
| A round that reaches stage 2 (canary, full pass and sentinels, confirmation, fresh pass) | about 51 | 2 to 4 h | 8 to 13 h |
| Minimal validation (2 finalists x 1 pass of 20) | 40 | about 3 h | about 10 h |
| Test (2 arms x 2 attempts x 30, one window) | 120 | about 8 h | about 30 h |
| Whole pilot | | about 28 h | about 90 h |

Local runs keep the host busy for days: run one paid window at a time (EA-28) and nothing heavy beside it.

**Known gap while on `local` until `run_baseline.sh` honours the stop file (R-E-2, `cli.md` 7.5, phase 1 W3.9):**
on `--max-cost-usd`, `evaluate.sh` creates `<job>/STOP`. A launcher that honours it starts nothing more and every
running trial finishes with its cost recorded. Today's `run_baseline.sh` ignores it and fills each free slot at
once. `evaluate.sh` notices this and drains as before: every trial that was running at the cap runs to its end
and is collected with its cost. Then, only if some task of the job has not started yet, it ends the job. The
trials the launcher started after the cap are ended with it and their cost is not recorded; a `--resume` runs them
again. When every task has already started, nothing is ended. A cap can therefore be passed by up to about
`concurrency x` the cost of one trial (about $7.50 at concurrency 5), part of it unrecorded. Watch
`evolve.py status` and the spend line of each call.

## Order and caps

| # | Step | Command | Hard cap | Status |
|---|---|---|---|---|
| 1 | E4 Q-E4-8 proposer isolation, one real session | `DECORUM_PAID_TESTS=1 python3 decorum/evolver/loop/tests/paid/run.py Q-E4-8 --max-cost-usd 10 --config <config with proposer.*>` | $10 | awaiting owner approval |
| 2 | E6 Q-E6-3 one real trial, unlocked | `DECORUM_PAID_TESTS=1 python3 decorum/evolver/loop/tests/paid/run.py Q-E6-3 --max-cost-usd 5` | $5 | awaiting owner approval |
| 3 | E6 Q-E6-4 3-task run with a kill and resume | `... run.py Q-E6-4 --max-cost-usd 8` | $8 | awaiting owner approval |
| 4 | E6 Q-E6-5 a real cap stops spending | `... run.py Q-E6-5 --max-cost-usd 4` | $4 | awaiting owner approval |
| 5 | E7 setup check (b1) and (b2) | `python3 decorum/evolver/loop/evolve.py setup-check --run setup --part b1`, then `--part b2` | $60 together (`budget.run_usd` of the setup run) | awaiting owner approval |
| 6 | E8 pilot noise run | `python3 decorum/evolver/loop/evolve.py noise --run r1` | $115 (`stage_caps_usd.noise`) | awaiting owner approval |
| 7 | E8 comparison canaries (setup check part c) | `python3 decorum/evolver/loop/evolve.py setup-check --run setup --part c` | about $5 each, about $15 for three; each call $8 | awaiting owner approval |
| 8 | E8 pilot rounds | `python3 decorum/evolver/loop/evolve.py run --run r1` (first round: `--rounds 1`, watched) | $270 (`budget.rounds_usd`) | awaiting owner approval |
| 9 | E9 pilot minimal validation | `python3 decorum/evolver/loop/evolve.py finalists --run r1` | $39 per finalist, $78 in all | awaiting owner approval |
| 10 | E9 pilot test | `python3 decorum/evolver/loop/evolve.py test --run r1` | $117 per arm, $234 in all | awaiting owner approval |

Allowances beside these (06 decision 8; each started by its own command with its own cap, owner approval for each):
E6 at most $25 in all (steps 2 to 4 are $17 of it; the rest for the cap and resume drills of WE6.4); E7 integration
at most $40 (paid tries while wiring the real gate and workspace, re-runs after guide fixes, WE7.5).

How the caps add up. Steps 1 to 5 and 7 are outside the protocol total: integration at most $75 (E4 $10, E6 $25, E7
$40), setup check at most $60, canaries about $15, together up to about $150 (02 EA-21). Steps 6, 8, 9 and 10 are
inside the pilot run `r1`, whose hard cap `budget.run_usd` is **$600** over a plan of about $525 (noise about $90,
rounds about $165 and fresh passes about $30, validation about $60, test about $180). The stage caps above add up to
$697; they are ceilings per stage, and the $600 run cap binds first. At `init` the loop reserves
`reserved_final_usd` = $240 for validation and test (EA-50), so the noise run and the rounds together can use at
most $360 (the rounds at most $270 of it).

## Before the first paid step of the run (free)

1. Owner's choice of tier recorded (pilot, P1-N3) and the pilot deviation signed (05 XP-43).
2. Splits built: `loop/make_splits.py` writes `decorum/evolver/splits/{evolve-20,validation-20,test-30}.json` and
   `splits.lock.json` (WE5.6, Q-E5-4); the operator also writes `splits/setup-3.json` (3 EVOLVE tasks, 2 expected to
   fail, 1 to pass).
3. Copy `docs/PRDs/phase-2-evolver/preregistration-template.md` to `preregistration.md` and fill part A.
4. In `loop/configs/setup.yaml` and `pilot.yaml`, fill `proposer.model`, `proposer.prices`, `proposer.container_image`,
   `proposer.api_host` (the same values in both). After `init` the configuration is frozen.

## 1. E4: Q-E4-8, a real proposer session is isolated

- **Command:** `DECORUM_PAID_TESTS=1 python3 decorum/evolver/loop/tests/paid/run.py Q-E4-8 --max-cost-usd 10
  --config <a config.yaml with proposer.model, container_image, api_host filled>`; the proposer key in
  `DECORUM_PROPOSER_API_KEY` (`proposer.key_env`), no trial-model key in the environment.
- **Precondition:** E4 merged (tag `phase1-contracts` is enough; no kernel lock needed); Docker on the host; the
  proposer image built from `loop/container/`; Q-E4-10 passed first (free, `--max-cost-usd 0`, no model).
- **Hard cap:** one session, $10.
- **What it proves:** EA-32 and EA-47/48 in a real session: one-commit git history, no host path, synthetic `HOME`,
  allow-listed environment without a trial-model key, no sibling files, egress only to the model API, outside writes
  fail; `meta.json` records `isolation_level: container`; the recorded cost is above 0.
- **Resume after a kill:** a session cannot be resumed. The harness kills the container by name; check with
  `docker ps -a | grep decorum-proposer` and remove leftovers. A re-run is a new session and new spend: ask the owner
  first. If the egress allow-list cannot be built, the test records `container_open_net` or `host_user` and the gap
  goes to the owner (paid rounds then need the owner's written acceptance, which the configurations do not assume).

## 2 to 4. E6: first real trials (unlocked)

- **Commands:** `DECORUM_PAID_TESTS=1 python3 decorum/evolver/loop/tests/paid/run.py Q-E6-3 --max-cost-usd 5`;
  `... Q-E6-4 --max-cost-usd 8`; `... Q-E6-5 --max-cost-usd 4` (run.py gains them in E6). Underneath, each calls
  `evaluate.sh --backend local --allow-unlocked`.
- **Precondition:** tag `phase1-m4` merged into `evolver/main`; E3 and E5 merged; Docker and the local launcher
  (`run_baseline.sh`) working; trial-model keys in phase 1's environment file, never in the proposer's.
- **Hard caps:** $5, $8, $4 (07 Q-E6-3 to Q-E6-5); E6 in all at most $25.
- **What they prove:** Q-E6-3: without `--allow-unlocked` exit 2 and nothing launched; with it one `ansible-smoke`
  trial ends `complete: true`, `unlocked: true`, `valid`, cost from results, and `archive.add_attempts` refuses it.
  Q-E6-4: three EVOLVE tasks with a kill and `--resume`, each trial recorded once, ledger equals `results.json`.
  Q-E6-5: `--max-cost-usd 1` stops with exit 3 `max_cost` before the second trial. WE6.5 then calibrates
  `eval.fallback_trial_cost_usd` and the stage caps from these measurements (a change there changes
  `loop/config.yaml` and the three run configurations together; `test_e8_configs.py` checks they agree).
- **Resume after a kill:** re-run the same `evaluate.sh` call with `--resume` on the same `--out` (EA-17); finished
  trials are not repeated. Unlocked results never enter a run (EA-39).

## 5. E7: setup check, parts (b1) and (b2)

- **Commands (in order):**
  1. `python3 decorum/evolver/loop/evolve.py init --run setup --config decorum/evolver/loop/configs/setup.yaml`
     (free: freezes the configuration, records the kernel and guides commits, runs the `--dry-run` pre-flight).
  2. `python3 decorum/evolver/loop/evolve.py setup-check --run setup --part a` (free; fake backend and proposer in a
     temporary run folder).
  3. `python3 decorum/evolver/loop/evolve.py setup-check --run setup --part b1` (paid: the agent's dry run with the
     task of `docs/PRDs/status/handover/dry-run-task.md`, real `check.sh`, one real trial of `v001-example` on one
     task of `setup-3`; files under `runs/setup/host/dry-run/`).
  4. `python3 decorum/evolver/loop/evolve.py setup-check --run setup --part b2` (paid: a 2-pass noise run on
     `setup-3`, 6 trials, then one real round with the production prompt; the operator kills the host once during
     the canary and resumes).
- **Precondition:** tag `phase1-m6a` merged (kernel locked; `decorum/evolver/kernel.lock` present) and phase 1's
  tagged artefact "draft guides, Q-M6-8 green"; E4 and E6 done; `splits/setup-3.json`; step 1 passed with
  `isolation_level: container`. From WE7.1 every real backend (`local`, `faux`) runs phase 1's real `check.sh` and
  `new_version.sh` (`loop/backend.py` `ScriptCommands`; only `backend: fake` keeps the fakes), so the host needs
  Node 22 on `PATH` and the kernel's packages installed in the main checkout (`npm ci` in `decorum/kernel`; the
  host passes them to the workspace's gate as `DECORUM_NODE_MODULES`). The host's own gate logs to
  `host/<cNNN>/stage0/try-<n>/stdout.log` (b1: `host/dry-run/check-<n>/stdout.log`), `new_version.sh` to
  `host/new_version.log`. The free integration tests at the lock (Q-E7-1, Q-E7-5, Q-E7-7 and Q-E7-2/Q-E7-8 at the
  real tag: `loop/tests/test_e7_real_gate.py`, `test_e7_real_lock.py`, marked `needs_m6a`) pass before step 3.
- **Hard cap:** $60 for (b1) and (b2) together (`budget.run_usd: 60`); `raise-cap` is refused in a setup run. Planned:
  b1 about $11.50 at the fallback prices (one session, one trial), noise $9, one round's reserve $31 (3 tasks).
- **What it proves:** 05 section 5 and Q-E7-3, Q-E7-6: the gate passes on a real child, the trial is valid with zero
  rule errors, nothing changed outside the child and `out/`; a real round runs through every state the outcome
  allows with live isolation (`isolation_level: container`), the real gate, schema-valid `results.json`, resume
  after a kill without a lost or repeated trial, no fresh pass, and `spend.json` equal to the calls' costs. Q-E7-4
  (free) then audits the (b2) session log; WE7.5 files the agent's report on the guides with phase 1. Q-E7-8 (free)
  proves the order gates.
- **Resume after a kill:** `python3 decorum/evolver/loop/evolve.py status --run setup`, then the same `setup-check`
  command again: the loop resumes from its markers (EA-14), paid calls with `--resume`. A killed proposer session is
  `void:interrupted` (it cannot be resumed). If the 2-pass noise run leaves no never-passed task, the operator swaps
  one task of `setup-3` and repeats it, at most once, inside the cap. A failed setup check is fixed and run again
  (with the owner's approval, still inside the $60).

## 6. E8: the pilot noise run

- **Command:** `python3 decorum/evolver/loop/evolve.py init --run r1 --config decorum/evolver/loop/configs/pilot.yaml`
  (free; records `reserved_final_usd` = $240 and runs the dry-run pre-flight), a free rehearsal of the same
  configuration on `faux` at the locked kernel (WE8.1), then `python3 decorum/evolver/loop/evolve.py noise --run r1`.
- **Precondition (checked by the loop, exit 2 otherwise; 05 XP-41):** setup-check part (a) passed; tag `phase1-m6a`;
  `preregistration.md` carries signature 1 with `splits_sha256` and `kernel_sha256` matching the files. Normally
  (b1) and (b2) have passed too; XP-41 allows the noise run before them. Q-E8-1 green (no "<MDE from E2>" left).
- **Hard cap:** $115 for the stage (`stage_caps_usd.noise`); each of the 3 one-pass calls gets the smallest of $45,
  the rest of the $115 and the money left; the plan is about $90.
- **What it proves:** the base's score and task classes (`task_classes.json`, `always` 3/3, `never` 0/3) and the
  health checks of 05 XP-13; it is also phase 1's baseline (hand-over WE8.2, Q-E8-6). A failed check sets the hold
  `noise_health` and the rounds do not start; with fewer than 2 never-passed or fewer than 5 always-passed tasks
  there are no rounds at all.
- **Resume after a kill:** the same `evolve.py noise --run r1`: it continues the unfinished call with `--resume` and
  does not repeat a finished pass (XP-11, EA-49). Exit 3 (`max_cost`): the run stops with `stop.reason: budget`;
  only the owner decides on `evolve.py raise-cap --run r1 --usd X --reason "..."` (a deviation). Exit 4: a hold;
  report to the owner, then `evolve.py release-hold --run r1 --reason "..."`.

## 7. E8: comparison canaries (setup check part c)

- **Command:** after `check.sh` passes on each comparison rulebook:
  `python3 decorum/evolver/loop/evolve.py setup-check --run setup --part c`.
- **Precondition:** the noise run of `r1` complete; `c-hand` (and `c-star`, `c-open` if used) received from phase 1
  (W6.7) as `decorum/versions/c-hand` etc.; before round 1.
- **Hard cap:** each call `--max-cost-usd 8` (the canary stage cap); about $5 each, about $15 for three; entered in
  the setup run's ledger beside its $60 cap and outside the protocol total.
- **What it proves:** each comparison rulebook runs 3 EVOLVE tasks with zero rule errors (XP-42). Then their
  `hash version` lines, dated, go into `preregistration.md` (format in the template's B7) and phase 1's
  `baseline-results.md`.
- **Resume after a kill:** the same command; an unfinished canary call continues with `--resume` (EA-17).

## 8. E8: the pilot rounds

- **Command:** `python3 decorum/evolver/loop/evolve.py run --run r1 --rounds 1` for round 1, watched by the operator;
  then `python3 decorum/evolver/loop/evolve.py run --run r1`.
- **Precondition (checked by the loop, exit 2 otherwise):** complete noise run; no hold; setup check (b1) and (b2)
  passed; the comparison-rulebook hashes in `preregistration.md`; signature 2 (the full checklist, signed after the
  whole setup check passed).
- **Hard cap:** $270 (`budget.rounds_usd`, buckets proposer to fresh) inside the run's $600; each round is admitted
  only if the money left after the $240 reserve covers its reserve of $56.50 (EA-22, EA-50). The plan is 3 rounds
  that reach stage 2 at $86.50 each (with the fresh pass), $259.50.
- **What it proves:** the search itself: up to 3 full passes and at most 3 rounds, each candidate with one
  `decision.json`, holds and raised caps logged, every session at `isolation_level: container` (Q-E8-3); then the
  free audit Q-E8-4 and manual promotion (`evolve.py promote <cNNN>`, WE8.6) after the stop.
- **Resume after a kill:** the same `evolve.py run --run r1`; it resumes the candidate in progress from its markers,
  paid calls with `--resume` (EA-14). Exit 4: a hold (`model_changed`, `sentinel_drift`), report to the owner, then
  `release-hold` with the reason. Exit 3: a cap; only the owner may `raise-cap` (a deviation). Exit 2: environment
  (kernel relocked, key missing, isolation level not met); the candidate stays in progress. To stop on purpose, write
  a `STOP` file in `runs/r1/` with an allowed reason (schedule date, infrastructure outage, protocol fault).

## 9. E9: the pilot minimal validation

- **Command:** `python3 decorum/evolver/loop/evolve.py finalists --run r1`.
- **Precondition:** `state.stop` set and no hold; tag `phase1-m6` merged (base content frozen, Q-M6-9); the freeze
  check Q-E9-2 passes (`v000-base` and `c-hand` hashes as recorded in `preregistration.md` and
  `baseline-results.md`, `c-hand` dated before round 1). Skipped when nothing was flagged.
- **Hard cap:** $39 per finalist (`stage_caps_usd.validation_arm`), 2 finalists (the best flagged version and the
  base, 1 pass of 20 each), $78 in all; the plan is $60; each call gets the smaller of $39 and the money left
  divided by the finalists still to run (EA-41).
- **What it proves:** the winner (XP-18): the evolved version wins only if strictly above the base. If the base
  wins, no test is run in the pilot (XP-19).
- **Resume after a kill:** the same `evolve.py finalists --run r1`; calls continue with `--resume` (EA-42). Exit 3:
  the owner decides (XP-23), `raise-cap` is a deviation.

## 10. E9: the pilot test

- **Command:** `python3 decorum/evolver/loop/evolve.py test --run r1`, then `evolve.py report --run r1` (free).
- **Precondition:** `finalists/plan.json` written with an evolved winner; the owner's decision whether to add
  `winner-describe` if money remains (R11), written into the plan before the test starts.
- **Hard cap:** $117 per arm (`stage_caps_usd.test_arm`), 2 arms (`winner`, `base`) x 2 attempts x 30 tasks,
  $234 in all, never more than the money left under the $600; the plan is $180.
- **What it proves:** comparison C1 on held-out tasks with its paired bootstrap interval (the pilot makes no other
  planned comparison), the best-of-N bound for N = 1 to 2.
- **Resume after a kill:** the same `evolve.py test --run r1` resumes an incomplete test with `--resume`; once
  `plan.test.completed_at` is set a further invocation is refused (exit 2). The test is run once: no arm is added,
  dropped or re-run afterwards.

## Cleaning up an abandoned run's workspaces

A workspace (`<workspace.root>/<run-id>/<cNNN>/`, and its host copy `<cNNN>.baseline/` beside it) is read-only
outside the child folder, `out/`, `tmp/` and `home/` (02 EA-47 step 7), so `rm -rf` fails on it. The loop removes
it at RECORD. For a run you abandon (or a crash you will not resume), remove it with the loop's own remover, which
restores the write bits as it goes and never follows a link:

```
cd decorum/evolver && python3 -c "import sys; from pathlib import Path; from loop import workspace; \
workspace.remove_path(Path(sys.argv[1]).expanduser())" ~/decorum-evolver-work/<run-id>
```

or `chmod -R u+w ~/decorum-evolver-work/<run-id> && rm -rf ~/decorum-evolver-work/<run-id>`. Remove the whole
`<run-id>/` folder only when the run folder is gone too: it holds the owner marker `.owner` that keeps another
checkout's run of the same name out of it (02 section 9.2). If a session's container may still exist, remove it
first: `docker rm -f decorum-proposer-<run-id>-<owner key>-<cNNN>` (the names are in `evolve.log`).
