"""Loop-level E2 tests of stage 2 and the fresh pass (07 section 3, E2), on the fake backend with the real gates:
Q-E2-9 (sentinels, drift trigger, parent re-run; EA-6, EA-52), Q-E2-10 (early abort), Q-E2-15 (the row "a hold is
set"), Q-E2-19 (sentinel split and drift trigger over rounds) and Q-E2-20 (fresh-only score, `fresh_pending`)."""

from __future__ import annotations

import re
from fractions import Fraction

from e2_loop_support import ALWAYS, NEVER, NO_ACTIVATION, SEED, TASKS, all_always_flip, scen, sentinel_picks, template
from loop import evolve
from loop import select as selection
from loop.archive import Archive

CRASH = {"crash_after_trials": 0, "exit_code": 1, "fail_runs": 2}


def flips(*tasks: str, cid: str = "c001") -> dict:
    return {f"host/{cid}/eval/sentinel-1": {"rule_error_on": [[t, 1] for t in tasks]}}


def concurrency(command: str) -> int:
    return int(re.search(r"--concurrency (\d+)", command).group(1))


# ------------------------------------------------------------------------------------------------- Q-E2-9
def test_q_e2_9_zero_one_and_two_flips(tmp_path, monkeypatch):
    """Q-E2-9: 0 or 1 always-sentinel flip goes on to stage 3 with no hold; 2 flips set `state.hold`
    (`sentinel_drift`) and start one parent re-run of all 20 tasks, stored under the parent with stage `full` and
    `for_candidate` set, which changes the parent's classes and score. The two stage 2 calls start in one window
    with `--concurrency` summing to at most `eval.concurrency_total`; the new cursor is the position after the
    last always-sentinel taken (SENT-2)."""
    base = template(tmp_path)
    picked = sentinel_picks(ALWAYS, 1)[0]
    order = selection.sentinel_order(TASKS, SEED)
    for n in (0, 1):
        env = base.clone(f"flips-{n}", monkeypatch, scen(calls=flips(*picked[:n])))
        assert env.evolve("run") == 0
        meta = env.meta("c001")
        assert meta["sentinel"]["flips"] == sorted(picked[:n]) and meta["sentinel"]["trigger"] is None
        assert env.state()["hold"] is None and not (env.run_dir / "host/c001/eval/parent_rerun-1").exists()
        assert env.decision("c001")["outcome"] == "flagged"
    assert env.state()["sentinel_cursor"] == {"c000": order.index(picked[-1]) + 1}
    window = [c for c in env.calls() if c["out"] in ("host/c001/eval/full-1", "host/c001/eval/sentinel-1")]
    assert sum(concurrency(c["command"]) for c in window) <= 5

    env = base.clone("flips-2", monkeypatch, scen(calls=flips(*picked[:2])))
    archive = Archive(env.run_dir)
    before = selection.score(archive.attempts("c000"), TASKS)
    data = scen(calls={**flips(*picked[:2]), "host/c001/eval/parent_rerun-1": {"rule_error_on": [[ALWAYS[5], 1]]}})
    env.set_scenario(data)
    assert env.evolve("run") == evolve.HOLD
    hold = env.state()["hold"]
    assert hold["reason"] == "sentinel_drift" and "flips" in hold["detail"]
    rerun = [a for a in archive.attempts("c000") if a["source"]["out"] == "host/c001/eval/parent_rerun-1"]
    assert len(rerun) == 20 and {(a["stage"], a["for_candidate"]) for a in rerun} == {("full", "c001")}
    assert selection.score(archive.attempts("c000"), TASKS) == before - Fraction(1, 3)  # 1, 1 and a rule error
    assert env.meta("c001")["sentinel"]["drift_rerun"] is True
    assert env.decision("c001")["parent"]["passes"] == 3  # the re-run is a score pass of the parent (SC-1)
    assert set(picked[:2]) <= set(env.decision("c001")["parent"]["flaky"])


def test_q_e2_9_unscored_sentinel_failed_sentinel_call_broken_rerun(tmp_path, monkeypatch):
    """Q-E2-9: an unscored sentinel is not a flip; a failed sentinel call records `scored: 0` and the round goes
    on; a broken parent re-run is `void:parent_rerun_infra`."""
    base = template(tmp_path)
    picked = sentinel_picks(ALWAYS, 1)[0]
    env = base.clone("unscored", monkeypatch,
                     scen(calls={"host/c001/eval/sentinel-1": {"infra_error_on": [[t, 1, 2] for t in picked[:2]]}}))
    assert env.evolve("run") == 0
    sentinel = env.meta("c001")["sentinel"]
    assert sentinel["flips"] == [] and sentinel["scored"] == 3 and sentinel["trigger"] is None

    env = base.clone("broken-call", monkeypatch, scen(calls={"host/c001/eval/sentinel-1": CRASH}))
    assert env.evolve("run") == 0
    assert env.meta("c001")["sentinel"]["scored"] == 0 and env.decision("c001")["outcome"] == "flagged"

    env = base.clone("broken-rerun", monkeypatch,
                     scen(calls={**all_always_flip(), "host/c001/eval/parent_rerun-1": CRASH}))
    assert env.evolve("run") == evolve.HOLD
    assert env.decision("c001")["outcome"] == "void:parent_rerun_infra"


# ------------------------------------------------------------------------------------------------ Q-E2-10
def test_q_e2_10_early_abort(tmp_path, monkeypatch):
    """Q-E2-10 (G2.4, G2.5): a full pass stopped with too_many_invalid after 4 rule-invalid trials is
    `rejected:full_rule_errors`; after 1 rule-invalid and 3 infra trials `void:infra_broken`; a complete pass with
    both treatment tasks unscored `void:treatment_unscored`; with one unscored the round is decided as usual on
    the other. The call carried `--abort-after-invalid 3`."""
    base = template(tmp_path)
    cases = {
        "rules": ({"rule_error_on": [[t, 1] for t in ALWAYS[:4]]}, "rejected:full_rule_errors"),
        "mixed": ({"rule_error_on": [[ALWAYS[0], 1]], "infra_error_on": [[t, 1, 2] for t in ALWAYS[1:4]]},
                  "void:infra_broken"),
        "both": ({"infra_error_on": [[t, 1, 2] for t in NEVER]}, "void:treatment_unscored"),
        "one": ({"infra_error_on": [[NEVER[0], 1, 2]]}, "flagged"),
    }
    for name, (knobs, outcome) in cases.items():
        env = base.clone(f"abort-{name}", monkeypatch, scen(calls={"host/c001/eval/full-1": knobs}))
        assert env.evolve("run") == 0
        assert env.decision("c001")["outcome"] == outcome, name
        full = next(c for c in env.calls() if c["out"] == "host/c001/eval/full-1")
        assert "--abort-after-invalid 3" in full["command"]
    assert env.decision("c001")["qualifying_fixes"] == [NEVER[1]]


# ---------------------------------------------------------------------------------------- Q-E2-15, hold row
def test_q_e2_15_a_hold_lets_the_round_finish_and_blocks_the_next(tmp_path, monkeypatch):
    """Q-E2-15 (03 section 10, "a hold is set"; EA-46): the drift hold set in a round lets that round run to
    RECORD; no new round starts (`run` exits 4, no candidate allocated) until `release-hold`, after which the
    rounds resume."""
    env = template(tmp_path, max_rounds=2).clone("hold", monkeypatch, scen(calls=flips(*ALWAYS)))
    assert env.evolve("run") == evolve.HOLD
    assert env.meta("c001")["stage"] == "done" and env.state()["current"] is None
    assert env.decision("c001")["outcome"] == "flagged" and env.meta("c001")["fresh"]["state"] == "done"
    assert env.evolve("run") == evolve.HOLD
    assert env.state()["round"] == 1 and not (env.run_dir / "candidates/c002").exists()
    assert env.evolve("release-hold", "--reason", "owner checked the provider") == 0
    assert env.evolve("run") == 0 and env.state()["round"] == 2


# ------------------------------------------------------------------------------------------------ Q-E2-19
ELEVEN = TASKS[9:]  # 11 always-passed tasks; TASKS[2:9] are flaky for the base (2 never, 7 flaky, 11 always)


def q19_scenario(**overrides) -> dict:
    """The base: 2 never, 7 flaky, 11 always. Children are rejected (below the parent's mean) after stage 2, so
    every round keeps c000 as its parent."""
    flaky = {t: {"rewards": [1, 0, 1, 0, 1]} for t in TASKS[2:9]}
    return scen({"v001-lead-base": {"p_pass": 1, "tasks": flaky}, "*": {"p_pass": 0}}, **overrides)


def test_q_e2_19_treatment_sentinels_and_the_split(tmp_path, monkeypatch):
    """Q-E2-19 (SENT-2, SENT-3): each round has 5 parent trials, 2 on the treatment tasks and 3 on rotating
    always tasks; a treatment task the parent passes as a sentinel is `flaky` in the D-snapshot and cannot be a
    fix, though the candidate is still judged on the other; a treatment result is never a flip."""
    base = template(tmp_path, data=q19_scenario())
    env = base.clone("split", monkeypatch, q19_scenario(calls={"host/c001/eval/sentinel-1": {}}))
    assert env.evolve("run") == 0
    sentinel = env.meta("c001")["sentinel"]
    assert sentinel["treatment"] == NEVER and sentinel["always"] == sentinel_picks(ELEVEN, 1)[0]
    assert sentinel["treatment_passes"] == [] and sentinel["scored"] == 5

    # The base passes NEVER[0] in its sentinel trial (call `sentinel-1` reads rewards[0]) but never in the noise
    # run: its first noise trial is infra_invalid, the other two fail.
    passing = scen({"v001-lead-base": {"tasks": {NEVER[0]: {"rewards": [1, 0, 0]}}}},
                   calls={"host/c000/eval/noise-1": {"infra_error_on": [[NEVER[0], 1, 2]]}})
    env = template(tmp_path / "pass-one", data=passing, noise={"passes": 3}).clone("pass-one", monkeypatch, passing)
    assert env.evolve("run") == 0
    sentinel, decision = env.meta("c001")["sentinel"], env.decision("c001")
    assert sentinel["treatment_passes"] == [NEVER[0]] and sentinel["flips"] == []
    assert NEVER[0] in decision["parent"]["flaky"] and decision["fixes"] == [NEVER[1]]
    assert decision["qualifying_fixes"] == [NEVER[1]] and decision["outcome"] == "flagged"


def test_q_e2_19_cumulative_rate_trigger(tmp_path, monkeypatch):
    """Q-E2-19 (G2.6): one flip in each of three rounds: after two rounds 4 of 6 (below 80%, but fewer than 9
    trials: nothing fires); in round three 6 of 9 fires the trigger `rate`, sets the hold and re-runs the parent.
    With the one flip in round three only (8 of 9) nothing fires."""
    order, cursor, always, picks = selection.sentinel_order(TASKS, SEED), 0, list(ELEVEN), []
    for _ in range(3):  # a flipped task leaves `always` (CLS-3), so the next round's picks pass over it
        _, chosen, cursor = selection.pick_sentinels(order, always, [], cursor)
        picks.append(chosen)
        always.remove(chosen[0])
    each = {f"host/c00{i + 1}/eval/sentinel-1": {"rule_error_on": [[picks[i][0], 1]]} for i in range(3)}
    base = template(tmp_path, max_rounds=3, data=q19_scenario())
    env = base.clone("rate", monkeypatch, q19_scenario(calls=each))
    assert env.evolve("run") == evolve.HOLD
    triggers = [env.meta(c)["sentinel"]["trigger"] for c in ("c001", "c002", "c003")]
    cumulative = [env.meta(c)["sentinel"]["cumulative"] for c in ("c001", "c002", "c003")]
    assert triggers == [None, None, "rate"]
    assert cumulative == [{"trials": 3, "passes": 2}, {"trials": 6, "passes": 4}, {"trials": 9, "passes": 6}]
    assert env.state()["hold"]["reason"] == "sentinel_drift" and env.meta("c003")["sentinel"]["drift_rerun"]
    assert [env.decision(c)["outcome"] for c in ("c001", "c002", "c003")] == ["rejected:below_parent_mean"] * 3

    last = sentinel_picks(ELEVEN, 3)[2][0]
    env = base.clone("rate-8-of-9", monkeypatch,
                     q19_scenario(calls={"host/c003/eval/sentinel-1": {"rule_error_on": [[last, 1]]}}))
    assert env.evolve("run") == 0
    assert env.meta("c003")["sentinel"]["cumulative"] == {"trials": 9, "passes": 8}
    assert env.meta("c003")["sentinel"]["trigger"] is None and env.state()["hold"] is None


# ------------------------------------------------------------------------------------------------ Q-E2-20
def test_q_e2_20_fresh_only_score(tmp_path, monkeypatch, capsys):
    """Q-E2-20 (SC-1, SC-2, G3.5): the flagged version's score is its fresh pass alone (19 with one rule error),
    not its stage 2 total (20) nor their mean; the base's is the mean of its noise passes; the version's classes
    use every attempt, stage 2 included."""
    env = template(tmp_path).clone("fresh", monkeypatch,
                                   scen(calls={"host/c001/eval/fresh-1": {"rule_error_on": [[ALWAYS[0], 1]]}}))
    assert env.evolve("run") == 0
    archive = Archive(env.run_dir)
    assert selection.score(archive.attempts("c001"), TASKS) == 19
    assert selection.score(archive.attempts("c000"), TASKS) == 18
    capsys.readouterr()
    assert env.evolve("status") == 0
    out = capsys.readouterr().out
    assert re.search(r"c001 v001-r1 score 19(;|$)", out, re.M) and "layout: ok" in out
    classes = selection.classes(archive.attempts("c001"), archive.attempts("c000"), TASKS)
    assert classes[ALWAYS[0]] == "flaky"  # stage 2 pass, fresh rule error


def test_q_e2_20_fresh_pending_retry_failed_and_budget(tmp_path, monkeypatch, capsys):
    """Q-E2-20 (EA-51): an infra-broken fresh pass is pending and retried exactly once before the next SELECT (a
    success makes it `done`); broken twice it is `failed`, stays flagged and is scored on what it has (marked in
    `status`); `evaluate.sh` exit 3 (max_cost) during it leaves it flagged and pending, scored on what it has, and
    stops the run with `budget`."""
    base = template(tmp_path, max_rounds=2)
    second_no_change = [{}, {"proposer": {"knobs": ["no_change"]}}]
    env = base.clone("retry-ok", monkeypatch, scen(calls={"host/c001/eval/fresh-1": CRASH}, rounds=second_no_change))
    assert env.evolve("run") == 0
    retries = [e for e in env.log() if e["event"] == "fresh"]
    assert [e["fresh"] for e in retries] == [{"state": "pending", "tries": 1}, {"state": "done", "tries": 2}]
    assert env.state()["fresh_pending"] == [] and env.meta("c001")["status"] == "flagged"

    env = base.clone("retry-failed", monkeypatch,
                     scen(calls={"host/c001/eval/fresh-1": {**CRASH, "fail_runs": 4}}, rounds=second_no_change))
    assert env.evolve("run") == 0
    assert env.meta("c001")["fresh"] == {"state": "failed", "tries": 2} and env.meta("c001")["status"] == "flagged"
    assert env.state()["fresh_pending"] == [] and "c001" in env.state()["flagged"]
    capsys.readouterr()
    env.evolve("status")
    assert "c001 v001-r1 score 20* (fresh pass failed)" in capsys.readouterr().out

    env = base.clone("budget", monkeypatch, scen(calls={"host/c001/eval/fresh-1": {
        "crash_after_trials": 5, "exit_code": 3, "stop": "max_cost"}}))
    assert env.evolve("run") == evolve.CAP
    assert env.state()["stop"]["reason"] == "budget" and env.state()["fresh_pending"] == ["c001"]
    assert env.meta("c001")["status"] == "flagged" and env.meta("c001")["fresh"]["state"] == "pending"
    archive = Archive(env.run_dir)
    assert len([a for a in archive.attempts("c001") if a["stage"] == "fresh"]) == 5
    assert selection.provisional(archive.attempts("c001"), TASKS)
