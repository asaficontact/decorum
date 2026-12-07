"""Shared pytest set-up for the Evolver's free tests (E0, WE0.4; docs/PRDs/phase-2-evolver/07-test-plan.md section 2).

- Markers `needs_m3`, `needs_m4`, `needs_m6a` (a test that needs that phase 1 tag) and `sim_full` (the full
  simulation). `base_forum/scripts/test_all.sh` deselects them; deselected is not skipped. This suite never uses
  `skip` or `xfail`.
- An autouse guard: any outbound socket, and any trial-model key in the environment, fails the test.
- The Silo-Bench checkout is hidden for the whole session (`hide_silo_bench`, at import, so that module-scoped
  fixtures see the same as tests do): this repository may or may not lie inside one, and a free test behaves the
  same either way. Only a test with the marker `needs_silo_bench` gets the operator's values back
  (`_silo_bench_checkout`). A test that needs the stage 0 check of a real backend without Silo-Bench builds a
  stand-in checkout (`make_stand_in_silo_bench`, the fixture `stand_in_silo_bench`).
- Fixtures: the repository root, the contracts folder, temporary run folders and git repositories, and a
  timestamp normaliser for comparing files.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
# This clone (docs/PRDs/evolver-prompt/PLAN.md 4.1) and the rules Evolver, whose phase 1 files it shares (loop/paths.py).
EVOLVER = REPO_ROOT / "decorum" / "evolver_silo"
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
    "SILO_API_KEY",  # the key of the team's model server (silo/run_silo.py)
)
# What names the Silo-Bench checkout, its Python and the task folders to this arm's code (loop/paths.py,
# silo/bridge.py). Only a test with the marker `needs_silo_bench` sees the operator's values.
NO_SILO_BENCH = "/nonexistent/decorum-evolver-silo-tests/no-silo-bench-checkout"
SILO_ENV = ("SILO_BENCH_DIR", "SILO_PYTHON", "SILO_TASKS_DIR")
OPERATOR_SILO_ENV = {name: os.environ[name] for name in SILO_ENV if name in os.environ}
STAND_IN_BRIDGE = LOOP_FIXTURES / "silo-bench-stand-in" / "decorum_bridge.py"
STAND_IN_ENGINE_HASH = "5170" * 16  # what the stand-in bridge's `hash` prints (its ENGINE_HASH)


def hide_silo_bench(environ=os.environ) -> None:
    """`SILO_BENCH_DIR` names a folder that does not exist, so `paths.silo_bench_dir` raises `SiloBenchMissing` and
    `workspace.find_silo_bench` finds none, whether or not this repository was cloned into a Silo-Bench checkout;
    `SILO_PYTHON` and `SILO_TASKS_DIR` are unset."""
    for name in SILO_ENV:
        environ.pop(name, None)
    environ["SILO_BENCH_DIR"] = NO_SILO_BENCH


hide_silo_bench()  # for the whole session: a module-scoped fixture runs before any function-scoped guard


def pytest_configure(config: pytest.Config) -> None:
    for name, text in (
        ("needs_m3", "needs tag phase1-m3; deselected by test_all.sh until the tag is an ancestor of HEAD"),
        ("needs_m4", "needs tag phase1-m4; deselected by test_all.sh until the tag is an ancestor of HEAD"),
        ("needs_m6a", "needs tag phase1-m6a; deselected by test_all.sh until the tag is an ancestor of HEAD"),
        ("sim_full", "the full simulation and MDE; run by hand (07-test-plan.md section 2)"),
        ("needs_phase1_jobs", "reads phase 1's base-1 job folders (loop/replay.py defaults); deselected when absent"),
        ("needs_silo_bench", "runs Silo-Bench's bridge (no model): deselected unless a Silo-Bench checkout with "
                             "src/decorum_bridge.py is found (SILO_BENCH_DIR, else the folder this repository was "
                             "cloned into) and its Python is named (SILO_PYTHON, else the checkout's .venv)"),
    ):
        config.addinivalue_line("markers", f"{name}: {text}")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect (never skip) the tests whose inputs this host lacks: phase 1's job folders, a Silo-Bench checkout.
    This arm has no Prime backend, so no test waits for one."""
    if not (PHASE1_JOBS.is_dir() and PHASE1_SUMMARY.is_file()):  # try-proposer.sh's input data, on the owner's host
        _deselect(config, items, "needs_phase1_jobs")
    if not silo_bench_available():
        _deselect(config, items, "needs_silo_bench")


def silo_bench_available() -> bool:
    """A Silo-Bench checkout with the bridge, and a Python for it that needs no download (`uv run` would make a
    `.venv` in the checkout, which a test must not do)."""
    from loop import paths

    try:
        silo = paths.silo_bench_dir(OPERATOR_SILO_ENV)  # what the operator's environment names, not the hidden one
    except paths.SiloBenchMissing:
        return False
    return bool(OPERATOR_SILO_ENV.get("SILO_PYTHON")) or (silo / ".venv" / "bin" / "python").is_file()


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


@pytest.fixture(autouse=True)
def _silo_bench_checkout(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test with the marker `needs_silo_bench` runs with the operator's `SILO_BENCH_DIR`, `SILO_PYTHON` and
    `SILO_TASKS_DIR` (unset where the operator set none, so the folder this repository was cloned into is found).
    Every other test starts from the hidden state (`hide_silo_bench`), whatever an earlier test left; the processes
    it starts with this environment see the same. A test sets what it needs over this (`monkeypatch`, or the
    fixture `stand_in_silo_bench`)."""
    for name in SILO_ENV:
        monkeypatch.delenv(name, raising=False)
    if request.node.get_closest_marker("needs_silo_bench"):
        for name, value in OPERATOR_SILO_ENV.items():
            monkeypatch.setenv(name, value)
    else:
        monkeypatch.setenv("SILO_BENCH_DIR", NO_SILO_BENCH)


def make_stand_in_silo_bench(dest: Path) -> Path:
    """A stand-in Silo-Bench checkout at `dest`: `src/decorum_bridge.py` is the stand-in bridge of the fixtures
    (`check` and `hash`; `fixtures/silo-bench-stand-in/decorum_bridge.py` says what it answers), and every
    reference source a workspace copies (`workspace.SILO_REFERENCE`) is a one-line stand-in. No Silo-Bench code."""
    import sys

    from loop import paths, workspace

    for rel in workspace.SILO_REFERENCE:
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        (dest / rel).write_text(f"# stand-in of Silo-Bench's {rel} (loop tests)\n")
    (dest / "src" / "__init__.py").write_text("")
    shutil.copyfile(STAND_IN_BRIDGE, dest / paths.BRIDGE)
    return dest


def stand_in_env(checkout: Path) -> dict[str, str]:
    """The environment that makes this arm's code use the stand-in checkout: it, and this Python to run its bridge."""
    import sys

    return {"SILO_BENCH_DIR": str(checkout), "SILO_PYTHON": sys.executable}


@pytest.fixture
def stand_in_silo_bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in Silo-Bench checkout, in force for this test and the processes it starts."""
    checkout = make_stand_in_silo_bench(tmp_path / "silo-bench-stand-in")
    for name, value in stand_in_env(checkout).items():
        monkeypatch.setenv(name, value)
    return checkout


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
    """An empty run folder, as `decorum/evolver_silo/runs/<run-id>/` would be."""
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
