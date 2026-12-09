# Independent audit: 4-pass final results (2026-12-09)

Scope: `final_results.json`, `final_results.md`, `final-results.html`, `README.md`, PNGs 01–10, `final_trials.csv`, `final_trials_all.csv`.

Method: I wrote my own loader and statistics (scratch scripts, not the report's `analyze_final.py` or phase 1's `trial_row`):

- **Job discovery:** jobs found by glob from the raw folders (`test30-low-{sys}-pN*` with nested reruns; `attempt-1*` for evolved and lead).
- **Validity, applied as specified:** `result.json` has `verifier_result.rewards.reward`, there is no `exception_info`, and `summary.json` validity is not `infra_invalid`.
- **Statistics:** my own bootstrap (20k resamples, different seeds), full-enumeration exact sign-flip, exact binomial McNemar, Holm, Cochran's Q (chi² df 3), and the unbiased pass@k.

**Verdict: no blocking or high-severity issues.** Every number in the tables, JSON, CSVs, HTML and figures reproduces from the raw trials. Bootstrap CI endpoints differ only by Monte Carlo noise. Three narrative statements need rewording (medium). The rest is low-severity polish.

---

## Issues by severity

### Medium

**M1. "Medium tasks are near ceiling … so the comparison rests mainly on the 15 HARD-51 tasks" is not supported for the pooled comparison.**

The statement appears in the HTML caveat "Medium tasks are near ceiling". It holds for reach (pass@4 is 93–100% on medium). It does not hold for the pooled solve-rate gains, which come about equally from both classes:

| comparison | gain on hard tasks (trials of 60) | gain on medium tasks (trials of 60) | pooled, hard vs medium |
|---|---|---|---|
| evolved vs forum | +8 (41 vs 33) | +7 (57 vs 50) | 68% vs 55%; 95% vs 83% |
| evolved vs vote | +12 | +15 | |
| evolved vs peer review | +14 | +9 | |

Of the 9 tasks where evolved beats forum, 3 are medium (NodeBB-be43cd, element-web-776ffa, vuls-1832b4).

*Fix:* "Medium tasks are near ceiling on reach (pass@4 93–100%), but not on single-run accuracy (pooled 70–95%); the pooled gains of evolved rules come about equally from medium and HARD-51 tasks."

**M2. "No system drifted between the two pass blocks" overstates a non-significant result.**

The statement is in the README's "In short", the HTML `short` bullet 6 and the drift note. The numbers are right: the largest change is vote −8.3 (sign-flip p 0.307). But:

- the test has low power: vote's 95% CI is −20.0 to +3.3 and peer review's is −18.3 to +8.3;
- vote's Cochran's Q p is 0.071;
- vote's passes went 22 → 16 → 15 → 18.

*Fix:* "No significant drift between the two blocks (largest change: majority vote −8.3 points, p = 0.307; Cochran's Q p ≥ 0.071). With 30 tasks the test could miss changes of up to about ±20 points."

**M3. Quantify how fragile evolved vs forum is.**

The claim is correct and reproduces exactly: +12.5 points, 9 vs 1 tasks, sign-flip p = 0.048828 (= 50/1024 over 10 non-zero tasks), Holm p 0.049, McNemar 23/8, p 0.0107. The report already calls it "fragile". What it doesn't say:

- **Any single adverse trial flips the result.** There are 135 adverse single-trial flips: one of evolved's 98 solves becoming a failure, or one of forum's 37 failures becoming a solve. Each one pushes p above 0.05 (worst case 0.094).
- **Dropping one task can too.** Leaving out openlibrary-630221 gives p 0.094.

*Fix:* add to the significance caveat: "A single trial going the other way, or dropping one task, moves p above 0.05."

### Low

**L1. Bootstrap CI endpoints depend on the seed by one grid step.** With 30 tasks × 4 passes the grid is 0.83 points. Values that change with the seed:

| quantity | reported | seed range |
|---|---|---|
| forum rate, lower bound | 57% | 55.8 or 56.7 |
| evolved vs forum, upper bound | +24.2 | +23.3 or +24.2 |
| forum vs peer review, lower bound | −7.5 | −6.7 or −7.5 |
| lead vs peer review, lower bound | −1.7 | −2.5 or −1.7 |
| lead drift, upper bound | +15.0 | +13.3 or +15.0 |

These are not errors. Optionally state the seed and the number of resamples, or use 50k resamples.

**L2. `final_results.json` is not strict JSON.** It contains 16 bare `NaN` tokens, all in `replacements[].attempts[].infra`, where pandas NaN marks "no infra reason". Python reads them; `JSON.parse` and strict parsers reject them. The HTML is unaffected, because `NaN` is a valid JS literal there. *Fix:* write `null`.

**L3. "Passes 3–4 were run on the exact checkouts of passes 1–2" is literally inaccurate.** The `version_dir` paths differ between blocks:

- base systems: `decorum-phase1` vs `decorum-clean-base`;
- evolved: the Evolver run's `candidates/c001/version` vs `…finalists/version-c001`;
- lead: `decorum-lead/…/runs/…/c000/version` vs `decorum-clean-lead/…/v001-lead-base`.

Everything that matters is identical per system across blocks: kernel, version, runtime and runner sha256, pi 0.85.1, prime SDK 0.5.1, and the `limits.usd_per_trial=3` override. *Fix:* "on fresh checkouts with identical kernel, version, runtime and runner hashes."

**L4. In figure 05 (agent time), the median label sits next to the p90 tick, far from the bar.** For example, "5.0 min" is printed at about 14 min. *Fix:* put the median label at the bar end and "p90" at the tick.

**L5. In figure 01, two markers are hidden.** Peer review's passes 3 and 4 are both 18/30, so the two diamonds overlap and only one is visible. *Fix:* jitter them, or note it in the caption.

**L6. Figure 06's caption says "per task"; the measure is per trial.** The PNG also doesn't carry the HTML caveat that evolved counts listed-but-unstarted slots. Started agents average 4.03, against 4.09 listed; I confirmed 6 trials have unstarted slots.

**L7. The infra cause wording is only partly corroborated.**

- All 17 infra-invalid trials have `infra_reason = model_api`.
- 5 originals ended in `model_call_timeout`, 2 in `error`, and the rest finished normally but were flagged.
- Logs show "stream" or "timeout" for 9 trials and "flagged" for 1.

"Several unsolved originals ended in model-call timeouts" is true (5). The "moderation refusal" cause is supported by only one log hit.

**L8. Figure 08:** evolved's medium label "100%" touches the pass@4 tick at 100. Cosmetic.

**L9. README "Verification":** the passes 3–4 paragraph says "spot-checked". It can now cite this full recomputation.

---

## Rerun replacements and the "lean toward the baselines" claim

No sentence in the deliverables says this. The HTML caveat only lists the transitions, and they are correct:

- 6 replacements went from unsolved to solved: peer review p3, p4, p4; evolved p2; vote p1, p4.
- 1 went from solved to unsolved: evolved p1.

**The data support the claim for vote and peer review, not for forum.** Compared with keeping the discarded originals' grades, the replacements changed solved counts as follows:

| system | change |
|---|---|
| vote | +2 (69 → 71) |
| peer review | +3 (72 → 75) |
| forum | 0 |
| evolved | 0 net (+1 −1) |
| lead | no reruns |

So the replacements lean toward vote and peer review, which makes evolved's margins over them conservative:

| comparison | reported | with originals' grades |
|---|---|---|
| vs vote | +22.5, p 0.0024 | +24.2, p 0.0013 |
| vs peer review | +19.2, p 0.0017 | +21.7, p 0.0009 |
| vs forum | +12.5, p 0.049 | +12.5, p 0.041 |

For evolved vs forum the replacements are neutral to slightly unfavourable to evolved.

Reruns were triggered by the failure flag: every rerun cell has an infra-invalid original, and no (task, pass) cell has more than one valid trial, so there was no cherry-picking among valid trials. 16 of 17 reruns were valid; the invalid one is peer review p3 element-web-772, which was rerun again and is now valid. Infra originals per pass are forum 0/1/0/0, vote 1/0/0/2, peer review 2/3/2/3, evolved 1/1/0/0 and lead 0, all as reported.

---

## What I verified (all match unless noted)

**Raw data**
- 37 jobs, 617 attempts, 0 unfinished.
- 600 valid (one per task, system and pass, so 120/120 cells for each system) and 17 infra-invalid.
- Reward from `result.json` equals `verifier/reward.json` in every trial; there are no `regrade/` folders and all rewards are binary.
- My spec validity rule and the report's (`summary.valid` and a reward exists) agree on all 617 attempts.
- `final_trials.csv` (600 rows) and `final_trials_all.csv` (617 rows) match my selection row by row: `trial_dir`, reward, cost and validity.

**Kernel and version consistency.** All 37 `config.json` files match their condition, at the top level and in the `decorum.*` hashes:

| systems | kernel / version / runtime |
|---|---|
| base systems (17 jobs) | e577c38e / c81d7398 / 8d6e781e |
| evolved (6 jobs) | e577c38e / 8f61f264 / b756e102 |
| lead (4 jobs) | 575132d1 / ed1e8294 / 1f22a202 |

- Every job also matches on model, thinking (low/low), budget ($3), dataset `test-30@aa11aa013c98`, `rule_mode` enforce and mode.
- Runner hashes are identical across blocks (825c83a8 base, f5bfb1ad evolved, b97b5891 lead).
- The per-trial `summary.json` kernel and version match wherever they are recorded (the forum-mode schema). The vote, peer-review and lead summaries don't record them.
- Creation dates: 2026-12-02 for passes 1–2 and 2026-12-09 for passes 3–4.

**Per-system numbers**

| | forum | vote | peer review | evolved | lead |
|---|---|---|---|---|---|
| solved / 120 | 83 | 71 | 75 | 98 | 87 |
| p1 / p2 / p3 / p4 | 18/24/21/20 | 22/16/15/18 | 17/22/18/18 | 26/23/25/24 | 22/21/23/21 |
| pass@2 (est.) [pair range] | 81.7 [73–90] | 72.8 [63–80] | 74.4 [70–77] | 86.1 [83–87] | 80.6 [77–83] |
| pass@3 | 86.7 | 79.2 | 76.7 | 86.7 | 84.2 |
| pass@4 | 27 | 25 | 23 | 26 | 26 |
| unanimous over 4/4 | 16 | 15 | 17 | 25 | 21 |
| pairwise agreement | 75 | 73 | 76 | 91 | 84 |
| hard / medium pooled | 55/83 | 48/70 | 45/80 | 68/95 | 58/87 |

The hard and medium pass@2 and pass@4, the histograms of solves out of 4, $/trial, $/solve (with and without failed attempts), median and p90 minutes, calls, agents and started agents, and all the per-block process measures also match.

Programmatic comparison: zero mismatches between `final_results.json` and my values. The `D` object embedded in the HTML equals `final_results.json` in every key. The per-task pass vectors behind the HTML matrix and figure 09 match my matrix (0 mismatches).

**Paired comparisons.** All 10 pairs match on difference, tasks A higher / B higher / tied, sign-flip p, pairs (only A / only B / both / neither) and McNemar p. The Holm values are 0.0051 for vote and peer review and 0.0488 for forum.

**Drift.** All five systems match on block rates, block pass@2, change, tasks up / down, sign-flip p, and Cochran's Q with its p (5.00/0.172, 7.04/0.071, 4.12/0.249, 3.75/0.290, 1.14/0.768).

**2-pass reproduction**
- Passes 1–2 reproduce `final_results-2pass.zip`. All 300 rows match on reward, cost, duration and calls. Only `trial_dir` differs for evolved and lead, which now point at the durable copies in `decorum-phase1-jobs`.
- Solved: 42, 38, 39, 49 and 43 of 60.
- Either-pass solves: 26, 23, 23, 26 and 23 of 30.
- Agreement: 67, 73, 77, 90 and 90%. The HTML sumnote quotes these correctly.
- Hard/medium, $/trial, median minutes, calls and McNemar counts and p-values for the 5 evolved and lead comparisons all match.

**Narrative.** Every number in the README "In short", the HTML `short` bullets and the caveats checks out:
- 35% of the cost (0.0151/0.0431) and 34% of the median time (1.71/5.01);
- single-pass swings of 17–23 points for the baselines, 10 for evolved and 7 for lead;
- 21 vs 13 tasks solved in all 4 passes;
- HARD pass@4 11/15 vs 12/15;
- $0.048 vs $0.062 per solve;
- the smallest baseline-vs-baseline p is 0.236;
- plan.acceptance refused exactly once (refuse 1, allow 1) in all 120 valid evolved trials;
- 6 evolved trials have unstarted slots (4.03 vs 4.09 agents);
- 600 of 600 cells; 37 jobs (`sources` per condition 5+7+15+6+4).

**Leftover 2-pass wording.** None. "either of passes 1–2" appears only in the explicit historical note, and "/60" only in block-level drift cells and the c004 note, both correct. No "60 trials" or "pass@2 = either pass".

**Figures 01–10.** I viewed all ten. Values, CIs, per-pass markers, pass@2 whiskers, ticks, class bars, the task matrix and the paired intervals all match the data. All are readable. Layout nits are listed in L4–L6 and L8.

**Not verified (outside the raw trials given):**
- the c001 / c004 / c007 validation scores and c004's TEST 49/60;
- the forum medium and max/high reference columns;
- the definition "HARD-51 = failed by ≥2 of 5 frontier families".
