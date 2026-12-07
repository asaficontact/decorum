#!/usr/bin/env python3
"""A stand-in launcher for the E5 tests: free, no model server, no Silo-Bench checkout.

Installed into a stub tree (`e5_support.stub_tree`) as `decorum/evolver_silo/silo/run_silo.py`, the launcher
`evaluate.sh --backend local` starts, it honours the settings of contracts/cli.md 7.2: it prints `job: <path>`,
refuses an existing job folder, writes the job's `config.json` with the `decorum` record the real launcher writes
(the call's hashes, mode, rule mode, dataset and models) and one trial folder per task: a copy of the fixture trial
`loop/tests/fixtures/trial-silo` whose summary names the version, the rule mode and the team's model of the job, as
a real team run would, at the cost STUB_COST. Test knobs (environment):

    STUB_CALLS   a file: one JSON line per invocation (script name, argv, the launcher settings it received and any
                 of BACKEND, TASKS, N_TASKS, RULEBOOK, PRIME_RESUME that reached it)
    STUB_COST    the `cost_usd` of every finished trial (default 0.125)
    STUB_DELAY   seconds to wait before each trial (default 0)
    STUB_PIDS    a file: the pid of every process this launcher starts (itself and one sleeping child)
    STUB_SKIP    comma-separated task ids for which no trial folder is written (a launcher that loses trials)
    STUB_SANDBOX comma-separated task ids whose trial has no `agent/decorum/` at all and a result.json with an
                 exception (the team run could not be started: a failure outside the engine)
    STUB_RULE_ERROR  comma-separated task ids whose summary has `rule_errors` 1 (a rule's check raised)
    STUB_FAIL    comma-separated task ids whose team did not solve the task (reward 0)

By default the trials run one after another and each trial folder appears whole when its trial ends. With
STUB_TRIAL_SEC the stub runs trials as the real launcher does (cli.md 7.4, 7.5): CONCURRENCY at once, each trial
folder made at the trial's start (its config.json) and finished at its end (result.json written last), and it
honours the stop file `<job>/STOP` of cli.md 7.5:

    STUB_TRIAL_SEC   seconds a trial runs (this mode's switch)
    STUB_TASK_SEC    per-task seconds overriding it, `<task id>:<seconds>,...`
    STUB_STOP_WAIT   seconds a start after the first CONCURRENCY ones waits after the last trial end before it checks
                     the stop file (cli.md 7.5: 10; default 10)
    STUB_IGNORE_STOP any value: never look at the stop file and start a trial as soon as a slot is free (a launcher
                     that does not honour the file)
    STUB_HANG        any value: after the last trial do not exit (a launcher that never ends by itself)
    STUB_CANCEL      any value: on SIGTERM, SIGINT or SIGHUP write the result.json of every running trial as a
                     launcher built on Pier does when a signal ends it (`exception_info.exception_type`
                     CancelledError, a traceback ending in KeyboardInterrupt, no verifier result), then exit
    STUB_CANCEL_COST the `agent_result.cost_usd` of such a result.json (default null)
    STUB_RETRY_SEC   seconds a trial runs in a retry job (`-retry-` in the job name), overriding the others
    STUB_KERNEL_OUTPUT any value: a trial writes `agent/decorum/bridge.log` at its start, as the launcher does once
                     the team run starts (so a trial cut short shows it was running)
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

OWN = Path(__file__).resolve().parents[1]  # <tree>/decorum/evolver_silo (this file stands at silo/run_silo.py)
TREE = OWN.parents[1]
TRIAL_SILO = OWN / "loop" / "tests" / "fixtures" / "trial-silo"  # one scripted team run, laid out as a trial folder
SETTINGS = ("VERSION", "DATASET", "TASK_IDS", "CONCURRENCY", "RULE_MODE", "JOBS_DIR", "JOB_NAME", "MODE", "DRY_RUN")
DEFAULT_COST = 0.125

sys.dont_write_bytecode = True
sys.path.insert(0, str(OWN))
from loop import dataset_file, hashes  # noqa: E402


def env_list(name: str) -> set[str]:
    return {x for x in os.environ.get(name, "").split(",") if x}


def rule_mode_of(entries: str) -> str:
    """What the launcher records for RULE_MODE (cli.md 5.2): a rulebook is switched as a whole."""
    return "describe_only" if "all=describe_only" in entries.split() else "enforce"


def models() -> tuple[dict, dict]:
    """The team's one model and thinking setting, as evaluate.sh records them (`models`, `thinking`)."""
    model = os.environ.get("AUTHORITY_MODEL") or "scripted/scripted"
    thinking = os.environ.get("AUTHORITY_THINKING") or "on"
    return {"manager": model, "member": model}, {"manager": thinking, "member": thinking}


def rule_names(version_dir: str) -> list[str]:
    """The rule names of the version's rulebook.py (its top-level functions), read without running the file."""
    import ast

    tree = ast.parse(Path(version_dir, "rulebook.py").read_text())
    return sorted(node.name for node in tree.body if isinstance(node, ast.FunctionDef))


def version_name(version_dir: str) -> str:
    return json.loads(Path(version_dir, "manifest.json").read_text()).get("name") or Path(version_dir).name


def build_trial(job: Path, task: str, version_dir: str, rule_mode: str) -> Path:
    """A whole trial folder for `task` in a hidden temporary folder of the job."""
    trial = job / f".{task[:20]}.{os.urandom(4).hex()}.tmp"
    shutil.copytree(TRIAL_SILO, trial)
    sandbox = task in env_list("STUB_SANDBOX")
    reward = 0 if task in env_list("STUB_FAIL") | env_list("STUB_RULE_ERROR") else 1
    cost = float(os.environ.get("STUB_COST", DEFAULT_COST))
    for name in ("config.json", "result.json"):
        data = json.loads((trial / name).read_text())
        cfg = data if name == "config.json" else data["config"]
        cfg["task"]["path"] = f"/stub/tasks/{task}"
        if name == "result.json":
            data["task_name"] = task
            data["agent_result"] = {"cost_usd": 0 if sandbox else cost}
            if sandbox:
                data.update(verifier_result=None, exception_info={
                    "exception_type": "SiloTrialError", "exception_message": "the bridge could not be started"})
            else:
                data["verifier_result"] = {"rewards": {"reward": reward}}
        (trial / name).write_text(json.dumps(data))
    if sandbox:
        shutil.rmtree(trial / "agent")
        shutil.rmtree(trial / "verifier")
        return trial
    (trial / "verifier" / "reward.json").write_text(json.dumps({"reward": reward}))
    summary = trial / "agent" / "decorum" / "summary.json"
    s = json.loads(summary.read_text())
    named, thinking = models()
    s["version"] = {"name": version_name(version_dir), "sha256": hashes.hash_version(version_dir)}
    s["models"] = {"authority": named["manager"], "worker": named["member"],
                   "authority_thinking": thinking["manager"], "worker_thinking": thinking["member"]}
    s.update(rule_mode=rule_mode_of(rule_mode), cost_usd=cost, rule_errors=int(task in env_list("STUB_RULE_ERROR")))
    s["task"].update(id=task)
    s["team"]["success"] = reward == 1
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
    """The trial folder as the launcher makes it at the trial's start: config.json only."""
    trial = job / trial_name(task)
    trial.mkdir()
    config = json.loads((TRIAL_SILO / "config.json").read_text())
    config["task"]["path"] = f"/stub/tasks/{task}"
    (trial / "config.json").write_text(json.dumps(config))
    if os.environ.get("STUB_KERNEL_OUTPUT"):
        (trial / "agent" / "decorum").mkdir(parents=True)
        (trial / "agent" / "decorum" / "bridge.log").write_text("team run started\n")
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


def run_at_once(job: Path, todo: list[str], version_dir: str, rule_mode: str, concurrency: int) -> int:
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
    job = Path(settings["JOBS_DIR"]) / settings["JOB_NAME"]
    version_dir, rule_mode = settings["VERSION"], settings.get("RULE_MODE", "")
    dataset = dataset_file.load(Path(settings["DATASET"]))
    todo = settings["TASK_IDS"].split(",") if settings.get("TASK_IDS") else list(dataset.tasks)
    print(f"job: {job}", flush=True)
    if settings.get("DRY_RUN"):
        print("plan: " + json.dumps({"tasks": todo, "job": str(job)}), flush=True)
        return 0
    if job.exists():
        print(f"stub launcher: {job} exists", file=sys.stderr)
        return 2
    job.mkdir(parents=True)
    named, thinking = models()
    mode = rule_mode_of(rule_mode)
    rule_modes = {name: "describe_only" for name in rule_names(version_dir)} if mode == "describe_only" else {}
    decorum = {"schema_version": 1, "version": version_name(version_dir), "version_dir": version_dir,
               "version_sha256": hashes.hash_version(version_dir),
               "kernel_sha256": hashes.hash_kernel(TREE / "decorum"), "mode": settings.get("MODE", "silo"),
               "rule_mode": mode, "rule_modes": rule_modes, "overrides": {}, "dataset": dataset.ref, "tasks": todo,
               "backend": "local", "concurrency": int(settings.get("CONCURRENCY", "2")), "models": named,
               "thinking": thinking}
    (job / "config.json").write_text(json.dumps({"backend": "local", "job_name": job.name, "decorum": decorum}))
    child = subprocess.Popen(["sleep", "300"])  # a grandchild of evaluate.sh, as a team run's bridge process is
    if os.environ.get("STUB_PIDS"):
        with open(os.environ["STUB_PIDS"], "a") as f:
            f.write(f"{os.getpid()}\n{child.pid}\n")
    try:
        if os.environ.get("STUB_TRIAL_SEC"):
            return run_at_once(job, todo, version_dir, rule_mode, int(settings.get("CONCURRENCY", "2")))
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
    """A launcher built on Pier on a stop signal: every running trial gets a result.json with a CancelledError,
    then the job ends. (This arm's own launcher writes no result.json for such a trial; the collector reads both.)"""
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
