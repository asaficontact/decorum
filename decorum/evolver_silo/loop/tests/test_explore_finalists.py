"""`select-and-test.sh` (`loop/explore_finalists.py`, ported from the rules arm, PR #56): the finalists of a
Silo-Bench explore run (docs/PRDs/status/handover/finalists-protocol.md): the top 3 accepted versions by EVOLVE score
on VALIDATION (2 passes each, all 6 one-pass calls in one window), the best validation pass rate wins (ties: EVOLVE
score, then the earlier round), the winner and the unevolved base c000 (`silo-base`) once on TEST (4 one-pass calls
in one window) under the run's own launch settings (its `trials` block; a team run has no per-trial money cap);
outputs under `<run>/finalists/`, never in the archive. The splits default to the one `validation-*.json` and the
one `test-*.json` under `decorum/evolver_silo/splits/`.

Free: explore runs on the fake backend and the fake proposer (fixture-20, the helpers of `test_explore.py` and
`test_explore_scoring.py`), with the held-out fixture datasets as VALIDATION and TEST splits. A kill runs in a
subprocess (a fault point SIGKILLs the host). No real model, no Docker, no model server.
"""

from __future__ import annotations

import csv
import fcntl
import json
import shutil
import subprocess
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

import pytest

from conftest import LOOP_FIXTURES
from loop import evolve, explore, supervise
from loop import explore_finalists as ef
from loop import proposer as proposer_lib
from loop.archive import Archive, read_json
from loop.backend import EvaluateShBackend
from loop.fake.backend import FakeBackend
from test_explore import env, run_dir, start_args, state, tree  # noqa: F401  (tree: a fixture)
from test_explore_scoring import ALPHA, BETA, audit_ok, use, write_scenario  # noqa: F401  (use: a fixture)

VALIDATION = LOOP_FIXTURES / "datasets" / "heldout-validation.json"
TEST = LOOP_FIXTURES / "datasets" / "heldout-test.json"
V_TASKS = read_json(VALIDATION)["tasks"]
T_TASKS = read_json(TEST)["tasks"]
FINALISTS_PY = Path(ef.__file__)
# the launcher settings of a fake explore run's `trials` block, as every launch line shows them
LAUNCH = {"AUTHORITY_MODEL": "local/fake-team", "WORKER_MODEL": "local/fake-team", "AUTHORITY_THINKING": "on",
          "WORKER_THINKING": "on"}
LAUNCH_LINE = " ".join(f"{k}={v}" for k, v in LAUNCH.items()) + " "
PHASE1_COLUMNS = ("instance_id,reward,valid,end,infra,cost,dur_min,calls,agents,sandbox_h,condition,pass,order,job,"
                  "cls,repo,language")


# ------------------------------------------------------------------------------------------------- helpers
def splits(tree: Path) -> None:  # noqa: F811
    """The held-out fixtures as the tree's VALIDATION and TEST split files (the defaults of the step)."""
    folder = tree / "decorum" / "evolver_silo" / "splits"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy(VALIDATION, folder / "validation-20.json")
    shutil.copy(TEST, folder / "test-30.json")


def validation_knobs(rates: dict[str, tuple[str, str]]) -> dict:
    """Scenario call knobs: per candidate the outcome pattern of each validation pass ("1" pass, "0" fail per task,
    the last character repeating over the 3 tasks)."""
    calls = {}
    for cid, (p1, p2) in rates.items():
        calls[f"finalists/validation/{cid}/pass-1"] = {"outcomes": {t: p1[i] if i < len(p1) else p1[-1]
                                                                    for i, t in enumerate(V_TASKS)}}
        calls[f"finalists/validation/{cid}/pass-2"] = {"outcomes": {t: p2[i] if i < len(p2) else p2[-1]
                                                                    for i, t in enumerate(V_TASKS)}}
    return calls


def explore_run(tree: Path, tmp_path: Path, use, rounds: int = 3, **scenario) -> Path:  # noqa: F811
    use(write_scenario(tmp_path, **scenario))
    assert explore.main(["start", *start_args(tree, "--rounds", str(rounds), "--no-canary")]) == 0
    splits(tree)
    return run_dir(tree)


def flagged(run: Path) -> list[str]:
    return sorted(m["id"] for m in Archive(run).all() if m["status"] == "flagged" and m["id"] != "c000")


def fin(run: Path) -> dict:
    return read_json(run / "finalists" / "finalists.json")


@pytest.fixture
def no_credit_calls(monkeypatch):
    seen = []

    def check(cfg, env_file):
        seen.append(cfg)
        from loop import credits
        return credits.Result()
    monkeypatch.setattr(explore, "CREDIT_CHECK", check)
    return seen


# ------------------------------------------------------------------------------------------------ pure rules
def v(cid: str, rnd: int, score) -> dict:
    return {"id": cid, "round": rnd, "score": Fraction(score), "version_name": f"v{cid[1:]}-x"}


def test_picks_are_the_top_three_by_evolve_score_with_the_tie_rule():
    versions = [v("c001", 1, 15), v("c002", 2, 17), v("c003", 3, 15), v("c004", 4, Fraction(33, 2)),
                v("c005", 5, 15), v("c000", 0, 20)]
    # c000 never; c002 17, c004 16.5, then the tie at 15 goes to the earlier round (c001 before c003 and c005)
    assert [p["id"] for p in ef.pick_finalists(versions)] == ["c002", "c004", "c001"]
    assert [p["id"] for p in ef.pick_finalists([v("c007", 7, 12), v("c003", 3, 12)])] == ["c003", "c007"]  # fewer
    assert ef.pick_finalists([v("c000", 0, 20)]) == [] and ef.pick_finalists([]) == []  # none


def test_the_winner_is_the_best_validation_pass_rate_then_evolve_score_then_round():
    picks = [v("c002", 2, 17), v("c004", 4, 16), v("c001", 1, 16)]
    val = {"c002": {"pass_rate": 0.5}, "c004": {"pass_rate": 0.75}, "c001": {"pass_rate": 0.75}}
    winner, why, tied = ef.choose_winner(picks, val)
    assert winner["id"] == "c001" and tied == ["c004"] and "tied with c004" in why  # same rate and score: lower id
    val["c004"]["pass_rate"] = 0.8
    assert ef.choose_winner(picks, val)[0]["id"] == "c004"
    tie = {"c002": {"pass_rate": 0.75}, "c004": {"pass_rate": 0.75}, "c001": {"pass_rate": 0.75}}
    assert ef.choose_winner(picks, tie)[0]["id"] == "c002"  # the higher EVOLVE score
    assert ef.choose_winner(picks, {"c002": {"pass_rate": None}})[0] is None
    # passes over valid graded trials, both passes: an infra trial is not in the denominator
    trial = lambda o, val="valid", r=1: {"outcome": o, "validity": val, "reward": r}  # noqa: E731
    res = lambda *ts: {"attempts": [{"trials": list(ts)}]}  # noqa: E731
    t = ef.tally([res(trial("passed"), trial("failed", r=0)),
                  res(trial("passed"), trial("infra_error", "infra_invalid", None))])
    assert (t["passed"], t["valid"], t["trials"], t["pass_rate"]) == (2, 3, 4, 2 / 3)
    assert [(p["passed"], p["valid"], p["trials"]) for p in t["per_pass"]] == [(1, 2, 2), (1, 1, 2)]


# --------------------------------------------------------------------------------------------- end to end
def test_validation_window_winner_test_window_csv_and_audit(tree, tmp_path, use, monkeypatch, capsys,  # noqa: F811
                                                             no_credit_calls):
    run = explore_run(tree, tmp_path, use, rounds=3)
    picks = flagged(run)
    assert len(picks) >= 2, picks
    rates = {c: ("0", "0") for c in picks}
    rates[picks[-1]] = ("1", "10")  # the last accepted version: 3 + 1 of 6 on VALIDATION ("10": 1, 0, 0)
    use(write_scenario(tmp_path, "fin.yaml", calls=validation_knobs(rates)))
    spend_before = (run / "spend.json").read_text()
    archive_before = sorted(str(p.relative_to(run)) for p in (run / "candidates").rglob("*"))
    windows, live, peak, lock = [], [0], [0], threading.Lock()
    original_window, original_one = FakeBackend.evaluate_window, FakeBackend._evaluate

    def spy_window(self, requests, on_progress=None):
        windows.append([(r.bucket, r.candidate, r.out.name, r.attempts, r.concurrency) for r in requests])
        return original_window(self, requests, on_progress=on_progress)

    def spy_one(self, req, on_progress=None):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.3)  # long enough for the calls of one window to overlap if they run together
        try:
            return original_one(self, req, on_progress)
        finally:
            with lock:
                live[0] -= 1
    monkeypatch.setattr(FakeBackend, "evaluate_window", spy_window)
    monkeypatch.setattr(FakeBackend, "_evaluate", spy_one)
    credit_before = len(no_credit_calls)
    assert ef.main(["--run", str(run)]) == 0
    out = capsys.readouterr().out
    d = fin(run)
    top = [p["id"] for p in d["picks"]]
    assert len(top) == min(3, len(picks))
    # VALIDATION: one window of top x 2 one-pass calls, each with every task at once, overlapping in time
    assert windows[0] == [("validation", c, f"pass-{n}", 1, len(V_TASKS)) for c in top for n in (1, 2)]
    assert peak[0] >= len(windows[0])
    winner = picks[-1] if picks[-1] in top else top[0]
    assert d["winner"]["id"] == winner and d["validation"][winner]["pass_rate"] == (4 / 6 if winner == picks[-1]
                                                                                   else 0.0)
    # TEST: one window of 4 one-pass calls: the winner and the unevolved base c000
    assert windows[1] == [("test", c, f"pass-{n}", 1, len(T_TASKS)) for c in (winner, "c000") for n in (1, 2)]
    assert len(windows) == 2
    # the run's own trial settings on every launch line (the fake ignores the environment; the line shows it), and
    # nothing laid over them: a team run has no per-trial money cap
    assert out.count(f"finalists validation: {LAUNCH_LINE}") == 2 * len(top)
    assert out.count(f"finalists test: {LAUNCH_LINE}") == 4 and "BUDGET_USD" not in out
    assert d["settings"]["launch_env"] == LAUNCH == proposer_lib.trial_env(Archive(run).config()["trials"])
    assert d["settings"]["per_trial_usd"] is None and (d["arm"], d["condition"]) == ("silo", "silo-evolved")
    # outputs
    rows = list(csv.reader((run / "finalists" / "test_trials.csv").read_text().splitlines()))
    assert ",".join(rows[0]) == PHASE1_COLUMNS
    body = [dict(zip(rows[0], r)) for r in rows[1:]]
    assert len(body) == 4 * len(T_TASKS) and {r["condition"] for r in body} == {"silo-evolved", "silo-base"}
    assert sorted(r["condition"] for r in body) == ["silo-base"] * 2 * len(T_TASKS) + ["silo-evolved"] * 2 * len(T_TASKS)
    assert sorted({r["pass"] for r in body}) == ["1", "2"] and {r["instance_id"] for r in body} == set(T_TASKS)
    meta = read_json(TEST)["task_meta"]
    assert all(r["repo"] == meta[r["instance_id"]]["repo"] and r["language"] == meta[r["instance_id"]]["language"]
               for r in body)
    assert all(r["valid"] in ("True", "False") and r["order"] == "0" for r in body)
    assert all(r["reward"] in ("0.0", "1.0") for r in body)
    assert {r["job"] for r in body} == {f"silo-evolved-{winner}-p1", f"silo-evolved-{winner}-p2",
                                        "silo-base-c000-p1", "silo-base-c000-p2"}
    s = d["test"]["summary"]
    assert s["trials"] == 2 * len(T_TASKS) and s["valid"] == 2 * len(T_TASKS) and s["condition"] == "silo-evolved"
    b = d["test"]["base"]["summary"]
    assert d["test"]["base"]["candidate"] == "c000" and b["condition"] == "silo-base" and b["trials"] == 2 * len(T_TASKS)
    assert set(s) >= {"solve_rate", "lo", "hi", "per_pass", "pass_at_2", "usd_per_trial", "cost_usd"}
    assert d["stage"] == "done" and d["result"] == "winner"
    assert d["outputs"]["test_jobs"] == [f"finalists/test/{c}/pass-{n}" for c in (winner, "c000") for n in (1, 2)]
    for job in d["outputs"]["test_jobs"]:
        assert read_json(run / job / "results.json")["complete"]
    md = (run / "finalists" / "finalists.md").read_text()
    assert f"**Winner: {winner}" in md and "## TEST" in md and "silo-evolved" in md and "silo-base" in md
    # the credit check ran before each paid stage, on the trial models only
    mine = no_credit_calls[credit_before:]
    assert len(mine) == 2 and all(c["proposer"]["kind"] == "fake" for c in mine)
    # never in the archive: no attempt, no file under candidates/, the run's ledger untouched; the audit passes
    assert sorted(str(p.relative_to(run)) for p in (run / "candidates").rglob("*")) == archive_before
    assert all(a["stage"] not in ("validation", "test") for c in ["c000", *picks] for a in Archive(run).attempts(c))
    assert (run / "spend.json").read_text() == spend_before
    assert d["spend"]["total_usd"] == round(sum(e["usd"] for e in d["spend"]["entries"]), 4)
    assert len(d["spend"]["entries"]) == 2 * len(top) + 4
    audit_ok(run, capsys)
    # again after it finished: the result is printed, nothing runs
    monkeypatch.setattr(FakeBackend, "evaluate_window", lambda *a, **k: pytest.fail("nothing runs again"))
    assert ef.main(["--run", str(run)]) == 0
    assert f"**Winner: {winner}" in capsys.readouterr().out


def test_the_audit_fails_when_the_finalists_ledger_is_wrong(tree, tmp_path, use, capsys, no_credit_calls):  # noqa: F811
    run = explore_run(tree, tmp_path, use, rounds=1)
    assert ef.main(["--run", str(run)]) == 0
    data = fin(run)
    data["spend"]["entries"].pop()
    (run / "finalists" / "finalists.json").write_text(json.dumps(data))
    capsys.readouterr()
    assert evolve.main(["audit", "--run", str(run)]) == 1
    assert "has no entry in finalists.json" in capsys.readouterr().out


def test_no_accepted_version_means_no_winner_and_the_base_still_runs_on_test(tree, tmp_path, use, monkeypatch,  # noqa: F811
                                                                             capsys, no_credit_calls):
    """No accepted version: no winner, no VALIDATION; TEST still runs the unevolved base c000 (`silo-base`, 2
    one-pass calls in one window): the base arm of the comparison has no TEST result from anywhere else."""
    run = explore_run(tree, tmp_path, use, rounds=1, child_fails=(ALPHA, BETA))
    assert flagged(run) == []
    windows = []
    original = FakeBackend.evaluate_window

    def spy(self, requests, on_progress=None):
        windows.append([(r.bucket, r.candidate, r.out.name) for r in requests])
        return original(self, requests, on_progress=on_progress)
    monkeypatch.setattr(FakeBackend, "evaluate_window", spy)
    assert ef.main(["--run", str(run)]) == 0
    d = fin(run)
    assert d["picks"] == [] and d["winner"] is None and d["result"] == "no_winner" and d["stage"] == "done"
    assert windows == [[("test", "c000", "pass-1"), ("test", "c000", "pass-2")]]
    assert not (run / "finalists" / "validation").exists()
    rows = list(csv.DictReader(open(run / "finalists" / "test_trials.csv")))
    assert len(rows) == 2 * len(T_TASKS) and {r["condition"] for r in rows} == {"silo-base"}
    assert d["test"]["summary"] is None and d["test"]["base"]["summary"]["condition"] == "silo-base"
    md = (run / "finalists" / "finalists.md").read_text()
    assert "no accepted (flagged) version" in md and "silo-base" in md
    audit_ok(run, capsys)


def test_the_test_calls_carry_the_runs_own_launch_settings(tree, tmp_path, use, monkeypatch):  # noqa: F811
    """On a real backend (a team on a model server) the evaluate.sh calls run with the run's `trials` block in
    their environment, the settings the rounds ran under, and nothing laid over them."""
    from loop import backend as backend_mod
    run = explore_run(tree, tmp_path, use, rounds=1)
    args = ef.parser().parse_args(["--run", str(run)])
    step = ef.Step(run, args)
    trials = {"manager_model": "local/qwen-team", "worker_model": "local/qwen-team", "manager_thinking": "off",
              "worker_thinking": "off", "api_base": "http://127.0.0.1:8101/v1", "max_rounds": 6, "temperature": 0.7,
              "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    step.cfg = {**step.cfg, "backend": "local", "trials": trials,
                "eval": {**step.cfg["eval"], "lock_path": str(tmp_path / "host.lock")}}
    launched = []

    def fake_group(command, *, env=None, **kw):
        launched.append((command, env))
        return 0, False
    monkeypatch.setattr(backend_mod, "run_process_group", fake_group)
    backend = step.backend(2 * len(T_TASKS))
    assert isinstance(backend, EvaluateShBackend)
    assert ef.LAUNCH_OVERRIDES == {} and ef.PER_TRIAL_USD is None
    assert step.launch_env() == proposer_lib.trial_env(trials) and "BUDGET_USD" not in step.launch_env()
    reqs = [step.request("test", "c001", n, 9.0) for n in (1, 2)]
    backend.evaluate_window(reqs)
    assert len(launched) == 2
    for (command, environ), n in zip(launched, (1, 2)):
        assert environ["AUTHORITY_MODEL"] == environ["WORKER_MODEL"] == "local/qwen-team"
        assert environ["AUTHORITY_THINKING"] == environ["WORKER_THINKING"] == "off"
        assert environ["SILO_API_BASE"] == "http://127.0.0.1:8101/v1"
        assert (environ["SILO_MAX_ROUNDS"], environ["SILO_TEMPERATURE"]) == ("6", "0.7")
        assert json.loads(environ["SILO_EXTRA_BODY"]) == trials["extra_body"]
        line = " ".join(command)
        assert command[0].endswith("decorum/evolver_silo/evaluate.sh")
        assert command[2].endswith("decorum/evolver_silo/splits/test-30.json")
        assert "--backend local" in line and "--attempts 1" in line and f"--concurrency {len(T_TASKS)}" in line
        assert "--mode silo" in line and "--rule-mode all=enforce" in line and "--tasks" not in line
        assert "--max-cost-usd 9.0000" in line
        assert line.endswith(f"finalists/test/c001/pass-{n} --attempts 1 --concurrency {len(T_TASKS)}")
    assert step.command_line(backend, reqs[0]).startswith("AUTHORITY_MODEL=local/qwen-team ")
    assert "SILO_API_BASE=http://127.0.0.1:8101/v1 " in step.command_line(backend, reqs[0])
    assert not (run / "host" / "fingerprints.jsonl").read_text().count("finalists/")  # the run's prints untouched


def test_dry_run_spends_nothing(tree, tmp_path, use, monkeypatch, capsys):  # noqa: F811
    run = explore_run(tree, tmp_path, use, rounds=2)
    monkeypatch.setattr(FakeBackend, "evaluate_window", lambda *a, **k: pytest.fail("a dry run launches nothing"))
    monkeypatch.setattr(explore, "CREDIT_CHECK", lambda *a: pytest.fail("a dry run makes no request"))
    capsys.readouterr()
    assert ef.main(["--run", str(run), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert not (run / "finalists").exists()
    top = [p["id"] for p in ef.pick_finalists(ef.Step(run, ef.parser().parse_args(["--run", str(run)])).accepted())]
    for cid in top:
        assert f". {cid} " in out and "EVOLVE score" in out
        assert f"finalists/validation/{cid}/pass-1 --attempts 1" in out
    for cid in (top[0], "c000"):
        assert f"finalists/test/{cid}/pass-2 --attempts 1" in out
    assert out.count(LAUNCH_LINE) == 2 * len(top) + 4 and "BUDGET_USD" not in out
    assert out.count("--mode silo --rule-mode all=enforce") == 2 * len(top) + 4
    assert f"{2 * len(top)} one-pass calls in one window" in out


def test_a_kill_mid_validation_resumes_where_it_stopped(tree, tmp_path, use, capsys):  # noqa: F811
    run = explore_run(tree, tmp_path, use, rounds=1)
    cid = flagged(run)[0]
    kill = write_scenario(tmp_path, "kill.yaml", kill_host_at=f"trial:finalists/validation/{cid}/pass-1:2")
    scen = write_scenario(tmp_path, "ok.yaml")

    def proc(scenario: Path) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(FINALISTS_PY), "--run", str(run), "--skip-credit-check"],
                              capture_output=True, text=True, env=env(scenario), timeout=600)
    killed = proc(kill)
    assert killed.returncode == -9, (killed.returncode, killed.stderr)
    assert fin(run)["stage"] == "validation"
    partial = read_json(run / "finalists" / "validation" / cid / "pass-1" / "results.json")
    assert not partial["complete"]
    done = proc(scen)
    assert done.returncode == 0, done.stderr
    d = fin(run)
    assert d["stage"] == "done" and d["winner"]["id"] == cid
    jobs = sorted(p.name for p in (run / "finalists" / "validation" / cid / "pass-1" / "jobs").iterdir())
    assert jobs == ["attempt-1", "attempt-1-resume-1"]  # resumed with --resume, not started over
    for n in (1, 2):
        res = read_json(run / "finalists" / "validation" / cid / f"pass-{n}" / "results.json")
        assert res["complete"] and sorted(t["task"] for t in res["attempts"][0]["trials"]) == sorted(V_TASKS)
    assert d["validation"][cid]["trials"] == 2 * len(V_TASKS)
    audit_ok(run, capsys)


def test_refused_while_the_run_lock_is_held_or_a_round_is_in_progress(tree, tmp_path, use, monkeypatch,  # noqa: F811
                                                                      capsys):
    run = explore_run(tree, tmp_path, use, rounds=1)
    monkeypatch.setattr(FakeBackend, "evaluate_window", lambda *a, **k: pytest.fail("refused: nothing runs"))
    with open(run / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert ef.main(["--run", str(run)]) == evolve.ENV
        assert ef.main(["--run", str(run), "--dry-run"]) == 0  # read only: allowed, with a note
        fcntl.flock(handle, fcntl.LOCK_UN)
    assert "holds the run lock" in capsys.readouterr().err
    Archive(run).update_state(current="c009")
    assert ef.main(["--run", str(run)]) == evolve.ENV
    assert "is in progress" in capsys.readouterr().err
    assert not (run / "finalists").exists()


def test_the_budget_stops_before_a_stage_it_cannot_cover(tree, tmp_path, use, monkeypatch, capsys,  # noqa: F811
                                                         no_credit_calls):
    run = explore_run(tree, tmp_path, use, rounds=1)
    monkeypatch.setattr(FakeBackend, "evaluate_window", lambda *a, **k: pytest.fail("not admitted: nothing runs"))
    # one pick: 2 calls x 3 validation tasks at the run's assumed trial cost
    reserve = 2 * len(V_TASKS) * explore.DEFAULT_TRIAL_COST_USD
    assert ef.main(["--run", str(run), "--budget-usd", str(reserve / 2)]) == ef.CAP
    err = capsys.readouterr().err
    assert "--budget-usd" in err and f"the 2 call(s)' {2 * len(V_TASKS)} trials" in err
    assert fin(run)["stage"] == "validation" and fin(run)["budget"]["usd"] == reserve / 2


def test_the_splits_default_to_the_one_file_of_each_pattern(tree, tmp_path, use, monkeypatch, capsys):  # noqa: F811
    """VALIDATION is the one `validation-*.json` and TEST the one `test-*.json` under the arm's `splits/` (whatever
    their sizes are called); none or more than one is refused before anything runs, and a flag names another."""
    run = explore_run(tree, tmp_path, use, rounds=1)
    monkeypatch.setattr(FakeBackend, "evaluate_window", lambda *a, **k: pytest.fail("refused: nothing runs"))
    folder = tree / "decorum" / "evolver_silo" / "splits"
    args = ef.parser().parse_args(["--run", str(run)])
    step = ef.Step(run, args)
    assert step.datasets["validation"].path == folder / "validation-20.json" and \
        step.datasets["test"].path == folder / "test-30.json"
    assert (list(step.datasets["validation"].tasks), list(step.datasets["test"].tasks)) == (V_TASKS, T_TASKS)
    (folder / "validation-20.json").rename(folder / "validation-7.json")  # any size in the name
    assert ef.Step(run, args).datasets["validation"].path == folder / "validation-7.json"
    shutil.copy(VALIDATION, folder / "validation-9.json")
    assert ef.main(["--run", str(run)]) == evolve.ENV
    err = capsys.readouterr().err
    assert "2 files match" in err and "validation-*.json" in err and "--validation-dataset" in err
    named = ef.Step(run, ef.parser().parse_args(["--run", str(run), "--validation-dataset",
                                                 str(folder / "validation-9.json")]))
    assert named.datasets["validation"].path == folder / "validation-9.json"
    (folder / "validation-9.json").unlink()
    (folder / "test-30.json").unlink()
    assert ef.main(["--run", str(run), "--dry-run"]) == evolve.ENV
    err = capsys.readouterr().err
    assert "0 files match" in err and "test-*.json" in err
    assert ef.main(["--run", str(run), "--test-dataset", str(tmp_path / "absent.json")]) == evolve.ENV
    assert "absent.json is missing" in capsys.readouterr().err
    elsewhere = tmp_path / "held-out.json"
    shutil.copy(TEST, elsewhere)
    assert ef.Step(run, ef.parser().parse_args(["--run", str(run), "--test-dataset", str(elsewhere)])) \
        .datasets["test"].tasks == tuple(T_TASKS)
    assert not (run / "finalists").exists()


def test_a_main_run_is_refused(tree, tmp_path, use, capsys):  # noqa: F811
    run = explore_run(tree, tmp_path, use, rounds=0)
    import yaml
    cfg = yaml.safe_load((run / "config.yaml").read_text())
    cfg["run"]["kind"] = "main"
    (run / "config.yaml").chmod(0o644)
    (run / "config.yaml").write_text(yaml.safe_dump(cfg))
    assert ef.main(["--run", str(run)]) == evolve.ENV
    assert "evolve.py finalists" in capsys.readouterr().err


# --------------------------------------------------------------------------------------------- supervisor
def supervised(tree: Path, tmp_path: Path, use) -> Path:  # noqa: F811
    use(write_scenario(tmp_path))
    assert explore.main(["start", *start_args(tree, "--rounds", "0", "--no-canary")]) == 0
    splits(tree)
    return run_dir(tree)


def log_lines(run: Path) -> list[str]:
    return (run / "host" / "explore" / "supervisor.log").read_text().splitlines()


def test_the_supervisor_runs_the_finalists_after_the_rounds_end(tree, tmp_path, use, monkeypatch,  # noqa: F811
                                                                capsys):
    run = supervised(tree, tmp_path, use)
    seen = []
    monkeypatch.setattr(supervise, "run_finalists", lambda argv: seen.append(argv) or ef.main(argv))
    assert supervise.main(["--run", str(run), "--rounds", "2", "--skip-credit-check", "--then-finalists"]) == 0
    assert seen == [["--run", str(run), "--skip-credit-check"]]
    assert fin(run)["stage"] == "done"
    lines = log_lines(run)
    assert " done: 2 round(s) ended" in lines[-3]
    assert " finalists: select-and-test.sh --run " in lines[-2] and " finalists: done (exit 0)" in lines[-1]
    audit_ok(run, capsys)


def test_the_supervisor_runs_the_finalists_after_the_rejections_stop(tree, tmp_path, use, monkeypatch):  # noqa: F811
    use(write_scenario(tmp_path, child_fails=(ALPHA, BETA)))
    assert explore.main(["start", *start_args(tree, "--rounds", "0", "--no-canary")]) == 0
    run = run_dir(tree)
    seen = []
    monkeypatch.setattr(supervise, "run_finalists", lambda argv: seen.append(argv) or 0)
    assert supervise.main(["--run", str(run), "--rounds", "5", "--stop-after-rejections", "1",
                           "--then-finalists"]) == 0
    assert seen == [["--run", str(run)]]


@pytest.mark.parametrize("code", [evolve.CAP, evolve.ENV, evolve.HOLD, evolve.CRASH])
def test_the_supervisor_runs_no_finalists_after_a_budget_stop_refusal_hold_or_crashes(tree, tmp_path, use,  # noqa: F811
                                                                                       monkeypatch, code):
    run = supervised(tree, tmp_path, use)
    monkeypatch.setattr(supervise, "run_continue", lambda argv: code)
    monkeypatch.setattr(supervise, "run_finalists", lambda argv: pytest.fail("no finalists after this stop"))
    if code == evolve.HOLD:
        Archive(run).update_state(hold={"reason": "model_changed", "at": "2026-12-02T00:00:00Z", "detail": "x"})
    result = supervise.main(["--run", str(run), "--rounds", "1", "--max-resumes", "0", "--then-finalists"])
    assert result == code
    assert " finalists: not started" in log_lines(run)[-1]
    assert not (run / "finalists").exists()


def test_the_finalists_failing_is_the_supervisors_exit(tree, tmp_path, use, monkeypatch):  # noqa: F811
    run = supervised(tree, tmp_path, use)
    monkeypatch.setattr(supervise, "run_finalists", lambda argv: 3)
    assert supervise.main(["--run", str(run), "--rounds", "1", "--then-finalists"]) == 3
    assert " finalists: stopped with exit 3" in log_lines(run)[-1]
    monkeypatch.setattr(supervise, "run_finalists", lambda argv: pytest.fail("not without --then-finalists"))
    assert supervise.main(["--run", str(run), "--rounds", "1"]) == 0


def test_the_script_runs_its_help(tmp_path):
    from test_explore import script_env
    done = subprocess.run([str(explore.EVOLVER / "select-and-test.sh"), "--help"], capture_output=True, text=True,
                          env=script_env(tmp_path), timeout=120)
    assert done.returncode == 0, done.stderr
    for word in ("--run", "--dry-run", "--skip-credit-check", "--parallel", "--budget-usd", "--validation-dataset",
                 "--test-dataset", "decorum/evolver_silo/splits/validation-*.json",
                 "decorum/evolver_silo/splits/test-*.json"):
        assert word in done.stdout, word
    assert "BUDGET_USD=" not in done.stdout  # no per-trial money cap is laid over a team run
    text = (explore.EVOLVER / "select-and-test.sh").read_text()
    assert "PRIME" not in text and "run_loop explore_finalists.py" in text
    assert "--then-finalists" in (explore.EVOLVER / "evolve-supervise.sh").read_text()
