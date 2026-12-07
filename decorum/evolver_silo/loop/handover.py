"""`evolve.py handover --run <id>`: the hand-over bundle of the noise run for phase 1 (05 XP-12; 06 WE8.2; 07 Q-E8-6).

The baseline of the base version is written from the noise run (this arm has no `c-hand` author: it plans no
comparison rulebook). `results.json` carries no behaviour counts, so the bundle holds `c000`'s noise attempt folders,
each with its `summary.json` and `sessions/`, and the generated behaviour-activity table (the Silo surface's
counterpart of WE3.6's rule-activity table: `decisions.write_behaviour_activity`, from `behaviour.profile`).

The bundle is `runs/<id>/host/handover/` (the table is also `host/behaviour-activity.md`, the file the noise run
writes; `host/` is the host's free space, so the run folder keeps its layout). It is rebuilt whole on each call and
holds:

    README.md               what it is, how it was made
    behaviour-activity.md   the table, regenerated from the noise attempts
    task_classes.json       the classes and health checks of the noise run
    c000/tasks/index.md
    c000/tasks/<task>/task.md
    c000/tasks/<task>/attempt-N/   attempt.json trial.md summary.json sessions/   (noise attempts only)
    manifest.json           SHA-256 of every other file, the counts, and the bundle hash

Refused (exit 2, nothing left behind): a noise run that is not complete, a path named `verifier`, a task id of the
VALIDATION or TEST split anywhere in the bundle, or a table whose counts are not the sums of `behaviour.profile`
over the bundle's traced attempt folders. An attempt without `summary.json` (an infra error has none) is listed in the manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from collections import Counter
from pathlib import Path

from loop import behaviour, decisions, digest, paths
from loop.archive import Archive, read_json, utc_now, write_json_atomic, write_text_atomic

BUNDLE = Path("host") / "handover"
TABLE = "behaviour-activity.md"


class HandoverError(Exception):
    """A bundle that cannot or must not be handed over: exit 2, a refusal (EA-9; exit 1 is a crash)."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _held_out_ids(archive: Archive, tree: Path) -> set[str]:
    """The task ids of the run's VALIDATION and TEST splits. Without both split files the scan for held-out ids
    cannot be made, so the bundle is refused (exit 2) rather than handed over unscanned."""
    ids: set[str] = set()
    datasets = archive.config().get("datasets") or {}
    for key in ("validation", "test"):
        name = datasets.get(key)
        if not name:
            raise HandoverError(f"the run names no {key.upper()} dataset (datasets.{key}), so the bundle cannot be "
                                "scanned for its task ids; a hand-over is made from a main run")
        path = paths.splits(tree) / f"{name}.json"
        try:
            tasks = read_json(path)["tasks"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise HandoverError(f"{paths.SPLITS_REL}/{name}.json ({key.upper()}) is missing or unreadable, so the "
                                f"bundle cannot be scanned for its task ids ({type(e).__name__})") from e
        ids |= set(tasks)
    return ids - set(archive.state()["dataset"]["tasks"])


def _table_counts(text: str) -> dict[tuple[str, str], int]:
    """The `total` column of a behaviour-activity table, by (measure, scope)."""
    rows = [line.strip().strip("|").split("|") for line in text.splitlines() if line.startswith("|")]
    return {(r[0].strip(), r[1].strip()): int(r[-1].strip()) for r in rows[2:]}


def _profile_counts(folders: list[Path]) -> Counter:
    """`decisions.behaviour_rows` over the traced attempt folders (`summary.json` and `sessions/`)."""
    traced = [f for f in folders if (f / "summary.json").is_file() and (f / "sessions").is_dir()]
    return decisions.behaviour_rows([behaviour.profile(f) for f in traced])


def build(run_dir: Path, tree: Path) -> Path:
    """Write the bundle; returns its folder."""
    archive = Archive(run_dir)
    if not (run_dir / "task_classes.json").is_file():
        raise HandoverError("the noise run is not complete (no task_classes.json); run evolve.py noise first")
    c000 = archive.candidates_dir / "c000"
    attempts = [a for a in digest.read_attempts(c000) if a.data["stage"] == "noise"]
    if not attempts:
        raise HandoverError("c000 has no noise attempts")
    _held_out_ids(archive, tree)  # refuse before anything is written when the held-out scan cannot be made
    dest = run_dir / BUNDLE
    tmp = dest.with_name(".handover.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        tasks = tmp / "c000" / "tasks"
        tasks.mkdir(parents=True)
        if (c000 / "tasks" / "index.md").is_file():
            shutil.copy2(c000 / "tasks" / "index.md", tasks / "index.md")
        without_summary = []
        for a in attempts:
            src = Path(a.folder)
            task_dir = tasks / src.parent.name
            if not (task_dir / "task.md").exists() and (src.parent / "task.md").is_file():
                task_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src.parent / "task.md", task_dir / "task.md")
            shutil.copytree(src, task_dir / src.name)
            if not (src / "summary.json").is_file():
                without_summary.append(str((task_dir / src.name).relative_to(tmp)))
        shutil.copy2(run_dir / "task_classes.json", tmp / "task_classes.json")
        decisions.write_behaviour_activity(run_dir, "c000", tmp / TABLE, stage="noise")
        problems = _problems(tmp, archive, tree)
        if problems:
            raise HandoverError("; ".join(problems))
        files = {str(p.relative_to(tmp)): _sha256(p) for p in sorted(tmp.rglob("*")) if p.is_file()}
        bundle_sha = hashlib.sha256("".join(f"{k}\t{v}\n" for k, v in sorted(files.items())).encode()).hexdigest()
        write_text_atomic(tmp / "README.md", _readme(archive, len(attempts), without_summary))
        files["README.md"] = _sha256(tmp / "README.md")
        st = archive.state()
        write_json_atomic(tmp / "manifest.json", {
            "schema_version": 1, "run_id": st["run_id"], "created_at": utc_now(), "kernel_sha256": st["kernel_sha256"],
            "dataset": f"{st['dataset']['name']}@{st['dataset']['hash']}", "base": archive.get("c000")["version_name"],
            "base_sha256": archive.get("c000")["version_sha256"], "attempts": len(attempts),
            "tasks": len({a.data["task"] for a in attempts}), "without_summary": without_summary,
            "bundle_sha256": bundle_sha, "files": dict(sorted(files.items()))})
        shutil.rmtree(dest, ignore_errors=True)
        tmp.replace(dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    decisions.write_behaviour_activity(run_dir, "c000", decisions.behaviour_activity_path(run_dir), stage="noise")
    return dest


def _problems(bundle: Path, archive: Archive, tree: Path) -> list[str]:
    problems = [f"{p.relative_to(bundle)}: verifier output" for p in bundle.rglob("*") if "verifier" in p.name.lower()]
    held_out = _held_out_ids(archive, tree)
    if held_out:
        for p in bundle.rglob("*"):
            if p.is_file():
                text = p.read_text(encoding="utf-8", errors="replace")
                leaked = sorted(t for t in held_out if t in text or t in str(p.relative_to(bundle)))
                if leaked:
                    problems.append(f"{p.relative_to(bundle)} names a VALIDATION or TEST task ({leaked[0]})")
    table = _table_counts((bundle / TABLE).read_text(encoding="utf-8"))
    summed = _profile_counts(sorted(p for p in bundle.glob("c000/tasks/*/attempt-*") if p.is_dir()))
    if table != dict(summed):
        problems.append("the behaviour-activity table's totals are not the sums over the bundle's attempt folders")
    return problems


def _readme(archive: Archive, n: int, without_summary: list[str]) -> str:
    st, base = archive.state(), archive.get("c000")
    return "\n".join([
        f"# Noise-run hand-over of run {st['run_id']} (05 XP-12; 06 WE8.2)", "",
        f"The base version `{base['version_name']}` (hash version `{base['version_sha256']}`), its {n} noise attempts "
        f"on `{st['dataset']['name']}@{st['dataset']['hash']}`, at the kernel `{st['kernel_sha256']}`.", "",
        "- `c000/tasks/<task>/attempt-N/`: one attempt folder per noise trial (one team run), with `summary.json` "
        "(success, partial score, rounds, messages and blocks by pair and by rule), `trial.md`, `transcript.jsonl`, "
        "`rule_log.jsonl` and the session logs. No expected answer (a trial's `case/` is never copied).",
        "- `behaviour-activity.md`: the behaviour-activity table (team runs, rounds, messages, blocks by rule and "
        "by the wiring, replies, actions), the sums of `behaviour.profile` over those folders.",
        "- `task_classes.json`: the per-task pass patterns and classes, and the health checks of 05 XP-13.",
        "- `manifest.json`: the SHA-256 of every file.", "",
        "For the baseline of the base version (its pass rates and behaviour before any round); this arm has no "
        "`c-hand` author.",
        *([""] + [f"Attempts without `summary.json` (infra errors): {', '.join(without_summary)}."]
          if without_summary else []), ""])


def cmd_handover(args: argparse.Namespace) -> int:
    """`evolve.py handover --run <id>` (Q-E8-6)."""
    from loop import evolve

    try:
        archive = evolve._existing_archive(args.run)
        with evolve._run_lock(archive.run_dir):
            dest = build(archive.run_dir, evolve._tree(archive.run_dir))
    except HandoverError as e:  # a precondition (EA-9: exit 2, like every other command's)
        print(f"evolve.py handover: {e}", file=sys.stderr)
        return e.code
    except evolve.Exit as e:
        print(f"evolve.py handover: {e.message}", file=sys.stderr)
        return e.code
    manifest = read_json(dest / "manifest.json")
    print(f"hand-over bundle: {dest} ({manifest['attempts']} noise attempts of {manifest['tasks']} tasks; "
          f"bundle {manifest['bundle_sha256'][:12]})")
    return 0
