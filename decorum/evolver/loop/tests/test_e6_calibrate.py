"""WE6.5 (06): the calibration hook reads finished `results.json` files and reports the measured trial cost and
duration next to `eval.fallback_trial_cost_usd` and `eval.trial_margin_sec`; faux calls are left out."""

from __future__ import annotations

import json
import shutil

from conftest import EVOLVER, FIXTURES
from loop import calibrate


def test_calibrate_measures_the_trials_of_results_files(tmp_path):
    (tmp_path / "a").mkdir()
    shutil.copy(FIXTURES / "results-complete.json", tmp_path / "a" / "results.json")
    faux = json.loads((FIXTURES / "results-complete.json").read_text())
    faux["backend"] = "faux"
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "results.json").write_text(json.dumps(faux))
    m = calibrate.measure([tmp_path])
    assert m["trials"] == 4 and len(m["files"]) == 1 and any("faux" in s for s in m["skipped"])
    cost, duration = m["cost_usd"], m["duration_sec"]
    assert cost["n"] == 3 and abs(cost["mean"] - (0.05296 * 2 + 0.026504) / 3) < 1e-9
    assert cost["median"] == 0.05296 and cost["max"] == 0.05296
    assert duration["n"] == 4 and duration["median"] == (270 + 570) / 2 and duration["max"] == 570
    assert m["by_outcome"]["infra_error"]["cost_usd"] is None


def test_calibrate_prints_the_measurements_and_the_configured_values(tmp_path, capsys):
    assert calibrate.main([str(FIXTURES / "results-complete.json"),
                           "--config", str(EVOLVER / "loop" / "config.yaml")]) == 0
    out = capsys.readouterr().out
    assert "trials: 4" in out and "trial cost: n 3" in out and "trial duration: n 4, mean 370 s, median 420 s" in out
    assert "eval.fallback_trial_cost_usd 1.5" in out and "eval.trial_margin_sec 600" in out
    assert calibrate.main([str(tmp_path)]) == 1  # nothing to measure
