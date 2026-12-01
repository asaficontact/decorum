"""`evolve.py preflight --run <id>`: the free checks of the pre-flight before the noise run (06 WE8.1; 07 Q-E8-1).

Read-only. Each check passes, fails, or is listed as `manual` (a check this command cannot make: it names what to
run). Exit 0 when no check fails, 1 otherwise, 2 for a run that does not exist.

- `hash kernel` of the tree equals `kernel.lock` and `state.kernel_sha256`; the lock commit is an ancestor of HEAD.
- `state.json` records the EVOLVE split hash, the kernel hash and `guides_commit`.
- The splits, as far as the files show (Q-E5-4's free part): `splits.lock.json` exists, each split file it names
  loads in the frozen format with the recorded hash and size, the run's EVOLVE hash is the lock's, and `splits/` is
  git-ignored. The rest of Q-E5-4 and all of Q-E5-1 are test-suite checks to run at the lock commit (`manual`).
- The configuration: the run's frozen `config.yaml` equals one of `loop/configs/*.yaml`; the proposer placeholders
  are filled (`proposer.model`, `proposer.prices` for that model, `proposer.container_image`, `proposer.api_host`);
  the budget values of 06 WE8.1 for the full protocol or the pilot.
- The order of 05 XP-41 for `noise`: setup-check part (a) passed, tag `phase1-m6a`, signature 1 (`order_gate`).
- `preregistration.md` holds the split seed string and `guides_commit`; no protocol document still holds the
  placeholder "<MDE from E2>".
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

from loop import dataset_file, hashes, order_gate
from loop.archive import Archive, read_json

CONFIGS = Path(__file__).resolve().parent / "configs"
PLACEHOLDER_MDE = "<MDE from E2>"
# The placeholder where a figure belongs; a quoted mention ("<MDE from E2>", in the sentences that ask for it to be
# replaced) is not one.
_MDE_IN_PLACE = re.compile(r'(?<!")<MDE from E2>(?!")')
PROTOCOL_DOCS = Path("docs/PRDs/phase-2-evolver")
BUDGETS = {  # 06 WE8.1, 02 section 5.1
    "full": {"budget.run_usd": 1400, "budget.rounds_usd": 530},
    "pilot": {"budget.run_usd": 600, "budget.rounds_usd": 270, "finalists.top_k": 1,
              "finalists.validation_passes": 1, "budget.stage_caps_usd.validation_arm": 39},
}


def _check(name: str, ok: bool | None, detail: str = "") -> dict:
    return {"check": name, "pass": ok, "detail": detail}


def placeholders(cfg: dict) -> list[str]:
    """The proposer keys a run needs that are still empty or a `<...>` placeholder."""
    proposer = cfg.get("proposer") or {}
    empty = []
    for key in ("model", "container_image", "api_host"):
        value = str(proposer.get(key) or "")
        if not value or (value.startswith("<") and value.endswith(">")):
            empty.append(f"proposer.{key}")
    prices = proposer.get("prices") or {}
    if proposer.get("model") not in prices:
        empty.append("proposer.prices")
    return empty


def _get(cfg: dict, dotted: str):
    value = cfg
    for part in dotted.split("."):
        value = (value or {}).get(part) if isinstance(value, dict) else None
    return value


def _git(tree: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True, env=env)


def preflight(run_dir: Path, tree: Path) -> list[dict]:
    archive = Archive(run_dir)
    st, cfg = archive.state(), archive.config()
    checks = []
    lock_path = tree / order_gate.KERNEL_LOCK
    lock = read_json(lock_path) if lock_path.is_file() else None
    current = hashes.hash_kernel(tree / "decorum")
    checks.append(_check("hash kernel equals kernel.lock and state.kernel_sha256",
                         lock is not None and current == lock["kernel_sha256"] == st["kernel_sha256"],
                         "kernel.lock missing" if lock is None else f"tree {current[:12]}, lock "
                         f"{lock['kernel_sha256'][:12]}, state {st['kernel_sha256'][:12]}"))
    if lock is not None:
        ancestor = _git(tree, "merge-base", "--is-ancestor", lock["commit"], "HEAD").returncode == 0
        checks.append(_check("the lock commit is an ancestor of HEAD", ancestor, lock["commit"]))
    recorded = [k for k in ("kernel_sha256", "guides_commit") if not st.get(k)]
    if not (st.get("dataset") or {}).get("hash"):
        recorded.append("dataset.hash")
    checks.append(_check("state.json records the split hash, the kernel hash and guides_commit", not recorded,
                         f"missing {recorded}" if recorded else
                         f"{st['dataset']['name']}@{st['dataset']['hash']}, guides {st['guides_commit'][:12]}"))
    checks += _splits(tree, st)
    checks += _config(run_dir, cfg)
    for problem in order_gate.part_problems(tree, "a") + order_gate.tag_problems(tree) + \
            order_gate.signature_problems(tree, "signature-1"):
        checks.append(_check("05 XP-41 before noise", False, problem))
    if not any(c["check"] == "05 XP-41 before noise" for c in checks):
        checks.append(_check("05 XP-41 before noise: part (a) passed, tag phase1-m6a, signature 1", True))
    checks += _documents(tree, st)
    checks.append(_check("Q-E5-1 and Q-E5-4 at the lock commit", None,
                         "manual: at the lock commit run pytest loop/tests/test_e5_evaluate.py "
                         "loop/tests/test_e5_splits.py"))
    checks.append(_check("the same config.yaml completes two rounds on faux at the locked kernel", None,
                         "manual: init a rehearsal run with this config and backend: faux, then noise and run "
                         "--rounds 2"))
    return checks


def _splits(tree: Path, st: dict) -> list[dict]:
    path = tree / order_gate.SPLITS_LOCK
    if not path.is_file():
        return [_check("splits.lock.json exists", False, str(order_gate.SPLITS_LOCK))]
    lock = read_json(path)
    problems = []
    for split, entry in (lock.get("splits") or {}).items():
        file = path.parent / f"{entry['name']}.json"
        try:
            data = dataset_file.load(file)
        except dataset_file.DatasetError as e:
            problems.append(str(e))
            continue
        if data.hash != entry["hash"] or len(data.tasks) != entry["tasks"]:
            problems.append(f"{file.name}: {data.hash}, {len(data.tasks)} tasks; the lock says {entry['hash']}, "
                            f"{entry['tasks']}")
    evolve = (lock.get("splits") or {}).get("evolve") or {}
    if st["dataset"]["name"] == evolve.get("name") and st["dataset"]["hash"] != evolve.get("hash"):
        problems.append("state.dataset.hash differs from the lock's EVOLVE hash")
    ignored = _git(tree, "check-ignore", "-q", "decorum/evolver/splits/x.json").returncode == 0
    if not ignored:
        problems.append("decorum/evolver/splits/ is not git-ignored")
    return [_check("splits: files match splits.lock.json, hashes and sizes; splits/ git-ignored", not problems,
                   "; ".join(problems) or f"seed string {lock.get('seed_string')!r}")]


def _config(run_dir: Path, cfg: dict) -> list[dict]:
    checks = []
    named = [p.name for p in sorted(CONFIGS.glob("*.yaml"))
             if _comparable(yaml.safe_load(p.read_text(encoding="utf-8"))) == _comparable(cfg)]
    checks.append(_check("config.yaml is one of loop/configs/*.yaml (proposer placeholders aside)", bool(named),
                         ", ".join(named) or "no match"))
    empty = placeholders(cfg)
    checks.append(_check("proposer placeholders filled (model, prices, image, API host)", not empty,
                         "empty: " + ", ".join(empty) if empty else ""))
    if cfg["run"]["kind"] == "main":
        wanted = BUDGETS.get(cfg["run"]["tier"], {})
        off = [f"{k} is {_get(cfg, k)}, not {v}" for k, v in wanted.items() if _get(cfg, k) != v]
        if not _get(cfg, "test.attempts"):
            off.append("test.attempts is not set")
        checks.append(_check(f"budget values of the {cfg['run']['tier']} tier (06 WE8.1)", not off, "; ".join(off)))
    return checks


def _comparable(cfg: dict) -> dict:
    """A configuration without the four keys the operator fills before `init`."""
    cfg = json.loads(json.dumps(cfg))
    for key in ("model", "prices", "container_image", "api_host"):
        (cfg.get("proposer") or {}).pop(key, None)
    return cfg


def _documents(tree: Path, st: dict) -> list[dict]:
    docs = sorted((tree / PROTOCOL_DOCS).glob("*.md"))
    holding = [p.name for p in docs if _MDE_IN_PLACE.search(p.read_text(encoding="utf-8", errors="replace"))]
    checks = [_check(f'no protocol document holds "{PLACEHOLDER_MDE}"', not holding, ", ".join(holding))]
    prereg = tree / order_gate.PREREGISTRATION
    text = prereg.read_text(encoding="utf-8", errors="replace") if prereg.is_file() else ""
    lock = tree / order_gate.SPLITS_LOCK
    seed = read_json(lock).get("seed_string") if lock.is_file() else None
    missing = [what for what, value in (("the split seed string", seed), ("guides_commit", st.get("guides_commit")))
               if not value or value not in text]
    checks.append(_check("preregistration.md holds the split seed string and guides_commit",
                         prereg.is_file() and not missing, "missing file" if not prereg.is_file() else
                         ", ".join(missing)))
    return checks


def cmd_preflight(args: argparse.Namespace) -> int:
    """`evolve.py preflight --run <id>` (Q-E8-1, free parts)."""
    from loop import evolve

    try:
        archive = evolve._existing_archive(args.run)
    except evolve.Exit as e:
        print(f"evolve.py preflight: {e.message}", file=sys.stderr)
        return e.code
    checks = preflight(archive.run_dir, evolve._tree(archive.run_dir))
    print(f"pre-flight of run {archive.run_dir.name}")
    for c in checks:
        mark = {True: "pass", False: "FAIL", None: "manual"}[c["pass"]]
        print(f"  [{mark}] {c['check']}" + (f": {c['detail']}" if c["detail"] else ""))
    failed = sum(c["pass"] is False for c in checks)
    print("pre-flight: " + ("no check failed" if not failed else f"{failed} check(s) failed"))
    return 0 if not failed else 1
