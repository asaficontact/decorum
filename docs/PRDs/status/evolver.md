# Evolver team status

Owner of this file: the Evolver orchestrator (branch `evolver/main`). Phase 1 reads it through `origin`.
Plan: `docs/PRDs/phase-2-evolver/06-implementation-plan.md`; tests: `07-test-plan.md`.

## Current position

| Field | Value |
|---|---|
| Updated | 2026-12-02 |
| Branch base | `phase1-contracts` (`1fa23a9`) |
| Last tag | `evolver-e5` (and `evolver-e1` to `evolver-e4`) |
| In progress | E6 paid tests (Q-E6-3/4/5, owner-approved); resume fix for Pier-interrupted trials; Codex proposer (`gpt-6.2-sol`); E7 free integration (real check.sh); XP-3 oracle check and frozen splits |
| Next | E6 free integration at `phase1-m4`; paid steps only on the owner's go-ahead (see below) |
| Phase 1 tags seen | up to `phase1-m6a` (kernel locked); all merged into `evolver/main` |

## Milestones

| Milestone | State | Tag | Runnable | Evaluator verdict |
|---|---|---|---|---|
| E1 archive, fake backend, loop skeleton | merged (PR #14) | `evolver-e1` | `init`, `run`, `noise`, `status`, `raise-cap`, `release-hold` on fakes; kill anywhere and resume | GO round 2 (32-run kill fuzz clean) |
| E2 selection, gates, acceptance, simulation | done | `evolver-e2` | whole rounds with real gates on fakes; promote; readjudicate; acceptance simulation; MDE | GO: coverage + adversarial |
| E3 evidence | done (#16, #24, e3-fixes merged); follow-up tracked: terminal collection of pending infra trials | `evolver-e3` | full evidence folder from fake trials; held-out leak test end to end | GO round 2 |
| E4 workspace, real proposer | done; integrated into the loop; Q-E4-10 (live, $0) to rerun when Docker is up; paid Q-E4-8 awaits the owner | `evolver-e4` | real exported workspace, container command, isolation gate, PROPOSE/REPAIR in the loop | GO (4 module rounds, loop review GO, confirmation GO) |
| E5 `evaluate.sh`, collector, splits | done; loop over `evaluate.sh` on faux; stop file; `needs_m3` tests green | `evolver-e5` | `evaluate.sh --backend faux|local`, dry runs, real splits | GO (fixes confirmed) |
| E6 real trials | waits for `phase1-m4` | | | |
| E7 real gate, setup check | waits for `phase1-m6a` | | | |
| E8, E9 | E9 code merged (#23); E8 configs, pre-registration template, runbook merged (#22); E7/E8 free commands building; paid steps only on the owner's go-ahead | | `finalists`, `test`, `report` on fakes | E9 GO (round 2) |

## Work log

- 2026-11-30: worktree `evolver/main` created from `phase1-contracts` and pushed. Scaffolding commit: `loop/`
  is a package imported from `decorum/evolver` (never from `loop/` itself: `loop/select.py` would shadow the
  standard library's `select`, which `subprocess` imports); `loop/hashes.py` wraps
  `contracts/tests/reference_hash.py` as the stand-in for `hash kernel` / `hash version` until E6 (06 decision 6).
  Baseline: `test_all.sh contracts evolver` green (26 + 16).
- 2026-11-30: E2 (pure functions), E3 and E5 started alongside E1 rather than after it: they touch different files
  and need only the schemas of `02` and the frozen contracts. Their loop-level tests run after E1 merges. Tags
  stay in milestone order.

- 2026-12-01: E1 merged and tagged `evolver-e1`; E2, E3, E5 standalone parts merged (PRs #15, #16, #20).
  `main` (phase 1 M0) merged in.
- 2026-12-01: the machine froze under the load of many parallel agents (load average about 150, Docker, a
  near-full disk) and two agents were cut off; their work resumed from their worktrees. Agents now run Docker one
  at a time, cap simulations at 4 workers and run the full suite once per work item.
- 2026-12-01: phase 1 notices read and applied: P1-N1 (Prime deferred: paid runs use `--backend local`; the Prime
  dry-launch test carries `needs_prime`, deselected until Prime support lands), P1-N2 (generated references
  deferred), P1-N3 (the owner chose the **pilot protocol**; the run configurations follow WE8.1's pilot values).
  Phase 1 answered R-E-1 to R-E-5 (accepted, R-E-3 deferred with Prime); R-E-2 comes as a `contract/launcher-stop`
  PR for the Evolver lead's approval.

- 2026-12-01: contract PR #21 (phase 1; `cli.md` 7.2 dry-run scope for R-E-1, new 7.5 stop file `<job>/STOP` for
  R-E-2) reviewed and approved with `APPROVED (Evolver lead)`. Follow-up for the Evolver: `collect.py` creates
  `<job>/STOP` on `--max-cost-usd` for `--backend local` instead of ending the job, polls at least every 5 s,
  treats the launcher's exit 3 as expected; tested with the stub launcher before `phase1-m3`.
- 2026-12-01: the E4 author found that its own work-in-progress descendant tracker counted processes with an
  unknown parent as part of the session, so the host could SIGKILL unrelated processes of the operator; this very
  likely contributed to the machine crash of 2026-11-30. Fixed in `df3b944` (tracked parent and start time only;
  the host, its ancestors and pid 1 never killed); a third review is checking every kill path.

- 2026-12-01: `phase1-m1` and `phase1-m3` merged into `evolver/main`. At M3 the `needs_m3` tests run and pass;
  phase 1's W3.9 upgraded `ansible-smoke.json` to the new dataset form, so a test that used it as an old-form
  example now builds its own. The real-splits test needs the SWE-bench Pro task folders locally
  (`base_forum/.swebench-pro`, fetched by `run_baseline.sh`, or `SWEPRO_DIR`). Tags `evolver-e2`, `evolver-e3`.
  Merged: the stop-file follow-up (collect.py), the E7/E8 free commands (setup-check, order gates, hand-over,
  audit, pre-flight), the E3 review fixes (stale infra attempt after resume, fsync, held-out leak test end to end).

- 2026-12-01: final integration merged (E4 and E5 into the loop: real workspace and proposer at PROPOSE/REPAIR,
  diff guard → `void:evidence_modified`, isolation gate at init and before every paid state; the loop over the real
  `evaluate.sh` on faux; Q-E2-12 reaches all 32 outcomes). Contract PR #21 merged by phase 1 and merged in. Final
  reviews: E4-in-the-loop GO; E5, E7/E8 and an adversarial whole-lifecycle run (~95 SIGKILLs) NO-GO on: finished
  finalist/test calls uncharged after a host kill (P0), the stop-file fallback killing trials running at the cap
  with today's STOP-ignoring launcher, a setup run able to bypass the order gate, signature dates unchecked,
  layout/start-up gaps, and two checkouts sharing a workspace. All fixed on four branches (`fix-finalists`,
  `fix-loop`, `fix-collect`, `fix-e7`), merged; confirmation review running.
- Known limit until `phase1-m4` brings STOP support to `run_baseline.sh`: with a launcher that ignores `<job>/STOP`
  and tasks still queued, a trial started after the cost cap is ended with the job and re-run by `--resume`
  (overrun about `concurrency ×` one trial); trials running at the cap always finish and are recorded.

- 2026-12-01: confirmation review of all final-review fixes GO; two low items fixed. Guide text for phase 1 (the
  two forms of the expected decision, guide 04's stage 0 section, 10 corrections to the pasted WE5.8 text) handed
  over in `docs/PRDs/status/handover/guides-text-for-phase1.md`. Full `base_forum/scripts/test_all.sh` on the final
  head: every suite green, zero skips (runtime 313, typecheck 1, adapter 37, scripts 187, viewer-py 127,
  viewer-node 19, contracts 26, evolver 874, gate 59). Tags `evolver-e4`, `evolver-e5`; PR to `main` opened.

- 2026-12-01: phase 1 pasted the guide text (three blocks and corrections C-1 to C-10) into `phase1/m4` (dc6031e);
  their gate suite with the documentation test passes.

- 2026-12-01: contract PR #30 (phase 1 M4: trial fixtures regenerated from the real kernel, `hook-status.md`, cli.md
  3.1 step 9) reviewed against our full suite (Q-E6-1): our code handles the new fixtures; ten of our tests pinned
  old fixture values and now read the fixtures (pass on both sets); one fixture value (`summary.cost_usd` rounded)
  fixed by phase 1; approved; merged into `evolver/main` with the fixture-independent tests (874 green).
- 2026-12-01: E6 free part prepared on `evolver/e6-prep` (no paid run). `loop/hashes.py` takes every hash from
  `main.ts hash` when the tree has it (detected; node from `DECORUM_NODE` or PATH, 22.18+), else the reference;
  `test_e6_hashes.py` compares the two. Faux runs the kernel's `--faux smoke` scripted trial with the version, mode
  and rule mode once the kernel has it (detected; `DECORUM_FAUX_TRIAL=kernel|fixture` forces one). Rewards-file
  builder mirroring a fake scenario (`loop/fake/rewards.py`), Q-E6-6 parity (free on the fixture replay,
  `needs_m4` on the kernel), Q-E6-2 (`needs_m4`), `loop/calibrate.py` (WE6.5), Q-E6-3/4/5 commands in
  `tests/paid/run.py`. Checked against `origin/phase1/m4` (2846f94, with W4.1's regenerated fixture trials) in a
  throwaway merge: contracts 26 and Q-E0-1/Q-E0-2 pass; Q-E6-2 (6) and Q-E6-6 (both forms) pass; the five digest tests
  that pinned W4.1-changeable fixture values are made fixture-independent by `evolver/fixture-tests` (merged).

- 2026-12-01: owner decisions taken directly: O-1 exclude collaborators-10 from the splits; O-3 keep the
  percentile bootstrap, 07 Q-E2-22 bounds the null rate at 9% two-sided / 5% above zero; O-4 pilot = 3 rounds;
  O-6 proposer = OpenAI `gpt-6.2-sol` through the Codex CLI, key `OPENAI_API_KEY` from `base_forum/.env`;
  splits = fresh repository-disjoint draw (not the October set as EVOLVE); paid approvals: E6 Q-E6-3/4/5
  ($5/$8/$4), the setup check b1+b2 ($60); "use it for the testing" read as approval of Q-E4-8 ($10) with the
  Codex proposer. O-2 and O-5 take the recommended defaults (a lasting model change means a new run; keep the
  `c-hand` canary). `phase1-m4` and `phase1-m6a` merged; the `needs_m4` tests pass on the real kernel.
- 2026-12-01: the first paid test (Q-E6-4) found a real defect: the real Pier writes `CancelledError` into the
  `result.json` of trials it was running when stopped, and the collector recorded them as finished infra errors,
  so `--resume` re-ran nothing; the harness also passed three infra trials. Spend $0 (the trials were still
  building images). Being fixed on `evolver/resume-fix`; Q-E6-4 is re-run after.

- 2026-12-01: E6 paid tests PASSED on the real M4 kernel (owner-approved, total $8.17 of $17): Q-E6-3 one locked
  trial (schema 2, valid, reward 1, $0.79; digest renders it; archive accepts it), Q-E6-4 kill mid-trial and resume
  (3 valid trials, each recorded once, ledger = results, $2.44), Q-E6-5 real cost cap via `<job>/STOP` (exit 3
  `max_cost`, second trial never launched, $3.16). Found and fixed on the way: trials cut short by our own stop were
  recorded as finished (resume re-ran nothing); Pier imported `decorum_pier` from the owner's main checkout (old
  runtime; phase 1 fixed pier-launch, PR #34); harness gaps (weak criteria, $1 cap above one trial, cap across calls,
  archive check). Measured trial cost so far $0.48–$3.16 (mean about $1.0): input to WE6.5 calibration.
- 2026-12-01: phase 1 relocked twice before any noise run (owner-approved): `phase1-m6a.1` (a kernel-aborted model
  call no longer counts as an exhausted retry) and `phase1-m6a.2` (per-call idle timeout 600 s and cap 900 s → the
  trial ends infra_invalid/model_api). Final kernel_sha256 e577c38e86310e88bb9798026f6c395c730f0e5d69705d6ba9e01791c195a090
  (lock commit 92159d5); version hashes unchanged. Signature 1 cites it.
- 2026-12-01: owner decision: the proposer's G0.5 change-size limits rise from 2 rule files / 3 rulebook keys /
  150 changed lines to **3 rule files / 5 rulebook keys / 400 changed lines** (tests and `manifest.json` still
  excluded; counting rules unchanged). Rationale: the pilot has few rounds, so each round needs room for a
  substantial change, while the line cap still guards against rulebook bloat (agents re-read the rulebook every
  wake). Configs, `gates.Limits` defaults, docs (01 EV-15/D-E3, 02 §5.1, 03 G0.5, 04, 07, 08, guide 04), the
  fake proposer's `oversize` patch (now 4 rule files, >400 lines) and `many_keys`/`long_rule` knobs, and the
  Q-E2-5 boundaries follow.

- 2026-12-01: owner put the experiment on hold; the Evolver was validated end to end on real data instead: phase 1's
  base-1 hard-20 trials replayed into one proposer round (`try-proposer.sh`), three real gpt-6.2-sol sessions
  ($5.59 in all; every proposal passed stage 0) reviewed blind by three LLM judges (Opus, Fable, Sonnet). Diagnosis
  improved with each prompt version (run 3 found the real root cause: the manager's brief narrowing the issue);
  no proposal was judged harmful or a clear improvement. Results, changes and open design questions:
  `handover/evolver-replay-validation.md`. Merged: Codex proposer (CODEX_API_KEY, live rollout meter, container
  fixes), prompt v5, final change per trial in evidence (`changes.md`; phase 1's `agent/final.diff`), limits 3/5/400,
  E7 real gate. Fixed after merging: the kernel package mount point now exists only during a container session.
- 2026-12-02: owner request: grading output and system prompts in the evidence. Each attempt folder now has
  `tests.md` (`loop/grading.py`): result, required and passed counts, the required tests that did not pass (and,
  apart, other tests reported failing), and failure excerpts from `run-script-stdout.txt`/`-stderr.txt` (ANSI
  stripped, the lines around each failure for go test/testify, ginkgo, pytest, jest and mocha, deduplicated, the
  required tests' blocks first, at most 60 lines / 6 KB, "… N more lines omitted"); read from `regrade/verifier/`
  when `regrade/reward.json` exists, else `verifier/`; only those four verifier files are read. trial.md gains a
  `## Test result` section after the status line and a `System prompts:` line; `prompts/<stem>.md` is copied from
  `<trial>/agent/decorum/prompts/` for the agents `prompts/index.json` marks `"verified": true` (phase 1 writes
  them; none without an index). G0.7 now also rejects a rule quoting a failing test name or 8 consecutive tokens of
  a failure excerpt of any evidence task (`leak.with_grading`, code `leak_task_text`; `GateDecisions.corpus` reads
  every `tests.md` of the archive on each call). The proposer prompt replaces "you cannot see the hidden tests"
  with: use the failing test only to find where the collaboration diverged (requirement → plan and brief → work →
  checks → close), diagnose the forum mechanism, never target a test, file, repository or error text (held-out
  tasks decide). Layout check, evidence digest and workspace export accept the new files.
- 2026-12-02: owner decision, explore runs only: **no fresh pass**, **`--full-attempts N`**, **`--no-canary`**. A
  flagged explore child goes from decide straight to record; its own full-pass attempts are its score (SC-1 with
  `own_full`: `select.is_score_attempt(..., own_full=True)`, threaded through `rates`/`score`/`provisional`/
  `parent_mean`/`score_passes`/`select_parent`; `decisions.own_full_score` is true for `run.kind: explore`), so
  SEL, "best so far", the scoreboard, the reports and `status` rank it on that pass, not provisionally. Each new
  decision's `host/<id>/decision-inputs.json` records `own_full_score: true`, and `decide` (so `readjudicate` and
  `audit`) uses the rule recorded there (absent: SC-1 as written, so older explore decisions readjudicate
  unchanged). The child's full pass runs every task N times (`evaluate.sh --attempts N`); G2.8 with N attempts:
  scored if any attempt is, rate = passes / scored attempts, total = the sum of rates (compared with the parent's
  mean, also a sum of rates), a fix = any pass on a parent-never task, qualifying when a passing attempt shows the
  signature, lost = a parent-always task passed in fewer than half its attempts; each reduces to G2.8 at N = 1.
  G2.4's and the call's invalid limit is `abort_after_invalid` x N; admission, `_planned`, the call cap
  (`stage_caps.full` x N) and the round reserve count N x the tasks. The parent's sentinels, its drift re-run and
  the confirmation stay one trial per task (they compare rates, which N does not bias; the confirmation stays as
  strict as before). `--no-canary` goes from stage 0 to full; `decide` skips G1 for such a round. The settings live
  in `host/explore/settings.json` (`loop/explore_settings.py`, with a history), written by `evolve-start.sh
  --full-attempts N --no-canary` and `evolve-continue.sh --full-attempts N / --no-canary / --canary`, read by
  evolve.py when a round starts and copied into `meta.explore` (a resumed round keeps its values; `--retest` rounds
  use the settings in force; `--rounds 0` with a setting while another process runs the run only changes the
  setting). Shown at start/continue, in `status`, round-<n>.md, summary.md (a settings column) and the scoreboard
  (`c001 38/40 (95%) over 2 attempts`). The explore default budget drops the fresh pass. Main and setup runs are
  unchanged (a flagged main child still goes to `fresh`). Tests: `test_explore_scoring.py` (14).
- 2026-12-02: owner decision, explore runs only: **the overnight round shape** and **`evolve-supervise.sh`**. (1)
  The base passes run as ONE `evaluate.sh` call `noise-1 --attempts noise.passes` (`evolve.noise_one_call`, for runs
  whose `host/explore/base.json` says `base_call: one`; older runs keep EA-49's calls); resumed with `--resume`;
  `task_classes.json`, the rule-activity table and the noise health checks count one pass per (call, attempt index).
  (2) The parent's sentinels run as one call at concurrency 5 beside the full pass (`concurrency_sentinel` = the
  sentinels, `concurrency_total` = full + sentinels) and only monitor: the drift trigger never goes to
  `parent_rerun` and never sets `sentinel_drift`; it is recorded in `meta.sentinel` (`monitor_only`, `results` per
  sentinel task against the parent's S-snapshot class, `decisions.sentinel_results`), copied into `decision.json`,
  and shown in round-<n>.md, a `sentinels` column of summary.md and the scoreboard (`| sentinels ok` / `| drift:
  flips`). Sentinel trials still do not count toward the parent's score (SC-1 unchanged: they are a biased subset).
  (3) A round started at `full_attempts` >= 2 skips the confirmation (`full -> decide`); `gates.decide` with
  `confirm_skipped` flags on ACC-1 to ACC-3 over the N attempts and records `conditions.c4.skipped:
  no_confirmation`; N = 1 confirms as before. (2) and (3) are decided when the round starts and kept in
  `meta.round_shape` (`evolve.round_shape`: absent = the old shape, so main and setup runs and older explore rounds
  are unchanged and readjudicate the same). (4) `--parallel` defaults to tasks x max(`--full-attempts`,
  `--base-passes`), capped at 100, on `prime` and `fake` (`local` stays 4); `round_reserve` and the explore budget
  check count no confirmation at N >= 2. (5) `evolve-supervise.sh` (`loop/supervise.py`): `explore.py continue
  --rounds 1` in a fresh process until N rounds ended; resumes a crash or kill up to `--max-resumes` (3) in a row;
  stops after `--stop-after-rejections` (4) rounds in a row without a flagged child, on a budget stop, a refusal, a
  run stop or a hold (it releases `noise_health` once, logged); one supervisor per run, never beside the run lock;
  `host/explore/supervisor.log`. (6) The three scripts export `PRIME_MAX_CONCURRENCY` (default 150, a set value
  kept; run_prime caps at 30 otherwise) and print it on Prime. Tests: `test_explore_overnight.py` (15).
- 2026-12-02: owner decision, explore runs only: the **finalists** step, `evolve-finalists.sh`
  (`loop/explore_finalists.py`). The protocol was agreed with phase 1 and is shared with the prompt arm
  (`handover/finalists-protocol.md`).
  - Picks: the top 3 accepted versions by EVOLVE score (the run's own score), c000 excluded; ties go to the lower
    id.
  - VALIDATION (validation-20): 3 x 2 one-pass calls in one window.
  - The winner: the best validation pass rate (passed / valid); ties go to the EVOLVE score, then the lower id.
  - TEST (test-30): the winner once, 2 one-pass calls in one window.
  - Both stages run with phase 1's TEST-baseline settings: the run's trial models, the run's backend and
    `BUDGET_USD=3` in the launcher environment. That is how the baselines got `limits.usd_per_trial=3`
    (`run_prime.py` `agent_config`). The 2880 s wall clock is run_prime's own.
  - Outputs, all under `<run>/finalists/` and never in `candidates/`: `test_trials.csv` (phase 1's 17 columns,
    condition `rules-evolved`, `cls`/`repo`/`language` joined from `results/baseline/test_baselines_trials.csv`),
    `finalists.json`, `finalists.md`, and the out folders.
  - Spend is kept in its own ledger (`finalists.json` `spend`, not `spend.json`), and `evolve.py audit` checks it
    for explore runs.
  - Resumable; refused while the run lock is held or a round is in progress; `--dry-run` spends nothing.
  - `evolve-supervise.sh --then-finalists` runs the step after N rounds or the K-rejections stop, and not after a
    crash limit, a refusal, a budget stop or a hold.
  - Tests: `test_explore_finalists.py` (19).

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
8. A proposer launch failure (EA-32 h: the CLI never reached its first event) records no proposer spend entry,
   unless its log holds a cost, which is then charged (EA-25 forbids recording 0, not recording nothing).
10. `preregistration.md` is read at `docs/PRDs/phase-2-evolver/preregistration.md` in the run's tree; a paid run
   below `container` needs the owner's acceptance line already at `init`.
11. `void:evidence_modified` exits 2 without setting `state.stop` (like `workspace_failed`); its outcome is durable
   across a host kill. Every handover refusal exits 2.
12. Workspaces are owned by their run folder (owner marker; Docker names carry a hash of the run folder), so two
   checkouts with runs of the same name never share one.
13. One `--resume` per evaluate call, counted by exits (a host kill during the resume continues it); the drift
   trigger runs only when a round reaches G2.6; a broken sentinel call's partial trials are not collected;
   `readjudicate` is strictly read-only.
14. A finished call found on resume (rounds, noise, finalists, test) is charged exactly once; `audit` checks every
   `results.json` of the run against the ledger.
15. Returned model ids that are a subset of the baseline and of what the call requested are not a model change.
16. Faux on the kernel's scripted trial (E6): only a valid rewards entry runs the kernel; `"rule_error"` stays
   the fixture's rule error and an infra entry has no summary (cli.md 6.2 unchanged). The faux cost and the call's
   models are written into the scripted trial's summary, and its sessions' `faux/*` model ids are relabelled with
   the call's models, so the hold `model_changed` reads the same ids from scripted trials and fixture copies.
17. Fake backend: an activation override applies to valid trials only (as faux, cli.md 6.2); a fake patch quotes a
   rulebook value YAML 1.1 reads as a non-string (`"off"`), as the real kernel requires.
18. Hash speed: within one process the kernel's answer is remembered per content, keyed by the reference hash.
9. Isolation: host-side git always uses a host-owned git dir outside the workspace; any nested `.git` in the child
   is a G0.2 finding; `container_open_net` fails closed and is refused for paid rounds until a real-CLI check shows
   the CLI sandbox starts inside the container. Paid rounds need `container`.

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

- **O-1** (decided 2026-12-01: exclude) (2026-11-30, not blocking until WE5.6 runs on real data): 05 XP-3 excludes tasks seen during development.
  The October hard set (`base_forum/tasks/datasets/swe-pro-hard-mix-20-14vh-4h-2m.json`) is excluded. The
  `collaborators-10` set (`base_forum/analysis/swebenchpro-10-20261028`) was also run during development on 28
  October. Exclude it too? Recommendation: yes (it is the conservative reading of XP-3; `--dev-tasks` takes it).

- **O-2** (2026-12-01): after `release-hold` the recorded model baseline stays the one of the first paid call
  (02 EA-46, 05 XP-44), so a lasting model change sets the `model_changed` hold again on the next call and the
  run cannot go on under a new model. Keep that (recommended: a model change means a new run), or re-baseline on
  release and record old and new ids?
- **O-3** (2026-12-01, before signature 2): calibration of the test interval. With 05's percentile bootstrap on 30
  tasks, 7.3% of intervals exclude zero when there is no effect (full design; pilot 5.8%), above 07 Q-E2-22's 6%.
  Options: amend 07 to the measured figure, or adopt a better-calibrated interval in 05 (bootstrap-t or a
  sqrt(n/(n-1)) inflation). Details: `docs/PRDs/status/handover/owner-decision-mde-calibration.md`.
- **O-4** (2026-12-01): the pilot is set to `stop.max_rounds: 3` (P1-N3 "3 rounds"); 05 §17 speaks of 3 full
  passes. Keep 3 rounds (recommended, as you stated it), or 6 rounds with 3 full passes?
- **O-5** (2026-12-01): the pilot has no `c-hand` test arm, yet XP-42 and E8's entry still freeze and canary
  `c-hand` before round 1 (about $5). Still wanted? Recommendation: yes, it is cheap and keeps the arm available.
- **O-6** (2026-12-01, before `init`): the proposer model, its prices, the container image and the API host
  (01 O-E2). Without `proposer.prices` every session is charged the $10 fallback.
- **O-7** (2026-12-01): the first paid step, Q-E4-8 (one real proposer session in the container, hard cap $10),
  awaits your approval; command in `docs/PRDs/status/handover/runbook-paid-steps.md`.

## Paid steps awaiting approval

None yet (first: Q-E4-8, one real proposer session, cap $10).

## 2026-12-01: explore runs (`evolve-start.sh`, `evolve-continue.sh`)

Owner request: run the Evolver round by round on any dataset, outside the preregistered protocol. New `run.kind:
explore` (no order gate, signatures or splits; `datasets.evolve` may be a dataset file; `--rounds` is the only round
limit; class minimums 1 never / `sentinels_always` always), the `trials:` block (manager/worker models and thinking,
passed to evaluate.sh; every launcher provider accepted, OpenAI included), `proposer.allow_shared_trial_key` (the owner
has one OpenAI key for proposer and Luna trials; a warning instead of the EA-32 b refusal), and the flaky rule (min
attempts = min(configured, base passes)). `loop/explore.py` builds the run from the CLI (models, backend local|prime,
`--parallel`, budget and stage caps from an assumed trial cost), imports a base pass from existing trials (phase 1
summary or job folders; model and version checked) or runs it, runs rounds through evolve.py, and writes
`report/summary.md` and `report/round-<n>.md`. Usage: `docs/PRDs/status/handover/explore-runs.md`. Tests: contracts
26, evolver 1032, gate 170, 0 failed, 0 skipped; free smoke of both scripts (fake backend and proposer) ran 2 rounds.

## 2026-12-01: explore runs: re-test, credit check, Docker wake-up

Three changes to explore runs after round c004 of `explore-20261202-001030` was voided (`void:canary_infra`: the
OpenAI account had no credits) and an earlier round was refused because Docker Desktop was asleep.
`evolve-continue.sh --retest cNNN` (`evolve.py run --retest`, explore runs only) starts one round whose candidate
reuses a void candidate's proposal (its version renamed, `proposal.md`, `check_plan.json`, its diff guard record; the
same parent) with no proposer session and no proposer cost, then runs stage 0 (no repair turn), canary, full pass and
the decision as usual; `meta.retest_of` and the reports name it; the source's decision is never touched and `audit`
passes. A credit and key check (`loop/credits.py`: one tiny request per provider and key, OpenAI responses and Moonshot
chat completions) runs before a real base pass and before every round; no credits or a refused key exit 2 before
anything is spent, transient trouble is a warning; `--skip-credit-check` on both scripts. `proposer.probe_isolation`
wakes a sleeping Docker (`docker info`, then polls every 5 s for up to 120 s) and the `host_user` refusal shows
Docker's last error. Usage: `docs/PRDs/status/handover/explore-runs.md`.
