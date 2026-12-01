"""The Q-M5-5 checker (check_legacy_jobs.py) on the legacy fixtures: it records a baseline with another tree's viewer,
finds a changed count, a missing job and too few jobs. The real check runs by hand on the machine that holds
base_forum/jobs (git-ignored), against the tag pre-phase1; here the ref is HEAD, which every clone has."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CHECK = HERE / "check_legacy_jobs.py"
sys.path.insert(0, str(HERE.parents[1] / "viewer" / "tests" / "legacy"))
import legacy_snapshots as ls


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CHECK), *args], capture_output=True, text=True, timeout=120)


@pytest.fixture(scope="module")
def jobs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return ls.stage(tmp_path_factory.mktemp("legacy-jobs")) / "pier-jobs"


@pytest.fixture(scope="module")
def recorded(jobs: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[subprocess.CompletedProcess, Path]:
    out = tmp_path_factory.mktemp("baseline") / "counts.json"
    return run("--jobs", str(jobs), "--ref", "HEAD", "--record", str(out), "--min", "1"), out


def test_a_baseline_recorded_at_a_ref_matches_this_viewer_on_every_fixture_job(recorded) -> None:
    p, out = recorded
    assert p.returncode == 0, p.stdout + p.stderr
    base = json.loads(out.read_text())
    assert base["ref"] == "HEAD" and len(base["commit"]) == 40
    assert set(base["jobs"]) == set(ls.jobs())
    assert base["jobs"]["faux-smoke-forum"] == {"passed": 1, "not_passed": 0, "failed": 0, "cost_usd": base["jobs"]["faux-smoke-forum"]["cost_usd"]}
    assert f"{len(ls.jobs())} jobs under" in p.stdout and "every job matches" in p.stdout


def test_a_changed_count_and_a_missing_job_fail(jobs: Path, recorded, tmp_path: Path) -> None:
    base = json.loads(recorded[1].read_text())
    base["jobs"]["faux-smoke-forum"]["passed"] += 1
    base["jobs"]["no-such-job"] = {"passed": 0, "not_passed": 0, "failed": 0, "cost_usd": 0.0}
    f = tmp_path / "tampered.json"
    f.write_text(json.dumps(base))
    p = run("--jobs", str(jobs), "--baseline", str(f), "--min", "1")
    assert p.returncode == 1
    assert "DIFF faux-smoke-forum" in p.stdout and "FAIL faux-smoke-forum: passed 2 -> 1" in p.stdout
    assert "FAIL no-such-job: in the baseline, not listed by this viewer" in p.stdout


def test_too_few_jobs_fail(jobs: Path, recorded, tmp_path: Path) -> None:
    p = run("--jobs", str(jobs), "--baseline", str(recorded[1]))
    assert p.returncode == 1 and f"only {len(ls.jobs())} jobs found (at least 10 are needed)" in p.stdout
    empty = tmp_path / "empty"
    empty.mkdir()
    p = run("--jobs", str(empty), "--baseline", str(recorded[1]), "--min", "1")
    assert p.returncode == 1 and "only 0 jobs found" in p.stdout
    assert run("--jobs", str(tmp_path / "missing")).returncode == 2
