"""Q-E7-5, Q-E7-8 and the free half of Q-E7-2 at phase 1's real lock (`needs_m6a`; EA-13, EA-39; 05 XP-41): the
same checks as `test_e7_relock.py` and `test_e7_order_gate.py`, here in a copy of this repository
(`e7_support.real_tree`) with its real kernel, `kernel.lock`, `evaluate.sh` and tag `phase1-m6a`, on the fake
backend. Free: no model, no key, no Docker (the copy holds no launcher)."""

from __future__ import annotations

import json
import subprocess
import tempfile
from datetime import date, datetime, timezone

import pytest

from e1_support import Env, config
from e5_support import FIXTURE_2, clean_env, evaluate_sh
from e7_support import cli, git, preregistration, real_tree, record, setup3, setup_config, sig1, sig2
from loop import evolve, hashes, order_gate, setup_check
from loop.archive import read_json

pytestmark = pytest.mark.needs_m6a


def _lock(tree) -> dict:
    return json.loads((tree / "decorum" / "evolver" / "kernel.lock").read_text())


def test_the_loops_hashes_equal_the_real_kernel_lock(tmp_path):
    """The loop's `hash kernel` and `hash tree` (EA-13, `init`, `_check_kernel`) give exactly what phase 1's
    `lock_kernel.sh` recorded, and the kernel CLI agrees; the tag is an ancestor of HEAD."""
    tree = real_tree(tmp_path)
    lock = _lock(tree)
    assert hashes.hash_kernel(tree / "decorum") == lock["kernel_sha256"]
    assert hashes.kernel_hash("kernel", tree / "decorum") == lock["kernel_sha256"]
    assert sorted(lock["paths"]) == sorted(["decorum/kernel", "decorum/prompts", "decorum/evolver/contracts",
                                            "decorum/evolver/check.sh", "decorum/evolver/new_version.sh",
                                            "decorum/evolver/lock_kernel.sh", "decorum/evolver/generate.sh"])
    for path, sha in lock["paths"].items():
        assert hashes.hash_tree(tree / path) == sha, path
    assert order_gate.tag_problems(tree) == []
    assert git(tree, "merge-base", "--is-ancestor", lock["commit"], "HEAD").returncode == 0


# ------------------------------------------------------------------------------------------------- Q-E7-5
def test_q_e7_5_a_relock_is_refused_at_the_real_lock(tmp_path, monkeypatch, capsys):
    """Q-E7-5: a changed `kernel.lock` makes `run` exit 2 before any paid state; so does a changed kernel byte under
    the real lock; `evaluate.sh --backend local --dry-run` refuses both before any launch; with no `kernel.lock`,
    `init` exits 2 and leaves nothing."""
    real_tree(tmp_path)
    env = Env(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("init") == evolve.OK
    assert env.state()["kernel_sha256"] == _lock(env.tree)["kernel_sha256"]
    assert env.evolve("noise") == evolve.OK
    before = (env.spend(), env.state())
    lock_path = env.tree / "decorum" / "evolver" / "kernel.lock"
    original = lock_path.read_text()
    version = env.tree / "decorum" / "versions" / "v000-base"

    def dry_run() -> subprocess.CompletedProcess:
        return evaluate_sh(env.tree / "decorum" / "evolver_prompt" / "evaluate.sh", version, FIXTURE_2, "--backend", "local",
                           "--dry-run", "--out", tmp_path / "out", env=clean_env())

    lock_path.write_text(json.dumps({**json.loads(original), "kernel_sha256": "f" * 64}, indent=2) + "\n")
    capsys.readouterr()
    assert env.evolve("run") == evolve.ENV
    assert "a relock voids the run (EA-13)" in capsys.readouterr().err
    p = dry_run()
    assert p.returncode == 2 and "refused: hash kernel of this tree is" in p.stderr and "launch:" not in p.stdout
    lock_path.write_text(original)

    main_ts = env.tree / "decorum" / "kernel" / "src" / "main.ts"
    source = main_ts.read_bytes()
    main_ts.write_bytes(source + b"\n// a changed kernel\n")
    assert env.evolve("run") == evolve.ENV and "EA-13" in capsys.readouterr().err
    p = dry_run()
    assert p.returncode == 2 and "refused: hash kernel of this tree is" in p.stderr and "launch:" not in p.stdout
    main_ts.write_bytes(source)
    assert (env.spend(), env.state()) == before and not (env.run_dir / "candidates" / "c001").exists()
    assert not (tmp_path / "out").exists()

    lock_path.unlink()
    other = Env(tmp_path, monkeypatch, config(tmp_path), run="r2")
    assert other.evolve("init") == evolve.ENV
    assert "kernel.lock is missing" in capsys.readouterr().err and not other.run_dir.exists()


# ---------------------------------------------------------------------------------------- Q-E7-2, Q-E7-8
def test_q_e7_2_and_q_e7_8_at_the_real_lock_and_tag(tmp_path, monkeypatch, capsys):
    """Q-E7-2: `setup-check --part a` of a setup run in the copy passes and is recorded at the real lock's kernel hash.
    Q-E7-8 with the real tag and lock (the pilot's test plan, which names no comparison rulebook): `noise` starts
    with part (a), the tag and signature 1, and names whichever is missing (the real tag deleted in the copy); a
    round needs (b1), (b2) and signature 2."""
    real_tree(tmp_path)
    setup = Env(tmp_path, monkeypatch, setup_config(tmp_path), run="setup")
    setup3(setup.tree)
    tree = setup.tree
    assert cli(setup, "init", "--config", str(setup.config_path)) == evolve.OK
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # part (a)'s temporary folder, removed after
    assert cli(setup, "setup-check", "--part", "a") == evolve.OK, capsys.readouterr().out
    entry = read_json(setup.run_dir / order_gate.SETUP_RECORD)["parts"]["a"]
    assert entry["passed"] is True and entry["kernel_sha256"] == _lock(tree)["kernel_sha256"]
    assert entry["harness_commit"] == git(tree, "rev-parse", "HEAD").stdout.strip()
    assert order_gate.part_problems(tree, "a") == []

    monkeypatch.setenv(order_gate.FORCE_ENV, "1")
    pilot_test = {"attempts": 2, "arms": ["winner", "base"], "optional_arms": []}
    env = Env(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}, test=pilot_test))
    assert cli(env, "init", "--config", str(env.config_path)) == evolve.OK
    assert order_gate.tag_problems(tree) == []  # the real tag, not one made by the test
    preregistration(tree)  # the template, unsigned
    capsys.readouterr()
    assert cli(env, "noise") == evolve.ENV
    err = capsys.readouterr().err
    assert "signature-1" in err and "phase1-m6a" not in err and "part (a)" not in err
    # part (a) really ran today (its record carries the UTC date); a signature follows it. The later of the UTC and
    # the local date, as order_gate takes "today": between UTC and local midnight the two differ
    today = max(datetime.now(timezone.utc).date(), date.today()).isoformat()
    preregistration(tree, sig1=sig1(tree, date=today))
    git(tree, "tag", "-d", order_gate.TAG)
    assert cli(env, "noise") == evolve.ENV and "the tag phase1-m6a does not exist" in capsys.readouterr().err
    git(tree, "tag", order_gate.TAG, _lock(tree)["commit"])  # back at the lock commit, an ancestor of HEAD
    assert cli(env, "noise") == evolve.OK

    assert cli(env, "run") == evolve.ENV
    err = capsys.readouterr().err
    assert "part (b1) is not recorded" in err and "part (b2) is not recorded" in err
    assert "signature-2: signed_by is empty" in err and "comparison rulebook" not in err
    record(tree, "b1")
    record(tree, "b2")
    assert cli(env, "run") == evolve.ENV and "signature-2: signed_by is empty" in capsys.readouterr().err
    assert not (env.run_dir / "candidates" / "c001").exists()
    preregistration(tree, sig1=sig1(tree, date=today), sig2=sig2(tree, date=today, setup_check_passed=today))
    assert cli(env, "run") == evolve.OK
    assert env.state()["round"] == 1


def test_the_full_test_plan_needs_c_hand_which_the_real_tree_lacks_yet(tmp_path):
    """The full protocol's test plan names `c-hand`; the real tree holds `c-star` and `c-open` but no `c-hand` yet,
    so the order gate of a full-protocol round names it (05 XP-42)."""
    tree = real_tree(tmp_path)
    full = {"backend": "local", "test": {"arms": ["winner", "base", "winner-describe", "c-hand"],
                                         "optional_arms": [], "comparison_version": "c-hand"}}
    assert setup_check.comparison_rulebooks(tree)  # c-star, c-open
    preregistration(tree)
    found = order_gate.comparison_problems(tree, full)
    assert any("decorum/versions/c-hand is missing" in f for f in found)
