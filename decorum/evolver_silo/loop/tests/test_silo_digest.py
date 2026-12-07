"""Digest and render_session tests on Silo-Bench team trials (the evidence of the Silo-Bench Evolver).

A trial folder is what Silo-Bench's `src/decorum_bridge.py` writes: `agent/decorum/` with `summary.json`,
`transcript.jsonl`, `rule_log.jsonl`, one session per agent, and the files that must never reach the evidence
(`case/`, `job.json`, `bridge.log`, `record.json`, `kernel_exit.json`). The trials here are copies of the scripted
fixture trial (`fixtures/trial-silo`, a clean run with no blocks), some changed per test, and `blocked_trial`: the
same scripted team under a chain wiring 0-1-2-3-4 and the rule `hear_before_finalize`, written here in the bridge's
format, with blocks by the rule and by the wiring. Free: no network, no key.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest

from conftest import EVOLVER, LOOP_FIXTURES
from loop import behaviour, dataset_file, digest, paths, render_session
from loop.render_session import split_lines

SILO_TRIAL = LOOP_FIXTURES / "trial-silo"
DECOY = "DECORUM-FIXTURE-DECOY-EXPECTED-ANSWER"
TASK_A, TASK_B = "I-01_s0", "I-02_s0"
AGENTS = tuple(f"agent-{i}" for i in range(5))
COPIED = {"attempt.json", "trial.md", "summary.json", "transcript.jsonl", "rule_log.jsonl",
          *(f"sessions/{a}/{a}.jsonl" for a in AGENTS)}
ATTEMPT_KEYS = ["schema_version", "candidate", "task", "attempt", "stage", "for_candidate", "sentinel_kind", "pass",
                "valid", "validity", "scored", "rule_errors", "end_reason", "infra_reason", "infra_retries", "cost_usd",
                "cost_source", "duration_sec", "version_sha256", "kernel_sha256", "source"]
SECTIONS = ["## Signals", "## Rules in force", "## Wiring", "## Agents", "## Rounds", "## Files"]
RULE = {"name": "hear_before_finalize", "applies_to": "finalize", "max_blocks": 3,
        "statement": "Do not finalize before you have heard from at least two other agents."}
CHAIN = [[0, 1], [1, 2], [2, 3], [3, 4]]
GENERIC = {"send_message": "post", "receive_messages": "read", "wait": "wait", "submit_result": "finalize"}


# --------------------------------------------------------------------------------------------------------------------
# Trial folders and the dataset


@pytest.fixture
def ds(tmp_path, monkeypatch) -> dataset_file.Dataset:
    """A two-task `silobench` dataset file and its task folders (instruction text only), as `make_datasets.py`
    lays them out; `SILO_TASKS_DIR` points at the folders."""
    tasks = tmp_path / "silo-tasks"
    for task in (TASK_A, TASK_B):
        (tasks / task).mkdir(parents=True)
        (tasks / task / "instruction.md").write_text(f"# {task}: Global Max\n\nFind the global maximum.\n")
    monkeypatch.setenv("SILO_TASKS_DIR", str(tasks))
    meta = {t: {"repo": f"silo-bench/{t.split('_')[0]}", "language": "paradigm-i", "patch_lines": 5}
            for t in (TASK_A, TASK_B)}
    path = tmp_path / "splits" / "silo-2.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"schema_version": 1, "name": "silo-2", "benchmark": "silobench",
                                "tasks": [TASK_A, TASK_B],
                                "hash": dataset_file.content_hash("silobench", [TASK_A, TASK_B]), "task_meta": meta}))
    return dataset_file.load(path)


def decorum(trial: Path) -> Path:
    return trial / "agent" / "decorum"


def add_decoys(trial: Path) -> None:
    """The files of a real trial folder that the evidence must never hold, each carrying the decoy marker."""
    d = decorum(trial)
    case = d / "case" / "I-01_p2p_scripted_20261206160527"
    (case / "logs").mkdir(parents=True)
    (case / "metadata.json").write_text(json.dumps({"task": {"expected_output": {"answer": DECOY}}}))
    (case / "results.json").write_text(json.dumps({"ground_truth": [DECOY] * 5}))
    (case / "transcript.jsonl").write_text(json.dumps({"seq": 0, "note": DECOY}) + "\n")
    (case / "logs" / "agent-000.jsonl").write_text(json.dumps({"event": "llm_response", "response": DECOY}) + "\n")
    (d / "job.json").write_text(json.dumps({"out": str(d), "note": DECOY}))
    (d / "record.json").write_text(json.dumps({"case_dir": str(case), "note": DECOY}))
    (d / "bridge.log").write_text(f"{DECOY}\n")
    (trial / "verifier" / "test-output.txt").write_text(f"{DECOY}\n")


def clean_trial(dest: Path, name: str = "I-01_s0__clean") -> Path:
    """A copy of the fixture trial (all five agents finalize the right answer in round 3; no blocks), with decoys."""
    shutil.copytree(SILO_TRIAL, dest / name)
    add_decoys(dest / name)
    return dest / name


def edit_summary(trial: Path, change) -> None:
    path = decorum(trial) / "summary.json"
    summary = json.loads(path.read_text())
    change(summary)
    path.write_text(json.dumps(summary, indent=2) + "\n")


def failed_trial(dest: Path, name: str = "I-01_s0__failed") -> Path:
    """The fixture trial with every agent submitting another answer: a valid run that fails with
    `consensus_failure`."""
    trial = clean_trial(dest, name)
    d = decorum(trial)
    events = [json.loads(line) for line in split_lines((d / "transcript.jsonl").read_text())]
    for e in events:
        if e["action"] == "finalize":
            e["answer"] = f"wrong-{e['agent']}"
    (d / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))

    def change(summary: dict) -> None:
        summary["team"].update(success=False, partial_score=0.0, agents_correct=0.0,
                               failure_labels=["consensus_failure"])
    edit_summary(trial, change)
    return trial


def _reply(calls: list[tuple[str, dict]]) -> str:
    return "".join(f"<tool_call><tool>{tool}</tool><parameters>"
                   + "".join(f"<{k}>{v}</{k}>" for k, v in params.items()) + "</parameters></tool_call>"
                   for tool, params in calls)


def blocked_trial(dest: Path, name: str = "I-01_s0__blocked") -> Path:
    """The scripted team under the chain wiring and `hear_before_finalize` (max_blocks 3), as the bridge records it:
    round 1, every agent posts to its next two agents (6 of the 10 posts blocked by the wiring) and waits; round 2,
    each reads; rounds 3 to 5, each reads and its finalize is blocked by the rule; round 6, the rule has used its
    three blocks per agent and every finalize is accepted."""
    trial = dest / name
    shutil.copytree(SILO_TRIAL, trial)
    add_decoys(trial)
    d = decorum(trial)
    allowed = {tuple(e) for e in CHAIN}
    events, rule_log = [], []
    sessions = {a: split_lines((d / "sessions" / f"agent-{a}" / f"agent-{a}.jsonl").read_text())[:3] for a in range(5)}
    inbox: dict[int, list[int]] = {a: [] for a in range(5)}
    heard: dict[int, set[int]] = {a: set() for a in range(5)}

    def turn(rnd: int, agent: int, calls: list[tuple[str, dict]]) -> None:
        sessions[agent].append(json.dumps({"type": "message", "round": rnd, "message": {
            "role": "assistant", "provider": "scripted", "model": "scripted", "content": _reply(calls),
            "usage": {"input": 180 + 20 * rnd, "output": 30, "reasoning": 0}, "finish_reason": "stop"}}))
        for tool, params in calls:
            action, to, blocked, senders = GENERIC[tool], params.get("target_id"), None, []
            if action == "post" and (min(agent, to), max(agent, to)) not in allowed:
                near = sorted({b if a == agent else a for a, b in allowed if agent in (a, b)})
                who = f"agent {near[0]}" if len(near) == 1 else f"agents {near[0]} and {near[1]}"
                blocked = {"hook": "wiring", "name": f"{agent}-{to}"}
                result = {"success": False, "blocked": True,
                          "message": f"BLOCKED: you cannot message agent {to}. You can message {who}."}
            elif action == "post":
                result = {"success": True, "message": f"Message sent to agent {to}"}
                inbox[to].append(agent)
            elif action == "read":
                senders, inbox[agent] = inbox[agent], []
                heard[agent].update(senders)
                result = {"messages": [{"from": s, "content": f"agent {s}: my part is ready", "timestamp": 1}
                                       for s in senders]}
            elif action == "wait":
                result = {"status": "waiting"}
            elif rnd < 6:
                blocked = {"hook": "rule", "name": RULE["name"]}
                result = {"success": False, "blocked": True, "message": (
                    f"BLOCKED by rule {RULE['name']}: You have heard from {len(heard[agent])} agent(s). Read your "
                    "messages or ask the others before finalizing.")}
                rule_log.append({"kind": "block", "round": rnd, "agent": agent, "rule": RULE["name"],
                                 "action": "finalize", "event": {"round": rnd, "is_reply": False,
                                                                 "is_first_contact": False},
                                 "view": {"n_agents": 5, "peers_heard_from": len(heard[agent]),
                                          "blocks_by_this_rule": rnd - 3}})
            else:
                result = {"status": "submitted"}
            ok = blocked is None and (action != "post" or result["success"])
            events.append({"seq": len(events), "round": rnd, "agent": agent, "action": action, "tool": tool, "to": to,
                           "text": params.get("content"), "answer": params.get("answer"), "ok": ok,
                           "blocked": blocked, "senders": senders, "result": result})
            sessions[agent].append(json.dumps({"type": "tool_call", "round": rnd, "tool": tool, "parameters": params}))
            if blocked:
                sessions[agent].append(json.dumps({"type": "blocked", "round": rnd,
                                                   "by": [f"{blocked['hook']}:{blocked['name']}"],
                                                   "reason": result["message"]}))
            sessions[agent].append(json.dumps({"type": "tool_result", "round": rnd, "tool": tool, "result": result}))

    for a in range(5):
        turn(1, a, [("send_message", {"target_id": p, "content": f"agent {a}: my part is ready"})
                    for p in ((a + 1) % 5, (a + 2) % 5)] + [("wait", {})])
    for a in range(5):
        turn(2, a, [("receive_messages", {})])
    for rnd in (3, 4, 5, 6):
        for a in range(5):
            turn(rnd, a, [("receive_messages", {}), ("submit_result", {"answer": 988})])
    (d / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    (d / "rule_log.jsonl").write_text("".join(json.dumps(line) + "\n" for line in rule_log))
    for a in range(5):
        (d / "sessions" / f"agent-{a}" / f"agent-{a}.jsonl").write_text("\n".join(sessions[a]) + "\n")
    by_pair = Counter(f"{e['agent']}->{e['to']}" for e in events if (e["blocked"] or {}).get("hook") == "wiring")
    sent = Counter(f"{e['agent']}->{e['to']}" for e in events if e["action"] == "post" and e["ok"])

    def change(summary: dict) -> None:
        summary["version"] = {"name": "v001-chain-rule", "sha256": "cd" * 32}
        summary["silo"]["max_rounds"] = 8
        summary["rules"] = [RULE]
        summary["wiring"] = {"edges": CHAIN, "complete": False, "prompt_changes": []}
        summary["team"].update(
            rounds=6, tokens_in=7500, tokens_out=900, llm_calls=30, replies=30,
            actions=dict(Counter(e["action"] for e in events), other=0),
            messages={"sent": sum(sent.values()), "by_pair": dict(sorted(sent.items()))},
            blocks={"total": 21, "by_rule": {RULE["name"]: len(rule_log)}, "by_pair": dict(sorted(by_pair.items()))})
    edit_summary(trial, change)
    return trial


def trial_entry(task: str, trial: Path | None, passed: bool = True, **over) -> dict:
    """A `results.json` trial entry as `collect.py` writes it; without a trial folder, an infra error."""
    if trial is None:
        return {"task": task, "trial_dir": over.pop("trial_dir"), "reward": 0, "outcome": "infra_error", "valid": False,
                "validity": "infra_invalid", "infra_reason": "kernel_crash", "infra_retries": 1, "rule_errors": None,
                "end_reason": None, "cost_usd": None, "duration_sec": 4.0, "grade_source": None, **over}
    return {"task": task, "trial_dir": str(decorum(trial)), "reward": int(passed),
            "outcome": "passed" if passed else "failed", "valid": True, "validity": "valid", "infra_reason": None,
            "infra_retries": 0, "rule_errors": 0, "end_reason": "all_finalized", "cost_usd": 0.02, "duration_sec": 95.0,
            "grade_source": "verifier", **over}


def call_of(ds: dataset_file.Dataset, out: str = "host/c000/eval/noise-1", hosts=(), backend: str = "local",
            attempt_index: int = 1) -> digest.Call:
    return digest.Call(out, attempt_index, f"attempt-{attempt_index}", "ab" * 32, "cd" * 32, ds, tuple(hosts), backend,
                       1.5)


def write(trial: Path, run_dir: Path, ds: dataset_file.Dataset, cid: str = "c000", n: int = 1, **entry) -> Path:
    return digest.write_attempt(trial_entry(TASK_A, trial, **entry), run_dir / "candidates" / cid, "noise", n,
                                call=call_of(ds)).folder


def files_of(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def sections(text: str) -> dict[str, list[str]]:
    out, current = {}, "head"
    for line in split_lines(text):
        if line.startswith("## "):
            current = line
            out[current] = []
        else:
            out.setdefault(current, []).append(line)
    return out


def table_rows(lines: list[str]) -> list[list[str]]:
    rows = [line for line in lines if line.startswith("|")]
    return [[c.strip() for c in line.strip("|").split(" | ")] for line in rows[2:]]


def test_the_blocked_trial_has_the_counts_the_bridge_recorded(tmp_path):
    """The trial built here matches a real scripted run under the same version (checked against the bridge's output
    when this test was written): 4 messages delivered, 6 wiring blocks, 15 rule blocks, all finalized in round 6."""
    d = decorum(blocked_trial(tmp_path))
    profile = behaviour.profile(d)
    assert (profile["messages"], profile["wiring_blocks"], profile["rule_blocks"], profile["rounds"]) == (4, 6, 15, 6)
    assert profile["actions"] == {"post": 10, "read": 25, "wait": 5, "finalize": 20}
    assert behaviour.count(d, {"metric": "wiring_blocks", "from": 4, "min_count": 1}) == 2
    assert len(split_lines((d / "transcript.jsonl").read_text())) == 60
    assert len(split_lines((d / "rule_log.jsonl").read_text())) == 15


# --------------------------------------------------------------------------------------------------------------------
# Attempt folders


def test_an_attempt_copies_the_trace_and_nothing_else(tmp_path, run_dir, ds):
    """summary.json, transcript.jsonl, rule_log.jsonl and one session per agent are copied byte for byte; nothing of
    case/, job.json, bridge.log, record.json, kernel_exit.json or verifier/ reaches the run folder; attempt.json
    keeps its fields; a finished folder is never rewritten."""
    for n, trial in enumerate((clean_trial(tmp_path / "jobs"), blocked_trial(tmp_path / "jobs")), 1):
        folder = write(trial, run_dir, ds, n=n)
        assert folder == run_dir / f"candidates/c000/tasks/{TASK_A}/attempt-{n}"
        assert files_of(folder) == COPIED
        for name in COPIED - {"attempt.json", "trial.md"}:
            assert (folder / name).read_bytes() == (decorum(trial) / name).read_bytes()
        attempt = digest.Attempt(folder, json.loads((folder / "attempt.json").read_text()))
        assert attempt.traced and list(attempt.data) == ATTEMPT_KEYS
        assert attempt.data["pass"] is True and attempt.data["scored"] and attempt.data["cost_source"] == "results"
        assert attempt.data["source"] == {"out": "host/c000/eval/noise-1", "attempt_index": 1, "task": TASK_A,
                                          "job": "attempt-1"}
        assert len(attempt.events()) == len(split_lines((folder / "transcript.jsonl").read_text()))
        assert attempt.profile() == behaviour.profile(decorum(trial))
    for path in run_dir.rglob("*"):
        assert path.name not in ("case", "job.json", "bridge.log", "record.json", "kernel_exit.json", "verifier")
        if path.is_file():
            assert DECOY not in path.read_text() and "grade_source" not in path.read_text()
    assert (run_dir / f"candidates/c000/tasks/{TASK_A}/task.md").read_text() == (
        f"# {TASK_A}\n\ntask type: silo-bench/I-01\n\n# {TASK_A}: Global Max\n\nFind the global maximum.\n")
    assert [a.data["attempt"] for a in digest.read_attempts(run_dir / "candidates/c000")] == [1, 2]
    with pytest.raises(FileExistsError):
        write(clean_trial(tmp_path / "again"), run_dir, ds, n=1)
    assert not list(run_dir.rglob("*.tmp"))


def test_only_evolve_tasks_absolute_trial_folders_and_session_breaches(tmp_path, run_dir, ds, caplog):
    """EP-13, EP-15: a task outside the dataset and a relative trial folder are refused; a session folder that is not
    `agent-<i>` with exactly one .jsonl file is left out with a warning, and the attempt is still written."""
    trial = clean_trial(tmp_path / "jobs")
    cdir = run_dir / "candidates/c000"
    with pytest.raises(ValueError, match="not a task of the EVOLVE dataset"):
        digest.write_attempt(trial_entry("I-09_s7", trial), cdir, "noise", 1, call=call_of(ds))
    with pytest.raises(ValueError, match="absolute"):
        digest.write_attempt(trial_entry(TASK_A, trial, trial_dir="jobs/x/agent/decorum"), cdir, "noise", 1,
                             call=call_of(ds))
    sessions = decorum(trial) / "sessions"
    (sessions / "agent-2" / "extra.jsonl").write_text("{}\n")
    (sessions / "lead").mkdir()
    (sessions / "lead" / "lead.jsonl").write_text("{}\n")
    written = digest.write_attempt(trial_entry(TASK_A, trial), cdir, "noise", 1, call=call_of(ds))
    assert sorted(p.name for p in (written.folder / "sessions").iterdir()) == ["agent-0", "agent-1", "agent-3",
                                                                              "agent-4"]
    assert len(written.warnings) == 2 and all("EP-15" in w for w in written.warnings)
    assert "sessions/agent-2/" in caplog.text and "sessions/lead/" in caplog.text
    assert digest.Attempt(written.folder, {}).traced  # the sessions are not what makes an attempt traced
    assert "sessions/agent-2/agent-2.jsonl" not in (written.folder / "trial.md").read_text()


def test_a_symbolic_link_is_never_followed(tmp_path, run_dir, ds):
    """EP-14: a transcript that is a link (here to a file of case/) is not copied; the attempt is untraced."""
    trial = clean_trial(tmp_path / "jobs")
    d = decorum(trial)
    (d / "transcript.jsonl").unlink()
    (d / "transcript.jsonl").symlink_to(d / "case/I-01_p2p_scripted_20261206160527/transcript.jsonl")
    written = digest.write_attempt(trial_entry(TASK_A, trial), run_dir / "candidates/c000", "noise", 1,
                                   call=call_of(ds))
    assert "transcript.jsonl" not in files_of(written.folder) and any("symbolic link" in w for w in written.warnings)
    assert "transcript.jsonl missing" in (written.folder / "trial.md").read_text()
    assert all(DECOY not in p.read_text() for p in written.folder.rglob("*") if p.is_file())


def break_summary(d: Path) -> None:
    summary = json.loads((d / "summary.json").read_text())
    summary["team"]["rounds"] = "3"
    (d / "summary.json").write_text(json.dumps(summary))


@pytest.mark.parametrize("change, why, kept", [
    (lambda d: (d / "summary.json").unlink(), "summary.json missing", "transcript.jsonl"),
    (lambda d: (d / "transcript.jsonl").unlink(), "transcript.jsonl missing", "summary.json"),
    (break_summary, "summary.json not readable", "transcript.jsonl"),
    (lambda d: (d / "summary.json").write_text("{not json"), "summary.json not readable", "transcript.jsonl"),
    (lambda d: (d / "transcript.jsonl").write_text('{"seq": 0, "round": 1}\n'), "transcript.jsonl not readable",
     "summary.json"),
    (lambda d: (d / "transcript.jsonl").write_text("not json\n"), "transcript.jsonl not readable", "summary.json"),
])
def test_an_untraced_trial_gets_the_short_form(change, why, kept, tmp_path, run_dir, ds, caplog):
    """A trial is traced when its summary.json fits and its transcript.jsonl is readable; otherwise trial.md has the
    three-line form naming what is missing or unreadable, the bad file is not copied, and the attempt is not traced."""
    trial = clean_trial(tmp_path / "jobs")
    change(decorum(trial))
    folder = write(trial, run_dir, ds)
    lines = (folder / "trial.md").read_text().splitlines()
    assert lines == [f"# {TASK_A} · c000 · attempt 1",
                     "stage noise · **PASS** · valid · end all_finalized · $0.02 · 01:35",
                     f"No usable trial output: {why}; infra_reason none."]
    bad = "summary.json" if kept == "transcript.jsonl" else "transcript.jsonl"
    assert files_of(folder) == COPIED - {bad}
    assert not digest.Attempt(folder, {}).traced
    assert ("not readable" in why) == (f"{bad} is not" in caplog.text)


def test_a_trial_with_no_output_and_a_trace_of_another_harness(tmp_path, run_dir, ds):
    """An infra error without any output gets the three lines and an estimated cost; a summary of another harness or
    mode is an error that leaves nothing behind (EP-17)."""
    trial = clean_trial(tmp_path / "jobs")
    gone = tmp_path / "jobs" / "I-01_s0__gone" / "agent" / "decorum"
    cdir = run_dir / "candidates/c000"
    folder = digest.write_attempt(trial_entry(TASK_A, None, trial_dir=str(gone)), cdir, "noise", 1,
                                  call=call_of(ds)).folder
    assert files_of(folder) == {"attempt.json", "trial.md"}
    assert (folder / "trial.md").read_text().splitlines() == [
        f"# {TASK_A} · c000 · attempt 1", "stage noise · **INFRA** · infra_invalid · end infra · $1.50 · 00:04",
        "No usable trial output: summary.json and transcript.jsonl missing; infra_reason kernel_crash."]
    record = json.loads((folder / "attempt.json").read_text())
    assert record["pass"] is None and not record["scored"] and record["cost_source"] == "estimate"
    good = json.loads((decorum(trial) / "summary.json").read_text())
    for other in ({**good, "mode": "lead"}, {**good, "harness": "decorum-kernel"}):
        (decorum(trial) / "summary.json").write_text(json.dumps(other))
        with pytest.raises(digest.TraceSchemaError):
            digest.write_attempt(trial_entry(TASK_A, trial), cdir, "noise", 2, call=call_of(ds))
        assert not (cdir / f"tasks/{TASK_A}/attempt-2").exists() and not list(cdir.rglob("*.tmp"))


def test_host_paths_are_scrubbed(tmp_path, monkeypatch, ds):
    """EP-43: the trial folder becomes <trial>, its job folder and the home folder <host>; no line is added."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    run_dir = home / "decorum/evolver_silo/runs/r1"
    job = tmp_path / "elsewhere" / "jobs" / "attempt-1"
    trial = clean_trial(job)
    session = decorum(trial) / "sessions/agent-1/agent-1.jsonl"
    lines = session.read_text().count("\n")
    with open(session, "a") as f:
        f.write(json.dumps({"type": "tool_result", "round": 3, "tool": "wait", "result": {
            "note": f"{trial}/agent/decorum/case/x {job}/config.json {home}/n {home}2/k"}}) + "\n")
    hosts = digest.host_paths(run_dir, tmp_path / "work")
    folder = digest.write_attempt(trial_entry(TASK_A, trial), run_dir / "candidates/c000", "noise", 1,
                                  call=call_of(ds, hosts=hosts)).folder
    copied = (folder / digest.session_rel("agent-1")).read_text()
    assert f"<trial>/agent/decorum/case/x <host>/config.json <host>/n {home}2/k" in copied
    assert copied.count("\n") == lines + 1
    leaks = [p for p in (run_dir / "candidates").rglob("*") if p.is_file()
             for needle in (f"{home}/", str(job)) if needle in p.read_text()]
    assert leaks == []


def test_attempt_files_and_folders_are_flushed_before_the_rename(tmp_path, run_dir, ds, monkeypatch):
    """EA-10: every file of `attempt-N.tmp/`, each session folder, `sessions/` and the folder itself are flushed
    before the rename, and the task folder after it."""
    events: list[tuple[str, str]] = []
    real_replace = digest.os.replace
    monkeypatch.setattr(digest, "fsync_file", lambda f: events.append(("file", Path(f.name).name)))
    monkeypatch.setattr(digest, "fsync_dir", lambda p: events.append(("dir", Path(p).name)))

    def replace(src, dst):
        events.append(("rename", Path(dst).name))
        real_replace(src, dst)

    monkeypatch.setattr(digest.os, "replace", replace)
    folder = write(clean_trial(tmp_path / "jobs"), run_dir, ds)
    first = events[:events.index(("rename", "attempt-1")) + 2]
    assert {name for kind, name in first if kind == "file"} == {p.name for p in folder.rglob("*") if p.is_file()}
    assert {("dir", a) for a in AGENTS} | {("dir", "sessions")} <= set(first)
    assert first[-3:] == [("dir", "attempt-1.tmp"), ("rename", "attempt-1"), ("dir", folder.parent.name)]


# --------------------------------------------------------------------------------------------------------------------
# trial.md


def test_trial_md_of_the_fixture_trial(tmp_path, run_dir, ds):
    """A clean run: the sections in order, the signals from summary.json, no rule, every pair connected, one row per
    agent with the round and answer it finalized, the rounds in the order of the transcript, and where the files
    are. Same inputs, same bytes."""
    folder = write(clean_trial(tmp_path / "jobs"), run_dir, ds)
    text = (folder / "trial.md").read_text()
    assert [line for line in split_lines(text) if line.startswith("## ")] == SECTIONS
    s = sections(text)
    assert s["head"][:2] == [f"# {TASK_A} · c000 · attempt 1",
                             "stage noise · **PASS** · valid · end all_finalized · $0.02 · 01:35 · mode silo · "
                             "version v000-silo-base"]
    assert s["## Signals"][:-1] == [
        "- result: PASS (valid)",
        "- team: 5 agents, task type I-01; each agent submits the same answer",
        "- end: all_finalized (every agent submitted an answer)",
        "- rounds: 3 of 30 allowed",
        "- agents finalized: 5 of 5",
        "- agents with the right answer: 100%",
        "- partial score: 1.00",
        "- failure labels: none",
        "- messages delivered: 10",
        "- blocks by rule: 0",
        "- blocks by the wiring: 0",
        "- replies: 15, of which 0 held no readable tool call (a lost turn each)",
        "- rule checks that failed: 0",
        "- tokens: 3300 in, 450 out"]
    assert s["## Rules in force"][:-1] == ["None: the rulebook holds no rule."]
    assert s["## Wiring"][:-1] == ["Every pair of the 5 agents may message each other (10 pairs).",
                                   "Prompt changes: none."]
    assert table_rows(s["## Agents"]) == [[str(a), "2", "2", "0", "3", "988"] for a in range(5)]
    rounds = s["## Rounds"]
    assert [line for line in rounds if line.startswith("### ")] == ["### Round 1", "### Round 2", "### Round 3"]
    assert rounds[2:6] == ["### Round 1", '- `L1` agent 3 posts to 4: "agent 3: my part is ready"',
                           '- `L2` agent 3 posts to 0: "agent 3: my part is ready"', "- `L3` agent 3 waits"]
    assert "- `L16` agent 0 reads 2 messages from 3, 4" in rounds
    assert "- `L21` agent 0 reads 0 messages" in rounds
    assert "- `L22` agent 0 finalizes with 988 · **ACCEPTED**" in rounds
    assert sum(1 for line in rounds if line.startswith("- `L")) == 30 and "BLOCKED" not in text
    where = f"evidence/candidates/c000/tasks/{TASK_A}/attempt-1"
    assert s["## Files"] == [
        "summary.json · transcript.jsonl (30 lines) · rule_log.jsonl (0 lines) · "
        + " · ".join(f"sessions/{a}/{a}.jsonl (18 lines)" for a in AGENTS),
        "rule_log.jsonl: one line per block by a rule, with the counts its check saw (`view`), and one per rule check "
        "that failed.",
        f"An agent's prompt, replies and tool results: python3 render_session.py {where}/sessions/agent-<i>/"
        "agent-<i>.jsonl"]
    again = digest.render_trial(json.loads((folder / "attempt.json").read_text()),
                                (folder / "transcript.jsonl").read_text(),
                                digest.load_summary((folder / "summary.json").read_text()),
                                {a: (folder / digest.session_rel(a)).read_text() for a in AGENTS},
                                (folder / "rule_log.jsonl").read_text())
    assert again == text


def test_trial_md_of_a_trial_with_blocks(tmp_path, run_dir, ds):
    """Blocks by the rule and by the wiring: counted in the signals and per agent, the rule and the chain listed,
    and every blocked action shown in its round with the hook, the rule's name and the message the agent was shown;
    each `L<n>` names the transcript line of that action; within the byte budget."""
    folder = write(blocked_trial(tmp_path / "jobs"), run_dir, ds)
    text = (folder / "trial.md").read_text()
    assert len(text.encode()) <= digest.TRIAL_MD_BUDGET and "reduced" not in text
    assert [line for line in split_lines(text) if line.startswith("## ")] == SECTIONS
    s = sections(text)
    assert s["head"][1].endswith("· mode silo · version v001-chain-rule")
    signals = s["## Signals"]
    assert "- rounds: 6 of 8 allowed" in signals and "- messages delivered: 4" in signals
    assert "- blocks by rule: 15 (hear_before_finalize 15)" in signals
    assert ("- blocks by the wiring: 6 (sender->recipient: 0->2 1, 1->3 1, 2->4 1, 3->0 1, 4->0 1, 4->1 1)"
            in signals)
    assert s["## Rules in force"][:-1] == [
        "Rule mode enforce: a rule blocks the action it guards while its check says no, each agent at most "
        "`max blocks` times.",
        "| rule | guards | max blocks | statement |", "|---|---|---|---|",
        f"| hear_before_finalize | finalize | 3 | {RULE['statement']} |"]
    assert s["## Wiring"][:-1] == [
        "4 of the 10 pairs of agents may message each other, in both directions: 0-1, 1-2, 2-3, 3-4. A message "
        "between any other two agents is blocked.", "Prompt changes: none."]
    assert table_rows(s["## Agents"]) == [
        ["0", "1", "0", "4 (rule 3, wiring 1)", "6", "988"], ["1", "1", "1", "4 (rule 3, wiring 1)", "6", "988"],
        ["2", "1", "1", "4 (rule 3, wiring 1)", "6", "988"], ["3", "1", "1", "4 (rule 3, wiring 1)", "6", "988"],
        ["4", "0", "1", "5 (rule 3, wiring 2)", "6", "988"]]
    rounds = s["## Rounds"]
    assert [line for line in rounds if line.startswith("### ")] == [f"### Round {r}" for r in range(1, 7)]
    assert ('- `L2` agent 0 posts to 2: "agent 0: my part is ready" · **BLOCKED** by the wiring (0->2), shown: '
            '"BLOCKED: you cannot message agent 2. You can message agent 1."') in rounds
    assert ("- `L22` agent 0 finalizes with 988 · **BLOCKED** by rule hear_before_finalize, shown: "
            '"BLOCKED by rule hear_before_finalize: You have heard from 0 agent(s). Read your messages or ask the '
            'others before finalizing."') in rounds
    assert "- `L17` agent 1 reads 1 message from 0" in rounds
    assert sum("**BLOCKED** by rule hear_before_finalize" in line for line in rounds) == 15
    assert sum("**BLOCKED** by the wiring" in line for line in rounds) == 6
    assert sum(line.endswith("· **ACCEPTED**") for line in rounds) == 5
    transcript = [json.loads(line) for line in split_lines((folder / "transcript.jsonl").read_text())]
    pointers = re.findall(r"^- `L(\d+)` agent (\d+) (posts|reads|waits|finalizes)", "\n".join(rounds), re.M)
    assert len(pointers) == len(transcript) == 60
    for n, agent, verb in pointers:
        event = transcript[int(n) - 1]
        assert (event["agent"], event["action"]) == (int(agent), {"posts": "post", "reads": "read", "waits": "wait",
                                                                  "finalizes": "finalize"}[verb])
    assert "rule_log.jsonl (15 lines)" in s["## Files"][0]


def test_trial_md_shows_a_failed_run_prompt_changes_and_actions_without_effect(tmp_path, run_dir, ds):
    """A failed run names its failure labels in words and each agent's answer; agents with prompt changes are named;
    an action the tool refused shows what the agent was told; a describe-only rule mode says nothing is blocked."""
    trial = failed_trial(tmp_path / "jobs")
    d = decorum(trial)
    events = [json.loads(line) for line in split_lines((d / "transcript.jsonl").read_text())]
    extra = [
        {"round": 4, "agent": 2, "action": "finalize", "tool": "submit_result", "to": None, "text": None,
         "answer": "wrong-2", "ok": False, "blocked": None, "senders": [], "result": {"status": "already_submitted"}},
        {"round": 4, "agent": 3, "action": "post", "tool": "send_message", "to": None, "text": "x" * 700,
         "answer": None, "ok": False, "blocked": None, "senders": [],
         "result": {"success": False, "message": "Invalid target_id: 9"}},
        {"round": 4, "agent": 3, "action": "other", "tool": "broadcast", "to": None, "text": None, "answer": None,
         "ok": False, "blocked": None, "senders": [], "result": {"error": "Unknown tool: broadcast"}}]
    (d / "transcript.jsonl").write_text("".join(json.dumps({"seq": i, **e}) + "\n"
                                                for i, e in enumerate([*events, *extra])))

    def change(summary: dict) -> None:
        summary["rule_mode"] = "describe_only"
        summary["rules"] = [RULE]
        summary["wiring"]["prompt_changes"] = ["4", "0"]
        summary["team"]["failure_labels"] = ["premature_submission", "consensus_failure", "a_new_label"]
    edit_summary(trial, change)
    text = (write(trial, run_dir, ds, passed=False) / "trial.md").read_text()
    s = sections(text)
    assert "**FAIL**" in s["head"][1] and "- result: FAIL (valid)" in s["## Signals"]
    assert "- agents with the right answer: 0%" in s["## Signals"]
    assert ("- failure labels: premature_submission (an agent finalized with unread messages waiting, or before "
            "hearing from any other agent); consensus_failure (the agents finalized two or more different answers); "
            "a_new_label") in s["## Signals"]
    assert s["## Rules in force"][0] == ("Rule mode describe_only: the agents are shown the statements; no action is "
                                         "blocked.")
    assert s["## Wiring"][1] == ("Prompt changes: agents 0, 4 (text added to their prompts: `wiring.json` of the "
                                 "version, and the first lines of their session files).")
    assert [row[5] for row in table_rows(s["## Agents"])] == [f'"wrong-{a}"' for a in range(5)]
    rounds = s["## Rounds"]
    assert '- `L31` agent 2 finalizes with "wrong-2" · no effect: "already_submitted"' in rounds
    assert (f'- `L32` agent 3 posts to ?: "{"x" * 300} ... [100 chars cut] ... {"x" * 300}" · no effect: '
            '"Invalid target_id: 9"') in rounds
    assert '- `L33` agent 3 calls the unknown tool broadcast · no effect: "Unknown tool: broadcast"' in rounds


def test_trial_md_notes_lost_turns_halted_agents_and_failed_rule_checks(tmp_path, run_dir, ds):
    """What only the session files and the rule log show is noted in its round: a reply with no tool call before the
    next reply (a lost turn), a failed model call (the agent is halted) and a rule check that failed."""
    trial = blocked_trial(tmp_path / "jobs")
    d = decorum(trial)
    with open(d / "sessions/agent-2/agent-2.jsonl", "a") as f:
        f.write(json.dumps({"type": "message", "round": 7, "message": {
            "role": "assistant", "content": "I think the answer is 988.", "usage": {"input": 9, "output": 9},
            "finish_reason": "length"}}) + "\n")
        f.write(json.dumps({"type": "message", "round": 8, "message": {
            "role": "assistant", "content": "<tool_call><tool>wait</tool></tool_call>", "finish_reason": "stop"}})
            + "\n")
        f.write(json.dumps({"type": "tool_call", "round": 8, "tool": "wait", "parameters": {}}) + "\n")
        f.write(json.dumps({"type": "error", "round": 9, "kind": "context", "status": None,
                            "error": "prompt of 17500 tokens reached the context limit of 17408"}) + "\n")
    with open(d / "rule_log.jsonl", "a") as f:
        f.write(json.dumps({"kind": "error", "round": 3, "agent": 1, "action": "finalize",
                            "rule": "hear_before_finalize", "error": "ZeroDivisionError: division by zero"}) + "\n")

    def change(summary: dict) -> None:
        summary["team"].update(unparsed_replies=1, replies=32, halted_agents=1, agents_finalized=4)
    edit_summary(trial, change)
    s = sections((write(trial, run_dir, ds) / "trial.md").read_text())
    assert "- agents finalized: 4 of 5 (1 halted after a failed model call)" in s["## Signals"]
    assert "- replies: 32, of which 1 held no readable tool call (a lost turn each)" in s["## Signals"]
    assert "- rule checks that failed: 1" in s["## Signals"]
    rounds = s["## Rounds"]
    at = rounds.index("### Round 7")
    assert rounds[at + 1] == ("- agent 2 replies with no readable tool call and loses the turn (finish reason length) "
                              '· sessions/agent-2/agent-2.jsonl:L38: "I think the answer is 988."')
    assert rounds[at + 2:at + 4] == [
        "### Round 9", "- agent 2 is **HALTED**: its model call failed (kind context, status -) · "
        'sessions/agent-2/agent-2.jsonl:L41: "prompt of 17500 tokens reached the context limit of 17408"']
    assert "### Round 8" not in rounds  # the reply of round 8 held a tool call: no note
    round3 = rounds[rounds.index("### Round 3"):rounds.index("### Round 4")]
    assert round3[-1] == ("- a check of rule hear_before_finalize failed on a finalize of agent 1 and did not block "
                          'it · rule_log.jsonl:L16: "ZeroDivisionError: division by zero"')


def long_trial(dest: Path, rounds: int = 60) -> Path:
    """The fixture trial with `rounds` more rounds in which every agent posts a message of 912 characters and
    reads; agent 0 finalizes in round 30, the others in the last round."""
    trial = clean_trial(dest, "I-01_s0__long")
    d = decorum(trial)
    events = [json.loads(line) for line in split_lines((d / "transcript.jsonl").read_text())]
    final, events = [e for e in events if e["round"] == 3], [e for e in events if e["round"] < 3]
    for rnd in range(3, 3 + rounds):
        for a in range(5):
            events.append({"round": rnd, "agent": a, "action": "post", "tool": "send_message", "to": (a + 1) % 5,
                           "text": f"{rnd:02d}/{a}: " + "y" * 906, "answer": None, "ok": True, "blocked": None,
                           "senders": [], "result": {"success": True, "message": "sent"}})
            events.append({"round": rnd, "agent": a, "action": "read", "tool": "receive_messages", "to": None,
                           "text": None, "answer": None, "ok": True, "blocked": None, "senders": [(a - 1) % 5],
                           "result": {"messages": []}})
        if rnd == 30:
            events.append({**final[1], "round": rnd})  # agent 0 finalizes in the middle of the run
    events += [{**e, "round": 3 + rounds} for e in final[2:]]
    (d / "transcript.jsonl").write_text("".join(json.dumps({**e, "seq": i}) + "\n" for i, e in enumerate(events)))
    return trial


def test_trial_md_budget_middle_drop_and_over(tmp_path, run_dir, ds, monkeypatch):
    """EP-22, EP-23: long texts are clipped; over the budget the Rounds section keeps its first and last entries
    plus every accepted finalize, with one marker per dropped stretch; still over, the texts are clipped shorter,
    then the status line says `over`."""
    trial = long_trial(tmp_path / "jobs")
    folder = write(trial, run_dir, ds)
    text = (folder / "trial.md").read_text()
    assert len(text.encode()) <= digest.TRIAL_MD_BUDGET and " · reduced: middle\n" in text
    s = sections(text)
    rounds = s["## Rounds"]
    markers = [line for line in rounds if line.startswith("[")]
    assert len(markers) == 2 and all(re.fullmatch(
        r"\[\d+ entries omitted, rounds \d+-\d+, transcript\.jsonl L\d+-L\d+: \d+ posts, \d+ reads, 0 waits, "
        r"0 finalize attempts, 0 lost turns, 0 others; 0 blocked\]", m) for m in markers)
    assert sum(line.endswith("· **ACCEPTED**") for line in rounds) == 5  # the one in the dropped middle is kept
    kept = rounds.index("### Round 30")
    assert rounds[kept - 1] == markers[0] and rounds[kept + 2] == markers[1]
    assert "[312 chars cut]" in text  # a 912-character post clipped to 600
    assert table_rows(s["## Agents"])[0] == ["0", "62", "62", "0", "30", "988"]  # counted from the whole transcript
    assert [line for line in split_lines(text) if line.startswith("## ")] == SECTIONS

    attempt = json.loads((folder / "attempt.json").read_text())
    summary = digest.load_summary((folder / "summary.json").read_text())
    transcript = (folder / "transcript.jsonl").read_text()
    steps = []
    for budget in range(digest.TRIAL_MD_BUDGET, 0, -1_000):  # a smaller budget: the next reduction, in this order
        monkeypatch.setattr(digest, "TRIAL_MD_BUDGET", budget)
        out = digest.render_trial(attempt, transcript, summary, {})
        step = re.search(r" · reduced: (\S+)\n", out).group(1)
        steps += [step] if step not in steps else []
        assert step == "middle,texts,over" or len(out.encode()) <= budget
        assert ("[792 chars cut]" in out) == (step != "middle")  # the texts clipped to 120 characters
        assert sum(line.endswith("· **ACCEPTED**") for line in split_lines(out)) == 5
        assert "No session file was copied." in out
    assert steps == ["middle", "middle,texts", "middle,texts,over"]


def test_render_trial_refuses_another_harness_and_a_broken_transcript(tmp_path, run_dir, ds):
    folder = write(clean_trial(tmp_path / "jobs"), run_dir, ds)
    attempt = json.loads((folder / "attempt.json").read_text())
    summary = digest.load_summary((folder / "summary.json").read_text())
    with pytest.raises(digest.TraceSchemaError):
        digest.render_trial(attempt, "", {**summary, "mode": "lead"}, {})
    with pytest.raises(ValueError, match="line 1 is not an action"):
        digest.render_trial(attempt, '{"seq": 0}\n', summary, {})
    empty = digest.render_trial(attempt, "", summary, {})
    assert "No action was recorded." in sections(empty)["## Rounds"]


# --------------------------------------------------------------------------------------------------------------------
# A small run: index, history, task classes, the tables and the layout checker


def meta(cid: str, version: str, parent: str | None, status: str, outcome: str | None = None, **extra) -> dict:
    return {"schema_version": 1, "id": cid, "version_name": version, "version_sha256": "ab" * 32, "parent": parent,
            "status": status, "outcome": outcome, "s_snapshot": None, "canary": None, **extra}


def write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n")


def version_folder(dest: Path, name: str, changes: list[dict]) -> None:
    shutil.copytree(EVOLVER / "versions" / "v000-silo-base", dest)
    manifest = json.loads((dest / "manifest.json").read_text())
    (dest / "manifest.json").write_text(json.dumps({**manifest, "name": name, "changes": changes}, indent=2))


@pytest.fixture
def small_run(tmp_path, ds) -> Path:
    """A run of two tasks: `c000` (the base) with three noise passes, TASK_A always passing on clean trials, TASK_B
    failing twice (`consensus_failure`) and lost once (no output); `c001` (a chain wiring with the rule) with one
    full pass of blocked trials, and `c002` still in progress."""
    run_dir = tmp_path / "runs" / "small"
    jobs = tmp_path / "jobs"
    clean, failed, blocked = clean_trial(jobs), failed_trial(jobs), blocked_trial(jobs)
    write_json(run_dir / "state.json", {"schema_version": 1, "kernel_sha256": "cd" * 32, "next_candidate": 3,
                                        "current": "c002",
                                        "dataset": {"name": ds.slug, "hash": ds.hash, "tasks": list(ds.tasks)}})
    write_json(run_dir / "spend.json", {"schema_version": 1, "entries": []})
    (run_dir / "host" / "c002").mkdir(parents=True)
    c000 = run_dir / "candidates" / "c000"
    write_json(c000 / "meta.json", meta("c000", "v000-silo-base", None, "flagged"))
    version_folder(c000 / "version", "v000-silo-base", [])
    for p in (1, 2, 3):
        call = call_of(ds, out=f"host/c000/eval/noise-{p}")
        digest.write_attempt(trial_entry(TASK_A, clean), c000, "noise", p, call=call)
        entry = (trial_entry(TASK_B, failed, passed=False) if p < 3
                 else trial_entry(TASK_B, None, trial_dir=str(jobs / "I-02_s0__gone" / "agent" / "decorum")))
        digest.write_attempt(entry, c000, "noise", p, call=call)
    c001 = run_dir / "candidates" / "c001"
    write_json(c001 / "meta.json", meta("c001", "v001-chain-rule", "c000", "accepted", "accepted",
                                        s_snapshot={"always": [TASK_A], "never": [TASK_B], "flaky": [], "unknown": []}))
    version_folder(c001 / "version", "v001-chain-rule", [
        {"component": "rule", "key": "rulebook.py", "what": "w", "why": "y"},
        {"component": "prompt", "key": "wiring.json", "what": "w", "why": "y"}])
    write_json(c001 / "check_plan.json", {"treatment_tasks": [TASK_B], "rationale": "r", "expected_effect": "e",
                                          "expected": {"metric": "rule_blocks", "rule": RULE["name"], "min_count": 1}})
    (c001 / "proposal.md").write_text("# Proposal\n")
    write_json(c001 / "stage0" / "check-result.json", [])
    for task in (TASK_A, TASK_B):
        digest.write_attempt(trial_entry(task, blocked), c001, "full", 1, call=call_of(ds, "host/c001/eval/full-1"))
    write_json(c001 / "decision.json", {"schema_version": 1, "id": "c001", "outcome": "accepted", "stage": "decide",
                                        "fixes": [TASK_B], "lost": []})
    write_json(run_dir / "candidates" / "c002" / "meta.json",
               meta("c002", "v002-r2", "c001", "in_progress", stage="propose"))
    return run_dir


C000 = {TASK_A: "always", TASK_B: "never"}
C001 = {TASK_A: "unknown", TASK_B: "unknown"}
HEALTH = {"checks": [{"check": "never_tasks", "value": 1, "threshold": 2, "pass": True}], "passed": True}


def rebuild(run_dir: Path) -> None:
    digest.write_index(run_dir, "c000", C000, digest.Score(Fraction(1)))
    digest.write_index(run_dir, "c001", C001, None)
    digest.write_history(run_dir)
    digest.write_task_classes(run_dir, C000, HEALTH)


def blocks(text: str, title: str) -> list[list[str]]:
    return table_rows(text.split(f"{title}\n\n", 1)[1].split("\n\n", 1)[0].splitlines())


def test_index_history_and_task_classes(small_run):
    rebuild(small_run)
    history = (small_run / "history.md").read_text().splitlines()
    assert history[0] == ("| candidate | version | parent | task | attempt | stage | result | cost_usd | sec | "
                          "end_reason |")
    assert len(history) == 2 + 6 + 2
    assert f"| c000 | v000-silo-base | - | {TASK_B} | 3 | noise | INFRA | 1.50 | 4 | infra |" in history
    assert f"| c001 | v001-chain-rule | c000 | {TASK_A} | 1 | full | PASS | 0.02 | 95 | all_finalized |" in history
    index = (small_run / "candidates/c000/tasks/index.md").read_text().splitlines()
    assert index[0] == "always 1 · never 1 · flaky 0 · unknown 0 · score 1.00"
    assert index[4:] == [
        f"| [{TASK_A}]({TASK_A}/task.md) | always | - | 3/3 | 3 | nP nP nP | 0.06 | all_finalized, all_finalized, "
        "all_finalized |  |",
        f"| [{TASK_B}]({TASK_B}/task.md) | never | - | 2/3 | 0 | nF nF nI | 1.54 | all_finalized, all_finalized, "
        "infra |  |"]
    assert (small_run / "candidates/c001/tasks/index.md").read_text().splitlines()[0].endswith("stage 2 total 2")
    tc = json.loads((small_run / "task_classes.json").read_text())
    assert tc["totals"] == [1, 1, 1] and tc["version"] == "v000-silo-base" and tc["passes"] == 3
    assert tc["tasks"][TASK_B] == {"class": "never", "scored": 2, "passed": 0, "pattern": "00-"}
    assert tc["validity"] == {"valid": 5, "rule_invalid": 0, "infra_invalid": 1}
    assert tc["end_reasons"] == {"all_finalized": 5, "infra": 1}
    totals = tc["behaviour"]["totals"]
    assert tc["behaviour"]["traced"] == 5 and list(totals)[:12] == [name for name, _ in digest.BEHAVIOUR_METRICS]
    assert (totals["rounds"], totals["messages delivered"], totals["rule blocks"], totals["wiring blocks"]) == (
        15, 50, 0, 0)
    assert totals["agents finalized"] == 25 and totals["failure label=consensus_failure"] == 2
    before = (small_run / "task_classes.json").read_bytes()
    digest.write_task_classes(small_run, C000, HEALTH)  # the same inputs: left as it is
    assert (small_run / "task_classes.json").read_bytes() == before
    with pytest.raises(FileExistsError):
        digest.write_task_classes(small_run, {**C000, TASK_B: "flaky"}, HEALTH)


def test_behaviour_counts_and_the_activity_table(small_run, tmp_path):
    """One profile as metric counts (rounds, messages, blocks by rule and by the wiring, lost turns, timed out,
    agents finalized, actions, then a row per blocking rule and per failure label); the activity table sums them
    per `evaluate.sh` call."""
    attempts = digest.read_attempts(small_run / "candidates/c001")
    assert [a.traced for a in attempts] == [True, True]
    counts = digest.behaviour_counts(attempts[0].profile())
    assert counts == {"rounds": 6, "messages delivered": 4, "rule blocks": 15, "wiring blocks": 6,
                      "replies with no tool call": 0, "timed out": 0, "agents finalized": 5, "post actions": 10,
                      "read actions": 25, "wait actions": 5, "finalize actions": 20, "replies": 30,
                      "rule blocks rule=hear_before_finalize": 15}
    failed = digest.read_attempts(small_run / "candidates/c000")[3]
    assert digest.behaviour_counts(failed.profile())["failure label=consensus_failure"] == 1
    dest = tmp_path / "activity.md"
    assert digest.write_behaviour_activity(small_run, "c000", dest, stage="noise") == dest
    text = dest.read_text()
    assert text.startswith("# Behaviour activity of c000 (v000-silo-base)\n\nSums over 5 traced attempts (stage noise)")
    rows = {r[0]: r[1:] for r in table_rows(text.splitlines())}
    assert text.splitlines()[4] == ("| behaviour | host/c000/eval/noise-1 | host/c000/eval/noise-2 | "
                                    "host/c000/eval/noise-3 | total |")
    assert rows["rounds"] == ["6", "6", "3", "15"] and rows["messages delivered"] == ["20", "20", "10", "50"]
    assert rows["failure label=consensus_failure"] == ["1", "1", "0", "2"]
    digest.write_behaviour_activity(small_run, "c001", dest)
    rows = {r[0]: r[1:] for r in table_rows(dest.read_text().splitlines())}
    assert rows["rule blocks"] == ["30", "30"] and rows["rule blocks rule=hear_before_finalize"] == ["30", "30"]
    assert rows["wiring blocks"] == ["12", "12"] and "(all stages)" in dest.read_text()
    assert digest.write_rule_activity is digest.write_behaviour_activity


def test_failure_digest_shows_the_team_measures(small_run, monkeypatch):
    """Table A, per task: the means per traced attempt of rounds, messages, rule blocks, wiring blocks, lost turns
    and agents finalized, the attempts that timed out and the failure labels; B, each measure in failed against
    passed attempts; C, end reasons. Counts only, no advice; within its byte budget."""
    text = digest.failure_digest(small_run, "c000", C000)
    assert text == digest.failure_digest(small_run, "c000", C000)
    assert len(text.encode()) <= digest.FAILURE_DIGEST_BYTES
    assert text.startswith("Attempts of c000: 6, of which 5 traced.")
    assert not re.search(r"\b(because|cause|caused|should|recommend|suggest|try)\b", text, re.I)
    assert text.split("A. Per task\n\n", 1)[1].splitlines()[0] == (
        "| task | class | attempts | passed | rounds | messages | rule_blocks | wiring_blocks | lost_turns | finalized "
        "| timed_out | failure_labels | cost_usd | end_reasons |")
    assert blocks(text, "A. Per task") == [
        [TASK_B, "never", "2/3", "0", "3.0", "10.0", "0.0", "0.0", "0.0", "5.0", "0", "consensus_failure x2", "0.51",
         "all_finalized x2, infra x1"],
        [TASK_A, "always", "3/3", "3", "3.0", "10.0", "0.0", "0.0", "0.0", "5.0", "0", "-", "0.02",
         "all_finalized x3"]]
    b = {r[0]: r[1:] for r in blocks(
        text, "B. Behaviour in failed and passed attempts (mean per attempt; attempts showing it)")}
    assert b["rounds"] == ["3.0", "3.0", "2/2", "3/3"]
    assert b["failure label=consensus_failure"] == ["1.0", "0.0", "2/2", "0/3"]
    assert blocks(text, "C. End reasons") == [["all_finalized", "3", "2", "0"], ["infra", "0", "0", "1"]]
    child = digest.failure_digest(small_run, "c001", C001)
    assert blocks(child, "A. Per task")[0][4:12] == ["6.0", "4.0", "15.0", "6.0", "0.0", "5.0", "0", "-"]
    assert "| rule blocks rule=hear_before_finalize | - | 15.0 | 0/0 | 2/2 |" in child
    monkeypatch.setattr(digest, "FAILURE_DIGEST_BYTES", len(text.encode()) - 1)
    cut = digest.failure_digest(small_run, "c000", C000)
    assert re.search(r"\(\d+ behaviour rows not shown: size budget\)", cut)
    assert blocks(cut, "A. Per task") == blocks(text, "A. Per task")


def test_candidates_table_and_budget(small_run):
    """One row per finished candidate with its check plan's signature and the mean rounds, messages and blocks per
    traced attempt; over the byte budget, `fixes` and `lost` become counts and the oldest rows go."""
    scores = {"c000": digest.Score(Fraction(1))}
    table = digest.candidates_table(small_run, "c001", scores)
    assert table.splitlines()[0] == ("| id | version | parent | outcome | expected | score or total | rounds/att | "
                                     "msgs/att | blocks/att | fixes | lost | changed |")
    assert table_rows(table.splitlines()) == [
        ["c000", "v000-silo-base", "-", "-", "-", "1.00", "3.0", "10.0", "0.0", "-", "-", "-"],
        ["c001 <- parent", "v001-chain-rule", "c000", "accepted", "rule_blocks (rule hear_before_finalize) >= 1",
         "total 2", "6.0", "4.0", "21.0", TASK_B, "-", "rulebook.py, wiring.json"]]
    tasks = [f"I-{i:02d}_s{i}" for i in range(40)]
    for i in range(3, 40):
        cid = f"c{i:03d}"
        write_json(small_run / f"candidates/{cid}/meta.json",
                   meta(cid, f"v{i:03d}-r{i}", "c001", "rejected", "rejected:below_parent_mean_with_a_long_code"))
        write_json(small_run / f"candidates/{cid}/decision.json", {"fixes": tasks, "lost": tasks[::-1]})
    many = digest.candidates_table(small_run, "c001", scores)
    assert len(many.encode()) <= digest.CANDIDATES_TABLE_BYTES and "| 40 tasks | 40 tasks |" in many
    assert "older candidates not shown)" in many
    assert len((many + digest.failure_digest(small_run, "c000", C000)).encode()) < 12_000


@pytest.mark.parametrize("expected, text", [
    ({"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 1},
     "rule_blocks (rule hear_before_finalize) >= 1"),
    ({"metric": "rule_blocks", "max_count": 0}, "rule_blocks = 0"),
    ({"metric": "wiring_blocks", "from": 0, "to": 3, "min_count": 2}, "wiring_blocks (from 0, to 3) >= 2"),
    ({"metric": "messages", "from": 4, "to": 0, "max_count": 0}, "messages (from 4, to 0) = 0"),
    ({"metric": "actions", "action": "read", "min_count": 10}, "actions (action read) >= 10"),
    ({"metric": "spawns", "role": "tester", "min_count": 1}, "-"),
    ({"metric": "actions", "min_count": 1}, "-"),
    ({"metric": "rule_blocks", "min_count": 1, "max_count": 0}, "-"),
    (None, "-"),
])
def test_signature_text(expected, text):
    assert digest.signature_text(expected) == text


def test_layout_checker(small_run):
    """A version folder holds rulebook.py, wiring.json and manifest.json; an attempt folder holds attempt.json,
    trial.md, summary.json, transcript.jsonl, rule_log.jsonl and sessions/agent-<i>/agent-<i>.jsonl; anything else
    is reported."""
    rebuild(small_run)
    assert digest.check_layout(small_run) == []
    assert digest.VERSION_ENTRIES == {*paths.VERSION_ENTRIES, paths.MANIFEST} == {"rulebook.py", "wiring.json",
                                                                                 "manifest.json"}
    where = f"candidates/c001/tasks/{TASK_A}/attempt-1"
    attempt = small_run / where
    (attempt / "changes.md").write_text("x\n")
    shutil.copytree(decorum(SILO_TRIAL), attempt / "case")
    (attempt / "sessions/agent-1/extra.jsonl").write_text("{}\n")
    (attempt / "sessions/lead").mkdir()
    (attempt / "sessions/lead/lead.jsonl").write_text("{}\n")
    (small_run / "candidates/c001/version/playbook").mkdir()
    (small_run / "candidates/c000/version/wiring.json").unlink()
    (small_run / f"candidates/c000/tasks/{TASK_A}/attempt-2/trial.md").unlink()
    assert sorted(digest.check_layout(small_run)) == sorted([
        f"{where}/case: not part of an attempt folder",
        f"{where}/changes.md: not part of an attempt folder",
        f"{where}/sessions/agent-1: not an agent folder holding only agent-1.jsonl",
        f"{where}/sessions/lead: not an agent folder holding only lead.jsonl",
        "candidates/c000/version: entries are not those of a version folder (manifest.json, rulebook.py, wiring.json)",
        "candidates/c001/version: entries are not those of a version folder (manifest.json, rulebook.py, wiring.json)",
        f"candidates/c000/tasks/{TASK_A}/attempt-2/trial.md: missing"])


# --------------------------------------------------------------------------------------------------------------------
# render_session.py


SESSION = decorum(SILO_TRIAL) / "sessions" / "agent-0" / "agent-0.jsonl"


def headings(text: str) -> list[tuple[int, str]]:
    return [(int(n), label) for n, label in re.findall(r"^### L(\d+) · (.+)$", text, re.M)]


def test_render_session_on_a_fixture_session(capsys):
    """One block per line, headed by the line number, the round and the kind of line; a reply shows its finish
    reason and token usage, a tool call its parameters, a tool result what the agent was told."""
    assert render_session.main([str(SESSION)]) == 0
    out = capsys.readouterr().out
    assert headings(out) == [
        (1, "session"), (2, "round 0 · system"), (3, "round 0 · user"), (4, "round 1 · assistant"),
        (5, "round 1 · tool call"), (6, "round 1 · tool result"), (7, "round 1 · tool call"),
        (8, "round 1 · tool result"), (9, "round 1 · tool call"), (10, "round 1 · tool result"),
        (11, "round 2 · assistant"), (12, "round 2 · tool call"), (13, "round 2 · tool result"),
        (14, "round 3 · assistant"), (15, "round 3 · tool call"), (16, "round 3 · tool result"),
        (17, "round 3 · tool call"), (18, "round 3 · tool result")]
    assert "### L1 · session\n\nagent agent-0 · provider scripted · model scripted\n" in out
    assert "### L3 · round 0 · user\n\n**Task: Global Maximum**" in out
    assert ("### L4 · round 1 · assistant\n\n(finish stop · tokens input 200, output 30, reasoning 0)\n\n"
            "<tool_call><tool>send_message</tool>") in out
    assert ('### L5 · round 1 · tool call\n\nsend_message {"content": "agent 0: my part is ready", "target_id": 1}\n'
            in out)
    assert '### L18 · round 3 · tool result\n\nsubmit_result -> {"status": "submitted"}\n' in out
    assert render_session.main([str(SESSION), "--from", "12", "--to", "13", "--max-chars", "60"]) == 0
    out = capsys.readouterr().out
    assert headings(out) == [(12, "round 2 · tool call"), (13, "round 2 · tool result")]
    assert "chars cut] ..." in out and "receive_messages {}" in out


def test_render_session_blocked_error_and_unknown_lines(tmp_path, capsys, monkeypatch):
    """A blocked call shows the hook and the message the agent was shown; rule errors and failed model calls have
    their own blocks; a line of another shape is printed as JSON, a line that is not JSON as it is; --grep keeps the
    matching lines with one line each side; --out writes only under out/."""
    trial = blocked_trial(tmp_path)
    session = decorum(trial) / "sessions" / "agent-4" / "agent-4.jsonl"
    with open(session, "a") as f:
        f.write(json.dumps({"type": "rule_error", "round": 6, "rule": "r1", "error": "ZeroDivisionError"}) + "\n")
        f.write(json.dumps({"type": "error", "round": 7, "kind": "server", "status": 503, "error": "gone"}) + "\n")
        f.write(json.dumps({"type": "note", "text": "a b c"}, ensure_ascii=False) + "\n")
        f.write("not json\n")
    total = len(split_lines(session.read_text()))
    assert render_session.main([str(session), "--grep", "wiring:4-0"]) == 0
    out = capsys.readouterr().out
    assert headings(out) == [(5, "round 1 · tool call"), (6, "round 1 · blocked"), (7, "round 1 · tool result")]
    assert ("### L6 · round 1 · blocked\n\nby wiring:4-0\n\nBLOCKED: you cannot message agent 0. You can message "
            "agent 3.\n") in out
    assert render_session.main([str(session), "--from", str(total - 3)]) == 0
    out = capsys.readouterr().out
    assert headings(out) == [(total - 3, "round 6 · rule error"), (total - 2, "round 7 · error"), (total - 1, "note"),
                             (total, "raw")]
    assert "rule r1\n\nZeroDivisionError\n" in out and "kind server · status 503\n\ngone\n" in out
    assert '{"type": "note", "text": "a b c"}' in out and "### L%d · raw\n\nnot json\n" % total in out
    monkeypatch.chdir(tmp_path)
    assert render_session.main([str(session), "--to", "2", "--out", "out/sessions/agent-4.md"]) == 0
    assert headings((tmp_path / "out/sessions/agent-4.md").read_text()) == [(1, "session"), (2, "round 0 · system")]
    assert render_session.main([str(session), "--out", "elsewhere/agent-4.md"]) == 2
    assert not (tmp_path / "elsewhere").exists()
    assert render_session.main([str(tmp_path / "missing.jsonl")]) == 2


def test_render_session_runs_as_a_script_from_a_workspace_root(tmp_path, run_dir, ds):
    """The file copied alone into a workspace root runs on the standard library (a `json.py` planted beside it is
    never imported) and prints the session lines an attempt's trial.md points at."""
    folder = write(blocked_trial(tmp_path / "jobs"), run_dir, ds)
    root = tmp_path / "workspace"
    shutil.copytree(run_dir, root / "evidence")
    shutil.copy(EVOLVER / "loop" / "render_session.py", root / "render_session.py")
    (root / "json.py").write_text("raise SystemExit('the planted json.py was imported')\n")
    command = split_lines((folder / "trial.md").read_text())[-1].split(": ", 1)[1].replace("<i>", "4")
    assert command.startswith("python3 render_session.py evidence/candidates/c000/tasks/")
    done = subprocess.run([sys.executable, *command.split()[1:], "--grep", "rule:hear_before_finalize", "--to", "21"],
                          cwd=root, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and done.stderr == ""
    assert headings(done.stdout) == [(19, "round 3 · tool call"), (20, "round 3 · blocked"),
                                     (21, "round 3 · tool result")]
    assert "by rule:hear_before_finalize\n\nBLOCKED by rule hear_before_finalize: You have heard from 1 agent(s)." \
        in done.stdout
