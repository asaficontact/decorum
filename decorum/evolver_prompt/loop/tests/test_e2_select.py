"""Q-E2-1, Q-E2-2, Q-E2-3 and Q-E2-18: classes, scores, parent selection and the seeded picks (`03` sections 1,
2, 4 and 5)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from fractions import Fraction

import pytest

from conftest import EVOLVER
from e2_helpers import att, pattern
from loop import select as selection

TASKS = [f"t{i:02d}" for i in range(1, 21)]


# ------------------------------------------------------------------------------------------------- Q-E2-1


def test_q_e2_1_classes_from_attempts():
    """Q-E2-1: k < 2 is unknown; rule_invalid counts as a fail; infra_invalid is not scored; `11-01` is flaky."""
    attempts = (pattern("c000", "a", "1") + pattern("c000", "b", "1-") + pattern("c000", "c", "11")
                + pattern("c000", "d", "0E") + pattern("c000", "e", "1E") + pattern("c000", "q", "11-01"))
    classes = selection.classes(attempts, [], ["a", "b", "c", "d", "e", "q", "z"])
    assert classes == {"a": "unknown", "b": "unknown", "c": "always", "d": "never", "e": "flaky", "q": "flaky",
                       "z": "unknown"}
    assert selection.rates(attempts, ["q"])["q"] == Fraction(3, 4)


def test_q_e2_1_base_score_and_a_sentinel_flip():
    """Q-E2-1: noise totals 14, 13, 15, 14, 13 give exactly 13.8; a failed sentinel moves `vuls-c3` to flaky and
    leaves the score unchanged; a task never leaves flaky."""
    noise = []
    for i, t in enumerate(TASKS):
        noise += pattern("c000", t, "11111" if i < 13 else {13: "10110", 14: "00100"}.get(i, "00000"))
    totals = [sum(a["pass"] for a in noise if a["attempt"] == n) for n in range(1, 6)]
    assert totals == [14, 13, 15, 14, 13]
    assert selection.score(noise, TASKS) == Fraction(69, 5) and selection.score_passes(noise) == 5
    flip = att("c000", "t01", "sentinel", "F", for_candidate="c004", kind="always")
    assert selection.classes(noise + [flip], [], TASKS)["t01"] == "flaky"
    assert selection.score(noise + [flip], TASKS) == Fraction(69, 5)
    more = noise + [flip] + pattern("c000", "t01", "11111", stage="fresh")
    assert selection.classes(more, [], TASKS)["t01"] == "flaky"


def test_q_e2_1_only_score_attempts_enter_the_score():
    """Q-E2-1 / SC-1: canary, confirm, sentinel and the selecting stage 2 pass never change a flagged version's
    score; its fresh pass and a drift re-run of it as a parent do."""
    fresh = [att("c004", t, "fresh", "P" if t < "t11" else "F") for t in TASKS]
    base = selection.score(fresh, TASKS)
    assert base == 10
    noise_free = [att("c004", t, stage, "P", for_candidate=fc, kind=kind) for t in TASKS
                  for stage, fc, kind in (("canary", None, None), ("confirm", None, None), ("full", None, None),
                                          ("sentinel", "c009", "always"))]
    assert selection.score(fresh + noise_free, TASKS) == base
    rerun = [att("c004", t, "full", "P", for_candidate="c009") for t in TASKS]
    assert selection.score(fresh + rerun, TASKS) == 15
    assert selection.is_score_attempt(rerun[0]) and not selection.is_score_attempt(noise_free[2])


def test_q_e2_1_example_of_section_1():
    """Q-E2-1: the example of `03` section 1 (`ol-j9` pooled 0 of 7 is never; `caddy-m2` is flaky for `c004`
    because an ancestor passed it once)."""
    base = pattern("c000", "ol-j9", "00000") + pattern("c000", "caddy-m2", "00100")
    own = [att("c004", t, s, "F") for t in ("ol-j9", "caddy-m2") for s in ("canary", "full")]
    assert selection.classes(own, base, ["ol-j9", "caddy-m2"]) == {"ol-j9": "never", "caddy-m2": "flaky"}


# ------------------------------------------------------------------------------------------------- Q-E2-18


def test_q_e2_18_never_is_pooled_over_the_lineage():
    """Q-E2-18: lineage c000 -> c002 -> c005. `ol-j9`: c000 passed it once in 5 noise passes, c002 has 0 of 2:
    not never for c002. `tele-k1`: 0 passes anywhere: never for c002 and for a child of c005, using every
    attempt of the parent and of each ancestor at any stage."""
    metas = [{"id": "c000", "parent": None}, {"id": "c002", "parent": "c000"}, {"id": "c005", "parent": "c002"}]
    by_id = {m["id"]: m for m in metas}
    attempts = {"c000": pattern("c000", "ol-j9", "00100") + pattern("c000", "tele-k1", "00000"),
                "c002": [att("c002", t, s, "F") for t in ("ol-j9", "tele-k1") for s in ("full", "fresh")],
                "c005": [att("c005", "tele-k1", "sentinel", "F", for_candidate="c006", kind="treatment")]}
    tasks = ["ol-j9", "tele-k1"]
    c002 = selection.classes(attempts["c002"], selection.lineage_attempts("c002", by_id, attempts), tasks)
    assert c002 == {"ol-j9": "flaky", "tele-k1": "never"}
    assert selection.lineage("c005", by_id) == ["c002", "c000"]
    c005 = selection.classes(attempts["c005"], selection.lineage_attempts("c005", by_id, attempts), tasks)
    assert c005 == {"ol-j9": "unknown", "tele-k1": "never"}


def test_q_e2_18_always_is_not_pooled():
    """Q-E2-18 / CLS-6: a flagged parent with 2 own attempts: always uses its own attempts only."""
    base = pattern("c000", "x", "00000")
    own = [att("c002", "x", s, "P") for s in ("full", "fresh")]
    assert selection.classes(own, base, ["x"]) == {"x": "always"}
    assert selection.classes(own[:1], base, ["x"]) == {"x": "unknown"}


# ------------------------------------------------------------------------------------------------- Q-E2-2


def version(cid: str, total: Fraction, stage: str = "fresh", never: bool = True) -> list[dict]:
    """Attempts with score exactly `total`: whole tasks passed twice, one task at the fractional rate, the rest
    (t16 to t20 among them, so they stay never) failed twice. `never=False` passes every task once."""
    whole, frac = int(total), total - int(total)
    out = []
    for i, t in enumerate(TASKS):
        if i < whole:
            out += [att(cid, t, stage, "P", n=1), att(cid, t, stage, "P", n=2)]
        elif i == whole and frac:
            out += [att(cid, t, stage, "P" if n <= frac.numerator else "F", n=n)
                    for n in range(1, frac.denominator + 1)]
        else:
            out += [att(cid, t, stage, "F" if never else "P", n=1), att(cid, t, stage, "F", n=2)]
    return out


def archive(scores: dict[str, Fraction], children: dict[str, list[tuple[str, str]]],
            exhausted: frozenset[str] = frozenset()):
    """Metas and attempts of flagged versions (`scores`; c000 is the base) and their children (id, outcome)."""
    metas = [{"id": v, "parent": None if v == "c000" else "c000", "status": "flagged", "outcome": "flagged"}
             for v in scores]
    attempts = {v: version(v, s, "noise" if v == "c000" else "fresh", v not in exhausted) for v, s in scores.items()}
    for parent, kids in children.items():
        for cid, outcome in kids:
            if cid not in scores:
                metas.append({"id": cid, "parent": parent, "status": outcome.split(":")[0], "outcome": outcome})
    return metas, attempts


def select(scores, children=None, exhausted=frozenset()):
    metas, attempts = archive(scores, children or {}, exhausted)
    return selection.select_parent(metas, attempts, TASKS)


def test_q_e2_2_example_of_section_2():
    """Q-E2-2: the example of `03` section 2 returns c007 with reason top_stalled; with c006 void, or rejected
    at stage 0, c002 is not stalled and is chosen as top."""
    scores = {"c000": Fraction(69, 5), "c002": Fraction(29, 2), "c007": Fraction(14)}
    kids = {"c000": [("c001", "rejected:too_many_losses"), ("c002", "flagged"), ("c003", "rejected:loss_repeated"),
                     ("c005", "rejected:below_parent_mean"), ("c007", "flagged")],
            "c002": [("c004", "rejected:below_parent_mean"), ("c006", "rejected:canary_no_activation")]}
    s = select(scores, kids)
    assert (s.parent, s.reason) == ("c007", "top_stalled")
    assert s.record() == {"top": "c002", "stalled": ["c002"], "exhausted": [], "reason": "top_stalled"}
    for c006 in ("void:infra_broken", "rejected:smoke_failed"):
        s = select(scores, {**kids, "c002": [("c004", "rejected:below_parent_mean"), ("c006", c006)]})
        assert (s.parent, s.reason, s.stalled) == ("c002", "top", []), c006


def test_q_e2_2_ties_fewest_children_then_lowest_id():
    """Q-E2-2: equal scores go to the version with fewest children, then to the lowest id."""
    scores = {"c000": Fraction(12), "c002": Fraction(14), "c003": Fraction(14)}
    assert select(scores).parent == "c002"
    assert select(scores, {"c002": [("c009", "rejected:fix_not_repeated")]}).parent == "c003"
    assert select(scores, {"c002": [("c009", "void:budget")]}).parent == "c002"  # a void child is no child
    assert select(scores, {"c002": [("c009", "rejected:no_change")]}).parent == "c003"  # stage 0: still a child


@pytest.mark.parametrize("kids, stalled", [
    ([("c010", "rejected:below_parent_mean"), ("c011", "flagged"), ("c012", "rejected:too_many_losses")], False),
    ([("c010", "rejected:below_parent_mean"), ("c011", "void:infra_broken"), ("c012", "rejected:loss_repeated")],
     True),
    ([("c010", "rejected:below_parent_mean"), ("c011", "rejected:no_change"), ("c012", "rejected:smoke_failed")],
     False),
    ([("c010", "rejected:check_plan_invalid"), ("c011", "rejected:canary_rule_error"),
      ("c012", "rejected:full_rule_errors")], True),
    ([("c010", "rejected:below_parent_mean"), ("c011", "in_progress")], False),
])
def test_q_e2_2_stall_rule(kids, stalled):
    """Q-E2-2: a flagged child among the last two breaks a stall; void children and the candidate in progress are
    not children; only rejections at stage 1 or later count toward a stall."""
    s = select({"c000": Fraction(13), "c002": Fraction(14)}, {"c002": kids})
    assert (s.parent, "c002" in s.stalled) == (("c000", True) if stalled else ("c002", False))


@pytest.mark.parametrize("below, parent, reason", [
    (Fraction(1), "c003", "top_stalled"), (Fraction(101, 100), "c002", "all_stalled")])
def test_q_e2_2_window_is_inclusive(below, parent, reason):
    """Q-E2-2: a stalled top with the next version 1.0 below: taken; 1.01 below: not (`all_stalled`, top kept)."""
    stall = {"c002": [("c010", "rejected:below_parent_mean"), ("c011", "rejected:no_qualifying_fix")]}
    s = select({"c000": Fraction(5), "c002": Fraction(29, 2), "c003": Fraction(29, 2) - below}, stall)
    assert (s.parent, s.reason, s.top) == (parent, reason, "c002")


def test_q_e2_2_all_stalled_exhausted_and_none():
    """Q-E2-2: all stalled keeps top; an exhausted top is passed over (`top_exhausted`); all exhausted is none
    with `no_never_tasks`."""
    rej = [("rejected:below_parent_mean"), ("rejected:loss_repeated")]
    stall = {"c000": [("c010", rej[0]), ("c011", rej[1])], "c002": [("c012", rej[0]), ("c013", rej[1])]}
    s = select({"c000": Fraction(14), "c002": Fraction(29, 2)}, stall)
    assert (s.parent, s.reason, s.stalled) == ("c002", "all_stalled", [])  # nothing ranked above c002
    s = select({"c000": Fraction(13), "c002": Fraction(29, 2)}, exhausted=frozenset({"c002"}))
    assert s.record() == {"top": "c002", "stalled": [], "exhausted": ["c002"], "reason": "top_exhausted"}
    assert s.parent == "c000"
    s = select({"c000": Fraction(13), "c002": Fraction(29, 2)}, exhausted=frozenset({"c000", "c002"}))
    assert (s.parent, s.reason, s.exhausted) == (None, "no_never_tasks", ["c002", "c000"])


def test_q_e2_2_provisional_score_in_the_pool():
    """Q-E2-2 / `03` section 10: a flagged version whose fresh pass is pending is in the pool with its
    provisional score (its stage 2 trials)."""
    metas, attempts = archive({"c000": Fraction(12)}, {})
    metas.append({"id": "c002", "parent": "c000", "status": "flagged", "outcome": "flagged"})
    attempts["c002"] = [att("c002", t, "full", "P" if t <= "t15" else "F") for t in TASKS]
    assert selection.provisional(attempts["c002"], TASKS)
    s = selection.select_parent(metas, attempts, TASKS)
    assert (s.parent, s.reason) == ("c002", "top")


# ------------------------------------------------------------------------------------------------- Q-E2-3

SEED = 20261201
ALWAYS = TASKS[:11]
# The checked-in table: seed 20261201, tasks t01..t20, always tasks t01..t11.
TABLE = {"preservation": {"c001": "t09", "c002": "t02"},
         "sentinel_order": ["t17", "t10", "t11", "t07", "t12", "t18", "t03", "t13", "t14", "t06", "t02", "t08",
                            "t01", "t05", "t19", "t20", "t04", "t09", "t16", "t15"]}

PICKS = """
import json, sys
sys.path.insert(0, sys.argv[1])
from loop import select as s
tasks = [f"t{i:02d}" for i in range(1, 21)]
print(json.dumps({"preservation": {c: s.pick_preservation(tasks[:11], 20261201, c, {})[0] for c in ("c001", "c002")},
                  "sentinel_order": s.sentinel_order(tasks, 20261201)}))
"""

SHELL = r"""
set -eu
for c in c001 c002; do
  h=$(printf '%s' "20261201:$c:preservation" | sha256sum | cut -c1-64 | tr a-f A-F)
  i=$(echo "ibase=16; $h % B" | BC_LINE_LENGTH=0 bc)
  echo "$c $(printf 't%02d\n' $(seq 1 11) | sort | sed -n "$((i + 1))p")"
done
for i in $(seq 1 20); do
  t=$(printf 't%02d' "$i")
  echo "$(printf '%s' "20261201:sentinel:$t" | sha256sum | cut -c1-64) $t"
done | sort | cut -d' ' -f2
"""


def test_q_e2_3_seeded_picks_in_two_processes_and_a_shell():
    """Q-E2-3: the preservation picks for c001 and c002 and the sentinel order equal the checked-in table in this
    process, in two fresh processes and with `sha256sum` in a shell."""
    here = {"preservation": {c: selection.pick_preservation(ALWAYS, SEED, c, {})[0] for c in ("c001", "c002")},
            "sentinel_order": selection.sentinel_order(TASKS, SEED)}
    assert here == TABLE
    for _ in range(2):
        out = subprocess.run([sys.executable, "-c", PICKS, str(EVOLVER)], capture_output=True, text=True, check=True)
        assert json.loads(out.stdout) == TABLE
    lines = subprocess.run(["bash", "-c", SHELL], capture_output=True, text=True, check=True).stdout.split()
    assert dict(zip(lines[0:4:2], lines[1:4:2], strict=True)) == TABLE["preservation"]
    assert lines[4:] == TABLE["sentinel_order"]


def test_q_e2_3_rotation_wraps_and_seed_matters():
    """Q-E2-3: the always sentinels are the next always-passed tasks from the cursor in the fixed order; the
    cursor wraps; a different seed changes the picks."""
    order = TABLE["sentinel_order"]
    assert selection.pick_sentinels(order, ALWAYS, ["t15", "t16"], 0) == (["t15", "t16"], ["t10", "t11", "t07"], 4)
    assert selection.pick_sentinels(order, ALWAYS, ["t15"], 4) == (["t15"], ["t03", "t06", "t02"], 11)
    assert selection.pick_sentinels(order, ALWAYS, [], 17) == ([], ["t09", "t10", "t11"], 3)  # wraps past 20
    assert selection.pick_sentinels(order, ["t09", "t10"], [], 17) == ([], ["t09", "t10"], 2)  # n = len(A)
    assert selection.pick_sentinels(order, [], ["t15"], 5) == (["t15"], [], 5)
    assert selection.sentinel_order(TASKS, SEED + 1) != order
    assert [selection.pick_preservation(ALWAYS, SEED + 1, c, {})[0] for c in ("c001", "c002")] != ["t09", "t02"]


def test_q_e2_3_preservation_fallback():
    """Q-E2-3 / `03` section 10: with no always task the task with the highest r_p is used, ties to the lowest
    id, and the fallback is recorded."""
    rates = {"t03": Fraction(3, 5), "t01": Fraction(1, 5), "t02": Fraction(3, 5)}
    assert selection.pick_preservation([], SEED, "c001", rates) == ("t02", True)
    assert selection.pick_preservation(ALWAYS, SEED, "c001", rates) == ("t09", False)


def test_q_e2_3_preservation_fallback_is_never_a_treatment_task():
    """PRES-1 / `03` section 10: like an always task, the fallback is never a treatment task, even when every
    r_p is 0."""
    zero = {t: Fraction(0) for t in ("t01", "t02", "t03")}
    assert selection.pick_preservation([], SEED, "c001", zero, treatment=["t01", "t02"]) == ("t03", True)


def test_q_e2_1_unscored_fresh_trial_falls_back():
    """SC-1, SC-2: an infra-invalid fresh trial is no scored score attempt, so r_v(t) (passes / scored) has no
    value; it falls back to the stage 2 trial of t and the score is provisional."""
    attempts = [att("c004", "a", "full", "P"), att("c004", "a", "fresh", "I"),
                att("c004", "b", "full", "P"), att("c004", "b", "fresh", "F")]
    assert selection.rates(attempts, ["a", "b"]) == {"a": 1, "b": 0}
    assert selection.provisional(attempts, ["a", "b"])


def test_q_e2_14_gates_and_select_touch_no_file():
    """Q-E2-14 (static part): `gates.py` and `select.py` import no clock, network, random or file-system module
    and call no `open`. On the prompt surface `gates.py` reads trial folders (a behaviour signature is counted in
    `summary.json` and the sessions, `behaviour.py`), so it may import `pathlib`, and nothing else of the list."""
    banned = {"os", "pathlib", "io", "shutil", "tempfile", "glob", "fileinput", "time", "datetime", "random",
              "socket", "urllib", "http", "subprocess"}
    for name in ("gates.py", "select.py"):
        banned_here = banned - {"pathlib"} if name == "gates.py" else banned
        tree = ast.parse((EVOLVER / "loop" / name).read_text())
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        assert not imported & banned_here, (name, imported & banned_here)
        assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "open"]
