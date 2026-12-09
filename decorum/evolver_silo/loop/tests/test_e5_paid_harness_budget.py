"""The paid harness (loop/tests/paid/run.py) without spending: the cap across a test's calls, the lock flag, the
archive check of Q-E6-3 and --recheck. No real trial: the out folders come from the stub launcher (fixtures/e5).
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from e5_support import (FIXTURE_2, STUB_TRIAL_COST, TASK_A, copy_version, evaluate_sh, stub_calls, stub_env,
                        stub_tree, write_lock)

from conftest import EVOLVER, LOOP_FIXTURES

RUN = EVOLVER / "loop" / "tests" / "paid" / "run.py"


@pytest.fixture
def harness(monkeypatch):
    spec = importlib.util.spec_from_file_location("paid_run_under_test", RUN)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "paid_run_under_test", module)
    spec.loader.exec_module(module)
    return module


def results(out: Path, cost: float) -> Path:
    out.mkdir(parents=True)
    (out / "results.json").write_text(json.dumps({"summary": {"cost_usd": cost}}))
    return out


def test_each_call_gets_only_what_the_earlier_calls_left(harness, tmp_path):
    budget = harness.Budget(8.0)
    first = tmp_path / "first"
    assert budget.flag(first) == "8.000000"  # nothing spent yet
    results(first, 2.5)
    assert budget.flag(first) == "8.000000"  # a resume on the same folder: its results.json holds the 2.5
    assert budget.flag(tmp_path / "second") == "5.500000"  # another folder: only what is left
    results(tmp_path / "second", 5.4999999)
    assert budget.flag(tmp_path / "third") == "0.000000" and budget.spent() == 7.9999999


def test_the_calls_run_locked_once_kernel_lock_exists(harness, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(harness, "SHARED", tmp_path)
    assert harness._unlock_flags() == ["--allow-unlocked"]
    (tmp_path / "kernel.lock").write_text("{}")
    assert harness._unlock_flags() == [] and "runs locked" in capsys.readouterr().out


def test_q_e6_4_kills_only_once_a_team_runs(harness, tmp_path):
    """The launcher writes the run's `job.json`, then opens `bridge.log` and starts the bridge: only the log says the
    team run has started."""
    trial = tmp_path / "jobs" / "attempt-1" / "t__1" / "agent" / "decorum"
    trial.mkdir(parents=True)
    assert not harness._team_started(tmp_path)
    (trial / "job.json").write_text("{}")
    assert not harness._team_started(tmp_path)  # set up, not started yet
    (trial / "bridge.log").write_text("")
    assert harness._team_started(tmp_path)  # the bridge's output file is open: the team runs, silent or not


# ------------------------------------------------------------------------------------------- stub data: the archive
# check of Q-E6-3 and --recheck. The out folders come from evaluate.sh in a stub tree (fixtures/e5), as the paid
# calls' would from the real launcher; nothing is spent.

SWEPRO = str(LOOP_FIXTURES / "swebench-pro")  # the fixture tasks' text, which the digest reads
FIXTURE_20 = LOOP_FIXTURES / "datasets" / "fixture-20.json"


def one_trial_out(tmp_path: Path, *, locked: bool) -> Path:
    """The out folder of a one-trial silo-mode call (the paid harness's mode), run locked (the stub tree gets a
    kernel.lock) or with --allow-unlocked."""
    tree = stub_tree(tmp_path / "t")
    if locked:
        write_lock(tree)
    out = tmp_path / "out"
    p = evaluate_sh(tree / "decorum" / "evolver_silo" / "evaluate.sh", copy_version(tmp_path / "v"), FIXTURE_2, "--tasks",
                    TASK_A, "--mode", "silo", "--backend", "local", "--no-manifest-write", "--out", out,
                    *([] if locked else ["--allow-unlocked"]), env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    return out


@pytest.mark.parametrize("locked", [True, False])
def test_q_e6_3_archive_check_accepts_a_locked_trial_and_refuses_an_unlocked_one(harness, tmp_path, monkeypatch,
                                                                                  locked):
    monkeypatch.setenv("SWEPRO_DIR", SWEPRO)
    out = one_trial_out(tmp_path, locked=locked)
    results = json.loads((out / "results.json").read_text())
    assert results["unlocked"] is (not locked)
    report: dict = {}
    accepted, refused = harness._archive_check(results, FIXTURE_2, out, report)
    assert (accepted, refused) == ((True, False) if locked else (False, True)), report
    if locked:
        assert report["archive_attempts"] == [f"candidates/c000/tasks/{TASK_A}/attempt-1"]
    assert (out / "results.json").is_file() and list((out / "jobs" / "attempt-1").iterdir())  # untouched


def recheck(test: str, out: Path, report: Path, *extra: str, swepro: bool = True) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "DECORUM_PAID_TESTS"}  # no opt-in needed
    if swepro:
        env["SWEPRO_DIR"] = SWEPRO
    return subprocess.run([sys.executable, str(RUN), test, "--recheck", str(out), "--report", str(report), *extra],
                          capture_output=True, text=True, env=env, timeout=120)


@pytest.mark.parametrize("locked", [True, False])
def test_q_e6_3_recheck_reads_the_out_folder_and_launches_nothing(tmp_path, locked):
    out = one_trial_out(tmp_path, locked=locked)
    calls = len(stub_calls(tmp_path))
    report = tmp_path / "reports" / "report.json"
    report.parent.mkdir()
    report.write_text('{"earlier": true}\n')
    p = recheck("Q-E6-3", out, report, "--dataset", str(FIXTURE_2))
    assert p.returncode == 0, p.stdout + p.stderr
    r = json.loads(report.read_text())
    assert r["passed"] and r["recheck_of"] == str(out) and r["spend_usd"] == pytest.approx(STUB_TRIAL_COST)
    want = {"unlocked_false", "archive_accepts_it"} if locked else {"unlocked_true", "archive_refuses_unlocked"}
    assert want <= set(r["criteria"]) and all(r["criteria"].values())
    assert ("without_flag_exit_2" in r["not_rechecked"]) is (not locked)
    assert len(stub_calls(tmp_path)) == calls  # nothing launched
    kept = list(report.parent.glob("report-before-recheck-*.json"))
    assert len(kept) == 1 and json.loads(kept[0].read_text()) == {"earlier": True}


def test_q_e6_4_recheck_after_a_kill_and_resume(tmp_path):
    """The kill of a running trial is read from the folder: a cut-short result.json beside the started team run's
    `bridge.log`."""
    tree = stub_tree(tmp_path / "t")
    write_lock(tree)
    tasks = list(json.loads(FIXTURE_20.read_text())["tasks"][:3])
    out = tmp_path / "out"
    argv = [str(tree / "decorum" / "evolver_silo" / "evaluate.sh"), str(copy_version(tmp_path / "v")), str(FIXTURE_20),
            "--tasks", ",".join(tasks), "--concurrency", "3", "--backend", "local", "--no-manifest-write", "--out",
            str(out)]
    env = stub_env(tmp_path, STUB_CANCEL="1", STUB_CANCEL_COST="0.003", STUB_KERNEL_OUTPUT="1")
    first = subprocess.Popen(argv, env={**env, "STUB_TRIAL_SEC": "60", "STUB_TASK_SEC": f"{tasks[0]}:0.3"},
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + 60
    while not ((out / "results.json").exists() and json.loads((out / "results.json").read_text())["attempts"]
               and json.loads((out / "results.json").read_text())["attempts"][0]["trials"]):
        assert time.monotonic() < end
        time.sleep(0.1)
    first.send_signal(signal.SIGTERM)
    assert first.wait(timeout=60) == 1
    p = evaluate_sh(*argv, "--resume", env={**env, "STUB_TRIAL_SEC": "0.2"})
    assert p.returncode == 0, p.stderr
    report = tmp_path / "report.json"
    p = recheck("Q-E6-4", out, report, swepro=False)
    assert p.returncode == 0, p.stdout + p.stderr
    r = json.loads(report.read_text())
    assert r["passed"] and r["criteria"]["killed_while_a_trial_ran"] and r["all_valid"]


def test_q_e6_5_recheck_of_a_cap_that_stopped_the_call(tmp_path):
    tree = stub_tree(tmp_path / "t")
    write_lock(tree)
    tasks = list(json.loads(FIXTURE_20.read_text())["tasks"][:2])
    out = tmp_path / "out"
    p = evaluate_sh(tree / "decorum" / "evolver_silo" / "evaluate.sh", copy_version(tmp_path / "v"), FIXTURE_20, "--tasks",
                    ",".join(tasks), "--concurrency", "1", "--backend", "local", "--no-manifest-write", "--out", out,
                    "--max-cost-usd", "0.01", env=stub_env(tmp_path, STUB_TRIAL_SEC="0.3", STUB_STOP_WAIT="3"))
    assert p.returncode == 3, p.stderr
    report = tmp_path / "report.json"
    p = recheck("Q-E6-5", out, report, "--max-cost-usd", "0.01", swepro=False)
    assert p.returncode == 0, p.stdout + p.stderr
    assert json.loads(report.read_text())["passed"]


def test_recheck_refuses_a_folder_without_results_and_other_tests(tmp_path):
    assert recheck("Q-E6-3", tmp_path, tmp_path / "r.json").returncode != 0
    p = recheck("Q-E4-8", tmp_path, tmp_path / "r.json")
    assert p.returncode == 2 and "covers Q-E6-3 to Q-E6-5" in p.stderr
    assert not (tmp_path / "r.json").exists()
