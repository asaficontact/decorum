"""Shared helpers of the E5 tests (test_e5_*.py): calls, Silo versions, Silo trial folders, a rewards file, and a
stub tree with a stand-in launcher."""

from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import jsonschema

from conftest import CONTRACTS, EVOLVER, FIXTURES, LOOP_FIXTURES, TRIAL_MODEL_KEYS
from e2_helpers import BASE_VERSION, RULE, silo_base, silo_version

import collect
from loop import dataset_file, hashes

TASK_A = "instance_fixture__alpha-1111111111111111111111111111111111111111-v0000000000000000000000000000000000000000"
TASK_B = "instance_fixture__beta-2222222222222222222222222222222222222222-v0000000000000000000000000000000000000000"
FIXTURE_2 = LOOP_FIXTURES / "datasets" / "fixture-2.json"
TRIAL_SILO = LOOP_FIXTURES / "trial-silo"  # one scripted team run under the base version, as a launcher trial folder
FIXTURE_KERNEL = json.loads((FIXTURES / "kernel.lock").read_text())["kernel_sha256"]
# The fixture version of these tests: a child of the Silo base with one rule (`e2_helpers.silo_version`); built once
# for its hash, which the rewards file below and the trials name.
_SCRATCH = Path(tempfile.mkdtemp(prefix="es-e5-"))
V900 = "v900-fixture"
V900_SHA = hashes.hash_version(silo_version(_SCRATCH / "versions", V900))
BASE_SHA = hashes.hash_version(EVOLVER / "versions" / BASE_VERSION)
# The models a faux call records (collect.FAUX_DEFAULTS, the fixture trial's) and a stub-launcher call runs under.
MODELS = {"manager": "scripted/scripted", "member": "scripted/scripted"}
THINKING = {"manager": "on", "member": "on"}
# A behaviour activation of a rewards-file entry: afterwards the trial's summary counts 2 blocks by the rule.
ACTIVATION = {"metric": "rule_blocks", "rule": RULE, "count": 2}
# Every entry kind of contracts/cli.md 6.2: under the hash of the fixture version 1, an activation override,
# "rule_error" and "infra_error_once"; under "*" (any other version, e.g. the base) 0, "infra_error", a cost and 1.
REWARDS_DATA = {V900_SHA: {TASK_A: [1, {"reward": 1, "activation": [ACTIVATION]}],
                           TASK_B: ["rule_error", "infra_error_once"]},
                "*": {TASK_A: [0, "infra_error"], TASK_B: [{"reward": 0, "cost_usd": 0.5}, 1]}}
REWARDS = _SCRATCH / "faux-rewards.json"
REWARDS.write_text(json.dumps(REWARDS_DATA, indent=2) + "\n")
# the cost of every trial the stub launcher finishes (its STUB_COST default); the collector reads it from summary.json
STUB_TRIAL_COST = 0.125
STUB = Path(__file__).resolve().parent / "fixtures" / "e5" / "stub_launcher.py"
RESULTS_SCHEMA = json.loads((CONTRACTS / "results.schema.json").read_text())
RESULTS_VALIDATOR = jsonschema.Draft202012Validator(RESULTS_SCHEMA)


atexit.register(shutil.rmtree, _SCRATCH, ignore_errors=True)


def load(p: Path):
    return json.loads(Path(p).read_text())


def _silo_value(error: jsonschema.ValidationError) -> bool:
    path = list(error.absolute_path)  # `mode`, `thinking.manager|member`; in a job record under `decorum`
    return (path[-1:] == ["mode"] and error.instance == "silo") or \
        (path[-2:-1] == ["thinking"] and error.instance in ("on", "off"))


def other_errors(validator: jsonschema.Draft202012Validator, data: dict) -> list[str]:
    """What a contract schema refuses in `data` beyond this arm's two values (mode `silo`, thinking `on`/`off`)."""
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validator.iter_errors(data)
            if not _silo_value(e)]


def validate_results(data: dict) -> None:
    """A results.json has the contract's shape (`results.schema.json`) with this arm's two values outside its closed
    lists, which are the kernel's (PLAN.md): `mode` is `silo` and a thinking setting is `on` or `off`. Anything else
    the schema refuses is an error here, and so is a file that does not carry those two values."""
    errors = list(RESULTS_VALIDATOR.iter_errors(data))
    other = [e for e in errors if not _silo_value(e)]
    if other:
        raise other[0]
    assert data["mode"] == "silo" and set(data["thinking"].values()) <= {"on", "off"}, (data["mode"], data["thinking"])


def copy_version(tmp: Path, name: str = V900) -> Path:
    """A writable Silo version folder `tmp/versions/<name>` (its manifest receives `scores`): the fixture version
    (a child of the base with one rule, hash `V900_SHA`), or with `name` the base's name a copy of the base."""
    dest = tmp / "versions"
    dest.mkdir(parents=True, exist_ok=True)
    return silo_base(dest, name) if name == BASE_VERSION else silo_version(dest, name)


def clean_env(**extra: str) -> dict[str, str]:
    """The test's environment without model keys, model settings or launcher settings, plus `extra`."""
    drop = set(TRIAL_MODEL_KEYS) | {"DECORUM_FAUX_REWARDS", "TASK_IDS", "DRY_RUN", "RULE_MODE", "VERSION", "DATASET",
                                    "JOBS_DIR", "JOB_NAME", "MODE", "AUTHORITY_MODEL", "WORKER_MODEL",
                                    "AUTHORITY_THINKING", "WORKER_THINKING"}
    env = {k: v for k, v in os.environ.items() if k not in drop and not k.startswith("STUB_")}
    env.update(extra)
    return env


def evaluate_sh(evaluate: Path, *args: object, env: dict[str, str] | None = None,
                timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run([str(evaluate), *map(str, args)], capture_output=True, text=True, timeout=timeout,
                          env=env or clean_env())


def make_call(out: Path, **over) -> collect.Call:
    """A Call on the fixture version and dataset, with the fixture kernel hash."""
    version_dir = _SCRATCH / "versions" / V900
    fields = dict(version_dir=version_dir, version=V900, version_sha256=V900_SHA,
                  kernel_sha256=FIXTURE_KERNEL, dataset=dataset_file.load(FIXTURE_2), tasks=[TASK_A, TASK_B],
                  tasks_requested=None, mode="silo", backend="local", rule_entries=[], rule_mode="enforce",
                  rule_modes={}, concurrency=2, attempts=1, models=dict(MODELS), thinking=dict(THINKING), out=out,
                  manifest_write=False)
    fields.update(over)
    return collect.Call(**fields)


def edit_json(path: Path, change) -> None:
    data = load(path)
    change(data)
    path.write_text(json.dumps(data, indent=2))


def place_trial(job: Path, kind: str = "passed", task: str | None = None, name: str | None = None,
                version: tuple[str, str] = (V900, V900_SHA), cost: float | None = None) -> Path:
    """A finished Silo trial folder in a job folder, built from the fixture trial `trial-silo` and naming `version`:

    - `passed`: the team solved the task (reward 1); task TASK_A unless given
    - `failed`: the team did not (reward 0, `team.success` false)
    - `rule-error`: a rule's check raised (`rule_errors` 1, reward 0, as the bridge counts `kind: "error"` lines);
      task TASK_B unless given
    - `no-summary`: the team run could not be started: no `agent/decorum/`, no reward, a `result.json` with an
      exception, 70 s from start to end; task TASK_B unless given

    `cost`: the summary's `cost_usd` (the fixture's is 0: a scripted team is free).
    """
    assert kind in ("passed", "failed", "rule-error", "no-summary"), kind
    task = task or (TASK_A if kind in ("passed", "failed") else TASK_B)
    dest = job / (name or f"trial-{kind}")
    shutil.copytree(TRIAL_SILO, dest)
    reward = 1 if kind == "passed" else 0
    edit_json(dest / "config.json", lambda c: c["task"].update(path=f"/work/tasks/{task}"))

    def result(r: dict) -> None:
        r["task_name"] = task
        r["config"]["task"]["path"] = f"/work/tasks/{task}"
        if kind == "no-summary":
            r.update(started_at="2026-12-06T12:00:00Z", finished_at="2026-12-06T12:01:10Z", verifier_result=None,
                     agent_result={"cost_usd": 0},
                     exception_info={"exception_type": "SiloTrialError",
                                     "exception_message": "the bridge could not be started"})
        else:
            r["verifier_result"] = {"rewards": {"reward": reward}}
    edit_json(dest / "result.json", result)
    if kind == "no-summary":
        shutil.rmtree(dest / "agent")
        shutil.rmtree(dest / "verifier")
        return dest
    (dest / "verifier" / "reward.json").write_text(json.dumps({"reward": reward}))

    def summary(s: dict) -> None:
        s["version"] = {"name": version[0], "sha256": version[1]}
        s["task"]["id"] = task
        s["team"]["success"] = reward == 1
        if kind == "rule-error":
            s["rule_errors"] = 1
        if cost is not None:
            s["cost_usd"] = cost
        if not reward:
            s["team"].update(partial_score=0.0, agents_correct=0.0, failure_labels=["consensus_failure"])
    edit_json(dest / "agent" / "decorum" / "summary.json", summary)
    return dest


def job_record(call: collect.Call, job: str = "attempt-1", **over) -> dict:
    """A job folder's `config.json` as the launcher `silo/run_silo.py` writes it (layouts.md 9.3) for `call`."""
    decorum = {"schema_version": 1, "version": call.version, "version_dir": str(call.version_dir),
               "version_sha256": call.version_sha256, "kernel_sha256": call.kernel_sha256, "mode": call.mode,
               "rule_mode": call.rule_mode, "rule_modes": call.rule_modes, "overrides": {},
               "dataset": call.dataset.ref, "tasks": list(call.tasks), "backend": call.backend,
               "concurrency": call.concurrency, "models": call.models, "thinking": call.thinking}
    decorum.update(over)
    return {"backend": call.backend, "job_name": job, "decorum": decorum}


def stub_tree(tmp: Path) -> Path:
    """A tree with this arm's evaluate.sh and collect.py, the contracts, a stub kernel and the stub launcher.

    The tree root is found from the scripts' own path (cli.md 1.2), so evaluate.sh run from here launches the stub
    as `decorum/evolver_silo/silo/run_silo.py` (the launcher of `--backend local`), and reads the shared
    `decorum/evolver/kernel.lock` here (this arm's code under `decorum/evolver_silo/`, phase 1's shared files under
    `decorum/evolver/`). No Silo-Bench checkout and no model server is involved.
    """
    tree = tmp / "tree"
    ev = tree / "decorum" / "evolver_silo"
    (ev / "loop").mkdir(parents=True)
    for f in ("evaluate.sh", "collect.py"):
        shutil.copy2(EVOLVER / f, ev / f)
    for f in ("__init__.py", "hashes.py", "dataset_file.py", "paths.py", "behaviour.py"):
        shutil.copy2(EVOLVER / "loop" / f, ev / "loop" / f)
    (tree / "decorum" / "evolver").mkdir(parents=True)
    (tree / "decorum" / "evolver" / "contracts").symlink_to(CONTRACTS)
    (ev / "loop" / "tests" / "fixtures").mkdir(parents=True)  # the trial the stub (and a faux call) copies
    (ev / "loop" / "tests" / "fixtures" / "trial-silo").symlink_to(TRIAL_SILO)
    (tree / "decorum" / "kernel" / "src").mkdir(parents=True)
    (tree / "decorum" / "kernel" / "src" / "main.ts").write_text("// stub kernel of the E5 tests\n")
    (ev / "silo").mkdir()
    shutil.copy2(STUB, ev / "silo" / "run_silo.py")
    return tree


def write_lock(tree: Path, kernel_sha256: str | None = None) -> Path:
    """A stand-in kernel.lock in the format of the contracts fixture (cli.md 6.1), by default for this tree."""
    lock = load(FIXTURES / "kernel.lock")
    lock["kernel_sha256"] = kernel_sha256 or hashes.hash_kernel(tree / "decorum")
    path = tree / "decorum" / "evolver" / "kernel.lock"
    path.write_text(json.dumps(lock, indent=2) + "\n")
    return path


def stub_env(tmp: Path, **extra: str) -> dict[str, str]:
    """Environment for a stub-tree call: the team's model is the free scripted one (evaluate.sh requires
    AUTHORITY_MODEL for `--backend local`), launcher calls are logged."""
    return clean_env(**{"AUTHORITY_MODEL": MODELS["manager"], "STUB_CALLS": str(tmp / "calls.jsonl"), **extra})


def stub_calls(tmp: Path) -> list[dict]:
    f = tmp / "calls.jsonl"
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []
