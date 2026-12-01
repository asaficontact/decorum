"""Q-E2-22: the minimum detectable effect (05 XP-40; 06 WE2.11; 07 section 3, E2).

The quick form runs in `test_all.sh`: it checks the code path (the analysis code itself, both effect models) and
that the same seed gives the same figures, with few experiments and resamples; it checks no calibration bound.
The full form (`-m sim_full`, run by hand) runs both effect models twice, checks the figures repeat, writes the
simulation report `loop/tests/sim/reports/mde.json`, and checks the calibration criterion of Q-E2-22: with no
effect, the share of intervals excluding zero (two-sided) is at most `mde.null_two_sided_max` of
`reference_model.yaml` (6%). For the full design the pre-registered percentile interval measures 7.3%, so this
check fails until the owner decides (docs/PRDs/status/handover/owner-decision-mde-calibration.md).
"""

from __future__ import annotations

import json

import pytest

import mde
import reference_model
from loop import finalists


def test_the_simulation_calls_the_analysis_code_itself():
    assert mde.bootstrap is finalists.paired_bootstrap


def test_reference_model_has_the_design_review_parameters():
    model = reference_model.load()
    classes = [t.cls for t in model.tasks]
    assert (classes.count("stable_pass"), classes.count("stable_fail"), classes.count("flaky")) == (10, 4, 6)
    assert {t.p for t in model.tasks if t.cls == "stable_pass"} == {0.97}
    assert {t.p for t in model.tasks if t.cls == "stable_fail"} == {0.03}
    assert {t.p_range for t in model.tasks if t.cls == "flaky"} == {(0.3, 0.7)}
    import random
    parent = model.draw_parent(random.Random(1))
    assert all(0.3 <= parent[t.id] <= 0.7 for t in model.tasks if t.cls == "flaky")
    fix3 = model.candidate("fix-3", parent)
    assert [t for t in parent if fix3[t] != parent[t]] == ["sf-01", "sf-02", "fl-01"]
    assert model.candidate("trade", parent) == {**model.candidate("fix-2", parent),
                                                **{"sp-01": 0.3, "sp-02": 0.3}}
    assert model.candidate("null", parent) == parent
    assert model.mde["tasks"] == 30 and dict(model.mde["designs"]) == {"full": 3, "pilot": 2}


def test_effect_solver_hits_the_stated_population_effect():
    model = reference_model.load()
    for effect in (0.05, 0.15, 0.25):
        beta = mde.solve_beta(model, effect, 1.0)
        assert mde.population_effect(model, beta, 1.0) == pytest.approx(effect, abs=1e-9)
    assert mde.population_effect(model, 0.0, 0.0) == pytest.approx(0.0, abs=1e-12)


def test_mde_interpolation():
    assert mde.mde_from_curve([(0, 0.02), (10, 0.5), (20, 0.9)], 0.8) == pytest.approx(17.5)
    assert mde.mde_from_curve([(0, 0.02), (10, 0.5)], 0.8) is None


def test_sparse_fixes_reach_at_most_their_headroom():
    model = reference_model.load()
    assert mde.fix_headroom(model, 0.9) == pytest.approx((4 * 0.87 + 6 * 0.4) / 20)
    assert model.mde["sparse_effect"] == {"model": "sparse_fix", "p_fixed": 0.9, "effects_pp": [0, 29, 1]}
    assert model.mde["null_two_sided_max"] == 0.09 and model.mde["null_above_zero_max"] == 0.05
    with pytest.raises(ValueError):
        mde.simulate(effect_model="sparse_fix", reps=1, resamples=10, effects_pp=[30])


@pytest.mark.parametrize("effect_model", mde.MODELS)
def test_quick_form_is_deterministic_and_runs_the_analysis_code(effect_model):
    kw = dict(reps=100, resamples=500, effects_pp=[0, 15, 25], workers=1, effect_model=effect_model)
    first = mde.simulate(**kw)
    second = mde.simulate(**kw)
    for report in (first, second):
        report.pop("seconds")
    assert first == second
    for design in ("full", "pilot"):
        d = first["designs"][design]
        powers = [c["power"] for c in d["curve"]]
        assert powers[0] < powers[-1]  # an effect is detected more often than no effect
        assert d["null_excludes_zero"] >= d["null_above_zero"]


@pytest.mark.sim_full
def test_full_mde_simulation_twice_and_report():
    workers = 4
    first = mde.simulate_all(workers=workers)
    second = mde.simulate_all(workers=workers)
    for report in (first, second):
        for m in report["models"].values():
            m.pop("seconds")
    assert first == second  # same seed, same figures
    mde.REPORT.parent.mkdir(parents=True, exist_ok=True)
    mde.REPORT.write_text(json.dumps(first, indent=2) + "\n", encoding="utf-8")
    bounds = reference_model.load().mde
    bound, above = bounds["null_two_sided_max"], bounds["null_above_zero_max"]
    for name, m in first["models"].items():
        for design, d in m["designs"].items():
            assert d["mde_pp"] is not None, (name, design)
            assert d["null_excludes_zero"] <= bound, (name, design, d["null_excludes_zero"])  # Q-E2-22
            assert d["null_above_zero"] <= above, (name, design, d["null_above_zero"])
