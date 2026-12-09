"""WE6.2 (06; 07 Q-E6-2, last criterion): `hash tree` and `hash kernel` come from the kernel's `main.ts hash` when the
tree has that command, else from the Python reference, and the two agree. `hash version` is this arm's own: the
reference's framing of a Silo version's `rulebook.py` and `wiring.json` (`paths.VERSION_ENTRIES`), never the
kernel's (which frames phase 1's rule files), so it needs no node and does not change with one.

The command exists on this branch since `phase1-m3` (W3.1; `hash tree` too), so these tests carry no marker: they
need a `node` that runs the kernel's `.ts` files (22.18 or later; the kernel's engines field asks for 24.5), as the
runtime and gate suites do. With none, `hashes.py` falls back to the reference and the first test fails, naming why.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from conftest import CONTRACTS, EVOLVER, FIXTURES, LOOP_FIXTURES
from loop import hashes, paths

DECORUM = EVOLVER.parent
SILO_BASE = EVOLVER / "versions" / "v000-silo-base"
# `hash version` of the Silo base: recorded by the fixture trial and the manifests of its children (parent_sha256);
# a change of the framing would make every archived run and every child's manifest disagree with its version.
SILO_BASE_SHA = "ad56167246cb160832f882223f4d27df244f865ec145fbb662503a7d01e4cae0"
VERSIONS = sorted(p for p in FIXTURES.iterdir() if p.is_dir() and (p / "manifest.json").is_file())
TREES = sorted(p for p in FIXTURES.iterdir() if p.name.startswith("trial-")) + [CONTRACTS / "tests",
                                                                                 FIXTURES / "kernel.lock"]


def test_this_tree_takes_its_hashes_from_main_ts():
    """The tree's main.ts has the command (cli.md section 4), so `hashes.py` uses it."""
    assert hashes.kernel_main(DECORUM) is not None
    assert hashes.implementation(DECORUM) == "kernel", hashes.unusable_reason()  # names the Node version needed


@pytest.mark.parametrize("version", VERSIONS, ids=lambda p: p.name)
def test_the_kernels_hash_version_equals_the_reference_on_the_contract_fixture_versions(version):
    """The shared implementations still agree on phase 1's versions; this arm's `hash version` is neither: a phase 1
    version holds neither of the two Silo files, so it frames nothing."""
    got = hashes.kernel_hash("version", version)
    assert got == hashes.reference_hash("version", version)
    ref = hashes._ref()
    assert hashes.hash_version(version) == ref._digest(ref._entries(version, paths.VERSION_ENTRIES)) != got


def test_hash_version_frames_the_rulebook_and_the_wiring_as_the_reference_does(tmp_path):
    ref = hashes._ref()
    assert paths.VERSION_ENTRIES == ("rulebook.py", "wiring.json")
    assert hashes.hash_version(SILO_BASE) == ref._digest(ref._entries(SILO_BASE, paths.VERSION_ENTRIES))
    assert hashes.hash_version(SILO_BASE) != hashes.reference_hash("version", SILO_BASE)  # not phase 1's framing


def test_hash_version_of_the_silo_base_is_its_recorded_value():
    """The value the fixture trial (`trial-silo`, a team run under the base) records, as every child's manifest
    does as its `parent_sha256`."""
    assert hashes.hash_version(SILO_BASE) == SILO_BASE_SHA
    summary = (LOOP_FIXTURES / "trial-silo" / "agent" / "decorum" / "summary.json").read_text()
    assert f'"sha256": "{SILO_BASE_SHA}"' in summary


@pytest.mark.parametrize("path", TREES, ids=lambda p: p.name)
def test_hash_tree_kernel_equals_reference_on_the_contract_fixtures(path):
    got = hashes.kernel_hash("tree", path)
    assert got == hashes.reference_hash("tree", path)
    assert hashes.hash_tree(path) == got


def test_hash_kernel_kernel_equals_reference_on_this_tree():
    got = hashes.kernel_hash("kernel", DECORUM)
    assert got == hashes.reference_hash("kernel", DECORUM)
    assert hashes.hash_kernel(DECORUM) == got


def test_kernel_equals_reference_on_the_layouts_test_vectors():
    """The vector trees of layouts.md (block `json hash-vectors`), built as the reference's selftest builds them:
    both implementations print the expected value."""
    ref = hashes._ref()
    vectors = ref.vectors_from_layouts(CONTRACTS / "layouts.md")
    with tempfile.TemporaryDirectory() as tmp:
        for name, spec in vectors["trees"].items():
            ref.build_tree(spec, Path(tmp) / name)
        for case in vectors["expected"]:
            target = Path(tmp) / case["tree"] / case["path"]
            if case["command"] == "kernel":
                continue  # `hash kernel` hashes the tree main.ts lies in: compared on this tree above
            assert hashes.kernel_hash(case["command"], target) == case["sha256"], case
            assert hashes.reference_hash(case["command"], target) == case["sha256"], case


def test_a_tree_without_the_command_uses_the_reference(tmp_path):
    """The loop tests' stand-in kernels (a main.ts with no `hash` command) are hashed by the reference."""
    decorum = tmp_path / "decorum"
    (decorum / "kernel" / "src").mkdir(parents=True)
    (decorum / "kernel" / "src" / "main.ts").write_text("// stand-in kernel\n")
    (decorum / "prompts").mkdir()
    (decorum / "prompts" / "manager.md").write_text("stand-in prompt\n")
    assert hashes.kernel_main(decorum) is None and hashes.implementation(decorum) == "reference"
    assert hashes.hash_kernel(decorum) == hashes.reference_hash("kernel", decorum)


def test_a_node_that_cannot_run_the_command_falls_back_to_the_reference(monkeypatch):
    monkeypatch.setenv("DECORUM_NODE", "/usr/bin/false")
    assert hashes.hash_version(SILO_BASE) == SILO_BASE_SHA  # no node involved
    assert hashes.hash_tree(FIXTURES / "v900-fixture") == hashes.reference_hash("tree", FIXTURES / "v900-fixture")
    assert hashes.implementation(DECORUM) == "reference"
    with pytest.raises(RuntimeError, match="node cannot run .* needs Node 22.18 or later"):
        hashes.kernel_hash("version", FIXTURES / "v900-fixture")
    assert "Node 22.18 or later" in hashes.unusable_reason()


def test_a_missing_path_is_the_reference_s_hash_error(tmp_path):
    """A missing path raises the reference's HashError (the command exits 2 on it, cli.md section 4)."""
    with pytest.raises(hashes._ref().HashError, match="no such"):
        hashes.hash_version(tmp_path / "absent")
    with pytest.raises(hashes._ref().HashError):
        hashes.hash_tree(tmp_path / "absent")
    with pytest.raises(hashes._ref().HashError):
        hashes.hash_kernel(tmp_path / "absent")
