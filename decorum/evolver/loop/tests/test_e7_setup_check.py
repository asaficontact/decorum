"""Q-E7-2 (setup check part (a), 05 section 5, EA-9) and the free parts of Q-E7-3, Q-E7-6 and Q-E8-5: the command
structure, the preconditions and refusals of parts (b1), (b2) and (c), and their paid boundary, on the fake backend
and the fake proposer."""

from __future__ import annotations

import json
import shutil
import tempfile

import pytest

from e1_support import Env, config
from e7_support import cli, dry_run_text, gate_scripts, record, setup_env, tag
from loop import evolve, order_gate, setup_check
from loop.archive import read_json


def _record(env: Env) -> dict:
    return read_json(env.run_dir / order_gate.SETUP_RECORD)


def _ready(env: Env) -> None:
    """Every precondition of the paid parts that a tree can hold."""
    tag(env.tree)
    gate_scripts(env.tree)
    dry_run_text(env.tree)
    record(env.tree, "a")


def test_q_e7_2_part_a_passes_and_is_recorded(tmp_path, monkeypatch, capsys):
    """Q-E7-2: `setup-check --part a`: six_rounds twice (AC-E1), a stage 2 rejection, the layout check, and a kill
    and resume in each state of every_state (AC-E3), all on the fakes in a temporary tree; recorded as passed."""
    env = setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # the temporary folder of part (a), removed after
    spend = env.spend()
    assert cli(env, "setup-check", "--part", "a") == evolve.OK, capsys.readouterr().out
    out = capsys.readouterr().out
    entry = _record(env)["parts"]["a"]
    assert entry["passed"] is True and entry["backend"] == "fake"
    names = [c["check"] for c in entry["checks"]]
    assert all(c["pass"] for c in entry["checks"]), [c for c in entry["checks"] if not c["pass"]]
    assert sum(n.startswith("kill at ") for n in names) == len(evolve.STATES) == 11
    assert any("rejected at each of stages 0 to 3" in n for n in names)
    assert any("byte-identical" in n for n in names) and any("layout" in n for n in names)
    assert "setup-check part (a): passed" in out
    assert env.spend() == spend  # part (a) spends nothing in the setup run
    assert order_gate.part_problems(env.tree, "a") == []
    assert not list(tmp_path.glob("decorum-setup-check-a-*"))


def test_part_a_needs_the_setup_run(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    assert cli(env, "init", "--config", str(env.config_path)) == 0
    assert cli(env, "setup-check", "--part", "a") == evolve.ENV
    assert "runs/setup with run.kind: setup" in capsys.readouterr().err
    missing = Env(tmp_path, monkeypatch, run="setup")
    assert cli(missing, "setup-check", "--part", "a") == evolve.ENV
    assert "not an initialised run" in capsys.readouterr().err


def test_part_a_records_a_failure(tmp_path, monkeypatch, capsys):
    env = setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_check, "part_a", lambda work, say=print: [setup_check._check("x", False, "broken")])
    assert cli(env, "setup-check", "--part", "a") == setup_check.FAILED
    assert _record(env)["parts"]["a"]["passed"] is False
    assert "part (a): FAILED" in capsys.readouterr().out
    assert order_gate.part_problems(env.tree, "a")[0].startswith("setup-check part (a) is recorded as failed")


@pytest.mark.parametrize("part, needs", [
    ("b1", ["the tag phase1-m6a does not exist", "decorum/evolver/check.sh is missing",
            "decorum/evolver/new_version.sh is missing", "setup-check part (a) is not recorded",
            "the dry-run task text"]),
    ("b2", ["the tag phase1-m6a", "check.sh", "part (a) is not recorded", "part (b1) is not recorded"]),
    ("c", ["the tag phase1-m6a", "check.sh", "no comparison rulebook under decorum/versions/"]),
])
def test_paid_parts_refuse_without_their_preconditions(tmp_path, monkeypatch, capsys, part, needs):
    """Exit 2 before anything, naming every missing precondition; nothing recorded, nothing spent."""
    env = setup_env(tmp_path, monkeypatch)
    spend = env.spend()
    assert cli(env, "setup-check", "--part", part) == evolve.ENV
    err = capsys.readouterr().err
    for need in needs:
        assert need in err, (need, err)
    assert env.spend() == spend and not (env.run_dir / order_gate.SETUP_RECORD).exists()


def test_b2_needs_the_setup_configuration(tmp_path, monkeypatch, capsys):
    env = setup_env(tmp_path, monkeypatch, budget={"run_usd": 70})
    _ready(env)
    record(env.tree, "b1")
    assert cli(env, "setup-check", "--part", "b2") == evolve.ENV
    assert "the setup run's budget differ from loop/configs/setup.yaml" in capsys.readouterr().err


def test_paid_parts_need_the_proposer_placeholders_filled(tmp_path, monkeypatch, capsys):
    cfg = {"backend": "fake", "proposer": {"kind": "claude_code", "model": "<model id>", "prices": {},
                                           "container_image": "<image>", "api_host": "<model API host>"}}
    assert setup_check._placeholders(cfg) == ["proposer.model", "proposer.container_image", "proposer.api_host",
                                              "proposer.prices (no entry for proposer.model)"]
    cfg["proposer"].update(model="m-1", prices={"m-1": {}}, container_image="img@sha256:1", api_host="api.example")
    assert setup_check._placeholders(cfg) == []


@pytest.mark.parametrize("part", ["b1", "b2", "c"])
def test_paid_parts_stop_at_the_paid_boundary(tmp_path, monkeypatch, capsys, part):
    """With every precondition met, `--max-cost-usd 0` exits 3 before any session or call: nothing spent, no file
    of the part written, nothing recorded."""
    env = setup_env(tmp_path, monkeypatch)
    _ready(env)
    record(env.tree, "b1")
    if part == "c":
        shutil.copytree(env.tree / "decorum" / "versions" / "v000-base", env.tree / "decorum" / "versions" / "c-hand")
    spend, state = env.spend(), env.state()
    assert cli(env, "setup-check", "--part", part, "--max-cost-usd", "0") == evolve.CAP
    assert "nothing was started" in capsys.readouterr().err
    assert env.spend() == spend and env.state() == state
    assert not (env.run_dir / "host" / "dry-run").exists() and not (env.run_dir / "host" / "c000" / "eval").exists()
    assert not (env.run_dir / "host" / "comparison").exists()
    assert set(_record(env)["parts"]) == {"a", "b1"}  # the two written by the test itself


def test_the_money_left_is_a_boundary_too(tmp_path, monkeypatch, capsys):
    """(b1) plans one session and one trial at the fallbacks ($11.50); a setup run with less money left exits 3."""
    env = setup_env(tmp_path, monkeypatch, budget={"run_usd": 10})
    monkeypatch.setattr(setup_check, "preconditions", lambda tree, cfg, part: [])
    assert cli(env, "setup-check", "--part", "b1") == evolve.CAP
    assert "plans $11.50" in capsys.readouterr().err


def test_b1_on_the_fakes_runs_the_dry_run_and_records_it(tmp_path, monkeypatch, capsys):
    """(b1) end to end on the fakes: the dry-run task rendered as TASK.md, `v001-example` from `v000-base`, the
    fake session (good patch), the host's gate, one trial on one task of setup-3; files under host/dry-run/, costs
    in the setup run's ledger as `dry-run` entries, no candidate created; a second (b1) refuses to repeat it."""
    env = setup_env(tmp_path, monkeypatch)
    _ready(env)
    assert cli(env, "setup-check", "--part", "b1") in (evolve.OK, setup_check.FAILED)
    entry = _record(env)["parts"]["b1"]
    checks = {c["check"]: c for c in entry["checks"]}
    dry = env.run_dir / "host" / "dry-run"
    task = (dry / "TASK.md").read_text()
    assert "{" not in task.split("## Your workspace")[0] and "v001-example" in task and "45 minutes" in task
    assert checks["new_version.sh made v001-example from v000-base"]["pass"]
    assert checks["the session ran inside its timeout"]["pass"]
    assert checks["the host's full check.sh exits 0 after at most one repair turn"]["pass"]
    assert checks["no change outside the child folder and out/"]["pass"]
    assert any(c.startswith("one trial of v001-example") and checks[c]["pass"] for c in checks)
    assert (dry / "v001-example" / "manifest.json").is_file() and (dry / "eval" / "trial-1" / "results.json").is_file()
    ids = [e["id"] for e in env.spend()["entries"]]
    assert ids == ["dry-run:proposer:1", "dry-run:canary:1"]
    assert sorted(p.name for p in (env.run_dir / "candidates").iterdir()) == ["c000"]
    assert env.state()["flagged"] == ["c000"]
    # the fake session writes no dry-run report, so the record says (b1) failed on that check alone
    assert [c["check"] for c in entry["checks"] if not c["pass"]] == [
        "out/dry-run-report.md written (filed with phase 1, WE7.5)"]
    assert cli(env, "setup-check", "--part", "b1") == evolve.ENV
    assert "holds an earlier dry run" in capsys.readouterr().err
    assert [e["id"] for e in env.spend()["entries"]] == ids


def test_dry_run_task_text_is_the_part_after_the_rule(repo_root):
    text = setup_check.dry_run_task(repo_root)
    assert text.startswith("# Dry run: add one rule to a forum of coding agents")
    assert "{child_version}" in text and "Notes for folding it in" not in text
    cfg = {"proposer": {"timeout_sec": 2700}}
    rendered = setup_check.render_dry_run_task(repo_root, cfg)
    assert "{" not in rendered and "45 minutes" in rendered and "repo/decorum/versions/v001-example/" in rendered


def test_without_part_runs_a_then_stops_at_the_first_failure(tmp_path, monkeypatch, capsys):
    env = setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_check, "part_a", lambda work, say=print: [setup_check._check("x", True)])
    assert cli(env, "setup-check") == evolve.ENV  # (a) passes, (b1) has no tag
    assert _record(env)["parts"]["a"]["passed"] is True and "b1" not in _record(env)["parts"]
    assert "part (b1) cannot start" in capsys.readouterr().err
    assert json.loads((env.run_dir / order_gate.SETUP_RECORD).read_text())["history"][0]["part"] == "a"
