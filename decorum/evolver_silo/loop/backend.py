"""The backend: runs `evaluate.sh`, the stage 0 check of a Silo version and `new_version.sh` for the host (02
sections 6 and 8; 06 WE1.3, WE7.1; docs/PRDs/evolver-silo/PLAN.md).

- `Backend` is the interface the loop calls. `evaluate` runs one call; `evaluate_pair` runs the two calls of a
  stage 2 window (EA-29) under one host lock (EA-28) with their concurrency capped (EA-52). After every call one
  line is appended to `host/fingerprints.jsonl` (02 section 5.16). It never raises on a non-zero exit: the exit
  code, the parsed `results.json` and what is wrong with it come back in an `EvalResult` whose `status` is the
  row of the exit-code table of EA-17.
- `EvaluateShBackend` runs the `evaluate.sh` command line of 02 section 6.3 in its own process group with the
  timeout of EA-16 and polls `results.json` while it runs (EA-18). E5 points it at the real `evaluate.sh`.
- `ScriptCommands` runs the stage 0 check (Silo-Bench's own validators of `rulebook.py` and `wiring.json`, then a
  free scripted team run under the child: `python -m src.decorum_bridge check` in the Silo-Bench checkout; phase 1's
  `check.sh` is never run) and this arm's `new_version.sh` for every real backend (`local`, `faux`);
  `EvaluateShBackend` delegates `check` and `new_version` to it.
- `loop/fake/backend.py` is the other implementation (02 section 6.5), with its own fakes of the two commands
  (`FakeCommands`), used only by `backend: fake`.

`results.json` is checked with a small required-field check (`check_results`), not with jsonschema, which is a
test-only dependency (07 section 8 item 3); a test proves the two agree on the contract fixtures.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from loop import paths
from loop.archive import utc_now
from silo import bridge

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
DEFAULT_TRIAL_WALL_CLOCK_SEC = 21600.0  # one team run: the launcher's own default (SILO_TRIAL_TIMEOUT_SEC)
_TOP = {"schema_version", "complete", "stopped", "unlocked", "version", "version_sha256", "kernel_sha256", "dataset",
        "tasks_requested", "mode", "rule_mode", "rule_modes", "backend", "concurrency", "models", "thinking",
        "attempts", "summary"}
_ATTEMPT = {"attempt", "job", "started_at", "complete", "trials"}
_TRIAL = {"task", "trial_dir", "reward", "outcome", "valid", "validity", "infra_reason", "infra_retries",
          "rule_errors", "end_reason", "cost_usd", "duration_sec", "grade_source"}
_SUMMARY = {"pass_rate_per_attempt", "mean", "tasks_that_flipped", "invalid", "infra_errors", "cost_usd",
            "infra_flagged_attempts"}
_VALIDITY_OUTCOME = {"valid": ("passed", "failed"), "rule_invalid": ("invalid",), "infra_invalid": ("infra_error",)}


@dataclass(frozen=True)
class EvalRequest:
    """One `evaluate.sh` call (02 section 6.3). `out` is absolute; `version_sha256` is the hash the results must
    name (EA-17); `models_baseline` is `state.models_baseline`, against which the fingerprint is compared."""

    version_dir: Path
    dataset: Path
    out: Path
    bucket: str
    candidate: str
    concurrency: int
    max_cost_usd: float
    version_sha256: str
    tasks: tuple[str, ...] | None = None
    abort_after_invalid: int | None = None
    attempts: int = 1
    resume: bool = False
    models_baseline: tuple[str, ...] = ()
    mode: str = "silo"  # --mode (cli.md 5.2): the run's `eval.mode` (`DEFAULT_MODE`); this arm runs silo only
    rule_modes: tuple[tuple[str, str], ...] = (("all", "enforce"),)  # one --rule-mode <key>=<mode> per entry


Progress = Callable[[EvalRequest, dict], None]  # called with each readable results.json while a call runs


@dataclass
class EvalResult:
    request: EvalRequest
    exit_code: int | None  # None when the call was killed at its timeout
    timed_out: bool
    results: dict | None  # the parsed results.json (None when missing or unparseable)
    problem: str | None  # missing | invalid_schema | wrong_hash: such results are handled as exit 1 (EA-17)
    started_at: str
    ended_at: str
    fingerprint: dict | None = None
    summaries: dict = field(default_factory=dict)  # (attempt, task) -> summary.json; the fake's memory mode only

    @property
    def status(self) -> str:
        """The row of the exit-code table (EA-17) this call falls in."""
        if self.results is not None and self.results.get("unlocked") is True:
            return "unlocked"
        if self.exit_code == 2:
            return "env_error"
        if self.problem is None and self.results is not None:
            if self.exit_code == 0 and self.results["complete"]:
                return "complete"
            if self.exit_code == 3 and self.results["stopped"] in ("too_many_invalid", "max_cost"):
                return self.results["stopped"]
        return "crash"


@dataclass
class CheckResult:
    """One stage 0 check (G0.6): its exit code (None on timeout) and its `check-result.json` records."""

    exit_code: int | None
    timed_out: bool
    records: list[dict]


def check_results(obj: object) -> list[str]:
    """The loop's required-field check of a `results.json` (07 section 8 item 3). Returns the problems found."""
    if not isinstance(obj, dict):
        return ["not an object"]
    problems = [f"missing {k}" for k in sorted(_TOP - obj.keys())]
    if problems:
        return problems
    if obj["schema_version"] != 1:
        problems.append("schema_version is not 1")
    for key in ("complete", "unlocked"):
        if not isinstance(obj[key], bool):
            problems.append(f"{key} is not a boolean")
    if obj["stopped"] not in (None, "max_cost", "too_many_invalid"):
        problems.append("bad stopped")
    if obj["complete"] is True and obj["stopped"] is not None:
        problems.append("complete while stopped")
    for key in ("version_sha256", "kernel_sha256"):
        if not isinstance(obj[key], str) or not _HEX64.match(obj[key]):
            problems.append(f"bad {key}")
    if obj["backend"] not in ("local", "faux"):
        problems.append("bad backend")
    if not isinstance(obj["attempts"], list) or not isinstance(obj["summary"], dict):
        return problems + ["attempts or summary has the wrong type"]
    problems += [f"summary misses {k}" for k in sorted(_SUMMARY - obj["summary"].keys())]
    for entry in obj["attempts"]:
        if not isinstance(entry, dict) or _ATTEMPT - entry.keys() or not isinstance(entry["trials"], list):
            problems.append("bad attempts[] entry")
            continue
        for trial in entry["trials"]:
            problems += _trial_problems(trial)
    return problems


def _trial_problems(trial: object) -> list[str]:
    if not isinstance(trial, dict) or _TRIAL - trial.keys():
        return ["bad trial entry"]
    problems = []
    if trial["outcome"] not in _VALIDITY_OUTCOME.get(trial["validity"], ()):
        problems.append(f"trial {trial['task']}: outcome {trial['outcome']} with validity {trial['validity']}")
    if trial["reward"] not in (0, 1, None) or isinstance(trial["reward"], bool):
        problems.append(f"trial {trial['task']}: bad reward")
    if trial["valid"] is not (trial["validity"] == "valid"):
        problems.append(f"trial {trial['task']}: valid does not match validity")
    cost = trial["cost_usd"]
    if cost is not None and (isinstance(cost, bool) or not isinstance(cost, (int, float)) or cost < 0):
        problems.append(f"trial {trial['task']}: bad cost_usd")
    if not isinstance(trial["infra_retries"], int) or trial["infra_retries"] < 0:
        problems.append(f"trial {trial['task']}: bad infra_retries")
    return problems


def read_results(path: Path, version_sha256: str, kernel_sha256: str) -> tuple[dict | None, str | None]:
    """Read one `results.json` and say what, if anything, makes it unusable (EA-17): `missing`,
    `invalid_schema` (unparseable or failing `check_results`) or `wrong_hash` (another version or kernel)."""
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError):
        return None, "invalid_schema"
    if check_results(obj):
        return None, "invalid_schema"
    if obj["version_sha256"] != version_sha256 or obj["kernel_sha256"] != kernel_sha256:
        return obj, "wrong_hash"
    return obj, None


@contextmanager
def host_lock(path: str | os.PathLike, *, poll_sec: float = 30.0,
              on_wait: Callable[[str], None] | None = None) -> Iterator[None]:
    """EA-28: hold an exclusive `flock` on `path` for one paid window. A second holder waits, polling every
    `poll_sec` and reporting through `on_wait` once per 10 minutes. The operating system frees the lock when
    the process dies, so a lock is never stale."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        last_report = None
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                now = time.monotonic()
                if on_wait is not None and (last_report is None or now - last_report >= 600):
                    on_wait(f"waiting for the host lock {path}")
                    last_report = now
                time.sleep(poll_sec)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def run_process_group(command: list[str], *, log_path: Path, timeout_sec: float, poll_sec: float = 60.0,
                      on_poll: Callable[[], None] | None = None, term_grace_sec: float = 30.0,
                      env: dict | None = None, cwd: Path | None = None) -> tuple[int | None, bool]:
    """Run `command` in a new process group, its output appended to `log_path`, calling `on_poll` every
    `poll_sec`. At `timeout_sec` the group gets SIGTERM and, `term_grace_sec` later, SIGKILL (EA-16).
    Returns (exit code, or None when killed; timed out). It never raises on a non-zero exit, and no process of
    the group outlives it."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                env=env, cwd=cwd, start_new_session=True)
    deadline = time.monotonic() + timeout_sec
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                _signal_group(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=term_grace_sec)
                except subprocess.TimeoutExpired:
                    pass
                return None, True
            try:
                return proc.wait(timeout=min(poll_sec, left)), False
            except subprocess.TimeoutExpired:
                if on_poll is not None:
                    on_poll()
    finally:
        _signal_group(proc.pid, signal.SIGKILL)  # whatever the leader left behind
        if proc.poll() is None:
            proc.wait()
        _wait_group_gone(proc.pid)


def _signal_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _wait_group_gone(pgid: int, limit_sec: float = 10.0) -> None:
    end = time.monotonic() + limit_sec
    while time.monotonic() < end:
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(0.02)


class Backend:
    """The interface of 02 section 3 (`backend.py`). Subclasses implement `_launch` (run one call and leave its
    `results.json` in `req.out`), `dry_run`, `check` and `new_version`; this class adds the host lock, the
    stage 2 window, the results reader and the fingerprint line."""

    takes_lock = True  # every paid call holds the host lock (EA-28); faux and fake calls take none

    def __init__(self, run_dir: Path | None, *, label: str, kernel_sha256: str, harness_commit: str,
                 retry_infra: int, concurrency_total: int, lock_path: str | os.PathLike, evaluate_sh: Path,
                 lock_poll_sec: float = 30.0, on_wait: Callable[[str], None] | None = None):
        self.run_dir = run_dir
        self.label = label
        self.kernel_sha256 = kernel_sha256
        self.harness_commit = harness_commit
        self.retry_infra = retry_infra
        self.concurrency_total = concurrency_total
        self.lock_path = lock_path
        self.evaluate_sh = evaluate_sh
        self.lock_poll_sec = lock_poll_sec
        self.on_wait = on_wait

    # ----------------------------------------------------------------------------------------- evaluate.sh
    def command(self, req: EvalRequest) -> list[str]:
        """The `evaluate.sh` command line of 02 section 6.3: the common flags and the call's own. The mode and
        the rule modes are the request's: `forum` and `all=enforce` for every call of the noise run and the
        rounds; VALIDATION and TEST calls name theirs (05 XP-22, 02 section 6.6), one `--rule-mode` per entry."""
        cmd = [str(self.evaluate_sh), str(req.version_dir), str(req.dataset), "--mode", req.mode]
        for key, mode in req.rule_modes:
            cmd += ["--rule-mode", f"{key}={mode}"]
        cmd += ["--backend", self.label, "--retry-infra", str(self.retry_infra),
                "--no-manifest-write", "--max-cost-usd", f"{req.max_cost_usd:.4f}", "--out", str(req.out),
                "--attempts", str(req.attempts), "--concurrency", str(req.concurrency)]
        if req.tasks is not None:
            cmd += ["--tasks", ",".join(req.tasks)]
        if req.abort_after_invalid is not None:
            cmd += ["--abort-after-invalid", str(req.abort_after_invalid)]
        if req.resume:
            cmd.append("--resume")
        return cmd

    def evaluate(self, req: EvalRequest, on_progress: Progress | None = None) -> EvalResult:
        """One call in its own window. `on_progress(req, results)` gets each readable `results.json` while the call
        runs (EA-18)."""
        with self._window():
            result = self._evaluate(req, on_progress)
        self._record(result)
        return result

    def evaluate_pair(self, a: EvalRequest, b: EvalRequest,
                      on_progress: Progress | None = None) -> tuple[EvalResult, EvalResult]:
        """EA-29: the two calls of a stage 2 window (`evaluate_window` with two calls)."""
        first, second = self.evaluate_window([a, b], on_progress)
        return first, second

    def evaluate_window(self, requests: list[EvalRequest] | tuple[EvalRequest, ...],
                        on_progress: Progress | None = None) -> list[EvalResult]:
        """One evaluation window (EA-28, EA-29; 05 XP-21): the host lock once, every call started together in the
        given order, the host waits for all; an early stop of one does not stop another. Their concurrency values
        may add up to at most the total cap (EA-52). One fingerprint line per call, in the given order."""
        requests = list(requests)
        if not requests:
            return []
        total = sum(r.concurrency for r in requests)
        if total > self.concurrency_total:
            raise ValueError(f"concurrency {' + '.join(str(r.concurrency) for r in requests)} exceeds "
                             f"{self.concurrency_total}")
        with self._window(), ThreadPoolExecutor(max_workers=len(requests)) as pool:
            futures = [pool.submit(self._evaluate, req, on_progress) for req in requests]
            results = [f.result() for f in futures]
        for result in results:
            self._record(result)
        return results

    def read(self, req: EvalRequest) -> EvalResult:
        """The results of a call that already ended (a resume after the call), without calling again."""
        results, problem = read_results(req.out / "results.json", req.version_sha256, self.kernel_sha256)
        exit_code = 0 if results is not None and results["complete"] else 3
        return EvalResult(req, exit_code, False, results, problem, utc_now(), utc_now())

    def _window(self):
        if not self.takes_lock:
            return nullcontext()
        return host_lock(self.lock_path, poll_sec=self.lock_poll_sec, on_wait=self.on_wait)

    def _evaluate(self, req: EvalRequest, on_progress: Progress | None) -> EvalResult:
        started = utc_now()
        exit_code, timed_out = self._launch(req, on_progress)
        results, problem = read_results(req.out / "results.json", req.version_sha256, self.kernel_sha256)
        return EvalResult(req, exit_code, timed_out, results, problem, started, utc_now())

    def _launch(self, req: EvalRequest, on_progress: Progress | None) -> tuple[int | None, bool]:
        raise NotImplementedError

    # --------------------------------------------------------------------------------------- fingerprints
    def fingerprint(self, req: EvalRequest, result: EvalResult) -> dict:
        """The line of `host/fingerprints.jsonl` for one call (02 section 5.16)."""
        results = result.results or {}
        returned = sorted(self.models_returned(result))
        out = req.out
        if self.run_dir is not None and out.is_relative_to(self.run_dir):
            out = out.relative_to(self.run_dir)
        return {"out": str(out), "bucket": req.bucket, "candidate": req.candidate, "backend": self.label,
                "started_at": result.started_at, "ended_at": result.ended_at,
                "models_requested": results.get("models"), "thinking_levels": results.get("thinking"),
                "models_returned": returned,
                "model_changed": models_changed(returned, req.models_baseline, results.get("models"), req.mode),
                "harness_commit": self.harness_commit, "kernel_sha256": self.kernel_sha256}

    def models_returned(self, result: EvalResult) -> set[str]:
        """The distinct `<provider>/<model>` ids of the assistant messages in the trials' session files."""
        found: set[str] = set()
        for entry in (result.results or {}).get("attempts", []):
            for trial in entry["trials"]:
                for session in Path(trial["trial_dir"]).glob("sessions/*/*.jsonl"):
                    found |= _session_models(session)
        return found

    def _record(self, result: EvalResult) -> None:
        result.fingerprint = self.fingerprint(result.request, result)
        if self.run_dir is None:
            return
        path = self.run_dir / "host" / "fingerprints.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(result.fingerprint) + "\n")
            f.flush()
            os.fsync(f.fileno())

    # --------------------------------------------------------------------------------- other commands
    def dry_run(self, req: EvalRequest) -> int:
        """EA-53: the call with `--dry-run`: no lock, no results, no fingerprint. Returns the exit code."""
        raise NotImplementedError

    def check(self, version_dir: Path, out_dir: Path, env: dict, workspace: bool = False) -> CheckResult:
        """The stage 0 check (G0.6): `ScriptCommands.check` (the validators and the scripted smoke) on a real
        backend, `FakeCommands` on the fake."""
        raise NotImplementedError

    def new_version(self, parent: str, name: str, dest: Path, cwd: Path) -> int:
        """`new_version.sh` (02 section 6.1); returns its exit code (`ScriptCommands`, or the fake's)."""
        raise NotImplementedError

    def fault_point(self, name: str) -> None:
        """A named point of the host's work; the fake backend kills the host here when its scenario says so
        (`kill_host_at`, 02 section 6.5). Real backends do nothing."""


def models_changed(returned, baseline, requested: dict | None = None, mode: str = "forum") -> bool:
    """EA-46, 05 section 14: the one model-change rule of the run (the fingerprint line, the hold `model_changed`
    of the loop and of `finalists.py`, and the per-pass report all use it). A call (or one pass of it) changed
    model when it returned an id it should not have: one outside `state.models_baseline`, or, when the ids the
    call requested (its `results.json` `models`; under `--mode single` only the manager's) are in the baseline's
    form, one outside those. Returned ids that are a subset of the baseline and of what was requested are no
    change, also when some requested model never answered (a forum call whose member never spoke). Nothing
    returned, or no baseline yet, is no change. `mode` is kept for the callers; the requested ids already say it."""
    returned, baseline = set(returned or ()), set(baseline or ())
    if not returned or not baseline:
        return False
    if not returned <= baseline:
        return True
    wanted = {m for m in (requested or {}).values() if m}
    return bool(wanted) and wanted <= baseline and not returned <= wanted


def trial_models(trial_dir: str | Path) -> set[str]:
    """The distinct `<provider>/<model>` ids of the assistant messages in one trial's session files (the per-trial
    form of `Backend.models_returned`; 05 section 14 reports a model change per pass)."""
    found: set[str] = set()
    for session in Path(trial_dir).glob("sessions/*/*.jsonl"):
        found |= _session_models(session)
    return found


def _session_models(path: Path) -> set[str]:
    found = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return found
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get("message") if isinstance(event, dict) and event.get("type") == "message" else None
        if isinstance(message, dict) and message.get("role") == "assistant" and message.get("provider") \
                and message.get("model"):
            found.add(f"{message['provider']}/{message['model']}")
    return found


def git_head(tree: Path) -> str | None:
    """The commit checked out in `tree` (`harness_commit` and `guides_commit` at `init`), or None outside git."""
    done = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


class EvaluateShBackend(Backend):
    """`evaluate.sh` as a subprocess (EA-16 to EA-18; 06 WE5.7): the command line of 02 section 6.3 in its own
    process group with the timeout of EA-16 (`run_process_group`), `results.json` read with the required-field
    check, one fingerprint line per call. `backend: faux` runs it with `--backend faux` (the rewards file is
    `DECORUM_FAUX_REWARDS`, passed through in the environment) and takes no host lock.

    `check` (the stage 0 check) and `new_version` are delegated to `commands` (`ScriptCommands`, 06 WE7.1); by
    default those of the tree that holds `evaluate_sh`.

    `trial_env` (the run's `trials` block as launcher variables, `proposer.trial_env`: `AUTHORITY_MODEL`,
    `WORKER_MODEL`, `AUTHORITY_THINKING`, `WORKER_THINKING`) is laid over this process's environment for every
    `evaluate.sh` call; `collect.py` passes it on to run_baseline.sh and records the models in `results.json`. Empty:
    the environment is inherited unchanged."""

    def __init__(self, run_dir: Path, *, trial_margin_sec: float, poll_sec: float = 60.0,
                 term_grace_sec: float = 30.0, commands: "ScriptCommands | None" = None,
                 trial_env: dict[str, str] | None = None, trial_wall_clock_sec: float = DEFAULT_TRIAL_WALL_CLOCK_SEC,
                 **kwargs):
        super().__init__(run_dir, **kwargs)
        self.trial_env = dict(trial_env or {})
        self.trial_wall_clock_sec = float(trial_wall_clock_sec)
        self.takes_lock = self.label != "faux"
        self.trial_margin_sec = trial_margin_sec
        self.poll_sec = poll_sec
        self.term_grace_sec = term_grace_sec
        self.commands = commands if commands is not None else ScriptCommands(
            Path(self.evaluate_sh).resolve().parents[2], log_dir=run_dir / "host" if run_dir is not None else None,
            term_grace_sec=term_grace_sec)

    def timeout_sec(self, req: EvalRequest) -> float:
        """EA-16: ceil(trials x (1 + retry_infra) / concurrency) x (wall_clock_sec + trial_margin_sec), with
        `wall_clock_sec` the run's `eval.trial_wall_clock_sec`: the longest one team run may take (the launcher ends
        a run at `SILO_TRIAL_TIMEOUT_SEC`, which `trial_env` sets to the same value)."""
        trials = req.attempts * (len(req.tasks) if req.tasks is not None
                                 else len(json.loads(req.dataset.read_text(encoding="utf-8"))["tasks"]))
        return math.ceil(trials * (1 + self.retry_infra) / req.concurrency) * (
            self.trial_wall_clock_sec + self.trial_margin_sec)

    def _launch(self, req: EvalRequest, on_progress: Progress | None) -> tuple[int | None, bool]:
        def poll() -> None:
            results, problem = read_results(req.out / "results.json", req.version_sha256, self.kernel_sha256)
            if on_progress is not None and problem is None:
                on_progress(req, results)

        return run_process_group(self.command(req), log_path=req.out / "stdout.log", timeout_sec=self.timeout_sec(req),
                                 poll_sec=self.poll_sec, on_poll=poll, term_grace_sec=self.term_grace_sec,
                                 env=self.environment())

    def environment(self) -> dict[str, str] | None:
        """The environment of an `evaluate.sh` call: this process's with `trial_env` over it and the launcher's
        per-run limit (`SILO_TRIAL_TIMEOUT_SEC`) set to the run's `eval.trial_wall_clock_sec`."""
        return {**os.environ, "SILO_TRIAL_TIMEOUT_SEC": f"{self.trial_wall_clock_sec:.0f}", **self.trial_env}

    def dry_run(self, req: EvalRequest) -> int:
        """EA-53: in its own process group with a timeout; its output goes to `host/dry-run.log`."""
        exit_code, _ = run_process_group(self.command(req) + ["--dry-run"],
                                         log_path=self.run_dir / "host" / "dry-run.log", timeout_sec=600,
                                         term_grace_sec=self.term_grace_sec, env=self.environment())
        return 2 if exit_code is None else exit_code

    def check(self, version_dir: Path, out_dir: Path, env: dict, workspace: bool = False) -> CheckResult:
        return self.commands.check(version_dir, out_dir, env, workspace)

    def new_version(self, parent: str, name: str, dest: Path, cwd: Path) -> int:
        return self.commands.new_version(parent, name, dest, cwd)


DEFAULT_MODE = "silo"  # `eval.mode` of the Silo-Bench Evolver (docs/PRDs/evolver-silo/PLAN.md)
NEW_VERSION_SH = Path(paths.NEW_VERSION_SH_REL)
NEW_VERSION_TIMEOUT_SEC = 60  # 02 section 6.1
CHECK_STEPS = ("rulebook", "wiring", "smoke")  # the steps `src.decorum_bridge check` records, in order


def eval_mode(cfg: dict | None) -> str:
    """The run's `eval.mode` (`silo` when the configuration names none)."""
    return str(((cfg or {}).get("eval") or {}).get("mode") or DEFAULT_MODE)


def _record(step: str, status: str, message: str | None, code: str | None = None) -> dict:
    return {"step": step, "status": status, "code": code, "message": message, "file": None, "line": None,
            "key": None, "seconds": 0}


class ScriptCommands:
    """The stage 0 check of a Silo version and this arm's `new_version.sh` (02 section 6.1; `contracts/cli.md`
    section 2; 06 WE4.8, WE7.1). `tree` is the main checkout (the run's tree).

    - `check(version_dir, out_dir, env)`: `python -m src.decorum_bridge check <version_dir> --out <out_dir>` in the
      Silo-Bench checkout (`silo/bridge.py` says which Python runs it). It validates `rulebook.py` and `wiring.json`
      with Silo-Bench's own validators (the rulebook's checks are tried in a separate process) and, when both hold,
      runs one free scripted team run under the version, which calls no model. Records: one per step (`rulebook`,
      `wiring`, `smoke`), read from `out_dir/check-result.json`. Exit 0: every step passed; 1: a step failed (the
      version is at fault: stage 0 rejects it); anything else, or no readable records, is the host's environment
      (no Silo-Bench checkout, no Python with its packages) and comes back as exit 2, which stops the run instead
      of rejecting every candidate. Its own process group, killed at `gate_timeout_sec` (`stage0.gate_timeout_sec`;
      then `timed_out`, finding `smoke_timeout`); output goes to `out_dir/stdout.log`. `smoke=False`
      (`stage0.smoke: false`) passes `--no-smoke`: the format checks alone. `workspace` is accepted for the
      interface and changes nothing.
    - `new_version(parent, name, dest, cwd)`: the `new_version.sh` of the tree `dest` belongs to (`dest` is
      `<tree>/decorum/versions`: in a workspace the exported copy's, EA-47 step 4), run in `cwd` with
      `--dest dest`, its own process group, timeout 60 s; its output is appended to `log_dir/new_version.log`
      (discarded without a `log_dir`). Returns the exit code (a timeout is returned as 2)."""

    def __init__(self, tree: Path, *, log_dir: Path | None = None, gate_timeout_sec: float = 600.0,
                 new_version_timeout_sec: float = NEW_VERSION_TIMEOUT_SEC, term_grace_sec: float = 30.0,
                 gate_tree: Path | None = None, smoke: bool = True):
        self.tree = Path(tree).resolve()
        # Kept for the callers (an explore run's clean copy of its commit); the check runs in the Silo-Bench checkout.
        self.gate_tree = Path(gate_tree).resolve() if gate_tree is not None else self.tree
        self.log_dir = Path(log_dir) if log_dir is not None else None
        self.gate_timeout_sec = gate_timeout_sec
        self.new_version_timeout_sec = new_version_timeout_sec
        self.term_grace_sec = term_grace_sec
        self.smoke = smoke

    def environment(self, env: dict | None = None) -> dict:
        """This process's environment, then `env`. Model keys never matter: the check calls no model."""
        return {**os.environ, **(env or {})}

    def check_command(self, version_dir: Path, out_dir: Path) -> list[str]:
        """The stage 0 check's command line (absolute paths)."""
        extra = [] if self.smoke else ["--no-smoke"]
        return bridge.argv("check", str(Path(version_dir).resolve()), "--out", str(Path(out_dir).resolve()), *extra)

    def check(self, version_dir: Path, out_dir: Path, env: dict, workspace: bool = False) -> CheckResult:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "check-result.json").unlink(missing_ok=True)
        try:
            command, cwd = self.check_command(version_dir, out_dir), paths.silo_bench_dir()
        except paths.SiloBenchMissing as e:
            return self._result(out_dir, 2, [_record("smoke", "fail", str(e), "environment")])
        try:
            exit_code, timed_out = run_process_group(command, log_path=out_dir / "stdout.log",
                                                     timeout_sec=self.gate_timeout_sec, poll_sec=60.0,
                                                     term_grace_sec=self.term_grace_sec,
                                                     env=bridge.child_env(self.environment(env)), cwd=cwd)
        except OSError as e:  # the Python of the Silo-Bench checkout cannot be started
            return self._result(out_dir, 2, [_record("smoke", "fail", f"the bridge cannot be started: {e}",
                                                     "environment")])
        if timed_out:
            return CheckResult(None, True, [])
        records = read_check_records(out_dir / "check-result.json")
        if exit_code not in (0, 1) or records is None:
            with open(out_dir / "stdout.log", "a", encoding="utf-8") as log:
                log.write(f"evolver: the stage 0 check exited {exit_code} "
                          f"{'without' if records is None else 'with'} a readable check-result.json; handled as "
                          "exit 2 (the host's environment: the Silo-Bench checkout or its Python)\n")
            return self._result(out_dir, 2, [_record("smoke", "fail", f"the stage 0 check exited {exit_code} before "
                                                     "it could judge the version: check SILO_BENCH_DIR and "
                                                     "SILO_PYTHON (see stdout.log)", "environment")])
        return CheckResult(exit_code, False, records)

    @staticmethod
    def _result(out_dir: Path, exit_code: int, records: list[dict]) -> CheckResult:
        if records:
            (out_dir / "check-result.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        return CheckResult(exit_code, False, records)

    def new_version(self, parent: str, name: str, dest: Path, cwd: Path) -> int:
        dest = Path(dest).resolve()
        script = paths.new_version_sh(dest.parents[1])  # <tree>/decorum/evolver_silo/new_version.sh (this arm's)
        log = self.log_dir / "new_version.log" if self.log_dir is not None else Path(os.devnull)
        exit_code, _ = run_process_group([str(script), parent, name, "--dest", str(dest)], log_path=log,
                                         timeout_sec=self.new_version_timeout_sec, poll_sec=60.0,
                                         term_grace_sec=self.term_grace_sec, env=self.environment(), cwd=Path(cwd))
        return 2 if exit_code is None else exit_code


_GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


def _git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env={**os.environ, **_GIT_ENV}, stdin=subprocess.DEVNULL)


def clean_tree(source: Path, commit: str, dest: Path) -> Path:
    """`dest`: a clean checkout of `commit` of the repository at `source` (`git clone --shared`, objects borrowed, no
    copy of them), reused while it is still exactly that commit with nothing changed or added; rebuilt otherwise.
    Phase 1's gate run there sees only the committed tree, never the operator's uncommitted work in `source`."""
    dest = Path(dest)
    if (dest / ".git").exists():
        head = _git(["rev-parse", "HEAD"], dest)
        status = _git(["status", "--porcelain", "--untracked-files=all"], dest)
        if head.returncode == 0 and head.stdout.strip() == commit and status.returncode == 0 and not status.stdout:
            return dest
    for stale in (dest, dest.with_name(dest.name + ".tmp")):
        if stale.exists():
            subprocess.run(["chmod", "-R", "u+w", str(stale)], capture_output=True)
            shutil.rmtree(stale)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    for args, cwd in ((["clone", "-q", "--shared", "--no-checkout", str(source), str(tmp)], None),
                      (["checkout", "-q", "--detach", commit], tmp)):
        res = _git(args, cwd)
        if res.returncode != 0:
            raise RuntimeError(f"a clean copy of {commit} for the gate could not be made: git {args[0]}: "
                               f"{res.stderr.strip()}")
    tmp.rename(dest)
    return dest


def read_check_records(path: Path) -> list[dict] | None:
    """The records of a `check-result.json` (`check-result.schema.json`: a list of objects, each with a `step` string
    and a `status` of pass, fail or skip), or None when the file is missing or is not such a list."""
    try:
        records = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(records, list) or not all(
            isinstance(r, dict) and isinstance(r.get("step"), str) and r.get("status") in ("pass", "fail", "skip")
            for r in records):
        return None
    return records
