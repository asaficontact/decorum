"""Q-M0-6 (phase 1 W0.8), the scripts half: watch.py and summarize.py over the legacy (schema 1) fixtures give the
saved output.

The fixtures and snapshots live with the viewer's (base_forum/viewer/tests/legacy/); what is pinned or normalised is
described in legacy_snapshots.py there. For every fixture job: `watch.py <job> --once`, `watch.py <job> --once
--quiet` and `summarize.py <job>`, run as the command line runs them; the snapshot holds the exit code, stdout and
stderr. SNAPSHOT_RECORD=1 re-records the snapshots; a normal run never writes them.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS.parent / "viewer" / "tests" / "legacy"))
import legacy_snapshots as ls

RUNS = [
    (kind, job, args)
    for job in ls.jobs()
    for kind, args in (("watch", ["watch.py", "{job}", "--once"]), ("watch-quiet", ["watch.py", "{job}", "--once", "--quiet"]),
                       ("summarize", ["summarize.py", "{job}"]))  # fmt: skip
]


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return ls.stage(tmp_path_factory.mktemp("legacy-scripts"))


def run(root: Path, argv: list[str]) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("NO_COLOR", "TZ")} | {"NO_COLOR": "1", "TZ": "UTC", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, str(SCRIPTS / argv[0]), *argv[1:]], capture_output=True, text=True, env=env, cwd=root, timeout=60)
    shown = " ".join(["python3", f"<BASE_FORUM>/scripts/{argv[0]}", *argv[1:]])
    return f"$ {shown}\nexit {p.returncode}\n--- stdout\n{p.stdout}--- stderr\n{p.stderr}"


@pytest.mark.parametrize("kind,job,args", RUNS, ids=[f"{k}-{j}" for k, j, _ in RUNS])
def test_each_script_gives_its_saved_output_for_the_legacy_fixtures(root: Path, kind: str, job: str, args: list[str]) -> None:
    out = run(root, [a.replace("{job}", str(root / "pier-jobs" / job)) for a in args])
    ls.check_text(kind, job, ls.normalise(out, root))


@pytest.mark.parametrize("kind", ["watch", "watch-quiet", "summarize"])
def test_every_script_snapshot_is_made_by_a_run(kind: str) -> None:
    ls.check_complete(kind, {j for k, j, _ in RUNS if k == kind}, ".txt")
