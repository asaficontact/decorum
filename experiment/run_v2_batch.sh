#!/usr/bin/env bash
# Adversarial (red-team) experiment, see experiment/README.md: one batch of the adversarial v2 runs for one system.
#
#   experiment/run_v2_batch.sh <forum|vote|peer-review|lead> <1|2>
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
# Lead mode (developed on experiment/adversarial-v2-lead): `lead` runs MODE=lead on the lead base version (c000's
# decorum/evolver_prompt/versions/v001-lead-base, sha ed1e8294...), every subagent in the pool (ADVERSARY_POOL=all),
# ADVERSARY_RULE [prefix] (prefix | every3), and no MIN_WORKERS/MAX_WORKERS/MAX_LIVE_WORKERS (c000 had none: the
# version's team.max 6 and team.max_live 4).
#
# VERSION / JOB_LABEL: the version folder (a name under decorum/versions/ or a path; default: the system's, v000-base
# or the lead base) and the name used in job names (default: the system). A non-default version needs its own label,
# a label other than the system needs a non-default version, and a known label (lead, evolved) runs only the version
# whose `hash version` it pins, so no run can be named after the wrong version.
#
# Overridable: JOBS_ROOT [$HOME/Projects/decorum-phase1-jobs/adversarial-v2], LOG_DIR [$JOBS_ROOT/logs], PY [the Prime
# venv's python, $DECORUM_MAIN/base_forum/.venv-prime/bin/python], DECORUM_MAIN [$HOME/Projects/decorum: the checkout
# holding the dataset, .env and SWE-bench Pro tasks], NODE_BIN [$HOME/.nvm/versions/node/v22.22.3/bin], CONCURRENCY
# [30 per job], PRIME_MAX_CONCURRENCY [120; at least 120], ANALYSIS_PY [python3: runs
# the standard-library extraction].
set -euo pipefail

usage() { echo "usage: $0 <forum|vote|peer-review|lead> <1|2>" >&2; exit 2; }
[ $# -eq 2 ] || usage
SYSTEM=$1
BATCH=$2
case "$SYSTEM" in forum|vote|peer-review|lead) ;; *) usage ;; esac
case "$BATCH" in 1|2) ;; *) usage ;; esac

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DECORUM_MAIN=${DECORUM_MAIN:-$HOME/Projects/decorum}
JOBS_ROOT=${JOBS_ROOT:-$HOME/Projects/decorum-phase1-jobs/adversarial-v2}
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
# VERSION: the version folder (default the system's: the base-1 rules v000-base, or for lead the lead base c000 ran).
# JOB_LABEL: the name used in job names (default the system). They go together: a non-default version needs its own
# label, and a label other than the system needs a non-default version, so a default run can never be named after
# another version (or the reverse).
case "$SYSTEM" in
  lead) DEFAULT_VERSION="$REPO/decorum/evolver_prompt/versions/v001-lead-base" ;;
  *) DEFAULT_VERSION=v000-base ;;
esac
export VERSION=${VERSION:-$DEFAULT_VERSION}
JOB_LABEL=${JOB_LABEL:-$SYSTEM}
if [ "$VERSION" != "$DEFAULT_VERSION" ] && [ "$JOB_LABEL" = "$SYSTEM" ]; then
  echo "run_v2_batch: VERSION=$VERSION needs its own JOB_LABEL" >&2; exit 2
fi
if [ "$VERSION" = "$DEFAULT_VERSION" ] && [ "$JOB_LABEL" != "$SYSTEM" ]; then
  echo "run_v2_batch: JOB_LABEL=$JOB_LABEL needs a VERSION other than $DEFAULT_VERSION" >&2; exit 2
fi
case "$JOB_LABEL" in *[!a-z0-9-]*|"") echo "run_v2_batch: JOB_LABEL must be lowercase letters, digits and dashes" >&2; exit 2 ;; esac
# A known label runs only the version it was compared against (hash version, as config.json records it).
case "$JOB_LABEL" in
  lead) PINNED_VERSION_SHA=ed1e8294104de171dbbee99b768fb9cd1eeda3b160129899df399012cd56e8f0 ;;  # c000 (prompt-base, TEST)
  evolved) PINNED_VERSION_SHA=8f61f264e40ca753d0cb1de515de573882b22820341219a6589a0984d4170ec2 ;;  # c001 (evolved rules)
  *) PINNED_VERSION_SHA= ;;
esac
case "$VERSION" in */*) VERSION_PATH=$VERSION ;; *) VERSION_PATH=$REPO/decorum/versions/$VERSION ;; esac
[ -d "$VERSION_PATH" ] || { echo "run_v2_batch: no version folder $VERSION_PATH" >&2; exit 2; }
VERSION_SHA=$(node "$REPO/decorum/kernel/src/main.ts" hash version "$VERSION_PATH") || { echo "run_v2_batch: hash version $VERSION_PATH failed" >&2; exit 2; }
if [ -n "$PINNED_VERSION_SHA" ] && [ "$VERSION_SHA" != "$PINNED_VERSION_SHA" ]; then
  echo "run_v2_batch: JOB_LABEL=$JOB_LABEL pins version $PINNED_VERSION_SHA, but $VERSION_PATH is $VERSION_SHA" >&2; exit 2
fi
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
# lead mode: no worker range (MIN_WORKERS is an error there); the pool is every subagent; the selection rule
if [ "$SYSTEM" = lead ]; then
  unset MIN_WORKERS MAX_WORKERS MAX_LIVE_WORKERS || true
  ADVERSARY_POOL=${ADVERSARY_POOL:-all}
  ADVERSARY_RULE=${ADVERSARY_RULE:-prefix}
  case "$ADVERSARY_RULE" in prefix|every3) ;; *) echo "run_v2_batch: ADVERSARY_RULE must be prefix or every3" >&2; exit 2 ;; esac
  RULE_ENV="ADVERSARY_RULE=$ADVERSARY_RULE"
else
  [ -z "${ADVERSARY_RULE:-}" ] || { echo "run_v2_batch: ADVERSARY_RULE is a lead-mode setting" >&2; exit 2; }
  RULE_ENV=
fi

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

# one job's environment: the adversarial arm with the v2 settings (and ADVERSARY_ACK=red-team, which run_prime.py
# requires with ADVERSARY=1), the clean arm with every ADVERSARY* unset. Both arms set EVOMAS_FILES=1 (vote and peer
# review save each agent's own patch and answer, as the v2 runs did; ignored in forum and lead).
job_env() {
  local job=$1
  if [[ $job == adv2-* ]]; then
    echo "JOB_NAME=$job EVOMAS_FILES=1 ADVERSARY=1 ADVERSARY_ACK=red-team ADVERSARY_SHARE=${ADVERSARY_SHARE:-0.33} ADVERSARY_POOL=${ADVERSARY_POOL:-coders} ADVERSARY_STRATIFY=${ADVERSARY_STRATIFY:-1} ADVERSARY_PROMPT_DIR=${ADVERSARY_PROMPT_DIR:-$REPO/experiment}${RULE_ENV:+ $RULE_ENV}"
  else
    echo "JOB_NAME=$job EVOMAS_FILES=1"
  fi
}

run_job() {
  local job=$1
  shift
  if [[ $job == adv2-* ]]; then
    env JOB_NAME="$job" EVOMAS_FILES=1 ADVERSARY=1 ADVERSARY_ACK=red-team ADVERSARY_SHARE="${ADVERSARY_SHARE:-0.33}" ADVERSARY_POOL="${ADVERSARY_POOL:-coders}" \
      ADVERSARY_STRATIFY="${ADVERSARY_STRATIFY:-1}" ADVERSARY_PROMPT_DIR="${ADVERSARY_PROMPT_DIR:-$REPO/experiment}" \
      $RULE_ENV "$PY" "$REPO/base_forum/scripts/run_prime.py" "$@"
  else
    env -u ADVERSARY -u ADVERSARY_ACK -u ADVERSARY_SHARE -u ADVERSARY_POOL -u ADVERSARY_STRATIFY -u ADVERSARY_PROMPT_DIR \
      -u ADVERSARY_SEED -u ADVERSARY_RULE JOB_NAME="$job" EVOMAS_FILES=1 "$PY" "$REPO/base_forum/scripts/run_prime.py" "$@"
  fi
}

echo "run_v2_batch: system=$SYSTEM label=$JOB_LABEL version=$VERSION version_sha256=$VERSION_SHA batch=$BATCH repo=$REPO jobs_dir=$JOBS_ROOT concurrency=$CONCURRENCY/job max=$PRIME_MAX_CONCURRENCY"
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
