"""Q-E2-11 and Q-E2-21 (pure part): the acceptance rule on the worked examples of `03` section 6, the nine
combinations of ACC-4 a and b, and the confirmation trials (G2.8, G3.1 to G3.4)."""

from __future__ import annotations

from fractions import Fraction

import pytest

from e2_helpers import ALWAYS, PLAN, TASKS, att, base_noise, full, inputs, sentinels, summ, trials
from loop import gates
from loop import select as selection

EX1 = {"flipt-a1", "ol-j9", "fl-1", "fl-2", "fl-3"} | set(ALWAYS) - {"vuls-c3"}   # total 15, lost vuls-c3
EX12 = {"flipt-a1", "fl-1", "fl-2", "fl-3", "qute-h8"} | set(ALWAYS) - {"gin-e5", "vuls-c3"}


def confirm(results: dict[str, str], refusals: dict[str, int] | None = None) -> gates.Trials:
    return trials("c004", "confirm", results, refusals)


def record(pairing: gates.Pairing, mean: Fraction) -> dict:
    """`meta.confirm` as the loop writes it: G3.1 first, then the record."""
    return gates.confirm_record(pairing, gates.stage2_conditions(pairing, mean)[0])


def test_q_e2_11_parent_of_the_worked_examples():
    """Q-E2-11: the parent of `03` sections 1 and 6: score (the sum of r) exactly 13.8; `qute-h8` (11-01) is
    flaky with r 0.75; noise totals 13, 14, 14, 14, 13."""
    parent = base_noise()
    tasks = sorted({a["task"] for a in parent})
    assert selection.score(parent, tasks) == Fraction(69, 5)
    assert selection.rates(parent, tasks)["qute-h8"] == Fraction(3, 4)
    totals = [sum(a["pass"] is True for a in parent if a["attempt"] == n) for n in range(1, 6)]
    assert totals == [13, 14, 14, 14, 13]  # their mean, 13.6, is not the score: two trials are unscored
    classes = selection.classes(parent, [], tasks)
    assert sum(c == "always" for c in classes.values()) == 11 and classes["qute-h8"] == "flaky"


def test_q_e2_11_example_1_flagged_and_confirm_tasks():
    """Q-E2-11 example 1: flagged; `ol-j9` is a fix but not qualifying and is not re-run; the confirmation call
    is `--tasks flipt-a1,vuls-c3`."""
    f = full(EX1, refusals={"flipt-a1": 2})
    d = gates.decide(inputs(f, confirm=confirm({"flipt-a1": "P", "vuls-c3": "P"}, {"flipt-a1": 1})))
    assert d["outcome"] == "flagged" and d["stage"] == "decide"
    assert d["full"]["total"] == 15 and d["full"]["parent_mean_on_scored"] == 13.8
    assert d["fixes"] == ["flipt-a1", "ol-j9"] and d["qualifying_fixes"] == ["flipt-a1"] and d["lost"] == ["vuls-c3"]
    assert d["confirm"] == {"flipt-a1": "pass", "vuls-c3": "pass"} and d["confirm_signature"] == {"flipt-a1": True}
    assert [d["conditions"][c]["pass"] for c in ("c1", "c2", "c3", "c4")] == [True] * 4
    assert d["summary"].startswith("Total 15 >= parent mean 13.8 on 20 scored tasks")
    pairing = gates.pair(f, selection.classes(base_noise() + sentinels(), [], f.by_task()), PLAN)
    assert record(pairing, Fraction(69, 5)) == {"tasks": ["flipt-a1", "vuls-c3"], "skipped": False,
                                                             "retry_tasks": []}


@pytest.mark.parametrize("example, confirm_results, refusals, outcome", [
    (2, {"flipt-a1": "F", "vuls-c3": "P"}, {}, "rejected:fix_not_repeated"),
    (3, {"flipt-a1": "P", "vuls-c3": "F"}, {"flipt-a1": 1}, "rejected:loss_repeated"),
    (11, {"flipt-a1": "P", "vuls-c3": "P"}, {"flipt-a1": 0}, "rejected:fix_not_repeated"),
])
def test_q_e2_11_examples_2_3_11_confirmation(example, confirm_results, refusals, outcome):
    """Q-E2-11 examples 2, 3 and 11 (a pass without the signature does not repeat the fix)."""
    d = gates.decide(inputs(full(EX1, refusals={"flipt-a1": 2}), confirm=confirm(confirm_results, refusals)))
    assert d["outcome"] == outcome, example
    assert d["qualifying_fixes"] == ["flipt-a1"] and d["lost"] == ["vuls-c3"]


@pytest.mark.parametrize("example, passed, refusals, outcome, failing, total, qualifying, lost", [
    (4, {"flipt-a1", "fl-1"} | set(ALWAYS), {"flipt-a1": 2}, "rejected:below_parent_mean", "c1", 13,
     ["flipt-a1"], []),
    (5, {"ol-j9", "tele-k1", "fl-1", "fl-2"} | set(ALWAYS), {}, "rejected:no_qualifying_fix", "c2", 15, [], []),
    (6, {"flipt-a1", "fl-1", "fl-2"} | set(ALWAYS), {"flipt-a1": 0}, "rejected:no_qualifying_fix", "c2", 14, [], []),
    (7, {"flipt-a1", "fl-1", "fl-2", "fl-3", "qute-h8"} | set(ALWAYS) - {"vuls-c3", "ansible-d4"}, {"flipt-a1": 1},
     "rejected:too_many_losses", "c3", 14, ["flipt-a1"], ["ansible-d4", "vuls-c3"]),
])
def test_q_e2_11_examples_4_to_7_no_confirmation(example, passed, refusals, outcome, failing, total, qualifying,
                                                  lost):
    """Q-E2-11 examples 4 to 7: the first failing condition decides, later ones are not evaluated, and no
    confirmation call is bought (`meta.confirm.skipped`)."""
    f = full(passed, refusals=refusals)
    d = gates.decide(inputs(f))
    assert d["outcome"] == outcome and d["confirm"] == {} and d["conditions"]["c4"]["pass"] is None, example
    assert d["full"]["total"] == total and d["qualifying_fixes"] == qualifying and sorted(d["lost"]) == lost
    order = ["c1", "c2", "c3"]
    i = order.index(failing)
    assert [d["conditions"][c]["pass"] for c in order] == [True] * i + [False] + [None] * (2 - i)
    pairing = gates.pair(f, selection.classes(base_noise() + sentinels(), [], f.by_task()), PLAN)
    assert record(pairing, Fraction(69, 5)) == {"tasks": [], "skipped": True, "retry_tasks": []}


def test_q_e2_11_example_8_unscored_confirmation_voids():
    """Q-E2-11 example 8: 14 >= 13.8 - 0.75 = 13.05 on 19 scored tasks; the fix's confirmation trial stays
    unscored after its one retry: `void:confirm_infra`."""
    f = full({"flipt-a1", "fl-1", "fl-2"} | set(ALWAYS), infra={"qute-h8"}, refusals={"flipt-a1": 1})
    first = confirm({"flipt-a1": "I"})
    assert gates.retry_tasks(first, ["flipt-a1"]) == ["flipt-a1"]
    d = gates.decide(inputs(f, confirm=first, confirm_retry=confirm({"flipt-a1": "I"})))
    assert d["full"]["parent_mean_on_scored"] == 13.05 and len(d["full"]["scored"]) == 19
    assert selection.parent_mean(base_noise(), d["full"]["scored"]) == Fraction(1305, 100)
    assert d["full"]["infra_invalid"] == ["qute-h8"] and d["lost"] == []
    assert d["confirm"] == {"flipt-a1": "unscored"} and d["confirm_signature"] == {"flipt-a1": None}
    assert d["outcome"] == "void:confirm_infra" and d["conditions"]["c4"]["pass"] is None


def test_q_e2_11_example_9_drift_rerun():
    """Q-E2-11 example 9: two always-sentinel flips fire the trigger; the parent re-run (total 11, fails
    `vuls-c3`, passes `flipt-a1`) moves the mean to 13.33 and makes `flipt-a1` flaky: no qualifying fix."""
    rerun = [att("c000", t, "full", "P" if t in set(ALWAYS) - {"vuls-c3", "ansible-d4"} | {"flipt-a1", "qute-h8"}
                 else "F", n=6, for_candidate="c004") for t in sorted({a["task"] for a in base_noise()})]
    assert sum(a["pass"] for a in rerun) == 11
    extra = sentinels(always={"vuls-c3": "F", "ansible-d4": "F", "al-01": "P"}) + rerun
    d = gates.decide(inputs(full(EX1, refusals={"flipt-a1": 2}), parent_extra=extra))
    assert d["sentinel"]["trigger"] == "flips" and d["sentinel"]["flips"] == ["ansible-d4", "vuls-c3"]
    assert selection.score(base_noise() + extra, [a["task"] for a in rerun]) == Fraction(40, 3)
    assert d["parent"]["passes"] == 6 and d["full"]["parent_mean_on_scored"] == pytest.approx(13.3333333)
    assert "flipt-a1" in d["parent"]["flaky"] and "vuls-c3" in d["parent"]["flaky"]
    assert d["fixes"] == ["ol-j9"] and d["qualifying_fixes"] == [] and d["lost"] == []
    assert d["outcome"] == "rejected:no_qualifying_fix" and "13.33" in d["summary"]


def test_q_e2_11_example_10_treatment_sentinel_pass():
    """Q-E2-11 example 10: the parent passes `flipt-a1` in its treatment sentinel, so it is flaky in the
    D-snapshot and not a fix (SENT-3)."""
    extra = sentinels(treatment={"flipt-a1": "P", "nodebb-b2": "F"})
    d = gates.decide(inputs(full(EX1, refusals={"flipt-a1": 2}), parent_extra=extra))
    assert d["sentinel"]["treatment_passes"] == ["flipt-a1"] and "flipt-a1" in d["parent"]["flaky"]
    assert d["fixes"] == ["ol-j9"] and d["outcome"] == "rejected:no_qualifying_fix"


@pytest.mark.parametrize("gin, outcome", [("F", "rejected:too_many_losses"), ("P", "flagged")])
def test_q_e2_11_examples_12_13_late_loss(gin, outcome):
    """Q-E2-11 examples 12 and 13: the always-passed `gin-e5` is unscored in the full pass (mean 12.8 on 19
    tasks) and re-run in the confirmation call; a fail there is a late loss, making 2 losses."""
    f = full(EX12, infra={"gin-e5"}, refusals={"flipt-a1": 1})
    d = gates.decide(inputs(f, confirm=confirm({"flipt-a1": "P", "vuls-c3": "P", "gin-e5": gin}, {"flipt-a1": 1})))
    assert d["full"]["total"] == 14 and d["full"]["parent_mean_on_scored"] == 12.8
    assert list(d["confirm"]) == ["flipt-a1", "vuls-c3", "gin-e5"]
    assert d["outcome"] == outcome
    assert d["late_losses"] == (["gin-e5"] if gin == "F" else [])
    assert d["lost"] == (["vuls-c3", "gin-e5"] if gin == "F" else ["vuls-c3"])


def test_q_e2_11_fresh_pass_scores_not_stage2():
    """Q-E2-11 / Q-E2-20: after example 1 the fresh pass totals 14, so score(c004) is 14, not 15 (SC-1)."""
    stage2 = list(full(EX1).attempts)
    tasks = [a["task"] for a in stage2]
    fresh = [att("c004", t, "fresh", "P" if t in EX1 - {"ol-j9"} else "F") for t in tasks]
    assert selection.score(stage2, tasks) == 15 and selection.provisional(stage2, tasks)  # scored on what it has
    assert selection.score(stage2 + fresh, tasks) == 14 and not selection.provisional(stage2 + fresh, tasks)


# ------------------------------------------------------------------------------------- ACC-4: the nine combinations

# Two qualifying fixes q1, q2 (result, refusals shown) set a; one stage 2 loss l sets b.
A_CASES = {True: {"q1": ("P", 1), "q2": ("F", 0)}, False: {"q1": ("P", 0), "q2": ("F", 0)},
           None: {"q1": ("I", 0), "q2": ("P", 0)}}
B_CASES = {True: "P", False: "F", None: "I"}
STATUS = {"P": "pass", "F": "fail", "I": "unscored"}


@pytest.mark.parametrize("a", [True, False, None])
@pytest.mark.parametrize("b", [True, False, None])
def test_q_e2_11_acc4_truth_table(a, b):
    """Q-E2-11: a false -> fix_not_repeated; else b false -> loss_repeated; both true -> flagged; otherwise
    void:confirm_infra."""
    results = {t: (STATUS[r], summ(n)) for t, (r, n) in A_CASES[a].items()}
    results["l"] = (STATUS[B_CASES[b]], summ(0))
    assert gates.acc4(["q1", "q2"], ["l"], results, PLAN["expected"])[:2] == (a, b)
    expected = ("rejected:fix_not_repeated" if a is False else "rejected:loss_repeated" if b is False
                else "flagged" if a and b else "void:confirm_infra")
    assert gates.acc4_outcome(a, b) == expected


# --------------------------------------------------------------------------------------------- Q-E2-21 (pure)


def test_q_e2_21_signature_decides_whether_the_fix_repeats():
    """Q-E2-21: a fix repeats only if its confirmation trial passed with the expected signature: 0 refusals is
    `fix_not_repeated`, 2 refusals is flagged; for a removal plan the refusal coming back is
    `fix_not_repeated`."""
    f = full(EX1, refusals={"flipt-a1": 2})
    for n, outcome in ((0, "rejected:fix_not_repeated"), (2, "flagged")):
        d = gates.decide(inputs(f, confirm=confirm({"flipt-a1": "P", "vuls-c3": "P"}, {"flipt-a1": n})))
        assert d["outcome"] == outcome and d["confirm_signature"] == {"flipt-a1": n >= 1}
    removal = {**PLAN, "expected": {"rule": "task.verify", "hook": "task.close", "effect": "refuse", "max_count": 0}}
    f = full(EX1, refusals={"flipt-a1": 0})
    back = gates.decide(inputs(f, plan=removal, confirm=confirm({"flipt-a1": "P", "vuls-c3": "P"}, {"flipt-a1": 1})))
    assert back["qualifying_fixes"] == ["flipt-a1"] and back["confirm_signature"] == {"flipt-a1": False}
    assert back["outcome"] == "rejected:fix_not_repeated"


def test_q_e2_21_confirm_tasks_retry_and_unscored():
    """Q-E2-21: the confirmation tasks are the qualifying fixes, the lost tasks and the always-passed tasks the
    full pass left unscored; an unscored trial is retried once and the retry counts; still unscored voids;
    a re-run always task that fails counts as a loss."""
    f = full(EX12, infra={"gin-e5"}, refusals={"flipt-a1": 1})
    pairing = gates.pair(f, selection.classes(base_noise() + sentinels(), [], f.by_task()), PLAN)
    meta_confirm = record(pairing, Fraction(64, 5))
    assert meta_confirm == {"tasks": ["flipt-a1", "vuls-c3", "gin-e5"], "skipped": False, "retry_tasks": []}
    first = confirm({"flipt-a1": "I", "vuls-c3": "P", "gin-e5": "P"})
    assert gates.retry_tasks(first, meta_confirm["tasks"]) == ["flipt-a1"]
    retried = gates.decide(inputs(f, confirm=first, confirm_retry=confirm({"flipt-a1": "P"}, {"flipt-a1": 1})))
    assert retried["outcome"] == "flagged" and retried["confirm"]["flipt-a1"] == "pass"
    still = gates.decide(inputs(f, confirm=first, confirm_retry=confirm({"flipt-a1": "I"})))
    assert still["outcome"] == "void:confirm_infra"
    broken = gates.decide(inputs(f, confirm=gates.Trials([], broken=True)))
    assert broken["outcome"] == "void:confirm_infra" and broken["stage"] == "confirm"


@pytest.mark.parametrize("confirm1, outcome", [
    ({"flipt-a1": "P", "vuls-c3": "P", "gin-e5": "I"}, "flagged"),
    ({"flipt-a1": "I", "vuls-c3": "F", "gin-e5": "P"}, "rejected:loss_repeated"),
    ({"flipt-a1": "I", "vuls-c3": "P", "gin-e5": "P"}, "void:confirm_infra"),
])
def test_q_e2_21_broken_retry_call_maps_its_tasks_to_unscored(confirm1, outcome):
    """Q-E2-21 / G3.2, G3.3: an infra-broken retry call (`confirm-2`) maps its tasks to unscored and ACC-4
    decides on the other trials: the fix repeated with the signature and the re-run always task unscored is
    flagged; a lost task that failed again is `loss_repeated`; only a still-open answer voids."""
    f = full(EX12, infra={"gin-e5"}, refusals={"flipt-a1": 1})
    first = confirm(confirm1, {"flipt-a1": 1})
    retry = trials("c004", "confirm", {t: "P" for t in gates.retry_tasks(first, list(confirm1))}, {"flipt-a1": 1},
                   broken=True)
    d = gates.decide(inputs(f, confirm=first, confirm_retry=retry))
    assert d["outcome"] == outcome and d["stage"] == "decide"
    assert all(d["confirm"][t] == "unscored" for t, r in confirm1.items() if r == "I")


def test_q_e2_21_broken_first_call_voids_and_missing_confirm_is_an_error():
    """G3.2: an infra-broken first confirmation call is `void:confirm_infra`; deciding without the confirmation
    trials when ACC-1 to ACC-3 hold is a usage error."""
    f = full(EX1, refusals={"flipt-a1": 2})
    assert gates.decide(inputs(f, confirm=gates.Trials([], broken=True)))["outcome"] == "void:confirm_infra"
    with pytest.raises(ValueError, match="confirmation trials"):
        gates.decide(inputs(f))


@pytest.mark.parametrize("reason, stage", [
    ("interrupted", "propose"), ("workspace_failed", "propose"), ("proposer_failed", "propose"),
    ("evidence_modified", "stage0"), ("budget", "full")])
def test_decide_host_voids(reason, stage):
    """`03` section 7: a void the host raised is recorded as such, whatever else the inputs hold."""
    d = gates.decide(gates.DecisionInputs(id="c004", parent="c000", tasks=TASKS, parent_attempts=base_noise(),
                                          ancestor_attempts=[], host_void=(reason, stage)))
    assert (d["outcome"], d["stage"], d["conditions"], d["full"]) == (f"void:{reason}", stage, None, None)


def test_decide_parent_rerun_infra():
    """G2.7: an infra-broken drift re-run of the parent is `void:parent_rerun_infra`."""
    d = gates.decide(gates.DecisionInputs(**{**inputs(full(EX1)).__dict__, "parent_rerun_broken": True}))
    assert (d["outcome"], d["stage"], d["conditions"]) == ("void:parent_rerun_infra", "parent_rerun", None)
