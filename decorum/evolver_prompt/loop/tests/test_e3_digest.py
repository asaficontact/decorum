"""E3 digest tests on lead-mode trials (07-test-plan.md section 3, E3; docs/PRDs/evolver-prompt/PLAN.md 4.2).

The prompt Evolver's trials are lead-mode trials: `summary.json` (with its `lead` member) and one session per agent
(`sessions/lead/`, `sessions/sub-N/`), no `forum.jsonl`. The trial folders here are copies of the faux lead fixture
(`fixtures/trial-lead`), some changed per test. Free: no network, no key.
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
from loop import behaviour, dataset_file, digest, grading
from loop.render_session import split_lines

LEAD_TRIAL = LOOP_FIXTURES / "trial-lead"
DECOY = "DECORUM-FIXTURE-DECOY-VERIFIER-OUTPUT"
RESULTS = {"schema_version": 1, "complete": True, "version": "v001-lead-base", "version_sha256": "ab" * 32,
           "kernel_sha256": "cd" * 32, "dataset": "fixture-2", "mode": "lead", "backend": "local", "attempts": []}
UNTRACED_TAIL = ["", "## Test result", "no test output recorded"]  # PR #50's tail, without the rules' prompts line
ATTEMPT_KEYS = ["schema_version", "candidate", "task", "attempt", "stage", "for_candidate", "sentinel_kind", "pass",
                "valid", "validity", "scored", "rule_errors", "end_reason", "infra_reason", "infra_retries", "cost_usd",
                "cost_source", "duration_sec", "version_sha256", "kernel_sha256", "source"]
AGENTS = ("lead", "sub-1", "sub-2", "sub-3")
# result character -> (trial folder, reward, validity)
TRIAL_OF = {"1": ("lead-pass", 1, "valid"), "0": ("lead-fail", 0, "valid"), "-": ("lead-infra", 0, "infra_invalid")}


@pytest.fixture(autouse=True)
def _task_text(monkeypatch):
    monkeypatch.setenv("SWEPRO_DIR", str(LOOP_FIXTURES / "swebench-pro"))


def dataset(name: str) -> dataset_file.Dataset:
    return dataset_file.load(LOOP_FIXTURES / "datasets" / f"{name}.json")


TASK_A, TASK_B = dataset("fixture-2").tasks[:2]


def session_file(decorum_dir: Path, agent: str) -> Path:
    (f,) = (decorum_dir / "sessions" / agent).glob("*.jsonl")
    return f


def append_message(path: Path, message: dict, at: str = "2026-12-02T02:56:53.866Z") -> int:
    """Append one session entry holding `message`; returns its 1-based line."""
    lines = split_lines(path.read_text(encoding="utf-8"))
    entry = {"type": "message", "id": f"x{len(lines)}", "parentId": None, "timestamp": at, "message": message}
    path.write_text("\n".join([*lines, json.dumps(entry)]) + "\n", encoding="utf-8")
    return len(lines) + 1


def call_msg(*calls: tuple[str, str, dict], text: str | None = None) -> dict:
    content = ([{"type": "text", "text": text}] if text else []) + [
        {"type": "toolCall", "id": cid, "name": name, "arguments": args} for cid, name, args in calls]
    return {"role": "assistant", "content": content, "stopReason": "toolUse"}


def result_msg(cid: str, name: str, text: str, error: bool = False) -> dict:
    return {"role": "toolResult", "toolCallId": cid, "toolName": name, "content": [{"type": "text", "text": text}],
            "isError": error}


def make_lead_trials(dest: Path) -> Path:
    """Trial folders of one job: `lead-pass` (the fixture), `lead-fail` (sub-2 is a tester that runs a failing
    pytest), `lead-infra` (no kernel output), each with a decoy `verifier/`."""
    for name in ("lead-pass", "lead-fail", "lead-infra"):
        shutil.copytree(LEAD_TRIAL, dest / name)
        (dest / name / "verifier" / "test-output.txt").write_text(f"{DECOY} f2p_passed\n")
    fail = dest / "lead-fail" / "agent" / "decorum"
    summary = json.loads((fail / "summary.json").read_text())
    summary["lead"]["subagents"][1]["role"] = "tester"
    (fail / "summary.json").write_text(json.dumps(summary, indent=2))
    sub2 = session_file(fail, "sub-2")
    append_message(sub2, call_msg(("t1", "bash", {"command": "python -m pytest -q tests/"})))
    append_message(sub2, result_msg("t1", "bash", "1 failed\n\nCommand exited with code 1", error=True))
    shutil.rmtree(dest / "lead-infra" / "agent" / "decorum")
    return dest


def trial_entry(task: str, result: str, cost: float = 1.25) -> dict:
    folder, reward, validity = TRIAL_OF[result]
    infra = result == "-"
    return {"task": task, "trial_dir": f"{folder}/agent/decorum", "reward": reward,
            "outcome": {"1": "passed", "0": "failed", "-": "infra_error"}[result], "valid": validity == "valid",
            "validity": validity, "infra_reason": "sandbox" if infra else None, "infra_retries": 1 if infra else 0,
            "rule_errors": None if infra else 0, "end_reason": None if infra else "authority_done",
            "cost_usd": None if infra else cost, "duration_sec": 70 if infra else 570.0,
            "grade_source": None if infra else "verifier"}


def results_of(trials: list[dict], job: str) -> dict:
    return {**RESULTS, "attempts": [{"attempt": 1, "job": job, "started_at": "2026-12-02T10:00:00Z",
                                     "complete": True, "trials": trials}]}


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


def write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n")


def one_trial(tmp_path: Path, name: str = "lead-pass") -> tuple[dict, Path, digest.Call]:
    trials = make_lead_trials(tmp_path / "jobs")
    char = next(k for k, v in TRIAL_OF.items() if v[0] == name)
    trial = {**trial_entry(TASK_A, char), "trial_dir": str(trials / name / "agent/decorum")}
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "0" * 64, "0" * 64, dataset("fixture-2"), (),
                       "local", 1.5)
    return trial, trials, call


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-2 attempt writing


def test_q_e3_2_attempt_copies_summary_and_one_session_per_agent_folder_and_is_idempotent(tmp_path, run_dir):
    """Q-E3-2: summary.json and each agent's one session (as sessions/<agent>/<agent>.jsonl, incl. every sub-N)
    are copied, nothing of verifier/; attempt.json keeps its fields with pass null for the infra trial; a second
    collection adds nothing and a finished folder is never rewritten."""
    trials = make_lead_trials(tmp_path / "jobs")
    ds = dataset("fixture-2")
    results = {**RESULTS, "attempts": [
        {"attempt": 1, "job": "attempt-1", "trials": [trial_entry(TASK_A, "1"), trial_entry(TASK_B, "0")]},
        {"attempt": 2, "job": "attempt-2", "trials": [trial_entry(TASK_A, "-")]}]}
    first = collect(run_dir, "c000", results, trials, ds, "host/c000/eval/noise-1", "noise")
    assert [p.relative_to(run_dir / "candidates/c000/tasks").as_posix() for p in first] == [
        f"{TASK_A}/attempt-1", f"{TASK_B}/attempt-1", f"{TASK_A}/attempt-2"]
    for folder, source in zip(first[:2], ("lead-pass", "lead-fail")):
        decorum = trials / source / "agent/decorum"
        files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
        assert files == {"attempt.json", "trial.md", "summary.json", "changes.md", "tests.md",
                         *(digest.session_rel(a) for a in AGENTS)}
        assert digest.session_rel("sub-3") == "sessions/sub-3/sub-3.jsonl"
        for agent in AGENTS:
            assert (folder / digest.session_rel(agent)).read_bytes() == session_file(decorum, agent).read_bytes()
        assert (folder / "summary.json").read_bytes() == (decorum / "summary.json").read_bytes()
        assert digest.Attempt(folder, {}).traced and digest.Attempt(folder, {}).events() == []
    infra = first[2]
    assert {p.name for p in infra.iterdir()} == {"attempt.json", "trial.md", "tests.md"}
    assert (infra / "trial.md").read_text().splitlines()[3:] == UNTRACED_TAIL  # EP-12's three lines first
    assert "sandbox" in (infra / "trial.md").read_text()
    assert not digest.Attempt(infra, {}).traced
    for path in run_dir.rglob("*"):
        if path.is_file():
            text = path.read_text()
            assert DECOY not in text and "f2p_passed" not in text and "grade_source" not in text
    records = [json.loads((p / "attempt.json").read_text()) for p in first]
    assert [list(r) for r in records] == [ATTEMPT_KEYS] * 3
    assert [r["pass"] for r in records] == [True, False, None] and [r["scored"] for r in records] == [True, True, False]
    assert records[2]["cost_source"] == "estimate" and records[2]["cost_usd"] == 1.5  # EA-24
    before = snapshot(run_dir)
    assert collect(run_dir, "c000", results, trials, ds, "host/c000/eval/noise-1", "noise") == []
    assert snapshot(run_dir) == before
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "0" * 64, "0" * 64, ds, (), "local", 1.5)
    trial = {**trial_entry(TASK_A, "1"), "trial_dir": str(trials / "lead-pass/agent/decorum")}
    with pytest.raises(FileExistsError):
        digest.write_attempt(trial, run_dir / "candidates/c000", "noise", 1, call=call)


def test_q_e3_2_only_evolve_tasks_and_contract_breaches(tmp_path, run_dir, caplog):
    """EP-13, EP-15: a task outside the EVOLVE dataset is refused; a sub-N folder with two session files is a
    contract breach: the attempt is written without that session and a warning is logged."""
    trial, trials, call = one_trial(tmp_path)
    with pytest.raises(ValueError, match="not a task of the EVOLVE dataset"):
        digest.write_attempt({**trial, "task": "instance_fixture__held-out"}, run_dir / "candidates/c001", "full", 1,
                             call=call)
    with pytest.raises(ValueError, match="absolute"):
        digest.write_attempt({**trial, "trial_dir": "lead-pass/agent/decorum"}, run_dir / "candidates/c001", "full",
                             1, call=call)
    (trials / "lead-pass/agent/decorum/sessions/sub-2/extra.jsonl").write_text("{}\n")
    folder = digest.write_attempt(trial, run_dir / "candidates/c001", "full", 1, call=call).folder
    assert sorted(p.name for p in (folder / "sessions").iterdir()) == ["lead", "sub-1", "sub-3"]
    assert "sessions/sub-2/" in caplog.text and "EP-15" in caplog.text


@pytest.mark.parametrize("change, why", [
    (lambda d: (d / "summary.json").unlink(), "summary.json missing"),
    (lambda d: shutil.rmtree(d / "sessions"), "sessions/ missing"),
])
def test_q_e3_2_an_untraced_trial_gets_the_short_form(change, why, tmp_path, run_dir):
    """04 section 7.3: a trial is traced when it has summary.json and its sessions; otherwise trial.md has the
    three-line form naming what is missing."""
    trial, trials, call = one_trial(tmp_path)
    change(trials / "lead-pass/agent/decorum")
    folder = digest.write_attempt(trial, run_dir / "candidates/c000", "noise", 1, call=call).folder
    assert (folder / "trial.md").read_text().splitlines()[2] == f"No usable kernel output: {why}; infra_reason none."


def test_q_e3_2_a_summary_the_loop_cannot_read_is_not_archived_and_another_mode_raises(tmp_path, run_dir, caplog):
    """A lead summary without the shape the loop reads is not copied (warned; short trial.md); a summary of another
    mode is an error that leaves nothing behind (EP-17)."""
    trial, trials, call = one_trial(tmp_path)
    path = trials / "lead-pass/agent/decorum/summary.json"
    good = json.loads(path.read_text())
    path.write_text(json.dumps({**good, "lead": {**good["lead"], "spawns": "3"}}))
    cdir = run_dir / "candidates/c000"
    folder = digest.write_attempt(trial, cdir, "noise", 1, call=call).folder
    assert not (folder / "summary.json").exists() and "not a lead-mode summary" in caplog.text
    assert "summary.json not readable" in (folder / "trial.md").read_text()
    for other in ({**good, "mode": "forum"}, {**good, "schema_version": 2}):
        path.write_text(json.dumps(other))
        with pytest.raises(digest.TraceSchemaError):
            digest.write_attempt(trial, cdir, "noise", 2, call=call)
        assert not (cdir / f"tasks/{TASK_A}/attempt-2").exists() and not list(cdir.rglob("*.tmp"))


def test_q_e3_7_host_paths_are_scrubbed(tmp_path, monkeypatch):
    """EP-43: the trial folder becomes <trial>, its job folder and the home folder <host>; no line is added."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    run_dir = home / "decorum/evolver_prompt/runs/r1"
    job = tmp_path / "elsewhere/jobs/attempt-1"
    trials = make_lead_trials(job)
    trial_folder = trials / "lead-pass"
    sub1 = session_file(trial_folder / "agent/decorum", "sub-1")
    lines = sub1.read_text().count("\n")
    append_message(sub1, result_msg("zz", "bash", f"{trial_folder}/verifier/x {job}/config.json {home}/n {home}2/k"))
    hosts = digest.host_paths(run_dir, tmp_path / "work")
    (folder, *_) = collect(run_dir, "c000", results_of([trial_entry(TASK_A, "1")], "noise-1"), trials,
                           dataset("fixture-2"), "host/c000/eval/noise-1", "noise", hosts)
    copied = (folder / digest.session_rel("sub-1")).read_text()
    assert f"<trial>/verifier/x <host>/config.json <host>/n {home}2/k" in copied
    assert copied.count("\n") == lines + 1
    leaks = [p for p in (run_dir / "candidates").rglob("*") if p.is_file()
             for needle in (f"{home}/", str(job)) if needle in p.read_text()]
    assert leaks == []


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-3 trial.md of a lead trial


SECTIONS = ["## Test result", "## Signals", "## Delegation", "## Lead timeline", "## Subagents", "## End",
            "## Final change", "## Files"]


def sections(text: str) -> dict[str, list[str]]:
    out, current = {}, "head"
    for line in split_lines(text):
        if line.startswith("## "):
            current = line
            out[current] = []
        else:
            out.setdefault(current, []).append(line)
    return out


def written_trial(tmp_path: Path, run_dir: Path, name: str = "lead-pass", edit=None) -> tuple[Path, str]:
    trial, trials, call = one_trial(tmp_path, name)
    if edit is not None:
        edit(trials / name / "agent/decorum")
    folder = digest.write_attempt(trial, run_dir / "candidates/c000", "noise", 1, call=call).folder
    return folder, (folder / "trial.md").read_text()


def test_q_e3_3_trial_md_of_the_lead_fixture(tmp_path, run_dir):
    """Golden-ish: the sections in order; the signals, the delegation table, the lead timeline (spawns with their
    task and the report's first lines, the fork, the follow-up, the bash command, the final text) and the
    per-subagent summaries (a fork's copied context skipped) read exactly so."""
    folder, text = written_trial(tmp_path, run_dir)
    assert [line for line in split_lines(text) if line.startswith("## ")] == SECTIONS
    s = sections(text)
    assert s["head"][1] == ("stage noise · **PASS** · valid · end authority_done · $1.25 · 09:30 · mode lead · "
                            "rulebook base-1")
    assert s["## Signals"][0] == (
        "result PASS · valid true (valid) · end authority_done · cost $1.25 (subagents $0.01) · spawns 3 (fresh 2, "
        "forks 1) · follow-ups 1 · refused team calls 0 · subagents done 3, failed 0, stopped 0 · caps 6 total, 4 live"
        " · bash lead 1, subagents 2 · test runs lead 0, subagents 0 · llm calls 12 · kernel errors 0")
    assert s["## Delegation"][:5] == [
        "| subagent | role | fork_of | tasks | status | cost_usd | bash | tests | files edited | first task |",
        "|---|---|---|---|---|---|---|---|---|---|",
        "| sub-1 | general | - | 1 | done | 0.0035 | 0 | 0 | 1 | Write DECORUM_LEAD_A.md with one line saying who "
        "wrote it, then report. |",
        "| sub-2 | general | - | 2 | done | 0.0063 | 1 | 0 | 1 | Write DECORUM_LEAD_B.md with one line saying who "
        "wrote it, then report. |",
        "| sub-3 | general | sub-1 | 1 | done | 0.0036 | 1 | 0 | 0 | Append the line \"appended by a fork\" to "
        "DECORUM_LEAD_A.md, then report. |"]
    assert s["## Lead timeline"][:-1] == [
        '`L4` 00:00 USER "Write smoke files."',
        '`L5` 00:00 **SPAWN** sub-1 (general) · task: "Write DECORUM_LEAD_A.md with one line saying who wrote it, '
        'then report."',
        '  -> done: "Wrote DECORUM_LEAD_A.md."',
        '`L5` 00:00 **SPAWN** sub-2 (general) · task: "Write DECORUM_LEAD_B.md with one line saying who wrote it, '
        'then report."',
        '  -> done: "Wrote DECORUM_LEAD_B.md."',
        '`L8` 00:00 **SPAWN** sub-3 (general, fork of sub-1) · task: "Append the line \\"appended by a fork\\" to '
        'DECORUM_LEAD_A.md, then report."',
        '  -> done: "Appended a line to DECORUM_LEAD_A.md."',
        '`L8` 00:00 **FOLLOW-UP** sub-2 · message: "Check that DECORUM_LEAD_B.md is not empty, then report."',
        '  -> done: "Checked DECORUM_LEAD_B.md: DECORUM_LEAD_B.md ok."',
        "`L11` 00:00 `$ cat DECORUM_LEAD_A.md DECORUM_LEAD_B.md` · exit 0",
        '`L13` 00:00 **FINAL** SAYS "Done: DECORUM_LEAD_A.md and DECORUM_LEAD_B.md written by two subagents, '
        'DECORUM_LEAD_A.md appended by a fork, DECORUM_LEAD_B.md checked by a follow-up."']
    subs = "\n".join(s["## Subagents"])
    assert ("### sub-3 · general · fork of sub-1 · tasks 1 · done · $0.0036 · sessions/sub-3/sub-3.jsonl (11 lines)\n"
            "(fork of sub-1: L1-L7 are its copied context)\n"
            '- task `L8`: "Append the line \\"appended by a fork\\" to DECORUM_LEAD_A.md, then report."\n'
            '  report `L11`: "Appended a line to DECORUM_LEAD_A.md."\n'
            "- commands: 1 (test runs 0)\n"
            "  - `L9` `$ echo 'appended by a fork (sub-3)' >> DECORUM_LEAD_A.md` · exit 0\n"
            "- files edited (write/edit calls): none") in subs
    assert '- follow-up `L8`: "Check that DECORUM_LEAD_B.md is not empty, then report."' in subs
    assert s["## End"][1] == ('**END** {"end_reason":"authority_done","validity":"valid","cost_usd":1.25,'
                              '"duration_sec":570.0,"pass":true}')
    assert s["## Files"][0] == ("summary.json · sessions/lead/lead.jsonl (13 lines) · sessions/sub-1/sub-1.jsonl "
                                "(7 lines) · sessions/sub-2/sub-2.jsonl (11 lines) · sessions/sub-3/sub-3.jsonl "
                                "(11 lines) · changes.md · tests.md")
    assert s["## Test result"][0] == "no test output recorded"  # the fixture's verifier/ holds no grading log
    lead = split_lines((folder / digest.session_rel("lead")).read_text())
    for n in map(int, re.findall(r"^`L(\d+)`", "\n".join(s["## Lead timeline"]), re.M)):
        assert json.loads(lead[n - 1])["type"] == "message"  # every pointer names a message line
    again = digest.render_trial(json.loads((folder / "attempt.json").read_text()), None,
                                json.loads((folder / "summary.json").read_text()),
                                {a: (folder / digest.session_rel(a)).read_text() for a in AGENTS},
                                extra=digest.Extra(grading.trial_section(None)))
    assert again == text.replace(text[text.index("## Final change"):text.index("## Files")], "").replace(
        " · changes.md", "")  # same inputs, same bytes (EP-18)


def test_q_e3_3_refusals_failures_exit_codes_and_test_markers(tmp_path, run_dir):
    """A spawn refused by a cap, a failed subagent, a role, a failing test command and other tools collapsed into
    one line show in the timeline, the signals and the end."""
    def edit(d: Path) -> None:
        lead = session_file(d, "lead")
        append_message(lead, call_msg(("r1", "spawn_subagent", {"task": "Review the diff.", "role": "reviewer"}),
                                      ("r2", "bash", {"command": "pytest -q tests/test_x.py"})))
        append_message(lead, result_msg("r1", "spawn_subagent", "Refused (max_subagents): this trial has started 6",
                                        error=True))
        append_message(lead, result_msg("r2", "bash", "E assert 1 == 2\n\nCommand exited with code 2", error=True))
        append_message(lead, call_msg(("r3", "read", {"path": "a.py"}), ("r4", "edit", {"path": "a.py", "edits": []})))
        append_message(lead, result_msg("r3", "read", "x = 1"))
        append_message(lead, result_msg("r4", "edit", "Could not find the text", error=True))
        summary = json.loads((d / "summary.json").read_text())
        summary["lead"]["subagents"][0]["status"] = "failed"
        (d / "summary.json").write_text(json.dumps(summary))

    _, text = written_trial(tmp_path, run_dir, edit=edit)
    timeline = "\n".join(sections(text)["## Lead timeline"])
    assert '**SPAWN** - (reviewer) · task: "Review the diff."\n  -> refused (max_subagents): ' in timeline
    assert "`$ pytest -q tests/test_x.py` · exit 2 · [test]" in timeline
    assert re.search(r"`L\d+` 00:00 tools: edit 1, read 1 · edited: a\.py · 1 failed", timeline)
    signals = sections(text)["## Signals"][0]
    assert "refused team calls 1" in signals and "subagents done 2, failed 1" in signals
    assert "test runs lead 1, subagents 0" in signals
    assert "subagents not done: sub-1 (failed)" in "\n".join(sections(text)["## End"])


def test_q_e3_3_clip_budget_and_middle_drop(tmp_path, run_dir, monkeypatch):
    """EP-22, EP-23: long texts are clipped; over the budget the lead timeline keeps its first and last 100
    entries plus every spawn and follow-up, with one marker per dropped stretch; still over, the subagent command
    lists shrink, then the status line says `over`."""
    def edit(d: Path) -> None:
        lead = session_file(d, "lead")
        for i in range(400):
            append_message(lead, call_msg((f"b{i}", "bash", {"command": f"ls dir{i} " + "x" * 150}), text="y" * 900))
            append_message(lead, result_msg(f"b{i}", "bash", "ok"))
            if i == 200:
                append_message(lead, call_msg((f"s{i}", "message_subagent", {"name": "sub-1", "message": "Again."})))
                append_message(lead, result_msg(f"s{i}", "message_subagent", "subagent sub-1 (general) finished:\nok"))

    _, text = written_trial(tmp_path, run_dir, edit=edit)
    assert len(text.encode()) <= digest.TRIAL_MD_BUDGET and " · reduced: middle\n" in text
    timeline = sections(text)["## Lead timeline"]
    assert any(re.fullmatch(r"\[\d+ entries omitted, sessions/lead\.jsonl L\d+-L\d+: \d+ commands, 0 tool runs, "
                            r"\d+ texts\]", line) for line in timeline)
    assert sum("**SPAWN**" in line for line in timeline) == 3
    assert any('**FOLLOW-UP** sub-1 · message: "Again."' in line for line in timeline)
    assert "[600 chars cut]" in text  # a 900-character text clipped to 300

    monkeypatch.setattr(digest, "TRIAL_MD_BUDGET", 2_000)
    attempt = {"task": TASK_A, "candidate": "c000", "attempt": 1, "stage": "noise", "validity": "valid",
               "pass": True, "end_reason": "authority_done", "cost_usd": 1.0, "duration_sec": 1.0, "infra_reason": None}
    d = tmp_path / "jobs/lead-pass/agent/decorum"
    over = digest.render_trial(attempt, None, json.loads((d / "summary.json").read_text()),
                               {a: session_file(d, a).read_text() for a in AGENTS})
    assert " · reduced: middle,commands,over\n" in over


def test_q_e3_3_line_separators_inside_json_strings(tmp_path, run_dir, capsys, monkeypatch):
    """U+2028, U+2029 and U+0085 inside JSON strings are not line breaks: pointers name the right lines and
    render_session prints one block per line."""
    odd = "a b c\u0085d"

    def edit(d: Path) -> None:
        lead = session_file(d, "lead")
        lines = split_lines(lead.read_text(encoding="utf-8"))
        obj = json.loads(lines[3])
        obj["message"]["content"][0]["text"] = odd
        lines[3] = json.dumps(obj, ensure_ascii=False)
        lead.write_text("\n".join(lines) + "\n", encoding="utf-8")

    folder, text = written_trial(tmp_path, run_dir, edit=edit)
    assert f"`L4` 00:00 USER {json.dumps(odd, ensure_ascii=False)}" in text and "`L11` " in text
    monkeypatch.chdir(folder)
    from loop import render_session
    assert render_session.main([digest.session_rel("lead")]) == 0
    assert len(re.findall(r"^### L\d+ · ", capsys.readouterr().out, re.M)) == 13


def test_q_e3_5_changes_skip_a_forks_copied_context(tmp_path, run_dir):
    """changes.md replays each edit once: the write a fork copied from its source is not counted for the fork."""
    folder, _ = written_trial(tmp_path, run_dir)
    changes = (folder / "changes.md").read_text()
    steps = re.findall(r"^- `[^`]+` (\S+) write", changes, re.M)
    assert sorted(steps) == ["sub-1", "sub-2"]
    assert "sessions/sub-1/sub-1.jsonl:L5" in changes


# --------------------------------------------------------------------------------------------------------------------
# Q-E3-4 to Q-E3-7 on a synthetic run of lead attempts

NEVER = ["00000", "00000", "00000", "00000"]
FLAKY = ["10101", "01110", "11-01", "10000", "00111"]
FAILED = sum(p.count("0") for p in NEVER + FLAKY)
PASSED = 99 - FAILED


def meta(cid: str, version: str, parent: str | None, status: str, outcome: str | None = None, **extra) -> dict:
    return {"schema_version": 1, "id": cid, "version_name": version, "version_sha256": "ab" * 32, "parent": parent,
            "status": status, "outcome": outcome, "s_snapshot": None, "canary": None, **extra}


def classes_of(attempts: list[digest.Attempt], tasks, ancestors: list[digest.Attempt] = ()) -> dict[str, str]:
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


def version_folder(dest: Path, name: str, changes: list[dict]) -> None:
    shutil.copytree(FIXTURES / "v000-base", dest)
    manifest = json.loads((dest / "manifest.json").read_text())
    (dest / "manifest.json").write_text(json.dumps({**manifest, "name": name, "changes": changes}, indent=2))


def build_synthetic_run(root: Path) -> Path:
    ds = dataset("fixture-20")
    tasks = sorted(ds.tasks)
    run_dir = root / "runs" / "synthetic"
    trials = make_lead_trials(root / "jobs")
    write_json(run_dir / "state.json", {"schema_version": 1, "kernel_sha256": RESULTS["kernel_sha256"],
                                        "dataset": {"name": "fixture-20", "hash": ds.hash, "tasks": list(ds.tasks)}})
    write_json(run_dir / "spend.json", {"schema_version": 1, "entries": []})
    (run_dir / "host" / "c000").mkdir(parents=True)
    patterns = dict(zip(tasks, ["11111"] * 11 + NEVER + FLAKY))
    write_json(run_dir / "candidates/c000/meta.json", meta("c000", "v001-lead-base", None, "flagged"))
    version_folder(run_dir / "candidates/c000/version", "v001-lead-base", [])
    for p in range(5):
        entries = [trial_entry(t, patterns[t][p], cost=1.0 + p / 8) for t in tasks]
        collect(run_dir, "c000", results_of(entries, f"noise-{p + 1}"), trials, ds,
                f"host/c000/eval/noise-{p + 1}", "noise")
    treatment, preservation = [tasks[11], tasks[12]], tasks[0]
    write_json(run_dir / "candidates/c001/meta.json", meta(
        "c001", "v002-r1", "c000", "rejected", "rejected:below_parent_mean",
        s_snapshot={"never": tasks[11:15], "always": tasks[:11], "flaky": tasks[15:], "unknown": []},
        canary={"preservation_task": preservation, "tasks": [*treatment, preservation], "form": "appearance"}))
    version_folder(run_dir / "candidates/c001/version", "v002-r1",
                   [{"component": "prompt", "key": "playbook/lead.md", "what": "w", "why": "y"}])
    write_json(run_dir / "candidates/c001/check_plan.json", {
        "treatment_tasks": treatment, "rationale": "r", "expected_effect": "e",
        "expected": {"metric": "spawns", "role": "tester", "min_count": 1}})
    (run_dir / "candidates/c001/proposal.md").write_text("# Proposal\n")
    write_json(run_dir / "candidates/c001/stage0/check-result.json", {"ok": True})
    collect(run_dir, "c001", results_of([trial_entry(t, "1" if t != tasks[12] else "0")
                                         for t in [*treatment, preservation]], "canary-1"),
            trials, ds, "host/c001/eval/canary-1", "canary")
    full = {t: ("1" if t in (tasks[11], *tasks[:10]) else "-" if t == tasks[19] else "0") for t in tasks}
    collect(run_dir, "c001", results_of([trial_entry(t, r) for t, r in full.items()], "full-1"),
            trials, ds, "host/c001/eval/full-1", "full")
    write_json(run_dir / "candidates/c001/decision.json", {
        "schema_version": 1, "id": "c001", "outcome": "rejected:below_parent_mean", "stage": "decide",
        "fixes": [tasks[11]], "lost": [tasks[10]]})
    write_json(run_dir / "candidates/c002/meta.json", meta("c002", "v003-r2", "c000", "in_progress"))
    version_folder(run_dir / "candidates/c002/version", "v003-r2", [])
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
    shutil.copytree(synthetic_root, tmp_path / "copy")
    return tmp_path / "copy" / "runs" / "synthetic"


def run_classes(run_dir: Path) -> dict[str, dict[str, str]]:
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
    classes = run_classes(run_dir)
    scores = {"c000": noise_score(run_dir)}
    (run_dir / "task_classes.json").unlink(missing_ok=True)
    paths = [digest.write_index(run_dir, cid, classes[cid], scores.get(cid)) for cid in classes if cid != "noise"]
    paths += [digest.write_history(run_dir), digest.write_task_classes(run_dir, classes["noise"], HEALTH),
              digest.write_behaviour_activity(run_dir, "c000", run_dir / "host/behaviour-activity.md", stage="noise")]
    texts = {str(p.relative_to(run_dir)): p.read_bytes() for p in paths}
    texts["digest"] = digest.failure_digest(run_dir, "c000", classes["c000"]).encode()
    texts["table"] = digest.candidates_table(run_dir, "c000", scores).encode()
    return texts


def table_rows(text: str, title: str) -> list[list[str]]:
    block = text.split(f"{title}\n\n", 1)[1].split("\n\n", 1)[0].splitlines()
    return [[c.strip() for c in line.strip("|").split(" | ")] for line in block[2:] if line.startswith("|")]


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
    """`os.listdir` and `os.scandir` list every folder in a random order (also used by test_e3_e2e)."""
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


@pytest.mark.parametrize("seed", [1, 2])
def test_q_e3_4_rebuild_is_independent_of_file_system_order(synthetic_run, monkeypatch, seed):
    first = rebuild(synthetic_run)
    shuffle_listings(monkeypatch, seed)
    assert rebuild(synthetic_run) == first


def test_q_e3_4_history_and_index(synthetic_run):
    rebuild(synthetic_run)
    rows = (synthetic_run / "history.md").read_text().splitlines()[2:]
    assert len(rows) == 100 + 3 + 20
    assert {r.split(" | ")[6] for r in rows} == {"PASS", "FAIL", "INFRA"}
    c000 = (synthetic_run / "candidates/c000/tasks/index.md").read_text().splitlines()
    assert c000[0] == "always 11 · never 4 · flaky 5 · unknown 0 · score 13.60"
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    assert c000[4] == (f"| [{tasks[0]}]({tasks[0]}/task.md) | always | - | 5/5 | 5 | nP nP nP nP nP | 6.25 | "
                       + ", ".join(["authority_done"] * 5) + " |  |")
    c001 = (synthetic_run / "candidates/c001/tasks/index.md").read_text()
    assert f"| [{tasks[11]}]({tasks[11]}/task.md) | always | never | 2/2 | 2 | cP fP |" in c001


def test_q_e3_4_task_classes_count_behaviour(synthetic_run):
    rebuild(synthetic_run)
    tc = json.loads((synthetic_run / "task_classes.json").read_text())
    assert tc["totals"] == [14, 13, 14, 13, 14] and tc["mean"] == 13.6 and tc["version"] == "v001-lead-base"
    assert tc["validity"] == {"valid": 99, "rule_invalid": 0, "infra_invalid": 1}
    assert tc["end_reasons"] == {"authority_done": 99, "infra": 1} and "rule_decisions" not in tc
    beh = tc["behaviour"]
    assert beh["traced"] == 99 and beh["totals"]["spawns"] == 3 * 99 and beh["totals"]["forks"] == 99
    assert beh["totals"]["spawns role=tester"] == FAILED and beh["totals"]["subagent test runs"] == FAILED
    assert list(beh["totals"])[:9] == [name for name, _ in digest.BEHAVIOUR_METRICS]


def test_q_e3_6_failure_digest_shows_behaviour_counts(synthetic_run):
    """04 section 7.3 for lead traces: A per task with behaviour means, B each behaviour in failed against passed
    attempts, C end reasons; counts only, no advice."""
    classes = run_classes(synthetic_run)["c000"]
    text = digest.failure_digest(synthetic_run, "c000", classes)
    assert text == digest.failure_digest(synthetic_run, "c000", classes)
    assert not re.search(r"\b(because|cause|caused|should|recommend|suggest|try)\b", text, re.I)
    a = table_rows(text, "A. Per task")
    assert len(a) == 20 and a[0][1] == "never"
    assert a[0][4:13] == ["3.0", "1.0", "1.0", "1.0", "3.0", "0.0", "1.0", "0.0", "0"]
    b = {r[0]: r[1:] for r in table_rows(
        text, "B. Behaviour in failed and passed attempts (mean per attempt; attempts showing it)")}
    assert b["subagent test runs"] == ["1.0", "0.0", f"{FAILED}/{FAILED}", f"0/{PASSED}"]
    assert b["spawns role=tester"] == ["1.0", "0.0", f"{FAILED}/{FAILED}", f"0/{PASSED}"]
    assert b["spawns"] == ["3.0", "3.0", f"{FAILED}/{FAILED}", f"{PASSED}/{PASSED}"]
    assert table_rows(text, "C. End reasons") == [["authority_done", str(PASSED), str(FAILED), "0"],
                                                  ["infra", "0", "0", "1"]]


def test_q_e3_6_candidates_table_and_budget(synthetic_run, monkeypatch):
    scores = {"c000": noise_score(synthetic_run)}
    table = digest.candidates_table(synthetic_run, "c000", scores)
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    assert table_rows("T\n\n" + table, "T") == [
        ["c000 <- parent", "v001-lead-base", "-", "-", "-", "13.60", "3.0", "-", "-", "-"],
        ["c001", "v002-r1", "c000", "rejected:below_parent_mean", "spawns role=tester >=1", "total 11", "3.0",
         tasks[11], tasks[10], "playbook/lead.md"]]
    for i in range(3, 38):
        cid = f"c{i:03d}"
        write_json(synthetic_run / f"candidates/{cid}/meta.json",
                   meta(cid, f"v{i:03d}-r{i}", "c001", "rejected", "rejected:below_parent_mean_with_a_long_code"))
        write_json(synthetic_run / f"candidates/{cid}/decision.json", {"fixes": tasks, "lost": tasks[::-1]})
    many = digest.candidates_table(synthetic_run, "c001", scores)
    assert len(many.encode()) <= digest.CANDIDATES_TABLE_BYTES and "| 20 tasks | 20 tasks |" in many
    classes = run_classes(synthetic_run)["c000"]
    full = digest.failure_digest(synthetic_run, "c000", classes)
    assert len((many + full).encode()) < 12_000
    monkeypatch.setattr(digest, "FAILURE_DIGEST_BYTES", len(full.encode()) - 1)
    cut = digest.failure_digest(synthetic_run, "c000", classes)
    assert re.search(r"\(\d+ behaviour rows not shown: size budget\)", cut)
    assert table_rows(cut, "A. Per task") == table_rows(full, "A. Per task")


@pytest.mark.parametrize("expected, text", [
    ({"metric": "spawns", "role": "tester", "fork": False, "min_count": 2}, "spawns role=tester fork=false >=2"),
    ({"metric": "commands", "pattern": r"\bpytest\b", "scope": "subagents", "max_count": 0},
     r"commands /\bpytest\b/ subagents =0"),
    ({"metric": "commands", "pattern": "x", "min_count": 1}, "commands /x/ all >=1"),
    ({"rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1}, "-"),
    (None, "-"),
])
def test_q_e3_6_signature_text(expected, text):
    assert digest.signature_text(expected) == text


def test_q_e3_7_behaviour_activity_table(synthetic_run):
    """The counterpart of the rule-activity table: one row per behaviour metric, one column per noise pass, the
    sums of behaviour.profile over the traced attempts; the old name writes the same table."""
    dest = synthetic_run / "host" / "behaviour-activity.md"
    digest.write_behaviour_activity(synthetic_run, "c000", dest, stage="noise")
    text = dest.read_text()
    header = text.split("call.\n\n", 1)[1].splitlines()[0]
    assert header == "| behaviour | " + " | ".join(f"host/c000/eval/noise-{p}" for p in range(1, 6)) + " | total |"
    rows = {r[0]: [int(x) for x in r[1:]] for r in table_rows(text, "one column per `evaluate.sh` call.")}
    expected: Counter = Counter()
    for a in digest.read_attempts(synthetic_run / "candidates/c000"):
        if a.data["stage"] == "noise" and a.traced:
            expected.update({"spawns": behaviour.profile(a.folder)["spawns"]})
    assert rows["spawns"][-1] == expected["spawns"] == 297 and sum(rows["spawns"][:-1]) == 297
    assert rows["subagent test runs"][-1] == FAILED
    assert digest.write_rule_activity is digest.write_behaviour_activity


def test_q_e3_1_layout_checker(synthetic_run):
    rebuild(synthetic_run)
    assert digest.check_layout(synthetic_run) == []
    tasks = sorted(json.loads((synthetic_run / "state.json").read_text())["dataset"]["tasks"])
    attempt = synthetic_run / f"candidates/c001/tasks/{tasks[0]}/attempt-1"
    (attempt / "forum.jsonl").write_text("{}\n")
    (attempt / "sessions/sub-1/extra.jsonl").write_text("{}\n")
    (attempt / "sessions/notes.txt").write_text("x")
    shutil.copytree(LEAD_TRIAL / "verifier", attempt / "verifier")
    where = f"candidates/c001/tasks/{tasks[0]}/attempt-1"
    assert sorted(digest.check_layout(synthetic_run)) == sorted([
        f"{where}/forum.jsonl: not part of an attempt folder",
        f"{where}/verifier: not part of an attempt folder",
        f"{where}/sessions/notes.txt: not an agent folder holding only notes.txt.jsonl",
        f"{where}/sessions/sub-1: not an agent folder holding only sub-1.jsonl"])


def test_ea_10_attempt_files_and_folders_are_flushed_before_the_rename(tmp_path, run_dir, monkeypatch):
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
    folder, _ = written_trial(tmp_path, run_dir)
    first = events[:events.index(("rename", "attempt-1")) + 2]
    assert {name for kind, name in first if kind == "file"} == {p.name for p in folder.rglob("*") if p.is_file()}
    assert {("dir", a) for a in AGENTS} | {("dir", "sessions")} <= set(first)
    assert first[-3:] == [("dir", "attempt-1.tmp"), ("rename", "attempt-1"), ("dir", folder.parent.name)]


def test_write_atomic_leaves_no_tmp_on_failure(tmp_path, monkeypatch):
    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(digest.os, "replace", fail)
    with pytest.raises(OSError):
        digest._write_atomic(tmp_path / "history.md", "x")
    assert list(tmp_path.iterdir()) == []


def test_q_e3_2_fallback_cost_must_be_positive():
    with pytest.raises(ValueError):
        digest.trial_cost({"cost_usd": None}, "local", 0)
    assert digest.trial_cost({"cost_usd": 0}, "faux", 1.5) == (0.0, "results")
    assert digest.trial_cost({"cost_usd": 0}, "prime", 1.5) == (1.5, "estimate")
