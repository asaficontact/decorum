"""Shared set-up of the E7 and E8 command tests (07 Q-E7-2, Q-E7-5, Q-E7-8, Q-E8-1, Q-E8-4, Q-E8-6).

- `main(argv)`: `evolve.main`, which carries the commands `setup-check`, `handover`, `audit`, `preflight` and the
  order gate at its two call sites (`cmd_noise`, `cmd_run`; see `loop/order_gate.py`).
- A temporary tree (`e1_support.make_tree`) with what the gates and the setup run read: the tag `phase1-m6a`,
  `splits.lock.json` (a stand-in: no command of this arm writes one yet), `setup-3.json`, this arm's dry-run task text
  (`docs/PRDs/evolver-silo/dry-run-task.md`), and `preregistration.md` built from this arm's
  `preregistration-template.md` with the signature blocks filled or left empty.
- `real_tree(root)`: a copy of this repository at HEAD (`clone_repo`) with phase 1's real kernel, `kernel.lock`,
  `check.sh` and tags (the tree's lock, which this arm keeps: docs/PRDs/evolver-silo/PLAN.md decision 4), and this
  arm committed in it, laid out as `e1_support.Env` expects (`<root>/tree`, the fixture splits), for the tests that
  need the real lock (`needs_m6a`: Q-E7-2, Q-E7-5, Q-E7-8 at the real lock).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import yaml

from conftest import EVOLVER, LOOP_FIXTURES, REPO_ROOT, STAND_IN_ENGINE_HASH
from e1_support import GIT_ENV, GIT_ID, Env, config
from loop import evolve, order_gate, paths, setup_check

TEMPLATE = REPO_ROOT / "docs" / "PRDs" / "evolver-silo" / "preregistration-template.md"
DRY_RUN = REPO_ROOT / setup_check.DRY_RUN_TASK
SETUP_YAML = yaml.safe_load((EVOLVER / "loop" / "configs" / "setup.yaml").read_text())
SPLIT_SHA256 = "5e" * 32  # the frozen Silo-Bench split a test lock names (sets.json `split_sha256`)


main = evolve.main  # the commands and the order gate are wired into evolve.py


# ------------------------------------------------------------------------------------ the real repository
ARM = (str(paths.OWN_REL), "docs/PRDs/evolver-silo")  # this arm's files (PLAN.md section 10: commit the branch)


def clone_repo(dest: Path) -> Path:
    """A copy of this repository at HEAD: a local clone (objects hard-linked; the tags come along), checked out
    sparsely (`decorum/`, this arm's docs and `.gitignore`: nothing that could start a trial or a container). The
    developer's own uncommitted changes are not in it, except this arm while HEAD does not hold it: then the arm's
    files of the working copy (those git does not ignore) and its `.gitignore` are copied in and committed in the
    copy, as PLAN.md section 10 asks before a real run. No kernel packages: this arm runs no kernel, and the kernel's
    `hash` command needs none."""
    env = {**os.environ, **GIT_ENV}
    for args in (["clone", "-q", "--local", "--no-checkout", str(REPO_ROOT), str(dest)],
                 ["-C", str(dest), "sparse-checkout", "set", "--no-cone", "/decorum/", "/.gitignore",
                  f"/{ARM[1]}/"],
                 ["-C", str(dest), "checkout", "-q", "HEAD"]):
        subprocess.run(["git", *args], check=True, capture_output=True, env=env)
    if not (dest / ARM[0]).is_dir():
        listed = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--cached", "--others",
                                 "--exclude-standard", "--", *ARM], check=True, capture_output=True, env=env)
        for rel in filter(None, listed.stdout.decode().split("\0")):
            if (REPO_ROOT / rel).is_file():
                (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO_ROOT / rel, dest / rel)
        shutil.copy2(REPO_ROOT / ".gitignore", dest / ".gitignore")
        for args in (["add", "-A"], ["commit", "-q", "-m", "the Silo-Bench arm (uncommitted in the source)"]):
            subprocess.run(["git", *GIT_ID, "-C", str(dest), *args], check=True, capture_output=True, env=env)
    return dest


def real_tree(root: Path) -> Path:
    """`<root>/tree`: `clone_repo` with the fixture-20 split files a run reads (git-ignored), as `e1_support.Env`
    uses it."""
    tree = clone_repo(root / "tree")
    splits = paths.splits(tree)
    splits.mkdir(parents=True, exist_ok=True)
    for name in ("evolve-20", "validation-20", "test-30"):
        shutil.copy(LOOP_FIXTURES / "datasets" / "fixture-20.json", splits / f"{name}.json")
    return tree


def head(tree: Path) -> str:
    return git(tree, "rev-parse", "HEAD").stdout.strip()


# --------------------------------------------------------------------------------------------- the tree
def git(tree: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *GIT_ID, "-C", str(tree), *args], capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}, check=True)


def tag(tree: Path, name: str = order_gate.TAG) -> None:
    git(tree, "tag", "-f", name)


def write_splits_lock(tree: Path) -> str:
    """The SHA-256 of the tree's `splits.lock.json`, which a signature names. Where the tree has none, a stand-in in
    the shape `silo/make_datasets.py --lock` writes, without dataset files (preflight's tests write a lock with
    them first, and a lock is never replaced)."""
    path = tree / order_gate.SPLITS_LOCK
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"split_sha256": SPLIT_SHA256, "sets_sha256": "5f" * 32, "splits": {}},
                                   indent=2) + "\n")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def kernel_hash(tree: Path) -> str:
    return json.loads((tree / order_gate.KERNEL_LOCK).read_text())["kernel_sha256"]


def setup3(tree: Path) -> Path:
    """`splits/setup-3.json`: the first 3 tasks of fixture-20 (the base never passes the first two)."""
    data = json.loads((LOOP_FIXTURES / "datasets" / "fixture-20.json").read_text())
    tasks = data["tasks"][:3]
    from loop import dataset_file

    out = {**data, "name": "setup-3", "tasks": tasks, "hash": dataset_file.content_hash(data["benchmark"], tasks),
           "task_meta": {t: data["task_meta"][t] for t in tasks}}
    path = paths.splits(tree) / "setup-3.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    return path


def dry_run_text(tree: Path) -> None:
    dest = tree / setup_check.DRY_RUN_TASK
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DRY_RUN, dest)


def preregistration(tree: Path, *, sig1: dict | None = None, sig2: dict | None = None,
                    extra_lines: tuple[str, ...] = ()) -> Path:
    """`preregistration.md` from the template, each signature block's keys filled from `sig1` / `sig2` (a key
    missing from the dict stays empty, as in the template); `extra_lines` appended."""
    text = TEMPLATE.read_text()
    for kind, values in (("signature-1", sig1), ("signature-2", sig2)):
        if values is None:
            continue
        start = text.index(f"```{kind}\n")
        end = text.index("```", start + 4)
        block = "\n".join(f"{k}: {values.get(k, '')}".rstrip() for k in order_gate.SIGNATURE_KEYS[kind])
        text = text[:start] + f"```{kind}\n{block}\n" + text[end:]
    text += "".join(f"\n{line}\n" for line in extra_lines)
    path = tree / order_gate.PREREGISTRATION
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


RECORDED_AT = "2026-11-20T00:00:00Z"  # the passes `record` writes; the signatures below are dated after them


def sig1(tree: Path, **over) -> dict:
    """Signature 1's values, the engine hash the stand-in Silo-Bench checkout's (`stand_in_silo_bench`)."""
    return {"signed_by": "Test Owner", "date": "2026-11-21", "splits_sha256": write_splits_lock(tree),
            "kernel_sha256": kernel_hash(tree), "silo_sha256": STAND_IN_ENGINE_HASH, **over}


def sig2(tree: Path, **over) -> dict:
    return {**sig1(tree), "date": "2026-11-23", "setup_check_passed": "2026-11-22", **over}


def record(tree: Path, part: str, passed: bool = True, backend: str = "fake", at: str = RECORDED_AT,
           kernel_sha256: str | None = None, **extra) -> None:
    """A setup-check record in `runs/setup/host/setup-check.json`, as `setup-check --part <part>` writes it (at the
    kernel of the tree's present `kernel.lock` unless `kernel_sha256` is given)."""
    run_dir = paths.runs(tree) / order_gate.SETUP_RUN
    (run_dir / "host").mkdir(parents=True, exist_ok=True)
    setup_check.record_part(run_dir, part, {"passed": passed, "at": at, "backend": backend, "proposer_kind": "fake",
                                            "kernel_sha256": kernel_sha256 or kernel_hash(tree), "checks": [],
                                            **extra})


def setup_config(root: Path, **sections) -> dict:
    """The setup run's configuration on the fakes: the sections 02 section 5.1 prints, from loop/configs/setup.yaml;
    the rest from the E1 test configuration."""
    cfg = config(root)
    for key in setup_check.SETUP_SECTIONS:
        cfg[key] = json.loads(json.dumps(SETUP_YAML[key]))
    for section, values in sections.items():
        cfg[section] = {**cfg.get(section, {}), **values}
    return cfg


def setup_env(root: Path, monkeypatch, **sections) -> Env:
    """An initialised setup run `runs/setup` on the fakes, with `setup-3`. The tree holds no tag, no setup-check
    record and no dry-run task text yet."""
    env = Env(root, monkeypatch, setup_config(root, **sections), run="setup")
    setup3(env.tree)
    assert evolve.main(["init", "--run", str(env.run_dir), "--config", str(env.config_path)]) == 0
    return env


def cli(env: Env, *args: str) -> int:
    command, *rest = args
    return main([command, "--run", str(env.run_dir), *rest])
