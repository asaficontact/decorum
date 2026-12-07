"""The paid E6 tests exist in the harness with their caps and refuse to start without the opt-in or above the cap
(07 section 2, Q-E6-3 to Q-E6-5; 06 rule 3). Nothing here launches a trial."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from conftest import EVOLVER

RUN = EVOLVER / "loop" / "tests" / "paid" / "run.py"
CAPS = {"Q-E6-3": 5.0, "Q-E6-4": 8.0, "Q-E6-5": 4.0}


def run(*args: str, opt_in: bool) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "DECORUM_PAID_TESTS"}
    if opt_in:
        env["DECORUM_PAID_TESTS"] = "1"
    return subprocess.run([sys.executable, str(RUN), *args], capture_output=True, text=True, env=env, timeout=60)


@pytest.mark.parametrize("test,cap", sorted(CAPS.items()))
def test_paid_e6_tests_refuse_without_opt_in_and_above_their_cap(test, cap):
    report = EVOLVER / "runs" / "paid-tests" / test / "report.json"
    before = report.stat().st_mtime_ns if report.exists() else None  # a real paid run may have left one
    refused = run(test, "--max-cost-usd", str(cap), opt_in=False)
    assert refused.returncode == 2 and "DECORUM_PAID_TESTS=1" in refused.stderr
    over = run(test, "--max-cost-usd", str(cap + 0.01), opt_in=True)
    assert over.returncode == 2 and f"cap of ${cap:.2f}" in over.stderr
    assert (report.stat().st_mtime_ns if report.exists() else None) == before  # a refusal writes no report


def test_paid_e6_caps_are_the_test_plan_s():
    text = RUN.read_text()
    for test, cap in CAPS.items():
        assert f'"{test}": {cap}' in text
