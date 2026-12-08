"""Where the prompt Evolver's files are: its own folder, and what it still shares with the rules Evolver.

The prompt Evolver (`decorum/evolver_prompt/`, docs/PRDs/evolver-prompt/PLAN.md section 4) is a clone of the rules
Evolver's team code (`decorum/evolver/`). Every path the clone reads or writes is built here, so the two never mix:

- OWN (`decorum/evolver_prompt`): this code, `evaluate.sh`, `collect.py`, the git-ignored `runs/`, `splits/` and
  `results/`.
- SHARED (`decorum/evolver`, phase 1's files, hash-locked or not copied): `kernel.lock`, `contracts/`, `check.sh`,
  `new_version.sh`, `hook-requests/`. The guides are the clone's own (`decorum/evolver_prompt/guides/`).

Each helper takes an optional `tree` (a checkout root, e.g. a run's tree or a workspace's repo); without one it is
the tree this module lies in. The `*_REL` constants are the same paths relative to a tree (git paths).
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

OWN_REL = PurePosixPath("decorum/evolver_prompt")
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
NEW_VERSION_SH_REL = SHARED_REL / "new_version.sh"
GUIDES_REL = OWN_REL / "guides"  # the prompt surface's own guides (the rules Evolver's guides are not exported)
REFERENCE_REL = GUIDES_REL  # no separate reference pages: the guides point at the kernel and prompt sources
HOOK_REQUESTS_REL = SHARED_REL / "hook-requests"

# The name parts of a run folder's parents: <tree>/decorum/evolver_prompt/runs/<id>.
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
