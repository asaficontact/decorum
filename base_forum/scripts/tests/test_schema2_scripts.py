"""Q-M5-3 (phase 1 W5.4), the schema 2 half: watch.py and summarize.py on trace schema 2 trials, and trace_schema.py
(W5.1) itself. The schema 1 half (the legacy fixtures give the saved output) is test_legacy_script_snapshots.py,
unchanged.

The trials are those of the viewer's schema 2 tests (base_forum/viewer/tests/schema2/schema2_fixtures.py): the MC
contract trial fixtures today, and the M4 kernel's scripted trial folders once they are dropped in there. The
contract trials do not hold every event kind, so EXTRA adds one valid event (checked against trace.schema.json) of
each kind they lack, and one event of a kind no schema defines.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS.parent / "viewer" / "tests" / "schema2"))
import schema2_fixtures as sf
import trace_schema

CONTRACT = sf.CONTRACT_FIXTURES
JOB_A, JOB_B = list(sf.CONTRACT_JOBS)
MANAGER, KERNEL = {"name": "manager", "role": "manager"}, {"name": "kernel", "role": "kernel"}

# One valid event of each schema 2 kind the contract trials lack (appended to trial-decisions), then an unknown kind.
EXTRA = [
    {"seq": 30, "at": "2026-12-02T10:09:10.000Z", "kind": "task_reopened", "actor": MANAGER, "task": "K1", "thread": "T2",
     "thread_type": "work", "by": "manager", "reason": "the empty input still fails"},
    {"seq": 31, "at": "2026-12-02T10:09:20.000Z", "kind": "task_stalled", "actor": KERNEL, "task": "K1", "thread": "T2",
     "thread_type": "work", "member": "m1", "last_text": "I cannot find the fixture file"},
    {"seq": 32, "at": "2026-12-02T10:09:30.000Z", "kind": "quiescent", "actor": KERNEL, "waiting": ["m1", "m2"]},
    {"seq": 33, "at": "2026-12-02T10:09:40.000Z", "kind": "note", "actor": {"name": "m2", "role": "member"}, "task": "K2",
     "thread": None, "thread_type": None, "agent": "m2", "text": "bash: pytest: command not found"},
    {"seq": 34, "at": "2026-12-02T10:09:50.000Z", "kind": "limit_stop", "limit": "limits.usd_per_trial",
     "reason": "spent $10.02 of $10.00"},
]  # fmt: skip
UNKNOWN = {"seq": 35, "at": "2026-12-02T10:10:00.000Z", "kind": "vote_cast", "actor": {"name": "m1", "role": "member"}, "ballot": "yes-please"}

# What watch.py's line for each kind must contain: the actor, then the kind's key fields (Q-M5-3). Keyed by the
# event's seq in trial-decisions plus EXTRA, so each kind is checked on a real line. (Seqs and texts follow the
# contract fixtures regenerated from the real kernel at M4, W4.1.)
KEY_FIELDS: dict[str, tuple[int, list[str]]] = {
    "trial_started": (1, ["kernel", "v900-fixture", "base-1", "0.2.0-fixture"]),
    "thread_opened": (3, ["manager", "T2", "[work]", "alpha change"]),
    "plan_submitted": (4, ["manager", "r1", "K1", "m1", "K2", "m2", "implementer", "tester"]),
    "task_assigned": (5, ["manager", "K1", "m1", "T2"]),
    "member_spawned": (7, ["kernel", "m1", "implementer", "K1"]),
    "thread_joined": (8, ["kernel", "m1", "T1", "[general]", "auto"]),
    "task_started": (10, ["kernel", "m1", "K1"]),
    "post": (18, ["m2", "T2", "question", "[placeholder question]"]),
    "routing": (16, ["manager", "thread.notify", '"mentions"', "#15", "m1"]),
    "decision": (17, ["m2", "close_task", "K1", "task.close", '"self"', "task.verify", "Only the task's owner"]),
    "notification": (20, ["m2", "member.idle", '"tell_manager"', "manager", "2 turns in a row"]),
    "request_opened": (22, ["m2", "R1", "manager", "plan.amend", "Accept the change add_task?"]),
    "plan_amended": (23, ["m2", "r2", "add_task", "K3"]),
    "request_closed": (24, ["manager", "R1", "approved", "[placeholder note]"]),
    "task_closed": (26, ["m1", "K1", "[placeholder summary]", "evidence"]),
    "task_cancelled": (28, ["manager", "K3", "[placeholder reason]"]),
    "thread_closed": (29, ["manager", "T2", "[work]", "[placeholder closing summary]"]),
    "task_reopened": (30, ["manager", "K1", "the empty input still fails"]),
    "task_stalled": (31, ["kernel", "m1", "K1", "I cannot find the fixture file"]),
    "quiescent": (32, ["kernel", "m1", "m2"]),
    "note": (33, ["m2", "pytest: command not found"]),
    "limit_stop": (34, ["kernel", "limits.usd_per_trial", "spent $10.02"]),
}
RULE_ERROR_LINE = ["m1", "task.verify", "task.close", "threw", "TypeError"]  # rule_error, from trial-rule-error


def run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("NO_COLOR", "TZ")} | {"NO_COLOR": "1", "TZ": "UTC", "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, str(SCRIPTS / argv[0]), *argv[1:]], capture_output=True, text=True, env=env, cwd=cwd, timeout=60)


@pytest.fixture(scope="module")
def staged(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return sf.stage(tmp_path_factory.mktemp("schema2-scripts"))


@pytest.fixture
def every_kind(tmp_path: Path) -> Path:
    """trial-decisions with EXTRA and the unknown event appended, as a one-trial job."""
    trial = tmp_path / "job" / sf.trial_name(sf.TASK_A, "AllKnd1")
    shutil.copytree(CONTRACT / "trial-decisions", trial)
    with (trial / "agent" / "decorum" / "forum.jsonl").open("a") as f:
        for e in [*EXTRA, UNKNOWN]:
            f.write(json.dumps(e) + "\n")
    shutil.copy(CONTRACT / "job-config.json", tmp_path / "job" / "config.json")
    return tmp_path / "job"


def test_the_added_events_are_valid_schema2_events_and_every_kind_is_covered() -> None:
    v = sf.schema_validator("event")
    for e in EXTRA:
        assert not [x.message for x in v.iter_errors(e)], e["kind"]
    assert list(v.iter_errors(UNKNOWN)), "the unknown kind is not a schema 2 event"
    assert set(KEY_FIELDS) | {"rule_error"} == set(trace_schema.KINDS_2)


def test_watch_prints_for_each_schema2_kind_a_line_with_the_actor_and_its_key_fields(every_kind: Path) -> None:
    p = run(["watch.py", str(every_kind), "--once"], every_kind)
    assert p.returncode == 0 and not p.stderr, p.stderr
    events = {e["seq"]: e for e in trace_schema.read_events(next(every_kind.glob("*/agent/decorum/forum.jsonl")))}
    lines = p.stdout.splitlines()
    for kind, (seq, fields) in KEY_FIELDS.items():
        assert events[seq]["kind"] == kind
        hits = [line for line in lines if all(f in line for f in fields)]
        assert hits, f"{kind}: no line holds {fields}"
    # the unknown kind: a generic line naming the actor and the kind, and nothing thrown
    assert [line for line in lines if "m1" in line and "vote_cast" in line and "yes-please" in line]
    assert "■ trial ended: manager_done" in p.stdout and "2 of 3 tasks closed" in p.stdout and p.stdout.rstrip().endswith("trial(s)")


def test_watch_prints_the_rule_error_and_the_invalid_end_of_a_rule_invalid_trial(staged: Path) -> None:
    p = run(["watch.py", str(staged / "pier-jobs" / JOB_A), "--once", "--quiet"], staged)
    assert p.returncode == 0 and not p.stderr, p.stderr
    assert [line for line in p.stdout.splitlines() if all(f in line for f in RULE_ERROR_LINE)]
    assert "rule errors, rule mode enforce, INVALID (rule_invalid)" in p.stdout
    assert ", valid" in p.stdout  # the other trial
    assert " › " not in p.stdout, "--quiet prints no tool calls"


def test_watch_on_a_schema2_trial_prints_its_tool_calls_but_not_the_forum_tools_twice(every_kind: Path) -> None:
    out = run(["watch.py", str(every_kind), "--once"], every_kind).stdout
    calls = [line.strip() for line in out.splitlines() if " › " in line]
    assert "m1 › bash npm test" in calls and "m1 › edit alpha/core.py" in calls and "m2 › bash npm test" in calls
    assert not [c for c in calls if any(f" › {t} " in c + " " for t in ("close_task", "submit_plan", "post", "decide", "propose_task"))]


def summary_rows(out: str) -> list[dict]:
    lines = out.splitlines()
    head = lines[0].split()
    return [dict(zip(head, line.split())) for line in lines[1 : lines.index("")]]


def test_summarize_reads_a_schema2_job_with_its_validity_and_plan(staged: Path) -> None:
    p = run(["summarize.py", str(staged / "pier-jobs" / JOB_A)], staged)
    assert p.returncode == 0 and not p.stderr, p.stderr
    rows = summary_rows(p.stdout)
    assert [(r["task"], r["reward"], r["workers"], r["threads"], r["posts"], r["refusals"], r["tasks"], r["validity"], r["end_reason"]) for r in rows] == [
        (sf.TASK_A, "1.00", "2", "2", "3", "1", "2/3", "valid", "manager_done"),
        (sf.TASK_B, "0.00", "2", "2", "1", "0", "2/2", "rule_invalid", "manager_done"),
    ]  # fmt: skip
    assert "2 trials, 2 graded, 1 passed (50%)" in p.stdout
    assert f"2 schema 2 trial(s) of version v900-fixture: 1 invalid ({sf.TASK_B} rule_invalid)" in p.stdout


def test_summarize_reads_a_failed_and_a_never_started_schema2_trial(staged: Path) -> None:
    p = run(["summarize.py", str(staged / "pier-jobs" / JOB_B)], staged)
    assert p.returncode == 0 and not p.stderr, p.stderr
    rows = {r["task"]: r for r in summary_rows(p.stdout)}
    assert (rows[sf.TASK_A]["reward"], rows[sf.TASK_A]["validity"]) == ("0.00", "valid")
    never = next(line for line in p.stdout.splitlines() if line.startswith(sf.TASK_B)).split()
    assert never[1] == "-" and never[-3:] == ["no", "summary", "RuntimeError"]
    assert "1 schema 2 trial(s) of version v900-fixture: 0 invalid" in p.stdout


def test_summarize_does_not_throw_on_an_unknown_kind(every_kind: Path) -> None:
    p = run(["summarize.py", str(every_kind)], every_kind)
    assert p.returncode == 0 and not p.stderr, p.stderr
    assert summary_rows(p.stdout)[0]["validity"] == "valid"


KERNEL_JOBS = {  # the kernel's own trials dropped into the viewer's schema 2 fixtures (build_fixtures.py there)
    "faux-smoke-v000-base-20261201T100000Z": ("smoke-task", "1.00", "3/3", "manager_done"),
    "faux-deadlock-v000-base-20261201T110000Z": ("smoke-task", "0.00", "3/3", "manager_done"),
    "faux-rules-v000-base-20261201T120000Z": ("smoke-task", "1.00", "3/3", "manager_done"),
    "faux-deepswe-forum-v000-base-20261201T075006Z": ("onedump-dump-encryption-pipeline", "0.00", "3/3", "manager_done"),
    "base1-hard20-20261201": ("instance_NodeBB__NodeBB-087e6020e490b4a1759f38c1ad03869511928263-vf2cf3cbd463b7ad942381f1c6d077626485a1e9e",
                              "1.00", "3/4", "limits.usd_per_trial"),
}  # fmt: skip


@pytest.mark.parametrize("job", list(KERNEL_JOBS))
def test_watch_and_summarize_read_the_kernels_own_trials(staged: Path, job: str) -> None:
    """Q-M5-3 on real kernel output: the scripted trials, the Docker smoke trial and a real trial."""
    task, reward, tasks, end = KERNEL_JOBS[job]
    w = run(["watch.py", str(staged / "pier-jobs" / job), "--once"], staged)
    assert w.returncode == 0 and not w.stderr, w.stderr
    assert "v000-base" in w.stdout and "base-1" in w.stdout and f"trial ended: {end}" in w.stdout
    s = run(["summarize.py", str(staged / "pier-jobs" / job)], staged)
    assert s.returncode == 0 and not s.stderr, s.stderr
    [row] = summary_rows(s.stdout)
    assert (row["task"], row["reward"], row["tasks"], row["validity"], row["end_reason"]) == (task, reward, tasks, "valid", end)
    assert "1 schema 2 trial(s) of version v000-base: 0 invalid" in s.stdout


def test_watch_prints_the_kernels_refusal_and_deferrals_with_their_rule_values(staged: Path) -> None:
    out = run(["watch.py", str(staged / "pier-jobs" / "faux-rules-v000-base-20261201T120000Z"), "--once", "--quiet"], staged).stdout
    lines = out.splitlines()
    assert [x for x in lines if all(f in x for f in ("kernel", "task.start", '"deps_done"', "K3", "still open: K1"))]
    for m, k, r in (("m1", "K1", "R1"), ("m2", "K2", "R2"), ("m3", "K3", "R3")):
        assert [x for x in lines if all(f in x for f in (m, "close_task", k, "task.close", '"manager"'))], k
        assert [x for x in lines if all(f in x for f in ("manager", r, "approved"))], r


# ---------- trace_schema.py (W5.1) ----------


def test_detect_reads_the_first_event_then_the_summary() -> None:
    first2 = {"seq": 1, "kind": "trial_started", "schema": 2}
    assert trace_schema.detect([first2]) == 2
    assert trace_schema.detect([{"kind": "thread_opened"}], {"schema_version": 2}) == 1, "the events decide when there are any"
    assert trace_schema.detect([], {"schema_version": 2}) == 2
    assert trace_schema.detect([], {"mode": "forum"}) == 1
    assert trace_schema.detect(None, None) is None


def test_the_normalised_view_of_both_schemas_names_the_lead_the_members_and_the_model_keys() -> None:
    two = trace_schema.load(CONTRACT / "trial-decisions")
    assert (two.schema, two.lead, two.mode, two.words) == (2, "manager", "forum", {"lead": "manager", "member": "member"})
    assert two.model_keys == {"lead": "manager", "member": "member"}
    assert two.models == {"lead": "moonshotai/kimi-k3", "member": "moonshotai/kimi-k2.7-code", "lead_thinking": "max", "member_thinking": "high"}
    assert [(a["name"], a["role"], a["lead"], a["role_card"]) for a in two.agents] == [
        ("manager", "manager", True, None), ("m1", "member", False, "implementer"), ("m2", "member", False, "tester")]  # fmt: skip
    assert len(two.by_kind["post"]) == 3 and two.unknown_events() == []
    legacy = SCRIPTS.parent / "viewer" / "tests" / "legacy" / "fixtures" / "pier-jobs" / "faux-smoke-forum"
    one = trace_schema.load(next(p for p in legacy.iterdir() if p.is_dir()))
    assert (one.schema, one.lead, one.model_keys) == (1, "authority", {"lead": "authority", "member": "worker"})
    assert one.models["lead"] == "faux/authority" and one.models["member"] == "faux/worker"
    assert [a["role"] for a in one.agents] == ["authority", "worker", "worker", "worker"]
    assert set(one.by_kind) <= set(trace_schema.KINDS_1)


def test_actor_and_thread_of_an_event_in_either_schema() -> None:
    assert trace_schema.actor_of({"actor": {"name": "m1", "role": "member"}}) == "m1"
    assert trace_schema.actor_of({"post": {"author": "authority"}}) == "authority"
    assert trace_schema.actor_of({"assignment": {"worker": "w2"}}) == "w2"
    assert trace_schema.actor_of({"agent": "w1"}) == "w1" and trace_schema.actor_of({}) is None
    assert trace_schema.thread_id({"thread": {"id": "T2"}}) == "T2" and trace_schema.thread_id({"thread": "T3"}) == "T3"
    assert trace_schema.thread_id({"post": {"thread": "T4"}}) == "T4" and trace_schema.thread_id({"thread": None}) is None


def test_a_torn_last_line_and_a_bad_line_are_skipped(tmp_path: Path) -> None:
    f = tmp_path / "forum.jsonl"
    f.write_text('{"seq": 1, "kind": "trial_started", "schema": 2}\nnot json\n{"seq": 2, "kind": "po')
    assert [e["seq"] for e in trace_schema.read_events(f)] == [1]
    assert trace_schema.read_events(tmp_path / "missing.jsonl") == []
