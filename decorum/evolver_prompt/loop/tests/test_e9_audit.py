"""The audit's model-change and git checks (06 WE8.4, 07 Q-E8-4; 02 EA-33 to EA-35, EA-46).

- Returned model ids are judged by the run's one rule, `backend.models_changed`: a call whose member never spoke
  (a subset of the baseline and of what it requested) is no change; an id outside them is, and needs a hold.
- Nothing is committed on `evolver/main` during the run except promotions, and each promotion is one commit that
  exists. A tree without that branch lists the check as a manual one.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from loop import audit

BASE = ["moonshotai/kimi-k3", "moonshotai/kimi-k2.7-code"]
REQUESTED = {"manager": BASE[0], "member": BASE[1]}


def _run(tmp_path: Path, prints: list[dict], *, hold: dict | None = None) -> Path:
    run = tmp_path / "run"
    (run / "host").mkdir(parents=True)
    (run / "host" / "evolve.log").write_text("".join(json.dumps({"event": "call", "out": p["out"]}) + "\n"
                                                     for p in prints))
    (run / "host" / "fingerprints.jsonl").write_text("".join(json.dumps(p) + "\n" for p in prints))
    (run / "state.json").write_text(json.dumps({"models_baseline": BASE, "hold": hold, "holds_released": [],
                                                "created_at": "2026-12-01T00:00:00Z", "stop": None}))
    return run


def _print(out: str, returned: list[str], changed: bool = False) -> dict:
    return {"out": out, "models_returned": returned, "models_requested": REQUESTED, "model_changed": changed}


def test_a_member_that_never_spoke_is_no_model_change(tmp_path):
    run = _run(tmp_path, [_print("host/c000/eval/noise-1", BASE), _print("host/c001/eval/canary-1", BASE[:1])])
    assert audit.fingerprint_problems(run) == []


def test_an_id_outside_the_baseline_needs_a_hold(tmp_path):
    prints = [_print("host/c000/eval/noise-1", BASE), _print("host/c001/eval/full-1", [BASE[0], "other/x"])]
    problems = audit.fingerprint_problems(_run(tmp_path / "a", prints))
    assert len(problems) == 1 and "host/c001/eval/full-1" in problems[0] and "no model_changed hold" in problems[0]
    held = {"reason": "model_changed", "at": "x", "detail": "y"}
    assert audit.fingerprint_problems(_run(tmp_path / "b", prints, hold=held)) == []


def _git(tree: Path, *args: str, date: str | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    done = subprocess.run(["git", *ident, "-C", str(tree), *args], capture_output=True, text=True, env=env,
                          check=True)
    return done.stdout.strip()


def _commit(tree: Path, name: str, date: str) -> str:
    (tree / name).write_text(name)
    _git(tree, "add", name)
    _git(tree, "commit", "-q", "-m", name, date=date)
    return _git(tree, "rev-parse", "HEAD")


def _git_run(tmp_path: Path, promotions: dict[str, str | None]) -> tuple[Path, Path]:
    tree = tmp_path / "tree"
    tree.mkdir(parents=True)
    _git(tree, "init", "-q", "-b", "evolver/main")
    _commit(tree, "before", "2026-11-30T12:00:00Z")
    run = tmp_path / "run"
    for cid, commit in promotions.items():
        meta = {"id": cid, "promotion": {"state": "done" if commit else "none", "commit": commit}}
        (run / "candidates" / cid).mkdir(parents=True)
        (run / "candidates" / cid / "meta.json").write_text(json.dumps(meta))
    run.mkdir(exist_ok=True)
    (run / "state.json").write_text(json.dumps({"created_at": "2026-12-01T00:00:00Z",
                                                "stop": {"reason": "max_rounds", "at": "2026-12-05T00:00:00Z"}}))
    return tree, run


def test_no_commit_during_the_rounds_and_one_commit_per_promotion(tmp_path):
    tree, run = _git_run(tmp_path / "clean", {"c001": None})
    problems, how = audit.git_problems(run, tree)
    assert problems == [] and "evolver/main" in how
    promoted = _commit(tree, "promotion", "2026-12-06T10:00:00Z")  # after the stop
    (run / "candidates" / "c001" / "meta.json").write_text(json.dumps(
        {"id": "c001", "promotion": {"state": "done", "commit": promoted}}))
    assert audit.git_problems(run, tree)[0] == []

    tree, run = _git_run(tmp_path / "dirty", {"c001": None})
    stray = _commit(tree, "during the rounds", "2026-12-03T10:00:00Z")
    problems, _ = audit.git_problems(run, tree)
    assert len(problems) == 1 and stray[:12] in problems[0] and "not a promotion" in problems[0]

    tree, run = _git_run(tmp_path / "lost", {"c001": "0" * 40})
    assert any("is not in the tree" in p for p in audit.git_problems(run, tree)[0])


def test_without_evolver_main_the_git_check_is_listed_as_manual(tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    problems, how = audit.git_problems(tmp_path, tree)
    assert problems is None and how.startswith("manual")
