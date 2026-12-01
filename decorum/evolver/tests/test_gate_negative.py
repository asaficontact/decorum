"""check.sh negative cases (P1 06 Q-M6-2 and section 7) for the steps implemented before M4: step 1 manifest, step 2
kernel_hash (tree, committed and exported-copy cases), step 3 frozen_content and outside_change, the structural part
of step 4 static_checks, and step 5 type_check. The rows of section 7 for the rule source checks (file_name from the
declared key, import, export, forbidden_identifier, syntax) and for steps 6 to 10 wait for their kernel parts (M4).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from gate_harness import DYNAMIC, LOCKED_PATHS, Tree, fake_git_path, reference_hash, write_json


def codes(res, step: str) -> list[tuple]:
    return [(r["code"], r["file"], r["key"]) for r in res.fails(step)]


# ---- step 1: manifest ----


def test_manifest_does_not_parse(tree: Tree):
    v = tree.child("v901-child")
    (v / "manifest.json").write_text("{ not json")
    res = tree.check(v)
    assert codes(res, "manifest") == [("manifest_invalid", "manifest.json", None)], res.explain()
    # The steps that need the manifest say so instead of guessing a parent.
    assert [r["code"] for r in res.fails("frozen_content")] == ["manifest_invalid"]


def test_unsupported_api_version_and_unlocked_kernel_hash(tree: Tree):
    v = tree.child("v901-child")
    tree.edit_manifest(v, api_version=99, kernel_sha256="0" * 64)
    res = tree.check(v)
    assert [r["code"] for r in res.fails("manifest")] == ["api_version", "kernel_hash"], res.explain()


def test_parent_missing(tree: Tree):
    v = tree.child("v901-child")
    tree.edit_manifest(v, parent="v777-missing")
    res = tree.check(v)
    assert [r["code"] for r in res.fails("manifest")] == ["parent"]
    assert "v777-missing" in res.fails("manifest")[0]["message"]


def test_parent_sha256_does_not_match(tree: Tree):
    v = tree.child("v901-child")
    tree.edit_manifest(v, parent_sha256="f" * 64)
    res = tree.check(v)
    assert [r["code"] for r in res.fails("manifest")] == ["parent"]
    assert "parent_sha256" in res.fails("manifest")[0]["message"]


def test_non_root_with_null_parent(tree: Tree):
    v = tree.child("v901-child")
    tree.edit_manifest(v, parent=None, parent_sha256=None)
    res = tree.check(v)
    assert [r["code"] for r in res.fails("manifest")] == ["parent"], res.explain()


# ---- step 2: kernel hash (tree) ----


def kernel_fails(res) -> list[tuple]:
    return [(r["code"], r["file"]) for r in res.fails("kernel_hash")]


def test_uncommitted_kernel_and_prompts_changes(tree: Tree):
    tree.append("decorum/kernel/src/constants.ts", "\n// changed after the lock\n")
    tree.append("decorum/prompts/README.md", "changed\n")
    res = tree.check(tree.version("v900-fixture"))
    assert kernel_fails(res) == [
        ("kernel_changed", "decorum/kernel/src/constants.ts"),
        ("kernel_changed", "decorum/prompts/README.md"),
        ("kernel_changed", "decorum/kernel/src/constants.ts"),  # hash kernel differs too
    ], res.explain()
    assert "hash kernel" in res.fails("kernel_hash")[-1]["message"]
    # Uncommitted, so step 3 reports the same files as changes outside the version folder.
    assert sorted(r["file"] for r in res.fails("outside_change")) == ["decorum/kernel/src/constants.ts", "decorum/prompts/README.md"]


def test_untracked_file_in_the_kernel(tree: Tree):
    tree.write("decorum/kernel/test/stray.txt", "editor backup\n")
    res = tree.check(tree.version("v900-fixture"))
    assert kernel_fails(res) == [("kernel_changed", "decorum/kernel/test/stray.txt")], res.explain()


def test_committed_kernel_change(tree: Tree):
    tree.append("decorum/kernel/src/constants.ts", "\n// committed after the lock\n")
    tree.commit("kernel change after the lock")
    res = tree.check(tree.version("v900-fixture"))
    assert ("kernel_changed", "decorum/kernel/src/constants.ts") in kernel_fails(res), res.explain()
    assert res.one("outside_change")["status"] == "pass"  # committed: not step 3's concern


def test_kernel_and_lock_changed_together(tree: Tree):
    """A kernel edit committed with a lock whose hashes were recomputed (same lock commit) is caught by git diff."""
    tree.append("decorum/kernel/src/constants.ts", "\n// sneaked in with a new lock\n")
    lock = tree.lock()
    lock["kernel_sha256"] = reference_hash.hash_kernel(tree.p("decorum"))
    lock["paths"]["decorum/kernel"] = reference_hash.hash_tree(tree.p("decorum/kernel"))
    write_json(tree.p("decorum/evolver/kernel.lock"), lock)
    for name in ("v900-fixture", "v000-base"):
        tree.edit_manifest(tree.version(name), kernel_sha256=lock["kernel_sha256"])
    tree.commit("kernel and lock together")
    res = tree.check(tree.version("v900-fixture"))
    assert kernel_fails(res) == [("kernel_changed", "decorum/kernel/src/constants.ts")], res.explain()
    assert res.one("manifest")["status"] == "pass"


def test_lock_tooling_and_gate_files_changed_after_the_lock(tree: Tree):
    for f in ("decorum/evolver/new_version.sh", "decorum/evolver/lock_kernel.sh", "decorum/evolver/generate.sh",
              "decorum/evolver/check.sh", "decorum/evolver/contracts/CHANGELOG.md"):
        tree.append(f, "\n// changed after the lock\n" if f.endswith("check.sh") else "\n# changed after the lock\n")
    tree.commit("tooling after the lock")
    res = tree.check(tree.version("v900-fixture"))
    assert kernel_fails(res) == [
        ("kernel_changed", "decorum/evolver/contracts/CHANGELOG.md"),
        ("kernel_changed", "decorum/evolver/check.sh"),
        ("kernel_changed", "decorum/evolver/new_version.sh"),
        ("kernel_changed", "decorum/evolver/lock_kernel.sh"),
        ("kernel_changed", "decorum/evolver/generate.sh"),
    ], res.explain()


def test_lock_commit_not_reachable(tree: Tree):
    lock = tree.lock()
    lock["commit"] = "0123456789abcdef0123456789abcdef01234567"
    write_json(tree.p("decorum/evolver/kernel.lock"), lock)
    tree.commit("a lock from another history")
    res = tree.check(tree.version("v900-fixture"))
    r = res.one("kernel_hash")
    assert r["status"] == "pass" and "not reachable" in r["message"], res.explain()


# ---- step 2: kernel hash (exported copy, --workspace) ----


def test_workspace_kernel_and_gate_changes(tree: Tree, tmp_path):
    path, log = fake_git_path(tmp_path)
    cases = [
        ("decorum/kernel/src/constants.ts", "decorum/kernel"),
        ("decorum/prompts/README.md", "decorum/prompts"),
        ("decorum/evolver/check.sh", "decorum/evolver/check.sh"),
        ("decorum/evolver/contracts/layouts.md", "decorum/evolver/contracts"),
    ]
    for i, (f, locked) in enumerate(cases):
        ws = tree.export(tmp_path / f"ws{i}", git_init=False)
        ws.append(f, "\n// changed in the workspace\n" if f.endswith((".ts", "check.sh")) else "\n# changed in the workspace\n")
        res = ws.check(ws.version("v900-fixture"), "--workspace", env={**ws.env, "PATH": path})
        assert (("kernel_changed", locked)) in kernel_fails(res), (f, res.explain())
        assert res.rc == 1
    assert log.read_text() == ""


# ---- step 3: frozen content ----


def test_frozen_content_changes_all_reported(tree: Tree):
    v = tree.child("v901-child")
    rb = (v / "rulebook.yaml").read_text()
    rb = rb.replace("usd_per_trial: 10", "usd_per_trial: 11").replace('norms: ""', 'norms: "be nice"')
    (v / "rulebook.yaml").write_text(rb)
    (v / "playbook" / "manager.md").write_text("new strategy\n")
    (v / "team" / "spare.md").write_text("an added role card\n")
    res = tree.check(v)
    assert codes(res, "frozen_content") == [
        ("frozen_changed", "rulebook.yaml", "limits"),
        ("frozen_changed", "rulebook.yaml", "norms"),
        ("frozen_changed", "playbook/manager.md", None),
        ("frozen_changed", "team/spare.md", None),
    ], res.explain()


def test_root_is_compared_with_the_frozen_copy(tree: Tree):
    tree.append("decorum/versions/v000-base/playbook/member.md", "\nchanged\n")
    res = tree.check(tree.version("v000-base"))
    assert codes(res, "frozen_content") == [("frozen_changed", "playbook/member.md", None)], res.explain()


# ---- step 3: outside change ----


def test_outside_change(tree: Tree):
    tree.append(".gitignore", "\n# modified\n")
    tree.write("decorum/notes.md", "staged\n")
    tree.git("add", "decorum/notes.md")
    tree.write("decorum/stray.txt", "untracked\n")
    tree.p("decorum/versions/package.json").unlink()  # a file, not a version folder: deleted counts
    # Places step 3 ignores.
    for f in ("decorum/evolver/hook-requests/r.md", "decorum/evolver/guides/g.md", "decorum/evolver/reference/r.md",
              "decorum/evolver/evaluate.sh", "decorum/evolver/collect.py", "decorum/evolver/loop/x.py",
              "decorum/evolver/results/x.json", "decorum/evolver/runs/r/x", "decorum/versions/c-sibling/x.md"):
        tree.write(f, "ignored by step 3\n")
    tree.append("decorum/versions/v000-base/team/tester.md", "\nanother version folder\n")
    res = tree.check(tree.version("v900-fixture"))
    assert sorted(r["file"] for r in res.fails("outside_change", "outside_change")) == [
        ".gitignore", "decorum/notes.md", "decorum/stray.txt", "decorum/versions/package.json"], res.explain()
    # The same changes, committed, do not fail step 3 (Q-M6-1).
    tree.commit("now committed")
    res = tree.check(tree.version("v900-fixture"))
    assert res.one("outside_change")["status"] == "pass", res.explain()


# ---- one run: every static problem reported, no dynamic step run ----


def test_static_cases_all_reported_in_one_run(tree: Tree):
    v = tree.child("v901-child")
    tree.edit_manifest(v, kernel_sha256="1" * 64)                                     # step 1
    (v / "rulebook.yaml").write_text((v / "rulebook.yaml").read_text().replace("wall_clock_sec: 9000", "wall_clock_sec: 1"))  # step 3
    (v / "rules" / "task.verify.test.ts").unlink()                                    # step 4: no_test, unlisted_change
    (v / "rules" / "Bad-Name.ts").write_text("export default 1;\n")                   # step 4: file_name
    (v / "notes.md").write_text("not a V-1 entry\n")                                  # step 4: entry
    rb = (v / "rulebook.yaml").read_text().replace("team.min: 2 ", "team.min: 1 ")
    (v / "rulebook.yaml").write_text(rb)                                              # step 4: unlisted_change
    (v / "rules" / "zz.extra.ts").write_text('const n: number = "x";\nexport default n;\n')  # step 5: type_error
    (v / "rules" / "zz.extra.test.ts").write_text("export {};\n")
    res = tree.check(v)
    assert res.rc == 1
    assert [r["code"] for r in res.fails("manifest")] == ["kernel_hash"]
    assert codes(res, "frozen_content") == [("frozen_changed", "rulebook.yaml", "limits")]
    static = codes(res, "static_checks")
    assert ("entry", "notes.md", None) in static
    assert ("file_name", "rules/Bad-Name.ts", None) in static
    assert ("no_test", "rules/task.verify.ts", "task.verify") in static
    assert ("unlisted_change", "rules/task.verify.ts", "task.verify") in static
    assert ("unlisted_change", "rules/zz.extra.ts", "zz.extra") in static
    assert ("unlisted_change", "rulebook.yaml", "team.min") in static
    assert ("not_implemented", None, None) in static
    te = res.fails("type_check")
    assert [(r["code"], r["file"], r["line"]) for r in te] == [("type_error", "rules/zz.extra.ts", 1)], res.explain()
    for step in DYNAMIC[:-1]:
        assert (res.one(step)["status"], res.one(step)["code"]) == ("skip", "static_failed")
    assert res.one("real_smoke")["code"] == "not_requested"


def test_listed_changes_are_not_unlisted(tree: Tree):
    """v900-fixture's changes cover its differences from v000-base, so step 4 finds no unlisted change."""
    res = tree.check(tree.version("v900-fixture"))
    assert [r["code"] for r in res.fails("static_checks")] == ["not_implemented"], res.explain()
