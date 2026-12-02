#!/usr/bin/env python3
"""A stand-in launcher for the E5 tests: free, no Docker, no Pier, no Prime.

Installed into a stub tree (`e5_support.stub_tree`) as `base_forum/scripts/run_baseline.sh` and as
`base_forum/scripts/run_prime.py`, it honours the six settings of contracts/cli.md 7.2 and `--resume <job>` of 7.4:
it prints `job: <path>`, refuses an existing job folder, and writes one trial folder per task (a copy of a contract
fixture trial whose summary names the tree's hashes, as a real trial would; with the setting MODE=lead the lead
fixture trial `loop/tests/fixtures/trial-lead`, as the kernel's lead mode writes it). Test knobs (environment):

    STUB_CALLS   a file: one JSON line per invocation (script name, argv, the launcher settings it received and any
                 of BACKEND, TASKS, N_TASKS, RULEBOOK, PRIME_RESUME that reached it)
    STUB_DELAY   seconds to wait before each trial (default 0)
    STUB_PIDS    a file: the pid of every process this launcher starts (itself and one sleeping child)
    STUB_SKIP    comma-separated task ids for which no trial folder is written (a launcher that loses trials)
    STUB_SANDBOX comma-separated task ids written as `trial-no-summary/` (a failure outside the kernel)

By default the trials run one after another and each trial folder appears whole when its trial ends. With
STUB_TRIAL_SEC the stub runs trials as Pier does under phase 1's launcher (cli.md 7.4, 7.5): CONCURRENCY at once,
each trial folder made at the trial's start (its config.json) and finished at its end (result.json written last),
and it honours the stop file `<job>/STOP` of cli.md 7.5:

    STUB_TRIAL_SEC   seconds a trial runs (this mode's switch)
    STUB_TASK_SEC    per-task seconds overriding it, `<task id>:<seconds>,...`
    STUB_STOP_WAIT   seconds a start after the first CONCURRENCY ones waits after the last trial end before it checks
                     the stop file (cli.md 7.5: 10; default 10)
    STUB_IGNORE_STOP any value: never look at the stop file and start a trial as soon as a slot is free (a launcher
                     before phase1-m3)
    STUB_HANG        any value: after the last trial do not exit (a launcher that never ends by itself)
    STUB_CANCEL      any value: on SIGTERM, SIGINT or SIGHUP write the result.json of every running trial as Pier
                     does when a signal ends it (`exception_info.exception_type` CancelledError, a traceback ending
                     in KeyboardInterrupt, no verifier result), then exit
    STUB_CANCEL_COST the `agent_result.cost_usd` of such a result.json (default null)
    STUB_RETRY_SEC   seconds a trial runs in a retry job (`-retry-` in the job name), overriding the others
    STUB_KERNEL_OUTPUT any value: a trial writes `agent/decorum/stdout.txt` at its start, as the adapter does once
                     the kernel runs (so a trial cut short shows it was running)
    STUB_EVENTS      a file: one line per event, `start <task>`, `end <task>`, `stopped <ids>`, `exit <code>`,
                     `signal <name>` (a signal the stub received: it then exits as before)
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

TREE = Path(__file__).resolve().parents[2]
EVOLVER = TREE / "decorum" / "evolver_prompt"  # the clone's code; the contracts are the rules Evolver's (shared)
FIXTURES = TREE / "decorum" / "evolver" / "contracts" / "fixtures"
TRIAL_LEAD = EVOLVER / "loop" / "tests" / "fixtures" / "trial-lead"  # a lead-mode trial (summary `mode: lead`)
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


def lead_mode() -> bool:
    return os.environ.get("MODE") == "lead"


def trial_source() -> Path:
    """The fixture trial a finished trial is copied from: the lead fixture under MODE=lead, else trial-decisions."""
    return TRIAL_LEAD if lead_mode() else FIXTURES / "trial-decisions"


def build_trial(job: Path, task: str, version_dir: str, rule_mode: str) -> Path:
    """A whole trial folder for `task` in a hidden temporary folder of the job."""
    source = FIXTURES / "trial-no-summary" if task in env_list("STUB_SANDBOX") else trial_source()
    trial = job / f".{task[:20]}.{os.urandom(4).hex()}.tmp"
    shutil.copytree(source, trial)
    for name in ("config.json", "result.json"):
        data = json.loads((trial / name).read_text())
        cfg = data if name == "config.json" else data["config"]
        cfg["task"]["path"] = f"/stub/tasks/{task}"
        if name == "result.json":
            data["task_name"] = task
        (trial / name).write_text(json.dumps(data))
    summary = trial / "agent" / "decorum" / "summary.json"
    if summary.exists() and not lead_mode():  # a lead summary names no version, kernel or rule mode
        s = json.loads(summary.read_text())
        s["version"]["sha256"] = hashes.hash_version(version_dir)
        s["kernel"]["sha256"] = hashes.hash_kernel(TREE / "decorum")
        s["rule_mode"], s["rule_modes"] = rule_mode_of(rule_mode, version_dir)
        summary.write_text(json.dumps(s))
    return trial


def trial_name(task: str) -> str:
    return f"{task[:20]}__{os.urandom(4).hex()[:7]}"


def write_trial(job: Path, task: str, version_dir: str, rule_mode: str) -> None:
    build_trial(job, task, version_dir, rule_mode).rename(job / trial_name(task))


def event(line: str) -> None:
    if os.environ.get("STUB_EVENTS"):
        with open(os.environ["STUB_EVENTS"], "a") as f:
            f.write(line + "\n")


def start_trial(job: Path, task: str) -> Path:
    """The trial folder as Pier makes it at the trial's start: config.json only."""
    trial = job / trial_name(task)
    trial.mkdir()
    config = json.loads((trial_source() / "config.json").read_text())
    config["task"]["path"] = f"/stub/tasks/{task}"
    (trial / "config.json").write_text(json.dumps(config))
    if os.environ.get("STUB_KERNEL_OUTPUT"):
        (trial / "agent" / "decorum").mkdir(parents=True)
        (trial / "agent" / "decorum" / "stdout.txt").write_text("kernel started\n")
    event(f"start {task}")
    return trial


def end_trial(job: Path, trial: Path, task: str, version_dir: str, rule_mode: str) -> None:
    """The rest of the trial, result.json last (atomically), as at a trial's end."""
    whole = build_trial(job, task, version_dir, rule_mode)
    for p in whole.iterdir():
        if p.name not in ("config.json", "result.json"):
            if (trial / p.name).is_dir():  # agent/ made at the start (STUB_KERNEL_OUTPUT)
                shutil.copytree(p, trial / p.name, dirs_exist_ok=True)
            else:
                p.rename(trial / p.name)
    (whole / "result.json").rename(trial / ".result.json.tmp")
    shutil.rmtree(whole)
    (trial / ".result.json.tmp").rename(trial / "result.json")
    event(f"end {task}")


def run_like_pier(job: Path, todo: list[str], version_dir: str, rule_mode: str, concurrency: int) -> int:
    """CONCURRENCY trials at once; the stop file of cli.md 7.5 checked before each start after the first ones."""
    default = float(os.environ["STUB_TRIAL_SEC"])
    seconds = {k: float(v) for k, v in (x.rsplit(":", 1) for x in env_list("STUB_TASK_SEC"))}
    wait = float(os.environ.get("STUB_STOP_WAIT", "10"))
    honour = not os.environ.get("STUB_IGNORE_STOP")
    queue, running, started = list(todo), RUNNING, 0
    if "-retry-" in job.name and os.environ.get("STUB_RETRY_SEC"):
        default, seconds = float(os.environ["STUB_RETRY_SEC"]), {}
    last_end, stopped = time.monotonic(), False
    while running or (queue and not stopped):
        for task, (end, trial) in list(running.items()):
            if time.monotonic() >= end:
                del running[task]  # a signal from here on leaves it without result.json, not cancelled
                end_trial(job, trial, task, version_dir, rule_mode)
                last_end = time.monotonic()
        while queue and not stopped and len(running) < concurrency:
            if started >= concurrency and honour:
                if time.monotonic() - last_end < wait:
                    break
                if (job / "STOP").exists():
                    stopped = True
                    break
            task = queue.pop(0)
            running[task] = (time.monotonic() + seconds.get(task, default), start_trial(job, task))
            started += 1
        time.sleep(0.05)
    if stopped:
        print(f"stopped: {len(queue)} task(s) not started: {','.join(queue)}", flush=True)
        event(f"stopped {','.join(queue)}")
    while os.environ.get("STUB_HANG"):
        time.sleep(1)
    return 3 if stopped else 0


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
        if os.environ.get("STUB_TRIAL_SEC"):
            return run_like_pier(job, todo, version_dir, rule_mode, int(settings.get("CONCURRENCY", "2")))
        for task in todo:
            time.sleep(float(os.environ.get("STUB_DELAY", "0")))
            if task not in env_list("STUB_SKIP"):
                write_trial(job, task, version_dir, rule_mode)
    finally:
        child.kill()
        child.wait()
    return 0


RUNNING: dict[str, tuple[float, Path]] = {}  # task -> (end time, trial folder) of the trials running now
CANCELLED_TRACEBACK = """Traceback (most recent call last):
  File "pier/cli/jobs.py", line 1, in _handle_sigterm
    raise KeyboardInterrupt
KeyboardInterrupt

During handling of the above exception, another exception occurred:

asyncio.exceptions.CancelledError
"""


def cancel_running() -> None:
    """Pier on a stop signal: every running trial gets a result.json with a CancelledError, then the job ends."""
    cost = os.environ.get("STUB_CANCEL_COST")
    for task, (_end, trial) in list(RUNNING.items()):
        config = json.loads((trial / "config.json").read_text())
        result = {"task_name": task, "trial_name": trial.name, "config": config,
                  "agent_result": {"cost_usd": float(cost) if cost else None}, "verifier_result": None,
                  "exception_info": {"exception_type": "CancelledError", "exception_message": "",
                                     "exception_traceback": CANCELLED_TRACEBACK,
                                     "occurred_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                  "started_at": "2026-12-01T00:00:00Z", "finished_at": "2026-12-01T00:00:01Z"}
        (trial / ".result.json.tmp").write_text(json.dumps(result))
        (trial / ".result.json.tmp").rename(trial / "result.json")
        event(f"cancelled {task}")
    RUNNING.clear()


def on_signal(signum, _frame):
    if os.environ.get("STUB_CANCEL"):
        cancel_running()
    event(f"signal {signal.Signals(signum).name}")
    sys.exit(128 + signum)


if __name__ == "__main__":
    if os.environ.get("STUB_EVENTS") or os.environ.get("STUB_CANCEL"):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, on_signal)
    code = main(sys.argv[1:])
    event(f"exit {code}")
    sys.exit(code)
