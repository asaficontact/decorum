"""The on-demand session render `render_session.py` (07-test-plan.md Q-E3-6; 04 section 8, EP-29 to EP-31) from a
workspace root, on an agent's session of the Silo fixture trial (the format Silo-Bench's bridge writes: a `session`
line, the prompts, then per turn the reply, its tool calls and their results). `test_silo_digest.py` has the text of
each kind of block (blocked calls, rule errors, failed model calls)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

import pytest

from conftest import EVOLVER, LOOP_FIXTURES
from loop import render_session

SESSION = LOOP_FIXTURES / "trial-silo" / "agent" / "decorum" / "sessions" / "agent-2" / "agent-2.jsonl"
LINES = render_session.split_lines(SESSION.read_text())
# agent 2's first message to another agent: a tool call line, with its result after it
SENT = next(i for i, line in enumerate(LINES, 1)
            if json.loads(line).get("type") == "tool_call" and json.loads(line).get("tool") == "send_message")
SESSION_ARG = "evidence/candidates/c000/tasks/t/attempt-1/sessions/agent-2/agent-2.jsonl"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A workspace root with a copied session file, as the proposer sees it."""
    session = tmp_path / SESSION_ARG
    session.parent.mkdir(parents=True)
    shutil.copy(SESSION, session)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def blocks(text: str) -> list[tuple[int, str]]:
    return [(int(n), kind) for n, kind in re.findall(r"^### L(\d+) · (.+)$", text, re.M)]


def kind_of(line: str) -> str:
    """What heads a session line's block: its round (when it has one), then a prompt's or reply's role, else the
    kind of line."""
    obj = json.loads(line)
    label = obj["message"]["role"] if obj["type"] == "message" else obj["type"].replace("_", " ")
    return f"round {obj['round']} · {label}" if "round" in obj else label


def test_q_e3_6_render_session_range_roles_and_stdout(workspace, capsys):
    """Q-E3-6 (EP-29): one block per line, headed by L<n>, the round and the kind of line; --from and --to select
    lines; standard output without --out."""
    assert render_session.main([SESSION_ARG, "--from", "3", "--to", "8"]) == 0
    out = capsys.readouterr().out
    kinds = [kind_of(line) for line in LINES[2:8]]
    assert blocks(out) == list(zip(range(3, 9), kinds))
    assert {"round 0 · user", "round 1 · assistant", "round 1 · tool call", "round 1 · tool result"} <= set(kinds)
    assert render_session.main([SESSION_ARG]) == 0
    whole = blocks(capsys.readouterr().out)
    assert whole == [(n, kind_of(line)) for n, line in enumerate(LINES, 1)] and whole[0] == (1, "session")
    assert render_session.main([SESSION_ARG, "--from", "0", "--to", "9999"]) == 0  # a range past the file's ends
    assert [n for n, _ in blocks(capsys.readouterr().out)] == list(range(1, len(LINES) + 1))
    assert render_session.main([SESSION_ARG, "--from", "9", "--to", "3"]) == 0 and capsys.readouterr().out == ""


def test_q_e3_6_render_session_grep_clip_and_out(workspace, capsys):
    """Q-E3-6 (EP-29, EP-30): --grep keeps matching blocks with one block of context each side; texts are clipped
    at --max-chars by the rule of EP-22; --out writes only under out/."""
    needle = "send_message"
    hits = [i for i, line in enumerate(LINES, 1) if needle in line]
    assert SENT in hits
    assert render_session.main([SESSION_ARG, "--grep", needle, "--out", "out/sessions/agent-2.md",
                                "--max-chars", "40"]) == 0
    assert capsys.readouterr().out == ""
    text = (workspace / "out/sessions/agent-2.md").read_text()
    expected = sorted({n for h in hits for n in (h - 1, h, h + 1) if 1 <= n <= len(LINES)})
    assert [n for n, _ in blocks(text)] == expected
    bodies = re.split(r"^### L\d+ · .+$", text, flags=re.M)[1:]
    # a block is its heading, an empty line, the clipped text and a line break; an empty line parts two blocks
    bodies = [body[2:-1] if i == len(bodies) - 1 else body[2:-2] for i, body in enumerate(bodies)]
    for body in bodies:
        assert len(body) <= 40 or re.fullmatch(r".{20} \.\.\. \[\d+ chars cut\] \.\.\. .{20}", body, re.S)
    assert any("chars cut" in body for body in bodies)  # the prompts are longer than 40 characters
    assert render_session.clip("a" * 10 + "b" * 10, 10) == "aaaaa ... [10 chars cut] ... bbbbb"

    for bad in ("../escape.md", "evidence/x.md", str(workspace.parent / "out/x.md")):
        assert render_session.main([SESSION_ARG, "--out", bad]) == 2
    assert sorted(p.relative_to(workspace).as_posix() for p in workspace.rglob("*") if p.is_file()) == [
        SESSION_ARG, "out/sessions/agent-2.md"]
    assert not (workspace.parent / "escape.md").exists()


def test_q_e3_6_render_session_unknown_line_shapes(workspace, capsys):
    """Q-E3-6 (EP-31): the session format is opaque; an unknown line shape is printed as clipped JSON or text and
    never makes the render fail."""
    odd = workspace / "odd.jsonl"
    odd.write_bytes(b'not json at all\n[1, 2, 3]\n{"weird": {"deep": 1}}\n'
                    b'{"type": "message", "message": {"role": 5, "content": 7}}\n'
                    b'{"type": "message", "round": 2, "message": {"role": "user", "content": [1, {"text": "hi"}]}}\n\n'
                    b'{"type": "message", "round": "two", "message": "not an object"}\n'
                    b'{"type": "tool_call", "round": 3}\n{"type": "blocked", "by": ["rule:r", "wiring:0-3"]}\n'
                    b'{"type": 7, "text": "rules"}\n"\xff\xfe"\n')
    assert render_session.main([str(odd), "--max-chars", "1500"]) == 0
    out = capsys.readouterr().out
    assert blocks(out) == [(1, "raw"), (2, "line"), (3, "line"), (4, "5"), (5, "round 2 · user"), (6, "raw"),
                           (7, "message"), (8, "round 3 · tool call"), (9, "blocked"), (10, "line"), (11, "line")]
    assert '{"weird": {"deep": 1}}' in out and "hi" in out and "rules" in out
    assert "### L8 · round 3 · tool call\n\nNone null\n" in out and "by rule:r, wiring:0-3\n\nNone\n" in out


def test_q_e3_6_render_session_runs_as_a_script(workspace):
    """Q-E3-6: the copied script runs on its own with the standard library (from the workspace root)."""
    script = workspace / "render_session.py"
    shutil.copy(EVOLVER / "loop" / "render_session.py", script)
    run = subprocess.run([sys.executable, "-I", str(script), SESSION_ARG, "--to", "2"], cwd=workspace,
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    assert blocks(run.stdout) == [(1, "session"), (2, "round 0 · system")]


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
