"""Q-M6-8: the Evolver READMEs, guides and references (P1 06 Q-M6-8; P1 07 E-9, E-10, E-4a; P1 05 W6.9, W6.6).

- Every shell block that can run without a key runs and exits 0 (`docs_commands.py`; annotated blocks are skipped by
  rule and listed in the report).
- The textual checks of Q-M6-8: the forbidden strings; every tool and every rulebook key named; the guides and the
  references link to no path under `evolver/` the proposer cannot read and tell no reader to write under
  `evolver/hook-requests/`; `state.decisions` named with its field `effect`; `check.sh --workspace`, the three
  `status` values and the two forms of expected decision described; `allow` never offered as an expected effect; no
  gate run in a git worktree. Also E-9's 300-line limit per guide, E-10's "not generated" mark, the reference
  rulebook against `v000-base`'s rule files, and the word "manager", never "authority".

No skip or xfail (the gate suite's rule): a missing file or tool is a failure.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from docs_commands import EVOLVER, GUIDE_FILES, README, REFERENCE_FILES, SOURCE_ROOT, doc_files, run_all  # noqa: E402

GUIDES = [EVOLVER / "guides" / f for f in GUIDE_FILES]
REFERENCES = [EVOLVER / "reference" / f for f in REFERENCE_FILES]
READMES_AND_GUIDES = [README, *GUIDES]
PROPOSER_READABLE_DOCS = [*GUIDES, *REFERENCES]
V000 = SOURCE_ROOT / "decorum" / "versions" / "v000-base"

# Every tool after M4 (P1 04 section 1): pi's coding tools and the forum tools.
TOOLS = [
    "read", "bash", "edit", "write", "grep", "find", "ls",
    "post", "read_thread", "list_threads", "list_tasks", "open_thread", "join_thread", "wait",
    "submit_plan", "amend_plan", "assign_task", "reopen_task", "close_thread", "decide", "merge_member",
    "claim_task", "close_task", "propose_task",
]
FORBIDDEN = ["assign_workers", "finish(", "RULEBOOK=", "enforce.ts", "--repeats", "--canary"]
# Under decorum/evolver/, the proposer reads exactly these (P1 07 E-4a).
READABLE_EVOLVER = ("guides", "reference", "contracts", "check.sh", "new_version.sh", "kernel.lock")


def text(p: Path) -> str:
    return p.read_text()


def test_every_documentation_file_exists():
    missing = [str(p.relative_to(SOURCE_ROOT)) for p in doc_files() if not p.is_file()]
    assert not missing, f"documentation files missing: {missing}"


def test_every_command_without_a_key_exits_zero(tmp_path):
    report = run_all(tmp_path)
    print(report.text())
    failed = report.of("failed")
    assert not failed, "command blocks that exited non-zero:\n" + report.text()
    assert len(report.of("ran")) >= 10, "too few command blocks ran:\n" + report.text()
    # The worked example of guide 02 is written and its commands run.
    assert any(o.block.doc.name == "02-writing-a-rule.md" for o in report.of("written")), report.text()


@pytest.mark.parametrize("doc", doc_files(), ids=lambda p: str(p.relative_to(EVOLVER)))
def test_no_forbidden_string(doc):
    body = text(doc)
    found = [f for f in FORBIDDEN if f in body]
    assert not found, f"{doc.relative_to(SOURCE_ROOT)} contains {found}"


@pytest.mark.parametrize("doc", doc_files(), ids=lambda p: str(p.relative_to(EVOLVER)))
def test_manager_never_authority(doc):
    assert not re.search(r"\bauthority\b", text(doc), re.IGNORECASE), f"{doc.relative_to(SOURCE_ROOT)} says 'authority'; use 'manager'"


def test_every_tool_is_named():
    body = "\n".join(text(p) for p in READMES_AND_GUIDES)
    missing = [t for t in TOOLS if f"`{t}`" not in body]
    assert not missing, f"tools the READMEs and guides do not name: {missing}"


def rulebook_keys() -> list[str]:
    rb = yaml.safe_load((V000 / "rulebook.yaml").read_text())
    keys = list(rb["forum"])
    for values in rb["thread_types"].values():
        keys += [k for k in values if k != "description" and k not in keys]
    return keys


def test_every_rulebook_key_is_named():
    keys = rulebook_keys()
    assert len(keys) >= 25, keys  # 19 forum keys, 2 kernel options and 4 rule keys per thread type
    body = "\n".join(text(p) for p in READMES_AND_GUIDES)
    missing = [k for k in keys if f"`{k}`" not in body]
    assert not missing, f"rulebook keys the READMEs and guides do not name: {missing}"
    ref = text(EVOLVER / "reference" / "rulebook.md")
    missing_ref = [k for k in keys if f"### `{k}`" not in ref]
    assert not missing_ref, f"keys without a section in reference/rulebook.md: {missing_ref}"


LINK = re.compile(r"\]\(([^)\s]+)\)")
CODE = re.compile(r"`([^`\n]+)`")


@pytest.mark.parametrize("doc", PROPOSER_READABLE_DOCS, ids=lambda p: str(p.relative_to(EVOLVER)))
def test_links_only_to_proposer_readable_paths(doc):
    problems = []
    body = text(doc)
    for target in LINK.findall(body):
        if re.match(r"^[a-z]+://", target) or target.startswith("#"):
            continue
        resolved = (doc.parent / target.split("#")[0]).resolve()
        rel = resolved.relative_to(SOURCE_ROOT).as_posix() if resolved.is_relative_to(SOURCE_ROOT) else str(resolved)
        if rel.startswith("decorum/evolver/"):
            if not rel.removeprefix("decorum/evolver/").startswith(READABLE_EVOLVER):
                problems.append(f"link to {rel}")
        elif not rel.startswith(("decorum/kernel/", "decorum/prompts/", "decorum/versions/")):
            problems.append(f"link to {rel}")
        if not resolved.exists():
            problems.append(f"broken link {target}")
    for code in CODE.findall(body):
        for path in re.findall(r"(?:^|[\s(])((?:decorum/)?evolver/[^\s`)]*)", code):
            under = path.removeprefix("decorum/").removeprefix("evolver/")
            if under and not under.startswith(READABLE_EVOLVER):
                problems.append(f"names {path}")
    assert not problems, f"{doc.relative_to(SOURCE_ROOT)}: {problems}"


@pytest.mark.parametrize("doc", PROPOSER_READABLE_DOCS, ids=lambda p: str(p.relative_to(EVOLVER)))
def test_no_reader_told_to_write_under_hook_requests(doc):
    assert "evolver/hook-requests" not in text(doc), f"{doc.relative_to(SOURCE_ROOT)} names evolver/hook-requests/"


def test_state_decisions_field_is_effect():
    lines = [l for p in PROPOSER_READABLE_DOCS for l in text(p).splitlines() if "state.decisions" in l]
    assert lines, "no guide or reference names state.decisions"
    assert any("`effect`" in l for l in lines), f"state.decisions is not named with its field `effect`: {lines}"
    assert "`state.decisions`" in text(EVOLVER / "reference" / "state.md")
    for p in PROPOSER_READABLE_DOCS:
        assert not re.search(r"decisions\[[^\]]*\]\.(kind|outcome|decision)\b", text(p)), p


def test_required_topics():
    readme = text(EVOLVER / "guides" / "README.md")
    g03 = text(EVOLVER / "guides" / "03-reading-a-trace.md")
    g04 = text(EVOLVER / "guides" / "04-checking-and-evaluating.md")
    assert "check.sh" in readme and "--workspace" in readme and "--out" in readme
    assert "--workspace" in g04
    for status in ("`pass`", "`fail`", "`skip`"):
        assert status in g04, f"guide 04 does not name the status {status}"
    for doc, name in ((readme, "guides/README.md"), (g03, "guide 03")):
        assert "min_count" in doc and "max_count" in doc, f"{name} does not describe both forms of expected decision"
        assert "Appearance" in doc and "Removal" in doc, f"{name} does not name the two forms"


@pytest.mark.parametrize("doc", doc_files(), ids=lambda p: str(p.relative_to(EVOLVER)))
def test_allow_never_offered_as_expected_effect(doc):
    body = text(doc)
    assert not re.search(r"""["']?effect["']?\s*:\s*["']?allow\b""", body), f"{doc.relative_to(SOURCE_ROOT)} offers allow as an effect"


@pytest.mark.parametrize("doc", doc_files(), ids=lambda p: str(p.relative_to(EVOLVER)))
def test_gate_never_run_in_a_git_worktree(doc):
    body = text(doc)
    assert "git worktree add" not in body
    bad = [l for l in body.splitlines() if "check.sh" in l and "worktree" in l]
    assert not bad, f"{doc.relative_to(SOURCE_ROOT)}: {bad}"


@pytest.mark.parametrize("doc", GUIDES, ids=lambda p: p.name)
def test_guide_under_300_lines(doc):
    n = len(text(doc).splitlines())
    assert n < 300, f"{doc.name} has {n} lines (E-9: under 300)"


@pytest.mark.parametrize("doc", REFERENCES, ids=lambda p: p.name)
def test_reference_marked_not_generated(doc):
    assert "Not generated" in text(doc), f"{doc.name} is hand-written and must say so (E-10, owner cut 2)"


DESCRIBE_DUMP = r"""
import { readdirSync } from "node:fs";
import { join } from "node:path";
const [kernel, dir] = process.argv.slice(1);
const t = await import(join(kernel, "src/testing.ts"));
const o = await import(join(kernel, "src/options.ts"));
const out = [];
for (const f of readdirSync(dir).filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts")).sort()) {
  const r = t.loadRuleFile(join(dir, f));
  const values = r.value.kind === "int" ? [r.default] : t.valuesOf(r);
  out.push({ key: r.key, enforcement: r.enforcement, sentences: values.map((v) => t.describeValue(r, v)) });
}
for (const opt of o.KERNEL_OPTIONS) {
  const values = opt.value.kind === "enum" ? opt.value.values : opt.value.kind === "bool" ? [true, false] : [opt.default];
  out.push({ key: opt.key, enforcement: null, sentences: values.map((v) => (typeof opt.describe === "function" ? opt.describe(v) : opt.describe[String(v)])) });
}
console.log(JSON.stringify(out));
"""


def test_reference_rulebook_matches_v000_base():
    kernel = SOURCE_ROOT / "decorum" / "kernel"
    r = subprocess.run(
        ["node", "--input-type=module", "-e", DESCRIBE_DUMP, "--", str(kernel), str(V000 / "rules")],
        capture_output=True, text=True, timeout=120,
    )
    assert r.returncode == 0, r.stderr
    entries = json.loads(r.stdout)
    assert len([e for e in entries if e["enforcement"] is not None]) == 19, [e["key"] for e in entries]
    ref = text(EVOLVER / "reference" / "rulebook.md")
    problems = []
    for e in entries:
        if f"### `{e['key']}`" not in ref:
            problems.append(f"no section for {e['key']}")
        if e["enforcement"] is not None and f"Enforcement `{e['enforcement']}`" not in ref.split(f"### `{e['key']}`")[-1].split("### ")[0]:
            problems.append(f"{e['key']}: enforcement {e['enforcement']} not stated")
        for s in e["sentences"]:
            if s not in ref:
                problems.append(f"{e['key']}: sentence missing: {s}")
    assert not problems, problems
