"""The on-demand session render `render_session.py` (07-test-plan.md Q-E3-6; 04 section 8, EP-29 to EP-31)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

import pytest

from conftest import EVOLVER, FIXTURES
from loop import render_session

SESSION = next((FIXTURES / "trial-decisions/agent/decorum/sessions/m2").glob("*.jsonl"))
# the tool call id of m2's refused call, as forum.jsonl records it
FORUM = (FIXTURES / "trial-decisions/agent/decorum/forum.jsonl").read_text().splitlines()
REFUSED_CALL = next(e["tool_call_id"] for e in map(json.loads, FORUM)
                    if e["kind"] == "decision" and e["effect"] == "refuse" and e["member"] == "m2")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A workspace root with a copied session file, as the proposer sees it."""
    session = tmp_path / "evidence/candidates/c000/tasks/t/attempt-1/sessions/m2.jsonl"
    session.parent.mkdir(parents=True)
    shutil.copy(SESSION, session)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def blocks(text: str) -> list[tuple[int, str]]:
    return [(int(n), role) for n, role in re.findall(r"^### L(\d+) · (.+)$", text, re.M)]


SESSION_ARG = "evidence/candidates/c000/tasks/t/attempt-1/sessions/m2.jsonl"


def test_q_e3_6_render_session_range_roles_and_stdout(workspace, capsys):
    """Q-E3-6 (EP-29): one block per line, headed by L<n> and the role; --from and --to select lines; standard
    output without --out."""
    assert render_session.main([SESSION_ARG, "--from", "3", "--to", "8"]) == 0
    out = capsys.readouterr().out
    lines = SESSION.read_text().splitlines()
    roles = []
    for line in lines[2:8]:
        msg = json.loads(line).get("message", {})
        role = {"toolResult": "tool result"}.get(msg.get("role"), msg.get("role"))
        if role == "assistant" and any(i.get("type") == "toolCall" for i in msg.get("content", [])):
            role = "tool call"
        roles.append(role or json.loads(line)["type"])
    assert blocks(out) == list(zip(range(3, 9), roles))
    assert {"user", "tool call", "tool result"} <= set(roles)
    assert render_session.main([SESSION_ARG]) == 0
    assert [n for n, _ in blocks(capsys.readouterr().out)] == list(range(1, len(lines) + 1))


def test_q_e3_6_render_session_grep_clip_and_out(workspace, capsys):
    """Q-E3-6 (EP-29, EP-30): --grep keeps matching blocks with one block of context each side; texts are clipped
    at --max-chars by the rule of EP-22; --out writes only under out/."""
    lines = SESSION.read_text().splitlines()
    hits = [i for i, line in enumerate(lines, 1) if REFUSED_CALL in line]
    assert hits
    assert render_session.main([SESSION_ARG, "--grep", REFUSED_CALL, "--out", "out/sessions/m2.md",
                                "--max-chars", "40"]) == 0
    assert capsys.readouterr().out == ""
    text = (workspace / "out/sessions/m2.md").read_text()
    expected = sorted({n for h in hits for n in (h - 1, h, h + 1) if 1 <= n <= len(lines)})
    assert [n for n, _ in blocks(text)] == expected
    bodies = re.split(r"^### L\d+ · .+$", text, flags=re.M)[1:]
    for body in bodies:
        body = body.strip()
        assert len(body) <= 40 or re.fullmatch(r".{20} \.\.\. \[\d+ chars cut\] \.\.\. .{20}", body, re.S)
    assert render_session.clip("a" * 10 + "b" * 10, 10) == "aaaaa ... [10 chars cut] ... bbbbb"

    for bad in ("../escape.md", "evidence/x.md", str(workspace.parent / "out/x.md")):
        assert render_session.main([SESSION_ARG, "--out", bad]) == 2
    assert sorted(p.relative_to(workspace).as_posix() for p in workspace.rglob("*") if p.is_file()) == [
        SESSION_ARG, "out/sessions/m2.md"]
    assert not (workspace.parent / "escape.md").exists()


def test_q_e3_6_render_session_unknown_line_shapes(workspace, capsys):
    """Q-E3-6 (EP-31): the session format is opaque; an unknown line shape is printed as clipped JSON or text and
    never makes the render fail."""
    odd = workspace / "odd.jsonl"
    odd.write_bytes(b'not json at all\n[1, 2, 3]\n{"weird": {"deep": 1}}\n{"message": {"role": 5, "content": 7}}\n'
                    b'{"message": {"role": "user", "content": [1, {"type": "image"}, {"text": "hi"}]}}\n\n'
                    b'{"role": "system", "text": "rules"}\n"\xff\xfe"\n')
    assert render_session.main([str(odd), "--max-chars", "1500"]) == 0
    out = capsys.readouterr().out
    assert blocks(out) == [(1, "raw"), (2, "line"), (3, "line"), (4, "line"), (5, "user"), (6, "raw"), (7, "system"),
                           (8, "line")]
    assert '{"weird": {"deep": 1}}' in out and "hi" in out and "rules" in out


def test_q_e3_6_render_session_runs_as_a_script(workspace):
    """Q-E3-6: the copied script runs on its own with the standard library (from the workspace root)."""
    script = workspace / "render_session.py"
    shutil.copy(EVOLVER / "loop" / "render_session.py", script)
    run = subprocess.run([sys.executable, "-I", str(script), SESSION_ARG, "--to", "2"], cwd=workspace,
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    assert [n for n, _ in blocks(run.stdout)] == [1, 2]


def test_q_e3_6_render_session_adds_no_folder_to_the_import_path(workspace):
    """Q-E3-6 (EP-30): run as a script from the workspace root, it imports nothing from the root or its parent:
    a planted `json.py` or `pathlib.py` in either is never loaded."""
    script = workspace / "render_session.py"
    shutil.copy(EVOLVER / "loop" / "render_session.py", script)
    for folder in (workspace, workspace.parent):
        for module in ("json", "pathlib"):
            (folder / f"{module}.py").write_text(f"raise SystemExit('planted {module}.py was imported')\n")
    run = subprocess.run([sys.executable, str(script), SESSION_ARG, "--to", "1"], cwd=workspace,
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    assert [n for n, _ in blocks(run.stdout)] == [1]
