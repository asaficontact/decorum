"""The grading output of a trial, as evidence: `tests.md` and trial.md's `## Test result` section.

The proposer diagnoses a failed trial from its evidence. This module gives it why the hidden tests failed, without
handing it the run's raw logs: the result, the required and passed counts, the names of the required tests that did
not pass (and of other tests reported failing), and short failure excerpts from the test run's output (ANSI codes
stripped, the lines around each failure, deduplicated, capped). It reads, from `<trial>/verifier/` (or
`<trial>/regrade/verifier/` when the trial was regraded, the precedence `collect.py` gives the reward), only
`output.json`, `test-stdout.txt`, `run-script-stdout.txt` and `run-script-stderr.txt`; nothing else of the trial
folder. `leak_material` reads the names and excerpts back from a written `tests.md` for stage 0's leak scan (G0.7),
so a child's line that quotes a failing test or its message is rejected like one that quotes the task.

Kept from the prompt arm: a Silo-Bench trial has no `verifier/` folder, so this arm writes no `tests.md` and the
leak scan finds none to read (`decisions.py`); the tests of `test_evidence_tests.py` still cover the reader.

Same inputs, same bytes (EP-18).
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

TESTS_MD = "tests.md"
OUTPUT_JSON = "output.json"
SUMMARY_TXT = "test-stdout.txt"
RUN_STDOUT = "run-script-stdout.txt"
RUN_STDERR = "run-script-stderr.txt"
READ_CAP = 8_000_000  # bytes read of one log; a longer log is read from its start only
NAMES_CAP = 40  # required tests that did not pass, listed in tests.md
OTHERS_CAP = 15  # other tests reported failing (not required), listed in tests.md
TRIAL_NAMES = 8  # names in trial.md's section
NAME_CLIP = 200
LINE_CLIP = 300
EXCERPT_LINES = 60
EXCERPT_BYTES = 6_000
STDERR_LINES = 20  # of EXCERPT_LINES, at most this many from stderr when stdout has excerpts too

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>]")
_PASSING = re.compile(r"^\s*(?:--- PASS|PASS\b|ok\s|[✓✔√])|\bPASSED\b|\bpassed\b.*\bin [\d.]+s\b")
_FRAME = re.compile(r"^\s*at\s|node_modules/|site-packages/|^\s*File \"|^\s*\d+\s*\|")
_SEPARATOR = re.compile(r"^\s*(?:-{5,}|={5,}|~{5,})\s*$")
# The first line of one test's failure report: the blocks after it, up to the next one, belong to that test.
_SECTION = re.compile(r"^_{3,} .+ _{3,}$|^\s*●\s|^\s*--- FAIL:|^(?:FAILED|ERROR) |^\s*\d+\) \S|\[FAILED\]|\[FAIL\]")

# (pattern, lines of context kept after the anchor)
_ANCHORS: tuple[tuple[re.Pattern, int], ...] = tuple((re.compile(p), n) for p, n in (
    (r"^\s*--- FAIL:", 0),                                    # go test
    (r"\[(?:build|setup) failed\]", 0),
    (r"^(?:FAIL|FAILED|ERROR)\b", 0),                          # go package line, pytest summary lines
    (r"^panic: |^fatal error: |\[recovered\]", 4),
    (r"\.go:\d+:\d+: ", 0),                                   # go compile error
    (r"^# [\w./@-]+$", 0),                                    # go: the package of the compile errors below
    (r"^\s+(?:Error Trace|Error|Messages|Test):\s", 0),       # testify
    (r"^\s+(?:expected|actual)\s*:\s", 0),
    (r"^\s+Diff:\s*$", 12),
    (r"\[(?:FAILED|FAIL|PANICKED|TIMEDOUT|INTERRUPTED)\]", 4),  # ginkgo
    (r"^E\s", 0),                                             # pytest
    (r"^_{3,} .+ _{3,}$", 0),
    (r"^[\w./-]+\.py:\d+: \w", 0),
    (r"^>\s|^\s*>\s*\d+\s*\|", 0),                             # pytest's failing line, jest's code frame
    (r"^\s*●\s", 10),                                         # jest
    (r"^\s*✕", 0),
    (r"^\s*(?:Expected|Received)(?: [\w ]+)?:", 2),
    (r"Test suite failed to run", 6),
    (r"^\s*\d+\) \S", 6),                                     # mocha
    (r"AssertionError|^\s*\+ expected - actual", 6),
    (r"\b[A-Z]\w*(?:Error|Exception)\b(?::|$)", 2),           # TypeError: ..., ImportError: ...
    (r"^\s*(?:error|Error)(?:\[\w+\])?: |\berror TS\d+:|Traceback \(most recent call last\)", 2),
    (r"\b(?:timed out|Timeout of \d+ms exceeded)\b", 0),
))


@dataclass
class TestResult:
    """What the verifier recorded for one trial; `source` is the folder read, relative to the trial folder."""

    source: str
    result: str | None = None  # RESULT: PASSED / FAILED of test-stdout.txt
    required: int | None = None
    passed: int | None = None  # "Required tests that passed" (else "Passed tests")
    missing: list[str] = field(default_factory=list)  # required tests that did not pass or did not run
    others: list[str] = field(default_factory=list)  # output.json failures that are not required
    excerpt: list[str] = field(default_factory=list)
    omitted: int = 0  # excerpt lines found but not shown
    note: str | None = None
    files: list[str] = field(default_factory=list)  # the verifier files that were present


def verifier_dir(trial_folder: Path) -> tuple[Path, str] | None:
    """The grading logs of a trial: `regrade/verifier/` when the trial was regraded (`regrade/reward.json`, the
    reward `collect.py` takes first), else `verifier/`; None when neither is a folder."""
    regrade = trial_folder / "regrade"
    if (regrade / "reward.json").is_file() and _real_dir(regrade / "verifier"):
        return regrade / "verifier", "regrade/verifier"
    if _real_dir(trial_folder / "verifier"):
        return trial_folder / "verifier", "verifier"
    return None


def _real_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _read(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    with open(path, "rb") as f:
        return f.read(READ_CAP).decode("utf-8", errors="replace")


def clean(text: str) -> list[str]:
    """Lines without ANSI codes or carriage-return redraws."""
    text = _ANSI.sub("", text.replace("\r\n", "\n"))
    return [line.rsplit("\r", 1)[-1] for line in text.split("\n")]


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _int(pattern: str, text: str) -> int | None:
    m = re.search(pattern, text, re.M)
    return int(m.group(1)) if m else None


def _names_list(text: str) -> list[str]:
    m = re.search(r"^Missing tests: (\[.*\])\s*$", text, re.M)
    if not m:
        return []
    try:
        value = ast.literal_eval(m.group(1))
    except (ValueError, SyntaxError):
        return []
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else []


def _failed_in_output(text: str | None) -> list[str]:
    try:
        tests = json.loads(text)["tests"] if text else []
    except (ValueError, TypeError, KeyError):
        return []
    return [str(t["name"]) for t in tests if isinstance(t, dict) and "name" in t
            and t.get("status") not in ("PASSED", "SKIPPED")] if isinstance(tests, list) else []


def leaf(name: str) -> str:
    """The last part of a test name (`a.py::Cls::test_x[p]` -> `test_x`, `file | suite | case` -> `case`,
    `TestA/sub` -> `sub`)."""
    part = re.split(r"::| \| | › | > ", name)[-1]
    part = re.sub(r"\[.*\]$", "", part).strip()
    return part.rsplit("/", 1)[-1] if "/" in part and " " not in part else part


def _norm(line: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\(?\b\d+(?:\.\d+)?\s?(?:ms|s|seconds)\b\)?", "", line)).strip()


def _blocks(lines: list[str]) -> list[list[tuple[int, str]]]:
    """The failure blocks of a log: each anchor line with the lines of context its pattern keeps (non-blank, not a
    stack frame, stopping at a passing line, a separator or the next anchor)."""
    blocks: list[list[tuple[int, str]]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        context = next((n for p, n in _ANCHORS if p.search(line)), None)
        if context is None or _PASSING.search(line):
            i += 1
            continue
        block, j = [(i, line)], i + 1
        while context and j < len(lines) and j <= i + 2 * context + 4:
            nxt = lines[j]
            if _SEPARATOR.match(nxt) or (_PASSING.search(nxt)) or any(p.search(nxt) for p, _ in _ANCHORS):
                break
            if nxt.strip() and not _FRAME.search(nxt):
                block.append((j, nxt))
                context -= 1
            j += 1
        blocks.append(block)
        i = j if len(block) > 1 else i + 1
    return blocks


def excerpt(text: str, keys: Iterable[str], max_lines: int, max_bytes: int) -> tuple[list[str], int]:
    """Failure lines of one log, deduplicated, shown in log order: blocks that name one of `keys` (the leaves of the
    required tests that did not pass) first, then the others, until `max_lines` or `max_bytes`. Returns the lines
    and how many found lines were left out."""
    keys = [k for k in keys if len(k) >= 4]
    seen: set[str] = set()
    blocks, named, current = [], [], False
    for block in _blocks(clean(text)):
        names_key = any(k in line for k in keys for _, line in block)
        if _SECTION.search(block[0][1]):  # a new test's failure starts: it is named or not by itself
            current = names_key
        kept = []
        for n, line in block:
            shown = _clip(re.sub(r"[ \t]{2,}", "  ", line.replace("\t", "  ").rstrip()), LINE_CLIP)
            key = _norm(shown)
            if key and key not in seen:
                seen.add(key)
                kept.append((n, shown))
        if kept:
            blocks.append(kept)
            named.append(current or names_key)
    order = [b for b, hit in zip(blocks, named) if hit] + [b for b, hit in zip(blocks, named) if not hit]
    chosen, used, size = [], 0, 0
    for block in order:
        for n, line in block:
            cost = len(line.encode("utf-8")) + 1
            if used >= max_lines or size + cost > max_bytes:
                break
            chosen.append((n, line))
            used, size = used + 1, size + cost
    total = sum(len(b) for b in blocks)
    return [line for _, line in sorted(chosen)], total - len(chosen)


def read_result(trial_folder: Path, scrub: Callable[[str], str] = lambda s: s) -> TestResult | None:
    """The test result of a trial folder (`<trial>`, the parent of `agent/`); None when it has none of the verifier
    logs read here.
    Every text read goes through `scrub` (the host path scrub of digest.py)."""
    found = verifier_dir(Path(trial_folder))
    if found is None:
        return None
    folder, source = found
    texts = {name: _read(folder / name) for name in (OUTPUT_JSON, SUMMARY_TXT, RUN_STDOUT, RUN_STDERR)}
    texts = {k: scrub(v) for k, v in texts.items() if v is not None}
    if not texts:
        return None
    r = TestResult(source, files=sorted(texts))
    summary = texts.get(SUMMARY_TXT, "")
    m = re.search(r"^RESULT: (\w+)", summary, re.M)
    r.result = m.group(1) if m else None
    r.required = _int(r"^Required tests: (\d+)", summary)
    r.passed = _int(r"^Required tests that passed: (\d+)", summary)
    if r.passed is None:
        r.passed = _int(r"^Passed tests: (\d+)", summary)
    r.missing = _names_list(summary)
    failed = _failed_in_output(texts.get(OUTPUT_JSON))
    if not r.missing and r.result != "PASSED":
        r.missing, failed = failed, []
    r.others = [n for n in failed if n not in set(r.missing)]
    if r.result == "PASSED" or not (texts.get(RUN_STDOUT) or texts.get(RUN_STDERR)):
        return r
    keys = sorted({leaf(n) for n in r.missing})
    out, err = texts.get(RUN_STDOUT, ""), texts.get(RUN_STDERR, "")
    err_lines, err_left = excerpt(err, keys, STDERR_LINES, EXCERPT_BYTES // 3) if err else ([], 0)
    err_bytes = sum(len(x.encode("utf-8")) + 1 for x in err_lines)
    out_lines, out_left = excerpt(out, keys, EXCERPT_LINES - len(err_lines), EXCERPT_BYTES - err_bytes)
    r.excerpt = out_lines + (["[stderr]", *err_lines] if err_lines else [])
    r.omitted = out_left + err_left
    return r


# ---------------------------------------------------------------------------------------------------- rendering


def _counts(r: TestResult) -> str:
    parts = [f"required {r.required if r.required is not None else '?'}",
             f"passed {r.passed if r.passed is not None else '?'}"]
    return " · ".join(parts)


def _status(r: TestResult) -> str:
    return (r.result or "no RESULT line").lower()


def _listed(names: list[str], cap: int) -> list[str]:
    rows = [f"- `{_clip(n, NAME_CLIP).replace('`', chr(39))}`" for n in names[:cap]]
    return rows + ([f"- … {len(names) - cap} more"] if len(names) > cap else [])


def _fence(lines: list[str]) -> str:
    longest = max((len(m) for line in lines for m in re.findall(r"`+", line)), default=0)
    return "`" * max(3, longest + 1)


HEAD_NAMES = "## Required tests that did not pass"
HEAD_OTHERS = "## Other tests reported failing (not required; they do not decide the result)"
HEAD_EXCERPT = "## Failure excerpts"


def render_tests_md(attempt: Mapping, r: TestResult | None) -> str:
    """`tests.md` of an attempt."""
    head = f"# Test result · {attempt['task']} · {attempt['candidate']} · attempt {attempt['attempt']}"
    if r is None:
        return f"{head}\nno test output recorded (the trial has no verifier logs).\n"
    lines = [head, f"{_status(r)} · {_counts(r)} · source: {r.source}/ ({', '.join(r.files) or 'empty'})", ""]
    if r.result == "PASSED":
        return "\n".join([*lines[:2], "All required tests passed.", ""])
    lines += [HEAD_NAMES, "Missing means failed, errored or never ran (for example after a build failure).",
              *(_listed(r.missing, NAMES_CAP) or ["- none listed"]), ""]
    if r.others:
        lines += [HEAD_OTHERS, *_listed(r.others, OTHERS_CAP), ""]
    lines += [HEAD_EXCERPT]
    if r.excerpt:
        fence = _fence(r.excerpt)
        lines += ["Lines around each failure in the test run's output, deduplicated (`[stderr]` marks the error "
                  "stream).", fence, *r.excerpt, fence]
        if r.omitted:
            lines.append(f"… {r.omitted} more lines omitted")
    else:
        lines.append("No failure lines found in the test run's output.")
    return "\n".join(lines) + "\n"


def trial_section(r: TestResult | None) -> list[str]:
    """trial.md's short `## Test result` section."""
    if r is None:
        return ["## Test result", "no test output recorded"]
    if r.result == "PASSED":
        return ["## Test result", f"passed · {_counts(r)} · tests.md"]
    names = ", ".join(_clip(n, NAME_CLIP) for n in r.missing[:TRIAL_NAMES]) or "none listed"
    more = f" (+{len(r.missing) - TRIAL_NAMES} more)" if len(r.missing) > TRIAL_NAMES else ""
    excerpts = f"{len(r.excerpt) - ('[stderr]' in r.excerpt)} excerpt lines" if r.excerpt else "no failure lines found"
    return ["## Test result", f"{_status(r)} · {_counts(r)} · not passed: {names}{more} · {excerpts} in tests.md"]


# ------------------------------------------------------------------------------------------------- leak material


def leak_material(text: str) -> tuple[list[str], list[str]]:
    """`(test names, excerpt lines)` of a `tests.md` that `render_tests_md` wrote: the names listed under both name
    headings and the lines inside the excerpt fence."""
    names: list[str] = []
    lines: list[str] = []
    section, fence = None, None
    for line in text.split("\n"):
        if fence is not None:
            if line == fence:
                fence = None
            elif line != "[stderr]":
                lines.append(line)
            continue
        if line.startswith("## "):
            section = line
            continue
        if section in (HEAD_NAMES, HEAD_OTHERS):
            m = re.fullmatch(r"- `(.*)`", line)
            if m:
                names.append(m.group(1).removesuffix("…"))
        elif section == HEAD_EXCERPT and re.fullmatch(r"`{3,}", line):
            fence = line
    return names, lines
