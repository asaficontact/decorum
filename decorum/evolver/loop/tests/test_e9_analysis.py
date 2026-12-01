"""Q-E9-6 (primary analysis and reporting rules), Q-E9-5 (report data, on fake data), the free part of Q-E9-2
(freeze check) and of Q-E9-4 (the describe arm's summaries). 07 section 3, E9; 05 XP-23, XP-26, XP-28, XP-32,
XP-37 to XP-39, section 16.
"""

from __future__ import annotations

import csv
import json
from fractions import Fraction

import pytest

from e9_support import RULE, Args, add_candidate, backend_for, pattern, stop_rounds, stopped_run
from loop import finalists, hashes
from loop.archive import Archive, read_json

REPO = {f"t{i:02d}": f"org/r{(i - 1) // 4 + 1}" for i in range(1, 13)}  # 3 repositories of 4 tasks
TASKS = sorted(REPO)
KW = {"resamples": 10000, "seed": 20261201, "level": 0.95}


def trials(patterns: dict[str, str], default: str = "") -> list[dict]:
    """Trials of one arm: task -> one character per attempt (`1`, `0`, `E`, `I`, `-` no trial)."""
    out = []
    for task in TASKS:
        for n, code in enumerate(patterns.get(task, default), start=1):
            if code == "-":
                continue
            out.append({"task": task, "attempt": n, "pass": code == "1", "scored": code != "I",
                        "validity": {"I": "infra_invalid", "E": "rule_invalid"}.get(code, "valid"),
                        "cost_usd": 1.0, "cost_source": "results", "trial_dir": "/nonexistent"})
    return out


def plan(winner_is_base: bool = False, tier: str = "full") -> dict:
    return {"tier": tier, "winner_is_base": winner_is_base}


def analysed(arms: dict[str, list[dict]], p: dict | None = None):
    rates = {name: finalists.task_rates(t) for name, t in arms.items()}
    comps = finalists.comparisons_for(p or plan(), rates, TASKS, **KW)
    return comps, finalists.primary_verdict(comps, (p or plan())["tier"])


WINNER = {t: "111" if i % 4 else "110" for i, t in enumerate(TASKS)}


def test_a_all_three_above_zero_is_supported_and_contrasts_reported():
    arms = {"winner": trials(WINNER), "base": trials({}, "100"), "winner-describe": trials({}, "110"),
            "c-hand": trials({}, "000")}
    comps, verdict = analysed(arms)
    assert verdict["verdict"] == "supported"
    for cid in ("C1", "C2", "C3"):
        assert comps[cid].interval.low > 0 and comps[cid].shown
    for cid in ("base-minus-c-hand", "describe-minus-base"):  # XP-38: always reported with an interval
        assert comps[cid].interval is not None and comps[cid].role == "descriptive"
    lines = finalists.conclusions(plan(), comps, verdict, {})
    assert lines[0].startswith("The claim is supported in this experiment")
    assert any(line.startswith("base-minus-c-hand (base minus c-hand), descriptive") for line in lines)


def test_b_c3_including_zero_is_not_supported_each_comparison_shown_or_not():
    arms = {"winner": trials(WINNER), "base": trials({}, "100"), "winner-describe": trials(WINNER),
            "c-hand": trials({}, "000")}
    comps, verdict = analysed(arms)
    assert comps["C1"].shown and comps["C2"].shown and not comps["C3"].shown
    assert comps["C3"].direction == "includes zero"
    assert verdict["verdict"] == "not supported"
    lines = finalists.conclusions(plan(), comps, verdict, finalists._mde_figures())
    assert lines[0] == "The claim is not supported by this experiment."
    assert any(line.startswith("C1 (winner minus base), shown: The evolved rulebook passed more") for line in lines)
    assert any(line.startswith("C2 (winner minus c-hand), shown") for line in lines)
    assert any(line.startswith("C3 (winner minus winner-describe), not shown: Enforcement was not shown") for line
               in lines)
    assert "The search found a better rulebook; this experiment cannot say that enforcement is why." in lines
    assert comps["base-minus-c-hand"].interval and comps["describe-minus-base"].interval


def test_c_unscored_task_dropped_only_where_its_arm_is_used_and_no_pass_dropped():
    base = {t: "100" for t in TASKS}
    base["t02"] = "1-1"  # base misses its trial of t02 in pass 2: the task stays, y over 2 scored attempts
    chand = {t: "000" for t in TASKS}
    chand["t01"] = "III"  # no scored attempt of t01 in c-hand
    arms = {"winner": trials(WINNER), "base": trials(base), "winner-describe": trials({}, "110"),
            "c-hand": trials(chand)}
    comps, _ = analysed(arms)
    for cid in ("C2", "base-minus-c-hand"):
        assert comps[cid].dropped["c-hand"] == ["t01"] and "t01" not in comps[cid].tasks
        assert len(comps[cid].tasks) == 11
    for cid in ("C1", "C3", "describe-minus-base"):
        assert len(comps[cid].tasks) == 12 and not any(comps[cid].dropped.values())
    assert finalists.task_rates(arms["base"])["t02"] == 1
    summary = finalists.arm_summary(arms["base"], TASKS, 3, **KW)
    assert summary["tasks_scored"] == 12 and summary["trials"] == 35  # no pass and no arm dropped
    chand_summary = finalists.arm_summary(arms["c-hand"], TASKS, 3, **KW)
    assert chand_summary["tasks_dropped"] == ["t01"] and chand_summary["unscored"] == 3
    assert chand_summary["passes_over_10pct_unscored"] == []  # 1 of 12 per pass is under 10%? 8.3%: not marked
    chand["t05"] = "III"
    assert finalists.arm_summary(trials(chand), TASKS, 3, **KW)["passes_over_10pct_unscored"] == [1, 2, 3]


def test_d_n_star_is_2_or_above_3_and_the_curve_is_called_a_bound():
    base = {t: ("100" if i % 2 else "000") for i, t in enumerate(TASKS)}
    counts = finalists.tally(trials(base))
    curve = {n: finalists.best_of_n_bound(counts, n) for n in (1, 2, 3)}
    assert curve == {1: Fraction(1, 6), 2: Fraction(1, 3), 3: Fraction(1, 2)}
    assert finalists.n_star(curve, Fraction(1, 3)) == 2
    assert finalists.n_star(curve, Fraction(9, 10)) == "above 3"
    assert finalists.n_star({1: Fraction(1, 6), 2: Fraction(1, 3)}, Fraction(9, 10)) == "above 2"  # the pilot
    assert "bound" in finalists.BOUND_LABEL


def test_e_a_result_carried_by_one_repository():
    winner = {t: ("111" if REPO[t] == "org/r1" else "000") for t in TASKS}
    arms = {"winner": trials(winner), "base": trials({}, "000")}
    comps, _ = analysed(arms)
    pr = finalists.per_repository(comps["C1"], REPO)
    assert pr["repositories"] == {"org/r1": {"tasks": 4, "estimate": 100.0}, "org/r2": {"tasks": 4, "estimate": 0.0},
                                  "org/r3": {"tasks": 4, "estimate": 0.0}}
    assert pr["loo"]["org/r1"] == 0.0 and pr["loo"]["org/r2"] == pytest.approx(50.0)
    assert pr["loo_min"] == ("org/r1", 0.0) and pr["loo_max"][1] == pytest.approx(50.0)
    assert pr["depends_on"] == ["org/r1"]
    spread = {t: "111" if i % 2 else "000" for i, t in enumerate(TASKS)}
    even = finalists.compare("C1", "winner", "base", finalists.task_rates(trials(spread)),
                             finalists.task_rates(trials({}, "000")), TASKS, role="primary", **KW)
    assert finalists.per_repository(even, REPO)["depends_on"] == []


def test_base_won_wording_is_about_the_base_and_states_why_c1_is_missing():
    """XP-19: C2 and C3 are reported for the base, in words about the base; the verdict says why C1 is missing."""
    arms = {"base": trials({}, "110"), "base-describe": trials({}, "100"), "c-hand": trials({}, "000")}
    p = plan(winner_is_base=True)
    comps, verdict = analysed(arms, p)
    assert comps["C1"].status == "base_won"
    assert verdict == {"verdict": "not supported", "reason": "the base won VALIDATION, so no evolved version went "
                                                              "to TEST and C1 has no estimate (XP-19)"}
    text = "\n".join(finalists.conclusions(p, comps, verdict, {}))
    assert "C2 (base minus c-hand), shown: The base rulebook beat one hand-written fixed rulebook" in text
    assert "C3 (base minus base-describe), shown: Enforcing the base's rules passed more tasks" in text
    assert "evolved rulebook beat" not in text and "winner's evolved rules" not in text
    assert "measures enforcement of the base's whole rulebook" in text


def test_report_states_the_xp36_limits_and_the_notes():
    arms = {"winner": trials(WINNER), "base": trials({}, "100"), "winner-describe": trials({}, "110"),
            "c-hand": trials({}, "000")}
    comps, verdict = analysed(arms)
    lines = finalists.conclusions(plan(), comps, verdict, {})
    assert "Limits of C3 (XP-36):" in lines
    for limit in finalists.XP36_LIMITS:
        assert any(line.endswith(limit) for line in lines)
    assert any("biases the curve upward" in line for line in lines)
    assert any("`<arm>:test:1`" in line for line in lines)
    no_c3 = {"winner": trials(WINNER), "base": trials({}, "100"), "c-hand": trials({}, "000")}
    comps, verdict = analysed(no_c3)
    lines = finalists.conclusions(plan(), comps, verdict, {})
    assert "C3: not testable for this winner (XP-36)." in lines and "Limits of C3 (XP-36):" in lines
    assert "not testable for this winner" in verdict["reason"]


def test_c1_null_sentence_is_that_of_05_section_13_with_the_real_report():
    """05 section 13: "The test could detect about 18 points if the gain is concentrated on a few tasks, or about
    13 if it is spread over many (pilot: about 21 or 16)", formatted from `loop/tests/sim/reports/mde.json`."""
    mde = finalists._mde_figures()
    assert mde["schema_version"] == 2
    sparse = {d: mde["models"]["sparse_fix"]["designs"][d]["mde_pp_rounded"] for d in ("full", "pilot")}
    diffuse = {d: mde["models"]["logit_shift"]["designs"][d]["mde_pp_rounded"] for d in ("full", "pilot")}
    assert (sparse, diffuse) == ({"full": 18, "pilot": 21}, {"full": 13, "pilot": 16})
    same = {"winner": trials({}, "100"), "base": trials({}, "100"), "winner-describe": trials({}, "100"),
            "c-hand": trials({}, "000")}
    for tier, s, d in (("full", 18, 13), ("pilot", 21, 16)):
        comps, verdict = analysed(same, plan(tier=tier))
        lines = finalists.conclusions(plan(tier=tier), comps, verdict, mde)
        expected = (f"No difference between the evolved rulebook and the base was detected. The test could detect "
                    f"about {s} points if the gain is concentrated on a few tasks, or about {d} if it is spread over "
                    "many; smaller effects are not excluded")
        assert any(expected in line for line in lines), lines
    assert finalists.mde_text({}, "pilot") == "<MDE from E2> points"


def test_pilot_verdict_cannot_be_made():
    comps, verdict = analysed({"winner": trials(WINNER), "base": trials({}, "100")}, plan(tier="pilot"))
    assert verdict["verdict"] == "not made" and comps["C2"].status == "not_planned"
    assert comps["C3"].status == "not_planned"


def test_mcnemar_exact_copied_from_he():
    assert finalists.mcnemar_exact(0, 0) == 1.0
    assert finalists.mcnemar_exact(5, 1) == pytest.approx(0.21875)
    assert finalists.mcnemar_exact(10, 0) == pytest.approx(2 * 0.5**10)


# ------------------------------------------------------------------------------------ run level: (c), (d), Q-E9-5

def _run_to_test(tmp_path, monkeypatch, test_outcomes: dict, cost_usd: float = 1.25):
    env = stopped_run(tmp_path, monkeypatch)
    add_candidate(env, "c001", full=pattern(1, 20), fresh=pattern(1, 18),
                  files={"rules/task.verify.ts": RULE.format(tag="new")})
    add_candidate(env, "c002", status="rejected", parent="c001")
    stop_rounds(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(
        env, outcomes={"c001": {"*": "11"}, "c000": {"*": "10"}}, cost_usd=cost_usd)) == 0
    tb = backend_for(env, outcomes=test_outcomes, cost_usd=cost_usd,
                     activation_on={"winner": {"rule": "e9.probe", "hook": "task.close", "effect": "refuse",
                                               "count": 1}})
    assert finalists.cmd_test(Args(env.run_dir), backend=tb) == 0
    return env


def _csv_rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def test_report_data_bundle_q_e9_5(tmp_path, monkeypatch):
    from e1_support import TASKS as T20
    c_hand = {T20[0]: "III"}  # (c) at run level: one task with no scored attempt in c-hand
    base = {T20[1]: "1-1"}  # and one arm missing a trial in pass 2; the call still finished (complete)
    env = _run_to_test(tmp_path, monkeypatch, {
        "winner": {"*": "111"}, "base": {"*": "100", **base}, "winner-describe": {"*": "110"},
        "c-hand": {"*": "000", **c_hand}})
    archive = Archive(env.run_dir)
    archive.update_state(cap_raises=[{"at": "2026-12-21T10:00:00Z", "from_usd": 1400, "to_usd": 1450,
                                      "reason": "owner agreed"}],
                         holds_released=[{"reason": "sentinel_drift", "at": "x", "detail": "d", "released_at": "y",
                                          "release_reason": "checked"}])
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    out = env.run_dir / "finalists" / "analysis"
    report = read_json(out / "report.json")
    arms = report["arms"]
    assert set(arms) == {"winner", "base", "winner-describe", "c-hand"}
    assert arms["winner"]["pass_at_1_pp"] == 100.0 and arms["winner"]["interval_pp"] == [100.0, 100.0]
    assert arms["base"]["cost_per_trial_mean_usd"] == 1.25 and arms["base"]["cost_per_trial_median_usd"] == 1.25
    assert arms["c-hand"]["tasks_dropped"] == [T20[0]]
    assert report["verdict"]["verdict"] == "supported"
    c2 = report["comparisons"]["C2"]
    assert c2["dropped"] == {"c-hand": [T20[0]]} and c2["tasks_used"] == 19
    assert report["comparisons"]["C1"]["tasks_used"] == 20 and report["comparisons"]["C1"]["dropped"] == {}
    assert report["oracle"]["n_star"] == 3 and "bound" in report["oracle"]["label"]  # the base passes each task once
    oracle = _csv_rows(out / "oracle.csv")
    assert [r["N"] for r in oracle] == ["1", "2", "3"] and all("bound" in r["label"] for r in oracle)
    spend = report["spend"]
    assert spend["buckets"]["validation"]["usd"] == pytest.approx(3 * 0 + 2 * 40 * 1.25)
    assert spend["buckets"]["test"]["usd"] == pytest.approx((4 * 60 - 1 + 3) * 1.25)  # c-hand's 3 infra trials ran twice
    assert "estimated_share" in spend and spend["search_usd"] == pytest.approx(spend["buckets"]["validation"]["usd"])
    for label in ("sparse fixes", "diffuse effects"):
        assert isinstance(report["mde"][f"computed in E2 with the real analysis code (XP-40), {label}"]["full"], int)
    assert report["per_repository"]["C1"]["repositories"]
    assert ["raised cap", "1400 -> 1450", "owner agreed"] in report["deviations"]
    assert ["released hold", "sentinel_drift", "checked"] in report["deviations"]
    assert {c["id"]: c["outcome"] for c in report["candidates"]} == {
        "c000": "", "c001": "flagged", "c002": "rejected:below_parent_mean"}
    paired = {r["comparison"]: r for r in _csv_rows(out / "paired.csv")}
    assert "sign_test_p (exact, reporting only)" in paired["C1"]
    assert paired["C2"]["dropped_for"] == "c-hand: 1" and paired["C1"]["shown"] == "shown"
    activity = _csv_rows(out / "rule_activity.csv")
    refusals = {(r["arm"], r["hook"]): int(r["count"]) for r in activity
                if r["rule"] == "e9.probe" and r["effect"] == "refuse"}
    assert refusals == {("winner", "task.close"): 60}  # the activation of every winner trial, and no other arm
    assert {r["arm"] for r in activity} == {"winner", "base", "winner-describe", "c-hand"}  # fixture rules too
    per_task = _csv_rows(out / "per_task.csv")
    assert len(per_task) == 20 and per_task[1]["base scored"] == "2"
    assert "EVOLVE, selected, biased upward" in (out / "trajectory.csv").read_text()
    assert "task.verify" in (out / "changes.md").read_text()
    assert (out / "mde.csv").read_text().count("\n") == 5
    assert "| T13 | `per_repository.csv` |" in (out / "index.md").read_text()
    # repeatable, and the same numbers each time
    first = (out / "paired.csv").read_text()
    assert finalists.cmd_report(Args(env.run_dir)) == 0 and (out / "paired.csv").read_text() == first


def test_an_unfinished_call_is_not_analysed(tmp_path, monkeypatch):
    env = _run_to_test(tmp_path, monkeypatch, {"winner": {"*": "111"}})
    path = env.run_dir / "finalists" / "test" / "base" / "results.json"
    results = read_json(path)
    results["complete"] = False
    path.write_text(json.dumps(results))
    assert finalists.cmd_report(Args(env.run_dir)) == 2


# ------------------------------------------------------------------------------------- Q-E9-2, Q-E9-4 (free part)

def test_freeze_check_q_e9_2(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    add_candidate(env, "c001", status="rejected")
    stop_rounds(env)
    run = finalists.Run(env.run_dir, env.tree, Archive(env.run_dir), Archive(env.run_dir).config(), None, None)
    base = hashes.hash_version(env.tree / "decorum" / "versions" / "v000-base")
    chand = hashes.hash_version(env.tree / "decorum" / "versions" / "c-hand")
    prereg = f"- v000-base: {base} (2000-01-01)\n- c-hand: {chand}, frozen 2000-01-02\n"
    baseline = f"| v000-base | {base} |\n| c-hand | {chand} |\n"
    problems = finalists.freeze_check(run, prereg, baseline)
    assert problems == ["state.phase is rounds, not finalists"]
    run.archive.update_state(phase="finalists")
    assert finalists.freeze_check(run, prereg, baseline) == []
    late = prereg.replace("2000-01-02", "2999-01-01")
    assert any("not dated" in p for p in finalists.freeze_check(run, late, baseline))
    wrong = baseline.replace(chand, "0" * 64)
    assert any("baseline-results.md" in p for p in finalists.freeze_check(run, prereg, wrong))
    assert finalists.recorded_hash("c-hand-2 " + "a" * 64, "c-hand") == (None, None)


def test_describe_arm_summaries_q_e9_4():
    good = {"rule_modes": {"task.verify": "describe_only"},
            "rules": {"task.verify": {"by_hook": {"task.close": {"allow": 3, "refuse": 0}}}}}
    assert finalists.describe_arm_check([good, good], ["task.verify"]) == []
    extra = {"rule_modes": {"task.verify": "describe_only", "task.close": "describe_only"}, "rules": {}}
    refused = {"rule_modes": {"task.verify": "describe_only"},
               "rules": {"task.verify": {"by_hook": {"task.close": {"allow": 1, "refuse": 2}}}}}
    problems = finalists.describe_arm_check([extra, refused], ["task.verify"])
    assert len(problems) == 2 and "rule_modes" in problems[0] and "non-allow" in problems[1]
