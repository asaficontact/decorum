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

## After M3 (branch `phase1/m3-complete`, from `phase1/main` `3d7eb11`)

`phase1/main` at `3d7eb11` already held M1 with its fixes, the early M3 pieces (`hash.ts`, `manifest.ts`, the
`v000-base0` manifest, W3.6 viewer, W3.7 retry), M5's readers and M6a's version scripts and gate. This branch merges
`phase1/m3-launch` (W3.3, W3.5, W3.8, W3.9: adapter `version`, B-2 layout, launcher `VERSION`, job record) and adds
the kernel half of W3.1 (`--version-dir`, `main.ts hash`, the version check at trial start) and the adapter flip.
W3.4 and the Prime parts of W3.7 and W3.9 are deferred (`future-work/prime-support.md`). Run on 2026-12-01 on
macOS with Node 22.22.3, `GOLDEN_PROCS=2`. Every suite passes with zero skips; the M0 goldens are unchanged (pinned).

| Suite | Passed | Failed | Skipped | Change on this branch |
|---|---|---|---|---|
| runtime | 313 | 0 | 0 | +8 |
| typecheck | 1 | 0 | 0 | |
| adapter | 37 | 0 | 0 | +10 |
| scripts | 187 | 0 | 0 | +14 |
| viewer-py | 127 | 0 | 0 | |
| viewer-node | 19 | 0 | 0 | |
| contracts | 26 | 0 | 0 | |
| evolver | 14 | 0 | 0 | (no `needs_m3` test exists yet) |
| gate | 59 | 0 | 0 | |

What this branch added (per file; pytest counts from `--collect-only` at `3d7eb11` and here):

| Suite | File | Tests | Work item |
|---|---|---|---|
| runtime | `test/cli.test.ts` | +6 (10 to 16) | W3.1: `--rulebook` refused; Q-M3-1 through the CLI (each broken folder exits 2 before the trial; a kernel-hash mismatch warns and runs); the version's `rulebook.yaml` is what runs and v000-base0's equals base-0; `main.ts hash` parity and exit codes; `main.ts hash` without `node_modules` |
| runtime | `test/hash.test.ts` | +1 (14 to 15) | Q-M3-2: the committed vectors and fixture folders through `main.ts hash` (the test `test/hash-docker-check.sh` runs on Linux) |
| runtime | `test/hooks.test.ts` | +1 | Q-M3-7: `api.ts` pinned to the file tagged `phase1-contracts` |
| adapter | `tests/test_adapter.py` | +10 (27 to 37) | W3.3, W3.9 (from `phase1/m3-launch`, then flipped): `version` kwarg, B-2 layout, setup `rulebook check`, host hashes, trial metadata, `kernel_exit.json` 0 and 2 |
| scripts | `tests/test_launcher.py` | +13 (40 to 53) | W3.5, W3.8 (from `phase1/m3-launch`): `VERSION`, `RULEBOOK` refusal, the job record |
| scripts | `tests/test_retry_failed.py` | +1 (22 to 23) | the `decorum` record survives a retry |

Changed without a count change: `test/golden.test.ts` and `test/golden/harness.ts` (the CLI smoke passes
`--version-dir`; the harness builds the smoke rulebook from v000-base0's `rulebook.yaml`), `test/mutation.test.ts`,
`test/sandbox.test.ts` and `test/helpers.ts` (the test-only `DECORUM_TEST_VERSION_DIR` replaces the kernel's
`DECORUM_VERSION_DIR`), `tests/test_prime.py` (the snapshot carries the lockfile; the Prime command runs
`--version-dir`), `tests/test_gate_scripts.py` (`main.ts hash`).

By hand: `bash decorum/kernel/test/hash-docker-check.sh` passed (Node 24.21.0, Debian). Q-M3-8 Docker smoke:
`FAUX=smoke N_TASKS=1 CONCURRENCY=1 VERSION=v000-base0 run_baseline.sh` (DeepSWE
`onedump-dump-encryption-pipeline`, forum) passed: `end_reason=authority_done`, `agent/decorum/kernel_exit.json`
`{"exit_code": 0}`, the job `config.json` `decorum` member valid against `job-config-schema`, and the trial metadata
hashes equal to `main.ts hash kernel` and `hash version` on the host. The kernel inside the Linux sandbox printed the
V-4 warning (v000-base0's manifest records kernel `75ee3d615d57`) naming its own kernel hash `ee7958db2640`, the
host's value: the kernel hash agrees across macOS and Linux.

## After M4 (branch `phase1/m4-int`, from `phase1/m4` `c79a522`, with `phase1/m4` `2846f94` merged)

The M4 integration (W4.22 successors, the forum golden re-record, W4.14 deletion of `v000-base0`, the lint update).
Run on 2026-12-01 on macOS with Node 22.22.3, `GOLDEN_PROCS=2`. Every suite passes with zero skips; the three pinned
comparison-mode goldens are byte-identical (PINNED hashes unchanged); `forum.golden.json` was re-recorded once on
base-1.

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| runtime | 561 | 0 | 0 |
| typecheck | 1 | 0 | 0 |
| adapter | 41 | 0 | 0 |
| scripts | 209 | 0 | 0 |
| viewer-py | 127 | 0 | 0 |
| viewer-node | 19 | 0 | 0 |
| contracts | 26 | 0 | 0 |
| evolver | 14 | 0 | 0 |
| gate | 154 | 0 | 0 |

What the integration changed in the kernel tests (top-level tests per file, at `c79a522` and here):

| File | Tests | Change |
|---|---|---|
| `test/runtime.test.ts` | parked -> 16 | base-1 successors (06 W4.22 table); the rows tested elsewhere are listed in its header |
| `test/invariants.test.ts` | 1 -> 5 | steer reclaim, no lost wake (two), price-table fallback on forum v2 |
| `test/state.test.ts` | 3 -> 4 | the state view equals the kernel's members, live members and tasks during a base-1 trial |
| `test/golden.test.ts` | 6 -> 7 | the forum goldens and the sensitivity test (c) back, on base-1 |
| `test/rules.test.ts` | 8 -> 2 | the base-0 parser tests deleted with the parser; limits kept; a Forum v2 thread test |
| `test/cli.test.ts` | 21 -> 20 | base-1 smoke, budget flags as `--set` aliases, W3.1 on base-1; the transitional base-0 test deleted |
| `test/prompts.test.ts`, `test/prompt-corpus.test.ts` | 3, 1 -> deleted | base-0 forum prompts (successors: `templates.test.ts`); Q-M2-1 dropped (cut 5) |
| `.pending` files | 6 -> 1 | `runtime`, `invariants-forum`, `state-forum`, `golden-forum` replaced; `rules-behaviour-base0` deleted (covered by `rules-behaviour.test.ts`); `coverage.test.ts.pending` stays parked (06 M4 deviations) |

Changed without a count change: `trace.test.ts` (K-7 and tool.result trials on v000-base), `scheduler.test.ts`,
`sandbox.test.ts` (Q-M1-10 on base-1), `manifest.test.ts`, `registry.test.ts`, `testing.test.ts` (no base-0 format),
`lint.test.ts` (the base-1 rule-key detector). Adapter: the real smoke trajectory runs base-1 and reads schema 2;
scripts and viewer: the schema 2 readers' tests follow the contract fixtures regenerated at M4, and the version and
Prime tests no longer name `v000-base0`.

## After the M4 coverage gap (branch `phase1/m4-coverage`, from `phase1/m4` `8f889f0`)

`test_all.sh` has a new suite, `coverage`: Q-M4-13 (`test/coverage.test.ts`, no longer `.pending`) on the
collection the runtime suite now makes (`--import ./test/coverage-preload.ts`; the runtime glob leaves out
`coverage.test.ts`), so the kernel tests run once. Every other suite is unchanged.

| Suite | Passed | Failed | Skipped | Change |
|---|---|---|---|---|
| runtime | 563 | 0 | 0 | +2: `test/coverage-trials.test.ts` (a member's claim deferred by `fx.task_assign` under `request.timeout_sec 30`; the manager's tool errors under `team.max 0` and `workspace: isolated`) |
| coverage | 1 | 0 | 0 | new suite |

## After M6a (branch `phase1/m6a-final`, from `phase1/m4` `dcaffe2`; kernel lock at `d575ac0`)

| Suite | Passed | Failed | Skipped | Change |
|---|---|---|---|---|
| runtime | 571 | 0 | 0 | +8 since the coverage gap (M4 review fixes and the gate's kernel tests); +1 here: `corpus.test.ts` (`record --keep-valid` keeps a current corpus, rejects a stale one) |
| coverage | 1 | 0 | 0 | |
| typecheck | 1 | 0 | 0 | `tsconfig.json` excludes `test/golden/v000-base-frozen` (its rule files' relative imports resolve only from `decorum/versions/`) |
| adapter | 41 | 0 | 0 | |
| scripts | 209 | 0 | 0 | |
| viewer-py | 127 | 0 | 0 | |
| viewer-node | 19 | 0 | 0 | |
| contracts | 26 | 0 | 0 | |
| evolver | 14 | 0 | 0 | |
| gate | 163 | 0 | 0 | +9: `test_gate_real_root.py` (Q-M6-1, Q-M6-4, Q-M6-6 on the real `v000-base`; the lock's regeneration and `--relock-versions`) |

## After the M6b comparison rulebooks (branch `phase1/m6b-comparison`, from `phase1-m6a`)

W6.7's `c-star` and `c-open` (`comparison-rulebooks.md`). Run on 2026-12-01, Node 22.22.3, `GOLDEN_PROCS=2`.
Suites not listed are unchanged.

| Suite | Passed | Failed | Skipped | Change |
|---|---|---|---|---|
| runtime | 805 | 0 | 0 | +234: the runtime glob `../versions/**/rules/*.test.ts` now also runs the 19 built-in rule test files copied unchanged into `c-star/` and `c-open/` (117 tests each) |
| gate | 170 | 0 | 0 | +7: `test_gate_comparison.py` (Q-M6-9 for `c-star`, `c-open`: the gate on the real root, values-only difference from `v000-base`, E-17 values, recorded hashes current) |
