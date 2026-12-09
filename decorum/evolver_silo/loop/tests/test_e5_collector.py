"""Q-E5-2: the scoring rules of the collector (E-16; contracts/cli.md 5.7, layouts.md 8.5 and 9.4).

Trial folders are Silo-Bench team runs built from the fixture trial `fixtures/trial-silo` (`e5_support.place_trial`:
solved, not solved, a rule whose check raised, a team run that could not be started) and scored by `collect.py`'s
own functions; the last tests replay whole job folders through the collector, as a `--resume` does.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from e5_support import (FIXTURE_KERNEL, MODELS, TASK_A, TASK_B, THINKING, V900, V900_SHA, edit_json, job_record, load,
                        make_call, place_trial, validate_results)

from conftest import REPO_ROOT

import collect
from loop import dataset_file, hashes

LOG = collect.Log()


def score(trial: Path, mode: str = "silo") -> collect.Run:
    return collect.score_run(trial, collect.trial_task(trial), mode, LOG)


@pytest.fixture
def job(tmp_path: Path) -> Path:
    d = tmp_path / "out" / "jobs" / "attempt-1"
    d.mkdir(parents=True)
    return d


# ------------------------------------------------------------------------------------------- one trial each


def test_q_e5_2_the_four_kinds_of_trial_classify_as_layouts_says(job):
    """A solved, a not solved, a rule-error and a never-started team run give the results of layouts.md 8.6."""
    got = {k: score(place_trial(job, k)) for k in ("passed", "failed", "rule-error", "no-summary")}
    assert [(r.outcome, r.validity, r.infra_reason, r.grade_source) for r in got.values()] == [
        ("passed", "valid", None, "verifier"), ("failed", "valid", None, "verifier"),
        ("invalid", "rule_invalid", None, "verifier"), ("infra_error", "infra_invalid", "sandbox", None)]
    assert got["passed"].task == TASK_A and got["no-summary"].task == TASK_B
    assert (got["passed"].reward, got["failed"].reward, got["rule-error"].reward) == (1, 0, 0)
    assert (got["passed"].rule_errors, got["rule-error"].rule_errors) == (0, 1)
    assert got["passed"].end_reason == "all_finalized" and got["passed"].duration_sec == 180.0
    assert got["passed"].trial_dir == job / "trial-passed" / "agent" / "decorum"
    assert got["no-summary"].rule_errors is None and got["no-summary"].end_reason is None
    assert got["no-summary"].duration_sec == 70  # result.json started_at to finished_at


def test_q_e5_2_reward_precedence_regrade_verifier_pier(job):
    t = place_trial(job, "passed")
    (t / "regrade").mkdir()
    (t / "regrade" / "reward.json").write_text('{"reward": 0, "graded_by": "person"}')
    r = score(t)
    assert (r.reward, r.grade_source, r.outcome) == (0, "regrade", "failed")
    (t / "regrade" / "reward.json").write_text('{"graded_by": "person"}')  # a file without a reward: next place
    assert (score(t).reward, score(t).grade_source) == (1, "verifier")
    (t / "verifier" / "reward.json").unlink()
    assert (score(t).reward, score(t).grade_source) == (1, "pier")


def test_q_e5_2_a_reward_other_than_0_or_1_is_logged_and_skipped(job, tmp_path):
    t = place_trial(job, "passed")
    edit_json(t / "verifier" / "reward.json", lambda d: d.update(reward=0.5))
    edit_json(t / "result.json", lambda d: d["verifier_result"]["rewards"].update(reward=0))
    log = collect.Log()
    log.open(tmp_path / "evaluate.log")
    r = collect.score_run(t, TASK_A, "silo", log)
    assert (r.reward, r.grade_source) == (0, "pier")
    assert "verifier/reward.json holds reward 0.5" in (tmp_path / "evaluate.log").read_text()


@pytest.mark.parametrize("case, reason", [
    ("no summary", "no_summary"), ("unparseable summary", "no_summary"), ("model server unreachable", "model_api"),
    ("ended by a signal", "signal"), ("a reason the collector does not know", "no_summary"),
    ("no grade", "no_grade"), ("bridge exit 2", "config_error")])
def test_q_e5_2_infra_reasons(job, case, reason):
    t = place_trial(job, "passed")
    s = t / "agent" / "decorum" / "summary.json"
    if case == "no summary":
        s.unlink()
    elif case == "unparseable summary":
        s.write_text('{"schema_version": 1, "valid": tr')
    elif case in ("model server unreachable", "ended by a signal", "a reason the collector does not know"):
        # the bridge's summary of a run that was cut off: not valid, with the reason (the reward stays in place)
        named = {"model server unreachable": "model_api", "ended by a signal": "signal"}.get(case, "out_of_patience")
        edit_json(s, lambda d: d.update(valid=False, validity="infra_invalid", infra_reason=named,
                                        end_reason="model_unreachable"))
    elif case == "no grade":
        (t / "verifier" / "reward.json").unlink()
        edit_json(t / "result.json", lambda d: d.update(verifier_result=None))
    else:
        s.unlink()
        (t / "agent" / "decorum" / "kernel_exit.json").write_text('{"exit_code": 2}')
    r = score(t)
    assert (r.validity, r.infra_reason, r.outcome, r.as_trial()["valid"]) == ("infra_invalid", reason, "infra_error",
                                                                             False)


def test_q_e5_2_rule_error_with_reward_1_is_invalid_and_a_fail(job, tmp_path):
    t = place_trial(job, "rule-error")
    edit_json(t / "verifier" / "reward.json", lambda d: d.update(reward=1))
    r = score(t)
    assert (r.outcome, r.validity, r.reward, r.rule_errors, r.infra_reason) == ("invalid", "rule_invalid", 1, 1, None)
    attempt = {"attempt": 1, "trials": [r.as_trial()]}
    s = collect.summarize([attempt], None)
    assert s["pass_rate_per_attempt"] == [0.0] and s["invalid"] == 1


def test_q_e5_2_a_rule_errors_that_is_not_a_count_reads_as_no_summary(job):
    t = place_trial(job, "passed")
    edit_json(t / "agent" / "decorum" / "summary.json", lambda d: d.update(rule_errors="1"))
    r = score(t)
    assert (r.validity, r.infra_reason, r.rule_errors, r.summary) == ("infra_invalid", "no_summary", None, None)


def test_q_e5_2_cost_falls_back_to_the_launcher_record(job):
    t = place_trial(job, "passed", cost=0.3)
    assert score(t).cost_usd == 0.3  # the summary's cost, whatever the launcher's record says
    edit_json(t / "agent" / "decorum" / "summary.json", lambda d: d.pop("cost_usd"))
    edit_json(t / "result.json", lambda d: d.pop("agent_result"))
    assert score(t).cost_usd is None
    edit_json(t / "result.json", lambda d: d.update(agent_result={"cost_usd": 0.7}))
    assert score(t).cost_usd == 0.7


def test_q_e5_2_infra_trials_are_out_of_the_pass_rate_and_flagged():
    trial = {"outcome": "passed", "cost_usd": None, "task": TASK_A}
    infra = {"outcome": "infra_error", "cost_usd": 0.25, "task": TASK_B}
    attempts = [{"attempt": 1, "trials": [trial, infra]}, {"attempt": 2, "trials": [dict(infra, task=TASK_A)]}]
    s = collect.summarize(attempts, None)
    assert s["pass_rate_per_attempt"] == [1.0, None] and s["mean"] == 1.0
    assert (s["infra_errors"], s["cost_usd"], s["infra_flagged_attempts"]) == (2, 0.5, [1, 2])
    assert collect.summarize(attempts, [TASK_A])["infra_flagged_attempts"] == []


# ------------------------------------------------------------------------------------------- whole job folders


def resume_over(out: Path, call: collect.Call, attempts: list[dict]) -> int:
    """Write a results.json holding `attempts` (no trials yet) and let a --resume collect the job folders."""
    ev = collect.Evaluation(call, collect.Log())
    ev.results["attempts"] = attempts
    out.mkdir(parents=True, exist_ok=True)
    collect.write_json_atomic(out / "results.json", ev.results)
    return collect.Evaluation(call, collect.Log()).run()


ATTEMPT = {"attempt": 1, "job": "attempt-1", "started_at": "2026-12-06T10:00:00Z", "complete": False, "trials": []}


def test_q_e5_2_job_folders_give_the_whole_results_json(tmp_path):
    """The collector derives a complete results.json from the job folders alone: two attempts, a retry job, every
    kind of trial (every attempt kept; the retried task's last run scored, its retries counted)."""
    out = tmp_path / "out"
    jobs = out / "jobs"
    for job, trials in (("attempt-1", [("passed", 0.25), ("rule-error", 0.125)]),
                        ("attempt-2", [("failed", 0.25), ("no-summary", None)]),
                        ("attempt-2-retry-1", [("no-summary", None)])):
        (jobs / job).mkdir(parents=True)
        for kind, cost in trials:
            place_trial(jobs / job, kind, cost=cost)
    call = make_call(out, attempts=2, retry_infra=1, resume=True)
    (jobs / "attempt-1" / "config.json").write_text(json.dumps(job_record(call)))
    attempts = [{"attempt": n, "job": f"attempt-{n}", "started_at": f"2026-12-06T1{n}:00:00Z", "complete": False,
                 "trials": []} for n in (1, 2)]
    assert resume_over(out, call, attempts) == 0
    got = load(out / "results.json")
    validate_results(got)
    for a in got["attempts"]:
        for t in a["trials"]:  # absolute <out>/jobs/<job>/<trial>/agent/decorum
            d = Path(t["trial_dir"])
            assert d.parents[3] == jobs and d.parents[1].is_dir()
            t["trial_dir"] = str(d.relative_to(d.parents[2]))
    common = {"infra_reason": None, "infra_retries": 0, "end_reason": "all_finalized", "duration_sec": 180.0,
              "grade_source": "verifier"}
    assert got == {
        "schema_version": 1, "complete": True, "stopped": None, "unlocked": False, "version": V900,
        "version_sha256": V900_SHA, "kernel_sha256": FIXTURE_KERNEL, "dataset": "fixture-2@1a28e53ed940",
        "tasks_requested": None, "mode": "silo", "rule_mode": "enforce", "rule_modes": {}, "backend": "local",
        "concurrency": 2, "models": MODELS, "thinking": THINKING,
        "attempts": [
            {"attempt": 1, "job": "attempt-1", "started_at": "2026-12-06T11:00:00Z", "complete": True, "trials": [
                {"task": TASK_A, "trial_dir": "trial-passed/agent/decorum", "reward": 1, "outcome": "passed",
                 "valid": True, "validity": "valid", "rule_errors": 0, "cost_usd": 0.25, **common},
                {"task": TASK_B, "trial_dir": "trial-rule-error/agent/decorum", "reward": 0, "outcome": "invalid",
                 "valid": False, "validity": "rule_invalid", "rule_errors": 1, "cost_usd": 0.125, **common}]},
            {"attempt": 2, "job": "attempt-2", "started_at": "2026-12-06T12:00:00Z", "complete": True, "trials": [
                {"task": TASK_A, "trial_dir": "trial-failed/agent/decorum", "reward": 0, "outcome": "failed",
                 "valid": True, "validity": "valid", "rule_errors": 0, "cost_usd": 0.25, **common},
                {"task": TASK_B, "trial_dir": "trial-no-summary/agent/decorum", "reward": None,
                 "outcome": "infra_error", "valid": False, "validity": "infra_invalid", "infra_reason": "sandbox",
                 "infra_retries": 1, "rule_errors": None, "end_reason": None, "cost_usd": 0, "duration_sec": 70,
                 "grade_source": None}]}],
        "summary": {"pass_rate_per_attempt": [0.5, 0.0], "mean": 0.25, "tasks_that_flipped": 1, "invalid": 1,
                    "infra_errors": 1, "cost_usd": 0.625, "infra_flagged_attempts": [2]}}


def test_q_e5_2_mixed_version_hashes_are_refused_and_nothing_more_is_written(tmp_path):
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    place_trial(job, "passed")
    place_trial(job, "rule-error", version=(V900, "0" * 64))  # a team run under another version's files
    call = make_call(out, resume=True)
    with pytest.raises(collect.Refusal, match="version_sha256"):
        resume_over(out, call, [dict(ATTEMPT)])
    recorded = load(out / "results.json")
    assert [t["task"] for t in recorded["attempts"][0]["trials"]] == [TASK_A]  # nothing written after the refusal


@pytest.mark.parametrize("field, value", [("models", {"authority": "local/other-model"}),
                                          ("models", {"worker_thinking": "off"}),
                                          ("rule_mode", "describe_only"), ("version", "0" * 64),
                                          ("silo", "1" * 64)])  # another Silo-Bench engine
def test_q_e5_2_other_models_rule_mode_or_version_are_refused(tmp_path, field, value):
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    place_trial(job, "passed")
    other = place_trial(job, "rule-error")

    def change(s):
        if field == "models":
            s["models"].update(value)
        elif field in ("version", "silo"):
            s[field]["sha256"] = value
        else:
            s.update(rule_mode=value)

    edit_json(other / "agent" / "decorum" / "summary.json", change)
    with pytest.raises(collect.Refusal, match="refused to combine"):
        resume_over(out, make_call(out, resume=True), [dict(ATTEMPT)])


def test_q_e5_2_the_first_trial_names_the_models_of_a_resumed_call(tmp_path):
    """The models of a call are what its trials ran under: the first summary read sets them (a `--resume` may be
    started from a shell without the model settings), every later one must agree."""
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    for kind in ("passed", "rule-error"):
        edit_json(place_trial(job, kind) / "agent" / "decorum" / "summary.json", lambda s: s["models"].update(
            authority="local/qwen-team", worker="local/qwen-team", authority_thinking="off", worker_thinking="off"))
    assert resume_over(out, make_call(out, resume=True), [dict(ATTEMPT)]) == 0
    r = load(out / "results.json")
    assert r["models"] == {"manager": "local/qwen-team", "member": "local/qwen-team"}
    assert r["thinking"] == {"manager": "off", "member": "off"}


def test_q_e5_2_the_collector_writes_only_results_and_its_log(tmp_path):
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    for kind in ("passed", "rule-error"):
        place_trial(job, kind)
    before = hashes.hash_tree(out / "jobs")
    assert resume_over(out, make_call(out, resume=True), [dict(ATTEMPT)]) == 0
    assert hashes.hash_tree(out / "jobs") == before
    assert sorted(p.name for p in out.iterdir()) == ["evaluate.log", "jobs", "results.json"]
    log = (out / "evaluate.log").read_text()
    assert "scoring rules" in log and "regrade/reward.json, then verifier/reward.json" in log
    assert load(out / "results.json")["kernel_sha256"] == FIXTURE_KERNEL


@pytest.mark.parametrize("key, value", [
    ("version_sha256", "1" * 64), ("kernel_sha256", "1" * 64), ("mode", "forum"), ("rule_mode", "describe_only"),
    ("rule_modes", {"hear_before_finalize": "describe_only"}), ("dataset", "fixture-2@000000000000"),
    ("models", {"manager": "local/other-model", "member": "local/other-model"}),
    ("thinking", {"manager": "off", "member": "off"})])
def test_q_e5_2_a_job_record_naming_another_call_is_refused(tmp_path, key, value):
    """The launcher's record of a job (`config.json` `decorum`, layouts.md 9.3) must name this call: its version and
    kernel hashes, mode, rule mode, dataset and the team's model."""
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    place_trial(job, "passed")
    place_trial(job, "failed", task=TASK_B)
    call = make_call(out, resume=True)
    (job / "config.json").write_text(json.dumps(job_record(call, **{key: value})))
    # (the record is read first, so its models become the call's and the first trial's summary is what disagrees)
    what = "names models" if key in ("models", "thinking") else f"config.json names {key}"
    with pytest.raises(collect.Refusal, match=what):
        resume_over(out, call, [dict(ATTEMPT)])
    assert load(out / "results.json")["attempts"][0]["trials"] == []  # nothing collected after the refusal
    (job / "config.json").write_text(json.dumps(job_record(call)))  # the call's own record is accepted
    assert resume_over(out, make_call(out, resume=True), [dict(ATTEMPT)]) == 0
    assert [t["outcome"] for t in load(out / "results.json")["attempts"][0]["trials"]] == ["passed", "failed"]


def test_q_e5_2_a_job_record_naming_another_engine_is_refused(tmp_path):
    """The launcher records the engine it asked the bridge for (`config.json` `decorum.silo.sha256`); trials run on
    another engine are refused. A record of zeros (`SILO_SKIP_ENGINE_HASH`) names no engine and is not compared."""
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    place_trial(job, "passed")
    place_trial(job, "failed", task=TASK_B)
    call = make_call(out, resume=True)
    (job / "config.json").write_text(json.dumps(job_record(call, silo={"sha256": "1" * 64})))
    with pytest.raises(collect.Refusal, match="names the Silo-Bench engine"):
        resume_over(out, call, [dict(ATTEMPT)])
    (job / "config.json").write_text(json.dumps(job_record(call, silo={"sha256": "0" * 64})))
    assert resume_over(out, make_call(out, resume=True), [dict(ATTEMPT)]) == 0


def test_q_e5_2_resume_finds_a_lost_retry_run_after_a_sandbox_run_without_result_json(tmp_path):
    """Q-E5-6 too: the recorded run is located by its folder, so a finished retry run after it is never re-run."""
    out = tmp_path / "out"
    first, retry = out / "jobs" / "attempt-1", out / "jobs" / "attempt-1-retry-1"
    retry.mkdir(parents=True)
    a = place_trial(first, "passed")
    b = place_trial(first, "no-summary")
    (b / "result.json").unlink()  # the job ended without it: scored as sandbox at the time
    place_trial(retry, "passed", task=TASK_B)
    call = make_call(out, backend="faux", retry_infra=1, resume=True)
    log = collect.Log()
    runs = [collect.score_run(a, TASK_A, "silo", log), collect.score_run(b, TASK_B, "silo", log)]
    assert runs[1].infra_reason == "sandbox"
    attempts = [{**ATTEMPT, "trials": [r.as_trial() for r in runs]}]
    assert resume_over(out, call, attempts) == 0
    r = load(out / "results.json")
    assert [(t["task"], t["outcome"], t["infra_retries"]) for t in r["attempts"][0]["trials"]] == [
        (TASK_A, "passed", 0), (TASK_B, "passed", 1)]
    assert sorted(p.name for p in (out / "jobs").iterdir()) == ["attempt-1", "attempt-1-retry-1"]


def test_q_e5_2_content_hash_equals_datasets_py(monkeypatch):
    """loop.dataset_file.content_hash is phase 1's datasets.content_hash (layouts.md 6.2), read-only import."""
    spec = importlib.util.spec_from_file_location("p1_datasets", REPO_ROOT / "base_forum" / "scripts" / "datasets.py")
    p1 = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)  # no __pycache__ in phase 1's folder
    spec.loader.exec_module(p1)
    for bench, tasks in (("swebenchpro", [TASK_A, TASK_B]), ("deepswe", ["x"]), ("swebenchpro", [TASK_B, TASK_A]),
                         ("silobench", ["I-01_s0", "I-02_s101"])):
        assert dataset_file.content_hash(bench, tasks) == p1.content_hash(bench, tasks)
