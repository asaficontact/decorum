"""`select-and-test.sh`: the finalists of a prompt-arm explore run. The implementation is `loop/explore_finalists.py`
(the rules arm's finalists step, PR #56, ported: docs/PRDs/status/handover/finalists-protocol.md); this entry point is
kept for `evolve-supervise.sh --then-finalists` and `select-and-test.sh`."""

from __future__ import annotations

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import sys

from loop.explore_finalists import main

if __name__ == "__main__":
    sys.exit(main())
