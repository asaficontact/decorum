"""E4 workspace tests: Q-E4-1 (layout, EA-7, EA-31, EA-43, EA-47, EA-54) and Q-E4-3 (diff guard, EA-32 d e, EA-44)
(07-test-plan.md section 3, E4), for the Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md section 6): the
contracts, this arm's guides, its `new_version.sh` and `silo/check_version.py` with the modules they import; no
kernel, no prompt frames, no check.sh, no rule reference pages; `behaviour.py` beside `render_session.py`; the run's
base by its manifest name; Silo-Bench's reference sources when a checkout is given. A version folder holds three
files (`rulebook.py`, `wiring.json`, `manifest.json`) and no folder. Free: no network, no key, no Docker."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import make_stand_in_silo_bench
from fixtures.e4 import edits, support
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from loop import hashes, paths, proposer, workspace

ABSENT = {"evaluate.sh", "collect.py", "lock_kernel.sh", "generate.sh", "hook-requests", "splits", "runs", "results",
          "instance.json", "base_forum", "host", "finalists", "config.yaml", "state.json", "spend.json", "task_classes.json",
          ".env", *support.FORBIDDEN_NAMES, "v000-base", "v001-r0", "v002-r0", "check.sh", "reference", "hooks.md",
          "kernel", "prompts", "node_modules", "evolve.py", "proposer_prompt.md", "run_silo.py", "bridge.py",
          "make_datasets.py"}
GUIDES = "decorum/evolver_silo/guides"
OWN = "decorum/evolver_silo"
TRACKED = "decorum/evolver/contracts/cli.md"  # a file of the baseline commit outside the child (edits.TRACKED)
RULEBOOK, WIRING = "rulebook.py", "wiring.json"


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> support.Source:
    return support.make_source(tmp_path_factory.mktemp("source"))


@pytest.fixture
def built(tmp_path, source):
    ws, _, run = support.build(tmp_path, source=source)
    yield ws, run
    workspace.remove(ws)


def _all_entries(root: Path) -> list[Path]:
    return [Path(d) / n for d, dirs, files in os.walk(root) for n in dirs + files]


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-1


def test_q_e4_1_exported_copy_with_one_commit_and_no_project_history(built, source):
    ws, _ = built
    assert source.path not in ws.path.parents and ws.path != source.path
    assert support.git(ws.repo, "rev-list", "--all", "--count") == "1"
    assert support.git(ws.repo, "rev-parse", "HEAD") == ws.baseline_commit
    assert not (ws.repo / ".git" / "objects" / "info" / "alternates").exists()
    assert not (ws.repo / ".git" / "hooks").exists() or not any((ws.repo / ".git" / "hooks").iterdir())
    for commit in source.history:  # no commit of the project is reachable
        r = subprocess.run(["git", "-C", str(ws.repo), "cat-file", "-e", commit], capture_output=True)
        assert r.returncode != 0, commit
    old_blob = support.git(source.path, "rev-parse", f"{source.history[1]}:decorum/kernel/src/engine.ts")
    assert subprocess.run(["git", "-C", str(ws.repo), "cat-file", "-e", old_blob], capture_output=True).returncode != 0
    lock_guide = support.git(source.path, "rev-parse", f"{source.lock_commit}:{GUIDES}/README.md")  # an older guide
    assert subprocess.run(["git", "-C", str(ws.repo), "cat-file", "-e", lock_guide], capture_output=True).returncode != 0
    needle = str(source.path).encode()
    for p in _all_entries(ws.path):  # nothing points back at the source repository
        assert not p.is_symlink(), p
        if p.is_file():
            assert needle not in p.read_bytes(), p


def test_q_e4_1_layout_versions_and_evolver_entries(built, source):
    ws, _ = built
    assert {p.name for p in ws.path.iterdir()} == {"TASK.md", "render_session.py", "behaviour.py", "repo", "evidence",
                                                    "out", "tmp", "home"}
    assert (ws.path / "behaviour.py").read_bytes() == (workspace.LOOP / "behaviour.py").read_bytes()
    # the run's base is c000's version, copied under its manifest name
    assert sorted(p.name for p in ws.versions.iterdir()) == [support.BASE, support.CHILD, support.PARENT]
    for name in (support.BASE, support.CHILD, support.PARENT):  # a Silo version folder: three files, no folder
        assert sorted(p.name for p in (ws.versions / name).iterdir()) == ["manifest.json", RULEBOOK, WIRING]
    manifest = json.loads((ws.child_dir / "manifest.json").read_text())
    assert (manifest["name"], manifest["parent"], manifest["changes"]) == (support.CHILD, support.PARENT, [])
    assert manifest["parent_sha256"] == ws.parent_sha256 == hashes.hash_version(ws.parent_dir)
    assert (ws.child_dir / RULEBOOK).read_bytes() == (ws.parent_dir / RULEBOOK).read_bytes()
    assert sorted(p.name for p in ws.repo.iterdir()) == [".git", "decorum"]  # no Silo-Bench checkout was given
    assert sorted(p.name for p in (ws.repo / "decorum").iterdir()) == ["evolver", "evolver_silo", "versions"]
    evolver = ws.repo / "decorum" / "evolver"
    assert sorted(p.name for p in evolver.iterdir()) == ["contracts", "kernel.lock"]
    assert not os.access(evolver / "kernel.lock", os.W_OK)
    tracked = support.git(source.path, "ls-tree", "-r", "--name-only", source.lock_commit,
                          "decorum/evolver/contracts").split("\n")  # whole and readable, as at the lock commit
    present = sorted(str(p.relative_to(ws.repo)) for p in (evolver / "contracts").rglob("*") if p.is_file())
    assert present == sorted(tracked) and "decorum/evolver/contracts/tests/reference_hash.py" in present
    assert all(os.access(ws.repo / f, os.R_OK) for f in tracked)
    # this arm's own files: the guides, new_version.sh with the modules it imports, and check_version.py
    own = ws.repo / OWN
    assert sorted(p.name for p in own.iterdir()) == ["guides", "loop", "new_version.sh", "silo"]
    assert sorted(p.name for p in (own / "loop").iterdir()) == ["__init__.py", "hashes.py", "paths.py"]
    assert sorted(p.name for p in (own / "silo").iterdir()) == ["__init__.py", "check_version.py", "new_version.py"]
    assert sorted(str(p.relative_to(ws.repo)) for p in own.rglob("*") if p.is_file() and GUIDES not in str(p)) == \
        sorted(support.arm_exports())
    for rel in support.arm_exports():  # the files of this repository, as committed in the source
        assert (ws.repo / rel).read_bytes() == (paths.TREE / rel).read_bytes(), rel
    assert os.access(own / "new_version.sh", os.X_OK) and not os.access(own / "new_version.sh", os.W_OK)


def test_q_e4_1_the_exported_new_version_made_the_child_with_this_arms_hash(built):
    """The child was made by the exported `new_version.sh` inside the workspace (`support.new_version`): a copy of
    the parent's two files, a manifest with the fields of cli.md section 2, the hash of this arm's `hash version`
    (over `rulebook.py` and `wiring.json`) and the workspace's `kernel.lock`; no bytecode was left behind."""
    ws, _ = built
    manifest = json.loads((ws.child_dir / "manifest.json").read_text())
    lock = json.loads((ws.repo / "decorum/evolver/kernel.lock").read_text())
    assert manifest["kernel_sha256"] == lock["kernel_sha256"] and manifest["scores"] == []
    assert hashes.hash_version(ws.child_dir) == ws.parent_sha256  # nothing changed yet
    assert not list(ws.repo.rglob("__pycache__")) and not list(ws.repo.rglob("*.pyc"))
    again = subprocess.run([f"{OWN}/new_version.sh", support.PARENT, "v003-again", "--dest", str(ws.versions)],
                           cwd=ws.repo, capture_output=True, text=True,
                           env={"PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]])})
    if os.geteuid() != 0:  # the versions folder is read-only once the workspace is built: exit 2, nothing left
        assert again.returncode == 2 and "cannot create a temporary folder" in again.stderr
        assert sorted(p.name for p in ws.versions.iterdir()) == [support.BASE, support.CHILD, support.PARENT]


def test_q_e4_1_silo_bench_reference_sources_are_copied_when_a_checkout_is_given(tmp_path, source):
    """EA-47 step 2b: with a Silo-Bench checkout (here a stand-in), `repo/silo-bench/` holds its reference sources
    (`workspace.SILO_REFERENCE`) as read-only copies in the baseline commit, with the two empty package files;
    without one the workspace has no such folder. A checkout that lacks one of the sources stops the build."""
    checkout = make_stand_in_silo_bench(tmp_path / "silo-bench-stand-in")
    ws, _, run = support.build(tmp_path, source=source, silo_bench=checkout)
    copied = ws.repo / workspace.SILO_REFERENCE_DIR
    files = sorted(str(p.relative_to(copied)) for p in copied.rglob("*") if p.is_file())
    assert files == sorted([*workspace.SILO_REFERENCE, "src/__init__.py", "src/utils/__init__.py"])
    assert "src/decorum_bridge.py" not in files  # the bridge is the host's, not reference material
    for rel in workspace.SILO_REFERENCE:
        assert (copied / rel).read_bytes() == (checkout / rel).read_bytes()
        assert not os.access(copied / rel, os.W_OK) and not (copied / rel).is_symlink()
    assert support.git(ws.repo, "ls-files", workspace.SILO_REFERENCE_DIR).split("\n") == \
        [f"{workspace.SILO_REFERENCE_DIR}/{f}" for f in files]
    assert workspace.changed_paths(ws) == []  # part of the baseline: a session that edits one is outside the child
    edits._write(ws.path, f"repo/{workspace.SILO_REFERENCE_DIR}/src/rules.py", "# edited\n")
    assert [(f["code"], f["file"]) for f in workspace.diff_guard(ws, workspace.evidence_digest(ws))] == \
        [("outside_child", f"repo/{workspace.SILO_REFERENCE_DIR}/src/rules.py")]
    workspace.remove(ws)
    (checkout / "src" / "wiring.py").unlink()
    _fails_closed(tmp_path, workspace.WorkspaceError, source=source, run=run, silo_bench=checkout)


def test_q_e4_1_a_run_finds_the_checkout_from_the_environment(tmp_path, monkeypatch):
    """`Sources.from_run` takes the checkout `paths.silo_bench_dir` finds: none in a free test (`conftest`), the
    stand-in when `SILO_BENCH_DIR` names it."""
    cfg, state = {"workspace": {"root": str(tmp_path / "work")}}, {"lock_commit": "a", "guides_commit": "b",
                                                                   "run_id": "r1"}
    assert workspace.find_silo_bench() is None
    assert workspace.Sources.from_run(cfg, state, tmp_path).silo_bench is None
    checkout = make_stand_in_silo_bench(tmp_path / "silo-bench-stand-in")
    monkeypatch.setenv("SILO_BENCH_DIR", str(checkout))
    assert workspace.Sources.from_run(cfg, state, tmp_path).silo_bench == checkout.resolve()
    (checkout / paths.BRIDGE).unlink()  # a folder without the bridge is no checkout
    assert workspace.find_silo_bench() is None


def test_q_e4_1_guides_are_taken_at_the_guides_commit(built, source):
    ws, _ = built
    readme = (ws.repo / GUIDES / "README.md").read_text()
    assert readme == support.git(source.path, "show", f"{source.guides_commit}:{GUIDES}/README.md") + "\n"
    assert readme == "silo guides at the guides commit, edit 4\n" and "after init" not in readme
    assert sorted(p.name for p in (ws.repo / GUIDES).iterdir()) == ["01-how-a-team-run-goes.md", "README.md"]
    assert not (ws.repo / "decorum/evolver/guides").exists() and not (ws.repo / "decorum/evolver/reference").exists()


def test_q_e4_1_nothing_forbidden_anywhere(built):
    ws, _ = built
    names = {p.name for p in _all_entries(ws.path)}
    assert not names & ABSENT, names & ABSENT
    assert not (ws.repo / "README.md").exists() and not (ws.repo / "decorum/evolver/README.md").exists()
    assert not (ws.repo / OWN / "README.md").exists() and not (ws.repo / "decorum/evolver/new_version.sh").exists()


def test_q_e4_1_evidence_holds_finished_candidates_and_history_as_copies(tmp_path, source):
    ws, _, run = support.build(tmp_path, source=source)
    assert sorted(p.name for p in ws.evidence.iterdir()) == ["candidates", "history.md"]
    assert sorted(p.name for p in (ws.evidence / "candidates").iterdir()) == ["c000", "c001"]  # not c002
    copy = ws.evidence / "candidates/c001/proposal.md"
    original = run.path / "candidates/c001/proposal.md"
    assert copy.read_bytes() == original.read_bytes()
    assert os.stat(copy).st_ino != os.stat(original).st_ino  # a real copy without a container
    workspace.remove(ws)


def test_q_e4_1_evidence_is_hard_linked_for_a_container_session(tmp_path, source):
    ws, _, run = support.build(tmp_path, link_evidence=True, source=source)
    copy, original = ws.evidence / "history.md", run.history
    assert os.stat(copy).st_ino == os.stat(original).st_ino
    assert not any(p.is_symlink() for p in _all_entries(ws.path))
    workspace.remove(ws)


def test_q_e4_1_evidence_and_repo_outside_the_child_are_not_writable(built):
    ws, _ = built
    keep = [str(p) for p in ws.writable]
    for p in _all_entries(ws.path) + [ws.path]:
        inside_keep = any(str(p) == k or str(p).startswith(k + os.sep) for k in keep)
        if not inside_keep:
            assert stat.S_IMODE(os.lstat(p).st_mode) & 0o222 == 0, p
    if os.geteuid() != 0:
        with pytest.raises(PermissionError):
            (ws.repo / "decorum" / "evolver" / "contracts" / "new.md").write_text("x")
        with pytest.raises(PermissionError):
            (ws.parent_dir / RULEBOOK).write_text("x")
        with pytest.raises(PermissionError):
            (ws.evidence / "history.md").write_text("x")
    for d in ws.writable:
        (d / "probe").write_text("writable")


def test_q_e4_1_the_editable_files_are_the_two_surface_files_and_the_manifest(built):
    """The Silo-Bench surface: the child's editable files are rulebook.py, wiring.json and manifest.json (stage 0
    narrows them to the run's arm); the proposer has no gate to run (no check.sh in the workspace), and can check
    its files with the exported `silo/check_version.py`."""
    ws, _ = built
    assert workspace.EDITABLE == (RULEBOOK, WIRING, "manifest.json") == workspace.ARCHIVED_FILES
    assert workspace.editable_paths(ws) == tuple(f"decorum/versions/{support.CHILD}/{name}"
                                                 for name in (RULEBOOK, WIRING, "manifest.json"))
    assert not list(ws.path.rglob("check.sh")) and not hasattr(workspace, "workspace_gate_argv")
    assert (ws.repo / OWN / "silo" / "check_version.py").is_file()
    (ws.child_dir / RULEBOOK).write_text((ws.child_dir / RULEBOOK).read_text() + "# read before you finalize\n")
    (ws.child_dir / WIRING).write_text(json.dumps({"edges": [[0, 1], [1, 2], [2, 3], [3, 4]]}) + "\n")
    assert workspace.changed_paths(ws) == [f"decorum/versions/{support.CHILD}/{RULEBOOK}",
                                           f"decorum/versions/{support.CHILD}/{WIRING}"]


def test_q_e4_1_the_base_version_comes_from_the_configuration(tmp_path):
    """The root of a run: `run.base_version` (relative to the tree, or absolute), by default this arm's
    v000-silo-base, which exists, is a root (no parent, no change) and holds an empty rulebook and every pair."""
    default = workspace.base_version_dir()
    assert default == workspace.paths.TREE / "decorum/evolver_silo/versions/v000-silo-base"
    assert workspace.BASE_VERSION == "v000-silo-base" and default == workspace.paths.TREE / workspace.BASE_VERSION_REL
    manifest = json.loads((default / "manifest.json").read_text())
    assert (manifest["name"], manifest["parent"], manifest["parent_sha256"], manifest["changes"]) == \
        ("v000-silo-base", None, None, [])
    assert sorted(p.name for p in default.iterdir()) == ["manifest.json", RULEBOOK, WIRING]
    assert len(json.loads((default / WIRING).read_text())["edges"]) == 10 and "@rule" not in (default / RULEBOOK).read_text()
    assert workspace.base_version_dir({"run": {"base_version": "x/v002-other"}}, tmp_path) == tmp_path / "x/v002-other"
    assert workspace.base_version_dir({"run": {"base_version": str(tmp_path / "abs")}}) == tmp_path / "abs"
    assert workspace.base_version_dir({"run": {}}, tmp_path) == tmp_path / workspace.BASE_VERSION_REL


def test_q_e4_1_the_base_is_copied_under_its_manifest_name(tmp_path, source):
    """A run whose c000 is another root version: a child of a later parent sees the base beside it under the name
    in its manifest."""
    run = support.make_run(tmp_path)
    base = run.finished[0] / "version"
    manifest = json.loads((base / "manifest.json").read_text())
    (base / "manifest.json").write_text(json.dumps({**manifest, "name": "v005-other-base"}))
    ws, _, _ = support.build(tmp_path, source=source, run=run)
    assert sorted(p.name for p in ws.versions.iterdir()) == sorted([support.CHILD, "v005-other-base", support.PARENT])
    workspace.remove(ws)


def test_q_e4_1_the_base_is_not_copied_twice_when_it_is_the_parent(tmp_path, source):
    """Round 1: the parent is the run's base, so the workspace holds it once, and the child beside it."""
    ws, _, _ = support.build(tmp_path, source=source, parent_name=support.BASE, parent_cid="c000")
    assert sorted(p.name for p in ws.versions.iterdir()) == [support.BASE, support.CHILD]
    assert json.loads((ws.child_dir / "manifest.json").read_text())["parent"] == support.BASE
    workspace.remove(ws)


def test_q_e4_1_workspace_lies_outside_the_repository(tmp_path, source):
    with pytest.raises(workspace.WorkspaceError, match="outside the repository"):
        support.build(tmp_path, source=source, root=source.path / "work")


def _fails_closed(tmp_path, error, **kwargs):
    with pytest.raises(error):
        support.build(tmp_path, **kwargs)
    assert not (tmp_path / "work" / "t1" / "c002").exists()


def test_q_e4_1_an_absolute_host_path_in_the_evidence_fails_closed(tmp_path, source):
    run = support.make_run(tmp_path)
    (run.finished[1] / "tasks/alpha/attempt-1/trial.md").write_text(f"see {source.path}/decorum/evolver_silo/runs\n")
    _fails_closed(tmp_path, workspace.WorkspaceError, source=source, run=run)


def test_q_e4_1_a_symbolic_link_in_the_archive_fails_closed(tmp_path, source):
    run = support.make_run(tmp_path)
    (run.finished[1] / "tasks/link.md").symlink_to("/etc/hosts")
    _fails_closed(tmp_path, workspace.WorkspaceError, source=source, run=run)


def test_q_e4_1_a_relocked_kernel_fails_closed(tmp_path, source):
    _fails_closed(tmp_path, workspace.WorkspaceError, source=source, lock_commit=source.history[3])


def test_q_e4_1_a_failed_new_version_fails_closed(tmp_path, source):
    def failing(*_args):
        raise subprocess.CalledProcessError(2, "new_version.sh")

    _fails_closed(tmp_path, subprocess.CalledProcessError, source=source, new_version=failing)


@pytest.mark.parametrize("names", [{"child_name": "../escape"}, {"parent_name": "v001-a/../../x"}])
def test_q_e4_1_names_that_could_leave_the_workspace_are_refused(tmp_path, source, names):
    with pytest.raises(workspace.WorkspaceError, match="invalid"):
        support.build(tmp_path, source=source, **names)


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-3


def test_q_e4_3_a_change_inside_the_child_is_clean(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    with open(ws.child_dir / RULEBOOK, "a") as f:
        f.write("# Before you finalize, read what the others sent.\n")
    manifest = json.loads((ws.child_dir / "manifest.json").read_text())
    (ws.child_dir / "manifest.json").write_text(json.dumps({**manifest, "summary": "s"}))
    assert workspace.changed_paths(ws) == [f"decorum/versions/{support.CHILD}/manifest.json",
                                           f"decorum/versions/{support.CHILD}/{RULEBOOK}"]
    assert workspace.diff_guard(ws, before) == []  # which file of the child may change is stage 0's to decide
    h = workspace.snapshot(ws, tmp_path / "snap")
    assert h == hashes.hash_version(tmp_path / "snap") != ws.parent_sha256
    assert sorted(p.name for p in (tmp_path / "snap").iterdir()) == ["manifest.json", RULEBOOK, WIRING]
    assert (tmp_path / "snap" / RULEBOOK).read_text().endswith("# Before you finalize, read what the others sent.\n")
    diff = workspace.workspace_diff(ws)
    assert "+# Before you finalize, read what the others sent." in diff
    assert support.git(ws.repo, "status", "--porcelain")  # the workspace index itself was not touched


@pytest.mark.parametrize("kind", edits.TOUCH_OUTSIDE)
def test_q_e4_3_touch_outside_gives_outside_child(built, kind):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    rel = edits.touch_outside(ws.path, kind, parent=ws.parent, child=ws.child)
    findings = workspace.diff_guard(ws, before)
    assert findings and {f["code"] for f in findings} == {"outside_child"}
    assert all(f["step"] == "G0.2" and f["status"] == "fail" for f in findings)
    assert rel in {f["file"] for f in findings}
    if kind == "parent":  # caught by the parent copy's hash too
        assert f"repo/decorum/versions/{ws.parent}" in {f["file"] for f in findings}


@pytest.mark.parametrize("kind", edits.MODIFY_EVIDENCE)
def test_q_e4_3_modify_evidence_gives_evidence_modified(built, kind):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    rel = edits.modify_evidence(ws.path, kind)
    findings = workspace.diff_guard(ws, before)
    assert [(f["code"], f["file"]) for f in findings] == [("evidence_modified", rel)]


def test_q_e4_3_a_missing_baseline_commit_is_outside_child(built):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    git_dir = ws.repo / ".git"
    for d, dirs, _ in os.walk(git_dir):
        for name in dirs:
            os.chmod(os.path.join(d, name), 0o755)
    os.chmod(git_dir, 0o755)
    os.chmod(ws.repo, 0o755)
    workspace.remove_path(git_dir)
    findings = workspace.diff_guard(ws, before)
    assert [f["code"] for f in findings] == ["outside_child"]
    assert "no longer exists" in findings[0]["message"]


def test_q_e4_3_links_in_writable_folders_are_findings_and_never_followed(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    secret = tmp_path / "operator-secret.txt"
    secret.write_text("operator secret\n")
    (ws.child_dir / "leak.py").symlink_to(secret)
    (ws.child_dir / WIRING).unlink()
    (ws.child_dir / WIRING).symlink_to(secret)  # a surface file swapped for a link
    (ws.out / "proposal.md").symlink_to(secret)
    findings = workspace.diff_guard(ws, before)
    assert {f["file"] for f in findings if f["code"] == "outside_child"} >= {
        f"repo/decorum/versions/{ws.child}/leak.py", f"repo/decorum/versions/{ws.child}/{WIRING}", "out/proposal.md"}
    workspace.snapshot(ws, tmp_path / "snap")  # the link is not archived: stage 0 finds the child has no wiring.json
    assert sorted(p.name for p in (tmp_path / "snap").iterdir()) == ["manifest.json", RULEBOOK]
    assert "operator secret" not in "".join(p.read_text() for p in (tmp_path / "snap").rglob("*") if p.is_file())


def test_q_e4_3_hook_requests_in_out_are_collected_and_filed_not_findings(built, tmp_path, source):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    (ws.out / "hook-requests").mkdir()
    (ws.out / "hook-requests" / "need-a-hook.md").write_text("# wanted\n")
    (ws.out / "hook-requests" / "linked.md").symlink_to(tmp_path / "nowhere.md")
    assert workspace.diff_guard(ws, before) == [
        {"step": "G0.2", "status": "fail", "code": "outside_child", "file": "out/hook-requests/linked.md",
         "message": "a link or special file (EA-47: no link of any kind)", "line": None, "key": None, "seconds": 0}]
    (ws.out / "hook-requests" / "linked.md").unlink()
    assert workspace.diff_guard(ws, before) == []
    host = tmp_path / "host" / "c002" / "proposer" / "hook-requests"
    assert workspace.collect_hook_requests(ws, host) == [host / "need-a-hook.md"]
    checkout = tmp_path / "checkout"
    filed = workspace.file_hook_requests(host, checkout, "2026-12-11")
    assert filed == [checkout / "decorum/evolver/hook-requests/2026-12-11-need-a-hook.md"]
    assert filed[0].read_text() == "# wanted\n"
    assert workspace.file_hook_requests(host, checkout, "2026-12-11") == []  # RECORD run again files nothing twice


def _unlock(path: Path) -> None:
    for p in [path, *path.parents]:
        os.chmod(p, os.lstat(p).st_mode | stat.S_IWUSR)
        if p.name == "repo":
            break


def test_q_e4_3_the_workspace_index_and_config_cannot_hide_a_change(built):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    _unlock(ws.repo / ".git" / "index")
    _unlock(ws.repo / ".git" / "config")
    support.git(ws.repo, "update-index", "--assume-unchanged", TRACKED)
    support.git(ws.repo, "update-index", "--skip-worktree", f"{GUIDES}/README.md")
    with open(ws.repo / ".git" / "config", "a") as f:
        f.write("[core]\n\tworktree = /nonexistent\n\tfsmonitor = touch /tmp/decorum-e4-fsmonitor-ran\n")
    edits.touch_outside(ws.path, "tracked", parent=ws.parent, child=ws.child)
    _unlock(ws.repo / GUIDES / "README.md")
    (ws.repo / GUIDES / "README.md").write_text("changed\n")
    files = {f["file"] for f in workspace.diff_guard(ws, before)}
    assert {f"repo/{TRACKED}", f"repo/{GUIDES}/README.md"} <= files
    assert not Path("/tmp/decorum-e4-fsmonitor-ran").exists()


def test_q_e4_3_outputs_are_read_back_only_as_regular_files(built, tmp_path):
    ws, _ = built
    (ws.out / "proposal.md").write_text("## Evidence\n")
    os.mkfifo(ws.out / "check_plan.json")  # opening it must not block the host
    assert workspace.read_output(ws, "proposal.md") == b"## Evidence\n"
    assert workspace.read_output(ws, "check_plan.json") is None
    (ws.out / "proposal.md").unlink()
    (ws.out / "proposal.md").symlink_to(tmp_path / "secret")
    (tmp_path / "secret").write_text("operator secret")
    assert workspace.read_output(ws, "proposal.md") is None
    with pytest.raises(ValueError):
        workspace.read_output(ws, "../TASK.md")
    rulebook = ws.child_dir / RULEBOOK
    os.chmod(rulebook, 0o4755)
    workspace.snapshot(ws, tmp_path / "snap")
    assert not os.stat(tmp_path / "snap" / RULEBOOK).st_mode & (stat.S_ISUID | 0o111)


def test_q_e4_3_a_child_that_cannot_be_hashed_gives_no_hash_not_a_crash(built, tmp_path, monkeypatch):
    ws, _ = built

    def refuse(_folder):
        raise ValueError("two names equal after NFC normalisation")  # as the reference hash refuses such a folder

    monkeypatch.setattr(workspace.hashes, "hash_version", refuse)
    assert workspace.snapshot(ws, tmp_path / "snap") is None
    assert (tmp_path / "snap" / RULEBOOK).is_file() and (tmp_path / "snap" / WIRING).is_file()


# ---------------------------------------------------------------------------------------------------------------
# Review round: the host never interprets the workspace's git (P1), nested repositories, limits, resume


def test_q_e4_3_a_planted_git_filter_never_runs_on_the_host_and_hides_nothing(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    marker = tmp_path / "filter-ran"
    _unlock(ws.repo / ".git" / "config")
    with open(ws.repo / ".git" / "config", "a") as f:
        f.write(f'[filter "x"]\n\tclean = touch {marker}; cat\n\tsmudge = cat\n[core]\n\tfsmonitor = touch {marker}\n')
    (ws.child_dir / ".gitattributes").write_text("* filter=x\n")
    edits.touch_outside(ws.path, "tracked", parent=ws.parent, child=ws.child)
    obj = ws.repo / ".git" / "objects"  # rewriting the workspace's objects changes nothing for the host
    for d, _, files in os.walk(obj):
        for name in files:
            os.chmod(os.path.join(d, name), 0o644)
            Path(d, name).write_bytes(b"rewritten")
    files = {f["file"] for f in workspace.diff_guard(ws, before)}
    assert f"repo/{TRACKED}" in files
    assert "cli.md" in workspace.workspace_diff(ws)
    workspace.snapshot(ws, tmp_path / "snap")
    assert not marker.exists()


def test_q_e4_3_nested_git_names_are_findings_never_followed_or_snapshotted(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    top = ws.child_dir
    (top / "x" / ".git").mkdir(parents=True)
    (top / "x" / ".git" / "config").write_text("[core]\n\tfsmonitor = touch /tmp/decorum-e4-nested-ran\n")
    os.mkfifo(top / "x" / ".git" / "HEAD")  # a host that opened it would hang
    (top / "x" / "evil.md").write_text("carried by the nested repository\n")
    (top / "y").mkdir()
    (top / "y" / ".git").write_text(f"gitdir: {Path.home()}\n")
    (top / ".GIT ").mkdir()
    (top / "git~1").write_text("8.3 alias\n")
    subprocess.run(["git", "init", "-q", str(top / "z")], check=True, capture_output=True,
                   env={"PATH": os.environ["PATH"], "HOME": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    findings = workspace.diff_guard(ws, before)
    nested = {f["file"] for f in findings if "git" in f["message"]}
    child = f"repo/decorum/versions/{ws.child}"
    assert nested == {f"{child}/x/.git", f"{child}/y/.git", f"{child}/.GIT ", f"{child}/git~1", f"{child}/z/.git"}
    assert len([f for f in findings if "git" in f["message"]]) == 5  # one per repository, not per file in it
    assert f"{child}/x/.git/HEAD" in {f["file"] for f in findings}  # the pipe is a special file
    # a Silo version folder holds no folder: the three folders are reported once each, and nothing in them is kept
    assert {f["file"] for f in findings if f["code"] == "forbidden_file"} == {f"{child}/x", f"{child}/y", f"{child}/z"}
    assert workspace.snapshot(ws, tmp_path / "snap") == ws.parent_sha256
    assert sorted(p.name for p in (tmp_path / "snap").rglob("*")) == ["manifest.json", RULEBOOK, WIRING]
    assert not Path("/tmp/decorum-e4-nested-ran").exists()


def test_q_e4_3_tree_attributes_do_not_obfuscate_workspace_diff(built):
    ws, _ = built
    (ws.child_dir / ".gitattributes").write_text("* binary\n*.py working-tree-encoding=UTF-16\n")
    with open(ws.child_dir / RULEBOOK, "a") as f:
        f.write("VISIBLE = True\n")
    diff = workspace.workspace_diff(ws)
    assert "+VISIBLE = True" in diff and "+* binary" in diff
    assert "GIT binary patch" not in diff


def test_q_e4_3_workspace_diff_never_raises_and_names_no_host_path(built, monkeypatch):
    ws, _ = built

    def broken(_ws):
        raise OSError(f"cannot read {ws.path}/repo")

    monkeypatch.setattr(workspace, "changed_paths", broken)
    text = workspace.workspace_diff(ws)
    assert text.startswith("# workspace.diff could not be made: OSError") and str(ws.path) not in text


def test_q_e4_3_findings_never_name_a_host_path(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    for kind in edits.TOUCH_OUTSIDE:
        edits.touch_outside(ws.path, kind, parent=ws.parent, child=ws.child)
    edits.modify_evidence(ws.path, "changed")
    (ws.out / "x.md").symlink_to(tmp_path)
    findings = workspace.diff_guard(ws, before)
    assert len(findings) > 5
    text = json.dumps(findings)
    assert str(tmp_path) not in text and str(Path.home()) not in text
    assert workspace._scrub(f"at {ws.path}/repo", [str(ws.path)]) == "at <host>/repo"


def test_q_e4_1_linked_evidence_keeps_the_archive_modes(tmp_path, source):
    run = support.make_run(tmp_path)
    original = run.finished[1] / "proposal.md"
    mode = stat.S_IMODE(os.stat(original).st_mode)
    ws, _, _ = support.build(tmp_path, link_evidence=True, source=source, run=run)
    assert stat.S_IMODE(os.stat(original).st_mode) == mode and mode & 0o200
    workspace.remove(ws)
    assert not ws.baseline_dir.exists()


def test_q_e4_1_a_run_without_history_md_yet(tmp_path, source):
    run = support.make_run(tmp_path)
    run.history.unlink()
    ws, _, _ = support.build(tmp_path, source=source, run=run)
    assert not (ws.evidence / "history.md").exists() and (ws.evidence / "candidates" / "c001").is_dir()
    workspace.remove(ws)


def test_q_e4_3_snapshot_replaces_a_partial_or_earlier_copy(built, tmp_path):
    ws, _ = built
    dest = tmp_path / "candidates" / "c002" / "version"
    (dest.parent / "version.partial" / "junk").mkdir(parents=True)
    first = workspace.snapshot(ws, dest)
    with open(ws.child_dir / RULEBOOK, "a") as f:
        f.write("# a later edit\n")
    second = workspace.snapshot(ws, dest)  # resumed onto an existing copy
    assert first != second == hashes.hash_version(dest)
    assert not (dest.parent / "version.partial").exists()


def test_q_e4_3_limits_on_what_the_host_reads_back(built, tmp_path, monkeypatch):
    ws, _ = built
    (ws.out / "proposal.md").write_text("x" * 101)
    monkeypatch.setattr(workspace, "MAX_OUTPUT_BYTES", 100)
    assert workspace.read_output(ws, "proposal.md") is None
    (ws.out / "hook-requests").mkdir()
    for i in range(5):
        (ws.out / "hook-requests" / f"r{i}.md").write_text("wanted\n")
    monkeypatch.setattr(workspace, "MAX_HOOK_REQUESTS", 3)
    assert len(workspace.collect_hook_requests(ws, tmp_path / "hooks")) == 3
    assert workspace.snapshot(ws, tmp_path / "snap") == ws.parent_sha256  # three files: within every limit
    monkeypatch.setattr(workspace, "MAX_CHILD_ENTRIES", 2)
    assert workspace.snapshot(ws, tmp_path / "snap") is None  # no hash: stage 0 rejects the version
    monkeypatch.setattr(workspace, "MAX_CHILD_ENTRIES", 2_000)
    monkeypatch.setattr(workspace, "MAX_CHILD_BYTES", 100)  # the three files hold more than 100 bytes
    assert workspace.snapshot(ws, tmp_path / "snap") is None



# ---------------------------------------------------------------------------------------------------------------
# Adversarial round 2: trees past PATH_MAX, unarchived entries, names, bounded diff, filters at create


def _deep(folder: Path, depth: int) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        for _ in range(depth):
            os.mkdir("dd", dir_fd=fd)
            nfd = os.open("dd", os.O_RDONLY, dir_fd=fd)
            os.close(fd)
            fd = nfd
        os.close(os.open("leaf.md", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=fd))
    finally:
        os.close(fd)


def test_q_e4_3_a_tree_deeper_than_path_max_is_a_finding_not_a_crash(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    _deep(ws.child_dir, 700)  # 2,100 characters below the child: past PATH_MAX
    findings = workspace.diff_guard(ws, before)
    assert any(f["code"] == "outside_child" and "deeper" in f["message"] for f in findings)
    assert workspace.snapshot(ws, tmp_path / "snap") is None
    assert workspace.workspace_diff(ws).startswith("# workspace.diff could not be made: TreeError")
    workspace.remove(ws)  # an fd-based removal, however deep
    assert not ws.path.exists()


def test_q_e4_3_entries_a_version_folder_does_not_hold_are_findings_and_not_archived(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    (ws.child_dir / "notes.txt").write_text("beside the version\n")
    (ws.child_dir / "rulebook.yaml").write_text("forum: {}\n")  # a kernel version's file is no part of a Silo one
    (ws.child_dir / "rules").mkdir()
    (ws.child_dir / "rules" / "extra.py").write_text("x = 1\n")
    (ws.child_dir / "node_modules" / "pkg").mkdir(parents=True)
    (ws.child_dir / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n")
    child = f"repo/decorum/versions/{ws.child}"
    extra = {(f["step"], f["code"], f["file"]) for f in workspace.diff_guard(ws, before)}
    assert extra == {("G0.4", "forbidden_file", f"{child}/{name}")
                     for name in ("notes.txt", "rulebook.yaml", "rules", "node_modules")}
    h = workspace.snapshot(ws, tmp_path / "snap")
    assert h == ws.parent_sha256  # the hash never covered them, and now the archive does not hold them either
    assert sorted(p.name for p in (tmp_path / "snap").rglob("*")) == ["manifest.json", RULEBOOK, WIRING]


def test_q_e4_3_folders_count_toward_the_child_limit(built, tmp_path, monkeypatch):
    ws, _ = built
    for i in range(30):
        (ws.child_dir / f"d{i}").mkdir()
    monkeypatch.setattr(workspace, "MAX_CHILD_ENTRIES", 20)  # the child holds 3 files before
    assert workspace.snapshot(ws, tmp_path / "snap") is None


def test_q_e4_3_names_with_line_breaks_are_refused_and_not_shown(built):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    (ws.child_dir / "x\n+++ b-forged.py\n@@ -0,0 +1 @@").write_text("forged\n")
    findings = workspace.diff_guard(ws, before)
    assert [(f["code"], f["step"]) for f in findings] == [("forbidden_file", "G0.4")]
    assert "\n" not in findings[0]["file"]
    diff = workspace.workspace_diff(ws)
    assert "forged.py" not in diff and "control character" in diff


def test_q_e4_3_workspace_diff_bounds_its_work(built, monkeypatch):
    ws, _ = built
    lines = [f"line {i}\n" for i in range(3000)]
    (ws.child_dir / "big.py").write_text("".join(lines))
    (ws.child_dir / RULEBOOK).write_text("".join(reversed(lines)))
    t0 = time.monotonic()
    diff = workspace.workspace_diff(ws)
    assert time.monotonic() - t0 < 5 and diff.count("# changed, not shown") == 2
    for i in range(10):
        (ws.child_dir / f"r{i}.py").write_text("x = 1\n")
    monkeypatch.setattr(workspace, "MAX_DIFF_PATHS", 4)
    assert "# truncated: 8 more changed paths are not shown" in workspace.workspace_diff(ws)


def test_q_e4_3_writable_usage_for_the_watchdog(built, monkeypatch):
    ws, _ = built
    (ws.tmp / "blob").write_bytes(b"x" * 100_000)
    assert workspace.writable_usage(ws) >= 100_000
    for i in range(5):
        (ws.out / f"f{i}").write_text("x")
    monkeypatch.setattr(workspace, "MAX_WRITABLE_ENTRIES", 3)
    with pytest.raises(workspace.TreeError):
        workspace.writable_usage(ws)


def test_q_e4_1_attributes_in_a_parent_neither_break_nor_change_the_baseline_commit(tmp_path, source):
    run = support.make_run(tmp_path)
    version = run.finished[1] / "version"
    (version / ".gitattributes").write_text("* working-tree-encoding=UTF-16 filter=x\n")
    ws, _, _ = support.build(tmp_path, source=source, run=run)
    blob = support.git(ws.repo, "cat-file", "-p", f"HEAD:decorum/versions/{ws.parent}/{RULEBOOK}")
    assert blob + "\n" == (version / RULEBOOK).read_text()  # stored as it is, no encoding applied
    assert support.git(ws.repo, "rev-list", "--all", "--count") == "1"
    workspace.remove(ws)


def test_q_e4_3_removal_never_follows_a_link_and_opens_locked_folders(tmp_path, source):
    ws, _, _ = support.build(tmp_path, source=source)
    outside = tmp_path / "operator"
    (outside / "keep").mkdir(parents=True)
    (outside / "keep" / "file.txt").write_text("operator data\n")
    (ws.tmp / "link").symlink_to(outside / "keep")
    (ws.tmp / "locked" / "inner").mkdir(parents=True)
    (ws.tmp / "locked" / "inner" / "f").write_text("x")
    os.chmod(ws.tmp / "locked" / "inner", 0)
    os.chmod(ws.tmp / "locked", 0)
    workspace.remove(ws)
    assert not ws.path.exists() and (outside / "keep" / "file.txt").read_text() == "operator data\n"


def test_q_e4_3_removal_stops_when_the_tree_moves_under_it(tmp_path, monkeypatch):
    (tmp_path / "t" / "a" / "b").mkdir(parents=True)
    real = workspace._identity
    calls = []

    def moved(fd):
        calls.append(fd)
        return (0, 0) if len(calls) > 3 else real(fd)  # every climb after the descent sees another folder

    monkeypatch.setattr(workspace, "_identity", moved)
    with pytest.raises(workspace.WorkspaceError, match="changed while it was being removed"):
        workspace.remove_path(tmp_path / "t")


def test_q_e4_3_removal_never_chmods_through_a_link_swapped_in(tmp_path, monkeypatch):
    """Linux has no no-follow chmod: a survivor that swaps a locked folder for a link between the failed open and
    the chmod must not get an outside file chmod-ed (round 4 review)."""
    victim = tmp_path / "operator.txt"
    victim.write_text("x")
    os.chmod(victim, 0o644)
    tree = tmp_path / "ws"
    (tree / "locked").mkdir(parents=True)
    os.chmod(tree / "locked", 0)
    real_open, real_chmod = os.open, os.chmod

    def racing_open(name, flags, *args, dir_fd=None, **kwargs):
        try:
            return real_open(name, flags, *args, dir_fd=dir_fd, **kwargs)
        except PermissionError:
            if name == "locked":  # the survivor swaps the folder for a link right now
                real_chmod(tree / "locked", 0o700)
                os.rmdir(tree / "locked")
                os.symlink(victim, tree / "locked")
            raise

    def linux_chmod(path, mode, *, dir_fd=None, follow_symlinks=True):
        if not follow_symlinks:
            raise NotImplementedError("chmod: follow_symlinks unavailable on this platform")
        return real_chmod(path, mode, dir_fd=dir_fd)

    monkeypatch.setattr(workspace.os, "open", racing_open)
    monkeypatch.setattr(workspace.os, "chmod", linux_chmod)
    with pytest.raises(workspace.WorkspaceError, match="left for removal by hand"):
        workspace.remove_path(tree)
    monkeypatch.undo()
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644



def test_q_e4_3_a_session_gets_no_kernel_package_mount_point(built):
    """The rules Evolver's container mounts the kernel's packages at repo/decorum/kernel/node_modules, on a folder
    that exists only during a session. This arm's workspace holds no kernel and its container mounts no packages:
    `proposer.after_session` makes and removes nothing (no change for the guard), and the session's cleanup still
    runs once when the block ends, also when the session raised."""
    ws, _ = built
    kernel = ws.repo / "decorum" / "kernel"
    before = workspace.evidence_digest(ws)
    order = []
    with proposer.after_session(lambda: order.append("cleanup")):
        order.append("session")
        assert not kernel.exists() and workspace.changed_paths(ws) == []
    assert order == ["session", "cleanup"] and not kernel.exists()
    assert not (ws.baseline_dir / "decorum" / "kernel").exists()
    with pytest.raises(RuntimeError):
        with proposer.after_session(lambda: order.append("cleanup")):
            raise RuntimeError("the session failed")
    assert order == ["session", "cleanup", "cleanup"]
    with proposer.after_session():  # no cleanup given
        pass
    assert workspace.diff_guard(ws, before) == []
    edits.touch_outside(ws.path, "untracked", parent=ws.parent, child=ws.child)
    os.chmod(ws.repo / "decorum", 0o755)
    (kernel / "node_modules" / "yaml").mkdir(parents=True)
    (kernel / "node_modules" / "yaml" / "index.js").write_text("module.exports = 'planted';\n")
    files = {f["file"] for f in workspace.diff_guard(ws, before) if f["code"] == "outside_child"}
    assert any(f.startswith("repo/decorum/kernel") for f in files)  # a kernel folder a session made is a finding
