"""Q-E2-12 (every outcome string of 03 sections 7 and 9 reached by a whole round; EA-1) and Q-E2-4 (stage 0 through
the fake proposer's patches, end to end; EA-12): one round per case on the fake backend, decided by the real
gates. `void:evidence_modified` is raised by E4's diff guard on the real exported workspace. On the Silo-Bench
surface (docs/PRDs/evolver-silo/PLAN.md section 4) the fake proposer's patches add a rule to `rulebook.py`, G0.5
sizes `rulebook.py` and `wiring.json` together and G0.6 is the check of the version's files and manifest and the
(fake) stage 0 check of the host: the validators' steps `rulebook` and `wiring`, and the scripted team run `smoke`."""

from __future__ import annotations

import json
import re

import pytest

from conftest import REPO_ROOT
from e2_loop_support import ACTIVATION, ALWAYS, EXPECTED, NEVER, NO_ACTIVATION, all_always_flip, scen, template
from loop import evolve
from loop import select as selection
from loop.archive import Archive

CHILD = "v001-r1"
CRASH = {"crash_after_trials": 0, "exit_code": 1, "fail_runs": 2}  # the call and its one --resume both fail
TEXT = "should accept a --limit N option on its list command and print at most N entries"  # task 01's text
PLAN_ON_ALWAYS = {"treatment_tasks": ALWAYS[:2],
                  "expected": EXPECTED,
                  "rationale": "x", "expected_effect": "y"}


def call(name: str, **knobs) -> dict:
    return {"calls": {f"host/c001/eval/{name}": knobs}}


def proposer(*knobs: str, **keys) -> dict:
    return {"proposer": {"knobs": list(knobs), **keys}}


def check_fails(step: str, message: str) -> dict:
    """The fake gate's knob: the host's stage 0 check exits 1 with one failed record of `step`."""
    return {"check": {"exit": 1, "findings": [{"step": step, "message": message}]}}


OVER_12000_BYTES = "# " + "y" * 12100  # one line: the version is too large, its changed lines are not too many


# outcome -> (scenario, exit code of `run`)
CASES = {
    "flagged": (scen(), evolve.OK),
    "rejected:no_change": (scen(**proposer("no_change")), evolve.OK),
    "rejected:missing_output": (scen(**proposer("bad_plan")), evolve.OK),
    "rejected:outside_child": (scen(**proposer("touch_outside")), evolve.OK),
    "rejected:forbidden_file": (scen(**proposer("forbidden_file")), evolve.OK),
    "rejected:too_many_lines": (scen(**proposer("oversize")), evolve.OK),
    "rejected:version_too_large": (scen(**proposer(extra_line=OVER_12000_BYTES)), evolve.OK),
    "rejected:version_invalid": (scen(proposer={"patch": "broken"}), evolve.OK),  # a manifest entry with no `why`
    "rejected:rulebook_invalid": (scen(**check_fails("rulebook", "line 14: loops are not allowed")), evolve.OK),
    "rejected:wiring_invalid": (scen(**check_fails("wiring", "the network is not connected")), evolve.OK),
    "rejected:smoke_failed": (scen(**check_fails("smoke", "5 rule check(s) raised during the smoke")), evolve.OK),
    "rejected:smoke_timeout": (scen(check={"timed_out": True}), evolve.OK),
    "rejected:leak_task_id": (scen(**proposer("leak")), evolve.OK),
    "rejected:leak_repo_name": (scen(**proposer(extra_line="# as in __REPO_1__")), evolve.OK),
    "rejected:leak_task_text": (scen(**proposer(extra_line=f"# {TEXT}")), evolve.OK),
    "rejected:check_plan_invalid": (scen(**proposer(check_plan=PLAN_ON_ALWAYS)), evolve.OK),
    "rejected:proposal_incomplete": (scen(**proposer("missing_heading")), evolve.OK),
    "rejected:canary_no_activation": (scen({CHILD: {"activation": NO_ACTIVATION}}), evolve.OK),
    "rejected:below_parent_mean": (scen({CHILD: {"p_pass": 0, "tasks": {t: {"p_pass": 1} for t in NEVER}}}),
                                   evolve.OK),
    "rejected:no_qualifying_fix": (scen({CHILD: {"activation": NO_ACTIVATION}},
                                        **call("canary-1", activation_on=[[NEVER[0], 1, ACTIVATION]])), evolve.OK),
    "rejected:too_many_losses": (scen({CHILD: {"tasks": {t: {"p_pass": 0} for t in ALWAYS[:2]}}}), evolve.OK),
    "rejected:fix_not_repeated": (scen(**call("confirm-1", rule_error_on=[[t, 1] for t in NEVER])), evolve.OK),
    "rejected:loss_repeated": (scen({CHILD: {"tasks": {ALWAYS[0]: {"p_pass": 0}}}}), evolve.OK),
    "void:interrupted": (scen(), evolve.OK),
    "void:workspace_failed": (scen(new_version={"exit": 1}), evolve.ENV),
    "void:proposer_failed": (scen(**proposer("launch_failure")), evolve.OK),
    "void:evidence_modified": (scen(**proposer("modify_evidence")), evolve.ENV),
    "void:canary_infra": (scen(**call("canary-1", **CRASH)), evolve.OK),
    "void:infra_broken": (scen(**call("full-1", **CRASH)), evolve.OK),
    "void:treatment_unscored": (scen(**call("full-1", infra_error_on=[[t, 1, 2] for t in NEVER])), evolve.OK),
    "void:parent_rerun_infra": (scen(calls={**all_always_flip(), "host/c001/eval/parent_rerun-1": CRASH}),
                                evolve.HOLD),
    "void:confirm_infra": (scen(**call("confirm-1", **CRASH)), evolve.OK),
    "void:budget": (scen(label="local", cost_usd=1.0, proposer={"cost_usd": 20.0}), evolve.CAP),
}
# The rule-error outcomes need a `rule_invalid` trial, which the fake backend never gives (its rule-error knobs give
# a valid failed trial; fake/backend.py). gates.py keeps their checks (test_e2_canary_stage2.py), and a real team
# run can raise them (collect.py makes a trial whose rule check raised `rule_invalid`), but no round on the fake
# reaches them.
RULES_ONLY = {"canary_rule_error", "full_rule_errors"}
# `duplicate_version` needs an earlier candidate besides the parent and a run with `gates.reject_duplicates`, so no
# single round of this file reaches it: a two-round run on the fake does (test_luna2_loop_fixes.py).
TWO_ROUNDS = {"duplicate_version"}
BUDGET_CAP = 360.0 + 2 * 20 * 1.0 + 60  # reserve for finalists and test, the noise run, then too little for full


def test_every_outcome_of_03_section_9_has_a_case():
    """03 section 9 on the Silo-Bench surface: its stage-0 codes are `select.STAGE0_CODES` (PLAN.md section 4), its
    later codes and void reasons unchanged except the rule-error ones no trial of the fake backend raises."""
    text = (REPO_ROOT / "docs/PRDs/phase-2-evolver/03-gates-selection-and-acceptance.md").read_text()
    section = text.split("## 9. Reason code index")[1].split("Detail codes")[0]
    rejected, void = (re.findall(r"`([a-z_]+)`", part) for part in section.split("`void:` reasons"))
    later = rejected[rejected.index("canary_rule_error"):]  # stage 1 onwards
    assert RULES_ONLY <= set(later) and not set(later) & set(selection.STAGE0_CODES)
    expected = {f"rejected:{c}" for c in (*selection.STAGE0_CODES, *later) if c not in RULES_ONLY | TWO_ROUNDS} | \
        {f"void:{c}" for c in void} | {"flagged"}
    assert set(CASES) == expected and len(CASES) == 33  # every outcome string a round on the fake can end with


@pytest.fixture(scope="module")
def base_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("outcomes")
    paid = scen(label="local", cost_usd=1.0)
    return template(root), template(root / "budget", data=paid, budget={"run_usd": BUDGET_CAP})


@pytest.mark.parametrize("outcome", sorted(CASES))
def test_q_e2_12_each_outcome_is_reached(base_run, monkeypatch, outcome):
    """Q-E2-12: one round per outcome string, exactly as written; every decision.json carries the parent's
    D-snapshot (02 section 5.5); a void round is not flagged, keeps its spend and counts toward max_rounds."""
    data, code = CASES[outcome]
    source = base_run[1] if outcome == "void:budget" else base_run[0]
    env = source.clone(re.sub(r"[^a-z0-9]+", "-", outcome), monkeypatch, data)
    if outcome == "void:interrupted":
        killed = env.evolve_proc("run", scen={**data, "kill_host_at": "propose:before_marker"})
        assert killed.returncode == -9, killed.stderr
    assert env.evolve("run") == code
    decision = env.decision("c001")
    assert decision["outcome"] == outcome, decision["summary"]
    assert env.meta("c001")["outcome"] == outcome and env.meta("c001")["status"] == outcome.split(":")[0]
    parent = decision["parent"]
    assert parent["id"] == "c000" and parent["passes"] == 2 and set(parent["never"]) >= set(NEVER)
    assert set(parent) == {"id", "passes", "mean", *selection.SNAPSHOT_KEYS}
    flagged = env.state()["flagged"]
    assert ("c001" in flagged) == (outcome == "flagged")
    assert env.state()["round"] == 1
    if outcome.startswith("void:") and outcome not in ("void:workspace_failed", "void:interrupted",
                                                       "void:evidence_modified"):
        assert env.state()["stop"] is not None or code == evolve.HOLD
        if outcome != "void:proposer_failed":
            assert any(e["candidate"] == "c001" for e in env.spend()["entries"])  # the spend stays
    if outcome.startswith("rejected:") and outcome.split(":")[1] in selection.STAGE0_CODES:
        assert decision["stage"] == "stage0" and decision["conditions"] is None and decision["failed_checks"]
    if outcome in ("void:budget",):
        assert env.state()["stop"]["reason"] == "budget"


def test_q_e2_4_stage0_three_faults_all_reported_first_in_g0_order(tmp_path, monkeypatch):
    """Q-E2-4, EA-12: a patch with three faults (a file beside the child, a version over 12000 bytes, a missing
    heading) gets one repair turn, which changes nothing; try 2 reports all three findings and rejects on the first
    in G0 order; `decision.json` has `conditions: null` and every finding in `failed_checks`; `check-result.json`
    holds the stage 0 check's records, then the Evolver's."""
    env = template(tmp_path).clone("three", monkeypatch, scen(**proposer("touch_outside", "missing_heading",
                                                                        extra_line=OVER_12000_BYTES)))
    assert env.evolve("run") == 0
    decision = env.decision("c001")
    assert decision["outcome"] == "rejected:outside_child" and decision["conditions"] is None
    assert [f["code"] for f in decision["failed_checks"]] == ["outside_child", "version_too_large",
                                                               "proposal_incomplete"]
    assert [e["state"] for e in env.log() if e["event"] == "session"] == ["propose", "repair"]
    records = json.loads((env.run_dir / "candidates/c001/stage0/check-result.json").read_text())
    assert records[0]["status"] == "pass" and [r["step"] for r in records[1:]] == ["G0.2", "G0.5", "G0.9"]
    assert env.meta("c001")["size"]["version_bytes"] > 12000 and env.meta("c001")["size"]["changed_lines"] == 11


def test_q_e2_4_no_change_gets_no_repair_and_fail_then_repair_passes(tmp_path, monkeypatch):
    """Q-E2-4: `no_change` rejects at once, with no repair turn; `fail_then_repair` (oversize first, the good patch
    on the repair turn) gets exactly one repair turn and passes stage 0 on try 2."""
    base = template(tmp_path)
    env = base.clone("nochange", monkeypatch, scen(**proposer("no_change")))
    assert env.evolve("run") == 0
    assert env.decision("c001")["outcome"] == "rejected:no_change"
    assert [e["state"] for e in env.log() if e["event"] == "session"] == ["propose"]
    assert not (env.run_dir / "host/c001/proposer/result-2.json").exists()

    env = base.clone("repaired", monkeypatch, scen(proposer={"patch": "oversize", "knobs": ["fail_then_repair"]}))
    assert env.evolve("run") == 0
    assert [e["state"] for e in env.log() if e["event"] == "session"] == ["propose", "repair"]
    assert env.decision("c001")["outcome"] == "flagged" and env.meta("c001")["proposer"]["repaired"] is True
    assert sorted(p.name for p in (env.run_dir / "host/c001/stage0").iterdir()) == ["try-1", "try-2"]
    assert env.meta("c001")["size"]["changed_lines"] == 10 and set(env.meta("c001")["size"]) == {"changed_lines",
                                                                                                 "version_bytes"}
    assert env.meta("c001")["canary"]["form"] == "appearance"


def test_q_e2_12_void_and_rejected_children_of_one_parent(tmp_path, monkeypatch):
    """Q-E2-12, SEL-3: rejected children at stage 1 or later count toward a stall, void ones never: after rejected,
    void, rejected the parent is stalled; void rounds count toward `max_rounds`."""
    data = scen({"v001-r1": {"activation": NO_ACTIVATION}, "v003-r1": {"activation": NO_ACTIVATION}},
                calls={"host/c002/eval/canary-1": CRASH})
    env = template(tmp_path, max_rounds=3).clone("stall", monkeypatch, data)
    assert env.evolve("run") == 0
    assert [env.decision(c)["outcome"] for c in ("c001", "c002", "c003")] == [
        "rejected:canary_no_activation", "void:canary_infra", "rejected:canary_no_activation"]
    archive = Archive(env.run_dir)
    metas = archive.all()
    chosen = selection.select_parent(metas, {m["id"]: archive.attempts(m["id"]) for m in metas},
                                     list(env.state()["dataset"]["tasks"]))
    assert (chosen.parent, chosen.reason) == ("c000", "all_stalled")
    assert env.state()["stop"]["reason"] == "max_rounds" and env.state()["flagged"] == ["c000"]
