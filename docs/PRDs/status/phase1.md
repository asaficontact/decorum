# Phase 1 status

Updated 2026-12-01.

## Milestones
| Milestone | State | Tag |
|---|---|---|
| MC | done | `phase1-contracts` |
| M0 | in progress: viewer-py hermetic fix merged to `main` (PR #10, #11); W0.1 tag `pre-phase1` = `phase1-contracts` commit, pushed. W0.3+W0.4 (`phase1/m0-scheduler`), W0.5+W0.6 (`phase1/m0-golden`), W0.7 (`phase1/m0-corpus`), W0.8 (`phase1/m0-readers`) implemented and pushed, each green on `test_all.sh`; not yet merged or evaluated | - |

`test_all.sh` is green on `main` in a clean worktree (no `base_forum/.env` needed).

## Owner decisions (O-5), 2026-12-01
- Cuts 1-3 (P2 items, hand-written references, `analyze_job`/`compare_jobs` on schema 2) and cut 5 (fold M2 into
  M4): deferred, not dropped. Each is to be written up as a future-work document in the planning docs folder.
- Cut 4 (Prime): test with local runs first; Prime support is needed after one evolution run works locally.
  Record as future work.
- Schedule fallback: **pilot**.
- Capability cuts 6-8: none taken.

## Requests to the Evolver team
None yet.

## Requests from the Evolver team
None received.
