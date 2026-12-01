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
| E2 selection, gates, acceptance, simulation | pure code building (`evolver/e2-gates`); wiring, simulation, MDE after E1 | | | |
| E3 evidence | building (`evolver/e3-digest`); end-to-end tests after E1 | | | |
| E4 workspace, real proposer | building (`evolver/e4-workspace`); paid Q-E4-8 written, not run | | | |
| E5 `evaluate.sh`, collector, splits | building (`evolver/e5-evaluate`); the loop over faux (WE5.7) after E1 | | | |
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

## Known issues

- `base_forum/scripts/test_all.sh` fails `viewer-py` without `base_forum/.env` on `main`; phase 1 fixed it on
  `phase1/main` (PR #10). No Evolver PR to `main` until it is on `main`.

## Requests to phase 1

None yet.

## Requests to the owner

None yet.

## Paid steps awaiting approval

None yet (first: Q-E4-8, one real proposer session, cap $10).
