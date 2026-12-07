"""Q-E6-2 (07; 06 WE6.2, E-15a) on the Silo surface: `evaluate.sh --backend faux` on the engine's scripted trial
(`DECORUM_FAUX_TRIAL=engine`, collect.py): each trial is the Silo-Bench engine's scripted smoke run (the bridge's
`trial` on its smoke instance, five scripted agents) under the call's version and rule mode, so the version's rules
and wiring really run. It stands where phase 1's kernel scripted trial (`--faux smoke`) stood in the other arms.
`needs_silo_bench`: it runs the real engine (no model).

- A version whose rule raises during the run gives `rule_invalid`.
- The engine's blocks by a rule are what the activation gate reads (this surface's behaviour signature, PLAN.md 5).
- The version hash is this arm's `hash version`, and the trial records the engine it ran on.
- The rewards file's semantics are unchanged on the engine's trial (cli.md 6.2).
- `--rule-mode all=describe_only` reaches the engine: the rules are shown and block nothing.

The calls run in process (as test_e5_evaluate.py's).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from e2_helpers import RULE, silo_version
from e5_support import FIXTURE_2, REWARDS, TASK_A, TASK_B, V900, V900_SHA, load, validate_results

from conftest import EVOLVER, NO_SILO_BENCH

import collect
from loop import behaviour, gates, hashes, paths
from loop.backend import _session_models
from silo import bridge

pytestmark = pytest.mark.needs_silo_bench

BLOCKS = {"metric": "rule_blocks", "rule": RULE, "min_count": 1}  # the v900 rule blocks early finalizes
OTHER = {"metric": "rule_blocks", "rule": "no_such_rule", "min_count": 1}
# A rule the validator accepts (none of its trial views has two posts sent and two read in round 3) that divides by
# zero in the scripted run, where some agent reaches that state (as test_silo_launch.py's).
RAISING = '''

@rule(applies_to="finalize", max_blocks=1, statement="A rule whose check divides by zero.", message="No.")
def raising(event, view):
    a = view.posts_sent - 2
    b = view.posts_read - 2
    c = event.round - 3
    return 1 / (a * a + b * b + c * c) > 0
'''


def version_with(tmp: Path, extra: str = "", name: str = V900, rules: tuple[str, ...] = (RULE,)) -> Path:
    """The fixture version of the E5 tests (a child of the base with the rule `RULE`; hash `V900_SHA`), with `extra`
    appended to its rulebook; `rules=()` leaves `RULE` out."""
    folder = silo_version(tmp / "versions", name, rules)
    if extra:
        (folder / paths.RULEBOOK).write_text((folder / paths.RULEBOOK).read_text() + extra)
    return folder


@pytest.fixture
def faux(monkeypatch, tmp_path):
    monkeypatch.setenv("DECORUM_FAUX_TRIAL", "engine")
    monkeypatch.delenv("DECORUM_FAUX_REWARDS", raising=False)
    for k in ("TASK_IDS", "DRY_RUN", "AUTHORITY_MODEL", "WORKER_MODEL"):
        monkeypatch.delenv(k, raising=False)

    def run(version: Path, *flags: object, out: str = "out") -> dict:
        args = [str(version), str(FIXTURE_2), "--backend", "faux", "--no-manifest-write", "--out", str(tmp_path / out),
                *map(str, flags)]
        assert collect.evaluate(args) == 0
        results = load(tmp_path / out / "results.json")
        validate_results(results)
        return results

    return run


def trial_summary(trial: dict) -> dict:
    return load(Path(trial["trial_dir"]) / "summary.json")


def test_q_e6_2_the_trial_is_the_engines_scripted_run_and_the_hashes_are_this_arms(faux, tmp_path):
    v900 = version_with(tmp_path)
    r = faux(v900, "--tasks", TASK_A)
    trial = r["attempts"][0]["trials"][0]
    folder = Path(trial["trial_dir"])
    s = trial_summary(trial)
    assert (trial["outcome"], trial["validity"], trial["rule_errors"]) == ("passed", "valid", 0)
    assert (folder / "bridge.log").is_file() and (folder / "job.json").is_file()  # no fixture holds them
    assert load(folder / "kernel_exit.json") == {"exit_code": 0}
    assert (folder / "transcript.jsonl").stat().st_size > 0 and s["team"]["rounds"] >= 1
    job = load(folder.parents[2] / "config.json")  # the faux job folder
    assert job["faux_trial"] == "engine"
    assert r["version_sha256"] == s["version"]["sha256"] == hashes.hash_version(v900) == V900_SHA
    assert s["version"]["name"] == r["version"] == V900
    assert r["kernel_sha256"] == hashes.hash_kernel(EVOLVER.parent)
    assert s["silo"]["sha256"] == bridge.engine_hash() and s["silo"]["scripted"] is True  # the engine it ran on
    assert (s["cost_usd"], trial["cost_usd"]) == (0, 0)  # the faux cost (cli.md 6.1)
    assert s["models"] == {"authority": r["models"]["manager"], "worker": r["models"]["member"],
                           "authority_thinking": r["thinking"]["manager"], "worker_thinking": r["thinking"]["member"]}
    assert (s["mode"], s["rule_mode"]) == ("silo", "enforce")
    sessions = list(folder.glob("sessions/*/*.jsonl"))
    assert sessions and set().union(*map(_session_models, sessions)) <= set(r["models"].values())


def test_q_e6_2_a_rule_that_raises_during_the_run_gives_rule_invalid(faux, tmp_path):
    # without RULE, which would block the finalize before the raising check is reached
    r = faux(version_with(tmp_path, RAISING, name="v901-raising", rules=()), "--tasks", TASK_A)
    trial = r["attempts"][0]["trials"][0]
    assert (trial["outcome"], trial["validity"]) == ("invalid", "rule_invalid") and trial["rule_errors"] >= 1
    s = trial_summary(trial)
    assert s["rule_errors"] >= 1  # counted by the engine, not set by the faux writer
    assert r["summary"]["invalid"] == 1 and r["summary"]["pass_rate_per_attempt"] == [0.0]


def test_q_e6_2_the_engines_blocks_are_what_the_activation_gate_reads(faux, tmp_path):
    r = faux(version_with(tmp_path), "--tasks", TASK_A)
    folder = Path(r["attempts"][0]["trials"][0]["trial_dir"])
    assert gates.activation(folder, BLOCKS) >= 1 and gates.signature(folder, BLOCKS)
    assert gates.activation(folder, OTHER) == 0 and not gates.signature(folder, OTHER)
    base_dir =shutil.copytree(EVOLVER / "versions" / "v000-silo-base", tmp_path / "versions" / "v000-silo-base")
    plain = faux(base_dir, "--tasks", TASK_A, out="base")
    plain_folder = Path(plain["attempts"][0]["trials"][0]["trial_dir"])
    assert gates.activation(plain_folder, BLOCKS) == 0  # the base has no rule: nothing is blocked
    assert plain["version_sha256"] == hashes.hash_version(base_dir)


def test_q_e6_2_the_rewards_file_semantics_are_unchanged_on_the_engines_trial(faux, tmp_path, monkeypatch):
    """The E5 tests' rewards file (every entry kind) gives the outcomes it gives on the fixture replay
    (test_e5_evaluate.py Q-E5-1): an activation override is written over the engine's own count, `"rule_error"` is
    the fixture's rule error (no engine run) and `"infra_error_once"` is retried once."""
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(REWARDS))
    r = faux(version_with(tmp_path), "--attempts", "2", "--retry-infra", "1")
    got = [(a["attempt"], t["task"], t["outcome"], t["infra_retries"]) for a in r["attempts"] for t in a["trials"]]
    assert got == [(1, TASK_A, "passed", 0), (1, TASK_B, "invalid", 0), (2, TASK_A, "passed", 0),
                   (2, TASK_B, "passed", 1)]
    by = {(a["attempt"], t["task"]): t for a in r["attempts"] for t in a["trials"]}
    override = Path(by[(2, TASK_A)]["trial_dir"])
    assert behaviour.count(override, {"metric": "rule_blocks", "rule": RULE}) == 2  # the entry's override
    assert (Path(by[(2, TASK_A)]["trial_dir"]) / "bridge.log").is_file()
    assert not (Path(by[(1, TASK_B)]["trial_dir"]) / "bridge.log").exists()  # "rule_error": the fixture's
    # the fixture copy names no engine, so the call combines it with the engine's own trials
    assert trial_summary(by[(1, TASK_B)])["silo"]["sha256"] == collect.NO_ENGINE
    assert trial_summary(by[(1, TASK_A)])["silo"]["sha256"] == bridge.engine_hash()


def test_q_e6_2_the_rule_mode_reaches_the_engine(faux, tmp_path):
    """`--rule-mode all=describe_only` is passed to the engine: the rules are shown to the agents and block
    nothing, and the summary records the mode."""
    v900 = version_with(tmp_path)
    r = faux(v900, "--tasks", TASK_A, "--rule-mode", "all=describe_only", out="describe")
    trial = r["attempts"][0]["trials"][0]
    s = trial_summary(trial)
    assert r["rule_mode"] == s["rule_mode"] == "describe_only"
    assert load(Path(trial["trial_dir"]) / "job.json")["rules_mode"] == "announce"  # the engine's name for it
    assert gates.activation(Path(trial["trial_dir"]), BLOCKS) == 0 and trial["outcome"] == "passed"


def test_q_e6_2_the_source_is_the_fixture_unless_the_engine_is_asked_for(monkeypatch):
    monkeypatch.delenv("DECORUM_FAUX_TRIAL", raising=False)
    assert collect.engine_trial_unavailable() is None  # this test sees the operator's checkout (needs_silo_bench)
    assert collect.faux_trial_source() == "fixture"
    monkeypatch.setenv("DECORUM_FAUX_TRIAL", "engine")
    assert collect.faux_trial_source() == "engine"
    monkeypatch.setenv("DECORUM_FAUX_TRIAL", "kernel")  # phase 1's source: no kernel trial on this surface
    with pytest.raises(collect.UsageError, match="give fixture or engine"):
        collect.faux_trial_source()
    monkeypatch.setenv("DECORUM_FAUX_TRIAL", "engine")
    monkeypatch.setenv("SILO_BENCH_DIR", NO_SILO_BENCH)
    monkeypatch.delenv("SILO_PYTHON", raising=False)
    assert collect.engine_trial_unavailable() is not None
    with pytest.raises(collect.UsageError, match="cannot run here"):
        collect.faux_trial_source()


def test_the_smoke_instance_is_the_bridges():
    """collect.py names the bridge's smoke instance and round limit; they must stay the bridge's."""
    text = (paths.silo_bench_dir() / paths.BRIDGE).read_text()
    assert f'SMOKE_TASK = REPO / "{collect.ENGINE_SMOKE_TASK.replace("/", chr(34) + " / " + chr(34))}"' in text
    assert f"SMOKE_ROUNDS = {collect.ENGINE_SMOKE_ROUNDS}" in text
