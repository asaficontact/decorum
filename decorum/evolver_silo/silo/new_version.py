#!/usr/bin/env python3
"""`new_version.sh` of the Silo-Bench arm: copy a parent version folder and write the child's manifest.

Standard library only (it runs inside a proposer workspace, which has no packages). See new_version.sh.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

OWN = Path(__file__).resolve().parents[1]  # decorum/evolver_silo
sys.path.insert(0, str(OWN))
sys.dont_write_bytecode = True

from loop import hashes, paths  # noqa: E402

USAGE = "usage: decorum/evolver_silo/new_version.sh <parent> <name> [--dest <versions-dir>]"
NAME = re.compile(r"v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+")
ENTRIES = (*paths.VERSION_ENTRIES, paths.MANIFEST)


def usage_error(message: str) -> int:
    print(f"new_version.sh: {message}\n{USAGE}", file=sys.stderr)
    return 1


def fail(message: str) -> int:
    print(f"new_version.sh: {message}", file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    positional, dest = [], None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--dest":
            if dest is not None:
                return usage_error("--dest given twice")
            if i + 1 >= len(argv):
                return usage_error("--dest needs a value")
            dest, i = argv[i + 1], i + 2
        elif arg.startswith("-") and len(arg) > 1:
            return usage_error(f"unknown flag {arg}")
        else:
            positional.append(arg)
            i += 1
    if len(positional) != 2:
        return usage_error(f"expected <parent> and <name>, got {len(positional)} argument(s)")
    parent_arg, name = positional
    if not parent_arg:
        return usage_error("<parent> is empty")
    if not NAME.fullmatch(name):
        return usage_error(f"name '{name}' matches neither v[0-9]{{3}}-[a-z0-9-]+ nor c-[a-z0-9-]+")
    versions = Path(dest) if dest is not None else paths.versions()
    if not versions.is_dir():
        return usage_error(f"--dest {versions} is not a folder")
    versions = versions.resolve()
    if versions.name != "versions":
        return usage_error(f"--dest {versions} is not a versions/ folder")

    parent = Path(parent_arg) if "/" in parent_arg else versions / parent_arg
    if not parent.is_dir() or parent.is_symlink():
        return fail(f"parent {parent_arg} not found (no folder {parent})")
    parent = parent.resolve()
    for entry in ENTRIES:
        if not (parent / entry).is_file() or (parent / entry).is_symlink():
            return fail(f"parent {parent} lacks {entry}")
    target = versions / name
    if os.path.lexists(target):
        return fail(f"destination {target} exists")

    lock_path = paths.kernel_lock()
    try:
        kernel_sha = json.loads(lock_path.read_text(encoding="utf-8"))["kernel_sha256"]
        if not isinstance(kernel_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", kernel_sha):
            raise ValueError("no kernel_sha256 of 64 lowercase hex")
    except FileNotFoundError:
        return fail(f"kernel.lock missing: {lock_path}")
    except (OSError, ValueError, KeyError, TypeError) as e:
        return fail(f"kernel.lock unreadable: {lock_path}: {e}")
    try:
        parent_sha = hashes.hash_version(parent)
        manifest = json.loads((parent / paths.MANIFEST).read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("the parent manifest.json is not a JSON object")
    except Exception as e:  # noqa: BLE001 - a link in the parent, an unreadable manifest
        return fail(f"the parent {parent} cannot be read: {e}")

    try:
        tmp = Path(tempfile.mkdtemp(prefix=f".new_version.{name}.", dir=versions))
    except OSError as e:
        return fail(f"cannot create a temporary folder in {versions}: {e}")
    try:
        for entry in paths.VERSION_ENTRIES:
            shutil.copyfile(parent / entry, tmp / entry)
            os.chmod(tmp / entry, 0o644)  # the author's to edit, even when the parent was read-only
        parent_name = manifest.get("name") if isinstance(manifest.get("name"), str) and manifest["name"] else parent.name
        child = {**manifest, "name": name, "parent": parent_name, "parent_sha256": parent_sha,
                 "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "kernel_sha256": kernel_sha, "changes": [], "scores": []}
        (tmp / paths.MANIFEST).write_text(json.dumps(child, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o755)
        os.rename(tmp, target)  # refuses a destination that appeared meanwhile
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return fail(f"writing {target} failed: {e}")
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
