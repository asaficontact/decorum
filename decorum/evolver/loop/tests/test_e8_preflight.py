"""Q-E8-1, the free parts (06 WE8.1): `evolve.py preflight --run <id>` before the noise run."""

from __future__ import annotations

import json

import yaml

from conftest import EVOLVER
from e1_support import Env, config
from e7_support import cli, git, preregistration, record, sig1, tag
from loop import preflight
from loop.archive import read_json

PILOT = yaml.safe_load((EVOLVER / "loop" / "configs" / "pilot.yaml").read_text())
FILLED = {"model": "claude-x-1", "prices": {"claude-x-1": {"input": 1, "output": 2, "cache_read": 0.1,
                                                          "cache_write": 1}},
          "container_image": "decorum-proposer@sha256:" + "1" * 64, "api_host": "api.example.invalid"}


def _checks(env) -> dict:
    return {c["check"]: c for c in preflight.preflight(env.run_dir, env.tree)}


def _splits_lock(tree) -> None:
    splits = tree / "decorum" / "evolver" / "splits"
    entries = {}
    for split, name in (("evolve", "evolve-20"), ("validation", "validation-20"), ("test", "test-30")):
        data = read_json(splits / f"{name}.json")
        entries[split] = {"name": name, "hash": data["hash"], "tasks": len(data["tasks"])}
    (splits / "splits.lock.json").write_text(json.dumps({"seed_string": "decorum-e7-test-seed", "splits": entries}))
    (tree / ".gitignore").write_text("decorum/evolver/splits/*\ndecorum/evolver/runs/*\n")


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
        "Fixed split seed string: decorum-e7-test-seed", f"guides_commit: {st['guides_commit']}"))
    failed = [c for c in preflight.preflight(env.run_dir, env.tree) if c["pass"] is False]
    # only what a fake test configuration cannot be: one of loop/configs/*.yaml, with prices for its model
    assert [c["check"] for c in failed] == ["config.yaml is one of loop/configs/*.yaml (proposer placeholders aside)",
                                            "proposer placeholders filled (model, prices, image, API host)"]


def test_q_e8_1_a_split_file_that_differs_from_the_lock_fails(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    _splits_lock(env.tree)
    assert env.evolve("init") == 0
    lock = env.tree / "decorum" / "evolver" / "splits" / "splits.lock.json"
    data = json.loads(lock.read_text())
    data["splits"]["test"]["hash"] = "0" * 12
    lock.write_text(json.dumps(data))
    check = _checks(env)["splits: files match splits.lock.json, hashes and sizes; splits/ git-ignored"]
    assert check["pass"] is False and "test-30.json" in check["detail"]


def test_q_e8_1_the_pilot_configuration_and_its_placeholders(tmp_path):
    assert preflight.placeholders(PILOT) == ["proposer.model", "proposer.container_image", "proposer.api_host",
                                             "proposer.prices"]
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
