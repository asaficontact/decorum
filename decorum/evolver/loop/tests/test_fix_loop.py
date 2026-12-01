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


def test_d3_a_missing_folder_of_a_candidate_past_select_is_refused(tmp_path, monkeypatch, capsys):
    """EA-15: killed while c001 is in `full` (proposer, canary, full and sentinels charged), then `candidates/c001`
    removed: `run` exits 2 and names the inconsistency; it does not record a select crash."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario(label="local", cost_usd=1.0))
    killed = env.evolve_proc("run", scen={**scenario(label="local", cost_usd=1.0),
                                          "kill_host_at": "trial:host/c001/eval/full-1:3"})
    assert killed.returncode == -9, killed.stderr
    shutil.rmtree(env.run_dir / "candidates/c001")
    capsys.readouterr()
    assert env.evolve("run") == evolve.ENV
    err = capsys.readouterr().err
    assert "c001" in err and "got past select" in err and "host/c001/ exists" in err
    assert not (env.run_dir / "candidates/c001").exists()


def test_d3_a_select_crash_is_still_void_interrupted(tmp_path, monkeypatch):
    """EA-14: `state.current` names a folder never created and nothing beyond select exists: void:interrupted."""
    from loop.archive import Archive
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 2}))
    Archive(env.run_dir).update_state(next_candidate=2, current="c001", round=1)
    assert env.evolve("run") == evolve.OK
    assert env.decision("c001")["outcome"] == "void:interrupted"


def test_d4_a_deleted_finished_candidate_is_refused_and_reported(tmp_path, monkeypatch, capsys):
    """EA-15: a finished candidate's folder removed (its host/ folder and ledger entries remain) makes `run` exit 2
    and `status` report the layout problem, instead of silently changing the children counts of SEL-2/SEL-3."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 3}),
                scenario(rounds=[{}, {"proposer": {"knobs": ["no_change"]}}]))
    assert env.evolve("run", "--rounds", "2") == evolve.OK
    assert env.decision("c002")["outcome"] == "rejected:no_change"
    shutil.rmtree(env.run_dir / "candidates/c002")
    capsys.readouterr()
    assert env.evolve("run") == evolve.ENV
    assert "c002" in capsys.readouterr().err
    assert "candidates/c002: missing (allocated by state.json)" in digest.check_layout(env.run_dir)
    assert env.evolve("status") == evolve.OK and "candidates/c002: missing" in capsys.readouterr().out
