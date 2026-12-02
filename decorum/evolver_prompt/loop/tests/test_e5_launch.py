"""The real backends' launches (Q-E5-5, Q-E5-7) and kill/resume (Q-E5-6).

The free tests run evaluate.sh in a stub tree whose `run_baseline.sh` and `run_prime.py` are the stand-in launcher
of `fixtures/e5/stub_launcher.py`, so the settings of contracts/cli.md 7.2, the job folder, the Prime resume of 7.4
and the process-group kill are exercised with no Docker, Pier or Prime. The tests marked `needs_m3` / `needs_m4`
dry-launch phase 1's real launchers and are deselected until that tag.
"""

from __future__ import annotations

import json
import re
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from e5_support import (FIXTURE_2, REWARDS, TASK_A, TASK_B, TRIAL_DECISIONS_COST, clean_env, copy_version,
                        evaluate_sh, load, stub_calls, stub_env, stub_tree, validate_results)

from conftest import EVOLVER, REPO_ROOT

LAUNCHER_SETTINGS = ["VERSION", "DATASET", "TASK_IDS", "CONCURRENCY", "RULE_MODE", "JOBS_DIR", "JOB_NAME", "MODE",
                     "DRY_RUN"]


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
    return tree / "decorum" / "evolver_prompt" / "evaluate.sh"


# ------------------------------------------------------------------------------------------- local launches


def test_q_e5_5_local_jobs_get_the_six_settings(tree, tmp_path):
    """One run_baseline.sh job per attempt and per retry round, with the settings of cli.md 7.2."""
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    p = evaluate_sh(evaluate_in(tree), v900, FIXTURE_2, "--backend", "local", "--allow-unlocked", "--attempts", "2",
                    "--retry-infra", "1", "--concurrency", "3", "--rule-mode", "all=enforce", "--rule-mode",
                    "task.verify=describe_only", "--rule-mode", "task.close=describe_only", "--no-manifest-write",
                    "--out", out, env=stub_env(tmp_path, STUB_SANDBOX=TASK_B))
    assert p.returncode == 0, p.stderr
    calls = stub_calls(tmp_path)
    assert [c["argv"] for c in calls] == [[]] * 4
    assert calls[0]["settings"] == {
        "VERSION": str(v900), "DATASET": str(FIXTURE_2), "CONCURRENCY": "3",
        "RULE_MODE": "all=enforce task.verify=describe_only task.close=describe_only",
        "JOBS_DIR": str(out / "jobs"), "JOB_NAME": "attempt-1", "MODE": "forum"}
    r = load(out / "results.json")
    validate_results(r)
    want = {"task.verify": "describe_only", "task.close": "describe_only"}
    assert (r["rule_mode"], r["rule_modes"], r["concurrency"]) == ("per_rule", want, 3)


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
    script = tree / "base_forum" / "scripts" / "run_baseline.sh"
    assert launches == [
        f"launch: VERSION={v900} DATASET={FIXTURE_2} TASK_IDS={TASK_B},{TASK_A} CONCURRENCY=2 "
        f"RULE_MODE=all=enforce JOBS_DIR={out / 'jobs'} JOB_NAME=attempt-{k} MODE=forum {script}" for k in (1, 2)]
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
    """BACKEND=prime must not turn a local job into a Prime run; TASKS, N_TASKS, RULEBOOK, PRIME_RESUME are dropped."""
    out = tmp_path / "out"
    leaked = {"BACKEND": "prime", "TASKS": "x.tsv", "N_TASKS": "1", "RULEBOOK": "base-0", "PRIME_RESUME": "/x"}
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path), FIXTURE_2, "--backend", "local", "--allow-unlocked",
                    "--no-manifest-write", "--out", out, env=stub_env(tmp_path, **leaked))
    assert p.returncode == 0, p.stderr
    p = evaluate_sh(evaluate_in(tree), copy_version(tmp_path / "dry"), FIXTURE_2, "--backend", "local",
                    "--allow-unlocked", "--dry-run", env=stub_env(tmp_path, **leaked))
    assert p.returncode == 0, p.stderr
    calls = stub_calls(tmp_path)
    assert [(c["script"], c["leaked"]) for c in calls] == [("run_baseline.sh", {})] * 2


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
            ev.run_job(1, "attempt-1", call.tasks, False)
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


# ------------------------------------------------------------------------------------------- Prime (Q-E5-7)


def test_q_e5_7_prime_launch_settings_and_concurrency_default(tree, tmp_path):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    p = evaluate_sh(evaluate_in(tree), v900, FIXTURE_2, "--backend", "prime", "--allow-unlocked", "--dry-run",
                    "--tasks", f"{TASK_A},{TASK_B}", "--out", out, env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    script = tree / "base_forum" / "scripts" / "run_prime.py"
    assert p.stdout.splitlines()[0] == (
        f"launch: VERSION={v900} DATASET={FIXTURE_2} CONCURRENCY=10 RULE_MODE=all=enforce JOBS_DIR={out / 'jobs'} "
        f"JOB_NAME=attempt-1 MODE=forum {shlex.quote(sys.executable)} {script}")


def test_q_e5_7_prime_resume_uses_the_runners_own_resume(tree, tmp_path):
    """A killed Prime job is continued by `run_prime.py --resume <job>`, which runs only its missing trials."""
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    common = [str(v900), str(FIXTURE_2), "--backend", "prime", "--allow-unlocked", "--no-manifest-write", "--out",
              str(out)]
    proc = subprocess.Popen([str(evaluate_in(tree)), *common], env=stub_env(tmp_path, STUB_DELAY="3"),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(lambda: (out / "results.json").exists() and outcomes(load(out / "results.json")))
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=30) == 1
    p = evaluate_sh(evaluate_in(tree), *common, "--resume", "--dry-run", env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    job = out / "jobs" / "attempt-1"
    assert p.stdout.splitlines()[0] == f"launch: {shlex.quote(sys.executable)} " \
                                       f"{tree / 'base_forum' / 'scripts' / 'run_prime.py'} --resume {job}"
    callers = {k: "from-the-caller" for k in LAUNCHER_SETTINGS} | {"BACKEND": "local"}
    p = evaluate_sh(evaluate_in(tree), *common, "--resume", env=stub_env(tmp_path, **callers))
    assert p.returncode == 0, p.stderr
    last = stub_calls(tmp_path)[-1]
    assert (last["argv"], last["settings"], last["leaked"]) == (["--resume", str(job)], {}, {})
    r = load(out / "results.json")
    validate_results(r)
    assert outcomes(r) == [(1, TASK_A, "passed", 0), (1, TASK_B, "passed", 0)]
    assert sorted(p.name for p in (out / "jobs").iterdir()) == ["attempt-1"] and trial_count(job) == 2
    assert all(Path(t["trial_dir"]).is_dir() and t["cost_usd"] == TRIAL_DECISIONS_COST
               for t in r["attempts"][0]["trials"])


# ------------------------------------------------------------------------------------------- phase 1 launchers


def real_dry_launch(tmp_path: Path, backend: str, version: str, rule_mode: str, concurrency: int):
    dataset = REPO_ROOT / "base_forum" / "tasks" / "datasets" / "collaborators-10.json"
    a, b = load(dataset)["tasks"][:2]
    out = tmp_path / "out"
    # Prime runs under the interpreter phase 1 documents (base_forum/README.md, Prime setup: base_forum/.venv-prime,
    # the evaluate.sh default), which has run_prime.py's dependencies; set DECORUM_PRIME_PYTHON to use another one.
    p = evaluate_sh(EVOLVER / "evaluate.sh", version, dataset, "--backend", backend, "--tasks", f"{a},{b}",
                    "--concurrency", concurrency, "--rule-mode", rule_mode, "--allow-unlocked", "--dry-run", "--out",
                    out, env=clean_env())
    assert p.returncode == 0, p.stderr
    launches = [line for line in p.stdout.splitlines() if line.startswith("launch: ")]
    version_dir = REPO_ROOT / "decorum" / "versions" / version
    assert len(launches) == 1 and not out.exists()
    for setting in (f"VERSION={version_dir}", f"DATASET={dataset}", f"TASK_IDS={a},{b}",
                    f"CONCURRENCY={concurrency}", f"RULE_MODE={rule_mode}", f"JOBS_DIR={out / 'jobs'}",
                    "JOB_NAME=attempt-1"):
        assert f" {setting} " in launches[0]
    assert f"job: {out / 'jobs' / 'attempt-1'}" in p.stdout
    return p.stdout, (a, b)


def base_version() -> str:
    """The base version folder the tree holds: `v000-base0` from phase1-m3, replaced by `v000-base` (Forum v2) at
    phase1-m4."""
    return "v000-base" if (REPO_ROOT / "decorum" / "versions" / "v000-base").is_dir() else "v000-base0"


def pier_line(stdout: str) -> str:
    """The shell-quoted command that starts Pier (cli.md 7.2, `dry run`): `pier run ...` before the stop file of 7.5,
    the same arguments after the adapter's Pier entry point (`.../pier-launch run ...`) from phase1-m4."""
    return next(line for line in stdout.splitlines()
                if line.startswith("pier run") or re.match(r"\S*/pier-launch run ", line))


@pytest.mark.needs_m3
def test_q_e5_5a_dry_launch_through_run_baseline(tmp_path):
    stdout, (a, b) = real_dry_launch(tmp_path, "local", base_version(), "all=enforce", 2)
    pier = pier_line(stdout)
    assert f"-i {a}" in pier and f"-i {b}" in pier and "-n 2" in pier and "--job-name attempt-1" in pier
    assert "version=" in pier


@pytest.mark.needs_m4
def test_q_e5_5b_dry_launch_with_a_per_rule_mode(tmp_path):
    stdout, _ = real_dry_launch(tmp_path, "local", "v000-base", "task.close=describe_only", 2)
    assert "rule_mode=task.close=describe_only" in pier_line(stdout)


@pytest.mark.needs_m3
@pytest.mark.needs_prime
def test_q_e5_7_dry_launch_through_run_prime(tmp_path):
    stdout, (a, b) = real_dry_launch(tmp_path, "prime", base_version(), "all=enforce", 10)
    plan = json.loads(next(x for x in stdout.splitlines() if x.startswith("plan: "))[len("plan: "):])
    assert {"version", "dataset", "tasks", "concurrency", "rule_mode", "job"} <= set(plan)
    assert plan["tasks"] == [a, b] and plan["concurrency"] == 10
