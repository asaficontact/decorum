"""The Silo-Bench arm against the real Silo-Bench checkout (marker `needs_silo_bench`): the launcher, the collector,
the stage 0 check and the proposer's validator command, all on the scripted stand-in for the model. No model is
called and nothing is written into the Silo-Bench checkout.

Deselected unless a checkout with `src/decorum_bridge.py` and a Python for it are found (conftest
`silo_bench_available`): set `SILO_BENCH_DIR` and `SILO_PYTHON`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from conftest import CONTRACTS, EVOLVER
from loop import backend, behaviour, gates, hashes, paths, workspace

sys.path.insert(0, str(EVOLVER))
from silo import bridge, make_datasets  # noqa: E402

pytestmark = pytest.mark.needs_silo_bench

BASE = EVOLVER / "versions" / "v000-silo-base"
RULE = '''

@rule(
    applies_to="finalize",
    max_blocks=2,
    statement="Do not finalize before you have heard from at least three other agents.",
    message="You have heard from {peers_heard_from} agent(s). Read your messages first.",
)
def hear_three(event, view):
    return view.peers_heard_from >= 3
'''
# Accepted by the validators (none of their trial views has two posts sent and two read in round 3); it raises in
# the scripted run, where every agent tries to finalize in exactly that situation.
RAISING = '''

@rule(applies_to="finalize", max_blocks=1, statement="A rule whose check divides by zero.", message="No.")
def raising(event, view):
    a = view.posts_sent - 2
    b = view.posts_read - 2
    c = event.round - 3
    return 1 / (a * a + b * b + c * c) > 0
'''
LOOPING = '''

@rule(applies_to="post", max_blocks=1, statement="A rule with a loop.", message="No.")
def looping(event, view):
    for i in range(3):
        pass
    return True
'''


@pytest.fixture
def silo() -> Path:
    return paths.silo_bench_dir()


@pytest.fixture
def dataset(tmp_path: Path, silo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Three plain benchmark instances as a dataset, with their task folders (`SILO_TASKS_DIR`)."""
    sources = [str(silo / "benchmarks" / f"{t}_n5.json") for t in ("I-01", "I-02", "I-03")]
    assert make_datasets.main(["--instances", *sources, "--name", "smoke-3", "--out", str(tmp_path / "splits"),
                               "--tasks-dir", str(tmp_path / "tasks")]) == 0
    monkeypatch.setenv("SILO_TASKS_DIR", str(tmp_path / "tasks"))
    return tmp_path / "splits" / "smoke-3.json"


def version(tmp_path: Path, extra: str = "", name: str = "v001-child") -> Path:
    folder = shutil.copytree(BASE, tmp_path / name)
    (folder / "rulebook.py").write_text((BASE / "rulebook.py").read_text() + extra)
    manifest = json.loads((folder / "manifest.json").read_text())
    (folder / "manifest.json").write_text(json.dumps({**manifest, "name": name}))
    return folder


def evaluate(out: Path, version_dir: Path, dataset: Path, *flags: str, **env: str) -> subprocess.CompletedProcess:
    e = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "AUTHORITY_MODEL": "scripted/scripted", **env}
    return subprocess.run([str(EVOLVER / "evaluate.sh"), str(version_dir), str(dataset), "--backend", "local",
                           "--no-manifest-write", "--out", str(out), *flags], capture_output=True, text=True, env=e)


def test_the_bridge_answers_with_the_engine_hash():
    value = bridge.engine_hash()
    assert len(value) == 64 and value == bridge.engine_hash()


def test_an_evaluation_runs_real_team_runs_under_the_version(tmp_path, dataset):
    child = version(tmp_path, RULE)
    done = evaluate(tmp_path / "eval", child, dataset, "--attempts", "2", "--concurrency", "3",
                    SILO_SCRIPTED_PASS_RATE="1", SILO_MAX_ROUNDS="10")
    assert done.returncode == 0, done.stderr
    results = json.loads((tmp_path / "eval" / "results.json").read_text())
    assert (results["complete"], results["mode"], results["backend"], results["version"]) == \
        (True, "silo", "local", "v001-child")
    assert results["models"] == {"manager": "scripted/scripted", "member": "scripted/scripted"}
    assert results["thinking"] == {"manager": "on", "member": "on"}
    assert results["version_sha256"] == hashes.hash_version(child)
    assert results["summary"]["pass_rate_per_attempt"] == [1.0, 1.0] and results["summary"]["cost_usd"] == 0
    for attempt in results["attempts"]:
        assert sorted(t["task"] for t in attempt["trials"]) == ["I-01_s0", "I-02_s0", "I-03_s0"]
        for trial in attempt["trials"]:
            assert (trial["outcome"], trial["validity"], trial["rule_errors"], trial["end_reason"]) == \
                ("passed", "valid", 0, "all_finalized")
            folder = Path(trial["trial_dir"])
            assert behaviour.count(folder, {"metric": "rule_blocks", "rule": "hear_three"}) == 10
            summary = json.loads((folder / "summary.json").read_text())
            assert summary["version"] == {"name": "v001-child", "sha256": results["version_sha256"]}
            assert summary["silo"]["sha256"] == bridge.engine_hash()
            assert (folder / "transcript.jsonl").is_file() and (folder / "sessions" / "agent-4").is_dir()
    job = json.loads((tmp_path / "eval" / "jobs" / "attempt-1" / "config.json").read_text())["decorum"]
    assert (job["mode"], job["backend"], job["silo"]["sha256"]) == ("silo", "local", bridge.engine_hash())
    assert "api_key" not in job["silo"]["settings"]


def test_teams_that_fail_are_failed_trials_and_a_subset_can_be_run(tmp_path, dataset):
    done = evaluate(tmp_path / "eval", BASE, dataset, "--tasks", "I-02_s0", SILO_SCRIPTED_PASS_RATE="0")
    assert done.returncode == 0, done.stderr
    results = json.loads((tmp_path / "eval" / "results.json").read_text())
    (trial,) = results["attempts"][0]["trials"]
    assert (trial["task"], trial["outcome"], trial["reward"], trial["valid"]) == ("I-02_s0", "failed", 0, True)


def test_a_rule_whose_check_raises_makes_the_trial_invalid_and_fails_stage0(tmp_path, dataset):
    child = version(tmp_path, RAISING)
    done = evaluate(tmp_path / "eval", child, dataset, "--tasks", "I-01_s0")
    assert done.returncode == 0, done.stderr
    (trial,) = json.loads((tmp_path / "eval" / "results.json").read_text())["attempts"][0]["trials"]
    # the team submitted the right answer, and the trial still counts as a fail: a broken rule cannot hide behind it
    assert (trial["outcome"], trial["validity"], trial["rule_errors"], trial["reward"]) == ("invalid", "rule_invalid", 5, 1)
    check = backend.ScriptCommands(paths.TREE).check(child, tmp_path / "out", {})
    findings = gates.smoke_findings(gates.GateRun(check.exit_code, check.timed_out, check.records))
    assert check.exit_code == 1 and [f.code for f in findings] == ["smoke_failed"]
    assert "5 rule check(s) raised" in findings[0].message


def test_describe_only_shows_the_rules_and_blocks_nothing(tmp_path, dataset):
    child = version(tmp_path, RULE)
    done = evaluate(tmp_path / "eval", child, dataset, "--tasks", "I-01_s0", "--rule-mode", "all=describe_only")
    assert done.returncode == 0, done.stderr
    results = json.loads((tmp_path / "eval" / "results.json").read_text())
    assert (results["rule_mode"], results["rule_modes"]) == ("describe_only", {"hear_three": "describe_only"})
    folder = Path(results["attempts"][0]["trials"][0]["trial_dir"])
    assert behaviour.count(folder, {"metric": "rule_blocks"}) == 0
    assert json.loads((folder / "summary.json").read_text())["rule_mode"] == "describe_only"
    prompt = (folder / "sessions" / "agent-0" / "agent-0.jsonl").read_text()
    assert "heard from at least three other agents" in prompt


def test_a_dry_run_launches_nothing(tmp_path, dataset):
    done = evaluate(tmp_path / "eval", BASE, dataset, "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "launch:" in done.stdout and "plan:" in done.stdout
    assert not (tmp_path / "eval").exists()


def test_the_launcher_refuses_a_dataset_whose_task_folders_are_missing(tmp_path, dataset, monkeypatch):
    monkeypatch.setenv("SILO_TASKS_DIR", str(tmp_path / "nowhere"))
    done = evaluate(tmp_path / "eval", BASE, dataset, "--dry-run", SILO_TASKS_DIR=str(tmp_path / "nowhere"))
    assert done.returncode == 2 and "instance" in done.stderr


def test_the_stage0_check_accepts_a_good_version_and_names_what_is_wrong_with_a_bad_one(tmp_path):
    commands = backend.ScriptCommands(paths.TREE, gate_timeout_sec=120)
    good = commands.check(version(tmp_path, RULE, "v001-good"), tmp_path / "out-good", {})
    assert (good.exit_code, good.timed_out, [(r["step"], r["status"]) for r in good.records]) == \
        (0, False, [("rulebook", "pass"), ("wiring", "pass"), ("smoke", "pass")])
    assert gates.smoke_findings(gates.GateRun(good.exit_code, good.timed_out, good.records)) == []
    bad = commands.check(version(tmp_path, LOOPING, "v002-bad"), tmp_path / "out-bad", {})
    findings = gates.smoke_findings(gates.GateRun(bad.exit_code, bad.timed_out, bad.records))
    assert bad.exit_code == 1 and [f.code for f in findings] == ["rulebook_invalid"]
    assert "loops are not allowed" in findings[0].message
    assert json.loads((tmp_path / "out-bad" / "check-result.json").read_text()) == bad.records
    quick = backend.ScriptCommands(paths.TREE, smoke=False).check(version(tmp_path, RULE, "v003-quick"),
                                                                  tmp_path / "out-quick", {})
    assert (quick.exit_code, quick.records[-1]["status"], quick.records[-1]["code"]) == (0, "skip", "not_requested")
    assert bad.records[-1]["code"] == "static_failed"  # the smoke is skipped once the format check has failed
    schema = jsonschema.Draft202012Validator(json.loads((CONTRACTS / "check-result.schema.json").read_text()))
    for records in (good.records, bad.records, quick.records):  # the records keep the shared contract
        schema.validate(records)


def test_a_check_that_cannot_run_is_the_hosts_environment_not_the_versions_fault(tmp_path, monkeypatch):
    monkeypatch.setenv("SILO_PYTHON", str(tmp_path / "no-such-python"))
    result = backend.ScriptCommands(paths.TREE).check(version(tmp_path, RULE), tmp_path / "out", {})
    assert result.exit_code == 2 and result.records[0]["code"] == "environment"


def test_the_proposers_validator_command_runs_on_the_copied_reference_sources(tmp_path, silo):
    repo = tmp_path / "repo"
    workspace.copy_silo_reference(silo, repo)
    assert (repo / "silo-bench" / "src" / "rules.py").is_file() and (repo / "silo-bench" / "src" / "__init__.py").is_file()
    assert (repo / "silo-bench" / "prompts" / "agents_profile.md").is_file()
    script = repo / "decorum" / "evolver_silo" / "silo" / "check_version.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(EVOLVER / "silo" / "check_version.py", script)
    env = {k: v for k, v in os.environ.items() if k != "SILO_BENCH_DIR"}

    def check(folder: Path) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(script), str(folder)], capture_output=True, text=True, env=env)

    good = check(version(tmp_path, RULE, "v001-good"))
    assert good.returncode == 0 and "rulebook.py: valid, 1 rule(s)" in good.stdout
    assert "wiring.json: valid, every pair connected" in good.stdout
    bad = check(version(tmp_path, LOOPING, "v002-bad"))
    assert bad.returncode == 1 and "rulebook.py: REJECTED" in bad.stdout and "loops are not allowed" in bad.stdout
    # the view code imports there too, so a session can replay a transcript into the views a check saw
    replay = subprocess.run(
        [sys.executable, "-c", "import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); "
                               "from src.transcript import History; "
                               "print(History(5).situation(0, 'finalize', 3, answer=1)[1]['matching_attempts'])",
         str(repo / "silo-bench")], capture_output=True, text=True, env=env)
    assert (replay.returncode, replay.stdout.strip()) == (0, "1"), replay.stderr
    assert not list((repo / "silo-bench").rglob("__pycache__"))
