#!/usr/bin/env python3
"""Calibration from finished calls (06 WE6.5): the measured trial cost and duration of `results.json` files.

    python3 decorum/evolver_prompt/loop/calibrate.py <results.json or folder>... [--config decorum/evolver_prompt/loop/config.yaml]

Every `results.json` named, or found under a named folder, is read (`contracts/cli.md` 5.3). Each trial entry is
one trial as recorded (its cost summed over its infra re-runs, cli.md 5.4). Faux calls (`backend: faux`) are left
out, since their cost is scripted; unlocked calls (the E6 integration trials, EA-39) are counted, as they are the
first real trials there are. It prints the number of trials, and the mean, median, 90th percentile and largest
trial cost (`cost_usd`, the trials that report one) and duration (`duration_sec`), overall and per outcome, next to
the configuration's `eval.fallback_trial_cost_usd` and `eval.trial_margin_sec`, so those two can be calibrated
from the first real trials (EA-16, EA-21). It changes nothing.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

EVOLVER = Path(__file__).resolve().parents[1]  # paths.OWN


def results_files(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    for p in paths:
        found += sorted(p.rglob("results.json")) if p.is_dir() else [p]
    return list(dict.fromkeys(found))


def stats(values: list[float]) -> dict | None:
    if not values:
        return None
    ordered = sorted(values)
    return {"n": len(ordered), "mean": statistics.fmean(ordered), "median": statistics.median(ordered),
            "p90": ordered[min(len(ordered) - 1, math.ceil(0.9 * len(ordered)) - 1)], "max": ordered[-1]}


def measure(paths: list[Path]) -> dict:
    """Trial cost and duration statistics of the results files under `paths` (faux calls left out)."""
    files, skipped, trials = [], [], []
    for f in results_files(paths):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            skipped.append(f"{f}: {e}")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("attempts"), list):
            skipped.append(f"{f}: not a results.json")
            continue
        if data.get("backend") == "faux":
            skipped.append(f"{f}: faux (scripted cost)")
            continue
        files.append(str(f))
        trials += [t for a in data["attempts"] for t in a.get("trials", []) if isinstance(t, dict)]

    def numbers(key: str, outcome: str | None = None) -> list[float]:
        return [float(t[key]) for t in trials if isinstance(t.get(key), (int, float)) and not isinstance(t[key], bool)
                and (outcome is None or t.get("outcome") == outcome)]

    outcomes = sorted({t.get("outcome") for t in trials if isinstance(t.get("outcome"), str)})
    return {"files": files, "skipped": skipped, "trials": len(trials),
            "cost_usd": stats(numbers("cost_usd")), "duration_sec": stats(numbers("duration_sec")),
            "by_outcome": {o: {"trials": sum(t.get("outcome") == o for t in trials),
                               "cost_usd": stats(numbers("cost_usd", o)),
                               "duration_sec": stats(numbers("duration_sec", o))} for o in outcomes}}


def configured(config: Path) -> dict:
    try:
        import yaml
        ev = (yaml.safe_load(config.read_text(encoding="utf-8")) or {}).get("eval") or {}
    except Exception as e:  # noqa: BLE001 - the report still prints without the configuration
        return {"error": str(e)}
    return {k: ev.get(k) for k in ("fallback_trial_cost_usd", "trial_margin_sec")}


def _line(name: str, s: dict | None, unit: str) -> str:
    if s is None:
        return f"  {name}: none recorded"
    fmt = (lambda x: f"${x:.4f}") if unit == "usd" else (lambda x: f"{x:.0f} s")
    return (f"  {name}: n {s['n']}, mean {fmt(s['mean'])}, median {fmt(s['median'])}, p90 {fmt(s['p90'])}, "
            f"max {fmt(s['max'])}")


def report(m: dict, conf: dict) -> str:
    lines = [f"results files: {len(m['files'])} read, {len(m['skipped'])} left out; trials: {m['trials']}",
             _line("trial cost", m["cost_usd"], "usd"), _line("trial duration", m["duration_sec"], "sec")]
    for outcome, o in m["by_outcome"].items():
        lines += [f"  {outcome} ({o['trials']}):", "  " + _line("cost", o["cost_usd"], "usd"),
                  "  " + _line("duration", o["duration_sec"], "sec")]
    lines += [f"configured: eval.fallback_trial_cost_usd {conf.get('fallback_trial_cost_usd')}, "
              f"eval.trial_margin_sec {conf.get('trial_margin_sec')}"]
    lines += [f"left out: {s}" for s in m["skipped"]]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="+", type=Path, help="results.json files, or folders searched for them")
    ap.add_argument("--config", type=Path, default=EVOLVER / "loop" / "config.yaml")
    ap.add_argument("--json", action="store_true", help="print the measurements as JSON")
    args = ap.parse_args(argv)
    m = measure(args.paths)
    if args.json:
        print(json.dumps({**m, "configured": configured(args.config)}, indent=2))
    else:
        print(report(m, configured(args.config)))
    return 0 if m["trials"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
