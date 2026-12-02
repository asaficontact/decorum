"""The process-table guard of every E4 test module (round 3 and 4 reviews). Each `test_e4_*.py` imports
`no_real_process_table`, an autouse fixture: the readers of the host's process table (`ps`, `lsof`) raise, and the
table every session sees is empty, so no test tracks, finds or kills a process it did not start. A test that wants a
table supplies a synthetic one over `REAL_PROCESS_TABLE`."""

from __future__ import annotations

import pytest

from loop import proposer

REAL_PROCESS_TABLE = proposer._process_table


def _unstubbed(*_args, **_kwargs):
    raise AssertionError("a test reached the host's real process table (ps, lsof or /proc)")


@pytest.fixture(autouse=True)
def no_real_process_table(monkeypatch):
    monkeypatch.setattr(proposer, "_read_processes", _unstubbed)
    monkeypatch.setattr(proposer, "_read_cwds", _unstubbed)
    monkeypatch.setattr(proposer, "_process_table", lambda: {})
