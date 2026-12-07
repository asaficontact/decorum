"""Stand-in of Silo-Bench's `src/decorum_bridge.py` for the loop tests: the commands `check` and `hash` only.

A test that needs the stage 0 check of a real backend (`loop/backend.py` `ScriptCommands.check`) without a Silo-Bench
checkout points `SILO_BENCH_DIR` at a folder built by `conftest.make_stand_in_silo_bench`, which holds this file as
`src/decorum_bridge.py`. `check <version folder> --out <dir> [--no-smoke]` writes `<dir>/check-result.json` in the
real bridge's record format and exits as it does (0: every step passed; 1: a step failed). It runs no validator and
no team; what a version's files say decides, by markers a test writes into them:

- `rulebook.py` holding `STAND-IN: INVALID RULEBOOK`: the step `rulebook` fails (the validators refuse the file);
- `wiring.json` that is not a JSON object with an `edges` list: the step `wiring` fails;
- `rulebook.py` holding `STAND-IN: RAISING RULE`: the step `smoke` fails (a rule's check raised in the team run);
- `rulebook.py` holding `STAND-IN: EXIT <n>`: no record is written and the command exits `<n>` (the bridge broke);
- `rulebook.py` holding `STAND-IN: HANG`: the command sleeps (for the timeout of the check).

Standard library only. Nothing is written outside `--out`.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ENGINE_HASH = "5170" * 16  # what `hash` prints: 64 hex characters, the same on every call


def record(step: str, status: str, message: str | None, code: str | None = None, file: str | None = None) -> dict:
    return {"step": step, "status": status, "code": code, "message": message, "file": file, "line": None,
            "key": None, "seconds": 0}


def check(version: Path, out: Path, smoke: bool) -> int:
    rulebook = (version / "rulebook.py").read_text(encoding="utf-8")
    broken = re.search(r"STAND-IN: EXIT ([0-9]+)", rulebook)
    if broken:
        return int(broken.group(1))
    if "STAND-IN: HANG" in rulebook:
        time.sleep(3600)
    records = []
    bad = "STAND-IN: INVALID RULEBOOK" in rulebook
    records.append(record("rulebook", "fail" if bad else "pass",
                          "line 1: the stand-in validator refuses this rulebook" if bad else None,
                          "invalid" if bad else None, "rulebook.py"))
    try:
        wiring = json.loads((version / "wiring.json").read_text(encoding="utf-8"))
        wired = isinstance(wiring, dict) and isinstance(wiring.get("edges"), list)
    except (OSError, ValueError):
        wired = False
    records.append(record("wiring", "pass" if wired else "fail",
                          None if wired else "the wiring is not a JSON object with an edges list",
                          None if wired else "invalid", "wiring.json"))
    format_ok = not bad and wired
    if not smoke or not format_ok:
        records.append(record("smoke", "skip", "not run: " + ("--no-smoke" if format_ok else "the format check failed")))
    elif "STAND-IN: RAISING RULE" in rulebook:
        records.append(record("smoke", "fail", "5 rule check(s) raised or returned a non-boolean during the smoke",
                              "smoke_failed"))
    else:
        records.append(record("smoke", "pass", "scripted trial ran 3 round(s), 0 blocked action(s), 5 of 5 agents "
                                               "finalized"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "check-result.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    for r in records:
        print(f"{r['step']}: {r['status']}" + (f" ({r['message']})" if r["message"] else ""))
    return 1 if any(r["status"] == "fail" for r in records) else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["hash"]:
        print(ENGINE_HASH)
        return 0
    if argv[:1] == ["check"] and len(argv) >= 4 and "--out" in argv:
        return check(Path(argv[1]).resolve(), Path(argv[argv.index("--out") + 1]).resolve(), "--no-smoke" not in argv)
    print("the stand-in bridge has only the commands check and hash", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
