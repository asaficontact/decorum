"""Q-E7-1 and Q-E7-7 on the prompt surface (`needs_m6a`; 06 WE7.1; 02 EA-54; docs/PRDs/evolver-prompt/PLAN.md 4.2):
stage 0's faux lead smoke on the real kernel (`node decorum/kernel/src/main.ts run --mode lead --faux smoke`, the
scripted lead and subagents, no model, no key, no Docker; about 2 s), through the loop's own `ScriptCommands` and the
G0.6 mapping (`gates.smoke_findings`). The prompt Evolver never runs phase 1's `check.sh`.

The kernel needs node >= 22.18 (type stripping): `DECORUM_NODE`, else `node` on PATH (`ScriptCommands`)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import REPO_ROOT
from loop import gates
from loop.backend import ScriptCommands

pytestmark = pytest.mark.needs_m6a

V000 = REPO_ROOT / "decorum" / "versions" / "v000-base"
PROMPT = "# Lead playbook\n\nPlan the work, give parallel subagents separate files, and have one run the tests.\n"


def lead_version(root: Path, name: str = "v001-lead-base") -> Path:
    """`v000-base` of this tree plus `playbook/lead.md`, as the lead base (PLAN.md 4.4)."""
    dest = root / name
    shutil.copytree(V000, dest)
    (dest / "playbook").mkdir(exist_ok=True)
    (dest / "playbook" / "lead.md").write_text(PROMPT)
    return dest


def smoke(version: Path, out: Path, **kw):
    out.mkdir(parents=True, exist_ok=True)
    (out / "tmp").mkdir(exist_ok=True)
    return ScriptCommands(REPO_ROOT, log_dir=out, **kw).check(version, out, {"TMPDIR": str(out / "tmp")})


def test_q_e7_1_the_faux_lead_smoke_passes_on_the_lead_base(tmp_path):
    """The real kernel's faux lead trial of a lead version: exit 0, one passing `lead_smoke` record; the trial
    (summary.json with the `lead` member, one session folder per agent) is kept under `trial/`; the scratch
    repository is removed; G0.6 finds nothing."""
    out = tmp_path / "host" / "c001" / "stage0" / "try-1"
    result = smoke(lead_version(tmp_path), out)
    assert (result.exit_code, result.timed_out) == (0, False), (out / "stdout.log").read_text()[-2000:]
    assert [(r["step"], r["status"]) for r in result.records] == [("lead_smoke", "pass")]
    summary = json.loads((out / "trial" / "summary.json").read_text())
    assert summary["mode"] == "lead" and summary["valid"] is True and summary["lead"]["spawns"] == 3
    assert sorted(p.name for p in (out / "trial" / "sessions").iterdir()) == ["lead", "sub-1", "sub-2", "sub-3"]
    assert not (out / "smoke-scratch").exists()
    assert gates.smoke_findings(gates.GateRun(result.exit_code, result.timed_out, result.records)) == []


def test_q_e7_1_a_version_the_kernel_refuses_fails_the_smoke(tmp_path):
    """A child whose rulebook the kernel refuses: exit 1, one failed record naming the kernel's exit; G0.6 gives
    `smoke_failed` with the record's message."""
    version = lead_version(tmp_path, "v002-broken")
    (version / "rulebook.yaml").write_text("forum: [\n")
    result = smoke(version, tmp_path / "out")
    assert result.exit_code == 1 and result.records[0]["status"] == "fail"
    (f,) = gates.smoke_findings(gates.GateRun(result.exit_code, result.timed_out, result.records))
    assert f.code == "smoke_failed" and f.message.startswith("lead_smoke: the kernel exited")


def test_q_e7_7_the_smoke_timeout_is_smoke_timeout(tmp_path):
    """A smoke past `stage0.gate_timeout_sec` is killed and is G0.6 `smoke_timeout`."""
    result = smoke(lead_version(tmp_path), tmp_path / "out", gate_timeout_sec=0.05, term_grace_sec=1)
    assert (result.exit_code, result.timed_out, result.records) == (None, True, [])
    assert [f.code for f in gates.smoke_findings(gates.GateRun(None, True, []))] == ["smoke_timeout"]
