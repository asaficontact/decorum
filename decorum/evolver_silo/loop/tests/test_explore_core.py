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
from e1_support import BASE_VERSION, TASKS, Env, config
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
    """A copy of fixture-20 outside `decorum/evolver_silo/splits/`, named relative to the tree root."""
    dest = env_root / "tree" / "data" / "explore-20.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURE_20, dest)
    return "data/explore-20.json"


def flaky_scenario(base: dict) -> dict:
    scen = copy.deepcopy(base)
    scen["versions"][BASE_VERSION]["tasks"][FLAKY] = {"rewards": [1, 0, 1, 0, 1]}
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
    for backend in ("local", "faux", "fake"):
        assert not order_gate.applies({**cfg, "backend": backend}, {order_gate.FORCE_ENV: "1"})
        assert order_gate.refusal(tmp_path, {**cfg, "backend": backend}, "noise", {order_gate.FORCE_ENV: "1"}) is None
        assert order_gate.refusal(tmp_path, {**cfg, "backend": backend}, "run", {order_gate.FORCE_ENV: "1"}) is None
    assert order_gate.setup_init_refusal("anything", {**cfg, "backend": "local"}, {}) is None
    assert evolve.reserved_final_usd(explore_config(tmp_path, "evolve-20"), 99, 99) == 0.0


def test_large_concurrency_is_accepted(tmp_path, monkeypatch):
    """20 full + 2 sentinel within a total of 22, on an explore run; init accepts it. `backend: prime` is refused
    (this arm has no Prime)."""
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=SKELETON)
    cfg = yaml.safe_load(env.config_path.read_text())
    cfg["eval"].update(concurrency_full=20, concurrency_sentinel=2, concurrency_small=10, concurrency_total=22)
    env.config_path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    assert evolve.validate_config(cfg) == []
    assert env.evolve("init") == 0
    assert evolve.validate_config({**cfg, "backend": "prime"}) == ["backend must be local, faux or fake"]


def test_trials_block_validation(tmp_path):
    """The `trials` block: the team's model (`<provider>/<model>`, a provider the launcher knows), the thinking
    setting (`on` or `off`) and the launcher settings of `proposer.TRIAL_SETTINGS`; nothing else."""
    cfg = explore_config(tmp_path, "evolve-20")
    good = {"manager_model": "local/qwen-team", "worker_model": "local/qwen-team", "manager_thinking": "on",
            "worker_thinking": "off", "api_base": "http://127.0.0.1:8101/v1", "max_rounds": 30,
            "runs_per_endpoint": "4,6", "extra_body": {"seed": 7}}
    assert evolve.validate_config({**cfg, "trials": good}) == []
    assert evolve.validate_config({**cfg, "trials": {"worker_model": "scripted/scripted"}}) == []
    bad = evolve.validate_config({**cfg, "trials": {"manager_model": "qwen-team", "worker_model": "mistral/x",
                                                    "worker_thinking": "high", "other": 1}})
    assert any("trials.manager_model must be a model id" in p for p in bad)
    assert any("provider 'mistral'" in p for p in bad)
    assert any("trials.worker_thinking must be one of on, off" in p for p in bad)
    assert any("trials.other" in p for p in bad)
    assert evolve.validate_config({**cfg, "trials": ["local/qwen-team"]}) == ["trials must be a mapping"]
    assert evolve.validate_config({**cfg, "proposer": {**cfg["proposer"], "allow_shared_trial_key": "yes"}}) != []


def test_the_surface_keys_of_a_configuration(tmp_path):
    """`eval.mode` is `silo` (the only mode), `surface.arm` one of rules, topology, both (both when left out),
    `eval.trial_wall_clock_sec` a number above 0 (21600 when left out) and `limits.version_bytes` is required."""
    cfg = explore_config(tmp_path, "evolve-20")
    assert evolve.MODES == ("silo",) and evolve.ARMS == ("rules", "topology", "both")
    for arm in evolve.ARMS:
        assert evolve.validate_config({**cfg, "surface": {"arm": arm}}) == []
    without = {k: v for k, v in cfg.items() if k != "surface"}
    assert evolve.validate_config(without) == []
    assert evolve.validate_config({**cfg, "surface": {"arm": "prompt"}}) == \
        ["surface.arm must be one of rules, topology, both"]
    for mode in ("lead", "forum"):
        (problem,) = evolve.validate_config({**cfg, "eval": {**cfg["eval"], "mode": mode}})
        assert problem.startswith("eval.mode must be silo") and repr(mode) in problem
    assert evolve.validate_config({**cfg, "eval": {k: v for k, v in cfg["eval"].items() if k != "mode"}}) == []
    for wall, ok in ((900, True), (0.5, True), (0, False), (-1, False), ("900", False), (True, False)):
        problems = evolve.validate_config({**cfg, "eval": {**cfg["eval"], "trial_wall_clock_sec": wall}})
        assert (problems == []) is ok, (wall, problems)
    assert evolve.validate_config({**cfg, "limits": {"changed_lines": 120, "prompt_bytes": 6000}}) == \
        ["missing limits.version_bytes"]
    assert evolve.validate_config({**cfg, "stage0": {"smoke": "no"}}) == ["stage0.smoke must be true or false"]
    assert evolve.base_version(tmp_path, {"run": {}}) == tmp_path / evolve.DEFAULT_BASE_VERSION
    assert evolve.DEFAULT_BASE_VERSION == f"decorum/evolver_silo/versions/{BASE_VERSION}"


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
    # every call ran on the dataset file, never on a split under decorum/evolver_silo/splits/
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
    scen["versions"][BASE_VERSION]["tasks"][TASKS[1]] = {"rewards": [1, 1, 1, 1, 1]}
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
    scen["versions"][BASE_VERSION]["tasks"] = {}  # the base passes every task
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=scen)
    assert env.evolve("init") == 0
    assert env.evolve("noise") == evolve.HOLD  # never_tasks 0 < 1
    assert env.evolve("release-hold", "--reason", "look at it anyway") == 0
    assert env.evolve("run", "--rounds", "1") == 0
    assert env.state()["stop"]["reason"] == "noise_remedy" and env.state()["round"] == 0


# ------------------------------------------------------------------------------------------------ trial models
def test_trial_env_of_the_trials_block():
    assert proposer.trial_env(None) == {}
    assert proposer.trial_env({"manager_model": "local/qwen-team", "worker_thinking": "off"}) == \
        {"AUTHORITY_MODEL": "local/qwen-team", "WORKER_THINKING": "off"}
    full = {"manager_model": "a/b", "worker_model": "a/b", "manager_thinking": "on", "worker_thinking": "on"}
    assert proposer.trial_env(full) == {"AUTHORITY_MODEL": "a/b", "WORKER_MODEL": "a/b", "AUTHORITY_THINKING": "on",
                                        "WORKER_THINKING": "on"}
    # the launcher's own settings: numbers as text, a mapping as JSON, a key left out or null not set
    assert proposer.trial_env({"api_base": "http://a/v1,http://b/v1", "max_rounds": 30, "temperature": 1.0,
                               "extra_body": {"seed": 7}, "top_k": None, "scripted_pass_rate": 0.55}) == {
        "SILO_API_BASE": "http://a/v1,http://b/v1", "SILO_MAX_ROUNDS": "30", "SILO_TEMPERATURE": "1.0",
        "SILO_EXTRA_BODY": '{"seed": 7}', "SILO_SCRIPTED_PASS_RATE": "0.55"}


def _stub_backend(tmp_path: Path, trial_env: dict | None) -> tuple[EvaluateShBackend, EvalRequest]:
    script = tmp_path / "evaluate.sh"
    script.write_text('#!/bin/sh\necho "AM=${AUTHORITY_MODEL-unset} WM=${WORKER_MODEL-unset} '
                      'AT=${AUTHORITY_THINKING-unset} WT=${WORKER_THINKING-unset}"\necho "ARGS=$*"\n')
    script.chmod(0o755)
    version = e4_support.SILO_BASE
    backend = EvaluateShBackend(tmp_path, label="faux", kernel_sha256="k" * 64, harness_commit="", retry_infra=1,
                                concurrency_total=22, lock_path=tmp_path / "lock", evaluate_sh=script,
                                trial_margin_sec=1, trial_env=trial_env)
    req = EvalRequest(version_dir=version, dataset=FIXTURE_20, out=tmp_path / "out", bucket="full", candidate="c001",
                      concurrency=20, max_cost_usd=8.0, version_sha256=hashes.hash_version(version))
    return backend, req


def test_the_trials_block_reaches_the_evaluate_sh_environment(tmp_path, monkeypatch):
    for name in proposer.TRIAL_SETTINGS.values():
        monkeypatch.delenv(name, raising=False)
    backend, req = _stub_backend(tmp_path, proposer.trial_env({"manager_model": "local/qwen-team",
                                                               "worker_model": "local/qwen-team",
                                                               "manager_thinking": "off"}))
    assert backend.environment()["AUTHORITY_MODEL"] == "local/qwen-team"
    assert backend.dry_run(req) == 0
    log = (tmp_path / "host" / "dry-run.log").read_text()
    assert "AM=local/qwen-team WM=local/qwen-team AT=off WT=unset" in log
    assert "--concurrency 20" in log and str(FIXTURE_20) in log and "--mode silo" in log
    backend._launch(req, None)
    assert "AM=local/qwen-team" in (req.out / "stdout.log").read_text()


def test_no_trials_block_inherits_the_environment_and_every_call_carries_the_team_runs_time_limit(tmp_path,
                                                                                                    monkeypatch):
    """Without a `trials` block the launcher's environment applies as it is; with or without one the call's
    environment sets the launcher's per-run limit (`SILO_TRIAL_TIMEOUT_SEC`) to the run's
    `eval.trial_wall_clock_sec`, which the block cannot override downward by accident (it has no such key)."""
    monkeypatch.setenv("AUTHORITY_MODEL", "local/operator-model")
    monkeypatch.delenv("WORKER_MODEL", raising=False)
    monkeypatch.setenv("SILO_TRIAL_TIMEOUT_SEC", "5")  # the operator's value does not survive: the run's does
    backend, req = _stub_backend(tmp_path, None)
    env = backend.environment()
    assert env["AUTHORITY_MODEL"] == "local/operator-model" and "WORKER_MODEL" not in env
    assert env["SILO_TRIAL_TIMEOUT_SEC"] == "21600" and backend.trial_wall_clock_sec == 21600.0
    assert backend.dry_run(req) == 0
    assert "AM=local/operator-model WM=unset" in (tmp_path / "host" / "dry-run.log").read_text()
    assert "SILO_TRIAL_TIMEOUT_SEC" not in proposer.TRIAL_SETTINGS.values()


def test_the_run_context_passes_the_trials_block_to_the_backend(tmp_path, monkeypatch):
    env = explore_env(tmp_path, monkeypatch, passes=1, scen=SKELETON)
    assert env.evolve("init") == 0
    cfg = yaml.safe_load(env.config_path.read_text())
    cfg["backend"] = "local"
    cfg["trials"] = {"manager_model": "local/qwen-team", "worker_thinking": "off"}
    cfg["eval"]["trial_wall_clock_sec"] = 900
    cfg["stage0"] = {"smoke": False, "gate_timeout_sec": 77}
    run_dir = tmp_path / "ctx-run"
    run_dir.mkdir()
    shutil.copy(env.run_dir / "state.json", run_dir / "state.json")
    (run_dir / "config.yaml").write_text(yaml.safe_dump(cfg))
    ctx = evolve._make_context(env.run_dir, Archive(run_dir))
    assert isinstance(ctx.backend, EvaluateShBackend)
    assert ctx.backend.trial_env == {"AUTHORITY_MODEL": "local/qwen-team", "WORKER_THINKING": "off"}
    assert ctx.dataset["name"] == "explore-20"
    # the run's limit of one team run, and its stage 0 settings, reach the backend and its check
    assert ctx.backend.trial_wall_clock_sec == 900.0 and ctx.backend.environment()["SILO_TRIAL_TIMEOUT_SEC"] == "900"
    assert (ctx.backend.commands.smoke, ctx.backend.commands.gate_timeout_sec) == (False, 77.0)
    assert ctx.backend.commands.gate_tree == ctx.backend.commands.tree == env.tree.resolve()  # no clean copy


def test_trial_key_names_use_the_trials_block(monkeypatch):
    """EA-32 b on this surface: the team's model is called with SILO_API_KEY whatever its provider label, so that
    one variable is the trials' key; the model is the `trials` block's, else the environment's, else a local
    placeholder; a provider the launcher does not know is refused, never guessed."""
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert proposer.trial_key_names(os.environ) == {"SILO_API_KEY"}  # no model named: the local placeholder
    assert proposer.trial_key_names(os.environ, {"manager_model": "local/qwen-team",
                                                 "worker_model": "local/qwen-team"}) == {"SILO_API_KEY"}
    assert proposer.trial_key_names(os.environ, {"worker_model": "openai/gpt-6-luna"}) == {"SILO_API_KEY"}
    monkeypatch.setenv("AUTHORITY_MODEL", "anthropic/claude-x")  # the env still applies to an unset key
    with pytest.raises(proposer.EnvironmentRefused, match="AUTHORITY_MODEL=anthropic/claude-x: provider 'anthropic'"):
        proposer.trial_key_names(os.environ, {"worker_model": "fireworks/kimi"})
    assert proposer.trial_key_names(os.environ, {"manager_model": "scripted/scripted",
                                                 "worker_model": "fireworks/kimi"}) == {"SILO_API_KEY"}
    with pytest.raises(proposer.EnvironmentRefused, match="provider 'mistral'"):
        proposer.trial_key_names(os.environ, {"manager_model": "mistral/devstral"})


def test_the_provider_table_matches_the_launcher():
    from loop import explore
    from silo import run_silo

    assert proposer.TRIAL_KEY == run_silo.KEY_ENV == "SILO_API_KEY"
    assert proposer.PROVIDER_KEYS == {provider: "SILO_API_KEY" for provider in (
        "local", "scripted", "openai", "openrouter", "parley", "moonshotai", "together", "fireworks")}
    assert explore.LAUNCHER_KEYS == proposer.PROVIDER_KEYS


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
    """The proposer's key and the team's key (SILO_API_KEY: the team runs on the same account) hold one value."""
    (tmp_path / "trial.env").write_text(f"OPENAI_API_KEY={SHARED}\nSILO_API_KEY={SHARED}\n")
    return proposer.Launch(level="host_user", log=tmp_path / "run" / "host" / "c001" / "proposer" / "session-1.jsonl",
                           phase="rounds", trial_env_file=tmp_path / "trial.env")


@pytest.mark.parametrize("allow", [None, False])
def test_a_shared_trial_key_is_refused_by_default(ws, tmp_path, monkeypatch, allow):
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL", "OPENAI_API_KEY", "SILO_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(proposer.EnvironmentRefused, match="key the trials use"):
        proposer.build_env(_luna_codex_config(allow), ws, _launch(tmp_path))
    launch = _launch(tmp_path)  # two keys: the separation holds, nothing to refuse
    launch.trial_env_file.write_text(f"OPENAI_API_KEY={SHARED}\nSILO_API_KEY=sk-another-key\n")
    assert proposer.build_env(_luna_codex_config(allow), ws, launch)["CODEX_API_KEY"] == SHARED


def test_allow_shared_trial_key_warns_instead(ws, tmp_path, monkeypatch, caplog):
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL", "OPENAI_API_KEY", "SILO_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with caplog.at_level(logging.WARNING, logger=proposer.log.name):
        env = proposer.build_env(_luna_codex_config(True), ws, _launch(tmp_path))
    assert env["CODEX_API_KEY"] == SHARED and "OPENAI_API_KEY" not in env and "SILO_API_KEY" not in env
    assert any("allow_shared_trial_key" in r.getMessage() for r in caplog.records)


def test_allow_shared_trial_key_never_admits_a_trial_key_variable(ws, tmp_path, monkeypatch):
    """The name check stays: a session that would hold a trial-model key variable under its own name is refused
    even with the flag. On this surface every provider's key is SILO_API_KEY, which no CLI reads, so the check can
    only fire for a table that names a CLI's key variable (here made so); and a provider the table does not know
    (anthropic) is refused before that, flag or not."""
    for name in ("AUTHORITY_MODEL", "WORKER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DECORUM_PROPOSER_API_KEY", "sk-proposer-test")
    cfg = e4_support.config()
    cfg["proposer"]["allow_shared_trial_key"] = True
    cfg["trials"] = {"manager_model": "anthropic/claude-x", "worker_model": "anthropic/claude-y"}
    key = proposer.cli_profile(cfg).key
    if key != "ANTHROPIC_API_KEY":
        pytest.fail(f"the Claude CLI's key variable is {key}; this test assumes ANTHROPIC_API_KEY")
    with pytest.raises(proposer.EnvironmentRefused, match="provider 'anthropic' is not one the launcher knows"):
        proposer.build_env(cfg, ws, _launch(tmp_path))
    monkeypatch.setitem(proposer.PROVIDER_KEYS, "anthropic", "ANTHROPIC_API_KEY")
    with pytest.raises(proposer.EnvironmentRefused, match="trial-model key variable: ANTHROPIC_API_KEY"):
        proposer.build_env(cfg, ws, _launch(tmp_path))


def test_a_folder_that_is_not_a_silo_version_is_refused(tmp_path):
    """`--version`: a folder without all three files of a Silo version (a kernel version folder, or a Silo one
    that lost its wiring) is refused; with them it is taken."""
    from loop import explore
    v = tmp_path / "decorum" / "evolver_silo" / "versions" / "v001-mine"
    v.mkdir(parents=True)
    (v / "manifest.json").write_text("{}")
    (v / "rulebook.py").write_text("from decorum_rules import rule\n")
    with pytest.raises(explore.ExploreError, match="no Silo version folder"):
        explore.resolve_version(tmp_path, "v001-mine")
    (v / "wiring.json").write_text('{"edges": [[0, 1]]}')
    assert explore.resolve_version(tmp_path, "v001-mine") == v.resolve()
    assert explore.resolve_version(tmp_path, str(v)) == v.resolve()
