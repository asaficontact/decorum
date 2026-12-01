#!/usr/bin/env python3
"""A stand-in launcher for the E5 tests: free, no Docker, no Pier, no Prime.

Installed into a stub tree (`e5_support.stub_tree`) as `base_forum/scripts/run_baseline.sh` and as
`base_forum/scripts/run_prime.py`, it honours the six settings of contracts/cli.md 7.2 and `--resume <job>` of 7.4:
it prints `job: <path>`, refuses an existing job folder, and writes one trial folder per task (a copy of a contract
fixture trial whose summary names the tree's hashes, as a real trial would). Test knobs (environment):

    STUB_CALLS   a file: one JSON line per invocation (script name, argv, the launcher settings it received and any
                 of BACKEND, TASKS, N_TASKS, RULEBOOK, PRIME_RESUME that reached it)
    STUB_DELAY   seconds to wait before each trial (default 0)
    STUB_PIDS    a file: the pid of every process this launcher starts (itself and one sleeping child)
    STUB_SKIP    comma-separated task ids for which no trial folder is written (a launcher that loses trials)
    STUB_SANDBOX comma-separated task ids written as `trial-no-summary/` (a failure outside the kernel)
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

TREE = Path(__file__).resolve().parents[2]
EVOLVER = TREE / "decorum" / "evolver"
FIXTURES = EVOLVER / "contracts" / "fixtures"
SETTINGS = ("VERSION", "DATASET", "TASK_IDS", "CONCURRENCY", "RULE_MODE", "JOBS_DIR", "JOB_NAME", "MODE", "DRY_RUN")

sys.path.insert(0, str(EVOLVER))
from loop import hashes  # noqa: E402


def env_list(name: str) -> set[str]:
    return {x for x in os.environ.get(name, "").split(",") if x}


def rule_mode_of(entries: str, version_dir: str) -> tuple[str, dict]:
    """What the kernel records for RULE_MODE (cli.md 5.2), so the trial names the rule mode it ran under."""
    given = entries.split()
    keys = sorted(p.name[:-3] for p in Path(version_dir, "rules").glob("*.ts") if not p.name.endswith(".test.ts"))
    if "all=describe_only" in given:
        return "describe_only", {k: "describe_only" for k in keys}
    per_rule = {e.split("=")[0]: "describe_only" for e in given if not e.startswith("all=")}
    return ("per_rule", per_rule) if per_rule else ("enforce", {})


def write_trial(job: Path, task: str, version_dir: str, rule_mode: str) -> None:
    source = "trial-no-summary" if task in env_list("STUB_SANDBOX") else "trial-decisions"
    trial = job / f".{task[:20]}.tmp"
    shutil.copytree(FIXTURES / source, trial)
    for name in ("config.json", "result.json"):
        data = json.loads((trial / name).read_text())
        cfg = data if name == "config.json" else data["config"]
        cfg["task"]["path"] = f"/stub/tasks/{task}"
        if name == "result.json":
            data["task_name"] = task
        (trial / name).write_text(json.dumps(data))
    summary = trial / "agent" / "decorum" / "summary.json"
    if summary.exists():
        s = json.loads(summary.read_text())
        s["version"]["sha256"] = hashes.hash_version(version_dir)
        s["kernel"]["sha256"] = hashes.hash_kernel(TREE / "decorum")
        s["rule_mode"], s["rule_modes"] = rule_mode_of(rule_mode, version_dir)
        summary.write_text(json.dumps(s))
    trial.rename(job / f"{task[:20]}__{os.urandom(4).hex()[:7]}")


def main(argv: list[str]) -> int:
    settings = {k: os.environ[k] for k in SETTINGS if k in os.environ}
    if os.environ.get("STUB_CALLS"):
        with open(os.environ["STUB_CALLS"], "a") as f:
            leaked = {k: os.environ[k] for k in ("BACKEND", "TASKS", "N_TASKS", "RULEBOOK", "PRIME_RESUME")
                      if k in os.environ}
            f.write(json.dumps({"script": Path(__file__).name, "argv": argv, "settings": settings,
                                "leaked": leaked}) + "\n")
    if argv[:1] == ["--resume"]:
        job = Path(argv[1])
        if settings.get("DRY_RUN"):
            print(f"plan: resume {job}", flush=True)
            return 0
        record = json.loads((job / "config.json").read_text())
        tasks, version_dir, rule_mode = record["stub_tasks"], record["stub_version"], record["stub_rule_mode"]
        done = {json.loads((p / "config.json").read_text())["task"]["path"].rsplit("/", 1)[1]
                for p in job.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "result.json").exists()}
        for p in job.iterdir():  # a trial that was in progress is started again
            if p.is_dir() and not p.name.startswith(".") and not (p / "result.json").exists():
                shutil.rmtree(p)
        todo = [t for t in tasks if t not in done]
    else:
        job = Path(settings["JOBS_DIR"]) / settings["JOB_NAME"]
        version_dir, rule_mode = settings["VERSION"], settings.get("RULE_MODE", "")
        dataset = json.loads(Path(settings["DATASET"]).read_text())
        todo = settings["TASK_IDS"].split(",") if settings.get("TASK_IDS") else dataset["tasks"]
        print(f"job: {job}", flush=True)
        if settings.get("DRY_RUN"):
            print("plan: " + json.dumps({"tasks": todo, "job": str(job)}), flush=True)
            return 0
        if job.exists():
            print(f"stub launcher: {job} exists", file=sys.stderr)
            return 2
        job.mkdir(parents=True)
        (job / "config.json").write_text(json.dumps({"stub_tasks": todo, "stub_version": version_dir,
                                                     "stub_rule_mode": rule_mode}))
    child = subprocess.Popen(["sleep", "300"])  # a grandchild of evaluate.sh, as Pier and Docker would be
    if os.environ.get("STUB_PIDS"):
        with open(os.environ["STUB_PIDS"], "a") as f:
            f.write(f"{os.getpid()}\n{child.pid}\n")
    try:
        for task in todo:
            time.sleep(float(os.environ.get("STUB_DELAY", "0")))
            if task not in env_list("STUB_SKIP"):
                write_trial(job, task, version_dir, rule_mode)
    finally:
        child.kill()
        child.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
