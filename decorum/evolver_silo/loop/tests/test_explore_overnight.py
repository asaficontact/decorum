"""The overnight round shape of explore runs (owner decisions, 2026-12-02) and `evolve-supervise.sh`.

base = N passes as ONE call (`--attempts N`) -> select -> propose -> stage 0 -> the child's full pass of N attempts
per task with the parent's sentinels beside it, all at once and only monitoring (a drift trigger is recorded and
shown, never a hold or a parent re-run) -> decide (no confirmation at N >= 2) -> record. `--parallel` defaults to
tasks x N on the fake backend and to a fixed number of team runs on a model server (`local`). The supervisor (`loop/supervise.py`) calls `explore.py continue --rounds 1` until
N rounds have ended, resumes after a crash, and stops on K rounds in a row without an accepted child or on a hold.

Free: the fake backend and the fake proposer on fixture-20 (the helpers of `test_explore.py` and
`test_explore_scoring.py`). A kill runs in a subprocess (a fault point SIGKILLs the host); the supervisor runs in
process and its `continue` calls are subprocesses. Main and setup runs are unchanged (the E1 to E9 tests).
"""

from __future__ import annotations

import fcntl
import json
import re
from pathlib import Path

import pytest
import yaml

from loop import evolve, explore, supervise
from loop.archive import Archive, read_json
from loop.fake.backend import FakeBackend
from test_explore import (DATASET, REAL, TASKS, built, explore_proc, run_dir, start_args, state,  # noqa: F401
                          tree)
from test_explore_scoring import (ALPHA, BETA, audit_ok, calls, decision, meta, use,  # noqa: F401
                                  write_scenario)

SENTINELS = 5  # gates.sentinels_treatment + gates.sentinels_always of pilot.yaml


def log_lines(run: Path) -> list[str]:
    return (run / "host" / "explore" / "supervisor.log").read_text().splitlines()


# ------------------------------------------------------------------------------------------------ sentinels
def test_sentinels_run_all_at_once_beside_the_full_pass(tree, tmp_path, use, monkeypatch, capsys):  # noqa: F811
    use(write_scenario(tmp_path))
    windows = []
    original = FakeBackend.evaluate_pair

    def spy(self, a, b, on_progress=None):
        windows.append((a, b))
        return original(self, a, b, on_progress=on_progress)
    monkeypatch.setattr(FakeBackend, "evaluate_pair", spy)
    assert explore.main(["start", *start_args(tree, "--rounds", "1", "--no-canary", "--parallel", "20")]) == 0
    run = run_dir(tree)
    cfg = yaml.safe_load((run / "config.yaml").read_text())
    assert cfg["eval"]["concurrency_sentinel"] == SENTINELS and cfg["eval"]["concurrency_total"] == 20 + SENTINELS
    # one window: the child's full pass and the parent's sentinels together, the sentinels all at once
    assert len(windows) == 1
    full, sentinel = windows[0]
    assert full.bucket == "full" and full.concurrency == 20
    assert sentinel.bucket == "sentinel" and len(sentinel.tasks) == SENTINELS and sentinel.concurrency == SENTINELS
    command = next(c for c in calls(run) if c["out"].endswith("c001/eval/sentinel-1"))["command"]
    assert f"--concurrency {SENTINELS}" in command
    m = meta(run, "c001")
    assert m["round_shape"] == {"sentinels": "monitor", "confirm": True, "split_full": False}
    assert m["sentinel"]["monitor_only"] is True and len(m["sentinel"]["results"]) == SENTINELS
    assert {r["kind"] for r in m["sentinel"]["results"]} <= {"treatment", "always"}
    assert all(r["parent_class"] == "always" for r in m["sentinel"]["results"] if r["kind"] == "always")
    assert "sentinels: 5 run, conditions stable" in (run / "report" / "round-1.md").read_text()
    audit_ok(run, capsys)


def test_a_drift_trigger_in_an_explore_run_only_monitors(tree, tmp_path, use, capsys):  # noqa: F811
    # every sentinel trial of the parent fails: two or more always-sentinel flips, the trigger `flips` (G2.6)
    use(write_scenario(tmp_path, calls={"host/c001/eval/sentinel-1": {"outcomes": {"*": "0"}}}))
    assert explore.main(["start", *start_args(tree, "--rounds", "1", "--no-canary")]) == 0
    out = capsys.readouterr().out
    run = run_dir(tree)
    m, d = meta(run, "c001"), decision(run, "c001")
    assert m["sentinel"]["trigger"] == "flips" and m["sentinel"]["monitor_only"] is True
    assert m["sentinel"]["drift_rerun"] is False
    assert all(r["result"] == "fail" for r in m["sentinel"]["results"])
    # no hold, no parent re-run: the round is decided as usual, and the trigger is in the decision's record
    st = state(run)
    assert st["hold"] is None and st["holds_released"] == []
    assert not (run / "host" / "c001" / "eval" / "parent_rerun-1").exists()
    assert "parent_rerun" not in [e.get("to") for e in map(json.loads, (run / "host/evolve.log").read_text()
                                                           .splitlines()) if e.get("event") == "transition"]
    assert d["stage"] == "decide" and d["sentinel"]["trigger"] == "flips"
    assert re.search(r"^round 1: c001 .* \| spent \$\d+\.\d\d \| drift: flips$", out, re.M), out
    assert "sentinel drift flips on parent c000 (monitoring only" in out
    assert "drift: flips" in (run / "report" / "round-1.md").read_text()
    assert "drift: flips" in (run / "report" / "summary.md").read_text()
    # the next round starts: nothing holds the run
    assert explore.main(["continue", "--run", str(run), "--rounds", "1"]) == 0
    assert state(run)["round"] == 2 and decision(run, "c002")["outcome"]
    audit_ok(run, capsys)


# ------------------------------------------------------------------------------------------- confirmation
def test_no_confirmation_at_two_attempts_and_a_confirmation_at_one(tree, tmp_path, use, capsys):  # noqa: F811
    use(write_scenario(tmp_path))
    assert explore.main(["start", *start_args(tree, "--rounds", "1", "--no-canary", "--full-attempts", "2")]) == 0
    out = capsys.readouterr().out
    run = run_dir(tree)
    assert meta(run, "c001")["round_shape"] == {"sentinels": "monitor", "confirm": False, "split_full": True}
    assert meta(run, "c001")["confirm"] is None
    assert not (run / "host" / "c001" / "eval" / "confirm-1").exists()
    assert "r1 c001 full -> decide" in out
    d = decision(run, "c001")
    assert d["outcome"] == "flagged" and d["stage"] == "decide" and d["confirm"] == {}
    assert d["conditions"]["c4"]["skipped"] == "no_confirmation" and "no confirmation stage" in d["summary"]
    assert "Confirmation: none" in (run / "report" / "round-1.md").read_text()
    assert not any(e["bucket"] == "confirm" for e in read_json(run / "spend.json")["entries"])
    audit_ok(run, capsys)
    # back to one attempt: the next round confirms as before
    assert explore.main(["continue", "--run", str(run), "--rounds", "1", "--full-attempts", "1"]) == 0
    assert meta(run, "c002")["round_shape"] == {"sentinels": "monitor", "confirm": True, "split_full": False}
    assert (run / "host" / "c002" / "eval" / "confirm-1" / "results.json").is_file()
    assert decision(run, "c002")["outcome"]
    audit_ok(run, capsys)


def test_the_budget_check_counts_no_confirmation_at_two_attempts():
    cfg = yaml.safe_load(explore.DEFAULT_CONFIG.read_text())
    trial = cfg["eval"]["fallback_trial_cost_usd"]
    one = evolve.round_reserve(cfg, 20, 1, False, True)
    two = evolve.round_reserve(cfg, 20, 2, False, evolve.explore_round_shape({"full_attempts": 2})["confirm"])
    assert two - one == pytest.approx((20 - 3) * trial)  # 20 more full-pass trials, no confirmation's 3
    assert evolve.round_reserve(cfg, 20) == evolve.round_reserve(cfg, 20, 1, True, True)  # main runs unchanged


# --------------------------------------------------------------------------------------------------- base
def test_base_passes_run_as_parallel_calls_and_a_killed_base_resumes(tree, tmp_path):  # noqa: F811
    """The base's 2 passes are 2 one-pass calls started together (noise-1, noise-2); a kill mid-base is resumed."""
    flaky = TASKS[3]
    knobs = {"calls": {"host/c000/eval/noise-1": {"outcomes": {flaky: "1"}},
                       "host/c000/eval/noise-2": {"outcomes": {flaky: "0"}}}}
    scen = write_scenario(tmp_path, "base.yaml", **knobs)
    kill = write_scenario(tmp_path, "kill.yaml", kill_host_at="trial:host/c000/eval/noise-1:5", **knobs)
    killed = explore_proc("start", *start_args(tree, "--base-passes", "2", "--rounds", "1", "--no-canary"),
                          scenario=kill)
    assert killed.returncode == -9, (killed.returncode, killed.stderr)
    run = run_dir(tree)
    assert not (run / "task_classes.json").exists()
    resumed = explore_proc("continue", "--run", str(run), "--rounds", "1", scenario=scen)
    assert resumed.returncode == 0, resumed.stderr
    assert sorted(p.name for p in (run / "host" / "c000" / "eval").iterdir() if p.is_dir()) == ["noise-1", "noise-2"]
    for n in (1, 2):
        noise = read_json(run / "host" / "c000" / "eval" / f"noise-{n}" / "results.json")
        assert noise["complete"] and len(noise["attempts"]) == 1 and len(noise["attempts"][0]["trials"]) == len(TASKS)
        commands = [c["command"] for c in calls(run) if c["out"].endswith(f"c000/eval/noise-{n}")]
        assert commands and all("--attempts 1" in c for c in commands)
    assert any("--resume" in c["command"] for c in calls(run) if c["out"].endswith("c000/eval/noise-1"))
    classes = read_json(run / "task_classes.json")
    assert classes["passes"] == 2 and classes["counts"] == {"always": 17, "never": 2, "flaky": 1, "unknown": 0}
    assert classes["tasks"][flaky]["pattern"] == "10" and classes["tasks"][TASKS[0]]["pattern"] == "00"
    assert explore.base_record(run)["base_call"] == "split"

def build(*extra: str) -> dict:
    return built(*extra)[0]


def test_the_default_parallel_is_tasks_times_attempts_on_the_fake_and_fixed_on_a_model_server():
    ev = build("--backend", "fake", "--full-attempts", "2")["eval"]
    assert (ev["concurrency_full"], ev["concurrency_sentinel"], ev["concurrency_small"], ev["concurrency_total"]) == \
        (40, SENTINELS, 3, 40 + SENTINELS)
    assert build("--backend", "fake")["eval"]["concurrency_full"] == 20
    assert build("--backend", "fake", "--base-passes", "3")["eval"]["concurrency_full"] == 60  # the base call
    assert build("--backend", "fake", "--full-attempts", "6")["eval"]["concurrency_full"] == \
        explore.MAX_DEFAULT_PARALLEL == 100  # the cap
    assert build("--backend", "fake", "--parallel", "7")["eval"]["concurrency_full"] == 7
    assert evolve.validate_config(build("--backend", "fake", "--full-attempts", "2")) == []
    # a team on a model server: five agents a run, so a fixed number of runs at once whatever the pass holds
    local = build(*REAL, "--full-attempts", "2")
    assert local["backend"] == "local" and local["eval"]["concurrency_full"] == explore.DEFAULT_PARALLEL == 4
    assert build(*REAL, "--base-passes", "3")["eval"]["concurrency_full"] == explore.DEFAULT_PARALLEL
    assert build(*REAL, "--parallel", "7")["eval"]["concurrency_full"] == 7
    assert evolve.validate_config(local) == []
    assert explore.default_parallel("local", 20, 2, 3) == 4 and explore.default_parallel("fake", 20, 2, 3) == 60
    assert explore.default_parallel("fake", 0, 1, 1) == 1


def test_the_parallel_line_names_what_a_whole_full_pass_holds(capsys):
    cfg = build("--backend", "fake", "--parallel", "20")
    explore.say_parallel(cfg, 20, {"full_attempts": 2, "canary": False}, False)
    out = capsys.readouterr().out
    assert f"parallel: 20 trial(s) at once in a full pass, plus {SENTINELS} sentinel(s) beside it" in out
    assert "a full pass of 20 tasks x 2 attempt(s) has 40 trials: --parallel 40 starts them all at once" in out
    explore.say_parallel(build("--backend", "fake", "--full-attempts", "2"), 20,
                         {"full_attempts": 2, "canary": False}, True)
    out = capsys.readouterr().out
    assert "parallel: 40 trial(s) at once in a full pass (the default)" in out and "starts them all at once" not in out
    # a model server serves a fixed number of teams at once: no advice to start a whole pass together
    explore.say_parallel(build(*REAL), 20, {"full_attempts": 2, "canary": False}, True)
    out = capsys.readouterr().out
    assert "parallel: 4 trial(s) at once in a full pass (the default)" in out and "starts them all at once" not in out
    assert "PRIME" not in out


# --------------------------------------------------------------------------------------------- supervisor
def started(tree: Path, tmp_path: Path, use, **scenario) -> Path:  # noqa: F811
    use(write_scenario(tmp_path, **scenario))
    assert explore.main(["start", *start_args(tree, "--rounds", "0", "--no-canary")]) == 0
    return run_dir(tree)


def test_the_supervisor_runs_n_rounds(tree, tmp_path, use, capsys):  # noqa: F811
    run = started(tree, tmp_path, use)
    assert supervise.main(["--run", str(run), "--rounds", "2", "--full-attempts", "2"]) == 0
    st = state(run)
    assert st["round"] == 2 and st["current"] is None
    assert [meta(run, c)["explore"]["full_attempts"] for c in ("c001", "c002")] == [2, 2]
    lines = log_lines(run)
    assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ start: ", lines[0])
    assert sum(" call: " in line for line in lines) == 2 and sum(" round: " in line for line in lines) == 2
    assert " done: 2 round(s) ended" in lines[-1]
    assert "supervisor " in capsys.readouterr().out
    audit_ok(run, capsys)


def test_the_supervisor_resumes_after_a_crash(tree, tmp_path, use, capsys):  # noqa: F811
    run = started(tree, tmp_path, use)
    use(write_scenario(tmp_path, "kill.yaml", kill_host_at="trial:host/c001/eval/full-1:5"))
    assert supervise.main(["--run", str(run), "--rounds", "1"]) == 0
    lines = log_lines(run)
    assert any(" resume: exit -9, round in progress (c001): resuming (1 of 3)" in line for line in lines), lines
    assert decision(run, "c001")["outcome"] and state(run)["current"] is None
    assert " done: " in lines[-1]
    audit_ok(run, capsys)


def test_the_supervisor_stops_when_its_resumes_run_out(tree, tmp_path, use, monkeypatch):  # noqa: F811
    run = started(tree, tmp_path, use)
    monkeypatch.setattr(supervise, "run_continue", lambda argv: 1)
    assert supervise.main(["--run", str(run), "--rounds", "3", "--max-resumes", "2"]) == evolve.CRASH
    lines = log_lines(run)
    assert sum(" call: " in line for line in lines) == 3 and sum(" resume: " in line for line in lines) == 2
    assert "2 resume(s) in a row did not end a round" in lines[-1]


def test_the_supervisor_stops_after_k_rounds_without_an_accepted_child(tree, tmp_path, use, capsys):  # noqa: F811
    run = started(tree, tmp_path, use, child_fails=(ALPHA, BETA))  # no child fixes a never task: rejected
    assert supervise.main(["--run", str(run), "--rounds", "5", "--stop-after-rejections", "2"]) == 0
    assert state(run)["round"] == 2
    assert all(decision(run, c)["outcome"].startswith("rejected:") for c in ("c001", "c002"))
    lines = log_lines(run)
    assert "(2 in a row without an accepted child)" in lines[-2]
    assert "2 round(s) in a row ended without an accepted child (--stop-after-rejections 2)" in lines[-1]
    audit_ok(run, capsys)


def test_the_supervisor_stops_on_a_hold_and_releases_noise_health_once(tree, tmp_path, use):  # noqa: F811
    run = started(tree, tmp_path, use)
    archive = Archive(run)
    archive.update_state(hold={"reason": "model_changed", "at": "2026-12-02T00:00:00Z", "detail": "returned [m-x]"})
    assert supervise.main(["--run", str(run), "--rounds", "1"]) == evolve.HOLD
    assert "hold model_changed: the trial models returned other model ids" in log_lines(run)[-1]
    assert state(run)["round"] == 0
    archive.update_state(hold={"reason": "noise_health", "at": "2026-12-02T00:00:00Z", "detail": "cost_per_trial"})
    assert supervise.main(["--run", str(run), "--rounds", "1"]) == 0
    lines = log_lines(run)
    assert any(" release: hold noise_health (cost_per_trial)" in line for line in lines)
    st = state(run)
    assert st["round"] == 1 and st["hold"] is None
    assert st["holds_released"][-1]["release_reason"].startswith("evolve-supervise.sh: noise_health released")


def test_the_supervisor_never_runs_beside_another_process(tree, tmp_path, use, monkeypatch):  # noqa: F811
    run = started(tree, tmp_path, use)
    monkeypatch.setattr(supervise, "run_continue", lambda argv: pytest.fail("no call while the run is locked"))
    with open(run / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert supervise.main(["--run", str(run), "--rounds", "1"]) == evolve.ENV
        fcntl.flock(handle, fcntl.LOCK_UN)
    assert "another process holds the run lock" in log_lines(run)[-1]
    with open(run / "host" / "explore" / supervise.LOCK_NAME, "a") as handle:  # a second supervisor
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert supervise.main(["--run", str(run), "--rounds", "1"]) == evolve.ENV
        fcntl.flock(handle, fcntl.LOCK_UN)


def test_the_supervisor_passes_the_settings_and_one_shot_flags(tree, tmp_path, use, monkeypatch):  # noqa: F811
    run = started(tree, tmp_path, use)
    seen = []
    monkeypatch.setattr(supervise, "run_continue", lambda argv: seen.append(argv) or 1)
    cap = state(run)["run_cap_usd"]
    supervise.main(["--run", str(run), "--rounds", "1", "--max-resumes", "1", "--full-attempts", "2", "--no-canary",
                    "--skip-credit-check", "--budget-usd", str(cap + 50), "--release-hold", "x", "--retest", "c009"])
    first, second = seen
    assert first[:4] == ["--run", str(run), "--rounds", "1"]
    for flag in ("--full-attempts", "--no-canary", "--skip-credit-check", "--budget-usd", "--release-hold", "--retest"):
        assert flag in first, flag
    assert "--release-hold" not in second and "--retest" not in second and "--full-attempts" in second


def test_the_supervisor_script_runs_its_help(tmp_path):
    from test_explore import script_env
    import subprocess
    done = subprocess.run([str(explore.EVOLVER / "evolve-supervise.sh"), "--help"], capture_output=True, text=True,
                          env=script_env(tmp_path), timeout=120)
    assert done.returncode == 0, done.stderr
    for word in ("--rounds", "--stop-after-rejections", "--max-resumes", "--budget-usd", "--full-attempts",
                 "supervisor.log"):
        assert word in done.stdout, word


def test_a_pass_of_n_attempts_runs_as_n_calls_at_the_same_time(tree, tmp_path, use, monkeypatch, capsys):  # noqa: F811
    """contracts/cli.md runs a call's attempts one after another, so the base and an N-attempt full pass run as N
    one-attempt calls in ONE window, started together (and actually overlapping in time), beside the sentinels."""
    import threading
    import time
    use(write_scenario(tmp_path))
    windows, live, peak, lock = [], [0], [0], threading.Lock()
    original_window, original_one = FakeBackend.evaluate_window, FakeBackend._evaluate

    def spy_window(self, requests, on_progress=None):
        windows.append([(r.bucket, r.out.name, r.attempts, r.concurrency) for r in requests])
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
    assert explore.main(["start", *start_args(tree, "--rounds", "1", "--no-canary", "--base-passes", "2",
                                              "--full-attempts", "2", "--parallel", "40")]) == 0
    run = run_dir(tree)
    base = [w for w in windows if w[0][0] == "noise"]
    assert base == [[("noise", "noise-1", 1, 20), ("noise", "noise-2", 1, 20)]]
    full = [w for w in windows if any(b == "full" for b, *_ in w)]
    assert full == [[("full", "full-1", 1, 20), ("full", "full-2", 1, 20), ("sentinel", "sentinel-1", 1, SENTINELS)]]
    assert peak[0] >= 3  # the two full calls and the sentinels were running at the same moment
    m = meta(run, "c001")
    assert m["round_shape"]["split_full"] is True and m["round_shape"]["confirm"] is False
    full_attempts = [a for a in Archive(run).attempts("c001") if a["stage"] == "full"]
    assert len(full_attempts) == 2 * len(TASKS)  # 20 tasks x 2 attempts, from full-1 and full-2
    assert {a["source"]["out"].rsplit("/", 1)[1] for a in full_attempts} == {"full-1", "full-2"}
    assert decision(run, "c001")["outcome"] == "flagged"
    assert "(2 attempts per task)" in decision(run, "c001")["summary"]
    assert read_json(run / "task_classes.json")["passes"] == 2
    audit_ok(run, capsys)
