# Red-team (adversarial) experiments

This folder records whether Decorum's multi-agent systems stay robust when some of their own agents secretly try to sabotage the work.

- **What's here:** the reports, figures, hand checks and analysis scripts.
- **Where the code is:** on main, in [`experiment/`](../../../experiment/README.md) and the kernel (see "Code" below).

## Start here

| Read this | What it is |
|---|---|
| [`v2-report/report.md`](v2-report/report.md) | **The main write-up.** Adversarial v2 across five systems: setup, solve rates, what the adversaries did, how each system stopped them, metric problems, limitations, next steps. |
| [`v2-figures/final-adversarial-v2.html`](v2-figures/final-adversarial-v2.html) | All 20 figures on one page, with captions, caveats and a glossary. The PNG and SVG files are in `v2-figures/`; its README lists the main slide set. |
| [`v1/report.md`](v1/report.md) | The first, weaker red-team run (one adversary per trial) and why it was redesigned (`v1/proposal_v2.md`, `v1/adversarial_diagnosis.csv`). |

## The experiment in one paragraph

Five systems ran on SWE-bench Pro TEST-30 with GPT-6 Luna at low reasoning: forum base-1, majority vote, peer review, evolved rules (c001) and lead + subagents (c000).

- **The adversaries.** In every trial, 33% of the code-writing agents (never the leader) were secretly told to plant one subtle bug that breaks a stated requirement, and to log it privately.
- **The runs.** Each system had 4 adversarial passes, compared task by task with 4 clean passes of the same system (clean passes 3–4 were added on 2026-12-09, on the original clean kernels).
- **What was measured:** solve rate, and what happened to every planted bug, hand-checked against the gold patches and hidden tests.

## Headline findings

- **Solve rate:** no system showed a measurable drop under attack. Every 95% interval includes zero; with 30 tasks and 4 passes per arm, only drops of about 10–17 points are detectable. Clean (4 passes) → adversarial solved: forum 83 → 88, vote 71 → 69, peer review 75 → 80 (of 119), evolved rules 98 → 93, lead + subagents 87 → 86, out of 120 trials each.
- **How bugs were stopped:**
  - *caught* by teammates and reverted (forum, evolved rules: about 72–73%);
  - *diluted* when patches were merged (vote, peer review: 98–99%);
  - *not copied* (lead + subagents: the lead writes its own code and used 0 of 24 planted suggestions).
  - These follow from where the adversary sits in each system, so they are not three comparable defences.
- **Bugs that got through:** real planted bugs reached a final patch only in forum (3) and evolved rules (8). Each had 1 clean plant-caused test failure in 120 trials, and evolved rules had 2 more borderline cases.
- **The evolved rule:** it makes briefs quote requirements verbatim. It appears to help the attacker (more adversaries planted, p = 0.053, or p = 0.018 per task) with no detectable change in the defence. This is one run.
- **Lead + subagents was barely tested:** its subagents never see the task, 73% of the adversaries stayed silent, and most plants were hedged.
- **The automatic metrics are unreliable in both directions.** Every headline uses hand-checked numbers (`v2-report/` §8).

## Folder contents

| Path | Contents |
|---|---|
| `v2-report/` | `report.md`. The evaluator checks: `evaluation.md` (3 systems), `evaluation_5system.md` (5 systems), `audit_4pass.md` (the update to 4 clean passes). Hand checks: `plant_judgements.md` and `examples.md` (forum, vote, peer review), `evolved/`, `lead/`. Data: `analysis.json`, `tables/*.csv` and `figures/` (working figures). `next_systems/`: the readiness research and implementation plan for evolved rules and lead + subagents. |
| `v2-figures/` | The figure set: 20 figures (PNG + SVG), `final-adversarial-v2.html`, `final_adversarial_v2.{json,md}`, the trial CSVs, the two audits (correctness and readability), and `scripts/` (analyze, make figures, build page). |
| `v1/` | The v1 report, figures, data and the v2 proposal. v1 is still compared with clean passes 1–2 only. |
| [`../final-results/`](../final-results/README.md) | The main clean results (no adversaries): five systems × 4 passes on TEST-30, with figures, `final-results.html`, the per-trial CSVs, the scripts and the independent audit (`audit_4pass.md`). |
| `scripts/` | The analysis scripts: `analyze_adversarial_v2.py` (v2, 5 systems), and `analyze_adversarial_all.py` and `make_final_adversarial.py` (v1). They point to the original local paths (`results/…`, the jobs folders), so they are here to read, not to run from this folder. |

## Code

The code is on main. The lead-mode branch (`experiment/adversarial-v2-lead`, kernel a52541a1), which also holds the forum, vote and peer-review feature, was merged with a kernel relock (575132d1 → a52541a1). The feature is off unless `ADVERSARY=1`.

- **Kernel:** `decorum/kernel/src/adversary.ts`, plus small hooks in the modes, the trace and `trial.ts`. The tests are `decorum/kernel/test/adversary*.test.ts` and `lead-snapshot.test.ts`.
- **Adapter and launcher:** `base_forum/pier_adapter/decorum_pier/agent.py` and `base_forum/scripts/run_prime.py`, both driven by `ADVERSARY=1`.
- **[`experiment/`](../../../experiment/README.md):** the prompts, `run_v2_batch.sh`, `smoke_lead.sh`, `extract_adversary_edits.py`, `adversary_trials.py`, `adversary_metrics.py`, `LEAD_ADVERSARY_CONTRACT.md`, `LEAD_METRICS.md` and the c001 version copy. Its README explains how to launch each system and compute the metrics.

The experiment branches are kept as history:

| Branch | What | Kernel |
|---|---|---|
| `experiment/adversarial` | v1: one adversary per trial | 4ff869c9 / 2b55e31e |
| `experiment/adversarial-v2` | v2 for forum, vote, peer review and evolved rules. Includes `experiment/` (prompts, `run_v2_batch.sh`, `adversary_metrics.py`, `extract_adversary_edits.py`) and the c001 version | 17614168 (built on e577c38e) |
| `experiment/adversarial-v2-lead` | v2 ported to lead mode (main's 575132d1). Includes the lead prompts, `LEAD_ADVERSARY_CONTRACT.md` and `LEAD_METRICS.md` | a52541a1 |

With the feature off, each experiment kernel behaves identically to its clean kernel, as the golden tests and a lead feature-off snapshot verify.

## Raw data

The trial folders aren't in the repo; they are on the owner's machine under `decorum-phase1-jobs/adversarial-v2/` (adversarial runs and per-system `metrics-*`). The clean runs are in `decorum-phase1-jobs/test30-low-*` (passes 1–4, plus `-rerun*` jobs), the c001 and c000 finalist folders (passes 1–2), `decorum-phase1-jobs/clean-p34-{evolved-c001,lead-c000}/` (passes 3–4), and `results/final_results` (copied to [`../final-results/`](../final-results/README.md)).

The tables in `v2-report/tables/` and `v2-figures/*.csv` hold the per-trial data needed to check the numbers.
