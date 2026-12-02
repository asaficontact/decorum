"""Select and test after an explore run (`loop/explore_select.py`; owner decision, 2026-12-02): the top K accepted
versions by EVOLVE score on VALIDATION, the best once on TEST with the lead base beside it, the report beside the
existing TEST baselines. Free: the fake backend and proposer on fixture-20, VALIDATION and TEST on fixture-2."""

from __future__ import annotations

import csv
import json
from fractions import Fraction
from pathlib import Path

import pytest

from loop import explore, explore_select
from loop.archive import read_json
from test_explore import TASKS, run_dir, start_args, tree  # noqa: F401
from test_explore_scoring import use, write_scenario  # noqa: F401
from conftest import LOOP_FIXTURES

SMALL = LOOP_FIXTURES / "datasets" / "fixture-2.json"
SMALL_TASKS = read_json(SMALL)["tasks"]


# ------------------------------------------------------------------------------------------- pure parts
def test_pick_ranks_by_evolve_score_then_the_older_id():
    scores = {"c003": Fraction(18), "c001": Fraction(19), "c002": Fraction(19), "c004": Fraction(17)}
    assert explore_select.pick(scores, 3) == ["c001", "c002", "c003"]
    assert explore_select.pick(scores, 10) == ["c001", "c002", "c003", "c004"]
    assert explore_select.pick({}, 3) == []


def test_choose_takes_the_best_validation_then_the_evolve_score_then_the_older_id():
    evolve = {"c001": Fraction(18), "c002": Fraction(19), "c003": Fraction(19)}
    assert explore_select.choose({"c001": Fraction(15), "c002": Fraction(14)}, evolve) == "c001"
    assert explore_select.choose({"c001": Fraction(15), "c002": Fraction(15)}, evolve) == "c002"
    assert explore_select.choose({"c003": Fraction(15), "c002": Fraction(15)}, evolve) == "c002"


def test_parallel_and_caps():
    assert explore_select.parallel_total("prime", 45, [20] * 6, None) == 120
    assert explore_select.parallel_total("prime", 45, [20] * 9, None) == 150
    assert explore_select.parallel_total("prime", 45, [40], None) == 40
    assert explore_select.parallel_total("local", 4, [40, 40], None) == 4
    assert explore_select.parallel_total("prime", 45, [40, 40], 30) == 30
    assert explore_select.call_cap(60, 0.3) == 27.0


def test_paired_mcnemar_and_wilson():
    def row(task, p, r, valid=True):
        return {"instance_id": task, "pass": p, "reward": r, "valid": str(valid)}
    a = [row("t1", 1, 1), row("t2", 1, 1), row("t3", 1, 0), row("t4", 1, 1, valid=False)]
    b = [row("t1", 1, 0), row("t2", 1, 1), row("t3", 1, 1), row("t4", 1, 1)]
    pairs, only_a, only_b, p = explore_select.paired(a, b)
    assert (pairs, only_a, only_b) == (3, 1, 1) and p == 1.0
    lo, hi = explore_select.wilson(42, 60)
    assert 57 < lo < 58 and 80 < hi < 81  # the baseline table's 70% (57–80)


# ------------------------------------------------------------------------------------------- end to end
def baseline_csv(path: Path) -> Path:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(explore_select.CSV_COLUMNS)
        for p in (1, 2):
            for task, reward in zip(SMALL_TASKS, (1.0, 0.0)):
                w.writerow([task, reward, True, "manager_done", "", 0.05, 2, 100, 4, 0.1, "Forum base-1", p, 0, "j",
                            "hard", "a/b", "go"])
    return path


def select(tree: Path, *extra: str) -> int:  # noqa: F811
    return explore_select.main(["--run", str(run_dir(tree)), "--validation", str(SMALL), "--test", str(SMALL),
                                "--baselines", str(tree.parent / "baseline.csv"), *extra])


def test_select_and_test_end_to_end(tree, tmp_path, use, capsys, monkeypatch):  # noqa: F811
    """Two accepted children tie on EVOLVE; c001 fails VALIDATION, so c002 wins (not the older id). Every pass is its
    own one-attempt call, all passes of a stage in one window; the winner and the base run once on TEST; trials get
    the baselines' per-trial cap; spend is charged to the run; finalists.json, test_trials.csv (prompt-evolved,
    prompt-base) and the report sit in <run>/finalists/; run again it calls nothing; other flags are refused."""
    from loop.fake.backend import FakeBackend
    windows = []
    original = FakeBackend.evaluate_window

    def spy(self, requests, on_progress=None):
        import os
        windows.append([(str(r.out).split("/finalists/")[-1], r.attempts, r.bucket, os.environ.get("BUDGET_USD"))
                        for r in requests])
        return original(self, requests, on_progress)
    monkeypatch.setattr(FakeBackend, "evaluate_window", spy)
    monkeypatch.delenv("BUDGET_USD", raising=False)
    fails = {"outcomes": {"*": "0"}}
    use(write_scenario(tmp_path, calls={"finalists/validation/c001/pass-1": fails,
                                        "finalists/validation/c001/pass-2": fails}))
    assert explore.main(["start", *start_args(tree, "--rounds", "2", "--no-canary", "--full-attempts", "2")]) == 0
    run = run_dir(tree)
    assert sorted(read_json(run / "state.json")["flagged"]) == ["c000", "c001", "c002"]
    baseline_csv(tree.parent / "baseline.csv")
    capsys.readouterr()
    assert select(tree, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "finalists: c001 (20), c002 (20)" in out and "2 x 2 passes x 2 tasks = 8 trials" in out
    assert "4 one-attempt calls in the VALIDATION window" in out and "per-trial cap $3" in out
    assert not (run / "finalists").exists()
    windows.clear()

    assert select(tree) == 0
    rounds_windows = [w for w in windows if w[0][2] in ("validation", "test")]
    assert [sorted(x[0] for x in w) for w in rounds_windows] == [
        ["validation/c001/pass-1", "validation/c001/pass-2", "validation/c002/pass-1", "validation/c002/pass-2"],
        ["test/base/pass-1", "test/base/pass-2", "test/winner/pass-1", "test/winner/pass-2"]]
    assert all(x[1] == 1 and x[3] == "3" for w in rounds_windows for x in w)
    record = read_json(run / "finalists" / "finalists.json")
    assert record["arm"] == "prompt" and record["usd_per_trial"] == 3.0
    assert record["finalists"] == ["c001", "c002"] and record["winner"] == "c002"
    scores = record["validation"]["scores"]
    assert scores["c001"]["score"] == 0 and scores["c002"]["score"] == 2 and scores["c002"]["pass_rate"] == 1.0
    assert record["test"]["completed_at"] and record["test"]["base_arm"] is True
    assert record["test"]["arms"]["winner"]["condition"] == "prompt-evolved"
    assert record["test"]["arms"]["base"]["condition"] == "prompt-base"
    winner = read_json(run / "finalists" / "test" / "winner" / "pass-1" / "results.json")
    base = read_json(run / "finalists" / "test" / "base" / "pass-2" / "results.json")
    assert winner["version_sha256"] != base["version_sha256"]
    assert winner["mode"] == base["mode"] == "lead" and len(winner["attempts"]) == 1
    buckets = read_json(run / "spend.json")["by_bucket"]
    assert "validation" in buckets and "test" in buckets
    report = (run / "finalists" / "report.md").read_text()
    assert "prompt-evolved" in report and "prompt-base" in report and "Forum base-1" in report
    assert "selection data, not a result" in report
    rows = list(csv.DictReader(open(run / "finalists" / "test_trials.csv")))
    assert list(rows[0]) == list(explore_select.CSV_COLUMNS)
    assert len(rows) == 8 and {r["cls"] for r in rows} == {"hard"}
    assert {(r["condition"], r["pass"]) for r in rows} == {("prompt-evolved", "1"), ("prompt-evolved", "2"),
                                                          ("prompt-base", "1"), ("prompt-base", "2")}

    calls = (run / "host" / "fingerprints.jsonl").read_text().count("\n")
    assert select(tree) == 0
    assert (run / "host" / "fingerprints.jsonl").read_text().count("\n") == calls, "a finished selection calls nothing"
    capsys.readouterr()
    assert select(tree, "--test-passes", "3") == 2
    assert "fixed once started" in capsys.readouterr().err
    assert select(tree, "--report") == 0


def test_no_base_arm_and_nothing_accepted(tree, tmp_path, use, capsys):  # noqa: F811
    use(write_scenario(tmp_path, child_fails=tuple(TASKS)))
    assert explore.main(["start", *start_args(tree, "--rounds", "1", "--no-canary", "--full-attempts", "2")]) == 0
    run = run_dir(tree)
    assert read_json(run / "state.json")["flagged"] == ["c000"]
    baseline_csv(tree.parent / "baseline.csv")
    capsys.readouterr()
    assert select(tree, "--no-base-arm") == 0
    assert "no accepted version" in capsys.readouterr().out
    assert not (run / "finalists" / "validation").exists()


def test_refuses_a_run_whose_base_has_not_finished(tree, tmp_path, use, capsys):  # noqa: F811
    use(write_scenario(tmp_path))
    assert explore.main(["start", *start_args(tree, "--rounds", "0")]) == 0
    (run_dir(tree) / "task_classes.json").rename(run_dir(tree) / "task_classes.moved")
    capsys.readouterr()
    assert select(tree) == 2
    assert "base pass has not finished" in capsys.readouterr().err


def test_trial_extras_read_calls_agents_and_sandbox_hours(tmp_path):
    trial = tmp_path / "jobs" / "attempt-1" / "task__x"
    (trial / "agent" / "decorum").mkdir(parents=True)
    (trial / "agent" / "decorum" / "summary.json").write_text(json.dumps({"llm_calls": 29, "agents": 5}))
    (trial / "prime.json").write_text(json.dumps({"sandboxes": {"agent": {"seconds": 71.1},
                                                                "verifier": {"seconds": 31.9}}}))
    got = explore_select.trial_extras(tmp_path, "jobs/attempt-1/task__x/agent/decorum")
    assert got["calls"] == 29 and got["agents"] == 5 and abs(got["sandbox_h"] - 103.0 / 3600) < 1e-9
    (trial / "prime.json").unlink()
    assert explore_select.trial_extras(tmp_path, str(trial))["sandbox_h"] == ""  # a local trial: no prime.json


def test_supervisor_then_finalists(tree, tmp_path, use, capsys):  # noqa: F811
    """`evolve-supervise.sh --then-finalists`: when the rounds end normally, select-and-test runs on the run with its
    defaults (the tree's validation-20 and test-30 files) and the supervisor log records it."""
    from loop import supervise

    splits = tree / "decorum" / "evolver" / "splits"
    splits.mkdir(parents=True, exist_ok=True)
    for name in ("validation-20.json", "test-30.json"):
        (splits / name).write_bytes(SMALL.read_bytes())
    use(write_scenario(tmp_path))
    assert explore.main(["start", *start_args(tree, "--rounds", "0", "--no-canary", "--full-attempts", "2")]) == 0
    run = run_dir(tree)
    assert supervise.main(["--run", str(run), "--rounds", "1", "--full-attempts", "2", "--then-finalists"]) == 0
    record = read_json(run / "finalists" / "finalists.json")
    assert record["finalists"] == ["c001"] and record["winner"] == "c001" and record["test"]["completed_at"]
    log = (run / "host" / "explore" / "supervisor.log").read_text()
    assert "finalists start" in log and "finalists done: exit 0" in log
    assert (run / "finalists" / "test_trials.csv").is_file()
