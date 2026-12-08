#!/usr/bin/env bash
# evolve-continue.sh: resume an explore run of the prompt Evolver (lead mode): raise its cap if asked, finish a round left mid-way, run N more
# rounds and rebuild the reports (loop/explore.py continue; docs/PRDs/status/handover/explore-runs.md).
#
#   decorum/evolver_prompt/evolve-continue.sh --run <run folder> --rounds N [--budget-usd X] [--release-hold "<reason>"]
#       [--retest cNNN] [--full-attempts N] [--no-canary | --canary] [--skip-credit-check]
#
# Paid like the run it continues. --budget-usd raises the run's cap (evolve.py raise-cap; never lowers it).
# --retest cNNN: the first of the N rounds re-tests the proposal of a voided round (no proposer session).
# --full-attempts N, --no-canary, --canary: the round settings for the rounds started from now on (the child's full
# pass runs every task N times; no canary); with --rounds 0 while a round runs, only the settings change.
# Before each round a credit check makes one tiny request per (provider, key) (well under a cent).
#
# ENV_FILE names the file the trial and proposer keys are read from BY NAME (default: this tree's base_forum/.env,
# else the main worktree's); this script never reads it. SWEPRO_DIR defaults to the main worktree's task clone when
# this tree has none.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TREE="$(cd "$HERE/../.." && pwd -P)"

# node >= 22.18 (main.ts: the faux lead smoke of stage 0, faux trials): DECORUM_NODE, else PATH, else the newest nvm node that qualifies.
node_ok() { node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit(a>22||(a===22&&b>=18)?0:1)' 2>/dev/null; }
[ -n "${DECORUM_NODE:-}" ] && PATH="$(dirname "$DECORUM_NODE"):$PATH"
if ! node_ok; then
  for bin in $(ls -d "$HOME"/.nvm/versions/node/v*/bin 2>/dev/null | sort -rV); do
    if PATH="$bin:$PATH" node_ok; then PATH="$bin:$PATH"; break; fi
  done
fi
node_ok || { echo "evolve-continue: node >= 22.18 is needed (set DECORUM_NODE to its binary)" >&2; exit 2; }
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
  exec uv run --no-project --with pyyaml --with jsonschema python "$HERE/loop/explore.py" continue "$@"
fi
exec python3 "$HERE/loop/explore.py" continue "$@"
