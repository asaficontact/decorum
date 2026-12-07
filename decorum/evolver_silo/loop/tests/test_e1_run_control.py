"""Q-E1-9 (locks, stops and start-up checks: EA-2, EA-9, EA-13, EA-15, EA-27 to EA-30) and Q-E1-13 (fingerprints
and holds: EA-46, 02 sections 5.2 and 5.16, 05 XP-13, XP-44)."""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time

from conftest import FIXTURES, LOOP_FIXTURES
from e1_support import BASE_SCENARIO, NO_ACTIVATION, NEVER, TASKS, Env, config, ready, scenario
from loop import evolve, hashes
from loop.archive import Archive
from loop.backend import EvalRequest, host_lock
from loop.fake.backend import FakeBackend
from loop.fake.scenario import Scenario
from test_e1_backend import KERNEL, stand_in_evaluate_sh, subprocess_backend, subprocess_request


def spend_and_calls(env: Env) -> tuple:
    return env.spend()["entries"], len(env.fingerprints())


def test_q_e1_9_second_run_exits_2(tmp_path, monkeypatch):
    """Q-E1-9, EA-30: while one `run` holds the run lock a second one exits 2."""
    env = ready(tmp_path, monkeypatch)
    with open(env.run_dir / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert env.evolve("run") == evolve.ENV
        assert env.evolve("noise") == evolve.ENV
    assert env.state()["round"] == 0


def test_q_e1_9_paid_windows_never_overlap_and_fake_calls_take_no_lock(tmp_path, monkeypatch):
    """Q-E1-9, EA-28: two holders of one host lock never overlap; a paid call waits for the lock; a fake call
    takes none."""
    lock = tmp_path / "evaluate.lock"
    windows = []

    def window():
        with host_lock(lock, poll_sec=0.01):
            start = time.monotonic()
            time.sleep(0.2)
            windows.append((start, time.monotonic()))

    threads = [threading.Thread(target=window) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    (a0, a1), (b0, b1) = sorted(windows)
    assert a1 <= b0

    script = stand_in_evaluate_sh(tmp_path, monkeypatch, {})
    paid = subprocess_backend(tmp_path, script, trial_margin_sec=600, poll_sec=0.1, lock_poll_sec=0.05)
    paid.lock_path = lock
    req = subprocess_request(tmp_path, FIXTURES / "v900-fixture")
    with open(lock, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        call = threading.Thread(target=paid.evaluate, args=(req,))
        call.start()
        time.sleep(0.5)
        assert call.is_alive() and not (req.out / "results.json").exists()  # waiting for the window
        fake = FakeBackend(Scenario(), tmp_path / "fake-run", kernel_sha256=KERNEL, lock_path=str(lock))
        version = FIXTURES / "v900-fixture"
        result = fake.evaluate(EvalRequest(version, LOOP_FIXTURES / "datasets" / "fixture-2.json",
                                           tmp_path / "fake-out", "canary", "c001", 3, 8.0,
                                           hashes.hash_version(version)))
        assert result.status == "complete"  # ran while the lock was held
        fcntl.flock(handle, fcntl.LOCK_UN)
    call.join(timeout=30)
    assert not call.is_alive() and (req.out / "results.json").exists()


def test_q_e1_9_init_refusals_leave_nothing(tmp_path, monkeypatch):
    """Q-E1-9, EA-9, EA-33, EA-39, EA-48, EA-52, EA-53: `init` exits 2, leaving no run folder, when kernel.lock is
    missing, a version of the run's slug exists (in this arm's `versions/`, or in `decorum/versions/`), the
    concurrency values exceed the total, the isolation level is below container without the owner's acceptance, or
    the dry-run pre-flight fails."""
    env = Env(tmp_path, monkeypatch)
    lock = env.tree / "decorum" / "evolver" / "kernel.lock"
    own, shared = env.tree / "decorum/evolver_silo/versions/v007-r1", env.tree / "decorum/versions/v007-r1"
    cases = [
        (lambda: lock.rename(lock.with_suffix(".away")), lambda: lock.with_suffix(".away").rename(lock), None),
        (own.mkdir, own.rmdir, None),
        (lambda: shared.mkdir(parents=True), shared.rmdir, None),
        (None, None, config(tmp_path, eval={"concurrency_sentinel": 2})),
        (None, None, config(tmp_path, proposer={"isolation_level": "host_user"})),
    ]
    for before, after, cfg in cases:
        if before:
            before()
        if cfg:
            env.config_path.write_text(json.dumps(cfg))
        assert env.evolve("init") == evolve.ENV and not env.run_dir.exists()
        if after:
            after()
        env.config_path.write_text(json.dumps(config(tmp_path)))
    env.set_scenario(scenario(dry_run={"exit": 2}))
    assert env.evolve("init") == evolve.ENV and not env.run_dir.exists()
    env.set_scenario(scenario())
    assert env.evolve("init") == 0 and env.run_dir.is_dir()


def test_q_e1_9_stops(tmp_path, monkeypatch):
    """Q-E1-9, EA-2, EA-27: `max_full_passes`, `max_rounds` and a STOP file each write state.stop with their
    reason and leave no candidate in progress; six rejections in a row do not stop the run."""
    rejected = scenario(versions={**BASE_SCENARIO["versions"], "*": {"activation": NO_ACTIVATION}})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 7}), rejected, run="rejections")
    assert env.evolve("run") == 0
    assert [env.meta(f"c{i:03d}")["outcome"] for i in range(1, 8)] == ["rejected:canary_no_activation"] * 7
    assert env.state()["stop"]["reason"] == "max_rounds" and env.state()["current"] is None

    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_full_passes": 1}), run="full-passes")
    assert env.evolve("run") == 0
    assert env.state()["stop"]["reason"] == "max_full_passes" and env.state()["round"] == 1
    assert env.state()["full_passes_started"] == 1 and env.state()["current"] is None

    env = ready(tmp_path, monkeypatch, run="stop-file")
    (env.run_dir / "STOP").write_text("")
    assert env.evolve("run") == 0
    assert env.state()["stop"]["reason"] == "stop_file" and env.state()["round"] == 0


def test_q_e1_9_stop_file_inside_a_round_pauses_before_a_paid_state(tmp_path, monkeypatch):
    """EA-13: a STOP file found inside a round pauses it before its next paid state, leaving it resumable."""
    scen = scenario(calls={"host/c001/eval/canary-1": {"crash_after_trials": 0, "exit_code": 2}})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scen)
    assert env.evolve("run") == evolve.ENV
    (env.run_dir / "STOP").write_text("")
    entries, calls = spend_and_calls(env)
    assert env.evolve("run") == 0
    assert spend_and_calls(env) == (entries, calls) and env.state()["stop"] is None
    assert env.meta("c001")["stage"] == "canary" and env.state()["current"] == "c001"
    (env.run_dir / "STOP").unlink()
    assert env.evolve("run") == 0
    assert env.decision("c001")["outcome"] == "flagged" and env.state()["stop"]["reason"] == "max_rounds"


def test_q_e1_9_start_up_checks_exit_2_before_any_paid_state(tmp_path, monkeypatch):
    """Q-E1-9, EA-13, EA-15, 02 section 5.1: an edited run config.yaml, a meta.json that contradicts
    state.flagged and a changed stand-in kernel.lock each make `run` exit 2 before any paid state."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run") == 0
    archive = Archive(env.run_dir)
    archive.update_state(stop=None)
    baseline = spend_and_calls(env)

    frozen = env.run_dir / "config.yaml"
    text = frozen.read_text()
    os.chmod(frozen, 0o644)
    frozen.write_text(text.replace("max_rounds: 1", "max_rounds: 2"))
    assert env.evolve("run") == evolve.ENV
    frozen.write_text(text)

    meta = archive.get("c001")
    archive.update("c001", status="rejected")
    assert env.evolve("run") == evolve.ENV
    archive.update("c001", status=meta["status"])

    lock = env.tree / "decorum" / "evolver" / "kernel.lock"
    original = lock.read_text()
    lock.write_text(original.replace(json.loads(original)["kernel_sha256"], "0" * 64))
    assert env.evolve("run") == evolve.ENV
    lock.write_text(original)
    assert spend_and_calls(env) == baseline and env.state()["round"] == 1


def test_q_e1_9_changed_archived_parent_version_exits_2(tmp_path, monkeypatch):
    """Q-E1-9, EA-13: the archived version of the parent changed after it was recorded: exit 2 before the
    proposer session, nothing charged."""
    env = ready(tmp_path, monkeypatch)
    baseline = spend_and_calls(env)
    rulebook = env.run_dir / "candidates" / "c000" / "version" / "rulebook.py"
    rulebook.write_text(rulebook.read_text() + "\n# edited\n")
    assert env.evolve("run") == evolve.ENV
    assert spend_and_calls(env) == baseline and env.meta("c001")["stage"] == "propose"


def models(change_at: int) -> list:
    return [[i, ["m-b" if i == change_at else "m-a"]] for i in range(1, 15)]


def test_q_e1_13_model_change_sets_a_hold(tmp_path, monkeypatch, capsys):
    """Q-E1-13, EA-46, 02 section 5.16: one fingerprint line per evaluate.sh call with the requested and returned
    model ids, backend and times; the fourth call returns another model id: state.hold model_changed, the state
    in progress finishes, no further paid state or round starts (`run` exits 4 and names the hold);
    `release-hold` without a reason exits 2, with one it clears the hold, logs it, and `run` goes on."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario(models_returned=models(4)))
    assert env.state()["models_baseline"] == ["m-a"]
    capsys.readouterr()
    assert env.evolve("run") == evolve.HOLD
    assert "model_changed" in capsys.readouterr().err
    lines = env.fingerprints()
    assert [f["out"] for f in lines] == ["host/c000/eval/noise-1", "host/c000/eval/noise-2",
                                         "host/c001/eval/canary-1", "host/c001/eval/full-1",
                                         "host/c001/eval/sentinel-1"]
    assert [f["model_changed"] for f in lines] == [False, False, False, True, False]
    assert all(f["backend"] == "faux" and f["started_at"] and f["ended_at"] and f["models_requested"]
               and f["thinking_levels"] for f in lines)
    hold = env.state()["hold"]
    assert hold["reason"] == "model_changed" and "full-1" in hold["detail"]
    assert env.meta("c001")["sentinel"] is not None  # the full state finished
    assert env.meta("c001")["stage"] == "confirm" and env.meta("c001")["status"] == "in_progress"
    assert env.evolve("run") == evolve.HOLD and len(env.fingerprints()) == 5

    assert env.evolve("release-hold") == evolve.ENV
    assert env.state()["hold"] is not None
    assert env.evolve("release-hold", "--reason", "provider confirmed the snapshot") == 0
    state = env.state()
    assert state["hold"] is None
    assert state["holds_released"][0]["reason"] == "model_changed"
    assert state["holds_released"][0]["release_reason"] == "provider confirmed the snapshot"
    assert [e["event"] for e in env.log()].count("hold_released") == 1
    assert env.evolve("run") == 0
    assert env.meta("c001")["fresh"]["state"] == "done" and env.state()["stop"]["reason"] == "max_rounds"


def test_q_e1_13_failed_noise_health_check_holds_the_rounds(tmp_path, monkeypatch):
    """Q-E1-13, 05 XP-13: a noise pass with 15% infrastructure errors after the retry fails the health check:
    state.hold noise_health, `noise` and `run` exit 4; after release-hold the rounds start."""
    infra = [[t, 1, 2] for t in TASKS[2:5]]
    env = Env(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
              scenario(calls={"host/c000/eval/noise-1": {"infra_error_on": infra}}))
    assert env.evolve("init") == 0
    assert env.evolve("noise") == evolve.HOLD
    classes = json.loads((env.run_dir / "task_classes.json").read_text())
    assert classes["infra_rate_per_pass"] == [0.15, 0.0] and classes["health"]["passed"] is False
    assert env.state()["hold"]["reason"] == "noise_health"
    assert env.evolve("run") == evolve.HOLD and env.state()["round"] == 0
    assert env.evolve("release-hold", "--reason", "owner accepted the infra rate") == 0
    assert env.evolve("run") == 0 and env.state()["round"] == 1


def test_q_e1_13_too_few_never_tasks_means_no_rounds(tmp_path, monkeypatch):
    """Q-E1-13, 05 XP-13: with fewer than 2 never-passed tasks the health check fails, and even after a release
    the run starts no round: the base is the result, so `run` records the stop `noise_remedy` (02 section 5.2)
    and exits 0, which lets `finalists` start later (EA-9)."""
    one_never = scenario(versions={"v000-silo-base": {"tasks": {NEVER[0]: {"rewards": [0, 0]}}}})
    env = Env(tmp_path, monkeypatch, scen=one_never)
    assert env.evolve("init") == 0
    assert env.evolve("noise") == evolve.HOLD
    assert env.evolve("run") == evolve.HOLD
    assert env.evolve("release-hold", "--reason", "owner informed") == 0
    assert env.evolve("run") == 0
    assert env.state()["stop"]["reason"] == "noise_remedy"
    assert env.evolve("run") == 0
    assert env.state()["round"] == 0 and sorted(p.name for p in (env.run_dir / "candidates").iterdir()) == ["c000"]
