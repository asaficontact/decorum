"""Q-E1-7: backend results and timeouts (EA-16, EA-17, 02 section 6.5; 07 section 6.4), with the backend pieces
of WE1.3 and WE1.4: the required-field check against the frozen schema, the process-group runner, the results
reader, fingerprints, the stage 2 window's concurrency cap (EA-52) and the fake backend's memory mode."""

from __future__ import annotations

import copy
import json
import os
import stat
import sys
import time
from pathlib import Path

import jsonschema
import pytest

from conftest import CONTRACTS, EVOLVER, FIXTURES, LOOP_FIXTURES
from e1_support import ACTIVATION, TASKS, config, ready, scenario
from e2_helpers import silo_version
from loop import evolve, hashes
from loop.archive import Archive, read_json
from loop.backend import EvalRequest, EvaluateShBackend, check_results
from loop.fake.backend import FakeBackend
from loop.fake.scenario import Scenario

SCHEMA = json.loads((CONTRACTS / "results.schema.json").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)
DATASET_2 = LOOP_FIXTURES / "datasets" / "fixture-2.json"
KERNEL = "78363fc35b9157e49d588ceaf169754a831d24db0192aff3c19fc91403bb2f54"


def broken_copies(results: dict) -> list[dict]:
    """Copies of a valid results.json, each with one fault the schema refuses."""
    copies = []

    def edit(change):
        broken = copy.deepcopy(results)
        change(broken)
        copies.append(broken)

    edit(lambda r: r.pop("summary"))
    edit(lambda r: r.update(complete="yes"))
    edit(lambda r: r.update(stopped="tired"))
    edit(lambda r: r.update(complete=True, stopped="max_cost"))
    edit(lambda r: r.update(version_sha256="abc"))
    edit(lambda r: r.update(backend="fake"))
    edit(lambda r: r["summary"].pop("infra_flagged_attempts"))
    edit(lambda r: r["attempts"][0].pop("job"))
    edit(lambda r: r["attempts"][0]["trials"][0].pop("cost_usd"))
    edit(lambda r: r["attempts"][0]["trials"][0].update(outcome="passed", validity="infra_invalid"))
    edit(lambda r: r["attempts"][0]["trials"][0].update(reward=0.5))
    edit(lambda r: r["attempts"][0]["trials"][0].update(cost_usd=-1))
    edit(lambda r: r["attempts"][0]["trials"][0].update(valid=False))
    return copies


@pytest.mark.parametrize("fixture", ["results-complete.json", "results-incomplete.json"])
def test_q_e1_7_required_field_check_agrees_with_the_schema(fixture):
    """07 section 8 item 3: the loop's required-field check and the frozen schema accept the contract fixtures and
    refuse the same broken copies of them."""
    results = read_json(FIXTURES / fixture)
    assert VALIDATOR.is_valid(results) and check_results(results) == []
    for broken in broken_copies(results):
        assert not VALIDATOR.is_valid(broken), broken
        assert check_results(broken), broken


def canary_run(tmp_path, monkeypatch, knobs: dict):
    scen = scenario(calls={"host/c001/eval/canary-1": knobs})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scen)
    return env, env.evolve("run")


@pytest.mark.parametrize("knobs", [{"crash_after_trials": 1, "exit_code": 1}, {"bad_results": "missing"},
                                   {"bad_results": "invalid_schema"}, {"bad_results": "wrong_hash"}])
def test_q_e1_7_exit_1_or_bad_results_get_one_resume(tmp_path, monkeypatch, knobs):
    """Q-E1-7, EA-17: exit 1, and a results.json that is missing, breaks the schema or names another version, are
    handled as exit 1: one call with --resume, which here succeeds, and the round goes on."""
    env, code = canary_run(tmp_path, monkeypatch, knobs)
    assert code == 0
    canary = [c for c in env.calls() if c["out"] == "host/c001/eval/canary-1"]
    assert [c["status"] for c in canary] == ["crash", "complete"]
    assert "--resume" not in canary[0]["command"] and canary[1]["command"].endswith("--resume")
    assert env.decision("c001")["outcome"] == "flagged"
    assert len([a for a in Archive(env.run_dir).attempts("c001") if a["stage"] == "canary"]) == 3


@pytest.mark.parametrize("knobs", [{"crash_after_trials": 0, "exit_code": 1, "fail_runs": 2},
                                   {"bad_results": "wrong_hash", "fail_runs": 2}])
def test_q_e1_7_second_failure_is_infra_broken(tmp_path, monkeypatch, knobs):
    """Q-E1-7, EA-17: when the --resume call fails too the call is infra-broken, which the canary maps to
    void:canary_infra; results naming another hash are never collected."""
    env, code = canary_run(tmp_path, monkeypatch, knobs)
    assert code == 0
    assert [c["status"] for c in env.calls() if "canary" in c["out"]] == ["crash", "crash"]
    assert env.decision("c001")["outcome"] == "void:canary_infra"
    assert [a for a in Archive(env.run_dir).attempts("c001") if a["stage"] == "canary"] == []


def test_q_e1_7_exit_2_stops_and_resumes_later(tmp_path, monkeypatch):
    """Q-E1-7, EA-17: exit 2 stops the run with exit 2 and the candidate stays in progress; the next `run`
    resumes it."""
    env, code = canary_run(tmp_path, monkeypatch, {"crash_after_trials": 0, "exit_code": 2})
    assert code == evolve.ENV
    assert env.state()["current"] == "c001" and env.meta("c001")["stage"] == "canary"
    assert env.meta("c001")["status"] == "in_progress"
    assert env.evolve("run") == 0
    assert env.decision("c001")["outcome"] == "flagged"


def test_q_e1_7_exit_3_max_cost_voids_with_budget(tmp_path, monkeypatch):
    """Q-E1-7, EA-17: exit 3 with `stopped: max_cost`: collect, void:budget, the run stops with exit 3."""
    env, code = canary_run(tmp_path, monkeypatch, {"crash_after_trials": 1, "exit_code": 3, "stop": "max_cost"})
    assert code == evolve.CAP
    assert env.decision("c001")["outcome"] == "void:budget"
    assert len([a for a in Archive(env.run_dir).attempts("c001") if a["stage"] == "canary"]) == 1


def test_q_e1_7_exit_3_too_many_invalid_is_collected_for_the_gate(tmp_path, monkeypatch):
    """Q-E1-7, EA-17: exit 3 with `stopped: too_many_invalid`: what finished is collected for the gate. The fake's
    trials are never rule_invalid (its rule-error knob gives a valid failed trial), so the invalid trials are infra
    errors (each run twice: --retry-infra 1); the full pass carried --abort-after-invalid 3."""
    infra = [[t, 1, 2] for t in TASKS[2:6]]
    scen = scenario(calls={"host/c001/eval/full-1": {"infra_error_on": infra}})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scen)
    assert env.evolve("run") == 0
    full = next(c for c in env.calls() if c["out"] == "host/c001/eval/full-1")
    assert full["status"] == "too_many_invalid" and "--abort-after-invalid 3" in full["command"]
    attempts = [a for a in Archive(env.run_dir).attempts("c001") if a["stage"] == "full"]
    assert len(attempts) == 6 and sum(a["validity"] == "infra_invalid" for a in attempts) == 4
    assert not any(a["validity"] == "rule_invalid" for a in attempts)


def stand_in_evaluate_sh(tmp_path: Path, monkeypatch, knobs: dict) -> Path:
    """An `evaluate.sh` that runs the fake backend's subprocess mode."""
    scenario_path = tmp_path / "scenario.json"
    scenario_path.write_text(json.dumps({"calls": {"out": knobs}}))
    monkeypatch.setenv("DECORUM_FAKE_SCENARIO", str(scenario_path))
    monkeypatch.setenv("DECORUM_FAKE_KERNEL_SHA256", KERNEL)
    monkeypatch.setenv("PYTHONPATH", str(EVOLVER))
    script = tmp_path / "evaluate.sh"
    script.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m loop.fake.backend "$@"\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def subprocess_backend(tmp_path: Path, script: Path, **kwargs) -> EvaluateShBackend:
    return EvaluateShBackend(tmp_path, label="local", kernel_sha256=KERNEL, harness_commit="c" * 40, retry_infra=1,
                             concurrency_total=5, lock_path=tmp_path / "evaluate.lock", evaluate_sh=script, **kwargs)


def subprocess_request(tmp_path: Path, version: Path) -> EvalRequest:
    return EvalRequest(version_dir=version, dataset=DATASET_2, out=tmp_path / "out", bucket="canary",
                       candidate="c001", concurrency=4, max_cost_usd=8.0, version_sha256=hashes.hash_version(version))


def test_q_e1_7_timeout_kills_the_whole_process_group(tmp_path, monkeypatch):
    """Q-E1-7, EA-16: a call that hangs past its timeout, with a child process, gets SIGTERM then SIGKILL on its
    process group; afterwards no process of the group is alive, the call counts as a crash, and the backend
    raised nothing."""
    version = silo_version(tmp_path / "versions")
    backend = subprocess_backend(tmp_path, stand_in_evaluate_sh(tmp_path, monkeypatch, {"hang_sec": 600}),
                                 trial_wall_clock_sec=1, trial_margin_sec=1, term_grace_sec=1, poll_sec=0.2)
    req = subprocess_request(tmp_path, version)
    # ceil(2 trials x 2 / 4) x (1 + 1): the longest one team run may take is the run's eval.trial_wall_clock_sec
    assert backend.timeout_sec(req) == 2
    assert backend.environment()["SILO_TRIAL_TIMEOUT_SEC"] == "1"  # the launcher ends a team run at the same limit
    started = time.monotonic()
    result = backend.evaluate(req)
    assert time.monotonic() - started < 10
    assert (result.exit_code, result.timed_out, result.status) == (None, True, "crash")
    child = int((req.out / "hang-child.pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
    assert result.fingerprint["out"] == "out" and (tmp_path / "host" / "fingerprints.jsonl").exists()


def test_q_e1_7_subprocess_call_polls_and_fingerprints(tmp_path, monkeypatch):
    """EA-16 to EA-18, 02 section 5.16: the subprocess backend builds the evaluate.sh command line of 02 section
    6.3, polls results.json while the call runs, reads it at the end, and appends one fingerprint line with the
    model ids found in the trials' session files. A paid backend holds the host lock; faux does not."""
    script = stand_in_evaluate_sh(tmp_path, monkeypatch, {"trial_sec": 0.4})
    backend = subprocess_backend(tmp_path, script, trial_margin_sec=600, poll_sec=0.1)
    assert backend.takes_lock
    seen = []
    version = silo_version(tmp_path / "versions")
    req = subprocess_request(tmp_path, version)
    result = backend.evaluate(req, on_progress=lambda r, results: seen.append(len(results["attempts"][0]["trials"])))
    assert result.status == "complete" and result.exit_code == 0
    assert 1 in seen  # the poll saw the call after its first trial
    # this arm's mode and thinking setting are the only values outside the contract's closed lists
    problems = [e.message for e in VALIDATOR.iter_errors(result.results)]
    assert problems and all("'silo' is not one of" in m or "'on' is not" in m for m in problems), problems
    assert check_results(result.results) == []
    assert backend.command(req)[1:] == [
        str(req.version_dir), str(DATASET_2), "--mode", "silo", "--rule-mode", "all=enforce", "--backend", "local",
        "--retry-infra", "1", "--no-manifest-write", "--max-cost-usd", "8.0000", "--out", str(req.out),
        "--attempts", "1", "--concurrency", "4"]
    lines = [json.loads(line) for line in (tmp_path / "host" / "fingerprints.jsonl").read_text().splitlines()]
    assert len(lines) == 1
    # every agent of a team runs one model: the sessions of the five agents name it, and so does results.json
    assert lines[0]["models_returned"] == ["local/fake-team"]
    assert lines[0]["models_requested"] == {"manager": "local/fake-team", "member": "local/fake-team"}
    assert backend.timeout_sec(req) == (21600 + 600) * 1  # the default limit of one team run, plus the margin
    faux = EvaluateShBackend(tmp_path, label="faux", kernel_sha256=KERNEL, harness_commit="", retry_infra=1,
                             concurrency_total=5, lock_path=tmp_path / "lock", evaluate_sh=script, trial_margin_sec=1)
    assert not faux.takes_lock
    assert faux.dry_run(subprocess_request(tmp_path, version)) == 0
    assert "launch: faux attempt=1" in (tmp_path / "host" / "dry-run.log").read_text()  # finding 15: own group


def test_q_e1_7_stage_2_window_respects_the_total_concurrency(tmp_path):
    """EA-29, EA-52: the two calls of a window may use at most `eval.concurrency_total` together."""
    backend = FakeBackend(Scenario(), None, memory=True, kernel_sha256=KERNEL, concurrency_total=5)
    version = silo_version(tmp_path / "versions")
    a = EvalRequest(version, DATASET_2, tmp_path / "a", "full", "c001", 4, 45.0, hashes.hash_version(version))
    with pytest.raises(ValueError):
        backend.evaluate_pair(a, EvalRequest(version, DATASET_2, tmp_path / "b", "sentinel", "c001", 2, 12.0,
                                             a.version_sha256))
    full, sentinel = backend.evaluate_pair(a, EvalRequest(version, DATASET_2, tmp_path / "b", "sentinel", "c001", 1,
                                                          12.0, a.version_sha256))
    assert full.status == sentinel.status == "complete"


def test_q_e1_7_memory_mode_is_the_same_fake(tmp_path):
    """WE1.4, 02 section 6.5: the fake backend's memory mode (the simulation's) gives the same results as its file
    mode, writes no file, and keeps each trial's summary.json (a team trial's); its results.json validates against
    the schema but for the two values of this arm the kernel's closed lists do not hold (mode `silo`, thinking
    `on`; docs/PRDs/evolver-silo/PLAN.md section 3), which the loop's own check accepts."""
    version = silo_version(tmp_path / "versions")
    scen = Scenario({"seed": 3, "versions": {"*": {"p_pass": 0.5, "activation": {**ACTIVATION, "count": 2}}},
                     "calls": {"out": {"rule_error_on": [[TASKS[1], 1]]}}})
    sha = hashes.hash_version(version)
    memory = FakeBackend(scen, None, memory=True, kernel_sha256=KERNEL).evaluate(
        EvalRequest(version, DATASET_2, tmp_path / "memory" / "out", "full", "c001", 4, 45.0, sha, mode="silo"))
    on_disk = FakeBackend(scen, tmp_path, kernel_sha256=KERNEL).evaluate(
        EvalRequest(version, DATASET_2, tmp_path / "disk" / "out", "full", "c001", 4, 45.0, sha, mode="silo"))
    for r in (memory, on_disk):
        problems = [e.message for e in VALIDATOR.iter_errors(r.results)]
        assert problems and all("'silo' is not one of" in m or "'on' is not" in m for m in problems), problems
        assert check_results(r.results) == []

    def comparable(results):
        trials = [{k: v for k, v in t.items() if k != "trial_dir"} for e in results["attempts"] for t in e["trials"]]
        return {k: v for k, v in results.items() if k != "attempts"}, trials

    assert comparable(memory.results) == comparable(on_disk.results)
    first = memory.summaries[(1, TASKS[0])]
    assert memory.results["mode"] == "silo" and first["mode"] == "silo"
    assert memory.results["models"] == {"manager": "local/fake-team", "member": "local/fake-team"}
    assert memory.results["thinking"] == {"manager": "on", "member": "on"}
    assert first["version"] == {"name": "v900-fixture", "sha256": sha} and first["task"]["id"] == TASKS[0]
    assert first["team"]["blocks"] == {"total": 2, "by_rule": {"hear_before_finalize": 2}, "by_pair": {}}
    second = next(t for t in memory.results["attempts"][0]["trials"] if t["task"] == TASKS[1])
    assert (second["outcome"], second["validity"]) == ("failed", "valid")  # the rule-error knob: a valid failed trial
    failed = memory.summaries[(1, TASKS[1])]["team"]
    assert failed["blocks"]["by_rule"] == {} and (failed["success"], failed["failure_labels"]) == \
        (False, ["consensus_failure"])
    trial_dir = Path(on_disk.results["attempts"][0]["trials"][0]["trial_dir"])
    assert read_json(trial_dir / "summary.json") == first
    assert sorted(p.name for p in trial_dir.iterdir()) == ["kernel_exit.json", "rule_log.jsonl", "sessions",
                                                            "summary.json", "transcript.jsonl"]
    assert not (tmp_path / "memory").exists()
