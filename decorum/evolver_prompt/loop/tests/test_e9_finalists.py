"""Q-E9-1: `finalists.py` on fakes (07 section 3, E9; 02 sections 5.14, 5.15, 6.6, 7, 12; 05 XP-16 to XP-36).

Pure parts (finalist choice, the winner rule, `delta_rules`, the command lines, the caps, the bootstrap and the
best-of-N bound) are tested on hand-built inputs; the commands `finalists`, `test` and `report` on a run built on
the E1 fakes, with the one fake backend scripted for the VALIDATION and TEST calls (`e9_support.backend_for`).
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import pytest

from e1_support import config
from e9_support import (RULE, Args, add_candidate, backend_for, lines, pattern, started, stop_rounds, stopped_run,
                        write_attempts)
from loop import evolve, finalists, hashes
from loop.archive import Archive, read_json
from loop.backend import Backend, EvalRequest

W_RULE = "task.verify"  # added by the winner
BUILTIN = "task.close"  # a built-in rule the winner changes


def _meta(cid: str, status: str = "flagged", parent: str | None = "c000") -> dict:
    return {"id": cid, "parent": None if cid == "c000" else parent, "status": status, "outcome": None}


def _att(cid: str, task: str, stage: str, ok: bool, for_candidate: str | None = None) -> dict:
    return {"candidate": cid, "task": task, "stage": stage, "for_candidate": for_candidate, "pass": ok,
            "scored": True}


def _pass(cid: str, stage: str, passes: int, tasks: list[str]) -> list[dict]:
    return [_att(cid, t, stage, i < passes) for i, t in enumerate(tasks)]


# ------------------------------------------------------------------------------------------ pure: XP-16, XP-18

def test_finalists_are_top_two_by_fresh_score_not_stage2_total():
    """XP-16: three flagged versions; c001's stage 2 pass passed every task but its fresh pass only 15, so it ranks
    by 15 and is not a finalist; the pilot takes the best flagged version only."""
    tasks = [f"t{i:02d}" for i in range(20)]
    attempts = {
        "c000": _pass("c000", "noise", 14, tasks) + _pass("c000", "noise", 14, tasks),
        "c001": _pass("c001", "full", 20, tasks) + _pass("c001", "fresh", 15, tasks),
        "c002": _pass("c002", "full", 17, tasks) + _pass("c002", "fresh", 17, tasks),
        "c003": _pass("c003", "full", 16, tasks) + _pass("c003", "fresh", 16, tasks),
    }
    metas = [_meta("c000"), _meta("c001"), _meta("c002"), _meta("c003")]
    picks = finalists.pick_finalists(metas, attempts, tasks, top_k=2)
    assert picks.finalists == ["c002", "c003", "c000"]
    assert picks.scores["c001"] == 15 and picks.scores["c000"] == 14
    assert finalists.pick_finalists(metas, attempts, tasks, top_k=1).finalists == ["c002", "c000"]


def test_finalist_ties_follow_sel2_and_none_flagged_means_no_validation():
    tasks = ["a", "b"]
    attempts = {c: _pass(c, "fresh", 1, tasks) for c in ("c001", "c002", "c003")}
    attempts["c000"] = _pass("c000", "noise", 1, tasks)
    metas = [_meta("c000"), _meta("c001"), _meta("c002"), _meta("c003"),
             _meta("c004", "rejected", parent="c001")]  # c001 has a child: it ranks after c002 at an equal score
    assert finalists.pick_finalists(metas, attempts, tasks, top_k=2).evolved == ["c002", "c003"]
    none = finalists.pick_finalists([_meta("c000"), _meta("c001", "rejected")], attempts, tasks, top_k=2)
    assert none.finalists == [] and none.evolved == []


def test_provisional_score_when_the_fresh_pass_is_missing():
    """XP-16: a flagged version whose fresh pass could not run is ranked on what it has (its stage 2 trials)."""
    tasks = ["a", "b", "c"]
    attempts = {"c000": _pass("c000", "noise", 1, tasks), "c001": _pass("c001", "full", 2, tasks)}
    picks = finalists.pick_finalists([_meta("c000"), _meta("c001")], attempts, tasks, top_k=2)
    assert picks.scores["c001"] == 2 and picks.provisional["c001"] is True and picks.provisional["c000"] is False


def test_winner_rule_strictly_above_base_and_ties():
    ev = {"c001": Fraction(15), "c002": Fraction(17), "c003": Fraction(17)}
    assert finalists.choose_winner({"c001": Fraction(12), "c002": Fraction(13), "c000": Fraction(11)}, ev) == \
        ("c002", False)
    assert finalists.choose_winner({"c002": Fraction(11), "c000": Fraction(11)}, ev) == ("c000", True)  # tie: base
    assert finalists.choose_winner({"c002": Fraction(9), "c000": Fraction(11)}, ev) == ("c000", True)
    # ties between evolved versions: higher EVOLVE score, then lower id
    assert finalists.choose_winner({"c001": Fraction(13), "c002": Fraction(13), "c000": Fraction(1)}, ev)[0] == "c002"
    assert finalists.choose_winner({"c003": Fraction(13), "c002": Fraction(13), "c000": Fraction(1)}, ev)[0] == "c002"
    assert finalists.choose_winner({"c000": Fraction(5)}, ev) == ("c000", True)


def test_validation_score_is_the_sum_of_rates_over_scored_attempts():
    trials = [{"task": "a", "attempt": 1, "pass": True, "scored": True},
              {"task": "a", "attempt": 2, "pass": False, "scored": False},  # infra: not scored
              {"task": "b", "attempt": 1, "pass": False, "scored": True},
              {"task": "b", "attempt": 2, "pass": True, "scored": True},
              {"task": "c", "attempt": 1, "pass": False, "scored": False},
              {"task": "c", "attempt": 2, "pass": False, "scored": False}]
    score, totals, scored = finalists.validation_score(trials, ["a", "b", "c"])
    assert score == Fraction(3, 2) and totals == [1, 1] and scored == 3


def test_delta_rules_returns_exactly_the_added_and_changed_rule_keys(tmp_path):
    base, winner = tmp_path / "base", tmp_path / "winner"
    for d in (base, winner):
        (d / "rules").mkdir(parents=True)
    for key in ("task.close", "thread.post", "team.max", "member.idle"):
        (base / "rules" / f"{key}.ts").write_text(f"// {key}\n")
        (base / "rules" / f"{key}.test.ts").write_text(f"// test {key}\n")
    (base / "rulebook.yaml").write_text("limits: {wall_clock_sec: 1800}\nforum: {team.max: 4}\n")
    for p in base.rglob("*"):
        if p.is_file():
            (winner / p.relative_to(base)).write_text(p.read_text())
    (winner / "rules" / "task.verify.ts").write_text("// added\n")            # added rule
    (winner / "rules" / "task.close.ts").write_text("// changed built-in\n")  # changed built-in rule
    (winner / "rules" / "thread.post.test.ts").write_text("// test only\n")   # a test file only: not a rule
    (winner / "rules" / "member.idle.ts").unlink()                            # deleted: cannot be described
    (winner / "rulebook.yaml").write_text("limits: {wall_clock_sec: 1800}\nforum: {team.max: 5}\n")  # a value
    assert finalists.delta_rules(winner, base) == ["task.close", "task.verify"]
    values_only = tmp_path / "values"
    for p in base.rglob("*"):
        if p.is_file():
            (values_only / p.relative_to(base)).parent.mkdir(parents=True, exist_ok=True)
            (values_only / p.relative_to(base)).write_text(p.read_text())
    (values_only / "rulebook.yaml").write_text("forum: {team.max: 6}\n")
    assert finalists.delta_rules(values_only, base) == []


# ------------------------------------------------------------------------------------- pure: XP-22, EA-41, EA-52

def _req(**kw) -> EvalRequest:
    base = dict(version_dir=Path("R/candidates/c004/version"), dataset=Path("decorum/evolver_prompt/splits/test-30.json"),
                out=Path("R/finalists/test/winner"), bucket="test", candidate="winner", concurrency=1,
                max_cost_usd=175.5, version_sha256="0" * 64, attempts=3)
    base.update(kw)
    return EvalRequest(**base)


def _flags(line: list[str]) -> dict:
    """flag -> value(s) of a command line after its two positional arguments."""
    out: dict = {}
    i = 3
    while i < len(line):
        flag = line[i]
        if i + 1 < len(line) and not line[i + 1].startswith("--"):
            out.setdefault(flag, []).append(line[i + 1])
            i += 2
        else:
            out.setdefault(flag, []).append(True)
            i += 1
    return out


def test_command_lines_carry_the_flags_of_xp22():
    """`Backend.command` with the request's mode and rule modes gives the flags of 05 XP-22 (and nothing else)."""
    backend = Backend(None, label="local", kernel_sha256="0" * 64, harness_commit="", retry_infra=1,
                      concurrency_total=5, lock_path="/nonexistent", evaluate_sh=Path("evaluate.sh"))
    line = backend.command(_req())
    assert line[:3] == ["evaluate.sh", "R/candidates/c004/version", "decorum/evolver_prompt/splits/test-30.json"]
    assert _flags(line) == {"--mode": ["forum"], "--rule-mode": ["all=enforce"], "--backend": ["local"],
                            "--attempts": ["3"], "--concurrency": ["1"], "--retry-infra": ["1"],
                            "--no-manifest-write": [True], "--max-cost-usd": ["175.5000"],
                            "--out": ["R/finalists/test/winner"]}
    describe = _req(out=Path("R/finalists/test/winner-describe"),
                    rule_modes=(("task.close", "describe_only"), ("task.verify", "describe_only")))
    assert _flags(backend.command(describe))["--rule-mode"] == ["task.close=describe_only",
                                                                 "task.verify=describe_only"]
    single = _req(version_dir=Path("decorum/versions/v000-base"), mode="single", attempts=1, resume=True)
    flags = _flags(backend.command(single))
    assert flags["--mode"] == ["single"] and flags["--rule-mode"] == ["all=enforce"] and flags["--resume"] == [True]
    assert flags["--attempts"] == ["1"]
    for flag in ("--tasks", "--abort-after-invalid", "--allow-unlocked"):
        assert flag not in flags


def test_window_caps_are_the_smaller_of_the_arm_cap_and_money_left_per_arm():
    assert finalists.window_caps(1000.0, [175.5] * 4) == evolve.arm_caps(1000.0, 175.5, 4) == [175.5] * 4
    assert finalists.window_caps(400.0, [175.5] * 4) == [100.0] * 4
    # different arm caps (an optional arm at 1 attempt): each arm only takes its share of what is left
    assert finalists.window_caps(300.0, [175.5, 175.5, 58.5]) == [100.0, 100.0, 58.5]
    assert finalists.window_concurrency(5, 4) == 1 and finalists.window_concurrency(10, 4) == 2
    with pytest.raises(finalists.FinalistsError):
        finalists.window_concurrency(5, 6)


def test_bootstrap_is_seeded_and_gives_the_same_interval_every_run():
    a = [1, 0.5, 1, 0, 2 / 3, 1, 0, 1] * 4
    b = [0, 0.5, 1, 0, 1 / 3, 1, 0, 0] * 4
    first = finalists.paired_bootstrap(a, b, resamples=10000, seed=20261201)
    assert first == finalists.paired_bootstrap(a, b, resamples=10000, seed=20261201)
    assert finalists.paired_bootstrap(a, b, resamples=40, seed=1) != finalists.paired_bootstrap(a, b, resamples=40, seed=7)
    assert first.estimate == pytest.approx(100 * (sum(a) - sum(b)) / len(a))
    assert first.low < first.estimate < first.high
    flat = finalists.paired_bootstrap([1, 0, 1], [1, 0, 1], resamples=100, seed=1)
    assert flat == (0.0, 0.0, 0.0)


def test_best_of_n_bound_matches_a_hand_computed_case():
    counts = {"t1": (3, 1), "t2": (3, 0), "t3": (3, 3), "t4": (2, 1), "t5": (0, 0)}  # t5 has no scored attempt
    assert finalists.best_of_n_bound(counts, 1) == (Fraction(1, 3) + 0 + 1 + Fraction(1, 2)) / 4
    assert finalists.best_of_n_bound(counts, 2) == (Fraction(2, 3) + 0 + 1 + 1) / 4  # 1 - C(2,2)/C(3,2) = 2/3
    assert finalists.best_of_n_bound(counts, 3) == Fraction(3, 4)  # t4 has 2 < 3 attempts: counts both
    curve = {n: finalists.best_of_n_bound(counts, n) for n in (1, 2, 3)}
    assert finalists.n_star(curve, Fraction(2, 3)) == 2
    assert finalists.n_star(curve, Fraction(9, 10)) == "above 3"


# --------------------------------------------------------------------------------------- the commands on fakes

def _three_flagged(env, *, winner_files=None):
    """c001: stage 2 passed 20 but the fresh pass 15; c002 fresh 18 (adds task.verify, changes task.close, changes a
    rulebook value); c003 fresh 17; c004 rejected."""
    add_candidate(env, "c001", full=pattern(1, 20), fresh=pattern(1, 15),
                  files={"rules/thread.post.ts": RULE.format(tag="c001")})
    files = winner_files if winner_files is not None else {
        f"rules/{W_RULE}.ts": RULE.format(tag="new"), f"rules/{W_RULE}.test.ts": "// test\n",
        f"rules/{BUILTIN}.ts": RULE.format(tag="changed")}
    add_candidate(env, "c002", full=pattern(1, 19), fresh=pattern(1, 18), files=files)
    with open(env.run_dir / "candidates" / "c002" / "version" / "rulebook.yaml", "a") as f:
        f.write("# a changed rulebook value\n")
    meta_path = env.run_dir / "candidates" / "c002" / "meta.json"
    meta = read_json(meta_path)
    meta["version_sha256"] = hashes.hash_version(env.run_dir / "candidates" / "c002" / "version")
    meta_path.write_text(json.dumps(meta))
    add_candidate(env, "c003", full=pattern(1, 18), fresh=pattern(1, 17),
                  files={"rules/team.max.ts": RULE.format(tag="c003")})
    add_candidate(env, "c004", status="rejected", files={"rules/team.min.ts": RULE.format(tag="c004")})
    stop_rounds(env)


def _snapshot(path: Path) -> dict[str, bytes]:
    return {str(p.relative_to(path)): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()}


def test_finalists_test_and_report_with_an_evolved_winner(tmp_path, monkeypatch, capsys):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    before = _snapshot(env.run_dir / "candidates")
    outside_before = {p for p in _snapshot(env.run_dir) if not p.startswith("finalists/")}
    backend = backend_for(env, outcomes={"c002": {"*": "11"}, "c003": {"*": "10"}, "c000": {"*": "10"}})
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 0
    # the validation window: c002, c003 and c000, 2 passes each, every rule enforced, one window (EA-52)
    assert started(env, "validation") == ["c002", "c003", "c000"]
    assert sum(c["concurrency"] for c in backend.calls) <= 5
    assert all(c["mode"] == "forum" and c["rule_modes"] == {"all": "enforce"} and c["attempts"] == 2
               for c in backend.calls)
    for line in lines(backend, "validation").values():
        assert line[3:7] == ["--mode", "forum", "--rule-mode", "all=enforce"]
        assert line[line.index("--attempts") + 1] == "2"
        assert float(line[line.index("--max-cost-usd") + 1]) == 78.0  # min(78, left / finalists)
        assert "/finalists/validation/" in line[line.index("--out") + 1]
    validation = read_json(env.run_dir / "finalists" / "validation.json")
    assert set(validation) == {"schema_version", "dataset", "finalists", "winner", "winner_is_base"}
    assert validation["dataset"].startswith("validation-20@")
    assert validation["winner"] == "c002" and validation["winner_is_base"] is False
    assert list(validation["finalists"]) == ["c002", "c003", "c000"]
    assert validation["finalists"]["c002"] == {
        "version_sha256": Archive(env.run_dir).get("c002")["version_sha256"], "evolve_score": 18.0,
        "totals": [20, 20], "scored": 40, "score": 20.0}
    assert validation["finalists"]["c000"]["totals"] == [20, 0] and validation["finalists"]["c000"]["score"] == 10.0
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert set(plan) == {"schema_version", "tier", "finalists", "winner", "winner_is_base", "describe_rules", "arms",
                         "kernel_sha256", "harness_commit", "seed", "test"}
    assert plan["finalists"] == ["c002", "c003", "c000"] and plan["winner"] == "c002"
    assert plan["describe_rules"] == [BUILTIN, W_RULE]
    assert plan["test"] == {"started_at": None, "completed_at": None}
    names = [a["name"] for a in plan["arms"]]
    assert sorted(names) == sorted(["winner", "base", "winner-describe", "c-hand"])
    assert names == finalists.start_order(names, 20261201)
    arms = {a["name"]: a for a in plan["arms"]}
    assert arms["winner-describe"]["rule_modes"] == {BUILTIN: "describe_only", W_RULE: "describe_only"}
    assert arms["winner"]["version"] == arms["winner-describe"]["version"] == "candidates/c002/version"
    assert arms["c-hand"]["version"] == "decorum/versions/c-hand"
    for a in plan["arms"]:
        assert set(a) == {"name", "version", "version_sha256", "mode", "rule_modes", "attempts", "concurrency",
                          "cap_usd", "out"}
        assert a["attempts"] == 3 and a["concurrency"] == 1 and a["cap_usd"] == 175.5
        assert a["out"] == f"finalists/test/{a['name']}"
    assert "winner c002" in capsys.readouterr().out

    test_backend = backend_for(env, outcomes={"winner": {"*": "111"}, "base": {"*": "100"},
                                              "winner-describe": {"*": "110"}, "c-hand": {"*": "000"}})
    assert finalists.cmd_test(Args(env.run_dir), backend=test_backend) == 0
    by_arm = lines(test_backend, "test")
    assert started(env, "test") == names  # started in the seeded order, one window
    calls = {c["out"].rsplit("/", 1)[1]: c for c in test_backend.calls}
    assert calls["winner-describe"]["rule_modes"] == {BUILTIN: "describe_only", W_RULE: "describe_only"}
    results = read_json(env.run_dir / "finalists" / "test" / "winner-describe" / "results.json")
    assert results["rule_mode"] == "per_rule" and results["rule_modes"] == calls["winner-describe"]["rule_modes"]
    assert [len(e["trials"]) for e in results["attempts"]] == [20, 20, 20]
    describe_line = by_arm["winner-describe"]
    modes = [describe_line[i + 1] for i, x in enumerate(describe_line) if x == "--rule-mode"]
    assert modes == [f"{BUILTIN}=describe_only", f"{W_RULE}=describe_only"]  # one per key, no other rule mode
    for name in ("winner", "base", "c-hand"):
        assert [by_arm[name][i + 1] for i, x in enumerate(by_arm[name]) if x == "--rule-mode"] == ["all=enforce"]
    for line in by_arm.values():
        assert line[line.index("--attempts") + 1] == "3"
        assert float(line[line.index("--max-cost-usd") + 1]) == 175.5
    assert sum(c["concurrency"] for c in test_backend.calls) <= 5
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert plan["test"]["started_at"] and plan["test"]["completed_at"]
    assert env.state()["phase"] == "test"
    fps = [fp for fp in env.fingerprints() if fp["out"].startswith("finalists/")]
    assert len(fps) == 7 and {fp["bucket"] for fp in fps} == {"validation", "test"}
    spend = env.spend()
    assert {e["id"] for e in spend["entries"] if e["bucket"] == "test"} == {f"{n}:test:1" for n in names}
    # a second test is refused
    assert finalists.cmd_test(Args(env.run_dir), backend=test_backend) == 2

    assert finalists.cmd_report(Args(env.run_dir)) == 0
    analysis = env.run_dir / "finalists" / "analysis"
    for name in ("arms.csv", "paired.csv", "per_task.csv", "per_repository.csv", "oracle.csv", "rule_activity.csv",
                 "spend.csv", "validation.csv", "rounds.csv", "trajectory.csv", "lineage.csv", "mde.csv",
                 "deviations.csv", "changes.md", "conclusions.md", "breakeven.md", "verdict.json", "report.json",
                 "index.md", "splits.json", "noise.json", "simulation.json"):
        assert (analysis / name).exists(), name
    report = read_json(analysis / "report.json")
    assert report["verdict"]["verdict"] == "supported"
    assert report["comparisons"]["C1"]["estimate_pp"] == pytest.approx(200 / 3, abs=1e-3)
    # nothing written under candidates/; outside finalists/ only the run's own ledger, state and host files
    assert _snapshot(env.run_dir / "candidates") == before
    changed = {p for p in _snapshot(env.run_dir) if not p.startswith("finalists/")} - outside_before
    assert changed <= {"host/fingerprints.jsonl"}
    # a proposer session cannot start afterwards: `run` refuses once the phase has left rounds
    assert evolve.main(["run", "--run", str(env.run_dir)]) == 2


def test_base_wins_validation_no_evolved_version_in_the_plan(tmp_path, monkeypatch, capsys):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    backend = backend_for(env, outcomes={"c002": {"*": "10"}, "c003": {"*": "01"}, "c000": {"*": "10"}})
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 0
    out = capsys.readouterr().out
    assert "did not produce a rulebook that beat the base on VALIDATION" in out and "base is final" in out
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert plan["winner"] == "c000" and plan["winner_is_base"] is True and plan["describe_rules"] == []
    arms = {a["name"]: a for a in plan["arms"]}
    assert set(arms) == {"base", "base-describe", "c-hand"}
    assert arms["base-describe"]["rule_modes"] == {"all": "describe_only"}
    for a in plan["arms"]:  # no evolved version in any role
        assert a["version"] in ("candidates/c000/version", "decorum/versions/c-hand")
    evolved = {"c001", "c002", "c003", "c004"}
    assert not evolved & {plan["winner"]} and not any(e in json.dumps(plan["arms"]) for e in evolved)
    test_backend = backend_for(env, outcomes={"base": {"*": "110"}, "base-describe": {"*": "100"},
                                              "c-hand": {"*": "100"}})
    assert finalists.cmd_test(Args(env.run_dir), backend=test_backend) == 0
    line = lines(test_backend, "test")["base-describe"]
    assert [line[i + 1] for i, x in enumerate(line) if x == "--rule-mode"] == ["all=describe_only"]
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    report = read_json(env.run_dir / "finalists" / "analysis" / "report.json")
    assert report["verdict"]["verdict"] == "not supported"
    assert report["comparisons"]["C1"]["status"] == "base_won"
    assert report["comparisons"]["C2"]["a"] == "base" and report["comparisons"]["C3"]["b"] == "base-describe"
    text = (env.run_dir / "finalists" / "analysis" / "conclusions.md").read_text()
    assert "no evolved version beat the base on VALIDATION" in text and "Validation selection is noisy" in text


def test_none_flagged_skips_validation(tmp_path, monkeypatch, capsys):
    env = stopped_run(tmp_path, monkeypatch)
    add_candidate(env, "c001", status="rejected")
    stop_rounds(env)
    backend = backend_for(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 0
    assert backend.calls == []
    assert "VALIDATION is not run and the base is final" in capsys.readouterr().out
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert plan["finalists"] == [] and plan["winner"] == "c000"
    assert read_json(env.run_dir / "finalists" / "validation.json")["finalists"] == {}


PILOT = {"run": {"slug": "r1", "seed": 20261201, "kind": "main", "tier": "pilot"},
         "finalists": {"top_k": 1, "validation_passes": 1},
         "test": {"attempts": 2, "arms": ["winner", "base"], "optional_arms": [], "comparison_version": "c-hand"}}


def _pilot_budget(root):
    return {"run_usd": 600, "rounds_usd": 270,
            "stage_caps_usd": {**config(root)["budget"]["stage_caps_usd"], "validation_arm": 39, "test_arm": 117,
                               "noise": 115}}


def test_pilot_minimal_validation_and_a_base_win_writes_no_test(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch, cfg_overrides={**PILOT, "budget": _pilot_budget(tmp_path)})
    _three_flagged(env)
    backend = backend_for(env, outcomes={"c002": {"*": "0"}, "c000": {"*": "1"}})
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 0
    assert started(env, "validation") == ["c002", "c000"]  # the best flagged version and the base
    for line in lines(backend, "validation").values():
        assert line[line.index("--attempts") + 1] == "1"
        assert float(line[line.index("--max-cost-usd") + 1]) == 39.0
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert plan["tier"] == "pilot" and plan["finalists"] == ["c002", "c000"]
    assert plan["winner_is_base"] is True and plan["arms"] == []
    assert finalists.cmd_test(Args(env.run_dir), backend=backend_for(env)) == 2  # no test
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    report = read_json(env.run_dir / "finalists" / "analysis" / "report.json")
    assert report["test"] == "not run" and report["tier"] == "pilot"
    assert ["pilot tier (a signed deviation, XP-43)", "", ""] in report["deviations"]


def test_pilot_evolved_winner_two_arms_two_passes(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch, cfg_overrides={**PILOT, "budget": _pilot_budget(tmp_path)})
    _three_flagged(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(
        env, outcomes={"c002": {"*": "1"}, "c000": {"*": "0"}})) == 0
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert sorted(a["name"] for a in plan["arms"]) == ["base", "winner"]
    assert all(a["attempts"] == 2 and a["cap_usd"] == 117.0 for a in plan["arms"])
    tb = backend_for(env, outcomes={"winner": {"*": "11"}, "base": {"*": "10"}})
    assert finalists.cmd_test(Args(env.run_dir), backend=tb) == 0
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    report = read_json(env.run_dir / "finalists" / "analysis" / "report.json")
    assert report["verdict"]["verdict"] == "not made"
    assert set(report["oracle"]["curve_pp"]) == {"1", "2"} or set(report["oracle"]["curve_pp"]) == {1, 2}


def test_values_only_winner_has_no_describe_arm(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env, winner_files={})  # c002 changes a rulebook value only
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(
        env, outcomes={"c002": {"*": "11"}, "c003": {"*": "10"}, "c000": {"*": "10"}})) == 0
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert plan["winner"] == "c002" and plan["describe_rules"] == []
    assert sorted(a["name"] for a in plan["arms"]) == ["base", "c-hand", "winner"]
    assert finalists.cmd_test(Args(env.run_dir), backend=backend_for(
        env, outcomes={"winner": {"*": "111"}, "base": {"*": "100"}, "c-hand": {"*": "000"}})) == 0
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    report = read_json(env.run_dir / "finalists" / "analysis" / "report.json")
    assert report["comparisons"]["C3"]["status"] == "not_testable"
    assert report["verdict"]["verdict"] == "not supported"
    assert "C3: not testable for this winner" in (env.run_dir / "finalists" / "analysis" / "conclusions.md").read_text()


# ------------------------------------------------------------------------------------------------ refusals

def test_commands_refuse_during_rounds_under_a_hold_and_in_a_setup_run(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    archive = Archive(env.run_dir)
    archive.update_state(stop=None)  # phase rounds, no stop
    backend = backend_for(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 2
    assert finalists.cmd_test(Args(env.run_dir), backend=backend) == 2
    assert finalists.cmd_report(Args(env.run_dir)) == 2
    archive.update_state(stop={"reason": "max_rounds", "at": "2026-12-20T09:00:00Z"},
                         hold={"reason": "sentinel_drift", "at": "2026-12-20T09:00:00Z", "detail": "x"})
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 4
    archive.update_state(hold=None)
    assert finalists.cmd_test(Args(env.run_dir), backend=backend) == 2  # no plan yet
    assert backend.calls == []
    assert not (env.run_dir / "finalists" / "plan.json").exists()


def test_setup_run_refuses_finalists_and_test(tmp_path, monkeypatch):
    setup = {"run": {"slug": "setup", "seed": 20261201, "kind": "setup", "tier": "full"}}
    env = stopped_run(tmp_path, monkeypatch, cfg_overrides=setup)
    stop_rounds(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(env)) == 2
    assert finalists.cmd_test(Args(env.run_dir), backend=backend_for(env)) == 2
    assert not (env.run_dir / "finalists").exists()


def test_unlocked_results_are_refused(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    backend = backend_for(env, outcomes={"c002": {"*": "11"}}, unlocked=("c003",))
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 2
    assert not (env.run_dir / "finalists" / "plan.json").exists()


def test_validation_results_with_other_models_are_not_combined(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    backend = backend_for(env, outcomes={"c002": {"*": "11"}},
                          models_for={"c003": {"manager": "other/model", "member": "other/model"}})
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 2  # XP-27
    assert not (env.run_dir / "finalists" / "plan.json").exists()


def test_a_model_change_during_validation_holds_before_the_plan(tmp_path, monkeypatch):
    """EA-46, XP-44: a returned model id that differs from the baseline sets the hold model_changed; VALIDATION
    stops with exit 4 before the plan is written, and runs on after release-hold."""
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    calls_so_far = len(env.fingerprints())
    backend = backend_for(env, outcomes={"c002": {"*": "11"}, "c003": {"*": "10"}, "c000": {"*": "10"}},
                          models_returned=[[calls_so_far + 2, ["other/x"]]])
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 4
    assert env.state()["hold"]["reason"] == "model_changed"
    assert not (env.run_dir / "finalists" / "plan.json").exists()
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(env)) == 4  # refused under the hold
    assert evolve.main(["release-hold", "--run", str(env.run_dir), "--reason", "provider checked"]) == 0
    again = backend_for(env, outcomes={"c002": {"*": "11"}})
    assert finalists.cmd_finalists(Args(env.run_dir), backend=again) == 0
    assert again.calls == []  # the three finished calls are read, not run again
    assert read_json(env.run_dir / "finalists" / "plan.json")["winner"] == "c002"


def test_a_model_change_during_the_test_holds_without_stopping_the_window(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(
        env, outcomes={"c002": {"*": "11"}, "c000": {"*": "10"}})) == 0
    n = len(env.fingerprints())
    tb = backend_for(env, models_returned=[[n + 1, ["other/x"]]])
    assert finalists.cmd_test(Args(env.run_dir), backend=tb) == 0
    assert env.state()["hold"]["reason"] == "model_changed"
    assert len(tb.calls) == 4 and read_json(env.run_dir / "finalists" / "plan.json")["test"]["completed_at"]
    # T12 reports a changed model per pass, from the trials' session files
    results = read_json(env.run_dir / "finalists" / "test" / "winner" / "results.json")
    session = next(Path(results["attempts"][1]["trials"][0]["trial_dir"]).glob("sessions/*/*.jsonl"))
    with open(session, "a") as f:
        f.write(json.dumps({"type": "message", "message": {"role": "assistant", "provider": "other",
                                                           "model": "x"}}) + "\n")
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    deviations = read_json(env.run_dir / "finalists" / "analysis" / "report.json")["deviations"]
    changed = [d for d in deviations if d[0] == "returned model id changed in the test window"]
    assert [d[1] for d in changed] == ["arm winner, pass 2"] and "other/x" in changed[0][2]


def test_model_change_rule_judges_each_mode_by_what_it_requested(tmp_path):
    """EA-46, 05 section 14, the run's one rule: returned ids within the baseline and within what the call
    requested are no change (a `single` arm returns only the manager's model; a forum call whose member never
    answered returns only the manager's); a new id is a change, per call and per pass alike."""
    from types import SimpleNamespace
    from loop.backend import models_changed
    base = ["p/manager", "p/member"]
    forum = {"manager": "p/manager", "member": "p/member"}
    single = {"manager": "p/manager", "member": None}
    assert not models_changed(["p/manager", "p/member"], base, forum, "forum")
    assert not models_changed(["p/manager"], base, single, "single")
    assert models_changed(["p/member"], base, single, "single")  # the single arm answered with the wrong model
    assert models_changed(["p/manager", "p/other"], base, forum, "forum")
    assert not models_changed(["p/manager"], base, forum, "forum")  # a forum call whose member never answered
    assert not models_changed([], base, forum, "forum") and not models_changed(["x"], [], forum, "forum")
    assert not models_changed(["p/manager"], base, None, "single")  # requested ids in another form: subset only
    assert not models_changed(["p/manager"], base, None, "forum")
    assert models_changed(["p/other"], base, None, "forum")  # a new id
    # per pass, from the trials' session files, by the same rule
    run_dir = tmp_path / "run"
    plan = {"arms": [{"name": "single", "out": "finalists/test/single", "mode": "single"}]}
    trial = run_dir / "finalists" / "test" / "single" / "t1" / "agent" / "decorum"
    (trial / "sessions" / "manager").mkdir(parents=True)
    (trial / "sessions" / "manager" / "s.jsonl").write_text(json.dumps(
        {"type": "message", "message": {"role": "assistant", "provider": "p", "model": "manager"}}) + "\n")
    results = {"mode": "single", "models": single, "attempts": [{"attempt": 1, "trials": [{"trial_dir": str(trial)}]}]}
    (run_dir / "finalists" / "test" / "single" / "results.json").write_text(json.dumps(results))
    run = SimpleNamespace(run_dir=run_dir, state=lambda: {"models_baseline": base})
    assert finalists.model_changes(run, plan) == []
    results["models"] = {"manager": "p/member", "member": None}
    (run_dir / "finalists" / "test" / "single" / "results.json").write_text(json.dumps(results))
    assert finalists.model_changes(run, plan) == [("single", 1, ["p/manager"])]


def test_run_window_refuses_only_excess_concurrency():
    from types import SimpleNamespace
    req = _req(concurrency=3)

    def boom(requests, on_progress=None):
        raise ValueError("not about concurrency")

    backend = SimpleNamespace(concurrency_total=5, evaluate_window=boom)
    with pytest.raises(finalists.FinalistsError) as refused:
        finalists.run_window(backend, [req, _req(concurrency=3)])
    assert refused.value.code == 2 and "EA-52" in refused.value.message
    with pytest.raises(ValueError, match="not about concurrency"):  # any other error propagates as it is
        finalists.run_window(backend, [req])


def test_no_resume_of_a_crashed_validation_call_under_a_hold(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    n = len(env.fingerprints())
    backend = backend_for(env, outcomes={"c002": {"*": "11"}}, crash_once=("c003",),
                          models_returned=[[n + 1, ["other/x"]]])
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 4
    assert [c["out"].rsplit("/", 1)[1] for c in backend.calls].count("c003") == 1  # not resumed under the hold


def test_finalist_order_agrees_with_sel2_of_select_py(tmp_path, monkeypatch):
    """The finalists' order is SEL-2 (`03`): its first flagged version is the `top` of `select.select_parent` when
    the base ranks below it (kept in step with select.py, whose order is not exposed)."""
    from loop import select as selection
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    run = finalists.Run(env.run_dir, env.tree, Archive(env.run_dir), Archive(env.run_dir).config(), None, None)
    metas, attempts, tasks = finalists.evolve_inputs(run)
    assert finalists.pick_finalists(metas, attempts, tasks, top_k=1).evolved[0] == \
        selection.select_parent(metas, attempts, tasks).top == "c002"


def test_admission_refuses_when_money_left_is_below_the_reserve(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    Archive(env.run_dir).update_state(run_cap_usd=500.0)  # 500 - 360 (the TEST share) = 140 < 3 x 40 x 1.50
    backend = backend_for(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 3
    assert backend.calls == []


def test_caps_shrink_with_the_money_left(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    Archive(env.run_dir).update_state(run_cap_usd=800.0)  # 800 - 360 (the TEST share) = 440: 146.67 each > 78
    backend = backend_for(env, outcomes={"c002": {"*": "11"}, "c003": {"*": "10"}, "c000": {"*": "10"}})
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 0
    assert [c["max_cost_usd"] for c in backend.calls] == [78.0, 78.0, 78.0]
    plan = read_json(env.run_dir / "finalists" / "plan.json")
    assert [a["cap_usd"] for a in plan["arms"]] == [175.5, 175.5, 175.5, 175.5]
    Archive(env.run_dir).update_state(run_cap_usd=600.0)  # 600 / 4 arms = 150 each
    tb = backend_for(env)
    assert finalists.cmd_test(Args(env.run_dir), backend=tb) == 0
    assert [c["max_cost_usd"] for c in tb.calls] == [150.0] * 4


def test_a_crashed_call_is_resumed_once(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    backend = backend_for(env, outcomes={"c002": {"*": "11"}, "c003": {"*": "10"}, "c000": {"*": "10"}},
                          crash_once=("c003",))
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend) == 0
    assert started(env, "validation") == ["c002", "c003", "c000", "c003"]
    assert [c["resume"] for c in backend.calls if c["out"].endswith("/c003")] == [False, True]
    assert backend.calls[-1]["command"][-1] == "--resume"
    assert read_json(env.run_dir / "finalists" / "validation.json")["finalists"]["c003"]["totals"] == [20, 0]


def test_report_refuses_results_that_break_xp27(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(
        env, outcomes={"c002": {"*": "11"}, "c000": {"*": "10"}})) == 0
    assert finalists.cmd_test(Args(env.run_dir), backend=backend_for(env)) == 0
    assert finalists.cmd_report(Args(env.run_dir)) == 0
    path = env.run_dir / "finalists" / "test" / "c-hand" / "results.json"
    results = read_json(path)
    results["models"] = {"manager": "other/model", "member": "other/model"}
    path.write_text(json.dumps(results))
    assert finalists.cmd_report(Args(env.run_dir)) == 2
    results["models"] = read_json(env.run_dir / "finalists" / "test" / "base" / "results.json")["models"]
    results["unlocked"] = True
    path.write_text(json.dumps(results))
    assert finalists.cmd_report(Args(env.run_dir)) == 2
    results["unlocked"] = False
    results["version_sha256"] = "0" * 64
    path.write_text(json.dumps(results))
    assert finalists.cmd_report(Args(env.run_dir)) == 2


def test_test_refuses_an_arm_whose_version_changed(tmp_path, monkeypatch):
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    assert finalists.cmd_finalists(Args(env.run_dir), backend=backend_for(
        env, outcomes={"c002": {"*": "11"}, "c000": {"*": "10"}})) == 0
    with open(env.tree / "decorum" / "versions" / "c-hand" / "rulebook.yaml", "a") as f:
        f.write("# edited after the plan\n")
    tb = backend_for(env)
    assert finalists.cmd_test(Args(env.run_dir), backend=tb) == 2
    assert tb.calls == []


def test_fresh_attempts_count_and_stage2_does_not(tmp_path, monkeypatch):
    """The run-level form of XP-16: the archive's attempts feed `pick_finalists` through `select.score`."""
    env = stopped_run(tmp_path, monkeypatch)
    _three_flagged(env)
    run = finalists.Run(env.run_dir, env.tree, Archive(env.run_dir), Archive(env.run_dir).config(), None, None)
    metas, attempts, tasks = finalists.evolve_inputs(run)
    picks = finalists.pick_finalists(metas, attempts, tasks, top_k=2)
    assert picks.scores == {"c001": 15, "c002": 18, "c003": 17, "c000": 16}
    assert picks.finalists == ["c002", "c003", "c000"]
    write_attempts(Archive(env.run_dir), "c001", "fresh", pattern(1, 20))  # a second fresh pass: mean 17.5
    metas, attempts, tasks = finalists.evolve_inputs(run)
    assert finalists.pick_finalists(metas, attempts, tasks, top_k=2).scores["c001"] == Fraction(35, 2)
