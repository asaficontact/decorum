"""Shared set-up of the E9 tests (07 section 3, E9): a run whose rounds have stopped, built on the E1 fakes, and
`E9Backend`, a test backend for the VALIDATION and TEST calls.

`loop/fake/backend.py` runs one attempt per task (it raises on `--attempts N` > 1, the form of every call of the
noise run and the rounds) and records neither the mode nor the rule modes. VALIDATION and TEST calls use
`--attempts 2` or `3` and per-arm rule modes (05 XP-17, XP-22), so these tests drive `finalists.py` through this
minimal backend instead; it lives here, not in `fake/` (see the E9 report).

Outcomes are a table keyed by the call's out folder name (the finalist id under `finalists/validation/`, the arm
name under `finalists/test/`), then by task (or "*" for every other task): a string with one character per
attempt, `1` pass, `0` fail, `E` rule error (scored fail), `I` infra error (not scored), `-` no trial at all.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from e1_support import TASKS, Env, config, ready, scenario
from loop import evolve, hashes
from loop.archive import Archive, read_json, write_json_atomic
from loop.backend import Backend, EvalRequest, EvalResult

MODELS = {"manager": "moonshotai/kimi-k3", "member": "moonshotai/kimi-k2.7-code"}
THINKING = {"manager": "max", "member": "high"}
VALIDITY = {"1": ("passed", "valid", 1), "0": ("failed", "valid", 0), "E": ("invalid", "rule_invalid", 0),
            "I": ("infra_error", "infra_invalid", None)}


class E9Backend(Backend):
    """VALIDATION and TEST calls in process. Records each call's command line (as the host builds it) in launch
    order. Knobs: `outcomes` (see the module docstring), `cost_usd` per trial, `crash_once` (out names whose first
    run exits 1 with `complete: false`), `unlocked` (out names whose results carry `unlocked: true`), `summary`
    (a function (out name, task, attempt) -> summary.json content, or None)."""

    takes_lock = False

    def __init__(self, run_dir: Path, *, kernel_sha256: str, harness_commit: str, outcomes: dict | None = None,
                 cost_usd: float = 0.0, crash_once: tuple = (), unlocked: tuple = (), summary=None,
                 concurrency_total: int = 5, models: dict | None = None, models_for: dict | None = None):
        super().__init__(run_dir, label="faux", kernel_sha256=kernel_sha256, harness_commit=harness_commit,
                         retry_infra=1, concurrency_total=concurrency_total, lock_path="/nonexistent/lock",
                         evaluate_sh=Path("decorum/evolver/evaluate.sh"))
        self.outcomes = outcomes or {}
        self.cost_usd = cost_usd
        self.crash_once = set(crash_once)
        self.unlocked = set(unlocked)
        self.summary = summary
        self.models = models or MODELS
        self.models_for = models_for or {}  # out name -> models written to that call's results.json
        self.commands: list[list[str]] = []
        self.requests: list[EvalRequest] = []
        self._runs: dict[str, int] = {}

    def code(self, out_name: str, task: str, attempt: int) -> str:
        table = self.outcomes.get(out_name, {})
        pattern = table.get(task, table.get("*", "1" * 9))
        return pattern[attempt - 1] if attempt <= len(pattern) else pattern[-1]

    def _launch(self, req: EvalRequest, on_progress) -> tuple[int | None, bool]:
        self.commands.append(self.command(req))
        self.requests.append(req)
        name = req.out.name
        runs = self._runs.get(name, 0)
        self._runs[name] = runs + 1
        dataset = json.loads(req.dataset.read_text())
        rule_modes = dict(getattr(req, "rule_modes", (("all", "enforce"),)))
        mode = getattr(req, "mode", "forum")
        if rule_modes == {"all": "enforce"}:
            rule_mode, modes_map = "enforce", {}
        elif rule_modes.get("all") == "describe_only":
            keys = sorted(p.name[:-3] for p in (req.version_dir / "rules").glob("*.ts")
                          if not p.name.endswith(".test.ts"))
            rule_mode, modes_map = "describe_only", {k: "describe_only" for k in keys}
        else:
            rule_mode, modes_map = "per_rule", dict(rule_modes)
        models = dict(self.models_for.get(name, self.models))
        if mode != "forum":
            models = {"manager": models["manager"], "member": None}
        results = {"schema_version": 1, "complete": False, "stopped": None, "unlocked": name in self.unlocked,
                   "version": read_json(req.version_dir / "manifest.json")["name"],
                   "version_sha256": hashes.hash_version(req.version_dir), "kernel_sha256": self.kernel_sha256,
                   "dataset": f"{req.dataset.stem}@{dataset['hash']}", "tasks_requested": None, "mode": mode,
                   "rule_mode": rule_mode, "rule_modes": modes_map, "backend": self.label,
                   "concurrency": req.concurrency, "models": models, "thinking": dict(THINKING), "attempts": [],
                   "summary": {}}
        crash = name in self.crash_once and runs == 0
        spent = 0.0
        exit_code = 0
        for attempt in range(1, req.attempts + 1):
            entry = {"attempt": attempt, "job": f"attempt-{attempt}", "started_at": "2026-12-20T10:00:00Z",
                     "complete": True, "trials": []}
            results["attempts"].append(entry)
            for task in dataset["tasks"]:
                code = self.code(name, task, attempt)
                if code == "-":
                    continue
                if spent >= req.max_cost_usd and self.cost_usd > 0:
                    results["stopped"] = "max_cost"
                    exit_code = 3
                    break
                outcome, validity, reward = VALIDITY[code]
                suffix = hashlib.sha256(f"{req.out}|{attempt}|{task}".encode()).hexdigest()[:7]
                trial_dir = req.out / "jobs" / f"attempt-{attempt}" / f"{task[:24]}__{suffix}" / "agent" / "decorum"
                trial_dir.mkdir(parents=True, exist_ok=True)
                if self.summary is not None and code != "I":
                    content = self.summary(name, task, attempt)
                    if content is not None:
                        write_json_atomic(trial_dir / "summary.json", content)
                entry["trials"].append({
                    "task": task, "trial_dir": str(trial_dir), "reward": reward, "outcome": outcome,
                    "valid": validity == "valid", "validity": validity,
                    "infra_reason": "no_summary" if code == "I" else None, "infra_retries": 1 if code == "I" else 0,
                    "rule_errors": None if code == "I" else int(code == "E"),
                    "end_reason": None if code == "I" else "manager_done", "cost_usd": self.cost_usd,
                    "duration_sec": None if code == "I" else 570.0, "grade_source": None if code == "I" else "faux"})
                spent += self.cost_usd
                if crash and attempt == 1 and len(entry["trials"]) == 3:
                    break
            if exit_code or (crash and attempt == 1):
                entry["complete"] = False
                break
        results["summary"] = {"pass_rate_per_attempt": [], "mean": None, "tasks_that_flipped": 0, "invalid": 0,
                              "infra_errors": 0, "cost_usd": round(spent, 4), "infra_flagged_attempts": []}
        if crash:
            exit_code = 1
        results["complete"] = exit_code == 0
        req.out.mkdir(parents=True, exist_ok=True)
        write_json_atomic(req.out / "results.json", results)
        if on_progress is not None and exit_code == 0:
            on_progress(req, json.loads(json.dumps(results)))
        return exit_code, False

    def models_returned(self, result: EvalResult) -> set[str]:
        return set(self.models.values()) - {None}

    def dry_run(self, req: EvalRequest) -> int:
        return 0


# ------------------------------------------------------------------------------------------- the stopped run

RULE = "export default rule;\n// {tag}\n"


def write_attempts(archive: Archive, cid: str, stage: str, results: dict[str, str], *,
                   for_candidate: str | None = None) -> None:
    """Attempt folders of `cid` (02 section 5.6): task -> one character per attempt (`1`, `0`, `E`, `I`)."""
    meta = archive.get(cid)
    kernel = archive.state()["kernel_sha256"]
    for task, pattern in results.items():
        task_dir = archive.candidates_dir / cid / "tasks" / task
        for code in pattern:
            n = len(list(task_dir.glob("attempt-*"))) + 1 if task_dir.exists() else 1
            _, validity, _ = VALIDITY[code]
            record = {"schema_version": 1, "candidate": cid, "task": task, "attempt": n, "stage": stage,
                      "for_candidate": for_candidate, "sentinel_kind": None,
                      "pass": None if code == "I" else code == "1", "valid": validity == "valid",
                      "validity": validity, "scored": code != "I", "rule_errors": int(code == "E"),
                      "end_reason": "manager_done", "infra_reason": None, "infra_retries": 0, "cost_usd": 0.0,
                      "cost_source": "results", "duration_sec": 570.0, "version_sha256": meta["version_sha256"],
                      "kernel_sha256": kernel,
                      "source": {"out": f"host/{cid}/eval/{stage}-{n}", "attempt_index": 1, "task": task,
                                 "job": "attempt-1"}}
            write_json_atomic(task_dir / f"attempt-{n}" / "attempt.json", record)


def add_candidate(env: Env, cid: str, *, parent: str = "c000", status: str = "flagged", outcome: str | None = None,
                  fresh: dict[str, str] | None = None, full: dict[str, str] | None = None,
                  files: dict[str, str | None] | None = None, fresh_state: str = "done") -> None:
    """A candidate in the archive: its version folder (the parent's with `files` written, or deleted when None),
    `meta.json`, and its stage 2 (`full`) and fresh attempts."""
    archive = Archive(env.run_dir)
    dest = archive.version_dir(cid)
    shutil.copytree(archive.version_dir(parent), dest)
    name = f"v{int(cid[1:]):03d}-r1"
    manifest = read_json(dest / "manifest.json")
    manifest.update(name=name, parent=archive.get(parent)["version_name"])
    write_json_atomic(dest / "manifest.json", manifest)
    for rel, text in (files or {}).items():
        path = dest / rel
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    outcome = outcome or ("flagged" if status == "flagged" else "rejected:below_parent_mean")
    archive.create(evolve._new_meta(cid, version_name=name, version_sha256=hashes.hash_version(dest), parent=parent,
                                    parent_version_name=archive.get(parent)["version_name"],
                                    parent_sha256=archive.get(parent)["version_sha256"], round=int(cid[1:]),
                                    stage="done", status=status, outcome=outcome,
                                    fresh={"state": fresh_state if status == "flagged" else "none", "tries": 1}))
    if full:
        write_attempts(archive, cid, "full", full)
    if fresh:
        write_attempts(archive, cid, "fresh", fresh)


def stop_rounds(env: Env, reason: str = "max_full_passes") -> None:
    archive = Archive(env.run_dir)
    flagged = sorted(m["id"] for m in archive.all() if m["status"] == "flagged")
    archive.update_state(phase="rounds", stop={"reason": reason, "at": "2026-12-20T09:00:00Z"}, flagged=flagged,
                         current=None, round=len(archive.all()) - 1,
                         next_candidate=len(archive.all()))


def add_c_hand(env: Env, name: str = "c-hand") -> Path:
    """A comparison rulebook in the tree: `v000-base` with one rulebook value changed (Q-M6-9)."""
    dest = env.tree / "decorum" / "versions" / name
    shutil.copytree(env.tree / "decorum" / "versions" / "v000-base", dest)
    manifest = read_json(dest / "manifest.json")
    manifest["name"] = name
    write_json_atomic(dest / "manifest.json", manifest)
    with open(dest / "rulebook.yaml", "a") as f:
        f.write(f"# {name}: hand-written comparison rulebook\n")
    return dest


def pattern(n: int, passes: int, length: int = 20) -> dict[str, str]:
    """`length` tasks with `passes` of them passing in every attempt of an `n`-attempt pass (the first ones)."""
    return {t: ("1" if i < passes else "0") * n for i, t in enumerate(TASKS[:length])}


def stopped_run(root: Path, monkeypatch, *, cfg_overrides: dict | None = None, base_never: int = 4) -> Env:
    """A run after init, a 2-pass noise run (the base passes all but `base_never` tasks: score 20 - base_never)
    and rounds that stopped; `c-hand` exists in the tree. Candidates are added by the test."""
    never = TASKS[:base_never]
    scen = scenario(versions={"v000-base": {"tasks": {t: {"rewards": [0, 0, 0, 0, 0]} for t in never}}})
    env = ready(root, monkeypatch, cfg=config(root, **(cfg_overrides or {})), scen=scen)
    add_c_hand(env)
    return env


def backend_for(env: Env, **kw) -> E9Backend:
    st = env.state()
    return E9Backend(env.run_dir, kernel_sha256=st["kernel_sha256"], harness_commit=st["harness_commit"], **kw)


class Args:
    def __init__(self, run: Path):
        self.run = str(run)
