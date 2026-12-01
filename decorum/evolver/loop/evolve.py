"""`evolve.py`: the Evolver's command line and the round as a state machine (02 sections 3, 4 and 7; 06 E1).

Commands, each with `--run <id>` (an id under `decorum/evolver/runs/`, or the path of a run folder, which must be
`<tree>/decorum/evolver/runs/<id>`; the tree the run uses is the checkout that holds that folder):

    init --run <id> [--config f]     create the run, freeze its configuration, seed c000 (EA-4, EA-9, EA-33)
    noise --run <id>                 the noise run: noise.passes separate one-pass calls (EA-49), then
                                     task_classes.json and the health checks (05 XP-13)
    run --run <id> [--rounds n]      the rounds; always resumes (EA-14)
    status --run <id>                EA-38
    raise-cap --run <id> --usd X --reason "..."     EA-50
    release-hold --run <id> --reason "..."          EA-46
    readjudicate <cNNN> --run <id>   EA-8: decide again from disk and print any difference; never rewrites
    promote <cNNN> --run <id>        02 section 10: commit a flagged version on evolver/main after the rounds
    finalists | test | report --run <id>            05 sections 8 to 16 (`loop/finalists.py`)

Exit codes (EA-9): 0 stopped normally; 1 crash; 2 usage or environment; 3 stopped by a cap; 4 paused by a hold.

The decisions of a round are taken behind a narrow seam, `Decisions` (below), answered by `select.py` and
`gates.py` through `loop/decisions.py`. The proposer is the other seam (`Proposer`). Both, and the backend, are
made in `_make_context`. Until E4 and E5 the run uses `backend: fake` with `proposer.kind: fake` only: the real
`evaluate.sh` backend arrives in E5, the real proposer in E4.
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import difflib
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

import yaml

from loop import dataset_file, decisions, digest, finalists, hashes, promote
from loop.archive import (ROUND_BUCKETS, Archive, call_number, money, read_json, trial_cost, utc_now,
                          write_json_atomic, write_text_atomic)
from loop.backend import Backend, CheckResult, EvalRequest, EvalResult, git_head

EVOLVER = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = EVOLVER / "loop" / "config.yaml"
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
    "proposer": ("kind", "fallback_cost_usd", "isolation_level", "isolation_accepted"),
    "gates": ("sentinels_treatment", "sentinels_always"),
    "budget": ("run_usd", "rounds_usd", "stage_caps_usd"),
    "stop": ("max_full_passes", "max_rounds"),
    "noise": ("passes",),
    "workspace": ("root", "keep"),
}
MAIN_RUN_KEYS = {"datasets": ("validation", "test"), "finalists": ("top_k", "validation_passes"),
                 "test": ("attempts", "arms", "optional_arms")}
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
    when its baseline is gone); `gate` is the host's full `check.sh` run (EA-54)."""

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


class Proposer(Protocol):
    """The proposer session (02 section 9.2; E4's `proposer.py`). A session returns the fields of `result-N.json`
    (02 section 5.11) except `log`; `cost_usd` is None when no cost could be parsed (the host charges the
    fallback, EA-23)."""

    def run(self, ws: Path, context: dict, log: Path) -> dict: ...

    def repair(self, ws: Path, context: dict, log: Path, session_id: str, check_result: Path) -> dict: ...

    def parse_cost(self, log: Path) -> tuple[float, str] | None: ...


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


# ---------------------------------------------------------------------------------------------- money
def stage_reserve(cfg: dict, bucket: str, trials: int) -> float:
    """EA-22: what a paid state must find available: its planned trials times `eval.fallback_trial_cost_usd`,
    or `proposer.fallback_cost_usd` for a proposer session. There is no fixed-dollar reserve (D1)."""
    if bucket in ("proposer", "repair"):
        return money(cfg["proposer"]["fallback_cost_usd"])
    return money(trials * cfg["eval"]["fallback_trial_cost_usd"])


def round_reserve(cfg: dict, n_tasks: int) -> float:
    """EA-22: the proposer fallback plus the planned trials of one round up to its decision: canary 3, full pass,
    sentinels, confirmation 3 (31 trials and $56.50 with the defaults)."""
    sentinels = cfg["gates"]["sentinels_treatment"] + cfg["gates"]["sentinels_always"]
    return money(cfg["proposer"]["fallback_cost_usd"] + stage_reserve(cfg, "full", 3 + n_tasks + sentinels + 3))


def reserved_final_usd(cfg: dict, n_validation: int, n_test: int) -> float:
    """EA-50: the money kept for VALIDATION and TEST, at the fallback trial cost: (top_k + 1) finalists x
    validation passes x the validation split, plus each main arm's attempts and each optional arm's one attempt
    over the test split. A setup run keeps nothing (it refuses `finalists` and `test`)."""
    if cfg["run"]["kind"] == "setup":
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


def _call_cap(ctx: Ctx, bucket: str, left: float, already_spent: float) -> float:
    """The `--max-cost-usd` of a call (EA-22 table, EA-49): the smaller of its stage cap and the money left."""
    caps = ctx.config["budget"]["stage_caps_usd"]
    cap = min(caps["full" if bucket == "noise" else bucket], left)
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


def _round_admission(ctx: Ctx) -> float | None:
    left = money_left(ctx, rounds=True)
    return left if left >= round_reserve(ctx.config, len(ctx.dataset["tasks"])) else None


def should_stop(ctx: Ctx) -> str | None:
    """EA-27, checked before each round: caps, `max_full_passes`, `max_rounds`, a `STOP` file, and two proposer
    launch failures in a row (EA-32 h). SEL-6 is answered by `select_parent`. Rejections never stop the run."""
    st, cfg = ctx.state(), ctx.config
    outcomes = [m["outcome"] for m in ctx.archive.all() if m["id"] != "c000"]
    if _round_admission(ctx) is None:
        return "budget"
    if st["full_passes_started"] >= cfg["stop"]["max_full_passes"]:
        return "max_full_passes"
    if st["round"] >= cfg["stop"]["max_rounds"]:
        return "max_rounds"
    if (ctx.run_dir / "STOP").exists():
        return "stop_file"
    if outcomes[-2:] == ["void:proposer_failed"] * 2:
        return "proposer_unavailable"
    return None


# --------------------------------------------------------------------------------------------- checks
def _check_kernel(ctx: Ctx) -> None:
    """EA-13: `hash kernel` of the tree equals `state.kernel_sha256` and `kernel.lock` (a relock voids the run)."""
    lock_path = ctx.tree / "decorum" / "evolver" / "kernel.lock"
    if not lock_path.exists():
        raise Exit(ENV, f"{lock_path} is missing (EA-39)")
    locked = read_json(lock_path)["kernel_sha256"]
    current = hashes.hash_kernel(ctx.tree / "decorum")
    if not current == locked == ctx.state()["kernel_sha256"]:
        raise Exit(ENV, "the kernel hash differs from the run's or from kernel.lock: a relock voids the run (EA-13)")


def _check_paid(ctx: Ctx, cid: str) -> None:
    """EA-13, before a paid state (or a noise call): the kernel, the archived versions the state runs, no `STOP`
    file, no hold that blocks it (EA-46). A `STOP` file found here pauses before the paid call and leaves the
    round or the noise run resumable; only between rounds is it a stop (EA-27)."""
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


def _startup(ctx: Ctx) -> None:
    """EA-14, EA-15: a crash in `select` (a candidate folder without `meta.json`, or `state.current` naming a
    folder that was never created) becomes `void:interrupted`, and its id is not reused; then the flagged list
    and the in-progress candidate must agree with `state.json`."""
    for old in ctx.archive.candidates_dir.glob("c*/.version.old"):  # killed between the two renames of _snapshot
        if not (old.parent / "version").exists():
            old.replace(old.parent / "version")
            ctx.log.event("snapshot_restored", level="warning", candidate=old.parent.name)
    current = ctx.state()["current"]
    if current and not (ctx.archive.candidates_dir / current).is_dir():
        (ctx.archive.candidates_dir / current).mkdir(parents=True)  # killed between state.json and the folder
    for cid in ctx.archive.meta_less_ids():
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
    metas = ctx.archive.all()
    stray = [m["id"] for m in metas if m["status"] == "in_progress" and m["id"] != current]
    flagged = sorted(m["id"] for m in metas if m["status"] == "flagged" and m["id"] != current)
    if stray or flagged != sorted(f for f in st["flagged"] if f != current):
        raise Exit(ENV, f"meta.json files disagree with state.json (flagged {flagged} against {st['flagged']}, "
                        f"in progress {stray}) (EA-15)")


# ------------------------------------------------------------------------------------------------ calls
def _out(ctx: Ctx, cid: str, spec: CallSpec) -> Path:
    return ctx.archive.host_dir / cid / "eval" / f"{spec.bucket}-{spec.n}"


def _rel(ctx: Ctx, path: Path) -> str:
    return str(path.relative_to(ctx.run_dir))


def _request(ctx: Ctx, cid: str, spec: CallSpec, max_cost: float) -> EvalRequest:
    """The call of `spec`, with `--resume` when its out folder already holds a `results.json` (EA-14)."""
    out = _out(ctx, cid, spec)
    return EvalRequest(version_dir=ctx.archive.version_dir(spec.owner), dataset=ctx.dataset["path"], out=out,
                       bucket=spec.bucket, candidate=cid, concurrency=spec.concurrency, max_cost_usd=max_cost,
                       version_sha256=ctx.archive.get(spec.owner)["version_sha256"], tasks=spec.tasks,
                       abort_after_invalid=spec.abort_after_invalid, resume=(out / "results.json").exists(),
                       models_baseline=tuple(ctx.state()["models_baseline"]))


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


def _evaluate_state(ctx: Ctx, cid: str, specs: list[CallSpec], *,
                    resume_stopped: bool = False) -> list[EvalResult] | None:
    """Run the calls of one paid state (one, or the two of a stage 2 window) and charge them. Calls that already
    ended are read, not repeated. Returns None when the state is not admitted (EA-22)."""
    results: list[EvalResult | None] = [_final(ctx, cid, s, resume_stopped) for s in specs]
    todo = [i for i, r in enumerate(results) if r is None]
    if todo:
        _check_paid(ctx, cid)
        own = sum(_entry_usd(ctx, cid, specs[i]) for i in todo)
        bucket = specs[todo[0]].bucket
        left = admit(ctx, bucket, sum(_planned(ctx, specs[i]) for i in todo), own)
        if left is None:
            return None
        requests = []
        for i in todo:
            cap = _call_cap(ctx, specs[i].bucket, left, _entry_usd(ctx, cid, specs[i]))
            left -= cap
            requests.append(_request(ctx, cid, specs[i], cap))
        for i, result in zip(todo, _launch(ctx, cid, requests)):
            results[i] = result
    for spec, result in zip(specs, results):
        _charge_call(ctx, cid, spec, result)
    for result in results:
        if result.status in ("env_error", "unlocked"):
            raise Exit(ENV, f"{_rel(ctx, result.request.out)}: evaluate.sh "
                            f"{'returned unlocked results (EA-39)' if result.status == 'unlocked' else 'exited 2'}")
    return results


def _launch(ctx: Ctx, cid: str, requests: list[EvalRequest]) -> list[EvalResult]:
    """Start the calls (two together in one window, EA-29), then give each crashed call one `--resume` call
    (EA-17). A call that fails again is infra-broken; its status stays `crash`."""
    def progress(req: EvalRequest, results: dict) -> None:
        _charge_trials(ctx, cid, req, _trials_of(results), results["backend"], final=False)

    if len(requests) == 2:
        results = list(ctx.backend.evaluate_pair(requests[0], requests[1], on_progress=progress))
    else:
        results = [ctx.backend.evaluate(requests[0], on_progress=progress)]
    for i, result in enumerate(results):
        _after_call(ctx, cid, result)
        if result.status == "crash":
            retry = replace(result.request, resume=True, models_baseline=tuple(ctx.state()["models_baseline"]))
            results[i] = ctx.backend.evaluate(retry, on_progress=progress)
            _after_call(ctx, cid, results[i])
    return results


def _after_call(ctx: Ctx, cid: str, result: EvalResult) -> None:
    """Log the call (EA-36) and act on its fingerprint (EA-46): the first returned model ids become
    `state.models_baseline`; a later change sets the hold `model_changed`. Returned ids that are a subset of the
    baseline are no change for the hold (a short canary whose members never spoke returns only the manager's id),
    though the fingerprint line keeps `backend.models_changed`'s stricter flag for the audit."""
    fp = result.fingerprint
    seconds = (datetime.fromisoformat(result.ended_at) - datetime.fromisoformat(result.started_at)).total_seconds()
    ctx.log.event("call", candidate=cid, state=ctx.archive.get(cid)["stage"],
                  command=" ".join(ctx.backend.command(result.request)), exit_code=result.exit_code,
                  timed_out=result.timed_out, seconds=seconds, out=fp["out"], status=result.status,
                  problem=result.problem)
    baseline = ctx.state()["models_baseline"]
    if not baseline and fp["models_returned"]:
        ctx.archive.update_state(models_baseline=fp["models_returned"])
    elif fp["model_changed"] and not set(fp["models_returned"]) <= set(baseline):
        set_hold(ctx, "model_changed", f"{fp['out']} returned {fp['models_returned']}, baseline {baseline}")


def _planned(ctx: Ctx, spec: CallSpec) -> int:
    return len(spec.tasks) if spec.tasks is not None else len(ctx.dataset["tasks"])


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
             sentinel_kinds: dict[str, str] | None = None) -> None:
    """Store a call's trials as attempts of `owner` (EA-19); results that are unusable are never collected."""
    if result.results is None or result.problem is not None:
        return
    ctx.archive.add_attempts(owner, result.results, stage, ctx.dataset["ref"], out=_rel(ctx, result.request.out),
                             for_candidate=for_candidate, sentinel_kinds=sentinel_kinds)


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
    """EA-22: a paid state that is not admitted, or a call stopped by `max_cost`: `void:budget` and the run stops
    once the candidate is recorded."""
    _stop(ctx, "budget")
    return _end(ctx, cid, ("budget", stage))


# -------------------------------------------------------------------------------------------- workspace
def _workspace(ctx: Ctx, cid: str) -> Path:
    """EA-7: `<workspace.root>/<run-id>/<cNNN>/`."""
    return Path(ctx.config["workspace"]["root"]).expanduser() / ctx.run_dir.name / cid


def _build_workspace(ctx: Ctx, cid: str) -> Path | None:
    """E1's stand-in for E4's `workspace.create` (EA-47): the parent (and `v000-base`) under
    `repo/decorum/versions/`, the child made by `new_version.sh`, `out/`, `tmp/`, `home/` and `evidence/` with
    `history.md`. None when `new_version.sh` fails."""
    meta = ctx.archive.get(cid)
    ws = _workspace(ctx, cid)
    shutil.rmtree(ws, ignore_errors=True)
    versions = ws / "repo" / "decorum" / "versions"
    versions.mkdir(parents=True)
    shutil.copytree(ctx.archive.version_dir(meta["parent"]), versions / meta["parent_version_name"])
    if meta["parent"] != "c000":
        shutil.copytree(ctx.archive.version_dir("c000"), versions / ctx.archive.get("c000")["version_name"])
    for folder in ("out", "tmp", "home", "evidence"):
        (ws / folder).mkdir()
    if (ctx.run_dir / "history.md").exists():
        shutil.copy2(ctx.run_dir / "history.md", ws / "evidence" / "history.md")
    if ctx.backend.new_version(meta["parent_version_name"], meta["version_name"], versions, ws / "repo") != 0:
        return None
    write_json_atomic(_baseline_path(ctx, cid), _tree_digest(ws / "repo"))
    return ws


def _baseline_path(ctx: Ctx, cid: str) -> Path:
    """The workspace's baseline before the session: E1's stand-in for E4's one-commit repository (EA-47 step 5,
    `meta.proposer.baseline_commit`), a map of every file under `repo/` to its SHA-256."""
    return _proposer_dir(ctx, cid) / "workspace-baseline.json"


def _tree_digest(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _changed_paths(ctx: Ctx, cid: str, ws: Path) -> list[str] | None:
    """Paths under `repo/` added, changed or deleted since the baseline (EA-32 e), or None without one."""
    if not _baseline_path(ctx, cid).exists():
        return None
    before, after = read_json(_baseline_path(ctx, cid)), _tree_digest(ws / "repo")
    return sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))


def _ensure_workspace(ctx: Ctx, cid: str) -> Path:
    """The workspace of a candidate that is past `propose`; rebuilt with the archived child after a crash."""
    ws = _workspace(ctx, cid)
    if ws.is_dir():
        return ws
    if _build_workspace(ctx, cid) is None:
        raise Exit(ENV, f"{cid}: new_version.sh failed while rebuilding the workspace")
    child = ws / "repo" / "decorum" / "versions" / ctx.archive.get(cid)["version_name"]
    shutil.rmtree(child)
    shutil.copytree(ctx.archive.version_dir(cid), child)
    return ws


def _context(ctx: Ctx, cid: str) -> dict:
    """What a proposer session is told (the Proposer seam; E4 renders `TASK.md` from it): the round, the versions,
    the parent's never-passed tasks, and the failure digest and candidates table of 04 sections 7.3 and 7.4,
    computed at PROPOSE (the digest is also saved as `host/<id>/proposer/failure-digest.md`)."""
    meta = ctx.archive.get(cid)
    treatment = meta["s_snapshot"]["never"][:2] or ctx.dataset["tasks"][:2]
    inputs = decisions.proposer_inputs(ctx.archive, cid)
    write_text_atomic(_proposer_dir(ctx, cid) / "failure-digest.md", inputs["failure_digest"])
    return {"candidate": cid, "round": meta["round"], "parent": meta["parent_version_name"],
            "child": meta["version_name"], "treatment": treatment,
            "repos": {t: m["repo"] for t, m in ctx.dataset["task_meta"].items()}, **inputs}


def _snapshot(ctx: Ctx, cid: str, ws: Path) -> None:
    """Copy the child from the workspace to `candidates/<id>/version/` and record its hash (EA-45 step 2)."""
    meta = ctx.archive.get(cid)
    dest = ctx.archive.version_dir(cid)
    tmp, old = dest.with_name(".version.tmp"), dest.with_name(".version.old")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    shutil.copytree(ws / "repo" / "decorum" / "versions" / meta["version_name"], tmp)
    if dest.exists():
        dest.replace(old)
    tmp.replace(dest)
    shutil.rmtree(old, ignore_errors=True)
    ctx.archive.update(cid, version_sha256=hashes.hash_version(dest))


def _version_diff(old: Path, new: Path) -> str:
    """The unified diff of two version folders, new files included (`workspace.diff` until E4's git diff)."""
    names = sorted({p.relative_to(old) for p in old.rglob("*") if p.is_file()}
                   | {p.relative_to(new) for p in new.rglob("*") if p.is_file()})
    chunks = []
    for name in names:
        before, after = ((d / name).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                         if (d / name).is_file() else [] for d in (old, new))
        chunks.extend(difflib.unified_diff(before, after, f"a/{name}", f"b/{name}"))
    return "".join(chunks)


def _proposer_dir(ctx: Ctx, cid: str) -> Path:
    return ctx.archive.host_dir / cid / "proposer"


def _charge_session(ctx: Ctx, cid: str, turn: int, cost: tuple[float, str] | None) -> tuple[float, str]:
    """EA-23: a session's cost from the CLI or tokens, else `proposer.fallback_cost_usd`, logged as a warning."""
    bucket = "proposer" if turn == 1 else "repair"
    if cost is None:
        cost = (ctx.config["proposer"]["fallback_cost_usd"], "estimate")
        ctx.log.event("cost_estimated", level="warning", candidate=cid, state="propose" if turn == 1 else "repair",
                      usd=cost[0], reason="the session log holds no cost: charged proposer.fallback_cost_usd")
    usd, source = cost
    ctx.archive.charge({"id": _entry_id(cid, bucket, 1), "bucket": bucket, "candidate": cid, "usd": usd,
                        "source": source, "trials": 0, "estimated_trials": 0,
                        "ref": _rel(ctx, _proposer_dir(ctx, cid) / f"session-{turn}.jsonl")})
    ctx.log.event("charge", candidate=cid, entry=_entry_id(cid, bucket, 1), usd=money(usd), source=source)
    return usd, source


def _finish_session(ctx: Ctx, cid: str, turn: int, ws: Path, result: dict) -> None:
    """The writes of `propose` and `repair` in the fixed order of EA-45, `result-N.json` last."""
    meta = ctx.archive.get(cid)
    parsed = (result["cost_usd"], result["cost_source"]) if (result["cost_usd"] or 0) > 0 else None
    usd, source = _charge_session(ctx, cid, turn, parsed)  # 1
    _snapshot(ctx, cid, ws)  # 2
    for name in ("proposal.md", "check_plan.json"):  # 3
        if (ws / "out" / name).is_file():
            write_text_atomic(ctx.archive.candidates_dir / cid / name,
                              (ws / "out" / name).read_text(encoding="utf-8", errors="replace"))
    parent_copy = ws / "repo" / "decorum" / "versions" / meta["parent_version_name"]  # 4
    write_text_atomic(_proposer_dir(ctx, cid) / "workspace.diff",
                      _version_diff(parent_copy, ctx.archive.version_dir(cid)))
    previous = meta["proposer"] or {}
    proposer = {"model": result["model"], "session_id": previous.get("session_id", result["session_id"]),
                "timed_out": bool(previous.get("timed_out")) or result["timed_out"], "repaired": turn == 2,
                "duration_sec": previous.get("duration_sec", 0) + result["duration_sec"], "baseline_commit": None}
    ctx.archive.update(cid, proposer=proposer, isolation_level=result["isolation_level"])  # 5
    ctx.backend.fault_point(f"{'propose' if turn == 1 else 'repair'}:before_marker")
    write_json_atomic(_proposer_dir(ctx, cid) / f"result-{turn}.json", {  # 6, the marker
        "schema_version": 1, "session_id": result["session_id"], "model": result["model"],
        "started_at": result["started_at"], "ended_at": result["ended_at"], "duration_sec": result["duration_sec"],
        "exit_code": result["exit_code"], "timed_out": result["timed_out"], "launch_failed": result["launch_failed"],
        "isolation_level": result["isolation_level"], "cost_usd": money(usd), "cost_source": source,
        "log": _rel(ctx, _proposer_dir(ctx, cid) / f"session-{turn}.jsonl")})


# ------------------------------------------------------------------------------------------------ states
def _st_select(ctx: Ctx, cid: str) -> str:
    return "propose"  # meta.json, the marker, exists


def _st_propose(ctx: Ctx, cid: str) -> str:
    """The session writes its log first; so a log without `result-1.json` is a session the host lost (crash
    table: `void:interrupted`, charged as EA-23 says), while a pause before the session left no log and simply
    re-enters `propose`."""
    log = _proposer_dir(ctx, cid) / "session-1.jsonl"
    if (_proposer_dir(ctx, cid) / "result-1.json").exists():
        return "stage0"
    if log.exists():
        _charge_session(ctx, cid, 1, ctx.proposer.parse_cost(log))
        return _end(ctx, cid, ("interrupted", "propose"))
    _check_paid(ctx, cid)
    if admit(ctx, "proposer", 0) is None:
        return _void_budget(ctx, cid, "propose")
    ws = _build_workspace(ctx, cid)
    if ws is None:
        return _end(ctx, cid, ("workspace_failed", "propose"))
    result = _run_turn(ctx, cid, 1, lambda: ctx.proposer.run(ws, _context(ctx, cid), log))
    if result["launch_failed"]:
        return _end(ctx, cid, ("proposer_failed", "propose"))
    _finish_session(ctx, cid, 1, ws, result)
    return "stage0"


def _st_stage0(ctx: Ctx, cid: str) -> str:
    """G0.1 to G0.9. The host runs the full gate on its own copy of the child, with the parent beside it (EA-54),
    and hands the try to the `stage0` decision. Free and deterministic, so a resumed `stage0` runs its try
    again."""
    meta = ctx.archive.get(cid)
    try_n = 2 if (_proposer_dir(ctx, cid) / "result-2.json").exists() else 1
    host_try = ctx.archive.host_dir / cid / "stage0" / f"try-{try_n}"
    shutil.rmtree(host_try, ignore_errors=True)
    shutil.copytree(ctx.archive.version_dir(cid), host_try / meta["version_name"])
    shutil.copytree(ctx.archive.version_dir(meta["parent"]), host_try / meta["parent_version_name"])
    (host_try / "tmp").mkdir()
    for _ in range(2):  # 02 section 6.2: exit 2 is run once more; again 2 stops the run
        check = ctx.backend.check(host_try / meta["version_name"], host_try, {"TMPDIR": str(host_try / "tmp")})
        if check.exit_code != 2:
            break
    else:
        raise Exit(ENV, f"{cid}: check.sh exited 2 twice")
    ws = _ensure_workspace(ctx, cid)
    candidate = ctx.archive.candidates_dir / cid
    result = ctx.decisions.stage0(cid, Stage0Context(
        try_number=try_n, child_name=meta["version_name"], proposal=_read_bytes(candidate / "proposal.md"),
        plan=_read_bytes(candidate / "check_plan.json"), changed_paths=_changed_paths(ctx, cid, ws),
        parent_dir=ctx.archive.version_dir(meta["parent"]), child_dir=ctx.archive.version_dir(cid),
        parent_sha256=ctx.archive.get(meta["parent"])["version_sha256"], child_sha256=meta["version_sha256"],
        gate=check))
    findings = result["findings"]
    records = check.records + [{"step": f["id"], "status": "fail", "code": f["code"], "message": f["message"],
                                "file": f.get("file"), "line": f.get("line"), "key": f.get("key"), "seconds": 0}
                               for f in findings]
    if result["size"] is not None:
        ctx.archive.update(cid, size=result["size"])
    ctx.backend.fault_point("stage0:before_marker")
    write_json_atomic(candidate / "stage0" / "check-result.json", records)
    if not findings:
        return "canary"
    if result["repair"]:
        return "repair"
    return _end(ctx, cid)


def _read_bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _st_repair(ctx: Ctx, cid: str) -> str:
    """The repair turn (EP-35). As in `propose`, its log is written first: a log without `result-2.json` is a
    turn the host lost (crash table: it counts as used; charge, snapshot what is on disk, run try 2); a pause
    before the turn left no log and re-enters `repair`."""
    meta = ctx.archive.get(cid)
    log = _proposer_dir(ctx, cid) / "session-2.jsonl"
    if (_proposer_dir(ctx, cid) / "result-2.json").exists():
        return "stage0"
    ws = _ensure_workspace(ctx, cid)
    if log.exists():
        now = utc_now()
        cost = ctx.proposer.parse_cost(log)
        result = {"session_id": meta["proposer"]["session_id"], "model": meta["proposer"]["model"],
                  "started_at": now, "ended_at": now, "duration_sec": 0, "exit_code": None, "timed_out": False,
                  "launch_failed": False, "isolation_level": meta["isolation_level"],
                  "cost_usd": cost[0] if cost else None, "cost_source": cost[1] if cost else None}
    else:
        _check_paid(ctx, cid)
        if admit(ctx, "repair", 0) is None:
            return _void_budget(ctx, cid, "repair")
        check_result = ws / "out" / "check-result.json"
        shutil.copy2(ctx.archive.candidates_dir / cid / "stage0" / "check-result.json", check_result)
        result = _run_turn(ctx, cid, 2, lambda: ctx.proposer.repair(ws, _context(ctx, cid), log,
                                                                   meta["proposer"]["session_id"], check_result))
        if result["launch_failed"]:
            return _end(ctx, cid, ("proposer_failed", "repair"))
    _finish_session(ctx, cid, 2, ws, result)
    return "stage0"


def _run_turn(ctx: Ctx, cid: str, turn: int, launch) -> dict:
    """Run one proposer turn after writing its (empty) log, the mark that the session started. A launch failure
    (EA-32 h) is charged only when its log holds a cost; otherwise nothing was spent and nothing is recorded."""
    log = _proposer_dir(ctx, cid) / f"session-{turn}.jsonl"
    write_text_atomic(log, "")
    result = launch()
    state = "propose" if turn == 1 else "repair"
    ctx.log.event("session", candidate=cid, state=state, log=_rel(ctx, log), exit_code=result["exit_code"],
                  timed_out=result["timed_out"], launch_failed=result["launch_failed"])
    if result["launch_failed"] and (cost := ctx.proposer.parse_cost(log)) is not None:
        _charge_session(ctx, cid, turn, cost)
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
    if not st["full_start"] or st["full_start"]["candidate"] != cid:
        _check_paid(ctx, cid)
        sentinels = cfg["gates"]["sentinels_treatment"] + cfg["gates"]["sentinels_always"]
        if admit(ctx, "full", len(ctx.dataset["tasks"]) + sentinels) is None:
            return _void_budget(ctx, cid, "full")
        treatment, always, cursor = ctx.decisions.pick_sentinels(cid)
        ctx.archive.update_state(
            full_start={"candidate": cid, "sentinel_treatment": treatment, "sentinel_always": always},
            sentinel_cursor={**st["sentinel_cursor"], meta["parent"]: cursor},
            full_passes_started=st["full_passes_started"] + 1)
    ctx.backend.fault_point("full:after_full_start")
    start = ctx.state()["full_start"]
    abort = cfg["eval"]["abort_after_invalid"]
    specs = [CallSpec("full", 1, cid, None, cfg["eval"]["concurrency_full"], abort),
             CallSpec("sentinel", 1, meta["parent"], tuple(start["sentinel_treatment"] + start["sentinel_always"]),
                      cfg["eval"]["concurrency_sentinel"], None)]
    results = _evaluate_state(ctx, cid, specs)
    if results is None:
        return _void_budget(ctx, cid, "full")
    full, sentinels = results
    kinds = {**{t: "always" for t in start["sentinel_always"]}, **{t: "treatment" for t in start["sentinel_treatment"]}}
    _collect(ctx, cid, full, "full")
    _collect(ctx, meta["parent"], sentinels, "sentinel", for_candidate=cid, sentinel_kinds=kinds)
    if "max_cost" in (full.status, sentinels.status):
        return _void_budget(ctx, cid, "full")
    gate = ctx.decisions.full(cid)
    trigger = gate["sentinel"]["trigger"]
    if trigger:  # G2.6: the hold is set even when the round ends here; it blocks only the next SELECT
        set_hold(ctx, "sentinel_drift", f"drift trigger {trigger} in the round of {cid} (parent {meta['parent']})")
    ctx.backend.fault_point("full:before_marker")
    ctx.archive.update(cid, sentinel=gate["sentinel"])
    decisions.write_evidence(ctx.archive, cid, meta["parent"])
    if gate["outcome"]:
        return _end(ctx, cid)
    return "parent_rerun" if trigger else "confirm"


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
    return "fresh" if flagged and ctx.config["run"]["kind"] != "setup" else "record"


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
    results = _evaluate_state(ctx, cid, [spec], resume_stopped=resume_stopped)
    pending = set(ctx.state()["fresh_pending"])
    tries = meta["fresh"]["tries"]
    budget = results is None
    if budget:
        fresh = {"state": "pending", "tries": tries}
    else:
        _collect(ctx, cid, results[0], "fresh")
        status = results[0].status
        budget = status == "max_cost"
        if budget:
            fresh = {"state": "pending", "tries": tries}
        else:
            tries += 1
            fresh = {"state": "done" if status == "complete" else "failed" if tries >= 2 else "pending",
                     "tries": tries}
    ctx.backend.fault_point("fresh:before_marker")
    ctx.archive.update(cid, fresh=fresh)
    if fresh["state"] == "pending":
        pending.add(cid)
    else:
        pending.discard(cid)
    ctx.archive.update_state(fresh_pending=sorted(pending))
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
    """Set the status from the decision, rebuild the evidence, remove the workspace. Nothing is promoted
    (02 section 10); filing hook requests (EA-44) arrives with E4."""
    outcome = ctx.archive.decision(cid)["outcome"]
    for leftover in (ctx.archive.candidates_dir / cid).glob(".version.*"):  # a snapshot cut short by a crash
        shutil.rmtree(leftover)
    ctx.archive.update(cid, status=outcome.split(":")[0], outcome=outcome, costs=_costs(ctx, cid))
    decisions.write_evidence(ctx.archive, cid, ctx.archive.get(cid)["parent"])
    if not ctx.config["workspace"]["keep"]:
        shutil.rmtree(_workspace(ctx, cid), ignore_errors=True)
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


def _new_round(ctx: Ctx, selection: dict) -> str:
    """State `select` (EA-11): `state.json` first (`next_candidate`, `current`, `round`), then the folder and
    `meta.json`, the marker."""
    cid = ctx.archive.allocate()
    ctx.backend.fault_point("select:before_marker")
    parent = ctx.archive.get(selection["parent"])
    ctx.archive.create(_new_meta(cid, version_name=_version_name(ctx, cid), parent=parent["id"],
                                 parent_version_name=parent["version_name"], parent_sha256=parent["version_sha256"],
                                 round=ctx.state()["round"], selection=selection["selection"],
                                 s_snapshot=selection["s_snapshot"]))
    ctx.log.event("round", candidate=cid, state="select", parent=parent["id"])
    return cid


def run_rounds(ctx: Ctx, limit: int | None) -> int:
    """The rounds (EA-2, EA-27): finish the candidate in progress, then start rounds until a stop, a hold or
    `limit` rounds. A `budget` stop is cleared first when admission now passes (after `raise-cap`)."""
    st = ctx.state()
    if st["stop"] and st["stop"]["reason"] == "budget" and st["current"] is None and _round_admission(ctx):
        ctx.archive.update_state(stop=None)
        ctx.log.event("stop_cleared", reason="budget")
    started = 0
    while True:
        current = ctx.state()["current"]
        if current:
            run_candidate(ctx, current)
            if ctx.archive.decision(current)["outcome"] == "void:workspace_failed":
                raise Exit(ENV, f"{current}: new_version.sh failed (void:workspace_failed)")
        st = ctx.state()
        if st["stop"]:
            return _stop_exit(st["stop"]["reason"])
        if st["hold"]:
            raise Exit(HOLD, f"paused by the hold {st['hold']['reason']}: {st['hold']['detail']}")
        if limit is not None and started >= limit:
            return OK
        reason = should_stop(ctx)
        if reason:
            _stop(ctx, reason)
            return _stop_exit(reason)
        _retry_fresh_passes(ctx)  # EA-51
        if ctx.state()["stop"] or ctx.state()["hold"]:
            continue  # a retry stopped the run, or set a hold (EA-46): the top of the loop exits
        selection = ctx.decisions.select_parent(st["round"] + 1)
        if selection is None:
            _stop(ctx, "no_never_tasks")
            return OK
        _new_round(ctx, selection)
        started += 1


def run_noise(ctx: Ctx) -> None:
    """EA-49: `noise.passes` separate one-pass calls, one after another, each resumed on its own; the marker of
    pass n is its complete `results.json` with its attempts collected. Then `task_classes.json` once and the
    health checks of 05 XP-13 (a failure sets the hold `noise_health`)."""
    cfg = ctx.config
    for n in range(1, cfg["noise"]["passes"] + 1):
        spec = CallSpec("noise", n, "c000", None, cfg["eval"]["concurrency_full"], cfg["eval"]["abort_after_invalid"])
        results = _evaluate_state(ctx, "c000", [spec], resume_stopped=True)
        if results is None:
            _stop(ctx, "budget")
            raise Exit(CAP, f"noise call {n} is not admitted (EA-22)")
        result = results[0]
        _collect(ctx, "c000", result, "noise")
        decisions.write_evidence(ctx.archive, "c000")
        ctx.backend.fault_point(f"noise:{n}:after_marker")
        if result.status == "too_many_invalid":
            set_hold(ctx, "noise_health", f"noise call {n} stopped with too_many_invalid")
            raise Exit(HOLD, f"paused by the hold noise_health: noise call {n} stopped with too_many_invalid")
        if result.status == "max_cost":
            _stop(ctx, "budget")
            raise Exit(CAP, f"noise call {n} stopped at its cost cap")
        if result.status == "crash":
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
    """`--run`: an id under this checkout's `decorum/evolver/runs/`, or a path `<tree>/decorum/evolver/runs/<id>`;
    the id matches `RUN_ID`."""
    path = Path(arg).expanduser().resolve() if "/" in arg else EVOLVER / "runs" / arg
    if [p.name for p in path.parents[:3]] != ["runs", "evolver", "decorum"] or not RUN_ID.fullmatch(path.name):
        raise Exit(ENV, f"--run {arg}: a run folder is <tree>/decorum/evolver/runs/<id>, <id> matching "
                        f"{RUN_ID.pattern}")
    return path


def _tree(run_dir: Path) -> Path:
    return run_dir.parents[3]


def validate_config(cfg: object) -> list[str]:
    """The keys this milestone reads (02 section 5.1); returns the problems."""
    if not isinstance(cfg, dict):
        return ["config.yaml is not a mapping"]
    wanted = dict(CONFIG_KEYS)
    if (cfg.get("run") or {}).get("kind") != "setup":
        wanted.update({k: CONFIG_KEYS.get(k, ()) + v for k, v in MAIN_RUN_KEYS.items()})
    problems = [f"missing {section}.{key}" for section, keys in wanted.items() for key in keys
                if not isinstance(cfg.get(section), dict) or key not in cfg[section]]
    if problems:
        return problems
    if cfg.get("backend") not in ("local", "prime", "faux", "fake"):
        problems.append("backend must be local, prime, faux or fake")
    if cfg["run"]["kind"] not in ("main", "setup") or cfg["run"]["tier"] not in ("full", "pilot"):
        problems.append("run.kind must be main or setup, run.tier full or pilot")
    if cfg["proposer"]["isolation_level"] not in ISOLATION_LEVELS:
        problems.append(f"proposer.isolation_level must be one of {ISOLATION_LEVELS}")
    problems += [f"missing budget.stage_caps_usd.{k}" for k in STAGE_CAPS if k not in cfg["budget"]["stage_caps_usd"]]
    if cfg["eval"]["fallback_trial_cost_usd"] <= 0 or cfg["proposer"]["fallback_cost_usd"] <= 0:
        problems.append("the fallback costs must be above 0 (EA-23, EA-24)")
    return problems


def load_dataset(tree: Path, name: str) -> dict:
    """A split's dataset file (`contracts/layouts.md` section 6), read through `dataset_file.load`."""
    path = tree / "decorum" / "evolver" / "splits" / f"{name}.json"
    try:
        data = dataset_file.load(path)
    except dataset_file.DatasetError as e:
        raise Exit(ENV, str(e)) from e
    return {"path": path, "name": data.slug, "hash": data.hash, "ref": data.ref, "tasks": list(data.tasks),
            "task_meta": dict(data.task_meta)}


def _require_fakes(cfg: dict) -> None:
    if cfg["backend"] != "fake" or cfg["proposer"]["kind"] != "fake":
        raise Exit(ENV, "this milestone runs backend: fake with proposer.kind: fake only (evaluate.sh arrives in "
                        "E5, the real proposer in E4)")


def _make_context(run_dir: Path, archive: Archive) -> Ctx:
    """The run's backend, proposer and decisions. Until E4 and E5 only the fakes exist, so `loop.fake` is imported
    here and only here (02 section 3). The scenario file is named by `DECORUM_FAKE_SCENARIO`; its SHA-256 is
    logged, so a resume on a changed scenario is visible. The decisions are always the real gates
    (`decisions.GateDecisions`)."""
    cfg, st = archive.config(), archive.state()
    _require_fakes(cfg)
    from loop.fake.backend import FakeBackend
    from loop.fake.proposer import FakeProposer
    from loop.fake.scenario import SCENARIO_ENV, Scenario

    log = Log(archive)
    try:
        scenario = Scenario.from_env()
    except LookupError as e:
        raise Exit(ENV, str(e)) from e
    log.event("scenario", path=os.environ[SCENARIO_ENV], sha256=_sha256(Path(os.environ[SCENARIO_ENV])))
    backend = FakeBackend(scenario, run_dir, kernel_sha256=st["kernel_sha256"], harness_commit=st["harness_commit"],
                          retry_infra=cfg["eval"]["retry_infra"], concurrency_total=cfg["eval"]["concurrency_total"],
                          lock_path=cfg["eval"]["lock_path"])
    return Ctx(run_dir=run_dir, tree=_tree(run_dir), archive=archive, config=cfg,
               dataset=load_dataset(_tree(run_dir), cfg["datasets"]["evolve"]), backend=backend,
               proposer=FakeProposer(scenario, cfg["proposer"]["isolation_level"]),
               decisions=decisions.GateDecisions(archive, _tree(run_dir)), log=log)


def _existing_archive(arg: str) -> Archive:
    run_dir = _run_dir(arg)
    if not (run_dir / "state.json").exists():
        raise Exit(ENV, f"{run_dir} is not an initialised run (evolve.py init)")
    return Archive(run_dir)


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
        if _sha256(archive.run_dir / "config.yaml") != archive.state()["config_sha256"]:
            raise Exit(ENV, "config.yaml differs from the copy frozen at init (02 section 5.1)")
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
    _require_fakes(cfg)
    lock_path = tree / "decorum" / "evolver" / "kernel.lock"
    if not lock_path.exists():
        raise Exit(ENV, f"{lock_path} is missing: a run needs a locked kernel (EA-39)")
    lock = read_json(lock_path)
    if hashes.hash_kernel(tree / "decorum") != lock["kernel_sha256"]:
        raise Exit(ENV, "hash kernel differs from kernel.lock (EA-13)")
    slug = cfg["run"]["slug"]
    taken = sorted(p.name for p in (tree / "decorum" / "versions").glob(f"v*-{slug}"))
    if taken:
        raise Exit(ENV, f"versions of run slug {slug} already exist: {', '.join(taken)} (EA-33)")
    ev = cfg["eval"]
    if ev["concurrency_full"] + ev["concurrency_sentinel"] > ev["concurrency_total"] or \
            ev["concurrency_small"] > ev["concurrency_total"]:
        raise Exit(ENV, "eval concurrency values exceed eval.concurrency_total (EA-52)")
    if cfg["run"]["kind"] != "setup" and max(cfg["finalists"]["top_k"] + 1, len(cfg["test"]["arms"])
                                             + len(cfg["test"]["optional_arms"])) > ev["concurrency_total"]:
        raise Exit(ENV, "a VALIDATION or TEST window would start more calls than eval.concurrency_total (EA-52)")
    if cfg["proposer"]["isolation_level"] != "container" and not cfg["proposer"]["isolation_accepted"]:
        raise Exit(ENV, "an isolation level below container needs proposer.isolation_accepted (EA-48)")
    dataset = load_dataset(tree, cfg["datasets"]["evolve"])
    sizes = [0, 0] if cfg["run"]["kind"] == "setup" else \
        [len(load_dataset(tree, cfg["datasets"][s])["tasks"]) for s in ("validation", "test")]
    commit = git_head(tree)
    if commit is None:
        raise Exit(ENV, f"{tree} is not a git checkout: init records harness_commit and guides_commit")
    base = tree / "decorum" / "versions" / "v000-base"
    if not base.is_dir():
        raise Exit(ENV, f"{base} is missing")
    try:
        run_dir.mkdir(parents=True)  # exclusive: of two inits on one id, the second stops here
    except FileExistsError as e:
        raise Exit(ENV, f"{run_dir} exists") from e
    try:  # from here on the folder is this call's own: on any failure it is removed
        _create_run(run_dir, raw, cfg, lock, dataset, commit, base, reserved_final_usd(cfg, *sizes))
        archive = Archive(run_dir)
        ctx = _make_context(run_dir, archive)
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
        if st["phase"] not in ("noise", "rounds") or not classes.exists():
            raise Exit(ENV, "run needs a complete noise run (evolve.py noise)")
        if st["hold"] and st["hold"]["reason"] == "noise_health":
            raise Exit(HOLD, f"paused by the hold noise_health: {st['hold']['detail']}")
        counts = read_json(classes)["counts"]
        if not st["stop"] and (counts["never"] < 2 or counts["always"] < 5):
            # 05 XP-13 remedy: no rounds; the base is the result (stop reason noise_remedy, 02 section 5.2).
            ctx.log.say(f"no rounds: the noise run found {counts['never']} never-passed and {counts['always']} "
                        "always-passed tasks (at least 2 and 5, 05 XP-13); the base is the result")
            _stop(ctx, "noise_remedy")
            return OK
        ctx.archive.update_state(phase="rounds")
        return run_rounds(ctx, args.rounds)


def cmd_status(args: argparse.Namespace) -> int:
    """EA-38."""
    archive = _existing_archive(args.run)
    st, spend, cfg = archive.state(), archive.spend(), archive.config()
    gate_decisions = decisions.GateDecisions(archive, _tree(archive.run_dir))
    current = st["current"] or "none"
    if st["current"] and (archive.candidates_dir / st["current"] / "meta.json").exists():
        current += f" ({archive.get(st['current'])['stage']})"
    hold = st["hold"]
    lines = [f"run {st['run_id']}  phase {st['phase']}  round {st['round']}  current {current}",
             "hold: none" if hold is None else f"hold: {hold['reason']} since {hold['at']}: {hold['detail']}",
             "stop: none" if st["stop"] is None else f"stop: {st['stop']['reason']} at {st['stop']['at']}"]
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
    `decision.json`, which is never rewritten. Exit 0 either way; the printout says whether anything differs."""
    archive = _existing_archive(args.run)
    cid = args.candidate
    stored = archive.decision(cid) if (archive.candidates_dir / cid / "meta.json").exists() else None
    if stored is None:
        raise Exit(ENV, f"{cid} has no decision.json")
    if archive.get(cid)["parent"] is None:
        print(f"{cid}: {stored['outcome']} in {stored['stage']} has no parent and nothing to adjudicate")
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
    command("run", cmd_run, "the rounds").add_argument("--rounds", type=int, help="start at most n rounds")
    command("status", cmd_status, "show the run")
    raise_cap = command("raise-cap", cmd_raise_cap, "raise the run's hard cap")
    raise_cap.add_argument("--usd", type=float, required=True)
    raise_cap.add_argument("--reason")
    command("release-hold", cmd_release_hold, "clear a hold").add_argument("--reason")
    command("finalists", finalists.cmd_finalists, "VALIDATION of the finalists and the plan of the test (05 XP-16)")
    command("test", finalists.cmd_test, "the single TEST window (05 XP-21)")
    command("report", finalists.cmd_report, "the tables and figures of 05 section 16")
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


if __name__ == "__main__":
    sys.exit(main())
