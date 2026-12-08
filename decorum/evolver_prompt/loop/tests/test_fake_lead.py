"""The prompt Evolver's fakes (docs/PRDs/evolver-prompt/PLAN.md 4.2 `fake/`): the fake backend copies the lead
fixture trial and writes the scenario's behaviour activations into it, so `loop/behaviour.py` counts exactly what the
scenario asked; the fake proposer's six patches edit only `playbook/lead.md` and carry behaviour-signature plans."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import jsonschema
import pytest

from conftest import CONTRACTS, FIXTURES, LOOP_FIXTURES
from e1_support import BASE_SCENARIO, BASE_VERSION, EXPECTED, LEAD_BASE_MD, lead_base
from loop import behaviour, hashes
from loop.archive import read_json, write_json_atomic
from loop.backend import EvalRequest
from loop.fake import proposer as fake_proposer
from loop.fake.backend import MODELS, FakeBackend
from loop.fake.scenario import Scenario

VALIDATOR = jsonschema.Draft202012Validator(json.loads((CONTRACTS / "results.schema.json").read_text()))
DATASET_2 = LOOP_FIXTURES / "datasets" / "fixture-2.json"
TASK_A, TASK_B = json.loads(DATASET_2.read_text())["tasks"]
KERNEL = "7" * 64
PATCHES = ("good", "null", "broken", "non_activating", "oversize", "leaking")
PYTEST = r"\bpytest\b"


@pytest.fixture
def base(tmp_path) -> Path:
    return lead_base(tmp_path / "versions" / BASE_VERSION, FIXTURES / "v000-base")


def run(tmp_path: Path, version: Path, data: dict, *, memory: bool = False, tasks=None):
    backend = FakeBackend(Scenario(data), None if memory else tmp_path, memory=memory, kernel_sha256=KERNEL)
    req = EvalRequest(version, DATASET_2, tmp_path / "eval" / "full-1", "full", "c001", 2, 45.0,
                      hashes.hash_version(version), tasks=tasks, mode="lead")
    return backend.evaluate(req)


def trial_dirs(result) -> dict[str, Path]:
    return {t["task"]: Path(t["trial_dir"]) for e in result.results["attempts"] for t in e["trials"]}


def test_base_version_is_v000_base_plus_the_lead_prompt(base):
    manifest = read_json(base / "manifest.json")
    assert manifest["name"] == BASE_VERSION and manifest["parent"] == "v000-base"
    assert manifest["parent_sha256"] == hashes.hash_version(FIXTURES / "v000-base")
    assert [(c["component"], c["key"]) for c in manifest["changes"]] == [("prompt", "playbook/lead.md")]
    assert (base / "playbook" / "lead.md").read_text() == LEAD_BASE_MD.read_text()
    assert (base / "team" / "tester.md").is_file() and (base / "team" / "reviewer.md").is_file()


def test_a_fake_trial_is_the_lead_fixture_with_the_requested_models(tmp_path, base):
    """No activation: the trial is the faux lead's (3 spawns, one a fork of sub-1), its sessions name the models
    results.json requests, and results.json passes the frozen schema with mode lead."""
    result = run(tmp_path, base, {})
    assert result.status == "complete" and VALIDATOR.is_valid(result.results)
    assert result.results["mode"] == "lead" and result.results["models"] == MODELS
    trial = trial_dirs(result)[TASK_A]
    summary = read_json(trial / "summary.json")
    assert summary["mode"] == "lead" and summary["lead"]["spawns"] == 3
    profile = behaviour.profile(trial)
    assert (profile["spawns"], profile["forks"], profile["by_role"]) == (3, 1, {"general": 3})
    assert sorted(p.name for p in (trial / "sessions").iterdir()) == ["lead", "sub-1", "sub-2", "sub-3"]
    assert result.fingerprint["models_returned"] == sorted(MODELS.values())
    assert not (trial / "forum.jsonl").exists()


ACTIVATIONS = [  # (activation, signature counted, expected count)
    ({"metric": "spawns", "role": "tester", "count": 2}, {"metric": "spawns", "role": "tester"}, 2),
    ({"metric": "spawns", "role": "tester", "count": 0}, {"metric": "spawns", "role": "tester"}, 0),
    ({"metric": "spawns", "role": "general", "count": 0}, {"metric": "spawns", "role": "general"}, 0),
    ({"metric": "spawns", "role": "general", "count": 5}, {"metric": "spawns"}, 5),
    ({"metric": "spawns", "fork": True, "count": 2}, {"metric": "spawns", "fork": True}, 2),
    ({"metric": "spawns", "role": "reviewer", "fork": False, "count": 1}, {"metric": "spawns", "role": "reviewer"}, 1),
    ({"metric": "commands", "command": "python -m pytest -q", "scope": "subagents", "count": 1},
     {"metric": "commands", "pattern": PYTEST, "scope": "subagents"}, 1),
    ({"metric": "commands", "command": "python -m pytest -q", "scope": "lead", "count": 3},
     {"metric": "commands", "pattern": PYTEST, "scope": "lead"}, 3),
    ({"metric": "commands", "command": "python -m pytest -q", "count": 2},
     {"metric": "commands", "pattern": PYTEST, "scope": "all"}, 2),
    ({"metric": "commands", "command": "cat x", "pattern": r"^(cat|test|echo)\b", "scope": "all", "count": 0},
     {"metric": "commands", "pattern": r"^(cat|test|echo)\b", "scope": "all"}, 0),
]


@pytest.mark.parametrize("activation,signature,expected", ACTIVATIONS,
                         ids=[f"{a['metric']}-{i}" for i, (a, _, _) in enumerate(ACTIVATIONS)])
def test_each_activation_knob_gives_exactly_the_count_asked(tmp_path, base, activation, signature, expected):
    """Set semantics: after the activation the trial's behaviour.count of its signature is `count`, whatever the
    fixture held; the other task's trial (no activation) keeps the fixture's behaviour."""
    data = {"calls": {"eval/full-1": {"activation_on": [[TASK_A, 1, activation]]}}}
    result = run(tmp_path, base, data)
    assert result.status == "complete" and VALIDATOR.is_valid(result.results)
    trials = trial_dirs(result)
    assert behaviour.count(trials[TASK_A], signature) == expected
    assert behaviour.profile(trials[TASK_B])["spawns"] == 3
    summary = read_json(trials[TASK_A] / "summary.json")
    subs = summary["lead"]["subagents"]
    assert summary["lead"]["spawns"] == len(subs)
    sub_folders = {p.name for p in (trials[TASK_A] / "sessions").iterdir()} - {"lead"}
    assert sub_folders == {s["name"] for s in subs}  # one session folder per accepted spawn, no more
    assert all(len(list((trials[TASK_A] / "sessions" / n).glob("*.jsonl"))) == 1 for n in sub_folders | {"lead"})


def test_a_version_activation_applies_to_every_trial_and_a_call_activation_after_it(tmp_path, base):
    tester = {"metric": "spawns", "role": "tester", "count": 1}
    data = {"versions": {"*": {"activation": tester}},
            "calls": {"eval/full-1": {"activation_on": [[TASK_B, 1, {**tester, "count": 4}]]}}}
    trials = trial_dirs(run(tmp_path, base, data))
    assert behaviour.count(trials[TASK_A], EXPECTED) == 1 and behaviour.count(trials[TASK_B], EXPECTED) == 4
    assert behaviour.count(trials[TASK_A], {"metric": "spawns", "role": "general"}) == 3


def test_memory_mode_injects_spawns_and_refuses_commands(tmp_path, base):
    tester = {"metric": "spawns", "role": "tester", "count": 2}
    memory = run(tmp_path, base, {"versions": {"*": {"activation": tester}}}, memory=True)
    summary = memory.summaries[(1, TASK_A)]
    assert [s["role"] for s in summary["lead"]["subagents"]].count("tester") == 2
    assert not (tmp_path / "eval").exists()
    with pytest.raises(ValueError, match="memory mode"):
        run(tmp_path, base, {"versions": {"*": {"activation": {"metric": "commands", "command": "pytest",
                                                                "count": 1}}}}, memory=True)


@pytest.mark.parametrize("bad", [{"metric": "rules", "count": 1}, {"metric": "spawns", "count": -1},
                                 {"metric": "commands", "count": 1}, {"metric": "spawns", "scope": "x", "count": 1}])
def test_a_malformed_activation_is_refused(tmp_path, base, bad):
    with pytest.raises(ValueError):
        run(tmp_path, base, {"versions": {"*": {"activation": bad}}})


def test_the_rule_error_knob_gives_a_valid_failed_trial_without_activation(tmp_path, base):
    """A lead trial is never rule_invalid (results.schema.json): `rule_error_on` and outcome `E` give a valid failed
    trial (reward 0) that keeps the fixture's behaviour (no activation)."""
    data = {"versions": {"*": {"activation": {"metric": "spawns", "role": "tester", "count": 1}}},
            "calls": {"eval/full-1": {"rule_error_on": [[TASK_A, 1]], "outcomes": {TASK_B: "E"}}}}
    result = run(tmp_path, base, data)
    assert VALIDATOR.is_valid(result.results)
    for trial in result.results["attempts"][0]["trials"]:
        assert (trial["outcome"], trial["validity"], trial["valid"], trial["reward"], trial["rule_errors"]) == \
            ("failed", "valid", True, 0, 0)
        assert behaviour.count(Path(trial["trial_dir"]), EXPECTED) == 0
    assert result.results["summary"]["invalid"] == 0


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


@pytest.mark.parametrize("name", PATCHES)
def test_each_patch_edits_only_the_lead_prompt_and_writes_a_valid_plan(tmp_path, base, name):
    child, out, ctx = apply(tmp_path, base, name)
    changed = sorted(str(p.relative_to(child)) for p in child.rglob("*") if p.is_file()
                     and (not (base / p.relative_to(child)).is_file()
                          or (base / p.relative_to(child)).read_bytes() != p.read_bytes()))
    assert changed == (["manifest.json"] if name == "null" else ["manifest.json", "playbook/lead.md"])
    changes = read_json(child / "manifest.json")["changes"]
    if name == "null":
        assert changes == []
    else:
        assert changes[0]["component"] == "prompt" and {c["key"] for c in changes} == {"playbook/lead.md"}
        assert (child / "playbook" / "lead.md").read_text().startswith(LEAD_BASE_MD.read_text())
    plan = json.loads((out / "check_plan.json").read_text())
    assert plan["treatment_tasks"] == ctx["treatment"]
    assert behaviour.problems(plan["expected"]) == []
    proposal = (out / "proposal.md").read_text()
    for heading in ("Evidence", "Diagnosis", "Change", "Expected effect", "Risk controls", "Generic justification"):
        assert f"## {heading}\n" in proposal
    assert not re.search(r"__[A-Z_0-9]+__", proposal + json.dumps(plan))  # every placeholder filled


def test_patch_specifics(tmp_path, base):
    lead = {}
    for name in PATCHES:
        child, _, ctx = apply(tmp_path / name, base, name)
        lead[name] = (child / "playbook" / "lead.md").read_text()
    template = re.compile(r"\{\{|\{%|\{#")
    assert "role `tester`" in lead["good"] and not template.search(lead["good"])
    assert template.search(lead["broken"])
    assert "role `reviewer`" in lead["non_activating"] and "tester" not in lead["non_activating"].split("##")[-1]
    added = len(lead["oversize"].splitlines()) - len(LEAD_BASE_MD.read_text().splitlines())
    assert len(lead["oversize"].encode()) > 6000 and added > 400
    assert len(lead["good"].encode()) < 6000
    assert ctx["treatment"][0] in lead["leaking"] and ctx["repos"][ctx["treatment"][0]] in lead["leaking"]
    assert lead["null"] == LEAD_BASE_MD.read_text()


@pytest.mark.parametrize("name", PATCHES)
def test_each_patch_plan_against_the_default_scenario(tmp_path, base, name):
    """With the default scenario of the loop tests (every version but the base spawns one tester), a child's trial
    shows the plan's signature for every patch but non_activating (reviewer spawns, never shown), and the base's
    trial never does (CP-7)."""
    child, out, _ = apply(tmp_path, base, name)
    expected = json.loads((out / "check_plan.json").read_text())["expected"]
    child_trial = trial_dirs(run(tmp_path / "child", child, BASE_SCENARIO, tasks=(TASK_B,)))[TASK_B]
    base_trial = trial_dirs(run(tmp_path / "base", base, BASE_SCENARIO, tasks=(TASK_B,)))[TASK_B]
    assert behaviour.holds(child_trial, expected) is (name != "non_activating")
    assert behaviour.count(base_trial, expected) == 0


def test_stage0_knobs_act_on_the_lead_prompt(tmp_path, base):
    """`long_prompt` (alias `long_rule`) and `extra_line` append to playbook/lead.md; `many_keys` touches
    rulebook.yaml, outside the prompt surface; `forbidden_file` adds notes.md."""
    child, out, ctx = apply(tmp_path, base, "good")
    before = (child / "playbook" / "lead.md").read_text()
    spec = {"extra_line": "- see __REPO_1__"}
    fake_proposer._stage0_knobs(child, out, {"long_rule", "many_keys", "forbidden_file"}, spec, ctx)
    after = (child / "playbook" / "lead.md").read_text()
    assert after.startswith(before) and len(after.splitlines()) == len(before.splitlines()) + 402
    assert after.endswith(f"- see {ctx['repos'][ctx['treatment'][0]]}\n")
    assert (child / "rulebook.yaml").read_text() != (base / "rulebook.yaml").read_text()
    assert (child / "notes.md").is_file()
