"""R-E-2: the cost cap of a local job stops the launcher's starts with the stop file `<job>/STOP` (cli.md 5.4, 7.5).

evaluate.sh runs in a stub tree whose `run_baseline.sh` / `run_prime.py` is `fixtures/e5/stub_launcher.py` in its
Pier-like mode (STUB_TRIAL_SEC): CONCURRENCY trials at once, a trial folder from the trial's start, `result.json` at
its end, and the stop file honoured as 7.5 says, with the 10 s wait shortened by STUB_STOP_WAIT. STUB_EVENTS records
what the launcher did (starts, ends, the stop, its exit, any signal it received).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from e5_support import (TRIAL_DECISIONS_COST, copy_version, evaluate_sh, load, make_call, stub_calls, stub_env,
                        stub_tree, validate_results)

from conftest import LOOP_FIXTURES

import collect
from loop import dataset_file, hashes

FIXTURE_20 = LOOP_FIXTURES / "datasets" / "fixture-20.json"
T0, T1, T2, T3 = dataset_file.load(FIXTURE_20).tasks[:4]
TRIAL_COST = TRIAL_DECISIONS_COST  # the cost of every stub trial; any cap below it is reached by the first trial
assert TRIAL_COST > 0.01, "the caps of 0.01 below must be reached by the first trial"


def outcomes(r: dict) -> list[tuple[str, str]]:
    return [(t["task"], t["outcome"]) for a in r["attempts"] for t in a["trials"]]


def events(tmp: Path) -> list[str]:
    f = tmp / "events"
    return f.read_text().splitlines() if f.exists() else []


def trial_dirs(job: Path) -> list[Path]:
    return [p for p in job.iterdir() if p.is_dir() and not p.name.startswith(".")]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def all_gone(pids: Path) -> bool:
    end = time.monotonic() + 10
    while any(alive(int(x)) for x in pids.read_text().split()):
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


@pytest.fixture
def tree(tmp_path) -> Path:
    return stub_tree(tmp_path)


def evaluate_in(tree: Path) -> Path:
    return tree / "decorum" / "evolver_prompt" / "evaluate.sh"


def pier_env(tmp: Path, **extra: str) -> dict[str, str]:
    return stub_env(tmp, STUB_EVENTS=str(tmp / "events"), STUB_PIDS=str(tmp / "pids"), **extra)


def test_r_e_2_the_cost_cap_stops_a_local_job_by_its_stop_file_and_resume_runs_the_rest(tree, tmp_path):
    """No trial starts after the cap, the running one finishes and is collected with its cost, nothing is signalled."""
    v900, out = copy_version(tmp_path), tmp_path / "out"
    common = [v900, FIXTURE_20, "--backend", "local", "--allow-unlocked", "--no-manifest-write", "--out", out,
              "--tasks", f"{T0},{T1},{T2},{T3}", "--concurrency", "2"]
    # T0 ends after 0.3 s and reaches the cap; T1 is running then and ends at 4 s; the next start waits 3 s after
    # the last trial end, finds STOP and is not made.
    p = evaluate_sh(evaluate_in(tree), *common, "--max-cost-usd", "0.01",
                    env=pier_env(tmp_path, STUB_TRIAL_SEC="1", STUB_TASK_SEC=f"{T0}:0.3,{T1}:4", STUB_STOP_WAIT="3"))
    assert p.returncode == 3, p.stderr
    job = out / "jobs" / "attempt-1"
    stop = job / "STOP"
    assert stop.is_file() and stop.stat().st_size == 0
    ev = events(tmp_path)
    assert [e for e in ev if e.startswith("start ")] == [f"start {T0}", f"start {T1}"]  # nothing after the cap
    assert f"stopped {T2},{T3}" in ev and ev[-1] == "exit 3"  # the launcher ended by itself...
    assert not [e for e in ev if e.startswith("signal ")]  # ...and no process of its group was signalled
    assert f"stopped: 2 task(s) not started: {T2},{T3}" in p.stderr  # the launcher's line, passed through
    assert "ended by itself after the stop file: exit 3 (expected" in p.stderr
    assert all_gone(tmp_path / "pids") and not (out / "launcher.json").exists()
    r = load(out / "results.json")
    validate_results(r)
    assert (r["stopped"], r["complete"]) == ("max_cost", False)
    assert outcomes(r) == [(T0, "passed"), (T1, "passed")]
    assert [t["cost_usd"] for t in r["attempts"][0]["trials"]] == [TRIAL_COST, TRIAL_COST]
    assert r["summary"]["cost_usd"] == round(2 * TRIAL_COST, 10)
    assert len(trial_dirs(job)) == 2  # the tasks the stop kept from starting have no trial folder

    p = evaluate_sh(evaluate_in(tree), *common, "--resume", env=pier_env(tmp_path, STUB_TRIAL_SEC="0.2"))
    assert p.returncode == 0, p.stderr
    last = stub_calls(tmp_path)[-1]["settings"]
    assert (last["JOB_NAME"], last["TASK_IDS"]) == ("attempt-1-resume-1", f"{T2},{T3}")
    r = load(out / "results.json")
    validate_results(r)
    assert (r["stopped"], r["complete"]) == (None, True)
    assert sorted(outcomes(r)) == sorted((t, "passed") for t in (T0, T1, T2, T3))
    assert len(trial_dirs(job)) == 2 and len(trial_dirs(out / "jobs" / "attempt-1-resume-1")) == 2
    assert not (out / "jobs" / "attempt-1-resume-1" / "STOP").exists()


def old_launcher(tree: Path, tmp_path: Path, tasks: list[str], seconds: str, *extra: str, **env: str):
    """A call on a launcher before phase1-m3 (it ignores STOP and fills a free slot at once), concurrency 2."""
    return evaluate_sh(evaluate_in(tree), copy_version(tmp_path), FIXTURE_20, "--backend", "local",
                       "--allow-unlocked", "--no-manifest-write", "--out", tmp_path / "out", "--tasks", ",".join(tasks),
                       "--concurrency", "2", *extra,
                       env=pier_env(tmp_path, STUB_TRIAL_SEC="60", STUB_TASK_SEC=seconds, STUB_IGNORE_STOP="1", **env))


def test_r_e_2_an_old_launcher_never_loses_a_trial_running_at_the_cap(tree, tmp_path):
    """Concurrency 2, every task started: T1 (running at the cap) and the late T3 both finish and are collected."""
    out = tmp_path / "out"
    # T0 ends at 0.3 s and reaches the cap; T2 fills its slot at once (before the caller saw the cap); T2 ends at
    # 4.8 s and T3 fills its slot, well after STOP: the launcher ignores the file. T1, running at the cap, ends at 8 s.
    p = old_launcher(tree, tmp_path, [T0, T1, T2, T3], f"{T0}:0.3,{T1}:8,{T2}:4.5,{T3}:3", "--max-cost-usd", "0.01")
    assert p.returncode == 3, p.stderr
    assert "does not honour the stop file" in p.stderr
    ev = events(tmp_path)
    assert {e for e in ev if e.startswith("end ")} == {f"end {t}" for t in (T0, T1, T2, T3)}  # nothing was killed
    assert not [e for e in ev if e.startswith("signal ")] and ev[-1] == "exit 0"  # the launcher ended by itself
    assert all_gone(tmp_path / "pids") and not (out / "launcher.json").exists()
    r = load(out / "results.json")
    validate_results(r)
    assert (r["stopped"], r["complete"]) == ("max_cost", False)
    assert sorted(outcomes(r)) == sorted((t, "passed") for t in (T0, T1, T2, T3))
    assert [t["cost_usd"] for t in r["attempts"][0]["trials"]] == [TRIAL_COST] * 4
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path / "again"), FIXTURE_20, "--backend", "local",
                    "--allow-unlocked", "--no-manifest-write", "--out", out, "--tasks", f"{T0},{T1},{T2},{T3}",
                    "--concurrency", "2", "--resume", env=pier_env(tmp_path, STUB_TRIAL_SEC="0.2"))
    assert p.returncode == 0, p.stderr
    assert len(stub_calls(tmp_path)) == 1  # nothing left to run: no trial is paid for twice
    assert load(out / "results.json")["complete"] is True


def test_r_e_2_an_old_launcher_with_tasks_left_is_ended_once_the_trials_running_at_the_cap_finish(tree, tmp_path):
    """Concurrency 2, tasks not started: the job is ended only after T1 (running at the cap) finished, as before 7.5.

    The trials the launcher started after STOP (T3, T4) are ended with it: letting them run would let the launcher
    start the remaining tasks too. The launcher writes their result.json as Pier does on SIGTERM (CancelledError):
    they are recorded as infra_error `signal`, never as finished, and --resume runs them again with the tasks never
    started, their cost carried into the new run.
    """
    out = tmp_path / "out"
    tasks = list(dataset_file.load(FIXTURE_20).tasks[:6])
    p = old_launcher(tree, tmp_path, tasks, f"{T0}:0.3,{T1}:8,{T2}:4.5", "--max-cost-usd", "0.01",
                     STUB_CANCEL="1", STUB_CANCEL_COST="0.002")
    assert p.returncode == 3, p.stderr
    assert "does not honour the stop file" in p.stderr and "never start" in p.stderr
    ev = events(tmp_path)
    assert ev.index(f"end {T1}") < ev.index("signal SIGTERM")  # T1 ran to its end before the job was ended
    assert f"start {tasks[5]}" not in ev and f"end {T3}" not in ev
    assert all_gone(tmp_path / "pids") and not (out / "launcher.json").exists()
    r = load(out / "results.json")
    validate_results(r)
    assert (r["stopped"], r["complete"]) == ("max_cost", False)
    trials = r["attempts"][0]["trials"]
    assert outcomes(r)[:3] == [(T0, "passed"), (T2, "passed"), (T1, "passed")]  # in the order they finished
    assert [t["cost_usd"] for t in trials[:3]] == [TRIAL_COST] * 3
    cut = {t["task"]: t for t in trials[3:]}  # T3, and T4 when it had started before the job was ended
    assert f"cancelled {T3}" in ev and T3 in cut and set(cut) <= {T3, tasks[4]}
    assert all((t["outcome"], t["infra_reason"]) == ("infra_error", "signal") for t in cut.values())
    assert cut[T3]["cost_usd"] == 0.002
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path / "again"), FIXTURE_20, "--backend", "local",
                    "--allow-unlocked", "--no-manifest-write", "--out", out, "--tasks", ",".join(tasks),
                    "--concurrency", "2", "--resume", env=pier_env(tmp_path, STUB_TRIAL_SEC="0.2"))
    assert p.returncode == 0, p.stderr
    last = stub_calls(tmp_path)[-1]["settings"]
    assert (last["JOB_NAME"], last["TASK_IDS"]) == ("attempt-1-resume-1", ",".join(tasks[3:]))
    r = load(out / "results.json")
    validate_results(r)
    assert r["complete"] is True and sorted(outcomes(r)) == sorted((t, "passed") for t in tasks)
    t3 = next(t for t in r["attempts"][0]["trials"] if t["task"] == T3)
    assert (t3["cost_usd"], t3["infra_retries"]) == (round(TRIAL_COST + 0.002, 10), 0)  # the cut-short run's cost kept


def test_r_e_2_a_launcher_that_does_not_end_after_the_stop_is_ended_after_the_grace_period(tmp_path, monkeypatch):
    """Every waited-for trial finished, nothing more started, but the launcher keeps running: ended after the grace."""
    tree = stub_tree(tmp_path)
    monkeypatch.setattr(collect, "STOP_EXIT_GRACE_SEC", 4.0)
    monkeypatch.setattr(collect, "launcher_argv", lambda _call: [str(tree / "base_forum" / "scripts" /
                                                                     "run_baseline.sh")])
    for k, v in dict(STUB_TRIAL_SEC="0.3", STUB_STOP_WAIT="2", STUB_HANG="1", STUB_EVENTS=str(tmp_path / "events"),
                     STUB_PIDS=str(tmp_path / "pids")).items():
        monkeypatch.setenv(k, v)
    out = tmp_path / "out"
    call = make_call(out, dataset=dataset_file.load(FIXTURE_20), tasks=[T0, T1], tasks_requested=[T0, T1],
                     concurrency=1, max_cost_usd=0.01, kernel_sha256=hashes.hash_kernel(tree / "decorum"))
    assert collect.Evaluation(call, collect.Log()).run() == 3
    ev = events(tmp_path)
    assert f"stopped {T1}" in ev and "signal SIGTERM" in ev and "exit 3" not in ev
    assert all_gone(tmp_path / "pids")
    r = load(out / "results.json")
    validate_results(r)
    assert (r["stopped"], outcomes(r)) == ("max_cost", [(T0, "passed")])
    assert "still runs 4 s after its last trial finished" in (out / "evaluate.log").read_text()


def test_r_e_2_a_prime_job_is_still_ended_on_the_cost_cap(tree, tmp_path):
    out = tmp_path / "out"
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path), FIXTURE_20, "--backend", "prime", "--allow-unlocked",
                    "--no-manifest-write", "--out", out, "--tasks", f"{T0},{T1}", "--concurrency", "1",
                    "--max-cost-usd", "0.01", env=pier_env(tmp_path, STUB_TRIAL_SEC="0.3", STUB_STOP_WAIT="30"))
    assert p.returncode == 3, p.stderr
    assert not (out / "jobs" / "attempt-1" / "STOP").exists()
    assert "signal SIGTERM" in events(tmp_path) and f"start {T1}" not in events(tmp_path)
    r = load(out / "results.json")
    assert (r["stopped"], outcomes(r)) == ("max_cost", [(T0, "passed")])


def test_r_e_2_max_cost_0_still_launches_nothing(tree, tmp_path):
    out = tmp_path / "out"
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path), FIXTURE_20, "--backend", "local", "--allow-unlocked",
                    "--no-manifest-write", "--out", out, "--max-cost-usd", "0", env=pier_env(tmp_path,
                                                                                           STUB_TRIAL_SEC="0.1"))
    assert p.returncode == 3, p.stderr
    r = load(out / "results.json")
    validate_results(r)
    assert (r["stopped"], r["attempts"], stub_calls(tmp_path)) == ("max_cost", [], [])
    assert not (out / "jobs").exists()


def test_r_e_2_the_stop_file_is_made_only_in_a_job_folder_that_exists(tmp_path):
    log = collect.Log()
    assert collect.CostStop.create(tmp_path / "no-such-job", [], log, set()) is None
    assert not (tmp_path / "no-such-job").exists()
    (tmp_path / "job").mkdir()
    stop = collect.CostStop.create(tmp_path / "job", [], log, set())
    assert stop is not None and (tmp_path / "job" / "STOP").is_file()
    assert (tmp_path / "job" / "STOP").stat().st_size == 0
