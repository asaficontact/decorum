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
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
# This clone (docs/PRDs/evolver-prompt/PLAN.md 4.1) and the rules Evolver, whose phase 1 files it shares (loop/paths.py).
EVOLVER = REPO_ROOT / "decorum" / "evolver_prompt"
SHARED = REPO_ROOT / "decorum" / "evolver"
CONTRACTS = SHARED / "contracts"
FIXTURES = CONTRACTS / "fixtures"
LOOP_FIXTURES = Path(__file__).resolve().parent / "fixtures"
PHASE1_JOBS = Path(os.environ.get("DECORUM_PHASE1_JOBS", "/Users/tawab/Projects/decorum-phase1-jobs"))
PHASE1_SUMMARY = Path(os.environ.get("DECORUM_PHASE1_SUMMARY",
                                     "/Users/tawab/Projects/decorum-phase1-notes/base1-hard20-results.md"))

# The import root of the loop package (`from loop import archive`); see loop/__init__.py. Never loop/ itself.
import sys  # noqa: E402

if str(EVOLVER) not in sys.path:
    sys.path.insert(0, str(EVOLVER))

# Environment variables that would let a free test reach a paid model. Their presence is a failure.
TRIAL_MODEL_KEYS = (
    "MOONSHOT_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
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
        ("needs_prime", "needs phase 1 Prime launcher support (notice P1-N1); deselected unless DECORUM_PRIME_SUPPORT=1"),
        ("needs_phase1_jobs", "reads phase 1's base-1 job folders (loop/replay.py defaults); deselected when absent"),
    ):
        config.addinivalue_line("markers", f"{name}: {text}")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect (never skip) `needs_prime` tests until phase 1's Prime launcher support lands.

    Phase 1 notice P1-N1 (2026-12-01, docs/PRDs/status/phase1.md): the `run_prime.py` obligations of
    `contracts/cli.md` section 7 arrive after one evolution run works locally, not at `phase1-m3`. Set
    DECORUM_PRIME_SUPPORT=1 once that support is merged; test_all.sh needs no change.
    """
    if not (PHASE1_JOBS.is_dir() and PHASE1_SUMMARY.is_file()):  # try-proposer.sh's input data, on the owner's host
        _deselect(config, items, "needs_phase1_jobs")
    if os.environ.get("DECORUM_PRIME_SUPPORT") == "1":
        return
    held = [item for item in items if item.get_closest_marker("needs_prime")]
    if held:
        config.hook.pytest_deselected(items=held)
        items[:] = [item for item in items if not item.get_closest_marker("needs_prime")]


def _deselect(config: pytest.Config, items: list[pytest.Item], marker: str) -> None:
    held = [item for item in items if item.get_closest_marker(marker)]
    if held:
        config.hook.pytest_deselected(items=held)
        items[:] = [item for item in items if not item.get_closest_marker(marker)]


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
    """An empty run folder, as `decorum/evolver_prompt/runs/<run-id>/` would be."""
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


def _restore_write(top: Path) -> None:
    """Give every folder under `top` back its owner's rwx bits, never through a link. pytest deletes the base
    temporary folders of older sessions (renamed `garbage-*` first) and cannot delete a read-only tree, so without this
    every read-only workspace a test leaves stays on disk for good."""
    stack = [str(top)]
    while stack:
        d = stack.pop()
        try:
            mode = os.lstat(d).st_mode
            if not stat.S_ISDIR(mode):
                continue
            if mode & stat.S_IRWXU != stat.S_IRWXU:
                os.chmod(d, stat.S_IMODE(mode) | stat.S_IRWXU)
            with os.scandir(d) as entries:
                stack.extend(e.path for e in entries if e.is_dir(follow_symlinks=False))
        except OSError:
            continue


@pytest.fixture(autouse=True)
def _tmp_path_writable_after_the_test(request: pytest.FixtureRequest):
    """After each test that used `tmp_path` (directly or through a fixture), its tree is made writable again, so a
    session that is killed later (no `pytest_sessionfinish`) leaves only trees pytest can delete itself."""
    yield
    tmp = request.node.funcargs.get("tmp_path") if hasattr(request.node, "funcargs") else None
    if isinstance(tmp, Path):
        _restore_write(tmp)


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Workspaces are read-only outside their four writable folders (02 EA-47 step 7), so a run a test leaves behind
    (a hold, a failure, a kill) would leave folders pytest cannot delete. At the end of the session every
    `workspaces/` folder under the base temporary folder is removed through `workspace.remove_path`, and what is
    left (module-scoped fixtures' trees, a removal that failed) is made writable."""
    factory = getattr(session.config, "_tmp_path_factory", None)
    try:
        base = factory.getbasetemp() if factory is not None else None
    except (OSError, ValueError):
        base = None
    if base is None or not base.is_dir():
        return
    from loop import workspace

    for top, dirs, _ in os.walk(base):
        for name in [d for d in dirs if d == "workspaces"]:
            dirs.remove(name)
            try:
                workspace.remove_path(Path(top) / name)
            except (OSError, workspace.WorkspaceError):
                pass
    _restore_write(base)
