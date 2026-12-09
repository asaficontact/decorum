"""Q-E2-8: the canary and its activation gate on team trial folders (G1.1 to G1.5; the behaviour signature of
docs/PRDs/evolver-silo/PLAN.md section 5); and the pure stage 2 functions the loop calls for Q-E2-9, Q-E2-10 and
Q-E2-19: early abort (G2.4, G2.5), the sentinel split and record (SENT-2, SENT-3), and the drift trigger (G2.6)."""

from __future__ import annotations

import json
import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from e2_helpers import PLAN, REMOVAL_EXPECTED, att, pattern, summ
from loop import gates
from loop import select as selection

SILO_TRIAL = Path(__file__).resolve().parent / "fixtures" / "trial-silo" / "agent" / "decorum"


def trial(blocks: int | None = 0, validity: str = "valid", rule_errors: int = 0) -> tuple[str, Path | None]:
    """(validity, trial folder) of one canary trial: `blocks` blocks by the plan's rule; an infra trial has no
    folder."""
    return validity, None if validity == "infra_invalid" else summ(blocks, rule_errors=rule_errors)


_LETTER = {"valid": None, "rule_invalid": "E", "infra_invalid": "I"}


def canary(specs: dict[str, tuple[str, Path | None]], passed: frozenset[str] = frozenset(), **kw) -> gates.Trials:
    """Canary trials of t1, t2 (treatment) and p (preservation); validity and folder from each spec."""
    attempts = [att("c004", t, "canary", _LETTER[v] or ("P" if t in passed else "F")) for t, (v, _) in specs.items()]
    return gates.Trials(attempts, {t: folder for t, (_, folder) in specs.items()}, **kw)


def plan(**expected) -> dict:
    exp = {k: v for k, v in {**PLAN["expected"], **expected}.items() if v is not None}
    return {**PLAN, "treatment_tasks": ["t1", "t2"], "expected": exp}


REMOVAL = {**plan(), "expected": REMOVAL_EXPECTED}


def test_q_e2_8_example_passes():
    """Q-E2-8: the example of `03` section 4: counts 2 and 0 (t2's summary has no `team` record); both trials failed
    their tasks, which does not block; the call is `--tasks t1,t2,p --attempts 1`."""
    r = gates.canary_gate(canary({"t1": trial(2), "t2": trial(None), "p": trial(0)}), plan())
    assert (r.outcome, r.activation, r.form, r.findings) == (None, {"t1": 2, "t2": 0}, "appearance", [])
    assert gates.canary_tasks(["t1", "t2"], "p") == ["t1", "t2", "p"]


def test_q_e2_8_no_treatment_task_at_min_count():
    """Q-E2-8: no treatment task reaches `min_count` 3 (counts 1 and 0): `rejected:canary_no_activation`; the
    finding names the signature and the counts."""
    r = gates.canary_gate(canary({"t1": trial(1), "t2": trial(0), "p": trial(3)}), plan(min_count=3))
    assert r.outcome == "rejected:canary_no_activation" and r.activation == {"t1": 1, "t2": 0}
    assert [f.id for f in r.findings] == ["G1.5"]
    assert r.findings[0].message.startswith("rule_blocks (rule hear_before_finalize) >= 3 counts t1 1, t2 0")
    assert r.findings[0].message.endswith("the appearance form needs a count >= min_count 3 on a treatment task")
    assert gates.canary_gate(canary({"t1": trial(3), "t2": trial(0), "p": trial(0)}), plan(min_count=3)).outcome is None


@pytest.mark.parametrize("t1, t2, outcome", [(0, 1, None), (1, 3, "rejected:canary_no_activation")])
def test_q_e2_8_removal_form(t1, t2, outcome):
    """Q-E2-8: a removal plan holds on a treatment task whose count is 0 and fails where the behaviour still
    occurs on every treatment task."""
    r = gates.canary_gate(canary({"t1": trial(t1), "t2": trial(t2), "p": trial(0)}), REMOVAL)
    assert (r.outcome, r.form) == (outcome, "removal")


def test_q_e2_8_rule_error_rejects_first_and_infra_voids():
    """Q-E2-8: a rule error rejects (`canary_rule_error`) and is checked before infra; an infra trial voids
    (`canary_infra`) even with activation elsewhere; an infra-broken call voids. (A rule error is a rule's check
    that raised in the team run: the collector makes the trial `rule_invalid` and its summary counts it.)"""
    both = canary({"t1": trial(0, "rule_invalid", 1), "t2": trial(validity="infra_invalid"), "p": trial(1)})
    r = gates.canary_gate(both, plan())
    assert r.outcome == "rejected:canary_rule_error" and [f.id for f in r.findings] == ["G1.3"]
    infra = canary({"t1": trial(3), "t2": trial(validity="infra_invalid"), "p": trial(0)})
    assert gates.canary_gate(infra, plan()).outcome == "void:canary_infra"
    valid = {"t1": trial(1), "t2": trial(0), "p": trial(0)}
    assert gates.canary_gate(canary(valid, broken=True), plan()).outcome == "void:canary_infra"
    errors = trial(1, rule_errors=1)  # summary rule_errors > 0 on a valid trial also rejects (G1.3)
    assert gates.canary_gate(canary({**valid, "p": errors}), plan()).outcome == "rejected:canary_rule_error"


def test_q_e2_8_signature_of_a_trial_without_summary(tmp_path):
    """A trial with no `summary.json` counts 0 and shows no signature in either form."""
    assert gates.activation(None, PLAN["expected"]) == 0
    assert not gates.signature(None, PLAN["expected"]) and not gates.signature(None, REMOVAL["expected"])
    assert not gates.signature(tmp_path, REMOVAL["expected"])  # an empty folder: no summary.json


def test_q_e2_8_the_silo_fixture_trial():
    """The scripted team run of the fixture: ten messages delivered, five finalizes, no block; the gates count a
    signature from its summary alone, and name it as `behaviour.describe` does."""
    assert gates.activation(SILO_TRIAL, {"metric": "messages", "min_count": 1}) == 10
    assert gates.signature(SILO_TRIAL, {"metric": "messages", "from": 0, "to": 1, "min_count": 1})
    assert gates.signature(SILO_TRIAL, {"metric": "actions", "action": "finalize", "min_count": 5})
    assert gates.signature(SILO_TRIAL, {"metric": "wiring_blocks", "max_count": 0})
    assert not gates.signature(SILO_TRIAL, {"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 1})
    assert gates.describe({"metric": "actions", "action": "read", "min_count": 10}) == "actions (action read) >= 10"
    assert gates.describe({"metric": "wiring_blocks", "from": 0, "to": 3, "max_count": 0}) == \
        "wiring_blocks (from 0, to 3) = 0"
    assert gates.form({"metric": "rule_blocks", "max_count": 0}) == "removal"


def test_q_e2_8_canary_reads_the_trial_folder(tmp_path):
    """G1.5 counts what the trial folder holds: a copy of the Silo fixture whose summary records a block by the
    plan's rule activates a plan that the original does not."""
    copy = tmp_path / "t"
    shutil.copytree(SILO_TRIAL, copy)
    s = json.loads((copy / "summary.json").read_text())
    s["team"]["blocks"] = {"total": 1, "by_rule": {"hear_before_finalize": 1}, "by_pair": {}}
    (copy / "summary.json").write_text(json.dumps(s))
    r = gates.canary_gate(canary({"t1": ("valid", SILO_TRIAL), "t2": ("valid", copy), "p": trial(0)}), plan())
    assert r.outcome is None and r.activation == {"t1": 0, "t2": 1}
    wiring = plan(metric="wiring_blocks", rule=None, **{"from": 0, "to": 3})
    assert gates.canary_gate(canary({"t1": ("valid", SILO_TRIAL), "t2": ("valid", copy), "p": trial(0)}),
                             wiring).outcome == "rejected:canary_no_activation"
    assert gates.canary_gate(canary({"t1": ("valid", summ(0, wiring_blocks=2)), "t2": ("valid", copy),
                                     "p": trial(0)}), wiring).activation == {"t1": 2, "t2": 0}


# ------------------------------------------------------------------------------------------ G2.4, G2.5 (Q-E2-10)


def full_pass(results: dict[str, str], **kw) -> gates.Trials:
    return gates.Trials([att("c004", t, "full", r) for t, r in results.items()], **kw)


def test_q_e2_10_early_abort_and_treatment_unscored():
    """Q-E2-10 (pure): 4 rule-invalid trials: `rejected:full_rule_errors`; 1 rule-invalid and 3 infra:
    `void:infra_broken`; a complete pass with both treatment tasks unscored: `void:treatment_unscored`; with
    one unscored the round goes on."""
    treatment = ["t1", "t2"]
    four_rule = full_pass({"a": "E", "b": "E", "c": "E", "d": "E", "t1": "P"}, stopped=True)
    assert gates.full_pass_outcome(four_rule, treatment) == "rejected:full_rule_errors"
    mixed = full_pass({"a": "E", "b": "I", "c": "I", "d": "I", "t1": "P"}, stopped=True)
    assert gates.full_pass_outcome(mixed, treatment) == "void:infra_broken"
    assert gates.full_pass_outcome(full_pass({"t1": "I", "t2": "I", "a": "P"}), treatment) == "void:treatment_unscored"
    assert gates.full_pass_outcome(full_pass({"t1": "I", "t2": "F", "a": "P"}), treatment) is None
    assert gates.full_pass_outcome(full_pass({"t1": "P"}, broken=True), treatment) == "void:infra_broken"


# ------------------------------------------------------------------------------- sentinels and drift (Q-E2-9, 19)


def round_sentinels(child: str, treatment: dict[str, str], always: dict[str, str]) -> list[dict]:
    return ([att("c000", t, "sentinel", r, for_candidate=child, kind="treatment") for t, r in treatment.items()]
            + [att("c000", t, "sentinel", r, for_candidate=child, kind="always") for t, r in always.items()])


def record(attempts: list[dict], child: str, **kw) -> dict:
    mine = [a for a in attempts if a["for_candidate"] == child and a["stage"] == "sentinel"]
    return gates.sentinel_record(attempts, child, [a["task"] for a in mine if a["sentinel_kind"] == "treatment"],
                                 [a["task"] for a in mine if a["sentinel_kind"] == "always"], **kw)


@pytest.mark.parametrize("always, flips, trigger", [
    ({"a1": "P", "a2": "P", "a3": "P"}, [], None),
    ({"a1": "F", "a2": "P", "a3": "P"}, ["a1"], None),
    ({"a1": "F", "a2": "F", "a3": "P"}, ["a1", "a2"], "flips"),
    ({"a1": "F", "a2": "I", "a3": "P"}, ["a1"], None),
])
def test_q_e2_9_flips_in_one_round(always, flips, trigger):
    """Q-E2-9 / Q-E2-19 (pure): 0 or 1 flip goes on; 2 always-sentinel flips fire the trigger; an unscored
    sentinel is not a flip and not in T; a treatment-task result never counts as a flip."""
    parent = round_sentinels("c004", {"n1": "F", "n2": "F"}, always)
    r = record(parent, "c004")
    assert (r["flips"], r["trigger"], r["drift_rerun"]) == (flips, trigger, trigger is not None)
    assert r["scored"] == sum(v != "I" for v in always.values()) + 2
    assert r["cumulative"]["trials"] == sum(v != "I" for v in always.values())


def test_q_e2_19_treatment_sentinel_passes_and_split():
    """Q-E2-19 (pure): 5 parent trials, 2 on the treatment tasks and 3 on rotating always tasks; a treatment
    task the parent passes is recorded and never a flip; one never task gives one treatment sentinel; two
    always tasks give two always sentinels."""
    order = selection.sentinel_order([f"t{i:02d}" for i in range(1, 21)], 20261201)
    always = [f"t{i:02d}" for i in range(1, 12)]
    treatment, picked, _ = selection.pick_sentinels(order, always, ["t15", "t16"], 0)
    assert len(treatment) == 2 and len(picked) == 3 and not set(picked) & set(treatment)
    parent = round_sentinels("c004", {"t15": "P", "t16": "F"}, {t: "P" for t in picked})
    r = record(parent, "c004")
    assert r["treatment_passes"] == ["t15"] and r["flips"] == [] and r["scored"] == 5
    assert selection.pick_sentinels(order, always, ["t15"], 0)[0] == ["t15"]
    assert len(selection.pick_sentinels(order, ["t01", "t02"], ["t15"], 0)[1]) == 2


def three_rounds(flips_per_round: list[int], parent: str = "c000") -> list[dict]:
    out = []
    for i, flips in enumerate(flips_per_round):
        out += round_sentinels(f"c{i + 1:03d}", {}, {f"a{j}": "F" if j < flips else "P" for j in range(3)})
    return [{**a, "candidate": parent} for a in out]


@pytest.mark.parametrize("flips, trials, passes, trigger", [
    ([0, 1, 1], 9, 7, "rate"),        # the example of `03` section 5: 7 / 9 = 0.78
    ([1, 1, 1], 9, 6, "rate"),        # 6 of 9 fires
    ([1, 0, 0], 9, 8, None),          # 8 of 9 does not
    ([1, 1], 6, 4, None),             # fewer than 9 trials: the cumulative rule never fires
])
def test_q_e2_19_cumulative_rate(flips, trials, passes, trigger):
    """Q-E2-19 (pure): the cumulative always-sentinel pass rate below 80% fires once at least 9 trials exist."""
    parent = three_rounds(flips)
    r = record(parent, f"c{len(flips):03d}")
    assert r["cumulative"] == {"trials": trials, "passes": passes} and r["trigger"] == trigger


def test_q_e2_19_rate_is_per_parent_and_restarts_after_a_rerun():
    """Q-E2-19 (pure): the window holds the scored always-sentinel trials of the parent whose attempts are
    given (the loop passes one parent's), and restarts after its drift re-run (the re-run round's own sentinels
    fall before it)."""
    parent = three_rounds([1, 1])
    assert gates.drift_window(parent) == [a for a in parent if a["sentinel_kind"] == "always"]
    rerun = [att("c000", t, "full", "P", for_candidate="c002") for t in ("a0", "a1", "a2")]
    after = parent + rerun + round_sentinels("c003", {}, {"a0": "F", "a1": "P", "a2": "P"})
    assert len(gates.drift_window(after)) == 3
    assert record(after, "c003")["cumulative"] == {"trials": 3, "passes": 2}


def test_q_e2_9_failed_sentinel_call():
    """Q-E2-9 (pure): an infra-broken sentinel call records `scored: 0`, no flips, and the round goes on."""
    parent = three_rounds([0]) + round_sentinels("c002", {"n1": "P"}, {"a0": "F", "a1": "F", "a2": "P"})
    r = record(parent, "c002", call_broken=True)
    assert (r["scored"], r["flips"], r["treatment_passes"], r["trigger"]) == (0, [], [], None)
    assert r["cumulative"] == {"trials": 3, "passes": 3}


def test_q_e2_9_drift_thresholds():
    """G2.6: the thresholds are read from the configuration; P / T is compared exactly."""
    assert gates.drift(1, 10, 8) is None                       # 0.80 is not below 0.80
    assert gates.drift(1, 10, 7) == "rate"
    assert gates.drift(1, 3, 0, drift_flips=1) == "flips"
    assert gates.drift(0, 9, 8, drift_rate_min=0.9) == "rate"


def test_q_e2_9_rerun_enters_score_and_classes():
    """Q-E2-9 (pure): the parent's drift re-run (stage `full`, `for_candidate` set) changes its score and its
    classes."""
    noise = pattern("c000", "x", "11111") + pattern("c000", "y", "00000")
    rerun = [att("c000", "x", "full", "F", n=6, for_candidate="c004"),
             att("c000", "y", "full", "F", n=6, for_candidate="c004")]
    assert selection.score(noise, ["x", "y"]) == 1
    assert selection.score(noise + rerun, ["x", "y"]) == Fraction(5, 6)
    assert selection.classes(noise + rerun, [], ["x", "y"]) == {"x": "flaky", "y": "never"}
