"""The proposer's workspace: an exported copy assembled by the host (02 sections 9.1 and 9.2; EA-7, EA-31, EA-32 d e i
j k, EA-43, EA-44, EA-47, EA-54; 04 section 2).

The workspace holds only what `create` puts there, step by step (EA-47); nothing is excluded by a filter that could
fail open (EA-31).

The host never runs git on the workspace repository after the session. `create` keeps a host-owned copy of `repo/`
as committed in the baseline commit, beside the workspace and outside its mount (`Workspace.baseline_dir`), and every
after-session comparison (`changed_paths`, `diff_guard`, `workspace_diff`) reads that copy and the working tree with
plain file operations. So nothing a session plants in `repo/.git` (configuration, filters, hooks, monitors, rewritten
objects, `info/attributes`) or in the tree (`.gitattributes`, nested repositories, `.git` files naming host paths,
pipes) is ever interpreted by the host.

Where the loop calls this module (02 section 4):

- `propose`: `Sources.from_run(cfg, state, main_checkout)`; `create(...)` (EA-47 steps 1 to 7, with
  `link_evidence = level != "host_user"` from `proposer.probe_isolation`); `evidence_digest(ws)` written to
  `host/<cNNN>/proposer/evidence-digest.json`; after the session: `diff_guard`, `snapshot`, `read_output` (the
  only way the host reads `out/proposal.md` and `out/check_plan.json`), `workspace_diff`, `collect_hook_requests`.
- `repair`: the same after-session calls.
- `record`: `file_hook_requests` (EA-44), then `remove` unless `workspace.keep`.
"""

from __future__ import annotations

import difflib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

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
GIT_NAME = re.compile(r"\.git|git~[0-9]+")  # after stripping trailing dots and spaces, any case (NTFS/HFS aliases)
OUTPUTS = ("proposal.md", "check_plan.json")  # read back from out/ (EA-45 step 3)
CLI_CONFIG_DIR = ".claude"  # the CLI's configuration folder under the synthetic HOME (EA-32 a)

# Limits on what the host reads back from the session's writable folders (decisions of E4; 02 section 5.1 has no
# keys for them). A child beyond them gets no version hash, so stage 0 rejects it.
MAX_OUTPUT_BYTES = 1_000_000  # out/proposal.md, out/check_plan.json
MAX_HOOK_REQUESTS = 20
MAX_HOOK_REQUEST_BYTES = 200_000
MAX_CHILD_FILES = 2_000
MAX_CHILD_BYTES = 20_000_000
MAX_DIFF_FILE_BYTES = 1_000_000  # a larger or non-text file is named in workspace.diff, not shown
GIT_TIMEOUT_SEC = 120

# The identity of the workspace's one commit. No operator configuration is read (`_git`).
_GIT_IDENTITY = ("-c", "user.name=decorum-evolver", "-c", "user.email=evolver@decorum.invalid",
                 "-c", "commit.gpgsign=false")
_GIT_HARDENING = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                  "-c", "core.attributesFile=/dev/null", "-c", "core.untrackedCache=false")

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
    def baseline_dir(self) -> Path:
        """The host's copy of `repo/` as committed in the baseline commit, without `.git`. It lies beside the
        workspace, so the container never mounts it."""
        return self.path.parent / f"{self.cid}.baseline"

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
    (EP-9), `history` the run's `history.md` (copied when it exists). `link_evidence` allows hard links for the
    evidence copies; the loop passes it only when the session runs in a container that mounts `evidence/` read-only
    (EA-47 step 6), and then the linked files keep their modes (they are the archive's inodes).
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
    baseline_dir = path.parent / f"{cid}.baseline"
    for old in (path, baseline_dir):
        remove_path(old)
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
        # 5. Its own repository with exactly one commit of everything in it, and the host's copy of that tree.
        _copy_tree(repo, baseline_dir)
        _git(repo, "init", "-q", "--template=", "-b", "main")
        _git(repo, "add", "--all", "--force", ".")
        _git(repo, *_GIT_IDENTITY, "commit", "-q", "--no-verify", "-m", "workspace baseline")
        baseline = _git(repo, "rev-parse", "HEAD").decode().strip()
        ws = Workspace(path=path, run_id=src.run_id, cid=cid, child=child_name, parent=parent_name,
                       baseline_commit=baseline, parent_sha256=parent_sha256)
        # 6. The evidence, then a check that no copied file names a host path (EP-43, EA-32 j).
        copy_evidence(ws, history, finished, link=link_evidence)
        _refuse_host_paths(ws.evidence, (main, src.root.resolve(), Path.home().resolve()))
        # 7. Empty out/, tmp/, home/ (with the CLI's empty configuration folder); TASK.md, render_session.py;
        #    read-only modes outside the four writable folders (linked evidence files keep the archive's modes).
        for d in (ws.out, ws.tmp, ws.home / CLI_CONFIG_DIR):
            d.mkdir(parents=True)
        (path / "TASK.md").write_text(task_text, encoding="utf-8")
        shutil.copyfile(src.render_session, path / "render_session.py")
        _make_read_only(path, keep=ws.writable, linked=ws.evidence if link_evidence else None)
        _make_read_only(baseline_dir, keep=(), linked=None)
    except BaseException:
        remove_path(path)
        remove_path(baseline_dir)
        raise
    return ws


def copy_evidence(ws: Workspace, history: Path, finished: Iterable[Path], *, link: bool) -> None:
    """EA-47 step 6: `evidence/history.md` (when the run has one yet) and `evidence/candidates/<cNNN>/` for each
    finished candidate. Regular files only, hard-linked when `link` and the file system allows it, otherwise copied.
    A symbolic link or any other kind of file in the archive stops the build: no link of any kind may point out of
    the workspace."""
    ws.evidence.mkdir()
    if os.path.lexists(history):
        _place_file(Path(history), ws.evidence / "history.md", link=link)
    candidates = ws.evidence / "candidates"
    candidates.mkdir()
    for folder in finished:
        folder = Path(folder)
        _check_name(CANDIDATE_ID, folder.name, "evidence candidate folder")
        _copy_tree(folder, candidates / folder.name, link=link)


def remove(ws: Workspace) -> None:
    remove_path(ws.path)
    remove_path(ws.baseline_dir)


def remove_path(path: Path) -> None:
    """Delete a folder the host built: give its folders back their write bit, then remove the tree (no link
    followed)."""
    if not os.path.lexists(path):
        return
    for dirpath, dirnames, _ in os.walk(path):
        for d in [dirpath, *(os.path.join(dirpath, n) for n in dirnames)]:
            st = os.lstat(d)
            if stat.S_ISDIR(st.st_mode):
                os.chmod(d, st.st_mode | stat.S_IRWXU)
    shutil.rmtree(path)


# ---------------------------------------------------------------------------------------------------------------
# After the session (EA-32 e; G0.2; EA-44; EA-45 steps 2 to 4). Plain file operations only: no git.


def changed_paths(ws: Workspace) -> list[str]:
    """Paths under `repo/` that differ from the baseline (added, removed, changed in content or kind; folders
    included), from the host's copy and the working tree. `repo/.git` itself is not compared; a `.git` anywhere
    else is an ordinary added path."""
    before, after = _entries(ws.baseline_dir), _entries(ws.repo, skip_top_git=True)
    changed = []
    for rel in before.keys() | after.keys():
        a, b = before.get(rel), after.get(rel)
        if a != b or (a and a[0] == "f" and not _same_bytes(ws.baseline_dir / rel, ws.repo / rel)):
            changed.append(rel)
    return sorted(changed)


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
    """G0.2 and EA-32 e. Records in the check-result shape, code `outside_child` for: a missing baseline commit, a
    link or special file in the child folder or `out/`, a `.git` (or an alias of it) anywhere under `repo/` but its
    own `.git`, a change outside the child folder, a changed parent copy; code `evidence_modified` when the evidence
    differs from `evidence_before` (the loop then records `void:evidence_modified` and stops the run for the
    operator). No message names a host path (EA-32 j): the repair turn shows these records to the session."""
    findings: list[dict] = []
    if not _commit_exists(ws):
        findings.append(_finding("outside_child", f"the baseline commit {ws.baseline_commit} no longer exists"))
    for folder in (ws.child_dir, ws.out):
        for p in _non_regular(folder):
            findings.append(_finding("outside_child", "a link or special file (EA-47: no link of any kind)",
                                     file=os.path.relpath(p, ws.path)))
    prefix = f"{VERSIONS}/{ws.child}/"
    git_named: list[str] = []
    for p in changed_paths(ws):
        top = _git_component(p)
        if top is not None:
            if top not in git_named:  # one finding per nested repository, not one per file inside it
                git_named.append(top)
                findings.append(_finding("outside_child", "a git repository or git metadata name (EA-47: the "
                                         "workspace has one repository, repo/.git)", file=f"repo/{top}"))
        elif not p.startswith(prefix):
            findings.append(_finding("outside_child", "changed outside the child folder", file=f"repo/{p}"))
    if _version_hash_or_none(ws.parent_dir) != ws.parent_sha256:
        findings.append(_finding("outside_child", "the parent's copy was changed",
                                 file=f"repo/{VERSIONS}/{ws.parent}"))
    now = evidence_digest(ws)
    if now["sha256"] != evidence_before["sha256"]:
        before = {f["path"]: f for f in evidence_before["files"]}
        after = {f["path"]: f for f in now["files"]}
        for p in sorted(set(before) | set(after)):
            if before.get(p) != after.get(p):
                findings.append(_finding("evidence_modified", "evidence changed, added or removed",
                                         file=f"evidence/{p}"))
    hosts = [str(p) for p in (ws.path, ws.baseline_dir, ws.path.parent, Path.home()) if str(p) not in ("", "/")]
    return [{k: _scrub(v, hosts) for k, v in f.items()} for f in findings]


def snapshot(ws: Workspace, dest: Path) -> str | None:
    """Copy the child folder to `dest` (a folder the archive names; this module never writes inside `candidates/`)
    and return its `hash version`. A partial copy left at `dest` by a crash is replaced, and the copy appears at
    `dest` only when complete. Only folders and regular files are copied, with default modes; links, special
    files and `.git` names are left behind (`diff_guard` reports them), so nothing outside the workspace is ever read
    through one. None (no hash; stage 0 rejects the version) when the child exceeds `MAX_CHILD_FILES` or
    `MAX_CHILD_BYTES`, or cannot be hashed (a name that is not UTF-8, two names equal after NFC normalisation)."""
    if not _is_real_dir(ws.child_dir):
        raise WorkspaceError(f"the child folder is not a folder: {ws.child_dir}")
    dest = Path(dest)
    partial = dest.with_name(dest.name + ".partial")
    remove_path(partial)
    partial.mkdir(parents=True)
    files = size = 0
    within = True
    for dirpath, dirnames, filenames in os.walk(ws.child_dir):
        rel = Path(dirpath).relative_to(ws.child_dir)
        dirnames[:] = [n for n in dirnames if not _git_name(n)
                       and stat.S_ISDIR(os.lstat(os.path.join(dirpath, n)).st_mode)]
        for name in dirnames:
            (partial / rel / name).mkdir()
        for name in filenames:
            if _git_name(name):
                continue
            files += 1
            within = files <= MAX_CHILD_FILES and within
            if within and _copy_regular(Path(dirpath) / name, partial / rel / name, MAX_CHILD_BYTES - size):
                size += os.lstat(partial / rel / name).st_size
    remove_path(dest)
    os.replace(partial, dest)
    copied_all = within and size <= MAX_CHILD_BYTES and not _too_big(ws.child_dir, MAX_CHILD_BYTES)
    return _version_hash_or_none(dest) if copied_all else None


def read_output(ws: Workspace, name: str) -> bytes | None:
    """The bytes of `out/proposal.md` or `out/check_plan.json` (EA-45 step 3), or None when it is missing, not a
    regular file, or larger than `MAX_OUTPUT_BYTES`. Never follows a link and never blocks on a pipe."""
    if name not in OUTPUTS:
        raise ValueError(f"not a proposer output: {name}")
    return _read_regular(ws.out / name, MAX_OUTPUT_BYTES) if _is_real_dir(ws.out) else None


def workspace_diff(ws: Workspace) -> str:
    """`workspace.diff` (04 section 15): `repo/` against the baseline, with new files, as a unified diff made by
    the host from its own copy (no git, so no attribute of the tree changes it). Files over `MAX_DIFF_FILE_BYTES`
    or not UTF-8 text are named, not shown. It never raises: a failure is reported in the text."""
    try:
        return "".join(_diff_one(ws, rel) for rel in changed_paths(ws))
    except Exception as e:  # noqa: BLE001 - the diff is a record for people; the round must go on
        hosts = [str(ws.path), str(ws.baseline_dir)]
        return f"# workspace.diff could not be made: {type(e).__name__}: {_scrub(str(e), hosts)}\n"


def collect_hook_requests(ws: Workspace, dest: Path) -> list[Path]:
    """Copy the regular `*.md` files of `out/hook-requests/` to `dest` (`host/<cNNN>/proposer/hook-requests/`;
    EA-44, EP-41), at most `MAX_HOOK_REQUESTS`, each at most `MAX_HOOK_REQUEST_BYTES`. Links and anything else are
    ignored. A hook request is never a finding."""
    src = ws.out / "hook-requests"
    copied: list[Path] = []
    if not (_is_real_dir(ws.out) and _is_real_dir(src)):
        return copied
    for entry in sorted(os.scandir(src), key=lambda e: e.name):
        if len(copied) == MAX_HOOK_REQUESTS:
            break
        body = _read_regular(Path(entry.path), MAX_HOOK_REQUEST_BYTES) if HOOK_REQUEST.fullmatch(entry.name) else None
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


def _git(cwd: Path, *args: str) -> bytes:
    """Git on a tree the host made itself (the main checkout, or the workspace repository before the session),
    without the operator's configuration, prompts or optional locks, and with a time limit."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.devnull, "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0"}
    try:
        proc = subprocess.run(["git", *_GIT_HARDENING, "-C", str(cwd), *args], capture_output=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise WorkspaceError(f"git {args[0]} gave no answer in {GIT_TIMEOUT_SEC} s in {cwd}") from None
    if proc.returncode != 0:
        raise WorkspaceError(f"git {args[0]} failed in {cwd}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def _commit_exists(ws: Workspace) -> bool:
    """The baseline commit is still a loose object of `repo/.git` (a new repository's one commit is not packed).
    Checked by its file, so no git runs on a repository the session could have changed."""
    obj = ws.repo / ".git" / "objects" / ws.baseline_commit[:2] / ws.baseline_commit[2:]
    return os.path.lexists(obj) and stat.S_ISREG(os.lstat(obj).st_mode)


def _export(main: Path, commit: str, paths: Sequence[str], dest: Path) -> None:
    """`git archive <commit> -- <paths>` unpacked into `dest`: folders and regular files only."""
    archive = _git(main, "archive", "--format=tar", commit, "--", *paths)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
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
    if not _is_real_dir(src):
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


def _read_regular(src: Path, limit: int | None = None) -> bytes | None:
    """The bytes of a regular file, or None (not regular, or more than `limit` bytes)."""
    fd = _open_regular(src)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as f:
        data = f.read() if limit is None else f.read(limit + 1)
    return None if limit is not None and len(data) > limit else data


def _copy_regular(src: Path, dst: Path, limit: int | None = None) -> bool:
    """Copy one regular file of at most `limit` bytes to a new file with default modes. False, and nothing copied,
    for anything else."""
    data = _read_regular(src, limit)
    if data is None:
        return False
    with open(dst, "xb") as g:
        g.write(data)
    return True


def _entries(root: Path, *, skip_top_git: bool = False) -> dict[str, tuple]:
    """Every entry under `root` by relative path: ("d",), ("f", size), ("l", target) or ("o", file type)."""
    found: dict[str, tuple] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        if skip_top_git and dirpath == str(root):
            dirnames[:] = [n for n in dirnames if n != ".git"]
            filenames = [n for n in filenames if n != ".git"]
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            st = os.lstat(full)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if stat.S_ISDIR(st.st_mode):
                found[rel] = ("d",)
            elif stat.S_ISREG(st.st_mode):
                found[rel] = ("f", st.st_size)
            elif stat.S_ISLNK(st.st_mode):
                found[rel] = ("l", os.readlink(full))
            else:
                found[rel] = ("o", stat.S_IFMT(st.st_mode))
    return found


def _same_bytes(a: Path, b: Path) -> bool:
    fa, fb = _open_regular(a), _open_regular(b)
    if fa is None or fb is None:
        for fd in (fa, fb):
            if fd is not None:
                os.close(fd)
        return False
    with os.fdopen(fa, "rb") as x, os.fdopen(fb, "rb") as y:
        while True:
            ca, cb = x.read(1 << 16), y.read(1 << 16)
            if ca != cb:
                return False
            if not ca:
                return True


def _diff_one(ws: Workspace, rel: str) -> str:
    old, new = ws.baseline_dir / rel, ws.repo / rel
    a, b = _diff_text(old), _diff_text(new)
    if a is None or b is None:
        return f"Changed (not shown: a folder, link, special, large or non-text file): a/{rel} b/{rel}\n"
    lines = difflib.unified_diff(a.splitlines(keepends=True), b.splitlines(keepends=True),
                                 "/dev/null" if not os.path.lexists(old) else f"a/{rel}",
                                 "/dev/null" if not os.path.lexists(new) else f"b/{rel}")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


def _diff_text(p: Path) -> str | None:
    """'' for a missing path, the text of a small UTF-8 regular file, else None."""
    if not os.path.lexists(p):
        return ""
    data = _read_regular(p, MAX_DIFF_FILE_BYTES)
    if data is None or b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _git_name(name: str) -> bool:
    return GIT_NAME.fullmatch(name.rstrip(" .").lower()) is not None


def _git_component(rel: str) -> str | None:
    """`rel` up to its first `.git`-like component, or None."""
    parts = rel.split("/")
    for i, part in enumerate(parts):
        if _git_name(part):
            return "/".join(parts[:i + 1])
    return None


def _too_big(folder: Path, limit: int) -> bool:
    total = 0
    for dirpath, _, filenames in os.walk(folder):
        for name in filenames:
            total += os.lstat(os.path.join(dirpath, name)).st_size
            if total > limit:
                return True
    return False


def _refuse_host_paths(folder: Path, prefixes: Iterable[Path]) -> None:
    needles = {str(p).encode() for p in prefixes if str(p) not in ("", "/")}
    for dirpath, _, filenames in os.walk(folder):
        for name in filenames:
            data = Path(dirpath, name).read_bytes()
            for needle in needles:
                if needle in data:
                    rel = os.path.relpath(os.path.join(dirpath, name), folder)
                    raise WorkspaceError(f"evidence/{rel} names an absolute host path (EP-43 scrub failed)")


def _make_read_only(root: Path, keep: Iterable[Path], linked: Path | None) -> None:
    """Clear the write bits of every folder and file under `root`, except inside the folders in `keep`, and except
    the files under `linked` (hard links share the archive's inodes, whose modes are the archive's)."""
    keep = {str(k) for k in keep}
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = [n for n in dirnames if os.path.join(dirpath, n) not in keep]
        if linked is None or not (dirpath == str(linked) or dirpath.startswith(str(linked) + os.sep)):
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


def _scrub(value: object, hosts: Sequence[str]) -> object:
    """Replace every host path prefix in a string by `<host>` (longest first)."""
    if not isinstance(value, str):
        return value
    for h in sorted(hosts, key=len, reverse=True):
        value = value.replace(h, "<host>")
    return value


def _finding(code: str, message: str, *, file: str | None = None) -> dict:
    return {"step": GUARD_STEP, "status": "fail", "code": code, "message": message, "file": file, "line": None,
            "key": None, "seconds": 0}
