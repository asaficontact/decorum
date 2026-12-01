"""Q-M5-1 (phase 1 W5.2), the schema 2 half: the viewer backend over trace schema 2 trials gives the hand-written
expectations for overview, detail, team analysis, search and compare.

The trials are staged by schema2/schema2_fixtures.py: today the trial fixtures frozen at MC
(decorum/evolver/contracts/fixtures/trial-*), and from M4 the kernel's scripted trial folders dropped into
schema2/fixtures/pier-jobs/ with one schema2/expected/<job>--<trial>.json each. Every trace is first validated against
decorum/kernel/test/trace.schema.json. The schema 1 half of Q-M5-1 is test_legacy_viewer_snapshots.py, unchanged.

An expectation file holds subsets: a dict lists the keys it checks, a list must have the same length and each item is
checked as a subset in order. `absent` lists overview keys that must not be there.
"""

from __future__ import annotations

import json
import shutil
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
sys.path.insert(0, str(Path(__file__).resolve().parent / "schema2"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "legacy"))
import forum_view as fv
import legacy_snapshots as ls
import schema2_fixtures as sf
import trace_schema

EXPECTATIONS = sf.expectations()
JOB_A, JOB_B = list(sf.CONTRACT_JOBS)
DECISIONS = sf.trial_name(sf.TASK_A, "Decisn1")
RULE_ERROR = sf.trial_name(sf.TASK_B, "RuleEr1")


def subset(actual: object, expected: object, where: str = "") -> None:
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"{where}: expected an object, got {actual!r}"
        for k, v in expected.items():
            assert k in actual, f"{where}.{k}: missing"
            subset(actual[k], v, f"{where}.{k}")
    elif isinstance(expected, list) and expected and isinstance(expected[0], dict):
        assert isinstance(actual, list) and len(actual) == len(expected), f"{where}: {actual!r} is not {len(expected)} items"
        for i, (a, e) in enumerate(zip(actual, expected)):
            subset(a, e, f"{where}[{i}]")
    else:
        assert actual == expected, f"{where}: {actual!r} != {expected!r}"


@pytest.fixture(scope="module")
def staged(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return sf.stage(tmp_path_factory.mktemp("schema2-viewer"))


def serve(store: fv.Store):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fv.make_handler(store))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture(scope="module")
def server(staged: Path):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TZ", "UTC")
        time.tzset()
        mp.setattr(fv.datasets, "DATASETS_DIR", staged / "datasets")
        srv = serve(fv.Store([staged / "pier-jobs"]))
        try:
            yield f"http://127.0.0.1:{srv.server_address[1]}"
        finally:
            srv.shutdown()
            srv.server_close()
    time.tzset()


def get(base: str, path: str, **params: str) -> dict:
    url = base + path + (f"?{urllib.parse.urlencode(params)}" if params else "")
    with urllib.request.urlopen(url) as r:
        return json.loads(r.read())


# ---------- the inputs ----------


def test_every_schema2_trace_validates_against_the_frozen_schema(staged: Path) -> None:
    events_v, summary_v = sf.schema_validator("event"), sf.schema_validator("summary")
    n = 0
    for job, trial in sf.trials(staged):
        dec = staged / "pier-jobs" / job / trial / "agent" / "decorum"
        events = trace_schema.read_events(dec / "forum.jsonl")
        summary = trace_schema.read_json(dec / "summary.json")
        if trace_schema.detect(events, summary) != trace_schema.SCHEMA_2:
            continue
        n += 1
        assert events[0]["kind"] == "trial_started" and events[0]["schema"] == 2
        for e in events:
            errors = [x.message for x in events_v.iter_errors(e)]
            assert not errors, f"{job}/{trial} seq {e.get('seq')}: {errors[:3]}"
        if summary is not None:
            errors = [x.message for x in summary_v.iter_errors(summary)]
            assert not errors, f"{job}/{trial} summary.json: {errors[:3]}"
    assert n >= 3, "the three schema 2 contract trials at least"


def test_every_staged_trial_has_an_expectation_and_every_expectation_a_trial(staged: Path) -> None:
    have = {(e["job"], e["trial"]) for e in EXPECTATIONS}
    assert set(sf.trials(staged)) == have
    for e in EXPECTATIONS:
        assert e["_file"] == f"{e['job']}--{e['trial']}.json"


# ---------- per trial: overview, detail, team analysis ----------


@pytest.mark.parametrize("exp", EXPECTATIONS, ids=[e["_file"].removesuffix(".json") for e in EXPECTATIONS])
def test_each_trial_gives_its_expected_overview_detail_and_team(server: str, exp: dict) -> None:
    trials = get(server, "/api/trials")["trials"]
    ov = next(t for t in trials if t["job"] == exp["job"] and t["trial"] == exp["trial"])
    subset(ov, exp["overview"], "overview")
    for k in exp.get("absent", []):
        assert k not in ov, f"overview.{k} should be absent"
    run = next(r for r in get(server, "/api/runs")["runs"] if r["job"] == exp["job"])
    assert next(t for t in run["trials"] if t["trial"] == exp["trial"]) == ov
    d = get(server, "/api/trial", job=exp["job"], trial=exp["trial"])
    subset(d, exp.get("detail", {}), "detail")
    assert d["trial"] == {k: v for k, v in ov.items() if k != "superseded"}
    if "team" in exp:
        row = next(t for t in get(server, "/api/teams", job=exp["job"])["tasks"] if t["trial"] == exp["trial"])
        subset(row, exp["team"], "team")


def test_a_schema2_detail_has_every_event_and_reads_on_from_since(server: str) -> None:
    whole = get(server, "/api/trial", job=JOB_A, trial=DECISIONS)
    assert [e["seq"] for e in whole["events"]] == list(range(1, 30)) and whole["next"] == 29
    tail = get(server, "/api/trial", job=JOB_A, trial=DECISIONS, since="20")
    assert [e["seq"] for e in tail["events"]] == list(range(21, 30))
    assert tail["plan"] == whole["plan"], "the fold always covers the whole trace"


# ---------- runs, search, compare ----------


def test_the_runs_name_the_version_and_count_the_invalid_trial(server: str) -> None:
    runs = {r["job"]: r for r in get(server, "/api/runs")["runs"]}
    a, b = runs[JOB_A], runs[JOB_B]
    assert (a["version"], a["rulebook"], a["mode"], a["status"]) == ("v900-fixture", "base-1", "forum", "finished")
    assert a["counts"] == {"running": 0, "passed": 1, "not_passed": 1, "ungraded": 0, "failed": 0} and a["invalid"] == 1
    assert b["counts"] == {"running": 0, "passed": 0, "not_passed": 1, "ungraded": 0, "failed": 1} and b["invalid"] == 0
    assert (a["cost_usd"], b["cost_usd"]) == (0.1745, 0.1087)  # the contract fixtures as regenerated at M4 (W4.1)
    assert a["authority_model"] == "moonshotai/kimi-k3" and a["worker_model"] == "moonshotai/kimi-k2.7-code"


@pytest.mark.parametrize(
    "q,expected",
    [
        ("placeholder question", [("post", "m2", "tester", "T2", "alpha change")] * 2),
        ("only the task's owner", [("refusal", "m2", "tester", "T2", "alpha change")] * 2),
        ("Accept the change add_task", [("deferral", "m2", "tester", None, "")] * 2),
        ("placeholder note to m1", [("post", "manager", "manager", "T1", "general")] * 2),
        ("progress note", [("post", "m1", "implementer", "T2", "beta change")]),
    ],
)
def test_search_finds_posts_task_reports_and_rule_decisions(server: str, q: str, expected: list) -> None:
    hits = get(server, "/api/search", q=q)["hits"]
    assert [(h["kind"], h["author"], h["role"], h["thread"], h["thread_title"]) for h in hits] == expected


def test_search_finds_task_close_reports_by_their_evidence(server: str) -> None:
    hits = get(server, "/api/search", q="evidence command output", jobs=JOB_A)["hits"]
    assert sorted((h["trial"], h["author"]) for h in hits) == [(DECISIONS, "m1"), (DECISIONS, "m2"), (RULE_ERROR, "m2")]
    assert {h["kind"] for h in hits} == {"task report"}


def test_compare_lists_both_runs_task_by_task_with_validity(server: str) -> None:
    d = get(server, "/api/datasets/compare", dataset="fixture-2")
    assert [t["id"] for t in d["tasks"]] == [sf.TASK_A, sf.TASK_B]
    rows = {r["job"]: r for r in d["runs"]}
    assert set(rows) == {JOB_A, JOB_B} and {r["how"] for r in rows.values()} == {"recorded"}
    a, b = rows[JOB_A], rows[JOB_B]
    assert (a["passed"], a["graded"], a["invalid"]) == (1, 2, 1)
    assert a["cells"][sf.TASK_A] == {"status": "finished", "reward": 1.0, "cost_usd": 0.1087, "trial": DECISIONS,
                                     "valid": True, "validity": "valid"}  # fmt: skip
    assert a["cells"][sf.TASK_B]["validity"] == "rule_invalid"
    assert (b["passed"], b["graded"], b["invalid"]) == (0, 1, 0)
    assert b["cells"][sf.TASK_B] == {"status": "failed", "reward": None, "cost_usd": 0.0, "trial": sf.trial_name(sf.TASK_B, "NoSumm1")}


# ---------- a running trial, an unknown kind, a mix with legacy runs ----------


def test_a_trial_without_its_summary_yet_folds_the_same_plan_from_its_events(staged: Path, tmp_path: Path) -> None:
    """While a trial runs only forum.jsonl exists: the plan, decisions and requests come from the events, the version
    and rulebook from trial_started, and a rule error already marks the trial rule_invalid."""
    store_done = fv.Store([staged / "pier-jobs"])
    done = {t: store_done.detail(JOB_A, t, 0) for t in (DECISIONS, RULE_ERROR)}
    jobs = tmp_path / "jobs"
    shutil.copytree(staged / "pier-jobs" / JOB_A, jobs / JOB_A)
    for t in (DECISIONS, RULE_ERROR):
        (jobs / JOB_A / t / "agent" / "decorum" / "summary.json").unlink()
        (jobs / JOB_A / t / "agent" / "decorum" / "forum.jsonl").touch()  # written just now: running, not stalled
    store = fv.Store([jobs])
    for t in (DECISIONS, RULE_ERROR):
        d = store.detail(JOB_A, t, 0)
        assert d["trial"]["status"] == "running" and d["trial"]["schema"] == 2
        assert (d["trial"]["version"], d["trial"]["rulebook"]) == ("v900-fixture", "base-1")
        # Not in the events: goal and instructions (plan_amended names an added task by id and title only, since M4);
        # started_at (the kernel stamps the task's start when it decides it, its task_started event follows the
        # member's spawn a few ms later). A cancelled task's summary is its cancel reason, in the events too.
        strip = lambda p: [{k: v for k, v in x.items() if k not in ("goal", "instructions", "started_at")} for x in p["tasks"]]  # noqa: E731
        assert strip(d["plan"]) == strip(done[t]["plan"])
        for k in ("threads", "decisions", "decisions_by_rule", "requests", "rule_errors"):
            assert d[k] == done[t][k], k
        assert [a["name"] for a in d["agents"]] == ["manager", "m1", "m2"]
        assert {a["state"] for a in d["agents"][1:]} <= {"working", "waiting", "idle"}
    running = store.detail(JOB_A, DECISIONS, 0)
    assert running["validity"]["valid"] is None and running["validity"]["validity"] is None
    invalid = store.detail(JOB_A, RULE_ERROR, 0)
    assert invalid["validity"]["valid"] is False and invalid["validity"]["validity"] == "rule_invalid"
    assert invalid["trial"]["valid"] is False


def test_an_unknown_event_kind_is_kept_and_named_without_an_error(staged: Path, tmp_path: Path) -> None:
    jobs = tmp_path / "jobs"
    shutil.copytree(staged / "pier-jobs" / JOB_A, jobs / JOB_A)
    forum = jobs / JOB_A / DECISIONS / "agent" / "decorum" / "forum.jsonl"
    with forum.open("a") as f:
        f.write(json.dumps({"seq": 30, "at": "2026-12-02T10:09:10.000Z", "kind": "vote_cast", "actor": {"name": "m1", "role": "member"}, "text": "a later kind"}) + "\n")
    store = fv.Store([jobs])
    d = store.detail(JOB_A, DECISIONS, 0)
    assert d["events"][-1]["kind"] == "vote_cast" and d["unknown_kinds"] == ["vote_cast"]
    assert store.teams(JOB_A) and store.search("later kind", None)["hits"] == []
    assert store.insights(None)["runs"]


def test_team_analysis_insights_and_search_work_across_legacy_and_schema2_runs(staged: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Q-M5-7 item 7, automated: a mix of legacy and schema 2 runs; the legacy runs' rows are those of a legacy-only
    viewer (schema 1 paths untouched)."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        legacy = ls.stage(tmp_path)
        monkeypatch.setattr(fv.datasets, "DATASETS_DIR", legacy / "datasets")
        mixed = fv.Store([legacy / "pier-jobs", staged / "pier-jobs"])
        alone = fv.Store([legacy / "pier-jobs"])
        ins = mixed.insights(None)["runs"]
        assert {r["run"]["job"] for r in ins} >= {JOB_A, JOB_B, *ls.jobs()}
        legacy_rows = {r["run"]["job"]: r for r in alone.insights(None)["runs"]}
        for r in ins:
            if r["run"]["job"] in legacy_rows:
                assert r["tasks"] == legacy_rows[r["run"]["job"]]["tasks"]
        hits = mixed.search("placeholder", None)["hits"]
        assert {h["job"] for h in hits} == {JOB_A, JOB_B}
        assert mixed.search("patch", None)["total"] == alone.search("patch", None)["total"]
    finally:
        monkeypatch.undo()
        time.tzset()


# ---------- the kernel's own trials: scripted (M4 faux), the Docker smoke (Q-M5-6), a real trial ----------

SMOKE_JOB, DEADLOCK_JOB, RULES_JOB = (
    "faux-smoke-v000-base-20261201T100000Z", "faux-deadlock-v000-base-20261201T110000Z", "faux-rules-v000-base-20261201T120000Z")  # fmt: skip
DOCKER_JOB, DOCKER_TRIAL = "faux-deepswe-forum-v000-base-20261201T075006Z", "onedump-dump-encryption-pipeline__Da4sTgx"
REAL_JOB = "base1-hard20-20261201"
KERNEL_JOBS = (SMOKE_JOB, DEADLOCK_JOB, RULES_JOB, DOCKER_JOB, REAL_JOB)


def kernel_trials(staged: Path) -> list[tuple[str, str]]:
    return [(j, t) for j, t in sf.trials(staged) if j in KERNEL_JOBS]


def test_the_kernel_trials_are_all_staged(staged: Path) -> None:
    assert {j for j, _ in kernel_trials(staged)} == set(KERNEL_JOBS)


def test_each_kernel_trial_reads_back_what_its_trace_and_summary_say(server: str, staged: Path) -> None:
    """Independent of the expectation files: the backend's plan, members, threads, decisions and requests are those of
    the trial's own forum.jsonl and summary.json."""
    for job, trial in kernel_trials(staged):
        dec = staged / "pier-jobs" / job / trial / "agent" / "decorum"
        events = trace_schema.read_events(dec / "forum.jsonl")
        summary = trace_schema.read_json(dec / "summary.json")
        of = lambda kind: [e for e in events if e["kind"] == kind]  # noqa: E731
        d = get(server, "/api/trial", job=job, trial=trial)
        assert d["schema"] == 2 and len(d["events"]) == len(events), (job, trial)
        assert [t["id"] for t in d["plan"]["tasks"]] == [t["id"] for t in summary["plan"]["tasks"]]
        assert [(t["state"], t["owner"]) for t in d["plan"]["tasks"]] == [(t["state"], t["owner"]) for t in summary["plan"]["tasks"]]
        assert [a["name"] for a in d["agents"]] == ["manager", *(m["name"] for m in summary["members"])]
        assert [a["role_card"] for a in d["agents"][1:]] == [m["role_card"] for m in summary["members"]]
        assert [t["id"] for t in d["threads"]] == [e["thread"]["id"] for e in of("thread_opened")]
        assert [x["seq"] for x in d["decisions"]] == [e["seq"] for e in of("decision")]
        assert [(x["rule"], x["value"], x["effect"]) for x in d["decisions"]] == [(e["rule"], e["value"], e["effect"]) for e in of("decision")]
        assert [r["id"] for r in d["requests"]] == [e["request"] for e in of("request_opened")]
        assert d["validity"]["valid"] == summary["valid"] and d["trial"]["end_reason"] == summary["end_reason"]


def test_q_m5_6_the_docker_smoke_trial_opens_with_its_plan_members_and_decisions(server: str) -> None:
    """Q-M5-6: the trial folder the M4 Docker smoke wrote (a redacted copy) opens in the viewer backend and returns its
    plan, members and decisions."""
    run = next(r for r in get(server, "/api/runs")["runs"] if r["job"] == DOCKER_JOB)
    assert (run["version"], run["mode"], run["benchmark"], run["faux"]) == ("v000-base", "forum", "DeepSWE", True)
    d = get(server, "/api/trial", job=DOCKER_JOB, trial=DOCKER_TRIAL)
    assert (d["trial"]["schema"], d["trial"]["version"], d["trial"]["rulebook"]) == (2, "v000-base", "base-1")
    assert [(t["id"], t["owner"], t["state"], t["thread"], t["depends_on"]) for t in d["plan"]["tasks"]] == [
        ("K1", "m1", "closed", "T2", []), ("K2", "m2", "closed", "T3", []), ("K3", "m3", "closed", "T4", ["K1"])]  # fmt: skip
    assert [(a["name"], a["role"], a["role_card"]) for a in d["agents"]] == [
        ("manager", "manager", None), ("m1", "member", "implementer"), ("m2", "member", "implementer"), ("m3", "member", "tester")]  # fmt: skip
    assert d["decisions"] == [] and d["decisions_by_rule"] == {} and d["requests"] == [] and d["rule_errors"] == []
    assert d["trial"]["tests"] == {"f2p_passed": 0, "f2p_total": 82, "p2p_passed": 6, "p2p_total": 6}


def test_the_scripted_trials_fold_the_same_state_from_their_events_alone(staged: Path, tmp_path: Path) -> None:
    """While a kernel trial runs only forum.jsonl exists: its fold gives the plan (but goal, instructions and start
    times, which the events do not carry), threads, decisions and requests the finished trial gives."""
    for job in (SMOKE_JOB, DEADLOCK_JOB, RULES_JOB, DOCKER_JOB):
        done = fv.Store([staged / "pier-jobs"])
        [(_, trial)] = [x for x in kernel_trials(staged) if x[0] == job]
        jobs = tmp_path / job
        shutil.copytree(staged / "pier-jobs" / job, jobs / job)
        (jobs / job / trial / "agent" / "decorum" / "summary.json").unlink()
        (jobs / job / trial / "agent" / "decorum" / "forum.jsonl").touch()
        running = fv.Store([jobs]).detail(job, trial, 0)
        final = done.detail(job, trial, 0)
        strip = lambda p: [{k: v for k, v in x.items() if k not in ("goal", "instructions", "started_at")} for x in p["tasks"]]  # noqa: E731
        assert running["trial"]["status"] == "running"
        assert strip(running["plan"]) == strip(final["plan"]), job
        for k in ("threads", "decisions", "decisions_by_rule", "requests", "rule_errors"):
            assert running[k] == final[k], (job, k)


def test_the_kernel_runs_name_their_version_and_search_finds_their_posts_and_decisions(server: str) -> None:
    runs = {r["job"]: r for r in get(server, "/api/runs")["runs"]}
    for job in KERNEL_JOBS:
        assert (runs[job]["version"], runs[job]["rulebook"], runs[job]["status"], runs[job]["invalid"]) == ("v000-base", "base-1", "finished", 0), job
    assert runs[RULES_JOB]["counts"] == {"running": 0, "passed": 1, "not_passed": 0, "ungraded": 0, "failed": 0}
    assert runs[DEADLOCK_JOB]["counts"]["not_passed"] == 1
    assert runs[REAL_JOB]["dataset"]["slug"] == "swe-pro-hard-mix-20-14vh-4h-2m"
    release = get(server, "/api/search", q="RELEASE: go ahead")["hits"]
    assert [(h["job"], h["kind"], h["author"], h["thread"]) for h in release] == [(DEADLOCK_JOB, "post", "manager", "T1")]
    deferred = get(server, "/api/search", q="Close K2?", jobs=RULES_JOB)["hits"]
    assert {(h["kind"], h["author"]) for h in deferred} == {("deferral", "m2")}
    refused = get(server, "/api/search", q="role card (reviewer) says tools", jobs=REAL_JOB)["hits"]
    assert [(h["kind"], h["author"], h["role"]) for h in refused] == [("refusal", "m4", "reviewer")]
