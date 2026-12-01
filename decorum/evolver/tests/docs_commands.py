"""Run every shell command of the Evolver READMEs, guides and references (P1 06 Q-M6-8; P1 05 W6.9, W6.6).

    python3 decorum/evolver/tests/docs_commands.py            # run, print a report, exit 1 on a failure
    DOCS_TEST_TRY_PENDING=1 python3 decorum/evolver/tests/docs_commands.py   # also try the `# pending:` blocks

The test `test_docs_commands.py` (gate suite of `base_forum/scripts/test_all.sh`) calls `run_all()`.

What is a command. A fenced block whose info string is `sh`, `bash` or `shell` is a command block. Synopses with
placeholders (`<version-dir>`) are written in plain fences or `text` fences and are never run. A block of any language
whose first line is `// file: <path>` or `# file: <path>` is a file the reader is told to write (the worked example of
guide 02): it is written to `<path>` (relative to the tree root) before the blocks after it run, so the code shown in
the guide is the code that is tested.

Annotations. A command block whose first line is one of these comments is not run, by rule, and is listed in the
report with its reason:

    # needs a key ...        a model key, Docker, a real trial or money (never run by this script)
    # pending: <what> ...    depends on a part that is not finished at the time of writing (a gate step, the kernel
                             lock); remove the annotation when it lands. DOCS_TEST_TRY_PENDING=1 runs these blocks too
                             and reports their exit codes without failing on them
    # not run: <why> ...     a person's action this script must not repeat (writing the real kernel.lock, building the
                             splits, running this test itself)

How a file's blocks run. Each Markdown file gets its own throw-away copy of the repository (`decorum/` and
`.gitignore`, a link to the kernel's `node_modules` and to `base_forum/`, one git commit), so a command may create
files freely and no file depends on another's commands. Blocks run in file order, each as `bash -e -o pipefail`, from
the tree root, with a private `TMPDIR` and git configuration. When the repository has no `decorum/evolver/kernel.lock`
yet (before the lock of phase1-m6a), the copy gets a stand-in lock written by `lock_kernel.sh` with its test-tree
overrides, and every manifest's `kernel_sha256` is set to it, as `lock_kernel.sh --relock-versions` would; the report
says so. Commands that need the lock (`new_version.sh`) therefore run against the stand-in until the real lock exists.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gate_harness import LOCK_OVERRIDES, SOURCE_ROOT, base_env, git  # noqa: E402

EVOLVER = SOURCE_ROOT / "decorum" / "evolver"

# The files Q-M6-8 covers, in the order they are run and reported.
README = EVOLVER / "README.md"
GUIDE_FILES = [
    "README.md",
    "01-how-a-trial-runs.md",
    "02-writing-a-rule.md",
    "03-reading-a-trace.md",
    "04-checking-and-evaluating.md",
    "05-limits.md",
]
REFERENCE_FILES = ["hooks.md", "state.md", "rulebook.md", "constants.md"]


def doc_files() -> list[Path]:
    return [README] + [EVOLVER / "guides" / f for f in GUIDE_FILES] + [EVOLVER / "reference" / f for f in REFERENCE_FILES]


COMMAND_LANGS = {"sh", "bash", "shell"}
ANNOTATION = re.compile(r"^#\s*(needs a key|pending:|not run:)\s*(.*)$", re.IGNORECASE)
FILE_LINE = re.compile(r"^(?://|#)\s*file:\s*(\S+)\s*$")
FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
BLOCK_TIMEOUT_SEC = 600


@dataclass
class Block:
    doc: Path
    line: int  # 1-based line of the opening fence
    lang: str
    text: str

    @property
    def first(self) -> str:
        for line in self.text.splitlines():
            if line.strip():
                return line.strip()
        return ""

    @property
    def where(self) -> str:
        return f"{self.doc.relative_to(SOURCE_ROOT)}:{self.line}"


@dataclass
class Outcome:
    block: Block
    status: str  # ran | skipped | written | failed | tried
    reason: str = ""
    rc: int | None = None
    output: str = ""


@dataclass
class Report:
    outcomes: list[Outcome] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def of(self, status: str) -> list[Outcome]:
        return [o for o in self.outcomes if o.status == status]

    def text(self) -> str:
        lines = [*self.notes]
        for o in self.outcomes:
            head = f"{o.status.upper():8} {o.block.where}"
            if o.status in ("ran", "written"):
                lines.append(f"{head}  {o.block.first[:90]}")
            elif o.status == "skipped":
                lines.append(f"{head}  [{o.reason}]")
            else:
                lines.append(f"{head}  exit {o.rc}  [{o.reason}]")
                tail = "\n".join(o.output.strip().splitlines()[-25:])
                lines.append("    " + tail.replace("\n", "\n    "))
        lines.append(
            f"ran {len(self.of('ran'))}, files written {len(self.of('written'))}, skipped by annotation "
            f"{len(self.of('skipped'))}, tried (pending) {len(self.of('tried'))}, failed {len(self.of('failed'))}"
        )
        return "\n".join(lines)


def parse_blocks(doc: Path) -> list[Block]:
    """Every fenced block of a Markdown file (nested fences are not used in these files)."""
    blocks: list[Block] = []
    lines = doc.read_text().splitlines()
    i = 0
    while i < len(lines):
        m = FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        fence, info = m.group(2), m.group(3).strip()
        start = i
        body: list[str] = []
        i += 1
        while i < len(lines) and not (lines[i].strip().startswith(fence[0] * len(fence)) and lines[i].strip().strip(fence[0]) == ""):
            body.append(lines[i])
            i += 1
        blocks.append(Block(doc, start + 1, info.split()[0].lower() if info else "", "\n".join(body) + "\n"))
        i += 1
    return blocks


def file_target(block: Block) -> str | None:
    m = FILE_LINE.match(block.first)
    return m.group(1) if m else None


def is_command(block: Block) -> bool:
    return block.lang in COMMAND_LANGS and file_target(block) is None


# ---------------------------------------------------------------------------------------------------------------------
# The throw-away tree
# ---------------------------------------------------------------------------------------------------------------------


def _ignore(src: str, names: list[str]) -> set[str]:
    rel = Path(src).resolve().relative_to(SOURCE_ROOT).as_posix()
    out = {n for n in names if n in ("node_modules", "__pycache__", ".pytest_cache", ".DS_Store")}
    if rel in ("decorum/evolver/results", "decorum/evolver/runs", "decorum/evolver/splits"):
        out |= {n for n in names if n != ".gitkeep"}
    return out


def build_template(dest: Path, scratch: Path, notes: list[str]) -> None:
    """A committed copy of the repository at `dest`, locked by a stand-in when the repository has no kernel.lock."""
    dest.mkdir(parents=True)
    shutil.copy2(SOURCE_ROOT / ".gitignore", dest / ".gitignore")
    shutil.copytree(SOURCE_ROOT / "decorum", dest / "decorum", ignore=_ignore, symlinks=True)
    real_nm = (SOURCE_ROOT / "decorum" / "kernel" / "node_modules").resolve()
    if real_nm.is_dir():
        (dest / "decorum" / "kernel" / "node_modules").symlink_to(real_nm)
    (dest / "base_forum").symlink_to((SOURCE_ROOT / "base_forum").resolve())
    env = base_env(scratch)
    locked = (SOURCE_ROOT / "decorum" / "evolver" / "kernel.lock").exists()
    if not locked:
        kernel = subprocess.run(
            ["node", str(dest / "decorum/kernel/src/main.ts"), "hash", "kernel"], capture_output=True, text=True, env=env, check=True
        ).stdout.strip()
        for manifest in sorted((dest / "decorum" / "versions").glob("*/manifest.json")):
            m = json.loads(manifest.read_text())
            m["kernel_sha256"] = kernel
            manifest.write_text(json.dumps(m, indent=2) + "\n")
    git(dest, "init", "-q", "-b", "main", env=env)
    git(dest, "add", "-A", env=env)
    git(dest, "commit", "-q", "-m", "docs test: tree", env=env)
    if locked:
        return
    lock = dest / "decorum" / "evolver" / "lock_kernel.sh"
    first = subprocess.run([str(lock)], capture_output=True, text=True, env={**env, **LOCK_OVERRIDES})
    if first.returncode not in (0, 1):
        raise RuntimeError(f"lock_kernel.sh (stand-in lock) failed ({first.returncode}): {first.stderr}")
    if first.returncode == 1:  # it wrote the root's frozen copy and stops until that is committed
        git(dest, "add", "-A", env=env)
        git(dest, "commit", "-q", "-m", "docs test: the root's frozen copy", env=env)
        second = subprocess.run([str(lock)], capture_output=True, text=True, env={**env, **LOCK_OVERRIDES})
        if second.returncode != 0:
            raise RuntimeError(f"lock_kernel.sh (stand-in lock) failed ({second.returncode}): {second.stderr}")
    git(dest, "add", "-A", env=env)
    git(dest, "commit", "-q", "-m", "docs test: stand-in kernel.lock", env=env)
    notes.append(
        "note: the repository has no decorum/evolver/kernel.lock yet; each throw-away tree carries a stand-in lock "
        "written by lock_kernel.sh with its test-tree overrides (commands that need the lock, such as new_version.sh, "
        "run against it)"
    )


# ---------------------------------------------------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------------------------------------------------


def run_doc(doc: Path, template: Path, work: Path, try_pending: bool, report: Report) -> None:
    blocks = [b for b in parse_blocks(doc) if is_command(b) or file_target(b) is not None]
    if not blocks:
        return
    root = work / "tree"
    shutil.copytree(template, root, symlinks=True)
    env = base_env(work / "scratch")
    for b in blocks:
        target = file_target(b)
        if target is not None:
            path = root / target
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(b.text)
            report.outcomes.append(Outcome(b, "written"))
            continue
        ann = ANNOTATION.match(b.first)
        pending = ann is not None and ann.group(1).lower() == "pending:"
        if ann is not None and not (pending and try_pending):
            report.outcomes.append(Outcome(b, "skipped", f"{ann.group(1).rstrip(':')}: {ann.group(2).lstrip(': ')}".rstrip(": ")))
            continue
        try:
            r = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", b.text],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=BLOCK_TIMEOUT_SEC,
            )
            rc, output = r.returncode, r.stdout + r.stderr
        except subprocess.TimeoutExpired as e:
            rc, output = 124, f"timed out after {BLOCK_TIMEOUT_SEC} s\n{e.stdout or ''}{e.stderr or ''}"
        if pending:
            report.outcomes.append(Outcome(b, "tried", f"pending block {'now exits 0' if rc == 0 else 'still fails'}", rc, output))
        elif rc == 0:
            report.outcomes.append(Outcome(b, "ran", rc=rc, output=output))
        else:
            report.outcomes.append(Outcome(b, "failed", "a command block must exit 0", rc, output))


def run_all(work_dir: Path | None = None, try_pending: bool | None = None) -> Report:
    if try_pending is None:
        try_pending = os.environ.get("DOCS_TEST_TRY_PENDING", "") not in ("", "0")
    report = Report()
    missing = [d for d in doc_files() if not d.exists()]
    if missing:
        raise FileNotFoundError(f"documentation files missing: {[str(m.relative_to(SOURCE_ROOT)) for m in missing]}")
    own = work_dir is None
    base = Path(tempfile.mkdtemp(prefix="decorum-docs-")) if own else work_dir
    try:
        template = base / "template"
        build_template(template, base / "template-scratch", report.notes)
        for i, doc in enumerate(doc_files()):
            run_doc(doc, template, base / f"doc-{i:02d}", try_pending, report)
    finally:
        if own:
            shutil.rmtree(base, ignore_errors=True)
    return report


if __name__ == "__main__":
    rep = run_all()
    print(rep.text())
    sys.exit(1 if rep.of("failed") else 0)
