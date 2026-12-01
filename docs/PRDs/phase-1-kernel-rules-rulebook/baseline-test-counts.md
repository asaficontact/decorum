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
