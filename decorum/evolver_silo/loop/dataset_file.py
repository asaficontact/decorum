"""Dataset files and task text: the Evolver's one reader of `contracts/layouts.md` sections 6 and 7.

The Silo-Bench arm keeps the dataset file format unchanged and adds the benchmark `silobench`: a task is one
generated Silo-Bench instance (`<task type>_s<generator seed>`, for example `I-02_s101`), its `task_meta` is
`{repo: "silo-bench/<task type>", language: "<paradigm>", patch_lines: <agents>}` (the three keys the format fixes;
`repo` groups the instances of a task type), and its folder under the task root holds `instruction.md` (what the
agents are asked, without any agent's data or the answer) and `instance.json` (the instance the team runs on).

`evaluate.sh` (`collect.py`), `make_splits.py`, `digest.py` and `leak.py` read dataset files through `load`, which
requires the new form (`schema_version: 1`, layouts.md 6.4), recomputes the content hash (6.2) and checks that
`task_meta` has exactly the ids of `tasks` (6.3). A task's instruction text comes only from `task_text` (section 7).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from loop import paths

TREE = Path(__file__).resolve().parents[3]
BENCHMARKS = ("silobench", "swebenchpro", "deepswe")  # this arm runs silobench; the others: test fixtures
INSTANCE = "instance.json"  # a Silo-Bench instance file, beside instruction.md in the task's folder
TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
REPO = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
LANGUAGE = re.compile(r"[a-z][a-z0-9+#-]*")
# Pier 0.3.1 `strip_canary`: leading canary lines, then the blank lines after them (layouts.md section 7).
_CANARY = re.compile(r"^(<!--.*canary.*-->|#.*canary.*)$", re.IGNORECASE)


class DatasetError(ValueError):
    """A dataset file or task that a reader must refuse (exit 2 for a command)."""


def content_hash(benchmark: str, tasks: list[str] | tuple[str, ...]) -> str:
    """layouts.md 6.2: the first 12 hex of SHA-256 over the benchmark and the task ids, in order."""
    return hashlib.sha256("\n".join([benchmark, *tasks]).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Dataset:
    path: Path
    slug: str
    name: str
    benchmark: str
    tasks: tuple[str, ...]
    hash: str
    task_meta: Mapping[str, Mapping]

    @property
    def ref(self) -> str:
        """The dataset ref `<slug>@<hash>` (layouts.md 6.2)."""
        return f"{self.slug}@{self.hash}"


def load(path: str | os.PathLike) -> Dataset:
    """Read and check a dataset file in the new form; raise DatasetError on anything a reader must refuse."""
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DatasetError(f"{p}: not a readable JSON dataset file ({e})") from None
    if not isinstance(data, dict):
        raise DatasetError(f"{p}: a dataset file holds a JSON object")
    if data.get("schema_version") != 1:
        raise DatasetError(f"{p}: not in the dataset format of layouts.md 6 (schema_version 1); "
                           "upgrade it with base_forum/scripts/datasets.py upgrade")
    if not SLUG.fullmatch(p.stem):
        raise DatasetError(f"{p}: the file's stem {p.stem!r} is not a dataset slug")
    benchmark, tasks, meta = data.get("benchmark"), data.get("tasks"), data.get("task_meta")
    if benchmark not in BENCHMARKS:
        raise DatasetError(f"{p}: benchmark must be one of {', '.join(BENCHMARKS)}")
    if (not isinstance(tasks, list) or not tasks or len(set(tasks)) != len(tasks)
            or not all(isinstance(t, str) and TASK_ID.fullmatch(t) for t in tasks)):
        raise DatasetError(f"{p}: tasks must be a non-empty list of unique task ids")
    if data.get("hash") != content_hash(benchmark, tasks):
        raise DatasetError(f"{p}: stored hash {data.get('hash')!r} is not the content hash of its tasks")
    if not isinstance(meta, dict) or set(meta) != set(tasks):
        raise DatasetError(f"{p}: task_meta must hold exactly one entry per task id")
    for t, m in meta.items():
        if not (isinstance(m, dict) and set(m) == {"repo", "language", "patch_lines"}
                and isinstance(m["repo"], str) and REPO.fullmatch(m["repo"])
                and isinstance(m["language"], str) and LANGUAGE.fullmatch(m["language"])
                and type(m["patch_lines"]) is int and m["patch_lines"] >= 0):
            raise DatasetError(f"{p}: task_meta of {t} is not {{repo: owner/name, language, patch_lines >= 0}} "
                               "(layouts.md 6.3)")
    return Dataset(path=p, slug=p.stem, name=str(data.get("name", "")), benchmark=benchmark, tasks=tuple(tasks),
                   hash=data["hash"], task_meta=meta)


def is_path(value: object) -> bool:
    """A `datasets.<split>` value that names a dataset file (it holds a `/` or ends in `.json`), not a split slug."""
    return isinstance(value, str) and ("/" in value or value.endswith(".json"))


def resolve(tree: str | os.PathLike, value: str) -> Path:
    """The dataset file a `datasets.<split>` value names: a slug is `<tree>/decorum/evolver_silo/splits/<slug>.json`; a
    path (explore runs, `is_path`) is taken as it is when absolute, else relative to the tree root."""
    if is_path(value):
        p = Path(value).expanduser()
        return p if p.is_absolute() else Path(tree) / p
    return paths.splits(tree) / f"{value}.json"


def task_root(benchmark: str, env: Mapping[str, str] = os.environ) -> Path:
    """The folder holding `<task id>/instruction.md` for a benchmark (layouts.md section 7). For `silobench` it is
    `SILO_TASKS_DIR`, else this arm's `tasks/`; each task folder also holds the instance file (`instance.json`),
    which `silo/make_datasets.py` puts there."""
    if benchmark == "silobench":
        return paths.tasks(TREE, env)
    if benchmark == "swebenchpro":
        return Path(env.get("SWEPRO_DIR") or TREE / "base_forum" / ".swebench-pro") / "v2" / "tasks"
    return Path(env.get("DEEPSWE_DIR") or TREE / "base_forum" / ".deep-swe") / "tasks"


def task_text(benchmark: str, task_id: str, env: Mapping[str, str] = os.environ) -> str:
    """The instruction text the manager receives: `instruction.md` with Pier's canary strip and nothing else."""
    f = task_root(benchmark, env) / task_id / "instruction.md"
    try:
        text = f.read_bytes().decode("utf-8")  # bytes, so no line ending is changed
    except (OSError, ValueError) as e:
        raise DatasetError(f"task {task_id}: no readable instruction text at {f} ({e})") from None
    lines = text.split("\n")
    i = 0
    while i < len(lines) and _CANARY.match(lines[i].strip()):
        i += 1
    if not i:
        return text
    while i < len(lines) and not lines[i].strip():
        i += 1
    return "\n".join(lines[i:])


# The lines `silo/make_datasets.py` writes into a silobench task's instruction.md around the benchmark's own text.
GENERATED_LINES = ("Paradigm: ", "## What each agent is told", "## Answer format")


def benchmark_text(benchmark: str, task_id: str, env: Mapping[str, str] = os.environ) -> str:
    """`task_text` without the lines this arm generated (`GENERATED_LINES`): what the leak scan compares a child's
    added lines with. A rule or a prompt change may say "each agent submits the same answer"; it may not repeat the
    benchmark's own sentences. For the other benchmarks it is `task_text` unchanged."""
    text = task_text(benchmark, task_id, env)
    if benchmark != "silobench":
        return text
    return "\n".join(line for line in text.split("\n") if not line.startswith(GENERATED_LINES))


def instance_file(task_id: str, env: Mapping[str, str] = os.environ) -> Path:
    """The Silo-Bench instance file of a task: `<task root>/<task id>/instance.json`."""
    f = task_root("silobench", env) / task_id / INSTANCE
    if not f.is_file():
        raise DatasetError(f"task {task_id}: no Silo-Bench instance file at {f} (build the task folders with "
                           "decorum/evolver_silo/silo/make_datasets.py, or set SILO_TASKS_DIR)")
    return f
