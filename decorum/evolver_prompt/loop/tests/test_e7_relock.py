"""Q-E7-5 (EA-13, EA-39), the free parts: a relock is refused. In a copy of the repository (a temporary tree):
`run` after a changed `kernel.lock` exits 2 before any paid state; `evaluate.sh --backend local` in dry mode
refuses a lock that differs from the kernel; with no `kernel.lock`, `init` exits 2 and leaves nothing."""

from __future__ import annotations

import json

from e1_support import Env, config, ready
from e5_support import FIXTURE_2, copy_version, evaluate_sh, stub_calls, stub_env, stub_tree, write_lock
from loop import evolve


def _paid_files(env: Env) -> list[str]:
    return sorted(str(p.relative_to(env.run_dir)) for p in env.run_dir.glob("host/*/eval/*"))


def test_q_e7_5_run_after_a_relock_exits_2_before_any_paid_state(tmp_path, monkeypatch, capsys):
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    before = (env.spend(), env.state(), _paid_files(env))
    lock = env.tree / "decorum" / "evolver" / "kernel.lock"
    data = json.loads(lock.read_text())
    lock.write_text(json.dumps({**data, "kernel_sha256": "f" * 64, "commit": "f" * 40}, indent=2) + "\n")
    capsys.readouterr()
    assert env.evolve("run") == evolve.ENV
    assert "a relock voids the run (EA-13)" in capsys.readouterr().err
    assert (env.spend(), env.state(), _paid_files(env)) == before
    assert not (env.run_dir / "candidates" / "c001").exists()
    assert env.evolve("noise") == evolve.ENV  # the noise run is refused the same way


def test_q_e7_5_a_changed_kernel_under_the_same_lock_is_refused_too(tmp_path, monkeypatch, capsys):
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    spend = env.spend()
    (env.tree / "decorum" / "kernel" / "src" / "main.ts").write_text("// a changed kernel\n")
    assert env.evolve("run") == evolve.ENV
    assert "EA-13" in capsys.readouterr().err and env.spend() == spend


def test_q_e7_5_evaluate_sh_local_dry_run_refuses_a_changed_lock(tmp_path):
    tree = stub_tree(tmp_path)
    write_lock(tree, kernel_sha256="0" * 64)
    p = evaluate_sh(tree / "decorum" / "evolver_prompt" / "evaluate.sh", copy_version(tmp_path), FIXTURE_2,
                    "--backend", "local", "--dry-run", env=stub_env(tmp_path))
    assert p.returncode == 2 and "refused" in p.stderr
    assert not stub_calls(tmp_path)


def test_q_e7_5_init_without_kernel_lock_exits_2_and_leaves_nothing(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch, config(tmp_path))
    (env.tree / "decorum" / "evolver" / "kernel.lock").unlink()
    assert env.evolve("init") == evolve.ENV
    assert "kernel.lock is missing" in capsys.readouterr().err
    assert not env.run_dir.exists()
