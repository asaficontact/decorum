"""End-to-end export contracts with synthetic completed runs; no models or cloud calls."""
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import export_outcomes as E


def write(path, value):
    E.dump(path, value)


def fixture_run(root, mode, rewards, secret):
    j = root / "jobs" / mode
    j.mkdir(parents=True)
    ids = ["instance_test-a", "instance_test-b"]
    runtime = j / ".runtime"
    runtime.mkdir()
    (runtime / "rulebook.yaml").write_text("budget: 10\n")
    write(j / "dataset.json", {"name": "Test pair", "tasks": ids, "benchmark": "swebenchpro"})
    cfg = {"agents": [{"import_path": "decorum_pier:" + {"forum": "DecorumForum", "vote": "DecorumVote", "peer-review": "DecorumPeerReview"}[mode],
                       "kwargs": {"dataset": "test-pair@hash"}}],
           "datasets": [{"task_names": ids}], "runtime_sha256": E.tree_hash(runtime), "n_concurrent_trials": 5}
    write(j / "config.json", cfg)
    write(j / "result.json", {"started_at": "2026-10-30T01:00:00+00:00", "finished_at": "2026-10-30T01:01:00+00:00", "n_total_trials": 2})
    (j / "coordinator.lock").write_text("")
    for i, task_id in enumerate(ids):
        task = j / ".tasks" / task_id
        (task / "solution").mkdir(parents=True)
        (task / "instruction.md").write_text("# Title: Example task\n\nImplement the requested fix and preserve existing behavior.\n")
        (task / "solution/gold_patch.diff").write_text("REFERENCE SOLUTION MUST NOT BE SHARED")
        (task / "task.toml").write_text('[agent]\ntimeout_sec=3000\n[verifier]\ntimeout_sec=3000\n[environment]\ndocker_image="prime/test/base:v1"\n')
        write(task / "tests/config.json", {"fail_to_pass": ["fix"], "pass_to_pass": ["regression"]})
        t = j / (task_id + "__trial")
        t.mkdir()
        write(t / "config.json", {"task": {"path": str(task)}})
        (t / "model.patch").write_text("submitted changes\n" if rewards[i] else "")
        write(t / "prime.json", {"phase": "finished", "task_sha256": E.tree_hash(task), "patch_sha256": E.sha((t / "model.patch").read_bytes()),
                                 "base_sha": "a" * 40, "jobs": {"agent": {"exit_code": 0}}})
        write(t / "result.json", {"verifier_result": {"rewards": {"reward": rewards[i]}},
                                  "started_at": "2026-10-30T01:00:00+00:00", "finished_at": "2026-10-30T01:01:00+00:00",
                                  "private_error": f"429 org-abcdefghijk proj-abcdefghijkl <ak-abcdefghijkl> {secret}"})
        write(t / "verifier/reward.json", {"reward": rewards[i]})
        write(t / "verifier/output.json", {"tests": [{"name": "fix", "status": "PASSED" if rewards[i] else "FAILED"}, {"name": "regression", "status": "PASSED"}]})
        (t / ".env").write_text("SECRET=" + secret)
        dec = t / "agent/decorum"
        dec.mkdir(parents=True)
        (dec / "forum.jsonl").write_text(json.dumps({"kind": "thread_opened", "at": "2026-10-30T01:00:00Z", "seq": 1}) + "\n")
        patch = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new"
        names = [("worker1", "worker"), ("authority", "authority")] if mode == "forum" else [("worker1", "worker"), ("aggregator", "aggregator")]
        agents = []
        for name, role in names:
            usage = {"input": 2, "output": 4, "cacheRead": 6, "cacheWrite": 0, "costUsd": .5, "llmCalls": 2, "compactions": 0}
            session = dec / "sessions" / name / "session.jsonl"
            session.parent.mkdir(parents=True)
            events = [
                {"type": "session", "timestamp": "2026-10-30T01:00:00Z", "id": name},
                {"type": "message", "timestamp": "2026-10-30T01:00:01Z", "message": {"role": "user", "content": "Objective: implement the fix."}},
                {"type": "message", "timestamp": "2026-10-30T01:00:02Z", "message": {"role": "assistant", "content": [{"type": "toolCall", "id": "call", "name": "read", "arguments": {"path": "/app/x"}}], "usage": {"input": 1, "output": 2, "cacheRead": 3, "cost": {"total": .25}}}},
                {"type": "message", "timestamp": "2026-10-30T01:00:03Z", "message": {"role": "toolResult", "toolCallId": "call", "toolName": "read", "content": [{"type": "text", "text": "source"}]}},
                {"type": "message", "timestamp": "2026-10-30T01:00:04Z", "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "Recorded reasoning"}, {"type": "text", "text": patch if role == "aggregator" else "Implemented the fix."}], "usage": {"input": 1, "output": 2, "cacheRead": 3, "cost": {"total": .25}}}},
            ]
            session.write_text("".join(json.dumps(e) + "\n" for e in events))
            agents.append({"name": name, "role": role, "model": "provider/model", "thinking": "medium", "usage": usage,
                           "session_file": str(session.relative_to(dec)), "assignment": {"instruction": "Implement the requested fix.", "summary": "I implemented it."}})
        summary = {"mode": mode, "agents": agents, "end_reason": "authority_done" if mode == "forum" else "vote_done", "duration_sec": 60,
                   "cost_usd": 1, "tokens": {"input": 4, "output": 8, "cache_read": 12, "cache_write": 0}, "llm_calls": 4, "evomas": None}
        if mode != "forum":
            summary["evomas"] = {"layers": [{"role": "worker", "reports": [{"agent": "worker1", "ok": True, "report": patch + "\n", "patch_bytes": len(patch) + 1}]}],
                                 "aggregator": {"answer_chars": len(patch), "patch_bytes": len(patch) + 1, "apply": {"applied": True}}}
        write(dec / "summary.json", summary)
    # Recovery metadata is deliberately not an extra canonical task.
    write(j / ".verifier-recovery/result.json", {"finished_at": "2026-10-30T01:01:00Z", "verifier_only": True})
    return j


@pytest.fixture
def runs(tmp_path):
    secret = "sk-" + "X" * 32
    f = fixture_run(tmp_path, "forum", [1, 0], secret)
    v = fixture_run(tmp_path, "vote", [0, 1], secret)
    return [("forum", f), ("majority voting", v)], secret


def test_export_preserves_evidence_objectives_and_matched_comparison(tmp_path, runs):
    sources, secret = runs
    original = {p: E.sha(p.read_bytes()) for _, j in sources for p in j.rglob("*") if p.is_file()}
    out = tmp_path / "share"
    result = E.create_export(sources, out, [secret], root=tmp_path)
    assert result["ok"] and result["recorded_session_files"] == 8 and result["tool_results"] == 8
    comparison = E.read(out / "comparison.json")
    assert comparison["paired_outcomes"] == [{"a": "forum", "b": "majority voting", "both_passed": 0, "a_only_passed": 1, "b_only_passed": 1, "neither_passed": 0}]
    assert all(E.sha(p.read_bytes()) == digest for p, digest in original.items())
    raw = b"\n".join(p.read_bytes() for p in out.rglob("*") if p.is_file())
    assert secret.encode() not in raw and b"org-abcdefghijk" not in raw and b"REFERENCE SOLUTION MUST NOT BE SHARED" not in raw
    omissions = E.read(out / "manifest.json")["intentional_omissions"]
    assert sum(x["source"].endswith("coordinator.lock") for x in omissions) == 2
    assert b"Recorded reasoning" in raw and b"Objective: implement the fix." in raw
    task = out / "outcomes/majority voting/tasks/instance_test-a"
    assert (task / "patches/worker1.patch").read_text().startswith("diff --git")
    assert (task / "patches/aggregator-proposed.patch").read_text().startswith("diff --git")
    assert (task / "patches/submitted.patch").read_bytes() == b""
    assert "not an experiment result" in (out / "outcomes/peer review/README.md").read_text()
    with zipfile.ZipFile(result["archive"]) as z:
        assert z.testzip() is None and "share/index.html" in z.namelist()


def test_explicit_regrade_supersedes_original_failure_without_rewriting_it(tmp_path, runs):
    sources, secret = runs
    t = sources[0][1] / "instance_test-b__trial"
    write(t / "regrade/reward.json", {"reward": 1, "classification": "recovered_verification"})
    write(t / "regrade/output.json", {"tests": [{"name": "fix", "status": "PASSED"}, {"name": "regression", "status": "PASSED"}]})
    result = E.create_export(sources, tmp_path / "share", [secret], root=tmp_path, archive=False)
    assert result["runs"]["forum"]["passed"] == 2
    outcome = E.read(tmp_path / "share/outcomes/forum/tasks/instance_test-b/outcome.json")
    assert outcome["reward"] == 1 and outcome["original_reward"] == 0 and outcome["grade_source"] == "evidence/regrade/reward.json"
    assert E.read(t / "result.json")["verifier_result"]["rewards"]["reward"] == 0


def test_active_run_and_unresolved_grade_are_refused(tmp_path, runs):
    sources, secret = runs
    result = E.read(sources[0][1] / "result.json")
    result["finished_at"] = None
    write(sources[0][1] / "result.json", result)
    with pytest.raises(ValueError, match="still active"):
        E.create_export(sources, tmp_path / "share", [secret], root=tmp_path, archive=False)


def test_manifest_detects_tampering_and_does_not_overwrite_export(tmp_path, runs):
    sources, secret = runs
    out = tmp_path / "share"
    E.create_export(sources, out, [secret], root=tmp_path, archive=False)
    with pytest.raises(ValueError, match="already exists"):
        E.create_export(sources, out, [secret], root=tmp_path, archive=False)
    (out / "outcomes/forum/tasks/instance_test-a/patches/submitted.patch").write_text("tampered")
    with pytest.raises(ValueError, match="integrity"):
        E.verify_export(out)


def test_missing_trajectory_is_not_silently_omitted(tmp_path, runs):
    sources, secret = runs
    file = next(sources[0][1].glob("instance_*/agent/decorum/sessions/authority/*.jsonl"))
    file.unlink()
    with pytest.raises(ValueError, match="Missing session"):
        E.create_export(sources, tmp_path / "share", [secret], root=tmp_path, archive=False)


def test_redactor_preserves_benchmark_test_passwords_and_json_types(tmp_path):
    secret = "sk-" + "Z" * 32
    r = E.Redactor([secret], root=tmp_path)
    data = r.obj({"password": "test-password", "error": f"429 org-abcdefghijkl {secret}", "n": 4, "ok": True})
    assert data["password"] == "test-password" and data["n"] == 4 and data["ok"] is True
    assert secret not in data["error"] and "org-abcdefghijkl" not in data["error"]


def test_unresolved_grade_and_pass_without_required_evidence_are_refused(tmp_path, runs):
    sources, secret = runs
    t = sources[0][1] / "instance_test-a__trial"
    (t / "verifier/reward.json").unlink()
    write(t / "result.json", {"exception_info": {"exception_message": "Verifier could not run"}})
    with pytest.raises(ValueError, match="Unresolved grade"):
        E.create_export(sources, tmp_path / "unresolved", [secret], root=tmp_path, archive=False)
    write(t / "verifier/reward.json", {"reward": 1})
    write(t / "verifier/output.json", {"tests": []})
    with pytest.raises(ValueError, match="Pass lacks required evidence"):
        E.create_export(sources, tmp_path / "falsepass", [secret], root=tmp_path, archive=False)


def test_secret_in_patch_is_not_silently_removed(tmp_path, runs):
    sources, secret = runs
    patch = sources[0][1] / "instance_test-a__trial/model.patch"
    patch.write_text(secret)
    with pytest.raises(ValueError, match="refusing to silently alter"):
        E.create_export(sources, tmp_path / "unsafe", [secret], root=tmp_path, archive=False)
    assert patch.read_text() == secret


def test_timeline_content_is_checked_against_raw_evidence(tmp_path, runs):
    sources, secret = runs
    out = tmp_path / "share"
    E.create_export(sources, out, [secret], root=tmp_path, archive=False)
    target = out / "outcomes/forum/tasks/instance_test-a/trajectories/timeline.jsonl"
    lines = [json.loads(line) for line in target.read_text().splitlines()]
    message = next(x for x in lines if x["record"].get("message", {}).get("role") == "user")
    message["record"]["message"]["content"] = "Fabricated objective"
    target.write_text("".join(json.dumps(x) + "\n" for x in lines))
    manifest = E.read(out / "manifest.json")
    entry = next(x for x in manifest["files"] if x["path"] == target.relative_to(out).as_posix())
    entry.update(sha256=E.sha(target.read_bytes()), bytes=target.stat().st_size)
    write(out / "manifest.json", manifest)
    with pytest.raises(ValueError, match="Normalized trajectory differs"):
        E.verify_export(out)


def test_three_topologies_keep_diagnostic_outside_scored_results(tmp_path, runs):
    sources, secret = runs
    peer = fixture_run(tmp_path, "peer-review", [0, 1], secret)
    original = peer / "instance_test-a__trial"
    diagnostic = peer / ".attempts/instance_test-a__diagnostic"
    shutil.copytree(original, diagnostic)
    cfg = E.read(diagnostic / "config.json")
    cfg.update(diagnostic_only=True, score_policy="Original first attempt is scored")
    write(diagnostic / "config.json", cfg)
    write(diagnostic / "result.json", {"verifier_result": {"rewards": {"reward": 1}}})
    write(peer / "instance_test-a__diagnostic/result.json", {"coordination_only": True})
    log = original / "verifier/collection.txt"
    log.write_text("ImportError: missing required implementation\n")
    write(peer / "failure-classifications.json", {"classifications": {original.name: {
        "classification": "solution_setup_failure", "reason": "Missing required implementation",
        "source": str(log.relative_to(peer)), "source_sha256": E.sha(log.read_bytes()), "required_checks_blocked": 1}}})
    out = tmp_path / "share"
    result = E.create_export([*sources, ("peer review", peer)], out, [secret], root=tmp_path)
    assert result["recorded_session_files"] == 12
    assert result["excluded_diagnostic_session_files"] == 2
    assert result["archive"].endswith("-forum-majority-voting-peer-review.zip")
    comparison = E.read(out / "comparison.json")
    assert len(comparison["paired_outcomes"]) == 3
    group = out / "outcomes/peer review"
    run = E.read(group / "run.json")
    assert run["passed"] == 1 and run["model_cost_usd"] == 2
    assert run["excluded_diagnostic_model_cost_usd"] == 1
    assert run["excluded_diagnostic_attempts"][0]["scored"] is False
    outcome = E.read(group / "tasks/instance_test-a/outcome.json")
    assert outcome["reward"] == 0 and outcome["failure_category"] == "solution_setup_failure"
    assert (group / "run_artifacts/coordination-only/instance_test-a__diagnostic/result.json").exists()
    assert "placeholder only" not in (out / "README.md").read_text()
    assert "Excluded diagnostics: 1" in (out / "README.md").read_text()
    assert "peer review — matched task results" in (out / "index.html").read_text()
