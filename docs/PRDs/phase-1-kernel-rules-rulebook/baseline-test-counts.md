# Baseline test counts (W0.2, Q-M0-1)

`base_forum/scripts/test_all.sh` at tag `pre-phase1` (commit `1fa23a9`, the `phase1-contracts` merge), with the
hermetic viewer-py fix of M0 applied (`base_forum/viewer/tests/conftest.py`, PR #10; test-side only). Run on
2026-12-01 on macOS with Node 22.22.3 and `uv`, in a clean worktree with no `base_forum/.env`. Every suite
passes with zero skips.

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| runtime | 69 | 0 | 0 |
| typecheck | 1 | 0 | 0 |
| adapter | 22 | 0 | 0 |
| scripts | 76 | 0 | 0 |
| viewer-py | 72 | 0 | 0 |
| viewer-node | 6 | 0 | 0 |
| contracts | 26 | 0 | 0 |
| evolver | 14 | 0 | 0 |

Runtime matches the 69 tests Q-M0-1 expects. Without the hermetic fix, viewer-py had 26 failures in any checkout
lacking `base_forum/.env`.

## After M0 (tag `phase1-m0`)

M0 adds tests only, plus the scheduler of W0.3. No existing test body was edited; `test/helpers.ts` gained one
optional, additive `onRuntime` hook on `runTrial` (used by the invariant tests).

| Suite | Passed | Added by |
|---|---|---|
| runtime | 125 | +4 invariants (W0.4), +7 scheduler tests (W0.3: the manual scheduler, and the runtime's `wait` timeout and wall clock on it), +42 golden tests and subtests (W0.5, W0.6), +3 prompt corpus (W0.7) |
| scripts | 100 | +24 legacy script snapshots (W0.8) |
| viewer-py | 105 | +33 legacy viewer snapshots (W0.8) |

The other suites are unchanged. From M0 every suite runs with a private global git config (`test_all.sh` exports
`GIT_CONFIG_GLOBAL`; `npm test` and the new test files load `test/isolate-git.ts`), because the runtime adds
`safe.directory` to the global config on every trial and the developer's `~/.gitconfig` must not grow.

## After M1 (branch `phase1/m1-smoke`, from `phase1/main` `5471d71`)

One `bash base_forum/scripts/test_all.sh` run on 2026-12-01, macOS, Node 22.22.3, `uv`, `GOLDEN_PROCS=2`, no
`base_forum/.env`. Every suite passes with zero skips.

| Suite | Passed | Failed | Skipped | Change from M0 |
|---|---|---|---|---|
| runtime | 296 | 0 | 0 | +171 |
| typecheck | 1 | 0 | 0 | |
| adapter | 27 | 0 | 0 | +5 |
| scripts | 159 | 0 | 0 | +59 |
| viewer-py | 109 | 0 | 0 | +4 |
| viewer-node | 9 | 0 | 0 | +3 |
| contracts | 26 | 0 | 0 | |
| evolver | 14 | 0 | 0 | |

The kernel moved from `base_forum/runtime` to `decorum/kernel` (W1.1). The runtime suite now also runs the version
folder's rule tests (`decorum/versions/**/rules/*.test.ts`). Counts are tests plus subtests, as `node --test`
reports them. Per-file counts come from running each changed or new file alone. They add up to the suite total.

What M1 removed:

| File | M0 | M1 | What changed |
|---|---|---|---|
| `test/rules.test.ts` | 10 | 8 | The two enforce unit tests ("budget: live and total worker caps", "visibility, posting and closing follow their values") left with `enforce.ts` (W1.7). Their cases now live in the rule tests below. |

What M1 added (runtime suite):

| File | Tests | Work item |
|---|---|---|
| `versions/v000-base0/rules/*.test.ts` | 47 | W1.6: one test file per rule. `authority` 6, `budget.max_live_workers` 9, `budget.max_workers_total` 9, `budget.min_workers_total` 6, `closing` 7, `posting` 5, `visibility` 5. These replace the enforce unit tests. |
| `test/sandbox.test.ts` | 28 | W1.4: rule sandbox, hostile rule files, Q-M1-10 under load |
| `test/registry.test.ts` | 16 | W1.4: registry and rule-file discovery |
| `test/testing.test.ts` | 13 | W1.4: `testing.ts` at the handler level |
| `test/hooks.test.ts` | 16 | W1.3/W1.5: hook bus, Q-M1-3, Q-M1-4 |
| `test/state.test.ts` | 5 | W1.5: state-view builder |
| `test/lint.test.ts` | 10 | W1.9: kernel lints |
| `test/lint-end-state.test.ts` | 3 | W1.9: the end-state lint |
| `test/mutation.test.ts` | 9 | W1.9: the rule-file mutation test |
| `test/rules-behaviour.test.ts` | 2 | W1.9: rule behaviour through a trial |
| `test/cli.test.ts` | +3 (7 to 10) | `rulebook check --version-dir` (Q-M1-7, R-24), and a broken rule file stops a trial (R-16) |
| `test/hash.test.ts` | 14 | M3 started early (W3.1): `hash.ts` |
| `test/manifest.test.ts` | 7 | M3 started early (W3.1): `manifest.ts` |

Arithmetic: 125 at M0, minus 2, plus 3, plus 170 new, gives 296. Of the 170 new tests, 149 are M1 and 21 are M3
started early.

The other suites:

| Suite | File | Tests | Work item |
|---|---|---|---|
| adapter | `tests/test_adapter.py` | +5 (22 to 27) | M1 W1.1: the staged tree (Q-M1-9: recursive, version folder included), setup upload and link, `DECORUM_ROOT` |
| scripts | `tests/test_prime.py` | +2 (34 to 36) | M1 W1.1: the Prime snapshot and upload match the Pier stage (Q-M1-9) |
| scripts | `tests/test_launcher.py` | 40 (new) | M3 started early (W3.9): launcher dry run, `TASK_IDS`, job folder |
| scripts | `tests/test_dataset_files.py` | 11 (new) | M3 started early (W3.9, R-E-4): dataset files |
| scripts | `tests/test_retry_failed.py` | +5 (17 to 22) | M3 started early (W3.7): B-7 refusal of pre-phase-1 jobs |
| scripts | `tests/test_datasets.py` | +1 (6 to 7) | M3 started early (W3.6): a saved setup names a version |
| viewer-py | `tests/test_forum_view.py` | +4 (72 to 76) | M3 started early: W3.6, the viewer lists and launches versions (3); Save writes `task_meta` (1) |
| viewer-node | `tests/newrun.test.mjs` | +3 (6 to 9) | M3 started early (W3.6): the New-run sheet's version |

Q-M1-9 Docker smoke: `FAUX=smoke N_TASKS=1 run_baseline.sh` (DeepSWE `onedump-dump-encryption-pipeline`, forum,
base-0) passed on this branch with no change. It ended with `end_reason=authority_done`, the authority and 3
workers, 1 thread and 3 posts. The trace (`agent/decorum/{summary.json,forum.jsonl,runtime.log,sessions/}` and
`agent/trajectory.json`) is in the trial folder.
