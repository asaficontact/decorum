"""The `six_rounds` scenario run (07 Q-E2-14, Q-E3-1, Q-E3-4 to Q-E3-6): init, a 5-pass noise run and six rounds,
as subprocesses, in a tree of its own."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from conftest import EVOLVER
from e1_support import GIT_ENV, Env, config

SIX_ROUNDS = yaml.safe_load((EVOLVER / "loop" / "fake" / "scenarios" / "six_rounds.yaml").read_text())
OUTCOMES = {"c001": "flagged", "c002": "rejected:leak_task_id", "c003": "rejected:canary_no_activation",
            "c004": "rejected:fix_not_repeated", "c005": "void:treatment_unscored", "c006": "flagged"}


def head(tree: Path) -> str:
    sha = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True,
                         env=GIT_ENV | {"PATH": "/usr/bin:/bin"}).stdout.strip()
    assert len(sha) == 40, sha
    return sha


def six_rounds(root: Path, run: str = "r1") -> Env:
    env = Env(root, None, config(root, stop={"max_rounds": 6}, noise={"passes": 5}), SIX_ROUNDS, run=run)
    for command in ("init", "noise", "run"):
        done = env.evolve_proc(command, *(["--config", str(env.config_path)] if command == "init" else []))
        assert done.returncode == 0, (command, done.stdout[-2000:], done.stderr)
    return env
