"""Content hashes: `hash kernel`, `hash version`, `hash tree` (contracts/layouts.md).

Until `phase1-m4` the Python reference implementation in `contracts/tests/reference_hash.py` is the stand-in
(06 decision 6, CHANGELOG "The freeze"); from E6 on the version hash comes from `main.ts hash version` (WE6.2).
Every caller goes through this module so the switch happens in one place.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

EVOLVER = Path(__file__).resolve().parents[1]
_REFERENCE = EVOLVER / "contracts" / "tests" / "reference_hash.py"
_module: ModuleType | None = None


def _ref() -> ModuleType:
    global _module
    if _module is None:
        spec = importlib.util.spec_from_file_location("decorum_reference_hash", _REFERENCE)
        assert spec and spec.loader, f"cannot load {_REFERENCE}"
        mod = importlib.util.module_from_spec(spec)
        # No bytecode under a hash-locked path (contracts/tests is hash-locked; __pycache__ would change hash tree).
        prev = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = prev
        _module = mod
    return _module


def hash_tree(path: str | os.PathLike) -> str:
    return _ref().hash_tree(path)


def hash_version(version_dir: str | os.PathLike) -> str:
    return _ref().hash_version(version_dir)


def hash_kernel(decorum_root: str | os.PathLike) -> str:
    """`decorum_root` is the folder that holds `kernel/` and `prompts/` (the repository's `decorum/`)."""
    return _ref().hash_kernel(decorum_root)
