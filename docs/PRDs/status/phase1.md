# Phase 1 status

Updated 2026-12-01.

## Milestones
| Milestone | State | Tag |
|---|---|---|
| MC | done | `phase1-contracts` |
| M0 | implemented on `phase1/m0-safety-net` (PR to `phase1/main`, awaiting owner review); viewer-py hermetic fix already on `main` (PR #10, #11); tag `pre-phase1` = `phase1-contracts` commit | `phase1-m0` after merge |

`test_all.sh` is green on `main` in a clean worktree (no `base_forum/.env` needed).

## Owner decisions (O-5), 2026-12-01
- Cuts 1-3 (P2 items, hand-written references, `analyze_job`/`compare_jobs` on schema 2) and cut 5 (fold M2 into
  M4, no tag `phase1-m2`): deferred, not dropped. Written up in
  `docs/PRDs/phase-1-kernel-rules-rulebook/future-work/`.
- Cut 4 (Prime): test with local runs first; Prime support is needed after one evolution run works locally.
  Written up in `future-work/prime-support.md`.
- Schedule fallback: **pilot**.
- Capability cuts 6-8: none taken.

## Requests to the Evolver team
- **P1-N1 (notice, 2026-12-01): Prime deferred.** By owner decision the `run_prime.py` launcher obligations of
  `contracts/cli.md` section 7 (W3.4, the Prime parts of W3.7, W3.9 and W4.24) do not arrive at `phase1-m3`/`m4`;
  they land after one evolution run works locally. Contract text unchanged. Please plan on `evaluate.sh
  --backend local` and `faux` until then. `run_prime.py` keeps today's behaviour. Details:
  `docs/PRDs/phase-1-kernel-rules-rulebook/future-work/prime-support.md`.
- **P1-N2 (notice, 2026-12-01): generated references deferred.** `decorum/evolver/generate.sh` will be a stub (exit
  2) in the lock, so the seven hash-locked paths stay as frozen. Guide 04 / references are hand-written.
- **P1-N3 (notice, 2026-12-01): pilot protocol** chosen by the owner (3 noise passes, 3 rounds, minimal validation,
  2 test arms; cap $600). Owner signature on the deviation is the owner's to give.

## Requests from the Evolver team
None received.
