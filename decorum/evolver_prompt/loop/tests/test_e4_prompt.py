"""Q-E4-7: rendering `proposer_prompt.md` to `TASK.md` (06 WE4.5; 04 sections 11 and 12) (07-test-plan.md, E4), for
the prompt surface (docs/PRDs/evolver-prompt/PLAN.md 4.2): edit only playbook/lead.md, a behaviour signature in the
check plan, the size limits `limits.prompt_bytes` and `limits.changed_lines`, no rules and no gate.
Free: no network, no key, no Docker."""

from __future__ import annotations

import json
import re

import pytest

from test_e4_workspace import prompt_source
from fixtures.e4 import support
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from pathlib import Path

from loop import behaviour, proposer, workspace

PREFIXES = ("repo/", "evidence/", "out/", "tmp/")
HEADINGS = ("Evidence", "Diagnosis", "Change", "Expected effect", "Risk controls", "Generic justification")
ROOT_FILES = ("TASK.md", "render_session.py", "behaviour.py")


def config() -> dict:
    """The E4 test configuration with the prompt surface's limits."""
    return {**support.config(), "limits": {"prompt_bytes": 12000, "changed_lines": 400}}


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """TASK.md for a child of c000, rendered and placed in its workspace."""
    tmp = tmp_path_factory.mktemp("prompt")
    text = proposer.render_task(config(), parent_id="c000", parent_version="v000-base",
                                child_version="v001-t1", never_tasks=["alpha-task", "beta-task"], recent_ids=[],
                                candidates_table="| id | outcome |\n| c000 | {base} |", failure_digest="digest {x}")
    ws, _, _ = support.build(tmp, source=prompt_source(tmp), task_text=text, parent_name="v000-base", parent_cid="c000", child_name="v001-t1")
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
    assert "the version you improve, a copy of `v000-base` (candidate `c000`)" in flat
    assert "`evidence/candidates/c000/tasks/index.md`" in flat
    assert "in full for none and" in flat
    assert "exactly 2 of the tasks the parent never passed (alpha-task, beta-task)" in flat
    assert "You have 45 minutes." in flat
    assert "| c000 | {base} |" in text and "digest {x}" in text  # inserted text is not scanned again


def test_q_e4_7_one_never_task_asks_for_one_treatment_task():
    text = proposer.render_task(config(), parent_id="c003", parent_version="v003-r1", child_version="v005-r1",
                                never_tasks=["alpha-task"], recent_ids=["c004", "c002", "c001"],
                                candidates_table="", failure_digest="")
    assert "exactly 1 of the tasks the parent never passed (alpha-task)" in _flat(text)
    assert "in full for c004, c002, c001 and" in _flat(text)


def test_q_e4_7_limits_headings_and_check_plan_shape(rendered):
    text, _ = rendered
    flat = _flat(text)
    assert "`playbook/lead.md` at most 12,000 bytes, and at most 400 changed lines" in flat
    for i, heading in enumerate(HEADINGS, 1):
        assert f"{i}. `## {heading}`" in flat
    plan = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
    assert set(plan) == {"treatment_tasks", "expected", "rationale", "expected_effect"}  # 02 section 5.4
    assert behaviour.problems(plan["expected"]) == [] and behaviour.form(plan["expected"]) == "appearance"
    assert '`"max_count": 0`' in text and "No other key in `expected`." in flat
    assert '{ "component": "prompt", "key": "playbook/lead.md", "what": "...", "why": "..." }' in flat


def test_q_e4_7_prompt_surface_only_no_rules_and_no_gate(rendered):
    """The prompt names only the prompt surface: no rule, rulebook key, hook or effect to write, no check.sh."""
    text, ws = rendered
    flat = _flat(text)
    for gone in ("check.sh", "rulebook keys", "rules/<key>", "hooks.md", "`refuse`", "`rule`", "`hook`",
                 "evolver/guides", "evolver/reference", "max_rule_files", "forum.jsonl"):
        assert gone not in text, gone
    assert "Edit only `playbook/lead.md` and `manifest.json`" in flat
    assert "{" + "{" not in text and "{%" not in text and "{#" not in text  # no template syntax in the prompt itself
    for path in workspace.editable_paths(ws):
        assert (ws.repo / path).exists() or path.endswith("lead.md")


def test_q_e4_7_count_command_runs_in_the_workspace(rendered, tmp_path):
    """The count command of the prompt runs from the workspace root with the exported behaviour.py."""
    import subprocess
    import shutil
    text, ws = rendered
    block = re.findall(r"```sh\n(.*?)\n```", text, re.S)[1]
    trial = ws.path.parent / "count-check"
    attempt = trial / "evidence/candidates/c000/tasks/t/attempt-1"
    lead = Path(__file__).resolve().parent / "fixtures" / "trial-lead" / "agent" / "decorum"
    shutil.copytree(lead, attempt)
    shutil.copyfile(ws.path / "behaviour.py", trial / "behaviour.py")
    out = subprocess.run(["sh", "-c", block], cwd=trial, capture_output=True, text=True, timeout=60)
    shutil.rmtree(trial)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith(" 0")  # the fixture's lead gave no tester role


def _paths(text: str) -> list[str]:
    words = [w for token in re.findall(r"`([^`\n]+)`", text) for w in token.split()]
    return [w for w in words if "/" in w or re.search(r"\.(md|json|jsonl|py|ts|yaml)$", w)]


def test_q_e4_7_every_path_named_exists_and_none_is_outside_the_readable_set(rendered):
    text, ws = rendered
    for p in _paths(text):
        assert not p.startswith(("/", "~")) and ".." not in p, p
        concrete = p.replace("<id>", "c000").replace("<task>", "alpha").replace("attempt-N", "attempt-1")
        if concrete.startswith("out/"):
            assert (ws.path / "out").is_dir()  # written by the proposer
        elif concrete.endswith("/playbook/lead.md"):
            assert (ws.path / concrete).parent.is_dir(), p  # the test parent (a contract fixture) has no lead.md yet
        elif concrete.startswith(("repo/decorum/kernel/", "repo/decorum/prompts/")):
            assert (workspace.paths.TREE / concrete[len("repo/"):]).exists(), p  # the test source has stand-ins
        elif concrete.startswith(PREFIXES) or concrete in ROOT_FILES:
            assert (ws.path / concrete).exists(), p
    assert (ws.path / "behaviour.py").is_file()


def test_q_e4_7_no_critic_text_and_the_repair_prompt_is_fixed(rendered):
    text, _ = rendered
    assert "critic" not in text.lower()
    assert proposer.REPAIR_PROMPT.startswith("Stage 0 failed. Read out/check-result.json, fix, finish.\n\n")
    assert "{" not in proposer.REPAIR_PROMPT
    assert "check.sh" not in proposer.REPAIR_PROMPT and "rule" not in proposer.REPAIR_PROMPT.replace("rules", "")
    assert "playbook/lead.md" in proposer.REPAIR_PROMPT and "behaviour.py" in proposer.REPAIR_PROMPT
    assert proposer.session_prompt(text) == proposer.FIXED_SENTENCE + "\n\n" + text
