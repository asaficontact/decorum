"""Q-E6-2 (07; 06 WE6.2, E-15a): `evaluate.sh --backend faux` on the kernel's scripted trial (`contracts/cli.md` 6.1,
"From phase1-m4": each trial is the kernel's `--faux smoke` trial with the given version, mode and rule mode, so the
version's rule files really run). `needs_m4`: the scripted trial with `--rule-mode` is phase 1's W4.18 and K-7a.

- A version whose rule throws under its set value gives `rule_invalid`.
- A version whose rule refuses a close gives a `by_hook` refuse count, which the activation gate reads.
- The version hash equals `main.ts hash version` (and the kernel hash `main.ts hash kernel`).
- The rewards file's semantics are unchanged on the scripted trial (cli.md 6.2).

The calls run in process (as test_e5_evaluate.py's), with `DECORUM_FAUX_TRIAL=kernel` so a tree that cannot run the
scripted trial fails here instead of falling back to the fixture replay.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import jsonschema
import pytest
from e5_support import FIXTURE_2, REWARDS, TASK_A, TASK_B, load, validate_results

from conftest import EVOLVER, FIXTURES

import collect
from loop import gates, hashes
from loop.backend import _session_models

pytestmark = pytest.mark.needs_m4

CLOSE_RULE = "task.close"
REFUSAL = {"rule": CLOSE_RULE, "hook": "task.close", "effect": "refuse", "min_count": 1}
TRACE = load(EVOLVER.parent / "kernel" / "test" / "trace.schema.json")


def version_with(tmp: Path, change: tuple[str, str] | None = None, name: str = "v900-fixture") -> Path:
    """A copy of a contract fixture version, with one text replacement in its `task.close` rule."""
    dest = tmp / "versions" / name
    shutil.copytree(FIXTURES / name, dest)
    if change is not None:
        rule = dest / "rules" / f"{CLOSE_RULE}.ts"
        text = rule.read_text()
        assert change[0] in text, change
        rule.write_text(text.replace(change[0], change[1]))
    return dest


THROWS = ('"task.close": (event, state, value) => {',
          '"task.close": (event, state, value) => {\n      if (value === "self") throw new Error("faux: throws under self");')
REFUSES = ('if (event.actor.role === "member" && event.actor.name !== event.owner)', 'if (event.actor.role === "member")')


@pytest.fixture
def faux(monkeypatch, tmp_path):
    monkeypatch.setenv("DECORUM_FAUX_TRIAL", "kernel")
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


def test_q_e6_2_the_trial_is_the_kernel_s_scripted_trial_and_the_hashes_are_main_ts_s(faux, tmp_path):
    v900 = version_with(tmp_path)
    r = faux(v900, "--tasks", TASK_A)
    trial = r["attempts"][0]["trials"][0]
    s = trial_summary(trial)
    assert (trial["outcome"], trial["validity"], trial["rule_errors"]) == ("passed", "valid", 0)
    assert (Path(trial["trial_dir"]) / "runtime.log").is_file()  # the kernel's own log: no fixture holds one
    assert load(Path(trial["trial_dir"]) / "kernel_exit.json") == {"exit_code": 0}
    job = load(Path(trial["trial_dir"]).parents[2] / "config.json")  # the faux job folder
    assert job["faux_trial"] == "kernel"
    version_hash = hashes.kernel_hash("version", v900)
    assert r["version_sha256"] == s["version"]["sha256"] == version_hash == hashes.hash_version(v900)
    assert r["kernel_sha256"] == s["kernel"]["sha256"] == hashes.kernel_hash("kernel", EVOLVER.parent)
    assert s["version"]["name"] == r["version"] == "v900-fixture"
    assert (s["cost_usd"], trial["cost_usd"]) == (0, 0)  # the faux cost, not the scripted models' (cli.md 6.1)
    assert s["models"] == {"manager": r["models"]["manager"], "member": r["models"]["member"],
                           "manager_thinking": r["thinking"]["manager"], "member_thinking": r["thinking"]["member"]}
    jsonschema.Draft202012Validator({"$defs": TRACE["$defs"], "$ref": "#/$defs/summary"}).validate(s)
    sessions = list(Path(trial["trial_dir"]).glob("sessions/*/*.jsonl"))
    assert sessions and set().union(*map(_session_models, sessions)) == set(r["models"].values())  # relabelled


def test_q_e6_2_a_rule_that_throws_under_its_set_value_gives_rule_invalid(faux, tmp_path):
    r = faux(version_with(tmp_path, THROWS), "--tasks", TASK_A)
    trial = r["attempts"][0]["trials"][0]
    assert (trial["outcome"], trial["validity"]) == ("invalid", "rule_invalid") and trial["rule_errors"] >= 1
    s = trial_summary(trial)
    assert s["validity"] == "rule_invalid" and s["rules"][CLOSE_RULE]["by_hook"]["task.close"]["errors"] >= 1
    assert r["summary"]["invalid"] == 1 and r["summary"]["pass_rate_per_attempt"] == [0.0]


def test_q_e6_2_a_rule_that_refuses_a_close_gives_a_by_hook_count_the_activation_gate_reads(faux, tmp_path):
    base = faux(version_with(tmp_path / "base"), "--tasks", TASK_A, out="base")
    refusing = faux(version_with(tmp_path / "refusing", REFUSES), "--tasks", TASK_A, out="refusing")
    before, after = (trial_summary(x["attempts"][0]["trials"][0]) for x in (base, refusing))
    assert gates.activation(before, REFUSAL) == 0 and not gates.signature(before, REFUSAL)
    assert gates.activation(after, REFUSAL) >= 1 and gates.signature(after, REFUSAL)
    assert refusing["attempts"][0]["trials"][0]["validity"] == "valid"
    assert refusing["version_sha256"] == hashes.kernel_hash("version", tmp_path / "refusing" / "versions" / "v900-fixture")


def test_q_e6_2_the_rewards_file_semantics_are_unchanged_on_the_scripted_trial(faux, tmp_path, monkeypatch):
    """The contract's example rewards file (every entry kind) gives the outcomes it gives on the fixture replay
    (test_e5_evaluate.py Q-E5-1): an activation override is written over the kernel's own count, `"rule_error"`
    is the fixture's rule error and `"infra_error_once"` is retried once."""
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(REWARDS))
    r = faux(version_with(tmp_path), "--attempts", "2", "--retry-infra", "1")
    got = [(a["attempt"], t["task"], t["outcome"], t["infra_retries"]) for a in r["attempts"] for t in a["trials"]]
    assert got == [(1, TASK_A, "passed", 0), (1, TASK_B, "invalid", 0), (2, TASK_A, "passed", 0),
                   (2, TASK_B, "passed", 1)]
    by = {(a["attempt"], t["task"]): t for a in r["attempts"] for t in a["trials"]}
    override = trial_summary(by[(2, TASK_A)])
    assert override["rules"]["task.verify"]["by_hook"]["task.close"]["refuse"] == 2  # the example's override
    assert (Path(by[(2, TASK_A)]["trial_dir"]) / "runtime.log").is_file()
    assert not (Path(by[(1, TASK_B)]["trial_dir"]) / "runtime.log").exists()  # "rule_error": the fixture's


def test_q_e6_2_rule_mode_and_mode_reach_the_kernel(faux, tmp_path):
    """--rule-mode <key>=describe_only and --mode single are passed to the scripted trial, which records them."""
    v900 = version_with(tmp_path)
    r = faux(v900, "--tasks", TASK_A, "--rule-mode", f"{CLOSE_RULE}=describe_only", out="describe")
    s = trial_summary(r["attempts"][0]["trials"][0])
    assert (r["rule_mode"], r["rule_modes"]) == ("per_rule", {CLOSE_RULE: "describe_only"})
    assert (s["rule_mode"], s["rule_modes"]) == ("per_rule", {CLOSE_RULE: "describe_only"})
    single = faux(v900, "--tasks", TASK_A, "--mode", "single", out="single")
    s = trial_summary(single["attempts"][0]["trials"][0])
    jsonschema.Draft202012Validator({"$defs": TRACE["$defs"], "$ref": "#/$defs/comparison_summary_validity"}).validate(s)
    assert s["mode"] == "single" and s["models"]["authority"] == single["models"]["manager"]
    assert single["attempts"][0]["trials"][0]["outcome"] == "passed"


def test_q_e6_2_without_the_override_auto_picks_the_kernel(monkeypatch):
    monkeypatch.delenv("DECORUM_FAUX_TRIAL", raising=False)
    assert collect.kernel_trial_unavailable() is None
    assert collect.faux_trial_source() == "kernel"
    monkeypatch.setenv("DECORUM_FAUX_TRIAL", "fixture")
    assert collect.faux_trial_source() == "fixture"

