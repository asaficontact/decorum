"""The team's final change in the evidence: `changes.md` and trial.md's `## Final change` (04 section 6.5).

Free tests on small synthetic sessions (edit, write and read calls, `git diff` outputs), the size cap, the path scrub,
the adapter's `final.diff` hook, and that nothing under `verifier/` but the grading logs of tests.md is read; one
`needs_phase1_jobs` test on a real
base-1 trial read in place.
"""

from __future__ import annotations

import builtins
import json
import shutil
from pathlib import Path

import pytest

from conftest import FIXTURES, LOOP_FIXTURES, PHASE1_JOBS
from loop import dataset_file, digest

RESULTS = json.loads((FIXTURES / "results-complete.json").read_text())


class Session:
    """A session file in the agent harness's format (session line with cwd, assistant tool calls, tool results)."""

    def __init__(self, cwd: str = "/app"):
        self.lines = [{"type": "session", "version": 3, "id": "s", "timestamp": "2026-12-01T10:00:00.000Z",
                       "cwd": cwd}]
        self.n = 0

    def call(self, minute: int, name: str, args: dict, result: str, error: bool = False) -> int:
        self.n += 1
        cid = f"{name}_{self.n}"
        at = f"2026-12-01T10:{minute:02d}:00.000Z"
        self.lines.append({"type": "message", "timestamp": at, "message": {
            "role": "assistant", "content": [{"type": "toolCall", "id": cid, "name": name, "arguments": args}]}})
        self.lines.append({"type": "message", "timestamp": at.replace(":00.000Z", ":01.000Z"), "message": {
            "role": "toolResult", "toolCallId": cid, "toolName": name, "isError": error,
            "content": [{"type": "text", "text": result}]}})
        return len(self.lines) - 1  # the call's 1-based line

    def edit(self, minute: int, path: str, *pairs: tuple[str, str], error: bool = False) -> int:
        return self.call(minute, "edit", {"path": path, "edits": [{"oldText": o, "newText": w} for o, w in pairs]},
                         "Successfully replaced", error)

    def text(self) -> str:
        return "".join(json.dumps(line) + "\n" for line in self.lines)


BASE = "def f():\n    return 1\n\n\ndef g():\n    return 2\n"


def git_diff(path: str, old: str, new: str) -> str:
    return (f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -1,2 +1,2 @@\n def f():\n-    {old}\n+    {new}\n")


def test_git_diff_newer_than_the_last_edit_wins():
    m1, m2 = Session(), Session()
    m1.edit(1, "/app/a.py", ("return 1", "return 10"))
    m2.call(2, "bash", {"command": "sed -i 's/10/11/' a.py"}, "")
    line = m2.call(3, "bash", {"command": "cd /app && git status --short && git diff"},
                   " M a.py\n" + git_diff("a.py", "return 1", "return 11"))
    changes = digest.reconstruct_changes({"m1": m1.text(), "m2": m2.text()})
    (f,) = changes.files
    assert (f.path, f.added, f.removed, f.approx) == ("a.py", 1, 1, False)
    assert "+    return 11" in f.body and f"sessions/m2.jsonl:L{line + 1}" in f.source
    assert any("sed -i" in s for s in changes.shell)  # the shell edit is named
    text = digest.render_changes({"task": "t", "candidate": "c000", "attempt": 1}, changes)
    assert "| a.py | +1 -1 | git diff |" in text and "Source: reconstructed from sessions" in text


def test_edits_replayed_on_a_full_read_and_composed_without_one():
    m1 = Session()
    m1.call(1, "read", {"path": "a.py"}, BASE)
    m1.edit(2, "a.py", ("return 1", "return 10"))
    m1.edit(3, "/app/a.py", ("return 2", "return 20"), ("def g():", "def g(x):"))
    m1.edit(4, "a.py", ("nowhere", "x"), error=True)  # a failed call is listed, not applied
    m1.edit(5, "c.py", ("alpha\n", "alpha\nbeta\n"))  # no read of c.py: composed regions
    m1.edit(6, "c.py", ("beta\n", "beta\ngamma\n"))  # inside the first region's new text: folded into it
    m1.call(7, "write", {"path": "new.py", "content": "x = 1\ny = 2\n"}, "Successfully wrote")
    m1.call(8, "write", {"path": "/tmp/scratch.py", "content": "print(1)\n"}, "Successfully wrote")
    m1.call(9, "bash", {"command": "git diff | head -5"},  # clipped by a pipe and cut mid-hunk
            "diff --git a/z.py b/z.py\n--- a/z.py\n+++ b/z.py\n@@ -1,3 +1,3 @@\n a\n-b\n")
    by_path = {f.path: f for f in digest.reconstruct_changes({"m1": m1.text()}).files}
    a = by_path["a.py"]
    assert (a.added, a.removed, a.approx) == (3, 3, False) and "replayed" in digest._short_source(a)
    assert "+def g(x):" in a.body and "+    return 20" in a.body and "-    return 1" in a.body
    assert any("FAILED" in s for s in a.steps)
    c = by_path["c.py"]
    assert c.approx and (c.added, c.removed) == (2, 0) and sum(line.startswith("@@") for line in c.body) == 1
    n = by_path["new.py"]
    assert (n.added, n.removed) == (2, 0) and "whole file written" in n.body[0]
    assert by_path["z.py"].approx  # the incomplete git diff section is used but flagged
    changes = digest.reconstruct_changes({"m1": m1.text()})
    assert changes.outside == ["/tmp/scratch.py"] and "scratch.py" not in by_path


def test_diff_sections_checks_hunk_counts():
    whole = git_diff("a.py", "x", "y")
    assert digest.diff_sections("noise\n" + whole + "--- after\n") == [("a.py", whole.split("\n")[:-1], True)]
    (_, _, complete), = digest.diff_sections(whole.rsplit("\n", 2)[0])
    assert not complete
    (_, _, complete), = digest.diff_sections(whole, clipped_tail=True)
    assert not complete


def test_size_cap_and_per_file_clip():
    m1 = Session()
    for k in range(6):
        big = "".join(f"line {i} of file {k} " + "x" * 60 + "\n" for i in range(3000))
        m1.call(k + 1, "write", {"path": f"big{k}.py", "content": big}, "ok")
    changes = digest.reconstruct_changes({"m1": m1.text()})
    text = digest.render_changes({"task": "t", "candidate": "c000", "attempt": 1}, changes)
    assert len(text.encode()) <= digest.CHANGES_BUDGET
    assert text.count("lines cut (size cap)") == 6 and "## big5.py" in text
    single = digest.render_changes({"task": "t", "candidate": "c000", "attempt": 1}, changes, budget=5_000)
    assert len(single.encode()) <= 5_000


@pytest.fixture
def trial(tmp_path, monkeypatch):
    """The contract trial `trial-decisions` (with its decoy verifier/) whose m1 session gains an edit naming a host
    path, and the arguments of `write_attempt` for it."""
    monkeypatch.setenv("SWEPRO_DIR", str(LOOP_FIXTURES / "swebench-pro"))
    shutil.copytree(FIXTURES / "trial-decisions", tmp_path / "jobs" / "trial-decisions")
    decorum = tmp_path / "jobs" / "trial-decisions" / "agent" / "decorum"
    (session,) = (decorum / "sessions" / "m1").glob("*.jsonl")
    extra = Session()
    extra.lines = []
    home = str(Path.home())
    extra.edit(59, "/app/a.py", ("return 1", f"return '{home}/secret'"))
    extra.call(59, "bash", {"command": "git diff"}, git_diff("b.py", "old", f"open('{home}/x')"))
    session.write_text(session.read_text() + extra.text())
    entry = RESULTS["attempts"][0]
    t = next(t for t in entry["trials"] if t["trial_dir"].startswith("trial-decisions/"))
    ds = dataset_file.load(LOOP_FIXTURES / "datasets" / "fixture-2.json")
    call = digest.Call("host/c000/eval/noise-1", entry["attempt"], entry["job"], RESULTS["version_sha256"],
                       RESULTS["kernel_sha256"], ds, (Path.home(),), RESULTS["backend"], 1.5)
    return {**t, "trial_dir": str(decorum)}, call


def test_write_attempt_writes_changes_md_scrubbed_and_reads_no_other_verifier_file(trial, run_dir, monkeypatch):
    entry, call = trial
    real_open, real_bytes, real_text = builtins.open, Path.read_bytes, Path.read_text
    grading_logs = {"output.json", "test-stdout.txt", "run-script-stdout.txt", "run-script-stderr.txt"}

    def guard(path):
        if "verifier" in Path(path).parts and Path(path).name not in grading_logs:
            raise AssertionError(f"read under verifier/: {path}")

    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: (guard(f), real_open(f, *a, **k))[1])
    monkeypatch.setattr(Path, "read_bytes", lambda self: (guard(self), real_bytes(self))[1])
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (guard(self), real_text(self, *a, **k))[1])
    folder = digest.write_attempt(entry, run_dir / "candidates" / "c000", "noise", 1, call=call).folder
    monkeypatch.undo()
    changes = (folder / "changes.md").read_text()
    trial_md = (folder / "trial.md").read_text()
    assert "## a.py" in changes and "## b.py" in changes and "<host>/secret" in changes
    assert str(Path.home()) not in changes and str(Path.home()) not in trial_md
    decoy = (Path(entry["trial_dir"]).parents[1] / "verifier" / "test-output.txt").read_text()[:40]
    assert decoy not in changes
    assert "(source: reconstructed from sessions; shell edits may be missing) · full diff: changes.md" in trial_md
    assert "\n- a.py ~+1 ~-1 (edit calls, composed" in trial_md and "\n- b.py +1 -1 (git diff)" in trial_md
    assert trial_md.index("## Final change") < trial_md.index("## Files") and "changes.md" in trial_md
    assert digest._check_attempt(folder, "x", "c000", entry["task"], 1) == []


def test_final_diff_is_preferred_when_present(trial, run_dir):
    entry, call = trial
    agent = Path(entry["trial_dir"]).parent
    (agent / "final.diff").write_text(git_diff("lib/real.py", "a", "b") + git_diff("lib/two.py", "c", "d"))
    (agent / "final_diff.json").write_text(json.dumps({"schema_version": 1, "truncated": True, "max_bytes": 5000000,
                                                        "gitlinks": ["vendor/sub"], "kernel": "cancelled"}))
    folder = digest.write_attempt(entry, run_dir / "candidates" / "c000", "noise", 1, call=call).folder
    changes = (folder / "changes.md").read_text()
    assert "Source: final.diff (truncated" in changes and "## lib/real.py" in changes and "## a.py" not in changes
    trial_md = (folder / "trial.md").read_text()
    assert "(source: final.diff (truncated by the adapter at 5000000 bytes; nested repositories or submodules not " \
           "in the diff: vendor/sub; kernel cancelled: the agent timed out" in trial_md


@pytest.mark.needs_phase1_jobs
def test_real_trial_de5858():
    """The ansible de5858 trial of base-1 resume-1: three files, each from an agent's last `git diff`."""
    (folder,) = (PHASE1_JOBS / "base1-hard20-20261201-resume-1").glob("instance_ansible__ansible-de5858__*")
    trial_dir = folder / "agent" / "decorum"
    warnings: list[str] = []
    prefixes = digest._scrub_prefixes(trial_dir, (Path.home(),))
    trace = digest._read_trace(trial_dir, prefixes, warnings)
    changes = digest.reconstruct_changes(trace.sessions, digest._trial_start(trace.forum),
                                         digest._final_diff(trial_dir, prefixes, warnings))
    by_path = {f.path: f for f in changes.files}
    assert {"lib/ansible/galaxy/api.py", "lib/ansible/config/base.yml"} <= set(by_path)
    assert digest._short_source(by_path["lib/ansible/galaxy/api.py"]) == "git diff"
    assert by_path["lib/ansible/galaxy/api.py"].added > 20
    text = digest.render_changes({"task": folder.name, "candidate": "c000", "attempt": 1}, changes)
    assert len(text.encode()) <= digest.CHANGES_BUDGET and str(Path.home()) not in text
    assert "+GALAXY_CACHE_DIR:" in text
