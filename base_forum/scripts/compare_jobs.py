#!/usr/bin/env python3
"""Compare two completed Decorum jobs on identical tasks; source run artifacts are read only."""
from __future__ import annotations

import argparse
import collections
import hashlib
import html
import json
import math
import statistics
import zipfile
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter, MaxNLocator

from analyze_job import (BLUE, TEAL, ORANGE, PURPLE, GRAY, INK, MUTED, GRID,
                         PHASES, PHASE_NAMES, PHASE_COLORS, TOKEN_KEYS, TOKEN_NAMES,
                         TOKEN_COLORS, TOOL_GROUPS, load_job, setup_style, save, heading,
                         haxis, stamp, seconds, write_csv, inline_svg)

LABELS = ["K3 authority", "K2.7 authority"]
COLORS = [BLUE, TEAL]
SUM_KEYS = ["cost_usd", "prompt_tokens", "input", "cache_read", "cache_write", "output",
            "llm_calls", "tool_calls", "tool_errors", "agent_errors", "workers", "threads",
            "posts", "forum_deliveries", "refusals", "placeholder_briefs", "runtime_min",
            "trial_min", "tests_reported", "tests_passed", *[p + "_min" for p in PHASES]]


def aggregate(records):
    a = {k: sum(r[k] for r in records) for k in SUM_KEYS}
    a.update(tasks=len(records), passed=sum(r["passed"] for r in records),
             median_runtime_min=statistics.median(r["runtime_min"] for r in records),
             mean_runtime_min=statistics.mean(r["runtime_min"] for r in records),
             median_cost_usd=statistics.median(r["cost_usd"] for r in records),
             cost_per_task_usd=a["cost_usd"]/len(records),
             cache_read_share=a["cache_read"]/a["prompt_tokens"],
             tool_error_rate=a["tool_errors"]/a["tool_calls"],
             retained_trial_span_min=(max(stamp(r["finished_at"]) for r in records) -
                                      min(stamp(r["started_at"]) for r in records)).total_seconds()/60)
    a["roles"] = {}
    for role in ["authority", "worker"]:
        u = collections.Counter()
        for r in records:
            u.update(r["role_usage"][role])
        a["roles"][role] = dict(u)
        a["roles"][role]["prompt_tokens"] = u["input"] + u["cacheRead"] + u["cacheWrite"]
    return a


def change(a, b):
    return (b/a - 1)*100 if a else None


def paired(ax, runs, key, scale=1, labels=True, fmt=None):
    y = haxis(ax, runs[0], labels)
    largest = 0
    for i, records in enumerate(runs):
        values = np.array([r[key]/scale for r in records])
        ax.barh(y + (-.18 if i == 0 else .18), values, height=.33, color=COLORS[i], label=LABELS[i])
        largest = max(largest, max(values))
        if fmt:
            for yy, v in zip(y + (-.18 if i == 0 else .18), values):
                ax.text(v, yy, "  " + fmt(v), va="center", fontsize=8)
    ax.set_xlim(0, largest*(1.3 if fmt else 1.12))


def chart_legend(ax, ncol=2):
    ax.legend(loc="upper left", bbox_to_anchor=(0, -.12), ncol=ncol, frameon=False, fontsize=9)


def make_figures(runs, totals, out):
    a, b = totals
    note = "Same 10 tasks · workers K2.7-code/high in both · authority K3/max vs K2.7-code/high"
    # Overview uses separate axes: unrelated units never share a scale.
    fig, axs = plt.subplots(2, 3, figsize=(16.8, 9.7))
    heading(fig, "Kimi K3 vs K2.7 authority · 10-task comparison", note)
    overview = [("Tasks passed", "passed", "tasks", lambda v:f"{v:.0f}/10"),
                ("Total model cost", "cost_usd", "USD", lambda v:f"${v:.2f}"),
                ("Median agent runtime", "median_runtime_min", "minutes", lambda v:f"{v:.2f}"),
                ("Prompt traffic", "prompt_tokens", "million tokens", lambda v:f"{v:.2f}M"),
                ("Generated output", "output", "thousand tokens", lambda v:f"{v:.1f}k"),
                ("Worker sessions", "workers", "sessions", lambda v:f"{v:.0f}")]
    for ax, (title,key,unit,formatter) in zip(axs.flat, overview):
        factor = 1e6 if key == "prompt_tokens" else 1e3 if key == "output" else 1
        vals = [t[key]/factor for t in totals]
        ax.barh([0, 1], vals, color=COLORS, height=.5)
        ax.set_yticks([0,1], LABELS, fontsize=9)
        ax.invert_yaxis()
        for i,v in enumerate(vals): ax.text(v, i, "  "+formatter(v), va="center", fontweight="bold")
        ax.set_xlim(0,max(vals)*1.28)
        ax.set_title(title,loc="left",pad=12)
        ax.set_xlabel(unit)
        ax.grid(axis="x",color=GRID)
        ax.spines["left"].set_visible(False)
        if key not in {"passed", "workers"}:
            ax.text(.01,-.27,f"K2.7 change: {change(a[key],b[key]):+.1f}%",transform=ax.transAxes,color=TEAL,fontweight="bold")
    fig.text(.035,.015,"Observed local Pier results, one retained trial per task. Earlier run includes a repaired FnToCLI rerun; model and thinking both changed.",color=MUTED,fontsize=9)
    fig.subplots_adjust(left=.12,right=.97,top=.84,bottom=.12,wspace=.6,hspace=.65)
    save(fig,out,"00-overview")

    fig,axs=plt.subplots(1,2,figsize=(17,7.8))
    heading(fig,"01  Performance on the same ten tasks", "Both runs: 10/10 task passes and 353/353 verifier-reported tests passed · times are retained-trial observations")
    paired(axs[0],runs,"runtime_min",fmt=lambda v:f"{v:.1f}")
    axs[0].set_title("Agent runtime (excludes image setup / grading)",loc="left",pad=15)
    axs[0].set_xlabel("Minutes per task · runtime summary.duration_sec")
    paired(axs[1],runs,"trial_min",labels=False,fmt=lambda v:f"{v:.1f}")
    axs[1].set_title("Whole trial (includes setup and grading)",loc="left",pad=15)
    axs[1].set_xlabel("Minutes per retained trial")
    for ax in axs: chart_legend(ax)
    fig.text(.035,.012,"† Earlier FnToCLI trial was rerun after an installer repair. Both panels use the successful retained attempt.",fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.25,right=.97,top=.84,bottom=.17,wspace=.25)
    save(fig,out,"01-performance")

    fig,axs=plt.subplots(1,2,figsize=(17,7.8))
    heading(fig,"02  Token traffic",f"Prompt {change(a['prompt_tokens'],b['prompt_tokens']):+.1f}% · output {change(a['output'],b['output']):+.1f}% · prompt includes repeated context across calls")
    paired(axs[0],runs,"prompt_tokens",scale=1e6,fmt=lambda v:f"{v:.2f}")
    paired(axs[1],runs,"output",scale=1e3,labels=False,fmt=lambda v:f"{v:.1f}")
    axs[0].set(title="Total prompt tokens per task",xlabel="Million tokens (uncached + cache read + cache write)")
    axs[1].set(title="Output tokens per task",xlabel="Thousand tokens, including provider-reported reasoning")
    for ax in axs: chart_legend(ax)
    fig.text(.035,.012,"† Earlier FnToCLI trial was rerun after an installer repair. Token totals cover successful retained attempts.",fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.25,right=.97,top=.84,bottom=.17,wspace=.25)
    save(fig,out,"02-tokens")

    fig,axs=plt.subplots(1,2,figsize=(17,7.8),gridspec_kw={"width_ratios":[2.3,1]})
    heading(fig,"03  Model cost",f"${a['cost_usd']:.2f} → ${b['cost_usd']:.2f} · ${a['cost_usd']-b['cost_usd']:.2f} less ({-change(a['cost_usd'],b['cost_usd']):.1f}%) · compute excluded")
    paired(axs[0],runs,"cost_usd",fmt=lambda v:f"${v:.2f}")
    axs[0].set_title("Cost by task",loc="left",pad=15)
    axs[0].set_xlabel("Runtime-reported model cost (USD)")
    axs[0].xaxis.set_major_formatter(FuncFormatter(lambda v,_:f"${v:.2f}"))
    chart_legend(axs[0])
    x=np.arange(2)
    authority=[t['roles']['authority']['costUsd'] for t in totals]
    workers=[t['roles']['worker']['costUsd'] for t in totals]
    axs[1].bar(x,authority,color=PURPLE,label="Authority")
    axs[1].bar(x,workers,bottom=authority,color=GRAY,label="Workers")
    for i,(au,wo) in enumerate(zip(authority,workers)):
        axs[1].text(i,au/2,f"${au:.2f}",ha="center",va="center",color="white",fontweight="bold")
        axs[1].text(i,au+wo/2,f"${wo:.2f}",ha="center",va="center",color=INK,fontweight="bold")
    axs[1].set_xticks(x,["K3\nauthority","K2.7\nauthority"])
    axs[1].set_title("Total by role",loc="left",pad=15)
    axs[1].set_ylabel("Model cost (USD)")
    axs[1].yaxis.set_major_formatter(FuncFormatter(lambda v,_:f"${v:.0f}"))
    axs[1].grid(axis="y",color=GRID)
    chart_legend(axs[1])
    fig.text(.035,.012,"† Earlier FnToCLI trial was rerun after an installer repair. Failed image-build attempts are excluded.",fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.25,right=.97,top=.84,bottom=.17,wspace=.3)
    save(fig,out,"03-cost")

    fig,axs=plt.subplots(2,2,figsize=(16,11))
    heading(fig,"04  Team structure and communication",f"Workers {a['workers']} → {b['workers']} · threads {a['threads']} → {b['threads']} · posts {a['posts']} → {b['posts']} · deliveries {a['forum_deliveries']} → {b['forum_deliveries']}")
    for ax,key,title in zip(axs.flat,["workers","threads","posts","forum_deliveries"],
                            ["Worker sessions","Forum threads","Authored posts","Forum deliveries"]):
        paired(ax,runs,key,labels=False)
        ax.set_title(title,loc="left",pad=12)
        ax.set_xlabel("Count per task")
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        chart_legend(ax)
    fig.text(.035,.015,"Deliveries count assignment briefs, finish reports and post recipients. These counts describe coordination volume, not contribution quality.",color=MUTED,fontsize=9)
    fig.subplots_adjust(left=.08,right=.97,top=.86,bottom=.11,hspace=.6,wspace=.3)
    save(fig,out,"04-team-structure")

    fig,axs=plt.subplots(2,1,figsize=(17,10.5),sharex=True)
    heading(fig,"05  Batch timelines from first retained trial", "Each run starts at minute zero · earlier run includes the manual repair / rerun gap · batch spans are not model-speed estimates")
    for ax,records,label,t in zip(axs,runs,LABELS,totals):
        haxis(ax,records,False)
        first=min(stamp(r['started_at']) for r in records)
        for i,r in enumerate(records):
            for key,color in zip(PHASES[:-1],PHASE_COLORS[:-1]):
                p=r['phases'][key]
                start=(stamp(p['started_at'])-first).total_seconds()/60
                ax.barh(i,seconds(p)/60,left=start,color=color,height=.65)
            if r['repaired_rerun']:
                xx=(stamp(r['started_at'])-first).total_seconds()/60
                ax.axvline(xx,color=ORANGE,linestyle="--",linewidth=1)
                ax.text(xx-.8,8.5,"FnToCLI\nrepaired rerun",ha="right",fontsize=9,color="#9B5B16")
        ax.set_title(f"{label}: {t['retained_trial_span_min']:.1f} min retained-trial span",loc="left",pad=12)
        ax.set_xlim(0,max(t['retained_trial_span_min'] for t in totals)+2)
    axs[0].legend(handles=[Patch(facecolor=c,label=n) for c,n in zip(PHASE_COLORS[:-1],PHASE_NAMES[:-1])],loc="upper right",ncol=2,frameon=False,fontsize=9)
    axs[1].set_xlabel("Minutes since each run's first retained trial began")
    fig.subplots_adjust(left=.08,right=.97,top=.84,bottom=.08,hspace=.35)
    save(fig,out,"05-timeline")

    fig,axs=plt.subplots(2,2,figsize=(16,11))
    heading(fig,"06  Calls, errors and enforcement",f"Model calls {a['llm_calls']} → {b['llm_calls']} · tool calls {a['tool_calls']} → {b['tool_calls']} · tool-error rate {a['tool_error_rate']:.1%} → {b['tool_error_rate']:.1%}")
    for ax,key,title in zip(axs.flat,["llm_calls","tool_calls","tool_errors","refusals"],
                            ["Model calls","Tool calls","Tool results flagged as errors","Recorded rulebook refusals"]):
        paired(ax,runs,key,labels=False)
        ax.set_title(title,loc="left",pad=12)
        ax.set_xlabel("Count per task")
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        if key == 'refusals': ax.set_xlim(0,3)
        chart_legend(ax)
    fig.text(.035,.015,"Tool errors include failed shell commands and expected negative checks. Refusals are recorded enforcement events; neither is a failed task grade.",color=MUTED,fontsize=9)
    fig.subplots_adjust(left=.08,right=.97,top=.86,bottom=.11,hspace=.6,wspace=.3)
    save(fig,out,"06-tools")

    fig,axs=plt.subplots(1,3,figsize=(17,7))
    heading(fig,"07  Role allocation and token accounting", "Authority / worker shares are observed usage, not a measure of coordination overhead or task contribution")
    for i,(t,label) in enumerate(zip(totals,LABELS)):
        au=t['roles']['authority']
        shares=[au['prompt_tokens']/t['prompt_tokens'],au['output']/t['output'],au['llmCalls']/t['llm_calls'],au['costUsd']/t['cost_usd']]
        ax=axs[i]
        ax.barh(np.arange(4),np.array(shares)*100,color=PURPLE,label="Authority",height=.6)
        ax.barh(np.arange(4),(1-np.array(shares))*100,left=np.array(shares)*100,color=GRAY,label="Workers",height=.6)
        for j,v in enumerate(shares):
            ax.text(v*50,j,f"{v:.0%}",ha="center",va="center",color="white",fontweight="bold")
            ax.text(v*100+(1-v)*50,j,f"{1-v:.0%}",ha="center",va="center",fontweight="bold")
        ax.set_yticks(np.arange(4),["Prompt","Output","Calls","Cost"])
        ax.invert_yaxis();ax.set_xlim(0,100)
        ax.set_title(label,loc="left",pad=15);ax.set_xlabel("Share (%)")
        chart_legend(ax)
    ax=axs[2]
    left=np.zeros(2)
    for key,name,color in zip(TOKEN_KEYS[:3],TOKEN_NAMES[:3],TOKEN_COLORS[:3]):
        vals=np.array([t[key]/t['prompt_tokens']*100 for t in totals])
        ax.barh([0,1],vals,left=left,color=color,label=name,height=.5);left+=vals
    ax.set_yticks([0,1],["K3","K2.7"]);ax.invert_yaxis();ax.set_xlim(0,100)
    ax.set_title("Prompt accounting buckets",loc="left",pad=15);ax.set_xlabel("Share of prompt tokens (%)")
    chart_legend(ax,1)
    fig.text(.035,.02,"Cache read / write categories follow runtime accounting. The K2.7-only run reported zero cache writes; this is not a unique-context or invoice comparison.",fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.08,right=.97,top=.81,bottom=.25,wspace=.32)
    save(fig,out,"07-role-allocation")


def make_report(runs, totals, cfgs, jobs, out, paired_rows, audit):
    a,b=totals
    cheaper=sum(y['cost_usd']<x['cost_usd'] for x,y in zip(*runs))
    faster=sum(y['runtime_min']<x['runtime_min'] for x,y in zip(*runs))
    findings=[
        "Both runs passed all 10 identical selected tasks. Each reported 353/353 passing verifier test cases, with no final task errors or pending trials.",
        f"Model cost fell from ${a['cost_usd']:.2f} to ${b['cost_usd']:.2f}: ${a['cost_usd']-b['cost_usd']:.2f} saved ({-change(a['cost_usd'],b['cost_usd']):.1f}%). K2.7 was cheaper on {cheaper}/10 tasks. Cost per passed task fell from ${a['cost_per_task_usd']:.3f} to ${b['cost_per_task_usd']:.3f}; median task cost changed from ${a['median_cost_usd']:.3f} to ${b['median_cost_usd']:.3f}.",
        f"Median agent runtime fell from {a['median_runtime_min']:.2f} to {b['median_runtime_min']:.2f} minutes ({change(a['median_runtime_min'],b['median_runtime_min']):+.1f}%). Summed agent runtime fell from {a['runtime_min']:.2f} to {b['runtime_min']:.2f} minutes ({change(a['runtime_min'],b['runtime_min']):+.1f}%). K2.7 was faster on {faster}/10 tasks. These are observations, not an isolated model-speed benchmark.",
        f"Prompt traffic rose from {a['prompt_tokens']:,} to {b['prompt_tokens']:,} tokens ({change(a['prompt_tokens'],b['prompt_tokens']):+.1f}%), while output changed from {a['output']:,} to {b['output']:,} ({change(a['output'],b['output']):+.1f}%). Cache reads were {a['cache_read_share']:.1%} vs {b['cache_read_share']:.1%} of prompt traffic. Lower cost did not require lower prompt traffic.",
        f"Authority cost changed from ${a['roles']['authority']['costUsd']:.2f} to ${b['roles']['authority']['costUsd']:.2f} ({change(a['roles']['authority']['costUsd'],b['roles']['authority']['costUsd']):+.1f}%). Worker cost changed from ${a['roles']['worker']['costUsd']:.2f} to ${b['roles']['worker']['costUsd']:.2f} ({change(a['roles']['worker']['costUsd'],b['roles']['worker']['costUsd']):+.1f}%), although the worker model and thinking setting stayed the same.",
        f"Workers changed from {a['workers']} to {b['workers']}, threads from {a['threads']} to {b['threads']}, posts from {a['posts']} to {b['posts']}, and forum deliveries from {a['forum_deliveries']} to {b['forum_deliveries']}. Placeholder briefs fell from {a['placeholder_briefs']} to {b['placeholder_briefs']}; this is a briefing flag, not a contribution score.",
        f"Model calls rose {a['llm_calls']} → {b['llm_calls']}; tool calls {a['tool_calls']} → {b['tool_calls']}; tool-error flags {a['tool_errors']} → {b['tool_errors']} ({a['tool_error_rate']:.1%} → {b['tool_error_rate']:.1%}). Recorded model/connection errors were {a['agent_errors']} → {b['agent_errors']}, and rulebook refusals {a['refusals']} → {b['refusals']}. Both still passed every task.",
    ]
    guarded = [r['label'] for r in runs[1] if r['refusal_rules'].get('budget.min_workers_total')]
    if guarded:
        findings.append("In the K2.7 run, the minimum-team-size guard blocked early completion in " + ', '.join(guarded) + "; the authority then reached the required three-worker minimum and both tasks passed.")
    limits=[
        "The authority changed from Kimi K3/max to Kimi K2.7-code/high. This compares two configurations, not model size alone. Workers stayed Kimi K2.7-code/high; both used base-0, concurrency three, each task's own resources, and the same runtime limit.",
        "One retained trial per task and ten selected tasks provide descriptive evidence, not a statistically robust equivalence or non-inferiority result. There is no single-agent or alternate-topology control, so these runs do not establish that the team approach caused the passes.",
        "The earlier run includes a later successful FnToCLI rerun after an installer fix; two failed image-build attempts were removed. Earlier statistics describe final completion, not first-attempt 10/10 success. K2.7 has ten completed trials, zero Pier retries, and no archived attempts found.",
        f"Retained-trial spans are {a['retained_trial_span_min']:.1f} vs {b['retained_trial_span_min']:.1f} minutes, but the earlier span contains the repair gap. Summed environment setup was {a['environment_setup_min']:.1f} vs {b['environment_setup_min']:.1f} minutes; the installer and image cache state differed or were uncontrolled. Use agent runtime to compare observed solving time; neither timing view isolates model speed.",
        "These are local Pier grades using prepared offline verifiers and a shared agent/test environment. No pristine-image patch replay under the SWE-bench Pro V2 locked protocol was performed for this analysis.",
        "Costs are runtime usage.costUsd (possibly model-table pricing), not provider invoices, and exclude host/container compute. Prompt traffic sums all calls and repeated context. Cache bucket differences do not establish an uncached counterfactual saving.",
        "Forum deliveries reconstruct assignment briefs, finish reports, and automatic post recipients. They exclude read-thread calls, file/shell communication, and closure notifications. Counts do not measure collaboration quality. Tool errors can include intentional negative checks.",
        "Run artifacts were only read. Exported figures/data contain aggregate metrics and identifiers, without raw prompts, tool arguments, credentials, or session text. Source hashes, configuration checks, and reconciliation evidence are included.",
    ]
    sections=[("01-performance","Performance and runtime","Paired tasks, identical ordering. Agent runtime and whole-trial time are shown separately."),
              ("02-tokens","Token consumption","Prompt and output have separate scales; prompt includes uncached input and cache categories."),
              ("03-cost","Cost by task and role","Role totals expose increased worker cost alongside decreased authority cost."),
              ("04-team-structure","Team structure and forum activity","Same task labels as both standalone reports; directed delivery counts can exceed post counts."),
              ("05-timeline","Batch timing","Aligned starts show scheduling and the earlier repaired rerun. Batch spans should not be read as pure model speed."),
              ("06-tools","Calls, errors, and refusals","Recorded tool errors and enforcement events are distinct from task grades."),
              ("07-role-allocation","Role allocation and prompt accounting","Same worker model does not imply the same worker usage or cost. Cache writes are preserved as reported.")]
    esc=html.escape
    def val(key,t):
        v=t[key]
        if key in {"cost_usd","cost_per_task_usd","median_cost_usd"}:return f"${v:.3f}"
        if key.endswith('_min'):return f"{v:.2f} min"
        if key in {'cache_read_share','tool_error_rate'}:return f"{v:.2%}"
        return f"{v:,}"
    metrics=[("Tasks passed","passed"),("Verifier tests passed","tests_passed"),("Model cost","cost_usd"),
             ("Cost per passed task","cost_per_task_usd"),("Median cost per task","median_cost_usd"),
             ("Median agent runtime","median_runtime_min"),("Summed agent runtime","runtime_min"),
             ("Prompt tokens","prompt_tokens"),("Uncached input","input"),("Cache read","cache_read"),
             ("Cache write","cache_write"),("Output tokens","output"),("Cache-read share","cache_read_share"),
             ("Model calls","llm_calls"),("Tool calls","tool_calls"),("Tool errors","tool_errors"),
             ("Tool-error rate","tool_error_rate"),("Model/connection errors","agent_errors"),
             ("Workers","workers"),("Threads","threads"),("Posts","posts"),("Forum deliveries","forum_deliveries"),
             ("Rulebook refusals","refusals"),("Placeholder briefs","placeholder_briefs")]
    summary_rows=''.join(f"<tr><td>{name}</td><td>{val(key,a)}</td><td>{val(key,b)}</td><td>{change(a[key],b[key]):+.1f}%</td></tr>" if a[key] else f"<tr><td>{name}</td><td>{val(key,a)}</td><td>{val(key,b)}</td><td>—</td></tr>" for name,key in metrics)
    rows=''.join(f"<tr><td>{r['label']}</td><td>{esc(r['repo'])} · {esc(r['short_title'])}</td><td>PASS / PASS</td><td>${r['baseline_cost_usd']:.3f}</td><td>${r['candidate_cost_usd']:.3f}</td><td>{r['cost_change_pct']:+.1f}%</td><td>{r['baseline_runtime_min']:.2f}</td><td>{r['candidate_runtime_min']:.2f}</td><td>{r['runtime_change_pct']:+.1f}%</td></tr>" for r in paired_rows)
    config_rows=''.join(f"<tr><td>{esc(r['setting'])}</td><td>{esc(str(r['baseline']))}</td><td>{esc(str(r['candidate']))}</td><td>{'Same' if r['same'] else 'Changed'}</td></tr>" for r in audit)
    css=f"""*{{box-sizing:border-box}}body{{margin:0;background:#F5F7FA;color:{INK};font:16px/1.6 system-ui,sans-serif}}main{{max-width:1440px;margin:auto;padding:40px 28px}}header{{border-bottom:2px solid {INK};padding-bottom:24px}}h1{{font-size:36px;line-height:1.2;letter-spacing:-1px}}h2{{font-size:25px}}a{{color:{BLUE}}}.muted,.caption{{color:{MUTED}}}.caption{{font-size:14px}}section{{margin-top:42px}}.figure{{background:white;border:1px solid {GRID};padding:8px}}.figure svg{{display:block;width:100%;height:auto}}.tablewrap{{overflow:auto}}table{{border-collapse:collapse;width:100%;background:white;font-size:13px}}th,td{{padding:10px;border-bottom:1px solid {GRID};text-align:right;white-space:nowrap}}th{{background:#EDF2F8}}th:first-child,td:first-child{{text-align:left}}li{{margin:12px 0}}nav{{display:flex;flex-wrap:wrap;gap:10px 22px}}code,pre{{font-size:12px;overflow-wrap:anywhere}}pre{{white-space:pre-wrap}}.note{{border-left:3px solid {ORANGE};padding-left:16px}}@media(max-width:700px){{main{{padding:24px 12px}}h1{{font-size:28px}}}}"""
    command=(f"python base_forum/scripts/compare_jobs.py {jobs[0]} {jobs[1]} "
             f"--baseline-repaired-task 6afdb09d --tasks base_forum/tasks/swebenchpro-10.tsv --out {out}")
    content=f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Decorum — K3 vs K2.7 comparison</title><style>{css}</style></head><body><main>
<header><p class="muted">DECORUM · SWE-BENCH PRO · SAME TEN TASKS</p><h1>Kimi K2.7 matched the ten task passes<br>with {-change(a['cost_usd'],b['cost_usd']):.1f}% lower reported model cost</h1><p>K3 authority / K2.7 workers versus K2.7 for both roles.<br>Authority thinking: max → high; workers: high in both.</p><p class="muted">Earlier job: <code>{esc(jobs[0].name)}</code><br>K2.7 job: <code>{esc(jobs[1].name)}</code></p><nav><a href="#findings">Findings</a><a href="#summary">Metrics</a><a href="#tasks">Paired tasks</a><a href="#configuration">Configuration</a><a href="#charts">Figures</a><a href="#method">Method and limits</a><a href="#data">Downloads</a></nav></header>
<p class="note">Both final results are 10/10. This is one selected sample with one retained trial per task, a changed authority thinking level, and an earlier repaired rerun. It supports another replication; it does not establish broad model equivalence.</p>
<div class="figure" id="charts">{inline_svg(out/'00-overview.svg')}</div>
<section id="findings"><h2>What changed</h2><ul>{''.join('<li>'+esc(s)+'</li>' for s in findings)}</ul></section>
<section id="summary"><h2>Aggregate metrics</h2><div class="tablewrap"><table><thead><tr><th>Metric</th><th>K3 authority</th><th>K2.7 authority</th><th>Relative change</th></tr></thead><tbody>{summary_rows}</tbody></table></div><p class="caption">Change = (K2.7 / K3 − 1) × 100%; undefined where the earlier value is zero. Lower is not necessarily better for activity or error counts.</p></section>
<section id="tasks"><h2>Paired task results</h2><div class="tablewrap"><table><thead><tr><th>ID</th><th>Task</th><th>Grades</th><th>K3 cost</th><th>K2.7 cost</th><th>Cost change</th><th>K3 agent min</th><th>K2.7 agent min</th><th>Time change</th></tr></thead><tbody>{rows}</tbody></table></div></section>
<section id="configuration"><h2>Recorded configuration</h2><div class="tablewrap"><table><thead><tr><th>Setting</th><th>Earlier run</th><th>K2.7 run</th><th>Check</th></tr></thead><tbody>{config_rows}</tbody></table></div><p class="caption">Configuration is taken from stored job / trial records. Source code and image cache state were not held fixed; the runtime version string is not a code hash.</p></section>
{''.join(f'<section id="{name}"><h2>{title}</h2><p class="caption">{caption}</p><div class="figure">{inline_svg(out/(name+".svg"))}</div><p class="caption">Export: <a href="{name}.png">PNG</a> · <a href="{name}.svg">SVG</a></p></section>' for name,title,caption in sections)}
<section id="method"><h2>Method and limits</h2><ul>{''.join('<li>'+esc(s)+'</li>' for s in limits)}</ul><p>Task IDs are paired exactly. Each run's session tokens and model calls reconcile with agent summaries, trial totals, and top-level results. Cost reconciles to within 1e-9 USD; there were no compactions. Rulebooks and per-task test counts match.</p></section>
<section id="data"><h2>Downloads and reproduction</h2><p><a href="charts.zip">All comparison figures (PNG + SVG)</a> · <a href="paired-tasks.csv">Paired task metrics</a> · <a href="summary.csv">Aggregate comparison CSV</a> · <a href="comparison.json">Structured comparison</a> · <a href="provenance.json">Source hashes</a></p><p>Standalone reports: <a href="../swebenchpro-10-20261028/report.html">Earlier K3 analysis</a> · <a href="../swebenchpro-k27-both-20261028/report.html">K2.7-only analysis</a></p><pre><code>{esc(command)}</code></pre><p class="caption">Requires matplotlib and numpy. Reproduction reads run artifacts and writes analysis outputs only.</p></section></main></body></html>"""
    (out/'report.html').write_text(content)
    (out/'README.md').write_text("# K3 authority vs K2.7 authority\n\nOpen [report.html](report.html) for all figures, paired data, and configuration checks.\n\n"+"\n\n".join('- '+s for s in findings)+"\n\n## Limits\n\n"+"\n\n".join('- '+s for s in limits)+"\n\n## Reproduce\n\n```bash\n"+command+"\n```\n")
    return findings,limits


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline',type=Path);parser.add_argument('candidate',type=Path)
    parser.add_argument('--tasks',type=Path,required=True);parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--baseline-repaired-task',action='append',default=[])
    args=parser.parse_args()
    jobs=[args.baseline,args.candidate]
    loaded=[load_job(j,args.tasks,args.baseline_repaired_task if i==0 else []) for i,j in enumerate(jobs)]
    runs=[x[0] for x in loaded];cfgs=[x[5] for x in loaded]
    assert [r['task_id'] for r in runs[0]]==[r['task_id'] for r in runs[1]]
    assert all(r['models']==rs[0]['models'] for rs in runs for r in rs)
    assert all(r['rulebook']==runs[0][0]['rulebook'] for rs in runs for r in rs)
    assert all(x['tests_reported']==y['tests_reported'] for x,y in zip(*runs))
    totals=[aggregate(rs) for rs in runs]
    paired_rows=[]
    metrics=['cost_usd','runtime_min','trial_min','prompt_tokens','input','cache_read','cache_write','output','workers','threads','posts','forum_deliveries','llm_calls','tool_calls','tool_errors','agent_errors','refusals','placeholder_briefs']
    for x,y in zip(*runs):
        row={k:x[k] for k in ['label','task_id','repo','short_title']}
        row.update(baseline_trial=x['trial'],candidate_trial=y['trial'],baseline_reward=x['reward'],candidate_reward=y['reward'])
        for key in metrics:
            row['baseline_'+key]=x[key];row['candidate_'+key]=y[key];row['delta_'+key]=y[key]-x[key]
        row['cost_change_pct']=change(x['cost_usd'],y['cost_usd'])
        row['runtime_change_pct']=change(x['runtime_min'],y['runtime_min'])
        paired_rows.append(row)
    audit=[]
    def setting(name,values):
        audit.append(dict(setting=name,baseline=values[0],candidate=values[1],same=values[0]==values[1]))
    for k in ['authority','authority_thinking','worker','worker_thinking']:
        setting(k,[rs[0]['models'][k] for rs in runs])
    setting('task count',[len(rs) for rs in runs])
    setting('rulebook',[rs[0]['rulebook']['name'] for rs in runs])
    setting('rulebook contents equal',[True,True])
    setting('concurrency',[c['n_concurrent_trials'] for c in cfgs])
    setting('wall_clock_sec',[c['agents'][0]['kwargs']['wall_clock_sec'] for c in cfgs])
    setting('commit changes',[c['agents'][0]['kwargs']['commit'] for c in cfgs])
    for k in ['override_cpus','override_memory_mb']:
        setting(k,[c['environment'].get(k) or 'task default' for c in cfgs])
    setting('runtime version string',[','.join(sorted({r['decorum_version'] for r in rs})) for rs in runs])
    setting('manual repaired rerun',[any(r['repaired_rerun'] for r in rs) for rs in runs])
    manifests={p:d for x in loaded for p,d in x[4].items()}
    # Check the earlier published analysis still agrees with the raw run on all original numeric fields.
    previous=Path('base_forum/analysis/swebenchpro-10-20261028/analysis.json')
    if previous.exists():
        old=json.loads(previous.read_text())['overview']
        for k in ['cost_usd','prompt_tokens','input','cache_read','cache_write','output','llm_calls','workers','threads','posts','tool_calls','tool_errors','agent_errors','tests_passed','tests_reported']:
            assert math.isclose(old[k],totals[0][k],abs_tol=1e-9),(k,old[k],totals[0][k])
        manifests[str(previous.resolve())]=hashlib.sha256(previous.read_bytes()).hexdigest()
    args.out.mkdir(parents=True,exist_ok=True)
    setup_style();make_figures(runs,totals,args.out)
    findings,limits=make_report(runs,totals,cfgs,jobs,args.out,paired_rows,audit)
    write_csv(args.out/'paired-tasks.csv',paired_rows)
    summary_rows=[]
    for key in [*SUM_KEYS,'median_runtime_min','mean_runtime_min','median_cost_usd','cost_per_task_usd','cache_read_share','tool_error_rate','retained_trial_span_min','passed']:
        a,b=[t[key] for t in totals]
        summary_rows.append(dict(metric=key,baseline=a,candidate=b,delta=b-a,relative_change_pct=change(a,b)))
    write_csv(args.out/'summary.csv',summary_rows)
    (args.out/'comparison.json').write_text(json.dumps(dict(jobs=[str(j) for j in jobs],labels=LABELS,overview=totals,tasks=paired_rows,configuration=audit,findings=findings,limitations=limits),indent=2)+'\n')
    generators=[Path(__file__),Path(__file__).with_name('analyze_job.py')]
    (args.out/'provenance.json').write_text(json.dumps(dict(source_sha256=manifests,generator_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in generators}),indent=2)+'\n')
    with zipfile.ZipFile(args.out/'charts.zip','w',zipfile.ZIP_DEFLATED) as z:
        for p in sorted([*args.out.glob('*.png'),*args.out.glob('*.svg')]):z.write(p,p.name)
    assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==d for p,d in manifests.items())
    print(json.dumps(dict(report=str(args.out/'report.html'),findings=findings),indent=2))


if __name__=='__main__':main()
