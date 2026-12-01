"""Q-E5-2: the scoring rules of the collector (E-16; contracts/cli.md 5.7, layouts.md 8.5 and 9.4).

Trial folders are built from the contract fixtures (07 Q-E5-2) and scored by `collect.py`'s own functions; the last
tests replay whole job folders through the collector, as a `--resume` does.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest
from e5_support import (FIXTURE_KERNEL, TASK_A, TASK_B, edit_json, load, make_call, place_trial,
                        validate_results)

from conftest import FIXTURES, LOOP_FIXTURES, REPO_ROOT

import collect
from loop import dataset_file, hashes

LOG = collect.Log()


def score(trial: Path, mode: str = "forum") -> collect.Run:
    return collect.score_run(trial, collect.trial_task(trial), mode, LOG)


@pytest.fixture
def job(tmp_path: Path) -> Path:
    d = tmp_path / "out" / "jobs" / "attempt-1"
    d.mkdir(parents=True)
    return d


# ------------------------------------------------------------------------------------------- one trial each


def test_q_e5_2_fixture_trials_classify_as_layouts_says(job):
    """The four fixture trials give the results of layouts.md 8.6."""
    got = {f: score(place_trial(job, f)) for f in ("trial-decisions", "trial-failed", "trial-rule-error",
                                                    "trial-no-summary")}
    assert [(r.outcome, r.validity, r.infra_reason, r.grade_source) for r in got.values()] == [
        ("passed", "valid", None, "verifier"), ("failed", "valid", None, "verifier"),
        ("invalid", "rule_invalid", None, "verifier"), ("infra_error", "infra_invalid", "sandbox", None)]
    assert got["trial-decisions"].task == TASK_A and got["trial-no-summary"].task == TASK_B
    assert got["trial-no-summary"].rule_errors is None and got["trial-no-summary"].end_reason is None
    assert got["trial-no-summary"].duration_sec == 70  # result.json started_at to finished_at


def test_q_e5_2_reward_precedence_regrade_verifier_pier(job):
    t = place_trial(job, "trial-decisions")
    (t / "regrade").mkdir()
    (t / "regrade" / "reward.json").write_text('{"reward": 0, "graded_by": "person"}')
    r = score(t)
    assert (r.reward, r.grade_source, r.outcome) == (0, "regrade", "failed")
    (t / "regrade" / "reward.json").write_text('{"graded_by": "person"}')  # a file without a reward: next place
    assert (score(t).reward, score(t).grade_source) == (1, "verifier")
    (t / "verifier" / "reward.json").unlink()
    assert (score(t).reward, score(t).grade_source) == (1, "pier")


def test_q_e5_2_a_reward_other_than_0_or_1_is_logged_and_skipped(job, tmp_path):
    t = place_trial(job, "trial-decisions")
    edit_json(t / "verifier" / "reward.json", lambda d: d.update(reward=0.5))
    edit_json(t / "result.json", lambda d: d["verifier_result"]["rewards"].update(reward=0))
    log = collect.Log()
    log.open(tmp_path / "evaluate.log")
    r = collect.score_run(t, TASK_A, "forum", log)
    assert (r.reward, r.grade_source) == (0, "pier")
    assert "verifier/reward.json holds reward 0.5" in (tmp_path / "evaluate.log").read_text()


@pytest.mark.parametrize("case, reason", [
    ("no summary", "no_summary"), ("unparseable summary", "no_summary"), ("infra_invalid summary", "signal"),
    ("no grade", "no_grade"), ("kernel exit 2", "config_error")])
def test_q_e5_2_infra_reasons(job, case, reason):
    t = place_trial(job, "trial-decisions")
    s = t / "agent" / "decorum" / "summary.json"
    if case == "no summary":
        s.unlink()
    elif case == "unparseable summary":
        s.write_text('{"schema_version": 2, "valid": tr')
    elif case == "infra_invalid summary":
        shutil.copy(LOOP_FIXTURES / "summary-variants" / "infra-signal.json", s)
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
    t = place_trial(job, "trial-rule-error")
    edit_json(t / "verifier" / "reward.json", lambda d: d.update(reward=1))
    r = score(t)
    assert (r.outcome, r.validity, r.reward, r.rule_errors, r.infra_reason) == ("invalid", "rule_invalid", 1, 1, None)
    attempt = {"attempt": 1, "trials": [r.as_trial()]}
    s = collect.summarize([attempt], None)
    assert s["pass_rate_per_attempt"] == [0.0] and s["invalid"] == 1


def test_q_e5_2_a_rule_errors_that_is_not_a_count_reads_as_no_summary(job):
    t = place_trial(job, "trial-decisions")
    edit_json(t / "agent" / "decorum" / "summary.json", lambda d: d.update(rule_errors="1"))
    r = score(t)
    assert (r.validity, r.infra_reason, r.rule_errors, r.summary) == ("infra_invalid", "no_summary", None, None)


def test_q_e5_2_rule_errors_are_0_in_a_comparison_mode(job):
    r = score(place_trial(job, "trial-rule-error"), mode="single")
    assert (r.validity, r.rule_errors) == ("valid", 0)


def test_q_e5_2_cost_falls_back_to_the_launcher_record(job):
    t = place_trial(job, "trial-decisions")
    edit_json(t / "agent" / "decorum" / "summary.json", lambda d: d.pop("cost_usd"))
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


def test_q_e5_2_job_folders_reproduce_results_complete_json(tmp_path):
    """The collector derives fixtures/results-complete.json from the trial fixtures it names (every attempt kept)."""
    out = tmp_path / "out"
    jobs = out / "jobs"
    for job, trials in (("attempt-1", ["trial-decisions", "trial-rule-error"]),
                        ("attempt-2", ["trial-failed", "trial-no-summary"]),
                        ("attempt-2-retry-1", ["trial-no-summary"])):
        (jobs / job).mkdir(parents=True)
        for t in trials:
            place_trial(jobs / job, t)
    shutil.copy(FIXTURES / "job-config.json", jobs / "attempt-1" / "config.json")
    expected = load(FIXTURES / "results-complete.json")
    attempts = [{k: a[k] for k in ("attempt", "job", "started_at")} | {"complete": False, "trials": []}
                for a in expected["attempts"]]
    call = make_call(out, attempts=2, retry_infra=1, resume=True)
    assert resume_over(out, call, attempts) == 0
    got = load(out / "results.json")
    validate_results(got)
    for a in got["attempts"]:
        for t in a["trials"]:  # absolute <out>/jobs/<job>/<trial>/agent/decorum; the fixture's is relative
            d = Path(t["trial_dir"])
            assert d.parents[3] == jobs and d.parents[1].is_dir()
            t["trial_dir"] = str(d.relative_to(d.parents[2]))
    assert got == expected


def test_q_e5_2_mixed_kernel_hashes_are_refused(tmp_path):
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    place_trial(job, "trial-decisions")
    other = place_trial(job, "trial-rule-error")
    edit_json(other / "agent" / "decorum" / "summary.json", lambda d: d["kernel"].update(sha256="0" * 64))
    call = make_call(out, resume=True)
    with pytest.raises(collect.Refusal, match="kernel_sha256"):
        resume_over(out, call, [{"attempt": 1, "job": "attempt-1", "started_at": "2026-12-02T10:00:00Z",
                                 "complete": False, "trials": []}])
    recorded = load(out / "results.json")
    assert [t["task"] for t in recorded["attempts"][0]["trials"]] == [TASK_A]  # nothing written after the refusal


@pytest.mark.parametrize("field, value", [("models", {"manager": "other/model"}), ("limits", {"usd_per_trial": 99}),
                                          ("rule_mode", "per_rule"), ("version", "0" * 64)])
def test_q_e5_2_other_models_limits_rule_mode_or_version_are_refused(tmp_path, field, value):
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    place_trial(job, "trial-decisions")
    other = place_trial(job, "trial-rule-error")

    def change(s):
        if field == "limits":
            s["rulebook"]["limits"].update(value)
        elif field == "models":
            s["models"].update(value)
        elif field == "version":
            s["version"]["sha256"] = value
        else:
            s.update(rule_mode=value, rule_modes={"task.verify": "describe_only"})

    edit_json(other / "agent" / "decorum" / "summary.json", change)
    with pytest.raises(collect.Refusal):
        resume_over(out, make_call(out, resume=True), [{"attempt": 1, "job": "attempt-1",
                                                        "started_at": "2026-12-02T10:00:00Z", "complete": False,
                                                        "trials": []}])


def test_q_e5_2_the_collector_writes_only_results_and_its_log(tmp_path):
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    for f in ("trial-decisions", "trial-rule-error"):
        place_trial(job, f)
    before = hashes.hash_tree(out / "jobs")
    assert resume_over(out, make_call(out, resume=True), [
        {"attempt": 1, "job": "attempt-1", "started_at": "2026-12-02T10:00:00Z", "complete": False, "trials": []}]) == 0
    assert hashes.hash_tree(out / "jobs") == before
    assert sorted(p.name for p in out.iterdir()) == ["evaluate.log", "jobs", "results.json"]
    log = (out / "evaluate.log").read_text()
    assert "scoring rules" in log and "regrade/reward.json, then verifier/reward.json" in log
    assert load(out / "results.json")["kernel_sha256"] == FIXTURE_KERNEL


def test_q_e5_2_job_config_naming_another_version_is_refused(tmp_path):
    out = tmp_path / "out"
    job = out / "jobs" / "attempt-1"
    job.mkdir(parents=True)
    place_trial(job, "trial-decisions")
    config = load(FIXTURES / "job-config.json")
    config["decorum"]["version_sha256"] = "1" * 64
    (job / "config.json").write_text(json.dumps(config))
    with pytest.raises(collect.Refusal, match="config.json names version_sha256"):
        resume_over(out, make_call(out, resume=True), [
            {"attempt": 1, "job": "attempt-1", "started_at": "2026-12-02T10:00:00Z", "complete": False, "trials": []}])


def test_q_e5_2_resume_finds_a_lost_retry_run_after_a_sandbox_run_without_result_json(tmp_path):
    """Q-E5-6 too: the recorded run is located by its folder, so a finished retry run after it is never re-run."""
    out = tmp_path / "out"
    first, retry = out / "jobs" / "attempt-1", out / "jobs" / "attempt-1-retry-1"
    retry.mkdir(parents=True)
    a = place_trial(first, "trial-decisions")
    b = place_trial(first, "trial-no-summary")
    (b / "result.json").unlink()  # the job ended without it: scored as sandbox at the time
    b_retry = place_trial(retry, "trial-decisions")
    edit_json(b_retry / "config.json", lambda c: c["task"].update(path=f"/tasks/{TASK_B}"))
    call = make_call(out, backend="faux", retry_infra=1, resume=True)
    log = collect.Log()
    runs = [collect.score_run(a, TASK_A, "forum", log), collect.score_run(b, TASK_B, "forum", log)]
    assert runs[1].infra_reason == "sandbox"
    attempts = [{"attempt": 1, "job": "attempt-1", "started_at": "2026-12-02T10:00:00Z", "complete": False,
                 "trials": [r.as_trial() for r in runs]}]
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
    for bench, tasks in (("swebenchpro", [TASK_A, TASK_B]), ("deepswe", ["x"]), ("swebenchpro", [TASK_B, TASK_A])):
        assert dataset_file.content_hash(bench, tasks) == p1.content_hash(bench, tasks)
