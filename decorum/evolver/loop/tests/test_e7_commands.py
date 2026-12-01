"""WE7.1 without the real scripts: how `backend.ScriptCommands` runs `check.sh` and `new_version.sh` (02 sections 6.1,
6.2; `contracts/cli.md` sections 2, 3) and that every real backend uses it while only `backend: fake` keeps the fakes.
The scripts here are small stand-ins written by the test; the real ones are exercised in `test_e7_real_gate.py`."""

from __future__ import annotations

import json
from pathlib import Path

from e1_support import Env, config
from loop import evolve
from loop.backend import EvaluateShBackend, ScriptCommands
from loop.fake.backend import FakeBackend, FakeCommands

RECORD = {"step": "manifest", "status": "pass", "code": None, "message": None, "file": None, "line": None,
          "key": None, "seconds": 0}


def _tree(root: Path, check_body: str, new_version_body: str = "exit 0\n") -> Path:
    """A tree whose `check.sh` and `new_version.sh` are shell stand-ins (`$@` logged to `<root>/argv-<name>`)."""
    evolver = root / "tree" / "decorum" / "evolver"
    evolver.mkdir(parents=True)
    (root / "tree" / "decorum" / "versions").mkdir()
    (root / "tree" / "decorum" / "kernel" / "node_modules").mkdir(parents=True)
    for name, body in (("check.sh", check_body), ("new_version.sh", new_version_body)):
        script = evolver / name
        script.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$PWD" "$TMPDIR" "$DECORUM_NODE_MODULES" "$@" '
                          f'> "{root}/argv-{name}"\n{body}')
        script.chmod(0o755)
    return root / "tree"


def _write_result(records: list[dict]) -> str:
    return (f"out=''; while [ $# -gt 0 ]; do [ \"$1\" = --out ] && out=\"$2\"; shift; done\n"
            f"printf '%s' '{json.dumps(records)}' > \"$out/check-result.json\"\n")


def test_host_check_command_environment_records_and_log(tmp_path):
    tree = _tree(tmp_path, _write_result([RECORD, {**RECORD, "step": "type_check", "status": "fail",
                                                   "code": "type_error"}]) + "echo FAIL type_check\nexit 1\n")
    host_try = tmp_path / "run" / "host" / "c001" / "stage0" / "try-1"
    (host_try / "v001-r1").mkdir(parents=True)
    result = ScriptCommands(tree).check(host_try / "v001-r1", host_try, {"TMPDIR": str(host_try / "tmp")})
    assert (result.exit_code, result.timed_out) == (1, False)
    assert [r["step"] for r in result.records] == ["manifest", "type_check"]
    cwd, tmpdir, packages, *argv = (tmp_path / "argv-check.sh").read_text().splitlines()
    assert argv == [str(host_try / "v001-r1"), "--out", str(host_try)]  # no --real-smoke, no --workspace
    assert Path(cwd).resolve() == tree.resolve() and tmpdir == str(host_try / "tmp")
    assert packages == str(tree.resolve() / "decorum" / "kernel" / "node_modules")
    assert "FAIL type_check" in (host_try / "stdout.log").read_text()


def test_workspace_check_runs_the_exported_copys_script_from_the_workspace_root(tmp_path):
    main = _tree(tmp_path / "main", _write_result([RECORD]))
    ws_repo = _tree(tmp_path / "ws", _write_result([RECORD]))  # <ws>/tree stands for <ws>/repo
    child = ws_repo / "decorum" / "versions" / "v001-r1"
    child.mkdir()
    out = tmp_path / "ws" / "out" / "check"
    result = ScriptCommands(main).check(child, out, {"TMPDIR": str(tmp_path / "ws" / "tmp")}, workspace=True)
    assert result.exit_code == 0 and result.records == [RECORD]
    assert not (tmp_path / "main" / "argv-check.sh").exists()  # the workspace's own check.sh ran
    cwd, _, packages, *argv = (tmp_path / "ws" / "argv-check.sh").read_text().splitlines()
    assert argv == [str(child.resolve()), "--out", str(out.resolve()), "--workspace"]
    assert Path(cwd).resolve() == (tmp_path / "ws").resolve()
    assert packages == str(main.resolve() / "decorum" / "kernel" / "node_modules")  # the workspace has none


def test_a_pass_without_a_readable_check_result_is_exit_2_and_a_timeout_is_timed_out(tmp_path):
    tree = _tree(tmp_path, "exit 0\n")
    out = tmp_path / "out"
    (out / "v").mkdir(parents=True)
    result = ScriptCommands(tree).check(out / "v", out, {})
    assert (result.exit_code, result.records) == (2, [])  # cli.md 3.2 broken: run once more, then the run stops
    assert "without a readable check-result.json" in (out / "stdout.log").read_text()
    (tree / "decorum" / "evolver" / "check.sh").write_text("#!/usr/bin/env bash\nexec sleep 30\n")
    slow = ScriptCommands(tree, gate_timeout_sec=0.5, term_grace_sec=1).check(out / "v", out, {})
    assert (slow.exit_code, slow.timed_out, slow.records) == (None, True, [])


def test_new_version_uses_the_script_of_the_tree_dest_belongs_to(tmp_path):
    main = _tree(tmp_path / "main", "exit 0\n", "exit 0\n")
    ws_repo = _tree(tmp_path / "ws", "exit 0\n", "echo made\nexit 2\n")
    commands = ScriptCommands(main, log_dir=tmp_path / "logs")
    dest = ws_repo / "decorum" / "versions"
    assert commands.new_version("v000-base", "v001-r1", dest, ws_repo) == 2
    assert not (tmp_path / "main" / "argv-new_version.sh").exists()
    cwd, *_, a, b, c, d = (tmp_path / "ws" / "argv-new_version.sh").read_text().splitlines()
    assert [a, b, c, d] == ["v000-base", "v001-r1", "--dest", str(dest.resolve())]
    assert Path(cwd).resolve() == ws_repo.resolve()
    assert "made" in (tmp_path / "logs" / "new_version.log").read_text()


def test_real_backends_use_the_real_scripts_and_only_fake_keeps_the_fakes(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path, stage0={"gate_timeout_sec": 900}))
    assert env.evolve("init") == evolve.OK
    archive = evolve._existing_archive(str(env.run_dir))
    ctx = evolve._make_context(env.run_dir, archive)
    assert isinstance(ctx.backend, FakeBackend) and isinstance(ctx.backend.commands, FakeCommands)
    for label in ("faux", "local"):
        cfg = {**archive.config(), "backend": label}
        monkeypatch.setattr(archive, "config", lambda cfg=cfg: cfg)
        ctx = evolve._make_context(env.run_dir, archive)
        assert isinstance(ctx.backend, EvaluateShBackend) and ctx.backend.label == label
        commands = ctx.backend.commands
        assert isinstance(commands, ScriptCommands)
        assert commands.tree == env.tree.resolve() and commands.gate_timeout_sec == 900
        assert commands.log_dir == env.run_dir / "host"
