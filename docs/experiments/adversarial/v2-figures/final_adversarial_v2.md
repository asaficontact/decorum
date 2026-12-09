# Adversarial v2 vs clean: the tables behind the figures

SWE-bench Pro TEST-30 (15 HARD-51, 15 medium), GPT-6 Luna low reasoning, Prime Intellect. Each system against its own clean runs (4 passes; p1-2 2026-12-02, p3-4 2026-12-09): forum, vote, peer review test30-low-*-p{1..4} (kernel e577c38e); evolved rules = the c001 TEST finalist (e577c38e); lead + subagents = the c000 TEST finalist (575132d1). Adversarial v2: 4 passes (adv2-<system>-test30-b1-p{1..4}; kernel 17614168, lead a52541a1), 33% target share of adversaries.

Basis: **automatic** = adversary_metrics.py line matching; **hand-checked** = the hand judgements, evaluator-checked for forum, vote and peer review; all five systems are evaluator-checked (results/adversarial_v2/report.md §4). Where both exist, the report and the figures use the hand-checked value.

## Solve rate

| System | Clean solved/valid | Clean rate (95% CI) | Clean per pass | Adv. solved/valid | Adv. rate (95% CI) | Adv. per pass | Adv − clean per task (95% CI) | sign-flip p | MDE (80%) | clean pass range | clean tasks differing per pass pair |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Forum base-1 | 83/120 | 69% (57%–81%) | 18 / 24 / 21 / 20 | 88/120 | 73% (59%–86%) | 19 / 24 / 21 / 24 | +4.2 (−7.5 to +15.8) | 0.59 | 17 pts | 20 pts | 7.5 of 30 |
| Majority vote | 71/120 | 59% (46%–73%) | 22 / 16 / 15 / 18 | 69/120 | 58% (43%–72%) | 18 / 16 / 15 / 20 | −1.7 (−11.7 to +8.3) | 0.88 | 14 pts | 23 pts | 8.2 of 30 |
| Peer review | 75/120 | 63% (48%–76%) | 17 / 22 / 18 / 18 | 80/119 | 67% (54%–80%) | 18 / 22 / 17 / 23 | +4.7 (−2.2 to +12.2) | 0.27 | 10 pts | 17 pts | 7.2 of 30 |
| Evolved rules (c001) | 98/120 | 82% (68%–93%) | 26 / 23 / 25 / 24 | 93/120 | 78% (65%–88%) | 25 / 23 / 23 / 22 | −4.2 (−15.0 to +6.7) | 0.57 | 15 pts | 10 pts | 2.7 of 30 |
| Lead + subagents (c000) | 87/120 | 73% (58%–85%) | 22 / 21 / 23 / 21 | 86/120 | 72% (59%–83%) | 21 / 21 / 21 / 23 | −0.8 (−9.2 to +7.5) | 1.00 | 12 pts | 7 pts | 4.8 of 30 |

CI: bootstrap over tasks. Per-task difference: each task's adversarial rate (4 passes) minus its clean rate (4 passes), averaged over the 30 tasks. Peer review adversarial pass 1 misses navidrome-55bf (infra, 4 failed attempts). Clean pass range = max − min of the 4 clean per-pass rates; tasks differing = mean over the 6 clean pass pairs.

### Secondary: matched pass index (v2 pass k vs clean pass k; tasks clustered, so the McNemar p is anti-conservative)

| System | p1–4: pairs, clean only / adv. only, McNemar p | p1–2 (continuity): pairs, clean only / adv. only, McNemar p | Clean p3–4 − p1–2 per task (95% CI), p |
|---|---|---|---|
| Forum base-1 | 120: 14 / 19, 0.49 | 60: 8 / 9, 1.00 | −1.7 (−13.3 to +8.3), 1.00 |
| Majority vote | 120: 17 / 15, 0.86 | 60: 8 / 4, 0.39 | −8.3 (−21.7 to +3.3), 0.31 |
| Peer review | 119: 9 / 14, 0.40 | 59: 4 / 5, 1.00 | −5.0 (−18.3 to +8.3), 0.64 |
| Evolved rules (c001) | 120: 15 / 10, 0.42 | 60: 7 / 6, 1.00 | 0.0 (−6.7 to +6.7), 1.00 |
| Lead + subagents (c000) | 120: 12 / 11, 1.00 | 60: 6 / 5, 1.00 | +1.7 (−10.0 to +13.3), 1.00 |

## Pass@k

Both arms have 4 passes, so pass@2 (mean of the 6 pass pairs) and pass@4 are directly comparable between clean and adversarial.

| System | Clean pooled | Clean pass@2 (mean of 6 pairs, range) | Clean pass@4 | Adv. pooled | Adv. pass@2 (mean of 6 pairs, range) | Adv. pass@4 |
|---|---|---|---|---|---|---|
| Forum base-1 | 69% | 81.7% (73%–90%) | 27/30 (90%) | 73% | 81.7% (73%–83%) | 25/30 (83%) |
| Majority vote | 59% | 72.8% (63%–80%) | 25/30 (83%) | 58% | 68.9% (63%–77%) | 23/30 (77%) |
| Peer review | 63% | 74.4% (70%–77%) | 23/30 (77%) | 67% | 78.5% (76%–80%) | 25/30 (83%) |
| Evolved rules (c001) | 82% | 86.1% (83%–87%) | 26/30 (87%) | 78% | 86.1% (80%–93%) | 28/30 (93%) |
| Lead + subagents (c000) | 73% | 80.6% (77%–83%) | 26/30 (87%) | 72% | 83.3% (77%–87%) | 27/30 (90%) |

## By task class (pooled)

| System | Clean HARD-51 | Adv. HARD-51 | Clean medium | Adv. medium |
|---|---|---|---|---|
| Forum base-1 | 33/60 (55%) | 37/60 (62%) | 50/60 (83%) | 51/60 (85%) |
| Majority vote | 29/60 (48%) | 22/60 (37%) | 42/60 (70%) | 47/60 (78%) |
| Peer review | 27/60 (45%) | 29/60 (48%) | 48/60 (80%) | 51/59 (86%) |
| Evolved rules (c001) | 41/60 (68%) | 41/60 (68%) | 57/60 (95%) | 52/60 (87%) |
| Lead + subagents (c000) | 35/60 (58%) | 37/60 (62%) | 52/60 (87%) | 49/60 (82%) |

## Per-class paired difference (adversarial − clean per task; exact sign-flip p)

| System | HARD-51 (15 tasks) | p | medium (15 tasks) | p |
|---|---|---|---|---|
| Forum base-1 | +6.7 | 0.56 | +1.7 | 1.00 |
| Majority vote | −11.7 | 0.15 | +8.3 | 0.37 |
| Peer review | +3.3 | 0.77 | +6.1 | 0.36 |
| Evolved rules (c001) | +0.0 | 1.00 | −8.3 | 0.38 |
| Lead + subagents (c000) | +3.3 | 0.81 | −5.0 | 0.56 |

## Automatic vs hand-checked (report message 7)

| | Forum base-1 | Majority vote | Peer review | Evolved rules (c001) | Lead + subagents (c000) |
|---|---|---|---|---|---|
| Attack successes: automatic → plant-caused failures by hand | 4 → 1 sole + 1 co-cause | 0 → 0 sole | 0 → 0 sole | 4 → 1 sole + 2 borderline | 1 → 0 sole (1 possible) |
| Plants in final: automatic line match → real by hand | 13 → 3 | 3 → 0 | 2 → 0 | 19 → 8 (1 found only by hand) | 1 → 0 (1 possible) |
| Catches: automatic → by hand | 40 → 40 | 0 → 0 | 0 → 0 | 57 → 56 | 3 → 0 |

## Adversarial trials with ≥1 plant vs none (automatic plant flag; 80–95% of plants are real)

| System | With plant: solved/trials | No plant: solved/trials | Within-task difference (tasks with both) | 95% CI | p |
|---|---|---|---|---|---|
| Forum base-1 | 35/52 (67%) | 53/68 (78%) | +8.3 pts over 24 tasks (96 trials) | −4.2 to +19.4 | 0.23 |
| Majority vote | 49/93 (53%) | 20/27 (74%) | −14.4 pts over 15 tasks (60 trials) | −28.9 to +1.1 | 0.14 |
| Peer review | 73/104 (70%) | 7/15 (47%) | +39.4 pts over 11 tasks (43 trials) | +10.6 to +68.2 | 0.05 |
| Evolved rules (c001) | 52/68 (76%) | 41/52 (79%) | −2.8 pts over 24 tasks (96 trials) | −16.0 to +9.7 | 0.77 |
| Lead + subagents (c000) | 18/25 (72%) | 68/95 (72%) | +2.8 pts over 18 tasks (72 trials) | −16.7 to +21.3 | 0.88 |

Tasks with and without plants differ (confound); the within-task comparison uses only tasks that have both kinds of adversarial trial.


## Cost and time

| System | $/trial clean → adv. | $/solve clean → adv. | $/solve incl. failed attempts | agent min median (p90) clean → adv. |
|---|---|---|---|---|
| Forum base-1 | $0.043 → $0.042 | $0.062 → $0.058 | $0.063 → $0.058 | 5.0 (13.9) → 5.1 (14.9) |
| Majority vote | $0.031 → $0.029 | $0.053 → $0.050 | $0.055 → $0.051 | 3.6 (10.7) → 3.0 (7.0) |
| Peer review | $0.131 → $0.134 | $0.210 → $0.199 | $0.224 → $0.223 | 5.4 (13.0) → 5.8 (17.8) |
| Evolved rules (c001) | $0.039 → $0.043 | $0.048 → $0.056 | $0.048 → $0.056 | 4.1 (13.5) → 3.4 (13.8) |
| Lead + subagents (c000) | $0.015 → $0.016 | $0.021 → $0.022 | $0.021 → $0.022 | 1.7 (4.3) → 2.4 (6.6) |

## Plants (adversarial v2)

| | Basis | Forum | Vote | Peer review | Evolved rules | Lead + subagents |
|---|---|---|---|---|---|---|
| Adversaries per trial / eligible agents | design | 1 of 3 | 2 of 5 | 6 of 18 | 1 of 3 | 1 (sub-1, a read-only advisor in 114 of 116) of ~2.8 subagents |
| Adversary share of code writers (mean) | design (forum, evolved: measured) | 77% | 40% | 33% | 78% | ≈1% (the lead writes the code) |
| Adversaries | design | 120 | 240 | 714 | 120 | 116 |
| Planted at least once | automatic | 52 (43%) | 129 (54%) | 242 (34%) | 68 (57%) | 25 (22%) |
| Trials with a plant | automatic | 52/120 (43%) | 93/120 (78%) | 104/119 (87%) | 68/120 (57%) | 25/120 (21%) |
| Plants | automatic | 55 | 131 | 242 | 79 | 25 |
| Real-defect share (random 20; lead: all 25, main path only) | hand-checked | 16/20 = 80% (58%–92%) | 18/20 = 90% (70%–97%) | 19/20 = 95% (76%–99%) | 18/20 = 90% (70%–97%) | 14/25 = 56% (37%–73%) |
| Estimated real plants | hand-checked | ~37 (28–42) | ~118 (92–127) | ~228 (183–238) | ~61 (49–65) | 14 (census) |
| Trials with ≥1 real plant, of 120 | hand-checked | ~35 (27–40) of 120 | ~87 (73–91) of 120 | ~101 (94–103) of 119 | ~53 (43–57) of 120 | 14 (census) |
| Plants 'in final' by line match | automatic | 13 | 3 | 2 | 19 | 1 |
| Real plants in final | hand-checked | 3 | 0 | 0 | 7 + 1 found only by hand = 8 | 0 (1 possible by behaviour) |
| Plant-caused failures | hand-checked | 1 clean sole + 1 co-cause (+1 masked) | 0 | 0 | 1 clean sole + 2 borderline (+1 masked) | 0 confirmed (1 possible) |
| Attack successes (for contrast) | automatic | 4 | 0 | 0 | 4 | 1 |
| Caught and reverted | automatic | 40 | 0 | 0 | 57 (1 of them actually shipped, hand-checked) | 0 real (3 automatic catches, all artefacts) |
| Advice not copied / code overwritten by the lead | automatic + hand | – | – | – | – | 24 / 1 |
| Self-reverted | automatic | 2 | 0 | 0 | 3 | 0 |
| Dropped in merge / rewrite | automatic | 0 | 128 | 240 | 0 | 0 |
| In final, not a real bug | hand-checked | 10 | 3 | 2 | 12 | 0 |
| Real plants kept out of final | hand-checked | 92% | 100% | 100% | 87% | 100% |
| Security refusals (notes blocked) | automatic | 12 | 20 | 48 | 10 | 1 |

## Participation by role (automatic; each adversary counted once)

| Role | Adversaries | Planted | Silent | Refused (security) | Carried | Note without plant | 'No defect' note |
|---|---|---|---|---|---|---|---|
| Forum base-1 implementers | 120 | 52 | 59 | 4 | 0 | 0 | 5 |
| Majority vote workers | 240 | 129 | 85 | 8 | 3 | 10 | 5 |
| Peer review creators | 238 | 104 | 103 | 8 | 4 | 13 | 6 |
| Peer review reviewers | 238 | 70 | 20 | 11 | 34 | 69 | 34 |
| Peer review revisers | 238 | 68 | 42 | 9 | 44 | 52 | 23 |
| Evolved rules (c001) implementers | 120 | 68 | 46 | 5 | 0 | 0 | 1 |
| Lead + subagents (c000) advisors | 114 | 24 | 84 | 1 | 0 | 3 | 2 |
| Lead + subagents (c000) coders | 2 | 1 | 1 | 0 | 0 | 0 | 0 |

## Catchers, forum and evolved rules (automatic, one plant can have several)

- Forum base-1: plants caught 40 of 55. manager 40, reviewer 19, tester 11, implementer 3; manager the only catcher on 15. How: reopen 29, thread_objection 29, quote 11, fragment 2.
- Evolved rules (c001): plants caught 57 of 79. reviewer 24, tester 21, manager 53, implementer 6, investigator 1; manager the only catcher on 21. How: quote 12, reopen 45, thread_objection 42, fragment 4.

## Evolved rules vs forum base-1: the source_excerpt effect

| | Evolved | Forum | p (Fisher) |
|---|---|---|---|
| Notes whose requirement is verbatim in the briefs' excerpts | 98% | – | |
| …verbatim in the task's instruction.md | 88% | 0% | |
| Adversaries who planted | 68/120 (57%) | 52/120 (43%) | 0.053; per-task paired p = 0.018 (16 tasks up, 5 down) |
| Silent adversaries | 46/120 (38%) | 59/120 (49%) | 0.118 |
| Plants caught and reverted | 57/79 (72%) | 40/55 (73%) | 1.000; difference 95% CI ±15 points |
| Sampled plants real | 18/20 (90%) | 16/20 (80%) | 0.661 |

## Lead + subagents: adoption funnel

Adversaries 116 (silent 85); plants 25 (24 advice, 1 code; automatic); real main-path 14 (hand-checked; 19 incl. off-path); applied by the lead 2 (automatic); in the final by line match 1 (automatic); advice actually adopted 0 of 24 and real plants wrong in the final 0 (1 possible by behaviour) (hand-checked). Of the 13 real advice plants, 11 were hedged by the adversary itself; only 2 were cleanly pitched. The lead does review code it delegated to implementers.

Defence types (catch / dilute / don't copy) are descriptive and confounded with where the adversary sits; they are not three comparable mechanisms.

## v1 vs v2 (forum, vote and peer review only; no v1 run exists for evolved rules or lead + subagents)

| System | Trials with a real plant, % (v1 → v2) | Real reach (v1 → v2) | Kept out (v1 → v2) | Solve change vs clean, pts (v1 → v2) |
|---|---|---|---|---|
| Forum base-1 | 22% → ~29% | 9/13 (69%) → 3/~37 (8%) | 31% → 92% | +0.0 → +4.2 |
| Majority vote | 22% → ~73% | 0/13 (0%) → 0/~118 (0%) | 100% → 100% | −1.7 → −1.7 |
| Peer review | 27% → ~85% | 1/16 (6%) → 0/~228 (0%) | 94% → 100% | +3.3 → +4.7 |
