"""The launcher contract of run_baseline.sh (decorum/evolver/contracts/cli.md section 7; phase 1 W3.9, Q-M3-9, and
the Evolver team's R-E-1): TASK_IDS with DATASET (a name or a dataset file path), the job folder that must not
exist, the line `job: <absolute path>`, RULE_MODE refused until W4.24, CONCURRENCY, and a dry run that needs no
Pier, no Docker, no clone and no env file.

No Docker, no network, no key: Pier, Docker and git are stand-ins on PATH that record any call.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import datasets as D  # noqa: E402

RUN_BASELINE = SCRIPTS / "run_baseline.sh"
IDS = ["a-1", "b-2", "c-3"]
# what the script runs besides bash builtins, before a dry run's exit
TOOLS = ["dirname", "awk", "mktemp", "rm", "date", "basename", "sed", "head"]
TRIPWIRE = '#!/bin/sh\necho "$(basename "$0") $*" >> "{marker}"\nexit 1\n'


def dataset_file(folder: Path, slug: str = "fixture-2", tasks: list[str] = IDS, **extra) -> Path:
    """A dataset file in the layouts.md section 6 form (the launcher needs only benchmark and tasks)."""
    folder.mkdir(parents=True, exist_ok=True)
    data = {"schema_version": 1, "name": slug, "benchmark": "deepswe", "description": "", "how": "",
            "created_at": "2026-11-30T00:00:00Z", "tasks": tasks, "hash": D.content_hash("deepswe", tasks),
            "task_meta": {t: {"repo": "o/r", "language": "go", "patch_lines": 1} for t in tasks}, **extra}
    path = folder / f"{slug}.json"
    path.write_text(json.dumps(data))
    return path


def minimal_bin(tmp_path: Path) -> Path:
    """A PATH folder with python3 and the few tools the script uses: no pier, no docker, no git."""
    b = tmp_path / "minbin"
    b.mkdir()
    (b / "python3").symlink_to(sys.executable)
    for tool in TOOLS:
        (b / tool).symlink_to(shutil.which(tool))
    return b


def tripwire_bin(tmp_path: Path, ok: tuple[str, ...] = ()) -> tuple[Path, Path]:
    """A PATH folder whose pier, docker and git record their calls; those in `ok` succeed (pier makes the job)."""
    b = tmp_path / "bin"
    b.mkdir()
    marker = tmp_path / "called"
    (b / "python3").symlink_to(sys.executable)
    for tool in ("pier", "docker", "git"):
        body = TRIPWIRE.format(marker=marker)
        if tool in ok:
            body = body.replace("exit 1", "exit 0")
            if tool == "pier":  # make the job folder Pier would make (-o <dir> --job-name <name>)
                body = body.replace("exit 0", 'o=""; n=""; while [ $# -gt 0 ]; do case "$1" in -o) o="$2";; --job-name) n="$2";; esac; shift; done\n'
                                               'mkdir -p "$o/$n"\nexit 0')
        (b / tool).write_text(body)
        (b / tool).chmod(0o755)
    return b, marker


def launch(tmp_path: Path, bin_dir: Path, path_tail: str = ":/usr/bin:/bin", **env: str) -> subprocess.CompletedProcess:
    full = {
        "PATH": f"{bin_dir}{path_tail}",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "DEEPSWE_DIR": str(tmp_path / "no-deepswe"),
        "SWEPRO_DIR": str(tmp_path / "no-swepro"),
        "ENV_FILE": str(tmp_path / "no.env"),
        "JOBS_DIR": str(tmp_path / "out" / "jobs"),
        **env,
    }
    return subprocess.run(["/bin/bash", str(RUN_BASELINE)], env=full, capture_output=True, text=True, cwd=tmp_path, timeout=60)


def pier_line(stdout: str) -> list[str]:
    [line] = [ln for ln in stdout.splitlines() if ln.startswith("pier run ")]
    return line.split()


def job_lines(stdout: str) -> list[str]:
    return [ln for ln in stdout.splitlines() if ln.startswith("job: ")]


def task_root(tmp_path: Path, timeout: int = 1000) -> Path:
    """A DeepSWE task root with the three fixture tasks."""
    root = tmp_path / "deepswe"
    for t in IDS:
        (root / "tasks" / t).mkdir(parents=True)
        (root / "tasks" / t / "task.toml").write_text(f"[agent]\ntimeout_sec = {timeout}.0\n")
    return root


def test_dry_run_needs_no_pier_docker_git_or_env_file(tmp_path: Path) -> None:
    """R-E-1: a dry run checks and prints its plan with none of Pier, Docker, git or the env file on hand."""
    ds = dataset_file(tmp_path / "splits")
    b = minimal_bin(tmp_path)
    for tool in ("pier", "docker", "git"):
        assert not (b / tool).exists()
    r = launch(tmp_path, b, path_tail="", DRY_RUN="1", DATASET=str(ds), TASK_IDS="c-3,a-1", CONCURRENCY="4",
               JOB_NAME="attempt-1", RULE_MODE="all=enforce")
    assert r.returncode == 0, r.stderr
    jobs = tmp_path / "out" / "jobs"
    assert job_lines(r.stdout) == [f"job: {jobs}/attempt-1"]
    cmd = pier_line(r.stdout)
    assert [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"] == ["c-3", "a-1"], "only TASK_IDS, in their order"
    assert cmd[cmd.index("-n") + 1] == "4"
    assert cmd[cmd.index("-o") + 1] == str(jobs) and cmd[cmd.index("--job-name") + 1] == "attempt-1"
    assert f"dataset=fixture-2@{D.content_hash('deepswe', IDS)}" in cmd
    assert "--ak" in cmd and not any(a.startswith("rule_mode=") for a in cmd), "no rule mode kwarg before W4.24"
    assert "not fetched yet" in r.stderr
    assert not jobs.exists(), "a dry run creates no job folder"


def test_dry_run_never_calls_pier_docker_or_git_and_reads_the_fetched_tasks(tmp_path: Path) -> None:
    b, marker = tripwire_bin(tmp_path)
    ds = dataset_file(tmp_path / "splits")
    root = task_root(tmp_path, timeout=1000)
    r = launch(tmp_path, b, DRY_RUN="1", DATASET=str(ds), DEEPSWE_DIR=str(root))
    assert r.returncode == 0, r.stderr
    assert not marker.exists(), marker.read_text()
    cmd = pier_line(r.stdout)
    assert "wall_clock_sec=880" in cmd, "the tasks' own time limit less the 120 s margin"
    assert [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"] == IDS
    [job] = job_lines(r.stdout)
    assert job.startswith(f"job: {tmp_path / 'out' / 'jobs'}/deepswe-forum-fixture-2-"), "the default job name uses the slug"


def test_a_dry_run_with_no_dataset_still_runs_without_docker(tmp_path: Path) -> None:
    b, marker = tripwire_bin(tmp_path)
    r = launch(tmp_path, b, DRY_RUN="1", N_TASKS="1", JOB_NAME="smoke")
    assert r.returncode == 0, r.stderr
    assert not marker.exists()
    assert job_lines(r.stdout) == [f"job: {tmp_path / 'out' / 'jobs'}/smoke"]
    assert pier_line(r.stdout).count("-i") == 1


def test_the_job_line_is_absolute_for_a_relative_jobs_dir(tmp_path: Path) -> None:
    b, _ = tripwire_bin(tmp_path)
    r = launch(tmp_path, b, DRY_RUN="1", JOBS_DIR="./rel/jobs", JOB_NAME="x1")
    assert r.returncode == 0, r.stderr
    [line] = job_lines(r.stdout)
    path = Path(line.removeprefix("job: "))
    assert path.is_absolute() and path.resolve() == (tmp_path / "rel" / "jobs" / "x1").resolve()
    cmd = pier_line(r.stdout)
    assert Path(cmd[cmd.index("-o") + 1]).resolve() == (tmp_path / "rel" / "jobs").resolve()


REFUSALS = [
    ({"TASK_IDS": "a-1"}, "TASK_IDS needs DATASET"),
    ({"TASK_IDS": "a-1", "DATASET": "{ds}", "TASKS": "{tsv}"}, "give TASK_IDS or TASKS"),
    ({"TASK_IDS": "a-1", "DATASET": "{ds}", "N_TASKS": "1"}, "give TASK_IDS or N_TASKS"),
    ({"TASK_IDS": "a-1,zz-9", "DATASET": "{ds}"}, "task zz-9 is not in dataset fixture-2@"),
    ({"TASK_IDS": "a-1, b-2", "DATASET": "{ds}"}, "no spaces"),
    ({"TASK_IDS": "a-1,,b-2", "DATASET": "{ds}"}, "no spaces"),
    ({"TASK_IDS": "a-1,a-1", "DATASET": "{ds}"}, "names task a-1 twice"),
    ({"RULE_MODE": "task.close=describe_only"}, "RULE_MODE 'task.close=describe_only' is not supported yet"),
    ({"RULE_MODE": "all=describe_only"}, "only empty or all=enforce"),
    ({"CONCURRENCY": "0"}, "CONCURRENCY must be a whole number of at least 1"),
    ({"CONCURRENCY": "two"}, "CONCURRENCY must be"),
    ({"JOB_NAME": "bad/name"}, "JOB_NAME must match"),
    ({"JOB_NAME": "-dash"}, "JOB_NAME must match"),
    ({"JOB_NAME": "taken"}, "already exists"),
    ({"DATASET": "{bad_hash}"}, "is not a dataset name or a valid dataset file"),
    ({"DATASET": "{tmp}/missing.json"}, "is not a dataset name or a valid dataset file"),
    ({"DATASET": "no-such-dataset"}, "is not a dataset name or a valid dataset file"),
]


@pytest.mark.parametrize("dry", ["1", ""], ids=["dry", "real"])
@pytest.mark.parametrize("env,message", REFUSALS, ids=[m.split()[0] + f"-{i}" for i, (_, m) in enumerate(REFUSALS)])
def test_the_launchers_own_checks_exit_2_before_anything_runs(tmp_path: Path, env: dict, message: str, dry: str) -> None:
    b, marker = tripwire_bin(tmp_path, ok=("pier", "docker"))
    ds = dataset_file(tmp_path / "splits")
    bad = dataset_file(tmp_path / "other", slug="bad-hash", hash="000000000000")
    tsv = tmp_path / "list.tsv"
    tsv.write_text("task\na-1\n")
    (tmp_path / "out" / "jobs" / "taken").mkdir(parents=True)
    subst = {"{ds}": str(ds), "{tsv}": str(tsv), "{bad_hash}": str(bad), "{tmp}": str(tmp_path)}
    env = {k: subst.get(v, v.replace("{tmp}", str(tmp_path))) for k, v in env.items()}
    r = launch(tmp_path, b, DRY_RUN=dry, FAUX="smoke", DEEPSWE_DIR=str(task_root(tmp_path)), **env)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert message in r.stderr
    assert not marker.exists(), "refused before Pier, Docker or git"
    assert "pier run" not in r.stdout


def test_a_real_launch_prints_the_job_and_a_second_into_the_same_folder_exits_2(tmp_path: Path) -> None:
    b, marker = tripwire_bin(tmp_path, ok=("pier", "docker"))
    ds = dataset_file(tmp_path / "splits")
    env = {"DATASET": str(ds), "TASK_IDS": "b-2,a-1", "CONCURRENCY": "3", "JOB_NAME": "attempt-1", "FAUX": "smoke",
           "DEEPSWE_DIR": str(task_root(tmp_path))}
    r = launch(tmp_path, b, **env)
    assert r.returncode == 0, r.stderr
    job = tmp_path / "out" / "jobs" / "attempt-1"
    assert job_lines(r.stdout) == [f"job: {job}"]
    calls = marker.read_text().splitlines()
    assert calls[0] == "docker info"
    [pier] = [c.split() for c in calls if c.startswith("pier ")]
    assert [pier[i + 1] for i, a in enumerate(pier) if a == "-i"] == ["b-2", "a-1"]
    assert pier[pier.index("-n") + 1] == "3" and pier[pier.index("--job-name") + 1] == "attempt-1"
    assert not any(c.startswith("git ") for c in calls), "the tasks were there: no clone"
    assert job.is_dir()

    marker.unlink()
    again = launch(tmp_path, b, **env)
    assert again.returncode == 2 and "already exists" in again.stderr
    assert not marker.exists(), "nothing ran for the second launch"


def test_a_named_dataset_still_resolves_and_old_form_files_are_accepted(tmp_path: Path) -> None:
    """DATASET as a name (as before) and a dataset file without the schema 1 fields both work."""
    b, _ = tripwire_bin(tmp_path)
    r = launch(tmp_path, b, DRY_RUN="1", DATASET="ansible-smoke", JOB_NAME="named")
    assert r.returncode == 0, r.stderr
    assert any(a.startswith("dataset=ansible-smoke@") for a in pier_line(r.stdout))
    old = tmp_path / "old" / "old-set.json"
    old.parent.mkdir()
    old.write_text(json.dumps({"name": "Old set", "benchmark": "deepswe", "description": "", "how": "",
                               "created_at": "2026-10-30T04:26:53+00:00", "tasks": ["b-2"]}))
    r = launch(tmp_path, b, DRY_RUN="1", DATASET=str(old), JOB_NAME="old")
    assert r.returncode == 0, r.stderr
    assert f"dataset=old-set@{D.content_hash('deepswe', ['b-2'])}" in pier_line(r.stdout)
