"""Q-E2-7, Q-E2-17 and Q-E2-18 (CP-3) on the prompt surface: the check plan, CP-1 to CP-7 (`03` section 3; `07`
section 6.3), with a behaviour signature as `expected` (docs/PRDs/evolver-prompt/PLAN.md 4.3): CP-4 is "the child
changed playbook/lead.md", CP-5 `behaviour.problems`, CP-7 counts the signature on the parent's traced trials."""

from __future__ import annotations

import pytest

from e2_helpers import LEAD, PLAN, REMOVAL_EXPECTED, TASKS, att, base_noise, pattern, summ
from loop import gates
from loop import select as selection

BASE = {LEAD: b"Lead the team.\n", "manifest.json": b"{}"}
GOOD = {**BASE, LEAD: BASE[LEAD] + b"Spawn a tester subagent to run the tests before you finish.\n"}
CLASSES = selection.classes(base_noise(), [], TASKS)
TRACES = {t: [(f"c000/{t}/attempt-{n}", summ(0)) for n in range(1, 6)] for t in ("flipt-a1", "nodebb-b2")}


def check(plan: object, *, classes=CLASSES, parent=BASE, child=GOOD, traces=TRACES,
          evolve=TASKS) -> list[gates.Finding]:
    return gates.validate_check_plan(plan, classes=classes, evolve_tasks=evolve, parent_files=parent,
                                     child_files=child, parent_traces=traces)


def plan(tasks=None, **expected) -> dict:
    """The plan of the worked examples, with treatment tasks and `expected` keys replaced (None removes one)."""
    exp = {k: v for k, v in {**PLAN["expected"], **expected}.items() if v is not None}
    return {**PLAN, "treatment_tasks": PLAN["treatment_tasks"] if tasks is None else tasks, "expected": exp}


def details(findings: list[gates.Finding]) -> list[str]:
    assert all(f.code == "check_plan_invalid" and f.id == "G0.8" for f in findings)
    assert all(f.message.startswith(f"{f.detail}: ") for f in findings)
    return [f.detail for f in findings]


def test_q_e2_7_valid_plan_passes():
    """Q-E2-7: the plan of the worked examples is valid against their parent; so is a commands signature."""
    assert check(plan()) == []
    commands = {**PLAN, "expected": {"metric": "commands", "pattern": r"\bpytest\b", "scope": "subagents",
                                     "min_count": 1}}
    assert check(commands) == []


@pytest.mark.parametrize("bad, detail", [
    ({**PLAN, "preservation_task": "vuls-c3"}, "shape"),
    ([PLAN], "shape"),
    ({**PLAN, "treatment_tasks": "flipt-a1"}, "shape"),
    ({**PLAN, "expected": ["spawns"]}, "shape"),
    (plan(["flipt-a1"]), "treatment_tasks"),
    (plan(["flipt-a1", "flipt-a1"]), "treatment_tasks"),
    (plan(["flipt-a1", "zz-not-evolve"]), "treatment_tasks"),
    (plan(min_count=None), "expected"),                                                     # no bound
    (plan(max_count=0), "expected"),                                                        # both bounds
    ({**PLAN, "expected": {"metric": "decisions", "min_count": 1}}, "expected"),
    (plan(min_count=0), "expected"),
    (plan(min_count=1.5), "expected"),
    (plan(min_count=True), "expected"),
    (plan(role=""), "expected"),
    (plan(fork="yes"), "expected"),
    (plan(rule="task.verify"), "expected"),                                                 # a rule-surface key
    ({**PLAN, "expected": {"metric": "commands", "pattern": "(", "min_count": 1}}, "expected"),
    ({**PLAN, "expected": {"metric": "commands", "pattern": "x", "scope": "everyone", "min_count": 1}}, "expected"),
    ({**PLAN, "rationale": ""}, "text"),
    ({**PLAN, "rationale": "   "}, "text"),
    ({**PLAN, "expected_effect": "x" * 2001}, "text"),
])
def test_q_e2_7_each_case_gives_its_detail(bad, detail):
    """Q-E2-7 / `07` section 6.3: each case is `check_plan_invalid` with its detail code."""
    assert details(check(bad)) == [detail]


@pytest.mark.parametrize("child, needle", [(BASE, "did not change"), ({"manifest.json": b"{}"}, "has no")])
def test_q_e2_7_cp4_the_prompt_must_change(child, needle):
    """CP-4: the child changed `playbook/lead.md` (an unchanged or missing prompt fails `prompt_not_changed`)."""
    (f,) = check(plan(), child=child)
    assert f.detail == "prompt_not_changed" and needle in f.message


@pytest.mark.parametrize("count", [1, 2])
def test_q_e2_17_removal_form_needs_max_count_0(count):
    """Q-E2-17 (h): a removal with `max_count` other than 0 fails CP-5 (`expected`)."""
    bad = {**PLAN, "expected": {**REMOVAL_EXPECTED, "max_count": count}}
    spawning = {t: [(f"c000/{t}/attempt-1", summ(1))] for t in ("flipt-a1", "nodebb-b2")}
    assert details(check(bad, traces=spawning)) == ["expected"]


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


def test_q_e2_17_cp7_reads_the_role_and_fork_of_the_signature():
    """CP-7 counts the signature itself: spawns of another role, or fresh spawns for a fork signature, do not
    count against the plan."""
    other_role = {t: [(f"c000/{t}/attempt-1", summ(2, role="reviewer"))] for t in ("flipt-a1", "nodebb-b2")}
    assert check(plan(), traces=other_role) == []
    fresh = {t: [(f"c000/{t}/attempt-1", summ(2))] for t in ("flipt-a1", "nodebb-b2")}
    assert check(plan(fork=True), traces=fresh) == []
    forked = {t: [(f"c000/{t}/attempt-1", summ(2, forks=1))] for t in ("flipt-a1", "nodebb-b2")}
    assert details(check(plan(fork=True), traces=forked)) == ["expected_vs_parent"] * 2


def test_q_e2_7_cp7_skipped_when_expected_is_invalid():
    """CP-7 runs only on a valid signature (CP-5 first): a bad pattern gives one `expected` finding."""
    bad = {**PLAN, "expected": {"metric": "commands", "pattern": "[", "min_count": 1}}
    assert details(check(bad, traces={})) == ["expected"]
