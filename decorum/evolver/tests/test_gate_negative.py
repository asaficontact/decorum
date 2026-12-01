"""check.sh negative cases (P1 06 Q-M6-2 and section 7): step 1 manifest, step 2 kernel_hash (tree, committed and
exported-copy cases), step 3 frozen_content and outside_change, step 4 static_checks (structure and the rule source
checks), step 5 type_check, step 6 rulebook_check, step 7 rule_tests, step 8 default_check, step 9 base_equivalence,
step 10 smoke. Each fixture is a child of the root that reaches the step under test: its rule misbehaves only under a
value its rulebook sets, and its rule files have tests and `changes` entries.

Section 7 rows covered elsewhere: `notifications_dropped` by v900-fixture itself (test_gate_check.py); `smoke_no_end`
(the smoke trial still running at the wall clock) by the kernel's test/gate.test.ts, since a gate run would wait out
the trial's wall clock. The cases at steps 9 and 10 need forum v2 (M4 stream C).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from gate_harness import DYNAMIC, LOCKED_PATHS, Tree, add_change, add_rule, edit_rulebook, fake_git_path, git_calls_on, reference_hash, rule_source, write_json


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
    assert git_calls_on(log, tree.root) == [] and log.read_text() == ""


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
    te = res.fails("type_check")
    assert [(r["code"], r["file"], r["line"]) for r in te] == [("type_error", "rules/zz.extra.ts", 1)], res.explain()
    for step in DYNAMIC[:-1]:
        assert (res.one(step)["status"], res.one(step)["code"]) == ("skip", "static_failed")
    assert res.one("real_smoke")["code"] == "not_requested"


def test_listed_changes_are_not_unlisted(tree: Tree):
    """v900-fixture's changes cover its differences from v000-base, so step 4 finds nothing."""
    res = tree.check(tree.version("v900-fixture"))
    assert res.one("static_checks")["status"] == "pass", res.explain()


# ---- step 4: the rule source checks (the kernel's sandbox loader) ----

QUIET = '{ "tool.call": () => allow() }'
FORBIDDEN = {
    "Date": '{ "tool.call": () => (Date.now() > 0 ? allow() : allow()) }',
    "Math.random": '{ "tool.call": () => (Math.random() > 2 ? refuse("x") : allow()) }',
    "process": '{ "tool.call": () => (process.env.X ? refuse("x") : allow()) }',
    "require": '{ "tool.call": () => { require("node:fs"); return allow(); } }',
    "fetch": '{ "tool.call": () => { void fetch("http://localhost"); return allow(); } }',
    "eval": '{ "tool.call": () => { eval("1"); return allow(); } }',
    "Function": '{ "tool.call": () => { Function("return 1")(); return allow(); } }',
    "setTimeout": '{ "tool.call": () => { setTimeout(() => 0, 1); return allow(); } }',
    "import()": '{ "tool.call": () => { void import("node:fs"); return allow(); } }',
}


def test_rule_source_cases_all_reported_in_one_run(tree: Tree):
    """Section 7, step 4: file_name (declared key), import, export, forbidden_identifier (one fixture each, naming the
    identifier), syntax (an enum); all in one run, and no dynamic step runs."""
    v = tree.child("v901-source", parent="v000-base")
    add_rule(v, "zz.name", rule_source("zz.other", QUIET))
    add_rule(v, "zz.imp", rule_source("zz.imp", QUIET, header='import { HOOKS } from "../../../kernel/src/api.ts";\nimport type { RuleFactory } from "../../../kernel/src/api.ts";\nvoid HOOKS;\n'))
    add_rule(v, "zz.exp", rule_source("zz.exp", QUIET, tail="const later = 1;\nvoid later;\n"))
    add_rule(v, "zz.enum", rule_source("zz.enum", QUIET, top="enum Mode { A, B }\nvoid Mode.A;"))
    idents = list(FORBIDDEN)
    for i, ident in enumerate(idents):
        add_rule(v, f"zz.f{i}", rule_source(f"zz.f{i}", FORBIDDEN[ident]))
    res = tree.check(v)
    assert res.rc == 1
    found = {r["file"]: r for r in res.fails("static_checks")}
    assert found["rules/zz.name.ts"]["code"] == "file_name", res.explain()
    assert found["rules/zz.imp.ts"]["code"] == "import"
    assert found["rules/zz.exp.ts"]["code"] == "export"
    assert found["rules/zz.enum.ts"]["code"] == "syntax"
    for i, ident in enumerate(idents):
        r = found[f"rules/zz.f{i}.ts"]
        assert (r["code"], r["key"]) == ("forbidden_identifier", f"zz.f{i}"), (ident, r)
        assert f"forbidden identifier '{ident}'" in r["message"], (ident, r["message"])
    # the enum is not erasable syntax: step 5 says so too
    assert any(r["file"] == "rules/zz.enum.ts" for r in res.fails("type_check")), res.explain()
    for step in DYNAMIC[:-1]:
        assert (res.one(step)["status"], res.one(step)["code"]) == ("skip", "static_failed")


# ---- step 6: rulebook check ----


def test_rulebook_missing_key(tree: Tree):
    v = tree.child("v901-missing", parent="v000-base")
    edit_rulebook(v, "task.close", None)
    res = tree.check(v)
    assert [(r["code"], r["key"]) for r in res.fails("rulebook_check")] == [("missing_key", "task.close")], res.explain()


def test_rulebook_value_outside_the_schema(tree: Tree):
    v = tree.child("v901-badvalue", parent="v000-base")
    edit_rulebook(v, "task.close", "sometimes")
    res = tree.check(v)
    assert [(r["code"], r["key"]) for r in res.fails("rulebook_check")] == [("bad_value", "task.close")], res.explain()


def test_rulebook_describe_sentence_over_the_cap(tree: Tree):
    v = tree.child("v901-textcap", parent="v000-base")
    add_rule(v, "zz.long", rule_source("zz.long", QUIET).replace('on: "zz.long: on."', 'on: "' + "word " * 120 + '"'))
    res = tree.check(v)
    assert [(r["code"], r["key"], r["file"]) for r in res.fails("rulebook_check")] == [("text_cap", "zz.long", "rules/zz.long.ts")], res.explain()
    assert res.one("static_checks")["status"] == "pass", "a declaration problem is step 6's, not step 4's"


# ---- step 7: rule tests (contained) ----

FAILING_TEST = """import assert from "node:assert/strict";
import { test } from "node:test";

test("loads", () => {});
test("deliberately failing", () => {
  assert.equal(1 + 1, 3);
});
"""


def test_rule_test_fails(tree: Tree):
    v = tree.child("v901-testfail", parent="v000-base")
    add_rule(v, "zz.quiet", rule_source("zz.quiet", QUIET), test=FAILING_TEST)
    res = tree.check(v)
    fails = res.fails("rule_tests", "test_failed")
    assert [(r["file"], r["key"]) for r in fails] == [("rules/zz.quiet.test.ts", "zz.quiet")], res.explain()
    assert "deliberately failing" in fails[0]["message"]
    for step in DYNAMIC[1:-1]:
        assert (res.one(step)["status"], res.one(step)["code"]) == ("skip", "earlier_failure")


def test_rule_test_hangs(tree: Tree):
    """A hanging rule test is killed at the step's 120 s limit (the whole process group) and fails with step_timeout."""
    v = tree.child("v901-testhang", parent="v000-base")
    add_rule(v, "zz.quiet", rule_source("zz.quiet", QUIET), test='import { test } from "node:test";\n\ntest("hangs", () => {\n  for (;;) {}\n});\n')
    res = tree.check(v)
    r = res.one("rule_tests")
    assert (r["status"], r["code"]) == ("fail", "step_timeout"), res.explain()
    assert r["seconds"] >= 120


def test_rule_tests_cannot_write_outside_their_scratch_copy(tree: Tree, tmp_path):
    """Containment: a rule test that writes into the tree (or anywhere outside its scratch folder) fails on macOS's
    sandbox; on any OS it ran in a copy, so the version folder is untouched and the scrubbed environment hides the
    caller's variables."""
    v = tree.child("v901-escape", parent="v000-base")
    target = tmp_path / "escaped.txt"
    test = (
        'import assert from "node:assert/strict";\nimport { writeFileSync } from "node:fs";\nimport { test } from "node:test";\n\n'
        f'test("no secret in the environment", () => {{ assert.equal(process.env.DECORUM_GATE_SECRET, undefined); }});\n'
        f'test("writes outside", () => {{ try {{ writeFileSync({json.dumps(str(target))}, "x"); }} catch {{}} }});\n'
        'test("writes inside its copy", () => { writeFileSync(new URL("./zz.note.txt", import.meta.url), "x"); });\n'
    )
    add_rule(v, "zz.quiet", rule_source("zz.quiet", QUIET), test=test)
    res = tree.check(v, env={**tree.env, "DECORUM_GATE_SECRET": "s3cret"})
    assert res.one("rule_tests")["status"] == "pass", res.explain()
    assert not (v / "rules" / "zz.note.txt").exists()
    if "sandbox-exec" in res.one("rule_tests")["message"]:
        assert not target.exists()


# ---- step 8: default check (R-3) ----


def test_added_rule_acting_under_its_default(tree: Tree):
    """Q-M6-4 / section 7: an added rule that refuses under its default fails step 8, naming key and hook."""
    v = tree.child("v901-loud", parent="v000-base")
    add_rule(v, "zz.loud", rule_source("zz.loud", '{ "tool.call": (event) => (event.tool === "bash" ? refuse("No shell.") : allow()) }'))
    res = tree.check(v)
    fails = res.fails("default_check")
    assert [(r["code"], r["key"]) for r in fails] == [("default_not_noop", "zz.loud")], res.explain()
    assert "tool.call" in fails[0]["message"]


# ---- step 9: base equivalence (E-6a) ----


def test_changed_built_in_rule_is_not_equivalent(tree: Tree):
    """Section 7 / Q-M6-4: a changed built-in rule that behaves differently under the parent's rulebook fails step 9,
    naming the first differing event."""
    v = tree.child("v901-changed", parent="v000-base")
    src = (v / "rules" / "task.close.ts").read_text()
    changed = src.replace("      return allow();\n    },", '      return event.actor.role === "member" ? refuse("Changed: members may not close.") : allow();\n    },', 1)
    assert changed != src
    (v / "rules" / "task.close.ts").write_text(changed)
    (v / "rules" / "task.close.test.ts").write_text('import { test } from "node:test";\n\ntest("loads", () => {});\n')
    add_change(v, "rule", "task.close")
    res = tree.check(v)
    assert res.one("default_check")["status"] == "pass"  # a built-in key: step 8 skips it
    fails = res.fails("base_equivalence")
    assert [r["code"] for r in fails] == ["not_equivalent"], res.explain()
    assert "first differing event" in fails[0]["message"]


def test_removed_built_in_rule_is_skipped(tree: Tree):
    v = tree.child("v901-removed", parent="v000-base")
    for f in ("task.files.ts", "task.files.test.ts"):
        (v / "rules" / f).unlink()
    add_change(v, "rule", "task.files")
    edit_rulebook(v, "task.files", None)
    res = tree.check(v)
    r = res.one("base_equivalence")
    assert (r["status"], r["code"]) == ("skip", "rule_removed"), res.explain()


# ---- step 10: smoke ----


def test_rule_throws_during_smoke(tree: Tree):
    v = tree.child("v901-throws", parent="v000-base")
    add_rule(v, "zz.throws", rule_source("zz.throws", '{ "tool.call": (event, state, value) => { if (value === "on") throw new Error("boom"); return allow(); } }'), value="\"on\"")
    res = tree.check(v)
    for step in ("rule_tests", "default_check", "base_equivalence"):
        assert res.one(step)["status"] == "pass", res.explain()
    fails = res.fails("smoke", "rule_error")
    assert fails and all(r["key"] == "zz.throws" for r in fails), res.explain()
    assert "code threw" in fails[0]["message"]


def test_rule_loops_during_smoke(tree: Tree):
    v = tree.child("v901-loops", parent="v000-base")
    add_rule(v, "zz.loops", rule_source("zz.loops", '{ "tool.call": (event, state, value) => { if (value === "on") { for (;;) {} } return allow(); } }'), value="\"on\"")
    res = tree.check(v)
    fails = res.fails("smoke", "rule_error")
    assert fails and all(r["key"] == "zz.loops" for r in fails), res.explain()
    assert "code timeout" in fails[0]["message"]


def test_rule_notifications_dropped_during_smoke(tree: Tree):
    v = tree.child("v901-chatty", parent="v000-base")
    add_rule(v, "zz.chatty", rule_source("zz.chatty", '{ "tool.call": (event, state, value) => (value === "on" ? notify([state.manager], "A tool was called.") : allow()) }'), value="\"on\"")
    res = tree.check(v)
    fails = res.fails("smoke")
    assert [(r["code"], r["key"]) for r in fails] == [("notifications_dropped", "zz.chatty")], res.explain()
