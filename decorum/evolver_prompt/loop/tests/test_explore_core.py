"""Explore runs (`run.kind: explore`), the loop-core half: config validation, a dataset file named by path, the flaky
rule `min(gates.min_attempts_for_class, noise.passes)`, round limits by `run --rounds` only, the `trials` block
reaching `evaluate.sh`, the launcher's provider table, `proposer.allow_shared_trial_key`, and the commands an
explore run refuses. Free: the fake backend and proposer, stand-in scripts; no network, no key, no model."""

from __future__ import annotations

import copy
import json
import logging
import os
import shutil
from pathlib import Path

import pytest
import yaml

from conftest import EVOLVER, LOOP_FIXTURES
from e1_support import TASKS, Env, config
from fixtures.e4 import support as e4_support
from loop import decisions, evolve, hashes, order_gate, proposer, workspace
from loop.archive import Archive
from loop.backend import EvalRequest, EvaluateShBackend

SKELETON = yaml.safe_load((EVOLVER / "loop" / "fake" / "scenarios" / "skeleton_three.yaml").read_text())
FIXTURE_20 = LOOP_FIXTURES / "datasets" / "fixture-20.json"
FLAKY = TASKS[2]  # passes noise pass 1 and fails noise pass 2 in the scenarios below


def explore_config(root: Path, evolve_value: str, **sections) -> dict:
    """The E1 test configuration as an explore run: only `datasets.evolve`, no finalists or test sections."""
    cfg = config(root, **sections)
    cfg["run"]["kind"] = "explore"
    cfg["datasets"] = {"evolve": evolve_value}
    for key in ("finalists", "test"):
        cfg.pop(key)
    return cfg


def dataset_in_tree(env_root: Path) -> str:
    """A copy of fixture-20 outside `decorum/evolver_prompt/splits/`, named relative to the tree root."""
    dest = env_root / "tree" / "data" / "explore-20.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURE_20, dest)
    return "data/explore-20.json"


def flaky_scenario(base: dict) -> dict:
    scen = copy.deepcopy(base)
    scen["versions"]["v001-lead-base"]["tasks"][FLAKY] = {"rewards": [1, 0, 1, 0, 1]}
    return scen


def explore_env(tmp_path, monkeypatch, *, passes: int, scen: dict, stop: dict | None = None,
                absolute: bool = False) -> Env:
    Env(tmp_path, None, config(tmp_path), scen)  # makes the tree
    if absolute:
        value = str(tmp_path / "datasets" / "explore-20.json")
        Path(value).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURE_20, value)
    else:
        value = dataset_in_tree(tmp_path)
    cfg = explore_config(tmp_path, value, noise={"passes": passes},
                         stop=stop or {"max_rounds": 1, "max_full_passes": 1})
    return Env(tmp_path, monkeypatch, cfg, scen)


# ------------------------------------------------------------------------------------------------- configuration
def test_explore_config_needs_only_the_evolve_dataset(tmp_path):
    cfg = explore_config(tmp_path, "data/explore-20.json")
    assert evolve.validate_config(cfg) == []
    assert evolve.validate_config({**cfg, "run": {**cfg["run"], "tier": "pilot"}}) == []
    assert evolve.validate_config({**cfg, "run": {**cfg["run"], "kind": "other"}}) != []
    main = {**cfg, "run": {**cfg["run"], "kind": "main"}}
    problems = evolve.validate_config(main)
    assert "missing datasets.validation" in problems and "missing finalists.top_k" in problems


def test_only_an_explore_runs_evolve_dataset_may_be_a_path(tmp_path):
    main = config(tmp_path, datasets={"evolve": "data/explore-20.json"})
    assert any("only an explore run's datasets.evolve" in p for p in evolve.validate_config(main))
    assert evolve.validate_config(explore_config(tmp_path, "/abs/explore-20.json")) == []
    assert evolve.validate_config(explore_config(tmp_path, "evolve-20")) == []  # a slug stays valid


def test_explore_runs_are_never_order_gated(tmp_path):
    cfg = {"run": {"kind": "explore"}, "backend": "local"}
    for backend in ("local", "prime", "faux", "fake"):
        assert not order_gate.applies({**cfg, "backend": backend}, {order_gate.FORCE_ENV: "1"})
        assert order_gate.refusal(tmp_path, {**cfg, "backend": backend}, "noise", {order_gate.FORCE_ENV: "1"}) is None
        assert order_gate.refusal(tmp_path, {**cfg, "backend": backend}, "run", {order_gate.FORCE_ENV: "1"}) is None
    assert order_gate.setup_init_refusal("anything", {**cfg, "backend": "local"}, {}) is None
    assert evolve.reserved_final_usd(explore_config(tmp_path, "evolve-20"), 99, 99) == 0.0


def test_large_concurrency_is_accepted(tmp_path, monkeypatch):
    """20 full + 2 sentinel within a total of 22 (Prime-sized), on an explore run; init accepts it."""
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=SKELETON)
    cfg = yaml.safe_load(env.config_path.read_text())
    cfg["eval"].update(concurrency_full=20, concurrency_sentinel=2, concurrency_small=10, concurrency_total=22)
    env.config_path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    assert evolve.validate_config(cfg) == []
    assert env.evolve("init") == 0
    assert evolve.validate_config({**cfg, "backend": "prime"}) == []


def test_trials_block_validation(tmp_path):
    cfg = explore_config(tmp_path, "evolve-20")
    good = {"manager_model": "openai/gpt-6-luna", "worker_model": "moonshotai/kimi-k2.7-code",
            "manager_thinking": "high", "worker_thinking": "medium"}
    assert evolve.validate_config({**cfg, "trials": good}) == []
    assert evolve.validate_config({**cfg, "trials": {"worker_model": "openai/gpt-6-luna"}}) == []
    bad = evolve.validate_config({**cfg, "trials": {"manager_model": "gpt-6-luna", "worker_model": "mistral/x",
                                                    "worker_thinking": "huge", "other": 1}})
    assert any("trials.manager_model must be a model id" in p for p in bad)
    assert any("provider 'mistral'" in p for p in bad)
    assert any("trials.worker_thinking" in p for p in bad)
    assert any("trials.other" in p for p in bad)
    assert evolve.validate_config({**cfg, "proposer": {**cfg["proposer"], "allow_shared_trial_key": "yes"}}) != []


# --------------------------------------------------------------------------------------------- the flaky rule
@pytest.mark.parametrize("passes, gate, expected", [(1, 2, 1), (2, 2, 2), (5, 2, 2), (3, 4, 3), (1, 1, 1)])
def test_effective_min_attempts(tmp_path, passes, gate, expected):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    cfg = config(tmp_path, noise={"passes": passes}, gates={"min_attempts_for_class": gate})
    (run_dir / "config.yaml").write_text(yaml.safe_dump(cfg))
    assert decisions.min_attempts(Archive(run_dir)) == expected


def test_one_noise_pass_has_no_flaky_task(tmp_path, monkeypatch):
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=flaky_scenario(SKELETON))
    assert env.evolve("init") == 0
    assert env.evolve("noise") == 0
    classes = json.loads((env.run_dir / "task_classes.json").read_text())
    assert classes["passes"] == 1
    assert classes["counts"] == {"always": 18, "never": 2, "flaky": 0, "unknown": 0}
    assert classes["tasks"][FLAKY]["class"] == "always"
    assert env.state()["dataset"]["name"] == "explore-20"


def test_two_noise_passes_can_find_a_flaky_task(tmp_path, monkeypatch):
    env = explore_env(tmp_path, monkeypatch, passes=2, scen=flaky_scenario(SKELETON))
    assert env.evolve("init") == 0
    assert env.evolve("noise") == 0
    classes = json.loads((env.run_dir / "task_classes.json").read_text())
    assert classes["counts"] == {"always": 17, "never": 2, "flaky": 1, "unknown": 0}
    assert classes["tasks"][FLAKY]["class"] == "flaky"


# ------------------------------------------------------------------------------------- rounds, fresh processes
@pytest.mark.parametrize("absolute", [False, True])
def test_explore_rounds_one_at_a_time_in_fresh_processes(tmp_path, monkeypatch, absolute):
    """`run --rounds 1` twice, each a new process: the dataset file is resolved from the frozen config each time,
    and `stop.max_rounds: 1` / `max_full_passes: 1` do not stop the explore run."""
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=SKELETON, absolute=absolute)
    assert env.evolve("init") == 0  # in process: evolve_proc passes no --config
    noise = env.evolve_proc("noise")
    assert noise.returncode == 0, noise.stderr
    first = env.evolve_proc("run", "--rounds", "1")
    assert first.returncode == 0, first.stderr
    assert env.state()["round"] == 1 and env.state()["stop"] is None
    assert env.decision("c001")["outcome"] == "flagged"
    second = env.evolve_proc("run", "--rounds", "1")
    assert second.returncode == 0, second.stderr
    st = env.state()
    assert st["round"] == 2 and st["stop"] is None and st["full_passes_started"] >= 1
    assert env.decision("c002")["outcome"].startswith("rejected:")
    status = env.evolve_proc("status")
    assert status.returncode == 0 and "round 2" in status.stdout
    # every call ran on the dataset file, never on a split under decorum/evolver_prompt/splits/
    datasets = {c["command"].split()[2] for c in env.calls()}
    assert datasets == {str(evolve.load_dataset(env.tree, yaml.safe_load(env.config_path.read_text())
                                                ["datasets"]["evolve"])["path"])}
    assert "splits" not in next(iter(datasets))


def test_a_main_run_still_stops_at_max_rounds(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path, noise={"passes": 1}, stop={"max_rounds": 1,
                                                                                 "max_full_passes": 6}), SKELETON)
    assert env.evolve("init") == 0 and env.evolve("noise") == 0
    assert env.evolve("run", "--rounds", "1") == 0
    assert env.evolve("run", "--rounds", "1") == 0
    assert env.state()["round"] == 1 and env.state()["stop"]["reason"] == "max_rounds"


def test_explore_raise_cap_and_refused_commands(tmp_path, monkeypatch, capsys):
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=SKELETON)
    assert env.evolve("init") == 0
    assert env.evolve("raise-cap", "--usd", "2000", "--reason", "explore more") == 0
    assert env.state()["run_cap_usd"] == 2000
    assert env.spend()["reserved_final_usd"] == 0
    capsys.readouterr()
    for command in ("finalists", "test", "report"):
        assert env.evolve(command) == evolve.ENV
        assert f"an explore run refuses {command}" in capsys.readouterr().err


# ------------------------------------------------------------------------------------- XP-13 minimums
def one_never_scenario(base: dict) -> dict:
    """The base never passes only TASKS[0] (it passes TASKS[1], which SKELETON fails): 1 never, 19 always."""
    scen = copy.deepcopy(base)
    scen["versions"]["v001-lead-base"]["tasks"][TASKS[1]] = {"rewards": [1, 1, 1, 1, 1]}
    return scen


def test_class_minimums_by_run_kind(tmp_path):
    cfg = config(tmp_path, gates={"sentinels_always": 4})
    assert decisions.class_minimums(cfg) == (2, 5)
    assert decisions.class_minimums({**cfg, "run": {**cfg["run"], "kind": "setup"}}) == (2, 5)
    assert decisions.class_minimums({**cfg, "run": {**cfg["run"], "kind": "explore"}}) == (1, 4)


def test_an_explore_run_evolves_a_base_with_one_never_task(tmp_path, monkeypatch):
    """Explore: never >= 1 and always >= gates.sentinels_always suffice; the health checks pass and round 1 runs."""
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=one_never_scenario(SKELETON))
    assert env.evolve("init") == 0 and env.evolve("noise") == 0
    classes = json.loads((env.run_dir / "task_classes.json").read_text())
    assert classes["counts"]["never"] == 1 and classes["health"]["passed"] is True
    checks = {c["check"]: c for c in classes["health"]["checks"]}
    assert (checks["never_tasks"]["threshold"], checks["always_tasks"]["threshold"]) == (1, 3)
    assert env.evolve("run", "--rounds", "1") == 0
    assert env.state()["round"] == 1 and env.state()["stop"] is None
    assert env.meta("c001")["s_snapshot"]["never"] == [TASKS[0]]


def test_a_main_run_keeps_two_never_tasks_as_its_minimum(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path, noise={"passes": 1}), one_never_scenario(SKELETON))
    assert env.evolve("init") == 0
    assert env.evolve("noise") == evolve.HOLD
    checks = {c["check"]: c for c in json.loads((env.run_dir / "task_classes.json").read_text())["health"]["checks"]}
    assert checks["never_tasks"]["threshold"] == 2 and checks["never_tasks"]["pass"] is False
    assert env.state()["hold"]["reason"] == "noise_health"


def test_an_explore_run_without_a_never_task_starts_no_round(tmp_path, monkeypatch):
    scen = copy.deepcopy(SKELETON)
    scen["versions"]["v001-lead-base"]["tasks"] = {}  # the base passes every task
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=scen)
    assert env.evolve("init") == 0
    assert env.evolve("noise") == evolve.HOLD  # never_tasks 0 < 1
    assert env.evolve("release-hold", "--reason", "look at it anyway") == 0
    assert env.evolve("run", "--rounds", "1") == 0
    assert env.state()["stop"]["reason"] == "noise_remedy" and env.state()["round"] == 0


# ------------------------------------------------------------------------------------------------ trial models
def test_trial_env_of_the_trials_block():
    assert proposer.trial_env(None) == {}
    assert proposer.trial_env({"manager_model": "openai/gpt-6-luna", "worker_thinking": "low"}) == \
        {"AUTHORITY_MODEL": "openai/gpt-6-luna", "WORKER_THINKING": "low"}
    full = {"manager_model": "a/b", "worker_model": "c/d", "manager_thinking": "max", "worker_thinking": "high"}
    assert proposer.trial_env(full) == {"AUTHORITY_MODEL": "a/b", "WORKER_MODEL": "c/d", "AUTHORITY_THINKING": "max",
                                        "WORKER_THINKING": "high"}


def _stub_backend(tmp_path: Path, trial_env: dict | None) -> tuple[EvaluateShBackend, EvalRequest]:
    script = tmp_path / "evaluate.sh"
    script.write_text('#!/bin/sh\necho "AM=${AUTHORITY_MODEL-unset} WM=${WORKER_MODEL-unset} '
                      'AT=${AUTHORITY_THINKING-unset} WT=${WORKER_THINKING-unset}"\necho "ARGS=$*"\n')
    script.chmod(0o755)
    version = e4_support.CONTRACT_FIXTURES / "v900-fixture"
    backend = EvaluateShBackend(tmp_path, label="faux", kernel_sha256="k" * 64, harness_commit="", retry_infra=1,
                                concurrency_total=22, lock_path=tmp_path / "lock", evaluate_sh=script,
                                trial_margin_sec=1, trial_env=trial_env)
    req = EvalRequest(version_dir=version, dataset=FIXTURE_20, out=tmp_path / "out", bucket="full", candidate="c001",
                      concurrency=20, max_cost_usd=8.0, version_sha256=hashes.hash_version(version))
    return backend, req


def test_the_trials_block_reaches_the_evaluate_sh_environment(tmp_path, monkeypatch):
    for name in proposer.TRIAL_SETTINGS.values():
        monkeypatch.delenv(name, raising=False)
    backend, req = _stub_backend(tmp_path, proposer.trial_env({"manager_model": "openai/gpt-6-luna",
                                                               "worker_model": "openai/gpt-6-luna",
                                                               "manager_thinking": "high"}))
    assert backend.environment()["AUTHORITY_MODEL"] == "openai/gpt-6-luna"
    assert backend.dry_run(req) == 0
    log = (tmp_path / "host" / "dry-run.log").read_text()
    assert "AM=openai/gpt-6-luna WM=openai/gpt-6-luna AT=high WT=unset" in log
    assert "--concurrency 20" in log and str(FIXTURE_20) in log
    backend._launch(req, None)
    assert "AM=openai/gpt-6-luna" in (req.out / "stdout.log").read_text()


def test_no_trials_block_inherits_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTHORITY_MODEL", "moonshotai/kimi-k3")
    monkeypatch.delenv("WORKER_MODEL", raising=False)
    backend, req = _stub_backend(tmp_path, None)
    assert backend.environment() is None
    assert backend.dry_run(req) == 0
    assert "AM=moonshotai/kimi-k3 WM=unset" in (tmp_path / "host" / "dry-run.log").read_text()


def test_the_run_context_passes_the_trials_block_to_the_backend(tmp_path, monkeypatch):
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=SKELETON)
    assert env.evolve("init") == 0
    cfg = yaml.safe_load(env.config_path.read_text())
    cfg["backend"] = "local"
    cfg["trials"] = {"manager_model": "openai/gpt-6-luna", "worker_thinking": "low"}
    run_dir = tmp_path / "ctx-run"
    run_dir.mkdir()
    shutil.copy(env.run_dir / "state.json", run_dir / "state.json")
    (run_dir / "config.yaml").write_text(yaml.safe_dump(cfg))
    ctx = evolve._make_context(env.run_dir, Archive(run_dir))
    assert isinstance(ctx.backend, EvaluateShBackend)
    assert ctx.backend.trial_env == {"AUTHORITY_MODEL": "openai/gpt-6-luna", "WORKER_THINKING": "low"}
    assert ctx.dataset["name"] == "explore-20"


def test_trial_key_names_use_the_trials_block(monkeypatch):
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert proposer.trial_key_names(os.environ) == {"OPENAI_API_KEY"}  # the defaults: openai/gpt-6-luna
    assert proposer.trial_key_names(os.environ, {"manager_model": "moonshotai/kimi-k3",
                                                 "worker_model": "moonshotai/kimi-k2.7-code"}) == {"MOONSHOT_API_KEY"}
    assert proposer.trial_key_names(os.environ, {"worker_model": "moonshotai/kimi-k2.7-code"}) == \
        {"MOONSHOT_API_KEY", "OPENAI_API_KEY"}
    monkeypatch.setenv("AUTHORITY_MODEL", "anthropic/claude-x")  # the env still applies to an unset key
    assert proposer.trial_key_names(os.environ, {"worker_model": "fireworks/kimi"}) == \
        {"ANTHROPIC_API_KEY", "FIREWORKS_API_KEY"}
    with pytest.raises(proposer.EnvironmentRefused, match="provider 'mistral'"):
        proposer.trial_key_names(os.environ, {"manager_model": "mistral/devstral"})


def test_the_provider_table_matches_the_launcher():
    assert proposer.PROVIDER_KEYS == {
        "moonshotai": "MOONSHOT_API_KEY", "moonshotai-cn": "MOONSHOT_API_KEY", "openrouter": "OPENROUTER_API_KEY",
        "kimi-coding": "KIMI_API_KEY", "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
        "fireworks": "FIREWORKS_API_KEY", "together": "TOGETHER_API_KEY"}


# ------------------------------------------------------------------------------------------------ shared key
SHARED = "sk-shared-openai-test"


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> e4_support.Source:
    return e4_support.make_source(tmp_path_factory.mktemp("source"))


@pytest.fixture
def ws(tmp_path, source):
    ws, _, _ = e4_support.build(tmp_path, source=source, task_text="# the task\n")
    yield ws
    workspace.remove(ws)


def _luna_codex_config(allow: bool | None) -> dict:
    cfg = e4_support.config(prices={"gpt-6.2-sol": {"input": 4.0, "output": 15.0, "cache_read": 0.2,
                                                    "cache_write": 10.0}})
    cfg["proposer"].update(cli="codex", model="gpt-6.2-sol", key_env="OPENAI_API_KEY", api_host="api.openai.com")
    if allow is not None:
        cfg["proposer"]["allow_shared_trial_key"] = allow
    cfg["trials"] = {"manager_model": "openai/gpt-6-luna", "worker_model": "openai/gpt-6-luna"}
    return cfg


def _launch(tmp_path: Path) -> proposer.Launch:
    (tmp_path / "trial.env").write_text(f"OPENAI_API_KEY={SHARED}\n")
    return proposer.Launch(level="host_user", log=tmp_path / "run" / "host" / "c001" / "proposer" / "session-1.jsonl",
                           phase="rounds", node_modules=tmp_path / "node_modules",
                           trial_env_file=tmp_path / "trial.env")


@pytest.mark.parametrize("allow", [None, False])
def test_a_shared_trial_key_is_refused_by_default(ws, tmp_path, monkeypatch, allow):
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(proposer.EnvironmentRefused, match="key the trials use"):
        proposer.build_env(_luna_codex_config(allow), ws, _launch(tmp_path))


def test_allow_shared_trial_key_warns_instead(ws, tmp_path, monkeypatch, caplog):
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with caplog.at_level(logging.WARNING, logger=proposer.log.name):
        env = proposer.build_env(_luna_codex_config(True), ws, _launch(tmp_path))
    assert env["CODEX_API_KEY"] == SHARED and "OPENAI_API_KEY" not in env
    assert any("allow_shared_trial_key" in r.getMessage() for r in caplog.records)


def test_allow_shared_trial_key_never_admits_a_trial_key_variable(ws, tmp_path, monkeypatch):
    """The name check stays: a Claude proposer keyed by ANTHROPIC_API_KEY beside anthropic trials is refused."""
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DECORUM_PROPOSER_API_KEY", "sk-proposer-test")
    cfg = e4_support.config()
    cfg["proposer"]["allow_shared_trial_key"] = True
    cfg["trials"] = {"manager_model": "anthropic/claude-x", "worker_model": "anthropic/claude-y"}
    key = proposer.cli_profile(cfg).key
    if key != "ANTHROPIC_API_KEY":
        pytest.fail(f"the Claude CLI's key variable is {key}; this test assumes ANTHROPIC_API_KEY")
    with pytest.raises(proposer.EnvironmentRefused, match="trial-model key variable: ANTHROPIC_API_KEY"):
        proposer.build_env(cfg, ws, _launch(tmp_path))


def test_a_version_without_a_lead_prompt_is_refused(tmp_path):
    """--version v000-base (the rules habit): no playbook/lead.md, so the prompt Evolver refuses it (review 12)."""
    from loop import explore
    v = tmp_path / "decorum" / "versions" / "v000-base"
    (v / "playbook").mkdir(parents=True)
    (v / "manifest.json").write_text("{}")
    (v / "rulebook.yaml").write_text("{}")
    with pytest.raises(explore.ExploreError, match="no playbook/lead.md"):
        explore.resolve_version(tmp_path, "v000-base")
    (v / "playbook" / "lead.md").write_text("Lead well.\n")
    assert explore.resolve_version(tmp_path, "v000-base") == v.resolve()

