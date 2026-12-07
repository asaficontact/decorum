"""Regression tests for the findings of the independent review of E1 (one or more per finding; each docstring
names the Q-id it extends)."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from conftest import LOOP_FIXTURES
from e1_support import ACTIVATION, NEVER, SILO_BASE, TASKS, Env, config, ready, scenario
from e2_helpers import silo_version
from loop import archive as archive_module
from loop import evolve, gates, hashes, version_dir
from loop.decisions import GateDecisions
from loop.archive import Archive, read_json
from loop.backend import EvalRequest
from loop.fake import backend as fake_backend
from loop.fake import proposer as fake_proposer
from loop.fake.backend import FakeBackend
from loop.fake.scenario import Scenario

KERNEL = "78363fc35b9157e49d588ceaf169754a831d24db0192aff3c19fc91403bb2f54"


def entries(env: Env, cid: str) -> list[tuple]:
    return [(e["id"], e["usd"], e["source"]) for e in env.spend()["entries"] if e["candidate"] == cid]


def test_q_e1_4_pause_before_propose_is_not_a_crash(tmp_path, monkeypatch):
    """Finding 1 (Q-E1-4, crash table): a STOP file that pauses the round before `propose` leaves no session
    log, so the next `run` re-enters `propose` and runs the session; nothing is voided or charged twice."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    new_round = evolve._new_round

    def stop_after_select(ctx, selection):
        cid = new_round(ctx, selection)
        (ctx.run_dir / "STOP").touch()
        return cid

    monkeypatch.setattr(evolve, "_new_round", stop_after_select)
    assert env.evolve("run") == 0 and env.meta("c001")["stage"] == "propose"
    monkeypatch.setattr(evolve, "_new_round", new_round)
    (env.run_dir / "STOP").unlink()
    assert env.evolve("run") == 0
    assert env.decision("c001")["outcome"] == "flagged"
    assert entries(env, "c001")[0] == ("c001:proposer:1", 4.0, "cli")


def test_q_e1_4_pause_before_repair_is_not_a_crash(tmp_path, monkeypatch):
    """Finding 1 (Q-E1-4): a pause before `repair` re-enters `repair` and runs the turn, charged from its log."""
    scen = scenario(proposer={"patch": "oversize", "knobs": ["fail_then_repair"]})  # try 1: too_many_lines
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scen)
    run = fake_proposer.FakeProposer.run

    def stop_after_session(self, ws, context, launch):
        result = run(self, ws, context, launch)
        (env.run_dir / "STOP").touch()
        return result

    monkeypatch.setattr(fake_proposer.FakeProposer, "run", stop_after_session)
    assert env.evolve("run") == 0 and env.meta("c001")["stage"] == "repair"
    monkeypatch.setattr(fake_proposer.FakeProposer, "run", run)
    (env.run_dir / "STOP").unlink()
    assert env.evolve("run") == 0
    assert ("c001:repair:1", 4.0, "cli") in entries(env, "c001")
    assert [e["state"] for e in env.log() if e["event"] == "session"] == ["propose", "repair"]
    assert read_json(env.run_dir / "host/c001/proposer/result-2.json")["exit_code"] == 0
    assert env.decision("c001")["outcome"] == "flagged"


def test_q_e1_2_current_without_folder_is_a_select_crash(tmp_path, monkeypatch):
    """Findings 2 and 13 (Q-E1-2, EA-11): killed between allocate's state.json write and its folder, the run
    records that id as void:interrupted with the round it was counted in, and never reuses it."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 2}))
    archive = Archive(env.run_dir)
    archive.update_state(next_candidate=2, current="c001", round=1)
    assert env.evolve("run") == 0
    assert env.meta("c001")["outcome"] == "void:interrupted" and env.meta("c001")["round"] == 1
    assert env.meta("c002")["outcome"] == "flagged" and env.meta("c002")["round"] == 2


def test_q_e1_13_hold_from_a_fresh_retry_stops_before_select(tmp_path, monkeypatch):
    """Finding 3 (Q-E1-13, EA-46): a pending fresh pass retried before SELECT returns another model id; the hold
    it sets stops the run (exit 4) before a new round is allocated."""
    models = [[i, ["m-b" if i == 9 else "m-a"]] for i in range(1, 20)]  # 6 confirm, 7 and 8 fresh, 9 retry
    scen = scenario(models_returned=models,
                    calls={"host/c001/eval/fresh-1": {"crash_after_trials": 0, "exit_code": 1, "fail_runs": 2}})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 3}), scen)
    assert env.evolve("run") == evolve.HOLD
    assert env.state()["hold"]["reason"] == "model_changed"
    assert env.meta("c001")["fresh"]["state"] == "done"  # the retry (call 9) completed
    assert env.state()["round"] == 1 and not (env.run_dir / "candidates" / "c002").exists()


def test_q_e1_11_stop_file_pauses_the_noise_run(tmp_path, monkeypatch):
    """Finding 4 (Q-E1-11): a STOP file during the noise run pauses it (exit 0, no state.stop); without the file
    the noise run finishes and the rounds can start."""
    env = Env(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("init") == 0
    (env.run_dir / "STOP").touch()
    assert env.evolve("noise") == 0
    assert env.state()["stop"] is None and env.fingerprints() == []
    (env.run_dir / "STOP").unlink()
    assert env.evolve("noise") == 0 and (env.run_dir / "task_classes.json").exists()
    assert env.evolve("run") == 0 and env.meta("c001")["status"] == "flagged"


def test_q_e1_7_activation_per_call_and_attempt(tmp_path):
    """Finding 6 (Q-E1-7, 02 section 6.5): activation is settable per version, task and attempt: a list per call
    number, and a call's `activation_on` for one trial."""
    on = {**ACTIVATION, "count": 2}  # a behaviour activation: blocks by the rule hear_before_finalize
    scen = Scenario({"versions": {"*": {"tasks": {TASKS[0]: {"activation": [None, on]}}}},
                     "calls": {"x/confirm-1": {"activation_on": [[TASKS[1], 1, {**on, "count": 5}]]}}})
    backend = FakeBackend(scen, None, memory=True, kernel_sha256=KERNEL)
    version = silo_version(tmp_path / "versions")
    sha = hashes.hash_version(version)
    dataset = LOOP_FIXTURES / "datasets" / "fixture-2.json"

    def blocks(out: str) -> dict:  # the blocks by the rule in each trial's summary (team.blocks.by_rule)
        result = backend.evaluate(EvalRequest(version, dataset, tmp_path / out, "full", "c001", 1, 45.0, sha))
        return {t: s["team"]["blocks"]["by_rule"].get(on["rule"], 0) for (_, t), s in result.summaries.items()}

    base = blocks("x/full-1")[TASKS[0]]
    assert blocks("x/full-2")[TASKS[0]] == 2 and base == 0
    assert blocks("x/confirm-1") == {TASKS[0]: base, TASKS[1]: 5}


def test_q_e1_8_resume_takes_trials_finished_before_the_kill(tmp_path, monkeypatch):
    """Finding 7 (Q-E1-8, cli.md 5.4): killed after a trial's folder was written and before results.json named
    it, the resumed call takes that trial from its job folder and does not run it again."""
    env = Env(tmp_path, monkeypatch, scen=scenario(label="local", cost_usd=1.0))
    assert env.evolve("init") == 0
    killed = env.evolve_proc("noise", scen=scenario(label="local", cost_usd=1.0,
                                                    kill_host_at="trial-written:host/c000/eval/noise-1:7"))
    assert killed.returncode == -9, killed.stderr
    out = env.run_dir / "host/c000/eval/noise-1"
    assert len(read_json(out / "results.json")["attempts"][0]["trials"]) == 6
    assert env.evolve("noise") == 0
    folders = [Path(read_json(p)["task"]["path"]).name for p in out.glob("jobs/*/*/config.json")]
    assert len(folders) == len(set(folders)) == len(TASKS)
    assert len(read_json(out / "results.json")["attempts"][0]["trials"]) == len(TASKS)
    assert [e for e in env.spend()["entries"] if e["id"] == "c000:noise:1"][0]["trials"] == len(TASKS)


def test_q_e1_9_racing_inits_keep_the_winners_run(tmp_path, monkeypatch):
    """Finding 8 (Q-E1-9): an `init` that finds its run folder created meanwhile exits 2 and removes nothing."""
    env = Env(tmp_path, monkeypatch)
    validate = evolve.validate_config

    def winner_meanwhile(cfg):
        env.run_dir.mkdir(parents=True)
        (env.run_dir / "winner.txt").write_text("the other init's run\n")
        return validate(cfg)

    monkeypatch.setattr(evolve, "validate_config", winner_meanwhile)
    assert env.evolve("init") == evolve.ENV
    assert (env.run_dir / "winner.txt").read_text() == "the other init's run\n"


def test_q_e1_10_status_needs_no_scenario(tmp_path, monkeypatch, capsys):
    """Finding 9 (Q-E1-10, 02 section 3): `status` takes its scores from the run's `Decisions`, built where the
    fakes are built, and needs no scenario file."""
    env = ready(tmp_path, monkeypatch)
    monkeypatch.delenv("DECORUM_FAKE_SCENARIO")
    capsys.readouterr()
    assert env.evolve("status") == 0
    assert "c000 v000-silo-base score 18" in capsys.readouterr().out


def test_q_e1_3_stage0_seam_gets_the_workspace(tmp_path, monkeypatch):
    """Finding 10 (Q-E1-3, 06 WE2.9): the `stage0` decision gets what E2's `gates.stage0` needs from the host
    (proposal and plan bytes, the workspace's changed paths, both version folders and hashes, the gate run) and
    its `size` becomes `meta.size`. The file beside the child is G0.2's finding on both tries (the repair turn
    of the fake changes nothing without `fail_then_repair`)."""
    seen = []
    stage0 = GateDecisions.stage0

    def capture(self, cid, inputs):
        seen.append(inputs)
        return {**stage0(self, cid, inputs), "size": {"changed_lines": 3, "version_bytes": 512}}

    monkeypatch.setattr(GateDecisions, "stage0", capture)
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"knobs": ["touch_outside"]}))
    assert env.evolve("run") == 0
    assert [i.try_number for i in seen] == [1, 2] and env.decision("c001")["outcome"] == "rejected:outside_child"
    inputs = seen[0]
    assert inputs.try_number == 1 and inputs.child_name == "v001-r1"
    assert inputs.proposal.startswith(b"## Evidence") and json.loads(inputs.plan)["treatment_tasks"] == NEVER
    assert "decorum/versions/notes.md" in inputs.changed_paths
    assert "decorum/versions/v001-r1/rulebook.py" in inputs.changed_paths
    assert "decorum/versions/v001-r1/wiring.json" not in inputs.changed_paths  # the good patch adds a rule only
    assert inputs.child_dir == env.run_dir / "candidates/c001/version"
    assert inputs.parent_sha256 == env.meta("c000")["version_sha256"] != inputs.child_sha256
    assert inputs.gate.exit_code == 0 and inputs.gate.records
    assert env.meta("c001")["size"] == {"changed_lines": 3, "version_bytes": 512}


@pytest.mark.parametrize("how,usd", [("wrong_hash", 3.0), ("invalid_schema", 3 * 1.5)])
def test_q_e1_6_unusable_results_are_still_charged(tmp_path, monkeypatch, how, usd):
    """Finding 11 (Q-E1-6, EA-20, EA-25): results the loop refuses still cost money: those naming another hash
    are charged as they read; unreadable ones the call's planned trials at the fallback."""
    scen = scenario(label="local", cost_usd=1.0,
                    calls={"host/c001/eval/canary-1": {"bad_results": how, "fail_runs": 2}})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scen)
    assert env.evolve("run") == 0
    assert env.decision("c001")["outcome"] == "void:canary_infra"
    entry = next(e for e in env.spend()["entries"] if e["id"] == "c001:canary:1")
    assert entry["usd"] == usd and entry["trials"] == 3


def test_q_e1_6_launch_failure_records_no_spend(tmp_path, monkeypatch):
    """Finding 12 (Q-E1-6, EA-32 h): a session that never started records no proposer entry; two in a row stop
    the run with `proposer_unavailable`. A launch failure whose log holds a cost is charged that cost."""
    env = ready(tmp_path, monkeypatch, scen=scenario(proposer={"knobs": ["launch_failure"]}))
    assert env.evolve("run") == 0
    assert [env.decision(c)["outcome"] for c in ("c001", "c002")] == ["void:proposer_failed"] * 2
    assert env.state()["stop"]["reason"] == "proposer_unavailable"
    assert [e for e in env.spend()["entries"] if e["bucket"] == "proposer"] == []

    monkeypatch.setattr(fake_proposer.FakeProposer, "parse_cost", lambda self, log: (0.25, "cli"))
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"knobs": ["launch_failure"]}), run="with-cost")
    assert env.evolve("run") == 0
    assert entries(env, "c001") == [("c001:proposer:1", 0.25, "cli")]


def test_q_e1_10_log_does_not_reread_state(tmp_path, monkeypatch):
    """Finding 14 (Q-E1-10): `state.json` is read once per command, not once per log line."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    reads = []
    read = archive_module.read_json
    monkeypatch.setattr(archive_module, "read_json",
                        lambda path: reads.append(Path(path).name) or read(path))
    assert env.evolve("run") == 0
    assert reads.count("state.json") == 1 and len(env.log()) > 20


def test_q_e1_3_patches_keep_rulebook_and_manifest_consistent(tmp_path):
    """Finding 16 (Q-E1-3, 04 section 13): each canned patch's manifest `changes` name exactly the rules it adds to
    `rulebook.py` (component `rule`, key `rulebook.py:<rule name>`), and no patch touches `wiring.json`. Every
    patch but `broken` (whose entry has an empty `why`) passes stage 0's check of the version's own files."""
    context = {"treatment": NEVER, "repos": {NEVER[0]: "fixture/alpha"}}
    parent = version_dir.read_version(SILO_BASE)

    def rules(folder: Path) -> set[str]:
        tree = ast.parse((folder / "rulebook.py").read_text())
        return {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}

    added = {"good": {"hear_before_finalize"}, "broken": {"hear_before_finalize"}, "oversize": {"hear_before_finalize"},
             "leaking": {"hear_before_finalize"}, "non_activating": {"read_before_post"}, "null": set()}
    for patch, expected in added.items():
        child, out = tmp_path / patch / "child", tmp_path / patch / "out"
        shutil.copytree(SILO_BASE, child)
        fake_proposer.apply_patch(patch, child, out, context)
        changes = read_json(child / "manifest.json")["changes"]
        assert rules(child) - rules(SILO_BASE) == expected, patch
        assert {c["key"] for c in changes} == {f"rulebook.py:{name}" for name in expected}, patch
        assert all(c["component"] == "rule" and c["what"] for c in changes), patch
        assert (child / "wiring.json").read_bytes() == (SILO_BASE / "wiring.json").read_bytes(), patch
        found = [f.code for f in gates.version_findings(parent, version_dir.read_version(child))]
        assert found == (["version_invalid"] if patch == "broken" else []), patch
        assert json.loads((out / "check_plan.json").read_text())["treatment_tasks"] == NEVER
        assert (out / "proposal.md").read_text().startswith("## Evidence")


def test_q_e1_7_subprocess_mode_names_bucket_and_candidate(tmp_path):
    """Finding 17 (Q-E1-7): the fake's subprocess mode takes the call's bucket and candidate from its out
    folder `host/<candidate>/eval/<bucket>-<n>`."""
    args = argparse.Namespace(version=str(silo_version(tmp_path / "versions")),
                              dataset=str(LOOP_FIXTURES / "datasets/fixture-2.json"), concurrency=1,
                              max_cost_usd=8.0, abort_after_invalid=None, attempts=1, resume=False,
                              mode="silo", rule_mode=[])
    req = fake_backend.cli_request(args, tmp_path / "host" / "c004" / "eval" / "parent_rerun-1", None)
    assert (req.bucket, req.candidate) == ("parent_rerun", "c004")
    assert (req.mode, req.rule_modes, req.version_sha256) == ("silo", (("all", "enforce"),),
                                                              hashes.hash_version(req.version_dir))


def test_q_e1_9_run_ids_are_validated(tmp_path, monkeypatch, capsys):
    """Finding 18 (Q-E1-9, EA-9): a run id that is not `[a-z0-9][a-z0-9_-]*` (such as `..`) exits 2."""
    for bad in ("..", "Bad Id", "-x", ".hidden"):
        assert evolve.main(["status", "--run", bad]) == evolve.ENV
    env = Env(tmp_path, monkeypatch)
    assert evolve.main(["init", "--run", str(env.run_dir.parent / ".."), "--config", str(env.config_path)]) == \
        evolve.ENV


def test_q_e1_10_scenario_hash_is_logged(tmp_path, monkeypatch):
    """Finding 19 (Q-E1-10): init, noise and run log the scenario file's SHA-256, so a resume on a changed
    scenario shows in evolve.log."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    first = hashlib.sha256(env.scenario_path.read_bytes()).hexdigest()
    env.set_scenario(scenario(proposer={"knobs": ["no_change"]}))
    assert env.evolve("run") == 0
    logged = [e["sha256"] for e in env.log() if e["event"] == "scenario"]
    assert logged[:2] == [first, first] and logged[2] != first and len(logged) == 3


def test_q_e1_4_crash_leftovers_are_removed(tmp_path, monkeypatch):
    """Fuzz follow-up (Q-E1-4, Q-E3-1): a snapshot cut short in a voided candidate leaves no `.version.tmp` in
    candidates/, and a resumed call removes the partial trial folders of the killed job."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    killed = env.evolve_proc("run", scen=scenario(kill_host_at="propose:before_marker"))
    assert killed.returncode == -9
    (env.run_dir / "candidates/c001/.version.tmp").mkdir()
    assert env.evolve("run") == 0 and env.decision("c001")["outcome"] == "void:interrupted"
    assert not list((env.run_dir / "candidates/c001").glob(".*"))

    env = Env(tmp_path, monkeypatch, run="partial")
    assert env.evolve("init") == 0
    killed = env.evolve_proc("noise", scen=scenario(kill_host_at="trial:host/c000/eval/noise-1:3"))
    assert killed.returncode == -9
    partial = env.run_dir / "host/c000/eval/noise-1/jobs/attempt-1/.cut-short.tmp"
    partial.mkdir()
    assert env.evolve("noise") == 0 and not partial.exists()
