#!/usr/bin/env bash
# select-and-test.sh: VALIDATION and TEST after an explore run of the Silo-Bench Evolver (loop/explore_finalists.py):
# the top 3 accepted versions by EVOLVE score run 2 passes each on the validation split, the best goes once to the
# test split (2 passes) with the base c000 beside it.
#
#   decorum/evolver_silo/select-and-test.sh --run <run folder> [--dry-run] [--skip-credit-check] [--parallel P]
#       [--budget-usd X] [--validation-dataset PATH] [--test-dataset PATH]
#
# The splits default to the one validation-*.json and the one test-*.json under decorum/evolver_silo/splits/. It costs
# what the run's trials cost. Run it again after a kill: finished calls are kept.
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

run_loop explore_finalists.py "$@"
