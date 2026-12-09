"""The order gates of the protocol (05 XP-41, section 18; 02 EA-9; 07 Q-E7-8) and the setup check's record.

`evolve.py noise` on a main run may start only when three things hold: setup-check part (a) is recorded as passed,
the tag `phase1-m6a` is an ancestor of HEAD (the tree's lock: this arm keeps phase 1's `kernel.lock` as the lock of
the decorum tree, docs/PRDs/evolver-silo/PLAN.md decision 4), and `preregistration.md` carries signature 1. A round
(`evolve.py run`) needs, besides, parts (b1) and (b2) recorded as passed and signature 2; a test plan that names a
comparison rulebook is refused (the Silo-Bench Evolver has none: its test arms are the winner and the base). The
host checks; without them the command exits 2.

The gate reads, all in the run's own tree:

- `docs/PRDs/evolver-silo/preregistration.md` (this arm's own; template `preregistration-template.md` beside it),
  only its fenced `signature-1` and `signature-2` blocks;
- `decorum/evolver_silo/runs/setup/host/setup-check.json`, the setup check's record (written by `loop/setup_check.py`);
- `decorum/evolver_silo/splits/splits.lock.json` (written by `silo/make_datasets.py --sets ... --lock`) and
  `decorum/evolver/kernel.lock`, whose hashes the signatures name;
- the git tags of the checkout;
- and, outside the tree, the Silo-Bench engine the trials run on: its hash (`python -m src.decorum_bridge hash` in
  the checkout `SILO_BENCH_DIR`, through `silo/bridge.py`) must be the signatures' `silo_sha256`.

Strict on purpose: a block with a missing, empty, placeholder or out-of-order key is no signature; two blocks of
one kind are no signature; an unfilled template is never signed.

Which runs it applies to: a run with `run.kind: main` on a real backend (`local`: real team runs, paid or on a
model server of the operator's own; the paid proposer either way). The free backends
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
from datetime import date, datetime, timezone
from pathlib import Path

from loop import paths
from silo import bridge

PREREGISTRATION = Path("docs/PRDs/evolver-silo/preregistration.md")  # this arm's own (review finding 4)
SPLITS_LOCK = Path(paths.SPLITS_LOCK_REL)  # own
KERNEL_LOCK = Path(paths.KERNEL_LOCK_REL)  # shared with the rules Evolver
SETUP_RUN = "setup"  # 05 section 5: the setup check's run folder is runs/setup
SETUP_RECORD = Path("host/setup-check.json")
TAG = "phase1-m6a"
PARTS = ("a", "b1", "b2", "c")
FREE_BACKENDS = ("fake", "faux")
FORCE_ENV = "DECORUM_ORDER_GATE"
COMPARISON_ARMS = ("c-hand", "c-star", "c-open")

SIGNATURE_KEYS = {
    "signature-1": ("signed_by", "date", "splits_sha256", "kernel_sha256", "silo_sha256"),
    "signature-2": ("signed_by", "date", "splits_sha256", "kernel_sha256", "silo_sha256", "setup_check_passed"),
}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_PLACEHOLDER = re.compile(r"[<>?_]|^(tbd|todo|n/?a|none|-)$", re.IGNORECASE)
_LETTER = re.compile(r"[^\W\d_]")
_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})[ \t]*([^`\s]*)[ \t]*$")
_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


# ------------------------------------------------------------------------------------------------ signatures
def _without_comments(text: str) -> str:
    """The text with every HTML comment (`<!-- ... -->`, an unclosed one to the end) blanked, lines kept: a block
    inside a comment is not shown, so it is not signed."""
    return _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def signature_blocks(text: str) -> dict[str, list[list[str]]]:
    """Every fenced block whose info string is `signature-1` or `signature-2`, as its raw lines (an unclosed
    block runs to the end of the file and is refused by `read_signature`).

    Strict Markdown fences: a signature block opens with exactly three backticks at the start of a line and closes
    with exactly three backticks at the start of a line. A fence indented by four spaces or a tab is an indented
    code block, not a fence; a block inside another fenced block or an HTML comment is not a signature; a closing
    fence must use the opening fence's character and at least its length (CommonMark), so "````signature-1" closed
    by "```" never closes."""
    blocks: dict[str, list[list[str]]] = {}
    lines = _without_comments(text).splitlines()
    i = 0
    while i < len(lines):
        m = _FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        indent, fence, info = m.group(1), m.group(2), m.group(3)
        body, i, closed = [], i + 1, False
        while i < len(lines):
            c = _FENCE.match(lines[i])
            if c and not c.group(3) and c.group(2)[0] == fence[0] and len(c.group(2)) >= len(fence):
                closed = c.group(1) == "" and c.group(2) == "```"
                i += 1
                break
            body.append(lines[i])
            i += 1
        if info in SIGNATURE_KEYS:
            if indent or fence != "```":
                body = body + ["<not a plain ``` fence at the start of the line>"]
            blocks.setdefault(info, []).append(body if closed else body + ["<unclosed block>"])
    return blocks


def today() -> date:
    """The latest calendar date anywhere on the host's clock (local or UTC): a signature dated later is refused."""
    return max(datetime.now(timezone.utc).date(), datetime.now().date())


def read_signature(text: str, kind: str, today_: date | None = None) -> tuple[dict | None, str | None]:
    """The signature `kind` (`signature-1` or `signature-2`) of `preregistration.md`: (its fields, None), or
    (None, why it is not a signature). Each key once, in order, with a non-empty value that is not a placeholder
    (no `<`, `>`, `?`, `_`; `signed_by` holds at least two letters); dates `YYYY-MM-DD`, not after today; hashes
    64 lowercase hex; nothing else in the block but blank lines."""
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
        if not value or _PLACEHOLDER.search(value) or (key == "signed_by" and len(_LETTER.findall(value)) < 2):
            return None, f"{kind}: {key} is empty or a placeholder"
        fields[key] = value
    missing = [k for k in keys if k not in fields]
    if missing:
        return None, f"{kind}: missing {', '.join(missing)}"
    limit = (today_ or today()).isoformat()
    for key in ("date", "setup_check_passed"):
        if key in fields and not _valid_day(fields[key]):
            return None, f"{kind}: {key} {fields[key]!r} is not a date YYYY-MM-DD"
        if key in fields and fields[key] > limit:
            return None, f"{kind}: {key} {fields[key]} is after today ({limit})"
    for key in ("splits_sha256", "kernel_sha256", "silo_sha256"):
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


def signature_problems(tree: Path, kind: str, cfg: dict | None = None, today_: date | None = None,
                       env=os.environ) -> list[str]:
    """Why signature `kind` does not hold in `tree`: absent, malformed, dated after today, naming other hashes than
    the files and the Silo-Bench engine of `env`, or dated before the setup-check passes it follows (05 section 18): signature 1 not before part (a)
    passed; signature 2 not before (b1) and (b2) passed, nor before (c) when `cfg` plans comparison arms, and its
    `setup_check_passed` not before the day (a), (b1) and (b2) had all passed."""
    path = tree / PREREGISTRATION
    if not path.is_file():
        return [f"{PREREGISTRATION} is missing (05 section 18)"]
    fields, why = read_signature(path.read_text(encoding="utf-8", errors="replace"), kind, today_)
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
    try:
        engine = bridge.engine_hash(env)
    except bridge.BridgeError as e:
        problems.append(f"the Silo-Bench engine hash cannot be read ({e}), so {kind} silo_sha256 cannot be compared")
    else:
        if engine != fields["silo_sha256"]:
            problems.append(f"{kind}: silo_sha256 differs from the hash of the Silo-Bench engine ({engine})")
    days = _pass_days(tree)
    follows = ("a",) if kind == "signature-1" else ("b1", "b2") + (("c",) if comparison_versions(cfg or {}) else ())
    for part in follows:
        if part in days and fields["date"] < days[part]:
            problems.append(f"{kind}: dated {fields['date']}, before setup-check part ({part}) passed on {days[part]}")
    if kind == "signature-2":
        all_passed = max((days[p] for p in ("a", "b1", "b2") if p in days), default=None)
        if all_passed and fields["setup_check_passed"] < all_passed:
            problems.append(f"signature-2: setup_check_passed {fields['setup_check_passed']} is before the day parts "
                            f"(a), (b1) and (b2) had all passed ({all_passed})")
    return problems


def _pass_days(tree: Path) -> dict[str, str]:
    """The UTC day (YYYY-MM-DD) of each part's recorded pass."""
    try:
        parts = read_setup_record(tree).get("parts") or {}
    except (OSError, ValueError):
        return {}
    return {p: str(e.get("at"))[:10] for p, e in parts.items() if e.get("passed") is True and e.get("at")}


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
    return paths.runs(tree) / SETUP_RUN / SETUP_RECORD


def read_setup_record(tree: Path) -> dict:
    """`runs/setup/host/setup-check.json`, or an empty record when none was written."""
    path = setup_record_path(tree)
    if not path.is_file():
        return {"schema_version": 1, "parts": {}, "history": []}
    return json.loads(path.read_text(encoding="utf-8"))


def part_problems(tree: Path, part: str, backend: str | None = None) -> list[str]:
    """Part `part` of the setup check is recorded as passed. For b1, b2 and c the pass must have been on
    `backend` (a pass on the fake backend proves nothing for a paid run) and at the kernel of the present
    `kernel.lock` (a pass at another lock proves nothing for this one)."""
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
    if part != "a":
        lock = _locked_kernel(tree)
        if entry.get("kernel_sha256") is None or entry.get("kernel_sha256") != lock:
            return [f"setup-check part ({part}) passed at kernel {str(entry.get('kernel_sha256'))[:12]}, not at the "
                    f"kernel of the present kernel.lock {str(lock)[:12]}"]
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
    """The Silo-Bench Evolver plans no comparison rulebook (its test arms are the winner and the base, both Silo
    versions; docs/PRDs/evolver-silo/PLAN.md): a configuration that names one (05 XP-42's `c-hand`, `c-star`,
    `c-open`, or `test.comparison_version`) is refused with a clear message. Nothing else is checked: there is no
    part (c)."""
    names = comparison_versions(cfg)
    if (cfg.get("test") or {}).get("comparison_version") and not names:
        names = [str(cfg["test"]["comparison_version"])]
    return [f"the run's test plans the comparison rulebook {name}: comparison rulebooks belong to the rules Evolver; "
            "the Silo-Bench Evolver tests only the winner and the base, so remove it from test.arms, "
            "test.optional_arms and test.comparison_version" for name in names]


# ------------------------------------------------------------------------------------------------- the gate
def applies(cfg: dict, environ=os.environ) -> bool:
    """The gate applies to a main or setup run on a paid backend, or to every such run with
    `DECORUM_ORDER_GATE=1`."""
    if (cfg.get("run") or {}).get("kind") not in ("main", "setup"):
        return False
    return cfg.get("backend") not in FREE_BACKENDS or environ.get(FORCE_ENV) == "1"


def problems(tree: Path, cfg: dict, command: str) -> list[str]:
    """Everything that keeps `command` (`noise` or `run`) from starting under 05 XP-41 and section 18. In a setup
    run (`run.kind: setup`) `noise` and `run` are part (b2)'s work: they need the preconditions of
    `setup-check --part b2` (`setup_check.preconditions`), however they are started."""
    if command not in ("noise", "run"):
        raise ValueError(f"no order gate for {command}")
    if (cfg.get("run") or {}).get("kind") == "setup":
        from loop import setup_check

        return setup_check.preconditions(tree, cfg, "b2")
    found = part_problems(tree, "a") + tag_problems(tree) + signature_problems(tree, "signature-1", cfg)
    if command == "run":
        backend = cfg.get("backend")
        found += part_problems(tree, "b1", backend) + part_problems(tree, "b2", backend)
        found += comparison_problems(tree, cfg) + signature_problems(tree, "signature-2", cfg)
    return found


def refusal(tree: Path, cfg: dict, command: str, environ=os.environ) -> str | None:
    """The exit-2 message of `evolve.py noise` or `run`, or None when the command may start."""
    if not applies(cfg, environ):
        return None
    found = problems(tree, cfg, command)
    if not found:
        return None
    what = "the noise run" if command == "noise" else "a round"
    if (cfg.get("run") or {}).get("kind") == "setup":
        return f"{what} of the setup run may not start: it needs the preconditions of setup-check --part b2: " + \
            "; ".join(found)
    return f"{what} may not start yet (05 XP-41, section 18): " + "; ".join(found)


def setup_init_refusal(run_id: str, cfg: dict, environ=os.environ) -> str | None:
    """`init` of a setup run (`run.kind: setup`) on a paid backend (or with `DECORUM_ORDER_GATE=1`): only as the run
    folder `setup`, and only with the run, datasets, noise, stop and budget sections of `loop/configs/setup.yaml`
    (02 section 5.1), so a setup run never spends beyond the $60 of 05 section 5 or outside the setup check."""
    if (cfg.get("run") or {}).get("kind") != "setup" or not applies(cfg, environ):
        return None
    from loop import setup_check

    found = [] if run_id == SETUP_RUN else [f"a setup run's id is {SETUP_RUN}, not {run_id} (05 section 5)"]
    printed = setup_check.printed_setup_sections()
    differ = [k for k in setup_check.SETUP_SECTIONS if cfg.get(k) != printed.get(k)]
    if differ:
        found.append(f"its {', '.join(differ)} differ from loop/configs/setup.yaml (02 section 5.1)")
    return ("a setup run is refused: " + "; ".join(found)) if found else None
