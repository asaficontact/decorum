"""Shared helpers of the E5 tests (test_e5_*.py): calls, version copies, a stub tree with a stand-in launcher."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema

from conftest import CONTRACTS, EVOLVER, FIXTURES, LOOP_FIXTURES, TRIAL_MODEL_KEYS

import collect
from loop import dataset_file, hashes

TASK_A = "instance_fixture__alpha-1111111111111111111111111111111111111111-v0000000000000000000000000000000000000000"
TASK_B = "instance_fixture__beta-2222222222222222222222222222222222222222-v0000000000000000000000000000000000000000"
FIXTURE_2 = LOOP_FIXTURES / "datasets" / "fixture-2.json"
REWARDS = FIXTURES / "faux-rewards.example.json"
V900_SHA = "bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539"
FIXTURE_KERNEL = json.loads((FIXTURES / "kernel.lock").read_text())["kernel_sha256"]
# the cost of the fixture trial trial-decisions, which the stub launcher copies for every trial it runs; the
# collector reads it from that summary.json
TRIAL_DECISIONS_COST = json.loads((FIXTURES / "trial-decisions/agent/decorum/summary.json").read_text())["cost_usd"]
# the same for the lead fixture trial, which the stub launcher copies under the setting MODE=lead
TRIAL_LEAD_COST = json.loads((LOOP_FIXTURES / "trial-lead/agent/decorum/summary.json").read_text())["cost_usd"]
STUB = Path(__file__).resolve().parent / "fixtures" / "e5" / "stub_launcher.py"
RESULTS_SCHEMA = json.loads((CONTRACTS / "results.schema.json").read_text())
RESULTS_VALIDATOR = jsonschema.Draft202012Validator(RESULTS_SCHEMA)


def load(p: Path):
    return json.loads(Path(p).read_text())


def validate_results(data: dict) -> None:
    RESULTS_VALIDATOR.validate(data)


def copy_version(tmp: Path, name: str = "v900-fixture") -> Path:
    """A writable copy of a contract fixture version (its manifest receives `scores`), same `hash version`."""
    dest = tmp / "versions" / name
    shutil.copytree(FIXTURES / name, dest)
    return dest


def clean_env(**extra: str) -> dict[str, str]:
    """The test's environment without model keys or launcher settings, plus `extra`."""
    drop = set(TRIAL_MODEL_KEYS) | {"DECORUM_FAUX_REWARDS", "TASK_IDS", "DRY_RUN", "RULE_MODE", "VERSION", "DATASET",
                                    "JOBS_DIR", "JOB_NAME"}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(extra)
    return env


def evaluate_sh(evaluate: Path, *args: object, env: dict[str, str] | None = None,
                timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run([str(evaluate), *map(str, args)], capture_output=True, text=True, timeout=timeout,
                          env=env or clean_env())


def make_call(out: Path, **over) -> collect.Call:
    """A Call on the fixture version and dataset, with the fixture kernel hash (as the trial fixtures name)."""
    fields = dict(version_dir=FIXTURES / "v900-fixture", version="v900-fixture", version_sha256=V900_SHA,
                  kernel_sha256=FIXTURE_KERNEL, dataset=dataset_file.load(FIXTURE_2), tasks=[TASK_A, TASK_B],
                  tasks_requested=None, mode="forum", backend="local", rule_entries=[], rule_mode="enforce",
                  rule_modes={}, concurrency=2, attempts=1, models=dict(manager="moonshotai/kimi-k3",
                  member="moonshotai/kimi-k2.7-code"), thinking=dict(manager="max", member="high"), out=out,
                  manifest_write=False)
    fields.update(over)
    return collect.Call(**fields)


def place_trial(job: Path, fixture: str, name: str | None = None) -> Path:
    """Copy a contract fixture trial folder into a job folder."""
    dest = job / (name or fixture)
    shutil.copytree(FIXTURES / fixture, dest)
    return dest


def edit_json(path: Path, change) -> None:
    data = load(path)
    change(data)
    path.write_text(json.dumps(data, indent=2))


def stub_tree(tmp: Path) -> Path:
    """A tree with this branch's evaluate.sh and collect.py, the contracts, a stub kernel and the stub launcher.

    The tree root is found from the scripts' own path (cli.md 1.2), so evaluate.sh run from here launches the stub
    as `base_forum/scripts/run_baseline.sh` and `run_prime.py`, and reads the shared `decorum/evolver/kernel.lock`
    here (the clone's code under `decorum/evolver_prompt/`, phase 1's shared files under `decorum/evolver/`).
    """
    tree = tmp / "tree"
    ev = tree / "decorum" / "evolver_prompt"
    (ev / "loop").mkdir(parents=True)
    for f in ("evaluate.sh", "collect.py"):
        shutil.copy2(EVOLVER / f, ev / f)
    for f in ("__init__.py", "hashes.py", "dataset_file.py", "paths.py"):
        shutil.copy2(EVOLVER / "loop" / f, ev / "loop" / f)
    (tree / "decorum" / "evolver").mkdir(parents=True)
    (tree / "decorum" / "evolver" / "contracts").symlink_to(CONTRACTS)
    (ev / "loop" / "tests" / "fixtures").mkdir(parents=True)  # the lead trial the stub copies under MODE=lead
    (ev / "loop" / "tests" / "fixtures" / "trial-lead").symlink_to(LOOP_FIXTURES / "trial-lead")
    (tree / "decorum" / "kernel" / "src").mkdir(parents=True)
    (tree / "decorum" / "kernel" / "src" / "main.ts").write_text("// stub kernel of the E5 tests\n")
    scripts = tree / "base_forum" / "scripts"
    scripts.mkdir(parents=True)
    for name in ("run_baseline.sh", "run_prime.py"):
        shutil.copy2(STUB, scripts / name)
    return tree


def write_lock(tree: Path, kernel_sha256: str | None = None) -> Path:
    """A stand-in kernel.lock in the format of the contracts fixture (cli.md 6.1), by default for this tree."""
    lock = load(FIXTURES / "kernel.lock")
    lock["kernel_sha256"] = kernel_sha256 or hashes.hash_kernel(tree / "decorum")
    path = tree / "decorum" / "evolver" / "kernel.lock"
    path.write_text(json.dumps(lock, indent=2) + "\n")
    return path


def stub_env(tmp: Path, **extra: str) -> dict[str, str]:
    """Environment for a stub-tree call: the Prime interpreter is this Python, launcher calls are logged."""
    return clean_env(DECORUM_PRIME_PYTHON=sys.executable, STUB_CALLS=str(tmp / "calls.jsonl"), **extra)


def stub_calls(tmp: Path) -> list[dict]:
    f = tmp / "calls.jsonl"
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []
