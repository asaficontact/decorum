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
    # status's layout check applies the same test as `run`: the current candidate got past select, so it is missing
    assert "candidates/c001: missing (allocated by state.json)" in digest.check_layout(env.run_dir)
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
    assert not any(p.startswith("candidates/c001") for p in digest.check_layout(env.run_dir))  # select in progress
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


# ------------------------------------------------------------------------------------- E4 final review (M, L)
def test_m1_two_checkouts_with_a_run_of_one_name_never_share_a_workspace(tmp_path, monkeypatch, capsys):
    """02 section 9.2: `init` claims `<workspace.root>/<run-id>/` with an owner marker; a run of the same name in
    another checkout with the same root exits 2 and leaves no run; container names carry the run folder's key."""
    from e1_support import Env
    from loop import proposer, workspace
    shared = tmp_path / "shared-work"
    first = Env(tmp_path / "a", monkeypatch, config(tmp_path / "a", workspace={"root": str(shared), "keep": False}))
    assert first.evolve("init") == evolve.OK
    assert (shared / "r1" / workspace.OWNER_FILE).read_text().strip() == str(first.run_dir.resolve())
    second = Env(tmp_path / "b", monkeypatch, config(tmp_path / "b", workspace={"root": str(shared), "keep": False}))
    capsys.readouterr()
    assert second.evolve("init") == evolve.ENV
    assert "belongs to another run folder" in capsys.readouterr().err and not second.run_dir.exists()
    names = {proposer.container_name(workspace.Workspace(path=shared / "r1" / "c001", run_id="r1", cid="c001",
                                                         child="v001-r1", parent="v000-base", baseline_commit="",
                                                         parent_sha256="", owner=workspace.owner_key(env.run_dir)))
             for env in (first, second)}
    assert len(names) == 2


def test_m2_evidence_modified_is_durable_across_a_kill(tmp_path, monkeypatch):
    """A host killed between the charge and `decision.json` of `void:evidence_modified` resumes to the same outcome
    and exit 2 (the guard runs again on the lost turn), not `void:interrupted`."""
    data = scenario(proposer={"knobs": ["modify_evidence"]})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 2}), data)
    killed = env.evolve_proc("run", scen={**data, "kill_host_at": "propose:evidence_modified"})
    assert killed.returncode == -9, killed.stderr
    assert env.evolve("run") == evolve.ENV
    assert env.decision("c001")["outcome"] == "void:evidence_modified"
    assert [e["id"] for e in env.spend()["entries"] if e["candidate"] == "c001"] == ["c001:proposer:1"]


def test_l5_isolation_level_recorded_for_a_launch_failure_with_a_cost(tmp_path, monkeypatch):
    from loop.fake import proposer as fake_proposer
    monkeypatch.setattr(fake_proposer.FakeProposer, "parse_cost", lambda self, log: (0.25, "cli"))
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"knobs": ["launch_failure"]}))
    assert env.evolve("run") == evolve.OK
    assert env.decision("c001")["outcome"] == "void:proposer_failed"
    assert env.meta("c001")["isolation_level"] == "container"


def test_l7_promote_commits_only_the_hook_requests_record_filed(tmp_path, monkeypatch):
    """EA-34, EA-44: the promote commit holds the version and the requests RECORD filed, never an operator's
    draft under `hook-requests/`."""
    import subprocess

    from e1_support import GIT_ENV
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"hook_requests": {"merge-hook.md": "# a request\n"}}))
    assert env.evolve("run") == evolve.OK and env.decision("c001")["outcome"] == "flagged"
    requests = env.tree / "decorum/evolver/hook-requests"
    (requests / "operator-draft.md").write_text("not for a commit\n")
    git = {**os.environ, **GIT_ENV, "GIT_AUTHOR_NAME": "op", "GIT_COMMITTER_NAME": "op",
           "GIT_AUTHOR_EMAIL": "op@example.invalid", "GIT_COMMITTER_EMAIL": "op@example.invalid"}
    subprocess.run(["git", "-C", str(env.tree), "checkout", "-q", "-b", "evolver/main"], check=True, env=git)
    for key, value in git.items():
        monkeypatch.setenv(key, value)
    assert env.evolve("promote", "c001") == evolve.OK
    shown = subprocess.run(["git", "-C", str(env.tree), "show", "--name-only", "--format=", "HEAD"],
                           capture_output=True, text=True, check=True, env=git).stdout.split()
    assert any(p.endswith("-merge-hook.md") for p in shown) and "operator-draft.md" not in " ".join(shown)
    assert (requests / "operator-draft.md").is_file()


def test_l2_a_dry_run_launch_failure_without_a_cost_records_no_spend(tmp_path, monkeypatch):
    """EA-32 h as in the loop: setup-check (b1) whose session never started records no `dry-run:proposer` entry.
    The dry run makes `v001-example` from the base `v000-silo-base` with this arm's own `new_version.sh`, so the
    tree needs no stand-in of phase 1's scripts."""
    import json

    from e7_support import cli, dry_run_text, record, setup_env, tag
    from loop import order_gate
    env = setup_env(tmp_path, monkeypatch)
    env.set_scenario(scenario(proposer={"knobs": ["launch_failure"]}))
    tag(env.tree)
    dry_run_text(env.tree)
    record(env.tree, "a")
    assert cli(env, "setup-check", "--part", "b1") == 1  # the part ran and failed: its session never started
    record_b1 = json.loads((env.run_dir / order_gate.SETUP_RECORD).read_text())["parts"]["b1"]
    session = {c["check"]: c for c in record_b1["checks"]}["the session ran inside its timeout"]
    assert (session["pass"], session["detail"]) == (False, "exit 1")
    assert [e for e in env.spend()["entries"] if e["bucket"] == "proposer"] == []


def test_l6_a_rebuilt_workspace_warns_that_the_session_cannot_resume(tmp_path, monkeypatch):
    """Crash table: the repair turn finds its workspace gone; it is rebuilt (EA-47) with an empty `home/`, and the
    host warns that the CLI's `--resume` cannot find the session."""
    from loop import workspace
    from loop.fake import proposer as fake_proposer
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"patch": "oversize", "knobs": ["fail_then_repair"]}))
    run = fake_proposer.FakeProposer.run

    def stop_after_session(self, ws, context, launch):
        result = run(self, ws, context, launch)
        (env.run_dir / "STOP").touch()
        return result

    monkeypatch.setattr(fake_proposer.FakeProposer, "run", stop_after_session)
    assert env.evolve("run") == evolve.OK and env.meta("c001")["stage"] == "repair"
    monkeypatch.setattr(fake_proposer.FakeProposer, "run", run)
    (env.run_dir / "STOP").unlink()
    workspace.remove_path(tmp_path / "workspaces" / "r1" / "c001")
    assert env.evolve("run") == evolve.OK
    rebuilt = [e for e in env.log() if e["event"] == "workspace_rebuilt"]
    assert rebuilt and "--resume cannot find the session" in rebuilt[0]["reason"]
