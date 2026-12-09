"""Behaviour signatures (docs/PRDs/evolver-silo/PLAN.md section 5) on the Silo fixture trial: what a signature
counts in a trial as the bridge wrote it, the two forms, and the reason `problems` gives for each kind of mistake.
(`test_silo_surface.py` has the counts of an edited summary, `set_count` and the profile's numbers.)"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from loop import behaviour

TRIAL = Path(__file__).resolve().parent / "fixtures" / "trial-silo" / "agent" / "decorum"


def test_messages_and_actions_counted_from_the_summary():
    assert behaviour.count(TRIAL, {"metric": "messages", "min_count": 1}) == 10
    assert behaviour.count(TRIAL, {"metric": "messages", "from": 0, "min_count": 1}) == 2
    assert behaviour.count(TRIAL, {"metric": "messages", "to": 0, "min_count": 1}) == 2
    assert behaviour.count(TRIAL, {"metric": "messages", "from": 3, "to": 4, "min_count": 1}) == 1
    assert behaviour.count(TRIAL, {"metric": "messages", "from": 0, "to": 3, "min_count": 1}) == 0
    assert behaviour.count(TRIAL, {"metric": "actions", "action": "read", "min_count": 1}) == 10
    assert behaviour.count(TRIAL, {"metric": "actions", "action": "finalize", "min_count": 1}) == 5


def test_the_fixture_trial_has_no_block():
    """The scripted team under the base version: no rule, every pair connected, so nothing is blocked."""
    assert behaviour.count(TRIAL, {"metric": "rule_blocks", "min_count": 1}) == 0
    assert behaviour.count(TRIAL, {"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 1}) == 0
    assert behaviour.count(TRIAL, {"metric": "wiring_blocks", "min_count": 1}) == 0
    assert not behaviour.holds(TRIAL, {"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 1})
    assert behaviour.holds(TRIAL, {"metric": "messages", "from": 0, "to": 1, "min_count": 1})
    assert not behaviour.holds(TRIAL, {"metric": "messages", "from": 0, "to": 1, "min_count": 2})


def test_removal_form_and_missing_trial():
    removal = {"metric": "messages", "from": 0, "max_count": 0}
    assert behaviour.form(removal) == "removal" and behaviour.form({"metric": "messages", "min_count": 1}) == "appearance"
    assert not behaviour.holds(TRIAL, removal)  # agent 0 sends two messages
    assert behaviour.holds(TRIAL, {"metric": "messages", "from": 0, "to": 3, "max_count": 0})
    assert behaviour.count(None, removal) == 0 and behaviour.holds(None, removal)
    assert not behaviour.holds(None, {"metric": "messages", "min_count": 1})


def test_blocks_by_a_rule_and_by_the_wiring_in_a_variant(tmp_path):
    t = tmp_path / "t"
    shutil.copytree(TRIAL, t)
    s = json.loads((t / "summary.json").read_text())
    s["team"]["blocks"] = {"total": 6, "by_rule": {"hear_before_finalize": 3, "read_before_post": 1},
                           "by_pair": {"0->3": 1, "4->0": 1}}
    s["team"].update(timed_out=True, unparsed_replies=2, failure_labels=["consensus_failure"])
    (t / "summary.json").write_text(json.dumps(s))
    assert behaviour.count(t, {"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 1}) == 3
    assert behaviour.count(t, {"metric": "rule_blocks", "min_count": 1}) == 4
    assert behaviour.count(t, {"metric": "wiring_blocks", "to": 0, "min_count": 1}) == 1
    assert behaviour.count(t, {"metric": "wiring_blocks", "from": 0, "to": 3, "min_count": 1}) == 1
    p = behaviour.profile(t)
    assert (p["rule_blocks"], p["wiring_blocks"], p["timed_out"], p["unparsed_replies"]) == (4, 2, 1, 2)
    assert p["by_rule"] == {"hear_before_finalize": 3, "read_before_post": 1}
    assert p["failure_labels"] == {"consensus_failure": 1}


def test_a_summary_that_is_missing_or_not_an_object_counts_nothing(tmp_path):
    for text in (None, "{ not json", "[1, 2]", json.dumps({"team": "five agents"})):
        folder = tmp_path / f"t{len(list(tmp_path.iterdir()))}"
        folder.mkdir()
        if text is not None:
            (folder / "summary.json").write_text(text)
        assert behaviour.team(folder) == {}
        assert behaviour.count(folder, {"metric": "messages", "min_count": 1}) == 0
        assert behaviour.profile(folder)["messages"] == 0


def test_an_unknown_metric_cannot_be_counted():
    with pytest.raises(behaviour.SignatureError):
        behaviour.count(TRIAL, {"metric": "spawns", "min_count": 1})
    with pytest.raises(behaviour.SignatureError):
        behaviour.set_count({}, {"metric": "spawns"}, 1)


@pytest.mark.parametrize("bad, needle", [
    ({"metric": "decisions", "min_count": 1}, "metric"),
    ({"metric": "rule_blocks"}, "exactly one of"),
    ({"metric": "rule_blocks", "min_count": 0}, ">= 1"),
    ({"metric": "rule_blocks", "min_count": True}, ">= 1"),
    ({"metric": "rule_blocks", "max_count": 1}, "removal"),
    ({"metric": "rule_blocks", "max_count": False}, "removal"),
    ({"metric": "rule_blocks", "rule": "hear before finalize", "min_count": 1}, "rule's name"),
    ({"metric": "rule_blocks", "rule": "a" * 81, "min_count": 1}, "rule's name"),
    ({"metric": "rule_blocks", "rule": "x", "to": 1, "min_count": 1}, "unknown"),
    ({"metric": "messages", "from": 100, "min_count": 1}, "agent number"),
    ({"metric": "messages", "from": 1, "to": 1, "min_count": 1}, "same agent"),
    ({"metric": "wiring_blocks", "action": "post", "min_count": 1}, "unknown"),
    ({"metric": "actions", "action": "spawn", "min_count": 1}, "one of post"),
    (["rule_blocks"], "must be an object"),
])
def test_problems(bad, needle):
    assert any(needle in p for p in behaviour.problems(bad))


def test_valid_signatures_have_no_problems():
    assert behaviour.problems({"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 1}) == []
    assert behaviour.problems({"metric": "wiring_blocks", "from": 0, "to": 99, "min_count": 3}) == []
    assert behaviour.problems({"metric": "messages", "to": 0, "max_count": 0}) == []
    assert behaviour.problems({"metric": "actions", "action": "wait", "max_count": 0}) == []
