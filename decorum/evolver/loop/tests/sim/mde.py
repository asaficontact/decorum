"""The minimum detectable effect of the TEST (`05` section 11, XP-40; `06` WE2.11; `07` Q-E2-22).

A simulated experiment draws 30 TEST tasks from `reference_model.yaml` (uniformly, with replacement; a flaky task
draws its own pass probability), gives the winner a true effect that differs between tasks (the `effect` block of
the model's `mde` section), simulates `passes` attempts per task for the winner and for the base, averages the
attempts within each task, and analyses the pair with the analysis code itself: `finalists.paired_bootstrap`,
the function `evolve.py report` calls (no second implementation). An experiment detects the effect when the
two-sided 95% interval lies above zero (XP-28, in the winner's favour). Power at a true effect is the share of
experiments that detect it; the MDE is the smallest true effect with power of at least 80%, interpolated linearly
between the scanned effects.

Every experiment is seeded by (seed, design, effect, experiment number), so the same seed gives the same figures
whatever the number of worker processes.

Command line (the full run, minutes of CPU, writes the report):

    python decorum/evolver/loop/tests/sim/mde.py [--workers N] [--reps R] [--out reports/mde.json]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if __package__ in (None, ""):  # the import root of the loop package (loop/__init__.py), and this folder
    for p in (str(_HERE.parents[2]), str(_HERE)):
        if p not in sys.path:
            sys.path.insert(0, p)

import reference_model  # noqa: E402

from loop import finalists  # noqa: E402

REPORT = _HERE / "reports" / "mde.json"
bootstrap = finalists.paired_bootstrap  # the one implementation (Q-E2-22)


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def _expit(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def _normal_grid(points: int = 241, width: float = 6.0) -> list[tuple[float, float]]:
    """A fixed quadrature of N(0, 1): (z, weight) on an even grid over [-width, width], weights summing to 1."""
    zs = [-width + 2 * width * i / (points - 1) for i in range(points)]
    ws = [math.exp(-z * z / 2) for z in zs]
    total = sum(ws)
    return [(z, w / total) for z, w in zip(zs, ws)]


def population_effect(model: reference_model.ReferenceModel, beta: float, sd: float) -> float:
    """The expected effect over the task population, mean of p_W - p_B, for a logit shift `beta` with per-task
    heterogeneity `sd` (deterministic quadrature; a flaky task's p integrated over its uniform range). Tasks with
    the same specification are computed once and weighted by their count."""
    grid = _normal_grid() if sd > 0 else [(0.0, 1.0)]
    specs: dict[tuple, int] = {}
    for task in model.tasks:
        key = (task.p, task.p_range)
        specs[key] = specs.get(key, 0) + 1
    total = 0.0
    for (p_fixed, p_range), count in specs.items():
        if p_fixed is not None:
            ps = [p_fixed]
        else:
            lo, hi = p_range
            ps = [lo + (hi - lo) * (i + 0.5) / 80 for i in range(80)]
        gain = 0.0
        for p in ps:
            lp = _logit(p)
            gain += sum(w * _expit(lp + beta + sd * z) for z, w in grid) - p
        total += count * gain / len(ps)
    return total / len(model.tasks)


def solve_beta(model: reference_model.ReferenceModel, effect: float, sd: float) -> float:
    """The logit shift whose population effect is `effect` (a proportion), by bisection to 1e-12."""
    lo, hi = -20.0, 20.0
    while hi - lo > 1e-12:
        mid = (lo + hi) / 2
        if population_effect(model, mid, sd) < effect:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def experiment(model: reference_model.ReferenceModel, *, passes: int, beta: float | None, sd: float, n_tasks: int,
               resamples: int, level: float, seed: str) -> finalists.Interval:
    """One simulated TEST of winner against base: per-task means of `passes` attempts, then the paired bootstrap.
    `beta` None is no effect at all (p_W = p_B)."""
    rng = random.Random(seed)
    winner, base = [], []
    for _ in range(n_tasks):
        _, p_b = model.draw_task(rng)
        p_w = p_b if beta is None else _expit(_logit(p_b) + beta + sd * rng.gauss(0.0, 1.0))
        base.append(sum(rng.random() < p_b for _ in range(passes)) / passes)
        winner.append(sum(rng.random() < p_w for _ in range(passes)) / passes)
    return bootstrap(winner, base, resamples=resamples, seed=f"{seed}|bootstrap", level=level)


def _chunk(job: tuple) -> tuple[int, int, int]:
    """Worker: experiments [start, stop) of one (design, effect). Returns (detected above zero, excluding zero,
    experiments)."""
    path, design, passes, effect_pp, beta, sd, n_tasks, resamples, level, seed, start, stop = job
    model = reference_model.load(path)
    above = excluded = 0
    for rep in range(start, stop):
        iv = experiment(model, passes=passes, beta=beta, sd=sd, n_tasks=n_tasks, resamples=resamples, level=level,
                        seed=f"{seed}|{design}|{effect_pp}|{rep}")
        above += iv.low > 0
        excluded += iv.low > 0 or iv.high < 0
    return above, excluded, stop - start


def mde_from_curve(curve: list[tuple[float, float]], target: float) -> float | None:
    """The smallest effect at which power reaches `target`, interpolated linearly between scanned effects; None
    when the largest scanned effect does not reach it."""
    for i, (effect, power) in enumerate(curve):
        if power >= target:
            if i == 0:
                return effect
            e0, p0 = curve[i - 1]
            return e0 + (effect - e0) * (target - p0) / (power - p0)
    return None


def simulate(*, model_path: str | Path = reference_model.PATH, reps: int | None = None,
             resamples: int | None = None, effects_pp: list[float] | None = None, seed: int | str | None = None,
             designs: dict[str, int] | None = None, workers: int = 1, chunk: int = 250) -> dict:
    """The MDE for each design: the power curve over the scanned effects and the MDE at the model's power."""
    model = reference_model.load(model_path)
    cfg = model.mde
    reps = reps or cfg["reps"]
    resamples = resamples or cfg["resamples"]
    seed = cfg["seed"] if seed is None else seed
    designs = designs or dict(cfg["designs"])
    if effects_pp is None:
        lo, hi, step = cfg["effects_pp"]
        effects_pp = [lo + step * i for i in range(int(round((hi - lo) / step)) + 1)]
    sd = float(cfg["effect"]["heterogeneity_sd_logit"])
    betas = {e: None if e == 0 else solve_beta(model, e / 100.0, sd) for e in effects_pp}
    jobs = []
    for design, passes in designs.items():
        for e in effects_pp:
            for start in range(0, reps, chunk):
                jobs.append((str(model_path), design, passes, e, betas[e], sd, cfg["tasks"], resamples, cfg["level"],
                             seed, start, min(reps, start + chunk)))
    started = time.time()
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            outputs = list(pool.map(_chunk, jobs))
    else:
        outputs = [_chunk(job) for job in jobs]
    counts: dict[tuple[str, float], list[int]] = {}
    for job, (above, excluded, n) in zip(jobs, outputs):
        slot = counts.setdefault((job[1], job[3]), [0, 0, 0])
        slot[0] += above
        slot[1] += excluded
        slot[2] += n
    out = {"schema_version": 1, "seed": seed, "reps": reps, "resamples": resamples, "tasks": cfg["tasks"],
           "level": cfg["level"], "power": cfg["power"], "effect_model": cfg["effect"],
           "analysis": "loop.finalists.paired_bootstrap (two-sided percentile interval; detected when above zero)",
           "designs": {}}
    for design, passes in designs.items():
        curve = []
        for e in effects_pp:
            above, excluded, n = counts[(design, e)]
            curve.append({"effect_pp": e, "beta": betas[e], "power": above / n, "excludes_zero": excluded / n,
                          "experiments": n})
        mde = mde_from_curve([(c["effect_pp"], c["power"]) for c in curve], cfg["power"])
        null = next((c for c in curve if c["effect_pp"] == 0), None)
        out["designs"][design] = {
            "passes": passes, "mde_pp": None if mde is None else round(mde, 2),
            "mde_pp_rounded": None if mde is None else int(math.floor(mde + 0.5)),
            "null_excludes_zero": None if null is None else null["excludes_zero"], "curve": curve}
    out["seconds"] = round(time.time() - started, 1)
    out["workers"] = workers
    out["python"] = platform.python_version()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The MDE simulation of 05 XP-40 (full run).")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    parser.add_argument("--reps", type=int)
    parser.add_argument("--out", default=str(REPORT))
    args = parser.parse_args(argv)
    report = simulate(reps=args.reps, workers=args.workers)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for design, d in report["designs"].items():
        print(f"{design} ({d['passes']} passes): MDE {d['mde_pp']} points; null excludes zero {d['null_excludes_zero']}")
    print(f"{report['seconds']} s on {args.workers} workers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
