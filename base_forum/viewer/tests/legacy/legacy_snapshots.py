"""Shared by the legacy reader snapshot tests (phase 1 W0.8, Q-M0-6) of the viewer and of the scripts.

The fixtures (fixtures/, built once by build_fixtures.py) are schema 1 trial folders. Each test copies them to a
temporary folder, reads them with a reader (a viewer endpoint, watch.py, summarize.py), and compares the output with
the snapshot saved in snapshots/. A normal run never writes a snapshot; SNAPSHOT_RECORD=1 re-records them all.

What is pinned, so that the same fixtures give the same output on any machine at any time:
  * inputs: every file and folder of the copy gets the same modification time, FIXED_MTIME (2026-11-01T00:00:00Z),
    so the readers' "no new bytes for 10 minutes" checks (stalled trial, live run, fresh Prime coordinator) always
    see a quiet, finished job; the time zone is UTC, because the viewer reads Pier's zone-less job times
    (result.json started_at, finished_at) in the machine's local time; the viewer's named datasets are read from
    fixtures/datasets, not base_forum/tasks/datasets.
  * outputs (normalise): the copy's absolute path becomes <FIXTURES>; the checkout's base_forum path (in the retry
    command the viewer and summarize.py print) becomes <BASE_FORUM>; the "now" of /api/runs and /api/trials (the
    server's clock) becomes <now>. Nothing else is changed.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
SNAPSHOTS = HERE / "snapshots"
BASE_FORUM = HERE.parents[2]
FIXED_MTIME = 1793491200  # 2026-11-01T00:00:00Z
RECORD = os.environ.get("SNAPSHOT_RECORD") == "1"


def jobs() -> list[str]:
    return sorted(p.name for p in (FIXTURES / "pier-jobs").iterdir() if p.is_dir())


def trials() -> list[tuple[str, str]]:
    """(job, trial) for every trial folder, earlier attempts in .attempts/ included."""
    out = []
    for job in jobs():
        d = FIXTURES / "pier-jobs" / job
        for t in sorted([*d.iterdir(), *((d / ".attempts").iterdir() if (d / ".attempts").is_dir() else [])]):
            if t.is_dir() and (t / "config.json").is_file():
                out.append((job, t.name))
    return out


def stage(dest: Path) -> Path:
    """A copy of the fixtures with every modification time set to FIXED_MTIME; returns its folder."""
    root = dest / "legacy"
    shutil.copytree(FIXTURES, root)
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in [*filenames, *dirnames]:
            os.utime(Path(dirpath) / name, (FIXED_MTIME, FIXED_MTIME))
    os.utime(root, (FIXED_MTIME, FIXED_MTIME))
    return root


def normalise(text: str, root: Path) -> str:
    for p in sorted({str(root), str(root.resolve())}, key=len, reverse=True):
        text = text.replace(p, "<FIXTURES>")
    for p in sorted({str(BASE_FORUM), str(BASE_FORUM.resolve())}, key=len, reverse=True):
        text = text.replace(p, "<BASE_FORUM>")
    return text


def normalise_now(obj: object) -> object:
    if isinstance(obj, dict) and "now" in obj:
        return {**obj, "now": "<now>"}
    return obj


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")


def check_json(kind: str, name: str, actual: object) -> None:
    path = SNAPSHOTS / kind / f"{name}.json"
    text = json.dumps(actual, indent=1, ensure_ascii=False) + "\n"
    if RECORD:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return
    assert path.is_file(), f"no snapshot {path.relative_to(HERE)}; record it with SNAPSHOT_RECORD=1"
    expected = json.loads(path.read_text())
    if actual != expected:
        raise AssertionError(_diff(path, path.read_text(), text))


def check_text(kind: str, name: str, actual: str) -> None:
    path = SNAPSHOTS / kind / f"{name}.txt"
    if RECORD:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual)
        return
    assert path.is_file(), f"no snapshot {path.relative_to(HERE)}; record it with SNAPSHOT_RECORD=1"
    expected = path.read_text()
    if actual != expected:
        raise AssertionError(_diff(path, expected, actual))


def check_complete(kind: str, names: set[str], suffix: str) -> None:
    """The snapshot folder holds exactly the snapshots the tests make (a recording removes the others)."""
    d = SNAPSHOTS / kind
    have = {p.name for p in d.glob(f"*{suffix}")} if d.is_dir() else set()
    want = {n + suffix for n in names}
    if RECORD:
        for extra in have - want:
            (d / extra).unlink()
        return
    assert have == want, f"snapshots/{kind}: missing {sorted(want - have)}, unexpected {sorted(have - want)}"


def _diff(path: Path, expected: str, actual: str) -> str:
    lines = list(difflib.unified_diff(expected.splitlines(), actual.splitlines(), "snapshot", "now", lineterm="", n=2))
    more = f"\n... {len(lines) - 80} more diff lines" if len(lines) > 80 else ""
    return (f"{path.relative_to(HERE)} differs from the reader's output (SNAPSHOT_RECORD=1 re-records, only for an "
            f"intended change):\n" + "\n".join(lines[:80]) + more)
