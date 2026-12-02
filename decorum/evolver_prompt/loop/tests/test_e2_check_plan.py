"""Q-E2-7, Q-E2-17 and Q-E2-18 (CP-3): the check plan, CP-1 to CP-7 (`03` section 3; `07` section 6.3), and the
generated `loop/hook_effects.json`."""

from __future__ import annotations

import json

import pytest

from conftest import CONTRACTS, EVOLVER, FIXTURES
from e2_helpers import PLAN, TASKS, att, base_noise, pattern, summ
from loop import gates, version_dir
from loop import select as selection

HOOK_EFFECTS = json.loads((EVOLVER / "loop" / "hook_effects.json").read_text())["hooks"]
RULE = "rules/task.verify.ts"
BASE = version_dir.read_version(FIXTURES / "v000-base")
V900 = version_dir.read_version(FIXTURES / "v900-fixture")
# The good change of `04` section 13: the rule file, its test and `task.verify: test_run`.
GOOD = {**BASE, RULE: V900[RULE], "rules/task.verify.test.ts": V900["rules/task.verify.test.ts"],
        "rulebook.yaml": BASE["rulebook.yaml"].replace(b"  thread.create:",
                                                       b"  task.verify: test_run\n  thread.create:")}
# A removal against v900-fixture, whose task.verify refuses closes: the child stops refusing.
REMOVAL_CHILD = {**V900, RULE: V900[RULE].replace(b"return ran ? allow()", b"return true ? allow()")}
CLASSES = selection.classes(base_noise(), [], TASKS)
TRACES = {t: [(f"c000/{t}/attempt-{n}", summ(0)) for n in range(1, 6)] for t in ("flipt-a1", "nodebb-b2")}


def check(plan: object, *, classes=CLASSES, parent=BASE, child=GOOD, traces=TRACES,
          evolve=TASKS) -> list[gates.Finding]:
    return gates.validate_check_plan(plan, classes=classes, evolve_tasks=evolve, parent_files=parent,
                                     child_files=child, parent_traces=traces, hook_effects=HOOK_EFFECTS)


def plan(tasks=None, **expected) -> dict:
    """The plan of the worked examples, with treatment tasks and `expected` keys replaced (None removes one)."""
    exp = {k: v for k, v in {**PLAN["expected"], **expected}.items() if v is not None}
    return {**PLAN, "treatment_tasks": PLAN["treatment_tasks"] if tasks is None else tasks, "expected": exp}


def details(findings: list[gates.Finding]) -> list[str]:
    assert all(f.code == "check_plan_invalid" and f.id == "G0.8" for f in findings)
    assert all(f.message.startswith(f"{f.detail}: ") for f in findings)
    return [f.detail for f in findings]


def test_q_e2_7_valid_plan_passes():
    """Q-E2-7: the plan of the worked examples is valid against their parent."""
    assert check(plan()) == []


@pytest.mark.parametrize("bad, detail", [
    ({**PLAN, "preservation_task": "vuls-c3"}, "shape"),
    (plan(min_count=None), "shape"),
    (plan(max_count=0), "shape"),                                                           # Q-E2-17 (g)
    ([PLAN], "shape"),
    ({**PLAN, "treatment_tasks": "flipt-a1"}, "shape"),
    (plan(["flipt-a1"]), "treatment_tasks"),
    (plan(["flipt-a1", "flipt-a1"]), "treatment_tasks"),
    (plan(["flipt-a1", "zz-not-evolve"]), "treatment_tasks"),
    (plan(rule="task.close"), "rule_not_changed"),
    (plan(rule="task.nothing"), "rule_not_changed"),
    (plan(hook="task.finish"), "expected"),
    (plan(hook="task.start"), "expected"),
    (plan(hook="task.close", effect="route"), "expected"),
    (plan(min_count=0), "expected"),
    (plan(min_count=1.5), "expected"),
    (plan(min_count=True), "expected"),
    (plan(effect="allow"), "expected"),                                                     # Q-E2-17 (f)
    ({**PLAN, "rationale": ""}, "text"),
    ({**PLAN, "rationale": "   "}, "text"),
    ({**PLAN, "expected_effect": "x" * 2001}, "text"),
])
def test_q_e2_7_each_case_gives_its_detail(bad, detail):
    """Q-E2-7 / `07` section 6.3: each case is `check_plan_invalid` with its detail code."""
    assert details(check(bad)) == [detail]


@pytest.mark.parametrize("effect, count", [("allow", 0), ("notify", 0), ("route", 0), ("refuse", 1)])
def test_q_e2_17_removal_form_effect_and_count(effect, count):
    """Q-E2-17 (e), (f), (h): a removal with `notify`, `route` or `allow`, or with `max_count` other than 0, fails
    CP-5 (`expected`)."""
    bad = plan(min_count=None, max_count=count, effect=effect)
    refusing = {t: [(f"c000/{t}/attempt-1", summ(1))] for t in ("flipt-a1", "nodebb-b2")}
    assert details(check(bad, parent=V900, child=REMOVAL_CHILD, traces=refusing)) == ["expected"]


@pytest.mark.parametrize("task, cls", [("qute-h8", "flaky"), ("vuls-c3", "always"), ("new-z9", "unknown")])
def test_q_e2_7_treatment_not_never_names_the_class(task, cls):
    """Q-E2-7: a flaky (3 of 4), always or unknown treatment task fails CP-3 and the message names the class."""
    (f,) = check(plan(["flipt-a1", task]), classes={**CLASSES, "new-z9": "unknown"}, evolve=[*TASKS, "new-z9"],
                 traces={**TRACES, task: TRACES["flipt-a1"]})
    assert f.detail == "treatment_not_never" and f"is {cls} for the parent" in f.message


def test_q_e2_7_allow_message_says_so():
    """Q-E2-7 / CP-5: `allow` is refused with a message that says so."""
    (f,) = check(plan(effect="allow"))
    assert "allow is not a permitted effect" in f.message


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
    attempt on `nodebb-b2` fails CP-7 naming the task, attempt and count; (c) removal with the refusal in every
    traced parent attempt passes; (d) a parent count of 0 in one attempt fails the removal condition."""
    assert check(plan(), traces={t: [(f"{t}/1", summ(0))] for t in ("flipt-a1", "nodebb-b2")}) == []      # (a)
    (b,) = check(plan(), traces={"flipt-a1": [("a/1", summ(0))], "nodebb-b2": [("c000/nodebb-b2/attempt-2", summ(1))]})
    assert b.detail == "expected_vs_parent" and "nodebb-b2" in b.message and "attempt-2" in b.message \
        and "count 1" in b.message
    removal = plan(min_count=None, max_count=0)
    assert gates.form(removal["expected"]) == "removal"
    assert check(removal, parent=V900, child=REMOVAL_CHILD, traces=traces([1, 3])) == []                   # (c)
    (d,) = check(removal, parent=V900, child=REMOVAL_CHILD, traces=traces([1, 0]))                         # (d)
    assert d.detail == "expected_vs_parent" and "nodebb-b2" in d.message and "count 0" in d.message


def test_q_e2_17_cp7_count_and_missing_traces():
    """Q-E2-17 / `03` section 3 example: an expected refusal the parent already shows twice fails CP-7 with
    `min_count` 1 and passes with `min_count` 3; a treatment task with no traced parent attempt fails CP-7."""
    two = {"flipt-a1": [("c000/flipt-a1/attempt-1", summ(2))], "nodebb-b2": TRACES["nodebb-b2"]}
    assert details(check(plan(), traces=two)) == ["expected_vs_parent"]
    assert check(plan(min_count=3), traces=two) == []
    (f,) = check(plan(), traces={"flipt-a1": TRACES["flipt-a1"]})
    assert f.detail == "expected_vs_parent" and "no traced attempt" in f.message


def test_q_e2_17_removal_hook_is_read_from_the_parent_file():
    """CP-5: for a removal the hook must be quoted in the parent's rule file; a rule the parent lacks fails."""
    removal = plan(min_count=None, max_count=0)
    assert details(check(removal, traces=traces([1, 1]))) == ["expected"]


# ------------------------------------------------------------------------------------------- hook_effects.json


def test_hook_effects_json_is_generated_from_the_contract():
    """WE2.5: `loop/hook_effects.json` is the contract's `hook-effects.json` rendered with sorted keys and an
    indent of 2 (regenerate: `json.dumps(contract, indent=2, sort_keys=True) + "\\n"`). Q-E0-4 compares the
    data; this pins the bytes."""
    contract = json.loads((CONTRACTS / "hook-effects.json").read_text())
    rendered = json.dumps(contract, indent=2, sort_keys=True) + "\n"
    assert (EVOLVER / "loop" / "hook_effects.json").read_text() == rendered


def test_q_e2_7_a_test_file_is_not_a_rule():
    """CP-4: `expected.rule` names a rule key with a file `rules/<key>.ts`; a child that changed only
    `rules/r.test.ts` cannot name `r.test` (G0.5: rule files are not `*.test.ts`)."""
    child = {**GOOD, "rules/task.close.test.ts": GOOD["rules/task.close.test.ts"] + b"// 'task.close'\n"}
    (f,) = check(plan(rule="task.close.test"), child=child)
    assert f.detail == "rule_not_changed" and "not a rule key" in f.message
