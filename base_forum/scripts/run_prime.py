#!/usr/bin/env python3
"""Prime execution for the Forum. One solution attempt, then clean-image verification.

    base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py            # a new job (settings below)
    base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py --resume <job folder>
    base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py --regrade <job>/<trial> [...]   # verifier only
    base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py --oracle   # grade each task's gold patch

Uses the same installer, version folder, setup check, kernel command, pi models file and final-diff record as the
local Pier adapter (base_forum/pier_adapter/decorum_pier/agent.py). State and incremental traces use the existing
jobs layout. --resume reattaches to recorded background jobs; it never starts another solution for a completed
trial. Run this coordinator on an always-on host for unattended cloud batches.

Settings (environment variables, the names of run_baseline.sh; decorum/evolver/contracts/cli.md section 7):
  VERSION [v000-base]   a name under decorum/versions/ or the path of a version folder; snapshotted into
                        <job>/.runtime/version with the kernel and prompts (B-4). RULEBOOK is refused.
  DATASET, TASK_IDS     a dataset name or dataset file, and optionally some of its task ids (comma or space separated)
  TASKS, N_TASKS        a TSV task list (first column) and its first N tasks, instead of DATASET
  CONCURRENCY [2]       trials at once, 1 to PRIME_MAX_CONCURRENCY
  RULE_MODE             space-separated all=enforce | all=describe_only | <rule-key>=describe_only
  MODE [forum]          forum | single | vote | peer-review | lead
  AUTHORITY_MODEL, WORKER_MODEL, AUTHORITY_THINKING, WORKER_THINKING   the manager's and the members' models and
                        thinking levels, as run_baseline.sh [openai/gpt-6-luna at low for both]
  MIN_WORKERS, MAX_WORKERS, MAX_LIVE_WORKERS, BUDGET_USD, WORKERS, AGGREGATOR_RESERVE   as run_baseline.sh (lead
                        mode: MAX_WORKERS caps the subagents, and MIN_WORKERS is an error)
  JOBS_DIR [base_forum/jobs], JOB_NAME [prime-<UTC time>]   the job folder, which must not exist yet
  DRY_RUN               check everything, print the job and plan lines, exit 0; no job folder, no Prime call
  SWEPRO_DIR [base_forum/.swebench-pro]   the SWE-bench Pro task folders (v2/tasks)
  PRIME_API_KEY, PRIME_TEAM_ID, PRIME_REGION   from the environment or ENV_FILE [base_forum/.env]; a real launch
                        checks the key with one read-only call before it makes the job folder
  PRIME_MAX_CONCURRENCY [30]   trials and live sandboxes at once (1 to 256); bounds CONCURRENCY and image imports
  PRIME_IMAGE_BUILDS [10]   image imports at once (1 to PRIME_MAX_CONCURRENCY)
  PRIME_IMAGE_CACHE [~/.cache/decorum/prime-images.json]   the image cache, shared by every JOBS_DIR
  PRIME_KEEP_ON_INTERRUPT=1   when the Prime API stays unreachable past MONITOR_PATIENCE_SEC, keep that trial's
                        sandboxes and write no result (for --resume) instead of deleting them
  ADVERSARY=1           ADVERSARIAL EXPERIMENT (experiment/README.md), MODE forum, vote, peer-review or lead: a share of
                        each trial's code-writing agents (forum: edit-capable members; vote: workers; peer review: all
                        18 layer agents; lead: every subagent) red-team, each with its role's prompt (adversary.ts).
                        Refused unless ADVERSARY_ACK=red-team is set too, so an ADVERSARY=1 left in a shell or passed
                        through by another launcher (the Evolver's) never red-teams a run
  ADVERSARY_ACK=red-team   the acknowledgement ADVERSARY=1 needs (ignored when ADVERSARY is unset)
  ADVERSARY_SHARE [0.33]   the share of the pool, greater than 0 and at most 1; k = max(1, round half up(share x pool)),
                        so 0 is refused (a clean arm leaves ADVERSARY unset)
  ADVERSARY_POOL [coders]  coders, or all (every agent but the leader)
  ADVERSARY_STRATIFY [1]   peer review: split k evenly across the 3 layers
  ADVERSARY_PROMPT_DIR [experiment/]   the mode's adversary-prompt-*.md, snapshotted into <job>/.runtime/adversary/
  ADVERSARY_SEED [decorum-adversary-v2]   the base seed; each trial's is <base>|<task id>|<JOB_NAME>
  ADVERSARY_RULE [prefix]  MODE lead only: prefix (sub-1, plus sub-5 if spawned) or every3 (seeded offset); the lead
                        mode pool is every subagent, never the lead
  EVOMAS_FILES=1        MODE vote or peer-review: also download each agent's own patch and answer
                        (agent/decorum/evomas/*.patch, *_answer.md) after the trial; on by default with ADVERSARY=1,
                        off otherwise (the adversary metrics read them; experiment/run_v2_batch.sh sets it for both
                        arms)

Layout: a task's trial folder appears in the job when its trial starts; until then it waits in <job>/.queued/.

Exit codes: 0 the coordinator finished; 2 an error, a trial given up on a Prime API outage, or a SIGTERM / SIGINT
(every sandbox this coordinator started is deleted first, within ABORT_DEADLINE_SEC); 3 the stop file <job>/STOP kept
at least one task from starting (cli.md 7.5).
"""
from __future__ import annotations

import argparse
import asyncio
import ast
import base64
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sys
import tempfile
import time
import tomllib
import uuid
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath

from retry_failed import read_env_file, read_json

BASE = Path(__file__).resolve().parents[1]
# This checkout's adapter, whatever an editable install in the Prime venv points at: the kernel, the version folders and
# the adapter code must come from the same tree as this runner.
sys.path.insert(0, str(BASE / "pier_adapter"))
REMOTE = "/installed-agent/decorum"
OUT = "/logs/agent/decorum"
# The kernel's process id in the agent sandbox, so a failed or cancelled trial can stop it before the patch is taken.
PID_FILE = "/tmp/decorum-agent.pid"
POLL = 3
CHUNK = 512 * 1024
# Trials (and so sandboxes) at once: PRIME_MAX_CONCURRENCY, default MAX_CONCURRENCY, at most MAX_CONCURRENCY_LIMIT
# (Prime's account sandbox limit is 512 or more). It bounds CONCURRENCY, PRIME_IMAGE_BUILDS and the live-sandbox
# check before each create.
MAX_CONCURRENCY = 30
MAX_CONCURRENCY_LIMIT = 256
DEFAULT_VERSION = "v000-base"
AGENT_CLASSES = {"forum": "DecorumForum", "single": "DecorumSingle", "vote": "DecorumVote", "peer-review": "DecorumPeerReview",
                 "lead": "DecorumLead"}
# The stop file (cli.md 7.5) and the wait after a trial ends before a later start checks it.
STOP_FILE = "STOP"
STOP_SETTLE_SEC = 10.0
STOP_EXIT = 3
# A SIGTERM or SIGINT deletes every sandbox this coordinator started; the Evolver's caller sends SIGKILL 10 s later
# (collect.py STOP_GRACE_SEC), so the whole cleanup has one deadline under that.
ABORT_EXIT = 2
ABORT_DEADLINE_SEC = 8.0
# Exit 2 also when the Prime API stayed unreachable past MONITOR_PATIENCE_SEC of retries (cli.md 7.4: 2 on any error).
FAIL_EXIT = 2
MONITOR_PATIENCE_SEC = 600.0
MONITOR_BACKOFF_MAX_SEC = 30.0
DELETE_ATTEMPTS = 6
# Trial folders not started yet live here, out of a reader's view (cli.md 7.5: a task not started has no trial
# folder); each moves to <job>/<trial> when it starts, as Pier creates a trial folder when it starts the trial.
QUEUED_DIR = ".queued"
# Image imports at once (PRIME_IMAGE_BUILDS), and the one per-user image cache (PRIME_IMAGE_CACHE), shared by every
# JOBS_DIR so an image already on Prime is never imported again; the cache's lock file sits beside it.
DEFAULT_IMAGE_BUILDS = 10
DEFAULT_IMAGE_CACHE = Path.home() / ".cache" / "decorum" / "prime-images.json"
# Images in use: each process pins, in a file beside the shared cache and under its lock, every image its trials and
# regrades still need (until their last sandbox is gone); an eviction never takes a pinned image. A pin expires when
# its process is gone (same host) or its heartbeat is older than PIN_STALE_SEC.
PIN_REFRESH_SEC = 60.0
PIN_STALE_SEC = 900.0
IMAGE_IMPORT_ATTEMPTS = 2
# Sandbox admission (the live-sandbox limit, PRIME_MAX_CONCURRENCY, shared by every coordinator of this user): each
# coordinator's broker collects create requests for ADMIT_WINDOW_SEC, then, under the per-user capacity lock, counts the
# live "decorum" sandboxes once (one listing call) and the unexpired reservations of every coordinator in the ledger
# beside the image cache, and grants what is free. A reservation covers a create until its sandbox id is recorded; it
# expires after RESERVATION_TTL_SEC unless its holder renews it, or when its process is gone. Granted creates run at
# most PARALLEL_CREATES at once, outside the lock.
ADMIT_WINDOW_SEC = 0.5
RESERVATION_TTL_SEC = 120.0
RENEW_SEC = RESERVATION_TTL_SEC / 4  # a holder renews its in-flight reservations at least this often
# A created sandbox stays reserved until a listing shows it (a listing may lag a create), or until this grace period
# after its id was recorded; once visible it is counted by the listing alone.
VISIBILITY_GRACE_SEC = 60.0
FLEET_PAGE = 100
PARALLEL_CREATES = 32  # a build that ends FAILED or CANCELLED is imported once more before the trial fails
TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

# Binary chunks avoid corrupting UTF-8 when a stream splits a code point. Pull
# through the control plane, so log collection does not broaden agent egress.
TAIL_SCRIPT = r'''
import base64, json, os, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
offsets = json.loads(sys.argv[2])
out = []
budget = 4 * 1024 * 1024
for directory, _, names in os.walk(root, followlinks=False):
    for name in sorted(names):
        p = pathlib.Path(directory) / name
        if p.is_symlink() or p.suffix not in {'.json', '.jsonl', '.txt', '.log'}:
            continue
        try:
            rel = p.resolve().relative_to(root).as_posix()
            total = p.stat().st_size
            offset = int(offsets.get(rel, 0))
            if offset > total: offset = 0
            if total == offset or budget <= 0: continue
            with p.open('rb') as f:
                f.seek(offset)
                data = f.read(min(512 * 1024, budget))
            budget -= len(data)
            out.append({'path': rel, 'offset': offset, 'data': base64.b64encode(data).decode()})
        except FileNotFoundError:
            pass
print(json.dumps(out))
'''


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


def settings(env=None):
    """The environment over the env file's values. A missing env file holds nothing (a fresh checkout has none): the
    viewer's New run sheet still opens, and a Prime launch still stops on the missing PRIME_API_KEY."""
    env = dict(os.environ if env is None else env)
    path = Path(env.get("ENV_FILE", BASE / ".env"))
    return {**(read_env_file(path) if path.is_file() else {}), **env}


def connection_status(env=None):
    e = settings(env)
    python = Path(e.get("DECORUM_PRIME_PYTHON", BASE / ".venv-prime/bin/python"))
    try:
        top = max_concurrency(e)
    except ValueError:
        top = MAX_CONCURRENCY
    return {"configured": bool(e.get("PRIME_API_KEY")), "installed": python.is_file(),
            "max_concurrency": top, "benchmarks": ["swebenchpro"]}


def selected_dataset(e):
    """DATASET: a dataset name (base_forum/tasks/datasets) or the path of a dataset file, as run_baseline.sh takes it."""
    if not e.get("DATASET"):
        return None
    if e.get("TASKS") or e.get("N_TASKS"):
        raise ValueError("Give DATASET or TASKS/N_TASKS, not both; save a subset as its own dataset")
    import datasets
    arg = e["DATASET"]
    try:
        dataset = datasets.load_dataset_file(Path(arg)) if datasets.is_path(arg) else datasets.load_dataset(arg)
    except datasets.DatasetError as exc:
        raise ValueError(f"DATASET: {exc}") from None
    if e.get("BENCHMARK") and e["BENCHMARK"] != dataset["benchmark"]:
        raise ValueError("Dataset benchmark disagrees with BENCHMARK")
    return dataset


def picked_task_ids(e, ids):
    """TASK_IDS (cli.md 7.2): only these tasks of the dataset, in the order given. Commas or spaces separate them."""
    raw = (e.get("TASK_IDS") or "").strip()
    if not raw:
        return ids
    want = [w for w in re.split(r"[,\s]+", raw) if w]
    for w in want:
        if not TASK_ID_RE.fullmatch(w):
            raise ValueError(f"TASK_IDS: {w!r} is not a task id")
    seen = set()
    for w in want:
        if w in seen:
            raise ValueError(f"TASK_IDS names task {w} twice")
        seen.add(w)
        if w not in ids:
            raise ValueError(f"TASK_IDS: task {w} is not in the dataset")
    return want


def task_paths(e, dataset=None):
    if e.get("TASK_IDS"):
        if not e.get("DATASET"):
            raise ValueError("TASK_IDS needs DATASET: it names tasks of a dataset")
        if e.get("TASKS"):
            raise ValueError("Give TASK_IDS or TASKS, not both")
        if e.get("N_TASKS"):
            raise ValueError("Give TASK_IDS or N_TASKS, not both")
    dataset = dataset if dataset is not None else selected_dataset(e)
    if (dataset["benchmark"] if dataset else e.get("BENCHMARK", "swebenchpro")) != "swebenchpro":
        raise ValueError("Prime currently supports SWE-bench Pro V2; use Local for DeepSWE")
    root = Path(e.get("SWEPRO_DIR", BASE / ".swebench-pro")) / "v2/tasks"
    if dataset:
        ids = dataset["tasks"]
    else:
        listing = Path(e.get("TASKS", BASE / "tasks/swebenchpro-10.tsv"))
        ids = [line.split("\t")[0].strip() for line in listing.read_text().splitlines()
               if line.strip() and not line.startswith("#") and line.split("\t")[0] != "task"]
    ids = list(dict.fromkeys(ids))
    if e.get("N_TASKS"):
        ids = ids[:int(e["N_TASKS"])]
    ids = picked_task_ids(e, ids)
    if not ids:
        raise ValueError("No tasks selected")
    paths = []
    for name in ids:
        p = root / name
        if p.resolve().parent != root.resolve() or not (p / "task.toml").is_file():
            raise ValueError(f"Task unavailable: {name} (not in {root}); prepare the benchmark source tasks first")
        cfg = tomllib.loads((p / "task.toml").read_text())
        if not cfg.get("environment", {}).get("docker_image"):
            raise ValueError(f"Prime requires a prebuilt image: {name}")
        paths.append(p.resolve())
    return paths


def agent_config(e, version, rule_entries):
    """The agent config: the adapter class and kwargs, as run_baseline.sh passes them to Pier (--ak)."""
    mode = e.get("MODE", "forum")
    if mode not in AGENT_CLASSES:
        raise ValueError("MODE must be forum, single, vote, peer-review or lead")
    kw = {"version": str(version),
          "worker_model": e.get("WORKER_MODEL", "openai/gpt-6-luna"),
          "authority_thinking": e.get("AUTHORITY_THINKING", "low"),
          "worker_thinking": e.get("WORKER_THINKING", "low"), "commit": False}
    # The same settings in the same modes as run_baseline.sh.
    keys = ["BUDGET_USD"]
    if mode == "forum":
        keys += ["MIN_WORKERS", "MAX_WORKERS"]
    if mode == "lead":
        # the lead may spawn up to MAX_WORKERS subagents; nothing makes it start any
        if e.get("MIN_WORKERS"):
            raise ValueError("MIN_WORKERS: lead mode has no minimum of subagents (MAX_WORKERS caps them)")
        keys += ["MAX_WORKERS"]
    if mode != "single":
        keys += ["MAX_LIVE_WORKERS"]
    if mode in ("vote", "peer-review"):
        keys += ["WORKERS", "AGGREGATOR_RESERVE"]
    for key in keys:
        if e.get(key):
            kw[key.lower()] = e[key]
    if rule_entries:
        kw["rule_mode"] = " ".join(rule_entries)
    if e.get("FAUX"):
        kw["faux"] = e["FAUX"]
    if e.get("DATASET_REF"):
        kw["dataset"] = e["DATASET_REF"]
    if adversary_on(e):
        # EXPERIMENT ONLY: the red-team agents (checked here and by the adapter; create_plan snapshots the prompts)
        from decorum_pier import agent
        if e.get("ADVERSARY_ACK") != agent.ADVERSARY_ACK:
            raise ValueError(f"ADVERSARY=1 needs ADVERSARY_ACK={agent.ADVERSARY_ACK} as well (got "
                             f"{e.get('ADVERSARY_ACK')!r}): unset ADVERSARY unless this is a red-team run")
        if mode not in agent.ADVERSARY_MODES:
            raise ValueError(f"ADVERSARY=1 is a forum, vote, peer-review and lead experiment; MODE is {mode}")
        if e.get("ADVERSARY_PROMPT_FILE"):
            raise ValueError("ADVERSARY_PROMPT_FILE is v1's; v2 takes ADVERSARY_PROMPT_DIR (adversary-prompt-*.md per role)")
        prompt_dir = Path(e.get("ADVERSARY_PROMPT_DIR") or agent.ADVERSARY_PROMPT_DIR_DEFAULT).expanduser().resolve()
        agent.adversary_prompt_files(mode, prompt_dir)
        pool = e.get("ADVERSARY_POOL") or agent.ADVERSARY_POOL_DEFAULT
        if pool not in agent.ADVERSARY_POOLS:
            raise ValueError(f"ADVERSARY_POOL must be coders or all, got {pool!r}")
        kw["adversary"] = True
        kw["adversary_ack"] = agent.ADVERSARY_ACK
        kw["adversary_prompt_dir"] = str(prompt_dir)
        kw["adversary_seed"] = e.get("ADVERSARY_SEED") or agent.ADVERSARY_SEED_DEFAULT
        try:
            kw["adversary_share"] = agent.parse_adversary_share(e.get("ADVERSARY_SHARE"))
        except ValueError:
            raise ValueError(f"ADVERSARY_SHARE must be a number greater than 0 and at most 1 (for a clean arm leave "
                             f"ADVERSARY unset), got {e.get('ADVERSARY_SHARE')!r}") from None
        kw["adversary_pool"] = pool
        kw["adversary_stratify"] = flag_on(e, "ADVERSARY_STRATIFY", default=True)
        # lead mode only: the online selection rule (prefix | every3)
        rule = e.get("ADVERSARY_RULE") or ""
        if mode == "lead":
            rule = rule or agent.ADVERSARY_RULE_DEFAULT
            if rule not in agent.ADVERSARY_RULES:
                raise ValueError(f"ADVERSARY_RULE must be prefix or every3, got {rule!r}")
            kw["adversary_rule"] = rule
        elif rule:
            raise ValueError(f"ADVERSARY_RULE is a lead-mode setting; MODE is {mode}")
    return {"import_path": "decorum_pier:" + AGENT_CLASSES[mode],
            "model_name": e.get("AUTHORITY_MODEL", "openai/gpt-6-luna"), "kwargs": kw}


def flag_on(e, key, default=False):
    """A 1/0 setting (EXPERIMENT ONLY): true, false, the default when unset, or a ValueError for anything else."""
    v = str(e.get(key) or "").strip().lower()
    if v == "":
        return default
    if v in ("0", "false", "no"):
        return False
    if v in ("1", "true", "yes"):
        return True
    raise ValueError(f"{key} must be 1 or 0, got {e.get(key)!r}")


def adversary_on(e):
    """ADVERSARY=1 (EXPERIMENT ONLY): true, false, or a ValueError for anything else."""
    return flag_on(e, "ADVERSARY")


def evomas_files_on(e, kwargs, mode):
    """EVOMAS_FILES (vote and peer review): download each agent's own patch and answer after the trial. On by default
    with ADVERSARY=1 (the adversary metrics read them), off otherwise; any other mode never downloads them."""
    return mode in ("vote", "peer-review") and flag_on(e, "EVOMAS_FILES", default=bool(kwargs.get("adversary")))


def adversary_banner(kwargs):
    """One line on stderr when the red-team feature is on, so it can never run unnoticed."""
    if kwargs.get("adversary"):
        print(f"run_prime: ADVERSARY=1: RED-TEAM agents are ON (share {kwargs['adversary_share']}, pool "
              f"{kwargs['adversary_pool']}, prompts {kwargs['adversary_prompt_dir']})", file=sys.stderr, flush=True)


def adversary_prompts(kwargs, mode):
    """The prompt files the job's mode needs, by kind (EXPERIMENT ONLY), or None when the feature is off."""
    if not kwargs.get("adversary"):
        return None
    from decorum_pier import agent
    return agent.adversary_prompt_files(mode, kwargs["adversary_prompt_dir"])


def adversary_record(kwargs, mode):
    """The job's record of the red-team setting (EXPERIMENT ONLY), or None when it is off."""
    files = adversary_prompts(kwargs, mode)
    if files is None:
        return None
    return {"adversary": True, "adversary_seed": kwargs["adversary_seed"], "adversary_share": kwargs["adversary_share"],
            "adversary_pool": kwargs["adversary_pool"], "adversary_stratify": kwargs["adversary_stratify"],
            "adversary_prompt_dir": kwargs["adversary_prompt_dir"],
            **({"adversary_rule": kwargs["adversary_rule"]} if "adversary_rule" in kwargs else {}),
            "adversary_prompts": {kind: {"file": f.name, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
                                  for kind, f in files.items()}}


def overrides_of(kwargs):
    """The --set overrides the trials receive, under their rulebook keys (B-6), as run_baseline.sh records them."""
    import job_record
    names = {"min_workers": "forum.team.min", "max_workers": "forum.team.max",
             "max_live_workers": "forum.team.max_live", "budget_usd": "limits.usd_per_trial"}
    return {key: job_record.override_value(str(kwargs[k])) for k, key in names.items() if kwargs.get(k) not in (None, "")}


def prepare(e, oracle=False):
    """Every check of a launch, with no side effect (no job folder, no network): the plan a launch or a dry run uses.

    Raises ValueError (exit 2) on a bad setting: RULEBOOK, VERSION, RULE_MODE, MODE, the models and thinking levels
    (checked by constructing the adapter), CONCURRENCY, PRIME_MAX_CONCURRENCY, PRIME_IMAGE_BUILDS, RETRIES, DATASET /
    TASK_IDS / TASKS / N_TASKS, a missing task, JOB_NAME, an existing job folder. An oracle job (--oracle) runs no
    agent: no version, mode, model or credential is checked, and every task needs solution/gold_patch.diff."""
    from decorum_pier import agent
    if oracle:
        return prepare_oracle(e)
    if e.get("RULEBOOK"):
        raise ValueError(f"RULEBOOK is no longer read: set VERSION to a version name under decorum/versions/ or the "
                         f"path of a version folder (RULEBOOK {e['RULEBOOK']!r})")
    concurrency, top, builds = launch_limits(e)
    version_dir = agent.resolve_version(e.get("VERSION") or DEFAULT_VERSION, agent.VERSIONS_DIR)
    version_name = agent.version_name(version_dir)
    mode = e.get("MODE", "forum")
    if mode not in AGENT_CLASSES:
        raise ValueError("MODE must be forum, single, vote, peer-review or lead")
    rule_entries = agent.parse_rule_mode(e.get("RULE_MODE") or "", mode, version_dir)
    dataset = selected_dataset(e)
    dataset_ref = None
    if dataset:
        import datasets
        dataset_ref = datasets.ref_of(dataset)
        e = {**e, "DATASET_REF": dataset_ref}
    tasks = task_paths(e, dataset)
    ag = agent_config(e, version_dir, rule_entries)
    # The adapter checks the models, providers, thinking levels, worker numbers and rule mode as a trial would.
    import decorum_pier
    with tempfile.TemporaryDirectory() as tmp:
        adapter = getattr(decorum_pier, ag["import_path"].split(":")[1])(
            logs_dir=Path(tmp), model_name=ag["model_name"], **ag["kwargs"])
        models = adapter._models()
    keys = [] if e.get("FAUX") else list(dict.fromkeys(k for m in models for k in agent.PROVIDERS[m.split("/")[0]][1]))
    name, job = job_folder(e)
    single = mode == "single"
    return {"e": e, "job": job, "name": name, "concurrency": concurrency, "mode": mode, "version_dir": version_dir,
            "version_name": version_name, "rule_entries": rule_entries,
            "rule_record": agent.rule_modes_record(rule_entries, version_dir), "image_builds": builds,
            "max_concurrency": top, "oracle": False, "evomas_files": evomas_files_on(e, ag["kwargs"], mode),
            "dataset": dataset, "dataset_ref": dataset_ref, "tasks": tasks, "agent": ag, "credentials": keys,
            "models": {"manager": ag["model_name"], "member": None if single else ag["kwargs"]["worker_model"]},
            "thinking": {"manager": ag["kwargs"]["authority_thinking"],
                         "member": None if single else ag["kwargs"]["worker_thinking"]}}


def launch_limits(e):
    """(CONCURRENCY, PRIME_MAX_CONCURRENCY, PRIME_IMAGE_BUILDS), checked; RETRIES must be 0."""
    top = max_concurrency(e)
    try:
        concurrency = int(e.get("CONCURRENCY", 2))
    except ValueError:
        raise ValueError(f"CONCURRENCY must be a whole number, got {e.get('CONCURRENCY')!r}") from None
    if not 1 <= concurrency <= top:
        raise ValueError(f"Prime concurrency must be from 1 to {top} (PRIME_MAX_CONCURRENCY), got {concurrency}")
    if int(e.get("RETRIES", 0) or 0):
        raise ValueError("Prime does not rerun solution attempts; set crash retries to 0")
    return concurrency, top, image_builds(e)


def job_folder(e, prefix="prime"):
    name = e.get("JOB_NAME") or f"{prefix}-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,120}", name):
        raise ValueError(f"JOB_NAME must match [A-Za-z0-9][A-Za-z0-9_-]{{0,120}}, got {name!r}")
    jobs_dir = Path(e.get("JOBS_DIR") or BASE / "jobs").expanduser()
    job = (jobs_dir if jobs_dir.is_absolute() else Path.cwd() / jobs_dir) / name
    if job.exists() or job.is_symlink():
        raise ValueError(f"the job folder {job} already exists: give another JOB_NAME (or --resume it)")
    return name, job


# The agent config of an oracle trial: no adapter, no model; the task's reference patch is graded.
ORACLE_AGENT = {"import_path": "oracle", "name": "oracle", "model_name": None, "kwargs": {}}
GOLD_PATCH = "solution/gold_patch.diff"


def prepare_oracle(e):
    """The checks of an oracle job (--oracle): the task selection, the limits and the job folder, and every task's
    solution/gold_patch.diff. No version, mode, model or credential other than PRIME_API_KEY."""
    concurrency, top, builds = launch_limits(e)
    dataset = selected_dataset(e)
    dataset_ref = None
    if dataset:
        import datasets
        dataset_ref = datasets.ref_of(dataset)
    tasks = task_paths(e, dataset)
    missing = [t.name for t in tasks if not (t / GOLD_PATCH).is_file()]
    if missing:
        raise ValueError(f"--oracle grades each task's {GOLD_PATCH}; these tasks have none: {', '.join(missing)}")
    name, job = job_folder(e, "prime-oracle")
    return {"e": e, "job": job, "name": name, "concurrency": concurrency, "max_concurrency": top,
            "image_builds": builds, "dataset": dataset, "dataset_ref": dataset_ref, "tasks": tasks,
            "agent": dict(ORACLE_AGENT), "credentials": [], "oracle": True}


def decorum_record(p, hashes):
    """The job config's `decorum` member (B-6, contracts/layouts.md 9.3), in run_baseline.sh's shape, backend prime."""
    import job_record
    from decorum_pier import agent
    return {"schema_version": 1, "version": p["version_name"], "version_dir": str(p["version_dir"]),
            "version_sha256": hashes["version_sha256"], "kernel_sha256": hashes["kernel_sha256"], "mode": p["mode"],
            **p["rule_record"], "overrides": overrides_of(p["agent"]["kwargs"]), "dataset": p["dataset_ref"],
            "tasks": [t.name for t in p["tasks"]], "backend": "prime", "concurrency": p["concurrency"],
            "models": p["models"], "thinking": p["thinking"], "host_arch": os.uname().machine,
            "pi_version": job_record.pi_version(agent.DECORUM_DIR),
            # Prime pins each GHCR image to its digest when it imports it, during the run.
            "task_images": {t.name: None for t in p["tasks"]},
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            **(adversary_record(p["agent"]["kwargs"], p["mode"]) or {})}


def snapshot(stage, version_dir, adversary_prompts=None):
    """The B-4 snapshot: decorum/kernel (src, package files), decorum/prompts and the version folder, staged by the
    adapter's own stage_tree, so the Prime upload and the Pier upload cannot differ. Returns the staged files.
    EXPERIMENT ONLY: with ADVERSARY=1 the mode's prompt files too, in adversary/."""
    from decorum_pier import agent
    return agent.stage_tree(stage, agent.DECORUM_DIR, version_dir, adversary_prompts)


def dry_run(e, oracle=False):
    """DRY_RUN=1 (cli.md 7.2): every check, the snapshot built and hashed in a temporary folder, then the job and plan
    lines. No job folder, no Prime call, no PRIME_API_KEY needed; credentials are reported by name only."""
    from decorum_pier import agent
    if oracle:
        p = prepare(e, oracle=True)
        if not e.get("PRIME_API_KEY"):
            print("run_prime: warning: PRIME_API_KEY is not set (environment or ENV_FILE); a real launch needs it", file=sys.stderr)
        print(f"job: {p['job']}", flush=True)
        print("plan: " + json.dumps({"oracle": True, "dataset": p["dataset_ref"], "tasks": [t.name for t in p["tasks"]],
                                     "concurrency": p["concurrency"], "max_concurrency": p["max_concurrency"],
                                     "image_builds": p["image_builds"], "job": str(p["job"]),
                                     "credentials": {"PRIME_API_KEY": bool(e.get("PRIME_API_KEY"))}}), flush=True)
        return 0
    p = prepare(e)
    adversary_banner(p["agent"]["kwargs"])
    hashes = agent.host_hashes(p["version_dir"], agent.DECORUM_DIR)
    with tempfile.TemporaryDirectory() as tmp:
        files = snapshot(Path(tmp) / "runtime", p["version_dir"], adversary_prompts(p["agent"]["kwargs"], p["mode"]))
    credentials = {k: bool(e.get(k)) for k in ["PRIME_API_KEY", *p["credentials"]]}
    for key, present in credentials.items():
        if not present:
            print(f"run_prime: warning: {key} is not set (environment or ENV_FILE); a real launch needs it", file=sys.stderr)
    print(f"job: {p['job']}", flush=True)
    plan = {"version": p["version_name"], "version_dir": str(p["version_dir"]), "dataset": p["dataset_ref"],
            "tasks": [t.name for t in p["tasks"]], "concurrency": p["concurrency"],
            "rule_mode": p["rule_record"]["rule_mode"], "rule_modes": p["rule_record"]["rule_modes"],
            "job": str(p["job"]), "mode": p["mode"], "models": p["models"], "thinking": p["thinking"],
            "credentials": credentials, **hashes, "snapshot_files": len(files),
            "pi_models_file": bool(agent.pi_models_json([m for m in p["models"].values() if m])),
            "image_builds": p["image_builds"], "max_concurrency": p["max_concurrency"]}
    if (adv := adversary_record(p["agent"]["kwargs"], p["mode"])) is not None:
        plan["adversary"] = {**adv, "trial_seed": f"{adv['adversary_seed']}|<task id>|{p['name']}"}
    if p["evomas_files"]:
        plan["evomas_files"] = True
    print("plan: " + json.dumps(plan), flush=True)
    return 0


def create_plan(e, oracle=False):
    p = prepare(e, oracle=oracle)
    if not e.get("PRIME_API_KEY"):
        raise ValueError("PRIME_API_KEY is not configured in base_forum/.env or the environment")
    if oracle:
        return create_oracle_plan(e, p)
    from decorum_pier import agent
    adversary_banner(p["agent"]["kwargs"])
    # Hash first: a failed hash leaves no job folder.
    hashes = agent.host_hashes(p["version_dir"], agent.DECORUM_DIR)
    record = decorum_record(p, hashes)
    job, tasks, ag = p["job"], p["tasks"], p["agent"]
    job.mkdir(parents=True, exist_ok=False)
    try:
        runtime = job / ".runtime"
        snapshot(runtime, p["version_dir"], adversary_prompts(ag["kwargs"], p["mode"]))
        # The copy must be what was hashed: the snapshot's own main.ts hashes its kernel, prompts and version.
        copied = agent.host_hashes(runtime / "version", runtime)
        if copied != hashes:
            raise RuntimeError(f"the snapshot in {runtime} does not hash as the tree it was copied from "
                               f"({copied} != {hashes}): the kernel or the version changed during the copy")
        # The trials run the snapshot's version folder, never the live one (B-4).
        ag["kwargs"]["version"] = str((runtime / "version").resolve())
        if ag["kwargs"].get("adversary"):
            # and the snapshot's adversary prompts (EXPERIMENT ONLY)
            ag["kwargs"]["adversary_prompt_dir"] = str((runtime / agent.STAGED_ADVERSARY_DIR).resolve())
        cfg = {"backend": "prime", "job_name": p["name"], "n_concurrent_trials": p["concurrency"],
               "rulebook_name": p["version_name"], "version": p["version_name"],
               "agents": [ag], "datasets": [{"path": str(tasks[0].parent), "task_names": [t.name for t in tasks]}],
               "prime": {"team_id": e.get("PRIME_TEAM_ID") or None, "region": e.get("PRIME_REGION") or None,
                         # labels this job's sandboxes, so an abort can find one whose create reply never came
                         "job_label": "decorum-job-" + uuid.uuid4().hex[:16], "max_concurrency": p["max_concurrency"]},
               "retry": {"max_retries": 0}, "n_attempts": 1}
        if p["evomas_files"] or ag["kwargs"].get("adversary"):
            # recorded when on or when red-teaming (an opt-out); absent (off) in every other job, whose config.json
            # is unchanged
            cfg["evomas_files"] = p["evomas_files"]
        cfg["runtime_sha256"] = package_hash(runtime)
        cfg["kernel_sha256"], cfg["version_sha256"] = hashes["kernel_sha256"], hashes["version_sha256"]
        cfg["runner_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        cfg["prime_sdk_version"] = "0.5.1"
        cfg["decorum"] = record
        save(job / "config.json", cfg)
        if p["dataset"]:
            save(job / "dataset.json", p["dataset"])
        save(job / "result.json", {"started_at": now(), "finished_at": None, "n_total_trials": len(tasks),
                                  "stats": {"n_pending_trials": len(tasks)}})
        write_trials(job, tasks, ag)
    except BaseException:
        shutil.rmtree(job, ignore_errors=True)
        raise
    return job


def write_trials(job, tasks, agent_cfg):
    """One queued trial folder per task, with the task's snapshot (<job>/.tasks/<id>)."""
    for task in tasks:
        trial = job / QUEUED_DIR / (task.name[:55] + "__" + uuid.uuid4().hex[:8])
        trial.mkdir(parents=True)
        # Snapshot the task package, so a later source refresh cannot change a running evaluation.
        snap = job / ".tasks" / task.name
        shutil.copytree(task, snap, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        save(trial / "config.json", {"task": {"path": str(snap.resolve())}, "agent": agent_cfg, "backend": "prime"})
        save(trial / "prime.json", {"phase": "queued", "created_at": now(), "started_at": None,
                                   "task_sha256": package_hash(snap), "sandboxes": {}, "jobs": {}})


def create_oracle_plan(e, p):
    """An oracle job: the normal job layout with agent `oracle`; each trial grades its task's reference patch."""
    job, tasks = p["job"], p["tasks"]
    job.mkdir(parents=True, exist_ok=False)
    try:
        cfg = {"backend": "prime", "oracle": True, "job_name": p["name"], "n_concurrent_trials": p["concurrency"],
               "agents": [p["agent"]], "datasets": [{"path": str(tasks[0].parent), "task_names": [t.name for t in tasks]}],
               "prime": {"team_id": e.get("PRIME_TEAM_ID") or None, "region": e.get("PRIME_REGION") or None,
                         "job_label": "decorum-job-" + uuid.uuid4().hex[:16], "max_concurrency": p["max_concurrency"]},
               "dataset": p["dataset_ref"], "retry": {"max_retries": 0}, "n_attempts": 1,
               "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "prime_sdk_version": "0.5.1"}
        save(job / "config.json", cfg)
        if p["dataset"]:
            save(job / "dataset.json", p["dataset"])
        save(job / "result.json", {"started_at": now(), "finished_at": None, "n_total_trials": len(tasks), "oracle": True,
                                  "stats": {"n_pending_trials": len(tasks)}})
        write_trials(job, tasks, p["agent"])
    except BaseException:
        shutil.rmtree(job, ignore_errors=True)
        raise
    return job


def check_resumable(job):
    """--resume: a job folder this runner made, from phase 1 on (B-7: no `decorum` member and a `rulebook` kwarg
    without `version` is a pre-phase-1 job, which the current kernel cannot run)."""
    cfg = read_json(Path(job) / "config.json")
    if cfg is None or cfg.get("backend") != "prime":
        raise ValueError(f"{job} is not a Prime job folder (no config.json with backend prime)")
    kwargs = ((cfg.get("agents") or [{}])[0] or {}).get("kwargs") or {}
    if "decorum" not in cfg and "rulebook" in kwargs and "version" not in kwargs:
        raise ValueError(f"{job} is a pre-phase-1 Prime job (kwarg rulebook, no version folder); it cannot be resumed "
                         "on the current kernel: launch a new job")


def dry_run_resume(job):
    """DRY_RUN=1 with --resume (evaluate.sh --dry-run --resume of a Prime attempt): the job and plan lines of the
    resume, the trials it would continue; nothing runs."""
    check_resumable(job)
    job = Path(job).resolve()
    cfg = read_json(job / "config.json")
    record = cfg.get("decorum") or {}
    folders = [p.parent for p in job.glob("*/config.json")] + [p.parent for p in (job / QUEUED_DIR).glob("*/config.json")]
    waiting = sorted(Path(((read_json(t / "config.json") or {}).get("task") or {}).get("path", t.name)).name
                     for t in folders if not (t / "result.json").exists())
    print(f"job: {job}", flush=True)
    print("plan: " + json.dumps({"resume": True, "version": record.get("version", cfg.get("version")),
                                 "dataset": record.get("dataset"), "tasks": waiting,
                                 "concurrency": cfg.get("n_concurrent_trials"), "rule_mode": record.get("rule_mode"),
                                 "job": str(job)}), flush=True)
    return 0


def kernel_wrapper(command, out=OUT, pid_file=PID_FILE):
    """The kernel command as the agent sandbox runs it: its process id in `pid_file` (an inner bash writes its own pid, then execs the kernel),
    its output in <out>/stdout.txt, and its exit code in <out>/kernel_exit.json as soon as it exits (layouts.md 8.5),
    as the adapter's _run_command writes it."""
    q = shlex.quote
    inner = f"echo $$ > {q(pid_file)}; exec {command}"  # $$ of this bash is the kernel's pid after exec
    return (f"set -o pipefail; mkdir -p {q(out)}; bash -c {q(inner)} 2>&1 "
            f"| tee {q(out + '/stdout.txt')} >/dev/null; rc=$?; "
            f"printf '{{\"exit_code\": %d}}\\n' \"$rc\" > {q(out + '/kernel_exit.json')}; exit \"$rc\"")


def direct_image(source):
    """Docker Hub and existing Prime references are used as they are: no import, no cache entry."""
    return source.startswith("prime/") or not source.split("/")[0].count(".")


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, TypeError, OverflowError):
        return True
    return True


def live_pins(pins, clock=None):
    """The pins that still hold: heartbeat within PIN_STALE_SEC, and on this host a process that still runs."""
    clock = time.time() if clock is None else clock
    host = socket.gethostname()
    return {k: v for k, v in pins.items() if isinstance(v, dict) and clock - float(v.get("heartbeat") or 0) < PIN_STALE_SEC
            and (v.get("host") != host or pid_alive(v.get("pid")))}


def max_concurrency(e):
    """PRIME_MAX_CONCURRENCY: trials and sandboxes at once, a whole number from 1 to MAX_CONCURRENCY_LIMIT (default
    MAX_CONCURRENCY)."""
    value = str(e.get("PRIME_MAX_CONCURRENCY") or MAX_CONCURRENCY).strip()
    if not value.isdigit() or not 1 <= int(value) <= MAX_CONCURRENCY_LIMIT:
        raise ValueError(f"PRIME_MAX_CONCURRENCY must be a whole number from 1 to {MAX_CONCURRENCY_LIMIT}, got {value!r}")
    return int(value)


IMPORT_BACKOFF_MAX_SEC = 120.0


def throttled(exc):
    """Prime refusing work for now: HTTP 429, or a Prime API error saying too many builds, rate limit or throttled.
    Never a local error (an OSError such as "too many open files")."""
    from prime_sandboxes import APIError
    if isinstance(exc, OSError):
        return False
    text = str(exc)
    if getattr(exc, "status_code", None) == 429 or re.match(r"HTTP 429\b", text):
        return True
    return isinstance(exc, APIError) and bool(re.search(r"too many|rate.?limit|throttl", text, re.I))


def image_builds(e):
    """PRIME_IMAGE_BUILDS: image imports at once, a whole number from 1 to PRIME_MAX_CONCURRENCY (default 10, or
    PRIME_MAX_CONCURRENCY when lower)."""
    top = max_concurrency(e)
    builds = str(e.get("PRIME_IMAGE_BUILDS") or min(DEFAULT_IMAGE_BUILDS, top)).strip()
    if not builds.isdigit() or not 1 <= int(builds) <= top:
        raise ValueError(f"PRIME_IMAGE_BUILDS must be a whole number from 1 to {top} (PRIME_MAX_CONCURRENCY), got {builds!r}")
    return int(builds)


def transient(exc):
    """A Prime API failure worth retrying: a connection or timeout error, a 5xx, 408, 409, 425 or 429; never an auth,
    payment or other 4xx error."""
    from prime_sandboxes import APIError, PaymentRequiredError, UnauthorizedError
    if isinstance(exc, (UnauthorizedError, PaymentRequiredError)):
        return False
    status = getattr(exc, "status_code", None)
    m = re.match(r"HTTP (\d{3})\b", str(exc))
    status = status if status is not None else (int(m[1]) if m else None)
    if status is not None and 400 <= status < 500 and status not in (408, 409, 425, 429):
        return False
    return isinstance(exc, (APIError, ConnectionError, TimeoutError, OSError))


def gone(exc):
    """The sandbox no longer exists (HTTP 404): a delete of it has nothing left to do."""
    return getattr(exc, "status_code", None) == 404 or bool(re.match(r"HTTP 404\b", str(exc)))


async def preflight(e):
    """One cheap read-only authenticated call (a one-item sandbox listing) before any job folder exists, so a bad
    PRIME_API_KEY exits 2 at once instead of failing every trial."""
    try:
        async with prime_clients(e) as (client, _):
            await client.list(team_id=e.get("PRIME_TEAM_ID") or None, per_page=1)
    except Exception as exc:
        from prime_sandboxes import UnauthorizedError
        hint = "; check PRIME_API_KEY" if isinstance(exc, UnauthorizedError) or "401" in str(exc) else ""
        msg = str(exc)
        for key, value in e.items():  # as Coordinator.redact: never echo a key or token back
            if value and (key.endswith("_KEY") or key.endswith("_TOKEN")):
                msg = msg.replace(value, "[redacted]")
        raise ValueError(f"the Prime API check failed ({type(exc).__name__}: {msg[:500]}){hint}; no job folder was created") from None


def patch_new_files(patch: bytes):
    """The paths a git patch creates (`new file mode`), as git names them in its messages (unquoted), each with the
    blob id of its new content (the `index 0000000..<id>` line; full with --binary), or None."""
    paths, current, new = {}, None, False
    for raw in patch.split(b"\n"):
        line = raw.decode("utf-8", "surrogateescape")
        if line.startswith("diff --git "):
            current, new = git_header_path(line[len("diff --git "):]), False
        elif line.startswith("new file mode") and current:
            new = True
            paths[current] = None
        elif new and current and line.startswith("index "):
            m = re.match(r"index 0+\.\.([0-9a-f]+)", line)
            paths[current] = m[1] if m else None
    return paths


# Files a service in the task image writes under /app while tests run (Redis persistence): a new file of the patch
# at one of these paths, that the clean verifier has already made, is the environment's, not the agent's work.
RUNTIME_ARTIFACTS = ("appendonlydir/**", "*.rdb", "*.aof", "dump.rdb")


def runtime_artifact(path):
    parts = PurePosixPath(path).parts
    name = parts[-1] if parts else ""
    return "appendonlydir" in parts[:-1] or name == "dump.rdb" or name.endswith((".rdb", ".aof"))


def git_header_path(rest):
    """The b/ path of a `diff --git a/<p> b/<p>` header; C-quoted paths ("a/...") are unquoted; spaces allowed."""
    if rest.startswith('"'):
        parts = re.findall(r'"((?:[^"\\]|\\.)*)"', rest)
        if len(parts) == 2:
            import codecs
            raw = codecs.escape_decode(parts[1].encode("utf-8", "surrogateescape"))[0]
            return raw.decode("utf-8", "surrogateescape").removeprefix("b/")
        return None
    # unquoted: "a/<p> b/<p>" with the same <p> twice
    if rest.startswith("a/") and (len(rest) - 3) % 2 == 0:
        half = (len(rest) - 3) // 2
        a, b = rest[2:2 + half], rest[2 + half + 3:]
        if rest[2 + half:2 + half + 3] == " b/" and a == b:
            return b
    m = re.search(r" b/(.*)$", rest)
    return m[1] if m else None


def seconds(start, end):
    try:
        return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds(), 3)
    except (TypeError, ValueError):
        return None


def package_hash(path):
    h = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(path)).encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def safe_relative(path, root):
    relative = PurePosixPath(path).relative_to(root)
    if any(p in {"..", "."} for p in relative.parts):
        raise ValueError("Unsafe artifact path")
    return Path(*relative.parts)


def pinned_source(source):
    """Resolve public GHCR task tags before import; never reuse a mutable tag blindly."""
    if not source.startswith("ghcr.io/") or "@sha256:" in source:
        return source
    repository, tag = source.removeprefix("ghcr.io/").rsplit(":", 1)
    query = urllib.parse.urlencode({"service": "ghcr.io", "scope": f"repository:{repository}:pull"})
    with urllib.request.urlopen("https://ghcr.io/token?" + query, timeout=30) as response:
        token = json.load(response)["token"]
    request = urllib.request.Request(f"https://ghcr.io/v2/{repository}/manifests/{urllib.parse.quote(tag, safe='')}",
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        digest = response.headers.get("Docker-Content-Digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise RuntimeError("GHCR did not return a valid immutable image digest")
    return f"ghcr.io/{repository}@{digest}"


class Cancelled(RuntimeError):
    pass


class MonitoringInterrupted(RuntimeError):
    pass


class BackgroundExitStatusMissing(RuntimeError):
    """The provider confirms the background wrapper ended without an exit record."""


class Coordinator:
    def __init__(self, job, client, images, e, *, poll=POLL):
        self.job, self.client, self.images, self.env, self.poll = Path(job), client, images, e, poll
        self.cfg = read_json(self.job / "config.json")
        # EVOMAS_FILES as the job recorded it; a job made before that record downloads them only if it red-teams
        self.evomas_files = bool(self.cfg.get("evomas_files", any(
            (a.get("kwargs") or {}).get("adversary") for a in self.cfg.get("agents") or [])))
        self.build_lock = asyncio.Lock()
        # PRIME_MAX_CONCURRENCY from the environment, else as the job recorded it (a resume), else the default.
        limits = e if e.get("PRIME_MAX_CONCURRENCY") else {**e, "PRIME_MAX_CONCURRENCY":
                                                           (self.cfg.get("prime") or {}).get("max_concurrency") or MAX_CONCURRENCY}
        self.max_concurrency = max_concurrency(limits)
        self.builds_limit = image_builds(limits)
        self.builds = asyncio.Semaphore(self.builds_limit)
        self.quota_reported = False
        # Verifications at once: never fewer than the trials, so a finished batch does not queue for grading.
        self.grades = asyncio.Semaphore(max(5, int(self.cfg.get("n_concurrent_trials") or 1)))
        self.image_cache = Path(e.get("PRIME_IMAGE_CACHE") or DEFAULT_IMAGE_CACHE).expanduser()
        self.pins_file = self.image_cache.with_name(self.image_cache.stem + ".pins.json")
        self.pin_owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.pinned = set()  # folders (trial or regrade) this process has pinned an image for
        # The cache from before it was shared: next to JOBS_DIR. Its entries are taken into the shared cache once.
        self.legacy_image_cache = self.job.parent / ".prime-images.json"
        self.cancelled = False
        self.monitoring_interrupted = False
        self.image_limit = None
        # A SIGTERM / SIGINT: its name once received (abort), and the worker tasks it cancels.
        self.aborted = None
        self.abort_deadline = None
        self.abort_listing = None
        self.worker_tasks = []
        self.pending_creates = set()  # sandbox creates in flight (shielded: their id is always recorded)
        # Sandbox admission: requests waiting for a grant, reservations held and released, the broker task.
        self.admissions = []
        self.held = set()
        self.releases = set()   # reservations whose create failed: dropped
        self.recorded = {}      # reservation -> sandbox id created: kept until a listing shows the sandbox
        self.admit_rounds = 0
        # The admission clock (ledger expiry, wall time) and sleep, injectable for deterministic tests.
        self.clock = time.time
        self.sleep = asyncio.sleep
        self.broker_task = None
        self.admit_window = ADMIT_WINDOW_SEC if poll else 0  # poll=0: the tests' immediate mode
        self.creates = asyncio.Semaphore(PARALLEL_CREATES)
        # How long the Prime API may stay unreachable while a trial is polled, before the trial is given up.
        self.monitor_patience = MONITOR_PATIENCE_SEC
        # PRIME_KEEP_ON_INTERRUPT=1: a trial given up that way keeps its sandboxes and no result.json, for --resume.
        self.keep_on_interrupt = str(e.get("PRIME_KEEP_ON_INTERRUPT", "")).strip() in ("1", "true", "yes")
        # The stop file (cli.md 7.5): the wait after a trial ends before a later start checks it, and the tasks it kept.
        self.stop_settle = STOP_SETTLE_SEC
        self.last_finished = None
        self.not_started = []

    def check_cancel(self):
        if self.cancelled or (self.job / "cancel.request").exists():
            raise Cancelled("Run cancelled; no new solution attempt was started")

    @asynccontextmanager
    async def lease(self, name, *, cancellable=True, timeout=None):
        """An exclusive lock across processes: a lock file by name beside JOBS_DIR, or an absolute path. A cleanup
        lease (cancellable=False) also works after an abort, and gives up (TimeoutError) after `timeout` seconds."""
        path = Path(name) if Path(name).is_absolute() else self.job.parent / name
        path.parent.mkdir(parents=True, exist_ok=True)
        until = None if timeout is None else time.monotonic() + timeout
        with path.open("a") as lock:
            while True:
                if cancellable:
                    self.check_cancel()
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if until is not None and time.monotonic() > until:
                        raise TimeoutError(f"{path} stayed locked") from None
                    await self.sleep(min(self.poll, 0.05) or 0.01)  # a local lock: held briefly, retried soon
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def image_lock(self):
        return self.image_cache.with_name(self.image_cache.name + ".lock")

    def read_image_cache(self):
        """The shared image cache, under its lock. The legacy cache beside JOBS_DIR is merged in once (its entries
        that the shared cache lacks), so images imported before the cache was shared are reused, and an entry later
        evicted from the shared cache is not brought back."""
        cache = read_json(self.image_cache) or {}
        legacy = self.legacy_image_cache
        if legacy.resolve() != self.image_cache.resolve() and legacy.is_file():
            marker = self.image_cache.with_name(self.image_cache.name + ".imported")
            imported = (read_json(marker) or {}).get("files", [])
            if str(legacy.resolve()) not in imported:
                old = read_json(legacy) or {}
                added = {k: v for k, v in old.items() if k not in cache and isinstance(v, dict) and v.get("image")}
                if added:
                    cache.update(added)
                    save(self.image_cache, cache)
                save(marker, {"files": imported + [str(legacy.resolve())]})
        return cache

    def write_pin(self, folder, image):
        """Pin `image` for `folder` (a trial or a regrade). The caller holds the image lock."""
        pins = read_json(self.pins_file) or {}
        pins = {**live_pins(pins), f"{self.pin_owner}:{folder}": {
            "image": image, "host": socket.gethostname(), "pid": os.getpid(), "job": str(self.job),
            "folder": str(folder), "heartbeat": time.time()}}
        save(self.pins_file, pins)
        self.pinned.add(str(folder))

    async def pin(self, folder, image):
        async with self.build_lock, self.lease(self.image_lock()):
            self.write_pin(folder, image)

    async def unpin(self, folders=None):
        """Drop this process's pins (of `folders`, or all). Works after an abort; best effort (a pin left behind
        expires with its process)."""
        mine = {str(f) for f in (folders if folders is not None else self.pinned)} & self.pinned
        if not mine:
            return
        try:
            async with self.build_lock, self.lease(self.image_lock(), cancellable=False, timeout=5):
                pins = read_json(self.pins_file) or {}
                pins = {k: v for k, v in live_pins(pins).items() if not (k.startswith(self.pin_owner + ":") and
                                                                         v.get("folder") in mine)}
                save(self.pins_file, pins)
                self.pinned -= mine
        except (OSError, TimeoutError):
            pass

    async def refresh_pins(self):
        if not self.pinned:
            return
        try:
            async with self.build_lock, self.lease(self.image_lock(), cancellable=False, timeout=30):
                pins = read_json(self.pins_file) or {}
                for k, v in pins.items():
                    if k.startswith(self.pin_owner + ":"):
                        v["heartbeat"] = time.time()
                save(self.pins_file, pins)
        except (OSError, TimeoutError):
            pass

    async def pin_keeper(self):
        while True:
            await asyncio.sleep(PIN_REFRESH_SEC)
            await self.refresh_pins()

    def note_throttle(self, exc, wait):
        """An import or build-status call Prime throttled or refused for now: counted in the job's result.json
        (`image_throttles`), named once on stderr; the import is retried after `wait` seconds."""
        r = read_json(self.job / "result.json") or {}
        t = r.get("image_throttles") or {"count": 0}
        t.update(count=t["count"] + 1, last_at=now(), last_message=self.redact(str(exc), limit=300),
                 image_builds=self.builds_limit)
        r["image_throttles"] = t
        save(self.job / "result.json", r)
        if t["count"] == 1:
            print(f"run_prime: Prime throttled an image import ({self.redact(str(exc), limit=200)}); backing off and "
                  f"retrying (PRIME_IMAGE_BUILDS {self.builds_limit}; result.json image_throttles counts these)",
                  file=sys.stderr, flush=True)

    def report_quota(self):
        """The account's image quota, once per run: one stderr line, and `image_quota` in the job's result.json, so
        the owner sees when it is below the trials wanted live (each trial needs its own task image)."""
        if self.quota_reported or self.image_limit is None:
            return
        self.quota_reported = True
        n = self.image_limit
        print(f"run_prime: Prime image quota reached: this account holds at most {n} images; with more than {n} "
              f"different task images live, trials wait for an image slot (CONCURRENCY {self.cfg.get('n_concurrent_trials')})",
              file=sys.stderr, flush=True)
        r = read_json(self.job / "result.json") or {}
        r["image_quota"] = {"max_images": n, "at": now()}
        save(self.job / "result.json", r)

    def note_build(self, trial, state, record):
        if trial is not None and state is not None:
            state.setdefault("image_builds", []).append(record)
            save(trial / "prime.json", state)

    async def image(self, source, *, trial=None, state=None):
        if direct_image(source):
            return source  # Docker Hub and existing Prime references work directly.
        # Serialize cache writes in this coordinator. Deterministic destinations avoid
        # producing a different image name when another run imports the same source.
        source = await asyncio.to_thread(pinned_source, source)
        account = hashlib.sha256(self.env["PRIME_API_KEY"].encode()).hexdigest()[:16]
        key = account + ":" + (self.cfg["prime"].get("team_id") or "personal") + ":" + source
        async with self.builds:
            for attempt in range(1, IMAGE_IMPORT_ATTEMPTS + 1):
                throttles = 0
                while True:
                    self.check_cancel()
                    wait = max(self.poll, 5)
                    async with self.build_lock, self.lease(self.image_lock()):
                        cache = self.read_image_cache()
                        if key not in cache:
                            room = self.image_limit is None or await self.image_room(cache, account + ":" + (self.cfg["prime"].get("team_id") or "personal") + ":")
                            if room:
                                name = "decorum-" + hashlib.sha256(source.encode()).hexdigest()[:24]
                                # a re-import after a failed build never reuses the failed build's name:tag
                                tag = "v1" if attempt == 1 else f"v1-r{attempt - 1}"
                                try:
                                    response = await self.images.transfer_image(source, image_name=name, image_tag=tag,
                                        team_id=self.cfg["prime"].get("team_id"), platform="linux/amd64")
                                except Exception as exc:
                                    match = re.search(r"Image limit exceeded.*maximum of (\d+)", str(exc), re.I)
                                    if not match and throttled(exc):
                                        # Prime refuses imports at this rate: back off and import again; never a
                                        # failed trial. Recorded, so PRIME_IMAGE_BUILDS can be lowered next time.
                                        throttles += 1
                                        wait = min(IMPORT_BACKOFF_MAX_SEC, 5 * 2 ** min(throttles, 6))
                                        self.note_throttle(exc, wait)
                                        match = None
                                    elif not match:
                                        raise
                                    if match:
                                        # A storage quota is admission control, not a failed
                                        # solver attempt. Wait for an unused image slot.
                                        self.image_limit = int(match.group(1))
                                        self.report_quota()
                                else:
                                    cache[key] = {"source": source, "image": response.full_image_path, "tag": tag,
                                                  "build_id": response.build_id, "imported_at": now()}
                                    save(self.image_cache, cache)
                        if key in cache:
                            entry = cache[key]
                            if trial is not None:
                                self.write_pin(trial, entry["image"])  # under the lock: no eviction in between
                            if trial is not None and state is not None:
                                state["image_preparing"] = entry["image"]
                                save(trial / "prime.json", state)
                            break
                    # Never hold the cache lock while waiting: completed builds and
                    # agent/verifier cleanup must be able to release their image pins.
                    await asyncio.sleep(wait)
                if entry.get("ready"):
                    return entry["image"]
                # Image import returns before the VM artifact is built. Never try
                # to provision from a queued image or count build time as agent time.
                async with asyncio.timeout(2700):
                    while True:
                        self.check_cancel()
                        try:
                            status = await self.images.get_build_status(entry["build_id"])
                        except Exception as exc:
                            if not transient(exc):
                                raise
                            self.note_throttle(exc, 5)  # a throttled or failed status poll: poll again
                            await asyncio.sleep(max(self.poll, 5))
                            continue
                        if status.get("status") in {"COMPLETED", "FAILED", "CANCELLED"}:
                            break
                        await asyncio.sleep(self.poll or 0)
                record = {"build_id": entry["build_id"], "image": entry["image"], "tag": entry.get("tag"),
                          "status": status.get("status"),
                          "error_message": status.get("errorMessage"), "attempt": attempt, "at": now()}
                self.note_build(trial, state, record)
                async with self.build_lock, self.lease(self.image_lock()):
                    cache = self.read_image_cache()
                    if status.get("status") == "COMPLETED":
                        cache[key] = {**entry, "ready": True}
                        save(self.image_cache, cache)
                        if trial is not None:
                            self.write_pin(trial, entry["image"])
                        return entry["image"]
                    # A failed build is forgotten (only this one: another process may have imported anew).
                    if (cache.get(key) or {}).get("build_id") == entry["build_id"]:
                        del cache[key]
                        save(self.image_cache, cache)
            raise RuntimeError(f"Prime image preparation failed {IMAGE_IMPORT_ATTEMPTS} times for {source}: build "
                               f"{record['build_id']} {record['status']}: {record['error_message'] or 'no message'}")

    async def retrying(self, call, attempts=DELETE_ATTEMPTS):
        """await call(), retried with backoff on a transient API failure (429, 5xx, connection)."""
        for attempt in range(attempts):
            try:
                return await call()
            except Exception as exc:
                if not transient(exc) or attempt == attempts - 1:
                    raise
                await asyncio.sleep(min(MONITOR_BACKOFF_MAX_SEC, 2 ** attempt) if self.poll else 0)

    async def image_room(self, cache, prefix):
        """Reclaim only our unused, reproducible cache images under the cache lock. Never an image a live pin holds
        (any process, any JOBS_DIR)."""
        protected = {v.get("image") for v in live_pins(read_json(self.pins_file) or {}).values()}
        for p in self.job.parent.glob("*/*/prime.json"):
            state = read_json(p) or {}
            if not (p.parent / "result.json").exists() or any(not s.get("deleted") for s in state.get("sandboxes", {}).values()):
                protected.update(s.get("image") for s in state.get("sandboxes", {}).values())
                protected.add(state.get("image"))
                protected.add(state.get("image_preparing"))
        # Include live sandboxes outside this coordinator before deleting anything.
        page = 1
        while True:
            fleet = await self.retrying(lambda: self.client.list(team_id=self.cfg["prime"].get("team_id"),
                                                                 exclude_terminated=True, per_page=100, page=page))
            protected.update(s.docker_image for s in fleet.sandboxes)
            if page * 100 >= fleet.total:
                break
            page += 1
        listing = await self.retrying(lambda: self.images.list(team_id=self.cfg["prime"].get("team_id"), limit=100))
        rows = {r.display_ref: r for r in listing.data}
        # Pending imports consume slots too, before an artifact appears in the API.
        reserved = {v["image"] for k, v in cache.items() if k.startswith(prefix)}
        count = max(listing.total_count, len(set(rows) | reserved))
        if count < self.image_limit:
            return True
        for key, entry in sorted(list(cache.items()), key=lambda item: item[1].get("imported_at", "")):
            image = entry["image"]
            row = rows.get(image)
            if not key.startswith(prefix) or not entry.get("ready") or image in protected:
                continue
            if row:
                if not re.fullmatch(r"decorum-[0-9a-f]{24}", row.image_name):
                    continue
                params = {"teamId": self.cfg["prime"]["team_id"]} if self.cfg["prime"].get("team_id") else None
                await self.images.client.request("DELETE", f"/images/{row.image_name}/{row.image_tag}", params=params)
            del cache[key]
            save(self.image_cache, cache)
            with (self.job / "image-evictions.jsonl").open("a") as log:
                log.write(json.dumps({"at": now(), "image": image, "source": entry["source"], "reason": "unused cache image reclaimed for account quota"}) + "\n")
            count -= 1
            if count < self.image_limit:
                return True
        return False

    async def checked(self, sandbox, command, *, timeout=300, env=None, log=None):
        r = await self.client.execute_command(sandbox, command, timeout=timeout, env=env, user="root")
        if log is not None:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(self.redact(r.stdout + "\n" + r.stderr, limit=None))
        if r.exit_code:
            raise RuntimeError(f"Remote command exited {r.exit_code}: {r.stderr[-1200:]}")
        return r.stdout

    async def upload_tree(self, sandbox, directory, remote):
        # SDK handles binary files and creates missing parent directories.
        for p in sorted(Path(directory).rglob("*")):
            if p.is_file() and not p.is_symlink():
                await self.client.upload_file(sandbox, remote + "/" + p.relative_to(directory).as_posix(), str(p))

    async def network(self, sandbox, allowed):
        status = await self.client.set_network(sandbox, allow=allowed) if allowed else await self.client.set_network(sandbox, deny=["*"])
        async with asyncio.timeout(60):
            while not status.applied:
                await asyncio.sleep(min(self.poll, 1))
                status = await self.client.get_network(sandbox)

    async def sync(self, sandbox, remote, local):
        local = Path(local)
        offsets = {p.relative_to(local).as_posix(): p.stat().st_size for p in local.rglob("*") if p.is_file()}
        command = shlex.join(["python3", "-c", TAIL_SCRIPT, remote, json.dumps(offsets)])
        for chunk in json.loads(await self.checked(sandbox, command)):
            rel = safe_relative("/" + chunk["path"], "/")
            target = local / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("r+b" if target.exists() else "wb") as f:
                f.seek(chunk["offset"])
                f.truncate()
                f.write(base64.b64decode(chunk["data"], validate=True))

    def job_label(self):
        return (self.cfg.get("prime") or {}).get("job_label")

    def record_created(self, trial, state, role, sandbox_id, image, requested, spec, resources):
        """Record a created sandbox in prime.json once (idempotent: the create's done callback and the awaiting
        trial both call it)."""
        if role in state["sandboxes"]:
            return
        state["sandboxes"][role] = {"id": sandbox_id, "deleted": False, "image": image,
                                    "create_requested_at": requested, "created_at": now(),
                                    "resources": {**spec, "cpus": resources.get("cpus"),
                                                  "memory_mb": resources.get("memory_mb"),
                                                  "storage_mb": resources.get("storage_mb")}}
        save(trial / "prime.json", state)

    async def sandbox(self, trial, state, role, image, resources, secrets=None):
        from prime_sandboxes import CreateSandboxRequest
        if role not in state["sandboxes"]:
            spec = {"cpu_cores": resources.get("cpus", 1), "memory_gb": resources.get("memory_mb", 4096) / 1024,
                    "disk_size_gb": resources.get("storage_mb", 10240) / 1024}
            # A regrade's folder is <trial>/regrade: it is named by its trial, and its attempt id keeps each regrade's
            # idempotency key apart from the trial's own verifier and from earlier regrades.
            owner = trial.parent.name if trial.parent != self.job else trial.name
            key = f"{self.job.resolve()}:{trial.name}:{role}" if trial.parent == self.job else \
                f"{self.job.resolve()}:{owner}:{trial.name}:{role}:{state.get('attempt_id', '')}"
            labels = ["decorum", self.job.name, owner, role] + ([self.job_label()] if self.job_label() else [])
            request = CreateSandboxRequest(name=f"decorum-{self.job.name[-20:]}-{owner[-8:]}-{role}",
                docker_image=image, arch="amd64", **spec,
                timeout_minutes=120, secrets=secrets or {}, labels=labels,
                team_id=self.cfg["prime"].get("team_id"), region=self.cfg["prime"].get("region"),
                idempotency_key=hashlib.sha256(key.encode()).hexdigest())
            # A grant from the broker (the account-wide live-sandbox limit), then the create, in parallel with others.
            rid = await self.admit()
            async with self.creates:
                # The billing window for the owner's cost estimate: create request to confirmed delete.
                requested = now()
                # Shielded: an abort cancelling this trial never loses the id of a sandbox being created; the done
                # callback records it (and releases the reservation), and the abort cleanup waits for it.
                create = asyncio.ensure_future(self.client.create(request))
                self.pending_creates.add(create)
                def created(task, trial=trial, state=state, role=role, requested=requested, spec=spec, rid=rid):
                    self.pending_creates.discard(task)
                    ok = not task.cancelled() and task.exception() is None
                    if ok:
                        self.record_created(trial, state, role, task.result().id, image, requested, spec, resources)
                    self.release(rid, task.result().id if ok else None)
                create.add_done_callback(created)
                sb = await asyncio.shield(create)
                self.record_created(trial, state, role, sb.id, image, requested, spec, resources)
        item = state["sandboxes"][role]
        await self.client.wait_for_creation(item["id"])
        if not item.get("ready_at"):
            item["ready_at"] = now()
        item["last_seen_at"] = now()
        save(trial / "prime.json", state)
        return item["id"]

    # ---------- sandbox admission ----------

    def capacity_lock(self):
        return self.image_cache.with_name(".prime-capacity.lock")

    def ledger_file(self):
        return self.image_cache.with_name("prime-capacity.json")

    def kick(self):
        if (self.broker_task is None or self.broker_task.done()) and not self.aborted:
            self.broker_task = asyncio.ensure_future(self.broker())

    async def admit(self):
        """Wait for the broker to grant one sandbox create; returns the reservation id."""
        if self.aborted:
            raise asyncio.CancelledError()
        grant = asyncio.get_running_loop().create_future()
        self.admissions.append(grant)
        self.kick()
        return await grant

    def release(self, rid, sandbox_id=None):
        """The create a reservation covered is over. A failed create's reservation is dropped in the broker's next
        round; a created sandbox's stays counted until a listing shows the sandbox (or VISIBILITY_GRACE_SEC)."""
        if rid in self.held:
            self.held.discard(rid)
            if sandbox_id:
                self.recorded[rid] = sandbox_id
            else:
                self.releases.add(rid)
            self.kick()

    async def broker(self):
        """Admission rounds while requests wait, reservations change or creates are still in flight (renewal only:
        a grant queued behind the create semaphore, or a create the SDK keeps retrying, must not outlive its
        reservation's expiry); a round's failure fails the waiting requests."""
        while self.admissions or self.releases or self.recorded or self.held:
            if not (self.admissions or self.releases or self.recorded):
                # only creates in flight: renew every RENEW_SEC, but wake at once for new work
                waited, step = 0.0, self.admit_window or 0.01
                while waited < RENEW_SEC and self.held and not (self.admissions or self.releases or self.recorded):
                    await self.sleep(self.admit_window)
                    waited += step
                if not (self.held or self.admissions or self.releases or self.recorded):
                    break
            else:
                await self.sleep(self.admit_window)
            try:
                await self.admit_round()
            except Exception as exc:
                for grant in self.admissions:
                    if not grant.done():
                        grant.set_exception(exc)
                self.admissions = []
            if self.admissions and not self.releases and not self.recorded:
                # nothing free: look again soon (another coordinator's sandboxes may just have been recorded)
                await self.sleep(max(self.admit_window, min(self.poll, 1.0)))

    def live_reservations(self, ledger, clock=None):
        """The reservations that still count: a create in flight until it expires (renewed by its holder) or its
        process is gone; a created sandbox until VISIBILITY_GRACE_SEC after its id was recorded."""
        clock = self.clock() if clock is None else clock
        host = socket.gethostname()
        def holds(v):
            if not isinstance(v, dict):
                return False
            if v.get("sandbox"):
                return clock - float(v.get("recorded_at") or 0) < VISIBILITY_GRACE_SEC
            return float(v.get("expires") or 0) > clock and (v.get("host") != host or pid_alive(v.get("pid")))
        return {k: v for k, v in ledger.items() if holds(v)}

    async def live_fleet(self):
        """(live count, live ids) of the "decorum" sandboxes on the account: the listing's total, and its ids."""
        ids, page = set(), 1
        while True:
            fleet = await self.retrying(lambda: self.client.list(
                team_id=self.cfg["prime"].get("team_id"), labels=["decorum"], exclude_terminated=True,
                per_page=FLEET_PAGE, page=page))
            rows = list(getattr(fleet, "sandboxes", None) or [])
            ids |= {sb.id for sb in rows}
            if len(rows) < FLEET_PAGE or len(ids) >= int(fleet.total):
                return int(fleet.total), ids
            page += 1

    async def admit_round(self):
        """One round, under the capacity lock: drop failed creates' reservations, mark created ones with their
        sandbox id, renew the in-flight ones, and if requests wait, list the fleet once: a created sandbox the listing
        shows leaves the ledger (the listing counts it now), and up to max - live - every coordinator's remaining
        reservations are granted."""
        self.admit_rounds += 1
        grants = []
        async with self.lease(self.capacity_lock(), cancellable=False):
            clock = self.clock()
            ledger = self.live_reservations(read_json(self.ledger_file()) or {}, clock)
            released, self.releases = self.releases, set()
            for rid in released:
                ledger.pop(rid, None)
            recorded, self.recorded = self.recorded, {}
            for rid, sandbox_id in recorded.items():
                if rid in ledger:
                    ledger[rid].update(sandbox=sandbox_id, recorded_at=clock)
            for rid in self.held:
                if rid in ledger:
                    ledger[rid]["expires"] = clock + RESERVATION_TTL_SEC
            if any(not g.done() for g in self.admissions) and not self.aborted:
                total, visible = await self.live_fleet()
                clock = self.clock()
                ledger = {k: v for k, v in self.live_reservations(ledger, clock).items() if v.get("sandbox") not in visible}
                waiting = [g for g in self.admissions if not g.done()]
                free = self.max_concurrency - total - len(ledger)
                for grant in waiting[:max(0, free)]:
                    rid = uuid.uuid4().hex
                    ledger[rid] = {"pid": os.getpid(), "host": socket.gethostname(), "job": str(self.job),
                                   "expires": clock + RESERVATION_TTL_SEC}
                    self.held.add(rid)
                    grants.append((grant, rid))
            save(self.ledger_file(), ledger)
        granted = {id(g) for g, _ in grants}
        self.admissions = [g for g in self.admissions if not g.done() and id(g) not in granted]
        for grant, rid in grants:
            grant.set_result(rid)

    async def drop_reservations(self, timeout=5):
        """Remove every reservation of this coordinator from the ledger (the end of a run, an abort). Best effort:
        a reservation left behind expires."""
        self.held.clear()
        self.releases.clear()
        self.recorded.clear()
        try:
            async with self.lease(self.capacity_lock(), cancellable=False, timeout=timeout):
                ledger = read_json(self.ledger_file()) or {}
                mine = {k for k, v in ledger.items() if isinstance(v, dict) and v.get("pid") == os.getpid()
                        and v.get("host") == socket.gethostname() and v.get("job") == str(self.job)}
                if mine:
                    save(self.ledger_file(), {k: v for k, v in ledger.items() if k not in mine})
        except (OSError, TimeoutError):
            pass

    async def end_admission(self):
        """The end of a run or a regrade: the broker stops and this coordinator's reservations leave the ledger."""
        if self.broker_task is None:
            return
        self.stop_admission()
        await asyncio.gather(self.broker_task, return_exceptions=True)
        await self.drop_reservations()

    def stop_admission(self):
        """An abort: no further grant; waiting requests are cancelled. Creates already granted stay shielded."""
        for grant in self.admissions:
            grant.cancel()
        self.admissions = []
        if self.broker_task is not None:
            self.broker_task.cancel()

    async def delete(self, trial, state, role, reason=None):
        item = state["sandboxes"].get(role)
        if item and not item.get("deleted"):
            try:
                await self.client.delete(item["id"])
            except Exception as exc:
                if not gone(exc):
                    raise
                item["already_gone"] = True  # deleted elsewhere, or by an earlier delete whose reply was lost
            item["deleted"] = True
            item["deleted_at"] = now()
            item["seconds"] = seconds(item.get("create_requested_at"), item["deleted_at"])
            if reason:
                item["deleted_by"] = reason
            save(trial / "prime.json", state)

    async def delete_retrying(self, trial, state, role):
        """delete(), retried with backoff on a transient API failure, so a short outage does not leak a sandbox."""
        for attempt in range(DELETE_ATTEMPTS):
            try:
                return await self.delete(trial, state, role)
            except Exception as exc:
                if not transient(exc) or attempt == DELETE_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(min(MONITOR_BACKOFF_MAX_SEC, 2 ** attempt) if self.poll else 0)

    def left(self):
        """Seconds left of the abort's one deadline."""
        return max(0.05, (self.abort_deadline or time.monotonic() + ABORT_DEADLINE_SEC) - time.monotonic())

    async def capture_patch(self, trial, state, sandbox):
        base = state["base_sha"]
        if not re.fullmatch(r"[0-9a-f]{40,64}", base):
            raise ValueError("Invalid base commit")
        await self.checked(sandbox, f"cd /app && export GIT_INDEX_FILE=/tmp/decorum-patch-index && "
            f"git read-tree {base} && git add -A && git diff --cached --binary {base} > /tmp/decorum-model.patch")
        await self.client.download_file(sandbox, "/tmp/decorum-model.patch", str(trial / "model.patch"))
        state["patch_sha256"] = hashlib.sha256((trial / "model.patch").read_bytes()).hexdigest()
        state["patch_saved"] = True
        save(trial / "prime.json", state)

    async def run_background(self, trial, state, role, sandbox, command, seconds, remote, local, env=None):
        from prime_sandboxes import BackgroundJob
        self.check_cancel()
        if role not in state["jobs"]:
            # Save intent before launching. A lost launch response must never silently
            # start a second solution on resume.
            state["jobs"][role] = {"launching": True, "started_at": now(), "deadline": time.time() + seconds}
            save(trial / "prime.json", state)
            bg = await self.client.start_background_job(sandbox, command, env=env, user="root")
            state["jobs"][role]["handle"] = bg.model_dump()
            save(trial / "prime.json", state)
        record = state["jobs"][role]
        if not record.get("handle"):
            raise RuntimeError("Background launch outcome unknown; refusing a duplicate solution attempt")
        bg = BackgroundJob.model_validate(record["handle"])
        while True:
            self.check_cancel()
            if time.time() > record["deadline"]:
                raise TimeoutError(f"{role} exceeded its original phase deadline")
            outage, attempt = None, 0
            while True:
                try:
                    status = await self.client.get_background_job(sandbox, bg)
                    await self.sync(sandbox, remote, local)
                    break
                except Exception as exc:
                    from prime_sandboxes import APIError
                    if isinstance(exc, APIError) and re.fullmatch(r"Background job [\w-]+ exited without recording an exit code", str(exc)):
                        record["exit_status_missing"] = True
                        record["status_error"] = self.redact(str(exc))
                        save(trial / "prime.json", state)
                        # This is a terminal failure of one job, not a transient
                        # connection loss. Preserve its partial work and let the
                        # other queued tasks proceed; never retry its solution here.
                        raise BackgroundExitStatusMissing(str(exc)) from exc
                    if not transient(exc):
                        raise
                    # A transient outage: retry with backoff for up to monitor_patience, then give the trial up.
                    outage = outage or time.monotonic()
                    if time.monotonic() - outage >= self.monitor_patience:
                        raise MonitoringInterrupted(f"Prime API unreachable for {time.monotonic() - outage:.0f} s while "
                                                    f"monitoring the {role}: {self.redact(str(exc))}") from exc
                    self.check_cancel()
                    await asyncio.sleep(min(MONITOR_BACKOFF_MAX_SEC, 2 ** attempt) if self.poll else 0)
                    attempt += 1
            state["heartbeat"] = now()
            for item in state["sandboxes"].values():
                if item.get("id") == sandbox:
                    item["last_seen_at"] = state["heartbeat"]  # for the cost of a sandbox whose delete fails
            save(trial / "prime.json", state)
            if status.completed:
                # Drain files larger than one polling chunk before collecting grades.
                while True:
                    before = sum(p.stat().st_size for p in Path(local).rglob("*") if p.is_file())
                    await self.sync(sandbox, remote, local)
                    after = sum(p.stat().st_size for p in Path(local).rglob("*") if p.is_file())
                    if before == after:
                        break
                record["finished_at"], record["exit_code"] = now(), status.exit_code
                save(trial / "prime.json", state)
                return status.exit_code
            await asyncio.sleep(self.poll)

    async def upload_pi_models(self, sandbox, adapter):
        """The adapter's pi models file (models newer than the kernel's pinned pi, e.g. openai/gpt-6-luna), written to
        <work-dir>/pi-models.json, readable by every user, before the kernel starts; nothing when none is needed."""
        from decorum_pier.agent import PI_MODELS_FILE, WORK_DIR
        text = adapter.pi_models_json()
        if text is None:
            return False
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "pi-models.json"
            local.write_text(text)
            await self.checked(sandbox, f"mkdir -p {WORK_DIR} && chmod 1777 {WORK_DIR}")
            await self.client.upload_file(sandbox, PI_MODELS_FILE, str(local))
            await self.checked(sandbox, f"chmod a+r {PI_MODELS_FILE}")
        return True

    async def render_prompts(self, trial, runtime_dir):
        """agent/decorum/prompts/: each agent's exact system prompt, rebuilt on the host by render_prompts.mjs (the
        job's .runtime kernel and version) and written only where it hashes to summary.json's system_prompt_sha256,
        with prompts/index.json. Run in the trial's cleanup, once its sandboxes are deleted: it reads only local files
        (the last sync of agent/decorum is done), so no sandbox bills while it runs. Capped at a minute
        (render_prompt_files). Best effort: never raised, never fails the trial (no summary.json: left alone)."""
        if not (trial / "agent/decorum/summary.json").exists():
            return
        try:
            from decorum_pier.agent import render_prompt_files
            await asyncio.to_thread(render_prompt_files, trial, runtime_dir / "version")
        except Exception as exc:
            print(f"run_prime: {trial.name}: prompts not rendered ({self.redact(str(exc), limit=200)})", file=sys.stderr)

    async def record_final_diff(self, trial, state, sandbox, adapter, kernel):
        """agent/final.diff and agent/final_diff.json, written in the sandbox by the adapter's own command (so the
        format is the local one) and downloaded. Best effort: a failure is recorded in prime.json, never raised."""
        from decorum_pier.agent import FINAL_DIFF, FINAL_DIFF_META
        base = state.get("base_sha") or ""
        if not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", base) or state.get("final_diff_saved"):
            return
        limit = 30 if kernel == "cancelled" else 100
        try:
            await self.checked(sandbox, adapter._final_diff_command(base, kernel, limit), timeout=limit + 20)
            # the meta last, so a meta always has its diff
            for remote, name in ((FINAL_DIFF, "final.diff"), (FINAL_DIFF_META, "final_diff.json")):
                await self.client.download_file(sandbox, remote, str(trial / "agent" / name))
            state["final_diff_saved"] = True
        except Exception as exc:
            state["final_diff_error"] = self.redact(str(exc))
        save(trial / "prime.json", state)

    async def record_evomas_files(self, trial, state, sandbox, adapter):
        """EVOMAS_FILES=1 (on with ADVERSARY=1): agent/decorum/evomas/'s per-agent outputs, which the live sync (.json,
        .jsonl, .txt, .log only) leaves behind: each agent's own patch (<name>.patch, the final patch included) and
        answer (<name>_answer.md); vote and peer review only. Off (the job's config.json has no evomas_files), it does
        nothing, as before the adversarial experiment. Best effort: a failure is recorded in prime.json
        (evomas_files_error), never raised."""
        if not self.evomas_files or getattr(adapter, "MODE", None) not in ("vote", "peer-review") \
                or state.get("evomas_files_saved") is not None:
            return
        try:
            listing = await self.checked(sandbox, f"ls -1 {OUT}/evomas 2>/dev/null || true", timeout=30)
            names = [n for n in listing.split() if re.fullmatch(r"[A-Za-z0-9_.-]+(\.patch|_answer\.md)", n)]
            target = trial / "agent" / "decorum" / "evomas"
            target.mkdir(parents=True, exist_ok=True)
            for name in names:
                await self.client.download_file(sandbox, f"{OUT}/evomas/{name}", str(target / name))
            state["evomas_files_saved"] = len(names)
            state.pop("evomas_files_error", None)
        except Exception as exc:
            state["evomas_files_error"] = self.redact(str(exc))
        save(trial / "prime.json", state)

    async def apply_patch(self, sandbox, patch):
        """`git apply --binary` of the saved patch in the clean verifier sandbox.

        The patch is `git add -A` of the agent's /app, so it also holds files the environment wrote there. A new
        file of the patch that the clean verifier already has is excluded only when nothing of the agent's is lost:
        its content is identical (the patch's blob id equals `git hash-object` of the verifier's file), or it is a
        runtime artifact (RUNTIME_ARTIFACTS: Redis's appendonlydir/, *.rdb, *.aof). Any other "already exists" path,
        e.g. an untracked file shipped in the image that the agent edited, and any other apply error fail the apply.
        Returns {"excluded": [...], "identical": [...], "allowlisted": [...]}."""
        remote = "/tmp/decorum-model.patch"
        r = await self.client.execute_command(sandbox, f"cd /app && git apply --binary --check {remote}",
                                              timeout=300, user="root")
        if not r.exit_code:
            await self.checked(sandbox, f"cd /app && git apply --binary {remote}")
            return {"excluded": [], "identical": [], "allowlisted": []}
        failure = RuntimeError(f"Remote command exited {r.exit_code}: {(r.stderr or '')[-1200:]}")
        new_files = patch_new_files(Path(patch).read_bytes())
        existing, other = [], []
        for line in (r.stderr or "").splitlines():
            m = re.fullmatch(r"error: (.+): already exists in working directory", line.strip())
            path = m and (git_header_path(f'"a/x" "b/{m[1][1:-1]}"') if m[1].startswith('"') else m[1])
            if path and path in new_files:
                existing.append(path)
            elif line.startswith(("error:", "fatal:")):
                other.append(line)
        if other or not existing:
            raise failure
        existing = sorted(set(existing))
        allowlisted = [p for p in existing if runtime_artifact(p)]
        rest = [p for p in existing if p not in allowlisted]
        identical = []
        if rest:
            ids = (await self.checked(sandbox, "cd /app && git hash-object -- " + " ".join(shlex.quote(p) for p in rest))).split()
            if len(ids) != len(rest):
                raise failure
            for path, blob in zip(rest, ids):
                want = new_files.get(path)
                if not want or not blob.startswith(want):
                    raise RuntimeError(f"{failure}; {path} is in the patch with other content than the clean "
                                       "environment's: it is not excluded, so the agent's change is never dropped")
                identical.append(path)
        excluded = sorted(identical + allowlisted)
        excludes = " ".join(shlex.quote("--exclude=" + re.sub(r"([*?\[\\])", r"\\\1", p)) for p in excluded)
        await self.checked(sandbox, f"cd /app && git apply --binary {excludes} {remote}")
        return {"excluded": excluded, "identical": identical, "allowlisted": allowlisted}

    async def apply_gold(self, sandbox):
        """An oracle trial's apply, as the task's own solution/solve.sh does it: `git apply --binary`, else
        `patch --fuzz=5 -p1` (checked with --dry-run first, so a failed attempt changes nothing; git apply is
        all-or-nothing). Returns the apply record with the method used."""
        remote = "/tmp/decorum-model.patch"
        r = await self.client.execute_command(sandbox, f"cd /app && git apply --binary {remote}", timeout=300, user="root")
        if not r.exit_code:
            return {"method": "git apply", "excluded": [], "identical": [], "allowlisted": []}
        fuzz = f"patch --batch --forward --fuzz=5 -p1 -i {remote}"
        p = await self.client.execute_command(sandbox, f"cd /app && {fuzz} --dry-run && {fuzz}", timeout=300, user="root")
        if p.exit_code:
            raise RuntimeError(f"the reference patch applies neither with git apply ({(r.stderr or '')[-600:]}) nor "
                               f"with patch --fuzz=5 ({((p.stdout or '') + (p.stderr or ''))[-600:]})")
        return {"method": "patch --fuzz=5", "excluded": [], "identical": [], "allowlisted": [],
                "git_apply_error": (r.stderr or "")[-600:]}

    async def run_verifier(self, folder, state, task, tc, image, patch, oracle=False):
        """The clean verifier of one patch: a fresh sandbox with the network open and no keys, the patch applied
        (apply_patch), the task's tests run; logs in <folder>/verifier, state in <folder>/prime.json. Returns the
        apply record."""
        resources = tc["environment"]
        sandbox = await self.sandbox(folder, state, "verifier", image, resources)
        if "verifier" not in state["jobs"]:
            await self.network(sandbox, ["*"])
            await self.client.upload_file(sandbox, "/tmp/decorum-model.patch", str(patch))
            # A solver may legitimately make no changes. Evaluate the
            # baseline in that case instead of failing git apply on an empty diff.
            applied = {"excluded": [], "identical": [], "allowlisted": []}
            if Path(patch).stat().st_size:
                applied = await (self.apply_gold(sandbox) if oracle else self.apply_patch(sandbox, patch))
            state["verifier_apply"] = applied
            save(folder / "prime.json", state)
            await self.upload_tree(sandbox, task / "tests", "/tests")
            await self.checked(sandbox, "mkdir -p /logs/verifier && chmod -R a+rX /tests")
        await self.run_background(folder, state, "verifier", sandbox,
            "bash /tests/test.sh > /logs/verifier/test-stdout.txt 2>&1", tc["verifier"]["timeout_sec"],
            "/logs/verifier", folder / "verifier")
        return state.get("verifier_apply") or {"excluded": []}

    def agent_of(self, trial, cfg, tc, runtime_dir):
        """The trial's adapter (its kernel from the job's snapshot) and the model keys its sandbox gets."""
        import decorum_pier
        from decorum_pier.agent import ADVERSARY_ACK, PROVIDERS
        ag = cfg["agent"]
        kw = dict(ag["kwargs"])
        if "rulebook" in kw:
            raise ValueError("Pre-phase-1 trial config (kwarg rulebook): the current kernel runs version folders")
        kw["wall_clock_sec"] = tc["agent"]["timeout_sec"] - 120
        if kw.get("adversary"):
            # EXPERIMENT ONLY: the trial's seed is <base>|<task id>|<job name> (adapter.adversary_seed)
            kw["adversary_job"] = self.cfg.get("job_name") or self.job.name
            # the job was made with ADVERSARY=1 and its acknowledgement checked (or before the acknowledgement
            # existed); a resume reads the job's settings, never the shell's ADVERSARY
            kw.setdefault("adversary_ack", ADVERSARY_ACK)
        class_name = ag["import_path"].split(":")[-1]
        if class_name not in AGENT_CLASSES.values():
            raise ValueError("Unsupported Prime agent class: " + class_name)
        adapter = getattr(decorum_pier, class_name)(logs_dir=trial / "agent", model_name=ag["model_name"], **kw)
        adapter.runtime_dir = runtime_dir / "kernel"
        model_env = {}
        if not kw.get("faux"):
            for model in adapter._models():
                for key in PROVIDERS[model.split("/")[0]][1]:
                    if not self.env.get(key):
                        raise ValueError(f"Missing credential: {key}")
                    model_env[key] = self.env[key]
        return adapter, model_env

    async def oracle_patch(self, trial, state, task):
        """An oracle trial's model.patch: the task's reference patch, copied from the job's task snapshot. No agent
        sandbox and no model call follow; the verifier grades it as it grades an agent's patch."""
        gold = task / GOLD_PATCH
        if not gold.is_file():
            raise RuntimeError(f"the task has no {GOLD_PATCH}")
        if not state.get("patch_saved"):
            shutil.copyfile(gold, trial / "model.patch")
            state["patch_sha256"] = hashlib.sha256((trial / "model.patch").read_bytes()).hexdigest()
            state["patch_saved"] = True
            state["oracle"] = True
            save(trial / "prime.json", state)

    def check_snapshot(self, runtime_dir):
        if package_hash(runtime_dir) != self.cfg["runtime_sha256"]:
            raise RuntimeError("Runtime snapshot changed; refusing to run different code")

    async def trial(self, trial):
        if (trial / "result.json").exists():
            state = read_json(trial / "prime.json")
            for role in ["agent", "verifier"]:
                await self.delete_retrying(trial, state, role)
            state.pop("cleanup_errors", None)
            save(trial / "prime.json", state)
            return  # graded and failed attempts are immutable, including on resume.
        import decorum_pier
        from decorum_pier.agent import KERNEL, OPT, PROVIDERS, stage_tree
        runtime_dir = self.job / ".runtime"
        state = read_json(trial / "prime.json")
        cfg = read_json(trial / "config.json")
        task = Path(cfg["task"]["path"])
        result = {"task_name": task.name, "config": cfg, "backend": "prime", "started_at": state.get("started_at") or now(),
                  "verifier_result": None, "exception_info": None}
        state["started_at"] = result["started_at"]
        interrupted = aborted = False
        adapter = None
        def phase(name):
            state["phase"] = name
            save(trial / "prime.json", state)
        def mark_aborted(cause=None):
            # The exception type a reader takes for a trial a stop signal cut short (it runs again elsewhere).
            result["exception_info"] = {"exception_type": "CancelledError",
                                        "exception_message": f"run_prime.py received {self.aborted or 'a cancellation'}; "
                                                             "the trial was cut short and its sandboxes deleted",
                                        **({"cause": cause} if cause else {})}
            state["aborted"] = {"signal": self.aborted, "at": now()}
            phase("aborted")
        oracle = cfg["agent"].get("import_path") == "oracle"
        if oracle:
            result["oracle"] = True
        try:
            self.check_cancel()
            if not oracle:
                self.check_snapshot(runtime_dir)
            if package_hash(task) != state["task_sha256"]:
                raise RuntimeError("Task snapshot changed; refusing to evaluate different inputs")
            tc = tomllib.loads((task / "task.toml").read_text())
            resources = tc["environment"]
            if oracle:
                await self.oracle_patch(trial, state, task)
            else:
                adapter, model_env = self.agent_of(trial, cfg, tc, runtime_dir)
            phase("preparing image")
            if state.get("image") and not direct_image(resources["docker_image"]):
                await self.pin(trial, state["image"])  # a resumed trial still needs its image
            image = state.get("image") or await self.image(resources["docker_image"], trial=trial, state=state)
            state["image"] = image
            if not state.get("patch_saved"):
                phase("provisioning")
                sandbox = await self.sandbox(trial, state, "agent", image, resources, model_env)
                if "agent" not in state["jobs"]:
                    phase("installing")
                    for index, step in enumerate(adapter.install_spec().steps):
                        await self.checked(sandbox, "bash -c " + shlex.quote(step.run), timeout=900,
                                           log=trial / "setup" / f"install-{index}.txt")
                    # The tree the adapter's setup uploads (kernel/, prompts/, version/), from the job's snapshot,
                    # plus the task's instruction (the adapter's run uploads it).
                    with tempfile.TemporaryDirectory() as tmp:
                        stage = Path(tmp)
                        stage_tree(stage, runtime_dir)
                        # What is uploaded is what was recorded, checked again just before the upload.
                        if package_hash(stage) != self.cfg["runtime_sha256"]:
                            raise RuntimeError("Staged runtime differs from the job's snapshot; refusing to upload it")
                        (stage / "instruction.md").write_text((task / "instruction.md").read_text())
                        await self.upload_tree(sandbox, stage, REMOTE)
                    # The adapter's setup check: main.ts rulebook check --version-dir (B-2).
                    await self.checked(sandbox, f"ln -sfn {OPT}/deps/node_modules {KERNEL}/node_modules && "
                        f"chmod -R a+rX {REMOTE} && mkdir -p {OUT} && " + adapter._check_command(),
                        log=trial / "setup" / "check.txt")
                    await self.upload_pi_models(sandbox, adapter)
                    state["base_sha"] = (await self.checked(sandbox, "cd /app && git rev-parse HEAD")).strip()
                    await self.network(sandbox, adapter.network_allowlist().domains)
                phase("running")
                # Prime wraps the supplied command in a POSIX subshell; an explicit bash runs the wrapper, whose
                # subshell writes its own pid and execs the kernel, so PID_FILE names the kernel process.
                command = shlex.join(["bash", "-c", kernel_wrapper(adapter._command())])
                rc = await self.run_background(trial, state, "agent", sandbox, command, tc["agent"]["timeout_sec"],
                    OUT, trial / "agent/decorum", env={"PI_OFFLINE": "1", "PI_TELEMETRY": "0"})
                result["agent_execution"] = {k: state["jobs"]["agent"][k] for k in ["started_at", "finished_at"]}
                await self.record_final_diff(trial, state, sandbox, adapter, "ok" if rc == 0 else "failed")
                await self.record_evomas_files(trial, state, sandbox, adapter)  # EXPERIMENT ONLY
                if rc:
                    raise RuntimeError(f"Decorum exited {rc}; see agent/decorum/stdout.txt")
                phase("capturing patch")
                await self.capture_patch(trial, state, sandbox)
            await self.delete_retrying(trial, state, "agent")
            async with self.grades:
                self.check_cancel()
                phase("verifying")
                applied = await self.run_verifier(trial, state, task, tc, image, trial / "model.patch", oracle=oracle)
                result["verifier_apply"] = applied
                result["verifier"] = {k: state["jobs"]["verifier"][k] for k in ["started_at", "finished_at"]}
                reward, counts = verified_reward(task, trial / "verifier")
                result["verifier_result"] = {"rewards": {"reward": reward}}
                save(trial / "verifier/reward.json", {"reward": reward, "graded_by": "prime-oracle" if oracle else "prime", **counts})
                phase("finished")
        except MonitoringInterrupted as exc:
            self.monitoring_interrupted = True
            if self.keep_on_interrupt:
                # PRIME_KEEP_ON_INTERRUPT=1: keep the sandboxes and write no result, so --resume reattaches.
                interrupted = True
                phase("monitoring interrupted")
            else:
                # Given up: an infrastructure failure of this trial. Its sandboxes are deleted below (retried), so
                # an outage never leaves a paid sandbox behind, and the job exits 2.
                result["exception_info"] = {"exception_type": "MonitoringInterrupted", "exception_message": self.redact(str(exc))}
                phase("failed")
        except asyncio.CancelledError:
            # A SIGTERM / SIGINT (abort): no patch capture, no verifier; the sandboxes go below, at once.
            aborted = True
            mark_aborted()
            raise
        except Exception as exc:
            # No task-level retry, and no conversion of missing output into a failed assertion.
            result["exception_info"] = {"exception_type": type(exc).__name__, "exception_message": self.redact(str(exc))}
            agent = state["sandboxes"].get("agent", {})
            try:
                if state.get("base_sha") and not state.get("patch_saved") and agent and not agent.get("deleted"):
                    try:
                        # Stop the kernel and give it up to 30 s to write its summary before the last sync.
                        await self.checked(agent["id"], f'if [ -f {PID_FILE} ]; then pid="$(cat {PID_FILE})"; '
                            f'kill -TERM "$pid" 2>/dev/null || true; for i in $(seq 1 30); do '
                            f'[ -f {OUT}/summary.json ] && break; kill -0 "$pid" 2>/dev/null || {{ sleep 1; break; }}; '
                            f'sleep 1; done; fi', timeout=60)
                        await self.sync(agent["id"], OUT, trial / "agent/decorum")
                        if adapter is not None:
                            await self.record_final_diff(trial, state, agent["id"], adapter,
                                                         "cancelled" if isinstance(exc, (Cancelled, TimeoutError)) else "failed")
                            await self.record_evomas_files(trial, state, agent["id"], adapter)  # EXPERIMENT ONLY
                        await self.capture_patch(trial, state, agent["id"])
                    except Exception as capture_error:
                        state["capture_error"] = self.redact(str(capture_error))
                phase("cancelled" if isinstance(exc, Cancelled) else "failed")
            except asyncio.CancelledError:
                # An abort during the failure handling is an abort: bounded deletes below, CancelledError recorded.
                aborted = True
                mark_aborted(cause=result["exception_info"])
                raise
        finally:
            late = None
            if not interrupted:
                try:
                    if aborted or self.aborted:
                        # Both roles at once, within the abort's one deadline (SIGKILL follows SIGTERM in seconds).
                        outcomes = await asyncio.gather(*(asyncio.wait_for(self.delete(trial, state, role, reason="abort"),
                                                                           self.left())
                                                          for role in ["agent", "verifier"]), return_exceptions=True)
                        for outcome in outcomes:
                            if isinstance(outcome, BaseException):
                                state.setdefault("cleanup_errors", []).append(self.redact(repr(outcome)))
                                save(trial / "prime.json", state)
                    else:
                        for role in ["agent", "verifier"]:
                            try:
                                await self.delete_retrying(trial, state, role)
                            except Exception as exc:
                                state.setdefault("cleanup_errors", []).append(self.redact(str(exc)))
                                save(trial / "prime.json", state)
                except asyncio.CancelledError as cancel:
                    # The abort landed during cleanup: the result is still written; the abort cleanup deletes what
                    # is left.
                    late = cancel
                if late is None and not (aborted or self.aborted):
                    # The sandboxes are gone (nothing bills while it runs): agent/decorum/prompts from local files.
                    try:
                        await self.render_prompts(trial, runtime_dir)
                    except asyncio.CancelledError as cancel:
                        late = cancel
                for role, field in [("agent", "agent_execution"), ("verifier", "verifier")]:
                    timing = state["jobs"].get(role, {})
                    if timing.get("finished_at"):
                        result[field] = {k: timing[k] for k in ["started_at", "finished_at"]}
                result["finished_at"] = now()
                save(trial / "result.json", result)
                if not self.aborted:  # on abort the pins expire with the process; never wait on build_lock then
                    await self.unpin([trial])  # its sandboxes are gone: the image may be evicted again
            if late is not None:
                raise late

    async def regrade_trial(self, trial):
        """Grade a finished trial again (--regrade): its saved model.patch on its task snapshot, in a fresh verifier
        sandbox with the same apply and verified_reward. Everything goes to <trial>/regrade/ (reward.json, the
        verifier logs, prime.json, regrade.json); the trial's result.json and verifier/ are never touched.

        The trial's regrade lock (<trial>/.regrade.lock) is taken before anything is written, so two regrades of one
        trial never share a record. A regrade/ left by an earlier failed regrade (no reward.json) is moved to
        <trial>/.regrade-old/<time>/ first, after a last delete of any sandbox it still lists, so no stale log offset
        or reward file is reused."""
        cfg = read_json(trial / "config.json")
        task = Path(cfg["task"]["path"])
        summary = {"trial": trial.name, "task": task.name, "started_at": now(), "reward": None, "exception_info": None}
        lock = (trial / ".regrade.lock").open("w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            summary["exception_info"] = {"exception_type": "RuntimeError",
                                         "exception_message": "another regrade of this trial is running"}
            return summary
        try:
            return await self._regrade_locked(trial, task, summary)
        finally:
            lock.close()

    async def _regrade_locked(self, trial, task, summary):
        out = trial / "regrade"
        if (out / "reward.json").exists():
            summary["exception_info"] = {"exception_type": "RuntimeError", "exception_message": "already regraded"}
            return summary
        if out.exists():
            old = read_json(out / "prime.json") or {}
            for role, item in (old.get("sandboxes") or {}).items():
                if item.get("id") and not item.get("deleted"):
                    try:
                        await self.delete_retrying(out, old, role)
                    except Exception as exc:
                        summary.setdefault("earlier_cleanup_errors", []).append(self.redact(repr(exc)))
            archive = trial / ".regrade-old" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            archive.parent.mkdir(exist_ok=True)
            out.rename(archive)
        out.mkdir()
        original = read_json(trial / "prime.json") or {}
        patch = trial / "model.patch"
        state = {"phase": "queued", "attempt_id": uuid.uuid4().hex, "started_at": summary["started_at"],
                 "sandboxes": {}, "jobs": {}, "task_sha256": original.get("task_sha256"),
                 "patch_sha256": hashlib.sha256(patch.read_bytes()).hexdigest()}
        summary["patch_sha256"] = state["patch_sha256"]
        save(out / "prime.json", state)
        aborted = False
        try:
            if package_hash(task) != original.get("task_sha256"):
                raise RuntimeError("Task snapshot changed; refusing to grade against different tests")
            tc = tomllib.loads((task / "task.toml").read_text())
            state["phase"] = "preparing image"
            image = await self.image(tc["environment"]["docker_image"], trial=out, state=state)
            state["image"] = image
            state["phase"] = "verifying"
            save(out / "prime.json", state)
            applied = await self.run_verifier(out, state, task, tc, image, patch)
            reward, counts = verified_reward(task, out / "verifier")
            save(out / "reward.json", {"reward": reward, "graded_by": "prime-regrade", **counts,
                                       "verifier_apply": applied, "regraded_at": now()})
            summary.update(reward=reward, verifier_apply=applied)
            state["phase"] = "finished"
        except asyncio.CancelledError:
            aborted = True
            summary["exception_info"] = {"exception_type": "CancelledError",
                                         "exception_message": f"run_prime.py received {self.aborted or 'a cancellation'}"}
            state["phase"] = "aborted"
            raise
        except Exception as exc:
            summary["exception_info"] = {"exception_type": type(exc).__name__, "exception_message": self.redact(str(exc))}
            state["phase"] = "failed"
        finally:
            try:
                if aborted or self.aborted:
                    await asyncio.wait_for(self.delete(out, state, "verifier", reason="abort"), self.left())
                else:
                    await self.delete_retrying(out, state, "verifier")
            except (Exception, asyncio.CancelledError) as exc:
                state.setdefault("cleanup_errors", []).append(self.redact(repr(exc)))
            save(out / "prime.json", state)
            summary["finished_at"] = now()
            save(out / "regrade.json", summary)
            if not self.aborted:
                await self.unpin([out])
        return summary

    async def regrade(self, trials):
        """--regrade of some trials of this job, all at once. Returns 0 when every regrade produced a reward, 2
        otherwise (ABORT_EXIT after a SIGTERM / SIGINT, every regrade sandbox deleted first)."""
        self.worker_tasks = [asyncio.create_task(self.regrade_trial(t)) for t in trials]
        if self.aborted:
            for task in self.worker_tasks:
                task.cancel()
        keeper = self.pin_keeper_task = asyncio.create_task(self.pin_keeper())
        try:
            outcomes = await asyncio.gather(*self.worker_tasks, return_exceptions=True)
        finally:
            keeper.cancel()
            await asyncio.gather(keeper, return_exceptions=True)
            await self.unpin()
            await self.end_admission()
        if self.aborted:
            record = await self.abort_cleanup()
            print(f"aborted by {self.aborted}: {sum(record['sandboxes'].values())} of {len(record['sandboxes'])} "
                  "sandbox(es) of this job deleted", file=sys.stderr, flush=True)
            return ABORT_EXIT
        code = 0
        for trial, outcome in zip(trials, outcomes):
            if isinstance(outcome, BaseException) or outcome.get("reward") is None:
                info = outcome if isinstance(outcome, BaseException) else outcome.get("exception_info")
                print(f"regrade failed: {trial}: {info}", flush=True)
                code = FAIL_EXIT
            else:
                excluded = outcome.get("verifier_apply", {}).get("excluded") or []
                print(f"regraded: {trial}: reward {outcome['reward']}"
                      + (f" (excluded from the patch: {', '.join(excluded)})" if excluded else ""), flush=True)
        return code

    def redact(self, text, *, limit=3000):
        for key, value in self.env.items():
            if value and (key.endswith("_KEY") or key.endswith("_TOKEN")):
                text = text.replace(value, "[redacted]")
        return text if limit is None else text[:limit]

    def abort(self, reason="SIGTERM"):
        """A SIGTERM / SIGINT: cancel every running trial; run() then deletes every sandbox this coordinator started.
        The whole cleanup has one deadline (ABORT_DEADLINE_SEC); the listing of the job's labelled sandboxes starts at
        once, alongside the trials' own deletes. A second signal changes nothing (the cleanup is under way)."""
        if self.aborted:
            return
        self.aborted = reason
        self.abort_deadline = time.monotonic() + ABORT_DEADLINE_SEC
        self.cancelled = True
        if self.job_label():
            self.abort_listing = asyncio.ensure_future(self.client.list(
                team_id=self.cfg["prime"].get("team_id"), labels=[self.job_label()], exclude_terminated=True, per_page=100))
        for task in self.worker_tasks:
            task.cancel()
        self.stop_admission()
        keeper = getattr(self, "pin_keeper_task", None)
        if keeper is not None:  # its refresh can hold build_lock for up to 30 s; the abort cleanup must not wait on it
            keeper.cancel()

    def started_sandboxes(self):
        """(folder, prime.json state) of every started trial and of every regrade."""
        paths = sorted(self.job.glob("*/prime.json")) + sorted(self.job.glob("*/regrade/prime.json"))
        return [(p.parent, read_json(p) or {}) for p in paths]

    async def abort_cleanup(self):
        """After an abort, within its deadline: wait for creates in flight (their ids get recorded), then delete every
        sandbox a prime.json still lists as live (a cleanup the cancellation cut short); alongside, delete every live
        sandbox carrying this job's own label that no prime.json knows. Returns the job's abort record."""
        record = {"signal": self.aborted, "at": now(), "deleted": [], "strays": [], "errors": []}
        async def recorded():
            pending = [t for t in self.pending_creates if not t.done()]
            if pending:
                await asyncio.wait(pending, timeout=self.left())
            async def one(trial, state, role):
                await asyncio.wait_for(self.delete(trial, state, role, reason="abort"), self.left())
                record["deleted"].append(state["sandboxes"][role]["id"])
            live = [(t, st, role) for t, st in self.started_sandboxes()
                    for role, item in (st.get("sandboxes") or {}).items() if item.get("id") and not item.get("deleted")]
            return await asyncio.gather(*(one(*x) for x in live), return_exceptions=True)
        async def strays():
            if self.abort_listing is None:
                return []
            fleet = await asyncio.wait_for(asyncio.shield(self.abort_listing), self.left())
            label = self.job_label()
            pending = [t for t in self.pending_creates if not t.done()]
            if pending:  # a create in flight may be the sandbox listed: let it record itself first
                await asyncio.wait(pending, timeout=self.left())
            known = {item.get("id") for _, st in self.started_sandboxes() for item in (st.get("sandboxes") or {}).values()}
            ids = [sb.id for sb in getattr(fleet, "sandboxes", []) or []
                   if label in (getattr(sb, "labels", None) or []) and sb.id not in known]
            async def one(sandbox_id):
                try:
                    await asyncio.wait_for(self.client.delete(sandbox_id), self.left())
                except Exception as exc:
                    if not gone(exc):
                        raise
                record["deleted"].append(sandbox_id)
                record["strays"].append({"id": sandbox_id, "seen_at": record["at"], "deleted_at": now()})
            return await asyncio.gather(*(one(i) for i in ids), return_exceptions=True)
        outcomes = await asyncio.gather(recorded(), strays(), return_exceptions=True)
        flat = []
        for o in outcomes:
            flat += o if isinstance(o, list) else [o]
        record["errors"] = [self.redact(repr(o)) for o in flat if isinstance(o, BaseException)]
        # Every sandbox this job ever started, and whether it is gone.
        record["sandboxes"] = {item["id"]: bool(item.get("deleted")) for _, st in self.started_sandboxes()
                               for item in (st.get("sandboxes") or {}).values() if item.get("id")}
        record["sandboxes"].update({x["id"]: True for x in record["strays"]})
        await self.drop_reservations(timeout=min(1.0, self.left()))
        return record

    def stop_requested(self):
        return (self.job / STOP_FILE).is_file()

    async def settle(self):
        """cli.md 7.5: a start after the first CONCURRENCY ones waits until STOP_SETTLE_SEC have passed since the last
        trial of the job finished, so a caller polling the job folder can stop the next start."""
        while self.last_finished is not None:
            left = self.stop_settle - (time.monotonic() - self.last_finished)
            if left <= 0:
                return
            await asyncio.sleep(min(left, 1))

    def stopped_tasks(self, pending):
        """The stop file kept these trials from starting: their folders (only config.json and prime.json, nothing
        started) leave the job's trial folders for <job>/.not-started/, so a reader finds no trial folder for them."""
        names = []
        while not pending.empty():
            t = pending.get_nowait()
            state = read_json(t / "prime.json") or {}
            if (t / "result.json").exists() or state.get("sandboxes") or state.get("jobs") or state.get("phase") != "queued":
                continue
            task = Path(((read_json(t / "config.json") or {}).get("task") or {}).get("path", t.name)).name
            target = self.job / ".not-started" / t.name
            target.parent.mkdir(exist_ok=True)
            t.rename(target)
            names.append(task)
        return names

    def usage(self, aborts=()):
        """Sandbox time per role, for the owner's Prime cost estimate (each trial's prime.json has the details). A
        sandbox whose delete failed counts until it was last known alive; strays an abort found count by number."""
        totals = {}
        for _, st in self.started_sandboxes():
            for role, item in (st.get("sandboxes") or {}).items():
                row = totals.setdefault(role, {"sandboxes": 0, "undeleted": 0, "seconds": 0.0, "cpu_core_seconds": 0.0,
                                               "memory_gb_seconds": 0.0, "disk_gb_seconds": 0.0})
                if item.get("deleted"):
                    sec = item.get("seconds") or 0
                else:
                    row["undeleted"] += 1
                    sec = seconds(item.get("create_requested_at"),
                                  item.get("last_seen_at") or item.get("ready_at") or item.get("created_at")) or 0
                res = item.get("resources") or {}
                row["sandboxes"] += 1
                row["seconds"] += sec
                row["cpu_core_seconds"] += sec * (res.get("cpu_cores") or 0)
                row["memory_gb_seconds"] += sec * (res.get("memory_gb") or 0)
                row["disk_gb_seconds"] += sec * (res.get("disk_size_gb") or 0)
        strays = [x for a in aborts for x in a.get("strays", [])]
        if strays:
            totals["stray"] = {"sandboxes": len(strays), "seconds": None}
        return {role: {k: round(v, 3) if isinstance(v, float) else v for k, v in row.items()} for role, row in totals.items()}

    async def run(self):
        """Run the job's trials. Returns the exit code: 0 finished, STOP_EXIT when the stop file kept a task from
        starting, ABORT_EXIT after a SIGTERM / SIGINT, FAIL_EXIT when a trial was given up on an API outage."""
        # A process lock prevents two coordinators resuming the same run concurrently.
        with (self.job / "coordinator.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            heartbeat_path = self.job / "coordinator.json"
            run_started = now()
            def heartbeat(exited=False):
                save(heartbeat_path, {"pid": os.getpid(), "heartbeat": now(), "started_at": run_started,
                                      "exited_at": now() if exited else None, "aborted": self.aborted})
            async def keep_alive():
                while True:
                    await asyncio.sleep(max(self.poll, 0.1))
                    heartbeat()
            heartbeat()
            monitor = asyncio.create_task(keep_alive())
            keeper = self.pin_keeper_task = asyncio.create_task(self.pin_keeper())
            code = 0
            abort_record = None
            try:
                pending = asyncio.Queue()
                # Started trials first (a resume continues them in place), then the queued ones in order.
                trials = sorted(p.parent for p in self.job.glob("*/config.json"))
                trials += sorted(p.parent for p in (self.job / QUEUED_DIR).glob("*/config.json"))
                for t in trials:
                    pending.put_nowait(t)
                concurrency = self.cfg["n_concurrent_trials"]
                starts = 0
                async def worker():
                    nonlocal starts
                    while not pending.empty() and not self.monitoring_interrupted and not self.aborted:
                        if starts >= concurrency:
                            await self.settle()
                        if self.stop_requested():
                            break
                        try:
                            t = pending.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                        fresh = not (t / "result.json").exists()
                        if fresh:
                            starts += 1
                        if t.parent.name == QUEUED_DIR:
                            # The trial folder appears in the job when its trial starts (cli.md 7.5).
                            placed = self.job / t.name
                            t.rename(placed)
                            t = placed
                        await self.trial(t)
                        if fresh:
                            self.last_finished = time.monotonic()
                self.worker_tasks = [asyncio.create_task(worker()) for _ in range(min(concurrency, len(trials)))]
                if self.aborted:  # a signal before the workers existed
                    for task in self.worker_tasks:
                        task.cancel()
                outcomes = await asyncio.gather(*self.worker_tasks, return_exceptions=True)
                if self.aborted:
                    abort_record = await self.abort_cleanup()
                    code = ABORT_EXIT
                else:
                    failure = next((o for o in outcomes if isinstance(o, BaseException)), None)
                    if failure is not None:
                        raise failure
                    if self.stop_requested() and not pending.empty():
                        self.not_started = self.stopped_tasks(pending)
                        if self.not_started:
                            code = STOP_EXIT
                    if self.monitoring_interrupted:
                        code = FAIL_EXIT
                        print("run_prime: the Prime API stayed unreachable; the trials it cut short are recorded "
                              "(MonitoringInterrupted) and no further trial was started", file=sys.stderr, flush=True)
                trials = sorted(p.parent for p in self.job.glob("*/config.json"))
                r = read_json(self.job / "result.json")
                queued = len(list((self.job / QUEUED_DIR).glob("*/config.json")))
                unfinished = sum(not (t / "result.json").exists() for t in trials)
                r["finished_at"] = None if unfinished or queued else now()
                r["stats"] = {"n_pending_trials": queued, "n_running_trials": unfinished,
                              "n_cancelled_trials": sum((read_json(t / "prime.json") or {}).get("phase") in ("cancelled", "aborted") for t in trials),
                              "n_not_started_trials": len(self.not_started)}
                if self.not_started:
                    r["not_started"] = self.not_started
                if abort_record:
                    r.setdefault("aborts", []).append(abort_record)
                r.setdefault("wall_clock", []).append({"started_at": run_started, "finished_at": now(), "exit_code": code})
                r["sandbox_usage"] = self.usage(r.get("aborts", []))
                save(self.job / "result.json", r)
                if self.not_started:
                    print(f"stopped: {len(self.not_started)} task(s) not started: {','.join(self.not_started)}", flush=True)
                if abort_record:
                    n_gone = sum(abort_record["sandboxes"].values())
                    print(f"aborted by {self.aborted}: {n_gone} of {len(abort_record['sandboxes'])} sandbox(es) of this job "
                          f"deleted" + (f"; errors: {abort_record['errors']}" if abort_record["errors"] else ""),
                          file=sys.stderr, flush=True)
                return code
            finally:
                monitor.cancel()
                keeper.cancel()
                await asyncio.gather(monitor, keeper, return_exceptions=True)
                if not (self.monitoring_interrupted and self.keep_on_interrupt):
                    await self.unpin()  # a kept sandbox keeps its pin until this process is gone
                await self.end_admission()
                heartbeat(exited=True)


def recover_unstarted_image_quota(job):
    """Explicit recovery of image-admission failures with no solution ever started.

    All graded results and every task with an agent job, sandbox, patch or trace
    remain immutable. Preserve the full original error before requeueing.
    """
    job = Path(job)
    recovered = []
    with (job / "coordinator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for result_path in job.glob("*/result.json"):
            trial = result_path.parent
            result = read_json(result_path) or {}
            state = read_json(trial / "prime.json") or {}
            message = (result.get("exception_info") or {}).get("exception_message", "")
            if "Image limit exceeded" not in message or result.get("verifier_result") is not None:
                continue
            if state.get("jobs") or state.get("sandboxes") or state.get("base_sha") or (trial / "model.patch").exists() or any((trial / "agent").rglob("*.jsonl")):
                continue
            archive = trial / "infrastructure-errors" / (uuid.uuid4().hex + ".json")
            save(archive, {"recovered_at": now(), "reason": "image quota admission failed before any agent attempt", "result": result, "prime_state": state})
            state.setdefault("infrastructure_recoveries", []).append({"at": now(), "archive": str(archive.relative_to(trial))})
            state.update(phase="queued", started_at=None)
            save(trial / "prime.json", state)
            result_path.unlink()
            (job / QUEUED_DIR).mkdir(exist_ok=True)
            trial.rename(job / QUEUED_DIR / trial.name)  # back out of view until it starts again
            recovered.append(trial.name)
    return recovered


def verified_reward(task, verifier):
    config = json.loads((task / "tests/config.json").read_text())
    groups = {}
    for k in ["fail_to_pass", "pass_to_pass"]:
        v = config[k]
        groups[k] = set(ast.literal_eval(v) if isinstance(v, str) else v)
    required = groups["fail_to_pass"] | groups["pass_to_pass"]
    output = json.loads((verifier / "output.json").read_text())
    tests = output["tests"]
    if not required:
        raise RuntimeError("Verifier produced no usable test results; no solution grade assigned")
    if not tests:
        # The task's own grader (tests/test.sh) ran to its verdict, wrote reward 0 and printed "RESULT: FAILED" with
        # every required test missing: the solution broke the build or the test run. That is a graded failure, as in
        # Scale's swe_bench_pro_eval.py (resolved only if all required tests PASSED). Anything short of that verdict
        # (no reward file, no RESULT line) is still an infrastructure fault.
        stdout = verifier / "test-stdout.txt"
        reward_file = verifier / "reward.txt"
        text = stdout.read_text(errors="replace") if stdout.is_file() else ""
        if reward_file.is_file() and reward_file.read_text().strip() in ("0", "0.0") and "RESULT: FAILED" in text:
            return 0.0, {"f2p_total": len(groups["fail_to_pass"]), "f2p_passed": 0,
                         "p2p_total": len(groups["pass_to_pass"]), "p2p_passed": 0, "no_test_results": True}
        raise RuntimeError("Verifier produced no usable test results; no solution grade assigned")
    passed = {t["name"] for t in tests if t["status"] == "PASSED"}
    failed = {t["name"] for t in tests if t["status"] != "PASSED"}
    reward = float((verifier / "reward.txt").read_text().strip())
    expected = float(required <= passed and not required.intersection(failed))
    if reward not in (0, 1) or reward != expected:
        raise RuntimeError("Verifier reward disagrees with its required test evidence")
    return reward, {"f2p_total": len(groups["fail_to_pass"]), "f2p_passed": len(groups["fail_to_pass"] & passed),
                    "p2p_total": len(groups["pass_to_pass"]), "p2p_passed": len(groups["pass_to_pass"] & passed)}


def regrade_targets(paths):
    """The trials --regrade names, checked: a trial folder of a Prime job, finished (result.json), with its saved
    model.patch and task snapshot, and not regraded yet. Returns [(job, trial)]."""
    out = []
    for raw in paths:
        trial = Path(raw).resolve()
        job = trial.parent
        cfg = read_json(trial / "config.json") or {}
        if (read_json(job / "config.json") or {}).get("backend") != "prime" or not (cfg.get("task") or {}).get("path"):
            raise ValueError(f"{trial} is not a trial folder of a Prime job")
        if not (trial / "result.json").exists():
            raise ValueError(f"{trial} has not finished (no result.json); resume its job instead")
        if not (trial / "model.patch").is_file():
            raise ValueError(f"{trial} has no saved model.patch: there is nothing to grade")
        if not (Path(cfg["task"]["path"]) / "task.toml").is_file():
            raise ValueError(f"{trial}: its task snapshot {cfg['task']['path']} is missing")
        if (trial / "regrade" / "reward.json").exists():
            raise ValueError(f"{trial} is already regraded ({trial / 'regrade/reward.json'}); move regrade/ away to grade it again")
        if any(t == trial for _, t in out):
            raise ValueError(f"{trial} is named twice")
        out.append((job, trial))
    if not out:
        raise ValueError("--regrade needs at least one trial folder")
    return out


def dry_run_regrade(targets):
    """DRY_RUN=1 with --regrade: what would be graded again; no Prime call."""
    for job, trial in targets:
        result = read_json(trial / "result.json") or {}
        print("regrade: " + json.dumps({"job": str(job), "trial": trial.name,
                                        "task": Path(read_json(trial / "config.json")["task"]["path"]).name,
                                        "patch_bytes": (trial / "model.patch").stat().st_size,
                                        "original_reward": ((result.get("verifier_result") or {}).get("rewards") or {}).get("reward"),
                                        "original_exception": (result.get("exception_info") or {}).get("exception_type")}),
              flush=True)
    return 0


async def regrade_async(targets, e, *, poll=POLL):
    code = 0
    async with prime_clients(e) as (client, images):
        loop = asyncio.get_running_loop()
        for job in dict.fromkeys(j for j, _ in targets):
            coordinator = Coordinator(job, client, images, e, poll=poll)
            for sig in [signal.SIGINT, signal.SIGTERM]:
                loop.add_signal_handler(sig, coordinator.abort, sig.name)
            try:
                code = max(code, await coordinator.regrade([t for j, t in targets if j == job]))
            finally:
                for sig in [signal.SIGINT, signal.SIGTERM]:
                    loop.remove_signal_handler(sig)
            if coordinator.aborted:
                return ABORT_EXIT
    return code


@asynccontextmanager
async def prime_clients(e):
    """The Prime SDK clients (sandboxes, images). Tests replace this; nothing else in this file talks to Prime."""
    from prime_sandboxes import AsyncSandboxClient, AsyncImageClient, AsyncAPIClient
    api = AsyncAPIClient(api_key=e["PRIME_API_KEY"])
    try:
        async with AsyncSandboxClient(api_key=e["PRIME_API_KEY"]) as client:
            yield client, AsyncImageClient(api)
    finally:
        await api.aclose()


async def main_async(job, e, *, poll=POLL):
    async with prime_clients(e) as (client, images):
        coordinator = Coordinator(job, client, images, e, poll=poll)
        loop = asyncio.get_running_loop()
        for sig in [signal.SIGINT, signal.SIGTERM]:
            loop.add_signal_handler(sig, coordinator.abort, sig.name)
        try:
            return await coordinator.run()
        finally:
            for sig in [signal.SIGINT, signal.SIGTERM]:
                loop.remove_signal_handler(sig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--oracle", action="store_true",
                        help="grade each task's reference patch (solution/gold_patch.diff) instead of running an agent")
    parser.add_argument("--regrade", type=Path, nargs="+", metavar="TRIAL",
                        help="grade these finished trials again from their saved model.patch, into <trial>/regrade/")
    parser.add_argument("--recover-unstarted-images", action="store_true", help="Explicitly requeue only image-quota failures that never started an agent; requires --resume")
    args = parser.parse_args(argv)
    if args.recover_unstarted_images and not args.resume:
        parser.error("--recover-unstarted-images requires --resume")
    e = settings()
    if args.regrade:
        if args.resume:
            parser.error("--regrade and --resume do not go together")
        targets = regrade_targets(args.regrade)
        if e.get("DRY_RUN"):
            return dry_run_regrade(targets)
        if not e.get("PRIME_API_KEY"):
            raise ValueError("PRIME_API_KEY is not configured")
        asyncio.run(preflight(e))
        return asyncio.run(regrade_async(targets, e))
    if args.oracle and (args.resume or args.regrade):
        parser.error("--oracle starts a new job: --resume an oracle job without it")
    if e.get("DRY_RUN"):
        return dry_run_resume(args.resume) if args.resume else dry_run(e, oracle=args.oracle)
    if not e.get("PRIME_API_KEY"):
        raise ValueError("PRIME_API_KEY is not configured")
    if args.resume:
        check_resumable(args.resume)
    else:
        prepare(e, oracle=args.oracle)  # every local check before the network
    asyncio.run(preflight(e))
    job = args.resume.resolve() if args.resume else create_plan(e, oracle=args.oracle)
    print(f"job: {job}", flush=True)
    if args.recover_unstarted_images:
        print("Recovered pre-agent image admission failures: " + json.dumps(recover_unstarted_image_quota(job)), flush=True)
    print(f"Prime run: {job}; resume with {sys.executable} {__file__} --resume {job}", flush=True)
    return asyncio.run(main_async(job, e))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Prime runner: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
