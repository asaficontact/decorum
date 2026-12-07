"""Q-E8-1, the free parts (06 WE8.1): `evolve.py preflight --run <id>` before the noise run. The splits lock is
the Silo-Bench one (`silo/make_datasets.py --lock`), and signature 1 names the stand-in Silo-Bench engine's hash."""

from __future__ import annotations

import json

import pytest
import yaml

from conftest import EVOLVER
from e1_support import Env, config
from e7_support import SPLIT_SHA256, cli, git, preregistration, record, sig1, tag
from loop import order_gate, preflight
from loop.archive import read_json

PILOT = yaml.safe_load((EVOLVER / "loop" / "configs" / "pilot.yaml").read_text())
FILLED = {"model": "claude-x-1", "prices": {"claude-x-1": {"input": 1, "output": 2, "cache_read": 0.1,
                                                          "cache_write": 1}},
          "container_image": "decorum-proposer@sha256:" + "1" * 64, "api_host": "api.example.invalid"}


pytestmark = pytest.mark.usefixtures("stand_in_silo_bench")  # the order gate reads the engine's hash


def _checks(env) -> dict:
    return {c["check"]: c for c in preflight.preflight(env.run_dir, env.tree)}


def _splits_lock(tree) -> None:
    splits = tree / "decorum" / "evolver_silo" / "splits"
    entries = {}
    for split, name in (("evolve", "evolve-20"), ("validation", "validation-20"), ("test", "test-30")):
        data = read_json(splits / f"{name}.json")
        entries[split] = {"name": name, "hash": data["hash"], "tasks": len(data["tasks"])}
    (splits / "splits.lock.json").write_text(json.dumps({"split_sha256": SPLIT_SHA256, "sets_sha256": "5f" * 32,
                                                         "splits": entries}))
    (tree / ".gitignore").write_text("decorum/evolver_silo/splits/*\ndecorum/evolver_silo/runs/*\n")


def test_q_e8_1_a_fresh_run_lists_what_is_missing(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    assert env.evolve("init") == 0
    checks = _checks(env)
    assert checks["hash kernel equals kernel.lock and state.kernel_sha256"]["pass"] is True
    assert checks["state.json records the split hash, the kernel hash and guides_commit"]["pass"] is True
    assert checks["splits.lock.json exists"]["pass"] is False
    assert checks["config.yaml is one of loop/configs/*.yaml (proposer placeholders aside)"]["pass"] is False
    assert checks["proposer placeholders filled (model, prices, image, API host)"]["detail"] == \
        "empty: proposer.prices"
    assert checks["budget values of the full tier (06 WE8.1)"]["pass"] is True
    xp41 = [c["detail"] for c in preflight.preflight(env.run_dir, env.tree) if c["check"] == "05 XP-41 before noise"]
    assert any("part (a)" in d for d in xp41) and any("phase1-m6a" in d for d in xp41)
    assert any("preregistration.md" in d for d in xp41)
    assert checks["Q-E5-1 and Q-E5-4 at the lock commit"]["pass"] is None  # listed as manual
    assert cli(env, "preflight") == 1
    out = capsys.readouterr().out
    assert "[manual] Q-E5-1 and Q-E5-4 at the lock commit" in out and "check(s) failed" in out


def test_q_e8_1_everything_the_tree_can_show_passes(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    lock = env.tree / "decorum" / "evolver" / "kernel.lock"
    head = git(env.tree, "rev-parse", "HEAD").stdout.strip()
    lock.write_text(json.dumps({**json.loads(lock.read_text()), "commit": head}, indent=2) + "\n")
    _splits_lock(env.tree)
    git(env.tree, "add", "-A")
    git(env.tree, "commit", "-q", "-m", "splits ignored")
    assert env.evolve("init") == 0
    record(env.tree, "a")
    tag(env.tree)
    st = env.state()
    preregistration(env.tree, sig1=sig1(env.tree), extra_lines=(
        f"Frozen Silo-Bench split: {SPLIT_SHA256}", f"guides_commit: {st['guides_commit']}"))
    prereg = env.tree / order_gate.PREREGISTRATION
    prereg.write_text(_fill(prereg.read_text()).replace("Tier: **pilot**", "Tier: **full**"))
    failed = [c for c in preflight.preflight(env.run_dir, env.tree) if c["pass"] is False]
    # only what a fake test configuration cannot be: one of loop/configs/*.yaml, with prices for its model
    assert [c["check"] for c in failed] == ["config.yaml is one of loop/configs/*.yaml (proposer placeholders aside)",
                                            "proposer placeholders filled (model, prices, image, API host)"]


def test_q_e8_1_a_split_file_that_differs_from_the_lock_fails(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    _splits_lock(env.tree)
    assert env.evolve("init") == 0
    lock = env.tree / "decorum" / "evolver_silo" / "splits" / "splits.lock.json"
    data = json.loads(lock.read_text())
    data["splits"]["test"]["hash"] = "0" * 12
    lock.write_text(json.dumps(data))
    check = _checks(env)["splits: files match splits.lock.json, hashes and sizes; splits/ git-ignored"]
    assert check["pass"] is False and "test-30.json" in check["detail"]


def test_q_e8_1_a_lock_that_names_no_silo_bench_split_fails(tmp_path, monkeypatch):
    """The prompt arm's lock (a seed string, no split) is no lock of this arm; and preregistration.md must state the
    lock's split_sha256."""
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    _splits_lock(env.tree)
    assert env.evolve("init") == 0
    lock = env.tree / "decorum" / "evolver_silo" / "splits" / "splits.lock.json"
    data = json.loads(lock.read_text())
    lock.write_text(json.dumps({"seed_string": "decorum-e7-test-seed", "splits": data["splits"]}))
    check = _checks(env)["splits: files match splits.lock.json, hashes and sizes; splits/ git-ignored"]
    assert check["pass"] is False and check["detail"] == (
        "the lock's split_sha256 is not 64 lowercase hex: it names no frozen Silo-Bench split; "
        "the lock's sets_sha256 is not 64 lowercase hex: it names no frozen Silo-Bench split")
    lock.write_text(json.dumps(data))
    assert _checks(env)["splits: files match splits.lock.json, hashes and sizes; splits/ git-ignored"]["detail"] == \
        f"Silo-Bench split {SPLIT_SHA256}"
    preregistration(env.tree, extra_lines=(f"guides_commit: {env.state()['guides_commit']}",))
    check = _checks(env)["preregistration.md holds the Silo-Bench split (split_sha256) and guides_commit"]
    assert (check["pass"], check["detail"]) == (False, "the lock's split_sha256")


def test_q_e8_1_the_pilot_configuration_and_its_placeholders(tmp_path):
    assert preflight.placeholders(PILOT) == ["proposer.container_image"]  # O-6 set the model, its prices, the host
    filled = json.loads(json.dumps(PILOT))
    filled["proposer"].update(FILLED)
    assert preflight.placeholders(filled) == []
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    checks = {c["check"]: c for c in preflight._config(run_dir, filled)}
    assert checks["config.yaml is one of loop/configs/*.yaml (proposer placeholders aside)"]["detail"] == "pilot.yaml"
    assert checks["budget values of the pilot tier (06 WE8.1)"]["pass"] is True
    filled["budget"]["run_usd"] = 700
    checks = {c["check"]: c for c in preflight._config(run_dir, filled)}
    assert checks["budget values of the pilot tier (06 WE8.1)"]["detail"] == "budget.run_usd is 700, not 600"


def test_q_e8_1_the_mde_placeholder_fails(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    assert env.evolve("init") == 0
    doc = env.tree / preflight.PROTOCOL_DOCS / "05-evaluation-protocol.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text('Replace "<MDE from E2>" before signature 2.\n')  # a quoted mention is no placeholder
    assert _checks(env)['no protocol document holds "<MDE from E2>"']["pass"] is True
    doc.write_text("The minimum detectable effect is <MDE from E2> points.\n")
    check = _checks(env)['no protocol document holds "<MDE from E2>"']
    assert check["pass"] is False and check["detail"] == "05-evaluation-protocol.md"


def test_q_e8_1_the_real_protocol_documents_hold_no_placeholder(repo_root):
    assert preflight._documents(repo_root, {"guides_commit": None})[0]["pass"] is True


def _items(tree, cfg, **kw) -> dict:
    return {c["check"]: c for c in preflight.preregistration_items(tree, cfg, **kw)}


def _fill(text: str) -> str:
    return (text.replace("- Analysis-code commit (`loop/finalists.py`): ______________",
                         "- Analysis-code commit (`loop/finalists.py`): 1234abcd5678")
            .replace("`meta.json`): ______________ (required", "`meta.json`): container (required")
            .replace("Null false accept per scenario: ______ / ______ / ______.",
                     "Null false accept per scenario: 2.2% / 5.9% / 0.3%.")
            .replace("Signed (owner): ________________________  Date: ____________",
                     "Signed (owner): Ada Owner  Date: 2026-11-21"))


def test_q_e8_1_the_preregistration_items(tmp_path):
    """The analysis-code commit, the XP-13 remedy, the XP-19 branch, the unscored rule, isolation_level, the E2
    figures and the SIM-5 decision, the tier and the signed pilot deviation: unfilled in the template, filled
    after; the owner's own signatures are listed as manual."""
    from e7_support import TEMPLATE, preregistration

    tree = tmp_path / "tree"
    pilot = {"run": {"tier": "pilot"}}
    report = tmp_path / "acceptance.json"
    report.write_text(json.dumps({"sim5": {"threshold": 0.15, "exceeded": []}}))
    preregistration(tree)
    items = _items(tree, pilot, sim_report=report)
    failed = sorted(k for k, c in items.items() if c["pass"] is False)
    assert failed == sorted(["preregistration.md: the analysis-code commit (finalists.py) is filled",
                             "preregistration.md records the isolation_level shown by the setup check",
                             "preregistration.md records the E2 null false accept of the three scenarios",
                             "the pilot deviation (05 XP-43) is signed and dated"])
    assert items["preregistration.md states the XP-13 remedy"]["pass"] is True
    assert items["preregistration.md states the XP-19 branch"]["pass"] is True
    assert items["preregistration.md states the one rule for unscored trials (XP-26)"]["pass"] is True
    assert items["preregistration.md records the owner's choice of tier, the run's own"]["pass"] is True
    assert items["the owner's decision if null false accept exceeded 15% (SIM-5)"]["pass"] is True
    assert items["the signatures and the deviation are the owner's own"]["pass"] is None
    path = tree / order_gate.PREREGISTRATION
    path.write_text(_fill(TEMPLATE.read_text()))
    items = _items(tree, pilot, sim_report=report)
    assert [k for k, c in items.items() if c["pass"] is False] == []
    assert items["the pilot deviation (05 XP-43) is signed and dated"]["detail"] == "Ada Owner, 2026-11-21"
    # the full tier is not what the file records; a scenario above 15% needs the owner's decision
    assert _items(tree, {"run": {"tier": "full"}}, sim_report=report)[
        "preregistration.md records the owner's choice of tier, the run's own"]["pass"] is False
    report.write_text(json.dumps({"sim5": {"threshold": 0.15, "exceeded": ["B"]}}))
    assert _items(tree, pilot, sim_report=report)[
        "the owner's decision if null false accept exceeded 15% (SIM-5)"]["pass"] is False
    assert _items(tree, pilot, sim_report=tmp_path / "none.json")[
        "the owner's decision if null false accept exceeded 15% (SIM-5)"]["pass"] is None


def test_q_e8_1_the_e2_report_has_no_scenario_above_15_percent():
    report = json.loads(preflight.SIM_REPORT.read_text())
    assert report["sim5"]["exceeded"] == [] and max(report["sim5"]["null_false_accept"].values()) < 0.15
