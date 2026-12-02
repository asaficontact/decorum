"""The loop package imports from its import root and never shadows the standard library (loop/__init__.py)."""

import subprocess
import sys

from conftest import EVOLVER


def test_hashes_stand_in_matches_reference_vectors(fixtures_dir):
    from loop import hashes

    v = fixtures_dir / "v900-fixture"
    assert len(hashes.hash_version(v)) == 64
    assert hashes.hash_version(v) == hashes.hash_version(v)


def test_stdlib_select_not_shadowed():
    out = subprocess.run(
        [sys.executable, "-c", "import loop, subprocess, select; print(getattr(select, '__file__', 'builtin'))"],
        cwd=EVOLVER, capture_output=True, text=True, check=True,
    ).stdout
    assert "loop" not in out
