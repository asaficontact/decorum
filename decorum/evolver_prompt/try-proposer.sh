#!/usr/bin/env bash
# try-proposer.sh: replay phase 1's base-1 hard-20 trials into ONE Evolver proposer round, through the Evolver's own
# code (collect.py, digest.py, workspace.py, proposer.run, phase 1's new_version.sh); see loop/replay.py.
#
# REFUSED in the prompt Evolver (exit 2): phase 1's trials are forum trials and this Evolver's base runs in lead mode.
# For a free end-to-end proof: decorum/evolver_prompt/evolve-start.sh --backend fake --proposer fake.
#
#   decorum/evolver_prompt/try-proposer.sh [--proposer fake|stub-container|claude|codex] [--config f] [--max-cost-usd 10]
#                                   [--timeout-sec 900] [--model id] [--key-env NAME] [--image decorum-proposer-prompt:latest]
#                                   [--summary md] [--jobs-dir dir] [--out run-folder]
#
# fake (the default) and stub-container spend nothing; claude and codex run one real, paid session in the container.
# The report folder is printed last: <run folder>/report/report.md (default run folder
# decorum/evolver_prompt/runs/replay/<timestamp>/, git-ignored).
#
# ENV_FILE names the file the proposer key is read from BY NAME by loop/proposer.py (default: this tree's
# base_forum/.env, else the main checkout's); this script never reads it.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
TREE="$(cd "$HERE/../.." && pwd -P)"

# node >= 22.18 (main.ts): DECORUM_NODE, else PATH, else the newest nvm node that qualifies.
node_ok() { node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit(a>22||(a===22&&b>=18)?0:1)' 2>/dev/null; }
[ -n "${DECORUM_NODE:-}" ] && PATH="$(dirname "$DECORUM_NODE"):$PATH"
if ! node_ok; then
  for bin in $(ls -d "$HOME"/.nvm/versions/node/v*/bin 2>/dev/null | sort -rV); do
    if PATH="$bin:$PATH" node_ok; then PATH="$bin:$PATH"; break; fi
  done
fi
node_ok || { echo "try-proposer: node >= 22.18 is needed (set DECORUM_NODE to its binary)" >&2; exit 2; }
export PATH

if [ -z "${ENV_FILE:-}" ]; then
  if [ -f "$TREE/base_forum/.env" ]; then
    ENV_FILE="$TREE/base_forum/.env"
  else
    MAIN="$(git -C "$TREE" worktree list --porcelain | sed -n '1s/^worktree //p')"
    ENV_FILE="$MAIN/base_forum/.env"
  fi
fi
export ENV_FILE

if command -v uv >/dev/null 2>&1; then
  exec uv run --no-project --with pyyaml --with jsonschema python "$HERE/loop/replay.py" "$@"
fi
exec python3 "$HERE/loop/replay.py" "$@"
