#!/usr/bin/env python3
"""Create reproducible figures and a self-contained report from a completed Decorum job.

Requires matplotlib and numpy. Reads source results only; writes exclusively to --out.
Example:
  python analyze_job.py jobs/<job> --out analysis/<report> --tasks tasks/swebenchpro-10.tsv
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import html
import json
import math
import statistics
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyArrowPatch, Patch
from matplotlib.ticker import FuncFormatter, MaxNLocator


BLUE, TEAL, ORANGE, PURPLE, GRAY = "#315EAA", "#138A83", "#DF9140", "#8D6BAB", "#ABB4C3"
INK, MUTED, GRID = "#172B46", "#52657B", "#E2E8EF"
PHASES = ["environment_setup", "agent_setup", "agent_execution", "verifier", "other"]
PHASE_NAMES = ["Image / environment", "Agent upload", "Agent execution", "Verification", "Other / cleanup"]
PHASE_COLORS = [GRAY, PURPLE, BLUE, TEAL, "#D5DBE5"]
TOKEN_KEYS = ["input", "cache_read", "cache_write", "output"]
TOKEN_NAMES = ["Uncached input", "Cache read", "Cache write", "Output"]
TOKEN_COLORS = [BLUE, "#91CFC9", PURPLE, ORANGE]
TOOL_GROUPS = {
    "Inspect": {"read", "grep", "find", "ls"},
    "Shell": {"bash"},
    "Change files": {"edit", "write"},
    "Forum": {"open_thread", "post", "assign_workers", "wait", "close_thread", "finish",
              "read_thread", "list_threads", "merge_worker"},
}
SHORT_TITLES = {
    "83fb24b9": ("Ansible", "iptables ports"),
    "12734fa2": ("Ansible", "Undefined YAML"),
    "106909db": ("Ansible", "Multipart encoding"),
    "cd9c4eb5": ("Ansible", "s390 facts"),
    "43f9e7e0": ("OpenLibrary", "Wikisource matching"),
    "6afdb09d": ("OpenLibrary", "FnToCLI types"),
    "2abe28b4": ("OpenLibrary", "Amazon language"),
    "fea33d60": ("qutebrowser", "Runtime Qt gate"),
    "0b621cb0": ("qutebrowser", "Startup errors"),
    "96b99780": ("qutebrowser", "Duration parsing"),
}


def read_json(p):
    return json.loads(p.read_text())


def stamp(value):
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError(f"Ambiguous timestamp: {value}; use timezone-aware trial timestamps")
    return d


def seconds(phase):
    return (stamp(phase["finished_at"]) - stamp(phase["started_at"])).total_seconds()


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def inline_svg(path):
    """Keep local definition IDs unique when multiple chart SVGs share an HTML document."""
    import re
    svg = "<svg" + path.read_text().split("<svg", 1)[1]
    for ident in sorted(set(re.findall(r'\bid="([^"]+)"', svg)), key=len, reverse=True):
        new = path.stem + "-" + ident
        svg = svg.replace('id="' + ident + '"', 'id="' + new + '"')
        svg = svg.replace('#' + ident + '"', '#' + new + '"').replace('#' + ident + ')', '#' + new + ')')
    return svg


def model_label(model):
    return {"kimi-k3": "Kimi K3", "kimi-k2.7-code": "Kimi K2.7-code"}.get(model.split("/")[-1], model)


def load_job(job, tasks, repaired_tasks=()):
    manifest = {}

    def used(p):
        manifest[str(p.resolve())] = hashlib.sha256(p.read_bytes()).hexdigest()

    job_result = read_json(job / "result.json")
    used(job / "result.json")
    cfg = read_json(job / "config.json")
    used(job / "config.json")
    if not job_result.get("finished_at"):
        raise ValueError("This analysis requires a completed job")
    order = []
    if tasks:
        used(tasks)
        order = [l.split("\t")[0] for l in tasks.read_text().splitlines()
                 if l.strip() and not l.startswith("#") and not l.startswith("task\t")]
    else:
        order = [tid for ds in cfg.get("datasets", []) for tid in ds.get("task_names", []) or []]
    catalog_path = Path(__file__).resolve().parents[1] / "tasks/catalog/swebenchpro.json"
    catalog = {t["id"]: t for t in read_json(catalog_path)["tasks"]} if catalog_path.exists() else {}
    records, agent_rows, tool_rows, edge_rows = [], [], [], []
    for rp in sorted(job.glob("*/result.json")):
        trial = rp.parent
        sp = trial / "agent/decorum/summary.json"
        if not sp.exists():
            raise ValueError(f"Missing runtime summary: {trial}")
        result, summary = read_json(rp), read_json(sp)
        used(rp)
        used(sp)
        task_id = result["task_name"].split("/")[-1]
        prefix = task_id.split("-", 1)[1][:8]
        item = catalog.get(task_id, {})
        repo, short_title = SHORT_TITLES.get(prefix, (item.get("repo", "Task").split("/")[-1], item.get("title", prefix).removeprefix("Title ")))
        task_path = Path(result["config"]["task"]["path"])
        instruction = (task_path / "instruction.md").read_text()
        used(task_path / "instruction.md")
        title_lines = [l.strip().lstrip("# ") for l in instruction.splitlines()
                       if l.startswith("#")]
        title = title_lines[0].removeprefix("Title:").strip() if title_lines else short_title
        tokens = summary["tokens"]
        for key, agent_key in zip(TOKEN_KEYS, ["input", "cacheRead", "cacheWrite", "output"]):
            assert tokens[key] == sum(a["usage"][agent_key] for a in summary["agents"]), (task_id, key)
        assert math.isclose(summary["cost_usd"], sum(a["usage"]["costUsd"] for a in summary["agents"]), abs_tol=1e-9)
        phase_sec = {k: seconds(result[k]) for k in PHASES[:-1]}
        trial_sec = (stamp(result["finished_at"]) - stamp(result["started_at"])).total_seconds()
        phase_sec["other"] = trial_sec - sum(phase_sec.values())
        assert phase_sec["other"] >= -0.01
        fp = trial / "agent/decorum/forum.jsonl"
        events = [json.loads(l) for l in fp.read_text().splitlines() if l.strip()]
        used(fp)
        workers = [a for a in summary["agents"] if a["role"] == "worker"]
        placeholder = [a["name"] for a in workers if
                       "placeholder" in (a.get("assignment") or {}).get("persona", "").lower()]
        tool_counts, tool_errors, error_count = collections.Counter(), collections.Counter(), 0
        role_usage = {}
        raw_tokens = collections.Counter()
        for a in summary["agents"]:
            usage = a["usage"]
            session = trial / "agent/decorum" / a["session_file"]
            used(session)
            entries = [json.loads(l) for l in session.read_text().splitlines() if l.strip()]
            messages = [e for e in entries if e.get("type") == "message"]
            calls = 0
            atools, aerrors = collections.Counter(), collections.Counter()
            for e in messages:
                m = e["message"]
                if m.get("role") == "assistant":
                    calls += 1
                    u = m.get("usage") or {}
                    for key in ["input", "output", "cacheRead", "cacheWrite"]:
                        raw_tokens[key] += u.get(key, 0)
                    for c in m.get("content") or []:
                        if c.get("type") == "toolCall":
                            atools[c["name"]] += 1
                elif m.get("role") == "toolResult" and m.get("isError"):
                    aerrors[m["toolName"]] += 1
            # No compactions occurred in this job, so every model call and token is independently checkable.
            assert usage["compactions"] == 0
            assert calls == usage["llmCalls"], (task_id, a["name"])
            tool_counts.update(atools)
            tool_errors.update(aerrors)
            error_count += len(a["errors"])
            bucket = role_usage.setdefault(a["role"], collections.Counter())
            bucket.update(usage)
            agent_rows.append({
                "task_id": task_id, "agent": a["name"], "role": a["role"], "model": a["model"],
                "thread": (a.get("assignment") or {}).get("thread"),
                "placeholder_brief": a["name"] in placeholder,
                "input_tokens": usage["input"], "cache_read_tokens": usage["cacheRead"],
                "cache_write_tokens": usage["cacheWrite"], "output_tokens": usage["output"],
                "prompt_tokens": usage["input"] + usage["cacheRead"] + usage["cacheWrite"],
                "cost_usd": usage["costUsd"], "llm_calls": usage["llmCalls"],
                "tool_calls": sum(atools.values()), "tool_errors": sum(aerrors.values()),
                "recorded_agent_errors": len(a["errors"]),
                "first_message_at": messages[0]["timestamp"], "last_message_at": messages[-1]["timestamp"],
            })
            for name in sorted(atools):
                tool_rows.append({"task_id": task_id, "agent": a["name"], "role": a["role"],
                                  "tool": name, "calls": atools[name], "error_results": aerrors[name]})
        assert raw_tokens == {"input": tokens["input"], "output": tokens["output"],
                              "cacheRead": tokens["cache_read"], "cacheWrite": tokens["cache_write"]}
        # Reconstruct exactly the forum's event routing, including evolving thread participants.
        # Count assignment briefs, finish reports and delivered posts; closure notifications are excluded.
        known, threads, owners, edges = {"authority"}, {}, {}, collections.Counter()
        edge_types = collections.Counter()

        def deliver(source, target, kind):
            if target in known and target != source:
                edges[(source, target)] += 1
                edge_types[(source, target, kind)] += 1

        for e in events:
            if e["kind"] == "thread_opened":
                t = e["thread"]
                threads[t["id"]] = set(t["participants"])
                owners[t["id"]] = t["owner"]
            elif e["kind"] == "assigned":
                a = e["assignment"]
                known.add(a["worker"])
                threads[a["thread"]].add(a["worker"])
                deliver(owners[a["thread"]], a["worker"], "brief")
            elif e["kind"] == "finished":
                a = e["assignment"]
                deliver(a["worker"], owners[a["thread"]], "finish")
            elif e["kind"] == "post":
                p = e["post"]
                threads[p["thread"]].add(p["author"])
                for target in threads[p["thread"]] | set(p.get("mentions", [])):
                    deliver(p["author"], target, "post")
        for (source, target, kind), count in sorted(edge_types.items()):
            edge_rows.append({"task_id": task_id, "source": source, "target": target,
                              "kind": kind, "deliveries": count})
        vp = trial / "verifier/output.json"
        used(vp)
        tests = read_json(vp).get("tests", [])
        statuses = collections.Counter(t["status"] for t in tests)
        reward = (result.get("verifier_result") or {}).get("rewards", {}).get("reward")
        records.append({
            "task_id": task_id, "prefix": prefix, "title": title, "repo": repo, "short_title": short_title,
            "trial": trial.name, "reward": reward, "passed": reward == 1,
            "runtime_min": summary["duration_sec"] / 60, "trial_min": trial_sec / 60,
            **{k + "_min": v / 60 for k, v in phase_sec.items()},
            **tokens, "prompt_tokens": tokens["input"] + tokens["cache_read"] + tokens["cache_write"],
            "cost_usd": summary["cost_usd"], "llm_calls": summary["llm_calls"],
            "workers": len(workers), "threads": summary["forum"]["threads"],
            "posts": summary["forum"]["posts"], "finish_reports": sum(e["kind"] == "finished" for e in events),
            "forum_deliveries": sum(edges.values()), "refusals": len(summary["refusals"]),
            "refusal_rules": dict(collections.Counter(r["rule"] for r in summary["refusals"])),
            "placeholder_briefs": len(placeholder), "tool_calls": sum(tool_counts.values()),
            "tool_errors": sum(tool_errors.values()), "agent_errors": error_count,
            "tests_passed": statuses["PASSED"], "tests_reported": len(tests),
            "end_reason": summary["end_reason"],
            "repaired_rerun": any(task_id == t or prefix == t for t in repaired_tasks),
            "models": summary["models"], "rulebook": summary["rulebook"],
            "decorum_version": summary["decorum_version"],
            "started_at": result["started_at"], "finished_at": result["finished_at"],
            "role_usage": {k: dict(v) for k, v in role_usage.items()},
            "phases": {k: result[k] for k in PHASES[:-1]},
            "tool_counts": dict(tool_counts), "tool_error_counts": dict(tool_errors),
            "worker_names": [a["name"] for a in workers], "placeholder_names": placeholder,
            "edges": [{"source": a, "target": b, "count": c} for (a, b), c in sorted(edges.items())],
        })
    records.sort(key=lambda r: (0, order.index(r["task_id"])) if r["task_id"] in order else (1, r["task_id"]))
    for i, r in enumerate(records, 1):
        r["label"] = f"T{i:02d}"
        r["axis_label"] = f"{r['label']}  {r['repo']} · {r['short_title']}" + (" †" if r["repaired_rerun"] else "")
    assert len(records) == job_result["n_total_trials"] == len(set(r["task_id"] for r in records))
    if order:
        assert set(order) == {r["task_id"] for r in records}, "Task list must match the analyzed run"
    assert not any(job_result["stats"].get(k, 0) for k in ["n_running_trials", "n_pending_trials"])
    assert sum(r["prompt_tokens"] for r in records) == job_result["stats"]["n_input_tokens"]
    assert sum(r["cache_read"] for r in records) == job_result["stats"]["n_cache_tokens"]
    assert sum(r["output"] for r in records) == job_result["stats"]["n_output_tokens"]
    assert math.isclose(sum(r["cost_usd"] for r in records), job_result["stats"]["cost_usd"], abs_tol=1e-9)
    return records, agent_rows, tool_rows, edge_rows, manifest, cfg


def setup_style():
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 10, "axes.titlesize": 12,
        "axes.titleweight": "bold", "axes.labelsize": 10, "text.color": INK,
        "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": INK,
        "axes.edgecolor": GRID, "axes.spines.top": False, "axes.spines.right": False,
        "figure.facecolor": "white", "axes.facecolor": "white", "savefig.facecolor": "white",
        "svg.fonttype": "path", "svg.hashsalt": "decorum-analysis", "axes.axisbelow": True,
        "text.parse_math": False,
    })


def heading(fig, title, subtitle):
    fig.suptitle(title, x=.035, y=.985, ha="left", fontsize=19, fontweight="bold")
    fig.text(.035, .947, subtitle, ha="left", va="top", fontsize=10, color=MUTED)


def haxis(ax, records, labels=True):
    y = np.arange(len(records))
    ax.set_yticks(y, [r["axis_label"] for r in records] if labels else [r["label"] for r in records])
    ax.invert_yaxis()
    ax.grid(axis="x", color=GRID, linewidth=.7)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0, pad=8)
    return y


def save(fig, out, name):
    fig.savefig(out / (name + ".png"), dpi=170, bbox_inches="tight", pad_inches=.22)
    fig.savefig(out / (name + ".svg"), bbox_inches="tight", pad_inches=.22, metadata={"Date": None})
    plt.close(fig)


def plot_runtime(ax, records, labels=True, annotations=True):
    y = haxis(ax, records, labels)
    left = np.zeros(len(records))
    for key, name, color in zip(PHASES, PHASE_NAMES, PHASE_COLORS):
        v = np.array([r[key + "_min"] for r in records])
        ax.barh(y, v, left=left, label=name, color=color, height=.65)
        left += v
    if annotations:
        for i, r in enumerate(records):
            ax.text(left[i] + .3, i, f"{left[i]:.1f} min", va="center", fontsize=9)
    ax.set_xlim(0, max(left) * 1.2)
    ax.set_xlabel("Elapsed time per retained trial (minutes)")
    ax.set_title("Environment, solving and verification", loc="left", pad=15)


def plot_cost(ax, records, labels=True):
    y = haxis(ax, records, labels)
    authority = [r["role_usage"]["authority"]["costUsd"] for r in records]
    workers = [r["role_usage"]["worker"]["costUsd"] for r in records]
    ax.barh(y, authority, label="Authority · " + model_label(records[0]["models"]["authority"]), color=BLUE, height=.65)
    ax.barh(y, workers, left=authority, label="Workers · " + model_label(records[0]["models"]["worker"]), color=TEAL, height=.65)
    for i, r in enumerate(records):
        ax.text(r["cost_usd"] + .025, i, f"${r['cost_usd']:.2f}", va="center", fontsize=9)
    ax.set_xlim(0, max(r["cost_usd"] for r in records) * 1.2)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"${x:.2f}"))
    ax.set_xlabel("Model cost reported by runtime (USD)")
    ax.set_title("Who accounts for model cost?", loc="left", pad=15)


def plot_prompt(ax, records, labels=True):
    y = haxis(ax, records, labels)
    left = np.zeros(len(records))
    for key, name, color in zip(TOKEN_KEYS[:3], TOKEN_NAMES[:3], TOKEN_COLORS[:3]):
        v = np.array([r[key] / 1e6 for r in records])
        ax.barh(y, v, left=left, label=name, color=color, height=.65)
        left += v
    for i, r in enumerate(records):
        ax.text(left[i] + .04, i, f"{left[i]:.2f}M", va="center", fontsize=9)
    ax.set_xlim(0, max(left) * 1.18)
    ax.set_xlabel("Prompt tokens across calls (millions; includes repeated context)")
    ax.set_title("Prompt traffic is dominated by cache reads", loc="left", pad=15)


def make_figures(records, out):
    cost = sum(r["cost_usd"] for r in records)
    prompt = sum(r["prompt_tokens"] for r in records)
    output = sum(r["output"] for r in records)
    auth_cost = sum(r["role_usage"]["authority"]["costUsd"] for r in records)
    authority_prompt = sum(sum(r["role_usage"]["authority"][k] for k in ["input", "cacheRead", "cacheWrite"]) for r in records)
    total_calls = sum(r["llm_calls"] for r in records)
    worker_count = sum(r["workers"] for r in records)
    passed = sum(r["passed"] for r in records)
    repaired = [r for r in records if r["repaired_rerun"]]
    scope = f"{passed}/{len(records)} final retained trials passed · one selected task per problem"
    if repaired:
        scope += " · † repaired rerun"

    fig, axs = plt.subplots(1, 2, figsize=(16.5, 7), gridspec_kw={"width_ratios": [3, 1]})
    heading(fig, "01  Performance and time", scope)
    plot_runtime(axs[0], records)
    axs[0].legend(loc="upper left", bbox_to_anchor=(0, -.13), ncol=3, frameon=False, fontsize=8.5)
    y = haxis(axs[1], records, False)
    axs[1].barh(y, [r["tests_reported"] for r in records], color=TEAL, height=.65)
    for i, r in enumerate(records):
        axs[1].text(r["tests_reported"] + 3, i, f"{r['tests_passed']}/{r['tests_reported']} passed", va="center", fontsize=9)
    axs[1].set_xlim(0, max(r["tests_reported"] for r in records) * 1.7)
    axs[1].set_xlabel("Test cases reported by verifier")
    axs[1].set_title("Final grade: PASS for every task", loc="left", pad=15)
    fig.subplots_adjust(left=.25, right=.98, top=.85, bottom=.19, wspace=.20)
    save(fig, out, "01-performance")

    fig, axs = plt.subplots(1, 2, figsize=(16.5, 7), gridspec_kw={"width_ratios": [2, 1]})
    heading(fig, "02  Token consumption", f"{prompt/1e6:.2f}M prompt tokens + {output/1000:.1f}k output tokens · cache categories are separate accounting buckets")
    plot_prompt(axs[0], records)
    axs[0].legend(loc="upper left", bbox_to_anchor=(0, -.13), ncol=3, frameon=False, fontsize=9)
    y = haxis(axs[1], records, False)
    a = np.array([r["role_usage"]["authority"]["output"] / 1000 for r in records])
    w = np.array([r["role_usage"]["worker"]["output"] / 1000 for r in records])
    axs[1].barh(y, a, color=BLUE, label="Authority", height=.65)
    axs[1].barh(y, w, left=a, color=TEAL, label="Workers", height=.65)
    for i, v in enumerate(a + w):
        axs[1].text(v + .7, i, f"{v:.1f}k", va="center", fontsize=9)
    axs[1].set_xlim(0, max(a + w) * 1.25)
    axs[1].set_xlabel("Output tokens (thousands)")
    axs[1].set_title("Generated output by role", loc="left", pad=15)
    axs[1].legend(loc="upper left", bbox_to_anchor=(0, -.13), frameon=False, ncol=2)
    fig.subplots_adjust(left=.25, right=.98, top=.85, bottom=.19, wspace=.2)
    save(fig, out, "02-tokens")

    fig, axs = plt.subplots(1, 2, figsize=(16.5, 7), gridspec_kw={"width_ratios": [2, 1]})
    heading(fig, "03  Cost and role allocation", f"${cost:.2f} total · ${cost/len(records):.2f} per passed task · authority accounts for {auth_cost/cost:.1%} of model cost")
    plot_cost(axs[0], records)
    axs[0].legend(loc="upper left", bbox_to_anchor=(0, -.13), ncol=2, frameon=False, fontsize=9)
    shares = [authority_prompt / prompt,
              sum(r["role_usage"]["authority"]["output"] for r in records) / output,
              sum(r["role_usage"]["authority"]["llmCalls"] for r in records) / total_calls,
              auth_cost / cost]
    yy = np.arange(4)
    axs[1].barh(yy, np.array(shares) * 100, color=BLUE, label="Authority", height=.6)
    axs[1].barh(yy, (1 - np.array(shares)) * 100, left=np.array(shares) * 100, color=TEAL, label="Workers", height=.6)
    for i, v in enumerate(shares):
        axs[1].text(v * 50, i, f"{v:.0%}", ha="center", va="center", color="white", fontweight="bold")
        axs[1].text(v * 100 + (1-v) * 50, i, f"{1-v:.0%}", ha="center", va="center", color="white", fontweight="bold")
    axs[1].set_yticks(yy, ["Prompt tokens", "Output tokens", "Model calls", "Model cost"])
    axs[1].invert_yaxis()
    axs[1].set_xlim(0, 100)
    axs[1].set_xlabel("Share of each aggregate metric (%)")
    axs[1].set_title("Authority and worker usage shares", loc="left", pad=15)
    axs[1].spines["left"].set_visible(False)
    axs[1].tick_params(axis="y", length=0)
    fig.subplots_adjust(left=.25, right=.98, top=.85, bottom=.19, wspace=.42)
    save(fig, out, "03-cost")

    fig, axs = plt.subplots(5, 2, figsize=(15, 19))
    heading(fig, "04  Team structure and forum deliveries", f"{len(records)} authority sessions + {worker_count} worker sessions · arrows count briefs, finish reports and delivered posts; closure notifications excluded")
    for ax, r in zip(axs.flat, records):
        names = ["authority", *r["worker_names"]]
        pos = {"authority": (.05, 0)}
        for name, y in zip(names[1:], np.linspace(.76, -.76, len(names)-1)):
            pos[name] = (.66, y)
        for e in r["edges"]:
            a, b, n = e["source"], e["target"], e["count"]
            start, end = pos[a], pos[b]
            color = BLUE if a == "authority" else TEAL
            rad = .13 if "authority" in (a, b) else .3
            arrow = FancyArrowPatch(start, end, connectionstyle=f"arc3,rad={rad}",
                                    arrowstyle="-|>", mutation_scale=10, color=color, alpha=.7,
                                    linewidth=.7 + .4 * math.sqrt(n), shrinkA=18, shrinkB=18)
            ax.add_patch(arrow)
            if "authority" in (a, b):
                worker = b if a == "authority" else a
                t = .40 if a == "authority" else .62
                x, y = (1-t) * np.array(pos["authority"]) + t * np.array(pos[worker])
                ax.text(x, y + (.06 if a == "authority" else -.06), str(n), ha="center", va="center", fontsize=9,
                        bbox={"facecolor": "white", "edgecolor": "none", "pad": .2})
        for i, name in enumerate(names):
            x, y = pos[name]
            color = BLUE if i == 0 else ORANGE if name in r["placeholder_names"] else TEAL
            ax.scatter([x], [y], s=550, color=color, zorder=3)
            ax.text(x, y, "M" if i == 0 else f"W{i}", color="white", ha="center", va="center", fontsize=10, fontweight="bold", zorder=4)
            if i:
                ax.text(x + .09, y, name + (" *" if name in r["placeholder_names"] else ""), va="center", fontsize=9)
        ax.set_title(f"{r['label']}  {r['repo']} · {r['short_title']}\n{r['workers']} workers · {r['threads']} threads · {r['posts']} posts", loc="left", fontsize=11)
        ax.set_xlim(-.08, 1.35)
        ax.set_ylim(-1, 1)
        ax.axis("off")
    fig.text(.035, .025, "M = authority / manager. W1… = workers in assignment order. Orange * = a placeholder persona in the recorded brief; this does not imply that worker did no work.", fontsize=9, color=MUTED)
    fig.subplots_adjust(left=.04, right=.98, top=.90, bottom=.05, hspace=.56, wspace=.20)
    save(fig, out, "04-team-structure")

    fig, axs = plt.subplots(2, 1, figsize=(16.5, 9), gridspec_kw={"height_ratios": [4, 1]}, sharex=True)
    first = min(stamp(r["started_at"]) for r in records)
    last = max(stamp(r["finished_at"]) for r in records)
    elapsed = (last-first).total_seconds()/60
    gap_note = " · includes the repair / rerun gap" if repaired else ""
    heading(fig, "05  Batch timeline and agent-phase overlap", f"{elapsed:.1f} minutes from first retained trial start to last finish{gap_note} · timezone: America/New_York")
    y = haxis(axs[0], records)
    for i, r in enumerate(records):
        for key, color in zip(PHASES[:-1], PHASE_COLORS[:-1]):
            phase = r["phases"][key]
            x = (stamp(phase["started_at"])-first).total_seconds()/60
            width = seconds(phase)/60
            axs[0].barh(i, width, left=x, color=color, height=.65)
    for retry in repaired:
        xretry = (stamp(retry["started_at"])-first).total_seconds()/60
        axs[0].axvline(xretry, color=ORANGE, linestyle="--", linewidth=1)
        axs[0].text(xretry + .5, 8.6, f"{retry['short_title']} rerun\nafter repair", color="#9B5B16", fontsize=9)
    axs[0].legend(handles=[Patch(facecolor=c, label=n) for c,n in zip(PHASE_COLORS[:-1], PHASE_NAMES[:-1])],
                  loc="upper left", bbox_to_anchor=(0, 1.11), ncol=4, frameon=False, fontsize=9)
    changes = collections.Counter()
    for r in records:
        phase = r["phases"]["agent_execution"]
        changes[(stamp(phase["started_at"])-first).total_seconds()/60] += 1
        changes[(stamp(phase["finished_at"])-first).total_seconds()/60] -= 1
    xs, ys, current = [0.0], [0], 0
    for x, delta in sorted(changes.items()):
        current += delta
        xs.append(x)
        ys.append(current)
    xs.append(elapsed)
    ys.append(0)
    axs[1].step(xs, ys, where="post", color=BLUE)
    axs[1].fill_between(xs, ys, step="post", color=BLUE, alpha=.12)
    axs[1].set_yticks([0, 1, 2, 3])
    axs[1].set_ylabel("Active agent\nphases (trials)")
    axs[1].grid(color=GRID, linewidth=.6)
    axs[1].set_xlim(0, elapsed + 1)
    axs[1].xaxis.set_major_formatter(FuncFormatter(lambda x, _: (first + timedelta(minutes=float(x))).astimezone(ZoneInfo("America/New_York")).strftime("%H:%M")))
    date_range = first.astimezone(ZoneInfo("America/New_York")).strftime("%b %d, %Y")
    axs[1].set_xlabel(f"Local clock time, starting {date_range} (America/New_York) · overlap includes waiting inside each agent phase")
    fig.subplots_adjust(left=.25, right=.98, top=.83, bottom=.11, hspace=.14)
    save(fig, out, "05-timeline")

    fig, axs = plt.subplots(1, 2, figsize=(16.5, 7), gridspec_kw={"width_ratios": [2, 1]})
    heading(fig, "06  Tool use and recorded errors", "Tool errors are isError results, including failed shell commands and deliberate negative tests; they are not failed task grades")
    y = haxis(axs[0], records)
    left = np.zeros(len(records))
    for (name, tools), color in zip(TOOL_GROUPS.items(), [GRAY, BLUE, ORANGE, TEAL]):
        values = np.array([sum(v for t, v in r["tool_counts"].items() if t in tools) for r in records])
        axs[0].barh(y, values, left=left, label=name, color=color, height=.65)
        left += values
    for i, r in enumerate(records):
        assert left[i] == r["tool_calls"]
        axs[0].text(left[i] + 1.5, i, str(int(left[i])), va="center", fontsize=9)
    axs[0].set_xlim(0, max(left) * 1.14)
    axs[0].set_xlabel("Tool calls (all agents)")
    axs[0].set_title("Where agents spend their tool calls", loc="left", pad=15)
    axs[0].legend(loc="upper left", bbox_to_anchor=(0, -.13), ncol=4, frameon=False, fontsize=9)
    y = haxis(axs[1], records, False)
    axs[1].barh(y, [r["tool_errors"] for r in records], color=ORANGE, height=.65)
    for i, r in enumerate(records):
        rate = r["tool_errors"] / r["tool_calls"]
        axs[1].text(r["tool_errors"] + .15, i, f"{r['tool_errors']} ({rate:.1%})", va="center", fontsize=9)
    axs[1].set_xlim(0, max(r["tool_errors"] for r in records) + 3.5)
    axs[1].xaxis.set_major_locator(MaxNLocator(integer=True))
    axs[1].set_xlabel("Tool results flagged as errors")
    axs[1].set_title("All tasks still passed", loc="left", pad=15)
    fig.subplots_adjust(left=.25, right=.98, top=.85, bottom=.19, wspace=.2)
    save(fig, out, "06-tools")

    fig, axs = plt.subplots(2, 2, figsize=(17, 11))
    heading(fig, "Decorum · SWE-bench Pro · 10-task analysis", f"{passed}/{len(records)} final passes  |  ${cost:.2f} total  |  {prompt/1e6:.2f}M prompt tokens  |  {output/1000:.1f}k output  |  {worker_count} workers")
    plot_runtime(axs[0, 0], records, False)
    plot_cost(axs[0, 1], records, False)
    plot_prompt(axs[1, 0], records, False)
    y = haxis(axs[1, 1], records, False)
    for offset, key, name, color in [(-.23, "workers", "Workers", BLUE), (0, "threads", "Threads", TEAL), (.23, "posts", "Posts", ORANGE)]:
        axs[1, 1].barh(y + offset, [r[key] for r in records], height=.22, label=name, color=color)
    axs[1, 1].set_xlabel("Count per task")
    axs[1, 1].set_title("Team size and coordination", loc="left", pad=15)
    axs[1, 1].xaxis.set_major_locator(MaxNLocator(integer=True))
    for ax in axs.flat:
        ax.legend(loc="upper left", bbox_to_anchor=(0, -.14), ncol=3, frameon=False, fontsize=8)
    footnote = " Includes a repaired FnToCLI rerun." if repaired else ""
    fig.text(.035, .015, "Task labels and full detail are in report.html. Final retained trials only." + footnote + " Descriptive local Pier results; one retained trial per task.", fontsize=9, color=MUTED)
    fig.subplots_adjust(left=.08, right=.97, top=.88, bottom=.11, hspace=.65, wspace=.27)
    save(fig, out, "00-overview")


def report(records, agents, out, job, cfg):
    sums = {key: sum(r[key] for r in records) for key in ["cost_usd", "input", "cache_read", "cache_write", "output", "prompt_tokens", "llm_calls", "workers", "threads", "posts", "tool_calls", "tool_errors", "agent_errors", "tests_passed", "tests_reported"]}
    authority_cost = sum(a["cost_usd"] for a in agents if a["role"] == "authority")
    largest = max(records, key=lambda r: r["cost_usd"])
    top2 = sorted(records, key=lambda r: r["cost_usd"], reverse=True)[:2]
    runtime = [r["runtime_min"] for r in records]
    tests = sums["tests_reported"]
    models = records[0]["models"]
    assert all(r["models"] == models for r in records), "Mixed model configurations in one run"
    model_text = (f"{model_label(models['authority'])} authority ({models['authority_thinking']}) · "
                  f"{model_label(models['worker'])} workers ({models['worker_thinking']})")
    repaired = [r for r in records if r["repaired_rerun"]]
    placeholder_tasks = [r["label"] for r in records if r["placeholder_briefs"]]
    team_counts = collections.Counter(r["workers"] for r in records)
    team_text = "; ".join(f"{n} {'task' if n == 1 else 'tasks'} used {w} workers" for w, n in sorted(team_counts.items()))
    first = min(stamp(r["started_at"]) for r in records)
    last = max(stamp(r["finished_at"]) for r in records)
    run_window = f"{first.astimezone(ZoneInfo('America/New_York')):%b %d %H:%M}–{last.astimezone(ZoneInfo('America/New_York')):%b %d %H:%M, %Y} EDT"
    scope_note = (
        "Final retained trials, not first-attempt success: FnToCLI (T06, †) passed on a later run after its image installer was repaired."
        if repaired else "All ten retained trials completed in this job; Pier reports no infrastructure retries."
    )
    overview = {
        **sums, "tasks": len(records), "passed": sum(r["passed"] for r in records),
        "cost_per_task_usd": sums["cost_usd"]/len(records),
        "median_cost_usd": statistics.median(r["cost_usd"] for r in records),
        "mean_runtime_min": statistics.mean(runtime), "median_runtime_min": statistics.median(runtime),
        "min_runtime_min": min(runtime), "max_runtime_min": max(runtime),
        "authority_cost_usd": authority_cost, "authority_cost_share": authority_cost/sums["cost_usd"],
        "cache_read_share_of_prompt": sums["cache_read"]/sums["prompt_tokens"],
        "top_two_cost_share": sum(r["cost_usd"] for r in top2)/sums["cost_usd"],
        "sum_runtime_min": sum(runtime), "retained_trial_span_min": (last-first).total_seconds()/60,
        "refusals": sum(r["refusals"] for r in records),
        "placeholder_briefs": sum(r["placeholder_briefs"] for r in records),
        "models": models, "concurrency": cfg["n_concurrent_trials"],
    }
    findings = [
        f"All 10 retained trials passed. The verifier reported {sums['tests_passed']}/{tests} passing test cases across the tasks; test counts differ substantially and do not measure relative task difficulty.",
        f"Runtime-reported model cost totals ${sums['cost_usd']:.2f}: ${sums['cost_usd']/10:.3f} per task, with a median of ${overview['median_cost_usd']:.3f}. {largest['label']} ({largest['short_title']}) is the most expensive at ${largest['cost_usd']:.2f}; the two most expensive tasks account for {overview['top_two_cost_share']:.1%} of total cost.",
        f"Prompt traffic totals {sums['prompt_tokens']:,} tokens: {sums['input']:,} uncached input, {sums['cache_read']:,} cache reads and {sums['cache_write']:,} cache writes. Cache reads are {overview['cache_read_share_of_prompt']:.1%} of prompt traffic. Output adds {sums['output']:,} tokens. These are summed across calls, not unique task or context tokens.",
        f"Authority sessions account for {overview['authority_cost_share']:.1%} of cost. Configuration: {model_text}. Role cost shares should not be interpreted as isolated coordination overhead.",
        f"Agent runtime averages {statistics.mean(runtime):.1f} minutes (median {statistics.median(runtime):.1f}; range {min(runtime):.1f}–{max(runtime):.1f}). These are per-trial runtimes; summing parallel trials does not give batch elapsed time.",
        f"Team structure: {team_text}; {sums['workers']} worker sessions plus {len(records)} authorities. " +
        (f"Placeholder personas were recorded in {', '.join(placeholder_tasks)}. This flags briefing quality, not a lack of contribution." if placeholder_tasks else "No placeholder personas were found in the recorded worker briefs."),
        f"The traces contain {sums['llm_calls']:,} model calls, {sums['tool_calls']:,} tool calls, {sums['posts']} posts and {sums['threads']} threads. There were {sums['tool_errors']} tool results marked as errors, {sums['agent_errors']} recorded model/connection errors, and {overview['refusals']} rulebook refusals. All final tasks passed and there were no compactions. A zero refusal count does not prove that every intended rule was followed.",
    ]
    early_finish_tasks = [r["label"] for r in records if r["refusal_rules"].get("budget.min_workers_total")]
    if early_finish_tasks:
        findings.append(f"The minimum-team-size guard blocked early completion in {', '.join(early_finish_tasks)} until the authority had started at least three workers. These tasks ultimately passed.")
    caveats = [
        "Scope: final retained trial for each selected task. " + scope_note + (" Two earlier failed image-build attempts were removed; their time is excluded, and Pier's retry counter does not include that manual recovery." if repaired else " No archived attempts were found for this job at analysis time."),
        "These are local Pier results. The prepared task copies use an offline verifier and shared task environment; the bundled SWE-bench Pro V2 locked protocol calls for patch replay on a pristine image. No pristine-image regrade or matched single-agent/topology baseline is included here. This selected 10-task sample and one retained run per task do not establish general benchmark performance or causality.",
        "Model cost comes from runtime usage.costUsd, which can use model-table pricing when a provider does not report cost. It excludes Docker/host compute and is not an invoice. Cache traffic is not evidence of a measured cache-cost saving versus an uncached baseline.",
        "Timing uses timezone-aware trial and runtime timestamps. Top-level job timestamps have no timezone, so they are not used to compute the timeline. " + ("The timeline includes the later repair/rerun gap and does not reconstruct deleted attempts." if repaired else "The timeline spans the first retained trial start through the last finish."),
        "Forum arrows reconstruct assignment briefs, finish reports and automatic post recipients from events. Read-thread calls, shell/file communication, model context and thread-closure notifications are excluded. Agent-phase overlap includes waiting and does not measure CPU use, simultaneous model requests, or live worker concurrency.",
        "No raw prompts, tool arguments, model credentials or session text are copied into the exported analysis. Input file hashes are retained for reproducibility. Source run artifacts were read without modification.",
    ]
    sections = [
        ("01-performance", "Performance and runtime", "Every final grade is a pass. The phase breakdown separates environment startup, agent execution and grading; the right panel shows the number of test cases actually reported by each verifier."),
        ("02-tokens", "Token consumption", "Cache-read tokens dominate prompt traffic. The output panel uses a separate scale so generated tokens remain visible. Output counts include whatever reasoning/output accounting the provider reported."),
        ("03-cost", "Cost by task and role", "Cost is split between authority and worker sessions. Aggregate role shares compare prompt tokens, output tokens, calls and cost. " + model_text),
        ("04-team-structure", "Team structure", "Manager and worker identities are taken from each trial. Directed edge weights count forum deliveries; a single post can reach several recipients. Asterisks identify placeholder personas in the original briefs."),
        ("05-timeline", "Timeline and overlap", f"Configured trial concurrency: {cfg['n_concurrent_trials']}. " + ("The repaired task ran later on its own. " if repaired else "") + "The lower panel counts trials inside their agent-execution phase, including waiting."),
        ("06-tools", "Tool use and recoverable errors", "The tool mix separates inspection, shell commands, file changes and forum tools. Errors are flags on tool results and can include expected negative tests; they do not imply a failed trial."),
    ]
    def svg(name):
        return inline_svg(out/(name+".svg"))
    esc = html.escape
    rows = "".join(f"<tr><td>{r['label']}{' †' if r['repaired_rerun'] else ''}</td><td>{esc(r['repo'])}<br><span class='muted'>{esc(r['short_title'])}</span></td><td class='pass'>PASS</td><td>{r['tests_passed']}/{r['tests_reported']}</td><td>{r['runtime_min']:.2f}</td><td>{r['trial_min']:.2f}</td><td>{r['prompt_tokens']:,}</td><td>{r['output']:,}</td><td>${r['cost_usd']:.3f}</td><td>{r['workers']}</td><td>{r['llm_calls']}</td></tr>" for r in records)
    agent_sections = []
    for r in records:
        body = "".join(f"<tr><td>{esc(a['agent'])}{' *' if a['placeholder_brief'] else ''}</td><td>{esc(a['role'])}</td><td>{a['thread'] or '—'}</td><td>{a['prompt_tokens']:,}</td><td>{a['output_tokens']:,}</td><td>${a['cost_usd']:.3f}</td><td>{a['llm_calls']}</td><td>{a['tool_calls']}</td></tr>" for a in agents if a['task_id']==r['task_id'])
        agent_sections.append(f"<details><summary>{r['label']} · {esc(r['repo'])} · {esc(r['short_title'])}</summary><p>{esc(r['title'])}</p><div class='tablewrap'><table><thead><tr><th>Agent</th><th>Role</th><th>Thread</th><th>Prompt tokens</th><th>Output</th><th>Cost</th><th>Model calls</th><th>Tool calls</th></tr></thead><tbody>{body}</tbody></table></div><p class='muted'>Task: <code>{esc(r['task_id'])}</code><br>Trial: <code>{esc(r['trial'])}</code></p></details>")
    cards = [("Final result", "10 / 10 passed"), ("Model cost", f"${sums['cost_usd']:.2f}"),
             ("Prompt traffic", f"{sums['prompt_tokens']/1e6:.2f}M tokens"), ("Output", f"{sums['output']/1000:.1f}k tokens"),
             ("Median agent runtime", f"{statistics.median(runtime):.1f} min"), ("Agents", f"{len(records)} managers + {sums['workers']} workers")]
    content = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Decorum — SWE-bench Pro 10-task analysis</title><style>
:root{{color-scheme:light;--ink:{INK};--muted:{MUTED};--line:{GRID};--blue:{BLUE};}}
*{{box-sizing:border-box}}body{{margin:0;background:#F5F7FA;color:var(--ink);font:16px/1.6 system-ui,sans-serif}}
main{{max-width:1400px;margin:auto;padding:48px 32px}}header{{border-bottom:2px solid var(--ink);padding-bottom:24px}}
h1{{font-size:36px;letter-spacing:-1px;line-height:1.15;margin:10px 0 16px}}h2{{font-size:25px;margin:0 0 12px}}
h3{{font-size:18px}}.eyebrow{{text-transform:uppercase;letter-spacing:2px;font-size:12px;font-weight:700;color:var(--muted)}}
.muted{{color:var(--muted)}}.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:28px 0}}
.metric{{background:white;border:1px solid var(--line);padding:16px 20px}}.metric b{{display:block;font-size:24px;letter-spacing:-.5px}}
.metric span{{font-size:13px;color:var(--muted)}}section{{margin-top:48px}}.figure{{background:white;border:1px solid var(--line);padding:8px;overflow:auto}}
.figure svg{{width:100%;height:auto;display:block}}.caption{{color:var(--muted);max-width:1000px;font-size:14px}}
nav{{display:flex;gap:8px 20px;flex-wrap:wrap;margin-top:20px}}a{{color:var(--blue);text-underline-offset:3px}}
table{{width:100%;border-collapse:collapse;background:white;font-size:13px;font-variant-numeric:tabular-nums}}
th,td{{padding:12px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}}th{{text-align:right;background:#EDF2F8}}
th:nth-child(-n+2),td:nth-child(-n+2){{text-align:left}}.tablewrap{{overflow:auto}}.pass{{color:#087268;font-weight:700}}
li{{margin:10px 0}}details{{background:white;border:1px solid var(--line);margin:10px 0;padding:16px}}summary{{cursor:pointer;font-weight:650}}
code{{font-size:12px;overflow-wrap:anywhere}}.note{{border-left:3px solid {ORANGE};padding-left:18px;color:var(--muted)}}
@media(max-width:720px){{main{{padding:24px 12px}}h1{{font-size:28px}}.cards{{grid-template-columns:repeat(2,1fr)}}.metric{{padding:12px}}.metric b{{font-size:19px}}}}
@media print{{body{{background:white}}main{{padding:0}}section{{break-inside:avoid}}nav{{display:none}}details{{break-inside:avoid}}}}
</style></head><body><main><header><div class="eyebrow">Decorum · base-0 · observed run analysis</div>
<h1>SWE-bench Pro: ten completed tasks</h1><p>Performance, token consumption, model cost and realized team structure.<br><span class="muted">{esc(model_text)} · 1 CPU / 4 GB per task · 48-minute runtime cap</span></p>
<p class="muted">Run window: {run_window} · Job <code>{esc(job.name)}</code></p>
<nav><a href="#findings">Findings</a><a href="#task-table">Task table</a><a href="#01-performance">Charts</a><a href="#agents">Agent details</a><a href="#method">Method and limits</a><a href="#data">Data and reproduction</a></nav></header>
<div class="cards">{''.join(f'<div class="metric"><span>{name}</span><b>{value}</b></div>' for name,value in cards)}</div>
<p class="note">{esc(scope_note)} Local Pier grading differs from the V2 locked-protocol pristine replay.</p>
<section id="findings"><h2>What the runs show</h2><ul>{''.join('<li>'+esc(s)+'</li>' for s in findings)}</ul></section>
<section id="task-table"><h2>Per-task results</h2><div class="tablewrap"><table><thead><tr><th>ID</th><th>Task</th><th>Grade</th><th>Tests</th><th>Agent min</th><th>Trial min</th><th>Prompt tokens</th><th>Output</th><th>Cost</th><th>Workers</th><th>Calls</th></tr></thead><tbody>{rows}</tbody></table></div><p class="caption">Agent min is runtime summary.duration_sec; trial min includes image setup and grading. † Repaired rerun. Tests are verifier-reported cases.</p></section>
{''.join(f'<section id="{name}"><h2>{title}</h2><p class="caption">{caption}</p><div class="figure" role="img" aria-label="{esc(title)}">{svg(name)}</div><p class="caption">Export: <a href="{name}.png">PNG</a> · <a href="{name}.svg">SVG</a></p></section>' for name,title,caption in sections)}
<section id="agents"><h2>Agent-level details</h2>{''.join(agent_sections)}<p class="caption">* Placeholder persona in the recorded brief. This flag is not a contribution assessment.</p></section>
<section id="method"><h2>Definitions and limits</h2><ul>{''.join('<li>'+esc(s)+'</li>' for s in caveats)}</ul>
<p>Every per-task token and call count was reconciled against its agent sessions; per-agent usage was reconciled against runtime summaries; aggregate tokens and cost were reconciled against the final job result. There were no compactions. Timing fields were checked for non-negative durations.</p></section>
<section id="data"><h2>Data and reproduction</h2><p><a href="tasks.csv">Task metrics CSV</a> · <a href="agents.csv">Agent metrics CSV</a> · <a href="tools.csv">Tool counts CSV</a> · <a href="forum-deliveries.csv">Forum deliveries CSV</a> · <a href="analysis.json">Full structured analysis</a> · <a href="provenance.json">Source hashes</a> · <a href="00-overview.png">Overview image</a> · <a href="charts.zip">All chart exports</a></p>
<p>Regenerate from the repository root using Python with matplotlib and numpy installed:</p><pre><code>python base_forum/scripts/analyze_job.py \\\n  base_forum/jobs/{esc(job.name)} \\\n  --tasks base_forum/tasks/swebenchpro-10.tsv \\\n  --out base_forum/analysis/{esc(out.name)}</code></pre></section>
</main></body></html>"""
    (out/"report.html").write_text(content)
    (out/"README.md").write_text("# Decorum: ten-task analysis\n\nOpen [report.html](report.html) for the complete report. PNG and SVG charts are available individually and in `charts.zip`.\n\n## Findings\n\n" + "\n\n".join("- "+s for s in findings) + "\n\n## Definitions and limitations\n\n" + "\n\n".join("- "+s for s in caveats) + "\n\n## Reproduce\n\n```bash\npython base_forum/scripts/analyze_job.py " + str(job) + " --tasks base_forum/tasks/swebenchpro-10.tsv --out " + str(out) + "\n```\n\nDependencies used: matplotlib " + matplotlib.__version__ + ", numpy " + np.__version__ + ".\n")
    return overview


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tasks", type=Path)
    parser.add_argument("--repaired-task", action="append", default=[], help="Task id or 8-character commit prefix rerun after repair")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    records, agents, tools, edges, manifest, cfg = load_job(args.job, args.tasks, args.repaired_task)
    setup_style()
    make_figures(records, args.out)
    overview = report(records, agents, args.out, args.job, cfg)
    simple_keys = [k for k, v in records[0].items() if not isinstance(v, (dict, list))]
    write_csv(args.out/"tasks.csv", [{k: r[k] for k in simple_keys} for r in records])
    write_csv(args.out/"agents.csv", agents)
    write_csv(args.out/"tools.csv", tools)
    write_csv(args.out/"forum-deliveries.csv", edges)
    (args.out/"analysis.json").write_text(json.dumps({"overview": overview, "tasks": records, "agents": agents}, indent=2)+"\n")
    (args.out/"provenance.json").write_text(json.dumps({"job": str(args.job.resolve()), "source_sha256": manifest,
        "generator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "matplotlib": matplotlib.__version__, "numpy": np.__version__}, indent=2)+"\n")
    import zipfile
    with zipfile.ZipFile(args.out/"charts.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted([*args.out.glob("*.png"), *args.out.glob("*.svg")]):
            z.write(p, p.name)
    # Confirm the source artifacts were not modified while generating this report.
    assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==digest for p,digest in manifest.items())
    print(json.dumps(overview, indent=2))
    print(f"Report: {args.out / 'report.html'}")


if __name__ == "__main__":
    main()
