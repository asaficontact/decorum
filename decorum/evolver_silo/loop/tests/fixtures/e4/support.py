"""Builders shared by the E4 tests and the live tests of `tests/paid/run.py` (07 Q-E4-1 to Q-E4-10), on the
Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md section 6).

- `make_source(tmp)`: a project repository with 30 commits of history that holds, besides what a workspace needs,
  everything a workspace must never hold: the kernel and the prompt frames, the loop's own modules, `evaluate.sh`,
  `collect.py`, the launcher and the bridge's starter, the lock scripts, phase 1's `check.sh` and `new_version.sh`,
  the rules Evolver's guides and reference pages, `hook-requests/`, `splits/`, `runs/`, `results/`, `tasks/`,
  `base_forum/`, a `.env`, the comparison rulebooks `c-hand`, `c-star`, `c-open`, the arm's base version and two
  promoted versions (Q-E4-1). What a workspace exports (`loop/workspace.py`): the contracts at the lock commit (a
  stand-in `cli.md` and the real reference hash); at the later guides commit this arm's guides
  (`decorum/evolver_silo/guides`), its `new_version.sh` with the modules that script imports and
  `silo/check_version.py` (real copies of this repository's). The lock commit and the guides commit differ in the
  guides, and a guide changed after the guides commit must not reach a workspace (EA-43).
- `make_run(tmp)`: a run's archive with a finished `c000` (the Silo base, `v000-silo-base`) and `c001` (the parent,
  `v900-fixture`: the base with one rule) and an in-progress `c002`, plus `history.md`.
- `config(...)`: a configuration dict with the keys of 02 section 5.1 that E4 reads.
- `new_version(...)`: runs the exported `new_version.sh` (this arm's own) with the command of 02 section 6.1, behind
  the signature of `Backend.new_version`.
- `build(...)`: `workspace.create` for candidate c002, child `v002-t1` of parent `v900-fixture`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVOLVER = HERE.parents[3]  # decorum/evolver_silo (this arm)
TREE = EVOLVER.parents[1]  # the repository root
CONTRACTS = EVOLVER.parent / "evolver" / "contracts"  # shared (phase 1's)
CONTRACT_FIXTURES = CONTRACTS / "fixtures"
SILO_BASE = EVOLVER / "versions" / "v000-silo-base"  # the arm's root version: no rules, every pair connected

GIT_ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C"}
IDENT = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
FORBIDDEN_NAMES = ("c-hand", "c-star", "c-open")
BASE, PARENT, CHILD, CID = "v000-silo-base", "v900-fixture", "v002-t1", "c002"
OWN = "decorum/evolver_silo"
GUIDES = f"{OWN}/guides"
RULE = '''

@rule(
    applies_to="finalize",
    max_blocks=3,
    statement="Do not finalize before you have heard from at least three other agents.",
    message="You have heard from {peers_heard_from} agent(s). Read your messages before finalizing.",
)
def hear_before_finalize(event, view):
    return view.peers_heard_from >= 3
'''
RULE_CHANGE = {"component": "rule", "key": "rulebook.py:hear_before_finalize",
               "what": "added a rule: an agent hears three others before it finalizes",
               "why": "agents finalized before reading what the others had sent"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENT, "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def _write(root: Path, rel: str, text: str, mode: int | None = None) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    if mode is not None:
        p.chmod(mode)


def arm_exports() -> tuple[str, ...]:
    """What a workspace exports at the guides commit besides the guides (`workspace.GUIDE_EXPORTS`): this arm's
    `new_version.sh`, the modules it imports and `silo/check_version.py`, as paths relative to the repository."""
    from loop import workspace

    return tuple(rel for rel in workspace.GUIDE_EXPORTS if rel != GUIDES)


def silo_version(dest: Path, name: str, *, child: bool = True) -> Path:
    """A Silo version folder at `dest` named `name`: a copy of the arm's base; with `child`, one rule appended to
    `rulebook.py` and a manifest that names the base as its parent and the change."""
    from loop import hashes

    shutil.copytree(SILO_BASE, dest)
    manifest = json.loads((dest / "manifest.json").read_text())
    manifest["name"] = name
    if child:
        (dest / "rulebook.py").write_text((SILO_BASE / "rulebook.py").read_text() + RULE)
        manifest.update(parent=BASE, parent_sha256=hashes.hash_version(SILO_BASE), changes=[RULE_CHANGE],
                        summary="A child of the Silo base (loop tests): one rule.")
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return dest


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
    _write(src, ".gitignore", f"{OWN}/splits/*\n{OWN}/runs/*\n{OWN}/results/*\n{OWN}/tasks/*\n.env\nnode_modules\n")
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
    silo_version(src / OWN / "versions" / BASE, BASE, child=False)
    history.append(commit("kernel, prompts, versions"))
    for i in range(10):
        _write(src, "decorum/kernel/src/engine.ts", f"export const generation = {i};\n")
        history.append(commit(f"kernel work {i}"))
    # phase 1's shared files: the contracts are exported (the formats, and the reference hash the exported
    # new_version.sh loads); nothing else of decorum/evolver/ is
    _write(src, "decorum/evolver/contracts/cli.md", "# CLI contracts (test copy)\n")
    _write(src, "decorum/evolver/contracts/.gitignore", "__pycache__/\n")
    (src / "decorum/evolver/contracts/tests").mkdir()
    shutil.copy(CONTRACTS / "tests" / "reference_hash.py", src / "decorum/evolver/contracts/tests/reference_hash.py")
    _write(src, "decorum/evolver/check.sh", "#!/bin/sh\n# phase 1's gate: never in a workspace of this arm\n", 0o755)
    _write(src, "decorum/evolver/new_version.sh", "#!/bin/sh\n# phase 1's: this arm exports its own\n", 0o755)
    _write(src, "decorum/evolver/lock_kernel.sh", "#!/bin/sh\n", 0o755)
    _write(src, "decorum/evolver/generate.sh", "#!/bin/sh\n", 0o755)
    _write(src, "decorum/evolver/README.md", "for people\n")
    _write(src, "decorum/evolver/evaluate.sh", "#!/bin/sh\n", 0o755)
    _write(src, "decorum/evolver/collect.py", "# collector\n")
    _write(src, "decorum/evolver/loop/evolve.py", "# the loop\n")
    _write(src, "decorum/evolver/hook-requests/2026-12-01-older.md", "an older request\n")
    _write(src, "decorum/evolver/guides/README.md", "guides at the lock commit\n")
    _write(src, "decorum/evolver/reference/hooks.md", "hooks at the lock commit\n")
    # this arm's files: the exported ones are real copies; the others must never reach a workspace
    for rel in arm_exports():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(TREE / rel, src / rel)
    _write(src, f"{OWN}/README.md", "for people\n")
    _write(src, f"{OWN}/evaluate.sh", "#!/bin/sh\n", 0o755)
    _write(src, f"{OWN}/collect.py", "# collector\n")
    _write(src, f"{OWN}/loop/evolve.py", "# the loop\n")
    _write(src, f"{OWN}/loop/proposer_prompt.md", "# the proposer's prompt\n")
    _write(src, f"{OWN}/silo/run_silo.py", "# the launcher\n")
    _write(src, f"{OWN}/silo/bridge.py", "# how the Silo-Bench checkout is called\n")
    _write(src, f"{OWN}/silo/make_datasets.py", "# datasets\n")
    _write(src, f"{GUIDES}/README.md", "silo guides at the lock commit\n")
    _write(src, f"{GUIDES}/01-how-a-team-run-goes.md", "how a team run goes\n")
    for name in ("v001-r0", "v002-r0"):
        silo_version(src / OWN / "versions" / name, name)
    history.append(commit("evolver files"))
    for i in range(9):
        _write(src, "decorum/prompts/member.md", f"You are a member, take {i}.\n")
        history.append(commit(f"prompt work {i}"))
    lock_commit = history[-1]
    for i in range(5):
        _write(src, "decorum/evolver/guides/README.md", f"guides at the guides commit, edit {i}\n")
        _write(src, f"{GUIDES}/README.md", f"silo guides at the guides commit, edit {i}\n")
        _write(src, "decorum/evolver/reference/hooks.md", f"hooks at the guides commit, edit {i}\n")
        history.append(commit(f"guides work {i}"))
    guides_commit = history[-1]
    for i in range(4):
        _write(src, "decorum/evolver/guides/README.md", f"a guide fixed after init, edit {i}\n")
        _write(src, f"{GUIDES}/README.md", f"a silo guide fixed after init, edit {i}\n")
        _write(src, "decorum/kernel/src/engine.ts", f"export const generation = {100 + i};\n")
        history.append(commit(f"after init {i}"))
    assert len(history) == 30
    lock = json.loads((CONTRACT_FIXTURES / "kernel.lock").read_text())
    lock["commit"] = lock_commit
    _write(src, "decorum/evolver/kernel.lock", json.dumps(lock, indent=2) + "\n")
    for rel in (f"{OWN}/splits/evolve-20.json", f"{OWN}/runs/r0/state.json", f"{OWN}/tasks/I-01_s0/instance.json",
                f"{OWN}/results/v001-r0/check-result.json", ".env"):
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
    for cid, version in (("c000", BASE), ("c001", PARENT), ("c002", None)):
        d = cands / cid
        d.mkdir(parents=True)
        if version:
            silo_version(d / "version", version, child=version != BASE)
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
        "limits": {"changed_lines": 120, "version_bytes": 12000},
        "surface": {"arm": "both"},
        "workspace": {"root": str(root) if root else "~/decorum-evolver-silo-work", "keep": False},
        "stage0": {"gate_timeout_sec": 1800},
    }


def new_version(parent: str, name: str, dest: Path, cwd: Path) -> None:
    """Behind `Backend.new_version`: the exported `new_version.sh` of this arm, run as 02 section 6.1 says, in the
    workspace's repository, with the Python that runs the tests first on PATH (the script calls `python3`)."""
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "/usr/bin:/bin")])
    subprocess.run([f"{OWN}/new_version.sh", parent, name, "--dest", str(dest)], cwd=cwd, check=True,
                   capture_output=True, timeout=60, env={"PATH": path})


def build(tmp: Path, *, link_evidence: bool = False, task_text: str = "# task\n", source: Source | None = None,
          run: Run | None = None, root: Path | None = None, lock_commit: str | None = None, run_id: str = "t1",
          parent_name: str = PARENT, parent_cid: str = "c001", child_name: str = CHILD, new_version=new_version,
          silo_bench: Path | None = None):
    """Create the workspace of c002 (by default child v002-t1 of v900-fixture, candidate c001) from `make_source`
    and `make_run`. `silo_bench`: a Silo-Bench checkout (or a stand-in) whose reference sources are copied; none by
    default."""
    from loop import workspace

    source = source or make_source(tmp)
    run = run or make_run(tmp)
    src = workspace.Sources(main_checkout=source.path, lock_commit=lock_commit or source.lock_commit,
                            guides_commit=source.guides_commit, root=root or tmp / "work", run_id=run_id,
                            render_session=HERE / "render_session.py", silo_bench=silo_bench)
    cands = run.path / "candidates"
    ws = workspace.create(src, CID, parent_name=parent_name, parent_dir=cands / parent_cid / "version",
                          base_dir=cands / "c000" / "version", child_name=child_name, history=run.history,
                          finished=run.finished, task_text=task_text, link_evidence=link_evidence,
                          new_version=new_version)
    return ws, source, run
