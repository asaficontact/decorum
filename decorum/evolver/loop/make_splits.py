#!/usr/bin/env python3
"""Build the three frozen splits (docs/PRDs/phase-2-evolver/05-evaluation-protocol.md section 2, XP-1 to XP-7).

    python3 decorum/evolver/loop/make_splits.py --seed <string> --dataset-revision <text> --env-faults <file>
        [--benchmark <dataset file>] [--smoke <dataset file>] [--dev-tasks <dataset file>]... [--out-dir <folder>]

Inputs are dataset files only (layouts.md 6, new form) and one task list; no result file is read. The candidates
and their metadata come from the whole-benchmark file (layouts.md 7); `--smoke` names the `ansible-smoke` dataset,
`--dev-tasks` (repeatable) the tasks run during development before the freeze (default: the October hard set,
`base_forum/tasks/datasets/swe-pro-hard-mix-20-14vh-4h-2m.json`), `--env-faults` a text
file of task ids (one per line, `#` lines ignored) whose image does not build or whose reference patch fails the
verifier. Every draw orders candidates by SHA-256 of `<seed>:<candidate>` (no random generator):

1. XP-3: drop the smoke tasks and the env faults from every split; the smoke repository and the dev tasks from
   VALIDATION and TEST. Then (a clarification of XP-4) drop from every split each repository whose eligible tasks
   cannot fill, by step 3, the smallest quota any split could give it (n // (R - 4) for a split of n tasks and R
   repositories, the other two splits holding two each), repeating until none drops; it is its own row of
   `exclusions`, reason "too few runnable tasks for an XP-4 quota".
2. XP-2, XP-4 step 1: every repository with an eligible task goes whole to one split. Among the assignments in
   which each split has at least two languages, no repository supplies more than half of it and every repository
   can fill its quota (step 2 and 3 below), the one first in SHA-256 order of its canonical text
   `evolve=<repos>;validation=<repos>;test=<repos>` (repositories in name order, comma-separated) is taken.
3. XP-4 step 2: a split of n tasks over k repositories gives each n // k, the first n % k in name order one more.
4. XP-4 step 3: a repository's eligible tasks, sorted by (patch_lines, id), are cut at the median (the lower half
   is the first len // 2); quota // 2 tasks are drawn from the lower half and the rest from the upper half, each
   in SHA-256 order of the task id.

Writes `<out-dir>/evolve-20.json`, `validation-20.json`, `test-30.json` (dataset files of layouts.md 6, tasks in id
order, in the form `datasets.py save --tasks` writes them, never over an existing file) and
`<out-dir>/splits.lock.json` (02 section 5.13), all four or none. Exit 0 on success, 2 on any refusal. Standard
library only.
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import hashlib
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from loop import dataset_file
from loop.dataset_file import Dataset, DatasetError

TREE = dataset_file.TREE
DATASETS = TREE / "base_forum" / "tasks" / "datasets"
SPLITS = (("evolve", "evolve-20", 20), ("validation", "validation-20", 20), ("test", "test-30", 30))
HELD_OUT = ("validation", "test")
LOCK = "splits.lock.json"


def sha_order(seed: str, items) -> list[str]:
    """Items in ascending order of SHA-256 over the UTF-8 bytes of `<seed>:<item>` (XP-4)."""
    return sorted(items, key=lambda x: hashlib.sha256(f"{seed}:{x}".encode()).hexdigest())


def quotas(size: int, repos: list[str]) -> dict[str, int]:
    """XP-4 step 2: equal quotas, the remainder to the repositories first in name order."""
    names = sorted(repos)
    base, extra = divmod(size, len(names))
    return {r: base + (i < extra) for i, r in enumerate(names)}


def draw(seed: str, by_size: list[str], quota: int) -> list[str] | None:
    """XP-4 step 3: half the quota from each side of the median, in SHA-256 order; None if a side is too small."""
    lower, upper = by_size[: len(by_size) // 2], by_size[len(by_size) // 2:]
    n_lower = quota // 2
    if n_lower > len(lower) or quota - n_lower > len(upper):
        return None
    return sha_order(seed, lower)[:n_lower] + sha_order(seed, upper)[:quota - n_lower]


def too_few(seed: str, eligible: dict[str, dict[str, list[str]]], repos: list[str]) -> list[str]:
    """The repositories that can fill no split's smallest possible quota (clarification of XP-4), in name order.

    With R repositories and every other split holding at least two (XP-4 step 1: two languages), a split of n
    tasks holds at most R - 2 * (splits - 1) repositories, so no repository's quota there is below n // that. A
    repository whose eligible tasks cannot give that smallest quota by step 3 in any split is in no assignment;
    it is excluded from every split, and the bound is computed again for the repositories left until none drops.
    """
    short: set[str] = set()
    while True:
        live = [r for r in repos if r not in short]
        most = len(live) - 2 * (len(SPLITS) - 1)
        if most < 2:  # no assignment at all; build() refuses
            return sorted(short)
        new = {r for r in live if not any(eligible[s].get(r) and draw(seed, eligible[s][r], size // most) is not None
                                          for s, _, size in SPLITS)}
        if not new:
            return sorted(short)
        short |= new


@dataclass
class Plan:
    splits: dict[str, list[str]]  # split -> task ids, in id order
    repositories: dict[str, dict]  # repo -> {split, language, tasks}
    exclusions: list[dict]


def read_task_list(path: Path) -> set[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        raise DatasetError(f"{path}: {e}") from None
    return {s.strip() for s in lines if s.strip() and not s.strip().startswith("#")}


def build(seed: str, bench: Dataset, smoke: Dataset, dev: list[Dataset], env_faults: set[str]) -> Plan:
    """The three splits of XP-1 to XP-4 (no I/O)."""
    unknown = sorted(env_faults - set(bench.tasks))
    if unknown:
        raise DatasetError(f"--env-faults: not in {bench.ref}: {', '.join(unknown[:5])}")
    repo_of = {t: bench.task_meta[t]["repo"] for t in bench.tasks}
    smoke_repos = sorted({smoke.task_meta[t]["repo"] for t in smoke.tasks})
    everywhere = set(smoke.tasks) | env_faults
    dev_tasks = {t for d in dev for t in d.tasks}
    held_out = dev_tasks | {t for t in bench.tasks if repo_of[t] in smoke_repos}
    all_splits = [s for s, _, _ in SPLITS]
    exclusions = [
        {"what": f"the repository of the {smoke.slug} dataset: {', '.join(smoke_repos)}", "from": list(HELD_OUT),
         "reason": "used for real smoke runs during development",
         "count": sum(repo_of[t] in smoke_repos for t in bench.tasks)},
        {"what": f"the tasks of the {smoke.slug} dataset ({smoke.ref})", "from": all_splits,
         "reason": "run many times while building", "count": len(set(smoke.tasks) & set(bench.tasks))},
        {"what": f"the tasks run during development before the freeze ({', '.join(d.ref for d in dev)})",
         "from": list(HELD_OUT), "reason": "the kernel, playbook and prompts were written with those traces in view",
         "count": len(dev_tasks & set(bench.tasks))},
        {"what": "the tasks whose image does not build or whose reference patch fails the verifier",
         "from": all_splits, "reason": "an environment fault is not a task", "count": len(env_faults)},
    ]

    eligible: dict[str, dict[str, list[str]]] = {s: {} for s in all_splits}
    for t in sorted(bench.tasks, key=lambda t: (bench.task_meta[t]["patch_lines"], t)):
        for split in all_splits:
            if t not in everywhere and (split == "evolve" or t not in held_out):
                eligible[split].setdefault(repo_of[t], []).append(t)
    repos = sorted({r for by_repo in eligible.values() for r in by_repo})
    short = too_few(seed, eligible, repos)
    dropped = {t for r in short for by_repo in eligible.values() for t in by_repo.get(r, [])}
    exclusions.append(
        {"what": "the repositories whose eligible tasks cannot fill the smallest XP-4 quota of any split: "
                 + (", ".join(f"{r} ({sum(repo_of[t] == r for t in bench.tasks)} tasks, "
                              f"{sum(repo_of[t] == r for t in dropped)} eligible)" for r in short) or "none"),
         "from": all_splits, "reason": "too few runnable tasks for an XP-4 quota", "count": len(dropped)})
    for by_repo in eligible.values():
        for r in short:
            by_repo.pop(r, None)
    repos = [r for r in repos if r not in short]
    language = {}
    for r in repos:
        langs = {bench.task_meta[t]["language"] for t in bench.tasks if repo_of[t] == r}
        if len(langs) != 1:
            raise DatasetError(f"repository {r} has tasks in {len(langs)} languages; a split's languages need one each")
        language[r] = langs.pop()

    def drawn(assignment: dict[str, list[str]]) -> dict[str, list[str]] | None:
        """The draw of an assignment, or None when it breaks XP-4 step 1 or a quota cannot be filled."""
        out = {}
        for split, _, size in SPLITS:
            members = assignment[split]
            if len({language[r] for r in members}) < 2:
                return None
            picks = []
            for r, q in quotas(size, members).items():
                got = draw(seed, eligible[split].get(r, []), q) if 2 * q <= size else None
                if got is None:
                    return None
                picks += got
            out[split] = sorted(picks)
        return out

    best: tuple[str, dict[str, list[str]], dict[str, list[str]]] | None = None
    for choice in itertools.product(*[[s for s in all_splits if eligible[s].get(r)] for r in repos]):
        assignment = {s: [r for r, c in zip(repos, choice) if c == s] for s in all_splits}
        text = ";".join(f"{s}={','.join(assignment[s])}" for s in all_splits)
        key = hashlib.sha256(f"{seed}:{text}".encode()).hexdigest()
        if best is not None and key >= best[0]:
            continue
        splits = drawn(assignment)
        if splits is not None:
            best = (key, assignment, splits)
    if best is None:
        raise DatasetError("no repository assignment satisfies XP-2 to XP-4 with these inputs")
    _, assignment, splits = best
    repositories = {r: {"split": s, "language": language[r], "tasks": sum(repo_of[t] == r for t in splits[s])}
                    for s in all_splits for r in assignment[s]}
    return Plan(splits=splits, repositories=dict(sorted(repositories.items())), exclusions=exclusions)


def publish(out_dir: Path, files: dict[str, dict]) -> None:
    """Write every file or none (as datasets.py save writes one: JSON, 2-space indent, never over an existing file).

    All files are written into a hidden staging folder inside `out_dir`, then each is hard-linked into place; a
    failure removes the files already placed, so a failed run can simply be run again.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=out_dir, prefix=".make_splits-"))
    placed: list[Path] = []
    try:
        for name, data in files.items():
            (staging / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for name in files:
            os.link(staging / name, out_dir / name)
            placed.append(out_dir / name)
    except BaseException as e:
        for f in placed:
            f.unlink()
        if isinstance(e, OSError):
            raise DatasetError(f"cannot write the splits into {out_dir}: {e}") from None
        raise
    finally:
        shutil.rmtree(staging)


def dataset_record(name: str, bench: Dataset, tasks: list[str], split: str) -> dict:
    """A dataset file of layouts.md 6.1, its metadata taken from the whole-benchmark file (layouts.md 7)."""
    return {"schema_version": 1, "name": name, "benchmark": bench.benchmark,
            "description": f"The {split.upper()} split of {bench.ref} (phase 2 05 section 2); built by "
                           "decorum/evolver/loop/make_splits.py, whose seed and assignment are in splits.lock.json.",
            "how": "",  # what `datasets.py save --tasks` writes, so the file is the one save would write
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "tasks": tasks,
            "hash": dataset_file.content_hash(bench.benchmark, tasks),
            "task_meta": {t: dict(bench.task_meta[t]) for t in tasks}}


def script_commit() -> str:
    r = subprocess.run(["git", "-C", str(TREE), "rev-parse", "HEAD"], capture_output=True, text=True,
                       env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    if r.returncode != 0:
        raise DatasetError(f"cannot read the script's commit: {r.stderr.strip()}")
    return r.stdout.strip()


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", required=True, help="the fixed seed string (recorded in splits.lock.json)")
    p.add_argument("--dataset-revision", required=True, help="the SWE-bench Pro revision the benchmark file lists")
    p.add_argument("--env-faults", required=True, type=Path, help="task ids whose environment is broken (XP-3)")
    p.add_argument("--benchmark", type=Path, default=DATASETS / "swebench-pro-v2-all.json")
    p.add_argument("--smoke", type=Path, default=DATASETS / "ansible-smoke.json")
    p.add_argument("--dev-tasks", type=Path, action="append",
                   help="repeatable; default: the October hard set, swe-pro-hard-mix-20-14vh-4h-2m.json")
    p.add_argument("--out-dir", type=Path, default=TREE / "decorum" / "evolver" / "splits")
    a = p.parse_args(argv)
    try:
        if not a.seed.strip():
            raise DatasetError("--seed must not be empty")
        targets = [a.out_dir / f"{slug}.json" for _, slug, _ in SPLITS] + [a.out_dir / LOCK]
        taken = [str(t) for t in targets if t.exists()]
        if taken:
            raise DatasetError(f"already written: {', '.join(taken)}; the splits are built once")
        bench, smoke = dataset_file.load(a.benchmark), dataset_file.load(a.smoke)
        dev = [dataset_file.load(f) for f in a.dev_tasks or [DATASETS / "swe-pro-hard-mix-20-14vh-4h-2m.json"]]
        plan = build(a.seed, bench, smoke, dev, read_task_list(a.env_faults))
        for tasks in plan.splits.values():
            for t in tasks:
                dataset_file.task_text(bench.benchmark, t)  # XP-5: every task resolves to its text
        records = {slug: dataset_record(slug, bench, plan.splits[split], split) for split, slug, _ in SPLITS}
        lock = {"dataset_revision": a.dataset_revision, "seed_string": a.seed, "script_commit": script_commit(),
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "repositories": plan.repositories,
                "splits": {split: {"name": slug, "hash": records[slug]["hash"], "tasks": len(records[slug]["tasks"])}
                           for split, slug, _ in SPLITS},
                "exclusions": plan.exclusions}
        publish(a.out_dir, {**{f"{slug}.json": r for slug, r in records.items()}, LOCK: lock})
        for slug, r in records.items():
            print(f"saved {a.out_dir / (slug + '.json')}: {slug}@{r['hash']}, {len(r['tasks'])} tasks")
        print(f"saved {a.out_dir / LOCK}")
    except DatasetError as e:
        print(f"make_splits: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
