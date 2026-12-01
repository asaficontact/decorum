# Owner decision: calibration of the test interval (Q-E2-22)

Status: **decided 2026-12-01 by the owner: option A** (keep the pre-registered percentile bootstrap; 07 Q-E2-22 bounds the
null rate at 9% two-sided and 5% above zero). Raised by step E2 (WE2.11).

## The finding

07 Q-E2-22 requires that, with a true effect of zero, at most 6% of the test's intervals exclude zero. The
pre-registered interval of 05 section 11 is the two-sided 95% percentile interval of the paired bootstrap over
30 tasks (10,000 resamples). The MDE simulation (`loop/tests/sim/mde.py`, the analysis code of `finalists.py`
itself, 30 tasks drawn from `reference_model.yaml`, seed 20261201) has two independent null samples of 2,000
simulated tests per design, one from each effect model's run (the null itself, no effect, is the same in both):

| Design | Excluding zero, either direction: diffuse run / sparse run / pooled (4,000) | Above zero (the only exclusion that can make a comparison "shown" for the winner): diffuse / sparse / pooled |
|---|---|---|
| Full protocol, 3 passes per arm | 7.30% / 7.95% / 7.63% | 3.50% / 4.05% / 3.78% |
| Pilot, 2 passes per arm | 5.80% / 5.45% / 5.63% | 2.75% / 2.30% / 2.53% |

The code is right: a percentile bootstrap of a mean on 30 tasks is known to be too narrow (it uses the plug-in
variance and normal-like quantiles where a t quantile with 29 degrees of freedom applies), which gives about 7%
instead of 5%. Many tasks of the reference model never vary (stable pass or stable fail), which makes it no
better. The `sim_full` test checks the 07 bound as written (`mde.null_two_sided_max: 0.06` in
`reference_model.yaml`) and therefore fails for the full design until this is decided. Nothing has been loosened
or switched.

## Option A: amend 07 to the measured calibration and keep the pre-registered interval

07 Q-E2-22 would state the measured rates and keep a bound that the pre-registered interval meets with margin
over the Monte Carlo error: "at most 9% two-sided and at most 5% above zero", with the figures above recorded in
the pre-registration. How the bound was chosen: the exact (Clopper-Pearson) 99% one-sided upper confidence bound
of the pooled full-design rate over the 4,000 null runs, rounded up to a whole percent: 305 of 4,000 two-sided
gives 8.66%, so 9%; 151 of 4,000 above zero gives 4.54%, so 5%. The pilot's bounds (6.53% and 3.16%) lie below
both. A rerun of the simulation with another seed then fails only if the interval is worse than measured, not by
chance. The
protocol, the analysis code and the MDE figures stay as they are. The cost is a two-sided error rate of about 7.6%
for each single comparison read as "shown" or "not shown" (XP-28). The primary analysis (XP-37) is less
affected than that figure suggests: it needs all three intervals above zero, and each lies above zero by chance
only about 3.8% of the time.

## Option B: change the interval in 05 before signature 2

Replace the percentile interval by one that is calibrated at n = 30: either a bootstrap-t (studentized)
interval, or the percentile interval widened about its estimate by sqrt(n / (n - 1)) and by the ratio of the
t quantile (29 degrees of freedom) to the normal quantile. Either is a few lines in `finalists.bootstrap_interval`.
It is a change to the pre-registered analysis, so it is allowed only before signature 2. It must then be
simulated again: the MDE figures would rise by about one to two points, and the calibration rerun. A
bootstrap-t needs care here: with many tasks that never vary, many resamples have a standard error of zero.

## Recommendation

Option A. The claim is decided by intervals above zero (XP-37), whose rate under no effect is 3.8% and 2.5%
(pooled), inside 5%. The percentile bootstrap is what was reviewed and agreed, and the test is already underpowered: a
wider interval would raise the MDE further. If the owner wants each single comparison calibrated at 5%
two-sided, Option B with the widened percentile interval is the simpler of the two, and the MDE run takes about
20 minutes on 4 workers to repeat.
