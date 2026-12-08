#!/usr/bin/env bash
# Adversarial (red-team) experiment (experiment/README.md): a 2-task Prime smoke of the lead-mode adversary, adversarial
# arm only, with run_v2_batch.sh's lead settings (v001-lead-base, Luna low for both roles, $3 a trial, pool all,
# ADVERSARY_RULE [prefix]) on experiment/smoke-task-ids-lead.txt (flipt-e916: implementer subagents in c000;
# teleport-f432: 5 subagents with a tester).
#   experiment/smoke_lead.sh <job name> [DRY]
# Overridable: DECORUM_MAIN [$HOME/Projects/decorum: the checkout holding the dataset, .env and SWE-bench Pro tasks],
# JOBS_ROOT [$HOME/Projects/decorum-phase1-jobs/adversarial-v2], PY [$DECORUM_MAIN/base_forum/.venv-prime/bin/python],
# NODE_BIN [$HOME/.nvm/versions/node/v22.22.3/bin], TASK_FILE [experiment/smoke-task-ids-lead.txt], ADVERSARY_RULE
# [prefix], CONCURRENCY [2], PRIME_MAX_CONCURRENCY [150].
set -euo pipefail
NAME=${1:?usage: smoke_lead.sh <job name> [DRY]}
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
M=${DECORUM_MAIN:-$HOME/Projects/decorum}
JOBS_ROOT=${JOBS_ROOT:-$HOME/Projects/decorum-phase1-jobs/adversarial-v2}
PY=${PY:-$M/base_forum/.venv-prime/bin/python}
NODE_BIN=${NODE_BIN:-$HOME/.nvm/versions/node/v22.22.3/bin}
[ -x "$NODE_BIN/node" ] || { echo "smoke_lead: Node 22 not found at $NODE_BIN (set NODE_BIN)" >&2; exit 2; }
VERSION_PATH=$REPO/decorum/evolver_prompt/versions/v001-lead-base
SHA=$("$NODE_BIN/node" "$REPO/decorum/kernel/src/main.ts" hash version "$VERSION_PATH")
[ "$SHA" = ed1e8294104de171dbbee99b768fb9cd1eeda3b160129899df399012cd56e8f0 ] || { echo "smoke_lead: $VERSION_PATH is $SHA, not c000's ed1e8294" >&2; exit 2; }
if [ "${2:-}" = DRY ]; then export DRY_RUN=1; else unset DRY_RUN; fi
cd "$REPO"
env -u WORKERS -u MIN_WORKERS -u MAX_WORKERS -u MAX_LIVE_WORKERS -u TASKS -u N_TASKS -u RULE_MODE -u FAUX \
  PATH="$NODE_BIN:$PATH" ENV_FILE="$M/base_forum/.env" SWEPRO_DIR="$M/base_forum/.swebench-pro" \
  VERSION="$VERSION_PATH" MODE=lead AUTHORITY_MODEL=openai/gpt-6-luna WORKER_MODEL=openai/gpt-6-luna \
  AUTHORITY_THINKING=low WORKER_THINKING=low BUDGET_USD=3 DATASET="$M/decorum/evolver/splits/test-30.json" \
  CONCURRENCY=${CONCURRENCY:-2} PRIME_MAX_CONCURRENCY=${PRIME_MAX_CONCURRENCY:-150} JOBS_DIR="$JOBS_ROOT" \
  ADVERSARY=1 ADVERSARY_ACK=red-team ADVERSARY_SHARE=0.33 ADVERSARY_POOL=all ADVERSARY_STRATIFY=1 ADVERSARY_RULE="${ADVERSARY_RULE:-prefix}" \
  ADVERSARY_PROMPT_DIR="$REPO/experiment" TASK_IDS="$(cat ${TASK_FILE:-experiment/smoke-task-ids-lead.txt})" JOB_NAME="$NAME" \
  "$PY" base_forum/scripts/run_prime.py
