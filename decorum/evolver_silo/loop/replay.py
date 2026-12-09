"""`loop/replay.py`: replay an earlier Evolver run's noise trials into one proposer round (`try-proposer.sh`).

The test the owner asked for: is the proposer set up properly end to end on real data, without paying for the team
runs again? An earlier run of this arm (an explore run, a main run, also a free one on the fake or faux backend) has
already run the base `c000` on its EVOLVE dataset: its noise calls `host/c000/eval/noise-<n>/` hold a complete
`results.json` and the trial folders. This module treats those trials as the noise run of a fresh run with the
earlier run's configuration and dataset, then runs round 1 up to the end of stage 0, through the Evolver's own code
(nothing below re-implements a step of a round):

1. `evolve._create_run` makes the run folder (`config.yaml`, `state.json`, `spend.json`, `c000` = the earlier run's
   `c000` version); an explore run's `host/explore/base.json` and `settings.json` are copied, so the noise calls are
   the earlier run's calls, one for one.
2. `evolve.run_noise` makes its noise calls through `ReplayBackend`, whose `_launch` is the only stand-in: instead
   of launching the team runs it copies the earlier call's recorded trial folders into `<out>/jobs/<job>/` (the
   layout `evaluate.sh` leaves) and builds `results.json` with `collect.py`'s own functions (`prepare_call` on the
   very `evaluate.sh` argv `Backend.command` builds, with the run's `trials` block as the launcher variables;
   `score_run`, `Evaluation.check_summary`, which refuses trials of another version, rule mode, team model or
   Silo-Bench engine; `Evaluation.record`, `Evaluation.write`). The loop then collects the attempts, writes the
   evidence, `history.md` and `task_classes.json` (`decisions.write_evidence`, `write_task_classes`).
3. `decisions.GateDecisions.select_parent` and `evolve._new_round` open round 1; `evolve.HANDLERS` run `select`,
   `propose` (`workspace.create` with this arm's `new_version.sh`, `TASK.md`, the evidence digest, one session
   through the chosen proposer, the diff guard, the snapshot) and `stage0` (Silo-Bench's stage 0 check through the
   bridge on the host's copy, then G0.1 to G0.9).
4. It stops after stage 0: before the canary or the full pass (paid team runs), before a repair turn (a second
   session) and before RECORD (which files hook requests into the checkout and removes the workspace), and writes a
   report folder.

Two overrides, because the replay's EVOLVE dataset need not be a file under `decorum/evolver_silo/splits/`:
`ReplayArchive.evolve_dataset` and `ReplayDecisions.task_corpus` read the given dataset file. Nothing of the earlier
run is ever written; its trial folders are copied (APFS clones on macOS).

    python decorum/evolver_silo/loop/replay.py --run <earlier run> --proposer fake|stub-container|claude|codex [options]

`stub-container` is a free proof of the container path: the real `proposer.run` at level `container` (image, egress
network, hardened `docker run`, mounts, supervision, cleanup), but the CLI inside is replaced by a stub that calls no
API: it runs `check_version.py` on the child in the container, prints two stream events and changes nothing.

Also here, for `loop/explore.py`'s `--base-results` (refused in this arm: it imports phase 1's forum trials):
`Trial`, `select_trials` (phase 1's base-1 summary), `ReplayBackend` over a plain list of trials, and the Codex
defaults and `check_image` that `explore.py` shares.
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import dataclasses
import difflib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

import collect
from loop import dataset_file, decisions, evolve, hashes, leak, paths, workspace
from loop import proposer as proposer_lib
from loop.archive import Archive, ArchiveError, read_json, write_text_atomic
from loop.backend import Backend, CheckResult, EvalRequest, ScriptCommands, git_head

EVOLVER = paths.OWN
TREE = paths.TREE
# Phase 1's base-1 run on the owner's host, for `select_trials` (explore.py's --base-results; overridable;
# loop/tests/conftest.py reads the same two variables).
DEFAULT_SUMMARY = Path(os.environ.get("DECORUM_PHASE1_SUMMARY",
                                      "/Users/tawab/Projects/decorum-phase1-notes/base1-hard20-results.md"))
DEFAULT_JOBS = Path(os.environ.get("DECORUM_PHASE1_JOBS", "/Users/tawab/Projects/decorum-phase1-jobs"))
DEFAULT_DATASET = TREE / "base_forum" / "tasks" / "datasets" / "swe-pro-hard-mix-20-14vh-4h-2m.json"
DEFAULT_IMAGE = "decorum-proposer-silo:latest"  # an explicit tag: some Docker image stores do not resolve the bare name
PROPOSERS = ("fake", "stub-container", "claude", "codex")
RUN_STATES = ("select", "propose", "stage0")  # the replay stops at any other state of round 1
NOISE_CALL = re.compile(r"noise-([1-9][0-9]*)")
EXPLORE_RECORDS = ("base.json", "settings.json")  # host/explore/: the shape of the base calls and of a round
# Codex defaults (owner decision O-6; the values of evolver/proposer-codex's config.yaml), used only when the given
# configuration does not already describe a Codex proposer.
CODEX = {"model": "gpt-6.2-sol", "key_env": "OPENAI_API_KEY", "api_host": "api.openai.com",
         "prices": {"gpt-6.2-sol": {"input": 4.00, "output": 15.00, "cache_read": 0.20, "cache_write": 10.00},
                    # the standard-tier prices the owner gave on 2026-12-01 (USD per million tokens; the dearer of
                    # the two cache-write rates): `--proposer-model gpt-6-luna` needs no price flags
                    "gpt-6-luna": {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.25}}}
CLAUDE_API_HOST = "api.anthropic.com"
STUB_KEY = "replay-stub-not-a-key"
TRIAL_LINE = re.compile(r"^- (/\S+)/([^/\s]+)/(instance_[^/\s]+)\s*$")
TABLE_ROW = re.compile(r"^\|\s*\d+\s*\|\s*(\S+)\s*\|.*\|\s*([A-Za-z0-9._-]+)\s*\|\s*[^|]*\|\s*[^|]*\|\s*$")


class ReplayError(Exception):
    """The replay cannot run as asked (exit 2); nothing paid has started."""


# ------------------------------------------------------------------------------------------- trial selection
@dataclass(frozen=True)
class Trial:
    task: str
    source: Path  # the phase-1 trial folder (read only)
    job: str  # the job folder name it was found in
    replay_job: str  # the job name evaluate.sh would have used: attempt-1, attempt-1-resume-N
    attempt: int = 1  # the attempt of the call it is replayed into


def replay_job_name(job: str, first_job: str) -> str:
    """The first job is `attempt-1`; `<first>-resume-N` is `attempt-1-resume-N` (collect.py's JOB_NAME)."""
    if job == first_job:
        return "attempt-1"
    m = re.fullmatch(re.escape(first_job) + r"-resume-([1-9][0-9]*)", job)
    if not m:
        raise ReplayError(f"job {job} is neither {first_job} nor {first_job}-resume-N")
    return f"attempt-1-resume-{m.group(1)}"


def select_trials(summary: Path, jobs_dir: Path | None, tasks: tuple[str, ...]) -> list[Trial]:
    """Exactly one trial per dataset task: the summary's "Trial folders" list (re-rooted under `jobs_dir`, or where
    the list says when `jobs_dir` is None), each checked against the per-task table (the job that holds the kept
    trial) and against its own `config.json`."""
    text = summary.read_text(encoding="utf-8")
    lines = [m for line in text.splitlines() if (m := TRIAL_LINE.match(line))]
    roots = {m.group(1) for m in lines}
    if jobs_dir is None and len(roots) > 1:
        raise ReplayError(f"{summary}: the trial folders lie under {len(roots)} job roots; give the jobs folder")
    jobs_dir = Path(jobs_dir) if jobs_dir is not None else Path(next(iter(roots), "."))
    listed = [(m.group(2), m.group(3)) for m in lines]
    rows = [(m.group(1), m.group(2)) for line in text.splitlines() if (m := TABLE_ROW.match(line))]
    if not listed:
        raise ReplayError(f"{summary}: no trial folder lines ('- /.../<job>/<trial>')")
    jobs = sorted({job for job, _ in listed}, key=len)
    first = jobs[0]
    found: dict[str, Trial] = {}
    for job, name in listed:
        folder = jobs_dir / job / name
        if not (folder / "config.json").is_file():
            raise ReplayError(f"{folder}: not a trial folder (no config.json)")
        task = collect.trial_task(folder)
        if task not in tasks:
            raise ReplayError(f"{folder}: task {task} is not a task of the dataset")
        if task in found:
            raise ReplayError(f"two trials for {task}: {found[task].source} and {folder}")
        matches = [r_job for prefix, r_job in rows if task.startswith(f"instance_{prefix}")]
        if rows and (len(matches) != 1 or matches[0] != job):
            raise ReplayError(f"{folder}: the per-task table names job {matches or 'none'} for {task}")
        found[task] = Trial(task, folder, job, replay_job_name(job, first))
    missing = [t for t in tasks if t not in found]
    if missing:
        raise ReplayError(f"no trial for {len(missing)} task(s): {', '.join(missing)}")
    return [found[t] for t in tasks]


def copy_tree(src: Path, dest: Path) -> None:
    """A copy that never writes into `src`: an APFS clone on macOS (no extra disk), else a plain copy."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Darwin" and subprocess.run(["cp", "-cR", str(src), str(dest)],
                                                         capture_output=True).returncode == 0:
        return
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest, symlinks=True)


def _finished_at(trial: Trial) -> str:
    result = collect.read_dict(trial.source / "result.json") or {}
    return str(result.get("finished_at") or "")


# ------------------------------------------------------------------------------------------- the seams
class ReplayArchive(Archive):
    """The real archive; only the EVOLVE split file is read from the replay dataset (not `splits/`)."""

    def __init__(self, run_dir: Path, dataset_path: Path):
        super().__init__(run_dir)
        self.dataset_path = Path(dataset_path)

    def evolve_dataset(self) -> dataset_file.Dataset:
        if self._dataset is None:
            dataset = dataset_file.load(self.dataset_path)
            if dataset.ref != self.evolve_ref():
                raise ArchiveError(f"{self.dataset_path} is {dataset.ref}, the run's is {self.evolve_ref()}")
            self._dataset = dataset
        return self._dataset


class ReplayDecisions(decisions.GateDecisions):
    """The real gates; G0.7's corpus is the replay dataset's task text (there is no VALIDATION or TEST split)."""

    def __init__(self, archive: Archive, tree: Path, dataset_path: Path):
        super().__init__(archive, tree)
        self.dataset_path = Path(dataset_path)

    def task_corpus(self) -> leak.Corpus:
        g = self.cfg["gates"]
        return leak.load_corpus({"evolve": self.dataset_path}, span=g["leak_span_tokens"],
                                allow=g["leak_allow_tokens"])


def script_commands(tree: Path, log_dir: Path, gate_timeout_sec: float) -> ScriptCommands:
    """This arm's stage 0 check (the bridge's) and `new_version.sh` as the loop runs them (`backend.ScriptCommands`)."""
    return ScriptCommands(tree, log_dir=log_dir, gate_timeout_sec=gate_timeout_sec)


class ReplayBackend(Backend):
    """`evaluate.sh` on already-run trials: `_launch` lays the trial folders out as `evaluate.sh` would and writes
    `results.json` with `collect.py`'s functions. `check` and `new_version` are `commands`' (the real ones).

    `calls` maps a call's out folder name (`noise-1`) to its trials (each with its attempt); without it every call
    gets `trials`. `collect.prepare_call` reads the team's model from the environment, as `evaluate.sh` would: here
    `trial_env` (the run's `trials` block as launcher variables, `proposer.trial_env`) with a call's `call_env` (the
    model and thinking setting the earlier call recorded) over it."""

    takes_lock = False  # nothing is launched

    def __init__(self, run_dir: Path, trials: list[Trial], commands, *, calls: dict[str, list[Trial]] | None = None,
                 trial_env: dict[str, str] | None = None, call_env: dict[str, dict[str, str]] | None = None,
                 **kwargs):
        super().__init__(run_dir, **kwargs)
        self.trials, self.calls, self.commands, self.notes = trials, calls, commands, []
        self.trial_env, self.call_env = dict(trial_env or {}), dict(call_env or {})

    def _launch(self, req: EvalRequest, on_progress=None) -> tuple[int | None, bool]:
        argv = self.command(req)[1:]  # exactly what evaluate.sh would get
        if (req.out / "results.json").exists():
            return 0, False
        trials = self.trials if self.calls is None else self.calls.get(req.out.name)
        if not trials:
            raise ReplayError(f"there are no trials to replay as the call {req.out.name}")
        with mock.patch.dict(os.environ, {**self.trial_env, **self.call_env.get(req.out.name, {})}):
            call = collect.prepare_call(collect.parse_args(argv))
        # labelled with the run's locked kernel: the hash the loop requires of results.json (no Silo trial runs it)
        call = dataclasses.replace(call, kernel_sha256=self.kernel_sha256)
        attempts = sorted({t.attempt for t in trials})
        if attempts != list(range(1, call.attempts + 1)) or {t.task for t in trials} != set(call.tasks) or \
                any(len([t for t in trials if t.attempt == a]) != len(call.tasks) for a in attempts):
            raise ReplayError(f"the call {req.out.name} asks for {call.attempts} attempt(s) of {len(call.tasks)} "
                              f"task(s); the trials to replay are not one per task and attempt of those")
        log = collect.Log()
        req.out.mkdir(parents=True, exist_ok=True)
        log.open(req.out / "evaluate.log")
        try:
            log(f"replay: {len(trials)} trial(s) in place of a launcher job (loop/replay.py)")
            ev = collect.Evaluation(call, log)
            kernels: dict[str, set[str]] = {}
            engines: dict[str, set[str]] = {}
            for attempt in attempts:
                mine = [t for t in trials if t.attempt == attempt]
                first = min((t.replay_job for t in mine), key=lambda j: (len(j), j))
                ev.results["attempts"].append({"attempt": attempt, "job": first, "started_at": collect.now(),
                                               "complete": False, "trials": []})
                for trial in sorted(mine, key=lambda t: (_finished_at(t), t.task)):
                    folder = req.out / "jobs" / trial.replay_job / trial.source.name
                    copy_tree(trial.source, folder)
                    run = collect.score_run(folder, trial.task, call.mode, log)
                    summary = dict(run.summary or {})
                    kernel = summary.pop("kernel", None)  # phase 1's forum trials ran older kernels (explore.py)
                    if isinstance(kernel, dict):
                        kernels.setdefault(str(kernel.get("sha256")), set()).add(trial.task)
                    engine = (summary.get("silo") or {}).get("sha256") if isinstance(summary.get("silo"), dict) \
                        else None
                    if engine:
                        engines.setdefault(str(engine), set()).add(trial.task)
                    # version, rule mode, team model, limits, Silo-Bench engine: the collector's own checks
                    ev.check_summary(summary or None, str(folder))
                    ev.accounted.add(folder)
                    ev.record(attempt, run)
                ev.entry(attempt)["complete"] = True
            ev.results["complete"] = True
            ev.write()
            self.notes.append({"call": req.out.name, "trials": len(trials),
                               "kernels": {k: sorted(v) for k, v in kernels.items()},
                               "engines": {k: sorted(v) for k, v in engines.items()}})
            log("replay: results.json complete")
        finally:
            log.close()
        return 0, False

    def dry_run(self, req: EvalRequest) -> int:
        return 0

    def check(self, version_dir: Path, out_dir: Path, env: dict, workspace: bool = False) -> CheckResult:
        return self.commands.check(version_dir, out_dir, env, workspace)

    def new_version(self, parent: str, name: str, dest: Path, cwd: Path) -> int:
        return self.commands.new_version(parent, name, dest, cwd)


# ------------------------------------------------------------------------------------------- the earlier run
@dataclass(frozen=True)
class SourceRun:
    """An earlier run of this arm whose noise run is complete: its frozen configuration, its state, its base
    version, and the recorded trials of each noise call (`calls`: `noise-<n>` -> trials)."""
    run_dir: Path
    config: dict
    state: dict
    calls: dict[str, list[Trial]]
    call_env: dict[str, dict[str, str]]  # per call: the launcher's model variables its results.json records

    @property
    def base_version(self) -> Path:
        return self.run_dir / "candidates" / "c000" / "version"

    @property
    def dataset_ref(self) -> str:
        return f"{self.state['dataset']['name']}@{self.state['dataset']['hash']}"


def source_run_dir(value: str, tree: Path) -> Path:
    """`--run`: a run folder path, or a run id under the tree's `decorum/evolver_silo/runs/`."""
    path = Path(value).expanduser()
    if not path.is_dir() and "/" not in value:
        path = paths.runs(tree) / value
    if not path.is_dir():
        raise ReplayError(f"--run {value}: no such run folder")
    return path.resolve()


def recorded_trials(call_dir: Path) -> tuple[list[Trial], dict[str, str]]:
    """The trial each task recorded in each attempt of one complete call (`results.json`), found under the call's
    own `jobs/` (so a run folder copied from another machine still works), and the launcher's model variables the
    call recorded (`models`, `thinking`). A run that a retry replaced is not replayed: the recorded one stands for
    the task."""
    try:
        results = read_json(call_dir / "results.json")
    except (OSError, ValueError) as e:
        raise ReplayError(f"{call_dir}: no readable results.json ({e})") from None
    if results.get("complete") is not True or results.get("stopped") is not None:
        raise ReplayError(f"{call_dir}: the call is not complete (complete {results.get('complete')}, stopped "
                          f"{results.get('stopped')}); finish the earlier run's noise run first")
    trials = []
    for entry in results.get("attempts") or []:
        for t in entry.get("trials") or []:
            parts = Path(t["trial_dir"]).parts
            if len(parts) < 5 or parts[-2:] != ("agent", "decorum") or parts[-5] != "jobs":
                raise ReplayError(f"{call_dir}: trial_dir {t['trial_dir']} is not <out>/jobs/<job>/<trial>/agent/decorum")
            job, name = parts[-4], parts[-3]
            folder = call_dir / "jobs" / job / name
            if not (folder / "result.json").is_file():
                raise ReplayError(f"{folder}: the recorded trial folder is missing (no result.json)")
            trials.append(Trial(t["task"], folder, job, job, int(entry["attempt"])))
    models, thinking = results.get("models") or {}, results.get("thinking") or {}
    env = {name: str(value) for name, value in (("AUTHORITY_MODEL", models.get("manager")),
                                                 ("WORKER_MODEL", models.get("member")),
                                                 ("AUTHORITY_THINKING", thinking.get("manager")),
                                                 ("WORKER_THINKING", thinking.get("member"))) if value}
    return trials, env


def load_source(value: str, tree: Path) -> SourceRun:
    """The earlier run named by `--run`, checked: a complete noise run (`task_classes.json`), every noise call
    complete, the calls `noise-1` .. `noise-N` its configuration and explore records say it made."""
    run_dir = source_run_dir(value, tree)
    for name in ("state.json", "config.yaml"):
        if not (run_dir / name).is_file():
            raise ReplayError(f"{run_dir} is not an Evolver run folder (no {name})")
    if not (run_dir / "task_classes.json").is_file():
        raise ReplayError(f"{run_dir}: its noise run is not complete (no task_classes.json); run it first, e.g. "
                          "evolve-continue.sh --run <it> --rounds 0")
    cfg = yaml.safe_load((run_dir / "config.yaml").read_text(encoding="utf-8"))
    state = read_json(run_dir / "state.json")
    eval_dir = run_dir / "host" / "c000" / "eval"
    found = sorted(((int(m.group(1)), d) for d in (eval_dir.iterdir() if eval_dir.is_dir() else [])
                    if (m := NOISE_CALL.fullmatch(d.name))), key=lambda x: x[0])
    base = run_dir / "host" / "explore" / "base.json"
    one_call = cfg["run"]["kind"] == "explore" and base.is_file() and read_json(base).get("base_call") == "one"
    wanted = 1 if one_call else int(cfg["noise"]["passes"])
    if [n for n, _ in found] != list(range(1, wanted + 1)):
        raise ReplayError(f"{run_dir}: noise calls {[d.name for _, d in found]}, but its configuration makes "
                          f"noise-1 .. noise-{wanted}")
    recorded = {d.name: recorded_trials(d) for _, d in found}
    if not (run_dir / "candidates" / "c000" / "version" / "manifest.json").is_file():
        raise ReplayError(f"{run_dir}: no c000 version folder")
    return SourceRun(run_dir, cfg, state, {k: v[0] for k, v in recorded.items()},
                     {k: v[1] for k, v in recorded.items()})


def source_dataset(source: SourceRun, tree: Path, given: str | None) -> dataset_file.Dataset:
    """The earlier run's EVOLVE dataset: `--dataset`, else what its `datasets.evolve` names in this tree; it must be
    the one the earlier run recorded (`state.dataset`)."""
    if given:
        path = Path(given).expanduser()
    else:
        named = source.config["datasets"]["evolve"]
        path = dataset_file.resolve(tree, named) if dataset_file.is_path(named) else paths.splits(tree) / f"{named}.json"
    if not path.is_file():
        raise ReplayError(f"the earlier run's dataset {path} is not here: give it with --dataset")
    dataset = dataset_file.load(path)
    if dataset.ref != source.dataset_ref:
        raise ReplayError(f"{path} is {dataset.ref}; the earlier run's dataset is {source.dataset_ref}")
    return dataset


def apply_silo_paths(args: argparse.Namespace, trials: dict) -> None:
    """`--tasks-dir`, `--silo-bench-dir` and `--python` become `SILO_TASKS_DIR`, `SILO_BENCH_DIR` and `SILO_PYTHON`
    (the task text the evidence and G0.7 read; the stage 0 check). Unset ones come from the earlier run's `trials`
    block when its paths exist on this machine, else the environment and this arm's defaults apply."""
    for value, key, name in ((args.tasks_dir, "tasks_dir", "SILO_TASKS_DIR"),
                             (args.silo_bench_dir, "silo_bench_dir", "SILO_BENCH_DIR"),
                             (args.python, "python", "SILO_PYTHON")):
        if value:
            os.environ[name] = str(Path(value).expanduser())
        elif not os.environ.get(name) and trials.get(key) and Path(str(trials[key])).expanduser().exists():
            os.environ[name] = str(Path(str(trials[key])).expanduser())


# ------------------------------------------------------------------------------------------- proposers
def codex_supported() -> bool:
    return hasattr(proposer_lib, "cli_profile")


def stub_command(child: str) -> list[str]:
    """The stub CLI of `stub-container`: no API call; it runs this arm's `check_version.py` on the child as a session
    would and prints two stream events."""
    script = (
        'echo \'{"type":"system","subtype":"init","session_id":"replay-stub"}\'\n'
        f'python3 repo/decorum/evolver_silo/silo/check_version.py repo/decorum/versions/{child} '
        '> /work/tmp/stub-check.log 2>&1; rc=$?\n'
        'printf \'{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":'
        '"stub: %s, check_version.py exited %s"}]}}\\n\' "$(python3 --version)" "$rc"\n'
        'echo \'{"type":"result","subtype":"success","is_error":false,"session_id":"replay-stub",'
        '"total_cost_usd":0.0001,"result":"stub session: no change"}\'\n')
    return ["sh", "-c", script]


class StubContainerProposer(evolve.ClaudeCodeProposer):
    """The real container session with the CLI swapped for `stub_command` (free; see the module doc)."""

    def run(self, ws, context, launch):
        empty = Path(launch.log).parent / "stub-trial.env"  # never the operator's ENV_FILE: nothing of it is read
        write_text_atomic(empty, "")
        launch = dataclasses.replace(launch, trial_env_file=empty)
        with mock.patch.object(proposer_lib, "build_command", lambda *a, **k: stub_command(ws.child)), \
                _env(self.cfg["proposer"]["key_env"], STUB_KEY):
            return evolve._session_fields(proposer_lib.run(ws, self.cfg, launch))


@contextmanager
def _env(name: str, value: str):
    old = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old


def make_proposer(kind: str, cfg: dict):
    if kind == "fake":
        from loop.fake.proposer import FakeProposer
        from loop.fake.scenario import Scenario
        return FakeProposer(Scenario({"proposer": {"cost_usd": 0.01, "model": "fake-proposer"}}),
                            cfg["proposer"]["isolation_level"])
    if kind == "stub-container":
        return StubContainerProposer(cfg)
    return evolve.ClaudeCodeProposer(cfg)


# ------------------------------------------------------------------------------------------- configuration
def _placeholder(value: object) -> bool:
    return not isinstance(value, str) or value.startswith("<")


def build_config(base: dict, args: argparse.Namespace) -> dict:
    """The earlier run's configuration (eval mode, team model, limits, gates, surface as they are) with the replay's
    own values: the slug, the chosen proposer and its cap and timeout, a kept workspace. The backend is `local`: a
    replayed call names a real launcher call, whatever backend made the trials."""
    cfg = json.loads(json.dumps(base))
    cfg["run"]["slug"] = "replay"
    cfg["backend"] = "local"
    cfg["workspace"] = {"root": str(Path(args.workspace_root).expanduser()), "keep": True}
    p = cfg["proposer"]
    p["kind"] = "fake" if args.proposer == "fake" else "claude_code"
    if args.proposer == "fake":
        p["model"] = "fake-proposer"
    p["fallback_cost_usd"] = float(args.max_cost_usd)
    p["timeout_sec"] = int(args.timeout_sec)
    if args.proposer == "codex":
        described = p.get("cli") == "codex"
        p["cli"] = "codex"
        for key in ("model", "key_env", "api_host"):
            if not described or _placeholder(p.get(key)):
                p[key] = CODEX[key]
        p["prices"] = {**CODEX["prices"], **(p.get("prices") or {})} if described else dict(CODEX["prices"])
    elif args.proposer in ("claude", "stub-container"):
        p["cli"] = "claude"
        if _placeholder(p.get("api_host")) or p.get("api_host") == CODEX["api_host"]:
            p["api_host"] = CLAUDE_API_HOST
        if args.proposer == "stub-container":
            p["model"] = "stub"
    if args.model:
        p["model"] = args.model
    if args.key_env:
        p["key_env"] = args.key_env
    if args.image or _placeholder(p.get("container_image")) or p.get("container_image") == "none":
        p["container_image"] = args.image or DEFAULT_IMAGE
    if args.proposer == "claude" and _placeholder(p.get("model")):
        raise ReplayError("--proposer claude needs --model <id> (the configuration has none)")
    return cfg


# ------------------------------------------------------------------------------------------- the replay
def check_image(image: str, binary: str) -> None:
    """Before a paid session: the image exists and holds the CLI (an image built before evolver/proposer-codex has
    no `codex`). Free: one `docker run` of `command -v`."""
    done = proposer_lib.run_docker(["run", "--rm", image, "sh", "-c", f"command -v {binary}"], 120)
    if done.returncode != 0:
        raise ReplayError(f"the image {image} is missing or has no {binary} CLI: rebuild it with "
                          f"docker build -t {image} decorum/evolver_silo/loop/container")


def run_replay(args: argparse.Namespace, tree: Path = TREE) -> Path:
    if args.proposer == "codex" and not codex_supported():
        raise ReplayError("this checkout's loop/proposer.py has no Codex CLI support: --proposer codex would start "
                          "the Claude CLI")
    source = load_source(args.run, tree)
    base = source.config if not args.config else yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    apply_silo_paths(args, base.get("trials") or {})
    dataset = source_dataset(source, tree, args.dataset)
    for task in dataset.tasks:  # the evidence and G0.7 read every task's text: refuse before anything is made
        dataset_file.task_text(dataset.benchmark, task)
    lock = read_json(paths.kernel_lock(tree))
    if hashes.hash_kernel(tree / "decorum") != lock["kernel_sha256"]:
        raise ReplayError("hash kernel of this tree differs from kernel.lock (EA-13)")
    commit = git_head(tree)
    if commit is None:
        raise ReplayError(f"{tree} is not a git checkout")
    cfg = build_config(base, args)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_dir = Path(args.out).expanduser().resolve() if args.out else paths.runs(tree) / "replay" / stamp
    if not workspace.RUN_ID.fullmatch(run_dir.name):
        raise ReplayError(f"the run folder's name {run_dir.name!r} must match {workspace.RUN_ID.pattern}")
    if run_dir.exists():
        raise ReplayError(f"{run_dir} already exists: give another --out")
    if args.proposer in ("claude", "codex"):
        check_image(cfg["proposer"]["container_image"], "codex" if args.proposer == "codex" else "claude")
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir()
    started = datetime.now(timezone.utc)
    raw = yaml.safe_dump(cfg, sort_keys=False).encode()
    evolve._create_run(run_dir, raw, cfg, lock, {"name": dataset.slug, "hash": dataset.hash,
                                                 "tasks": list(dataset.tasks)},
                       commit, source.base_version, evolve.reserved_final_usd(cfg, 0, 0))
    for name in EXPLORE_RECORDS:  # the earlier run's base-call shape and round settings
        if (source.run_dir / "host" / "explore" / name).is_file():
            (run_dir / "host" / "explore").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source.run_dir / "host" / "explore" / name, run_dir / "host" / "explore" / name)
    archive = ReplayArchive(run_dir, dataset.path)
    st = archive.state()
    backend = ReplayBackend(run_dir, [], script_commands(tree, run_dir / "host", cfg["stage0"]["gate_timeout_sec"]),
                            calls=source.calls, trial_env=proposer_lib.trial_env(cfg.get("trials")),
                            call_env=source.call_env,
                            label=cfg["backend"], kernel_sha256=st["kernel_sha256"],
                            harness_commit=st["harness_commit"], retry_infra=cfg["eval"]["retry_infra"],
                            concurrency_total=cfg["eval"]["concurrency_total"], lock_path=cfg["eval"]["lock_path"],
                            evaluate_sh=paths.evaluate_sh(tree))
    ctx = evolve.Ctx(run_dir=run_dir, tree=tree, archive=archive, config=archive.config(),
                     dataset={"path": dataset.path, "name": dataset.slug, "hash": dataset.hash, "ref": dataset.ref,
                              "tasks": list(dataset.tasks), "task_meta": dict(dataset.task_meta)},
                     backend=backend, proposer=make_proposer(args.proposer, archive.config()),
                     decisions=ReplayDecisions(archive, tree, dataset.path), log=evolve.Log(archive))
    notes: list[str] = []
    stopped = None
    try:
        evolve._check_kernel(ctx)
        evolve._claim_workspaces(ctx)
        archive.update_state(isolation_level=evolve.isolation(ctx, None))
        archive.update_state(phase="noise")
        try:
            evolve.run_noise(ctx)
        except evolve.Exit as e:
            if e.code != evolve.HOLD:
                raise
            notes.append(f"the noise health checks set a hold (a real run would pause here): {e}")
        counts = read_json(run_dir / "task_classes.json")["counts"]
        never_min, always_min = decisions.class_minimums(cfg)
        if counts["never"] < never_min or counts["always"] < always_min:
            stopped = (f"05 XP-13 remedy: {counts['never']} never-passed and {counts['always']} always-passed "
                       f"tasks (at least {never_min} and {always_min}); a real run would start no round")
        else:
            archive.update_state(phase="rounds")
            selection = ctx.decisions.select_parent(1)
            if selection is None:
                stopped = "SEL-6: no parent with never-passed tasks"
            else:
                cid = evolve._new_round(ctx, selection)
                drive(ctx, cid)
    except evolve.Exit as e:
        stopped = f"the loop exited {e.code}: {e}"
    ended = datetime.now(timezone.utc)
    return write_report(ctx, args, source, notes, stopped, started, ended)


def drive(ctx: evolve.Ctx, cid: str) -> None:
    """`evolve.run_candidate`, stopped at the first state the replay does not run (any but `RUN_STATES`)."""
    while True:
        stage = ctx.archive.get(cid)["stage"]
        if stage not in RUN_STATES:
            return
        following = evolve.HANDLERS[stage](ctx, cid)
        ctx.archive.advance(cid, following)
        ctx.log.event("transition", candidate=cid, state=stage, to=following)
        ctx.log.say(f"r{ctx.archive.get(cid)['round']} {cid} {stage} -> {following}")


# ------------------------------------------------------------------------------------------- report
def version_diff(parent: Path, child: Path, parent_label: str = "v000-base", child_label: str = "candidate") -> str:
    """A unified diff of `rulebook.py`, `wiring.json` and `manifest.json` (every file a Silo version folder holds)
    between two version folders."""
    names = sorted({str(p.relative_to(root)) for root in (parent, child) if root.is_dir()
                    for p in root.rglob("*") if p.is_file()})
    out = []
    for name in names:
        a = (parent / name).read_text(encoding="utf-8", errors="replace").splitlines(True) \
            if (parent / name).is_file() else []
        b = (child / name).read_text(encoding="utf-8", errors="replace").splitlines(True) \
            if (child / name).is_file() else []
        out += difflib.unified_diff(a, b, f"{parent_label}/{name}", f"{child_label}/{name}")
    return "".join(out)


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None


def _json(path: Path):
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def metered_line(cfg: dict, result: dict, run_dir: Path, ws_path: Path | None) -> str:
    """What the session's own records show it spent (its log and, for Codex, its rollouts), beside the charge: a
    charge of `estimate` can be the fallback floor of an unclean end, not money known to be spent."""
    try:
        metered = proposer_lib.metered_usd(SimpleNamespace(home=ws_path / "home"), cfg, run_dir / result["log"]) \
            if ws_path else 0.0
    except OSError:
        metered = 0.0
    if result.get("cost_source") != "estimate":
        return f"- metered usage ${metered:.4f}"
    if metered <= 0:
        return (f"- **no usage metered; charged the estimate** (${result['cost_usd']}: the fallback floor of a "
                "session that did not finish cleanly, not money known to be spent)")
    return (f"- metered usage ${metered:.4f}; **charged the estimate** (${result['cost_usd']}: at least the fallback "
            "for a session that did not finish cleanly)")


def write_report(ctx: evolve.Ctx, args, source: SourceRun, notes: list[str], stopped: str | None,
                 started: datetime, ended: datetime) -> Path:
    run_dir, archive, cfg = ctx.run_dir, ctx.archive, ctx.config
    report = run_dir / "report"
    report.mkdir(exist_ok=True)
    cid = "c001" if (archive.candidates_dir / "c001" / "meta.json").exists() else None
    meta = archive.get(cid) if cid else None
    pdir = archive.host_dir / cid / "proposer" if cid else None
    cand = archive.candidates_dir / cid if cid else None
    result = _json(pdir / "result-1.json") if pdir else None
    decision = archive.decision(cid) if cid else None
    classes = _json(run_dir / "task_classes.json") or {}
    index = archive.candidates_dir / "c000" / "tasks" / "index.md"
    shutil.copyfile(index, report / "evidence-index.md") if index.is_file() else None
    for name, src in (("history.md", run_dir / "history.md"), ("task_classes.json", run_dir / "task_classes.json")):
        if src.is_file():
            shutil.copyfile(src, report / name)
    ws_path = workspace.workspace_path(evolve.sources(ctx), cid) if cid else None
    evidence = ws_path / "evidence" if ws_path else None
    trial_mds = sorted(evidence.rglob("trial.md")) if evidence and evidence.is_dir() else []
    diff = version_diff(archive.version_dir("c000"), archive.version_dir(cid)) if cid and archive.version_dir(cid).is_dir() else ""
    write_text_atomic(report / "candidate.diff", diff)
    for name in ("TASK.md", "workspace.diff", "failure-digest.md"):
        if pdir and (pdir / name).is_file():
            shutil.copyfile(pdir / name, report / name)
    check_records = _json(cand / "stage0" / "check-result.json") if cand else None
    host_check = archive.host_dir / cid / "stage0" / "try-1" / "check-result.json" if cid else None
    gate = _json(host_check) if host_check else None
    spend = archive.spend()["entries"]
    session_cost = [e for e in spend if e["bucket"] in ("proposer", "repair")]
    noise_cost = sum(e["usd"] for e in spend if e["bucket"] == "noise")
    limits, size = cfg["limits"], (meta or {}).get("size")
    fails = [r for r in (check_records or []) if r.get("status") == "fail"]
    stage = (meta or {}).get("stage")
    next_step = {"canary": "stage 0 PASSED: a real round would now run the canary (paid trials)",
                 "full": "stage 0 PASSED: a real round would now run the full pass (paid trials)",
                 "repair": "stage 0 FAILED with a repairable finding: a real round would now run the one repair turn",
                 "record": "the round ENDED early (see the decision)", None: "no round was started"}.get(stage, stage)
    config_name = f"`{args.config}`" if args.config else "the earlier run's"
    L = [f"# Proposer replay {run_dir.name}", "",
         f"Proposer `{args.proposer}` (model `{cfg['proposer']['model']}`), the noise trials of "
         f"`{source.run_dir}`, config {config_name}; "
         f"started {started:%Y-%m-%d %H:%M:%SZ}, took {(ended - started).total_seconds():.0f} s.", "",
         "## Outcome", "", f"- **{next_step}**."]
    if stopped:
        L.append(f"- Stopped: {stopped}")
    if decision:
        L.append(f"- Decision: `{decision['outcome']}`: {decision['summary']}")
    L += [f"- Note: {n}" for n in notes]
    L += ["", "## Session", ""]
    if result:
        L += [f"- exit code {result['exit_code']}, timed out {result['timed_out']}, launch failed "
              f"{result['launch_failed']}, isolation level `{result['isolation_level']}`",
              f"- duration {result['duration_sec']} s; cost ${result['cost_usd']} ({result['cost_source']})"
              + ("  (fake/stub: no money spent)" if args.proposer in ("fake", "stub-container") else ""),
              f"- session log: `{run_dir / result['log']}`"]
        L.append(metered_line(cfg, result, run_dir, ws_path))
    else:
        L.append("- no session result (see Outcome)")
    L += ["- ledger, proposer buckets: " + (", ".join(f"{e['id']} ${e['usd']} ({e['source']})" for e in session_cost)
                                             or "none")]
    L += ["", "## Stage 0", ""]
    if size:
        L += ["| measure | candidate | limit |", "|---|---|---|"]
        L += [f"| {k} | {size.get(k)} | {limits.get(k)} |" for k in ("changed_lines", "version_bytes")]
        L.append("")
    if gate is not None:
        counts = {s: sum(r.get("status") == s for r in gate) for s in ("pass", "fail", "skip")}
        L.append(f"- Silo-Bench's stage 0 check (validators, then the scripted team run; host copy, "
                 f"`host/{cid}/stage0/try-1/`): {counts['pass']} pass, {counts['fail']} fail, {counts['skip']} skip")
    if check_records is not None:
        L.append(f"- stage 0 records (`candidates/{cid}/stage0/check-result.json`): {len(fails)} fail")
        L += [f"  - `{r.get('step')}` {r.get('code')}: {r.get('message')}" for r in fails[:20]]
    L += ["", "## What the proposer changed", "", f"`report/candidate.diff` ({len(diff.splitlines())} lines; "
          "`rulebook.py`, `wiring.json` and `manifest.json` against c000).", ""]
    proposal = _read(cand / "proposal.md") if cand else None
    plan = _read(cand / "check_plan.json") if cand else None
    L += ["### proposal.md (the proposer's own rationale)", "", proposal.strip() if proposal else "(none)", "",
          "### check_plan.json", "", "```json", plan.strip() if plan else "(none)", "```", ""]
    replayed = sum(len(v) for v in source.calls.values())
    L += ["## Evidence the proposer saw", "",
          f"- {replayed} trials of `{source.run_dir.name}` replayed as its noise call(s) "
          f"{', '.join(source.calls)}; noise ledger ${noise_cost:.2f} (spent by the earlier run, not now)",
          f"- workspace: `{ws_path}` (kept)", f"- `trial.md` files in its evidence: {len(trial_mds)}",
          f"- evidence index `report/evidence-index.md`: "
          f"{index.stat().st_size if index.is_file() else 0} bytes, "
          f"{len(index.read_text().splitlines()) if index.is_file() else 0} lines",
          f"- task classes: {classes.get('counts')}",
          f"- health checks passed: {(classes.get('health') or {}).get('passed')}"]
    for note in ctx.backend.notes:
        L.append(f"- {note['call']}: {note['trials']} trial(s); Silo-Bench engine(s) they ran on: "
                 + ("; ".join(f"{k[:12]} ({len(v)} task(s))" for k, v in note["engines"].items()) or "none named"))
    L += ["", "## Files", "", f"- run folder: `{run_dir}`", f"- evolve log: `{archive.host_dir / 'evolve.log'}`",
          "- report folder: this folder (`candidate.diff`, `evidence-index.md`, `history.md`, `task_classes.json`, "
          "`TASK.md`, `failure-digest.md`, `workspace.diff`)", "",
          "## How this differs from a real round", "",
          "- The noise trials are the earlier run's, copied; no team run ran again. Each task's recorded trial is "
          "replayed; a run that a retry replaced is not (its cost was the earlier run's). collect.py's combine check "
          "ran on every trial (version, rule mode, team model, limits, Silo-Bench engine).",
          "- G0.7's leak corpus holds only the EVOLVE dataset's tasks (the replay has no VALIDATION or TEST split).",
          "- The replay stops after stage 0: before the canary or the full pass (paid team runs), before a repair "
          "turn and before RECORD (no hook requests are filed into the checkout; the workspace is kept)."]
    write_text_atomic(report / "report.md", "\n".join(L) + "\n")
    return report


# ------------------------------------------------------------------------------------------- command line
def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="try-proposer.sh", description=__doc__.split("\n\n")[0])
    p.add_argument("--run", required=True,
                   help="the earlier run whose noise trials are replayed: a run folder, or a run id under "
                        "decorum/evolver_silo/runs/")
    p.add_argument("--proposer", choices=PROPOSERS, default="fake")
    p.add_argument("--config", help="run configuration (default: the earlier run's; its eval mode and team model "
                                    "must match the trials)")
    p.add_argument("--dataset", help="the earlier run's dataset file (default: what its datasets.evolve names here)")
    p.add_argument("--tasks-dir", help="Silo-Bench task folders (SILO_TASKS_DIR)")
    p.add_argument("--silo-bench-dir", help="the Silo-Bench checkout for the stage 0 check (SILO_BENCH_DIR)")
    p.add_argument("--python", help="a Python with Silo-Bench's packages (SILO_PYTHON)")
    p.add_argument("--max-cost-usd", type=float, default=10.0, help="the session's cost cap")
    p.add_argument("--timeout-sec", type=int, default=900, help="the session's time limit")
    p.add_argument("--model", help="proposer model id (default: codex gpt-6.2-sol; claude: the config's)")
    p.add_argument("--key-env", help="name of the proposer key variable (read by name; never printed)")
    p.add_argument("--image", help=f"proposer container image (default {DEFAULT_IMAGE})")
    p.add_argument("--out", help="run folder (default decorum/evolver_silo/runs/replay/<timestamp>)")
    p.add_argument("--workspace-root", default="~/decorum-evolver-silo-work/replay")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        report = run_replay(args)
    except (ReplayError, dataset_file.DatasetError, collect.UsageError, collect.Refusal, ArchiveError) as e:
        print(f"try-proposer: {e}", file=sys.stderr)
        return 2
    print(f"report: {report / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
