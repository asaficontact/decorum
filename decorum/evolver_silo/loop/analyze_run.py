"""`loop/analyze_run.py`: figures and a findings report for an explore run, for presenting how the Evolver did.

    uv run --no-project --with matplotlib python decorum/evolver_silo/loop/analyze_run.py <run folder> [--out DIR]

Reads only the run folder (state.json, spend.json, host/evolve.log, task_classes.json, candidates/<c>/meta.json,
decision.json, version/manifest.json, tasks/<task>/attempt-N/attempt.json and summary.json) and writes to
`<run>/report/analysis/` (or `--out`):

    rounds.csv / rounds.json   one row per round: candidate, parent, outcome, scores, cost, minutes, the change
    fig1_scores.png            child vs parent per round, the base and the best version so far (% of EVOLVE tasks)
    fig2_outcomes.png          what happened in each round (accepted / rejected / void, and why)
    fig3_tasks.png             pass rate of every version on every EVOLVE task (rows sorted by the base's class)
    fig4_cost.png              spend per round (proposer and trials)
    fig5_minutes.png           wall-clock minutes per round
    fig6_activity.png          how often each candidate's new rule acted in its own trials
    analysis.md                the tables, the lineage and the findings, for the slides

A round's scores are per-task pass rates summed over the tasks its full pass scored (the decision's `full` record),
shown as a percentage of those tasks. "Best so far" is the highest such score among accepted versions (the base
when none), which is what the next round can build on. Nothing here changes the run.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

# Reference palette (dataviz skill references/palette.md): categorical order, status steps, inks, sequential ramp.
BLUE, ORANGE, AQUA, VIOLET = "#257de0", "#f47230", "#00b894", "#6a4ce2"
GOOD, WARNING, CRITICAL = "#0aac23", "#fbb315", "#dc3c3d"
INK, INK2, GRID, AXIS, NEUTRAL = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#9c9c9c"
SEQ = ["#84b9f3", "#6aabf1", "#519ced", "#338ced", "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"]  # steps 250-700: visible on white

OUTCOME_STYLE = {  # status colours carry the state; every use also has a text label
    "flagged": (GOOD, "accepted"),
    "rejected": (CRITICAL, "rejected"),
    "void": (NEUTRAL, "void"),
    "in progress": (WARNING, "in progress"),
}


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def kind(outcome: str | None) -> str:
    if not outcome:
        return "in progress"
    return outcome.split(":", 1)[0]


def short_task(task: str) -> str:
    """A task id as a figure shows it: a Silo-Bench instance id (`I-02_s101`) is short already; a fixture's
    SWE-bench-style id is cut to its repository part and six hex characters."""
    m = re.match(r"instance_([^_]+(?:-[^_]+)*)__([^-]+(?:-[a-z]+)*)-([0-9a-f]{6})", task)
    if m:
        return f"{m.group(2)}-{m.group(3)}"
    return task[9:40] if task.startswith("instance_") else task[:40]


def short_reason(outcome: str, summary: str) -> str:
    k, _, why = outcome.partition(":")
    if k == "flagged":
        return "accepted"
    return why.replace("_", " ") or k


class Run:
    def __init__(self, run_dir: Path):
        self.dir = run_dir
        self.state = read_json(run_dir / "state.json") or {}
        self.spend = read_json(run_dir / "spend.json") or {"entries": []}
        self.classes = (read_json(run_dir / "task_classes.json") or {}).get("tasks", {})
        self.metas = {}
        for meta_path in sorted((run_dir / "candidates").glob("c*/meta.json")):
            meta = read_json(meta_path)
            if meta:
                self.metas[meta["id"]] = meta
        self.tasks = sorted({t for c in self.metas for t in self._task_dirs(c)})
        self.events = self._events()

    def _task_dirs(self, cid: str) -> list[str]:
        return [p.name for p in (self.dir / "candidates" / cid / "tasks").glob("*") if p.is_dir()]

    def attempts(self, cid: str) -> list[dict]:
        out = []
        for p in (self.dir / "candidates" / cid / "tasks").glob("*/attempt-*/attempt.json"):
            a = read_json(p)
            if a:
                a["_dir"] = p.parent
                out.append(a)
        return out

    def decision(self, cid: str) -> dict | None:
        return read_json(self.dir / "candidates" / cid / "decision.json")

    def manifest(self, cid: str) -> dict:
        return read_json(self.dir / "candidates" / cid / "version" / "manifest.json") or {}

    def _events(self) -> list[dict]:
        out = []
        log = self.dir / "host" / "evolve.log"
        if log.is_file():
            for line in log.read_text(encoding="utf-8").splitlines():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
        return out

    def minutes(self, cid: str) -> float | None:
        times = [datetime.fromisoformat(e["at"].replace("Z", "+00:00")) for e in self.events
                 if e.get("candidate") == cid and e.get("event") in ("transition", "decision", "round")]
        return (max(times) - min(times)).total_seconds() / 60 if len(times) > 1 else None

    def cost(self, cid: str) -> tuple[float, float]:
        proposer = trials = 0.0
        for e in self.spend.get("entries", []):
            if e.get("candidate") != cid:
                continue
            if e.get("bucket") in ("proposer", "repair"):
                proposer += float(e.get("usd") or 0)
            else:
                trials += float(e.get("usd") or 0)
        return proposer, trials

    def own_rates(self, cid: str, stages: tuple[str, ...]) -> dict[str, float]:
        by = defaultdict(list)
        for a in self.attempts(cid):
            if a.get("stage") in stages and a.get("scored") and not a.get("for_candidate"):
                by[a["task"]].append(1.0 if a.get("pass") else 0.0)
        return {t: sum(v) / len(v) for t, v in by.items()}

    def rule_activity(self, cid: str) -> dict[str, int]:
        """How often the candidate's change acted in its own trials: blocks by each rule its manifest names
        (`rulebook.py:<rule>`), and messages its wiring blocked when the manifest names `wiring.json`; read from
        each trial's `summary.json` `team.blocks`."""
        changes = [c for c in self.manifest(cid).get("changes", []) if isinstance(c, dict)]
        rules = [str(c.get("key", "")).partition(":")[2] for c in changes if c.get("component") == "rule"]
        wiring = any(str(c.get("key", "")).startswith("wiring.json") for c in changes)
        counts: Counter = Counter()
        for a in self.attempts(cid):
            if a.get("stage") not in ("full", "canary", "confirm", "fresh") or a.get("for_candidate"):
                continue
            blocks = ((read_json(a["_dir"] / "summary.json") or {}).get("team") or {}).get("blocks") or {}
            by_rule = blocks.get("by_rule") or {}
            for name in (rules if any(rules) else by_rule):
                if name:
                    counts[f"rule {name} blocks"] += int(by_rule.get(name) or 0)
            if wiring:
                counts["wiring blocks"] += sum(int(n or 0) for n in (blocks.get("by_pair") or {}).values())
        return dict(counts)


def rounds_table(run: Run) -> list[dict]:
    rows = []
    best, best_id = None, "c000"
    base_rates = run.own_rates("c000", ("noise",))
    base_score = 100 * sum(base_rates.values()) / len(base_rates) if base_rates else None
    best = base_score
    for cid, meta in sorted(run.metas.items(), key=lambda kv: int(kv[0][1:])):
        if cid == "c000":
            continue
        d = run.decision(cid) or {}
        full = d.get("full") or {}
        scored = len(full.get("scored") or [])
        child = 100 * float(full.get("total") or 0) / scored if scored else None
        parent = 100 * float(full.get("parent_mean_on_scored") or 0) / scored if scored else None
        outcome = d.get("outcome")
        if kind(outcome) == "flagged" and child is not None and (best is None or child >= best):
            best, best_id = child, cid
        proposer, trials = run.cost(cid)
        man = run.manifest(cid)
        settings = meta.get("explore") or {}
        rows.append({
            "round": meta.get("round"), "candidate": cid, "parent": meta.get("parent"),
            "retest_of": meta.get("retest_of"), "outcome": outcome or f"in progress ({meta.get('stage')})",
            "kind": kind(outcome), "reason": short_reason(outcome or "", d.get("summary", "")) if outcome else "",
            "stage": d.get("stage") or meta.get("stage"), "scored_tasks": scored,
            "child_pct": child, "parent_pct": parent, "base_pct": base_score, "best_pct": best, "best_id": best_id,
            "attempts": settings.get("full_attempts", 1), "canary": settings.get("canary"),
            "proposer_usd": round(proposer, 2), "trials_usd": round(trials, 2),
            "minutes": round(run.minutes(cid) or 0, 1), "change": man.get("summary", ""),
            "rule_keys": ", ".join(c["key"] for c in man.get("changes", []) if c.get("component") == "rule"),
            "drift": ((meta.get("sentinel") or {}).get("trigger")),
        })
    return rows


def _axes(ax, title: str, ylabel: str | None = None):
    ax.set_title(title, loc="left", fontsize=12, color=INK, pad=10)
    if ylabel:
        ax.set_ylabel(ylabel, color=INK2)
    ax.tick_params(colors=INK2, length=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def fig_scores(rows, base, out: Path, plt):
    fig, ax = plt.subplots(figsize=(10, 4.8), dpi=160)
    _axes(ax, "Child vs parent per round, on the EVOLVE tasks", "pass rate (% of scored tasks)")
    xs = [r["round"] for r in rows]
    if base is not None:
        ax.axhline(base, color=NEUTRAL, linestyle="--", linewidth=1.5, zorder=1)
        ax.text(max(xs or [1]) + 0.35, base, "base", va="center", color=INK2, fontsize=9)
    best = [r["best_pct"] for r in rows]
    ax.step(xs, best, where="post", color=BLUE, linewidth=2, label="best version so far", zorder=2)
    for r in rows:
        if r["parent_pct"] is not None:
            ax.plot([r["round"]] * 2, [r["parent_pct"], r["child_pct"]], color=AXIS, linewidth=1, zorder=2)
            ax.scatter([r["round"]], [r["parent_pct"]], s=40, facecolor="white", edgecolor=INK2, linewidth=1.5,
                       zorder=3, label="_parent")
        colour = OUTCOME_STYLE.get(r["kind"], (NEUTRAL, r["kind"]))[0]
        y = r["child_pct"] if r["child_pct"] is not None else (base if base is not None else 0)
        marker = "o" if r["child_pct"] is not None else "x"
        ax.scatter([r["round"]], [y], s=70, color=colour, marker=marker, linewidth=1.5, zorder=4,
                   **({"edgecolor": "white"} if marker == "o" else {}))
    handles = [plt.Line2D([], [], color=BLUE, linewidth=2, label="best version so far"),
               plt.Line2D([], [], color=NEUTRAL, linestyle="--", label="base"),
               plt.Line2D([], [], marker="o", color="white", markerfacecolor="white", markeredgecolor=INK2,
                          markersize=7, label="parent (same tasks)")]
    for k in ("flagged", "rejected", "void"):
        c, label = OUTCOME_STYLE[k]
        handles.append(plt.Line2D([], [], marker="o" if k != "void" else "x", color=c if k == "void" else "white",
                                  markerfacecolor=c, markeredgecolor="white" if k != "void" else c, markersize=8,
                                  linestyle="none", label=f"child: {label}" + (" (not measured)" if k == "void" else "")))
    ax.legend(handles=handles, frameon=False, fontsize=8.5, loc="lower left", ncol=3)
    ax.set_xticks(xs)
    ax.set_xlabel("round", color=INK2)
    lo = min([v for v in [base] + [r["child_pct"] for r in rows] + [r["parent_pct"] for r in rows] if v is not None]
             or [0])
    ax.set_ylim(max(0, lo - 10), 102)
    fig.tight_layout()
    fig.savefig(out / "fig1_scores.png")
    plt.close(fig)


def fig_outcomes(rows, out: Path, plt):
    fig, ax = plt.subplots(figsize=(10, 0.55 * max(len(rows), 3) + 1.2), dpi=160)
    _axes(ax, "What happened in each round")
    ax.grid(False)
    for i, r in enumerate(rows):
        colour, label = OUTCOME_STYLE.get(r["kind"], (NEUTRAL, r["kind"]))
        y = len(rows) - i
        ax.barh(y, 1, color=colour, height=0.7)
        ax.text(0.03, y, label, va="center", color="#0b0b0b" if r["kind"] == "in progress" else "white",
                fontsize=9, fontweight="bold")
        note = r["reason"] if r["kind"] != "flagged" else f"{r['child_pct']:.0f}% vs parent {r['parent_pct']:.0f}%"
        extra = f" (re-test of {r['retest_of']})" if r.get("retest_of") else ""
        ax.text(1.05, y, f"{note}{extra}  ·  {r['rule_keys'] or r['change'][:60]}", va="center", color=INK, fontsize=9)
    ax.set_yticks([len(rows) - i for i in range(len(rows))])
    ax.set_yticklabels([f"round {r['round']} ({r['candidate']})" for r in rows], color=INK2)
    ax.set_xlim(0, 6)
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    fig.tight_layout()
    fig.savefig(out / "fig2_outcomes.png")
    plt.close(fig)


def fig_tasks(run: Run, rows, out: Path, plt):
    import numpy as np
    from matplotlib.colors import ListedColormap
    versions = ["c000"] + [r["candidate"] for r in rows if r["child_pct"] is not None]
    order = {"never": 0, "flaky": 1, "unknown": 2, "always": 3}
    tasks = sorted(run.tasks, key=lambda t: (order.get((run.classes.get(t) or {}).get("class"), 2), short_task(t)))
    data = np.full((len(tasks), len(versions)), np.nan)
    for j, cid in enumerate(versions):
        rates = run.own_rates(cid, ("noise",) if cid == "c000" else ("full",))
        for i, t in enumerate(tasks):
            if t in rates:
                data[i, j] = rates[t]
    fig, ax = plt.subplots(figsize=(max(7.5, 4.0 + 0.6 * len(versions)), 0.34 * len(tasks) + 1.8), dpi=160,
                           layout="constrained")
    cmap = ListedColormap(SEQ)
    cmap.set_bad("#f3f3f3")
    im = ax.imshow(data, cmap=cmap, vmin=0, vmax=1, aspect="auto")
    ax.set_title("Pass rate per EVOLVE task and version (grey: not run)", loc="left", fontsize=11, color=INK, pad=10)
    ax.set_xticks(range(len(versions)))
    ax.set_xticklabels(["base"] + versions[1:], color=INK2, fontsize=8, rotation=45, ha="right")
    ax.set_yticks(range(len(tasks)))
    ax.set_yticklabels([f"{short_task(t)} ({(run.classes.get(t) or {}).get('class', '?')})" for t in tasks],
                       color=INK2, fontsize=7.5)
    for side in ax.spines.values():
        side.set_visible(False)
    ax.tick_params(length=0)
    ax.set_xticks(np.arange(-.5, len(versions)), minor=True)
    ax.set_yticks(np.arange(-.5, len(tasks)), minor=True)
    ax.grid(which="minor", color="white", linewidth=2)
    for i in range(len(tasks)):  # the value in each cell, so 0 and 1 never rely on colour alone
        for j in range(len(versions)):
            v = data[i, j]
            if not np.isnan(v):
                ax.text(j, i, f"{v:.0%}" if 0 < v < 1 else ("pass" if v == 1 else "fail"), ha="center", va="center",
                        fontsize=6.5, color="white" if v >= 0.5 else INK)
    bar = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02)
    bar.set_label("pass rate", color=INK2)
    bar.outline.set_visible(False)
    fig.savefig(out / "fig3_tasks.png")
    plt.close(fig)


def fig_cost(rows, out: Path, plt):
    fig, ax = plt.subplots(figsize=(10, 3.8), dpi=160)
    _axes(ax, "Spend per round (ledger; trials without a reported cost are charged an estimate)", "USD")
    xs = [r["round"] for r in rows]
    p = [r["proposer_usd"] for r in rows]
    t = [r["trials_usd"] for r in rows]
    ax.bar(xs, p, color=BLUE, width=0.6, label="proposer (gpt-6.2-sol)", edgecolor="white", linewidth=2)
    ax.bar(xs, t, bottom=p, color=ORANGE, width=0.6, label="trials (Luna)", edgecolor="white", linewidth=2)
    ax.set_xticks(xs)
    ax.set_xlabel("round", color=INK2)
    ax.legend(frameon=False, fontsize=9, loc="upper left")
    fig.tight_layout()
    fig.savefig(out / "fig4_cost.png")
    plt.close(fig)


def fig_minutes(rows, out: Path, plt):
    fig, ax = plt.subplots(figsize=(10, 3.4), dpi=160)
    _axes(ax, "Wall-clock minutes per round", "minutes")
    xs = [r["round"] for r in rows]
    ax.bar(xs, [r["minutes"] for r in rows], color=AQUA, width=0.6, edgecolor="white", linewidth=2)
    ax.set_xticks(xs)
    ax.set_xlabel("round", color=INK2)
    fig.tight_layout()
    fig.savefig(out / "fig5_minutes.png")
    plt.close(fig)


def fig_activity(run: Run, rows, out: Path, plt):
    labels, values = [], []
    for r in rows:
        acts = run.rule_activity(r["candidate"])
        labels.append(f"r{r['round']} {r['candidate']}")
        values.append(sum(acts.values()))
    fig, ax = plt.subplots(figsize=(10, 3.4), dpi=160)
    _axes(ax, "How often each candidate's new rule acted in its own trials (refuse / notify / ...)", "decisions")
    ax.bar(range(len(labels)), values, color=VIOLET, width=0.6, edgecolor="white", linewidth=2)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, color=INK2, fontsize=8, rotation=30, ha="right")
    fig.tight_layout()
    fig.savefig(out / "fig6_activity.png")
    plt.close(fig)


def findings(run: Run, rows) -> list[str]:
    out = []
    kinds = Counter(r["kind"] for r in rows)
    out.append(f"{len(rows)} rounds: {kinds.get('flagged', 0)} accepted, {kinds.get('rejected', 0)} rejected, "
               f"{kinds.get('void', 0)} void" + (f", {kinds.get('in progress')} in progress" if kinds.get("in progress") else "") + ".")
    if rows and rows[0]["base_pct"] is not None:
        last = rows[-1]
        out.append(f"Base {rows[0]['base_pct']:.0f}% of EVOLVE tasks; best version so far {last['best_id']} at "
                   f"{last['best_pct']:.0f}%.")
    keys = Counter(r["rule_keys"] for r in rows if r["rule_keys"])
    for key, n in keys.most_common(3):
        if n > 1:
            out.append(f"The proposer returned to `{key}` in {n} rounds.")
    reasons = Counter(r["reason"] for r in rows if r["kind"] in ("void", "rejected"))
    for reason, n in reasons.most_common(4):
        out.append(f"{n} round(s) ended `{reason}`.")
    drift = [r for r in rows if r.get("drift")]
    if drift:
        out.append(f"Sentinels saw drift in rounds {', '.join(str(r['round']) for r in drift)} (monitoring only).")
    spent = sum(float(e.get("usd") or 0) for e in run.spend.get("entries", []))
    out.append(f"Ledger spend ${spent:.2f} (an upper bound: trials without a reported cost are charged an estimate).")
    return out


def write_md(run: Run, rows, out: Path):
    L = [f"# Evolver run {run.dir.name}", "", "## Findings", ""] + [f"- {f}" for f in findings(run, rows)]
    L += ["", "## Rounds", "", "| round | candidate | parent | outcome | child | parent | best so far | attempts | "
          "cost | minutes | change |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    pct = lambda v: "-" if v is None else f"{v:.0f}%"  # noqa: E731
    for r in rows:
        L.append(f"| {r['round']} | {r['candidate']}{' (re-test of ' + r['retest_of'] + ')' if r.get('retest_of') else ''}"
                 f" | {r['parent']} | {r['outcome']} | {pct(r['child_pct'])} | {pct(r['parent_pct'])} | "
                 f"{r['best_id']} {pct(r['best_pct'])} | {r['attempts']} | ${r['proposer_usd'] + r['trials_usd']:.2f} | "
                 f"{r['minutes']} | {r['change'][:90]} |")
    L += ["", "## Lineage", ""]
    children = defaultdict(list)
    for r in rows:
        children[r["parent"]].append(r)

    def walk(cid: str, depth: int):
        for r in children.get(cid, []):
            L.append(f"{'  ' * depth}- {r['candidate']} (round {r['round']}, {r['outcome']}): {r['rule_keys'] or r['change'][:70]}")
            walk(r["candidate"], depth + 1)
    L.append("- c000 (base)")
    walk("c000", 1)
    L += ["", "## Figures", ""] + [f"![{p.stem}]({p.name})" for p in sorted(out.glob("fig*.png"))]
    (out / "analysis.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    run = Run(Path(args.run).resolve())
    out = Path(args.out) if args.out else run.dir / "report" / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    rows = rounds_table(run)
    (out / "rounds.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    if rows:
        with open(out / "rounds.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "sans-serif", "font.size": 9, "axes.edgecolor": AXIS})
    base = rows[0]["base_pct"] if rows else None
    if rows:
        fig_scores(rows, base, out, plt)
        fig_outcomes(rows, out, plt)
        fig_tasks(run, rows, out, plt)
        fig_cost(rows, out, plt)
        fig_minutes(rows, out, plt)
        fig_activity(run, rows, out, plt)
    write_md(run, rows, out)
    print(f"analysis: {out / 'analysis.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
