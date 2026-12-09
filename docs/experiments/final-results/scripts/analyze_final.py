"""Final TEST comparison (30 tasks, GPT-6 Luna low/low, 4 passes, Prime): five conditions.

  forum         Forum base-1             phase 1 jobs  decorum-phase1-jobs/test30-low-forum-p{1,2,3,4}[-rerun*]
  vote          Majority vote            phase 1 jobs  decorum-phase1-jobs/test30-low-vote-p{1,2,3,4}[-rerun*]
  peer-review   Peer review              phase 1 jobs  decorum-phase1-jobs/test30-low-peer-review-p{1,2,3,4}[-rerun*]
  rules-evolved Evolved rules (c001)     p1-2: rules-arm-explore-20261202-064150-finalists/test/c001/pass-{1,2}/jobs/attempt-1[-retry-N]
                                         p3-4: clean-p34-evolved-c001/pass-{3,4}/jobs/attempt-1[-retry-N]
  prompt-base   Lead + subagents (base)  p1-2: prompt-arm-explore-20261202-085054-finalists/test/c000/pass-{1,2}/jobs/attempt-1[-retry-N]
                                         p3-4: clean-p34-lead-c000/pass-{3,4}/jobs/attempt-1[-retry-N]

Passes 1-2 ran on 2026-12-02, passes 3-4 on 2026-12-09, each on the exact original kernel (checked per job from
config.json; the script stops on any mismatch). The p1-2 rules/prompt roots are the durable copies in
decorum-phase1-jobs (`diff -rq` against the Evolver run folders is empty).

Same trial reading as phase 1's dataset_selection/scripts/analyze_test_baselines.py: its trial_row / wilson /
bootstrap_rate are imported unchanged (reward: regrade > verifier > result; a grader RESULT: FAILED with no tests counts
0). One graded trial per (task, condition, pass): a valid one if any; among valid ones the latest rerun/retry in job
order. A (task, pass) cell with no valid trial (unfinished or infra-failed) is missing, not a failure.

Statistics (4 passes are correlated within a task, so the task is the unit):
  - pooled solve rate: Wilson (trials) and task-clustered bootstrap (headline) intervals;
  - pass@k: unbiased estimator 1 - C(n-c,k)/C(n,k) per task (n valid passes, c solved), mean over tasks. pass@2 is
    also given for each of the 6 pass pairs (its mean equals the estimator when every cell is present); pass@4 is
    "solved in any of the 4 passes" (reach). A task with fewer valid passes than k uses k = n (solved in any);
  - pass agreement: share of tasks unanimous over the 4 passes, and mean agreement over the 6 pass pairs;
  - paired A vs B, PRIMARY: per-task difference of the A and B pass means (30 values), bootstrap CI over tasks,
    exact sign-flip p; Holm over the 3 planned comparisons (evolved rules vs each phase 1 baseline). SECONDARY: exact
    McNemar on matched (task, pass) pairs (120). Anti-conservative, because the passes of a task are correlated;
  - pass-block drift per condition: per-task mean(p3, p4) - mean(p1, p2), bootstrap CI and exact sign-flip p,
    plus Cochran's Q over the 4 passes (tasks with all 4 valid).

Writes into results/final_results/: final_results.json, final_results.md, final_trials.csv, final_trials_all.csv.
"""
import glob
import itertools
import json
import math
import os
import pathlib
import random
import sys
from fractions import Fraction

import pandas as pd

P1 = pathlib.Path("/Users/tawab/Projects/decorum/dataset_selection")
sys.path.insert(0, str(P1 / "scripts"))
from analyze_test_baselines import trial_row, wilson, bootstrap_rate  # noqa: E402

OUT = pathlib.Path("/Users/tawab/Projects/decorum/results/final_results")
P1_JOBS = "/Users/tawab/Projects/decorum-phase1-jobs"
ROOTS = {
    "rules-evolved": {1: f"{P1_JOBS}/rules-arm-explore-20261202-064150-finalists/test/c001",
                      2: f"{P1_JOBS}/rules-arm-explore-20261202-064150-finalists/test/c001",
                      3: f"{P1_JOBS}/clean-p34-evolved-c001", 4: f"{P1_JOBS}/clean-p34-evolved-c001"},
    "prompt-base": {1: f"{P1_JOBS}/prompt-arm-explore-20261202-085054-finalists/test/c000",
                    2: f"{P1_JOBS}/prompt-arm-explore-20261202-085054-finalists/test/c000",
                    3: f"{P1_JOBS}/clean-p34-lead-c000", 4: f"{P1_JOBS}/clean-p34-lead-c000"},
}
CONDITIONS = {"forum": "Forum base-1", "vote": "Majority vote", "peer-review": "Peer review",
              "rules-evolved": "Evolved rules (c001)", "prompt-base": "Lead + subagents (base)"}
PASSES = (1, 2, 3, 4)
BLOCKS = {"p12": (1, 2), "p34": (3, 4)}
PLANNED = ("forum", "vote", "peer-review")  # evolved rules vs each phase 1 baseline
# What every job of a condition must record in config.json (prefixes of the sha256 values)
EXPECT = {c: {"kernel": "e577c38e", "version": "c81d7398", "runtime": "8d6e781e", "mode": c} for c in ("forum", "vote", "peer-review")}
EXPECT["rules-evolved"] = {"kernel": "e577c38e", "version": "8f61f264", "runtime": "b756e102", "mode": "forum"}
EXPECT["prompt-base"] = {"kernel": "575132d1", "version": "ed1e8294", "runtime": "1f22a202", "mode": "lead"}
N_BOOT = 10000


def jobs_for(cond, ps):
    """Job folders of one condition and pass in order: the original first, then its reruns / retries (nested reruns
    such as -p3-rerun2-rerun1 sort after -p3-rerun2)."""
    if cond in ("forum", "vote", "peer-review"):
        base = f"{P1_JOBS}/test30-low-{cond}-p{ps}"
        return [base] + sorted(glob.glob(base + "-rerun*"))
    base = f"{ROOTS[cond][ps]}/pass-{ps}/jobs/attempt-1"
    return [base] + sorted(glob.glob(base + "-retry-*"))


def provenance(cond, ps, job):
    c = json.load(open(f"{job}/config.json"))
    d, k = c.get("decorum") or {}, c["agents"][0]["kwargs"]
    rec = {"condition": cond, "pass": ps, "job": job, "created_at": d.get("created_at"),
           "kernel": c.get("kernel_sha256", "")[:8], "version": c.get("version_sha256", "")[:8],
           "runtime": c.get("runtime_sha256", "")[:8], "mode": d.get("mode"), "model": c["agents"][0].get("model_name"),
           "worker_model": k.get("worker_model"), "thinking": [k.get("authority_thinking"), k.get("worker_thinking")],
           "budget_usd": str(k.get("budget_usd")), "dataset": k.get("dataset"), "rule_mode": d.get("rule_mode")}
    want = {**EXPECT[cond], "model": "openai/gpt-6-luna", "worker_model": "openai/gpt-6-luna", "thinking": ["low", "low"],
            "budget_usd": "3", "dataset": "test-30@aa11aa013c98", "rule_mode": "enforce"}
    rec["problems"] = [f"{f}={rec[f]!r} (want {v!r})" for f, v in want.items() if rec[f] != v]
    return rec


def trial_extra(t):
    """From summary.json: member slots listed but never started (no session folder), and whether the plan.acceptance
    rule (the evolved rule) refused a plan submission at least once."""
    try:
        s = json.load(open(f"{t}/agent/decorum/summary.json"))
    except Exception:
        return {"unstarted_slots": None, "acceptance_refused": None}
    sess = set(os.listdir(f"{t}/agent/decorum/sessions")) if os.path.isdir(f"{t}/agent/decorum/sessions") else set()
    mem = [m.get("name") for m in (s.get("members") or []) if isinstance(m, dict)]
    hook = (((s.get("rules") or {}).get("plan.acceptance") or {}).get("by_hook") or {}).get("plan.submit") or {}
    return {"unstarted_slots": sum(1 for m in mem if m not in sess) if s.get("mode") == "forum" else 0,
            "acceptance_refused": (hook.get("refuse") or 0) >= 1 if hook else None}


def nan_to_none(o):
    """Strict JSON: NaN (pandas' missing value) becomes null."""
    if isinstance(o, dict):
        return {k: nan_to_none(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [nan_to_none(v) for v in o]
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        o = o.item()  # numpy scalar
    return None if isinstance(o, float) and o != o else o


def paired_p(ca, cb):
    """Mean per-task difference of pass means and its exact sign-flip p; ca, cb: task -> {pass: reward}."""
    dd = [Fraction(sum(ca[i].values()), len(ca[i])) - Fraction(sum(cb[i].values()), len(cb[i])) for i in ca if i in cb and ca[i] and cb[i]]
    return float(sum(dd)) / len(dd), signflip_exact(dd)


def mcnemar(a_only, b_only):
    nd = a_only + b_only
    return min(1.0, 2 * sum(math.comb(nd, i) for i in range(0, min(a_only, b_only) + 1)) / 2 ** nd) if nd else 1.0


def signflip_exact(diffs):
    """Exact two-sided sign-flip p of the mean of per-task differences: the full 2^n null distribution, by convolution
    over exact fractions (diffs are differences of pass means, so they are rationals)."""
    d = [Fraction(x).limit_denominator(1000) for x in diffs]
    obs = abs(sum(d))
    if obs == 0:
        return 1.0
    dist = {Fraction(0): 1}
    for x in d:
        if x == 0:
            continue
        nd = {}
        for s, cnt in dist.items():
            nd[s + x] = nd.get(s + x, 0) + cnt
            nd[s - x] = nd.get(s - x, 0) + cnt
        dist = nd
    tot = sum(dist.values())
    return sum(cnt for s, cnt in dist.items() if abs(s) >= obs) / tot


def boot_mean(vals, n_iter=N_BOOT, seed=11):
    """Bootstrap 95% interval of a mean over tasks."""
    rng = random.Random(seed)
    if not vals:
        return (None, None)
    out = sorted(sum(vals[rng.randrange(len(vals))] for _ in vals) / len(vals) for _ in range(n_iter))
    return (out[int(0.025 * n_iter)], out[int(0.975 * n_iter) - 1])


def holm(pvals):
    """Holm step-down adjusted p values; pvals: name -> p."""
    order, running, out = sorted(pvals.items(), key=lambda kv: kv[1]), 0.0, {}
    for i, (name, p) in enumerate(order):
        running = max(running, min(1.0, (len(order) - i) * p))
        out[name] = running
    return out


def chi2_sf_df3(x):
    return math.erfc(math.sqrt(x / 2)) + math.sqrt(2 * x / math.pi) * math.exp(-x / 2) if x > 0 else 1.0


def cochran_q(mat):
    """Cochran's Q over k passes; mat: list of per-task lists of 0/1, all of length k (k = 4 here, df = 3)."""
    k, n = len(mat[0]) if mat else 0, len(mat)
    if k != 4 or not n:
        return {"Q": None, "p": None, "tasks": n}
    cols = [sum(r[j] for r in mat) for j in range(k)]
    rows = [sum(r) for r in mat]
    den = k * sum(rows) - sum(r * r for r in rows)
    q = (k - 1) * (k * sum(c * c for c in cols) - sum(rows) ** 2) / den if den else 0.0
    return {"Q": q, "p": chi2_sf_df3(q) if den else 1.0, "tasks": n}


def pass_at_k(n, c, k):
    """Unbiased pass@k from n valid passes with c solved. A task with fewer than k valid passes uses k = n (solved in
    any of its passes), so pass@4 here equals "solved in any pass" for every task."""
    k = min(k, n)
    return None if n == 0 else 1 - math.comb(n - c, k) / math.comb(n, k)


def main():
    rows, prov, unfinished = [], [], []
    for cond in CONDITIONS:
        for ps in PASSES:
            for order, job in enumerate(jobs_for(cond, ps)):
                if not os.path.isdir(job):
                    continue
                prov.append(provenance(cond, ps, job))
                for t in sorted(glob.glob(f"{job}/*__*")):
                    r = trial_row(t)
                    if not r:
                        unfinished.append({"condition": cond, "pass": ps, "trial_dir": t})
                        continue
                    name = os.path.basename(job) if cond in ("forum", "vote", "peer-review") else \
                        f"{cond}-p{ps}" + ("" if order == 0 else "-" + os.path.basename(job).replace("attempt-1-", ""))
                    rows.append({**r, "condition": cond, "pass": ps, "order": order, "job": name, "trial_dir": t})
    bad = [p for p in prov if p["problems"]]
    if bad:
        for p in bad:
            print("PROVENANCE MISMATCH", p["job"], p["problems"], file=sys.stderr)
        sys.exit("stopping: a job does not match its condition's kernel / version / runtime / settings")

    attempts = pd.DataFrame(rows)
    df = attempts.sort_values(["instance_id", "condition", "pass", "valid", "order"], ascending=[True, True, True, False, False])
    df = df.drop_duplicates(["instance_id", "condition", "pass"], keep="first").reset_index(drop=True)
    split = pd.read_csv(P1 / "data/split70.csv").set_index("instance_id")
    test_ids = sorted(split[split.split == "test"].index)
    df = df.join(split[["cls", "repo", "language"]], on="instance_id")
    attempts.to_csv(OUT / "final_trials_all.csv", index=False)
    df.to_csv(OUT / "final_trials.csv", index=False)

    # per (condition, task) -> {pass: reward} over valid trials
    V = df[df.valid]
    cell = {cond: {iid: {} for iid in test_ids} for cond in CONDITIONS}
    for c_, i_, p_, r_ in zip(V.condition, V.instance_id, V["pass"], V.reward):
        cell[c_][i_][int(p_)] = int(r_)
    cls = {iid: split.loc[iid, "cls"] for iid in test_ids}

    summary, drift = {}, {}
    for cond in CONDITIONS:
        g, v = df[df.condition == cond], V[V.condition == cond]
        k, n = int(v.reward.sum()), len(v)
        p, lo, hi = wilson(k, n)
        per_pass = {}
        for ps in PASSES:
            gp = v[v["pass"] == ps]
            pp = wilson(int(gp.reward.sum()), len(gp))
            per_pass[ps] = {"n": len(gp), "solved": int(gp.reward.sum()), "rate": pp[0], "lo": pp[1], "hi": pp[2]}
        per_block = {}
        for b, bp in BLOCKS.items():
            gb = v[v["pass"].isin(bp)]
            any_b = {iid: max(c[q] for q in bp if q in c) for iid, c in cell[cond].items() if any(q in c for q in bp)}
            per_block[b] = {"n": len(gb), "solved": int(gb.reward.sum()), "rate": float(gb.reward.mean()) if len(gb) else None,
                            "cost_per_trial": float(g[g["pass"].isin(bp)].cost.mean()), "agents_mean": float(gb.agents.mean()),
                            "calls_mean": float(gb.calls.mean()), "dur_median_min": float(gb.dur_min.median()),
                            "any_solved": sum(any_b.values()), "any_tasks": len(any_b)}
        by_cls = {c: {"n": len(x), "solved": int(x.reward.sum()), "rate": float(x.reward.mean())} for c, x in v.groupby("cls")}
        tc = cell[cond]
        nc = {iid: (len(c), sum(c.values())) for iid, c in tc.items() if c}
        hist = {f"{s}/{n_}": sum(1 for x in nc.values() if x == (n_, s)) for n_ in range(1, 5) for s in range(n_ + 1)}
        hist = {kk: vv for kk, vv in hist.items() if vv}

        def pak(kk, ids=None):
            vals = [pass_at_k(n_, c_, kk) for iid, (n_, c_) in nc.items() if ids is None or iid in ids]
            vals = [x for x in vals if x is not None]
            return (sum(vals) / len(vals) if vals else None), vals
        pk = {}
        for kk in PASSES:
            rate, vals = pak(kk)
            blo, bhi = boot_mean(vals, seed=17 + kk)
            pk[kk] = {"rate": rate, "tasks": len(vals), "boot_lo": blo, "boot_hi": bhi,
                      "by_class": {c: {"rate": pak(kk, {i for i in nc if cls[i] == c})[0],
                                       "tasks": len(pak(kk, {i for i in nc if cls[i] == c})[1])} for c in ("hard", "medium")}}
        pairs = {}
        for a, b in itertools.combinations(PASSES, 2):
            both = [(c[a], c[b]) for c in tc.values() if a in c and b in c]
            pairs[f"{a}-{b}"] = {"tasks": len(both), "pass_at_2": sum(max(x) for x in both) / len(both) if both else None,
                                 "agree": sum(x[0] == x[1] for x in both) / len(both) if both else None}
        p2pairs = [x["pass_at_2"] for x in pairs.values() if x["pass_at_2"] is not None]
        anyp = {iid: max(c.values()) for iid, c in tc.items() if c}
        full = {iid: c for iid, c in tc.items() if len(c) == len(PASSES)}
        p4 = wilson(sum(anyp.values()), len(anyp))
        unanimous = sum(len(set(c.values())) == 1 for c in full.values())
        allc = attempts[attempts.condition == cond]
        orig, reruns = allc[allc.order == 0], allc[allc.order > 0]
        boot = bootstrap_rate(v, N_BOOT)
        ext = pd.DataFrame([{**trial_extra(t), "pass": ps} for t, ps in zip(v.trial_dir, v["pass"])])
        slots = {bk: {"trials": int((ext["pass"].isin(bp)).sum()),
                      "trials_with_unstarted": int((ext[ext["pass"].isin(bp)].unstarted_slots.fillna(0) > 0).sum()),
                      "acceptance_refused": int((ext[ext["pass"].isin(bp)].acceptance_refused == True).sum())}  # noqa: E712
                 for bk, bp in {**BLOCKS, "all": PASSES}.items()}
        missing = [{"instance_id": iid, "pass": ps} for iid in test_ids for ps in PASSES if ps not in tc[iid]]
        summary[cond] = {
            "label": CONDITIONS[cond], "trials": len(g), "valid": n, "infra": len(g) - n, "solved": k,
            "expected_cells": len(test_ids) * len(PASSES), "missing_cells": missing,
            "rate": p, "lo": lo, "hi": hi, "boot_lo": boot[0], "boot_hi": boot[1], "per_pass": per_pass, "per_block": per_block,
            "by_class": by_cls, "task_hist": hist,
            "pass_at_k": pk,
            "pass_at_2": {**pk[2], "pairs_mean": sum(p2pairs) / len(p2pairs) if p2pairs else None,
                          "pairs_min": min(p2pairs) if p2pairs else None, "pairs_max": max(p2pairs) if p2pairs else None},
            "pass_at_4": {"tasks": len(anyp), "tasks_all_4": len(full), "solved": sum(anyp.values()), "rate": p4[0], "lo": p4[1], "hi": p4[2],
                          "by_class": {c: {"tasks": sum(1 for i in anyp if cls[i] == c), "solved": sum(s for i, s in anyp.items() if cls[i] == c),
                                           "rate": (sum(s for i, s in anyp.items() if cls[i] == c) / max(1, sum(1 for i in anyp if cls[i] == c)))}
                                       for c in ("hard", "medium")}},
            "pass_pairs": pairs,
            "pass_agreement": {"unanimous": unanimous / len(full) if full else None, "unanimous_tasks": unanimous, "tasks_all_4": len(full),
                               "pairwise_mean": (sum(x["agree"] for x in pairs.values() if x["agree"] is not None) /
                                                 max(1, sum(x["agree"] is not None for x in pairs.values()))),
                               "pair_1_2": pairs["1-2"]["agree"]},
            "cost_per_trial": g.cost.mean(), "cost_total": g.cost.sum(), "cost_per_solve": (g.cost.sum() / k) if k else None,
            "cost_all_attempts": float(allc.cost.fillna(0).sum()),
            "cost_per_solve_incl_failed": (float(allc.cost.fillna(0).sum()) / k) if k else None,
            "dur_median_min": v.dur_min.median(), "dur_p90_min": v.dur_min.quantile(0.9),
            "calls_mean": v.calls.mean(), "agents_mean": v.agents.mean(), "sandbox_h": g.sandbox_h.sum(),
            "agents_started_mean": float((v.agents.values - ext.unstarted_slots.fillna(0).values).mean()) if n else None,
            "trial_checks": slots,
            "infra_original": int((~orig.valid).sum()), "reruns": len(reruns), "reruns_valid": int(reruns.valid.sum()),
            "infra_by_pass": {ps: {"infra_original": int((~orig[orig["pass"] == ps].valid).sum()),
                                   "reruns": int((reruns["pass"] == ps).sum()),
                                   "reruns_valid": int(reruns[reruns["pass"] == ps].valid.sum())} for ps in PASSES},
            "ends": g.end.fillna("none").value_counts().to_dict(),
        }
        # pass-block drift: passes 3-4 (2026-12-09) minus passes 1-2 (2026-12-02), per task
        dd = {}
        for iid, c in tc.items():
            a, b = [c[q] for q in BLOCKS["p12"] if q in c], [c[q] for q in BLOCKS["p34"] if q in c]
            if a and b:
                dd[iid] = Fraction(sum(b), len(b)) - Fraction(sum(a), len(a))
        vals = [float(x) for x in dd.values()]
        dlo, dhi = boot_mean(vals, seed=23)
        drift[cond] = {"tasks": len(dd), "p12_rate": per_block["p12"]["rate"], "p34_rate": per_block["p34"]["rate"],
                       "diff": sum(vals) / len(vals) if vals else None, "diff_lo": dlo, "diff_hi": dhi,
                       "signflip_p": signflip_exact(list(dd.values())),
                       "tasks_up": sum(x > 0 for x in vals), "tasks_down": sum(x < 0 for x in vals),
                       "cochran_q": cochran_q([[c[q] for q in PASSES] for c in full.values()])}

    med = pd.read_csv(P1 / "data/baseline_medium_trials.csv").set_index("instance_id")
    scr = pd.read_csv(P1 / "data/screen.csv").set_index("instance_id")
    tasks = []
    for iid in test_ids:
        row = {"instance_id": iid, "cls": cls[iid], "repo": split.loc[iid, "repo"]}
        for cond in CONDITIONS:
            c = cell[cond][iid]
            row[cond] = [sum(c.values()), len(c)]
            row[cond + "_passes"] = [c.get(ps) for ps in PASSES]
        row["forum_maxhigh"] = [int(scr.loc[iid, "solved"]), int(scr.loc[iid, "valid_n"])] if iid in scr.index else None
        row["forum_medium"] = [int(med.loc[iid, "reward"]), 1] if iid in med.index and med.loc[iid, "valid"] else None
        tasks.append(row)

    # paired comparisons, oriented so the new conditions come first (A - B > 0 means A solved more)
    paired = {}
    PAIRS = [("rules-evolved", "forum"), ("rules-evolved", "vote"), ("rules-evolved", "peer-review"),
             ("rules-evolved", "prompt-base"), ("prompt-base", "forum"), ("prompt-base", "vote"),
             ("prompt-base", "peer-review"), ("forum", "vote"), ("forum", "peer-review"), ("vote", "peer-review")]
    for a, b in PAIRS:
        # primary: per-task difference of pass means
        dd = {iid: Fraction(sum(cell[a][iid].values()), len(cell[a][iid])) - Fraction(sum(cell[b][iid].values()), len(cell[b][iid]))
              for iid in test_ids if cell[a][iid] and cell[b][iid]}
        vals = [float(x) for x in dd.values()]
        dlo, dhi = boot_mean(vals, seed=11)
        # secondary: matched (task, pass) pairs
        j = [(cell[a][iid][ps], cell[b][iid][ps]) for iid in test_ids for ps in PASSES if ps in cell[a][iid] and ps in cell[b][iid]]
        ao, bo = sum(x == (1, 0) for x in j), sum(x == (0, 1) for x in j)
        paired[f"{a}|{b}"] = {"a": a, "b": b, "tasks": len(dd), "diff": sum(vals) / len(vals), "diff_lo": dlo, "diff_hi": dhi,
                              "signflip_p": signflip_exact(list(dd.values())),
                              "tasks_a_better": sum(x > 0 for x in vals), "tasks_b_better": sum(x < 0 for x in vals),
                              "tasks_tied": sum(x == 0 for x in vals),
                              "pairs": len(j), "a_only": ao, "b_only": bo, "both": sum(x == (1, 1) for x in j),
                              "neither": sum(x == (0, 0) for x in j), "diff_matched": (sum(x[0] - x[1] for x in j) / len(j)) if j else None,
                              "mcnemar_exact_p": mcnemar(ao, bo)}
    hp = holm({o: paired[f"rules-evolved|{o}"]["signflip_p"] for o in PLANNED})
    hm = holm({o: paired[f"rules-evolved|{o}"]["mcnemar_exact_p"] for o in PLANNED})
    for o in PLANNED:
        paired[f"rules-evolved|{o}"]["holm_p_planned3"] = hp[o]
        paired[f"rules-evolved|{o}"]["holm_mcnemar_planned3"] = hm[o]

    # every (condition, pass, task) with an infra-failed attempt: the attempts in job order and the trial kept
    replacements = []
    for (cond, ps, iid), x in attempts.groupby(["condition", "pass", "instance_id"]):
        if (~x.valid).any():
            x = x.sort_values("order")
            kept = df[(df.condition == cond) & (df["pass"] == ps) & (df.instance_id == iid)].iloc[0]
            replacements.append({"condition": cond, "pass": int(ps), "instance_id": iid,
                                 "attempts": [{"job": j, "valid": bool(v_), "reward": r_, "infra": i_, "end": e_}
                                              for j, v_, r_, i_, e_ in zip(x.job, x.valid, x.reward, x.infra, x.end)],
                                 "kept_job": kept.job, "kept_valid": bool(kept.valid), "kept_reward": kept.reward})
    # sensitivity 1: keep the discarded infra originals' grades (where they have one) instead of the replacements
    orig_cell = {c: {i: dict(v) for i, v in cell[c].items()} for c in CONDITIONS}
    for r in replacements:
        r0 = r["attempts"][0]["reward"]
        if r0 is not None and r0 == r0:
            orig_cell[r["condition"]][r["instance_id"]][r["pass"]] = int(r0)
    sens = {"solved": {c: {"reported": sum(sum(v.values()) for v in cell[c].values()),
                           "with_originals": sum(sum(v.values()) for v in orig_cell[c].values())} for c in CONDITIONS},
            "planned": {}}
    # sensitivity 2: fragility of the planned comparisons (one trial flipped against evolved rules; one task dropped)
    fragility = {}
    for o in PLANNED:
        A, B = cell["rules-evolved"], cell[o]
        d0, p0 = paired_p(orig_cell["rules-evolved"], orig_cell[o])
        sens["planned"][o] = {"diff": d0, "signflip_p": p0}
        flips = []
        for iid in test_ids:
            for q, r in A[iid].items():
                if r == 1:
                    flips.append(paired_p({**A, iid: {**A[iid], q: 0}}, B)[1])
            for q, r in B[iid].items():
                if r == 0:
                    flips.append(paired_p(A, {**B, iid: {**B[iid], q: 1}})[1])
        loo = sorted(((paired_p({k: v for k, v in A.items() if k != iid}, {k: v for k, v in B.items() if k != iid})[1], iid)
                      for iid in test_ids), reverse=True)
        fragility[o] = {"single_flips": len(flips), "flips_p_over_05": sum(x > 0.05 for x in flips), "flips_max_p": max(flips),
                        "flips_min_p": min(flips), "drop_one_max_p": loo[0][0], "drop_one_max_task": loo[0][1],
                        "drop_one_p_over_05": sum(x > 0.05 for x, _ in loo)}
    out = {"passes": list(PASSES), "replacements": replacements, "sensitivity_originals": sens, "fragility": fragility, "dates": {"p12": "2026-12-02", "p34": "2026-12-09"},
           "summary": summary, "drift": drift, "tasks": tasks, "paired": paired,
           "provenance": prov, "unfinished_trials": unfinished,
           "sources": {c: [j for ps in PASSES for j in jobs_for(c, ps) if os.path.isdir(j)] for c in CONDITIONS}}
    (OUT / "final_results.json").write_text(json.dumps(nan_to_none(out), indent=1, default=float, allow_nan=False))

    f = lambda x, d=0: "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{d}f}"
    pc = lambda x, d=0: "-" if x is None else f"{100 * x:.{d}f}%"
    L = ["# Final TEST comparison (30 tasks, GPT-6 Luna low/low, 4 passes, Prime Intellect)\n",
         "Passes 1–2 ran on 2026-12-02, passes 3–4 on 2026-12-09, each on the original kernel. Pooled rate: solved / valid "
         "trials over all passes. pass@2 (est.): unbiased estimate from the 4 passes, with the range over the 6 pass pairs. "
         "pass@4: solved in any pass. Agreement: tasks with the same outcome in all 4 passes / mean over the 6 pass pairs.\n",
         "| condition | valid/cells | solved | solve rate (Wilson 95%) | task bootstrap 95% | p1 | p2 | p3 | p4 | pass@2 (est.) [pair range] | pass@4 | hard | medium | $/trial | $/solve | time median (p90) | calls | agents | agreement 4/4 · pairwise |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for cond in CONDITIONS:
        s, pp = summary[cond], summary[cond]["per_pass"]
        p2, p4_, ag = s["pass_at_2"], s["pass_at_4"], s["pass_agreement"]
        L.append(f"| {s['label']} | {s['valid']}/{s['expected_cells']} | {s['solved']} | {f(100*s['rate'],1)}% ({f(100*s['lo'])}–{f(100*s['hi'])}) | "
                 f"{f(100*s['boot_lo'])}–{f(100*s['boot_hi'])} | " + " | ".join(f"{pp[ps]['solved']}/{pp[ps]['n']}" for ps in PASSES) + " | "
                 f"{pc(p2['rate'],1)} [{pc(p2['pairs_min'])}–{pc(p2['pairs_max'])}] | {p4_['solved']}/{p4_['tasks']} ({pc(p4_['rate'],1)}) | "
                 f"{pc(s['by_class']['hard']['rate'])} | {pc(s['by_class']['medium']['rate'])} | "
                 f"${f(s['cost_per_trial'],3)} | ${f(s['cost_per_solve'],3)} | {f(s['dur_median_min'],1)} ({f(s['dur_p90_min'],1)}) min | "
                 f"{f(s['calls_mean'])} | {f(s['agents_mean'],1)} | {pc(ag['unanimous'])} ({ag['unanimous_tasks']}/{ag['tasks_all_4']}) · {pc(ag['pairwise_mean'])} |")
    L += ["", "valid/cells counts valid graded trials against the 120 expected (task, pass) cells; a cell without a valid trial is missing.",
          "", "## pass@k by task class (unbiased estimate from 4 passes, mean over tasks; pass@1 equals the pooled rate when every cell is present)\n",
          "| condition | pass@1 | pass@2 | pass@3 | pass@4 | hard pass@2 | hard pass@4 | medium pass@2 | medium pass@4 | tasks by solves out of 4 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for cond in CONDITIONS:
        s, pk = summary[cond], summary[cond]["pass_at_k"]
        L.append(f"| {s['label']} | " + " | ".join(pc(pk[kk]["rate"], 1) for kk in PASSES) + " | "
                 + " | ".join(pc(pk[kk]["by_class"][c]["rate"]) for c in ("hard", "medium") for kk in (2, 4)) + " | "
                 + ", ".join(f"{kk}: {vv}" for kk, vv in sorted(s["task_hist"].items(), key=lambda kv: (kv[0].split('/')[1], kv[0]))) + " |")
    L += ["", "## Paired comparisons\n",
          "Primary: per-task difference of the pass means (one value per task, 30 tasks), task bootstrap 95% interval, exact "
          "sign-flip p, Holm over the 3 planned comparisons (evolved rules vs each phase 1 baseline). Secondary: exact McNemar "
          "on matched (task, pass index) pairs, 120 pairs. It treats the 4 passes of a task as independent, which they are not, "
          "so it overstates significance.\n",
          "| A vs B | tasks | A − B (points) | 95% interval | tasks A better / B better / tied | sign-flip p | Holm p (3 planned) | pairs | A only | B only | both | neither | McNemar p (secondary) |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for v in paired.values():
        L.append(f"| {CONDITIONS[v['a']]} vs {CONDITIONS[v['b']]} | {v['tasks']} | {100*v['diff']:+.1f} | {100*v['diff_lo']:+.1f} to {100*v['diff_hi']:+.1f} | "
                 f"{v['tasks_a_better']} / {v['tasks_b_better']} / {v['tasks_tied']} | {v['signflip_p']:.4f} | "
                 + (f"{v['holm_p_planned3']:.4f}" if "holm_p_planned3" in v else "–")
                 + f" | {v['pairs']} | {v['a_only']} | {v['b_only']} | {v['both']} | {v['neither']} | {v['mcnemar_exact_p']:.4f} |")
    L += ["", "## Pass-block drift (passes 3–4 on 2026-12-09 minus passes 1–2 on 2026-12-02)\n",
          "Per task: mean(p3, p4) − mean(p1, p2); task bootstrap 95% interval; exact sign-flip p. Cochran's Q: do the 4 passes "
          "share one solve rate (tasks with all 4 passes valid, df 3)?\n",
          "| condition | p1–2 rate | p3–4 rate | p1–2 pass@2 | p3–4 pass@2 | change (points) | 95% interval | tasks up / down | sign-flip p | Cochran's Q (p) |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for cond in CONDITIONS:
        d, b = drift[cond], summary[cond]["per_block"]
        q = d["cochran_q"]
        L.append(f"| {CONDITIONS[cond]} | {b['p12']['solved']}/{b['p12']['n']} ({pc(b['p12']['rate'],1)}) | {b['p34']['solved']}/{b['p34']['n']} ({pc(b['p34']['rate'],1)}) | "
                 f"{b['p12']['any_solved']}/{b['p12']['any_tasks']} | {b['p34']['any_solved']}/{b['p34']['any_tasks']} | "
                 f"{100*d['diff']:+.1f} | {100*d['diff_lo']:+.1f} to {100*d['diff_hi']:+.1f} | {d['tasks_up']} / {d['tasks_down']} | {d['signflip_p']:.3f} | "
                 f"{f(q['Q'],2)} ({f(q['p'],3)}, {q['tasks']} tasks) |")
    L += ["", "Process measures by pass block (valid trials; cost over graded trials):\n",
          "| condition | $/trial p1–2 → p3–4 | agents p1–2 → p3–4 | calls p1–2 → p3–4 | median min p1–2 → p3–4 |", "|---|---|---|---|---|"]
    for cond in CONDITIONS:
        b1, b2 = summary[cond]["per_block"]["p12"], summary[cond]["per_block"]["p34"]
        L.append(f"| {CONDITIONS[cond]} | ${b1['cost_per_trial']:.3f} → ${b2['cost_per_trial']:.3f} | {b1['agents_mean']:.2f} → {b2['agents_mean']:.2f} | "
                 f"{b1['calls_mean']:.0f} → {b2['calls_mean']:.0f} | {b1['dur_median_min']:.1f} → {b2['dur_median_min']:.1f} |")
    L += ["", "## Infra failures and missing cells\n",
          "| condition | infra originals p1 / p2 / p3 / p4 | reruns valid / run | missing (task, pass) cells |", "|---|---|---|---|"]
    for cond in CONDITIONS:
        s = summary[cond]
        ib = s["infra_by_pass"]
        miss = ", ".join(f"{m['instance_id'].replace('instance_', '')[:28]} p{m['pass']}" for m in s["missing_cells"]) or "none"
        L.append(f"| {s['label']} | " + " / ".join(str(ib[ps]["infra_original"]) for ps in PASSES)
                 + f" | {s['reruns_valid']} / {s['reruns']} | {miss} |")
    L += ["", f"Unfinished trial folders (no result.json yet): {len(unfinished)}.",
          "", "## Provenance (config.json of every job; checked against the expected kernel / version / runtime prefixes)\n",
          "| condition | passes | jobs | kernel | version | runtime | mode | created |", "|---|---|---|---|---|---|---|---|"]
    for cond in CONDITIONS:
        for b, bp in BLOCKS.items():
            pr = [p for p in prov if p["condition"] == cond and p["pass"] in bp]
            u = lambda fld: ", ".join(sorted({str(p[fld]) for p in pr}))
            L.append(f"| {CONDITIONS[cond]} | {bp[0]}–{bp[1]} | {len(pr)} | {u('kernel')} | {u('version')} | {u('runtime')} | {u('mode')} | "
                     f"{', '.join(sorted({(p['created_at'] or '')[:10] for p in pr}))} |")
    (OUT / "final_results.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
