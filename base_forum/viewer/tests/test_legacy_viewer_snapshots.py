"""Q-M0-6 (phase 1 W0.8), the viewer half: every API endpoint over the legacy (schema 1) fixtures gives the saved output.

The fixtures, the snapshots and what is pinned or normalised are described in legacy/legacy_snapshots.py and
legacy/build_fixtures.py. Each call goes through the real HTTP server (make_handler) over one Store of all the fixture
jobs: /api/runs, /api/trials, /api/trial for every trial (and once with since>0), /api/teams for every job,
/api/search, /api/insights and /api/datasets/compare, with an unknown job, trial and dataset each once.
SNAPSHOT_RECORD=1 re-records the snapshots; a normal run never writes them.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "legacy"))
import forum_view as fv
import legacy_snapshots as ls

SCRIPTED_FORUM = "faux-smoke-forum"
PEER_REVIEW = "peer-review-difficult-20-20261030T145311Z"


def q(path: str, **params: str) -> str:
    return f"{path}?{urllib.parse.urlencode(params)}" if params else path


def calls() -> list[tuple[str, str]]:
    """(snapshot name, request path) for every call."""
    out = [("runs", "/api/runs"), ("trials", "/api/trials")]
    for job, trial in ls.trials():
        out.append((f"trial--{job}--{trial}", q("/api/trial", job=job, trial=trial)))
    scripted_trial = next(t for j, t in ls.trials() if j == SCRIPTED_FORUM)
    out.append((f"trial--{SCRIPTED_FORUM}--{scripted_trial}--since-3", q("/api/trial", job=SCRIPTED_FORUM, trial=scripted_trial, since="3")))
    out.append(("trial--unknown", q("/api/trial", job=SCRIPTED_FORUM, trial="no-such-trial")))
    for job in ls.jobs():
        out.append((f"teams--{job}", q("/api/teams", job=job)))
    out.append(("teams--unknown", q("/api/teams", job="no-such-job")))
    for text, jobs in (("patch", ""), ("test", ""), ("wrote smoke", ""), ("files", f"{SCRIPTED_FORUM},{PEER_REVIEW}"), ("", "")):
        params = {"q": text, **({"jobs": jobs} if jobs else {})}
        out.append((f"search--{ls.slug(text) or 'empty'}{'--' + ls.slug(jobs) if jobs else ''}", q("/api/search", **params)))
    out.append(("insights", "/api/insights"))
    out.append((f"insights--{SCRIPTED_FORUM}--{PEER_REVIEW}", q("/api/insights", jobs=f"{SCRIPTED_FORUM},{PEER_REVIEW}")))
    for slug in sorted(p.stem for p in (ls.FIXTURES / "datasets").glob("*.json")):
        out.append((f"compare--{slug}", q("/api/datasets/compare", dataset=slug)))
    out.append(("compare--unknown", q("/api/datasets/compare", dataset="no-such-dataset")))
    return out


CALLS = calls()


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory):
    root = ls.stage(tmp_path_factory.mktemp("legacy-viewer"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TZ", "UTC")
        time.tzset()
        mp.setattr(fv.datasets, "DATASETS_DIR", root / "datasets")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), fv.make_handler(fv.Store([root / "pier-jobs"])))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{srv.server_address[1]}", root
        finally:
            srv.shutdown()
            srv.server_close()
    time.tzset()


def get(base: str, path: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(base + path) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


@pytest.mark.parametrize("name,path", CALLS, ids=[n for n, _ in CALLS])
def test_each_endpoint_gives_its_saved_output_for_the_legacy_fixtures(server, name: str, path: str) -> None:
    base, root = server
    status, body = get(base, path)
    data = ls.normalise_now(json.loads(ls.normalise(body, root)))
    ls.check_json("viewer", name, {"request": path, "status": status, "body": data})


def test_every_viewer_snapshot_is_made_by_a_call() -> None:
    ls.check_complete("viewer", {n for n, _ in CALLS}, ".json")


def test_the_fixtures_hold_a_compaction_a_regrade_and_a_failed_trial(server) -> None:
    """What Q-M0-6 asks of the fixture set, checked so that a rebuilt fixture set cannot silently lose it."""
    base, root = server
    jobs = root / "pier-jobs"
    compactions = [f for f in jobs.rglob("sessions/*/*.jsonl") if any(json.loads(line).get("type") == "compaction" for line in f.read_text().splitlines())]
    assert compactions
    assert list(jobs.rglob("regrade/reward.json"))
    trials = json.loads(get(base, "/api/trials")[1])["trials"]
    assert [t for t in trials if t["status"] == "failed" and t["reward"] is None]
    assert [t for t in trials if t["graded_by"] == "regrade"]
    modes = {r["mode"] for r in json.loads(get(base, "/api/runs")[1])["runs"]}
    assert modes == {"forum", "single", "vote", "peer-review"}
