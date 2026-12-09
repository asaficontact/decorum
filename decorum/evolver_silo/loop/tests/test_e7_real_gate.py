"""Q-E7-1 and Q-E7-7 on the Silo-Bench surface (06 WE7.1; 02 EA-54; docs/PRDs/evolver-silo/PLAN.md section 4):
stage 0's check of a Silo version on the real Silo-Bench checkout (`python -m src.decorum_bridge check <version>
--out <dir>`: Silo-Bench's validators of `rulebook.py` and `wiring.json`, then one free scripted team run; no model,
no key, no Docker; a few seconds), through the loop's own `ScriptCommands` and the G0.6 mapping
(`gates.smoke_findings`). The Silo-Bench Evolver never runs phase 1's `check.sh` or the kernel.

The prompt arm's form of this file ran the kernel's faux lead smoke (`needs_m6a`); here the subject is the bridge's
check, so the marker is `needs_silo_bench` (deselected unless a checkout and its Python are found: `SILO_BENCH_DIR`,
`SILO_PYTHON`). `test_silo_launch.py` covers a rule the validators refuse, a rule that raises in the smoke, the
skipped smoke and the contract's record format; this file covers the base, a wiring the validators refuse and the
timeout."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import EVOLVER
from loop import gates, paths
from loop.backend import ScriptCommands

pytestmark = pytest.mark.needs_silo_bench

BASE = EVOLVER / "versions" / "v000-silo-base"


def check(version: Path, out: Path, **kw):
    out.mkdir(parents=True, exist_ok=True)
    (out / "tmp").mkdir(exist_ok=True)
    return ScriptCommands(paths.TREE, log_dir=out, **kw).check(version, out, {"TMPDIR": str(out / "tmp")})


def test_q_e7_1_the_check_passes_on_the_silo_base(tmp_path):
    """The real check of the base `v000-silo-base` (c000 of every run: no rules, every pair connected): exit 0, one
    passing record per step, the smoke's record naming its scripted team run; `check-result.json` holds the records;
    G0.6 finds nothing; the smoke's scratch folder (under the caller's `TMPDIR`) is removed."""
    out = tmp_path / "host" / "c001" / "stage0" / "try-1"
    result = check(BASE, out)
    assert (result.exit_code, result.timed_out) == (0, False), (out / "stdout.log").read_text()[-2000:]
    assert [(r["step"], r["status"]) for r in result.records] == [("rulebook", "pass"), ("wiring", "pass"),
                                                                    ("smoke", "pass")]
    assert "0 blocked action(s)" in result.records[-1]["message"]  # the base holds no rule and blocks no pair
    assert json.loads((out / "check-result.json").read_text()) == result.records
    assert gates.smoke_findings(gates.GateRun(result.exit_code, result.timed_out, result.records)) == []
    assert list((out / "tmp").iterdir()) == []


def test_q_e7_1_a_wiring_the_validators_refuse_fails_the_check(tmp_path):
    """A child whose wiring cuts an agent off (agent 4 in no pair): exit 1, the `wiring` record failed with the
    validator's reason, the smoke skipped (`static_failed`); G0.6 gives `wiring_invalid` with that reason."""
    version = shutil.copytree(BASE, tmp_path / "v002-broken")
    (version / "wiring.json").write_text(json.dumps({"edges": [[0, 1], [1, 2], [2, 3]]}) + "\n")
    result = check(version, tmp_path / "out")
    assert result.exit_code == 1
    assert [(r["step"], r["status"]) for r in result.records] == [("rulebook", "pass"), ("wiring", "fail"),
                                                                    ("smoke", "skip")]
    assert result.records[-1]["code"] == "static_failed"
    (f,) = gates.smoke_findings(gates.GateRun(result.exit_code, result.timed_out, result.records))
    assert f.code == "wiring_invalid" and "the network is not connected" in f.message


def test_q_e7_7_the_check_timeout_is_smoke_timeout(tmp_path):
    """A check past `stage0.gate_timeout_sec` is killed and is G0.6 `smoke_timeout`."""
    result = check(BASE, tmp_path / "out", gate_timeout_sec=0.05, term_grace_sec=1)
    assert (result.exit_code, result.timed_out, result.records) == (None, True, [])
    assert [f.code for f in gates.smoke_findings(gates.GateRun(None, True, []))] == ["smoke_timeout"]
