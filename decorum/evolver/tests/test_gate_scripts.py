"""new_version.sh, lock_kernel.sh and generate.sh (P1 05 W6.1; P1 06 Q-M6-6; contracts/cli.md section 2, layouts.md 5)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jsonschema
import pytest

from gate_harness import (
    CONTRACTS,
    GENERATE_MESSAGE,
    LOCKED_PATHS,
    PENDING_FAILS,
    ROOT_FROZEN_COPY,
    SOURCE_ROOT,
    STATIC,
    Tree,
    fake_git_path,
    reference_hash,
)


def lock_schema() -> dict:
    """The `json kernel-lock-schema` block of layouts.md section 5."""
    text = (CONTRACTS / "layouts.md").read_text()
    blocks = re.findall(r"^```json kernel-lock-schema[ \t]*\n(.*?)^```[ \t]*$", text, flags=re.M | re.S)
    assert len(blocks) == 1
    return json.loads(blocks[0])


def assert_static_ok_until_m4(res, *, workspace: bool = False) -> None:
    """Every implemented static step passed; the only failures are the not-yet-implemented parts."""
    for step in STATIC:
        recs = res.step(step)
        if step == "outside_change" and workspace:
            assert [(r["status"], r["code"]) for r in recs] == [("skip", "workspace")], res.explain()
        elif step in PENDING_FAILS:
            assert recs and all(r["status"] == "fail" and r["code"] == "not_implemented" for r in recs), (step, recs, res.explain())
        else:
            assert [r["status"] for r in recs] == ["pass"], (step, recs, res.explain())


# ---- generate.sh ----


def test_generate_is_the_deferred_stub():
    r = subprocess.run([str(SOURCE_ROOT / "decorum/evolver/generate.sh")], capture_output=True, text=True)
    assert r.returncode == 2
    assert r.stdout == ""
    assert r.stderr.strip() == GENERATE_MESSAGE


# ---- lock_kernel.sh ----


def test_lock_kernel_writes_the_frozen_format(tree: Tree):
    lock = tree.lock()
    jsonschema.Draft202012Validator(lock_schema()).validate(lock)
    text = tree.p("decorum/evolver/kernel.lock").read_text()
    assert text == json.dumps(lock, indent=2) + "\n"
    assert list(lock) == ["schema_version", "api_version", "kernel_sha256", "commit", "locked_at", "paths"]
    assert list(lock["paths"]) == LOCKED_PATHS
    for p in LOCKED_PATHS:
        assert lock["paths"][p] == reference_hash.hash_tree(tree.p(p)), p
    assert lock["kernel_sha256"] == reference_hash.hash_kernel(tree.p("decorum"))
    assert lock["api_version"] == 1
    # The lock was taken at the commit before the one that added kernel.lock.
    assert lock["commit"] == tree.git("rev-parse", "HEAD~1").stdout.strip()
    # The root's frozen copy is v000-base's rulebook.yaml, playbook/ and team/.
    copy, base = tree.p(ROOT_FROZEN_COPY), tree.version("v000-base")
    for entry in ("rulebook.yaml", "playbook", "team"):
        assert reference_hash.hash_tree(copy / entry) == reference_hash.hash_tree(base / entry), entry


def test_lock_kernel_relock_is_reproducible_and_keeps_pinned_goldens(tree: Tree):
    pinned = tree.p("decorum/kernel/test/golden/PINNED")
    before = {f: hashlib.sha256((pinned.parent / f).read_bytes()).hexdigest() for _, f in
              (line.split() for line in pinned.read_text().splitlines() if line and not line.startswith("#"))}
    old = tree.lock()
    r = tree.lock_kernel()
    assert r.returncode == 0, r.stderr
    assert "WARNING" in r.stderr  # the test-tree overrides announce themselves
    new = tree.lock()
    assert {k: v for k, v in new.items() if k not in ("commit", "locked_at")} == {k: v for k, v in old.items() if k not in ("commit", "locked_at")}
    assert new["commit"] == tree.git("rev-parse", "HEAD").stdout.strip()
    for f, sha in before.items():
        assert hashlib.sha256((pinned.parent / f).read_bytes()).hexdigest() == sha, f


def test_lock_kernel_refuses_when_a_kernel_test_fails(tree: Tree):
    before = tree.p("decorum/evolver/kernel.lock").read_bytes()
    r = tree.lock_kernel(overrides={"LOCK_KERNEL_TEST_CMD": "false"})
    assert r.returncode == 1
    assert "kernel tests failed" in r.stderr
    assert tree.p("decorum/evolver/kernel.lock").read_bytes() == before


def test_lock_kernel_refuses_untracked_and_uncommitted_files(tree: Tree):
    before = tree.p("decorum/evolver/kernel.lock").read_bytes()
    tree.write("decorum/kernel/src/stray.ts", "// not tracked\n")
    r = tree.lock_kernel()
    assert r.returncode == 1 and "decorum/kernel/src/stray.ts" in r.stderr, r.stderr
    tree.p("decorum/kernel/src/stray.ts").unlink()
    tree.append("decorum/evolver/contracts/CHANGELOG.md", "\nuncommitted\n")
    r = tree.lock_kernel()
    assert r.returncode == 1 and "decorum/evolver/contracts/CHANGELOG.md" in r.stderr, r.stderr
    assert tree.p("decorum/evolver/kernel.lock").read_bytes() == before


def test_lock_kernel_corpus_regeneration_is_not_available_yet(tree: Tree):
    """Without the test-tree override the real regeneration runs, and the corpus recorder (W6.2) does not exist yet."""
    r = tree.lock_kernel(overrides={"LOCK_KERNEL_REGENERATE": "1", "LOCK_KERNEL_TEST_CMD": "true"})
    # The corpus step refuses before the (slow) golden re-recording starts; no lock is written.
    assert r.returncode == 1, r.stderr
    assert "corpus recorder" in r.stderr and "no lock written" in r.stderr


def test_lock_kernel_environment_errors(tree: Tree, tmp_path):
    r = tree.lock_kernel("--bogus")
    assert r.returncode == 2
    tree.p("decorum/evolver/generate.sh").unlink()
    r = tree.lock_kernel()
    assert r.returncode == 2 and "decorum/evolver/generate.sh" in r.stderr
    # Not a git checkout: the exported copy (with the tooling put back) cannot be locked.
    exported = tree.export(tmp_path / "exported", git_init=False)
    for tool in ("lock_kernel.sh", "generate.sh"):
        src = SOURCE_ROOT / "decorum/evolver" / tool
        (exported.root / "decorum/evolver" / tool).write_bytes(src.read_bytes())
        (exported.root / "decorum/evolver" / tool).chmod(0o755)
    r = exported.lock_kernel()
    assert r.returncode == 2 and "not a git checkout" in r.stderr


# ---- new_version.sh ----


def versions_listing(tree: Tree) -> list[str]:
    return sorted(p.name for p in tree.p("decorum/versions").iterdir())


def test_new_version_by_name(tree: Tree):
    r = tree.new_version("v000-base", "v001-example")
    assert r.returncode == 0, r.stderr
    child = tree.version("v001-example")
    assert r.stdout == f"{child.resolve()}\n"
    parent = tree.version("v000-base")
    m, pm = tree.manifest(child), tree.manifest(parent)
    assert m["name"] == "v001-example"
    assert m["parent"] == "v000-base"
    assert m["parent_sha256"] == reference_hash.hash_version(parent)
    assert m["changes"] == [] and m["scores"] == []
    assert m["kernel_sha256"] == tree.lock()["kernel_sha256"]
    assert m["api_version"] == pm["api_version"] and m["summary"] == pm["summary"]
    assert list(m) == list(pm)
    created = datetime.strptime(m["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert abs(datetime.now(timezone.utc) - created) < timedelta(minutes=5)
    assert sorted(p.name for p in child.iterdir()) == ["manifest.json", "playbook", "rulebook.yaml", "rules", "team"]
    assert reference_hash.hash_version(child) == reference_hash.hash_version(parent)
    assert not [p for p in tree.p("decorum/versions").iterdir() if p.name.startswith(".")]
    # The new folder passes the gate's implemented steps unchanged (Q-M6-6).
    res = tree.check(child)
    assert res.rc == 1, res.explain()  # the not-yet-implemented steps fail until M4
    assert_static_ok_until_m4(res)


def test_new_version_parent_as_a_path(tree: Tree):
    r = tree.new_version(str(tree.version("v900-fixture")), "c-hand")
    assert r.returncode == 0, r.stderr
    m = tree.manifest("c-hand")
    assert m["parent"] == "v900-fixture"
    assert m["parent_sha256"] == reference_hash.hash_version(tree.version("v900-fixture"))
    # A relative path containing a slash is a path too, resolved against the working directory.
    r = tree.new_version("./v900-fixture", "v002-relative", cwd=tree.p("decorum/versions"))
    assert r.returncode == 0, r.stderr
    assert tree.manifest("v002-relative")["parent"] == "v900-fixture"


def test_new_version_into_an_exported_copy(tree: Tree, tmp_path):
    ws = tree.export(tmp_path / "ws", git_init=False)  # no git history at all
    path, log = fake_git_path(tmp_path)
    env = {**ws.env, "PATH": path}
    r = ws.new_version("v900-fixture", "v901-child", "--dest", str(ws.p("decorum/versions")), env=env)
    assert r.returncode == 0, r.stderr
    assert log.read_text() == ""
    res = ws.check(ws.version("v901-child"), "--workspace", env=env)
    assert_static_ok_until_m4(res, workspace=True)
    assert log.read_text() == ""


@pytest.mark.parametrize(
    "args",
    [
        ["v000-base", "V001-upper"],
        ["v000-base", "v1-short"],
        ["v000-base", "c000"],
        ["v000-base", "v001-bad_name"],
        ["v000-base"],
        ["v000-base", "v001-a", "extra"],
        ["v000-base", "v001-a", "--bogus"],
        ["v000-base", "v001-a", "--dest"],
        ["v000-base", "v001-a", "--dest=decorum/versions"],
        ["v000-base", "v001-a", "--dest", "{root}/decorum/evolver"],
        ["v000-base", "v001-a", "--dest", "{root}/decorum/versions", "--dest", "{root}/decorum/versions"],
    ],
)
def test_new_version_usage_errors(tree: Tree, args):
    before = versions_listing(tree)
    r = tree.new_version(*[a.format(root=tree.root) for a in args])
    assert r.returncode == 1, (r.returncode, r.stderr)
    assert r.stdout == ""
    assert versions_listing(tree) == before


def test_new_version_dest_must_be_beside_a_kernel(tree: Tree, tmp_path):
    lone = tmp_path / "x" / "decorum" / "versions"
    lone.mkdir(parents=True)
    r = tree.new_version("v000-base", "v001-a", "--dest", str(lone))
    assert r.returncode == 1 and list(lone.iterdir()) == []


def test_new_version_failures_leave_nothing(tree: Tree):
    before = versions_listing(tree)
    for args in (["v777-missing", "v001-a"], ["v000-base", "v900-fixture"]):
        r = tree.new_version(*args)
        assert r.returncode == 2, (args, r.stderr)
        assert versions_listing(tree) == before
    # A parent that lacks a V-1 entry.
    child = tree.child("v001-parent")
    (child / "team").rename(tree.scratch / "team-aside")
    before = versions_listing(tree)
    r = tree.new_version("v001-parent", "v002-a")
    assert r.returncode == 2 and "team" in r.stderr
    assert versions_listing(tree) == before
    # kernel.lock missing.
    tree.p("decorum/evolver/kernel.lock").unlink()
    r = tree.new_version("v000-base", "v003-a")
    assert r.returncode == 2 and "kernel.lock" in r.stderr
    assert versions_listing(tree) == before


def test_hash_commands_print_one_line(tree: Tree):
    for args in (["kernel"], ["version", str(tree.version("v000-base"))], ["tree", str(tree.p("decorum/prompts"))]):
        r = subprocess.run(["node", str(tree.p("decorum/kernel/src/main.ts")), "hash", *args], capture_output=True, text=True, env=tree.env)
        assert r.returncode == 0 and re.fullmatch(r"[0-9a-f]{64}\n", r.stdout), (args, r.stdout, r.stderr)
