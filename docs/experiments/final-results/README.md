# Final TEST results: five systems on the same 30 held-out tasks, 4 passes

> **Copy of `results/final_results/` from the owner's machine (2026-12-09).** Paths such as `../baseline/`, `../rules-arm/`, `../prompt-arm/` and `../final_results-2pass.zip` refer to that `results/` folder, which isn't in the repo. The scripts in `scripts/` read the local job folders, so they are here to read, not to run. The red-team results that use these clean runs as their baseline are in [`../adversarial/`](../adversarial/README.md).

Same analysis and charts as `../baseline/`, with two more conditions:

- **Evolved rules (c001):** the forum with the rules version the Evolver picked (rules arm, `../rules-arm/`).
- **Lead + subagents (base):** the prompt arm's system at its unchanged base version. Its Evolver run accepted no candidate, so there is no evolved version (`../prompt-arm/`).

All conditions: 30 SWE-bench Pro TEST tasks (15 HARD-51, 15 medium), GPT-6 Luna at low reasoning for every agent, 4 passes (passes 1–2 on 2026-12-02, passes 3–4 on 2026-12-09, each on the system's original kernel), Prime Intellect, $3 and 48 minutes per trial, the same grader. The published 2-pass version is kept in `../final_results-2pass.zip`.

| condition | solved / valid | solve rate (task bootstrap 95%) | p1 | p2 | p3 | p4 | pass@2 (est.) | pass@4 | hard | medium | $/trial | median min |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Forum base-1 | 83/120 | 69.2% (57%–81%) | 18/30 | 24/30 | 21/30 | 20/30 | 82% | 27/30 | 55% | 83% | $0.043 | 5.0 |
| Majority vote | 71/120 | 59.2% (46%–72%) | 22/30 | 16/30 | 15/30 | 18/30 | 73% | 25/30 | 48% | 70% | $0.031 | 3.6 |
| Peer review | 75/120 | 62.5% (48%–76%) | 17/30 | 22/30 | 18/30 | 18/30 | 74% | 23/30 | 45% | 80% | $0.131 | 5.4 |
| **Evolved rules (c001)** | **98/120** | **81.7% (68%–93%)** | 26/30 | 23/30 | 25/30 | 24/30 | 86% | 26/30 | 68% | 95% | $0.039 | 4.1 |
| Lead + subagents (base) | 87/120 | 72.5% (58%–85%) | 22/30 | 21/30 | 23/30 | 21/30 | 81% | 26/30 | 58% | 87% | $0.015 | 1.7 |

pass@2 (est.) is the unbiased estimate from 4 passes (the mean over the 6 pass pairs); pass@4 is solved in any of the 4 passes.

Paired comparisons. Primary: per-task difference of the 4-pass means (30 tasks), task bootstrap 95% CI, exact sign-flip p, Holm over the three planned comparisons with the baselines. Secondary: exact McNemar on the 120 matched (task, pass) pairs. It treats a task's passes as independent, so it overstates significance.

| | A − B (95% CI) | tasks A higher / B higher | sign-flip p | Holm p | only A / only B (pairs) | McNemar p |
|---|---|---|---|---|---|---|
| Evolved rules (c001) vs forum base-1 | +12.5 pts (+1.7 to +24.2) | 9 / 1 | 0.049 | 0.049 | 23 / 8 | 0.011 |
| Evolved rules (c001) vs majority vote | +22.5 pts (+10.0 to +35.0) | 15 / 3 | 0.002 | 0.005 | 32 / 5 | < 0.001 |
| Evolved rules (c001) vs peer review | +19.2 pts (+9.2 to +30.8) | 12 / 1 | 0.002 | 0.005 | 27 / 4 | < 0.001 |
| Evolved rules (c001) vs lead + subagents | +9.2 pts (+0.0 to +20.0) | 7 / 4 | 0.131 | – | 17 / 6 | 0.035 |
| Lead + subagents (base) vs forum base-1 | +3.3 pts (−7.5 to +14.2) | 9 / 4 | 0.660 | – | 18 / 14 | 0.597 |

Pass-block drift (passes 3–4 minus passes 1–2, per task; Cochran's Q over the 4 passes):

| condition | p1–2 | p3–4 | change, points (95% CI) | sign-flip p | Cochran's Q (p) |
|---|---|---|---|---|---|
| Forum base-1 | 70.0% | 68.3% | −1.7 (−11.7 to +10.0) | 1.000 | 5.00 (0.172) |
| Majority vote | 63.3% | 55.0% | −8.3 (−20.0 to +3.3) | 0.307 | 7.04 (0.071) |
| Peer review | 65.0% | 60.0% | −5.0 (−18.3 to +8.3) | 0.637 | 4.12 (0.249) |
| Evolved rules (c001) | 81.7% | 81.7% | +0.0 (−6.7 to +6.7) | 1.000 | 3.75 (0.290) |
| Lead + subagents (base) | 71.7% | 73.3% | +1.7 (−11.7 to +15.0) | 1.000 | 1.14 (0.768) |

In short:
- **Evolved rules (c001)** have the highest solve rate: 81.7% pooled over 4 passes (98/120 trials; task-bootstrap 95% CI 68%–93%).
- Per-task paired test (primary): evolved rules beat forum base-1, majority vote and peer review after the Holm correction over the three planned comparisons (forum base-1 +12.5 points (95% CI +1.7 to +24.2; p = 0.049, Holm p = 0.049); majority vote +22.5 points (95% CI +10.0 to +35.0; p = 0.002, Holm p = 0.005); peer review +19.2 points (95% CI +9.2 to +30.8; p = 0.002, Holm p = 0.005)). Against forum base-1 the result is fragile: any single trial going the other way (one of evolved rules' solves becoming a failure, or one of forum base-1's failures becoming a solve; 135 such flips) moves p above 0.05 (up to 0.094), and dropping one task can give p = 0.094. Keeping the discarded infra originals' grades instead of their reruns gives +12.5 points, p = 0.041.
- Against lead + subagents the gain is +9.2 points (95% CI +0.0 to +20.0; p = 0.131), not significant.
- The gain is mostly reliability, not reach: evolved rules solve a task in all 4 passes on 21 of 30 tasks against 13 for forum base-1, and agree with themselves across all 4 passes on 83% of tasks (forum 53%). Reach is about the same: pass@4 26/30 against 27/30, and pass@2 (est.) 86% against 82%.
- Lead + subagents is about as accurate as forum base-1 (+3.3 points (95% CI −7.5 to +14.2; p = 0.660)) at 35% of its cost per trial and 34% of its median time.
- No significant drift between the two pass blocks a week apart: the largest change from passes 1–2 to 3–4 is majority vote −8.3 points (p = 0.307; 95% CI −20.0 to +3.3), and the smallest Cochran's Q p is 0.071 (majority vote). With 30 tasks the test has little power: it could miss changes of up to about 20 points.

All ten pairs, pass@k by class, process measures by block, infra reruns and the per-job provenance are in `final_results.md`; the page is `final-results.html`.

## Files

| file | what |
|---|---|
| `final-results.html` | the report page: summary, paired comparisons, pass@k, drift, every chart, task matrix, caveats |
| `01`–`09` `.png`/`.svg` | solve rate with CI and the 4 single passes, pooled vs pass@2 (est.) vs pass@4, cost per trial, cost per solve, agent time, agents, hard vs medium (pooled; pass@2 est. with pass@4 ticks), task matrix with one square per pass |
| `10-paired-differences` | per-task paired differences of evolved rules and lead + subagents against every other condition |
| `final_results.json` | every number behind the charts: summary per condition (per pass, per block, pass@k, agreement), drift, per-task matrix with each pass, all paired stats, infra replacements, per-job provenance, source folders |
| `final_results.md` | the tables |
| `final_trials.csv`, `final_trials_all.csv` | the 600 graded trials used (one per task, condition and pass), and every attempt including the discarded infra failures (with `trial_dir`) |
| `scripts/` | `analyze_final.py`, `make_figures_final.py`, `build_report_final.py` (also writes this README). They reuse phase 1's trial reader and statistics unchanged and don't modify phase 1's scripts |

Rebuild: `cd /Users/tawab/Projects/decorum/results/final_results && uv run --no-project --with pandas python scripts/analyze_final.py && uv run --no-project --with pandas --with matplotlib python scripts/make_figures_final.py && python3 scripts/build_report_final.py`. `analyze_final.py` stops if any job's `config.json` records a kernel, version or runtime other than its condition's.

## Verification

Passes 1–2: two independent auditors recomputed every number from the raw trial folders with their own code (reward, validity, cost, time, calls and agents per trial; dedupe of the infra reruns; Wilson CIs, bootstraps and McNemar; the per-task matrix). Everything matched phase 1's published `../baseline/test_baselines.json` and the arms' own CSVs, and costs were re-summed from every session log.

Passes 3–4: every job's `config.json` was checked against the expected kernel / version / runtime (forum, vote, peer review e577c38e / c81d7398 / 8d6e781e; evolved rules e577c38e / 8f61f264 / b756e102; lead + subagents 575132d1 / ed1e8294 / 1f22a202). An independent audit (`audit_4pass.md`) then recomputed every number of the 4-pass analysis from the raw trials (617 attempts, 600 valid) with its own loader and statistics: tables, JSON, CSVs, HTML and figures all reproduce, and passes 1–2 reproduce the published 2-pass numbers exactly.

## Raw data

- Baselines: `/Users/tawab/Projects/decorum-phase1-jobs/test30-low-{forum,vote,peer-review}-p{1,2,3,4}` (+ `-rerun*`, including nested reruns such as `-p3-rerun2-rerun1`)
- Evolved rules, passes 1–2: `/Users/tawab/Projects/decorum-phase1-jobs/rules-arm-explore-20261202-064150-finalists/test/c001/pass-{1,2}/jobs/` (durable copy of `decorum/evolver/runs/explore-20261202-064150/finalists/test/c001`; `diff -rq` is empty)
- Evolved rules, passes 3–4: `/Users/tawab/Projects/decorum-phase1-jobs/clean-p34-evolved-c001/pass-{3,4}/jobs/`
- Lead + subagents, passes 1–2: `/Users/tawab/Projects/decorum-phase1-jobs/prompt-arm-explore-20261202-085054-finalists/test/c000/pass-{1,2}/jobs/` (durable copy of the decorum-lead run folder; `diff -rq` is empty)
- Lead + subagents, passes 3–4: `/Users/tawab/Projects/decorum-phase1-jobs/clean-p34-lead-c000/pass-{3,4}/jobs/`
- Every job folder read: `final_results.json` → `sources` (37 jobs) and `provenance`.
