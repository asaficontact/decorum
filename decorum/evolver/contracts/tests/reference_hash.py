#!/usr/bin/env python3
"""Reference implementation of the Decorum content hashes (contracts/layouts.md section 4; V-3).

    python3 reference_hash.py tree <path>          # hash tree: one file, or every file under a folder
    python3 reference_hash.py version <dir>        # hash version: rulebook.yaml, rules/, playbook/, team/
    python3 reference_hash.py kernel <decorum-dir> # hash kernel: kernel/src/**, kernel/package*.json, prompts/**
    python3 reference_hash.py selftest [layouts.md] # build the test-vector trees of layouts.md and check them

Each hash command prints exactly one line, 64 lowercase hexadecimal characters and a newline, and exits 0.
A missing path, a symbolic link or another non-regular file, a file name that is not valid UTF-8, or two names
that are equal after NFC normalisation print the reason on standard error and exit 2.

The kernel's `node kernel/src/main.ts hash ...` (TypeScript) MUST print the same value as this script for the
same tree. Standard library only; reads no git state and writes nothing (selftest writes only under a temporary
folder that it removes).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path

EXCLUDED_NAME = "node_modules"
VERSION_ENTRIES = ("rulebook.yaml", "rules", "playbook", "team")
KERNEL_ENTRIES = ("kernel/src", "kernel/package.json", "kernel/package-lock.json", "prompts")


class HashError(Exception):
    """A reason to exit 2."""


def _nfc_name(raw: str, where: Path) -> str:
    try:
        raw.encode("utf-8")  # names that are not valid UTF-8 arrive with surrogate escapes and fail here
    except UnicodeEncodeError:
        raise HashError(f"file name is not valid UTF-8: {where}") from None
    return unicodedata.normalize("NFC", raw)


def _collect(root: Path, prefix: str, out: dict[str, Path]) -> None:
    """Add every regular file at or under `root` to `out`, keyed by its relative path (POSIX, NFC).

    `prefix` is the relative path of `root` itself ("" for the hashed folder). A single file at `root` is keyed by
    `prefix`. Entries named node_modules below the root are skipped without being read.
    """
    try:
        st = os.lstat(root)
    except FileNotFoundError:
        raise HashError(f"no such file or folder: {root}") from None
    if stat.S_ISLNK(st.st_mode):
        raise HashError(f"symbolic link: {root}")
    if stat.S_ISREG(st.st_mode):
        if prefix in out:
            raise HashError(f"two names equal after NFC normalisation: {prefix}")
        out[prefix] = root
        return
    if not stat.S_ISDIR(st.st_mode):
        raise HashError(f"not a regular file or folder: {root}")
    for raw in os.listdir(root):
        if raw == EXCLUDED_NAME:
            continue
        name = _nfc_name(raw, root / raw)
        _collect(root / raw, f"{prefix}/{name}" if prefix else name, out)


def _normalise(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _digest(files: dict[str, Path]) -> str:
    """SHA-256 over the framed files, sorted by the UTF-8 bytes of their relative paths."""
    h = hashlib.sha256()
    for rel in sorted(files, key=lambda r: r.encode("utf-8")):
        content = _normalise(files[rel].read_bytes())
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(str(len(content)).encode("ascii"))
        h.update(b"\0")
        h.update(content)
    return h.hexdigest()


def _require_dir(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        raise HashError(f"no such folder: {path}")
    if path.is_symlink():
        raise HashError(f"symbolic link: {path}")
    if not path.is_dir():
        raise HashError(f"not a folder: {path}")


def _entries(base: Path, entries: tuple[str, ...]) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for entry in entries:
        p = base / entry
        if os.path.lexists(p):  # an absent entry contributes nothing
            _collect(p, entry, files)
    return files


def hash_tree(path: str | os.PathLike) -> str:
    """`hash tree <path>`: a folder hashes every file under it (paths relative to it); a file hashes itself under
    its own base name."""
    p = Path(path)
    if not os.path.lexists(p):
        raise HashError(f"no such file or folder: {p}")
    files: dict[str, Path] = {}
    if p.is_dir() and not p.is_symlink():
        _collect(p, "", files)
    else:
        _collect(p, _nfc_name(p.name, p), files)
    return _digest(files)


def hash_version(version_dir: str | os.PathLike) -> str:
    """`hash version <dir>`: rulebook.yaml, rules/, playbook/ and team/ of a version folder; manifest.json and any
    other entry are not hashed."""
    d = Path(version_dir)
    _require_dir(d)
    return _digest(_entries(d, VERSION_ENTRIES))


def hash_kernel(decorum_root: str | os.PathLike) -> str:
    """`hash kernel`: kernel/src/**, kernel/package.json, kernel/package-lock.json and prompts/**, with paths
    relative to the decorum/ folder."""
    d = Path(decorum_root)
    _require_dir(d)
    return _digest(_entries(d, KERNEL_ENTRIES))


# ---------- test vectors (layouts.md, block `json hash-vectors`) ----------


def build_tree(spec: dict, dest: Path) -> None:
    """Write one vector tree: `files` maps a relative path (as written to disk) to its text content (UTF-8);
    `empty_dirs` lists folders created empty."""
    for rel, text in spec.get("files", {}).items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    for rel in spec.get("empty_dirs", []):
        (dest / rel).mkdir(parents=True, exist_ok=True)


def vectors_from_layouts(layouts: Path) -> dict:
    m = re.search(r"```json hash-vectors\n(.*?)\n```", layouts.read_text(encoding="utf-8"), re.S)
    if not m:
        raise HashError(f"no `json hash-vectors` block in {layouts}")
    return json.loads(m.group(1))


def selftest(layouts: Path) -> int:
    vectors = vectors_from_layouts(layouts)
    commands = {"tree": hash_tree, "version": hash_version, "kernel": hash_kernel}
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for name, spec in vectors["trees"].items():
            build_tree(spec, Path(tmp) / name)
        for case in vectors["expected"]:
            target = Path(tmp) / case["tree"] / case["path"]
            got = commands[case["command"]](target)
            ok = got == case["sha256"]
            failures += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {case['command']} {case['tree']}/{case['path']} {got}")
    return 1 if failures else 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] in ("tree", "version", "kernel"):
        fn = {"tree": hash_tree, "version": hash_version, "kernel": hash_kernel}[argv[0]]
        try:
            print(fn(argv[1]))
        except (HashError, OSError) as e:
            print(f"hash: {e}", file=sys.stderr)
            return 2
        return 0
    if argv and argv[0] == "selftest" and len(argv) <= 2:
        layouts = Path(argv[1]) if len(argv) == 2 else Path(__file__).resolve().parents[1] / "layouts.md"
        try:
            return selftest(layouts)
        except (HashError, OSError, ValueError, KeyError) as e:
            print(f"hash: {e}", file=sys.stderr)
            return 2
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
