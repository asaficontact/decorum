"""Turn trial folders into the evidence the proposer reads (02 sections 2.2, 3, 5.6 to 5.10; 04 sections 3 to 7).

`digest.py` is the only writer of attempt folders, `trial.md`, `task.md`, `tasks/index.md`, `history.md` and
`task_classes.json`. It copies a fixed allow-list from a trial folder (EA-5, EP-14), scrubs absolute host paths as
it copies (EP-43), and renders deterministically: same inputs, same bytes (EP-18).

The prompt Evolver (docs/PRDs/evolver-prompt/PLAN.md 4.2) runs lead-mode trials: a trial's trace is `summary.json`
(the legacy summary with its `lead` member) and one session file per agent (`sessions/lead/`, `sessions/sub-N/`);
there is no rule trace (`forum.jsonl`). `trial.md` shows the lead's delegation and the agents' commands; the failure
digest, the candidates table and the activity table show behaviour counts (`loop/behaviour.py`).

Task classes (CLS-*) and scores (SC-*) are computed by `select.py`; the functions here take them as inputs.
"""

from __future__ import annotations

import difflib
import json
import logging
import math
import os
import re
import shutil
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from loop import behaviour, dataset_file, grading
from loop.atomic import fsync_dir, fsync_file, write_text_atomic as _write_atomic
from loop.render_session import clip, split_lines

log = logging.getLogger(__name__)

STAGE_LETTERS = {"noise": "n", "canary": "c", "full": "f", "confirm": "k", "sentinel": "s", "fresh": "r"}
SENTINEL_KINDS = ("treatment", "always")
EFFECTS = ("refuse", "defer", "notify", "route")  # rule effects: a lead trace has none (kept for old summaries)
CLASSES = ("never", "flaky", "always", "unknown")  # the order of failure digest table A
AGENT_NAME = re.compile(r"[a-z][a-z0-9-]{0,23}")
ATTEMPT_DIR = re.compile(r"attempt-([1-9][0-9]*)")
CANDIDATE_ID = re.compile(r"c[0-9]{3}")  # EA-11


def session_rel(agent: str) -> str:
    """Where an attempt folder keeps an agent's session: `sessions/<agent>/<agent>.jsonl`, one file per agent folder
    as in the trial (`sessions/lead/`, `sessions/sub-1/`), so `loop/behaviour.py` reads an attempt folder as it
    reads a trial's `agent/decorum/`."""
    return f"sessions/{agent}/{agent}.jsonl"

# 04 section 6.3
CLIP_POST = 600  # post text
CLIP_LONG = 400  # task summary, evidence, stall last text, request note (and task and thread reasons, summaries)
CLIP_SHORT = 300  # notification text, note text, task goal in the plan table (and thread titles, limit reasons)
TRIAL_MD_BUDGET = 50_000
TIMELINE_HEAD = TIMELINE_TAIL = 100
CANDIDATES_TABLE_ROWS = 30  # EP-33
# EP-33: the failure digest and the candidates table go into one prompt and together stay under 12 KB. The two are
# built apart (one by `failure_digest`, one by `candidates_table`), so each has its own share of the budget.
FAILURE_DIGEST_BYTES = 7_000
CANDIDATES_TABLE_BYTES = 4_999


# --------------------------------------------------------------------------------------------------------------------
# Small helpers


class TraceSchemaError(ValueError):
    """A trace of another mode than lead (EP-17): the prompt Evolver runs lead mode only."""


def _json_text(obj: object) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_json_if(path: Path) -> dict | None:
    return _read_json(path) if path.is_file() else None


def _listdir(path: Path) -> list[str]:
    """Directory entries in a fixed order, so no output depends on the file system's order."""
    return sorted(os.listdir(path)) if path.is_dir() else []


def _natural_key(text: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"([0-9]+)", text)]


def _half_up(value: int | float | Fraction, places: int) -> str:
    """A non-negative number rounded half up and printed with `places` decimals (EP-28)."""
    exact = Fraction(str(value)) if isinstance(value, float) else Fraction(value)
    digits = str(math.floor(exact * 10**places + Fraction(1, 2))).rjust(places + 1, "0")
    return f"{digits[:-places]}.{digits[-places:]}" if places else digits


def _exact(value: float | int | None) -> Fraction:
    return Fraction(str(value)) if value is not None else Fraction(0)


def _mmss(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    whole = int(seconds)
    return f"{whole // 60:02d}:{whole % 60:02d}"


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _row(cells: Iterable[object]) -> str:
    return "| " + " | ".join(_cell(c) for c in cells) + " |"


def _table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> list[str]:
    return [_row(header), "|" + "---|" * len(header), *(_row(r) for r in rows)]


def _quote(text: str | None, limit: int | None = None) -> str:
    """A text on one line, in JSON quotes, clipped by EP-22 when a limit applies."""
    if text is None:
        return "-"
    return json.dumps(clip(text, limit) if limit else text, ensure_ascii=False)


def _names(items: Iterable[str] | None) -> str:
    return ", ".join(items or []) or "-"


def result_label(attempt: Mapping) -> str:
    """`PASS`, `FAIL`, `RULE_ERROR` (rule_invalid, a fail) or `INFRA` (infra_invalid, not scored) (02 section 5.8)."""
    if attempt["validity"] == "infra_invalid":
        return "INFRA"
    if attempt["validity"] == "rule_invalid":
        return "RULE_ERROR"
    return "PASS" if attempt["pass"] else "FAIL"


def end_label(attempt: Mapping) -> str:
    """The end reason; a trial with no parseable summary has none and is shown as `infra` (02 section 5.10)."""
    return attempt["end_reason"] or "infra"


# --------------------------------------------------------------------------------------------------------------------
# The EVOLVE dataset and task text (contracts/layouts.md sections 6 and 7; EP-13)

def write_task_md(task: str, task_dir: Path, dataset: dataset_file.Dataset) -> Path:
    """`tasks/<task>/task.md`: id, repository and instruction text only, byte-identical in every candidate (EP-13)."""
    if task not in dataset.tasks:
        raise ValueError(f"{task} is not a task of the EVOLVE dataset {dataset.ref}; it gets no evidence (EP-13)")
    path = task_dir / "task.md"
    if not path.is_file():
        repo = dataset.task_meta[task]["repo"]
        _write_atomic(path, f"# {task}\n\nrepository: {repo}\n\n{dataset_file.task_text(dataset.benchmark, task)}")
    return path


# --------------------------------------------------------------------------------------------------------------------
# Path scrub (EP-43)


def host_paths(run_dir: Path, workspace_root: Path) -> tuple[Path, ...]:
    """The host paths scrubbed to `<host>`: the main checkout, the run folder, the workspace root, the home folder."""
    return (dataset_file.TREE, Path(run_dir), Path(workspace_root), Path.home())


def _spellings(path: Path) -> set[str]:
    spelled = {os.path.abspath(path), os.path.realpath(path)}
    return {s.rstrip("/") for s in spelled if s.rstrip("/")}


def scrub_paths(text: str, prefixes: Mapping[str, str]) -> str:
    """Replace each absolute path prefix by its token; the longest prefix wins. A prefix matches unless a letter or
    digit follows it, so `/Users/x` never matches inside `/Users/xy`, while `/Users/x.`, `/Users/x-old` and
    `/Users/x_1` are scrubbed: over-scrubbing a sibling's prefix is safe, leaving a host path is not. No line is
    added, removed or reordered."""
    if not prefixes:
        return text
    alternatives = "|".join(re.escape(p) for p in sorted(prefixes, key=lambda p: (-len(p), p)))
    return re.sub(f"(?:{alternatives})(?![A-Za-z0-9])", lambda m: prefixes[m.group(0)], text)


def _scrub_prefixes(trial_dir: Path, hosts: Iterable[Path]) -> dict[str, str]:
    """The trial folder (`trial_dir/../..`) becomes `<trial>`; its job folder (one level up, where the job's other
    trial folders and records sit) and the host paths become `<host>`. The longest prefix wins."""
    trial_folder = trial_dir.parents[1]
    prefixes = {s: "<host>" for h in (*hosts, trial_folder.parent) for s in _spellings(h)}
    prefixes.update({s: "<trial>" for s in _spellings(trial_folder)})
    return prefixes


# --------------------------------------------------------------------------------------------------------------------
# Attempt folders (04 section 4; 02 section 5.6)


@dataclass(frozen=True)
class Call:
    """What an attempt needs besides its `results.json` trial entry: the `evaluate.sh` call it came from, and the run.

    `out` is the call's `--out` folder relative to the run folder; `attempt_index` and `job` are the `attempt` and
    `job` of the trial's `attempts[]` entry; the two hashes and `backend` are `results.json`'s; `fallback_cost_usd`
    is `eval.fallback_trial_cost_usd` (EA-24). `host_paths` are scrubbed to `<host>` (see `host_paths`).
    `for_candidate` is the child whose round caused a sentinel or drift re-run.
    """

    out: str
    attempt_index: int
    job: str
    version_sha256: str
    kernel_sha256: str
    dataset: dataset_file.Dataset
    host_paths: tuple[Path, ...]
    backend: str
    fallback_cost_usd: float
    for_candidate: str | None = None


def trial_cost(trial: Mapping, backend_label: str, fallback_usd: float) -> tuple[float, str]:
    """EA-24, the one rule for a trial's cost (attempt.json and the ledger both use it): `(usd, source)`.

    `backend_label` is `results.json` `backend` (`local`, `prime` or `faux`). A cost that is null or 0 on a backend
    other than `faux` is charged `fallback_usd` (`eval.fallback_trial_cost_usd`, which must be above 0, so an
    estimate is never 0, EA-25); a `faux` trial's recorded cost (0 unless the rewards file gives one) is taken as
    it is."""
    if not fallback_usd > 0:
        raise ValueError(f"the fallback trial cost must be positive, not {fallback_usd}")
    usd = trial.get("cost_usd")
    if backend_label == "faux":
        return float(usd or 0.0), "results"
    if usd is None or usd <= 0:
        return float(fallback_usd), "estimate"
    return float(usd), "results"


def attempt_record(trial: Mapping, candidate: str, stage: str, n: int, call: Call,
                   sentinel_kind: str | None = None) -> dict:
    """`attempt.json` (02 section 5.6). `reward` becomes `pass`; no other grading field is kept. A `rule_invalid`
    trial counts as a fail whatever its reward (cli.md, `outcome` `invalid`); an `infra_invalid` one has none."""
    if stage not in STAGE_LETTERS:
        raise ValueError(f"unknown stage {stage!r}")
    if (stage == "sentinel") != (sentinel_kind in SENTINEL_KINDS):
        raise ValueError(f"sentinel_kind {sentinel_kind!r} does not fit stage {stage!r}")
    infra = trial["validity"] == "infra_invalid"
    cost, cost_source = trial_cost(trial, call.backend, call.fallback_cost_usd)
    return {
        "schema_version": 1, "candidate": candidate, "task": trial["task"], "attempt": n, "stage": stage,
        "for_candidate": call.for_candidate, "sentinel_kind": sentinel_kind,
        "pass": None if infra else trial["validity"] == "valid" and trial["reward"] == 1,
        "valid": trial["valid"], "validity": trial["validity"], "scored": not infra,
        "rule_errors": trial["rule_errors"], "end_reason": trial["end_reason"], "infra_reason": trial["infra_reason"],
        "infra_retries": trial["infra_retries"], "cost_usd": cost, "cost_source": cost_source,
        "duration_sec": trial["duration_sec"], "version_sha256": call.version_sha256,
        "kernel_sha256": call.kernel_sha256,
        "source": {"out": call.out, "attempt_index": call.attempt_index, "task": trial["task"], "job": call.job},
    }


def _warn(warnings: list[str], message: str) -> None:
    log.warning(message)
    warnings.append(message)


def _read_trace_file(path: Path, prefixes: Mapping[str, str], warnings: list[str],
                     errors: str = "surrogateescape") -> str | None:
    """A regular file of the trial, scrubbed; None when absent. A symbolic link is never followed (EP-14). With
    `errors="strict"`, a file that is not UTF-8 raises `UnicodeDecodeError`."""
    if path.is_symlink():
        _warn(warnings, f"not copied, a symbolic link: {path}")
        return None
    if not path.is_file():
        return None
    return scrub_paths(path.read_bytes().decode("utf-8", errors=errors), prefixes)


def _integral(text: str) -> int | float:
    number = float(text)
    return int(number) if number.is_integer() else number


def load_summary(text: str) -> object:
    """Parse `summary.json`. A number written as `2.0` reads as the integer 2, so a count the trace schema calls an
    integer is one, whichever way the writer printed it."""
    return json.loads(text, parse_float=_integral)


def _real_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


_HOOK_COUNTS = ("evaluations", "allow", "refuse", "defer", "notify", "route", "errors")  # TR-5 (old summaries)
_SUBAGENT_STATUS = ("done", "failed", "stopped")


def _summary_fits(s: object) -> bool:
    """Whether a parsed `summary.json` is a lead-mode summary with every field the loop reads in the shape it reads
    it (PLAN 2.5): validity, end reason, cost, and the `lead` member with its counts and one record per subagent. A
    summary that does not fit is not archived, so no later reader (gates, digest, tables) can fail on it."""
    try:
        lead = s["lead"]
        return (s["mode"] == "lead" and all(isinstance(s[k], str) for k in ("validity", "end_reason"))
                and isinstance(s["valid"], bool)
                and all(type(lead[k]) is int for k in ("max_subagents", "max_live", "spawns", "messages"))
                and isinstance(lead["subagents"], list)
                and all(isinstance(x, dict) and isinstance(x.get("name"), str) and AGENT_NAME.fullmatch(x["name"])
                        and (x.get("role") is None or isinstance(x["role"], str))
                        and (x.get("fork_of") is None or isinstance(x["fork_of"], str))
                        and type(x.get("tasks")) is int and x.get("status") in _SUBAGENT_STATUS
                        and isinstance(x.get("cost_usd"), (int, float)) and not isinstance(x.get("cost_usd"), bool)
                        for x in lead["subagents"]))
    except (KeyError, TypeError, AttributeError):
        return False


@dataclass
class _Trace:
    """What `write_attempt` copies from a trial folder. `summary` is the parsed `summary_text`; a summary.json that
    is present but not readable (not strict UTF-8, not JSON, not the shape of `_summary_fits`) is not copied and
    is named in `unreadable`. `sessions_dir` says whether the trial has a `sessions/` folder at all."""

    summary_text: str | None
    summary: dict | None
    sessions: dict[str, str]
    unreadable: list[str]
    sessions_dir: bool = True


def _read_trace(trial_dir: Path, prefixes: Mapping[str, str], warnings: list[str]) -> _Trace:
    """`summary.json` and the one `.jsonl` of each `sessions/<agent>/` (TR-6; `lead`, `sub-1`, ...), by a fixed list.
    A summary of another mode (`mode` set and not `lead`, or a schema 2 forum summary) raises `TraceSchemaError`."""
    try:
        summary_text = _read_trace_file(trial_dir / "summary.json", prefixes, warnings, errors="strict")
        summary = load_summary(summary_text) if summary_text is not None else None
    except ValueError:  # UnicodeDecodeError and JSONDecodeError
        summary_text, summary = "", None
    if isinstance(summary, dict) and (summary.get("mode", "lead") != "lead" or "schema_version" in summary):
        raise TraceSchemaError(f"summary.json is not a lead-mode trace (EP-17): {trial_dir}")
    unreadable = []
    if summary_text is not None and not _summary_fits(summary):
        _warn(warnings, f"summary.json is not a lead-mode summary the loop can read; not copied: {trial_dir}")
        summary_text, summary, unreadable = None, None, ["summary.json"]
    sessions: dict[str, str] = {}
    root = trial_dir / "sessions"
    for agent in _listdir(root) if _real_dir(root) else []:
        folder = root / agent
        files = [f for f in _listdir(folder) if f.endswith(".jsonl")] if _real_dir(folder) else []
        text = _read_trace_file(folder / files[0], prefixes, warnings) if len(files) == 1 else None
        if not AGENT_NAME.fullmatch(agent) or text is None:
            _warn(warnings, f"contract breach (TR-6, EP-15): sessions/{agent}/ is not an agent folder with exactly "
                            f"one .jsonl file; the attempt is written without that session: {trial_dir}")
            continue
        sessions[agent] = text
    return _Trace(summary_text, summary, sessions, unreadable, _real_dir(root))


def _write_bytes(path: Path, text: str) -> None:
    """A file of a new attempt folder, flushed to disk (EA-10): the folder is renamed into place only after all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.encode("utf-8", errors="surrogateescape"))
        fsync_file(f)


# Not ported from the rules Evolver (PR #50): the verified system prompts (`prompts/<agent>.md`). Phase 1's
# `render_prompts.mjs` renders and verifies forum-mode prompts only (a lead trial is `not_forum`), and the lead's
# prompt is the frozen frame plus the version's own `playbook/lead.md`, which the proposer already has.


class Written(NamedTuple):
    """A new attempt folder and the warnings met while writing it (for `evolve.log`)."""

    folder: Path
    warnings: list[str]


def write_attempt(trial: Mapping, dest: Path, stage: str, n: int, *, call: Call,
                  sentinel_kind: str | None = None) -> Written:
    """Write `<dest>/tasks/<task>/attempt-<n>/` for one `results.json` trial entry, and `task.md` if missing.

    `dest` is the candidate folder `candidates/<cNNN>` (for a sentinel or drift re-run attempt: the parent's).
    `trial["trial_dir"]` must be absolute. Copies only `summary.json` and each agent's one session file (as
    `session_rel(agent)`: `sessions/lead/lead.jsonl`, `sessions/sub-1/sub-1.jsonl`, ...), scrubbed (EP-43), never a
    raw file of `verifier/`; writes `attempt.json`, `trial.md`, `tests.md` (the grading result, `grading.py`) and,
    when there are sessions or the adapter's `final.diff` (`FINAL_DIFF`), `changes.md` (04 section 6.5). The folder is built
    as `attempt-<n>.tmp/`, every file and the folder flushed to disk, and renamed when complete (EA-10); a
    finished folder is never rewritten (EP-16). Idempotency on `attempt.json` `source` is the caller's
    (`archive.add_attempts`, EA-14). Returns the attempt folder and the warnings, which are also logged.
    """
    task = trial["task"]
    if task not in call.dataset.tasks:
        raise ValueError(f"{task} is not a task of the EVOLVE dataset {call.dataset.ref}; it gets no evidence (EP-13)")
    trial_dir = Path(trial["trial_dir"])
    if not trial_dir.is_absolute():
        raise ValueError(f"trial_dir must be absolute: {trial_dir}")
    task_dir = dest / "tasks" / task
    final = task_dir / f"attempt-{n}"
    if final.exists():
        raise FileExistsError(f"{final} is finished and is never rewritten (EP-16)")
    record = attempt_record(trial, dest.name, stage, n, call, sentinel_kind)
    warnings: list[str] = []
    prefixes = _scrub_prefixes(trial_dir, call.host_paths)
    trace = _read_trace(trial_dir, prefixes, warnings)
    final_diff = _final_diff(trial_dir, prefixes, warnings)
    changes = (reconstruct_changes(trace.sessions, _trial_start(trace.summary), final_diff,
                                   _fork_starts(trace.summary, trace.sessions))
               if trace.sessions or final_diff else None)
    tests = grading.read_result(trial_dir.parents[1], lambda text: scrub_paths(text, prefixes))
    trial_md = _trial_md(record, trace, trial_dir, warnings, changes, Extra(grading.trial_section(tests)))
    write_task_md(task, task_dir, call.dataset)
    tmp = task_dir / f"attempt-{n}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        if trace.summary_text is not None:
            _write_bytes(tmp / "summary.json", trace.summary_text)
        for agent, text in trace.sessions.items():
            _write_bytes(tmp / session_rel(agent), text)
        _write_bytes(tmp / "attempt.json", _json_text(record))
        _write_bytes(tmp / "trial.md", trial_md)
        _write_bytes(tmp / grading.TESTS_MD, grading.render_tests_md(record, tests))
        if changes is not None:
            _write_bytes(tmp / "changes.md", render_changes(record, changes))
        for agent in trace.sessions:
            fsync_dir(tmp / "sessions" / agent)
        if trace.sessions:
            fsync_dir(tmp / "sessions")
        fsync_dir(tmp)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    fsync_dir(task_dir)
    return Written(final, warnings)


class Extra(NamedTuple):
    """What trial.md shows besides the trace: the `## Test result` section (`grading.trial_section`). The rules
    Evolver's system prompts line is not ported (see the note above `Written`)."""

    test_section: list[str]


def _trial_md(record: Mapping, trace: _Trace, trial_dir: Path, warnings: list[str],
              changes: Changes | None = None, extra: Extra | None = None) -> str:
    """`trial.md` of a new attempt. A trace that is missing, unreadable or does not render gets the short form, so
    one bad trace never blocks collection (EA-19); a trace of another mode is an error (EP-17)."""
    absent = [n for n, t in (("summary.json", trace.summary_text), ("sessions/", trace.sessions or None))
              if t is None and n not in trace.unreadable]
    tail = "" if extra is None else "\n".join(["", *extra.test_section, ""])
    if trace.unreadable or absent:
        why = [f"{' and '.join(absent)} missing"] if absent else []
        why += [f"{' and '.join(trace.unreadable)} not readable"] if trace.unreadable else []
        return render_untraced(record, f"No usable kernel output: {'; '.join(why)}") + tail
    try:
        return render_trial(record, None, trace.summary, trace.sessions, changes, extra)
    except TraceSchemaError:
        raise
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        _warn(warnings, f"the trace does not render ({type(e).__name__}: {e}); trial.md has the short form: "
                        f"{trial_dir}")
        return render_untraced(record, "The trace does not render (see summary.json and the sessions)") + tail


# --------------------------------------------------------------------------------------------------------------------
# The team's final change: changes.md (04 section 6.5)
#
# Phase 1 records no diff at trial end (its commit policy is `leave`), so the change is rebuilt from the copied session
# files only: the agents' `edit` and `write` calls and the `git diff` outputs they printed. Nothing else of the trial
# folder is read here (the grading logs are read by `grading.py`, for tests.md). The diff phase 1's adapter writes at
# kernel end, before the verifier (`<trial>/agent/final.diff`, `git diff --binary <base_sha>` of the repository,
# untracked files included, with `final_diff.json` beside it), is used instead when present. It is optional and best
# effort (trials before it have none): its absence is normal.

FINAL_DIFF = "../final.diff"  # the hook, relative to trial_dir (`<trial>/agent/decorum/`): preferred when present
FINAL_DIFF_META = "../final_diff.json"  # written last; truncated, gitlinks and kernel (ok/failed/cancelled) are caveats
CHANGES_BUDGET = 40_000  # bytes of changes.md
CHANGES_FILE_CLIP = 12_000  # bytes of one file's diff before the budget squeezes it further
CHANGES_MIN_CLIP = 1_500
CHANGES_STEPS = 16  # edit steps listed per file (first 4 and last 12 when there are more)
CHANGES_SHELL = 15  # shell commands listed that may have changed files
CHANGES_TRIAL_ROWS = 30  # files listed in trial.md's Final change section
_GIT_DIFF = re.compile(r"\bgit\b(?:\s+(?:-[cC]\s+\S+|--no-pager|--[\w-]+(?:=\S+)?))*\s+diff\b")
_CLIPPING_PIPE = re.compile(r"\|\s*(?:head|tail|sed|cut|less|more|awk|grep)\b")
_SHELL_EDIT = re.compile(
    r"\bsed\s+(?:-[a-zA-Z]*\s+)*-i|\bperl\s+-[a-z]*i|\bgit\s+(?:checkout|restore|apply|reset|mv|rm|am)\b"
    r"|\bgit\s+stash(?!\s+(?:list|show))\b|\bpatch\s+-|--write\b|--fix\b|--updateSnapshot\b"
    r"|\b(?:jest|vitest)\b.*\s-u\b|\bcat\s*>|\btee\s|\bmv\s|\brm\s+-|\bcp\s"
    r"|(?<![0-9>&])>\s*(?!/dev/|&|/tmp/)[\w.][\w./-]*")
_DIFF_HEADERS = ("index ", "new file mode", "deleted file mode", "old mode", "new mode", "similarity index",
                 "dissimilarity index", "rename from", "rename to", "copy from", "copy to", "--- ", "+++ ",
                 "Binary files", "GIT binary patch")  # a binary patch's data lines end the section: not shown
_HUNK_HEAD = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_NO_TIME = datetime.min


@dataclass
class _Step:
    """One change seen in a session: an `edit` or `write` call with its result, or one file of a `git diff` output."""

    at: datetime | None
    agent: str
    line: int  # 1-based line of the agent's session file: the call (edit, write) or the output (git diff)
    kind: str  # "edit" | "write" | "git diff"
    path: str
    ok: bool = True
    edits: list[tuple[str, str]] | None = None
    content: str | None = None
    diff: list[str] | None = None  # the file's section of a git diff output
    complete: bool = True  # a git diff section whose hunks are all whole and not cut by a pipe
    command: str = ""


@dataclass
class FileChange:
    """The best estimate of one file's final change; `approx` when the counts are not those of a real diff."""

    path: str
    source: str
    body: list[str]
    added: int
    removed: int
    approx: bool
    steps: list[str]


@dataclass
class Changes:
    """What `changes.md` and trial.md's Final change section show."""

    files: list[FileChange]
    outside: list[str]  # paths written outside the repository (scratch files)
    shell: list[str]  # shell commands that may have changed files, not reflected in the file diffs
    from_final_diff: str | None  # "final.diff" (with a note when the adapter truncated it) when it was used


def _parse_time(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    return at.replace(tzinfo=None) - (at.utcoffset() or datetime.min.replace(tzinfo=None) - datetime.min) \
        if at.tzinfo else at


def _sort_time(step: _Step) -> tuple:
    return (step.at or _NO_TIME, step.agent, step.line)


def diff_sections(text: str, clipped_tail: bool = False) -> list[tuple[str, list[str], bool]]:
    """The file sections of the unified diffs (`diff --git ...`) found in a text: `(path, lines, complete)`. A section
    is complete when every hunk has all the lines its header counts; with `clipped_tail` (the output went through
    `head`, `tail` and the like), the last section is not trusted. Text before, between or after diffs is skipped."""
    lines = re.split(r"\r?\n", text)
    found: list[tuple[str, list[str], bool]] = []
    i = 0
    while i < len(lines):
        m = re.match(r"diff --git a/(.+?) b/(.+)$", lines[i])
        if not m:
            i += 1
            continue
        start, path, complete = i, m.group(2), True
        i += 1
        while i < len(lines) and lines[i].startswith(_DIFF_HEADERS):
            if lines[i].startswith("+++ b/"):
                path = lines[i][6:]
            elif lines[i].startswith("--- a/") and path == m.group(2) and m.group(1) != m.group(2):
                path = m.group(2)
            i += 1
        while i < len(lines) and lines[i].startswith("@@"):
            h = _HUNK_HEAD.match(lines[i])
            if not h:
                complete = False
                break
            old = int(h.group(2)) if h.group(2) is not None else 1
            new = int(h.group(4)) if h.group(4) is not None else 1
            i += 1
            while (old > 0 or new > 0) and i < len(lines):
                line = lines[i]
                if line.startswith("\\"):
                    pass
                elif line.startswith(" ") or line == "":
                    old, new = old - 1, new - 1
                elif line.startswith("-"):
                    old -= 1
                elif line.startswith("+"):
                    new -= 1
                else:
                    break
                i += 1
            while i < len(lines) and lines[i].startswith("\\"):
                i += 1
            if old != 0 or new != 0:
                complete = False
                break
        found.append((path, lines[start:i], complete))
    if clipped_tail and found:
        path, body, _ = found[-1]
        found[-1] = (path, body, False)
    return found


def _repo_path(path: object, cwd: str) -> str | None:
    """A tool call's path relative to the agent's working folder (the repository); None for a path outside it."""
    if not isinstance(path, str) or not path:
        return None
    if path.startswith("/"):
        root = cwd.rstrip("/") + "/"
        if not cwd or not path.startswith(root):
            return None
        path = path[len(root):]
    path = os.path.normpath(path)
    return None if path.startswith("..") else path


def _result_text(message: Mapping) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "".join(c["text"] for c in content or [] if isinstance(c, dict) and isinstance(c.get("text"), str))


def _session_steps(agent: str, text: str, own_from: int = 1) -> tuple[list[_Step], dict[str, tuple], list[str],
                                                                      list[tuple]]:
    """The steps of one session file, its full reads by repository path (`(time, line, text)`), the scratch paths
    written outside the repository, and the shell commands that may have edited files (`(time, line, command)`)."""
    steps: list[_Step] = []
    reads: dict[str, list[tuple]] = defaultdict(list)
    outside: list[str] = []
    shell: list[tuple] = []
    calls: dict[str, tuple[int, Mapping, datetime | None]] = {}
    cwd = ""
    for n, raw in enumerate(split_lines(text), 1):
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if n < own_from and obj.get("type") != "session":  # a fork's copied context: counted for its source
            continue
        if obj.get("type") == "session" and isinstance(obj.get("cwd"), str):
            cwd = obj["cwd"]
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else None
        if msg is None:
            continue
        at = _parse_time(obj.get("timestamp"))
        content = msg.get("content")
        if msg.get("role") == "assistant" and isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "toolCall" and isinstance(item.get("id"), str):
                    calls[item["id"]] = (n, item, at)
            continue
        if msg.get("role") != "toolResult" or msg.get("toolCallId") not in calls:
            continue
        call_line, call, call_at = calls[msg["toolCallId"]]
        name, args = call.get("name"), call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        when, ok = at or call_at, not msg.get("isError")
        if name in ("edit", "write"):
            path = _repo_path(args.get("path"), cwd)
            if path is None:
                if isinstance(args.get("path"), str):
                    outside.append(args["path"])
                continue
            if name == "write":
                content_text = args.get("content") if isinstance(args.get("content"), str) else None
                steps.append(_Step(when, agent, call_line, "write", path, ok and content_text is not None,
                                   content=content_text))
            else:
                edits = args.get("edits")
                if not isinstance(edits, list):  # a single-edit form: oldText and newText at the top level
                    edits = [args]
                pairs = [(e.get("oldText"), e.get("newText")) for e in edits if isinstance(e, dict)]
                good = [(o, w) for o, w in pairs if isinstance(o, str) and isinstance(w, str)]
                steps.append(_Step(when, agent, call_line, "edit", path, ok and bool(good) and len(good) == len(pairs),
                                   edits=good))
        elif name == "read" and ok and set(args) == {"path"}:
            path = _repo_path(args.get("path"), cwd)
            body = _result_text(msg)
            if path and not re.search(r"\n\[(?:\d+ more lines in file|Showing lines )[^\]\n]*\]\s*$", body):
                reads[path].append((when, call_line, body))
        elif name == "bash" and isinstance(args.get("command"), str):
            command = args["command"]
            if _GIT_DIFF.search(command):
                for path, body, complete in diff_sections(_result_text(msg), bool(_CLIPPING_PIPE.search(command))):
                    steps.append(_Step(when, agent, n, "git diff", path, diff=body, complete=complete,
                                       command=command))
            elif _SHELL_EDIT.search(command):
                shell.append((when, call_line, command))
    return steps, reads, outside, shell


def _count(body: Iterable[str]) -> tuple[int, int]:
    added = removed = 0
    for line in body:
        if line.startswith("+") and not line.startswith("+++ "):
            added += 1
        elif line.startswith("-") and not line.startswith("--- "):
            removed += 1
    return added, removed


def _unified(path: str, before: str, after: str, new_file: bool) -> list[str]:
    head = [f"diff --git a/{path} b/{path}" + (" (whole file written; shown as new)" if new_file else "")]
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), "/dev/null" if new_file else f"a/{path}",
                                      f"b/{path}", n=3, lineterm=""))
    return head + lines


def _replay(base: str | None, ops: list[_Step]) -> str | None:
    """The file text after applying the calls in order to `base` (None: unknown); None when an edit's old text is not
    found exactly once (the agent's tool matched it some other way, or a shell command changed the file between)."""
    text = base
    for op in ops:
        if op.kind == "write":
            text = op.content
            continue
        if text is None:
            return None
        for old, new in op.edits or []:
            if not old or text.count(old) != 1:
                return None
            text = text.replace(old, new, 1)
    return text


def _composed(ops: list[_Step]) -> list[list[str]]:
    """Without the base text: each edit region as `[old, new]`, a later edit inside an earlier region's new text
    folded into it, so a region shows the net change of the edits that touched it."""
    regions: list[list[str]] = []
    for op in ops:
        if op.kind == "write":
            regions = [["", op.content or ""]]
            continue
        for old, new in op.edits or []:
            for region in reversed(regions):
                if old and region[1].count(old) == 1:
                    region[1] = region[1].replace(old, new, 1)
                    break
            else:
                regions.append([old, new])
    return [r for r in regions if r[0] != r[1]]


def _region_body(path: str, regions: list[list[str]], whole: bool) -> list[str]:
    body = [f"diff --git a/{path} b/{path} (edit regions; no line numbers: the original text is not in the logs)"]
    for k, (old, new) in enumerate(regions, 1):
        hunk = list(difflib.unified_diff(old.splitlines(), new.splitlines(), n=2, lineterm=""))[2:]
        label = "whole file as written" if whole and k == 1 else f"region {k}"
        for line in hunk:
            body.append(f"@@ {label} @@" if line.startswith("@@") else line)
    return body


def _step_line(step: _Step, start: datetime | None) -> str:
    offset = _mmss(max((step.at - start).total_seconds(), 0)) if step.at and start else "--:--"
    if step.kind == "git diff":
        what = f"git diff output{'' if step.complete else ' (incomplete)'}"
    elif step.kind == "edit":
        what = f"edit ({len(step.edits or [])} replacement{'s' if len(step.edits or []) != 1 else ''})"
    else:
        what = f"write ({len((step.content or '').splitlines())} lines)"
    failed = "" if step.ok else " · FAILED (tool error; not applied)"
    return f"`{offset}` {step.agent} {what} · {session_rel(step.agent)}:L{step.line}{failed}"


def _listed(items: list[str], first: int, last: int) -> list[str]:
    if len(items) <= first + last:
        return items
    return [*items[:first], f"... {len(items) - first - last} more ...", *items[-last:]]


def _file_change(path: str, steps: list[_Step], reads: list[tuple], start: datetime | None) -> FileChange:
    ops = [s for s in steps if s.kind != "git diff" and s.ok]
    snaps = [s for s in steps if s.kind == "git diff"]
    whole = [s for s in snaps if s.complete]
    listed = _listed([_step_line(s, start) for s in steps], CHANGES_STEPS // 4, CHANGES_STEPS - CHANGES_STEPS // 4)
    last_op = max((_sort_time(s) for s in ops), default=None)
    snap = (whole or snaps)[-1] if snaps else None
    if snap is not None and (last_op is None or _sort_time(snap) >= last_op):
        cut = "" if snap.complete else "; the output is cut or clipped in the log, so hunks may be missing"
        source = (f"the last `git diff` output covering the file ({session_rel(snap.agent)}:L{snap.line}, "
                  f"`{clip(snap.command, 120)}`), newer than its last edit call{cut}")
        return FileChange(path, source, snap.diff or [], *_count(snap.diff or []), not snap.complete, listed)
    first_op = min(_sort_time(s) for s in ops) if ops else None
    base = next((text for at, line, text in reversed(reads)
                 if first_op is None or ((at or _NO_TIME), "", line) < first_op), None) if reads else None
    final = _replay(base, ops)
    stale = (f"; an older `git diff` ({session_rel(snap.agent)}:L{snap.line}) predates the last edit"
             if snap is not None else "")
    if final is not None:
        new_file = base is None
        body = _unified(path, base or "", final, new_file)
        how = ("the edit calls applied in order to the full text an agent read before the first edit"
               if not new_file else "the write and edit calls applied in order, from an empty file (the logs do not "
                                    "show whether the file existed before)")
        return FileChange(path, how + stale, body, *_count(body), new_file, listed)
    regions = _composed(ops)
    body = _region_body(path, regions, any(s.kind == "write" for s in ops))
    return FileChange(path, "the edit calls composed without the original text (the hunks show only the edited "
                            "text; counts are of the edited regions)" + stale, body, *_count(body), True, listed)


def reconstruct_changes(sessions: Mapping[str, str], start: datetime | None = None,
                        final_diff: tuple[str, str] | None = None, own_from: Mapping[str, int] | None = None
                        ) -> Changes:
    """The team's final change from the copied (already scrubbed) session files, by agent name; `final_diff` is
    `(label, text)` of the adapter's `final.diff` (see `_final_diff`), used instead when given. `start` is the
    trial's start (`summary.json` `started_at`), for the `mm:ss` offsets; without it, the earliest time in the sessions.
    `own_from` maps a fork to the first line of its own (its copied context before it is skipped)."""
    if final_diff is not None:
        name, text = final_diff
        files = [FileChange(path, f"`{name}`, written at kernel end", body, *_count(body), not complete, [])
                 for path, body, complete in diff_sections(text)]
        if not files and text.strip():
            body = split_lines(text)
            files = [FileChange("(unparsed)", f"`{name}`, not a git diff; shown raw", body, *_count(body), True, [])]
        return Changes(sorted(files, key=lambda f: f.path), [], [], name)
    steps: list[_Step] = []
    reads: dict[str, list[tuple]] = defaultdict(list)
    outside: set[str] = set()
    shell: list[tuple] = []
    for agent in _session_order(sessions):
        s, r, o, sh = _session_steps(agent, sessions[agent], (own_from or {}).get(agent, 1))
        steps += s
        outside.update(o)
        shell += [(at, agent, line, command) for at, line, command in sh]
        for path, found in r.items():
            reads[path] += found
    if start is None:
        start = min((s.at for s in steps if s.at), default=None)
    by_file: dict[str, list[_Step]] = defaultdict(list)
    for step in sorted(steps, key=_sort_time):
        by_file[step.path].append(step)
    for path in reads:
        reads[path].sort(key=lambda r: (r[0] or _NO_TIME, r[1]))
    files = [_file_change(p, by_file[p], reads.get(p, []), start) for p in sorted(by_file)]
    shell_lines = []
    for at, agent, line, command in sorted(shell, key=lambda x: (x[0] or _NO_TIME, x[1], x[2])):
        offset = _mmss(max((at - start).total_seconds(), 0)) if at and start else "--:--"
        shell_lines.append(f"`{offset}` {agent} {session_rel(agent)}:L{line} · {_quote(command, 200)}")
    return Changes(files, sorted(outside), _listed(shell_lines, 3, CHANGES_SHELL - 3), None)


def _fence(body: list[str]) -> str:
    longest = max((len(m) for line in body for m in re.findall(r"`+", line)), default=0)
    return "`" * max(3, longest + 1)


def _clip_body(body: list[str], limit: int) -> list[str]:
    """A file's diff kept under about `limit` bytes: its first and last lines around one marker line."""
    sizes = [len(line.encode("utf-8", errors="surrogateescape")) + 1 for line in body]
    if sum(sizes) <= limit:
        return body
    i = used = 0
    while i < len(body) and used + sizes[i] <= limit * 2 // 3:
        used += sizes[i]
        i += 1
    j = len(body)
    while j > i and used + sizes[j - 1] <= limit:
        j -= 1
        used += sizes[j]
    return [*body[:i], f"[... {j - i} lines cut (size cap) ...]", *body[j:]]


def _changes_summary(changes: Changes) -> str:
    added = sum(f.added for f in changes.files)
    removed = sum(f.removed for f in changes.files)
    approx = "~" if any(f.approx for f in changes.files) else ""
    n = len(changes.files)
    return f"{n} file{'s' if n != 1 else ''} · {approx}+{added} {approx}-{removed}"


def _counts_text(f: FileChange) -> str:
    approx = "~" if f.approx else ""
    return f"{approx}+{f.added} {approx}-{f.removed}"


def _short_source(f: FileChange) -> str:
    if f.source.startswith("the last `git diff`"):
        return "git diff" + ("" if not f.approx else ", clipped")
    if f.source.startswith("`"):
        return f.source.split(",")[0].strip("`")
    if f.source.startswith("the edit calls applied in order to the full"):
        return "edit calls replayed on the read text"
    if f.source.startswith("the write and edit calls"):
        return "write/edit calls, as a new file"
    return "edit calls, composed (approximate)"


def render_changes(attempt: Mapping, changes: Changes, budget: int = CHANGES_BUDGET) -> str:
    """`changes.md` of an attempt: one table row per file, then each file's steps and diff, under `budget` bytes."""
    if changes.from_final_diff:
        intro = (f"Source: {changes.from_final_diff}, the diff of the repository against the task's base commit, "
                 "written by the adapter when the kernel ended (before grading); untracked files included.")
    else:
        intro = ("Source: reconstructed from sessions (the trial recorded no final.diff): the agents' `edit` and "
                 "`write` calls and the `git diff` outputs they printed. Each file names its source. Edits made "
                 "through shell commands (sed, scripts, formatters, snapshot updates) are not seen unless a later "
                 "`git diff` output shows them; `~` marks counts that are not those of a real diff.")
    head = [f"# Final change · {attempt['task']} · {attempt['candidate']} · attempt {attempt['attempt']}",
            _changes_summary(changes), "", intro, ""]
    if changes.files:
        head += [*_table(["file", "+/-", "source"], [[f.path, _counts_text(f), _short_source(f)]
                                                      for f in changes.files]), ""]
    elif changes.from_final_diff:
        head += ["final.diff is empty: the repository was unchanged at kernel end.", ""]
    else:
        head += ["No file change was found: no successful `edit` or `write` call inside the repository and no "
                 "`git diff` output with a change.", ""]
    if changes.outside:
        head += [f"Written outside the repository (scratch, not part of the change): "
                 f"{', '.join(changes.outside)}", ""]
    if changes.shell:
        head += ["## Shell commands that may have changed files", *(f"- {s}" for s in changes.shell), ""]

    def assemble(limit: int) -> str:
        parts = list(head)
        for f in changes.files:
            body = _clip_body(f.body, limit)
            fence = _fence(body)
            parts += [f"## {f.path}", f"{_counts_text(f)} · source: {f.source}"]
            if f.steps:
                parts += ["steps:", *(f"- {s}" for s in f.steps)]
            parts += [f"{fence}diff", *body, fence, ""]
        return "\n".join(parts)

    limit = CHANGES_FILE_CLIP
    text = assemble(limit)
    while len(text.encode("utf-8", errors="surrogateescape")) > budget and limit > CHANGES_MIN_CLIP:
        limit = max(CHANGES_MIN_CLIP, limit * 2 // 3)
        text = assemble(limit)
    data = text.encode("utf-8", errors="surrogateescape")
    if len(data) > budget:
        marker = "\n[... changes.md cut at its size cap ...]\n"
        text = data[:budget - len(marker)].decode("utf-8", errors="ignore") + marker
    return text


def _final_diff(trial_dir: Path, prefixes: Mapping[str, str], warnings: list[str]) -> tuple[str, str] | None:
    """`(label, text)` of the adapter's `final.diff` (`FINAL_DIFF`), scrubbed; None when absent (normal). The label
    says when `final_diff.json` marks it truncated."""
    text = _read_trace_file(trial_dir / FINAL_DIFF, prefixes, warnings)
    if text is None:
        return None
    try:
        meta = _read_json_if(trial_dir / FINAL_DIFF_META) if not (trial_dir / FINAL_DIFF_META).is_symlink() else None
    except ValueError:
        meta = None
    caveats = []
    if not isinstance(meta, dict):
        caveats.append("final_diff.json missing, so the diff may be incomplete")
    else:
        if meta.get("truncated") is True:
            caveats.append(f"truncated by the adapter at {meta.get('max_bytes', 'its')} bytes")
        if isinstance(meta.get("gitlinks"), list) and meta["gitlinks"]:
            names = ", ".join(str(g) for g in meta["gitlinks"][:10])
            caveats.append(f"nested repositories or submodules not in the diff: {clip(names, CLIP_SHORT)}")
        if meta.get("kernel") in ("cancelled", "failed"):
            timed_out = ": the agent timed out, the tree may be mid-edit" if meta["kernel"] == "cancelled" else ""
            caveats.append(f"kernel {meta['kernel']}{timed_out}")
    return "final.diff" + (f" ({'; '.join(caveats)})" if caveats else ""), text


def _fork_starts(summary: Mapping | None, sessions: Mapping[str, str]) -> dict[str, int]:
    """For each fork, the first line of its session that is its own (the lines before are its source's copied
    context, so their edits are not replayed twice)."""
    if not isinstance(summary, Mapping):
        return {}
    try:
        parsed = _sessions_parsed(summary, sessions)
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}
    return {agent: s.own_from for agent, s in parsed.items() if s.fork_note}


def _trial_start(summary: Mapping | None) -> datetime | None:
    """The trial's start (`summary.json` `started_at`), for the `mm:ss` offsets of changes.md."""
    return _parse_time(summary.get("started_at")) if isinstance(summary, Mapping) else None


def trial_changes_section(changes: Changes) -> list[str]:
    """trial.md's short `## Final change` section: the files with their counts and a pointer to changes.md."""
    rows = [f"- {f.path} {_counts_text(f)} ({_short_source(f)})" for f in changes.files]
    if len(rows) > CHANGES_TRIAL_ROWS:
        rows = [*rows[:CHANGES_TRIAL_ROWS], f"- ... {len(rows) - CHANGES_TRIAL_ROWS} more files"]
    how = (f"source: {changes.from_final_diff}" if changes.from_final_diff
           else "source: reconstructed from sessions; shell edits may be missing")
    return ["## Final change", f"{_changes_summary(changes)} ({how}) · full diff: changes.md", *rows]


# --------------------------------------------------------------------------------------------------------------------
# trial.md (04 section 6)


def _heading(attempt: Mapping) -> str:
    return f"# {attempt['task']} · {attempt['candidate']} · attempt {attempt['attempt']}"


def _status_line(attempt: Mapping) -> str:
    return (f"stage {attempt['stage']} · **{result_label(attempt)}** · {attempt['validity']}"
            f" · end {end_label(attempt)} · ${_half_up(attempt['cost_usd'], 2)} · {_mmss(attempt['duration_sec'])}")


def render_untraced(attempt: Mapping, why: str) -> str:
    """The three-line `trial.md` of an attempt whose trace cannot be rendered: no kernel output (EP-12; 04
    decision 9), a missing file, or a trace that does not parse. `why` says which."""
    return f"{_heading(attempt)}\n{_status_line(attempt)}\n{why}; infra_reason {attempt['infra_reason'] or 'none'}.\n"


@dataclass
class _Entry:
    line: int  # 1-based line of sessions/lead.jsonl
    kind: str
    keep: bool  # a spawn, a follow-up, a user prompt or the lead's last text: never dropped (EP-23)
    text: list[str]  # the rendered lines


def _omitted(stretch: list[_Entry]) -> _Entry:
    kinds = Counter(e.kind for e in stretch)
    marker = (f"[{len(stretch)} entries omitted, sessions/lead.jsonl L{stretch[0].line}-L{stretch[-1].line}:"
              f" {kinds['bash']} commands, {kinds['tools']} tool runs, {kinds['text'] + kinds['thinking']} texts]")
    return _Entry(stretch[0].line, "omitted", False, [marker])


def _middle_drop(entries: list[_Entry], head: int = TIMELINE_HEAD, tail: int = TIMELINE_TAIL) -> list[_Entry]:
    """EP-23 (D12): drop every entry between the first `head` and the last `tail` (100 each) except spawns,
    follow-ups, user prompts and the lead's last text; one marker line takes the place of each dropped stretch."""
    middle = entries[head:len(entries) - tail]
    kept, stretch = entries[:head], []
    for entry in middle:
        if entry.keep:
            if stretch:
                kept.append(_omitted(stretch))
                stretch = []
            kept.append(entry)
        else:
            stretch.append(entry)
    if stretch:
        kept.append(_omitted(stretch))
    return kept + entries[max(head, len(entries) - tail):]


LEAD = "lead"
SUBAGENT = re.compile(r"sub-([0-9]+)")
TEAM_TOOLS = ("spawn_subagent", "message_subagent")
CLIP_TEXT = 300  # the lead's reasoning and messages in the timeline
CLIP_TASK = 400  # a spawn task or follow-up message
CLIP_RESULT = 300  # the first lines of a subagent's report, as the lead received it
CLIP_COMMAND = 200  # a bash command
CLIP_TABLE_TASK = 160  # the first task in the delegation table
RESULT_LINES = 3
SUB_COMMANDS = 20  # commands listed per subagent (first 5, last 15 when there are more)
SUB_COMMANDS_SMALL = 6  # the same once the trial.md budget squeezes the subagent sections
_SUB_HEADER = re.compile(r"^subagent (sub-[0-9]+) \(([^)]*)\) (finished|failed|was stopped)")
_REFUSED = re.compile(r"^Refused \(([a-z_]+)\)")
_EXIT = re.compile(r"Command exited with code (-?[0-9]+)\s*$")


@dataclass
class _Call:
    """One tool call of a session and its result."""

    line: int  # 1-based line of the assistant message that makes the call
    at: datetime | None
    name: str
    args: Mapping
    result: str | None = None  # None: no result was recorded (the trial stopped first)
    error: bool = False


@dataclass
class _Item:
    """One step of a session, in order: a user prompt, an assistant text or thinking, or a tool call."""

    line: int
    at: datetime | None
    kind: str  # "user" | "text" | "thinking" | "call"
    text: str = ""
    call: _Call | None = None


@dataclass
class _Session:
    items: list[_Item]
    lines: int
    own_from: int  # the first line that is the agent's own (a fork's copied context comes before it)
    fork_note: str = ""


def _message_text(content: object, kind: str = "text") -> str:
    if isinstance(content, str):
        return content if kind == "text" else ""
    key = "thinking" if kind == "thinking" else "text"
    return "\n".join(c[key] for c in content or [] if isinstance(c, dict) and c.get("type") == kind
                     and isinstance(c.get(key), str))


def _entry_ids(text: str) -> set[str]:
    ids = set()
    for raw in split_lines(text):
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("id"), str) and obj.get("type") != "session":
            ids.add(obj["id"])
    return ids


def _parse_session(text: str, copied: set[str] | None = None) -> _Session:
    """The steps of one session file. With `copied` (the entry ids of the session a fork was made from), the
    leading entries whose ids are in it are the fork's copied context: they are skipped and `own_from` says where
    the fork's own lines start."""
    raw_lines = split_lines(text)
    items: list[_Item] = []
    calls: dict[str, _Call] = {}
    own_from, in_prefix = 1, copied is not None
    for n, raw in enumerate(raw_lines, 1):
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if in_prefix:
            if obj.get("type") == "session" or obj.get("id") in copied:
                own_from = n + 1
                continue
            in_prefix = False
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else None
        if msg is None:
            continue
        at = _parse_time(obj.get("timestamp"))
        role, content = msg.get("role"), msg.get("content")
        if role == "user":
            items.append(_Item(n, at, "user", _message_text(content)))
        elif role == "assistant":
            thinking, said = _message_text(content, "thinking"), _message_text(content)
            if thinking.strip():
                items.append(_Item(n, at, "thinking", thinking))
            if said.strip():
                items.append(_Item(n, at, "text", said))
            for part in content if isinstance(content, list) else []:
                if isinstance(part, dict) and part.get("type") == "toolCall":
                    args = part.get("arguments") if isinstance(part.get("arguments"), dict) else {}
                    call = _Call(n, at, str(part.get("name")), args)
                    if isinstance(part.get("id"), str):
                        calls[part["id"]] = call
                    items.append(_Item(n, at, "call", call=call))
        elif role == "toolResult" and msg.get("toolCallId") in calls:
            call = calls[msg["toolCallId"]]
            call.result, call.error = _result_text(msg), bool(msg.get("isError"))
    return _Session(items, len(raw_lines), own_from)


def _sessions_parsed(summary: Mapping, sessions: Mapping[str, str]) -> dict[str, _Session]:
    """Every copied session, parsed; a fork's copied context (from `summary.json` `lead.subagents[].fork_of`) is
    marked, so its commands and edits are counted once, for the agent that made them."""
    forks = {s.get("name"): s.get("fork_of") for s in _lead(summary).get("subagents", []) if isinstance(s, Mapping)}
    parsed: dict[str, _Session] = {}
    for agent in _session_order(sessions):
        source = forks.get(agent)
        if isinstance(source, str) and source in sessions:
            parsed[agent] = _parse_session(sessions[agent], _entry_ids(sessions[source]))
            if parsed[agent].own_from > 2:
                parsed[agent].fork_note = (f"fork of {source}: L1-L{parsed[agent].own_from - 1} are its copied "
                                           f"context")
        else:
            parsed[agent] = _parse_session(sessions[agent])
    return parsed


def _lead(summary: Mapping) -> Mapping:
    lead = summary.get("lead")
    return lead if isinstance(lead, Mapping) else {}


def _subagents(summary: Mapping) -> list[Mapping]:
    subs = _lead(summary).get("subagents")
    return [s for s in subs if isinstance(s, Mapping)] if isinstance(subs, list) else []


def _bash_status(call: _Call) -> str:
    if call.result is None:
        return "no result"
    if not call.error:
        return "exit 0"
    tail = call.result.rstrip()
    m = _EXIT.search(tail)
    if m:
        return f"exit {m.group(1)}"
    if "Command timed out after" in tail[-200:]:
        return "timed out"
    if tail.endswith("Command aborted"):
        return "aborted"
    return "error"


def _command_line(call: _Call) -> str:
    command = str(call.args.get("command", ""))
    test = " · [test]" if behaviour.TEST_COMMAND.search(command) else ""
    return f"`$ {_cell(clip(command, CLIP_COMMAND))}` · {_bash_status(call)}{test}"


def _report_head(result: str) -> str:
    """The first lines of a subagent's report as the lead received it, without the `subagent ... finished:` line."""
    lines = [line for line in re.split(r"\r\n|\r|\n", result) if line.strip()]
    if lines and _SUB_HEADER.match(lines[0]):
        lines = lines[1:]
    head = " / ".join(lines[:RESULT_LINES]) + (f" / ... ({len(lines) - RESULT_LINES} more lines)"
                                              if len(lines) > RESULT_LINES else "")
    return _quote(head or "(no text)", CLIP_RESULT)


def _team_outcome(call: _Call) -> tuple[str | None, str]:
    """(subagent name or None, outcome word) of a spawn or follow-up call: `done`, `failed`, `stopped`, `refused
    (<cap>)`, `error` (refused before any subagent ran: an unknown role or name, an empty task) or `no result`."""
    if call.result is None:
        return None, "no result"
    first = call.result.lstrip().split("\n", 1)[0]
    m = _SUB_HEADER.match(first)
    if m:
        return m.group(1), {"finished": "done", "failed": "failed", "was stopped": "stopped"}[m.group(3)]
    r = _REFUSED.match(first)
    if r:
        return None, f"refused ({r.group(1)})"
    return None, "error" if call.error else "done"


def _offset(at: datetime | None, start: datetime | None) -> str:
    return _mmss(max((at - start).total_seconds(), 0)) if at and start else "--:--"


def _other_tools(calls: list[_Call]) -> str:
    counts = Counter(c.name for c in calls)
    edited = list(dict.fromkeys(str(c.args.get("path")) for c in calls
                                if c.name in ("edit", "write") and isinstance(c.args.get("path"), str)))
    failed = sum(1 for c in calls if c.error)
    text = "tools: " + ", ".join(f"{name} {n}" for name, n in sorted(counts.items()))
    if edited:
        text += f" · edited: {clip(', '.join(edited), CLIP_SHORT)}"
    if failed:
        text += f" · {failed} failed"
    return text


def _lead_timeline(session: _Session, start: datetime | None) -> list[_Entry]:
    """The lead's steps: its reasoning and messages (clipped), each spawn and follow-up with its task and the first
    lines of the report, each bash command with its exit and a test marker; runs of other tool calls (read, edit,
    grep, ...) are one line each. Spawns, follow-ups and the lead's last text are never dropped."""
    entries: list[_Entry] = []
    pending: list[_Call] = []
    last_text = max((i for i, it in enumerate(session.items) if it.kind == "text"), default=-1)

    def flush() -> None:
        if pending:
            first, last = pending[0].line, pending[-1].line
            where = f"L{first}" if first == last else f"L{first}-L{last}"
            entries.append(_Entry(first, "tools", False,
                                  [f"`{where}` {_offset(pending[0].at, start)} {_other_tools(pending)}"]))
            pending.clear()

    for i, it in enumerate(session.items):
        if it.kind == "call" and it.call is not None and it.call.name not in (*TEAM_TOOLS, "bash"):
            pending.append(it.call)
            continue
        flush()
        head = f"`L{it.line}` {_offset(it.at, start)}"
        if it.kind == "user":
            entries.append(_Entry(it.line, "user", True, [f"{head} USER {_quote(it.text, CLIP_TEXT)}"]))
        elif it.kind in ("text", "thinking"):
            label = "SAYS" if it.kind == "text" else "THINKS"
            final = i == last_text
            entries.append(_Entry(it.line, it.kind, final,
                                  [f"{head} {'**FINAL** ' if final else ''}{label} "
                                   f"{_quote(it.text, CLIP_POST if final else CLIP_TEXT)}"]))
        elif it.call.name == "bash":
            entries.append(_Entry(it.line, "bash", False, [f"{head} {_command_line(it.call)}"]))
        else:
            call = it.call
            name, outcome = _team_outcome(call)
            if call.name == "spawn_subagent":
                how = [str(call.args.get("role") or "general")]
                if call.args.get("fork"):
                    how.append(f"fork of {call.args['fork']}")
                what = f"**SPAWN** {name or '-'} ({', '.join(how)}) · task: {_quote(str(call.args.get('task', '')), CLIP_TASK)}"
            else:
                what = (f"**FOLLOW-UP** {call.args.get('name', '-')} · message: "
                        f"{_quote(str(call.args.get('message', '')), CLIP_TASK)}")
            body = _report_head(call.result) if call.result is not None else "-"
            entries.append(_Entry(it.line, "team", True, [f"{head} {what}", f"  -> {outcome}: {body}"]))
    flush()
    return entries


def _own_items(session: _Session) -> list[_Item]:
    return [it for it in session.items if it.line >= session.own_from]


def _edited(items: Iterable[_Item]) -> list[str]:
    """The paths of the successful write and edit calls, in first-edit order, with their call counts."""
    counts: Counter = Counter()
    order: list[str] = []
    for it in items:
        c = it.call
        if it.kind == "call" and c is not None and c.name in ("edit", "write") and not c.error \
                and isinstance(c.args.get("path"), str):
            if c.args["path"] not in counts:
                order.append(c.args["path"])
            counts[c.args["path"]] += 1
    return [f"{p} ({counts[p]})" if counts[p] > 1 else p for p in order]


def _bash_calls(items: Iterable[_Item]) -> list[_Call]:
    return [it.call for it in items if it.kind == "call" and it.call is not None and it.call.name == "bash"]


def _tests(calls: Iterable[_Call]) -> int:
    return sum(1 for c in calls if behaviour.TEST_COMMAND.search(str(c.args.get("command", ""))))


def _delegation(summary: Mapping, parsed: Mapping[str, _Session]) -> list[str]:
    rows = []
    for s in _subagents(summary):
        name = str(s.get("name"))
        session = parsed.get(name)
        own = _own_items(session) if session else []
        bash = _bash_calls(own)
        first = next((it.text for it in own if it.kind == "user"), None)
        rows.append([name, s.get("role") or "general", s.get("fork_of") or "-", s.get("tasks", "-"),
                     s.get("status", "-"), _half_up(s.get("cost_usd") or 0, 4), len(bash), _tests(bash),
                     len(_edited(own)), clip(first, CLIP_TABLE_TASK) if first is not None else "-"])
    if not rows:
        return ["No subagent was started: the lead worked alone."]
    return _table(["subagent", "role", "fork_of", "tasks", "status", "cost_usd", "bash", "tests", "files edited",
                   "first task"], rows)


def _subagent_section(name: str, record: Mapping | None, session: _Session, small: bool) -> list[str]:
    own = _own_items(session)
    bash = _bash_calls(own)
    rec = record or {}
    how = f"fork of {rec['fork_of']}" if rec.get("fork_of") else "fresh"
    out = [f"### {name} · {rec.get('role') or 'general'} · {how} · tasks {rec.get('tasks', '-')} · "
           f"{rec.get('status', '-')} · ${_half_up(rec.get('cost_usd') or 0, 4)} · {session_rel(name)} "
           f"({session.lines} lines)"]
    if session.fork_note:
        out.append(f"({session.fork_note})")
    prompts = [i for i, it in enumerate(own) if it.kind == "user"]
    for k, i in enumerate(prompts):
        end = prompts[k + 1] if k + 1 < len(prompts) else len(own)
        report = next((it for it in reversed(own[i:end]) if it.kind == "text"), None)
        out.append(f"- {'task' if k == 0 else 'follow-up'} `L{own[i].line}`: {_quote(own[i].text, CLIP_TASK)}")
        out.append(f"  report `L{report.line}`: {_quote(report.text, CLIP_LONG)}" if report else "  report: none")
    keep = SUB_COMMANDS_SMALL if small else SUB_COMMANDS
    lines = [f"  - `L{c.line}` {_command_line(c)}" for c in bash]
    out.append(f"- commands: {len(bash)} (test runs {_tests(bash)})")
    out += _listed(lines, keep // 4, keep - keep // 4)
    edited = _edited(own)
    out.append(f"- files edited (write/edit calls): {clip(', '.join(edited), CLIP_LONG) if edited else 'none'}")
    return out


def _lead_signals(attempt: Mapping, summary: Mapping, parsed: Mapping[str, _Session]) -> str:
    lead = _lead(summary)
    subs = _subagents(summary)
    status = Counter(str(s.get("status")) for s in subs)
    team_calls = [it.call for it in parsed[LEAD].items if it.kind == "call" and it.call is not None
                  and it.call.name in TEAM_TOOLS] if LEAD in parsed else []
    refused = sum(1 for c in team_calls if _team_outcome(c)[1].startswith(("refused", "error")))
    lead_bash = _bash_calls(parsed[LEAD].items) if LEAD in parsed else []
    sub_bash = [c for a, s in parsed.items() if SUBAGENT.fullmatch(a) for c in _bash_calls(_own_items(s))]
    sub_cost = sum(_exact(s.get("cost_usd")) for s in subs)
    errors = len(summary.get("errors") or []) + sum(len(a.get("errors") or []) for a in summary.get("agents") or []
                                                    if isinstance(a, Mapping))
    return " · ".join([
        f"result {result_label(attempt)}", f"valid {str(summary.get('valid')).lower()} ({summary.get('validity')})",
        f"end {end_label(attempt)}", f"cost ${_half_up(attempt['cost_usd'], 2)} (subagents ${_half_up(sub_cost, 2)})",
        f"spawns {lead.get('spawns', len(subs))} (fresh {sum(1 for s in subs if not s.get('fork_of'))},"
        f" forks {sum(1 for s in subs if s.get('fork_of'))})",
        f"follow-ups {lead.get('messages', 0)}", f"refused team calls {refused}",
        f"subagents done {status['done']}, failed {status['failed']}, stopped {status['stopped']}",
        f"caps {lead.get('max_subagents', '-')} total, {lead.get('max_live', '-')} live",
        f"bash lead {len(lead_bash)}, subagents {len(sub_bash)}",
        f"test runs lead {_tests(lead_bash)}, subagents {_tests(sub_bash)}",
        f"llm calls {summary.get('llm_calls', '-')}", f"kernel errors {errors}",
    ])


def _session_order(agents: Iterable[str]) -> list[str]:
    """The lead first, then the subagents in spawn order (sub-2 before sub-10), then any other agent."""
    def key(a: str) -> tuple:
        m = SUBAGENT.fullmatch(a)
        return (0, 0, "") if a == LEAD else (1, int(m.group(1)), "") if m else (2, 0, a)
    return sorted(agents, key=key)


def render_trial(attempt: Mapping, forum_jsonl: str | None, summary: Mapping, sessions: Mapping[str, str],
                 changes: Changes | None = None, extra: Extra | None = None) -> str:
    """`trial.md` of a lead-mode trial from the content of `attempt.json`, the copied `summary.json` and the copied
    session files by agent name; with `changes` (written to changes.md beside it), a short `## Final change`
    section before `## Files`; with `extra`, the `## Test result` section after the status line. `forum_jsonl` is
    not read (lead mode writes no rule trace; the parameter keeps the rules Evolver's signature). Sections: Signals, Delegation, Lead timeline, Subagents, End, Final change, Files.
    A summary of another mode raises `TraceSchemaError`. Same inputs, same bytes (EP-18)."""
    if summary.get("mode") != "lead" or not isinstance(summary.get("lead"), Mapping):
        raise TraceSchemaError("render_trial renders lead-mode traces only (summary.json mode lead with a lead member)")
    parsed = _sessions_parsed(summary, sessions)
    start = _parse_time(summary.get("started_at"))
    if start is None:
        start = min((it.at for s in parsed.values() for it in s.items if it.at), default=None)
    status = f"{_status_line(attempt)} · mode lead · rulebook {(summary.get('rulebook') or {}).get('name', '-')}"
    files = " · ".join(["summary.json", *(f"{session_rel(a)} ({parsed[a].lines} lines)" for a in parsed),
                        *(["changes.md"] if changes is not None else []),
                        *([grading.TESTS_MD] if extra else [])])
    folder = f"evidence/candidates/{attempt['candidate']}/tasks/{attempt['task']}/attempt-{attempt['attempt']}"
    records = {str(s.get("name")): s for s in _subagents(summary)}
    not_done = [f"{n} ({s.get('status')})" for n, s in records.items() if s.get("status") != "done"]
    errors = [str(e) for e in summary.get("errors") or []]
    end_json = json.dumps({k: attempt[k] for k in ("end_reason", "validity", "cost_usd", "duration_sec", "pass")},
                          separators=(",", ":"))
    timeline = _lead_timeline(parsed[LEAD], start) if LEAD in parsed else []
    subs = [a for a in parsed if a != LEAD]

    def assemble(entries: list[_Entry], small: bool, reduced: str) -> str:
        sub_lines = [line for a in subs for line in (*_subagent_section(a, records.get(a), parsed[a], small), "")]
        return "\n".join([
            _heading(attempt), status + (f" · reduced: {reduced}" if reduced else ""), "",
            *([*extra.test_section, ""] if extra else []),
            "## Signals", _lead_signals(attempt, summary, parsed), "",
            "## Delegation", *_delegation(summary, parsed), "",
            "## Lead timeline",
            *([line for entry in entries for line in entry.text] or ["No lead session was copied."]), "",
            "## Subagents", *(sub_lines or ["None.", ""]),
            "## End",
            f"end reason {end_label(attempt)} · subagents not done: {', '.join(not_done) or 'none'}"
            f" · kernel errors: {_quote(clip('; '.join(errors), CLIP_LONG)) if errors else 'none'}",
            f"**END** {end_json}", "",
            *([*trial_changes_section(changes), ""] if changes is not None else []),
            "## Files", files,
            f"Full session: python3 render_session.py {folder}/sessions/<agent>/<agent>.jsonl", ""])

    text = assemble(timeline, False, "")
    if len(text.encode("utf-8")) <= TRIAL_MD_BUDGET:
        return text
    for keep in (TIMELINE_HEAD, TIMELINE_HEAD // 2, TIMELINE_HEAD // 4):  # the first and last 100, then 50, then 25
        text = assemble(_middle_drop(timeline, keep, keep), False, "middle")
        if len(text.encode("utf-8")) <= TRIAL_MD_BUDGET:
            return text
    text = assemble(_middle_drop(timeline, TIMELINE_HEAD // 4, TIMELINE_HEAD // 4), True, "middle,commands")
    if len(text.encode("utf-8")) <= TRIAL_MD_BUDGET:
        return text
    return text.replace(" · reduced: middle,commands\n", " · reduced: middle,commands,over\n", 1)


# --------------------------------------------------------------------------------------------------------------------
# Reading the archive


@dataclass(frozen=True)
class Attempt:
    """One finished attempt folder and its `attempt.json`."""

    folder: Path
    data: Mapping

    @property
    def traced(self) -> bool:
        """04 section 7.3, lead mode: the folder holds `summary.json` and `sessions/` (no `forum.jsonl` needed)."""
        return (self.folder / "summary.json").is_file() and (self.folder / "sessions").is_dir()

    def summary(self) -> dict:
        return load_summary((self.folder / "summary.json").read_text(encoding="utf-8"))

    def profile(self) -> dict:
        """The trial's behaviour at a glance (`behaviour.profile`: spawns, roles, forks, follow-ups, bash and test
        commands by agent), read from the copied `summary.json` and `sessions/<agent>/<agent>.jsonl`."""
        return _profile(self.folder)

    def events(self) -> list[dict]:
        """The events of a `forum.jsonl`, when an old attempt has one; [] for a lead trace (it has none)."""
        events = []
        path = self.folder / "forum.jsonl"
        if not path.is_file():
            return events
        for line in split_lines(path.read_bytes().decode("utf-8", errors="replace")):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and isinstance(event.get("kind"), str):
                events.append(event)
        return events


def read_attempts(candidate_dir: Path) -> list[Attempt]:
    """Every finished attempt of a candidate, sorted by task, then attempt number (`attempt-N.tmp` is unfinished)."""
    found = []
    for task in _listdir(candidate_dir / "tasks"):
        for name in _listdir(candidate_dir / "tasks" / task):
            m = ATTEMPT_DIR.fullmatch(name)
            if m:
                folder = candidate_dir / "tasks" / task / name
                found.append((task, int(m.group(1)), Attempt(folder, _read_json(folder / "attempt.json"))))
    return [a for _, _, a in sorted(found, key=lambda x: (x[0], x[1]))]


def _candidate_ids(run_dir: Path) -> list[str]:
    return [c for c in _listdir(run_dir / "candidates") if CANDIDATE_ID.fullmatch(c)]


def _evolve(run_dir: Path) -> Mapping:
    """`state.json` `dataset`: the EVOLVE split `{ name, hash, tasks[] }` (02 section 5.2)."""
    return _read_json(run_dir / "state.json")["dataset"]


def _by_task(attempts: Iterable[Attempt]) -> dict[str, list[Attempt]]:
    grouped: dict[str, list[Attempt]] = defaultdict(list)
    for a in attempts:
        grouped[a.data["task"]].append(a)
    return grouped


def _stage2_total(attempts: Iterable[Attempt]) -> int | None:
    """Passes of the candidate's own stage 2 pass (stage `full`, `for_candidate` null); None without one."""
    full = [a for a in attempts if a.data["stage"] == "full" and a.data["for_candidate"] is None]
    return sum(1 for a in full if a.data["pass"]) if full else None


class Score(NamedTuple):
    """A version score of SC-2 as `select.score` computes it; `provisional` marks it with `*`."""

    value: Fraction
    provisional: bool = False

    def __str__(self) -> str:
        return _half_up(self.value, 2) + ("*" if self.provisional else "")


def _score_text(score: Score | None, attempts: Iterable[Attempt]) -> str:
    if score is not None:
        return f"score {score}"
    total = _stage2_total(attempts)
    return f"stage 2 total {'-' if total is None else total}"


# --------------------------------------------------------------------------------------------------------------------
# tasks/index.md, history.md, task_classes.json, the rule-activity table


def _token(a: Mapping) -> str:
    letter = {"INFRA": "I", "RULE_ERROR": "E", "PASS": "P", "FAIL": "F"}[result_label(a)]
    return STAGE_LETTERS[a["stage"]] + letter


def _roles(task: str, meta: Mapping, plan: Mapping | None, decision: Mapping | None) -> str:
    roles = []
    if plan and task in plan["treatment_tasks"]:
        roles.append("treatment")
    if (meta.get("canary") or {}).get("preservation_task") == task:
        roles.append("preservation")
    if decision and task in decision.get("fixes", []):
        roles.append("fix")
    if decision and task in decision.get("lost", []):
        roles.append("lost")
    return ", ".join(roles)


def _plan(cdir: Path) -> dict | None:
    """A candidate's `check_plan.json` when it is an object with a list of treatment tasks; None when it is absent
    or broken (stage 0 rejects such a plan, G0.1 and G0.8, and the evidence of the round must still be written)."""
    plan = _json_or_none(cdir / "check_plan.json")
    if not isinstance(plan, dict) or not isinstance(plan.get("treatment_tasks"), list):
        return None
    return plan


def write_index(run_dir: Path, cid: str, classes: Mapping[str, str], score: Score | None) -> Path:
    """`candidates/<cid>/tasks/index.md` (02 section 5.9; EP-26, EP-27), rebuilt from the candidate's attempt files.

    `classes` maps every EVOLVE task to this version's class with `never` pooled over the lineage (CLS-6), as
    `select.classes` returns it; `score` is the candidate's SC-2 score, or None when it was never flagged (the first
    line then gives its stage 2 total). Call it after every collection and at RECORD.
    """
    cdir = run_dir / "candidates" / cid
    meta = _read_json(cdir / "meta.json")
    plan = _plan(cdir)
    decision = _read_json_if(cdir / "decision.json")
    snapshot = {t: cls for cls in CLASSES for t in (meta.get("s_snapshot") or {}).get(cls, [])}
    attempts = read_attempts(cdir)
    grouped = _by_task(attempts)
    tasks = sorted(_evolve(run_dir)["tasks"])
    rows = []
    for task in tasks:
        mine = [a.data for a in grouped.get(task, [])]
        scored = [a for a in mine if a["scored"]]
        link = f"[{task}]({task}/task.md)" if (cdir / "tasks" / task / "task.md").is_file() else task
        rows.append([link, classes[task], snapshot.get(task, "-") if meta.get("parent") else "-",
                     f"{len(scored)}/{len(mine)}", sum(1 for a in scored if a["pass"]),
                     " ".join(_token(a) for a in mine) or "-",
                     _half_up(sum(_exact(a["cost_usd"]) for a in mine), 2),
                     ", ".join(end_label(a) for a in mine) or "-", _roles(task, meta, plan, decision)])
    counts = Counter(classes[t] for t in tasks)
    totals = " · ".join(f"{cls} {counts[cls]}" for cls in ("always", "never", "flaky", "unknown"))
    header = ["task", "class", "parent_class", "attempts", "passed", "results", "cost_usd", "end_reasons", "role"]
    text = "\n".join([f"{totals} · {_score_text(score, attempts)}", "", *_table(header, rows)]) + "\n"
    path = cdir / "tasks" / "index.md"
    _write_atomic(path, text)
    return path


def write_history(run_dir: Path) -> Path:
    """`<run>/history.md` (02 section 5.8): one row per attempt of every candidate, by candidate, task, attempt."""
    rows = []
    for cid in _candidate_ids(run_dir):
        meta = _read_json(run_dir / "candidates" / cid / "meta.json")
        for a in read_attempts(run_dir / "candidates" / cid):
            d = a.data
            rows.append([cid, meta["version_name"], meta.get("parent") or "-", d["task"], d["attempt"], d["stage"],
                         result_label(d), _half_up(d["cost_usd"], 2),
                         "-" if d["duration_sec"] is None else _half_up(d["duration_sec"], 0), end_label(d)])
    header = ["candidate", "version", "parent", "task", "attempt", "stage", "result", "cost_usd", "sec", "end_reason"]
    path = run_dir / "history.md"
    _write_atomic(path, "\n".join(_table(header, rows)) + "\n")
    return path


def _passes(attempts: Iterable[Attempt], by_attempt: bool = False) -> list[tuple[str, list[Attempt]]]:
    """Attempts grouped by pass: by `evaluate.sh` call (`source.out`), in the calls' natural order (noise-1 ...
    noise-n); with `by_attempt` (the task classes record) also by attempt index within a call of `--attempts N` (an
    explore run's base passes as one call), labelled `<out> attempt <k>`; a call of one attempt keeps its `<out>`."""
    calls: dict[tuple[str, int], list[Attempt]] = defaultdict(list)
    for a in attempts:
        calls[(a.data["source"]["out"], int(a.data["source"].get("attempt_index") or 1) if by_attempt else 1)].append(a)
    multi = {out for out, k in calls if k > 1}
    return [(f"{out} attempt {k}" if out in multi else out, calls[(out, k)])
            for out, k in sorted(calls, key=lambda key: (_natural_key(key[0]), key[1]))]


def _decisions(summaries: Iterable[Mapping]) -> Counter:
    """(rule, hook, effect) -> sum of `by_hook` counts over the summaries; refuse, defer, notify and route only. A
    lead summary has no `rules`, so it adds nothing (kept for callers that still sum rule decisions)."""
    total: Counter = Counter()
    for summary in summaries:
        for rule, stats in (summary.get("rules") or {}).items():
            for hook, counts in stats["by_hook"].items():
                total.update({(rule, hook, e): counts[e] for e in EFFECTS if counts[e]})
    return total


def _profile(folder: Path) -> dict:
    """`behaviour.profile` of an attempt (or trial) folder, plus the failed or stopped subagents of its summary."""
    prof = behaviour.profile(folder)
    prof["unfinished"] = sum(1 for s in behaviour.subagents(folder) if s.get("status") in ("failed", "stopped"))
    return prof


# The behaviour metrics of the tables, in order: (name, how to read it from a profile). Role rows follow.
BEHAVIOUR_METRICS: tuple[tuple[str, object], ...] = (
    ("spawns", lambda p: p["spawns"]),
    ("fresh spawns", lambda p: p["spawns"] - p["forks"]),
    ("forks", lambda p: p["forks"]),
    ("follow-ups", lambda p: p["messages"]),
    ("lead bash", lambda p: p["commands"].get("lead", {}).get("bash", 0)),
    ("subagent bash", lambda p: sum(c["bash"] for a, c in p["commands"].items() if a != "lead")),
    ("lead test runs", lambda p: p["commands"].get("lead", {}).get("tests", 0)),
    ("subagent test runs", lambda p: sum(c["tests"] for a, c in p["commands"].items() if a != "lead")),
    ("failed or stopped subagents", lambda p: p["unfinished"]),
)


def behaviour_counts(prof: Mapping) -> dict[str, int]:
    """One profile as `{metric: count}`: the fixed metrics, then `spawns role=<role>` per role spawned."""
    counts = {name: int(read(prof)) for name, read in BEHAVIOUR_METRICS}
    counts.update({f"spawns role={role}": n for role, n in sorted(prof["by_role"].items())})
    return counts


def _metric_order(keys: Iterable[str]) -> list[str]:
    fixed = [name for name, _ in BEHAVIOUR_METRICS]
    return fixed + sorted(k for k in set(keys) if k not in fixed)


def _pattern_char(a: Mapping | None) -> str:
    if a is None or not a["scored"]:
        return "-"
    return "E" if a["validity"] == "rule_invalid" else "1" if a["pass"] else "0"


def write_task_classes(run_dir: Path, classes: Mapping[str, str], health: Mapping, *,
                       by_attempt: bool = False) -> Path:
    """`<run>/task_classes.json` (02 section 5.10) from `c000`'s noise attempts, written once when the noise run
    completes. `classes` maps every EVOLVE task to its class from the noise run (CLS-4, from `select.classes`);
    `health` is the `{ checks[], passed }` block of 05 XP-13. `behaviour` sums the behaviour counts of the traced
    noise attempts (`behaviour_counts`; lead mode has no rule decisions). A second call with the same inputs leaves
    the file as it is; with different inputs it raises: the record is never updated. `by_attempt` (explore runs,
    whose base is one call of `--attempts N`): each attempt index of a call is a pass of its own."""
    meta = _read_json(run_dir / "candidates" / "c000" / "meta.json")
    state = _read_json(run_dir / "state.json")
    tasks = state["dataset"]["tasks"]
    noise = [a for a in read_attempts(run_dir / "candidates" / "c000") if a.data["stage"] == "noise"]
    passes = [{a.data["task"]: a.data for a in group} for _, group in _passes(noise, by_attempt)]
    trials = [a.data for a in noise]
    totals = [sum(1 for a in p.values() if a["pass"]) for p in passes]
    patterns = {t: "".join(_pattern_char(p.get(t)) for p in passes) for t in tasks}
    costs = [_exact(a["cost_usd"]) for a in trials]
    durations = [_exact(a["duration_sec"]) for a in trials if a["duration_sec"] is not None]
    validity = Counter(a["validity"] for a in trials)
    traced = [a for a in noise if a.traced]
    summed: Counter = Counter()
    for a in traced:
        summed.update(behaviour_counts(a.profile()))
    record = {
        "schema_version": 1, "version": meta["version_name"], "version_sha256": meta["version_sha256"],
        "kernel_sha256": state["kernel_sha256"], "dataset": f"{state['dataset']['name']}@{state['dataset']['hash']}",
        "passes": len(passes), "totals": totals,
        "mean": float(Fraction(sum(totals), len(totals))) if totals else None,
        "sd": statistics.stdev(totals) if len(totals) > 1 else None,
        "tasks": {t: {"class": classes[t], "scored": sum(1 for c in patterns[t] if c != "-"),
                      "passed": patterns[t].count("1"), "pattern": patterns[t]} for t in sorted(tasks)},
        "counts": {cls: sum(1 for t in tasks if classes[t] == cls) for cls in ("always", "never", "flaky", "unknown")},
        "flipped": sum(1 for p in patterns.values() if "1" in p and ("0" in p or "E" in p)),
        "validity": {v: validity[v] for v in ("valid", "rule_invalid", "infra_invalid")},
        "infra_rate_per_pass": [float(Fraction(sum(1 for a in p.values() if not a["scored"]), len(p))) for p in passes],
        "cost_usd": {"total": float(sum(costs)), "per_trial_mean": float(sum(costs) / len(costs)) if costs else None,
                     "per_trial_max": float(max(costs)) if costs else None},
        "duration_sec": {"per_trial_mean": float(sum(durations) / len(durations)) if durations else None,
                         "per_trial_max": float(max(durations)) if durations else None},
        "end_reasons": dict(sorted(Counter(end_label(a) for a in trials).items())),
        "behaviour": {"traced": len(traced), "totals": {k: summed[k] for k in _metric_order(summed)}},
        "health": health,
    }
    path = run_dir / "task_classes.json"
    text = _json_text(record)
    if path.exists():
        if path.read_text(encoding="utf-8") != text:
            raise FileExistsError(f"{path} is written once and never updated (02 section 5.10)")
        return path
    _write_atomic(path, text)
    return path


def write_behaviour_activity(run_dir: Path, cid: str, dest: Path, stage: str | None = None) -> Path:
    """The behaviour-activity table of a version (the counterpart of WE3.6's rule-activity table; 05 XP-12): one
    row per behaviour metric (`behaviour_counts`), one column per pass (an `evaluate.sh` call, `source.out`) and the
    total; sums over the candidate's traced attempts, of one stage if given (the hand-over of the noise run uses
    `stage="noise"`)."""
    cdir = run_dir / "candidates" / cid
    meta = _read_json(cdir / "meta.json")
    attempts = [a for a in read_attempts(cdir) if a.traced and (stage is None or a.data["stage"] == stage)]
    passes = []
    for out, group in _passes(attempts):
        counts: Counter = Counter()
        for a in group:
            counts.update(behaviour_counts(a.profile()))
        passes.append((out, counts))
    total = sum((counts for _, counts in passes), Counter())
    keys = _metric_order(total) if attempts else []
    rows = [[key, *(counts[key] for _, counts in passes), total[key]] for key in keys]
    header = ["behaviour", *(out for out, _ in passes), "total"]
    scope = f"stage {stage}" if stage else "all stages"
    text = "\n".join([
        f"# Behaviour activity of {cid} ({meta['version_name']})", "",
        f"Sums over {len(attempts)} traced attempts ({scope}) of the counts read from `summary.json` `lead` and the "
        "session files (`loop/behaviour.py`); one column per `evaluate.sh` call.", "", *_table(header, rows)]) + "\n"
    _write_atomic(dest, text)
    return dest


write_rule_activity = write_behaviour_activity  # the rules Evolver's name, kept for its callers


# --------------------------------------------------------------------------------------------------------------------
# Failure digest and candidates table (04 sections 7.3, 7.4)


def _mean(total: int, n: int) -> str:
    return _half_up(Fraction(total, n), 1) if n else "-"


TABLE_A_METRICS = ("spawns", "forks", "follow-ups", "lead bash", "subagent bash", "lead test runs",
                   "subagent test runs", "failed or stopped subagents")
TABLE_A_LABELS = ("spawns", "forks", "follow_ups", "lead_bash", "sub_bash", "lead_tests", "sub_tests", "unfinished")


def failure_digest(run_dir: Path, parent_id: str, classes: Mapping[str, str]) -> str:
    """How the parent fails, in counts only, from its attempt folders (04 section 7.3; EP-28): A, per task, the
    behaviour means per traced attempt; B, each behaviour metric in failed against passed attempts; C, end reasons.
    `classes` maps every EVOLVE task to the parent's class, as in its `tasks/index.md`."""
    attempts = read_attempts(run_dir / "candidates" / parent_id)
    grouped = _by_task(attempts)
    counts_of = {a.folder: behaviour_counts(a.profile()) for a in attempts if a.traced}
    tasks = sorted(_evolve(run_dir)["tasks"], key=lambda t: (CLASSES.index(classes[t]), t))
    rows_a = []
    for task in tasks:
        mine = grouped.get(task, [])
        scored = [a for a in mine if a.data["scored"]]
        trace = [counts_of[a.folder] for a in mine if a.folder in counts_of]
        sums = Counter()
        for c in trace:
            sums.update({k: c[k] for k in TABLE_A_METRICS})
        untested = sum(1 for c in trace if c["lead test runs"] + c["subagent test runs"] == 0)
        ends = Counter(end_label(a.data) for a in mine)
        rows_a.append([task, classes[task], f"{len(scored)}/{len(mine)}", sum(1 for a in scored if a.data["pass"]),
                       *(_mean(sums[k], len(trace)) for k in TABLE_A_METRICS), untested if trace else "-",
                       _half_up(sum(_exact(a.data["cost_usd"]) for a in mine) / len(mine), 2) if mine else "-",
                       ", ".join(f"{r} x{n}" for r, n in sorted(ends.items())) or "-"])
    groups: dict[str, list[dict]] = {"failed": [], "passed": []}
    for a in attempts:
        if a.folder in counts_of and a.data["pass"] is not None:
            groups["passed" if a.data["pass"] else "failed"].append(counts_of[a.folder])
    keys = _metric_order(k for c in counts_of.values() for k in c)
    rows_b = []
    for key in keys:
        failed = [c.get(key, 0) for c in groups["failed"]]
        passed = [c.get(key, 0) for c in groups["passed"]]
        rows_b.append([key, _mean(sum(failed), len(failed)), _mean(sum(passed), len(passed)),
                       f"{sum(1 for n in failed if n)}/{len(failed)}", f"{sum(1 for n in passed if n)}/{len(passed)}"])
    ends_c: dict[str, Counter] = defaultdict(Counter)
    for a in attempts:
        ends_c[end_label(a.data)][{True: "passed", False: "failed", None: "unscored"}[a.data["pass"]]] += 1
    rows_c = [[r, c["passed"], c["failed"], c["unscored"]] for r, c in sorted(ends_c.items())]

    def render(shown_b: int) -> str:
        cut = len(rows_b) - shown_b
        return "\n".join([
            f"Attempts of {parent_id}: {len(attempts)}, of which {len(counts_of)} traced. Means are per traced "
            "attempt; counts are read from summary.json `lead` and the session files (a fork's copied context counts "
            "again in its own file).",
            "", "A. Per task", "",
            *_table(["task", "class", "attempts", "passed", *TABLE_A_LABELS, "untested", "cost_usd", "end_reasons"],
                    rows_a), "",
            "B. Behaviour in failed and passed attempts (mean per attempt; attempts showing it)", "",
            *_table(["behaviour", "mean_failed", "mean_passed", "in_failed", "in_passed"], rows_b[:shown_b]),
            *([f"({cut} behaviour rows not shown: size budget)"] if cut else []), "",
            "C. End reasons", "",
            *_table(["end_reason", "passed", "failed", "unscored"], rows_c)]) + "\n"

    # EP-33: table B gives up its last rows (roles first) first; tables A and C are never cut.
    return next((text for n in range(len(rows_b), -1, -1)
                 if len((text := render(n)).encode()) <= FAILURE_DIGEST_BYTES),
                render(0) + "(over the size budget even without table B: tables A and C are never cut)\n")


def signature_text(expected: object) -> str:
    """A behaviour signature on one line (`spawns role=tester fork=false >=1`, `commands /\\bpytest\\b/ subagents
    =0`); `-` for anything that is not a valid signature (`behaviour.problems`)."""
    if behaviour.problems(expected):
        return "-"
    x = expected
    bound = f">={x['min_count']}" if "min_count" in x else f"={x['max_count']}"
    if x["metric"] == "spawns":
        parts = ["spawns", *(f"role={x['role']}" for _ in [0] if "role" in x),
                 *(f"fork={str(x['fork']).lower()}" for _ in [0] if "fork" in x)]
    else:
        parts = ["commands", f"/{x['pattern']}/", str(x.get("scope", "all"))]
    return " ".join([*parts, bound])


def _expected(plan: Mapping | None) -> str:
    return signature_text((plan or {}).get("expected"))


def _changed(version_dir: Path) -> str:
    manifest = _read_json_if(version_dir / "manifest.json") or {}
    return _names(dict.fromkeys(c["key"] for c in manifest.get("changes", [])))


def _spawns_per_attempt(attempts: Iterable[Attempt]) -> str:
    """Mean `summary.json` `lead.spawns` over the traced attempts (summaries only: cheap for every candidate)."""
    spawns = []
    for a in attempts:
        if a.traced:
            try:
                spawns.append(int(_lead(a.summary()).get("spawns", 0)))
            except (OSError, ValueError, TypeError):
                continue
    return _mean(sum(spawns), len(spawns))


def candidates_table(run_dir: Path, parent_id: str, scores: Mapping[str, Score]) -> str:
    """One row per finished candidate, in id order, the 30 newest kept; the parent's row is marked (04 section 7.4).
    `scores` holds the SC-2 score of every flagged version (`c000` included), as `select.score` computes it; the
    others show their stage 2 total, counted from their attempts as in `tasks/index.md`. `expected` is the check
    plan's behaviour signature; `spawns/att` the mean spawns per traced attempt. Size budget (EP-33): when the table
    is over `CANDIDATES_TABLE_BYTES`, `fixes` and `lost` become counts, then the oldest rows are dropped, and the
    table says so."""
    rows = []
    for cid in _candidate_ids(run_dir):
        cdir = run_dir / "candidates" / cid
        meta = _read_json(cdir / "meta.json")
        if meta["status"] == "in_progress":
            continue
        decision = _read_json_if(cdir / "decision.json") or {}
        attempts = read_attempts(cdir)
        if cid in scores:
            score = f"{scores[cid]}"
        else:
            total = _stage2_total(attempts)
            score = f"total {'-' if total is None else total}"
        rows.append([cid + (" <- parent" if cid == parent_id else ""), meta["version_name"], meta.get("parent") or "-",
                     meta.get("outcome") or "-", _expected(_plan(cdir)), score, _spawns_per_attempt(attempts),
                     list(decision.get("fixes") or []), list(decision.get("lost") or []), _changed(cdir / "version")])
    header = ["id", "version", "parent", "outcome", "expected", "score or total", "spawns/att", "fixes", "lost",
              "changed"]

    def render(keep: int, counted: bool) -> str:
        def ids(items: list[str]) -> str:
            return (f"{len(items)} task{'s' * (len(items) != 1)}" if items else "-") if counted else _names(items)

        shown = rows[len(rows) - keep:] if keep else []
        lines = _table(header, [[*r[:7], ids(r[7]), ids(r[8]), r[9]] for r in shown])
        if counted:
            lines.append("(fixes and lost as counts: size budget; the task ids are in each decision.json)")
        if len(rows) > keep:
            lines.append(f"({len(rows) - keep} older candidates not shown)")
        return "\n".join(lines) + "\n"

    newest = min(len(rows), CANDIDATES_TABLE_ROWS)
    tries = [(newest, False), *((keep, True) for keep in range(newest, -1, -1))]
    return next((text for keep, counted in tries
                 if len((text := render(keep, counted)).encode()) <= CANDIDATES_TABLE_BYTES),
                render(0, True) + "(the size budget cannot be met: no row is shown)\n")


# --------------------------------------------------------------------------------------------------------------------
# Layout checker (02 section 2.2; EA-4, EA-6; 07 Q-E3-1)

RUN_ENTRIES = {"config.yaml", "state.json", "spend.json", "history.md", "task_classes.json", "STOP", "candidates",
               "host", "finalists", ".lock", "report"}  # .lock: the run lock of EA-30; report: explore/replay reports
RUN_REQUIRED = ("state.json", "spend.json", "history.md")  # 07 Q-E3-1
CANDIDATE_ENTRIES = {"version", "proposal.md", "check_plan.json", "meta.json", "decision.json", "stage0", "tasks"}
NOT_IN_BASE = {"proposal.md", "check_plan.json", "stage0"}  # EA-4
VERSION_ENTRIES = {"rulebook.yaml", "rules", "playbook", "team", "manifest.json"}  # V-1
ATTEMPT_FILES = {"attempt.json", "trial.md", "summary.json", "changes.md", grading.TESTS_MD}  # and sessions/


def check_layout(run_dir: Path) -> list[str]:
    """Every way the run folder departs from the agreed layout, as messages; empty when it matches. Used by the
    tests and by `evolve.py status`. A symbolic link is reported and never followed; a file that does not parse is
    reported, never raised."""
    entries = _listdir(run_dir)
    problems = [f"{name}: not part of a run folder" for name in entries if name not in RUN_ENTRIES]
    problems += [f"{name}: missing" for name in RUN_REQUIRED if name not in entries]
    problems += [f"{name}: a symbolic link" for name in entries if (run_dir / name).is_symlink()]
    candidates = run_dir / "candidates"
    for top, dirs, files in os.walk(candidates) if not candidates.is_symlink() else ():
        for name in dirs + files:
            if os.path.islink(os.path.join(top, name)):
                problems.append(f"{os.path.relpath(os.path.join(top, name), run_dir)}: a symbolic link")
    evolve = None
    if "state.json" in entries:
        state = _json_or_none(run_dir / "state.json")
        try:
            evolve = set(state["dataset"]["tasks"])
        except (TypeError, KeyError):
            problems.append("state.json: does not parse or names no dataset.tasks")
        try:  # EA-11, EA-15: every allocated id has its folder, but the one being created in select
            allocated = [f"c{n:03d}" for n in range(int(state["next_candidate"]))
                         if f"c{n:03d}" != state["current"] or _past_select(run_dir, state["current"])]
        except (TypeError, KeyError, ValueError):
            allocated = []
        present = set(_entries(candidates))
        problems += [f"candidates/{c}: missing (allocated by state.json)" for c in allocated if c not in present]
    for cid in _entries(candidates):
        problems += _check_candidate(candidates / cid, cid, evolve)
    return problems


def _past_select(run_dir: Path, cid: str) -> bool:
    """The test `evolve.py run` applies at start-up (EA-15): the current candidate got past `select` when its
    `host/<id>/` folder or a ledger entry of it exists, so a missing folder is damage, not a select in progress."""
    if (run_dir / "host" / cid).exists():
        return True
    spend = _json_or_none(run_dir / "spend.json")
    entries = spend.get("entries", []) if isinstance(spend, dict) else []
    return any(isinstance(e, dict) and e.get("candidate") == cid for e in entries)


def _entries(path: Path) -> list[str]:
    """The entries of a folder that is not a symbolic link (a link is reported, never followed)."""
    return [] if path.is_symlink() else _listdir(path)


def _json_or_none(path: Path) -> object:
    if path.is_symlink():
        return None
    try:
        return _read_json(path)
    except (OSError, ValueError):
        return None


def _check_candidate(cdir: Path, cid: str, evolve: set[str] | None) -> list[str]:
    where = f"candidates/{cid}"
    if cdir.is_symlink():
        return []
    if not CANDIDATE_ID.fullmatch(cid) or not cdir.is_dir():
        return [f"{where}: not a candidate folder"]
    entries = set(_entries(cdir))
    allowed = CANDIDATE_ENTRIES - NOT_IN_BASE if cid == "c000" else CANDIDATE_ENTRIES
    problems = [f"{where}/{e}: not part of a candidate folder" for e in sorted(entries - allowed)]
    meta = _json_or_none(cdir / "meta.json") if "meta.json" in entries else None
    if "meta.json" not in entries:
        problems.append(f"{where}/meta.json: missing")
    elif not isinstance(meta, dict):
        problems.append(f"{where}/meta.json: does not parse")
    if "version" not in entries and not _may_lack_version(meta):
        problems.append(f"{where}/version: missing")
    if (cdir / "version").is_dir() and set(_entries(cdir / "version")) != VERSION_ENTRIES:
        problems.append(f"{where}/version: entries are not those of a version folder (V-1)")
    if "stage0" in entries and _entries(cdir / "stage0") != ["check-result.json"]:
        problems.append(f"{where}/stage0: holds something other than check-result.json")
    tasks_dir = cdir / "tasks"
    task_names = [t for t in _entries(tasks_dir) if t != "index.md"]
    if task_names and not (tasks_dir / "index.md").is_file():
        problems.append(f"{where}/tasks/index.md: missing")
    for task in task_names:
        problems += _check_task(tasks_dir / task, f"{where}/tasks/{task}", cid, task, evolve)
    return problems


def _may_lack_version(meta: object) -> bool:
    """02 section 2.2: `version/` is written by PROPOSE's snapshot (EA-45 step 2). A candidate whose round ended
    before it (a void: `interrupted` in select or propose, `proposer_failed`, `workspace_failed`, `budget` before
    the session, `evidence_modified`) never has one, nor has a candidate still in `select` or `propose`."""
    if not isinstance(meta, dict):
        return False
    return meta.get("status") == "void" or (meta.get("status") == "in_progress"
                                            and meta.get("stage") in ("select", "propose"))


def _check_task(tdir: Path, where: str, cid: str, task: str, evolve: set[str] | None) -> list[str]:
    if tdir.is_symlink():
        return []
    if not tdir.is_dir():
        return [f"{where}: not a task folder"]
    problems = [] if evolve is None or task in evolve else [f"{where}: not an EVOLVE task"]
    if not (tdir / "task.md").is_file():
        problems.append(f"{where}/task.md: missing")
    for name in _entries(tdir):
        m = ATTEMPT_DIR.fullmatch(name)
        if name == "task.md":
            continue
        if not m or not (tdir / name).is_dir():
            problems.append(f"{where}/{name}: not part of a task folder")
            continue
        problems += _check_attempt(tdir / name, f"{where}/{name}", cid, task, int(m.group(1)))
    return problems


def _check_attempt(adir: Path, where: str, cid: str, task: str, n: int) -> list[str]:
    if adir.is_symlink():
        return []
    entries = set(_entries(adir))
    problems = [f"{where}/{e}: not part of an attempt folder" for e in sorted(entries - ATTEMPT_FILES - {"sessions"})]
    problems += [f"{where}/{e}: missing" for e in ("attempt.json", "trial.md") if e not in entries]
    if "sessions" in entries and not (adir / "sessions").is_dir():
        problems.append(f"{where}/sessions: not a folder")
    for agent in _entries(adir / "sessions"):
        folder = adir / "sessions" / agent
        if not AGENT_NAME.fullmatch(agent) or not folder.is_dir() or _entries(folder) != [f"{agent}.jsonl"] \
                or not (folder / f"{agent}.jsonl").is_file():
            problems.append(f"{where}/sessions/{agent}: not an agent folder holding only {agent}.jsonl")
    if "attempt.json" in entries:
        data = _json_or_none(adir / "attempt.json")
        if not isinstance(data, dict):
            problems.append(f"{where}/attempt.json: does not parse")
        elif (data.get("candidate"), data.get("task"), data.get("attempt")) != (cid, task, n):
            problems.append(f"{where}/attempt.json: names {data.get('candidate')}/{data.get('task')}/"
                            f"attempt-{data.get('attempt')}, not its own folder")
    return problems
