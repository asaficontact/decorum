"""check.sh: arguments, environment, records and output, and the positive cases (P1 05 W6.3; P1 06 Q-M6-1, Q-M6-4;
contracts/cli.md section 3). The negative cases of P1 06 section 7 are in test_gate_negative.py.

"Passes" means exit 0 with every step passed (step 11 skipped: not requested). The versions that pass are v000-base
(the fixture root) and its children: `v900-fixture` sets `member.idle: tell_manager`, and in the scripted smoke trial
(scripted turns take milliseconds) its idle notifications to the manager fall under the kernel's 60-second cap, so it
fails step 10 with notifications_dropped (test_v900_fixture_fails_smoke_on_dropped_notifications). Every test here
reaches steps 9 and 10, so it needs forum v2 (M4 stream C).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest

from gate_harness import (
    CONTRACTS,
    DYNAMIC,
    STEPS,
    Result,
    Tree,
    add_change,
    assert_passes,
    assert_static_ok,
    edit_rulebook,
    fake_git_path,
    git_calls_on,
    read_only,
    reference_hash,
    snapshot,
)

SCHEMA = json.loads((CONTRACTS / "check-result.schema.json").read_text())


def assert_well_formed(res) -> None:
    """check-result.json validates; one stdout line per record in record order; steps in the order of cli.md 3.1."""
    jsonschema.Draft202012Validator(SCHEMA).validate(res.records)
    lines = res.stdout.splitlines()
    assert len(lines) == len(res.records), res.explain()
    for line, r in zip(lines, res.records):
        expect = f"PASS {r['step']}" if r["status"] == "pass" else f"{r['status'].upper()} {r['step']}: {r['message']}"
        assert line == expect
    order = [STEPS.index(r["step"]) for r in res.records]
    assert order == sorted(order)
    assert {r["step"] for r in res.records} == set(STEPS)


def passes(res) -> None:
    assert_well_formed(res)
    assert_passes(res)


# ---- usage and environment (exit 2) ----


@pytest.mark.parametrize(
    "args",
    [
        ["{v}", "--workspace"],
        ["{v}", "--workspace", "--real-smoke", "--out", "{o}"],
        ["{v}", "--bogus", "--out", "{o}"],
        ["{v}", "--out={o}"],
        ["{v}", "--out"],
        ["--out", "{o}"],
        ["{v}", "{v}", "--out", "{o}"],
        ["{v}", "--workspace", "--workspace", "--out", "{o}"],
    ],
)
def test_usage_errors(tree: Tree, args):
    out = tree.new_out()
    argv = [a.format(v=tree.version("v000-base"), o=out) for a in args]
    r = subprocess.run([str(tree.p("decorum/evolver/check.sh")), *argv], capture_output=True, text=True, env=tree.env)
    assert r.returncode == 2, r.stderr
    assert r.stdout == ""
    assert "usage: decorum/evolver/check.sh" in r.stderr
    assert not (out / "check-result.json").exists()


def test_environment_errors(tree: Tree, tmp_path):
    v = tree.version("v900-fixture")
    out = tree.new_out()
    out.mkdir()
    # An earlier result is removed once the arguments are valid, so a run that exits 2 leaves none.
    (out / "check-result.json").write_text("[]\n")
    res = tree.check(tmp_path / "nope", out=out)
    assert res.rc == 2 and "not a directory" in res.stderr
    assert not (out / "check-result.json").exists()

    lock = tree.p("decorum/evolver/kernel.lock")
    good = lock.read_text()
    bad = json.loads(good)
    del bad["paths"]["decorum/evolver/generate.sh"]
    lock.write_text(json.dumps(bad, indent=2) + "\n")
    res = tree.check(v)
    assert res.rc == 2 and "kernel.lock" in res.stderr and "frozen format" in res.stderr, res.explain()
    lock.unlink()
    res = tree.check(v)
    assert res.rc == 2 and str(lock) in res.stderr and res.stdout == ""
    lock.write_text(good)

    ro = tmp_path / "ro-tmp"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        res = tree.check(v, env={**tree.env, "TMPDIR": str(ro)})
        assert res.rc == 2 and "TMPDIR" in res.stderr and str(ro) in res.stderr, res.explain()
    finally:
        ro.chmod(0o755)

    env = {k: val for k, val in tree.env.items() if k != "DECORUM_NODE_MODULES"}
    res = tree.check(v, env=env)
    assert res.rc == 2 and "node_modules" in res.stderr

    shutil.move(tree.version("v000-base"), tmp_path / "base-aside")
    res = tree.check(v)
    assert res.rc == 2 and "v000-base" in res.stderr
    shutil.move(tmp_path / "base-aside", tree.version("v000-base"))

    # Without --workspace the tree must be a git checkout.
    exported = tree.export(tmp_path / "exported", git_init=False)
    res = exported.check(exported.version("v900-fixture"))
    assert res.rc == 2 and "not a git checkout" in res.stderr


# ---- positive (Q-M6-1, Q-M6-4) ----


def test_root_version(tree: Tree):
    root = tree.version("v000-base")
    before = reference_hash.hash_version(root)
    listing = snapshot(root)
    res = tree.check(root)
    passes(res)
    assert res.one("kernel_hash")["message"] is None  # the lock commit is reachable: hashes and git diff both ran
    assert "test files passed" in res.one("rule_tests")["message"]
    assert reference_hash.hash_version(root) == before
    assert snapshot(root) == listing  # nothing written inside the version folder


def test_default_out_is_the_results_folder(tree: Tree):
    v = tree.child("v901-child", parent="v000-base")
    res = tree.check(v, out=None)
    assert res.rc == 0, res.explain()
    written = tree.p("decorum/evolver/results/v901-child/check-result.json")
    jsonschema.Draft202012Validator(SCHEMA).validate(json.loads(written.read_text()))
    tree.commit("the child")
    assert tree.git("status", "--porcelain").stdout == ""  # results/ is git-ignored


def test_checkout_after_the_lock_with_sibling_candidates(tree: Tree):
    """Later commits outside the hash-locked paths and two uncommitted sibling candidates fail neither step 2 nor 3."""
    tree.write("decorum/evolver/guides/README.md", "guide\n")
    tree.write("decorum/evolver/reference/hooks.md", "reference\n")
    tree.write("decorum/evolver/evaluate.sh", "#!/bin/sh\n")
    tree.write("decorum/evolver/collect.py", "# collector\n")
    tree.write("decorum/evolver/loop/later.py", "# later\n")
    tree.write("decorum/evolver/hook-requests/0001.md", "request\n")
    tree.write("base_forum/later-milestone.txt", "a later phase 1 milestone\n")
    tree.child("v100-promoted", parent="v000-base")
    tree.commit("after the lock")
    tree.child("v101-candidate", parent="v000-base")
    tree.child("v102-candidate", parent="v100-promoted")
    for name in ("v100-promoted", "v101-candidate", "v102-candidate"):
        passes(tree.check(tree.version(name)))


def test_version_folder_outside_the_versions_folder(tree: Tree, tmp_path):
    """The host's copy of a candidate with the parent's folder beside it (EA-54; cli.md 3.5). Its parent is not the
    root, so step 9 runs A and B on the spot, with no stored goldens (Q-M6-4)."""
    tree.child("v100-mid", parent="v000-base")
    tree.commit("a promoted version")
    tree.child("v901-child", parent="v100-mid")
    host = tmp_path / "host" / "c001" / "stage0"
    host.mkdir(parents=True)
    for name in ("v100-mid", "v901-child"):
        shutil.copytree(tree.version(name), host / name)
    shutil.rmtree(tree.version("v901-child"))
    # The tree's own v100-mid now differs: only the sibling copy matches the child's parent_sha256.
    tree.append("decorum/versions/v100-mid/team/tester.md", "\nchanged in the tree\n")
    res = tree.check(host / "v901-child")
    passes(res)
    # One changed frozen file fails frozen_content, naming the file.
    tree.p("decorum/versions/v100-mid/team/tester.md").write_bytes((host / "v100-mid" / "team" / "tester.md").read_bytes())
    (host / "v901-child" / "team" / "tester.md").write_text("changed\n")
    res = tree.check(host / "v901-child")
    assert [(r["code"], r["file"]) for r in res.fails("frozen_content")] == [("frozen_changed", "team/tester.md")]
    assert res.one("outside_change")["status"] == "pass"


def test_version_folder_inside_the_tree_but_outside_versions_is_not_an_outside_change(tree: Tree):
    tree.child("v901-child", parent="v000-base")
    copy = tree.p("host-copy/v901-child")
    shutil.copytree(tree.version("v901-child"), copy)
    shutil.rmtree(tree.version("v901-child"))
    passes(tree.check(copy))


def test_exported_copy_workspace(tree: Tree, tmp_path):
    tree.child("v901-child", parent="v000-base")
    tree.commit("the candidate")
    ws = tree.export(tmp_path / "ws", git_init=True)  # a fresh git init with one commit, no project history
    assert not ws.p("decorum/evolver/lock_kernel.sh").exists() and not ws.p("decorum/evolver/generate.sh").exists()
    path, log = fake_git_path(tmp_path)
    tmpdir = ws.p("scratch-tmp")  # the host sets TMPDIR to a scratch folder inside the workspace
    tmpdir.mkdir()
    env = {**ws.env, "PATH": path, "TMPDIR": str(tmpdir)}
    res = ws.check(ws.version("v901-child"), "--workspace", env=env)
    assert_well_formed(res)
    assert_passes(res, workspace=True)
    # Step 2 ran no git command, and no git command touched the tree (the trials' repositories lie under $TMPDIR).
    assert git_calls_on(log, ws.root, (tmpdir,)) == []
    assert "hashes only" in res.one("kernel_hash")["message"]
    assert res.one("frozen_content")["status"] == "pass"
    assert list(tmpdir.iterdir()) == []  # the gate's scratch folder is removed


def test_read_only_tree_both_modes(tree: Tree, tmp_path):
    tree.child("v901-child", parent="v000-base")
    tree.commit("the candidate")
    ws = tree.export(tmp_path / "ws", git_init=True)
    for t, flags in ((tree, ()), (ws, ("--workspace",))):
        with read_only(t.root):
            before = snapshot(t.root)
            res = t.check(t.version("v901-child"), *flags)
            after = snapshot(t.root)
        assert_passes(res, workspace=bool(flags))
        assert after == before
        assert not (t.root / ".git" / "index.lock").exists()


def test_two_runs_at_once(tree: Tree):
    tree.child("v901-child", parent="v000-base")
    runs = []
    for name in ("v000-base", "v901-child"):
        out = tree.new_out()
        p = subprocess.Popen([str(tree.p("decorum/evolver/check.sh")), str(tree.version(name)), "--out", str(out)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=tree.env)
        runs.append((p, out))
    for p, out in runs:
        stdout, stderr = p.communicate(timeout=600)
        passes(Result(p.returncode, stdout, stderr, out, json.loads((out / "check-result.json").read_text())))


def test_added_rule_with_a_no_op_default_passes(tree: Tree):
    """Q-M6-4: a version that adds a rule whose default is a no-op passes (steps 8 and 9 included); here the worked
    example's task.verify, at its default `off`."""
    v = tree.child("v901-verify", parent="v000-base")
    for f in ("task.verify.ts", "task.verify.test.ts"):
        shutil.copy2(tree.version("v900-fixture") / "rules" / f, v / "rules" / f)
    add_change(v, "rule", "task.verify")
    edit_rulebook(v, "task.verify", "\"off\"")
    res = tree.check(v)
    passes(res)
    assert "task.verify:" in res.one("default_check")["message"]
    assert "added at their defaults: task.verify" in res.one("base_equivalence")["message"]


def test_v900_fixture_fails_smoke_on_dropped_notifications(tree: Tree):
    """v900-fixture passes steps 1 to 9 (it adds task.verify with a no-op default, Q-M6-4) and fails step 10: under its
    `member.idle: tell_manager` the smoke members' refused closes become idle turns, and the second notification to the
    manager within 60 s of trial time is dropped by the cap (P1 06 section 7, notifications_dropped)."""
    res = tree.check(tree.version("v900-fixture"))
    assert res.rc == 1, res.explain()
    assert_well_formed(res)
    assert_static_ok(res)
    for step in ("rule_tests", "default_check", "base_equivalence"):
        assert res.one(step)["status"] == "pass", res.explain()
    smoke = res.fails("smoke")
    assert [r["code"] for r in smoke] == ["notifications_dropped"], res.explain()
    assert smoke[0]["key"] == "member.idle"
