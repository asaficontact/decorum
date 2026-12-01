"""`loop/replay.py`: replay phase 1's base-1 benchmark trials into one Evolver proposer round (`try-proposer.sh`).

The test the owner asked for: is the Evolver set up properly end to end on real data? Phase 1 already ran `v000-base`
once on the October hard-20 set (`base1-hard20-results.md`: 20 tasks, one kept trial each, in four Pier jobs). This
module treats those 20 trials as the noise run of a fresh run whose EVOLVE split is that dataset, then runs round 1
up to the end of stage 0, through the Evolver's own code (nothing below re-implements a step of a round):

1. `evolve._create_run` makes the run folder (`config.yaml`, `state.json`, `spend.json`, `c000` = `v000-base`).
2. `evolve.run_noise` makes its one noise call through `ReplayBackend`, whose `_launch` is the only stand-in: instead
   of launching Pier it copies the selected trial folders into `<out>/jobs/attempt-1[-resume-N]/` (the layout
   `evaluate.sh` leaves) and builds `results.json` with `collect.py`'s own functions (`prepare_call` on the very
   `evaluate.sh` argv `Backend.command` builds, `score_run`, `Evaluation.check_summary`, `Evaluation.record`,
   `Evaluation.write`). The loop then collects the attempts (`archive.add_attempts` -> `digest.write_attempt`),
   writes `tasks/index.md`, `history.md` and `task_classes.json` (`decisions.write_evidence`, `write_task_classes`).
3. `decisions.GateDecisions.select_parent` and `evolve._new_round` open round 1; `evolve.HANDLERS` run `select`,
   `propose` (`workspace.create` with phase 1's real `new_version.sh`, `TASK.md`, the evidence digest, one session
   through the configured proposer, the diff guard, the snapshot) and `stage0` (phase 1's real `check.sh` on the
   host's copy, then G0.1 to G0.9).
4. It stops before anything a round would spend money on after the session (canary), before a repair turn (a second
   session) and before RECORD (which files hook requests into the checkout and removes the workspace), and writes a
   report folder.

Two overrides, both because the replay's EVOLVE split is not a file under `decorum/evolver/splits/` (which holds the
real run's frozen splits and is not touched): `ReplayArchive.evolve_dataset` and `ReplayDecisions.corpus` read the
hard-20 dataset file instead. Nothing of phase 1's job folders is ever written; they are copied (APFS clones on macOS).

    python decorum/evolver/loop/replay.py --proposer fake|stub-container|claude|codex [options]

`stub-container` is a free proof of the container path: the real `proposer.run` at level `container` (image, egress
network, hardened `docker run`, mounts, supervision, cleanup), but the CLI inside is replaced by a stub that calls no
API: it runs `check.sh --workspace` in the container, prints two stream events and changes nothing.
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
from loop import dataset_file, decisions, evolve, hashes, leak, workspace
from loop import proposer as proposer_lib
from loop.archive import Archive, ArchiveError, read_json, write_text_atomic
from loop.backend import Backend, CheckResult, EvalRequest, git_head, run_process_group

EVOLVER = Path(__file__).resolve().parents[1]
TREE = EVOLVER.parents[1]
DEFAULT_CONFIG = EVOLVER / "loop" / "configs" / "pilot.yaml"
# Phase 1's base-1 run on the owner's host (overridable; loop/tests/conftest.py reads the same two variables).
DEFAULT_SUMMARY = Path(os.environ.get("DECORUM_PHASE1_SUMMARY",
                                      "/Users/tawab/Projects/decorum-phase1-notes/base1-hard20-results.md"))
DEFAULT_JOBS = Path(os.environ.get("DECORUM_PHASE1_JOBS", "/Users/tawab/Projects/decorum-phase1-jobs"))
DEFAULT_DATASET = TREE / "base_forum" / "tasks" / "datasets" / "swe-pro-hard-mix-20-14vh-4h-2m.json"
DEFAULT_IMAGE = "decorum-proposer"
PROPOSERS = ("fake", "stub-container", "claude", "codex")
STOP_BEFORE = ("canary", "repair", "record", "done")  # the replay runs select, propose and stage0 only
# Codex defaults (owner decision O-6; the values of evolver/proposer-codex's config.yaml), used only when the given
# configuration does not already describe a Codex proposer.
CODEX = {"model": "gpt-6.2-sol", "key_env": "OPENAI_API_KEY", "api_host": "api.openai.com",
         "prices": {"gpt-6.2-sol": {"input": 4.00, "output": 15.00, "cache_read": 0.20, "cache_write": 10.00}}}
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
    job: str  # the phase-1 job folder name
    replay_job: str  # the job name evaluate.sh would have used: attempt-1, attempt-1-resume-N


def replay_job_name(job: str, first_job: str) -> str:
    """The first job is `attempt-1`; `<first>-resume-N` is `attempt-1-resume-N` (collect.py's JOB_NAME)."""
    if job == first_job:
        return "attempt-1"
    m = re.fullmatch(re.escape(first_job) + r"-resume-([1-9][0-9]*)", job)
    if not m:
        raise ReplayError(f"job {job} is neither {first_job} nor {first_job}-resume-N")
    return f"attempt-1-resume-{m.group(1)}"


def select_trials(summary: Path, jobs_dir: Path, tasks: tuple[str, ...]) -> list[Trial]:
    """Exactly one trial per dataset task: the summary's "Trial folders" list (re-rooted under `jobs_dir`), each
    checked against the per-task table (the job that holds the kept trial) and against its own `config.json`."""
    text = summary.read_text(encoding="utf-8")
    listed = [(m.group(2), m.group(3)) for line in text.splitlines() if (m := TRIAL_LINE.match(line))]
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

    def corpus(self) -> leak.Corpus:
        if self._corpus is None:
            g = self.cfg["gates"]
            self._corpus = leak.load_corpus({"evolve": self.dataset_path}, span=g["leak_span_tokens"],
                                            allow=g["leak_allow_tokens"])
        return self._corpus


class LocalScriptCommands:
    """Phase 1's real `check.sh` and `new_version.sh` (02 sections 6.1, 6.2; `contracts/cli.md` 2, 3; EA-54), as
    E7's `backend.ScriptCommands` runs them (used instead when `loop.backend` has it)."""

    def __init__(self, tree: Path, *, log_dir: Path, gate_timeout_sec: float):
        self.tree, self.log_dir, self.gate_timeout_sec = Path(tree).resolve(), Path(log_dir), gate_timeout_sec

    def environment(self, env: dict | None = None) -> dict:
        packages = self.tree / "decorum" / "kernel" / "node_modules"
        own = {"DECORUM_NODE_MODULES": str(packages)} if packages.is_dir() else {}
        return {**os.environ, **own, **(env or {})}

    def check(self, version_dir: Path, out_dir: Path, env: dict, workspace: bool = False) -> CheckResult:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        command = [str(self.tree / "decorum" / "evolver" / "check.sh"), str(Path(version_dir).resolve()),
                   "--out", str(out_dir.resolve())]
        exit_code, timed_out = run_process_group(command, log_path=out_dir / "stdout.log",
                                                 timeout_sec=self.gate_timeout_sec, poll_sec=5.0,
                                                 env=self.environment(env), cwd=self.tree)
        if timed_out:
            return CheckResult(None, True, [])
        if exit_code not in (0, 1):
            return CheckResult(2 if exit_code is None else exit_code, False, [])
        try:
            records = json.loads((out_dir / "check-result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return CheckResult(2, False, [])
        return CheckResult(exit_code, False, records if isinstance(records, list) else [])

    def new_version(self, parent: str, name: str, dest: Path, cwd: Path) -> int:
        dest = Path(dest).resolve()
        script = dest.parent / "evolver" / "new_version.sh"  # the tree `dest` belongs to (the workspace's copy)
        exit_code, _ = run_process_group([str(script), parent, name, "--dest", str(dest)],
                                         log_path=self.log_dir / "new_version.log", timeout_sec=60, poll_sec=5.0,
                                         env=self.environment(), cwd=Path(cwd))
        return 2 if exit_code is None else exit_code


def script_commands(tree: Path, log_dir: Path, gate_timeout_sec: float):
    from loop import backend as backend_lib
    if hasattr(backend_lib, "ScriptCommands"):  # E7 merged: use its class
        return backend_lib.ScriptCommands(tree, log_dir=log_dir, gate_timeout_sec=gate_timeout_sec)
    return LocalScriptCommands(tree, log_dir=log_dir, gate_timeout_sec=gate_timeout_sec)


class ReplayBackend(Backend):
    """`evaluate.sh` on already-run trials: `_launch` lays the selected trial folders out as `evaluate.sh` would and
    writes `results.json` with `collect.py`'s functions. `check` and `new_version` are phase 1's real scripts."""

    takes_lock = False  # nothing is launched

    def __init__(self, run_dir: Path, trials: list[Trial], commands, **kwargs):
        super().__init__(run_dir, **kwargs)
        self.trials, self.commands, self.notes = trials, commands, []

    def _launch(self, req: EvalRequest, on_progress=None) -> tuple[int | None, bool]:
        argv = self.command(req)[1:]  # exactly what evaluate.sh would get
        if (req.out / "results.json").exists():
            return 0, False
        call = collect.prepare_call(collect.parse_args(argv))
        log = collect.Log()
        req.out.mkdir(parents=True, exist_ok=True)
        log.open(req.out / "evaluate.log")
        try:
            log(f"replay: {len(self.trials)} phase-1 trial(s) in place of a launcher job (loop/replay.py)")
            ev = collect.Evaluation(call, log)
            kernels: dict[str, set[str]] = {}
            first = min((t.replay_job for t in self.trials), key=len)
            ev.results["attempts"].append({"attempt": 1, "job": first, "started_at": collect.now(),
                                           "complete": False, "trials": []})
            for trial in sorted(self.trials, key=lambda t: (_finished_at(t), t.task)):
                folder = req.out / "jobs" / trial.replay_job / trial.source.name
                copy_tree(trial.source, folder)
                run = collect.score_run(folder, trial.task, call.mode, log)
                summary = dict(run.summary or {})
                kernel = summary.pop("kernel", None)  # the trials ran older kernels (see the report)
                if isinstance(kernel, dict):
                    kernels.setdefault(str(kernel.get("sha256")), set()).add(trial.task)
                ev.check_summary(summary or None, str(folder))  # version, rule mode, models, limits: real checks
                ev.accounted.add(folder)
                ev.record(1, run)
            ev.entry(1)["complete"] = True
            ev.results["complete"] = True
            ev.write()
            self.notes.append({"kernels": {k: sorted(v) for k, v in kernels.items()}})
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


# ------------------------------------------------------------------------------------------- proposers
def codex_supported() -> bool:
    return hasattr(proposer_lib, "cli_profile")


def stub_command(child: str) -> list[str]:
    """The stub CLI of `stub-container`: no API call; it runs the gate as a session would and prints two events."""
    script = (
        'echo \'{"type":"system","subtype":"init","session_id":"replay-stub"}\'\n'
        f'repo/decorum/evolver/check.sh repo/decorum/versions/{child} --workspace --out /work/tmp/stub-check '
        '> /work/tmp/stub-check.log 2>&1; rc=$?\n'
        'printf \'{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":'
        '"stub: node %s, check.sh --workspace exited %s"}]}}\\n\' "$(node --version)" "$rc"\n'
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


def build_config(base: dict, args: argparse.Namespace, dataset: dataset_file.Dataset) -> dict:
    """The given configuration (limits and gates as they are) with the replay's own values: one noise pass, classes
    from one attempt, the hard-20 set as the only split, the chosen proposer and its cap and timeout."""
    cfg = json.loads(json.dumps(base))
    cfg["run"].update(slug="replay", kind="main")
    cfg["datasets"] = {"evolve": dataset.slug}
    cfg["backend"] = "local"
    cfg["noise"]["passes"] = 1
    cfg["gates"]["min_attempts_for_class"] = 1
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
    if args.image or _placeholder(p.get("container_image")):
        p["container_image"] = args.image or DEFAULT_IMAGE
    if args.proposer == "claude" and _placeholder(p.get("model")):
        raise ReplayError("--proposer claude needs --model <id> (the configuration has none)")
    return cfg


# ------------------------------------------------------------------------------------------- the replay
def task_text_root(args: argparse.Namespace) -> Path | None:
    """The SWE-bench Pro task folders: `--swepro-dir`, `$SWEPRO_DIR`, the tree's `base_forum/.swebench-pro`, else
    the copy phase 1 used beside its jobs (`<jobs-dir>/_data/swebench-pro`)."""
    for candidate in (args.swepro_dir, os.environ.get("SWEPRO_DIR")):
        if candidate:
            return Path(candidate).expanduser()
    if (TREE / "base_forum" / ".swebench-pro").is_dir():
        return None
    fallback = Path(args.jobs_dir) / "_data" / "swebench-pro"
    return fallback if fallback.is_dir() else None


def check_image(image: str, binary: str) -> None:
    """Before a paid session: the image exists and holds the CLI (an image built before evolver/proposer-codex has
    no `codex`). Free: one `docker run` of `command -v`."""
    done = proposer_lib.run_docker(["run", "--rm", image, "sh", "-c", f"command -v {binary}"], 120)
    if done.returncode != 0:
        raise ReplayError(f"the image {image} is missing or has no {binary} CLI: rebuild it with "
                          f"docker build -t {image} decorum/evolver/loop/container")


def run_replay(args: argparse.Namespace) -> Path:
    if args.proposer == "codex" and not codex_supported():
        raise ReplayError("this checkout's loop/proposer.py has no Codex CLI support (evolver/proposer-codex is not "
                          "merged): --proposer codex would start the Claude CLI")
    swepro = task_text_root(args)
    if swepro is not None:
        os.environ["SWEPRO_DIR"] = str(swepro)  # the task text G0.7 and the evidence read (dataset_file.py)
    dataset = dataset_file.load(Path(args.dataset))
    trials = select_trials(Path(args.summary), Path(args.jobs_dir), dataset.tasks)
    lock = read_json(TREE / "decorum" / "evolver" / "kernel.lock")
    if hashes.hash_kernel(TREE / "decorum") != lock["kernel_sha256"]:
        raise ReplayError("hash kernel of this tree differs from kernel.lock (EA-13)")
    commit = git_head(TREE)
    if commit is None:
        raise ReplayError(f"{TREE} is not a git checkout")
    cfg = build_config(yaml.safe_load(Path(args.config).read_text(encoding="utf-8")), args, dataset)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_dir = Path(args.out).resolve() if args.out else EVOLVER / "runs" / "replay" / stamp
    if not workspace.RUN_ID.fullmatch(run_dir.name):
        raise ReplayError(f"the run folder's name {run_dir.name!r} must match {workspace.RUN_ID.pattern}")
    if args.proposer in ("claude", "codex"):
        check_image(cfg["proposer"]["container_image"], "codex" if args.proposer == "codex" else "claude")
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir()
    started = datetime.now(timezone.utc)
    raw = yaml.safe_dump(cfg, sort_keys=False).encode()
    evolve._create_run(run_dir, raw, cfg, lock, {"name": dataset.slug, "hash": dataset.hash,
                                                 "tasks": list(dataset.tasks)},
                       commit, TREE / "decorum" / "versions" / "v000-base", evolve.reserved_final_usd(cfg, 0, 0))
    archive = ReplayArchive(run_dir, dataset.path)
    st = archive.state()
    backend = ReplayBackend(run_dir, trials, script_commands(TREE, run_dir / "host", cfg["stage0"]["gate_timeout_sec"]),
                            label=cfg["backend"], kernel_sha256=st["kernel_sha256"],
                            harness_commit=st["harness_commit"], retry_infra=cfg["eval"]["retry_infra"],
                            concurrency_total=cfg["eval"]["concurrency_total"], lock_path=cfg["eval"]["lock_path"],
                            evaluate_sh=EVOLVER / "evaluate.sh")
    ctx = evolve.Ctx(run_dir=run_dir, tree=TREE, archive=archive, config=archive.config(),
                     dataset={"path": dataset.path, "name": dataset.slug, "hash": dataset.hash, "ref": dataset.ref,
                              "tasks": list(dataset.tasks), "task_meta": dict(dataset.task_meta)},
                     backend=backend, proposer=make_proposer(args.proposer, archive.config()),
                     decisions=ReplayDecisions(archive, TREE, dataset.path), log=evolve.Log(archive))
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
        if counts["never"] < 2 or counts["always"] < 5:
            stopped = (f"05 XP-13 remedy: {counts['never']} never-passed and {counts['always']} always-passed "
                       "tasks; a real run would start no round")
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
    return write_report(ctx, args, trials, notes, stopped, started, ended)


def drive(ctx: evolve.Ctx, cid: str) -> None:
    """`evolve.run_candidate`, stopped before the first state the replay does not run (`STOP_BEFORE`)."""
    while True:
        stage = ctx.archive.get(cid)["stage"]
        if stage in STOP_BEFORE:
            return
        following = evolve.HANDLERS[stage](ctx, cid)
        ctx.archive.advance(cid, following)
        ctx.log.event("transition", candidate=cid, state=stage, to=following)
        ctx.log.say(f"r{ctx.archive.get(cid)['round']} {cid} {stage} -> {following}")


# ------------------------------------------------------------------------------------------- report
def version_diff(parent: Path, child: Path) -> str:
    """A unified diff of `rulebook.yaml`, `rules/` and `manifest.json` between two version folders."""
    names = sorted({str(p.relative_to(root)) for root in (parent, child) if root.is_dir()
                    for p in root.rglob("*") if p.is_file()
                    and (p.name in ("rulebook.yaml", "manifest.json") or p.relative_to(root).parts[0] == "rules")})
    out = []
    for name in names:
        a = (parent / name).read_text(encoding="utf-8", errors="replace").splitlines(True) \
            if (parent / name).is_file() else []
        b = (child / name).read_text(encoding="utf-8", errors="replace").splitlines(True) \
            if (child / name).is_file() else []
        out += difflib.unified_diff(a, b, f"v000-base/{name}", f"candidate/{name}")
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


def write_report(ctx: evolve.Ctx, args, trials: list[Trial], notes: list[str], stopped: str | None,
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
                 "repair": "stage 0 FAILED with a repairable finding: a real round would now run the one repair turn",
                 "record": "the round ENDED early (see the decision)", None: "no round was started"}.get(stage, stage)
    L = [f"# Proposer replay {run_dir.name}", "",
         f"Proposer `{args.proposer}` (model `{cfg['proposer']['model']}`), config `{args.config}`; "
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
        L += [f"| {k} | {size.get(k)} | {limits.get(k)} |" for k in ("rule_files", "rulebook_keys", "changed_lines")]
        L.append("")
    if gate is not None:
        counts = {s: sum(r.get("status") == s for r in gate) for s in ("pass", "fail", "skip")}
        L.append(f"- phase 1's `check.sh` (host copy, `host/{cid}/stage0/try-1/`): {counts['pass']} pass, "
                 f"{counts['fail']} fail, {counts['skip']} skip")
    if check_records is not None:
        L.append(f"- stage 0 records (`candidates/{cid}/stage0/check-result.json`): {len(fails)} fail")
        L += [f"  - `{r.get('step')}` {r.get('code')}: {r.get('message')}" for r in fails[:20]]
    L += ["", "## What the proposer changed", "", f"`report/candidate.diff` ({len(diff.splitlines())} lines; rulebook, "
          "rules and manifest against v000-base).", ""]
    proposal = _read(cand / "proposal.md") if cand else None
    plan = _read(cand / "check_plan.json") if cand else None
    L += ["### proposal.md (the proposer's own rationale)", "", proposal.strip() if proposal else "(none)", "",
          "### check_plan.json", "", "```json", plan.strip() if plan else "(none)", "```", ""]
    L += ["## Evidence the proposer saw", "",
          f"- {len(trials)} phase-1 trials replayed as one noise pass (jobs: "
          f"{', '.join(sorted({t.job for t in trials}))}); noise ledger ${noise_cost:.2f} (spent by phase 1, not now)",
          f"- workspace: `{ws_path}` (kept)", f"- `trial.md` files in its evidence: {len(trial_mds)}",
          f"- evidence index `report/evidence-index.md`: "
          f"{index.stat().st_size if index.is_file() else 0} bytes, "
          f"{len(index.read_text().splitlines()) if index.is_file() else 0} lines",
          f"- task classes (one attempt each, `min_attempts_for_class: 1`): {classes.get('counts')}",
          f"- health checks passed: {(classes.get('health') or {}).get('passed')}"]
    for note in ctx.backend.notes:
        L.append(f"- kernels the trials ran (the run records the locked kernel "
                 f"{archive.state()['kernel_sha256'][:8]}): "
                 + "; ".join(f"{k[:8]}: {len(v)} trial(s)" for k, v in note["kernels"].items()))
    L += ["", "## Files", "", f"- run folder: `{run_dir}`", f"- evolve log: `{archive.host_dir / 'evolve.log'}`",
          "- report folder: this folder (`candidate.diff`, `evidence-index.md`, `history.md`, `task_classes.json`, "
          "`TASK.md`, `failure-digest.md`, `workspace.diff`)", "",
          "## How this differs from a real round", "",
          "- One noise pass of 20 trials replayed from phase 1 instead of `noise.passes` fresh passes: classes come "
          "from a single attempt (`min_attempts_for_class: 1`), so `never` and `always` are one-shot verdicts.",
          "- The trials ran kernels older than the locked one; their results are labelled with the locked kernel. "
          "collect.py's combine check is run on every other field (version, rule mode, models, limits).",
          "- The 2 infra_invalid trials are archived as they stand; a real call would have retried each once "
          "(`eval.retry_infra`).",
          "- The EVOLVE split is the October hard-20 set; there is no VALIDATION or TEST split, so G0.7's leak corpus "
          "holds only these 20 tasks.",
          "- The replay stops before the canary, before a repair turn and before RECORD (no hook requests are filed "
          "into the checkout; the workspace is kept)."]
    write_text_atomic(report / "report.md", "\n".join(L) + "\n")
    return report


# ------------------------------------------------------------------------------------------- command line
def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="try-proposer.sh", description=__doc__.split("\n\n")[0])
    p.add_argument("--proposer", choices=PROPOSERS, default="fake")
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="run configuration (limits and gates are its own)")
    p.add_argument("--max-cost-usd", type=float, default=10.0, help="the session's cost cap")
    p.add_argument("--timeout-sec", type=int, default=900, help="the session's time limit")
    p.add_argument("--model", help="proposer model id (default: codex gpt-6.2-sol; claude: the config's)")
    p.add_argument("--key-env", help="name of the proposer key variable (read by name; never printed)")
    p.add_argument("--image", help=f"proposer container image (default {DEFAULT_IMAGE})")
    p.add_argument("--summary", default=str(DEFAULT_SUMMARY), help="phase 1's base-1 results summary")
    p.add_argument("--jobs-dir", default=str(DEFAULT_JOBS), help="phase 1's job folders (read only)")
    p.add_argument("--dataset", default=str(DEFAULT_DATASET), help="the dataset file of those trials")
    p.add_argument("--swepro-dir", help="SWE-bench Pro task folders (default: $SWEPRO_DIR, the tree's, "
                   "<jobs-dir>/_data/swebench-pro)")
    p.add_argument("--out", help="run folder (default decorum/evolver/runs/replay/<timestamp>)")
    p.add_argument("--workspace-root", default="~/decorum-evolver-work/replay")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        report = run_replay(args)
    except (ReplayError, dataset_file.DatasetError, collect.UsageError, ArchiveError) as e:
        print(f"try-proposer: {e}", file=sys.stderr)
        return 2
    print(f"report: {report / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
