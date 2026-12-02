"""Manual promotion of a flagged candidate (`02` section 10, EA-33 to EA-35; `06` WE2.9, WE8.6).

The loop never commits anything. After the rounds the operator runs `evolve.py promote <cNNN> --run <id>`, which
copies `candidates/<cNNN>/version/` to `decorum/evolver_prompt/versions/<version_name>/` of the main checkout (beside
the lead base `v001-lead-base`, outside `decorum/versions/`, so the rules gate and `--relock-versions` never see a
prompt version; docs/PRDs/evolver-prompt/PLAN.md 4.4) and makes one commit
on branch `evolver/main` that holds that folder and the hook requests RECORD filed under
`decorum/evolver/hook-requests/` in this run (EA-34, EA-44; listed per candidate in
`host/<cNNN>/proposer/hook-requests-filed.json`), nothing else: an operator's draft there is never committed. Preconditions: `state.stop` is set; no candidate
is in progress (`state.current` is null); the run is not a setup run; the candidate is flagged; the checkout is on
`evolver/main`; the destination does not exist; the parent's folder exists (in `decorum/evolver_prompt/versions/`, else
`decorum/versions/`) and its `hash version` is the manifest's `parent_sha256` (parents are promoted before their
children; the lead base is tracked); `hash version` of
the copy (`dest`, after the copy) is `meta.version_sha256`. A failed precondition or a git error changes nothing.
If the folder and its commit already exist with the same hash, the promotion is only recorded.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from loop import decisions, hashes, paths
from loop import select as selection
from loop.archive import Archive, read_json

BRANCH = "evolver/main"
HOOK_REQUESTS = str(paths.HOOK_REQUESTS_REL)  # filed by the host at RECORD (EA-44); shared with the rules Evolver
VERSIONS_REL = paths.OWN_REL / "versions"  # where prompt versions are promoted (beside the lead base)
FILED = "hook-requests-filed.json"  # host/<cNNN>/proposer/: the files RECORD filed for that candidate


def filed_hook_requests(archive: Archive, tree: Path) -> list[str]:
    """The hook-request files RECORD filed in this run (listed in `host/<cNNN>/proposer/hook-requests-filed.json`)
    that exist and are not yet committed as they are; an operator's own file under `hook-requests/` is never
    picked up."""
    found = set()
    for record in sorted(archive.host_dir.glob(f"c*/proposer/{FILED}")):
        for rel in read_json(record):
            if rel.startswith(HOOK_REQUESTS + "/") and (tree / rel).is_file() and \
                    _git(tree, "status", "--porcelain", "--untracked-files=all", "--", rel).stdout.strip():
                found.add(rel)
    return sorted(found)


class PromoteError(Exception):
    """A failed precondition or git error (exit 2; nothing changed)."""


def _git(tree: Path, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(tree), *argv], capture_output=True, text=True)


def message(archive: Archive, cid: str, parent_sha256: str) -> tuple[str, str]:
    """The commit's title and body (EA-34)."""
    meta, st = archive.get(cid), archive.state()
    score = decisions.version_score(archive, cid)
    passes = selection.score_passes(archive.attempts(cid))
    title = f"evolver: flag {meta['version_name']} ({cid}, parent {meta['parent_version_name']}, run {st['run_id']})"
    body = (f"version_sha256: {meta['version_sha256']}  parent_sha256: {parent_sha256}  "
            f"kernel_sha256: {st['kernel_sha256']}  score: {decisions.shown(score.value)}"
            f"{'*' if score.provisional else ''} ({passes} fresh pass{'' if passes == 1 else 'es'})")
    return title, body


def promote(archive: Archive, tree: Path, cid: str) -> str:
    """Promote `cid`; returns the line to print. Raises PromoteError on a failed precondition or git error."""
    st = archive.state()
    if archive.config()["run"]["kind"] == "setup":
        raise PromoteError("a setup run refuses promote (EA-9)")
    if st["stop"] is None:
        raise PromoteError("promote waits for the end of the rounds: state.stop is not set")
    if st["current"] is not None:
        raise PromoteError(f"promote waits for the end of the rounds: {st['current']} is still in progress")
    if not (archive.candidates_dir / cid / "meta.json").exists():
        raise PromoteError(f"{cid} is not a candidate of this run")
    meta = archive.get(cid)
    if cid == selection.BASE or meta["status"] != "flagged":
        raise PromoteError(f"{cid} is {meta['outcome'] or meta['status']}: only a flagged candidate is promoted")
    branch = _git(tree, "rev-parse", "--abbrev-ref", "HEAD")
    if branch.returncode != 0 or branch.stdout.strip() != BRANCH:
        raise PromoteError(f"the main checkout is on {branch.stdout.strip() or 'no branch'}, not {BRANCH}")
    rel = f"{VERSIONS_REL}/{meta['version_name']}"
    dest = tree / rel
    if dest.exists():
        last = _git(tree, "log", "-1", "--format=%H", "--", rel).stdout.strip()
        dirty = _git(tree, "status", "--porcelain", "--", rel).stdout
        if last and not dirty and hashes.hash_version(dest) == meta["version_sha256"]:
            archive.update(cid, promotion={"state": "done", "commit": last})
            return f"{cid} is already promoted in {last[:12]}"
        raise PromoteError(f"{rel} exists")
    manifest = read_json(archive.version_dir(cid) / "manifest.json")
    homes = (tree / VERSIONS_REL, tree / "decorum" / "versions")  # a prompt version, else a rules version
    parent_dir = next((d / meta["parent_version_name"] for d in homes if (d / meta["parent_version_name"]).is_dir()),
                      None)
    if parent_dir is None:
        raise PromoteError(f"the parent {meta['parent_version_name']} is not in {VERSIONS_REL}/ or decorum/versions/: "
                           "promote it first")
    if hashes.hash_version(parent_dir) != manifest["parent_sha256"]:
        raise PromoteError(f"hash version of {meta['parent_version_name']} is not the manifest's parent_sha256")
    title, body = message(archive, cid, manifest["parent_sha256"])
    tmp = dest.with_name(f".{dest.name}.promote")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(archive.version_dir(cid), tmp)
    if hashes.hash_version(tmp) != meta["version_sha256"]:  # 02 section 10: the hash of the copy
        shutil.rmtree(tmp, ignore_errors=True)
        raise PromoteError(f"hash version of the copy of {cid} is not its recorded version_sha256")
    tmp.replace(dest)
    paths = [rel, *filed_hook_requests(archive, tree)]  # EA-34, EA-44: the requests RECORD filed, nothing else
    done = _git(tree, "add", "--", *paths)
    if done.returncode == 0:
        done = _git(tree, "commit", "--only", "-m", title, "-m", body, "--", *paths)
    if done.returncode != 0:
        _git(tree, "reset", "-q", "--", *paths)
        shutil.rmtree(dest, ignore_errors=True)
        raise PromoteError(f"git failed, nothing promoted: {(done.stderr or done.stdout).strip()}")
    commit = _git(tree, "rev-parse", "HEAD").stdout.strip()
    archive.update(cid, promotion={"state": "done", "commit": commit})
    return f"{cid} promoted: {meta['version_name']} in {commit[:12]}"
