#!/usr/bin/env bash
# try-proposer.sh: replay an earlier Evolver run's noise trials into one proposer round, up to the end of stage 0
# (loop/replay.py). No team run runs again; only the proposer's session can cost money.
#
#   decorum/evolver_silo/try-proposer.sh --run <earlier run> [--proposer fake|stub-container|claude|codex] \
#       [--tasks-dir DIR] [--silo-bench-dir DIR] [--python PY] [--max-cost-usd X] [--model ID]
#
# The earlier run is any run of this arm whose noise run is complete (its task_classes.json exists), e.g. an explore
# run started with `evolve-start.sh ... --rounds 0` (the base pass only), also a free one on the fake backend. The report is
# <replay run>/report/report.md. The proposer workspace is exported from committed files (git archive), so run it
# from a checkout where this arm is committed.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
export PYTHONDONTWRITEBYTECODE=1
if command -v uv >/dev/null 2>&1; then
  exec uv run --no-project --with pyyaml --with jsonschema python "$HERE/loop/replay.py" "$@"
fi
exec python3 "$HERE/loop/replay.py" "$@"
