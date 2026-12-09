"""The loop changes for the second all-Luna run (owner decisions, 2026-12-07):

- `gates.flaky_targets`: a parent's flaky tasks are targets like its never-passed ones. They keep it a parent
  (SEL-4), may be its child's treatment tasks (CP-2, CP-3), and a flaky treatment task is fixed only when the
  child passes it in every attempt (G2.8). Off by default: every earlier run is unchanged.
- `duplicate_version`: a child byte-identical to an earlier candidate of the run is a stage 0 finding (repair
  turn, then rejection); `test_e2_stage0.py` has its row.
- The finalists count byte-identical versions once.
- `evolve-supervise.sh --then-finalists` passes `--validation-dataset` and `--test-dataset` on.

Free: pure functions on hand-made attempts (`e2_helpers`).
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import yaml

from e2_helpers import FLAKY, NEVER, PLAN, TASKS, base_noise, inputs, pattern, summ
from loop import decisions, evolve, explore, gates, proposer, supervise
from loop import explore_finalists as ef
from loop import select as selection
from loop.archive import read_json
from test_e4_prompt import _flat, render
from test_explore import run_dir, start_args, tree  # noqa: F401  (tree: a fixture)
from test_explore_scoring import ALPHA, BETA, full_n, use, write_scenario  # noqa: F401  (use: a fixture)

CLASSES = selection.classes(base_noise(), [], TASKS)
FLAKY_PLAN = {**PLAN, "treatment_tasks": ["flipt-a1", "fl-1"]}


# ------------------------------------------------------------------------------------------------ targets, SEL-4
def test_targets_are_never_tasks_then_flaky_ones_only_when_switched_on():
    assert selection.targets(CLASSES) == sorted(NEVER)
    assert selection.targets(CLASSES, flaky=True) == sorted(NEVER) + sorted(FLAKY)


def exhausted_child() -> tuple[list[dict], dict[str, list[dict]]]:
    """c000 (the worked examples' base) and its flagged child c001, which passed every never task once of two and
    every other task twice: no never task left, the flaky ones (passed once of two) still there."""
    metas = [{"id": "c000", "parent": None, "status": "flagged", "outcome": None},
             {"id": "c001", "parent": "c000", "status": "flagged", "outcome": "flagged"}]
    own = []
    for t in TASKS:
        own += pattern("c001", t, "10" if t in NEVER or t in FLAKY else "11", stage="full")
    return metas, {"c000": base_noise(), "c001": own}


def test_a_version_with_only_flaky_tasks_left_stays_a_parent_with_flaky_targets():
    metas, by_id = exhausted_child()
    off = selection.select_parent(metas, by_id, TASKS, own_full=True)
    assert (off.parent, off.reason, off.exhausted) == ("c000", "top_exhausted", ["c001"])
    on = selection.select_parent(metas, by_id, TASKS, own_full=True, flaky_targets=True)
    assert (on.parent, on.reason, on.exhausted) == ("c001", "top", [])


# ------------------------------------------------------------------------------------------------ CP-2, CP-3
def check(plan: dict, **kw) -> list[str]:
    traces = {t: [(f"c000/{t}/attempt-{n}", summ(0)) for n in range(1, 6)] for t in ("flipt-a1", "fl-1")}
    good = {"rulebook.py": b"# a rule\n", "wiring.json": b"{}\n"}
    return [f.detail for f in gates.validate_check_plan(plan, classes=CLASSES, evolve_tasks=TASKS,
                                                        parent_files={"rulebook.py": b"", "wiring.json": b"{}\n"},
                                                        child_files=good, parent_traces=traces, **kw)]


def test_a_flaky_treatment_task_is_refused_unless_the_run_targets_flaky_tasks():
    assert check(FLAKY_PLAN) == ["treatment_not_never"]
    assert check(FLAKY_PLAN, flaky_targets=True) == []


def test_with_only_flaky_tasks_left_the_plan_still_names_two():
    only_flaky = {t: ("always" if c == "never" else c) for t, c in CLASSES.items()}
    plan = {**PLAN, "treatment_tasks": ["fl-1", "fl-2"]}
    traces = {t: [(f"c000/{t}/attempt-1", summ(0))] for t in ("fl-1", "fl-2")}
    findings = gates.validate_check_plan(plan, classes=only_flaky, evolve_tasks=TASKS,
                                         parent_files={"rulebook.py": b"", "wiring.json": b"{}\n"},
                                         child_files={"rulebook.py": b"# x\n", "wiring.json": b"{}\n"},
                                         parent_traces=traces, flaky_targets=True)
    assert findings == []


# ------------------------------------------------------------------------------------------------ G2.8
def three_attempts(**overrides: str) -> dict[str, str]:
    """Every task three times: never tasks fail all three, flaky ones pass 2 of 3, the rest pass all three."""
    base = {t: "FFF" if t in NEVER else "PFP" if t in FLAKY else "PPP" for t in TASKS}
    return {**base, **{k.replace("_", "-"): v for k, v in overrides.items()}}


def test_a_flaky_task_is_fixed_only_when_every_attempt_passes():
    results = three_attempts(fl_1="PPP", fl_2="PPF", flipt_a1="FFF", nodebb_b2="FFF")
    sigs = {("fl-1", n): 2 for n in (1, 2, 3)} | {("fl-2", n): 2 for n in (1, 2, 3)}
    off = gates.pair(full_n(results, sigs), CLASSES, {**FLAKY_PLAN, "treatment_tasks": ["fl-1", "fl-2"]})
    assert off.fixes == [] and off.qualifying_fixes == []
    on = gates.pair(full_n(results, sigs), CLASSES, {**FLAKY_PLAN, "treatment_tasks": ["fl-1", "fl-2"]},
                    flaky_targets=True)
    assert on.fixes == ["fl-1"] and on.qualifying_fixes == ["fl-1"]  # fl-2 passed 2 of 3: not reliable


def test_a_flaky_fix_needs_two_scored_attempts():
    results = three_attempts(fl_1="PII")  # one scored attempt, passed
    on = gates.pair(full_n(results, {("fl-1", 1): 2}), CLASSES, {**FLAKY_PLAN, "treatment_tasks": ["fl-1"]},
                    flaky_targets=True)
    assert on.fixes == []


def test_never_tasks_are_fixed_as_before_with_flaky_targets():
    results = three_attempts(flipt_a1="FFP")
    on = gates.pair(full_n(results, {("flipt-a1", 3): 2}), CLASSES, PLAN, flaky_targets=True)
    assert on.fixes == ["flipt-a1"] and on.qualifying_fixes == ["flipt-a1"]


def test_decide_reads_the_switch():
    results = three_attempts(fl_1="PPP")
    full = full_n(results, {("fl-1", n): 2 for n in (1, 2, 3)})
    plan = {**FLAKY_PLAN, "treatment_tasks": ["fl-1"]}
    base = inputs(full)
    common = dict(base.__dict__, plan=plan, full_attempts=3, own_full_score=True, confirm_skipped=True, canary=None,
                  canary_skipped=True)
    assert gates.decide(gates.DecisionInputs(**common))["qualifying_fixes"] == []
    assert gates.decide(gates.DecisionInputs(**{**common, "flaky_targets": True}))["qualifying_fixes"] == ["fl-1"]


# ------------------------------------------------------------------------------------------------ the bridge
class FakeArchive:
    def __init__(self, metas: list[dict], gates_cfg: dict | None = None, attempts: dict | None = None):
        self.metas, self.cfg, self._attempts = metas, {"gates": gates_cfg or {}}, attempts or {}

    def all(self):
        return self.metas

    def get(self, cid):
        return next(m for m in self.metas if m["id"] == cid)

    def config(self):
        return self.cfg

    def attempts(self, cid):
        return self._attempts.get(cid, [])


def test_the_switch_is_off_unless_the_config_sets_it():
    assert decisions.flaky_targets(FakeArchive([])) is False
    assert decisions.flaky_targets(FakeArchive([], {"flaky_targets": True})) is True


def test_the_config_check_wants_a_boolean_switch():
    cfg = yaml.safe_load((Path(evolve.__file__).parent / "config.yaml").read_text())
    assert evolve.validate_config(cfg) == []
    assert evolve.validate_config({**cfg, "gates": {**cfg["gates"], "flaky_targets": True}}) == []
    assert evolve.validate_config({**cfg, "gates": {**cfg["gates"], "flaky_targets": "yes"}}) == [
        "gates.flaky_targets must be true or false"]
    assert evolve.validate_config({**cfg, "gates": {**cfg["gates"], "reject_duplicates": 1}}) == [
        "gates.reject_duplicates must be true or false"]


def test_archived_hashes_leave_out_the_child_its_parent_and_void_candidates():
    metas = [{"id": "c000", "parent": None, "version_sha256": "a", "outcome": None},
             {"id": "c001", "parent": "c000", "version_sha256": "b", "outcome": "flagged"},
             {"id": "c002", "parent": "c000", "version_sha256": "c", "outcome": "void:proposer_failed"},
             {"id": "c003", "parent": "c001", "version_sha256": "d", "outcome": "rejected:below_parent_mean"},
             {"id": "c004", "parent": "c001", "version_sha256": "e", "outcome": None}]
    assert decisions.archived_sha256(FakeArchive(metas, {"reject_duplicates": True}), "c004") == {"c000": "a",
                                                                                                "c003": "d"}
    assert decisions.archived_sha256(FakeArchive(metas), "c004") == {}  # the switch is off by default


def test_flaky_passes_counts_the_parents_own_attempts():
    archive = FakeArchive([], attempts={"c000": base_noise()})
    # navi-p4's pattern 1-000 has one unscored attempt
    assert decisions.flaky_passes(archive, "c000", ["qute-h8", "navi-p4"]) == [("qute-h8", 3, 4), ("navi-p4", 1, 4)]


# ------------------------------------------------------------------------------------------------ stage 0
def test_duplicate_findings_name_every_identical_candidate():
    assert gates.duplicate_findings("x", {"c001": "y"}) == []
    (f,) = gates.duplicate_findings("x", {"c003": "x", "c001": "x", "c002": "y"})
    assert (f.id, f.code) == ("G0.3", "duplicate_version") and "c001, c003" in f.message


# ------------------------------------------------------------------------------------------------ TASK.md
def test_task_md_is_unchanged_without_flaky_targets():
    text = render()
    assert "{flaky" not in text and "only sometimes" not in text
    assert "The tasks this parent never passed are: alpha-task, beta-task. Set aside" in _flat(text)


def test_task_md_lists_the_flaky_targets_and_their_rule():
    text = _flat(render(flaky_tasks=[("gamma-task", 1, 3), ("delta-task", 2, 3)]))
    assert "never passed are: alpha-task, beta-task. This run also targets the tasks this parent passed only " \
           "sometimes: gamma-task (passed 1 of 3), delta-task (passed 2 of 3)." in text
    assert "exactly 2 of the tasks the parent never passed (alpha-task, beta-task) or of the tasks it passed only " \
           "sometimes (gamma-task, delta-task)." in text
    assert "now passes (or, for a treatment task it passed only sometimes, passes in every attempt), with" in text


def test_task_md_with_only_flaky_targets_left():
    text = _flat(render(never_tasks=[], flaky_tasks=[("gamma-task", 1, 3)]))
    assert "never passed are: none. This run also targets" in text
    assert "exactly 1 of the tasks the parent never passed (none) or of the tasks it passed only sometimes " \
           "(gamma-task)." in text
    assert set(proposer.PLACEHOLDERS) >= {"flaky_note", "flaky_choice", "flaky_accept"}


# ------------------------------------------------------------------------------------------------ finalists
def v(cid: str, rnd: int, score, sha: str | None = None) -> dict:
    return {"id": cid, "round": rnd, "score": Fraction(score), "version_name": f"v{cid[1:]}-x",
            "version_sha256": sha}


def test_identical_versions_count_once_among_the_picks():
    versions = [v("c001", 1, 15, "same"), v("c002", 2, 17, "same"), v("c003", 3, 14, "other"),
                v("c004", 4, 16, "same"), v("c005", 5, 13, None), v("c006", 6, 12, None)]
    assert [p["id"] for p in ef.pick_finalists(versions)] == ["c002", "c003", "c005"]


def test_only_runs_that_reject_duplicates_count_identical_picks_once(monkeypatch):
    metas = {c: {"id": c, "round": int(c[1:]), "status": "flagged", "version_name": f"v{c[1:]}-x",
                 "version_sha256": "same"} for c in ("c000", "c001", "c002", "c003")}

    class View:
        def __init__(self, run_dir):
            self.metas = metas

        def score(self, cid):
            return Fraction(20 - int(cid[1:]))
    monkeypatch.setattr(explore, "RunView", View)
    for switch, want in ((None, ["c001", "c002", "c003"]), (False, ["c001", "c002", "c003"]), (True, ["c001"])):
        step = object.__new__(ef.Step)
        step.run_dir, step.cfg = Path("run"), {"gates": {} if switch is None else {"reject_duplicates": switch}}
        assert [p["id"] for p in ef.pick_finalists(step.accepted())] == want, switch


def test_the_supervisor_passes_the_finalists_datasets_on(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(supervise, "run_finalists", lambda argv: seen.append(argv) or 0)
    args = supervise.parser().parse_args(["--run", str(tmp_path), "--rounds", "1", "--then-finalists",
                                          "--validation-dataset", "splits/luna2/validation-16.json",
                                          "--test-dataset", "splits/luna2/test-48.json"])
    sup = supervise.Supervisor(tmp_path, 1, 3, 0, args)
    monkeypatch.setattr(sup, "say", lambda *a: None)
    sup.ended_by = "rounds"
    assert sup.then_finalists(0) == 0
    assert seen == [["--run", str(tmp_path), "--validation-dataset", "splits/luna2/validation-16.json",
                     "--test-dataset", "splits/luna2/test-48.json"]]
    bare = supervise.parser().parse_args(["--run", str(tmp_path), "--rounds", "1"])
    sup = supervise.Supervisor(tmp_path, 1, 3, 0, bare)
    monkeypatch.setattr(sup, "say", lambda *a: None)
    sup.ended_by, seen[:] = "rounds", []
    sup.then_finalists(0)
    assert seen == [["--run", str(tmp_path)]]


# ------------------------------------------------------------------------------------------------ end to end
def test_a_child_identical_to_an_earlier_candidate_is_rejected_after_its_repair_turn(tree, tmp_path, use):  # noqa: F811
    """Two rounds on the fake in a run with `gates.reject_duplicates`: every child fails the base's never tasks, so
    c001 is rejected and round 2 starts from c000 again; the fake proposer writes the same rule, so c002 equals c001.
    Its first try earns the repair turn, which changes nothing, and the second try rejects it."""
    use(write_scenario(tmp_path, child_fails=(ALPHA, BETA)))
    cfg = yaml.safe_load(explore.DEFAULT_CONFIG.read_text())
    cfg["gates"]["reject_duplicates"] = True
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump(cfg))
    assert explore.main(["start", *start_args(tree, "--rounds", "2", "--no-canary", "--config", str(config))]) == 0
    run = run_dir(tree)
    first = read_json(run / "candidates" / "c001" / "decision.json")
    second = read_json(run / "candidates" / "c002" / "decision.json")
    assert first["outcome"].startswith("rejected:") and first["stage"] != "stage0"
    assert read_json(run / "candidates" / "c002" / "meta.json")["parent"] == "c000"
    assert second["outcome"] == "rejected:duplicate_version" and second["stage"] == "stage0"
    assert "c001" in second["summary"]
