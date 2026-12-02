"""Turn trial folders into the evidence the proposer reads (02 sections 2.2, 3, 5.6 to 5.10; 04 sections 3 to 7).

`digest.py` is the only writer of attempt folders, `trial.md`, `task.md`, `tasks/index.md`, `history.md` and
`task_classes.json`. It copies a fixed allow-list from a trial folder (EA-5, EP-14), scrubs absolute host paths as
it copies (EP-43), and renders deterministically: same inputs, same bytes (EP-18).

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
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from loop import dataset_file, grading
from loop.atomic import fsync_dir, fsync_file, write_text_atomic as _write_atomic
from loop.render_session import clip, split_lines

log = logging.getLogger(__name__)

STAGE_LETTERS = {"noise": "n", "canary": "c", "full": "f", "confirm": "k", "sentinel": "s", "fresh": "r"}
SENTINEL_KINDS = ("treatment", "always")
EFFECTS = ("refuse", "defer", "notify", "route")
CLASSES = ("never", "flaky", "always", "unknown")  # the order of failure digest table A
AGENT_NAME = re.compile(r"[a-z][a-z0-9-]{0,23}")
ATTEMPT_DIR = re.compile(r"attempt-([1-9][0-9]*)")
CANDIDATE_ID = re.compile(r"c[0-9]{3}")  # EA-11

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
    """A trace that is not schema 2 (EP-17): the Evolver runs forum mode only."""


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


_HOOK_COUNTS = ("evaluations", "allow", "refuse", "defer", "notify", "route", "errors")  # TR-5
_REQUEST_COUNTS = ("opened", "approved", "rejected", "expired", "approved_then_refused")
_SUMMARY_COUNTS = ("rule_errors", "notifications_dropped", "manager_wakes", "peak_live_members")


def _counts(obj: object, keys: Iterable[str]) -> bool:
    return isinstance(obj, dict) and all(type(obj.get(k)) is int for k in keys)


def _task_fits(task: object) -> bool:
    return (isinstance(task, dict) and all(isinstance(task.get(k), str) for k in ("id", "title", "state"))
            and isinstance(task.get("depends_on"), list) and "owner" in task and "thread" in task)


def _summary_fits(s: object) -> bool:
    """Whether a parsed `summary.json` is schema 2 with every field the loop reads in the shape it reads it (04
    section 5; TR-5): the rule counts, validity, rule errors, plan, members, requests, end reason, rulebook. A
    summary that does not fit is not archived, so no later reader (gates, digest, tables) can fail on it."""
    try:
        rulebook = s["rulebook"]
        return (s["schema_version"] == 2
                and all(isinstance(s[k], str) for k in ("validity", "rule_mode", "end_reason"))
                and isinstance(s["version"]["name"], str) and _counts(s, _SUMMARY_COUNTS)
                and _counts(s["requests"], _REQUEST_COUNTS)
                and isinstance(rulebook.get("forum", {}), dict)
                and all(isinstance(t, dict) for t in rulebook.get("thread_types", {}).values())
                and isinstance(s["plan"]["tasks"], list) and all(_task_fits(t) for t in s["plan"]["tasks"])
                and isinstance(s["members"], list)
                and all(isinstance(m, dict) and isinstance(m.get("name"), str) and "role_card" in m
                        for m in s["members"])
                and isinstance(s["rules"], dict)
                and all(isinstance(r, dict) and isinstance(r["by_hook"], dict)
                        and all(_counts(c, _HOOK_COUNTS) for c in r["by_hook"].values()) for r in s["rules"].values()))
    except (KeyError, TypeError, AttributeError):
        return False


@dataclass
class _Trace:
    """What `write_attempt` copies from a trial folder. `summary` is the parsed `summary_text`; a summary.json that
    is present but not readable (not strict UTF-8, not JSON, not the shape of `_summary_fits`) is not copied and
    is named in `unreadable`."""

    summary_text: str | None
    summary: dict | None
    forum: str | None
    sessions: dict[str, str]
    unreadable: list[str]


def _read_trace(trial_dir: Path, prefixes: Mapping[str, str], warnings: list[str]) -> _Trace:
    """`summary.json`, `forum.jsonl` and the one `.jsonl` of each `sessions/<agent>/` (TR-6), by a fixed list."""
    try:
        summary_text = _read_trace_file(trial_dir / "summary.json", prefixes, warnings, errors="strict")
        summary = load_summary(summary_text) if summary_text is not None else None
    except ValueError:  # UnicodeDecodeError and JSONDecodeError
        summary_text, summary = "", None
    if isinstance(summary, dict) and "schema_version" in summary and summary["schema_version"] != 2:
        raise TraceSchemaError(f"summary.json is not trace schema 2 (EP-17): {trial_dir}")
    unreadable = []
    if summary_text is not None and not _summary_fits(summary):
        _warn(warnings, f"summary.json is not a schema 2 summary the loop can read; not copied: {trial_dir}")
        summary_text, summary, unreadable = None, None, ["summary.json"]
    forum = _read_trace_file(trial_dir / "forum.jsonl", prefixes, warnings)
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
    return _Trace(summary_text, summary, forum, sessions, unreadable)


def _write_bytes(path: Path, text: str) -> None:
    """A file of a new attempt folder, flushed to disk (EA-10): the folder is renamed into place only after all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.encode("utf-8", errors="surrogateescape"))
        fsync_file(f)


PROMPTS = "prompts"  # <trial>/agent/decorum/prompts/: each agent's rendered system prompt, with index.json
PROMPT_NAME = re.compile(r"[a-z][a-z0-9-]{0,40}")  # <agent> or <agent>-<n> (a respawn)
PROMPT_BYTES = 300_000


def read_prompts(trial_dir: Path, prefixes: Mapping[str, str], warnings: list[str]) -> dict[str, str]:
    """The system prompts phase 1 records beside the trace, by file stem (`<agent>` or `<agent>-<n>`), scrubbed.
    Only those `prompts/index.json` marks `"verified": true` (re-rendered by the kernel's code and checked against
    summary.json's `system_prompt_sha256`); none without an index. Absence is normal: older trials have none."""
    folder = trial_dir / PROMPTS
    index_path = folder / "index.json"
    if not _real_dir(folder) or index_path.is_symlink() or not index_path.is_file():
        return {}
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _warn(warnings, f"prompts/index.json does not parse; no system prompt copied: {trial_dir}")
        return {}
    if isinstance(index, dict):
        index = next((index[k] for k in ("agents", "prompts") if isinstance(index.get(k), dict)), index)
    prompts: dict[str, str] = {}
    for stem, entry in sorted(index.items()) if isinstance(index, dict) else ():
        if not (isinstance(entry, dict) and entry.get("verified") is True):
            continue
        path = folder / f"{stem}.md"
        if not PROMPT_NAME.fullmatch(stem) or path.is_symlink() or not path.is_file() \
                or path.stat().st_size > PROMPT_BYTES:
            _warn(warnings, f"prompts/{stem}.md is not a regular prompt file of at most {PROMPT_BYTES} bytes; "
                            f"not copied: {trial_dir}")
            continue
        text = _read_trace_file(path, prefixes, warnings)
        if text is not None:
            prompts[stem] = text
    return prompts


def prompt_order(stems: Iterable[str]) -> list[str]:
    """The manager's prompts first, then by name (`m1` before `m1-2` before `m2`)."""
    return sorted(stems, key=lambda s: (s.split("-")[0] != "manager", _natural_key(s)))


def prompts_line(prompts: Mapping[str, str], agents: Iterable[str]) -> str:
    """trial.md's line naming the copied system prompts and the agents (with a session) that have none."""
    if not prompts:
        return "System prompts: not recorded for this trial"
    names = prompt_order(prompts)
    lacking = [a for a in _session_order(agents)
               if not any(s == a or re.fullmatch(re.escape(a) + r"-[0-9]+", s) for s in prompts)]
    return (f"System prompts: {', '.join(f'prompts/{n}.md' for n in names)}"
            + (f" · not recorded: {', '.join(lacking)}" if lacking else ""))


class Written(NamedTuple):
    """A new attempt folder and the warnings met while writing it (for `evolve.log`)."""

    folder: Path
    warnings: list[str]


def write_attempt(trial: Mapping, dest: Path, stage: str, n: int, *, call: Call,
                  sentinel_kind: str | None = None) -> Written:
    """Write `<dest>/tasks/<task>/attempt-<n>/` for one `results.json` trial entry, and `task.md` if missing.

    `dest` is the candidate folder `candidates/<cNNN>` (for a sentinel or drift re-run attempt: the parent's).
    `trial["trial_dir"]` must be absolute. Copies only `summary.json`, `forum.jsonl`, each agent's one session
    file (as `sessions/<agent>.jsonl`) and the verified system prompts (`prompts/<stem>.md`, `read_prompts`),
    scrubbed (EP-43); writes `attempt.json`, `trial.md`, `tests.md` (the grading result, `grading.py`) and, when
    there are sessions or the adapter's `final.diff` (`FINAL_DIFF`), `changes.md` (04 section 6.5). The folder is built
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
    changes = (reconstruct_changes(trace.sessions, _trial_start(trace.forum), final_diff)
               if trace.sessions or final_diff else None)
    tests = grading.read_result(trial_dir.parents[1], lambda text: scrub_paths(text, prefixes))
    prompts = read_prompts(trial_dir, prefixes, warnings)
    extra = Extra(grading.trial_section(tests), prompts_line(prompts, trace.sessions), prompt_order(prompts))
    trial_md = _trial_md(record, trace, trial_dir, warnings, changes, extra)  # a schema 1 trace raises: no folder
    write_task_md(task, task_dir, call.dataset)
    tmp = task_dir / f"attempt-{n}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        for name, text in (("summary.json", trace.summary_text), ("forum.jsonl", trace.forum)):
            if text is not None:
                _write_bytes(tmp / name, text)
        for agent, text in trace.sessions.items():
            _write_bytes(tmp / "sessions" / f"{agent}.jsonl", text)
        for stem, text in prompts.items():
            _write_bytes(tmp / PROMPTS / f"{stem}.md", text)
        _write_bytes(tmp / "attempt.json", _json_text(record))
        _write_bytes(tmp / "trial.md", trial_md)
        _write_bytes(tmp / grading.TESTS_MD, grading.render_tests_md(record, tests))
        if changes is not None:
            _write_bytes(tmp / "changes.md", render_changes(record, changes))
        for sub in ("sessions", PROMPTS):
            if (tmp / sub).is_dir():
                fsync_dir(tmp / sub)
        fsync_dir(tmp)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    fsync_dir(task_dir)
    return Written(final, warnings)


class Extra(NamedTuple):
    """What trial.md shows besides the trace: the `## Test result` section (`grading.trial_section`), the system
    prompts line (`prompts_line`) and the copied prompt stems."""

    test_section: list[str]
    prompts_line: str
    prompts: list[str]


def _trial_md(record: Mapping, trace: _Trace, trial_dir: Path, warnings: list[str],
              changes: Changes | None = None, extra: Extra | None = None) -> str:
    """`trial.md` of a new attempt. A trace that is missing, unreadable or does not render gets the short form, so
    one bad trace never blocks collection (EA-19); a trace that names another schema is an error (EP-17)."""
    absent = [n for n, t in (("summary.json", trace.summary_text), ("forum.jsonl", trace.forum))
              if t is None and n not in trace.unreadable]
    tail = "" if extra is None else "\n".join(["", *extra.test_section, "", extra.prompts_line, ""])
    if trace.unreadable or absent:
        why = [f"{' and '.join(absent)} missing"] if absent else []
        why += [f"{' and '.join(trace.unreadable)} not readable"] if trace.unreadable else []
        return render_untraced(record, f"No usable kernel output: {'; '.join(why)}") + tail
    try:
        return render_trial(record, trace.forum, trace.summary, trace.sessions, changes, extra)
    except TraceSchemaError:
        raise
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        _warn(warnings, f"the trace does not render ({type(e).__name__}: {e}); trial.md has the short form: "
                        f"{trial_dir}")
        return render_untraced(record, "The trace does not render (see summary.json and forum.jsonl)") + tail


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
    line: int  # 1-based line of sessions/<agent>.jsonl: the call (edit, write) or the output (git diff)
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


def _session_steps(agent: str, text: str) -> tuple[list[_Step], dict[str, tuple], list[str], list[tuple]]:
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
    return f"`{offset}` {step.agent} {what} · sessions/{step.agent}.jsonl:L{step.line}{failed}"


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
        source = (f"the last `git diff` output covering the file (sessions/{snap.agent}.jsonl:L{snap.line}, "
                  f"`{clip(snap.command, 120)}`), newer than its last edit call{cut}")
        return FileChange(path, source, snap.diff or [], *_count(snap.diff or []), not snap.complete, listed)
    first_op = min(_sort_time(s) for s in ops) if ops else None
    base = next((text for at, line, text in reversed(reads)
                 if first_op is None or ((at or _NO_TIME), "", line) < first_op), None) if reads else None
    final = _replay(base, ops)
    stale = (f"; an older `git diff` (sessions/{snap.agent}.jsonl:L{snap.line}) predates the last edit"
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
                        final_diff: tuple[str, str] | None = None) -> Changes:
    """The team's final change from the copied (already scrubbed) session files, by agent name; `final_diff` is
    `(label, text)` of the adapter's `final.diff` (see `_final_diff`), used instead when given. `start` is the
    trial's start (forum `trial_started`), for the `mm:ss` offsets; without it, the earliest time in the sessions."""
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
        s, r, o, sh = _session_steps(agent, sessions[agent])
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
        shell_lines.append(f"`{offset}` {agent} sessions/{agent}.jsonl:L{line} · {_quote(command, 200)}")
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


def _trial_start(forum: str | None) -> datetime | None:
    if not forum:
        return None
    try:
        first = json.loads(split_lines(forum)[0])
    except (ValueError, IndexError):
        return None
    return _parse_time(first.get("at")) if isinstance(first, dict) else None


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


def _effect_totals(summary: Mapping) -> Counter:
    """Counts by effect, summed over every rule and hook of `summary.json` `rules.<key>.by_hook.<hook>`."""
    totals: Counter = Counter()
    for stats in summary["rules"].values():
        for counts in stats["by_hook"].values():
            totals.update({e: counts[e] for e in EFFECTS})
    return totals


def _unclosed(summary: Mapping) -> list[dict]:
    return [t for t in summary["plan"]["tasks"] if t["state"] not in ("closed", "cancelled")]


def _event_counts(events: Iterable[Mapping]) -> Counter:
    return Counter(e["kind"] for e in events)


def _pending_requests(events: Iterable[Mapping]) -> list[str]:
    state: dict[str, str] = {}
    for e in events:
        if e["kind"] in ("request_opened", "request_closed"):
            state[e["request"]] = e["state"]
    return sorted((r for r, s in state.items() if s == "pending"), key=_natural_key)


def _signals(summary: Mapping, events: list[Mapping]) -> str:
    kinds = _event_counts(events)
    effects = _effect_totals(summary)
    req = summary["requests"]
    return " · ".join([
        f"stalls {kinds['task_stalled']}", f"reopens {kinds['task_reopened']}", f"refusals {effects['refuse']}",
        f"deferrals {effects['defer']}",
        f"requests {req['opened']} (approved {req['approved']}, rejected {req['rejected']}, expired {req['expired']},"
        f" approved then refused {req['approved_then_refused']}, pending {len(_pending_requests(events))})",
        f"notifications {effects['notify']} (dropped {summary['notifications_dropped']})",
        f"unclosed tasks {len(_unclosed(summary))}", f"rule errors {summary['rule_errors']}",
        f"manager wakes {summary['manager_wakes']}", f"peak live members {summary['peak_live_members']}",
    ])


def _value_text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def _rule_value(rulebook: Mapping, rule: str) -> str:
    """The rule's value: forum-wide, or `<type>=<value>` per thread type that sets it."""
    if rule in rulebook.get("forum", {}):
        return _value_text(rulebook["forum"][rule])
    per_type = [f"{name}={_value_text(t[rule])}" for name, t in sorted(rulebook.get("thread_types", {}).items())
                if rule in t]
    return ", ".join(per_type) or "-"



def _rule_table(summary: Mapping) -> list[str]:
    """One row per rule and hook with a decision other than allow, or an error; a last row sums the other rule
    and hook pairs (a rule may have one hook above and another in the sum), and is left out when there are none."""
    shown, other, n_other = [], Counter(), 0
    for rule in sorted(summary["rules"]):
        for hook, counts in sorted(summary["rules"][rule]["by_hook"].items()):
            if any(counts[c] for c in (*EFFECTS, "errors")):
                shown.append([rule, _rule_value(summary["rulebook"], rule), hook, *(counts[c] for c in _HOOK_COUNTS)])
            else:
                other.update({c: counts[c] for c in _HOOK_COUNTS})
                n_other += 1
    if n_other:
        shown.append([f"({n_other} other rule hooks)", "", "", *(other[c] for c in _HOOK_COUNTS)])
    return _table(["rule", "value", "hook", *_HOOK_COUNTS], shown)


def _plan_section(summary: Mapping) -> list[str]:
    rows = [[t["id"], t["title"], clip(t.get("goal") or "", CLIP_SHORT) or "-", t["owner"] or "-",
             _names(t["depends_on"]), t["thread"] or "-", t["state"], t.get("reopened", 0)]
            for t in summary["plan"]["tasks"]]
    team = ", ".join(f"{m['name']} ({m['role_card'] or '-'})" for m in summary["members"]) or "none"
    header = ["task", "title", "goal", "owner", "depends on", "thread", "final state", "reopened"]
    return [*_table(header, rows), "", f"team: {team}"]


@dataclass
class _Entry:
    line: int  # 1-based line of forum.jsonl
    kind: str
    keep: bool  # a refusal or a rule error: never dropped (EP-23)
    text: list[str]  # the rendered lines


def _decision_head(e: Mapping) -> str:
    """Rule, value, hook, task, thread and member of a rule-decision event (TR-4a)."""
    return (f"{e['rule']}={_value_text(e['value'])} @ {e['hook']} · task {e['task'] or '-'}"
            f" · thread {e['thread'] or '-'} · member {e['member'] or '-'}")


def _decision_text(e: Mapping, session_lines: Mapping[str, list[str]]) -> str:
    parts = [f"**{e['effect'].upper()}** {_decision_head(e)}", _quote(e["reason"])]
    if e["also_refused"]:
        parts.append(f"also refused: {', '.join(e['also_refused'])}")
    if e["also_deferred"]:
        parts.append(f"also deferred: {', '.join(e['also_deferred'])}")
    if e["request"]:
        parts.append(f"request {e['request']}")
    lines = session_lines.get(e["member"] or "", [])
    call_id = e.get("tool_call_id")
    quoted = json.dumps(call_id) if call_id else None  # the whole id as a JSON string, never a substring
    hit = next((i for i, line in enumerate(lines, 1) if quoted and quoted in line), None)
    if hit:
        parts.append(f"sessions/{e['member']}.jsonl:L{hit}")
    return " · ".join(parts)


def _describe(e: Mapping, requests: dict[str, Mapping], session_lines: Mapping[str, list[str]]) -> list[str] | None:
    """The `<what>` of a timeline entry (04 section 6.2), as lines; None for an event that has no entry."""
    kind = e["kind"]
    if kind == "trial_started":
        return None
    if kind == "plan_submitted":
        plan = e["plan"]
        return [f"PLAN submitted: {len(plan['tasks'])} tasks, {len(plan['team'])} members,"
                f" {len(plan.get('threads') or [])} threads"]
    if kind == "plan_amended":
        change = e["change"]
        return [f"PLAN amended: {change['kind']} {change.get('task') or change.get('member') or '-'}"]
    if kind == "task_assigned":
        return [f"TASK {e['task']} assigned ({e['assignee']})"]
    if kind == "task_started":
        return [f"TASK {e['task']} started ({e['member']})"]
    if kind == "task_closed":
        return [f"TASK {e['task']} closed ({e['by']}) · summary: {_quote(e['summary'], CLIP_LONG)}"
                f" · evidence: {_quote(e['evidence'], CLIP_LONG)}"]
    if kind == "task_stalled":
        return [f"TASK {e['task']} stalled ({e['member']}) · last text: {_quote(e['last_text'], CLIP_LONG)}"]
    if kind in ("task_reopened", "task_cancelled"):
        transition = kind.removeprefix("task_")
        return [f"TASK {e['task']} {transition} ({e['by']}) · reason: {_quote(e['reason'], CLIP_LONG)}"]
    if kind == "thread_opened":
        t = e["thread"]
        return [f"THREAD {t['id']} ({t['type']}) opened · {_quote(t['title'], CLIP_SHORT)}"]
    if kind == "thread_closed":
        t = e["thread"]
        return [f"THREAD {t['id']} ({t['type']}) closed · summary: {_quote(t.get('closing_summary'), CLIP_LONG)}"]
    if kind == "thread_joined":
        if e["cause"] not in ("self", "post"):
            return None
        return [f"THREAD {e['thread']} ({e.get('thread_type') or '-'}) joined by {e['member']} · cause {e['cause']}"]
    if kind == "member_spawned":
        return [f"SPAWN {e['member']} ({e['role_card'] or '-'})"]
    if kind == "post":
        p = e["post"]
        mentions = f" · mentions {', '.join(p['mentions'])}" if p["mentions"] else ""
        return [f"POST {p['thread']} ({p['kind']}){mentions}",
                *(f"  > {line}" for line in re.split(r"\r\n|\r|\n", clip(p["text"], CLIP_POST)))]
    if kind == "decision":
        return [_decision_text(e, session_lines)]
    if kind == "notification":
        status = "dropped" if e["dropped"] else "queued" if e["queued"] else "delivered"
        text = "" if e["text"] == e["reason"] else f" · text: {_quote(e['text'], CLIP_SHORT)}"
        return [f"NOTIFY {_decision_head(e)} · to {_names(e['recipients'])} · {status}"
                f" · reason: {_quote(e['reason'], CLIP_SHORT)}{text}"]
    if kind == "routing":
        return [f"ROUTE {_decision_head(e)} · deliver {_names(e['deliver'])} · queue {_names(e['queue'])}"
                f" · reason: {_quote(e['reason'], CLIP_SHORT)}"]
    if kind == "request_opened":
        requests[e["request"]] = e
        return [f"REQUEST {e['request']} opened @ {e.get('hook')} · rule {e.get('rule')}"
                f" · requester {e.get('requester')} · approver {e.get('approver')}"]
    if kind == "request_closed":
        opened = requests.get(e["request"], {})
        return [f"REQUEST {e['request']} {e['state']} @ {opened.get('hook', '-')} · approver"
                f" {opened.get('approver', '-')} · note: {_quote(e['note'], CLIP_LONG)}"]
    if kind == "rule_error":
        return [f"**RULE ERROR** {e['rule']} @ {e['hook']} · {e['code']} · member {e.get('member') or '-'}"
                f" · {_quote(e['message'])}"]
    if kind == "quiescent":
        return [f"QUIESCENT · waiting {_names(e['waiting'])}"]
    if kind == "limit_stop":
        return [f"**LIMIT** {e['limit']} · {_quote(e['reason'], CLIP_SHORT)}"]
    if kind == "note":
        return [f"NOTE {e['agent']} · {_quote(e['text'], CLIP_SHORT)}"]
    return [f"EVENT {kind}"]


def _time(at: str) -> datetime:
    return datetime.fromisoformat(at)


def _timeline(events: list[tuple[int, Mapping]], sessions: Mapping[str, str]) -> list[_Entry]:
    start = _time(events[0][1]["at"])
    session_lines = {agent: split_lines(text) for agent, text in sessions.items()}
    requests: dict[str, Mapping] = {}
    entries = []
    for line, e in events:
        what = _describe(e, requests, session_lines)
        if what is None:
            continue
        actor = (e.get("actor") or {}).get("name", "kernel")
        offset = _mmss(max((_time(e["at"]) - start).total_seconds(), 0))
        keep = e["kind"] == "rule_error" or (e["kind"] == "decision" and e["effect"] == "refuse")
        entries.append(_Entry(line, e["kind"], keep, [f"`L{line}` {offset} {actor} {what[0]}", *what[1:]]))
    return entries


def _omitted(stretch: list[_Entry]) -> _Entry:
    kinds = Counter(e.kind for e in stretch)
    marker = (f"[{len(stretch)} entries omitted, forum.jsonl L{stretch[0].line}-L{stretch[-1].line}:"
              f" {kinds['decision']} decisions, {kinds['rule_error']} rule errors, {kinds['post']} posts]")
    return _Entry(stretch[0].line, "omitted", False, [marker])


def _middle_drop(entries: list[_Entry]) -> list[_Entry]:
    """EP-23 (D12): drop every entry between the first and last 100 except refusals and rule errors; one marker
    line takes the place of each dropped stretch."""
    middle = entries[TIMELINE_HEAD:len(entries) - TIMELINE_TAIL]
    kept, stretch = entries[:TIMELINE_HEAD], []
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
    return kept + entries[max(TIMELINE_HEAD, len(entries) - TIMELINE_TAIL):]


def _session_order(agents: Iterable[str]) -> list[str]:
    return sorted(agents, key=lambda a: (a != "manager", a))


def render_trial(attempt: Mapping, forum_jsonl: str, summary: Mapping, sessions: Mapping[str, str],
                 changes: Changes | None = None, extra: Extra | None = None) -> str:
    """`trial.md` (04 section 6) from the content of `attempt.json`, the copied `forum.jsonl` and `summary.json`, and
    the copied session files by agent name; with `changes` (written to changes.md beside it), a short `## Final
    change` section before `## Files`; with `extra`, the `## Test result` section after the status line and the
    system prompts line under `## Files`. Trace schema 2 only (EP-17). Same inputs, same bytes (EP-18)."""
    raw_lines = split_lines(forum_jsonl)
    first = json.loads(raw_lines[0]) if raw_lines else None
    if not isinstance(first, dict) or first.get("kind") != "trial_started":
        raise ValueError("forum.jsonl does not start with trial_started")
    if "schema" not in first or "schema_version" not in summary:
        raise ValueError("the trace names no schema")
    if first["schema"] != 2 or summary["schema_version"] != 2:
        raise TraceSchemaError("render_trial accepts trace schema 2 only (EP-17, TR-1)")
    events = sorted(((i, json.loads(line)) for i, line in enumerate(raw_lines, 1) if line.strip()),
                    key=lambda item: item[1]["seq"])
    plain = [e for _, e in events]
    status = (f"{_status_line(attempt)} · rules {summary['rule_mode']} · {summary['version']['name']}")
    files = " · ".join([f"forum.jsonl ({len(raw_lines)} lines)", "summary.json",
                        *(f"sessions/{a}.jsonl ({len(split_lines(sessions[a]))} lines)"
                          for a in _session_order(sessions)),
                        *(["changes.md"] if changes is not None else []),
                        *([grading.TESTS_MD, *(f"{PROMPTS}/{p}.md" for p in extra.prompts)] if extra else [])])
    folder = f"evidence/candidates/{attempt['candidate']}/tasks/{attempt['task']}/attempt-{attempt['attempt']}"
    open_tasks = ", ".join(f"{t['id']} ({t['state']})" for t in _unclosed(summary)) or "none"
    end_json = json.dumps({k: attempt[k] for k in ("end_reason", "validity", "rule_errors", "cost_usd",
                                                     "duration_sec", "pass")}, separators=(",", ":"))

    def assemble(entries: list[_Entry], reduced: str) -> str:
        return "\n".join([
            _heading(attempt), status + (f" · reduced: {reduced}" if reduced else ""), "",
            *([*extra.test_section, ""] if extra else []),
            "## Signals", _signals(summary, plain), "",
            "## Rule decisions", *_rule_table(summary), "",
            "## Plan", *_plan_section(summary), "",
            "## Timeline", *(line for entry in entries for line in entry.text), "",
            "## End",
            f"end reason {end_label(attempt)} · open tasks: {open_tasks}"
            f" · pending requests: {', '.join(_pending_requests(plain)) or 'none'}",
            f"**END** {end_json}", "",
            *([*trial_changes_section(changes), ""] if changes is not None else []),
            "## Files", files, *([extra.prompts_line] if extra else []),
            f"Full session: python3 render_session.py {folder}/sessions/<agent>.jsonl", ""])

    entries = _timeline(events, sessions)
    text = assemble(entries, "")
    if len(text.encode("utf-8")) <= TRIAL_MD_BUDGET:
        return text
    text = assemble(_middle_drop(entries), "middle")
    if len(text.encode("utf-8")) <= TRIAL_MD_BUDGET:
        return text
    return text.replace(" · reduced: middle\n", " · reduced: middle,over\n", 1)


# --------------------------------------------------------------------------------------------------------------------
# Reading the archive


@dataclass(frozen=True)
class Attempt:
    """One finished attempt folder and its `attempt.json`."""

    folder: Path
    data: Mapping

    @property
    def traced(self) -> bool:
        """04 section 7.3: the folder holds `summary.json` and `forum.jsonl`."""
        return (self.folder / "summary.json").is_file() and (self.folder / "forum.jsonl").is_file()

    def summary(self) -> dict:
        return load_summary((self.folder / "summary.json").read_text(encoding="utf-8"))

    def events(self) -> list[dict]:
        """The events of `forum.jsonl`; a line that does not parse as an event (a truncated trace) is skipped."""
        events = []
        for line in split_lines((self.folder / "forum.jsonl").read_bytes().decode("utf-8", errors="replace")):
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
    """(rule, hook, effect) -> sum of `by_hook` counts over the summaries; refuse, defer, notify and route only."""
    total: Counter = Counter()
    for summary in summaries:
        for rule, stats in summary["rules"].items():
            for hook, counts in stats["by_hook"].items():
                total.update({(rule, hook, e): counts[e] for e in EFFECTS if counts[e]})
    return total


def _pattern_char(a: Mapping | None) -> str:
    if a is None or not a["scored"]:
        return "-"
    return "E" if a["validity"] == "rule_invalid" else "1" if a["pass"] else "0"


def write_task_classes(run_dir: Path, classes: Mapping[str, str], health: Mapping, *,
                       by_attempt: bool = False) -> Path:
    """`<run>/task_classes.json` (02 section 5.10) from `c000`'s noise attempts, written once when the noise run
    completes. `classes` maps every EVOLVE task to its class from the noise run (CLS-4, from `select.classes`);
    `health` is the `{ checks[], passed }` block of 05 XP-13. A second call with the same inputs leaves the file as
    it is; with different inputs it raises: the record is never updated. `by_attempt` (explore runs, whose base is
    one call of `--attempts N`): each attempt index of a call is a pass of its own."""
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
    decisions = _decisions(a.summary() for a in noise if a.traced)
    rule_decisions: dict = {}
    for (rule, hook, effect), n in sorted(decisions.items()):
        rule_decisions.setdefault(rule, {}).setdefault(hook, {})[effect] = n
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
        "rule_decisions": rule_decisions,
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


def write_rule_activity(run_dir: Path, cid: str, dest: Path, stage: str | None = None) -> Path:
    """The rule-activity table of a version (WE3.6; 05 XP-12): one row per rule, hook and effect with a non-zero
    count, one column per pass (an `evaluate.sh` call, `source.out`) and the total; sums of the `summary.json`
    `rules.<key>.by_hook.<hook>.<effect>` counts of the candidate's traced attempts, of one stage if given (the
    hand-over of the noise run uses `stage="noise"`). A double refusal counts once for each rule (TR-5)."""
    cdir = run_dir / "candidates" / cid
    meta = _read_json(cdir / "meta.json")
    attempts = [a for a in read_attempts(cdir) if a.traced and (stage is None or a.data["stage"] == stage)]
    passes = [(out, _decisions(a.summary() for a in group)) for out, group in _passes(attempts)]
    total = sum((counts for _, counts in passes), Counter())
    order = {e: i for i, e in enumerate(EFFECTS)}
    keys = sorted(total, key=lambda k: (k[0], k[1], order[k[2]]))
    rows = [[*key, *(counts[key] for _, counts in passes), total[key]] for key in keys]
    header = ["rule", "hook", "effect", *(out for out, _ in passes), "total"]
    scope = f"stage {stage}" if stage else "all stages"
    text = "\n".join([
        f"# Rule activity of {cid} ({meta['version_name']})", "",
        f"Sums of `summary.json` `rules.<rule>.by_hook.<hook>.<effect>` over {len(attempts)} traced attempts"
        f" ({scope}); one column per `evaluate.sh` call.", "", *_table(header, rows)]) + "\n"
    _write_atomic(dest, text)
    return dest


# --------------------------------------------------------------------------------------------------------------------
# Failure digest and candidates table (04 sections 7.3, 7.4)


def _mean(total: int, n: int) -> str:
    return _half_up(Fraction(total, n), 1) if n else "-"


def failure_digest(run_dir: Path, parent_id: str, classes: Mapping[str, str]) -> str:
    """How the parent fails, in counts only, from its attempt folders (04 section 7.3; EP-28). `classes` maps every
    EVOLVE task to the parent's class, as in its `tasks/index.md`."""
    attempts = read_attempts(run_dir / "candidates" / parent_id)
    grouped = _by_task(attempts)
    traced = {a.folder: (a.summary(), a.events()) for a in attempts if a.traced}
    tasks = sorted(_evolve(run_dir)["tasks"], key=lambda t: (CLASSES.index(classes[t]), t))
    rows_a = []
    for task in tasks:
        mine = grouped.get(task, [])
        scored = [a for a in mine if a.data["scored"]]
        trace = [traced[a.folder] for a in mine if a.folder in traced]
        sums: Counter = Counter()
        refusals: Counter = Counter()
        for summary, events in trace:
            kinds = _event_counts(events)
            effects = _effect_totals(summary)
            sums.update({"stalls": kinds["task_stalled"], "reopens": kinds["task_reopened"],
                         "refusals": effects["refuse"], "deferrals": effects["defer"],
                         "unclosed": len(_unclosed(summary)), "rule_errors": summary["rule_errors"]})
            refusals.update({(r, h): n for (r, h, e), n in _decisions([summary]).items() if e == "refuse"})
        top = min(refusals, key=lambda k: (-refusals[k], k)) if refusals else None
        ends = Counter(end_label(a.data) for a in mine)
        rows_a.append([task, classes[task], f"{len(scored)}/{len(mine)}", sum(1 for a in scored if a.data["pass"]),
                       *(_mean(sums[k], len(trace)) for k in ("stalls", "reopens", "refusals", "deferrals",
                                                               "unclosed", "rule_errors")),
                       f"{top[0]}@{top[1]} x{refusals[top]}" if top else "-",
                       _half_up(sum(_exact(a.data["cost_usd"]) for a in mine) / len(mine), 2) if mine else "-",
                       ", ".join(f"{r} x{n}" for r, n in sorted(ends.items())) or "-"])
    by_outcome: dict[str, Counter] = {"total": Counter(), "in_failed": Counter(), "in_passed": Counter()}
    task_sets: dict[tuple, set] = defaultdict(set)
    for a in attempts:
        if a.folder not in traced:
            continue
        counts = _decisions([traced[a.folder][0]])
        by_outcome["total"].update(counts)
        if a.data["pass"] is not None:
            by_outcome["in_passed" if a.data["pass"] else "in_failed"].update(counts)
        for key in counts:
            task_sets[key].add(a.data["task"])
    total = by_outcome["total"]
    rows_b = [[*key, total[key], by_outcome["in_failed"][key], by_outcome["in_passed"][key], len(task_sets[key])]
              for key in sorted(total, key=lambda k: (-total[k], k))]
    ends_c: dict[str, Counter] = defaultdict(Counter)
    for a in attempts:
        ends_c[end_label(a.data)][{True: "passed", False: "failed", None: "unscored"}[a.data["pass"]]] += 1
    rows_c = [[r, c["passed"], c["failed"], c["unscored"]] for r, c in sorted(ends_c.items())]

    def render(shown_b: int) -> str:
        cut = len(rows_b) - shown_b
        return "\n".join([
            f"Attempts of {parent_id}: {len(attempts)}, of which {len(traced)} traced. Means are per traced attempt.",
            "", "A. Per task", "",
            *_table(["task", "class", "attempts", "passed", "stalls", "reopens", "refusals", "deferrals", "unclosed",
                     "rule_errors", "top_refusal", "cost_usd", "end_reasons"], rows_a), "",
            "B. Rule decisions", "",
            *_table(["rule", "hook", "effect", "total", "in_failed", "in_passed", "tasks"], rows_b[:shown_b]),
            *([f"({cut} rule decisions with the smallest totals not shown: size budget)"] if cut else []), "",
            "C. End reasons", "",
            *_table(["end_reason", "passed", "failed", "unscored"], rows_c)]) + "\n"

    # EP-33: table B gives up its smallest rows first; tables A and C are never cut.
    return next((text for n in range(len(rows_b), -1, -1)
                 if len((text := render(n)).encode()) <= FAILURE_DIGEST_BYTES),
                render(0) + "(over the size budget even without table B: tables A and C are never cut)\n")


def _expected(plan: Mapping | None) -> str:
    x = (plan or {}).get("expected")
    if not isinstance(x, Mapping) or not {"rule", "hook", "effect"} <= set(x) or \
            not {"min_count", "max_count"} & set(x):
        return "-"
    bound = f">={x['min_count']}" if "min_count" in x else f"={x['max_count']}"
    return f"{x['rule']}@{x['hook']} {x['effect']}{bound}"


def _changed(version_dir: Path) -> str:
    manifest = _read_json_if(version_dir / "manifest.json") or {}
    return _names(dict.fromkeys(c["key"] for c in manifest.get("changes", [])))


def candidates_table(run_dir: Path, parent_id: str, scores: Mapping[str, Score]) -> str:
    """One row per finished candidate, in id order, the 30 newest kept; the parent's row is marked (04 section 7.4).
    `scores` holds the SC-2 score of every flagged version (`c000` included), as `select.score` computes it; the
    others show their stage 2 total, counted from their attempts as in `tasks/index.md`. Size budget (EP-33): when
    the table is over `CANDIDATES_TABLE_BYTES`, `fixes` and `lost` become counts, then the oldest rows are dropped,
    and the table says so."""
    rows = []
    for cid in _candidate_ids(run_dir):
        cdir = run_dir / "candidates" / cid
        meta = _read_json(cdir / "meta.json")
        if meta["status"] == "in_progress":
            continue
        decision = _read_json_if(cdir / "decision.json") or {}
        if cid in scores:
            score = f"{scores[cid]}"
        else:
            total = _stage2_total(read_attempts(cdir))
            score = f"total {'-' if total is None else total}"
        rows.append([cid + (" <- parent" if cid == parent_id else ""), meta["version_name"], meta.get("parent") or "-",
                     meta.get("outcome") or "-", _expected(_plan(cdir)), score,
                     list(decision.get("fixes") or []), list(decision.get("lost") or []), _changed(cdir / "version")])
    header = ["id", "version", "parent", "outcome", "expected", "score or total", "fixes", "lost", "changed"]

    def render(keep: int, counted: bool) -> str:
        def ids(items: list[str]) -> str:
            return (f"{len(items)} task{'s' * (len(items) != 1)}" if items else "-") if counted else _names(items)

        shown = rows[len(rows) - keep:] if keep else []
        lines = _table(header, [[*r[:6], ids(r[6]), ids(r[7]), r[8]] for r in shown])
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
ATTEMPT_FILES = {"attempt.json", "trial.md", "summary.json", "forum.jsonl", "changes.md", grading.TESTS_MD}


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
    problems = [f"{where}/{e}: not part of an attempt folder"
                for e in sorted(entries - ATTEMPT_FILES - {"sessions", PROMPTS})]
    problems += [f"{where}/{e}: missing" for e in ("attempt.json", "trial.md") if e not in entries]
    if "sessions" in entries and not (adir / "sessions").is_dir():
        problems.append(f"{where}/sessions: not a folder")
    for name in _entries(adir / "sessions"):
        agent = name.removesuffix(".jsonl")
        if name == agent or not AGENT_NAME.fullmatch(agent) or not (adir / "sessions" / name).is_file():
            problems.append(f"{where}/sessions/{name}: not a session file")
    if PROMPTS in entries and not (adir / PROMPTS).is_dir():
        problems.append(f"{where}/{PROMPTS}: not a folder")
    for name in _entries(adir / PROMPTS):
        stem = name.removesuffix(".md")
        if name == stem or not PROMPT_NAME.fullmatch(stem) or not (adir / PROMPTS / name).is_file():
            problems.append(f"{where}/{PROMPTS}/{name}: not a system prompt file")
    if "attempt.json" in entries:
        data = _json_or_none(adir / "attempt.json")
        if not isinstance(data, dict):
            problems.append(f"{where}/attempt.json: does not parse")
        elif (data.get("candidate"), data.get("task"), data.get("attempt")) != (cid, task, n):
            problems.append(f"{where}/attempt.json: names {data.get('candidate')}/{data.get('task')}/"
                            f"attempt-{data.get('attempt')}, not its own folder")
    return problems
