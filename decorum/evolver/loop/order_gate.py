"""The order gates of the protocol (05 XP-41, section 18; 02 EA-9; 07 Q-E7-8) and the setup check's record.

`evolve.py noise` on a main run may start only when three things hold: setup-check part (a) is recorded as passed,
the tag `phase1-m6a` is an ancestor of HEAD (the kernel is locked), and `preregistration.md` carries signature 1.
A round (`evolve.py run`) needs, besides, parts (b1) and (b2) recorded as passed, the hash lines of the comparison
rulebooks the run's test plans, and signature 2. The host checks; without them the command exits 2.

The gate reads, all in the run's own tree:

- `docs/PRDs/phase-2-evolver/preregistration.md`, only its fenced `signature-1` and `signature-2` blocks and the
  hash lines of the comparison rulebooks (`preregistration-template.md`, "What the loop checks mechanically");
- `decorum/evolver/runs/setup/host/setup-check.json`, the setup check's record (written by `loop/setup_check.py`);
- `decorum/evolver/splits/splits.lock.json` and `decorum/evolver/kernel.lock`, whose hashes the signatures name;
- the git tags of the checkout.

Strict on purpose: a block with a missing, empty, placeholder or out-of-order key is no signature; two blocks of
one kind are no signature; an unfilled template is never signed.

Which runs it applies to: a run with `run.kind: main` on a paid backend (`local`, `prime`). The free backends
(`fake`, `faux`) run without it, so the tests and the WE8.1 rehearsal need no signature, unless the environment sets
`DECORUM_ORDER_GATE=1`, which turns it on for every main run (it can only make the gate stricter; the Q-E7-8 tests
use it on the fake backend). A setup run (`run.kind: setup`) has its own preconditions in `setup_check.py`.

This module raises nothing of `evolve.py`: `refusal` returns the message and the caller raises `Exit(ENV, ...)`
(when `evolve.py` runs as a script, its `Exit` is not `loop.evolve.Exit`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import date
from pathlib import Path

PREREGISTRATION = Path("docs/PRDs/phase-2-evolver/preregistration.md")
SPLITS_LOCK = Path("decorum/evolver/splits/splits.lock.json")
KERNEL_LOCK = Path("decorum/evolver/kernel.lock")
SETUP_RUN = "setup"  # 05 section 5: the setup check's run folder is runs/setup
SETUP_RECORD = Path("host/setup-check.json")
TAG = "phase1-m6a"
PARTS = ("a", "b1", "b2", "c")
FREE_BACKENDS = ("fake", "faux")
FORCE_ENV = "DECORUM_ORDER_GATE"
COMPARISON_ARMS = ("c-hand", "c-star", "c-open")

SIGNATURE_KEYS = {
    "signature-1": ("signed_by", "date", "splits_sha256", "kernel_sha256"),
    "signature-2": ("signed_by", "date", "splits_sha256", "kernel_sha256", "setup_check_passed"),
}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_PLACEHOLDER = re.compile(r"[<>_]{2,}|^<.*>$|^_+$|^(tbd|todo|n/?a|none|-)$", re.IGNORECASE)
_FENCE = re.compile(r"^\s*```+\s*([A-Za-z0-9_-]*)\s*$")
_GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


# ------------------------------------------------------------------------------------------------ signatures
def signature_blocks(text: str) -> dict[str, list[list[str]]]:
    """Every fenced block whose info string is `signature-1` or `signature-2`, as its raw lines (an unclosed
    block runs to the end of the file and is refused by `read_signature`)."""
    blocks: dict[str, list[list[str]]] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        info, body, i = m.group(1), [], i + 1
        closed = False
        while i < len(lines):
            if _FENCE.match(lines[i]) and not _FENCE.match(lines[i]).group(1):
                closed = True
                i += 1
                break
            body.append(lines[i])
            i += 1
        if info in SIGNATURE_KEYS:
            blocks.setdefault(info, []).append(body if closed else body + ["<unclosed block>"])
    return blocks


def read_signature(text: str, kind: str) -> tuple[dict | None, str | None]:
    """The signature `kind` (`signature-1` or `signature-2`) of `preregistration.md`: (its fields, None), or
    (None, why it is not a signature). Each key once, in order, with a non-empty value that is not a placeholder;
    dates `YYYY-MM-DD`, hashes 64 lowercase hex; nothing else in the block but blank lines."""
    blocks = signature_blocks(text).get(kind, [])
    if not blocks:
        return None, f"preregistration.md has no {kind} block"
    if len(blocks) > 1:
        return None, f"preregistration.md has {len(blocks)} {kind} blocks; a signature is exactly one"
    keys = SIGNATURE_KEYS[kind]
    lines = [line for line in blocks[0] if line.strip()]
    fields: dict[str, str] = {}
    for n, line in enumerate(lines):
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if n >= len(keys) or not sep or key != keys[n]:
            wanted = keys[n] if n < len(keys) else "nothing more"
            return None, f"{kind}: line {n + 1} is {line.strip()!r}, expected {wanted!r} (keys {', '.join(keys)}, " \
                         "in that order)"
        if not value or _PLACEHOLDER.search(value):
            return None, f"{kind}: {key} is empty or a placeholder"
        fields[key] = value
    missing = [k for k in keys if k not in fields]
    if missing:
        return None, f"{kind}: missing {', '.join(missing)}"
    for key in ("date", "setup_check_passed"):
        if key in fields and not _valid_day(fields[key]):
            return None, f"{kind}: {key} {fields[key]!r} is not a date YYYY-MM-DD"
    for key in ("splits_sha256", "kernel_sha256"):
        if not _HEX64.fullmatch(fields[key]):
            return None, f"{kind}: {key} is not 64 lowercase hex"
    if kind == "signature-2" and fields["setup_check_passed"] > fields["date"]:
        return None, "signature-2: setup_check_passed is later than the signature's date"
    return fields, None


def _valid_day(text: str) -> bool:
    if not _DAY.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def signature_problems(tree: Path, kind: str) -> list[str]:
    """Why signature `kind` does not hold in `tree`: absent, malformed, or naming other hashes than the files."""
    path = tree / PREREGISTRATION
    if not path.is_file():
        return [f"{PREREGISTRATION} is missing (05 section 18)"]
    fields, why = read_signature(path.read_text(encoding="utf-8", errors="replace"), kind)
    if fields is None:
        return [why]
    problems = []
    splits = tree / SPLITS_LOCK
    if not splits.is_file():
        problems.append(f"{SPLITS_LOCK} is missing, so {kind} splits_sha256 cannot be compared")
    elif hashlib.sha256(splits.read_bytes()).hexdigest() != fields["splits_sha256"]:
        problems.append(f"{kind}: splits_sha256 differs from the SHA-256 of {SPLITS_LOCK}")
    kernel = _locked_kernel(tree)
    if kernel is None:
        problems.append(f"{KERNEL_LOCK} is missing or unreadable, so {kind} kernel_sha256 cannot be compared")
    elif kernel != fields["kernel_sha256"]:
        problems.append(f"{kind}: kernel_sha256 differs from {KERNEL_LOCK}")
    return problems


def _locked_kernel(tree: Path) -> str | None:
    try:
        return json.loads((tree / KERNEL_LOCK).read_text(encoding="utf-8"))["kernel_sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


# --------------------------------------------------------------------------------------------------- the tag
def tag_problems(tree: Path, tag: str = TAG) -> list[str]:
    """The tag exists and is an ancestor of HEAD (or HEAD itself)."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True,
                              env={**os.environ, **_GIT_ENV})

    found = git("rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}")
    if found.returncode != 0:
        return [f"the tag {tag} does not exist (the kernel is not locked)"]
    if git("merge-base", "--is-ancestor", found.stdout.strip(), "HEAD").returncode != 0:
        return [f"the tag {tag} is not an ancestor of HEAD"]
    return []


# ------------------------------------------------------------------------------------- the setup check record
def setup_record_path(tree: Path) -> Path:
    return tree / "decorum" / "evolver" / "runs" / SETUP_RUN / SETUP_RECORD


def read_setup_record(tree: Path) -> dict:
    """`runs/setup/host/setup-check.json`, or an empty record when none was written."""
    path = setup_record_path(tree)
    if not path.is_file():
        return {"schema_version": 1, "parts": {}, "history": []}
    return json.loads(path.read_text(encoding="utf-8"))


def part_problems(tree: Path, part: str, backend: str | None = None) -> list[str]:
    """Part `part` of the setup check is recorded as passed. For b1, b2 and c the pass must have been on
    `backend` (a pass on the fake backend proves nothing for a paid run)."""
    try:
        record = read_setup_record(tree)
    except (OSError, ValueError) as e:
        return [f"{setup_record_path(tree).relative_to(tree)} does not parse ({e})"]
    entry = (record.get("parts") or {}).get(part)
    where = f"runs/{SETUP_RUN}/{SETUP_RECORD}"
    if not entry:
        return [f"setup-check part ({part}) is not recorded ({where})"]
    if entry.get("passed") is not True:
        return [f"setup-check part ({part}) is recorded as failed at {entry.get('at')} ({where})"]
    if part != "a" and backend is not None and entry.get("backend") != backend:
        return [f"setup-check part ({part}) passed on backend {entry.get('backend')}, not on this run's {backend}"]
    return []


# ------------------------------------------------------------------------------------- comparison rulebooks
def comparison_versions(cfg: dict) -> list[str]:
    """The comparison rulebooks the run's test plans (05 XP-42): `c-hand` (named by `test.comparison_version`)
    when it is an arm, `c-star` and `c-open` when they are arms or optional arms. The pilot plans none."""
    test = cfg.get("test") or {}
    arms = list(test.get("arms") or []) + list(test.get("optional_arms") or [])
    names = []
    for arm in COMPARISON_ARMS:
        if arm in arms:
            names.append((test.get("comparison_version") or "c-hand") if arm == "c-hand" else arm)
    return names


def comparison_problems(tree: Path, cfg: dict) -> list[str]:
    """Each planned comparison rulebook has its hash line in `preregistration.md` (the last line naming it with a
    64-hex hash and a date, as `finalists.freeze_check` reads it), and the folder, when present, has that hash."""
    from loop import finalists, hashes

    names = comparison_versions(cfg)
    if not names:
        return []
    path = tree / PREREGISTRATION
    if not path.is_file():
        return [f"{PREREGISTRATION} is missing"]
    text = path.read_text(encoding="utf-8", errors="replace")
    problems = []
    for name in names:
        recorded, day = finalists.recorded_hash(text, name)
        if recorded is None or day is None:
            problems.append(f"preregistration.md has no dated hash line for the comparison rulebook {name} (05 XP-42)")
            continue
        folder = tree / "decorum" / "versions" / name
        if folder.is_dir() and hashes.hash_version(folder) != recorded:
            problems.append(f"the hash of {name} in preregistration.md differs from decorum/versions/{name}")
    return problems


# ------------------------------------------------------------------------------------------------- the gate
def applies(cfg: dict, environ=os.environ) -> bool:
    """The gate applies to a main run on a paid backend, or to every main run with `DECORUM_ORDER_GATE=1`."""
    if (cfg.get("run") or {}).get("kind") != "main":
        return False
    return cfg.get("backend") not in FREE_BACKENDS or environ.get(FORCE_ENV) == "1"


def problems(tree: Path, cfg: dict, command: str) -> list[str]:
    """Everything that keeps `command` (`noise` or `run`) from starting under 05 XP-41 and section 18."""
    if command not in ("noise", "run"):
        raise ValueError(f"no order gate for {command}")
    found = part_problems(tree, "a") + tag_problems(tree) + signature_problems(tree, "signature-1")
    if command == "run":
        backend = cfg.get("backend")
        found += part_problems(tree, "b1", backend) + part_problems(tree, "b2", backend)
        found += comparison_problems(tree, cfg) + signature_problems(tree, "signature-2")
    return found


def refusal(tree: Path, cfg: dict, command: str, environ=os.environ) -> str | None:
    """The exit-2 message of `evolve.py noise` or `run`, or None when the command may start."""
    if not applies(cfg, environ):
        return None
    found = problems(tree, cfg, command)
    if not found:
        return None
    what = "the noise run" if command == "noise" else "a round"
    return f"{what} may not start yet (05 XP-41, section 18): " + "; ".join(found)
