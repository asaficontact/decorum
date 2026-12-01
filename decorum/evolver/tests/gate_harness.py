"""The temporary-tree harness of the version scripts and the check gate (P1 05 W6.4; P1 06 Q-M6-1, Q-M6-2, Q-M6-6).

Every test runs the scripts in a throw-away copy of this repository, never in the checkout itself:

- `build_locked_tree(dest)` copies `.gitignore` and `decorum/` (no node_modules, caches or run output), places the
  contract fixtures `v000-base` (the root stub) and `v900-fixture` (its child) as the tree's versions, creates a
  placeholder `decorum/prompts/` while the real one does not exist yet, sets the manifests' `kernel_sha256` to the
  copy's `hash kernel`, commits, and locks the copy with `lock_kernel.sh` (twice: the first run writes the root's
  frozen copy and stops until it is committed). The kernel tests and the golden/corpus regeneration are replaced
  by the script's test-tree overrides; the lock is otherwise the real script's output.
- Real-root mode: `build_locked_tree(dest, scratch, real_root=True)` keeps this repository's own
  `decorum/versions/v000-base` (base-1 with its nineteen built-in rules) as the root instead of the contract fixtures,
  and locks the copy with the real regeneration (forum goldens and corpus; only the kernel tests are replaced), so the
  positive cases of Q-M6-1, Q-M6-4 and Q-M6-6 also run on the root the Evolver starts from.
- `Tree` wraps one copy: run `check.sh`, `new_version.sh`, `lock_kernel.sh`; edit, commit, read the lock.
- Exported-copy mode: `Tree.export(dest)` makes the proposer's kind of tree from `git archive HEAD` without the two
  `kernel.lock` tooling scripts, with a fresh one-commit repository (`git_init=True`) or no git at all.
  `fake_git_path()` puts a `git` first on PATH that records every call and fails, to prove a run used no git.
- Read-only-tree mode: `read_only(root)` makes every file and folder under a tree read-only (restored on exit);
  `snapshot(root)` lists every entry with size, mtime and mode, to show a run changed nothing.

- Version builders (`add_rule`, `edit_rulebook`, `add_change`): a child version that adds or changes a rule file with its
  test, its rulebook value and its `changes` entries, so that it reaches the step under test (P1 06 section 7).

Every step of the gate is exercised. Steps 9 and 10 (and the scripted rule test of `v900-fixture` in step 7) run
scripted forum trials, so the tests that reach them need forum v2 (M4 stream C).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[3]
EVOLVER = SOURCE_ROOT / "decorum" / "evolver"
CONTRACTS = EVOLVER / "contracts"
FIXTURES = CONTRACTS / "fixtures"

# reference_hash.py lies under a hash-locked path: never leave a __pycache__ there.
sys.dont_write_bytecode = True
sys.path.insert(0, str(CONTRACTS / "tests"))
import reference_hash  # noqa: E402

LOCKED_PATHS = [
    "decorum/kernel",
    "decorum/prompts",
    "decorum/evolver/contracts",
    "decorum/evolver/check.sh",
    "decorum/evolver/new_version.sh",
    "decorum/evolver/lock_kernel.sh",
    "decorum/evolver/generate.sh",
]
ROOT_FROZEN_COPY = "decorum/kernel/test/golden/v000-base-frozen"
STEPS = [
    "manifest", "kernel_hash", "frozen_content", "outside_change", "static_checks", "type_check", "rulebook_check",
    "rule_tests", "default_check", "base_equivalence", "smoke", "real_smoke",
]
STATIC = STEPS[:7]
DYNAMIC = STEPS[7:]
GENERATE_MESSAGE = "generated references are deferred (docs/PRDs/phase-1-kernel-rules-rulebook/future-work/generated-references.md)"

GIT_ID = ["-c", "user.name=gate-harness", "-c", "user.email=gate-harness@example.invalid", "-c", "commit.gpgsign=false"]
LOCK_OVERRIDES = {"LOCK_KERNEL_TEST_CMD": "true", "LOCK_KERNEL_REGENERATE": "0"}


def node_modules() -> Path:
    given = os.environ.get("DECORUM_NODE_MODULES")
    nm = Path(given) if given else SOURCE_ROOT / "decorum" / "kernel" / "node_modules"
    if not (nm / "typescript" / "bin" / "tsc").exists():
        raise RuntimeError(f"no node_modules with typescript at {nm}: run npm ci in decorum/kernel or set DECORUM_NODE_MODULES")
    return nm.resolve()


def base_env(scratch: Path) -> dict[str, str]:
    """The environment of every script run: private TMPDIR and git config, the kernel's node_modules."""
    tmp = scratch / "tmpdir"
    tmp.mkdir(parents=True, exist_ok=True)
    gitconfig = scratch / "gitconfig"
    gitconfig.touch()
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOCK_KERNEL_")}
    env.update(TMPDIR=str(tmp), DECORUM_NODE_MODULES=str(node_modules()), GIT_CONFIG_GLOBAL=str(gitconfig), GIT_CONFIG_NOSYSTEM="1")
    return env


def git(root: Path, *args: str, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", str(root), *GIT_ID, *args], capture_output=True, text=True, env=env)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {root}: {r.stderr}")
    return r


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n")


def _ignorer(real_root: bool):
    def _ignore(src: str, names: list[str]) -> set[str]:
        rel = Path(src).resolve().relative_to(SOURCE_ROOT).as_posix()
        out = {n for n in names if n in ("node_modules", "__pycache__", ".pytest_cache", ".DS_Store")}
        if rel in ("decorum/evolver/results", "decorum/evolver/runs", "decorum/evolver/splits"):
            out |= {n for n in names if n != ".gitkeep"}
        if rel == "decorum/evolver":
            out |= {"kernel.lock"}  # the copy gets its own lock
        if rel == "decorum/versions":
            # replaced by the contract fixtures below (real-root mode: the real root only, no other version)
            out |= {n for n in names if n != "package.json" and not (real_root and n == "v000-base")}
        return out

    return _ignore


def build_locked_tree(dest: Path, scratch: Path, real_root: bool = False) -> None:
    """A locked copy of this repository's decorum/ tree at `dest` (see the module docstring)."""
    dest.mkdir(parents=True)
    shutil.copy2(SOURCE_ROOT / ".gitignore", dest / ".gitignore")
    shutil.copytree(SOURCE_ROOT / "decorum", dest / "decorum", ignore=_ignorer(real_root), symlinks=True)
    shutil.rmtree(dest / ROOT_FROZEN_COPY, ignore_errors=True)
    versions = dest / "decorum" / "versions"
    names = ("v000-base",) if real_root else ("v000-base", "v900-fixture")
    if not real_root:
        for name in names:
            shutil.copytree(FIXTURES / name, versions / name)
    prompts = dest / "decorum" / "prompts"
    if not prompts.exists():
        prompts.mkdir()
        (prompts / "README.md").write_text("Placeholder of the gate harness: decorum/prompts/ is created in M4.\n")
    env = base_env(scratch)
    if real_root:
        # The recorders import the kernel's npm packages from beside it (git-ignored; hash tree skips node_modules).
        (dest / "decorum" / "kernel" / "node_modules").symlink_to(node_modules())
    kernel_sha = reference_hash.hash_kernel(dest / "decorum")
    # Real-root mode regenerates the forum goldens and the corpus as the real lock does (it keeps the committed files
    # when they are current, so the second run finds the tree clean); the kernel tests are still replaced.
    overrides = {"LOCK_KERNEL_TEST_CMD": "true"} if real_root else LOCK_OVERRIDES
    for name in names:
        m = json.loads((versions / name / "manifest.json").read_text())
        m["kernel_sha256"] = kernel_sha
        write_json(versions / name / "manifest.json", m)
    git(dest, "init", "-q", "-b", "main", env=env)
    git(dest, "add", "-A", env=env)
    git(dest, "commit", "-q", "-m", "harness: base tree", env=env)
    lock = dest / "decorum" / "evolver" / "lock_kernel.sh"
    first = subprocess.run([str(lock)], capture_output=True, text=True, env={**env, **overrides})
    if first.returncode != 1 or "v000-base-frozen" not in first.stderr:
        raise RuntimeError(f"lock_kernel.sh first run: expected the frozen-copy refusal, got {first.returncode}: {first.stderr}")
    git(dest, "add", "-A", env=env)
    git(dest, "commit", "-q", "-m", "harness: the root's frozen copy", env=env)
    second = subprocess.run([str(lock)], capture_output=True, text=True, env={**env, **overrides})
    if second.returncode != 0:
        raise RuntimeError(f"lock_kernel.sh second run failed ({second.returncode}): {second.stderr}")
    git(dest, "add", "-A", env=env)
    git(dest, "commit", "-q", "-m", "harness: kernel.lock", env=env)


@dataclass
class Result:
    rc: int
    stdout: str
    stderr: str
    out: Path | None = None
    records: list[dict] = field(default_factory=list)

    def step(self, name: str) -> list[dict]:
        return [r for r in self.records if r["step"] == name]

    def one(self, name: str) -> dict:
        rs = self.step(name)
        assert len(rs) == 1, (name, rs)
        return rs[0]

    def fails(self, name: str, code: str | None = None) -> list[dict]:
        return [r for r in self.step(name) if r["status"] == "fail" and (code is None or r["code"] == code)]

    def explain(self) -> str:
        return f"rc={self.rc}\nstdout:\n{self.stdout}\nstderr:\n{self.stderr}"


class Tree:
    """One temporary tree and the environment to run its scripts in."""

    def __init__(self, root: Path, scratch: Path):
        self.root = root
        self.scratch = scratch
        self.env = base_env(scratch)
        self._outs = 0

    # ---- paths and files ----
    def p(self, rel: str) -> Path:
        return self.root / rel

    def version(self, name: str) -> Path:
        return self.root / "decorum" / "versions" / name

    def append(self, rel: str, text: str) -> None:
        with open(self.p(rel), "a") as f:
            f.write(text)

    def write(self, rel: str, text: str) -> None:
        self.p(rel).parent.mkdir(parents=True, exist_ok=True)
        self.p(rel).write_text(text)

    def lock(self) -> dict:
        return json.loads(self.p("decorum/evolver/kernel.lock").read_text())

    def manifest(self, name_or_dir) -> dict:
        d = name_or_dir if isinstance(name_or_dir, Path) else self.version(name_or_dir)
        return json.loads((d / "manifest.json").read_text())

    def edit_manifest(self, d: Path, **changes) -> None:
        m = json.loads((d / "manifest.json").read_text())
        m.update(changes)
        write_json(d / "manifest.json", m)

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return git(self.root, *args, check=check, env=self.env)

    def commit(self, message: str = "change") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    # ---- scripts ----
    def new_out(self) -> Path:
        self._outs += 1
        return self.scratch / f"out-{self._outs}"

    def check(self, version: Path | str, *flags: str, out: Path | None | bool = True, env: dict | None = None, cwd: Path | None = None) -> Result:
        """Run check.sh. `out=True` gives a fresh --out folder outside the tree; `out=None` passes no --out."""
        args = [str(self.p("decorum/evolver/check.sh")), str(version), *flags]
        out_dir = None
        if out is True:
            out_dir = self.new_out()
        elif isinstance(out, Path):
            out_dir = out
        if out_dir is not None:
            args += ["--out", str(out_dir)]
        r = subprocess.run(args, capture_output=True, text=True, env=env or self.env, cwd=cwd or self.scratch, timeout=600)
        res = Result(r.returncode, r.stdout, r.stderr, out_dir)
        if out_dir is not None and (out_dir / "check-result.json").exists():
            res.records = json.loads((out_dir / "check-result.json").read_text())
        return res

    def new_version(self, *args: str, env: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.p("decorum/evolver/new_version.sh")), *args], capture_output=True, text=True, env=env or self.env, cwd=cwd or self.scratch)

    def lock_kernel(self, *args: str, overrides: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.p("decorum/evolver/lock_kernel.sh")), *args], capture_output=True, text=True, env={**self.env, **LOCK_OVERRIDES, **(overrides or {})})

    def child(self, name: str, parent: str = "v900-fixture") -> Path:
        r = self.new_version(parent, name)
        assert r.returncode == 0, r.stderr
        return Path(r.stdout.strip())

    # ---- exported copy ----
    def export(self, dest: Path, git_init: bool = True) -> "Tree":
        """The proposer's kind of tree: `git archive HEAD` without lock_kernel.sh and generate.sh, no project history."""
        dest.mkdir(parents=True)
        archive = subprocess.run(["git", "-C", str(self.root), "archive", "--format=tar", "HEAD"], capture_output=True, check=True, env=self.env)
        subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)
        for tool in ("decorum/evolver/lock_kernel.sh", "decorum/evolver/generate.sh"):
            (dest / tool).unlink()
        tree = Tree(dest, self.scratch / f"export-{dest.name}")
        if git_init:
            git(dest, "init", "-q", "-b", "main", env=tree.env)
            git(dest, "add", "-A", env=tree.env)
            git(dest, "commit", "-q", "-m", "workspace export", env=tree.env)
        return tree


def fake_git_path(scratch: Path) -> tuple[str, Path]:
    """A PATH whose first `git` records every call (arguments, then a tab and the working folder) and runs the real
    git; returns (PATH value, log file). `git_calls_on(log, root, allowed)` lists the calls that touched a tree."""
    bindir = scratch / "fake-git-bin"
    bindir.mkdir(parents=True, exist_ok=True)
    log = scratch / "fake-git.log"
    log.touch()
    real = shutil.which("git")
    script = bindir / "git"
    script.write_text(f'#!/bin/sh\nprintf "git %s\\t%s\\n" "$*" "$(pwd -P)" >> "{log}"\nexec "{real}" "$@"\n')
    script.chmod(0o755)
    return f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}", log


def git_calls_on(log: Path, root: Path, allowed: tuple[Path, ...] = ()) -> list[str]:
    """Recorded git calls (fake_git_path) that ran in `root` or named it with -C, outside the `allowed` folders (the
    gate's $TMPDIR, where its trials keep their scratch repositories)."""
    root_r = root.resolve()
    ok = [a.resolve() for a in allowed]
    out = []
    for line in log.read_text().splitlines():
        args, _, cwd = line.partition("\t")
        parts = args.split()
        target = Path(parts[parts.index("-C") + 1]) if "-C" in parts[:-1] else Path(cwd)
        try:
            t = target.resolve()
        except OSError:
            t = target
        inside = t == root_r or root_r in t.parents
        if inside and not any(t == a or a in t.parents for a in ok):
            out.append(line)
    return out


def snapshot(root: Path) -> dict[str, tuple]:
    """Every entry under root (git's own files included): kind, size, mtime and mode. Links are not followed."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            st = p.lstat()
            out[p.relative_to(root).as_posix()] = (stat.S_IFMT(st.st_mode), st.st_size, st.st_mtime_ns, stat.S_IMODE(st.st_mode))
    return out


@contextlib.contextmanager
def read_only(root: Path):
    """Every file and folder under root read-only for the duration (P1 06 Q-M6-1, read-only tree)."""
    entries = [Path(d) for d, _, _ in os.walk(root)]
    files = [Path(d) / f for d, _, fs in os.walk(root) for f in fs]
    for f in files:
        if not f.is_symlink():
            f.chmod(stat.S_IMODE(f.lstat().st_mode) & ~0o222)
    for d in sorted(entries, key=lambda x: len(x.parts), reverse=True):
        d.chmod(stat.S_IMODE(d.stat().st_mode) & ~0o222)
    try:
        yield
    finally:
        for d in entries:
            d.chmod(stat.S_IMODE(d.stat().st_mode) | 0o200)
        for f in files:
            if not f.is_symlink():
                f.chmod(stat.S_IMODE(f.lstat().st_mode) | 0o200)


# ---- what a run must show ----


def assert_static_ok(res: Result, *, workspace: bool = False) -> None:
    """Every static step passed (outside_change is skipped with code workspace under --workspace)."""
    for step in STATIC:
        recs = res.step(step)
        if step == "outside_change" and workspace:
            assert [(r["status"], r["code"]) for r in recs] == [("skip", "workspace")], res.explain()
        else:
            assert [r["status"] for r in recs] == ["pass"], (step, recs, res.explain())


def assert_passes(res: Result, *, workspace: bool = False) -> None:
    """The gate passed: exit 0, every step passed, step 11 skipped (not requested)."""
    assert res.rc == 0, res.explain()
    assert_static_ok(res, workspace=workspace)
    for step in DYNAMIC[:-1]:
        assert [r["status"] for r in res.step(step)] == ["pass"], (step, res.step(step), res.explain())
    assert [(r["status"], r["code"]) for r in res.step("real_smoke")] == [("skip", "not_requested")]


# ---- version builders (P1 06 section 7: a rule misbehaves only under a value its fixture's rulebook sets) ----

RULE_HEADER = 'import type { RuleFactory } from "../../../kernel/src/api.ts";\n'
PASSING_TEST = 'import { test } from "node:test";\n\ntest("loads", () => {});\n'


def rule_source(key: str, on: str, *, default: str = "off", top: str = "", tail: str = "", header: str = RULE_HEADER) -> str:
    """A rule with values off and on; `on` is the text of its handlers object (allow, refuse, notify in scope)."""
    return (
        f"{header}{top}\n"
        "const rule: RuleFactory = ({ allow, refuse, notify }) => ({\n"
        f'  key: "{key}",\n'
        '  scope: ["forum"],\n'
        '  enforcement: "prevented",\n'
        '  value: { kind: "enum", values: ["off", "on"] },\n'
        f'  default: "{default}",\n'
        f'  describe: {{ off: "{key}: off.", on: "{key}: on." }},\n'
        f"  on: {on},\n"
        "});\n"
        "export default rule;\n"
        f"{tail}"
    )


def add_change(v: Path, component: str, key: str) -> None:
    m = json.loads((v / "manifest.json").read_text())
    if not any(c["component"] == component and c["key"] == key for c in m["changes"]):
        m["changes"].append({"component": component, "key": key, "what": f"{component} {key} (gate harness fixture)", "why": "A negative case of P1 06 section 7."})
    write_json(v / "manifest.json", m)


def edit_rulebook(v: Path, key: str, value: str | None) -> None:
    """Set (or, with None, remove) `forum.<key>` in the version's rulebook.yaml, and list the change."""
    lines = (v / "rulebook.yaml").read_text().split("\n")
    lines = [l for l in lines if not l.startswith(f"  {key}:")]
    if value is not None:
        lines.insert(lines.index("forum:") + 1, f"  {key}: {value}")
    (v / "rulebook.yaml").write_text("\n".join(lines))
    add_change(v, "rulebook", key)


def add_rule(v: Path, key: str, source: str, *, test: str = PASSING_TEST, value: str | None = "\"off\"") -> None:
    """Add or replace rules/<key>.ts and its test, with its `changes` entry; `value` is set in the rulebook (None: untouched)."""
    (v / "rules" / f"{key}.ts").write_text(source)
    (v / "rules" / f"{key}.test.ts").write_text(test)
    add_change(v, "rule", key)
    if value is not None:
        edit_rulebook(v, key, value)
