"""Q-E2-7, Q-E2-17 and Q-E2-18 (CP-3) on the Silo-Bench surface: the check plan, CP-1 to CP-7 (`03` section 3; `07`
section 6.3), with a behaviour signature as `expected` (docs/PRDs/evolver-silo/PLAN.md section 5): CP-4 is "the
child changed a file of the run's arm" (`rulebook.py`, `wiring.json`), CP-5 `behaviour.problems`, CP-7 counts the
signature on the parent's traced trials."""

from __future__ import annotations

import pytest

from e2_helpers import CHAIN, PLAN, REMOVAL_EXPECTED, RULEBOOK, SILO_BASE, TASKS, WIRING, att, base_noise, pattern, \
    rule_text, summ
from loop import gates
from loop import select as selection

BASE = {RULEBOOK: (SILO_BASE / RULEBOOK).read_bytes(), WIRING: (SILO_BASE / WIRING).read_bytes(),
        "manifest.json": b"{}"}
GOOD = {**BASE, RULEBOOK: BASE[RULEBOOK] + rule_text().encode()}  # the rule the plan of the worked examples expects
REWIRED = {**BASE, WIRING: CHAIN.encode()}
CLASSES = selection.classes(base_noise(), [], TASKS)
TRACES = {t: [(f"c000/{t}/attempt-{n}", summ(0)) for n in range(1, 6)] for t in ("flipt-a1", "nodebb-b2")}


def check(plan: object, *, classes=CLASSES, parent=BASE, child=GOOD, traces=TRACES,
          evolve=TASKS, arm: str | None = None) -> list[gates.Finding]:
    return gates.validate_check_plan(plan, classes=classes, evolve_tasks=evolve, parent_files=parent,
                                     child_files=child, parent_traces=traces, editable=gates.editable(arm))


def plan(tasks=None, **expected) -> dict:
    """The plan of the worked examples, with treatment tasks and `expected` keys replaced (None removes one)."""
    exp = {k: v for k, v in {**PLAN["expected"], **expected}.items() if v is not None}
    return {**PLAN, "treatment_tasks": PLAN["treatment_tasks"] if tasks is None else tasks, "expected": exp}


def details(findings: list[gates.Finding]) -> list[str]:
    assert all(f.code == "check_plan_invalid" and f.id == "G0.8" for f in findings)
    assert all(f.message.startswith(f"{f.detail}: ") for f in findings)
    return [f.detail for f in findings]


def test_q_e2_7_valid_plan_passes():
    """Q-E2-7: the plan of the worked examples is valid against their parent; so are a wiring signature (the
    parent's traces show no message blocked by the wiring) and an actions signature above the parent's count."""
    assert check(plan()) == []
    wiring = {**PLAN, "expected": {"metric": "wiring_blocks", "from": 0, "to": 3, "min_count": 1}}
    assert check(wiring, child=REWIRED) == []
    actions = {**PLAN, "expected": {"metric": "actions", "action": "read", "min_count": 11}}
    assert check(actions) == []


@pytest.mark.parametrize("bad, detail", [
    ({**PLAN, "preservation_task": "vuls-c3"}, "shape"),
    ([PLAN], "shape"),
    ({**PLAN, "treatment_tasks": "flipt-a1"}, "shape"),
    ({**PLAN, "expected": ["rule_blocks"]}, "shape"),
    (plan(["flipt-a1"]), "treatment_tasks"),
    (plan(["flipt-a1", "flipt-a1"]), "treatment_tasks"),
    (plan(["flipt-a1", "zz-not-evolve"]), "treatment_tasks"),
    (plan(min_count=None), "expected"),                                                     # no bound
    (plan(max_count=0), "expected"),                                                        # both bounds
    ({**PLAN, "expected": {"metric": "decisions", "min_count": 1}}, "expected"),
    (plan(min_count=0), "expected"),
    (plan(min_count=1.5), "expected"),
    (plan(min_count=True), "expected"),
    (plan(rule=""), "expected"),
    (plan(rule="task.verify"), "expected"),                               # a rule key of the kernel, not a rule name
    (plan(action="finalize"), "expected"),                                # a key of another metric
    (plan(hook="task.close"), "expected"),                                # a rule-surface key
    ({**PLAN, "expected": {"metric": "spawns", "min_count": 1}}, "expected"),            # the lead surface's metric
    ({**PLAN, "expected": {"metric": "messages", "from": 2, "to": 2, "min_count": 1}}, "expected"),
    ({**PLAN, "expected": {"metric": "wiring_blocks", "from": "0", "min_count": 1}}, "expected"),
    ({**PLAN, "expected": {"metric": "actions", "action": "think", "min_count": 1}}, "expected"),
    ({**PLAN, "rationale": ""}, "text"),
    ({**PLAN, "rationale": "   "}, "text"),
    ({**PLAN, "expected_effect": "x" * 2001}, "text"),
])
def test_q_e2_7_each_case_gives_its_detail(bad, detail):
    """Q-E2-7 / `07` section 6.3: each case is `check_plan_invalid` with its detail code."""
    assert details(check(bad)) == [detail]


@pytest.mark.parametrize("child, arm, needle", [
    (BASE, None, "did not change rulebook.py or wiring.json"),
    ({**BASE, "manifest.json": b'{"changes": []}'}, "both", "did not change rulebook.py or wiring.json"),
    (REWIRED, "rules", "did not change rulebook.py"),      # the wiring changed, which is not this run's file
    (GOOD, "topology", "did not change wiring.json"),
])
def test_q_e2_7_cp4_a_file_of_the_arm_must_change(child, arm, needle):
    """CP-4: the child changed a file of the run's arm (an unchanged surface, or a change of the other arm's file
    only, fails `surface_not_changed`)."""
    (f,) = check(plan(), child=child, arm=arm)
    assert f.detail == "surface_not_changed" and f.message.endswith(needle)


def test_q_e2_7_cp4_passes_when_the_arms_file_changed():
    """CP-4: each arm accepts a change of its own file; `both` accepts either, and a change of both."""
    assert check(plan(), child=GOOD, arm="rules") == []
    assert check(plan(), child=REWIRED, arm="topology") == []
    assert check(plan(), child={**GOOD, WIRING: REWIRED[WIRING]}, arm="both") == []


@pytest.mark.parametrize("count", [1, 2])
def test_q_e2_17_removal_form_needs_max_count_0(count):
    """Q-E2-17 (h): a removal with `max_count` other than 0 fails CP-5 (`expected`)."""
    bad = {**PLAN, "expected": {**REMOVAL_EXPECTED, "max_count": count}}
    blocking = {t: [(f"c000/{t}/attempt-1", summ(1))] for t in ("flipt-a1", "nodebb-b2")}
    assert details(check(bad, traces=blocking)) == ["expected"]


@pytest.mark.parametrize("task, cls", [("qute-h8", "flaky"), ("vuls-c3", "always"), ("new-z9", "unknown")])
def test_q_e2_7_treatment_not_never_names_the_class(task, cls):
    """Q-E2-7: a flaky (3 of 4), always or unknown treatment task fails CP-3 and the message names the class."""
    (f,) = check(plan(["flipt-a1", task]), classes={**CLASSES, "new-z9": "unknown"}, evolve=[*TASKS, "new-z9"],
                 traces={**TRACES, task: TRACES["flipt-a1"]})
    assert f.detail == "treatment_not_never" and f"is {cls} for the parent" in f.message


def test_q_e2_7_one_never_task():
    """Q-E2-7 / `03` section 10: with one never task a one-task plan passes and a two-task plan fails CP-2."""
    one = {t: ("flaky" if c == "never" and t != "flipt-a1" else c) for t, c in CLASSES.items()}
    assert check(plan(["flipt-a1"]), classes=one) == []
    assert details(check(plan(), classes=one)) == ["treatment_tasks", "treatment_not_never"]


def test_q_e2_18_ancestor_pass_refuses_the_task():
    """Q-E2-18: for parent c002, `ol-j9` (c000 passed it once) is not never-passed: CP-3 names its class."""
    base = [a for a in base_noise() if a["task"] != "ol-j9"] + pattern("c000", "ol-j9", "00100")
    own = [att("c002", t, s, "F") for t in ("ol-j9", "tele-k1") for s in ("full", "fresh")]
    classes = selection.classes(own, base, TASKS)
    traces = {t: [("c002/x/attempt-1", summ(0))] for t in ("ol-j9", "tele-k1")}
    (f,) = check(plan(["ol-j9", "tele-k1"]), classes=classes, traces=traces)
    assert f.detail == "treatment_not_never" and "ol-j9 is flaky" in f.message


# ------------------------------------------------------------------------------------------- Q-E2-17: the forms

def traces(nodebb: list[int]) -> dict:
    return {"flipt-a1": [("c000/flipt-a1/attempt-1", summ(1)), ("c000/flipt-a1/attempt-2", summ(2))],
            "nodebb-b2": [(f"c000/nodebb-b2/attempt-{i}", summ(n)) for i, n in enumerate(nodebb, 1)]}


def test_q_e2_17_forms_and_cp7():
    """Q-E2-17: (a) appearance with parent count 0 everywhere passes; (b) a parent count of 1 in one traced
    attempt on `nodebb-b2` fails CP-7 naming the task, attempt and count; (c) removal with the behaviour in every
    traced parent attempt passes; (d) a parent count of 0 in one attempt fails the removal condition."""
    assert check(plan(), traces={t: [(f"{t}/1", summ(0))] for t in ("flipt-a1", "nodebb-b2")}) == []      # (a)
    (b,) = check(plan(), traces={"flipt-a1": [("a/1", summ(0))], "nodebb-b2": [("c000/nodebb-b2/attempt-2", summ(1))]})
    assert b.detail == "expected_vs_parent" and "nodebb-b2" in b.message and "attempt-2" in b.message \
        and "count 1" in b.message
    removal = {**PLAN, "expected": REMOVAL_EXPECTED}
    assert gates.form(removal["expected"]) == "removal"
    assert check(removal, traces=traces([1, 3])) == []                                                     # (c)
    (d,) = check(removal, traces=traces([1, 0]))                                                           # (d)
    assert d.detail == "expected_vs_parent" and "nodebb-b2" in d.message and "count 0" in d.message


def test_q_e2_17_cp7_count_and_missing_traces():
    """Q-E2-17 / `03` section 3 example: a behaviour the parent already shows twice fails CP-7 with `min_count` 1
    and passes with `min_count` 3; a treatment task with no traced parent attempt fails CP-7."""
    two = {"flipt-a1": [("c000/flipt-a1/attempt-1", summ(2))], "nodebb-b2": TRACES["nodebb-b2"]}
    assert details(check(plan(), traces=two)) == ["expected_vs_parent"]
    assert check(plan(min_count=3), traces=two) == []
    (f,) = check(plan(), traces={"flipt-a1": TRACES["flipt-a1"]})
    assert f.detail == "expected_vs_parent" and "no traced attempt" in f.message


def test_q_e2_17_cp7_reads_the_rule_and_the_pair_of_the_signature():
    """CP-7 counts the signature itself: blocks by another rule, or messages the wiring blocked between another
    pair, do not count against the plan; a signature that names no rule counts the blocks of every rule."""
    other_rule = {t: [(f"c000/{t}/attempt-1", summ(2, rule="read_before_post"))] for t in ("flipt-a1", "nodebb-b2")}
    assert check(plan(), traces=other_rule) == []
    assert details(check(plan(rule=None), traces=other_rule)) == ["expected_vs_parent"] * 2
    wired = {t: [(f"c000/{t}/attempt-1", summ(0, wiring_blocks=2))] for t in ("flipt-a1", "nodebb-b2")}  # 0->3
    pair = lambda a, b: {**PLAN, "expected": {"metric": "wiring_blocks", "from": a, "to": b, "min_count": 1}}  # noqa: E731
    assert check(pair(4, 0), child=REWIRED, traces=wired) == []
    assert details(check(pair(0, 3), child=REWIRED, traces=wired)) == ["expected_vs_parent"] * 2
    assert check(plan(), traces=wired) == []  # blocks by the wiring are not blocks by a rule


def test_q_e2_7_cp7_skipped_when_expected_is_invalid():
    """CP-7 runs only on a valid signature (CP-5 first): an unknown action gives one `expected` finding, and no
    finding about the parent's missing traces."""
    bad = {**PLAN, "expected": {"metric": "actions", "action": "think", "min_count": 1}}
    assert details(check(bad, traces={})) == ["expected"]
