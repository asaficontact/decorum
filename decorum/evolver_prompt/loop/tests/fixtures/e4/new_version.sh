#!/usr/bin/env python3
"""Stand-in for decorum/evolver/new_version.sh until phase1-m6a (contracts/cli.md section 2; 06 decision 6).

    new_version.sh <parent> <name> [--dest <versions-dir>]

Copies the parent's version folder to <versions-dir>/<name> and sets the manifest fields of cli.md section 2.
`parent_sha256` is a stand-in digest, not `hash version`. Exit 0 ok (prints the new folder), 1 usage, 2 failure.
"""
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

TREE = Path(__file__).resolve().parents[2]


def main(argv):
    args, dest = [], TREE / "decorum" / "versions"
    while argv:
        a = argv.pop(0)
        if a == "--dest" and argv:
            dest = Path(argv.pop(0))
        elif a.startswith("-"):
            return 1
        else:
            args.append(a)
    if len(args) != 2 or not re.fullmatch(r"v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+", args[1]):
        return 1
    parent = Path(args[0]) if "/" in args[0] else dest / args[0]
    target = dest / args[1]
    try:
        lock = json.loads((TREE / "decorum" / "evolver" / "kernel.lock").read_text())
    except (OSError, ValueError):
        return 2
    if not (parent / "manifest.json").is_file() or target.exists():
        return 2
    tmp = dest / f".{args[1]}.tmp"
    shutil.copytree(parent, tmp)
    digest = hashlib.sha256()
    for f in sorted(p for p in parent.rglob("*") if p.is_file() and p.name != "manifest.json"):
        digest.update(f.relative_to(parent).as_posix().encode() + b"\0" + f.read_bytes())
    manifest = json.loads((parent / "manifest.json").read_text())
    manifest.update(name=args[1], parent=manifest["name"], parent_sha256=digest.hexdigest(), changes=[], scores=[],
                    created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    kernel_sha256=lock["kernel_sha256"])
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    tmp.rename(target)
    print(target)
    return 0


sys.exit(main(sys.argv[1:]))
