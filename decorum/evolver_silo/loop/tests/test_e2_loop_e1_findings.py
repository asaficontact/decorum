"""E1 findings carried into E2 (06 WE2.9): `raise-cap` refuses an amount that is not finite (EA-50); a kill between
the two renames of the snapshot leaves `.version.old`, restored at start-up (EA-45, EA-14); `--rounds` is never
negative (EA-9); the fresh-pass retry of EA-51 counts only calls that ended other than on the budget, and a retry
that hits the budget stops the others; the remedy of 05 XP-13 stops with reason `noise_remedy` (02 section 5.2)."""

from __future__ import annotations

import pytest

from e1_support import NEVER, TASKS, Env, config, ready, scenario
from loop import evolve
from loop.archive import Archive

RESERVED = 360.0  # finalists and test, two arms (winner, base)
NOISE_USD = 2 * len(TASKS) * 1.0


def paid(**overrides) -> dict:
    return scenario(label="local", cost_usd=1.0, **overrides)


@pytest.mark.parametrize("usd", ["nan", "inf", "-inf", "NaN"])
def test_raise_cap_refuses_an_amount_that_is_not_finite(tmp_path, monkeypatch, usd):
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    before = env.state()
    assert env.evolve("raise-cap", "--usd", usd, "--reason", "owner agreed") == evolve.ENV
    assert env.state() == before and env.spend()["caps"]["run_usd"] == before["run_cap_usd"]
    assert [e for e in env.log() if e["event"] == "raise_cap"] == []


def test_negative_rounds_is_a_usage_error(tmp_path, monkeypatch, capsys):
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run", "--rounds", "-1") == evolve.ENV
    assert "--rounds -1" in capsys.readouterr().err
    assert env.state()["round"] == 0 and env.state()["phase"] == "noise"


def test_kill_between_the_snapshot_renames_restores_the_old_version(tmp_path, monkeypatch):
    """`_snapshot` renames `version/` to `.version.old`, then `.version.tmp` to `version/`; a kill between the
    two leaves no `version/`. Start-up puts `.version.old` back, so the hash check of EA-13 holds."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run") == 0
    cdir = env.run_dir / "candidates" / "c001"
    (cdir / "version").replace(cdir / ".version.old")
    Archive(env.run_dir).update_state(stop=None)
    assert env.evolve("run") == 0
    assert (cdir / "version").is_dir() and not (cdir / ".version.old").exists()
    assert [e["candidate"] for e in env.log() if e["event"] == "snapshot_restored"] == ["c001"]


def test_fresh_pass_never_admitted_then_retried_is_try_one(tmp_path, monkeypatch):
    """EA-51: a fresh pass that was not admitted made no call; after `raise-cap` its retry is the first try, so an
    infra-broken retry leaves it pending (tries 1) with its one retry still to come, not `failed`."""
    cap = RESERVED + NOISE_USD + 60
    scen = paid(calls={"host/c001/eval/fresh-1": {"crash_after_trials": 0, "exit_code": 1, "fail_runs": 2}},
                rounds=[{}, {"proposer": {"knobs": ["no_change"]}}])
    env = ready(tmp_path, monkeypatch, config(tmp_path, budget={"run_usd": cap}, stop={"max_rounds": 2}), scen)
    assert env.evolve("run") == evolve.CAP
    assert env.meta("c001")["fresh"] == {"state": "pending", "tries": 0}
    assert env.evolve("raise-cap", "--usd", str(cap + 200), "--reason", "owner agreed") == 0
    assert env.evolve("run") == 0
    # the retry before round 2's SELECT is try 1 (infra-broken: pending, not failed); its one retry then runs
    # before the run stops with max_rounds (EA-51, review P3) and completes
    fresh = [e for e in env.log() if e["event"] == "fresh" and e["candidate"] == "c001"]
    assert [e["fresh"] for e in fresh][-2:] == [{"state": "pending", "tries": 1}, {"state": "done", "tries": 2}]
    assert env.state()["fresh_pending"] == [] and env.meta("c001")["status"] == "flagged"
    assert env.state()["stop"]["reason"] == "max_rounds"


def test_fresh_retry_stopped_by_the_budget_stops_the_others(tmp_path, monkeypatch):
    """EA-51: when the retry of one pending fresh pass is not admitted the run stops with `budget`; the other
    pending passes are not tried, and the stop is logged once."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 3}))
    assert env.evolve("run", "--rounds", "2") == 0
    archive = Archive(env.run_dir)
    assert [archive.get(c)["status"] for c in ("c001", "c002")] == ["flagged", "flagged"]
    for cid in ("c001", "c002"):  # as if both fresh passes had been infra-broken once
        archive.update(cid, fresh={"state": "pending", "tries": 1})
        (env.run_dir / "host" / cid / "eval" / "fresh-1" / "results.json").unlink()
    archive.update_state(fresh_pending=["c001", "c002"])
    real_admit = evolve.admit
    monkeypatch.setattr(evolve, "admit",
                        lambda ctx, bucket, *a: None if bucket == "fresh" else real_admit(ctx, bucket, *a))
    assert env.evolve("run") == evolve.CAP
    assert env.state()["stop"]["reason"] == "budget" and env.state()["fresh_pending"] == ["c001", "c002"]
    assert [e["candidate"] for e in env.log() if e["event"] == "fresh"][-1:] == ["c001"]
    assert sum(e["event"] == "stop" for e in env.log()) == 1
    assert env.meta("c002")["fresh"] == {"state": "pending", "tries": 1} and env.state()["round"] == 2


def test_noise_remedy_too_few_always_tasks(tmp_path, monkeypatch):
    """05 XP-13 remedy, 02 section 5.2: with fewer than 5 always-passed tasks there are no rounds and the stop
    reason is `noise_remedy` (exit 0)."""
    flaky = {t: {"rewards": [1, 0]} for t in TASKS[2:18]}
    scen = scenario(versions={"v000-silo-base": {"tasks": {**{t: {"rewards": [0, 0]} for t in NEVER}, **flaky}}})
    env = Env(tmp_path, monkeypatch, scen=scen)
    assert env.evolve("init") == 0
    assert env.evolve("noise") == evolve.HOLD  # the always_tasks health check fails
    assert env.evolve("release-hold", "--reason", "owner informed") == 0
    assert env.evolve("run") == 0
    assert env.state()["stop"]["reason"] == "noise_remedy" and env.state()["round"] == 0
