"""Content hashes: `hash kernel`, `hash version`, `hash tree` (contracts/layouts.md section 4, cli.md section 4).

From E6 on (WE6.2) a hash comes from the kernel's own command, `node decorum/kernel/src/main.ts hash ...`, whenever
the tree holds a `main.ts` with that command and a `node` that runs it; otherwise from the Python reference
implementation `contracts/tests/reference_hash.py`, the stand-in of 06 decision 6. The two agree by contract
(cli.md section 4; `test_e6_hashes.py` compares them on the contract fixtures). Every caller goes through this
module, so the choice is made in one place.

- `hash kernel` of a `decorum/` folder runs that tree's own `main.ts` (the command hashes "the kernel of the tree
  `main.ts` lies in"); a tree whose `main.ts` has no `hash` command (the loop tests' stand-in kernels) is hashed by
  the reference.
- `hash version` and `hash tree` run the `main.ts` of the tree this module lies in.
- `node` is `DECORUM_NODE`, else `node` on PATH (as `base_forum/scripts/job_record.py`). The kernel's hash command
  loads no npm package (main.ts says so), so no `npm ci` is needed; it needs a node that runs `.ts` files (22.18 or
  later). A node that cannot run the command (missing, too old) is noted once per process and the reference is
  used; `implementation()` says which one is in use.
- A missing path or another refusal of the command (exit 2) raises the reference's `HashError` with the kernel's
  reason, as the reference itself would.
- Speed: a node start costs about 60 ms and the loop hashes the same folders many times, so within one process the
  kernel's answer is remembered per content, keyed by the reference's hash of the same files (computed in process
  first). Equal reference hashes mean the same hashed files, so the kernel's answer for them is the same; the only
  way a remembered answer could be wrong is the two implementations hashing different files, which is exactly the
  disagreement `test_e6_hashes.py` fails on.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

from loop import paths

EVOLVER = Path(__file__).resolve().parents[1]
DECORUM = EVOLVER.parent
_REFERENCE = DECORUM.parent / paths.CONTRACTS_REL / "tests" / "reference_hash.py"  # shared (phase 1's)
TIMEOUT_SEC = 60.0
NODE_NEEDED = ("main.ts hash needs Node 22.18 or later (it runs .ts files by type stripping; the kernel's engines field "
               "asks for 24.5): put one first on PATH or set DECORUM_NODE")
_HEX64 = re.compile(r"[0-9a-f]{64}\n")
# A main.ts with the hash command of cli.md section 4 says so in its header and dispatches `hash` (phase 1 W3.1).
_COMMAND_MARKS = ("hash kernel | hash version", "hashMain")
_module: ModuleType | None = None
_node_unusable: dict[str, str] = {}  # node binary -> why it could not run the command (once per process)
_has_command: dict[Path, bool] = {}
_answers: dict[tuple[Path, str, str], str] = {}  # (main.ts, kind, reference hash) -> the kernel's hash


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


def node_binary() -> str | None:
    return os.environ.get("DECORUM_NODE") or shutil.which("node")


def kernel_main(decorum_root: str | os.PathLike = DECORUM) -> Path | None:
    """The `main.ts` of a `decorum/` folder when it has the `hash` command of cli.md section 4, else None."""
    main = Path(decorum_root).resolve() / "kernel" / "src" / "main.ts"
    if main not in _has_command:
        try:
            text = main.read_text(encoding="utf-8")
        except OSError:
            text = ""
        _has_command[main] = all(mark in text for mark in _COMMAND_MARKS) and (main.parent / "hash.ts").is_file()
    return main if _has_command[main] else None


def _run(main: Path, args: list[str]) -> str | None:
    """The kernel's hash, or None when this node cannot run the command (then the reference is used)."""
    node = node_binary()
    if node is None:
        _node_unusable.setdefault("", f"{NODE_NEEDED}; no node on PATH (or DECORUM_NODE)")
        return None
    if node in _node_unusable:
        return None
    try:
        done = subprocess.run([node, str(main), "hash", *args], capture_output=True, text=True, timeout=TIMEOUT_SEC,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        _node_unusable[node] = f"{NODE_NEEDED}; {node}: {e}"
        return None
    if done.returncode == 0 and _HEX64.fullmatch(done.stdout):
        return done.stdout.strip()
    if done.returncode == 2 and done.stderr.startswith("hash: "):  # the command's own refusal (cli.md section 4)
        raise _ref().HashError(done.stderr[len("hash: "):].strip())
    # Anything else is this node failing to run the command at all (e.g. a node before type stripping).
    try:
        version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        version = "unknown version"
    _node_unusable[node] = (f"{NODE_NEEDED}; {node} is {version or 'unknown version'} and exited {done.returncode}: "
                            f"{(done.stderr or done.stdout).strip()[-300:]}")
    return None


def implementation(decorum_root: str | os.PathLike = DECORUM) -> str:
    """`kernel` when hashes of this tree come from `main.ts hash`, `reference` when from the Python stand-in."""
    main = kernel_main(decorum_root)
    if main is None:
        return "reference"
    return "kernel" if _run(main, ["tree", str(main)]) is not None else "reference"


def unusable_reason() -> str | None:
    """Why the kernel's command could not be run in this process (None when it could, or was never tried)."""
    return next(iter(_node_unusable.values()), None)


def _hash(kind: str, path: str | os.PathLike | None, decorum_root: str | os.PathLike = DECORUM) -> str:
    ref = _ref()
    reference = ref.hash_kernel(decorum_root) if path is None else \
        {"tree": ref.hash_tree, "version": ref.hash_version}[kind](path)
    main = kernel_main(decorum_root)
    if main is None:
        return reference
    key = (main, kind, reference)
    if key not in _answers:
        got = _run(main, [kind] if path is None else [kind, os.fspath(Path(path).absolute())])
        if got is None:  # this node cannot run the command: the reference
            return reference
        _answers[key] = got
    return _answers[key]


def hash_tree(path: str | os.PathLike) -> str:
    return _hash("tree", path)


def hash_version(version_dir: str | os.PathLike) -> str:
    """`hash version` of a Silo version folder: `rulebook.py` and `wiring.json` (`paths.VERSION_ENTRIES`), framed
    and digested exactly as the contract's `hash version` frames a kernel version's entries (layouts.md section 4;
    the reference implementation's own functions). `manifest.json` and any other entry are not hashed. The kernel's
    `main.ts hash version` covers other entries (rulebook.yaml, rules/, playbook/, team/), so it is never asked."""
    ref = _ref()
    d = Path(version_dir)
    ref._require_dir(d)
    return ref._digest(ref._entries(d, paths.VERSION_ENTRIES))


def hash_kernel(decorum_root: str | os.PathLike) -> str:
    """`decorum_root` is the folder that holds `kernel/` and `prompts/` (the repository's `decorum/`)."""
    root = Path(decorum_root)
    if not root.is_dir():  # as the reference: a missing folder is a HashError
        return _ref().hash_kernel(root)
    return _hash("kernel", None, root)


def reference_hash(kind: str, path: str | os.PathLike) -> str:
    """The Python reference's hash (`kind` tree, version or kernel), whatever the tree holds (for comparisons)."""
    ref = _ref()
    return {"tree": ref.hash_tree, "version": ref.hash_version, "kernel": ref.hash_kernel}[kind](path)


def kernel_hash(kind: str, path: str | os.PathLike, decorum_root: str | os.PathLike = DECORUM) -> str:
    """The kernel's `main.ts hash` (`kind` tree, version or kernel; for `kernel`, `path` is the decorum/ folder
    whose main.ts runs). Raises RuntimeError when that tree has no such command or node cannot run it."""
    root = path if kind == "kernel" else decorum_root
    main = kernel_main(root)
    if main is None:
        raise RuntimeError(f"{Path(root) / 'kernel' / 'src' / 'main.ts'} has no `hash` command (cli.md section 4)")
    got = _run(main, [kind] if kind == "kernel" else [kind, os.fspath(Path(path).absolute())])
    if got is None:
        raise RuntimeError(f"node cannot run {main} hash: {unusable_reason()}")
    return got
