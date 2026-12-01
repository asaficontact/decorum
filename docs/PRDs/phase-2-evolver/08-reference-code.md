# 08 — Reference code

Status: draft for implementation · Phase 2 (Evolver) · Informative.
A reuse guide for developers of `decorum/evolver/loop/`. Module names are those of `02-architecture.md` section 3 (with `leak.py`, `make_splits.py`, `render_session.py` and `hook_effects.json`);
requirement ids (`EA-`, `G0.`, `CP-`, `ACC-`, `EP-`) point to `02`, `03` and `04`. Nothing here adds a requirement.
Since the review fixes of 30 November 2026 the proposer workspace is an exported copy inside a container, not a
git worktree, and promotion is a manual command; sections 1.3, 1.4, 1.10 and 3 say what that changes for reuse.

Two kinds of source:

- **The owner's earlier code**, on the owner's machine. Line numbers were taken from staged copies of these
  files; check them against the local file before copying.
- **Public reference implementations.** Each repository was cloned and the named files were opened. Nothing was
  run.

Actions: **COPY** as is · **ADAPT** with the listed changes · **INSPIRATION** read, then write fresh.

Path prefixes (every path below is absolute once the prefix is expanded):

| Prefix | Absolute path |
|---|---|
| `$HW2` | `/Users/tawab/Projects/MediaLab/courses/self_evolving_agents/ai4ai-homework-2` |
| `$HW1` | `/Users/tawab/Projects/MediaLab/courses/self_evolving_agents/hw1/part2 - alphaevolve` |
| `$HE` | `/Users/tawab/Projects/HarnessEvolution` |

---

## 1. Reuse by module

### 1.1 `archive.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/hw2/loop.py` | `Archive` (`all`, `get`, `add`, `update`) | 27-70 | ADAPT | Root is `runs/<run-id>/candidates/<cNNN>/`; `harness/` becomes `version/`; `valid` becomes `stage` plus `status`; add `decision.json`, `stage0/check-result.json`, `tasks/<task>/attempt-N/` |
| `$HE/evolvers/shared/orchestration.py` | `_write_json_atomic` | 169-173 | COPY | Use for `meta.json`, `decision.json`, `spend.json`, `state.json` (EA-10) |
| `$HW2/hw2/loop.py` | `new_child` | 50-56 | ADAPT | Has the id bug (section 2, B2). Write `meta.json` before the proposer starts |
| `$HE/evolver_lab/evolution/session.py` | `_next_loop_index` | 241-251 | ADAPT | Directory scan with regex `^c([0-9]{3})$` (EA-11) |
| `$HW2/hw2/loop.py` | `Archive.__init__` | 31-39 | ADAPT | Resume per stage from `meta.json` and pass `--resume`; do not re-run the whole evaluation; `c000` is seeded from the noise passes |
| `$HE/evolver_lab/evolution/session.py` | `_finish`, `_write_loop_doc` | 557-600, 626-642 | ADAPT | Persist on every exit path; becomes the RECORD state |

### 1.2 `select.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/evolve.py` | `select_parent` | 35-55 | ADAPT | Pool is the flagged set; score is the mean of full-pass totals; void candidates are not children; add the stall rule (SEL-3 to SEL-5). No source project has a stall rule |
| `$HW2/hw2/loop.py` | `best` | 96-99 | ADAPT | For finalists only; its tie rule is newest id, ours is not |

### 1.3 `workspace.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/hw2/loop.py` | `fill_workspace` | 102-113 | ADAPT | `new_version.sh --dest` makes the child (no `copytree`); `evidence/` holds read-only copies of the digest's evidence folders (hard links where the file system allows, never symbolic links; absolute host paths already scrubbed by `digest.py`); drop the `ws/hw2` copy and `with_tests_output`; keep the placeholder substitution (110-113) |
| `$HE/orchestrator/evolution/worktree.py` | `create_sparse_harness_worktree` | 111-174 | INSPIRATION | The workspace is no longer a worktree. The host exports the lock commit with `git archive` (kernel, prompts and the readable `decorum/evolver` paths; guides and references at `state.guides_commit`), then runs `git init` and makes one commit. Take only the remove-on-failure pattern (150-158); nothing else of this function applies |
| same | `_git` | 89-95 | COPY | |
| same | `_remove_existing_worktree` | 98-108 | Not used | A workspace is a plain folder; `remove` deletes it |
| same | `changed_paths` | 177-182 | COPY | Run it in the workspace's own one-commit repository. Sees tracked and untracked paths, not git-ignored ones (section 2, B13) |
| same | `validate_harness_only` | 185-191 | ADAPT | Allowed prefix becomes `decorum/versions/<child>/` |
| same | commit and pin a candidate | 194-280 | INSPIRATION | Promotion is specified in `02` section 10: a manual `evolve.py promote <cNNN>` after the rounds, on branch `evolver/main`; nothing is committed during a round |

### 1.4 `proposer.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/hw2/loop.py` | `run_claude_code` | 116-135 | ADAPT | Allow-listed environment (EA-32 a) with a synthetic `HOME` and `TMPDIR` inside the workspace; the command is started inside the container (section 1.10); own process group and group kill; record `timed_out`; drop the `Agent` tool; host-chosen session id; one log file per turn |
| `$HW2/hw2/loop.py` | `claude_code_cost` | 138-152 | ADAPT | Has the cost bugs (section 2, B1). Use the order of EA-23 |
| `$HW2/hw2/loop.py` | timeout and model constants | 22-24 | COPY | Into `config.yaml` (`proposer.timeout_sec`, `proposer.model`) |
| `$HE/evolvers/shared/orchestration.py` | `_run_editor` | 710-757 | ADAPT | It loops twice with a fresh call each pass; resume the same session with the check result instead |

### 1.5 `gates.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/hw2/loop.py` | `unchanged` | 155-156 | ADAPT | Compare version folders (G0.3) |
| `$HW2/evolve.py` | `_changed_text` | 69-98 | ADAPT | Keep the `SequenceMatcher(autojunk=False)` count (91-97); skip rule tests; count `rules/` apart from `rulebook.yaml` and `manifest.json`; add the rulebook key diff, which no source has (G0.5) |
| `$HW2/evolve.py` | limits | 31-32, 293-296 | ADAPT | 3 files and 120 lines become 3 rule files, 5 rulebook keys, 400 lines |
| `$HW2/evolve.py` | `check` (plan validation) | 302-334 | ADAPT | Remove `preservation_task` and its check (332-334); add `expected`; treatment tasks must be 0 of k (HW2 lines 328-331 only reject reward 1.0); keep "two distinct EVOLVE tasks" (315-321); add CP-4, CP-7, the two forms of `expected` (appearance and removal; `allow` is not permitted) and G0.9 |
| `$HW2/hw2/loop.py` | `task_names_in` | 159-162 | INSPIRATION | Substring test misfires on short names; use the audit below |
| `$HE/evolvers/shared/leakage_audit.py` | `audit`, `parse_added_lines`, `_token_spans` | 93-161, 57-72, 81-90 | ADAPT (as `loop/leak.py`) | Replace its tokeniser with the G0.7 one: tokens are lowercase runs of `[a-z0-9_]`. The module splits spans on whitespace (`_token_spans`, 81-90) and matches ids with the boundary class `[A-Za-z0-9_-]` (38-40), which is case-sensitive and treats `-` as part of a token; neither is G0.7. Keep the structure: whole-token matching, the 8-token window (154-159) and `parse_added_lines` as is. `train_task_ids` becomes all task ids of the three splits; `task_basenames` becomes repository names; input is the added lines of a parent-to-child diff. `leak.py` loads the task text of all three splits on the host, through the task-id resolution of `contracts/layouts.md`, and never returns held-out text |
| `$HE/evolvers/shared/orchestration.py` | `_collect_recoverable_spans` | 375-396 | ADAPT | `task.md` text only; delete the verifier branch (387-395) |
| `$HE/evolvers/shared/self_check.py` | `_path_matches` | 186-194 | COPY | |
| `$HW2/evolve.py` | `check` (canary) | 336-353 | ADAPT | Two treatment tasks plus the host-picked task through `evaluate.sh --tasks`; "not run" becomes "any trial invalid"; `HarnessError` becomes rule errors > 0; add the activation gate (G1.5), evaluated against the plan's form |
| `$HW2/evolve.py` | `_archive_check_artifacts` | 259-268 | ADAPT | Write into `attempt-N/` with stage `canary` |
| `$HE/orchestrator/evolution/gate.py` | `_task_passed` | 253-266 | ADAPT | Keep: an infra-invalid row returns `None` and leaves the comparison. Rows come from the per-trial validity class |
| same | `_passed_strict` | 237-250 | ADAPT | Rule-invalid counts as a fail |
| same | `_paired` | 269-295 | ADAPT | Compare against the parent's task classes over all its attempts, with "never passed" pooled over the parent and all its ancestors; return the fixed and lost lists (G2.8) |
| same | `run_gate` (cannot-decide guard) | 542-564 | ADAPT | The result is a void outcome |
| same | `mcnemar_exact`, `mcnemar_favorable` | 177-194, 197-211 | COPY `mcnemar_exact` | For reporting only; acceptance is ACC-1 to ACC-4 |
| same | `_stage2_doc`, reason ladder | 368-398, 605-632 | ADAPT | Into `decision.json` |
| same | `EvaluateFn` | 98-118 | ADAPT | The seam where `fake/` plugs in |
| `$HE/orchestrator/evolution/attribution.py` | `attribute_prior_manifest` | 59-126 | ADAPT | Prediction hit or miss, for ACC-2 |

Sentinels (2 treatment-task and 3 always-task trials, with the per-round and cumulative drift trigger), holds,
the confirmation re-run with its decision signature, and the early abort have no source: write them fresh.

### 1.6 `backend.py` and `collect.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/hw2/evaluate.py` | `evaluate` | 32-45 | ADAPT | The Harbor command becomes an `evaluate.sh` subprocess; read `results.json`, `complete` and `trial_dir`; never `check=True` (section 2, B4) |
| same | `read_split` | 27-29 | COPY | |
| same | `collect`, `INFRA_ERRORS` | 51-92, 48 | ADAPT | Keep every attempt; delete the `tests.txt` copy (77-79); record every invalid trial with its class; take the split as an argument and refuse non-EVOLVE results under `candidates/` |
| The project's own `scripts/run_prime.py` (in `base_forum/scripts/`; phase 1 owns it) | the Prime launcher | whole script | CALL, do not copy | `evaluate.sh --backend prime` launches through it (`06` WE5.9): one job per pass with the version, the task list, the concurrency and the rule mode; its own resume for `--resume`. The Evolver team does not edit the script; it requests changes |

`host/fingerprints.jsonl` (one line per `evaluate.sh` call, written by `backend.py`) has no source: write it
fresh.

### 1.7 `digest.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/hw2/trace.py` | `render_markdown`, `clip` | 44-66, 46-47 | ADAPT | Input is `forum.jsonl` schema 2 and `summary.json`; keep head-plus-tail clipping and the closing `**END**` JSON line (65); sections and limits in `04` section 6 (the single source: EP-22 to EP-24). `clip` is also reused by `loop/render_session.py` (`04` section 8) |
| `$HW2/hw2/loop.py` | `write_summary` | 84-93 | ADAPT | Into `tasks/index.md` and `history.md` |
| `$HE/orchestrator/evolution/history.py` | history blocks, loader, writer | 267-353, 499-534, 565-587 | INSPIRATION | Rebuild from disk every round; write atomically |

### 1.8 `evolve.py`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/evolve.py` | `main` | 367-395 | ADAPT | Becomes the state machine of `02` section 4; add the max-full-passes stop; remove critic fields |
| `$HE/evolver_lab/evolution/session.py` | `step` | 342-470 | INSPIRATION | Staged round with early exits |
| `$HW1/openevolve_lite/evaluator.py` | `cascade_evaluate` | 5-35 | INSPIRATION | Stop at the first failed stage |
| `$HE/evolvers/shared/orchestration.py` | `run_evolution` | 962-972 | ADAPT | A crash becomes a clean record |
| same | `_CostTracker` | 402-416 | ADAPT | Persist `spend.json` with buckets; check before each stage; pass the remainder as `--max-cost-usd`; stop cleanly instead of raising |
| `$HW2/hw2/loop.py`, `$HW2/evolve.py` | `spent`; spend total | 80-82; 392-395 | ADAPT | Has the omission bug (section 2, B10) |

### 1.9 `finalists.py`, `fake/`, `proposer_prompt.md`

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| `$HW2/hw2/loop.py`, `$HW2/report.md` | `best`; result tables | 96-99 | INSPIRATION | The paired bootstrap (written in E2, `06` WE2.11) and the best-of-N bound are new work |
| `$HW1/oe_support.py` | `MockLLM` | 133-153 | INSPIRATION | A seeded offline proposer, for `fake/proposer.py` |
| `$HW2/proposer_prompt.md` | whole prompt | 1-122 | ADAPT | Adapted into `loop/proposer_prompt.md`, the normative text (`04` section 11 summarises it) |

The simulation runs `fake/backend.py` in memory (a mode of that one class), not a second class. The paired bootstrap
of `finalists.py` is written in E2 (`06` WE2.11), because the minimum-detectable-effect computation needs it.

### 1.10 Container isolation (`proposer.py`, `workspace.py`, `loop/container/`)

No source project runs its editing agent in a container, so this is new work (`06` WE4.7). What can be read
first:

| Source file | Function or class | Lines | Action | What to change |
|---|---|---|---|---|
| RoboPhD `RoboPhD/config.py` | `build_evolution_env` | not recorded | INSPIRATION | An environment built from nothing rather than filtered from `os.environ`. Ours adds a synthetic `HOME` and `TMPDIR` inside the workspace, and is passed into the container, not to a host process |
| RoboPhD `utilities/claude_cli.py`, `utilities/sandbox_hook.py` | `claude_cli_settings`; the hook | not recorded | INSPIRATION | Settings that deny tools and paths. Ours is the fallback layer only: when the egress allow-list cannot be built, the web tools are removed and shell network is denied by the CLI sandbox setting |
| Meta-Harness `reference_examples/terminal_bench_2/claude_wrapper.py` | `build_command` | not recorded | INSPIRATION | The isolation flags of the CLI; ours wraps the same command in the container start |
| `$HE/orchestrator/evolution/worktree.py` | `_git` | 89-95 | COPY | For `git archive`, `git init` and the single commit of the exported copy |

Required and not found in any source: mounts (workspace read-write; `evidence/` and every repository path other
than the child folder and `out/` read-only), network egress limited to the model API endpoint, and the
recorded `isolation_level` (`container`, `container_open_net`, `host_user`) with its gate on paid rounds.

---

## 2. Known bugs that must not be inherited

| # | Bug in the earlier code | Where | Fix in the Evolver |
|---|---|---|---|
| B1 | Proposer cost is 0 for any model missing from the price table (Kimi-only), for a timed-out session (no `result` event), and only the last `result` event counts | `$HW2/hw2/loop.py` `claude_code_cost` 138-152 | EA-23: CLI cost field, then a price table that fails on an unknown model, then a fixed fallback; first and repair sessions are separate entries; EA-25 refuses a zero charge |
| B2 | Candidate id is the count of `meta.json` files; a candidate that crashed before `add` has its id reused and its workspace deleted (`shutil.rmtree`, line 54) | `$HW2/hw2/loop.py` `new_child` 50-56 | EA-11: counter in `state.json` plus a directory scan; ids are never reused; `meta.json` is written at SELECT |
| B3 | The proposer inherits all of `os.environ`, including the trial-model key | `$HW2/hw2/loop.py` 123-128 | EA-32 a, b: allow-listed environment; the host refuses to start if a trial key is present |
| B4 | `check=True` on the runner: one runner failure crashes the loop | `$HW2/hw2/evaluate.py` line 44 | `backend.py` returns the exit code; EA-17 maps it to resume, infra-broken or stop |
| B5 | `collect` keeps files from the first attempt only | `$HW2/hw2/evaluate.py` 70-80 | EA-19: one attempt folder per trial |
| B6 | `collect` copies verifier output (`tests.txt`) into the archive | `$HW2/hw2/evaluate.py` 77-79 | EP-14: a fixed copy list; verifier output is never copied |
| B7 | The timeout kills only the direct child (`subprocess.run`), while the session spawns more processes | `$HW2/hw2/loop.py` 131-135 | EA-32 g: new session, `os.killpg`; EA-16 for `evaluate.sh` |
| B8 | Archive updates use plain `write_text`, which is not crash-safe | `$HW2/hw2/loop.py` 66-70 | EA-10: temporary file, then `os.replace` |
| B9 | Proposer cost is stored only inside `add`; a crash before it loses the cost | `$HW2/evolve.py` line 384 | EA-20, EP-40: the spend entry is written when the session ends, before the marker |
| B10 | No cost cap, and `spent()` omits canary costs (patched in `main`) | `$HW2/hw2/loop.py` 80-82 | One ledger and admission before every paid state (EA-20 to EA-26) |
| B11 | Infra-failed attempts are dropped silently; a task is listed as not run only when all its attempts are gone | `$HW2/hw2/evaluate.py` 65-66, 88 | Every trial is recorded with its validity class (`attempt.json`) |
| B12 | The task-name scan is a substring test and misfires on short names | `$HW2/hw2/loop.py` 159-162 | G0.7: whole-token matching from the HE audit |
| B13 | `changed_paths` cannot see writes to git-ignored paths, and `runs/` is git-ignored | `$HE/orchestrator/evolution/worktree.py` 177-182 | Evidence is protected by file modes and the evidence digest (EA-32 d, e) |
| B14 | Resume re-runs the whole evaluation of a candidate | `$HW2/hw2/loop.py` 31-39 | EA-14: resume per state, `--resume` on `evaluate.sh` |
| B15 | The treatment-task rule only rejects reward 1.0, and only when two or more imperfect tasks exist | `$HW2/evolve.py` 328-331 | CP-3: treatment tasks must be `never` for the parent |

B1 to B7 are the six bugs named in the agreed design (B5 and B6 are one item there).

---

## 3. What not to copy

| Item | Where | Why |
|---|---|---|
| The model critic | `$HW2/critic_prompt.md`; `$HW2/evolve.py` 131-256, 355-363 | The design has no model judge. `$HW2/report.md` section 4 says the critic almost never rejected |
| Import and constructor checks | `$HW2/hw2/loop.py` 165-169; `$HW2/evolve.py` 101-128 | `check.sh` replaces them |
| Harbor command and retry flags | `$HW2/hw2/evaluate.py` 36-40 | `evaluate.sh` owns this |
| `tests.txt` and `with_tests_output` | `$HW2` workspace code | Verifier output must never reach the archive |
| The `Trace` writer | `$HW2/hw2/trace.py` 17-41 | The kernel writes `forum.jsonl` |
| Kimi routing and `PRICES` as the cost source | `$HW2/hw2/loop.py` 124-128, 149 | Bug B1 |
| Whole-archive `copytree` per workspace | `$HW2/hw2/loop.py` line 109 | The workspace does hold a copy of the evidence, but only the digest's evidence folders (a fixed file list, host paths scrubbed, hard links where possible), never the raw archive |
| The sparse git worktree as the proposer's workspace | `$HE/orchestrator/evolution/worktree.py` 111-174 | A worktree shares the project's object store and history. The workspace is an exported copy with one commit of its own |
| Commit at the end of a round | `$HE/orchestrator/evolution/worktree.py` 194-280 | Promotion is manual and happens after the rounds |
| Tie-accept, blast radius, size ceiling, regression suite | `$HE/orchestrator/evolution/gate.py` 324-365, 593-604; `$HE/orchestrator/evolution/history.py` 595-624 | A different acceptance rule, on a held-out split |
| Analyzer and editor flow, manifest schema, Ledger Analyzer modules | `$HE/evolvers/shared/orchestration.py` 592-704, 779-895 | One proposer session per round here |
| Census, seed-block, subagent-tool and TypeScript checks | `$HE/evolvers/shared/self_check.py` 222-374 | Harness-specific, or owned by `check.sh` |
| jinja2 rendering | `$HE/evolvers/shared/orchestration.py` 422-431 | Standard library and pyyaml only |
| `database.py`, `diff.py`, `prompt.py`, `llm.py` | `$HW1` | Islands, MAP-Elites and SEARCH/REPLACE edits conflict with a greedy flagged set and a file-editing agent |

---

## 4. Public reference implementations, ranked

Ranked by how directly the pattern applies. Paths are relative to each repository root.

| # | Pattern | Repository, licence | File and function | Informs |
|---|---|---|---|---|
| 1 | Idempotent round: each step checks for its own output file; history append guarded by a "has" check; evaluation fills only missing trials | https://github.com/google-research/rrsi · Apache-2.0 | `rrsi/loop.py` (`Run.round`, `_draft`); `rrsi/history.py` (`History.has`) | `evolve.py`, `archive.py` |
| 2 | A tree hash recorded in state and verified at round start; a diff that includes new files. Its worktree helpers (`worktree_add`, `worktree_remove`) no longer apply: the workspace is an exported copy | RRSI | `rrsi/gitops.py` (`tree_hash`, `diff_with_new_files`, `fast_forward`) | `workspace.py` |
| 3 | Claude Code call with isolation flags, stream parsing for cost, per-session log folder | https://github.com/stanford-iris-lab/meta-harness · MIT | `reference_examples/terminal_bench_2/claude_wrapper.py` (`build_command`, `parse_stream_events`, `log_session`) | `proposer.py` |
| 4 | Repair turn with `--session-id` then `--resume`; timeout told apart from a failed launch | https://github.com/andborth/RoboPhD · MIT | `RoboPhD/deep_focus_evolution_manager.py` | `proposer.py` |
| 5 | Acceptance as pure functions returning a decision record with a numeric reason; a command to re-adjudicate a stored round | RRSI | `rrsi/selection.py` (`judge`, `select_round`); `readjudicate` in `rrsi/loop.py` | `gates.py`, `evolve.py` |
| 6 | Task stability classes; the nine-state transition diff that separates infrastructure failures | https://github.com/china-qijizhifeng/agentic-harness-engineering · MIT | `evolve.py` (`compute_task_stability`, `compute_iteration_diff`) | `select.py` (classes), `digest.py`, `gates.py` |
| 7 | Scoring a declared prediction against measured flips | AHE | `evolve.py` (`evaluate_changes`); `skills/agentic-harness-engineering/references/change-manifest-schema.json` | `gates.py` (ACC-2), `digest.py` |
| 8 | Deterministic leak scan: per-task forbidden strings, and a regex denylist on the diff | Meta-Harness; RRSI | `experimental/harbor_meta_harness/controller.py` (`validate_source`, `suite_forbidden_references`); `rrsi/critic.py` (`precheck`) | `gates.py` (G0.7) |
| 9 | Proposer read and write scope enforced by settings and a fail-closed hook, with a denial log. Ours enforces scope by container mounts first; this pattern is the fallback layer (section 1.10) | RoboPhD | `utilities/claude_cli.py` (`claude_cli_settings`); `utilities/sandbox_hook.py`; `RoboPhD/config.py` (`build_evolution_env`) | `workspace.py`, `proposer.py` |
| 10 | Atomic writes; immutable per-candidate folders; budget checked before each paid step; charges journaled even for failed work | https://github.com/gepa-ai/gepa · MIT; https://github.com/SakanaAI/ShinkaEvolve · Apache-2.0 | `src/gepa/core/state.py` (`_atomic_write_json`, `_save_iteration_dirs`); `shinka/api_budget.py`; `shinka/database/attempt_log.py` | `archive.py`, `backend.py`, `evolve.py` |

Further material, lower priority:

| Repository, licence | File and function | Informs |
|---|---|---|
| RRSI | `rrsi/calibrate.py` (`calibrate`): noise band from repeated base evaluations | Analysis of the noise run |
| Meta-Harness | `.claude/skills/meta-harness-terminal-bench-2/SKILL.md`: anti-overfitting wording and a one-mechanism rule | `proposer_prompt.md` |
| Meta-Harness | `reference_examples/terminal_bench_2/meta_harness.py` (`run_evolve`, `validate_candidate`, `smoke_test`, `parse_job_results`) | `evolve.py`, canary |
| https://github.com/jennyzzt/dgm · Apache-2.0 | `DGM_outer.py` (`choose_selfimproves`, children-count term); `self_improve_step.py` (`run_harness_swe`, staged evaluation) | `select.py` (ours is the deterministic version), staging |
| GEPA | `src/gepa/utils/stop_condition.py` (`FileStopper`, `SignalStopper`, `MaxReflectionCostStopper`); `src/gepa/strategies/acceptance.py`; `src/gepa/strategies/candidate_selector.py` | `evolve.py` stop conditions, `select.py` |
| https://github.com/codelion/openevolve · Apache-2.0 | `openevolve/evaluator.py` (`_cascade_evaluate`, `_passes_threshold`) | Staged gates |
| ShinkaEvolve | `shinka/core/billing.py` (`program_db_costs`) | `spend.json` totals |
| https://github.com/ShengranHu/ADAS · Apache-2.0 | `_arc/utils.py` (`bootstrap_confidence_interval`) | `finalists.py`: the bootstrap written in E2 for the MDE (`06` WE2.11). Ours is paired over tasks and two-sided |
| https://github.com/ace-agent/ace · Apache-2.0 | `playbook_utils.py` (`update_bullet_counts`) | Possible later per-rule evidence counts; not needed now |
| https://github.com/karpathy/autoresearch · MIT (README only) | `program.md`: one line per attempt with a status word | `history.md` |
| https://github.com/stanfordnlp/dspy/blob/main/dspy/teleprompt/gepa/gepa.py · licence not checked | `GEPA.compile`: a thin adapter over `gepa.optimize` | Nothing extra |

No public code was found for MultiLoop, AGORA or EvalAlloc. EvalAlloc's idea (sparse evaluation during search,
then successive halving) is our canary-then-full-pass idea at larger scale.

What no reference provides: our acceptance rule (activation canary, parent sentinels, confirmation re-runs), so
`gates.py` borrows structure only; a curated evidence folder with no verifier output, so `digest.py` has no
direct precedent; and a container around the editing agent with a recorded isolation level (section 1.10).

---

## 5. Start here

A reading order for a new developer. About half a day.

1. `02-architecture.md` sections 2 to 4, then `03` sections 3 to 6: what you are building.
2. `$HW2/evolve.py` `main` (367-395) and `$HW2/hw2/loop.py` in full: the loop this one grew from, small enough
   to read whole. Read section 2 above beside it.
3. RRSI `rrsi/loop.py` (`Run.round`, `_draft`): how every step is made resumable. The model for `evolve.py`.
4. RRSI `rrsi/selection.py`: decisions as pure functions with numeric reasons. The model for `gates.decide`.
5. `$HE/orchestrator/evolution/gate.py` (`_task_passed`, `_paired`, 253-295): infra-invalid rows leave the paired
   comparison.
6. Meta-Harness `claude_wrapper.py` (`build_command`, `parse_stream_events`), then RoboPhD
   `RoboPhD/deep_focus_evolution_manager.py`: launching, isolating and resuming a Claude Code session. Then
   `02` section 9 for the container that goes around it.
7. `$HE/orchestrator/evolution/worktree.py` (89-95, 177-191) and RRSI `rrsi/gitops.py` (`tree_hash`,
   `diff_with_new_files`): the git helper and the diff guard. Skip the worktree creation code; the workspace
   is an exported copy.
8. `$HE/evolvers/shared/leakage_audit.py` (38-40, 57-161): the leak scan to adapt. Its tokeniser is replaced
   by the G0.7 one.
9. `$HW2/hw2/trace.py` (44-66) and `$HW2/proposer_prompt.md`, then `04` sections 6 and 11: rendering and the
   prompt they became.
10. AHE `evolve.py` (`compute_task_stability`, `evaluate_changes`): task classes and prediction scoring.
11. `$HW2/hw2/evaluate.py` (27-92): what `backend.py` and `collect.py` replace, with bugs B4 to B6 and B11.

---

## 6. Licences when copying

- The public repositories are MIT or Apache-2.0, with the two exceptions in section 7.
- **Apache-2.0** (RRSI, DGM, OpenEvolve, ShinkaEvolve, ADAS, ACE): copying code requires keeping its notices.
  Keep the file's licence header, state that the file was changed, and carry any `NOTICE` text.
- **MIT** (Meta-Harness, AHE, RoboPhD, GEPA): keep the copyright and permission notice with the copied part.
- Put each copied file or function under a header comment naming the repository, the file and the commit it
  came from. Record them in one list in `decorum/evolver/loop/` (file name chosen in E1).
- Patterns marked INSPIRATION are read and rewritten; no notice is needed for an idea.
- The owner's own projects (`$HW2`, `$HW1`, `$HE`): the research does not state their licences. They are the
  project owner's code; confirm with the owner before the repository is made public.

---

## 7. Unverified items

Stated plainly, as the research left them:

| Item | Status |
|---|---|
| Line numbers for the owner's code | Taken from staged copies, not from the owner's machine. Re-check before copying |
| `$HW2/hw2/model.py` (`PRICES`, `MODEL`), `$HW2/hw2/harness_loader.py`, `$HE/orchestrator/core/store.py`, `$HE/evolvers/shared/result.py`, the provider `agent_runner` | Not staged; not read |
| The name of the CLI's cost field in the `result` event (`total_cost_usd`) | The CLI was not run. Meta-Harness and RoboPhD read a field of that name; confirm in E4 |
| CLI flag spellings for isolation, session id and resume | Seen in Meta-Harness and RoboPhD source only; confirm against the installed CLI in E4 (`02` section 9.2) |
| The container's egress allow-list (network limited to the model API endpoint) | Not tried. Confirm in E4 (`06` WE4.7, `07` Q-E4-8 to Q-E4-10). If it cannot be built, the fallback and the recorded `isolation_level` apply, and paid rounds need the owner's written acceptance |
| Line numbers of the RoboPhD and Meta-Harness functions named in section 1.10 | Not recorded by the research |
| `scripts/run_prime.py`: its arguments for a task list, a concurrency, a rule mode and a resume | Not read for this guide. Phase 1's launcher section of `contracts/cli.md` is the source; confirm at E5 (`07` Q-E5-7) |
| All public repositories | Cloned and read; nothing was run |
| DSPy | One file read; licence not checked |
| autoresearch | MIT is stated in the README only; there is no LICENSE file |
| Meta-Harness | The second half of `run_evolve` and the text-classification example were not read |
| ShinkaEvolve `shinka/utils/eval_stop.py` | Seen by search only, not read |
| AGORA | Only the first 100,000 characters of the paper were checked for a code link |
| RoboPhD's hook | Depends on `tree-sitter-bash`, outside our "standard library + pyyaml" rule. The settings deny rule plus the stage 0 diff guard is the dependency-free alternative |
| Simulated acceptance figures and the minimum detectable effect | Not part of this research. The design-review figures are not reproduced; E2 computes both (`03` section 8; `05` XP-40) |
