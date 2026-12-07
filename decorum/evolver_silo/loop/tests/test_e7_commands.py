"""WE7.1 without Silo-Bench: how `backend.ScriptCommands` runs stage 0's check of a Silo version through the bridge
(`python -m src.decorum_bridge check <version> --out <dir> [--no-smoke]` in the Silo-Bench checkout: the validators
of `rulebook.py` and `wiring.json`, then one free scripted team run; the Silo-Bench Evolver runs no check.sh,
docs/PRDs/evolver-silo/PLAN.md section 4) and this arm's `new_version.sh` (02 section 6.1; `contracts/cli.md`
section 2), and that every real backend uses it while only `backend: fake` keeps the fakes. The checkout and the
scripts here are stand-ins: the fixtures' stand-in bridge (`fixtures/silo-bench-stand-in/decorum_bridge.py`, whose
answers markers in the version decide), started through a logging front written by the test. The real bridge's
check is exercised in `test_silo_launch.py` and `test_e7_real_gate.py`."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from conftest import EVOLVER, STAND_IN_BRIDGE, make_stand_in_silo_bench
from e1_support import Env, config
from loop import evolve, gates, paths
from loop.backend import EvaluateShBackend, ScriptCommands
from loop.fake.backend import FakeBackend, FakeCommands

BASE = EVOLVER / "versions" / "v000-silo-base"


def _tree(root: Path, new_version_body: str = "exit 0\n") -> Path:
    """A tree with this arm's `new_version.sh` as a shell stand-in (`$@` logged to `<root>/argv-new_version.sh`)."""
    own = root / "tree" / paths.OWN_REL
    own.mkdir(parents=True)
    (root / "tree" / "decorum" / "versions").mkdir()
    script = own / "new_version.sh"
    script.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$PWD" "$TMPDIR" "$@" '
                      f'> "{root}/argv-new_version.sh"\n{new_version_body}')
    script.chmod(0o755)
    return root / "tree"


def _checkout(root: Path, monkeypatch) -> Path:
    """A stand-in Silo-Bench checkout (`conftest.make_stand_in_silo_bench`) whose `src/decorum_bridge.py` logs its
    working folder, `TMPDIR`, `PYTHONDONTWRITEBYTECODE` and arguments to `<root>/argv-bridge.json`, then answers as
    the fixtures' stand-in bridge; in force through `SILO_BENCH_DIR` and `SILO_PYTHON` (this Python)."""
    checkout = make_stand_in_silo_bench(root / "silo-bench")
    (checkout / paths.BRIDGE).write_text(
        "import json, os, runpy, sys\n"
        f"with open({str(root / 'argv-bridge.json')!r}, 'w') as f:\n"
        "    json.dump({'cwd': os.getcwd(), 'tmpdir': os.environ.get('TMPDIR'),\n"
        "               'nobytecode': os.environ.get('PYTHONDONTWRITEBYTECODE'), 'argv': sys.argv[1:]}, f)\n"
        f"sys.argv[0] = {str(STAND_IN_BRIDGE)!r}\n"
        f"runpy.run_path({str(STAND_IN_BRIDGE)!r}, run_name='__main__')\n")
    monkeypatch.setenv("SILO_BENCH_DIR", str(checkout))
    monkeypatch.setenv("SILO_PYTHON", sys.executable)
    return checkout


def _version(folder: Path, marker: str | None = None, wiring: str | None = None) -> Path:
    """A copy of the base version; `marker` is a stand-in marker line added to `rulebook.py`, `wiring` replaces
    `wiring.json`."""
    shutil.copytree(BASE, folder)
    if marker:
        (folder / "rulebook.py").write_text((folder / "rulebook.py").read_text() + f"# STAND-IN: {marker}\n")
    if wiring is not None:
        (folder / "wiring.json").write_text(wiring)
    return folder


def _steps(result) -> list[tuple[str, str]]:
    return [(r["step"], r["status"]) for r in result.records]


def test_the_check_command_environment_records_and_log(tmp_path, monkeypatch):
    """The check runs `<SILO_PYTHON> -m src.decorum_bridge check <child> --out <dir>` (absolute paths) in the
    Silo-Bench checkout, with the caller's environment (`TMPDIR`) and no bytecode written there; a version that
    passes is exit 0 with one record per step (`rulebook`, `wiring`, `smoke`), read from `check-result.json`; the
    bridge's output is `stdout.log`. `smoke=False` (`stage0.smoke: false`) passes `--no-smoke`: the smoke is
    skipped."""
    checkout = _checkout(tmp_path, monkeypatch)
    host_try = tmp_path / "run" / "host" / "c001" / "stage0" / "try-1"
    child = _version(host_try / "v001-r1")
    commands = ScriptCommands(_tree(tmp_path))
    result = commands.check(child, host_try, {"TMPDIR": str(host_try / "tmp")})
    assert (result.exit_code, result.timed_out) == (0, False)
    assert _steps(result) == [("rulebook", "pass"), ("wiring", "pass"), ("smoke", "pass")]
    assert "5 of 5 agents finalized" in result.records[-1]["message"]
    assert json.loads((host_try / "check-result.json").read_text()) == result.records
    log = json.loads((tmp_path / "argv-bridge.json").read_text())
    assert log["argv"] == ["check", str(child.resolve()), "--out", str(host_try.resolve())]
    assert Path(log["cwd"]).resolve() == checkout.resolve()
    assert log["tmpdir"] == str(host_try / "tmp") and log["nobytecode"] == "1"
    assert commands.check_command(child, host_try) == [sys.executable, "-m", "src.decorum_bridge", *log["argv"]]
    assert "smoke: pass" in (host_try / "stdout.log").read_text()
    assert not list(checkout.rglob("__pycache__"))
    quick = ScriptCommands(_tree(tmp_path / "q"), smoke=False).check(child, tmp_path / "quick", {})
    assert json.loads((tmp_path / "argv-bridge.json").read_text())["argv"][-1] == "--no-smoke"
    assert quick.exit_code == 0 and _steps(quick)[-1] == ("smoke", "skip")


def test_a_failed_step_is_exit_1_and_a_timeout_is_timed_out(tmp_path, monkeypatch):
    """A version the validators refuse (its rulebook or its wiring), or whose scripted team run hits a rule error,
    is exit 1 with the failed record, which G0.6 maps to its code; a check past `gate_timeout_sec` is timed out with
    no records (`smoke_timeout`)."""
    _checkout(tmp_path, monkeypatch)
    commands = ScriptCommands(_tree(tmp_path))
    cases = (("v-rulebook", dict(marker="INVALID RULEBOOK"), "rulebook", "rulebook_invalid"),
             ("v-wiring", dict(wiring="[]\n"), "wiring", "wiring_invalid"),
             ("v-smoke", dict(marker="RAISING RULE"), "smoke", "smoke_failed"))
    for name, change, step, code in cases:
        result = commands.check(_version(tmp_path / name, **change), tmp_path / f"out-{name}", {})
        assert result.exit_code == 1 and not result.timed_out, name
        assert [r["step"] for r in result.records if r["status"] == "fail"] == [step], name
        findings = gates.smoke_findings(gates.GateRun(result.exit_code, result.timed_out, result.records))
        assert [f.code for f in findings] == [code], name
    slow = ScriptCommands(_tree(tmp_path / "s"), gate_timeout_sec=0.5, term_grace_sec=1).check(
        _version(tmp_path / "v-hang", marker="HANG"), tmp_path / "out-hang", {})
    assert (slow.exit_code, slow.timed_out, slow.records) == (None, True, [])
    assert [f.code for f in gates.smoke_findings(gates.GateRun(None, True, []))] == ["smoke_timeout"]


def test_a_check_that_never_judged_the_version_is_an_environment_failure(tmp_path, monkeypatch):
    """A bridge that ends without records it could judge by (an exit other than 0 or 1, or exit 1 with no
    `check-result.json`), no Silo-Bench checkout, or a Python that cannot be started: the host's environment, not the
    child. Exit 2 (the run stops) with one `environment` record, also written to `check-result.json`."""
    _checkout(tmp_path, monkeypatch)
    commands = ScriptCommands(_tree(tmp_path))
    for n in (3, 1):
        out = tmp_path / f"out-exit-{n}"
        result = commands.check(_version(tmp_path / f"v-exit-{n}", marker=f"EXIT {n}"), out, {})
        assert result.exit_code == 2 and [r["code"] for r in result.records] == ["environment"], n
        assert "check SILO_BENCH_DIR and SILO_PYTHON" in result.records[0]["message"]
        assert json.loads((out / "check-result.json").read_text()) == result.records
        assert "handled as exit 2" in (out / "stdout.log").read_text()
    child = _version(tmp_path / "v-good")
    monkeypatch.setenv("SILO_PYTHON", str(tmp_path / "no-such-python"))
    broken = commands.check(child, tmp_path / "out-python", {})
    assert broken.exit_code == 2 and "the bridge cannot be started" in broken.records[0]["message"]
    monkeypatch.setenv("SILO_BENCH_DIR", str(tmp_path / "no-checkout"))
    missing = commands.check(child, tmp_path / "out-missing", {})
    assert missing.exit_code == 2 and missing.records[0]["code"] == "environment"
    assert "no Silo-Bench checkout with src/decorum_bridge.py" in missing.records[0]["message"]


def test_the_workspace_flag_changes_nothing_and_check_sh_is_never_run(tmp_path, monkeypatch):
    """`workspace=True` (kept for the interface) runs the same check; phase 1's check.sh is not run at all."""
    _checkout(tmp_path, monkeypatch)
    tree = _tree(tmp_path)
    check_sh = tree / "decorum" / "evolver" / "check.sh"
    check_sh.parent.mkdir(parents=True)
    check_sh.write_text(f'#!/usr/bin/env bash\ntouch "{tmp_path}/check-ran"\nexit 0\n')
    check_sh.chmod(0o755)
    child = _version(tmp_path / "v")
    plain = ScriptCommands(tree).check(child, tmp_path / "out-plain", {})
    result = ScriptCommands(tree).check(child, tmp_path / "out-ws", {}, workspace=True)
    assert result.exit_code == 0 and result.records == plain.records and not (tmp_path / "check-ran").exists()
    assert json.loads((tmp_path / "argv-bridge.json").read_text())["argv"][0] == "check"


def test_new_version_uses_the_script_of_the_tree_dest_belongs_to(tmp_path):
    """`new_version(parent, name, dest, cwd)` runs the `new_version.sh` of this arm in the tree that `dest`
    (`<tree>/decorum/versions`, a workspace's) belongs to, never the main tree's; its output goes to the log."""
    main = _tree(tmp_path / "main", "exit 0\n")
    ws_repo = _tree(tmp_path / "ws", "echo made\nexit 2\n")
    commands = ScriptCommands(main, log_dir=tmp_path / "logs")
    dest = ws_repo / "decorum" / "versions"
    assert commands.new_version("v000-silo-base", "v001-r1", dest, ws_repo) == 2
    assert not (tmp_path / "main" / "argv-new_version.sh").exists()
    cwd, *_, a, b, c, d = (tmp_path / "ws" / "argv-new_version.sh").read_text().splitlines()
    assert [a, b, c, d] == ["v000-silo-base", "v001-r1", "--dest", str(dest.resolve())]
    assert Path(cwd).resolve() == ws_repo.resolve()
    assert "made" in (tmp_path / "logs" / "new_version.log").read_text()


def test_real_backends_use_the_real_scripts_and_only_fake_keeps_the_fakes(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, config(tmp_path, stage0={"gate_timeout_sec": 900}))
    assert env.evolve("init") == evolve.OK
    archive = evolve._existing_archive(str(env.run_dir))
    ctx = evolve._make_context(env.run_dir, archive)
    assert isinstance(ctx.backend, FakeBackend) and isinstance(ctx.backend.commands, FakeCommands)
    for label in ("faux", "local"):
        for smoke in (True, False):
            cfg = {**archive.config(), "backend": label, "stage0": {"smoke": smoke, "gate_timeout_sec": 900}}
            monkeypatch.setattr(archive, "config", lambda cfg=cfg: cfg)
            ctx = evolve._make_context(env.run_dir, archive)
            assert isinstance(ctx.backend, EvaluateShBackend) and ctx.backend.label == label
            commands = ctx.backend.commands
            assert isinstance(commands, ScriptCommands)
            assert commands.tree == env.tree.resolve() and commands.gate_timeout_sec == 900
            assert commands.log_dir == env.run_dir / "host" and commands.smoke is smoke
