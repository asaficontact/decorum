"""`loop/explore.py` (`evolve-start.sh`, `evolve-continue.sh`): the owner's explore runs, end to end on the fakes.

Free: the fake backend and the fake proposer (`loop/fake/`, the smoke scenario `explore_smoke.yaml`: the base never
passes the first two fixture-20 tasks), in the temporary tree of the E1 tests (`e1_support.make_tree`), with the Silo
base `v000-silo-base` as c000 and every call in mode `silo` (docs/PRDs/evolver-silo/PLAN.md). Importing phase 1's
base trials (`--base-results`) is refused: they are forum trials of the Decorum kernel; the job-folder helpers are
still tested, on trials made from the Silo fixture trial. `start` and `continue` run as subprocesses (so a fault
point can kill one, and `continue` is a fresh process); the two shell scripts run once each with `uv` hidden, so they
fall back to this interpreter.
"""

from __future__ import annotations

import json
import os
import shutil
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import EVOLVER, LOOP_FIXTURES
from e1_support import BASE_VERSION, make_tree
from loop import evolve, explore, hashes, paths, workspace
from loop import proposer as proposer_lib
from loop.archive import read_json

EXPLORE_PY = EVOLVER / "loop" / "explore.py"
DATASET = LOOP_FIXTURES / "datasets" / "fixture-20.json"
TASKS: list[str] = read_json(DATASET)["tasks"]
NEVER = TASKS[:2]  # the smoke scenario's base never passes these
SWEPRO = str(LOOP_FIXTURES / "swebench-pro")


@pytest.fixture
def tree(tmp_path: Path):
    t = make_tree(tmp_path)
    yield t
    workspace.remove_path(tmp_path / "ws")  # workspaces are read-only outside their writable folders (EA-47)


def run_dir(tree: Path, name: str = "explore-t1") -> Path:
    return tree / "decorum" / "evolver_silo" / "runs" / name


def env(scenario: Path | None = None) -> dict:
    e = {**os.environ, "SWEPRO_DIR": SWEPRO, "PYTHONDONTWRITEBYTECODE": "1"}
    e.pop(explore.SCENARIO_ENV, None)
    if scenario is not None:
        e[explore.SCENARIO_ENV] = str(scenario)
    return e


def start_args(tree: Path, *extra: str, out: str = "explore-t1") -> list[str]:
    """The tests exercise the canary unless they ask for `--no-canary` (a new explore run's default is no canary)."""
    canary = [] if "--no-canary" in extra or "--canary" in extra else ["--canary"]
    return ["--version", BASE_VERSION, "--dataset", str(DATASET), "--backend", "fake", "--proposer", "fake",
            "--out", str(run_dir(tree, out)), "--workspace-root", str(tree.parent / "ws"), *canary, *extra]


def explore_proc(*args: str, scenario: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(EXPLORE_PY), *args], capture_output=True, text=True,
                          env=env(scenario), timeout=600)


def state(run: Path) -> dict:
    return read_json(run / "state.json")


def decision(run: Path, cid: str) -> dict:
    return read_json(run / "candidates" / cid / "decision.json")


# ------------------------------------------------------------------------------------------- imported trials
def make_trial(folder: Path, task: str, reward: int, version_sha: str, *, finished: str = "2026-12-01T10:00:00Z",
               models: dict | None = None, infra: bool = False) -> Path:
    """A trial folder of `task` with `reward`, from the Silo fixture trial, naming the version of `version_sha`."""
    shutil.copytree(LOOP_FIXTURES / "trial-silo", folder)
    for name in ("config.json", "result.json"):
        data = read_json(folder / name)
        config = data if name == "config.json" else data["config"]
        config["task"]["path"] = f"/work/jobs/.tasks/{task}"
        if name == "result.json":
            data["finished_at"] = finished
        (folder / name).write_text(json.dumps(data))
    (folder / "verifier" / "reward.json").write_text(json.dumps({"reward": float(reward)}))
    summary_path = folder / "agent" / "decorum" / "summary.json"
    summary = read_json(summary_path)
    summary["version"] = {"name": BASE_VERSION, "sha256": version_sha}
    summary["team"]["success"] = bool(reward)
    if models:
        summary["models"] = {**summary["models"], **models}
    if infra:
        summary.update(valid=False, validity="infra_invalid", infra_reason="model_api")
    summary_path.write_text(json.dumps(summary))
    return folder


def base_sha(tree: Path) -> str:
    return hashes.hash_version(tree / paths.VERSIONS_REL / BASE_VERSION)


def make_job(root: Path, tree: Path, name: str = "base1-x", **kw) -> Path:
    """One phase-1 job folder with a trial per fixture-20 task (the NEVER tasks failed, the rest passed)."""
    job = root / name
    for i, task in enumerate(TASKS):
        make_trial(job / f"instance_t{i}__abc", task, int(task not in NEVER), base_sha(tree), **kw)
    return job


# ------------------------------------------------------------------------------------------------ the tests
@pytest.mark.parametrize("kind", ["job", "summary"])
def test_base_results_are_refused(tree, tmp_path, capsys, kind):
    """`--base-results` (a job folder or phase 1's summary .md) imports phase 1's forum trials; this arm's base pass
    is Silo-Bench team runs, so `start` refuses it with exit 2 before the run folder exists."""
    job = make_job(tmp_path / "jobs", tree)
    source = job
    if kind == "summary":
        source = tmp_path / "summary.md"
        source.write_text("# base-1\n\n## Trial folders\n\n" + "\n".join(
            f"- {job}/instance_t{i}__abc" for i in range(len(TASKS))) + "\n")
    assert explore.main(["start", *start_args(tree, "--base-results", str(source))]) == 2
    err = capsys.readouterr().err
    assert "--base-results is refused by the Silo-Bench Evolver" in err and "Silo-Bench team runs" in err
    assert "lead" not in err and "prompt Evolver" not in err
    assert not run_dir(tree).exists()


def test_job_folders_give_the_latest_valid_graded_trial_and_refuse_a_missing_task(tree, tmp_path):
    sha = base_sha(tree)
    old = tmp_path / "jobs" / "a"
    new = tmp_path / "jobs" / "b"
    make_trial(old / "t0", TASKS[0], 1, sha, finished="2026-12-01T09:00:00Z")
    make_trial(new / "t0", TASKS[0], 0, sha, finished="2026-12-01T11:00:00Z")
    make_trial(new / "t0x", TASKS[0], 1, sha, finished="2026-12-01T12:00:00Z", infra=True)  # newest, not valid
    make_trial(old / "t1", TASKS[1], 1, sha)
    trials = explore.trials_from_jobs([old, new], tuple(TASKS[:2]))
    assert [(t.task, t.source) for t in trials] == [(TASKS[0], new / "t0"), (TASKS[1], old / "t1")]
    assert {t.replay_job for t in trials} == {"attempt-1", "attempt-1-resume-1"}
    with pytest.raises(explore.ExploreError, match="no valid graded trial for 1 of 3"):
        explore.trials_from_jobs([old, new], tuple(TASKS[:3]))


@pytest.mark.parametrize("passes", [1, 2])
def test_start_with_a_fresh_base_pass(tree, passes):
    done = explore_proc("start", *start_args(tree, "--base-passes", str(passes)))
    assert done.returncode == 0, done.stderr
    run = run_dir(tree)
    # the base passes run as parallel one-pass calls noise-1 .. noise-N, started together (owner decision 2026-12-02)
    assert sorted(p.name for p in (run / "host" / "c000" / "eval").iterdir()) == \
        [f"noise-{n}" for n in range(1, passes + 1)]
    for n in range(1, passes + 1):
        noise = read_json(run / "host" / "c000" / "eval" / f"noise-{n}" / "results.json")
        assert [e["attempt"] for e in noise["attempts"]] == [1]
    classes = read_json(run / "task_classes.json")
    assert classes["passes"] == passes and classes["counts"]["never"] == 2 and classes["counts"]["flaky"] == 0
    assert decision(run, "c001")["outcome"] == "flagged" and state(run)["round"] == 1
    assert explore.base_record(run)["mode"] == "fresh"
    assert f"Run here: {passes} pass(es)" in (run / "report" / "summary.md").read_text()


def test_continue_runs_more_rounds_in_a_fresh_process_and_raises_the_cap(tree):
    assert explore_proc("start", *start_args(tree)).returncode == 0
    run = run_dir(tree)
    cap = state(run)["run_cap_usd"]
    done = explore_proc("continue", "--run", str(run), "--rounds", "2", "--budget-usd", str(cap + 100))
    assert done.returncode == 0, done.stderr
    st = state(run)
    assert st["round"] == 3 and st["run_cap_usd"] == cap + 100 and len(st["cap_raises"]) == 1
    assert [read_json(run / "candidates" / c / "meta.json")["round"] for c in ("c001", "c002", "c003")] == [1, 2, 3]
    report = run / "report"
    assert all((report / f"round-{n}.md").is_file() for n in (1, 2, 3))
    summary = (report / "summary.md").read_text()
    assert all(f"| {n} | c00{n} (v00{n}-" in summary for n in (1, 2, 3)) and f"-> ${cap + 100:,.2f}" in summary
    assert "round 2 built on it" in (report / "round-1.md").read_text()
    lower = explore_proc("continue", "--run", str(run), "--rounds", "0", "--budget-usd", str(cap))
    assert lower.returncode == 2 and "only raised" in lower.stderr


def test_a_kill_mid_round_is_resumed_by_continue(tree, tmp_path):
    kill = tmp_path / "kill.yaml"
    kill.write_text(yaml.safe_dump({**yaml.safe_load(explore.SMOKE_SCENARIO.read_text()),
                                    "kill_host_at": "canary:before_marker"}))
    done = explore_proc("start", *start_args(tree), scenario=kill)
    assert done.returncode == -9, (done.returncode, done.stderr)
    run = run_dir(tree)
    meta = read_json(run / "candidates" / "c001" / "meta.json")
    assert meta["stage"] == "canary" and not (run / "candidates" / "c001" / "decision.json").exists()
    resumed = explore_proc("continue", "--run", str(run), "--rounds", "0")
    assert resumed.returncode == 0, resumed.stderr
    assert decision(run, "c001")["outcome"] == "flagged" and state(run)["current"] is None
    assert "accepted (flagged)" in (run / "report" / "round-1.md").read_text()


def test_a_kill_in_the_base_pass_is_resumed_by_continue(tree, tmp_path):
    kill = tmp_path / "kill.yaml"
    kill.write_text(yaml.safe_dump({**yaml.safe_load(explore.SMOKE_SCENARIO.read_text()),
                                    "kill_host_at": "noise:split:after_marker"}))
    assert explore_proc("start", *start_args(tree, "--base-passes", "2"), scenario=kill).returncode == -9
    run = run_dir(tree)
    assert not (run / "task_classes.json").exists()
    resumed = explore_proc("continue", "--run", str(run), "--rounds", "1")
    assert resumed.returncode == 0, resumed.stderr
    assert read_json(run / "task_classes.json")["passes"] == 2 and decision(run, "c001")["outcome"] == "flagged"


REAL = ("--model", "local/qwen-team", "--api-base", "http://127.0.0.1:8101/v1")  # a team on a model server


def built(*flags: str) -> tuple[dict, list[str]]:
    """`build_config` for `start --dataset x <flags>` on the fixture-20 dataset."""
    dataset = explore.dataset_file.load(DATASET)
    base = yaml.safe_load(explore.DEFAULT_CONFIG.read_text())
    args = explore.parser().parse_args(["start", "--dataset", "x", *flags])
    return explore.build_config(base, args, dataset, "decorum/evolver_silo/splits/x.json", "20261201-223015")


def test_the_config_of_an_explore_run():
    args = explore.parser().parse_args(["start", "--dataset", "x"])
    assert args.version == evolve.DEFAULT_BASE_VERSION  # the Silo base by default
    assert (args.arm, args.thinking, args.backend, args.proposer) == ("both", "on", "local", "codex")
    cfg, warnings = built(*REAL, "--parallel", "6", "--trial-cost-usd", "2", "--rounds", "2", "--base-passes", "2")
    assert warnings == [] and "allow_shared_trial_key" not in cfg["proposer"]  # a local team shares no key
    assert cfg["run"]["kind"] == "explore" and cfg["run"]["slug"] == "fixture-20-12012230"
    assert cfg["eval"]["mode"] == "silo" and cfg["surface"] == {"arm": "both"}
    assert cfg["datasets"] == {"evolve": "decorum/evolver_silo/splits/x.json"}
    assert cfg["trials"] == {"manager_model": "local/qwen-team", "worker_model": "local/qwen-team",
                             "manager_thinking": "on", "worker_thinking": "on",
                             "api_base": "http://127.0.0.1:8101/v1"}
    assert cfg["noise"]["passes"] == 2
    ev = cfg["eval"]
    # the sentinels run all at once beside the full pass (they only monitor)
    assert (ev["concurrency_full"], ev["concurrency_sentinel"], ev["concurrency_small"], ev["concurrency_total"]) == \
        (6, 5, 3, 11)
    caps = cfg["budget"]["stage_caps_usd"]
    assert (caps["canary"], caps["full"], caps["sentinel"], caps["noise"]) == (9.0, 60.0, 15.0, 120.0)
    # base 2 x 20 team runs, then 2 rounds of (20 + 5 + 3) runs (no canary by default, no fresh pass in an explore
    # run) and two $10 proposer turns, at an assumed $2 a run: 80 + 2 x 76 = 232, rounded up to 240
    assert cfg["budget"]["run_usd"] == 240.0 and cfg["budget"]["rounds_usd"] == 2400.0
    p = cfg["proposer"]
    assert (p["kind"], p["cli"], p["model"], p["key_env"], p["container_image"], p["fallback_cost_usd"]) == \
        ("claude_code", "codex", "gpt-6.2-sol", "OPENAI_API_KEY", "decorum-proposer-silo:latest", 10.0)
    assert evolve.validate_config(cfg) == []
    # the assumed cost of a team run only sizes the caps: by default 10 cents
    assert built(*REAL)[0]["eval"]["fallback_trial_cost_usd"] == explore.DEFAULT_TRIAL_COST_USD == 0.10


def test_the_team_flags_become_the_trials_block_and_the_launchers_variables(tmp_path):
    """One model for every agent of a team (`--model`, `--thinking`), and each team flag as the key of the run's
    `trials` block that `proposer.trial_env` turns into the launcher's variable; `--arm` and `--trial-timeout-sec`
    go to `surface.arm` and `eval.trial_wall_clock_sec`."""
    cfg, _ = built("--model", "local/qwen-team", "--thinking", "off", "--api-base", "http://a/v1,http://b/v1",
                   "--max-rounds", "30", "--temperature", "1.0", "--top-p", "0.95", "--top-k", "20", "--max-tokens",
                   "8192", "--context-limit", "17408", "--agent-threads", "1", "--extra-body", '{"seed": 7}',
                   "--runs-per-endpoint", "4,6", "--slots-dir", "/work/runs/.slots", "--usd-per-mtok-in", "0.1",
                   "--usd-per-mtok-out", "0.5", "--tasks-dir", str(tmp_path / "tasks"), "--silo-bench-dir",
                   str(tmp_path / "silo"), "--python", "/work/venv/bin/python", "--arm", "rules",
                   "--trial-timeout-sec", "900", "--proposer", "fake")
    assert cfg["surface"] == {"arm": "rules"} and cfg["eval"]["trial_wall_clock_sec"] == 900.0
    assert cfg["trials"] == {
        "manager_model": "local/qwen-team", "worker_model": "local/qwen-team", "manager_thinking": "off",
        "worker_thinking": "off", "api_base": "http://a/v1,http://b/v1", "max_rounds": 30, "temperature": 1.0,
        "top_p": 0.95, "top_k": 20, "max_tokens": 8192, "context_limit": 17408, "agent_threads": 1,
        "extra_body": '{"seed": 7}', "runs_per_endpoint": "4,6", "slots_dir": "/work/runs/.slots",
        "usd_per_mtok_in": 0.1, "usd_per_mtok_out": 0.5, "tasks_dir": str((tmp_path / "tasks").resolve()),
        "silo_bench_dir": str((tmp_path / "silo").resolve()), "python": "/work/venv/bin/python"}
    assert evolve.validate_config(cfg) == []
    env = proposer_lib.trial_env(cfg["trials"])
    assert (env["AUTHORITY_MODEL"], env["WORKER_MODEL"], env["AUTHORITY_THINKING"], env["WORKER_THINKING"]) == \
        ("local/qwen-team", "local/qwen-team", "off", "off")
    assert (env["SILO_API_BASE"], env["SILO_MAX_ROUNDS"], env["SILO_RUNS_PER_ENDPOINT"], env["SILO_PYTHON"]) == \
        ("http://a/v1,http://b/v1", "30", "4,6", "/work/venv/bin/python")
    assert set(explore.TRIAL_FLAGS) <= set(proposer_lib.TRIAL_SETTINGS)
    for arm in ("rules", "topology", "both"):
        assert built(*REAL, "--arm", arm)[0]["surface"]["arm"] == arm


def test_the_team_needs_a_model_and_a_real_model_a_server(monkeypatch):
    """`--model` is needed on a real backend; a real model needs `--api-base` (or SILO_API_BASE); the scripted
    stand-in and the fake backend need neither. The flags of the other arms are gone."""
    monkeypatch.delenv("SILO_API_BASE", raising=False)
    with pytest.raises(explore.ExploreError, match="--model is needed"):
        built()
    with pytest.raises(explore.ExploreError, match="--api-base is needed"):
        built("--model", "local/qwen-team")
    monkeypatch.setenv("SILO_API_BASE", "http://env-host/v1")
    assert built("--model", "local/qwen-team")[0]["trials"]["api_base"] == "http://env-host/v1"
    monkeypatch.delenv("SILO_API_BASE")
    scripted = built("--model", "scripted/scripted", "--scripted-pass-rate", "0.55", "--proposer", "fake")[0]
    assert scripted["trials"]["manager_model"] == "scripted/scripted" and "api_base" not in scripted["trials"]
    assert scripted["trials"]["scripted_pass_rate"] == 0.55 and evolve.validate_config(scripted) == []
    fake = built("--backend", "fake", "--proposer", "fake")[0]
    assert fake["trials"]["manager_model"] == fake["trials"]["worker_model"] == explore.FAKE_MODEL == "local/fake-team"
    assert explore.BACKENDS == ("local", "fake")
    for gone in (["--manager-model", "local/x"], ["--worker-model", "local/x"], ["--lead-model", "local/x"],
                 ["--subagent-thinking", "low"], ["--backend", "prime"], ["--thinking", "high"], ["--arm", "prompt"]):
        with pytest.raises(SystemExit):
            explore.parser().parse_args(["start", "--dataset", "x", *gone])


def test_a_team_on_the_proposers_provider_gets_a_warning_and_no_shared_key_flag():
    """The team's key is always SILO_API_KEY, never the proposer's variable, so no model sets
    `proposer.allow_shared_trial_key`. A team on OpenAI beside the Codex proposer gets a warning that the two need
    two keys (a session whose key equals the team's is refused, `test_e4_codex.py`); a fake proposer gets none."""
    cfg, warnings = built("--model", "openai/gpt-6-luna", "--api-base", "https://api.openai.com/v1")
    assert "allow_shared_trial_key" not in cfg["proposer"]
    assert len(warnings) == 1 and "openai/gpt-6-luna" in warnings[0] and "SILO_API_KEY" in warnings[0] \
        and "OPENAI_API_KEY" in warnings[0] and "two keys" in warnings[0]
    assert evolve.validate_config(cfg) == []
    assert explore.provider_key("openai/gpt-6-luna") == explore.provider_key("local/x") == "SILO_API_KEY"
    cfg, warnings = built("--model", "openai/gpt-6-luna", "--api-base", "https://api.openai.com/v1", "--proposer",
                          "fake")
    assert warnings == [] and "allow_shared_trial_key" not in cfg["proposer"]


def test_another_proposer_model_needs_its_prices_unless_they_are_known():
    """`--proposer-model`: a model whose prices the table holds (gpt-6-luna) needs no price flag; another model
    needs `--proposer-usd-in` and `--proposer-usd-out` (the cache prices default to the input price)."""
    p = built(*REAL, "--proposer-model", "gpt-6-luna")[0]["proposer"]
    assert p["model"] == "gpt-6-luna" and p["prices"]["gpt-6-luna"] == explore.replay.CODEX["prices"]["gpt-6-luna"]
    assert p["prices"]["gpt-6-luna"]["input"] == 0.10 and "gpt-6.2-sol" in p["prices"]
    with pytest.raises(explore.ExploreError, match="its prices are not known"):
        built(*REAL, "--proposer-model", "gpt-9-nova")
    with pytest.raises(explore.ExploreError, match="its prices are not known"):
        built(*REAL, "--proposer-model", "gpt-9-nova", "--proposer-usd-in", "1.5")
    p = built(*REAL, "--proposer-model", "gpt-9-nova", "--proposer-usd-in", "1.5", "--proposer-usd-out", "6")[0]["proposer"]
    assert p["prices"]["gpt-9-nova"] == {"input": 1.5, "output": 6.0, "cache_read": 1.5, "cache_write": 1.5}
    p = built(*REAL, "--proposer-model", "gpt-9-nova", "--proposer-usd-in", "1.5", "--proposer-usd-out", "6",
              "--proposer-usd-cache-read", "0.15", "--proposer-usd-cache-write", "3")[0]["proposer"]
    assert p["prices"]["gpt-9-nova"] == {"input": 1.5, "output": 6.0, "cache_read": 0.15, "cache_write": 3.0}
    assert built("--backend", "fake", "--proposer", "fake", "--proposer-model", "gpt-9-nova")[0]["proposer"]["model"] \
        == "fake-proposer"  # a fake proposer has no model to choose


def test_a_dataset_name_resolves_under_this_arms_splits_and_a_version_name_under_its_versions(tree, tmp_path,
                                                                                              monkeypatch):
    """`--dataset`: a file path, else a name under `decorum/evolver_silo/splits/` (with or without `.json`);
    `--version`: a name under `decorum/evolver_silo/versions/`, or the path of a Silo version folder. (A relative
    path is tried against the working directory first, so the test stands outside every checkout.)"""
    monkeypatch.chdir(tmp_path)
    splits = tree / paths.SPLITS_REL
    assert explore.resolve_dataset(tree, "evolve-20") == (splits / "evolve-20.json").resolve()
    assert explore.resolve_dataset(tree, "evolve-20.json") == (splits / "evolve-20.json").resolve()
    assert explore.resolve_dataset(tree, str(DATASET)) == DATASET.resolve()
    assert explore.resolve_dataset(tree, "decorum/evolver_silo/splits/test-30.json") == (splits / "test-30.json").resolve()
    with pytest.raises(explore.ExploreError, match="no decorum/evolver_silo/splits/hard-20.json"):
        explore.resolve_dataset(tree, "hard-20")
    (tree / "base_forum" / "tasks" / "datasets").mkdir(parents=True)  # where the other arms keep their datasets
    shutil.copy(DATASET, tree / "base_forum" / "tasks" / "datasets" / "hard-20.json")
    with pytest.raises(explore.ExploreError):
        explore.resolve_dataset(tree, "hard-20")
    assert explore.dataset_value(tree, splits / "evolve-20.json") == "decorum/evolver_silo/splits/evolve-20.json"
    assert explore.dataset_value(tree, tmp_path / "elsewhere.json") == str((tmp_path / "elsewhere.json").resolve())
    base = tree / paths.VERSIONS_REL / BASE_VERSION
    assert explore.resolve_version(tree, BASE_VERSION) == base.resolve()
    assert explore.resolve_version(tree, f"{paths.VERSIONS_REL}/{BASE_VERSION}") == base.resolve()
    kernel_version = tree / "decorum" / "versions" / "v000-base"  # a kernel version folder is not a Silo version
    kernel_version.mkdir(parents=True)
    (kernel_version / "manifest.json").write_text("{}")
    (kernel_version / "rulebook.yaml").write_text("forum: {}\n")
    for name in ("v000-base", "decorum/versions/v000-base", "v009-missing"):
        with pytest.raises(explore.ExploreError, match="no Silo version folder"):
            explore.resolve_version(tree, name)


def test_the_runs_paths_reach_the_loops_own_environment(tmp_path, monkeypatch):
    """`--tasks-dir`, `--silo-bench-dir` and `--python` (a run's `trials` block) become SILO_TASKS_DIR, SILO_BENCH_DIR
    and SILO_PYTHON of the process that drives the loop, unless the environment already names them."""
    for name in ("SILO_TASKS_DIR", "SILO_BENCH_DIR", "SILO_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SILO_PYTHON", "/operator/python")
    run = tmp_path / "run"
    run.mkdir()
    (run / "config.yaml").write_text(yaml.safe_dump({"trials": {"tasks_dir": "/work/tasks", "python": "/run/python",
                                                              "silo_bench_dir": "/work/silo-bench"}}))
    explore.apply_run_paths(run)
    assert (os.environ["SILO_TASKS_DIR"], os.environ["SILO_BENCH_DIR"], os.environ["SILO_PYTHON"]) == \
        ("/work/tasks", "/work/silo-bench", "/operator/python")
    for name in ("SILO_TASKS_DIR", "SILO_BENCH_DIR"):
        monkeypatch.delenv(name)  # set by the call, not through monkeypatch: taken back here
    explore.apply_run_paths(tmp_path / "no-such-run")  # a run without a readable configuration changes nothing
    assert "SILO_TASKS_DIR" not in os.environ


# --------------------------------------------------------------------------------------------- the scripts
def script_env(tmp_path: Path) -> dict:
    """`uv` off the PATH, so the scripts fall back to `python3`: this interpreter (it has pyyaml and jsonschema)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "python3").symlink_to(sys.executable)
    node = shutil.which("node")
    path = [str(bin_dir)] + ([str(Path(node).parent)] if node else []) + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return {**env(), "PATH": os.pathsep.join(path)}


@pytest.mark.parametrize("script, words", [
    ("evolve-start.sh", ["--base-results", "--trial-cost-usd", "--model", "--api-base", "--thinking", "--arm",
                         "--max-rounds", "--runs-per-endpoint", "--silo-bench-dir", "--backend", "--proposer",
                         "--proposer-model", "--budget-usd", "--parallel", "scripted/scripted"]),
    ("evolve-continue.sh", ["--run", "--rounds", "--budget-usd", "--release-hold"]),
])
def test_help_of_the_scripts(tmp_path, script, words):
    done = subprocess.run([str(EVOLVER / script), "--help"], capture_output=True, text=True, env=script_env(tmp_path),
                          timeout=120)
    assert done.returncode == 0, done.stderr
    assert all(w in done.stdout for w in words), done.stdout
    assert not any(w in done.stdout for w in ("--lead-model", "--manager-model", "--worker-model", "prime", "lead mode",
                                              "UNKNOWN"))


def test_smoke_both_scripts_end_to_end_on_the_fakes(tree, tmp_path):
    """The real commands, free: evolve-start.sh (fresh base, round 1) then evolve-continue.sh (round 2)."""
    e = script_env(tmp_path)
    run = run_dir(tree)
    done = subprocess.run([str(EVOLVER / "evolve-start.sh"), *start_args(tree)], capture_output=True, text=True,
                          env=e, timeout=600)
    assert done.returncode == 0, done.stderr
    assert "using decorum/evolver_silo/loop/fake/scenarios/explore_smoke.yaml" in done.stdout
    # progress while a call runs (done/planned, passed, cost) and one scoreboard line per finished round
    assert re.search(r"^r1 c001 full-1: \d+/20 done, \d+ passed \(\d+%\), \$\d+\.\d\d so far$", done.stdout, re.M)
    assert re.search(r"^round 1: c001 [\d.]+/\d+ \(\d+%\) vs parent c000 [\d.]+/\d+ \(\d+%\), \S+ \| base [\d.]+/20 "
                     r"\(\d+%\) \| best so far c\d{3} [\d.]+/20 \(\d+%\) \| spent \$\d+\.\d\d \| sentinels ok$", done.stdout, re.M), done.stdout
    assert f"continue: {explore.continue_command(run)}" in done.stdout
    again = subprocess.run([str(EVOLVER / "evolve-continue.sh"), "--run", str(run), "--rounds", "1"],
                           capture_output=True, text=True, env=e, timeout=600)
    assert again.returncode == 0, again.stderr
    assert state(run)["round"] == 2 and (run / "report" / "round-2.md").is_file()


def _git_tree(tmp_path: Path) -> Path:
    tree = tmp_path / "checkout"
    for rel in ("docs/notes.md", "decorum/evolver_silo/versions/v000-silo-base/rulebook.py",
                "decorum/evolver_silo/loop/x.py", "decorum/evolver/check.sh"):
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text("one\n")
    g = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PATH": os.environ["PATH"]}
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(tree), *cmd], check=True, env=g)
    return tree


def test_a_clean_copy_of_a_commit_and_why_this_arm_makes_none_for_stage_0(tmp_path, stand_in_silo_bench):
    """`backend.clean_tree` (kept for the callers): uncommitted and untracked work in the main checkout is not in
    the copy, which is reused while clean and rebuilt when anything in it changed. This arm makes no such copy for
    stage 0 (`evolve._gate_tree` is None): its check runs the bridge in the Silo-Bench checkout on the host's own
    copy of the child and reads nothing of this tree, and never phase 1's check.sh."""
    from loop import backend
    tree = _git_tree(tmp_path)
    commit = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (tree / "docs/notes.md").write_text("local work\n")
    (tree / "dataset_selection").mkdir()
    (tree / "dataset_selection/README.md").write_text("untracked\n")
    gate = backend.clean_tree(tree, commit, tmp_path / "work" / "gate-trees" / "explore-x")
    assert (gate / "docs/notes.md").read_text() == "one\n" and not (gate / "dataset_selection").exists()
    status = subprocess.run(["git", "-C", str(gate), "status", "--porcelain", "--untracked-files=all"],
                            capture_output=True, text=True)
    assert status.returncode == 0 and status.stdout == ""
    marker = gate / ".git" / "reused"
    marker.write_text("x")
    assert backend.clean_tree(tree, commit, gate) == gate and marker.exists()  # clean: reused
    (gate / "stray.txt").write_text("x")
    backend.clean_tree(tree, commit, gate)  # changed: rebuilt
    assert not (gate / "stray.txt").exists() and not marker.exists()
    with pytest.raises(RuntimeError, match="could not be made"):
        backend.clean_tree(tree, "0" * 40, tmp_path / "work" / "gate-trees" / "bad")
    run = tree / "decorum" / "evolver_silo" / "runs" / "explore-x"
    cfg = {"run": {"kind": "explore"}, "workspace": {"root": str(tmp_path / "work")}}
    assert evolve._gate_tree(run, cfg, {"harness_commit": commit}) is None
    assert not (tmp_path / "work" / "gate-trees" / "explore-x-2").exists()
    commands = backend.ScriptCommands(tree, gate_tree=gate)  # kept for the callers; the check needs no clean copy
    assert commands.gate_tree == gate.resolve() and backend.ScriptCommands(tree).gate_tree == tree.resolve()
    check = commands.check_command(tmp_path / "v", tmp_path / "out")
    assert check == [sys.executable, "-m", "src.decorum_bridge", "check", str((tmp_path / "v").resolve()), "--out",
                     str((tmp_path / "out").resolve())]
    assert backend.ScriptCommands(tree, smoke=False).check_command(tmp_path / "v", tmp_path / "out")[-1] == "--no-smoke"
    assert not any("check.sh" in part or "main.ts" in part or str(tree) in part for part in check)


def test_continue_counts_a_round_left_half_done_as_one_of_its_rounds(tree, tmp_path):
    kill = tmp_path / "kill.yaml"
    kill.write_text(yaml.safe_dump({**yaml.safe_load(explore.SMOKE_SCENARIO.read_text()),
                                    "kill_host_at": "canary:before_marker"}))
    assert explore_proc("start", *start_args(tree), scenario=kill).returncode == -9
    run = run_dir(tree)
    assert state(run)["current"] == "c001"
    resumed = explore_proc("continue", "--run", str(run), "--rounds", "1")
    assert resumed.returncode == 0, resumed.stderr
    assert decision(run, "c001")["outcome"] == "flagged" and state(run)["round"] == 1
    assert not (run / "candidates" / "c002").exists()
    assert str(explore.EVOLVER / "evolve-continue.sh") in resumed.stdout  # the printed command has full paths


def test_continue_refuses_rounds_the_cap_cannot_cover_before_anything_is_spent(tree):
    # an assumed $1.65 a team run (this arm's default, 10 cents, makes a default cap that covers 4 attempts)
    assert explore_proc("start", *start_args(tree, "--trial-cost-usd", "1.65")).returncode == 0
    run = run_dir(tree)
    spent = read_json(run / "spend.json")
    refused = explore_proc("continue", "--run", str(run), "--rounds", "1", "--full-attempts", "4")
    assert refused.returncode == 2, (refused.stdout, refused.stderr)
    assert "r2 c002" not in refused.stdout  # refused before the round's select
    assert "Nothing was started" in refused.stderr and "--budget-usd" in refused.stderr
    assert not (run / "candidates" / "c002").exists() and read_json(run / "spend.json") == spent
    suggest = re.search(r"--budget-usd (\d+)", refused.stderr).group(1)
    done = explore_proc("continue", "--run", str(run), "--rounds", "1", "--budget-usd", suggest)
    assert done.returncode == 0, done.stderr
    # the full pass of 4 attempts and the parent's sentinels share the money left: no void on the budget
    assert decision(run, "c002")["outcome"] == "flagged", decision(run, "c002")


def test_a_new_explore_run_has_no_canary_unless_asked(tree):
    done = explore_proc("start", "--version", BASE_VERSION, "--dataset", str(DATASET), "--backend", "fake",
                        "--proposer", "fake", "--out", str(run_dir(tree)), "--workspace-root", str(tree.parent / "ws"))
    assert done.returncode == 0, done.stderr
    run = run_dir(tree)
    assert read_json(run / "host" / "explore" / "settings.json")["canary"] is False
    assert "stage0 -> full" in done.stdout and not (run / "host" / "c001" / "eval" / "canary-1").exists()
