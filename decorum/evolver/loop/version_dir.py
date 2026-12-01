"""Reading a version folder into memory for the stage 0 checks (`03` section 3), so that `gates.py` touches no
file (`07` Q-E2-14)."""

from __future__ import annotations

import os
from pathlib import Path


def read_version(root: str | os.PathLike) -> dict[str, bytes]:
    """Every file under a version folder, by POSIX path relative to it."""
    base = Path(root)
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}
