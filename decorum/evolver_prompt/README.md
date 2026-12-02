# decorum/evolver_prompt: the prompt Evolver

A clone of the rules Evolver's team code (`decorum/evolver/`), made so that a second arm can evolve only the lead
agent's system prompt (`playbook/lead.md`) instead of the rulebook and rule files. The plan is
`docs/PRDs/evolver-prompt/PLAN.md` (section 4).

Status: step 4.1, the clone and its path routing. The code still behaves exactly like the rules Evolver (rules
surface, forum mode); later steps change only the surface. Nothing here changes the rules Evolver.

## What is here

- `evaluate.sh`, `collect.py`, `evolve-start.sh`, `evolve-continue.sh`, `try-proposer.sh`: the same commands as in
  `decorum/evolver/`, run from this folder.
- `loop/`: the loop package (with `tests/`, `fake/`, `configs/`, `container/`). `loop/paths.py` builds every path:
  `paths.OWN` is this folder, `paths.SHARED` is `decorum/evolver`.
- `runs/`, `splits/`, `results/`: git-ignored, this clone's own (never the rules Evolver's).

## What it shares with `decorum/evolver` (for now)

Phase 1's files are not copied; the clone reads them from `decorum/evolver/`:
`kernel.lock`, `contracts/`, `check.sh`, `new_version.sh`, `guides/` and `reference/` (exported into the proposer's
workspace), and `hook-requests/`.

## Separate defaults

- Workspace root `~/decorum-evolver-prompt-work` (the configs; replay's `--workspace-root`).
- Docker names `decorum-proposer-prompt-*`, `decorum-net-prompt-*`, `decorum-egress-prompt-*`,
  `decorum-probe-prompt-*`; default image tag `decorum-proposer-prompt:latest`
  (`docker build -t decorum-proposer-prompt:latest decorum/evolver_prompt/loop/container`).
- The host evaluate lock (`eval.lock_path`, `~/.decorum/evaluate.lock`) stays shared on purpose: one host, one
  evaluation at a time.

## Tests

`base_forum/scripts/test_all.sh evolver-prompt` runs `decorum/evolver_prompt/loop/tests` in its own pytest process
(the package is also named `loop`), with the same markers as the `evolver` suite.
