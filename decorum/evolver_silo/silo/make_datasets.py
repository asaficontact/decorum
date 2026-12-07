#!/usr/bin/env python3
"""make_datasets.py: Silo-Bench instances as Decorum dataset files and task folders.

From the instance sets of a Silo-Bench search (`sets.json`, written by `python -m src.evolve_sets` in the
Silo-Bench checkout):

    decorum/evolver_silo/silo/make_datasets.py --sets /work/instances/evolve [--path-map /work=/home/me/decorum-silo]

writes, for the four sets, `splits/evolve-<n>.json` (training), `validation-<n>.json`, `test-<n>.json`
(final_check) and `heldout-<n>.json` (held_out; held-out task types, for the reported result only), and one folder
per instance under `tasks/`: `instruction.md` (what the agents are asked: no agent's data, no answer) and
`instance.json` (the instance file itself). `--only evolve,validation` writes fewer; `--limit N` keeps the first N
instances of each task type.

`--lock` (with `--sets`, not with `--only`) also writes `splits/splits.lock.json`, once: the frozen Silo-Bench split
it was made from (`split_sha256` of `sets.json`, the SHA-256 of the bytes of `sets.json`, the training and held-out
task types, the generator seeds of each set, `--limit`), this script's commit, and each dataset file's name, hash
and size. The order gate's signatures hash the lock; `evolve.py preflight` checks the dataset files against it.
An existing lock is never replaced.

From plain instance files (the benchmark's own `benchmarks/<type>_n5.json`, for a smoke test or a fixture):

    decorum/evolver_silo/silo/make_datasets.py --instances ../benchmarks/I-01_n5.json ../benchmarks/I-02_n5.json \
        --name smoke-2

A task id is `<task type>_s<generator seed>` (`_s0` for a plain instance file). `task_meta` keeps the format's three
keys: `repo` is `silo-bench/<task type>`, `language` the paradigm, `patch_lines` the number of agents.
An existing dataset file or task folder with other content is refused (`--force` replaces it). Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

OWN = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(OWN))

from loop import dataset_file, paths  # noqa: E402

SETS = {"evolve": "training", "validation": "validation", "test": "final_check", "heldout": "held_out"}
LOCKED = ("evolve", "validation", "test")  # the sets a lock must hold (heldout too when its set is not empty)
HEX64 = re.compile(r"[0-9a-f]{64}")
PARADIGM = re.compile(r"paradigm\s+([ivx]+)", re.IGNORECASE)


def instruction(task: dict) -> str:
    """What the agents of an instance are asked, without any agent's data and without the answer (the same text as
    `python -m src.decorum_bridge task-text`). The benchmark's metadata that no agent sees (its notes on the best
    topology and message count) is left out. The lines this function adds itself start with one of
    `dataset_file.GENERATED_LINES`, so the leak scan can tell them from the benchmark's text."""
    expected = task.get("expected_output") or {}
    lines = [f"# {task.get('case_id', '?')}: {task.get('case_name', '')}".rstrip(),
             "", f"Paradigm: {task.get('paradigm', '?')}. Agents: {len(task.get('agent_configs') or [])}. "
                 f"Each agent submits {'its own part of the result' if expected.get('is_segmented') else 'the same answer'}.",
             "", "## What each agent is told (its own data stands where {input_shard} is)", "",
             str(task.get("task_description", "")).strip(), ""]
    if expected.get("format_description"):
        lines += ["## Answer format", "", str(expected["format_description"]).strip(), ""]
    return "\n".join(lines)


def task_meta(task: dict) -> dict:
    found = PARADIGM.search(str(task.get("paradigm", "")))
    return {"repo": f"silo-bench/{task['case_id']}", "language": f"paradigm-{found.group(1).lower()}" if found else "paradigm",
            "patch_lines": len(task.get("agent_configs") or [])}


def remap(path: str, maps: list[tuple[str, str]]) -> Path:
    for old, new in maps:
        if path == old or path.startswith(old.rstrip("/") + "/"):
            return Path(new + path[len(old.rstrip("/")):])
    return Path(path)


def write_task(tasks_dir: Path, task_id: str, source: Path, force: bool) -> dict:
    try:
        raw = source.read_bytes()
        task = json.loads(raw)
    except (OSError, ValueError) as e:
        raise SystemExit(f"{task_id}: the instance file {source} cannot be read: {e}") from None
    folder = tasks_dir / task_id
    target = folder / dataset_file.INSTANCE
    if target.is_file() and target.read_bytes() != raw and not force:
        raise SystemExit(f"{target} exists with another instance (use --force to replace it)")
    folder.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    (folder / "instruction.md").write_text(instruction(task), encoding="utf-8")
    return task_meta(task)


def write_dataset(out: Path, slug: str, name: str, tasks: list[str], meta: dict, how: str, force: bool) -> Path:
    data = {"schema_version": 1, "name": name, "benchmark": "silobench", "description": how, "how": how,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tasks": tasks,
            "hash": dataset_file.content_hash("silobench", tasks), "task_meta": {t: meta[t] for t in tasks}}
    path = out / f"{slug}.json"
    if path.is_file() and not force:
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("tasks") != tasks:
            raise SystemExit(f"{path} exists with other tasks (use --force to replace it)")
    out.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    dataset_file.load(path)  # the file must read back as a dataset
    return path


def script_commit() -> str:
    """The commit of the tree this script runs from (recorded in the lock)."""
    done = subprocess.run(["git", "-C", str(paths.TREE), "rev-parse", "HEAD"], capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"--lock: cannot read this script's commit: {done.stderr.strip()}")
    return done.stdout.strip()


def lock_record(sets: dict, raw: bytes, sets_file: Path, limit: int | None, written: dict[str, dict]) -> dict:
    """The content of `splits.lock.json`: the Silo-Bench split and the dataset files made from it."""
    return {"split_sha256": sets["split_sha256"], "sets_sha256": hashlib.sha256(raw).hexdigest(),
            "sets_file": str(sets_file), "n_agents": sets.get("n_agents"),
            "train_task_types": sets.get("train_task_types"), "held_out_task_types": sets.get("held_out_task_types"),
            "seeds": sets.get("seeds"), "limit": limit, "script_commit": script_commit(),
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "splits": written}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Silo-Bench instances as Decorum dataset files and task folders")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sets", help="sets.json of a Silo-Bench search, or the folder that holds it")
    source.add_argument("--instances", nargs="+", metavar="FILE", help="plain instance files; needs --name")
    parser.add_argument("--name", help="with --instances: the dataset slug, e.g. smoke-2")
    parser.add_argument("--only", help="with --sets: comma-separated of evolve, validation, test, heldout")
    parser.add_argument("--limit", type=int, help="with --sets: at most this many instances of each task type per set")
    parser.add_argument("--path-map", action="append", default=[], metavar="OLD=NEW",
                        help="with --sets: read instance files under OLD at NEW (a container path seen from the host)")
    parser.add_argument("--out", default=str(paths.splits()), help="where the dataset files go (default splits/)")
    parser.add_argument("--tasks-dir", default=str(paths.tasks()), help="where the task folders go (default tasks/)")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--lock", action="store_true",
                        help="with --sets: also write splits.lock.json (once; never replaced), see above")
    args = parser.parse_args(argv)
    out, tasks_dir = Path(args.out), Path(args.tasks_dir)
    maps = [tuple(m.split("=", 1)) for m in args.path_map]
    if any(len(m) != 2 for m in maps):
        parser.error("--path-map takes OLD=NEW")

    lock_path = out / paths.SPLITS_LOCK_REL.name
    if args.lock:
        if not args.sets or args.only:
            parser.error("--lock goes with --sets and without --only: a lock covers the frozen sets")
        if lock_path.exists():
            raise SystemExit(f"{lock_path} is already written; the splits are locked once")

    if args.instances:
        if not args.name or not dataset_file.SLUG.fullmatch(args.name):
            parser.error("--instances needs --name <slug> ([a-z0-9][a-z0-9-]*)")
        ids, meta = [], {}
        for file in args.instances:
            task = json.loads(Path(file).read_text(encoding="utf-8"))
            task_id = f"{task['case_id']}_s0"
            if task_id in meta:
                raise SystemExit(f"two instance files of task type {task['case_id']}: a plain instance is <type>_s0")
            meta[task_id] = write_task(tasks_dir, task_id, Path(file), args.force)
            ids.append(task_id)
        path = write_dataset(out, args.name, args.name, ids, meta,
                             f"{len(ids)} plain Silo-Bench instance file(s), made by silo/make_datasets.py", args.force)
        print(f"{path}: {len(ids)} task(s); task folders in {tasks_dir}")
        return 0

    sets_path = Path(args.sets)
    sets_file = sets_path / "sets.json" if sets_path.is_dir() else sets_path
    raw = sets_file.read_bytes()
    sets = json.loads(raw)
    if args.lock and not HEX64.fullmatch(str(sets.get("split_sha256"))):
        raise SystemExit(f"--lock: {sets_file} has no split_sha256 (64 hex): not the sets of a frozen Silo-Bench split")
    wanted = args.only.split(",") if args.only else list(SETS)
    unknown = [w for w in wanted if w not in SETS]
    if unknown:
        parser.error(f"--only: unknown set(s) {', '.join(unknown)}; choose from {', '.join(SETS)}")
    written: dict[str, dict] = {}
    for split in wanted:
        instances = sets.get(SETS[split]) or []
        if args.limit:
            seen: dict[str, int] = {}
            kept = []
            for inst in instances:
                seen[inst["task_type"]] = seen.get(inst["task_type"], 0) + 1
                if seen[inst["task_type"]] <= args.limit:
                    kept.append(inst)
            instances = kept
        if not instances:
            if args.lock and split in LOCKED:
                raise SystemExit(f"--lock: the set {SETS[split]} is empty; a lock needs {', '.join(LOCKED)}")
            print(f"{split}: the set {SETS[split]} is empty; skipped")
            continue
        ids, meta = [], {}
        for inst in instances:
            meta[inst["id"]] = write_task(tasks_dir, inst["id"], remap(inst["task_file"], maps), args.force)
            ids.append(inst["id"])
        types = sorted({i["task_type"] for i in instances})
        how = (f"the Silo-Bench set {SETS[split]} of {sets_path} (split {str(sets.get('split_sha256'))[:12]}): "
               f"{len(ids)} instances of task types {', '.join(types)}; made by silo/make_datasets.py")
        path = write_dataset(out, f"{split}-{len(ids)}", f"{split}-{len(ids)}", ids, meta, how, args.force)
        written[split] = {"name": path.stem, "hash": dataset_file.load(path).hash, "tasks": len(ids), "set": SETS[split]}
        print(f"{path}: {len(ids)} task(s) of {len(types)} task type(s)")
    print(f"task folders: {tasks_dir}")
    if args.lock:
        lock_path.write_text(json.dumps(lock_record(sets, raw, sets_file, args.limit, written), indent=2) + "\n",
                             encoding="utf-8")
        print(f"{lock_path}: split {sets['split_sha256'][:12]}, sha256 "
              f"{hashlib.sha256(lock_path.read_bytes()).hexdigest()} (goes in both signatures)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
