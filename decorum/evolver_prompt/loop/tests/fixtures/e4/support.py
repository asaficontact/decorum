"""Builders shared by the E4 tests and the live tests of `tests/paid/run.py` (07 Q-E4-1 to Q-E4-10).

- `make_source(tmp)`: a project repository with 30 commits of history that holds, besides what a workspace needs,
  everything a workspace must never hold: `loop/`, `evaluate.sh`, `collect.py`, the lock scripts, `hook-requests/`,
  `splits/`, `runs/`, `results/`, `base_forum/`, a `.env`, the comparison rulebooks `c-hand`, `c-star`, `c-open`
  and two promoted versions (Q-E4-1). The lock commit and the later guides commit differ in the guides (the rules
  Evolver's and the clone's own `decorum/evolver_prompt/guides`, the ones a workspace exports), and a guide changed
  after the guides commit must not reach a workspace (EA-43).
- `make_run(tmp)`: a run's archive with a finished `c000` (v000-base) and `c001` (the parent, v900-fixture) and an
  in-progress `c002`, plus `history.md`.
- `config(...)`: a configuration dict with the keys of 02 section 5.1 that E4 reads.
- `new_version(...)`: runs the exported `new_version.sh` with the command of 02 section 6.1, behind the signature of
  `Backend.new_version`.
- `build(...)`: `workspace.create` for candidate c002, child `v002-t1` of parent `v900-fixture`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVOLVER = HERE.parents[3]  # decorum/evolver_prompt (this clone)
CONTRACT_FIXTURES = EVOLVER.parent / "evolver" / "contracts" / "fixtures"  # shared (phase 1's)

GIT_ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C"}
IDENT = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
FORBIDDEN_NAMES = ("c-hand", "c-star", "c-open")
PARENT, CHILD, CID = "v900-fixture", "v002-t1", "c002"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENT, "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def _write(root: Path, rel: str, text: str, mode: int | None = None) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    if mode is not None:
        p.chmod(mode)


@dataclass(frozen=True)
class Source:
    path: Path
    lock_commit: str
    guides_commit: str
    history: list[str]  # every commit of the project, oldest first


def make_source(tmp: Path) -> Source:
    src = tmp / "project"
    src.mkdir()
    git(src, "init", "-q", "-b", "main")
    n = 0

    def commit(message: str) -> str:
        nonlocal n
        n += 1
        git(src, "add", "-A")
        git(src, "commit", "-q", "--allow-empty", "-m", f"{n:02d} {message}")
        return git(src, "rev-parse", "HEAD")

    history: list[str] = []
    _write(src, ".gitignore", "decorum/evolver/splits/*\ndecorum/evolver/runs/*\ndecorum/evolver/results/*\n"
                              ".env\nnode_modules\n")
    _write(src, "README.md", "project\n")
    _write(src, "base_forum/README.md", "the base forum\n")
    _write(src, "decorum/kernel/package.json", '{"name": "decorum-kernel"}\n')
    _write(src, "decorum/kernel/.gitignore", "node_modules/\n")
    _write(src, "decorum/kernel/src/api.ts", "export type Rule = unknown;\n")
    _write(src, "decorum/kernel/src/testing.ts", "export const helpers = {};\n")
    _write(src, "decorum/prompts/manager.md", "You are the manager.\n")
    shutil.copytree(CONTRACT_FIXTURES / "v000-base", src / "decorum/versions/v000-base")
    for name in FORBIDDEN_NAMES:
        shutil.copytree(CONTRACT_FIXTURES / "v000-base", src / f"decorum/versions/{name}")
    history.append(commit("kernel, prompts, versions"))
    for i in range(10):
        _write(src, "decorum/kernel/src/engine.ts", f"export const generation = {i};\n")
        history.append(commit(f"kernel work {i}"))
    _write(src, "decorum/evolver/contracts/cli.md", "# CLI contracts (test copy)\n")
    shutil.copy(HERE / "check.sh", src / "decorum/evolver/check.sh")
    shutil.copy(HERE / "new_version.sh", src / "decorum/evolver/new_version.sh")
    _write(src, "decorum/evolver/lock_kernel.sh", "#!/bin/sh\n", 0o755)
    _write(src, "decorum/evolver/generate.sh", "#!/bin/sh\n", 0o755)
    _write(src, "decorum/evolver/README.md", "for people\n")
    _write(src, "decorum/evolver/evaluate.sh", "#!/bin/sh\n", 0o755)
    _write(src, "decorum/evolver/collect.py", "# collector\n")
    _write(src, "decorum/evolver/loop/evolve.py", "# the loop\n")
    _write(src, "decorum/evolver/hook-requests/2026-12-01-older.md", "an older request\n")
    _write(src, "decorum/evolver/guides/README.md", "guides at the lock commit\n")
    _write(src, "decorum/evolver_prompt/guides/README.md", "prompt guides at the lock commit\n")
    _write(src, "decorum/evolver/reference/hooks.md", "hooks at the lock commit\n")
    for name in ("v001-r0", "v002-r0"):
        shutil.copytree(CONTRACT_FIXTURES / "v900-fixture", src / f"decorum/versions/{name}")
    history.append(commit("evolver files"))
    for i in range(9):
        _write(src, "decorum/prompts/member.md", f"You are a member, take {i}.\n")
        history.append(commit(f"prompt work {i}"))
    lock_commit = history[-1]
    for i in range(5):
        _write(src, "decorum/evolver/guides/README.md", f"guides at the guides commit, edit {i}\n")
        _write(src, "decorum/evolver_prompt/guides/README.md", f"prompt guides at the guides commit, edit {i}\n")
        _write(src, "decorum/evolver/reference/hooks.md", f"hooks at the guides commit, edit {i}\n")
        history.append(commit(f"guides work {i}"))
    guides_commit = history[-1]
    for i in range(4):
        _write(src, "decorum/evolver/guides/README.md", f"a guide fixed after init, edit {i}\n")
        _write(src, "decorum/evolver_prompt/guides/README.md", f"a prompt guide fixed after init, edit {i}\n")
        _write(src, "decorum/kernel/src/engine.ts", f"export const generation = {100 + i};\n")
        history.append(commit(f"after init {i}"))
    assert len(history) == 30
    lock = json.loads((CONTRACT_FIXTURES / "kernel.lock").read_text())
    lock["commit"] = lock_commit
    _write(src, "decorum/evolver/kernel.lock", json.dumps(lock, indent=2) + "\n")
    for rel in ("decorum/evolver/splits/evolve-20.json", "decorum/evolver/runs/r0/state.json",
                "decorum/evolver/results/v001-r0/check-result.json", ".env"):
        _write(src, rel, "never in a workspace\n")
    return Source(path=src, lock_commit=lock_commit, guides_commit=guides_commit, history=history)


@dataclass(frozen=True)
class Run:
    path: Path
    history: Path
    finished: list[Path]
    in_progress: Path


def make_run(tmp: Path) -> Run:
    run = tmp / "runs" / "t1"
    cands = run / "candidates"
    for cid, version in (("c000", "v000-base"), ("c001", "v900-fixture"), ("c002", None)):
        d = cands / cid
        d.mkdir(parents=True)
        if version:
            shutil.copytree(CONTRACT_FIXTURES / version, d / "version")
            _write(d, "meta.json", json.dumps({"id": cid, "status": "flagged" if cid == "c000" else "rejected"}))
            _write(d, "tasks/index.md", "| task | class |\n| alpha | never |\n")
            _write(d, "tasks/alpha/task.md", "# alpha\nthe task text\n")
            _write(d, "tasks/alpha/attempt-1/trial.md", "## Signals\nvalid\n")
        else:
            _write(d, "meta.json", json.dumps({"id": cid, "status": "in_progress"}))
    _write(cands / "c001", "proposal.md", "## Evidence\nthe parent's proposal\n")
    _write(run, "history.md", "c000 alpha 1 fail\nc001 alpha 1 pass\n")
    return Run(path=run, history=run / "history.md", finished=[cands / "c000", cands / "c001"],
               in_progress=cands / "c002")


def config(*, timeout_sec: int = 2700, repair_timeout_sec: int = 900, isolation_level: str = "container",
           isolation_accepted: bool = False, prices: dict | None = None, root: Path | None = None) -> dict:
    return {
        "proposer": {"kind": "claude_code", "model": "test-model", "key_env": "DECORUM_PROPOSER_API_KEY",
                     "timeout_sec": timeout_sec, "repair_timeout_sec": repair_timeout_sec,
                     "prices": prices if prices is not None else {}, "fallback_cost_usd": 10.0, "max_usd_per_min": 4.0,
                     "isolation_level": isolation_level, "isolation_accepted": isolation_accepted,
                     "container_image": "decorum-proposer:test", "api_host": "api.anthropic.com"},
        "limits": {"rule_files": 3, "rulebook_keys": 5, "changed_lines": 400},
        "workspace": {"root": str(root) if root else "~/decorum-evolver-prompt-work", "keep": False},
        "stage0": {"gate_timeout_sec": 1800},
    }


def new_version(parent: str, name: str, dest: Path, cwd: Path) -> None:
    """The fake behind `Backend.new_version` until phase1-m6a: the exported stand-in, run as 02 section 6.1 says."""
    subprocess.run(["decorum/evolver/new_version.sh", parent, name, "--dest", str(dest)], cwd=cwd, check=True,
                   capture_output=True, timeout=60, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})


def build(tmp: Path, *, link_evidence: bool = False, task_text: str = "# task\n", source: Source | None = None,
          run: Run | None = None, root: Path | None = None, lock_commit: str | None = None, run_id: str = "t1",
          parent_name: str = PARENT, parent_cid: str = "c001", child_name: str = CHILD, new_version=new_version):
    """Create the workspace of c002 (by default child v002-t1 of v900-fixture, candidate c001) from `make_source`
    and `make_run`."""
    from loop import workspace

    source = source or make_source(tmp)
    run = run or make_run(tmp)
    src = workspace.Sources(main_checkout=source.path, lock_commit=lock_commit or source.lock_commit,
                            guides_commit=source.guides_commit, root=root or tmp / "work", run_id=run_id,
                            render_session=HERE / "render_session.py")
    cands = run.path / "candidates"
    ws = workspace.create(src, CID, parent_name=parent_name, parent_dir=cands / parent_cid / "version",
                          base_dir=cands / "c000" / "version", child_name=child_name, history=run.history,
                          finished=run.finished, task_text=task_text, link_evidence=link_evidence,
                          new_version=new_version)
    return ws, source, run
