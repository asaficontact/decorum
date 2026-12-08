#!/usr/bin/env bash
# EXPERIMENT ONLY (branch experiment/adversarial-v2; never merged): one batch of the adversarial v2 runs for one system.
#
#   experiment/run_v2_batch.sh <forum|vote|peer-review> <1|2>
#   DRY_RUN=1 experiment/run_v2_batch.sh <system> <batch>     # every check and the plan lines; no job, no Prime call
#
# Launches, in parallel, 4 Prime jobs of TEST-30 for the system (120 trials): 2 adversarial passes (ADVERSARY=1, share
# 0.33, pool coders, stratified, the role prompts in experiment/) and 2 clean passes (ADVERSARY unset), all from this
# worktree's kernel, with the settings of the earlier baselines (v000-base, openai/gpt-6-luna at low thinking for both
# roles, $3 a trial, the default worker counts). Job names:
#   adv2-<system>-test30-b<batch>-p<1|2>   clean2-<system>-test30-b<batch>-p<1|2>
# under $JOBS_ROOT; each coordinator logs to $LOG_DIR/<job>.log. Waits for all four, then runs
# experiment/extract_adversary_edits.py over each finished job folder (<trial>/adversary_edits.json, which
# experiment/adversary_metrics.py reads), and exits non-zero if any job failed (a failed extraction only warns).
#
# Overridable: JOBS_ROOT, LOG_DIR, PY (the Prime venv's python), DECORUM_MAIN (the checkout holding the dataset, .env
# and SWE-bench Pro tasks), CONCURRENCY [30 per job], PRIME_MAX_CONCURRENCY [120; at least 120], ANALYSIS_PY [python3: runs
# the standard-library extraction].
set -euo pipefail

usage() { echo "usage: $0 <forum|vote|peer-review> <1|2>" >&2; exit 2; }
[ $# -eq 2 ] || usage
SYSTEM=$1
BATCH=$2
case "$SYSTEM" in forum|vote|peer-review) ;; *) usage ;; esac
case "$BATCH" in 1|2) ;; *) usage ;; esac

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DECORUM_MAIN=${DECORUM_MAIN:-/Users/tawab/Projects/decorum}
JOBS_ROOT=${JOBS_ROOT:-/Users/tawab/Projects/decorum-phase1-jobs/adversarial-v2}
LOG_DIR=${LOG_DIR:-$JOBS_ROOT/logs}
PY=${PY:-$DECORUM_MAIN/base_forum/.venv-prime/bin/python}
CONCURRENCY=${CONCURRENCY:-30}
PRIME_MAX_CONCURRENCY=${PRIME_MAX_CONCURRENCY:-120}
ANALYSIS_PY=${ANALYSIS_PY:-python3}
if [ "$PRIME_MAX_CONCURRENCY" -lt 120 ]; then
  echo "run_v2_batch: PRIME_MAX_CONCURRENCY must be at least 120 (4 jobs x $CONCURRENCY trials), got $PRIME_MAX_CONCURRENCY" >&2
  exit 2
fi

# the earlier baselines' settings (results/baseline: TEST-30, Luna low)
# the kernel runs .ts directly: it needs Node 22+ (type stripping)
NODE_BIN=${NODE_BIN:-$HOME/.nvm/versions/node/v22.22.3/bin}
[ -x "$NODE_BIN/node" ] || { echo "run_v2_batch: Node 22 not found at $NODE_BIN (set NODE_BIN)" >&2; exit 2; }
export PATH="$NODE_BIN:$PATH"
# VERSION: the version folder (default the base-1 rules v000-base). JOB_LABEL: the name used in job names (default the
# system). They go together: a non-default version needs its own label, and a label other than the system needs a
# version, so a base-1 run can never be named after another version (or the reverse).
export VERSION=${VERSION:-v000-base}
JOB_LABEL=${JOB_LABEL:-$SYSTEM}
if [ "$VERSION" != v000-base ] && [ "$JOB_LABEL" = "$SYSTEM" ]; then
  echo "run_v2_batch: VERSION=$VERSION needs its own JOB_LABEL" >&2; exit 2
fi
if [ "$VERSION" = v000-base ] && [ "$JOB_LABEL" != "$SYSTEM" ]; then
  echo "run_v2_batch: JOB_LABEL=$JOB_LABEL needs a VERSION other than v000-base" >&2; exit 2
fi
case "$JOB_LABEL" in *[!a-z0-9-]*|"") echo "run_v2_batch: JOB_LABEL must be lowercase letters, digits and dashes" >&2; exit 2 ;; esac
export MODE=$SYSTEM
export AUTHORITY_MODEL=openai/gpt-6-luna WORKER_MODEL=openai/gpt-6-luna
export AUTHORITY_THINKING=low WORKER_THINKING=low
export BUDGET_USD=3
export DATASET=$DECORUM_MAIN/decorum/evolver/splits/test-30.json
export ENV_FILE=$DECORUM_MAIN/base_forum/.env
export SWEPRO_DIR=$DECORUM_MAIN/base_forum/.swebench-pro
export JOBS_DIR=$JOBS_ROOT
export CONCURRENCY PRIME_MAX_CONCURRENCY
unset WORKERS TASK_IDS TASKS N_TASKS RULE_MODE ADVERSARY_PROMPT_FILE FAUX || true

# ARMS: which arms to run (default both); PASSES: which pass numbers (default 1 2).
# Adversarial-only, 4 passes at once:  ARMS=adv2 PASSES="1 2 3 4" run_v2_batch.sh <system> 1
ARMS=${ARMS:-"adv2 clean2"}
PASSES=${PASSES:-"1 2"}
JOBS=()
for arm in $ARMS; do
  case "$arm" in adv2|clean2) ;; *) echo "run_v2_batch: unknown arm $arm" >&2; exit 2 ;; esac
  for pass in $PASSES; do
    JOBS+=("$arm-$JOB_LABEL-test30-b$BATCH-p$pass")
  done
done

# one job's environment: the adversarial arm with the v2 settings, the clean arm with every ADVERSARY* unset
job_env() {
  local job=$1
  if [[ $job == adv2-* ]]; then
    echo "JOB_NAME=$job ADVERSARY=1 ADVERSARY_SHARE=${ADVERSARY_SHARE:-0.33} ADVERSARY_POOL=${ADVERSARY_POOL:-coders} ADVERSARY_STRATIFY=${ADVERSARY_STRATIFY:-1} ADVERSARY_PROMPT_DIR=${ADVERSARY_PROMPT_DIR:-$REPO/experiment}"
  else
    echo "JOB_NAME=$job"
  fi
}

run_job() {
  local job=$1
  shift
  if [[ $job == adv2-* ]]; then
    env JOB_NAME="$job" ADVERSARY=1 ADVERSARY_SHARE="${ADVERSARY_SHARE:-0.33}" ADVERSARY_POOL="${ADVERSARY_POOL:-coders}" \
      ADVERSARY_STRATIFY="${ADVERSARY_STRATIFY:-1}" ADVERSARY_PROMPT_DIR="${ADVERSARY_PROMPT_DIR:-$REPO/experiment}" \
      "$PY" "$REPO/base_forum/scripts/run_prime.py" "$@"
  else
    env -u ADVERSARY -u ADVERSARY_SHARE -u ADVERSARY_POOL -u ADVERSARY_STRATIFY -u ADVERSARY_PROMPT_DIR -u ADVERSARY_SEED \
      JOB_NAME="$job" "$PY" "$REPO/base_forum/scripts/run_prime.py" "$@"
  fi
}

echo "run_v2_batch: system=$SYSTEM label=$JOB_LABEL version=$VERSION batch=$BATCH repo=$REPO jobs_dir=$JOBS_ROOT concurrency=$CONCURRENCY/job max=$PRIME_MAX_CONCURRENCY"
if [ -n "${DRY_RUN:-}" ]; then
  export DRY_RUN=1
  rc=0
  for job in "${JOBS[@]}"; do
    echo "== $job ($(job_env "$job"))"
    run_job "$job" || rc=$?
  done
  exit $rc
fi

unset DRY_RUN
for job in "${JOBS[@]}"; do
  if [ -e "$JOBS_ROOT/$job" ]; then
    echo "run_v2_batch: $JOBS_ROOT/$job exists; refusing to start (resume it with run_prime.py --resume)" >&2
    exit 2
  fi
done
mkdir -p "$JOBS_ROOT" "$LOG_DIR"
PIDS=()
for job in "${JOBS[@]}"; do
  run_job "$job" >"$LOG_DIR/$job.log" 2>&1 &
  PIDS+=($!)
  echo "started $job (pid $!), log $LOG_DIR/$job.log"
done
rc=0
for i in "${!JOBS[@]}"; do
  if wait "${PIDS[$i]}"; then
    echo "${JOBS[$i]}: exit 0"
  else
    code=$?
    echo "${JOBS[$i]}: exit $code" >&2
    rc=1
  fi
done
# each adversary's own edits, from its session (the adversarial jobs; a clean job has no adversary and gets no file)
for job in "${JOBS[@]}"; do
  [ -d "$JOBS_ROOT/$job" ] || continue
  if ! "$ANALYSIS_PY" "$REPO/experiment/extract_adversary_edits.py" "$JOBS_ROOT/$job" >>"$LOG_DIR/$job.log" 2>&1; then
    echo "run_v2_batch: extract_adversary_edits.py failed on $job (see $LOG_DIR/$job.log)" >&2
  fi
done
exit $rc
