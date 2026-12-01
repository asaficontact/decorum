"""The comparison rulebooks `c-star` and `c-open` (P1 05 W6.7; P1 06 Q-M6-9; P1 07 E-17).

Each one passes the gate on a locked copy of this repository with its real `v000-base` as the parent, and differs
from `v000-base` only in `rulebook.yaml`: `rules/`, `playbook/` and `team/` are byte-identical, `limits` and `norms`
are unchanged, and its manifest lists no rule change. Its effective values are E-17's, and its `hash version` is the
one recorded in docs/PRDs/phase-1-kernel-rules-rulebook/comparison-rulebooks.md (re-hashing gives the same value).
`c-hand` is written after the noise run (W6.7) and is not tested here yet.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
import yaml

from gate_harness import SOURCE_ROOT, Tree, reference_hash
from test_gate_check import passes

VERSIONS = SOURCE_ROOT / "decorum" / "versions"
BASE = VERSIONS / "v000-base"
RECORD = SOURCE_ROOT / "docs" / "PRDs" / "phase-1-kernel-rules-rulebook" / "comparison-rulebooks.md"
COMPARISON = ["c-star", "c-open"]


def files_of(d: Path) -> dict[str, bytes]:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def rulebook(d: Path) -> dict:
    return yaml.safe_load((d / "rulebook.yaml").read_text())


def value(rb: dict, thread_type: str, key: str):
    """The value a thread of `thread_type` gets for `key`: the type's own value, else the forum value (R-5)."""
    own = rb["thread_types"][thread_type]
    return own[key] if key in own else rb["forum"][key]


@pytest.mark.parametrize("name", COMPARISON)
def test_comparison_rulebook_passes_the_gate(real_tree: Tree, name: str):
    dest = real_tree.version(name)
    shutil.copytree(VERSIONS / name, dest)
    assert real_tree.manifest(name)["kernel_sha256"] == real_tree.lock()["kernel_sha256"]
    res = real_tree.check(dest)
    passes(res)
    assert "19 test files passed" in res.one("rule_tests")["message"], res.one("rule_tests")


@pytest.mark.parametrize("name", COMPARISON)
def test_comparison_rulebook_differs_from_the_base_only_in_rulebook_values(name: str):
    d = VERSIONS / name
    assert sorted(p.name for p in d.iterdir()) == sorted(p.name for p in BASE.iterdir())
    for entry in ("rules", "playbook", "team"):
        assert files_of(d / entry) == files_of(BASE / entry), entry
    assert (d / "rulebook.yaml").read_bytes() != (BASE / "rulebook.yaml").read_bytes()
    mine, base = rulebook(d), rulebook(BASE)
    assert mine["limits"] == base["limits"] and mine["norms"] == base["norms"]
    assert sorted(mine) == sorted(base)
    m = json.loads((d / "manifest.json").read_text())
    assert (m["name"], m["parent"], m["parent_sha256"]) == (name, "v000-base", reference_hash.hash_version(BASE))
    assert m["scores"] == []
    assert m["changes"] and {c["component"] for c in m["changes"]} <= {"rulebook", "thread_type"}


def test_c_star_values_are_e17():
    rb = rulebook(VERSIONS / "c-star")
    assert list(rb["thread_types"]) == ["work"]  # no general thread, and none can be opened
    assert rb["forum"]["thread.create"] == "manager"
    assert value(rb, "work", "thread.join") == "assigned"
    assert value(rb, "work", "thread.read") == "participants"
    assert not any(t["auto_open"] or t["auto_join"] for t in rb["thread_types"].values())


def test_c_open_values_are_e17():
    rb = rulebook(VERSIONS / "c-open")
    assert [t for t, v in rb["thread_types"].items() if v["auto_open"]] == ["general"]
    assert value(rb, "general", "thread.notify") == "all"
    assert rb["forum"]["thread.create"] == "open"
    assert all(value(rb, t, "thread.join") == "open" for t in rb["thread_types"])
    assert rb["forum"]["task.assign"] == "self_claim"
    assert rb["forum"]["plan.amend"] == "any"
    base = rulebook(BASE)
    changed = {k for k in base["forum"] if base["forum"][k] != rb["forum"][k]}
    assert changed == {"thread.create", "task.assign", "plan.amend"}


def test_recorded_hashes_are_current():
    recorded = dict(re.findall(r"^\| `([a-z0-9-]+)` \| `([0-9a-f]{64})` \|$", RECORD.read_text(), flags=re.M))
    assert sorted(recorded) == sorted(["v000-base", *COMPARISON])
    for name, sha in recorded.items():
        assert reference_hash.hash_version(VERSIONS / name) == sha, name
