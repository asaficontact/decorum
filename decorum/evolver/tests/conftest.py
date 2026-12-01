"""Fixtures of the gate tests (P1 05 W6.4). See gate_harness.py for the temporary-tree harness.

- `locked_template`: one locked copy of the repository per session (built once, never modified).
- `tree`: a private copy of that template per test (git history included), so a test may edit and commit freely.
- `real_template`, `real_tree`: the same in real-root mode (this repository's own v000-base as the root, locked with the
  real regeneration of the forum goldens and the corpus); built only when a test asks for it.

This suite never uses skip or xfail: a missing tool is a failure.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gate_harness import Tree, build_locked_tree  # noqa: E402


@pytest.fixture(scope="session")
def locked_template(tmp_path_factory) -> Path:
    base = tmp_path_factory.mktemp("gate-template")
    root = base / "repo"
    build_locked_tree(root, base / "scratch")
    return root


@pytest.fixture
def tree(locked_template, tmp_path) -> Tree:
    root = tmp_path / "repo"
    shutil.copytree(locked_template, root, symlinks=True)
    return Tree(root, tmp_path / "scratch")


@pytest.fixture(scope="session")
def real_template(tmp_path_factory) -> Path:
    base = tmp_path_factory.mktemp("gate-real-template")
    root = base / "repo"
    build_locked_tree(root, base / "scratch", real_root=True)
    return root


@pytest.fixture
def real_tree(real_template, tmp_path) -> Tree:
    root = tmp_path / "repo"
    shutil.copytree(real_template, root, symlinks=True)
    return Tree(root, tmp_path / "scratch")
