"""Q-E9-6 (primary analysis and reporting rules), Q-E9-5 (report data, on fake data) and the free part of Q-E9-2
(freeze check), on the Silo-Bench surface: the test arms are the winner and the base, both Silo versions in silo
mode with every rule enforced, so the one planned comparison is C1 (docs/PRDs/evolver-silo/PLAN.md). A task's
"repository" is its dataset `repo`, `silo-bench/<task type>`, so the per-repository figures are per task type. 07 section 3, E9; 05 XP-23, XP-26, XP-28, XP-32, XP-37 to
XP-39, section 16.
"""

from __future__ import annotations

import csv
import json
from fractions import Fraction

import pytest

from e2_helpers import SILO_BASE, rule_change, rule_text, set_changes
from e9_support import Args, add_candidate, backend_for, pattern, stop_rounds, stopped_run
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


def test_a_c1_above_zero_is_supported():
    arms = {"winner": trials(WINNER), "base": trials({}, "100")}
    comps, verdict = analysed(arms)
    assert set(comps) == {"C1"} and comps["C1"].interval.low > 0 and comps["C1"].shown
    assert verdict == {"verdict": "supported", "reason": "C1 has a 95% interval above zero"}
    lines = finalists.conclusions(plan(), comps, verdict, {})
    assert lines[0].startswith("The claim is supported in this experiment: this evolved Silo version beat")
    assert any(line.startswith("C1 (winner minus base), shown: The evolved Silo version passed more") for line in lines)


def test_b_c1_including_zero_is_not_supported():
    arms = {"winner": trials({}, "100"), "base": trials({}, "100")}
    comps, verdict = analysed(arms)
    assert not comps["C1"].shown and comps["C1"].direction == "includes zero"
    assert verdict == {"verdict": "not supported", "reason": "the interval of C1 does not lie above zero"}
    lines = finalists.conclusions(plan(), comps, verdict, finalists._mde_figures())
    assert lines[0] == "The claim is not supported by this experiment."
    assert any(line.startswith("C1 (winner minus base), not shown: No difference") for line in lines)


def test_c_unscored_task_dropped_only_where_its_arm_is_used_and_no_pass_dropped():
    base = {t: "100" for t in TASKS}
    base["t02"] = "1-1"  # base misses its trial of t02 in pass 2: the task stays, y over 2 scored attempts
    base["t01"] = "III"  # no scored attempt of t01 in the base: dropped from C1 only
    arms = {"winner": trials(WINNER), "base": trials(base)}
    comps, _ = analysed(arms)
    assert comps["C1"].dropped["base"] == ["t01"] and "t01" not in comps["C1"].tasks and len(comps["C1"].tasks) == 11
    assert finalists.task_rates(arms["base"])["t02"] == 1
    summary = finalists.arm_summary(arms["base"], TASKS, 3, **KW)
    assert summary["tasks_scored"] == 11 and summary["tasks_dropped"] == ["t01"] and summary["unscored"] == 3
    assert summary["passes_over_10pct_unscored"] == []  # 1 of 12 per pass is 8.3%: not marked
    base["t05"] = "III"
    assert finalists.arm_summary(trials(base), TASKS, 3, **KW)["passes_over_10pct_unscored"] == [1, 2, 3]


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


def test_base_won_states_why_c1_is_missing():
    """XP-19: the base won VALIDATION: only the base was tested; the verdict says why C1 is missing."""
    p = plan(winner_is_base=True)
    comps, verdict = analysed({"base": trials({}, "110")}, p)
    assert set(comps) == {"C1"} and comps["C1"].status == "base_won"
    assert verdict == {"verdict": "not supported", "reason": "the base won VALIDATION, so no evolved version went "
                                                              "to TEST and C1 has no estimate (XP-19)"}
    text = "\n".join(finalists.conclusions(p, comps, verdict, {}))
    assert "did not produce a Silo version that beat the base on VALIDATION" in text
    assert "C1: no evolved version beat the base on VALIDATION (XP-19)." in text


def test_report_states_the_notes_and_no_rule_surface_comparison():
    comps, verdict = analysed({"winner": trials(WINNER), "base": trials({}, "100")})
    lines = finalists.conclusions(plan(), comps, verdict, {})
    assert any("biases the curve upward" in line for line in lines)
    assert any("`<arm>:test:1`" in line for line in lines)
    assert any("Both arms run in silo mode" in line and "only `rulebook.py` and `wiring.json` differ" in line
               for line in lines)
    assert not any(word in "\n".join(lines) for word in ("C2", "C3", "XP-36", "describe", "c-hand"))
    assert not hasattr(finalists, "XP36_LIMITS") and not hasattr(finalists, "describe_arm_check")


def test_c1_null_sentence_is_that_of_05_section_13_with_the_real_report():
    """05 section 13: "The test could detect about 18 points if the gain is concentrated on a few tasks, or about
    13 if it is spread over many (pilot: about 21 or 16)", formatted from `loop/tests/sim/reports/mde.json`."""
    mde = finalists._mde_figures()
    assert mde["schema_version"] == 2
    sparse = {d: mde["models"]["sparse_fix"]["designs"][d]["mde_pp_rounded"] for d in ("full", "pilot")}
    diffuse = {d: mde["models"]["logit_shift"]["designs"][d]["mde_pp_rounded"] for d in ("full", "pilot")}
    assert (sparse, diffuse) == ({"full": 18, "pilot": 21}, {"full": 13, "pilot": 16})
    same = {"winner": trials({}, "100"), "base": trials({}, "100")}
    for tier, s, d in (("full", 18, 13), ("pilot", 21, 16)):
        comps, verdict = analysed(same, plan(tier=tier))
        lines = finalists.conclusions(plan(tier=tier), comps, verdict, mde)
        expected = (f"No difference between the evolved Silo version and the base version was detected. The test could "
                    f"detect about {s} points if the gain is concentrated on a few tasks, or about {d} if it is "
                    "spread over many; smaller effects are not excluded")
        assert any(expected in line for line in lines), lines
    assert finalists.mde_text({}, "pilot") == "<MDE from E2> points"


def test_pilot_verdict_cannot_be_made():
    comps, verdict = analysed({"winner": trials(WINNER), "base": trials({}, "100")}, plan(tier="pilot"))
    assert verdict["verdict"] == "not made" and set(comps) == {"C1"} and comps["C1"].interval is not None


def test_mcnemar_exact_copied_from_he():
    assert finalists.mcnemar_exact(0, 0) == 1.0
    assert finalists.mcnemar_exact(5, 1) == pytest.approx(0.21875)
    assert finalists.mcnemar_exact(10, 0) == pytest.approx(2 * 0.5**10)


# ------------------------------------------------------------------------------------ run level: (c), (d), Q-E9-5

def _run_to_test(tmp_path, monkeypatch, test_outcomes: dict, cost_usd: float = 1.25):
    env = stopped_run(tmp_path, monkeypatch)
    add_candidate(env, "c001", full=pattern(1, 20), fresh=pattern(1, 18),
                  files={"rulebook.py": (SILO_BASE / "rulebook.py").read_text() + rule_text()})
    set_changes(Archive(env.run_dir).version_dir("c001"), [rule_change()])  # as the proposer records its change
    add_candidate(env, "c002", status="rejected", parent="c001")
    stop_rounds(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(
        env, outcomes={"c001": {"*": "11"}, "c000": {"*": "10"}}, cost_usd=cost_usd)) == 0
    tb = backend_for(env, outcomes=test_outcomes, cost_usd=cost_usd)
    assert finalists.cmd_test(Args(env.run_dir), backend=tb) == 0
    return env


def _csv_rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def test_report_data_bundle_q_e9_5(tmp_path, monkeypatch):
    from e1_support import TASKS as T20
    base = {T20[0]: "III", T20[1]: "1-1"}  # (c) at run level: one task with no scored attempt in the base, and one
    env = _run_to_test(tmp_path, monkeypatch, {  # missing a trial in pass 2; the call still finished (complete)
        "winner": {"*": "111"}, "base": {"*": "100", **base}})
    archive = Archive(env.run_dir)
    archive.update_state(cap_raises=[{"at": "2026-12-21T10:00:00Z", "from_usd": 1400, "to_usd": 1450,
                                      "reason": "owner agreed"}],
                         holds_released=[{"reason": "sentinel_drift", "at": "x", "detail": "d", "released_at": "y",
                                          "release_reason": "checked"}])
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    out = env.run_dir / "finalists" / "analysis"
    report = read_json(out / "report.json")
    arms = report["arms"]
    assert set(arms) == {"winner", "base"}
    assert arms["winner"]["pass_at_1_pp"] == 100.0 and arms["winner"]["interval_pp"] == [100.0, 100.0]
    assert arms["base"]["cost_per_trial_mean_usd"] == 1.25 and arms["base"]["cost_per_trial_median_usd"] == 1.25
    assert arms["base"]["tasks_dropped"] == [T20[0]]
    assert report["verdict"]["verdict"] == "supported" and set(report["comparisons"]) == {"C1"}
    c1 = report["comparisons"]["C1"]
    assert c1["dropped"] == {"base": [T20[0]]} and c1["tasks_used"] == 19
    oracle = _csv_rows(out / "oracle.csv")
    assert [r["N"] for r in oracle] == ["1", "2", "3"] and all("bound" in r["label"] for r in oracle)
    spend = report["spend"]
    assert spend["buckets"]["validation"]["usd"] == pytest.approx(3 * 0 + 2 * 40 * 1.25)
    assert spend["buckets"]["test"]["usd"] == pytest.approx((2 * 60 - 1 + 3) * 1.25)  # the base's 3 infra trials ran twice
    assert "estimated_share" in spend and spend["search_usd"] == pytest.approx(spend["buckets"]["validation"]["usd"])
    assert report["per_repository"]["C1"]["repositories"]
    assert ["raised cap", "1400 -> 1450", "owner agreed"] in report["deviations"]
    assert ["released hold", "sentinel_drift", "checked"] in report["deviations"]
    assert {c["id"]: c["outcome"] for c in report["candidates"]} == {
        "c000": "", "c001": "flagged", "c002": "rejected:below_parent_mean"}
    paired = {r["comparison"]: r for r in _csv_rows(out / "paired.csv")}
    assert set(paired) == {"C1"} and paired["C1"]["dropped_for"] == "base: 1" and paired["C1"]["shown"] == "shown"
    assert "sign_test_p (exact, reporting only)" in paired["C1"]
    activity = _csv_rows(out / "behaviour_activity.csv")  # T11: the teams' behaviour per arm
    assert {r["arm"] for r in activity} <= {"winner", "base"}
    assert all(set(r) == {"arm", "measure", "scope", "count"} for r in activity)
    per_task = _csv_rows(out / "per_task.csv")
    assert len(per_task) == 20 and per_task[1]["base scored"] == "2"
    assert "EVOLVE, selected, biased upward" in (out / "trajectory.csv").read_text()
    changes = (out / "changes.md").read_text()
    assert "The evolved files: `rulebook.py`" in changes
    assert "- rule `rulebook.py:hear_before_finalize`: added a rule" in changes
    assert "C1, C2" not in (out / "verdict.json").read_text()
    # repeatable, and the same numbers each time
    first = (out / "paired.csv").read_text()
    assert finalists.cmd_report(Args(env.run_dir)) == 0 and (out / "paired.csv").read_text() == first


def test_behaviour_activity_of_an_arm():
    """T11: `behaviour.profile` summed over an arm's trials, read through each trial's `trial_dir` (the trial
    folder or its `agent/decorum/`); a trial without summary.json adds nothing."""
    from pathlib import Path
    fixture = Path(__file__).resolve().parent / "fixtures" / "trial-silo"  # one scripted team run: 3 rounds, 10 posts
    rows = finalists._behaviour_activity([{"trial_dir": str(fixture)}, {"trial_dir": str(fixture / "agent" /
                                                                                         "decorum")},
                                          {"trial_dir": "/nonexistent"}])
    assert rows[("team runs", "all")] == 2 and rows[("rounds", "all")] == 6 and rows[("messages", "delivered")] == 20
    assert rows[("actions", "post")] == 20 and rows[("actions", "finalize")] == 10 and rows[("replies", "all")] == 30
    assert rows[("blocks", "by rules")] == 0 and rows[("blocks", "by the wiring")] == 0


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
    name = run.archive.get("c000")["version_name"]  # the Silo base, the one frozen version of this arm
    folder = finalists.frozen_version_dir(run, name)
    base = hashes.hash_version(folder)
    prereg, baseline = f"- {name}: {base} (2000-01-01)\n", f"| {name} | {base} |\n"
    problems = finalists.freeze_check(run, prereg, baseline)
    assert problems == ["state.phase is rounds, not finalists"]
    run.archive.update_state(phase="finalists")
    assert finalists.freeze_check(run, prereg, baseline) == []
    wrong = baseline.replace(base, "0" * 64)
    assert any("baseline-results.md" in p for p in finalists.freeze_check(run, prereg, wrong))
    assert finalists.recorded_hash(f"{name}-2 " + "a" * 64, name) == (None, None)
