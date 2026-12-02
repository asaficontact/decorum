"""`loop/replay.py` (`try-proposer.sh`): refused by the prompt Evolver (phase 1's trials are forum trials and its base
runs in lead mode; docs/PRDs/evolver-prompt/PLAN.md 4.2); its generic pieces (`select_trials`, `build_config`) stay.

Free. The trials are made at test time from the contract fixture `trial-decisions` (88 KB), one copy per task with its
task id, reward and the `v000-base` hash set; nothing large is in git. The test of the real base-1 trials reads phase
1's job folders in place (`needs_phase1_jobs`: deselected when they are not on this machine) and copies nothing.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import EVOLVER, FIXTURES, LOOP_FIXTURES
from loop import dataset_file, hashes, replay, workspace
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


def test_config_keeps_the_given_limits_and_sets_the_replay_values(tmp_path):
    base = replay.yaml.safe_load(replay.DEFAULT_CONFIG.read_text())
    base["limits"] = {"changed_lines": 80, "prompt_bytes": 4000}
    dataset = dataset_file.load(LOOP_FIXTURES / "datasets" / "fixture-20.json")
    args = replay.parser().parse_args(["--max-cost-usd", "4", "--timeout-sec", "300"])
    cfg = replay.build_config(base, args, dataset)
    assert cfg["limits"] == base["limits"]
    assert (cfg["noise"]["passes"], cfg["gates"]["min_attempts_for_class"]) == (1, 1)
    assert cfg["datasets"] == {"evolve": "fixture-20"} and cfg["workspace"]["keep"] is True
    assert (cfg["proposer"]["kind"], cfg["proposer"]["fallback_cost_usd"], cfg["proposer"]["timeout_sec"]) == \
        ("fake", 4.0, 300)
    codex = replay.build_config(base, replay.parser().parse_args(["--proposer", "codex"]), dataset)["proposer"]
    assert (codex["cli"], codex["model"], codex["key_env"], codex["api_host"]) == \
        ("codex", "gpt-6.2-sol", "OPENAI_API_KEY", "api.openai.com")
    assert codex["container_image"] == replay.DEFAULT_IMAGE and codex["isolation_level"] == "container"


@pytest.mark.parametrize("proposer", ["fake", "stub-container", "codex"])
def test_the_replay_is_refused_by_the_prompt_evolver(tmp_path, proposer):
    """`try-proposer.sh` replays phase 1's forum trials as the noise run: the prompt Evolver refuses it (exit 2) with a
    clear message, before anything is read or made."""
    tasks = FIXTURE_20["tasks"][:2]
    jobs, summary = make_phase1(tmp_path, {tasks[0]: 1, tasks[1]: 0})
    args = args_for(tmp_path, jobs, summary, make_dataset(tmp_path / "pair-2.json", tasks))
    args.proposer = proposer
    with pytest.raises(replay.ReplayError, match="refused by the prompt Evolver.*lead mode"):
        replay.run_replay(args)
    assert not (tmp_path / "runs").exists()
    argv = ["--summary", str(summary), "--jobs-dir", str(jobs), "--out", str(tmp_path / "runs" / "t2")]
    assert replay.main(argv) == 2 and not (tmp_path / "runs").exists()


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
