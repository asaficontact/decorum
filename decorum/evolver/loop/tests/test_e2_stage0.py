"""Q-E2-4 and Q-E2-5: the stage 0 driver on synthetic parent and child version folders in a workspace
repository, every reason code of `07` section 6.1, the repair turn and the merged `check-result.json` (`03`
section 3, G0.1 to G0.9; `02` EA-12). The fake proposer's patches arrive with E1; the faulty children are built
here."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest

from conftest import CONTRACTS, EVOLVER, FIXTURES
from e2_helpers import PLAN, TASKS, base_noise, corpus, fixture_task, summ
from loop import gates, hashes, version_dir
from loop import select as selection

CHILD = "v004-r1"
PARENT_DIR = FIXTURES / "v000-base"
HOOK_EFFECTS = json.loads((EVOLVER / "loop" / "hook_effects.json").read_text())["hooks"]
PROPOSAL = "".join(f"## {h}\n\nText for {h.lower()}.\n\n" for h in gates.PROPOSAL_HEADINGS)
PASSING_GATE = gates.GateRun(0, False, [
    {"step": "manifest", "status": "pass", "code": None, "message": None, "file": None, "line": None, "key": None,
     "seconds": 0.1}])
FAILED_GATE = gates.GateRun(1, False, json.loads((FIXTURES / "check-result.json").read_text()))
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *GIT_ID, "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout


class Workspace:
    """A proposer workspace: `repo/` with the parent and the child (a copy of the parent) committed as the
    baseline, and `out/` with a valid proposal and check plan. The host reads the parent from its own copy
    (`PARENT_DIR`), never from the workspace."""

    def __init__(self, root: Path, leak_corpus):
        self.repo, self.corpus = root / "repo", leak_corpus
        versions = self.repo / "decorum" / "versions"
        shutil.copytree(FIXTURES / "v000-base", versions / "v000-base")
        shutil.copytree(FIXTURES / "v000-base", versions / CHILD)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "baseline")
        self.parent, self.child = versions / "v000-base", versions / CHILD
        self.out = {"proposal.md": PROPOSAL.encode(), "check_plan.json": json.dumps(PLAN).encode()}
        self.gate = PASSING_GATE

    def good(self) -> "Workspace":
        """The `good` change of `04` section 13: task.verify and its test, `task.verify: test_run`."""
        for name in ("task.verify.ts", "task.verify.test.ts"):
            shutil.copy(FIXTURES / "v900-fixture" / "rules" / name, self.child / "rules" / name)
        self.edit("rulebook.yaml", lambda t: t.replace("  thread.create:", "  task.verify: test_run\n  thread.create:"))
        return self

    def edit(self, rel: str, change) -> None:
        path = self.child / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(change(path.read_text() if path.exists() else ""))

    def changed_paths(self) -> list[str]:
        return [line[3:] for line in git(self.repo, "status", "--porcelain=v1", "-uall", "--no-renames").splitlines()]

    def inputs(self, try_number: int = 1) -> gates.Stage0Inputs:
        traces = {t: [(f"c000/{t}/attempt-{n}", summ(0)) for n in range(1, 6)] for t in ("flipt-a1", "nodebb-b2")}
        return gates.Stage0Inputs(
            try_number=try_number, child_name=CHILD, proposal=self.out.get("proposal.md"),
            plan=self.out.get("check_plan.json"), changed_paths=self.changed_paths(),
            parent_files=version_dir.read_version(PARENT_DIR), child_files=version_dir.read_version(self.child),
            parent_sha256=hashes.hash_version(PARENT_DIR), child_sha256=hashes.hash_version(self.child),
            gate=self.gate, corpus=self.corpus, classes=selection.classes(base_noise(), [], TASKS),
            evolve_tasks=TASKS, parent_traces=traces, hook_effects=HOOK_EFFECTS)

    def run(self, try_number: int = 1) -> gates.Stage0Result:
        return gates.stage0(self.inputs(try_number))


@pytest.fixture(scope="module")
def leak_corpus(tmp_path_factory):
    return corpus(tmp_path_factory.mktemp("datasets"))


@pytest.fixture
def ws(tmp_path, leak_corpus) -> Workspace:
    return Workspace(tmp_path, leak_corpus).good()


def codes(result: gates.Stage0Result) -> list[str]:
    return [f.code for f in result.findings]


def test_q_e2_4_good_change_passes(ws):
    """Q-E2-4: the good change passes stage 0; `meta.size` and the plan's form are recorded."""
    r = ws.run()
    assert r.findings == [] and r.outcome is None and not r.repair
    assert r.size == {"rule_files": 1, "rulebook_keys": 1, "changed_lines": 27} and r.form == "appearance"


def add_rule(ws: Workspace, key: str, lines: int = 3) -> None:
    ws.edit(f"rules/{key}.ts", lambda _: "".join(f"// {key} line {i}\n" for i in range(lines)))
    ws.edit(f"rules/{key}.test.ts", lambda _: "// test\n")


FORUM_EDITS = [("team.min: 3", "team.min: 4"), ("team.max: 6", "team.max: 7"),
               ("team.max_live: 4", "team.max_live: 5"), ("task.start: any", "task.start: deps_done"),
               ("task.close: self", "task.close: evidence"), ("task.files: none", "task.files: owned")]


def forum_keys(ws: Workspace, n: int) -> None:
    for old, new in FORUM_EDITS[:n]:
        ws.edit("rulebook.yaml", lambda t, old=old, new=new: t.replace(old, new))


CASES = {
    "proposal missing": (lambda ws: ws.out.pop("proposal.md"), ["missing_output"]),
    "plan empty": (lambda ws: ws.out.update({"check_plan.json": b""}), ["missing_output"]),
    "plan not JSON": (lambda ws: ws.out.update({"check_plan.json": b"{not json"}), ["missing_output"]),
    "tracked file outside": (lambda ws: (ws.parent / "rulebook.yaml").write_text("changed\n"), ["outside_child"]),
    "new file beside the child": (lambda ws: (ws.child.parent / "notes.md").write_text("x\n"), ["outside_child"]),
    "playbook changed": (lambda ws: ws.edit("playbook/manager.md", lambda t: t + "more\n"), ["forbidden_file"]),
    "team changed": (lambda ws: ws.edit("team/tester.md", lambda t: t + "more\n"), ["forbidden_file"]),
    "notes.md in the child": (lambda ws: ws.edit("notes.md", lambda _: "x\n"), ["forbidden_file"]),
    "four rule files": (lambda ws: (add_rule(ws, "aa.one"), add_rule(ws, "aa.two"), add_rule(ws, "aa.three")),
                        ["too_many_rule_files"]),
    "six rulebook keys": (lambda ws: forum_keys(ws, 5), ["too_many_rulebook_keys"]),
    "401 changed lines": (lambda ws: add_rule(ws, "aa.one", 374), ["too_many_lines"]),  # 27 + 374
    "check.sh exits 1": (lambda ws: setattr(ws, "gate", FAILED_GATE), ["gate_failed"]),
    "check.sh times out": (lambda ws: setattr(ws, "gate", gates.GateRun(None, True, [])), ["gate_timeout"]),
    "leak": (lambda ws: ws.edit("rules/task.verify.ts", lambda t: t + f"// {fixture_task('alpha', 1)}\n"),
             ["leak_task_id"]),
    "check plan": (lambda ws: ws.out.update({"check_plan.json": json.dumps({**PLAN, "rationale": ""}).encode()}),
                   ["check_plan_invalid"]),
    "plan is JSON null": (lambda ws: ws.out.update({"check_plan.json": b"null"}), ["check_plan_invalid"]),
    "heading missing": (lambda ws: ws.out.update(
        {"proposal.md": PROPOSAL.replace("## Risk controls", "Risk").encode()}), ["proposal_incomplete"]),
    "heading with no text": (lambda ws: ws.out.update(
        {"proposal.md": PROPOSAL.replace("Text for diagnosis.", " ").encode()}), ["proposal_incomplete"]),
    "seventh heading": (lambda ws: ws.out.update({"proposal.md": (PROPOSAL + "## Notes\n\nx\n").encode()}),
                        ["proposal_incomplete"]),
}


@pytest.mark.parametrize("case", list(CASES))
def test_q_e2_4_each_row_gives_its_code(case, ws):
    """Q-E2-4 / `07` section 6.1: each row gives its code; try 1 earns the repair turn, try 2 rejects with it."""
    fault, expected = CASES[case]
    fault(ws)
    first = ws.run(1)
    assert codes(first) == expected and first.repair and first.outcome is None
    second = ws.run(2)
    assert codes(second) == expected and not second.repair and second.outcome == f"rejected:{expected[0]}"


def test_q_e2_4_gate_failure_copies_the_steps(ws):
    """Q-E2-4: `gate_failed` carries the gate's failed steps, with file, line and key."""
    ws.gate = FAILED_GATE
    (f,) = ws.run().findings
    assert (f.id, f.file, f.line, f.key) == ("G0.6", "rules/task.verify.ts", 14, "task.verify")
    assert f.message.startswith("static_checks: ")


def test_q_e2_4_baseline_commit_gone(ws):
    """Q-E2-4 / G0.2: a workspace whose baseline commit no longer exists is `outside_child`."""
    r = gates.stage0(gates.Stage0Inputs(**{**ws.inputs().__dict__, "changed_paths": None}))
    assert codes(r) == ["outside_child"]


def test_q_e2_4_no_change_rejects_at_once(tmp_path, leak_corpus):
    """Q-E2-4: a child identical to the parent is `rejected:no_change` at once, with no repair turn, even with
    other faults present."""
    ws = Workspace(tmp_path, leak_corpus)
    ws.out.pop("proposal.md")
    r = ws.run(1)
    assert codes(r) == ["no_change"] and not r.repair and r.outcome == "rejected:no_change" and r.size is None


def test_q_e2_4_three_faults_all_reported_first_in_g0_order(ws):
    """Q-E2-4: a patch with three faults reports all three; the outcome is the first in G0 order; the decision
    has `conditions: null` and every finding in `failed_checks`; `check-result.json` holds the gate's records,
    then the Evolver's, and validates against the frozen schema."""
    ws.edit("rules/task.verify.ts", lambda t: t + f"// {fixture_task('alpha', 1)}\n")
    add_rule(ws, "aa.one")
    add_rule(ws, "aa.two")
    add_rule(ws, "aa.three")
    ws.edit("playbook/member.md", lambda t: t + "more\n")
    r = ws.run(2)
    assert codes(r) == ["forbidden_file", "too_many_rule_files", "leak_task_id"]
    assert r.outcome == "rejected:forbidden_file"
    d = gates.decide(gates.DecisionInputs(id="c004", parent="c000", tasks=TASKS, parent_attempts=base_noise(),
                                          ancestor_attempts=[], stage0=r.findings))
    assert d["outcome"] == "rejected:forbidden_file" and d["stage"] == "stage0" and d["conditions"] is None
    assert [c["code"] for c in d["failed_checks"]] == codes(r) and d["full"] is None
    merged = gates.check_result(ws.gate.records, r.findings)
    assert merged[:1] == list(ws.gate.records) and [m["step"] for m in merged[1:]] == ["G0.4", "G0.5", "G0.7"]
    jsonschema.Draft202012Validator(json.loads((CONTRACTS / "check-result.schema.json").read_text())).validate(merged)


def test_q_e2_4_fail_then_repair(ws):
    """Q-E2-4 / EP-36: the first try fails (oversize), the repair turn fixes it, the second try passes."""
    add_rule(ws, "aa.one", 390)
    assert codes(ws.run(1)) == ["too_many_lines"]
    (ws.child / "rules" / "aa.one.ts").unlink()
    (ws.child / "rules" / "aa.one.test.ts").unlink()
    r = ws.run(2)
    assert r.findings == [] and r.outcome is None and not r.repair


# --------------------------------------------------------------------------------------------------- Q-E2-5

PARENT = version_dir.read_version(PARENT_DIR)


def lines(n: int, tag: str = "x") -> bytes:
    return "".join(f"// {tag} {i}\n" for i in range(n)).encode()


def size(child: dict[str, bytes], parent: dict[str, bytes] = PARENT) -> dict:
    return gates.measure_size(parent, child)


def test_q_e2_5_example():
    """Q-E2-5: one new rule file of 58 lines, its test of 90 lines, one rulebook line changed: 1, 1, 60."""
    child = {**PARENT, "rules/aa.new.ts": lines(58), "rules/aa.new.test.ts": lines(90),
             "rulebook.yaml": PARENT["rulebook.yaml"].replace(b"team.min: 3", b"team.min: 4")}
    assert size(child) == {"rule_files": 1, "rulebook_keys": 1, "changed_lines": 60}
    assert gates.size_findings(size(child), gates.Limits()) == []


@pytest.mark.parametrize("n, code", [(400, None), (401, "too_many_lines")])
def test_q_e2_5_line_boundary(n, code):
    """Q-E2-5: 400 changed lines pass, 401 fail."""
    s = size({**PARENT, "rules/aa.new.ts": lines(n)})
    assert s["changed_lines"] == n
    assert [f.code for f in gates.size_findings(s, gates.Limits())] == ([code] if code else [])


@pytest.mark.parametrize("n, code", [(3, None), (4, "too_many_rule_files")])
def test_q_e2_5_rule_file_boundary(n, code):
    """Q-E2-5: 3 rule files pass, 4 fail."""
    s = size({**PARENT, **{f"rules/aa.n{i}.ts": lines(1) for i in range(n)}})
    assert [f.code for f in gates.size_findings(s, gates.Limits())] == ([code] if code else [])


@pytest.mark.parametrize("n, code", [(5, None), (6, "too_many_rulebook_keys")])
def test_q_e2_5_rulebook_key_boundary(n, code):
    """Q-E2-5: 5 rulebook keys pass, 6 fail."""
    rb = PARENT["rulebook.yaml"]
    for old, new in FORUM_EDITS[:n]:
        rb = rb.replace(old.encode(), new.encode())
    s = size({**PARENT, "rulebook.yaml": rb})
    assert s["rulebook_keys"] == n
    assert [f.code for f in gates.size_findings(s, gates.Limits())] == ([code] if code else [])


def test_q_e2_5_deleted_file_thread_type_tests_and_manifest():
    """Q-E2-5: a deleted rule file counts (all its lines); a whole added thread type counts 1 key; changes to
    tests and to `manifest.json` add nothing; `1` and `true` are different values."""
    rule = "rules/task.close.ts"
    deleted = {k: v for k, v in PARENT.items() if k != rule}
    assert size(deleted) == {"rule_files": 1, "rulebook_keys": 0, "changed_lines": len(PARENT[rule].splitlines())}
    typed = PARENT["rulebook.yaml"].replace(
        b"thread_types:\n", b"thread_types:\n  review:\n    description: Review.\n    auto_open: false\n"
                            b"    auto_join: false\n    thread.notify: all\n")
    assert size({**PARENT, "rulebook.yaml": typed})["rulebook_keys"] == 1
    inside = PARENT["rulebook.yaml"].replace(b"    thread.notify: all\n", b"    thread.notify: mentions\n")
    assert gates.rulebook_changes(PARENT["rulebook.yaml"], inside) == ["thread_types.work.thread.notify"]
    quiet = {**PARENT, "rules/task.close.test.ts": PARENT["rules/task.close.test.ts"] + lines(200),
             "manifest.json": PARENT["manifest.json"] + b" "}
    assert size(quiet) == {"rule_files": 0, "rulebook_keys": 0, "changed_lines": 0}
    assert gates.rulebook_changes(b"forum:\n  a: 1\n", b"forum:\n  a: true\n") == ["forum.a"]
    assert gates.rulebook_changes(PARENT["rulebook.yaml"], b"forum: [\n") == []  # G0.6 fails it instead


def test_q_e2_4_headings_inside_code_fences_do_not_count():
    """G0.9: a `## ` line inside a fenced code block is not a heading."""
    fenced = PROPOSAL.replace("Text for change.", "Text for change.\n\n```md\n## Not a heading\n```\n\n~~~\n## No\n~~~")
    assert gates.proposal_findings(fenced.encode()) == []
    unclosed = PROPOSAL.replace("## Change", "```\n## Change")
    assert [f.code for f in gates.proposal_findings(unclosed.encode())] == ["proposal_incomplete"]
