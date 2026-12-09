"""Q-E4-7: rendering `proposer_prompt.md` to `TASK.md` (06 WE4.5; 04 sections 11 and 12) (07-test-plan.md, E4), for
the Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md sections 4 to 6): edit only the files of the run's arm
(`rulebook.py`, `wiring.json`), a behaviour signature in the check plan, the size limits `limits.version_bytes` and
`limits.changed_lines`, the validator command, no kernel rule and no gate to run.
Free: no network, no key, no Docker."""

from __future__ import annotations

import json
import re

import pytest

from conftest import make_stand_in_silo_bench
from fixtures.e4 import support
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from pathlib import Path

from loop import behaviour, paths, proposer, workspace

PREFIXES = ("repo/", "evidence/", "out/", "tmp/")
GUIDES = f"repo/{paths.GUIDES_REL}/"
SILO = f"repo/{workspace.SILO_REFERENCE_DIR}/"
HEADINGS = ("Evidence", "Diagnosis", "Change", "Expected effect", "Risk controls", "Generic justification")
ROOT_FILES = ("TASK.md", "render_session.py", "behaviour.py")


def config(arm: str | None = None) -> dict:
    """The E4 test configuration with the Silo-Bench surface's limits (and, when given, the run's arm)."""
    cfg = {**support.config(), "limits": {"version_bytes": 12000, "changed_lines": 400}}
    return cfg if arm is None else {**cfg, "surface": {"arm": arm}}


def render(arm: str | None = None, **over) -> str:
    args = {"parent_id": "c000", "parent_version": support.BASE, "child_version": "v001-t1",
            "never_tasks": ["alpha-task", "beta-task"], "recent_ids": [],
            "candidates_table": "| id | outcome |\n| c000 | {base} |", "failure_digest": "digest {x}", **over}
    return proposer.render_task(config(arm), **args)


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """TASK.md for a child of c000, rendered and placed in its workspace (built with a stand-in Silo-Bench
    checkout, so that `repo/silo-bench/` holds the reference sources the prompt names)."""
    tmp = tmp_path_factory.mktemp("prompt")
    text = render()
    ws, _, _ = support.build(tmp, task_text=text, parent_name=support.BASE, parent_cid="c000", child_name="v001-t1",
                             silo_bench=make_stand_in_silo_bench(tmp / "silo-bench-stand-in"))
    yield text, ws
    workspace.remove(ws)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_q_e4_7_placeholders_filled_once(rendered):
    text, ws = rendered
    assert (ws.path / "TASK.md").read_text() == text
    for name in proposer.PLACEHOLDERS:
        assert "{" + name + "}" not in text
    flat = _flat(text)
    assert "the version you improve, a copy of `v000-silo-base` (candidate `c000`)" in flat
    assert "`evidence/candidates/c000/tasks/index.md`" in flat
    assert "in full for none and" in flat
    assert "exactly 2 of the tasks the parent never passed (alpha-task, beta-task)" in flat
    assert "You have 45 minutes." in flat
    assert "| c000 | {base} |" in text and "digest {x}" in text  # inserted text is not scanned again
    assert set(proposer.PLACEHOLDERS) == set(re.findall(r"{([a-z_]+)}", proposer.PROMPT_TEMPLATE.read_text()))


@pytest.mark.parametrize("arm, files, note", [
    ("rules", "`rulebook.py`", "This run evolves the rules only: `wiring.json` stays as it is"),
    ("topology", "`wiring.json`", "This run evolves the wiring only: `rulebook.py` stays as it is"),
    ("both", "`rulebook.py` and `wiring.json`", "Change one of them per candidate unless one idea truly needs both."),
    (None, "`rulebook.py` and `wiring.json`", "Change one of them per candidate unless one idea truly needs both."),
])
def test_q_e4_7_the_arm_names_the_files_a_candidate_may_change(arm, files, note):
    """`surface.arm` (`both` when the configuration names none): the prompt names the arm's files wherever it says
    what may be changed, and says what the arm holds fixed."""
    flat = _flat(render(arm))
    assert f"In this run you may change {files}. {note}" in flat
    assert f"Only {files} and `manifest.json` of your child may differ from the parent." in flat
    assert f"Edit only {files} and `manifest.json`: a change to any other file of it rejects the candidate." in flat
    assert f"Edit {files} in `repo/decorum/versions/v001-t1/`." in flat
    assert flat.count(f"only {files} and `manifest.json`") == 3 and flat.count(f" {files} ") >= 5


def test_q_e4_7_one_never_task_asks_for_one_treatment_task():
    text = render(parent_id="c003", parent_version="v003-r1", child_version="v005-r1", never_tasks=["alpha-task"],
                  recent_ids=["c004", "c002", "c001"], candidates_table="", failure_digest="")
    assert "exactly 1 of the tasks the parent never passed (alpha-task)" in _flat(text)
    assert "in full for c004, c002, c001 and" in _flat(text)


def test_q_e4_7_limits_headings_and_check_plan_shape(rendered):
    text, _ = rendered
    flat = _flat(text)
    assert "the two files together at most 12,000 bytes, and at most 400 changed lines (added plus deleted)" in flat
    for i, heading in enumerate(HEADINGS, 1):
        assert f"{i}. `## {heading}`" in flat
    plan = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
    assert set(plan) == {"treatment_tasks", "expected", "rationale", "expected_effect"}  # 02 section 5.4
    assert behaviour.problems(plan["expected"]) == [] and behaviour.form(plan["expected"]) == "appearance"
    assert '`"max_count": 0`' in text and "No other key in `expected`." in flat
    assert '{ "component": "rule", "key": "rulebook.py:<rule name>", "what": "...", "why": "..." }' in flat
    assert '{ "component": "prompt", "key": "wiring.json:<edges or prompt_changes>", "what": "...", "why": "..." }' in flat
    for metric in behaviour.METRICS:  # the prompt names every metric a signature can have, and every action
        assert f"`{metric}`" in text
    assert all(f"`{action}`" in text for action in behaviour.ACTIONS)
    removal = json.loads(re.search(r"A removed edge fits:\s+`(\{.*?\})`", text, re.S).group(1))
    assert behaviour.problems(removal) == [] and behaviour.form(removal) == "removal"


def test_q_e4_7_silo_surface_only_no_kernel_rules_no_lead_and_no_gate(rendered):
    """The prompt names only the Silo-Bench surface: no kernel rule key, hook or effect to write, no lead prompt or
    subagent, no check.sh; the validator command is the one a workspace holds."""
    text, ws = rendered
    flat = _flat(text)
    for gone in ("check.sh", "rulebook keys", "rules/<key>", "hooks.md", "`refuse`", "`hook`", "evolver/reference",
                 "max_rule_files", "forum.jsonl", "rulebook.yaml", "playbook", "lead.md", "subagent", "spawn",
                 "decorum/kernel", "decorum/prompts", "changes.md", "tests.md", "prompt_bytes"):
        assert gone not in text, gone
    assert "Edit only `rulebook.py` and `wiring.json` and `manifest.json`" in flat
    assert "{" + "{" not in text and "{%" not in text and "{#" not in text  # no template syntax in the prompt itself
    for path in workspace.editable_paths(ws):
        assert (ws.repo / path).is_file()
    commands = re.findall(r"```sh\n(.*?)\n```", text, re.S)[0].splitlines()
    assert commands[1] == "python3 repo/decorum/evolver_silo/silo/check_version.py repo/decorum/versions/v001-t1"
    assert (ws.path / commands[1].split()[1]).is_file() and (ws.path / commands[1].split()[2]).is_dir()
    assert commands[2].startswith("python3 render_session.py evidence/candidates/c000/tasks/<task>/attempt-1/"
                                  "sessions/agent-0/agent-0.jsonl")


def test_q_e4_7_count_command_runs_in_the_workspace(rendered, tmp_path):
    """The count command of the prompt runs from the workspace root with the exported behaviour.py, on an attempt
    folder as the digest writes it (here the Silo fixture trial's trace)."""
    import subprocess
    import shutil
    text, ws = rendered
    block = re.findall(r"```sh\n(.*?)\n```", text, re.S)[1]
    trial = ws.path.parent / "count-check"
    attempt = trial / "evidence/candidates/c000/tasks/t/attempt-1"
    fixture = Path(__file__).resolve().parent / "fixtures" / "trial-silo" / "agent" / "decorum"
    shutil.copytree(fixture, attempt)
    shutil.copyfile(ws.path / "behaviour.py", trial / "behaviour.py")
    out = subprocess.run(["sh", "-c", block], cwd=trial, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith(" 0")  # the fixture's team was never blocked by a rule
    messages = block.replace('{"metric": "rule_blocks", "min_count": 1}', '{"metric": "messages", "from": 0}')
    out = subprocess.run(["sh", "-c", messages], cwd=trial, capture_output=True, text=True, timeout=60)
    shutil.rmtree(trial)
    assert out.returncode == 0 and out.stdout.strip().endswith(" 2")  # agent 0 sent two messages


def _paths(text: str) -> list[str]:
    words = [w for token in re.findall(r"`([^`\n]+)`", text) for w in token.split()]
    return [w for w in words if "/" in w or re.search(r"\.(md|json|jsonl|py|ts|yaml)$", w)]


def test_q_e4_7_every_guide_the_prompt_names_is_a_guide_of_this_arm(rendered):
    """The guides the prompt names by file are the guides of this repository (the test workspace holds stand-ins),
    and every one of them but the map is named."""
    text, _ = rendered
    named = set(re.findall(r"`(0[0-9]-[a-z-]+\.md)`", text))
    real = {p.name for p in (paths.TREE / paths.GUIDES_REL).glob("0*.md")}
    assert named == real and (paths.TREE / paths.GUIDES_REL / "README.md").is_file()
    assert f"`{GUIDES}README.md`" in text


def test_q_e4_7_every_path_named_exists_and_none_is_outside_the_readable_set(rendered):
    text, ws = rendered
    for p in _paths(text):
        assert not p.startswith(("/", "~")) and ".." not in p, p
        concrete = p.replace("<id>", "c000").replace("<task>", "alpha").replace("attempt-N", "attempt-1")
        if concrete.startswith("out/"):
            assert (ws.path / "out").is_dir()  # written by the proposer
        elif concrete.startswith(GUIDES):
            assert (paths.TREE / concrete[len("repo/"):]).exists(), p  # the test source's guides are stand-ins
        elif concrete in workspace.SILO_REFERENCE:  # named relative to repo/silo-bench/
            assert (ws.path / SILO / concrete).is_file(), p
        elif concrete.startswith(PREFIXES) or concrete in ROOT_FILES:
            assert (ws.path / concrete).exists(), p
    assert (ws.path / "behaviour.py").is_file()
    named = [p for p in _paths(text) if p in workspace.SILO_REFERENCE]
    assert len(named) >= 5 and f"`{SILO}`" in text  # the engine's sources the prompt points at are all copied


def test_q_e4_7_no_critic_text_and_the_repair_prompt_is_fixed(rendered):
    text, _ = rendered
    assert "critic" not in text.lower()
    assert proposer.REPAIR_PROMPT.startswith("Stage 0 failed. Read out/check-result.json, fix, finish.\n\n")
    assert "{" not in proposer.REPAIR_PROMPT
    assert "check.sh" not in proposer.REPAIR_PROMPT and "playbook" not in proposer.REPAIR_PROMPT
    assert "template" not in proposer.REPAIR_PROMPT and "lead" not in proposer.REPAIR_PROMPT
    for named in ("rulebook_invalid", "wiring_invalid", "smoke_failed", "expected_vs_parent", "behaviour.py",
                  "python3 repo/decorum/evolver_silo/silo/check_version.py", "manifest.json"):
        assert named in _flat(proposer.REPAIR_PROMPT), named
    assert proposer.session_prompt(text) == proposer.FIXED_SENTENCE + "\n\n" + text
