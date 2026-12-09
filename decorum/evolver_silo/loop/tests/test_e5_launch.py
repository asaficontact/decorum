"""The real backend's launches (Q-E5-5) and kill/resume (Q-E5-6).

The free tests run evaluate.sh in a stub tree whose launcher `silo/run_silo.py` is the stand-in of
`fixtures/e5/stub_launcher.py`, so the settings of contracts/cli.md 7.2, the job folder and the process-group kill
are exercised with no model server and no Silo-Bench checkout. (The real launcher's own dry run and team runs are
`test_silo_launch.py`, marked `needs_silo_bench`.)
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from e2_helpers import RULE
from e5_support import (FIXTURE_2, REWARDS, STUB_TRIAL_COST, TASK_A, TASK_B, clean_env, copy_version, evaluate_sh,
                        load, stub_calls, stub_env, stub_tree, validate_results)

from conftest import EVOLVER

def outcomes(r: dict) -> list[tuple[int, str, str, int]]:
    return [(a["attempt"], t["task"], t["outcome"], t["infra_retries"]) for a in r["attempts"] for t in a["trials"]]


def trial_count(job: Path) -> int:
    return sum(1 for p in job.iterdir() if p.is_dir() and not p.name.startswith("."))


def wait_for(predicate, timeout: float = 60) -> None:
    end = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.1)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def tree(tmp_path) -> Path:
    return stub_tree(tmp_path)


def evaluate_in(tree: Path) -> Path:
    return tree / "decorum" / "evolver_silo" / "evaluate.sh"


# ------------------------------------------------------------------------------------------- local launches


def test_q_e5_5_local_jobs_get_the_settings_of_the_launcher_contract(tree, tmp_path):
    """One `silo/run_silo.py` job per attempt and per retry round, with the settings of cli.md 7.2 and MODE."""
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    p = evaluate_sh(evaluate_in(tree), v900, FIXTURE_2, "--backend", "local", "--allow-unlocked", "--attempts", "2",
                    "--retry-infra", "1", "--concurrency", "3", "--rule-mode", "all=describe_only",
                    "--no-manifest-write", "--out", out, env=stub_env(tmp_path, STUB_SANDBOX=TASK_B))
    assert p.returncode == 0, p.stderr
    calls = stub_calls(tmp_path)
    assert [(c["script"], c["argv"]) for c in calls] == [("run_silo.py", [])] * 4
    assert calls[0]["settings"] == {
        "VERSION": str(v900), "DATASET": str(FIXTURE_2), "CONCURRENCY": "3", "RULE_MODE": "all=describe_only",
        "JOBS_DIR": str(out / "jobs"), "JOB_NAME": "attempt-1", "MODE": "silo"}
    r = load(out / "results.json")
    validate_results(r)
    assert (r["rule_mode"], r["rule_modes"], r["concurrency"]) == ("describe_only", {RULE: "describe_only"}, 3)
    assert (r["mode"], r["backend"]) == ("silo", "local")
    # the team's model is the caller's AUTHORITY_MODEL, read back from the job's record and its trials
    assert r["models"] == {"manager": "scripted/scripted", "member": "scripted/scripted"}
    assert r["thinking"] == {"manager": "on", "member": "on"}
    summary = load(Path(r["attempts"][0]["trials"][0]["trial_dir"]) / "summary.json")
    assert summary["rule_mode"] == "describe_only" and summary["version"]["sha256"] == r["version_sha256"]
    assert r["attempts"][0]["trials"][0]["cost_usd"] == STUB_TRIAL_COST


def test_q_e5_5_the_default_rule_mode_and_the_teams_model_setting(tree, tmp_path):
    """Without `--rule-mode` a job gets `RULE_MODE=all=enforce`; the team's model and thinking setting are the
    caller's `AUTHORITY_MODEL` / `AUTHORITY_THINKING`, and a call without a model is refused before any launch."""
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    common = [v900, FIXTURE_2, "--backend", "local", "--allow-unlocked", "--no-manifest-write", "--out", out]
    p = evaluate_sh(evaluate_in(tree), *common, env=clean_env(STUB_CALLS=str(tmp_path / "calls.jsonl")))
    assert p.returncode == 2 and "AUTHORITY_MODEL must name the team's model" in p.stderr
    for extra in ({"WORKER_MODEL": "local/another"}, {"WORKER_THINKING": "off"}, {"AUTHORITY_THINKING": "high"}):
        p = evaluate_sh(evaluate_in(tree), *common, env=stub_env(tmp_path, **extra))
        assert p.returncode == 2, (extra, p.stderr)
    assert not stub_calls(tmp_path) and not out.exists()
    p = evaluate_sh(evaluate_in(tree), *common, env=stub_env(tmp_path, AUTHORITY_MODEL="local/qwen-team",
                                                             WORKER_MODEL="local/qwen-team",
                                                             AUTHORITY_THINKING="off"))
    assert p.returncode == 0, p.stderr
    assert stub_calls(tmp_path)[0]["settings"]["RULE_MODE"] == "all=enforce"
    r = load(out / "results.json")
    validate_results(r)
    assert r["models"] == {"manager": "local/qwen-team", "member": "local/qwen-team"}
    assert r["thinking"] == {"manager": "off", "member": "off"} and (r["rule_mode"], r["rule_modes"]) == ("enforce", {})


def test_q_e5_5_retry_rounds_and_task_ids(tree, tmp_path):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    p = evaluate_sh(evaluate_in(tree), v900, FIXTURE_2, "--backend", "local", "--allow-unlocked", "--attempts", "2",
                    "--retry-infra", "1", "--no-manifest-write", "--out", out,
                    env=stub_env(tmp_path, STUB_SANDBOX=TASK_B))
    assert p.returncode == 0, p.stderr
    r = load(out / "results.json")
    validate_results(r)
    assert outcomes(r) == [(1, TASK_A, "passed", 0), (1, TASK_B, "infra_error", 1),
                           (2, TASK_A, "passed", 0), (2, TASK_B, "infra_error", 1)]
    assert r["attempts"][0]["trials"][1]["infra_reason"] == "sandbox"
    jobs = [(c["settings"]["JOB_NAME"], c["settings"].get("TASK_IDS")) for c in stub_calls(tmp_path)]
    assert jobs == [("attempt-1", None), ("attempt-1-retry-1", TASK_B), ("attempt-2", None),
                    ("attempt-2-retry-1", TASK_B)]
    assert r["summary"]["infra_flagged_attempts"] == [1, 2]


def test_q_e5_5_dry_run_prints_each_launch_and_runs_the_launchers_dry_run(tree, tmp_path):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    p = evaluate_sh(evaluate_in(tree), v900, FIXTURE_2, "--backend", "local", "--tasks", f"{TASK_B},{TASK_A}",
                    "--allow-unlocked", "--attempts", "2", "--dry-run", "--out", out, env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    launches = [line for line in p.stdout.splitlines() if line.startswith("launch: ")]
    script = tree / "decorum" / "evolver_silo" / "silo" / "run_silo.py"
    assert len(launches) == 2
    for k, line in zip((1, 2), launches):  # the settings, then the interpreter evaluate.sh runs under and the launcher
        settings = (f"launch: VERSION={v900} DATASET={FIXTURE_2} TASK_IDS={TASK_B},{TASK_A} CONCURRENCY=2 "
                    f"RULE_MODE=all=enforce JOBS_DIR={out / 'jobs'} JOB_NAME=attempt-{k} MODE=silo ")
        assert line.startswith(settings) and line.endswith(f" {script}")
        python = shlex.split(line[len(settings):])[0]
        assert Path(python).name.startswith("python") and shlex.split(line[len(settings):])[1:] == [str(script)]
    assert f"job: {out / 'jobs' / 'attempt-1'}" in p.stdout  # the launcher's own dry run, passed through
    assert [c["settings"].get("DRY_RUN") for c in stub_calls(tmp_path)] == ["1", "1"]
    assert not out.exists()


def test_q_e5_5_a_launcher_that_loses_trials_is_a_crash_and_resume_runs_only_them(tree, tmp_path):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    common = [v900, FIXTURE_2, "--backend", "local", "--allow-unlocked", "--no-manifest-write", "--out", out]
    p = evaluate_sh(evaluate_in(tree), *common, env=stub_env(tmp_path, STUB_SKIP=TASK_B))
    assert p.returncode == 1 and "ended without trials" in p.stderr
    r = load(out / "results.json")
    validate_results(r)
    assert (r["complete"], outcomes(r)) == (False, [(1, TASK_A, "passed", 0)])
    p = evaluate_sh(evaluate_in(tree), *common, "--resume", env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    assert [(c["settings"]["JOB_NAME"], c["settings"].get("TASK_IDS")) for c in stub_calls(tmp_path)] == [
        ("attempt-1", None), ("attempt-1-resume-1", TASK_B)]
    assert outcomes(load(out / "results.json")) == [(1, TASK_A, "passed", 0), (1, TASK_B, "passed", 0)]


# ------------------------------------------------------------------------------------------- Q-E5-6 kill and resume


def test_q_e5_5_launcher_variables_of_the_caller_never_reach_the_job(tree, tmp_path):
    """Launcher variables of the other arms in the caller's environment (BACKEND, TASKS, N_TASKS, RULEBOOK,
    PRIME_RESUME) are dropped, so a job is only ever what evaluate.sh's own settings say."""
    out = tmp_path / "out"
    leaked = {"BACKEND": "prime", "TASKS": "x.tsv", "N_TASKS": "1", "RULEBOOK": "base-0", "PRIME_RESUME": "/x"}
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path), FIXTURE_2, "--backend", "local", "--allow-unlocked",
                    "--no-manifest-write", "--out", out, env=stub_env(tmp_path, **leaked))
    assert p.returncode == 0, p.stderr
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path / "dry"), FIXTURE_2, "--backend", "local",
                    "--allow-unlocked", "--dry-run", env=stub_env(tmp_path, **leaked))
    assert p.returncode == 0, p.stderr
    calls = stub_calls(tmp_path)
    assert [(c["script"], c["leaked"]) for c in calls] == [("run_silo.py", {})] * 2


@pytest.mark.parametrize("cap, stopped, sandbox, first", [
    (["--abort-after-invalid", "0"], "too_many_invalid", TASK_A, "infra_error")])
def test_q_e5_6_a_cap_ends_a_local_job_and_exits_3(tree, tmp_path, cap, stopped, sandbox, first):
    """--abort-after-invalid on a real backend: the launcher group is ended, results.json says why, exit 3.

    The cost cap of a local job stops the launcher's starts with the stop file instead (test_e5_stopfile.py).
    """
    out, pids = tmp_path / "out", tmp_path / "pids"
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path), FIXTURE_2, "--backend", "local", "--allow-unlocked",
                    "--no-manifest-write", "--out", out, *cap,
                    env=stub_env(tmp_path, STUB_DELAY="2", STUB_PIDS=str(pids), STUB_SANDBOX=sandbox))
    assert p.returncode == 3, p.stderr
    r = load(out / "results.json")
    validate_results(r)
    assert (r["stopped"], r["complete"]) == (stopped, False)
    assert outcomes(r) == [(1, TASK_A, first, 0)]  # TASK_B was never started
    started = [int(x) for x in pids.read_text().split()]
    wait_for(lambda: not any(alive(pid) for pid in started), timeout=10)
    assert not (out / "launcher.json").exists()


def test_q_e5_6_sigkill_then_resume_ends_the_orphaned_launcher_first(tree, tmp_path):
    """evaluate.sh killed outright leaves its launcher running; --resume ends that group before collecting."""
    v900 = copy_version(tmp_path)
    out, pids = tmp_path / "out", tmp_path / "pids"
    common = [str(v900), str(FIXTURE_2), "--backend", "local", "--allow-unlocked", "--no-manifest-write", "--out",
              str(out)]
    proc = subprocess.Popen([str(evaluate_in(tree)), *common],
                            env=stub_env(tmp_path, STUB_DELAY="3", STUB_PIDS=str(pids)),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(lambda: pids.exists() and (out / "launcher.json").exists())
    proc.kill()
    proc.wait()
    started = [int(x) for x in pids.read_text().split()]
    assert any(alive(pid) for pid in started)  # the launcher outlived evaluate.sh
    elsewhere = {"TZ": "Asia/Tokyo", "LC_ALL": "fr_FR.UTF-8", "LANG": "fr_FR.UTF-8"}  # the start time still matches
    p = evaluate_sh(evaluate_in(tree), *common, "--resume", "--dry-run", env=stub_env(tmp_path, **elsewhere))
    assert p.returncode == 2 and "still running" in p.stderr
    p = evaluate_sh(evaluate_in(tree), *common, "--resume", env=stub_env(tmp_path, **elsewhere))
    assert p.returncode == 0, p.stderr
    assert not any(alive(pid) for pid in started)
    r = load(out / "results.json")
    validate_results(r)
    assert sorted(t for _, t, _, _ in outcomes(r)) == sorted([TASK_A, TASK_B])
    runs = [p for job in (out / "jobs").iterdir() for p in job.iterdir() if p.is_dir() and not p.name.startswith(".")]
    assert len(runs) == 2  # no task ran twice
    time.sleep(4)  # had the orphan survived, it would have written its next trial by now
    assert len([p for job in (out / "jobs").iterdir() for p in job.iterdir()
                if p.is_dir() and not p.name.startswith(".")]) == 2


def test_q_e5_6_sigterm_ends_the_launcher_group_and_resume_finishes(tree, tmp_path):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    pids = tmp_path / "pids"
    common = [str(evaluate_in(tree)), str(v900), str(FIXTURE_2), "--backend", "local", "--allow-unlocked",
              "--no-manifest-write", "--out", str(out)]
    proc = subprocess.Popen(common, env=stub_env(tmp_path, STUB_DELAY="3", STUB_PIDS=str(pids)),
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    wait_for(lambda: (out / "results.json").exists() and outcomes(load(out / "results.json")))
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=30) == 1
    started = [int(x) for x in pids.read_text().split()]
    wait_for(lambda: not any(alive(pid) for pid in started), timeout=10)  # launcher and grandchild are gone
    r = load(out / "results.json")
    validate_results(r)
    assert outcomes(r) == [(1, TASK_A, "passed", 0)] and r["complete"] is False
    p = evaluate_sh(evaluate_in(tree), *common[1:], "--resume", env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    assert outcomes(load(out / "results.json")) == [(1, TASK_A, "passed", 0), (1, TASK_B, "passed", 0)]
    assert trial_count(out / "jobs" / "attempt-1") == 1 and trial_count(out / "jobs" / "attempt-1-resume-1") == 1


def test_q_e5_6_a_signal_during_the_stop_waits_until_the_group_is_ended(monkeypatch):
    """SIGTERM arriving while a job is being ended cannot cut the SIGKILL escalation short."""
    import collect

    monkeypatch.setattr(collect, "STOP_GRACE_SEC", 0.5)
    group = subprocess.Popen(["sh", "-c", "trap '' TERM; sleep 60 & wait"], start_new_session=True)
    time.sleep(0.3)

    class Interrupted(Exception):
        pass

    def handler(_signum, _frame):
        raise Interrupted

    previous = signal.signal(signal.SIGTERM, handler)
    main = threading.main_thread().ident
    threading.Timer(0.2, signal.pthread_kill, (main, signal.SIGTERM)).start()
    try:
        with pytest.raises(Interrupted):
            collect.end_group(group.pid, group)  # ignores SIGTERM: ended by SIGKILL after the grace period
            time.sleep(2)  # the held-back signal is delivered once end_group is done
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert group.returncode == -signal.SIGKILL and not collect.signal_group(group.pid, 0)


def test_q_e5_6_the_log_file_is_closed_when_a_call_ends(tmp_path, monkeypatch):
    import collect

    logs = []

    class RecordingLog(collect.Log):
        def __init__(self) -> None:
            super().__init__()
            logs.append(self)

    monkeypatch.setattr(collect, "Log", RecordingLog)
    monkeypatch.delenv("DECORUM_FAUX_REWARDS", raising=False)
    assert collect.evaluate([str(copy_version(tmp_path)), str(FIXTURE_2), "--backend", "faux", "--no-manifest-write",
                             "--out", str(tmp_path / "out")]) == 0
    assert logs and logs[0].file is None and (tmp_path / "out" / "evaluate.log").read_text()


def test_q_e5_6_process_start_ignores_the_callers_locale_and_time_zone(monkeypatch):
    import collect

    here = collect.process_start(os.getpid())
    for tz, lang in (("Asia/Tokyo", "fr_FR.UTF-8"), ("America/Los_Angeles", "de_DE.UTF-8")):
        monkeypatch.setenv("TZ", tz)
        monkeypatch.setenv("LC_ALL", lang)
        assert collect.process_start(os.getpid()) == here


@pytest.mark.parametrize("record", ['{"pgid": 0, "started": "x"}', '{"pgid": 1}', '{"pgid": "123"}',
                                    '{"pgid": true}', "not json"])
def test_q_e5_6_a_launcher_record_without_a_real_group_is_ignored_and_removed(tmp_path, monkeypatch, record):
    import collect

    signalled = []
    monkeypatch.setattr(collect, "end_group", lambda *a, **k: signalled.append(a) or True)
    (tmp_path / "launcher.json").write_text(record)
    collect.end_orphan_launcher(tmp_path, collect.Log(), dry_run=False)
    assert signalled == [] and not (tmp_path / "launcher.json").exists()


def test_q_e5_6_the_sigkill_loop_gives_up_after_a_deadline(monkeypatch):
    """A group that keeps answering (Linux zombies under a PID 1 that reaps nothing) does not hang the call."""
    import collect

    monkeypatch.setattr(collect, "STOP_GRACE_SEC", 0.3)
    monkeypatch.setattr(collect, "signal_group", lambda *a: True)
    t0 = time.monotonic()
    assert collect.end_group(999999) is False
    assert time.monotonic() - t0 < 2


def test_q_e5_6_a_launcher_is_never_left_running_without_its_record(tmp_path, monkeypatch):
    """`ps` missing (or any failure) between the start and the record ends the new group."""
    import collect

    seen = []

    def no_ps(pid):
        seen.append(pid)
        raise FileNotFoundError("ps")

    monkeypatch.setattr(collect, "process_start", no_ps)
    with pytest.raises(FileNotFoundError):
        collect.LauncherJob(["sh", "-c", "sleep 60 & wait"], dict(os.environ), tmp_path / "job",
                            tmp_path / "launcher.json", collect.Log())
    assert seen and not collect.signal_group(seen[0], 0) and not (tmp_path / "launcher.json").exists()


def test_q_e5_6_a_stop_signal_right_after_a_job_starts_ends_it(tmp_path, monkeypatch):
    import collect
    from e5_support import make_call

    call = make_call(tmp_path / "out", backend="local")
    monkeypatch.setattr(collect, "launcher_argv", lambda _call: ["sh", "-c", "sleep 60 & wait"])
    ev = collect.Evaluation(call, collect.Log())
    started = []
    real_start = collect.Evaluation.start

    def start_then_signal(self, *args):
        job = real_start(self, *args)
        started.append(job.proc.pid)
        signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)  # held back until the job is in hand
        return job

    def handler(signum, _frame):
        raise collect.Terminated(signal.Signals(signum).name)

    monkeypatch.setattr(collect.Evaluation, "start", start_then_signal)
    previous = signal.signal(signal.SIGTERM, handler)
    try:
        (tmp_path / "out").mkdir()
        with pytest.raises(collect.Terminated):
            ev.run_job(1, "attempt-1", call.tasks)
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert started and not collect.signal_group(started[0], 0)
    assert not (tmp_path / "out" / "launcher.json").exists()


def test_q_e5_6_a_second_call_on_the_same_out_folder_exits_2(tree, tmp_path):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    common = [str(v900), str(FIXTURE_2), "--backend", "local", "--allow-unlocked", "--no-manifest-write", "--out",
              str(out)]
    first = subprocess.Popen([str(evaluate_in(tree)), *common], env=stub_env(tmp_path, STUB_DELAY="2"),
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    wait_for(lambda: (out / "launcher.json").exists())
    p = evaluate_sh(evaluate_in(tree), *common, "--resume", env=stub_env(tmp_path))
    assert p.returncode == 2 and "another evaluate.sh call is running" in p.stderr
    assert first.wait(timeout=60) == 0  # the first call was not disturbed
    assert sorted(x.name for x in out.iterdir()) == ["evaluate.log", "jobs", "results.json"]
    assert len(stub_calls(tmp_path)) == 1


KILLER = r"""
import os, signal, sys
sys.path.insert(0, sys.argv[1])
import collect
where, n = sys.argv[2], int(sys.argv[3])
count = 0
def kill_on_nth():
    global count
    count += 1
    if count == n:
        os.kill(os.getpid(), signal.SIGKILL)
if where == "between-trials":
    advance = collect.FauxJob.advance
    def patched(self):
        kill_on_nth()
        advance(self)
    collect.FauxJob.advance = patched
else:
    replace = os.replace
    def patched(src, dst):
        if str(dst).endswith("results.json"):
            kill_on_nth()
        replace(src, dst)
    os.replace = patched
sys.exit(collect.main(["evaluate", *sys.argv[4:]]))
"""


@pytest.mark.parametrize("where, n", [("between-trials", 3), ("during-rename", 3), ("during-rename", 6)])
def test_q_e5_6_sigkill_then_resume_never_reruns_or_loses_a_trial(tmp_path, where, n):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    args = [str(v900), str(FIXTURE_2), "--backend", "faux", "--attempts", "2", "--retry-infra", "1",
            "--no-manifest-write", "--out", str(out)]
    env = clean_env(DECORUM_FAUX_REWARDS=str(REWARDS))
    killed = subprocess.run([sys.executable, "-c", KILLER, str(EVOLVER), where, str(n), *args], env=env,
                            capture_output=True, text=True, timeout=60)
    assert killed.returncode == -signal.SIGKILL
    r = load(out / "results.json")  # always a whole, valid file
    validate_results(r)
    assert r["complete"] is False
    stale = list(out.glob(".results.json.*.tmp"))
    assert bool(stale) == (where == "during-rename")
    on_disk = {job.name: trial_count(job) for job in (out / "jobs").iterdir()}
    p = evaluate_sh(EVOLVER / "evaluate.sh", *args, "--resume", env=env)
    assert p.returncode == 0, p.stderr
    r = load(out / "results.json")
    validate_results(r)
    assert outcomes(r) == [(1, TASK_A, "passed", 0), (1, TASK_B, "invalid", 0),
                           (2, TASK_A, "passed", 0), (2, TASK_B, "passed", 1)]
    for job, n_trials in on_disk.items():  # the trials that finished before the kill were not run again
        assert trial_count(out / "jobs" / job) == n_trials
    runs = sum(trial_count(job) for job in (out / "jobs").iterdir())
    assert runs == 5 and not list(out.glob(".results.json.*.tmp"))
