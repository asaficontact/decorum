"""The launcher contract of run_baseline.sh (decorum/evolver/contracts/cli.md section 7; phase 1 W3.5, W3.8, W3.9,
Q-M3-5, Q-M3-9, and the Evolver team's R-E-1): VERSION (a name or a folder path; RULEBOOK refused naming VERSION),
TASK_IDS with DATASET (a name or a dataset file path), the job folder that must not exist, the line
`job: <absolute path>`, RULE_MODE (W4.24, Q-M4-25), CONCURRENCY, a dry run that needs no Pier, no Docker, no clone
and no env file, and the job config's `decorum` record (B-6, layouts.md 9.3).

No Docker, no network, no key: Pier, Docker and git are stand-ins on PATH that record any call.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import jsonschema

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import datasets as D  # noqa: E402
import retry_failed as rf  # noqa: E402

ROOT = SCRIPTS.parents[1]
CONTRACTS = ROOT / "decorum" / "evolver" / "contracts"
BASE = ROOT / "decorum" / "versions" / "v000-base"

RUN_BASELINE = SCRIPTS / "run_baseline.sh"
IDS = ["a-1", "b-2", "c-3"]
# what the script runs besides bash builtins, before a dry run's exit
TOOLS = ["dirname", "awk", "mktemp", "rm", "date", "basename", "sed", "head"]
TRIPWIRE = '#!/bin/sh\necho "$(basename "$0") $*" >> "{marker}"\nexit 1\n'
# A stand-in for the Pier package, loaded by the real entry point (base_forum/pier_adapter/decorum_pier/launch.py) through
# DECORUM_PIER_PYTHON. Its `pier.cli.main:app` does what `pier run` does to the job folder: it records the call, makes
# $JOBS_DIR/$JOB_NAME and writes its job config.json (from the command line), unless FAKE_PIER_NO_CONFIG is set. With
# FAKE_PIER_TRIALS set it also runs the job's trials as Pier 0.3.1 does: every trial queued at once in one TaskGroup
# (`Job._run_trials_with_queue`), `TrialQueue._run_trial` holding a Semaphore(-n) around `_execute_trial_with_retries`,
# which makes the trial folder (config.json with task.path), sleeps FAKE_TRIAL_SEC and writes result.json with its start
# and end times; the trial that is the FAKE_STOP_ON_START-th to start creates <job>/STOP (a caller reacting to it). It
# exits FAKE_PIER_EXIT (default 0). FAKE_PIER_DROP names a hooked method (Class.method) the fake Pier lacks.
FAKE_PIER_FILES = {
    "datacurve_pier-{version}.dist-info/METADATA": "Metadata-Version: 2.1\nName: datacurve-pier\nVersion: {version}\n",
    "pier/__init__.py": "",
    "pier/cli/__init__.py": "",
    "pier/trial/__init__.py": "",
    "pier/_drop.py": """import os
def drop(cls):
    owner, _, attr = os.environ.get("FAKE_PIER_DROP", "").partition(".")
    if owner == cls.__name__ and hasattr(cls, attr):
        delattr(cls, attr)
""",
    "pier/trial/queue.py": """import asyncio
from pier._drop import drop
class TrialQueue:
    def __init__(self, n_concurrent):
        self._n_concurrent = n_concurrent
        self._semaphore = asyncio.Semaphore(n_concurrent)
    async def _execute_trial_with_retries(self, trial_config):
        return await trial_config.run()
    async def _run_trial(self, trial_config):
        async with self._semaphore:
            return await self._execute_trial_with_retries(trial_config)
    def submit_batch(self, configs):
        return [self._run_trial(c) for c in configs]
drop(TrialQueue)
""",
    "pier/job.py": """import asyncio, json, os, time
from pathlib import Path
from types import SimpleNamespace
from pier._drop import drop
from pier.trial.queue import TrialQueue
class TrialConfig:
    starts = 0
    def __init__(self, job_dir, task_path):
        self.job_dir, self.task, self.trial_name = job_dir, SimpleNamespace(path=task_path), ""
    async def run(self):
        TrialConfig.starts += 1
        start = time.time()
        trial = self.job_dir / (self.task.path.name[:32] + "__fake" + str(TrialConfig.starts))
        trial.mkdir()
        (trial / "config.json").write_text(json.dumps({"task": {"path": str(self.task.path)}}))
        if os.environ.get("FAKE_STOP_ON_START") == str(TrialConfig.starts):
            (self.job_dir / "STOP").write_text("")
        await asyncio.sleep(float(os.environ.get("FAKE_TRIAL_SEC", "0.2")))
        result = {"task_name": self.task.path.name, "started": start, "finished": time.time()}
        (trial / "result.json").write_text(json.dumps(result))
        return result
class Job:
    def __init__(self, job_dir, task_paths, n_concurrent):
        self._job_dir = job_dir
        self._trial_queue = TrialQueue(n_concurrent)
        self._trial_configs = [TrialConfig(job_dir, p) for p in task_paths]
        self._remaining_trial_configs = list(self._trial_configs)
    @property
    def job_dir(self):
        return self._job_dir
    async def _run_trials_with_queue(self, loading_progress, loading_progress_task, running_progress=None):
        coros = self._trial_queue.submit_batch(self._remaining_trial_configs)
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(coro) for coro in coros]
        return [t.result() for t in tasks]
    async def run(self):
        results = await self._run_trials_with_queue(None, None)
        (self.job_dir / "result.json").write_text(json.dumps(
            {"n_total_trials": len(self._trial_configs), "trial_results": results}))
        return results
drop(Job)
""",
    "pier/cli/main.py": """import asyncio, json, os, sys
from pathlib import Path
from pier.job import Job
def app(args, prog_name=None):
    a = list(args)
    with open({marker!r}, "a") as f:
        f.write("pier " + " ".join(a) + "\\n")
    val = lambda flag: a[a.index(flag) + 1]
    job = Path(val("-o")) / val("--job-name")
    job.mkdir(parents=True)
    ids = [a[i + 1] for i, x in enumerate(a) if x == "-i"]
    if not os.environ.get("FAKE_PIER_NO_CONFIG"):
        kwargs = dict(a[i + 1].split("=", 1) for i, x in enumerate(a) if x == "--ak")
        cfg = {{"job_name": val("--job-name"), "jobs_dir": val("-o"), "n_attempts": 1, "n_concurrent_trials": int(val("-n")),
               "agents": [{{"import_path": val("--agent-import-path"), "model_name": val("-m"), "kwargs": kwargs}}],
               "datasets": [{{"path": val("-p"), "task_names": ids}}]}}
        (job / "config.json").write_text(json.dumps(cfg, indent=4))
    if os.environ.get("FAKE_PIER_TRIALS"):
        asyncio.run(Job(job, [Path(val("-p")) / i for i in ids], int(val("-n"))).run())
    sys.exit(int(os.environ.get("FAKE_PIER_EXIT", "0")))
""",
}


def fake_pier(folder: Path, marker: Path, version: str = "0.3.1") -> Path:
    """The stand-in Pier package (FAKE_PIER_FILES) in `folder`, and a Python that loads it first (DECORUM_PIER_PYTHON)."""
    for rel, body in FAKE_PIER_FILES.items():
        path = folder / "site" / rel.format(version=version)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body.format(marker=str(marker), version=version) if "{marker" in body or "{version" in body else body)
    python = folder / "pier-python"
    python.write_text(f'#!/bin/sh\nPYTHONPATH={shlex.quote(str(folder / "site"))} exec {shlex.quote(sys.executable)} "$@"\n')
    python.chmod(0o755)
    return python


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
            body = "#!/bin/sh\nexit 0\n" if tool == "pier" else body.replace("exit 1", "exit 0")
        (b / tool).write_text(body)
        (b / tool).chmod(0o755)
    if "pier" in ok:  # the entry point runs in a Python whose Pier makes the job folder and config.json
        fake_pier(tmp_path / "fakepier", marker)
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
        # the job record hashes with the kernel's hash.ts (a real launch only)
        "DECORUM_NODE": shutil.which("node") or "",
        "DECORUM_PIER_PYTHON": str(tmp_path / "fakepier" / "pier-python"),
        **env,
    }
    return subprocess.run(["/bin/bash", str(RUN_BASELINE)], env=full, capture_output=True, text=True, cwd=tmp_path, timeout=60)


PIER_LAUNCH = ROOT / "base_forum" / "pier_adapter" / "pier-launch"


def pier_line(stdout: str) -> list[str]:
    """The printed command that starts Pier: the adapter's entry point and the arguments of `pier run` (cli.md 7.2)."""
    [line] = [ln for ln in stdout.splitlines() if ln.startswith(f"{PIER_LAUNCH} run ")]
    return shlex.split(line)  # the launcher prints it shell-quoted (printf %q)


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
    assert "rule_mode=all=enforce" in cmd, "the rule mode kwarg carries the entries as given (W4.24)"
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
    ({"RULE_MODE": "task.nope=describe_only"}, "RULE_MODE: version v000-base has no rule 'task.nope'"),
    ({"RULE_MODE": "all=silent"}, "RULE_MODE: 'all=silent' is not all=enforce, all=describe_only or <rule-key>=describe_only"),
    ({"RULE_MODE": "task.close=enforce"}, "is not all=enforce, all=describe_only or <rule-key>=describe_only"),
    ({"RULE_MODE": "all=enforce all=describe_only"}, "cannot be combined"),
    ({"RULE_MODE": "task.close=describe_only", "MODE": "single"}, "mode single loads no rule; only all=enforce"),
    ({"RULE_MODE": "all=describe_only", "MODE": "lead"}, "mode lead loads no rule; only all=enforce"),
    ({"RULE_MODE": "task.close=describe_only", "MODE": "lead"}, "mode lead loads no rule; only all=enforce"),
    ({"MIN_WORKERS": "2", "MODE": "lead"}, "MIN_WORKERS: lead mode has no minimum of subagents"),
    ({"MODE": "team"}, "MODE must be forum, single, vote, peer-review or lead, got 'team'"),
    ({"CONCURRENCY": "0"}, "CONCURRENCY must be a whole number of at least 1"),
    ({"CONCURRENCY": "two"}, "CONCURRENCY must be"),
    ({"JOB_NAME": "bad/name"}, "JOB_NAME must match"),
    ({"JOB_NAME": "-dash"}, "JOB_NAME must match"),
    ({"JOB_NAME": "taken"}, "already exists"),
    ({"DATASET": "{bad_hash}"}, "is not a dataset name or a valid dataset file"),
    ({"DATASET": "{tmp}/missing.json"}, "is not a dataset name or a valid dataset file"),
    ({"DATASET": "no-such-dataset"}, "is not a dataset name or a valid dataset file"),
    ({"RULEBOOK": "base-0"}, "RULEBOOK is no longer read: set VERSION"),
    ({"RULEBOOK": "{tmp}/r.yaml", "VERSION": "v000-base"}, "RULEBOOK is no longer read: set VERSION"),
    ({"VERSION": "v999-nope"}, "VERSION: no version 'v999-nope': give a version name ("),
    ({"VERSION": "{tmp}/splits"}, "has no manifest.json"),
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
    assert "pier-launch run" not in r.stdout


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


# ---------- VERSION and the job record (W3.5, W3.8; Q-M3-5, Q-M3-9) ----------


def kwargs_of(cmd: list[str]) -> dict[str, str]:
    return dict(cmd[i + 1].split("=", 1) for i, a in enumerate(cmd) if a == "--ak")


def job_config_schema() -> dict:
    """The `job-config-schema` block of contracts/layouts.md section 9.3."""
    import re

    text = (CONTRACTS / "layouts.md").read_text()
    (body,) = re.findall(r"^```json job-config-schema[ \t]*\n(.*?)^```[ \t]*$", text, flags=re.M | re.S)
    return json.loads(body)


def node_hash(*args: str) -> str:
    return subprocess.run(["node", str(ROOT / "decorum/kernel/src/main.ts"), "hash", *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def test_dry_run_prints_the_version_and_keeps_the_model_settings_names(tmp_path: Path) -> None:
    """Q-M3-5: the printed command carries the version (default v000-base from M4), launches nothing; the model and thinking
    settings keep their names (B-8)."""
    b, marker = tripwire_bin(tmp_path)
    env = {"AUTHORITY_MODEL": "openrouter/a/b", "WORKER_MODEL": "moonshotai/w", "AUTHORITY_THINKING": "low",
           "WORKER_THINKING": "minimal", "N_TASKS": "1"}
    r = launch(tmp_path, b, DRY_RUN="1", **env)
    assert r.returncode == 0, r.stderr
    assert not marker.exists() and not (tmp_path / "out").exists()
    cmd = pier_line(r.stdout)
    kw = kwargs_of(cmd)
    assert kw["version"] == "v000-base" and "rulebook" not in kw
    assert cmd[cmd.index("-m") + 1] == "openrouter/a/b"
    assert (kw["worker_model"], kw["authority_thinking"], kw["worker_thinking"]) == ("moonshotai/w", "low", "minimal")
    [job] = job_lines(r.stdout)
    assert job.startswith(f"job: {tmp_path / 'out' / 'jobs'}/deepswe-forum-v000-base-"), "the version names the job"
    assert f"version v000-base ({BASE})" in r.stdout
    assert 'rule mode: {"rule_mode": "enforce", "rule_modes": {}}' in r.stdout


def test_version_is_a_name_or_a_folder_path(tmp_path: Path) -> None:
    """cli.md 7.2: a name under decorum/versions/ is passed as the name; a folder path as its absolute path (what
    evaluate.sh passes); a relative path is resolved where the launcher runs."""
    b, _ = tripwire_bin(tmp_path)
    fixture = CONTRACTS / "fixtures" / "v900-fixture"
    for value in ("v000-base", str(BASE)):
        r = launch(tmp_path, b, DRY_RUN="1", VERSION=value, JOB_NAME="n")
        assert r.returncode == 0, r.stderr
        assert kwargs_of(pier_line(r.stdout))["version"] == ("v000-base" if value == "v000-base" else str(BASE))
    copy = tmp_path / "versions" / "v900-fixture"
    shutil.copytree(fixture, copy)
    r = launch(tmp_path, b, DRY_RUN="1", VERSION="versions/v900-fixture")
    assert r.returncode == 0, r.stderr
    assert kwargs_of(pier_line(r.stdout))["version"] == str(copy.resolve())
    [job] = job_lines(r.stdout)
    assert "/deepswe-forum-v900-fixture-" in job, "the default job name uses the manifest's name"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_real_launch_adds_the_decorum_record_to_the_job_config(tmp_path: Path) -> None:
    """W3.8, B-6, Q-M3-9: the job config.json carries `decorum` (layouts.md 9.3), valid against the job-config-schema
    block, with the version, both hashes (the kernel's hash.ts) and the run environment; Pier's own members are kept.
    retry_failed.py takes such a job for a phase 1 job (not B-7)."""
    b, marker = tripwire_bin(tmp_path, ok=("pier", "docker"))
    ds = dataset_file(tmp_path / "splits")
    env = {"DATASET": str(ds), "TASK_IDS": "c-3,a-1", "CONCURRENCY": "3", "JOB_NAME": "attempt-1", "FAUX": "smoke",
           "DEEPSWE_DIR": str(task_root(tmp_path)), "MIN_WORKERS": "2", "MAX_WORKERS": "5", "MAX_LIVE_WORKERS": "3",
           "BUDGET_USD": "7.5", "AUTHORITY_THINKING": "high"}
    r = launch(tmp_path, b, **env)
    assert r.returncode == 0, r.stderr
    job = tmp_path / "out" / "jobs" / "attempt-1"
    cfg = json.loads((job / "config.json").read_text())
    jsonschema.Draft202012Validator(job_config_schema()).validate(cfg)
    d = cfg["decorum"]
    assert set(d) == set(json.loads((CONTRACTS / "fixtures" / "job-config.json").read_text())["decorum"]), "the fixture's shape"
    assert (d["version"], d["version_dir"]) == ("v000-base", str(BASE))
    assert d["version_sha256"] == node_hash("version", str(BASE)) and d["kernel_sha256"] == node_hash("kernel")
    assert (d["mode"], d["rule_mode"], d["rule_modes"], d["backend"]) == ("forum", "enforce", {}, "local")
    assert d["overrides"] == {"forum.team.min": 2, "forum.team.max": 5, "forum.team.max_live": 3, "limits.usd_per_trial": 7.5}
    assert d["dataset"] == f"fixture-2@{D.content_hash('deepswe', IDS)}"
    assert d["tasks"] == ["c-3", "a-1"] and d["task_images"] == {"c-3": None, "a-1": None}
    assert d["concurrency"] == 3
    assert d["models"] == {"manager": "openai/gpt-6-luna", "member": "openai/gpt-6-luna"}  # the defaults
    assert d["thinking"] == {"manager": "high", "member": "low"}  # AUTHORITY_THINKING set; WORKER_THINKING defaults
    assert d["host_arch"] == os.uname().machine and d["pi_version"] == json.loads(
        (ROOT / "decorum/kernel/package-lock.json").read_text())["packages"]["node_modules/@earendil-works/pi-coding-agent"]["version"]
    assert d["created_at"].endswith("Z")
    # Pier's own config is untouched
    assert cfg["agents"][0]["kwargs"]["version"] == "v000-base" and cfg["n_concurrent_trials"] == 3
    assert cfg["datasets"][0]["task_names"] == ["c-3", "a-1"]
    # B-7: a job launched with VERSION is not a pre-phase-1 job
    assert not rf.is_pre_phase1(cfg)
    without_record = {k: v for k, v in cfg.items() if k != "decorum"}
    assert not rf.is_pre_phase1(without_record), "its kwargs name the version even before the record is added"
    p = subprocess.run([sys.executable, str(SCRIPTS / "retry_failed.py"), str(job), "--dry-run"], capture_output=True,
                       text=True, timeout=60)
    assert "before phase 1" not in p.stderr and "pre-phase1" not in p.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_single_mode_records_no_member_and_a_pier_failure_keeps_its_exit_code(tmp_path: Path) -> None:
    b, _ = tripwire_bin(tmp_path, ok=("pier", "docker"))
    common = {"FAUX": "smoke", "DEEPSWE_DIR": str(task_root(tmp_path)), "TASKS": str(tmp_path / "t.tsv")}
    (tmp_path / "t.tsv").write_text("task\nb-2\n")
    r = launch(tmp_path, b, MODE="single", JOB_NAME="single-1", VERSION=str(BASE), **common)
    assert r.returncode == 0, r.stderr
    d = json.loads((tmp_path / "out/jobs/single-1/config.json").read_text())["decorum"]
    assert d["models"]["member"] is None and d["thinking"]["member"] is None and d["mode"] == "single"
    assert d["dataset"] is None and d["tasks"] == ["b-2"] and d["overrides"] == {}
    jsonschema.Draft202012Validator(job_config_schema()).validate({"decorum": d})
    # Pier failed: its exit code, and the record is still added
    r = launch(tmp_path, b, JOB_NAME="failed-1", FAKE_PIER_EXIT="3", **common)
    assert r.returncode == 3
    assert "decorum" in json.loads((tmp_path / "out/jobs/failed-1/config.json").read_text())
    # Pier never wrote config.json: said, and Pier's exit code
    r = launch(tmp_path, b, JOB_NAME="noconfig-1", FAKE_PIER_EXIT="1", FAKE_PIER_NO_CONFIG="1", **common)
    assert r.returncode == 1 and "no job record written" in r.stderr


def test_lead_mode_dry_run_runs_decorum_lead_with_both_models(tmp_path: Path) -> None:
    """Evolver_prompt PLAN 3: MODE=lead launches DecorumLead, the lead on AUTHORITY_MODEL (the kernel's manager) and
    its subagents on WORKER_MODEL; MAX_WORKERS caps the subagents and MAX_LIVE_WORKERS those at once."""
    b, marker = tripwire_bin(tmp_path)
    env = {"MODE": "lead", "AUTHORITY_MODEL": "openrouter/a/b", "WORKER_MODEL": "moonshotai/w", "AUTHORITY_THINKING": "low",
           "WORKER_THINKING": "minimal", "N_TASKS": "1", "MAX_WORKERS": "5", "MAX_LIVE_WORKERS": "3", "RULE_MODE": "all=enforce"}
    r = launch(tmp_path, b, DRY_RUN="1", **env)
    assert r.returncode == 0, r.stderr
    assert not marker.exists() and not (tmp_path / "out").exists()
    cmd = pier_line(r.stdout)
    assert cmd[cmd.index("--agent-import-path") + 1] == "decorum_pier:DecorumLead"
    assert cmd[cmd.index("-m") + 1] == "openrouter/a/b"
    kw = kwargs_of(cmd)
    assert (kw["worker_model"], kw["authority_thinking"], kw["worker_thinking"]) == ("moonshotai/w", "low", "minimal")
    assert (kw["max_workers"], kw["max_live_workers"], kw["rule_mode"]) == ("5", "3", "all=enforce")
    assert "min_workers" not in kw and "workers" not in kw and "aggregator_reserve" not in kw
    [job] = job_lines(r.stdout)
    assert job.startswith(f"job: {tmp_path / 'out' / 'jobs'}/deepswe-lead-v000-base-")
    assert "mode lead, version v000-base" in r.stdout
    assert "lead openrouter/a/b (low), subagents moonshotai/w (minimal)" in r.stdout
    assert 'rule mode: {"rule_mode": "enforce", "rule_modes": {}}' in r.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_lead_mode_real_launch_records_the_lead_and_its_subagents_models(tmp_path: Path) -> None:
    b, _ = tripwire_bin(tmp_path, ok=("pier", "docker"))
    (tmp_path / "t.tsv").write_text("task\nb-2\n")
    r = launch(tmp_path, b, MODE="lead", JOB_NAME="lead-1", FAUX="smoke", DEEPSWE_DIR=str(task_root(tmp_path)),
               TASKS=str(tmp_path / "t.tsv"), MAX_WORKERS="4", WORKER_THINKING="medium")
    assert r.returncode == 0, r.stderr
    cfg = json.loads((tmp_path / "out/jobs/lead-1/config.json").read_text())
    d = cfg["decorum"]
    assert (d["mode"], d["rule_mode"], d["rule_modes"]) == ("lead", "enforce", {})
    assert d["models"] == {"manager": "openai/gpt-6-luna", "member": "openai/gpt-6-luna"}  # the defaults
    assert d["thinking"] == {"manager": "low", "member": "medium"}
    assert d["overrides"] == {"forum.team.max": 4}
    assert cfg["agents"][0]["import_path"] == "decorum_pier:DecorumLead"


def test_a_real_launch_without_node_exits_2_before_pier(tmp_path: Path) -> None:
    b, marker = tripwire_bin(tmp_path, ok=("pier", "docker"))
    tools = minimal_bin(tmp_path)  # the script's tools, and no node
    for extra in ("mkdir", "grep"):
        (tools / extra).symlink_to(shutil.which(extra))
    r = launch(tmp_path, b, FAUX="smoke", DATASET=str(dataset_file(tmp_path / "splits")), TASK_IDS="a-1",
               DEEPSWE_DIR=str(task_root(tmp_path)), JOB_NAME="x", DECORUM_NODE="", path_tail=f":{tools}")
    assert r.returncode == 2 and "node is not on PATH" in r.stderr
    assert "pier-launch run" not in r.stdout and not any(c.startswith("pier") for c in marker.read_text().splitlines())


# ---------------------------------------------------------------- W4.24 rule mode (Q-M4-25)

RULE_MODE_CASES = [
    ("", "enforce", {}),
    ("all=enforce", "enforce", {}),
    ("task.close=describe_only thread.join=describe_only", "per_rule", {"task.close": "describe_only", "thread.join": "describe_only"}),
    ("all=enforce task.close=describe_only", "per_rule", {"task.close": "describe_only"}),
]


@pytest.mark.parametrize("value,mode,modes", RULE_MODE_CASES)
def test_q_m4_25_a_dry_run_prints_the_rule_mode_entries_and_its_record(tmp_path: Path, value: str, mode: str, modes: dict) -> None:
    b, marker = tripwire_bin(tmp_path)
    r = launch(tmp_path, b, DRY_RUN="1", N_TASKS="1", RULE_MODE=value)
    assert r.returncode == 0, r.stderr
    assert not marker.exists()
    kw = kwargs_of(pier_line(r.stdout))
    assert kw.get("rule_mode") == (value or None), "one --ak rule_mode with the entries as given; none when unset"
    assert "rule mode: " + json.dumps({"rule_mode": mode, "rule_modes": modes}) in r.stdout


def test_q_m4_25_all_describe_only_maps_every_rule_key_of_the_version(tmp_path: Path) -> None:
    b, _ = tripwire_bin(tmp_path)
    r = launch(tmp_path, b, DRY_RUN="1", N_TASKS="1", RULE_MODE="all=describe_only")
    assert r.returncode == 0, r.stderr
    line = next(x for x in r.stdout.splitlines() if x.startswith("rule mode: "))
    rec = json.loads(line.removeprefix("rule mode: "))
    keys = sorted(p.name[:-3] for p in (BASE / "rules").iterdir() if p.name.endswith(".ts") and not p.name.endswith(".test.ts"))
    assert rec == {"rule_mode": "describe_only", "rule_modes": {k: "describe_only" for k in keys}} and len(keys) == 19


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_q_m4_25_a_real_launch_records_rule_mode_and_rule_modes_in_the_job_config(tmp_path: Path) -> None:
    b, _ = tripwire_bin(tmp_path, ok=("pier", "docker"))
    ds = dataset_file(tmp_path / "splits")
    r = launch(tmp_path, b, DATASET=str(ds), TASK_IDS="a-1", JOB_NAME="attempt-1", FAUX="smoke", DEEPSWE_DIR=str(task_root(tmp_path)),
               RULE_MODE="task.close=describe_only thread.join=describe_only")
    assert r.returncode == 0, r.stderr
    cfg = json.loads((tmp_path / "out" / "jobs" / "attempt-1" / "config.json").read_text())
    assert cfg["decorum"]["rule_mode"] == "per_rule"
    assert cfg["decorum"]["rule_modes"] == {"task.close": "describe_only", "thread.join": "describe_only"}
    assert cfg["agents"][0]["kwargs"]["rule_mode"] == "task.close=describe_only thread.join=describe_only"


# ---------------------------------------------------------------- W3.9 the stop file (cli.md 7.5, R-E-2)


def stop_launch(tmp_path: Path, n: int, concurrency: int, **env: str) -> tuple[subprocess.CompletedProcess, Path]:
    """A real launch of the first n fixture tasks through the entry point and the stand-in Pier, trials run."""
    tmp_path.mkdir(exist_ok=True)
    b, _ = tripwire_bin(tmp_path, ok=("pier", "docker"))
    tsv = tmp_path / "t.tsv"
    tsv.write_text("task\n" + "\n".join(IDS[:n]) + "\n")
    r = launch(tmp_path, b, FAUX="smoke", TASKS=str(tsv), DEEPSWE_DIR=str(task_root(tmp_path)), JOB_NAME="attempt-1",
               CONCURRENCY=str(concurrency), FAKE_PIER_TRIALS="1", DECORUM_STOP_GAP_SEC=env.pop("gap", "0.3"), **env)
    return r, tmp_path / "out" / "jobs" / "attempt-1"


def trials(job: Path) -> dict[str, dict]:
    """task id -> the trial's result.json, for every trial folder of the job (layouts.md 8.1)."""
    out = {}
    for d in job.iterdir():
        if (d / "config.json").is_file() and d.is_dir():
            out[Path(json.loads((d / "config.json").read_text())["task"]["path"]).name] = json.loads((d / "result.json").read_text())
    return out


def stopped_lines(stdout: str) -> list[str]:
    return [ln for ln in stdout.splitlines() if ln.startswith("stopped: ")]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_stop_file_keeps_the_remaining_tasks_from_starting_and_exits_3(tmp_path: Path) -> None:
    """Concurrency 1: the caller creates STOP while the first trial runs; that trial finishes, no other trial folder is
    made, the launcher prints the stopped line (job order) before its summary and exits 3; the job record is added."""
    r, job = stop_launch(tmp_path, 3, 1, FAKE_STOP_ON_START="1")
    assert r.returncode == 3, (r.stdout, r.stderr)
    assert stopped_lines(r.stdout) == ["stopped: 2 task(s) not started: b-2,c-3"]
    assert list(trials(job)) == ["a-1"] and "finished" in trials(job)["a-1"], "the running trial ran to its end"
    assert (job / "STOP").is_file()
    cfg = json.loads((job / "config.json").read_text())
    assert cfg["decorum"]["tasks"] == IDS, "decorum.tasks still lists every task"
    result = json.loads((job / "result.json").read_text())
    assert result["n_total_trials"] == 3 and [t["task_name"] for t in result["trial_results"]] == ["a-1"], \
        "the tasks not started are dropped from Pier's results"
    out = r.stdout
    assert out.index("stopped: ") > out.index("job: ") and "pier exited" not in out


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_stop_file_lets_the_first_concurrency_starts_run(tmp_path: Path) -> None:
    """Concurrency 2: the second start is one of the first CONCURRENCY and creates STOP; both run, the third is kept."""
    r, job = stop_launch(tmp_path, 3, 2, FAKE_STOP_ON_START="2")
    assert r.returncode == 3, (r.stdout, r.stderr)
    assert stopped_lines(r.stdout) == ["stopped: 1 task(s) not started: c-3"]
    assert sorted(trials(job)) == ["a-1", "b-2"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("pier_exit", ["0", "1"])
def test_a_stop_file_created_after_every_start_changes_nothing(tmp_path: Path, pier_exit: str) -> None:
    r, job = stop_launch(tmp_path, 3, 3, FAKE_STOP_ON_START="3", FAKE_PIER_EXIT=pier_exit)
    assert r.returncode == int(pier_exit), (r.stdout, r.stderr)
    assert stopped_lines(r.stdout) == []
    assert sorted(trials(job)) == IDS and (job / "STOP").is_file()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_refill_start_waits_the_gap_after_the_last_trial_end(tmp_path: Path) -> None:
    """Every start after the first CONCURRENCY waits DECORUM_STOP_GAP_SEC (default 10 s) after the last trial end."""
    r, job = stop_launch(tmp_path, 2, 1, gap="1.0", FAKE_TRIAL_SEC="0.1")
    assert r.returncode == 0, (r.stdout, r.stderr)
    t = trials(job)
    assert t["b-2"]["started"] - t["a-1"]["finished"] >= 1.0
    # the first CONCURRENCY starts do not wait
    r, job = stop_launch(tmp_path / "c2", 2, 2, gap="5")
    assert r.returncode == 0, (r.stdout, r.stderr)
    t = trials(job)
    assert abs(t["b-2"]["started"] - t["a-1"]["started"]) < 2


@pytest.mark.parametrize("drop", ["TrialQueue._run_trial", "TrialQueue._execute_trial_with_retries",
                                  "Job._run_trials_with_queue", "version"])
def test_a_pier_without_the_hooked_internals_exits_2_before_launching(tmp_path: Path, drop: str) -> None:
    b, marker = tripwire_bin(tmp_path, ok=("pier", "docker"))
    if drop == "version":
        fake_pier(tmp_path / "fakepier", marker, version="0.3.2")
    r = launch(tmp_path, b, FAUX="smoke", N_TASKS="1", DEEPSWE_DIR=str(task_root(tmp_path)), JOB_NAME="x",
               FAKE_PIER_DROP=drop)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert ("0.3.2" if drop == "version" else drop.split(".")[1]) in r.stderr
    assert "pier-launch run" not in r.stdout and not (tmp_path / "out" / "jobs" / "x").exists()
    assert not marker.exists() or not any(c.startswith("pier ") for c in marker.read_text().splitlines()), "Pier never started"
    # the entry point itself refuses too, before Pier's app runs
    p = subprocess.run([str(PIER_LAUNCH), "run", "-o", str(tmp_path), "--job-name", "y"], capture_output=True, text=True,
                       env={**os.environ, "DECORUM_PIER_PYTHON": str(tmp_path / "fakepier" / "pier-python"),
                            "FAKE_PIER_DROP": drop})
    assert p.returncode == 2 and p.stderr.startswith("pier-launch: ") and not (tmp_path / "y").exists()


def test_the_installed_pier_is_the_pinned_one_with_the_hooks_and_the_gap_defaults_to_10_s() -> None:
    """The real Pier of this environment (the adapter's pinned dependency) passes the entry point's check."""
    from decorum_pier import launch as L

    assert L.check() is None, L.check()
    assert L.gap_sec({}) == 10.0 and L.gap_sec({L.GAP_ENV: "0.5"}) == 0.5
    p = subprocess.run([str(PIER_LAUNCH), "--check"], capture_output=True, text=True,
                       env={**os.environ, "DECORUM_PIER_PYTHON": sys.executable})
    assert p.returncode == 0, p.stderr


def test_pier_launch_loads_the_adapter_of_its_own_tree(tmp_path: Path) -> None:
    """Pier's tool environment may hold an editable install of ANOTHER checkout's adapter (`uv tool install ...
    --with-editable`): pier-launch must still import decorum_pier from the tree it lives in, so the kernel that tree
    stages (found from the package's own path) is the one that runs in the trial."""
    other = tmp_path / "other" / "decorum_pier"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text("WHERE = 'other checkout'\n")
    (other / "launch.py").write_text("raise SystemExit('wrong launch.py')\n")
    py = tmp_path / "py"
    # a stand-in for Pier's python whose site has the OTHER checkout on its path (as an editable .pth would)
    py.write_text(f"#!/bin/bash\nexport PYTHONPATH=\"${{PYTHONPATH:+$PYTHONPATH:}}{other.parent}\"\n"
                  f"exec {sys.executable} -c 'import sys, decorum_pier; print(decorum_pier.__file__)'\n")
    py.chmod(0o755)
    r = subprocess.run([str(PIER_LAUNCH), "--check"], capture_output=True, text=True,
                       env={**os.environ, "DECORUM_PIER_PYTHON": str(py), "PYTHONPATH": ""})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(PIER_LAUNCH.parent / "decorum_pier" / "__init__.py"), r.stdout
