"""Findings of the adversarial lifecycle review (D2 to D6) at loop level: the layout check and void candidates,
start-up consistency (EA-15) against missing candidate folders, clear exits on a damaged run folder, and the
smaller command-boundary fixes."""

from __future__ import annotations

import shutil

from e1_support import config, ready, scenario
from loop import digest, evolve


def test_d2_a_void_candidate_without_version_passes_the_layout_check(tmp_path, monkeypatch, capsys):
    """02 section 2.2: a candidate voided before PROPOSE's snapshot (here `void:proposer_failed`) has no `version/`
    and the layout check accepts it; a version missing from any other candidate is still reported."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"knobs": ["launch_failure"]}))
    assert env.evolve("run") == evolve.OK
    assert env.decision("c001")["outcome"] == "void:proposer_failed"
    assert not (env.run_dir / "candidates/c001/version").exists()
    assert digest.check_layout(env.run_dir) == []
    capsys.readouterr()
    assert env.evolve("status") == evolve.OK and "layout: ok" in capsys.readouterr().out
    shutil.rmtree(env.run_dir / "candidates/c000/version")
    assert digest.check_layout(env.run_dir) == ["candidates/c000/version: missing"]
