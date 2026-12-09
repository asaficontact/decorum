"""Q-E2-4 and Q-E2-5 on the Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md section 4): the stage 0 driver on
the Silo base and a child in a workspace repository, every reason code of stage 0, the repair turn and the merged
`check-result.json` (`03` section 3, G0.1 to G0.9; `02` EA-12). The child may change only the files of the run's
arm (`rulebook.py`, `wiring.json`) and `manifest.json`; G0.5 sizes the two files together, G0.6 checks the files
and the manifest's change entries (no check.sh) and copies the result of the host's stage 0 check (Silo-Bench's
validators and the scripted team run; here a `GateRun` with the records the bridge writes)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest

from conftest import CONTRACTS
from e2_helpers import (CHAIN, PLAN, RULEBOOK, TASKS, WIRING, base_noise, corpus, fixture_task, rule_change, rule_text,
                        set_changes, silo_base, summ, wiring_change)
from loop import gates, hashes, version_dir
from loop import select as selection

CHILD = "v004-r1"
PROPOSAL = "".join(f"## {h}\n\nText for {h.lower()}.\n\n" for h in gates.PROPOSAL_HEADINGS)
def record(step: str, status: str = "pass", message: str | None = None, code: str | None = None) -> dict:
    """One record of the host's stage 0 check, as `src.decorum_bridge check` writes it."""
    return {"step": step, "status": status, "code": code, "message": message, "file": None, "line": None,
            "key": None, "seconds": 0}


PASSING_CHECK = gates.GateRun(0, False, [record("rulebook", message="valid, 1 rule(s)"),
                                         record("wiring", message="valid, every pair connected"),
                                         record("smoke", message="the scripted team run ended without a rule error")])
BAD_RULEBOOK = gates.GateRun(1, False, [record("rulebook", "fail", "line 14: loops are not allowed"),
                                        record("wiring", message="valid, every pair connected"),
                                        record("smoke", "skip", "not run", "earlier_failure")])
BAD_WIRING = gates.GateRun(1, False, [record("rulebook", message="valid, 1 rule(s)"),
                                      record("wiring", "fail", "the network is not connected: agent 4 is alone"),
                                      record("smoke", "skip", "not run", "earlier_failure")])
FAILED_SMOKE = gates.GateRun(1, False, [*PASSING_CHECK.records[:2],
                                        record("smoke", "fail", "5 rule check(s) raised in the scripted team run")])
GOOD_RULE = rule_text()  # ten lines appended to rulebook.py: the rule the plan of the worked examples expects
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *GIT_ID, "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout


@pytest.fixture(scope="module")
def parent_dir(tmp_path_factory) -> Path:
    return silo_base(tmp_path_factory.mktemp("parent"))


class Workspace:
    """A proposer workspace: `repo/` with the parent and the child (a copy of the parent) committed as the
    baseline, and `out/` with a valid proposal and check plan. The host reads the parent from its own copy
    (`parent_dir`), never from the workspace."""

    def __init__(self, root: Path, leak_corpus, parent_dir: Path):
        self.repo, self.corpus, self.parent_dir = root / "repo", leak_corpus, parent_dir
        versions = self.repo / "decorum" / "versions"
        shutil.copytree(parent_dir, versions / parent_dir.name)
        shutil.copytree(parent_dir, versions / CHILD)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "baseline")
        self.parent, self.child = versions / parent_dir.name, versions / CHILD
        self.out = {"proposal.md": PROPOSAL.encode(), "check_plan.json": json.dumps(PLAN).encode()}
        self.gate = PASSING_CHECK
        self.arm: str | None = None  # `surface.arm` of the run (None: both files)
        self.archived: dict[str, str] = {}  # earlier candidates of the run -> hash version (`duplicate_version`)

    def good(self) -> "Workspace":
        """The good change: one rule added to `rulebook.py`, and the manifest's `rule` change entry (a child starts
        with no changes: new_version.sh)."""
        self.edit(RULEBOOK, lambda t: t + GOOD_RULE)
        set_changes(self.child, [rule_change()])
        return self

    def rewire(self) -> None:
        """A second change: the wiring becomes a chain, and the manifest names both changes."""
        self.edit(WIRING, lambda _: CHAIN)
        set_changes(self.child, [rule_change(), wiring_change()])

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
            parent_files=version_dir.read_version(self.parent_dir), child_files=version_dir.read_version(self.child),
            parent_sha256=hashes.hash_version(self.parent_dir), child_sha256=hashes.hash_version(self.child),
            gate=self.gate, corpus=self.corpus, classes=selection.classes(base_noise(), [], TASKS),
            evolve_tasks=TASKS, parent_traces=traces, editable=gates.editable(self.arm),
            archived_sha256=self.archived)

    def run(self, try_number: int = 1) -> gates.Stage0Result:
        return gates.stage0(self.inputs(try_number))


@pytest.fixture(scope="module")
def leak_corpus(tmp_path_factory):
    return corpus(tmp_path_factory.mktemp("datasets"))


@pytest.fixture
def ws(tmp_path, leak_corpus, parent_dir) -> Workspace:
    return Workspace(tmp_path, leak_corpus, parent_dir).good()


def codes(result: gates.Stage0Result) -> list[str]:
    return [f.code for f in result.findings]


def test_q_e2_4_good_change_passes(ws):
    """Q-E2-4: the good change passes stage 0; `meta.size` and the plan's form are recorded."""
    r = ws.run()
    assert r.findings == [] and r.outcome is None and not r.repair
    assert r.size == {"changed_lines": 10, "version_bytes": len((ws.child / RULEBOOK).read_bytes())
                      + len((ws.child / WIRING).read_bytes())}
    assert r.form == "appearance"


@pytest.mark.parametrize("arm", ["rules", "both", None])
def test_q_e2_4_good_change_passes_in_a_run_whose_arm_holds_the_rulebook(ws, arm):
    """G0.4 on `surface.arm`: the rule change is allowed where `rulebook.py` is the arm's file."""
    ws.arm = arm
    assert ws.run().findings == []


def test_q_e2_4_a_change_of_both_files_passes_in_a_run_of_both(ws):
    """G0.4 / G0.6: with `surface.arm: both` a child may change the rulebook and the wiring; the manifest names
    each file; the size is the two files' together."""
    before = ws.run().size
    ws.rewire()
    r = ws.run()
    assert r.findings == [] and r.size["changed_lines"] > before["changed_lines"]
    assert r.size == gates.measure_size(version_dir.read_version(ws.parent_dir), version_dir.read_version(ws.child))


def lines(n: int, tag: str = "x") -> str:
    return "".join(f"{tag} line {i}\n" for i in range(n))


CASES = {
    "identical to an earlier candidate": (lambda ws: setattr(ws, "archived", {"c002": hashes.hash_version(ws.child)}),
                                          ["duplicate_version"]),
    "proposal missing": (lambda ws: ws.out.pop("proposal.md"), ["missing_output"]),
    "plan empty": (lambda ws: ws.out.update({"check_plan.json": b""}), ["missing_output"]),
    "plan not JSON": (lambda ws: ws.out.update({"check_plan.json": b"{not json"}), ["missing_output"]),
    "tracked file outside": (lambda ws: (ws.parent / RULEBOOK).write_text("changed\n"), ["outside_child"]),
    "new file beside the child": (lambda ws: (ws.child.parent / "notes.md").write_text("x\n"), ["outside_child"]),
    "wiring changed in a rules run": (lambda ws: (setattr(ws, "arm", "rules"), ws.rewire()), ["forbidden_file"]),
    "rulebook changed in a topology run": (lambda ws: (setattr(ws, "arm", "topology"), ws.rewire()), ["forbidden_file"]),
    "notes.md in the child": (lambda ws: ws.edit("notes.md", lambda _: "x\n"), ["forbidden_file"]),
    "a folder in the child": (lambda ws: ws.edit("rules/extra.py", lambda _: "x = 1\n"), ["forbidden_file"]),
    "a kernel rulebook in the child": (lambda ws: ws.edit("rulebook.yaml", lambda _: "forum: {}\n"),
                                       ["forbidden_file"]),
    "121 changed lines": (lambda ws: ws.edit(RULEBOOK, lambda t: t + lines(111)), ["too_many_lines"]),  # 10 + 111
    "version over 12000 bytes": (lambda ws: ws.edit(RULEBOOK, lambda t: t + "# " + "y" * 12000 + "\n"),
                                 ["version_too_large"]),
    "not UTF-8": (lambda ws: (ws.child / RULEBOOK).write_bytes((ws.child / RULEBOOK).read_bytes() + b"# \xff\xfe\n"),
                  ["version_invalid"]),
    "manifest names no change": (lambda ws: set_changes(ws.child, []), ["version_invalid"]),
    "manifest names the rulebook with the wiring's component": (
        lambda ws: set_changes(ws.child, [{**rule_change(), "component": "prompt"}]), ["version_invalid"]),
    "manifest names the other file": (lambda ws: set_changes(ws.child, [wiring_change()]), ["version_invalid"]),
    "manifest entry without a why": (lambda ws: set_changes(ws.child, [{**rule_change(), "why": " "}]),
                                     ["version_invalid"]),
    "manifest not JSON": (lambda ws: (ws.child / "manifest.json").write_text("{ not json"), ["version_invalid"]),
    "the validators refuse the rulebook": (lambda ws: setattr(ws, "gate", BAD_RULEBOOK), ["rulebook_invalid"]),
    "the validators refuse the wiring": (lambda ws: setattr(ws, "gate", BAD_WIRING), ["wiring_invalid"]),
    "smoke exits 1": (lambda ws: setattr(ws, "gate", FAILED_SMOKE), ["smoke_failed"]),
    "the check exits 1 with no failed record": (lambda ws: setattr(ws, "gate", gates.GateRun(1, False, [])),
                                                ["smoke_failed"]),
    "smoke times out": (lambda ws: setattr(ws, "gate", gates.GateRun(None, True, [])), ["smoke_timeout"]),
    "leak": (lambda ws: ws.edit(RULEBOOK, lambda t: t + f"# See {fixture_task('alpha', 1)}.\n"), ["leak_task_id"]),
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
    """Q-E2-4: each row gives its code; try 1 earns the repair turn, try 2 rejects with it."""
    fault, expected = CASES[case]
    fault(ws)
    first = ws.run(1)
    assert codes(first) == expected and first.repair and first.outcome is None
    second = ws.run(2)
    assert codes(second) == expected and not second.repair and second.outcome == f"rejected:{expected[0]}"


def test_q_e2_4_every_stage0_code_has_a_row():
    """Every code a round can be rejected with at stage 0 (`select.STAGE0_CODES`) is raised by a row above, but
    `no_change` (its own test) and the two leak codes `test_e2_leak.py` covers."""
    covered = {code for _, expected in CASES.values() for code in expected}
    assert covered == set(selection.STAGE0_CODES) - {"no_change", "leak_repo_name", "leak_task_text"}


def test_q_e2_4_deleted_surface_file(ws):
    """G0.6: a child without `wiring.json` fails the version check twice: the file is missing, and the manifest
    names no change of it."""
    (ws.child / WIRING).unlink()
    r = ws.run()
    assert codes(r) == ["version_invalid", "version_invalid"]
    assert [(f.file, f.id) for f in r.findings] == [(WIRING, "G0.6"), ("manifest.json", "G0.6")]
    assert "has no wiring.json" in r.findings[0].message and "names no change of wiring.json" in r.findings[1].message


def test_q_e2_4_a_child_that_changed_only_the_other_arms_file(tmp_path, leak_corpus, parent_dir):
    """CP-4 with G0.4: in a topology run a child that changed only the rulebook is refused for the file
    (`forbidden_file`) and for the plan (`surface_not_changed`)."""
    ws = Workspace(tmp_path, leak_corpus, parent_dir).good()
    ws.arm = "topology"
    r = ws.run(2)
    assert codes(r) == ["forbidden_file", "check_plan_invalid"] and r.outcome == "rejected:forbidden_file"
    assert r.findings[0].message == "rulebook.py: only wiring.json, manifest.json may change in this run"
    assert "surface_not_changed" in r.findings[1].message and r.form is None


@pytest.mark.parametrize("gate, code, start", [
    (BAD_RULEBOOK, "rulebook_invalid", "rulebook: line 14: loops are not allowed"),
    (BAD_WIRING, "wiring_invalid", "wiring: the network is not connected"),
    (FAILED_SMOKE, "smoke_failed", "smoke: 5 rule check(s) raised"),
])
def test_q_e2_4_check_failure_copies_the_record(ws, gate, code, start):
    """Q-E2-4: a finding of the host's stage 0 check carries the failed record's step and message (the validator's
    own reason); a skipped step gives no finding."""
    ws.gate = gate
    (f,) = ws.run().findings
    assert (f.id, f.code) == ("G0.6", code) and f.message.startswith(start)


def test_q_e2_4_a_check_that_reported_nothing_passes(ws):
    """`gates.NO_SMOKE`, the default of `Stage0Inputs.gate` (exit 0, no record): the version's own checks decide."""
    ws.gate = gates.NO_SMOKE
    assert ws.run().findings == []


def test_q_e2_4_baseline_commit_gone(ws):
    """Q-E2-4 / G0.2: a workspace whose baseline commit no longer exists is `outside_child`."""
    r = gates.stage0(gates.Stage0Inputs(**{**ws.inputs().__dict__, "changed_paths": None}))
    assert codes(r) == ["outside_child"]


def test_q_e2_4_no_change_rejects_at_once(tmp_path, leak_corpus, parent_dir):
    """Q-E2-4: a child identical to the parent is `rejected:no_change` at once, with no repair turn, even with
    other faults present."""
    ws = Workspace(tmp_path, leak_corpus, parent_dir)
    ws.out.pop("proposal.md")
    r = ws.run(1)
    assert codes(r) == ["no_change"] and not r.repair and r.outcome == "rejected:no_change" and r.size is None


def test_q_e2_4_three_faults_all_reported_first_in_g0_order(ws):
    """Q-E2-4: a patch with three faults reports all three; the outcome is the first in G0 order; the decision
    has `conditions: null` and every finding in `failed_checks`; `check-result.json` holds the stage 0 check's
    records, then the Evolver's, and validates against the frozen schema."""
    ws.edit(RULEBOOK, lambda t: t + f"# See {fixture_task('alpha', 1)}.\n" + lines(120))
    ws.edit("notes.md", lambda _: "more\n")
    r = ws.run(2)
    assert codes(r) == ["forbidden_file", "too_many_lines", "leak_task_id"]
    assert r.outcome == "rejected:forbidden_file"
    d = gates.decide(gates.DecisionInputs(id="c004", parent="c000", tasks=TASKS, parent_attempts=base_noise(),
                                          ancestor_attempts=[], stage0=r.findings))
    assert d["outcome"] == "rejected:forbidden_file" and d["stage"] == "stage0" and d["conditions"] is None
    assert [c["code"] for c in d["failed_checks"]] == codes(r) and d["full"] is None
    merged = gates.check_result(ws.gate.records, r.findings)
    assert merged[:3] == list(ws.gate.records) and [m["step"] for m in merged[3:]] == ["G0.4", "G0.5", "G0.7"]
    jsonschema.Draft202012Validator(json.loads((CONTRACTS / "check-result.schema.json").read_text())).validate(merged)


def test_q_e2_4_fail_then_repair(ws):
    """Q-E2-4 / EP-36: the first try fails (oversize), the repair turn fixes it, the second try passes."""
    ws.edit(RULEBOOK, lambda t: t + lines(130))
    assert codes(ws.run(1)) == ["too_many_lines"]
    ws.edit(RULEBOOK, lambda t: t.replace(lines(130), ""))
    r = ws.run(2)
    assert r.findings == [] and r.outcome is None and not r.repair


def test_stage0_codes_are_the_silo_surface():
    """`select.STAGE0_CODES` holds the Silo-Bench surface's codes, in G0 order, and no code of the rules surface,
    of check.sh or of the prompt surface."""
    assert selection.STAGE0_CODES == (
        "no_change", "duplicate_version", "missing_output", "outside_child", "forbidden_file", "too_many_lines",
        "version_too_large",
        "version_invalid", "rulebook_invalid", "wiring_invalid", "smoke_failed", "smoke_timeout", "leak_task_id",
        "leak_repo_name", "leak_task_text", "check_plan_invalid", "proposal_incomplete")
    assert not {"too_many_rule_files", "too_many_rulebook_keys", "gate_failed", "gate_timeout", "prompt_too_large",
                "prompt_invalid"} & set(selection.STAGE0_CODES)


# --------------------------------------------------------------------------------------------------- Q-E2-5

PARENT = {RULEBOOK: "".join(f"# base {i}\n" for i in range(10)).encode(), WIRING: b'{"edges": [[0, 1]]}\n',
          "manifest.json": b"{}"}
WIRING_BYTES = len(PARENT[WIRING])


def size(child: dict[str, bytes], parent: dict[str, bytes] = PARENT) -> dict:
    return gates.measure_size(parent, child)


def test_q_e2_5_example():
    """Q-E2-5: 58 lines added and one line rewritten in rulebook.py: 60 changed lines; bytes are the child's two
    files together."""
    rulebook = PARENT[RULEBOOK].replace(b"# base 3\n", b"# base three\n") + lines(58).encode()
    s = size({**PARENT, RULEBOOK: rulebook})
    assert s == {"changed_lines": 60, "version_bytes": len(rulebook) + WIRING_BYTES}
    assert gates.size_findings(s, gates.Limits()) == []


@pytest.mark.parametrize("n, code", [(120, None), (121, "too_many_lines")])
def test_q_e2_5_line_boundary(n, code):
    """Q-E2-5: 120 changed lines pass, 121 fail (the default limit)."""
    s = size({**PARENT, RULEBOOK: PARENT[RULEBOOK] + lines(n).encode()})
    assert s["changed_lines"] == n
    assert [f.code for f in gates.size_findings(s, gates.Limits())] == ([code] if code else [])


def test_q_e2_5_the_lines_of_both_files_are_summed():
    """G0.5: 100 lines added to the rulebook and 21 to the wiring are 121 changed lines; neither file alone is
    over the limit."""
    wiring = PARENT[WIRING] + lines(21).encode()
    s = size({**PARENT, RULEBOOK: PARENT[RULEBOOK] + lines(100).encode(), WIRING: wiring})
    assert s["changed_lines"] == 121
    (f,) = gates.size_findings(s, gates.Limits())
    assert f.code == "too_many_lines" and "rulebook.py and wiring.json" in f.message and f.file is None


@pytest.mark.parametrize("extra, code", [(0, None), (1, "version_too_large")])
def test_q_e2_5_byte_boundary(extra, code):
    """Q-E2-5: a version of 12000 bytes (the two files together) passes, 12001 fails (the default limit)."""
    rulebook = b"z" * (12000 - WIRING_BYTES + extra)
    s = size({**PARENT, RULEBOOK: rulebook}, parent={**PARENT, RULEBOOK: rulebook[:-1]})
    assert s["version_bytes"] == 12000 + extra
    assert [f.code for f in gates.size_findings(s, gates.Limits())] == ([code] if code else [])


def test_q_e2_5_limits_from_config_and_deletion():
    """G0.5: the limits are `config.yaml` `limits`; a deleted rulebook counts all its lines and none of its
    bytes; a manifest change adds nothing."""
    s = size({WIRING: PARENT[WIRING], "manifest.json": b'{"changes": []}'})
    assert s == {"changed_lines": 10, "version_bytes": WIRING_BYTES}
    tight = gates.Limits(changed_lines=5, version_bytes=WIRING_BYTES)
    assert [f.code for f in gates.size_findings(s, tight)] == ["too_many_lines"]
    assert [f.code for f in gates.size_findings(s, gates.Limits(changed_lines=10, version_bytes=WIRING_BYTES - 1))] \
        == ["version_too_large"]


def test_q_e2_5_new_file_counts_every_line():
    """G0.5: a parent without the file: the child's new file counts all its lines."""
    assert size({RULEBOOK: lines(7).encode()}, parent={})["changed_lines"] == 7
    assert size({WIRING: lines(3).encode(), RULEBOOK: lines(7).encode()}, parent={})["changed_lines"] == 10


def test_q_e2_4_headings_inside_code_fences_do_not_count():
    """G0.9: a `## ` line inside a fenced code block is not a heading."""
    fenced = PROPOSAL.replace("Text for change.", "Text for change.\n\n```md\n## Not a heading\n```\n\n~~~\n## No\n~~~")
    assert gates.proposal_findings(fenced.encode()) == []
    unclosed = PROPOSAL.replace("## Change", "```\n## Change")
    assert [f.code for f in gates.proposal_findings(unclosed.encode())] == ["proposal_incomplete"]
