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
BASE0 = ROOT / "decorum" / "versions" / "v000-base0"
BASE = ROOT / "decorum" / "versions" / "v000-base"

RUN_BASELINE = SCRIPTS / "run_baseline.sh"
IDS = ["a-1", "b-2", "c-3"]
# what the script runs besides bash builtins, before a dry run's exit
TOOLS = ["dirname", "awk", "mktemp", "rm", "date", "basename", "sed", "head"]
TRIPWIRE = '#!/bin/sh\necho "$(basename "$0") $*" >> "{marker}"\nexit 1\n'
# A stand-in Pier that does what `pier run` does to the job folder: it makes $JOBS_DIR/$JOB_NAME and writes its job
# config.json (from the command line), unless FAKE_PIER_NO_CONFIG is set; it exits FAKE_PIER_EXIT (default 0).
FAKE_PIER = """#!{python}
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
with open({marker!r}, "a") as f:
    f.write("pier " + " ".join(a) + "\\n")
val = lambda flag: a[a.index(flag) + 1]
job = Path(val("-o")) / val("--job-name")
job.mkdir(parents=True)
if not os.environ.get("FAKE_PIER_NO_CONFIG"):
    kwargs = dict(a[i + 1].split("=", 1) for i, x in enumerate(a) if x == "--ak")
    ids = [a[i + 1] for i, x in enumerate(a) if x == "-i"]
    cfg = {{"job_name": val("--job-name"), "jobs_dir": val("-o"), "n_attempts": 1, "n_concurrent_trials": int(val("-n")),
           "agents": [{{"import_path": val("--agent-import-path"), "model_name": val("-m"), "kwargs": kwargs}}],
           "datasets": [{{"path": val("-p"), "task_names": ids}}]}}
    (job / "config.json").write_text(json.dumps(cfg, indent=4))
sys.exit(int(os.environ.get("FAKE_PIER_EXIT", "0")))
"""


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
            if tool == "pier":  # make the job folder and config.json Pier would make (-o <dir> --job-name <name>)
                body = FAKE_PIER.format(python=sys.executable, marker=str(marker))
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
        # the job record hashes with the kernel's hash.ts (a real launch only)
        "DECORUM_NODE": shutil.which("node") or "",
        **env,
    }
    return subprocess.run(["/bin/bash", str(RUN_BASELINE)], env=full, capture_output=True, text=True, cwd=tmp_path, timeout=60)


def pier_line(stdout: str) -> list[str]:
    [line] = [ln for ln in stdout.splitlines() if ln.startswith("pier run ")]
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
    ({"CONCURRENCY": "0"}, "CONCURRENCY must be a whole number of at least 1"),
    ({"CONCURRENCY": "two"}, "CONCURRENCY must be"),
    ({"JOB_NAME": "bad/name"}, "JOB_NAME must match"),
    ({"JOB_NAME": "-dash"}, "JOB_NAME must match"),
    ({"JOB_NAME": "taken"}, "already exists"),
    ({"DATASET": "{bad_hash}"}, "is not a dataset name or a valid dataset file"),
    ({"DATASET": "{tmp}/missing.json"}, "is not a dataset name or a valid dataset file"),
    ({"DATASET": "no-such-dataset"}, "is not a dataset name or a valid dataset file"),
    ({"RULEBOOK": "base-0"}, "RULEBOOK is no longer read: set VERSION"),
    ({"RULEBOOK": "{tmp}/r.yaml", "VERSION": "v000-base0"}, "RULEBOOK is no longer read: set VERSION"),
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
    for value in ("v000-base0", str(BASE0)):
        r = launch(tmp_path, b, DRY_RUN="1", VERSION=value, JOB_NAME="n")
        assert r.returncode == 0, r.stderr
        assert kwargs_of(pier_line(r.stdout))["version"] == ("v000-base0" if value == "v000-base0" else str(BASE0))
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
    assert d["models"] == {"manager": "moonshotai/kimi-k3", "member": "moonshotai/kimi-k2.7-code"}
    assert d["thinking"] == {"manager": "high", "member": "high"}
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
    r = launch(tmp_path, b, MODE="single", JOB_NAME="single-1", VERSION=str(BASE0), **common)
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


def test_a_real_launch_without_node_exits_2_before_pier(tmp_path: Path) -> None:
    b, marker = tripwire_bin(tmp_path, ok=("pier", "docker"))
    tools = minimal_bin(tmp_path)  # the script's tools, and no node
    for extra in ("mkdir", "grep"):
        (tools / extra).symlink_to(shutil.which(extra))
    r = launch(tmp_path, b, FAUX="smoke", DATASET=str(dataset_file(tmp_path / "splits")), TASK_IDS="a-1",
               DEEPSWE_DIR=str(task_root(tmp_path)), JOB_NAME="x", DECORUM_NODE="", path_tail=f":{tools}")
    assert r.returncode == 2 and "node is not on PATH" in r.stderr
    assert "pier run" not in r.stdout and not any(c.startswith("pier") for c in marker.read_text().splitlines())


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
