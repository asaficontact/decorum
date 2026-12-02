"""The behaviour-activity table of the prompt surface (`decisions.write_behaviour_activity`, from
`behaviour.profile`; docs/PRDs/evolver-prompt/PLAN.md 4.2): the counterpart of the rule-activity table, one row per
measure of the lead's delegation and of the commands run, one column per `evaluate.sh` call."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from loop import decisions

LEAD_TRIAL = Path(__file__).resolve().parent / "fixtures" / "trial-lead" / "agent" / "decorum"


def attempt(run: Path, task: str, n: int, out: str, stage: str = "noise", traced: bool = True) -> Path:
    """An attempt folder of c000 holding a copy of the faux lead trial (summary.json and sessions/)."""
    folder = run / "candidates" / "c000" / "tasks" / task / f"attempt-{n}"
    folder.mkdir(parents=True)
    if traced:
        shutil.copy(LEAD_TRIAL / "summary.json", folder / "summary.json")
        shutil.copytree(LEAD_TRIAL / "sessions", folder / "sessions")
        (folder / "forum.jsonl").write_text("")  # the legacy trace lead mode writes (schema 1)
    (folder / "attempt.json").write_text(json.dumps({"task": task, "attempt": n, "stage": stage,
                                                      "source": {"out": out}}))
    return folder


def test_the_table_sums_each_call_and_shows_the_standard_rows(tmp_path):
    run = tmp_path / "run"
    (run / "candidates" / "c000").mkdir(parents=True)
    (run / "candidates" / "c000" / "meta.json").write_text(json.dumps({"version_name": "v001-lead-base"}))
    attempt(run, "t1", 1, "host/c000/eval/noise-1")
    attempt(run, "t2", 1, "host/c000/eval/noise-1")
    attempt(run, "t1", 2, "host/c000/eval/noise-2")
    attempt(run, "t2", 2, "host/c000/eval/noise-2", traced=False)  # an infra trial: no summary, not counted
    attempt(run, "t1", 3, "host/c001/eval/full-1", stage="full")  # another stage: left out
    dest = decisions.write_behaviour_activity(run, "c000", decisions.behaviour_activity_path(run), stage="noise")
    assert dest == run / "host" / "behaviour-activity.md"
    text = dest.read_text()
    assert text.startswith("# Behaviour activity of c000 (v001-lead-base)")
    assert "over 3 traced attempts (stage noise)" in text
    rows = {tuple(c.strip() for c in line.strip("|").split("|")[:2]): line.strip("|").split("|")[2:]
            for line in text.splitlines() if line.startswith("| ") and not line.startswith("| measure")}
    assert [c.strip() for c in rows[("spawns", "all")]] == ["6", "3", "9"]
    assert [c.strip() for c in rows[("spawns", "forks")]] == ["2", "1", "3"]
    assert [c.strip() for c in rows[("follow-ups", "all")]] == ["2", "1", "3"]
    assert [c.strip() for c in rows[("spawns", "role general")]] == ["6", "3", "9"]
    assert [c.strip() for c in rows[("bash commands", "lead")]] == ["2", "1", "3"]
    assert [c.strip() for c in rows[("test commands", "subagents")]] == ["0", "0", "0"]  # shown even when 0
    assert list(rows)[:3] == [("spawns", "all"), ("spawns", "forks"), ("spawns", "role general")]


def test_behaviour_rows_of_no_trial_are_the_zero_rows():
    assert dict(decisions.behaviour_rows([])) == {k: 0 for k in decisions.BEHAVIOUR_ROWS}
