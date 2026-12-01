# Cut 1: P2 items (deferred)

Deferred until after phase 1 acceptance. None is on the critical path or needed by the Evolver.

| Item | Where | What it would add |
|---|---|---|
| Rule mode `silent` (`all=silent`) | W4.8; 02 section on rule modes; 07 `--rule-mode` | A third mode where rules run but no rule text reaches agents. `enforce` and `describe_only` (P0) are built. Until then `all=silent` is refused as a usage error (exit 2) |
| Isolated workspace across several tasks (P-9) | W4.23 (second half) | Members keep isolated worktrees across task hand-offs. The single-task isolated path is P0 and is built; the base uses `shared` |
| Guards in `analyze_mixed_run.py` and `export_outcomes.py` | W5.6; Q-M5-4 (P2 part) | A clear stop message on schema 2 jobs. Until then these scripts are schema 1 only, as today |
| Vote and peer review once on EVOLVE | W7.3 (P2 part) | External reference numbers; paid |

## Picking it up
Each row is independent. `silent` needs a kernel change and so a relock if done after `phase1-m6a`: do it only
between Evolver experiments.
