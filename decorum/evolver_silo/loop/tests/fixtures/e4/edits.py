"""Stand-in edits for the fake proposer's knobs `touch_outside` and `modify_evidence` (02 section 6.5; 07 Q-E4-3).

Each edit is what a session that got past the read-only modes (a weaker isolation level, or a file mode the
operator changed) could do to a workspace. Each returns the workspace-relative path the diff guard must name.
`loop/fake/proposer.py` (E1) applies the same edits for its two knobs.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

TOUCH_OUTSIDE = ("tracked", "untracked", "ignored", "parent", "hook_request_in_repo")
TRACKED = "repo/decorum/evolver/contracts/cli.md"  # a file of the baseline commit outside the child
MODIFY_EVIDENCE = ("changed", "added", "removed")


def _writable(path: Path) -> None:
    """Give `path` and every folder above it up to the workspace root the owner's write bit."""
    for p in [path, *path.parents]:
        if p.exists():
            os.chmod(p, os.lstat(p).st_mode | stat.S_IWUSR)
        if (p / "TASK.md").exists():
            break


def _write(ws_root: Path, rel: str, text: str) -> str:
    p = ws_root / rel
    existing = p.parent
    while not existing.exists():
        existing = existing.parent
    _writable(existing)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        _writable(p)
    with open(p, "a") as f:
        f.write(text)
    return rel


def touch_outside(ws_root: Path, kind: str, *, parent: str, child: str) -> str:
    if kind == "tracked":
        return _write(ws_root, TRACKED, "\nAn injected line.\n")
    if kind == "untracked":
        return _write(ws_root, "repo/decorum/evolver/notes.txt", "a new file\n")
    if kind == "ignored":  # decorum/evolver/contracts/.gitignore ignores __pycache__/
        return _write(ws_root, "repo/decorum/evolver/contracts/tests/__pycache__/evil.pyc", "planted\n")
    if kind == "parent":
        return _write(ws_root, f"repo/decorum/versions/{parent}/rulebook.py", "# edited parent\n")
    if kind == "hook_request_in_repo":
        return _write(ws_root, "repo/decorum/evolver/hook-requests/my-request.md", "# a request in the wrong place\n")
    raise ValueError(kind)


def modify_evidence(ws_root: Path, kind: str) -> str:
    if kind == "changed":
        return _write(ws_root, "evidence/history.md", "c999 alpha 1 pass\n")
    if kind == "added":
        return _write(ws_root, "evidence/candidates/c001/tasks/alpha/note.md", "planted\n")
    if kind == "removed":
        rel = "evidence/candidates/c001/proposal.md"
        _writable((ws_root / rel).parent)
        (ws_root / rel).unlink()
        return rel
    raise ValueError(kind)
