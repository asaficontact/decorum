"""Static figures (PNG + SVG) of the final TEST comparison into results/final_results/ (five conditions).

Adapted from phase 1's dataset_selection/scripts/make_figures.py (same charts, same styling); reads
results/final_results/final_results.json (scripts/analyze_final.py). Colors: validated categorical slots 1-5 in fixed
order (blue, orange, aqua, yellow, magenta); every mark is also named on its axis, so identity is never color alone.
"""
import json
import pathlib
import shutil

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

OUT = pathlib.Path("/Users/tawab/Projects/decorum/results/final_results")
D = json.loads((OUT / "final_results.json").read_text())
S = D["summary"]
ORDER = [k for k in ("forum", "vote", "peer-review", "rules-evolved", "prompt-base") if k in S]
COL = {"forum": "#257de0", "vote": "#f47230", "peer-review": "#00b894", "rules-evolved": "#f2a600", "prompt-base": "#ee7fac"}
PR = D["paired"]
INK, MUTED, GRID = "#1b1e24", "#5d6472", "#e6e9ee"
SUB = "TEST: 30 SWE-bench Pro tasks (15 HARD-51, 15 medium)\nGPT-6 Luna, low reasoning · 4 passes per condition (2 on Dec 2, 2 on Dec 9) · Prime Intellect"

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": MUTED,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False})


def finish(fig, ax, title, name, note=None):
    fig.suptitle(title, x=0.01, ha="left", fontsize=14, fontweight="bold", color=INK)
    ax.set_title(SUB, loc="left", fontsize=9.5, color=MUTED, pad=10)
    if note:
        fig.text(0.01, 0.01, note, fontsize=8.5, color=MUTED, ha="left", va="bottom", wrap=True)
    # bottom margin in inches: room for every line of the note
    bottom = (0.12 + 0.17 * (note.count("\n") + 1)) / fig.get_figheight() if note else 0
    fig.tight_layout(rect=(0, bottom, 1, 1 - 0.45 / fig.get_figheight()))
    fig.subplots_adjust(top=1 - 1.0 / fig.get_figheight())  # suptitle + the two-line subtitle, without a blank band
    for ext in ("png", "svg"):
        fig.savefig(OUT / f"{name}.{ext}", dpi=200 if ext == "png" else None, facecolor="white")
    plt.close(fig)


labels = [S[k]["label"] for k in ORDER]

# 01 solve rate, pooled with 95% CI, passes as hollow dots
fig, ax = plt.subplots(figsize=(9.5, 4.9))
for i, k in enumerate(ORDER):
    s, y = S[k], len(ORDER) - 1 - i
    ax.plot([s["boot_lo"] * 100, s["boot_hi"] * 100], [y, y], color=COL[k], lw=4, solid_capstyle="round", zorder=2)
    # passes 1-2 hollow circles above the bar, passes 3-4 hollow diamonds below; equal passes in a block sit side by side
    groups = {}
    for ps, p in s["per_pass"].items():
        groups.setdefault((int(ps) <= 2, p["rate"]), []).append(ps)
    for (blk, rate), members in groups.items():
        for j, _ in enumerate(members):
            ax.scatter(rate * 100 + 1.3 * (j - (len(members) - 1) / 2), y + (0.17 if blk else -0.17), s=34, marker="o" if blk else "D",
                       facecolor="white", edgecolor=COL[k], linewidth=1.6, zorder=3)
    ax.scatter(s["rate"] * 100, y, s=140, color=COL[k], edgecolor="white", linewidth=2, zorder=4)
    right = max([s["boot_hi"]] + [p["rate"] for p in s["per_pass"].values()]) * 100
    ax.text(right + 2, y, f"{s['rate']*100:.0f}%  ({s['solved']}/{s['valid']} trials)", va="center", color=INK, fontsize=10.5)
ax.set_yticks(range(len(ORDER)), labels[::-1]); ax.set_xlim(0, 100); ax.set_xlabel("Solve rate (%)")
ax.xaxis.grid(True, color=GRID); ax.set_axisbelow(True)
finish(fig, ax, "Solve rate by condition", "01-solve-rate-with-ci",
       "Big dot: all 4 passes pooled (mean pass@1). Bar: 95% interval, bootstrap over tasks. Hollow: single passes (circles: 1-2, diamonds: 3-4).\n"
       f"Evolved rules vs forum / vote / peer review / lead+subagents, per-task paired sign-flip test: p = {PR['rules-evolved|forum']['signflip_p']:.3f} / "
       f"{PR['rules-evolved|vote']['signflip_p']:.3f} / {PR['rules-evolved|peer-review']['signflip_p']:.3f} / {PR['rules-evolved|prompt-base']['signflip_p']:.3f}.")

# 02 pooled vs pass@2 (estimated from 4 passes) vs pass@4
fig, ax = plt.subplots(figsize=(11, 4.6))
w = 0.27
for i, k in enumerate(ORDER):
    s = S[k]
    p2, p4 = s["pass_at_2"], s["pass_at_4"]
    for j, (val, alpha) in enumerate(((s["rate"], 0.4), (p2["rate"], 0.7), (p4["rate"], 1.0))):
        x = i + (j - 1) * w
        ax.bar(x, val * 100, w - 0.03, color=COL[k], alpha=alpha)
        top = val * 100
        if j == 1:  # whisker: range of pass@2 over the 6 pass pairs
            ax.plot([x, x], [p2["pairs_min"] * 100, p2["pairs_max"] * 100], color=INK, lw=1.2)
            top = max(top, p2["pairs_max"] * 100)
        ax.text(x, top + 1.5, f"{val*100:.0f}", ha="center", color=INK, fontsize=9)
ax.set_xticks(range(len(ORDER)), [l.replace(" (", "\n(") for l in labels], fontsize=9.5); ax.set_ylim(0, 112); ax.set_yticks(range(0, 101, 20)); ax.set_ylabel("%")
ax.yaxis.grid(True, color=GRID); ax.set_axisbelow(True)
from matplotlib.patches import Patch  # noqa: E402
ax.legend(handles=[Patch(color=MUTED, alpha=a, label=t) for a, t in ((0.4, "pooled (pass@1)"), (0.7, "pass@2, estimated"), (1.0, "pass@4"))],
          frameon=False, loc="upper center", fontsize=8.5, ncol=3, bbox_to_anchor=(0.5, 1.03))
finish(fig, ax, "Pooled solve rate vs pass@2 vs pass@4", "02-pooled-vs-pass-at-2",
       "Light: pooled over the 4 passes (expected single-run accuracy). Middle: pass@2, unbiased estimate from 4 passes (mean over the 6 pass pairs);\n"
       "whisker: lowest and highest of the 6 pairs. Dark: pass@4, a task counts as solved if any of its 4 passes solved it (reach).")


def hbars(field, fmt, title, name, note, tick=None, xlabel=None, tick_label="tick", split=False):
    fig, ax = plt.subplots(figsize=(9, 4.0))
    vals = [S[k][field] or 0 for k in ORDER]
    ys = list(range(len(ORDER)))[::-1]
    ax.barh(ys, vals, color=[COL[k] for k in ORDER], height=0.55)
    top = max(vals + ([S[k][tick] or 0 for k in ORDER] if tick else [0]))
    for y, k, v in zip(ys, ORDER, vals):
        if tick:
            ax.plot([S[k][tick]] * 2, [y - 0.32, y + 0.32], color=INK, lw=2)
        if tick and split:  # value at the bar end, the tick's value next to the tick
            ax.text(v + top * 0.012, y, fmt(v), va="center", color=INK, fontsize=10)
            ax.text(S[k][tick] + top * 0.015, y, f"{tick_label} {fmt(S[k][tick])}", va="center", color=MUTED, fontsize=9.5)
        else:
            ax.text(max(v, S[k][tick] if tick else 0) + top * 0.02, y, fmt(v) + (f"  ({tick_label} {fmt(S[k][tick])})" if tick else ""), va="center", color=INK, fontsize=10.5)
    ax.set_yticks(ys, labels); ax.set_xlim(0, top * 1.45)
    if xlabel:
        ax.set_xlabel(xlabel)
    ax.xaxis.grid(True, color=GRID); ax.set_axisbelow(True)
    finish(fig, ax, title, name, note)


hbars("cost_per_trial", lambda v: f"\\${v:.3f}", "Model cost per trial", "03-cost-per-trial", "GPT-6 Luna spend, mean per graded trial.", xlabel="USD per trial")
hbars("cost_per_solve", lambda v: f"\\${v:.3f}", "Model cost per solved trial", "04-cost-per-solve", "Bar: spend of graded trials / solved trials. Tick: also counting the discarded infra-failed attempts.", tick="cost_per_solve_incl_failed", xlabel="USD per solved trial", tick_label="with failed attempts")
hbars("dur_median_min", lambda v: f"{v:.1f} min", "Agent time per trial", "05-agent-time",
      "Bar and its label: median minutes per trial. Tick and its label: 90th percentile. Limit per trial: 48 minutes.", tick="dur_p90_min", xlabel="minutes", tick_label="p90",
      split=True)
hbars("agents_mean", lambda v: f"{v:.1f}", "Agents per trial", "06-agents-per-trial",
      "Mean number of agents each system ran per trial, as listed in each trial's summary.\nEvolved rules: "
      f"{S['rules-evolved']['agents_started_mean']:.2f} if only started agents count (some trials list member slots that never started).", xlabel="agents")

# 07 hard vs medium, pooled and pass@2 side by side
for metric, name, title in (("pooled", "07-hard-vs-medium-pooled", "Solve rate by task class (pooled over 4 passes)"),
                            ("p2", "08-hard-vs-medium-pass-at-2", "Solve rate by task class (pass@2 estimated; tick: pass@4)")):
    fig, ax = plt.subplots(figsize=(10, 4.2))
    w = 0.16
    for gi, c in enumerate(("hard", "medium")):
        for i, k in enumerate(ORDER):
            r = (S[k]["by_class"] if metric == "pooled" else S[k]["pass_at_2"]["by_class"]).get(c)
            if not r:
                continue
            x = gi + (i - (len(ORDER) - 1) / 2) * w
            ax.bar(x, r["rate"] * 100, w - 0.03, color=COL[k], label=S[k]["label"] if gi == 0 else None)
            if metric == "pooled":
                ax.text(x, r["rate"] * 100 + 1.5, f"{r['rate']*100:.0f}%", ha="center", color=INK, fontsize=8)
            else:  # pass@2 inside the bar top, pass@4 above its tick
                r4 = S[k]["pass_at_4"]["by_class"][c]["rate"] * 100
                ax.plot([x - (w - 0.03) / 2, x + (w - 0.03) / 2], [r4, r4], color=INK, lw=2)
                ax.text(x, r["rate"] * 100 - (5.5 if r4 - r["rate"] * 100 < 3 else 2.5), f"{r['rate']*100:.0f}%", ha="center", va="top", color="white", fontsize=8, fontweight="bold")
                ax.text(x, r4 + 1.5, f"{r4:.0f}", ha="center", color=INK, fontsize=8)
    ax.set_xticks([0, 1], ["HARD-51 tasks (15)", "Medium tasks (15)"]); ax.set_ylim(0, 118); ax.set_ylabel("%")
    ax.yaxis.grid(True, color=GRID); ax.set_axisbelow(True)
    ax.legend(frameon=False, loc="upper left", fontsize=8.5, ncol=3)
    finish(fig, ax, title, name, "HARD-51: failed by at least 2 of 5 frontier model families in Scale's SWE-bench Pro V2 release."
           + (" Pooled: solved trials / valid trials over the 4 passes." if metric == "pooled" else
              "\nBar (label inside): pass@2, unbiased estimate from 4 passes. Black tick and the number above it: pass@4 (solved in any of the 4 passes)."))

# 09 task matrix: one small square per pass for the five conditions, then the two reference columns
T = D["tasks"]
cols = ORDER + ["forum_medium", "forum_maxhigh"]
colnames = ["Forum\nbase-1", "Majority\nvote", "Peer\nreview", "Evolved\nrules", "Lead +\nsubagents"] + ["Forum\n(medium)", "Forum\n(max/high)"]
SOLVED, FAILED, MISSING, PART = "#1f7a3a", "#d6d9df", "#f1f2f5", "#8fbf98"
fig, ax = plt.subplots(figsize=(12, 0.33 * len(T) + 1.9))
for r_i, r in enumerate(T):
    y = len(T) - 1 - r_i
    for c_i, c in enumerate(cols):
        if c in ORDER:
            ps = r.get(c + "_passes") or []
            for q, v in enumerate(ps):
                fc = MISSING if v is None else (SOLVED if v == 1 else FAILED)
                ax.add_patch(plt.Rectangle((c_i + 0.05 + q * 0.158 + (0.03 if q >= 2 else 0), y + 0.14), 0.145, 0.72, color=fc, ec="#b9bec7" if v is None else fc, lw=0.5))
            v = r.get(c)
            ax.text(c_i + 0.74, y + 0.5, f"{v[0]}/{v[1]}" if v and v[1] else "–", ha="left", va="center", fontsize=7.5, color=INK)
            continue
        v = r.get(c)
        if not v or not v[1]:
            fc, txt = MISSING, "–"
        else:
            rate = v[0] / v[1]
            fc = SOLVED if rate == 1 else (FAILED if rate == 0 else PART)
            txt = f"{v[0]}/{v[1]}"
        ax.add_patch(plt.Rectangle((c_i + 0.05, y + 0.08), 0.9, 0.84, color=fc))
        ax.text(c_i + 0.5, y + 0.5, txt, ha="center", va="center", fontsize=8, color="white" if fc == SOLVED else INK)
    ax.text(-0.1, y + 0.5, ("★ " if r["cls"] == "hard" else "   ") + r["instance_id"].replace("instance_", "")[:44],
            ha="right", va="center", fontsize=7.5, color=INK, family="DejaVu Sans Mono")
for c_i in range(1, len(cols)):
    ax.axvline(c_i, color=GRID, lw=0.8)
ax.set_xlim(-0.05, len(cols)); ax.set_ylim(0, len(T)); ax.set_yticks([])
ax.set_xticks([i + 0.5 for i in range(len(cols))], colnames, rotation=0, fontsize=8.5)
ax.xaxis.tick_top(); ax.spines[:].set_visible(False); ax.tick_params(length=0)
fig.subplots_adjust(left=0.33, right=0.99, top=0.91, bottom=0.05)
fig.suptitle("Task by task: solves out of valid trials", x=0.01, ha="left", fontsize=14, fontweight="bold", color=INK)
fig.text(0.01, 0.008, "★ = HARD-51 task. First five columns: low reasoning, one square per pass (passes 1-2 | 3-4, left to right; dark green = solved, grey = failed,\n"
         "outlined = no valid trial), then solves / valid passes. References: forum at medium (1 pass) and max/high (2-pass screen the split was chosen from).",
         fontsize=8, color=MUTED)
for ext in ("png", "svg"):
    fig.savefig(OUT / f"09-task-matrix.{ext}", dpi=200 if ext == "png" else None, facecolor="white")
plt.close(fig)

# 10 paired differences: evolved rules and lead+subagents against every other condition (primary per-task test)
fp = lambda v: "< 0.001" if v < 0.001 else f"{v:.3f}"
rows = [p for p in PR.values() if p["a"] in ("rules-evolved", "prompt-base")]
fig, ax = plt.subplots(figsize=(12, 0.55 * len(rows) + 2.3))
for i, p in enumerate(rows):
    y = len(rows) - 1 - i
    ax.plot([p["diff_lo"] * 100, p["diff_hi"] * 100], [y, y], color=COL[p["a"]], lw=4, solid_capstyle="round")
    ax.scatter(p["diff"] * 100, y, s=110, color=COL[p["a"]], edgecolor="white", linewidth=2, zorder=3)
    holm = f" (Holm {fp(p['holm_p_planned3'])})" if "holm_p_planned3" in p else ""
    ax.text(max(p["diff_hi"] * 100, 0) + 1.5, y, f"{p['diff']*100:+.1f} pts · tasks {p['tasks_a_better']} vs {p['tasks_b_better']} · "
            f"p {fp(p['signflip_p'])}{holm} · McNemar {fp(p['mcnemar_exact_p'])}", va="center", color=INK, fontsize=8.5)
ax.axvline(0, color=MUTED, lw=1)
ax.set_yticks(range(len(rows)), [f"{S[p['a']]['label']}  vs  {S[p['b']]['label']}" for p in rows][::-1], fontsize=9)
ax.set_xlim(-25, 110); ax.set_xticks(range(-20, 61, 20)); ax.set_xlabel("Difference in solve rate, A − B (percentage points)")
ax.xaxis.grid(True, color=GRID); ax.set_axisbelow(True)
finish(fig, ax, "Paired differences (same task, 4 passes each)", "10-paired-differences",
       "Dot: mean over the 30 tasks of A's pass mean minus B's pass mean. Bar: 95% interval, bootstrap over tasks. Tasks x vs y: tasks where A had the higher pass mean vs tasks where B did.\n"
       "p: exact sign-flip test on the 30 task differences (primary); Holm over the 3 planned comparisons with the baselines; other p values are uncorrected.\n"
       "McNemar: 120 matched (task, pass) pairs, secondary. It treats a task's 4 passes as independent, which they are not, so it overstates significance.")

for f in ("final_results.json", "final_results.md", "final_trials.csv", "final_trials_all.csv"):
    assert (OUT / f).exists(), f
print("\n".join(sorted(p.name for p in OUT.iterdir())))
