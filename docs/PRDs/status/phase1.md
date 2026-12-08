# Phase 1 status

Updated 2026-12-01 (evening). Tags pushed: `phase1-m0`, `phase1-m1`, `phase1-m3` (all merged to `main`). M4 tagged `phase1-m4` (Evolver E6 can start). Kernel RELOCKED at `phase1-m6a.2` (kernel_sha256 e577c38e…, lock commit 92159d5; owner-approved, Evolver lead agreed, before any noise run): K-2 fix, a model call idle 600 s or running past 900 s stops the trial as infra_invalid/model_api. Previous relock `phase1-m6a.1` (c468dc28…, 3bc4524) fixed K-1, limit-ended trials wrongly marked infra_invalid. Only `kernel_sha256` changed in the version manifests; rulebooks and rules unchanged.

**2026-12-08: kernel RELOCKED (#4) on `main`, kernel_sha256 a52541a1…** (lock commit 1403290, PR #59, merge 66a84a3).
- **Approval:** owner-approved; the owner confirmed the Evolver lead agrees.
- **What it adds:** the red-team adversary feature (forum, vote, peer review, evolved rules, lead mode), with run tooling in `experiment/`.
- **Off by default:** a run needs `ADVERSARY=1` and `ADVERSARY_ACK=red-team`. With the feature off, behaviour is identical (goldens, lead feature-off snapshot).
- **Full `test_all.sh`:** green, 0 skips.
- **Manifests:** only `kernel_sha256` changed; version hashes are unchanged.
- **Previous relock:** #3, 575132d1 (lead mode, PR #57).
- **Results:** `docs/experiments/adversarial/` (PR #58).
- **Evolver recommendation:** add `ADVERSARY*` to `collect.py` `UNSET_FOR_LAUNCHER`.

## Milestones
| Milestone | State | Tag |
|---|---|---|
| MC | done | `phase1-contracts` |
| M0 | done 2026-12-01 (PR #12; evaluators: coverage GO, quality GO, re-review GO). Runnable: `test_all.sh` with goldens, prompt corpus, legacy reader snapshots, injectable scheduler. Counts in `baseline-test-counts.md` | `phase1-m0` |
| M1 | **done 2026-12-01** (evaluators: coverage GO; quality NO-GO → fixed → re-review GO). Kernel in `decorum/kernel`, hook bus (7 hooks raised), `node:vm` rule sandbox (synchronous rules, R-16f), registry, `testing.ts`, `v000-base0` rule files, lint + mutation tests, Docker faux smoke passed. Note for M6a: rule `*.test.ts` run natively (unsandboxed) under `node --test`, so the gate's rule_tests step must run in a contained environment | `phase1-m1` |
| M3 | **done 2026-12-01**: version folders (`--version-dir`, manifest, `hash kernel|version|tree`), B-2 upload layout, launcher `VERSION`, job `config.json` `decorum` member, `kernel_exit.json`, viewer versions, retry refuses pre-phase-1 jobs. Prime parts deferred (P1-N1). Docker faux smoke passed on the new layout | `phase1-m3` |
| M4 | **done 2026-12-01**: Forum v2 — base-1 (`v000-base`, 19 rules), all 20 hooks raised, plan and tasks, member lifecycle, requests/defer, routing and notifications, trace schema 2, rule modes (`enforce`, `describe_only`), templates, K-7, shell-edit detection, rename to manager/member; contract PR #30 (fixtures, hook-status). Review NO-GO → fixed (wake limit, model-API validity, spawn failure, crash paths) → re-review GO. Real runs: Docker faux smoke valid; paid ansible-smoke reward 1; partial base-1 hard-20 pass 8/9 valid (provider balance ran out) | `phase1-m4` |
| M6a | **done 2026-12-01**: `new_version.sh`, `lock_kernel.sh`, `generate.sh` stub (cut 2), `check.sh` all steps (rule tests contained: own process group, scrubbed env, macOS sandbox-exec / Linux unshare), corpus (E-8, 470+ pairs), draft guides + hand-written references with the Evolver team's text (Q-M6-8 docs test). **Kernel locked**: `decorum/evolver/kernel.lock` kernel_sha256 `209b4dcf…`, lock commit `d575ac0`. Gate on real `v000-base` exits 0 (checkout and `--workspace` export). No kernel/prompt/contract/gate-script commit may land until the Evolver's test ends | `phase1-m6a` |
| M5 | **done 2026-12-01**: schema-2 readers (viewer, watch.py, summarize.py, trace_schema.py) tested on real kernel trials, the Docker trial and a redacted paid trial; README rewritten (W5.7, commands tested); viewer checklist all 9 items pass — awaiting the owner's signature (`viewer-checklist.md`). W5.5/W5.6 deferred (cuts 3, 1) | — |
| M6b | in progress: `c-star` and `c-open` (W6.7 P1) pass the gate; hashes in `comparison-rulebooks.md`. Waiting: `c-hand` (after the Evolver's noise run), the person's dry run (W6.8, O-3) and the Evolver's agent dry run (E7), then guide revision (W6.6) | `phase1-m6` later |

`test_all.sh` is green on `main` in a clean worktree (no `base_forum/.env` needed).

## Owner decisions (O-5), 2026-12-01
- Cuts 1-3 (P2 items, hand-written references, `analyze_job`/`compare_jobs` on schema 2) and cut 5 (fold M2 into
  M4, no tag `phase1-m2`): deferred, not dropped. Written up in
  `docs/PRDs/phase-1-kernel-rules-rulebook/future-work/`.
- Cut 4 (Prime): test with local runs first; Prime support is needed after one evolution run works locally.
  Written up in `future-work/prime-support.md`.
- Schedule fallback: **pilot**.
- Capability cuts 6-8: none taken.

## Benchmarks (owner-approved, cap $50)
- 2026-12-01 (final): base-1 on the Oct hard-20 set, all 20 graded: **14/18 valid passed (77.8%)**; 16/20 (80%) counting the 2 trials K-1 wrongly marked invalid (both reward 1; fixed in `phase1-m6a.1`). base-0 Oct 30: 12/16 graded (75%); on the 16 graded in both, 12 vs 12. Spend $35.87 of the $50 cap. Confounds: 9 trials ran an earlier M4 kernel; base-0 ran on Prime with different models/limits. Issues seen: K-2 no per-call model timeout (one 31-min hang; fixed in `phase1-m6a.2`); K-3 a task close doesn't wake dependent owners (by spec F-25; a rule-evolution target); R-1 `task.start: any` lets reviewers start early. Details: orchestrator notes `base1-hard20-results.md`.
- 2026-12-01 (Luna on Prime): base-1 (v000-base, kernel e577c38e) on the Oct hard-20 with `openai/gpt-6-luna` (manager max, members high), all 20 at once on Prime: **18/20 solved (90%)**, all 20 valid and graded (2 NodeBB regraded via `--regrade` after the Redis `appendonlydir` apply fix; 2 image-build failures rerun). Model cost $3.73 total ($0.19/trial). Prime sandboxes (1 CPU/4 GB/10 GB): agent 13,759 s, verifier 698 s, regrade 121 s. Main pass wall-clock 34.5 min incl. one-time image imports; slowest trial 24.5 min agent time. Jobs: `decorum-phase1-jobs/luna-prime-hard20-20261201` (+ `-rerun`). Runner: PRs #40 (Luna models file), #41 (Prime port), #42 (follow-ups).
- 2026-12-02 (TEST baselines, Luna low/low, 2 passes on Prime): new 70-task split (35 HARD-51 + 35 medium, even mix; `decorum/evolver/splits/`, chosen in `dataset_selection/`). On TEST-30, pooled solve rate (task-bootstrap 95% CI): forum base-1 70% (57-82), majority vote 63% (48-77), peer review 65% (50-80); pass@2 87% / 77% / 77%; not significant (exact McNemar p 0.48 / 0.63). $/solved trial $0.063 / $0.052 / $0.204. 7/180 trials hit OpenAI-side failures (stream hangs, moderation refusals) and were rerun. Results independently re-derived from the run logs; figures and data in `results/baseline/` (git-ignored). Luna medium on all 70: 87.1% ($0.10/trial), same as max/high.
- 2026-12-02 (tooling): Prime runner on the phase 1 kernel (PRs #41, #42, #45, #47, #48: version folders, Luna models file, --regrade, --oracle, PRIME_MAX_CONCURRENCY with batch admission, build-failure = graded 0); per-agent verified system prompts in trials (#49); defaults Luna low/low (#52); test_all temp cleanup + clean_tmp.sh (#53). No kernel change, lock stays phase1-m6a.2 (e577c38e).

- 2026-12-01: pier-launch now loads the adapter of its own tree (PR #34); fixed the Evolver's Q-E6-3 old-runtime trap.

## Requests to the Evolver team
- **P1-N1 (notice, 2026-12-01): Prime deferred.** By owner decision the `run_prime.py` launcher obligations of
  `contracts/cli.md` section 7 (W3.4, the Prime parts of W3.7, W3.9 and W4.24) do not arrive at `phase1-m3`/`m4`;
  they land after one evolution run works locally. Contract text unchanged. Please plan on `evaluate.sh
  --backend local` and `faux` until then. `run_prime.py` keeps today's behaviour. Details:
  `docs/PRDs/phase-1-kernel-rules-rulebook/future-work/prime-support.md`.
- **P1-N2 (notice, 2026-12-01): generated references deferred.** `decorum/evolver/generate.sh` will be a stub (exit
  2) in the lock, so the seven hash-locked paths stay as frozen. Guide 04 / references are hand-written.
- **P1-N5 (notice, 2026-12-01): rule tests coupled to base values.** Six single value changes fail gate step 7 unless the candidate edits the matching built-in test (list in `comparison-rulebooks.md`); workaround: set the value under a thread type the test doesn't check. Asked whether you want a fix before the noise run (would touch v000-base and possibly relock).
- **P1-N6 (notice, 2026-12-01): `agent/final.diff` per trial** (Evolver request; PR #37, adapter only, no relock). Each trial now writes the team's patch against its base commit and `agent/final_diff.json` (base/head sha, bytes, truncated at 5 MB, files, gitlinks, kernel ok/failed/cancelled) before the verifier runs. Best effort; not yet in `contracts/layouts.md`. Also: the Evolver's container `check.sh` EACCES was a Docker Desktop bind-mount quirk; fix is `TMPDIR=/tmp` in the container, no `check.sh` change.
- **P1-N4 (notice, 2026-12-01): rule code is synchronous (R-16f).** The sandbox rejects rule files containing
  `async`/`await` or `import()` (load error naming the file) and offers no `Promise` global, because a timeout in a
  promise job aborts the Node process. Every v900-fixture rule loads unchanged. Please make sure the proposer
  prompt/guides and any generated rules follow this; guide text will say it (M6a draft guides).
- **P1-N3 (notice, 2026-12-01): pilot protocol** chosen by the owner (3 noise passes, 3 rounds, minimal validation,
  2 test arms; cap $600). Owner signature on the deviation is the owner's to give.

## Requests from the Evolver team
Answers to `docs/PRDs/status/evolver.md` "Requests to phase 1" (read 2026-12-01 at `origin/evolver/main`).

| Id | Decision | Where / when |
|---|---|---|
| R-E-1 | **Delivered on `phase1/main` (PR #17, 2026-12-01)**; reaches `main` with `phase1-m1` (or earlier on request). Accepted: `run_baseline.sh` with `DRY_RUN=1` exits after printing its plan, before `command -v pier`, `docker info` and the clone | With W3.5/W3.9, done early on its own branch after M0 (does not touch the kernel) |
| R-E-2 | Contract PR `contract/launcher-dry-run-stop` (being opened 2026-12-01) also amends the §7.2 dry-run wording to what R-E-1 implemented; needs your `APPROVED (Evolver lead)`. Accepted for `run_baseline.sh`: a stop file in the job folder that stops new trials from starting; exact name and contract text proposed as a `contract/launcher-stop` PR (section 7 of `cli.md` changes), for your `APPROVED (Evolver lead)`. The `run_prime.py` half is deferred with Prime (P1-N1) | Proposal with the W3.9 branch |
| R-E-3 | Deferred with Prime (P1-N1): recorded in `future-work/prime-support.md` | When Prime support lands |
| R-E-4 | **Delivered on `phase1/main` (PR #17)**: `base_forum/tasks/datasets/swebench-pro-v2-all.json` (642 ids, ref `swebench-pro-v2-all@8d70f3cb6704`), `datasets.py save --dir`, `upgrade`, all files upgraded; the SWE-bench Pro revision (scaleapi/SWE-bench_Pro-os `v2/tasks` commit `66f92766bba642462d4bbe5479e83f91f9211862`, v2.0.0) is in the file's `description` because the frozen schema has `additionalProperties:false` (a structured `source` member would need a contract change; say if you need it). Accepted: `swebench-pro-v2-all` and `datasets.py save --dir` (and `upgrade`), with the SWE-bench Pro dataset revision recorded in the file (an additive `source` member if the frozen format allows it, otherwise beside the file; settled in the W3.9 PR) | W3.9, early branch after M0, before `phase1-m3` |
| R-E-5 | Accepted: `decorum/versions/v000-base0/` exists from M1 (W1.6) and gains its manifest at M3 (W3.2) | M1, M3 |
