"""Q-E2-22: the minimum detectable effect (05 XP-40; 06 WE2.11; 07 section 3, E2).

The quick form runs in `test_all.sh` (fewer experiments and resamples); the full form (`-m sim_full`, run by hand)
runs the full simulation twice, checks it gives the same figures, and writes the simulation report
`loop/tests/sim/reports/mde.json`, whose MDE replaces "<MDE from E2>" in the documents.

"With a true effect of zero the share of intervals excluding zero is at most 6%" is checked on intervals that
exclude zero in the winner's favour, the reading of "exclude zero" that 05 section 20 item 17 fixes for XP-37
(the only exclusion that can call a comparison shown for the winner). The two-sided share is recorded in the
report beside it.
"""

from __future__ import annotations

import json
import os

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


def test_quick_form_is_deterministic_and_sane():
    kw = dict(reps=120, resamples=1000, effects_pp=[0, 15, 30], workers=1)
    first = mde.simulate(**kw)
    second = mde.simulate(**kw)
    for report in (first, second):
        report.pop("seconds")
    assert first == second
    for design in ("full", "pilot"):
        curve = first["designs"][design]["curve"]
        powers = [c["power"] for c in curve]
        assert powers == sorted(powers) and powers[-1] >= 0.8
        assert curve[0]["power"] <= 0.06  # no effect: intervals above zero at most 6%
    assert first["designs"]["full"]["curve"][1]["power"] >= first["designs"]["pilot"]["curve"][1]["power"]


@pytest.mark.sim_full
def test_full_mde_simulation_twice_and_report():
    workers = max(1, (os.cpu_count() or 2) - 2)
    first = mde.simulate(workers=workers)
    second = mde.simulate(workers=workers)
    seconds = first.pop("seconds") + second.pop("seconds")
    assert first == second  # same seed, same figures
    for design in ("full", "pilot"):
        d = first["designs"][design]
        assert d["mde_pp"] is not None
        assert d["curve"][0]["effect_pp"] == 0 and d["curve"][0]["power"] <= 0.06
    first["seconds"] = round(seconds / 2, 1)
    mde.REPORT.parent.mkdir(parents=True, exist_ok=True)
    mde.REPORT.write_text(json.dumps(first, indent=2) + "\n", encoding="utf-8")
