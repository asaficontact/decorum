"""The paid harness (loop/tests/paid/run.py) without spending: the cap across a test's calls, and the lock flag.

Nothing here launches a trial.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from conftest import EVOLVER

RUN = EVOLVER / "loop" / "tests" / "paid" / "run.py"


@pytest.fixture
def harness(monkeypatch):
    spec = importlib.util.spec_from_file_location("paid_run_under_test", RUN)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "paid_run_under_test", module)
    spec.loader.exec_module(module)
    return module


def results(out: Path, cost: float) -> Path:
    out.mkdir(parents=True)
    (out / "results.json").write_text(json.dumps({"summary": {"cost_usd": cost}}))
    return out


def test_each_call_gets_only_what_the_earlier_calls_left(harness, tmp_path):
    budget = harness.Budget(8.0)
    first = tmp_path / "first"
    assert budget.flag(first) == "8.000000"  # nothing spent yet
    results(first, 2.5)
    assert budget.flag(first) == "8.000000"  # a resume on the same folder: its results.json holds the 2.5
    assert budget.flag(tmp_path / "second") == "5.500000"  # another folder: only what is left
    results(tmp_path / "second", 5.4999999)
    assert budget.flag(tmp_path / "third") == "0.000000" and budget.spent() == 7.9999999


def test_the_calls_run_locked_once_kernel_lock_exists(harness, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(harness, "EVOLVER", tmp_path)
    assert harness._unlock_flags() == ["--allow-unlocked"]
    (tmp_path / "kernel.lock").write_text("{}")
    assert harness._unlock_flags() == [] and "runs locked" in capsys.readouterr().out


def test_q_e6_4_kills_only_once_a_kernel_runs(harness, tmp_path):
    trial = tmp_path / "jobs" / "attempt-1" / "t__1" / "agent" / "decorum"
    trial.mkdir(parents=True)
    assert not harness._kernel_started(tmp_path)
    (trial / "forum.jsonl").write_text("")
    assert not harness._kernel_started(tmp_path)  # created, nothing written yet
    (trial / "forum.jsonl").write_text('{"type": "trial_started"}\n')
    assert harness._kernel_started(tmp_path)
