"""The Decorum side of the bridge to Silo-Bench: how a command of `src/decorum_bridge.py` is started.

The Silo-Bench checkout is `paths.silo_bench_dir()` (`SILO_BENCH_DIR`, else the folder this repository was cloned
into). Its Python is `SILO_PYTHON` (a command line, e.g. `/work/silo-bench/.venv/bin/python`), else the checkout's
own `.venv/bin/python`, else `uv run --project <checkout> python`. Standard library only.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

OWN = Path(__file__).resolve().parents[1]
if str(OWN) not in sys.path:
    sys.path.insert(0, str(OWN))

from loop import paths  # noqa: E402

MODULE = "src.decorum_bridge"
HASH_TIMEOUT_SEC = 120


class BridgeError(RuntimeError):
    """The bridge could not be started, or a command of it that must succeed did not."""


def python_argv(env: Mapping[str, str] = os.environ) -> list[str]:
    """The command that runs Python with Silo-Bench's packages."""
    if env.get("SILO_PYTHON"):
        return shlex.split(env["SILO_PYTHON"])
    silo = paths.silo_bench_dir(env)
    venv = silo / ".venv" / "bin" / "python"
    if venv.is_file():
        return [str(venv)]
    return ["uv", "run", "--project", str(silo), "python"]


def argv(command: str, *args: str, env: Mapping[str, str] = os.environ) -> list[str]:
    return [*python_argv(env), "-m", MODULE, command, *args]


def child_env(env: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The environment of a bridge command: the caller's, with no bytecode written into the Silo-Bench checkout."""
    return {**env, "PYTHONDONTWRITEBYTECODE": "1"}


def run(command: str, *args: str, env: Mapping[str, str] = os.environ, timeout: float | None = None,
        ) -> subprocess.CompletedProcess:
    """Run one bridge command in the Silo-Bench checkout and return it (never raises on a non-zero exit)."""
    try:
        return subprocess.run(argv(command, *args, env=env), cwd=paths.silo_bench_dir(env), env=child_env(env),
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout)
    except (OSError, paths.SiloBenchMissing) as e:
        raise BridgeError(str(e)) from None
    except subprocess.TimeoutExpired:
        raise BridgeError(f"the bridge command {command} did not end within {timeout} s") from None


def engine_hash(env: Mapping[str, str] = os.environ) -> str:
    """The hash of the Silo-Bench engine the trials run on (`src.decorum_bridge hash`)."""
    done = run("hash", env=env, timeout=HASH_TIMEOUT_SEC)
    value = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    if done.returncode != 0 or len(value) != 64:
        raise BridgeError(f"the bridge's hash command failed (exit {done.returncode}): {done.stderr.strip()[-400:]}")
    return value
