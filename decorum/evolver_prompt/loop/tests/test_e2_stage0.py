"""Q-E2-4 and Q-E2-5 on the prompt surface (docs/PRDs/evolver-prompt/PLAN.md 4.2): the stage 0 driver on a lead
base and a child in a workspace repository, every reason code of stage 0, the repair turn and the merged
`check-result.json` (`03` section 3, G0.1 to G0.9; `02` EA-12). The child may change only `playbook/lead.md` and
`manifest.json`; G0.5 sizes the prompt, G0.6 checks it (no check.sh) and copies the faux lead smoke's result."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest

from conftest import CONTRACTS
from e2_helpers import (LEAD, PLAN, TASKS, base_noise, corpus, fixture_task, lead_base, prompt_change, set_changes,
                        summ)
from loop import gates, hashes, version_dir
from loop import select as selection

CHILD = "v004-r1"
PROPOSAL = "".join(f"## {h}\n\nText for {h.lower()}.\n\n" for h in gates.PROPOSAL_HEADINGS)
SMOKE_PASS = {"step": "lead_smoke", "status": "pass", "code": None, "message": "faux lead trial valid; 3 spawns",
              "file": None, "line": None, "key": None, "seconds": 0}
PASSING_SMOKE = gates.GateRun(0, False, [SMOKE_PASS])
FAILED_SMOKE = gates.GateRun(1, False, [{**SMOKE_PASS, "status": "fail", "code": "invalid_trial",
                                         "message": "summary.json valid False, validity 'infra_invalid'"}])
GOOD_LINES = "".join(f"Delegate testing, step {i}: spawn a tester subagent that runs the tests.\n" for i in range(3))
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *GIT_ID, "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout


@pytest.fixture(scope="module")
def parent_dir(tmp_path_factory) -> Path:
    return lead_base(tmp_path_factory.mktemp("parent"))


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
        self.gate = PASSING_SMOKE

    def good(self) -> "Workspace":
        """The good change: three lines added to the lead's prompt, and the manifest's `prompt` change entry (a
        child starts with no changes: new_version.sh)."""
        self.edit(LEAD, lambda t: t + GOOD_LINES)
        set_changes(self.child, [prompt_change()])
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
            parent_files=version_dir.read_version(self.parent_dir), child_files=version_dir.read_version(self.child),
            parent_sha256=hashes.hash_version(self.parent_dir), child_sha256=hashes.hash_version(self.child),
            gate=self.gate, corpus=self.corpus, classes=selection.classes(base_noise(), [], TASKS),
            evolve_tasks=TASKS, parent_traces=traces)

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
    assert r.size == {"changed_lines": 3, "prompt_bytes": len((ws.child / LEAD).read_bytes())}
    assert r.form == "appearance"


def lines(n: int, tag: str = "x") -> str:
    return "".join(f"{tag} line {i}\n" for i in range(n))


CASES = {
    "proposal missing": (lambda ws: ws.out.pop("proposal.md"), ["missing_output"]),
    "plan empty": (lambda ws: ws.out.update({"check_plan.json": b""}), ["missing_output"]),
    "plan not JSON": (lambda ws: ws.out.update({"check_plan.json": b"{not json"}), ["missing_output"]),
    "tracked file outside": (lambda ws: (ws.parent / LEAD).write_text("changed\n"), ["outside_child"]),
    "new file beside the child": (lambda ws: (ws.child.parent / "notes.md").write_text("x\n"), ["outside_child"]),
    "rulebook changed": (lambda ws: ws.edit("rulebook.yaml", lambda t: t.replace("team.min: 3", "team.min: 4")),
                         ["forbidden_file"]),
    "rule file changed": (lambda ws: ws.edit("rules/task.close.ts", lambda t: t + "// more\n"), ["forbidden_file"]),
    "member playbook changed": (lambda ws: ws.edit("playbook/member.md", lambda t: t + "more\n"), ["forbidden_file"]),
    "team changed": (lambda ws: ws.edit("team/tester.md", lambda t: t + "more\n"), ["forbidden_file"]),
    "notes.md in the child": (lambda ws: ws.edit("notes.md", lambda _: "x\n"), ["forbidden_file"]),
    "121 changed lines": (lambda ws: ws.edit(LEAD, lambda t: t + lines(118)), ["too_many_lines"]),  # 3 + 118
    "prompt over 6000 bytes": (lambda ws: ws.edit(LEAD, lambda t: t + "y" * 6000 + "\n"), ["prompt_too_large"]),
    "template syntax": (lambda ws: ws.edit(LEAD, lambda t: t + "Use {{ max_subagents }} subagents.\n"),
                        ["prompt_invalid"]),
    "jinja comment": (lambda ws: ws.edit(LEAD, lambda t: t + "{# note #}\n"), ["prompt_invalid"]),
    "not UTF-8": (lambda ws: (ws.child / LEAD).write_bytes((ws.child / LEAD).read_bytes() + b"\xff\xfe\n"),
                  ["prompt_invalid"]),
    "manifest names no prompt change": (lambda ws: set_changes(ws.child, [{**prompt_change(), "component": "rule"}]),
                                        ["prompt_invalid"]),
    "smoke exits 1": (lambda ws: setattr(ws, "gate", FAILED_SMOKE), ["smoke_failed"]),
    "smoke times out": (lambda ws: setattr(ws, "gate", gates.GateRun(None, True, [])), ["smoke_timeout"]),
    "leak": (lambda ws: ws.edit(LEAD, lambda t: t + f"See {fixture_task('alpha', 1)}.\n"), ["leak_task_id"]),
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


def test_q_e2_4_deleted_prompt(ws):
    """G0.6 and CP-4: a child without `playbook/lead.md` fails the prompt check and the check plan."""
    (ws.child / LEAD).unlink()
    r = ws.run()
    assert codes(r) == ["prompt_invalid", "check_plan_invalid"]
    assert "has no playbook/lead.md" in r.findings[0].message and "prompt_not_changed" in r.findings[1].message


def test_q_e2_4_template_finding_names_the_line(ws):
    """G0.6: the template-syntax finding names the file and the line."""
    ws.edit(LEAD, lambda t: t + "{% if x %}\n")
    (f,) = ws.run().findings
    assert (f.id, f.file, f.line) == ("G0.6", LEAD, len((ws.child / LEAD).read_text().splitlines()))


def test_q_e2_4_smoke_failure_copies_the_record(ws):
    """Q-E2-4: `smoke_failed` carries the smoke's failed record."""
    ws.gate = FAILED_SMOKE
    (f,) = ws.run().findings
    assert f.id == "G0.6" and f.message.startswith("lead_smoke: summary.json valid False") \
        and f.message.endswith("[invalid_trial]")


def test_q_e2_4_no_smoke_passes(ws):
    """`stage0.smoke: false`: the host passes `gates.NO_SMOKE` and the prompt check alone decides."""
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
    has `conditions: null` and every finding in `failed_checks`; `check-result.json` holds the smoke's records,
    then the Evolver's, and validates against the frozen schema."""
    ws.edit(LEAD, lambda t: t + f"See {fixture_task('alpha', 1)}.\n" + lines(120))
    ws.edit("playbook/member.md", lambda t: t + "more\n")
    r = ws.run(2)
    assert codes(r) == ["forbidden_file", "too_many_lines", "leak_task_id"]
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
    ws.edit(LEAD, lambda t: t + lines(130))
    assert codes(ws.run(1)) == ["too_many_lines"]
    ws.edit(LEAD, lambda t: t.replace(lines(130), ""))
    r = ws.run(2)
    assert r.findings == [] and r.outcome is None and not r.repair


def test_stage0_codes_are_the_prompt_surface():
    """`select.STAGE0_CODES` holds the prompt surface's codes, no rule-surface or check.sh code."""
    assert {"too_many_lines", "prompt_too_large", "prompt_invalid", "smoke_failed", "smoke_timeout"} <= \
        set(selection.STAGE0_CODES)
    assert not {"too_many_rule_files", "too_many_rulebook_keys", "gate_failed", "gate_timeout"} & \
        set(selection.STAGE0_CODES)


# --------------------------------------------------------------------------------------------------- Q-E2-5

PARENT = {LEAD: "".join(f"base {i}\n" for i in range(10)).encode(), "manifest.json": b"{}"}


def size(child: dict[str, bytes], parent: dict[str, bytes] = PARENT) -> dict:
    return gates.measure_size(parent, child)


def test_q_e2_5_example():
    """Q-E2-5: 58 lines added and one line rewritten in lead.md: 60 changed lines; bytes are the child's."""
    prompt = PARENT[LEAD].replace(b"base 3\n", b"base three\n") + lines(58).encode()
    s = size({**PARENT, LEAD: prompt})
    assert s == {"changed_lines": 60, "prompt_bytes": len(prompt)}
    assert gates.size_findings(s, gates.Limits()) == []


@pytest.mark.parametrize("n, code", [(120, None), (121, "too_many_lines")])
def test_q_e2_5_line_boundary(n, code):
    """Q-E2-5: 120 changed lines pass, 121 fail (the default limit)."""
    s = size({**PARENT, LEAD: PARENT[LEAD] + lines(n).encode()})
    assert s["changed_lines"] == n
    assert [f.code for f in gates.size_findings(s, gates.Limits())] == ([code] if code else [])


@pytest.mark.parametrize("extra, code", [(0, None), (1, "prompt_too_large")])
def test_q_e2_5_byte_boundary(extra, code):
    """Q-E2-5: a prompt of 6000 bytes passes, 6001 fails (the default limit)."""
    prompt = b"z" * (6000 + extra)
    s = size({**PARENT, LEAD: prompt}, parent={**PARENT, LEAD: prompt[:-1]})
    assert s["prompt_bytes"] == 6000 + extra
    assert [f.code for f in gates.size_findings(s, gates.Limits())] == ([code] if code else [])


def test_q_e2_5_limits_from_config_and_deletion():
    """G0.5: the limits are `config.yaml` `limits`; a deleted prompt counts all its lines and 0 bytes; a manifest
    change adds nothing."""
    s = size({"manifest.json": b'{"changes": []}'})
    assert s == {"changed_lines": 10, "prompt_bytes": 0}
    tight = gates.Limits(changed_lines=5, prompt_bytes=10)
    assert [f.code for f in gates.size_findings(s, tight)] == ["too_many_lines"]


def test_q_e2_5_new_prompt_counts_every_line():
    """G0.5: a parent without lead.md (v000-base): the child's new prompt counts all its lines."""
    assert size({LEAD: lines(7).encode()}, parent={})["changed_lines"] == 7


def test_q_e2_4_headings_inside_code_fences_do_not_count():
    """G0.9: a `## ` line inside a fenced code block is not a heading."""
    fenced = PROPOSAL.replace("Text for change.", "Text for change.\n\n```md\n## Not a heading\n```\n\n~~~\n## No\n~~~")
    assert gates.proposal_findings(fenced.encode()) == []
    unclosed = PROPOSAL.replace("## Change", "```\n## Change")
    assert [f.code for f in gates.proposal_findings(unclosed.encode())] == ["proposal_incomplete"]
