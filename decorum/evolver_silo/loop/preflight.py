"""`evolve.py preflight --run <id>`: the free checks of the pre-flight before the noise run (06 WE8.1; 07 Q-E8-1).

Read-only. Each check passes, fails, or is listed as `manual` (a check this command cannot make: it names what to
run). Exit 0 when no check fails, 1 otherwise, 2 for a run that does not exist.

- `hash kernel` of the tree equals `kernel.lock` and `state.kernel_sha256`; the lock commit is an ancestor of HEAD.
- `state.json` records the EVOLVE split hash, the kernel hash and `guides_commit`.
- The splits, as far as the files show (Q-E5-4's free part): `splits.lock.json` (written by
  `silo/make_datasets.py --sets ... --lock`) exists and names a frozen Silo-Bench split (`split_sha256` and
  `sets_sha256`, 64 hex each), each split file it names loads in the frozen format with the recorded hash and size,
  the run's EVOLVE hash is the lock's, and `splits/` is git-ignored. The tests of the lock and of the datasets are
  test-suite checks to run at the lock commit (`manual`).
- The configuration: the run's frozen `config.yaml` equals one of `loop/configs/*.yaml`; the proposer placeholders
  are filled (`proposer.model`, `proposer.prices` for that model, `proposer.container_image`, `proposer.api_host`);
  the budget values of 06 WE8.1 for the full protocol or the pilot.
- The order of 05 XP-41 for `noise`: setup-check part (a) passed, tag `phase1-m6a`, signature 1 (`order_gate`;
  its `silo_sha256` is compared with the hash of the Silo-Bench engine of `SILO_BENCH_DIR`).
- `preregistration.md` holds the lock's Silo-Bench split (`split_sha256`) and `guides_commit`; no protocol
  document still holds the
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

from loop import dataset_file, hashes, order_gate, paths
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
    checks += preregistration_items(tree, cfg)
    checks.append(_check("Q-E5-1 and Q-E5-4 at the lock commit", None,
                         "manual: at the lock commit run pytest loop/tests/test_e5_evaluate.py "
                         "loop/tests/test_silo_surface.py"))
    checks.append(_check("the same config.yaml completes two rounds on faux at the locked kernel", None,
                         "manual: init a rehearsal run with this config and backend: faux, then noise and run "
                         "--rounds 2"))
    return checks


def _splits(tree: Path, st: dict) -> list[dict]:
    path = tree / order_gate.SPLITS_LOCK
    if not path.is_file():
        return [_check("splits.lock.json exists", False, str(order_gate.SPLITS_LOCK))]
    lock = read_json(path)
    problems = [f"the lock's {key} is not 64 lowercase hex: it names no frozen Silo-Bench split"
                for key in ("split_sha256", "sets_sha256") if not _HEX64.fullmatch(str(lock.get(key)))]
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
    ignored = _git(tree, "check-ignore", "-q", f"{paths.SPLITS_REL}/x.json").returncode == 0
    if not ignored:
        problems.append(f"{paths.SPLITS_REL}/ is not git-ignored")
    return [_check("splits: files match splits.lock.json, hashes and sizes; splits/ git-ignored", not problems,
                   "; ".join(problems) or f"Silo-Bench split {lock.get('split_sha256')}")]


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
    split = read_json(lock).get("split_sha256") if lock.is_file() else None
    missing = [what for what, value in (("the lock's split_sha256", split), ("guides_commit", st.get("guides_commit")))
               if not value or value not in text]
    checks.append(_check("preregistration.md holds the Silo-Bench split (split_sha256) and guides_commit",
                         prereg.is_file() and not missing, "missing file" if not prereg.is_file() else
                         ", ".join(missing)))
    return checks


SIM_REPORT = Path(__file__).resolve().parent / "tests" / "sim" / "reports" / "acceptance.json"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b")
_FIGURE = r"\d+(?:\.\d+)?\s*%?"


def _line(text: str, marker: str) -> str | None:
    """The first line of `text` holding `marker`, or None."""
    return next((line for line in text.splitlines() if marker in line), None)


def _filled_after(line: str | None, marker: str) -> str:
    """What follows `marker` on `line`, without blanks, underscores and backticks."""
    if line is None:
        return ""
    return line.split(marker, 1)[1].replace("_", "").replace("`", "").strip()


def preregistration_items(tree: Path, cfg: dict, sim_report: Path = SIM_REPORT) -> list[dict]:
    """Q-E8-1's lines of `preregistration.md` (template `preregistration-template.md`): what the file shows is
    checked; who wrote or signed it is listed as manual."""
    path = tree / order_gate.PREREGISTRATION
    if not path.is_file():
        return [_check("preregistration.md holds the items of Q-E8-1", False, f"{order_gate.PREREGISTRATION} is missing")]
    text = path.read_text(encoding="utf-8", errors="replace")
    checks = []
    commit = _filled_after(_line(text, "Analysis-code commit"), ":")
    checks.append(_check("preregistration.md: the analysis-code commit (finalists.py) is filled",
                         bool(_COMMIT.fullmatch(commit.split()[0])) if commit else False, commit or "empty"))
    for what, needles in (("the XP-13 remedy", ("XP-13", "fewer than 2 never-passed tasks", "no rounds")),
                          ("the XP-19 branch", ("XP-19", "no evolved version goes to TEST")),
                          ("the one rule for unscored trials (XP-26)", ("XP-26", "no scored attempt"))):
        missing = [n for n in needles if n not in text]
        checks.append(_check(f"preregistration.md states {what}", not missing, f"missing {missing}" if missing else ""))
    level = re.search(r"shown by the setup check.*?\):\s*`?(container_open_net|container|host_user)\b", text)
    checks.append(_check("preregistration.md records the isolation_level shown by the setup check", bool(level),
                         level.group(1) if level else "not filled"))
    figures = re.search(rf"Null false accept per scenario:\s*({_FIGURE})\s*/\s*({_FIGURE})\s*/\s*({_FIGURE})", text)
    checks.append(_check("preregistration.md records the E2 null false accept of the three scenarios",
                         bool(figures), " / ".join(figures.groups()) if figures else "not filled"))
    exceeded = None
    if sim_report.is_file():
        exceeded = (json.loads(sim_report.read_text(encoding="utf-8")).get("sim5") or {}).get("exceeded")
    if exceeded is None:
        checks.append(_check("the owner's decision if null false accept exceeded 15% (SIM-5)", None,
                             f"manual: no simulation report at {sim_report.name}; read it and, above 15%, record the "
                             "owner's decision"))
    else:
        decision = _filled_after(_line(text, "the owner's written decision:"), "the owner's written decision:")
        checks.append(_check("the owner's decision if null false accept exceeded 15% (SIM-5)",
                             not exceeded or bool(decision),
                             f"exceeded in {exceeded}: decision {decision or 'missing'}" if exceeded else
                             "not needed: no scenario above 15% in the E2 report"))
    tier = cfg["run"]["tier"]
    chosen = re.search(r"Tier:\s*\*\*(full|pilot)\*\*", text)
    checks.append(_check("preregistration.md records the owner's choice of tier, the run's own",
                         bool(chosen) and chosen.group(1) == tier,
                         f"file {chosen.group(1) if chosen else 'none'}, config {tier}"))
    if tier == "pilot":
        signed = re.search(r"Signed \(owner\):\s*([^_\s][^\n]*?)\s+Date:\s*(\d{4}-\d{2}-\d{2})", text)
        checks.append(_check("the pilot deviation (05 XP-43) is signed and dated", bool(signed),
                             f"{signed.group(1).strip()}, {signed.group(2)}" if signed else "not signed"))
    checks.append(_check("the signatures and the deviation are the owner's own", None,
                         "manual: the owner confirms signature 1, signature 2 and, for the pilot, the deviation"))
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
