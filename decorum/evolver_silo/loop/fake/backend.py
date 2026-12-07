"""`FakeBackend`: the one fake backend (02 section 6.5; 06 WE1.4).

It implements `Backend` inside the host process, with no Silo-Bench checkout and no model. Per trial it copies the
fixture trial `loop/tests/fixtures/trial-silo/` (one scripted Silo-Bench team run under the base version: five
agents on I-01, solved in three rounds; an infra error has no `summary.json`), patches it so the trial, its task and
`results.json` agree (as `contracts/cli.md` section 6.1 says for faux), writes the scenario's behaviour activations
into its summary (`activate_summary` below), and rewrites a `results.json` that passes the frozen schema after every
trial. Every trial is a Silo trial (`summary.json` `mode: silo`). The rule-error knobs (`rule_error_on`, outcome
`E`) give a valid failed trial (reward 0, no activation), as in the prompt Evolver's fake; the rule-invalid knobs
(`rule_invalid_on`, outcome `V`) give what a real Silo trial gives when a rule's check raised: `rule_errors` 1,
`rule_invalid`, outcome `invalid` (a fail, never re-run, no activation). It honours
`--tasks`, `--max-cost-usd`, `--abort-after-invalid`, `--retry-infra` and `--resume` as `cli.md` section 5.4
defines them, and appends fingerprint lines like the real backend. It runs `--attempts N` (attempt k of every task
as job `attempt-<k>`, cli.md 5.4) and records the call's `--mode` and `--rule-mode` entries in `results.json`
(cli.md 5.2) and in `calls`, so the VALIDATION and TEST calls of `finalists.py` run on it.

Three ways to run the same class:

- file mode (the loop tests): `FakeBackend(scenario, run_dir, ...)`;
- memory mode (the acceptance simulation): `FakeBackend(scenario, None, memory=True, ...)` writes no file at all;
  `EvalResult.results` is the would-be `results.json` and `EvalResult.summaries` holds each trial's
  `summary.json` by (attempt, task);
- subprocess mode: `python -m loop.fake.backend <version> <dataset> [evaluate.sh flags]` behaves as
  `evaluate.sh` does on the command line (exit codes, `--out`, `--dry-run`), so `EvaluateShBackend` and its
  process-group timeout can be tested on it. It reads the scenario from `DECORUM_FAKE_SCENARIO` and the kernel
  hash from `DECORUM_FAKE_KERNEL_SHA256`. Only this mode honours `hang_sec`.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from loop import behaviour, hashes, paths
from loop.archive import call_number, read_json, utc_now, write_json_atomic
from loop.backend import Backend, CheckResult, EvalRequest, EvalResult, Progress, check_results
from loop.fake.scenario import Scenario

EVOLVER = paths.OWN
FIXTURES = paths.contracts() / "fixtures"  # shared (phase 1's contract fixtures)
TRIAL_SILO = EVOLVER / "loop" / "tests" / "fixtures" / "trial-silo"  # one scripted team run (collect.SILO_FIXTURE)
FIXTURE_MODEL = ("scripted", "scripted")  # the (provider, model) of the fixture sessions' replies
MODELS = {"manager": "local/fake-team", "member": "local/fake-team"}  # one model for every agent of a team
THINKING = {"manager": "on", "member": "on"}
DURATION_SEC = 570.0
KERNEL_ENV = "DECORUM_FAKE_KERNEL_SHA256"
FINISHED = "fake-trial.json"  # in a trial folder: its results.json entry, written last
FAILED_RUNS = "fake-failed-runs"  # in an out folder: how many runs of the call ended with a failure knob applied


class FakeBackend(Backend):
    takes_lock = False  # faux and fake calls take no host lock (EA-28)

    def __init__(self, scenario: Scenario, run_dir: Path | None, *, memory: bool = False, kernel_sha256: str,
                 harness_commit: str = "", retry_infra: int = 1, concurrency_total: int = 5,
                 lock_path: str = "~/.decorum/evaluate.lock"):
        super().__init__(None if memory else run_dir, label=scenario.label, kernel_sha256=kernel_sha256,
                         harness_commit=harness_commit, retry_infra=retry_infra,
                         concurrency_total=concurrency_total, lock_path=lock_path,
                         evaluate_sh=paths.evaluate_sh())
        self.scenario = scenario
        self.memory = memory
        self.commands = FakeCommands(scenario, kernel_sha256)
        self.check_calls = self.commands.check_calls  # the fake gate records each call, `--workspace` included
        self._stored: dict[Path, dict] = {}  # memory mode: out -> results
        self._summaries: dict[Path, dict] = {}  # memory mode: out -> {(attempt, task): summary}
        self._runs: dict[Path, int] = {}  # memory mode: out -> runs started
        self._failures: dict[Path, int] = {}  # memory mode: out -> runs that ended failed
        self.calls: list[dict] = []  # every launched call: out, mode, rule_modes, attempts, command (for tests)
        self._calls = 0  # memory mode: calls fingerprinted
        self._fixture: dict | None = None
        self._pending: dict[str, list[dict]] = {}  # trial_dir -> activations still to write into its sessions

    # ------------------------------------------------------------------------------------------ a call
    def _launch(self, req: EvalRequest, on_progress: Progress | None) -> tuple[int | None, bool]:
        """One call: attempts 1 to `--attempts` in order (cli.md 5.4: attempt k of every task is one job), each
        trial written as it finishes; `--resume` keeps what an earlier run finished."""
        knobs = self.scenario.call(req.out)
        run = self._run_count(req.out)
        failing = self._failed_runs(req.out) < knobs.get("fail_runs", 1)
        version = read_json(req.version_dir / "manifest.json")["name"]
        version_sha = hashes.hash_version(req.version_dir)
        results = self._load(req.out) if req.resume else None
        if results is None or check_results(results) or results["version_sha256"] != version_sha:
            results = self._skeleton(req, version, version_sha)  # nothing usable to resume: start over
        if results["complete"]:
            return 0, False
        if self.memory:
            self._runs[req.out] = run + 1
        self.calls.append({"out": self._relative(req.out), "mode": req.mode, "rule_modes": dict(req.rule_modes),
                           "attempts": req.attempts, "concurrency": req.concurrency,
                           "max_cost_usd": req.max_cost_usd, "resume": req.resume, "command": self.command(req)})
        results["stopped"] = None
        if req.max_cost_usd <= 0 and not results["attempts"]:  # cli.md 5.4: launches no trial
            self._start_job(req.out, 1, run)
            results["stopped"] = "max_cost"
            self._store(req.out, results)
            return 3, False
        tasks = list(req.tasks) if req.tasks is not None else _dataset_tasks(req.dataset)
        vknobs = self.scenario.version(version, version_sha)
        exit_code = None
        ran = 0
        for k in range(1, req.attempts + 1):
            entry = next((e for e in results["attempts"] if e["attempt"] == k), None)
            if entry is not None and entry["complete"]:
                continue
            job = self._start_job(req.out, k, run)
            if entry is None:
                entry = {"attempt": k, "job": job, "started_at": utc_now(), "complete": False, "trials": []}
                results["attempts"].append(entry)
            self._collect_finished(req.out, entry, k)
            skipped = {t for t in tasks if self._code(knobs, t, k) == "-"}  # no trial at all (outcomes knob)
            missing = [t for t in tasks if t not in {trial["task"] for trial in entry["trials"]} | skipped]
            self._store(req.out, results)
            for task in missing:
                if failing and knobs.get("crash_after_trials") is not None and ran >= knobs["crash_after_trials"]:
                    exit_code = knobs.get("exit_code", 1)
                    if exit_code == 3:
                        results["stopped"] = knobs.get("stop", "max_cost")
                    break
                if results["summary"]["cost_usd"] >= req.max_cost_usd:
                    results["stopped"] = "max_cost"
                    break
                trial, summary = self._trial(req, knobs, self.scenario.task(vknobs, task), version, version_sha,
                                             task, job, k)
                self._write_trial(req.out, job, trial, summary, k)
                self.fault_point(f"trial-written:{self._relative(req.out)}:{len(entry['trials']) + 1}")
                entry["trials"].append(trial)
                ran += 1
                _summarise(results)
                self._store(req.out, results)
                if on_progress is not None:
                    on_progress(req, copy.deepcopy(results))
                self.fault_point(f"trial:{self._relative(req.out)}:{len(entry['trials'])}")
                time.sleep(float(knobs.get("trial_sec", 0)))
                if req.abort_after_invalid is not None and \
                        results["summary"]["invalid"] + results["summary"]["infra_errors"] > req.abort_after_invalid:
                    results["stopped"] = "too_many_invalid"
                    break
            entry["complete"] = {trial["task"] for trial in entry["trials"]} | skipped >= set(tasks)
            if results["stopped"] or exit_code is not None:
                break
        done = {e["attempt"] for e in results["attempts"] if e["complete"]}
        results["complete"] = results["stopped"] is None and exit_code is None and \
            done >= set(range(1, req.attempts + 1))
        _summarise(results)
        self._store(req.out, results)
        if failing and knobs.get("bad_results"):
            self._spoil(req.out, knobs["bad_results"])
            self._note_failed_run(req.out)
        if exit_code is not None:
            if failing and knobs.get("crash_after_trials") is not None and not knobs.get("bad_results"):
                self._note_failed_run(req.out)
            return exit_code, False
        return (3 if results["stopped"] else 0), False

    @staticmethod
    def _code(call: dict, task: str, attempt: int) -> str | None:
        """The `outcomes` knob of a call: task (or "*") -> one character per attempt, `1` pass, `0` fail, `E` rule
        error (a failed trial), `V` rule_invalid, `I` infra error (not scored), `-` no trial; the last character
        repeats. None when not scripted."""
        table = call.get("outcomes") or {}
        pattern = table.get(task, table.get("*"))
        if not pattern:
            return None
        return pattern[attempt - 1] if attempt <= len(pattern) else pattern[-1]

    def _trial(self, req: EvalRequest, call: dict, task_knobs: dict, version: str, version_sha: str, task: str,
               job: str, attempt: int = 1) -> tuple[dict, dict | None]:
        plan = plan_trial(self.scenario, self.retry_infra, call, task_knobs, version_sha, task, req.out.name, attempt)
        rule_error, infra, runs, reward, cost = plan.rule_error, plan.infra, plan.runs, plan.reward, plan.cost
        grade = "faux" if self.label == "faux" else "verifier"
        trial = {"task": task, "trial_dir": self._trial_dir(req.out, job, task), "reward": reward, "outcome": "passed",
                 "valid": True, "validity": "valid", "infra_reason": None, "infra_retries": runs - 1,
                 "rule_errors": 0, "end_reason": self._fixture_summary()["end_reason"],  # all_finalized
                 "cost_usd": cost, "duration_sec": DURATION_SEC,
                 "grade_source": grade}
        if infra:
            trial.update(reward=None, outcome="infra_error", valid=False, validity="infra_invalid",
                         infra_reason="no_summary", rule_errors=None, end_reason=None, duration_sec=None,
                         grade_source=None)
            return trial, None
        if rule_error:  # as in the prompt Evolver's fake: the knob gives a valid failed trial
            trial.update(reward=0)
        if plan.rule_invalid:  # a rule's check raised: the collector's rule_invalid (contracts/cli.md 5.7)
            trial.update(reward=0, valid=False, validity="rule_invalid", rule_errors=1)
        if trial["reward"] == 0:
            trial["outcome"] = "invalid" if plan.rule_invalid else "failed"
        summary = copy.deepcopy(self._fixture_summary())
        summary["version"] = {"name": version, "sha256": version_sha}
        summary.update(cost_usd=cost, mode="silo", rule_mode=_rule_mode(req)[0], rule_errors=trial["rule_errors"])
        summary["task"].update(id=task, task_type=task.rsplit("_s", 1)[0], attempt=attempt)
        summary["team"]["success"] = trial["reward"] == 1
        if trial["reward"] != 1:
            summary["team"].update(partial_score=0.0, agents_correct=0.0, failure_labels=["consensus_failure"])
        # The activations of a valid trial (none for the rule-error knob, as before). They are counts of the
        # summary alone (`behaviour.count` reads nothing else), so memory mode holds them too.
        for activation in [] if rule_error or plan.rule_invalid else plan.activations:
            activate_summary(summary, activation)
        return trial, summary

    # ------------------------------------------------------------------------------- files or memory
    def _skeleton(self, req: EvalRequest, version: str, version_sha: str) -> dict:
        dataset = json.loads(req.dataset.read_text(encoding="utf-8"))
        models = dict(self.scenario.call(req.out).get("models") or MODELS)  # the call knob `models` overrides
        if req.mode == "single":
            models["member"] = None  # cli.md 5.7: null only in --mode single
        results = {"schema_version": 1, "complete": False, "stopped": None, "unlocked": False, "version": version,
                   "version_sha256": version_sha, "kernel_sha256": self.kernel_sha256,
                   "dataset": f"{req.dataset.stem}@{dataset['hash']}",
                   "tasks_requested": list(req.tasks) if req.tasks is not None else None, "mode": req.mode,
                   "rule_mode": _rule_mode(req)[0], "rule_modes": _rule_mode(req)[1], "backend": self.label,
                   "concurrency": req.concurrency, "models": models, "thinking": dict(THINKING), "attempts": []}
        _summarise(results)
        return results

    def _run_count(self, out: Path) -> int:
        """Runs of a call started so far. On disk: from the job names, `attempt-<k>` in the first run and
        `attempt-<k>-resume-<r>` in run r (cli.md 5.4)."""
        if self.memory:
            return self._runs.get(out, 0)
        jobs = out / "jobs"
        names = [p.name for p in jobs.iterdir() if p.is_dir()] if jobs.is_dir() else []
        if not names:
            return 0
        return 1 + max(int(n.rsplit("-resume-", 1)[1]) if "-resume-" in n else 0 for n in names)

    def _failed_runs(self, out: Path) -> int:
        """Runs of a call that ENDED with a failure knob applied (`fail_runs` counts these, not starts): a run the
        host's kill cut short is continued by the next run and is no failed run of its own."""
        if self.memory:
            return self._failures.get(out, 0)
        path = out / FAILED_RUNS
        return int(path.read_text()) if path.exists() else 0

    def _note_failed_run(self, out: Path) -> None:
        if self.memory:
            self._failures[out] = self._failures.get(out, 0) + 1
        else:
            out.mkdir(parents=True, exist_ok=True)
            (out / FAILED_RUNS).write_text(str(self._failed_runs(out) + 1))

    def _start_job(self, out: Path, attempt: int = 1, run: int = 0) -> str:
        """The job of attempt `attempt` in run `run`: `attempt-<k>`, then `attempt-<k>-resume-<r>` (cli.md 5.4)."""
        job = f"attempt-{attempt}" if run == 0 else f"attempt-{attempt}-resume-{run}"
        if not self.memory:
            (out / "jobs" / job).mkdir(parents=True, exist_ok=True)
        return job

    def _load(self, out: Path) -> dict | None:
        if self.memory:
            return copy.deepcopy(self._stored.get(out))
        try:
            return read_json(out / "results.json")
        except (OSError, ValueError):
            return None

    def _store(self, out: Path, results: dict) -> None:
        if self.memory:
            self._stored[out] = copy.deepcopy(results)
        else:
            write_json_atomic(out / "results.json", results)

    def _trial_dir(self, out: Path, job: str, task: str) -> str:
        if self.memory:
            return f"memory:{out}/{task}"
        suffix = hashlib.sha256(f"{out}|{job}|{task}".encode()).hexdigest()[:7]
        return str(out / "jobs" / job / f"{task[:32]}__{suffix}" / "agent" / "decorum")

    def _collect_finished(self, out: Path, entry: dict, attempt: int = 1) -> None:
        """`cli.md` 5.4: a resume first takes every trial that finished in an earlier job but is not yet in
        `results.json` (a kill between a trial's end and the rewrite), so no finished trial runs again."""
        if self.memory:
            return
        for partial in (out / "jobs").glob("*/.*.tmp"):  # a trial folder cut short by the kill
            shutil.rmtree(partial)
        known = {trial["task"] for trial in entry["trials"]}
        for record in sorted((out / "jobs").glob(f"*/*/{FINISHED}")):
            job = record.parent.parent.name
            if job != f"attempt-{attempt}" and not job.startswith(f"attempt-{attempt}-resume-"):
                continue
            trial = read_json(record)
            if trial["task"] not in known:
                entry["trials"].append(trial)
                known.add(trial["task"])

    def _write_trial(self, out: Path, job: str, trial: dict, summary: dict | None, attempt: int = 1) -> None:
        """A trial folder laid out as `contracts/layouts.md` section 8, patched as `cli.md` section 6.1 says,
        built under a hidden name and renamed into place whole, with the trial's results entry beside it
        (`FINISHED`, a backend-specific file, layouts.md 8.3) for a later resume to find."""
        if self.memory:
            if summary is not None:
                self._summaries.setdefault(out, {})[(attempt, trial["task"])] = summary
            return
        final = Path(trial["trial_dir"]).parents[1]
        folder = final.with_name(f".{final.name}.tmp")
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(TRIAL_SILO, folder)
        decorum = folder / "agent" / "decorum"
        for session in decorum.glob("sessions/*/*.jsonl"):
            _real_models(session)
        result = read_json(folder / "result.json")
        result["task_name"] = trial["task"]
        result["agent_result"] = {"cost_usd": trial["cost_usd"]}
        result["verifier_result"] = None if trial["reward"] is None else {"rewards": {"reward": trial["reward"]}}
        write_json_atomic(folder / "result.json", result)
        config = read_json(folder / "config.json")
        config["task"]["path"] = f"/fake/tasks/{trial['task']}"
        write_json_atomic(folder / "config.json", config)
        if summary is None:
            (decorum / "summary.json").unlink()
            (folder / "verifier" / "reward.json").unlink()
        else:
            write_json_atomic(decorum / "summary.json", summary)
            reward = read_json(folder / "verifier" / "reward.json")
            reward["reward"] = trial["reward"]
            write_json_atomic(folder / "verifier" / "reward.json", reward)
        write_json_atomic(folder / FINISHED, trial)
        os.replace(folder, final)

    def _spoil(self, out: Path, how: str) -> None:
        """The `bad_results` knob (EA-17): a results.json that is missing, breaks the schema or names another
        version."""
        results = self._load(out)
        if how == "missing":
            results = None
        elif how == "invalid_schema":
            results = {"schema_version": 1, "complete": True}
        elif how == "wrong_hash":
            results["version_sha256"] = "0" * 64
        elif how == "unlocked":
            results["unlocked"] = True
        else:
            raise ValueError(f"unknown bad_results {how!r}")
        if results is not None:
            self._store(out, results)
        elif self.memory:
            del self._stored[out]
        else:
            (out / "results.json").unlink()

    def _fixture_summary(self) -> dict:
        """The Silo fixture's `summary.json` with the models and setting `results.json` names."""
        if self._fixture is None:
            summary = read_json(TRIAL_SILO / "agent" / "decorum" / "summary.json")
            summary["models"] = {"authority": MODELS["manager"], "worker": MODELS["member"],
                                 "authority_thinking": THINKING["manager"], "worker_thinking": THINKING["member"]}
            self._fixture = summary
        return self._fixture

    def _relative(self, out: Path) -> str:
        if self.run_dir is not None and out.is_relative_to(self.run_dir):
            return str(out.relative_to(self.run_dir))
        return str(out)

    # ----------------------------------------------------------------------------- Backend overrides
    def _evaluate(self, req: EvalRequest, on_progress: Progress | None) -> EvalResult:
        if not self.memory:
            return super()._evaluate(req, on_progress)
        started = utc_now()
        exit_code, timed_out = self._launch(req, on_progress)
        results = copy.deepcopy(self._stored.get(req.out))
        problem = None
        if results is None:
            problem = "missing"
        elif check_results(results):
            results, problem = None, "invalid_schema"
        elif results["version_sha256"] != req.version_sha256 or results["kernel_sha256"] != self.kernel_sha256:
            problem = "wrong_hash"
        return EvalResult(req, exit_code, timed_out, results, problem, started, utc_now(),
                          summaries=dict(self._summaries.get(req.out, {})))

    def models_returned(self, result: EvalResult) -> set[str]:
        """The `models_returned` knob for this call's index (counted over the run's fingerprint lines), else the
        model ids of the fixture sessions."""
        if self.memory:
            self._calls += 1
            index = self._calls
        else:
            path = self.run_dir / "host" / "fingerprints.jsonl"
            index = (len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0) + 1
        scripted = self.scenario.models_for_call(index)
        if scripted is not None:
            return set(scripted)
        return set(MODELS.values()) if self.memory else super().models_returned(result)

    def dry_run(self, req: EvalRequest) -> int:
        return int(self.scenario.command("dry_run").get("exit", 0))

    def check(self, version_dir: Path, out_dir: Path, env: dict, workspace: bool = False) -> CheckResult:
        return self.commands.check(version_dir, out_dir, env, workspace)

    def new_version(self, parent: str, name: str, dest: Path, cwd: Path) -> int:
        return self.commands.new_version(parent, name, dest, cwd)

    def fault_point(self, name: str) -> None:
        if name == self.scenario.kill_host_at:
            os.kill(os.getpid(), signal.SIGKILL)


class FakeCommands:
    """The stage 0 gate (in this arm the host's check of a Silo version, G0.6; phase 1's `check.sh` contract for
    its records) and `new_version.sh` (`cli.md` sections 2 and 3): the scenario's `check` and `new_version` knobs. Only `FakeBackend` (`backend: fake`) uses them; every real backend runs phase 1's
    scripts (`loop.backend.ScriptCommands`, 06 WE7.1). With no scenario every gate passes and every child is made."""

    def __init__(self, scenario: Scenario | None, kernel_sha256: str):
        self.scenario = scenario or Scenario()
        self.kernel_sha256 = kernel_sha256
        self.check_calls: list[dict] = []

    def check(self, version_dir: Path, out_dir: Path, env: dict, workspace: bool = False) -> CheckResult:
        """The fake gate: `check: {exit, findings}` of the scenario, written as `check-result.json` records."""
        knobs = self.scenario.command("check")
        exit_code = int(knobs.get("exit", 0))
        self.check_calls.append({"version_dir": str(version_dir), "workspace": workspace})
        if exit_code == 1:
            records = [{"step": f.get("step", "static_checks"), "status": "fail", "code": None,
                        "message": f.get("message", "fake gate finding"), "file": f.get("file"),
                        "line": f.get("line"), "key": f.get("key"), "seconds": 0}
                       for f in knobs.get("findings") or [{}]]
        else:
            records = [{"step": "fake_gate", "status": "pass", "code": None, "message": "fake gate",
                        "file": None, "line": None, "key": None, "seconds": 0}]
        if exit_code != 2:
            write_json_atomic(out_dir / "check-result.json", records)
        if knobs.get("timed_out"):  # the gate ran past stage0.gate_timeout_sec (G0.6)
            return CheckResult(None, True, [])
        return CheckResult(exit_code, False, records if exit_code != 2 else [])

    def new_version(self, parent: str, name: str, dest: Path, cwd: Path) -> int:
        """`new_version.sh` behind its contract (`cli.md` section 2): copy the parent (regular files and folders,
        default modes), set the manifest fields, rename into place; exit 2 leaves nothing behind."""
        exit_code = int(self.scenario.command("new_version").get("exit", 0))
        if exit_code != 0:
            return exit_code
        parent_dir = Path(parent) if "/" in parent else dest / parent
        if not parent_dir.is_dir() or (dest / name).exists():
            return 2
        tmp = dest / f".{name}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(parent_dir, tmp, copy_function=shutil.copyfile)  # the child is writable, whatever the parent
        for folder, _, _ in os.walk(tmp):
            os.chmod(folder, 0o755)
        manifest = read_json(tmp / "manifest.json")
        manifest.update(name=name, parent=read_json(parent_dir / "manifest.json")["name"],
                        parent_sha256=hashes.hash_version(parent_dir), changes=[], scores=[], created_at=utc_now(),
                        kernel_sha256=self.kernel_sha256)
        write_json_atomic(tmp / "manifest.json", manifest)
        os.replace(tmp, dest / name)
        return 0


@dataclass
class TrialPlan:
    """What the scenario makes of one trial (02 section 6.5): shared by `FakeBackend` and the rewards-file builder
    `loop/fake/rewards.py`, so a faux call with the built rewards file behaves as the fake call (06 WE6.6)."""

    n: int                  # the call number of the out folder `<stage>-<n>`
    code: str | None        # the call's `outcomes` character, if scripted
    rule_error: bool        # the rule-error knob: a valid failed trial (as in the prompt Evolver's fake)
    infra_times: int        # runs of the trial that are infra_invalid before a valid one
    runs: int               # runs made: 1 for a rule error, else min(infra_times, retry_infra) + 1
    infra: bool             # still infra_invalid after its runs
    reward: int
    cost: float | None      # summed over the runs; None for a `zero_cost_on` trial
    per_run_cost: float
    activations: list = field(default_factory=list)
    rule_invalid: bool = False  # the rule-invalid knob: rule_errors 1, `rule_invalid` (a fail, never re-run)


def plan_trial(scenario: Scenario, retry_infra: int, call: dict, task_knobs: dict, version_sha: str, task: str,
               out_name: str, attempt: int = 1) -> TrialPlan:
    """One trial of call `out_name` (`<stage>-<n>`) for `task`, attempt `attempt`, as the scenario's knobs say."""
    n = call_number(out_name)
    code = FakeBackend._code(call, task, attempt)
    rule_error = [task, attempt] in (call.get("rule_error_on") or []) or code == "E"
    rule_invalid = [task, attempt] in (call.get("rule_invalid_on") or []) or code == "V"
    infra_times = next((times for t, a, times in call.get("infra_error_on") or [] if (t, a) == (task, attempt)), 0)
    if code == "I":
        infra_times = retry_infra + 1
    never_rerun = rule_error or rule_invalid  # a rule error is never re-run
    runs = 1 if never_rerun else min(infra_times, retry_infra) + 1
    infra = not never_rerun and infra_times >= runs
    rewards = task_knobs.get("rewards") or []
    if rule_invalid:
        reward = 0
    elif code in ("0", "1"):
        reward = int(code)
    elif n <= len(rewards):
        reward = int(rewards[n - 1])
    else:
        draw = random.Random(f"{scenario.seed}|{version_sha}|{task}|{out_name}|{attempt}").random()
        reward = int(draw < float(task_knobs.get("p_pass", 1.0)))
    per_run = float(task_knobs.get("cost_usd", scenario.cost_usd))
    cost = None if [task, attempt] in (call.get("zero_cost_on") or []) else round(per_run * runs, 4)
    return TrialPlan(n=n, code=code, rule_error=rule_error, infra_times=infra_times, runs=runs, infra=infra,
                     reward=reward, cost=cost, per_run_cost=per_run,
                     activations=_activations(task_knobs.get("activation"), call, task, n, attempt),
                     rule_invalid=rule_invalid)


def _rule_mode(req: EvalRequest) -> tuple[str, dict]:
    """`rule_mode` and the `rule_modes` map of `results.json` and `summary.json` for the call's `--rule-mode`
    entries (cli.md 5.2): `enforce` and {}; `describe_only` with every rule key of the version; `per_rule` with
    exactly the given keys."""
    modes = dict(req.rule_modes)
    if modes.get("all", "enforce") == "enforce" and all(v == "enforce" for v in modes.values()):
        return "enforce", {}
    if modes.get("all") == "describe_only":
        return "describe_only", {k: "describe_only" for k in _rule_names(req.version_dir)}
    return "per_rule", {k: v for k, v in modes.items() if k != "all"}


def _rule_names(version_dir: Path) -> list[str]:
    """The rule names of a version's rulebook.py (its top-level functions), read without running the file."""
    import ast

    try:
        tree = ast.parse((Path(version_dir) / paths.RULEBOOK).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return []
    return sorted(node.name for node in tree.body if isinstance(node, ast.FunctionDef))


def _dataset_tasks(dataset: Path) -> list[str]:
    return json.loads(dataset.read_text(encoding="utf-8"))["tasks"]


def _activations(task_knob: dict | list | None, call: dict, task: str, n: int, attempt: int = 1) -> list[dict]:
    """The behaviour activations of one trial (02 section 6.5: per version, task and attempt; their form is
    `activate_summary`'s). A version or task `activation` is one activation for every trial, or a list with one
    entry (or null) per call `<stage>-<n>`; a call's `activation_on: [[task, attempt index, activation]]` is applied
    after it."""
    if isinstance(task_knob, list):
        task_knob = task_knob[n - 1] if n <= len(task_knob) else None
    found = [task_knob] if task_knob else []
    return found + [a for t, i, a in call.get("activation_on") or [] if (t, i) == (task, attempt)]


def _signature(activation: dict) -> dict:
    """The behaviour signature an activation names: the activation without its `count`."""
    return {k: v for k, v in activation.items() if k != "count"}


def _check_activation(activation: dict) -> None:
    n = activation.get("count") if isinstance(activation, dict) else None
    problems = behaviour.problems({**_signature(activation), "min_count": 1}) if isinstance(activation, dict) else ["?"]
    if problems or not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise ValueError("an activation is a behaviour signature with a count, {metric: rule_blocks, rule?, count}, "
                         "{metric: wiring_blocks|messages, from?, to?, count} or {metric: actions, action, count}, "
                         f"count >= 0; not {activation!r}" + (f" ({'; '.join(problems)})" if problems else ""))


def activate_summary(summary: dict, activation: dict) -> None:
    """One behaviour activation (02 section 6.5), with SET semantics like the rules fake's override: afterwards the
    trial's `behaviour.count` of the activation's signature is `count` (`behaviour.set_count`)."""
    _check_activation(activation)
    behaviour.set_count(summary, _signature(activation), activation["count"])


def activate_sessions(decorum: Path, summary: dict, activation: dict) -> None:
    """Nothing to do: a Silo behaviour signature is counted from `summary.json` alone. Kept for callers."""


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_lines(path: Path, entries: list[dict]) -> None:
    path.write_text("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in entries), encoding="utf-8")


def _real_models(path: Path) -> None:
    """Give a copied fixture session the model id `results.json` names (`scripted/scripted` -> MODELS["manager"]),
    so the fingerprint's returned models agree with the requested ones (EA-46)."""
    provider, model = MODELS["manager"].split("/", 1)
    entries = _lines(path)
    for entry in entries:
        msg = entry.get("message") if entry.get("type") == "message" else None
        if isinstance(msg, dict) and msg.get("role") == "assistant" and (msg.get("provider"), msg.get("model")) == FIXTURE_MODEL:
            msg["provider"], msg["model"] = provider, model
        if entry.get("type") == "session" and (entry.get("provider"), entry.get("model")) == FIXTURE_MODEL:
            entry["provider"], entry["model"] = provider, model
    _write_lines(path, entries)


def _summarise(results: dict) -> None:
    """The `summary` block of `results.json` (cli.md 5.7)."""
    rates, by_task = [], {}
    trials = [t for entry in results["attempts"] for t in entry["trials"]]
    for entry in results["attempts"]:
        scored = [t for t in entry["trials"] if t["outcome"] != "infra_error"]
        passed = sum(t["outcome"] == "passed" for t in scored)
        rates.append(passed / len(scored) if scored else None)
        for t in entry["trials"]:
            by_task.setdefault(t["task"], set()).add(t["outcome"])
    flagged = [entry["attempt"] for entry in results["attempts"]
               if results["tasks_requested"] is None and entry["trials"]
               and sum(t["outcome"] == "infra_error" for t in entry["trials"]) > 0.1 * len(entry["trials"])]
    known = [r for r in rates if r is not None]
    results["summary"] = {
        "pass_rate_per_attempt": rates, "mean": sum(known) / len(known) if known else None,
        "tasks_that_flipped": sum("passed" in o and bool(o & {"failed", "invalid"}) for o in by_task.values()),
        "invalid": sum(t["outcome"] == "invalid" for t in trials),
        "infra_errors": sum(t["outcome"] == "infra_error" for t in trials),
        "cost_usd": round(sum(t["cost_usd"] or 0.0 for t in trials), 4), "infra_flagged_attempts": flagged}


def main(argv: list[str] | None = None) -> int:
    """Subprocess mode: the `evaluate.sh` command line (02 section 6.3) run by the fake backend."""
    parser = argparse.ArgumentParser(prog="fake evaluate.sh")
    parser.add_argument("version")
    parser.add_argument("dataset")
    parser.add_argument("--attempts", type=int, default=1)
    parser.add_argument("--tasks")
    parser.add_argument("--mode", default="forum")
    parser.add_argument("--backend", default="faux")
    parser.add_argument("--rule-mode", action="append", default=[])
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--max-cost-usd", type=float, default=float("inf"))
    parser.add_argument("--abort-after-invalid", type=int)
    parser.add_argument("--retry-infra", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--out", required=True)
    parser.add_argument("--no-manifest-write", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    scenario = Scenario.from_env()
    out = Path(args.out).resolve()
    tasks = tuple(args.tasks.split(",")) if args.tasks else None
    if args.dry_run:
        print(f"launch: faux attempt=1 tasks={','.join(tasks or _dataset_tasks(Path(args.dataset)))}")
        return int(scenario.command("dry_run").get("exit", 0))
    backend = FakeBackend(scenario, None, kernel_sha256=os.environ[KERNEL_ENV], retry_infra=args.retry_infra)
    knobs = scenario.call(out)
    if knobs.get("hang_sec") and backend._run_count(out) < knobs.get("fail_runs", 1):
        out.mkdir(parents=True, exist_ok=True)
        child = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(3600)"
        subprocess.Popen([sys.executable, "-c", child, str(out / "hang-child.pid")])  # a child in our group
        time.sleep(float(knobs["hang_sec"]))
    out.mkdir(parents=True, exist_ok=True)
    exit_code, _ = backend._launch(cli_request(args, out, tasks), None)
    return exit_code


def cli_request(args: argparse.Namespace, out: Path, tasks: tuple[str, ...] | None) -> EvalRequest:
    """The call a command line stands for. The out folder `host/<candidate>/eval/<bucket>-<n>` (02 section 2.2)
    names its bucket and candidate."""
    return EvalRequest(version_dir=Path(args.version).resolve(), dataset=Path(args.dataset).resolve(), out=out,
                       bucket=out.name.rsplit("-", 1)[0], candidate=out.parent.parent.name,
                       concurrency=args.concurrency, max_cost_usd=args.max_cost_usd,
                       version_sha256=hashes.hash_version(Path(args.version)), tasks=tasks,
                       abort_after_invalid=args.abort_after_invalid, attempts=args.attempts, resume=args.resume,
                       mode=args.mode,
                       rule_modes=tuple(tuple(e.split("=", 1)) for e in args.rule_mode) or (("all", "enforce"),))


if __name__ == "__main__":
    sys.exit(main())
