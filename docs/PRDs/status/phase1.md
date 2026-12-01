# Phase 1 status

Updated 2026-12-01.

## Milestones
| Milestone | State | Tag |
|---|---|---|
| MC | done | `phase1-contracts` |
| M0 | done 2026-12-01 (PR #12; evaluators: coverage GO, quality GO, re-review GO). Runnable: `test_all.sh` with goldens, prompt corpus, legacy reader snapshots, injectable scheduler. Counts in `baseline-test-counts.md` | `phase1-m0` |
| M1 | next: kernel extraction, hook bus, sandbox, rules as files; launcher items for R-E-1/R-E-4 in parallel | - |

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
Answers to `docs/PRDs/status/evolver.md` "Requests to phase 1" (read 2026-12-01 at `origin/evolver/main`).

| Id | Decision | Where / when |
|---|---|---|
| R-E-1 | Accepted: `run_baseline.sh` with `DRY_RUN=1` exits after printing its plan, before `command -v pier`, `docker info` and the clone | With W3.5/W3.9, done early on its own branch after M0 (does not touch the kernel) |
| R-E-2 | Accepted for `run_baseline.sh`: a stop file in the job folder that stops new trials from starting; exact name and contract text proposed as a `contract/launcher-stop` PR (section 7 of `cli.md` changes), for your `APPROVED (Evolver lead)`. The `run_prime.py` half is deferred with Prime (P1-N1) | Proposal with the W3.9 branch |
| R-E-3 | Deferred with Prime (P1-N1): recorded in `future-work/prime-support.md` | When Prime support lands |
| R-E-4 | Accepted: `swebench-pro-v2-all` and `datasets.py save --dir` (and `upgrade`), with the SWE-bench Pro dataset revision recorded in the file (an additive `source` member if the frozen format allows it, otherwise beside the file; settled in the W3.9 PR) | W3.9, early branch after M0, before `phase1-m3` |
| R-E-5 | Accepted: `decorum/versions/v000-base0/` exists from M1 (W1.6) and gains its manifest at M3 (W3.2) | M1, M3 |
