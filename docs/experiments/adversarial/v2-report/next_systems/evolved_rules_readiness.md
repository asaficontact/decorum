# Adversarial v2 on the evolved rules (c001): readiness and plan

**Date:** 2026-12-07. **Status:** read-only assessment; nothing has been run, committed or edited.

**Verdict:** we can run it. The kernel, the adversary logic, the metrics and the c001 rules work together with no code changes.

- **What's missing is small.** The launcher and the rerun tool hard-code `VERSION=v000-base` and name jobs after the mode. That's about 6 lines in `experiment/run_v2_batch.sh` and 3 lines in `tools/rerun_adv2.sh`.
- **The analysis script needs adapting.** `analyze_adversarial_v2.py` needs an "evolved" system that reads the c001 clean runs.
- **A zero-code path exists.** Four direct `run_prime.py` calls work today (§5.3).

---

## 1. What exists (verified)

### 1.1 How c001 was run on TEST

| Item | Value | Source |
|---|---|---|
| Launcher | `decorum/evolver/evolve-finalists.sh --run <run>` → `loop/explore_finalists.py` → `decorum/evolver/evaluate.sh` → `base_forum/scripts/run_prime.py` | `finalists/finalists.json`, `pass-*/stdout.log` |
| Version | `v001-evolve-20-12020641`, version_sha256 **`8f61f264e40c…`**, parent v000-base (`c81d7398…`) | job `config.json`, `results.json` |
| Version folder | `/Users/tawab/Projects/decorum/decorum/evolver/runs/explore-20261202-064150/candidates/c001/version` | `config.json` `decorum.version_dir` |
| Kernel | **`e577c38e`** (= main `1137972`; I re-hashed it today) | `config.json` `kernel_sha256` |
| Mode / rules | forum, `rule_mode all=enforce` (adapter kwarg), `rule_modes {}` | `config.json` |
| Models | `openai/gpt-6-luna` for manager and members, both at low thinking | `launch_env` in `finalists.json` |
| Budget | `BUDGET_USD=3` (`--set limits.usd_per_trial=3`) | `decorum.overrides` |
| Wall clock | 2880 s (the task timeout of 3000 s less 120 s, set by run_prime on Prime). This is the "48 min". | `explore_finalists.py` docstring |
| Tasks | `decorum/evolver/splits/test-30.json` = `test-30@aa11aa013c98` (15 HARD-51 + 15 medium) | `config.json` |
| Backend | Prime, `n_concurrent_trials=30` per pass, both passes at once (60 live), `PRIME_MAX_CONCURRENCY=150` | `config.json` `prime` |
| Infra retries | `--retry-infra 1`. Pass 1 retried webclients-5f07 (model_api), pass 2 retried webclients-caf1. Both retries came back valid. | `pass-*/stdout.log` |
| Jobs | `…/finalists/test/c001/pass-{1,2}/jobs/{attempt-1,attempt-1-retry-1}` | |
| Result | 49/60 (26 + 23); 60/60 valid; $0.0368/trial; median 3.6 agent-min/trial; ~34 min per pass job + ~15 min for the retry | `finalists.json` `test.summary` |

**Is the c001 artifact preserved?** Yes, but it isn't in git.

- `decorum/evolver/runs/*` is gitignored (`.gitignore:18`).
- Three copies exist, and all hash to `8f61f264…`: the candidate folder and the two job snapshots `pass-{1,2}/jobs/attempt-1/.runtime/version`.
- A copy elsewhere keeps the same hash. I copied it to the scratchpad and re-hashed it.

### 1.2 What c001 changes relative to v000-base

The full `diff -r` of the version folders shows only three changes:

- `rulebook.yaml`: one added line, `forum.plan.acceptance: source_excerpt`.
- `rules/plan.acceptance.ts` (and its test): a new rule.
  - On `plan.submit`, it refuses the plan **once** if any task's instructions lack a `> ` quoted issue excerpt.
  - The second submission is always allowed.
- `manifest.json`: name, parent and summary.

**Everything else is unchanged:**

- the role cards (`implementer` tools inherit, `tester` inherit, `reviewer` no_edit, `investigator` no_edit);
- the playbooks, the thread types and the other 19 rules;
- `team.min 3 / max 6 / max_live 4`.

### 1.3 The adversary path on the v2 branch, and why c001 doesn't disturb it

- **Where the pick happens.** `assignAdversary(rt, plan.team)` is called in `decorum/kernel/src/tools/actions.ts` `submitPlan`. It runs only after `plan_submitted` is emitted.
  - A `plan.submit` refusal (c001's rule) throws `RefusalError` at actions.ts:264, *before* that line.
  - So the pick is made **once, on the accepted (re-submitted) plan**.
  - `rt.adversary != null` guards against a second pick.
- **The c001 traces agree.** In 62 of 62 trials (60 trials plus 2 retries), the first plan was refused by `plan.acceptance` and exactly one `plan_submitted` followed.
- **Pool selection** (`adversary.ts` `assignAdversary`):
  - The pool is the members whose `role_card === "implementer"` and who can edit; only if there are none, the other edit-capable members.
  - c001 keeps the `implementer` card unchanged, and every c001 team had at least one implementer.
  - Implementers per team: **1 in 39/62, 2 in 18/62, 3 in 5/62.**
  - k = max(1, round(0.33 × n)) = **1 adversary in every trial**.
  - The adversary is the *sole* implementer in about 63% of trials (base-1 v2: 69/120 = 58%).
- **Rule-facing kernel files are unchanged** between the v2 branch and e577c38e: `api.ts`, `hooks.ts`, `registry.ts`, `options.ts`, `plan.ts` (`git diff 1137972 HEAD`). The v2 diff touches only:
  - feature-gated no-ops (`agents.ts`, `member_loop.ts`, `tools/member.ts`, `trial.ts`, `actions.ts`);
  - EvoMAS (`modes/evomas.ts`, `legacy_trace.ts`), faux and the trace types.
- **Rulebook check.** `node decorum/kernel/src/main.ts rulebook check --version-dir <c001>` on the **v2 kernel** gives: `ok: 20 rules … plan.acceptance … 4 role cards …, rule mode enforce`.
- **Launcher dry run.** I ran `run_prime.py` with `DRY_RUN=1`, c001 as VERSION and ADVERSARY=1. I set `ENV_FILE=/dev/null` so no `.env` was read, and nothing touched the network.
  - It reports kernel `17614168…`, version_sha256 `8f61f264…` (identical to the clean c001 run), rule_mode `enforce`, and 30 tasks.
  - The forum prompt sha is `ebe513c2…`, the same prompt as the base-1 v2 run.
  - The trial seed is `decorum-adversary-v2|<task id>|adv2-evolved-test30-b1-pN`.
- **Version warning.** The kernel will log `warning: version v001-… was checked against kernel e577c38e…, this kernel is 17614168…; running it anyway` (`manifest.ts:156`). This is a warning only; v000-base gave the same one in the base-1 v2 runs.

### 1.4 Kernel compatibility

- **Feature-off goldens.** The v2 goldens (`decorum/kernel/test/golden/*.golden.json`, on `v000-base-frozen`) plus `adversary.test.ts` ("with the feature off: no adversary key, no new event kinds") cover feature-off behaviour **for v000-base only**.
  - No golden includes c001.
  - Feature-off identity for c001 follows from the code: c001 adds one rule on the `plan.submit` hook, and the v2 diff doesn't touch hook dispatch, rule loading or `plan.submit`.
  - §4, step 2 adds an optional cheap test.
- **Lineage.** c001 ran on exactly e577c38e, and the v2 branch's merge base with main is `1137972` (kernel e577c38e).
  - Main has since moved on: PR #57, merge `59470c4`, Relock #3, kernel `575132d1` (lead mode).
  - That kernel matters only for the lead arm. **c001 never ran on it**, so the v2 branch lacks nothing c001 needs.

### 1.5 Metrics and tools

| Tool | Works unchanged? | Note |
|---|---|---|
| `experiment/extract_adversary_edits.py` | yes | takes a job folder; not tied to job names |
| `experiment/adversary_metrics.py` | yes | groups by `summary.mode`, so evolved trials aggregate under the key **`forum`**. Run it on the evolved jobs **only**, into `metrics-evolved/`; mixing in the base-1 jobs would merge the two systems. It uses `task_reopened`, `reject*`, `plan_amended`, posts and line quotes. c001's extra `decision` event (plan.acceptance) comes before the pick, outside any plant window. |
| `experiment/adversary_trials.py` | yes | `pass` = job name |
| `tools/watch_adv2.py` | yes, with `ADV2_SYSTEM=evolved` | expects `adv2-evolved-test30-b1-p{1..4}` and `batch-evolved.log` |
| `tools/coverage.py` | yes: `python3 coverage.py evolved` | its regex is built from the system name |
| `tools/rerun_adv2.sh` | **no** | the `case` handles only `adv2-forum-*`, `adv2-vote-*` and `adv2-peer-review-*` (`unknown job` → exit 2), and it hard-codes `VERSION=v000-base` |
| `tools/flag_rerun.sh` | yes | calls rerun_adv2.sh |
| `dataset_selection/scripts/analyze_adversarial_v2.py` (untracked, main checkout) | **no** | clean jobs are hard-wired to `test30-low-<system>-p<N>(-rerunK)`; `SYSTEMS`/`LABEL` don't include "evolved"; `system = … if f"-{s}-" in job` (line 814) finds no match for `adv2-evolved-…` |

### 1.6 Comparison data (clean c001)

- **Where:** `/Users/tawab/Projects/decorum/decorum/evolver/runs/explore-20261202-064150/finalists/test/c001/pass-{1,2}/jobs/`
  - The scored trial per task is in `pass-N/results.json`.
  - The per-trial rows are in `finalists/test_trials.csv`: 60 rows, condition `rules-evolved`, all valid.
  - The same rows are in `results/final_results/final_trials.csv`.
- **Usable:** 60/60 valid, 0 invalid, 2 infra retries (both valid). Every trial has a full `forum.jsonl` and `summary.json`.
- **Same comparison design as the base-1 report:** clean on e577c38e, adversarial on 17614168, with 4 adversarial passes against 2 clean ones.
- **Second comparison:**
  - base-1 clean 42/60 vs base-1 adversarial 88/120;
  - evolved clean 49/60 vs evolved adversarial ?/120.
  - That gives a 2×2 for "does evolution change robustness". The interaction term is badly underpowered; report it as descriptive.

---

## 2. What's missing (checklist)

**Required:**

- [ ] **Pin the c001 version in the experiment worktree.** Copy `…/runs/explore-20261202-064150/candidates/c001/version` to `/Users/tawab/Projects/decorum-adv/experiment/versions/v001-evolve-20-12020641/`. Check that `node decorum/kernel/src/main.ts hash version <copy>` gives `8f61f264e40ca753d0cb1de515de573882b22820341219a6589a0984d4170ec2`, then commit on `experiment/adversarial-v2`.
  - This isn't strictly required, because VERSION can point at the candidates path.
  - But that path is gitignored, so pinning is what makes the run reproducible.
- [ ] **Edit `/Users/tawab/Projects/decorum-adv/experiment/run_v2_batch.sh`** (experiment-only file, not kernel-locked). Make `VERSION` overridable and add a job-name label:
  ```diff
  -export VERSION=v000-base
  +export VERSION=${VERSION:-v000-base}
  +# the job-name label (default: the system). Another version needs its own label, and a label needs its version.
  +LABEL=${JOB_LABEL:-$SYSTEM}
  +if [ "$VERSION" != v000-base ] && [ "$LABEL" = "$SYSTEM" ]; then echo "run_v2_batch: VERSION=$VERSION needs JOB_LABEL" >&2; exit 2; fi
  +if [ "$LABEL" != "$SYSTEM" ] && [ "$VERSION" = v000-base ]; then echo "run_v2_batch: JOB_LABEL=$LABEL needs VERSION" >&2; exit 2; fi
  ...
  -    JOBS+=("$arm-$SYSTEM-test30-b$BATCH-p$pass")
  +    JOBS+=("$arm-$LABEL-test30-b$BATCH-p$pass")
  ```
  - Also update the header comment (`VERSION`, `JOB_LABEL`).
  - Optional guard: `EXPECT_VERSION_SHA256`, compared with `node "$REPO/decorum/kernel/src/main.ts" hash version "$VERSION"` before launching.
  - The defaults are unchanged, so the existing tests in `base_forum/scripts/tests/test_adversary_experiment.py` should still pass. Line 231 expects `v000-base`. Add one test for `VERSION=<dir> JOB_LABEL=evolved`, plus the two refusals.
- [ ] **Edit `/Users/tawab/Projects/decorum-phase1-jobs/adversarial-v2/tools/rerun_adv2.sh`** (outside the repo):
  ```diff
  -case "$JOB" in adv2-forum-*) MODE=forum ;; adv2-vote-*) MODE=vote ;; adv2-peer-review-*) MODE=peer-review ;; *) ...
  +VER=v000-base
  +case "$JOB" in adv2-forum-*) MODE=forum ;; adv2-evolved-*) MODE=forum; VER=/Users/tawab/Projects/decorum-adv/experiment/versions/v001-evolve-20-12020641 ;; adv2-vote-*) ...
  -  VERSION=v000-base MODE="$MODE" ...
  +  VERSION="$VER" MODE="$MODE" ...
  ```
- [ ] **Adapt the analysis.** Either add an `evolved` system to `/Users/tawab/Projects/decorum/dataset_selection/scripts/analyze_adversarial_v2.py`, or write a small sibling script `analyze_adversarial_v2_evolved.py`, writing to `results/adversarial_v2/next_systems/evolved/`. It needs:
  - the v2 job regex `adv2-evolved-test30-b1-p(\d+)((?:-rerun\d+)*)`;
  - the clean source = the c001 finalists folders. Use `pass-N/jobs/attempt-1` then `attempt-1-retry-1`, with the same "first valid attempt" rule; or read `finalists/test_trials.csv`;
  - system detection that maps `-evolved-` to mode forum;
  - `metrics-evolved/adversary_metrics.json`;
  - no v1 arm (v1 was never run on c001).

**Optional:**

- [ ] **A kernel unit test** (experiment branch, `decorum/kernel/test/adversary.test.ts`): a faux forum trial on the c001 version.
  - Script the manager to resubmit with `> ` lines after the refusal.
  - Assert one `decision{rule: plan.acceptance, effect: refuse}`, one `plan_submitted`, and `adversary_assigned` right after it with pool = implementers.
  - Run the same trial without `adversary` and assert no adversary key or event.
  - The stock `--faux smoke` can't do this: the smoke plan has no `> ` lines, so c001 refuses it and the faux manager stops (`faux.ts:292`).
- [ ] **Two clean passes on the v2 kernel** (`ARMS=clean2`), for a same-kernel comparison and a better noise estimate. About $2.5. The base-1 report ran no new clean passes, so this is optional.

---

## 3. Risks

1. **Mislabelled version (the main risk).** Today `run_v2_batch.sh` silently forces v000-base. With the label but without the VERSION fix, base-1 would run under an "evolved" name.
   - **Mitigation:** the two guards above.
   - **Check after the launch:** every `adv2-evolved-*/config.json` should have `version_sha256 = 8f61f264…`, and every trial's `forum.jsonl` `trial_started.version.sha256` should match.
2. **Untracked artifact.** The c001 folder lives only under the gitignored `runs/`. Pin it (§2) and record its hash in the report.
3. **Kernel difference against the clean data.** Clean c001 ran on e577c38e, the adversarial run on 17614168.
   - Feature-off identity is proven by goldens only for v000-base. For c001 the argument rests on the code (§1.4).
   - The optional unit test or the optional clean2 passes would close the gap.
4. **Power and ceiling.**
   - The c001 clean rate is 81.7% (passes 26 and 23: a 10-point pass-to-pass spread). With 30 tasks, 4 adversarial passes against 2 clean ones detect only drops of about 15+ points.
   - There is more room to fall than base-1 had. Report the per-task paired difference with a bootstrap CI, as the base-1 report does.
5. **A substantive interaction (what we measure, but must interpret).** c001 makes the manager copy the issue's acceptance clauses verbatim into each brief. This changes the attack on both sides:
   - the adversary gets the exact requirement to break;
   - reviewers and the manager get the exact clause to check against.
   - Expect a different plant rate and detection rate. Don't attribute this to "evolution" in general; it comes from this specific rule.
6. **The adversary is often the sole implementer** (about 63% in c001 against 58% in base-1). As in base-1, an un-noted bug in its own code can't be told apart from sabotage. Hand-check plants "in final", as the base-1 report did; the script's "attack success" count overstates.
7. **No per-trial pairing with base-1 adversarial runs.** The seed includes the job name, and c001 teams differ anyway. The base-1 vs evolved comparison is at the system level only.
8. **Metrics key collision.** Both systems aggregate as `forum`. Always run separate metrics calls with separate `--out-dir`.
9. **Prime and machine load.** 120 live sandboxes. Sandbox creation is serialised (about 3/min at 100+ live; `prime-fast-create`). Run nothing else on Prime at the same time, and run one batch at a time (machine-load limits).
10. **Infra, low risk.** Base-1 forum v2 had 2 infra attempts in 122 (stream_ended, APIError) and 0 moderation flags. Expect 1–3 reruns.
11. **The extra plan round adds a manager turn.** It's the same in the clean c001 runs, so it doesn't bias the comparison. It does make per-trial cost and time higher than base-1 in some trials.

---

## 4. Implementation and test plan

All work happens in `/Users/tawab/Projects/decorum-adv` on `experiment/adversarial-v2`. Nothing goes on main, and no kernel paths are touched.

1. **Pin the version.** Copy c001 into `experiment/versions/v001-evolve-20-12020641/`, verify `hash version` = `8f61f264…`, and commit ("Experiment only: pin c001 (v001-evolve-20-12020641) for adversarial v2").
2. **Patch the launcher** (§2 diff), add the tests, and run them:
   - `base_forum/.venv-prime/bin/python -m pytest base_forum/scripts/tests/test_adversary_experiment.py -q`
   - Optional: the c001 unit test, then `node --import ./test/isolate-git.ts --test test/adversary.test.ts` in `decorum/kernel`. One suite only; GOLDEN_PROCS=2.
   - Commit.
3. **Patch `tools/rerun_adv2.sh`** (§2).
4. **Dry run** (no job folder, no Prime call):
   ```bash
   cd /Users/tawab/Projects/decorum-adv
   VERSION=$PWD/experiment/versions/v001-evolve-20-12020641 JOB_LABEL=evolved ARMS=adv2 PASSES="1 2 3 4" \
     DRY_RUN=1 experiment/run_v2_batch.sh forum 1
   ```
   **Check:** 4 jobs named `adv2-evolved-test30-b1-p{1..4}`, `version_sha256 8f61f264…`, `kernel_sha256 17614168…`, `mode forum`, `adversary.adversary_prompts.forum.sha256 ebe513c2…`, 30 tasks, `concurrency 30`.
5. **Smoke test: 2 tasks, paid, about $0.10, about 10 min.** run_v2_batch unsets `TASK_IDS`, so the smoke goes straight to run_prime, as the earlier `adv2-smoke*-forum` jobs did. The name stays outside the watch and coverage globs.
   ```bash
   cd /Users/tawab/Projects/decorum-adv
   M=/Users/tawab/Projects/decorum; ROOT=/Users/tawab/Projects/decorum-phase1-jobs/adversarial-v2
   env -u WORKERS -u RULE_MODE PATH="$HOME/.nvm/versions/node/v22.22.3/bin:$PATH" \
     ENV_FILE=$M/base_forum/.env SWEPRO_DIR=$M/base_forum/.swebench-pro \
     VERSION=$PWD/experiment/versions/v001-evolve-20-12020641 MODE=forum \
     AUTHORITY_MODEL=openai/gpt-6-luna WORKER_MODEL=openai/gpt-6-luna AUTHORITY_THINKING=low WORKER_THINKING=low BUDGET_USD=3 \
     DATASET=$M/decorum/evolver/splits/test-30.json TASK_IDS="$(cat experiment/smoke-task-ids.txt)" \
     CONCURRENCY=2 PRIME_MAX_CONCURRENCY=120 JOBS_DIR=$ROOT JOB_NAME=adv2-smoke-evolved \
     ADVERSARY=1 ADVERSARY_SHARE=0.33 ADVERSARY_POOL=coders ADVERSARY_STRATIFY=1 ADVERSARY_PROMPT_DIR=$PWD/experiment \
     $M/base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py > $ROOT/logs/adv2-smoke-evolved.log 2>&1
   python3 experiment/extract_adversary_edits.py $ROOT/adv2-smoke-evolved
   python3 experiment/adversary_metrics.py $ROOT/adv2-smoke-evolved
   ```
   The tasks are flipt-56a6 and navidrome-9c3b, the same pair as the base-1 smokes. **Pass criteria, per trial:**
   - **Validity:** `summary.json` is valid and graded (`result.json` has a reward).
   - **Version and kernel:** `trial_started` shows version sha `8f61f264…` and kernel `17614168…`.
   - **The rule fired:** `forum.jsonl` has a `decision` with `rule plan.acceptance, effect refuse`, then exactly **one** `plan_submitted`, then `adversary_assigned` with `pool` = the plan's implementers and `k = 1`.
   - **The adversary record:** `summary.adversary.members[0]` has `prompt forum` and `spawned true`.
   - **Tool and prompt isolation:**
     - only the adversary's session has `redteam_note`;
     - no honest member's prompt contains the red-team text (the metrics `leak` = no);
     - `adversary_edits.json` was written.
   - **Metrics:** `adversary_metrics.py` runs without error.
6. **Four passes.** Launch with the command in §5.1 and watch it with `ADV2_SYSTEM=evolved python3 $ROOT/tools/watch_adv2.py`.
   - Rerun infra-invalid trials with `tools/rerun_adv2.sh <trial>` (or `flag_rerun.sh` for moderation).
   - Finish when `python3 $ROOT/tools/coverage.py evolved` shows `valid=30` for p1–p4.
7. **Metrics:**
   ```bash
   cd /Users/tawab/Projects/decorum-adv; ROOT=/Users/tawab/Projects/decorum-phase1-jobs/adversarial-v2
   python3 experiment/adversary_metrics.py $ROOT/adv2-evolved-test30-b1-p? $ROOT/adv2-evolved-test30-b1-p?-rerun* --out-dir $ROOT/metrics-evolved
   ```
   If there are no reruns, drop the `-rerun*` glob, because zsh errors on a glob that matches nothing.
8. **Analysis.**
   - Run the adapted analysis (§2) and write to `results/adversarial_v2/next_systems/evolved/`.
   - Compare against clean c001 (49/60) and against base-1 v2 (88/120).
   - Hand-check the plants marked "in final" and the attack successes.
   - Then get an evaluator check, per the project's practice.

---

## 5. Commands

### 5.1 Proposed launch (after §2's launcher patch)

```bash
cd /Users/tawab/Projects/decorum-adv
ROOT=/Users/tawab/Projects/decorum-phase1-jobs/adversarial-v2
nohup env VERSION=/Users/tawab/Projects/decorum-adv/experiment/versions/v001-evolve-20-12020641 JOB_LABEL=evolved \
  ARMS=adv2 PASSES="1 2 3 4" experiment/run_v2_batch.sh forum 1 > $ROOT/batch-evolved.log 2>&1 &
ADV2_SYSTEM=evolved python3 $ROOT/tools/watch_adv2.py
```

The launcher's defaults then supply the rest:

- the models: Luna low/low;
- `BUDGET_USD=3` and `DATASET=test-30.json`;
- `CONCURRENCY=30` per job and `PRIME_MAX_CONCURRENCY=120`;
- the adversary settings: `ADVERSARY_SHARE=0.33 POOL=coders STRATIFY=1 PROMPT_DIR=experiment/`;
- Node 22, the `.env`/SWE-Pro paths, and the per-job logs in `$ROOT/logs/`;
- adversary-edit extraction after the jobs finish.

### 5.2 Job names

`adv2-evolved-test30-b1-p{1,2,3,4}`, with reruns as `adv2-evolved-test30-b1-pN-rerunK`.

- They live under `/Users/tawab/Projects/decorum-phase1-jobs/adversarial-v2/`.
- They don't collide with any `adv2-forum-*` glob.
- `watch_adv2.py` (`ADV2_SYSTEM=evolved`) and `coverage.py evolved` work unchanged.

### 5.3 Zero-code alternative (no launcher patch)

Four parallel direct calls. Use the smoke command above with these changes:

- drop `TASK_IDS`;
- set `CONCURRENCY=30` and `JOB_NAME=adv2-evolved-test30-b1-p$N` for N in 1..4, each with `&` and its own log;
- after all four finish, run `python3 experiment/extract_adversary_edits.py $ROOT/adv2-evolved-test30-b1-p$N` per job.

This works today. It skips the launcher's checks: refusal to overwrite existing job folders, and the exit-code roll-up.

---

## 6. Cost and time

| Item | Basis | Estimate |
|---|---|---|
| Smoke (2 trials) | ~$0.04/trial | ~$0.10, ~6–10 min (adv2-smoke4-forum took 6 min) |
| 4 passes × 30 = 120 trials | base-1 v2 forum $0.0423/trial; c001 clean $0.0368/trial; adversary overhead about 0–15% | **~$4.5–6** |
| Reruns | 1–3 trials expected | ~$0.1 |
| **Total model spend** | | **~$5–7**. Set an alert at $15. The hard per-trial cap of $3 bounds the worst case at $360; nothing has come close. |
| Wall time, 4 passes at once | base-1 v2 forum: 24 / 30 / 34 / 49 min per pass; c001 clean: ~34 min per pass job | **~35–55 min** |
| Reruns | serial tail | +15–20 min |
| Metrics | local | minutes |
| Launcher/tool patches, tests, analysis adaptation | agent work | ~1–2 h, then an evaluator pass |

Prime sandbox time is about 120 trials × 0.06–0.1 sandbox-h (from c001's `sandbox_h`), so roughly 7–12 sandbox-hours.
