"""Q-E4-7: rendering `proposer_prompt.md` to `TASK.md` (06 WE4.5; 04 sections 11 and 12) (07-test-plan.md, E4).
Free: no network, no key, no Docker."""

from __future__ import annotations

import json
import re

import pytest

from fixtures.e4 import support
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from loop import proposer, workspace

PREFIXES = ("repo/", "evidence/", "out/", "tmp/")
HEADINGS = ("Evidence", "Diagnosis", "Change", "Expected effect", "Risk controls", "Generic justification")


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """TASK.md for a child of c000, rendered and placed in its workspace."""
    tmp = tmp_path_factory.mktemp("prompt")
    text = proposer.render_task(support.config(), parent_id="c000", parent_version="v000-base",
                                child_version="v001-t1", never_tasks=["alpha-task", "beta-task"], recent_ids=[],
                                candidates_table="| id | outcome |\n| c000 | {base} |", failure_digest="digest {x}")
    ws, _, _ = support.build(tmp, task_text=text, parent_name="v000-base", parent_cid="c000", child_name="v001-t1")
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
    assert "It is a copy of `v000-base` (candidate `c000`)" in flat
    assert "`evidence/candidates/c000/tasks/index.md`" in flat
    assert "in full for none and" in flat
    assert "exactly 2 of the tasks the parent never passed (alpha-task, beta-task)" in flat
    assert "You have 45 minutes." in flat
    assert "| c000 | {base} |" in text and "digest {x}" in text  # inserted text is not scanned again


def test_q_e4_7_one_never_task_asks_for_one_treatment_task():
    text = proposer.render_task(support.config(), parent_id="c003", parent_version="v003-r1", child_version="v005-r1",
                                never_tasks=["alpha-task"], recent_ids=["c004", "c002", "c001"],
                                candidates_table="", failure_digest="")
    assert "exactly 1 of the tasks the parent never passed (alpha-task)" in _flat(text)
    assert "in full for c004, c002, c001 and" in _flat(text)


def test_q_e4_7_limits_headings_and_check_plan_shape(rendered):
    text, _ = rendered
    flat = _flat(text)
    assert ("at most 2 rule files changed or added, 3 rulebook keys changed, and 150 changed lines" in flat)
    for i, heading in enumerate(HEADINGS, 1):
        assert f"{i}. `## {heading}`" in flat
    plan = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
    assert set(plan) == {"treatment_tasks", "expected", "rationale", "expected_effect"}  # 02 section 5.4
    assert set(plan["expected"]) == {"rule", "hook", "effect", "min_count"}
    assert '`"max_count": 0`' in text and "`allow` is not an accepted effect" in flat


def test_q_e4_7_gate_command_matches_the_workspace_gate(rendered):
    text, ws = rendered
    assert "`" + " ".join(workspace.workspace_gate_argv(ws)) + "`" in text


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
        elif concrete.startswith(PREFIXES) or concrete in ("TASK.md", "render_session.py"):
            assert (ws.path / concrete).exists(), p
    assert (ws.repo / "decorum/kernel/src/testing.ts").exists()


def test_q_e4_7_no_critic_text_and_the_repair_prompt_is_fixed(rendered):
    text, _ = rendered
    assert "critic" not in text.lower()
    assert proposer.REPAIR_PROMPT.startswith("Stage 0 failed. Read out/check-result.json, fix, finish.\n\n")
    assert "{" not in proposer.REPAIR_PROMPT
    assert proposer.session_prompt(text) == proposer.FIXED_SENTENCE + "\n\n" + text
