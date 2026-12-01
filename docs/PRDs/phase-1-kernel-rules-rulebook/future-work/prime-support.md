# Cut 4: Prime support (deferred, not cut)

Owner decision, 1 December 2026: test with local runs first; Prime support is needed once one evolution run
works properly end to end locally. So the Prime work is deferred, not dropped.

## Deferred
| Item | Part deferred |
|---|---|
| W3.4 | Prime runner: version snapshot layout, the two hashes, verification before each trial (B-4) |
| W3.9 | The `run_prime.py` parts: `TASK_IDS`, existing-job refusal, the `job:` line, `DRY_RUN=1` with its `plan:` line, `RULE_MODE` refusal, `agent/decorum/kernel_exit.json` and the job `config.json` `decorum` member for Prime jobs |
| W3.7 | `run_prime.py --resume` refusing pre-phase-1 jobs (B-7); `retry_failed.py`'s part is built |
| W4.24 | Rule-mode pass-through in the Prime runner |
| W7.2 | The Prime half of the real smoke |
| Evolver request R-E-2 | `run_prime.py` honours the launcher stop file (stop starting new trials), as `run_baseline.sh` does |
| Evolver request R-E-3 | `run_prime.py` cancels the cloud sandboxes it started on SIGTERM, so an abort leaves no paid trial running |

## Kept working
`run_prime.py` keeps its current behaviour and tests: M1 updates its path constants when the kernel moves
(W1.1), so the scripts suite stays green and the viewer's Prime backend status keeps working. It does not gain
version folders, so a Prime run before this work lands uses the legacy layout and must not be used for Evolver
runs.

## Contract note
`contracts/cli.md` section 7 (launcher table) lists `run_prime.py` behaviour "from `phase1-m3`", and
`evaluate.sh --backend prime` launches through it. The contract text is unchanged; only the date moves. Until
this work lands, the Evolver uses `--backend local` (and `faux`). The Evolver team is told in
`docs/PRDs/status/phase1.md`.

## Picking it up
Implement the rows above against `cli.md` section 7 and B-4, then run the Prime real smoke (paid; needs the
owner's go-ahead). Everything here touches `run_prime.py`, not the kernel, so it needs no relock.
