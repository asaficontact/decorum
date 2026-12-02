#!/usr/bin/env bash
# evolve-supervise.sh: the overnight driver of an explore run: calls evolve-continue's logic one round at a time
# until N more rounds have ended, resuming after a crash, stopping on K rounds in a row without an accepted child, a
# budget stop, a refusal or a hold (loop/supervise.py; docs/PRDs/status/handover/explore-runs.md).
#
#   decorum/evolver_prompt/evolve-supervise.sh --run <run folder> --rounds N [--stop-after-rejections 4] [--max-resumes 3]
#       [--budget-usd X] [--full-attempts N] [--no-canary | --canary] [--skip-credit-check]
#       [--release-hold "<reason>"] [--retest cNNN] [--then-finalists]
#
# Paid like the run it continues. Writes <run>/host/explore/supervisor.log (one timestamped line per event).
# --then-finalists: after the rounds end (N rounds, or the K-rejections stop), run select-and-test.sh (paid).
#
# ENV_FILE names the file the trial and proposer keys are read from BY NAME (default: this tree's base_forum/.env,
# else the main worktree's); this script never reads it. SWEPRO_DIR defaults to the main worktree's task clone when
# this tree has none.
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
node_ok || { echo "evolve-supervise: node >= 22.18 is needed (set DECORUM_NODE to its binary)" >&2; exit 2; }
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
  exec uv run --no-project --with pyyaml --with jsonschema python "$HERE/loop/supervise.py" "$@"
fi
exec python3 "$HERE/loop/supervise.py" "$@"
