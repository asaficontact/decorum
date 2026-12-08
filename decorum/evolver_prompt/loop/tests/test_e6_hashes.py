"""WE6.2 (06; 07 Q-E6-2, last criterion): the content hashes come from the kernel's `main.ts hash` when the tree has
that command, else from the Python reference, and the two agree.

The command exists on this branch since `phase1-m3` (W3.1; `hash tree` too), so these tests carry no marker: they
need a `node` that runs the kernel's `.ts` files (22.18 or later; the kernel's engines field asks for 24.5), as the
runtime and gate suites do. With none, `hashes.py` falls back to the reference and the first test fails, naming why.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from conftest import CONTRACTS, EVOLVER, FIXTURES
from loop import hashes

DECORUM = EVOLVER.parent
VERSIONS = sorted(p for p in FIXTURES.iterdir() if p.is_dir() and (p / "manifest.json").is_file())
TREES = sorted(p for p in FIXTURES.iterdir() if p.name.startswith("trial-")) + [CONTRACTS / "tests",
                                                                                 FIXTURES / "kernel.lock"]


def test_this_tree_takes_its_hashes_from_main_ts():
    """The tree's main.ts has the command (cli.md section 4), so `hashes.py` uses it."""
    assert hashes.kernel_main(DECORUM) is not None
    assert hashes.implementation(DECORUM) == "kernel", hashes.unusable_reason()  # names the Node version needed


@pytest.mark.parametrize("version", VERSIONS, ids=lambda p: p.name)
def test_hash_version_kernel_equals_reference_on_the_fixture_versions(version):
    got = hashes.kernel_hash("version", version)
    assert got == hashes.reference_hash("version", version)
    assert hashes.hash_version(version) == got


def test_hash_version_of_v900_fixture_is_the_contract_value():
    """The value the rewards-file example and cli.md 6.2 name."""
    assert hashes.hash_version(FIXTURES / "v900-fixture") == \
        "bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539"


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
    assert hashes.hash_version(FIXTURES / "v900-fixture") == hashes.reference_hash("version", FIXTURES / "v900-fixture")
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
