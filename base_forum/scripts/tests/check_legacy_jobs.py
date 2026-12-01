#!/usr/bin/env python3
"""Q-M5-5 (phase 1): the viewer reports the same counts for every real legacy job as the viewer of tag pre-phase1.

    python3 base_forum/scripts/tests/check_legacy_jobs.py                                # base_forum/jobs vs pre-phase1
    python3 base_forum/scripts/tests/check_legacy_jobs.py --jobs /path/to/jobs --record counts.json   # keep the baseline
    python3 base_forum/scripts/tests/check_legacy_jobs.py --jobs /path/to/jobs --baseline counts.json # compare with it

For every job the viewer lists under --jobs, it compares the counts the viewer of this checkout reports (passed, not
passed, failed, and the cost) with the counts recorded by the viewer at --ref (default the tag pre-phase1). The
baseline is recorded by running that tag's own base_forum/viewer/forum_view.py (taken with `git archive`, never
checked out) over the same jobs; --record keeps it in a file and --baseline compares with a kept file instead of
recording again. It fails when the counts of any job differ, when a job is in only one of the two, and when fewer
than --min jobs (default 10) are found.

The job folders are only read. They are git-ignored, so this runs on the machine that holds them and is not part of
test_all.sh (pytest does not collect this file; test_check_legacy_jobs.py tests the checker on the legacy fixtures).
Exit 0 when every job matches, 1 when not, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE_FORUM = HERE.parents[1]
REPO = BASE_FORUM.parent
COUNTS = ("passed", "not_passed", "failed")


def counts(viewer_dir: Path, jobs: Path) -> dict[str, dict]:
    """job -> {passed, not_passed, failed, cost_usd}, as the viewer in viewer_dir reports them for the jobs folder."""
    sys.path.insert(0, str(viewer_dir))
    import forum_view

    out = {}
    for r in forum_view.Store([jobs.resolve()]).runs():
        out[r["job"]] = {**{k: r["counts"].get(k, 0) for k in COUNTS}, "cost_usd": round(float(r.get("cost_usd") or 0.0), 4)}
    return out


def dump_with(viewer_dir: Path, jobs: Path) -> dict[str, dict]:
    """counts() run in a fresh interpreter (the viewer module of one tree per process)."""
    p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--dump", str(viewer_dir), "--jobs", str(jobs)],
                       capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "TZ": "UTC"})  # fmt: skip
    if p.returncode != 0:
        raise SystemExit(f"check_legacy_jobs: the viewer in {viewer_dir} failed:\n{p.stderr}")
    return json.loads(p.stdout)


def record(ref: str, jobs: Path) -> dict:
    """The counts the viewer of git ref `ref` reports, with the commit it resolved to."""
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", f"{ref}^{{commit}}"], capture_output=True, text=True)
    if commit.returncode != 0:
        raise SystemExit(f"check_legacy_jobs: no git ref {ref!r} in {REPO} (fetch the tags: git fetch --tags)")
    tar = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", commit.stdout.strip(), "base_forum/viewer", "base_forum/scripts"],
                         capture_output=True, check=True)  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="check-legacy-jobs-") as tmp:
        with tarfile.open(fileobj=BytesIO(tar.stdout)) as t:
            t.extractall(tmp, filter="data")
        jobs_counts = dump_with(Path(tmp) / "base_forum" / "viewer", jobs)
    return {"ref": ref, "commit": commit.stdout.strip(), "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "jobs": jobs_counts}


def compare(baseline: dict[str, dict], now: dict[str, dict], minimum: int) -> list[str]:
    """Every difference, as a line; empty when the two agree on every job and there are enough jobs."""
    problems = []
    for job in sorted(set(baseline) | set(now)):
        if job not in now:
            problems.append(f"{job}: in the baseline, not listed by this viewer")
        elif job not in baseline:
            problems.append(f"{job}: listed by this viewer, not in the baseline (record it again)")
        elif baseline[job] != now[job]:
            diff = ", ".join(f"{k} {baseline[job].get(k)} -> {now[job].get(k)}" for k in (*COUNTS, "cost_usd") if baseline[job].get(k) != now[job].get(k))
            problems.append(f"{job}: {diff}")
    if len(now) < minimum:
        problems.append(f"only {len(now)} jobs found (at least {minimum} are needed)")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", type=Path, default=BASE_FORUM / "jobs", help="the jobs folder (default base_forum/jobs)")
    ap.add_argument("--ref", default="pre-phase1", help="the git ref whose viewer records the baseline (default pre-phase1)")
    ap.add_argument("--baseline", type=Path, help="compare with this recorded file instead of recording at --ref")
    ap.add_argument("--record", type=Path, help="also write the baseline recorded at --ref to this file")
    ap.add_argument("--min", type=int, default=10, help="fail when fewer jobs are found (default 10)")
    ap.add_argument("--dump", type=Path, help=argparse.SUPPRESS)  # internal: print counts() of this viewer folder
    a = ap.parse_args(argv)
    if a.dump:
        json.dump(counts(a.dump, a.jobs), sys.stdout, indent=1, sort_keys=True)
        return 0
    if not a.jobs.is_dir():
        print(f"check_legacy_jobs: no jobs folder {a.jobs}", file=sys.stderr)
        return 2
    if a.baseline and a.record:
        print("check_legacy_jobs: --baseline and --record do not go together", file=sys.stderr)
        return 2
    if a.baseline:
        base = json.loads(a.baseline.read_text())
    else:
        base = record(a.ref, a.jobs)
        if a.record:
            a.record.write_text(json.dumps(base, indent=1, sort_keys=True) + "\n")
            print(f"recorded the counts of {len(base['jobs'])} jobs at {base['ref']} ({base['commit'][:12]}) in {a.record}")
    now = dump_with(BASE_FORUM / "viewer", a.jobs)
    problems = compare(base["jobs"], now, a.min)
    for job in sorted(now):
        c = now[job]
        mark = "ok  " if base["jobs"].get(job) == c else "DIFF"
        print(f"{mark} {job}: {c['passed']} passed, {c['not_passed']} not passed, {c['failed']} failed, ${c['cost_usd']:.4f}")
    for p in problems:
        print(f"FAIL {p}")
    print(f"{len(now)} jobs under {a.jobs}; baseline {base.get('ref')} ({str(base.get('commit'))[:12]}): "
          + ("every job matches" if not problems else f"{len(problems)} problem(s)"))  # fmt: skip
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
