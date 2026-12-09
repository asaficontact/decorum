#!/usr/bin/env bash
# evolve-start.sh: create an explore run of the Silo-Bench Evolver (a team's rulebook.py and wiring.json evolve; every
# trial is one Silo-Bench team run), run its base and its first round(s) and write the reports (loop/explore.py
# start; decorum/evolver_silo/README.md).
#
#   decorum/evolver_silo/evolve-start.sh --dataset <name under decorum/evolver_silo/splits/ | path>
#       --model local/<served model> --api-base http://127.0.0.1:8101/v1 [--thinking on|off] [--max-rounds 30]
#       [--temperature T --top-p P --top-k K --max-tokens N --context-limit N] [--runs-per-endpoint n,n]
#       [--arm rules|topology|both] [--version v000-silo-base] [--base-passes 1] [--full-attempts 1]
#       [--backend local|fake] [--parallel N] [--rounds 1] [--budget-usd X] [--trial-cost-usd 0.10]
#       [--proposer codex|fake] [--proposer-model M --proposer-usd-in X --proposer-usd-out Y]
#       [--proposer-cap-usd 10] [--config <base yaml>] [--out <run folder>] [--canary] [--skip-credit-check]
#
# `--help` lists every flag. --model scripted/scripted runs the real engine with a stand-in that calls no model
# (free; for checking the pipeline). --backend fake --proposer fake runs the loop alone on fixture trials (free).
# A team run on your own model server costs nothing; the Codex proposer session is paid (at most --proposer-cap-usd
# per session). Before each round a credit check makes one tiny request with the proposer's key; no credits or a
# refused key stop the run with exit 2 before anything is spent.
# The report and the exact continue command are printed last (<run folder>/report/summary.md; default run folder
# decorum/evolver_silo/runs/explore-<UTC stamp>/, git-ignored).
#
# The Silo-Bench checkout is SILO_BENCH_DIR (--silo-bench-dir), else the folder this repository was cloned into; its
# Python is SILO_PYTHON (--python), else its .venv, else `uv run --project <checkout> python`. The task folders are
# SILO_TASKS_DIR (--tasks-dir), else decorum/evolver_silo/tasks (silo/make_datasets.py builds them).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TREE="$(cd "$HERE/../.." && pwd -P)"

# A node >= 22.18 is used when there is one (the kernel's own `hash kernel`); without one the Python reference
# implementation of the same hash is used, so node is not needed. DECORUM_NODE names a binary to prefer.
[ -n "${DECORUM_NODE:-}" ] && PATH="$(dirname "$DECORUM_NODE"):$PATH"
export PATH

# ENV_FILE: the file the keys are read from BY NAME (SILO_API_KEY for the team's model server, the proposer's key).
# Default: this arm's .env, else base_forum/.env of this tree, else of the main worktree. Never read here.
MAIN="$(git -C "$TREE" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')"
if [ -z "${ENV_FILE:-}" ]; then
  if [ -f "$HERE/.env" ]; then ENV_FILE="$HERE/.env"
  elif [ -f "$TREE/base_forum/.env" ] || [ -z "$MAIN" ]; then ENV_FILE="$TREE/base_forum/.env"
  else ENV_FILE="$MAIN/base_forum/.env"
  fi
fi
export ENV_FILE
export PYTHONDONTWRITEBYTECODE=1

run_loop() {  # run_loop <script under loop/> <args...>: with pyyaml and jsonschema (uv when there is one)
  local script="$1"; shift
  if command -v uv >/dev/null 2>&1; then
    exec uv run --no-project --with pyyaml --with jsonschema python "$HERE/loop/$script" "$@"
  fi
  exec python3 "$HERE/loop/$script" "$@"
}

run_loop explore.py start "$@"
