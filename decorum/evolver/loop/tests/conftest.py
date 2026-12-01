"""Shared pytest set-up for the Evolver's free tests (E0, WE0.4; docs/PRDs/phase-2-evolver/07-test-plan.md section 2).

- Markers `needs_m3`, `needs_m4`, `needs_m6a` (a test that needs that phase 1 tag) and `sim_full` (the full
  simulation). `base_forum/scripts/test_all.sh` deselects them; deselected is not skipped. This suite never uses
  `skip` or `xfail`.
- An autouse guard: any outbound socket, and any trial-model key in the environment, fails the test.
- Fixtures: the repository root, the contracts folder, temporary run folders and git repositories, and a
  timestamp normaliser for comparing files.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
EVOLVER = REPO_ROOT / "decorum" / "evolver"
CONTRACTS = EVOLVER / "contracts"
FIXTURES = CONTRACTS / "fixtures"
LOOP_FIXTURES = Path(__file__).resolve().parent / "fixtures"

# The import root of the loop package (`from loop import archive`); see loop/__init__.py. Never loop/ itself.
import sys  # noqa: E402

if str(EVOLVER) not in sys.path:
    sys.path.insert(0, str(EVOLVER))

# Environment variables that would let a free test reach a paid model. Their presence is a failure.
TRIAL_MODEL_KEYS = (
    "MOONSHOT_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "PRIME_API_KEY",
)


def pytest_configure(config: pytest.Config) -> None:
    for name, text in (
        ("needs_m3", "needs tag phase1-m3; deselected by test_all.sh until the tag is an ancestor of HEAD"),
        ("needs_m4", "needs tag phase1-m4; deselected by test_all.sh until the tag is an ancestor of HEAD"),
        ("needs_m6a", "needs tag phase1-m6a; deselected by test_all.sh until the tag is an ancestor of HEAD"),
        ("sim_full", "the full simulation and MDE; run by hand (07-test-plan.md section 2)"),
    ):
        config.addinivalue_line("markers", f"{name}: {text}")


@pytest.fixture(autouse=True)
def _no_network_no_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    present = [k for k in TRIAL_MODEL_KEYS if os.environ.get(k)]
    if present:
        pytest.fail(f"a free test must not run with a model key in the environment: {', '.join(present)}")

    def refuse(*_args, **_kwargs):
        raise AssertionError("a free test opened an outbound network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def contracts_dir() -> Path:
    return CONTRACTS


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def loop_fixtures_dir() -> Path:
    return LOOP_FIXTURES


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    """An empty run folder, as `decorum/evolver/runs/<run-id>/` would be."""
    d = tmp_path / "runs" / "test-run"
    d.mkdir(parents=True)
    return d


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """An empty git repository with one commit, isolated from the user's git configuration."""
    d = tmp_path / "repo"
    d.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    ident = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True, env=env)
    (d / "README").write_text("test repository\n")
    subprocess.run(["git", *ident, "-C", str(d), "add", "README"], check=True, env=env)
    subprocess.run(["git", *ident, "-C", str(d), "commit", "-q", "-m", "init"], check=True, env=env)
    return d


_ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def normalise_timestamps(text: str) -> str:
    """Replace every ISO 8601 timestamp by a fixed token, so files that differ only in time compare equal."""
    return _ISO_TIME.sub("<TIME>", text)


@pytest.fixture
def normalise() -> object:
    return normalise_timestamps
