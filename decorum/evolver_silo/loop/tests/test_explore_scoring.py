"""Explore runs score a flagged child on its own full pass (no fresh pass), run that pass `--full-attempts N` times
per task, and can skip the canary (`--no-canary`); the two settings change between rounds through
`host/explore/settings.json` (`loop/explore_settings.py`), and a round keeps the settings it started with.

Free: the pure gates and scores on hand-made attempts (`e2_helpers`), and whole runs on the fake backend and fake
proposer (fixture-20, the smoke scenario with a few knobs) in the temporary tree of the E1 tests. A run that a test
kills runs as a subprocess (a fault point SIGKILLs the host); the others run in process. Main runs are unchanged: a
flagged main-run child still goes to `fresh` (and the E2 and E9 tests stay as they were).
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import re
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from e2_helpers import ALWAYS, NEVER as E2_NEVER, PLAN, TASKS as E2_TASKS, att, base_noise, inputs, summ, trials
from loop import decisions, evolve, explore, explore_settings, gates
from loop import select as selection
from loop.archive import Archive, read_json
from test_explore import TASKS, env, explore_proc, run_dir, start_args, state, tree  # noqa: F401  (tree: a fixture)

ALPHA, BETA, GAMMA = TASKS[0], TASKS[1], TASKS[2]


# ------------------------------------------------------------------------------------------------- helpers
def write_scenario(tmp_path: Path, name: str = "scen.yaml", *, child_fails: tuple[str, ...] = (),
                   base_never: tuple[str, ...] = (), **extra) -> Path:
    """The smoke scenario (the base never passes alpha and beta; every child passes every task with the expected
    decision), with more never-passed base tasks and tasks every child fails."""
    data = yaml.safe_load(explore.SMOKE_SCENARIO.read_text())
    for t in base_never:
        data["versions"]["v000-silo-base"]["tasks"][t] = {"rewards": [0] * 5}
    if child_fails:
        data["versions"]["*"]["tasks"] = {t: {"rewards": [0] * 5} for t in child_fails}
    data.update(extra)
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data))
    return path


@pytest.fixture
def use(monkeypatch):
    """In-process runs: point the fake backend and proposer at a scenario file."""
    monkeypatch.setenv("SWEPRO_DIR", env()["SWEPRO_DIR"])

    def set_scenario(path: Path) -> None:
        monkeypatch.setenv(explore.SCENARIO_ENV, str(path))
    return set_scenario


def meta(run: Path, cid: str) -> dict:
    return read_json(run / "candidates" / cid / "meta.json")


def decision(run: Path, cid: str) -> dict:
    return read_json(run / "candidates" / cid / "decision.json")


def ledger(run: Path) -> list[dict]:
    return read_json(run / "spend.json")["entries"]


def calls(run: Path) -> list[dict]:
    return [e for e in map(json.loads, (run / "host" / "evolve.log").read_text().splitlines())
            if e.get("event") == "call"]


def audit_ok(run: Path, capsys) -> None:
    capsys.readouterr()
    code = evolve.main(["audit", "--run", str(run)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "readjudicate: no difference" in out


def full_attempts_of(run: Path, cid: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for a in Archive(run).attempts(cid):
        if a["stage"] == "full" and not a["for_candidate"]:
            out.setdefault(a["task"], []).append(a)
    return out


# --------------------------------------------------------------------------------------- scores, pure (SC-1)
def test_own_full_makes_the_candidates_full_pass_its_score():
    tasks = ["t1", "t2", "t3"]
    own = [att("c001", "t1", "full", "P", n=1), att("c001", "t1", "full", "F", n=2),
           att("c001", "t2", "full", "P", n=1), att("c001", "t2", "full", "P", n=2),
           att("c001", "t3", "full", "I", n=1), att("c001", "t3", "full", "F", n=2),
           att("c001", "t1", "canary", "P"), att("c001", "t2", "confirm", "F")]
    # SC-1 as written (main runs): stage 2 is evidence, never score; the score is provisional (any-passed)
    assert not selection.is_score_attempt(own[0])
    assert selection.score(own, tasks) == 2 and selection.provisional(own, tasks)
    # explore runs: the own full pass is score, the canary and confirmation are not
    assert selection.is_score_attempt(own[0], own_full=True) and not selection.is_score_attempt(own[6], True)
    assert selection.rates(own, tasks, own_full=True) == {"t1": Fraction(1, 2), "t2": 1, "t3": 0}
    assert selection.score(own, tasks, own_full=True) == Fraction(3, 2)
    assert not selection.provisional(own, tasks, own_full=True)
    assert selection.score_passes(own, own_full=True) == 2 and selection.score_passes(own) == 0
    # a drift re-run of a parent (full, for_candidate set) is score either way
    rerun = att("c001", "t1", "full", "P", for_candidate="c002")
    assert selection.is_score_attempt(rerun) and selection.is_score_attempt(rerun, own_full=True)


def test_selection_ranks_a_flagged_child_by_its_own_full_pass():
    tasks = ["t1", "t2", "t3"]
    metas = [{"id": "c000", "parent": None, "status": "flagged", "outcome": None},
             {"id": "c001", "parent": "c000", "status": "flagged", "outcome": "flagged"}]
    noise = {"t1": "PP", "t2": "PF", "t3": "FF"}  # c000: 1 + 1/2 + 0 = 1.5
    own = {"t1": "PF", "t2": "PF", "t3": "FF"}    # c001, two attempts per task: 1/2 + 1/2 + 0 = 1
    by_id = {"c000": [att("c000", t, "noise", r, n=n) for t, p in noise.items() for n, r in enumerate(p, 1)],
             "c001": [att("c001", t, "full", r, n=n) for t, p in own.items() for n, r in enumerate(p, 1)]}
    # as written (main runs) c001 has no score attempt: provisional, any-passed 2 > 1.5, so it would rank first
    assert selection.score(by_id["c001"], tasks) == 2
    assert selection.select_parent(metas, by_id, tasks, min_attempts=1).parent == "c001"
    # explore runs: scored on its own full pass, 1 < 1.5
    assert selection.score(by_id["c001"], tasks, own_full=True) == 1
    chosen = selection.select_parent(metas, by_id, tasks, min_attempts=1, own_full=True)
    assert chosen.parent == "c000" and chosen.reason == "top"
    by_id["c001"] = [att("c001", t, "full", r, n=n) for t, p in {"t1": "PP", "t2": "PP", "t3": "FF"}.items()
                     for n, r in enumerate(p, 1)]
    assert selection.select_parent(metas, by_id, tasks, min_attempts=1, own_full=True).parent == "c001"  # 2 > 1.5


# ------------------------------------------------------------------------------------- gates with N attempts
def full_n(results: dict[str, str], sigs: dict[tuple[str, int], int] | None = None, **kw) -> gates.Trials:
    """A full pass of len(pattern) attempts per task: task -> one result letter per attempt; `sigs` gives the
    blocks by the plan's rule in (task, attempt), the plan's behaviour signature (default 0: no signature)."""
    sigs = sigs or {}
    attempts, by_attempt = [], {}
    for t, pattern in results.items():
        for n, r in enumerate(pattern, start=1):
            attempts.append(att("c004", t, "full", r, n=n))
            by_attempt[(t, n)] = None if r == "I" else summ(sigs.get((t, n), 0))
    return gates.Trials(attempts, {t: by_attempt[(t, len(p))] for t, p in results.items()}, attempt_folders=by_attempt,
                        **kw)


def two_attempts(**overrides: str) -> dict[str, str]:
    """Every task twice: never tasks fail both, the others pass both; `overrides` by task."""
    base = {t: "FF" if t in E2_NEVER else "PP" for t in E2_TASKS}
    return {**base, **{k.replace("_", "-"): v for k, v in overrides.items()}}


def test_pairing_with_two_attempts_per_task():
    parent = base_noise()
    classes = selection.classes(parent, [], E2_TASKS)
    results = two_attempts(flipt_a1="FP", nodebb_b2="PF", vuls_c3="PF", gin_e5="FF")
    # flipt-a1's passing attempt shows the signature; nodebb-b2's signature is on its failing attempt only
    f = full_n(results, {("flipt-a1", 2): 2, ("nodebb-b2", 2): 3})
    p = gates.pair(f, classes, PLAN)
    assert p.rates["flipt-a1"] == p.rates["nodebb-b2"] == p.rates["vuls-c3"] == Fraction(1, 2)
    assert p.fixes == ["flipt-a1", "nodebb-b2"]           # a never task passed once of twice is a fix
    assert p.qualifying_fixes == ["flipt-a1"]             # ... qualifying when a PASSING attempt has the signature
    assert p.lost == ["gin-e5"]                           # an always task is lost below half its attempts: 0/2
    assert p.total == Fraction(31, 2)                     # 1 (never) + 9.5 (always) + 5 (flaky), a sum of rates
    mean = selection.parent_mean(parent, p.scored)
    assert mean == Fraction(69, 5)
    failed, conditions = gates.stage2_conditions(p, mean)
    assert failed is None and conditions["c1"] == {"pass": True, "total": 15.5, "parent_mean": 13.8}
    assert gates.confirm_tasks(p) == ["flipt-a1", "gin-e5"]


def test_pairing_with_one_attempt_is_g2_8_as_written():
    """N = 1: the rates are 0 or 1, the total is the count of passed tasks (an int in decision.json)."""
    parent = base_noise()
    passed = set(ALWAYS) - {"vuls-c3"} | {"flipt-a1"}
    f = trials("c004", "full", {t: "P" if t in passed else "F" for t in E2_TASKS}, {"flipt-a1": 2})
    p = gates.pair(f, selection.classes(parent, [], E2_TASKS), PLAN)
    assert p.total == len(p.passed) == 11 and p.lost == ["vuls-c3"] and p.qualifying_fixes == ["flipt-a1"]
    d = gates.decide(inputs(f))
    assert d["full"]["total"] == 11 and isinstance(d["full"]["total"], int)
    assert d["summary"].startswith("Total 11 < parent mean 13.8 on 20 scored tasks;")


def test_decide_with_two_attempts_per_task():
    results = two_attempts(flipt_a1="FP", vuls_c3="PF", gin_e5="FF")
    f = full_n(results, {("flipt-a1", 2): 2})
    confirm = trials("c004", "confirm", {"flipt-a1": "P", "gin-e5": "P"}, {"flipt-a1": 1})
    d = gates.decide(dataclasses.replace(inputs(f, confirm=confirm), full_attempts=2))
    assert d["outcome"] == "flagged" and d["full"]["total"] == 15
    assert d["summary"].startswith("Total 15 >= parent mean 13.8 on 20 scored tasks (2 attempts per task);")
    # the loss repeats in the confirmation: failed twice, rejected
    again = trials("c004", "confirm", {"flipt-a1": "P", "gin-e5": "F"}, {"flipt-a1": 1})
    d = gates.decide(dataclasses.replace(inputs(f, confirm=again), full_attempts=2))
    assert d["outcome"] == "rejected:loss_repeated"
    # below the parent's mean on the scored tasks: 8 always tasks at 1/2 (none lost) give 1 + 3 + 4 + 5 = 13 < 13.8
    low = two_attempts(flipt_a1="PP", **{t.replace("-", "_"): "PF" for t in ALWAYS[:8]})
    d = gates.decide(dataclasses.replace(inputs(full_n(low, {("flipt-a1", 1): 1})), full_attempts=2))
    assert d["outcome"] == "rejected:below_parent_mean" and d["full"]["total"] == 13 and d["lost"] == []
    assert d["summary"].startswith("Total 13 < parent mean 13.8 on 20 scored tasks (2 attempts per task);")


def test_g2_4_counts_the_invalid_limit_per_pass_of_the_tasks():
    """A stopped full pass with 4 rule errors: above the limit 3 of one pass (rejected), within 3 x 2 of two."""
    results = two_attempts(**{t.replace("-", "_"): "EE" for t in ALWAYS[:2]})
    f = full_n(results, stopped=True)
    one = gates.decide(inputs(f))
    two = gates.decide(dataclasses.replace(inputs(f), full_attempts=2))
    assert one["outcome"] == "rejected:full_rule_errors" and two["outcome"] == "void:infra_broken"


def test_a_skipped_canary_is_not_judged_and_own_full_scores_the_parent():
    f = trials("c004", "full", {t: "P" if t in set(ALWAYS) | {"flipt-a1"} else "F" for t in E2_TASKS},
               {"flipt-a1": 2})
    base = inputs(f, confirm=trials("c004", "confirm", {"flipt-a1": "P"}, {"flipt-a1": 1}))
    d = gates.decide(dataclasses.replace(base, canary=None, canary_skipped=True))
    assert d["stage"] == "decide" and d["outcome"] in ("flagged", "rejected:below_parent_mean")
    # own_full: the parent's own full pass (here: a parent c000 whose noise is replaced by one full pass) is score
    parent = [att("c000", t, "full", "P" if t in ALWAYS else "F") for t in E2_TASKS]
    d = gates.decide(dataclasses.replace(base, parent_attempts=parent, own_full_score=True))
    assert d["parent"]["mean"] == len(ALWAYS) and d["parent"]["passes"] == 1
    d = gates.decide(dataclasses.replace(base, parent_attempts=parent))
    assert d["parent"]["passes"] == 0  # as written, a candidate's own stage 2 pass is no score pass


# ----------------------------------------------------------------------------------------- budget, pure
def test_admission_and_caps_count_n_times_the_trials():
    cfg = yaml.safe_load(explore.DEFAULT_CONFIG.read_text())
    one, two = evolve.round_reserve(cfg, 20), evolve.round_reserve(cfg, 20, 2)
    trial = cfg["eval"]["fallback_trial_cost_usd"]
    assert two - one == pytest.approx(20 * trial)
    assert evolve.round_reserve(cfg, 20, 1, canary=False) == pytest.approx(one - 3 * trial)
    ctx = SimpleNamespace(dataset={"tasks": TASKS})
    assert evolve._planned(ctx, evolve.CallSpec("full", 1, "c001", None, 4, 6, attempts=2)) == 40
    assert evolve._planned(ctx, evolve.CallSpec("full", 1, "c001", None, 4, 3)) == 20
    # no confirmation at N >= 2 (the overnight round shape); at N = 1 the confirmation's 3 trials count
    assert explore.round_trials(cfg, 20, 2, canary=False) == 40 + explore.sentinels(cfg)
    assert explore.round_trials(cfg, 20, 1, canary=False) == 20 + explore.sentinels(cfg) + 3
    assert explore.round_trials(cfg, 20) == 3 + 20 + explore.sentinels(cfg) + 3  # no fresh pass


def test_a_flagged_main_run_child_still_gets_its_fresh_pass():
    def decide_state(kind: str) -> str:
        ctx = SimpleNamespace(config={"run": {"kind": kind}},
                              archive=SimpleNamespace(decision=lambda cid: {"outcome": "flagged"}))
        return evolve._st_decide(ctx, "c001")
    assert decide_state("main") == "fresh"
    assert decide_state("setup") == "record" and decide_state("explore") == "record"


# --------------------------------------------------------------------------------------- whole explore runs
def test_an_accepted_child_is_scored_on_its_own_full_pass_and_becomes_the_parent(tree, tmp_path, use, capsys):  # noqa: F811
    # the base never passes alpha, beta and gamma; every child fixes alpha only
    use(write_scenario(tmp_path, base_never=(GAMMA,), child_fails=(BETA, GAMMA)))
    assert explore.main(["start", *start_args(tree, "--rounds", "1")]) == 0
    out = capsys.readouterr().out
    run = run_dir(tree)
    assert "round settings: full pass 1 attempt per task, canary on" in out
    assert decision(run, "c001")["outcome"] == "flagged"
    m = meta(run, "c001")
    assert m["fresh"] == {"state": "none", "tries": 0} and m["explore"] == {"full_attempts": 1, "canary": True}
    assert not (run / "host" / "c001" / "eval" / "fresh-1").exists()
    assert not any(e["bucket"] == "fresh" for e in ledger(run)) and m["costs"]["fresh"] == 0
    assert "fresh" not in [e.get("state") for e in map(json.loads, (run / "host/evolve.log").read_text().splitlines())
                           if e.get("event") == "transition"]
    archive = Archive(run)
    score = decisions.version_score(archive, "c001")
    assert score.value == 18 and not score.provisional  # 17 always tasks and alpha, from its own full pass
    assert re.search(r"best so far c001 18/20 \(90%\)", out)
    capsys.readouterr()
    assert evolve.main(["status", "--run", str(run)]) == 0
    status = capsys.readouterr().out
    assert re.search(r"c001 v001-\S+ score 18(;|\n|$)", status) and "score 18*" not in status
    assert "explore settings for the next round: full pass 1 attempt per task, canary on" in status
    summary = (run / "report" / "summary.md").read_text()
    assert re.search(r"\*\*c001 \(v001-\S+\)\*\*: score 18 of 20 \(90%; base 17", summary)
    assert "| 1 attempt, canary on |" in summary
    assert "from its own full pass (an explore run has no fresh pass)" in (run / "report/round-1.md").read_text()
    # SEL: the next round builds on c001, ranked by that score
    assert explore.main(["continue", "--run", str(run), "--rounds", "1"]) == 0
    m2 = meta(run, "c002")
    assert m2["parent"] == "c001" and m2["selection"]["reason"] == "top"
    assert decision(run, "c002")["parent"]["mean"] == 18 and decision(run, "c002")["parent"]["passes"] == 1
    assert read_json(run / "host" / "c002" / "decision-inputs.json")["own_full_score"] is True
    audit_ok(run, capsys)


def test_two_full_attempts_per_task(tree, tmp_path, use, capsys):  # noqa: F811
    # the child passes beta once of twice and an always task once of twice: rate 1/2 each, a fix and no loss
    # the 2 attempts run as 2 parallel one-attempt calls full-1 and full-2 (evolve.round_shape split_full)
    use(write_scenario(tmp_path, calls={"host/c001/eval/full-1": {"outcomes": {BETA: "1", TASKS[5]: "0"}},
                                        "host/c001/eval/full-2": {"outcomes": {BETA: "0", TASKS[5]: "1"}}}))
    assert explore.main(["start", *start_args(tree, "--rounds", "1", "--full-attempts", "2")]) == 0
    out = capsys.readouterr().out
    run = run_dir(tree)
    assert "round settings: full pass 2 attempts per task, canary on" in out
    assert meta(run, "c001")["explore"] == {"full_attempts": 2, "canary": True}
    for k in (1, 2):
        results = read_json(run / f"host/c001/eval/full-{k}/results.json")
        assert [e["attempt"] for e in results["attempts"]] == [1] and len(results["attempts"][0]["trials"]) == 20
    by_task = full_attempts_of(run, "c001")
    assert set(by_task) == set(TASKS) and all(len(v) == 2 for v in by_task.values())
    d = decision(run, "c001")
    assert d["outcome"] == "flagged" and d["full"]["total"] == 19 and d["full"]["parent_mean_on_scored"] == 18
    assert d["qualifying_fixes"] == [ALPHA, BETA] and d["lost"] == []
    assert "(2 attempts per task)" in d["summary"]
    score = decisions.version_score(Archive(run), "c001")
    assert score.value == 19 and not score.provisional
    assert re.search(r"round 1: c001 19/20 \(95%; 38/40 trials passed over 2 attempts\) vs parent c000 18/20 \(90%\)", out)
    # the calls: 2 one-attempt calls (one pass of the tasks each), each its own full stage cap and invalid limit
    stage_cap = yaml.safe_load((run / "config.yaml").read_text())["budget"]["stage_caps_usd"]["full"]
    for k in (1, 2):
        cmd = next(c for c in calls(run) if c["out"].endswith(f"c001/eval/full-{k}"))["command"]
        assert "--attempts 1" in cmd and "--abort-after-invalid 3" in cmd and f"--max-cost-usd {stage_cap:.4f}" in cmd
    assert [e["trials"] for e in ledger(run) if e["id"] in ("c001:full:1", "c001:full:2")] == [20, 20]
    assert next(c for c in calls(run) if c["out"].endswith("c001/eval/sentinel-1"))["command"].count("--attempts 1")
    report = (run / "report/round-1.md").read_text()
    assert "full pass 2 attempts per task" in report and "pass, fail (1/2)" in report and "fail, pass (1/2)" in report
    assert "| 2 attempts, canary on |" in (run / "report/summary.md").read_text()
    audit_ok(run, capsys)


def test_a_change_applies_to_the_next_round_and_a_resumed_round_keeps_its_value(tree, tmp_path, capsys):  # noqa: F811
    scen = write_scenario(tmp_path)
    kill = write_scenario(tmp_path, "kill.yaml", kill_host_at="full:after_full_start")
    done = explore_proc("start", *start_args(tree, "--full-attempts", "2"), scenario=kill)
    assert done.returncode == -9, (done.returncode, done.stderr)
    run = run_dir(tree)
    assert meta(run, "c001")["stage"] == "full" and meta(run, "c001")["explore"]["full_attempts"] == 2
    # continue with N = 1: c001, cut short in its full pass, keeps 2; c002, started now, runs 1
    done = explore_proc("continue", "--run", str(run), "--rounds", "2", "--full-attempts", "1", scenario=scen)
    assert done.returncode == 0, done.stderr
    assert "round settings (changed): full pass 1 attempt per task, canary on" in done.stdout
    assert all(len(v) == 2 for v in full_attempts_of(run, "c001").values())
    assert all(len(v) == 1 for v in full_attempts_of(run, "c002").values())
    assert meta(run, "c002")["explore"]["full_attempts"] == 1
    settings = read_json(explore_settings.path(run))
    assert settings["full_attempts"] == 1 and [h["full_attempts"] for h in settings["history"]] == [2, 1]
    assert [h["reason"] for h in settings["history"]] == ["evolve-start.sh", "evolve-continue.sh"]
    summary = (run / "report/summary.md").read_text()
    assert "| 2 attempts, canary on |" in summary and "| 1 attempt, canary on |" in summary
    assert "Round settings in force (for the next round): full pass 1 attempt per task, canary on" in summary
    audit_ok(run, capsys)


def test_no_canary_skips_the_canary_and_canary_turns_it_back_on(tree, tmp_path, use, capsys):  # noqa: F811
    use(write_scenario(tmp_path))
    assert explore.main(["start", *start_args(tree, "--rounds", "1", "--no-canary")]) == 0
    assert "canary off" in capsys.readouterr().out
    run = run_dir(tree)
    m = meta(run, "c001")
    assert m["explore"] == {"full_attempts": 1, "canary": False} and m["canary"] is None
    assert not (run / "host/c001/eval/canary-1").exists()
    assert not any(a["stage"] == "canary" for a in Archive(run).attempts("c001"))
    assert decision(run, "c001")["outcome"] == "flagged"
    assert "skipped: the round started with the canary off" in (run / "report/round-1.md").read_text()
    assert explore.main(["continue", "--run", str(run), "--rounds", "1", "--canary"]) == 0
    assert "round settings (changed): full pass 1 attempt per task, canary on" in capsys.readouterr().out
    assert meta(run, "c002")["explore"]["canary"] is True and (run / "host/c002/eval/canary-1").is_dir()
    assert explore_settings.read(run) == {"full_attempts": 1, "canary": True}
    audit_ok(run, capsys)
    # while another process holds the run lock, `--rounds 0` with a setting only changes the setting
    with open(run / ".lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert explore.main(["continue", "--run", str(run), "--rounds", "0", "--no-canary", "--full-attempts",
                             "3"]) == 0
        assert "the settings apply from its next round" in capsys.readouterr().out
        assert explore.main(["continue", "--run", str(run), "--rounds", "1"]) == 2
        assert "another process holds the run lock" in capsys.readouterr().err
        fcntl.flock(held, fcntl.LOCK_UN)
    assert explore_settings.read(run) == {"full_attempts": 3, "canary": False} and state(run)["round"] == 2
    assert explore.main(["continue", "--run", str(run), "--full-attempts", "0"]) == 2
    assert explore.main(["continue", "--run", str(run), "--canary", "--no-canary"]) == 2


def test_the_proposer_tier_is_a_round_setting_that_reaches_the_session(tree, tmp_path, use, capsys,  # noqa: F811
                                                                         monkeypatch):
    """`continue --rounds 0 --proposer-service-tier standard` while the supervisor holds the run: the next round
    records the tier in `meta.explore` and starts its proposer session with it (`Launch.service_tier`), although
    the supervisor's own calls never name it (the all-Luna run of 2026-12-07 left flex this way)."""
    use(write_scenario(tmp_path))
    assert explore.main(["start", *start_args(tree, "--rounds", "1")]) == 0
    run = run_dir(tree)
    assert meta(run, "c001")["explore"] == {"full_attempts": 1, "canary": True}  # no tier until one is set
    capsys.readouterr()
    with open(run / ".lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert explore.main(["continue", "--run", str(run), "--rounds", "0", "--proposer-service-tier",
                             "standard"]) == 0
        out = capsys.readouterr().out
        assert "round settings (changed): full pass 1 attempt per task, canary on, proposer tier standard" in out
        assert "the settings apply from its next round" in out
        fcntl.flock(held, fcntl.LOCK_UN)
    tiers: list = []
    launch_cls = evolve.proposer_lib.Launch

    def recording(**fields):
        tiers.append(fields.get("service_tier"))
        return launch_cls(**fields)
    monkeypatch.setattr(evolve.proposer_lib, "Launch", recording)
    assert explore.main(["continue", "--run", str(run), "--rounds", "1", "--full-attempts", "1"]) == 0
    assert meta(run, "c002")["explore"]["proposer_service_tier"] == "standard" and tiers == ["standard"]
    assert explore_settings.read(run)["proposer_service_tier"] == "standard"
    history = read_json(explore_settings.path(run))["history"]
    assert [h.get("proposer_service_tier") for h in history] == [None, "standard"]
    assert "| 1 attempt, canary on, proposer standard |" in (run / "report/summary.md").read_text()
    assert explore.main(["continue", "--run", str(run), "--rounds", "0", "--proposer-service-tier",
                         "priority"]) == 2
    audit_ok(run, capsys)


def test_a_retest_round_uses_the_settings_in_force(tree, tmp_path, use, capsys):  # noqa: F811
    use(write_scenario(tmp_path, calls={"host/c001/eval/canary-1": {"crash_after_trials": 1, "exit_code": 1,
                                                                    "fail_runs": 2}}))
    assert explore.main(["start", *start_args(tree, "--rounds", "1")]) == 0
    run = run_dir(tree)
    assert decision(run, "c001")["outcome"] == "void:canary_infra"
    assert explore.main(["continue", "--run", str(run), "--retest", "c001", "--full-attempts", "2",
                         "--no-canary"]) == 0
    m = meta(run, "c002")
    assert m["retest_of"] == "c001" and m["explore"] == {"full_attempts": 2, "canary": False}
    assert not (run / "host/c002/eval/canary-1").exists()
    assert all(len(v) == 2 for v in full_attempts_of(run, "c002").values())
    assert decision(run, "c002")["outcome"] == "flagged"
    audit_ok(run, capsys)
