"""Shared set-up of the E7 and E8 command tests (07 Q-E7-2, Q-E7-5, Q-E7-8, Q-E8-1, Q-E8-4, Q-E8-6).

- `main(argv)`: `evolve.py`'s command line with the new commands of this branch (`setup-check`, `handover`,
  `audit`, `preflight`) and the order gate at its two call sites, as the integrator wires them into `evolve.py`
  (see `loop/order_gate.py`). Until then the gate is put in front of `run_noise` and `run_rounds`, which is where
  the paid work of `noise` and `run` starts; once `evolve.py` carries the wiring this becomes `evolve.main`.
- A temporary tree (`e1_support.make_tree`) with what the gates and the setup run read: the tag `phase1-m6a`,
  `splits.lock.json`, `setup-3.json`, stand-in `check.sh` and `new_version.sh`, the dry-run task text, and
  `preregistration.md` built from `preregistration-template.md` with the signature blocks filled or left empty.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

import yaml

from conftest import EVOLVER, LOOP_FIXTURES, REPO_ROOT
from e1_support import GIT_ENV, GIT_ID, Env, config
from loop import audit, evolve, handover, order_gate, preflight, setup_check

TEMPLATE = REPO_ROOT / "docs" / "PRDs" / "phase-2-evolver" / "preregistration-template.md"
DRY_RUN = REPO_ROOT / "docs" / "PRDs" / "status" / "handover" / "dry-run-task.md"
SETUP_YAML = yaml.safe_load((EVOLVER / "loop" / "configs" / "setup.yaml").read_text())


def parser() -> argparse.ArgumentParser:
    """`evolve._parser()` plus the commands of this branch, as the integrator adds them."""
    p = evolve._parser()
    commands = next(a for a in p._actions if isinstance(a, argparse._SubParsersAction))

    def command(name: str, func, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--run", required=True, help="run id, or the path of the run folder")
        sub.set_defaults(func=func)
        return sub

    setup_check.add_arguments(command("setup-check", setup_check.cmd_setup_check, "the setup check (05 section 5)"))
    command("handover", handover.cmd_handover, "the noise run's hand-over bundle for phase 1 (05 XP-12)")
    command("audit", audit.cmd_audit, "audit of the archive and the ledger (Q-E8-4)")
    command("preflight", preflight.cmd_preflight, "the free pre-flight checks before the noise run (Q-E8-1)")
    return p


@contextmanager
def gated():
    """The order gate in front of the paid work of `noise` and `run` (the integrator's call sites)."""
    real_noise, real_rounds = evolve.run_noise, evolve.run_rounds

    def noise(ctx):
        if refusal := order_gate.refusal(ctx.tree, ctx.config, "noise"):
            raise evolve.Exit(evolve.ENV, refusal)
        return real_noise(ctx)

    def rounds(ctx, limit):
        if refusal := order_gate.refusal(ctx.tree, ctx.config, "run"):
            raise evolve.Exit(evolve.ENV, refusal)
        return real_rounds(ctx, limit)

    evolve.run_noise, evolve.run_rounds = noise, rounds
    try:
        yield
    finally:
        evolve.run_noise, evolve.run_rounds = real_noise, real_rounds


def main(argv: list[str]) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    with gated():
        try:
            return args.func(args)
        except evolve.Exit as e:
            if e.message:
                import sys
                print(f"evolve.py {args.command}: {e.message}", file=sys.stderr)
            return e.code


# --------------------------------------------------------------------------------------------- the tree
def git(tree: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *GIT_ID, "-C", str(tree), *args], capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}, check=True)


def tag(tree: Path, name: str = order_gate.TAG) -> None:
    git(tree, "tag", "-f", name)


def write_splits_lock(tree: Path) -> str:
    path = tree / order_gate.SPLITS_LOCK
    path.write_text(json.dumps({"seed_string": "decorum-e7-test-seed", "splits": {}}, indent=2) + "\n")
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
    path = tree / "decorum" / "evolver" / "splits" / "setup-3.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    return path


def gate_scripts(tree: Path) -> None:
    """Stand-ins for the real `check.sh` and `new_version.sh` (the fake backend never calls them)."""
    for name in ("check.sh", "new_version.sh"):
        path = tree / "decorum" / "evolver" / name
        path.write_text("#!/usr/bin/env bash\nexit 0\n")
        path.chmod(0o755)


def dry_run_text(tree: Path) -> None:
    dest = tree / setup_check.DRY_RUN_TASK
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DRY_RUN, dest)


def preregistration(tree: Path, *, sig1: dict | None = None, sig2: dict | None = None,
                    extra_lines: tuple[str, ...] = ()) -> Path:
    """`preregistration.md` from the template, each signature block's keys filled from `sig1` / `sig2` (a key
    missing from the dict stays empty, as in the template); `extra_lines` appended (comparison hash lines)."""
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


def sig1(tree: Path, **over) -> dict:
    return {"signed_by": "Test Owner", "date": "2026-12-03", "splits_sha256": write_splits_lock(tree),
            "kernel_sha256": kernel_hash(tree), **over}


def sig2(tree: Path, **over) -> dict:
    return {**sig1(tree), "date": "2026-12-05", "setup_check_passed": "2026-12-04", **over}


def record(tree: Path, part: str, passed: bool = True, backend: str = "fake") -> None:
    """A setup-check record in `runs/setup/host/setup-check.json`, as `setup-check --part <part>` writes it."""
    run_dir = tree / "decorum" / "evolver" / "runs" / order_gate.SETUP_RUN
    (run_dir / "host").mkdir(parents=True, exist_ok=True)
    setup_check.record_part(run_dir, part, {"passed": passed, "at": "2026-12-04T00:00:00Z", "backend": backend,
                                            "proposer_kind": "fake", "checks": []})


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
    """An initialised setup run `runs/setup` on the fakes, with `setup-3`."""
    env = Env(root, monkeypatch, setup_config(root, **sections), run="setup")
    setup3(env.tree)
    assert evolve.main(["init", "--run", str(env.run_dir), "--config", str(env.config_path)]) == 0
    return env


def cli(env: Env, *args: str) -> int:
    command, *rest = args
    return main([command, "--run", str(env.run_dir), *rest])
