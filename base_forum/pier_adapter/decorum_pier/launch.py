"""Start Pier with the launcher's stop file (decorum/evolver/contracts/cli.md section 7.5).

    pier-launch run <the arguments of `pier run`>     # base_forum/pier_adapter/pier-launch runs this with Pier's Python
    pier-launch --check                               # exit 2 if the installed Pier is not the one this file hooks

`pier run` queues every trial of the job at once: `Job._run_trials_with_queue` hands `TrialQueue.submit_batch` to one
asyncio TaskGroup, and `TrialQueue._run_trial` holds a `Semaphore(n_concurrent)` around
`_execute_trial_with_retries`, which creates the trial (and its folder). This entry point replaces `_run_trial` with
one that, once the semaphore is held and before the trial is created:

- for every start after the first `n_concurrent`, waits until `DECORUM_STOP_GAP_SEC` (default 10) seconds have
  passed since the last trial of the job ended, so a caller polling every few seconds can stop the next start;
- then checks `<job>/STOP`: if it exists, the task is not started (no trial folder, no sandbox, no model call), its
  id is appended to the file `DECORUM_STOP_REPORT` names (when set), and it is dropped from the job's results.

Trials already started run to their end. Everything else is Pier's own `pier run`. The hooked methods are private,
so Pier is pinned (`PIER_VERSION`) and the launch exits 2 before anything starts when the version or a hook differs.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Run as a script (pier-launch does), Python puts this folder first on sys.path; drop it so that nothing here shadows
# a module Pier imports.
if __name__ == "__main__" and sys.path and Path(sys.path[0] or ".").resolve() == Path(__file__).resolve().parent:
    del sys.path[0]

import asyncio  # noqa: E402
import functools  # noqa: E402
import importlib  # noqa: E402
import importlib.metadata  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from typing import Any  # noqa: E402

PIER_DIST = "datacurve-pier"
PIER_VERSION = "0.3.1"
HOOKS = (
    ("pier.trial.queue", "TrialQueue", "_run_trial"),
    ("pier.trial.queue", "TrialQueue", "_execute_trial_with_retries"),
    ("pier.job", "Job", "_run_trials_with_queue"),
)
STOP_FILE = "STOP"
GAP_ENV = "DECORUM_STOP_GAP_SEC"
REPORT_ENV = "DECORUM_STOP_REPORT"
DEFAULT_GAP_SEC = 10.0


def check() -> str | None:
    """None when the installed Pier is the pinned version and has every hooked method, else what is wrong."""
    try:
        version = importlib.metadata.version(PIER_DIST)
    except importlib.metadata.PackageNotFoundError:
        return f"{PIER_DIST} is not installed in this Python ({sys.executable})"
    if version != PIER_VERSION:
        return (f"{PIER_DIST} is {version}, but the stop file (cli.md 7.5) hooks the private trial queue of "
                f"{PIER_VERSION}: uv tool install --force {PIER_DIST}=={PIER_VERSION} --with-editable base_forum/pier_adapter")
    for module, cls, attr in HOOKS:
        try:
            owner = getattr(importlib.import_module(module), cls)
        except (ImportError, AttributeError) as e:
            return f"Pier has no {module}.{cls} ({e}): the stop file cannot be installed"
        if not callable(getattr(owner, attr, None)):
            return f"Pier's {cls} has no {attr}: the stop file cannot be installed"
    return None


def gap_sec(env: dict[str, str] | os._Environ = os.environ) -> float:
    """The wait after the last trial end before a refill start checks the stop file (10 s; tests set it lower)."""
    raw = env.get(GAP_ENV, "")
    return float(raw) if raw.strip() else DEFAULT_GAP_SEC


def task_id(trial_config: Any) -> str:
    """The task id of a trial config: the base name of its task path (layouts.md 8.1), else its trial name."""
    path = getattr(getattr(trial_config, "task", None), "path", None)
    return Path(path).name if path else str(getattr(trial_config, "trial_name", "") or "?")


class StopGate:
    """Decides, for each start of one job, whether it may start (cli.md 7.5)."""

    def __init__(self, job_dir: Path, n_concurrent: int, gap: float, report: str | None) -> None:
        self.stop_file = Path(job_dir) / STOP_FILE
        self.n_concurrent = n_concurrent
        self.gap = gap
        self.report = report
        self.started = 0
        self.last_end: float | None = None
        self.skipped: list[str] = []

    async def admit(self, tid: str) -> bool:
        """Called with a slot held: True to start the task, False when the stop file keeps it from starting."""
        if self.started >= self.n_concurrent:
            # a refill: wait until `gap` seconds after the last end (another trial may end meanwhile: wait again)
            while self.last_end is not None and (wait := self.last_end + self.gap - time.monotonic()) > 0:
                await asyncio.sleep(wait)
        if self.stop_file.exists():
            self.skipped.append(tid)
            if self.report:
                with open(self.report, "a") as f:
                    f.write(tid + "\n")
            return False
        self.started += 1
        return True

    def ended(self) -> None:
        self.last_end = time.monotonic()


def install() -> None:
    """Put the stop gate in front of Pier's per-trial execution (once)."""
    from pier.job import Job
    from pier.trial.queue import TrialQueue

    if getattr(TrialQueue._run_trial, "_decorum_stop_gate", False):
        return
    run_trial = TrialQueue._run_trial
    run_trials_with_queue = Job._run_trials_with_queue

    @functools.wraps(run_trial)
    async def gated_run_trial(self, trial_config):
        gate: StopGate | None = getattr(self, "_decorum_gate", None)
        if gate is None:
            return await run_trial(self, trial_config)
        async with self._semaphore:
            if not await gate.admit(task_id(trial_config)):
                return None
            try:
                return await self._execute_trial_with_retries(trial_config)
            finally:
                gate.ended()

    @functools.wraps(run_trials_with_queue)
    async def gated_run_trials_with_queue(self, *args, **kwargs):
        queue = self._trial_queue
        queue._decorum_gate = StopGate(Path(self.job_dir), queue._n_concurrent, gap_sec(), os.environ.get(REPORT_ENV) or None)
        results = await run_trials_with_queue(self, *args, **kwargs)
        return [r for r in results if r is not None]  # a task not started has no result

    gated_run_trial._decorum_stop_gate = True  # type: ignore[attr-defined]
    TrialQueue._run_trial = gated_run_trial
    Job._run_trials_with_queue = gated_run_trials_with_queue


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    problem = check()
    if problem:
        print(f"pier-launch: {problem}", file=sys.stderr)
        return 2
    if args == ["--check"]:
        return 0
    install()
    from pier.cli.main import app

    try:
        app(args=args, prog_name="pier")
    except SystemExit as e:
        if e.code is None or isinstance(e.code, int):
            return e.code or 0
        print(e.code, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
