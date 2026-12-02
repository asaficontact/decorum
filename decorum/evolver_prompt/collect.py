#!/usr/bin/env python3
"""The collector behind `evaluate.sh` (contracts/cli.md sections 5 to 7; E-15, E-15a, E-16).

    collect.py evaluate <version> <dataset> [flags]     # what evaluate.sh runs: flags and exit codes in cli.md 5

One call evaluates one version on one dataset file. Attempt k of the requested tasks is one launcher job
(`local`: run_baseline.sh, `prime`: run_prime.py, `faux`: in process, cli.md 6: each trial the kernel's scripted trial
`--faux smoke` run on the host with the version (from phase1-m4, WE6.2), or a copy of a contract fixture trial before); its `infra_error` trials are re-run in retry jobs, and a `--resume` launches only what is missing. The
job folder is watched while the job runs; every trial that finishes is classified by the scoring rules of cli.md
5.7 and `<out>/results.json` is rewritten atomically. Nothing is copied out of a trial folder.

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

from loop import dataset_file, hashes, paths

EVOLVER = paths.OWN  # this clone's folder (runs, results); phase 1's shared files are paths.SHARED
TREE = paths.TREE
FIXTURES = paths.contracts(TREE) / "fixtures"
# The lead-mode fixture replay: the kernel's faux lead trial (PLAN.md 2.6), a lead trace (`summary.json` `lead`, the
# sessions of the lead and its subagents) the loop can read, where the contract fixtures hold forum trials only.
LEAD_FIXTURE = EVOLVER / "loop" / "tests" / "fixtures" / "trial-lead"
# A rewards-file activation of a lead trial is a behaviour activation with the fake backend's SET semantics
# (`loop/fake/backend.py` `activate_summary`, `activate_sessions`): afterwards `behaviour.count` of its signature is
# `count`. The rule form {rule, hook, effect, count} stays the forum mode's (cli.md 6.2).
BEHAVIOUR_ACTIVATION_KEYS = ("metric", "role", "fork", "command", "pattern", "scope", "count")
HOOKS = tuple(json.loads((paths.contracts(TREE) / "hook-effects.json").read_text())["hooks"])

USAGE = ("usage: evaluate.sh <version> <dataset> [--attempts n] [--tasks id,id,...|@file] "
         "[--mode forum|single|vote|peer-review|lead] [--backend local|prime|faux] [--rule-mode <entry>]... "
         "[--concurrency n] [--max-cost-usd x] [--abort-after-invalid n] [--retry-infra n] [--resume] [--out dir] "
         "[--no-manifest-write] [--allow-unlocked] [--dry-run]")
VALUE_FLAGS = {"--attempts", "--tasks", "--mode", "--backend", "--rule-mode", "--concurrency", "--max-cost-usd",
               "--abort-after-invalid", "--retry-infra", "--out"}
SWITCHES = {"--resume", "--no-manifest-write", "--allow-unlocked", "--dry-run"}
MODES = ("forum", "single", "vote", "peer-review", "lead")
# Lead mode (docs/PRDs/evolver-prompt/PLAN.md 2, 4.2) is scored as a comparison mode: TR-7 validity, no rule loaded
# (`--rule-mode all=enforce` only, `rule_errors` 0), the manager model for the lead and the member model for its
# subagents. The prompt Evolver calls evaluate.sh with `--mode lead`. Every mode but forum is a comparison mode.
LEAD_SESSIONS = ("manager", "lead")  # the session folders that answer with the manager model (forum, lead mode)
BACKENDS = ("local", "prime", "faux")
DEFAULT_CONCURRENCY = {"local": 2, "prime": 10, "faux": 1}
THINKING = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
# The launcher's model and thinking defaults (B-8): a real call records what it launched with (the environment,
# else these) until the job's config.json says what was used.
LAUNCHER_DEFAULTS = {"AUTHORITY_MODEL": "openai/gpt-6-luna", "WORKER_MODEL": "openai/gpt-6-luna",
                     "AUTHORITY_THINKING": "low", "WORKER_THINKING": "low"}
# A faux call records the launcher defaults of cli.md 5.3 as the contract states them (Kimi K3 at max, K2.7-code at
# high): the contract fixture trials it copies name those models, so a faux call and its trials agree.
FAUX_DEFAULTS = {"AUTHORITY_MODEL": "moonshotai/kimi-k3", "WORKER_MODEL": "moonshotai/kimi-k2.7-code",
                 "AUTHORITY_THINKING": "max", "WORKER_THINKING": "high"}
VERSION_NAME = re.compile(r"v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+")
RULE_KEY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")
HEX64 = re.compile(r"[0-9a-f]{64}")
JOB_NAME = re.compile(r"attempt-([1-9][0-9]*)(?:-(retry|resume)-([1-9][0-9]*))?")
KERNEL_INFRA_REASONS = ("kernel_crash", "signal", "model_api")
EFFECTS = ("allow", "refuse", "defer", "notify", "route")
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
# The faux trial source (cli.md 6.1). `kernel`: the kernel's scripted trial (WE6.2, phase 1 W4.18), when the tree's
# main.ts has it (the `--faux smoke|deadlock` scripts and `--rule-mode`), node runs it and the kernel's packages are
# installed; `fixture`: a copy of a contract fixture trial (before phase1-m4). DECORUM_FAUX_TRIAL=kernel|fixture
# forces one (kernel and not available: exit 2); unset, the kernel's when available.
FAUX_TRIAL_ENV = "DECORUM_FAUX_TRIAL"
KERNEL_SCRIPT_MARKS = ("--faux smoke|deadlock", '"rule-mode"')
KERNEL_PACKAGE = Path("node_modules") / "@earendil-works" / "pi-coding-agent" / "package.json"
KERNEL_TRIAL_SEC = 300.0  # one scripted trial takes about a second; past this it is ended and has no summary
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
    faux_trial: str = "fixture"  # faux only: `kernel` (the scripted trial) or `fixture` (cli.md 6.1)

    @property
    def results_path(self) -> Path:
        return self.out / "results.json"

    @property
    def writes_score(self) -> bool:
        return self.manifest_write and self.tasks_requested is None


def resolve_version(arg: str) -> tuple[Path, str, list[str]]:
    """The version folder, its name (cli.md 1.2) and its rule keys (the `rules/<key>.ts` files). A bare name is a
    folder of this clone's own `versions/` (the lead base and its promoted children, PLAN.md 4.4), else of
    `decorum/versions/`; a bare name present in both is refused, so a rules version never stands in silently."""
    folder = Path(arg)
    if "/" not in arg:
        own, shared = EVOLVER / "versions" / arg, TREE / "decorum" / "versions" / arg
        if own.is_dir() and shared.is_dir():
            raise UsageError(f"version {arg} exists both in {own.parent} and in {shared.parent}: give its path")
        folder = own if own.is_dir() else shared
    folder = folder.resolve()
    if not folder.is_dir():
        raise UsageError(f"no version folder at {folder}")
    manifest = read_dict(folder / "manifest.json")
    name = manifest.get("name") if manifest and isinstance(manifest.get("name"), str) else folder.name
    if not VERSION_NAME.fullmatch(name):
        raise UsageError(f"{folder}: version name {name!r} matches neither v[0-9]{{3}}-... nor c-...")
    keys = sorted(p.name[:-3] for p in (folder / "rules").glob("*.ts") if not p.name.endswith(".test.ts"))
    return folder, name, keys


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
    """cli.md 5.2: the `rule_mode` and the `rule_modes` map of the given --rule-mode entries."""
    describe: list[str] = []
    for e in entries:
        if e in ("all=enforce", "all=describe_only"):
            continue
        key, _, value = e.partition("=")
        if value != "describe_only" or not RULE_KEY.fullmatch(key):
            raise UsageError(f"--rule-mode {e!r}: give all=enforce, all=describe_only or <rule-key>=describe_only")
        describe.append(key)
    if "all=enforce" in entries and "all=describe_only" in entries:
        raise UsageError("--rule-mode all=enforce and all=describe_only together")
    if mode != "forum" and any(e != "all=enforce" for e in entries):
        raise UsageError(f"--mode {mode} loads no rule: only --rule-mode all=enforce is accepted")
    unknown = [k for k in describe if k not in rule_keys]
    if unknown:
        raise UsageError(f"--rule-mode: the version has no rule {', '.join(unknown)}")
    if "all=describe_only" in entries:
        return "describe_only", {k: "describe_only" for k in rule_keys}
    if describe:
        return "per_rule", {k: "describe_only" for k in dict.fromkeys(describe)}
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
    """The models and thinking levels a call launches with (B-8); `member` is null under --mode single."""
    def setting(name: str) -> str:
        return FAUX_DEFAULTS[name] if backend == "faux" else os.environ.get(name) or LAUNCHER_DEFAULTS[name]

    single = mode == "single"
    thinking = {"manager": setting("AUTHORITY_THINKING"), "member": None if single else setting("WORKER_THINKING")}
    for level in thinking.values():
        if level is not None and level not in THINKING:
            raise UsageError(f"thinking level {level!r} is not one of {', '.join(THINKING)}")
    return ({"manager": setting("AUTHORITY_MODEL"), "member": None if single else setting("WORKER_MODEL")}, thinking)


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
    chosen = data.get(call.version_sha256, data.get("*", {}))
    for task in call.tasks:
        for entry in chosen.get(task, [])[:call.attempts]:
            items = entry.get("activation", []) if isinstance(entry, dict) else []
            behaviour_items = [a for a in items if "metric" in a]
            if call.mode != "forum" and (entry == "rule_error" or len(behaviour_items) < len(items)):
                raise UsageError(f"{where}: {task}: a rule error or rule activation override on --mode {call.mode}, "
                                 "which loads no rule")
            if behaviour_items and call.mode != "lead":
                raise UsageError(f"{where}: {task}: a behaviour activation ({{metric, ..., count}}) is for "
                                 f"--mode lead only, not --mode {call.mode}")
    return chosen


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
        if isinstance(a, dict) and "metric" in a:  # a behaviour activation of a lead trial (loop/fake/backend.py)
            ok = (set(a) <= set(BEHAVIOUR_ACTIVATION_KEYS) and a["metric"] in ("spawns", "commands")
                  and type(a.get("count")) is int and a["count"] >= 0
                  and (a["metric"] == "spawns" or isinstance(a.get("command"), str)))
            if not ok:
                raise UsageError(f"{where}: activation item {a!r} is not {{metric: spawns, role?, fork?, count}} or "
                                 "{metric: commands, command, pattern?, scope?, count}")
            continue
        ok = (isinstance(a, dict) and set(a) == {"rule", "hook", "effect", "count"}
              and isinstance(a["rule"], str) and RULE_KEY.fullmatch(a["rule"]) and a["hook"] in HOOKS
              and a["effect"] in EFFECTS and type(a["count"]) is int and a["count"] >= 0)
        if not ok:
            raise UsageError(f"{where}: activation item {a!r} is not {{rule, hook, effect, count}}")


def prepare_call(args: Args) -> Call:
    """Check everything a call checks before it launches (cli.md 5.5) and build the Call."""
    attempts = whole(args, "--attempts", 1, 1)
    mode = choice(args, "--mode", MODES, "forum")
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
    if mode == "forum" and summary is not None and not (type(summary.get("rule_errors")) is int
                                                        and summary["rule_errors"] >= 0):
        log(f"{trial}: summary.json rule_errors {summary.get('rule_errors')!r} is not a count; read as unparseable")
        summary = None
    rule_errors = None  # null without a parseable summary; 0 in a comparison mode, which loads no rule (cli.md 5.7)
    if summary is not None:
        rule_errors = summary["rule_errors"] if mode == "forum" else 0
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


def kernel_trial_unavailable(tree: Path = TREE) -> str | None:
    """Why the kernel's scripted trial (cli.md 6.1, from phase1-m4) cannot run in `tree`, or None when it can."""
    main = tree / "decorum" / "kernel" / "src" / "main.ts"
    try:
        text = main.read_text(encoding="utf-8")
    except OSError:
        return f"no kernel at {main}"
    if not all(mark in text for mark in KERNEL_SCRIPT_MARKS):
        return f"{main} has no scripted trial with --rule-mode (phase 1 W4.18, K-7a)"
    if hashes.implementation(tree / "decorum") != "kernel":
        return f"node cannot run {main}: {hashes.unusable_reason()}"
    if not any((d / KERNEL_PACKAGE).is_file() for d in (main.parents[1], *main.parents[1].parents)):
        return f"the kernel's packages are not installed (run npm ci in {main.parents[1]})"
    return None


def faux_trial_source() -> str:
    """`kernel` or `fixture` (FAUX_TRIAL_ENV, else the kernel's when available)."""
    wanted = os.environ.get(FAUX_TRIAL_ENV) or None
    if wanted not in (None, "kernel", "fixture"):
        raise UsageError(f"{FAUX_TRIAL_ENV}={wanted!r}: give kernel or fixture")
    if wanted == "fixture":
        return "fixture"
    why = kernel_trial_unavailable()
    if why is not None and wanted == "kernel":
        raise UsageError(f"{FAUX_TRIAL_ENV}=kernel: {why}")
    return "fixture" if why else "kernel"


def run_kernel_trial(decorum: Path, task: str, call: Call, log: Log | None) -> None:
    """The kernel's `--faux smoke` scripted trial with the call's version, mode and rule mode (cli.md 6.1), run on
    the host against a scratch git repository under $TMPDIR, writing its trace into `decorum` (`agent/decorum/` of
    the trial folder) and its exit code into `kernel_exit.json` (layouts.md 8.5). A trial that does not end within
    KERNEL_TRIAL_SEC is ended (its process group) and has no summary."""
    node = hashes.node_binary()
    main = TREE / "decorum" / "kernel" / "src" / "main.ts"
    with tempfile.TemporaryDirectory(prefix="decorum-faux-") as scratch:
        s = Path(scratch)
        # The runtime adds safe.directory to the global git config on every trial: give it a private one.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=str(s / "gitconfig"), GIT_CONFIG_NOSYSTEM="1", PI_TELEMETRY="0")
        (s / "gitconfig").write_text("")
        repo = s / "repo"
        repo.mkdir()
        (repo / "README.md").write_text(f"Faux trial of {task}.\n")
        ident = ["-c", "user.name=faux", "-c", "user.email=faux@example.invalid", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], [*ident, "commit", "-q", "-m", "base"]):
            subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)
        argv = [node, str(main), "run", "--version-dir", str(call.version_dir), "--instruction",
                f"Faux trial of task {task}.", "--repo", str(repo), "--out", str(decorum), "--work-dir",
                str(s / "work"), "--faux", "smoke", "--mode", call.mode]
        for entry in call.rule_entries:
            argv += ["--rule-mode", entry]
        decorum.mkdir(parents=True, exist_ok=True)
        with open(s / "kernel.out", "w+", encoding="utf-8") as output:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, env=env,
                                    start_new_session=True)
            code: int | None = None
            try:
                code = proc.wait(timeout=KERNEL_TRIAL_SEC)
            except subprocess.TimeoutExpired:
                pass
            finally:
                if proc.poll() is None:  # a timeout, or a stop signal (Terminated) while it ran
                    signal_group(proc.pid, signal.SIGKILL)
                    proc.wait()
            if code != 0 and log is not None:
                output.seek(0)
                log(f"faux: the kernel's scripted trial of {task} "
                    + (f"exited {code}" if code is not None else f"ran past {KERNEL_TRIAL_SEC:.0f} s and was ended")
                    + f": {output.read()[-1000:].strip()}")
    if code is None:
        (decorum / "summary.json").unlink(missing_ok=True)
    else:
        write_json_atomic(decorum / "kernel_exit.json", {"exit_code": code})
    relabel_sessions(decorum, call)


def relabel_sessions(decorum: Path, call: Call) -> None:
    """The scripted agents answer as `faux/<script>`; their assistant messages in the session files are relabelled
    with the call's models (the manager's or the lead's session with the manager model, every other with the member
    model), as
    `summary.json` `models` is (cli.md 6.1: the trial and results.json agree). So the model ids the host reads from
    the sessions (02 EA-46, the hold `model_changed`) are the same whether a faux trial is the scripted trial or a
    fixture copy (a `"rule_error"` entry)."""
    for session in decorum.glob("sessions/*/*.jsonl"):
        spec = call.models["manager"] if session.parent.name in LEAD_SESSIONS else \
            (call.models["member"] or call.models["manager"])
        provider, _, model = spec.partition("/")
        lines = []
        for line in session.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                lines.append(line)
                continue
            message = event.get("message") if isinstance(event, dict) and event.get("type") == "message" else None
            if isinstance(message, dict) and message.get("role") == "assistant" and message.get("provider") == "faux":
                message.update(provider=provider, model=model)
                line = json.dumps(event, separators=(",", ":"))
            lines.append(line)
        session.write_text("\n".join(lines) + "\n", encoding="utf-8")


def comparison_summary(fixture: dict, call: Call, cost: float) -> dict:
    """The schema 1 summary a single, vote or peer-review trial writes (TR-2, TR-7; cli.md 6.1)."""
    return {"mode": call.mode, "valid": True, "validity": "valid", "infra_reason": None,
            "end_reason": fixture["end_reason"], "cost_usd": cost, "duration_sec": fixture["duration_sec"],
            "models": {"authority": call.models["manager"], "worker": call.models["member"],
                       "authority_thinking": call.thinking["manager"], "worker_thinking": call.thinking["member"]}}


def apply_activation(summary: dict, activation: list) -> None:
    """Each item sets rules.<rule>.by_hook.<hook>.<effect> to count, creating what is absent (cli.md 6.2)."""
    for a in activation:
        rule = summary["rules"].setdefault(a["rule"], {"enforcement": "prevented", "chars": 0, "max_handler_ms": 0,
                                                        "errors": 0, "probe_evaluations": 0, "by_hook": {}})
        counts = rule["by_hook"].setdefault(a["hook"], {"evaluations": a["count"], **{e: 0 for e in EFFECTS},
                                                        "errors": 0})
        counts[a["effect"]] = a["count"]


def _behaviour_activations(activation: list) -> list:
    return [a for a in activation if isinstance(a, dict) and "metric" in a]


def activate_lead_summary(summary: dict, activation: list) -> None:
    """The `summary.json` part of a lead trial's behaviour activations (the fake backend's, imported only then)."""
    if _behaviour_activations(activation):
        from loop.fake.backend import activate_summary
        for a in _behaviour_activations(activation):
            activate_summary(summary, a)


def activate_lead_sessions(decorum: Path, summary: dict, activation: list) -> None:
    """The session part of a lead trial's behaviour activations, in the written `agent/decorum/` folder."""
    if _behaviour_activations(activation):
        from loop.fake.backend import activate_sessions
        for a in _behaviour_activations(activation):
            activate_sessions(decorum, summary, a)


def write_faux_trial(job_dir: Path, task: str, spec: FauxSpec, call: Call, log: Log | None = None) -> Path:
    """Write the trial of `task` into the job folder (cli.md 6.1); the folder appears whole.

    The folder is a copy of a fixture trial (`trial-rule-error/` for a `"rule_error"` entry; under `--mode lead` the
    lead fixture `LEAD_FIXTURE`, whose summary keeps its `lead` record and gets the call's models). With the kernel's
    scripted trial (`call.faux_trial == "kernel"`) a valid entry's `agent/decorum/` is instead the trace of the
    kernel's `--faux smoke` trial of the version, so the version's rules really run; a `"rule_error"` entry stays the
    fixture's rule error and an infra entry has no summary either way (cli.md 6.2: rewards-file semantics unchanged).
    """
    name = f"{task[:32]}__{secrets.token_hex(4)[:7]}"
    tmp = job_dir / f".{name}.tmp"
    if call.mode == "lead" and spec.kind != "rule_error":
        shutil.copytree(LEAD_FIXTURE, tmp)
        relabel_sessions(tmp / "agent" / "decorum", call)  # the faux lead's agents answer as faux/<script>
    else:
        shutil.copytree(FIXTURES / ("trial-rule-error" if spec.kind == "rule_error" else "trial-decisions"), tmp)
    scripted = call.faux_trial == "kernel" and spec.kind == "valid"
    if scripted:
        shutil.rmtree(tmp / "agent" / "decorum")
        run_kernel_trial(tmp / "agent" / "decorum", task, call, log)
    task_path = str(PurePosixPath("/faux/tasks") / task)
    config = read_dict(tmp / "config.json")
    config["task"]["path"] = task_path
    result = read_dict(tmp / "result.json")
    result["task_name"] = task
    result["config"]["task"]["path"] = task_path
    result["agent_result"] = {"cost_usd": spec.cost_usd}
    summary_path = tmp / "agent" / "decorum" / "summary.json"
    summary = read_dict(summary_path) if spec.kind != "infra" else None
    if spec.kind == "infra":
        summary_path.unlink()
        (tmp / "verifier" / "reward.json").unlink()
        result["verifier_result"] = None
    else:
        if summary is None:  # the scripted trial wrote no (parseable) summary: the collector classes it as such
            pass
        elif scripted:
            # The scripted trial writes its own version, kernel, mode and rule mode; the faux cost and the call's
            # models (the launcher defaults it records, cli.md 5.3) are set as in a fixture copy; a lead trial gets
            # its behaviour activations.
            summary["cost_usd"] = spec.cost_usd
            lead, member = ("manager", "member") if call.mode == "forum" else ("authority", "worker")
            if isinstance(summary.get("models"), dict):
                summary["models"].update({lead: call.models["manager"], member: call.models["member"],
                                          f"{lead}_thinking": call.thinking["manager"],
                                          f"{member}_thinking": call.thinking["member"]})
            if call.mode == "forum" and isinstance(summary.get("rules"), dict):
                apply_activation(summary, spec.activation)
            if call.mode == "lead" and isinstance(summary.get("lead"), dict):
                activate_lead_summary(summary, spec.activation)
        elif call.mode == "forum":
            summary["version"].update(name=call.version, sha256=call.version_sha256)
            summary["kernel"]["sha256"] = call.kernel_sha256
            summary.update(mode=call.mode, rule_mode=call.rule_mode, rule_modes=call.rule_modes, cost_usd=spec.cost_usd)
            apply_activation(summary, spec.activation)
        elif call.mode == "lead" and isinstance(summary.get("lead"), dict):  # the lead fixture: a lead trace
            summary["cost_usd"] = spec.cost_usd
            summary["models"] = {"authority": call.models["manager"], "worker": call.models["member"],
                                 "authority_thinking": call.thinking["manager"],
                                 "worker_thinking": call.thinking["member"]}
            activate_lead_summary(summary, spec.activation)
        else:
            summary = comparison_summary(summary, call, spec.cost_usd)
        if summary is not None:
            write_json_atomic(summary_path, summary)
            if call.mode == "lead" and isinstance(summary.get("lead"), dict):
                activate_lead_sessions(summary_path.parent, summary, spec.activation)
        reward = read_dict(tmp / "verifier" / "reward.json")
        reward["reward"] = spec.reward
        write_json_atomic(tmp / "verifier" / "reward.json", reward)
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
                         self.log)

    def stop(self) -> None:
        if self.closed:
            return
        self.killed, self.closed = bool(self.queue), True
        n = len(trial_folders(self.dir))
        write_json_atomic(self.dir / "result.json", {"started_at": self.started_at, "finished_at": now(),
                                                     "n_total_trials": n})


# ---------------------------------------------------------------------------------------------------- launchers


def launcher_argv(call: Call) -> list[str]:
    """The entry point of cli.md 7.4."""
    if call.backend == "local":
        return [str(TREE / "base_forum" / "scripts" / "run_baseline.sh")]
    python = os.environ.get("DECORUM_PRIME_PYTHON") or str(TREE / "base_forum" / ".venv-prime" / "bin" / "python")
    return [python, str(TREE / "base_forum" / "scripts" / "run_prime.py")]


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
# those a job needs itself; a Prime resume needs none), and BACKEND=prime, which would turn a local job into a paid
# Prime run, TASKS / N_TASKS / RULEBOOK, which would contradict DATASET and VERSION, PRIME_RESUME, another job.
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

    def check_summary(self, summary: dict | None, where: str) -> None:
        """Refuse a trial whose summary names other hashes, rule mode, models or limits than the call."""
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
                    # a dropped run without result.json stays unaccounted: a Prime resume may finish it in place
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
            # result.json is left alone: it is no finished run, and a Prime resume may still finish it in place)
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

    def plan(self, attempt: int, may_prime_resume: bool) -> tuple[str, list[str], bool] | None:
        """The next job of an attempt: (job name, tasks, Prime resume?), or None when the attempt is complete.

        Missing tasks go to a resume job, infra_error trials awaiting a retry to a retry job (cli.md 5.4). On Prime,
        the first job of a resumed attempt is instead the runner's own resume of the attempt's last job (7.4), which
        continues its unfinished trials in place; anything still missing after it gets the usual jobs.
        """
        entry = self.entry(attempt)
        if entry is None:
            return f"attempt-{attempt}", self.call.tasks, False
        have = {t["task"]: t for t in entry["trials"]}
        missing = [t for t in self.call.tasks if t not in have]
        pending = [t for t in self.call.tasks if t in have and self.pending_retry(have[t])]
        if not missing and not pending:
            return None
        jobs = self.jobs_of(attempt)
        if may_prime_resume and jobs and (jobs[-1] / "config.json").exists():
            return jobs[-1].name, missing + pending, True
        if missing:
            return self.next_job_name(attempt, "resume"), missing, False
        return self.next_job_name(attempt, "retry"), pending, False

    def start(self, attempt: int, job: str, tasks: list[str], prime_resume: bool) -> FauxJob | LauncherJob:
        if self.entry(attempt) is None:
            self.results["attempts"].append({"attempt": attempt, "job": job, "started_at": now(), "complete": False,
                                             "trials": []})
        self.write()
        self.log(f"job {job}: attempt {attempt}, {len(tasks)} task(s)" + (" (Prime resume)" if prime_resume else ""))
        job_dir = self.jobs_dir / job
        if self.call.backend == "faux":
            return FauxJob(self.call, job_dir, attempt, tasks, self.log)
        record = self.call.out / "launcher.json"
        if prime_resume:
            return LauncherJob(launcher_argv(self.call) + ["--resume", str(job_dir)], launcher_env({}, dry_run=False),
                               job_dir, record, self.log, tasks)
        settings = launcher_settings(self.call, job, tasks)
        return LauncherJob(launcher_argv(self.call), launcher_env(settings, dry_run=False), job_dir, record, self.log,
                           tasks)

    def watch(self, attempt: int, job: FauxJob | LauncherJob) -> list[str]:
        """Collect a job's trials as they finish; stop or end the job on a cap (cli.md 5.4). Returns those tasks.

        On the cost cap a local job gets the stop file (`CostStop`) and ends by itself; a Prime or faux job is ended
        once the trials running at the cap have finished; on too many invalid trials every job is ended at once.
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

    def run_job(self, attempt: int, name: str, tasks: list[str], prime_resume: bool) -> list[str]:
        """Start a job and watch it; the job is ended on every way out, also a stop signal right after its start."""
        job = None
        held = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)  # until the job is in hand
        try:
            job = self.start(attempt, name, tasks, prime_resume)
            signal.pthread_sigmask(signal.SIG_SETMASK, held)
            return self.watch(attempt, job)
        finally:
            if job is not None:
                job.stop()
                if job.killed:
                    self.record_cut_short(attempt, job.dir)
            signal.pthread_sigmask(signal.SIG_SETMASK, held)

    def run_attempt(self, attempt: int) -> None:
        may_prime_resume = self.call.backend == "prime" and self.call.resume
        while True:
            planned = self.plan(attempt, may_prime_resume)
            if planned is None:
                self.entry(attempt)["complete"] = True
                self.write()
                return
            if self.check_caps():
                return
            name, tasks, prime_resume = planned
            may_prime_resume = False
            collected = self.run_job(attempt, name, tasks, prime_resume)
            if self.stopped:
                return
            lost = [t for t in tasks if t not in collected]
            if lost and not prime_resume:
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
        planned = ev.plan(attempt, may_prime_resume=call.backend == "prime" and call.resume)
        if planned is None:
            continue
        job, tasks, prime_resume = planned
        if call.backend == "faux":
            print(f"launch: faux attempt={attempt} tasks={','.join(tasks)}", flush=True)
            continue
        if prime_resume:
            argv, settings = launcher_argv(call) + ["--resume", str(call.out / "jobs" / job)], {}
        else:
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
