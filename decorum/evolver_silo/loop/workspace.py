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
from typing import Callable, Iterable, Iterator, Sequence

from loop import hashes, paths

LOOP = Path(__file__).resolve().parent

# EA-47 step 1: taken from the lock commit: phase 1's contracts (the formats, and the reference hash new_version.sh
# uses). Step 2: taken from state.guides_commit (EA-43): this arm's guides, its new_version.sh with the modules that
# script imports, and check_version.py. The Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md section 6) exports no
# kernel, no prompt frames, no check.sh and no rule reference pages: no trial of this arm runs the Decorum kernel.
LOCKED_EXPORTS = (
    str(paths.CONTRACTS_REL),  # phase 1's files, shared with the rules Evolver (paths.SHARED)
)
GUIDE_EXPORTS = (
    str(paths.GUIDES_REL),  # the arm's own guides (decorum/evolver_silo/guides/)
    str(paths.NEW_VERSION_SH_REL),
    str(paths.SILO_REL / "__init__.py"), str(paths.SILO_REL / "new_version.py"),
    str(paths.SILO_REL / "check_version.py"),
    str(paths.OWN_REL / "loop" / "__init__.py"), str(paths.OWN_REL / "loop" / "paths.py"),
    str(paths.OWN_REL / "loop" / "hashes.py"),
)
# Step 2b: read from the Silo-Bench checkout (not a git path of this repository): the sources that say exactly how
# a rule is checked, what its view holds, how a wiring is read and what the agents are told. They are copied to
# `repo/silo-bench/`, where check_version.py finds the validators. A trial's behaviour is pinned by the engine hash
# every job records (`config.json` `decorum.silo.sha256`), not by this copy.
SILO_REFERENCE = ("decorum_rules.py", "src/rules.py", "src/wiring.py", "src/transcript.py", "src/vote.py",
                  "src/utils/metrics.py",  # imported by vote.py: with it `from src.transcript import History` works
                  "src/utils/prompts.py", "prompts/agents_profile.md")
SILO_REFERENCE_DIR = "silo-bench"
KERNEL_LOCK = str(paths.KERNEL_LOCK_REL)
VERSIONS = "decorum/versions"  # the workspace's versions folder (parent, child and the run's base)
BASE_VERSION = "v000-silo-base"  # the root of a Silo-Bench Evolver run, unless the configuration names another
BASE_VERSION_REL = paths.VERSIONS_REL / BASE_VERSION  # kept outside decorum/versions/
# The files of the child a session may change at all (stage 0, G0.4, narrows it to the run's arm: `gates.editable`).
EDITABLE = (paths.RULEBOOK, paths.WIRING, paths.MANIFEST)

VERSION_NAME = re.compile(r"v[0-9]{3}-[a-z0-9-]+")  # contracts/layouts.md section 1.2
CANDIDATE_ID = re.compile(r"c[0-9]{3}")
DRY_RUN_ID = "dry-run"  # the setup check's agent dry run (05 section 5 (b1)): a workspace, never a candidate
WORKSPACE_ID = re.compile(r"c[0-9]{3}|dry-run")  # who may have a workspace: a candidate, or the dry run
RUN_ID = re.compile(r"[a-z0-9][a-z0-9-]*")  # run.slug pattern (02 section 5.1); also a Docker name part
HOOK_REQUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
GIT_NAME = re.compile(r"\.git|git~[0-9]+")  # after stripping trailing dots and spaces, any case (NTFS/HFS aliases)
OUTPUTS = ("proposal.md", "check_plan.json")  # read back from out/ (EA-45 step 3)
CLI_CONFIG_DIRS = (".claude", ".codex")  # each CLI's empty configuration folder under the synthetic HOME

# Limits on what the host reads back from the session's writable folders (decisions of E4; 02 section 5.1 has no
# keys for them). A child beyond them gets no version hash, so stage 0 rejects it.
MAX_OUTPUT_BYTES = 1_000_000  # out/proposal.md, out/check_plan.json
MAX_HOOK_REQUESTS = 20
MAX_HOOK_REQUEST_BYTES = 200_000
MAX_CHILD_ENTRIES = 2_000  # files and folders of the child
MAX_CHILD_BYTES = 20_000_000
MAX_REPO_ENTRIES = 50_000  # the whole of repo/: guides, contracts, the Silo-Bench reference files, three versions
MAX_EVIDENCE_ENTRIES = 500_000
MAX_DEPTH = 32  # a deeper or longer path is not walked: it is a finding (PATH_MAX, descriptors held per level)
MAX_REL_PATH = 512
MAX_DIFF_BYTES = 5_000_000  # workspace.diff, then "truncated"
MAX_DIFF_PATHS = 500
MAX_DIFF_FILE_BYTES = 100_000  # a larger, longer or non-text file is named in workspace.diff, not shown,
MAX_DIFF_FILE_LINES = 2_000  # which bounds difflib's work on hostile input
MAX_WRITABLE_BYTES = 2_000_000_000  # the session watchdog: allocated bytes under child, out/, tmp/, home/
MAX_WRITABLE_ENTRIES = 200_000  # per writable folder
GIT_TIMEOUT_SEC = 120
VERSION_ENTRIES = paths.VERSION_ENTRIES  # what `hash version` covers: rulebook.py, wiring.json
VERSION_FOLDERS = ()  # a Silo version folder holds files only
ARCHIVED_FILES = (*paths.VERSION_ENTRIES, paths.MANIFEST)
EXCLUDED_NAME = "node_modules"  # never hashed below an entry (layouts.md 4.2), so never archived
CONTROL = re.compile(r"[\x00-\x1f\x7f]")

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


class TreeError(Exception):
    """A tree the host will not read: deeper, longer or larger than the limits, or unreadable."""


@dataclass(frozen=True)
class Sources:
    """What a workspace is assembled from (EA-47): the main checkout and the commits `init` recorded."""

    main_checkout: Path
    lock_commit: str
    guides_commit: str
    root: Path  # workspace.root, expanded
    run_id: str
    render_session: Path = LOOP / "render_session.py"
    behaviour: Path = LOOP / "behaviour.py"  # copied beside render_session.py: the behaviour counts (standard library)
    owner: str = ""  # `owner_key` of the run folder: tells apart runs of one name in two checkouts (02 section 9.2)
    silo_bench: Path | None = None  # the Silo-Bench checkout whose reference sources are copied (None: none found)

    @classmethod
    def from_run(cls, cfg: dict, state: dict, main_checkout: Path) -> "Sources":
        return cls(main_checkout=Path(main_checkout), lock_commit=state["lock_commit"],
                   guides_commit=state["guides_commit"], root=Path(cfg["workspace"]["root"]).expanduser(),
                   run_id=state["run_id"], silo_bench=find_silo_bench())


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
    owner: str = ""  # `Sources.owner`: in the session's container, forwarder and network names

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


OWNER_FILE = ".owner"  # in <workspace.root>/<run-id>/: the absolute path of the run folder that owns it


def owner_key(run_dir: Path) -> str:
    """A short hash of the absolute run folder: two runs of one name in two checkouts get different names."""
    return hashlib.sha256(str(Path(run_dir).resolve()).encode()).hexdigest()[:8]


def claim_root(root: Path, run_id: str, run_dir: Path) -> None:
    """`<root>/<run-id>/` belongs to one run folder (02 section 9.2: sessions of two runs never share a workspace).
    Write the owner marker when there is none; raise WorkspaceError when another run folder owns it (a second
    checkout running a run of the same name with the same `workspace.root`)."""
    _check_name(RUN_ID, run_id, "run id")
    folder = Path(root).expanduser().resolve() / run_id
    marker = folder / OWNER_FILE
    owner = str(Path(run_dir).resolve())
    if os.path.lexists(marker):
        found = read_regular(marker, 4096)
        if found is None or found.decode("utf-8", errors="replace").strip() != owner:
            raise WorkspaceError(f"{folder} belongs to another run folder "
                                 f"({(found or b'?').decode('utf-8', errors='replace').strip()}); give this run "
                                 "another id or another workspace.root")
        return
    folder.mkdir(parents=True, exist_ok=True)
    marker.write_text(owner + "\n", encoding="utf-8")


def workspace_path(src: Sources, cid: str) -> Path:
    _check_name(RUN_ID, src.run_id, "run id")
    _check_name(WORKSPACE_ID, cid, "workspace id (a candidate id, or the dry run's)")
    return src.root.resolve() / src.run_id / cid


def base_version_dir(cfg: dict | None = None, tree: Path | None = None) -> Path:
    """The run's root version folder: `run.base_version` of the configuration (a path, absolute or relative to the
    tree; the key `evolve.base_version` reads), by default `decorum/evolver_silo/versions/v000-silo-base`. `evolve.py init` makes `c000` of it; `create` copies `candidates/c000/version/` under its manifest name."""
    tree = Path(tree) if tree is not None else paths.TREE
    named = ((cfg or {}).get("run") or {}).get("base_version")
    if not named:
        return tree / BASE_VERSION_REL
    return Path(named).expanduser() if Path(named).expanduser().is_absolute() else tree / named


def _manifest_name(version_dir: Path) -> str | None:
    try:
        name = json.loads((Path(version_dir) / "manifest.json").read_text(encoding="utf-8")).get("name")
    except (OSError, ValueError, AttributeError):
        return None
    return name if isinstance(name, str) and VERSION_NAME.fullmatch(name) else None


# ---------------------------------------------------------------------------------------------------------------
# create / remove (EA-47)


def find_silo_bench() -> Path | None:
    """The Silo-Bench checkout (`paths.silo_bench_dir`), or None when there is none (a free run on the fake backend
    needs none; a real run's pre-flight refuses without one)."""
    try:
        return paths.silo_bench_dir()
    except paths.SiloBenchMissing:
        return None


def copy_silo_reference(silo_bench: Path, repo: Path) -> None:
    """EA-47 step 2b: the `SILO_REFERENCE` files of the Silo-Bench checkout under `repo/silo-bench/`, with the empty
    package files `src/__init__.py` and `src/utils/__init__.py`, so that `from src.rules import ...` works there."""
    dest = repo / SILO_REFERENCE_DIR
    for rel in SILO_REFERENCE:
        source = Path(silo_bench) / rel
        if not source.is_file() or source.is_symlink():
            raise WorkspaceError(f"the Silo-Bench checkout {silo_bench} has no regular file {rel}")
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        _copy_file(source, dest / rel)
    for package in ("src", "src/utils"):
        (dest / package / "__init__.py").write_text("", encoding="utf-8")


def create(src: Sources, cid: str, *, parent_name: str, parent_dir: Path, base_dir: Path, child_name: str,
           history: Path, finished: Sequence[Path], task_text: str, link_evidence: bool,
           new_version: NewVersion, base_name: str | None = None) -> Workspace:
    """Assemble the workspace of candidate `cid` (EA-47 steps 1 to 7) and return it.

    `parent_dir` is `candidates/<parent>/version/`, `base_dir` is `candidates/c000/version/`, the run's root version
    (`v000-silo-base` by default), copied as `base_name` (by default the name in its manifest) only when the parent is
    not that version; `finished` the archive folders of the candidates whose status is not `in_progress`
    (EP-9), `history` the run's `history.md` (copied when it exists). `link_evidence` allows hard links for the
    evidence copies; the loop passes it only when the session runs in a container that mounts `evidence/` read-only
    (EA-47 step 6), and then the linked files keep their modes (they are the archive's inodes).
    On any failure the partial workspace is removed and the error re-raised.
    """
    base_name = base_name or _manifest_name(base_dir) or BASE_VERSION
    for pattern, value, what in ((VERSION_NAME, parent_name, "parent"), (VERSION_NAME, child_name, "child"),
                                 (VERSION_NAME, base_name, "base")):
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
        # 1. The lock commit's contracts; kernel.lock from the main checkout.
        _export(main, src.lock_commit, LOCKED_EXPORTS, repo)
        _copy_kernel_lock(main, src.lock_commit, repo)
        # 2. The arm's guides, new_version.sh and check_version.py at state.guides_commit (EA-43); then Silo-Bench's
        #    reference sources, when a checkout is there.
        _export(main, src.guides_commit, GUIDE_EXPORTS, repo)
        if src.silo_bench is not None:
            copy_silo_reference(src.silo_bench, repo)
        # 3. The parent, and the run's base when it is not the parent; nothing else under decorum/versions/.
        versions = repo / VERSIONS
        versions.mkdir(parents=True)
        _copy_tree(parent_dir, versions / parent_name)
        if parent_name != base_name:
            _copy_tree(base_dir, versions / base_name)
        parent_sha256 = hashes.hash_version(versions / parent_name)
        # 4. The child, made by the exported new_version.sh (02 section 6.1; `backend.ScriptCommands.new_version`).
        new_version(parent_name, child_name, versions, repo)
        if not (versions / child_name / "manifest.json").is_file():
            raise WorkspaceError(f"new_version.sh did not create {VERSIONS}/{child_name}")
        # 5. Its own repository with exactly one commit of everything in it, and the host's copy of that tree.
        #    (This arm has no kernel and no package folder to mount into it.)
        _copy_tree(repo, baseline_dir)
        baseline = _commit_everything(repo)
        ws = Workspace(path=path, run_id=src.run_id, cid=cid, child=child_name, parent=parent_name,
                       baseline_commit=baseline, parent_sha256=parent_sha256, owner=src.owner)
        # 6. The evidence, then a check that no copied file names a host path (EP-43, EA-32 j).
        copy_evidence(ws, history, finished, link=link_evidence)
        _refuse_host_paths(ws.evidence, (main, src.root.resolve(), Path.home().resolve()))
        # 7. Empty out/, tmp/, home/ (with the CLI's empty configuration folder); TASK.md, render_session.py and
        #    behaviour.py; read-only modes outside the four writable folders (linked evidence files keep the
        #    archive's modes). The child stays writable as a whole: that only `EDITABLE` changed is stage 0's check
        #    (a fake proposer may write elsewhere on purpose, to be rejected there).
        for d in (ws.out, ws.tmp, *(ws.home / name for name in CLI_CONFIG_DIRS)):
            d.mkdir(parents=True)
        (path / "TASK.md").write_text(task_text, encoding="utf-8")
        shutil.copyfile(src.render_session, path / "render_session.py")
        shutil.copyfile(src.behaviour, path / "behaviour.py")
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
    """Delete a folder the host built, however deep: walked through folder descriptors (one held at a time), each
    folder opened without following a link and given back its owner's write bit through its descriptor. Every climb
    by `..` is checked against the (device, inode) recorded on the way down; a mismatch (the tree was moved during
    the removal) stops it with WorkspaceError."""
    path = Path(path)
    if not os.path.lexists(path):
        return
    if not is_real_dir(path):
        path.unlink()
        return
    cur = _open_dir(path, None)
    pending, names, inodes = [os.listdir(cur)], [], [_identity(cur)]
    try:
        while True:
            if pending[-1]:
                name = pending[-1].pop()
                if stat.S_ISDIR(os.lstat(name, dir_fd=cur).st_mode):
                    child = _open_dir(name, cur)
                    os.close(cur)
                    cur = child
                    pending.append(os.listdir(cur))
                    names.append(name)
                    inodes.append(_identity(cur))
                else:
                    os.unlink(name, dir_fd=cur)
                continue
            pending.pop()
            if not names:
                break
            up = os.open("..", os.O_RDONLY | os.O_DIRECTORY, dir_fd=cur)
            os.close(cur)
            cur = up
            inodes.pop()
            if _identity(cur) != inodes[-1]:
                raise WorkspaceError(f"{path} changed while it was being removed; it was left in place")
            os.rmdir(names.pop(), dir_fd=cur)
    finally:
        os.close(cur)
    os.rmdir(path)


def _open_dir(name: str | Path, dir_fd: int | None) -> int:
    """A descriptor of folder `name` (never through a link), with the owner's read, write and search bits set on
    it. A folder that cannot be opened for lack of a read bit gets it first, never through a link: by a no-follow
    chmod where the system has one, else (Linux) through an `O_PATH` descriptor; with neither, WorkspaceError and
    the tree is left for removal by hand."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except PermissionError:
        _chmod_no_follow(name, dir_fd)
        fd = os.open(name, flags, dir_fd=dir_fd)
    os.fchmod(fd, stat.S_IRWXU)
    return fd


def _chmod_no_follow(name: str | Path, dir_fd: int | None) -> None:
    try:
        os.chmod(name, stat.S_IRWXU, dir_fd=dir_fd, follow_symlinks=False)
        return
    except NotImplementedError:  # Linux has no no-follow chmod
        pass
    o_path = getattr(os, "O_PATH", None)
    if o_path is None or not os.path.isdir("/proc/self/fd"):
        raise WorkspaceError(f"a locked folder {name!r} cannot be opened without following a link; the tree is "
                             "left for removal by hand")
    try:
        pfd = os.open(name, o_path | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except OSError:
        raise WorkspaceError(f"{name!r} is no longer a folder (a link was put in its place); the tree is left for "
                             "removal by hand") from None
    try:
        os.chmod(f"/proc/self/fd/{pfd}", stat.S_IRWXU)  # the descriptor names the folder itself, never a link
    finally:
        os.close(pfd)


def _identity(fd: int) -> tuple[int, int]:
    st = os.fstat(fd)
    return st.st_dev, st.st_ino


# ---------------------------------------------------------------------------------------------------------------
# After the session (EA-32 e; G0.2; EA-44; EA-45 steps 2 to 4). Plain file operations only: no git.


def changed_paths(ws: Workspace) -> list[str]:
    """Paths under `repo/` that differ from the baseline (added, removed, changed in content or kind; folders
    included), from the host's copy and the working tree, both walked through folder descriptors. `repo/.git`
    itself is not compared; a `.git` anywhere else is an ordinary added path. A change of file mode alone is not a
    change (the version hash ignores modes; no host step depends on them). Raises TreeError past the limits."""
    before = _entries(ws.baseline_dir, max_entries=MAX_REPO_ENTRIES)
    after = _entries(ws.repo, max_entries=MAX_REPO_ENTRIES, skip_top_git=True)
    return sorted(rel for rel in before.keys() | after.keys() if before.get(rel) != after.get(rel))


def evidence_digest(ws: Workspace) -> dict:
    """The content of `evidence-digest.json` (02 section 5.12): path, size and modification time of every entry
    under `evidence/` that is not a folder (a planted link or special file is listed too), sorted by path."""
    files = [{"path": rel, "size": st.st_size, "mtime_ns": st.st_mtime_ns}
             for rel, st, _, _ in _walk(ws.evidence, max_entries=MAX_EVIDENCE_ENTRIES) if not stat.S_ISDIR(st.st_mode)]
    files.sort(key=lambda f: f["path"])
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8", errors="surrogateescape")).hexdigest()
    return {"schema_version": 1, "files": files, "sha256": digest}


def writable_usage(ws: Workspace) -> int:
    """Bytes allocated under the four writable folders, for the session watchdog. Raises TreeError past
    `MAX_WRITABLE_ENTRIES` entries in a folder or on an unreadable folder. A limitation, documented: a file that a
    session deleted while keeping it open is not counted (the container's own limits, and the size of its in-memory
    /tmp, bound that at the container levels; at `host_user` nothing does)."""
    return sum(st.st_blocks * 512 for folder in ws.writable
               for _, st, _, _ in _walk(folder, max_entries=MAX_WRITABLE_ENTRIES, max_depth=64, max_rel=4096))


def diff_guard(ws: Workspace, evidence_before: dict) -> list[dict]:
    """G0.2 and EA-32 e. Records in the check-result shape:

    - `outside_child` (step G0.2): a missing baseline commit; a link or special file in the child folder or `out/`;
      a `.git` (or an alias of it) anywhere under `repo/` but its own `.git`; a change outside the child folder; a
      changed parent copy; a tree the host will not walk (too deep, too long, too many entries, unreadable);
    - `forbidden_file` (step G0.4): an entry of the child that a version folder does not hold and the snapshot
      therefore does not archive (layouts.md 1.1: anything beside `rulebook.yaml`, `rules/`, `playbook/`, `team/`,
      `manifest.json`, and any `node_modules`), or a name holding a line break or control character;
    - `evidence_modified`: the evidence differs from `evidence_before` (the loop then records
      `void:evidence_modified` and stops the run for the operator).

    No message names a host path (EA-32 j): the repair turn shows these records to the session."""
    findings: list[dict] = []
    if not commit_exists(ws):
        findings.append(_finding("outside_child", f"the baseline commit {ws.baseline_commit} no longer exists"))
    for folder in (ws.child_dir, ws.out):
        where = os.path.relpath(folder, ws.path)
        try:
            for rel in _non_regular(folder):
                findings.append(_finding("outside_child", "a link or special file (EA-47: no link of any kind)",
                                         file=f"{where}/{rel}"))
        except TreeError as e:
            findings.append(_finding("outside_child", f"the folder cannot be walked: {e}", file=where))
    try:
        changed = changed_paths(ws)
    except TreeError as e:
        findings.append(_finding("outside_child", f"repo/ cannot be compared with its baseline: {e}", file="repo"))
        changed = []
    prefix = f"{VERSIONS}/{ws.child}/"
    reported: set[str] = set()
    for p in changed:
        git_top = _git_component(p)
        if git_top is not None:
            code, step, top = "outside_child", GUARD_STEP, git_top
            message = "a git repository or git metadata name (EA-47: the workspace has one repository, repo/.git)"
        elif not p.startswith(prefix):
            code, step, top, message = "outside_child", GUARD_STEP, p, "changed outside the child folder"
        elif CONTROL.search(p):
            code, step, top = "forbidden_file", "G0.4", p.encode("unicode_escape").decode("ascii")
            message = "a name with a line break or control character"
        elif (extra := _unarchived(p[len(prefix):])) is not None:
            code, step, top = "forbidden_file", "G0.4", prefix + extra
            message = "not part of a version folder (layouts.md 1.1); it is not archived"
        else:
            continue
        if top not in reported:  # one record per entry, not one per file inside it
            reported.add(top)
            findings.append({**_finding(code, message, file=f"repo/{top}"), "step": step})
    if _version_hash_or_none(ws.parent_dir) != ws.parent_sha256:
        findings.append(_finding("outside_child", "the parent's copy was changed",
                                 file=f"repo/{VERSIONS}/{ws.parent}"))
    try:
        now = evidence_digest(ws)
    except TreeError as e:
        findings.append(_finding("evidence_modified", f"the evidence cannot be walked: {e}", file="evidence"))
    else:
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
    """Copy what a Silo version folder holds from the child (`rulebook.py`, `wiring.json`, `manifest.json`;
    regular files only, default modes) to
    `dest` (a folder the archive names; this module never writes inside `candidates/`) and return its
    `hash version`, so the archive holds exactly what the hash covers plus the manifest. A partial copy left at
    `dest` by a crash is replaced; the copy appears at `dest` only when complete. None (no hash; stage 0 rejects the
    version) when the child exceeds `MAX_CHILD_ENTRIES` (folders count) or `MAX_CHILD_BYTES`, cannot be walked, or
    cannot be hashed (a name that is not UTF-8, two names equal after NFC normalisation). What is left behind is
    reported by `diff_guard`."""
    if not is_real_dir(ws.child_dir):
        raise WorkspaceError(f"the child folder is not a folder: {ws.child_dir}")
    dest = Path(dest)
    partial = dest.with_name(dest.name + ".partial")
    remove_path(partial)
    partial.mkdir(parents=True)
    complete, size = True, 0
    try:
        for rel, st, dirfd, name in _walk(ws.child_dir, max_entries=MAX_CHILD_ENTRIES):
            if _unarchived(rel) is not None:
                continue
            if stat.S_ISDIR(st.st_mode):
                (partial / rel).mkdir()
            elif stat.S_ISREG(st.st_mode):
                data = _read_at(dirfd, name, MAX_CHILD_BYTES - size)
                if data is None:
                    complete = False
                    continue
                with open(partial / rel, "xb") as f:
                    f.write(data)
                size += len(data)
    except TreeError:
        complete = False
    remove_path(dest)
    os.replace(partial, dest)
    return _version_hash_or_none(dest) if complete else None


def read_output(ws: Workspace, name: str) -> bytes | None:
    """The bytes of `out/proposal.md` or `out/check_plan.json` (EA-45 step 3), or None when it is missing, not a
    regular file, or larger than `MAX_OUTPUT_BYTES`. Never follows a link and never blocks on a pipe."""
    if name not in OUTPUTS:
        raise ValueError(f"not a proposer output: {name}")
    return read_regular(ws.out / name, MAX_OUTPUT_BYTES) if is_real_dir(ws.out) else None


def workspace_diff(ws: Workspace) -> str:
    """`workspace.diff` (04 section 15): `repo/` against the baseline, with new files, as a unified diff made by
    the host from its own copy (no git, so no attribute of the tree changes it). At most `MAX_DIFF_PATHS` paths and
    about `MAX_DIFF_BYTES`, then "truncated"; a file over `MAX_DIFF_FILE_BYTES` or `MAX_DIFF_FILE_LINES`, not UTF-8
    text, or named with a control character is named, not shown. It never raises: a failure is reported in the
    text."""
    hosts = [str(ws.path), str(ws.baseline_dir)]
    try:
        changed = changed_paths(ws)
        parts, total = [], 0
        for i, rel in enumerate(changed):
            if i == MAX_DIFF_PATHS or total > MAX_DIFF_BYTES:
                parts.append(f"# truncated: {len(changed) - i} more changed paths are not shown\n")
                break
            parts.append(_diff_one(ws, rel))
            total += len(parts[-1])
        return "".join(parts)
    except Exception as e:  # noqa: BLE001 - the diff is a record for people; the round must go on
        return f"# workspace.diff could not be made: {type(e).__name__}: {_scrub(str(e), hosts)}\n"


def collect_hook_requests(ws: Workspace, dest: Path) -> list[Path]:
    """Copy the regular `*.md` files of `out/hook-requests/` to `dest` (`host/<cNNN>/proposer/hook-requests/`;
    EA-44, EP-41), at most `MAX_HOOK_REQUESTS`, each at most `MAX_HOOK_REQUEST_BYTES`. Links and anything else are
    ignored. A hook request is never a finding."""
    src = ws.out / "hook-requests"
    copied: list[Path] = []
    if not (is_real_dir(ws.out) and is_real_dir(src)):
        return copied
    for entry in sorted(os.scandir(src), key=lambda e: e.name):
        if len(copied) == MAX_HOOK_REQUESTS:
            break
        body = read_regular(Path(entry.path), MAX_HOOK_REQUEST_BYTES) if HOOK_REQUEST.fullmatch(entry.name) else None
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
    target_dir = Path(main_checkout) / paths.HOOK_REQUESTS_REL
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


def editable_paths(ws: Workspace) -> tuple[str, ...]:
    """The repository paths (relative to `repo/`) a session may change: the child's `EDITABLE` files. The session
    can check its files with `check_version.py`; stage 0 checks the change on the host."""
    return tuple(f"{VERSIONS}/{ws.child}/{name}" for name in EDITABLE)


# ---------------------------------------------------------------------------------------------------------------
# helpers


def _check_name(pattern: re.Pattern, value: str, what: str) -> None:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise WorkspaceError(f"invalid {what}: {value!r}")


def _git(cwd: Path, *args: str, stdin: bytes = b"") -> bytes:
    """Git on a tree the host made itself (the main checkout, or the workspace repository before the session),
    without the operator's configuration, prompts or optional locks, and with a time limit."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.devnull, "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0"}
    try:
        proc = subprocess.run(["git", *_GIT_HARDENING, "-C", str(cwd), *args], capture_output=True, env=env,
                              input=stdin, timeout=GIT_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise WorkspaceError(f"git {args[0]} gave no answer in {GIT_TIMEOUT_SEC} s in {cwd}") from None
    if proc.returncode != 0:
        raise WorkspaceError(f"git {args[0]} failed in {cwd}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def _commit_everything(repo: Path) -> str:
    """`git init` and one commit of every file under `repo`, built with plumbing that never reads attributes or
    runs a filter (`hash-object --no-filters`, `update-index --index-info`), so no `.gitattributes` copied in with a
    parent (a `working-tree-encoding`, a filter) can change or break it. Returns the commit id."""
    files = sorted((Path(d) / n).relative_to(repo).as_posix() for d, _, names in os.walk(repo) for n in names)
    if any(CONTROL.search(f) for f in files):
        raise WorkspaceError("a file name with a control character cannot enter the workspace repository")
    _git(repo, "init", "-q", "--template=", "-b", "main")
    shas = _git(repo, "hash-object", "-w", "--no-filters", "--stdin-paths",
                stdin="".join(f"{f}\n" for f in files).encode()).decode().split()
    modes = ["100755" if os.stat(repo / f).st_mode & 0o100 else "100644" for f in files]
    _git(repo, "update-index", "-z", "--index-info",
         stdin="".join(f"{m} {h}\t{f}\0" for m, h, f in zip(modes, shas, files, strict=True)).encode())
    tree = _git(repo, "write-tree").decode().strip()
    commit = _git(repo, *_GIT_IDENTITY, "commit-tree", tree, "-m", "workspace baseline").decode().strip()
    _git(repo, "update-ref", "refs/heads/main", commit)
    return commit


def commit_exists(ws: Workspace) -> bool:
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
    if not is_real_dir(src):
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


def read_regular(src: Path, limit: int | None = None) -> bytes | None:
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
    data = read_regular(src, limit)
    if data is None:
        return False
    with open(dst, "xb") as g:
        g.write(data)
    return True


def walk(root: Path, *, max_entries: int) -> Iterator[tuple[str, os.stat_result, int, str]]:
    """`_walk` for other modules (the proposer's rollout meter): the same descriptors, links and limits."""
    return _walk(root, max_entries=max_entries)


def read_range(dirfd: int, name: str, start: int, end: int) -> bytes | None:
    """Bytes `start` to `end` of the regular file `name` in folder `dirfd`, or None when it is not one."""
    fd = _open_at(dirfd, name)
    if fd is None:
        return None
    try:
        return os.pread(fd, end - start, start)
    finally:
        os.close(fd)


def fresh_config_dir(ws: Workspace, name: str, keep: str) -> None:
    """Before a repair turn: replace `home/<name>` by a new folder holding only a copy of its `<keep>/` subfolder
    (folders and regular files, never a link), so nothing else the first session wrote there (configuration, hooks,
    memories, auth) reaches the repair turn. The session has ended; the copy is made through folder descriptors."""
    if not is_real_dir(ws.home):
        raise WorkspaceError("home/ is not a folder")
    old, staging = ws.home / name, ws.home / f"{name}.repair"
    remove_path(staging)
    staging.mkdir()
    if is_real_dir(old) and is_real_dir(old / keep):
        (staging / keep).mkdir()
        for rel, st, dirfd, fname in _walk(old / keep, max_entries=MAX_REPO_ENTRIES):
            if stat.S_ISDIR(st.st_mode):
                (staging / keep / rel).mkdir()
            elif stat.S_ISREG(st.st_mode) and (fd := _open_at(dirfd, fname)) is not None:
                with os.fdopen(fd, "rb") as f, open(staging / keep / rel, "xb") as g:
                    shutil.copyfileobj(f, g)
    remove_path(old)
    os.replace(staging, old)


def _walk(root: Path, *, max_entries: int, max_depth: int = MAX_DEPTH, max_rel: int = MAX_REL_PATH,
          skip_top_git: bool = False) -> Iterator[tuple[str, os.stat_result, int, str]]:
    """(relative path, lstat, folder descriptor, name) of every entry under `root`, top down, walked through folder
    descriptors (the system never resolves a path longer than one name) and never through a link. The descriptor is
    valid until the next item. Raises TreeError past the limits or on an unreadable folder."""
    def unreadable(e: OSError) -> None:
        raise TreeError(f"a folder cannot be read ({e.strerror})")

    if not is_real_dir(root):
        raise TreeError("not a folder")
    top, count = str(root), 0
    for dirpath, dirnames, filenames, dirfd in os.fwalk(top, onerror=unreadable):
        rel_dir = dirpath[len(top) + 1:]
        if skip_top_git and not rel_dir:
            dirnames[:] = [n for n in dirnames if n != ".git"]
            filenames = [n for n in filenames if n != ".git"]
        depth = rel_dir.count("/") + 1 if rel_dir else 0
        for name in [*dirnames, *filenames]:
            rel = f"{rel_dir}/{name}" if rel_dir else name
            count += 1
            if count > max_entries:
                raise TreeError(f"more than {max_entries} entries")
            if depth >= max_depth or len(rel) > max_rel:
                raise TreeError(f"a path deeper than {max_depth} or longer than {max_rel} characters")
            try:
                st = os.lstat(name, dir_fd=dirfd)
            except OSError as e:
                raise TreeError(f"an entry cannot be read ({e.strerror})") from None
            yield rel, st, dirfd, name


def _entries(root: Path, *, max_entries: int, skip_top_git: bool = False) -> dict[str, tuple]:
    """Every entry under `root` by relative path: ("d",), ("f", sha256), ("l", target) or ("o", file type)."""
    found: dict[str, tuple] = {}
    for rel, st, dirfd, name in _walk(root, max_entries=max_entries, skip_top_git=skip_top_git):
        if stat.S_ISDIR(st.st_mode):
            found[rel] = ("d",)
        elif stat.S_ISREG(st.st_mode):
            found[rel] = ("f", _hash_at(dirfd, name))
        elif stat.S_ISLNK(st.st_mode):
            found[rel] = ("l", os.readlink(name, dir_fd=dirfd))
        else:
            found[rel] = ("o", stat.S_IFMT(st.st_mode))
    return found


def _open_at(dirfd: int, name: str) -> int | None:
    """A read descriptor of a regular file `name` in folder `dirfd`, else None (no link followed, no pipe blocks)."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirfd)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return fd


def _hash_at(dirfd: int, name: str) -> str | None:
    fd = _open_at(dirfd, name)
    if fd is None:
        return None
    h = hashlib.sha256()
    with os.fdopen(fd, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_at(dirfd: int, name: str, limit: int) -> bytes | None:
    fd = _open_at(dirfd, name)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as f:
        data = f.read(limit + 1)
    return None if len(data) > limit else data


def _unarchived(rel: str) -> str | None:
    """For a path inside a version folder: the part of it that a version folder does not hold (so it is neither
    hashed nor archived), or None."""
    parts = rel.split("/")
    if parts[0] in ARCHIVED_FILES and len(parts) == 1:
        return None
    if parts[0] not in VERSION_FOLDERS:
        return parts[0]
    for i, part in enumerate(parts[1:], 1):
        if part == EXCLUDED_NAME or _git_name(part):
            return "/".join(parts[:i + 1])
    return None


def _diff_one(ws: Workspace, rel: str) -> str:
    if CONTROL.search(rel):
        return "# changed, not shown: a path whose name holds a line break or control character\n"
    old, new = ws.baseline_dir / rel, ws.repo / rel
    a, b = _diff_text(old), _diff_text(new)
    if a is None or b is None or max(a.count("\n"), b.count("\n")) > MAX_DIFF_FILE_LINES:
        return (f"# changed, not shown (a folder, link, special, large or non-text file; {_size(old)} -> "
                f"{_size(new)} bytes): {rel}\n")
    lines = difflib.unified_diff(a.splitlines(keepends=True), b.splitlines(keepends=True),
                                 "/dev/null" if not os.path.lexists(old) else f"a/{rel}",
                                 "/dev/null" if not os.path.lexists(new) else f"b/{rel}")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


def _diff_text(p: Path) -> str | None:
    """'' for a missing path, the text of a small UTF-8 regular file, else None."""
    if not os.path.lexists(p):
        return ""
    data = read_regular(p, MAX_DIFF_FILE_BYTES)
    if data is None or b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _size(p: Path) -> str:
    return str(os.lstat(p).st_size) if os.path.lexists(p) else "-"


def _git_name(name: str) -> bool:
    return GIT_NAME.fullmatch(name.rstrip(" .").lower()) is not None


def _git_component(rel: str) -> str | None:
    """`rel` up to its first `.git`-like component, or None."""
    parts = rel.split("/")
    for i, part in enumerate(parts):
        if _git_name(part):
            return "/".join(parts[:i + 1])
    return None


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


def is_real_dir(p: Path) -> bool:
    return os.path.lexists(p) and stat.S_ISDIR(os.lstat(p).st_mode)


def _non_regular(folder: Path) -> list[str]:
    """Paths (relative to `folder`) of the links and special files under it; `.` when `folder` itself is not a
    folder. Raises TreeError past the limits."""
    if not os.path.lexists(folder):
        return []
    if not is_real_dir(folder):
        return ["."]
    return [rel for rel, st, _, _ in _walk(folder, max_entries=MAX_REPO_ENTRIES)
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode))]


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
