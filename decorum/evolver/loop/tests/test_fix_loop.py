"""Findings of the adversarial lifecycle review (D2 to D6) at loop level: the layout check and void candidates,
start-up consistency (EA-15) against missing candidate folders, clear exits on a damaged run folder, and the
smaller command-boundary fixes."""

from __future__ import annotations

import os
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


def test_d5_a_damaged_state_json_is_named_and_never_rewritten(tmp_path, monkeypatch, capsys):
    """A truncated or empty `state.json` gives a clear exit 2 naming the file from every command (status, audit,
    raise-cap, run), and the file is left as it is."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    state = env.run_dir / "state.json"
    for damaged in (state.read_text()[:40], "{}"):
        state.write_text(damaged)
        for args in (("status",), ("audit",), ("raise-cap", "--usd", "2000", "--reason", "x"), ("run",)):
            capsys.readouterr()
            assert env.evolve(*args) == evolve.ENV, args
            assert "state.json" in capsys.readouterr().err
            assert state.read_text() == damaged


def test_d5_a_missing_candidate_and_a_read_only_run_exit_2(tmp_path, monkeypatch, capsys):
    """A removed `candidates/c001` makes `status` and `readjudicate` exit 2 with a clear message; a read-only run folder makes `run` exit 2 (OSError at the command boundary), and the run resumes once
    the permissions are restored."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 2}),
                scenario(rounds=[{}, {"proposer": {"knobs": ["no_change"]}}]))
    assert env.evolve("run", "--rounds", "2") == evolve.OK
    folder = env.run_dir / "candidates/c001"
    shutil.move(folder, tmp_path / "c001-aside")
    capsys.readouterr()
    assert env.evolve("status") == evolve.ENV and "c001/meta.json" in capsys.readouterr().err
    assert env.evolve("readjudicate", "c001") == evolve.ENV and "c001" in capsys.readouterr().err
    shutil.move(tmp_path / "c001-aside", folder)
    folders = [env.run_dir, env.run_dir / "host"]
    for folder in folders:
        folder.chmod(0o555)
    try:
        if os.access(env.run_dir, os.W_OK):  # running as root: modes do not stop writes
            return
        assert env.evolve("run") == evolve.ENV
        assert "cannot use" in capsys.readouterr().err
    finally:
        for folder in folders:
            folder.chmod(0o755)
    assert env.evolve("run") == evolve.OK


def test_d6_init_writes_history_and_status_passes_before_noise(tmp_path, monkeypatch, capsys):
    from e1_support import Env
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    assert env.evolve("init") == evolve.OK
    assert (env.run_dir / "history.md").is_file() and digest.check_layout(env.run_dir) == []
    capsys.readouterr()
    assert env.evolve("status") == evolve.OK and "layout: ok" in capsys.readouterr().out


def test_d6_raise_cap_ceiling_frozen_config_and_phase_messages(tmp_path, monkeypatch, capsys):
    """EA-50: `raise-cap` refuses a cap above 10 x budget.run_usd (1e308 included); `raise-cap`, `promote` and
    `audit` refuse an edited frozen `config.yaml`, which `status` reports; `run` after the rounds says so."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    capsys.readouterr()
    for usd in ("1e308", "14001"):
        assert env.evolve("raise-cap", "--usd", usd, "--reason", "x") == evolve.ENV
        assert "10 x budget.run_usd" in capsys.readouterr().err
    assert env.evolve("raise-cap", "--usd", "14000", "--reason", "x") == evolve.OK
    cfg = env.run_dir / "config.yaml"
    original = cfg.read_text()
    cfg.chmod(0o644)
    cfg.write_text(original + "# edited\n")
    for args in (("raise-cap", "--usd", "14000", "--reason", "x"), ("promote", "c000"), ("audit",)):
        capsys.readouterr()
        assert env.evolve(*args) == evolve.ENV, args
        assert "differs from the copy frozen at init" in capsys.readouterr().err
    assert env.evolve("status") == evolve.OK and "config: " in capsys.readouterr().out
    cfg.write_text(original)
    from loop.archive import Archive
    Archive(env.run_dir).update_state(phase="finalists")
    capsys.readouterr()
    assert env.evolve("run") == evolve.ENV and "the rounds are over" in capsys.readouterr().err
