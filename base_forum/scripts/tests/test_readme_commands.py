"""base_forum/README.md (phase 1 W5.7), checked as Q-M6-8 checks the Evolver's READMEs and guides.

- Every shell block (```sh, ```bash, ```shell) runs and exits 0, with the runner of Q-M6-8
  (decorum/evolver/tests/docs_commands.py): in a throw-away copy of the repository (decorum/ copied, base_forum/
  linked), each block as `bash -e -o pipefail` from the tree root. A block whose first line is `# needs a key ...`
  or `# not run: ...` is skipped by rule; synopses with placeholders are in ```text blocks and never run.
- The textual checks: none of the strings Q-M6-8 forbids, nor the removed launcher setting or kernel flag; the
  manager and its members, never the old lead's name; every tool, every rulebook key of v000-base and every command
  W5.7 names (`--version-dir`, `VERSION`, `RULE_MODE`, `STOP`, `run_baseline.sh`, `check.sh`, `new_version.sh`).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
README = ROOT / "base_forum" / "README.md"
sys.path.insert(0, str(ROOT / "decorum" / "evolver" / "tests"))
import docs_commands as dc  # noqa: E402

TOOLS = [
    "read", "bash", "edit", "write", "grep", "find", "ls",
    "post", "read_thread", "list_threads", "list_tasks", "open_thread", "join_thread", "wait",
    "submit_plan", "amend_plan", "assign_task", "reopen_task", "close_thread", "decide", "merge_member",
    "claim_task", "close_task", "propose_task",
]  # fmt: skip
FORBIDDEN = ["assign_workers", "finish(", "RULEBOOK=", "enforce.ts", "--repeats", "--canary", "--rulebook", "base_forum/runtime"]
NAMED = ["--version-dir", "VERSION", "RULE_MODE", "STOP", "run_baseline.sh", "check.sh", "new_version.sh", "--set", "--faux smoke", "--faux deadlock", "DRY_RUN=1"]


def body() -> str:
    return README.read_text()


def test_every_shell_block_of_the_readme_exits_zero(tmp_path: Path) -> None:
    report = dc.Report()
    dc.build_template(tmp_path / "template", tmp_path / "template-scratch", report.notes)
    dc.run_doc(README, tmp_path / "template", tmp_path / "doc", False, report)
    print(report.text())
    assert not report.of("failed"), "command blocks that exited non-zero:\n" + report.text()
    assert len(report.of("ran")) >= 7, "too few command blocks ran:\n" + report.text()
    skipped = {o.reason.split(":")[0] for o in report.of("skipped")}
    assert skipped <= {"needs a key", "not run"}, skipped


def test_no_forbidden_string_and_no_old_wording() -> None:
    text = body()
    assert not [f for f in FORBIDDEN if f in text]
    assert not re.search(r"\bauthority\b|\bworkers? of the forum\b", text, re.IGNORECASE), "say manager and members"
    assert "manager" in text and "members" in text


def test_every_tool_and_every_rulebook_key_is_named() -> None:
    text = body()
    assert not [t for t in TOOLS if f"`{t}`" not in text]
    rb = yaml.safe_load((ROOT / "decorum" / "versions" / "v000-base" / "rulebook.yaml").read_text())
    keys = [f"forum.{k}" for k in rb["forum"]] + [f"limits.{k}" for k in rb["limits"]]
    keys += sorted({f"thread_types.<type>.{k}" for t in rb["thread_types"].values() for k in t if "." in k})
    missing = [k for k in keys if f"`{k}`" not in text]
    assert not missing, missing
    assert "`norms`" in text and "`base-1`" in text


@pytest.mark.parametrize("name", NAMED)
def test_the_phase1_commands_and_settings_are_described(name: str) -> None:
    assert name in body()
