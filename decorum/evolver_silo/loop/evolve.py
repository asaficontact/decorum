"""`evolve.py`: the Evolver's command line and the round as a state machine (02 sections 3, 4 and 7; 06 E1).

Commands, each with `--run <id>` (an id under `decorum/evolver_silo/runs/`, or the path of a run folder, which must be
`<tree>/decorum/evolver_silo/runs/<id>`; the tree the run uses is the checkout that holds that folder):

    init --run <id> [--config f]     create the run, freeze its configuration, seed c000 (EA-4, EA-9, EA-33)
    noise --run <id>                 the noise run: noise.passes separate one-pass calls (EA-49), then
                                     task_classes.json and the health checks (05 XP-13)
    run --run <id> [--rounds n]      the rounds; always resumes (EA-14); `--retest <cNNN>` (explore runs): the first
                                     round re-tests a void candidate's proposal, without a proposer session
    status --run <id>                EA-38
    raise-cap --run <id> --usd X --reason "..."     EA-50
    release-hold --run <id> --reason "..."          EA-46
    readjudicate <cNNN> --run <id>   EA-8: decide again from disk and print any difference; never rewrites
    promote <cNNN> --run <id>        02 section 10: commit a flagged version on evolver/main after the rounds
    finalists | test | report --run <id>            05 sections 8 to 16 (`loop/finalists.py`)

Exit codes (EA-9): 0 stopped normally; 1 crash; 2 usage or environment; 3 stopped by a cap; 4 paused by a hold.

`run.kind` is `main` (the preregistered experiment), `setup` (05 section 5) or `explore` (the owner's exploration
runs): an explore run needs only `datasets.evolve`, which may be a dataset file path (`dataset_file.resolve`); it is
never order-gated, keeps no reserve for finalists and test, refuses `finalists`, `test` and `report`, and only
`run --rounds n` (with the caps, `STOP` and the holds) limits its rounds: `stop.max_rounds` and
`stop.max_full_passes` are ignored. Any run may set `trials` (the trial models and thinking levels passed to
`evaluate.sh`, `proposer_lib.trial_env`) and `proposer.allow_shared_trial_key`.

The decisions of a round are taken behind a narrow seam, `Decisions` (below), answered by `select.py` and
`gates.py` through `loop/decisions.py`. The proposer is the other seam (`Proposer`). Both, and the backend, are
made in `_make_context`: `backend: fake` is `loop/fake/backend.py`; `local` and `faux` run the tree's
`evaluate.sh` (`backend.EvaluateShBackend`, 06 WE5.7); this arm has no Prime backend. `proposer.kind: fake` is
`loop/fake/proposer.py`; `claude_code` is E4's `proposer.py` session (`ClaudeCodeProposer`). Either proposer works in a real exported
workspace built by E4's `workspace.py` (EA-47). On every real backend stage 0's check is Silo-Bench's
(`python -m src.decorum_bridge check`: the rulebook and wiring validators, then one free scripted team run) and
`new_version.sh` is this arm's script (`backend.ScriptCommands`, 06 WE7.1); phase 1's `check.sh` is never run. Only
`backend: fake` keeps their fakes (`loop.fake.backend.FakeCommands`). Trials run in the run's `eval.mode`, `silo`
(docs/PRDs/evolver-silo/PLAN.md).
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import dataclasses
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

import yaml

from loop import (audit, dataset_file, decisions, digest, explore_settings, finalists, gates, handover, hashes,
                  order_gate,
                  paths, preflight, promote, setup_check, workspace)
from loop import proposer as proposer_lib
from loop.archive import (ROUND_BUCKETS, Archive, call_number, money, read_json, trial_cost, utc_now,
                          write_json_atomic, write_text_atomic)
from loop.backend import (Backend, CheckResult, EvalRequest, EvalResult, EvaluateShBackend, ScriptCommands,
                          eval_mode, git_head)

EVOLVER = paths.OWN
DEFAULT_CONFIG = EVOLVER / "loop" / "config.yaml"
# The version `c000` is copied from (`run.base_version`, relative to the tree): the Silo base, no rules and every
# pair of agents connected (docs/PRDs/evolver-silo/PLAN.md section 2), kept outside decorum/versions/.
DEFAULT_BASE_VERSION = "decorum/evolver_silo/versions/v000-silo-base"
MODES = ("silo",)  # eval.mode: every trial of this arm is one Silo-Bench team run
ARMS = tuple(gates.ARMS)  # surface.arm: rules (rulebook.py), topology (wiring.json) or both
OK, CRASH, ENV, CAP, HOLD = 0, 1, 2, 3, 4
STATES = ("select", "propose", "stage0", "repair", "canary", "full", "parent_rerun", "confirm", "decide", "fresh",
          "record")
BEFORE_DECIDE = STATES[:STATES.index("decide")]
COST_KEYS = ROUND_BUCKETS + ("total",)
STAGE_CAPS = ("canary", "full", "sentinel", "parent_rerun", "confirm", "fresh", "noise")
CONFIG_KEYS = {
    "run": ("slug", "seed", "kind", "tier"),
    "datasets": ("evolve",),
    "eval": ("concurrency_full", "concurrency_sentinel", "concurrency_small", "concurrency_total", "retry_infra",
             "abort_after_invalid", "trial_margin_sec", "fallback_trial_cost_usd", "lock_path"),
    "proposer": ("kind", "fallback_cost_usd", "isolation_level", "isolation_accepted", "timeout_sec"),
    "limits": ("changed_lines", "version_bytes"),
    "gates": ("sentinels_treatment", "sentinels_always"),
    "budget": ("run_usd", "rounds_usd", "stage_caps_usd"),
    "stop": ("max_full_passes", "max_rounds"),
    "noise": ("passes",),
    "workspace": ("root", "keep"),
}
MAIN_RUN_KEYS = {"datasets": ("validation", "test"), "finalists": ("top_k", "validation_passes"),
                 "test": ("attempts", "arms", "optional_arms")}
RUN_KINDS = ("main", "setup", "explore")  # explore: the owner's exploration runs, outside the preregistered protocol
RAISE_CAP_CEILING = 10  # EA-50: `raise-cap` refuses a cap above 10 x budget.run_usd (a raise cannot be undone)
REAL_PROPOSER_KEYS = ("cli", "model", "key_env", "repair_timeout_sec", "prices", "max_usd_per_min", "container_image",
                      "api_host")
ISOLATION_LEVELS = ("container", "container_open_net", "host_user")
RUN_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


class Exit(Exception):
    """Ends a command with an exit code of EA-9 and a message for standard error."""

    def __init__(self, code: int, message: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message


class Decisions(Protocol):
    """The decision points of a round (03), answered by `select.py` and `gates.py` (`loop/decisions.py`).

    Every method reads the run folder as it stands and is deterministic: re-entering a state after a crash asks
    again and gets the same answer. A call's trials are read from the attempts collected from its out folder.
    """

    def select_parent(self, round_number: int) -> dict | None:
        """SEL-1 to SEL-6: `{parent, selection, s_snapshot}`; None when no flagged version has a never task."""

    def stage0(self, cid: str, inputs: "Stage0Context") -> dict:
        """G0.1 to G0.9 on one try: `{findings, size, repair, outcome}` (`gates.Stage0Result`): findings
        `{id, code, message, file, line, key}` in G0 order; `size` is `meta.size` (None when not measured);
        `repair` gives the one repair turn; `outcome` is the `rejected:<code>` when the candidate is rejected."""

    def canary_plan(self, cid: str) -> dict:
        """PRES-1: `{preservation_task, preservation_fallback, tasks}` (`meta.canary` without form and
        activation)."""

    def canary(self, cid: str) -> dict:
        """G1.2 to G1.5 on the collected canary trials: `{outcome, findings, activation, form}`; outcome None
        continues."""

    def pick_sentinels(self, cid: str) -> tuple[list[str], list[str], int]:
        """SENT-1 to SENT-3: (treatment sentinels, always sentinels, the parent's new sentinel cursor)."""

    def full(self, cid: str) -> dict:
        """G2.3 to G2.6 on the collected stage 2 trials: `{outcome, sentinel}`: outcome None continues;
        `sentinel` is `meta.sentinel`, whose `trigger` sets the hold `sentinel_drift` and starts the re-run."""

    def parent_rerun(self, cid: str) -> str | None:
        """G2.7: an outcome, or None to continue."""

    def confirm_record(self, cid: str) -> dict:
        """G3.1, G3.2: `meta.confirm` `{tasks, skipped, retry_tasks}` on the D-snapshot."""

    def confirm_retry(self, cid: str) -> list[str]:
        """G3.3: the tasks still unscored after the confirmation call, retried once."""

    def decide(self, cid: str, host_void: tuple[str, str] | None = None) -> dict:
        """`decision.json` (02 section 5.5) without `decided_at`, for every end of a round: ACC-1 to ACC-4, an
        early end at a gate, or a void the host raised (`host_void` = (reason, state))."""

    def score(self, cid: str) -> str:
        """SC-2, as `status` prints it."""


@dataclass(frozen=True)
class Stage0Context:
    """What one stage 0 try has to look at (the fields of E2's `gates.Stage0Inputs` that only the host knows).
    `proposal` and `plan` are the bytes of `proposal.md` and `check_plan.json` (None when absent);
    `changed_paths` is the workspace's change set under `repo/`, relative to it, tracked and untracked (None
    when its baseline is gone); `gate` is the host's stage 0 check (Silo-Bench's validators and scripted smoke,
    G0.6, EA-54); `guard` holds the records of
    `workspace.diff_guard` that `changed_paths` does not already say (links and special files, `.git` names, a
    changed parent copy, a tree too large to walk: G0.2; entries a version folder does not hold: G0.4)."""

    try_number: int
    child_name: str
    proposal: bytes | None
    plan: bytes | None
    changed_paths: list[str] | None
    parent_dir: Path
    child_dir: Path
    parent_sha256: str
    child_sha256: str
    gate: CheckResult
    guard: tuple = ()


class Proposer(Protocol):
    """The proposer session (02 section 9.2; E4's `proposer.py`), on a workspace built by `workspace.create`. A
    session returns the fields of `result-N.json` (02 section 5.11) except `log`; `cost_usd` is None when no cost
    could be parsed (the host charges the fallback, EA-23) or, with `launch_failed`, when the log holds none (no
    spend entry, EA-32 h). `context` is what the fake needs besides `TASK.md`; `launch.log` is the session log,
    which exists from the session's start."""

    def run(self, ws: workspace.Workspace, context: dict, launch: proposer_lib.Launch) -> dict: ...

    def repair(self, ws: workspace.Workspace, context: dict, launch: proposer_lib.Launch, session_id: str,
               check_result: Path) -> dict: ...

    def parse_cost(self, log: Path) -> tuple[float, str] | None: ...

    def measure_isolation(self, run_id: str) -> str: ...

    def link_evidence(self, level: str) -> bool: ...

    def cleanup(self, ws: workspace.Workspace) -> bool: ...


class ClaudeCodeProposer:
    """`proposer.kind: claude_code`: E4's session (`proposer.py`) behind the `Proposer` seam. The level is
    measured by `probe_isolation` before each paid state (EA-48); the evidence is hard-linked only for a container
    session, which mounts it read-only (EA-47 step 6); a lost session's container is removed by name (EA-14)."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.docker_error: str | None = None  # Docker's last error when the last probe found no usable Docker

    def measure_isolation(self, run_id: str) -> str:
        level = proposer_lib.probe_isolation(self.cfg, run_id)
        self.docker_error = proposer_lib.last_probe_problem() if level == "host_user" else None
        return level

    def link_evidence(self, level: str) -> bool:
        return level != "host_user"

    def cleanup(self, ws: workspace.Workspace) -> bool:
        return proposer_lib.cleanup(ws)

    def run(self, ws: workspace.Workspace, context: dict, launch: proposer_lib.Launch) -> dict:
        return _session_fields(proposer_lib.run(ws, self.cfg, launch))

    def repair(self, ws: workspace.Workspace, context: dict, launch: proposer_lib.Launch, session_id: str,
               check_result: Path) -> dict:
        return _session_fields(proposer_lib.repair(ws, self.cfg, launch, session_id, check_result))

    def parse_cost(self, log: Path) -> tuple[float, str] | None:
        """A session the host lost did not finish: the fallback is a floor (EA-23)."""
        return proposer_lib.parse_cost(log, self.cfg)


def _session_fields(result: proposer_lib.ProposerResult) -> dict:
    fields = dataclasses.asdict(result)
    fields.pop("log")
    return fields


class Log:
    """`host/evolve.log`, one JSON object per line (EA-36), and the one-line transitions on standard output.
    Subprocess output and environment values never reach it (EA-37)."""

    def __init__(self, archive: Archive):
        self.archive = archive
        self.path = archive.host_dir / "evolve.log"

    def event(self, event: str, *, level: str = "info", candidate: str | None = None, state: str | None = None,
              **fields) -> None:
        st = self.archive.state()
        line = {"at": utc_now(), "level": level, "run": st["run_id"], "round": st["round"], "candidate": candidate,
                "state": state, "event": event, **fields}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    @staticmethod
    def say(text: str) -> None:
        print(text, flush=True)


@dataclass
class Ctx:
    run_dir: Path
    tree: Path
    archive: Archive
    config: dict
    dataset: dict  # path, name, hash, ref, tasks, task_meta of the EVOLVE split
    backend: Backend
    proposer: Proposer
    decisions: Decisions
    log: Log

    def state(self) -> dict:
        return self.archive.state()


@dataclass(frozen=True)
class CallSpec:
    """One `evaluate.sh` call of a state: its bucket (which also names the out folder `<bucket>-<n>`), the
    version it runs (`owner`), its tasks (None: the whole split) and flags."""

    bucket: str
    n: int
    owner: str
    tasks: tuple[str, ...] | None
    concurrency: int
    abort_after_invalid: int | None
    attempts: int = 1  # `--attempts`: N for an explore run's full pass (`explore_settings`), else 1


# ---------------------------------------------------------------------------------------------- money
def stage_reserve(cfg: dict, bucket: str, trials: int) -> float:
    """EA-22: what a paid state must find available: its planned trials times `eval.fallback_trial_cost_usd`,
    or `proposer.fallback_cost_usd` for a proposer session. There is no fixed-dollar reserve (D1)."""
    if bucket in ("proposer", "repair"):
        return money(cfg["proposer"]["fallback_cost_usd"])
    return money(trials * cfg["eval"]["fallback_trial_cost_usd"])


def round_reserve(cfg: dict, n_tasks: int, full_attempts: int = 1, canary: bool = True,
                  confirm: bool = True) -> float:
    """EA-22: the proposer fallback plus the planned trials of one round up to its decision: canary 3, full pass,
    sentinels, confirmation 3 (31 trials and $56.50 with the defaults). An explore run counts its settings in force
    (`explore_settings`): a full pass of `full_attempts` x the tasks, no canary when it is off, and no confirmation
    when `full_attempts` is 2 or more (`confirm` false, the overnight round shape, `round_shape`)."""
    sentinels = cfg["gates"]["sentinels_treatment"] + cfg["gates"]["sentinels_always"]
    trials = (3 if canary else 0) + n_tasks * full_attempts + sentinels + (3 if confirm else 0)
    return money(cfg["proposer"]["fallback_cost_usd"] + stage_reserve(cfg, "full", trials))


def reserved_final_usd(cfg: dict, n_validation: int, n_test: int) -> float:
    """EA-50: the money kept for VALIDATION and TEST, at the fallback trial cost: (top_k + 1) finalists x
    validation passes x the validation split, plus each main arm's attempts and each optional arm's one attempt
    over the test split. A setup or explore run keeps nothing (it refuses `finalists` and `test`)."""
    if cfg["run"]["kind"] != "main":
        return 0.0
    validation = (cfg["finalists"]["top_k"] + 1) * cfg["finalists"]["validation_passes"] * n_validation
    test = (len(cfg["test"]["arms"]) * cfg["test"]["attempts"] + len(cfg["test"]["optional_arms"])) * n_test
    return stage_reserve(cfg, "validation", validation + test)


def arm_caps(left: float, arm_cap: float, arms: int) -> list[float]:
    """EA-41: the `--max-cost-usd` of each arm of a VALIDATION or TEST window, in start order: the smaller of the
    arm cap and the money left (less the caps already granted) divided by the arms not yet started."""
    caps = []
    for i in range(arms):
        caps.append(_floor(min(arm_cap, (left - sum(caps)) / (arms - i))))
    return caps


def money_left(ctx: Ctx, *, rounds: bool) -> float:
    """EA-26 (with EA-50): the run cap less the ledger total and the reserve for finalists and test; for a round
    also at most what is left of `budget.rounds_usd`."""
    st, spend = ctx.state(), ctx.archive.spend()
    left = st["run_cap_usd"] - spend["total_usd"] - spend["reserved_final_usd"]
    if rounds:
        left = min(left, ctx.config["budget"]["rounds_usd"] - ctx.archive.spent(ROUND_BUCKETS))
    return money(left)


def admit(ctx: Ctx, bucket: str, trials: int, already_spent: float = 0.0) -> float | None:
    """EA-22: the money a paid state may use, or None when it is below the state's reserve. `already_spent` is
    what a resumed call already charged, which stays available to it."""
    left = money(money_left(ctx, rounds=bucket != "noise") + already_spent)
    return left if left >= stage_reserve(ctx.config, bucket, trials) else None


def _floor(usd: float) -> float:
    """Dollars rounded down to 4 decimals, so a cap never exceeds the money it is cut from."""
    return max(0.0, math.floor(round(usd * 10_000, 6)) / 10_000)


def _call_cap(ctx: Ctx, bucket: str, left: float, already_spent: float, attempts: int = 1) -> float:
    """The `--max-cost-usd` of a call (EA-22 table, EA-49): the smaller of its stage cap and the money left. A call
    of `attempts` N (an explore run's full pass) has N times its stage cap: the cap is per pass of the tasks."""
    caps = ctx.config["budget"]["stage_caps_usd"]
    cap = min(caps["full" if bucket == "noise" else bucket] * attempts, left)
    if bucket == "noise":
        cap = min(cap, caps["noise"] - ctx.archive.spent("noise") + already_spent)
    return _floor(cap)


# ------------------------------------------------------------------------------------------ holds, stops
def set_hold(ctx: Ctx, reason: str, detail: str) -> None:
    """EA-46: set `state.hold` unless a hold is already set. The seam E2's drift trigger calls with
    `sentinel_drift`."""
    if ctx.state()["hold"] is not None:
        return
    ctx.archive.update_state(hold={"reason": reason, "at": utc_now(), "detail": detail})
    ctx.log.event("hold_set", level="warning", reason=reason, detail=detail)
    ctx.log.say(f"hold set: {reason}: {detail}")


def _stop(ctx: Ctx, reason: str) -> None:
    ctx.archive.update_state(stop={"reason": reason, "at": utc_now()})
    ctx.log.event("stop", reason=reason)
    ctx.log.say(f"stop: {reason}")


def _stop_exit(reason: str) -> int:
    return CAP if reason == "budget" else OK


def explore_settings_now(ctx: Ctx) -> dict | None:
    """The explore settings in force for the next round (`host/explore/settings.json`); None outside explore runs."""
    return explore_settings.read(ctx.run_dir) if ctx.config["run"]["kind"] == "explore" else None


def round_settings(ctx: Ctx, cid: str) -> dict:
    """The explore settings `cid`'s round started with (`meta.explore`; the defaults outside explore runs)."""
    return explore_settings.of_meta(ctx.archive.get(cid))


def round_shape(meta: dict) -> dict:
    """How a round runs its sentinels and its confirmation (`meta.round_shape`, written when the round starts):
    `{sentinels: gate | monitor, confirm: bool}`. Main and setup runs, and explore rounds started before the overnight
    round shape, have none: their sentinels gate (G2.6, G2.7: a drift trigger sets the hold `sentinel_drift` and
    re-runs the parent) and they confirm (G3.1 to G3.3). An explore round started now (owner decision, 2026-12-02):
    its sentinels only monitor (the trigger is recorded and shown, never a hold or a re-run), and it confirms only
    at `full_attempts` 1 (with N >= 2 attempts per task the decision judges the N attempts)."""
    return {"sentinels": "gate", "confirm": True, "split_full": False, **(meta.get("round_shape") or {})}


def explore_round_shape(settings: dict) -> dict:
    """The `round_shape` of an explore round started with `settings` (`explore_settings`). `split_full`: its full pass
    of N attempts runs as N parallel one-attempt calls `full-1` .. `full-N` (contracts/cli.md: a call's attempts run
    one after another, so one call of `--attempts N` would wait for each pass's slowest trial before the next)."""
    return {"sentinels": "monitor", "confirm": settings["full_attempts"] < 2, "split_full": settings["full_attempts"] > 1}


def _round_admission(ctx: Ctx) -> float | None:
    left = money_left(ctx, rounds=True)
    settings = explore_settings_now(ctx)
    if settings is None:
        reserve = round_reserve(ctx.config, len(ctx.dataset["tasks"]))
    else:
        reserve = round_reserve(ctx.config, len(ctx.dataset["tasks"]), settings["full_attempts"], settings["canary"],
                                explore_round_shape(settings)["confirm"])
    return left if left >= reserve else None


def should_stop(ctx: Ctx) -> str | None:
    """EA-27, checked before each round: caps, `max_full_passes`, `max_rounds`, a `STOP` file, and two proposer
    launch failures in a row (EA-32 h). SEL-6 is answered by `select_parent`. Rejections never stop the run. An
    explore run ignores `max_full_passes` and `max_rounds`: only `run --rounds n` limits its rounds (with the caps,
    the `STOP` file and the holds as in any run)."""
    st, cfg = ctx.state(), ctx.config
    outcomes = [m["outcome"] for m in ctx.archive.all() if m["id"] != "c000"]
    explore = cfg["run"]["kind"] == "explore"
    if _round_admission(ctx) is None:
        return "budget"
    if not explore and st["full_passes_started"] >= cfg["stop"]["max_full_passes"]:
        return "max_full_passes"
    if not explore and st["round"] >= cfg["stop"]["max_rounds"]:
        return "max_rounds"
    if (ctx.run_dir / "STOP").exists():
        return "stop_file"
    if proposer_lib.proposer_unavailable(outcomes):
        return "proposer_unavailable"
    return None


# --------------------------------------------------------------------------------------------- checks
def _check_kernel(ctx: Ctx) -> None:
    """EA-13: `hash kernel` of the tree equals `state.kernel_sha256` and `kernel.lock` (a relock voids the run)."""
    lock_path = paths.kernel_lock(ctx.tree)
    if not lock_path.exists():
        raise Exit(ENV, f"{lock_path} is missing (EA-39)")
    locked = read_json(lock_path)["kernel_sha256"]
    current = hashes.hash_kernel(ctx.tree / "decorum")
    if not current == locked == ctx.state()["kernel_sha256"]:
        raise Exit(ENV, "the kernel hash differs from the run's or from kernel.lock: a relock voids the run (EA-13)")


def _check_paid(ctx: Ctx, cid: str) -> str:
    """EA-13, before a paid state (or a noise call): the kernel, the archived versions the state runs, no `STOP`
    file, no hold that blocks it (EA-46), and the isolation level (EA-48). A `STOP` file found here pauses before
    the paid call and leaves the round or the noise run resumable; only between rounds is it a stop (EA-27).
    Returns the measured isolation level (the level a session of this state runs at)."""
    _check_kernel(ctx)
    meta = ctx.archive.get(cid)
    for owner in filter(None, (cid, meta["parent"])):
        recorded = ctx.archive.get(owner)["version_sha256"]
        if recorded and hashes.hash_version(ctx.archive.version_dir(owner)) != recorded:
            raise Exit(ENV, f"the archived version of {owner} changed after it was recorded (EA-13)")
    if (ctx.run_dir / "STOP").exists():
        ctx.log.event("paused", candidate=cid, state=meta["stage"], reason="stop_file")
        raise Exit(OK, f"STOP file: paused before a paid call of {cid}; remove it to go on")
    hold = ctx.state()["hold"]
    if hold is not None and hold["reason"] == "model_changed":
        raise Exit(HOLD, f"paused by the hold model_changed ({hold['detail']}); clear it with release-hold")
    return isolation(ctx, cid)


def _preregistration(tree: Path) -> str:
    path = tree / order_gate.PREREGISTRATION
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def isolation(ctx: Ctx, cid: str | None) -> str:
    """EA-48, 06 WE4.7, 07 Q-E4-9: measure the level (`probe_isolation`; with a fake proposer the configured
    level, 02 section 6.5) and refuse it (exit 2, before anything is spent) unless it is `container` or the owner's
    written acceptance covers it (`proposer.isolation_accepted` and the line `isolation_level_accepted: <level>` in
    `preregistration.md`). Rounds on `fake` and `faux` labels are never refused."""
    level = ctx.proposer.measure_isolation(f"{ctx.run_dir.name}-{workspace.owner_key(ctx.run_dir)}")
    reason = proposer_lib.isolation_refusal(level, ctx.config, ctx.backend.label, _preregistration(ctx.tree),
                                            getattr(ctx.proposer, "docker_error", None))
    if reason:
        ctx.log.event("isolation_refused", level="error", candidate=cid, isolation_level=level, reason=reason)
        raise Exit(ENV, f"refused before any paid call: {reason} (EA-48)")
    return level


def _startup(ctx: Ctx) -> None:
    """EA-14, EA-15: a crash in `select` (a candidate folder without `meta.json`, or `state.current` naming a
    folder that was never created) becomes `void:interrupted`, and its id is not reused, but only when nothing
    beyond `select` exists for it (else exit 2); every id below `state.next_candidate` must have its folder; then
    the flagged list and the in-progress candidate must agree with `state.json`."""
    for old in ctx.archive.candidates_dir.glob("c*/.version.old"):  # killed between the two renames of _snapshot
        if not (old.parent / "version").exists():
            old.replace(old.parent / "version")
            ctx.log.event("snapshot_restored", level="warning", candidate=old.parent.name)
    current = ctx.state()["current"]
    if current and not (ctx.archive.candidates_dir / current).is_dir():
        _refuse_if_past_select(ctx, current, "its folder is missing")
        (ctx.archive.candidates_dir / current).mkdir(parents=True)  # killed between state.json and the folder
    for cid in ctx.archive.meta_less_ids():
        _refuse_if_past_select(ctx, cid, "its meta.json is missing")
        # the round of a crash in select is the one state.json counted with it; another orphan's is unknown
        rnd = ctx.state()["round"] if cid == current else None
        if ctx.archive.decision(cid) is None:  # no meta.json, so no parent: the one decision without a D-snapshot
            _write_decision(ctx, cid, {
                "outcome": "void:interrupted", "stage": "select",
                "summary": "Void (interrupted), raised by the host in state select before meta.json was written.",
                "failed_checks": [], "parent": None, "full": None, "conditions": None, "fixes": [],
                "qualifying_fixes": [], "lost": [], "late_losses": [], "confirm": {}, "confirm_signature": {},
                "sentinel": None})
        ctx.archive.create(_new_meta(cid, version_name=_version_name(ctx, cid), round=rnd, stage="done",
                                     status="void", outcome="void:interrupted"))
        if ctx.state()["current"] == cid:
            ctx.archive.update_state(current=None)
    st = ctx.state()
    current = st["current"]
    missing = [f"c{n:03d}" for n in range(int(st["next_candidate"]))
               if not (ctx.archive.candidates_dir / f"c{n:03d}").is_dir()]
    if missing:
        raise Exit(ENV, f"candidate folder(s) {', '.join(missing)} are missing although state.json allocated them "
                        f"(next_candidate {st['next_candidate']}); restore them from a copy of the run (EA-15)")
    metas = ctx.archive.all()
    stray = [m["id"] for m in metas if m["status"] == "in_progress" and m["id"] != current]
    flagged = sorted(m["id"] for m in metas if m["status"] == "flagged" and m["id"] != current)
    if stray or flagged != sorted(f for f in st["flagged"] if f != current):
        raise Exit(ENV, f"meta.json files disagree with state.json (flagged {flagged} against {st['flagged']}, "
                        f"in progress {stray}) (EA-15)")


def _refuse_if_past_select(ctx: Ctx, cid: str, what: str) -> None:
    """EA-14, EA-15: a candidate without its folder or `meta.json` is a crash in `select` only when nothing beyond
    `select` exists for it; its `host/<id>/` folder or a ledger entry shows that it got further, and the run folder
    was damaged: exit 2, nothing rewritten."""
    entries = [e["id"] for e in ctx.archive.spend()["entries"] if e["candidate"] == cid]
    host = (ctx.archive.host_dir / cid).exists()
    if host or entries:
        raise Exit(ENV, f"{cid}: {what}, yet " + ("host/" + cid + "/ exists" if host else "")
                   + (" and " if host and entries else "") + (f"the ledger holds {', '.join(entries)}" if entries else "")
                   + ": it got past select, so this is no select crash; restore the candidate folder (EA-15)")


# ------------------------------------------------------------------------------------------------ calls
def _out(ctx: Ctx, cid: str, spec: CallSpec) -> Path:
    return ctx.archive.host_dir / cid / "eval" / f"{spec.bucket}-{spec.n}"


def _rel(ctx: Ctx, path: Path) -> str:
    return str(path.relative_to(ctx.run_dir))


def _request(ctx: Ctx, cid: str, spec: CallSpec, max_cost: float) -> EvalRequest:
    """The call of `spec`, with `--resume` when its out folder already holds a `results.json` (EA-14), in the run's
    `eval.mode` (`--mode silo`)."""
    out = _out(ctx, cid, spec)
    return EvalRequest(version_dir=ctx.archive.version_dir(spec.owner), dataset=ctx.dataset["path"], out=out,
                       bucket=spec.bucket, candidate=cid, concurrency=spec.concurrency, max_cost_usd=max_cost,
                       version_sha256=ctx.archive.get(spec.owner)["version_sha256"], tasks=spec.tasks,
                       abort_after_invalid=spec.abort_after_invalid, attempts=spec.attempts,
                       resume=(out / "results.json").exists(),
                       models_baseline=tuple(ctx.state()["models_baseline"]), mode=eval_mode(ctx.config))


def _final(ctx: Ctx, cid: str, spec: CallSpec, resume_stopped: bool) -> EvalResult | None:
    """The results of a call that already ended, so a resumed state never calls again: complete, or stopped
    unless `resume_stopped` (a noise call or a fresh retry goes on with `--resume` after a stop)."""
    req = _request(ctx, cid, spec, 0.0)
    if not (req.out / "results.json").exists():
        return None
    prior = ctx.backend.read(req)
    if prior.problem is not None or prior.results is None:
        return None
    if prior.results["complete"] or (prior.results["stopped"] and not resume_stopped):
        return prior
    return None


def _exits_path(out: Path) -> Path:
    """`host/<id>/eval/<stage>-<n>.exits.json`: the failed exits of a call (EA-17), beside its out folder."""
    return out.with_name(out.name + ".exits.json")


def _failed_exits(out: Path, generation: int) -> int:
    """How many runs of this call EXITED with a failure (exit 1, a timeout, unusable results) in the current
    attempt of its state (`generation`: a fresh pass's retry is a new attempt, EA-51). A run the host's kill cut
    short did not exit: the next run continues it and uses no resume of its own."""
    path = _exits_path(out)
    if not path.exists():
        return 0
    record = read_json(path)
    return record["failed"] if record["generation"] == generation else 0


def _note_failed_exit(out: Path, generation: int) -> int:
    failed = _failed_exits(out, generation) + 1
    write_json_atomic(_exits_path(out), {"generation": generation, "failed": failed})
    return failed


def _evaluate_state(ctx: Ctx, cid: str, specs: list[CallSpec], *, resume_stopped: bool = False,
                    generation: int = 0) -> list[EvalResult] | None:
    """Run the calls of one paid state (one, or the two of a stage 2 window) and charge them. Calls that already
    ended are read, not repeated; so is a call that already exited failed twice (the call and its one `--resume`,
    EA-17): it is infra-broken, whether or not the host was killed between those exits and this decision.
    Returns None when the state is not admitted (EA-22)."""
    results: list[EvalResult | None] = [_final(ctx, cid, s, resume_stopped) for s in specs]
    for i, spec in enumerate(specs):
        if results[i] is None and _failed_exits(_out(ctx, cid, spec), generation) >= 2:
            results[i] = ctx.backend.read(_request(ctx, cid, spec, 0.0))
    todo = [i for i, r in enumerate(results) if r is None]
    if todo:
        _check_paid(ctx, cid)
        own = sum(_entry_usd(ctx, cid, specs[i]) for i in todo)
        bucket = specs[todo[0]].bucket
        left = admit(ctx, bucket, sum(_planned(ctx, specs[i]) for i in todo), own)
        if left is None:
            return None
        # each call's cap (its stage cap, N times for a full pass of N attempts); when together they exceed the money
        # left, each gets its share of it in proportion, so the first call never takes all of it and leaves the other
        # call of the window (the parent's sentinels) a cap of 0, which voids the round on the budget (EA-22, EA-29)
        # (explore runs only; main and setup runs keep EA-22's allotment in order, unchanged)
        if ctx.config["run"]["kind"] == "explore":
            wanted = [_call_cap(ctx, specs[i].bucket, left, _entry_usd(ctx, cid, specs[i]), specs[i].attempts)
                      for i in todo]
            scale = min(1.0, left / sum(wanted)) if sum(wanted) > 0 else 1.0
            requests = [_request(ctx, cid, specs[i], _floor(cap * scale)) for i, cap in zip(todo, wanted)]
        else:
            requests = []
            for i in todo:
                cap = _call_cap(ctx, specs[i].bucket, left, _entry_usd(ctx, cid, specs[i]), specs[i].attempts)
                left -= cap
                requests.append(_request(ctx, cid, specs[i], cap))
        for i, result in zip(todo, _launch(ctx, cid, requests, generation)):
            results[i] = result
    for spec, result in zip(specs, results):
        _charge_call(ctx, cid, spec, result)
    for result in results:
        if result.status in ("env_error", "unlocked"):
            raise Exit(ENV, f"{_rel(ctx, result.request.out)}: evaluate.sh "
                            f"{'returned unlocked results (EA-39)' if result.status == 'unlocked' else 'exited 2'}")
    return results


def _launch(ctx: Ctx, cid: str, requests: list[EvalRequest], generation: int = 0) -> list[EvalResult]:
    """Start the calls (two together in one window, EA-29), then give each crashed call one `--resume` call
    (EA-17). A call that fails again is infra-broken; its status stays `crash`. The resume is counted by exits,
    persisted beside the out folder (orchestrator decision): it is used up only when a run EXITS failed, so a host
    kill during a run (first or resume) re-issues the same run, and a killed and restarted state reaches the same
    decision as an uninterrupted one."""
    shown: dict[str, int] = {}

    def progress(req: EvalRequest, results: dict) -> None:
        trials = _trials_of(results)
        _charge_trials(ctx, cid, req, trials, results["backend"], final=False)
        _say_progress(ctx, cid, req, trials, shown)

    if len(requests) == 2:
        results = list(ctx.backend.evaluate_pair(requests[0], requests[1], on_progress=progress))
    elif len(requests) > 2:  # an explore round's split full pass beside its sentinels, or a split base (EA-29 window)
        results = list(ctx.backend.evaluate_window(requests, on_progress=progress))
    else:
        results = [ctx.backend.evaluate(requests[0], on_progress=progress)]
    for i, result in enumerate(results):
        _after_call(ctx, cid, result)
        if result.status == "crash" and _note_failed_exit(result.request.out, generation) < 2:
            retry = replace(result.request, resume=True, models_baseline=tuple(ctx.state()["models_baseline"]))
            results[i] = ctx.backend.evaluate(retry, on_progress=progress)
            _after_call(ctx, cid, results[i])
            if results[i].status == "crash":
                _note_failed_exit(result.request.out, generation)
    return results


def _pct(n: float, d: float) -> str:
    return f"{100 * n / d:.0f}%" if d else "-"


def _say_progress(ctx: Ctx, cid: str, req: EvalRequest, trials: list[dict] | None, shown: dict[str, int]) -> None:
    """One terminal line when a running call has more finished trials than last shown: done of planned, passed of
    done, cost so far. Only a print; nothing is recorded or decided from it."""
    done = len(trials or [])
    key = str(req.out)
    if done == shown.get(key, 0):
        return
    shown[key] = done
    planned = req.attempts * (len(req.tasks) if req.tasks is not None else len(ctx.dataset["tasks"]))
    passed = sum(t.get("outcome") == "passed" for t in trials or [])
    cost = sum(float(t.get("cost_usd") or 0) for t in trials or [])
    ctx.log.say(f"r{ctx.state()['round']} {cid} {req.out.name}: {done}/{planned} done, {passed} passed "
                f"({_pct(passed, done)}), ${cost:.2f} so far")


def _say_scoreboard(ctx: Ctx, cid: str) -> None:
    """One terminal line when a round ends: the child's full pass against its parent on the same tasks, the base,
    the best flagged version so far (scores as `select.score`, the sum of per-task pass rates; in an explore run a
    version's own full pass counts, `decisions.own_full_score`) and the run's spend. A full pass of N attempts per
    task also shows its trials: `c006 18.5/20 (92%; 37/40 trials passed over 2 attempts)`."""
    from loop import select as scoring
    tasks = list(ctx.dataset["tasks"])
    n = len(tasks)
    own_full = decisions.own_full_score(ctx.archive)
    meta, decision = ctx.archive.get(cid), ctx.archive.decision(cid) or {}
    full = decision.get("full") or {}
    attempts = round_settings(ctx, cid)["full_attempts"]
    if full:
        scored = len(full.get("scored") or [])
        total, mean = float(full.get("total") or 0), float(full.get("parent_mean_on_scored") or 0)
        if attempts > 1:
            trials = [a for a in ctx.archive.attempts(cid) if a["stage"] == "full" and a["scored"]]
            passes = sum(map(scoring.passed, trials))
            shown = (f"{total:g}/{scored} ({_pct(total, scored)}; {passes}/{len(trials)} trials passed over "
                     f"{attempts} attempts)")
        else:
            shown = f"{total:g}/{scored} ({_pct(total, scored)})"
        child = f"{cid} {shown} vs parent {meta['parent']} {mean:g}/{scored} ({_pct(mean, scored)})"
    else:
        child = f"{cid} no full pass"
    base = float(scoring.score(ctx.archive.attempts("c000"), tasks, own_full))
    best_id, best = max(((c, float(scoring.score(ctx.archive.attempts(c), tasks, own_full)))
                         for c in ctx.state()["flagged"]),
                        key=lambda x: (x[1], int(x[0][1:])), default=("c000", base))
    outcome = decision.get("outcome", "?")
    spent = ctx.archive.spent()
    sentinels = sentinel_phrase(meta)
    ctx.log.say(f"round {meta['round']}: {child}, {outcome} | base {base:g}/{n} ({_pct(base, n)}) | best so far "
                f"{best_id} {best:g}/{n} ({_pct(best, n)}) | spent ${spent:.2f}"
                + (f" | {sentinels}" if sentinels else ""))


def sentinel_phrase(meta: dict) -> str | None:
    """The sentinels of a round whose sentinels only monitor (`round_shape`), in a few words for the scoreboard:
    `sentinels ok`, `drift: flips` or `sentinels: none scored`; None for a round without them."""
    sent = meta.get("sentinel")
    if not sent or round_shape(meta)["sentinels"] != "monitor":
        return None
    if sent.get("trigger"):
        return f"drift: {sent['trigger']}"
    return "sentinels ok" if sent.get("scored") else "sentinels: none scored"


def _after_call(ctx: Ctx, cid: str, result: EvalResult) -> None:
    """Log the call (EA-36) and act on its fingerprint (EA-46): the first returned model ids become
    `state.models_baseline`; a later change sets the hold `model_changed`. The fingerprint's `model_changed` is
    `backend.models_changed`, the run's one rule: ids within the baseline and within what the call requested are no
    change (a short canary whose members never spoke returns only the manager's id); a new id is."""
    fp = result.fingerprint
    seconds = (datetime.fromisoformat(result.ended_at) - datetime.fromisoformat(result.started_at)).total_seconds()
    ctx.log.event("call", candidate=cid, state=ctx.archive.get(cid)["stage"],
                  command=" ".join(ctx.backend.command(result.request)), exit_code=result.exit_code,
                  timed_out=result.timed_out, seconds=seconds, out=fp["out"], status=result.status,
                  problem=result.problem)
    baseline = ctx.state()["models_baseline"]
    if not baseline and fp["models_returned"]:
        ctx.archive.update_state(models_baseline=fp["models_returned"])
    elif fp["model_changed"]:
        set_hold(ctx, "model_changed", f"{fp['out']} returned {fp['models_returned']}, baseline {baseline}")


def _planned(ctx: Ctx, spec: CallSpec) -> int:
    return spec.attempts * (len(spec.tasks) if spec.tasks is not None else len(ctx.dataset["tasks"]))


def _entry_id(cid: str, bucket: str, n: int) -> str:
    return f"{cid}:{bucket}:{n}"


def _entry_usd(ctx: Ctx, cid: str, spec: CallSpec) -> float:
    entry_id = _entry_id(cid, spec.bucket, spec.n)
    return sum(e["usd"] for e in ctx.archive.spend()["entries"] if e["id"] == entry_id)


def _charge_call(ctx: Ctx, cid: str, spec: CallSpec, result: EvalResult) -> None:
    """The final ledger entry of a call. Results the loop refuses to use (another hash, a broken schema) still
    show money spent: their trials are charged as they read, the fallback for a cost that cannot be read; a
    `results.json` that cannot be read at all is charged the call's planned trials at the fallback (EA-25). A
    call that left no `results.json` launched nothing (`contracts/cli.md` 5.3)."""
    path = result.request.out / "results.json"
    shown = result.results
    if shown is None and path.exists():
        try:
            shown = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            shown = {}
    if shown is None:
        return
    trials = _trials_of(shown)
    if trials is None:
        trials = [{"cost_usd": None}] * _planned(ctx, spec)
    _charge_trials(ctx, cid, result.request, trials, shown.get("backend"), final=True)


def _trials_of(results: object) -> list[dict] | None:
    """The trial entries a `results.json` shows, read leniently; None when it shows none it can be read for."""
    attempts = results.get("attempts") if isinstance(results, dict) else None
    if not isinstance(attempts, list):
        return None
    return [t for e in attempts if isinstance(e, dict) for t in e.get("trials") or [] if isinstance(t, dict)]


def _charge_trials(ctx: Ctx, cid: str, req: EvalRequest, trials: list[dict], label: str | None, *,
                   final: bool) -> None:
    """EA-18, EA-20, EA-24: the call's ledger entry `<candidate>:<bucket>:<n>`, rewritten in place as its
    `results.json` grows; a trial with no cost on a backend other than faux is charged the fallback."""
    if not trials:
        return
    fallback = ctx.config["eval"]["fallback_trial_cost_usd"]
    readable = [t["cost_usd"] if isinstance(t.get("cost_usd"), (int, float)) and not isinstance(t["cost_usd"], bool)
                else None for t in trials]
    costs = [trial_cost({"cost_usd": usd}, label, fallback) for usd in readable]
    estimated = sum(source == "estimate" for _, source in costs)
    entry = {"id": _entry_id(cid, req.bucket, call_number(req.out)), "bucket": req.bucket, "candidate": cid,
             "usd": sum(usd for usd, _ in costs), "source": "estimate" if estimated == len(trials) else "results",
             "trials": len(trials), "estimated_trials": estimated, "ref": _rel(ctx, req.out / "results.json")}
    ctx.archive.charge(entry)
    if final:
        ctx.log.event("charge", candidate=cid, entry=entry["id"], usd=money(entry["usd"]), source=entry["source"],
                      trials=len(trials), estimated_trials=estimated)


def _collect(ctx: Ctx, owner: str, result: EvalResult, stage: str, *, for_candidate: str | None = None,
             sentinel_kinds: dict[str, str] | None = None, final: bool = True) -> None:
    """Store a call's trials as attempts of `owner` (EA-19); results that are unusable are never collected. Each
    warning of `digest.write_attempt` (a contract breach of EP-15, a link, an unreadable summary) goes to
    `evolve.log` (EP-15). `final` (the default): no later run of this call will be collected, so an `infra_invalid`
    trial that still had a retry is archived as it stands (EA-19); only the noise calls and a fresh pass left
    pending pass False."""
    if result.results is None or result.problem is not None:
        return
    out = _rel(ctx, result.request.out)

    def warn(message: str) -> None:
        ctx.log.event("attempt_warning", level="warning", candidate=owner, state=stage, out=out, message=message)

    ctx.archive.add_attempts(owner, result.results, stage, ctx.dataset["ref"], out=out,
                             for_candidate=for_candidate, sentinel_kinds=sentinel_kinds, on_warning=warn, final=final)


# ------------------------------------------------------------------------------------- candidate files
def _new_meta(cid: str, **fields) -> dict:
    now = utc_now()
    meta = {"id": cid, "version_name": None, "version_sha256": None, "parent": None, "parent_version_name": None,
            "parent_sha256": None, "round": None, "created_at": now, "updated_at": now, "stage": "select",
            "status": "in_progress", "outcome": None, "selection": None, "s_snapshot": None, "isolation_level": None,
            "proposer": None, "size": None, "canary": None, "sentinel": None, "confirm": None,
            "fresh": {"state": "none", "tries": 0}, "costs": dict.fromkeys(COST_KEYS, 0.0),
            "promotion": {"state": "none", "commit": None}}
    meta.update(fields)
    return meta


def _version_name(ctx: Ctx, cid: str) -> str:
    """EA-33: `v<NNN>-<run.slug>`."""
    return f"v{cid[1:]}-{ctx.config['run']['slug']}"


def _costs(ctx: Ctx, cid: str) -> dict:
    costs = dict.fromkeys(COST_KEYS, 0.0)
    for entry in ctx.archive.spend()["entries"]:
        if entry["candidate"] == cid and entry["bucket"] in costs:
            costs[entry["bucket"]] = money(costs[entry["bucket"]] + entry["usd"])
    costs["total"] = money(sum(costs[b] for b in ROUND_BUCKETS))
    return costs


def _end(ctx: Ctx, cid: str, host_void: tuple[str, str] | None = None) -> str:
    """Write `decision.json` once (EA-12) through `decide`, so every end of a round, early or not, carries the
    parent's D-snapshot (02 section 5.5); then go to RECORD. `host_void` is (reason, state) of a void the host
    raised itself."""
    if ctx.archive.decision(cid) is None:
        _write_decision(ctx, cid, ctx.decisions.decide(cid, host_void))
    return "record"


def _write_decision(ctx: Ctx, cid: str, decision: dict) -> None:
    decision = {k: v for k, v in decision.items() if k != "schema_version"}
    ctx.archive.write_decision(cid, {"id": cid, "decided_at": utc_now(), **decision})
    outcome, stage, summary = decision["outcome"], decision["stage"], decision["summary"]
    ctx.log.event("decision", candidate=cid, state=stage, outcome=outcome, summary=summary)
    ctx.log.say(f"r{ctx.state()['round']} {cid} {stage}  {outcome}  {summary}  ${_costs(ctx, cid)['total']:.2f}")


def _void_budget(ctx: Ctx, cid: str, stage: str) -> str:
    """EA-22: a paid state that is not admitted, or a call stopped by `max_cost`: `void:budget`; the run stops
    with `budget` at RECORD (`_st_record`), so no stop is ever set while this candidate is still before RECORD
    (EA-27)."""
    return _end(ctx, cid, ("budget", stage))


# -------------------------------------------------------------------------------------------- workspace
def sources(ctx: Ctx) -> workspace.Sources:
    """What every workspace of the run is assembled from (EA-43, EA-47): the main checkout (the run's tree) and the
    commits `init` recorded. The run id is the run folder's name (EA-7)."""
    st = ctx.state()
    return workspace.Sources(main_checkout=ctx.tree, lock_commit=st["lock_commit"], guides_commit=st["guides_commit"],
                             root=Path(ctx.config["workspace"]["root"]).expanduser(), run_id=ctx.run_dir.name,
                             owner=workspace.owner_key(ctx.run_dir))


def _claim_workspaces(ctx: Ctx) -> None:
    """02 section 9.2: `<workspace.root>/<run-id>/` belongs to this run folder (its owner marker, written at
    `init`); another checkout's run of the same name is refused, exit 2, before anything of its is touched."""
    try:
        workspace.claim_root(Path(ctx.config["workspace"]["root"]).expanduser(), ctx.run_dir.name, ctx.run_dir)
    except workspace.WorkspaceError as e:
        raise Exit(ENV, f"{e} (02 section 9.2)") from e


def _workspace(ctx: Ctx, cid: str) -> workspace.Workspace:
    """The handle of a candidate's workspace `<workspace.root>/<run-id>/<cNNN>/` (EA-7), rebuilt from `meta.json`
    (`version_name`, `parent_version_name`, `parent_sha256`, `proposer.baseline_commit`)."""
    meta = ctx.archive.get(cid)
    return workspace.Workspace(path=workspace.workspace_path(sources(ctx), cid), run_id=ctx.run_dir.name, cid=cid,
                               child=meta["version_name"], parent=meta["parent_version_name"],
                               baseline_commit=(meta["proposer"] or {}).get("baseline_commit") or "",
                               parent_sha256=meta["parent_sha256"], owner=workspace.owner_key(ctx.run_dir))


def _build_workspace(ctx: Ctx, cid: str, task_text: str, *, link_evidence: bool) -> workspace.Workspace:
    """EA-47 steps 1 to 7 (`workspace.create`): the lock commit's and the guides commit's exports, the parent and
    `v000-base`, the child made by the exported `new_version.sh` (the backend's; the fake's on `backend: fake`), the
    one-commit repository, the evidence of every finished candidate, `TASK.md`. Then `evidence-digest.json` (02
    section 5.12). Raises `workspace.WorkspaceError` (the caller records `void:workspace_failed`)."""
    meta = ctx.archive.get(cid)
    _claim_workspaces(ctx)

    def new_version(parent: str, name: str, dest: Path, cwd: Path) -> None:
        if ctx.backend.new_version(parent, name, dest, cwd) != 0:
            raise workspace.WorkspaceError(f"new_version.sh {parent} {name} failed")

    finished = [ctx.archive.candidates_dir / m["id"] for m in ctx.archive.all()
                if m["status"] != "in_progress" and m["id"] != cid]
    ws = workspace.create(sources(ctx), cid, parent_name=meta["parent_version_name"],
                          parent_dir=ctx.archive.version_dir(meta["parent"]), base_dir=ctx.archive.version_dir("c000"),
                          child_name=meta["version_name"], history=ctx.run_dir / "history.md", finished=finished,
                          task_text=task_text, link_evidence=link_evidence, new_version=new_version)
    write_json_atomic(_proposer_dir(ctx, cid) / "evidence-digest.json", workspace.evidence_digest(ws))
    return ws


def _ensure_workspace(ctx: Ctx, cid: str) -> workspace.Workspace:
    """The workspace of a candidate that is past `propose` (for its repair turn); rebuilt after a crash took it
    (crash table: build it again, EA-47, and copy `version/` back into the child). The rebuilt workspace has its
    own baseline commit, recorded in `meta.proposer`; its evidence is copied, never linked. Its `home/` is empty:
    the session the CLI stored there is gone with the old workspace, so a repair turn cannot resume it (warned)."""
    ws = _workspace(ctx, cid)
    if ws.path.is_dir() and ws.baseline_commit:
        return ws
    task = _proposer_dir(ctx, cid) / "TASK.md"
    text = task.read_text(encoding="utf-8") if task.is_file() else _task_text(ctx, cid)
    try:
        ws = _build_workspace(ctx, cid, text, link_evidence=False)
    except workspace.WorkspaceError as e:
        raise Exit(ENV, f"{cid}: the workspace could not be built again: {e}") from e
    for entry in ws.child_dir.iterdir():
        workspace.remove_path(entry)
    for item in ctx.archive.version_dir(cid).iterdir():
        if item.is_dir():
            shutil.copytree(item, ws.child_dir / item.name, copy_function=shutil.copyfile)
        else:
            shutil.copyfile(item, ws.child_dir / item.name)
    write_json_atomic(_proposer_dir(ctx, cid) / "evidence-digest.json", workspace.evidence_digest(ws))
    ctx.archive.update(cid, proposer={**(ctx.archive.get(cid)["proposer"] or {}), "baseline_commit": ws.baseline_commit})
    ctx.log.event("workspace_rebuilt", level="warning", candidate=cid, state=ctx.archive.get(cid)["stage"],
                  reason="the workspace was gone; its home/ (the CLI's session store) is new and empty, so a repair "
                         "turn's --resume cannot find the session: the turn runs without its history, or fails to "
                         "launch (void:proposer_failed)")
    ctx.log.say(f"{cid}: the workspace was rebuilt; its home/ is empty, so the repair turn cannot resume the session")
    return ws


def _context(ctx: Ctx, cid: str) -> dict:
    """What a fake proposer session is told besides `TASK.md`: the round, the versions, the treatment tasks (the
    first two of the parent's targets: never-passed tasks, then with `gates.flaky_targets` flaky ones) and their
    repositories. The real session reads `TASK.md` only."""
    meta = ctx.archive.get(cid)
    snap = meta["s_snapshot"]
    targets = snap["never"] + (snap["flaky"] if decisions.flaky_targets(ctx.archive) else [])
    treatment = targets[:2] or ctx.dataset["tasks"][:2]
    return {"candidate": cid, "round": meta["round"], "parent": meta["parent_version_name"],
            "child": meta["version_name"], "treatment": treatment,
            "repos": {t: m["repo"] for t, m in ctx.dataset["task_meta"].items()}}


def _task_text(ctx: Ctx, cid: str) -> str:
    """`TASK.md` (04 section 11, `proposer.render_task`): the failure digest and candidates table of 04 sections
    7.3 and 7.4, computed at PROPOSE (also saved as `host/<id>/proposer/failure-digest.md`), the parent's
    never-passed tasks (with `gates.flaky_targets` also its flaky tasks and how often it passed each) and the focus
    set (EP-32, `decisions.proposer_inputs`). A copy is kept as `host/<id>/proposer/TASK.md`."""
    meta = ctx.archive.get(cid)
    inputs = decisions.proposer_inputs(ctx.archive, cid)
    write_text_atomic(_proposer_dir(ctx, cid) / "failure-digest.md", inputs["failure_digest"])
    flaky = decisions.flaky_passes(ctx.archive, meta["parent"], meta["s_snapshot"]["flaky"]) \
        if decisions.flaky_targets(ctx.archive) else []
    text = proposer_lib.render_task(ctx.config, parent_id=meta["parent"], parent_version=meta["parent_version_name"],
                                    child_version=meta["version_name"], never_tasks=meta["s_snapshot"]["never"],
                                    recent_ids=inputs["recent_ids"], candidates_table=inputs["candidates_table"],
                                    failure_digest=inputs["failure_digest"], flaky_tasks=flaky)
    write_text_atomic(_proposer_dir(ctx, cid) / "TASK.md", text)
    return text


def _proposer_dir(ctx: Ctx, cid: str) -> Path:
    return ctx.archive.host_dir / cid / "proposer"


def _charge_session(ctx: Ctx, cid: str, turn: int, cost: tuple[float, str] | None) -> tuple[float, str]:
    """EA-23: a session's cost as `proposer.py` read it (the largest figure its log shows, never lowered by the
    session), else `proposer.fallback_cost_usd`, logged as a warning. Raise-only: a session already charged more
    (a turn charged before a crash and read again on resume) keeps its larger entry."""
    bucket = "proposer" if turn == 1 else "repair"
    if cost is None:
        cost = (ctx.config["proposer"]["fallback_cost_usd"], "estimate")
        ctx.log.event("cost_estimated", level="warning", candidate=cid, state="propose" if turn == 1 else "repair",
                      usd=cost[0], reason="the session log holds no cost: charged proposer.fallback_cost_usd")
    entry_id = _entry_id(cid, bucket, 1)
    earlier = next((e for e in ctx.archive.spend()["entries"] if e["id"] == entry_id), None)
    if earlier is not None and earlier["usd"] >= cost[0]:
        return earlier["usd"], earlier["source"]
    usd, source = cost
    ctx.archive.charge({"id": entry_id, "bucket": bucket, "candidate": cid, "usd": usd,
                        "source": source, "trials": 0, "estimated_trials": 0,
                        "ref": _rel(ctx, _proposer_dir(ctx, cid) / f"session-{turn}.jsonl")})
    ctx.log.event("charge", candidate=cid, entry=entry_id, usd=money(usd), source=source)
    return usd, source


def _guard(ctx: Ctx, cid: str, ws: workspace.Workspace) -> list[dict]:
    """EA-32 e: `workspace.diff_guard` against the evidence digest taken before the session."""
    before = read_json(_proposer_dir(ctx, cid) / "evidence-digest.json")
    return workspace.diff_guard(ws, before)


def _after_session(ctx: Ctx, cid: str, turn: int, ws: workspace.Workspace, result: dict) -> str:
    """After a session (or a repair turn the host lost): the diff guard first. Changed evidence voids the round
    (`void:evidence_modified`, charged; the run stops for the operator, exit 2). Otherwise the writes of EA-45."""
    guard = _guard(ctx, cid, ws)
    if any(f["code"] == "evidence_modified" for f in guard):
        _charge_session(ctx, cid, turn, _session_cost(result))
        ctx.backend.fault_point(f"{'propose' if turn == 1 else 'repair'}:evidence_modified")
        ctx.log.event("evidence_modified", level="error", candidate=cid, state="propose" if turn == 1 else "repair",
                      files=[f["file"] for f in guard if f["code"] == "evidence_modified"][:20])
        return _end(ctx, cid, ("evidence_modified", "propose" if turn == 1 else "repair"))
    _finish_session(ctx, cid, turn, ws, result, guard)
    return "stage0"


def _session_cost(result: dict) -> tuple[float, str] | None:
    return (result["cost_usd"], result["cost_source"]) if (result["cost_usd"] or 0) > 0 else None


def _said_by_changed_paths(finding: dict, changed: list[str] | None, child: str) -> bool:
    """A guard record that G0.2 derives itself from `changed_paths` (stage 0 gets both), told by its code and
    file, not its text: an `outside_child` record without a file when the baseline is gone (`changed` None), or one
    whose path (under `repo/`) is a changed path outside the child folder."""
    if finding["code"] != "outside_child":
        return False
    if finding.get("file") is None:
        return changed is None
    rel = str(finding["file"]).removeprefix("repo/")
    return changed is not None and rel in set(changed) and not rel.startswith(f"{workspace.VERSIONS}/{child}/")


def _finish_session(ctx: Ctx, cid: str, turn: int, ws: workspace.Workspace, result: dict,
                    guard: list[dict]) -> None:
    """The writes of `propose` and `repair` in the fixed order of EA-45, `result-N.json` last. Everything is read
    from the workspace through `workspace.py` (never following a link the session left): the snapshot, the two
    outputs, `workspace.diff`, the hook requests. The guard's findings and the changed paths go to
    `host/<id>/proposer/diff-guard-N.json` for stage 0 (G0.2, G0.4), so a rebuilt workspace loses none."""
    meta = ctx.archive.get(cid)
    pdir = _proposer_dir(ctx, cid)
    usd, source = _charge_session(ctx, cid, turn, _session_cost(result))  # 1
    dest = ctx.archive.version_dir(cid)  # 2
    try:
        version_sha256 = workspace.snapshot(ws, dest)
    except workspace.WorkspaceError as e:
        version_sha256 = None
        guard = guard + [{"step": "G0.4", "status": "fail", "code": "forbidden_file", "file": f"repo/{workspace.VERSIONS}"
                          f"/{ws.child}", "line": None, "key": None, "seconds": 0,
                          "message": f"the child folder cannot be archived: {e}".replace(str(ws.path), "<host>")}]
        workspace.remove_path(dest)
        dest.mkdir(parents=True)
    if version_sha256 is None and not any(f["code"] == "forbidden_file" and f["step"] == "G0.4" for f in guard):
        guard = guard + [{"step": "G0.4", "status": "fail", "code": "forbidden_file", "line": None, "key": None,
                          "file": f"repo/{workspace.VERSIONS}/{ws.child}", "seconds": 0,
                          "message": "the child cannot be archived: too many or too large files, an unreadable "
                                     "folder, or names that cannot be hashed"}]
    ctx.archive.update(cid, version_sha256=version_sha256)
    for name in workspace.OUTPUTS:  # 3
        data = workspace.read_output(ws, name)
        if data is None:
            (ctx.archive.candidates_dir / cid / name).unlink(missing_ok=True)
        else:
            write_text_atomic(ctx.archive.candidates_dir / cid / name, data.decode("utf-8", errors="replace"))
    write_text_atomic(pdir / "workspace.diff", workspace.workspace_diff(ws))  # 4
    try:
        changed = workspace.changed_paths(ws) if workspace.commit_exists(ws) else None
    except workspace.TreeError:
        changed = []  # the guard reported it
    write_json_atomic(pdir / f"diff-guard-{turn}.json", {
        "changed_paths": changed,
        "findings": [f for f in guard if not _said_by_changed_paths(f, changed, ws.child)]})
    shutil.rmtree(pdir / "hook-requests", ignore_errors=True)
    workspace.collect_hook_requests(ws, pdir / "hook-requests")
    previous = meta["proposer"] or {}
    proposer = {"model": result["model"], "session_id": previous.get("session_id") or result["session_id"],
                "timed_out": bool(previous.get("timed_out")) or result["timed_out"], "repaired": turn == 2,
                "duration_sec": (previous.get("duration_sec") or 0) + result["duration_sec"],
                "baseline_commit": ws.baseline_commit}
    ctx.archive.update(cid, proposer=proposer, isolation_level=result["isolation_level"])  # 5
    ctx.backend.fault_point(f"{'propose' if turn == 1 else 'repair'}:before_marker")
    write_json_atomic(pdir / f"result-{turn}.json", {  # 6, the marker
        "schema_version": 1, "session_id": result["session_id"], "model": result["model"],
        "started_at": result["started_at"], "ended_at": result["ended_at"], "duration_sec": result["duration_sec"],
        "exit_code": result["exit_code"], "timed_out": result["timed_out"], "launch_failed": result["launch_failed"],
        "isolation_level": result["isolation_level"], "cost_usd": money(usd), "cost_source": source,
        "log": _rel(ctx, pdir / f"session-{turn}.jsonl")})


def _cleanup(ctx: Ctx, cid: str) -> None:
    """Crash table (`propose`, `repair`): a session the host lost may still run; its container is removed by name
    (EA-14, `proposer.cleanup`). When it cannot be shown to be gone the operator is told."""
    if not ctx.proposer.cleanup(_workspace(ctx, cid)):
        ctx.log.event("session_cleanup_failed", level="error", candidate=cid, state=ctx.archive.get(cid)["stage"],
                      reason="the session's container could not be shown to be gone; remove it by hand")
        ctx.log.say(f"{cid}: the lost session's container could not be shown to be gone; remove it by hand")


# ------------------------------------------------------------------------------------------------ states
def _st_select(ctx: Ctx, cid: str) -> str:
    return "propose"  # meta.json, the marker, exists


def _st_propose(ctx: Ctx, cid: str) -> str:
    """The session writes its log from its start; so a log without `result-1.json` is a session the host lost
    (crash table: its container removed by name, `void:interrupted`, charged as EA-23 says), while a pause before
    the session left no log and simply re-enters `propose`. Before the session: the checks of a paid state, which
    measure the isolation level and refuse it when EA-48 says so (exit 2), the workspace (EA-47) with `TASK.md`
    and the evidence digest. After it: the diff guard, then the writes of EA-45."""
    if ctx.archive.get(cid).get("retest_of"):
        return _retest_propose(ctx, cid)
    log = _proposer_dir(ctx, cid) / "session-1.jsonl"
    if (_proposer_dir(ctx, cid) / "result-1.json").exists():
        return "stage0"
    if log.exists():
        _cleanup(ctx, cid)
        cost = ctx.proposer.parse_cost(log)
        ws = _workspace(ctx, cid)
        if ws.baseline_commit and ws.path.is_dir() and (_proposer_dir(ctx, cid) / "evidence-digest.json").is_file() \
                and any(f["code"] == "evidence_modified" for f in _guard(ctx, cid, ws)):
            # the session changed the evidence and the host died before deciding: the same outcome as uninterrupted
            _charge_session(ctx, cid, 1, cost)
            ctx.log.event("evidence_modified", level="error", candidate=cid, state="propose", resumed=True)
            return _end(ctx, cid, ("evidence_modified", "propose"))
        _charge_session(ctx, cid, 1, cost)
        return _end(ctx, cid, ("interrupted", "propose"))
    level = _check_paid(ctx, cid)
    if admit(ctx, "proposer", 0) is None:
        return _void_budget(ctx, cid, "propose")
    context = _context(ctx, cid)
    try:
        ws = _build_workspace(ctx, cid, _task_text(ctx, cid), link_evidence=ctx.proposer.link_evidence(level))
    except workspace.WorkspaceError as e:
        ctx.log.event("workspace_failed", level="error", candidate=cid, state="propose", reason=str(e))
        return _end(ctx, cid, ("workspace_failed", "propose"))
    ctx.archive.update(cid, proposer={"model": None, "session_id": None, "timed_out": False, "repaired": False,
                                      "duration_sec": 0, "baseline_commit": ws.baseline_commit})
    result = _run_turn(ctx, cid, 1, level, lambda launch: ctx.proposer.run(ws, context, launch))
    if result["launch_failed"]:
        return _end(ctx, cid, ("proposer_failed", "propose"))
    return _after_session(ctx, cid, 1, ws, result)


def smoke_enabled(cfg: dict) -> bool:
    """`stage0.smoke` (default true): after Silo-Bench's validators, stage 0's check runs the free scripted team run
    under the child (G0.6). The validators always run."""
    return bool((cfg.get("stage0") or {}).get("smoke", True))


def _retest_propose(ctx: Ctx, cid: str) -> str:
    """`propose` of a re-test round (explore runs, `run --retest <cNNN>`): no session and no proposer cost. The
    void candidate's proposal is copied in as if a session had just written it, in the order of EA-45 with
    `result-1.json` last (the marker, so a kill before it does the copy again): its version folder renamed to this
    candidate's version name (`manifest.json` `name`, the one entry `new_version.sh` names), `proposal.md` and
    `check_plan.json`, and the diff guard's record of its last turn with the paths renamed into this child's folder
    (`diff-guard-1.json`, which stage 0 reads for G0.2 and G0.4). `host/<id>/proposer/retest.json` says where it all
    came from. The source candidate's files are only read."""
    meta = ctx.archive.get(cid)
    src = meta["retest_of"]
    pdir, spdir = _proposer_dir(ctx, cid), _proposer_dir(ctx, src)
    if (pdir / "result-1.json").exists():
        return "stage0"
    source = ctx.archive.get(src)
    turn = 2 if (spdir / "result-2.json").exists() else 1
    src_dir = ctx.archive.version_dir(src)
    if hashes.hash_version(src_dir) != source["version_sha256"]:
        raise Exit(ENV, f"{cid}: the archived version of {src} changed after it was recorded (EA-13); nothing to "
                        "re-test")
    folder = ctx.archive.candidates_dir / cid
    partial, dest = folder / "version.partial", ctx.archive.version_dir(cid)
    for leftover in (partial, dest):  # a copy a kill cut short is made again
        workspace.remove_path(leftover)
    shutil.copytree(src_dir, partial, copy_function=shutil.copyfile)
    manifest = read_json(partial / "manifest.json")
    manifest["name"] = meta["version_name"]
    write_text_atomic(partial / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    partial.replace(dest)
    version_sha256 = hashes.hash_version(dest)
    ctx.archive.update(cid, version_sha256=version_sha256)
    copied = []
    for name in workspace.OUTPUTS:
        if (ctx.archive.candidates_dir / src / name).is_file():
            shutil.copyfile(ctx.archive.candidates_dir / src / name, folder / name)
            copied.append(name)
        else:
            (folder / name).unlink(missing_ok=True)
    old, new = f"{workspace.VERSIONS}/{source['version_name']}/", f"{workspace.VERSIONS}/{meta['version_name']}/"

    def renamed(path: str | None) -> str | None:
        if not isinstance(path, str):
            return path
        head = "repo/" if path.startswith("repo/") else ""
        rest = path[len(head):]
        return head + new + rest[len(old):] if rest.startswith(old) else path

    guard = read_json(spdir / f"diff-guard-{turn}.json")
    pdir.mkdir(parents=True, exist_ok=True)
    write_json_atomic(pdir / "diff-guard-1.json", {
        "changed_paths": None if guard["changed_paths"] is None else [renamed(p) for p in guard["changed_paths"]],
        "findings": [{**f, "file": renamed(f.get("file"))} for f in guard["findings"]]})
    session = read_json(spdir / f"result-{turn}.json")
    write_json_atomic(pdir / "retest.json", {
        "retest_of": src, "source_outcome": ctx.archive.decision(src)["outcome"],
        "source_version_name": source["version_name"], "source_version_sha256": source["version_sha256"],
        "source_turn": turn, "version_name": meta["version_name"], "version_sha256": version_sha256,
        "copied": ["version", *copied, f"diff-guard-{turn}.json"]})
    ctx.archive.update(cid, isolation_level=source["isolation_level"], proposer={
        "model": session.get("model"), "session_id": None, "timed_out": False, "repaired": False, "duration_sec": 0,
        "baseline_commit": None, "retest_of": src})
    ctx.backend.fault_point("retest:before_marker")
    now = utc_now()
    write_json_atomic(pdir / "result-1.json", {  # the marker
        "schema_version": 1, "session_id": None, "model": session.get("model"), "started_at": now, "ended_at": now,
        "duration_sec": 0, "exit_code": None, "timed_out": False, "launch_failed": False,
        "isolation_level": source["isolation_level"], "cost_usd": 0.0, "cost_source": "retest", "retest_of": src,
        "log": None})
    ctx.log.event("retest_copied", candidate=cid, state="propose", retest_of=src, version_sha256=version_sha256)
    return "stage0"


def _st_stage0(ctx: Ctx, cid: str) -> str:
    """G0.1 to G0.9. The host runs the stage 0 check (Silo-Bench's validators and scripted smoke, `stage0.smoke`,
    G0.6; no check.sh) on its own copy of the child, with the parent beside it (EA-54), and hands the try to the `stage0` decision with the diff guard's record
    of the turn (G0.2, G0.4). Free and deterministic, so a resumed `stage0` runs its try again; it needs no
    workspace."""
    meta = ctx.archive.get(cid)
    try_n = 2 if (_proposer_dir(ctx, cid) / "result-2.json").exists() else 1
    host_try = ctx.archive.host_dir / cid / "stage0" / f"try-{try_n}"
    shutil.rmtree(host_try, ignore_errors=True)
    shutil.copytree(ctx.archive.version_dir(cid), host_try / meta["version_name"])
    shutil.copytree(ctx.archive.version_dir(meta["parent"]), host_try / meta["parent_version_name"])
    (host_try / "tmp").mkdir()
    check = CheckResult(0, False, [])
    for _ in range(2):  # 02 section 6.2: exit 2 is run once more; again 2 stops
        check = ctx.backend.check(host_try / meta["version_name"], host_try, {"TMPDIR": str(host_try / "tmp")})
        if check.exit_code != 2:
            break
    else:
        why = "; ".join(str(r.get("message")) for r in check.records if r.get("status") == "fail")
        raise Exit(ENV, f"{cid}: the stage 0 check could not run (exit 2 twice): {why or 'see its stdout.log'}")
    guard = read_json(_proposer_dir(ctx, cid) / f"diff-guard-{try_n}.json")
    candidate = ctx.archive.candidates_dir / cid
    result = ctx.decisions.stage0(cid, Stage0Context(
        try_number=try_n, child_name=meta["version_name"], proposal=_read_bytes(candidate / "proposal.md"),
        plan=_read_bytes(candidate / "check_plan.json"), changed_paths=guard["changed_paths"],
        parent_dir=ctx.archive.version_dir(meta["parent"]), child_dir=ctx.archive.version_dir(cid),
        parent_sha256=ctx.archive.get(meta["parent"])["version_sha256"], child_sha256=meta["version_sha256"],
        gate=check, guard=tuple(guard["findings"])))
    findings = result["findings"]
    records = check.records + [{"step": f["id"], "status": "fail", "code": f["code"], "message": f["message"],
                                "file": f.get("file"), "line": f.get("line"), "key": f.get("key"), "seconds": 0}
                               for f in findings]
    if result["size"] is not None:
        ctx.archive.update(cid, size=result["size"])
    ctx.backend.fault_point("stage0:before_marker")
    write_json_atomic(candidate / "stage0" / "check-result.json", records)
    if not findings:
        if not round_settings(ctx, cid)["canary"]:  # an explore round started with --no-canary: G1 is skipped
            ctx.log.event("canary_skipped", candidate=cid, state="stage0")
            return "full"
        return "canary"
    if result["repair"] and not meta.get("retest_of"):  # a re-test has no session to repair: its findings reject
        return "repair"
    return _end(ctx, cid)


def _read_bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _st_repair(ctx: Ctx, cid: str) -> str:
    """The repair turn (EP-35): the same session resumed with `stage0/check-result.json` (written to
    `out/check-result.json` by the proposer module, never through a link). As in `propose`, its log exists from its
    start: a log without `result-2.json` is a turn the host lost (crash table: it counts as used; its container is
    removed, it is charged, what is on disk is snapshot, try 2 runs); a pause before the turn left no log and
    re-enters `repair`."""
    meta = ctx.archive.get(cid)
    log = _proposer_dir(ctx, cid) / "session-2.jsonl"
    if (_proposer_dir(ctx, cid) / "result-2.json").exists():
        return "stage0"
    ws = _ensure_workspace(ctx, cid)
    if log.exists():
        _cleanup(ctx, cid)
        now = utc_now()
        cost = ctx.proposer.parse_cost(log)
        result = {"session_id": meta["proposer"]["session_id"], "model": meta["proposer"]["model"],
                  "started_at": now, "ended_at": now, "duration_sec": 0, "exit_code": None, "timed_out": False,
                  "launch_failed": False, "isolation_level": meta["isolation_level"],
                  "cost_usd": cost[0] if cost else None, "cost_source": cost[1] if cost else None}
    else:
        level = _check_paid(ctx, cid)
        if admit(ctx, "repair", 0) is None:
            return _void_budget(ctx, cid, "repair")
        check_result = ctx.archive.candidates_dir / cid / "stage0" / "check-result.json"
        context = _context(ctx, cid)
        result = _run_turn(ctx, cid, 2, level, lambda launch: ctx.proposer.repair(
            ws, context, launch, meta["proposer"]["session_id"], check_result))
        if result["launch_failed"]:
            return _end(ctx, cid, ("proposer_failed", "repair"))
    return _after_session(ctx, cid, 2, ws, result)


def _trial_env_file(ctx: Ctx) -> Path:
    """The trial environment file of the main checkout (EA-32 b): `$ENV_FILE`, else `base_forum/.env`."""
    return Path(os.environ.get("ENV_FILE") or ctx.tree / "base_forum" / ".env")


def _run_turn(ctx: Ctx, cid: str, turn: int, level: str, launch_fn) -> dict:
    """Run one proposer turn at the measured isolation level (EA-48). A session refused before it starts (a
    missing key, a key collision, EA-32 b) exits 2. A launch failure (EA-32 h) is charged only when its log holds
    a cost (the session's own reading); otherwise nothing was spent and nothing is recorded."""
    log = _proposer_dir(ctx, cid) / f"session-{turn}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    launch = proposer_lib.Launch(level=level, log=log, phase=ctx.state()["phase"],
                                 trial_env_file=_trial_env_file(ctx),
                                 service_tier=round_settings(ctx, cid).get("proposer_service_tier"))
    try:
        result = launch_fn(launch)
    except (proposer_lib.EnvironmentRefused, proposer_lib.SessionRefused) as e:
        raise Exit(ENV, f"{cid}: the proposer session was refused before it started: {e}") from e
    state = "propose" if turn == 1 else "repair"
    ctx.archive.update(cid, isolation_level=result["isolation_level"])  # EA-48: whatever the session's outcome
    ctx.log.event("session", candidate=cid, state=state, log=_rel(ctx, log), exit_code=result["exit_code"],
                  timed_out=result["timed_out"], launch_failed=result["launch_failed"],
                  isolation_level=result["isolation_level"])
    if result["launch_failed"] and result["cost_usd"] is not None:
        _charge_session(ctx, cid, turn, (result["cost_usd"], result["cost_source"]))
    return result


def _st_canary(ctx: Ctx, cid: str) -> str:
    plan = ctx.decisions.canary_plan(cid)
    spec = CallSpec("canary", 1, cid, tuple(plan["tasks"]), ctx.config["eval"]["concurrency_small"], None)
    results = _evaluate_state(ctx, cid, [spec])
    if results is None:
        return _void_budget(ctx, cid, "canary")
    _collect(ctx, cid, results[0], "canary")
    if results[0].status == "max_cost":
        return _void_budget(ctx, cid, "canary")
    gate = ctx.decisions.canary(cid)
    ctx.backend.fault_point("canary:before_marker")
    ctx.archive.update(cid, canary={**plan, "form": gate["form"], "activation": gate["activation"]})
    decisions.write_evidence(ctx.archive, cid)
    return "full" if gate["outcome"] is None else _end(ctx, cid)


def _st_full(ctx: Ctx, cid: str) -> str:
    """G2.1 to G2.6: the sentinels, the cursor and `full_passes_started` are written in one atomic write before
    either call starts, and reused on resume (EA-45); then the full pass and the parent sentinels in one window."""
    cfg, meta, st = ctx.config, ctx.archive.get(cid), ctx.state()
    n = round_settings(ctx, cid)["full_attempts"]  # 1 but in an explore round started with --full-attempts N
    if not st["full_start"] or st["full_start"]["candidate"] != cid:
        _check_paid(ctx, cid)
        sentinels = cfg["gates"]["sentinels_treatment"] + cfg["gates"]["sentinels_always"]
        if admit(ctx, "full", n * len(ctx.dataset["tasks"]) + sentinels) is None:
            return _void_budget(ctx, cid, "full")
        treatment, always, cursor = ctx.decisions.pick_sentinels(cid)
        ctx.archive.update_state(
            full_start={"candidate": cid, "sentinel_treatment": treatment, "sentinel_always": always},
            sentinel_cursor={**st["sentinel_cursor"], meta["parent"]: cursor},
            full_passes_started=st["full_passes_started"] + 1)
    ctx.backend.fault_point("full:after_full_start")
    start = ctx.state()["full_start"]
    abort = cfg["eval"]["abort_after_invalid"] * n  # the same limit per pass of the tasks
    shape = round_shape(meta)
    monitor = shape["sentinels"] == "monitor"
    sentinel_tasks = tuple(start["sentinel_treatment"] + start["sentinel_always"])
    # an explore round runs all its sentinels at once (at most what the total leaves beside the full pass, so a run
    # created with one sentinel slot still runs); every other round as configured
    sentinel_concurrency = max(1, min(len(sentinel_tasks), cfg["eval"]["concurrency_total"]
                                      - cfg["eval"]["concurrency_full"])) if monitor \
        else cfg["eval"]["concurrency_sentinel"]
    if shape["split_full"]:  # N parallel one-attempt calls full-1 .. full-N, all in one window with the sentinels
        per = max(1, cfg["eval"]["concurrency_full"] // n)
        full_specs = [CallSpec("full", k, cid, None, per, cfg["eval"]["abort_after_invalid"]) for k in range(1, n + 1)]
    else:
        full_specs = [CallSpec("full", 1, cid, None, cfg["eval"]["concurrency_full"], abort, attempts=n)]
    specs = full_specs + [CallSpec("sentinel", 1, meta["parent"], sentinel_tasks, sentinel_concurrency, None)]
    results = _evaluate_state(ctx, cid, specs)
    if results is None:
        return _void_budget(ctx, cid, "full")
    fulls, sentinels = results[:-1], results[-1]
    kinds = {**{t: "always" for t in start["sentinel_always"]}, **{t: "treatment" for t in start["sentinel_treatment"]}}
    for full in fulls:
        _collect(ctx, cid, full, "full")
    if sentinels.status != "crash":  # G2.3 wins (orchestrator decision): a broken sentinel call's partial trials
        # are not attempts of the parent; its raw results stay in host/ for audit, and meta.sentinel.scored is 0
        _collect(ctx, meta["parent"], sentinels, "sentinel", for_candidate=cid, sentinel_kinds=kinds)
    if "max_cost" in [r.status for r in results]:
        return _void_budget(ctx, cid, "full")
    gate = ctx.decisions.full(cid)
    trigger = gate["sentinel"]["trigger"]
    sentinel = gate["sentinel"]
    if monitor:  # explore: the sentinels monitor; their trigger is recorded and shown, never a hold or a re-run
        sentinel = {**sentinel, "monitor_only": True,
                    "results": decisions.sentinel_results(ctx.archive, cid, meta["parent"], start)}
        if trigger:
            ctx.log.event("sentinel_drift_monitored", level="warning", candidate=cid, state="full", trigger=trigger,
                          parent=meta["parent"])
            ctx.log.say(f"r{ctx.state()['round']} {cid}: sentinel drift {trigger} on parent {meta['parent']} "
                        "(monitoring only: no hold, no parent re-run)")
    elif trigger:  # G2.6, reached only when G2.3 to G2.5 did not end the round; the hold blocks only the next SELECT
        set_hold(ctx, "sentinel_drift", f"drift trigger {trigger} in the round of {cid} (parent {meta['parent']})")
    ctx.backend.fault_point("full:before_marker")
    ctx.archive.update(cid, sentinel=sentinel)
    decisions.write_evidence(ctx.archive, cid, meta["parent"])
    if gate["outcome"]:
        return _end(ctx, cid)
    if trigger and not monitor:
        return "parent_rerun"
    if not shape["confirm"]:  # explore at N >= 2 attempts per task: no confirmation, the decision judges the N
        ctx.log.event("confirm_skipped", candidate=cid, state="full", full_attempts=n)
        return "decide"
    return "confirm"


def _st_parent_rerun(ctx: Ctx, cid: str) -> str:
    """G2.7: the drift hold is set and the parent re-run in full; its attempts are the parent's (EA-6)."""
    meta = ctx.archive.get(cid)
    set_hold(ctx, "sentinel_drift", f"drift trigger {meta['sentinel']['trigger']} in the round of {cid} "
                                    f"(parent {meta['parent']})")
    spec = CallSpec("parent_rerun", 1, meta["parent"], None, ctx.config["eval"]["concurrency_full"],
                    ctx.config["eval"]["abort_after_invalid"])
    results = _evaluate_state(ctx, cid, [spec])
    if results is None:
        return _void_budget(ctx, cid, "parent_rerun")
    _collect(ctx, meta["parent"], results[0], "full", for_candidate=cid)
    if results[0].status == "max_cost":
        return _void_budget(ctx, cid, "parent_rerun")
    outcome = ctx.decisions.parent_rerun(cid)
    ctx.backend.fault_point("parent_rerun:before_marker")
    ctx.archive.update(cid, sentinel={**meta["sentinel"], "drift_rerun": True})
    decisions.write_evidence(ctx.archive, cid, meta["parent"])
    return _end(ctx, cid) if outcome else "confirm"


def _st_confirm(ctx: Ctx, cid: str) -> str:
    """G3.1 to G3.3: `meta.confirm` is written before any call and is the task list on resume; a retry call for
    trials still unscored writes `retry_tasks` before it starts (EA-45)."""
    meta = ctx.archive.get(cid)
    if meta["confirm"] is None:
        meta = ctx.archive.update(cid, confirm=ctx.decisions.confirm_record(cid))
    confirm = meta["confirm"]
    concurrency = ctx.config["eval"]["concurrency_small"]
    if not confirm["skipped"]:
        results = _evaluate_state(ctx, cid, [CallSpec("confirm", 1, cid, tuple(confirm["tasks"]), concurrency, None)])
        if results is None:
            return _void_budget(ctx, cid, "confirm")
        _collect(ctx, cid, results[0], "confirm")
        if results[0].status == "max_cost":
            return _void_budget(ctx, cid, "confirm")
        retry = confirm["retry_tasks"] or ctx.decisions.confirm_retry(cid)
        if retry:
            if not confirm["retry_tasks"]:
                ctx.archive.update(cid, confirm={**confirm, "retry_tasks": retry})
            results = _evaluate_state(ctx, cid, [CallSpec("confirm", 2, cid, tuple(retry), concurrency, None)])
            if results is None:
                return _void_budget(ctx, cid, "confirm")
            _collect(ctx, cid, results[0], "confirm")
            if results[0].status == "max_cost":
                return _void_budget(ctx, cid, "confirm")
    ctx.backend.fault_point("confirm:before_marker")
    decisions.write_evidence(ctx.archive, cid)
    return "decide"


def _st_decide(ctx: Ctx, cid: str) -> str:
    """ACC-1 to ACC-4. A `decision.json` already written is kept (crash table)."""
    if ctx.archive.decision(cid) is None:
        decision = ctx.decisions.decide(cid)
        ctx.backend.fault_point("decide:before_marker")
        _write_decision(ctx, cid, decision)
    flagged = ctx.archive.decision(cid)["outcome"] == "flagged"
    # G3.5's fresh pass: main runs only. A setup run has none; an explore run neither (owner decision): its child's
    # own full pass is its score (`decisions.own_full_score`).
    return "fresh" if flagged and ctx.config["run"]["kind"] not in ("setup", "explore") else "record"


def _st_fresh(ctx: Ctx, cid: str) -> str:
    if ctx.archive.get(cid)["fresh"]["state"] == "none":  # its marker, `meta.fresh`, is not yet written
        _fresh_pass(ctx, cid, resume_stopped=False)
    return "record"


def _fresh_pass(ctx: Ctx, cid: str, *, resume_stopped: bool) -> None:
    """G3.5, EA-51: one fresh full pass of a flagged version. Incomplete (infra-broken or `too_many_invalid`), it
    is pending and retried once before the next SELECT; failing again it is `failed`. Not admitted or stopped by
    `max_cost`, the version stays flagged and pending and the run stops with `budget`; such a pass does not use up
    the one retry, which stays available after `raise-cap`. So `meta.fresh.tries` counts the fresh calls that
    ended other than on the budget. A flag is never removed."""
    meta = ctx.archive.get(cid)
    spec = CallSpec("fresh", 1, cid, None, ctx.config["eval"]["concurrency_full"],
                    ctx.config["eval"]["abort_after_invalid"])
    results = _evaluate_state(ctx, cid, [spec], resume_stopped=resume_stopped, generation=meta["fresh"]["tries"])
    pending = set(ctx.state()["fresh_pending"])
    tries = meta["fresh"]["tries"]
    budget = results is None
    if budget:
        fresh = {"state": "pending", "tries": tries}
    else:
        status = results[0].status
        budget = status == "max_cost"
        if budget:
            fresh = {"state": "pending", "tries": tries}
        else:
            tries += 1
            fresh = {"state": "done" if status == "complete" else "failed" if tries >= 2 else "pending",
                     "tries": tries}
        _collect(ctx, cid, results[0], "fresh", final=fresh["state"] != "pending")  # a pending pass is resumed
    ctx.backend.fault_point("fresh:before_marker")
    ctx.archive.update(cid, fresh=fresh)
    if fresh["state"] == "pending":
        pending.add(cid)
    else:
        pending.discard(cid)
    ctx.archive.update_state(fresh_pending=sorted(pending))
    if ctx.archive.get(cid)["stage"] == "done":  # a retry after RECORD: its spend joins meta.costs
        ctx.archive.update(cid, costs=_costs(ctx, cid))
    decisions.write_evidence(ctx.archive, cid)
    ctx.log.event("fresh", candidate=cid, state="fresh", fresh=fresh)
    if budget:
        _stop(ctx, "budget")


def _retry_fresh_passes(ctx: Ctx) -> None:
    """EA-51: before SELECT each pending fresh pass is retried once (`--resume`). A retry that hits the budget stops
    the run; the passes after it are not tried (the stop is logged once)."""
    for cid in ctx.state()["fresh_pending"]:
        if ctx.archive.get(cid)["fresh"]["state"] != "pending":  # killed between meta.json and state.json
            ctx.archive.update_state(fresh_pending=[c for c in ctx.state()["fresh_pending"] if c != cid])
            continue
        _fresh_pass(ctx, cid, resume_stopped=True)
        if ctx.state()["stop"]:
            return


def _st_record(ctx: Ctx, cid: str) -> str:
    """Set the status from the decision, rebuild the evidence, file the hook requests the sessions left (EA-44:
    `decorum/evolver/hook-requests/<date>-<slug>.md` in the main checkout, committed with the next `promote`; a
    repeat files nothing twice), remove the workspace (`workspace.remove`). Nothing is promoted (02 section 10)."""
    decision = ctx.archive.decision(cid)
    outcome = decision["outcome"]
    folder = ctx.archive.candidates_dir / cid
    for leftover in [*folder.glob(".version.*"), *folder.glob("version.partial")]:  # a snapshot cut short
        workspace.remove_path(leftover)
    ctx.archive.update(cid, status=outcome.split(":")[0], outcome=outcome, costs=_costs(ctx, cid))
    decisions.write_evidence(ctx.archive, cid, ctx.archive.get(cid)["parent"])
    collected = _proposer_dir(ctx, cid) / "hook-requests"
    if collected.is_dir():
        filed = workspace.file_hook_requests(collected, ctx.tree, decision["decided_at"][:10])
        if filed:
            files = [str(p.relative_to(ctx.tree)) for p in filed]
            record = _proposer_dir(ctx, cid) / promote.FILED  # what `promote` commits (EA-44), nothing else
            earlier = read_json(record) if record.is_file() else []
            write_json_atomic(record, sorted(set(earlier) | set(files)))
            ctx.log.event("hook_requests_filed", candidate=cid, state="record", files=files)
    if not ctx.config["workspace"]["keep"]:
        workspace.remove(_workspace(ctx, cid))
    if outcome == "void:budget" and not ctx.state()["stop"]:  # EA-22, EA-27: the stop of a void:budget round
        _stop(ctx, "budget")
    ctx.backend.fault_point("record:before_marker")
    return "done"


HANDLERS = {"select": _st_select, "propose": _st_propose, "stage0": _st_stage0, "repair": _st_repair,
            "canary": _st_canary, "full": _st_full, "parent_rerun": _st_parent_rerun, "confirm": _st_confirm,
            "decide": _st_decide, "fresh": _st_fresh, "record": _st_record}


def run_candidate(ctx: Ctx, cid: str) -> None:
    """Drive one candidate from its `meta.stage` to `done` (EA-14). Each handler writes its files with its marker
    last and returns the next state; `stage` is advanced after it. A handler re-entered after a restart finds
    its own files and applies the crash table of 02 section 4."""
    while True:
        stage = ctx.archive.get(cid)["stage"]
        if stage == "done":
            _close_round(ctx, cid)
            _say_scoreboard(ctx, cid)
            return
        if stage in BEFORE_DECIDE and ctx.archive.decision(cid) is not None:
            following = "record"  # an early end whose advance was lost in a crash
        else:
            following = HANDLERS[stage](ctx, cid)
            ctx.backend.fault_point(f"{stage}:after_marker")
        ctx.archive.advance(cid, following)
        ctx.log.event("transition", candidate=cid, state=stage, to=following)
        ctx.log.say(f"r{ctx.archive.get(cid)['round']} {cid} {stage} -> {following}")


def _close_round(ctx: Ctx, cid: str) -> None:
    """RECORD's update of `state.json`: the flagged list rebuilt from `meta.json`, no candidate in progress."""
    st = ctx.state()
    flagged = sorted(m["id"] for m in ctx.archive.all() if m["status"] == "flagged")
    if st["current"] == cid or st["flagged"] != flagged:
        ctx.archive.update_state(flagged=flagged, current=None if st["current"] == cid else st["current"])


def _new_round(ctx: Ctx, selection: dict, **fields) -> str:
    """State `select` (EA-11): `state.json` first (`next_candidate`, `current`, `round`), then the folder and
    `meta.json`, the marker (with `fields`: `retest_of` for a re-test round)."""
    settings = explore_settings_now(ctx)
    if settings is not None:  # an explore round keeps the settings in force now, whatever changes later
        fields = {**fields, "explore": settings, "round_shape": explore_round_shape(settings)}
    cid = ctx.archive.allocate()
    ctx.backend.fault_point("select:before_marker")
    parent = ctx.archive.get(selection["parent"])
    ctx.archive.create(_new_meta(cid, version_name=_version_name(ctx, cid), parent=parent["id"],
                                 parent_version_name=parent["version_name"], parent_sha256=parent["version_sha256"],
                                 round=ctx.state()["round"], selection=selection["selection"],
                                 s_snapshot=selection["s_snapshot"], **fields))
    ctx.log.event("round", candidate=cid, state="select", parent=parent["id"], **fields)
    if settings is not None:
        ctx.log.say(f"r{ctx.state()['round']} {cid}: {explore_settings.describe(settings)}")
    return cid


def retest_refusal(archive: Archive, source: str) -> str | None:
    """Why `source` cannot be re-tested now (`run --retest`, explore runs only), or None. Only a round that was
    voided (its outcome `void:...`, never judged) and that left a proposal (a finished proposer turn and its archived
    version) can be measured again; a rejected or flagged change was judged and its decision stands. No round may be
    in progress."""
    if archive.config()["run"]["kind"] != "explore":
        return "--retest is for explore runs only"
    current = archive.state()["current"]
    if current is not None:
        return (f"a round is in progress ({current}): finish it first (evolve-continue.sh without --retest), then "
                "re-test")
    if not re.fullmatch(r"c\d{3}", source) or not (archive.candidates_dir / source / "meta.json").is_file():
        return f"--retest {source}: no such candidate in this run"
    if source == "c000":
        return "--retest c000: c000 is the base version, not a round's proposal"
    decision = archive.decision(source)
    if decision is None:
        return f"--retest {source}: {source} has no decision yet"
    outcome = decision["outcome"]
    if not outcome.startswith("void:"):
        return (f"--retest {source}: {source} was {outcome}, a judged outcome that stands; only a voided round's "
                "proposal (outcome void:...) can be re-tested")
    pdir = archive.host_dir / source / "proposer"
    turn = 2 if (pdir / "result-2.json").is_file() else 1
    meta = archive.get(source)
    if not (pdir / "result-1.json").is_file() or not meta["version_sha256"] or meta["parent"] is None \
            or not (archive.version_dir(source) / "manifest.json").is_file():
        return f"--retest {source}: {source} ({outcome}) left no proposal to re-test (its proposer turn never finished)"
    if not (pdir / f"diff-guard-{turn}.json").is_file():
        return f"--retest {source}: host/{source}/proposer/diff-guard-{turn}.json is missing"
    return None


def _new_retest_round(ctx: Ctx, source: str) -> str:
    """The `select` of a re-test round: the parent is `source`'s parent, its S-snapshot taken now (CLS-5)."""
    from loop import select as selection_lib
    parent = ctx.archive.get(source)["parent"]
    cid = _new_round(ctx, {"parent": parent,
                           "selection": {"top": None, "stalled": [], "exhausted": [], "reason": "retest",
                                         "retest_of": source},
                           "s_snapshot": selection_lib.snapshot(decisions.version_classes(ctx.archive, parent))},
                     retest_of=source)
    ctx.log.say(f"r{ctx.state()['round']} {cid}: re-test of {source}'s proposal on parent {parent} (no proposer "
                "session)")
    return cid


# A check run before each round's paid steps (explore runs: the credit check, `loop/explore.py`); None: none.
_before_round: Callable[[Ctx], None] | None = None


@contextmanager
def before_each_round(check: Callable[[Ctx], None] | None) -> Iterator[None]:
    """Run `check(ctx)` before each round's paid steps while the block runs (`run_rounds`): before a round left in
    progress is resumed, and before the pending fresh passes and the SELECT of each new round. It raises `Exit` to
    stop before anything is spent."""
    global _before_round
    old, _before_round = _before_round, check
    try:
        yield
    finally:
        _before_round = old


def _round_check(ctx: Ctx) -> None:
    if _before_round is not None:
        _before_round(ctx)


def run_rounds(ctx: Ctx, limit: int | None, retest: str | None = None) -> int:
    """The rounds (EA-2, EA-27): finish the candidate in progress, then start rounds until a stop, a hold or
    `limit` rounds. A `budget` stop is cleared first when admission now passes (after `raise-cap`). With `retest`
    (explore runs, `retest_refusal`), the first round started re-tests that void candidate's proposal instead of
    selecting a parent and running the proposer; it counts as one of `limit`."""
    st = ctx.state()
    if st["stop"] and st["stop"]["reason"] == "budget" and st["current"] is None and _round_admission(ctx):
        ctx.archive.update_state(stop=None)
        ctx.log.event("stop_cleared", reason="budget")
    if st["current"]:
        _round_check(ctx)
    started = 0
    while True:
        current = ctx.state()["current"]
        if current:
            run_candidate(ctx, current)
            outcome = ctx.archive.decision(current)["outcome"]
            if outcome == "void:workspace_failed":
                raise Exit(ENV, f"{current}: the workspace could not be built (void:workspace_failed)")
            if outcome == "void:evidence_modified":  # EA-32 e: the run stops for the operator
                raise Exit(ENV, f"{current}: the session changed the evidence (void:evidence_modified); "
                                f"look at host/{current}/proposer/ before going on")
        st = ctx.state()
        if st["stop"]:
            return _stop_exit(st["stop"]["reason"])
        if st["hold"]:
            raise Exit(HOLD, f"paused by the hold {st['hold']['reason']}: {st['hold']['detail']}")
        if limit is not None and started >= limit:
            return OK
        reason = should_stop(ctx)
        if reason not in ("budget", "stop_file"):  # EA-51: pending fresh passes are retried before SELECT, and
            _round_check(ctx)
            _retry_fresh_passes(ctx)  # before the run stops for any reason but the budget and the operator's STOP
            if ctx.state()["stop"] or ctx.state()["hold"]:
                continue  # a retry stopped the run, or set a hold (EA-46): the top of the loop exits
        if reason:
            _stop(ctx, reason)
            return _stop_exit(reason)
        if retest and started == 0:
            _new_retest_round(ctx, retest)
            started += 1
            continue
        selection = ctx.decisions.select_parent(st["round"] + 1)
        if selection is None:
            _stop(ctx, "no_never_tasks")
            return OK
        _new_round(ctx, selection)
        started += 1


def noise_one_call(ctx: Ctx) -> bool:
    """Whether the base passes run as ONE `evaluate.sh` call of `--attempts noise.passes` (all trials start at once):
    an explore run created with that base (`host/explore/base.json` `base_call: one`, owner decision 2026-12-02).
    Every other run, and an explore run created before, runs EA-49's separate one-pass calls."""
    if ctx.config["run"]["kind"] != "explore":
        return False
    path = ctx.run_dir / "host" / "explore" / "base.json"
    return path.is_file() and read_json(path).get("base_call") == "one"


def noise_split(ctx: Ctx) -> bool:
    """Whether the base passes run as N parallel one-pass calls `noise-1` .. `noise-N` in one window (all trials at
    once; contracts/cli.md runs a call's attempts one after another): an explore run created with `base_call: split`."""
    if ctx.config["run"]["kind"] != "explore":
        return False
    path = ctx.run_dir / "host" / "explore" / "base.json"
    return path.is_file() and read_json(path).get("base_call") == "split"


def _run_noise_split(ctx: Ctx, passes: int) -> None:
    """The explore base as `passes` parallel one-pass calls in one window (each resumed on its own like any call)."""
    cfg = ctx.config
    per = max(1, cfg["eval"]["concurrency_full"] // passes)
    specs = [CallSpec("noise", n, "c000", None, per, cfg["eval"]["abort_after_invalid"]) for n in range(1, passes + 1)]
    results = _evaluate_state(ctx, "c000", specs, resume_stopped=True)
    if results is None:
        _stop(ctx, "budget")
        raise Exit(CAP, "the base calls are not admitted (EA-22)")
    for result in results:
        _collect(ctx, "c000", result, "noise", final=False)  # an incomplete noise call is resumed later
    decisions.write_evidence(ctx.archive, "c000")
    ctx.backend.fault_point("noise:split:after_marker")
    for n, result in enumerate(results, start=1):
        if result.status == "too_many_invalid":
            set_hold(ctx, "noise_health", f"noise call {n} stopped with too_many_invalid")
            raise Exit(HOLD, f"paused by the hold noise_health: noise call {n} stopped with too_many_invalid")
    for n, result in enumerate(results, start=1):
        if result.status == "max_cost":
            _stop(ctx, "budget")
            raise Exit(CAP, f"noise call {n} stopped at its cost cap")
    for n, result in enumerate(results, start=1):
        if result.status == "crash":
            _exits_path(result.request.out).unlink(missing_ok=True)
            raise Exit(CRASH, f"noise call {n} is infra-broken; run evolve.py noise again to resume it")


def run_noise(ctx: Ctx) -> None:
    """EA-49: `noise.passes` separate one-pass calls, one after another, each resumed on its own; the marker of
    pass n is its complete `results.json` with its attempts collected. An explore run's base (`noise_one_call`) is
    one call `noise-1` of `--attempts noise.passes` instead (resumed with `--resume` like any call; its invalid
    limit is per pass of the tasks). Then `task_classes.json` once and the health checks of 05 XP-13 (a failure sets
    the hold `noise_health`)."""
    cfg = ctx.config
    passes = cfg["noise"]["passes"]
    if noise_split(ctx) and passes > 1:
        _run_noise_split(ctx, passes)
        calls = []
    else:
        calls = [(1, passes)] if noise_one_call(ctx) else [(n, 1) for n in range(1, passes + 1)]
    for n, attempts in calls:
        spec = CallSpec("noise", n, "c000", None, cfg["eval"]["concurrency_full"],
                        cfg["eval"]["abort_after_invalid"] * attempts, attempts=attempts)
        results = _evaluate_state(ctx, "c000", [spec], resume_stopped=True)
        if results is None:
            _stop(ctx, "budget")
            raise Exit(CAP, f"noise call {n} is not admitted (EA-22)")
        result = results[0]
        _collect(ctx, "c000", result, "noise", final=False)  # an incomplete noise call is resumed later
        decisions.write_evidence(ctx.archive, "c000")
        ctx.backend.fault_point(f"noise:{n}:after_marker")
        if result.status == "too_many_invalid":
            set_hold(ctx, "noise_health", f"noise call {n} stopped with too_many_invalid")
            raise Exit(HOLD, f"paused by the hold noise_health: noise call {n} stopped with too_many_invalid")
        if result.status == "max_cost":
            _stop(ctx, "budget")
            raise Exit(CAP, f"noise call {n} stopped at its cost cap")
        if result.status == "crash":  # the next `evolve.py noise` is a new attempt with its own resume (EA-17)
            _exits_path(result.request.out).unlink(missing_ok=True)
            raise Exit(CRASH, f"noise call {n} is infra-broken; run evolve.py noise again to resume it")
    ctx.backend.fault_point("noise:before_task_classes")
    record = decisions.write_task_classes(ctx.archive)
    ctx.log.event("noise_done", passes=record["passes"], totals=record["totals"], health=record["health"]["passed"])
    if not record["health"]["passed"]:
        failed = ", ".join(c["check"] for c in record["health"]["checks"] if not c["pass"])
        set_hold(ctx, "noise_health", f"health checks failed: {failed}")
        raise Exit(HOLD, f"paused by the hold noise_health: {failed}")


# --------------------------------------------------------------------------------------------- set-up
def _run_dir(arg: str) -> Path:
    """`--run`: an id under this checkout's `decorum/evolver_silo/runs/`, or a path
    `<tree>/decorum/evolver_silo/runs/<id>`; the id matches `RUN_ID`."""
    path = Path(arg).expanduser().resolve() if "/" in arg else paths.runs() / arg
    if tuple(p.name for p in path.parents[:3]) != paths.RUN_PARENTS or not RUN_ID.fullmatch(path.name):
        raise Exit(ENV, f"--run {arg}: a run folder is <tree>/{paths.RUNS_REL}/<id>, <id> matching "
                        f"{RUN_ID.pattern}")
    return path


def _tree(run_dir: Path) -> Path:
    return run_dir.parents[3]


def validate_config(cfg: object) -> list[str]:
    """The keys this milestone reads (02 section 5.1); returns the problems."""
    if not isinstance(cfg, dict):
        return ["config.yaml is not a mapping"]
    wanted = dict(CONFIG_KEYS)
    if (cfg.get("run") or {}).get("kind") not in ("setup", "explore"):  # only a main run has VALIDATION and TEST
        wanted.update({k: CONFIG_KEYS.get(k, ()) + v for k, v in MAIN_RUN_KEYS.items()})
    problems = [f"missing {section}.{key}" for section, keys in wanted.items() for key in keys
                if not isinstance(cfg.get(section), dict) or key not in cfg[section]]
    if problems:
        return problems
    if cfg.get("backend") not in ("local", "faux", "fake"):
        problems.append("backend must be local, faux or fake")
    if cfg["run"]["kind"] not in RUN_KINDS or cfg["run"]["tier"] not in ("full", "pilot"):
        problems.append("run.kind must be main, setup or explore, run.tier full or pilot")
    problems += _dataset_problems(cfg)
    problems += _trials_problems(cfg)
    if eval_mode(cfg) not in MODES:
        problems.append(f"eval.mode must be silo (every trial of this arm is a Silo-Bench team run), not "
                        f"{eval_mode(cfg)!r}")
    if (cfg.get("surface") or {}).get("arm", gates.DEFAULT_ARM) not in ARMS:
        problems.append(f"surface.arm must be one of {', '.join(ARMS)}")
    for switch in ("flaky_targets", "reject_duplicates"):
        if not isinstance((cfg.get("gates") or {}).get(switch, False), bool):
            problems.append(f"gates.{switch} must be true or false")
    wall = cfg["eval"].get("trial_wall_clock_sec", 21600)
    if isinstance(wall, bool) or not isinstance(wall, (int, float)) or wall <= 0:
        problems.append("eval.trial_wall_clock_sec must be a number of seconds above 0")
    if not isinstance((cfg.get("stage0") or {}).get("smoke", True), bool):
        problems.append("stage0.smoke must be true or false")
    if not isinstance(cfg["proposer"].get("allow_shared_trial_key", False), bool):
        problems.append("proposer.allow_shared_trial_key must be true or false")
    if cfg["proposer"]["isolation_level"] not in ISOLATION_LEVELS:
        problems.append(f"proposer.isolation_level must be one of {ISOLATION_LEVELS}")
    if cfg["proposer"]["kind"] not in ("claude_code", "fake"):
        problems.append("proposer.kind must be claude_code or fake")
    elif cfg["proposer"]["kind"] == "claude_code":
        problems += [f"missing proposer.{k}" for k in REAL_PROPOSER_KEYS if k not in cfg["proposer"]]
        if cfg["proposer"].get("cli", "claude") not in proposer_lib.CLIS:
            problems.append(f"proposer.cli must be one of {sorted(proposer_lib.CLIS)}")
        if not proposer_lib.positive(cfg["proposer"].get("max_usd_per_min")):
            problems.append("proposer.max_usd_per_min must be above 0 (EA-23)")
    problems += [f"missing budget.stage_caps_usd.{k}" for k in STAGE_CAPS if k not in cfg["budget"]["stage_caps_usd"]]
    if cfg["eval"]["fallback_trial_cost_usd"] <= 0 or cfg["proposer"]["fallback_cost_usd"] <= 0:
        problems.append("the fallback costs must be above 0 (EA-23, EA-24)")
    return problems


def _dataset_problems(cfg: dict) -> list[str]:
    """`datasets.<split>` values: a slug under `decorum/evolver_silo/splits/`; in an explore run `datasets.evolve` may
    instead be the path of a dataset file (absolute, or relative to the tree root)."""
    problems = []
    for split, value in (cfg.get("datasets") or {}).items():
        if not isinstance(value, str) or not value:
            problems.append(f"datasets.{split} must be a dataset slug or path")
        elif dataset_file.is_path(value) and not (split == "evolve" and cfg["run"]["kind"] == "explore"):
            problems.append(f"datasets.{split} is a path; only an explore run's datasets.evolve may name a file "
                            "outside decorum/evolver_silo/splits/")
    return problems


def _trials_problems(cfg: dict) -> list[str]:
    """The optional `trials` block: the trial models (`<provider>/<model>`, a provider of the launcher's table) and
    thinking levels the run's `evaluate.sh` calls launch with; a key left out keeps the launcher's environment and
    defaults (`proposer_lib.trial_env`)."""
    trials = cfg.get("trials")
    if trials is None:
        return []
    if not isinstance(trials, dict):
        return ["trials must be a mapping"]
    problems = [f"trials.{k} is not a key of trials ({', '.join(proposer_lib.TRIAL_SETTINGS)})"
                for k in trials if k not in proposer_lib.TRIAL_SETTINGS]
    for key in ("manager_model", "worker_model"):
        value = trials.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not proposer_lib.MODEL_ID.fullmatch(value):
            problems.append(f"trials.{key} must be a model id <provider>/<model>")
        elif value.split("/", 1)[0] not in proposer_lib.PROVIDER_KEYS:
            problems.append(f"trials.{key}: provider {value.split('/', 1)[0]!r} is not one the launcher knows "
                            f"({', '.join(sorted(proposer_lib.PROVIDER_KEYS))})")
    for key in ("manager_thinking", "worker_thinking"):
        value = trials.get(key)
        if value is not None and value not in proposer_lib.TRIAL_THINKING:
            problems.append(f"trials.{key} must be one of {', '.join(proposer_lib.TRIAL_THINKING)}")
    return problems


def base_version(tree: Path, cfg: dict) -> Path:
    """The folder `c000` is copied from: `run.base_version` (relative to the tree, or absolute), by default the Silo
    base `decorum/evolver_silo/versions/v000-silo-base` (no rules, every pair of agents connected)."""
    value = str((cfg.get("run") or {}).get("base_version") or DEFAULT_BASE_VERSION)
    return Path(value) if os.path.isabs(value) else Path(tree) / value


def load_dataset(tree: Path, name: str) -> dict:
    """A split's dataset file (`contracts/layouts.md` section 6), read through `dataset_file.load`: `name` is a slug
    under `decorum/evolver_silo/splits/` or, in an explore run, the path of a dataset file (`dataset_file.resolve`)."""
    path = dataset_file.resolve(tree, name)
    try:
        data = dataset_file.load(path)
    except dataset_file.DatasetError as e:
        raise Exit(ENV, str(e)) from e
    return {"path": path, "name": data.slug, "hash": data.hash, "ref": data.ref, "tasks": list(data.tasks),
            "task_meta": dict(data.task_meta)}


def _gate_tree(run_dir: Path, cfg: dict, st: dict) -> Path | None:
    """None: this arm makes no clean copy of the checkout for stage 0. The rules Evolver runs phase 1's `check.sh`
    on such a copy, so that uncommitted work never fails as an outside change; here the stage 0 check runs in the
    Silo-Bench checkout on the host's own copy of the child (`backend.ScriptCommands.check`), and reads nothing of
    this tree, so a copy (a whole checkout per run) would buy nothing."""
    return None


def _make_context(run_dir: Path, archive: Archive) -> Ctx:
    """The run's backend, proposer and decisions (02 section 3). `loop.fake` is imported here and only here. A
    scenario file (`DECORUM_FAKE_SCENARIO`) is required with `backend: fake` or `proposer.kind: fake` and ignored
    otherwise; its SHA-256 is logged, so a resume on a changed scenario is visible. A real backend (`local`, `faux`)
    runs the tree's `evaluate.sh`, the stage 0 check of the Silo-Bench checkout (`decorum_bridge check`) and
    `new_version.sh` (`ScriptCommands`, 06 WE7.1): the fakes of the two commands live only in `FakeBackend`. The decisions are always the real gates (`decisions.GateDecisions`)."""
    cfg, st = archive.config(), archive.state()
    tree = _tree(run_dir)
    from loop.fake.backend import FakeBackend
    from loop.fake.proposer import FakeProposer
    from loop.fake.scenario import SCENARIO_ENV, Scenario

    log = Log(archive)
    scenario = None
    if cfg["backend"] == "fake" or cfg["proposer"]["kind"] == "fake":
        try:
            scenario = Scenario.from_env()
        except LookupError as e:
            raise Exit(ENV, str(e)) from e
        log.event("scenario", path=os.environ[SCENARIO_ENV], sha256=_sha256(Path(os.environ[SCENARIO_ENV])))
    common = {"kernel_sha256": st["kernel_sha256"], "harness_commit": st["harness_commit"],
              "retry_infra": cfg["eval"]["retry_infra"], "concurrency_total": cfg["eval"]["concurrency_total"],
              "lock_path": cfg["eval"]["lock_path"]}
    if cfg["backend"] == "fake":
        backend = FakeBackend(scenario, run_dir, **common)
    else:
        backend = EvaluateShBackend(run_dir, label=cfg["backend"], evaluate_sh=paths.evaluate_sh(tree),
                                    trial_margin_sec=cfg["eval"]["trial_margin_sec"],
                                    trial_env=proposer_lib.trial_env(cfg.get("trials")),
                                    trial_wall_clock_sec=float(cfg["eval"].get("trial_wall_clock_sec", 21600)),
                                    commands=ScriptCommands(tree, log_dir=run_dir / "host", gate_timeout_sec=float(
                                        (cfg.get("stage0") or {}).get("gate_timeout_sec", 600)),
                                        gate_tree=_gate_tree(run_dir, cfg, st), smoke=smoke_enabled(cfg)),
                                    on_wait=lambda message: log.event("lock_wait", message=message), **common)
    if cfg["proposer"]["kind"] == "fake":
        proposer = FakeProposer(scenario, cfg["proposer"]["isolation_level"])
    else:
        proposer = ClaudeCodeProposer(cfg)
    return Ctx(run_dir=run_dir, tree=tree, archive=archive, config=cfg,
               dataset=load_dataset(tree, cfg["datasets"]["evolve"]), backend=backend, proposer=proposer,
               decisions=decisions.GateDecisions(archive, tree), log=log)


STATE_KEYS = ("run_id", "created_at", "config_sha256", "phase", "kernel_sha256", "lock_commit", "guides_commit",
              "harness_commit", "isolation_level", "dataset", "next_candidate", "round", "current", "flagged",
              "full_passes_started", "sentinel_cursor", "full_start", "fresh_pending", "hold", "holds_released",
              "models_baseline", "run_cap_usd", "cap_raises", "stop")  # 02 section 5.2, as `init` writes it
SPEND_KEYS = ("caps", "reserved_final_usd", "entries")  # 02 section 5.7


def _existing_archive(arg: str, *, frozen: bool = True) -> Archive:
    """An initialised run whose `state.json` and `spend.json` can be read (02 sections 5.2, 5.7) and, with
    `frozen`, whose `config.yaml` is still the copy frozen at `init` (02 section 5.1). A damaged file is named and
    never rewritten: exit 2."""
    run_dir = _run_dir(arg)
    if not (run_dir / "state.json").exists():
        raise Exit(ENV, f"{run_dir} is not an initialised run (evolve.py init)")
    for name, keys in (("state.json", STATE_KEYS), ("spend.json", SPEND_KEYS)):
        path = run_dir / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise Exit(ENV, f"{path} cannot be read ({type(e).__name__}: {e}); it is never rewritten: restore it "
                            "from a copy of the run") from e
        missing = [k for k in keys if not isinstance(data, dict) or k not in data]
        if missing:
            raise Exit(ENV, f"{path} misses {', '.join(missing)}; it is never rewritten: restore it from a copy of "
                            "the run")
    archive = Archive(run_dir)
    if frozen:
        _check_frozen_config(archive)
    return archive


def _check_frozen_config(archive: Archive) -> None:
    """02 section 5.1: the run's `config.yaml` is read-only after `init` and every command that acts on the run
    refuses a copy whose SHA-256 differs from `state.config_sha256`."""
    path = archive.run_dir / "config.yaml"
    if not path.is_file() or _sha256(path) != archive.state()["config_sha256"]:
        raise Exit(ENV, f"{path} differs from the copy frozen at init (02 section 5.1)")


@contextmanager
def _run_lock(run_dir: Path) -> Iterator[None]:
    """EA-30: one command that changes a run at a time; a second one exits 2."""
    with open(run_dir / ".lock", "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise Exit(ENV, f"{run_dir.name}: another evolve.py holds the run lock (EA-30)") from e
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def _session(arg: str) -> Iterator[Ctx]:
    """The set-up of `noise` and `run`: the run lock, the frozen configuration, the kernel."""
    archive = _existing_archive(arg)
    with _run_lock(archive.run_dir):
        _check_frozen_config(archive)
        ctx = _make_context(archive.run_dir, archive)
        _check_kernel(ctx)
        yield ctx


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------- commands
def cmd_init(args: argparse.Namespace) -> int:
    """EA-9 `init`: checks, then the run folder with its frozen configuration, `state.json`, `spend.json` and
    `c000`; last the dry-run pre-flight (EA-53). On any failure nothing is left behind."""
    run_dir = _run_dir(args.run)
    tree = _tree(run_dir)
    config_path = Path(args.config) if args.config else DEFAULT_CONFIG
    raw = config_path.read_bytes()
    cfg = yaml.safe_load(raw)
    problems = validate_config(cfg)
    if problems:
        raise Exit(ENV, f"{config_path}: " + "; ".join(problems))
    if refusal := order_gate.setup_init_refusal(run_dir.name, cfg):  # a setup run only as runs/setup (05 section 5)
        raise Exit(ENV, refusal)
    lock_path = paths.kernel_lock(tree)
    if not lock_path.exists():
        raise Exit(ENV, f"{lock_path} is missing: a run needs a locked kernel (EA-39)")
    lock = read_json(lock_path)
    if hashes.hash_kernel(tree / "decorum") != lock["kernel_sha256"]:
        raise Exit(ENV, "hash kernel differs from kernel.lock (EA-13)")
    slug = cfg["run"]["slug"]
    taken = sorted(p.name for d in (tree / "decorum" / "versions", tree / paths.OWN_REL / "versions")
                   for p in d.glob(f"v*-{slug}"))  # rules versions, and prompt versions (promote.VERSIONS_REL)
    if taken:
        raise Exit(ENV, f"versions of run slug {slug} already exist: {', '.join(taken)} (EA-33)")
    ev = cfg["eval"]
    if ev["concurrency_full"] + ev["concurrency_sentinel"] > ev["concurrency_total"] or \
            ev["concurrency_small"] > ev["concurrency_total"]:
        raise Exit(ENV, "eval concurrency values exceed eval.concurrency_total (EA-52)")
    if cfg["run"]["kind"] == "main" and max(cfg["finalists"]["top_k"] + 1, len(cfg["test"]["arms"])
                                             + len(cfg["test"]["optional_arms"])) > ev["concurrency_total"]:
        raise Exit(ENV, "a VALIDATION or TEST window would start more calls than eval.concurrency_total (EA-52)")
    if cfg["proposer"]["isolation_level"] != "container" and not cfg["proposer"]["isolation_accepted"]:
        raise Exit(ENV, "an isolation level below container needs proposer.isolation_accepted (EA-48)")
    dataset = load_dataset(tree, cfg["datasets"]["evolve"])
    sizes = [0, 0] if cfg["run"]["kind"] != "main" else \
        [len(load_dataset(tree, cfg["datasets"][s])["tasks"]) for s in ("validation", "test")]
    commit = git_head(tree)
    if commit is None:
        raise Exit(ENV, f"{tree} is not a git checkout: init records harness_commit and guides_commit")
    base = base_version(tree, cfg)
    if not base.is_dir():
        raise Exit(ENV, f"{base} is missing (run.base_version; the Silo base is v000-silo-base)")
    try:
        run_dir.mkdir(parents=True)  # exclusive: of two inits on one id, the second stops here
    except FileExistsError as e:
        raise Exit(ENV, f"{run_dir} exists") from e
    try:  # from here on the folder is this call's own: on any failure it is removed
        _create_run(run_dir, raw, cfg, lock, dataset, commit, base, reserved_final_usd(cfg, *sizes))
        archive = Archive(run_dir)
        ctx = _make_context(run_dir, archive)
        _claim_workspaces(ctx)  # 02 section 9.2: the run's workspace folder is its own
        archive.update_state(isolation_level=isolation(ctx, None))  # EA-48: the level measured at init
        spec = CallSpec("noise", 1, "c000", None, ev["concurrency_full"], ev["abort_after_invalid"])
        if ctx.backend.dry_run(_request(ctx, "c000", spec, cfg["budget"]["stage_caps_usd"]["full"])) != 0:
            raise Exit(ENV, "the evaluate.sh --dry-run pre-flight failed (EA-53)")
    except BaseException:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise
    ctx.log.event("init", kernel_sha256=lock["kernel_sha256"], harness_commit=commit, dataset=dataset["ref"],
                  run_cap_usd=cfg["budget"]["run_usd"])
    ctx.log.say(f"init {run_dir.name}: dataset {dataset['ref']}, cap ${cfg['budget']['run_usd']}, "
                f"reserved for finalists and test ${ctx.archive.spend()['reserved_final_usd']}")
    return OK


def _create_run(run_dir: Path, raw: bytes, cfg: dict, lock: dict, dataset: dict, commit: str, base: Path,
                reserved: float) -> None:
    (run_dir / "host").mkdir()
    (run_dir / "config.yaml").write_bytes(raw)
    (run_dir / "config.yaml").chmod(0o444)  # read-only after init; run refuses a changed copy by its hash
    archive = Archive(run_dir)
    shutil.copytree(base, archive.version_dir("c000"))
    archive.write_state({
        "run_id": run_dir.name, "created_at": utc_now(), "config_sha256": hashlib.sha256(raw).hexdigest(),
        "phase": "init", "kernel_sha256": lock["kernel_sha256"], "lock_commit": lock["commit"],
        "guides_commit": commit, "harness_commit": commit, "isolation_level": cfg["proposer"]["isolation_level"],
        "dataset": {"name": dataset["name"], "hash": dataset["hash"], "tasks": dataset["tasks"]},
        "next_candidate": 1, "round": 0, "current": None, "flagged": ["c000"], "full_passes_started": 0,
        "sentinel_cursor": {}, "full_start": None, "fresh_pending": [], "hold": None, "holds_released": [],
        "models_baseline": [], "run_cap_usd": cfg["budget"]["run_usd"], "cap_raises": [], "stop": None})
    archive.create(_new_meta("c000", version_name=read_json(base / "manifest.json")["name"],
                             version_sha256=hashes.hash_version(archive.version_dir("c000")), round=0, stage="done",
                             status="flagged"))
    archive.init_spend(cfg["budget"]["run_usd"], cfg["budget"]["rounds_usd"], reserved)
    digest.write_history(run_dir)  # 02 section 2.2: history.md exists from init on (empty until the noise run)


def cmd_noise(args: argparse.Namespace) -> int:
    with _session(args.run) as ctx:
        st = ctx.state()
        if st["phase"] not in ("init", "noise"):
            raise Exit(ENV, f"the noise run is over (phase {st['phase']})")
        if (ctx.run_dir / "task_classes.json").exists():
            ctx.log.say("the noise run is complete")
            return OK
        if st["stop"]:
            if st["stop"]["reason"] != "budget" or admit(ctx, "noise", len(ctx.dataset["tasks"])) is None:
                return _stop_exit(st["stop"]["reason"])
            ctx.archive.update_state(stop=None)
            ctx.log.event("stop_cleared", reason="budget")
        if refusal := order_gate.refusal(ctx.tree, ctx.config, "noise"):
            raise Exit(ENV, refusal)
        ctx.archive.update_state(phase="noise")
        run_noise(ctx)
        return OK


def cmd_run(args: argparse.Namespace) -> int:
    """EA-9 `run`: needs a complete noise run and no `noise_health` hold; with fewer than 2 never-passed or 5
    always-passed tasks there are no rounds (05 XP-13). The setup-check and signature gates are E7's."""
    if args.rounds is not None and args.rounds < 0:
        raise Exit(ENV, f"--rounds {args.rounds}: the number of rounds to start is 0 or more")
    with _session(args.run) as ctx:
        _startup(ctx)
        st = ctx.state()
        classes = ctx.run_dir / "task_classes.json"
        if st["phase"] in ("finalists", "test", "closed"):
            raise Exit(ENV, f"the rounds are over (phase {st['phase']}); run starts no round after them (02 section 12)")
        if st["phase"] not in ("noise", "rounds") or not classes.exists():
            raise Exit(ENV, "run needs a complete noise run (evolve.py noise)")
        if st["hold"] and st["hold"]["reason"] == "noise_health":
            raise Exit(HOLD, f"paused by the hold noise_health: {st['hold']['detail']}")
        counts = read_json(classes)["counts"]
        never_min, always_min = decisions.class_minimums(ctx.config)  # 2 and 5; explore 1 and sentinels_always
        flaky = decisions.flaky_targets(ctx.archive)
        targets = counts["never"] + (counts.get("flaky", 0) if flaky else 0)
        if not st["stop"] and (targets < never_min or counts["always"] < always_min):
            # 05 XP-13 remedy: no rounds; the base is the result (stop reason noise_remedy, 02 section 5.2).
            ctx.log.say(f"no rounds: the noise run found {targets} never-passed {'or flaky ' if flaky else ''}and "
                        f"{counts['always']} "
                        f"always-passed tasks (at least {never_min} and {always_min}, 05 XP-13); the base is the "
                        "result")
            _stop(ctx, "noise_remedy")
            return OK
        if refusal := order_gate.refusal(ctx.tree, ctx.config, "run"):
            raise Exit(ENV, refusal)
        if args.retest:
            if args.rounds is not None and args.rounds < 1:
                raise Exit(ENV, "--retest starts a round: --rounds must be 1 or more")
            if refusal := retest_refusal(ctx.archive, args.retest):
                raise Exit(ENV, refusal)
        ctx.archive.update_state(phase="rounds")
        return run_rounds(ctx, args.rounds, args.retest)


def cmd_status(args: argparse.Namespace) -> int:
    """EA-38. It shows a run whose `config.yaml` was edited (and says so) rather than refusing it."""
    archive = _existing_archive(args.run, frozen=False)
    st, spend, cfg = archive.state(), archive.spend(), archive.config()
    gate_decisions = decisions.GateDecisions(archive, _tree(archive.run_dir))
    current = st["current"] or "none"
    if st["current"] and (archive.candidates_dir / st["current"] / "meta.json").exists():
        current += f" ({archive.get(st['current'])['stage']})"
    hold = st["hold"]
    lines = [f"run {st['run_id']}  phase {st['phase']}  round {st['round']}  current {current}",
             "hold: none" if hold is None else f"hold: {hold['reason']} since {hold['at']}: {hold['detail']}",
             "stop: none" if st["stop"] is None else f"stop: {st['stop']['reason']} at {st['stop']['at']}"]
    if cfg["run"]["kind"] == "explore":
        settings = explore_settings.describe(explore_settings.read(archive.run_dir))
        lines.append(f"explore settings for the next round: {settings}; a flagged child is scored on its own full "
                     "pass (no fresh pass)")
    flagged = []
    for cid in st["flagged"]:
        meta = archive.get(cid)
        pending = " (fresh pass pending)" if cid in st["fresh_pending"] else \
            " (fresh pass failed)" if meta["fresh"]["state"] == "failed" else ""
        flagged.append(f"{cid} {meta['version_name']} score {gate_decisions.score(cid)}{pending}")
    lines.append("flagged: " + "; ".join(flagged))
    total, cap, reserved = spend["total_usd"], st["run_cap_usd"], spend["reserved_final_usd"]
    rounds_left = cfg["budget"]["rounds_usd"] - archive.spent(ROUND_BUCKETS)
    lines.append(f"spend: ${total:.2f} of the cap ${cap:.2f}; reserved for finalists and test ${reserved:.2f}; "
                 f"left ${cap - total - reserved:.2f} (for rounds ${min(cap - total - reserved, rounds_left):.2f})")
    lines.append("  by bucket: " + (", ".join(f"{b} ${u:.2f}" for b, u in spend["by_bucket"].items()) or "none"))
    fallback = cfg["eval"]["fallback_trial_cost_usd"]
    estimated = sum(e["usd"] if e["source"] == "estimate" else e["estimated_trials"] * fallback
                    for e in spend["entries"])
    share = estimated / total if total else 0.0
    lines.append(f"  estimated: ${estimated:.2f} ({share:.0%} of spend)")
    for raised in st["cap_raises"]:
        lines.append(f"cap raised {raised['at']}: ${raised['from_usd']} -> ${raised['to_usd']}: {raised['reason']}")
    try:
        _check_frozen_config(archive)
        lines.append("config: the copy frozen at init")
    except Exit as e:
        lines.append(f"config: {e.message}")
    problems = digest.check_layout(archive.run_dir)  # 02 section 2.2 (WE3.4)
    lines.append("layout: ok" if not problems else f"layout: {len(problems)} problem(s): " + "; ".join(problems[:20]))
    print("\n".join(lines))
    return OK


@contextmanager
def _locked_archive(arg: str) -> Iterator[Archive]:
    archive = _existing_archive(arg)
    with _run_lock(archive.run_dir):
        yield archive


def cmd_raise_cap(args: argparse.Namespace) -> int:
    """EA-50: the only way to raise `state.run_cap_usd`; the frozen `config.yaml` is not changed."""
    reason = (args.reason or "").strip()
    with _locked_archive(args.run) as archive:
        st = archive.state()
        if not reason:
            raise Exit(ENV, "raise-cap needs --reason")
        if not math.isfinite(args.usd):
            raise Exit(ENV, f"--usd {args.usd} is not a finite amount")
        if archive.config()["run"]["kind"] == "setup":
            raise Exit(ENV, "a setup run refuses raise-cap (EA-50)")
        ceiling = RAISE_CAP_CEILING * archive.config()["budget"]["run_usd"]
        if args.usd > ceiling:
            raise Exit(ENV, f"--usd {args.usd} is above {RAISE_CAP_CEILING} x budget.run_usd (${ceiling}); a raise is "
                            "irreversible, so a larger cap needs a new run (EA-50)")
        if args.usd <= st["run_cap_usd"] or args.usd < archive.spent():
            raise Exit(ENV, f"the new cap ${args.usd} must be above the cap in force ${st['run_cap_usd']} and the "
                            f"spend ${archive.spent()}")
        raised = {"at": utc_now(), "from_usd": st["run_cap_usd"], "to_usd": args.usd, "reason": reason}
        archive.update_state(run_cap_usd=args.usd, cap_raises=st["cap_raises"] + [raised])
        archive.set_run_cap(args.usd)
        Log(archive).event("raise_cap", level="warning", **raised)
        print(f"cap raised from ${raised['from_usd']} to ${args.usd}: {reason}")
    return OK


def cmd_readjudicate(args: argparse.Namespace) -> int:
    """EA-8: rebuild the inputs of `decide` from disk, decide again and print every difference from the stored
    `decision.json`, which is never rewritten. Strictly read-only: a candidate without its recorded
    `decision-inputs.json` is reported as having no recorded inputs (nothing is written, nothing newer than the
    decision is read). Exit 0 either way; the printout says whether anything differs."""
    archive = _existing_archive(args.run)
    cid = args.candidate
    stored = archive.decision(cid) if (archive.candidates_dir / cid / "meta.json").exists() else None
    if stored is None:
        raise Exit(ENV, f"{cid} has no decision.json")
    if archive.get(cid)["parent"] is None:
        print(f"{cid}: {stored['outcome']} in {stored['stage']} has no parent and nothing to adjudicate")
        return OK
    if archive.decision_inputs(cid) is None:  # strictly read-only: never written here, never newer data
        print(f"{cid}: {stored['outcome']}: no recorded inputs (host/{cid}/decision-inputs.json is missing); "
              "nothing to adjudicate")
        return OK
    reason = stored["outcome"].split(":", 1)[1] if stored["outcome"].startswith("void:") else None
    host_void = (reason, stored["stage"]) if reason in decisions.HOST_VOIDS else None
    again = decisions.GateDecisions(archive, _tree(archive.run_dir)).decide(cid, host_void)
    skip = {"schema_version", "decided_at", "id"}
    differences = [f"{key}: stored {json.dumps(stored.get(key))}, now {json.dumps(again.get(key))}"
                   for key in sorted((set(stored) | set(again)) - skip) if stored.get(key) != again.get(key)]
    print(f"{cid}: {stored['outcome']}: " + ("no difference" if not differences else
                                             f"{len(differences)} difference(s)"))
    for line in differences:
        print(f"  {line}")
    return OK


def cmd_promote(args: argparse.Namespace) -> int:
    """02 section 10, EA-33 to EA-35 (`loop/promote.py`): a failed precondition or git error exits 2 and changes
    nothing; a repeat is a no-op that records `promotion.state: done`."""
    with _locked_archive(args.run) as archive:
        try:
            line = promote.promote(archive, _tree(archive.run_dir), args.candidate)
        except promote.PromoteError as e:
            raise Exit(ENV, str(e)) from e
        commit = archive.get(args.candidate)["promotion"]["commit"]
        Log(archive).event("promote", candidate=args.candidate, commit=commit)
        print(line)
    return OK


def cmd_release_hold(args: argparse.Namespace) -> int:
    """EA-46: the only way a hold is cleared."""
    reason = (args.reason or "").strip()
    with _locked_archive(args.run) as archive:
        hold = archive.state()["hold"]
        if not reason:
            raise Exit(ENV, "release-hold needs --reason")
        if hold is None:
            raise Exit(ENV, "no hold is set")
        released = {**hold, "released_at": utc_now(), "release_reason": reason}
        archive.update_state(hold=None, holds_released=archive.state()["holds_released"] + [released])
        Log(archive).event("hold_released", level="warning", reason=hold["reason"], release_reason=reason)
        print(f"hold {hold['reason']} released: {reason}")
    return OK


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="evolve.py", description="The Evolver loop (02 section 3, EA-9).")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, func, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--run", required=True, help="run id, or the path of the run folder")
        sub.set_defaults(func=func)
        return sub

    command("init", cmd_init, "create a run").add_argument("--config", help="configuration (default loop/config.yaml)")
    command("noise", cmd_noise, "the noise run of the base version")
    run = command("run", cmd_run, "the rounds")
    run.add_argument("--rounds", type=int, help="start at most n rounds")
    run.add_argument("--retest", metavar="cNNN", help="explore runs: the first round re-tests this void candidate's "
                                                      "proposal (no proposer session)")
    command("status", cmd_status, "show the run")
    raise_cap = command("raise-cap", cmd_raise_cap, "raise the run's hard cap")
    raise_cap.add_argument("--usd", type=float, required=True)
    raise_cap.add_argument("--reason")
    command("release-hold", cmd_release_hold, "clear a hold").add_argument("--reason")
    command("finalists", finalists.cmd_finalists, "VALIDATION of the finalists and the plan of the test (05 XP-16)")
    command("test", finalists.cmd_test, "the single TEST window (05 XP-21)")
    command("report", finalists.cmd_report, "the tables and figures of 05 section 16")
    setup_check.add_arguments(command("setup-check", setup_check.cmd_setup_check, "the setup check (05 section 5)"))
    command("handover", handover.cmd_handover, "the noise run's hand-over bundle for phase 1 (05 XP-12)")
    command("audit", audit.cmd_audit, "audit of the archive and the ledger (Q-E8-4)")
    command("preflight", preflight.cmd_preflight, "the free pre-flight checks before the noise run (Q-E8-1)")
    command("readjudicate", cmd_readjudicate, "decide a candidate again from disk (EA-8)").add_argument("candidate")
    command("promote", cmd_promote, "commit a flagged candidate on evolver/main (02 section 10)").add_argument(
        "candidate")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:  # a usage error is exit 2 (EA-9); --help is 0
        return int(e.code or 0)
    try:
        return args.func(args)
    except Exit as e:
        if e.message:
            print(f"evolve.py {args.command}: {e.message}", file=sys.stderr)
        return e.code
    except OSError as e:  # a run folder that cannot be read or written (a removed file, a read-only folder): exit 2
        where = e.filename or "a file of the run"
        print(f"evolve.py {args.command}: cannot use {where}: {e.strerror or e}; nothing was rewritten past it; "
              "repair the run folder (files, permissions) and run the command again", file=sys.stderr)
        return ENV


if __name__ == "__main__":
    sys.exit(main())
