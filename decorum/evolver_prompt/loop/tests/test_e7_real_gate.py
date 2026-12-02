"""Q-E7-1 and Q-E7-7 (`needs_m6a`; 06 WE4.8, WE7.1; 02 sections 6.1, 6.2, EA-54; `contracts/cli.md` sections 2, 3):
stage 0 on phase 1's real `check.sh` and `new_version.sh`, in real exported workspaces made from a copy of this
repository at its locked kernel (`e7_support.clone_repo`), through the loop's own `ScriptCommands` and G0.6 mapping.
Free: no model, no key, no Docker. A passing `check.sh` run takes about 15 s, a failing one 3 to 5 s.

Phase 1's warning (2026-12-01): several built-in rule tests in `v000-base/rules/*.test.ts` read the version's own
`rulebook.yaml` and assert the base values, so a single value change to `forum.task.close`, `general.task.close`,
`forum.thread.read`, `general.thread.read`, `general.thread.create` or `work.thread.tools` fails gate step 7 unless
the candidate also edits that test. The fake patches set only keys that `v000-base` does not have
(`test_no_fake_patch_changes_a_built_in_value`); `test_q_e7_1_...` records what stage 0 shows for such a change."""

from __future__ import annotations

import json
import os
import shutil
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from conftest import EVOLVER
from e7_support import clone_repo, git, head
from loop import gates, hashes, workspace
from loop.backend import CheckResult, ScriptCommands
from loop.fake import proposer as fake_proposer

pytestmark = pytest.mark.needs_m6a

CONTEXT = {"treatment": ["instance_fixture__alpha-1"], "repos": {"instance_fixture__alpha-1": "org/alpha"}}
BUILT_IN_VALUES = ("forum.task.close", "general.task.close", "forum.thread.read", "general.thread.read",
                   "general.thread.create", "work.thread.tools")  # phase 1's list (see the module docstring)


# ------------------------------------------------------------------------------------------------ helpers
def tree_state(root: Path, skip: tuple[Path, ...] = ()) -> dict[str, tuple]:
    """Every folder and file under `root` (not following links) with its kind, size, mode and modification time,
    except under `skip`."""
    found = {}
    skip_s = tuple(str(p) for p in skip)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not os.path.join(dirpath, d).startswith(skip_s)]
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            if p.startswith(skip_s):
                continue
            st = os.lstat(p)
            found[os.path.relpath(p, root)] = (stat.S_IFMT(st.st_mode), st.st_size, stat.S_IMODE(st.st_mode),
                                               st.st_mtime_ns)
    return found


def build(main: Path, root: Path, cid: str, child: str, edit) -> workspace.Workspace:
    """A real workspace (EA-47) of `main` with `child` made from `v000-base` by the exported `new_version.sh`
    (`ScriptCommands.new_version`), then `edit(ws)` acting on it as a session would."""
    commands = ScriptCommands(main, log_dir=root / "logs")
    lock = json.loads((main / "decorum" / "evolver" / "kernel.lock").read_text())
    src = workspace.Sources(main_checkout=main, lock_commit=lock["commit"], guides_commit=head(main),
                            root=root / "work", run_id="e7")

    def new_version(parent: str, name: str, dest: Path, cwd: Path) -> None:
        if commands.new_version(parent, name, dest, cwd) != 0:
            raise workspace.WorkspaceError(f"new_version.sh {parent} {name} failed")

    base = main / "decorum" / "versions" / "v000-base"
    ws = workspace.create(src, cid, parent_name="v000-base", parent_dir=base, base_dir=base, child_name=child,
                          history=root / "no-history.md", finished=[], task_text="Q-E7\n", link_evidence=False,
                          new_version=new_version)
    edit(ws)
    return ws


def workspace_gate(main: Path, ws: workspace.Workspace) -> CheckResult:
    """The proposer's own gate run (02 section 6.2): `check.sh --workspace` of the exported copy, `--out out/check`,
    `TMPDIR` the workspace's `tmp/`."""
    return ScriptCommands(main).check(ws.child_dir, ws.out / "check", {"TMPDIR": str(ws.tmp)}, workspace=True)


def host_gate(main: Path, run_dir: Path, ws: workspace.Workspace) -> tuple[CheckResult, Path]:
    """The host's G0.6 run as `evolve._st_stage0` makes it: the snapshot of the child copied to
    `host/<cNNN>/stage0/try-1/<child>/`, the parent (`v000-base`) beside it, the main checkout's full `check.sh` on
    that copy."""
    host_try = run_dir / "host" / ws.cid / "stage0" / "try-1"
    shutil.rmtree(host_try, ignore_errors=True)
    host_try.mkdir(parents=True)
    workspace.snapshot(ws, host_try / ws.child)
    shutil.copytree(main / "decorum" / "versions" / ws.parent, host_try / ws.parent)  # the archive's copy is writable
    (host_try / "tmp").mkdir()
    commands = ScriptCommands(main, log_dir=run_dir / "host")
    return commands.check(host_try / ws.child, host_try, {"TMPDIR": str(host_try / "tmp")}), host_try


def _edit(path: Path, change) -> None:
    path.write_text(change(path.read_text()))


def example(ws: workspace.Workspace) -> None:
    """The worked example: rule `task.verify`, its test, turned on (the fake patch `good`)."""
    fake_proposer.apply_patch("good", ws.child_dir, ws.out, CONTEXT)


def type_error(ws: workspace.Workspace) -> None:
    example(ws)
    _edit(ws.child_dir / "rules" / "task.verify.ts",
          lambda t: t.replace("export default rule;", 'const broken: number = "text";\nexport default rule;'))


def default_not_a_no_op(ws: workspace.Workspace) -> None:
    """`task.verify` whose default refuses (R-3); its test no longer asserts a no-op default, so step 7 passes and
    step 8 (`default_check`) is the one that fails."""
    example(ws)
    _edit(ws.child_dir / "rules" / "task.verify.ts", lambda t: t.replace('default: "off"', 'default: "test_run"'))
    test = ws.child_dir / "rules" / "task.verify.test.ts"
    text = test.read_text()
    start = text.index('test("off: the default allows every close')
    end = text.index('test("test_run: refused', start)
    test.write_text(text[:start] + text[end:])


def built_in_value(ws: workspace.Workspace) -> None:
    """A single value change of a built-in key, `forum.task.close: evidence`, without editing its test."""
    rulebook = ws.child_dir / "rulebook.yaml"
    _edit(rulebook, lambda t: t.replace("  task.close: self ", "  task.close: evidence ", 1))
    manifest = json.loads((ws.child_dir / "manifest.json").read_text())
    manifest["changes"] = [{"component": "rulebook", "key": "task.close", "what": "Set forum.task.close: evidence.",
                            "why": "Members closed tasks without saying what they verified."}]
    (ws.child_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def failed(result: CheckResult) -> list[dict]:
    return [r for r in result.records if r["status"] == "fail"]


@pytest.fixture
def main(tmp_path) -> Path:
    return clone_repo(tmp_path / "main")


# ------------------------------------------------------------------------------------------------- Q-E7-1
def test_no_fake_patch_changes_a_built_in_value():
    """The fake patches (and the `many_keys` knob) set only rulebook keys that `v000-base` does not hold, in the forum
    or in a thread type, so none of them trips the built-in rule tests that assert base values (phase 1's warning)."""
    base = yaml.safe_load((EVOLVER.parent / "versions" / "v000-base" / "rulebook.yaml").read_text())
    built_in = set(base["forum"]) | {k for spec in base["thread_types"].values() for k in spec}
    assert {v.split(".", 1)[1] for v in BUILT_IN_VALUES} <= built_in
    for patch in sorted(fake_proposer.PATCHES.iterdir()):
        spec = yaml.safe_load((patch / "patch.yaml").read_text()) or {}
        for key in spec.get("rulebook") or {}:
            assert key not in built_in, (patch.name, key)
    assert not {"task.scope", "task.reopen", "task.extra"} & built_in  # the many_keys knob


def test_q_e7_1_stage0_on_the_real_gate(main, tmp_path):
    """Q-E7-1: two workspaces open at once run phase 1's `check.sh --workspace` side by side without disturbing each
    other; then the host's full gate on its own copies: the `task.verify` example passes; a type error, a default
    that is not a no-op and a single value change of a built-in key give `gate_failed` with the gate's step, code,
    file, line and key copied into the findings; `--out` wrote only under `host/`, nothing was written in the version
    folder, and the main checkout is unchanged."""
    work = tmp_path / "w"
    run_dir = main / "decorum" / "evolver_prompt" / "runs" / "e7"  # git-ignored, as a real run folder
    cases = {"c001": ("v001-r1", example), "c002": ("v002-r1", type_error),
             "c003": ("v003-r1", default_not_a_no_op), "c004": ("v004-r1", built_in_value)}
    spaces = {cid: build(main, work, cid, child, edit) for cid, (child, edit) in cases.items()}
    try:
        # the proposer's own runs, in two workspaces at the same time (02 section 9.2)
        pair = (spaces["c001"], spaces["c002"])
        digests = {ws.cid: workspace.evidence_digest(ws) for ws in pair}
        before = {ws.cid: tree_state(ws.path, (ws.out, ws.tmp)) for ws in pair}
        with ThreadPoolExecutor(max_workers=2) as pool:
            ok, bad = pool.map(lambda ws: workspace_gate(main, ws), pair)
        assert ok.exit_code == 0 and not ok.timed_out, failed(ok)
        assert bad.exit_code == 1 and [r["step"] for r in failed(bad)] == ["type_check"]
        for ws in pair:
            assert tree_state(ws.path, (ws.out, ws.tmp)) == before[ws.cid], ws.cid
            assert workspace.diff_guard(ws, digests[ws.cid]) == []
            assert (ws.out / "check" / "check-result.json").is_file() and (ws.out / "check" / "stdout.log").is_file()

        # the host's full gate (G0.6) on its own copies
        (run_dir / "host").mkdir(parents=True)
        main_before = tree_state(main, (main / ".git", run_dir))
        results = {}
        for cid, ws in spaces.items():
            snapshot_hash = hashes.hash_version(ws.child_dir)
            result, host_try = host_gate(main, run_dir, ws)
            copy = host_try / ws.child
            assert hashes.hash_version(copy) == snapshot_hash  # nothing written in the version folder
            assert sorted(p.name for p in copy.iterdir()) == ["manifest.json", "playbook", "rulebook.yaml", "rules",
                                                              "team"]
            assert {p.name for p in host_try.iterdir()} == {ws.child, ws.parent, "tmp", "check-result.json",
                                                             "stdout.log"}
            assert json.loads((host_try / "check-result.json").read_text()) == result.records
            results[cid] = result
        assert tree_state(main, (main / ".git", run_dir)) == main_before  # --out and TMPDIR only under host/
        assert sorted(p.name for p in run_dir.iterdir()) == ["host"]

        assert results["c001"].exit_code == 0 and gates.gate_findings(_run(results["c001"])) == []
        outside = next(r for r in results["c001"].records if r["step"] == "outside_change")
        assert outside["status"] == "pass"  # the host's run is the full gate, not --workspace

        expected = {"c002": ("type_check", "type_error", "rules/task.verify.ts", None),
                    "c003": ("default_check", None, None, "task.verify"),
                    "c004": ("rule_tests", "test_failed", "rules/task.close.test.ts", "task.close")}
        for cid, (step, code, file, key) in expected.items():
            result = results[cid]
            assert result.exit_code == 1, cid
            (record,) = failed(result)
            assert record["step"] == step, (cid, record)
            if code is not None:
                assert record["code"] == code, (cid, record)
            if file is not None:
                assert record["file"] == file, (cid, record)
            if key is not None:
                assert record["key"] == key, (cid, record)
            (finding,) = gates.gate_findings(_run(result))
            assert (finding.id, finding.code) == ("G0.6", "gate_failed")
            assert finding.message.startswith(f"{step}: {record['message']}")
            assert (finding.file, finding.line, finding.key) == (record["file"], record["line"], record["key"])
            if record["code"]:
                assert finding.message.endswith(f" [{record['code']}]")
            assert [r["step"] for r in gates.check_result(result.records, [finding])][-1] == "G0.6"
    finally:
        for ws in spaces.values():
            workspace.remove(ws)


def _run(result: CheckResult) -> gates.GateRun:
    return gates.GateRun(result.exit_code, result.timed_out, result.records)


# ------------------------------------------------------------------------------------------------- Q-E7-7
def test_q_e7_7_workspace_gate_and_the_hosts_full_check(main, tmp_path):
    """Q-E7-7 (EA-54; phase 1 E-6, Q-M6-1). In the workspace, read-only outside the child, `out/` and `tmp/`:
    `check.sh --workspace` exits 0 with no project history; step 2 recomputes the hashes against `kernel.lock`
    without comparing the lock tooling; `frozen_content` ran and `outside_change` is `skip`/`workspace`; it wrote
    only to `--out` and `TMPDIR` and took no git lock; after one changed byte under `repo/decorum/kernel/` step 2
    fails. On the host: the full gate accepts the copy outside `decorum/versions/`, passes in a clean checkout
    several commits past the lock on paths that are not hash-locked, and fails step 3 with an uncommitted change
    outside the version folder."""
    ws = build(main, tmp_path / "w", "c001", "v001-r1", example)
    try:
        assert {p.name for p in (ws.repo / "decorum" / "evolver").iterdir()} == {
            "check.sh", "contracts", "guides", "kernel.lock", "new_version.sh", "reference"}
        assert git(ws.repo, "rev-list", "--all", "--count").stdout.strip() == "1"  # no project history
        assert not os.access(ws.repo / "decorum" / "kernel", os.W_OK)  # the tree outside the child is read-only
        before = tree_state(ws.path, (ws.out, ws.tmp))
        result = workspace_gate(main, ws)
        assert result.exit_code == 0, failed(result)
        by_step = {r["step"]: r for r in result.records}
        assert by_step["kernel_hash"]["status"] == "pass"
        assert "lock_kernel.sh and generate.sh are not compared" in (ws.out / "check" / "stdout.log").read_text()
        assert by_step["frozen_content"]["status"] == "pass"
        assert (by_step["outside_change"]["status"], by_step["outside_change"]["code"]) == ("skip", "workspace")
        assert tree_state(ws.path, (ws.out, ws.tmp)) == before  # only --out and TMPDIR; no .git/index.lock
        assert not (ws.repo / ".git" / "index.lock").exists()
        assert json.loads((ws.out / "check" / "check-result.json").read_text()) == result.records

        kernel_file = ws.repo / "decorum" / "kernel" / "src" / "main.ts"
        original = kernel_file.read_bytes()
        os.chmod(kernel_file, 0o644)
        kernel_file.write_bytes(original[:-1] + (b" " if original[-1:] != b" " else b"\n"))
        changed = workspace_gate(main, ws)
        kernel_file.write_bytes(original)
        os.chmod(kernel_file, 0o444)
        assert changed.exit_code == 1 and "kernel_hash" in [r["step"] for r in failed(changed)]

        # the host: a clean checkout several commits past the lock, on paths that are not hash-locked
        for i, path in enumerate(("decorum/evolver/guides/e7-note.md", "decorum/evolver/reference/e7-note.md")):
            (main / path).write_text(f"a later commit {i}\n")
            git(main, "add", path)
            git(main, "commit", "-q", "-m", f"a later commit {i} on a path that is not hash-locked")
        lock = json.loads((main / "decorum" / "evolver" / "kernel.lock").read_text())
        assert int(git(main, "rev-list", "--count", f"{lock['commit']}..HEAD").stdout) >= 2
        assert git(main, "status", "--porcelain").stdout == ""
        run_dir = main / "decorum" / "evolver_prompt" / "runs" / "e7"
        clean, host_try = host_gate(main, run_dir, ws)
        assert "decorum/versions" not in str(host_try.relative_to(main))
        assert clean.exit_code == 0, failed(clean)
        assert {r["step"]: r["status"] for r in clean.records}["outside_change"] == "pass"

        stray = main / "decorum" / "e7-stray.md"  # an uncommitted change outside the version folder
        stray.write_text("not committed\n")
        dirty, _ = host_gate(main, run_dir, ws)
        stray.unlink()
        assert dirty.exit_code == 1
        assert [r["step"] for r in failed(dirty)] == ["outside_change"]
        assert "e7-stray.md" in json.dumps(failed(dirty))
        assert {r["step"]: r["status"] for r in dirty.records}["kernel_hash"] == "pass"
    finally:
        workspace.remove(ws)
