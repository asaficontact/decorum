"""Q-E7-2 (setup check part (a), 05 section 5, EA-9) and the free parts of Q-E7-3 and Q-E7-6: the command structure,
the preconditions and refusals of parts (b1) and (b2), and their paid boundary, on the fake backend and the fake
proposer. Part (b1)'s dry run adds one rule to `v001-example` made from the base `v000-silo-base`; on a real backend
the paid parts need the Silo-Bench checkout. Part (c), the comparison rulebooks' canaries, is refused by the
Silo-Bench Evolver (it has none)."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest
import yaml

from e1_support import Env, config
from e7_support import cli, dry_run_text, record, setup_env, tag
from loop import evolve, order_gate, paths, setup_check
from loop.archive import read_json


def _record(env: Env) -> dict:
    return read_json(env.run_dir / order_gate.SETUP_RECORD)


def _ready(env: Env) -> None:
    """Every precondition of the paid parts that a tree can hold (on the fake backend no Silo-Bench checkout is
    needed: its stage 0 check and its trials are the fakes)."""
    tag(env.tree)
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
    ("b1", ["the tag phase1-m6a does not exist", "decorum/evolver_silo/new_version.sh is missing",
            "setup-check part (a) is not recorded", "the dry-run task text"]),
    ("b2", ["the tag phase1-m6a", "new_version.sh", "part (a) is not recorded", "part (b1) is not recorded"]),
    ("c", ["part (c) is refused by the Silo-Bench Evolver", "comparison rulebooks"]),
])
def test_paid_parts_refuse_without_their_preconditions(tmp_path, monkeypatch, capsys, part, needs):
    """Exit 2 before anything, naming every missing precondition; nothing recorded, nothing spent. The checkout
    here lacks this arm's `new_version.sh` (it stays committed, so a workspace would still export it)."""
    env = setup_env(tmp_path, monkeypatch)
    paths.new_version_sh(env.tree).unlink()
    spend = env.spend()
    assert cli(env, "setup-check", "--part", part) == evolve.ENV
    err = capsys.readouterr().err
    for need in needs:
        assert need in err, (need, err)
    assert "check.sh" not in err  # stage 0 runs the bridge's check of a Silo version, never phase 1's check.sh
    assert "Silo-Bench checkout" not in err  # the fake backend's stage 0 check and trials need none
    assert env.spend() == spend and not (env.run_dir / order_gate.SETUP_RECORD).exists()


def test_a_real_backend_needs_the_silo_bench_checkout(tmp_path, monkeypatch, stand_in_silo_bench):
    """On every backend but `fake`, stage 0's check of the dry run's child and every team run are made in the
    Silo-Bench checkout (`paths.silo_bench_dir`): without one, (b1) and (b2) name it among their preconditions."""
    env = setup_env(tmp_path, monkeypatch)
    _ready(env)
    record(env.tree, "b1", backend="local")
    cfg = {**yaml.safe_load(env.config_path.read_text()), "backend": "local"}
    assert setup_check.preconditions(env.tree, cfg, "b1") == []  # the stand-in checkout is there
    assert setup_check.preconditions(env.tree, cfg, "b2") == []
    monkeypatch.setenv("SILO_BENCH_DIR", str(tmp_path / "no-checkout"))
    for part in ("b1", "b2"):
        (problem,) = setup_check.preconditions(env.tree, cfg, part)
        assert problem.startswith("the Silo-Bench checkout: no Silo-Bench checkout with src/decorum_bridge.py")
    assert setup_check.preconditions(env.tree, {**cfg, "backend": "fake"}, "b1") == []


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


@pytest.mark.parametrize("part", ["b1", "b2"])
def test_paid_parts_stop_at_the_paid_boundary(tmp_path, monkeypatch, capsys, part):
    """With every precondition met, `--max-cost-usd 0` exits 3 before any session or call: nothing spent, no file
    of the part written, nothing recorded."""
    env = setup_env(tmp_path, monkeypatch)
    _ready(env)
    record(env.tree, "b1")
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
    """(b1) end to end on the fakes: the dry-run task rendered as TASK.md, `v001-example` from the base
    `v000-silo-base`, the fake session (good patch: one rule added to rulebook.py), the host's stage 0 check of the
    child, one trial on one task of setup-3; files under host/dry-run/, costs in the setup run's ledger as `dry-run`
    entries, no candidate created; a second (b1) refuses to repeat it."""
    env = setup_env(tmp_path, monkeypatch)
    _ready(env)
    assert cli(env, "setup-check", "--part", "b1") in (evolve.OK, setup_check.FAILED)
    entry = _record(env)["parts"]["b1"]
    checks = {c["check"]: c for c in entry["checks"]}
    dry = env.run_dir / "host" / "dry-run"
    task = (dry / "TASK.md").read_text()
    assert "{" not in task.split("## Your workspace")[0] and "v001-example" in task and "45 minutes" in task
    assert checks["new_version.sh made v001-example from v000-silo-base"]["pass"]
    assert checks["the session ran inside its timeout"]["pass"]
    assert checks[setup_check.SMOKE_CHECK]["pass"]
    assert checks["no change outside the child folder and out/"]["pass"]
    assert any(c.startswith("one trial of v001-example") and checks[c]["pass"] for c in checks)
    assert (dry / "v001-example" / "manifest.json").is_file() and (dry / "eval" / "trial-1" / "results.json").is_file()
    assert "def hear_before_finalize(" in (dry / "v001-example" / "rulebook.py").read_text()  # the session's rule
    assert (dry / "v001-example" / "wiring.json").read_bytes() == \
        (paths.versions(env.tree) / "v000-silo-base" / "wiring.json").read_bytes()
    ids = [e["id"] for e in env.spend()["entries"]]
    assert ids == ["dry-run:proposer:1", "dry-run:canary:1"]
    assert sorted(p.name for p in (env.run_dir / "candidates").iterdir()) == ["c000"]
    assert env.state()["flagged"] == ["c000"]
    # the fake session writes no dry-run report, so the record says (b1) failed on that check alone
    assert [c["check"] for c in entry["checks"] if not c["pass"]] == [setup_check.REPORT_CHECK]
    assert cli(env, "setup-check", "--part", "b1") == evolve.ENV
    assert "holds an earlier dry run" in capsys.readouterr().err
    assert [e["id"] for e in env.spend()["entries"]] == ids


def test_dry_run_task_text_is_the_part_after_the_rule(repo_root):
    text = setup_check.dry_run_task(repo_root)
    assert text.startswith("# Dry run: add one rule to a Silo-Bench team")
    assert "{child_version}" in text and "The text after the rule below" not in text
    cfg = {"proposer": {"timeout_sec": 2700}}
    rendered = setup_check.render_dry_run_task(repo_root, cfg)
    assert "{" not in rendered and "45 minutes" in rendered and "repo/decorum/versions/v001-example/" in rendered
    assert "a fresh copy of `v000-silo-base`" in rendered and "repo/decorum/evolver_silo/guides/README.md" in rendered


def test_without_part_runs_a_then_stops_at_the_first_failure(tmp_path, monkeypatch, capsys):
    env = setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_check, "part_a", lambda work, say=print: [setup_check._check("x", True)])
    assert cli(env, "setup-check") == evolve.ENV  # (a) passes, (b1) has no tag
    assert _record(env)["parts"]["a"]["passed"] is True and "b1" not in _record(env)["parts"]
    assert "part (b1) cannot start" in capsys.readouterr().err
    assert json.loads((env.run_dir / order_gate.SETUP_RECORD).read_text())["history"][0]["part"] == "a"


def _proc(env: Env, *args: str, scen: dict | None = None):
    """`setup-check` as a subprocess (so a fault point can kill it), through the test command line."""
    import os
    import subprocess
    import sys

    from e1_support import SCENARIO_ENV, SWEPRO_DIR, write_yaml

    path = env.scenario_path if scen is None else write_yaml(env.root / "scenarios" / "once.yaml", scen)
    here = Path(__file__).resolve().parent
    code = (f"import sys; sys.path[:0] = [{str(here)!r}, {str(here.parents[1])!r}]; "
            "from e7_support import main; sys.exit(main(sys.argv[1:]))")
    return subprocess.run([sys.executable, "-c", code, args[0], "--run", str(env.run_dir), *args[1:]],
                          capture_output=True, text=True, cwd=env.root,
                          env={**os.environ, SCENARIO_ENV: str(path), "SWEPRO_DIR": SWEPRO_DIR,
                               "PYTHONDONTWRITEBYTECODE": "1"})


def test_b2_on_the_fakes_noise_one_round_kill_during_the_canary(tmp_path, monkeypatch):
    """(b2) end to end on the fakes: the 2-pass noise run on setup-3 (its always_tasks health check cannot hold on 3
    tasks: that hold alone is released with a logged reason), one round with no fresh pass, the host killed during
    the canary call and the same command resuming it with --resume; every (b2) check the host reads passes."""
    env = setup_env(tmp_path, monkeypatch)
    _ready(env)
    record(env.tree, "b1")
    scen = yaml.safe_load(env.scenario_path.read_text())
    killed = _proc(env, "setup-check", "--part", "b2", scen={**scen, "kill_host_at": "trial:host/c001/eval/canary-1:1"})
    assert killed.returncode == -9, killed.stderr
    done = _proc(env, "setup-check", "--part", "b2")
    assert done.returncode == evolve.OK, done.stdout + done.stderr
    entry = _record(env)["parts"]["b2"]
    assert entry["passed"] is True, [c for c in entry["checks"] if not c["pass"]]
    assert env.decision("c001")["outcome"] == "flagged" and env.meta("c001")["fresh"]["state"] == "none"
    released = env.state()["holds_released"]
    assert [h["reason"] for h in released] == ["noise_health"] and "always_tasks" in released[0]["release_reason"]
    assert env.state()["hold"] is None and env.spend()["total_usd"] <= 60


def test_c_is_refused_by_the_silo_bench_evolver(tmp_path, monkeypatch, capsys):
    """(c) canaries comparison rulebooks, which the Silo-Bench Evolver does not have: refused with exit 2, nothing
    recorded, nothing spent, even with every other precondition met and a c-hand folder present."""
    env = setup_env(tmp_path, monkeypatch)
    _ready(env)
    shutil.copytree(paths.versions(env.tree) / "v000-silo-base", env.tree / "decorum" / "versions" / "c-hand")
    spend = env.spend()
    assert cli(env, "setup-check", "--part", "c") == evolve.ENV
    assert "part (c) is refused by the Silo-Bench Evolver" in capsys.readouterr().err
    assert env.spend() == spend and "c" not in _record(env)["parts"]  # `_ready` recorded (a) only
    assert setup_check.preconditions(env.tree, {}, "c") == [setup_check.PART_C_REFUSED]

