#!/usr/bin/env python3
"""run_silo.py: the launcher of the Silo-Bench arm (the launcher contract of contracts/cli.md section 7).

`evaluate.sh --backend local` starts it once per job with the settings of cli.md 7.2 in the environment:

    VERSION      the version folder (rulebook.py, wiring.json, manifest.json): a path, or a name under versions/
    DATASET      a dataset file of benchmark `silobench` (loop/dataset_file.py)
    TASK_IDS     optional: run only these tasks of the dataset, comma-separated, in this order
    CONCURRENCY  team runs at once (default 2)
    RULE_MODE    all=enforce (default), or all=describe_only: the rules' statements are shown, nothing is enforced
    JOBS_DIR, JOB_NAME   the job is written to exactly $JOBS_DIR/$JOB_NAME (refused when it exists)
    MODE         silo (the only mode)
    DRY_RUN      any value: check every setting, print the job line and the plan, launch nothing

The team's model (not part of the contract; recorded in the job's config.json and read back by evaluate.sh):

    AUTHORITY_MODEL   <provider>/<model>: `local/<served model name>` for a model server of your own,
                      `scripted/scripted` for the free stand-in that calls no model. Required.
                      WORKER_MODEL, when set, must be the same: every agent of a Silo-Bench team is one model.
    AUTHORITY_THINKING  on (default: the server's deployed setting) or off (enable_thinking: false)
    SILO_API_BASE     the server's /v1 address, or several separated by commas (not needed for scripted)
    SILO_API_KEY      the key, or env:NAME; read from the environment, else from ENV_FILE (default EMPTY)
    SILO_MAX_ROUNDS (30), SILO_TEMPERATURE, SILO_TOP_P, SILO_TOP_K, SILO_MAX_TOKENS, SILO_CONTEXT_LIMIT,
    SILO_AGENT_THREADS (agents of a round at once; 0, the default: all), SILO_EXTRA_BODY (JSON),
    SILO_RUNS_PER_ENDPOINT (n or n,n,...: team runs per server at once, shared through SILO_SLOTS_DIR)
    SILO_USD_PER_MTOK_IN, SILO_USD_PER_MTOK_OUT   prices, for cost_usd (default 0: a local model is free)
    SILO_SCRIPTED_PASS_RATE   scripted only: the share of trials whose team submits the right answer (default 1)
    SILO_TRIAL_TIMEOUT_SEC    one team run is ended after this long (default 21600)
    SILO_START_GAP_SEC        see the stop file below (default 10 with prices set, else 2; 0 for scripted)

A trial is one team run of Silo-Bench (`python -m src.decorum_bridge trial`, in the Silo-Bench checkout, see
silo/bridge.py). Its folder `<job>/<task>__<id>/` is laid out as a launcher trial folder (layouts.md section 8):
`config.json` (`task.path`), `result.json` (written last), `verifier/reward.json` (1 when every agent finalized
the correct answer, else 0) and `agent/decorum/` with `summary.json`, `kernel_exit.json`, `transcript.jsonl`,
`rule_log.jsonl`, `sessions/agent-<i>/agent-<i>.jsonl`, and `case/` (the engine's files, expected answers
included: never copied into evidence).

Stop file (cli.md 7.5): every start other than the first CONCURRENCY ones waits SILO_START_GAP_SEC after the last
trial finished and then checks `<job>/STOP`; while it exists nothing more is started, the running trials finish,
one line `stopped: <n> task(s) not started: <ids>` is printed and the exit code is 3.

Exit codes: 0 the job ended; 2 a setting was refused (nothing launched); 3 the stop file kept a task from starting.
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

OWN = Path(__file__).resolve().parents[1]  # decorum/evolver_silo
sys.dont_write_bytecode = True
sys.path.insert(0, str(OWN))

from loop import dataset_file, hashes, paths  # noqa: E402
from silo import bridge  # noqa: E402

JOB_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,120}")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:/-]*")
THINKING = ("on", "off")
MODE = "silo"
STOP_FILE = "STOP"
DEFAULT_TRIAL_TIMEOUT_SEC = 6 * 3600
KEY_ENV = "SILO_API_KEY"


class Refused(Exception):
    """A setting the launcher refuses: exit 2, nothing launched."""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path: Path, data: object) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _number(env: dict, name: str, kind=float, minimum: float | None = None):
    raw = env.get(name)
    if raw is None or raw == "":
        return None
    try:
        value = kind(raw)
    except ValueError:
        raise Refused(f"{name}={raw!r} is not a number") from None
    if minimum is not None and value < minimum:
        raise Refused(f"{name}={raw!r} is below {minimum}")
    return value


def env_file_value(env: dict, name: str) -> str | None:
    """`name` from ENV_FILE (KEY=value lines; quotes stripped), read by name only; None when absent."""
    path = env.get("ENV_FILE")
    if not path or not Path(path).is_file():
        return None
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return None


def team_settings(env: dict) -> tuple[dict, dict, dict, dict[str, str]]:
    """(the settings a trial's job file carries, models, thinking, extra environment of a trial).

    The key itself is never written: the job file names it as `env:SILO_API_KEY` and the trial's process gets the
    value in its environment."""
    model_id = env.get("AUTHORITY_MODEL") or ""
    if not MODEL_ID.fullmatch(model_id):
        raise Refused("AUTHORITY_MODEL must name the team's model as <provider>/<model>: local/<served model name> "
                      f"for your own model server, or scripted/scripted for the free stand-in (got {model_id!r})")
    worker = env.get("WORKER_MODEL") or model_id
    if worker != model_id:
        raise Refused(f"WORKER_MODEL={worker} differs from AUTHORITY_MODEL={model_id}: every agent of a Silo-Bench "
                      "team runs the same model")
    thinking = env.get("AUTHORITY_THINKING") or "on"
    if (env.get("WORKER_THINKING") or thinking) != thinking:
        raise Refused("WORKER_THINKING differs from AUTHORITY_THINKING: every agent runs with the same setting")
    if thinking not in THINKING:
        raise Refused(f"AUTHORITY_THINKING={thinking!r} must be one of {', '.join(THINKING)}")
    provider, model = model_id.split("/", 1)
    scripted = provider == "scripted"
    llm_params: dict = {}
    for name, key, kind in (("SILO_TEMPERATURE", "temperature", float), ("SILO_TOP_P", "top_p", float),
                            ("SILO_TOP_K", "top_k", int), ("SILO_MAX_TOKENS", "max_tokens", int)):
        value = _number(env, name, kind, 0)
        if value is not None:
            llm_params[key] = value
    try:
        extra_body = json.loads(env["SILO_EXTRA_BODY"]) if env.get("SILO_EXTRA_BODY") else {}
        if not isinstance(extra_body, dict):
            raise ValueError("not a JSON object")
    except ValueError as e:
        raise Refused(f"SILO_EXTRA_BODY is not a JSON object: {e}") from None
    if thinking == "off":
        extra_body.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
    if extra_body:
        llm_params["extra_body"] = extra_body
    bases = [b.strip() for b in (env.get("SILO_API_BASE") or "").split(",") if b.strip()]
    if not scripted and not bases:
        raise Refused("SILO_API_BASE is not set: give the model server's /v1 address (several separated by commas)")
    per_endpoint = None
    if env.get("SILO_RUNS_PER_ENDPOINT"):
        try:
            per_endpoint = [int(x) for x in env["SILO_RUNS_PER_ENDPOINT"].split(",")]
            if any(n < 1 for n in per_endpoint):
                raise ValueError
        except ValueError:
            raise Refused(f"SILO_RUNS_PER_ENDPOINT={env['SILO_RUNS_PER_ENDPOINT']!r} must be n or n,n,...") from None
    settings = {
        "provider": provider, "model": "scripted" if scripted else model,
        "api_bases": bases or ["http://scripted.invalid"],
        "api_key": "unused" if scripted else f"env:{KEY_ENV}",
        "llm_params": llm_params,
        "max_rounds": _number(env, "SILO_MAX_ROUNDS", int, 1) or 30,
        "context_limit": _number(env, "SILO_CONTEXT_LIMIT", int, 1),
        "agent_threads": _number(env, "SILO_AGENT_THREADS", int, 0) or 0,
        "runs_per_endpoint": per_endpoint,
        "slots_dir": env.get("SILO_SLOTS_DIR") or str(Path(env.get("TMPDIR") or "/tmp") / "decorum-silo-slots"),
        "usd_per_mtok_in": _number(env, "SILO_USD_PER_MTOK_IN", float, 0) or 0.0,
        "usd_per_mtok_out": _number(env, "SILO_USD_PER_MTOK_OUT", float, 0) or 0.0,
    }
    extra_env: dict[str, str] = {}
    if scripted:
        settings["scripted"] = {"pass_rate": _number(env, "SILO_SCRIPTED_PASS_RATE", float, 0)
                                if env.get("SILO_SCRIPTED_PASS_RATE") else 1.0}
    else:
        key = env.get(KEY_ENV) or env_file_value(env, KEY_ENV) or "EMPTY"
        if key.startswith("env:"):  # the key lives under another name: resolve it here, by name
            other = key[4:]
            key = env.get(other) or env_file_value(env, other) or ""
            if not key:
                raise Refused(f"{KEY_ENV}=env:{other}, but {other} is set neither in the environment nor in ENV_FILE")
        extra_env[KEY_ENV] = key
    models = {"manager": model_id, "member": model_id}
    return settings, models, {"manager": thinking, "member": thinking}, extra_env


def rule_names(version_dir: Path) -> list[str]:
    """The rule names of a version's rulebook.py (its top-level functions), read without running the file."""
    import ast

    try:
        tree = ast.parse((version_dir / paths.RULEBOOK).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return []
    return [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]


def rule_mode(entries: str, version_dir: Path) -> tuple[str, dict[str, str], str]:
    """(`rule_mode`, `rule_modes`, the engine's `rules_mode`) of RULE_MODE: all=enforce or all=describe_only."""
    given = entries.split() or ["all=enforce"]
    unknown = [e for e in given if e not in ("all=enforce", "all=describe_only")]
    if unknown:
        raise Refused(f"RULE_MODE entry {unknown[0]!r}: the Silo-Bench arm takes all=enforce or all=describe_only "
                      "(a rulebook is switched as a whole)")
    if "all=enforce" in given and "all=describe_only" in given:
        raise Refused("RULE_MODE: all=enforce and all=describe_only together")
    if "all=describe_only" in given:
        return "describe_only", {name: "describe_only" for name in rule_names(version_dir)}, "announce"
    return "enforce", {}, "enforce"


def resolve_version(value: str) -> Path:
    folder = Path(value) if "/" in value else paths.versions() / value
    if not (folder / paths.MANIFEST).is_file() or not all((folder / e).is_file() for e in paths.VERSION_ENTRIES):
        raise Refused(f"VERSION {value}: {folder} is not a Silo version folder (rulebook.py, wiring.json, "
                      "manifest.json)")
    return folder.resolve()


class Job:
    def __init__(self, env: dict) -> None:
        self.env = env
        if (env.get("MODE") or MODE) != MODE:
            raise Refused(f"MODE={env.get('MODE')!r}: the Silo-Bench arm runs MODE=silo only")
        if not env.get("VERSION"):
            raise Refused("VERSION is not set")
        self.version_dir = resolve_version(env["VERSION"])
        manifest = json.loads((self.version_dir / paths.MANIFEST).read_text(encoding="utf-8"))
        self.version = manifest.get("name") if isinstance(manifest.get("name"), str) else self.version_dir.name
        if not env.get("DATASET"):
            raise Refused("DATASET is not set: give the path of a silobench dataset file")
        try:
            self.dataset = dataset_file.load(Path(env["DATASET"]).resolve())
        except dataset_file.DatasetError as e:
            raise Refused(str(e)) from None
        if self.dataset.benchmark != "silobench":
            raise Refused(f"DATASET {self.dataset.path} is of benchmark {self.dataset.benchmark}, not silobench")
        self.tasks = list(self.dataset.tasks)
        if env.get("TASK_IDS"):
            ids = env["TASK_IDS"].split(",")
            unknown = [t for t in ids if t not in self.dataset.tasks]
            if unknown or not all(ids):
                raise Refused(f"TASK_IDS: not in {self.dataset.ref}: {', '.join(unknown) or 'an empty id'}")
            self.tasks = list(dict.fromkeys(ids))
        self.concurrency = _number(env, "CONCURRENCY", int, 1) or 2
        self.rule_mode, self.rule_modes, self.rules_mode = rule_mode(env.get("RULE_MODE") or "", self.version_dir)
        self.settings, self.models, self.thinking, self.trial_env = team_settings(env)
        self.scripted = self.settings["provider"] == "scripted"
        name = env.get("JOB_NAME") or f"silo-{self.version}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        if not JOB_NAME.fullmatch(name):
            raise Refused(f"JOB_NAME={name!r} does not match {JOB_NAME.pattern}")
        self.dir = (Path(env["JOBS_DIR"]) if env.get("JOBS_DIR") else paths.results() / "jobs").resolve() / name
        if os.path.lexists(self.dir):
            raise Refused(f"the job folder {self.dir} already exists")
        try:
            self.instances = {t: dataset_file.instance_file(t, env) for t in self.tasks}
        except dataset_file.DatasetError as e:
            raise Refused(str(e)) from None
        self.timeout = _number(env, "SILO_TRIAL_TIMEOUT_SEC", float, 1) or DEFAULT_TRIAL_TIMEOUT_SEC
        priced = self.settings["usd_per_mtok_in"] or self.settings["usd_per_mtok_out"]
        gap = _number(env, "SILO_START_GAP_SEC", float, 0)
        self.start_gap = gap if gap is not None else (0.0 if self.scripted else (10.0 if priced else 2.0))
        try:
            self.version_sha256 = hashes.hash_version(self.version_dir)
            self.kernel_sha256 = hashes.hash_kernel(paths.TREE / "decorum")
        except Exception as e:  # noqa: BLE001 - the reference's HashError: a link or other non-regular file
            raise Refused(f"cannot hash: {e}") from None
        self.lock = threading.Lock()
        self.procs: set[subprocess.Popen] = set()
        self.stopping = False

    # ------------------------------------------------------------------------------------------ the plan
    def plan(self) -> dict:
        return {"version": self.version, "version_dir": str(self.version_dir), "dataset": self.dataset.ref,
                "tasks": self.tasks, "concurrency": self.concurrency, "rule_mode": self.rule_mode,
                "models": self.models, "thinking": self.thinking, "job": str(self.dir),
                "settings": {k: v for k, v in self.settings.items() if k != "api_key"}}

    def config(self, silo_sha256: str) -> dict:
        decorum = {"schema_version": 1, "version": self.version, "version_dir": str(self.version_dir),
                   "version_sha256": self.version_sha256, "kernel_sha256": self.kernel_sha256, "mode": MODE,
                   "rule_mode": self.rule_mode, "rule_modes": self.rule_modes, "overrides": {},
                   "dataset": self.dataset.ref, "tasks": self.tasks, "backend": "local",
                   "concurrency": self.concurrency, "models": self.models, "thinking": self.thinking,
                   "host_arch": platform.machine() or "unknown", "pi_version": "silo-bench",
                   "task_images": {t: None for t in self.tasks}, "created_at": now(),
                   "silo": {"sha256": silo_sha256, "checkout": str(paths.silo_bench_dir(self.env)),
                            "settings": {k: v for k, v in self.settings.items() if k != "api_key"}}}
        return {"backend": "local", "job_name": self.dir.name, "decorum": decorum}

    # ------------------------------------------------------------------------------------------ one trial
    def run_trial(self, task: str, attempt: int) -> None:
        trial = self.dir / f"{task[:32]}__{secrets.token_hex(4)[:7]}"
        decorum = trial / "agent" / "decorum"
        decorum.mkdir(parents=True)
        (trial / "verifier").mkdir()
        task_path = str(dataset_file.task_root("silobench", self.env) / task)
        write_json(trial / "config.json", {"task": {"path": task_path}, "trial_name": trial.name,
                                           "agent": {"name": "silo-bench-team", "kwargs": {"version": self.version}}})
        meta = self.dataset.task_meta[task]
        salt = f"{self.version_sha256}/{self.dir.name}"
        settings = dict(self.settings)
        if self.scripted:
            settings["scripted"] = {**settings["scripted"], "salt": salt}
        job = {"out": str(decorum), "rulebook": str(self.version_dir / paths.RULEBOOK),
               "wiring": str(self.version_dir / paths.WIRING), "rules_mode": self.rules_mode, "attempt": attempt,
               "instance": {"id": task, "task_type": meta["repo"].split("/", 1)[-1], "seed": task_seed(task),
                            "task_file": str(self.instances[task])},
               "settings": settings, "version": {"name": self.version, "sha256": self.version_sha256}}
        write_json(decorum / "job.json", job)
        started = now()
        code: int | None = None
        problem = None
        with open(decorum / "bridge.log", "ab") as log:
            try:
                proc = subprocess.Popen(bridge.argv("trial", str(decorum / "job.json"), env=self.env),
                                        cwd=paths.silo_bench_dir(self.env), stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, env={**bridge.child_env(self.env), **self.trial_env})
            except OSError as e:
                problem = f"the bridge could not be started: {e}"
            else:
                with self.lock:
                    self.procs.add(proc)
                try:
                    code = proc.wait(timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    problem = f"the team run did not end within {self.timeout:.0f} s and was ended"
                finally:
                    with self.lock:
                        self.procs.discard(proc)
        if self.stopping:  # ended by a signal: no result.json, so the trial counts as not finished (cli.md 5.4)
            return
        if code is not None:
            write_json(decorum / "kernel_exit.json", {"exit_code": code})
        summary = None
        try:
            summary = json.loads((decorum / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if code not in (0, None) and problem is None:
            problem = f"the bridge exited {code} (see agent/decorum/bridge.log)"
        reward = None
        if isinstance(summary, dict) and summary.get("valid") is True:
            reward = 1 if (summary.get("team") or {}).get("success") is True else 0
            write_json(trial / "verifier" / "reward.json", {"reward": reward})
        cost = summary.get("cost_usd") if isinstance(summary, dict) else None
        write_json(trial / "result.json", {
            "task_name": task, "trial_name": trial.name, "started_at": started, "finished_at": now(),
            "config": {"task": {"path": task_path}},
            "agent_result": {"cost_usd": cost if isinstance(cost, (int, float)) else 0},
            "verifier_result": None if reward is None else {"rewards": {"reward": reward}},
            "exception_info": None if problem is None else {"exception_type": "SiloTrialError",
                                                             "exception_message": problem}})

    # ------------------------------------------------------------------------------------------ the job
    def run(self) -> int:
        silo_sha256 = "0" * 64 if self.env.get("SILO_SKIP_ENGINE_HASH") else bridge.engine_hash(self.env)
        self.dir.mkdir(parents=True)
        started = now()
        write_json(self.dir / "config.json", self.config(silo_sha256))
        print(f"job: {self.dir}", flush=True)
        attempt = attempt_of(self.dir.name)
        pending, threads = list(self.tasks), {}
        not_started: list[str] = []
        starts, last_finish = 0, None
        while (pending or threads) and not self.stopping:
            for task in [t for t, th in threads.items() if not th.is_alive()]:
                threads.pop(task).join()
                last_finish = time.monotonic()
            while pending and len(threads) < self.concurrency:
                if starts >= self.concurrency:
                    if last_finish is not None and time.monotonic() - last_finish < self.start_gap:
                        break
                    if (self.dir / STOP_FILE).exists():
                        not_started, pending = pending, []
                        break
                task = pending.pop(0)
                thread = threading.Thread(target=self.run_trial, args=(task, attempt), daemon=True)
                threads[task] = thread
                thread.start()
                starts += 1
            time.sleep(0.05 if self.scripted else 0.5)
        for thread in threads.values():
            thread.join()
        if self.stopping:
            return 1
        if not_started:
            print(f"stopped: {len(not_started)} task(s) not started: {','.join(not_started)}", flush=True)
        write_json(self.dir / "result.json", {"started_at": started, "finished_at": now(),
                                              "n_total_trials": len(self.tasks)})
        print(f"done: {len(self.tasks) - len(not_started)} of {len(self.tasks)} trial(s) in {self.dir}", flush=True)
        return 3 if not_started else 0

    def stop(self, *_: object) -> None:
        self.stopping = True
        with self.lock:
            for proc in self.procs:
                try:
                    proc.terminate()
                except OSError:
                    pass


def attempt_of(job_name: str) -> int:
    """The attempt number of an evaluate.sh job name (`attempt-<k>`, `attempt-<k>-retry-<r>`, ...), else 1."""
    found = re.match(r"attempt-([1-9][0-9]*)", job_name)
    return int(found.group(1)) if found else 1


def task_seed(task: str) -> int | None:
    found = re.search(r"_s([0-9]+)$", task)
    return int(found.group(1)) if found else None


def main() -> int:
    env = dict(os.environ)
    try:
        job = Job(env)
        if env.get("DRY_RUN"):
            paths.silo_bench_dir(env)  # the checkout must be there; nothing in it is run
            print(f"job: {job.dir}")
            print("plan: " + json.dumps(job.plan(), sort_keys=True))
            return 0
        signal.signal(signal.SIGTERM, job.stop)
        signal.signal(signal.SIGINT, job.stop)
        return job.run()
    except (Refused, paths.SiloBenchMissing, bridge.BridgeError) as e:
        print(f"run_silo.py: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
