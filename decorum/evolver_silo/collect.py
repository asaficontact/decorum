#!/usr/bin/env python3
"""The collector behind `evaluate.sh` (contracts/cli.md sections 5 to 7; E-15, E-15a, E-16).

    collect.py evaluate <version> <dataset> [flags]     # what evaluate.sh runs: flags and exit codes in cli.md 5

One call evaluates one Silo version (`rulebook.py`, `wiring.json`) on one `silobench` dataset file. Attempt k of the
requested tasks is one launcher job: `local` starts `silo/run_silo.py`, which runs one Silo-Bench team per task
(a real model server, or the free scripted stand-in with `AUTHORITY_MODEL=scripted/scripted`); `faux` writes, in
process, a copy of the fixture trial `loop/tests/fixtures/trial-silo` per task with the reward the rewards file
names (cli.md 6.2). Its `infra_error` trials are re-run in retry jobs, and a `--resume` launches only what is
missing. The job folder is watched while the job runs; every trial that finishes is classified by the scoring rules
of cli.md 5.7 and `<out>/results.json` is rewritten atomically. Nothing is copied out of a trial folder.

A trial passes (reward 1) when every agent of the team finalized the correct answer, Silo-Bench's own success
criterion; the partial score stays in the trial's `summary.json` (`team.partial_score`). A rule whose check raised
makes the trial `rule_invalid`; a run cut off by an unreachable model server is `infra_invalid` (`model_api`).

Exit codes: 0 complete, 3 stopped by a cap, 2 usage or environment error (also a refusal to combine), 1 crash.
Standard library only; the content hashes come from `loop.hashes`.
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import math
import os
import platform
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from loop import behaviour, dataset_file, hashes, paths

EVOLVER = paths.OWN  # this clone's folder (runs, results); phase 1's shared files are paths.SHARED
TREE = paths.TREE
FIXTURES = paths.contracts(TREE) / "fixtures"
# The fixture a faux trial copies: one scripted Silo-Bench team run under the base version (five agents on I-01,
# solved in three rounds), laid out as a launcher trial folder, without the engine's own `case/` files.
SILO_FIXTURE = EVOLVER / "loop" / "tests" / "fixtures" / "trial-silo"
# A rewards-file activation is a behaviour signature without its bound plus `count`, with SET semantics
# (`behaviour.set_count`): afterwards `behaviour.count` of the signature in the trial is `count`.
BEHAVIOUR_ACTIVATION_KEYS = ("metric", "rule", "from", "to", "action", "count")

USAGE = ("usage: evaluate.sh <version> <dataset> [--attempts n] [--tasks id,id,...|@file] "
         "[--mode silo] [--backend local|faux] [--rule-mode all=enforce|all=describe_only] "
         "[--concurrency n] [--max-cost-usd x] [--abort-after-invalid n] [--retry-infra n] [--resume] [--out dir] "
         "[--no-manifest-write] [--allow-unlocked] [--dry-run]")
VALUE_FLAGS = {"--attempts", "--tasks", "--mode", "--backend", "--rule-mode", "--concurrency", "--max-cost-usd",
               "--abort-after-invalid", "--retry-infra", "--out"}
SWITCHES = {"--resume", "--no-manifest-write", "--allow-unlocked", "--dry-run"}
MODES = ("silo",)
# Mode silo (docs/PRDs/evolver-silo/PLAN.md): one Silo-Bench team run per trial, under the version's rulebook and
# wiring. Rules are loaded, so `rule_errors` is read from the summary and a rule error makes the trial `invalid`.
# Every agent of a team runs the same model: `models.manager` and `models.member` are that one id.
BACKENDS = ("local", "faux")
DEFAULT_CONCURRENCY = {"local": 2, "faux": 1}
THINKING = ("on", "off")  # on: the model server's deployed setting; off: enable_thinking false
# The launcher has no model default: AUTHORITY_MODEL is required (`local/<served model>` or `scripted/scripted`).
LAUNCHER_DEFAULTS = {"AUTHORITY_THINKING": "on"}
# A faux call records the models of the fixture trial it copies, so a faux call and its trials agree.
FAUX_DEFAULTS = {"AUTHORITY_MODEL": "scripted/scripted", "AUTHORITY_THINKING": "on"}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:/-]*")
VERSION_NAME = re.compile(r"v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+")
HEX64 = re.compile(r"[0-9a-f]{64}")
JOB_NAME = re.compile(r"attempt-([1-9][0-9]*)(?:-(retry|resume)-([1-9][0-9]*))?")
KERNEL_INFRA_REASONS = ("kernel_crash", "signal", "model_api")
# A place holds a reward when its JSON value at this path is a number (layouts.md 9.4).
REWARD_PLACES = (("regrade/reward.json", ("reward",), "regrade"),
                 ("verifier/reward.json", ("reward",), "verifier"),
                 ("result.json", ("verifier_result", "rewards", "reward"), "pier"))
CUT_SHORT_EXCEPTIONS = ("CancelledError", "KeyboardInterrupt")  # Pier's result.json of a trial a signal ended
POLL_SEC = 1.0  # a running job's folder is polled this often: at least every 5 s, as the stop file needs (cli.md 5.4)
# The stop file (cli.md 7.5). On a local job the cost cap creates <job>/STOP instead of ending the job. A trial folder
# that appears within STOP_ADOPT_SEC of the file was started before the launcher saw it and is waited for; one that
# appears later means the launcher does not honour the file (a launcher before phase1-m3). Then the call drains as
# before 7.5: it never ends the job while a trial that was running at the cap (or started before the file could be
# seen) is unfinished; once those are collected it ends the job only if a task of the job has not started yet (else
# nothing more can start and every running trial is let finish, so no cost is lost for nothing). Once every trial
# being waited for has finished, the launcher (which waits 10 s after the last trial end before it checks the file,
# then exits 3) has STOP_EXIT_GRACE_SEC to end by itself; past that the job is ended, so the cap holds whatever the
# launcher does.
STOP_FILE = "STOP"
STOP_ADOPT_SEC = 2 * POLL_SEC
STOP_EXIT_GRACE_SEC = 60.0
OUT_LOCK = ".evaluate.lock"  # held by the call running on an out folder; removed when it ends
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)  # end the call: stop the launcher job, then exit 1
STOP_GRACE_SEC = 10.0  # the host sends SIGKILL 30 s after SIGTERM (02 EA-16); stop the launcher well before
# The faux trial source (cli.md 6.1 on this surface; DECORUM_FAUX_TRIAL). `fixture`, the default: a copy of the fixture
# trial `SILO_FIXTURE`. `engine`: the Silo-Bench engine's scripted smoke run under the call's version and rule mode
# (the bridge's `trial` on its smoke instance, five scripted agents, `ENGINE_SMOKE_ROUNDS` rounds), so the version's
# rules and wiring really run; the rewards file then decides the reward, the cost and any activation override as on
# the fixture. The counterpart of phase 1's kernel scripted trial (WE6.2). `engine` needs the Silo-Bench checkout
# (`paths.silo_bench_dir`) and its Python; when they cannot run it the call exits 2. Not the default: the checkout
# lives outside this repository and an engine trial takes seconds, not milliseconds.
FAUX_TRIALS = ("fixture", "engine")
NO_ENGINE = "0" * 64  # a Silo-Bench engine hash that names no engine (not compared across trials)
ENGINE_SMOKE_TASK = "benchmarks/I-01_n5.json"  # the bridge's SMOKE_TASK, relative to the checkout
ENGINE_SMOKE_ROUNDS = 6  # the bridge's SMOKE_ROUNDS
ENGINE_TRIAL_TIMEOUT_SEC = 600
SCORING_RULES = """scoring rules (contracts/cli.md 5.7, E-16):
  reward: regrade/reward.json, then verifier/reward.json, then result.json verifier_result.rewards.reward
    (faux: the rewards file); a value other than 0 or 1 is logged and the next place is tried
  validity, the first that holds: summary rule_errors > 0 -> rule_invalid; no kernel_exit.json, no summary.json
    and a launcher failure -> infra_invalid/sandbox; kernel exit 2 -> config_error; summary missing or unparseable
    -> no_summary; summary validity infra_invalid -> its infra_reason; no reward -> no_grade; otherwise valid
  outcome: passed or failed (valid), invalid (rule_invalid: a fail, never retried), infra_error (not in the pass
    rate; re-run under --retry-infra, only the last run scored, cost summed over every run)
  cut short: a trial whose result.json says a stop signal ended it (CancelledError) did not finish; when this
    call ended its job it is recorded as infra_error (signal), and a --resume runs it again (cost carried)
  pass rate per attempt: passed / (passed + failed + invalid); mean over the attempts with a rate"""


class UsageError(Exception):
    """Exit 2: bad arguments, a missing input, a refused kernel hash, a results folder this call cannot use."""


class Refusal(UsageError):
    """Exit 2 after a trial or job that cannot be combined with the call (cli.md 5.7): nothing more is written."""


class Crash(Exception):
    """Exit 1: the launcher could not start or ended without its trials."""


class Terminated(Exception):
    """SIGTERM, SIGINT or SIGHUP: stop the running launcher job, then exit 1."""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path: Path) -> object:
    """The parsed file, or None when it is missing or does not parse."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_dict(path: Path) -> dict | None:
    data = read_json(path)
    return data if isinstance(data, dict) else None


def is_number(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def amount(x: object) -> float | None:
    """x when it is a number >= 0 (a cost or a duration), else None."""
    return x if is_number(x) and x >= 0 else None


def write_json_atomic(path: Path, data: object, tmp_dir: Path | None = None) -> None:
    """Write a whole file or nothing: a temporary file (in `tmp_dir`, default the file's folder), then rename."""
    fd, tmp = tempfile.mkstemp(dir=tmp_dir or path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def add_costs(a: float | None, b: float | None) -> float | None:
    return None if a is None and b is None else round((a or 0) + (b or 0), 10)


class Log:
    """The collector's log: standard error, and `<out>/evaluate.log` once the out folder exists."""

    def __init__(self) -> None:
        self.file = None

    def open(self, path: Path) -> None:
        self.file = path.open("a", encoding="utf-8")

    def __call__(self, message: str) -> None:
        line = f"{now()} {message}"
        print(f"evaluate: {message}", file=sys.stderr, flush=True)
        if self.file:
            self.file.write(line + "\n")
            self.file.flush()

    def close(self) -> None:
        if self.file:
            self.file.close()
            self.file = None


# ---------------------------------------------------------------------------------------------------- arguments


@dataclass
class Args:
    version: str
    dataset: str
    values: dict[str, str]
    rule_modes: list[str]
    switches: set[str]


def parse_args(argv: list[str]) -> Args:
    """cli.md 1.2: any order; a value is the next argument; only --rule-mode may repeat; --flag=value is refused."""
    values: dict[str, str] = {}
    rule_modes: list[str] = []
    switches: set[str] = set()
    positional: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in VALUE_FLAGS:
            if i + 1 >= len(argv):
                raise UsageError(f"{a} needs a value")
            if a == "--rule-mode":
                rule_modes.append(argv[i + 1])
            elif a in values:
                raise UsageError(f"{a} given twice")
            else:
                values[a] = argv[i + 1]
            i += 2
            continue
        if a in SWITCHES:
            if a in switches:
                raise UsageError(f"{a} given twice")
            switches.add(a)
        elif a.startswith("-"):
            raise UsageError(f"unknown flag {a}")
        else:
            positional.append(a)
        i += 1
    if len(positional) != 2:
        raise UsageError("give exactly two arguments, <version> and <dataset>")
    return Args(positional[0], positional[1], values, rule_modes, switches)


def whole(args: Args, flag: str, default: int | None, minimum: int) -> int | None:
    v = args.values.get(flag)
    if v is None:
        return default
    if not re.fullmatch(r"[0-9]+", v) or int(v) < minimum:
        raise UsageError(f"{flag} must be a whole number of at least {minimum}, got {v!r}")
    return int(v)


def choice(args: Args, flag: str, options: tuple[str, ...], default: str) -> str:
    v = args.values.get(flag, default)
    if v not in options:
        raise UsageError(f"{flag} must be one of {', '.join(options)}, got {v!r}")
    return v


# ---------------------------------------------------------------------------------------------------- the call


@dataclass
class Call:
    """Everything one evaluate.sh call is, after its arguments were checked (cli.md 5)."""

    version_dir: Path
    version: str
    version_sha256: str
    kernel_sha256: str
    dataset: dataset_file.Dataset
    tasks: list[str]
    tasks_requested: list[str] | None
    mode: str
    backend: str
    rule_entries: list[str]
    rule_mode: str
    rule_modes: dict[str, str]
    concurrency: int
    attempts: int
    models: dict
    thinking: dict
    out: Path
    retry_infra: int = 0
    max_cost_usd: float | None = None
    abort_after_invalid: int | None = None
    unlocked: bool = False
    resume: bool = False
    manifest_write: bool = True
    dry_run: bool = False
    rewards: dict[str, list] = field(default_factory=dict)
    faux_trial: str = "fixture"  # the faux trial source (FAUX_TRIALS)

    @property
    def results_path(self) -> Path:
        return self.out / "results.json"

    @property
    def writes_score(self) -> bool:
        return self.manifest_write and self.tasks_requested is None


def rule_names(version_dir: Path) -> list[str]:
    """The rule names of a version's rulebook.py (its top-level functions), read without running the file."""
    import ast

    try:
        tree = ast.parse((version_dir / paths.RULEBOOK).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return []
    return sorted(node.name for node in tree.body if isinstance(node, ast.FunctionDef))


def resolve_version(arg: str) -> tuple[Path, str, list[str]]:
    """The version folder, its name (cli.md 1.2) and its rule keys (the rule names of `rulebook.py`). A bare name is
    a folder of this arm's own `versions/`."""
    folder = (Path(arg) if "/" in arg else paths.versions(TREE) / arg).resolve()
    if not folder.is_dir():
        raise UsageError(f"no version folder at {folder}")
    missing = [e for e in (*paths.VERSION_ENTRIES, paths.MANIFEST) if not (folder / e).is_file()]
    if missing:
        raise UsageError(f"{folder} is not a Silo version folder: it lacks {', '.join(missing)}")
    manifest = read_dict(folder / "manifest.json")
    name = manifest.get("name") if manifest and isinstance(manifest.get("name"), str) else folder.name
    if not VERSION_NAME.fullmatch(name):
        raise UsageError(f"{folder}: version name {name!r} matches neither v[0-9]{{3}}-... nor c-...")
    return folder, name, rule_names(folder)


def requested_tasks(spec: str | None, dataset: dataset_file.Dataset) -> list[str] | None:
    """--tasks id,id,... or @file (one id per line; blank lines and # lines ignored); duplicates dropped."""
    if spec is None:
        return None
    if spec.startswith("@"):
        try:
            lines = Path(spec[1:]).read_text(encoding="utf-8").splitlines()
        except OSError as e:
            raise UsageError(f"--tasks {spec}: {e}") from None
        ids = [s.strip() for s in lines if s.strip() and not s.strip().startswith("#")]
    else:
        ids = [s.strip() for s in spec.split(",")]
    if not ids or any(not i for i in ids):
        raise UsageError(f"--tasks {spec!r}: an empty task id")
    unknown = [i for i in ids if i not in dataset.tasks]
    if unknown:
        raise UsageError(f"--tasks: not in {dataset.ref}: {', '.join(unknown)}")
    return list(dict.fromkeys(ids))


def rule_mode_of(entries: list[str], rule_keys: list[str], mode: str) -> tuple[str, dict[str, str]]:
    """cli.md 5.2 for a Silo version: `all=enforce` (the default), or `all=describe_only`, under which the rules'
    statements are shown to the agents and nothing is enforced. A rulebook is switched as a whole."""
    unknown = [e for e in entries if e not in ("all=enforce", "all=describe_only")]
    if unknown:
        raise UsageError(f"--rule-mode {unknown[0]!r}: give all=enforce or all=describe_only")
    if "all=enforce" in entries and "all=describe_only" in entries:
        raise UsageError("--rule-mode all=enforce and all=describe_only together")
    if "all=describe_only" in entries:
        return "describe_only", {k: "describe_only" for k in rule_keys}
    return "enforce", {}


def check_kernel_lock(kernel_sha256: str, allow_unlocked: bool) -> bool:
    """cli.md 5.1 for a non-faux backend; returns `unlocked`."""
    lock_path = paths.kernel_lock(TREE)
    if not lock_path.exists():
        if not allow_unlocked:
            raise UsageError(f"{lock_path} does not exist; a call without it needs --allow-unlocked")
        return True
    lock = read_dict(lock_path)
    if lock is None or not isinstance(lock.get("kernel_sha256"), str):
        raise UsageError(f"{lock_path} is unreadable")
    if lock["kernel_sha256"] != kernel_sha256:
        raise UsageError(f"refused: hash kernel of this tree is {kernel_sha256}, kernel.lock records "
                         f"{lock['kernel_sha256']}")
    return False


def launch_models(backend: str, mode: str) -> tuple[dict, dict]:
    """The model and thinking setting a call launches with (B-8): one model for every agent of the team."""
    def setting(name: str) -> str | None:
        return FAUX_DEFAULTS.get(name) if backend == "faux" else os.environ.get(name) or LAUNCHER_DEFAULTS.get(name)

    model, thinking = setting("AUTHORITY_MODEL"), setting("AUTHORITY_THINKING")
    if not model or not MODEL_ID.fullmatch(model):
        raise UsageError("AUTHORITY_MODEL must name the team's model as <provider>/<model>: local/<served model "
                         f"name> for your own model server, or scripted/scripted for the free stand-in (got {model!r})")
    if backend != "faux":
        for name, value in (("WORKER_MODEL", model), ("WORKER_THINKING", thinking)):
            if os.environ.get(name) not in (None, "", value):
                raise UsageError(f"{name}={os.environ[name]} differs from the team's {value}: every agent of a "
                                 "Silo-Bench team runs the same model with the same setting")
    if thinking not in THINKING:
        raise UsageError(f"thinking setting {thinking!r} is not one of {', '.join(THINKING)}")
    return {"manager": model, "member": model}, {"manager": thinking, "member": thinking}


def load_rewards(call: Call) -> dict[str, list]:
    """cli.md 6.2: the call's task -> entries map of DECORUM_FAUX_REWARDS (empty when unset: every reward 1)."""
    name = os.environ.get("DECORUM_FAUX_REWARDS")
    if not name:
        return {}
    data = read_json(Path(name))
    where = f"DECORUM_FAUX_REWARDS {name}"
    if not isinstance(data, dict):
        raise UsageError(f"{where}: missing, not JSON, or not an object")
    for key, tasks in data.items():
        if key != "*" and not HEX64.fullmatch(key):
            raise UsageError(f"{where}: top-level key {key!r} is neither a version hash nor \"*\"")
        if not isinstance(tasks, dict):
            raise UsageError(f"{where}: {key} must map task ids to lists")
        for task, entries in tasks.items():
            if not isinstance(entries, list):
                raise UsageError(f"{where}: {key} / {task} must be a list, one entry per attempt")
            for entry in entries:
                check_reward_entry(entry, f"{where}: {key} / {task}")
    return data.get(call.version_sha256, data.get("*", {}))


def check_reward_entry(entry: object, where: str) -> None:
    if entry in ("rule_error", "infra_error", "infra_error_once") or (type(entry) is int and entry in (0, 1)):
        return
    if not isinstance(entry, dict) or set(entry) - {"reward", "activation", "cost_usd"}:
        raise UsageError(f"{where}: entry {entry!r} is not 1, 0, \"rule_error\", \"infra_error\", "
                         "\"infra_error_once\" or {reward, activation?, cost_usd?}")
    if not (type(entry.get("reward")) is int and entry["reward"] in (0, 1)):
        raise UsageError(f"{where}: reward must be 0 or 1 in {entry!r}")
    if "cost_usd" in entry and amount(entry["cost_usd"]) is None:
        raise UsageError(f"{where}: cost_usd must be a number >= 0 in {entry!r}")
    activation = entry.get("activation", [])
    if not isinstance(activation, list):
        raise UsageError(f"{where}: activation must be a list in {entry!r}")
    for a in activation:
        ok = (isinstance(a, dict) and set(a) <= set(BEHAVIOUR_ACTIVATION_KEYS)
              and type(a.get("count")) is int and a["count"] >= 0
              and not behaviour.problems({**{k: v for k, v in a.items() if k != "count"}, "min_count": 1}))
        if not ok:
            raise UsageError(f"{where}: activation item {a!r} is not a behaviour signature with a count: "
                             "{metric: rule_blocks, rule?, count}, {metric: wiring_blocks|messages, from?, to?, "
                             "count} or {metric: actions, action, count}")


def prepare_call(args: Args) -> Call:
    """Check everything a call checks before it launches (cli.md 5.5) and build the Call."""
    attempts = whole(args, "--attempts", 1, 1)
    mode = choice(args, "--mode", MODES, "silo")
    backend = choice(args, "--backend", BACKENDS, "local")
    concurrency = whole(args, "--concurrency", DEFAULT_CONCURRENCY[backend], 1)
    retry_infra = whole(args, "--retry-infra", 0, 0)
    abort_after = whole(args, "--abort-after-invalid", None, 0)
    max_cost = args.values.get("--max-cost-usd")
    if max_cost is not None:
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", max_cost):
            raise UsageError(f"--max-cost-usd must be a number of dollars >= 0, got {max_cost!r}")
        max_cost = float(max_cost)
    resume = "--resume" in args.switches
    if resume and "--out" not in args.values:
        raise UsageError("--resume needs --out")

    version_dir, version, rule_keys = resolve_version(args.version)
    try:
        dataset = dataset_file.load(Path(args.dataset).resolve())
    except dataset_file.DatasetError as e:
        raise UsageError(str(e)) from None
    tasks_requested = requested_tasks(args.values.get("--tasks"), dataset)
    rule_mode, rule_modes = rule_mode_of(args.rule_modes, rule_keys, mode)
    try:
        version_sha256 = hashes.hash_version(version_dir)
        kernel_sha256 = hashes.hash_kernel(TREE / "decorum")
    except Exception as e:  # the reference implementation's HashError: a link or other non-regular file
        raise UsageError(f"cannot hash: {e}") from None
    unlocked = backend != "faux" and check_kernel_lock(kernel_sha256, "--allow-unlocked" in args.switches)
    models, thinking = launch_models(backend, mode)
    if "--out" in args.values:
        out = Path(args.values["--out"]).resolve()
    else:
        out = paths.results(TREE) / version / dataset.ref / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if not resume and (out / "results.json").exists():
        raise UsageError(f"{out} already holds a results.json (use another --out, or --resume)")
    call = Call(version_dir=version_dir, version=version, version_sha256=version_sha256, kernel_sha256=kernel_sha256,
                dataset=dataset, tasks=tasks_requested or list(dataset.tasks), tasks_requested=tasks_requested,
                mode=mode, backend=backend, rule_entries=args.rule_modes, rule_mode=rule_mode, rule_modes=rule_modes,
                concurrency=concurrency, attempts=attempts, models=models, thinking=thinking, out=out,
                retry_infra=retry_infra, max_cost_usd=max_cost, abort_after_invalid=abort_after, unlocked=unlocked,
                resume=resume, manifest_write="--no-manifest-write" not in args.switches,
                dry_run="--dry-run" in args.switches)
    if backend == "faux":
        call.rewards = load_rewards(call)
        call.faux_trial = faux_trial_source()
    if call.writes_score and not isinstance((read_dict(version_dir / "manifest.json") or {}).get("scores"), list):
        raise UsageError(f"{version_dir}/manifest.json has no scores list to append to (or give --no-manifest-write)")
    return call


# ---------------------------------------------------------------------------------------------------- scoring


@dataclass
class Run:
    """One run of one task: a finished trial folder, classified (cli.md 5.7)."""

    task: str
    trial_dir: Path
    reward: int | None
    grade_source: str | None
    validity: str
    infra_reason: str | None
    rule_errors: int | None
    end_reason: str | None
    cost_usd: float | None
    duration_sec: float | None
    summary: dict | None

    @property
    def outcome(self) -> str:
        if self.validity == "rule_invalid":
            return "invalid"
        if self.validity == "infra_invalid":
            return "infra_error"
        return "passed" if self.reward == 1 else "failed"

    def as_trial(self) -> dict:
        return {"task": self.task, "trial_dir": str(self.trial_dir), "reward": self.reward, "outcome": self.outcome,
                "valid": self.validity == "valid", "validity": self.validity, "infra_reason": self.infra_reason,
                "infra_retries": 0, "rule_errors": self.rule_errors, "end_reason": self.end_reason,
                "cost_usd": self.cost_usd, "duration_sec": self.duration_sec, "grade_source": self.grade_source}


def trial_task(trial: Path) -> str | None:
    """The task id of a trial folder: the base name of config.json `task.path` (layouts.md 8.1)."""
    task = (read_dict(trial / "config.json") or {}).get("task")
    path = task.get("path") if isinstance(task, dict) else None
    return PurePosixPath(path).name if isinstance(path, str) and path else None


def reward_of(trial: Path, log: Log) -> tuple[int | None, str | None]:
    """layouts.md 9.4: the first place holding a number; only 0 and 1 count, other numbers are logged."""
    for rel, path, source in REWARD_PLACES:
        x = read_json(trial / rel)
        for key in path:
            x = x.get(key) if isinstance(x, dict) else None
        if is_number(x):
            if x in (0, 1):
                return int(x), source
            log(f"{trial}: {rel} holds reward {x!r}, which is neither 0 nor 1; trying the next place")
    return None, None


def seconds_between(start: object, end: object) -> float | None:
    try:
        d = (datetime.fromisoformat(str(end)) - datetime.fromisoformat(str(start))).total_seconds()
    except ValueError:
        return None
    return d if d >= 0 else None


def score_run(trial: Path, task: str, mode: str, log: Log, grade: tuple[int | None, str | None] | None = None) -> Run:
    """Classify one finished trial folder by the ordered checks of cli.md 5.7 (layouts.md 8.5 for the record).

    `grade` is the faux backend's (reward, "faux"); otherwise the reward places are read. A trial without
    result.json is only ever scored after its job ended, so a missing result.json means the job ended without it.
    """
    decorum = trial / "agent" / "decorum"
    summary = read_dict(decorum / "summary.json")
    kernel_exit = read_dict(decorum / "kernel_exit.json")
    result = read_dict(trial / "result.json")
    reward, source = grade if grade is not None else reward_of(trial, log)
    if summary is not None and not (type(summary.get("rule_errors")) is int and summary["rule_errors"] >= 0):
        log(f"{trial}: summary.json rule_errors {summary.get('rule_errors')!r} is not a count; read as unparseable")
        summary = None
    rule_errors = None  # null without a parseable summary (cli.md 5.7)
    if summary is not None:
        rule_errors = summary["rule_errors"]
    launcher_failed = not (trial / "result.json").exists() or (result or {}).get("exception_info") is not None
    reason = None
    if rule_errors:
        validity = "rule_invalid"
    elif not (decorum / "kernel_exit.json").exists() and not (decorum / "summary.json").exists() and launcher_failed:
        validity, reason = "infra_invalid", "sandbox"
    elif kernel_exit is not None and kernel_exit.get("exit_code") == 2:
        validity, reason = "infra_invalid", "config_error"
    elif summary is None:
        validity, reason = "infra_invalid", "no_summary"
    elif summary.get("validity") == "infra_invalid":
        validity, reason = "infra_invalid", summary.get("infra_reason")
        if reason not in KERNEL_INFRA_REASONS:
            log(f"{trial}: summary.json infra_reason {reason!r} is not a kernel reason; recorded as no_summary")
            reason = "no_summary"
    elif reward is None:
        validity, reason = "infra_invalid", "no_grade"
    else:
        validity = "valid"
    agent_result = (result or {}).get("agent_result")
    cost = amount((summary or {}).get("cost_usd"))
    if cost is None and isinstance(agent_result, dict):
        cost = amount(agent_result.get("cost_usd"))
    duration = amount((summary or {}).get("duration_sec"))
    if duration is None and result is not None:
        duration = seconds_between(result.get("started_at"), result.get("finished_at"))
    end_reason = (summary or {}).get("end_reason")
    return Run(task=task, trial_dir=decorum, reward=reward, grade_source=source if reward is not None else None,
               validity=validity, infra_reason=reason, rule_errors=rule_errors,
               end_reason=end_reason if isinstance(end_reason, str) and end_reason else None,
               cost_usd=cost, duration_sec=duration, summary=summary)


def summary_models(summary: dict) -> tuple[dict, dict] | None:
    """The models and thinking levels a summary names: schema 2 (manager, member) or schema 1 (authority, worker)."""
    m = summary.get("models")
    if not isinstance(m, dict):
        return None
    for lead, member in (("manager", "member"), ("authority", "worker")):
        if lead in m:
            return ({"manager": m.get(lead), "member": m.get(member)},
                    {"manager": m.get(f"{lead}_thinking"), "member": m.get(f"{member}_thinking")})
    return None


def summarize(attempts: list[dict], tasks_requested: list[str] | None) -> dict:
    """The `summary` block of results.json (cli.md 5.7)."""
    rates = []
    for a in attempts:
        c = Counter(t["outcome"] for t in a["trials"])
        scored = c["passed"] + c["failed"] + c["invalid"]
        rates.append(c["passed"] / scored if scored else None)
    known = [r for r in rates if r is not None]
    trials = [t for a in attempts for t in a["trials"]]
    by_task: dict[str, set[str]] = {}
    for t in trials:
        by_task.setdefault(t["task"], set()).add(t["outcome"])
    flagged = [] if tasks_requested is not None else [
        a["attempt"] for a in attempts
        if a["trials"] and sum(t["outcome"] == "infra_error" for t in a["trials"]) > 0.1 * len(a["trials"])]
    return {"pass_rate_per_attempt": rates,
            "mean": sum(known) / len(known) if known else None,
            "tasks_that_flipped": sum("passed" in s and bool(s & {"failed", "invalid"}) for s in by_task.values()),
            "invalid": sum(t["outcome"] == "invalid" for t in trials),
            "infra_errors": sum(t["outcome"] == "infra_error" for t in trials),
            "cost_usd": round(sum(t["cost_usd"] or 0 for t in trials), 10),
            "infra_flagged_attempts": flagged}


# ---------------------------------------------------------------------------------------------------- job folders


def job_order(name: str) -> tuple[int, int, int] | None:
    """(attempt, 0 for a first or resume job else 1, retry number): the order a task's runs were made in."""
    m = JOB_NAME.fullmatch(name)
    if not m:
        return None
    return int(m[1]), int(m[2] == "retry"), int(m[3] or 0)


def trial_folders(job_dir: Path) -> list[tuple[str, Path]]:
    """(task, folder) of every trial folder of a job: a direct subfolder, not hidden, with config.json task.path."""
    found = []
    for p in sorted(job_dir.iterdir()) if job_dir.is_dir() else []:
        if p.is_dir() and not p.name.startswith("."):
            task = trial_task(p)
            if task:
                found.append((task, p))
    return found


def cut_short(trial: Path) -> bool:
    """A trial a stop signal interrupted: Pier, ended by SIGTERM or SIGINT, writes the result.json of every trial
    still running with `exception_info.exception_type` CancelledError (its traceback ends in KeyboardInterrupt).
    Such a trial did not finish: it is never scored as a finished trial, and a --resume runs it again (cli.md 5.4).
    """
    info = (read_dict(trial / "result.json") or {}).get("exception_info")
    return isinstance(info, dict) and (info.get("exception_type") in CUT_SHORT_EXCEPTIONS
                                       or "KeyboardInterrupt" in str(info.get("exception_traceback") or ""))


def unfinished(trial: Path) -> bool:
    """No parseable result.json, or one written for a trial a stop signal interrupted."""
    return read_dict(trial / "result.json") is None or cut_short(trial)


def finished_trials(job_dir: Path, job_ended: bool) -> list[tuple[str, Path]]:
    """Trial folders that hold a parseable result.json, and after a job's normal end every trial folder; never a
    trial a stop signal interrupted (`cut_short`)."""
    return [(task, p) for task, p in trial_folders(job_dir)
            if not cut_short(p) and (job_ended or read_dict(p / "result.json") is not None)]


# ---------------------------------------------------------------------------------------------------- faux backend


@dataclass
class FauxSpec:
    """One faux run: `valid`, `rule_error` (a copy of trial-rule-error/) or `infra` (no summary, no reward)."""

    kind: str
    reward: int | None
    activation: list = field(default_factory=list)
    cost_usd: float = 0


def faux_spec(rewards: dict[str, list], task: str, attempt: int, retry: bool) -> FauxSpec:
    """cli.md 6.2: entry `attempt` of the task's list, 1 when unlisted; `infra_error_once` is 1 in a retry job."""
    entries = rewards.get(task, [])
    entry = entries[attempt - 1] if attempt <= len(entries) else 1
    if entry == "infra_error_once":
        entry = 1 if retry else "infra_error"
    if entry == "infra_error":
        return FauxSpec("infra", None)
    if entry == "rule_error":
        return FauxSpec("rule_error", 0)
    if isinstance(entry, dict):
        return FauxSpec("valid", entry["reward"], entry.get("activation", []), entry.get("cost_usd", 0))
    return FauxSpec("valid", entry)


def engine_trial_unavailable(env=os.environ) -> str | None:
    """Why the engine's scripted trial cannot run here (None when it can): no Silo-Bench checkout with the bridge,
    no smoke instance in it, or a bridge that does not answer `hash` (its Python is missing or broken)."""
    from silo import bridge

    try:
        checkout = paths.silo_bench_dir(env)
    except paths.SiloBenchMissing as e:
        return str(e)
    if not (checkout / ENGINE_SMOKE_TASK).is_file():
        return f"the Silo-Bench checkout {checkout} has no {ENGINE_SMOKE_TASK}"
    try:
        bridge.engine_hash(env)
    except bridge.BridgeError as e:
        return str(e)
    return None


def faux_trial_source(env=os.environ) -> str:
    """`DECORUM_FAUX_TRIAL` (`fixture` when unset); `engine` where it cannot run is a usage error (exit 2)."""
    value = env.get("DECORUM_FAUX_TRIAL") or "fixture"
    if value not in FAUX_TRIALS:
        raise UsageError(f"DECORUM_FAUX_TRIAL={value!r}: give {' or '.join(FAUX_TRIALS)}")
    if value == "engine":
        problem = engine_trial_unavailable(env)
        if problem:
            raise UsageError(f"DECORUM_FAUX_TRIAL=engine, but the engine's scripted trial cannot run here: {problem}")
    return value


def run_engine_trial(decorum: Path, task: str, attempt: int, call: Call) -> int:
    """The engine's scripted smoke run under the call's version, written into `decorum` (a trial's
    `agent/decorum/`) as the launcher writes a team run: `job.json`, `bridge.log`, the bridge's files and
    `kernel_exit.json`. Returns the bridge's exit code."""
    from silo import bridge

    checkout = paths.silo_bench_dir()
    decorum.mkdir(parents=True)
    job = {"out": str(decorum), "rulebook": str(call.version_dir / paths.RULEBOOK),
           "wiring": str(call.version_dir / paths.WIRING),
           # the engine's name for describe_only (silo/run_silo.py rule_mode)
           "rules_mode": "announce" if call.rule_mode == "describe_only" else "enforce", "attempt": attempt,
           "instance": {"id": task, "task_type": "I-01", "seed": 0, "task_file": str(checkout / ENGINE_SMOKE_TASK)},
           "settings": {"model": "scripted", "max_rounds": ENGINE_SMOKE_ROUNDS, "llm_params": {}},
           "version": {"name": call.version, "sha256": call.version_sha256}}
    write_json_atomic(decorum / "job.json", job)
    with open(decorum / "bridge.log", "ab") as log:
        try:
            code = subprocess.run(bridge.argv("trial", str(decorum / "job.json")), cwd=checkout,
                                  stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  env=bridge.child_env(), timeout=ENGINE_TRIAL_TIMEOUT_SEC).returncode
        except subprocess.TimeoutExpired:
            code = -signal.SIGKILL
    write_json_atomic(decorum / "kernel_exit.json", {"exit_code": code})
    return code


def write_faux_trial(job_dir: Path, task: str, spec: FauxSpec, call: Call, log: Log | None = None,
                     attempt: int = 1) -> Path:
    """Write the trial of `task` into the job folder (cli.md 6.1); the folder appears whole.

    The folder is a copy of the fixture trial `SILO_FIXTURE` with the call's version, rule mode and models in its
    summary, the entry's cost and its behaviour activations (`behaviour.set_count`). A `"rule_error"` entry has
    `rule_errors` 1 in its summary; an infra entry has no summary and no reward. With the `engine` source
    (`call.faux_trial`) a `valid` entry's `agent/decorum/` is the engine's scripted run instead
    (`run_engine_trial`): its own rule errors and block counts stand unless an activation overrides a count, and the
    entry still decides the reward and the cost. A run that writes no summary is left without one (and without a
    reward), for the scoring rules to classify. In an `engine` call a fixture copy (a `"rule_error"` entry) names no
    engine (`summary.silo.sha256` all zeros, `NO_ENGINE`): no engine ran it, and the fixture's recorded hash would
    differ from the engine the call's other trials ran on.
    """
    name = f"{task[:32]}__{secrets.token_hex(4)[:7]}"
    tmp = job_dir / f".{name}.tmp"
    shutil.copytree(SILO_FIXTURE, tmp)
    engine = call.faux_trial == "engine" and spec.kind == "valid"
    if engine:
        shutil.rmtree(tmp / "agent" / "decorum")
        run_engine_trial(tmp / "agent" / "decorum", task, attempt, call)
    task_path = str(PurePosixPath("/faux/tasks") / task)
    config = read_dict(tmp / "config.json")
    config["task"]["path"] = task_path
    config["trial_name"] = name
    result = read_dict(tmp / "result.json")
    result.update(task_name=task, trial_name=name)
    result["config"]["task"]["path"] = task_path
    result["agent_result"] = {"cost_usd": spec.cost_usd}
    summary_path = tmp / "agent" / "decorum" / "summary.json"
    summary = read_dict(summary_path) if spec.kind != "infra" else None
    if summary is None:
        summary_path.unlink(missing_ok=True)
        (tmp / "verifier" / "reward.json").unlink()
        result["verifier_result"] = None
    else:
        summary["version"] = {"name": call.version, "sha256": call.version_sha256}
        summary.update(mode=call.mode, rule_mode=call.rule_mode, cost_usd=spec.cost_usd)
        if not engine:  # the engine's run keeps the rule errors it counted
            summary["rule_errors"] = 1 if spec.kind == "rule_error" else 0
        if call.faux_trial == "engine" and not engine:
            summary.setdefault("silo", {})["sha256"] = NO_ENGINE
        summary["models"] = {"authority": call.models["manager"], "worker": call.models["member"],
                             "authority_thinking": call.thinking["manager"],
                             "worker_thinking": call.thinking["member"]}
        summary["task"].update(id=task, task_type=task.rsplit("_s", 1)[0])
        summary["team"]["success"] = spec.reward == 1
        if spec.reward != 1:
            summary["team"].update(partial_score=0.0, agents_correct=0.0, failure_labels=["consensus_failure"])
        for a in spec.activation:
            behaviour.set_count(summary, {k: v for k, v in a.items() if k != "count"}, a["count"])
        write_json_atomic(summary_path, summary)
        write_json_atomic(tmp / "verifier" / "reward.json", {"reward": spec.reward})
        result["verifier_result"] = {"rewards": {"reward": spec.reward}}
    write_json_atomic(tmp / "config.json", config)
    write_json_atomic(tmp / "result.json", result)
    final = job_dir / name
    os.rename(tmp, final)
    return final


class FauxJob:
    """A faux job folder `<out>/jobs/<job>/` laid out as a launcher job; one trial is written per `advance`."""

    def __init__(self, call: Call, job_dir: Path, attempt: int, tasks: list[str], log: Log | None = None) -> None:
        self.call, self.dir, self.attempt, self.queue, self.log = call, job_dir, attempt, list(tasks), log
        self.retry = "-retry-" in job_dir.name
        self.killed = self.closed = False
        self.started_at = now()
        job_dir.mkdir(parents=True)
        decorum = {"schema_version": 1, "version": call.version, "version_dir": str(call.version_dir),
                   "version_sha256": call.version_sha256, "kernel_sha256": call.kernel_sha256, "mode": call.mode,
                   "rule_mode": call.rule_mode, "rule_modes": call.rule_modes, "overrides": {},
                   "dataset": call.dataset.ref, "tasks": tasks, "backend": "faux", "concurrency": call.concurrency,
                   "models": call.models, "thinking": call.thinking, "host_arch": platform.machine() or "unknown",
                   "pi_version": "faux", "task_images": {t: None for t in tasks}, "created_at": self.started_at}
        write_json_atomic(job_dir / "config.json", {"backend": "faux", "job_name": job_dir.name,
                                                    "faux_trial": call.faux_trial, "decorum": decorum})

    def running(self) -> bool:
        return bool(self.queue) and not self.killed

    def advance(self) -> None:
        task = self.queue.pop(0)
        write_faux_trial(self.dir, task, faux_spec(self.call.rewards, task, self.attempt, self.retry), self.call,
                         self.log, attempt=self.attempt)

    def stop(self) -> None:
        if self.closed:
            return
        self.killed, self.closed = bool(self.queue), True
        n = len(trial_folders(self.dir))
        write_json_atomic(self.dir / "result.json", {"started_at": self.started_at, "finished_at": now(),
                                                     "n_total_trials": n})


# ---------------------------------------------------------------------------------------------------- launchers


def launcher_argv(call: Call) -> list[str]:
    """The entry point of cli.md 7.4 for `--backend local`: this arm's launcher, `silo/run_silo.py`."""
    return [sys.executable, str(paths.silo(TREE) / "run_silo.py")]


def launcher_settings(call: Call, job: str, tasks: list[str]) -> dict[str, str]:
    """The settings of cli.md 7.2 for one job, in the table's order, and MODE (7.4)."""
    settings = {"VERSION": str(call.version_dir), "DATASET": str(call.dataset.path)}
    if tasks != list(call.dataset.tasks):
        settings["TASK_IDS"] = ",".join(tasks)
    settings.update(CONCURRENCY=str(call.concurrency), RULE_MODE=" ".join(call.rule_entries) or "all=enforce",
                    JOBS_DIR=str(call.out / "jobs"), JOB_NAME=job, MODE=call.mode)
    return settings


def launch_line(settings: dict[str, str], argv: list[str]) -> str:
    words = [f"{k}={shlex.quote(v)}" for k, v in settings.items()] + [shlex.quote(a) for a in argv]
    return "launch: " + " ".join(words)


# Launcher variables a caller's environment must not carry into a job: the settings of cli.md 7.2 (evaluate.sh sets
# those a job needs itself), and the prompt arm's launcher variables, which this arm's launcher does not read but a
# caller may still have set: BACKEND, TASKS / N_TASKS / RULEBOOK (they would contradict DATASET and VERSION) and
# PRIME_RESUME. Dropping them keeps a job only what evaluate.sh's own settings say.
LAUNCHER_SETTINGS = ("VERSION", "DATASET", "TASK_IDS", "CONCURRENCY", "RULE_MODE", "DRY_RUN", "JOBS_DIR", "JOB_NAME",
                     "MODE")
UNSET_FOR_LAUNCHER = LAUNCHER_SETTINGS + ("BACKEND", "TASKS", "N_TASKS", "RULEBOOK", "PRIME_RESUME")


def launcher_env(settings: dict[str, str], dry_run: bool) -> dict[str, str]:
    """The caller's environment, passed through, with the launcher settings of this job set and nothing else."""
    env = {k: v for k, v in os.environ.items() if k not in UNSET_FOR_LAUNCHER}
    env.update(settings)
    if dry_run:
        env["DRY_RUN"] = "1"
    return env


def signal_group(pgid: int, sig: int, leader: subprocess.Popen | None = None) -> bool:
    """Send `sig` (0: probe) to a process group; False when no live process of it is left."""
    if leader is not None:
        leader.poll()  # reap our own leader first: a zombie keeps the group id in use
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):  # no such group; macOS: EPERM for a group of zombies only
        return False
    return True


def end_group(pgid: int, leader: subprocess.Popen | None = None) -> bool:
    """SIGTERM a process group, SIGKILL what is left after the grace period; signals to us wait until it is done.

    False when the group still answers after a second grace period of SIGKILLs (on Linux a group of zombies does,
    e.g. under a PID 1 that reaps nothing); the caller logs it and goes on.
    """
    held = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
    try:
        if signal_group(pgid, signal.SIGTERM, leader):
            deadline = time.monotonic() + STOP_GRACE_SEC
            while time.monotonic() < deadline and signal_group(pgid, 0, leader):
                time.sleep(0.1)
            deadline = time.monotonic() + STOP_GRACE_SEC
            while signal_group(pgid, signal.SIGKILL, leader):
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.05)
        if leader is not None:
            leader.wait()
        return True
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, held)


def process_start(pid: int) -> str | None:
    """When a process started (`ps -o lstart`), to tell it from a later process that reuses its pid; None if gone.

    `ps` runs in the C locale and UTC, so the text does not depend on the caller's locale or time zone.
    """
    env = {"LC_ALL": "C", "TZ": "UTC", "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, env=env)
    return r.stdout.strip() or None


class LauncherJob:
    """A launcher process in its own process group, so the whole job can be ended (cli.md 5.4).

    While it runs, `<out>/launcher.json` names its group (pid and start time), so a `--resume` after this process
    was killed outright can end a launcher that outlived it before collecting (`end_orphan_launcher`).
    """

    def __init__(self, argv: list[str], env: dict[str, str], job_dir: Path, record: Path, log: Log,
                 tasks: list[str] | None = None) -> None:
        self.dir, self.record, self.log, self.tasks = job_dir, record, log, list(tasks or [])
        self.killed = False
        try:
            # the launcher must not inherit the signals this process holds back while it starts a job
            self.proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=2, stderr=2,
                                         start_new_session=True,
                                         preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS))
        except OSError as e:
            raise Crash(f"the launcher cannot be started: {e}") from None
        try:
            write_json_atomic(record, {"pgid": self.proc.pid, "started": process_start(self.proc.pid)})
        except BaseException:  # never leave a launcher running without its record
            self.stop()
            raise

    def running(self) -> bool:
        return self.proc.poll() is None

    def advance(self) -> None:
        time.sleep(POLL_SEC)

    def stop(self) -> None:
        """End what is left of the job's process group."""
        self.killed = self.killed or self.running()
        if not end_group(self.proc.pid, self.proc):
            self.log(f"the launcher's process group {self.proc.pid} still answers after SIGKILL; going on")
        self.record.unlink(missing_ok=True)


def end_orphan_launcher(out: Path, log: Log, dry_run: bool) -> None:
    """--resume: a launcher group recorded in `<out>/launcher.json` that is still alive is ended (a dry run refuses).

    The group is ours when its leader still runs with the recorded start time, or when no process has the leader's
    pid any more (a group id is a pid that cannot be reused while the group exists); a leader pid that now belongs
    to a process with another start time means our group is gone.
    """
    path = out / "launcher.json"
    if not path.exists():
        return
    record = read_dict(path) or {}
    pgid = record.get("pgid")
    if type(pgid) is not int or pgid <= 1:  # 0 and 1 would signal our own group or every process
        log(f"{path} names no launcher process group ({pgid!r}); ignored")
    else:
        started = process_start(pgid)
        if (started is None or started == record.get("started")) and signal_group(pgid, 0):
            if dry_run:
                raise UsageError(f"the launcher of an earlier call (process group {pgid}) is still running; "
                                 "a --resume without --dry-run ends it")
            log(f"ending the launcher of an earlier call that is still running (process group {pgid})")
            if not end_group(pgid):
                log(f"process group {pgid} still answers after SIGKILL; going on")
    if not dry_run:
        (out / "launcher.json").unlink(missing_ok=True)


class CostStop:
    """The stop file of a local job whose cost cap was reached (cli.md 5.4, 7.5): what to wait for, when to end it.

    `create` makes `<job>/STOP` (a regular empty file, only in the job folder the launcher made; a caller never makes
    the folder) and notes the trial folders present then; the unfinished ones are `waiting`. `must_end` is polled
    while the launcher runs and never says True while a trial being waited for is unfinished. It says True when a
    launcher that ignores the file (a trial folder appeared later than STOP_ADOPT_SEC after it) still has a task of
    the job to start, or when the launcher has not ended STOP_EXIT_GRACE_SEC after the last trial waited for
    finished (see STOP_FILE). Without a stop file (the folder is gone, or the file cannot be made) `create` returns
    None and the job is ended as before 7.5, once its running trials have finished.
    """

    def __init__(self, job_dir: Path, tasks: list[str], log: Log, seen: set[Path], accounted: set[Path]) -> None:
        self.dir, self.tasks, self.log = job_dir, tasks, log
        self.created = time.monotonic()
        self.seen = seen  # every trial folder of the job noticed so far
        self.waiting = {p for p in seen if p not in accounted}  # trials that run to their end, whatever happens
        self.ignored = False  # the launcher started a trial after it could have seen the file
        self.drained: float | None = None  # when every trial waited for had finished

    @classmethod
    def create(cls, job_dir: Path, tasks: list[str], log: Log, accounted: set[Path]) -> CostStop | None:
        path = job_dir / STOP_FILE
        try:
            if not job_dir.is_dir():
                raise FileNotFoundError(f"no job folder {job_dir}")
            path.touch()
            if not path.is_file():
                raise OSError(f"{path} is not a regular file")
        except OSError as e:
            log(f"cannot create the stop file {path} ({e}); the job is ended once its running trials finish")
            return None
        seen = {p for _, p in trial_folders(job_dir)}
        log(f"created {path}: the launcher starts no further trial; waiting for {len(seen - accounted)} "
            "running trial(s) and for the launcher to end")
        return cls(job_dir, tasks, log, seen, accounted)

    def must_end(self, accounted: set[Path]) -> bool:
        clock = time.monotonic()
        folders = dict((p, t) for t, p in trial_folders(self.dir))
        later = set(folders) - self.seen
        self.seen |= later
        if later and clock - self.created <= STOP_ADOPT_SEC:
            self.waiting |= later  # started before the launcher could see the file: it runs to its end
            self.drained = None
        elif later:
            if not self.ignored:
                self.log(f"the launcher started {', '.join(sorted(p.name for p in later))} after "
                         f"{self.dir / STOP_FILE} was created: it does not honour the stop file (cli.md 7.5; a "
                         "launcher before phase1-m3?); the trials running at the cap still run to their end")
            self.ignored = True
        if not self.waiting <= accounted:
            return False  # never end the job while a trial running at the cap is unfinished
        if self.ignored:
            started = set(folders.values())
            unstarted = [t for t in self.tasks if t not in started]
            running = sorted(p.name for p in folders if p not in accounted)
            if unstarted:
                self.log(f"the trials running at the cap have finished; ending the job so that "
                         f"{len(unstarted)} task(s) not started never start ({', '.join(unstarted)}); "
                         + (f"the trial(s) started after the stop file are ended with it, their cost unrecorded: "
                            f"{', '.join(running)}" if running else "no trial is running"))
                return True
            # every task has started: the launcher can start nothing more, so ending it would only lose cost
            self.waiting |= {p for p in folders if p not in accounted}
            if not self.waiting <= accounted:
                self.drained = None
                return False
        if self.drained is None:
            self.drained = clock
        if clock - self.drained > STOP_EXIT_GRACE_SEC:
            self.log(f"the launcher still runs {STOP_EXIT_GRACE_SEC:.0f} s after its last trial finished, although "
                     f"{self.dir / STOP_FILE} exists; ending the job")
            return True
        return False

    def ended(self, returncode: int | None) -> None:
        expected = " (expected after the stop file)" if returncode == 3 else ""
        self.log(f"the launcher of job {self.dir.name} ended by itself after the stop file: "
                 f"exit {returncode}{expected}")


# ---------------------------------------------------------------------------------------------------- one call


class Evaluation:
    """The state of one call: its results.json, kept in memory and rewritten after every change (cli.md 5.3)."""

    def __init__(self, call: Call, log: Log) -> None:
        self.call, self.log = call, log
        self.jobs_dir = call.out / "jobs"
        self.stopped: str | None = None
        self.accounted: set[Path] = set()  # trial folders whose run is in results.json (or was replaced there)
        # (attempt, task) -> (cost, infra_retries) of runs a stop signal cut short, added to the task's next run
        self.carried: dict[tuple[int, str], tuple[float | None, int]] = {}
        self.checked_configs: set[Path] = set()
        self.limits: object = None
        self.engine: str | None = None  # the Silo-Bench engine hash of the call's first trial (or job record)
        self.models_known = False
        self.results = {
            "schema_version": 1, "complete": False, "stopped": None, "unlocked": call.unlocked,
            "version": call.version, "version_sha256": call.version_sha256, "kernel_sha256": call.kernel_sha256,
            "dataset": call.dataset.ref, "tasks_requested": call.tasks_requested, "mode": call.mode,
            "rule_mode": call.rule_mode, "rule_modes": call.rule_modes, "backend": call.backend,
            "concurrency": call.concurrency, "models": call.models, "thinking": call.thinking, "attempts": [],
            "summary": summarize([], call.tasks_requested)}

    # ------------------------------------------------------------------------------------------ results.json

    def write(self) -> None:
        if self.call.dry_run:
            return
        self.results["summary"] = summarize(self.results["attempts"], self.call.tasks_requested)
        write_json_atomic(self.call.results_path, self.results)

    def entry(self, attempt: int) -> dict | None:
        return next((a for a in self.results["attempts"] if a["attempt"] == attempt), None)

    def pending_retry(self, trial: dict) -> bool:
        return trial["outcome"] == "infra_error" and trial["infra_retries"] < self.call.retry_infra

    def record(self, attempt: int, run: Run) -> None:
        """Add a run as the task's trial, or as the next run of an infra_error trial awaiting a retry.

        A retry run replaces the earlier run's entry: that entry is removed and the new one appended, so `trials`
        stays in the order the trials finished (cli.md 5.3), with `infra_retries` counted and the costs summed.
        """
        trials = self.entry(attempt)["trials"]
        trial = run.as_trial()
        old = next((t for t in trials if t["task"] == run.task), None)
        if old is not None:
            if not self.pending_retry(old):
                self.log(f"{run.trial_dir.parents[1]}: task {run.task} of attempt {attempt} already has its final "
                         "trial; this run is not scored")
                return
            trials.remove(old)
            trial["infra_retries"] = old["infra_retries"] + 1
            trial["cost_usd"] = add_costs(old["cost_usd"], trial["cost_usd"])
        self.add_carried(attempt, trial, fresh=old is None)
        trials.append(trial)
        self.log(f"attempt {attempt} {run.task}: {trial['outcome']}"
                 + (f" ({run.infra_reason})" if run.infra_reason else "") + f", run {trial['infra_retries'] + 1}")

    def add_carried(self, attempt: int, trial: dict, fresh: bool) -> None:
        """Add what the task's runs cut short by a stop signal cost (and, for a new entry, their retries)."""
        carried = self.carried.pop((attempt, trial["task"]), None)
        if carried is not None:
            trial["cost_usd"] = add_costs(trial["cost_usd"], carried[0])
            if fresh:
                trial["infra_retries"] = carried[1]

    def carry(self, attempt: int, task: str, cost: float | None, retries: int = 0) -> None:
        old_cost, old_retries = self.carried.get((attempt, task), (None, 0))
        self.carried[(attempt, task)] = (add_costs(old_cost, cost), max(old_retries, retries))

    def record_cut_short(self, attempt: int, job_dir: Path) -> None:
        """After this call ended a job (a cap, a stop signal): collect what finished, then record each trial that
        did not finish as an infra_error with infra_reason `signal`. Such a record is never final: a --resume runs
        the trial again (`reconcile`). A task that already has an entry keeps it (a cut-short retry run is not
        recorded; its cost is carried by the --resume)."""
        entry = self.entry(attempt)
        if entry is None:
            return
        try:
            self.sweep(attempt, job_dir, job_ended=False)
            have = {t["task"] for t in entry["trials"]}
            for task, p in trial_folders(job_dir):
                if p in self.accounted or task in have or task not in self.call.tasks or not unfinished(p):
                    continue
                self.accounted.add(p)
                run = score_run(p, task, self.call.mode, self.log)
                trial = dataclasses.replace(run, validity="infra_invalid", infra_reason="signal", reward=None,
                                            grade_source=None).as_trial()
                self.add_carried(attempt, trial, fresh=True)
                entry["trials"].append(trial)
                have.add(task)
                self.log(f"attempt {attempt} {task}: infra_error (signal): {p.name} was cut short when the job was "
                         "ended; a --resume runs it again")
            self.write()
        except Exception as e:  # noqa: BLE001 - never mask why the job was ended (a signal, a cap)
            self.log(f"could not record the trials cut short in {job_dir}: {e!r}")

    @staticmethod
    def cut_short_entry(t: dict) -> bool:
        """A recorded trial that did not finish: Pier's cut-short result.json, or none and recorded by
        `record_cut_short` (infra_reason `signal` without a result.json)."""
        folder = Path(t["trial_dir"]).parents[1]
        if not folder.is_dir():
            return False
        return cut_short(folder) or (not (folder / "result.json").exists() and t.get("infra_reason") == "signal")

    # ------------------------------------------------------------------------------------------ combining

    def adopt_or_compare_models(self, models: dict, thinking: dict, where: str) -> None:
        if not self.models_known:
            self.results["models"], self.results["thinking"] = models, thinking
            self.models_known = True
        elif (models, thinking) != (self.results["models"], self.results["thinking"]):
            raise Refusal(f"{where} names models {models} {thinking}, the call {self.results['models']} "
                          f"{self.results['thinking']}: refused to combine")

    def adopt_or_compare_engine(self, silo: object, where: str) -> None:
        """Every trial of one call runs on one Silo-Bench engine: the first hash seen (a trial's `summary.silo`, a
        job's `config.json` `decorum.silo`) is the call's, and any other is refused. A job record's hash of zeros
        (`SILO_SKIP_ENGINE_HASH`: the launcher did not ask the bridge) or a trial's (a faux fixture copy in an
        `engine` call) names no engine and is not compared."""
        value = silo.get("sha256") if isinstance(silo, dict) else None
        if not isinstance(value, str) or value == NO_ENGINE:
            return
        if self.engine is None:
            self.engine = value
        elif value != self.engine:
            raise Refusal(f"{where} names the Silo-Bench engine {value}, earlier trials {self.engine}: refused to "
                          "combine")

    def check_summary(self, summary: dict | None, where: str) -> None:
        """Refuse a trial whose summary names other hashes, rule mode, models, limits or Silo-Bench engine than the
        call."""
        if summary is None:
            return
        named = {key: summary[key] for key in ("rule_mode", "rule_modes") if key in summary}
        for key, part in (("version_sha256", "version"), ("kernel_sha256", "kernel")):
            if isinstance(summary.get(part), dict) and "sha256" in summary[part]:
                named[key] = summary[part]["sha256"]
        for key, value in named.items():
            if value != self.results[key]:
                raise Refusal(f"{where} names {key} {value!r}, the call {self.results[key]!r}: refused to combine")
        models = summary_models(summary)
        if models:
            self.adopt_or_compare_models(*models, where)
        limits = (summary.get("rulebook") or {}).get("limits") if isinstance(summary.get("rulebook"), dict) else None
        if limits is not None:
            if self.limits is None:
                self.limits = limits
            elif limits != self.limits:
                raise Refusal(f"{where} has limits {limits}, earlier trials {self.limits}: refused to combine")
        self.adopt_or_compare_engine(summary.get("silo"), where)

    def check_job_config(self, job_dir: Path) -> None:
        """The job's B-6 record, once the launcher wrote it, must name this call (layouts.md 9.3)."""
        if job_dir in self.checked_configs:
            return
        decorum = (read_dict(job_dir / "config.json") or {}).get("decorum")
        if not isinstance(decorum, dict):
            return
        self.checked_configs.add(job_dir)
        for key in ("version_sha256", "kernel_sha256", "mode", "rule_mode", "rule_modes", "dataset"):
            if decorum.get(key) != self.results[key]:
                raise Refusal(f"job {job_dir.name} config.json names {key} {decorum.get(key)!r}, the call "
                              f"{self.results[key]!r}: refused to combine")
        self.adopt_or_compare_models(decorum.get("models"), decorum.get("thinking"), f"job {job_dir.name} config.json")
        self.adopt_or_compare_engine(decorum.get("silo"), f"job {job_dir.name} config.json")

    # ------------------------------------------------------------------------------------------ collecting

    def collect(self, attempt: int, task: str, trial: Path) -> None:
        self.accounted.add(trial)
        if task not in self.call.tasks:
            self.log(f"{trial}: task {task} is not a task of this call; not scored")
            return
        grade = None
        if self.call.backend == "faux":
            spec = faux_spec(self.call.rewards, task, attempt, "-retry-" in trial.parent.name)
            grade = (spec.reward, "faux" if spec.reward is not None else None)
        run = score_run(trial, task, self.call.mode, self.log, grade)
        self.check_summary(run.summary, str(trial))
        self.record(attempt, run)
        self.write()
        self.check_caps()

    def sweep(self, attempt: int, job_dir: Path, job_ended: bool) -> list[str]:
        """Collect every finished trial of a job not yet accounted for, in the call's task order."""
        self.check_job_config(job_dir)
        order = {t: i for i, t in enumerate(self.call.tasks)}
        new = sorted(((t, p) for t, p in finished_trials(job_dir, job_ended) if p not in self.accounted),
                     key=lambda tp: (order.get(tp[0], len(order)), tp[1].name))
        for task, trial in new:
            self.collect(attempt, task, trial)
        return [t for t, _ in new]

    def jobs_of(self, attempt: int) -> list[Path]:
        """The job folders of an attempt in the order a task's runs were made in."""
        jobs = [(job_order(p.name), p) for p in self.jobs_dir.iterdir()] if self.jobs_dir.is_dir() else []
        return [p for o, p in sorted((o, p) for o, p in jobs if o and o[0] == attempt)]

    def next_job_name(self, attempt: int, kind: str) -> str:
        used = {job_order(p.name)[2] for p in self.jobs_of(attempt) if f"-{kind}-" in p.name}
        return f"attempt-{attempt}-{kind}-{next(r for r in range(1, len(used) + 2) if r not in used)}"

    def reconcile(self) -> None:
        """--resume: account for the runs results.json holds, then collect the finished runs it lacks (cli.md 5.4).

        A task's runs in an attempt are its trial folders in job order (first or resume job, then retry rounds).
        The recorded trial's folder and every run before it (the runs a retry replaced, and runs killed before
        they finished) are accounted for; a finished run after it is one whose rewrite a kill prevented.
        """
        self.models_known = any(a["trials"] for a in self.results["attempts"])
        for a in self.results["attempts"]:
            runs: dict[str, list[Path]] = {}
            for job in self.jobs_of(a["attempt"]):
                for task, p in trial_folders(job):
                    runs.setdefault(task, []).append(p)
            for t in list(a["trials"]):
                paths, recorded = runs.get(t["task"], []), Path(t["trial_dir"]).parents[1]
                dropped = self.cut_short_entry(t)
                if recorded in paths:
                    self.accounted.update(paths[:paths.index(recorded)])
                    # a dropped run without result.json stays unaccounted: it is no finished run
                    if not dropped or cut_short(recorded):
                        self.accounted.add(recorded)
                if dropped:  # did not finish: runs again, its cost and retries carried
                    a["trials"].remove(t)
                    a["complete"] = False
                    self.carry(a["attempt"], t["task"], t["cost_usd"], t["infra_retries"])
                    self.log(f"attempt {a['attempt']} {t['task']}: {recorded.name} was cut short by a stop signal; "
                             "it runs again")
                    continue
                self.check_summary(read_dict(Path(t["trial_dir"]) / "summary.json"), t["trial_dir"])
            # runs a stop signal cut short that results.json does not hold: their cost is carried (a run without
            # result.json is left alone: it is no finished run)
            for task, ps in runs.items():
                for p in ps:
                    if p not in self.accounted and cut_short(p):
                        self.accounted.add(p)
                        if task in self.call.tasks:
                            self.carry(a["attempt"], task, score_run(p, task, self.call.mode, self.log).cost_usd)
            for job in self.jobs_of(a["attempt"]):
                self.sweep(a["attempt"], job, job_ended=False)

    # ------------------------------------------------------------------------------------------ caps

    def check_caps(self) -> bool:
        """Set `stopped` once a cap is reached (cli.md 5.4); True when the call is stopped."""
        if self.stopped is None:
            c = self.call
            trials = [t for a in self.results["attempts"] for t in a["trials"]]
            bad = sum(t["outcome"] == "invalid" or (t["outcome"] == "infra_error" and not self.pending_retry(t))
                      for t in trials)
            if c.max_cost_usd is not None and summarize(self.results["attempts"], None)["cost_usd"] >= c.max_cost_usd:
                self.stopped = "max_cost"
            elif c.abort_after_invalid is not None and bad > c.abort_after_invalid:
                self.stopped = "too_many_invalid"
            if self.stopped:
                self.log(f"stopped: {self.stopped}")
        return self.stopped is not None

    # ------------------------------------------------------------------------------------------ running

    def plan(self, attempt: int) -> tuple[str, list[str]] | None:
        """The next job of an attempt: (job name, tasks), or None when the attempt is complete.

        Missing tasks go to a resume job, infra_error trials awaiting a retry to a retry job (cli.md 5.4).
        """
        entry = self.entry(attempt)
        if entry is None:
            return f"attempt-{attempt}", self.call.tasks
        have = {t["task"]: t for t in entry["trials"]}
        missing = [t for t in self.call.tasks if t not in have]
        pending = [t for t in self.call.tasks if t in have and self.pending_retry(have[t])]
        if not missing and not pending:
            return None
        if missing:
            return self.next_job_name(attempt, "resume"), missing
        return self.next_job_name(attempt, "retry"), pending

    def start(self, attempt: int, job: str, tasks: list[str]) -> FauxJob | LauncherJob:
        if self.entry(attempt) is None:
            self.results["attempts"].append({"attempt": attempt, "job": job, "started_at": now(), "complete": False,
                                             "trials": []})
        self.write()
        self.log(f"job {job}: attempt {attempt}, {len(tasks)} task(s)")
        job_dir = self.jobs_dir / job
        if self.call.backend == "faux":
            return FauxJob(self.call, job_dir, attempt, tasks, self.log)
        record = self.call.out / "launcher.json"
        settings = launcher_settings(self.call, job, tasks)
        return LauncherJob(launcher_argv(self.call), launcher_env(settings, dry_run=False), job_dir, record, self.log,
                           tasks)

    def watch(self, attempt: int, job: FauxJob | LauncherJob) -> list[str]:
        """Collect a job's trials as they finish; stop or end the job on a cap (cli.md 5.4). Returns those tasks.

        On the cost cap a local job gets the stop file (`CostStop`) and ends by itself; a faux job is ended once the
        trials running at the cap have finished; on too many invalid trials every job is ended at once.
        """
        collected: list[str] = []
        draining: set[Path] | None = None  # the trials that were running when the cost cap was reached
        stop: CostStop | None = None
        while True:
            running = job.running()
            collected += self.sweep(attempt, job.dir, job_ended=not running and not job.killed)
            if not running:
                if stop is not None and not job.killed:
                    stop.ended(job.proc.returncode)
                return collected
            if self.stopped == "max_cost" and draining is None:
                if self.call.backend == "local" and isinstance(job, LauncherJob):
                    stop = CostStop.create(job.dir, job.tasks, self.log, self.accounted)
                draining = stop.waiting if stop else {p for _, p in trial_folders(job.dir) if p not in self.accounted}
            if self.stopped == "too_many_invalid":
                job.stop()
            elif stop is not None:
                if stop.must_end(self.accounted):
                    job.stop()
                else:
                    job.advance()
            elif draining is not None and draining <= self.accounted:
                job.stop()
            else:
                job.advance()

    def run_job(self, attempt: int, name: str, tasks: list[str]) -> list[str]:
        """Start a job and watch it; the job is ended on every way out, also a stop signal right after its start."""
        job = None
        held = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)  # until the job is in hand
        try:
            job = self.start(attempt, name, tasks)
            signal.pthread_sigmask(signal.SIG_SETMASK, held)
            return self.watch(attempt, job)
        finally:
            if job is not None:
                job.stop()
                if job.killed:
                    self.record_cut_short(attempt, job.dir)
            signal.pthread_sigmask(signal.SIG_SETMASK, held)

    def run_attempt(self, attempt: int) -> None:
        while True:
            planned = self.plan(attempt)
            if planned is None:
                self.entry(attempt)["complete"] = True
                self.write()
                return
            if self.check_caps():
                return
            name, tasks = planned
            collected = self.run_job(attempt, name, tasks)
            if self.stopped:
                return
            lost = [t for t in tasks if t not in collected]
            if lost:
                raise Crash(f"job {name} ended without trials for {', '.join(lost)}")

    def run(self) -> int:
        """The whole call, under the lock of its out folder: a second call on the same folder exits 2."""
        c = self.call
        c.out.mkdir(parents=True, exist_ok=True)
        lock = lock_out(c.out)
        try:
            return self.run_locked()
        finally:
            (c.out / OUT_LOCK).unlink(missing_ok=True)
            lock.close()

    def run_locked(self) -> int:
        c = self.call
        if not c.resume and c.results_path.exists():
            raise UsageError(f"{c.out} already holds a results.json (use another --out, or --resume)")
        if c.resume and c.results_path.exists():
            if self.load_recorded():
                return 0
        self.log.open(c.out / "evaluate.log")
        self.log(f"evaluate {c.version} ({c.version_sha256[:12]}) on {c.dataset.ref}, backend {c.backend}, mode "
                 f"{c.mode}, rule mode {c.rule_mode}, {c.attempts} attempt(s) of {len(c.tasks)} task(s); out {c.out}")
        self.log(SCORING_RULES)
        if c.resume:
            end_orphan_launcher(c.out, self.log, dry_run=False)
        if c.resume and c.results_path.exists():
            for stale in c.out.glob(".results.json.*.tmp"):
                stale.unlink()
            self.reconcile()
        for attempt in range(1, c.attempts + 1):
            self.run_attempt(attempt)
            if self.stopped:
                break
        return self.finish()

    def load_recorded(self) -> bool:
        """--resume on a results.json: check it can be combined with this call; True when it is complete."""
        c = self.call
        recorded = read_dict(c.results_path)
        if recorded is None or recorded.get("schema_version") != 1:
            raise UsageError(f"{c.results_path} is not a results.json this call can resume")
        for key in ("version_sha256", "kernel_sha256", "dataset", "mode", "rule_mode", "rule_modes", "backend",
                    "tasks_requested"):
            if recorded.get(key) != self.results[key]:
                raise UsageError(f"--resume: {c.results_path} has {key} {recorded.get(key)!r}, this call "
                                 f"{self.results[key]!r}")
        if len(recorded.get("attempts", [])) > c.attempts:
            raise UsageError(f"--resume: {c.results_path} has more attempts than --attempts {c.attempts}")
        if recorded.get("complete") and not any(self.cut_short_entry(t) for a in recorded.get("attempts", [])
                                                for t in a.get("trials", [])):
            return True
        self.results.update(attempts=recorded["attempts"], models=recorded["models"], thinking=recorded["thinking"],
                            unlocked=recorded["unlocked"] or c.unlocked)
        return False

    def finish(self) -> int:
        c = self.call
        complete = (self.stopped is None and len(self.results["attempts"]) == c.attempts
                    and all(a["complete"] for a in self.results["attempts"]))
        self.results.update(complete=complete, stopped=self.stopped)
        if complete and c.writes_score:
            append_score(c, summarize(self.results["attempts"], c.tasks_requested))
        self.write()
        self.log(f"{'complete' if complete else 'stopped: ' + str(self.stopped)}; results {c.results_path}")
        return 0 if complete else 3


def lock_out(out: Path):
    """Take the exclusive lock `<out>/.evaluate.lock` for one call; UsageError when another call holds it.

    The file is removed when the call ends; a lock taken on a file that was meanwhile removed and re-created by
    another call is detected by its inode and taken again.
    """
    path = out / OUT_LOCK
    while True:
        f = path.open("a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.close()
            raise UsageError(f"another evaluate.sh call is running on {out} (it holds {path})") from None
        try:
            if os.fstat(f.fileno()).st_ino == os.stat(path).st_ino:
                return f
        except FileNotFoundError:
            pass
        f.close()


def append_score(call: Call, summary: dict) -> None:
    """cli.md 5.6: append one `scores` entry to the version's manifest.json, atomically and under a lock.

    The lock is on manifest.json itself; a writer that replaced the file meanwhile is detected by its inode. The
    temporary file is written beside the version folder, never inside it (a version folder holds only V-1 entries).
    An entry for the same results.json is never added twice, so a resumed finish is idempotent.
    """
    path = call.version_dir / "manifest.json"
    entry = {"dataset": call.dataset.ref, "mode": call.mode, "rule_mode": call.rule_mode,
             "rule_modes": call.rule_modes, "attempts": call.attempts, "pass_rates": summary["pass_rate_per_attempt"],
             "mean": summary["mean"], "cost_usd": summary["cost_usd"], "results_path": str(call.results_path)}
    while True:
        with path.open("r", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            if os.fstat(f.fileno()).st_ino != os.stat(path).st_ino:
                continue
            manifest = json.load(f)
            if all(s.get("results_path") != entry["results_path"] for s in manifest["scores"]):
                manifest["scores"].append(entry)
                write_json_atomic(path, manifest, tmp_dir=call.version_dir.parent)
            return


# ---------------------------------------------------------------------------------------------------- dry run


def dry_run(call: Call, log: Log) -> int:
    """cli.md 5.5: print the launch of each job the call would start next, run the launcher's own dry run."""
    ev = Evaluation(call, log)
    if call.resume:
        end_orphan_launcher(call.out, log, dry_run=True)
    if call.resume and call.results_path.exists():
        if ev.load_recorded():
            return 0
        ev.reconcile()
    for attempt in range(1, call.attempts + 1):
        planned = ev.plan(attempt)
        if planned is None:
            continue
        job, tasks = planned
        if call.backend == "faux":
            print(f"launch: faux attempt={attempt} tasks={','.join(tasks)}", flush=True)
            continue
        argv, settings = launcher_argv(call), launcher_settings(call, job, tasks)
        print(launch_line(settings, argv), flush=True)
        try:
            rc = subprocess.run(argv, env=launcher_env(settings, dry_run=True), stdin=subprocess.DEVNULL).returncode
        except OSError as e:
            raise UsageError(f"the launcher cannot be started: {e}") from None
        if rc != 0:
            raise UsageError(f"the launcher's dry run of job {job} exited {rc}")
    return 0


# ---------------------------------------------------------------------------------------------------- main


def evaluate(argv: list[str]) -> int:
    log = Log()

    def terminate(signum, _frame):
        for s in SIGNALS:
            signal.signal(s, signal.SIG_IGN)
        raise Terminated(signal.Signals(signum).name)

    previous = {s: signal.signal(s, terminate) for s in SIGNALS}
    try:
        call = prepare_call(parse_args(argv))
        if call.dry_run:
            return dry_run(call, log)
        return Evaluation(call, log).run()
    except UsageError as e:
        log(str(e) if isinstance(e, Refusal) else f"{e}\n{USAGE}")
        return 2
    except (Crash, Terminated) as e:
        log(f"crash: {e}" if isinstance(e, Crash) else f"terminated by {e}")
        return 1
    except Exception:  # any other failure is a crash too (cli.md 5): logged, exit 1
        log(f"crash:\n{traceback.format_exc()}")
        return 1
    finally:
        log.close()
        for s, handler in previous.items():
            signal.signal(s, handler)


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "evaluate":
        print("usage: collect.py evaluate <version> <dataset> [flags]  (see evaluate.sh)", file=sys.stderr)
        return 2
    return evaluate(argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
