#!/usr/bin/env python3
"""One line per trial of a Pier job run with decorum_pier, beside the leaderboard reference for its task.

    python3 base_forum/scripts/summarize.py base_forum/jobs/<job> [--reference base_forum/tasks/baseline-10.tsv] [--csv out.csv]

Reads <job>/<trial>/result.json (Pier) and <job>/<trial>/agent/decorum/summary.json (the runtime). Standard
library only, so it runs with any python3. Both trace schemas are read (trace_schema.py); when a job holds schema 2
trials (from M4) the table adds their validity and plan, and the totals count the invalid trials.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

import retry_failed  # same folder: the summary names what retry_failed.py would retry
import trace_schema  # same folder: which schema a trial wrote


def _seconds(timing: dict | None) -> float | None:
    if not timing or not timing.get("started_at") or not timing.get("finished_at"):
        return None
    a = datetime.fromisoformat(timing["started_at"].replace("Z", "+00:00"))
    b = datetime.fromisoformat(timing["finished_at"].replace("Z", "+00:00"))
    return (b - a).total_seconds()


def _reward(result: dict, trial: Path) -> tuple[float | None, str | None]:
    """An explicit regrade supersedes Pier's original reward, which remains preserved."""
    regraded = trial / "regrade" / "reward.json"
    if regraded.exists():
        return float(json.loads(regraded.read_text())["reward"]), "regrade"
    rewards = (result.get("verifier_result") or {}).get("rewards") or {}
    if "reward" in rewards:
        return float(rewards["reward"]), "prime" if result.get("backend") == "prime" else "pier"
    if rewards:
        return float(next(iter(rewards.values()))), "pier"
    return None, None


def earlier_attempts(job: Path) -> tuple[dict[str, int], float]:
    """Per task, how many earlier attempts retry_failed.py moved aside, and what those attempts cost."""
    log = job / ".attempts" / "attempts.jsonl"
    counts: dict[str, int] = {}
    if log.exists():
        for line in log.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("moved_to"):  # a not-started task had no attempt to set aside
                counts[row.get("task", "?")] = counts.get(row.get("task", "?"), 0) + 1
    cost = 0.0
    for s_path in job.glob(".attempts/*/agent/decorum/summary.json"):
        try:
            cost += float(json.loads(s_path.read_text()).get("cost_usd") or 0)
        except (ValueError, TypeError):
            pass
    return counts, cost


def load(job: Path) -> list[dict]:
    rows = []
    earlier, _ = earlier_attempts(job)
    for rfile in sorted(job.glob("*/result.json")):
        trial = rfile.parent
        result = json.loads(rfile.read_text())
        if result.get("coordination_only") or not (trial / "config.json").exists():
            continue
        s_path = trial / "agent" / "decorum" / "summary.json"
        s = json.loads(s_path.read_text()) if s_path.exists() else {}
        trace = trace_schema.load(trial)
        if trace.schema == trace_schema.SCHEMA_2:
            rows.append(row2(trial, result, trace, earlier))
            continue
        # every agent but the one that leads (the authority, or a vote's or a peer review's aggregator)
        workers = [a for a in s.get("agents", []) if a.get("role") not in (None, "authority", "aggregator")]
        exc = result.get("exception_info") or {}
        reward, graded_by = _reward(result, trial)
        rows.append(
            {
                "task": retry_failed.task_of(trial),
                "trial": trial.name,
                "reward": reward,
                "graded_by": graded_by,
                "cost_usd": s.get(
                    "cost_usd", (result.get("agent_result") or {}).get("cost_usd")
                ),
                "agent_minutes": round(
                    (_seconds(result.get("agent_execution")) or 0) / 60, 1
                ),
                "mode": s.get("mode"),
                "rulebook": (s.get("rulebook") or {}).get("name"),
                "end_reason": s.get("end_reason") or ("no summary" if not s else None),
                "workers": len(workers),
                "threads": (s.get("forum") or {}).get("threads"),
                "posts": (s.get("forum") or {}).get("posts"),
                "refusals": (s.get("forum") or {}).get("refusals"),
                "auto_committed": s.get("auto_committed"),
                "exception": None
                if graded_by == "regrade"
                else exc.get("exception_type"),
                "attempts": 1 + earlier.get(retry_failed.task_of(trial), 0),
            }
        )
    return rows


def row2(trial: Path, result: dict, trace: trace_schema.Trace, earlier: dict[str, int]) -> dict:
    """A schema 2 trial's row: the same columns, read from its manager, members, plan and decisions, plus its
    validity (TR-3) and its plan (tasks closed of tasks)."""
    s = trace.summary
    f = trace_schema.fold(trace.events, s)
    exc = result.get("exception_info") or {}
    reward, graded_by = _reward(result, trial)
    tasks = f["plan"]["tasks"]
    return {
        "task": retry_failed.task_of(trial),
        "trial": trial.name,
        "reward": reward,
        "graded_by": graded_by,
        "cost_usd": s.get("cost_usd", (result.get("agent_result") or {}).get("cost_usd")),
        "agent_minutes": round((_seconds(result.get("agent_execution")) or 0) / 60, 1),
        "mode": trace.mode,
        "rulebook": (s.get("rulebook") or (f["started"] or {}).get("rulebook") or {}).get("name"),
        "end_reason": s.get("end_reason") or ("no summary" if not s else None),
        "workers": sum(1 for m in f["members"] if m["spawned"]),
        "threads": len(f["threads"]),
        "posts": len(trace.by_kind.get("post", [])),
        "refusals": sum(1 for d in f["decisions"] if d["effect"] == "refuse"),
        "auto_committed": s.get("auto_committed"),
        "exception": None if graded_by == "regrade" else exc.get("exception_type"),
        "attempts": 1 + earlier.get(retry_failed.task_of(trial), 0),
        "schema": 2,
        "version": (s.get("version") or (f["started"] or {}).get("version") or {}).get("name"),
        "validity": f["validity"]["validity"] or ("running" if not s else None),
        "tasks": f"{sum(1 for t in tasks if t['state'] == 'closed')}/{len(tasks)}",
        "rule_errors": len(f["rule_errors"]),
    }


REFERENCE_COLUMNS = {
    "k3_max_pass_rate": "DeepSWE leaderboard, Kimi K3 (max, mini-swe-agent, 4 runs)",
    "kimi_k2_v1_2025": "Scale's 2025 SWE-bench Pro v1 run, Kimi K2 (SWE-agent, 250 turns)",
}


def reference(path: Path | None) -> tuple[dict[str, dict], str | None]:
    """Rows of a task TSV (comment lines skipped; the first other line is the header) and its reference column."""
    if not path or not path.exists():
        return {}, None
    lines = [
        line
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    head = lines[0].split("\t")
    col = next((c for c in REFERENCE_COLUMNS if c in head), None)
    return {
        r[0]: dict(zip(head, r)) for r in (line.split("\t") for line in lines[1:])
    }, col


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("job", type=Path)
    ap.add_argument("--reference", type=Path)
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args()
    rows = load(a.job)
    if not rows:
        print(f"no trials with result.json under {a.job}", file=sys.stderr)
        return 1
    ref, ref_col = reference(a.reference)
    for r in rows:
        v = ref.get(r["task"], {}).get(ref_col) if ref_col else None
        r["reference"] = float(v) if v not in (None, "") else None
    cols = [
        "task",
        "reward",
        "graded_by",
        "reference",
        "cost_usd",
        "agent_minutes",
        "workers",
        "threads",
        "posts",
        "refusals",
        "end_reason",
        "exception",
    ]
    if any(r["attempts"] > 1 for r in rows):
        cols.append("attempts")
    schema2 = [r for r in rows if r.get("schema") == 2]
    if schema2:  # schema 2 trials (from M4): their plan and whether they count
        cols[cols.index("end_reason"):cols.index("end_reason")] = ["tasks", "validity"]
        for r in rows:
            r.setdefault("tasks", None)
            r.setdefault("validity", None)
    fmt = lambda v: (
        "-" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))
    )
    widths = [max(len(c), *(len(fmt(r[c])) for r in rows)) for c in cols]
    print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    for r in rows:
        print("  ".join(fmt(r[c]).ljust(w) for c, w in zip(cols, widths)))
    graded = [r for r in rows if r["reward"] is not None]
    passed = sum(1 for r in graded if r["reward"] >= 1)
    cost = sum(r["cost_usd"] or 0 for r in rows)
    refs = [r["reference"] for r in rows if r["reference"] is not None]
    print()
    print(
        f"{len(rows)} trials, {len(graded)} graded, {passed} passed ({passed / len(graded):.0%})"
        if graded
        else f"{len(rows)} trials, none graded"
    )
    if refs:
        print(
            f"reference = {REFERENCE_COLUMNS.get(ref_col or '', ref_col)}: mean {sum(refs) / len(refs):.2f} on the same tasks"
        )
    print(
        f"cost ${cost:.2f} total, ${cost / len(rows):.2f} per trial; workers used in {sum(1 for r in rows if r['workers'])} of {len(rows)} trials"
    )
    if schema2:
        invalid = [r for r in schema2 if r["validity"] in ("rule_invalid", "infra_invalid")]
        versions = sorted({r["version"] for r in schema2 if r["version"]})
        print(
            f"{len(schema2)} schema 2 trial(s) of version {', '.join(versions) or '?'}: {len(invalid)} invalid"
            + (" (" + ", ".join(f"{r['task']} {r['validity']}" for r in invalid) + "); an invalid trial does not count, whatever its reward"
               if invalid else "")
        )  # fmt: skip
    earlier, earlier_cost = earlier_attempts(a.job)
    if earlier:
        print(
            f"{len(earlier)} task(s) were retried; their {sum(earlier.values())} earlier attempt(s) cost ${earlier_cost:.2f} more"
            f" and are kept in {a.job / '.attempts'}"
        )
    if (a.job / "config.json").exists():
        todo = retry_failed.retryable(retry_failed.classify(a.job))
        if todo:
            kinds = ", ".join(f"{n} {k}" for k in ("failed", "interrupted", "not started") if (n := sum(r["state"] == k for r in todo)))
            print(
                f"{len(todo)} task(s) have no graded attempt ({kinds}); retry them with:\n"
                f"  python3 {Path(__file__).resolve().parent / 'retry_failed.py'} {a.job}"
            )
    if a.csv:
        with a.csv.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print(f"wrote {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
