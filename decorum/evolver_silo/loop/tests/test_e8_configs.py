"""The run configurations kept ready for the paid steps E7 and E8 (`loop/configs/`; 06 WE7.6, WE8.1).

Each file loads with the loop's own loader and validation (`evolve.validate_config`), has the key set of
`loop/config.yaml` (02 section 5.1, the only source of keys), carries the values 02 section 5.1 and 06 WE8.1 state,
and keeps every other value of `loop/config.yaml`, so a recalibration there (06 WE6.5) shows up here. The reserve
arithmetic of 02 EA-22 and EA-50 is computed with the loop's own reserve functions: the planned noise run and rounds
fit inside `budget.rounds_usd`, and `reserved_final_usd` for finalists and test stays under `budget.run_usd`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from conftest import EVOLVER

from loop.evolve import (DEFAULT_CONFIG, STAGE_CAPS, arm_caps, reserved_final_usd, round_reserve, stage_reserve,
                         validate_config)

CONFIGS = EVOLVER / "loop" / "configs"
# Split sizes of 05 XP-1; setup-3 has 3 tasks (05 section 5).
N_EVOLVE, N_VALIDATION, N_TEST, N_SETUP = 20, 20, 30, 3

# What each file changes against loop/config.yaml (dotted leaf paths). Everything else must be equal.
PILOT = {
    "run.tier": "pilot", "noise.passes": 3, "stop.max_full_passes": 3, "stop.max_rounds": 3,
    "budget.run_usd": 600, "budget.rounds_usd": 270, "budget.stage_caps_usd.noise": 115,
    "finalists.top_k": 1, "finalists.validation_passes": 1, "budget.stage_caps_usd.validation_arm": 39,
    "test.attempts": 2, "test.arms": ["winner", "base"], "budget.stage_caps_usd.test_arm": 117,
}
FULL = {"budget.run_usd": 1400, "budget.rounds_usd": 530, "test.attempts": 3}  # 06 WE8.1, equal to the defaults
SETUP = {  # 02 section 5.1, the complete configuration of the setup run
    "run.slug": "setup", "run.kind": "setup", "run.tier": "full", "datasets.evolve": "setup-3", "noise.passes": 2,
    "stop.max_full_passes": 1, "stop.max_rounds": 1, "budget.run_usd": 60, "budget.rounds_usd": 40,
    "budget.stage_caps_usd.canary": 8, "budget.stage_caps_usd.full": 8, "budget.stage_caps_usd.sentinel": 8,
    "budget.stage_caps_usd.parent_rerun": 8, "budget.stage_caps_usd.confirm": 8, "budget.stage_caps_usd.fresh": 0,
    "budget.stage_caps_usd.noise": 12,
}
# 02 section 5.1 prints `datasets: { evolve: setup-3 }` with "no validation or test dataset is named".
SETUP_ABSENT = {"datasets.validation", "datasets.test"}
COMMON = {"backend": "local", "proposer.isolation_level": "container"}  # P1-N1; 02 EA-48
FILES = {"setup.yaml": SETUP, "pilot.yaml": PILOT, "full.yaml": FULL}


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _leaves(d: dict, prefix: str = "") -> dict[str, object]:
    """Dotted path -> value for every leaf; a non-empty mapping is descended, an empty one is a leaf."""
    out: dict[str, object] = {}
    for key, value in d.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            out.update(_leaves(value, path + "."))
        else:
            out[path] = value
    return out


@pytest.fixture(scope="module")
def default() -> dict:
    return _load(DEFAULT_CONFIG)


@pytest.mark.parametrize("name", sorted(FILES))
def test_loads_and_validates_with_the_loop(name):
    cfg = _load(CONFIGS / name)
    assert validate_config(cfg) == [], name
    assert set(STAGE_CAPS) <= set(cfg["budget"]["stage_caps_usd"])


@pytest.mark.parametrize("name", sorted(FILES))
def test_key_set_is_that_of_loop_config(name, default):
    keys, wanted = set(_leaves(_load(CONFIGS / name))), set(_leaves(default))
    absent = SETUP_ABSENT if name == "setup.yaml" else set()
    assert keys == wanted - absent, (sorted(keys - wanted), sorted(wanted - absent - keys))


@pytest.mark.parametrize("name", sorted(FILES))
def test_stated_values_and_defaults_elsewhere(name, default):
    leaves, base = _leaves(_load(CONFIGS / name)), _leaves(default)
    stated = {**FILES[name], **COMMON}
    for path, value in stated.items():
        assert leaves[path] == value, (name, path)
    for path, value in leaves.items():
        if path not in stated:
            assert value == base[path], (name, path, value, base[path])


def test_the_configs_run_on_the_local_backend_and_prime_is_refused():
    """This arm has no Prime backend: the configurations say `backend: local`, and `backend: prime` is refused."""
    for name in ("pilot.yaml", "full.yaml"):
        text = (CONFIGS / name).read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if ln.startswith("backend:")]
        assert lines == ["backend: local"], name
        cfg = yaml.safe_load(text.replace("backend: local", "backend: prime"))
        assert validate_config(cfg) == ["backend must be local, faux or fake"]


def _init_concurrency_ok(cfg: dict) -> bool:
    """The two EA-52 checks `evolve.py init` makes (cmd_init), restated: windows never exceed the total."""
    ev = cfg["eval"]
    ok = ev["concurrency_full"] + ev["concurrency_sentinel"] <= ev["concurrency_total"] \
        and ev["concurrency_small"] <= ev["concurrency_total"]
    if cfg["run"]["kind"] != "setup":
        ok = ok and max(cfg["finalists"]["top_k"] + 1,
                        len(cfg["test"]["arms"]) + len(cfg["test"]["optional_arms"])) <= ev["concurrency_total"]
    return ok


@pytest.mark.parametrize("name", sorted(FILES))
def test_init_concurrency_checks_pass(name):
    assert _init_concurrency_ok(_load(CONFIGS / name))


def reserve_plan(cfg: dict) -> dict:
    """The reserve arithmetic of 02 EA-22 and EA-50 for a main run, with the loop's functions: the planned noise run,
    `stop.max_full_passes` rounds that each reach a decision and a fresh pass, and the money kept for VALIDATION and
    TEST."""
    noise = stage_reserve(cfg, "noise", cfg["noise"]["passes"] * N_EVOLVE)
    per_round = round_reserve(cfg, N_EVOLVE) + stage_reserve(cfg, "fresh", N_EVOLVE)
    rounds = cfg["stop"]["max_full_passes"] * per_round
    final = reserved_final_usd(cfg, N_VALIDATION, N_TEST)
    return {"noise": noise, "per_round": per_round, "rounds": rounds, "final": final}


@pytest.mark.parametrize("name, final, noise, rounds", [
    ("pilot.yaml", 240.0, 90.0, 3 * 86.5),   # 02 EA-50: (2 x 1 x 20 + 2 x 2 x 30) x 1.50
    ("full.yaml", 450.0, 150.0, 6 * 86.5),   # 02 EA-50: (3 x 2 x 20 + 2 x 3 x 30) x 1.50 (arms winner, base)
])
def test_reserve_arithmetic(name, final, noise, rounds):
    cfg = _load(CONFIGS / name)
    b, caps = cfg["budget"], cfg["budget"]["stage_caps_usd"]
    plan = reserve_plan(cfg)
    assert plan["final"] == final and plan["noise"] == noise and plan["rounds"] == rounds
    assert round_reserve(cfg, N_EVOLVE) == 56.5  # 02 EA-22: 10 + 31 trials x 1.50
    # The planned noise run fits its stage cap; the planned rounds fit budget.rounds_usd.
    assert plan["noise"] <= caps["noise"]
    assert plan["rounds"] <= b["rounds_usd"]
    # The plan under the hard cap: noise + the whole rounds bucket + the reserve for finalists and test.
    assert plan["noise"] + b["rounds_usd"] + plan["final"] <= b["run_usd"]
    # EA-50 admission of each planned round: (left - reserved_final_usd) and the rounds remainder cover its reserve.
    spent = plan["noise"]
    for _ in range(cfg["stop"]["max_full_passes"]):
        left = min(b["run_usd"] - spent - plan["final"], b["rounds_usd"] - (spent - plan["noise"]))
        assert left >= plan["per_round"]
        spent += plan["per_round"]
    # EA-41: each finalist's and each test arm's planned trials fit its stage cap, and the per-arm caps granted from
    # the reserve leave no arm short of its plan.
    finalists = cfg["finalists"]["top_k"] + 1
    v_reserve = stage_reserve(cfg, "validation", cfg["finalists"]["validation_passes"] * N_VALIDATION)
    t_reserve = stage_reserve(cfg, "test", cfg["test"]["attempts"] * N_TEST)
    assert v_reserve <= caps["validation_arm"] and t_reserve <= caps["test_arm"]
    assert finalists * v_reserve + len(cfg["test"]["arms"]) * t_reserve == plan["final"]
    assert all(c >= v_reserve for c in arm_caps(finalists * v_reserve, caps["validation_arm"], finalists))
    arms = len(cfg["test"]["arms"])
    assert all(c >= t_reserve for c in arm_caps(arms * t_reserve, caps["test_arm"], arms))


def test_setup_run_arithmetic():
    """The setup run: nothing is reserved for finalists and test; part b1 (one session and one trial), the 2-pass
    noise run on setup-3 and one round's reserve fit the $60 hard cap; part c's canaries are beside it (EA-9)."""
    cfg = _load(CONFIGS / "setup.yaml")
    caps = cfg["budget"]["stage_caps_usd"]
    assert reserved_final_usd(cfg, 0, 0) == 0.0
    b1 = stage_reserve(cfg, "proposer", 0) + stage_reserve(cfg, "canary", 1)
    noise = stage_reserve(cfg, "noise", cfg["noise"]["passes"] * N_SETUP)
    round_ = round_reserve(cfg, N_SETUP)
    assert (b1, noise, round_) == (11.5, 9.0, 31.0)
    assert noise <= caps["noise"] and round_ <= cfg["budget"]["rounds_usd"]
    assert b1 + noise + round_ <= cfg["budget"]["run_usd"]
    assert caps["fresh"] == 0  # no fresh pass in a setup run
    assert stage_reserve(cfg, "canary", 3) <= caps["canary"]  # one part c canary: 3 tasks x 1 attempt, cap $8


@pytest.mark.parametrize("name", ["config.yaml", "configs/pilot.yaml", "configs/full.yaml", "configs/setup.yaml"])
def test_silo_surface_keys(name):
    """The Silo-Bench Evolver's keys (docs/PRDs/evolver-silo/PLAN.md sections 2 to 4): every call in silo mode with a
    wall clock per team run, c000 the Silo base, the version limits of G0.5 (`rulebook.py` and `wiring.json`
    together), the surface arm `both`, the bridge's check with its scripted smoke at G0.6, the two test arms; no
    rule-surface or prompt-surface key."""
    cfg = _load(CONFIGS.parent / name if name == "config.yaml" else CONFIGS / name.split("/", 1)[1])
    assert cfg["eval"]["mode"] == "silo" and cfg["eval"]["trial_wall_clock_sec"] > 0
    assert cfg["run"]["base_version"] == "decorum/evolver_silo/versions/v000-silo-base"
    assert cfg["limits"] == {"changed_lines": 120, "version_bytes": 12000}
    assert cfg["surface"] == {"arm": "both"}
    assert cfg["stage0"]["smoke"] is True and cfg["stage0"]["gate_timeout_sec"] > 0
    assert cfg["test"]["arms"] == ["winner", "base"] and cfg["test"]["optional_arms"] == []
    assert "comparison_version" not in cfg["test"]

