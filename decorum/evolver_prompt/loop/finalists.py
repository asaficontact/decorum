"""Finalists on VALIDATION, the single TEST, statistics and the report data (`05` sections 8 to 13 and 16; `02`
sections 5.14, 5.15, 6.6, 7 and 12; `06` E9 and WE2.11).

Three commands, each a function that takes the parsed `--run` arguments (wired into `evolve.py` at integration):

    cmd_finalists(args)   EA-9 `finalists`: pick the finalists (XP-16), run VALIDATION in one window (XP-17), fix
                          the winner (XP-18, XP-19), write `finalists/validation.json` and `finalists/plan.json`
    cmd_test(args)        EA-9 `test`: the arms of the plan once, in one window, with the command lines of XP-22
    cmd_report(args)      EA-9 `report`: `analyse`, every table and figure of `05` section 16 as data files under
                          `finalists/analysis/` (CSV, JSON, Markdown; no plotting library)

The statistics are pure functions: the paired bootstrap over tasks (`paired_bootstrap`, two-sided percentile
interval, seeded; the one implementation, also called by the MDE simulation of `loop/tests/sim/mde.py`), pass@1,
pass@k, pass^k, the primary analysis (XP-37), the per-repository estimates (XP-39), the best-of-N bound and N*
(XP-32), and `mcnemar_exact` (copied from HarnessEvolution `gate.py`, reporting only).

Results of VALIDATION and TEST are read and written only under `finalists/` (EA-40, `02` section 12); nothing is
ever written under `candidates/`. Exit codes are those of EA-9.

Import as `from loop import finalists` (`loop/__init__.py`).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import random
import re
import statistics
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

import yaml

from loop import hashes
from loop import select as selection
from loop.archive import (BUCKETS, ROUND_BUCKETS, Archive, money, read_json, trial_cost, utc_now, write_json_atomic,
                          write_text_atomic)
from loop.backend import Backend, EvalRequest, EvalResult, models_changed, trial_models

OK, CRASH, ENV, CAP, HOLD = 0, 1, 2, 3, 4
SCHEMA_VERSION = 1
BASE = "c000"
OPTIONAL_ARMS = ("c-star", "c-open", "single")
EFFECTS = ("allow", "refuse", "defer", "notify", "route")
NON_ALLOW = ("refuse", "defer", "notify", "route")
SIM_REPORTS = Path(__file__).resolve().parent / "tests" / "sim" / "reports"
BOUND_LABEL = "best-of-N bound (oracle selector, an upper bound; no real selector reaches it)"
EVOLVE_LABEL = "EVOLVE, selected, biased upward: not a result"


class FinalistsError(Exception):
    """Ends a command with an exit code of EA-9 and a message for standard error."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ============================================================================================ statistics


class Interval(NamedTuple):
    """An estimate and its two-sided interval, in percentage points (`05` section 11)."""

    estimate: float
    low: float
    high: float


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    """The q-quantile of sorted values by linear interpolation between order statistics (position (n-1)q)."""
    pos = (len(sorted_values) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def bootstrap_interval(values: Sequence[float], *, resamples: int, seed: int | str, level: float = 0.95) -> Interval:
    """The bootstrap over tasks of `05` section 11 for one list of per-task values: resample the tasks with
    replacement `resamples` times (seeded), the mean of each resample; the two-sided `level` percentile interval.
    Values are proportions; the result is in percentage points."""
    n = len(values)
    if n == 0:
        raise ValueError("the bootstrap needs at least one task")
    values = [float(v) for v in values]
    choices = random.Random(seed).choices
    means = sorted(sum(choices(values, k=n)) / n for _ in range(resamples))
    alpha = 1.0 - level
    return Interval(100.0 * sum(values) / n, 100.0 * _quantile(means, alpha / 2),
                    100.0 * _quantile(means, 1.0 - alpha / 2))


def paired_bootstrap(a: Sequence[float], b: Sequence[float], *, resamples: int, seed: int | str,
                     level: float = 0.95) -> Interval:
    """The paired difference of `05` section 11: `d(i) = y(A,i) - y(B,i)` per task (attempts already averaged within
    a task), the estimate the mean of `d(i)`, the interval the paired bootstrap over tasks: each resampled task keeps
    its values for both arms together, which is resampling `d(i)`. `a` and `b` list the same tasks in the same order.
    Percentage points."""
    if len(a) != len(b):
        raise ValueError("a paired comparison needs both arms' values on the same tasks")
    return bootstrap_interval([float(x) - float(y) for x, y in zip(a, b)], resamples=resamples, seed=seed,
                              level=level)


def mcnemar_exact(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value on the discordant counts ``(b, c)`` (COPY of HarnessEvolution
    `orchestrator/evolution/gate.py` `mcnemar_exact`; reporting only, never a decision).

    p = 2 * sum_{i=0}^{min(b,c)} C(b+c, i) * 0.5**(b+c), clamped to <= 1; ``b + c == 0`` gives 1.0.
    """
    n = int(b) + int(c)
    if n <= 0:
        return 1.0
    m = min(int(b), int(c))
    tail = sum(math.comb(n, i) for i in range(m + 1)) * (0.5**n)
    return min(1.0, 2.0 * tail)


def tally(trials: Iterable[Mapping]) -> dict[str, tuple[int, int]]:
    """Task -> (scored attempts k, passes s). A `rule_invalid` trial is a scored fail; `infra_invalid` is not
    scored (`05` section 10)."""
    out: dict[str, tuple[int, int]] = {}
    for t in trials:
        k, s = out.get(t["task"], (0, 0))
        if t["scored"]:
            k, s = k + 1, s + bool(t["pass"])
        out[t["task"]] = (k, s)
    return out


def task_rates(trials: Iterable[Mapping]) -> dict[str, Fraction]:
    """`y(a,i)` = passes / scored attempts, for every task with at least one scored attempt (XP-26)."""
    return {task: Fraction(s, k) for task, (k, s) in tally(trials).items() if k > 0}


def pass_at_1(rates: Mapping[str, Fraction]) -> Fraction:
    return sum(rates.values(), Fraction(0)) / len(rates) if rates else Fraction(0)


def pass_at_k(counts: Mapping[str, tuple[int, int]], k: int) -> tuple[Fraction | None, Fraction | None, int]:
    """(pass@k, pass^k, tasks used): over the tasks with all `k` attempts scored, the share passed in at least
    one, and the share passed in all `k` (`05` section 11)."""
    full = [(kk, s) for kk, s in counts.values() if kk == k]
    if not full:
        return None, None, 0
    return Fraction(sum(s >= 1 for _, s in full), len(full)), Fraction(sum(s == k for _, s in full), len(full)), len(full)


def best_of_n_bound(counts: Mapping[str, tuple[int, int]], n: int) -> Fraction:
    """XP-32: the mean over tasks of the chance that at least one of `n` attempts drawn from the task's `k` scored
    attempts passed, `1 - C(k - s, n) / C(k, n)`. A task with fewer than `n` scored attempts (an unscored trial)
    counts as 1 if any of its attempts passed, else 0: biased upward, which keeps the curve a bound; a task with no
    scored attempt is dropped (XP-26). An upper bound: it assumes an oracle selector."""
    terms = []
    for k, s in counts.values():
        if k == 0:
            continue
        if k < n:
            terms.append(Fraction(int(s > 0)))
        else:
            terms.append(1 - Fraction(math.comb(k - s, n), math.comb(k, n)))
    return sum(terms, Fraction(0)) / len(terms) if terms else Fraction(0)


def n_star(curve: Mapping[int, Fraction], target: Fraction) -> int | str:
    """XP-32: the smallest N at which the bound reaches `target` (the winner's pass@1); "above <max N>" if it does
    not within the attempts measured."""
    for n in sorted(curve):
        if curve[n] >= target:
            return n
    return f"above {max(curve)}"


@dataclass
class Comparison:
    """One paired comparison of `05` section 11 (and XP-38)."""

    id: str
    a: str
    b: str
    role: str  # primary | descriptive
    status: str = "estimated"  # estimated | not_testable | not_planned | base_won
    tasks: list[str] = field(default_factory=list)  # the tasks used, in dataset order
    dropped: dict[str, list[str]] = field(default_factory=dict)  # arm -> tasks dropped for it (XP-26)
    d: list[float] = field(default_factory=list)  # d(i) per used task, proportions
    interval: Interval | None = None
    better: int = 0
    equal: int = 0
    worse: int = 0

    @property
    def shown(self) -> bool:
        """XP-28: the interval excludes zero."""
        return self.interval is not None and (self.interval.low > 0 or self.interval.high < 0)

    @property
    def direction(self) -> str:
        if self.interval is None:
            return ""
        if self.interval.low > 0:
            return "above zero"
        if self.interval.high < 0:
            return "below zero"
        return "includes zero"

    @property
    def sign_test_p(self) -> float | None:
        """Exact two-sided sign test on the tasks with d(i) > 0 against d(i) < 0 (ties dropped), computed with
        `mcnemar_exact` (the same binomial formula); d(i) are fractions, so this is a sign test, not McNemar's
        test on paired binary outcomes. Reporting only."""
        return mcnemar_exact(self.better, self.worse) if self.interval is not None else None


def compare(cid: str, a: str, b: str, rates_a: Mapping[str, Fraction], rates_b: Mapping[str, Fraction],
            tasks: Sequence[str], *, role: str, resamples: int, seed: int | str, level: float) -> Comparison:
    """Paired comparison `a` minus `b` over the tasks scored in both arms; a task with no scored attempt in either
    is dropped from this comparison only, and listed (XP-26)."""
    used = [t for t in tasks if t in rates_a and t in rates_b]
    dropped = {a: [t for t in tasks if t not in rates_a], b: [t for t in tasks if t not in rates_b]}
    d = [float(rates_a[t] - rates_b[t]) for t in used]
    comp = Comparison(cid, a, b, role, tasks=used, dropped=dropped, d=d)
    if not used:
        comp.status = "not_testable"
        return comp
    comp.interval = paired_bootstrap([float(rates_a[t]) for t in used], [float(rates_b[t]) for t in used],
                                     resamples=resamples, seed=seed, level=level)
    comp.better = sum(x > 0 for x in d)
    comp.equal = sum(x == 0 for x in d)
    comp.worse = sum(x < 0 for x in d)
    return comp


def per_repository(comp: Comparison, repo_of: Mapping[str, str]) -> dict:
    """XP-39: the estimate and the number of tasks per repository (no interval), and the leave-one-repository-out
    range: the smallest and largest estimate when each repository in turn is left out. `depends_on` names a
    repository whose removal moves the estimate to zero or across it."""
    by_repo: dict[str, list[float]] = {}
    for task, d in zip(comp.tasks, comp.d):
        by_repo.setdefault(repo_of.get(task, "unknown"), []).append(d)
    repos = {r: {"tasks": len(v), "estimate": 100.0 * sum(v) / len(v)} for r, v in sorted(by_repo.items())}
    loo = {}
    for repo in by_repo:
        rest = [d for r, v in by_repo.items() if r != repo for d in v]
        if rest:
            loo[repo] = 100.0 * sum(rest) / len(rest)
    full = 100.0 * sum(comp.d) / len(comp.d) if comp.d else 0.0
    depends = [r for r, est in sorted(loo.items()) if (full > 0 and est <= 0) or (full < 0 and est >= 0)]
    low = min(loo.items(), key=lambda kv: (kv[1], kv[0])) if loo else None
    high = max(loo.items(), key=lambda kv: (kv[1], kv[0])) if loo else None
    return {"repositories": repos, "loo": loo, "loo_min": low, "loo_max": high, "depends_on": depends}


def primary_verdict(comparisons: Mapping[str, Comparison], tier: str) -> dict:
    """XP-37: "supported" only if C1, C2 and C3 all have 95% intervals above zero (in the winner's favour). In the
    pilot the primary analysis cannot be made (`05` section 17)."""
    if tier == "pilot":
        return {"verdict": "not made", "reason": "pilot tier: C1 only; the primary analysis of XP-37 cannot be made"}
    if "C1" in comparisons and comparisons["C1"].status == "base_won":
        return {"verdict": "not supported", "reason": "the base won VALIDATION, so no evolved version went to TEST "
                                                      "and C1 has no estimate (XP-19)"}
    missing = [c for c in ("C1", "C2", "C3") if c not in comparisons or comparisons[c].interval is None]
    if missing:
        why = {"not_testable": "not testable for this winner (XP-36: the evolved delta has no rule file)",
               "not_planned": "not planned"}
        return {"verdict": "not supported", "reason": "; ".join(
            f"{c} {why.get(comparisons[c].status, 'not estimated') if c in comparisons else 'not planned'}"
            for c in missing)}
    if all(comparisons[c].interval.low > 0 for c in ("C1", "C2", "C3")):
        return {"verdict": "supported", "reason": "C1, C2 and C3 all have 95% intervals above zero"}
    below = [c for c in ("C1", "C2", "C3") if comparisons[c].interval.low <= 0]
    return {"verdict": "not supported", "reason": f"the interval of {', '.join(below)} does not lie above zero"}


# ============================================================================================ results


def read_trials(results: Mapping, fallback_usd: float) -> list[dict]:
    """The trials of one `results.json` as flat records: task, attempt index, pass, scored, validity, cost."""
    out = []
    for entry in results["attempts"]:
        for trial in entry["trials"]:
            usd, source = trial_cost(trial, results["backend"], fallback_usd)
            out.append({"task": trial["task"], "attempt": entry["attempt"], "pass": trial["outcome"] == "passed",
                        "scored": trial["validity"] != "infra_invalid", "validity": trial["validity"],
                        "cost_usd": usd, "cost_source": source, "trial_dir": trial["trial_dir"]})
    return out


def arm_summary(trials: Sequence[Mapping], tasks: Sequence[str], attempts: int, *, resamples: int, seed: int | str,
                level: float) -> dict:
    """T6 for one arm: pass@1 with its interval (`05` section 11), pass@k and pass^k, unscored and rule-invalid
    counts, the passes with more than 10% unscored trials (XP-26), and the cost of scored trials (XP-34)."""
    counts = tally(trials)
    rates = task_rates(trials)
    kept = [t for t in tasks if t in rates]
    p1 = pass_at_1({t: rates[t] for t in kept})
    interval = bootstrap_interval([rates[t] for t in kept], resamples=resamples, seed=seed, level=level) \
        if kept else None
    pk, phk, k_tasks = pass_at_k(counts, attempts)
    passes = sorted({t["attempt"] for t in trials})
    marked = []
    for p in passes:
        in_pass = [t for t in trials if t["attempt"] == p]
        if in_pass and sum(not t["scored"] for t in in_pass) > 0.1 * len(in_pass):
            marked.append(p)
    costs = [t["cost_usd"] for t in trials if t["scored"]]
    return {"tasks": len(tasks), "tasks_scored": len(kept), "tasks_dropped": [t for t in tasks if t not in rates],
            "trials": len(trials), "scored": sum(t["scored"] for t in trials),
            "unscored": sum(not t["scored"] for t in trials),
            "rule_invalid": sum(t["validity"] == "rule_invalid" for t in trials),
            "pass_at_1": p1, "interval": interval, "pass_at_k": pk, "pass_hat_k": phk, "k": attempts,
            "k_tasks": k_tasks, "passes_over_10pct_unscored": marked,
            "cost_mean": statistics.fmean(costs) if costs else None,
            "cost_median": statistics.median(costs) if costs else None, "cost_total": sum(costs),
            "estimated_trials": sum(t["cost_source"] == "estimate" for t in trials)}


# ============================================================================================ finalists


@dataclass(frozen=True)
class Picks:
    evolved: list[str]  # the evolved finalists in rank order (XP-16)
    scores: dict[str, Fraction]  # EVOLVE score (SC-2) of every flagged version and the base
    provisional: dict[str, bool]  # scored on what it has (SC-2, `state.fresh_pending`)

    @property
    def finalists(self) -> list[str]:
        """The finalists as `plan.json` lists them: the evolved ones, then the base; empty with none flagged."""
        return self.evolved + [BASE] if self.evolved else []


def pick_finalists(metas: Sequence[Mapping], attempts_by_id: Mapping[str, Sequence[Mapping]], tasks: Sequence[str],
                   *, top_k: int) -> Picks:
    """XP-16: the `top_k` flagged versions other than `c000` with the highest EVOLVE scores, in the order of `03`
    SEL-2 (score descending, children ascending, id ascending), plus `c000`. The score is SC-2: the mean over the
    version's score passes (fresh passes for a flagged version, noise passes for the base); the stage 2 pass that
    selected it is evidence, not score. A version whose fresh pass is missing is ranked on what it has and marked
    provisional."""
    children: dict[str, int] = {}
    for m in metas:
        if m["parent"] and m["status"] in ("rejected", "flagged"):
            children[m["parent"]] = children.get(m["parent"], 0) + 1
    flagged = [m["id"] for m in metas if m["status"] == "flagged"]
    if BASE not in flagged:
        flagged.append(BASE)
    scores = {v: selection.score(attempts_by_id.get(v, ()), tasks) for v in flagged}
    provisional = {v: selection.provisional(attempts_by_id.get(v, ()), tasks) for v in flagged}
    evolved = sorted((v for v in flagged if v != BASE),
                     key=lambda v: (-scores[v], children.get(v, 0), selection.id_number(v)))
    return Picks(evolved[:top_k], scores, provisional)


def validation_score(trials: Sequence[Mapping], tasks: Sequence[str]) -> tuple[Fraction, list[int], int]:
    """XP-18: (score, totals per pass, scored attempts). Score = the sum over the VALIDATION tasks of passes / scored
    attempts (the rule of `03` SC-2; 0 for a task with no scored attempt)."""
    rates = task_rates(trials)
    score = sum((rates.get(t, Fraction(0)) for t in tasks), Fraction(0))
    passes = sorted({t["attempt"] for t in trials})
    totals = [sum(1 for t in trials if t["attempt"] == p and t["scored"] and t["pass"]) for p in passes]
    return score, totals, sum(bool(t["scored"]) for t in trials)


def choose_winner(validation: Mapping[str, Fraction], evolve_scores: Mapping[str, Fraction]) -> tuple[str, bool]:
    """XP-18: the highest validation score wins; an evolved version wins only if strictly above the base. Ties
    between evolved versions: higher EVOLVE score, then lower id. Returns (winner, winner_is_base)."""
    evolved = [v for v in validation if v != BASE]
    if not evolved or BASE not in validation:
        return BASE, True
    best = min(evolved, key=lambda v: (-validation[v], -evolve_scores.get(v, Fraction(0)), selection.id_number(v)))
    if validation[best] > validation[BASE]:
        return best, False
    return BASE, True


def _rule_files(version_dir: Path) -> dict[str, bytes]:
    rules = Path(version_dir) / "rules"
    if not rules.is_dir():
        return {}
    return {p.name[:-3]: p.read_bytes() for p in sorted(rules.glob("*.ts"))
            if p.is_file() and not p.name.endswith(".test.ts")}


def delta_rules(winner_dir: str | Path, base_dir: str | Path) -> list[str]:
    """XP-36: the evolved delta, every rule key whose `rules/<key>.ts` is in the winner's version folder and is
    absent from the base's or differs from it, sorted. Test files (`*.test.ts`), deleted rules and rulebook values
    are not in it (they cannot be described only)."""
    winner, base = _rule_files(Path(winner_dir)), _rule_files(Path(base_dir))
    return sorted(k for k, data in winner.items() if base.get(k) != data)


def start_order(names: Iterable[str], seed: int | str) -> list[str]:
    """XP-21: the seeded order in which the arms of a window start: by sha256("<seed>:arm-order:<name>")."""
    return sorted(names, key=lambda n: (hashlib.sha256(f"{seed}:arm-order:{n}".encode()).hexdigest(), n))


def arm_names(cfg: Mapping, *, winner_is_base: bool, describe_rules: Sequence[str]) -> list[str]:
    """The arms of the test (`05` sections 9 and 17): `test.arms` and `test.optional_arms`, without the describe
    arm when the evolved delta has no rule file (XP-36.3). When the base won VALIDATION (XP-19): base,
    base-describe and `c-hand`, and no evolved version in any role; in the pilot no test at all."""
    planned = list(cfg["test"]["arms"])
    if winner_is_base:
        if cfg["run"]["tier"] == "pilot":
            return []
        return ["base"] + (["base-describe"] if "winner-describe" in planned else []) + \
            (["c-hand"] if "c-hand" in planned else [])
    names = [a for a in planned if not (a == "winner-describe" and not describe_rules)]
    return names + [a for a in cfg["test"].get("optional_arms") or [] if a not in names]


def arm_definition(name: str, cfg: Mapping, winner: str, describe_rules: Sequence[str]) -> dict:
    """Version, mode, rule modes and attempts of one arm (the table of `05` section 9)."""
    attempts = int(cfg["test"]["attempts"])
    defs = {
        "winner": (f"candidates/{winner}/version", "forum", {"all": "enforce"}, attempts),
        "base": (f"candidates/{BASE}/version", "forum", {"all": "enforce"}, attempts),
        "winner-describe": (f"candidates/{winner}/version", "forum",
                            {k: "describe_only" for k in describe_rules}, attempts),
        "base-describe": (f"candidates/{BASE}/version", "forum", {"all": "describe_only"}, attempts),
        "c-hand": (f"decorum/versions/{cfg['test'].get('comparison_version') or 'c-hand'}", "forum",
                   {"all": "enforce"}, attempts),
        "c-star": ("decorum/versions/c-star", "forum", {"all": "enforce"}, 1),
        "c-open": ("decorum/versions/c-open", "forum", {"all": "enforce"}, 1),
        "single": ("decorum/versions/v000-base", "single", {"all": "enforce"}, 1),
    }
    if name not in defs:
        raise FinalistsError(ENV, f"unknown test arm {name!r} (05 section 9)")
    version, mode, rule_modes, n = defs[name]
    return {"name": name, "version": version, "mode": mode, "rule_modes": rule_modes, "attempts": n,
            "out": f"finalists/test/{name}"}


def arm_cap(cfg: Mapping, attempts: int) -> float:
    """`02` section 6.6: the arm cap of a test arm, `stage_caps_usd.test_arm` x attempts / `test.attempts`."""
    return money(cfg["budget"]["stage_caps_usd"]["test_arm"] * attempts / cfg["test"]["attempts"])


def window_caps(left: float, caps: Sequence[float]) -> list[float]:
    """EA-41 for arms in start order: each the smaller of its arm cap and the money left, less the caps already
    granted in this window, divided by the arms not yet started (`evolve.arm_caps`, one arm at a time so that arms
    may have different arm caps)."""
    from loop.evolve import arm_caps

    granted: list[float] = []
    for i, cap in enumerate(caps):
        granted.append(arm_caps(left - sum(granted), cap, len(caps) - i)[0])
    return granted


def window_concurrency(total: int, calls: int) -> int:
    """EA-52, `02` section 6.6: floor(`eval.concurrency_total` / calls started), at least 1."""
    if calls > total:
        raise FinalistsError(ENV, f"a window of {calls} calls exceeds eval.concurrency_total {total} (EA-52)")
    return max(1, total // calls)


# ============================================================================================ the window


def run_window(backend: Backend, requests: Sequence[EvalRequest],
               on_progress: Callable[[EvalRequest, dict], None] | None = None) -> list[EvalResult]:
    """One VALIDATION or TEST window (EA-28, XP-21): `Backend.evaluate_window`, whose command lines carry each
    request's mode and rule modes (05 XP-22: no `--tasks`, no `--abort-after-invalid`, never `--allow-unlocked`).
    A window that would exceed `eval.concurrency_total` is refused (EA-52)."""
    total = sum(r.concurrency for r in requests)
    if total > backend.concurrency_total:
        raise FinalistsError(ENV, f"window refused: concurrency {total} exceeds eval.concurrency_total "
                                  f"{backend.concurrency_total} (EA-52)")
    return backend.evaluate_window(list(requests), on_progress)


# ============================================================================================ the run


@dataclass
class Run:
    run_dir: Path
    tree: Path
    archive: Archive
    config: dict
    backend: Backend | None
    log: object  # evolve.Log

    @property
    def finalists_dir(self) -> Path:
        return self.run_dir / "finalists"

    def state(self) -> dict:
        return self.archive.state()

    def event(self, event: str, **fields) -> None:
        self.log.event(event, **fields)

    def say(self, text: str) -> None:
        print(text, flush=True)

    def rel(self, path: Path) -> str:
        return str(Path(path).relative_to(self.run_dir))

    def version_path(self, version: str) -> Path:
        """A plan's `version`: relative to the run folder (`candidates/...`) or to the tree (`decorum/versions/...`)."""
        return self.run_dir / version if version.startswith("candidates/") else self.tree / version


def _dataset(run: Run, split: str) -> dict:
    from loop.evolve import Exit, load_dataset

    try:
        return load_dataset(run.tree, run.config["datasets"][split])
    except Exit as e:
        raise FinalistsError(ENV, e.message) from e


def _check_kernel(run: Run) -> None:
    """EA-13, EA-42: `hash kernel` of the tree equals `kernel.lock` and the run's `kernel_sha256`."""
    lock_path = run.tree / "decorum" / "evolver" / "kernel.lock"
    if not lock_path.exists():
        raise FinalistsError(ENV, f"{lock_path} is missing (EA-39)")
    locked = read_json(lock_path)["kernel_sha256"]
    if not hashes.hash_kernel(run.tree / "decorum") == locked == run.state()["kernel_sha256"]:
        raise FinalistsError(ENV, "the kernel hash differs from the run's or from kernel.lock (EA-13)")


def refuse(run: Run, command: str) -> None:
    """EA-40, EA-9: `finalists`, `test` and `report` refuse in a setup run and in an explore run (which has no
    VALIDATION or TEST split); `finalists` and `test` refuse while a hold is set, and while the phase is `init`,
    `noise` or `rounds` with no `state.stop`; `test` needs the plan and runs once; `report` needs the finalists
    phase."""
    st, cfg = run.state(), run.config
    if cfg["run"]["kind"] == "setup":
        raise FinalistsError(ENV, f"a setup run refuses {command} (EA-9)")
    if cfg["run"]["kind"] == "explore":
        raise FinalistsError(ENV, f"an explore run refuses {command}: it has no VALIDATION or TEST split "
                                  "(only datasets.evolve); finalists, test and report belong to a main run")
    phase = st["phase"]
    if command == "report":
        if phase not in ("finalists", "test", "closed"):
            raise FinalistsError(ENV, f"report needs the finalists phase (phase {phase})")
        return
    if st["hold"] is not None:
        raise FinalistsError(HOLD, f"paused by the hold {st['hold']['reason']}; clear it with release-hold (EA-46)")
    if phase in ("init", "noise") or (phase == "rounds" and st["stop"] is None):
        raise FinalistsError(ENV, f"{command} waits for the rounds to stop (phase {phase}, EA-40)")
    plan_path = run.finalists_dir / "plan.json"
    if command == "finalists":
        if phase in ("test", "closed") or plan_path.exists():
            raise FinalistsError(ENV, "the finalists are fixed in finalists/plan.json; VALIDATION is used once "
                                      "(XP-20)")
        return
    if not plan_path.exists():
        raise FinalistsError(ENV, "test needs finalists/plan.json (evolve.py finalists)")
    if read_json(plan_path)["test"]["completed_at"]:
        raise FinalistsError(ENV, "the test has run; it runs once (XP-21, EA-9)")


def _charge(run: Run, req: EvalRequest, trials: list[dict], label: str | None, *, final: bool) -> None:
    """EA-18, EA-20, EA-24: the loop's own `evolve._charge_trials` (the run stands in for its context). The entry
    is `<owner>:<bucket>:1`: the owner is the finalist id (VALIDATION) or the arm name (TEST), in the `candidate`
    field (02 section 5.7); `call_number` of an out folder without `-<n>` is 1."""
    from loop.evolve import _charge_trials

    _charge_trials(run, req.candidate, req, trials, label, final=final)


def _charge_call(run: Run, result: EvalResult) -> None:
    """The final ledger entry of a call, as `evolve._charge_call`: results the host refuses to use (another hash,
    a broken schema) still show money spent; a `results.json` that cannot be read at all is charged the call's
    planned trials at the fallback (EA-25); a call that left no `results.json` launched nothing."""
    from loop.evolve import _trials_of

    req = result.request
    path = req.out / "results.json"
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
        planned = req.attempts * len(json.loads(req.dataset.read_text(encoding="utf-8"))["tasks"])
        trials = [{"cost_usd": None}] * planned
    _charge(run, req, trials, shown.get("backend"), final=True)


def _entry_usd(run: Run, owner: str, bucket: str) -> float:
    entry_id = f"{owner}:{bucket}:1"
    return sum(e["usd"] for e in run.archive.spend()["entries"] if e["id"] == entry_id)


def _launch(run: Run, requests: list[EvalRequest], *, retry_under_hold: bool = True) -> list[EvalResult]:
    """Start the calls in one window, then give each crashed call one `--resume` call (EA-17, EA-42); a call that
    fails again keeps the status `crash`. Every call is charged and logged."""
    def progress(req: EvalRequest, results: dict) -> None:
        _charge(run, req, [t for e in results["attempts"] for t in e["trials"]], results["backend"], final=False)

    results = run_window(run.backend, requests, progress)
    for result in results:
        _after_call(run, result)
    crashed = [i for i, r in enumerate(results) if r.status == "crash"]
    if crashed and (retry_under_hold or run.state()["hold"] is None):  # VALIDATION stops under a hold (EA-46)
        baseline = tuple(run.state()["models_baseline"])
        retries = [replace(results[i].request, resume=True, models_baseline=baseline) for i in crashed]
        for i, again in zip(crashed, run_window(run.backend, retries, progress)):
            results[i] = again
            _after_call(run, again)
    for result in results:
        _charge_call(run, result)
    return results


def _after_call(run: Run, result: EvalResult) -> None:
    """Log the call (EA-36) and act on its fingerprint as the loop does (EA-46, 05 section 14, XP-44): the first
    returned model ids become `state.models_baseline`; a later change sets the hold `model_changed`
    (`evolve.set_hold`). VALIDATION then stops before the plan is written; the TEST window is not stopped."""
    from loop.evolve import set_hold

    fp = result.fingerprint or {}
    run.event("call", candidate=result.request.candidate, state=run.state()["phase"],
              command=" ".join(run.backend.command(result.request)), exit_code=result.exit_code,
              timed_out=result.timed_out, out=fp.get("out"), status=result.status, problem=result.problem)
    baseline = run.state()["models_baseline"]
    if not baseline and fp.get("models_returned"):
        run.archive.update_state(models_baseline=fp["models_returned"])
    elif fp.get("model_changed"):
        set_hold(run, "model_changed", f"{fp['out']} returned {fp['models_returned']}, baseline {baseline}")


def _raise_on_status(run: Run, results: Sequence[EvalResult], what: str) -> None:
    """The exit-code table of EA-17 for a window: unlocked results or exit 2 stop with 2; a call stopped by its cost
    cap stops with 3 (the owner may raise the cap and resume, XP-23); a call still broken after its resume with 1."""
    for r in results:
        if r.status in ("unlocked", "env_error"):
            why = "returned unlocked results (EA-39)" if r.status == "unlocked" else "exited 2"
            raise FinalistsError(ENV, f"{run.rel(r.request.out)}: evaluate.sh {why}")
    stopped = [run.rel(r.request.out) for r in results if r.status == "max_cost"]
    if stopped:
        raise FinalistsError(CAP, f"{what}: {', '.join(stopped)} stopped by the cost cap; after the owner agrees, "
                                  "raise-cap and run the command again to resume (XP-23, EA-50)")
    broken = [run.rel(r.request.out) for r in results if r.status == "crash"]
    if broken:
        raise FinalistsError(CRASH, f"{what}: {', '.join(broken)} failed after one --resume (EA-17); run the "
                                    "command again to resume")


def _finished(run: Run, req: EvalRequest) -> EvalResult | None:
    """A call that already finished (`complete: true`) is read, never repeated, and charged (EA-20): a host killed
    during the window leaves calls that went on and finished without it, so their cost is entered here. The entry
    `<owner>:<bucket>:1` replaces any earlier one, so a cost is never counted twice."""
    if not (req.out / "results.json").exists():
        return None
    prior = run.backend.read(req)
    if prior.results is not None and prior.problem is None and prior.results["complete"]:
        _charge_call(run, prior)
        return prior
    return None


def _pause_on_stop_file(run: Run, what: str) -> None:
    """EA-27, as the loop does before a paid call: a `STOP` file pauses the command before it starts a call; exit 0;
    the command resumes when run again after the file is removed (02 EA-9)."""
    if (run.run_dir / "STOP").exists():
        run.event("paused", reason="stop_file", state=what)
        raise FinalistsError(OK, f"STOP file: paused before the {what} calls; remove it and run the command again")


def evolve_inputs(run: Run) -> tuple[list[dict], dict[str, list[dict]], list[str]]:
    metas = run.archive.all()
    return metas, {m["id"]: run.archive.attempts(m["id"]) for m in metas}, run.state()["dataset"]["tasks"]


def run_validation(run: Run, finalists: Sequence[str]) -> dict[str, list[dict]]:
    """XP-17, `02` section 6.6: each finalist `finalists.validation_passes` passes of the VALIDATION split, all
    started together in one window, every rule enforced, each capped at the smaller of
    `stage_caps_usd.validation_arm` and the money left (less the TEST share, EA-50) divided by the finalists still
    to run (EA-41). Returns the trials of each finalist."""
    cfg, st = run.config, run.state()
    dataset = _dataset(run, "validation")
    passes = int(cfg["finalists"]["validation_passes"])
    fallback = cfg["eval"]["fallback_trial_cost_usd"]
    concurrency = window_concurrency(cfg["eval"]["concurrency_total"], len(finalists))
    requests = []
    for cid in finalists:
        meta = run.archive.get(cid)
        out = run.finalists_dir / "validation" / cid
        requests.append(EvalRequest(version_dir=run.archive.version_dir(cid), dataset=dataset["path"], out=out,
                                   bucket="validation", candidate=cid, concurrency=concurrency, max_cost_usd=0.0,
                                   version_sha256=meta["version_sha256"], attempts=passes,
                                   resume=(out / "results.json").exists(),
                                   models_baseline=tuple(st["models_baseline"])))
    results: dict[str, EvalResult] = {}
    todo = []
    for req in requests:
        prior = _finished(run, req)
        if prior is not None:
            results[req.candidate] = prior
        else:
            todo.append(req)
    if todo:
        _pause_on_stop_file(run, "VALIDATION")
        _check_kernel(run)
        for req in todo:
            if hashes.hash_version(req.version_dir) != req.version_sha256:
                raise FinalistsError(ENV, f"the archived version of {req.candidate} changed (EA-42)")
        spend = run.archive.spend()
        validation_share = (cfg["finalists"]["top_k"] + 1) * passes * len(dataset["tasks"]) * fallback
        test_share = max(0.0, spend["reserved_final_usd"] - validation_share)
        own = sum(_entry_usd(run, r.candidate, "validation") for r in todo)
        left = money(st["run_cap_usd"] - spend["total_usd"] - test_share + own)
        reserve = money(len(todo) * passes * len(dataset["tasks"]) * fallback)
        if left < reserve:
            raise FinalistsError(CAP, f"VALIDATION needs ${reserve:.2f} and ${left:.2f} is left; no call started "
                                      "(EA-41); the owner may raise-cap")
        caps = window_caps(left, [cfg["budget"]["stage_caps_usd"]["validation_arm"]] * len(todo))
        todo = [replace(r, max_cost_usd=cap) for r, cap in zip(todo, caps)]
        launched = _launch(run, todo, retry_under_hold=False)
        hold = run.state()["hold"]
        if hold is not None:
            raise FinalistsError(HOLD, f"VALIDATION: the hold {hold['reason']} was set ({hold['detail']}); no plan is "
                                       "written; after release-hold, run finalists again (EA-46, XP-44)")
        _raise_on_status(run, launched, "VALIDATION")
        results.update({r.request.candidate: r for r in launched})
    check_combinable(run, [{"name": f"finalist {cid}", "results": results[cid].results,
                            "version_sha256": run.archive.get(cid)["version_sha256"],
                            "version": f"candidates/{cid}/version", "mode": "forum",
                            "out": f"finalists/validation/{cid}"} for cid in finalists],
                     kernel_sha256=st["kernel_sha256"], harness_commit=st["harness_commit"])
    return {cid: read_trials(results[cid].results, fallback) for cid in finalists}


def write_validation(run: Run, dataset_ref: str, picks: Picks, scores: Mapping[str, tuple[Fraction, list, int]],
                     winner: str, winner_is_base: bool) -> dict:
    """`finalists/validation.json` (`02` section 5.15)."""
    finalists = {}
    for cid in picks.finalists:
        score, totals, scored = scores[cid]
        finalists[cid] = {"version_sha256": run.archive.get(cid)["version_sha256"],
                          "evolve_score": _num(picks.scores[cid]), "totals": totals, "scored": scored,
                          "score": _num(score)}
    record = {"schema_version": SCHEMA_VERSION, "dataset": dataset_ref, "finalists": finalists, "winner": winner,
              "winner_is_base": winner_is_base}
    write_json_atomic(run.finalists_dir / "validation.json", record)
    return record


def write_plan(run: Run, picks: Picks, winner: str, winner_is_base: bool, describe_rules: Sequence[str]) -> dict:
    """`finalists/plan.json` (`02` section 5.14): the arms in the seeded start order (XP-21) with their versions
    and hashes, rule modes, attempts, concurrency and the cap each would get now (EA-41); frozen before the first
    TEST trial; only its `test` block changes later."""
    cfg, st = run.config, run.state()
    seed = cfg["run"]["seed"]
    names = start_order(arm_names(cfg, winner_is_base=winner_is_base, describe_rules=describe_rules), seed)
    arms = [arm_definition(n, cfg, winner, describe_rules) for n in names]
    if any(winner_is_base and a["version"] != f"candidates/{BASE}/version" and a["version"].startswith("candidates/")
           for a in arms):
        raise AssertionError("XP-19: no evolved version goes to TEST when the base won")
    if arms:
        concurrency = window_concurrency(cfg["eval"]["concurrency_total"], len(arms))
        left = money(st["run_cap_usd"] - run.archive.spent())
        caps = window_caps(left, [arm_cap(cfg, a["attempts"]) for a in arms])
        for arm, cap in zip(arms, caps):
            path = run.version_path(arm["version"])
            if not path.is_dir():
                raise FinalistsError(ENV, f"the version folder of arm {arm['name']} is missing: {arm['version']}")
            arm.update(version_sha256=hashes.hash_version(path), concurrency=concurrency, cap_usd=cap)
    arms = [{k: a[k] for k in ("name", "version", "version_sha256", "mode", "rule_modes", "attempts", "concurrency",
                               "cap_usd", "out")} for a in arms]
    plan = {"schema_version": SCHEMA_VERSION, "tier": cfg["run"]["tier"], "finalists": picks.finalists,
            "winner": winner, "winner_is_base": winner_is_base,
            "describe_rules": [] if winner_is_base else list(describe_rules), "arms": arms,
            "kernel_sha256": st["kernel_sha256"], "harness_commit": st["harness_commit"], "seed": seed,
            "test": {"started_at": None, "completed_at": None}}
    write_json_atomic(run.finalists_dir / "plan.json", plan)
    return plan


def finalists(run: Run) -> dict:
    """EA-9 `finalists`: phase `finalists`; XP-16 picks; VALIDATION (skipped when nothing is flagged or
    `finalists.validation_passes` is 0, and the base is final); the winner (XP-18, XP-19); `validation.json` and
    `plan.json`. Returns the plan."""
    refuse(run, "finalists")
    cfg = run.config
    if run.state()["phase"] != "finalists":
        run.archive.update_state(phase="finalists")
        run.event("phase", phase="finalists")
    metas, attempts, tasks = evolve_inputs(run)
    top_k = int(cfg["finalists"]["top_k"])
    picks = pick_finalists(metas, attempts, tasks, top_k=top_k)
    dataset = _dataset(run, "validation")
    for cid in picks.evolved:
        if picks.provisional[cid]:
            run.say(f"{cid} is ranked on what it has: its fresh pass is missing (XP-16)")
    if not picks.evolved or int(cfg["finalists"]["validation_passes"]) == 0:
        picks = Picks([], picks.scores, picks.provisional)
        scores: dict = {}
        winner, winner_is_base = BASE, True
        run.say("no flagged version: VALIDATION is not run and the base is final (XP-16)")
    else:
        trials = run_validation(run, picks.finalists)
        scores = {cid: validation_score(trials[cid], dataset["tasks"]) for cid in picks.finalists}
        winner, winner_is_base = choose_winner({c: s[0] for c, s in scores.items()}, picks.scores)
    describe = [] if winner_is_base else delta_rules(run.archive.version_dir(winner), run.archive.version_dir(BASE))
    write_validation(run, dataset["ref"], picks, scores, winner, winner_is_base)
    plan = write_plan(run, picks, winner, winner_is_base, describe)
    run.event("finalists", finalists=picks.finalists, winner=winner, winner_is_base=winner_is_base,
              describe_rules=plan["describe_rules"], arms=[a["name"] for a in plan["arms"]])
    if winner_is_base:
        run.say("The search did not produce a rulebook that beat the base on VALIDATION; the base is final (XP-19). "
                "Validation selection is noisy (2 passes on 20 tasks); this does not show that no evolved version "
                "is better.")
    else:
        run.say(f"winner {winner}; describe rules: {', '.join(describe) or 'none (C3 not testable, XP-36)'}")
    run.say("test arms: " + (", ".join(a["name"] for a in plan["arms"]) or "none: no test (05 section 17)"))
    return plan


def run_test(run: Run) -> dict:
    """EA-9 `test`, XP-21, XP-22: the arms of `plan.json` once, all started in one window in the seeded order, each
    call capped at the smaller of its arm cap and the money left divided by the arms remaining (EA-41); a crashed
    call is resumed once; an incomplete test is resumed by running the command again. Returns the plan."""
    refuse(run, "test")
    plan_path = run.finalists_dir / "plan.json"
    plan = read_json(plan_path)
    if not plan["arms"]:
        raise FinalistsError(ENV, "the plan has no test arms: in the pilot, nothing was flagged or the base won the "
                                  "minimal validation, so TEST is not run (05 section 17)")
    cfg, st = run.config, run.state()
    if st["phase"] != "test":
        run.archive.update_state(phase="test")
        run.event("phase", phase="test")
    if plan["test"]["started_at"] is None:
        plan["test"]["started_at"] = utc_now()
        write_json_atomic(plan_path, plan)
    dataset = _dataset(run, "test")
    fallback = cfg["eval"]["fallback_trial_cost_usd"]
    requests = []
    for arm in plan["arms"]:
        out = run.run_dir / arm["out"]
        requests.append(EvalRequest(version_dir=run.version_path(arm["version"]), dataset=dataset["path"], out=out,
                                   bucket="test", candidate=arm["name"], concurrency=arm["concurrency"],
                                   max_cost_usd=0.0, version_sha256=arm["version_sha256"], attempts=arm["attempts"],
                                   resume=(out / "results.json").exists(),
                                   models_baseline=tuple(st["models_baseline"]), mode=arm["mode"],
                                   rule_modes=tuple(arm["rule_modes"].items())))
    todo = [r for r in requests if _finished(run, r) is None]
    if todo:
        _pause_on_stop_file(run, "TEST")
        _check_kernel(run)
        for req in todo:
            if hashes.hash_version(req.version_dir) != req.version_sha256:
                raise FinalistsError(ENV, f"arm {req.candidate}: hash version differs from plan.json (XP-27, EA-42)")
        own = sum(_entry_usd(run, r.candidate, "test") for r in todo)
        left = money(st["run_cap_usd"] - run.archive.spent() + own)
        reserve = money(sum(r.attempts * len(dataset["tasks"]) for r in todo) * fallback)
        if left < reserve:
            raise FinalistsError(CAP, f"TEST needs ${reserve:.2f} and ${left:.2f} is left; no call started (EA-41); "
                                      "the owner may raise-cap")
        caps = window_caps(left, [arm_cap(cfg, r.attempts) for r in todo])
        launched = _launch(run, [replace(r, max_cost_usd=cap) for r, cap in zip(todo, caps)])
        hold = run.state()["hold"]
        if hold is not None:  # 05 section 14: the test is not stopped; the report states the change per pass
            run.say(f"hold {hold['reason']} set during the test window ({hold['detail']}); the test was not stopped")
        _raise_on_status(run, launched, "TEST")
    plan["test"]["completed_at"] = utc_now()
    write_json_atomic(plan_path, plan)
    run.event("test_complete", arms=[a["name"] for a in plan["arms"]])
    run.say(f"test complete: {len(plan['arms'])} arms")
    return plan


# ============================================================================================ checks


def check_combinable(run: Run, calls: Sequence[Mapping], *, kernel_sha256: str, harness_commit: str) -> None:
    """XP-27: refuse to combine results whose kernel hash, models, thinking levels, limits, backend or harness
    commit differ, results of a version whose hash is not the planned one, and any `unlocked` results (EA-39).
    Each call is `{name, results, version_sha256, version, mode, out}` (`version` and `out` as in `plan.json`)."""
    backends, models, thinking, limits = set(), set(), set(), set()
    fingerprints = _fingerprints(run)
    for call in calls:
        name, results = call["name"], call["results"]
        if results.get("unlocked"):
            raise FinalistsError(ENV, f"XP-27: {name} has unlocked results (EA-39)")
        if results["version_sha256"] != call["version_sha256"]:
            raise FinalistsError(ENV, f"XP-27: {name} ran a version whose hash is not the planned one")
        if results["kernel_sha256"] != kernel_sha256:
            raise FinalistsError(ENV, f"XP-27: {name} ran another kernel")
        backends.add(results["backend"])
        if call["mode"] == "forum":
            models.add(json.dumps(results["models"], sort_keys=True))
            thinking.add(json.dumps(results["thinking"], sort_keys=True))
            rulebook = run.version_path(call["version"]) / "rulebook.yaml"
            if rulebook.exists():
                limits.add(json.dumps((yaml.safe_load(rulebook.read_text(encoding="utf-8")) or {}).get("limits"),
                                      sort_keys=True))
        for fp in fingerprints:
            if fp.get("out") == call["out"] and fp.get("harness_commit") != harness_commit:
                raise FinalistsError(ENV, f"XP-27: {name} ran at another harness commit")
    for what, values in (("backend", backends), ("models", models), ("thinking levels", thinking),
                         ("limits", limits)):
        if len(values) > 1:
            raise FinalistsError(ENV, f"XP-27: the {what} of the calls differ")


def check_arm_results(run: Run, plan: Mapping, results_by_arm: Mapping[str, dict]) -> None:
    """XP-27 over the test arms of `plan.json`."""
    arms = {a["name"]: a for a in plan["arms"]}
    check_combinable(run, [{"name": f"arm {n}", "results": r, "version_sha256": arms[n]["version_sha256"],
                            "version": arms[n]["version"], "mode": arms[n]["mode"], "out": arms[n]["out"]}
                           for n, r in results_by_arm.items()],
                     kernel_sha256=plan["kernel_sha256"], harness_commit=plan["harness_commit"])


def describe_arm_check(summaries: Iterable[Mapping], describe_rules: Sequence[str]) -> list[str]:
    """Q-E9-4 on the describe arm's trials: each `summary.json` shows `describe_only` for exactly the rules of
    `plan.describe_rules`, and those rules made no decision other than allow. Returns the problems."""
    problems = []
    for i, summary in enumerate(summaries):
        modes = summary.get("rule_modes") or {}
        if set(modes) != set(describe_rules) or any(v != "describe_only" for v in modes.values()):
            problems.append(f"trial {i}: rule_modes {sorted(modes)} is not {sorted(describe_rules)}")
        for rule in describe_rules:
            for hook, counts in ((summary.get("rules") or {}).get(rule, {}).get("by_hook") or {}).items():
                if any(counts.get(e) for e in NON_ALLOW):
                    problems.append(f"trial {i}: {rule} made a non-allow decision at {hook}")
    return problems


_RECORD = re.compile(r"\b([0-9a-f]{64})\b")
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def recorded_hash(text: str, version: str) -> tuple[str | None, str | None]:
    """The `hash version` and date recorded for `version` in `preregistration.md` or `baseline-results.md`: the
    last line that names the version and holds a 64-hex hash (and, if any, a YYYY-MM-DD date)."""
    found: tuple[str | None, str | None] = (None, None)
    for line in text.splitlines():
        if re.search(rf"(?<![\w-]){re.escape(version)}(?![\w-])", line) and (h := _RECORD.search(line)):
            d = _DATE.search(line)
            found = (h.group(1), d.group(1) if d else None)
    return found


def freeze_check(run: Run, preregistration: str, baseline_results: str,
                 versions: Sequence[str] = ("v000-base", "c-hand")) -> list[str]:
    """Q-E9-2 (E-17, Q-M6-9), before VALIDATION: `hash version` of each frozen version equals the value recorded in
    both files; the comparison rulebooks' entries are dated no later than round 1 (the first candidate's `created_at` date);
    `state.phase` is `finalists`. Returns the problems (empty when the freeze holds)."""
    problems = []
    if run.state()["phase"] != "finalists":
        problems.append(f"state.phase is {run.state()['phase']}, not finalists")
    first = sorted((m for m in run.archive.all() if m["id"] != BASE), key=lambda m: m["id"])
    round1 = first[0]["created_at"][:10] if first else None
    for version in versions:
        path = run.tree / "decorum" / "versions" / version
        if not path.is_dir():
            problems.append(f"{version}: missing")
            continue
        actual = hashes.hash_version(path)
        for name, text in (("preregistration.md", preregistration), ("baseline-results.md", baseline_results)):
            recorded, date = recorded_hash(text, version)
            if recorded != actual:
                problems.append(f"{version}: hash in {name} is {recorded}, the folder's is {actual}")
            if version != "v000-base" and name == "preregistration.md" and round1 and (date is None or date > round1):
                problems.append(f"{version}: the entry in {name} is not dated before round 1 ({round1})")
    return problems


# ============================================================================================ report data


def _num(x: Fraction | float | None, places: int = 4) -> float | None:
    return None if x is None else round(float(x), places)


def _pp(x: float | Fraction | None) -> float | None:
    return None if x is None else round(100.0 * float(x), 4)


def _csv(path: Path, header: Sequence[str], rows: Iterable[Sequence]) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    write_text_atomic(path, buf.getvalue())


def _fingerprints(run: Run) -> list[dict]:
    path = run.run_dir / "host" / "fingerprints.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def comparisons_for(plan: Mapping, rates: Mapping[str, Mapping[str, Fraction]], tasks: Sequence[str], *,
                    resamples: int, seed: int | str, level: float) -> dict[str, Comparison]:
    """The planned comparisons C1 to C3 and the two contrasts of XP-38. When the base won (XP-19), C1 is not
    estimated ("no evolved version beat the base on VALIDATION"), and C2, C3 and the contrasts are the base's."""
    if plan["winner_is_base"]:
        specs = [("C1", None, None, "primary"), ("C2", "base", "c-hand", "primary"),
                 ("C3", "base", "base-describe", "primary"), ("base-minus-c-hand", "base", "c-hand", "descriptive"),
                 ("describe-minus-base", "base-describe", "base", "descriptive")]
    else:
        specs = [("C1", "winner", "base", "primary"), ("C2", "winner", "c-hand", "primary"),
                 ("C3", "winner", "winner-describe", "primary"),
                 ("base-minus-c-hand", "base", "c-hand", "descriptive"),
                 ("describe-minus-base", "winner-describe", "base", "descriptive")]
    out = {}
    for cid, a, b, role in specs:
        if a is None:
            out[cid] = Comparison(cid, "winner", "base", role, status="base_won")
        elif a in rates and b in rates:
            out[cid] = compare(cid, a, b, rates[a], rates[b], tasks, role=role, resamples=resamples, seed=seed,
                               level=level)
        else:
            describe = "describe" in (a + b) and plan["tier"] != "pilot"
            out[cid] = Comparison(cid, a, b, role, status="not_testable" if describe else "not_planned")
    return out


WORDING = {
    "supported": "The claim is supported in this experiment: this evolved rulebook beat the base and one hand-written "
                 "rulebook by a large margin, and enforcing its evolved rules added to describing them.",
    "not supported": "The claim is not supported by this experiment.",
    ("C1", "above zero"): "The evolved rulebook passed more held-out tasks than the base",
    ("C1", "includes zero"): "No difference between the evolved rulebook and the base was detected. The test could "
                             "detect about {mde}; smaller effects are not excluded",
    ("C1", "below zero"): "The evolved rulebook passed fewer held-out tasks than the base",
    ("C2", "above zero"): "The evolved rulebook beat one hand-written fixed rulebook",
    ("C2", "includes zero"): "The evolved rulebook was not shown to beat a hand-written fixed rulebook",
    ("C2", "below zero"): "The evolved rulebook was not shown to beat a hand-written fixed rulebook",
    ("C3", "above zero"): "Enforcing the winner's evolved rules passed more tasks than describing them. The gain is "
                          "not explained by rule text alone",
    ("C3", "includes zero"): "Enforcement was not shown to add to the rule text. A gain over the base, if any, may "
                             "come from the text",
    ("C3", "below zero"): "Enforcement was not shown to add to the rule text. A gain over the base, if any, may "
                          "come from the text",
    "C1C3": "The search found a better rulebook; this experiment cannot say that enforcement is why.",
    ("C2", "above zero", "base"): "The base rulebook beat one hand-written fixed rulebook",
    ("C2", "includes zero", "base"): "The base rulebook was not shown to beat a hand-written fixed rulebook",
    ("C2", "below zero", "base"): "The base rulebook was not shown to beat a hand-written fixed rulebook",
    ("C3", "above zero", "base"): "Enforcing the base's rules passed more tasks than describing them all "
                                  "(`all=describe_only`); this measures enforcement of the whole base rulebook, not "
                                  "of an evolved change",
    ("C3", "includes zero", "base"): "Enforcement of the base rulebook was not shown to add to its rule text "
                                     "(`all=describe_only`)",
    ("C3", "below zero", "base"): "Enforcement of the base rulebook was not shown to add to its rule text "
                                  "(`all=describe_only`)",
    "base_won": "The search did not produce a rulebook that beat the base on VALIDATION. Validation selection is noisy "
                "(2 passes on 20 tasks); this does not show that no evolved version is better.",
}


def _mde_figures() -> dict:
    path = SIM_REPORTS / "mde.json"
    return read_json(path) if path.exists() else {}


MDE_MODELS = (("sparse_fix", "sparse fixes"), ("logit_shift", "diffuse effects"))  # conservative first


def mde_figure(mde: Mapping, model: str, design: str):
    """The rounded MDE of one effect model and design from the simulation report, or None."""
    return (((mde.get("models") or {}).get(model) or {}).get("designs", {}).get(design) or {}).get("mde_pp_rounded")


def mde_text(mde: Mapping, design: str) -> str:
    """The MDE as 05 section 13 words it: "<sparse> points if the gain is concentrated on a few tasks, or about
    <diffuse> if it is spread over many", from the simulation report's two effect models."""
    sparse, diffuse = (mde_figure(mde, m, design) for m, _ in MDE_MODELS)
    if sparse is None and diffuse is None:
        return "<MDE from E2> points"
    if diffuse is None:
        return f"{sparse} points"
    if sparse is None:
        return f"{diffuse} points"
    return f"{sparse} points if the gain is concentrated on a few tasks, or about {diffuse} if it is spread over many"


XP36_LIMITS = [
    "A change to a rulebook value (a rule's value, a kernel option, a thread type) cannot be made describe-only; "
    "such a change stays enforced in both arms and C3 does not measure it.",
    "For a built-in rule the winner changed, the whole rule is described and not enforced in the describe arm, "
    "including what it enforced in the base.",
    "If the delta has no rule file (rulebook values only, or only a deleted rule), the describe arm is left out "
    "and C3 is not testable for this winner; the claim cannot then be called supported.",
    "A described but unenforced `defer` or `route` rule may mislead agents (they read that an action will be "
    "deferred or routed, and it is not), so the twin can do worse for that reason alone and C3 can overstate "
    "what enforcement adds.",
]
REPORT_NOTES = [
    "The best-of-N curve is a bound: it assumes an oracle that always picks a passing attempt. A task with fewer "
    "than N scored attempts counts as passed if any of its attempts passed, which biases the curve upward and keeps "
    "it a bound (XP-32).",
    "Spend of the TEST arms is entered in spend.json as `<arm>:test:1`, with the arm name in the `candidate` field "
    "(02 section 5.7); VALIDATION calls are `<finalist>:validation:1`.",
]


def conclusions(plan: Mapping, comps: Mapping[str, Comparison], verdict: Mapping, mde: Mapping) -> list[str]:
    """The sentences of `05` section 13 for this result, each with its estimate and interval."""
    design = "pilot" if plan["tier"] == "pilot" else "full"
    figure = mde_text(mde, design)
    lines = []
    if verdict["verdict"] in WORDING:
        lines.append(WORDING[verdict["verdict"]])
    else:
        lines.append(f"Primary analysis not made: {verdict['reason']}.")
    if plan["winner_is_base"]:
        lines.append(WORDING["base_won"])
    for cid in ("C1", "C2", "C3"):
        c = comps.get(cid)
        if c is None or c.status == "base_won":
            if c is not None:
                lines.append("C1: no evolved version beat the base on VALIDATION (XP-19).")
            continue
        if c.interval is None:
            what = "not testable for this winner (XP-36)" if c.status == "not_testable" else "not planned"
            lines.append(f"{cid}: {what}.")
            continue
        shown = "shown" if c.shown else "not shown"
        key = (cid, c.direction, "base") if plan["winner_is_base"] else (cid, c.direction)
        text = WORDING[key].format(mde=figure)
        lines.append(f"{cid} ({c.a} minus {c.b}), {shown}: {text} (estimate {c.interval.estimate:+.1f} points, 95% "
                     f"interval {c.interval.low:+.1f} to {c.interval.high:+.1f}).")
    c1, c3 = comps.get("C1"), comps.get("C3")
    if c1 is not None and c3 is not None and c1.direction == "above zero" and c3.direction == "includes zero":
        lines.append(WORDING["C1C3"])
    for cid in ("base-minus-c-hand", "describe-minus-base"):
        c = comps.get(cid)
        if c is not None and c.interval is not None:
            lines.append(f"{cid} ({c.a} minus {c.b}), descriptive (XP-38): estimate {c.interval.estimate:+.1f} points, "
                         f"95% interval {c.interval.low:+.1f} to {c.interval.high:+.1f}.")
    c3 = comps.get("C3")
    if c3 is not None and c3.status != "not_planned":
        if plan["winner_is_base"]:
            lines.append("Limits of C3 (XP-36): the base won, so the describe arm uses `all=describe_only`, which "
                         "measures enforcement of the base's whole rulebook, not of an evolved change.")
        else:
            lines.append("Limits of C3 (XP-36):")
            lines += [f"{i}. {text}" for i, text in enumerate(XP36_LIMITS, start=1)]
    lines.append("Notes:")
    lines += [f"- {note}" for note in REPORT_NOTES]
    return lines


def _spend_summary(run: Run) -> dict:
    """XP-33 and T4: each bucket with the estimated share, and the three sums (rounds, search, everything); the
    setup run and the integration spend are separate lines outside the protocol total."""
    spend = run.archive.spend()
    fallback = run.config["eval"]["fallback_trial_cost_usd"]

    def estimated(entries: Iterable[dict]) -> float:
        return sum(e["usd"] if e["source"] == "estimate" else e["estimated_trials"] * fallback for e in entries)

    buckets = {}
    for bucket, usd in sorted(spend["by_bucket"].items(), key=lambda kv: BUCKETS.index(kv[0])):
        entries = [e for e in spend["entries"] if e["bucket"] == bucket]
        buckets[bucket] = {"usd": usd, "estimated_usd": money(estimated(entries))}
    rounds = sum(spend["by_bucket"].get(b, 0.0) for b in ROUND_BUCKETS)
    search = rounds + spend["by_bucket"].get("noise", 0.0) + spend["by_bucket"].get("validation", 0.0)
    total = spend["total_usd"]
    out = {"buckets": buckets, "rounds_usd": money(rounds), "search_usd": money(search), "total_usd": money(total),
           "estimated_usd": money(estimated(spend["entries"])),
           "estimated_share": round(estimated(spend["entries"]) / total, 4) if total else 0.0,
           "setup_run_usd": None, "integration_usd": None}
    setup = run.run_dir.parent / "setup" / "spend.json"
    if setup.exists() and setup.resolve() != (run.run_dir / "spend.json").resolve():
        out["setup_run_usd"] = read_json(setup)["total_usd"]
    paid = sorted((run.run_dir.parent / "paid-tests").glob("*/report.json"))
    if paid:
        total_paid = 0.0
        for path in paid:
            entry = read_json(path).get("spend")
            total_paid += float((entry.get("usd") if isinstance(entry, dict) else entry) or 0.0)
        out["integration_usd"] = money(total_paid)
    return out


def model_changes(run: Run, plan: Mapping | None) -> list[tuple[str, int, list[str]]]:
    """05 section 14: a returned model id that changed during the test window, per arm and pass: the distinct ids
    of the trials' session files of that pass (`backend.trial_models`), judged by the same rule as the call's
    fingerprint (`backend.models_changed`: within `state.models_baseline` and equal to what the arm requested)."""
    baseline = set(run.state().get("models_baseline") or [])
    if plan is None or not baseline:
        return []
    out = []
    for arm in plan["arms"]:
        path = run.run_dir / arm["out"] / "results.json"
        if not path.exists():
            continue
        results = read_json(path)
        for entry in results.get("attempts", []):
            models: set[str] = set()
            for trial in entry.get("trials", []):
                models |= trial_models(trial["trial_dir"])
            if models_changed(models, baseline, results.get("models"), results.get("mode", arm["mode"])):
                out.append((arm["name"], entry["attempt"], sorted(models)))
    return out


def _proposal_change(path: Path) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    m = re.search(r"^## Change\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else ""


def _rule_activity(trials: Sequence[Mapping]) -> dict[tuple[str, str, str], int]:
    """T11: decisions by rule, hook and effect, summed over the arm's `summary.json` files (read through each
    trial's `trial_dir`)."""
    totals: dict[tuple[str, str, str], int] = {}
    for t in trials:
        path = Path(str(t["trial_dir"])) / "summary.json"
        if not path.is_file():
            continue
        for rule, entry in (read_json(path).get("rules") or {}).items():
            for hook, counts in (entry.get("by_hook") or {}).items():
                for effect in EFFECTS:
                    if counts.get(effect):
                        key = (rule, hook, effect)
                        totals[key] = totals.get(key, 0) + int(counts[effect])
    return totals


def analyse(run: Run) -> dict:
    """EA-9 `report`: every table and figure of `05` section 16 as data files under `finalists/analysis/`. Free and
    repeatable; no number is typed by hand. Returns `report.json`'s content."""
    refuse(run, "report")
    cfg, st = run.config, run.state()
    out = run.finalists_dir / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    plan = read_json(run.finalists_dir / "plan.json") if (run.finalists_dir / "plan.json").exists() else None
    validation = read_json(run.finalists_dir / "validation.json") \
        if (run.finalists_dir / "validation.json").exists() else None
    seed = plan["seed"] if plan else cfg["run"]["seed"]
    resamples = int(cfg["stats"]["bootstrap_resamples"])
    level = float(cfg["stats"]["ci_level"])
    fallback = cfg["eval"]["fallback_trial_cost_usd"]
    files: dict[str, str] = {}
    report: dict = {"schema_version": SCHEMA_VERSION, "run_id": st["run_id"], "tier": cfg["run"]["tier"],
                    "seed": seed, "bootstrap_resamples": resamples, "ci_level": level}

    # T1 splits
    lock = run.tree / "decorum" / "evolver" / "splits" / "splits.lock.json"
    splits = read_json(lock) if lock.exists() else {"missing": "decorum/evolver/splits/splits.lock.json"}
    write_json_atomic(out / "splits.json", splits)
    files["T1"] = "splits.json"

    # T2 noise run
    classes = run.run_dir / "task_classes.json"
    if classes.exists():
        tc = read_json(classes)
        noise = {k: tc.get(k) for k in ("passes", "totals", "mean", "sd", "counts", "flipped", "validity",
                                        "infra_rate_per_pass", "cost_usd", "rule_decisions", "health")}
        write_json_atomic(out / "noise.json", noise)
        files["T2"] = "noise.json"

    # T3 round log, F1 trajectory, F5 lineage
    metas, attempts, tasks = evolve_inputs(run)
    rows, lineage_rows = [], []
    for m in sorted(metas, key=lambda m: m["id"]):
        score = selection.score(attempts.get(m["id"], ()), tasks)
        prov = selection.provisional(attempts.get(m["id"], ()), tasks)
        decision = run.archive.decision(m["id"]) or {}
        flagged_score = _num(score) if m["status"] == "flagged" else None
        rows.append([m["id"], m["version_name"], m["parent"] or "", m["round"], m["status"], m["outcome"] or "",
                     flagged_score, "*" if prov and m["status"] == "flagged" else "",
                     (m.get("fresh") or {}).get("state"), (m.get("costs") or {}).get("total"),
                     decision.get("summary", "")])
        lineage_rows.append([m["id"], m["parent"] or "", m["status"], m["outcome"] or ""])
    _csv(out / "rounds.csv", ["candidate", "version", "parent", "round", "status", "outcome",
                              f"evolve_score ({EVOLVE_LABEL})", "provisional", "fresh", "cost_usd", "summary"], rows)
    _csv(out / "trajectory.csv", ["round", "candidate", "status", "evolve_score", "label"],
         [[r[3], r[0], r[4], r[6], EVOLVE_LABEL] for r in rows])
    _csv(out / "lineage.csv", ["candidate", "parent", "status", "outcome"], lineage_rows)
    files.update({"T3": "rounds.csv", "F1": "trajectory.csv", "F5": "lineage.csv"})
    report["candidates"] = [{"id": r[0], "status": r[4], "outcome": r[5]} for r in rows]

    # T4 spend (XP-33)
    spend = _spend_summary(run)
    _csv(out / "spend.csv", ["line", "usd", "estimated_usd"],
         [[b, v["usd"], v["estimated_usd"]] for b, v in spend["buckets"].items()]
         + [["rounds (proposer to fresh)", spend["rounds_usd"], None],
            ["search (rounds + noise + validation)", spend["search_usd"], None],
            ["everything", spend["total_usd"], spend["estimated_usd"]],
            ["estimated share", spend["estimated_share"], None],
            ["setup run (outside the protocol total)", spend["setup_run_usd"], None],
            ["integration E4, E6, E7 (outside the protocol total)", spend["integration_usd"], None]])
    files["T4"] = "spend.csv"
    report["spend"] = spend

    # T5 validation
    if validation is not None:
        vrows = []
        for cid, f in validation["finalists"].items():
            for i, total in enumerate(f["totals"], start=1):
                vrows.append([cid, i, total, f["score"], f["evolve_score"], cid == validation["winner"]])
        _csv(out / "validation.csv", ["finalist", "pass", "total", "score", "evolve_score", "winner"], vrows)
        files["T5"] = "validation.csv"
        provisional = [c for c in validation["finalists"]
                       if c != BASE and selection.provisional(attempts.get(c, ()), tasks)]
        report["validation"] = {"winner": validation["winner"], "winner_is_base": validation["winner_is_base"],
                                "scores": {c: f["score"] for c, f in validation["finalists"].items()},
                                "ranked_on_what_it_has": provisional,
                                "label": "VALIDATION: selection data, not a result (XP-20)"}

    # T8 MDE and simulation figures
    mde = _mde_figures()
    acceptance = SIM_REPORTS / "acceptance.json"
    t8 = [["design-review approximation (one-sided 5%, no effect heterogeneity; optimistic)", 11, 14],
          ["independent check with the pre-registered two-sided bootstrap", "about 14 to 18", "about 17 to 21"],
          *[[f"computed in E2 with the real analysis code (XP-40), {label}",
             mde_figure(mde, model, "full") or "<MDE from E2>", mde_figure(mde, model, "pilot") or "<MDE from E2>"]
            for model, label in MDE_MODELS]]
    _csv(out / "mde.csv", ["figures", "full protocol (3 passes), points", "pilot (2 passes), points"], t8)
    write_json_atomic(out / "simulation.json", {"mde": mde, "acceptance": read_json(acceptance)
                                                if acceptance.exists() else "not in loop/tests/sim/reports/"})
    files["T8"] = "mde.csv, simulation.json"
    report["mde"] = {r[0]: {"full": r[1], "pilot": r[2]} for r in t8}

    # T10 what the winner changed
    if plan is not None and not plan["winner_is_base"]:
        w = plan["winner"]
        lines = [f"# What the winner changed: {w}", "", f"Lineage: {' <- '.join(run.archive.lineage(w))}", "",
                 f"Rule files of the evolved delta (describe rules, XP-36): {', '.join(plan['describe_rules']) or 'none'}",
                 ""]
        for cid in run.archive.lineage(w):
            if cid == BASE:
                continue
            manifest = run.archive.version_dir(cid) / "manifest.json"
            changes = read_json(manifest).get("changes", []) if manifest.exists() else []
            lines.append(f"## {cid}")
            for ch in changes:
                lines.append(f"- {ch.get('component')} `{ch.get('key')}`: {ch.get('what', '')}")
            change = _proposal_change(run.archive.candidates_dir / cid / "proposal.md")
            if change:
                lines += ["", "Change:", "", change]
            lines.append("")
        write_text_atomic(out / "changes.md", "\n".join(lines))
        files["T10"] = "changes.md"

    # T12 deviations
    dev = []
    if cfg["run"]["tier"] == "pilot":
        dev.append(["pilot tier (a signed deviation, XP-43)", "", ""])
    for r in st.get("cap_raises", []):
        dev.append(["raised cap", f"{r['from_usd']} -> {r['to_usd']}", r["reason"]])
    for h in st.get("holds_released", []):
        dev.append(["released hold", h["reason"], h.get("release_reason", "")])
    if st.get("isolation_level") != "container":
        dev.append(["accepted isolation level", st.get("isolation_level"), "preregistration.md"])
    for arm, n, models in model_changes(run, plan):
        dev.append(["returned model id changed in the test window", f"arm {arm}, pass {n}", ",".join(models)])
    _csv(out / "deviations.csv", ["deviation", "detail", "reason"], dev)
    files["T12"] = "deviations.csv"
    report["deviations"] = dev

    # TEST: T6, T7, T9, T11, T13, F2, F3, F4
    if plan is None or not plan["arms"] or not plan["test"]["completed_at"]:
        report["test"] = "not run" if plan is None or not plan["arms"] else "not complete"
        if plan is not None and plan["winner_is_base"]:
            report["conclusions"] = [WORDING["base_won"]]
            write_text_atomic(out / "conclusions.md", "\n\n".join(report["conclusions"]) + "\n")
            files["conclusions"] = "conclusions.md"
    else:
        report.update(_analyse_test(run, plan, out, files, seed=seed, resamples=resamples, level=level,
                                    fallback=fallback, mde=mde, search_usd=spend["search_usd"]))
    report["files"] = files
    write_json_atomic(out / "report.json", report)
    index = ["# Report data (05 section 16)", "", "| Table or figure | File |", "|---|---|"]
    index += [f"| {k} | `{v}` |" for k, v in files.items()]
    write_text_atomic(out / "index.md", "\n".join(index) + "\n")
    return report


def _analyse_test(run: Run, plan: Mapping, out: Path, files: dict, *, seed, resamples: int, level: float,
                  fallback: float, mde: Mapping, search_usd: float) -> dict:
    dataset = _dataset(run, "test")
    tasks = dataset["tasks"]
    repo_of = {t: m["repo"] for t, m in dataset["task_meta"].items()}
    results_by_arm = {}
    for arm in plan["arms"]:
        path = run.run_dir / arm["out"] / "results.json"
        if not path.exists():
            raise FinalistsError(ENV, f"arm {arm['name']} has no results.json")
        results = read_json(path)
        if not results["complete"]:
            raise FinalistsError(ENV, f"arm {arm['name']}: the call did not finish (XP-23); resume the test")
        results_by_arm[arm["name"]] = results
    check_arm_results(run, plan, results_by_arm)
    trials = {name: read_trials(r, fallback) for name, r in results_by_arm.items()}
    rates = {name: task_rates(t) for name, t in trials.items()}
    attempts = {a["name"]: a["attempts"] for a in plan["arms"]}

    # T6 arms
    summaries = {name: arm_summary(trials[name], tasks, attempts[name], resamples=resamples, seed=seed, level=level)
                 for name in trials}
    _csv(out / "arms.csv",
         ["arm", "attempts", "tasks", "tasks_scored", "tasks_dropped", "trials", "unscored", "rule_invalid",
          "pass_at_1_pp", "ci_low_pp", "ci_high_pp", "pass_at_k_pp", "pass_hat_k_pp", "k", "k_tasks",
          "passes_over_10pct_unscored", "cost_mean_usd", "cost_median_usd", "cost_total_usd", "estimated_trials",
          "claim"],
         [[name, s["k"], s["tasks"], s["tasks_scored"], len(s["tasks_dropped"]), s["trials"], s["unscored"],
           s["rule_invalid"], _pp(s["pass_at_1"]), _num(s["interval"].low if s["interval"] else None),
           _num(s["interval"].high if s["interval"] else None), _pp(s["pass_at_k"]), _pp(s["pass_hat_k"]), s["k"],
           s["k_tasks"], " ".join(map(str, s["passes_over_10pct_unscored"])), _num(s["cost_mean"]),
           _num(s["cost_median"]), _num(s["cost_total"]), s["estimated_trials"],
           "descriptive, no comparison claim (XP-31)" if name in OPTIONAL_ARMS else ""]
          for name, s in summaries.items()])
    files["T6"] = "arms.csv"

    # T7, F3 paired comparisons and the primary analysis
    comps = comparisons_for(plan, rates, tasks, resamples=resamples, seed=seed, level=level)
    verdict = primary_verdict(comps, plan["tier"])
    _csv(out / "paired.csv",
         ["comparison", "role", "a", "b", "status", "tasks_used", "tasks_dropped", "dropped_for", "estimate_pp",
          "ci_low_pp", "ci_high_pp", "shown", "direction", "tasks_better", "tasks_equal", "tasks_worse",
          "sign_test_p (exact, reporting only)"],
         [[c.id, c.role, c.a, c.b, c.status, len(c.tasks), len(set().union(*c.dropped.values())) if c.dropped else 0,
           "; ".join(f"{arm}: {len(ts)}" for arm, ts in c.dropped.items() if ts),
           _num(c.interval.estimate if c.interval else None), _num(c.interval.low if c.interval else None),
           _num(c.interval.high if c.interval else None), ("shown" if c.shown else "not shown") if c.interval else "",
           c.direction, c.better if c.interval else None, c.equal if c.interval else None,
           c.worse if c.interval else None, _num(c.sign_test_p, 6)] for c in comps.values()])
    files["T7"] = files["F3"] = "paired.csv"
    write_json_atomic(out / "verdict.json", {**verdict, "rule": "XP-37: supported only if C1, C2 and C3 all have "
                                                               "95% intervals above zero"})
    lines = conclusions(plan, comps, verdict, mde)
    write_text_atomic(out / "conclusions.md", "\n\n".join(lines) + "\n")
    files["T7 verdict"] = "verdict.json, conclusions.md"

    # T13 per repository (XP-39)
    repo_rows = []
    per_repo = {}
    for c in comps.values():
        if c.interval is None:
            continue
        pr = per_repository(c, repo_of)
        per_repo[c.id] = pr
        for repo, v in pr["repositories"].items():
            repo_rows.append([c.id, "repository", repo, v["tasks"], _num(v["estimate"]), ""])
        for repo, est in sorted(pr["loo"].items()):
            repo_rows.append([c.id, "leave out", repo, "", _num(est), ""])
        if pr["loo_min"]:
            repo_rows.append([c.id, "leave-one-out range", f"{pr['loo_min'][0]} .. {pr['loo_max'][0]}", "",
                              f"{_num(pr['loo_min'][1])} .. {_num(pr['loo_max'][1])}",
                              ("depends on one repository: " + ", ".join(pr["depends_on"])) if pr["depends_on"]
                              else ""])
    _csv(out / "per_repository.csv", ["comparison", "row", "repository", "tasks", "estimate_pp", "note"], repo_rows)
    files["T13"] = "per_repository.csv"

    # F2 per task
    arm_order = [a["name"] for a in plan["arms"]]
    counts = {name: tally(trials[name]) for name in arm_order}
    _csv(out / "per_task.csv", ["task", "repository"] + [f"{a} {x}" for a in arm_order for x in ("y", "passes", "scored")],
         [[t, repo_of.get(t, "")] + [v for a in arm_order for v in
                                     (_num(rates[a].get(t)), counts[a].get(t, (0, 0))[1], counts[a].get(t, (0, 0))[0])]
          for t in tasks])
    files["F2"] = "per_task.csv"

    # T9, F4 matched compute (XP-32, XP-35)
    winner_arm = "base" if plan["winner_is_base"] else "winner"
    oracle = {}
    if "base" in counts:
        max_n = attempts["base"]
        curve = {n: best_of_n_bound(counts["base"], n) for n in range(1, max_n + 1)}
        target = summaries[winner_arm]["pass_at_1"] if winner_arm in summaries else Fraction(0)
        ns = n_star(curve, target)
        base_cost = summaries["base"]["cost_mean"] or 0.0
        winner_p1 = float(target)
        base_p1 = float(summaries["base"]["pass_at_1"])
        if winner_p1 <= base_p1:
            statement = "At this budget the search did not buy a gain that repeated attempts could not buy more cheaply."
        else:
            n_used = ns if isinstance(ns, int) else max_n
            reach = (f"reaches {100 * winner_p1:.1f}% at N* = {ns} attempts per task, at N* times the cost per task"
                     if isinstance(ns, int) else
                     f"does not reach {100 * winner_p1:.1f}% within the {max_n} attempts measured")
            if isinstance(ns, int) and ns > 1 and base_cost > 0:
                tail = (f"The search therefore pays for itself after about "
                        f"{search_usd / ((ns - 1) * base_cost):.0f} tasks, where c is the base's cost per trial "
                        f"(${base_cost:.2f}); below that number, repeated attempts with a perfect selector are cheaper.")
            elif base_cost > 0 and n_used > 1:
                tail = (f"The search therefore pays for itself after fewer than about "
                        f"{search_usd / ((n_used - 1) * base_cost):.0f} tasks (c = ${base_cost:.2f} per trial).")
            else:
                tail = ("No break-even number can be given: the base's cost per trial is zero here, or only one "
                        "attempt per task was measured.")
            statement = (f"The search cost ${search_usd:.2f}. The winner's pass@1 on TEST was {100 * winner_p1:.1f}%. "
                         f"The base's {BOUND_LABEL} {reach}. {tail}")
        _csv(out / "oracle.csv", ["N", "bound_pp", "label", "winner_pass_at_1_pp", "n_star"],
             [[n, _pp(v), BOUND_LABEL, _pp(target), ns] for n, v in curve.items()])
        write_text_atomic(out / "breakeven.md", statement + "\n")
        files["T9"] = files["F4"] = "oracle.csv, breakeven.md"
        oracle = {"curve_pp": {n: _pp(v) for n, v in curve.items()}, "n_star": ns, "label": BOUND_LABEL,
                  "winner_pass_at_1_pp": _pp(target), "statement": statement}

    # T11 rule activity
    activity_rows = []
    for name in arm_order:
        for (rule, hook, effect), n in sorted(_rule_activity(trials[name]).items()):
            activity_rows.append([name, rule, hook, effect, n])
    _csv(out / "rule_activity.csv", ["arm", "rule", "hook", "effect", "count"], activity_rows)
    files["T11"] = "rule_activity.csv"

    return {
        "test": "complete",
        "arms": {n: {"pass_at_1_pp": _pp(s["pass_at_1"]),
                     "interval_pp": [_num(s["interval"].low), _num(s["interval"].high)] if s["interval"] else None,
                     "pass_at_k_pp": _pp(s["pass_at_k"]), "pass_hat_k_pp": _pp(s["pass_hat_k"]),
                     "tasks_dropped": s["tasks_dropped"], "cost_per_trial_mean_usd": _num(s["cost_mean"]),
                     "cost_per_trial_median_usd": _num(s["cost_median"]), "cost_total_usd": _num(s["cost_total"])}
                 for n, s in summaries.items()},
        "comparisons": {c.id: {"a": c.a, "b": c.b, "role": c.role, "status": c.status,
                               "estimate_pp": _num(c.interval.estimate) if c.interval else None,
                               "interval_pp": [_num(c.interval.low), _num(c.interval.high)] if c.interval else None,
                               "shown": c.shown, "tasks_used": len(c.tasks),
                               "dropped": {a: ts for a, ts in c.dropped.items() if ts},
                               "better_equal_worse": [c.better, c.equal, c.worse]} for c in comps.values()},
        "verdict": verdict, "conclusions": lines, "per_repository": per_repo, "oracle": oracle,
    }


# ============================================================================================ commands


def _open(args, backend: Backend | None, *, need_backend: bool):
    """The run of `--run`, its frozen configuration checked against `state.json`, and a backend (the run's own,
    made as `evolve.py` makes it, unless one is given)."""
    from loop import evolve

    archive = evolve._existing_archive(args.run)
    run_dir = archive.run_dir
    if evolve._sha256(run_dir / "config.yaml") != archive.state()["config_sha256"]:
        raise FinalistsError(ENV, "config.yaml differs from the copy frozen at init (02 section 5.1)")
    if backend is None and need_backend:
        backend = evolve._make_context(run_dir, archive).backend
    return Run(run_dir=run_dir, tree=evolve._tree(run_dir), archive=archive, config=archive.config(),
               backend=backend, log=evolve.Log(archive))


def _command(name: str, body: Callable[[Run], object], args, backend: Backend | None, need_backend: bool) -> int:
    from loop import evolve

    try:
        archive = evolve._existing_archive(args.run)
        with evolve._run_lock(archive.run_dir):
            run = _open(args, backend, need_backend=need_backend)
            body(run)
        return OK
    except FinalistsError as e:
        print(f"evolve.py {name}: {e.message}", file=sys.stderr)
        return e.code
    except evolve.Exit as e:
        if e.message:
            print(f"evolve.py {name}: {e.message}", file=sys.stderr)
        return e.code


def cmd_finalists(args, backend: Backend | None = None) -> int:
    """EA-9 `finalists --run <id>`."""
    return _command("finalists", finalists, args, backend, need_backend=True)


def cmd_test(args, backend: Backend | None = None) -> int:
    """EA-9 `test --run <id>`."""
    return _command("test", run_test, args, backend, need_backend=True)


def cmd_report(args, backend: Backend | None = None) -> int:
    """EA-9 `report --run <id>`."""
    return _command("report", analyse, args, backend, need_backend=False)
