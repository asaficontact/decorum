"""Render results/final_results/final_results.json into a self-contained HTML page (final-results.html) and README.md.

Adapted from phase 1's dataset_selection/scripts/build_report.py (same sections and charts), five conditions, 4 passes.
Every number in the narrative (the "In short" list, the notes and the caveats) is computed here from the JSON, so the
page, README.md, final_results.md and final_results.json stay consistent after a rebuild."""
import json
import pathlib
import re

out = pathlib.Path("/Users/tawab/Projects/decorum/results/final_results")
data = json.loads((out / "final_results.json").read_text())
S, P, DR = data["summary"], data["paired"], data["drift"]
ORDER = ["forum", "vote", "peer-review", "rules-evolved", "prompt-base"]
BASE = ("forum", "vote", "peer-review")
L = {k: S[k]["label"] for k in ORDER}
LOW = {"forum": "forum base-1", "vote": "majority vote", "peer-review": "peer review",
       "rules-evolved": "evolved rules", "prompt-base": "lead + subagents"}


def pc(x, d=0):
    return "–" if x is None else f"{100 * x:.{d}f}%"


def pts(x):
    return "–" if x is None else ("+" if x >= 0 else "−") + f"{abs(100 * x):.1f}"


def pv(x):
    return "–" if x is None else ("< 0.001" if x < 0.001 else f"{x:.3f}")


def peq(x):
    return "p < 0.001" if x is not None and x < 0.001 else f"p = {pv(x)}"


def pair(a, b):
    return P[f"{a}|{b}"]


def pair_txt(a, b, holm=True):
    v = pair(a, b)
    h = f", Holm {peq(v['holm_p_planned3'])}" if holm and "holm_p_planned3" in v else ""
    return f"{pts(v['diff'])} points (95% CI {pts(v['diff_lo'])} to {pts(v['diff_hi'])}; {peq(v['signflip_p'])}{h})"


def narrative():
    ev, fo, le = S["rules-evolved"], S["forum"], S["prompt-base"]
    total_valid = sum(S[k]["valid"] for k in ORDER)
    total_cells = sum(S[k]["expected_cells"] for k in ORDER)
    missing = [(k, m) for k in ORDER for m in S[k]["missing_cells"]]
    best = max(ORDER, key=lambda k: S[k]["rate"])
    sig = [o for o in BASE if pair("rules-evolved", o)["holm_p_planned3"] < 0.05]
    nsig = [o for o in BASE if o not in sig]
    near = [o for o in sig if pair("rules-evolved", o)["holm_p_planned3"] > 0.04]
    names = lambda ks: " and ".join(LOW[k] for k in ks) if len(ks) <= 2 else ", ".join(LOW[k] for k in ks[:-1]) + " and " + LOW[ks[-1]]
    spread = {k: (max(p["rate"] for p in S[k]["per_pass"].values()) - min(p["rate"] for p in S[k]["per_pass"].values())) for k in ORDER}
    bspread = [spread[k] for k in BASE]
    una = {k: S[k]["pass_agreement"]["unanimous"] for k in ORDER}
    pw = {k: S[k]["pass_agreement"]["pairwise_mean"] for k in ORDER}
    h4 = {k: S[k]["task_hist"].get("4/4", 0) for k in ORDER}
    ef = pair("rules-evolved", "forum")
    lf = pair("prompt-base", "forum")
    med2 = [S[k]["pass_at_k"]["2"]["by_class"]["medium"]["rate"] for k in ORDER]
    med4 = [S[k]["pass_at_4"]["by_class"]["medium"]["rate"] for k in ORDER]
    drift_sig = [k for k in ORDER if DR[k]["signflip_p"] < 0.05]
    dmax = max(ORDER, key=lambda k: abs(DR[k]["diff"]))
    reps = data["replacements"]
    rep_by = {k: [r for r in reps if r["condition"] == k] for k in ORDER}
    flips = [r for r in reps if r["kept_valid"] and r["attempts"][0]["reward"] is not None and r["attempts"][0]["reward"] == r["attempts"][0]["reward"]
             and r["attempts"][0]["reward"] != r["kept_reward"]]
    up = [r for r in flips if r["kept_reward"] == 1]
    down = [r for r in flips if r["kept_reward"] == 0]
    tc = ev["trial_checks"]
    FR, SO = data["fragility"], data["sensitivity_originals"]
    bad_attempts = [a for r in reps for a in r["attempts"] if not a["valid"]]
    reasons = sorted({a["infra"] or "none" for a in bad_attempts})
    n_timeout = sum(a["end"] == "model_call_timeout" for a in bad_attempts)

    def frag_txt(o):
        f, so = FR[o], SO["planned"][o]
        one = ("any" if f["flips_p_over_05"] == f["single_flips"] else f"{f['flips_p_over_05']} of the {f['single_flips']}")
        return (f"Against {LOW[o]} the result is fragile: {one} single trial going the other way (one of evolved rules' solves becoming a failure, "
                f"or one of {LOW[o]}'s failures becoming a solve; {f['single_flips']} such flips) moves p above 0.05 (up to {pv(f['flips_max_p'])}), and dropping "
                f"one task can give {peq(f['drop_one_max_p'])}. Keeping the discarded infra originals' grades instead of their reruns gives "
                f"{pts(so['diff'])} points, {peq(so['signflip_p'])}.")

    n = {}
    n["subtitle"] = (f"30 held-out tasks (15 HARD-51, 15 medium), GPT-6 Luna at low reasoning for every agent, 4 passes per condition "
                     f"({total_valid} of {total_cells} (task, pass) cells graded; passes 1–2 on 2026-12-02, passes 3–4 on 2026-12-09, each on the "
                     "system's original kernel), run on Prime Intellect with the same grading and per-trial limits. Three phase 1 baselines "
                     "(forum base-1, majority vote, peer review), the Evolver's winning rules version (c001), and the lead + subagents system at its base version.")
    short = [f"**{L[best]}** have the highest solve rate: {pc(S[best]['rate'], 1)} pooled over 4 passes ({S[best]['solved']}/{S[best]['valid']} trials; "
             f"task-bootstrap 95% CI {pc(S[best]['boot_lo'])}–{pc(S[best]['boot_hi'])})." if best == "rules-evolved" else
             f"**{L[best]}** has the highest solve rate: {pc(S[best]['rate'], 1)}."]
    if sig:
        short.append(f"Per-task paired test (primary): evolved rules beat {names(sig)} after the Holm correction over the three planned comparisons"
                     + (f" ({'; '.join(LOW[o] + ' ' + pair_txt('rules-evolved', o) for o in sig)})." if sig else ".")
                     + "".join(" " + frag_txt(o) for o in near))
    if nsig:
        short.append(f"Against {names(nsig)} the gain is not significant after Holm ({'; '.join(LOW[o] + ' ' + pair_txt('rules-evolved', o) for o in nsig)}).")
    short.append(f"Against lead + subagents the gain is {pair_txt('rules-evolved', 'prompt-base', False)}, "
                 + ("not significant." if pair("rules-evolved", "prompt-base")["signflip_p"] >= 0.05 else "significant without a multiple-comparison correction."))
    short.append(f"The gain is mostly reliability, not reach: evolved rules solve a task in all 4 passes on {h4['rules-evolved']} of 30 tasks against "
                 f"{h4['forum']} for forum base-1, and agree with themselves across all 4 passes on {pc(una['rules-evolved'])} of tasks "
                 f"(forum {pc(una['forum'])}). Reach is about the same: pass@4 {ev['pass_at_4']['solved']}/{ev['pass_at_4']['tasks']} against "
                 f"{fo['pass_at_4']['solved']}/{fo['pass_at_4']['tasks']}, and pass@2 (est.) {pc(ev['pass_at_2']['rate'])} against {pc(fo['pass_at_2']['rate'])}.")
    short.append(f"Lead + subagents is about as accurate as forum base-1 ({pair_txt('prompt-base', 'forum', False)}) at "
                 f"{le['cost_per_trial'] / fo['cost_per_trial']:.0%} of its cost per trial and {le['dur_median_min'] / fo['dur_median_min']:.0%} of its median time.")
    qmin = min(ORDER, key=lambda k: DR[k]["cochran_q"]["p"])
    widest = min(min(DR[k]["diff_lo"] for k in ORDER), -max(DR[k]["diff_hi"] for k in ORDER))
    short.append(("No significant drift between the two pass blocks a week apart" if not drift_sig else
                  f"Drift between the pass blocks is significant for {names(drift_sig)}")
                 + f": the largest change from passes 1–2 to 3–4 is {LOW[dmax]} {pts(DR[dmax]['diff'])} points ({peq(DR[dmax]['signflip_p'])}; "
                 f"95% CI {pts(DR[dmax]['diff_lo'])} to {pts(DR[dmax]['diff_hi'])}), and the smallest Cochran's Q p is {pv(DR[qmin]['cochran_q']['p'])} ({LOW[qmin]}). "
                 f"With 30 tasks the test has little power: it could miss changes of up to about {abs(widest) * 100:.0f} points.")
    if missing:
        short.append("Not yet complete: " + ", ".join(f"{LOW[k]} {m['instance_id'].replace('instance_', '')[:30]} pass {m['pass']}" for k, m in missing)
                     + " has no valid trial and is left out (a missing cell, not a failure).")
    n["short"] = short

    n["sumnote"] = ("Valid / cells: valid graded trials out of the 120 (task, pass) cells. pass@2 (est.): unbiased estimate from the 4 passes; in brackets "
                    "the lowest and highest of the 6 pass pairs. Same in 4/4: tasks with the same outcome in all 4 passes. Pairwise agreement: mean over the 6 pass pairs "
                    f"(the old 2-pass number is the pair 1–2: {', '.join(LOW[k] + ' ' + pc(S[k]['pass_agreement']['pair_1_2']) for k in ORDER)}). "
                    f"Infra reruns: originals the kernel marked infra-invalid (infra reason: {', '.join(reasons)} for all {len(bad_attempts)}; {n_timeout} of them ended in "
                    f"a model-call timeout) were rerun and the rerun replaced them; {sum(S[k]['reruns_valid'] for k in ORDER)} of {sum(S[k]['reruns'] for k in ORDER)} reruns were valid"
                    + ("" if sum(S[k]['reruns_valid'] for k in ORDER) == sum(S[k]['reruns'] for k in ORDER) else ", and the invalid one was rerun again") + ".")
    power = (f"No condition changed its solve rate significantly between the blocks, but the test has little power (for {LOW[dmax]} the 95% CI runs "
             f"from {pts(DR[dmax]['diff_lo'])} to {pts(DR[dmax]['diff_hi'])} points; Cochran's Q {peq(DR[qmin]['cochran_q']['p'])} for {LOW[qmin]}); ")
    n["driftnote"] = (f"Cost, agents and time compare the same blocks. {power if not drift_sig else ''}"
                      f"process measures moved more for lead + subagents (agents {le['per_block']['p12']['agents_mean']:.1f} → {le['per_block']['p34']['agents_mean']:.1f}, "
                      f"${le['per_block']['p12']['cost_per_trial']:.3f} → ${le['per_block']['p34']['cost_per_trial']:.3f} per trial) and evolved rules "
                      f"(median {ev['per_block']['p12']['dur_median_min']:.1f} → {ev['per_block']['p34']['dur_median_min']:.1f} minutes) than for the baselines.")

    cav = []
    cav.append("**What is compared.** Majority vote runs 5 coders and an aggregator; peer review runs creators, reviewers and revisers (6 per layer) and an aggregator; "
               "the forum runs a manager with 3 to 6 members under the base-1 rules. **Evolved rules (c001)** is the same forum with the rules version the Evolver chose: "
               "one change that keeps the issue's acceptance clauses in the manager's first task handoff, with a bounded check before the plan is submitted. "
               "**Lead + subagents (base)** is the prompt arm's system, a lead agent that delegates to subagents, at its unchanged base version (its Evolver run accepted "
               "no candidate, so there is no evolved version to test). Every condition used the same model and reasoning level, tasks, grader and limits (48 minutes and $3 "
               "per trial). Forum base-1, majority vote, peer review and evolved rules run on the same locked kernel (e577c38e); lead + subagents runs on its own kernel "
               "(575132d1) from the prompt arm. Passes 3–4 were run from fresh checkouts with the same kernel, version, runtime and runner hashes as passes 1–2; every job's recorded hashes were checked.")
    cav.append("**How c001 was chosen.** 10 Evolver rounds on the 20 training tasks (3 candidates accepted: c001, c004, c007); all three accepted candidates (the protocol "
               "takes up to 3, by training score) ran twice on the 20 validation tasks (c001 31/40, c004 30/40, c007 27/40); only the winner ran on TEST. The proposer never "
               "saw validation or TEST tasks, so TEST is held out. The runner-up c004 was also run on TEST afterwards as a labelled robustness check, 2 passes only "
               "(49/60, the same as c001 on its first 2 passes); it is not used for any choice and is not in these charts.")
    cav.append("**Pooled, pass@2 and pass@4.** Pooled is solved trials over valid trials across the 4 passes (expected single-run accuracy). pass@2 is the unbiased "
               "estimate 1 − C(4−c, 2)/C(4, 2) per task (c = passes solved), averaged over tasks; it equals the mean over the 6 pass pairs and is comparable to the "
               "published 2-pass numbers. pass@4 counts a task solved if any of its 4 passes solved it (reach). The 2-pass report's \"pass@2\" was \"solved in either "
               "of passes 1–2\": " + ", ".join(f"{LOW[k]} {S[k]['per_block']['p12']['any_solved']}/30" for k in ORDER) + ".")
    cav.append("**Significance.** The primary paired test uses one number per task (A's pass mean minus B's), so the 4 correlated passes of a task count once; "
               "p is an exact sign-flip test over the 30 tasks. Planned comparisons, evolved rules vs " + "; vs ".join(
                   f"{LOW[o]}: {pair_txt('rules-evolved', o)}" for o in BASE) + ". The McNemar test on the 120 matched (task, pass) pairs is reported as "
               "secondary only: it treats the passes as independent and gives smaller p values (" + ", ".join(
                   f"vs {LOW[o]} {pv(pair('rules-evolved', o)['mcnemar_exact_p'])}" for o in BASE) + "). " + "".join(frag_txt(o) + " " for o in near) + "The baselines differ among themselves by no more than chance "
               f"(smallest p {pv(min(pair(a, b)['signflip_p'] for a, b in (('forum', 'vote'), ('forum', 'peer-review'), ('vote', 'peer-review'))))}).")
    cav.append(f"**Run-to-run noise is large.** A single pass of a baseline moved by {min(bspread) * 100:.0f} to {max(bspread) * 100:.0f} points across the 4 passes "
               f"(evolved rules {spread['rules-evolved'] * 100:.0f}, lead + subagents {spread['prompt-base'] * 100:.0f}). One pass is not enough to rank these systems.")
    cav.append(f"**Pass stability.** Evolved rules gave the same outcome in all 4 passes on {pc(una['rules-evolved'])} of tasks and lead + subagents on {pc(una['prompt-base'])}, "
               f"against {pc(min(una[k] for k in BASE))} to {pc(max(una[k] for k in BASE))} for the baselines (mean agreement over the 6 pass pairs: evolved rules "
               f"{pc(pw['rules-evolved'])}, lead + subagents {pc(pw['prompt-base'])}, baselines {pc(min(pw[k] for k in BASE))} to {pc(max(pw[k] for k in BASE))}).")
    cav.append(f"**Reliability, not reach.** Per task, evolved rules have the higher 4-pass mean than forum base-1 on {ef['tasks_a_better']} tasks and the lower on "
               f"{ef['tasks_b_better']}. Pass@4 is {ev['pass_at_4']['solved']}/{ev['pass_at_4']['tasks']} against {fo['pass_at_4']['solved']}/{fo['pass_at_4']['tasks']} "
               f"(HARD tasks {ev['pass_at_4']['by_class']['hard']['solved']}/15 against {fo['pass_at_4']['by_class']['hard']['solved']}/15): the gain in the pooled rate "
               "comes from solving the same tasks more often. "
               f"The rule behind it refused the manager's first plan in {tc['all']['acceptance_refused']} of {tc['all']['trials']} valid evolved-rules trials "
               "(it refuses once unless every task brief quotes the issue, lines starting with \"> \"; the manager then resubmits with the issue's clauses quoted).")
    cav.append(f"**Cost and time.** Lead + subagents is the cheapest and fastest (about ${le['cost_per_trial']:.3f} and {le['dur_median_min']:.1f} median minutes per trial); "
               f"evolved rules cost less per solved trial than forum base-1 (${ev['cost_per_solve']:.3f} vs ${fo['cost_per_solve']:.3f}).")
    medp = [S[k]["by_class"]["medium"]["rate"] for k in ORDER]
    gain = {o: {c: S["rules-evolved"]["by_class"][c]["solved"] - S[o]["by_class"][c]["solved"] for c in ("hard", "medium")} for o in BASE}
    cav.append(f"**Medium tasks are near ceiling on reach, not on single runs.** On the 15 medium tasks every condition reaches {min(med4) * 100:.0f}% to "
               f"{max(med4) * 100:.0f}% pass@4 ({min(med2) * 100:.0f}% to {max(med2) * 100:.0f}% pass@2 est.), but the pooled rate is {min(medp) * 100:.0f}% to "
               f"{max(medp) * 100:.0f}%. Evolved rules' pooled gains come from both classes: solved trials, HARD-51 / medium, " + "; ".join(
                   f"vs {LOW[o]} {gain[o]['hard']:+d} / {gain[o]['medium']:+d}" for o in BASE)
               + f" (medium pooled: evolved rules {pc(S['rules-evolved']['by_class']['medium']['rate'])}, forum base-1 {pc(fo['by_class']['medium']['rate'])}).")
    rep_line = "; ".join(f"{LOW[k]} {S[k]['infra_original']} (" + "/".join(str(S[k]['infra_by_pass'][str(q)]['infra_original']) for q in (1, 2, 3, 4)) + ")" for k in ORDER)
    cav.append(f"**Infra reruns.** Trials the kernel marked infra-invalid were rerun, and the valid rerun replaced them; per condition, total (passes 1/2/3/4): {rep_line}. "
               "Reruns were triggered by the failure flag, not the outcome. "
               f"Where the discarded original had a grade, {len(up)} replacement(s) went from unsolved to solved ("
               + ", ".join(f"{LOW[r['condition']]} p{r['pass']}" for r in up) + f") and {len(down)} from solved to unsolved ("
               + ", ".join(f"{LOW[r['condition']]} p{r['pass']}" for r in down) + f"). All {len(bad_attempts)} discarded attempts have infra reason "
               f"{', '.join(reasons)}; {n_timeout} ended in a model-call timeout, so their grade does not show what the system would have done. "
               "Compared with keeping the discarded originals' grades, the replacements changed solved trials by " + ", ".join(
                   f"{LOW[k]} {SO['solved'][k]['reported'] - SO['solved'][k]['with_originals']:+d}" for k in ORDER if S[k]["reruns"])
               + " (" + ", ".join(LOW[k] for k in ORDER if not S[k]["reruns"]) + ": no reruns). So they favoured "
               + names([k for k in ORDER if SO['solved'][k]['reported'] > SO['solved'][k]['with_originals']])
               + ", which makes evolved rules' margins over them conservative; for evolved rules vs forum base-1 they were neutral to slightly "
               "unfavourable to evolved rules. With the originals' grades, evolved rules vs " + "; vs ".join(
                   f"{LOW[o]} {pts(SO['planned'][o]['diff'])} points, {peq(SO['planned'][o]['signflip_p'])}" for o in BASE)
               + ". Cost per solve excludes the discarded attempts; the tick on that chart includes them.")
    cav.append(f"**Agents per trial.** The count is the agents listed in each trial's summary. For evolved rules, {tc['all']['trials_with_unstarted']} of "
               f"{tc['all']['trials']} trials list member slots that were never started (no session, no cost); counting only started agents gives "
               f"{ev['agents_started_mean']:.2f} instead of {ev['agents_mean']:.2f}.")
    cav.append("**Reference columns.** The forum at medium is one pass; at max/high it is the two-pass screen on 80 candidates from which this TEST split was chosen "
               "(stratified on those outcomes), so it is in-sample.")
    cav.append("**Scope.** One model (GPT-6 Luna), one reasoning level (low), four passes in two blocks a week apart, 30 tasks from SWE-bench Pro V2. "
               "The 2-pass report is kept as results/final_results-2pass.zip.")
    n["caveats"] = cav
    return n


def html_of(t):
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


N = narrative()
NH = {"subtitle": N["subtitle"], "short": [html_of(t) for t in N["short"]], "sumnote": N["sumnote"], "driftnote": N["driftnote"],
      "caveats": [html_of(t) for t in N["caveats"]]}

PAGE = r"""<title>Final TEST Results</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
/* Layout: one reading column; a summary table, then one chart per question, then the task matrix. */
:root {
  --bg: #f7f8fa; --surface: #ffffff; --fg: #1b1e24; --muted: #5d6472; --rule: #e1e4ea; --grid: #edf0f4;
  --s1: #257de0; --s2: #f47230; --s3: #00b894; --s4: #f2a600; --s5: #ee7fac; --pass: #1f7a3a; --fail: #c9cdd6; --none: #f1f2f5;
  --font: "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #111317; --surface: #191c21; --fg: #eceef2; --muted: #9aa1ad; --rule: #2b3038; --grid: #23272e;
  --s1: #338ced; --s2: #e76624; --s3: #00a888; --s4: #d28e05; --s5: #e24d8b; --pass: #3fb35c; --fail: #3a3f48; --none: #20242a; color-scheme: dark } }
:root[data-theme="dark"] {
  --bg: #111317; --surface: #191c21; --fg: #eceef2; --muted: #9aa1ad; --rule: #2b3038; --grid: #23272e;
  --s1: #338ced; --s2: #e76624; --s3: #00a888; --s4: #d28e05; --s5: #e24d8b; --pass: #3fb35c; --fail: #3a3f48; --none: #20242a; color-scheme: dark }
body { background: var(--bg); color: var(--fg); font-family: var(--font); font-size: 15px; line-height: 1.5;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); padding-block: 28px 56px; }
main { max-width: 980px; margin: 0 auto; display: grid; gap: 28px; }
h1 { font-size: 26px; font-weight: 600; margin: 0; text-wrap: balance; }
h2 { font-size: 17px; font-weight: 600; margin: 0 0 4px; text-wrap: balance; }
p { margin: 0; max-width: 70ch; }
.sub { color: var(--muted); }
.card { background: var(--surface); border: 1px solid var(--rule); border-radius: 10px; padding: 18px 20px; display: grid; gap: 12px; min-width: 0; }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 20px; }
.tablewrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 13.5px; font-variant-numeric: tabular-nums; }
th, td { text-align: right; padding: 7px 10px; border-bottom: 1px solid var(--rule); white-space: nowrap; }
th:first-child, td:first-child { text-align: left; }
th { color: var(--muted); font-weight: 500; font-size: 12px; letter-spacing: .03em; text-transform: uppercase; }
.key { display: flex; flex-wrap: wrap; gap: 16px; font-size: 13px; color: var(--muted); }
.key span { display: inline-flex; align-items: center; gap: 6px; }
.sw { width: 12px; height: 12px; border-radius: 3px; display: inline-block; }
svg text { fill: var(--muted); font-family: var(--font); font-size: 12px; }
svg .val { fill: var(--fg); font-weight: 500; font-variant-numeric: tabular-nums; }
.matrix { font-family: var(--mono); font-size: 12px; }
.matrix td { text-align: center; padding: 4px 6px; }
.matrix td:first-child { text-align: left; font-family: var(--mono); }
.cell { display: inline-block; min-width: 38px; padding: 2px 4px; border-radius: 4px; }
.tip { position: fixed; pointer-events: none; background: var(--surface); color: var(--fg); border: 1px solid var(--rule);
  border-radius: 6px; padding: 6px 9px; font-size: 12.5px; box-shadow: 0 4px 14px rgba(0,0,0,.12); z-index: 5; }
.note { font-size: 13px; color: var(--muted); }
</style>
<main>
  <header style="display:grid;gap:6px">
    <h1>Final TEST results on SWE-bench Pro</h1>
    <p class="sub" id="subtitle"></p>
  </header>
  <section class="card"><h2>In short</h2><ul id="short" style="margin:0;padding-left:20px;display:grid;gap:6px"></ul></section>
  <section class="card"><h2>Summary</h2><div class="tablewrap"><table id="sum"></table></div>
    <p class="note" id="sumnote"></p></section>
  <section class="card"><h2>Paired comparisons</h2><p class="sub">Primary test: one value per task, the difference between A's and B's mean over the 4 passes (30 tasks); 95% interval from a bootstrap over tasks; exact sign-flip p; Holm correction over the three planned comparisons (evolved rules vs each phase 1 baseline). Secondary: exact McNemar on the 120 matched (task, pass) pairs. It treats the 4 passes of a task as independent, which they are not, so it overstates significance.</p>
    <div class="tablewrap"><table id="pairs"></table></div></section>
  <section class="card"><h2>Solve rate</h2><p class="sub">Share of valid trials solved, pooled over the 4 passes (mean pass@1), with a 95% interval from a bootstrap over tasks (the 4 passes of a task resampled together). Hollow marks are the single passes: circles for passes 1–2 (Dec 2), diamonds for passes 3–4 (Dec 9).</p>
    <div class="key" id="key1"></div><div id="c-rate"></div></section>
  <section class="card"><h2>Pooled vs pass@2 vs pass@4</h2><p class="sub">Pooled: expected single-run accuracy. pass@2: unbiased estimate from the 4 passes (the mean over the 6 pass pairs; the whisker spans the lowest and highest pair). pass@4: the task was solved in at least one of the 4 passes (reach).</p>
    <div id="c-pak"></div></section>
  <section class="card"><h2>Did the systems drift between the two pass blocks?</h2><p class="sub">Passes 1–2 ran on 2026-12-02, passes 3–4 on 2026-12-09, on the same kernels and settings. Per task: mean of passes 3–4 minus mean of passes 1–2; 95% interval from a bootstrap over tasks; exact sign-flip p. Cochran's Q tests whether the 4 passes share one solve rate.</p>
    <div class="tablewrap"><table id="drift"></table></div><p class="note" id="driftnote"></p></section>
  <div class="grid2">
    <section class="card"><h2>Cost per trial</h2><p class="sub">Luna model spend, mean per trial (USD).</p><div id="c-cost"></div></section>
    <section class="card"><h2>Cost per solved trial</h2><p class="sub">Spend of the graded trials divided by solved trials (USD). The thin tick adds the discarded infra-failed attempts.</p><div id="c-cps"></div></section>
    <section class="card"><h2>Agent time</h2><p class="sub">Median minutes per trial (bar and label); the thin tick marks the 90th percentile. Limit per trial: 48 minutes.</p><div id="c-time"></div></section>
    <section class="card"><h2>Agents per trial</h2><p class="sub">Mean number of agents the system ran per task.</p><div id="c-agents"></div></section>
  </div>
  <section class="card"><h2>Hard versus medium tasks</h2><p class="sub">Solve rate by task class, pooled over the 4 passes. HARD-51 tasks were failed by at least 2 of 5 frontier model families in Scale's release.</p>
    <div class="key" id="key2"></div><div id="c-class"></div></section>
  <section class="card"><h2>Task by task</h2><p class="sub">One square per pass (passes 1–2, then 3–4) and the solves out of valid passes for each TEST task; an outlined square has no valid trial. The two right columns are references for the forum at higher reasoning on the same tasks: medium (1 pass) and max/high (2 passes, from the screen the TEST set was chosen from).</p>
    <div class="tablewrap"><table class="matrix" id="mx"></table></div></section>
  <section class="card"><h2>How to read this</h2>
    <div id="caveats"></div></section>
</main>
<div class="tip" id="tip" hidden></div>
<script>
const D = __DATA__;
const N = __NARR__;
const ORDER = ["forum", "vote", "peer-review", "rules-evolved", "prompt-base"];
const VAR = {"forum": "--s1", "vote": "--s2", "peer-review": "--s3", "rules-evolved": "--s4", "prompt-base": "--s5"};
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const S = D.summary, have = ORDER.filter(k => S[k]);
const pct = x => x == null ? "–" : (100 * x).toFixed(0) + "%";
const pts = x => x == null ? "–" : (100 * x >= 0 ? "+" : "−") + Math.abs(100 * x).toFixed(1);
const pv = x => x == null ? "–" : x < 0.001 ? "< 0.001" : x.toFixed(3);
const usd = (x, d = 2) => x == null ? "–" : "$" + x.toFixed(d);
const tip = document.getElementById("tip");
function showTip(e, html) { tip.innerHTML = html; tip.hidden = false; const r = tip.getBoundingClientRect();
  tip.style.left = Math.min(e.clientX + 12, innerWidth - r.width - 8) + "px"; tip.style.top = (e.clientY + 12) + "px"; }
function hideTip() { tip.hidden = true; }
function key(id) { document.getElementById(id).innerHTML = have.map(k => `<span><i class="sw" style="background:var(${VAR[k]})"></i>${S[k].label}</span>`).join(""); }
function el(tag, attrs, parent) { const n = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const k in attrs) n.setAttribute(k, attrs[k]); parent && parent.appendChild(n); return n; }
const sw = k => `<i class="sw" style="background:var(${VAR[k]});margin-right:8px"></i>`;

document.getElementById("subtitle").innerHTML = N.subtitle;
document.getElementById("short").innerHTML = N.short.map(t => `<li>${t}</li>`).join("");

// Summary, paired and drift tables
(function () {
  const t = document.getElementById("sum");
  t.innerHTML = `<tr><th>Condition</th><th>Valid / cells</th><th>Solve rate</th><th>95% CI (task bootstrap)</th><th>P1</th><th>P2</th><th>P3</th><th>P4</th><th>pass@2 (est.)</th><th>pass@4</th><th>$ / trial</th><th>$ / solve</th><th>Median min</th><th>Agents</th><th>Calls</th><th>Same in 4/4</th><th>Pairwise agreement</th><th>Infra reruns</th></tr>` +
    have.map(k => { const s = S[k], p = s.per_pass || {}, a = s.pass_agreement;
      return `<tr><td>${sw(k)}${s.label}</td><td>${s.valid} / ${s.expected_cells}</td><td><b>${pct(s.rate)}</b></td><td>${pct(s.boot_lo)}–${pct(s.boot_hi)}</td>` +
        [1, 2, 3, 4].map(q => `<td>${p[q] ? p[q].solved + "/" + p[q].n : "–"}</td>`).join("") +
        `<td>${pct(s.pass_at_2.rate)} <span class="sub">(${pct(s.pass_at_2.pairs_min)}–${pct(s.pass_at_2.pairs_max)})</span></td><td>${s.pass_at_4.solved}/${s.pass_at_4.tasks}</td>` +
        `<td>${usd(s.cost_per_trial, 3)}</td><td>${usd(s.cost_per_solve, 3)}</td>` +
        `<td>${s.dur_median_min == null ? "–" : s.dur_median_min.toFixed(1)}</td><td>${s.agents_mean == null ? "–" : s.agents_mean.toFixed(1)}</td><td>${s.calls_mean == null ? "–" : s.calls_mean.toFixed(0)}</td>` +
        `<td>${pct(a.unanimous)} <span class="sub">(${a.unanimous_tasks}/${a.tasks_all_4})</span></td><td>${pct(a.pairwise_mean)}</td><td>${s.infra_original}</td></tr>`; }).join("");
  document.getElementById("sumnote").innerHTML = N.sumnote;
  const lab = k => S[k].label;
  const pt = document.getElementById("pairs");
  pt.innerHTML = `<tr><th>A vs B</th><th>Tasks</th><th>A − B</th><th>95% CI (task bootstrap)</th><th>Tasks A higher / B higher / tied</th><th>Sign-flip p</th><th>Holm p (3 planned)</th><th>Pairs</th><th>Only A</th><th>Only B</th><th>McNemar p (secondary)</th></tr>` +
    Object.values(D.paired).map(v => `<tr><td>${lab(v.a)} vs ${lab(v.b)}</td><td>${v.tasks}</td><td><b>${pts(v.diff)}</b></td><td>${pts(v.diff_lo)} to ${pts(v.diff_hi)}</td>` +
      `<td>${v.tasks_a_better} / ${v.tasks_b_better} / ${v.tasks_tied}</td><td><b>${pv(v.signflip_p)}</b></td><td>${v.holm_p_planned3 == null ? "–" : pv(v.holm_p_planned3)}</td>` +
      `<td>${v.pairs}</td><td>${v.a_only}</td><td>${v.b_only}</td><td>${pv(v.mcnemar_exact_p)}</td></tr>`).join("");
  const dt = document.getElementById("drift");
  dt.innerHTML = `<tr><th>Condition</th><th>Passes 1–2</th><th>Passes 3–4</th><th>Change</th><th>95% CI (task bootstrap)</th><th>Tasks up / down</th><th>Sign-flip p</th><th>Cochran's Q (p)</th><th>$ / trial</th><th>Agents</th><th>Median min</th></tr>` +
    have.map(k => { const d = D.drift[k], b = S[k].per_block;
      return `<tr><td>${sw(k)}${S[k].label}</td><td>${b.p12.solved}/${b.p12.n} (${pct(b.p12.rate)})</td><td>${b.p34.solved}/${b.p34.n} (${pct(b.p34.rate)})</td>` +
        `<td><b>${pts(d.diff)}</b></td><td>${pts(d.diff_lo)} to ${pts(d.diff_hi)}</td><td>${d.tasks_up} / ${d.tasks_down}</td><td>${pv(d.signflip_p)}</td>` +
        `<td>${d.cochran_q.Q == null ? "–" : d.cochran_q.Q.toFixed(2) + " (" + pv(d.cochran_q.p) + ")"}</td>` +
        `<td>${usd(b.p12.cost_per_trial, 3)} → ${usd(b.p34.cost_per_trial, 3)}</td><td>${b.p12.agents_mean.toFixed(1)} → ${b.p34.agents_mean.toFixed(1)}</td>` +
        `<td>${b.p12.dur_median_min.toFixed(1)} → ${b.p34.dur_median_min.toFixed(1)}</td></tr>`; }).join("");
  document.getElementById("driftnote").innerHTML = N.driftnote;
})();

// Solve-rate interval chart (one axis, 0-100%); passes 1-2 as circles above the bar, 3-4 as diamonds below
(function () {
  key("key1");
  const W = 900, rowH = 52, H = have.length * rowH + 40, L = 190, R = 30, x = v => L + v * (W - L - R);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img", "aria-label": "Solve rate by condition"});
  for (let g = 0; g <= 1.0001; g += 0.2) { el("line", {x1: x(g), x2: x(g), y1: 6, y2: H - 28, stroke: css("--grid")}, svg);
    const t = el("text", {x: x(g), y: H - 10, "text-anchor": "middle"}, svg); t.textContent = (g * 100).toFixed(0) + "%"; }
  have.forEach((k, i) => { const s = S[k], cy = 26 + i * rowH, c = css(VAR[k]);
    const lab = el("text", {x: 0, y: cy + 4}, svg); lab.textContent = s.label;
    if (s.boot_lo != null) el("line", {x1: x(s.boot_lo), x2: x(s.boot_hi), y1: cy, y2: cy, stroke: c, "stroke-width": 4, "stroke-linecap": "round"}, svg);
    Object.entries(s.per_pass || {}).forEach(([q, p]) => { if (p.rate == null) return;
      if (+q <= 2) el("circle", {cx: x(p.rate), cy: cy - 10, r: 4, fill: css("--surface"), stroke: c, "stroke-width": 2}, svg);
      else el("rect", {x: x(p.rate) - 3.5, y: cy + 6.5, width: 7, height: 7, transform: `rotate(45 ${x(p.rate)} ${cy + 10})`, fill: css("--surface"), stroke: c, "stroke-width": 2}, svg); });
    el("circle", {cx: x(s.rate || 0), cy: cy, r: 8, fill: c, stroke: css("--surface"), "stroke-width": 2}, svg);
    const right = Math.max(s.boot_hi || 0, ...Object.values(s.per_pass || {}).map(p => p.rate || 0));
    const v = el("text", {x: x(right) + 10, y: cy + 4, class: "val"}, svg); v.textContent = pct(s.rate);
    const hit = el("rect", {x: L, y: cy - 20, width: W - L - R, height: 40, fill: "transparent"}, svg);
    hit.addEventListener("mousemove", e => showTip(e, `<b>${s.label}</b><br>${s.solved} of ${s.valid} valid trials solved (${pct(s.rate)})<br>95% CI ${pct(s.boot_lo)}–${pct(s.boot_hi)} (task bootstrap)<br>pass@2 (est.) ${pct(s.pass_at_2.rate)} · pass@4 ${s.pass_at_4.solved} of ${s.pass_at_4.tasks} tasks` +
      Object.entries(s.per_pass || {}).map(([n, p]) => `<br>Pass ${n}: ${p.solved}/${p.n} (${pct(p.rate)})`).join("")));
    hit.addEventListener("mouseleave", hideTip); });
  document.getElementById("c-rate").appendChild(svg);
})();

// Pooled / pass@2 / pass@4 grouped bars
(function () {
  const W = 900, H = 240, L = 40, B = 40, T = 14, y = v => (H - B) - v * (H - B - T), gw = (W - L) / have.length, bw = 44;
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img", "aria-label": "Pooled, pass@2 and pass@4 by condition"});
  for (let g = 0; g <= 1.0001; g += 0.25) { el("line", {x1: L, x2: W, y1: y(g), y2: y(g), stroke: css("--grid")}, svg);
    const t = el("text", {x: L - 6, y: y(g) + 4, "text-anchor": "end"}, svg); t.textContent = (g * 100).toFixed(0) + "%"; }
  have.forEach((k, i) => { const s = S[k], c = css(VAR[k]), gx = L + i * gw + gw / 2;
    const lab = el("text", {x: gx, y: H - 14, "text-anchor": "middle"}, svg); lab.textContent = s.label;
    [[s.rate, 0.4, "pooled"], [s.pass_at_2.rate, 0.7, "pass@2 (est.)"], [s.pass_at_4.rate, 1, "pass@4"]].forEach(([v, op, name], j) => {
      const bx = gx + (j - 1.5) * (bw + 4) + 2;
      el("rect", {x: bx, y: y(v), width: bw, height: Math.max(2, y(0) - y(v)), rx: 4, fill: c, "fill-opacity": op}, svg);
      let top = v;
      if (j === 1) { el("line", {x1: bx + bw / 2, x2: bx + bw / 2, y1: y(s.pass_at_2.pairs_min), y2: y(s.pass_at_2.pairs_max), stroke: css("--fg"), "stroke-width": 1.5}, svg); top = Math.max(v, s.pass_at_2.pairs_max); }
      const t = el("text", {x: bx + bw / 2, y: y(top) - 5, "text-anchor": "middle", class: "val"}, svg); t.textContent = pct(v);
      const hit = el("rect", {x: bx, y: 0, width: bw, height: H - B, fill: "transparent"}, svg);
      hit.addEventListener("mousemove", e => showTip(e, `<b>${s.label}</b>, ${name}: ${pct(v)}` + (j === 1 ? `<br>range over the 6 pass pairs ${pct(s.pass_at_2.pairs_min)}–${pct(s.pass_at_2.pairs_max)}` : j === 2 ? `<br>${s.pass_at_4.solved} of ${s.pass_at_4.tasks} tasks` : `<br>${s.solved} of ${s.valid} trials`)));
      hit.addEventListener("mouseleave", hideTip); }); });
  document.getElementById("c-pak").appendChild(svg);
})();

// Horizontal bars for one metric
function bars(id, field, fmt, tickField) {
  const vals = have.map(k => S[k][field] ?? 0), max = Math.max(...vals, ...(tickField ? have.map(k => S[k][tickField] ?? 0) : [0])) * 1.15 || 1;
  const W = 440, rowH = 38, H = have.length * rowH + 12, L = 150, R = 60, x = v => L + (v / max) * (W - L - R);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img"});
  have.forEach((k, i) => { const s = S[k], y = 8 + i * rowH, v = s[field] ?? 0, c = css(VAR[k]);
    const lab = el("text", {x: 0, y: y + 16}, svg); lab.textContent = s.label;
    el("rect", {x: L, y: y + 4, width: Math.max(2, x(v) - L), height: 18, rx: 4, fill: c}, svg);
    if (tickField && s[tickField] != null) el("line", {x1: x(s[tickField]), x2: x(s[tickField]), y1: y + 1, y2: y + 25, stroke: css("--fg"), "stroke-width": 2}, svg);
    const t = el("text", {x: Math.max(x(v), tickField ? x(s[tickField] ?? 0) : 0) + 8, y: y + 17, class: "val"}, svg);
    t.textContent = tickField ? `${fmt(v)} (tick ${fmt(s[tickField] ?? 0)})` : fmt(v);
    const hit = el("rect", {x: 0, y: y, width: W, height: rowH - 4, fill: "transparent"}, svg);
    hit.addEventListener("mousemove", e => showTip(e, `<b>${s.label}</b><br>${fmt(v)}` + (tickField ? `<br>tick: ${fmt(s[tickField] ?? 0)}` : "")));
    hit.addEventListener("mouseleave", hideTip); });
  document.getElementById(id).appendChild(svg);
}
bars("c-cost", "cost_per_trial", v => usd(v, 3));
bars("c-cps", "cost_per_solve", v => usd(v, 3), "cost_per_solve_incl_failed");
bars("c-time", "dur_median_min", v => v.toFixed(1) + " min", "dur_p90_min");
bars("c-agents", "agents_mean", v => v.toFixed(1));

// Hard vs medium grouped bars (one axis 0-100%)
(function () {
  key("key2");
  const classes = ["hard", "medium"], W = 900, H = 230, L = 40, B = 28, bw = 52, gap = 2, groupW = have.length * (bw + gap);
  const y = v => (H - B) - v * (H - B - 14);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img"});
  for (let g = 0; g <= 1.0001; g += 0.25) { el("line", {x1: L, x2: W, y1: y(g), y2: y(g), stroke: css("--grid")}, svg);
    const t = el("text", {x: L - 6, y: y(g) + 4, "text-anchor": "end"}, svg); t.textContent = (g * 100).toFixed(0) + "%"; }
  classes.forEach((c, gi) => { const gx = L + 80 + gi * (W - L - 160) / 1.4;
    const lab = el("text", {x: gx + groupW / 2, y: H - 8, "text-anchor": "middle"}, svg); lab.textContent = c === "hard" ? "HARD-51 tasks" : "Medium tasks";
    have.forEach((k, i) => { const r = (S[k].by_class || {})[c]; if (!r) return; const bx = gx + i * (bw + gap), col = css(VAR[k]);
      el("rect", {x: bx, y: y(r.rate), width: bw, height: Math.max(2, y(0) - y(r.rate)), rx: 4, fill: col}, svg);
      const t = el("text", {x: bx + bw / 2, y: y(r.rate) - 6, "text-anchor": "middle", class: "val"}, svg); t.textContent = pct(r.rate);
      const p2 = S[k].pass_at_k["2"].by_class[c], p4 = S[k].pass_at_4.by_class[c];
      const hit = el("rect", {x: bx, y: 0, width: bw, height: H - B, fill: "transparent"}, svg);
      hit.addEventListener("mousemove", e => showTip(e, `<b>${S[k].label}</b>, ${c} tasks<br>pooled ${pct(r.rate)} of ${r.n} valid trials<br>pass@2 (est.) ${pct(p2.rate)} · pass@4 ${p4.solved}/${p4.tasks}`));
      hit.addEventListener("mouseleave", hideTip); }); });
  document.getElementById("c-class").appendChild(svg);
})();

// Task matrix: 4 pass squares per condition, then the count
(function () {
  const t = document.getElementById("mx");
  const sq = v => `<span style="display:inline-block;width:11px;height:15px;border-radius:2px;margin-right:2px;vertical-align:middle;` +
    (v == null ? `background:var(--none);outline:1px solid var(--rule)` : v === 1 ? `background:var(--pass)` : `background:var(--fail)`) + `"></span>`;
  const passes = (ps, c) => ps.map((v, i) => (i === 2 ? `<span style="display:inline-block;width:4px"></span>` : "") + sq(v)).join("") +
    `<span style="display:inline-block;min-width:30px;text-align:left;margin-left:4px">${c && c[1] ? c[0] + "/" + c[1] : "–"}</span>`;
  const cell = v => { if (!v || !v[1]) return `<span class="cell" style="background:var(--none);color:var(--muted)">–</span>`;
    const r = v[0] / v[1], bg = r === 1 ? "var(--pass)" : r === 0 ? "var(--fail)" : "color-mix(in srgb, var(--pass) 45%, var(--fail))";
    return `<span class="cell" style="background:${bg};color:${r === 0 ? "var(--fg)" : "#fff"}">${v[0]}/${v[1]}</span>`; };
  t.innerHTML = `<tr><th>Task</th><th>Class</th>` + have.map(k => `<th>${S[k].label}</th>`).join("") + `<th>Forum medium</th><th>Forum max/high</th></tr>` +
    D.tasks.map(r => `<tr><td title="${r.instance_id}">${r.instance_id.replace("instance_", "").slice(0, 42)}</td><td>${r.cls === "hard" ? "HARD-51" : "medium"}</td>` +
      have.map(k => `<td style="white-space:nowrap">${passes(r[k + "_passes"] || [], r[k])}</td>`).join("") + `<td>${cell(r.forum_medium)}</td><td>${cell(r.forum_maxhigh)}</td></tr>`).join("");
})();

document.getElementById("caveats").innerHTML = N.caveats.map(t => "<p class=\"note\" style=\"margin-bottom:8px\">" + t + "</p>").join("");
</script>
"""
html = PAGE.replace("__DATA__", json.dumps(data, default=float)).replace("__NARR__", json.dumps(NH))
(out / "final-results.html").write_text(html)


def readme():
    rows = []
    for k in ORDER:
        s = S[k]
        pp = s["per_pass"]
        b = "**" if k == "rules-evolved" else ""
        rows.append(f"| {b}{s['label']}{b} | {b}{s['solved']}/{s['valid']}{b} | {b}{pc(s['rate'], 1)} ({pc(s['boot_lo'])}–{pc(s['boot_hi'])}){b} | "
                    + " | ".join(f"{pp[str(q)]['solved']}/{pp[str(q)]['n']}" for q in (1, 2, 3, 4))
                    + f" | {pc(s['pass_at_2']['rate'])} | {s['pass_at_4']['solved']}/{s['pass_at_4']['tasks']} | {pc(s['by_class']['hard']['rate'])} | "
                    f"{pc(s['by_class']['medium']['rate'])} | ${s['cost_per_trial']:.3f} | {s['dur_median_min']:.1f} |")
    prs = []
    for a, b in (("rules-evolved", "forum"), ("rules-evolved", "vote"), ("rules-evolved", "peer-review"), ("rules-evolved", "prompt-base"), ("prompt-base", "forum")):
        v = pair(a, b)
        prs.append(f"| {L[a]} vs {LOW[b]} | {pts(v['diff'])} pts ({pts(v['diff_lo'])} to {pts(v['diff_hi'])}) | {v['tasks_a_better']} / {v['tasks_b_better']} | "
                   f"{pv(v['signflip_p'])} | {pv(v.get('holm_p_planned3'))} | {v['a_only']} / {v['b_only']} | {pv(v['mcnemar_exact_p'])} |")
    drs = []
    for k in ORDER:
        d, bk = DR[k], S[k]["per_block"]
        drs.append(f"| {S[k]['label']} | {pc(bk['p12']['rate'], 1)} | {pc(bk['p34']['rate'], 1)} | {pts(d['diff'])} ({pts(d['diff_lo'])} to {pts(d['diff_hi'])}) | "
                   f"{pv(d['signflip_p'])} | {d['cochran_q']['Q']:.2f} ({pv(d['cochran_q']['p'])}) |")
    md = lambda t: t.replace("<b>", "**").replace("</b>", "**")
    src = data["sources"]
    return "\n".join([
        "# Final TEST results: five systems on the same 30 held-out tasks, 4 passes",
        "",
        "Same analysis and charts as `../baseline/`, with two more conditions:",
        "",
        "- **Evolved rules (c001):** the forum with the rules version the Evolver picked (rules arm, `../rules-arm/`).",
        "- **Lead + subagents (base):** the prompt arm's system at its unchanged base version. Its Evolver run accepted no candidate, so there is no evolved version (`../prompt-arm/`).",
        "",
        "All conditions: 30 SWE-bench Pro TEST tasks (15 HARD-51, 15 medium), GPT-6 Luna at low reasoning for every agent, 4 passes (passes 1–2 on 2026-12-02, "
        "passes 3–4 on 2026-12-09, each on the system's original kernel), Prime Intellect, $3 and 48 minutes per trial, the same grader. "
        "The published 2-pass version is kept in `../final_results-2pass.zip`.",
        "",
        "| condition | solved / valid | solve rate (task bootstrap 95%) | p1 | p2 | p3 | p4 | pass@2 (est.) | pass@4 | hard | medium | $/trial | median min |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        *rows,
        "",
        "pass@2 (est.) is the unbiased estimate from 4 passes (the mean over the 6 pass pairs); pass@4 is solved in any of the 4 passes.",
        "",
        "Paired comparisons. Primary: per-task difference of the 4-pass means (30 tasks), task bootstrap 95% CI, exact sign-flip p, Holm over the three planned "
        "comparisons with the baselines. Secondary: exact McNemar on the 120 matched (task, pass) pairs. It treats a task's passes as independent, so it overstates significance.",
        "",
        "| | A − B (95% CI) | tasks A higher / B higher | sign-flip p | Holm p | only A / only B (pairs) | McNemar p |",
        "|---|---|---|---|---|---|---|",
        *prs,
        "",
        "Pass-block drift (passes 3–4 minus passes 1–2, per task; Cochran's Q over the 4 passes):",
        "",
        "| condition | p1–2 | p3–4 | change, points (95% CI) | sign-flip p | Cochran's Q (p) |",
        "|---|---|---|---|---|---|",
        *drs,
        "",
        "In short:",
        *[f"- {md(t)}" for t in N["short"]],
        "",
        "All ten pairs, pass@k by class, process measures by block, infra reruns and the per-job provenance are in `final_results.md`; the page is `final-results.html`.",
        "",
        "## Files",
        "",
        "| file | what |",
        "|---|---|",
        "| `final-results.html` | the report page: summary, paired comparisons, pass@k, drift, every chart, task matrix, caveats |",
        "| `01`–`09` `.png`/`.svg` | solve rate with CI and the 4 single passes, pooled vs pass@2 (est.) vs pass@4, cost per trial, cost per solve, agent time, agents, hard vs medium (pooled; pass@2 est. with pass@4 ticks), task matrix with one square per pass |",
        "| `10-paired-differences` | per-task paired differences of evolved rules and lead + subagents against every other condition |",
        "| `final_results.json` | every number behind the charts: summary per condition (per pass, per block, pass@k, agreement), drift, per-task matrix with each pass, all paired stats, infra replacements, per-job provenance, source folders |",
        "| `final_results.md` | the tables |",
        f"| `final_trials.csv`, `final_trials_all.csv` | the {sum(S[k]['trials'] for k in ORDER)} graded trials used (one per task, condition and pass), and every attempt including the discarded infra failures (with `trial_dir`) |",
        "| `scripts/` | `analyze_final.py`, `make_figures_final.py`, `build_report_final.py` (also writes this README). They reuse phase 1's trial reader and statistics unchanged and don't modify phase 1's scripts |",
        "",
        "Rebuild: `cd /Users/tawab/Projects/decorum/results/final_results && uv run --no-project --with pandas python scripts/analyze_final.py && "
        "uv run --no-project --with pandas --with matplotlib python scripts/make_figures_final.py && python3 scripts/build_report_final.py`. "
        "`analyze_final.py` stops if any job's `config.json` records a kernel, version or runtime other than its condition's.",
        "",
        "## Verification",
        "",
        "Passes 1–2: two independent auditors recomputed every number from the raw trial folders with their own code (reward, validity, cost, time, calls and agents per "
        "trial; dedupe of the infra reruns; Wilson CIs, bootstraps and McNemar; the per-task matrix). Everything matched phase 1's published "
        "`../baseline/test_baselines.json` and the arms' own CSVs, and costs were re-summed from every session log.",
        "",
        "Passes 3–4: every job's `config.json` was checked against the expected kernel / version / runtime (forum, vote, peer review e577c38e / c81d7398 / 8d6e781e; "
        "evolved rules e577c38e / 8f61f264 / b756e102; lead + subagents 575132d1 / ed1e8294 / 1f22a202). An independent audit (`audit_4pass.md`) then recomputed "
        "every number of the 4-pass analysis from the raw trials (617 attempts, 600 valid) with its own loader and statistics: tables, JSON, CSVs, HTML and "
        "figures all reproduce, and passes 1–2 reproduce the published 2-pass numbers exactly.",
        "",
        "## Raw data",
        "",
        "- Baselines: `/Users/tawab/Projects/decorum-phase1-jobs/test30-low-{forum,vote,peer-review}-p{1,2,3,4}` (+ `-rerun*`, including nested reruns such as `-p3-rerun2-rerun1`)",
        "- Evolved rules, passes 1–2: `/Users/tawab/Projects/decorum-phase1-jobs/rules-arm-explore-20261202-064150-finalists/test/c001/pass-{1,2}/jobs/` "
        "(durable copy of `decorum/evolver/runs/explore-20261202-064150/finalists/test/c001`; `diff -rq` is empty)",
        "- Evolved rules, passes 3–4: `/Users/tawab/Projects/decorum-phase1-jobs/clean-p34-evolved-c001/pass-{3,4}/jobs/`",
        "- Lead + subagents, passes 1–2: `/Users/tawab/Projects/decorum-phase1-jobs/prompt-arm-explore-20261202-085054-finalists/test/c000/pass-{1,2}/jobs/` "
        "(durable copy of the decorum-lead run folder; `diff -rq` is empty)",
        "- Lead + subagents, passes 3–4: `/Users/tawab/Projects/decorum-phase1-jobs/clean-p34-lead-c000/pass-{3,4}/jobs/`",
        f"- Every job folder read: `final_results.json` → `sources` ({sum(len(v) for v in src.values())} jobs) and `provenance`.",
        "",
    ])


(out / "README.md").write_text(readme())
print(out / "final-results.html")
print(out / "README.md")
