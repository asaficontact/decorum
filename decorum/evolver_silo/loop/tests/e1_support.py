"""Shared set-up of the E1 tests (07 section 3, E1): a temporary tree, a run configuration on the fakes, a
scenario, and ways to run `evolve.py` in process or as a subprocess that may be killed.

The tree is `<tmp>/tree`, a git checkout holding what a run of the Silo-Bench arm reads: a stand-in
`decorum/kernel/` and `decorum/prompts/` (no trial of this arm runs the kernel; `hash kernel` of the tree is still the
tree's lock), the stand-in `decorum/evolver/kernel.lock` in the format of the contracts fixture with `kernel_sha256`
= `hash kernel` of the tree (`contracts/cli.md` section 6), the split files (copies of the fixture-20 dataset,
`loop/tests/fixtures/`), the base version `decorum/evolver_silo/versions/v000-silo-base` (a copy of this arm's own:
no rules, every pair connected), and what a workspace exports (`loop/workspace.py`): the contracts, this arm's
guides, `new_version.sh` and the modules it imports, and `silo/check_version.py`.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from conftest import EVOLVER, FIXTURES, LOOP_FIXTURES, REPO_ROOT, SHARED, make_stand_in_silo_bench, \
    normalise_timestamps, stand_in_env
from loop import evolve, hashes, paths, workspace

EVOLVE_PY = EVOLVER / "loop" / "evolve.py"
DATASET = json.loads((LOOP_FIXTURES / "datasets" / "fixture-20.json").read_text())
TASKS: list[str] = DATASET["tasks"]
NEVER = TASKS[:2]  # the base never passes these in the default scenario; every other task always
SCENARIO_ENV = "DECORUM_FAKE_SCENARIO"
SWEPRO_DIR = str(LOOP_FIXTURES / "swebench-pro")  # the fixture tasks' text (tests/fixtures/README.md)
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]

BASE_CONFIG = {
    "run": {"slug": "r1", "seed": 20261201, "kind": "main", "tier": "full",
            "base_version": "decorum/evolver_silo/versions/v000-silo-base"},
    "datasets": {"evolve": "evolve-20", "validation": "validation-20", "test": "test-30"},
    "backend": "fake",
    "eval": {"mode": "silo", "concurrency_full": 4, "concurrency_sentinel": 1, "concurrency_small": 3, "concurrency_total": 5,
             "retry_infra": 1, "abort_after_invalid": 3, "trial_margin_sec": 600, "fallback_trial_cost_usd": 1.5,
             "lock_path": "<set per test>"},
    "proposer": {"kind": "fake", "model": "fake-proposer", "key_env": "DECORUM_PROPOSER_API_KEY", "timeout_sec": 2700,
                 "repair_timeout_sec": 900, "prices": {}, "fallback_cost_usd": 10.0, "max_usd_per_min": 4.0,
                 "isolation_level": "container",
                 "isolation_accepted": False, "container_image": "none", "api_host": "none"},
    "limits": {"changed_lines": 120, "version_bytes": 12000},  # G0.5 on rulebook.py and wiring.json together
    "surface": {"arm": "both"},  # a candidate may change either file (docs/PRDs/evolver-silo/PLAN.md section 4)
    "gates": {"sentinels_treatment": 2, "sentinels_always": 3, "drift_flips": 2, "drift_rate_min": 0.8,
              "drift_rate_trials": 9, "stall_children": 2, "stall_window_tasks": 1.0, "min_attempts_for_class": 2,
              "leak_span_tokens": 8, "leak_allow_tokens": []},
    "budget": {"run_usd": 1400, "rounds_usd": 530,
               "stage_caps_usd": {"canary": 8, "full": 45, "sentinel": 12, "parent_rerun": 45, "confirm": 12,
                                  "fresh": 45, "noise": 190, "validation_arm": 78, "test_arm": 175.5}},
    "stop": {"max_full_passes": 6, "max_rounds": 12},
    "noise": {"passes": 2},  # enough for classes (k >= 2); Q-E1-11 runs the five passes of the protocol
    "finalists": {"top_k": 2, "validation_passes": 2},
    "test": {"attempts": 3, "arms": ["winner", "base"], "optional_arms": []},  # this arm: winner and base only
    "stats": {"bootstrap_resamples": 10000, "ci_level": 0.95},
    "workspace": {"root": "<set per test>", "keep": False},
    "stage0": {"smoke": True, "gate_timeout_sec": 1800},  # the fake gate stands in for the host's stage 0 check
}

# The base version (docs/PRDs/evolver-silo/PLAN.md section 2): the run's c000 in a test tree, a copy of this arm's own.
BASE_VERSION = "v000-silo-base"
SILO_BASE = EVOLVER / "versions" / BASE_VERSION

# The behaviour signature of the fake proposer's `good` patch (its check_plan.json): the rule it adds blocks a
# finalize; and the scenario activation that makes a fake trial show it exactly once (loop/fake/backend.py
# `activate_summary`).
EXPECTED = {"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 1}
ACTIVATION = {"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 1}
NO_ACTIVATION = {**ACTIVATION, "count": 0}  # the Silo fixture trial has no block; the base stays at 0 (CP-7)

# The base never passes NEVER and always passes the rest; every child passes every task and shows the plan's
# signature, so with the real gates a round of the `good` patch is flagged (fixes NEVER, no loss).
BASE_SCENARIO = {
    "seed": 7,
    "label": "faux",
    "versions": {"*": {"activation": ACTIVATION},
                 BASE_VERSION: {"activation": NO_ACTIVATION,
                                "tasks": {t: {"rewards": [0, 0, 0, 0, 0]} for t in NEVER}}},
}


# The stand-in kernel: no trial of this arm runs it. It is there for `hash kernel` of the tree, the value of the
# tree's `kernel.lock` (docs/PRDs/evolver-silo/PLAN.md decision 4).
STAND_IN_KERNEL = "// stand-in kernel\n"
# What a workspace exports from the tree at the guides commit besides the guides (`workspace.GUIDE_EXPORTS`): this
# arm's `new_version.sh`, the modules it imports and `silo/check_version.py`, copied from this repository.
ARM_EXPORTS = tuple(rel for rel in workspace.GUIDE_EXPORTS if rel != str(paths.GUIDES_REL))
REFERENCE_HASH = "tests/reference_hash.py"  # in the contracts: what the exported `loop/hashes.py` loads


def make_tree(root: Path, *, faux: bool = False) -> Path:
    """A git checkout with the files a run reads (see the module docstring), and what a workspace exports from it
    (02 EA-47, `loop/workspace.py`): at the lock commit `decorum/evolver/contracts` (a stand-in `cli.md` and the real
    reference hash the exported `new_version.sh` needs); at the next commit (HEAD, `guides_commit` at `init`) this
    arm's guides and `kernel.lock`, whose `commit` is the lock commit. `ARM_EXPORTS` (this arm's `new_version.sh`,
    `silo/new_version.py`, `silo/check_version.py` and the two `loop` modules they import) are real copies,
    committed from the first commit on.

    `faux`: the tree also holds this branch's `evaluate.sh` and `collect.py` (with the `loop` and `silo` packages
    they import and the Silo fixture trial) and a copy of the real contracts, so `evaluate.sh --backend faux` runs
    here and records `hash kernel` of this tree, the value of the stand-in `kernel.lock` (`contracts/cli.md`
    section 6.1). The stage 0 check of such a run is the bridge's, in a Silo-Bench checkout: `Env` gives a faux run
    a stand-in one (`conftest.make_stand_in_silo_bench`)."""
    tree = root / "tree"
    decorum = tree / "decorum"
    evolver = decorum / "evolver"  # phase 1's shared files (loop/paths.py SHARED)
    own = decorum / "evolver_silo"  # this arm's files (loop/paths.py OWN)
    (decorum / "kernel" / "src").mkdir(parents=True)
    (decorum / "kernel" / "src" / "main.ts").write_text(STAND_IN_KERNEL)
    (decorum / "kernel" / "package.json").write_text("{}\n")
    (decorum / "kernel" / "package-lock.json").write_text("{}\n")
    (decorum / "prompts").mkdir()
    (decorum / "prompts" / "manager.md").write_text("stand-in prompt\n")
    evolver.mkdir()
    own.mkdir()
    if faux:
        shutil.copytree(SHARED / "contracts", evolver / "contracts",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for f in ("evaluate.sh", "collect.py"):
            shutil.copy2(EVOLVER / f, own / f)
        # the loop package (collect.py imports its hashes and paths) with the bridge's starter it imports (silo/),
        # and the fixture trial the faux backend copies (collect.py SILO_FIXTURE)
        for package in ("loop", "silo"):
            shutil.copytree(EVOLVER / package, own / package,
                            ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"))
        shutil.copytree(LOOP_FIXTURES / "trial-silo", own / "loop" / "tests" / "fixtures" / "trial-silo")
    else:
        (evolver / "contracts" / "tests").mkdir(parents=True)
        (evolver / "contracts" / "cli.md").write_text("# CLI contracts (stand-in of the loop tests)\n")
        shutil.copy2(SHARED / "contracts" / REFERENCE_HASH, evolver / "contracts" / REFERENCE_HASH)
    for rel in ARM_EXPORTS:
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, tree / rel)
    splits = own / "splits"
    splits.mkdir()
    for name in ("evolve-20", "validation-20", "test-30"):
        shutil.copy(LOOP_FIXTURES / "datasets" / "fixture-20.json", splits / f"{name}.json")
    shutil.copytree(SILO_BASE, own / "versions" / BASE_VERSION)
    env = {**os.environ, **GIT_ENV}
    subprocess.run(["git", "init", "-q", "-b", "main", str(tree)], check=True, env=env)

    def commit(message: str) -> str:
        subprocess.run(["git", *GIT_ID, "-C", str(tree), "add", "-A"], check=True, env=env)
        subprocess.run(["git", *GIT_ID, "-C", str(tree), "commit", "-q", "-m", message], check=True, env=env)
        return subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], check=True, env=env, capture_output=True,
                              text=True).stdout.strip()

    lock_commit = commit("kernel and locked evolver files")
    (own / "guides").mkdir()  # this arm's guides: what a workspace exports (loop/workspace.py GUIDE_EXPORTS)
    (own / "guides" / "README.md").write_text("# Silo-Bench guides (stand-in of the loop tests)\n")
    lock = json.loads((FIXTURES / "kernel.lock").read_text())
    lock["kernel_sha256"] = hashes.hash_kernel(decorum)
    lock["commit"] = lock_commit
    (evolver / "kernel.lock").write_text(json.dumps(lock, indent=2) + "\n")
    commit("guides and kernel.lock")
    return tree


def config(root: Path, **sections) -> dict:
    """The test configuration; `sections` overlays whole keys of a section, e.g. `budget={"run_usd": 900}`."""
    cfg = copy.deepcopy(BASE_CONFIG)
    cfg["eval"]["lock_path"] = str(root / "host-lock" / "evaluate.lock")
    cfg["workspace"]["root"] = str(root / "workspaces")
    for section, values in sections.items():
        if isinstance(values, dict) and isinstance(cfg.get(section), dict):
            cfg[section].update(values)
        else:
            cfg[section] = values
    return cfg


def scenario(**overrides) -> dict:
    data = copy.deepcopy(BASE_SCENARIO)
    data.update(overrides)
    return data


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


class Env:
    """One test's tree, configuration and scenario, and the commands on its run. With `monkeypatch` the scenario
    is also set for in-process calls (`evolve`); without it only subprocess calls (`evolve_proc`) see it.

    `faux` (a tree for the real `evaluate.sh --backend faux`): the run's stage 0 check is the bridge's, so the run
    gets a stand-in Silo-Bench checkout at `<root>/silo-bench-stand-in` (`silo_env`), in force for its subprocess
    calls and, with `monkeypatch`, for in-process calls. A run on the fake backend sees no checkout at all."""

    def __init__(self, root: Path, monkeypatch=None, cfg: dict | None = None, scen: dict | None = None,
                 run: str = "r1", faux: bool = False):
        self.root = root
        self.tree = root / "tree" if (root / "tree").exists() else make_tree(root, faux=faux)
        self.config_path = write_yaml(root / "config" / f"{run}.yaml", cfg or config(root))
        self.scenario_path = write_yaml(root / "scenarios" / f"{run}.yaml", scen or scenario())
        self.run_dir = self.tree / "decorum" / "evolver_silo" / "runs" / run
        stand_in = root / "silo-bench-stand-in"
        if faux and not stand_in.exists():
            make_stand_in_silo_bench(stand_in)
        self.silo_env: dict[str, str] = stand_in_env(stand_in) if stand_in.exists() else {}
        if monkeypatch is not None:
            monkeypatch.setenv(SCENARIO_ENV, str(self.scenario_path))
            monkeypatch.setenv("SWEPRO_DIR", SWEPRO_DIR)
            for name, value in self.silo_env.items():
                monkeypatch.setenv(name, value)

    def clone(self, run: str, monkeypatch=None, scen: dict | None = None) -> Env:
        """A copy of this run under another run folder name (so its workspaces are its own)."""
        shutil.copytree(self.run_dir, self.tree / "decorum" / "evolver_silo" / "runs" / run)
        data = scen if scen is not None else yaml.safe_load(self.scenario_path.read_text())
        return Env(self.root, monkeypatch, yaml.safe_load(self.config_path.read_text()), data, run)

    def set_scenario(self, data: dict) -> None:
        write_yaml(self.scenario_path, data)

    def evolve(self, *args: str) -> int:
        """`evolve.py <command> --run <run folder> <args>` in this process."""
        command, *rest = args
        extra = ["--config", str(self.config_path)] if command == "init" else []
        return evolve.main([command, "--run", str(self.run_dir), *extra, *rest])

    def evolve_proc(self, *args: str, scen: dict | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
        """The same as a subprocess, so a fault point can kill it (SIGKILL). `scen` replaces the scenario for this
        call only."""
        path = self.scenario_path
        if scen is not None:
            path = write_yaml(self.root / "scenarios" / f"{self.run_dir.name}-once.yaml", scen)
        command, *rest = args
        argv = [sys.executable, str(EVOLVE_PY), command, "--run", str(self.run_dir), *rest]
        full_env = {**os.environ, SCENARIO_ENV: str(path), "SWEPRO_DIR": SWEPRO_DIR, "PYTHONDONTWRITEBYTECODE": "1",
                    **self.silo_env, **(env or {})}
        return subprocess.run(argv, capture_output=True, text=True, env=full_env, cwd=self.root)

    def state(self) -> dict:
        return json.loads((self.run_dir / "state.json").read_text())

    def spend(self) -> dict:
        return json.loads((self.run_dir / "spend.json").read_text())

    def meta(self, cid: str) -> dict:
        return json.loads((self.run_dir / "candidates" / cid / "meta.json").read_text())

    def decision(self, cid: str) -> dict:
        return json.loads((self.run_dir / "candidates" / cid / "decision.json").read_text())

    def log(self) -> list[dict]:
        path = self.run_dir / "host" / "evolve.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def fingerprints(self) -> list[dict]:
        path = self.run_dir / "host" / "fingerprints.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def calls(self) -> list[dict]:
        return [e for e in self.log() if e["event"] == "call"]


def ready(root: Path, monkeypatch, cfg: dict | None = None, scen: dict | None = None, run: str = "r1") -> Env:
    """A run after `init` and a complete noise run."""
    env = Env(root, monkeypatch, cfg, scen, run)
    assert env.evolve("init") == 0
    assert env.evolve("noise") == 0
    return env


def snapshot(run_dir: Path) -> dict[str, str]:
    """Every file of a run outside `host/` (raw call output, logs and fingerprints, which differ in how often a
    call was made), timestamps and the workspace's baseline commit id normalised: what a killed and resumed run must reproduce byte for byte."""
    files = {}
    for path in sorted(run_dir.rglob("*")):
        rel = path.relative_to(run_dir)
        if path.is_file() and rel.parts[0] != "host" and rel.name != ".lock":
            text = normalise_timestamps(path.read_text(errors="replace"))
            # the workspace's one commit carries the time it was made (EA-47 step 5)
            files[str(rel)] = re.sub(r'"baseline_commit": "[0-9a-f]{40}"', '"baseline_commit": "<commit>"', text)
    return files


def max_cost_flags(calls: list[dict]) -> list[float]:
    return [float(c["command"].split("--max-cost-usd ")[1].split()[0]) for c in calls]
