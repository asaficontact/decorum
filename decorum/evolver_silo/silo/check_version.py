#!/usr/bin/env python3
"""check_version.py: is this folder's rulebook.py a valid rulebook and its wiring.json a valid wiring?

    python3 decorum/evolver_silo/silo/check_version.py decorum/versions/<version>

Runs Silo-Bench's own validators (`src/rules.py` `validate_rulebook`, `src/wiring.py` `validate_wiring`), the same
ones the host's stage 0 check runs first. It prints one line per file, and for a valid file what it holds; exit 0
when both are valid, 1 when one is not, 2 when the folder or the validators cannot be read. It runs no team: the
host's stage 0 check also runs a scripted team run under the version, which this script cannot.

The validators are read from the Silo-Bench files beside this repository: in a proposer workspace `silo-bench/` at
the top of `repo/`; in a checkout the Silo-Bench checkout (`SILO_BENCH_DIR`, else the folder that holds this
repository). Standard library only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve()
TREE = HERE.parents[3]  # the repository root (in a workspace: repo/)


def silo_dir() -> Path | None:
    named = os.environ.get("SILO_BENCH_DIR")
    for candidate in ([Path(named)] if named else []) + [TREE / "silo-bench", TREE.parent]:
        if (candidate / "src" / "rules.py").is_file() and (candidate / "src" / "wiring.py").is_file():
            return candidate
    return None


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: check_version.py <version folder>", file=sys.stderr)
        return 2
    version = Path(argv[0])
    silo = silo_dir()
    if silo is None:
        print("check_version.py: Silo-Bench's src/rules.py and src/wiring.py were not found", file=sys.stderr)
        return 2
    sys.path.insert(0, str(silo))
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    from src.rules import load_rulebook, validate_rulebook
    from src.wiring import parse_wiring

    ok = True
    try:
        text = (version / "rulebook.py").read_text(encoding="utf-8")
        wiring_text = (version / "wiring.json").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"check_version.py: {e}", file=sys.stderr)
        return 2
    valid, reason = validate_rulebook(text)
    if valid:
        rules = load_rulebook(text)
        print(f"rulebook.py: valid, {len(rules)} rule(s)")
        for r in rules:
            print(f"  {r.name}: guards {r.applies_to}, blocks an agent at most {r.max_blocks} time(s). {r.statement}")
    else:
        ok = False
        print(f"rulebook.py: REJECTED: {reason}")
    wiring, reason = parse_wiring(wiring_text)
    if wiring is not None:
        changed = ", ".join(f"agent {a}" for a in sorted(wiring.prompt_changes)) or "no agent"
        pairs = "every pair" if wiring.is_complete(5) else f"{len(wiring.edges)} of 10 pairs"
        print(f"wiring.json: valid, {pairs} connected, prompt changes for {changed}")
        for agent in range(5):
            print(f"  agent {agent}: {wiring.neighbors_line(agent)}")
    else:
        ok = False
        print(f"wiring.json: REJECTED: {reason}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
