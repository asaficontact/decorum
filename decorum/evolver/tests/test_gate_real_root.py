"""The positive gate cases on the real root (P1 06 Q-M6-1, Q-M6-4, Q-M6-6; P1 05 M6a exit), and the real lock's
regeneration (E-7).

The other gate tests run on the contract fixtures' stub root. These run on a locked copy of this repository with its
own `decorum/versions/v000-base` (base-1, the nineteen built-in rules: the root the Evolver starts from), built by
`build_locked_tree(real_root=True)`, which also runs `lock_kernel.sh`'s regeneration of the forum goldens and the
corpus for real (only the kernel tests are replaced). Every gate run here reaches steps 9 and 10.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from gate_harness import FIXTURES, LOCKED_PATHS, PASSING_TEST, Tree, add_change, edit_rulebook, fake_git_path, git_calls_on, reference_hash, snapshot
from test_gate_check import assert_well_formed, passes

ADDED = "task.verify"


def loads(tree: Tree, version: Path) -> None:
    """The folder still loads: the kernel's rulebook check accepts it (registry, schema, completeness, text caps)."""
    r = subprocess.run(["node", str(tree.p("decorum/kernel/src/main.ts")), "rulebook", "check", "--version-dir", str(version)],
                       capture_output=True, text=True, env=tree.env)
    assert r.returncode == 0, r.stderr


def add_task_verify(v: Path, *, acting: bool = False) -> None:
    """The worked example's task.verify (default `off`), at `off` in the rulebook. `acting`: its handler refuses a
    member's close under every value, so it acts under its default."""
    src = (FIXTURES / "v900-fixture" / "rules" / f"{ADDED}.ts").read_text()
    if acting:
        changed = src.replace('if (value === "off" || event.actor.role === "manager") return allow();', 'if (event.actor.role === "manager") return allow();')
        assert changed != src
        src = changed
    (v / "rules" / f"{ADDED}.ts").write_text(src)
    if acting:  # the worked example's test checks that `off` allows; a test that only loads lets it reach step 8
        (v / "rules" / f"{ADDED}.test.ts").write_text(PASSING_TEST)
    else:
        shutil.copy2(FIXTURES / "v900-fixture" / "rules" / f"{ADDED}.test.ts", v / "rules" / f"{ADDED}.test.ts")
    add_change(v, "rule", ADDED)
    edit_rulebook(v, ADDED, '"off"')


# ---- Q-M6-1 ----


def test_real_root_passes_and_is_unchanged(real_tree: Tree):
    root = real_tree.version("v000-base")
    assert (root / "rules" / "task.close.ts").exists() and len(list((root / "rules").glob("*.test.ts"))) == 19
    before = reference_hash.hash_version(root)
    listing = snapshot(root)
    res = real_tree.check(root)
    passes(res)
    assert res.one("kernel_hash")["message"] is None  # hashes of the seven paths and the git diff both ran
    assert "19 test files passed" in res.one("rule_tests")["message"], res.one("rule_tests")
    assert reference_hash.hash_version(root) == before
    assert snapshot(root) == listing
    loads(real_tree, root)


def test_real_root_in_an_exported_copy_with_workspace(real_tree: Tree, tmp_path):
    ws = real_tree.export(tmp_path / "ws", git_init=True)
    path, log = fake_git_path(tmp_path)
    tmpdir = ws.p("scratch-tmp")
    tmpdir.mkdir()
    root = ws.version("v000-base")
    before = reference_hash.hash_version(root)
    res = ws.check(root, "--workspace", env={**ws.env, "PATH": path, "TMPDIR": str(tmpdir)})
    assert_well_formed(res)
    assert res.rc == 0, res.explain()
    assert [(r["status"], r["code"]) for r in res.step("outside_change")] == [("skip", "workspace")]
    assert res.one("frozen_content")["status"] == "pass"
    assert "hashes only" in res.one("kernel_hash")["message"]
    assert git_calls_on(log, ws.root, (tmpdir,)) == []
    assert reference_hash.hash_version(root) == before
    loads(real_tree, root)  # the export has no node_modules of its own; the checkout's kernel is the same


# ---- Q-M6-6 (and Q-M6-4: a version whose parent is not the root passes step 9 without stored goldens) ----


def test_new_version_by_name_then_by_path_passes_unchanged(real_tree: Tree):
    r = real_tree.new_version("v000-base", "v001-by-name")
    assert r.returncode == 0, r.stderr
    v1 = Path(r.stdout.strip())
    assert real_tree.manifest(v1)["kernel_sha256"] == real_tree.lock()["kernel_sha256"]
    passes(real_tree.check(v1))
    r = real_tree.new_version(str(v1), "v002-by-path")  # the parent given as a directory path; not the root
    assert r.returncode == 0, r.stderr
    v2 = Path(r.stdout.strip())
    assert real_tree.manifest(v2)["parent"] == "v001-by-name"
    res = real_tree.check(v2)  # step 9 runs A on v001-by-name itself, on the spot (no stored goldens)
    passes(res)
    assert "scenarios ran, equal traces" in res.one("base_equivalence")["message"]


def test_new_version_into_an_exported_copy_passes_unchanged(real_tree: Tree, tmp_path):
    ws = real_tree.export(tmp_path / "ws", git_init=False)  # no git at all: no project history
    r = real_tree.new_version("v000-base", "v001-exported", "--dest", str(ws.p("decorum/versions")))
    assert r.returncode == 0, r.stderr
    v = Path(r.stdout.strip())
    assert v == ws.version("v001-exported").resolve()
    res = ws.check(v, "--workspace")
    assert_well_formed(res)
    assert res.rc == 0, res.explain()
    assert [(r["status"], r["code"]) for r in res.step("outside_change")] == [("skip", "workspace")]


# ---- Q-M6-4 ----


def test_added_rule_with_a_no_op_default_passes(real_tree: Tree):
    v = real_tree.child("v001-verify", parent="v000-base")
    add_task_verify(v)
    res = real_tree.check(v)
    passes(res)
    assert f"{ADDED}:" in res.one("default_check")["message"]
    assert f"added at their defaults: {ADDED}" in res.one("base_equivalence")["message"]


def test_same_rule_acting_under_its_default_fails_step_8(real_tree: Tree):
    v = real_tree.child("v001-verify-loud", parent="v000-base")
    add_task_verify(v, acting=True)
    res = real_tree.check(v)
    assert res.rc == 1, res.explain()
    assert res.one("rule_tests")["status"] == "pass"
    fails = res.fails("default_check")
    assert [(r["code"], r["key"]) for r in fails] == [("default_not_noop", ADDED)], res.explain()
    assert "task.close" in fails[0]["message"]
    for step in ("base_equivalence", "smoke"):
        assert [(r["status"], r["code"]) for r in res.step(step)] == [("skip", "earlier_failure")]


def test_changed_built_in_rule_fails_step_9_naming_the_first_differing_event(real_tree: Tree):
    v = real_tree.child("v001-changed", parent="v000-base")
    src = (v / "rules" / "task.close.ts").read_text()
    changed = src.replace("      return allow();\n    },", '      return event.actor.role === "member" ? refuse("Changed: members may not close.") : allow();\n    },', 1)
    assert changed != src
    (v / "rules" / "task.close.ts").write_text(changed)
    (v / "rules" / "task.close.test.ts").write_text('import { test } from "node:test";\n\ntest("loads", () => {});\n')
    add_change(v, "rule", "task.close")
    res = real_tree.check(v)
    assert res.one("default_check")["status"] == "pass"  # a built-in key: step 8 skips it
    fails = res.fails("base_equivalence")
    assert [r["code"] for r in fails] == ["not_equivalent"], res.explain()
    assert "first differing event" in fails[0]["message"]


# ---- E-7: the real lock's regeneration ----


def test_lock_with_regeneration_keeps_current_goldens_and_rewrites_a_stale_corpus(real_tree: Tree):
    """Re-recording a forum trial or the corpus never gives the same bytes; a relock of an unchanged kernel keeps the
    committed files and writes the lock; a corpus that no longer meets E-8 is rewritten and the lock refused until the
    new one is committed."""
    regenerate = {"LOCK_KERNEL_REGENERATE": "1"}
    old = real_tree.lock()
    r = real_tree.lock_kernel(overrides=regenerate)
    assert r.returncode == 0, r.stderr
    assert "kept forum.golden.json" in r.stderr and "kept " in r.stderr.split("corpus.ts record")[-1], r.stderr
    status = real_tree.git("status", "--porcelain").stdout.splitlines()
    assert status == [" M decorum/evolver/kernel.lock"], status
    assert real_tree.lock()["paths"] == old["paths"]
    real_tree.commit("relock")

    corpus = real_tree.p("decorum/kernel/test/golden/corpus.jsonl")
    lines = corpus.read_text().splitlines()
    corpus.write_text("\n".join(lines[:100]) + "\n")
    real_tree.commit("a stale corpus")
    r = real_tree.lock_kernel(overrides=regenerate)
    assert r.returncode == 1, r.stderr
    assert "is not kept" in r.stderr and "no lock written" in r.stderr, r.stderr
    assert len(corpus.read_text().splitlines()) > 100
    assert real_tree.git("status", "--porcelain", "--", *LOCKED_PATHS).stdout.splitlines() == [" M decorum/kernel/test/golden/corpus.jsonl"]
    real_tree.commit("the re-recorded corpus")
    r = real_tree.lock_kernel(overrides=regenerate)
    assert r.returncode == 0, r.stderr


def test_lock_with_relock_versions_updates_the_manifests_and_their_gate_runs_pass(real_tree: Tree):
    """E-7 --relock-versions: every manifest gets the new lock's kernel_sha256 and the gate passes on each version
    while the new kernel.lock is still uncommitted (so the run uses --workspace); once lock and manifests are
    committed the full gate passes."""
    v = real_tree.child("v001-stale", parent="v000-base")
    real_tree.edit_manifest(v, kernel_sha256="0" * 64)
    real_tree.commit("a version with a stale kernel hash")
    r = real_tree.lock_kernel("--relock-versions")
    assert r.returncode == 0, r.stderr
    assert r.stderr.count("gate: ") == 2, r.stderr
    sha = real_tree.lock()["kernel_sha256"]
    for name in ("v000-base", "v001-stale"):
        assert real_tree.manifest(name)["kernel_sha256"] == sha
    real_tree.commit("the lock and the manifests")
    passes(real_tree.check(real_tree.version("v001-stale")))
