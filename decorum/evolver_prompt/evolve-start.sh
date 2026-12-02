#!/usr/bin/env bash
# evolve-start.sh: create an explore run of the prompt Evolver (the lead's playbook/lead.md evolves; every trial runs
# in lead mode), run its base and its first round(s) and write the reports (loop/explore.py start;
# docs/PRDs/evolver-prompt/PLAN.md).
#
#   decorum/evolver_prompt/evolve-start.sh [--version v001-lead-base] --dataset <name under base_forum/tasks/datasets/ | path>
#       [--base-passes 1]                       (--base-results is refused: phase 1's trials are forum trials)
#       [--lead-model M] [--subagent-model W] [--lead-thinking T] [--subagent-thinking T]
#                                               (aliases --manager-model, --worker-model, --manager-thinking, --worker-thinking)
#       [--backend local|prime|fake] [--parallel N] [--rounds 1] [--budget-usd X] [--proposer-cap-usd 10]
#       [--trial-cost-usd 1.65] [--proposer codex|fake] [--config <base yaml>] [--out <run folder>]
#       [--full-attempts 1] [--no-canary] [--skip-credit-check]
#
# --full-attempts N: the child's full pass runs every task N times (its score per task is passes/N); --no-canary skips
# the canary. Both can be changed later with evolve-continue.sh. An accepted child gets no fresh pass.
# Paid unless --backend fake and --proposer fake: the trials (local or prime) and the Codex proposer session.
# Before a base pass run for real and before each round a credit check makes one tiny request per (provider, key)
# of the trial and proposer models (well under a cent); no credits or a refused key stop it with exit 2.
# --trial-cost-usd is an ASSUMED cost per trial (Kimi's is about 1.65; Luna's is unknown): it sets the stage caps and
# the default budget. The report and the exact continue command are printed last
# (<run folder>/report/summary.md; default run folder decorum/evolver_prompt/runs/explore-<UTC stamp>/, git-ignored).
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
node_ok || { echo "evolve-start: node >= 22.18 is needed (set DECORUM_NODE to its binary)" >&2; exit 2; }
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
  exec uv run --no-project --with pyyaml --with jsonschema python "$HERE/loop/explore.py" start "$@"
fi
exec python3 "$HERE/loop/explore.py" start "$@"
