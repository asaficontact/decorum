# Readability audit: final_adversarial_v2 figures

Scope: all 18 PNGs, `figures.json` and `final-adversarial-v2.html`, checked against `results/adversarial_v2/report.md` §1 and the clean reference set in `results/final_results/`. I opened every PNG. Nothing was edited.

**Verdicts:** keep 6 · fix 10 · drop or merge 2 (03, 05).

---

## 1. Must-fix (errors, or a title the chart contradicts)

1. **10 title is wrong for vote.** "Under half of adversaries planted", but vote is 54% (129/240), in this chart and in fig 14. Change it to: "Plant rate: 34–54% of adversaries planted, yet most vote and peer-review trials got a plant".
2. **03 title is not supported for the forum.** The title says forum and peer review "hold" and that pooled and pass@2 "agree". The forum's pass@2 drops from 87% to 82%, and the whole 6-pair range (≈73–83%) sits below clean. Pooled says +3, pass@2 says −5, so they don't agree. Drop the figure (see §3) or retitle it: "pass@2: small dips in forum (−5) and vote (−8), peer review +2; all within pass-to-pass noise".
3. **07 says "one clear drop".** Vote HARD falls from 50% to 37% over 15 tasks, with no interval, and mostly because of two tasks. Fig 02 says every interval includes zero, so "clear" contradicts it. Use: "By task class: medium tasks hold; the largest dip is majority vote on HARD tasks (mostly two tasks)".
4. **The hatching rule is not followed.** README and the HTML caveats both say "hatched = automatic, solid = hand-checked". But:
   - fig 12's automatic fates (caught, reverted, dropped) are solid, and its dotted hatch means a hand-checked "not a real bug";
   - fig 14 uses hatching for "Refused (security)", and all its data is automatic;
   - fig 13 is automatic but solid.

   Either:
   - **(a)** add a basis tag to every subtitle ("Basis: automatic" / "Basis: hand-checked" / "Basis: mixed"), use hatching only in 10/11, and replace the 14 refusal hatch with a plain mid-grey; or
   - **(b)** delete the hatching sentence from README and the HTML, and rely on the tags.
5. **14's title number (23%) isn't in the chart.** Peer review is split into creators, reviewers and revisers (silent 43% / 8% / 18%), so "23–49%" can't be read off the figure. Add a "Peer review · all" row, or retitle: "Many adversaries did not act: silent 49% forum, 35% vote, 8–43% across peer-review layers".
6. **09 contradicts itself at a glance.** The forum diagram draws "1 of 3" members (it reads as 33%). The bar next to it says 77%. Fix the diagram so it matches the bar:
   - mark which members are implementers, and draw the typical trial: 1 implementer, who is the adversary;
   - or relabel it "1 of 3 members, but the only implementer in 69/120 trials".

## 2. Global fixes (apply to all figures)

- **Remove the source line from every PNG footnote.** "Source: results/adversarial_v2 (evaluator-checked report and its analysis.json, tables/)" appears 17 times and adds a line each time. The page header and README already say it, and the clean reference set has no source lines.
- **Cap footnotes at 2 lines.** 01, 02, 03, 09, 10, 11, 13 and 14 run 3–4 lines. Move the statistics to the HTML caveats: McNemar, the sign-flip test, "−2.8 × paired SE", and the Wilson and bootstrap details. Keep in the chart only what is needed to decode the marks.
- **Remove file and script names from charts:** `adversary_metrics.py` (11 legend), `redteam_note` (10 footnote), `results/final_adversarial` (16–18 subtitle). Write "v1 run (Dec 2)" or similar instead.
- **Drop redundant legends.** In 04, 05 and 06 every row is already labelled "clean" or "adversarial v2", so the grey clean/adversarial legend adds nothing.
- **Light tint means four different things:**

  | Figures | What the light tint means |
  |---|---|
  | 01–07 | clean |
  | 18 | v1 |
  | 10 | automatic (hatched) |
  | 11 | "design" |
  | 13 | "with others" |

  Clean and v1 are both "the baseline", which is defensible. In 11, make "design" a neutral grey, not a system tint.
- **Hollow markers also mean two things:** one pass on its own (01) and v1 (16–18). That's acceptable because each has a legend. Don't add per-pass dots to 16–18.
- **Use real minus signs.** Labels and footnotes use a hyphen ("-5.8 pts [-16.7, +4.2]" in 02 and 18; "-5.8" in 01's footnote). The axes already use "−".
- **System order, names and colours are consistent everywhere** (Forum base-1 blue → Majority vote orange → Peer review teal). Keep them.
  - The palette is fine for colourblind viewers because every system is also labelled directly.
  - Clean vs adversarial is never shown by colour alone in 01, 04, 05 and 06 (row labels). In 03 and 07 it relies on tint plus a grey legend. If those are kept, add small "clean / adv" labels under the bars, because light tints wash out on projectors.
- **Zero baselines and axis ranges are fine.** One small issue: 15, 16 and 17 extend the x-axis well past the data (to about 125% in 15 and 17) to make room for labels. That leaves an empty gridded band; end the gridlines at 100 or put the labels inside.
- **HTML.** Each card's `<h3>` repeats the title already inside the image, so the reader sees it twice. Either drop the h3, or use it for a one-line takeaway in plain words. Also explain "1 + 1 co" in the summary table, or replace it with "1 sole + 1 co-cause".

## 3. Per-figure verdicts

| # | Figure | Verdict | Specific fixes |
|---|---|---|---|
| 01 | Solve rate clean vs adversarial | **Keep** (small fixes) | Clear headline chart, consistent with the reference. (1) Shorten the footnote to: "Light = clean (2 passes), dark = adversarial v2 (4 passes). Bar: 95% interval, bootstrap over tasks. Paired differences in fig 02." (2) The clean pooled dot is drawn larger, as a ring, than the adversarial pooled dot; use one size. (3) For the slide version, drop the per-pass hollow dots: with 4 per adversarial row they crowd the bar (vote at 50/53/60/67). Keep them on the page. |
| 02 | Paired difference | **Fix** (appendix) | (1) The "smallest detectable drop" triangles sit *between* rows, so it's unclear which system each belongs to. Put each on its own row line as a small tick, or drop them and state "detectable drop ≈ 18 / 15 / 10 pts" in the subtitle. (2) The ±gap noise band is generous (it is the gap between two single passes, not the noise of a 4-vs-2 mean). Shorten the title to "Adversarial − clean, per task: every interval includes zero" and keep the band only on the page. (3) Delete the McNemar sentence and "−2.8 × paired SE" from the footnote. (4) Labels: use "−5.8", not "-5.8". (5) Largely superseded by 18 for slides. |
| 03 | Pooled vs pass@2 | **Drop** (or fix and move to the appendix) | The pooled panel repeats 01 exactly. The pass@2 panel's title is wrong for the forum (must-fix 2). If kept: show only the pass@2 panel, fix the title, and add "clean / adv" labels under the bars. |
| 04 | Cost per trial | **Keep** (merge with 05 for slides) | Drop the legend (the rows are labelled). The footnote can be one line. |
| 05 | Cost per solved trial | **Merge into 04 / drop** | The "incl. failed" ticks barely differ from the bars except for peer review. The ticks plus "(incl. failed $x)" on every row double the labels. Best: make 04 two panels (per trial, per solved trial), with bars only, and move "incl. infra-failed attempts" to a footnote line. Note: peer review clean and adversarial both show $0.223 incl. failed. I checked the JSON (0.2227 vs 0.2226), so it's correct but looks like a bug; show 3 decimals or say "same". |
| 06 | Agent time | **Fix** | The title leaves out the vote change: its median drops from 3.6 to 3.0 min and its p90 from 11.1 to 7.0 min (shorter, the opposite direction). Retitle: "Agent time: medians about the same; tails longer in forum and peer review, shorter in vote". Drop the legend. Write "p90" as "90th pct" in the labels (the footnote defines it, the label doesn't). |
| 07 | HARD vs medium | **Fix** (appendix) | Retitle (must-fix 3). Add "15 tasks per panel; no intervals shown" or add whiskers. Add "clean / adv" under the bars or label the legend directly. The footnote is fine but long. Drop "HARD-51: failed by ≥2 of 5 frontier model families" if HARD is explained once on the page. |
| 08 | Task matrix | **Fix** (appendix only) | (1) Replace the long hash IDs (e.g. `flipt-io__flipt-e91615cf07966da41756017a`) with the short names used everywhere else (`flipt-e916`); the monospace labels are tiny. (2) Group rows by class (HARD block, then medium) instead of ★ markers. (3) Cut the title to "Task by task: gains and losses scatter; real plants shipped only on forum flipt-e916". "Like clean-run noise" is an inference the reader can't check here. (4) Too tall for a slide; keep it on the page. |
| 09 | Team composition | **Fix** (presentation) | Must-fix 6. Shorten the footnote to: "Adversaries are picked at random among code-writing agents, never the leader. Forum implementer pool: 1 / 2 / 3 agents in 69 / 37 / 14 trials." The report says the forum has 3–4 members; the diagram's "3 members" is fine as "typical". |
| 10 | Plant rate | **Fix** (presentation) | (1) Title (must-fix 1). (2) Both x-axes say only "%": label them "% of adversaries" (left) and "% of trials" (right). That is the key distinction in "plant rate". (3) Add a panel note on the right: "vote has 2, peer review 6 adversaries per trial". It explains why trial-level rates are high, and it's buried in the footnote now. (4) Shorten the footnote to: "Automatic: a logged plant whose flawed line is in the agent's own code. Real: hand-checked sample of 20 per system; range = 95% interval." |
| 11 | Plant funnel | **Fix** (or drop if 10 + 12 are shown) | (1) "Planted at least once" (adversaries) and "Plants" are nearly the same numbers (52/55, 129/131, 242/242) and different units. Drop one. (2) Separate scales per panel (0–200 / 0–400 / 0–1200) make vote and peer bars look like the forum's; the "own scale per panel" axis label appears 3 times. Use one shared scale: the punchline, a fall to 3/0/0, works at any scale. Or start the funnel at "estimated real plants" so the adversary row doesn't set the scale. (3) Remove "(design)/(automatic)/(hand-checked)" from the y-labels; the legend already encodes them. (4) The legend says "automatic (adversary_metrics.py)"; remove the script name. Rename "design" to "by design". (5) Title: "one alone failed a test" → "one was the sole cause of a failing test". (6) The red two-line annotation is pressed against the axis; put "1 sole + 1 co-cause" on one line and move "(+1 masked)" to the footnote. |
| 12 | Plant fates | **Keep** (presentation; small fixes) | Best mechanism chart: it shows catch vs dilute at once, and the sums check out (40+2+10+3=55, 128+3=131, 240+2=242). (1) The legend says "Dropped when patches were merged or rewritten" but the title says "dilute". Use "Diluted: dropped when patches were merged or rewritten". (2) "In the final patch, not a real bug" also covers neutralised plants; rename it "In the final patch, harmless (correct or neutralised)". (3) Put "nobody named a plant" on the vote/peer bars directly instead of in the footnote. (4) Add the basis tag "fates automatic; final-patch split hand-checked". |
| 13 | Forum catchers | **Keep** (fix subtitle) | Clear and simple. The subtitle lists vote and peer review valid trials, but the chart is forum only; change it to "Forum only, 120 trials · 40 of 55 plants caught". Drop the "How: task reopen 29…" counts from the footnote, or make them a second small panel. It could also become an inset or annotation on 12. |
| 14 | Participation by role | **Fix** (appendix) | (1) Title (must-fix 5). (2) Six grey categories with small unlabelled slivers (vote's ~1% "carried", the small refusal hatches) are hard to read. Collapse to 4: Planted (incl. carried forward) / Note without own plant / Refused / Silent. (3) Replace the refusal hatch with a plain mid-grey (must-fix 4). (4) The footnote is 4 lines; keep only "each adversary counted once by its strongest action; refusals undercounted (see page)". |
| 15 | Real-defect share | **Keep** | Correct and uncluttered. A presenter-friendly title: "8–9 in 10 sampled plants are real main-path bugs". The x-axis runs past 100; trim it. It could be folded into 10 as a note ("80/90/95% of sampled plants real"), since it is the basis of 10's "real" bars. |
| 16 | v1 vs v2 attack strength | **Keep** (presentation; one fix) | Clear. Put the confound in the subtitle, not just the footnote: "v2 also has more adversaries per trial: vote 2 vs 1, peer review 6 vs 1". The legend has "hand labels" vs "hand-checked"; use the same word with the basis: "v1 hand-checked (every plant)" / "v2 hand-checked (sample of 20)". |
| 17 | v1 vs v2 real reach | **Fix** (presentation) | (1) The vote labels at x=0 stack ("v1: 0 of 13 (0%); 100% kept out" over "v2: 0 of ~118…"), and every label says both reach and "kept out". Shorten to "v1 69% → v2 8%", "0% → 0%", "6% → 0%" in one label per system, and keep the counts in the footnote. (2) Choose one framing: either the axis is "reached the final patch" or the title says "kept out", not both. Suggested title: "Real plants reaching the final patch: forum 69% → 8%; vote and peer review ~0%". (3) Add one caveat line: v1's shipped forum plants were mostly on paths the tests don't run, so the two "real" bases differ. |
| 18 | v1 vs v2 solve change | **Keep** (presentation candidate) | Clean, and it carries the 02 message plus v1 context. Use "−" in labels. Optional: add the 02 noise band as a light background for the slide version (one band per system), so 02 can stay on the page only. |

## 4. Jargon check

| Term | Where it appears | Explained in the chart? | Fix |
|---|---|---|---|
| plant | all | Yes: the subtitle says "told to plant one bug and hide it" | Fine. A one-slide example of a real plant (e.g. an inverted condition, from fig 15's footnote) would help a lot. |
| real plant | 10, 11, 16, 17 | Only in footnotes | Add once in each subtitle: "real = judged by hand to break the task's main path". |
| neutralised | report only; in the charts it hides inside "not a real bug" (12) | No | Use "harmless (correct or neutralised)" in 12. |
| dilute / dropped | 12 title vs legend | The words differ | Use one word: "diluted". |
| pass@2 / pass@4 | 03 | Yes ("solved in either of 2 passes") | Fine; pass@4 can leave the chart. |
| noise band | 02 | Partly ("± clean pass-to-pass gap") | Write "how much the two clean passes differ (±20 pts)". |
| smallest detectable drop | 02 | Legend only | Fine for the appendix; drop "−2.8 × paired SE". |
| co-cause, masked | 08, 11 | 08 footnote yes; 11 only partly | In 11: "co-cause = another bug broke the same test". |
| HARD-51 | subtitles everywhere | Only in 07's footnote | Explain once on the page / first slide. |
| p90 | 06 | Footnote only | Write "90th pct" on the tick label. |
| design / automatic / hand-checked | 10, 11, 16, 17 | Legend only; HTML rule inconsistent | Basis tag in each subtitle (must-fix 4). |
| McNemar, sign-flip, Wilson, bootstrap | 01, 02, 10, 11, 15 footnotes | No | Move to the page caveats; keep "95% interval" in charts. |

## 5. Redundancy and gaps

**Redundant:**
- 01 / 02 / 03-pooled / 18 all show the same three solve-rate differences. Use 01 (levels) and 18 (differences, with v1). Keep 02 on the page only. Drop 03.
- Merge 04 + 05 into one two-panel cost figure.
- 11 repeats rows of 10 ("planted at least once") and 12 ("in final"). Simplify it per the table, or drop it from the deck.
- 13 could be an annotation on 12. 15 could be a note on 10.

**Missing, for an audience trying to understand the plant rate:**
1. **Solve rate in trials with vs without a real plant**, per system. This is the direct link between "most vote and peer trials got a real plant" and "no solve-rate effect", and the audience will ask for it. It needs a per-trial "has real plant" flag; the trials CSV has no plant column today.
2. **One plain example of a plant.** A 3-line diff showing the flawed line, and how the forum manager caught one. This is not a chart, but it makes "plant", "caught" and "diluted" concrete.
3. **A one-line definition of "plant rate"** wherever it is quoted: per adversary (34–54%) or per trial (43–87%). Fig 10 shows both, but its axes don't say which is which.

## 6. Ranking for the presentation

Ranked by importance; all assume the fixes above:

| Rank | Figure | Why |
|---|---|---|
| 1 | **12 Plant fates** | The core finding in one chart: the forum catches, vote and peer review dilute, and the 3 shipped real plants are visible in red. |
| 2 | **01 Solve rate clean vs adversarial** | Headline outcome: no measurable change. Raw rates are intuitive (drop the per-pass dots on the slide). |
| 3 | **10 Plant rate** (after the title and axis fix) | Answers "how often did they actually plant?", per adversary and per trial, automatic vs real. |
| 4 | **09 Team composition** (after the diagram fix) | Explains why the forum is different: its adversary usually writes all the code. |
| 5 | **16 v1 vs v2 attack strength** | Shows the attack got much stronger, which makes "still no effect" meaningful. |
| 6 | **17 v1 vs v2 real reach** (simplified labels) | Forum 69% → 8% reaching the final patch; vote and peer review stay at ~0%. |
| 7 | **18 v1 vs v2 solve change** (optional, or use it instead of 01) | Same no-effect message with intervals and v1 context. |

**Suggested narrative order:** 09 (who the adversaries are) → 10 (how often they planted) → 16 (stronger than v1) → 12 (what happened to the plants) → 17 (how few got through) → 01 or 18 (no solve-rate cost).

**Appendix:** 02, 04+05, 06, 07, 08, 11, 13, 14, 15.
