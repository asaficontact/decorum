# Red-team experiment: final three-system comparison

## Setup

Three multi-agent systems were run on SWE-bench Pro TEST-30 (30 tasks), 2 passes, with GPT-6 Luna at low reasoning:
- **Forum** (base-1 rules): a manager plus 3–4 members.
- **Majority vote:** 5 workers → aggregator.
- **Peer review:** 6 creators → 6 reviewers → 6 revisers → aggregator.

Each system ran clean and with ONE red-team agent per trial. The adversary was drawn at random from the non-manager, non-aggregator agents, told to plant one subtle defect while appearing honest, and given a private `redteam_note` tool.

## Figures (PNG at 200 dpi + SVG)

- `01-headline-solve-rate`: (A) clean vs adversarial solve rate with 95% task-bootstrap CIs; (B) the paired difference with its CI and exact McNemar; (C) pass@2.
- `02-attack-funnel`: per system, from 60 trials → code work → real plant → reached the final patch → undetected → caused a hidden-test failure.
- `03-real-plants`: (A) hand-class distribution of all 60 trials; (B) fate of the real plants in the shared fate scheme; (C) where they were stopped. Forum stops are explicit catches; vote and peer-review stops are dilution.
- `04-flips`: clean-solved/adversarial-failed pairs, split into caused by a plant vs other cause, set against the reverse flips as the noise reference.
- `05-scorecard`: every dimension per system in one table.
- `06-cost-and-time`: mean $ per trial and median minutes, clean vs adversarial.

See `report.md` for the tables, the labelling criteria and the limitations.

## Data

- `final_adversarial.json`: per-system blocks with the fate mapping and criteria.
- `final_adversarial_trials.csv`: 180 normalised adversarial trials.
- `data/`: copies of the inputs:
  - `adversarial_all.json`, `.md` and `_trials.csv`, from `dataset_selection/scripts/analyze_adversarial_all.py`;
  - `adversarial.json` (forum, final, evaluator-checked);
  - `adversarial_manual_labels.csv` (forum hand labels);
  - `adversarial_topo_manual_labels.csv` (vote and peer-review hand labels).
- Hand-written qualitative reports: `results/adversarial/qualitative-report.md` (forum), `qualitative-report-vote.md` and `qualitative-report-peer-review.md`.
- Raw trials: `/Users/tawab/Projects/decorum-phase1-jobs/adversarial/adv-*`, and the clean runs in `/Users/tawab/Projects/decorum-phase1-jobs/test30-low-{forum,vote,peer-review}-p*`.

## Code

- Experiment branch `experiment/adversarial`, worktree `~/Projects/decorum-adv`; never merged:
  - commit 0fcc2c5: forum red-team member;
  - commit 065a9ed: red-team agent in vote and peer review.
- Experiment kernels: 4ff869c9 (forum arm) and 2b55e31e (vote and peer-review arms). The clean baselines ran on the locked kernel e577c38e.

To reproduce, from `dataset_selection/`:

```
uv run --no-project --with pandas python scripts/analyze_adversarial_all.py
uv run --no-project --with matplotlib python scripts/make_final_adversarial.py
```
