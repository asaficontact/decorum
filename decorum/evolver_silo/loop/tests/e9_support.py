"""Shared set-up of the E9 tests (07 section 3, E9): a run whose rounds have stopped, built on the E1 fakes, and
`backend_for`, the one fake backend (`loop/fake/backend.py`) scripted for the VALIDATION and TEST calls.

Outcomes are given per call by its out folder name (the finalist id under `finalists/validation/`, the arm name
under `finalists/test/`), then by task (or "*"): one character per attempt, `1` pass, `0` fail, `E` rule error
(the fake never gives a rule_invalid trial: its knob gives a valid failed one), `I` infra error (not scored), `-` no trial (the fake's `outcomes` call knob). Every other call
passes every task.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from e1_support import BASE_VERSION, TASKS, Env, config, ready, scenario
from loop import evolve, hashes
from loop.archive import Archive, read_json, write_json_atomic
from loop.fake.backend import FakeBackend
from loop.fake.scenario import Scenario

VALIDITY = {"1": ("passed", "valid", 1), "0": ("failed", "valid", 0), "E": ("failed", "valid", 0),
            "I": ("infra_error", "infra_invalid", None)}
ARMS = ("winner", "base", "winner-describe", "base-describe", "c-hand", "c-star", "c-open", "single")


def _out_key(name: str) -> str:
    return f"finalists/test/{name}" if name in ARMS else f"finalists/validation/{name}"


def backend_for(env: Env, *, outcomes: dict | None = None, cost_usd: float = 0.0, crash_once: tuple = (),
                unlocked: tuple = (), models_for: dict | None = None, activation_on: dict | None = None,
                models_returned: list | None = None, concurrency_total: int = 5) -> FakeBackend:
    """The fake backend of the run, scripted per call: `outcomes` (see the module docstring), `crash_once` (calls
    whose first run stops after 3 trials with exit 1), `unlocked` (calls whose results carry `unlocked: true`),
    `models_for` (the `models` of a call's results.json), `activation_on` (call -> activation written into every
    trial's summary.json), `models_returned` (the fake's knob: model ids of the fingerprint of call index n)."""
    names = set(outcomes or {}) | set(crash_once) | set(unlocked) | set(models_for or {}) | set(activation_on or {})
    names |= set(ARMS) | {f"c{i:03d}" for i in range(10)}
    calls = {}
    for name in sorted(names):
        knobs: dict = {"outcomes": (outcomes or {}).get(name) or {"*": "1"}}
        if name in crash_once:
            knobs.update(crash_after_trials=3, exit_code=1, fail_runs=1)
        if name in unlocked:
            knobs["bad_results"] = "unlocked"
        if name in (models_for or {}):
            knobs["models"] = models_for[name]
        if name in (activation_on or {}):
            knobs["activation_on"] = [[t, a, activation_on[name]] for t in TASKS for a in range(1, 10)]
        calls[_out_key(name)] = knobs
    data = {"seed": 7, "label": "faux", "cost_usd": cost_usd, "calls": calls}
    if models_returned:
        data["models_returned"] = models_returned
    st = env.state()
    return FakeBackend(Scenario(data), env.run_dir, kernel_sha256=st["kernel_sha256"],
                       harness_commit=st["harness_commit"], retry_infra=1, concurrency_total=concurrency_total,
                       lock_path=str(env.root / "host-lock" / "evaluate.lock"))


def started(env: Env, prefix: str) -> list[str]:
    """The calls under `finalists/<prefix>/` in the order the host started them (its `call` log lines)."""
    return [Path(e["out"]).name for e in env.log() if e["event"] == "call" and (e["out"] or "").startswith(
        f"finalists/{prefix}/")]


def lines(backend: FakeBackend, prefix: str) -> dict[str, list[str]]:
    """Out name -> the command line of the last call under `finalists/<prefix>/`."""
    return {Path(c["out"]).name: c["command"] for c in backend.calls if c["out"].startswith(f"finalists/{prefix}/")}


# ------------------------------------------------------------------------------------------- the stopped run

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
                      "validity": validity, "scored": code != "I", "rule_errors": 0,
                      "end_reason": "all_finalized", "infra_reason": None, "infra_retries": 0, "cost_usd": 0.0,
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
    """A hand-written comparison version in the tree, under `decorum/versions/` (Q-M6-9): the run's base with one
    comment added to `rulebook.py`. No arm of this surface evaluates it (test.optional_arms is empty); it is there so
    that a version the run did not make lies in the tree, as in the other arms' trees."""
    dest = env.tree / "decorum" / "versions" / name
    dest.parent.mkdir(exist_ok=True)
    shutil.copytree(env.tree / "decorum" / "evolver_silo" / "versions" / BASE_VERSION, dest)
    manifest = read_json(dest / "manifest.json")
    manifest["name"] = name
    write_json_atomic(dest / "manifest.json", manifest)
    with open(dest / "rulebook.py", "a") as f:
        f.write(f"# {name}: hand-written comparison rulebook\n")
    return dest


def pattern(n: int, passes: int, length: int = 20) -> dict[str, str]:
    """`length` tasks with `passes` of them passing in every attempt of an `n`-attempt pass (the first ones)."""
    return {t: ("1" if i < passes else "0") * n for i, t in enumerate(TASKS[:length])}


def stopped_run(root: Path, monkeypatch, *, cfg_overrides: dict | None = None, base_never: int = 4) -> Env:
    """A run after init, a 2-pass noise run (the base passes all but `base_never` tasks: score 20 - base_never)
    and rounds that stopped; `c-hand` exists in the tree. Candidates are added by the test."""
    never = TASKS[:base_never]
    scen = scenario(versions={BASE_VERSION: {"tasks": {t: {"rewards": [0, 0, 0, 0, 0]} for t in never}}})
    env = ready(root, monkeypatch, cfg=config(root, **(cfg_overrides or {})), scen=scen)
    add_c_hand(env)
    return env


class Args:
    def __init__(self, run: Path):
        self.run = str(run)
