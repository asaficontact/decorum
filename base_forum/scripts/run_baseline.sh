#!/usr/bin/env bash
# Run the Decorum base forum (or the single-agent, majority-vote, peer-review or lead condition) on DeepSWE or SWE-bench Pro tasks with
# Pier and Docker.
#
#   base_forum/scripts/run_baseline.sh                          # DeepSWE: the 10 baseline tasks, forum mode
#   BENCHMARK=swebenchpro base_forum/scripts/run_baseline.sh    # SWE-bench Pro V2: the 10 tasks in tasks/swebenchpro-10.tsv
#   MODE=single base_forum/scripts/run_baseline.sh              # the same tasks, one agent, no forum
#   VERSION=path/to/version base_forum/scripts/run_baseline.sh  # another version folder (default v000-base)
#   RULE_MODE="task.close=describe_only thread.join=describe_only" base_forum/scripts/run_baseline.sh   # two rules described only
#   MODE=vote WORKERS=5 base_forum/scripts/run_baseline.sh      # EvoMAS's majority vote: 5 workers, one aggregator
#   MODE=peer-review WORKERS=6 base_forum/scripts/run_baseline.sh   # EvoMAS's peer review: 6 creators, reviewers, revisers
#   MODE=lead base_forum/scripts/run_baseline.sh                # one lead agent that delegates to subagents it spawns
#   DATASET=collaborators-10 MODE=vote base_forum/scripts/run_baseline.sh   # a named dataset (tasks/datasets/)
#   DATASET=path/to/set.json TASK_IDS=id1,id2 base_forum/scripts/run_baseline.sh   # two tasks of a dataset file
#   N_TASKS=1 base_forum/scripts/run_baseline.sh                # just the first task, to check the setup
#   DRY_RUN=1 base_forum/scripts/run_baseline.sh                # check, print the Pier command and stop (no Docker,
#                                                               # no Pier, no clone, no env file needed)
#   FAUX=smoke N_TASKS=1 base_forum/scripts/run_baseline.sh     # scripted agents, no key, no cost: checks Docker + Pier
#
# Settings (environment variables, defaults in brackets):
#   BENCHMARK [deepswe]                deepswe | swebenchpro (SWE-bench Pro V2, Scale's Harbor tasks)
#   MODE [forum]                       forum | single | vote | peer-review | lead
#   AUTHORITY_MODEL [openai/gpt-6-luna]  in vote and peer-review mode, the aggregator's model (AUTHORITY_THINKING its
#                                      thinking); the other agents run on WORKER_MODEL. In lead mode the lead's
#                                      model (the kernel's --manager-model), its subagents' WORKER_MODEL
#   WORKER_MODEL [openai/gpt-6-luna]  a model's provider names the key the env file must hold (openai: OPENAI_API_KEY)
#   AUTHORITY_THINKING [low]           off | minimal | low | medium | high | xhigh | max (the leaderboard ran K3 at max)
#   WORKER_THINKING [low]
#   VERSION [v000-base]                the version the kernel runs: a name under decorum/versions/, or the path of a
#                                      version folder (RULEBOOK is gone: setting it is an error that names VERSION)
#   TASKS [per benchmark]              a TSV whose first column is the task id (# lines and the header are skipped)
#   N_TASKS [all]                      run only the first N tasks of the list
#   CONCURRENCY [2]                    trials at once, a whole number >= 1
#   MIN_WORKERS, MAX_WORKERS          the fewest and most members per task (default: the version's rulebook, 3 and 6
#                                      in v000-base)
#   MAX_LIVE_WORKERS, BUDGET_USD       workers at once, and the spend cap per task in dollars (default: the version's
#                                      rulebook); recorded as overrides forum.team.min, forum.team.max,
#                                      forum.team.max_live and limits.usd_per_trial; the adapter passes them to the
#                                      kernel as these --set overrides (R-25, B-5). Lead mode: MAX_WORKERS caps
#                                      the subagents of a trial and MAX_LIVE_WORKERS those at once; it has no
#                                      minimum, so MIN_WORKERS exits 2
#   WORKERS [5 vote, 6 peer-review]    vote and peer-review mode: the agents in each layer (1-20; EvoMAS's pools have 6)
#   AGGREGATOR_RESERVE [0.15, 0.45]    vote and peer-review mode: the share of the dollars and the clock kept for the
#                                      read-only layers after the coding agents
#   DATASET                            a named dataset (scripts/datasets.py list), or the path of a dataset file
#                                      (decorum/evolver/contracts/layouts.md section 6): its tasks and its benchmark,
#                                      instead of TASKS and BENCHMARK; the run records it as <slug>@<hash>
#   TASK_IDS                           with DATASET: only these of its tasks, comma-separated, no spaces, in this order
#   RULE_MODE [all=enforce]            one or more space-separated entries all=enforce, all=describe_only or
#                                      <rule-key>=describe_only (cli.md 5.2, 7.2): passed as --ak rule_mode=..., one
#                                      kernel --rule-mode per entry; recorded as rule_mode and rule_modes in the job
#                                      config. A malformed entry or a rule key the version lacks exits 2; outside
#                                      forum mode only all=enforce
#   RETRIES [0]                        retry a trial that fails on infrastructure (Docker, network, a crash) up to N
#                                      times during the run; Pier never retries a timeout or a grading error this way.
#                                      After a run, scripts/retry_failed.py retries any failed task, timeouts included.
#   CPUS, MEMORY_MB                    per trial sandbox. DeepSWE: 4 CPUs / 8192 MB (its tasks ask 2 / 8192).
#                                      SWE-bench Pro: unset, so each task runs with its own settings (1 CPU / 4096 MB).
#   ENV_FILE [base_forum/.env]         must define MOONSHOT_API_KEY (or the key for your provider)
#   DEEPSWE_DIR [base_forum/.deep-swe]  SWEPRO_DIR [base_forum/.swebench-pro]   cloned there if missing
#   JOBS_DIR [base_forum/jobs]   JOB_NAME [<benchmark>-<mode>-<dataset or version>-<UTC time>]
#                                      the job is written to exactly $JOBS_DIR/$JOB_NAME, which must not exist yet;
#                                      the launcher prints it as the line "job: <absolute path>"
#
# Stop file (cli.md section 7.5): Pier is started through the adapter's entry point base_forum/pier_adapter/pier-launch
# (the arguments of `pier run`; Pier pinned to datacurve-pier 0.3.1). While $JOBS_DIR/$JOB_NAME/STOP exists no
# further trial starts (a start after the first CONCURRENCY waits 10 s after the last trial end, then checks); trials
# already running finish. At the end the launcher prints "stopped: <n> task(s) not started: <ids>" and exits 3.
#
# The job's config.json (Pier's) gains the member `decorum` (B-6, contracts/layouts.md section 9.3): the version, its
# folder, both content hashes, the mode, rule mode, overrides, dataset, tasks and the run environment. It is built
# before Pier starts (a real launch needs node on PATH, or DECORUM_NODE, for the kernel's `main.ts hash`) and added to
# config.json when Pier exits.
#
# The launcher contract (settings, messages, exit codes) is decorum/evolver/contracts/cli.md section 7: this script
# exits 2 on its own checks, 3 when the stop file kept a task from starting, otherwise with Pier's exit code.
# Time: each task's own agent time limit ([agent] timeout_sec in its task.toml) is enforced by Pier; the runtime is told
# to stop 120 s before the shortest one, so it always writes its summary and hands over its work before Pier stops it.
# Commits: DeepSWE grades the committed diff, so the authority commits. SWE-bench Pro grades the working tree, so
# nobody commits (commit=false), and any commit an agent makes is undone at the end with its changes kept.
set -euo pipefail

BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Prime owns its image preparation, networking and isolated grading; it never needs local Docker.
if [ "${BACKEND:-local}" = prime ]; then
  PRIME_PYTHON="${DECORUM_PRIME_PYTHON:-$BASE/.venv-prime/bin/python}"
  [ -x "$PRIME_PYTHON" ] || { echo 'Prime runtime missing: see base_forum/README.md (Prime setup)' >&2; exit 2; }
  if [ -n "${PRIME_RESUME:-}" ]; then
    exec "$PRIME_PYTHON" "$BASE/scripts/run_prime.py" --resume "$PRIME_RESUME"
  fi
  exec "$PRIME_PYTHON" "$BASE/scripts/run_prime.py"
fi
[ "${BACKEND:-local}" = local ] || { echo 'BACKEND must be local or prime' >&2; exit 2; }

die() { echo "run_baseline: $*" >&2; exit 2; }
# Pier's entry point with the stop file (cli.md 7.5): `pier run`'s arguments, Pier's own Python.
PIER_LAUNCH="$BASE/pier_adapter/pier-launch"

# RULEBOOK was replaced by VERSION in phase 1 M3 (cli.md section 7.2): a rulebook is never silently dropped.
[ -z "${RULEBOOK:-}" ] || die "RULEBOOK is no longer read: set VERSION to a version name under decorum/versions/ or the path of a version folder (RULEBOOK '$RULEBOOK')"

# Files this script makes for itself, removed on any exit.
tmp_files=()
cleanup() { if [ "${#tmp_files[@]}" -gt 0 ]; then rm -f "${tmp_files[@]}"; fi; }
trap cleanup EXIT

# The rule mode (W4.24): space-separated entries, checked against the version below.
rule_entries=(); read -r -a rule_entries <<<"${RULE_MODE:-}" || true

# TASK_IDS picks tasks of a dataset, in its own order (cli.md section 7.2, task list).
TASK_IDS="${TASK_IDS:-}"
if [ -n "$TASK_IDS" ]; then
  [ -n "${DATASET:-}" ] || die "TASK_IDS needs DATASET: it names tasks of a dataset"
  [ -z "${TASKS:-}" ] || die "give TASK_IDS or TASKS, not both"
  [ -z "${N_TASKS:-}" ] || die "give TASK_IDS or N_TASKS, not both"
  [[ "$TASK_IDS" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*(,[A-Za-z0-9][A-Za-z0-9._-]*)*$ ]] \
    || die "TASK_IDS must be task ids separated by commas, no spaces, got '$TASK_IDS'"
fi

# A dataset (a name, or the path of a dataset file) sets the tasks and the benchmark (scripts/datasets.py).
DATASET_REF=""; DATASET_SLUG=""
if [ -n "${DATASET:-}" ]; then
  [ -z "${TASKS:-}" ] || die "give DATASET or TASKS, not both"
  # a run records the dataset it ran; a part of one would be recorded as the whole
  [ -z "${N_TASKS:-}" ] || die "give DATASET or N_TASKS, not both: save the part you want as its own dataset (scripts/datasets.py save)"
  ds_tasks="$(mktemp "${TMPDIR:-/tmp}/decorum-dataset.XXXXXX")"
  tmp_files+=("$ds_tasks")
  ds_line="$(python3 "$BASE/scripts/datasets.py" resolve "$DATASET" --tasks-out "$ds_tasks")" || die "dataset '$DATASET' is not a dataset name or a valid dataset file (python3 base_forum/scripts/datasets.py list)"
  ds_bench="${ds_line%%$'\t'*}"; DATASET_REF="${ds_line#*$'\t'}"; DATASET_SLUG="${DATASET_REF%@*}"
  if [ -n "${BENCHMARK:-}" ] && [ "$BENCHMARK" != "$ds_bench" ]; then die "dataset $DATASET is $ds_bench, but BENCHMARK is $BENCHMARK"; fi
  BENCHMARK="$ds_bench"; TASKS="$ds_tasks"
fi
BENCHMARK="${BENCHMARK:-deepswe}"
MODE="${MODE:-forum}"
AUTHORITY_MODEL="${AUTHORITY_MODEL:-openai/gpt-6-luna}"
WORKER_MODEL="${WORKER_MODEL:-openai/gpt-6-luna}"
AUTHORITY_THINKING="${AUTHORITY_THINKING:-low}"
WORKER_THINKING="${WORKER_THINKING:-low}"
VERSION="${VERSION:-v000-base}"
# <name> TAB <absolute folder> TAB <the adapter kwarg: the name, or the absolute folder for a path>
version_line="$(python3 "$BASE/scripts/job_record.py" version "$VERSION" 2>&1)" || die "VERSION: ${version_line#job_record: }"
VERSION_NAME="${version_line%%$'\t'*}"; version_rest="${version_line#*$'\t'}"
VERSION_DIR="${version_rest%%$'\t'*}"; VERSION_KWARG="${version_rest#*$'\t'}"
# The rule mode, checked before anything launches (cli.md 7.2): its record {"rule_mode", "rule_modes"} for the job.
rule_record="$(python3 "$BASE/scripts/job_record.py" rule-mode --version-dir "$VERSION_DIR" --mode "${MODE:-forum}" ${rule_entries[@]+"${rule_entries[@]}"} 2>&1)" \
  || die "${rule_record#job_record: }"
N_TASKS="${N_TASKS:-}"
CONCURRENCY="${CONCURRENCY:-2}"
[[ "$CONCURRENCY" =~ ^[0-9]{1,4}$ ]] && [ "$CONCURRENCY" -ge 1 ] || die "CONCURRENCY must be a whole number of at least 1, got '$CONCURRENCY'"
RETRIES="${RETRIES:-0}"
ENV_FILE="${ENV_FILE:-$BASE/.env}"
DEEPSWE_DIR="${DEEPSWE_DIR:-$BASE/.deep-swe}"
SWEPRO_DIR="${SWEPRO_DIR:-$BASE/.swebench-pro}"
JOBS_DIR="${JOBS_DIR:-$BASE/jobs}"
case "$JOBS_DIR" in /*) ;; *) JOBS_DIR="$PWD/${JOBS_DIR#./}" ;; esac
MARGIN_SEC=120

case "$BENCHMARK" in
  deepswe)
    TASKS="${TASKS:-$BASE/tasks/baseline-10.tsv}"; REFERENCE="$BASE/tasks/baseline-10.tsv"
    CPUS="${CPUS-4}"; MEMORY_MB="${MEMORY_MB-8192}"
    COMMIT=true ;;
  swebenchpro)
    TASKS="${TASKS:-$BASE/tasks/swebenchpro-10.tsv}"; REFERENCE="$BASE/tasks/swebenchpro-10.tsv"
    CPUS="${CPUS-}"; MEMORY_MB="${MEMORY_MB-}"
    COMMIT=false ;;
  *) die "BENCHMARK must be deepswe or swebenchpro, got '$BENCHMARK'" ;;
esac
case "$RETRIES" in ''|*[!0-9]*) die "RETRIES must be a whole number, got '$RETRIES'" ;; esac
for v in MIN_WORKERS MAX_WORKERS MAX_LIVE_WORKERS WORKERS; do
  if [ -n "${!v:-}" ] && ! [[ "${!v}" =~ ^[0-9]{1,3}$ ]]; then die "$v must be a whole number up to 999, got '${!v}'"; fi
done
if [ -n "${WORKERS:-}" ] && { [ "$WORKERS" -lt 1 ] || [ "$WORKERS" -gt 20 ]; }; then die "WORKERS must be from 1 to 20, got '$WORKERS'"; fi
if [ -n "${AGGREGATOR_RESERVE:-}" ] && ! [[ "$AGGREGATOR_RESERVE" =~ ^0(\.[0-9]+)?$ ]]; then die "AGGREGATOR_RESERVE must be a share from 0 to 0.9, got '$AGGREGATOR_RESERVE'"; fi
if [ -n "${BUDGET_USD:-}" ] && ! [[ "$BUDGET_USD" =~ ^[0-9]{1,6}(\.[0-9]+)?$ ]]; then die "BUDGET_USD must be a number of dollars, got '$BUDGET_USD'"; fi
if [ -n "${MIN_WORKERS:-}" ] && [ -n "${MAX_WORKERS:-}" ] && [ "$MIN_WORKERS" -gt "$MAX_WORKERS" ]; then
  die "MIN_WORKERS ($MIN_WORKERS) is more than MAX_WORKERS ($MAX_WORKERS)"
fi
case "$MODE" in
  forum) AGENT=decorum_pier:DecorumForum ;;
  single) AGENT=decorum_pier:DecorumSingle ;;
  vote) AGENT=decorum_pier:DecorumVote ;;
  peer-review) AGENT=decorum_pier:DecorumPeerReview ;;
  lead) AGENT=decorum_pier:DecorumLead ;;
  *) die "MODE must be forum, single, vote, peer-review or lead, got '$MODE'" ;;
esac
# the lead may spawn up to MAX_WORKERS subagents; nothing makes it start any
[ "$MODE" != lead ] || [ -z "${MIN_WORKERS:-}" ] || die "MIN_WORKERS: lead mode has no minimum of subagents (MAX_WORKERS caps them)"
JOB_NAME="${JOB_NAME:-${FAUX:+faux-}$BENCHMARK-$MODE-${DATASET_SLUG:-$VERSION_NAME}-$(date -u +%Y%m%dT%H%M%SZ)}"
[[ "$JOB_NAME" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,120}$ ]] || die "JOB_NAME must match [A-Za-z0-9][A-Za-z0-9_-]{0,120}, got '$JOB_NAME'"
JOB_DIR="$JOBS_DIR/$JOB_NAME"
[ ! -e "$JOB_DIR" ] && [ ! -L "$JOB_DIR" ] || die "the job folder $JOB_DIR already exists: give another JOB_NAME"

# The task list: its ids, then TASK_IDS's pick of them.
[ -f "$TASKS" ] || die "no task list at $TASKS"
ids=()  # no mapfile: macOS ships bash 3.2
while IFS= read -r id; do ids+=("$id"); done < <(awk -F'\t' '$1 != "" && $1 !~ /^#/ && $1 != "task" { print $1 }' "$TASKS")
[ "${#ids[@]}" -gt 0 ] || die "no tasks in $TASKS"
if [ -n "$N_TASKS" ]; then ids=("${ids[@]:0:$N_TASKS}"); fi
if [ -n "$TASK_IDS" ]; then
  picked=()
  IFS=, read -r -a want <<<"$TASK_IDS"
  for id in "${want[@]}"; do
    found=""; for d in "${ids[@]}"; do if [ "$d" = "$id" ]; then found=1; break; fi; done
    [ -n "$found" ] || die "task $id is not in dataset $DATASET_REF"
    for p in ${picked[@]+"${picked[@]}"}; do [ "$p" != "$id" ] || die "TASK_IDS names task $id twice"; done
    picked+=("$id")
  done
  ids=("${picked[@]}")
fi

env_args=()
if [ -f "$ENV_FILE" ]; then env_args=(--env-file "$ENV_FILE"); fi
if [ "$BENCHMARK" = deepswe ]; then TASK_ROOT="$DEEPSWE_DIR/tasks"; else TASK_ROOT="$SWEPRO_DIR/v2/tasks"; fi

# A dry run stops before anything that needs Pier, Docker, the network or the env file (cli.md section 7.2).
if [ -z "${DRY_RUN:-}" ]; then
  command -v pier >/dev/null || die "pier is not installed: uv tool install datacurve-pier==0.3.1 --with-editable \"$BASE/pier_adapter\""
  # the stop file hooks Pier's private trial queue: the installed Pier must be the pinned one (exit 2 otherwise)
  "$PIER_LAUNCH" --check || die "the Pier entry point cannot start this Pier (above)"
  command -v docker >/dev/null && docker info >/dev/null 2>&1 || die "Docker is not running"
  if [ -z "${FAUX:-}" ]; then
    [ -f "$ENV_FILE" ] || die "no env file at $ENV_FILE: create it with the models' key, e.g. OPENAI_API_KEY=... (see base_forum/README.md)"
    for model in "$AUTHORITY_MODEL" $([ "$MODE" != single ] && echo "$WORKER_MODEL"); do
      case "${model%%/*}" in
        moonshotai|moonshotai-cn) key=MOONSHOT_API_KEY ;;
        openrouter) key=OPENROUTER_API_KEY ;;
        kimi-coding) key=KIMI_API_KEY ;;
        openai) key=OPENAI_API_KEY ;;
        anthropic) key=ANTHROPIC_API_KEY ;;
        fireworks) key=FIREWORKS_API_KEY ;;
        together) key=TOGETHER_API_KEY ;;
        *) key="" ;;
      esac
      if [ -n "$key" ] && ! grep -qE "^(export +)?$key=." "$ENV_FILE"; then die "$ENV_FILE has no $key for $model"; fi
    done
  fi

  # Fetch the tasks the first time.
  if [ "$BENCHMARK" = deepswe ]; then
    if [ ! -d "$TASK_ROOT" ]; then
      echo "cloning DeepSWE into $DEEPSWE_DIR"
      git clone --depth 1 https://github.com/datacurve-ai/deep-swe "$DEEPSWE_DIR"
    fi
  else
    if [ ! -d "$TASK_ROOT" ]; then
      echo "fetching SWE-bench Pro V2's Harbor tasks (scaleapi/SWE-bench_Pro-os, v2/tasks) into $SWEPRO_DIR"
      git clone --depth 1 --filter=blob:none --sparse https://github.com/scaleapi/SWE-bench_Pro-os "$SWEPRO_DIR"
      git -C "$SWEPRO_DIR" sparse-checkout set v2/tasks
    fi
  fi
fi

include=()
limit=""
for id in "${ids[@]}"; do include+=(-i "$id"); done
if [ -d "$TASK_ROOT" ]; then
  for id in "${ids[@]}"; do
    [ -f "$TASK_ROOT/$id/task.toml" ] || die "task $id is not in $TASK_ROOT"
    # [agent] timeout_sec of this task
    t=$(awk '/^\[/{s=$0} s=="[agent]" && /^timeout_sec[ \t]*=/{gsub(/[^0-9.]/,"",$0); print int($0); exit}' "$TASK_ROOT/$id/task.toml")
    if [ -n "$t" ] && { [ -z "$limit" ] || [ "$t" -lt "$limit" ]; }; then limit=$t; fi
  done
  [ -n "$limit" ] || die "no [agent] timeout_sec in the tasks' task.toml"
else
  # only a dry run gets here (a real launch has just fetched the tasks): the benchmark's limit from its catalog
  [ -n "${DRY_RUN:-}" ] || die "the tasks are not in $TASK_ROOT after fetching them"
  limit=$(sed -n 's/.*"agent_timeout_sec": *\([0-9][0-9]*\).*/\1/p' "$BASE/tasks/catalog/$BENCHMARK.json" | head -1)
  [ -n "$limit" ] || die "no agent_timeout_sec in $BASE/tasks/catalog/$BENCHMARK.json"
  echo "run_baseline: the tasks are not fetched yet (a real launch clones them into $TASK_ROOT); time limit: the benchmark's $limit s" >&2
fi
if [ "$BENCHMARK" = swebenchpro ]; then
  # V2 grades with the network on in the agent's (offline) container; Pier cannot switch it between phases, so it
  # runs a copy whose only change is an offline verifier (see scripts/pier_tasks.py; checked with Pier's oracle).
  # The copy keeps the time limits read above; a dry run prepares nothing.
  if [ -z "${DRY_RUN:-}" ]; then
    python3 "$BASE/scripts/pier_tasks.py" "$TASK_ROOT" "$SWEPRO_DIR/pier-tasks" "${ids[@]}" || die "could not prepare the tasks"
    for id in "${ids[@]}"; do [ -f "$SWEPRO_DIR/pier-tasks/$id/task.toml" ] || die "task $id is not in $SWEPRO_DIR/pier-tasks"; done
  fi
  TASK_ROOT="$SWEPRO_DIR/pier-tasks"
fi
WALL_CLOCK_SEC=$((limit - MARGIN_SEC))

# The task images are linux/amd64; on Apple silicon Docker runs them under emulation.
export DOCKER_DEFAULT_PLATFORM="${DOCKER_DEFAULT_PLATFORM:-linux/amd64}"

cmd=("$PIER_LAUNCH" run -p "$TASK_ROOT" "${include[@]}"
  --agent-import-path "$AGENT" -m "$AUTHORITY_MODEL"
  --ak "version=$VERSION_KWARG" --ak "authority_thinking=$AUTHORITY_THINKING"
  --ak "commit=$COMMIT" --ak "wall_clock_sec=$WALL_CLOCK_SEC"
  --env docker -n "$CONCURRENCY" -o "$JOBS_DIR" --job-name "$JOB_NAME" ${env_args[@]+"${env_args[@]}"} -y)
if [ -n "$CPUS" ]; then cmd+=(--override-cpus "$CPUS"); fi
if [ -n "$MEMORY_MB" ]; then cmd+=(--override-memory-mb "$MEMORY_MB"); fi
if [ "$MODE" != single ]; then cmd+=(--ak "worker_model=$WORKER_MODEL" --ak "worker_thinking=$WORKER_THINKING"); fi
if [ -n "${FAUX:-}" ]; then cmd+=(--ak "faux=$FAUX"); fi
if [ "$RETRIES" -gt 0 ]; then cmd+=(--max-retries "$RETRIES"); fi
# The overrides the trials receive, under their rulebook keys (R-25 aliases), for the job record (B-6).
overrides=()
if [ "$MODE" = forum ] || [ "$MODE" = lead ]; then
  if [ -n "${MIN_WORKERS:-}" ]; then cmd+=(--ak "min_workers=$MIN_WORKERS"); overrides+=(--override "forum.team.min=$MIN_WORKERS"); fi
  if [ -n "${MAX_WORKERS:-}" ]; then cmd+=(--ak "max_workers=$MAX_WORKERS"); overrides+=(--override "forum.team.max=$MAX_WORKERS"); fi
fi
if [ "$MODE" = vote ] || [ "$MODE" = peer-review ]; then
  if [ -n "${WORKERS:-}" ]; then cmd+=(--ak "workers=$WORKERS"); fi
  if [ -n "${AGGREGATOR_RESERVE:-}" ]; then cmd+=(--ak "aggregator_reserve=$AGGREGATOR_RESERVE"); fi
fi
if [ -n "$DATASET_REF" ]; then cmd+=(--ak "dataset=$DATASET_REF"); fi
if [ "${#rule_entries[@]}" -gt 0 ]; then cmd+=(--ak "rule_mode=${rule_entries[*]}"); fi
rule_args=(); for e in ${rule_entries[@]+"${rule_entries[@]}"}; do rule_args+=(--rule-mode "$e"); done
if [ "$MODE" != single ] && [ -n "${MAX_LIVE_WORKERS:-}" ]; then
  cmd+=(--ak "max_live_workers=$MAX_LIVE_WORKERS"); overrides+=(--override "forum.team.max_live=$MAX_LIVE_WORKERS")
fi
if [ -n "${BUDGET_USD:-}" ]; then cmd+=(--ak "budget_usd=$BUDGET_USD"); overrides+=(--override "limits.usd_per_trial=$BUDGET_USD"); fi

# The job record (B-6, layouts.md 9.3), built before anything is announced or launched, with what this launch runs; it
# is added to Pier's config.json when Pier exits (Pier writes that file when the job starts). A dry run builds none:
# it needs no node.
record=""
if [ -z "${DRY_RUN:-}" ]; then
  record="$(mktemp "${TMPDIR:-/tmp}/decorum-record.XXXXXX")"
  tmp_files+=("$record")
  member=(); if [ "$MODE" != single ]; then member=(--member-model "$WORKER_MODEL" --member-thinking "$WORKER_THINKING"); fi
  python3 "$BASE/scripts/job_record.py" build --out "$record" --version-dir "$VERSION_DIR" --mode "$MODE" \
    --tasks "$(IFS=,; echo "${ids[*]}")" --concurrency "$CONCURRENCY" \
    --manager-model "$AUTHORITY_MODEL" --manager-thinking "$AUTHORITY_THINKING" ${member[@]+"${member[@]}"} \
    ${DATASET_REF:+--dataset "$DATASET_REF"} ${overrides[@]+"${overrides[@]}"} ${rule_args[@]+"${rule_args[@]}"} || exit 2
fi

case "$MODE" in
  forum) team="authority $AUTHORITY_MODEL ($AUTHORITY_THINKING), workers $WORKER_MODEL ($WORKER_THINKING)" ;;
  single) team="one agent, $AUTHORITY_MODEL ($AUTHORITY_THINKING)" ;;
  vote) team="${WORKERS:-5} workers $WORKER_MODEL ($WORKER_THINKING), aggregator $AUTHORITY_MODEL ($AUTHORITY_THINKING)" ;;
  peer-review) team="${WORKERS:-6} creators, reviewers and revisers $WORKER_MODEL ($WORKER_THINKING), aggregator $AUTHORITY_MODEL ($AUTHORITY_THINKING)" ;;
  lead) team="lead $AUTHORITY_MODEL ($AUTHORITY_THINKING), subagents $WORKER_MODEL ($WORKER_THINKING)" ;;
esac
echo "job: $JOB_DIR"
echo "job $JOB_NAME: $BENCHMARK${DATASET_REF:+, dataset $DATASET_REF}, ${#ids[@]} tasks, mode $MODE, version $VERSION_NAME ($VERSION_DIR), $team"
echo "rule mode: $rule_record"
echo "time limit: the tasks' ${limit} s (the runtime stops by ${WALL_CLOCK_SEC} s at the latest, sooner if the rulebook says so); commit: $COMMIT; sandbox: ${CPUS:-task default} CPUs, ${MEMORY_MB:-task default} MB"
printf '%q ' "${cmd[@]}"; echo
[ -n "${DRY_RUN:-}" ] && exit 0

recorded=""
add_record() {
  [ -z "$recorded" ] || return 0; recorded=1
  if [ -f "$JOB_DIR/config.json" ]; then
    python3 "$BASE/scripts/job_record.py" add "$JOB_DIR" "$record" || true
  else
    echo "run_baseline: no $JOB_DIR/config.json (Pier did not start the job): no job record written" >&2
  fi
}
# Interrupted (Ctrl-C, the viewer's Stop): still record what the job ran.
trap 'add_record; cleanup' EXIT

mkdir -p "$JOBS_DIR"
echo "watch it live: python3 $BASE/viewer/forum_view.py --open --jobs $JOBS_DIR   (or in a terminal: python3 $BASE/scripts/watch.py $JOB_DIR)"
# the entry point appends here each task the stop file kept from starting
stop_report="$(mktemp "${TMPDIR:-/tmp}/decorum-stopped.XXXXXX")"
tmp_files+=("$stop_report")
rc=0
DECORUM_STOP_REPORT="$stop_report" "${cmd[@]}" || rc=$?
add_record
[ "$rc" -eq 0 ] || echo "run_baseline: pier exited with $rc; the summary below says which tasks have no result"
not_started=()
for id in "${ids[@]}"; do if grep -qxF -- "$id" "$stop_report"; then not_started+=("$id"); fi; done
if [ "${#not_started[@]}" -gt 0 ]; then
  echo "stopped: ${#not_started[@]} task(s) not started: $(IFS=,; echo "${not_started[*]}")"
  rc=3
fi
echo
# a task list given as TASKS carries its own reference columns; a dataset's list has none, so the benchmark's are used
python3 "$BASE/scripts/summarize.py" "$JOB_DIR" --reference "$([ -n "$DATASET_REF" ] && echo "$REFERENCE" || echo "$TASKS")" || true
exit "$rc"
