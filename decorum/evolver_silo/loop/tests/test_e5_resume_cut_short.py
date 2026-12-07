"""Trials a stop signal cut short are not finished trials (cli.md 5.4, EA-14; found by the paid test Q-E6-4).

A launcher built on Pier, ended by SIGTERM, writes the result.json of every running trial with a CancelledError;
this arm's own launcher (`silo/run_silo.py`) writes no result.json for such a trial. The collector never scores
either as finished: a call that ends the job records it as infra_error `signal`, and a --resume runs it again (its
cost carried into the new run), never re-running a finished trial. The stub launcher (STUB_TRIAL_SEC) does the
first with STUB_CANCEL and the second without it.
"""

from __future__ import annotations

import json
import signal
import subprocess
import time
from pathlib import Path

import pytest
from e5_support import (STUB_TRIAL_COST, copy_version, evaluate_sh, load, stub_calls, stub_env, stub_tree,
                        validate_results)

from conftest import LOOP_FIXTURES

import collect
from loop import dataset_file

FIXTURE_20 = LOOP_FIXTURES / "datasets" / "fixture-20.json"
T0, T1, T2 = dataset_file.load(FIXTURE_20).tasks[:3]
CUT_COST = 0.003  # what a cut-short trial spent before the signal (its result.json agent_result.cost_usd)


def entries(r: dict) -> dict[str, dict]:
    return {t["task"]: t for a in r["attempts"] for t in a["trials"]}


def trial_dirs(job: Path) -> list[Path]:
    return [p for p in job.iterdir() if p.is_dir() and not p.name.startswith(".")]


def wait_for(predicate, timeout: float = 60) -> None:
    end = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.1)


@pytest.fixture
def tree(tmp_path) -> Path:
    return stub_tree(tmp_path)


def call_args(tree: Path, tmp_path: Path, *extra: str) -> list[str]:
    return [str(tree / "decorum" / "evolver_silo" / "evaluate.sh"), str(copy_version(tmp_path / "v")), str(FIXTURE_20),
            "--backend", "local", "--allow-unlocked", "--no-manifest-write", "--out", str(tmp_path / "out"),
            "--tasks", f"{T0},{T1},{T2}", *extra]


def env(tmp_path: Path, **extra: str) -> dict[str, str]:
    return stub_env(tmp_path, STUB_EVENTS=str(tmp_path / "events"), STUB_CANCEL="1", STUB_CANCEL_COST=str(CUT_COST),
                    **extra)


def kill_after(argv: list[str], environ: dict[str, str], ready) -> subprocess.Popen:
    """Run a call and SIGTERM it (it alone, as the host does) once `ready(results)` holds."""
    out = Path(argv[argv.index("--out") + 1])
    proc = subprocess.Popen(argv, env=environ, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    wait_for(lambda: (out / "results.json").exists() and ready(load(out / "results.json")))
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=60) == 1
    return proc


def test_a_resume_runs_exactly_the_trials_a_signal_cut_short(tree, tmp_path):
    """Kill mid-run: T0 finished, T1 and T2 were running. The resume runs T1 and T2 only; every cost counted once."""
    out = tmp_path / "out"
    argv = call_args(tree, tmp_path, "--concurrency", "3")
    kill_after(argv, env(tmp_path, STUB_TRIAL_SEC="60", STUB_TASK_SEC=f"{T0}:0.3"), lambda r: entries(r))
    events = (tmp_path / "events").read_text().splitlines()
    assert f"cancelled {T1}" in events and f"cancelled {T2}" in events  # as Pier: result.json with CancelledError
    r = load(out / "results.json")
    validate_results(r)
    got = entries(r)
    assert got[T0]["outcome"] == "passed" and r["complete"] is False
    for t in (T1, T2):  # recorded, but as cut short: never as a finished sandbox failure
        assert (got[t]["outcome"], got[t]["infra_reason"], got[t]["cost_usd"]) == ("infra_error", "signal", CUT_COST)

    p = evaluate_sh(*argv, "--resume", env=env(tmp_path, STUB_TRIAL_SEC="0.2"))
    assert p.returncode == 0, p.stderr
    last = stub_calls(tmp_path)[-1]["settings"]
    assert (last["JOB_NAME"], last["TASK_IDS"]) == ("attempt-1-resume-1", f"{T1},{T2}")
    r = load(out / "results.json")
    validate_results(r)
    got = entries(r)
    assert r["complete"] is True and all(t["outcome"] == "passed" for t in got.values())
    assert got[T0]["cost_usd"] == STUB_TRIAL_COST and "attempt-1/" in got[T0]["trial_dir"]  # not run again
    for t in (T1, T2):
        assert "attempt-1-resume-1/" in got[t]["trial_dir"] and got[t]["infra_retries"] == 0
        assert got[t]["cost_usd"] == round(STUB_TRIAL_COST + CUT_COST, 10)  # the cut-short run's cost kept
    assert r["summary"]["cost_usd"] == round(3 * STUB_TRIAL_COST + 2 * CUT_COST, 10)  # each cost once
    assert len(trial_dirs(out / "jobs" / "attempt-1")) == 3 and len(trial_dirs(out / "jobs" / "attempt-1-resume-1")) == 2


def test_a_trial_the_launcher_left_without_a_result_is_run_again(tree, tmp_path):
    """This arm's launcher on a stop signal: the running team runs are ended and no result.json is written for them.
    They are recorded as cut short (infra_error `signal`, no cost known) and the resume runs exactly them."""
    out = tmp_path / "out"
    argv = call_args(tree, tmp_path, "--concurrency", "3")
    environ = stub_env(tmp_path, STUB_EVENTS=str(tmp_path / "events"), STUB_KERNEL_OUTPUT="1")
    kill_after(argv, {**environ, "STUB_TRIAL_SEC": "60", "STUB_TASK_SEC": f"{T0}:0.3"}, lambda r: entries(r))
    events = (tmp_path / "events").read_text().splitlines()
    assert "signal SIGTERM" in events and not [e for e in events if e.startswith("cancelled ")]
    job = out / "jobs" / "attempt-1"
    left = [d for d in trial_dirs(job) if not (d / "result.json").exists()]
    assert len(left) == 2 and all((d / "agent" / "decorum" / "bridge.log").is_file() for d in left)
    r = load(out / "results.json")
    validate_results(r)
    got = entries(r)
    assert got[T0]["outcome"] == "passed" and r["complete"] is False
    for t in (T1, T2):
        assert (got[t]["outcome"], got[t]["infra_reason"], got[t]["cost_usd"]) == ("infra_error", "signal", None)
    p = evaluate_sh(*argv, "--resume", env={**environ, "STUB_TRIAL_SEC": "0.2"})
    assert p.returncode == 0, p.stderr
    last = stub_calls(tmp_path)[-1]["settings"]
    assert (last["JOB_NAME"], last["TASK_IDS"]) == ("attempt-1-resume-1", f"{T1},{T2}")
    r = load(out / "results.json")
    validate_results(r)
    got = entries(r)
    assert r["complete"] is True and all(t["outcome"] == "passed" for t in got.values())
    assert all(t["cost_usd"] == STUB_TRIAL_COST and t["infra_retries"] == 0 for t in got.values())
    assert len(trial_dirs(job)) == 3 and len(trial_dirs(out / "jobs" / "attempt-1-resume-1")) == 2


def test_a_results_json_that_scored_cut_short_trials_as_finished_is_resumed(tree, tmp_path):
    """The Q-E6-4 evidence: an earlier collector recorded Pier's cut-short trials as sandbox failures, complete."""
    out = tmp_path / "out"
    argv = call_args(tree, tmp_path, "--concurrency", "3")
    kill_after(argv, env(tmp_path, STUB_TRIAL_SEC="60", STUB_TASK_SEC=f"{T0}:0.3"), lambda r: entries(r))
    r = load(out / "results.json")
    for a in r["attempts"]:
        a["complete"] = True
        for t in a["trials"]:
            if t["infra_reason"] == "signal":
                t["infra_reason"], t["cost_usd"] = "sandbox", None
    r["complete"] = True
    (out / "results.json").write_text(json.dumps(r))
    p = evaluate_sh(*argv, "--resume", env=env(tmp_path, STUB_TRIAL_SEC="0.2"))
    assert p.returncode == 0, p.stderr
    assert stub_calls(tmp_path)[-1]["settings"]["TASK_IDS"] == f"{T1},{T2}"
    r = load(out / "results.json")
    validate_results(r)
    assert r["complete"] is True and all(t["outcome"] == "passed" for t in entries(r).values())


def test_a_cut_short_task_runs_in_a_resume_job_and_an_infra_error_in_its_retry_round(tree, tmp_path):
    """--retry-infra 1: T0 failed in its sandbox (a real infra_error), T1 was cut short. The resume runs T1 in a
    resume job (not a retry: infra_retries stays 0) and T0 in a retry round."""
    out = tmp_path / "out"
    argv = call_args(tree, tmp_path, "--concurrency", "3", "--retry-infra", "1")
    kill_after(argv, env(tmp_path, STUB_TRIAL_SEC="60", STUB_TASK_SEC=f"{T0}:0.3,{T2}:0.3", STUB_SANDBOX=T0),
               lambda r: len(entries(r)) == 2)
    got = entries(load(out / "results.json"))
    assert (got[T0]["infra_reason"], got[T1]["infra_reason"], got[T2]["outcome"]) == ("sandbox", "signal", "passed")
    p = evaluate_sh(*argv, "--resume", env=env(tmp_path, STUB_TRIAL_SEC="0.2"))
    assert p.returncode == 0, p.stderr
    jobs = [(c["settings"]["JOB_NAME"], c["settings"].get("TASK_IDS")) for c in stub_calls(tmp_path)][1:]
    assert jobs == [("attempt-1-resume-1", T1), ("attempt-1-retry-1", T0)]
    got = entries(load(out / "results.json"))
    assert {t: (e["outcome"], e["infra_retries"]) for t, e in got.items()} == {
        T0: ("passed", 1), T1: ("passed", 0), T2: ("passed", 0)}
    assert got[T1]["cost_usd"] == round(STUB_TRIAL_COST + CUT_COST, 10)


def test_a_retry_run_cut_short_keeps_the_entry_and_its_cost_is_carried(tree, tmp_path):
    """A signal during a retry round: the cut-short retry run is not a retry (infra_retries stays 1 after the next),
    the earlier infra_error entry stays, and the cut-short run's cost is added to the task's next run."""
    out = tmp_path / "out"
    argv = call_args(tree, tmp_path, "--concurrency", "3", "--retry-infra", "1")
    kill_after(argv, env(tmp_path, STUB_TRIAL_SEC="0.3", STUB_RETRY_SEC="60", STUB_SANDBOX=T0),
               lambda r: (out / "jobs" / "attempt-1-retry-1").is_dir()
               and trial_dirs(out / "jobs" / "attempt-1-retry-1"))
    got = entries(load(out / "results.json"))
    assert (got[T0]["infra_reason"], got[T0]["infra_retries"]) == ("sandbox", 0)  # the cut-short retry not recorded
    p = evaluate_sh(*argv, "--resume", env=env(tmp_path, STUB_TRIAL_SEC="0.2"))
    assert p.returncode == 0, p.stderr
    assert stub_calls(tmp_path)[-1]["settings"]["JOB_NAME"] == "attempt-1-retry-2"
    t0 = entries(load(out / "results.json"))[T0]
    assert (t0["outcome"], t0["infra_retries"]) == ("passed", 1)
    assert t0["cost_usd"] == round(STUB_TRIAL_COST + CUT_COST, 10)


def test_cut_short_reads_pier_s_cancelled_result(tmp_path):
    def trial(info) -> Path:
        d = tmp_path / str(len(list(tmp_path.iterdir())))
        d.mkdir()
        (d / "result.json").write_text(json.dumps({"exception_info": info}))
        return d

    assert collect.cut_short(trial({"exception_type": "CancelledError", "exception_message": ""}))
    assert collect.cut_short(trial({"exception_type": "X", "exception_traceback": "...\nKeyboardInterrupt\n"}))
    assert not collect.cut_short(trial({"exception_type": "RuntimeError", "exception_message": "docker build"}))
    assert not collect.cut_short(trial(None))
    empty = tmp_path / "none"
    empty.mkdir()
    assert not collect.cut_short(empty) and collect.unfinished(empty)
