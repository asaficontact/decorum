"""The leak audit of stage 0 step G0.7 (`03` section 3; `02` sections 3 and 12; D8).

`load_corpus` loads, on the host, the task ids, repository names and task text of all three splits (EVOLVE,
VALIDATION, TEST), resolving each task id as `contracts/layouts.md` section 7 defines. `with_grading` adds the
grading output the proposer saw in the evidence (`tests.md`: failing test names and failure excerpts of the EVOLVE
tasks), so the prompt cannot carry it either. `audit` scans the lines a child adds. Held-out material never leaves
this module and is not kept readable in it: the corpus holds the VALIDATION and TEST ids, repository names and
text spans only as SHA-256 digests, its `repr` shows counts only, and a held-out match gets the message "matches
benchmark material" and nothing else.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
from dataclasses import dataclass
from typing import Iterable, Iterator, Mapping, Sequence

from loop import dataset_file

EVOLVE = "evolve"
HELD_OUT_MESSAGE = "matches benchmark material"
_TOKEN = re.compile(r"[a-z0-9_]+")

Key = tuple[str, ...]


def tokens(text: str) -> list[str]:
    """G0.7: lowercase runs of [a-z0-9_]."""
    return _TOKEN.findall(text.lower())


def _digest(key: Key) -> str:
    return hashlib.sha256(" ".join(key).encode()).hexdigest()


@dataclass(frozen=True, repr=False)
class Matcher:
    """Token sequences to look for: EVOLVE ones readable, mapped to what a finding may name (the task id or the
    repository); held-out ones only as digests."""

    evolve: Mapping[Key, str]
    held_out: frozenset[str]
    lengths: frozenset[int]

    @classmethod
    def build(cls, evolve: Mapping[Key, str], held_out: Iterable[Key]) -> "Matcher":
        hidden = {k for k in held_out if k not in evolve}
        return cls(dict(evolve), frozenset(map(_digest, hidden)), frozenset(len(k) for k in [*evolve, *hidden] if k))

    def __len__(self) -> int:
        return len(self.evolve) + len(self.held_out)

    def matches(self, toks: Sequence[str]) -> Iterator[tuple[int, str | None]]:
        """(start, label) of every sequence found in `toks` as a run of whole tokens; the label is None for a
        held-out one."""
        for i in range(len(toks)):
            for n in self.lengths:
                key = tuple(toks[i:i + n])
                if len(key) < n:
                    continue
                if key in self.evolve:
                    yield i, self.evolve[key]
                elif _digest(key) in self.held_out:
                    yield i, None


EMPTY = Matcher({}, frozenset(), frozenset())


@dataclass(frozen=True, repr=False)
class Corpus:
    task_ids: Matcher
    repo_names: Matcher
    spans: Matcher
    span: int
    grading: Matcher = EMPTY  # failing test names and failure-excerpt spans of the evidence; labels are messages

    def __repr__(self) -> str:
        return (f"Corpus({len(self.task_ids)} task ids, {len(self.repo_names)} repository names, "
                f"{len(self.spans)} spans of {self.span} tokens, {len(self.grading)} test-output entries)")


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
    """A dataset file (layouts.md section 6) through `dataset_file.load`, the Evolver's one dataset reader, which
    refuses it unless it is schema 1 with the right hash and metadata."""
    data = dataset_file.load(path)
    return {"benchmark": data.benchmark, "tasks": list(data.tasks), "task_meta": data.task_meta}


def task_text(benchmark: str, task_id: str, env: Mapping[str, str]) -> str:
    """The instruction text of a task (layouts.md section 7) as the leak scan reads it: `dataset_file.task_text`
    without the lines this arm generated around a Silo-Bench task's own text (`dataset_file.benchmark_text`)."""
    return dataset_file.benchmark_text(benchmark, task_id, env)


def load_corpus(datasets: Mapping[str, str | os.PathLike], *, span: int = 8, allow: Iterable[str] = (),
                env: Mapping[str, str] | None = None) -> Corpus:
    """Load the corpus of G0.7 from the dataset files of the splits (keys `evolve`, `validation`, `test`).

    `span` is `gates.leak_span_tokens`; `allow` is `gates.leak_allow_tokens`: a repository name, bare or
    `owner/name`, whose tokens are exactly those of a listed entry is not looked for. `env` holds the task-root
    variables (default: the process environment). An entry shared by EVOLVE and a held-out split names the
    EVOLVE task (the smallest id) or repository.
    """
    env = os.environ if env is None else env
    allowed = {tuple(tokens(a)) for a in allow}
    loaded = {split: read_dataset(path) for split, path in datasets.items()}
    evolve: dict[str, dict[Key, str]] = {"ids": {}, "repos": {}, "spans": {}}
    held_out: dict[str, set[Key]] = {"ids": set(), "repos": set(), "spans": set()}
    for split, data in loaded.items():
        for task in sorted(data["tasks"]):
            repo = data["task_meta"][task]["repo"]
            text = tokens(task_text(data["benchmark"], task, env))
            found = {"ids": {tuple(tokens(task)): task},
                     "repos": {k: repo for k in (tuple(tokens(repo)), tuple(tokens(repo.split("/", 1)[1])))
                               if k not in allowed},
                     "spans": {tuple(text[i:i + span]): task for i in range(len(text) - span + 1)}}
            for kind, keys in found.items():
                for key, label in keys.items():
                    if split == EVOLVE:
                        evolve[kind].setdefault(key, label)
                    else:
                        held_out[kind].add(key)
    ids, repos, spans = (Matcher.build(evolve[k], held_out[k]) for k in ("ids", "repos", "spans"))
    return Corpus(ids, repos, spans, span)


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _distinctive(name: str) -> bool:
    """Whether a test name (or a part of one) is specific enough to look for: four tokens or more, or one identifier
    of eight characters or more with an underscore or an inner capital (`test_bad_mime`, `TestLoad`). `should work`
    or `Close` alone would reject ordinary words."""
    if len(tokens(name)) >= 4:
        return True
    return bool(_IDENTIFIER.fullmatch(name)) and len(name) >= 8 and ("_" in name.strip("_") or
                                                                     re.search(r"[a-z][A-Z]", name) is not None)


def failing_test_keys(name: str) -> list[Key]:
    """The token sequences looked for for one failing test: the whole name and each of its parts (split at `::`,
    ` | `, `/`, ` › `, parameters dropped) that is distinctive."""
    parts = {name.strip(), *(p.strip() for p in re.split(r"::| \| | › | > |/", name))}
    parts |= {re.sub(r"\[.*\]$", "", p).strip() for p in set(parts)}
    return sorted({tuple(tokens(p)) for p in parts if p and _distinctive(p) and tokens(p)})


def with_grading(corpus: Corpus, material: Mapping[str, tuple[Iterable[str], Iterable[str]]]) -> Corpus:
    """`corpus` with the grading output of the evidence: per EVOLVE task, `(failing test names, failure excerpt
    lines)` as `grading.leak_material` reads them from `tests.md`. Each distinctive test name is looked for as a run
    of whole tokens, and every `corpus.span` consecutive tokens of the excerpts as task text is (G0.7c)."""
    found: dict[Key, str] = {}
    for task in sorted(material):
        names, lines = material[task]
        for name in names:
            for key in failing_test_keys(name):
                found.setdefault(key, f"names a failing test of task {task}")
        text = [t for line in lines for t in tokens(line)]
        for i in range(len(text) - corpus.span + 1):
            found.setdefault(tuple(text[i:i + corpus.span]),
                             f"{corpus.span} consecutive tokens of the test output of task {task}")
    return dataclasses.replace(corpus, grading=Matcher.build(found, ()))


# -------------------------------------------------------------------------------------------------- the audit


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
            for _, label in corpus.task_ids.matches(toks):                                       # G0.7a
                report("leak_task_id", hunk.file, n, label and f"names task {label}")
            for _, label in corpus.repo_names.matches(toks):                                     # G0.7b
                report("leak_repo_name", hunk.file, n, label and f"names repository {label}")
            flat.extend((t, n) for t in toks)
        for i, label in corpus.spans.matches([t for t, _ in flat]):                              # G0.7c
            report("leak_task_text", hunk.file, flat[i][1],
                   label and f"{corpus.span} consecutive tokens of the text of task {label}")
        for i, label in corpus.grading.matches([t for t, _ in flat]):  # the evidence's test output, as task text
            report("leak_task_text", hunk.file, flat[i][1], label)
    return [Leak(code, file, line, message) for code, file, line, message in found]
