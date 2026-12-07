"""`evolve.py setup-check --run setup [--part a|b1|b2|c] [--max-cost-usd X]` (05 section 5; 02 EA-9; 06 WE7.2,
WE7.3, WE7.6, WE8.5; 07 Q-E7-2, Q-E7-3, Q-E7-6, Q-E8-5).

The setup check proves the pipeline, not a candidate. It is its own run, the folder `runs/setup`
(`run.kind: setup`), created first with `evolve.py init --run setup --config loop/configs/setup.yaml`. Each part's
outcome is recorded in `runs/setup/host/setup-check.json` (`order_gate.SETUP_RECORD`): `parts.<part>` is the last
attempt, `history` every attempt. The order gates of `noise` and `run` read it (`loop/order_gate.py`).

- Part (a), free: whole rounds with `backend: fake` and `proposer.kind: fake` in a temporary tree and run folders
  (`FakeTree`: a stand-in kernel for the tree's lock, this arm's base `v000-silo-base`, the fixture-20 dataset),
  each `evolve.py` command a subprocess of this harness: the scenario `six_rounds` twice (flagged; rejected at stage
  0, 1 and 3; void; flagged from a non-base parent; byte-identical decision.json, history.md and tasks/index.md, 01
  AC-E1), one round rejected at stage 2, the layout check of Q-E3-1, and the scenario `every_state` killed once in
  each state of 02 section 4 and resumed, ending in the same archive and ledger as the uninterrupted run (01 AC-E3).
  No money is spent and no Silo-Bench checkout is needed.
- Part (b1), paid: the agent's dry run (E-12): one real proposer session in the real exported workspace (E4's
  `workspace.create`, the dry run's own id) with the dry-run task (`docs/PRDs/evolver-silo/dry-run-task.md`: add one
  rule to `rulebook.py`), `v001-example` made from the base `v000-silo-base` by this arm's `new_version.sh`, the
  host's stage 0 check of the child (Silo-Bench's validators and one free scripted team run, through the bridge; at
  most one repair turn), one real team run on one task of `setup-3`. Files under `runs/setup/host/dry-run/`; costs in
  the setup run's ledger (candidate `dry-run`); not a candidate.
- Part (b2), paid: the 2-pass noise run on `setup-3` and one round through the normal loop (`run_noise`,
  `run_rounds`); the setup run skips the fresh pass (02 section 4) and its `stop.max_rounds` is 1.
- Part (c) is refused by the Silo-Bench Evolver: it canaries the comparison rulebooks (`c-hand`, `c-star`,
  `c-open`), forum versions of the rules Evolver; this arm tests only the winner and the base
  (docs/PRDs/evolver-silo/PLAN.md).

Without `--part`: a, b1, b2 in order, stopping at the first failure (EA-9).

The paid parts check their preconditions first and exit 2 naming every one that is missing (among them, on every
backend but `fake`, the Silo-Bench checkout with its bridge, where stage 0's check and the team runs are made); then
their money: the
planned reserve of the part (session and trial fallbacks, EA-22) must fit both the setup run's money left and
`--max-cost-usd` when given, else exit 3 before anything is started (`--max-cost-usd 0` is the free way to reach
this boundary). Exit codes: 0 the part passed; 1 it ran and failed (the record says why), or a crash; 2 usage,
environment or a missing precondition; 3 the money; 4 a hold of the loop.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from loop import digest, hashes, order_gate, paths, workspace
from loop import select as selection
from loop.archive import money, read_json, utc_now, write_json_atomic, write_text_atomic

EVOLVER = paths.OWN
LOOP = EVOLVER / "loop"
EVOLVE_PY = LOOP / "evolve.py"
CONTRACT_FIXTURES = paths.contracts() / "fixtures"  # shared (phase 1's)
LOOP_FIXTURES = LOOP / "tests" / "fixtures"
SCENARIOS = LOOP / "fake" / "scenarios"
SETUP_CONFIG = LOOP / "configs" / "setup.yaml"
DRY_RUN_TASK = Path("docs/PRDs/evolver-silo/dry-run-task.md")
BASE_VERSION = workspace.BASE_VERSION  # v000-silo-base: c000 of every run of this arm (PLAN.md section 2)
DRY_RUN_PARENT, DRY_RUN_CHILD = BASE_VERSION, "v001-example"  # the parent: c000's version name (the base)
# What a workspace exports from the tree at the guides commit besides the guides (`workspace.GUIDE_EXPORTS`): this
# arm's `new_version.sh`, the modules it imports and `silo/check_version.py`; part (a)'s tree holds copies.
ARM_EXPORTS = tuple(rel for rel in workspace.GUIDE_EXPORTS if rel != str(paths.GUIDES_REL))
REFERENCE_HASH = "tests/reference_hash.py"  # in the contracts: what the exported `loop/hashes.py` loads
PART_C_REFUSED = ("part (c) is refused by the Silo-Bench Evolver: it canaries the comparison rulebooks (c-hand, "
                  "c-star, c-open), forum versions of the rules Evolver; the Silo-Bench Evolver tests only the "
                  "winner and the base (docs/PRDs/evolver-silo/PLAN.md)")
# The fake proposer's `good` patch adds this rule and its check plan expects it to block (loop/fake/proposer.py);
# part (a)'s scenarios show that signature (loop/fake/backend.py `activate_summary`).
ACTIVATION = {"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 1}
DRY_RUN_ID = "dry-run"  # the dry run's "candidate" in the ledger: it is not a candidate of the archive
SMOKE_CHECK = "stage 0's check (Silo-Bench's validators and the scripted smoke) exits 0 after at most one repair turn"
REPORT_CHECK = "out/dry-run-report.md written (what the guides lacked, WE7.5)"
SETUP_SECTIONS = ("run", "datasets", "noise", "stop", "budget")  # the keys 02 section 5.1 prints for the setup run
BAD_VOIDS = ("void:workspace_failed", "void:proposer_failed", "void:evidence_modified")  # 05 section 5 (b2)
OK, FAILED, ENV, CAP, HOLD = 0, 1, 2, 3, 4
SCENARIO_ENV = "DECORUM_FAKE_SCENARIO"
# The stage of each rejection code of 03 section 9 (stage 2's conditions and stage 3's are decided in `decide`, so the
# decision's `stage` does not tell them apart; the code does).
REJECT_STAGE = {**{c: 0 for c in selection.STAGE0_CODES},
                "canary_rule_error": 1, "canary_no_activation": 1, "full_rule_errors": 2, "below_parent_mean": 2,
                "no_qualifying_fix": 2, "too_many_losses": 2, "fix_not_repeated": 3, "loss_repeated": 3}
SIX_ROUNDS_OUTCOMES = {"c001": "flagged", "c002": "rejected:leak_task_id", "c003": "rejected:canary_no_activation",
                       "c004": "rejected:fix_not_repeated", "c005": "void:treatment_unscored", "c006": "flagged"}
_ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
_PLACEHOLDER = re.compile(r"^<.*>$")


class SetupCheckError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ================================================================================================= the record
def record_part(run_dir: Path, part: str, entry: dict) -> dict:
    """Write one attempt of `part` into `host/setup-check.json`: `parts.<part>` and `history`."""
    path = Path(run_dir) / order_gate.SETUP_RECORD
    record = read_json(path) if path.is_file() else {"schema_version": 1, "parts": {}, "history": []}
    entry = {"part": part, **entry}
    record["parts"][part] = entry
    record["history"].append(entry)
    write_json_atomic(path, record)
    return entry


def _entry(tree: Path, cfg: dict, checks: list[dict], **extra) -> dict:
    """A record entry: pass when every check passed; where and on what it ran."""
    from loop.backend import git_head

    lock = order_gate._locked_kernel(tree)
    return {"passed": bool(checks) and all(c["pass"] for c in checks), "at": utc_now(),
            "backend": cfg.get("backend"), "proposer_kind": (cfg.get("proposer") or {}).get("kind"),
            "harness_commit": git_head(tree), "kernel_sha256": lock, "checks": checks, **extra}


def _check(name: str, ok: bool, detail: str = "") -> dict:
    return {"check": name, "pass": bool(ok), "detail": detail}


# ============================================================================================ part (a): free
def _clean_env(**extra: str) -> dict[str, str]:
    """This process's environment without any model key or order-gate switch, plus `extra`."""
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != order_gate.FORCE_ENV}
    env.update(PYTHONDONTWRITEBYTECODE="1", **extra)
    return env


_BASELINE_COMMIT = re.compile(r'"baseline_commit": "[0-9a-f]{40}"')


def normalise(text: str) -> str:
    """Timestamps, and the id of the workspace's one commit, which carries the time it was made (EA-47 step 5)."""
    return _BASELINE_COMMIT.sub('"baseline_commit": "<commit>"', _ISO_TIME.sub("<TIME>", text))


def snapshot(run_dir: Path) -> dict[str, str]:
    """Every file of a run outside `host/` (raw call output, logs, fingerprints) and the run lock, timestamps
    normalised: what a killed and resumed run must reproduce byte for byte (07 Q-E1-4)."""
    files = {}
    for path in sorted(run_dir.rglob("*")):
        rel = path.relative_to(run_dir)
        if path.is_file() and rel.parts[0] != "host" and rel.name != ".lock":
            files[str(rel)] = normalise(path.read_text(errors="replace"))
    return files


class FakeTree:
    """A temporary git checkout holding what a run of this arm reads, with stand-ins: a stand-in kernel and prompts
    (no trial of this arm runs the kernel; their `hash kernel` is the tree's lock, PLAN.md decision 4), a
    `kernel.lock` naming that hash and the lock commit, what a workspace exports (02 EA-47, `loop/workspace.py`: a
    stand-in `cli.md` and the contracts' reference hash at the lock commit; this arm's `new_version.sh`, the modules
    it imports and `silo/check_version.py`, copies of this checkout's, and a stand-in of the guides), the fixture-20
    dataset as the three splits, and this arm's base `v000-silo-base` (a copy: no rules, every pair connected). Runs
    are made under `decorum/evolver_silo/runs/` and driven by `evolve.py` subprocesses."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.tree = self.root / "tree"
        self.dataset = read_json(LOOP_FIXTURES / "datasets" / "fixture-20.json")
        decorum = self.tree / "decorum"
        (decorum / "kernel" / "src").mkdir(parents=True)
        (decorum / "kernel" / "src" / "main.ts").write_text("// stand-in kernel of setup-check part (a)\n")
        (decorum / "kernel" / "package.json").write_text("{}\n")
        (decorum / "kernel" / "package-lock.json").write_text("{}\n")
        (decorum / "prompts").mkdir()
        (decorum / "prompts" / "manager.md").write_text("stand-in prompt\n")
        evolver = paths.shared(self.tree)  # phase 1's files, shared with the rules Evolver
        (evolver / "contracts" / "tests").mkdir(parents=True)  # what a workspace exports at the lock commit (EA-47)
        (evolver / "contracts" / "cli.md").write_text("# CLI contracts (stand-in of setup-check part (a))\n")
        shutil.copy2(paths.contracts() / REFERENCE_HASH, evolver / "contracts" / REFERENCE_HASH)
        for rel in ARM_EXPORTS:  # the arm's new_version.sh and what it imports; the validator command
            (self.tree / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(paths.TREE / rel, self.tree / rel)
        splits = paths.splits(self.tree)  # this clone's own
        splits.mkdir(parents=True)
        for name in ("evolve-20", "validation-20", "test-30"):
            shutil.copy(LOOP_FIXTURES / "datasets" / "fixture-20.json", splits / f"{name}.json")
        shutil.copytree(paths.versions() / BASE_VERSION, paths.versions(self.tree) / BASE_VERSION)
        git = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        ident = ["-c", "user.name=setup-check", "-c", "user.email=setup-check@example.invalid",
                 "-c", "commit.gpgsign=false"]

        def commit(message: str) -> str:
            subprocess.run(["git", *ident, "-C", str(self.tree), "add", "-A"], check=True, env=git)
            subprocess.run(["git", *ident, "-C", str(self.tree), "commit", "-q", "-m", message], check=True, env=git)
            return subprocess.run(["git", "-C", str(self.tree), "rev-parse", "HEAD"], check=True, env=git,
                                  capture_output=True, text=True).stdout.strip()

        subprocess.run(["git", "init", "-q", "-b", "main", str(self.tree)], check=True, env=git)
        lock_commit = commit("setup-check part (a): the locked paths")
        guides = self.tree / paths.GUIDES_REL  # this arm's guides, what a workspace exports at the guides commit
        guides.mkdir(parents=True)  # (EA-43): HEAD at `init`
        (guides / "README.md").write_text("# Silo-Bench guides (stand-in of setup-check part (a))\n")
        lock = read_json(CONTRACT_FIXTURES / "kernel.lock")
        lock["kernel_sha256"] = hashes.hash_kernel(decorum)
        lock["commit"] = lock_commit
        (evolver / "kernel.lock").write_text(json.dumps(lock, indent=2) + "\n")
        commit("setup-check part (a): guides and kernel.lock")

    @property
    def tasks(self) -> list[str]:
        return list(self.dataset["tasks"])

    def run_dir(self, run: str) -> Path:
        return paths.runs(self.tree) / run

    def config(self, **sections) -> dict:
        """`loop/config.yaml` on the fakes: backend and proposer fake, host lock and workspaces in the temporary
        folder; `sections` overlay keys of a section."""
        cfg = yaml.safe_load((LOOP / "config.yaml").read_text(encoding="utf-8"))
        cfg["backend"] = "fake"
        cfg["proposer"].update(kind="fake", model="fake-proposer", container_image="none", api_host="none")
        cfg["eval"]["lock_path"] = str(self.root / "host-lock" / "evaluate.lock")
        cfg["workspace"]["root"] = str(self.root / "workspaces")
        for section, values in sections.items():
            cfg[section] = {**cfg.get(section, {}), **values}
        return cfg

    def evolve(self, run: str, command: str, *args: str, scenario: Path) -> subprocess.CompletedProcess:
        argv = [sys.executable, str(EVOLVE_PY), command, "--run", str(self.run_dir(run)), *args]
        env = _clean_env(**{SCENARIO_ENV: str(scenario), "SWEPRO_DIR": str(LOOP_FIXTURES / "swebench-pro")})
        return subprocess.run(argv, capture_output=True, text=True, env=env, cwd=self.root)

    def write(self, name: str, data: dict) -> Path:
        path = self.root / "files" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False))
        return path

    def start(self, run: str, cfg: dict, scenario: dict) -> tuple[Path, list[dict]]:
        """`init` and `noise` of a run; returns its scenario file and the failures."""
        cfg_path, scen_path = self.write(f"{run}.config.yaml", cfg), self.write(f"{run}.scenario.yaml", scenario)
        failures = []
        for command, extra in (("init", ["--config", str(cfg_path)]), ("noise", [])):
            done = self.evolve(run, command, *extra, scenario=scen_path)
            if done.returncode != 0:
                failures.append({"run": run, "command": command, "exit": done.returncode,
                                 "stderr": done.stderr[-1500:]})
                break
        return scen_path, failures

    def clone(self, source: str, run: str) -> None:
        shutil.copytree(self.run_dir(source), self.run_dir(run))

    def decision(self, run: str, cid: str) -> dict | None:
        path = self.run_dir(run) / "candidates" / cid / "decision.json"
        return read_json(path) if path.is_file() else None


def _base_scenario(tasks: list[str]) -> dict:
    """The base never passes the first two tasks and always passes the others; a child passes everything with the
    plan's behaviour signature (its added rule blocks a finalize once: the fake proposer's `good` check plan), as
    the E1 tests' default scenario."""
    return {"seed": 7, "label": "faux",
            "versions": {"*": {"activation": ACTIVATION},
                         BASE_VERSION: {"activation": {**ACTIVATION, "count": 0},
                                        "tasks": {t: {"rewards": [0, 0, 0, 0, 0]} for t in tasks[:2]}}}}


def kill_points() -> list[str]:
    """One kill per state of 02 section 4: before the state's marker, so the state is entered again; for `select`
    and `propose` after it (a kill before their marker voids the candidate by the crash table, which the E1 tests
    cover, while AC-E3 asks for the archive of the uninterrupted run)."""
    from loop import evolve

    return [f"{s}:{'after' if s in ('select', 'propose') else 'before'}_marker" for s in evolve.STATES]


def part_a(work: Path, *, say=print) -> list[dict]:
    """The checks of part (a) in the temporary folder `work` (05 section 5; 07 Q-E7-2)."""

    fake = FakeTree(work)
    checks: list[dict] = []
    say("setup-check (a): six_rounds, twice")
    six = yaml.safe_load((SCENARIOS / "six_rounds.yaml").read_text(encoding="utf-8"))
    six_cfg = fake.config(stop={"max_rounds": 6}, noise={"passes": 5})
    six_runs = []
    for run in ("six-first", "six-second"):
        scen, failures = fake.start(run, six_cfg, six)
        if not failures:
            done = fake.evolve(run, "run", scenario=scen)
            if done.returncode != 0:
                failures.append({"run": run, "command": "run", "exit": done.returncode, "stderr": done.stderr[-1500:]})
        checks.append(_check(f"{run}: init, noise and six rounds exit 0", not failures, json.dumps(failures)))
        six_runs.append(run)
    outcomes = {c: (fake.decision("six-first", c) or {}).get("outcome") for c in SIX_ROUNDS_OUTCOMES}
    checks.append(_check("six_rounds outcomes as scripted (flagged, rejected, void, flagged from c001)",
                         outcomes == SIX_ROUNDS_OUTCOMES, json.dumps(outcomes)))
    same = _same_evidence(fake.run_dir("six-first"), fake.run_dir("six-second"))
    checks.append(_check("same seed: decision.json, history.md, tasks/index.md byte-identical (AC-E1)", not same,
                         "; ".join(same[:10])))
    layout = digest.check_layout(fake.run_dir("six-first"))
    checks.append(_check("evidence layout of 02 section 2.2 (Q-E3-1)", not layout, "; ".join(layout[:10])))

    say("setup-check (a): a round rejected at stage 2")
    stage2 = _base_scenario(fake.tasks)
    stage2["versions"]["v001-r1"] = {"p_pass": 0, "tasks": {t: {"p_pass": 1} for t in fake.tasks[:2]}}
    scen, failures = fake.start("stage2", fake.config(stop={"max_rounds": 1}, noise={"passes": 2}), stage2)
    if not failures:
        fake.evolve("stage2", "run", scenario=scen)
    decision = fake.decision("stage2", "c001") or {}
    checks.append(_check("a round rejected at stage 2", not failures and _reject_stage(decision.get("outcome")) == 2,
        f"{decision.get('outcome')} in {decision.get('stage')}; {json.dumps(failures)}"))

    decisions = [d for d in (fake.decision(r, c) for r in ("six-first", "stage2") for c in SIX_ROUNDS_OUTCOMES) if d]
    rejected = {_reject_stage(d["outcome"]) for d in decisions}
    kinds = {d["outcome"].split(":")[0] for d in decisions}
    checks.append(_check("flagged, rejected at each of stages 0 to 3, and void (AC-E1)",
                         rejected >= {0, 1, 2, 3} and kinds >= {"flagged", "rejected", "void"},
                         f"rejected at stages {sorted(s for s in rejected if s is not None)}; outcomes {sorted(kinds)}"))

    say("setup-check (a): every_state, killed once in each state and resumed")
    every = yaml.safe_load((SCENARIOS / "every_state.yaml").read_text(encoding="utf-8"))
    every_cfg = fake.config(stop={"max_rounds": 12}, noise={"passes": 2})
    scen, failures = fake.start("every-template", every_cfg, every)
    checks.append(_check("every_state: init and noise exit 0", not failures, json.dumps(failures)))
    if failures:
        return checks
    fake.clone("every-template", "every-baseline")
    baseline = fake.evolve("every-baseline", "run", scenario=scen)
    base_snap = snapshot(fake.run_dir("every-baseline"))
    base_spend = read_json(fake.run_dir("every-baseline") / "spend.json")["total_usd"]
    base_calls = _lines(fake.run_dir("every-baseline") / "host" / "fingerprints.jsonl")
    for point in kill_points():
        run = "kill-" + re.sub(r"[^a-z0-9]+", "-", point)
        fake.clone("every-template", run)
        killed = fake.evolve(run, "run", scenario=fake.write(f"{run}.kill.yaml", {**every, "kill_host_at": point}))
        resumed = fake.evolve(run, "run", scenario=scen)
        problems = []
        if killed.returncode != -9:
            problems.append(f"the kill at {point} did not happen (exit {killed.returncode})")
        if resumed.returncode != baseline.returncode:
            problems.append(f"resumed run exit {resumed.returncode}, uninterrupted {baseline.returncode}: "
                            f"{resumed.stderr[-500:]}")
        snap = snapshot(fake.run_dir(run))
        if snap != base_snap:
            differ = sorted(k for k in set(snap) | set(base_snap) if snap.get(k) != base_snap.get(k))
            problems.append(f"archive differs from the uninterrupted run: {', '.join(differ[:5])}")
        if read_json(fake.run_dir(run) / "spend.json")["total_usd"] != base_spend:
            problems.append("spend.json total differs from the uninterrupted run")
        if _lines(fake.run_dir(run) / "host" / "fingerprints.jsonl") != base_calls:
            problems.append("an evaluate.sh call was repeated")
        checks.append(_check(f"kill at {point} and resume: same archive and ledger (AC-E3)", not problems,
                             "; ".join(problems)))
    runs = sorted(p for p in fake.run_dir("x").parent.iterdir() if (p / "config.yaml").is_file())
    kinds = {(c["backend"], c["proposer"]["kind"]) for c in (yaml.safe_load((p / "config.yaml").read_text())
                                                              for p in runs)}
    spent = sum(read_json(p / "spend.json")["total_usd"] for p in runs)
    checks.append(_check("only the fake backend and the fake proposer ran (real cost 0)", kinds == {("fake", "fake")},
                         f"{len(runs)} runs; fake ledger total ${spent:.2f}; real cost $0"))
    return checks


def _reject_stage(outcome: str | None) -> int | None:
    return REJECT_STAGE.get(outcome.split(":", 1)[1]) if outcome and outcome.startswith("rejected:") else None


def _lines(path: Path) -> int:
    return len(path.read_text().splitlines()) if path.exists() else 0


def _same_evidence(a: Path, b: Path) -> list[str]:
    """The decision.json, history.md and tasks/index.md files that differ between two runs (timestamps and run
    folder names normalised)."""
    def files(run: Path) -> dict[str, str]:
        found = {"history.md": run / "history.md"}
        for p in sorted(run.glob("candidates/*/decision.json")) + sorted(run.glob("candidates/*/tasks/index.md")):
            found[str(p.relative_to(run))] = p
        return {k: normalise(p.read_text(errors="replace")).replace(run.name, "<run>") if p.exists() else None
                for k, p in found.items()}

    fa, fb = files(a), files(b)
    return sorted(k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k) or fa.get(k) is None)


# ======================================================================================== preconditions
def _placeholders(cfg: dict) -> list[str]:
    """The proposer keys still holding a placeholder (02 section 5.1: model, prices, image, API host); a fake
    proposer needs none of them."""
    proposer = cfg.get("proposer") or {}
    if proposer.get("kind") == "fake":
        return []
    empty = [f"proposer.{k}" for k in ("model", "container_image", "api_host")
             if not proposer.get(k) or _PLACEHOLDER.match(str(proposer.get(k)))]
    if not proposer.get("prices") or proposer.get("model") not in (proposer.get("prices") or {}):
        empty.append("proposer.prices (no entry for proposer.model)")
    return empty


def dry_run_task(tree: Path) -> str:
    """The `TASK.md` text of the dry run: the text after the first horizontal rule of `dry-run-task.md` (up to a
    second rule, if any), placeholders unfilled."""
    path = tree / DRY_RUN_TASK
    lines = path.read_text(encoding="utf-8").splitlines()
    rules = [i for i, line in enumerate(lines) if line.strip() == "---"]
    if not rules:
        raise ValueError(f"{DRY_RUN_TASK} has no horizontal rule before the task text")
    end = rules[1] if len(rules) > 1 else len(lines)
    text = "\n".join(lines[rules[0] + 1:end]).strip() + "\n"
    if not text.strip():
        raise ValueError(f"{DRY_RUN_TASK} holds no task text after its rule")
    return text


def render_dry_run_task(tree: Path, cfg: dict) -> str:
    return (dry_run_task(tree).replace("{timeout_min}", str(int(cfg["proposer"]["timeout_sec"]) // 60))
            .replace("{child_version}", DRY_RUN_CHILD).replace("{parent_version}", DRY_RUN_PARENT))


def printed_setup_sections() -> dict:
    """The sections of `loop/configs/setup.yaml` that 02 section 5.1 prints for the setup run."""
    printed = yaml.safe_load(SETUP_CONFIG.read_text(encoding="utf-8")) if SETUP_CONFIG.is_file() else {}
    return {k: printed.get(k) for k in SETUP_SECTIONS}


def silo_bench_problems(environ=os.environ) -> list[str]:
    """The Silo-Bench checkout with its bridge (`paths.silo_bench_dir`: `SILO_BENCH_DIR`, else the folder this
    repository was cloned into), where stage 0's check of a version and every team run are made: empty when it is
    there. Its Python is not started here; a check that cannot start it stops the run as the host's environment."""
    try:
        paths.silo_bench_dir(environ)
    except paths.SiloBenchMissing as e:
        return [f"the Silo-Bench checkout: {e}"]
    return []


def preconditions(tree: Path, cfg: dict, part: str) -> list[str]:
    """What part `part` (b1, b2 or c) needs before it may spend anything; empty when everything holds."""
    if part == "c":
        return [PART_C_REFUSED]
    problems = order_gate.tag_problems(tree)
    script = paths.new_version_sh(tree)  # this arm's own (a Silo version is not a kernel version folder)
    if not script.is_file() or not os.access(script, os.X_OK):
        problems.append(f"{paths.NEW_VERSION_SH_REL} is missing or not executable")
    if not paths.kernel_lock(tree).is_file():  # phase 1's, the tree's lock (PLAN.md decision 4)
        problems.append(f"{paths.KERNEL_LOCK_REL} is missing")
    problems += [f"{key} is not filled in the setup run's config.yaml" for key in _placeholders(cfg)]
    backend = cfg.get("backend")
    if backend != "fake":  # stage 0's check (every real backend) and the team runs are made in the checkout
        problems += silo_bench_problems()
    if part in ("b1", "b2"):
        problems += order_gate.part_problems(tree, "a")
    if part == "b1":
        try:
            dry_run_task(tree)
        except (OSError, ValueError) as e:
            problems.append(f"the dry-run task text: {e}")
    if part == "b2":
        problems += order_gate.part_problems(tree, "b1", backend)
        if not SETUP_CONFIG.is_file():
            problems.append(f"{SETUP_CONFIG.relative_to(EVOLVER.parents[1])} is missing")
        else:
            printed = yaml.safe_load(SETUP_CONFIG.read_text(encoding="utf-8"))
            differ = [s for s in SETUP_SECTIONS if cfg.get(s) != printed.get(s)]
            if differ:
                problems.append(f"the setup run's {', '.join(differ)} differ from loop/configs/setup.yaml "
                                "(02 section 5.1)")
    split = paths.splits(tree) / f"{(cfg.get('datasets') or {}).get('evolve')}.json"
    if not split.is_file():
        problems.append(f"the setup dataset {split.relative_to(tree)} is missing")
    return problems


def reserve(cfg: dict, part: str, n_tasks: int, n_rulebooks: int = 0) -> float:
    """The planned money of a part at the fallback costs (EA-22): b1 one session and one trial; b2 the noise run
    and one round's reserve; c three trials per rulebook."""
    from loop import evolve

    trial = cfg["eval"]["fallback_trial_cost_usd"]
    if part == "b1":
        return money(cfg["proposer"]["fallback_cost_usd"] + trial)
    if part == "b2":
        return money(cfg["noise"]["passes"] * n_tasks * trial + evolve.round_reserve(cfg, n_tasks))
    return money(n_rulebooks * 3 * trial)


def _admit(part: str, need: float, left: float, ceiling: float | None) -> float:
    """The money the part may use; exit 3 when its reserve does not fit."""
    limit = left if ceiling is None else min(left, ceiling)
    if limit < need:
        why = f"--max-cost-usd {ceiling}" if ceiling is not None and ceiling < left else f"money left ${left:.2f}"
        raise SetupCheckError(CAP, f"part ({part}) plans ${need:.2f} at the fallback costs; {why} does not cover it "
                                   "(EA-22); nothing was started")
    return limit


# ============================================================================================ paid parts
def _host_copy(ctx, folder: Path, version: Path, parent: Path | None) -> Path:
    """The host's own copy of a version for stage 0's smoke (EA-54), with its parent beside it."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copytree(version, folder / version.name)
    if parent is not None:
        shutil.copytree(parent, folder / parent.name)
    (folder / "tmp").mkdir()
    return folder / version.name


def _gate(ctx, folder: Path, version: Path, name: str, parent: Path | None):
    copy_dir = _host_copy(ctx, folder, version, parent)
    if copy_dir.name != name:
        copy_dir = copy_dir.rename(copy_dir.with_name(name))
    for _ in range(2):  # 02 section 6.2: exit 2 is run once more
        check = ctx.backend.check(copy_dir, folder, {"TMPDIR": str(folder / "tmp")})
        if check.exit_code != 2:
            return check
    return check


def _charge_session(ctx, bucket: str, log: Path, result: dict) -> float:
    """EA-23 as in the loop (`evolve._run_turn`): a launch failure (EA-32 h) is charged only the cost its log
    holds, and records nothing without one; any other session falls back to `proposer.fallback_cost_usd`."""
    if result.get("launch_failed"):
        if result.get("cost_usd") is None:
            return 0.0
        cost = (result["cost_usd"], result.get("cost_source") or "cli")
    else:
        cost = (result["cost_usd"], result.get("cost_source") or "cli") if (result.get("cost_usd") or 0) > 0 else \
            ctx.proposer.parse_cost(log)
    if cost is None:
        cost = (ctx.config["proposer"]["fallback_cost_usd"], "estimate")
    ctx.archive.charge({"id": f"{DRY_RUN_ID}:{bucket}:1", "bucket": bucket, "candidate": DRY_RUN_ID,
                        "usd": cost[0], "source": cost[1], "trials": 0, "estimated_trials": 0,
                        "ref": str(log.relative_to(ctx.run_dir))})
    return float(cost[0])


def _trials(result) -> list[dict]:
    return [t for e in (result.results or {}).get("attempts", []) for t in e.get("trials", [])]


def _evaluate(ctx, candidate: str, version: Path, out: Path, tasks: tuple[str, ...], cap: float):
    """One `evaluate.sh` call charged to the setup run's ledger as `<candidate>:canary:<n>`."""
    from loop import evolve
    from loop.backend import EvalRequest

    req = EvalRequest(version_dir=version, dataset=ctx.dataset["path"], out=out, bucket="canary", candidate=candidate,
                      concurrency=min(len(tasks), ctx.config["eval"]["concurrency_small"]), max_cost_usd=cap,
                      version_sha256=hashes.hash_version(version), tasks=tasks,
                      resume=(out / "results.json").exists(), models_baseline=tuple(ctx.state()["models_baseline"]))
    result = ctx.backend.evaluate(req)
    trials = evolve._trials_of(result.results) if result.results is not None else None
    if trials:
        evolve._charge_trials(ctx, candidate, req, trials, result.results.get("backend"), final=True)
    ctx.log.event("call", candidate=candidate, state="setup-check", command=" ".join(ctx.backend.command(req)),
                  exit_code=result.exit_code, timed_out=result.timed_out, out=str(out.relative_to(ctx.run_dir)),
                  status=result.status, problem=result.problem)
    return result


def _trial_checks(result, n: int, what: str) -> list[dict]:
    trials = _trials(result)
    bad = [f"{t['task']}: {t['validity']}, {t['rule_errors']} rule errors" for t in trials
           if t.get("validity") != "valid" or t.get("rule_errors")]
    return [_check(f"{what}: the call finished complete, unlocked false", result.status == "complete" and
                   not (result.results or {}).get("unlocked"), f"status {result.status}, problem {result.problem}"),
            _check(f"{what}: {n} trial(s), each valid with zero rule errors", len(trials) == n and not bad,
                   "; ".join(bad) or f"{len(trials)} trials")]


def part_b1(ctx, ceiling: float | None) -> list[dict]:
    """The agent's dry run (05 section 5 (b1); E-12; 07 Q-E7-3), in the real exported workspace of E4
    (`workspace.create` with the dry run's own id, EA-47): the isolation level measured and refused as before a
    round (EA-48), the dry-run `TASK.md` (add one rule to `rulebook.py`), the session (the fake, or E4's), the host's
    stage 0 check of the child (`backend.check`: Silo-Bench's validators and the scripted smoke through the bridge),
    at most one repair turn handed its `check-result.json` (EP-35), the diff guard (EA-32 e), the snapshot of the
    child, one team run."""
    from dataclasses import replace

    from loop import evolve
    from loop import proposer as proposer_lib

    cfg, tree = ctx.config, ctx.tree
    dry = ctx.archive.host_dir / DRY_RUN_ID
    if dry.exists():
        raise SetupCheckError(ENV, f"{dry.relative_to(ctx.run_dir)} holds an earlier dry run; move it aside to run "
                                   "(b1) again (a paid session is never repeated by itself)")
    left = money(ctx.state()["run_cap_usd"] - ctx.archive.spent())
    limit = _admit("b1", reserve(cfg, "b1", 1), left, ceiling)
    level = evolve.isolation(ctx, DRY_RUN_ID)
    task = render_dry_run_task(tree, cfg)
    write_text_atomic(dry / "TASK.md", task)
    checks = []

    def new_version(parent: str, name: str, dest: Path, cwd: Path) -> None:
        if ctx.backend.new_version(parent, name, dest, cwd) != 0:
            raise workspace.WorkspaceError(f"new_version.sh {parent} {name} failed")

    try:  # no evidence: the dry run precedes the noise run
        ws = workspace.create(evolve.sources(ctx), DRY_RUN_ID, parent_name=DRY_RUN_PARENT,
                              parent_dir=ctx.archive.version_dir("c000"), base_dir=ctx.archive.version_dir("c000"),
                              child_name=DRY_RUN_CHILD, history=dry / "no-history.md", finished=[], task_text=task,
                              link_evidence=ctx.proposer.link_evidence(level), new_version=new_version)
    except workspace.WorkspaceError as e:
        checks.append(_check(f"new_version.sh made {DRY_RUN_CHILD} from {DRY_RUN_PARENT}", False, str(e)))
        return checks
    checks.append(_check(f"new_version.sh made {DRY_RUN_CHILD} from {DRY_RUN_PARENT}", True))
    before = workspace.evidence_digest(ws)
    write_json_atomic(dry / "evidence-digest.json", before)
    parent = dry / DRY_RUN_PARENT  # the parent beside the host's copy of the child (EA-54)
    shutil.copytree(ctx.archive.version_dir("c000"), parent)
    # `treatment` names the task of the one trial (the fake proposer fills its patch from it); E4's session reads
    # the rendered TASK.md (`task`). The dry run precedes the noise run: its session is not refused for the phase.
    trial_task = ctx.dataset["tasks"][0]
    context = {"candidate": DRY_RUN_ID, "round": 1, "parent": DRY_RUN_PARENT, "child": DRY_RUN_CHILD,
               "treatment": [trial_task], "repos": {t: m["repo"] for t, m in ctx.dataset["task_meta"].items()},
               "never": [], "dry_run": True, "task": task}
    launch = proposer_lib.Launch(level=level, log=dry / "session-1.jsonl", phase="rounds",
                                 trial_env_file=evolve._trial_env_file(ctx))
    try:
        result = ctx.proposer.run(ws, context, launch)
    except (proposer_lib.EnvironmentRefused, proposer_lib.SessionRefused) as e:
        workspace.remove(ws)
        raise SetupCheckError(ENV, f"the dry-run session was refused before it started: {e}") from e
    spent = _charge_session(ctx, "proposer", launch.log, result)
    ctx.log.event("session", candidate=DRY_RUN_ID, state="setup-check", log=str(launch.log.relative_to(ctx.run_dir)),
                  exit_code=result["exit_code"], timed_out=result["timed_out"], launch_failed=result["launch_failed"],
                  isolation_level=result["isolation_level"])
    checks.append(_check("the session ran inside its timeout", not result["launch_failed"] and not result["timed_out"],
                         f"exit {result['exit_code']}"))
    report = workspace.read_regular(ws.out / "dry-run-report.md", workspace.MAX_OUTPUT_BYTES) \
        if workspace.is_real_dir(ws.out) else None
    if report is not None:
        (dry / "dry-run-report.md").write_bytes(report)
    checks.append(_check(REPORT_CHECK, report is not None))
    child = dry / DRY_RUN_CHILD
    try:
        workspace.snapshot(ws, child)
    except workspace.WorkspaceError as e:  # the session replaced the child folder: nothing to gate or try
        workspace.remove(ws)
        checks.append(_check("the child folder can be archived", False, str(e)))
        return checks
    gate = _gate(ctx, dry / "check-1", child, DRY_RUN_CHILD, parent)
    turns = 1
    check_result = dry / "check-1" / "check-result.json"
    if gate.exit_code != 0 and not result["launch_failed"] and check_result.is_file():  # one repair turn (EP-35)
        repaired = ctx.proposer.repair(ws, context, replace(launch, log=dry / "session-2.jsonl"), result["session_id"],
                                       check_result)
        spent += _charge_session(ctx, "repair", dry / "session-2.jsonl", repaired)
        turns = 2
        try:
            workspace.snapshot(ws, child)
        except workspace.WorkspaceError as e:
            workspace.remove(ws)
            checks.append(_check("the child folder can be archived", False, str(e)))
            return checks
        gate = _gate(ctx, dry / "check-2", child, DRY_RUN_CHILD, parent)
    checks.append(_check(SMOKE_CHECK, gate.exit_code == 0, f"exit {gate.exit_code} after {turns} turn(s)"))
    guard = workspace.diff_guard(ws, before)
    write_json_atomic(dry / "diff-guard.json", guard)
    checks.append(_check("no change outside the child folder and out/", not guard,
                         "; ".join(f"{f['code']}: {f['file']}" for f in guard[:10])))
    write_text_atomic(dry / "workspace.diff", workspace.workspace_diff(ws))
    if gate.exit_code == 0:
        cap = min(cfg["budget"]["stage_caps_usd"]["canary"], max(0.0, limit - spent))
        trial = _evaluate(ctx, DRY_RUN_ID, child, dry / "eval" / "trial-1", (trial_task,), money(cap))
        checks += _trial_checks(trial, 1, f"one trial of {DRY_RUN_CHILD} on {trial_task}")
    if not cfg["workspace"]["keep"]:
        workspace.remove(ws)
    return checks


def part_b2(ctx, ceiling: float | None) -> list[dict]:
    """The capped real round (05 section 5 (b2); 07 Q-E7-6): the noise run and one round of the normal loop."""
    from loop import evolve

    cfg, n = ctx.config, len(ctx.dataset["tasks"])
    left = money(ctx.state()["run_cap_usd"] - ctx.archive.spent())
    already = ctx.archive.spent(("noise",) + evolve.ROUND_BUCKETS)
    _admit("b2", money(reserve(cfg, "b2", n) - already), left, ceiling)
    if not (ctx.run_dir / "task_classes.json").exists():
        ctx.archive.update_state(phase="noise")
        try:
            evolve.run_noise(ctx)
        except evolve.Exit as e:
            if e.code != HOLD or not _only_small_dataset_health(ctx):
                raise
            _release_small_dataset_hold(ctx)
    ctx.archive.update_state(phase="rounds")
    evolve._startup(ctx)
    code = evolve.run_rounds(ctx, None)
    return b2_checks(ctx, code)


def _only_small_dataset_health(ctx) -> bool:
    """A setup run has 3 tasks (1 expected to pass): its `always_tasks` health check (at least 5, XP-13) can never
    hold. That failure alone is expected and does not stop the setup check."""
    classes = read_json(ctx.run_dir / "task_classes.json") if (ctx.run_dir / "task_classes.json").exists() else None
    hold = ctx.state()["hold"]
    if classes is None or hold is None or hold["reason"] != "noise_health":
        return False
    failed = [c["check"] for c in classes["health"]["checks"] if not c["pass"]]
    return ctx.config["run"]["kind"] == "setup" and failed == ["always_tasks"]


def _release_small_dataset_hold(ctx) -> None:
    hold = ctx.state()["hold"]
    reason = "setup run on setup-3: the main run's always_tasks minimum (05 XP-13) cannot hold on 3 tasks"
    released = {**hold, "released_at": utc_now(), "release_reason": reason}
    ctx.archive.update_state(hold=None, holds_released=ctx.state()["holds_released"] + [released])
    ctx.log.event("hold_released", level="warning", reason=hold["reason"], release_reason=reason)
    ctx.log.say(f"hold {hold['reason']} released: {reason}")


def b2_checks(ctx, code: int) -> list[dict]:
    """The pass criteria of (b2) the host can read from the setup run (05 section 5)."""
    from loop import audit

    checks = [_check("the round ended without a pause or crash", code in (OK,), f"exit {code}")]
    metas = [m for m in ctx.archive.all() if m["id"] != "c000"]
    if not metas:
        return checks + [_check("one round was started", False, "no candidate")]
    meta = metas[-1]
    decision = ctx.archive.decision(meta["id"]) or {}
    outcome = decision.get("outcome")
    checks.append(_check("the round ended in a recorded outcome other than workspace_failed, proposer_failed, "
                         "evidence_modified", outcome is not None and outcome not in BAD_VOIDS, str(outcome)))
    level = meta.get("isolation_level")
    checks.append(_check("meta.json records isolation_level: container", level == "container", str(level)))
    result1 = ctx.archive.host_dir / meta["id"] / "proposer" / "result-1.json"
    source = read_json(result1).get("cost_source") if result1.is_file() else None
    checks.append(_check("the session's cost came from its log, not the fallback", source in ("cli", "tokens"),
                         str(source)))
    checks.append(_check("stage 0 wrote check-result.json",
                         (ctx.archive.candidates_dir / meta["id"] / "stage0" / "check-result.json").is_file()))
    fresh = list(ctx.archive.host_dir.glob("*/eval/fresh-*"))
    checks.append(_check("no fresh pass was run", not fresh, ", ".join(str(p) for p in fresh)))
    calls = sorted(ctx.archive.host_dir.glob("*/eval/*/results.json"))
    broken = [str(p.parent.relative_to(ctx.run_dir)) for p in calls
              if not read_json(p).get("complete") or read_json(p).get("unlocked")]
    checks.append(_check("every evaluate.sh call finished complete with unlocked false", calls and not broken,
                         ", ".join(broken)))
    log = ctx.archive.host_dir / "evolve.log"
    events = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    resumed = [e for e in events if e.get("event") == "call" and "/canary-" in str(e.get("out"))
               and "--resume" in str(e.get("command"))]
    checks.append(_check("the host was killed once during the canary and resumed (operator)", bool(resumed),
                         "a canary call with --resume in evolve.log" if resumed else "no resumed canary call"))
    layout = digest.check_layout(ctx.run_dir)
    checks.append(_check("evidence matches the layout of 02 section 2.2", not layout, "; ".join(layout[:5])))
    ledger = audit.ledger_problems(ctx.run_dir)
    spent = ctx.archive.spent()
    checks.append(_check("spend.json equals the sum of the calls' costs", not ledger, "; ".join(ledger[:5])))
    checks.append(_check(f"spend at most ${ctx.config['budget']['run_usd']}",
                         spent <= ctx.config["budget"]["run_usd"], f"${spent:.2f}"))
    return checks


def part_c(ctx, ceiling: float | None) -> tuple[list[dict], dict]:
    """The comparison canaries of the rules Evolver (05 XP-42): refused on the Silo-Bench surface."""
    raise SetupCheckError(ENV, PART_C_REFUSED)


# ================================================================================================ command
def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--part", choices=("a", "b1", "b2", "c"),
                        help="one part; without it a, b1, b2 in order, stopping at the first failure (c is refused: "
                             "the Silo-Bench Evolver has no comparison rulebooks)")
    parser.add_argument("--max-cost-usd", type=float, dest="max_cost_usd",
                        help="a ceiling for the paid parts; below the part's planned reserve it exits 3 before "
                             "anything starts")
    parser.add_argument("--keep", action="store_true", help="part (a): keep the temporary folder")


def _setup_archive(arg: str):
    from loop import evolve

    archive = evolve._existing_archive(arg)
    cfg = archive.config()
    if cfg["run"]["kind"] != "setup" or archive.run_dir.name != order_gate.SETUP_RUN:
        raise SetupCheckError(ENV, f"the setup check runs in the run folder runs/{order_gate.SETUP_RUN} with "
                                   "run.kind: setup (05 section 5)")
    return archive


def run_part(args: argparse.Namespace, part: str, *, say=print) -> int:
    from loop import evolve

    archive = _setup_archive(args.run)
    tree = evolve._tree(archive.run_dir)
    cfg = archive.config()
    if part == "a":
        with evolve._run_lock(archive.run_dir):
            work = Path(tempfile.mkdtemp(prefix="decorum-setup-check-a-"))
            try:
                checks = part_a(work, say=say)
            finally:
                if not getattr(args, "keep", False):
                    shutil.rmtree(work, ignore_errors=True)
            entry = record_part(archive.run_dir, "a", _entry(tree, cfg, checks, temporary=str(work)))
    else:
        if args.max_cost_usd is not None and not (args.max_cost_usd >= 0):
            raise SetupCheckError(ENV, f"--max-cost-usd {args.max_cost_usd} is not an amount of 0 or more")
        missing = preconditions(tree, cfg, part)
        if missing:
            raise SetupCheckError(ENV, f"part ({part}) cannot start: " + "; ".join(missing))
        with evolve._session(args.run) as ctx:
            extra = {}
            if part == "b1":
                checks = part_b1(ctx, args.max_cost_usd)
            elif part == "b2":
                checks = part_b2(ctx, args.max_cost_usd)
            else:
                checks, frozen = part_c(ctx, args.max_cost_usd)
                extra = {"hash_version": frozen}
            entry = record_part(ctx.run_dir, part, _entry(tree, cfg, checks, spend_usd=ctx.archive.spent(), **extra))
    for c in entry["checks"]:
        say(f"  [{'pass' if c['pass'] else 'FAIL'}] {c['check']}" + (f": {c['detail']}" if c["detail"] and
                                                                    not c["pass"] else ""))
    say(f"setup-check part ({part}): {'passed' if entry['passed'] else 'FAILED'} "
        f"(recorded in runs/{order_gate.SETUP_RUN}/{order_gate.SETUP_RECORD})")
    return OK if entry["passed"] else FAILED


def cmd_setup_check(args: argparse.Namespace) -> int:
    """EA-9 `setup-check --run setup [--part a|b1|b2|c] [--max-cost-usd X]`."""
    from loop import evolve

    parts = [args.part] if args.part else ["a", "b1", "b2"]
    try:
        for part in parts:
            code = run_part(args, part)
            if code != OK:
                return code
        return OK
    except SetupCheckError as e:
        print(f"evolve.py setup-check: {e.message}", file=sys.stderr)
        return e.code
    except evolve.Exit as e:
        if e.message:
            print(f"evolve.py setup-check: {e.message}", file=sys.stderr)
        return e.code
