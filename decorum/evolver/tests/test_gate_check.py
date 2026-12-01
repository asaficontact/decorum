"""check.sh: arguments, environment, records and output, and the positive cases (P1 05 W6.3; P1 06 Q-M6-1;
contracts/cli.md section 3). The negative cases of P1 06 section 7 are in test_gate_negative.py.

Until M4 the gate cannot pass: the steps that need the M4 kernel record `fail` with code `not_implemented`
(gate_harness.PENDING_FAILS), so "passes" below means: every implemented step passed and the only failures are those.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest

from gate_harness import CONTRACTS, DYNAMIC, PENDING_FAILS, STEPS, Result, Tree, fake_git_path, read_only, reference_hash, snapshot
from test_gate_scripts import assert_static_ok_until_m4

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


def assert_until_m4(res, *, workspace: bool = False, real_smoke: bool = False) -> None:
    assert res.rc == 1, res.explain()
    assert_well_formed(res)
    assert_static_ok_until_m4(res, workspace=workspace)
    for step in DYNAMIC:
        r = res.one(step)
        want = "not_requested" if step == "real_smoke" and not real_smoke else "static_failed"
        assert (r["status"], r["code"], r["seconds"]) == ("skip", want, 0), r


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


# ---- positive (Q-M6-1) ----


def test_root_version(tree: Tree):
    root = tree.version("v000-base")
    before = reference_hash.hash_version(root)
    listing = snapshot(root)
    res = tree.check(root)
    assert_until_m4(res)
    assert res.one("kernel_hash")["message"] is None  # the lock commit is reachable: hashes and git diff both ran
    assert reference_hash.hash_version(root) == before
    assert snapshot(root) == listing  # nothing written inside the version folder


def test_default_out_is_the_results_folder(tree: Tree):
    res = tree.check(tree.version("v900-fixture"), out=None)
    assert res.rc == 1
    written = tree.p("decorum/evolver/results/v900-fixture/check-result.json")
    jsonschema.Draft202012Validator(SCHEMA).validate(json.loads(written.read_text()))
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
    tree.child("v100-promoted")
    tree.commit("after the lock")
    tree.child("v101-candidate")
    tree.child("v102-candidate", parent="v100-promoted")
    for name in ("v900-fixture", "v101-candidate", "v102-candidate"):
        res = tree.check(tree.version(name))
        assert_until_m4(res)


def test_version_folder_outside_the_versions_folder(tree: Tree, tmp_path):
    """The host's copy of a candidate with the parent's folder beside it (EA-54; cli.md 3.5)."""
    tree.child("v901-child")
    host = tmp_path / "host" / "c001" / "stage0"
    host.mkdir(parents=True)
    for name in ("v900-fixture", "v901-child"):
        shutil.copytree(tree.version(name), host / name)
    shutil.rmtree(tree.version("v901-child"))
    # The tree's own v900-fixture now differs: only the sibling copy matches the child's parent_sha256.
    tree.append("decorum/versions/v900-fixture/team/tester.md", "\nchanged in the tree\n")
    res = tree.check(host / "v901-child")
    assert_until_m4(res)
    # One changed frozen file fails frozen_content, naming the file.
    tree.p("decorum/versions/v900-fixture/team/tester.md").write_bytes(
        (host / "v900-fixture" / "team" / "tester.md").read_bytes())
    (host / "v901-child" / "team" / "tester.md").write_text("changed\n")
    res = tree.check(host / "v901-child")
    assert [(r["code"], r["file"]) for r in res.fails("frozen_content")] == [("frozen_changed", "team/tester.md")]
    assert res.one("outside_change")["status"] == "pass"


def test_version_folder_inside_the_tree_but_outside_versions_is_not_an_outside_change(tree: Tree):
    tree.child("v901-child")
    copy = tree.p("host-copy/v901-child")
    shutil.copytree(tree.version("v901-child"), copy)
    shutil.rmtree(tree.version("v901-child"))
    res = tree.check(copy)
    assert_until_m4(res)


def test_exported_copy_workspace(tree: Tree, tmp_path):
    ws = tree.export(tmp_path / "ws", git_init=True)  # a fresh git init with one commit, no project history
    assert not ws.p("decorum/evolver/lock_kernel.sh").exists() and not ws.p("decorum/evolver/generate.sh").exists()
    path, log = fake_git_path(tmp_path)
    tmpdir = ws.p("scratch-tmp")  # the host sets TMPDIR to a scratch folder inside the workspace
    tmpdir.mkdir()
    env = {**ws.env, "PATH": path, "TMPDIR": str(tmpdir)}
    res = ws.check(ws.version("v900-fixture"), "--workspace", env=env)
    assert_until_m4(res, workspace=True)
    assert log.read_text() == ""  # no git command at all
    assert "hashes only" in res.one("kernel_hash")["message"]
    assert res.one("frozen_content")["status"] == "pass"
    assert list(tmpdir.iterdir()) == []  # the gate's scratch folder is removed


def test_read_only_tree_both_modes(tree: Tree, tmp_path):
    v = tree.version("v900-fixture")
    ws = tree.export(tmp_path / "ws", git_init=True)
    for t, flags in ((tree, ()), (ws, ("--workspace",))):
        with read_only(t.root):
            before = snapshot(t.root)
            res = t.check(t.version("v900-fixture"), *flags)
            after = snapshot(t.root)
        assert_until_m4(res, workspace=bool(flags))
        assert after == before
        assert not (t.root / ".git" / "index.lock").exists()
    assert v.exists()


def test_two_runs_at_once(tree: Tree):
    runs = []
    for name in ("v000-base", "v900-fixture"):
        out = tree.new_out()
        p = subprocess.Popen([str(tree.p("decorum/evolver/check.sh")), str(tree.version(name)), "--out", str(out)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=tree.env)
        runs.append((p, out))
    for p, out in runs:
        stdout, stderr = p.communicate(timeout=600)
        res = Result(p.returncode, stdout, stderr, out, json.loads((out / "check-result.json").read_text()))
        assert_until_m4(res)


def test_pending_steps_are_listed_and_fail(tree: Tree):
    """The gate never passes before M4: each not-yet-implemented part is a fail record naming M4."""
    res = tree.check(tree.version("v900-fixture"))
    pending = [r for r in res.records if r["code"] == "not_implemented"]
    assert {r["step"] for r in pending} == PENDING_FAILS
    assert all(r["message"].startswith("not implemented until M4: ") for r in pending)
