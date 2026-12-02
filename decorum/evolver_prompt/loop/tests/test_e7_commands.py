"""WE7.1 without the real kernel: how `backend.ScriptCommands` runs stage 0's faux lead smoke (the prompt Evolver
runs no check.sh; docs/PRDs/evolver-prompt/PLAN.md 4.2) and phase 1's `new_version.sh` (02 section 6.1;
`contracts/cli.md` section 2), and that every real backend uses it while only `backend: fake` keeps the fakes. The
node binary and the scripts here are small stand-ins written by the test; the real kernel's faux lead smoke is
exercised in `test_e7_real_gate.py`."""

from __future__ import annotations

import json
from pathlib import Path

from e1_support import Env, config
from loop import evolve
from loop.backend import EvaluateShBackend, ScriptCommands
from loop.fake.backend import FakeBackend, FakeCommands


def _tree(root: Path, new_version_body: str = "exit 0\n") -> Path:
    """A tree with a `new_version.sh` shell stand-in (`$@` logged to `<root>/argv-new_version.sh`) and kernel
    packages."""
    evolver = root / "tree" / "decorum" / "evolver"
    evolver.mkdir(parents=True)
    (root / "tree" / "decorum" / "versions").mkdir()
    (root / "tree" / "decorum" / "kernel" / "node_modules").mkdir(parents=True)
    script = evolver / "new_version.sh"
    script.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$PWD" "$TMPDIR" "$DECORUM_NODE_MODULES" "$@" '
                      f'> "{root}/argv-new_version.sh"\n{new_version_body}')
    script.chmod(0o755)
    return root / "tree"


def _node(root: Path, summary: dict | None, exit_code: int = 0, body: str = "") -> str:
    """A stand-in node: logs its cwd, environment and arguments, then writes `summary` to `<--out>/summary.json`."""
    script = root / "fake-node"
    text = json.dumps(summary) if summary is not None else ""
    script.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$PWD" "$TMPDIR" "$DECORUM_NODE_MODULES" "$GIT_CONFIG_GLOBAL" "$PI_TELEMETRY" "$@" '
        f'> "{root}/argv-node"\n'
        'out=""; repo=""; while [ $# -gt 0 ]; do case "$1" in --out) out="$2";; --repo) repo="$2";; esac; shift; done\n'
        f'git -C "$repo" log --oneline > "{root}/repo-log" 2>&1\n'
        f'{body}mkdir -p "$out"\n'
        + (f"printf '%s' '{text}' > \"$out/summary.json\"\n" if summary is not None else "")
        + f"echo smoke-ran\nexit {exit_code}\n")
    script.chmod(0o755)
    return str(script)


VALID = {"mode": "lead", "valid": True, "validity": "valid", "infra_reason": None, "lead": {"spawns": 3}}


def test_smoke_command_environment_records_and_log(tmp_path):
    """The smoke runs `node <tree>/decorum/kernel/src/main.ts run --version-dir <child> ... --mode lead --faux smoke`
    in the tree, on a scratch git repository (one commit) with a private git configuration; a valid summary is exit
    0 with one `lead_smoke` record, also written to `check-result.json`; the scratch folder is removed."""
    tree = _tree(tmp_path)
    host_try = tmp_path / "run" / "host" / "c001" / "stage0" / "try-1"
    (host_try / "v001-r1").mkdir(parents=True)
    commands = ScriptCommands(tree, node=_node(tmp_path, VALID))
    result = commands.check(host_try / "v001-r1", host_try, {"TMPDIR": str(host_try / "tmp")})
    assert (result.exit_code, result.timed_out) == (0, False)
    assert [(r["step"], r["status"]) for r in result.records] == [("lead_smoke", "pass")]
    assert "3 spawns" in result.records[0]["message"]
    assert json.loads((host_try / "check-result.json").read_text()) == result.records
    cwd, tmpdir, packages, gitconfig, telemetry, *argv = (tmp_path / "argv-node").read_text().splitlines()
    assert argv[:4] == [str(tree.resolve() / "decorum" / "kernel" / "src" / "main.ts"), "run", "--version-dir",
                        str((host_try / "v001-r1").resolve())]
    assert argv[-4:] == ["--mode", "lead", "--faux", "smoke"] and "--instruction" in argv
    assert argv[argv.index("--out") + 1] == str(host_try / "trial")
    assert Path(cwd).resolve() == tree.resolve() and tmpdir == str(host_try / "tmp") and telemetry == "0"
    assert packages == str(tree.resolve() / "decorum" / "kernel" / "node_modules")
    assert gitconfig.startswith(str(host_try / "smoke-scratch"))
    assert len((tmp_path / "repo-log").read_text().splitlines()) == 1  # a scratch repository with one commit
    assert not (host_try / "smoke-scratch").exists() and (host_try / "trial" / "summary.json").is_file()
    assert "smoke-ran" in (host_try / "stdout.log").read_text()


def test_a_failed_or_invalid_smoke_is_exit_1_and_a_timeout_is_timed_out(tmp_path):
    """A kernel exit other than 0, or an invalid or missing summary, is exit 1 with one failed record; a smoke past
    `gate_timeout_sec` is timed out with no records."""
    tree = _tree(tmp_path)
    out = tmp_path / "out"
    (out / "v").mkdir(parents=True)
    crashed = ScriptCommands(tree, node=_node(tmp_path, VALID, exit_code=2)).check(out / "v", out, {})
    assert crashed.exit_code == 1 and crashed.records[0]["code"] == "kernel_exit"
    assert "the kernel exited 2" in crashed.records[0]["message"]
    invalid = {**VALID, "valid": False, "validity": "infra_invalid", "infra_reason": "kernel_crash"}
    bad = ScriptCommands(tree, node=_node(tmp_path, invalid)).check(out / "v", out, {})
    assert bad.exit_code == 1 and bad.records[0]["code"] == "invalid_trial" and "kernel_crash" in \
        bad.records[0]["message"]
    missing = ScriptCommands(tree, node=_node(tmp_path, None)).check(out / "v", out, {})
    assert missing.exit_code == 1 and "no readable summary.json" in missing.records[0]["message"]
    slow = ScriptCommands(tree, node=_node(tmp_path, VALID, body="exec sleep 30\n"), gate_timeout_sec=0.5,
                          term_grace_sec=1).check(out / "v", out, {})
    assert (slow.exit_code, slow.timed_out, slow.records) == (None, True, [])


def test_a_kernel_that_never_ran_a_trial_is_an_environment_failure(tmp_path):
    """A kernel that cannot load (node too old for .ts, missing packages: Node's own error in stdout.log) is the host's
    environment, not the child: exit 2 (the run stops) with one `environment` record. A kernel that loads and exits
    non-zero without a summary (it refused the child) is still exit 1."""
    tree = _tree(tmp_path)
    out = tmp_path / "out"
    (out / "v").mkdir(parents=True)
    old_node = 'echo "TypeError [ERR_UNKNOWN_FILE_EXTENSION]: Unknown file extension \\".ts\\"" >&2\n'
    env = ScriptCommands(tree, node=_node(tmp_path, None, exit_code=1, body=old_node + "exit 1\n")).check(out / "v",
                                                                                                  out, {})
    assert env.exit_code == 2 and env.records[0]["code"] == "environment"
    assert "node >= 22.18" in env.records[0]["message"]
    refused = ScriptCommands(tree, node=_node(tmp_path, None, exit_code=1)).check(out / "v", out, {})
    assert refused.exit_code == 1, "a kernel that loads and refuses the child rejects it"


def test_the_workspace_flag_changes_nothing_and_check_sh_is_never_run(tmp_path):
    """`workspace=True` (kept for the interface) runs the same smoke; phase 1's check.sh is not run at all."""
    tree = _tree(tmp_path)
    check_sh = tree / "decorum" / "evolver" / "check.sh"
    check_sh.write_text(f'#!/usr/bin/env bash\ntouch "{tmp_path}/check-ran"\nexit 0\n')
    check_sh.chmod(0o755)
    out = tmp_path / "out"
    (out / "v").mkdir(parents=True)
    result = ScriptCommands(tree, node=_node(tmp_path, VALID)).check(out / "v", out, {}, workspace=True)
    assert result.exit_code == 0 and not (tmp_path / "check-ran").exists()


def test_new_version_uses_the_script_of_the_tree_dest_belongs_to(tmp_path):
    main = _tree(tmp_path / "main", "exit 0\n")
    ws_repo = _tree(tmp_path / "ws", "echo made\nexit 2\n")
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
