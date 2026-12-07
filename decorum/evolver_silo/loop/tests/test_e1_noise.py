"""Q-E1-11: the noise run killed and resumed (EA-49, EA-45, 05 XP-11, the noise rows of the crash and exit-code
tables of 02 section 4 and EA-17)."""

from __future__ import annotations

import json

import pytest

from e1_support import TASKS, Env, config, scenario, snapshot
from loop import evolve

PASSES = 5


def five_passes(root, run: str, scen: dict | None = None) -> Env:
    return Env(root, None, config(root, noise={"passes": PASSES}), scen or scenario(), run=run)


def run_ok(env: Env, *args: str, scen: dict | None = None):
    done = env.evolve_proc(*args, scen=scen)
    assert done.returncode == 0, done.stderr
    return done


@pytest.fixture(scope="module")
def uninterrupted(tmp_path_factory):
    root = tmp_path_factory.mktemp("noise")
    env = five_passes(root, "whole")
    run_ok(env, "init", "--config", str(env.config_path))
    run_ok(env, "noise")
    return root, env


def comparable(env: Env) -> dict:
    """The run folder outside host/, without the run id (the cases are runs of other names)."""
    files = snapshot(env.run_dir)
    state = json.loads(files.pop("state.json"))
    state.pop("run_id")
    return {**files, "state.json": state}


@pytest.mark.parametrize("point,repeated", [
    ("trial:host/c000/eval/noise-2:5", ["host/c000/eval/noise-2"]),  # (a) inside call 2
    ("noise:3:after_marker", []),  # (b) between calls 3 and 4
    ("noise:before_task_classes", []),  # (c) after call 5, before task_classes.json
])
def test_q_e1_11_noise_killed_and_resumed(uninterrupted, point, repeated):
    """Q-E1-11: five separate one-pass calls, each with --attempts 1 --abort-after-invalid 3. Killed inside call
    2, only call 2 is re-entered, with --resume, and no finished trial runs again; killed between calls 3 and 4,
    calls 1 to 3 are not repeated; killed before task_classes.json, only that file is written. Five ledger
    entries, none doubled; the run folder equals the uninterrupted run's."""
    root, whole = uninterrupted
    case = five_passes(root, point.split(":")[0] + "-" + point.split(":")[-1].replace("_", "-"))
    run_ok(case, "init", "--config", str(case.config_path))
    killed = case.evolve_proc("noise", scen={**scenario(), "kill_host_at": point})
    assert killed.returncode == -9, killed.stderr
    finished = {c["out"] for c in case.calls()}  # calls that ended before the kill (a killed call logs nothing)
    calls_before = len(case.calls())
    run_ok(case, "noise")
    after = case.calls()[calls_before:]
    assert [c["out"] for c in after if c["command"].endswith("--resume")] == repeated
    assert not finished & {c["out"] for c in after}
    for call in case.calls():
        assert "--attempts 1" in call["command"] and "--abort-after-invalid 3" in call["command"]
    noise = sorted({c["out"] for c in case.calls()})
    assert noise == [f"host/c000/eval/noise-{n}" for n in range(1, PASSES + 1)]
    trial_folders = list(case.run_dir.glob("host/c000/eval/noise-*/jobs/*/*/config.json"))
    assert len(trial_folders) == PASSES * len(TASKS)  # no finished trial ran again
    assert [e["id"] for e in case.spend()["entries"]] == [f"c000:noise:{n}" for n in range(1, PASSES + 1)]
    assert comparable(case) == comparable(whole)


def test_q_e1_11_noise_call_stopped_by_invalid_trials_or_a_cap(tmp_path, monkeypatch):
    """Q-E1-11, EA-17 noise rows: a call that stops with too_many_invalid sets the hold noise_health and `noise`
    exits 4 without starting the next pass; a call stopped by its cost cap exits 3 with stop.reason budget and
    no candidate is void."""
    invalid = [[t, 1, 5] for t in TASKS[2:6]]  # the fake's trials are never rule_invalid: four infra errors (> 3)
    env = Env(tmp_path, monkeypatch, config(tmp_path, noise={"passes": PASSES}),
              scenario(calls={"host/c000/eval/noise-2": {"infra_error_on": invalid}}), run="invalid")
    assert env.evolve("init") == 0
    assert env.evolve("noise") == evolve.HOLD
    assert env.state()["hold"]["reason"] == "noise_health"
    assert [c["out"] for c in env.calls()] == ["host/c000/eval/noise-1", "host/c000/eval/noise-2"]
    assert env.calls()[-1]["status"] == "too_many_invalid"
    assert not (env.run_dir / "task_classes.json").exists()

    capped = Env(tmp_path, monkeypatch, config(tmp_path, noise={"passes": PASSES}),
                 scenario(label="local", cost_usd=3.0), run="capped")
    assert capped.evolve("init") == 0
    assert capped.evolve("noise") == evolve.CAP
    assert capped.state()["stop"]["reason"] == "budget"
    assert capped.calls()[-1]["status"] == "max_cost" and len(capped.calls()) == 1
    assert sorted(p.name for p in (capped.run_dir / "candidates").iterdir()) == ["c000"]
