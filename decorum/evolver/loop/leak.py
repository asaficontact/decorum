"""The leak audit of stage 0 step G0.7 (`03` section 3; `02` sections 3 and 12; D8).

`load_corpus` loads, on the host, the task ids, repository names and task text of all three splits (EVOLVE,
VALIDATION, TEST), resolving each task id as `contracts/layouts.md` section 7 defines. `audit` scans the lines a
child adds. Held-out material never leaves this module: the corpus keeps no held-out task id (its entries map to
`None`), its `repr` shows counts only, and a held-out match gets the message "matches benchmark material" and
nothing else.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Mapping, Sequence

EVOLVE = "evolve"
HELD_OUT_MESSAGE = "matches benchmark material"
REPO_ROOT = Path(__file__).resolve().parents[3]
_TOKEN = re.compile(r"[a-z0-9_]+")
_CANARY = re.compile(r"^(<!--.*canary.*-->|#.*canary.*)$", re.IGNORECASE)
# layouts.md section 7: benchmark -> (variable, default folder under the checkout, task root under it)
_TASK_ROOTS = {"swebenchpro": ("SWEPRO_DIR", "base_forum/.swebench-pro", "v2/tasks"),
               "deepswe": ("DEEPSWE_DIR", "base_forum/.deep-swe", "tasks")}

Key = tuple[str, ...]


def tokens(text: str) -> list[str]:
    """G0.7: lowercase runs of [a-z0-9_]."""
    return _TOKEN.findall(text.lower())


@dataclass(frozen=True, repr=False)
class Corpus:
    """Token sequences to look for, each mapped to what a finding may name: the EVOLVE task id or repository,
    or `None` for material that occurs only in VALIDATION or TEST."""

    task_ids: Mapping[Key, str | None]
    repo_names: Mapping[Key, str | None]
    spans: Mapping[Key, str | None]
    span: int

    def __repr__(self) -> str:
        return (f"Corpus({len(self.task_ids)} task ids, {len(self.repo_names)} repository names, "
                f"{len(self.spans)} spans of {self.span} tokens)")


@dataclass(frozen=True)
class Hunk:
    """Consecutive lines a child adds to `file` (relative to the version folder), the first at `first_line`."""

    file: str
    first_line: int
    lines: Sequence[str]


@dataclass(frozen=True)
class Leak:
    code: str  # leak_task_id | leak_repo_name | leak_task_text
    file: str
    line: int
    message: str


# ------------------------------------------------------------------------------------------------- the corpus


def read_dataset(path: str | os.PathLike) -> dict:
    """A dataset file (layouts.md section 6), refused unless it is schema 1 with the right hash and metadata."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError(f"{path}: not a schema_version 1 dataset file")
    digest = hashlib.sha256("\n".join([data["benchmark"], *data["tasks"]]).encode()).hexdigest()[:12]
    if data["hash"] != digest:
        raise ValueError(f"{path}: stored hash {data['hash']} differs from the content hash {digest}")
    if set(data["task_meta"]) != set(data["tasks"]):
        raise ValueError(f"{path}: task_meta does not hold exactly the ids of tasks")
    return data


def task_text(benchmark: str, task_id: str, env: Mapping[str, str]) -> str:
    """The instruction text of a task (layouts.md section 7): `instruction.md`, leading canary lines and the
    blank lines after them removed."""
    variable, default, below = _TASK_ROOTS[benchmark]
    root = Path(env.get(variable) or REPO_ROOT / default) / below
    lines = (root / task_id / "instruction.md").read_text(encoding="utf-8").split("\n")
    i = 0
    while i < len(lines) and _CANARY.match(lines[i].strip()):
        i += 1
    if i:
        while i < len(lines) and not lines[i].strip():
            i += 1
    return "\n".join(lines[i:])


def load_corpus(datasets: Mapping[str, str | os.PathLike], *, span: int = 8, allow: Iterable[str] = (),
                env: Mapping[str, str] | None = None) -> Corpus:
    """Load the corpus of G0.7 from the dataset files of the splits (keys `evolve`, `validation`, `test`).

    `span` is `gates.leak_span_tokens`; `allow` is `gates.leak_allow_tokens` (a repository listed by name or
    by owner/name is not looked for); `env` holds the task-root variables (default: the process environment).
    EVOLVE is loaded first, so an entry shared with a held-out split names the EVOLVE task (the smallest id).
    """
    env = os.environ if env is None else env
    allowed = {tuple(tokens(a)) for a in allow}
    task_ids: dict[Key, str | None] = {}
    repo_names: dict[Key, str | None] = {}
    spans: dict[Key, str | None] = {}
    loaded = {split: read_dataset(datasets[split]) for split in sorted(datasets, key=lambda s: (s != EVOLVE, s))}
    for split, data in loaded.items():
        in_evolve = split == EVOLVE
        for task in sorted(data["tasks"]):
            task_ids.setdefault(tuple(tokens(task)), task if in_evolve else None)
            repo = data["task_meta"][task]["repo"]
            names = (tuple(tokens(repo)), tuple(tokens(repo.split("/", 1)[1])))
            if not allowed.intersection(names):
                for name in names:
                    repo_names.setdefault(name, repo if in_evolve else None)
            text = tokens(task_text(data["benchmark"], task, env))
            for i in range(len(text) - span + 1):
                spans.setdefault(tuple(text[i:i + span]), task if in_evolve else None)
    return Corpus(task_ids, repo_names, spans, span)


# -------------------------------------------------------------------------------------------------- the audit


def _occurrences(toks: Sequence[str], keys: Mapping[Key, str | None]) -> Iterator[str | None]:
    """The label of every key of `keys` that occurs in `toks` as a run of whole tokens."""
    by_first: dict[str, list[Key]] = {}
    for key in keys:
        if key:
            by_first.setdefault(key[0], []).append(key)
    for i, tok in enumerate(toks):
        for key in by_first.get(tok, ()):
            if tuple(toks[i:i + len(key)]) == key:
                yield keys[key]


def audit(hunks: Iterable[Hunk], corpus: Corpus) -> list[Leak]:
    """G0.7a to G0.7c over the added hunks; one finding per code, file, line and named item, in hunk order."""
    found: dict[tuple[str, str, int, str], None] = {}

    def report(code: str, file: str, line: int, what: str | None) -> None:
        message = f"{file}:{line}: {what if what is not None else HELD_OUT_MESSAGE}"
        found.setdefault((code, file, line, message), None)

    for hunk in hunks:
        flat: list[tuple[str, int]] = []
        for n, text in enumerate(hunk.lines, start=hunk.first_line):
            toks = tokens(text)
            for label in _occurrences(toks, corpus.task_ids):                                    # G0.7a
                report("leak_task_id", hunk.file, n, label and f"names task {label}")
            for label in _occurrences(toks, corpus.repo_names):                                  # G0.7b
                report("leak_repo_name", hunk.file, n, label and f"names repository {label}")
            flat.extend((t, n) for t in toks)
        for i in range(len(flat) - corpus.span + 1):                                             # G0.7c
            window = tuple(t for t, _ in flat[i:i + corpus.span])
            if window in corpus.spans:
                label = corpus.spans[window]
                report("leak_task_text", hunk.file, flat[i][1],
                       label and f"{corpus.span} consecutive tokens of the text of task {label}")
    return [Leak(code, file, line, message) for code, file, line, message in found]
