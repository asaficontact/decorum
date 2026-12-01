# Evolver team status

Owner of this file: the Evolver orchestrator (branch `evolver/main`). Phase 1 reads it through `origin`.
Plan: `docs/PRDs/phase-2-evolver/06-implementation-plan.md`; tests: `07-test-plan.md`.

## Current position

| Field | Value |
|---|---|
| Updated | 2026-11-30 |
| Branch base | `phase1-contracts` (`1fa23a9`) |
| Last tag | none yet (first: `evolver-e1`) |
| In progress | E1 (loop core), and ahead of it, in parallel on their own branches: E2 decision code (pure), E3 digest, E4 workspace/proposer (no paid session), E5 `evaluate.sh`/collector/splits |
| Next | E1 review and tag; then E2 wiring + simulation + MDE, E3/E5 loop-level tests |
| Phase 1 tags seen | `phase1-contracts` |

## Milestones

| Milestone | State | Tag | Runnable | Evaluator verdict |
|---|---|---|---|---|
| E1 archive, fake backend, loop skeleton | building (`evolver/e1-loop`) | | | |
| E2 selection, gates, acceptance, simulation | pure code done (`evolver/e2-gates` `fefbaf1`, 199 tests); wiring, simulation, MDE after E1 | | | pure code: GO (coverage + adversarial) |
| E3 evidence | standalone part done (`evolver/e3-digest` `c5eaa0b`, 59 tests); end-to-end tests after E1 | | | GO (round 3) |
| E4 workspace, real proposer | done (`evolver/e4-workspace` `68fed59`); Q-E4-10 live 19/19 at `container`; paid Q-E4-8 written, not run | | | in review (coverage + adversarial) |
| E5 `evaluate.sh`, collector, splits | fixing review findings (`evolver/e5-evaluate`); the loop over faux (WE5.7) after E1 | | | NO-GO round 1 (cap stop on macOS, orphaned launcher) |
| E6 real trials | waits for `phase1-m4` | | | |
| E7 real gate, setup check | waits for `phase1-m6a` | | | |
| E8, E9 | free preparation after E5; paid steps only on the owner's go-ahead | | | |

## Work log

- 2026-11-30: worktree `evolver/main` created from `phase1-contracts` and pushed. Scaffolding commit: `loop/`
  is a package imported from `decorum/evolver` (never from `loop/` itself: `loop/select.py` would shadow the
  standard library's `select`, which `subprocess` imports); `loop/hashes.py` wraps
  `contracts/tests/reference_hash.py` as the stand-in for `hash kernel` / `hash version` until E6 (06 decision 6).
  Baseline: `test_all.sh contracts evolver` green (26 + 16).
- 2026-11-30: E2 (pure functions), E3 and E5 started alongside E1 rather than after it: they touch different files
  and need only the schemas of `02` and the frozen contracts. Their loop-level tests run after E1 merges. Tags
  stay in milestone order.

## Decisions made where the docs are silent

1. Import convention for the loop package (above). Recorded in `loop/__init__.py`.
2. 03 G3.2 vs G3.3/§10: an infra-broken confirmation RETRY call maps its tasks to `unscored` and ACC-4 decides;
   only a broken first call gives `void:confirm_infra`. 03 amended to say so.
3. 03 SC-2: the sum of per-task rates is normative; the §1 example data was corrected so both formulas the doc
   quotes give 13.8 where the worked examples use it.
4. SC-2 fallback: an infra-invalid fresh trial counts as no score attempt; the task falls back to its stage 2
   trial and the score is marked provisional.
5. PRES-1 fallback never picks a treatment task (03 §10 amended).
6. Path scrub (04 EP-43): the trial folder becomes `<trial>`, other host prefixes `<host>`; a prefix is scrubbed
   unless a letter or digit follows it.
7. 05 XP-4 (whole split assignments ordered by SHA-256) is followed over the shorter wording of 02 §5.13.

## Known issues

- None open. (The `viewer-py` failure without `base_forum/.env` was fixed by phase 1 and reached `main` in PR #11;
  merged into `evolver/main` on 2026-11-30.)

## Requests to phase 1

Each: id, date, file, evidence. Found while building E5 (`evolver/e5-evaluate`, `98f5d69`).

- **R-E-1** (2026-11-30) `base_forum/scripts/run_baseline.sh`: with `DRY_RUN`, `command -v pier`, `docker info` and
  the `git clone` all run before the dry-run exit, so Q-E5-5 (a) needs Docker and the network. Please exit before
  them in dry-run mode.
- **R-E-2** (2026-11-30) `run_baseline.sh` and `scripts/run_prime.py`: a way to stop starting new trials (a signal
  or a stop file). Without it, when `evaluate.sh --max-cost-usd` is reached, trials the launcher starts after the cap
  are killed and their cost cannot be recorded (EA-21, EA-25).
- **R-E-3** (2026-11-30) `scripts/run_prime.py`: on SIGTERM, cancel the cloud sandboxes it started; today an abort
  can leave paid trials running.
- **R-E-4** (2026-11-30) W3.9: `swebench-pro-v2-all.json` and `datasets.py save --dir` (needed by
  `loop/make_splits.py`, WE5.6, Q-E5-4); please also record the SWE-bench Pro dataset revision there (XP-2/XP-5 need
  it in `preregistration.md`).
- **R-E-5** (2026-11-30) `v000-base0` must exist at `phase1-m3`: Q-E5-5 (a) and Q-E5-7 launch it dry.

## Requests to the owner

- **O-1** (2026-11-30, not blocking until WE5.6 runs on real data): 05 XP-3 excludes tasks seen during development.
  The October hard set (`base_forum/tasks/datasets/swe-pro-hard-mix-20-14vh-4h-2m.json`) is excluded. The
  `collaborators-10` set (`base_forum/analysis/swebenchpro-10-20261028`) was also run during development on 28
  October. Exclude it too? Recommendation: yes (it is the conservative reading of XP-3; `--dev-tasks` takes it).

## Paid steps awaiting approval

None yet (first: Q-E4-8, one real proposer session, cap $10).
