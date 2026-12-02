"""Q-E5-1 (= phase 1 Q-M6-5): evaluate.sh on the faux backend, then each flag in turn (E-15, E-15a; EA-39, EA-53).

A two-task dataset (`fixture-2`), two attempts, and the contract's rewards file, which holds every entry kind: under
the hash of `v900-fixture` (1, an activation override, "rule_error", "infra_error_once") and under "*" (0,
"infra_error", a cost, 1), reached through `v000-base`. Faux calls run in-process so every write of results.json
is checked against the schema; the kernel-hash and launcher cases run evaluate.sh in a stub tree.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import jsonschema
import pytest
from e5_support import (FIXTURE_2, REWARDS, TASK_A, TASK_B, V900_SHA, clean_env, copy_version, evaluate_sh, load,
                        stub_calls, stub_env, stub_tree, validate_results, write_lock)

from conftest import EVOLVER, FIXTURES, REPO_ROOT

import collect
from loop import hashes

# A faux call records collect.FAUX_DEFAULTS (the contract fixtures' models), not the launcher's Luna/low.
DEFAULT_MODELS = {"manager": "moonshotai/kimi-k3", "member": "moonshotai/kimi-k2.7-code"}
DEFAULT_THINKING = {"manager": "max", "member": "high"}


class Faux:
    """In-process faux calls; every results.json write is captured and validated."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.snapshots: list[dict] = []
        real = collect.write_json_atomic

        def capture(path, data, tmp_dir=None):
            real(path, data, tmp_dir)
            if path.name == "results.json":
                snap = load(path)
                validate_results(snap)
                self.snapshots.append(snap)

        monkeypatch.setattr(collect, "write_json_atomic", capture)
        monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(REWARDS))
        for k in ("TASK_IDS", "DRY_RUN", "AUTHORITY_MODEL", "WORKER_MODEL"):
            monkeypatch.delenv(k, raising=False)

    def __call__(self, version: Path, *flags: object, dataset: Path = FIXTURE_2, out: str = "out") -> int:
        args = [str(version), str(dataset), "--backend", "faux", *map(str, flags)]
        if "--out" not in args:
            args += ["--out", str(self.tmp / out)]
        return collect.evaluate(args)

    def results(self, out: str = "out") -> dict:
        return load(self.tmp / out / "results.json")


@pytest.fixture
def faux(monkeypatch, tmp_path) -> Faux:
    return Faux(monkeypatch, tmp_path)


def trials(r: dict) -> list[tuple[int, str, str, int]]:
    return [(a["attempt"], t["task"], t["outcome"], t["infra_retries"]) for a in r["attempts"] for t in a["trials"]]


# ------------------------------------------------------------------------------------------- the base case


def test_q_e5_1_two_tasks_two_attempts_every_entry_kind(faux, tmp_path):
    v900 = copy_version(tmp_path)
    assert faux(v900, "--attempts", "2", "--retry-infra", "1") == 0
    r = faux.results()
    assert [s["complete"] for s in faux.snapshots] == [False] * (len(faux.snapshots) - 1) + [True]
    assert trials(r) == [(1, TASK_A, "passed", 0), (1, TASK_B, "invalid", 0),
                         (2, TASK_A, "passed", 0), (2, TASK_B, "passed", 1)]  # infra_error_once retried once
    assert r["summary"]["pass_rate_per_attempt"] == [0.5, 1.0]  # the rule error counts as a fail
    assert (r["version"], r["version_sha256"], r["backend"], r["concurrency"]) == ("v900-fixture", V900_SHA, "faux", 1)
    assert r["kernel_sha256"] == hashes.hash_kernel(EVOLVER.parent)
    assert (r["models"], r["thinking"], r["unlocked"]) == (DEFAULT_MODELS, DEFAULT_THINKING, False)
    assert r["rule_mode"] == "enforce" and r["rule_modes"] == {}
    jobs = sorted(p.name for p in (tmp_path / "out" / "jobs").iterdir())
    assert jobs == ["attempt-1", "attempt-2", "attempt-2-retry-1"]
    for a in r["attempts"]:
        for t in a["trials"]:
            trial = Path(t["trial_dir"])
            assert trial.is_dir() and trial.parents[3] == tmp_path / "out" / "jobs"
            assert t["grade_source"] == "faux" and t["cost_usd"] == 0
            assert load(trial.parents[1] / "config.json")["task"]["path"].endswith("/" + t["task"])
            assert load(trial.parents[1] / "result.json")["task_name"] == t["task"]
            s = load(trial / "summary.json")
            assert s["version"]["sha256"] == V900_SHA and s["kernel"]["sha256"] == r["kernel_sha256"]
    override = Path(r["attempts"][1]["trials"][0]["trial_dir"]) / "summary.json"
    assert load(override)["rules"]["task.verify"]["by_hook"]["task.close"]["refuse"] == 2
    config = load(tmp_path / "out" / "jobs" / "attempt-1" / "config.json")
    jsonschema.Draft202012Validator(json.loads(_job_config_schema())).validate(config)
    scores = load(v900 / "manifest.json")["scores"]
    assert scores == [{"dataset": r["dataset"], "mode": "forum", "rule_mode": "enforce", "rule_modes": {},
                       "attempts": 2, "pass_rates": [0.5, 1.0], "mean": 0.75, "cost_usd": 0,
                       "results_path": str(tmp_path / "out" / "results.json")}]


def _job_config_schema() -> str:
    text = (FIXTURES.parent / "layouts.md").read_text()
    start = text.index("```json job-config-schema") + len("```json job-config-schema")
    return text[start:text.index("```", start)]


def test_q_e5_1_the_star_entries_infra_error_and_cost(faux, tmp_path):
    base = copy_version(tmp_path, "v000-base")
    assert faux(base, "--attempts", "2", "--retry-infra", "1", "--no-manifest-write") == 0
    r = faux.results()
    assert trials(r) == [(1, TASK_A, "failed", 0), (1, TASK_B, "failed", 0),
                         (2, TASK_B, "passed", 0), (2, TASK_A, "infra_error", 1)]
    infra = r["attempts"][1]["trials"][1]
    assert (infra["infra_reason"], infra["reward"], infra["grade_source"]) == ("no_summary", None, None)
    assert r["summary"]["cost_usd"] == 0.5 and r["summary"]["infra_flagged_attempts"] == [2]
    assert load(base / "manifest.json")["scores"] == []


# ------------------------------------------------------------------------------------------- each flag


def test_q_e5_1_abort_after_invalid_0_stops_at_the_first(faux, tmp_path):
    assert faux(copy_version(tmp_path), "--attempts", "2", "--abort-after-invalid", "0") == 3
    r = faux.results()
    assert (r["complete"], r["stopped"]) == (False, "too_many_invalid")
    assert trials(r) == [(1, TASK_A, "passed", 0), (1, TASK_B, "invalid", 0)]


def test_q_e5_1_max_cost_stops_and_resume_runs_only_the_missing_trials(faux, tmp_path):
    base = copy_version(tmp_path, "v000-base")
    assert faux(base, "--attempts", "2", "--max-cost-usd", "0.5") == 3
    r = faux.results()
    assert (r["complete"], r["stopped"], r["summary"]["cost_usd"]) == (False, "max_cost", 0.5)
    assert [a["attempt"] for a in r["attempts"]] == [1]
    first = sorted(p.name for p in (tmp_path / "out" / "jobs" / "attempt-1").iterdir())
    assert faux(base, "--attempts", "2", "--resume", "--out", tmp_path / "out") == 0
    r = faux.results()
    assert (r["complete"], r["stopped"]) == (True, None)
    assert sorted(p.name for p in (tmp_path / "out" / "jobs").iterdir()) == ["attempt-1", "attempt-2"]
    assert sorted(p.name for p in (tmp_path / "out" / "jobs" / "attempt-1").iterdir()) == first
    assert len(load(base / "manifest.json")["scores"]) == 1
    n = len(faux.snapshots)
    assert faux(base, "--attempts", "2", "--resume", "--out", tmp_path / "out") == 0  # complete: nothing runs
    assert len(faux.snapshots) == n and len(load(base / "manifest.json")["scores"]) == 1


def test_q_e5_1_max_cost_0_launches_nothing(faux, tmp_path):
    assert faux(copy_version(tmp_path), "--max-cost-usd", "0") == 3
    r = faux.results()
    assert (r["stopped"], r["attempts"], r["complete"]) == ("max_cost", [], False)
    assert len(faux.snapshots) == 1 and not (tmp_path / "out" / "jobs").exists()


def test_q_e5_1_tasks_restrict_are_recorded_and_write_no_score(faux, tmp_path):
    v900 = copy_version(tmp_path)
    task_file = tmp_path / "tasks.txt"
    task_file.write_text(f"# one task, twice\n\n{TASK_B}\n{TASK_B}\n")
    assert faux(v900, "--tasks", f"@{task_file}", "--retry-infra", "1") == 0
    r = faux.results()
    assert r["tasks_requested"] == [TASK_B] and trials(r) == [(1, TASK_B, "invalid", 0)]
    assert r["summary"]["infra_flagged_attempts"] == [] and load(v900 / "manifest.json")["scores"] == []
    assert faux(v900, "--tasks", f"{TASK_A},{TASK_A}", out="out2") == 0
    assert faux.results("out2")["tasks_requested"] == [TASK_A]


def test_q_e5_1_concurrency_is_recorded(faux, tmp_path):
    assert faux(copy_version(tmp_path), "--concurrency", "3", "--no-manifest-write") == 0
    assert faux.results()["concurrency"] == 3
    assert load(tmp_path / "out" / "jobs" / "attempt-1" / "config.json")["decorum"]["concurrency"] == 3


def test_q_e5_1_out_writes_only_there(faux, tmp_path):
    v900 = copy_version(tmp_path)
    before = (hashes.hash_tree(v900), sorted(p.name for p in (EVOLVER / "results").iterdir()))
    assert faux(v900, "--no-manifest-write", out="elsewhere/out") == 0
    assert (hashes.hash_tree(v900), sorted(p.name for p in (EVOLVER / "results").iterdir())) == before
    assert sorted(p.name for p in (tmp_path / "elsewhere" / "out").iterdir()) == ["evaluate.log", "jobs",
                                                                                  "results.json"]


@pytest.mark.parametrize("entries, rule_mode, keys", [
    (["task.verify=describe_only", "task.close=describe_only"], "per_rule", ["task.verify", "task.close"]),
    (["all=enforce", "task.verify=describe_only"], "per_rule", ["task.verify"]),
    (["all=describe_only"], "describe_only", None),
    (["all=describe_only", "task.close=describe_only"], "describe_only", None),
])
def test_q_e5_1_rule_modes_are_accepted_and_recorded_as_a_map(faux, tmp_path, entries, rule_mode, keys):
    v900 = copy_version(tmp_path)
    flags = [x for e in entries for x in ("--rule-mode", e)]
    assert faux(v900, *flags, "--no-manifest-write") == 0
    r = faux.results()
    every_rule = sorted(p.name[:-3] for p in (v900 / "rules").glob("*.ts") if not p.name.endswith(".test.ts"))
    want = {k: "describe_only" for k in (keys or every_rule)}
    assert (r["rule_mode"], r["rule_modes"]) == (rule_mode, want)
    summary = load(Path(r["attempts"][0]["trials"][0]["trial_dir"]) / "summary.json")
    assert (summary["rule_mode"], summary["rule_modes"]) == (rule_mode, want)


@pytest.mark.parametrize("flags", [
    ["--rule-mode", "no.such_rule=describe_only"], ["--rule-mode", "all=enforce", "--rule-mode", "all=describe_only"],
    ["--rule-mode", "all=silent"], ["--rule-mode", "enforce"], ["--rule-mode", "task.verify=enforce"],
    ["--mode", "single", "--rule-mode", "task.verify=describe_only"],
])
def test_q_e5_1_bad_rule_modes_exit_2_before_anything(faux, tmp_path, flags):
    assert faux(copy_version(tmp_path), *flags) == 2
    assert not (tmp_path / "out").exists()


def test_q_e5_1_single_mode_writes_a_comparison_summary(faux, tmp_path, monkeypatch):
    monkeypatch.delenv("DECORUM_FAUX_REWARDS")
    assert faux(copy_version(tmp_path), "--mode", "single", "--no-manifest-write") == 0
    r = faux.results()
    assert r["models"]["member"] is None and r["thinking"]["member"] is None
    trace = load(EVOLVER.parent / "kernel" / "test" / "trace.schema.json")
    validator = jsonschema.Draft202012Validator({"$defs": trace["$defs"],
                                                 "$ref": "#/$defs/comparison_summary_validity"})
    for t in r["attempts"][0]["trials"]:
        s = load(Path(t["trial_dir"]) / "summary.json")
        validator.validate(s)
        assert "schema_version" not in s and "rule_errors" not in s and s["models"]["worker"] is None
        assert (t["outcome"], t["rule_errors"]) == ("passed", 0)


@pytest.mark.parametrize("source", ["fixture", "kernel"])
def test_lead_mode_is_scored_as_a_comparison_mode(faux, tmp_path, monkeypatch, source):
    """`--mode lead` (docs/PRDs/evolver-prompt/PLAN.md 4.2): accepted and recorded; TR-7 validity, no rule loaded
    (`rule_errors` 0), the manager model for the lead and the member model for its subagents (both recorded); the
    fixture trial or, when node can run the kernel, its faux lead trial (`--faux smoke --mode lead`)."""
    monkeypatch.delenv("DECORUM_FAUX_REWARDS")
    if source == "kernel" and collect.kernel_trial_unavailable() is not None:
        source = "fixture"  # this host's node cannot run the kernel: the fixture path is the one there is
    monkeypatch.setenv(collect.FAUX_TRIAL_ENV, source)
    assert faux(copy_version(tmp_path, "v000-base"), "--mode", "lead", "--no-manifest-write") == 0
    r = faux.results()
    assert r["mode"] == "lead" and r["rule_mode"] == "enforce" and r["rule_modes"] == {}
    assert r["models"] == DEFAULT_MODELS and r["thinking"] == DEFAULT_THINKING  # member: the subagents' model
    for t in r["attempts"][0]["trials"]:
        assert (t["outcome"], t["validity"], t["rule_errors"]) == ("passed", "valid", 0)
        s = load(Path(t["trial_dir"]) / "summary.json")
        assert s["mode"] == "lead" and s["valid"] is True


@pytest.mark.parametrize("flags", [["--rule-mode", "task.verify=describe_only"], ["--rule-mode", "all=describe_only"]])
def test_lead_mode_accepts_only_all_enforce(faux, tmp_path, flags):
    assert faux(copy_version(tmp_path), "--mode", "lead", *flags) == 2
    assert not (tmp_path / "out").exists()


def test_rule_error_entries_on_lead_mode_exit_2(faux, tmp_path):
    assert faux(copy_version(tmp_path), "--mode", "lead") == 2  # the v900 entries hold "rule_error" and an override


def test_the_leads_session_is_relabelled_with_the_manager_model(tmp_path):
    """The faux lead's sessions: `sessions/lead/` answers with the manager model, `sessions/sub-N/` with the member
    model (as the forum's manager and members)."""
    decorum = tmp_path / "decorum"
    shutil.copytree(Path(__file__).resolve().parent / "fixtures" / "trial-lead" / "agent" / "decorum", decorum)
    call = type("Call", (), {"models": {"manager": "p/lead-model", "member": "p/sub-model"}})()
    collect.relabel_sessions(decorum, call)
    from loop.backend import trial_models
    lead = {f"{m}" for m in trial_models_of(decorum / "sessions" / "lead")}
    subs = {f"{m}" for d in ("sub-1", "sub-2", "sub-3") for m in trial_models_of(decorum / "sessions" / d)}
    assert lead == {"p/lead-model"} and subs == {"p/sub-model"}
    assert trial_models(decorum) == {"p/lead-model", "p/sub-model"}


def trial_models_of(folder: Path) -> set[str]:
    out = set()
    for f in folder.glob("*.jsonl"):
        for line in f.read_text().splitlines():
            m = json.loads(line).get("message") or {}
            if m.get("role") == "assistant":
                out.add(f"{m.get('provider')}/{m.get('model')}")
    return out


def test_a_bare_version_name_falls_back_to_the_clones_versions(tmp_path, monkeypatch):
    """`evaluate.sh v001-lead-base ...`: a bare name not under decorum/versions is looked up in this clone's own
    `versions/` (the lead base, PLAN.md 4.4)."""
    monkeypatch.setattr(collect, "EVOLVER", tmp_path / "clone")
    copy = copy_version(tmp_path / "clone", "v000-base")
    lead = copy.with_name("v001-lead-base")
    copy.rename(lead)
    manifest = load(lead / "manifest.json")
    manifest["name"] = "v001-lead-base"
    (lead / "manifest.json").write_text(json.dumps(manifest))
    folder, name, _ = collect.resolve_version("v001-lead-base")
    assert folder == lead.resolve() and name == "v001-lead-base"
    assert "lead" in collect.MODES and "lead" in collect.USAGE


def test_a_bare_version_name_in_both_folders_is_refused(tmp_path, monkeypatch):
    """A name present in this clone's `versions/` and in `decorum/versions/` is refused (review finding 3): a rules
    version must never stand in for a prompt version silently."""
    monkeypatch.setattr(collect, "EVOLVER", tmp_path / "clone")
    monkeypatch.setattr(collect, "TREE", tmp_path / "tree")
    for root in (tmp_path / "clone" / "versions", tmp_path / "tree" / "decorum" / "versions"):
        (root / "v002-twin").mkdir(parents=True)
    with pytest.raises(collect.UsageError, match="exists both"):
        collect.resolve_version("v002-twin")


def test_q_e5_1_faux_summaries_validate_against_trace_schema_2(faux, tmp_path, monkeypatch):
    """Activation overrides that create a rule and a hook keep the summary inside the TR-5 schema."""
    rewards = tmp_path / "rewards.json"
    rewards.write_text(json.dumps({"*": {TASK_A: [{"reward": 1, "cost_usd": 0.25, "activation": [
        {"rule": "new.rule", "hook": "thread.close", "effect": "notify", "count": 3},
        {"rule": "task.verify", "hook": "plan.amend", "effect": "defer", "count": 1}]}], TASK_B: ["rule_error"]}}))
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(rewards))
    assert faux(copy_version(tmp_path, "v000-base"), "--no-manifest-write") == 0
    trace = load(EVOLVER.parent / "kernel" / "test" / "trace.schema.json")
    validator = jsonschema.Draft202012Validator({"$defs": trace["$defs"], "$ref": "#/$defs/summary"})
    r = faux.results()
    for t in r["attempts"][0]["trials"]:
        validator.validate(load(Path(t["trial_dir"]) / "summary.json"))
    s = load(Path(r["attempts"][0]["trials"][0]["trial_dir"]) / "summary.json")
    assert s["rules"]["new.rule"]["by_hook"]["thread.close"] == {"evaluations": 3, "allow": 0, "refuse": 0,
                                                                  "defer": 0, "notify": 3, "route": 0, "errors": 0}
    assert s["rules"]["task.verify"]["by_hook"]["plan.amend"]["defer"] == 1 and s["cost_usd"] == 0.25


def test_q_e5_1_rule_error_on_a_comparison_mode_exits_2(faux, tmp_path):
    assert faux(copy_version(tmp_path), "--mode", "vote") == 2  # the v900 entries hold "rule_error" and an override


def test_q_e5_1_dry_run_prints_the_launches_and_writes_nothing(tmp_path):
    v900 = copy_version(tmp_path)
    out = tmp_path / "out"
    p = evaluate_sh(EVOLVER / "evaluate.sh", v900, FIXTURE_2, "--backend", "faux", "--attempts", "2", "--dry-run",
                    "--out", out, env=clean_env(DECORUM_FAUX_REWARDS=str(REWARDS)))
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == [f"launch: faux attempt=1 tasks={TASK_A},{TASK_B}",
                                     f"launch: faux attempt=2 tasks={TASK_A},{TASK_B}"]
    assert not out.exists() and load(v900 / "manifest.json")["scores"] == []


@pytest.mark.parametrize("form", ["name", "old-form file"])
def test_q_e5_1_dataset_is_a_new_form_file_path(faux, tmp_path, form):
    """A dataset name is not a file; an old-form file (no schema_version) is refused (layouts.md 6.4).

    The old-form file is built here: the repository's own dataset files were upgraded to the new form by phase 1
    (W3.9, request R-E-4), so none of them can stand in for an old-form file any more."""
    if form == "name":
        dataset = Path("fixture-2")
    else:
        dataset = tmp_path / "old-form.json"
        dataset.write_text(json.dumps({"name": "old form", "benchmark": "swebenchpro", "tasks": [TASK_A, TASK_B]}))
    assert faux(copy_version(tmp_path), dataset=dataset) == 2


@pytest.mark.parametrize("argv", [
    ["--out=x"], ["--frobnicate"], ["--attempts"], ["--attempts", "2", "--attempts", "2"], ["--attempts", "0"],
    ["--resume"], ["--max-cost-usd", "-1"], ["--backend", "docker"], ["--tasks", "no-such-task"], ["--tasks", ""],
])
def test_q_e5_1_usage_errors_exit_2(faux, tmp_path, argv):
    v900 = copy_version(tmp_path)
    assert collect.evaluate([str(v900), str(FIXTURE_2), "--backend", "faux", *argv]) == 2


def test_q_e5_1_an_existing_results_json_needs_resume(faux, tmp_path):
    v900 = copy_version(tmp_path)
    assert faux(v900, "--no-manifest-write") == 0
    assert faux(v900, "--no-manifest-write") == 2


def test_q_e5_1_resume_must_name_the_same_call(faux, tmp_path):
    v900 = copy_version(tmp_path)
    assert faux(v900, "--attempts", "2", "--max-cost-usd", "0", "--no-manifest-write") == 3
    assert faux(v900, "--mode", "single", "--resume", "--out", tmp_path / "out") == 2
    assert faux(copy_version(tmp_path, "v000-base"), "--resume", "--out", tmp_path / "out") == 2
    assert faux(v900, "--tasks", TASK_A, "--resume", "--out", tmp_path / "out") == 2


@pytest.mark.parametrize("content", ['{"zz": {}}', '{"*": {"t": [2]}}', '{"*": {"t": [{"reward": 1, "x": 0}]}}',
                                     '{"*": {"t": [{"reward": 1, "activation": [{"rule": "a"}]}]}}', "not json"])
def test_q_e5_1_a_bad_rewards_file_exits_2(faux, tmp_path, monkeypatch, content):
    f = tmp_path / "rewards.json"
    f.write_text(content)
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(f))
    assert faux(copy_version(tmp_path)) == 2


# ------------------------------------------------------------------------------------------- kernel lock (EA-39)


def test_q_e5_1_without_kernel_lock_a_real_backend_needs_allow_unlocked(tmp_path):
    tree = stub_tree(tmp_path)
    v900 = copy_version(tmp_path)
    evaluate = tree / "decorum" / "evolver_prompt" / "evaluate.sh"
    common = [v900, FIXTURE_2, "--backend", "local", "--no-manifest-write"]
    p = evaluate_sh(evaluate, *common, "--dry-run", env=stub_env(tmp_path))
    assert p.returncode == 2 and "--allow-unlocked" in p.stderr and not stub_calls(tmp_path)
    p = evaluate_sh(evaluate, *common, "--dry-run", "--allow-unlocked", env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    out = tmp_path / "out"
    p = evaluate_sh(evaluate, *common, "--allow-unlocked", "--out", out, env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    r = load(out / "results.json")
    validate_results(r)
    assert (r["unlocked"], r["backend"], r["concurrency"], r["complete"]) == (True, "local", 2, True)
    assert trials(r) == [(1, TASK_A, "passed", 0), (1, TASK_B, "passed", 0)]


def test_q_e5_1_a_kernel_hash_that_differs_from_the_lock_exits_2(tmp_path):
    tree = stub_tree(tmp_path)
    write_lock(tree, kernel_sha256="0" * 64)
    evaluate = tree / "decorum" / "evolver_prompt" / "evaluate.sh"
    v900 = copy_version(tmp_path)
    for flags in (["--dry-run"], ["--dry-run", "--allow-unlocked"], ["--out", tmp_path / "out"]):
        p = evaluate_sh(evaluate, v900, FIXTURE_2, "--backend", "prime", *flags, env=stub_env(tmp_path))
        assert p.returncode == 2 and "refused" in p.stderr
    assert not stub_calls(tmp_path) and not (tmp_path / "out").exists()
    write_lock(tree)
    p = evaluate_sh(evaluate, v900, FIXTURE_2, "--backend", "prime", "--no-manifest-write", "--out", tmp_path / "out",
                    env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    assert load(tmp_path / "out" / "results.json")["unlocked"] is False


def test_q_e5_1_faux_needs_no_lock_and_reads_none(tmp_path):
    tree = stub_tree(tmp_path)
    write_lock(tree, kernel_sha256="0" * 64)
    out = tmp_path / "out"
    p = evaluate_sh(tree / "decorum" / "evolver_prompt" / "evaluate.sh", copy_version(tmp_path), FIXTURE_2, "--backend",
                    "faux", "--no-manifest-write", "--out", out)
    assert p.returncode == 0, p.stderr
    assert load(out / "results.json")["kernel_sha256"] == hashes.hash_kernel(tree / "decorum")
