"""The proposer's workspace: an exported copy assembled by the host (02 sections 9.1 and 9.2; EA-7, EA-31, EA-32 d e i
j k, EA-43, EA-44, EA-47, EA-54; 04 section 2).

The workspace holds only what `create` puts there, step by step (EA-47); nothing is excluded by a filter that could
fail open (EA-31). Every git command runs with the host's own hardened configuration (`_git`), so a workspace
repository that a session touched cannot make the host run its hooks, monitors or diff drivers.

Where the loop calls this module (02 section 4):

- `propose`: `Sources.from_run(cfg, state, main_checkout)`; `create(...)` (EA-47 steps 1 to 7, with
  `link_evidence = level != "host_user"` from `proposer.probe_isolation`); `evidence_digest(ws)` written to
  `host/<cNNN>/proposer/evidence-digest.json`; after the session: `diff_guard`, `snapshot`, `read_output` (the
  only way the host reads `out/proposal.md` and `out/check_plan.json`), `workspace_diff`, `collect_hook_requests`.
- `repair`: the same after-session calls.
- `record`: `file_hook_requests` (EA-44), then `remove` unless `workspace.keep`.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence

from loop import hashes

LOOP = Path(__file__).resolve().parent

# EA-47 step 1: taken from the lock commit. Step 2: taken from state.guides_commit (EA-43).
LOCKED_EXPORTS = (
    "decorum/kernel",
    "decorum/prompts",
    "decorum/evolver/contracts",
    "decorum/evolver/check.sh",
    "decorum/evolver/new_version.sh",
)
GUIDE_EXPORTS = ("decorum/evolver/guides", "decorum/evolver/reference")
KERNEL_LOCK = "decorum/evolver/kernel.lock"
VERSIONS = "decorum/versions"
BASE_VERSION = "v000-base"

VERSION_NAME = re.compile(r"v[0-9]{3}-[a-z0-9-]+")  # contracts/layouts.md section 1.2
CANDIDATE_ID = re.compile(r"c[0-9]{3}")
RUN_ID = re.compile(r"[a-z0-9][a-z0-9-]*")  # run.slug pattern (02 section 5.1); also a Docker name part
HOOK_REQUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
OUTPUTS = ("proposal.md", "check_plan.json")  # read back from out/ (EA-45 step 3)
CLI_CONFIG_DIR = ".claude"  # the CLI's configuration folder under the synthetic HOME (EA-32 a)

# The identity of the workspace's one commit. No operator configuration is read (`_git`).
_GIT_IDENTITY = ("-c", "user.name=decorum-evolver", "-c", "user.email=evolver@decorum.invalid",
                 "-c", "commit.gpgsign=false")
# Neutralise every configuration a session could have planted in a workspace repository's .git/config.
_GIT_HARDENING = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false",
                  "-c", "core.quotePath=false")

GUARD_STEP = "G0.2"  # 03 section 3; records have the check-result shape (02 section 13 decision 13)

# Backend.new_version(parent, name, dest, cwd) of 02 section 3; it raises when new_version.sh fails.
NewVersion = Callable[[str, str, Path, Path], None]


class WorkspaceError(Exception):
    """The workspace could not be built as EA-47 requires (the loop records `void:workspace_failed`, exit 2)."""


@dataclass(frozen=True)
class Sources:
    """What a workspace is assembled from (EA-47): the main checkout and the commits `init` recorded."""

    main_checkout: Path
    lock_commit: str
    guides_commit: str
    root: Path  # workspace.root, expanded
    run_id: str
    render_session: Path = LOOP / "render_session.py"

    @classmethod
    def from_run(cls, cfg: dict, state: dict, main_checkout: Path) -> "Sources":
        return cls(main_checkout=Path(main_checkout), lock_commit=state["lock_commit"],
                   guides_commit=state["guides_commit"], root=Path(cfg["workspace"]["root"]).expanduser(),
                   run_id=state["run_id"])


@dataclass(frozen=True)
class Workspace:
    """`<workspace.root>/<run-id>/<cNNN>/` (02 section 9.1). Rebuilt on resume from `meta.json`
    (`version_name`, `parent_version_name`, `parent_sha256`, `proposer.baseline_commit`)."""

    path: Path
    run_id: str
    cid: str
    child: str
    parent: str
    baseline_commit: str
    parent_sha256: str

    @property
    def repo(self) -> Path:
        return self.path / "repo"

    @property
    def versions(self) -> Path:
        return self.repo / VERSIONS

    @property
    def child_dir(self) -> Path:
        return self.versions / self.child

    @property
    def parent_dir(self) -> Path:
        return self.versions / self.parent

    @property
    def evidence(self) -> Path:
        return self.path / "evidence"

    @property
    def out(self) -> Path:
        return self.path / "out"

    @property
    def tmp(self) -> Path:
        return self.path / "tmp"

    @property
    def home(self) -> Path:
        return self.path / "home"

    @property
    def writable(self) -> tuple[Path, Path, Path, Path]:
        """The only folders a session may write (EA-32 d; EP-7)."""
        return (self.child_dir, self.out, self.tmp, self.home)


def workspace_path(src: Sources, cid: str) -> Path:
    _check_name(RUN_ID, src.run_id, "run id")
    _check_name(CANDIDATE_ID, cid, "candidate id")
    return src.root.resolve() / src.run_id / cid


# ---------------------------------------------------------------------------------------------------------------
# create / remove (EA-47)


def create(src: Sources, cid: str, *, parent_name: str, parent_dir: Path, base_dir: Path, child_name: str,
           history: Path, finished: Sequence[Path], task_text: str, link_evidence: bool,
           new_version: NewVersion) -> Workspace:
    """Assemble the workspace of candidate `cid` (EA-47 steps 1 to 7) and return it.

    `parent_dir` is `candidates/<parent>/version/`, `base_dir` is `candidates/c000/version/` (copied only when the
    parent is not `v000-base`), `finished` the archive folders of the candidates whose status is not `in_progress`
    (EP-9), `history` the run's `history.md`. `link_evidence` allows hard links for the evidence copies; the loop
    passes it only when the session runs in a container that mounts `evidence/` read-only (EA-47 step 6).
    On any failure the partial workspace is removed and the error re-raised.
    """
    for pattern, value, what in ((VERSION_NAME, parent_name, "parent"), (VERSION_NAME, child_name, "child")):
        _check_name(pattern, value, f"{what} version name")
    if parent_name == child_name:
        raise WorkspaceError(f"the child cannot be named like its parent: {child_name}")
    main = src.main_checkout.resolve()
    path = workspace_path(src, cid)
    if path == main or main in path.parents:
        raise WorkspaceError(f"workspace.root must lie outside the repository (EA-7): {path}")
    if path.exists():
        remove_path(path)
    repo = path / "repo"
    try:
        repo.mkdir(parents=True)
        # 1. The lock commit's kernel, prompts and hash-locked evolver files; kernel.lock from the main checkout.
        _export(main, src.lock_commit, LOCKED_EXPORTS, repo)
        _copy_kernel_lock(main, src.lock_commit, repo)
        # 2. Guides and references at state.guides_commit (EA-43).
        _export(main, src.guides_commit, GUIDE_EXPORTS, repo)
        # 3. The parent, and v000-base when it is not the parent; nothing else under decorum/versions/.
        versions = repo / VERSIONS
        versions.mkdir()
        _copy_tree(parent_dir, versions / parent_name)
        if parent_name != BASE_VERSION:
            _copy_tree(base_dir, versions / BASE_VERSION)
        parent_sha256 = hashes.hash_version(versions / parent_name)
        # 4. The child, made by the exported new_version.sh (02 section 6.1).
        new_version(parent_name, child_name, versions, repo)
        if not (versions / child_name / "manifest.json").is_file():
            raise WorkspaceError(f"new_version.sh did not create {VERSIONS}/{child_name}")
        # 5. Its own repository with exactly one commit of everything in it.
        _git(repo, "init", "-q", "--template=", "-b", "main")
        _git(repo, "add", "--all", "--force", ".")
        _git(repo, *_GIT_IDENTITY, "commit", "-q", "--no-verify", "-m", "workspace baseline")
        baseline = _git(repo, "rev-parse", "HEAD").strip()
        ws = Workspace(path=path, run_id=src.run_id, cid=cid, child=child_name, parent=parent_name,
                       baseline_commit=baseline, parent_sha256=parent_sha256)
        # 6. The evidence, then a check that no copied file names a host path (EP-43, EA-32 j).
        copy_evidence(ws, history, finished, link=link_evidence)
        _refuse_host_paths(ws.evidence, (main, src.root.resolve(), Path.home().resolve()))
        # 7. Empty out/, tmp/, home/ (with the CLI's empty configuration folder); TASK.md, render_session.py;
        #    read-only modes outside the four writable folders.
        for d in (ws.out, ws.tmp, ws.home / CLI_CONFIG_DIR):
            d.mkdir(parents=True)
        (path / "TASK.md").write_text(task_text, encoding="utf-8")
        shutil.copyfile(src.render_session, path / "render_session.py")
        _make_read_only(path, keep=ws.writable)
    except BaseException:
        remove_path(path)
        raise
    return ws


def copy_evidence(ws: Workspace, history: Path, finished: Iterable[Path], *, link: bool) -> None:
    """EA-47 step 6: `evidence/history.md` and `evidence/candidates/<cNNN>/` for each finished candidate.

    Regular files only, hard-linked when `link` and the file system allows it, otherwise copied. A symbolic link
    or any other kind of file in the archive stops the build: no link of any kind may point out of the workspace.
    """
    ws.evidence.mkdir()
    _place_file(Path(history), ws.evidence / "history.md", link=link)
    candidates = ws.evidence / "candidates"
    candidates.mkdir()
    for folder in finished:
        folder = Path(folder)
        _check_name(CANDIDATE_ID, folder.name, "evidence candidate folder")
        _copy_tree(folder, candidates / folder.name, link=link)


def remove(ws: Workspace) -> None:
    remove_path(ws.path)


def remove_path(path: Path) -> None:
    """Delete a workspace folder: give its folders back their write bit, then remove the tree (no link followed)."""
    if not os.path.lexists(path):
        return
    for dirpath, dirnames, _ in os.walk(path):
        for d in [dirpath, *(os.path.join(dirpath, n) for n in dirnames)]:
            st = os.lstat(d)
            if stat.S_ISDIR(st.st_mode):
                os.chmod(d, st.st_mode | stat.S_IRWXU)
    shutil.rmtree(path)


# ---------------------------------------------------------------------------------------------------------------
# After the session (EA-32 e; G0.2; EA-44; EA-45 step 2 and 4)


def changed_paths(ws: Workspace) -> list[str]:
    """Paths under `repo/` that differ from the baseline commit: modified, added, deleted, untracked and git-ignored.
    The working tree is compared through the host's own scratch index (`_staged`), so neither the workspace's index
    (assume-unchanged or skip-worktree marks) nor its ignore rules can hide a change."""
    with _staged(ws) as env:
        out = _ws_git(ws, "diff", "--cached", "--name-only", "--no-renames", "-z", ws.baseline_commit, env=env)
    return sorted(p for p in out.split("\0") if p)


def evidence_digest(ws: Workspace) -> dict:
    """The content of `evidence-digest.json` (02 section 5.12): path, size and modification time of every entry
    under `evidence/` that is not a folder (a planted link or special file is listed too), sorted by path."""
    files = []
    for dirpath, dirnames, filenames in os.walk(ws.evidence):
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            st = os.lstat(full)
            if stat.S_ISDIR(st.st_mode):
                continue
            files.append({"path": os.path.relpath(full, ws.evidence).replace(os.sep, "/"),
                          "size": st.st_size, "mtime_ns": st.st_mtime_ns})
    files.sort(key=lambda f: f["path"])
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8", errors="surrogateescape")).hexdigest()
    return {"schema_version": 1, "files": files, "sha256": digest}


def diff_guard(ws: Workspace, evidence_before: dict) -> list[dict]:
    """G0.2 and EA-32 e. Records in the check-result shape, code `outside_child` for a change outside the child
    folder, a missing baseline commit, a changed parent copy, or a link or special file in a writable folder; code
    `evidence_modified` when the evidence differs from `evidence_before` (the loop then records
    `void:evidence_modified` and stops the run for the operator)."""
    findings: list[dict] = []
    if not _commit_exists(ws):
        findings.append(_finding("outside_child", f"the baseline commit {ws.baseline_commit} no longer exists"))
    else:
        prefix = f"{VERSIONS}/{ws.child}/"
        try:
            changed = changed_paths(ws)
        except WorkspaceError as e:
            findings.append(_finding("outside_child", f"the workspace repository cannot be compared: {e}"))
            changed = []
        for p in changed:
            if not p.startswith(prefix):
                findings.append(_finding("outside_child", "changed outside the child folder", file=f"repo/{p}"))
    if _version_hash_or_none(ws.parent_dir) != ws.parent_sha256:
        findings.append(_finding("outside_child", "the parent's copy was changed",
                                 file=f"repo/{VERSIONS}/{ws.parent}"))
    for folder in (ws.child_dir, ws.out):
        for p in _non_regular(folder):
            findings.append(_finding("outside_child", "a link or special file (EA-47: no link of any kind)",
                                     file=os.path.relpath(p, ws.path)))
    now = evidence_digest(ws)
    if now["sha256"] != evidence_before["sha256"]:
        before = {f["path"]: f for f in evidence_before["files"]}
        after = {f["path"]: f for f in now["files"]}
        for p in sorted(set(before) | set(after)):
            if before.get(p) != after.get(p):
                findings.append(_finding("evidence_modified", "evidence changed, added or removed",
                                         file=f"evidence/{p}"))
    return findings


def snapshot(ws: Workspace, dest: Path) -> str | None:
    """Copy the child folder to `dest` (a new folder the archive provides; this module never writes inside
    `candidates/`) and return its `hash version`, or None when the copy cannot be hashed (a file name that is not
    UTF-8, or two names equal after NFC normalisation: stage 0 rejects such a version). Only folders and regular
    files are copied, with default modes; a link or special file is left behind (`diff_guard` reports it), so
    nothing outside the workspace is ever read through one."""
    if not _is_real_dir(ws.child_dir):
        raise WorkspaceError(f"the child folder is not a folder: {ws.child_dir}")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)
    for dirpath, dirnames, filenames in os.walk(ws.child_dir):
        rel = Path(dirpath).relative_to(ws.child_dir)
        dirnames[:] = [n for n in dirnames if stat.S_ISDIR(os.lstat(os.path.join(dirpath, n)).st_mode)]
        for name in dirnames:
            (dest / rel / name).mkdir()
        for name in filenames:
            _copy_regular(Path(dirpath) / name, dest / rel / name)
    return _version_hash_or_none(dest)


def read_output(ws: Workspace, name: str) -> bytes | None:
    """The bytes of `out/proposal.md` or `out/check_plan.json` (EA-45 step 3), or None when it is missing or not a
    regular file. Never follows a link and never blocks on a pipe the session left behind."""
    if name not in OUTPUTS:
        raise ValueError(f"not a proposer output: {name}")
    return _read_regular(ws.out / name) if _is_real_dir(ws.out) else None


def workspace_diff(ws: Workspace) -> str:
    """`workspace.diff` (04 section 15): `repo/` against the baseline commit, with new files. The host stages the
    working tree in its own scratch index and object folder, so nothing inside the (read-only) workspace repository
    is written."""
    with _staged(ws) as env:
        return _ws_git(ws, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--binary", ws.baseline_commit,
                       env=env)


@contextmanager
def _staged(ws: Workspace) -> Iterator[dict]:
    """The working tree of `repo/` staged, ignored files included, in a scratch index and object folder of the
    host's own, over the baseline tree. Nothing inside the (read-only) workspace repository is written."""
    with tempfile.TemporaryDirectory(prefix="decorum-diff-") as scratch:
        env = {"GIT_INDEX_FILE": os.path.join(scratch, "index"),
               "GIT_OBJECT_DIRECTORY": os.path.join(scratch, "objects"),
               "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(ws.repo / ".git" / "objects")}
        os.mkdir(env["GIT_OBJECT_DIRECTORY"])
        _ws_git(ws, "read-tree", ws.baseline_commit, env=env)
        _ws_git(ws, "add", "--all", "--force", ".", env=env)
        yield env


def collect_hook_requests(ws: Workspace, dest: Path) -> list[Path]:
    """Copy the regular `*.md` files of `out/hook-requests/` to `dest` (`host/<cNNN>/proposer/hook-requests/`;
    EA-44, EP-41). Links and anything else are ignored. A hook request is never a finding."""
    src = ws.out / "hook-requests"
    copied: list[Path] = []
    if not (_is_real_dir(ws.out) and _is_real_dir(src)):
        return copied
    for entry in sorted(os.scandir(src), key=lambda e: e.name):
        body = _read_regular(Path(entry.path)) if HOOK_REQUEST.fullmatch(entry.name) else None
        if body is not None:
            Path(dest).mkdir(parents=True, exist_ok=True)
            target = Path(dest) / entry.name
            target.write_bytes(body)
            copied.append(target)
    return copied


def file_hook_requests(collected: Path, main_checkout: Path, date: str) -> list[Path]:
    """At RECORD: file each collected request as `decorum/evolver/hook-requests/<date>-<slug>.md` in the main
    checkout (EA-44). Running it again files nothing twice; a different file with the same name gets `-2`, `-3`."""
    _check_name(DATE, date, "date")
    target_dir = Path(main_checkout) / "decorum" / "evolver" / "hook-requests"
    filed: list[Path] = []
    for src in sorted(Path(collected).glob("*.md")):
        body = src.read_bytes()
        slug = re.sub(r"[^a-z0-9-]+", "-", src.stem.lower()).strip("-") or "request"
        n = 1
        while True:
            target = target_dir / (f"{date}-{slug}.md" if n == 1 else f"{date}-{slug}-{n}.md")
            if not target.exists():
                target_dir.mkdir(parents=True, exist_ok=True)
                target.write_bytes(body)
                filed.append(target)
                break
            if target.read_bytes() == body:
                break
            n += 1
    return filed


def workspace_gate_argv(ws: Workspace) -> list[str]:
    """The proposer's own gate run (02 section 6.2, EA-54; contracts/cli.md section 8.2), from the workspace root.
    Its environment is the session's (`proposer.build_env`): `TMPDIR` is the workspace's `tmp/`."""
    return ["repo/decorum/evolver/check.sh", f"repo/{VERSIONS}/{ws.child}", "--out", "out/check", "--workspace"]


# ---------------------------------------------------------------------------------------------------------------
# helpers


def _check_name(pattern: re.Pattern, value: str, what: str) -> None:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise WorkspaceError(f"invalid {what}: {value!r}")


def _git_env(extra: dict | None = None) -> dict:
    """Git without the operator's configuration, prompts or optional locks."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.devnull, "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0"}
    return {**env, **(extra or {})}


def _git(cwd: Path, *args: str, env: dict | None = None) -> str:
    proc = subprocess.run(["git", *_GIT_HARDENING, "-C", str(cwd), *args], capture_output=True,
                          env=_git_env(env), check=False)
    if proc.returncode != 0:
        what = next((a for a in args if not a.startswith("-")), "")
        raise WorkspaceError(f"git {what} failed in {cwd}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout.decode("utf-8", errors="surrogateescape")


def _ws_git(ws: Workspace, *args: str, env: dict | None = None) -> str:
    """Git on the workspace repository, with its folder and work tree named explicitly (a `core.worktree` or a
    `.git` file planted by a session cannot redirect it)."""
    return _git(ws.repo, f"--git-dir={ws.repo / '.git'}", f"--work-tree={ws.repo}", *args, env=env)


def _commit_exists(ws: Workspace) -> bool:
    try:
        _ws_git(ws, "cat-file", "-e", f"{ws.baseline_commit}^{{commit}}")
    except WorkspaceError:
        return False
    return True


def _export(main: Path, commit: str, paths: Sequence[str], dest: Path) -> None:
    """`git archive <commit> -- <paths>` unpacked into `dest`: folders and regular files only."""
    proc = subprocess.run(["git", *_GIT_HARDENING, "-C", str(main), "archive", "--format=tar", commit, "--",
                           *paths], capture_output=True, env=_git_env())
    if proc.returncode != 0:
        raise WorkspaceError(f"git archive {commit} failed: {proc.stderr.decode(errors='replace').strip()}")
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tar:
        members = tar.getmembers()
        for m in members:
            if not (m.isfile() or m.isdir()):
                raise WorkspaceError(f"{m.name} at {commit} is a link or special file; none may enter a workspace")
        tar.extractall(dest, members=members, filter="data")
    for p in paths:
        if not (dest / p).exists():
            raise WorkspaceError(f"{p} is missing at {commit}")


def _copy_kernel_lock(main: Path, lock_commit: str, repo: Path) -> None:
    src = main / KERNEL_LOCK
    try:
        lock = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise WorkspaceError(f"cannot read {src}: {e}") from None
    if lock.get("commit") != lock_commit:
        raise WorkspaceError(f"{KERNEL_LOCK} records commit {lock.get('commit')}, the run's lock commit is "
                             f"{lock_commit}: the kernel was relocked")
    _copy_file(src, repo / KERNEL_LOCK)


def _copy_tree(src: Path, dst: Path, *, link: bool = False) -> None:
    """Copy folders and regular files; refuse a link or special file anywhere in `src`."""
    src = Path(src)
    if not stat.S_ISDIR(os.lstat(src).st_mode):
        raise WorkspaceError(f"not a folder: {src}")
    dst.mkdir()
    for dirpath, dirnames, filenames in os.walk(src):
        rel = Path(dirpath).relative_to(src)
        for name in dirnames:
            if not stat.S_ISDIR(os.lstat(os.path.join(dirpath, name)).st_mode):
                raise WorkspaceError(f"a link in {src}: {rel / name}")
            (dst / rel / name).mkdir()
        for name in filenames:
            _place_file(Path(dirpath) / name, dst / rel / name, link=link)


def _place_file(src: Path, dst: Path, *, link: bool) -> None:
    if not stat.S_ISREG(os.lstat(src).st_mode):
        raise WorkspaceError(f"not a regular file: {src}")
    if link:
        try:
            os.link(src, dst, follow_symlinks=False)
            return
        except OSError:
            pass  # another file system, or links not allowed: a real copy
    _copy_file(src, dst)


def _copy_file(src: Path, dst: Path) -> None:
    if not _copy_regular(src, dst):
        raise WorkspaceError(f"not a regular file: {src}")


def _open_regular(src: Path) -> int | None:
    """A read descriptor of `src` if it is a regular file, else None: no link is followed and opening a pipe does
    not block."""
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return fd


def _read_regular(src: Path) -> bytes | None:
    fd = _open_regular(src)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read()


def _copy_regular(src: Path, dst: Path) -> bool:
    """Copy one regular file's bytes to a new file with default modes. False (nothing copied) for anything else."""
    fd = _open_regular(src)
    if fd is None:
        return False
    with os.fdopen(fd, "rb") as f, open(dst, "xb") as g:
        shutil.copyfileobj(f, g)
    return True


def _refuse_host_paths(folder: Path, prefixes: Iterable[Path]) -> None:
    needles = {str(p).encode() for p in prefixes if str(p) not in ("", "/")}
    for dirpath, _, filenames in os.walk(folder):
        for name in filenames:
            data = Path(dirpath, name).read_bytes()
            for needle in needles:
                if needle in data:
                    rel = os.path.relpath(os.path.join(dirpath, name), folder)
                    raise WorkspaceError(f"evidence/{rel} names an absolute host path (EP-43 scrub failed)")


def _make_read_only(root: Path, keep: Iterable[Path]) -> None:
    """Clear the write bits of every folder and file under `root`, except inside the folders in `keep`."""
    keep = {str(k) for k in keep}
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = [n for n in dirnames if os.path.join(dirpath, n) not in keep]
        for name in filenames:
            _clear_write(os.path.join(dirpath, name))
    for dirpath, _, _ in os.walk(root, topdown=False):
        if not any(dirpath == k or dirpath.startswith(k + os.sep) for k in keep):
            _clear_write(dirpath)


def _clear_write(p: str) -> None:
    mode = os.lstat(p).st_mode
    os.chmod(p, stat.S_IMODE(mode) & ~0o222)


def _is_real_dir(p: Path) -> bool:
    return os.path.lexists(p) and stat.S_ISDIR(os.lstat(p).st_mode)


def _non_regular(folder: Path) -> list[str]:
    found: list[str] = []
    if not os.path.lexists(folder):
        return found
    if not _is_real_dir(folder):
        return [str(folder)]
    for dirpath, dirnames, filenames in os.walk(folder):
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            mode = os.lstat(full).st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                found.append(full)
    return sorted(found)


def _version_hash_or_none(folder: Path) -> str | None:
    try:
        return hashes.hash_version(folder)
    except Exception:  # noqa: BLE001 - the reference hash raises its own HashError (and OSError) on such a folder
        return None


def _finding(code: str, message: str, *, file: str | None = None) -> dict:
    return {"step": GUARD_STEP, "status": "fail", "code": code, "message": message, "file": file, "line": None,
            "key": None, "seconds": 0}
