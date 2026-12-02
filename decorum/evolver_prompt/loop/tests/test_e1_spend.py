"""Q-E1-5 (caps stop spending), Q-E1-6 (a cost is never 0), Q-E1-8 (the ledger), Q-E1-12 (`raise-cap`) and
Q-E1-14 (reserves and admission): 02 section 7, EA-18 to EA-27, EA-41, EA-50, EA-51."""

from __future__ import annotations

import os

import pytest

from e1_support import ACTIVATION, NO_ACTIVATION, NEVER, TASKS, Env, config, max_cost_flags, ready, scenario
from loop import evolve
from loop.archive import Archive, ArchiveError

RESERVED = 360.0  # (3 finalists x 2 passes x 20 + 2 arms (winner, base) x 3 attempts x 20) x 1.50, fixture-20 splits
NOISE_PASSES = 2


def paid(**overrides) -> dict:
    """A local-labelled fake (02 section 6.5): trials cost $1 and a zero cost is not legal."""
    return scenario(label="local", cost_usd=1.0, **overrides)


def calls_of(env: Env, bucket: str) -> list[dict]:
    return [c for c in env.calls() if f"/eval/{bucket}-" in c["out"]]


def test_q_e1_5_a_cap_reached_before_a_round(tmp_path, monkeypatch):
    """Q-E1-5 (a), Q-E1-14: the money left covers a round but not a round plus the reserve for finalists and test:
    `stop.reason: budget`, exit 3, no candidate created."""
    noise = NOISE_PASSES * len(TASKS) * 1.0
    cfg = config(tmp_path, budget={"run_usd": RESERVED + noise + 50})
    env = ready(tmp_path, monkeypatch, cfg, paid())
    reserve = evolve.round_reserve(cfg, len(TASKS))
    assert env.state()["run_cap_usd"] - env.spend()["total_usd"] >= reserve  # the money left alone would cover it
    assert env.evolve("run") == evolve.CAP
    assert env.state()["stop"]["reason"] == "budget"
    assert sorted(p.name for p in (env.run_dir / "candidates").iterdir()) == ["c000"]


def test_q_e1_5_b_cap_reached_before_full(tmp_path, monkeypatch):
    """Q-E1-5 (b): the round is admitted, but after the session and the canary the full pass is not: void:budget,
    the run stops (exit 3)."""
    noise = NOISE_PASSES * len(TASKS) * 1.0
    env = ready(tmp_path, monkeypatch, config(tmp_path, budget={"run_usd": RESERVED + noise + 60}),
                paid(proposer={"cost_usd": 20.0}))
    assert env.evolve("run") == evolve.CAP
    assert env.decision("c001")["outcome"] == "void:budget" and env.decision("c001")["stage"] == "full"
    assert env.state()["stop"]["reason"] == "budget" and env.state()["current"] is None
    assert calls_of(env, "full") == [] and env.state()["full_passes_started"] == 0
    assert env.spend()["total_usd"] <= env.state()["run_cap_usd"]


def test_q_e1_5_c_cap_reached_inside_a_call(tmp_path, monkeypatch):
    """Q-E1-5 (c): the full pass reaches its `--max-cost-usd` (45) and stops with `max_cost`: exit 3 handled as
    void:budget; it overshoots its cap by at most one trial."""
    scen = paid(versions={"*": {"cost_usd": 3.0, "activation": ACTIVATION},
                          "v001-lead-base": {"cost_usd": 1.0, "activation": NO_ACTIVATION,
                                             "tasks": {t: {"rewards": [0, 0]} for t in NEVER}}})
    env = ready(tmp_path, monkeypatch, scen=scen)
    assert env.evolve("run") == evolve.CAP
    assert env.decision("c001")["outcome"] == "void:budget"
    assert max_cost_flags(calls_of(env, "full")) == [45.0]
    full = next(e for e in env.spend()["entries"] if e["id"] == "c001:full:1")
    assert 45.0 <= full["usd"] <= 45.0 + 3.0 and full["trials"] < len(TASKS)
    assert env.state()["stop"]["reason"] == "budget"


def test_q_e1_5_d_cap_reached_before_the_fresh_pass(tmp_path, monkeypatch, capsys):
    """Q-E1-5 (d), EA-51: the fresh pass is not admitted: the candidate stays flagged, is listed in
    state.fresh_pending, is scored on what it has (marked `*` in status) and the run stops with budget. Every
    call carried the smaller of its stage cap and the money left (the sentinel call: the money left after the
    full-pass cap); total spend stays within the caps."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, budget={"rounds_usd": 60}), paid())
    assert env.evolve("run") == evolve.CAP
    assert env.decision("c001")["outcome"] == "flagged" and env.meta("c001")["status"] == "flagged"
    assert env.state()["fresh_pending"] == ["c001"] and env.meta("c001")["fresh"] == {"state": "pending", "tries": 0}
    assert env.state()["stop"]["reason"] == "budget" and "c001" in env.state()["flagged"]
    left_at_full = 60 - 4.0 - 3.0  # rounds cap less the session and the canary
    assert max_cost_flags(calls_of(env, "canary")) == [8.0]
    assert max_cost_flags(calls_of(env, "full")) == [45.0]
    assert max_cost_flags(calls_of(env, "sentinel")) == [min(12.0, left_at_full - 45.0)]
    assert max_cost_flags(calls_of(env, "noise")) == [45.0] * NOISE_PASSES
    assert Archive(env.run_dir).spent(evolve.ROUND_BUCKETS) <= 60
    capsys.readouterr()
    env.evolve("status")
    assert "c001 v001-r1 score 20* (fresh pass pending)" in capsys.readouterr().out


def test_q_e1_6_cost_never_recorded_as_zero(tmp_path, monkeypatch, capsys):
    """Q-E1-6, EA-23 to EA-25: two trials reporting no cost on a local-labelled fake are charged the fallback as
    `estimate` and counted in `estimated_trials`; a session with no cost field and a timed-out session are
    charged `proposer.fallback_cost_usd`, logged as warnings; a direct zero charge raises; status prints the
    estimated share."""
    zero = [[TASKS[2], 1], [TASKS[3], 1]]
    scen = paid(calls={"host/c000/eval/noise-1": {"zero_cost_on": zero}},
                rounds=[{"proposer": {"knobs": ["no_cost_field", "no_change"]}},
                        {"proposer": {"knobs": ["timeout", "no_change"]}}])
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 2}), scen)
    noise = next(e for e in env.spend()["entries"] if e["id"] == "c000:noise:1")
    assert (noise["estimated_trials"], noise["trials"], noise["usd"]) == (2, 20, 18 * 1.0 + 2 * 1.5)
    attempts = Archive(env.run_dir).attempts("c000")
    estimated = {a["task"] for a in attempts if a["cost_source"] == "estimate"}
    assert estimated == {TASKS[2], TASKS[3]}
    assert all(a["cost_usd"] == 1.5 for a in attempts if a["cost_source"] == "estimate")

    assert env.evolve("run") == 0
    sessions = [e for e in env.spend()["entries"] if e["bucket"] == "proposer"]
    assert [(e["usd"], e["source"]) for e in sessions] == [(10.0, "estimate"), (10.0, "estimate")]
    warnings = [e for e in env.log() if e["event"] == "cost_estimated"]
    assert [(w["candidate"], w["level"]) for w in warnings] == [("c001", "warning"), ("c002", "warning")]
    assert env.meta("c002")["proposer"]["timed_out"] is True

    archive = Archive(env.run_dir)
    for source, usd in (("estimate", 0.0), ("cli", 0.0), ("results", -1.0)):
        with pytest.raises(ArchiveError):
            archive.charge({"id": "c002:repair:1", "bucket": "repair", "candidate": "c002", "usd": usd,
                            "source": source, "trials": 0, "estimated_trials": 0, "ref": "x"})
    capsys.readouterr()
    env.evolve("status")
    estimated_usd = 2 * 1.5 + 2 * 10.0
    assert f"estimated: ${estimated_usd:.2f} ({estimated_usd / env.spend()['total_usd']:.0%} of spend)" in \
        capsys.readouterr().out


def test_q_e1_6_faux_zero_cost_is_recorded(tmp_path, monkeypatch):
    """Q-E1-6, EA-24, 02 section 6.4: a faux call's zero trial cost is recorded as `results` with usd 0."""
    env = ready(tmp_path, monkeypatch)
    entries = [e for e in env.spend()["entries"] if e["bucket"] == "noise"]
    assert [(e["usd"], e["source"], e["estimated_trials"]) for e in entries] == [(0.0, "results", 0)] * NOISE_PASSES
    assert {a["cost_source"] for a in Archive(env.run_dir).attempts("c000")} == {"results"}


def test_q_e1_8_ledger_entry_grows_and_is_replaced(tmp_path, monkeypatch):
    """Q-E1-8, EA-18, EA-20: while a call runs its entry `c000:noise:1` is rewritten as results.json grows; the
    host is killed mid-call and the entry is there; after the resume it is replaced, not added, and the totals
    equal the sum of the entries."""
    env = Env(tmp_path, monkeypatch, scen=paid())
    assert env.evolve("init") == 0
    killed = env.evolve_proc("noise", scen=paid(kill_host_at="trial:host/c000/eval/noise-1:7"))
    assert killed.returncode == -9, killed.stderr
    entries = env.spend()["entries"]
    assert [(e["id"], e["trials"], e["usd"]) for e in entries] == [("c000:noise:1", 7, 7.0)]
    assert env.spend()["total_usd"] == 7.0
    assert env.evolve("noise") == 0
    entries = env.spend()["entries"]
    assert [(e["id"], e["trials"], e["usd"]) for e in entries] == \
        [("c000:noise:1", 20, 20.0), ("c000:noise:2", 20, 20.0)]
    spend = env.spend()
    assert spend["total_usd"] == sum(e["usd"] for e in entries) == spend["by_bucket"]["noise"]
    assert [a["source"]["job"] for a in Archive(env.run_dir).attempts("c000")].count("attempt-1") == 40


def test_q_e1_12_raise_cap(tmp_path, monkeypatch):
    """Q-E1-12, EA-50: after a budget stop, `raise-cap` raises the cap, logs it and lists it in state.cap_raises,
    and `run` goes on; without --reason, or below the spend, it exits 2 and changes nothing; a hand edit of the
    frozen config.yaml makes `run` exit 2."""
    noise = NOISE_PASSES * len(TASKS) * 1.0
    cap = RESERVED + noise + 50
    env = ready(tmp_path, monkeypatch, config(tmp_path, budget={"run_usd": cap}, stop={"max_rounds": 1}),
                paid(proposer={"knobs": ["no_change"]}))
    assert env.evolve("run") == evolve.CAP
    before = env.state()
    assert env.evolve("raise-cap", "--usd", "1500") == evolve.ENV
    assert env.evolve("raise-cap", "--usd", "1500", "--reason", "  ") == evolve.ENV
    assert env.evolve("raise-cap", "--usd", str(env.spend()["total_usd"] - 1), "--reason", "x") == evolve.ENV
    assert env.state() == before
    assert env.evolve("raise-cap", "--usd", "1500", "--reason", "owner agreed") == 0
    state = env.state()
    assert state["run_cap_usd"] == 1500 and env.spend()["caps"]["run_usd"] == 1500
    raised = state["cap_raises"]
    assert len(raised) == 1 and raised[0]["from_usd"] == cap and raised[0]["to_usd"] == 1500
    assert raised[0]["reason"] == "owner agreed" and raised[0]["at"]
    logged = [e for e in env.log() if e["event"] == "raise_cap"]
    assert len(logged) == 1 and (logged[0]["from_usd"], logged[0]["to_usd"]) == (cap, 1500)
    assert env.evolve("run") == 0  # the budget stop is cleared and the round runs
    assert env.meta("c001")["status"] == "rejected" and env.state()["stop"]["reason"] == "max_rounds"

    frozen = env.run_dir / "config.yaml"
    os.chmod(frozen, 0o644)
    frozen.write_text(frozen.read_text().replace("max_rounds: 1", "max_rounds: 5"))
    assert env.evolve("run") == evolve.ENV


def test_q_e1_14_reserves_follow_the_fallback_trial_cost(tmp_path):
    """Q-E1-14, EA-22, EA-50: every stage reserve is its planned trials times `eval.fallback_trial_cost_usd` and
    doubles with it; so does the money kept for finalists and test (450 with the full protocol's splits)."""
    planned = {"canary": 3, "full": 25, "parent_rerun": 20, "confirm": 6, "fresh": 20, "noise": 20,
               "validation": 40, "test": 90}
    for fallback in (1.5, 3.0):
        cfg = config(tmp_path, eval={"fallback_trial_cost_usd": fallback})
        for bucket, trials in planned.items():
            assert evolve.stage_reserve(cfg, bucket, trials) == trials * fallback
        assert evolve.stage_reserve(cfg, "proposer", 0) == 10.0
        assert evolve.round_reserve(cfg, 20) == 10.0 + 31 * fallback
        assert evolve.reserved_final_usd(cfg, 20, 30) == (3 * 2 * 20 + 2 * 3 * 30) * fallback  # arms winner, base
    pilot = config(tmp_path, finalists={"top_k": 1, "validation_passes": 1}, test={"attempts": 2, "arms": ["w", "b"]})
    assert evolve.reserved_final_usd(pilot, 20, 30) == 240.0


def test_q_e1_14_validation_window_per_arm_caps():
    """Q-E1-14, EA-41: with 3 finalists and money for 2.5 arm caps each call gets the smaller of the arm cap and
    the money left divided by the arms remaining, so no arm can spend another's money."""
    assert evolve.arm_caps(2.5 * 78, 78, 3) == [65.0, 65.0, 65.0]
    assert evolve.arm_caps(1000, 78, 3) == [78.0, 78.0, 78.0]
    caps = evolve.arm_caps(200, 78, 3)
    assert caps == [66.6666, 66.6667, 66.6667] and sum(caps) <= 200
