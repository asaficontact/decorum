"""The behaviour-activity table of the Silo-Bench surface (`decisions.write_behaviour_activity`, from
`behaviour.profile`; docs/PRDs/evolver-silo/PLAN.md section 7): the counterpart of the rule-activity table, one row
per measure of a team run (runs, rounds, messages, blocks, replies, actions), one column per `evaluate.sh` call."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from loop import behaviour, decisions

SILO_TRIAL = Path(__file__).resolve().parent / "fixtures" / "trial-silo" / "agent" / "decorum"
BLOCKS = {"total": 5, "by_rule": {"hear_before_finalize": 3}, "by_pair": {"0->3": 2}}


def attempt(run: Path, task: str, n: int, out: str, stage: str = "noise", traced: bool = True,
            blocks: dict | None = None) -> Path:
    """An attempt folder of c000 holding a copy of the Silo fixture trial's trace (`summary.json`, `transcript.jsonl`,
    `rule_log.jsonl`, `sessions/`), with `blocks` as its `team.blocks` when given."""
    folder = run / "candidates" / "c000" / "tasks" / task / f"attempt-{n}"
    folder.mkdir(parents=True)
    if traced:
        for name in ("summary.json", "transcript.jsonl", "rule_log.jsonl"):
            shutil.copy(SILO_TRIAL / name, folder / name)
        shutil.copytree(SILO_TRIAL / "sessions", folder / "sessions")
        if blocks is not None:
            summary = json.loads((folder / "summary.json").read_text())
            summary["team"]["blocks"] = blocks
            (folder / "summary.json").write_text(json.dumps(summary))
    (folder / "attempt.json").write_text(json.dumps({"task": task, "attempt": n, "stage": stage,
                                                      "source": {"out": out}}))
    return folder


def test_the_table_sums_each_call_and_shows_the_standard_rows(tmp_path):
    run = tmp_path / "run"
    (run / "candidates" / "c000").mkdir(parents=True)
    (run / "candidates" / "c000" / "meta.json").write_text(json.dumps({"version_name": "v000-silo-base"}))
    attempt(run, "t1", 1, "host/c000/eval/noise-1")
    attempt(run, "t2", 1, "host/c000/eval/noise-1", blocks=BLOCKS)
    attempt(run, "t1", 2, "host/c000/eval/noise-2")
    attempt(run, "t2", 2, "host/c000/eval/noise-2", traced=False)  # an infra trial: no summary, not counted
    attempt(run, "t1", 3, "host/c001/eval/full-1", stage="full")  # another stage: left out
    dest = decisions.write_behaviour_activity(run, "c000", decisions.behaviour_activity_path(run), stage="noise")
    assert dest == run / "host" / "behaviour-activity.md"
    text = dest.read_text()
    assert text.startswith("# Behaviour activity of c000 (v000-silo-base)")
    assert "over 3 traced attempts (stage noise)" in text
    rows = {tuple(c.strip() for c in line.strip("|").split("|")[:2]): line.strip("|").split("|")[2:]
            for line in text.splitlines() if line.startswith("| ") and not line.startswith("| measure")}
    assert [c.strip() for c in rows[("team runs", "all")]] == ["2", "1", "3"]
    assert [c.strip() for c in rows[("team runs", "timed out")]] == ["0", "0", "0"]  # shown even when 0
    assert [c.strip() for c in rows[("rounds", "all")]] == ["6", "3", "9"]
    assert [c.strip() for c in rows[("messages", "delivered")]] == ["20", "10", "30"]
    assert [c.strip() for c in rows[("blocks", "by rules")]] == ["3", "0", "3"]
    assert [c.strip() for c in rows[("blocks", "rule hear_before_finalize")]] == ["3", "0", "3"]
    assert [c.strip() for c in rows[("blocks", "by the wiring")]] == ["2", "0", "2"]
    assert [c.strip() for c in rows[("replies", "all")]] == ["30", "15", "45"]
    assert [c.strip() for c in rows[("replies", "no readable tool call")]] == ["0", "0", "0"]
    assert [c.strip() for c in rows[("actions", "finalize")]] == ["10", "5", "15"]
    # the standard rows in their order, a rule's own row after the two block totals
    assert list(rows) == [*decisions.BEHAVIOUR_ROWS[:6], ("blocks", "rule hear_before_finalize"),
                          *decisions.BEHAVIOUR_ROWS[6:]]
    header = next(line for line in text.splitlines() if line.startswith("| measure"))
    assert [c.strip() for c in header.strip("|").split("|")] == \
        ["measure", "scope", "host/c000/eval/noise-1", "host/c000/eval/noise-2", "total"]


def test_the_table_of_every_stage_counts_every_traced_attempt(tmp_path):
    run = tmp_path / "run"
    (run / "candidates" / "c000").mkdir(parents=True)
    (run / "candidates" / "c000" / "meta.json").write_text(json.dumps({"version_name": "v000-silo-base"}))
    attempt(run, "t1", 1, "host/c000/eval/noise-1")
    attempt(run, "t1", 2, "host/c001/eval/sentinel-1", stage="sentinel")
    text = decisions.write_behaviour_activity(run, "c000", tmp_path / "table.md").read_text()
    assert "over 2 traced attempts (all stages)" in text
    assert "| team runs | all | 1 | 1 | 2 |" in text


def test_behaviour_rows_of_no_trial_are_the_zero_rows():
    assert dict(decisions.behaviour_rows([])) == {k: 0 for k in decisions.BEHAVIOUR_ROWS}
    assert decisions.BEHAVIOUR_ROWS[-4:] == tuple(("actions", a) for a in behaviour.ACTIONS)
