"""`loop/explore.py` (`evolve-start.sh`, `evolve-continue.sh`): the owner's explore runs, end to end on the fakes.

Free: the fake backend and the fake proposer (`loop/fake/`, the smoke scenario `explore_smoke.yaml`: the base never
passes the first two fixture-20 tasks), in the temporary tree of the E1 tests (`e1_support.make_tree`). Imported base
trials are made at test time from the contract fixture `trial-decisions` (as `test_replay.py` does). `start` and
`continue` run as subprocesses (so a fault point can kill one, and `continue` is a fresh process); the two shell
scripts run once each with `uv` hidden, so they fall back to this interpreter.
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

from conftest import EVOLVER, FIXTURES, LOOP_FIXTURES
from e1_support import make_tree
from loop import evolve, explore, hashes, workspace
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
    return tree / "decorum" / "evolver" / "runs" / name


def env(scenario: Path | None = None) -> dict:
    e = {**os.environ, "SWEPRO_DIR": SWEPRO, "PYTHONDONTWRITEBYTECODE": "1"}
    e.pop(explore.SCENARIO_ENV, None)
    if scenario is not None:
        e[explore.SCENARIO_ENV] = str(scenario)
    return e


# The contract fixture trials ran Kimi at max/high; importing them needs these trial settings (the defaults are Luna
# at low).
KIMI_ARGS = ("--manager-model", "moonshotai/kimi-k3", "--worker-model", "moonshotai/kimi-k2.7-code",
             "--manager-thinking", "max", "--worker-thinking", "high")


def start_args(tree: Path, *extra: str, out: str = "explore-t1") -> list[str]:
    """The tests exercise the canary unless they ask for `--no-canary` (a new explore run's default is no canary)."""
    canary = [] if "--no-canary" in extra or "--canary" in extra else ["--canary"]
    return ["--version", "v000-base", "--dataset", str(DATASET), "--backend", "fake", "--proposer", "fake",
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
    """A trial folder of `task` with `reward`, from the contract fixture, naming the version of `version_sha`."""
    shutil.copytree(FIXTURES / "trial-decisions", folder)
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
    summary["version"] = {"name": "v000-base", "parent": None, "sha256": version_sha}
    summary["rules"].pop("task.verify", None)  # v000-base has no such rule (the fixture's v900 has)
    if models:
        summary["models"] = {**summary["models"], **models}
    if infra:
        summary.update(valid=False, validity="infra_invalid", infra_reason="model_api")
    summary_path.write_text(json.dumps(summary))
    return folder


def base_sha(tree: Path) -> str:
    return hashes.hash_version(tree / "decorum" / "versions" / "v000-base")


def make_job(root: Path, tree: Path, name: str = "base1-x", **kw) -> Path:
    """One phase-1 job folder with a trial per fixture-20 task (the NEVER tasks failed, the rest passed)."""
    job = root / name
    for i, task in enumerate(TASKS):
        make_trial(job / f"instance_t{i}__abc", task, int(task not in NEVER), base_sha(tree), **kw)
    return job


# ------------------------------------------------------------------------------------------------ the tests
def test_start_with_imported_base_runs_round_one_through_the_decision(tree, tmp_path):
    job = make_job(tmp_path / "jobs", tree)
    before = sorted(p.relative_to(job) for p in job.rglob("*"))
    done = explore_proc("start", *start_args(tree, "--base-results", str(job), *KIMI_ARGS))
    assert done.returncode == 0, done.stderr
    run = run_dir(tree)
    cfg = yaml.safe_load((run / "config.yaml").read_text())
    assert cfg["run"]["kind"] == "explore" and cfg["noise"]["passes"] == 1
    assert cfg["datasets"] == {"evolve": str(DATASET.resolve())}
    noise = read_json(run / "host" / "c000" / "eval" / "noise-1" / "results.json")
    assert noise["complete"] and len(noise["attempts"][0]["trials"]) == len(TASKS)
    assert read_json(run / "task_classes.json")["counts"] == {"always": 18, "never": 2, "flaky": 0, "unknown": 0}
    st = state(run)
    assert st["round"] == 1 and st["current"] is None
    assert decision(run, "c001")["outcome"] == "flagged"
    assert explore.base_record(run)["mode"] == "imported"
    assert sorted(p.relative_to(job) for p in job.rglob("*")) == before  # read in place, nothing written there
    report = run / "report"
    text = (report / "round-1.md").read_text()
    for part in ("# Round 1: c001", "accepted (flagged)", "## Parent chosen", "c000 (v000-base)", "```diff",
                 "+  task.verify: test_run", "## Stage 0", "## Canary", "## Full pass: child against parent",
                 "| never |", "## Decision", "Next round builds on"):
        assert part in text, part
    assert "+  task.verify: test_run" in (report / "round-1.diff").read_text()
    summary = (report / "summary.md").read_text()
    assert "Imported: 20 existing trial(s)" in summary and "| 1 | c001 (v001-" in summary
    assert "Current best version" in summary and "**c001 (v001-" in summary
    assert explore.continue_command(run) in summary and explore.continue_command(run) in done.stdout
    assert f"report: {report / 'summary.md'}" in done.stdout
    assert evolve.main(["status", "--run", str(run)]) == 0  # an evolve.py run like any other; layout ok


def test_imported_base_from_a_phase1_summary(tree, tmp_path):
    """The summary .md (its "Trial folders" list, as try-proposer.sh reads it) also imports; zero rounds."""
    job = make_job(tmp_path / "jobs", tree)
    summary = tmp_path / "summary.md"
    summary.write_text("# base-1\n\n## Trial folders\n\n" + "\n".join(
        f"- {job}/instance_t{i}__abc" for i in range(len(TASKS))) + "\n")
    done = explore_proc("start", *start_args(tree, "--base-results", str(summary), "--rounds", "0", *KIMI_ARGS))
    assert done.returncode == 0, done.stderr
    run = run_dir(tree)
    assert (run / "task_classes.json").is_file() and state(run)["round"] == 0
    assert "## Rounds\n\n- none yet" in (run / "report" / "summary.md").read_text()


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


def test_imported_trials_of_other_models_are_refused(tree, tmp_path, capsys):
    """Kimi base trials for a Luna run: refused before the run folder exists."""
    job = make_job(tmp_path / "jobs", tree)
    code = explore.main(["start", *start_args(tree, "--base-results", str(job), "--manager-model",
                                              "openai/gpt-6-luna", "--worker-model", "openai/gpt-6-luna")])
    assert code == 2
    err = capsys.readouterr().err
    assert "ran other models" in err and "moonshotai/kimi-k3" in err and "openai/gpt-6-luna" in err
    assert not run_dir(tree).exists()
    other = make_job(tmp_path / "jobs2", tree, models={"manager": "openai/gpt-6-luna"})
    assert explore.main(["start", *start_args(tree, "--base-results", str(other), *KIMI_ARGS)]) == 2
    assert "ran other models" in capsys.readouterr().err and not run_dir(tree).exists()


def test_imported_trials_of_another_version_are_refused(tree, tmp_path, capsys):
    job = tmp_path / "jobs" / "j"
    for i, task in enumerate(TASKS):
        make_trial(job / f"t{i}", task, 1, "0" * 64)
    assert explore.main(["start", *start_args(tree, "--base-results", str(job), *KIMI_ARGS)]) == 2
    assert "not v000-base" in capsys.readouterr().err and not run_dir(tree).exists()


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


def test_the_config_of_an_explore_run():
    dataset = explore.dataset_file.load(DATASET)
    base = yaml.safe_load(explore.DEFAULT_CONFIG.read_text())
    args = explore.parser().parse_args(["start", "--version", "v000-base", "--dataset", "x", "--parallel", "6",
                                        "--trial-cost-usd", "2", "--rounds", "2", "--base-passes", "2"])
    cfg, warnings = explore.build_config(base, args, dataset, "base_forum/tasks/datasets/x.json", "20261201-223015")
    # the default trials (Luna) use the codex proposer's key: the shared-key flag is set, with a warning
    assert len(warnings) == 1 and "OPENAI_API_KEY" in warnings[0] and cfg["proposer"]["allow_shared_trial_key"] is True
    assert cfg["run"]["kind"] == "explore" and cfg["run"]["slug"] == "fixture-20-12012230"
    assert cfg["trials"] == explore.DEFAULT_TRIALS and cfg["noise"]["passes"] == 2
    ev = cfg["eval"]
    # the sentinels run all at once beside the full pass (they only monitor)
    assert (ev["concurrency_full"], ev["concurrency_sentinel"], ev["concurrency_small"], ev["concurrency_total"]) == \
        (6, 5, 3, 11)
    caps = cfg["budget"]["stage_caps_usd"]
    assert (caps["canary"], caps["full"], caps["sentinel"], caps["noise"]) == (9.0, 60.0, 15.0, 120.0)
    # base 2 x 20 trials, then 2 rounds of (20 + 5 + 3) trials (no canary by default, no fresh pass in an explore
    # run) and two $10 proposer turns, at $2 a trial: 80 + 2 x 76 = 232, rounded up to 240
    assert cfg["budget"]["run_usd"] == 240.0 and cfg["budget"]["rounds_usd"] == 2400.0
    p = cfg["proposer"]
    assert (p["kind"], p["cli"], p["model"], p["key_env"], p["container_image"], p["fallback_cost_usd"]) == \
        ("claude_code", "codex", "gpt-6.2-sol", "OPENAI_API_KEY", "decorum-proposer:latest", 10.0)
    assert evolve.validate_config(cfg) == []


def test_a_trial_model_on_the_proposer_key_sets_the_shared_key_flag_with_a_warning():
    dataset = explore.dataset_file.load(DATASET)
    base = yaml.safe_load(explore.DEFAULT_CONFIG.read_text())
    args = explore.parser().parse_args(["start", "--version", "v000-base", "--dataset", "x", "--manager-model",
                                        "openai/gpt-6-luna", "--worker-model", "openai/gpt-6-luna"])
    cfg, warnings = explore.build_config(base, args, dataset, "x/x.json", "20261201-223015")
    assert cfg["proposer"]["allow_shared_trial_key"] is True
    assert len(warnings) == 1 and "openai/gpt-6-luna" in warnings[0] and "OPENAI_API_KEY" in warnings[0]
    assert evolve.validate_config(cfg) == []
    fake = explore.parser().parse_args(["start", "--version", "v000-base", "--dataset", "x", "--proposer", "fake",
                                        "--manager-model", "openai/gpt-6-luna"])
    assert "allow_shared_trial_key" not in explore.build_config(base, fake, dataset, "x/x.json", "s-1")[0]["proposer"]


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
    ("evolve-start.sh", ["--base-results", "--trial-cost-usd", "UNKNOWN", "--manager-model", "--backend",
                         "--proposer", "--budget-usd", "--parallel"]),
    ("evolve-continue.sh", ["--run", "--rounds", "--budget-usd", "--release-hold"]),
])
def test_help_of_the_scripts(tmp_path, script, words):
    done = subprocess.run([str(EVOLVER / script), "--help"], capture_output=True, text=True, env=script_env(tmp_path),
                          timeout=120)
    assert done.returncode == 0, done.stderr
    assert all(w in done.stdout for w in words), done.stdout


def test_smoke_both_scripts_end_to_end_on_the_fakes(tree, tmp_path):
    """The real commands, free: evolve-start.sh (fresh base, round 1) then evolve-continue.sh (round 2)."""
    e = script_env(tmp_path)
    run = run_dir(tree)
    done = subprocess.run([str(EVOLVER / "evolve-start.sh"), *start_args(tree)], capture_output=True, text=True,
                          env=e, timeout=600)
    assert done.returncode == 0, done.stderr
    assert "using decorum/evolver/loop/fake/scenarios/explore_smoke.yaml" in done.stdout
    # progress while a call runs (done/planned, passed, cost) and one scoreboard line per finished round
    assert re.search(r"^r1 c001 full-1: \d+/20 done, \d+ passed \(\d+%\), \$\d+\.\d\d so far$", done.stdout, re.M)
    assert re.search(r"^round 1: c001 [\d.]+/\d+ \(\d+%\) vs parent c000 [\d.]+/\d+ \(\d+%\), \S+ \| base [\d.]+/20 "
                     r"\(\d+%\) \| best so far c\d{3} [\d.]+/20 \(\d+%\) \| spent \$\d+\.\d\d \| sentinels ok$", done.stdout, re.M), done.stdout
    assert f"continue: {explore.continue_command(run)}" in done.stdout
    again = subprocess.run([str(EVOLVER / "evolve-continue.sh"), "--run", str(run), "--rounds", "1"],
                           capture_output=True, text=True, env=e, timeout=600)
    assert again.returncode == 0, again.stderr
    assert state(run)["round"] == 2 and (run / "report" / "round-2.md").is_file()


@pytest.mark.needs_phase1_jobs
def test_phase1_base1_summary_imports_for_kimi_and_is_refused_for_luna():
    """The real base-1 summary (read in place): one trial per hard-20 task, Kimi's models, v000-base; a run on the
    default trials (Luna, low) refuses them."""
    dataset = explore.dataset_file.load(explore.replay.DEFAULT_DATASET)
    trials = explore.select_base_trials([str(explore.replay.DEFAULT_SUMMARY)], dataset.tasks, None)
    assert len(trials) == 20 and len({t.task for t in trials}) == 20
    kimi = {"manager_model": "moonshotai/kimi-k3", "worker_model": "moonshotai/kimi-k2.7-code",
            "manager_thinking": "max", "worker_thinking": "high"}
    explore.check_trial_models(trials, kimi)
    explore.check_trial_version(trials, EVOLVER.parent / "versions" / "v000-base")
    with pytest.raises(explore.ExploreError, match="ran other models"):
        explore.check_trial_models(trials, explore.DEFAULT_TRIALS)


def _git_tree(tmp_path: Path) -> Path:
    tree = tmp_path / "checkout"
    for rel in ("docs/notes.md", "decorum/versions/v000-base/rulebook.yaml", "decorum/evolver/loop/x.py",
                "decorum/evolver/check.sh"):
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text("one\n")
    g = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PATH": os.environ["PATH"]}
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(tree), *cmd], check=True, env=g)
    return tree


def test_the_gate_runs_on_a_clean_copy_of_the_runs_commit_whatever_the_checkout_holds(tmp_path):
    """An explore run's stage 0 gate runs check.sh in `backend.clean_tree`: uncommitted and untracked work in the main
    checkout is not there, the copy is reused while clean and rebuilt when anything in it changed."""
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
    commands = backend.ScriptCommands(tree, gate_tree=gate)
    assert commands.check_command(tmp_path / "v", tmp_path / "out")[0] == str(gate.resolve() / "decorum/evolver/check.sh")
    assert backend.ScriptCommands(tree).check_command(tmp_path / "v", tmp_path / "out")[0] == \
        str(tree.resolve() / "decorum/evolver/check.sh")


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
    assert explore_proc("start", *start_args(tree)).returncode == 0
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
    done = explore_proc("start", "--version", "v000-base", "--dataset", str(DATASET), "--backend", "fake",
                        "--proposer", "fake", "--out", str(run_dir(tree)), "--workspace-root", str(tree.parent / "ws"))
    assert done.returncode == 0, done.stderr
    run = run_dir(tree)
    assert read_json(run / "host" / "explore" / "settings.json")["canary"] is False
    assert "stage0 -> full" in done.stdout and not (run / "host" / "c001" / "eval" / "canary-1").exists()
