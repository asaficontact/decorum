"""The Silo-Bench Evolver's fakes (docs/PRDs/evolver-silo/PLAN.md section 7, `loop/fake/`): the fake backend copies the
Silo fixture trial (`fixtures/trial-silo`: one scripted team run, five agents, three rounds) and writes the scenario's
behaviour activations into its `summary.json`, so `loop/behaviour.py` counts exactly what the scenario asked; the
fake proposer's six patches edit only `rulebook.py` (and the manifest) and carry behaviour-signature plans.

This file replaces `test_fake_lead.py` of the prompt arm (the lead fixture trial, spawn and command activations, and
patches of `playbook/lead.md`). `test_e1_review_fixes.py` already checks that every patch's manifest names exactly
the rules it adds and leaves `wiring.json` alone, and that an activation can be set per call and attempt."""

from __future__ import annotations

import ast
import json
import re
import shutil
from pathlib import Path

import pytest

from conftest import LOOP_FIXTURES
from e1_support import BASE_SCENARIO, BASE_VERSION, EXPECTED
from e2_helpers import silo_base
from e5_support import validate_results
from loop import behaviour, hashes
from loop.archive import read_json, write_json_atomic
from loop.backend import EvalRequest
from loop.fake import proposer as fake_proposer
from loop.fake.backend import MODELS, FakeBackend
from loop.fake.scenario import Scenario

DATASET_2 = LOOP_FIXTURES / "datasets" / "fixture-2.json"
TASK_A, TASK_B = json.loads(DATASET_2.read_text())["tasks"]
KERNEL = "7" * 64
PATCHES = ("good", "null", "broken", "non_activating", "oversize", "leaking")
FIXTURE_MESSAGES = 10  # the fixture team run: ten messages delivered, one per pair, no block


@pytest.fixture
def base(tmp_path) -> Path:
    return silo_base(tmp_path / "versions")


def run(tmp_path: Path, version: Path, data: dict, *, memory: bool = False, tasks=None):
    backend = FakeBackend(Scenario(data), None if memory else tmp_path, memory=memory, kernel_sha256=KERNEL)
    req = EvalRequest(version, DATASET_2, tmp_path / "eval" / "full-1", "full", "c001", 2, 45.0,
                      hashes.hash_version(version), tasks=tasks)
    return backend.evaluate(req)


def trial_dirs(result) -> dict[str, Path]:
    return {t["task"]: Path(t["trial_dir"]) for e in result.results["attempts"] for t in e["trials"]}


def test_a_fake_trial_is_the_silo_fixture_with_the_requested_models(tmp_path, base):
    """No activation: the trial is the fixture's team run (three rounds, ten messages, no block, five agents
    finalized), its sessions name the models results.json requests, and results.json has the contract's shape with
    mode silo (`e5_support.validate_results`)."""
    result = run(tmp_path, base, {})
    assert result.status == "complete"
    validate_results(result.results)  # the contract's shape, with this arm's mode silo and thinking on/off
    assert result.results["mode"] == "silo" and result.results["models"] == MODELS
    trial = trial_dirs(result)[TASK_A]
    summary = read_json(trial / "summary.json")
    assert summary["mode"] == "silo" and summary["team"]["success"] is True
    profile = behaviour.profile(trial)
    assert (profile["rounds"], profile["messages"], profile["rule_blocks"], profile["wiring_blocks"],
            profile["agents_finalized"]) == (3, FIXTURE_MESSAGES, 0, 0, 5)
    assert sorted(p.name for p in (trial / "sessions").iterdir()) == [f"agent-{i}" for i in range(5)]
    assert result.fingerprint["models_returned"] == sorted(set(MODELS.values()))  # one model for the whole team
    assert not (trial / "case").exists()  # the engine's files with the expected answer never reach a trial copy


ACTIVATIONS = [  # (activation, signature counted, expected count)
    ({"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 2},
     {"metric": "rule_blocks", "rule": "hear_before_finalize"}, 2),
    ({"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 0},
     {"metric": "rule_blocks", "rule": "hear_before_finalize"}, 0),
    ({"metric": "rule_blocks", "count": 3}, {"metric": "rule_blocks"}, 3),
    ({"metric": "wiring_blocks", "from": 0, "to": 3, "count": 4}, {"metric": "wiring_blocks", "from": 0, "to": 3}, 4),
    ({"metric": "wiring_blocks", "to": 2, "count": 1}, {"metric": "wiring_blocks", "to": 2}, 1),
    ({"metric": "messages", "from": 4, "to": 0, "count": 0}, {"metric": "messages", "from": 4, "to": 0}, 0),
    ({"metric": "messages", "from": 1, "count": 6}, {"metric": "messages", "from": 1}, 6),
    ({"metric": "actions", "action": "read", "count": 25}, {"metric": "actions", "action": "read"}, 25),
    ({"metric": "actions", "action": "finalize", "count": 0}, {"metric": "actions", "action": "finalize"}, 0),
]


@pytest.mark.parametrize("activation,signature,expected", ACTIVATIONS,
                         ids=[f"{a['metric']}-{i}" for i, (a, _, _) in enumerate(ACTIVATIONS)])
def test_each_activation_knob_gives_exactly_the_count_asked(tmp_path, base, activation, signature, expected):
    """Set semantics: after the activation the trial's behaviour.count of its signature is `count`, whatever the
    fixture held; the blocks total agrees with the blocks by rule and by pair; the other task's trial (no activation)
    keeps the fixture's behaviour."""
    data = {"calls": {"eval/full-1": {"activation_on": [[TASK_A, 1, activation]]}}}
    result = run(tmp_path, base, data)
    assert result.status == "complete"
    validate_results(result.results)  # the contract's shape, with this arm's mode silo and thinking on/off
    trials = trial_dirs(result)
    assert behaviour.count(trials[TASK_A], signature) == expected
    blocks = read_json(trials[TASK_A] / "summary.json")["team"]["blocks"]
    assert blocks["total"] == sum(blocks["by_rule"].values()) + sum(blocks["by_pair"].values())
    untouched = behaviour.profile(trials[TASK_B])
    assert (untouched["messages"], untouched["rule_blocks"], untouched["wiring_blocks"]) == (FIXTURE_MESSAGES, 0, 0)


def test_a_version_activation_applies_to_every_trial_and_a_call_activation_after_it(tmp_path, base):
    blocked = {**EXPECTED, "count": 1}
    del blocked["min_count"]
    data = {"versions": {"*": {"activation": blocked}},
            "calls": {"eval/full-1": {"activation_on": [[TASK_B, 1, {**blocked, "count": 4}]]}}}
    trials = trial_dirs(run(tmp_path, base, data))
    assert behaviour.count(trials[TASK_A], EXPECTED) == 1 and behaviour.count(trials[TASK_B], EXPECTED) == 4
    assert behaviour.count(trials[TASK_A], {"metric": "messages"}) == FIXTURE_MESSAGES


def test_memory_mode_injects_the_activation_and_writes_nothing(tmp_path, base):
    """Memory mode (the acceptance simulation) writes the activation into the summaries it holds, and no file."""
    blocked = {"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 2}
    memory = run(tmp_path, base, {"versions": {"*": {"activation": blocked}}}, memory=True)
    summary = memory.summaries[(1, TASK_A)]
    assert summary["team"]["blocks"]["by_rule"] == {"hear_before_finalize": 2} and summary["team"]["blocks"]["total"] == 2
    assert not (tmp_path / "eval").exists()


@pytest.mark.parametrize("bad", [{"metric": "spawns", "count": 1}, {"metric": "rule_blocks", "count": -1},
                                 {"metric": "actions", "count": 1}, {"metric": "messages", "from": "x", "count": 1},
                                 {"metric": "rule_blocks", "rule": "not a name", "count": 1},
                                 {"metric": "rule_blocks", "rule": "hear_before_finalize"}])
def test_a_malformed_activation_is_refused(tmp_path, base, bad):
    with pytest.raises(ValueError):
        run(tmp_path, base, {"versions": {"*": {"activation": bad}}})


def test_the_rule_error_knob_gives_a_valid_failed_trial_without_activation(tmp_path, base):
    """`rule_error_on` and outcome `E` give a valid failed trial (reward 0) that keeps the fixture's behaviour (no
    activation), as the prompt arm's fake does. (`rule_invalid_on` and `V` give the real Silo `rule_invalid`, below.)"""
    data = {"versions": {"*": {"activation": {"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 1}}},
            "calls": {"eval/full-1": {"rule_error_on": [[TASK_A, 1]], "outcomes": {TASK_B: "E"}}}}
    result = run(tmp_path, base, data)
    validate_results(result.results)
    for trial in result.results["attempts"][0]["trials"]:
        assert (trial["outcome"], trial["validity"], trial["valid"], trial["reward"], trial["rule_errors"]) == \
            ("failed", "valid", True, 0, 0)
        assert behaviour.count(Path(trial["trial_dir"]), EXPECTED) == 0
    assert result.results["summary"]["invalid"] == 0


@pytest.mark.parametrize("memory", [False, True])
def test_the_rule_invalid_knob_gives_what_a_raised_rule_gives(tmp_path, base, memory):
    """`rule_invalid_on` and outcome `V` give what the collector makes of a real Silo trial whose rule's check
    raised (the faux backend's `"rule_error"` entry): `rule_errors` 1 in the trial and its summary, `rule_invalid`,
    outcome `invalid` (a fail, reward 0), no activation; the call counts it as invalid."""
    data = {"versions": {"*": {"activation": {"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 1}}},
            "calls": {"eval/full-1": {"rule_invalid_on": [[TASK_A, 1]], "outcomes": {TASK_B: "V"}}}}
    result = run(tmp_path, base, data, memory=memory)
    validate_results(result.results)
    trials = result.results["attempts"][0]["trials"]
    for trial in trials:
        assert (trial["outcome"], trial["validity"], trial["valid"], trial["reward"], trial["rule_errors"],
                trial["infra_retries"]) == ("invalid", "rule_invalid", False, 0, 1, 0)
    summaries = [result.summaries[(1, t["task"])] for t in trials] if memory else \
        [read_json(Path(t["trial_dir"]) / "summary.json") for t in trials]
    for summary in summaries:
        assert summary["rule_errors"] == 1 and summary["team"]["success"] is False
        assert summary["team"]["blocks"]["by_rule"].get("hear_before_finalize", 0) == 0  # no activation
    assert result.results["summary"]["invalid"] == 2


# ------------------------------------------------------------------------------------------------- patches
def context() -> dict:
    data = json.loads((LOOP_FIXTURES / "datasets" / "fixture-20.json").read_text())
    treatment = data["tasks"][:2]
    return {"treatment": treatment, "repos": {t: data["task_meta"][t]["repo"] for t in treatment}}


def apply(tmp_path: Path, base: Path, name: str) -> tuple[Path, Path, dict]:
    child = tmp_path / "versions" / "v001-r1"
    shutil.copytree(base, child)
    manifest = read_json(child / "manifest.json")
    write_json_atomic(child / "manifest.json", {**manifest, "name": "v001-r1", "parent": BASE_VERSION, "changes": []})
    out = tmp_path / "out"
    out.mkdir()
    ctx = context()
    fake_proposer.apply_patch(name, child, out, ctx)
    return child, out, ctx


def rule_names(rulebook: str) -> set[str]:
    return {node.name for node in ast.parse(rulebook).body if isinstance(node, ast.FunctionDef)}


@pytest.mark.parametrize("name", PATCHES)
def test_each_patch_edits_only_the_rulebook_and_writes_a_valid_plan(tmp_path, base, name):
    child, out, ctx = apply(tmp_path, base, name)
    changed = sorted(str(p.relative_to(child)) for p in child.rglob("*") if p.is_file()
                     and (not (base / p.relative_to(child)).is_file()
                          or (base / p.relative_to(child)).read_bytes() != p.read_bytes()))
    assert changed == (["manifest.json"] if name == "null" else ["manifest.json", "rulebook.py"])
    changes = read_json(child / "manifest.json")["changes"]
    if name == "null":
        assert changes == []
    else:
        assert changes[0]["component"] == "rule" and all(c["key"].startswith("rulebook.py:") for c in changes)
        assert (child / "rulebook.py").read_text().startswith((base / "rulebook.py").read_text())
    plan = json.loads((out / "check_plan.json").read_text())
    assert plan["treatment_tasks"] == ctx["treatment"]
    assert behaviour.problems(plan["expected"]) == []
    proposal = (out / "proposal.md").read_text()
    for heading in ("Evidence", "Diagnosis", "Change", "Expected effect", "Risk controls", "Generic justification"):
        assert f"## {heading}\n" in proposal
    assert not re.search(r"__[A-Z_0-9]+__", proposal + json.dumps(plan))  # every placeholder filled


def test_patch_specifics(tmp_path, base):
    rulebook, manifest = {}, {}
    for name in PATCHES:
        child, _, ctx = apply(tmp_path / name, base, name)
        rulebook[name] = (child / "rulebook.py").read_text()
        manifest[name] = read_json(child / "manifest.json")
    plain = (base / "rulebook.py").read_text()
    assert rulebook["null"] == plain
    assert rule_names(rulebook["good"]) - rule_names(plain) == {"hear_before_finalize"}
    assert len(rulebook["good"].encode()) < 12000
    assert rulebook["broken"] == rulebook["good"] and manifest["broken"]["changes"][0]["why"] == ""
    assert rule_names(rulebook["non_activating"]) - rule_names(plain) == {"read_before_post"}
    added = len(rulebook["oversize"].splitlines()) - len(plain.splitlines())
    assert len(rulebook["oversize"].encode()) > 12000 and added > 400
    assert ctx["treatment"][0] in rulebook["leaking"] and ctx["repos"][ctx["treatment"][0]] in rulebook["leaking"]


@pytest.mark.parametrize("name", PATCHES)
def test_each_patch_plan_against_the_default_scenario(tmp_path, base, name):
    """With the default scenario of the loop tests (every version but the base shows one block by
    hear_before_finalize), a child's trial shows the plan's signature for every patch but non_activating (blocks by
    read_before_post, never shown), and the base's trial never does (CP-7)."""
    child, out, _ = apply(tmp_path, base, name)
    expected = json.loads((out / "check_plan.json").read_text())["expected"]
    child_trial = trial_dirs(run(tmp_path / "child", child, BASE_SCENARIO, tasks=(TASK_B,)))[TASK_B]
    base_trial = trial_dirs(run(tmp_path / "base", base, BASE_SCENARIO, tasks=(TASK_B,)))[TASK_B]
    assert behaviour.holds(child_trial, expected) is (name != "non_activating")
    assert behaviour.count(base_trial, expected) == 0


def test_stage0_knobs_act_on_the_silo_files(tmp_path, base):
    """`long_prompt` (alias `long_rule`) and `extra_line` append to rulebook.py; `many_keys` rewrites the `note` of
    wiring.json (a file outside the surface of a `surface.arm: rules` run); `forbidden_file` adds notes.md."""
    child, out, ctx = apply(tmp_path, base, "good")
    before = (child / "rulebook.py").read_text()
    spec = {"extra_line": "# see __REPO_1__"}
    fake_proposer._stage0_knobs(child, out, {"long_rule", "many_keys", "forbidden_file"}, spec, ctx)
    after = (child / "rulebook.py").read_text()
    assert after.startswith(before) and len(after.splitlines()) == len(before.splitlines()) + 402
    assert after.endswith(f"# see {ctx['repos'][ctx['treatment'][0]]}\n")
    wiring = json.loads((child / "wiring.json").read_text())
    assert wiring["note"] == "rewritten by the many_keys knob"
    assert wiring["edges"] == json.loads((base / "wiring.json").read_text())["edges"]
    assert (child / "notes.md").is_file()
