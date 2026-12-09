"""Q-E5-1 (= phase 1 Q-M6-5): evaluate.sh on the faux backend, then each flag in turn (E-15, E-15a; EA-39, EA-53).

A two-task dataset (`fixture-2`), two attempts, and a rewards file that holds every entry kind
(`e5_support.REWARDS_DATA`): under the hash of the fixture version `v900-fixture`, a child of the Silo base with one
rule (1, an activation override, "rule_error", "infra_error_once"), and under "*" (0, "infra_error", a cost, 1),
reached through the base `v000-silo-base`. A faux trial is a copy of the fixture team run
`fixtures/trial-silo`. Faux calls run in-process so every write of results.json is checked against the schema; the
kernel-hash and launcher cases run evaluate.sh in a stub tree.
"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from e2_helpers import BASE_VERSION, RULE, silo_version
from e5_support import (BASE_SHA, FIXTURE_2, MODELS, REWARDS, TASK_A, TASK_B, THINKING, V900, V900_SHA, clean_env,
                        copy_version, evaluate_sh, load, other_errors, stub_calls, stub_env, stub_tree,
                        validate_results, write_lock)

from conftest import EVOLVER, FIXTURES

import collect
from loop import behaviour, hashes

# A faux call records collect.FAUX_DEFAULTS, the models of the fixture trial it copies.
DEFAULT_MODELS = MODELS
DEFAULT_THINKING = THINKING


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
        for k in ("TASK_IDS", "DRY_RUN", "AUTHORITY_MODEL", "WORKER_MODEL", "AUTHORITY_THINKING", "WORKER_THINKING"):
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
    assert (r["version"], r["version_sha256"], r["backend"], r["concurrency"]) == (V900, V900_SHA, "faux", 1)
    assert r["version_sha256"] == hashes.hash_version(v900) and r["mode"] == "silo"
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
            s = load(trial / "summary.json")  # the fixture team run, under the call's version and models
            assert s["version"] == {"name": V900, "sha256": V900_SHA} and (s["mode"], s["rule_mode"]) == ("silo", "enforce")
            assert s["models"] == {"authority": "scripted/scripted", "worker": "scripted/scripted",
                                   "authority_thinking": "on", "worker_thinking": "on"}
            assert s["task"]["id"] == t["task"] and s["team"]["success"] is (t["reward"] == 1)
            assert s["rule_errors"] == t["rule_errors"] == (1 if t["outcome"] == "invalid" else 0)
            assert sorted(p.name for p in trial.iterdir()) == ["kernel_exit.json", "rule_log.jsonl", "sessions",
                                                               "summary.json", "transcript.jsonl"]
    plain, override = (Path(a["trials"][0]["trial_dir"]) for a in r["attempts"])  # TASK_A: 1, then the override
    blocks = {"metric": "rule_blocks", "rule": RULE, "min_count": 1}
    assert behaviour.count(plain, blocks) == 0
    assert load(plain / "summary.json")["team"]["blocks"] == {"total": 0, "by_rule": {}, "by_pair": {}}
    assert behaviour.count(override, blocks) == 2
    assert load(override / "summary.json")["team"]["blocks"] == {"total": 2, "by_rule": {RULE: 2}, "by_pair": {}}
    config = load(tmp_path / "out" / "jobs" / "attempt-1" / "config.json")
    # the job record has the contract's shape, with this arm's mode and thinking setting (as results.json)
    assert other_errors(jsonschema.Draft202012Validator(json.loads(_job_config_schema())), config) == []
    assert (config["decorum"]["mode"], config["decorum"]["version_sha256"]) == ("silo", V900_SHA)
    scores = load(v900 / "manifest.json")["scores"]
    assert scores == [{"dataset": r["dataset"], "mode": "silo", "rule_mode": "enforce", "rule_modes": {},
                       "attempts": 2, "pass_rates": [0.5, 1.0], "mean": 0.75, "cost_usd": 0,
                       "results_path": str(tmp_path / "out" / "results.json")}]


def _job_config_schema() -> str:
    text = (FIXTURES.parent / "layouts.md").read_text()
    start = text.index("```json job-config-schema") + len("```json job-config-schema")
    return text[start:text.index("```", start)]


def test_q_e5_1_the_star_entries_infra_error_and_cost(faux, tmp_path):
    base = copy_version(tmp_path, BASE_VERSION)
    assert faux(base, "--attempts", "2", "--retry-infra", "1", "--no-manifest-write") == 0
    r = faux.results()
    assert (r["version"], r["version_sha256"]) == (BASE_VERSION, BASE_SHA)  # not the fixture version: the "*" entries
    assert trials(r) == [(1, TASK_A, "failed", 0), (1, TASK_B, "failed", 0),
                         (2, TASK_B, "passed", 0), (2, TASK_A, "infra_error", 1)]
    infra = r["attempts"][1]["trials"][1]
    assert (infra["infra_reason"], infra["reward"], infra["grade_source"]) == ("no_summary", None, None)
    assert r["summary"]["cost_usd"] == 0.5 and r["summary"]["infra_flagged_attempts"] == [2]
    costly = r["attempts"][0]["trials"][1]  # the entry's cost is the trial's, in its summary and its launcher record
    assert costly["cost_usd"] == 0.5 and load(Path(costly["trial_dir"]) / "summary.json")["cost_usd"] == 0.5
    assert load(Path(costly["trial_dir"]).parents[1] / "result.json")["agent_result"] == {"cost_usd": 0.5}
    lost = Path(infra["trial_dir"])  # an infra entry: the team run left no summary and no reward
    assert not (lost / "summary.json").exists() and not (lost.parents[1] / "verifier" / "reward.json").exists()
    assert load(base / "manifest.json")["scores"] == []


# ------------------------------------------------------------------------------------------- each flag


def test_q_e5_1_abort_after_invalid_0_stops_at_the_first(faux, tmp_path):
    assert faux(copy_version(tmp_path), "--attempts", "2", "--abort-after-invalid", "0") == 3
    r = faux.results()
    assert (r["complete"], r["stopped"]) == (False, "too_many_invalid")
    assert trials(r) == [(1, TASK_A, "passed", 0), (1, TASK_B, "invalid", 0)]


def test_q_e5_1_max_cost_stops_and_resume_runs_only_the_missing_trials(faux, tmp_path):
    base = copy_version(tmp_path, BASE_VERSION)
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


@pytest.mark.parametrize("entries, rule_mode, rule_modes", [
    ([], "enforce", {}),
    (["all=enforce"], "enforce", {}),
    (["all=describe_only"], "describe_only", {RULE: "describe_only", "read_before_post": "describe_only"}),
])
def test_q_e5_1_rule_modes_are_accepted_and_recorded_as_a_map(faux, tmp_path, entries, rule_mode, rule_modes):
    """A rulebook is switched as a whole: `all=enforce` (the default) or `all=describe_only`, under which every rule
    of `rulebook.py` is recorded as shown and not enforced."""
    version = silo_version(tmp_path / "versions", "v901-two-rules", rules=(RULE, "read_before_post"))
    flags = [x for e in entries for x in ("--rule-mode", e)]
    assert faux(version, *flags, "--no-manifest-write") == 0
    r = faux.results()
    assert (r["rule_mode"], r["rule_modes"]) == (rule_mode, rule_modes)
    summary = load(Path(r["attempts"][0]["trials"][0]["trial_dir"]) / "summary.json")
    assert summary["rule_mode"] == rule_mode
    record = load(tmp_path / "out" / "jobs" / "attempt-1" / "config.json")["decorum"]
    assert (record["rule_mode"], record["rule_modes"]) == (rule_mode, rule_modes)


@pytest.mark.parametrize("flags", [
    ["--rule-mode", f"{RULE}=describe_only"],  # no rule on its own: the rulebook is switched as a whole
    ["--rule-mode", "all=enforce", "--rule-mode", "all=describe_only"],
    ["--rule-mode", "all=silent"], ["--rule-mode", "enforce"], ["--rule-mode", f"{RULE}=enforce"],
    ["--rule-mode", "all=describe_only", "--rule-mode", f"{RULE}=describe_only"],
])
def test_q_e5_1_bad_rule_modes_exit_2_before_anything(faux, tmp_path, flags):
    assert faux(copy_version(tmp_path), *flags) == 2
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("mode", ["forum", "lead", "single", "vote", "peer-review", ""])
def test_the_only_mode_is_silo(faux, tmp_path, monkeypatch, mode):
    """`--mode silo` (the default) is the one mode of this arm: one Silo-Bench team run per trial. The kernel's
    modes (the forum, the lead, the comparison modes) are refused before anything is written."""
    monkeypatch.delenv("DECORUM_FAUX_REWARDS")
    assert faux(copy_version(tmp_path), "--mode", mode, "--no-manifest-write") == 2
    assert not (tmp_path / "out").exists()
    assert collect.MODES == ("silo",) and "--mode silo" in collect.USAGE
    assert faux(copy_version(tmp_path / "again"), "--mode", "silo", "--no-manifest-write") == 0
    assert faux.results()["mode"] == "silo"


def test_a_bare_version_name_is_a_folder_of_this_arms_versions(tmp_path, monkeypatch):
    """`evaluate.sh v000-silo-base ...`: a bare name is looked up in this arm's own `versions/`, never in the
    kernel's `decorum/versions/` (a rules version must not stand in for a Silo version); a path is taken as given."""
    folder, name, rules = collect.resolve_version(BASE_VERSION)
    assert folder == (EVOLVER / "versions" / BASE_VERSION).resolve() and name == BASE_VERSION and rules == []
    monkeypatch.setattr(collect, "TREE", tmp_path / "tree")
    own = tmp_path / "tree" / "decorum" / "evolver_silo" / "versions"
    child = silo_version(own, "v002-twin")
    assert collect.resolve_version("v002-twin") == (child.resolve(), "v002-twin", [RULE])
    kernel_version = tmp_path / "tree" / "decorum" / "versions" / "v003-kernel-only"
    (kernel_version / "rules").mkdir(parents=True)
    (kernel_version / "rulebook.yaml").write_text("limits: {}\n")
    (kernel_version / "manifest.json").write_text(json.dumps({"name": "v003-kernel-only"}))
    with pytest.raises(collect.UsageError, match="no version folder at"):
        collect.resolve_version("v003-kernel-only")
    with pytest.raises(collect.UsageError, match="is not a Silo version folder: it lacks rulebook.py, wiring.json"):
        collect.resolve_version(str(kernel_version))
    assert collect.resolve_version(str(child))[1] == "v002-twin"  # a path, wherever it is
    (child / "wiring.json").unlink()
    with pytest.raises(collect.UsageError, match="it lacks wiring.json"):
        collect.resolve_version("v002-twin")
    renamed = silo_version(own, "v004-named")
    manifest = load(renamed / "manifest.json")
    manifest["name"] = "Not A Version Name"
    (renamed / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(collect.UsageError, match="matches neither"):
        collect.resolve_version("v004-named")


def test_q_e5_1_faux_activations_set_the_behaviour_counts(faux, tmp_path, monkeypatch):
    """An entry's activation overrides are behaviour signatures with a count: afterwards the trial's summary counts
    exactly that (a rule the fixture run never blocked, a pair the wiring blocked, messages, an action)."""
    activation = [{"metric": "rule_blocks", "rule": "a_new_rule", "count": 3},
                  {"metric": "wiring_blocks", "from": 0, "to": 3, "count": 4},
                  {"metric": "messages", "from": 4, "to": 0, "count": 0},
                  {"metric": "actions", "action": "read", "count": 25}]
    rewards = tmp_path / "rewards.json"
    rewards.write_text(json.dumps({"*": {TASK_A: [{"reward": 1, "cost_usd": 0.25, "activation": activation}],
                                         TASK_B: ["rule_error"]}}))
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(rewards))
    assert faux(copy_version(tmp_path, BASE_VERSION), "--no-manifest-write") == 0
    r = faux.results()
    folder = Path(r["attempts"][0]["trials"][0]["trial_dir"])
    s, other = (load(Path(t["trial_dir"]) / "summary.json") for t in r["attempts"][0]["trials"])
    fixture = load(collect.SILO_FIXTURE / "agent" / "decorum" / "summary.json")
    for a in activation:
        signature = {k: v for k, v in a.items() if k != "count"} | {"min_count": 1}
        assert behaviour.count(folder, signature) == a["count"], a
    assert s["team"]["blocks"] == {"total": 7, "by_rule": {"a_new_rule": 3}, "by_pair": {"0->3": 4}}
    assert s["team"]["messages"]["sent"] == fixture["team"]["messages"]["sent"] - 1  # the one message 4 -> 0 is gone
    assert "4->0" not in s["team"]["messages"]["by_pair"] and s["team"]["actions"]["read"] == 25
    assert s["cost_usd"] == 0.25 and r["attempts"][0]["trials"][0]["cost_usd"] == 0.25
    # nothing else of the fixture run is touched, and a trial without an override keeps the fixture's counts
    assert {k: v for k, v in s["team"]["actions"].items() if k != "read"} == \
        {k: v for k, v in fixture["team"]["actions"].items() if k != "read"}
    assert other["team"]["blocks"] == fixture["team"]["blocks"] and other["team"]["messages"] == fixture["team"]["messages"]
    assert (other["rule_errors"], r["attempts"][0]["trials"][1]["outcome"]) == (1, "invalid")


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
    ["--resume"], ["--max-cost-usd", "-1"], ["--backend", "docker"], ["--backend", "prime"],
    ["--tasks", "no-such-task"], ["--tasks", ""],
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
    assert faux(v900, "--rule-mode", "all=describe_only", "--resume", "--out", tmp_path / "out") == 2
    assert faux(copy_version(tmp_path, BASE_VERSION), "--resume", "--out", tmp_path / "out") == 2
    assert faux(v900, "--tasks", TASK_A, "--resume", "--out", tmp_path / "out") == 2


def _entry(*activation: dict) -> str:
    return json.dumps({"*": {"t": [{"reward": 1, "activation": list(activation)}]}})


@pytest.mark.parametrize("content", [
    '{"zz": {}}', '{"*": {"t": [2]}}', '{"*": {"t": [{"reward": 1, "x": 0}]}}', "not json",
    '{"*": {"t": [{"reward": 1, "cost_usd": -1}]}}', '{"*": {"t": [{"reward": 1, "activation": {}}]}}',
    _entry({"rule": "a"}),  # no metric, no count
    _entry({"metric": "rule_blocks", "rule": RULE}),  # no count
    _entry({"metric": "rule_blocks", "rule": RULE, "count": -1}),
    _entry({"metric": "rule_blocks", "rule": RULE, "min_count": 1, "count": 1}),  # a bound is not part of an override
    _entry({"metric": "spawns", "count": 1}),  # the prompt arm's metric
    _entry({"rule": "task.verify", "hook": "task.close", "effect": "refuse", "count": 2}),  # the kernel's form
    _entry({"metric": "actions", "count": 1}), _entry({"metric": "messages", "from": "0", "count": 1}),
])
def test_q_e5_1_a_bad_rewards_file_exits_2(faux, tmp_path, monkeypatch, content):
    f = tmp_path / "rewards.json"
    f.write_text(content)
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(f))
    assert faux(copy_version(tmp_path)) == 2


# ------------------------------------------------------------------------------------------- kernel lock (EA-39)


def test_q_e5_1_without_kernel_lock_a_real_backend_needs_allow_unlocked(tmp_path):
    tree = stub_tree(tmp_path)
    v900 = copy_version(tmp_path)
    evaluate = tree / "decorum" / "evolver_silo" / "evaluate.sh"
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
    assert [c["script"] for c in stub_calls(tmp_path)] == ["run_silo.py"] * 2  # the dry run, then the job


def test_q_e5_1_a_kernel_hash_that_differs_from_the_lock_exits_2(tmp_path):
    tree = stub_tree(tmp_path)
    write_lock(tree, kernel_sha256="0" * 64)
    evaluate = tree / "decorum" / "evolver_silo" / "evaluate.sh"
    v900 = copy_version(tmp_path)
    for flags in (["--dry-run"], ["--dry-run", "--allow-unlocked"], ["--out", tmp_path / "out"]):
        p = evaluate_sh(evaluate, v900, FIXTURE_2, "--backend", "local", *flags, env=stub_env(tmp_path))
        assert p.returncode == 2 and "refused" in p.stderr
    assert not stub_calls(tmp_path) and not (tmp_path / "out").exists()
    write_lock(tree)
    p = evaluate_sh(evaluate, v900, FIXTURE_2, "--backend", "local", "--no-manifest-write", "--out", tmp_path / "out",
                    env=stub_env(tmp_path))
    assert p.returncode == 0, p.stderr
    assert load(tmp_path / "out" / "results.json")["unlocked"] is False


def test_q_e5_1_faux_needs_no_lock_and_reads_none(tmp_path):
    tree = stub_tree(tmp_path)
    write_lock(tree, kernel_sha256="0" * 64)
    out = tmp_path / "out"
    p = evaluate_sh(tree / "decorum" / "evolver_silo" / "evaluate.sh", copy_version(tmp_path), FIXTURE_2, "--backend",
                    "faux", "--no-manifest-write", "--out", out)
    assert p.returncode == 0, p.stderr
    assert load(out / "results.json")["kernel_sha256"] == hashes.hash_kernel(tree / "decorum")
