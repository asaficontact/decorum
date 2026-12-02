"""E3 evidence: attempt folders, path scrub, trial.md, index, history, task classes, failure digest, candidates
table, rule-activity table and the layout checker (07-test-plan.md Q-E3-1 to Q-E3-4, Q-E3-6, Q-E3-7).

`collect` below stands in for `archive.add_attempts` (E1) until integration: it walks a `results.json` in the order
of EA-19, skips an attempt whose `source` key is already recorded (EA-14), and calls `digest.write_attempt`.
"""

from __future__ import annotations

import json
import os
import random
import re
import shutil
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest

from conftest import FIXTURES, LOOP_FIXTURES
from loop import dataset_file, digest
from loop.render_session import split_lines

RESULTS = json.loads((FIXTURES / "results-complete.json").read_text())
TASK_A, TASK_B = (t["task"] for t in RESULTS["attempts"][0]["trials"])
DECOY = "DECORUM-FIXTURE-DECOY-VERIFIER-OUTPUT"
UNTRACED_TAIL = ["", "## Test result", "no test output recorded", "", "System prompts: not recorded for this trial"]
TRIALS = ("trial-decisions", "trial-failed", "trial-rule-error", "trial-no-summary")
ATTEMPT_KEYS = ["schema_version", "candidate", "task", "attempt", "stage", "for_candidate", "sentinel_kind", "pass",
                "valid", "validity", "scored", "rule_errors", "end_reason", "infra_reason", "infra_retries", "cost_usd",
                "cost_source", "duration_sec", "version_sha256", "kernel_sha256", "source"]


@pytest.fixture(autouse=True)
def _task_text(monkeypatch):
    monkeypatch.setenv("SWEPRO_DIR", str(LOOP_FIXTURES / "swebench-pro"))


def dataset(name: str) -> dataset_file.Dataset:
    return dataset_file.load(LOOP_FIXTURES / "datasets" / f"{name}.json")


def copy_trials(dest: Path) -> Path:
    """The contract trial folders (with their decoy `verifier/`) as the trial folders of a job."""
    for name in TRIALS:
        shutil.copytree(FIXTURES / name, dest / name)
    return dest


def collect(run_dir: Path, cid: str, results: dict, trials_root: Path, ds: dataset_file.Dataset, out: str, stage: str,
            hosts=(), for_candidate=None, sentinel_kinds=None) -> list[Path]:
    """Stand-in for `archive.add_attempts`: EA-19 order, the EA-14 idempotency key, numbering per task."""
    cdir = run_dir / "candidates" / cid
    known = {tuple(a.data["source"][k] for k in ("out", "attempt_index", "task")) for a in digest.read_attempts(cdir)}
    written = []
    for entry in sorted(results["attempts"], key=lambda e: e["attempt"]):
        call = digest.Call(out=out, attempt_index=entry["attempt"], job=entry["job"],
                           version_sha256=results["version_sha256"], kernel_sha256=results["kernel_sha256"],
                           dataset=ds, host_paths=tuple(hosts), backend=results["backend"], fallback_cost_usd=1.5,
                           for_candidate=for_candidate)
        for trial in sorted(entry["trials"], key=lambda t: t["task"]):
            if (out, entry["attempt"], trial["task"]) in known:
                continue
            n = 1 + sum(1 for a in digest.read_attempts(cdir) if a.data["task"] == trial["task"])
            absolute = {**trial, "trial_dir": str(trials_root / trial["trial_dir"])}
            kind = (sentinel_kinds or {}).get(trial["task"])
            written.append(digest.write_attempt(absolute, cdir, stage, n, call=call, sentinel_kind=kind).folder)
    return written


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def attempt_folder(run_dir: Path, cid: str, task: str, n: int) -> Path:
    return run_dir / "candidates" / cid / "tasks" / task / f"attempt-{n}"


# The fixture texts and ids change whenever phase 1 regenerates the trial fixtures; the tests below find what they
# edit or expect by structure (event kinds, tool calls, message roles), never by a fixture's literal text.


def jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in split_lines(path.read_text(encoding="utf-8"))]


def with_line(text: str, n: int, change) -> tuple[str, dict]:
    """`text` (JSON lines) with line `n` (1-based) re-serialised after `change` edited its parsed object in place;
    every other line keeps its bytes. Returns the new text and the edited object."""
    lines = text.split("\n")
    obj = json.loads(lines[n - 1])
    change(obj)
    lines[n - 1] = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return "\n".join(lines), obj


def edit_line(path: Path, n: int, change) -> dict:
    text, obj = with_line(path.read_text(encoding="utf-8"), n, change)
    path.write_text(text, encoding="utf-8")
    return obj


def first_line(objs: list[dict], match) -> int:
    """The 1-based number of the first object that `match`es."""
    return next(n for n, obj in enumerate(objs, 1) if match(obj))


def text_item(obj: dict) -> dict | None:
    """The first text item of a session line's message content, if it has one."""
    content = (obj.get("message") or {}).get("content")
    return next((i for i in content if isinstance(i, dict) and i.get("type") == "text"), None) \
        if isinstance(content, list) else None


def refusal(forum: list[dict]) -> tuple[int, dict]:
    """The forum line and event of the trial's first refused decision."""
    n = first_line(forum, lambda e: e["kind"] == "decision" and e["effect"] == "refuse")
    return n, forum[n - 1]


def tool_call_line(session: list[dict], call_id: str) -> int:
    """The session line of the assistant message making the tool call `call_id`."""
    return first_line(session, lambda o: any(isinstance(i, dict) and i.get("type") == "toolCall"
                                             and i.get("id") == call_id
                                             for i in (o.get("message") or {}).get("content") or []))


def text_line_before(session: list[dict], n: int) -> int:
    """The last session line before line `n` whose message has a text item."""
    return max(k for k, o in enumerate(session[:n - 1], 1) if text_item(o))


def set_post_text(text: str):
    """A change of a post event: its text becomes its mentions (`@m1 `...) followed by `text`."""
    return lambda e: e["post"].update(text="".join(f"@{m} " for m in e["post"]["mentions"]) + text)


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-2 attempt writing


def test_q_e3_2_attempt_writing_copies_the_fixed_list_and_is_idempotent(tmp_path, run_dir):
    """Q-E3-2: only the fixed list is copied, sessions are flattened, nothing of verifier/ or the reward reaches
    runs/, attempt.json has the 02 section 5.6 fields with pass null for the infra trial and the source key; a second
    collection adds nothing and a changed source never rewrites a finished folder; one folder per trial."""
    trials = copy_trials(tmp_path / "jobs")
    ds = dataset("fixture-2")
    first = collect(run_dir, "c000", RESULTS, trials, ds, "host/c000/eval/noise-1", "noise")
    assert [p.relative_to(run_dir / "candidates/c000/tasks").as_posix() for p in first] == [
        f"{TASK_A}/attempt-1", f"{TASK_B}/attempt-1", f"{TASK_A}/attempt-2", f"{TASK_B}/attempt-2"]

    for folder, source in zip(first, ("trial-decisions", "trial-rule-error", "trial-failed", "trial-no-summary")):
        files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
        decorum = FIXTURES / source / "agent" / "decorum"
        if decorum.is_dir():
            assert files == {"attempt.json", "trial.md", "summary.json", "forum.jsonl", "changes.md", "tests.md",
                             "sessions/manager.jsonl", "sessions/m1.jsonl", "sessions/m2.jsonl"}
            for agent in ("manager", "m1", "m2"):
                (original,) = (decorum / "sessions" / agent).glob("*.jsonl")
                assert (folder / "sessions" / f"{agent}.jsonl").read_bytes() == original.read_bytes()
            for name in ("summary.json", "forum.jsonl"):
                assert (folder / name).read_bytes() == (decorum / name).read_bytes()
        else:
            assert files == {"attempt.json", "trial.md", "tests.md"}
            assert (folder / "trial.md").read_text().splitlines()[3:] == UNTRACED_TAIL  # EP-12's three lines first
            assert "sandbox" in (folder / "trial.md").read_text()

    for path in run_dir.rglob("*"):
        if path.is_file():
            text = path.read_text()
            assert DECOY not in text and "f2p_passed" not in text and "grade_source" not in text
    records = [json.loads((p / "attempt.json").read_text()) for p in first]
    for record, folder in zip(records, first):
        assert list(record) == ATTEMPT_KEYS and "reward" not in record
        assert record["source"] == {"out": "host/c000/eval/noise-1", "attempt_index": record["source"]["attempt_index"],
                                    "task": record["task"], "job": f"attempt-{record['source']['attempt_index']}"}
        assert (record["candidate"], record["attempt"]) == ("c000", int(folder.name.split("-")[1]))
        assert record["version_sha256"] == RESULTS["version_sha256"] and record["stage"] == "noise"
    assert [r["pass"] for r in records] == [True, False, False, None]
    assert [r["scored"] for r in records] == [True, True, True, False]
    assert records[3]["cost_source"] == "estimate" and records[3]["cost_usd"] == 1.5  # EA-24
    decisions = next(t for t in RESULTS["attempts"][0]["trials"] if t["trial_dir"].startswith("trial-decisions/"))
    assert records[0]["cost_source"] == "results" and records[0]["cost_usd"] == decisions["cost_usd"]
    for task in (TASK_A, TASK_B):
        task_md = (run_dir / "candidates/c000/tasks" / task / "task.md").read_text()
        assert task_md.startswith(f"# {task}\n\nrepository: ")

    before = snapshot(run_dir)
    assert collect(run_dir, "c000", RESULTS, trials, ds, "host/c000/eval/noise-1", "noise") == []
    with (trials / "trial-decisions/agent/decorum/forum.jsonl").open("a") as f:
        f.write('{"seq":30,"at":"2026-12-02T10:09:40.000Z","kind":"quiescent","waiting":[]}\n')
    assert collect(run_dir, "c000", RESULTS, trials, ds, "host/c000/eval/noise-1", "noise") == []
    assert snapshot(run_dir) == before
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "0" * 64, "0" * 64, ds, (), "local", 1.5)
    trial = {**RESULTS["attempts"][0]["trials"][0], "trial_dir": str(trials / "trial-decisions/agent/decorum")}
    with pytest.raises(FileExistsError):
        digest.write_attempt(trial, run_dir / "candidates/c000", "noise", 1, call=call)
    assert snapshot(run_dir) == before


def test_q_e3_2_only_evolve_tasks_and_contract_breaches(tmp_path, run_dir, caplog):
    """Q-E3-2 (EP-13, EP-15): a task outside the EVOLVE dataset is refused; an agent folder with two session files
    is a contract breach: the attempt is written without that session and a warning is logged."""
    trials = copy_trials(tmp_path / "jobs")
    ds = dataset("fixture-2")
    call = digest.Call("host/c001/eval/full-1", 1, "attempt-1", "0" * 64, "0" * 64, ds, (), "faux", 1.5)
    trial = {**RESULTS["attempts"][0]["trials"][0], "trial_dir": str(trials / "trial-decisions/agent/decorum")}
    with pytest.raises(ValueError, match="not a task of the EVOLVE dataset"):
        digest.write_attempt({**trial, "task": "instance_fixture__held-out"}, run_dir / "candidates/c001", "full", 1,
                             call=call)
    with pytest.raises(ValueError, match="absolute"):
        digest.write_attempt({**trial, "trial_dir": "trial-decisions/agent/decorum"}, run_dir / "candidates/c001",
                             "full", 1, call=call)
    (trials / "trial-decisions/agent/decorum/sessions/m1/extra.jsonl").write_text("{}\n")
    folder = digest.write_attempt(trial, run_dir / "candidates/c001", "full", 1, call=call).folder
    assert sorted(p.name for p in (folder / "sessions").iterdir()) == ["m2.jsonl", "manager.jsonl"]
    assert "sessions/m1/" in caplog.text and "EP-15" in caplog.text
    assert not list(run_dir.rglob("*held-out*"))


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-7 path scrub


def test_q_e3_7_host_paths_are_scrubbed(tmp_path, monkeypatch):
    """Q-E3-7 (EP-43): absolute paths of the trial folder become <trial>/..., its job folder (here outside every
    other host path, so only the job-folder rule can catch it), the home folder and the run folder <host>/...;
    nothing else changes and no line is added or removed; candidates/ names none of them."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    run_dir = home / "decorum/evolver/runs/r1"
    job = tmp_path / "elsewhere/jobs/attempt-1"
    trials = copy_trials(job)
    trial_folder = trials / "trial-decisions"
    decorum_dir = trial_folder / "agent/decorum"
    forum_path = decorum_dir / "forum.jsonl"
    (session,) = (decorum_dir / "sessions/m1").glob("*.jsonl")
    originals = {path: path.read_text() for path in (forum_path, session)}
    post = first_line(jsonl(forum_path), lambda e: e["kind"] == "post")
    tool_result = first_line(jsonl(session), lambda o: (o.get("message") or {}).get("role") == "toolResult"
                             and text_item(o) is not None)

    def set_result_text(text: str):
        return lambda o: text_item(o).update(text=text)

    edit_line(forum_path, post, set_post_text(f"see {trial_folder}/agent/decorum/stdout.txt and {home}/notes.txt"))
    edit_line(session, tool_result, set_result_text(
        f"{trial_folder}/verifier/x {job}/config.json {job}/trial-failed/result.json {home}2/kept /app"))
    ds = dataset("fixture-2")
    hosts = digest.host_paths(run_dir, tmp_path / "work")
    assert dataset_file.TREE in hosts and home in hosts
    (folder, *_) = collect(run_dir, "c000", RESULTS, trials, ds, "host/c000/eval/noise-1", "noise", hosts)

    forum = (folder / "forum.jsonl").read_text()
    assert forum == with_line(originals[forum_path], post,
                              set_post_text("see <trial>/agent/decorum/stdout.txt and <host>/notes.txt"))[0]
    m1 = (folder / "sessions/m1.jsonl").read_text()
    assert m1 == with_line(originals[session], tool_result, set_result_text(
        f"<trial>/verifier/x <host>/config.json <host>/trial-failed/result.json {home}2/kept /app"))[0]
    assert len(m1.splitlines()) == len(originals[session].splitlines())
    leaks = [p for p in (run_dir / "candidates").rglob("*") if p.is_file()
             for needle in (f"{home}/", str(job), str(trial_folder)) if needle in p.read_text()]
    assert leaks == []
    assert digest.scrub_paths("/a/b /a/bc /a/b/c", {"/a/b": "<x>", "/a/b/c": "<y>"}) == "<x> /a/bc <y>"


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-3 trial.md


def fixture_attempt(name: str, n: int = 1, stage: str = "noise") -> dict:
    trial = next(t for a in RESULTS["attempts"] for t in a["trials"] if t["trial_dir"].startswith(name + "/"))
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "0" * 64, "0" * 64, dataset("fixture-2"), (),
                       "local", 1.5)
    return digest.attempt_record(trial, "c000", stage, n, call)


def fixture_inputs(name: str) -> tuple[str, dict, dict[str, str]]:
    d = FIXTURES / name / "agent/decorum"
    sessions = {a.name: next(a.glob("*.jsonl")).read_text() for a in (d / "sessions").iterdir()}
    return (d / "forum.jsonl").read_text(), json.loads((d / "summary.json").read_text()), sessions


SECTIONS = ["## Signals", "## Rule decisions", "## Plan", "## Timeline", "## End", "## Files"]


def sections(text: str) -> dict[str, list[str]]:
    out, current = {}, "head"
    for line in split_lines(text):
        if line.startswith("## "):
            current = line
        out.setdefault(current, []).append(line)
    return out


def check_pointers(text: str, forum: str, sessions: dict[str, str]) -> list[int]:
    """Every `L<n>` of the timeline is a line of forum.jsonl; every session pointer names a copied session file
    and a line holding the decision's tool call id. Returns the forum lines pointed at."""
    forum_lines = split_lines(forum)
    pointed = []
    for line in sections(text)["## Timeline"][1:]:
        m = re.match(r"`L(\d+)` \d\d+:\d\d ", line)
        if not m:
            continue
        n = int(m.group(1))
        assert 1 <= n <= len(forum_lines)
        pointed.append(n)
        event = json.loads(forum_lines[n - 1])
        for agent, k in re.findall(r"sessions/([a-z][a-z0-9-]*)\.jsonl:L(\d+)", line):
            assert agent == event["member"] and event["tool_call_id"] in split_lines(sessions[agent])[int(k) - 1]
    return pointed


@pytest.mark.parametrize("name", ["trial-decisions", "trial-rule-error"])
def test_q_e3_3_trial_md_of_the_fixtures(name):
    """Q-E3-3: the seven sections in order, Signals one full line, valid relative pointers, every rule decision with
    rule, value, hook, effect, task, thread, member and reason; same bytes twice; no verifier text; schema 1
    refused. The notification's reason is made to differ from its text, so the reason itself is checked."""
    forum, summary, sessions = fixture_inputs(name)
    notifications = [n for n, line in enumerate(split_lines(forum), 1) if json.loads(line)["kind"] == "notification"]
    assert bool(notifications) == (name == "trial-decisions")
    for n in notifications:
        def idle(e):
            assert e["reason"] == e["text"]
            e["reason"] = f"{e['member']} is idle on {e['task']}."
        forum, e = with_line(forum, n, idle)
        assert e["reason"] != e["text"]
    attempt = fixture_attempt(name)
    text = digest.render_trial(attempt, forum, summary, sessions)
    assert text == digest.render_trial(attempt, forum, summary, sessions)
    assert text.startswith(f"# {attempt['task']} · c000 · attempt 1\nstage noise · **")
    assert [line for line in split_lines(text) if line.startswith("## ")] == SECTIONS
    parts = sections(text)
    assert len(parts["## Signals"]) == 3 and parts["## Signals"][2] == ""
    assert re.fullmatch(r"stalls \d+ · reopens \d+ · refusals \d+ · deferrals \d+ · requests \d+ \(.*\) · "
                        r"notifications \d+ \(dropped \d+\) · unclosed tasks \d+ · rule errors \d+ · "
                        r"manager wakes \d+ · peak live members \d+", parts["## Signals"][1])
    pointed = check_pointers(text, forum, sessions)
    events = [json.loads(line) for line in split_lines(forum)]
    timeline = parts["## Timeline"]
    for n, e in enumerate(events, 1):
        if e["kind"] in ("decision", "notification", "routing"):
            (line,) = [t for t in timeline if t.startswith(f"`L{n}` ")]
            for part in (f"{e['rule']}={e['value']} @ {e['hook']}", f"task {e['task'] or '-'}",
                         f"thread {e['thread'] or '-'}", f"member {e['member']}",
                         json.dumps(e["reason"]) if e["reason"] else "reason: -"):
                assert part in line
            effect = {"refuse": "**REFUSE**", "defer": "**DEFER**", "notify": "NOTIFY", "route": "ROUTE"}[e["effect"]]
            assert effect in line
        if e["kind"] == "rule_error":
            (line,) = [t for t in timeline if t.startswith(f"`L{n}` ")]
            assert "**RULE ERROR**" in line and json.dumps(e["message"]) in line
    assert pointed and all(n > 1 for n in pointed)
    assert all(p.startswith("sessions/") for p in re.findall(r"\S*sessions/[a-z][a-z0-9-]*\.jsonl:L\d+", text))
    assert DECOY not in text and (FIXTURES / name / "verifier/test-output.txt").read_text()[:40] not in text
    if name == "trial-rule-error":
        assert "**RULE_ERROR** · rule_invalid" in text
    else:
        _, refused = refusal(events)
        member = refused["member"]
        call = tool_call_line([json.loads(line) for line in split_lines(sessions[member])], refused["tool_call_id"])
        assert refused["also_refused"]
        assert f"sessions/{member}.jsonl:L{call}" in text
        assert f"also refused: {', '.join(refused['also_refused'])}" in text

    schema1 = forum.replace('"schema":2', '"schema":1', 1)
    with pytest.raises(ValueError, match="schema 2"):
        digest.render_trial(attempt, schema1, summary, sessions)
    with pytest.raises(ValueError, match="schema 2"):
        digest.render_trial(attempt, forum, {**summary, "schema_version": 1}, sessions)


def synthetic_trial(n_events: int, refusals: list[int], rule_errors: list[int], reason_chars: int = 120):
    """A forum.jsonl of `n_events` events after `trial_started`: a 50,000-character post and long texts near the
    start, refusals and rule errors at the given event positions, notes elsewhere; matching session files."""
    forum, summary, _ = fixture_inputs("trial-decisions")
    first = json.loads(split_lines(forum)[0])
    summary = json.loads(json.dumps(summary))
    summary["plan"]["tasks"][0]["goal"] = "g" * 1000
    actor = {"name": "m1", "role": "member"}
    long_texts = {
        2: {"kind": "post", "actor": actor, "task": "K1", "thread": "T1", "thread_type": "general",
            "post": {"id": "P1", "thread": "T1", "author": "m1", "text": "p" * 50_000, "kind": "note", "mentions": []}},
        3: {"kind": "task_closed", "actor": actor, "task": "K1", "thread": "T2", "thread_type": "work", "by": "m1",
            "summary": "s" * 1000, "evidence": "e" * 1000},
        4: {"kind": "task_stalled", "actor": {"name": "kernel", "role": "kernel"}, "task": "K2", "thread": "T2",
            "thread_type": "work", "member": "m2", "last_text": "l" * 1000},
        5: {"kind": "request_closed", "actor": actor, "task": None, "thread": None, "thread_type": None,
            "request": "R1", "state": "approved", "note": "n" * 1000},
        6: {"kind": "notification", "actor": actor, "rule": "member.idle", "value": "tell_manager",
            "hook": "member.idle", "effect": "notify", "task": "K2", "thread": "T2", "thread_type": "work",
            "member": "m2", "reason": "t" * 1000, "recipients": ["manager"], "text": "t" * 1000, "text_chars": 1000,
            "queued": False, "dropped": False},
    }
    events, session = [first], ['{"type":"session","version":3}']
    for i in range(2, n_events + 2):
        at = f"2026-12-02T10:{(i // 60) % 60:02d}:{i % 60:02d}.000Z"
        if i in long_texts:
            e = long_texts[i]
        elif i - 1 in refusals:
            call_id = f"close_task_{i}"
            session.append(json.dumps({"type": "message", "message": {"role": "assistant", "content": [
                {"type": "toolCall", "id": call_id, "name": "close_task", "arguments": {}}]}}))
            e = {"kind": "decision", "actor": actor, "rule": "task.verify", "value": "test_run", "hook": "task.close",
                 "effect": "refuse", "task": "K1", "thread": "T2", "thread_type": "work", "member": "m1",
                 "reason": f"R{i} " + "r" * reason_chars, "text_chars": reason_chars, "tool": "close_task",
                 "tool_call_id": call_id, "request": None, "also_refused": [], "also_deferred": []}
        elif i - 1 in rule_errors:
            e = {"kind": "rule_error", "actor": actor, "task": "K1", "thread": "T2", "thread_type": "work",
                 "member": "m1", "rule": "task.verify", "hook": "task.close", "code": "threw",
                 "message": f"E{i} " + "x" * 2000}
        elif i % 10 == 0:
            e = {"kind": "post", "actor": actor, "task": "K1", "thread": "T2", "thread_type": "work",
                 "post": {"id": f"P{i}", "thread": "T2", "author": "m1", "text": f"post {i}", "kind": "note",
                          "mentions": []}}
        else:
            e = {"kind": "note", "actor": actor, "task": None, "thread": None, "thread_type": None, "agent": "m1",
                 "text": f"note {i}"}
        events.append({"seq": i, "at": at, **e})
    forum = "".join(json.dumps(e) + "\n" for e in events)
    return forum, summary, {"m1": "\n".join(session) + "\n"}


def test_q_e3_3_clip_budget_and_middle_drop(monkeypatch):
    """Q-E3-3 (EP-22 to EP-24): texts clipped head and tail at 600/400/300, refusal reasons and rule errors never;
    a 5,000-event trial is at most 50,000 bytes after the one middle-drop, named in the header; every refusal and
    rule error stays in the timeline; sections 1 to 4, 6 and 7 are unchanged by the reduction."""
    middle_refusals, middle_errors = list(range(1000, 4000, 300)), [1550, 2550, 3550]
    forum, summary, sessions = synthetic_trial(5000, [50] + middle_refusals, middle_errors)
    attempt = fixture_attempt("trial-decisions")
    text = digest.render_trial(attempt, forum, summary, sessions)
    assert len(text.encode()) <= digest.TRIAL_MD_BUDGET
    assert text.splitlines()[1].endswith(" · reduced: middle")
    assert text == digest.render_trial(attempt, forum, summary, sessions)

    assert ("  > " + "p" * 300 + " ... [49400 chars cut] ... " + "p" * 300) in text
    for letter, cut in (("s", 600), ("e", 600), ("l", 600), ("n", 600), ("t", 700), ("g", 700)):
        head = letter * ((1000 - cut) // 2)
        assert f"{head} ... [{cut} chars cut] ... {head}" in text
    pointed = check_pointers(text, forum, sessions)
    lines = split_lines(forum)
    for position in [50] + middle_refusals + middle_errors:
        line = position + 1
        assert line in pointed
        e = json.loads(lines[line - 1])
        assert json.dumps(e.get("reason") or e.get("message")) in text  # never clipped
    marker = r"\[\d+ entries omitted, forum\.jsonl L\d+-L\d+: \d+ decisions, 0 rule errors, \d+ posts\]"
    markers = [t for t in sections(text)["## Timeline"] if re.fullmatch(marker, t)]
    assert len(markers) == len(middle_refusals) + len(middle_errors) + 1
    shown = len(pointed)
    omitted = sum(int(m.split()[0][1:]) for m in markers)
    assert shown + omitted == 5000

    monkeypatch.setattr(digest, "TRIAL_MD_BUDGET", 10**9)
    full = digest.render_trial(attempt, forum, summary, sessions)
    assert len(full.encode()) > 50_000 and "reduced" not in full
    for name in ("## Signals", "## Rule decisions", "## Plan", "## End", "## Files"):
        assert sections(full)[name] == sections(text)[name]
    assert full.splitlines()[0] == text.splitlines()[0]


def test_q_e3_3_still_over_budget_after_the_middle_drop():
    """Q-E3-3 (EP-24): with more refusals than fit, the file is written as it is, `reduced: middle,over`; no refusal
    is dropped."""
    refusals = list(range(300, 900, 2))
    forum, summary, sessions = synthetic_trial(1200, refusals, [], reason_chars=480)
    text = digest.render_trial(fixture_attempt("trial-decisions"), forum, summary, sessions)
    assert text.splitlines()[1].endswith(" · reduced: middle,over")
    assert len(text.encode()) > digest.TRIAL_MD_BUDGET
    assert all(f"`L{p + 1}` " in text for p in refusals)


# --------------------------------------------------------------------------------------------------------------------
# A synthetic run: c000 with five noise passes, c001 with canary, full and confirm, sentinels of c000 for c001,
# c002 in progress. Q-E3-4, Q-E3-6 and Q-E3-7 run on it; at integration the same checks take a `six_rounds` run.

FLAKY = ["11-01", "10110", "10110", "01100", "00111"]  # with 11 always-passed tasks: totals 14, 13, 15, 14, 13
NEVER = ["00000", "0E000", "00000", "00000"]
TRIAL_OF = {"1": ("trial-decisions", 1, "valid"), "0": ("trial-failed", 0, "valid"),
            "E": ("trial-rule-error", 0, "rule_invalid"), "-": ("trial-no-summary", None, "infra_invalid")}


def trial_entry(task: str, result: str, cost: float = 1.25) -> dict:
    folder, reward, validity = TRIAL_OF[result]
    return {"task": task, "trial_dir": f"{folder}/agent/decorum", "reward": reward,
            "outcome": {"1": "passed", "0": "failed", "E": "invalid", "-": "infra_error"}[result],
            "valid": validity == "valid", "validity": validity,
            "infra_reason": "sandbox" if result == "-" else None, "infra_retries": 1 if result == "-" else 0,
            "rule_errors": {"E": 1, "-": None}.get(result, 0), "end_reason": None if result == "-" else "manager_done",
            "cost_usd": None if result == "-" else cost, "duration_sec": 70 if result == "-" else 570.0,
            "grade_source": None if result == "-" else "verifier"}


def results_of(trials: list[dict], job: str) -> dict:
    return {**RESULTS, "attempts": [{"attempt": 1, "job": job, "started_at": "2026-12-02T10:00:00Z",
                                     "complete": True, "trials": trials}]}


def write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n")


def meta(cid: str, version: str, parent: str | None, status: str, outcome: str | None = None, **extra) -> dict:
    return {"schema_version": 1, "id": cid, "version_name": version, "version_sha256": "ab" * 32, "parent": parent,
            "status": status, "outcome": outcome, "s_snapshot": None, "canary": None, **extra}


def classes_of(attempts: list[digest.Attempt], tasks, ancestors: list[digest.Attempt] = ()) -> dict[str, str]:
    """CLS-1, CLS-2 and CLS-6 as 03 defines them (select.py computes them in the loop)."""
    out = {}
    for t in tasks:
        scored = [a.data for a in attempts if a.data["task"] == t and a.data["scored"]]
        passed = sum(1 for a in scored if a["pass"])
        ancestor_passed = any(a.data["pass"] for a in ancestors if a.data["task"] == t and a.data["scored"])
        if len(scored) < 2:
            out[t] = "unknown"
        elif passed == len(scored):
            out[t] = "always"
        elif passed == 0 and not ancestor_passed:
            out[t] = "never"
        else:
            out[t] = "flaky"
    return out


def build_synthetic_run(root: Path) -> Path:
    ds = dataset("fixture-20")
    tasks = sorted(ds.tasks)
    run_dir = root / "runs" / "synthetic"
    trials = copy_trials(root / "jobs")
    write_json(run_dir / "state.json", {"schema_version": 1, "kernel_sha256": RESULTS["kernel_sha256"],
                                        "dataset": {"name": "fixture-20", "hash": ds.hash, "tasks": list(ds.tasks)}})
    write_json(run_dir / "spend.json", {"schema_version": 1, "entries": []})
    (run_dir / "host" / "c000").mkdir(parents=True)
    patterns = dict(zip(tasks, ["11111"] * 11 + NEVER + FLAKY))
    write_json(run_dir / "candidates/c000/meta.json", meta("c000", "v000-base", None, "flagged"))
    shutil.copytree(FIXTURES / "v000-base", run_dir / "candidates/c000/version")
    for p in range(5):
        entries = [trial_entry(t, patterns[t][p], cost=1.0 + p / 8) for t in tasks]
        collect(run_dir, "c000", results_of(entries, f"noise-{p + 1}"), trials, ds,
                f"host/c000/eval/noise-{p + 1}", "noise")

    treatment, preservation = [tasks[11], tasks[12]], tasks[0]
    write_json(run_dir / "candidates/c001/meta.json", meta(
        "c001", "v001-r1", "c000", "rejected", "rejected:below_parent_mean",
        s_snapshot={"never": tasks[11:15], "always": tasks[:11], "flaky": tasks[15:], "unknown": []},
        canary={"preservation_task": preservation, "preservation_fallback": False,
                "tasks": [*treatment, preservation], "form": "appearance", "activation": {}}))
    shutil.copytree(FIXTURES / "v900-fixture", run_dir / "candidates/c001/version")
    write_json(run_dir / "candidates/c001/check_plan.json", {
        "treatment_tasks": treatment, "rationale": "r", "expected_effect": "e",
        "expected": {"rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1}})
    (run_dir / "candidates/c001/proposal.md").write_text("# Proposal\n")
    write_json(run_dir / "candidates/c001/stage0/check-result.json", {"ok": True})
    collect(run_dir, "c001", results_of([trial_entry(t, "1" if t != tasks[12] else "0")
                                         for t in [*treatment, preservation]], "canary-1"),
            trials, ds, "host/c001/eval/canary-1", "canary")
    full = {t: ("1" if t in (tasks[11], *tasks[:10]) else "-" if t == tasks[19] else "0") for t in tasks}
    collect(run_dir, "c001", results_of([trial_entry(t, r) for t, r in full.items()], "full-1"),
            trials, ds, "host/c001/eval/full-1", "full")
    always = tasks[:3]
    collect(run_dir, "c000", results_of([trial_entry(t, "1") for t in [*treatment, *always]], "sentinel-1"),
            trials, ds, "host/c001/eval/sentinel-1", "sentinel", for_candidate="c001",
            sentinel_kinds={**{t: "treatment" for t in treatment}, **{t: "always" for t in always}})
    write_json(run_dir / "candidates/c001/decision.json", {
        "schema_version": 1, "id": "c001", "outcome": "rejected:below_parent_mean", "stage": "decide",
        "full": {"total": sum(1 for r in full.values() if r == "1")}, "fixes": [tasks[11]], "lost": [tasks[10]]})

    write_json(run_dir / "candidates/c002/meta.json", meta("c002", "v002-r2", "c000", "in_progress"))
    shutil.copytree(FIXTURES / "v900-fixture", run_dir / "candidates/c002/version")
    return run_dir


@pytest.fixture(scope="module")
def synthetic_root(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SWEPRO_DIR", str(LOOP_FIXTURES / "swebench-pro"))
        root = tmp_path_factory.mktemp("synthetic")
        build_synthetic_run(root)
        return root


@pytest.fixture
def synthetic_run(synthetic_root, tmp_path) -> Path:
    """A fresh copy of the synthetic run (with its job folders), so a test may change it."""
    shutil.copytree(synthetic_root, tmp_path / "copy")
    return tmp_path / "copy" / "runs" / "synthetic"


def run_classes(run_dir: Path) -> dict[str, dict[str, str]]:
    """Classes of every candidate (`never` pooled over its ancestors, CLS-6) and of the noise run (key `noise`)."""
    tasks = json.loads((run_dir / "state.json").read_text())["dataset"]["tasks"]
    ids = sorted(p.name for p in (run_dir / "candidates").iterdir())
    attempts = {cid: digest.read_attempts(run_dir / "candidates" / cid) for cid in ids}
    parents = {cid: json.loads((run_dir / "candidates" / cid / "meta.json").read_text())["parent"] for cid in ids}

    def ancestors(cid: str) -> list[digest.Attempt]:
        parent = parents[cid]
        return attempts[parent] + ancestors(parent) if parent else []

    out = {cid: classes_of(attempts[cid], tasks, ancestors(cid)) for cid in ids}
    out["noise"] = classes_of([a for a in attempts["c000"] if a.data["stage"] == "noise"], tasks)
    return out


def noise_score(run_dir: Path) -> digest.Score:
    noise = [a for a in digest.read_attempts(run_dir / "candidates/c000") if a.data["stage"] == "noise"]
    passes = len({a.data["source"]["out"] for a in noise})
    return digest.Score(Fraction(sum(1 for a in noise if a.data["pass"]), passes))


HEALTH = {"checks": [{"check": "never_tasks", "value": 4, "threshold": 2, "pass": True}], "passed": True}


def rebuild(run_dir: Path) -> dict[str, bytes]:
    """Every file E3 rebuilds from disk, for every candidate of a run, and the two prompt tables of the parent
    `c000`; returns their bytes. Any run folder will do: the synthetic one now, a `six_rounds` run at integration."""
    classes = run_classes(run_dir)
    scores = {"c000": noise_score(run_dir)}
    (run_dir / "task_classes.json").unlink(missing_ok=True)
    paths = [digest.write_index(run_dir, cid, classes[cid], scores.get(cid)) for cid in classes if cid != "noise"]
    paths += [digest.write_history(run_dir), digest.write_task_classes(run_dir, classes["noise"], HEALTH),
              digest.write_rule_activity(run_dir, "c000", run_dir / "host/rule-activity.md", stage="noise")]
    texts = {str(p.relative_to(run_dir)): p.read_bytes() for p in paths}
    texts["digest"] = digest.failure_digest(run_dir, "c000", classes["c000"]).encode()
    texts["table"] = digest.candidates_table(run_dir, "c000", scores).encode()
    return texts


class _Listing:
    """What `os.scandir` returns: an iterator of entries that is also a context manager."""

    def __init__(self, entries: list):
        self._entries = iter(entries)

    def __iter__(self):
        return self._entries

    def __next__(self):
        return next(self._entries)

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def close(self) -> None:
        pass


def shuffle_listings(monkeypatch, seed: int) -> None:
    """`os.listdir` and `os.scandir` list every folder in a random order: no rebuilt file may depend on the file
    system's order. Only these two functions are patched; whether a given Python's `os.walk`, `Path.glob` or
    `Path.iterdir` goes through them is that version's business, so the test claims nothing more."""
    rng = random.Random(seed)
    real_listdir, real_scandir = os.listdir, os.scandir

    def listdir(path="."):
        names = real_listdir(path)
        rng.shuffle(names)
        return names

    def scandir(path="."):
        with real_scandir(path) as it:
            entries = list(it)
        rng.shuffle(entries)
        return _Listing(entries)

    monkeypatch.setattr(os, "listdir", listdir)
    monkeypatch.setattr(os, "scandir", scandir)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_q_e3_4_rebuild_is_independent_of_file_system_order(synthetic_run, monkeypatch, seed):
    """Q-E3-4: index.md, history.md, task_classes.json (and the digest, the candidates table and the rule-activity
    table) rebuilt from disk give the same bytes when the file system lists entries in a random order."""
    first = rebuild(synthetic_run)
    shuffle_listings(monkeypatch, seed)
    assert rebuild(synthetic_run) == first


def test_q_e3_4_history(synthetic_run):
    """Q-E3-4 (02 section 5.8): one row per attempt, sorted by candidate, task, attempt; results PASS, FAIL,
    RULE_ERROR, INFRA; cost with two decimals."""
    rebuild(synthetic_run)
    lines = (synthetic_run / "history.md").read_text().splitlines()
    assert lines[0] == ("| candidate | version | parent | task | attempt | stage | result | cost_usd | sec"
                        " | end_reason |")
    rows = [[c.strip() for c in line.strip("|").split("|")] for line in lines[2:]]
    folders = sorted(synthetic_run.glob("candidates/*/tasks/*/attempt-*"))
    assert len(rows) == len(folders) == 100 + 3 + 20 + 5
    assert rows == sorted(rows, key=lambda r: (r[0], r[3], int(r[4])))
    assert {r[6] for r in rows} == {"PASS", "FAIL", "RULE_ERROR", "INFRA"}
    assert rows[0][:3] == ["c000", "v000-base", "-"] and all(re.fullmatch(r"\d+\.\d\d", r[7]) for r in rows)
    infra = [r for r in rows if r[6] == "INFRA"]
    assert infra and all(r[7] == "1.50" and r[9] == "infra" and r[8] == "70" for r in infra)
    for r in rows:
        folder = synthetic_run / "candidates" / r[0] / "tasks" / r[3] / f"attempt-{r[4]}"
        a = json.loads((folder / "attempt.json").read_text())
        assert (a["stage"], digest.result_label(a)) == (r[5], r[6])


def test_q_e3_4_index(synthetic_run):
    """Q-E3-4 (02 section 5.9; EP-26, EP-27): one row per EVOLVE task with the columns of 02, task ids linked to
    task.md, the totals line with the score (flagged) or the stage 2 total."""
    rebuild(synthetic_run)
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    c000 = (synthetic_run / "candidates/c000/tasks/index.md").read_text().splitlines()
    # the sentinels for c001 passed two of c000's noise-run never tasks
    assert c000[0] == "always 11 · never 2 · flaky 7 · unknown 0 · score 13.80"
    assert c000[2] == "| task | class | parent_class | attempts | passed | results | cost_usd | end_reasons | role |"
    rows = c000[4:]
    assert len(rows) == 20 and [r.split(" | ")[0][3:].split("]")[0] for r in rows] == tasks
    assert rows[0] == (f"| [{tasks[0]}]({tasks[0]}/task.md) | always | - | 6/6 | 6 | nP nP nP nP nP sP | 7.50 | "
                       + ", ".join(["manager_done"] * 6) + " |  |")
    assert f"| {tasks[15]} " not in "\n".join(rows) and "| nP nP nI nF nP |" in rows[15]
    c001 = (synthetic_run / "candidates/c001/tasks/index.md").read_text().splitlines()
    assert c001[0] == "always 2 · never 0 · flaky 1 · unknown 17 · stage 2 total 11"
    row11 = next(r for r in c001 if r.startswith(f"| [{tasks[11]}]"))
    assert "| always | never | 2/2 | 2 | cP fP |" in row11 and row11.endswith("| treatment, fix |")
    row19 = next(r for r in c001 if r.startswith(f"| {tasks[19]} ") or r.startswith(f"| [{tasks[19]}]"))
    assert "| 0/1 | 0 | fI |" in row19


def test_q_e3_4_index_reproduces_the_example_row(run_dir, tmp_path):
    """Q-E3-4: the example row of 02 section 5.9 (cF fP kP, 4.21, treatment and fix), with the task id linked."""
    ds = dataset("fixture-2")
    trials = copy_trials(tmp_path / "jobs")
    write_json(run_dir / "state.json", {"dataset": {"name": "fixture-2", "hash": ds.hash, "tasks": list(ds.tasks)}})
    write_json(run_dir / "candidates/c004/meta.json", meta("c004", "v004-r1", "c000", "flagged",
                                                           s_snapshot={"never": [TASK_A], "always": [TASK_B]}))
    write_json(run_dir / "candidates/c004/check_plan.json", {"treatment_tasks": [TASK_A]})
    write_json(run_dir / "candidates/c004/decision.json", {"fixes": [TASK_A], "lost": []})
    for stage, result, cost in (("canary", "0", 1.40), ("full", "1", 1.42), ("confirm", "1", 1.39)):
        collect(run_dir, "c004", results_of([trial_entry(TASK_A, result, cost)], stage), trials, ds,
                f"host/c004/eval/{stage}-1", stage)
    path = digest.write_index(run_dir, "c004", {TASK_A: "unknown", TASK_B: "unknown"}, None)
    row = next(r for r in path.read_text().splitlines() if r.startswith(f"| [{TASK_A}]"))
    assert row == (f"| [{TASK_A}]({TASK_A}/task.md) | unknown | never | 3/3 | 2 | cF fP kP | 4.21 | "
                   "manager_done, manager_done, manager_done | treatment, fix |")
    assert f"| {TASK_B} | unknown | always | 0/0 | 0 | - | 0.00 | - |  |" in path.read_text()


def test_q_e3_4_task_classes(synthetic_run):
    """Q-E3-4 (02 section 5.10, 05 XP-12): totals 14, 13, 15, 14, 13 and mean 13.8; patterns, flips, validity,
    cost; written once: the same inputs leave it as it is, other inputs are refused."""
    rebuild(synthetic_run)
    path = synthetic_run / "task_classes.json"
    tc = json.loads(path.read_text())
    assert tc["totals"] == [14, 13, 15, 14, 13] and tc["mean"] == 13.8 and round(tc["sd"], 2) == 0.84
    assert tc["passes"] == 5 and tc["dataset"].startswith("fixture-20@") and tc["version"] == "v000-base"
    assert tc["counts"] == {"always": 11, "never": 4, "flaky": 5, "unknown": 0} and tc["flipped"] == 5
    assert sorted(t["pattern"] for t in tc["tasks"].values()) == sorted(["11111"] * 11 + NEVER + FLAKY)
    assert tc["validity"] == {"valid": 98, "rule_invalid": 1, "infra_invalid": 1}
    assert tc["infra_rate_per_pass"] == [0, 0, 0.05, 0, 0]
    assert tc["end_reasons"] == {"infra": 1, "manager_done": 99} and tc["health"] == HEALTH
    assert tc["rule_decisions"]["task.verify"]["task.close"] == {"refuse": 98}
    before = path.read_bytes()
    classes = run_classes(synthetic_run)["noise"]
    assert digest.write_task_classes(synthetic_run, classes, HEALTH) == path and path.read_bytes() == before
    with pytest.raises(FileExistsError):
        digest.write_task_classes(synthetic_run, classes, {**HEALTH, "passed": False})
    assert path.read_bytes() == before


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-6 failure digest and candidates table; Q-E3-7 rule-activity table


def table_rows(text: str, title: str) -> list[list[str]]:
    block = text.split(f"{title}\n\n", 1)[1].split("\n\n", 1)[0].splitlines()
    return [[c.strip() for c in line.strip("|").split(" | ")] for line in block[2:] if line.startswith("|")]


def test_q_e3_6_failure_digest(synthetic_run):
    """Q-E3-6 (04 section 7.3; EP-28): tables A, B and C, counts only, exact means rounded half up."""
    classes = run_classes(synthetic_run)["c000"]
    text = digest.failure_digest(synthetic_run, "c000", classes)
    assert text == digest.failure_digest(synthetic_run, "c000", classes)
    assert not re.search(r"\b(because|cause|caused|should|recommend|suggest|try)\b", text, re.I)
    a = table_rows(text, "A. Per task")
    tasks = json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"]
    assert len(a) == 20 and [r[1] for r in a] == sorted((classes[t] for t in tasks), key=digest.CLASSES.index)
    attempts = digest.read_attempts(synthetic_run / "candidates/c000")
    for row in a:
        mine = [x for x in attempts if x.data["task"] == row[0]]
        traced = [x for x in mine if x.traced]
        refusals = sum(digest._effect_totals(x.summary())["refuse"] for x in traced)
        assert row[6] == digest._half_up(Fraction(refusals, len(traced)), 1)
        cost = sum(Fraction(str(x.data["cost_usd"])) for x in mine) / len(mine)
        assert row[11] == digest._half_up(cost, 2)
    flaky0 = next(r for r in a if r[0] == sorted(tasks)[15])  # 11-01: 4 traced, refusals 2 each
    assert flaky0[2:7] == ["4/5", "3", "0.0", "0.0", "2.0"] and flaky0[10] == "task.close@task.close x4"
    assert flaky0[12] == "infra x1, manager_done x4"
    b = table_rows(text, "B. Rule decisions")
    assert b == sorted(b, key=lambda r: (-int(r[3]), r[:3]))
    assert ["task.verify", "task.close", "refuse", "103", "29", "74", "20"] in b
    c = table_rows(text, "C. End reasons")
    assert c == [["infra", "0", "0", "1"], ["manager_done", "74", "30", "0"]]
    assert digest._half_up(Fraction(1, 4), 1) == "0.3" and digest._half_up(0.125, 2) == "0.13"
    assert digest._half_up(Fraction(5, 3), 1) == "1.7" and digest._half_up(2, 0) == "2"


def test_q_e3_6_candidates_table(synthetic_run):
    """Q-E3-6 (04 section 7.4; EP-32, EP-33): one row per finished candidate in id order, the parent marked, the
    30 newest kept with the count left out; with the digest under 12 KB; same bytes on rebuild. The stage 2 total
    is counted from the attempts, as in tasks/index.md, whatever decision.json says."""
    decision = synthetic_run / "candidates/c001/decision.json"
    write_json(decision, {**json.loads(decision.read_text()), "full": {"total": 99}})
    scores = {"c000": noise_score(synthetic_run)}
    table = digest.candidates_table(synthetic_run, "c000", scores)
    rows = table_rows("T\n\n" + table, "T")
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    assert rows == [
        ["c000 <- parent", "v000-base", "-", "-", "-", "13.80", "-", "-", "-"],
        ["c001", "v001-r1", "c000", "rejected:below_parent_mean", "task.verify@task.close refuse>=1", "total 11",
         tasks[11], tasks[10], "task.verify, team.min, plan.amend, member.idle"]]
    digest_text = digest.failure_digest(synthetic_run, "c000", run_classes(synthetic_run)["c000"])
    assert len((table + digest_text).encode()) < 12_000

    for i in range(3, 38):
        cid = f"c{i:03d}"
        write_json(synthetic_run / f"candidates/{cid}/meta.json", meta(cid, f"v{i:03d}-r{i}", "c001", "void",
                                                                       "void:interrupted"))
    many = digest.candidates_table(synthetic_run, "c001", scores)
    rows = table_rows("T\n\n" + many, "T")
    assert len(rows) == 30 and rows[0][0] == "c008" and rows[-1][0] == "c037"
    assert many.endswith("(7 older candidates not shown)\n") and "<- parent" not in many
    assert digest.candidates_table(synthetic_run, "c001", scores) == many
    assert len((many + digest_text).encode()) < 12_000


def test_q_e3_7_rule_activity_table(synthetic_run):
    """Q-E3-7 (WE3.6, 05 XP-12): one row per rule, hook and effect with counts per pass and in total, equal to the
    sums of the summary.json files (a double refusal counts once per rule); same bytes on rebuild; the hand-over
    material (c000's attempt folders and this table) holds no verifier file."""
    dest = synthetic_run / "host" / "rule-activity.md"
    digest.write_rule_activity(synthetic_run, "c000", dest, stage="noise")
    text = dest.read_text()
    rows = table_rows(text, "one column per `evaluate.sh` call.")
    header = text.split("call.\n\n", 1)[1].splitlines()[0]
    passes = " | ".join(f"host/c000/eval/noise-{p}" for p in range(1, 6))
    assert header == f"| rule | hook | effect | {passes} | total |"
    expected: Counter = Counter()
    per_pass: dict[str, Counter] = {}
    for a in digest.read_attempts(synthetic_run / "candidates/c000"):
        if a.data["stage"] != "noise" or not a.traced:
            continue
        summary = json.loads((a.folder / "summary.json").read_text())
        for rule, stats in summary["rules"].items():
            for hook, counts in stats["by_hook"].items():
                for effect in ("refuse", "defer", "notify", "route"):
                    if counts[effect]:
                        expected[(rule, hook, effect)] += counts[effect]
                        per_pass.setdefault(a.data["source"]["out"], Counter())[(rule, hook, effect)] += counts[effect]
    assert {(r[0], r[1], r[2]): int(r[-1]) for r in rows} == dict(expected)
    for r in rows:
        assert [int(x) for x in r[3:8]] == [per_pass[f"host/c000/eval/noise-{p}"][(r[0], r[1], r[2])]
                                            for p in range(1, 6)]
    refuse = {(r[0], r[1]): int(r[-1]) for r in rows if r[2] == "refuse"}
    assert refuse[("task.close", "task.close")] == refuse[("task.verify", "task.close")] == 98
    before = dest.read_bytes()
    digest.write_rule_activity(synthetic_run, "c000", dest, stage="noise")
    assert dest.read_bytes() == before
    bundle = [p for p in (synthetic_run / "candidates/c000/tasks").rglob("*")]
    assert not [p for p in bundle if "verifier" in p.parts or (p.is_file() and DECOY in p.read_text())]


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-1 the layout checker, on a synthetic tree


def test_q_e3_1_layout_checker(synthetic_run):
    """Q-E3-1 (02 section 2.2; EA-4, EA-6): the synthetic run matches the layout; each departure is reported."""
    rebuild(synthetic_run)
    (synthetic_run / "host/rule-activity.md").unlink()
    assert digest.check_layout(synthetic_run) == []
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    c000, c001 = synthetic_run / "candidates/c000", synthetic_run / "candidates/c001"
    shutil.copytree(c001 / f"tasks/{tasks[0]}", c001 / "tasks/instance_fixture__held-out")
    (c000 / "proposal.md").write_text("x")  # EA-4: c000 has none
    (c001 / "host").mkdir()  # nothing of host/ inside candidates/
    shutil.copytree(FIXTURES / "trial-decisions/verifier", c001 / f"tasks/{tasks[0]}/attempt-1/verifier")
    (c001 / f"tasks/{tasks[1]}/attempt-1.tmp").mkdir()
    (c001 / f"tasks/{tasks[2]}/attempt-1/sessions/notes.txt").write_text("x")
    os.symlink(c000 / "meta.json", c001 / f"tasks/{tasks[3]}/attempt-1/link.json")
    shutil.copytree(c000 / f"tasks/{tasks[0]}/attempt-6", c001 / f"tasks/{tasks[0]}/attempt-9")  # a sentinel misfiled
    (synthetic_run / "evolve.log").write_text("")
    held_out = "candidates/c001/tasks/instance_fixture__held-out"
    assert sorted(digest.check_layout(synthetic_run)) == sorted([
        "evolve.log: not part of a run folder",
        "candidates/c000/proposal.md: not part of a candidate folder",
        "candidates/c001/host: not part of a candidate folder",
        f"candidates/c001/tasks/{tasks[0]}/attempt-1/verifier: not part of an attempt folder",
        f"candidates/c001/tasks/{tasks[1]}/attempt-1.tmp: not part of a task folder",
        f"candidates/c001/tasks/{tasks[2]}/attempt-1/sessions/notes.txt: not a session file",
        f"candidates/c001/tasks/{tasks[3]}/attempt-1/link.json: a symbolic link",
        f"candidates/c001/tasks/{tasks[3]}/attempt-1/link.json: not part of an attempt folder",
        f"candidates/c001/tasks/{tasks[0]}/attempt-9/attempt.json: names c000/{tasks[0]}/attempt-6, not its own folder",
        f"{held_out}: not an EVOLVE task",
        *(f"{held_out}/attempt-{n}/attempt.json: names c001/{tasks[0]}/attempt-{n}, not its own folder"
          for n in (1, 2)),
    ])


# --------------------------------------------------------------------------------------------------------------------
# Review findings: behaviour at the edges


def test_q_e3_2_a_rule_invalid_trial_counts_as_a_fail_whatever_its_reward(tmp_path, run_dir):
    """Q-E3-2 (cli.md `outcome`: `invalid` counts as a fail, its reward still recorded): a rule_invalid trial with
    reward 1 has `pass: false`, and every count built on it agrees: index, history, task_classes, stage 2 total."""
    ds = dataset("fixture-2")
    trials = copy_trials(tmp_path / "jobs")
    write_json(run_dir / "state.json", {"kernel_sha256": "0" * 64,
                                        "dataset": {"name": "fixture-2", "hash": ds.hash, "tasks": list(ds.tasks)}})
    invalid_pass = {**trial_entry(TASK_A, "E"), "reward": 1}
    for cid, parent in (("c000", None), ("c001", "c000")):
        write_json(run_dir / f"candidates/{cid}/meta.json", meta(cid, f"v{cid[1:]}-x", parent, "rejected"))
    collect(run_dir, "c000", results_of([invalid_pass, trial_entry(TASK_B, "1")], "noise-1"), trials, ds,
            "host/c000/eval/noise-1", "noise")
    collect(run_dir, "c001", results_of([invalid_pass, trial_entry(TASK_B, "1")], "full-1"), trials, ds,
            "host/c001/eval/full-1", "full")
    record = json.loads((attempt_folder(run_dir, "c000", TASK_A, 1) / "attempt.json").read_text())
    assert (record["pass"], record["validity"], record["scored"]) == (False, "rule_invalid", True)
    classes = {TASK_A: "unknown", TASK_B: "unknown"}
    index = digest.write_index(run_dir, "c000", classes, None).read_text()
    assert f"| [{TASK_A}]({TASK_A}/task.md) | unknown | - | 1/1 | 0 | nE |" in index
    assert digest.write_index(run_dir, "c001", classes, None).read_text().startswith(
        "always 0 · never 0 · flaky 0 · unknown 2 · stage 2 total 1\n")
    assert f"| c000 | v000-x | - | {TASK_A} | 1 | noise | RULE_ERROR |" in digest.write_history(run_dir).read_text()
    tc = json.loads(digest.write_task_classes(run_dir, classes, HEALTH).read_text())
    assert tc["totals"] == [1] and tc["tasks"][TASK_A]["pattern"] == "E" and tc["tasks"][TASK_A]["passed"] == 0
    assert "| c001 | v001-x | c000 | - | - | total 1 |" in digest.candidates_table(run_dir, "c000", {})


def test_q_e3_3_line_separators_inside_json_strings(tmp_path, run_dir, capsys, monkeypatch):
    """Q-E3-3, Q-E3-6: U+2028, U+2029 and U+0085 inside JSON strings are not line breaks: the trace renders,
    `L<n>` and session pointers name the right lines, and render_session prints one block per line."""
    trials = copy_trials(tmp_path / "jobs")
    decorum_dir = trials / "trial-decisions/agent/decorum"
    odd = "a\u2028b\u2029c\u0085d"
    forum = decorum_dir / "forum.jsonl"
    forum_lines = forum.read_text(encoding="utf-8").count("\n")
    refused_line, refused = refusal(jsonl(forum))
    assert refused["member"] == "m2"
    # the odd characters sit before the refused decision and before its tool call: a miscount shifts their L<n>
    post = first_line(jsonl(forum), lambda e: e["kind"] == "post")
    assert post < refused_line
    post_text = edit_line(forum, post, set_post_text(odd))["post"]["text"]
    (session,) = (decorum_dir / "sessions/m2").glob("*.jsonl")
    call = tool_call_line(jsonl(session), refused["tool_call_id"])
    edit_line(session, text_line_before(jsonl(session), call), lambda o: text_item(o).update(text=odd))
    assert odd in forum.read_text(encoding="utf-8") and odd in session.read_text(encoding="utf-8")
    (folder, *_) = collect(run_dir, "c000", RESULTS, trials, dataset("fixture-2"), "host/c000/eval/noise-1", "noise")
    text = (folder / "trial.md").read_text(encoding="utf-8")
    copied = {a: (folder / f"sessions/{a}.jsonl").read_text(encoding="utf-8") for a in ("manager", "m1", "m2")}
    pointed = check_pointers(text, (folder / "forum.jsonl").read_text(encoding="utf-8"), copied)
    assert refused_line in pointed and f"sessions/m2.jsonl:L{call}" in text and f"  > {post_text}" in text
    assert f"forum.jsonl ({forum_lines} lines)" in text
    monkeypatch.chdir(folder)
    from loop import render_session
    assert render_session.main(["sessions/m2.jsonl"]) == 0
    assert len(re.findall(r"^### L\d+ · ", capsys.readouterr().out, re.M)) == copied["m2"].count("\n")


def test_q_e3_2_a_trace_that_does_not_render_still_gets_its_folder(tmp_path, run_dir, caplog):
    """Q-E3-2 (EA-19: one folder per trial): a truncated forum.jsonl gets the short trial.md with a warning and
    leaves no attempt-N.tmp; the digest skips its broken line; a missing forum.jsonl is named; a schema 1 trace is
    an error and leaves nothing behind."""
    trials = copy_trials(tmp_path / "jobs")
    ds = dataset("fixture-2")
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "0" * 64, "0" * 64, ds, (), "local", 1.5)
    trial = {**RESULTS["attempts"][0]["trials"][0], "trial_dir": str(trials / "trial-decisions/agent/decorum")}
    forum = trials / "trial-decisions/agent/decorum/forum.jsonl"
    whole = forum.read_text()
    assert len(split_lines(whole)[-1]) > 40  # the cut breaks the last line only
    forum.write_text(whole[:-40])
    cdir = run_dir / "candidates/c000"
    folder = digest.write_attempt(trial, cdir, "noise", 1, call=call).folder
    assert (folder / "trial.md").read_text().splitlines()[2] == (
        "The trace does not render (see summary.json and forum.jsonl); infra_reason none.")
    assert "does not render" in caplog.text and not list(cdir.rglob("*.tmp"))
    assert len(digest.read_attempts(cdir)[0].events()) == len(split_lines(whole)) - 1

    forum.unlink()
    folder = digest.write_attempt(trial, cdir, "noise", 2, call=call).folder
    assert (folder / "trial.md").read_text().splitlines()[2] == (
        "No usable kernel output: forum.jsonl missing; infra_reason none.")
    write_json(run_dir / "state.json", {"dataset": {"name": "fixture-2", "hash": ds.hash, "tasks": list(ds.tasks)}})
    assert "A. Per task" in digest.failure_digest(run_dir, "c000", {TASK_A: "flaky", TASK_B: "unknown"})

    forum.write_text(whole.replace('"schema":2', '"schema":1', 1))
    with pytest.raises(digest.TraceSchemaError):
        digest.write_attempt(trial, cdir, "noise", 3, call=call)
    assert not (cdir / f"tasks/{TASK_A}/attempt-3").exists() and not list(cdir.rglob("*.tmp"))


def test_q_e3_2_task_text_keeps_its_line_endings(tmp_path, monkeypatch, run_dir):
    """Q-E3-2 (EP-13; layouts.md section 7): task.md holds the instruction text with no line-ending change."""
    task = "instance_fixture__crlf-1"
    (tmp_path / "v2/tasks" / task).mkdir(parents=True)
    (tmp_path / "v2/tasks" / task / "instruction.md").write_bytes(b"Fix it.\r\nThen test.\r\n")
    monkeypatch.setenv("SWEPRO_DIR", str(tmp_path))
    ds = dataset_file.Dataset(tmp_path / "crlf.json", "crlf", "crlf", "swebenchpro", (task,), "0" * 12,
                              {task: {"repo": "o/r"}})
    path = digest.write_task_md(task, run_dir / "t", ds)
    assert path.read_bytes() == f"# {task}\n\nrepository: o/r\n\nFix it.\r\nThen test.\r\n".encode()


def test_q_e3_7_scrub_boundary():
    """Q-E3-7 (EP-43): a prefix is scrubbed unless a letter or digit follows it."""
    prefixes = {"/Users/x": "<host>"}
    assert digest.scrub_paths("/Users/x. /Users/xy /Users/x-old/a /Users/x_1 /Users/x /Users/x/a /Users/x9",
                              prefixes) == "<host>. /Users/xy <host>-old/a <host>_1 <host> <host>/a /Users/x9"


def test_q_e3_3_rule_table_sum_row():
    """Q-E3-3 (04 section 6.1): the last row sums the rule and hook pairs not shown and says how many; it is left
    out when every pair is shown."""
    _, summary, _ = fixture_inputs("trial-decisions")
    rows = digest._rule_table(summary)
    pairs = sum(len(r["by_hook"]) for r in summary["rules"].values())
    assert rows[-1].startswith(f"| ({pairs - (len(rows) - 3)} other rule hooks) |  |  | ")
    shown = json.loads(json.dumps(summary))
    shown["rules"]["task.close"]["by_hook"]["thread.post"] = {**shown["rules"]["task.close"]["by_hook"]["task.close"]}
    shown["rules"] = {k: v for k, v in shown["rules"].items() if k in ("task.close", "task.verify")}
    rows = digest._rule_table(shown)
    assert len(rows) == 2 + 3 and not any("other rule hooks" in r for r in rows)


def test_q_e3_1_layout_checker_reports_bad_files_instead_of_raising(synthetic_run):
    """Q-E3-1: a malformed attempt.json or state.json, a sessions file, missing run-level files and an id that is not
    `c` and three digits (EA-11) are findings; the checker never raises."""
    rebuild(synthetic_run)
    (synthetic_run / "host/rule-activity.md").unlink()
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    attempt = synthetic_run / f"candidates/c001/tasks/{tasks[0]}/attempt-1"
    (attempt / "attempt.json").write_text("{not json")
    shutil.rmtree(attempt / "sessions")
    (attempt / "sessions").write_text("x")
    (synthetic_run / "state.json").write_text("[]")
    (synthetic_run / "spend.json").unlink()
    (synthetic_run / "history.md").unlink()
    shutil.copytree(synthetic_run / "candidates/c002", synthetic_run / "candidates/c0003")
    where = f"candidates/c001/tasks/{tasks[0]}/attempt-1"
    assert sorted(digest.check_layout(synthetic_run)) == sorted([
        "spend.json: missing", "history.md: missing", "state.json: does not parse or names no dataset.tasks",
        f"{where}/attempt.json: does not parse", f"{where}/sessions: not a folder",
        "candidates/c0003: not a candidate folder"])


def test_q_e3_2_fallback_cost_must_be_positive():
    """Q-E3-2 (EA-24, EA-25): the one cost rule: an estimate is never 0; faux keeps its recorded cost."""
    trial = {"cost_usd": None}
    assert digest.trial_cost(trial, "local", 1.5) == (1.5, "estimate")
    assert digest.trial_cost({"cost_usd": 0}, "prime", 1.5) == (1.5, "estimate")
    assert digest.trial_cost(trial, "faux", 1.5) == (0.0, "results")
    assert digest.trial_cost({"cost_usd": 0.25}, "local", 1.5) == (0.25, "results")
    from loop import archive
    assert archive.trial_cost is digest.trial_cost  # one rule, imported where evolve.py and finalists.py look
    for bad in (0, 0.0, -1.0):
        with pytest.raises(ValueError, match="positive"):
            digest.trial_cost(trial, "local", bad)


# --------------------------------------------------------------------------------------------------------------------
# Second review: malformed traces never reach the archive; the checker never follows a link


def summary_variants() -> dict[str, str]:
    good = json.loads((FIXTURES / "trial-decisions/agent/decorum/summary.json").read_text())
    no_plan = {k: v for k, v in good.items() if k != "plan"}
    bad_count = json.loads(json.dumps(good))
    bad_count["rules"]["task.close"]["by_hook"]["task.close"]["refuse"] = "1"
    return {"no plan": json.dumps(no_plan), "rules a list": json.dumps({**good, "rules": []}),
            "a JSON list": "[1, 2]", "a count as text": json.dumps(bad_count),
            "members a dict": json.dumps({**good, "members": {"m1": {}}})}


@pytest.mark.parametrize("variant", sorted(summary_variants()))
def test_q_e3_2_a_summary_the_loop_cannot_read_is_not_archived(variant, tmp_path, run_dir, caplog):
    """Q-E3-2 (EA-19, EP-17): a summary.json without the shape the loop reads is not copied, the attempt is
    untraced with the short trial.md, and the digest, the rule-activity table and task_classes.json still build."""
    trials = copy_trials(tmp_path / "jobs")
    (trials / "trial-decisions/agent/decorum/summary.json").write_text(summary_variants()[variant])
    ds = dataset("fixture-2")
    write_json(run_dir / "state.json", {"kernel_sha256": "0" * 64,
                                        "dataset": {"name": "fixture-2", "hash": ds.hash, "tasks": list(ds.tasks)}})
    write_json(run_dir / "candidates/c000/meta.json", meta("c000", "v000-base", None, "flagged"))
    (folder, *_) = collect(run_dir, "c000", RESULTS, trials, ds, "host/c000/eval/noise-1", "noise")
    assert not (folder / "summary.json").exists() and (folder / "forum.jsonl").exists()
    assert (folder / "trial.md").read_text().splitlines()[2] == (
        "No usable kernel output: summary.json not readable; infra_reason none.")
    assert "not a schema 2 summary the loop can read" in caplog.text
    attempts = digest.read_attempts(run_dir / "candidates/c000")
    assert not next(a for a in attempts if a.folder == folder).traced
    classes = {TASK_A: "flaky", TASK_B: "unknown"}
    assert "A. Per task" in digest.failure_digest(run_dir, "c000", classes)
    digest.write_rule_activity(run_dir, "c000", run_dir / "host/rule-activity.md")
    assert json.loads(digest.write_task_classes(run_dir, classes, HEALTH).read_text())["passes"] == 1


def test_q_e3_2_schema_1_summary_and_empty_forum(tmp_path, run_dir):
    """Q-E3-2 (EP-17): a schema 1 summary.json is an error that leaves nothing behind; an empty forum.jsonl gets the
    short trial.md."""
    trials = copy_trials(tmp_path / "jobs")
    decorum_dir = trials / "trial-decisions/agent/decorum"
    ds = dataset("fixture-2")
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "0" * 64, "0" * 64, ds, (), "local", 1.5)
    trial = {**RESULTS["attempts"][0]["trials"][0], "trial_dir": str(decorum_dir)}
    cdir = run_dir / "candidates/c000"
    good = (decorum_dir / "summary.json").read_text()
    (decorum_dir / "summary.json").write_text(good.replace('"schema_version": 2', '"schema_version": 1', 1))
    with pytest.raises(digest.TraceSchemaError):
        digest.write_attempt(trial, cdir, "noise", 1, call=call)
    assert not cdir.exists()  # neither the attempt nor task.md
    (decorum_dir / "summary.json").write_text(good)
    (decorum_dir / "forum.jsonl").write_text("")
    folder = digest.write_attempt(trial, cdir, "noise", 1, call=call).folder
    assert (folder / "trial.md").read_text().splitlines()[2].startswith("The trace does not render")


def test_q_e3_3_carriage_returns_and_whole_tool_call_ids(tmp_path, run_dir):
    """Q-E3-3: a CR in a post or a table cell never breaks a line of trial.md; a session pointer matches the whole
    tool call id, not a longer id that contains it."""
    trials = copy_trials(tmp_path / "jobs")
    decorum_dir = trials / "trial-decisions/agent/decorum"
    forum = decorum_dir / "forum.jsonl"
    post = first_line(jsonl(forum), lambda e: e["kind"] == "post")
    post_text = edit_line(forum, post, set_post_text("one\rtwo\r\nthree"))["post"]["text"]
    summary = decorum_dir / "summary.json"
    s = json.loads(summary.read_text())
    task = s["plan"]["tasks"][0]
    task["title"] = "Implement\rit"
    summary.write_text(json.dumps(s, indent=2, ensure_ascii=False))
    _, refused = refusal(jsonl(forum))
    assert refused["member"] == "m2"
    (session,) = (decorum_dir / "sessions/m2").glob("*.jsonl")
    call = tool_call_line(jsonl(session), refused["tool_call_id"])
    longer = refused["tool_call_id"] + "_older"  # holds the id, on a line before the one making the call
    edit_line(session, text_line_before(jsonl(session), call), lambda o: text_item(o).update(text=longer))
    (folder, *_) = collect(run_dir, "c000", RESULTS, trials, dataset("fixture-2"), "host/c000/eval/noise-1", "noise")
    text = (folder / "trial.md").read_text(encoding="utf-8", newline="")
    mentions = post_text.removesuffix("one\rtwo\r\nthree")  # "@m1 " for the fixture's post to m1
    assert "\r" not in text and f"  > {mentions}one\n  > two\n  > three\n" in text
    assert f"| {task['id']} | Implement it |" in text
    assert longer in (folder / "sessions/m2.jsonl").read_text()
    assert f"sessions/m2.jsonl:L{call}" in text


def test_write_atomic_leaves_no_tmp_on_failure(tmp_path, monkeypatch):
    """EA-10: a failed atomic write leaves neither the file nor `<name>.tmp`."""
    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(digest.os, "replace", fail)
    with pytest.raises(OSError):
        digest._write_atomic(tmp_path / "history.md", "x")
    assert list(tmp_path.iterdir()) == []


def test_q_e3_1_layout_checker_never_follows_a_link(synthetic_run, tmp_path):
    """Q-E3-1: a symbolic link is reported and never descended into (no host file name is listed); a malformed
    meta.json is a finding."""
    rebuild(synthetic_run)
    (synthetic_run / "host/rule-activity.md").unlink()
    outside = tmp_path / "outside"
    for name in ("secret-a", "secret-b"):
        (outside / name).mkdir(parents=True)
        (outside / name / "passwd").write_text("x")
    tasks_dir = synthetic_run / "candidates/c001/tasks"
    os.symlink(outside, tasks_dir / "linked-task")
    os.symlink(outside, synthetic_run / "candidates/c009")
    (synthetic_run / "candidates/c002/meta.json").write_text("{")
    problems = digest.check_layout(synthetic_run)
    assert sorted(problems) == sorted(["candidates/c001/tasks/linked-task: a symbolic link",
                                       "candidates/c009: a symbolic link", "candidates/c002/meta.json: does not parse"])
    assert "secret" not in "".join(problems)
    shutil.rmtree(synthetic_run / "candidates")
    os.symlink(outside, synthetic_run / "candidates")
    assert digest.check_layout(synthetic_run) == ["candidates: a symbolic link"]


# --------------------------------------------------------------------------------------------------------------------
# Third review


def test_q_e3_2_summary_that_is_not_utf8_is_not_archived(tmp_path, run_dir):
    """Q-E3-2: a summary.json with invalid UTF-8 inside a string is not readable: it is not copied, so no strict
    reader (digest, rule-activity table, task_classes.json) can fail on it."""
    trials = copy_trials(tmp_path / "jobs")
    summary = trials / "trial-decisions/agent/decorum/summary.json"
    title = json.dumps(json.loads(summary.read_text())["plan"]["tasks"][0]["title"], ensure_ascii=False).encode()
    assert title in summary.read_bytes()
    summary.write_bytes(summary.read_bytes().replace(title, b'"[bad \xff byte]"', 1))
    ds = dataset("fixture-2")
    write_json(run_dir / "state.json", {"kernel_sha256": "0" * 64,
                                        "dataset": {"name": "fixture-2", "hash": ds.hash, "tasks": list(ds.tasks)}})
    write_json(run_dir / "candidates/c000/meta.json", meta("c000", "v000-base", None, "flagged"))
    (folder, *_) = collect(run_dir, "c000", RESULTS, trials, ds, "host/c000/eval/noise-1", "noise")
    assert not (folder / "summary.json").exists()
    assert (folder / "trial.md").read_text().splitlines()[2] == (
        "No usable kernel output: summary.json not readable; infra_reason none.")
    classes = {TASK_A: "flaky", TASK_B: "unknown"}
    assert "A. Per task" in digest.failure_digest(run_dir, "c000", classes)
    digest.write_rule_activity(run_dir, "c000", run_dir / "host/rule-activity.md")
    digest.write_task_classes(run_dir, classes, HEALTH)


@pytest.mark.parametrize("change, raises", [
    (lambda forum, summary: (forum.replace('"schema":2,', "", 1), summary), False),
    (lambda forum, summary: (forum, summary.replace('"schema_version": 2,', "", 1)), False),
    (lambda forum, summary: (forum.replace('"schema":2', '"schema":3', 1), summary), True),
], ids=["forum names no schema", "summary names no schema", "forum names schema 3"])
def test_q_e3_2_a_missing_schema_is_untraced_another_schema_raises(change, raises, tmp_path, run_dir):
    """Q-E3-2 (EP-17): a trace that names no schema gets the short trial.md, in forum.jsonl and summary.json alike;
    one that names another schema is an error."""
    trials = copy_trials(tmp_path / "jobs")
    decorum_dir = trials / "trial-decisions/agent/decorum"
    forum, summary = change((decorum_dir / "forum.jsonl").read_text(), (decorum_dir / "summary.json").read_text())
    (decorum_dir / "forum.jsonl").write_text(forum)
    (decorum_dir / "summary.json").write_text(summary)
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "0" * 64, "0" * 64, dataset("fixture-2"), (),
                       "local", 1.5)
    trial = {**RESULTS["attempts"][0]["trials"][0], "trial_dir": str(decorum_dir)}
    if raises:
        with pytest.raises(digest.TraceSchemaError):
            digest.write_attempt(trial, run_dir / "candidates/c000", "noise", 1, call=call)
        return
    folder = digest.write_attempt(trial, run_dir / "candidates/c000", "noise", 1, call=call).folder
    assert (folder / "trial.md").read_text().splitlines()[3:] == UNTRACED_TAIL


def test_q_e3_2_integer_valued_floats_count_as_integers(tmp_path, run_dir):
    """Q-E3-2 (TR-5): a count written as `2.0` is the integer 2: the summary is archived and counts print whole."""
    trials = copy_trials(tmp_path / "jobs")
    summary = trials / "trial-decisions/agent/decorum/summary.json"
    summary.write_text(summary.read_text().replace('"schema_version": 2', '"schema_version": 2.0', 1)
                       .replace('"refuse": 1,', '"refuse": 1.0,'))
    ds = dataset("fixture-2")
    write_json(run_dir / "candidates/c000/meta.json", meta("c000", "v000-base", None, "flagged"))
    (folder, *_) = collect(run_dir, "c000", RESULTS, trials, ds, "host/c000/eval/noise-1", "noise")
    assert (folder / "summary.json").read_bytes() == summary.read_bytes()
    assert "| task.verify | test_run | task.close | 3 | 2 | 1 | 0 | 0 | 0 | 0 |" in (folder / "trial.md").read_text()
    table = digest.write_rule_activity(run_dir, "c000", run_dir / "host/rule-activity.md").read_text()
    assert "| task.verify | task.close | refuse | 2 | 2 |" in table  # with trial-failed


# --------------------------------------------------------------------------------------------------------------------
# E3 milestone review


def test_q_e3_6_digest_and_table_stay_within_12_kb(synthetic_run, monkeypatch):
    """Q-E3-6 (EP-33; review F5): with 35 finished candidates whose fixes and lost name 20 long task ids each, the
    candidates table turns those lists into counts, then drops its oldest rows, and says both; the failure digest
    gives up its smallest rule-decision rows first; together they stay under 12 KB, rebuilt to the same bytes."""
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    for i in range(3, 38):
        cid = f"c{i:03d}"
        write_json(synthetic_run / f"candidates/{cid}/meta.json",
                   meta(cid, f"v{i:03d}-r{i}", "c001", "rejected", "rejected:below_parent_mean_with_a_long_code"))
        write_json(synthetic_run / f"candidates/{cid}/decision.json", {"fixes": tasks, "lost": tasks[::-1]})
    scores = {"c000": noise_score(synthetic_run)}
    table = digest.candidates_table(synthetic_run, "c001", scores)
    assert len(table.encode()) <= digest.CANDIDATES_TABLE_BYTES
    assert "(fixes and lost as counts: size budget; the task ids are in each decision.json)" in table
    assert "| 20 tasks | 20 tasks |" in table and tasks[0] not in table
    rows = table_rows("T\n\n" + table, "T")
    left = re.search(r"\((\d+) older candidates not shown\)", table)
    assert left and int(left.group(1)) + len(rows) == 37 and rows[-1][0] == "c037"
    assert digest.candidates_table(synthetic_run, "c001", scores) == table
    classes = run_classes(synthetic_run)["c000"]
    text = digest.failure_digest(synthetic_run, "c000", classes)
    assert len((table + text).encode()) < 12_000

    full = text
    monkeypatch.setattr(digest, "FAILURE_DIGEST_BYTES", len(full.encode()) - 1)
    cut = digest.failure_digest(synthetic_run, "c000", classes)
    assert len(cut.encode()) <= len(full.encode()) - 1
    assert re.search(r"\(\d+ rule decisions with the smallest totals not shown: size budget\)", cut)
    assert table_rows(cut, "A. Per task") == table_rows(full, "A. Per task")
    assert table_rows(cut, "B. Rule decisions") == table_rows(full, "B. Rule decisions")[:len(
        table_rows(cut, "B. Rule decisions"))]


def test_ea_10_attempt_files_and_folders_are_flushed_before_the_rename(tmp_path, run_dir, monkeypatch):
    """EA-10 (review F3): every file of `attempt-N.tmp/`, its `sessions/` and the folder itself are flushed to disk
    before the rename, and the task folder after it."""
    events: list[tuple[str, str]] = []
    real_replace = digest.os.replace
    monkeypatch.setattr(digest, "fsync_file", lambda f: events.append(("file", Path(f.name).name)))
    monkeypatch.setattr(digest, "fsync_dir", lambda p: events.append(("dir", Path(p).name)))

    def replace(src, dst):
        events.append(("rename", Path(dst).name))
        real_replace(src, dst)

    monkeypatch.setattr(digest.os, "replace", replace)
    trials = copy_trials(tmp_path / "jobs")
    (folder, *_) = collect(run_dir, "c000", RESULTS, trials, dataset("fixture-2"), "host/c000/eval/noise-1", "noise")
    first = events[:events.index(("rename", "attempt-1")) + 2]
    files = {p.name for p in folder.rglob("*") if p.is_file()}
    assert {name for kind, name in first if kind == "file"} == files
    assert ("dir", "sessions") in first and first[-3:] == [("dir", "attempt-1.tmp"), ("rename", "attempt-1"),
                                                           ("dir", folder.parent.name)]
