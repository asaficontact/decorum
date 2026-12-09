"""Where the Silo-Bench Evolver's files are: its own folder, what it shares with the rules Evolver, and Silo-Bench.

The Silo-Bench Evolver (`decorum/evolver_silo/`, docs/PRDs/evolver-silo/PLAN.md) is a clone of the Evolver's team
code, retargeted from the Decorum kernel on SWE-bench Pro to team runs of Silo-Bench. Every path the clone reads or
writes is built here, so the arms never mix:

- OWN (`decorum/evolver_silo`): this code, `evaluate.sh`, `collect.py`, `new_version.sh` (a Silo version folder
  holds `rulebook.py`, `wiring.json` and `manifest.json`), `silo/` (the launcher and the bridge to Silo-Bench),
  `versions/`, `guides/`, and the git-ignored `runs/`, `splits/`, `results/` and `tasks/`.
- SHARED (`decorum/evolver`, phase 1's files, hash-locked or not copied): `kernel.lock` and `contracts/` (the
  `results.json`, `check-result.json` and manifest formats). The kernel hash stays the lock on the Decorum tree a
  run was made with; no trial of this arm runs the kernel.
- Silo-Bench itself is a separate checkout (`silo_bench_dir`): `SILO_BENCH_DIR`, else the folder this repository
  was cloned into when that is a Silo-Bench checkout with `src/decorum_bridge.py`.

Each helper takes an optional `tree` (a checkout root, e.g. a run's tree or a workspace's repo); without one it is
the tree this module lies in. The `*_REL` constants are the same paths relative to a tree (git paths).
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

OWN_REL = PurePosixPath("decorum/evolver_silo")
SHARED_REL = PurePosixPath("decorum/evolver")

OWN = Path(__file__).resolve().parents[1]
TREE = OWN.parents[1]
SHARED = TREE / SHARED_REL

# Own files, relative to a tree.
RUNS_REL = OWN_REL / "runs"
SPLITS_REL = OWN_REL / "splits"
RESULTS_REL = OWN_REL / "results"
EVALUATE_SH_REL = OWN_REL / "evaluate.sh"
SPLITS_LOCK_REL = SPLITS_REL / "splits.lock.json"

# Shared files (phase 1's), relative to a tree.
KERNEL_LOCK_REL = SHARED_REL / "kernel.lock"
CONTRACTS_REL = SHARED_REL / "contracts"
CHECK_SH_REL = SHARED_REL / "check.sh"
NEW_VERSION_SH_REL = OWN_REL / "new_version.sh"  # own: a Silo version folder is not a kernel version folder
GUIDES_REL = OWN_REL / "guides"  # this arm's own guides (the rules Evolver's guides are not exported)
REFERENCE_REL = GUIDES_REL  # no separate reference pages: the guides carry the rule and wiring formats
SILO_REL = OWN_REL / "silo"  # the launcher (run_silo.py) and the bridge to the Silo-Bench checkout
VERSIONS_REL = OWN_REL / "versions"
TASKS_REL = OWN_REL / "tasks"  # git-ignored: one folder per instance (instruction.md, instance.json)

# A Silo version folder (docs/PRDs/evolver-silo/PLAN.md section 2): what `hash version` covers, and the manifest.
RULEBOOK = "rulebook.py"
WIRING = "wiring.json"
MANIFEST = "manifest.json"
VERSION_ENTRIES = (RULEBOOK, WIRING)
BRIDGE = PurePosixPath("src/decorum_bridge.py")  # in the Silo-Bench checkout
HOOK_REQUESTS_REL = SHARED_REL / "hook-requests"

# The name parts of a run folder's parents: <tree>/decorum/evolver_silo/runs/<id>.
RUN_PARENTS = ("runs", OWN_REL.name, OWN_REL.parent.name)


def _tree(tree: str | os.PathLike | None) -> Path:
    return TREE if tree is None else Path(tree)


def own(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / OWN_REL


def shared(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / SHARED_REL


def runs(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / RUNS_REL


def splits(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / SPLITS_REL


def results(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / RESULTS_REL


def evaluate_sh(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / EVALUATE_SH_REL


def kernel_lock(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / KERNEL_LOCK_REL


def contracts(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / CONTRACTS_REL


def check_sh(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / CHECK_SH_REL


def new_version_sh(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / NEW_VERSION_SH_REL


def silo(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / SILO_REL


def versions(tree: str | os.PathLike | None = None) -> Path:
    return _tree(tree) / VERSIONS_REL


def tasks(tree: str | os.PathLike | None = None, env: "os._Environ[str] | dict[str, str]" = os.environ) -> Path:
    """The folder holding `<task id>/instruction.md` and `<task id>/instance.json`: `SILO_TASKS_DIR`, else this
    arm's git-ignored `tasks/`."""
    return Path(env["SILO_TASKS_DIR"]).expanduser() if env.get("SILO_TASKS_DIR") else _tree(tree) / TASKS_REL


class SiloBenchMissing(RuntimeError):
    """No Silo-Bench checkout with the bridge could be found."""


def silo_bench_dir(env: "os._Environ[str] | dict[str, str]" = os.environ) -> Path:
    """The Silo-Bench checkout the trials run in: `SILO_BENCH_DIR`, else the folder that holds this repository
    (Decorum cloned inside the Silo-Bench checkout). It must hold `src/decorum_bridge.py`."""
    named = env.get("SILO_BENCH_DIR")
    candidates = [Path(named).expanduser()] if named else [TREE.parent, TREE.parent / "silo-bench"]
    for candidate in candidates:
        if (candidate / BRIDGE).is_file():
            return candidate.resolve()
    where = named or " or ".join(str(c) for c in candidates)
    raise SiloBenchMissing(f"no Silo-Bench checkout with {BRIDGE} at {where}: set SILO_BENCH_DIR to the checkout "
                           "that holds the Decorum bridge")
