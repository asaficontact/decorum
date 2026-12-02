"""E4 workspace tests: Q-E4-1 (layout, EA-7, EA-31, EA-43, EA-47, EA-54) and Q-E4-3 (diff guard, EA-32 d e, EA-44)
(07-test-plan.md section 3, E4), for the prompt surface (docs/PRDs/evolver-prompt/PLAN.md 4.2): the clone's own
guides, no check.sh or rule reference pages, behaviour.py beside render_session.py, the run's base by its manifest
name. Free: no network, no key, no Docker."""

from __future__ import annotations

import dataclasses
import json
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from fixtures.e4 import edits, support
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from loop import hashes, proposer, workspace

ABSENT = {"loop", "evaluate.sh", "collect.py", "lock_kernel.sh", "generate.sh", "hook-requests",
          "splits", "runs", "results", "base_forum", "host", "finalists", "config.yaml", "state.json",
          "spend.json", "task_classes.json", ".env", *support.FORBIDDEN_NAMES, "v001-r0", "v002-r0",
          "check.sh", "reference", "hooks.md"}
PROMPT_GUIDES = "decorum/evolver_prompt/guides"


def prompt_source(tmp: Path) -> support.Source:
    """`support.make_source` plus the clone's guides (`paths.GUIDES_REL`): a commit holding them is the guides
    commit, and a later commit changes them again (a guide fixed after init must not reach a workspace, EA-43)."""
    src = support.make_source(tmp)

    def commit(message: str) -> str:
        support.git(src.path, "add", PROMPT_GUIDES)
        support.git(src.path, "commit", "-q", "-m", message)
        return support.git(src.path, "rev-parse", "HEAD")

    guides = src.path / PROMPT_GUIDES
    guides.mkdir(parents=True, exist_ok=True)
    (guides / "README.md").write_text("prompt guides at the guides commit\n")
    (guides / "01-how-a-lead-trial-runs.md").write_text("how a lead trial runs\n")
    at_guides = commit("prompt guides")
    (guides / "README.md").write_text("a prompt guide fixed after init\n")
    commit("prompt guides after init")
    return dataclasses.replace(src, guides_commit=at_guides, history=[*src.history, at_guides])


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> support.Source:
    return prompt_source(tmp_path_factory.mktemp("source"))


@pytest.fixture
def built(tmp_path, source):
    ws, _, run = support.build(tmp_path, source=source)
    yield ws, run
    workspace.remove(ws)


def _all_entries(root: Path) -> list[Path]:
    return [Path(d) / n for d, dirs, files in os.walk(root) for n in dirs + files]


def _launch(tmp_path: Path, level: str = "host_user") -> proposer.Launch:
    trial = tmp_path / "trial.env"
    trial.write_text("MOONSHOT_API_KEY=sk-trial-value\n")
    return proposer.Launch(level=level, log=tmp_path / "host" / "session-1.jsonl", phase="rounds",
                           node_modules=tmp_path / "node_modules", trial_env_file=trial)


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
    # the run's base is c000's version, copied under its manifest name (here the contract fixture's v000-base)
    assert sorted(p.name for p in ws.versions.iterdir()) == ["v000-base", support.CHILD, support.PARENT]
    assert json.loads((ws.child_dir / "manifest.json").read_text())["parent"] == support.PARENT
    evolver = ws.repo / "decorum" / "evolver"
    assert sorted(p.name for p in evolver.iterdir()) == ["contracts", "kernel.lock", "new_version.sh"]
    assert sorted(p.name for p in (ws.repo / "decorum" / "evolver_prompt").iterdir()) == ["guides"]
    assert (ws.repo / PROMPT_GUIDES / "README.md").is_file()
    assert not os.access(evolver / "kernel.lock", os.W_OK)
    for folder in ("decorum/kernel", "decorum/prompts"):  # whole and readable, as at the lock commit
        tracked = support.git(source.path, "ls-tree", "-r", "--name-only", source.lock_commit, folder).split("\n")
        present = sorted(str(p.relative_to(ws.repo)) for p in (ws.repo / folder).rglob("*") if p.is_file())
        assert present == sorted(tracked)
        assert all(os.access(ws.repo / f, os.R_OK) for f in tracked)
    engine = (ws.repo / "decorum/kernel/src/engine.ts").read_text()
    assert engine == support.git(source.path, "show", f"{source.lock_commit}:decorum/kernel/src/engine.ts") + "\n"


def test_q_e4_1_guides_are_taken_at_the_guides_commit(built, source):
    ws, _ = built
    readme = (ws.repo / PROMPT_GUIDES / "README.md").read_text()
    assert readme == support.git(source.path, "show", f"{source.guides_commit}:{PROMPT_GUIDES}/README.md") + "\n"
    assert readme == "prompt guides at the guides commit\n" and "after init" not in readme
    assert not (ws.repo / "decorum/evolver/guides").exists() and not (ws.repo / "decorum/evolver/reference").exists()


def test_q_e4_1_nothing_forbidden_anywhere(built):
    ws, _ = built
    names = {p.name for p in _all_entries(ws.path)}
    assert not names & ABSENT, names & ABSENT
    assert not (ws.repo / "README.md").exists() and not (ws.repo / "decorum/evolver/README.md").exists()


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
            (ws.repo / "decorum" / "kernel" / "new.ts").write_text("x")
        with pytest.raises(PermissionError):
            (ws.evidence / "history.md").write_text("x")
    for d in ws.writable:
        (d / "probe").write_text("writable")


def test_q_e4_1_the_editable_files_are_lead_md_and_the_manifest(built):
    """The prompt surface: the child's editable files are playbook/lead.md and manifest.json; the proposer has no
    gate to run (no check.sh in the workspace)."""
    ws, _ = built
    assert workspace.EDITABLE == ("playbook/lead.md", "manifest.json")
    assert workspace.editable_paths(ws) == (f"decorum/versions/{support.CHILD}/playbook/lead.md",
                                            f"decorum/versions/{support.CHILD}/manifest.json")
    assert not list(ws.path.rglob("check.sh")) and not hasattr(workspace, "workspace_gate_argv")
    (ws.child_dir / "playbook" / "lead.md").write_text("# Lead\nRerun the tests before you finish.\n")
    assert workspace.changed_paths(ws) == [f"decorum/versions/{support.CHILD}/playbook/lead.md"]


def test_q_e4_1_the_base_version_comes_from_the_configuration(tmp_path):
    """The root of a run: `eval.base_version` (relative to the tree, or absolute), by default the clone's
    v001-lead-base, which exists, names v000-base as its parent and holds playbook/lead.md."""
    default = workspace.base_version_dir()
    assert default == workspace.paths.TREE / "decorum/evolver_prompt/versions/v001-lead-base"
    manifest = json.loads((default / "manifest.json").read_text())
    assert (manifest["name"], manifest["parent"]) == ("v001-lead-base", "v000-base")
    assert manifest["changes"] == [{**manifest["changes"][0], "component": "prompt", "key": "playbook/lead.md"}]
    assert (default / "playbook" / "lead.md").is_file()
    assert hashes.hash_version(workspace.paths.TREE / "decorum/versions/v000-base") == manifest["parent_sha256"]
    assert workspace.base_version_dir({"eval": {"base_version": "x/v002-other"}}, tmp_path) == tmp_path / "x/v002-other"
    assert workspace.base_version_dir({"eval": {"base_version": str(tmp_path / "abs")}}) == tmp_path / "abs"
    assert workspace.base_version_dir({"eval": {}}, tmp_path) == tmp_path / workspace.BASE_VERSION_REL


def test_q_e4_1_the_base_is_copied_under_its_manifest_name(tmp_path, source):
    """A run whose c000 is v001-lead-base: a child of a later parent sees the base beside it under that name."""
    run = support.make_run(tmp_path)
    base = run.finished[0] / "version"
    manifest = json.loads((base / "manifest.json").read_text())
    (base / "manifest.json").write_text(json.dumps({**manifest, "name": "v001-lead-base"}))
    ws, _, _ = support.build(tmp_path, source=source, run=run)
    assert sorted(p.name for p in ws.versions.iterdir()) == sorted([support.CHILD, "v001-lead-base", support.PARENT])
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
    (run.finished[1] / "tasks/alpha/attempt-1/trial.md").write_text(f"see {source.path}/decorum/evolver_prompt/runs\n")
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
    (ws.child_dir / "playbook" / "lead.md").write_text("# Lead\nBefore you finish, rerun the tests.\n")
    manifest = json.loads((ws.child_dir / "manifest.json").read_text())
    (ws.child_dir / "manifest.json").write_text(json.dumps({**manifest, "summary": "s"}))
    assert workspace.changed_paths(ws) == [f"decorum/versions/{support.CHILD}/manifest.json",
                                           f"decorum/versions/{support.CHILD}/playbook/lead.md"]
    assert workspace.diff_guard(ws, before) == []  # a change elsewhere in the child is stage 0's to reject
    h = workspace.snapshot(ws, tmp_path / "snap")
    assert h == hashes.hash_version(tmp_path / "snap") != ws.parent_sha256
    assert (tmp_path / "snap" / "playbook" / "lead.md").read_text().startswith("# Lead")
    diff = workspace.workspace_diff(ws)
    assert "+Before you finish, rerun the tests." in diff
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
    (ws.child_dir / "rules" / "leak.ts").symlink_to(secret)
    (ws.out / "proposal.md").symlink_to(secret)
    findings = workspace.diff_guard(ws, before)
    assert {f["file"] for f in findings if f["code"] == "outside_child"} >= {
        f"repo/decorum/versions/{ws.child}/rules/leak.ts", "out/proposal.md"}
    workspace.snapshot(ws, tmp_path / "snap")
    assert not (tmp_path / "snap" / "rules" / "leak.ts").exists()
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
    support.git(ws.repo, "update-index", "--assume-unchanged", "decorum/kernel/src/api.ts")
    support.git(ws.repo, "update-index", "--skip-worktree", "decorum/prompts/manager.md")
    with open(ws.repo / ".git" / "config", "a") as f:
        f.write("[core]\n\tworktree = /nonexistent\n\tfsmonitor = touch /tmp/decorum-e4-fsmonitor-ran\n")
    edits.touch_outside(ws.path, "tracked", parent=ws.parent, child=ws.child)
    _unlock(ws.repo / "decorum/prompts/manager.md")
    (ws.repo / "decorum/prompts/manager.md").write_text("changed\n")
    files = {f["file"] for f in workspace.diff_guard(ws, before)}
    assert {"repo/decorum/kernel/src/api.ts", "repo/decorum/prompts/manager.md"} <= files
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
    rule = ws.child_dir / "rules" / "task.verify.ts"
    os.chmod(rule, 0o4755)
    workspace.snapshot(ws, tmp_path / "snap")
    assert not os.stat(tmp_path / "snap" / "rules" / "task.verify.ts").st_mode & (stat.S_ISUID | 0o111)


def test_q_e4_3_a_child_that_cannot_be_hashed_gives_no_hash_not_a_crash(built, tmp_path, monkeypatch):
    ws, _ = built

    def refuse(_folder):
        raise ValueError("two names equal after NFC normalisation")  # as the reference hash refuses such a folder

    monkeypatch.setattr(workspace.hashes, "hash_version", refuse)
    assert workspace.snapshot(ws, tmp_path / "snap") is None
    assert (tmp_path / "snap" / "rulebook.yaml").is_file()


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
    assert "repo/decorum/kernel/src/api.ts" in files
    assert "api.ts" in workspace.workspace_diff(ws)
    workspace.snapshot(ws, tmp_path / "snap")
    assert not marker.exists()


def test_q_e4_3_nested_git_names_are_findings_never_followed_or_snapshotted(built, tmp_path):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    rules = ws.child_dir / "rules"
    (rules / "x" / ".git").mkdir(parents=True)
    (rules / "x" / ".git" / "config").write_text("[core]\n\tfsmonitor = touch /tmp/decorum-e4-nested-ran\n")
    os.mkfifo(rules / "x" / ".git" / "HEAD")  # a host that opened it would hang
    (rules / "x" / "evil.md").write_text("carried by the nested repository\n")
    (rules / "y").mkdir()
    (rules / "y" / ".git").write_text(f"gitdir: {Path.home()}\n")
    (rules / ".GIT ").mkdir()
    (rules / "git~1").write_text("8.3 alias\n")
    subprocess.run(["git", "init", "-q", str(rules / "z")], check=True, capture_output=True,
                   env={"PATH": os.environ["PATH"], "HOME": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    findings = workspace.diff_guard(ws, before)
    nested = {f["file"] for f in findings if "git" in f["message"]}
    child = f"repo/decorum/versions/{ws.child}/rules"
    assert nested == {f"{child}/x/.git", f"{child}/y/.git", f"{child}/.GIT ", f"{child}/git~1", f"{child}/z/.git"}
    assert len([f for f in findings if "git" in f["message"]]) == 5  # one per repository, not per file in it
    assert f"{child}/x/.git/HEAD" in {f["file"] for f in findings}  # the pipe is a special file
    workspace.snapshot(ws, tmp_path / "snap")
    names = {p.name for p in (tmp_path / "snap").rglob("*")}
    assert not names & {".git", ".GIT ", "git~1"} and "evil.md" in names
    assert not Path("/tmp/decorum-e4-nested-ran").exists()


def test_q_e4_3_tree_attributes_do_not_obfuscate_workspace_diff(built):
    ws, _ = built
    (ws.child_dir / ".gitattributes").write_text("* binary\n*.ts working-tree-encoding=UTF-16\n")
    (ws.child_dir / "rules" / "task.verify.ts").write_text("export default { visible: true };\n")
    diff = workspace.workspace_diff(ws)
    assert "+export default { visible: true };" in diff and "+* binary" in diff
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
    (ws.child_dir / "rules" / "task.verify.ts").write_text("export default {};\n")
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
    monkeypatch.setattr(workspace, "MAX_CHILD_ENTRIES", 5)
    assert workspace.snapshot(ws, tmp_path / "snap") is None  # no hash: stage 0 rejects the version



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
    _deep(ws.child_dir / "rules", 700)  # 2,100 characters below the child: past PATH_MAX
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
    (ws.child_dir / "rules" / "node_modules" / "pkg").mkdir(parents=True)
    (ws.child_dir / "rules" / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n")
    child = f"repo/decorum/versions/{ws.child}"
    extra = {(f["step"], f["code"], f["file"]) for f in workspace.diff_guard(ws, before)}
    assert extra == {("G0.4", "forbidden_file", f"{child}/notes.txt"),
                     ("G0.4", "forbidden_file", f"{child}/rules/node_modules")}
    h = workspace.snapshot(ws, tmp_path / "snap")
    assert h == ws.parent_sha256  # the hash never covered them, and now the archive does not hold them either
    snap = tmp_path / "snap"
    assert not (snap / "notes.txt").exists() and not (snap / "rules" / "node_modules").exists()


def test_q_e4_3_folders_count_toward_the_child_limit(built, tmp_path, monkeypatch):
    ws, _ = built
    for i in range(30):
        (ws.child_dir / "rules" / f"d{i}").mkdir()
    monkeypatch.setattr(workspace, "MAX_CHILD_ENTRIES", 70)  # the child holds about 50 files before
    assert workspace.snapshot(ws, tmp_path / "snap") is None


def test_q_e4_3_names_with_line_breaks_are_refused_and_not_shown(built):
    ws, _ = built
    before = workspace.evidence_digest(ws)
    (ws.child_dir / "rules" / "x\n+++ b-forged.ts\n@@ -0,0 +1 @@").write_text("forged\n")
    findings = workspace.diff_guard(ws, before)
    assert [(f["code"], f["step"]) for f in findings] == [("forbidden_file", "G0.4")]
    assert "\n" not in findings[0]["file"]
    diff = workspace.workspace_diff(ws)
    assert "forged.ts" not in diff and "control character" in diff


def test_q_e4_3_workspace_diff_bounds_its_work(built, monkeypatch):
    ws, _ = built
    lines = [f"line {i}\n" for i in range(3000)]
    (ws.child_dir / "rules" / "big.ts").write_text("".join(lines))
    (ws.child_dir / "rules" / "task.verify.ts").write_text("".join(reversed(lines)))
    t0 = time.monotonic()
    diff = workspace.workspace_diff(ws)
    assert time.monotonic() - t0 < 5 and diff.count("# changed, not shown") == 2
    for i in range(10):
        (ws.child_dir / "rules" / f"r{i}.ts").write_text("export default {};\n")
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
    rules = run.finished[1] / "version" / "rules"
    (rules / ".gitattributes").write_text("* working-tree-encoding=UTF-16 filter=x\n")
    ws, _, _ = support.build(tmp_path, source=source, run=run)
    blob = support.git(ws.repo, "cat-file", "-p", f"HEAD:decorum/versions/{ws.parent}/rules/task.verify.ts")
    assert blob + "\n" == (rules / "task.verify.ts").read_text()  # stored as it is, no encoding applied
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



def test_q_e4_3_the_kernel_package_mount_point_exists_only_during_a_session_and_no_candidate_may_touch_it(built):
    """The container mounts the kernel's packages read-only at repo/decorum/kernel/node_modules. check.sh runs the
    tree's main.ts whenever that path is a folder, so the workspace and the baseline have none at rest; the mount
    point exists only inside `proposer.kernel_mount_point` and is removed afterwards while empty (no change for the
    guard). Anything a session writes under it is kept and reported as a change outside the child."""
    from loop import proposer
    ws, _ = built
    mount = ws.repo / "decorum" / "kernel" / "node_modules"
    assert not mount.exists() and not (ws.baseline_dir / "decorum" / "kernel" / "node_modules").exists()
    before = workspace.evidence_digest(ws)
    with proposer.kernel_mount_point(ws):
        assert mount.is_dir() and not any(mount.iterdir())
    assert not mount.exists()
    assert workspace.diff_guard(ws, before) == []
    # the container's cleanup runs before the removal (a live mount cannot be removed), and a moment of "busy"
    # while the mount is released is waited out
    order, real_rmdir, busy = [], Path.rmdir, [2]

    def rmdir(self):
        if self == mount and busy[0]:
            busy[0] -= 1
            order.append("busy")
            raise OSError(16, "Resource busy")
        order.append("rmdir")
        return real_rmdir(self)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "rmdir", rmdir)
        mp.setattr(proposer.time, "sleep", lambda s: None)
        with proposer.kernel_mount_point(ws, before_removal=lambda: order.append("cleanup")):
            pass
    assert order == ["cleanup", "busy", "busy", "rmdir"] and not mount.exists()
    assert workspace.diff_guard(ws, before) == []
    with proposer.kernel_mount_point(ws):
        os.chmod(mount, 0o755)
        (mount / "yaml").mkdir()
        (mount / "yaml" / "index.js").write_text("module.exports = 'planted';\n")
    assert mount.is_dir()  # not empty: kept for the guard
    files = {f["file"] for f in workspace.diff_guard(ws, before) if f["code"] == "outside_child"}
    assert any(f.startswith("repo/decorum/kernel/node_modules") for f in files)
