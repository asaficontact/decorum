"""Q-E2-15: the edge cases of `03` section 10, one test per row that pure code decides. The row "A hold is set"
is the loop's (WE2.9); rows whose rule another test pins say which."""

from __future__ import annotations

from fractions import Fraction

from e2_helpers import (ALWAYS, NEVER, PLAN, REMOVAL_EXPECTED, TASKS, att, base_noise, full, inputs, pattern,
                        sentinels, summ, trials)
from loop import gates
from loop import select as selection
from test_e2_check_plan import TRACES, check, plan

EX1 = {"flipt-a1", "ol-j9", "fl-1", "fl-2", "fl-3"} | set(ALWAYS) - {"vuls-c3"}


def decide(f, **kw) -> dict:
    return gates.decide(inputs(f, **kw))


def confirm(results: dict[str, str], blocks: dict[str, int] | None = None) -> gates.Trials:
    return trials("c004", "confirm", results, blocks)


def test_row_parent_without_never_task_is_exhausted():
    """No never-passed task: exhausted, not selected; every flagged version exhausted stops the run."""
    metas = [{"id": "c000", "parent": None, "status": "flagged", "outcome": None}]
    s = selection.select_parent(metas, {"c000": pattern("c000", "x", "11011")}, ["x"])
    assert (s.parent, s.reason, s.exhausted) == (None, "no_never_tasks", ["c000"])


def test_row_one_never_task():
    """One never-passed task: the plan names it (CP-2, Q-E2-7), the canary has 2 trials, and one treatment
    sentinel gives 4 parent trials."""
    assert len(gates.canary_tasks(["flipt-a1"], "vuls-c3")) == 2
    order = selection.sentinel_order(TASKS, 1)
    treatment, always, _ = selection.pick_sentinels(order, ALWAYS, ["flipt-a1"], 0)
    assert len(treatment) + len(always) == 4


def test_row_no_always_task():
    """No always-passed task: PRES-1 falls back to the highest r_p and records it; no always sentinels; ACC-3
    and ACC-4b hold trivially."""
    parent = [a for a in base_noise() if a["task"] not in ALWAYS] + [
        att("c000", t, "noise", "F" if n == 1 else "P", n=n) for t in ALWAYS for n in range(1, 6)]
    rates = selection.rates(parent, TASKS)
    assert selection.pick_preservation([], 7, "c004", rates) == ("al-01", True)  # 0.8, ties to the lowest id
    assert selection.pick_sentinels(selection.sentinel_order(TASKS, 7), [], ["flipt-a1"], 3)[1] == []
    f = full(EX1, blocks={"flipt-a1": 2})
    pairing = gates.pair(f, selection.classes(parent, [], TASKS), PLAN)
    assert pairing.lost == [] and pairing.unscored_always == []
    assert gates.acc4(["flipt-a1"], [], {"flipt-a1": ("pass", summ(1))}, PLAN["expected"])[:2] == (True, True)


def test_row_fewer_than_three_always_tasks():
    """Fewer than 3 always tasks: n = len(A), each task once."""
    order = selection.sentinel_order(TASKS, 7)
    assert sorted(selection.pick_sentinels(order, ["gin-e5", "vuls-c3"], [], 0)[1]) == ["gin-e5", "vuls-c3"]


def test_row_parent_passes_treatment_tasks_in_sentinels():
    """The parent passes a treatment task in its sentinel trial: flaky, not a fix; both passed:
    `rejected:no_qualifying_fix` (worked example 10)."""
    extra = sentinels(treatment={"flipt-a1": "P", "nodebb-b2": "P"})
    f = full(EX1 | {"nodebb-b2"} - {"fl-3"}, blocks={"flipt-a1": 2, "nodebb-b2": 2})
    d = decide(f, parent_extra=extra)
    assert {"flipt-a1", "nodebb-b2"} <= set(d["parent"]["flaky"]) and d["outcome"] == "rejected:no_qualifying_fix"


def test_row_unscored_treatment_sentinel():
    """A treatment sentinel is unscored: the task stays never-passed."""
    d = decide(full(EX1, blocks={"flipt-a1": 2}), parent_extra=sentinels(treatment={"flipt-a1": "I",
                                                                                      "nodebb-b2": "F"}),
               confirm=confirm({"flipt-a1": "P", "vuls-c3": "P"}, {"flipt-a1": 1}))
    assert "flipt-a1" in d["parent"]["never"] and d["outcome"] == "flagged"


def test_row_flagged_parent_with_two_own_attempts():
    """A flagged parent with 2 own attempts per task: never is pooled with its ancestors, always is its own
    (Q-E2-18)."""
    own = [att("c002", t, s, "P" if t in ALWAYS else "F") for t in TASKS for s in ("full", "fresh")]
    classes = selection.classes(own, base_noise(), TASKS)
    assert [t for t, c in classes.items() if c == "never"] == sorted(NEVER)
    assert sorted(t for t, c in classes.items() if c == "always") == sorted(ALWAYS)


def test_row_treatment_task_without_traced_parent_attempt():
    """A treatment task with no traced attempt of the parent itself fails CP-7 (Q-E2-17)."""
    (f,) = check(plan(), traces={"nodebb-b2": TRACES["nodebb-b2"]})
    assert f.detail == "expected_vs_parent" and "flipt-a1" in f.message


def test_row_removal_trial_without_a_team_record():
    """A removal plan and a trial whose summary holds no `team` record (the run ended before the engine counted
    anything): the count is 0, the signature holds."""
    assert gates.activation(summ(None), REMOVAL_EXPECTED) == 0
    assert gates.signature(summ(None), REMOVAL_EXPECTED)


def test_row_unscored_always_task_and_late_loss():
    """An always task unscored in the full pass is not a loss at G3.1, is re-run in the confirmation call, and a
    fail there is a late loss; a late loss making 2 losses is `too_many_losses` (worked examples 12, 13)."""
    f = full({"flipt-a1", "fl-1", "fl-2"} | set(ALWAYS) - {"gin-e5"}, infra={"gin-e5"}, blocks={"flipt-a1": 1})
    d = decide(f, confirm=confirm({"flipt-a1": "P", "gin-e5": "F"}, {"flipt-a1": 1}))
    assert d["conditions"]["c3"] == {"pass": True, "lost": ["gin-e5"]} and d["late_losses"] == ["gin-e5"]
    assert d["outcome"] == "flagged"  # one late loss only; it cannot fail twice
    d2 = decide(full(EX1 - {"gin-e5", "fl-3"} | {"qute-h8"}, infra={"gin-e5"}, blocks={"flipt-a1": 1}),
                confirm=confirm({"flipt-a1": "P", "vuls-c3": "P", "gin-e5": "F"}, {"flipt-a1": 1}))
    assert d2["outcome"] == "rejected:too_many_losses" and d2["stage"] == "decide"


def test_row_treatment_stops_being_never_during_the_round():
    """A treatment task stops being never for the parent during the round: the D-snapshot decides (worked
    example 9, Q-E2-11)."""
    rerun = [att("c000", "flipt-a1", "full", "P", n=6, for_candidate="c004")]
    d = decide(full(EX1, blocks={"flipt-a1": 2}), parent_extra=sentinels() + rerun)
    assert "flipt-a1" not in d["fixes"] and d["outcome"] == "rejected:no_qualifying_fix"


def test_row_canary_infra_voids_even_with_activation():
    """A canary trial infra-invalid after its retry: `void:canary_infra`, even with activation elsewhere."""
    c = trials("c004", "canary", {"flipt-a1": "P", "nodebb-b2": "I", "al-01": "P"}, {"flipt-a1": 3})
    d = decide(full(EX1), canary_trials=c)
    assert d["outcome"] == "void:canary_infra" and d["stage"] == "canary" and d["conditions"] is None


def test_row_treatment_tasks_unscored_in_the_full_pass():
    """All treatment tasks unscored: `void:treatment_unscored`; one unscored: decided as normal on the other."""
    d = decide(full(EX1, infra={"flipt-a1", "nodebb-b2"}))
    assert (d["outcome"], d["stage"]) == ("void:treatment_unscored", "full")
    d = decide(full(EX1, infra={"nodebb-b2"}, blocks={"flipt-a1": 2}),
               confirm=confirm({"flipt-a1": "P", "vuls-c3": "P"}, {"flipt-a1": 1}))
    assert d["outcome"] == "flagged"


def test_row_unscored_tasks_compare_on_s():
    """Up to 3 unscored tasks: ACC-1 compares on S; other unscored tasks are not re-run."""
    f = full(EX1 - {"fl-3"}, infra={"fl-3", "qute-h8", "navi-p4"}, blocks={"flipt-a1": 2})
    pairing = gates.pair(f, selection.classes(base_noise() + sentinels(), [], TASKS), PLAN)
    mean = selection.parent_mean(base_noise(), pairing.scored)
    assert len(pairing.scored) == 17 and mean == Fraction(69, 5) - Fraction(3, 5) - Fraction(3, 4) - Fraction(1, 4)
    assert gates.stage2_conditions(pairing, mean)[0] is None
    assert gates.confirm_tasks(pairing) == ["flipt-a1", "vuls-c3"]


def test_row_unscored_confirmation_trial():
    """An unscored confirmation trial is retried once; still unscored it voids unless the other trials decide:
    a lost task that fails twice decides `loss_repeated`."""
    f = full(EX1, blocks={"flipt-a1": 2})
    first = confirm({"flipt-a1": "I", "vuls-c3": "F"})
    assert decide(f, confirm=first, confirm_retry=confirm({"flipt-a1": "I"}))["outcome"] == "rejected:loss_repeated"
    first = confirm({"flipt-a1": "I", "vuls-c3": "P"})
    assert decide(f, confirm=first, confirm_retry=confirm({"flipt-a1": "I"}))["outcome"] == "void:confirm_infra"


def test_row_unscored_sentinel():
    """A sentinel trial is unscored: not a flip and not in T (Q-E2-9)."""
    r = gates.sentinel_record(sentinels(always={"vuls-c3": "I", "ansible-d4": "F", "al-01": "P"}), "c004",
                              PLAN["treatment_tasks"], ["vuls-c3", "ansible-d4", "al-01"])
    assert r["flips"] == ["ansible-d4"] and r["cumulative"]["trials"] == 2


def test_row_lost_task_that_flipped_as_sentinel():
    """A lost task that was also a sentinel that flipped is flaky in the D-snapshot: not a loss."""
    d = decide(full(EX1, blocks={"flipt-a1": 2}), parent_extra=sentinels(always={"vuls-c3": "F", "al-01": "P",
                                                                                   "al-02": "P"}),
               confirm=confirm({"flipt-a1": "P"}, {"flipt-a1": 1}))
    assert d["lost"] == [] and "vuls-c3" in d["parent"]["flaky"] and d["outcome"] == "flagged"


def test_row_fix_outside_the_plan():
    """The candidate passes a never task that is not a treatment task: a fix that adds to the total, not
    qualifying, with no confirmation trial (worked example 1)."""
    d = decide(full(EX1, blocks={"flipt-a1": 2}), confirm=confirm({"flipt-a1": "P", "vuls-c3": "P"}, {"flipt-a1": 1}))
    assert "ol-j9" in d["fixes"] and "ol-j9" not in d["qualifying_fixes"] and "ol-j9" not in d["confirm"]


def test_row_activation_in_the_canary_only():
    """Activation in the canary, none in the full pass on the fixed task: ACC-2 fails (worked example 6)."""
    d = decide(full(EX1, blocks={"flipt-a1": 0}))  # the canary showed 2 blocks by the rule on flipt-a1
    assert d["fixes"][0] == "flipt-a1" and d["outcome"] == "rejected:no_qualifying_fix"


def test_row_rule_signature_is_refused():
    """An `expected` of another surface is refused by CP-5 with detail `expected` (Q-E2-7): the rules Evolver's
    rule decision (rule, hook, effect) and the prompt Evolver's lead behaviour (spawns, commands)."""
    rule = {**PLAN, "expected": {"rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1}}
    found = check(rule)
    assert {f.detail for f in found} == {"expected"} and any("metric" in f.message for f in found)
    for lead in ({"metric": "spawns", "role": "tester", "min_count": 1},
                 {"metric": "commands", "pattern": "pytest", "min_count": 1}):
        found = check({**PLAN, "expected": lead})
        assert {f.detail for f in found} == {"expected"} and any("metric" in f.message for f in found)


def test_row_pending_fresh_pass_and_stage0_child_and_ties():
    """A flagged version with a pending fresh pass is selectable on its provisional score; a child rejected at
    stage 0 is a child for SEL-2 but never counts toward a stall; equal scores go to fewest children, then lowest
    id; a stalled top with no other version within 1.0 is kept (Q-E2-2)."""
    tasks = ["a", "b", "c"]
    attempts = {"c000": pattern("c000", "a", "11110") + pattern("c000", "b", "00000") + pattern("c000", "c", "00000"),
                "c002": [att("c002", "a", "full", "P"), att("c002", "b", "full", "P")],
                "c003": pattern("c003", "a", "11", "fresh") + pattern("c003", "b", "11", "fresh")}
    metas = [{"id": "c000", "parent": None, "status": "flagged", "outcome": None},
             {"id": "c002", "parent": "c000", "status": "flagged", "outcome": "flagged"},
             {"id": "c003", "parent": "c000", "status": "flagged", "outcome": "flagged"},
             {"id": "c004", "parent": "c002", "status": "rejected", "outcome": "rejected:no_change"},
             {"id": "c005", "parent": "c002", "status": "rejected", "outcome": "rejected:smoke_failed"}]
    s = selection.select_parent(metas, attempts, tasks)
    assert (s.parent, s.reason, s.stalled) == ("c003", "top", [])  # 2 = 2; c003 has fewer children
    metas += [{"id": "c006", "parent": "c003", "status": "rejected", "outcome": "rejected:below_parent_mean"},
              {"id": "c007", "parent": "c003", "status": "rejected", "outcome": "rejected:loss_repeated"},
              {"id": "c008", "parent": "c003", "status": "rejected", "outcome": "rejected:below_parent_mean"}]
    s = selection.select_parent(metas, attempts, tasks)
    assert (s.parent, s.reason) == ("c002", "top")  # c002: 2 children, both stage 0, not stalled
    metas += [{"id": "c009", "parent": "c002", "status": "rejected", "outcome": "rejected:fix_not_repeated"},
              {"id": "c010", "parent": "c002", "status": "rejected", "outcome": "rejected:too_many_losses"}]
    s = selection.select_parent(metas, attempts, tasks)
    assert (s.parent, s.reason) == ("c003", "all_stalled")  # c003 (3 children) is top; c000 is 1.2 below


def test_row_pilot_classes():
    """The pilot base with 3 noise passes: never is 0 of 3, always is 3 of 3."""
    attempts = pattern("c000", "a", "111") + pattern("c000", "b", "000") + pattern("c000", "c", "101")
    assert selection.classes(attempts, [], ["a", "b", "c"]) == {"a": "always", "b": "never", "c": "flaky"}


def test_row_rejected_candidates_own_classes():
    """A rejected candidate's own classes are mostly unknown (one attempt per task)."""
    own = list(full(EX1).attempts)
    classes = selection.classes(own, [], TASKS)
    assert set(classes.values()) == {"unknown"}
