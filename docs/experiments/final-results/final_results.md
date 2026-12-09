# Final TEST comparison (30 tasks, GPT-6 Luna low/low, 4 passes, Prime Intellect)

Passes 1–2 ran on 2026-12-02, passes 3–4 on 2026-12-09, each on the original kernel. Pooled rate: solved / valid trials over all passes. pass@2 (est.): unbiased estimate from the 4 passes, with the range over the 6 pass pairs. pass@4: solved in any pass. Agreement: tasks with the same outcome in all 4 passes / mean over the 6 pass pairs.

| condition | valid/cells | solved | solve rate (Wilson 95%) | task bootstrap 95% | p1 | p2 | p3 | p4 | pass@2 (est.) [pair range] | pass@4 | hard | medium | $/trial | $/solve | time median (p90) | calls | agents | agreement 4/4 · pairwise |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Forum base-1 | 120/120 | 83 | 69.2% (60–77) | 57–81 | 18/30 | 24/30 | 21/30 | 20/30 | 81.7% [73%–90%] | 27/30 (90.0%) | 55% | 83% | $0.043 | $0.062 | 5.0 (13.9) min | 127 | 4.1 | 53% (16/30) · 75% |
| Majority vote | 120/120 | 71 | 59.2% (50–68) | 46–72 | 22/30 | 16/30 | 15/30 | 18/30 | 72.8% [63%–80%] | 25/30 (83.3%) | 48% | 70% | $0.031 | $0.053 | 3.6 (10.7) min | 76 | 6.0 | 50% (15/30) · 73% |
| Peer review | 120/120 | 75 | 62.5% (54–71) | 48–76 | 17/30 | 22/30 | 18/30 | 18/30 | 74.4% [70%–77%] | 23/30 (76.7%) | 45% | 80% | $0.131 | $0.210 | 5.4 (13.0) min | 149 | 19.0 | 57% (17/30) · 76% |
| Evolved rules (c001) | 120/120 | 98 | 81.7% (74–88) | 68–93 | 26/30 | 23/30 | 25/30 | 24/30 | 86.1% [83%–87%] | 26/30 (86.7%) | 68% | 95% | $0.039 | $0.048 | 4.1 (13.5) min | 115 | 4.1 | 83% (25/30) · 91% |
| Lead + subagents (base) | 120/120 | 87 | 72.5% (64–80) | 58–85 | 22/30 | 21/30 | 23/30 | 21/30 | 80.6% [77%–83%] | 26/30 (86.7%) | 58% | 87% | $0.015 | $0.021 | 1.7 (4.3) min | 32 | 3.6 | 70% (21/30) · 84% |

valid/cells counts valid graded trials against the 120 expected (task, pass) cells; a cell without a valid trial is missing.

## pass@k by task class (unbiased estimate from 4 passes, mean over tasks; pass@1 equals the pooled rate when every cell is present)

| condition | pass@1 | pass@2 | pass@3 | pass@4 | hard pass@2 | hard pass@4 | medium pass@2 | medium pass@4 | tasks by solves out of 4 |
|---|---|---|---|---|---|---|---|---|---|
| Forum base-1 | 69.2% | 81.7% | 86.7% | 90.0% | 71% | 80% | 92% | 100% | 0/4: 3, 1/4: 4, 2/4: 3, 3/4: 7, 4/4: 13 |
| Majority vote | 59.2% | 72.8% | 79.2% | 83.3% | 61% | 73% | 84% | 93% | 0/4: 5, 1/4: 5, 2/4: 4, 3/4: 6, 4/4: 10 |
| Peer review | 62.5% | 74.4% | 76.7% | 76.7% | 57% | 60% | 92% | 93% | 0/4: 7, 2/4: 4, 3/4: 9, 4/4: 10 |
| Evolved rules (c001) | 81.7% | 86.1% | 86.7% | 86.7% | 72% | 73% | 100% | 100% | 0/4: 4, 2/4: 1, 3/4: 4, 4/4: 21 |
| Lead + subagents (base) | 72.5% | 80.6% | 84.2% | 86.7% | 69% | 73% | 92% | 100% | 0/4: 4, 1/4: 3, 2/4: 2, 3/4: 4, 4/4: 17 |

## Paired comparisons

Primary: per-task difference of the pass means (one value per task, 30 tasks), task bootstrap 95% interval, exact sign-flip p, Holm over the 3 planned comparisons (evolved rules vs each phase 1 baseline). Secondary: exact McNemar on matched (task, pass index) pairs, 120 pairs. It treats the 4 passes of a task as independent, which they are not, so it overstates significance.

| A vs B | tasks | A − B (points) | 95% interval | tasks A better / B better / tied | sign-flip p | Holm p (3 planned) | pairs | A only | B only | both | neither | McNemar p (secondary) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Evolved rules (c001) vs Forum base-1 | 30 | +12.5 | +1.7 to +24.2 | 9 / 1 / 20 | 0.0488 | 0.0488 | 120 | 23 | 8 | 75 | 14 | 0.0107 |
| Evolved rules (c001) vs Majority vote | 30 | +22.5 | +10.0 to +35.0 | 15 / 3 / 12 | 0.0024 | 0.0051 | 120 | 32 | 5 | 66 | 17 | 0.0000 |
| Evolved rules (c001) vs Peer review | 30 | +19.2 | +9.2 to +30.8 | 12 / 1 / 17 | 0.0017 | 0.0051 | 120 | 27 | 4 | 71 | 18 | 0.0000 |
| Evolved rules (c001) vs Lead + subagents (base) | 30 | +9.2 | +0.0 to +20.0 | 7 / 4 / 19 | 0.1309 | – | 120 | 17 | 6 | 81 | 16 | 0.0347 |
| Lead + subagents (base) vs Forum base-1 | 30 | +3.3 | -7.5 to +14.2 | 9 / 4 / 17 | 0.6602 | – | 120 | 18 | 14 | 69 | 19 | 0.5966 |
| Lead + subagents (base) vs Majority vote | 30 | +13.3 | +2.5 to +24.2 | 13 / 5 / 12 | 0.0344 | – | 120 | 25 | 9 | 62 | 24 | 0.0090 |
| Lead + subagents (base) vs Peer review | 30 | +10.0 | -1.7 to +22.5 | 12 / 5 / 13 | 0.1596 | – | 120 | 24 | 12 | 63 | 21 | 0.0652 |
| Forum base-1 vs Majority vote | 30 | +10.0 | -5.0 to +25.0 | 14 / 6 / 10 | 0.2359 | – | 120 | 28 | 16 | 55 | 21 | 0.0961 |
| Forum base-1 vs Peer review | 30 | +6.7 | -7.5 to +21.7 | 8 / 7 / 15 | 0.4401 | – | 120 | 24 | 16 | 59 | 21 | 0.2682 |
| Majority vote vs Peer review | 30 | -3.3 | -13.3 to +5.8 | 7 / 9 / 14 | 0.6263 | – | 120 | 16 | 20 | 55 | 29 | 0.6177 |

## Pass-block drift (passes 3–4 on 2026-12-09 minus passes 1–2 on 2026-12-02)

Per task: mean(p3, p4) − mean(p1, p2); task bootstrap 95% interval; exact sign-flip p. Cochran's Q: do the 4 passes share one solve rate (tasks with all 4 passes valid, df 3)?

| condition | p1–2 rate | p3–4 rate | p1–2 pass@2 | p3–4 pass@2 | change (points) | 95% interval | tasks up / down | sign-flip p | Cochran's Q (p) |
|---|---|---|---|---|---|---|---|---|---|
| Forum base-1 | 42/60 (70.0%) | 41/60 (68.3%) | 26/30 | 24/30 | -1.7 | -11.7 to +10.0 | 5 / 6 | 1.000 | 5.00 (0.172, 30 tasks) |
| Majority vote | 38/60 (63.3%) | 33/60 (55.0%) | 23/30 | 21/30 | -8.3 | -20.0 to +3.3 | 4 / 8 | 0.307 | 7.04 (0.071, 30 tasks) |
| Peer review | 39/60 (65.0%) | 36/60 (60.0%) | 23/30 | 21/30 | -5.0 | -18.3 to +8.3 | 5 / 6 | 0.637 | 4.12 (0.249, 30 tasks) |
| Evolved rules (c001) | 49/60 (81.7%) | 49/60 (81.7%) | 26/30 | 26/30 | +0.0 | -6.7 to +6.7 | 2 / 2 | 1.000 | 3.75 (0.290, 30 tasks) |
| Lead + subagents (base) | 43/60 (71.7%) | 44/60 (73.3%) | 23/30 | 24/30 | +1.7 | -11.7 to +15.0 | 5 / 4 | 1.000 | 1.14 (0.768, 30 tasks) |

Process measures by pass block (valid trials; cost over graded trials):

| condition | $/trial p1–2 → p3–4 | agents p1–2 → p3–4 | calls p1–2 → p3–4 | median min p1–2 → p3–4 |
|---|---|---|---|---|
| Forum base-1 | $0.044 → $0.042 | 4.08 → 4.10 | 128 → 126 | 5.2 → 4.8 |
| Majority vote | $0.033 → $0.030 | 6.00 → 6.00 | 75 → 77 | 3.6 → 3.2 |
| Peer review | $0.133 → $0.129 | 19.00 → 19.00 | 148 → 149 | 5.6 → 5.3 |
| Evolved rules (c001) | $0.037 → $0.042 | 4.12 → 4.07 | 109 → 120 | 3.6 → 5.1 |
| Lead + subagents (base) | $0.013 → $0.017 | 3.25 → 3.90 | 30 → 34 | 1.5 → 1.8 |

## Infra failures and missing cells

| condition | infra originals p1 / p2 / p3 / p4 | reruns valid / run | missing (task, pass) cells |
|---|---|---|---|
| Forum base-1 | 0 / 1 / 0 / 0 | 1 / 1 | none |
| Majority vote | 1 / 0 / 0 / 2 | 3 / 3 | none |
| Peer review | 2 / 3 / 2 / 3 | 10 / 11 | none |
| Evolved rules (c001) | 1 / 1 / 0 / 0 | 2 / 2 | none |
| Lead + subagents (base) | 0 / 0 / 0 / 0 | 0 / 0 | none |

Unfinished trial folders (no result.json yet): 0.

## Provenance (config.json of every job; checked against the expected kernel / version / runtime prefixes)

| condition | passes | jobs | kernel | version | runtime | mode | created |
|---|---|---|---|---|---|---|---|
| Forum base-1 | 1–2 | 3 | e577c38e | c81d7398 | 8d6e781e | forum | 2026-12-02 |
| Forum base-1 | 3–4 | 2 | e577c38e | c81d7398 | 8d6e781e | forum | 2026-12-09 |
| Majority vote | 1–2 | 3 | e577c38e | c81d7398 | 8d6e781e | vote | 2026-12-02 |
| Majority vote | 3–4 | 4 | e577c38e | c81d7398 | 8d6e781e | vote | 2026-12-09 |
| Peer review | 1–2 | 7 | e577c38e | c81d7398 | 8d6e781e | peer-review | 2026-12-02 |
| Peer review | 3–4 | 8 | e577c38e | c81d7398 | 8d6e781e | peer-review | 2026-12-09 |
| Evolved rules (c001) | 1–2 | 4 | e577c38e | 8f61f264 | b756e102 | forum | 2026-12-02 |
| Evolved rules (c001) | 3–4 | 2 | e577c38e | 8f61f264 | b756e102 | forum | 2026-12-09 |
| Lead + subagents (base) | 1–2 | 2 | 575132d1 | ed1e8294 | 1f22a202 | lead | 2026-12-02 |
| Lead + subagents (base) | 3–4 | 2 | 575132d1 | ed1e8294 | 1f22a202 | lead | 2026-12-09 |
