"""`loop/replay.py` (`try-proposer.sh`): an earlier run's noise trials replayed into one proposer round, up to the
end of stage 0 (docs/PRDs/evolver-silo/PLAN.md section 8).

Free. The earlier run is a run of the fake backend in the E1 test tree (`e1_support.ready`: init and a complete
noise run; its trials are copies of the Silo fixture trial in the launcher's layout); the replay's stage 0 check is
the stand-in bridge's and its proposer the fake. The phase 1 pieces kept for explore.py's `--base-results`
(`select_trials`) are tested on trials made at test time from the contract fixture `trial-decisions`; the test of
the real base-1 trials reads phase 1's job folders in place (`needs_phase1_jobs`: deselected when they are not on
this machine) and copies nothing.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from conftest import EVOLVER, FIXTURES, LOOP_FIXTURES
from e1_support import ACTIVATION, BASE_VERSION, NEVER, NO_ACTIVATION, Env, config, ready
from loop import dataset_file, hashes, replay
from loop.archive import read_json

BASE_SHA = hashes.hash_version(EVOLVER.parent / "versions" / "v000-base")
FIXTURE_20 = read_json(LOOP_FIXTURES / "datasets" / "fixture-20.json")


def make_trial(folder: Path, task: str, reward: int) -> Path:
    """A trial folder of `task` with `reward`, from the contract fixture, naming `v000-base`."""
    shutil.copytree(FIXTURES / "trial-decisions", folder)
    for name in ("config.json", "result.json"):
        data = read_json(folder / name)
        config = data if name == "config.json" else data["config"]
        config["task"]["path"] = f"/work/jobs/.tasks/{task}"
        (folder / name).write_text(json.dumps(data))
    (folder / "verifier" / "reward.json").write_text(json.dumps({"reward": float(reward)}))
    summary_path = folder / "agent" / "decorum" / "summary.json"
    summary = read_json(summary_path)
    summary["version"] = {"name": "v000-base", "parent": None, "sha256": BASE_SHA}
    summary["rules"].pop("task.verify", None)  # v000-base has no such rule (the fixture's v900 has)
    summary_path.write_text(json.dumps(summary))
    return folder


def make_dataset(path: Path, tasks: list[str]) -> Path:
    data = {k: FIXTURE_20[k] for k in ("schema_version", "benchmark", "description", "how", "created_at")}
    data.update(name=path.stem, tasks=tasks, hash=dataset_file.content_hash(FIXTURE_20["benchmark"], tasks),
                task_meta={t: FIXTURE_20["task_meta"][t] for t in tasks})
    path.write_text(json.dumps(data, indent=2))
    return path


def make_phase1(tmp: Path, rewards: dict[str, int]) -> tuple[Path, Path]:
    """Phase 1's layout in miniature: job `base1-x` (first task) and `base1-x-resume-1` (the rest), and a summary
    with the per-task table and the "Trial folders" list."""
    jobs = tmp / "jobs"
    rows, lines = [], []
    for i, (task, reward) in enumerate(rewards.items()):
        job = "base1-x" if i == 0 else "base1-x-resume-1"
        trial = make_trial(jobs / job / f"instance_t{i}__abc", task, reward)
        rows.append(f"| {i + 1} | {task[len('instance_'):][:40]} | py | {reward}.00 | valid | manager_done | 1.00 | "
                    f"{job} | 1.00 | 1.00 |")
        lines.append(f"- /phase1/jobs/{job}/{trial.name}")
    summary = tmp / "summary.md"
    summary.write_text("# base-1\n\n| # | task | lang | r | v | e | c | job / trial | b0 | b0c |\n|---|\n"
                       + "\n".join(rows) + "\n\n## Trial folders\n\n" + "\n".join(lines) + "\n")
    return jobs, summary


def args_for(tmp: Path, jobs: Path, summary: Path, dataset: Path, *extra: str):
    return replay.parser().parse_args(["--proposer", "fake", "--summary", str(summary), "--jobs-dir", str(jobs),
                                       "--dataset", str(dataset), "--out", str(tmp / "runs" / "t1"),
                                       "--workspace-root", str(tmp / "ws"),
                                       "--swepro-dir", str(LOOP_FIXTURES / "swebench-pro"), *extra])


def digest(run_dir: Path) -> dict[str, str]:
    """Every file of a run folder by its SHA-256: the earlier run must come out of a replay unchanged."""
    return {str(f.relative_to(run_dir)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(run_dir.rglob("*")) if f.is_file()}


def outcomes(results: dict) -> list[tuple]:
    return sorted((a["attempt"], t["task"], t["outcome"], t["reward"], t["validity"]) for a in results["attempts"]
                  for t in a["trials"])


def replay_args(env, tmp_path: Path, *extra: str):
    return replay.parser().parse_args(["--run", str(env.run_dir), "--proposer", "fake",
                                       "--out", str(env.tree / "decorum" / "evolver_silo" / "runs" / "replay" / "t1"),
                                       "--workspace-root", str(tmp_path / "replay-ws"), *extra])


@pytest.fixture
def earlier(tmp_path, monkeypatch, stand_in_silo_bench):
    """An earlier run on the fake backend after init and its noise run (2 passes of fixture-20; the base never
    passes the first two tasks)."""
    return ready(tmp_path, monkeypatch)


def test_the_earlier_runs_noise_trials_become_the_replays_noise_run_and_round_1_reaches_the_end_of_stage_0(
        earlier, tmp_path):
    before = digest(earlier.run_dir)
    report = replay.run_replay(replay_args(earlier, tmp_path), tree=earlier.tree)
    run = report.parent
    text = (report / "report.md").read_text()
    assert "stage 0 PASSED" in text and f"trials of `{earlier.run_dir.name}`" in text
    for call in ("noise-1", "noise-2"):  # the earlier run's calls, one for one, through collect.py's own checks
        mine = read_json(run / "host" / "c000" / "eval" / call / "results.json")
        theirs = read_json(earlier.run_dir / "host" / "c000" / "eval" / call / "results.json")
        assert outcomes(mine) == outcomes(theirs) and mine["complete"] is True
        assert (mine["models"], mine["thinking"]) == (theirs["models"], theirs["thinking"])
        assert mine["version_sha256"] == theirs["version_sha256"]
        assert all(Path(t["trial_dir"]).is_relative_to(run) for a in mine["attempts"] for t in a["trials"])
    assert read_json(run / "task_classes.json")["counts"] == read_json(earlier.run_dir / "task_classes.json")["counts"]
    meta = read_json(run / "candidates" / "c001" / "meta.json")
    assert meta["stage"] in ("canary", "full") and not (run / "candidates" / "c001" / "decision.json").exists()
    assert (run / "candidates" / "c001" / "proposal.md").is_file()
    entries = read_json(run / "spend.json")["entries"]
    assert {e["bucket"] for e in entries} == {"noise", "proposer"}  # no trial of round 1 ran
    noise = lambda es: sorted((e["usd"], e["source"]) for e in es if e["bucket"] == "noise")
    assert noise(entries) == noise(read_json(earlier.run_dir / "spend.json")["entries"])
    assert digest(earlier.run_dir) == before  # nothing of the earlier run is written


def test_an_earlier_run_without_a_complete_noise_run_is_refused(tmp_path, monkeypatch, stand_in_silo_bench, capsys):
    env = Env(tmp_path, monkeypatch)
    assert env.evolve("init") == 0
    with pytest.raises(replay.ReplayError, match="noise run is not complete"):
        replay.load_source(str(env.run_dir), env.tree)
    with pytest.raises(replay.ReplayError, match="no such run folder"):
        replay.load_source(str(tmp_path / "nowhere"), env.tree)
    assert replay.main(["--run", str(tmp_path / "nowhere")]) == 2
    assert "no such run folder" in capsys.readouterr().err


def test_a_trial_of_another_silo_bench_engine_is_refused_by_the_collector(earlier, tmp_path, capsys):
    """The replayed call runs collect.py's combine checks: an earlier trial naming another engine is refused."""
    copy = earlier.tree / "decorum" / "evolver_silo" / "runs" / "r2"
    shutil.copytree(earlier.run_dir, copy)
    summary = sorted((copy / "host" / "c000" / "eval" / "noise-1" / "jobs").glob("*/*/agent/decorum/summary.json"))[-1]
    data = json.loads(summary.read_text())
    data["silo"]["sha256"] = "e" * 64
    summary.write_text(json.dumps(data))
    args = ["--run", str(copy), "--proposer", "fake", "--workspace-root", str(tmp_path / "ws2"),
            "--out", str(earlier.tree / "decorum" / "evolver_silo" / "runs" / "replay" / "t2")]
    with pytest.raises(replay.collect.Refusal, match="Silo-Bench engine e{64}.*refused to combine"):
        replay.run_replay(replay.parser().parse_args(args), tree=earlier.tree)


def test_the_noise_calls_must_be_the_ones_the_earlier_configuration_makes(earlier):
    shutil.rmtree(earlier.run_dir / "host" / "c000" / "eval" / "noise-2")
    with pytest.raises(replay.ReplayError, match=r"noise calls \['noise-1'\].*noise-1 .. noise-2"):
        replay.load_source(str(earlier.run_dir), earlier.tree)


def test_an_earlier_run_with_too_few_never_passed_tasks_starts_no_round(tmp_path, monkeypatch, stand_in_silo_bench):
    """05 XP-13 as in a real run: one never-passed task (a main run needs two), so the replay stops before round 1."""
    scen = {"seed": 7, "label": "faux",
            "versions": {"*": {"activation": ACTIVATION},
                         BASE_VERSION: {"activation": NO_ACTIVATION,
                                        "tasks": {NEVER[0]: {"rewards": [0, 0, 0, 0, 0]}}}}}
    env = Env(tmp_path, monkeypatch, scen=scen)
    assert env.evolve("init") == 0
    assert env.evolve("noise") != 0  # the earlier run itself stopped here, after a complete noise run
    assert (env.run_dir / "task_classes.json").is_file()
    report = replay.run_replay(replay_args(env, tmp_path), tree=env.tree)
    assert "XP-13 remedy: 1 never-passed" in (report / "report.md").read_text()
    assert not (report.parent / "candidates" / "c001").exists()


def test_codex_is_refused_until_the_proposer_module_supports_it(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "codex_supported", lambda: False)
    args = replay.parser().parse_args(["--run", "x", "--proposer", "codex", "--out", str(tmp_path / "runs" / "t1")])
    with pytest.raises(replay.ReplayError, match="no Codex CLI support"):
        replay.run_replay(args, tree=tmp_path)
    assert not (tmp_path / "runs").exists()


def test_config_is_the_earlier_runs_with_the_replays_proposer(tmp_path):
    base = config(tmp_path, limits={"changed_lines": 80, "version_bytes": 4000})
    args = replay.parser().parse_args(["--run", "x", "--max-cost-usd", "4", "--timeout-sec", "300"])
    cfg = replay.build_config(base, args)
    assert (cfg["limits"], cfg["gates"], cfg["eval"], cfg["surface"]) == \
        (base["limits"], base["gates"], base["eval"], base["surface"])
    assert (cfg["run"]["kind"], cfg["run"]["slug"], cfg["backend"], cfg["workspace"]["keep"]) == \
        ("main", "replay", "local", True)
    assert (cfg["proposer"]["kind"], cfg["proposer"]["fallback_cost_usd"], cfg["proposer"]["timeout_sec"]) == \
        ("fake", 4.0, 300)
    codex = replay.build_config(base, replay.parser().parse_args(["--run", "x", "--proposer", "codex"]))["proposer"]
    assert (codex["cli"], codex["model"], codex["key_env"], codex["api_host"]) == \
        ("codex", "gpt-6.2-sol", "OPENAI_API_KEY", "api.openai.com")
    assert codex["container_image"] == replay.DEFAULT_IMAGE and codex["isolation_level"] == "container"


def test_the_stub_session_runs_this_arms_check_version():
    script = replay.stub_command("v001-r1")[2]
    assert "python3 repo/decorum/evolver_silo/silo/check_version.py repo/decorum/versions/v001-r1" in script
    assert "check.sh" not in script and "node" not in script


def test_select_trials_one_per_task_with_evaluate_job_names(tmp_path):
    tasks = FIXTURE_20["tasks"][:2]
    jobs, summary = make_phase1(tmp_path, dict.fromkeys(tasks, 1))
    trials = replay.select_trials(summary, jobs, tuple(tasks))
    assert [t.task for t in trials] == tasks
    assert [t.replay_job for t in trials] == ["attempt-1", "attempt-1-resume-1"]
    assert all(t.source.is_relative_to(jobs) for t in trials)  # re-rooted under --jobs-dir


def test_select_trials_refuses_a_missing_task_and_a_wrong_job(tmp_path):
    tasks = FIXTURE_20["tasks"][:3]
    jobs, summary = make_phase1(tmp_path, dict.fromkeys(tasks[:2], 1))
    with pytest.raises(replay.ReplayError, match="no trial for 1 task"):
        replay.select_trials(summary, jobs, tuple(tasks))
    summary.write_text(summary.read_text().replace("| base1-x-resume-1 |", "| base1-x |", 1))
    with pytest.raises(replay.ReplayError, match="per-task table"):
        replay.select_trials(summary, jobs, tuple(tasks[:2]))


@pytest.mark.needs_phase1_jobs
def test_phase1_base1_selection_and_scores():
    """The real base-1 summary names one trial per hard-20 task; read in place, 18 are valid and 2 infra_invalid."""
    dataset = dataset_file.load(replay.DEFAULT_DATASET)
    trials = replay.select_trials(replay.DEFAULT_SUMMARY, replay.DEFAULT_JOBS, dataset.tasks)
    assert len(trials) == 20 and len({t.task for t in trials}) == 20
    assert {t.replay_job for t in trials} == {"attempt-1", "attempt-1-resume-1", "attempt-1-resume-2",
                                              "attempt-1-resume-3"}
    runs = [replay.collect.score_run(t.source, t.task, "forum", lambda message: None) for t in trials]
    assert sorted(r.validity for r in runs).count("valid") == 18
    assert sorted(r.infra_reason for r in runs if r.validity == "infra_invalid") == ["model_api", "model_api"]
    assert sum(r.reward == 1 for r in runs if r.validity == "valid") == 14
