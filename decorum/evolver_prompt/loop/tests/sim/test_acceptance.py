"""Q-E2-13: the acceptance simulation (03 section 8, SIM-1 to SIM-6; 06 WE2.10; 07 section 3, E2).

The quick form runs in `test_all.sh`: few rounds, checking the code path (the real `select.py`, `gates.py` and
the fake backend in memory mode), determinism (SIM-6) and that the figures do not depend on the chunking. The full
form (`-m sim_full`, run by hand, about an hour on 4 workers) runs the full simulation again and checks that it
gives exactly the checked-in report `loop/tests/sim/reports/acceptance.json` (the first run): same seed, same
figures. The checked-in report is written by `python decorum/evolver_prompt/loop/tests/sim/acceptance.py --workers 4`.
"""

from __future__ import annotations

import json

import pytest

import acceptance
import reference_model
from loop import gates
from loop import select as selection
from loop.fake import backend as fake_backend

OUTCOMES = {"flagged", "stop:no_never_tasks", "rejected:check_plan_invalid", "rejected:canary_no_activation",
            "rejected:below_parent_mean", "rejected:no_qualifying_fix", "rejected:too_many_losses",
            "rejected:fix_not_repeated", "rejected:loss_repeated"}


def test_the_simulation_runs_the_real_code_and_the_one_fake():
    assert acceptance.gates is gates and acceptance.selection is selection
    assert acceptance.FakeBackend is fake_backend.FakeBackend


def test_parameters_and_reference_model():
    params = acceptance.load_params()
    assert params["rounds"] == 20000 and params["effects"] == ["null", "fix-2", "fix-3", "harm-2", "trade"]
    assert {s: params["scenarios"][s]["noise_passes"] for s in "ABC"} == {"A": 5, "B": 3, "C": 5}
    assert params["scenarios"]["C"]["parent_effect"] == "fix-2"
    assert params["plan"]["signature_rate"] == 1.0 and params["sim5_threshold"] == 0.15
    model = reference_model.load()
    assert set(params["effects"]) <= set(model.candidates)


def test_quick_form_is_deterministic_and_independent_of_chunking():
    first = acceptance.stable(acceptance.simulate(rounds=8, chunk=3, with_variants=False))
    second = acceptance.stable(acceptance.simulate(rounds=8, chunk=8, with_variants=False))
    assert first == second


def test_quick_form_code_path():
    report = acceptance.simulate(rounds=12, chunk=12, with_variants=False)
    for s, entry in report["scenarios"].items():
        for effect, cell in entry["effects"].items():
            assert cell["rounds"] == 12
            assert set(cell["outcomes"]) <= OUTCOMES, (s, effect, cell["outcomes"])
            assert cell["cp7_share"] == 0.0  # the simulated plan satisfies CP-7 by construction (SIM-1)
            reached = 12 - sum(c["count"] for o, c in cell["outcomes"].items()
                               if o in ("stop:no_never_tasks", "rejected:canary_no_activation"))
            assert cell["mean_trials"]["full"] * 12 == pytest.approx(20 * reached, abs=0.01)
            assert cell["mean_trials"]["fresh"] * 12 == pytest.approx(20 * cell["flagged"], abs=0.01)
            assert set(cell["drift_flips"]) == {"1", "2", "3"}
            assert cell["drift_flips"]["2"]["flagged"] == cell["flagged"]
    a = report["scenarios"]["A"]["effects"]
    assert a["fix-3"]["flagged"] > 0  # the rule can flag a true fix
    assert report["scenarios"]["C"]["parent_tries"]["mean"] >= 1
    assert set(report["sim5"]["null_false_accept"]) == {"A", "B", "C"}


def test_both_check_plan_forms_decide_alike():
    """With signature_rate 1 the removal form (max_count 0) and the appearance form (min_count 1) see the same
    draws and must reach the same outcomes: two code paths of CP-5, CP-7, G1.5 and ACC-4a."""
    params = acceptance.load_params()
    removal = acceptance._merge(params, {"plan": {"form": "removal"}})
    a = acceptance.simulate(rounds=6, scenarios=["A", "C"], with_variants=False)
    b = acceptance.simulate(params=removal, rounds=6, scenarios=["A", "C"], with_variants=False)
    for s in ("A", "C"):
        for e in params["effects"]:
            assert a["scenarios"][s]["effects"][e]["outcomes"] == b["scenarios"][s]["effects"][e]["outcomes"]


def test_no_signature_no_flag():
    """signature_rate 0: the expected decision never occurs, so the canary never activates (G1.5)."""
    params = acceptance._merge(acceptance.load_params(), {"plan": {"signature_rate": 0.0}})
    report = acceptance.simulate(params=params, rounds=4, scenarios=["A"], with_variants=False)
    for cell in report["scenarios"]["A"]["effects"].values():
        assert set(cell["outcomes"]) <= {"rejected:canary_no_activation", "stop:no_never_tasks"}


def test_checked_in_report_matches_the_parameters():
    """SIM-6: the parameter file and the output table are checked in, and the report names the parameters and
    the part of the reference model it was computed on. A SIM-5 finding is printed, not failed: the owner
    decides (Q-E8-1)."""
    report = json.loads(acceptance.REPORT.read_text(encoding="utf-8"))
    params = acceptance.load_params()
    assert report["parameters"] == params
    assert report["reference_model"] == acceptance.model_digest()
    assert report["rounds"] == params["rounds"] and set(report["scenarios"]) == set(params["scenarios"])
    nulls = {s: e["effects"]["null"]["rate"] for s, e in report["scenarios"].items()}
    assert report["sim5"]["null_false_accept"] == nulls
    assert report["sim5"]["exceeded"] == sorted(s for s, r in nulls.items() if r > params["sim5_threshold"])
    if report["sim5"]["exceeded"]:
        print(f"SIM-5 FINDING: null false accept above {params['sim5_threshold']:.0%} in "
              f"{', '.join(report['sim5']['exceeded'])}: the owner decides before E8")


@pytest.mark.sim_full
def test_full_acceptance_simulation_reproduces_the_report():
    """Q-E2-13 run twice: the checked-in report is the first run; this is the second (4 workers at most)."""
    checked_in = json.loads(acceptance.REPORT.read_text(encoding="utf-8"))
    again = acceptance.simulate(workers=4)
    print(acceptance.table(again))
    if again["sim5"]["exceeded"]:
        print(f"SIM-5 FINDING: null false accept above {again['sim5']['threshold']:.0%} in "
              f"{', '.join(again['sim5']['exceeded'])}: the owner decides before E8")
    assert acceptance.stable(again) == acceptance.stable(checked_in)
