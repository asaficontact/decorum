"""E3 digest tests that `test_silo_digest.py` does not have (07-test-plan.md section 3, E3): the rebuilt evidence
does not depend on the order a file system lists a folder in (EP-18), an atomic write leaves nothing behind when it
fails (EA-10), the one rule for a trial's cost (EA-24, as this arm has it), and line separators inside the JSON
strings of a trace. The trials are the Silo fixture trial and the trials `test_silo_digest.py` builds from it; its
helpers and fixtures are used as they are. Free: no network, no key.
"""

from __future__ import annotations

import json
import os
import random
from fractions import Fraction
from pathlib import Path

import pytest

from loop import decisions, digest, render_session
from loop.render_session import split_lines
from test_silo_digest import (C000, C001, HEALTH, TASK_A, blocked_trial, clean_trial, decorum, ds,  # noqa: F401
                              small_run, write)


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


def rebuild(run_dir: Path) -> dict[str, bytes]:
    """Everything the digest derives from the attempt folders of the small run, rebuilt from scratch."""
    scores = {"c000": digest.Score(Fraction(1))}
    (run_dir / "task_classes.json").unlink(missing_ok=True)
    paths = [digest.write_index(run_dir, "c000", C000, scores["c000"]), digest.write_index(run_dir, "c001", C001, None),
             digest.write_history(run_dir), digest.write_task_classes(run_dir, C000, HEALTH),
             digest.write_behaviour_activity(run_dir, "c000", run_dir / "host/behaviour-activity.md", stage="noise"),
             decisions.write_behaviour_activity(run_dir, "c001", run_dir / "host/c001-activity.md")]
    texts = {str(p.relative_to(run_dir)): p.read_bytes() for p in paths}
    texts["digest"] = digest.failure_digest(run_dir, "c000", C000).encode()
    texts["table"] = digest.candidates_table(run_dir, "c000", scores).encode()
    return texts


@pytest.mark.parametrize("seed", [1, 2])
def test_q_e3_4_rebuild_is_independent_of_file_system_order(small_run, monkeypatch, seed):  # noqa: F811
    """EP-18: the index, the history, the task classes, the two activity tables, the failure digest and the
    candidates table come out byte for byte the same whatever order the folders are listed in."""
    first = rebuild(small_run)
    assert len(first) == 8 and all(first.values())
    shuffle_listings(monkeypatch, seed)
    assert rebuild(small_run) == first


def test_q_e3_4_attempts_are_read_in_task_and_attempt_order_whatever_the_listing(small_run, monkeypatch):  # noqa: F811
    """`read_attempts` sorts by task, then attempt number (attempt 10 after attempt 9), not by what the folder
    listing returns; an unfinished `attempt-N.tmp` is not read."""
    cdir = small_run / "candidates" / "c000"
    for n in (10, 9):
        folder = cdir / "tasks" / TASK_A / f"attempt-{n}"
        folder.mkdir()
        (folder / "attempt.json").write_text(json.dumps({"task": TASK_A, "attempt": n}))
    (cdir / "tasks" / TASK_A / "attempt-11.tmp").mkdir()
    expected = [(a.data["task"], a.data["attempt"]) for a in digest.read_attempts(cdir)]
    assert [n for t, n in expected if t == TASK_A] == [1, 2, 3, 9, 10]
    shuffle_listings(monkeypatch, 5)
    assert [(a.data["task"], a.data["attempt"]) for a in digest.read_attempts(cdir)] == expected


def test_write_atomic_leaves_no_tmp_on_failure(tmp_path, monkeypatch):
    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(digest.os, "replace", fail)
    with pytest.raises(OSError):
        digest._write_atomic(tmp_path / "history.md", "x")
    assert list(tmp_path.iterdir()) == []


def test_q_e3_2_the_one_rule_for_a_trials_cost():
    """EA-24 as this arm has it (docs/PRDs/evolver-silo/PLAN.md section 3, Cost): the fallback must be above 0; an
    unknown (null) cost is charged the fallback as an estimate; a recorded cost is taken as it is, 0 included (a team
    run on a model server of your own, or on the scripted stand-in, is free), on every backend; a faux call's unknown
    cost is 0."""
    for bad in (0, -1.5):
        with pytest.raises(ValueError):
            digest.trial_cost({"cost_usd": None}, "local", bad)
    assert digest.trial_cost({"cost_usd": None}, "local", 1.5) == (1.5, "estimate")
    assert digest.trial_cost({}, "local", 1.5) == (1.5, "estimate")
    assert digest.trial_cost({"cost_usd": 0}, "local", 1.5) == (0.0, "results")
    assert digest.trial_cost({"cost_usd": 0.0}, "local", 1.5) == (0.0, "results")
    assert digest.trial_cost({"cost_usd": 0.02}, "local", 1.5) == (0.02, "results")
    assert digest.trial_cost({"cost_usd": 3}, "local", 1.5) == (3.0, "results")
    assert digest.trial_cost({"cost_usd": -0.5}, "local", 1.5) == (1.5, "estimate")  # a negative cost is no cost
    assert digest.trial_cost({"cost_usd": 0}, "faux", 1.5) == (0.0, "results")
    assert digest.trial_cost({"cost_usd": None}, "faux", 1.5) == (0.0, "results")
    assert digest.trial_cost({"cost_usd": 0.25}, "faux", 1.5) == (0.25, "results")


def test_q_e3_2_a_free_trial_is_recorded_as_free_and_an_unknown_cost_as_an_estimate(tmp_path, run_dir, ds):  # noqa: F811
    """`attempt.json` carries the rule's answer: the recorded 0 of a free team run with source `results`, the
    fallback with source `estimate` when the trial left no cost."""
    free = write(clean_trial(tmp_path / "jobs"), run_dir, ds, cost_usd=0)
    record = json.loads((free / "attempt.json").read_text())
    assert (record["cost_usd"], record["cost_source"]) == (0.0, "results")
    assert "$0.00" in (free / "trial.md").read_text().splitlines()[1]
    unknown = write(clean_trial(tmp_path / "more"), run_dir, ds, n=2, cost_usd=None)
    record = json.loads((unknown / "attempt.json").read_text())
    assert (record["cost_usd"], record["cost_source"]) == (1.5, "estimate")


def test_q_e3_3_line_separators_inside_json_strings(tmp_path, run_dir, ds, capsys):  # noqa: F811
    """U+2028, U+2029 and U+0085 inside JSON strings are not line breaks: a transcript line and a session line that
    hold them raw stay one line each, so every action is read, the session's line numbers do not shift and
    render_session prints one block per line."""
    odd = "a b c\u0085d"
    trial = clean_trial(tmp_path / "jobs")
    d = decorum(trial)
    transcript = split_lines((d / "transcript.jsonl").read_text(encoding="utf-8"))
    first = json.loads(transcript[0])
    assert first["action"] == "post"
    transcript[0] = json.dumps({**first, "text": odd}, ensure_ascii=False)
    (d / "transcript.jsonl").write_text("\n".join(transcript) + "\n", encoding="utf-8")
    session = d / "sessions" / "agent-0" / "agent-0.jsonl"
    lines = split_lines(session.read_text(encoding="utf-8"))
    call = json.loads(lines[4])
    assert call["type"] == "tool_call"
    call["parameters"]["content"] = odd
    lines[4] = json.dumps(call, ensure_ascii=False)
    session.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert len(session.read_text(encoding="utf-8").splitlines()) == len(lines) + 3  # what str.splitlines would see

    folder = write(trial, run_dir, ds)
    attempt = digest.Attempt(folder, json.loads((folder / "attempt.json").read_text()))
    assert attempt.traced and len(attempt.events()) == len(transcript) and attempt.events()[0]["text"] == odd
    copied = folder / digest.session_rel("agent-0")
    assert copied.read_bytes() == session.read_bytes()
    assert render_session.main([str(copied)]) == 0
    out = capsys.readouterr().out
    numbers = [int(line.split(" · ")[0][5:]) for line in split_lines(out) if line.startswith("### L")]
    assert numbers == list(range(1, len(lines) + 1))
    shown = json.dumps({"content": odd, "target_id": call["parameters"]["target_id"]}, ensure_ascii=False,
                       sort_keys=True)
    assert f"### L5 · round 1 · tool call\n\nsend_message {shown}\n" in out


def test_q_e3_3_the_same_trial_gives_the_same_evidence_twice(tmp_path, run_dir, ds):  # noqa: F811
    """EP-18: the same trial digested into two candidates gives the same `trial.md` but for the candidate id, and
    the same copied trace."""
    trial = blocked_trial(tmp_path / "jobs")
    a = write(trial, run_dir, ds, cid="c000")
    b = write(trial, run_dir, ds, cid="c001")
    assert (a / "trial.md").read_text().replace("c000", "c001") == (b / "trial.md").read_text()
    for name in ("summary.json", "transcript.jsonl", "rule_log.jsonl", digest.session_rel("agent-3")):
        assert (a / name).read_bytes() == (b / name).read_bytes()
