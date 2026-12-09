"""Q-E8-6 (05 XP-12; 06 WE8.2): the hand-over bundle of the noise run (the base's baseline; this arm has no `c-hand`
author), built by `evolve.py handover --run <id>` on a fake noise run."""

from __future__ import annotations

import hashlib
import json
from collections import Counter

from e1_support import Env, config, ready
from e7_support import cli
from loop import behaviour, digest, evolve, handover


def _sums(attempts) -> Counter:
    """(measure, scope) -> count over the attempt folders' `behaviour.profile` (the Silo surface's activity: team
    runs, rounds, messages, blocks by rule and by the wiring, replies, actions)."""
    total: Counter = Counter()
    for folder in attempts:
        p = behaviour.profile(folder)
        total[("team runs", "all")] += 1
        total[("team runs", "timed out")] += p["timed_out"]
        total[("rounds", "all")] += p["rounds"]
        total[("messages", "delivered")] += p["messages"]
        total[("blocks", "by rules")] += p["rule_blocks"]
        total.update({("blocks", f"rule {name}"): n for name, n in p["by_rule"].items()})
        total[("blocks", "by the wiring")] += p["wiring_blocks"]
        total[("replies", "all")] += p["replies"]
        total[("replies", "no readable tool call")] += p["unparsed_replies"]
        total.update({("actions", action): n for action, n in p["actions"].items()})
    return total


def _table(path) -> dict:
    rows = [line.strip().strip("|").split("|") for line in path.read_text().splitlines() if line.startswith("|")]
    return {(r[0].strip(), r[1].strip()): int(r[-1]) for r in rows[2:]}


def test_q_e8_6_the_bundle_holds_c000s_noise_attempts_and_the_behaviour_activity_table(tmp_path, monkeypatch, capsys):
    env = ready(tmp_path, monkeypatch, config(tmp_path, noise={"passes": 3}))
    assert cli(env, "handover") == 0
    out = capsys.readouterr().out
    bundle = env.run_dir / "host" / "handover"
    assert str(bundle) in out
    attempts = sorted(bundle.glob("c000/tasks/*/attempt-*"))
    assert len(attempts) == 3 * len(env.state()["dataset"]["tasks"])
    assert all((a / "summary.json").is_file() and (a / "attempt.json").is_file() for a in attempts)
    assert all(json.loads((a / "attempt.json").read_text())["stage"] == "noise" for a in attempts)
    assert all((t / "task.md").is_file() for t in bundle.glob("c000/tasks/*") if t.is_dir())
    # the table's counts equal the sums of behaviour.profile over the bundle's attempt folders, and it is not empty
    table = _table(bundle / "behaviour-activity.md")
    sums = _sums(attempts)
    assert table[("team runs", "all")] == len(attempts) and table[("messages", "delivered")] > 0
    assert {k: v for k, v in table.items() if v} == {k: v for k, v in sums.items() if v}
    assert (env.run_dir / "host" / "behaviour-activity.md").read_text() == \
        (bundle / "behaviour-activity.md").read_text()
    # no verifier output; every file hashed in the manifest
    assert not [p for p in bundle.rglob("*") if "verifier" in p.name]
    manifest = json.loads((bundle / "manifest.json").read_text())
    files = {str(p.relative_to(bundle)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in bundle.rglob("*") if p.is_file() and p.name != "manifest.json"}
    assert manifest["files"] == files
    assert manifest["attempts"] == len(attempts) and manifest["without_summary"] == []
    assert manifest["base_sha256"] == env.meta("c000")["version_sha256"]
    # the run folder keeps its layout; a second build gives the same bundle
    assert digest.check_layout(env.run_dir) == []
    first = manifest["bundle_sha256"]
    assert cli(env, "handover") == 0
    assert json.loads((bundle / "manifest.json").read_text())["bundle_sha256"] == first


def test_q_e8_6_only_noise_attempts_go_in(tmp_path, monkeypatch):
    """After rounds, c000 also holds sentinel attempts; the bundle still holds the noise passes only."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run") == evolve.OK
    stages = Counter(a["stage"] for a in
                     (json.loads(p.read_text()) for p in env.run_dir.glob("candidates/c000/tasks/*/*/attempt.json")))
    assert stages["sentinel"] > 0
    handover.build(env.run_dir, env.tree)
    kept = Counter(json.loads(p.read_text())["stage"]
                   for p in (env.run_dir / "host" / "handover").glob("c000/tasks/*/*/attempt.json"))
    assert kept == Counter({"noise": stages["noise"]})


def test_q_e8_6_a_held_out_task_id_refuses_the_bundle(tmp_path, monkeypatch, capsys):
    env = ready(tmp_path, monkeypatch, config(tmp_path))
    held_out = "instance_fixture__zeta-9999999999999999999999999999999999999999-v0000000000000000000000000000000000000000"
    (env.tree / "decorum" / "evolver_silo" / "splits" / "validation-20.json").write_text(json.dumps({"tasks": [held_out]}))
    trial = next(env.run_dir.glob("candidates/c000/tasks/*/attempt-1/trial.md"))
    trial.write_text(trial.read_text() + f"\nsee {held_out}\n")
    assert cli(env, "handover") == evolve.ENV
    assert "names a VALIDATION or TEST task" in capsys.readouterr().err
    assert not (env.run_dir / "host" / "handover").exists()
    assert not (env.run_dir / "host" / ".handover.tmp").exists()


def test_q_e8_6_needs_a_complete_noise_run(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    assert env.evolve("init") == 0
    assert cli(env, "handover") == evolve.ENV
    assert "the noise run is not complete" in capsys.readouterr().err


def test_q_e8_6_missing_split_files_refuse_the_bundle(tmp_path, monkeypatch, capsys):
    """Without the VALIDATION or TEST split file the held-out scan cannot be made: exit 2, nothing written."""
    env = ready(tmp_path, monkeypatch, config(tmp_path))
    (env.tree / "decorum" / "evolver_silo" / "splits" / "test-30.json").unlink()
    assert cli(env, "handover") == 2
    assert "test-30.json (TEST) is missing or unreadable" in capsys.readouterr().err
    assert not (env.run_dir / "host" / "handover").exists()
    assert not (env.run_dir / "host" / ".handover.tmp").exists()
