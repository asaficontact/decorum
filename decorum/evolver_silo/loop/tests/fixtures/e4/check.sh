#!/usr/bin/env python3
"""Stand-in for decorum/evolver/check.sh until phase1-m6a (contracts/cli.md section 3; 02 EA-54).

    check.sh <version-dir> [--real-smoke] [--out <dir>] [--workspace]

It runs no real step. It writes a scratch file under $TMPDIR and `<out>/check-result.json` (records of the
check-result schema, `outside_change` skipped with code `workspace` under --workspace), and nothing else.
Exit 0 pass, 2 usage or environment error.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

STEPS = ("manifest", "kernel_hash", "frozen_content", "outside_change", "static_checks", "type_check",
         "rulebook_check", "rule_tests", "default_check", "base_equivalence", "smoke", "real_smoke")


def record(step, status="pass", code=None, message=None):
    return {"step": step, "status": status, "code": code, "message": message, "file": None, "line": None,
            "key": None, "seconds": 0}


def main(argv):
    pos, out, workspace, smoke = [], None, False, False
    while argv:
        a = argv.pop(0)
        if a == "--out" and argv:
            out = Path(argv.pop(0))
        elif a == "--workspace":
            workspace = True
        elif a == "--real-smoke":
            smoke = True
        elif a.startswith("-"):
            return 2
        else:
            pos.append(a)
    if len(pos) != 1 or (workspace and (out is None or smoke)) or not Path(pos[0]).is_dir():
        return 2
    scratch = Path(tempfile.mkdtemp(prefix="check-standin-"))  # under $TMPDIR, as the gate's temporary repositories
    (scratch / "scratch.txt").write_text("stand-in scratch\n")
    records = []
    for step in STEPS:
        if step == "outside_change" and workspace:
            records.append(record(step, "skip", "workspace", "run with --workspace; the host's diff guard checks"))
        elif step == "real_smoke" and not smoke:
            records.append(record(step, "skip", "not_requested"))
        else:
            records.append(record(step))
        print(f"{records[-1]['status'].upper()} {step}")
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "check-result.json.tmp"
    tmp.write_text(json.dumps(records, indent=2) + "\n")
    os.replace(tmp, out / "check-result.json")
    return 0


sys.exit(main(sys.argv[1:]))
