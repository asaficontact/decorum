#!/usr/bin/env bash
# select-and-test.sh: VALIDATION and TEST after an explore run (owner decision, 2026-12-02; loop/explore_select.py):
# the top 3 accepted versions by EVOLVE score, 2 passes each on validation-20, the best goes once to test-30 (2 passes)
# with the lead base beside it; the report puts both beside the TEST baselines in results/baseline/.
#
#   decorum/evolver_prompt/select-and-test.sh --run <run folder> [--dry-run] [--finalists 3] [--validation-passes 2]
#       [--test-passes 2] [--no-base-arm] [--validation <file>] [--test <file>] [--baselines <csv>] [--parallel N]
#   decorum/evolver_prompt/select-and-test.sh --run <run folder> --report
#
# Paid like the run (its backend, models and cap). Run it again after a kill: finished calls are kept.
#
# ENV_FILE names the file the trial keys are read from BY NAME (default: this tree's base_forum/.env, else the main
# worktree's); this script never reads it. SWEPRO_DIR defaults to the main worktree's task clone when this tree has none.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TREE="$(cd "$HERE/../.." && pwd -P)"

# node >= 22.18 (check.sh, main.ts): DECORUM_NODE, else PATH, else the newest nvm node that qualifies.
node_ok() { node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit(a>22||(a===22&&b>=18)?0:1)' 2>/dev/null; }
[ -n "${DECORUM_NODE:-}" ] && PATH="$(dirname "$DECORUM_NODE"):$PATH"
if ! node_ok; then
  for bin in $(ls -d "$HOME"/.nvm/versions/node/v*/bin 2>/dev/null | sort -rV); do
    if PATH="$bin:$PATH" node_ok; then PATH="$bin:$PATH"; break; fi
  done
fi
node_ok || { echo "select-and-test: node >= 22.18 is needed (set DECORUM_NODE to its binary)" >&2; exit 2; }
export PATH

MAIN="$(git -C "$TREE" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')"
if [ -z "${ENV_FILE:-}" ]; then
  if [ -f "$TREE/base_forum/.env" ] || [ -z "$MAIN" ]; then
    ENV_FILE="$TREE/base_forum/.env"
  else
    ENV_FILE="$MAIN/base_forum/.env"
  fi
fi
export ENV_FILE
# run_prime.py caps Prime sandboxes at once at 30 unless PRIME_MAX_CONCURRENCY is set; a value already set is kept.
# Every run_prime process on this host shares one admission ledger (~/.cache/decorum/prime-capacity.json): use one value.
export PRIME_MAX_CONCURRENCY="${PRIME_MAX_CONCURRENCY:-150}"
if [ -z "${SWEPRO_DIR:-}" ] && [ ! -d "$TREE/base_forum/.swebench-pro/v2/tasks" ] && [ -n "$MAIN" ] \
   && [ -d "$MAIN/base_forum/.swebench-pro/v2/tasks" ]; then
  export SWEPRO_DIR="$MAIN/base_forum/.swebench-pro"
fi

if command -v uv >/dev/null 2>&1; then
  exec uv run --no-project --with pyyaml --with jsonschema python "$HERE/loop/explore_finalists.py" "$@"
fi
exec python3 "$HERE/loop/explore_finalists.py" "$@"
