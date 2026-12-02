"""Behaviour signatures (PLAN.md 4.3) on the lead-mode fixture trial."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from loop import behaviour

TRIAL = Path(__file__).resolve().parent / "fixtures" / "trial-lead" / "agent" / "decorum"


def test_spawns_counted_from_the_summary():
    assert behaviour.count(TRIAL, {"metric": "spawns", "min_count": 1}) == 3
    assert behaviour.count(TRIAL, {"metric": "spawns", "fork": True, "min_count": 1}) == 1
    assert behaviour.count(TRIAL, {"metric": "spawns", "fork": False, "min_count": 1}) == 2
    assert behaviour.count(TRIAL, {"metric": "spawns", "role": "general", "min_count": 1}) == 3
    assert behaviour.count(TRIAL, {"metric": "spawns", "role": "tester", "min_count": 1}) == 0


def test_commands_counted_from_the_sessions_by_scope():
    lead_cat = {"metric": "commands", "pattern": r"\bcat\b", "scope": "lead", "min_count": 1}
    assert behaviour.count(TRIAL, lead_cat) == 1
    assert behaviour.count(TRIAL, {**lead_cat, "scope": "subagents"}) == 0
    assert behaviour.count(TRIAL, {**lead_cat, "scope": "all"}) == 1
    assert behaviour.holds(TRIAL, lead_cat)
    assert not behaviour.holds(TRIAL, {**lead_cat, "pattern": r"\bpytest\b"})


def test_removal_form_and_missing_trial():
    removal = {"metric": "spawns", "fork": True, "max_count": 0}
    assert not behaviour.holds(TRIAL, removal)
    assert behaviour.count(None, removal) == 0 and behaviour.holds(None, removal)


def test_role_and_test_commands_in_a_variant(tmp_path):
    t = tmp_path / "t"
    shutil.copytree(TRIAL, t)
    s = json.loads((t / "summary.json").read_text())
    s["lead"]["subagents"][1]["role"] = "tester"
    (t / "summary.json").write_text(json.dumps(s))
    f = next((t / "sessions" / "sub-2").glob("*.jsonl"))
    call = {"type": "message", "message": {"role": "assistant", "content": [
        {"type": "toolCall", "id": "x", "name": "bash", "arguments": {"command": "python -m pytest -q tests/"}}]}}
    f.write_text(f.read_text() + json.dumps(call) + "\n")
    assert behaviour.count(t, {"metric": "spawns", "role": "tester", "min_count": 1}) == 1
    assert behaviour.count(t, {"metric": "commands", "pattern": r"\bpytest\b", "scope": "subagents", "min_count": 1}) == 1
    p = behaviour.profile(t)
    assert p["spawns"] == 3 and p["by_role"] == {"general": 2, "tester": 1} and p["forks"] == 1 and p["messages"] == 1
    assert p["commands"]["sub-2"]["tests"] == 1 and p["commands"]["lead"]["bash"] == 1


@pytest.mark.parametrize("bad, needle", [
    ({"metric": "decisions", "min_count": 1}, "metric"),
    ({"metric": "spawns"}, "exactly one of"),
    ({"metric": "spawns", "min_count": 0}, ">= 1"),
    ({"metric": "spawns", "max_count": 1}, "removal"),
    ({"metric": "commands", "pattern": "(", "min_count": 1}, "compile"),
    ({"metric": "commands", "pattern": "x", "scope": "everyone", "min_count": 1}, "scope"),
    ({"metric": "spawns", "role": "tester", "rule": "x", "min_count": 1}, "unknown"),
    ({"metric": "commands", "pattern": "a" * 201, "min_count": 1}, "longer than 200"),
])
def test_problems(bad, needle):
    assert any(needle in p for p in behaviour.problems(bad))


def test_valid_signatures_have_no_problems():
    assert behaviour.problems({"metric": "spawns", "role": "tester", "fork": False, "min_count": 1}) == []
    assert behaviour.problems({"metric": "commands", "pattern": r"\bpytest\b", "scope": "subagents", "max_count": 0}) == []


def test_a_forks_copied_context_is_not_counted_again():
    """sub-3 is a fork of sub-1: its session file starts with sub-1's entries (same ids). Those are sub-1's calls."""
    sub1 = behaviour.tool_calls(TRIAL, "sub-1")
    sub3 = behaviour.tool_calls(TRIAL, "sub-3")
    def calls(entries):
        return [p for e in entries if e.get("type") == "message" and (e.get("message") or {}).get("role") == "assistant"
                for p in (e["message"].get("content") or []) if isinstance(p, dict) and p.get("type") == "toolCall"]
    raw3 = calls(behaviour._entries(TRIAL, "sub-3"))
    assert sub1 and sub3
    assert len(raw3) == len(sub1) + len(sub3), "the fork's file holds sub-1's calls, then its own"
    copied_ids = {e.get("id") for e in behaviour._entries(TRIAL, "sub-1")}
    assert all(e.get("id") not in copied_ids for e in behaviour._own_entries(TRIAL, "sub-3") if e.get("type") != "session")
