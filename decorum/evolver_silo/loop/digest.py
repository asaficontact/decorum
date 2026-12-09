"""Turn trial folders into the evidence the proposer reads (02 sections 2.2, 3, 5.6 to 5.10; 04 sections 3 to 7).

`digest.py` is the only writer of attempt folders, `trial.md`, `task.md`, `tasks/index.md`, `history.md` and
`task_classes.json`. It copies a fixed allow-list from a trial folder (EA-5, EP-14), scrubs absolute host paths as
it copies (EP-43), and renders deterministically: same inputs, same bytes (EP-18).

The Silo-Bench Evolver runs team trials of Silo-Bench: a few agents, each holding part of the data, exchange messages
over rounds and each submit an answer. A trial's trace is what Silo-Bench's `src/decorum_bridge.py` writes into the
trial's `agent/decorum/`: `summary.json` (the counts under `team`, the rules and the wiring in force),
`transcript.jsonl` (one line per action, in the order the engine applied them), `rule_log.jsonl` (one line per block
by a rule) and one session file per agent (`sessions/agent-<i>/agent-<i>.jsonl`). Nothing else of the trial folder is
read or copied: not the engine's own files (`case/`, which holds the expected answers), not `job.json`,
`bridge.log`, `record.json` or `kernel_exit.json`. `trial.md` shows the signals, the rules and the wiring in force,
one row per agent and the actions round by round; the failure digest, the candidates table and the activity table
show behaviour counts (`loop/behaviour.py`).

Task classes (CLS-*) and scores (SC-*) are computed by `select.py`; the functions here take them as inputs.
"""

from __future__ import annotations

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
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from loop import behaviour, dataset_file, paths
from loop.atomic import fsync_dir, fsync_file, write_text_atomic as _write_atomic
from loop.render_session import clip, split_lines

log = logging.getLogger(__name__)

STAGE_LETTERS = {"noise": "n", "canary": "c", "full": "f", "confirm": "k", "sentinel": "s", "fresh": "r"}
SENTINEL_KINDS = ("treatment", "always")
CLASSES = ("never", "flaky", "always", "unknown")  # the order of failure digest table A
AGENT_NAME = re.compile(r"agent-(0|[1-9][0-9]?)")  # a session folder: `agent-<i>`, i the agent's number
MAX_AGENTS = behaviour.MAX_AGENT + 1
ATTEMPT_DIR = re.compile(r"attempt-([1-9][0-9]*)")
CANDIDATE_ID = re.compile(r"c[0-9]{3}")  # EA-11
SUMMARY, TRANSCRIPT, RULE_LOG = "summary.json", "transcript.jsonl", "rule_log.jsonl"  # copied, with the sessions


def session_rel(agent: str) -> str:
    """Where an attempt folder keeps an agent's session: `sessions/<agent>/<agent>.jsonl`, `<agent>` being the
    folder name `agent-<i>`, one file per agent folder as in the trial, so `loop/behaviour.py` and the gates read an
    attempt folder as they read a trial's `agent/decorum/`."""
    return f"sessions/{agent}/{agent}.jsonl"


# The clip limits of trial.md, in characters (EP-22)
CLIP_POST = 600  # a message's text
CLIP_SHOWN = 400  # what a blocked agent was shown; why an action had no effect
CLIP_ANSWER = 200  # a submitted answer, as JSON
CLIP_REPLY = 200  # a reply with no readable tool call; the error of a failed model call or rule check
CLIP_SMALL = 120  # each of the four above once the trial.md budget squeezes the texts
CLIP_TABLE_ANSWER = 80  # the answer in the agents table
CLIP_LONG = 400  # the pairs of a wiring
CLIP_SHORT = 300  # a rule's statement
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
    """A trace of another harness or mode than a Silo-Bench team run (EP-17): this Evolver reads no other."""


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
    """`tasks/<task>/task.md`: the task's id, its task type (`task_meta` `repo`, `silo-bench/<task type>`) and the
    instruction text (what the agents are asked, without any agent's data or the answer) only, byte-identical in
    every candidate (EP-13)."""
    if task not in dataset.tasks:
        raise ValueError(f"{task} is not a task of the EVOLVE dataset {dataset.ref}; it gets no evidence (EP-13)")
    path = task_dir / "task.md"
    if not path.is_file():
        kind = dataset.task_meta[task]["repo"]
        _write_atomic(path, f"# {task}\n\ntask type: {kind}\n\n{dataset_file.task_text(dataset.benchmark, task)}")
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

    `backend_label` is `results.json` `backend` (`local` or `faux`). A trial whose cost is unknown (null: it left
    no summary) on a backend other than `faux` is charged `fallback_usd` (`eval.fallback_trial_cost_usd`, which
    must be above 0, so an estimate is never 0, EA-25). A recorded cost is taken as it is, 0 included: a team run's
    cost is its tokens times the prices the run was given, and a run on a model server of your own, or on the
    scripted stand-in, costs nothing. (The rules Evolver charges the fallback for a recorded 0 too, because a paid
    API trial that reports 0 has lost its cost; here that would bill every free run.)"""
    if not fallback_usd > 0:
        raise ValueError(f"the fallback trial cost must be positive, not {fallback_usd}")
    usd = trial.get("cost_usd")
    if backend_label == "faux":
        return float(usd or 0.0), "results"
    if usd is None or usd < 0:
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
    """Parse `summary.json`. A number written as `2.0` reads as the integer 2, so a count is an integer whichever way
    the writer printed it."""
    return json.loads(text, parse_float=_integral)


def _real_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


_PAIR = re.compile(r"(0|[1-9][0-9]?)->(0|[1-9][0-9]?)")  # a key of `by_pair`: `<sender>-><recipient>`


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0


def _is_amount(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _counts_fit(record: object, key: re.Pattern | None = None) -> bool:
    """A mapping of names to counts (`{"hear_before_finalize": 3}`); with `key`, every name matches it."""
    return isinstance(record, dict) and all(_is_count(n) and (key is None or key.fullmatch(name))
                                            for name, n in record.items())


def _summary_fits(s: object) -> bool:
    """Whether a parsed `summary.json` is a Silo-Bench summary with every field the loop reads in the shape it reads
    it: validity, end reason, the number of agents, the counts under `team` (also read by `behaviour.py`), the rules
    and the wiring. A summary that does not fit is not archived, so no later reader (gates, digest, tables) can fail
    on it."""
    try:
        team, wiring = s["team"], s["wiring"]
        return (s["harness"] == "silo-bench" and s["mode"] == "silo"
                and all(isinstance(s[k], str) for k in ("validity", "end_reason")) and isinstance(s["valid"], bool)
                and _is_count(s["task"]["n_agents"]) and 1 <= s["task"]["n_agents"] <= MAX_AGENTS
                and all(isinstance(team[k], bool) for k in ("success", "timed_out"))
                and all(_is_count(team[k]) for k in ("rounds", "agents_finalized", "tokens_in", "tokens_out", "replies",
                                                     "unparsed_replies"))
                and all(_is_amount(team[k]) for k in ("partial_score", "agents_correct"))
                and isinstance(team["failure_labels"], list)
                and all(isinstance(label, str) for label in team["failure_labels"])
                and _counts_fit(team["actions"])
                and _is_count(team["messages"]["sent"]) and _counts_fit(team["messages"]["by_pair"], _PAIR)
                and _counts_fit(team["blocks"]["by_rule"]) and _counts_fit(team["blocks"]["by_pair"], _PAIR)
                and isinstance(s["rules"], list)
                and all(isinstance(r, dict) and _is_count(r["max_blocks"])
                        and all(isinstance(r[k], str) for k in ("name", "applies_to", "statement")) for r in s["rules"])
                and isinstance(wiring["edges"], list)
                and all(isinstance(e, list) and len(e) == 2 and all(_is_count(a) for a in e) for e in wiring["edges"])
                and isinstance(wiring["complete"], bool) and isinstance(wiring["prompt_changes"], list)
                and all(isinstance(a, str) for a in wiring["prompt_changes"]))
    except (KeyError, TypeError, AttributeError):
        return False


def _events(text: str) -> list[tuple[int, dict]]:
    """The actions of a `transcript.jsonl` as `(line, action)`, the line 1-based, in file order (the order the engine
    applied them). Raises `ValueError` when a line is not an action: a JSON object with a round, an agent number and
    an action name."""
    events = []
    for n, raw in enumerate(split_lines(text), 1):
        if not raw.strip():
            continue
        try:
            event = json.loads(raw)
        except ValueError:
            event = None
        if not (isinstance(event, dict) and _is_count(event.get("round")) and _is_count(event.get("agent"))
                and isinstance(event.get("action"), str)):
            raise ValueError(f"line {n} is not an action (a JSON object with round, agent and action)")
        events.append((n, event))
    return events


@dataclass
class _Trace:
    """What `write_attempt` copies from a trial folder: each file's scrubbed text, None for a file that is not
    copied. `summary` is the parsed `summary_text`. A `summary.json` or `transcript.jsonl` that is present but not
    readable (not strict UTF-8 or not JSON, not the shape of `_summary_fits`; a transcript line that is not an
    action) is not copied and is named in `unreadable`."""

    summary_text: str | None
    summary: dict | None
    transcript_text: str | None
    rule_log_text: str | None
    sessions: dict[str, str]
    unreadable: list[str]


def _read_trace(trial_dir: Path, prefixes: Mapping[str, str], warnings: list[str]) -> _Trace:
    """`summary.json`, `transcript.jsonl`, `rule_log.jsonl` and the one `.jsonl` of each `sessions/agent-<i>/`, by a
    fixed list: nothing else of the trial folder is opened. A summary of another harness or mode (`harness` set and
    not `silo-bench`, `mode` set and not `silo`) raises `TraceSchemaError`."""
    try:
        summary_text = _read_trace_file(trial_dir / SUMMARY, prefixes, warnings, errors="strict")
        summary = load_summary(summary_text) if summary_text is not None else None
    except ValueError:  # UnicodeDecodeError and JSONDecodeError
        summary_text, summary = "", None
    if isinstance(summary, dict) and (summary.get("harness", "silo-bench") != "silo-bench"
                                      or summary.get("mode", "silo") != "silo"):
        raise TraceSchemaError(f"summary.json is not the trace of a Silo-Bench team run (EP-17): {trial_dir}")
    unreadable = []
    if summary_text is not None and not _summary_fits(summary):
        _warn(warnings, f"summary.json is not a Silo-Bench summary the loop can read; not copied: {trial_dir}")
        summary_text, summary, unreadable = None, None, [SUMMARY]
    transcript_text = _read_trace_file(trial_dir / TRANSCRIPT, prefixes, warnings)
    if transcript_text is not None:
        try:
            _events(transcript_text)
        except ValueError as e:
            _warn(warnings, f"transcript.jsonl is not readable ({e}); not copied: {trial_dir}")
            transcript_text, unreadable = None, [*unreadable, TRANSCRIPT]
    rule_log_text = _read_trace_file(trial_dir / RULE_LOG, prefixes, warnings)
    sessions: dict[str, str] = {}
    root = trial_dir / "sessions"
    for agent in sorted(_listdir(root), key=_natural_key) if _real_dir(root) else []:
        folder = root / agent
        named = AGENT_NAME.fullmatch(agent) and _real_dir(folder)  # no file of any other folder is opened
        files = [f for f in _listdir(folder) if f.endswith(".jsonl")] if named else []
        text = _read_trace_file(folder / files[0], prefixes, warnings) if len(files) == 1 else None
        if text is None:
            _warn(warnings, f"contract breach (EP-15): sessions/{agent}/ is not an agent folder (agent-<i>) with "
                            f"exactly one .jsonl file; the attempt is written without that session: {trial_dir}")
            continue
        sessions[agent] = text
    return _Trace(summary_text, summary, transcript_text, rule_log_text, sessions, unreadable)


def _write_bytes(path: Path, text: str) -> None:
    """A file of a new attempt folder, flushed to disk (EA-10): the folder is renamed into place only after all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.encode("utf-8", errors="surrogateescape"))
        fsync_file(f)


class Written(NamedTuple):
    """A new attempt folder and the warnings met while writing it (for `evolve.log`)."""

    folder: Path
    warnings: list[str]


def write_attempt(trial: Mapping, dest: Path, stage: str, n: int, *, call: Call,
                  sentinel_kind: str | None = None) -> Written:
    """Write `<dest>/tasks/<task>/attempt-<n>/` for one `results.json` trial entry, and `task.md` if missing.

    `dest` is the candidate folder `candidates/<cNNN>` (for a sentinel or drift re-run attempt: the parent's).
    `trial["trial_dir"]` (the trial's `agent/decorum/`) must be absolute. Copies only `summary.json`,
    `transcript.jsonl`, `rule_log.jsonl` and each agent's one session file (as `session_rel(agent)`:
    `sessions/agent-0/agent-0.jsonl`, ...), scrubbed (EP-43); never the engine's `case/` (it holds the expected
    answers), `job.json`, `bridge.log`, `record.json`, `kernel_exit.json` or a file of `verifier/`. Writes
    `attempt.json` and `trial.md` (04 section 6). The folder is built as `attempt-<n>.tmp/`, every file and the
    folder flushed to disk, and renamed when complete (EA-10); a finished folder is never rewritten (EP-16).
    Idempotency on `attempt.json` `source` is the caller's (`archive.add_attempts`, EA-14). Returns the attempt
    folder and the warnings, which are also logged.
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
    trace = _read_trace(trial_dir, _scrub_prefixes(trial_dir, call.host_paths), warnings)
    trial_md = _trial_md(record, trace, trial_dir, warnings)
    write_task_md(task, task_dir, call.dataset)
    tmp = task_dir / f"attempt-{n}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        for name, text in ((SUMMARY, trace.summary_text), (TRANSCRIPT, trace.transcript_text),
                           (RULE_LOG, trace.rule_log_text)):
            if text is not None:
                _write_bytes(tmp / name, text)
        for agent, text in trace.sessions.items():
            _write_bytes(tmp / session_rel(agent), text)
        _write_bytes(tmp / "attempt.json", _json_text(record))
        _write_bytes(tmp / "trial.md", trial_md)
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


def _trial_md(record: Mapping, trace: _Trace, trial_dir: Path, warnings: list[str]) -> str:
    """`trial.md` of a new attempt. A trial is traced when its `summary.json` fits and its `transcript.jsonl` is
    readable; one whose trace is missing, unreadable or does not render gets the short form, so one bad trace never
    blocks collection (EA-19). A trace of another harness is an error (EP-17)."""
    missing = [name for name, text in ((SUMMARY, trace.summary_text), (TRANSCRIPT, trace.transcript_text))
               if text is None and name not in trace.unreadable]
    if trace.unreadable or missing:
        why = [f"{' and '.join(missing)} missing"] if missing else []
        why += [f"{' and '.join(trace.unreadable)} not readable"] if trace.unreadable else []
        return render_untraced(record, f"No usable trial output: {'; '.join(why)}")
    try:
        return render_trial(record, trace.transcript_text, trace.summary, trace.sessions, trace.rule_log_text)
    except TraceSchemaError:
        raise
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        _warn(warnings, f"the trace does not render ({type(e).__name__}: {e}); trial.md has the short form: "
                        f"{trial_dir}")
        return render_untraced(record, "The trace does not render (see summary.json, transcript.jsonl and the "
                                       "sessions)")


# --------------------------------------------------------------------------------------------------------------------
# trial.md (04 section 6)

END_REASONS = {  # `end_reason` in words
    "all_finalized": "every agent submitted an answer",
    "round_limit": "the round limit was reached before every agent had submitted",
    "agents_halted": "an agent was halted after a failed model call, so not every agent submitted",
    "stopped": "the run stopped before every agent had submitted",
    "model_server_lost": "the model server was lost",
}
FAILURE_LABELS = {  # `team.failure_labels` in words (Silo-Bench `src/transcript.py`)
    "premature_submission": "an agent finalized with unread messages waiting, or before hearing from any other agent",
    "consensus_failure": "the agents finalized two or more different answers",
    "computation_error": "every agent finalized and the result is wrong",
}


def _heading(attempt: Mapping) -> str:
    return f"# {attempt['task']} · {attempt['candidate']} · attempt {attempt['attempt']}"


def _status_line(attempt: Mapping) -> str:
    return (f"stage {attempt['stage']} · **{result_label(attempt)}** · {attempt['validity']}"
            f" · end {end_label(attempt)} · ${_half_up(attempt['cost_usd'], 2)} · {_mmss(attempt['duration_sec'])}")


def render_untraced(attempt: Mapping, why: str) -> str:
    """The three-line `trial.md` of an attempt whose trace cannot be rendered: no trial output (EP-12; 04
    decision 9), a missing file, or a trace that does not parse. `why` says which."""
    return f"{_heading(attempt)}\n{_status_line(attempt)}\n{why}; infra_reason {attempt['infra_reason'] or 'none'}.\n"


@dataclass
class _Entry:
    """One line of trial.md's Rounds section: an action of the transcript, or a note read from a session file or
    the rule log (a lost turn, a halted agent, a rule check that failed)."""

    round: int
    line: int  # 1-based line of transcript.jsonl; 0 for a note (its text names its own file and line)
    kind: str  # "post" | "read" | "wait" | "finalize" | "other", or a note: "lost_turn" | "halt" | "rule_error"
    blocked: bool
    keep: bool  # an accepted finalize or a halted agent: never dropped (EP-23)
    text: str


def _omitted(stretch: list[_Entry]) -> _Entry:
    kinds = Counter(e.kind for e in stretch)
    lines = [e.line for e in stretch if e.line]
    rounds = sorted({e.round for e in stretch})
    where = f"round {rounds[0]}" if len(rounds) == 1 else f"rounds {rounds[0]}-{rounds[-1]}"
    if lines:
        where += f", transcript.jsonl L{min(lines)}-L{max(lines)}"
    named = ("post", "read", "wait", "finalize", "lost_turn")
    marker = (f"[{len(stretch)} entries omitted, {where}: {kinds['post']} posts, {kinds['read']} reads, "
              f"{kinds['wait']} waits, {kinds['finalize']} finalize attempts, {kinds['lost_turn']} lost turns, "
              f"{len(stretch) - sum(kinds[k] for k in named)} others; {sum(1 for e in stretch if e.blocked)} blocked]")
    return _Entry(stretch[0].round, 0, "omitted", False, False, marker)


def _middle_drop(entries: list[_Entry], head: int = TIMELINE_HEAD, tail: int = TIMELINE_TAIL) -> list[_Entry]:
    """EP-23 (D12): drop every entry between the first `head` and the last `tail` (100 each) except accepted
    finalizes and halted agents; one marker line takes the place of each dropped stretch."""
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


def _size(text: str) -> int:
    return len(text.encode("utf-8", errors="surrogateescape"))


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _tally(counts: Mapping[str, int]) -> str:
    """`a 2, b 1` for a mapping of names to counts, in natural name order (`0->2` before `0->10`)."""
    return ", ".join(f"{name} {counts[name]}" for name in sorted(counts, key=_natural_key))


def _json_line(value: object, limit: int) -> str:
    return clip(json.dumps(value, ensure_ascii=False, default=str), limit)


def _shown(result: object) -> str | None:
    """What a tool result told the agent in words: its `message`, else its `error`, else its `status`."""
    if not isinstance(result, Mapping):
        return None
    return next((str(result[k]) for k in ("message", "error", "status") if isinstance(result.get(k), str)), None)


def _action_entry(line: int, e: Mapping, small: bool) -> _Entry:
    """A transcript action as a Rounds entry: who did what, and what came of it when it was blocked or had no
    effect. With `small`, the texts are clipped at `CLIP_SMALL`."""
    def limit(normal: int) -> int:
        return CLIP_SMALL if small else normal

    action, blocked = e["action"], e.get("blocked")
    if action == "post":
        to, text = e.get("to"), e.get("text")
        what = (f"posts to {to if _is_count(to) else '?'}: "
                f"{_quote(None if text is None else str(text), limit(CLIP_POST))}")
    elif action == "read":
        senders = Counter(s for s in e.get("senders") or [] if _is_count(s))
        who = ", ".join(f"{s} (x{n})" if n > 1 else str(s) for s, n in sorted(senders.items()))
        what = f"reads {_plural(sum(senders.values()), 'message')}" + (f" from {who}" if who else "")
    elif action == "wait":
        what = "waits"
    elif action == "finalize":
        what = f"finalizes with {_json_line(e.get('answer'), limit(CLIP_ANSWER))}"
    else:
        action, what = "other", f"calls the unknown tool {clip(str(e.get('tool')), 60)}"
    told = _shown(e.get("result"))
    if isinstance(blocked, Mapping):
        hook = (f"the wiring ({e['agent']}->{e.get('to')})" if blocked.get("hook") == "wiring"
                else f"{blocked.get('hook')} {blocked.get('name')}")
        outcome = f" · **BLOCKED** by {hook}, shown: {_quote(told, limit(CLIP_SHOWN))}"
    elif e.get("ok") is True:
        outcome = " · **ACCEPTED**" if action == "finalize" else ""
    else:
        outcome = " · no effect" + (f": {_quote(told, limit(CLIP_SHOWN))}" if told else "")
    return _Entry(e["round"], line, action, isinstance(blocked, Mapping),
                  action == "finalize" and e.get("ok") is True, f"- `L{line}` agent {e['agent']} {what}{outcome}")


def _session_notes(agent: str, text: str, small: bool) -> list[_Entry]:
    """What one agent's session file shows and the transcript does not, as Rounds entries: each reply the engine
    found no tool call in (an assistant message with no `tool_call` line before the next one: the agent lost that
    turn), each failed model call (the agent is halted from then on) and each rule check that failed."""
    limit = CLIP_SMALL if small else CLIP_REPLY
    number, where = agent.rpartition("-")[2], session_rel(agent)
    notes: list[_Entry] = []
    reply: tuple[int, int, Mapping] | None = None  # the last reply no tool call has followed yet: line, round, message

    def lost_turn() -> None:
        if reply is not None:
            n, rnd, message = reply
            notes.append(_Entry(rnd, 0, "lost_turn", False, False,
                                f"- agent {number} replies with no readable tool call and loses the turn (finish "
                                f"reason {message.get('finish_reason') or '-'}) · {where}:L{n}: "
                                f"{_quote(str(message.get('content', '')), limit)}"))

    for n, raw in enumerate(split_lines(text), 1):
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        kind, rnd = obj.get("type"), obj["round"] if _is_count(obj.get("round")) else 0
        message = obj.get("message")
        if kind == "message" and isinstance(message, dict) and message.get("role") == "assistant":
            lost_turn()
            reply = (n, rnd, message)
        elif kind == "tool_call":
            reply = None
        elif kind == "error":
            notes.append(_Entry(rnd, 0, "halt", False, True,
                                f"- agent {number} is **HALTED**: its model call failed (kind "
                                f"{obj.get('kind') or '-'}, status {obj.get('status') or '-'}) · {where}:L{n}: "
                                f"{_quote(str(obj.get('error', '')), limit)}"))
        elif kind == "rule_error":
            notes.append(_Entry(rnd, 0, "rule_error", False, False,
                                f"- a check of rule {obj.get('rule')} failed on an action of agent {number} and did "
                                f"not block it · {where}:L{n}: {_quote(str(obj.get('error', '')), limit)}"))
    lost_turn()
    return notes


def _rule_log_notes(rule_log_jsonl: str, small: bool) -> list[_Entry]:
    """The `error` lines of `rule_log.jsonl` as Rounds entries: a rule check that raised or returned something other
    than true or false, which lets the action go ahead."""
    notes = []
    for n, raw in enumerate(split_lines(rule_log_jsonl), 1):
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("kind") == "error":
            notes.append(_Entry(obj["round"] if _is_count(obj.get("round")) else 0, 0, "rule_error", False, False,
                                f"- a check of rule {obj.get('rule')} failed on a {obj.get('action')} of agent "
                                f"{obj.get('agent')} and did not block it · {RULE_LOG}:L{n}: "
                                f"{_quote(str(obj.get('error', '')), CLIP_SMALL if small else CLIP_REPLY)}"))
    return notes


def _round_entries(events: list[tuple[int, dict]], sessions: Mapping[str, str], rule_log_jsonl: str | None,
                   small: bool) -> list[_Entry]:
    """The Rounds entries in order: per round the actions as the engine applied them, then the notes of that round
    (the rule log's, then each agent's)."""
    actions = [_action_entry(line, e, small) for line, e in events]
    notes = _rule_log_notes(rule_log_jsonl or "", small)
    for agent in sorted(sessions, key=_natural_key):
        notes += _session_notes(agent, sessions[agent], small)
    by_round: dict[int, list[_Entry]] = defaultdict(list)
    for entry in [*actions, *notes]:
        by_round[entry.round].append(entry)
    return [entry for rnd in sorted(by_round) for entry in by_round[rnd]]


def _round_lines(entries: list[_Entry]) -> list[str]:
    """The entries under one `### Round <r>` line per round; a marker of dropped entries stands between rounds."""
    lines: list[str] = []
    current = None
    for entry in entries:
        if entry.kind == "omitted":
            current = None
        elif entry.round != current:
            current = entry.round
            lines.append(f"### Round {current}")
        lines.append(entry.text)
    return lines or ["No action was recorded."]


def _signals(attempt: Mapping, summary: Mapping, rule_errors: int) -> list[str]:
    """The Signals section: what the trial was and how it went, one line per signal, from `summary.json`;
    `rule_errors` is the number of rule checks the trace shows failing."""
    team, task = summary["team"], summary["task"]
    halted = team.get("halted_agents") if _is_count(team.get("halted_agents")) else 0
    by_rule, by_pair = team["blocks"]["by_rule"], team["blocks"]["by_pair"]
    max_rounds = (summary.get("silo") or {}).get("max_rounds")
    end = end_label(attempt)
    labels = [f"{label} ({FAILURE_LABELS[label]})" if label in FAILURE_LABELS else label
              for label in team["failure_labels"]]
    return [
        f"- result: {result_label(attempt)} ({summary['validity']})",
        f"- team: {_plural(task['n_agents'], 'agent')}, task type {task.get('task_type') or '-'}; each agent submits "
        f"{'its own part of the result' if task.get('segmented') else 'the same answer'}",
        f"- end: {end}" + (f" ({END_REASONS[end]})" if end in END_REASONS else ""),
        f"- rounds: {team['rounds']}" + (f" of {max_rounds} allowed" if _is_count(max_rounds) else ""),
        f"- agents finalized: {team['agents_finalized']} of {task['n_agents']}"
        + (f" ({halted} halted after a failed model call)" if halted else ""),
        f"- agents with the right answer: {_half_up(_exact(team['agents_correct']) * 100, 0)}%",
        f"- partial score: {_half_up(team['partial_score'], 2)}",
        f"- failure labels: {'; '.join(labels) or 'none'}",
        f"- messages delivered: {team['messages']['sent']}",
        f"- blocks by rule: {sum(by_rule.values())}" + (f" ({_tally(by_rule)})" if by_rule else ""),
        f"- blocks by the wiring: {sum(by_pair.values())}"
        + (f" (sender->recipient: {_tally(by_pair)})" if by_pair else ""),
        f"- replies: {team['replies']}, of which {team['unparsed_replies']} held no readable tool call (a lost turn "
        "each)",
        f"- rule checks that failed: {rule_errors}",
        f"- tokens: {team['tokens_in']} in, {team['tokens_out']} out",
    ]


def _rules_section(summary: Mapping) -> list[str]:
    rules = summary["rules"]
    if not rules:
        return ["None: the rulebook holds no rule."]
    mode = ("a rule blocks the action it guards while its check says no, each agent at most `max blocks` times"
            if summary.get("rule_mode") == "enforce" else "the agents are shown the statements; no action is blocked")
    return [f"Rule mode {summary.get('rule_mode') or '-'}: {mode}.",
            *_table(["rule", "guards", "max blocks", "statement"],
                    [[r["name"], r["applies_to"], r["max_blocks"], clip(r["statement"], CLIP_SHORT)] for r in rules])]


def _wiring_section(summary: Mapping) -> list[str]:
    wiring, n = summary["wiring"], summary["task"]["n_agents"]
    pairs = n * (n - 1) // 2
    edges = ", ".join(f"{a}-{b}" for a, b in sorted(map(tuple, wiring["edges"])))
    if wiring["complete"]:
        who = f"Every pair of the {_plural(n, 'agent')} may message each other ({_plural(pairs, 'pair')})."
    else:
        who = (f"{len(wiring['edges'])} of the {_plural(pairs, 'pair')} of agents may message each other, in both "
               f"directions: {clip(edges, CLIP_LONG) or 'none'}. A message between any other two agents is blocked.")
    changed = sorted(wiring["prompt_changes"], key=_natural_key)
    return [who, "Prompt changes: " + (f"agents {', '.join(changed)} (text added to their prompts: `wiring.json` of "
                                       f"the version, and the first lines of their session files)." if changed
                                       else "none.")]


def _agents_table(summary: Mapping, events: list[tuple[int, dict]], sessions: Mapping[str, str]) -> list[str]:
    """One row per agent, counted from the transcript: messages it sent that were delivered, messages it read, how
    often it was blocked, the round its answer was accepted in and that answer."""
    sent, read, by_rule, by_wiring = Counter(), Counter(), Counter(), Counter()
    final: dict[int, tuple[int, object]] = {}
    for _, e in events:
        agent, blocked = e["agent"], e.get("blocked")
        if isinstance(blocked, Mapping):
            (by_wiring if blocked.get("hook") == "wiring" else by_rule)[agent] += 1
        elif e["action"] == "post" and e.get("ok") is True:
            sent[agent] += 1
        elif e["action"] == "read" and e.get("ok") is True:
            read[agent] += len(e.get("senders") or [])
        elif e["action"] == "finalize" and e.get("ok") is True:
            final.setdefault(agent, (e["round"], e.get("answer")))
    named = {int(a.rpartition("-")[2]) for a in sessions if AGENT_NAME.fullmatch(a)}
    rows = []
    for agent in sorted({*range(summary["task"]["n_agents"]), *named, *(e["agent"] for _, e in events)}):
        blocks = by_rule[agent] + by_wiring[agent]
        rows.append([agent, sent[agent], read[agent],
                     f"{blocks} (rule {by_rule[agent]}, wiring {by_wiring[agent]})" if blocks else 0,
                     final[agent][0] if agent in final else "-",
                     _json_line(final[agent][1], CLIP_TABLE_ANSWER) if agent in final else "-"])
    return _table(["agent", "messages sent", "messages read", "times blocked", "finalized in round", "answer"], rows)


def render_trial(attempt: Mapping, transcript_jsonl: str, summary: Mapping, sessions: Mapping[str, str],
                 rule_log_jsonl: str | None = None) -> str:
    """`trial.md` of a Silo-Bench team trial from the content of `attempt.json`, the copied `transcript.jsonl`, the
    copied `summary.json` (parsed) and the copied session files by agent folder name (`agent-0`, ...); with
    `rule_log_jsonl` (the copied `rule_log.jsonl`), the rule checks that failed are shown too. Sections: Signals,
    Rules in force, Wiring, Agents, Rounds, Files. Over `TRIAL_MD_BUDGET` bytes, the Rounds section first drops its
    middle (`_middle_drop`), then clips its texts shorter; the status line says which (`reduced: ...`). A summary
    of another harness raises `TraceSchemaError`; a transcript line that is not an action raises `ValueError`.
    Same inputs, same bytes (EP-18)."""
    if summary.get("harness") != "silo-bench" or summary.get("mode") != "silo":
        raise TraceSchemaError("render_trial renders Silo-Bench team trials only (summary.json harness silo-bench, "
                               "mode silo)")
    events = _events(transcript_jsonl)
    names = sorted(sessions, key=_natural_key)
    status = f"{_status_line(attempt)} · mode silo · version {(summary.get('version') or {}).get('name') or '-'}"
    files = " · ".join([SUMMARY, f"{TRANSCRIPT} ({_plural(len(split_lines(transcript_jsonl)), 'line')})",
                        *([f"{RULE_LOG} ({_plural(len(split_lines(rule_log_jsonl)), 'line')})"]
                          if rule_log_jsonl is not None else []),
                        *(f"{session_rel(a)} ({_plural(len(split_lines(sessions[a])), 'line')})" for a in names)])
    folder = f"evidence/candidates/{attempt['candidate']}/tasks/{attempt['task']}/attempt-{attempt['attempt']}"
    full = _round_entries(events, sessions, rule_log_jsonl, False)
    head = ["## Signals", *_signals(attempt, summary, sum(1 for e in full if e.kind == "rule_error")), "",
            "## Rules in force", *_rules_section(summary), "",
            "## Wiring", *_wiring_section(summary), "",
            "## Agents", *_agents_table(summary, events, sessions), "",
            "## Rounds",
            "One line per action, in the order the engine applied them; `L<n>` is the action's line in "
            "transcript.jsonl. What an agent does in a round reaches the others in the next round.", ""]
    tail = ["", "## Files", files,
            *([f"{RULE_LOG}: one line per block by a rule, with the counts its check saw (`view`), and one per rule "
               "check that failed."] if rule_log_jsonl is not None else []),
            ("An agent's prompt, replies and tool results: python3 render_session.py "
             f"{folder}/sessions/agent-<i>/agent-<i>.jsonl") if names else "No session file was copied.", ""]

    def assemble(entries: list[_Entry], reduced: str) -> str:
        return "\n".join([_heading(attempt), status + (f" · reduced: {reduced}" if reduced else ""), "",
                          *head, *_round_lines(entries), *tail])

    text = assemble(full, "")
    if _size(text) <= TRIAL_MD_BUDGET:
        return text
    for keep in (TIMELINE_HEAD, TIMELINE_HEAD // 2, TIMELINE_HEAD // 4):  # the first and last 100, then 50, then 25
        text = assemble(_middle_drop(full, keep, keep), "middle")
        if _size(text) <= TRIAL_MD_BUDGET:
            return text
    small = _round_entries(events, sessions, rule_log_jsonl, True)
    text = assemble(_middle_drop(small, TIMELINE_HEAD // 4, TIMELINE_HEAD // 4), "middle,texts")
    if _size(text) <= TRIAL_MD_BUDGET:
        return text
    return text.replace(" · reduced: middle,texts\n", " · reduced: middle,texts,over\n", 1)


# --------------------------------------------------------------------------------------------------------------------
# Reading the archive


@dataclass(frozen=True)
class Attempt:
    """One finished attempt folder and its `attempt.json`."""

    folder: Path
    data: Mapping

    @property
    def traced(self) -> bool:
        """04 section 7.3, for a team trial: the folder holds `summary.json` and `transcript.jsonl` (`write_attempt`
        copies each only when it is readable)."""
        return (self.folder / SUMMARY).is_file() and (self.folder / TRANSCRIPT).is_file()

    def summary(self) -> dict:
        return load_summary((self.folder / SUMMARY).read_text(encoding="utf-8"))

    def profile(self) -> dict:
        """The trial's behaviour at a glance (`behaviour.profile`: rounds, messages delivered, blocks by rule and by
        the wiring, actions, replies, agents finalized, failure labels), read from the copied `summary.json`."""
        return _profile(self.folder)

    def events(self) -> list[dict]:
        """The actions of the copied `transcript.jsonl`, in order; [] when the folder has none. A line that is not a
        JSON object is skipped."""
        events = []
        path = self.folder / TRANSCRIPT
        if not path.is_file():
            return events
        for line in split_lines(path.read_bytes().decode("utf-8", errors="replace")):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and isinstance(event.get("action"), str):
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
# tasks/index.md, history.md, task_classes.json, the behaviour-activity table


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


def _profile(folder: Path) -> dict:
    """`behaviour.profile` of an attempt (or trial) folder: the counts of its `summary.json` `team`."""
    return behaviour.profile(folder)


# The behaviour metrics of the tables, in order: (name, how to read it from a profile). Rows per rule that blocked and
# per failure label follow.
BEHAVIOUR_METRICS: tuple[tuple[str, object], ...] = (
    ("rounds", lambda p: p["rounds"]),
    ("messages delivered", lambda p: p["messages"]),
    ("rule blocks", lambda p: p["rule_blocks"]),
    ("wiring blocks", lambda p: p["wiring_blocks"]),
    ("replies with no tool call", lambda p: p["unparsed_replies"]),
    ("timed out", lambda p: p["timed_out"]),
    ("agents finalized", lambda p: p["agents_finalized"]),
    ("post actions", lambda p: p["actions"]["post"]),
    ("read actions", lambda p: p["actions"]["read"]),
    ("wait actions", lambda p: p["actions"]["wait"]),
    ("finalize actions", lambda p: p["actions"]["finalize"]),
    ("replies", lambda p: p["replies"]),
)


def behaviour_counts(prof: Mapping) -> dict[str, int]:
    """One profile as `{metric: count}`: the fixed metrics, then `rule blocks rule=<name>` per rule that blocked and
    `failure label=<label>` per failure label of the trial (1 each)."""
    counts = {name: int(read(prof)) for name, read in BEHAVIOUR_METRICS}
    counts.update({f"rule blocks rule={rule}": n for rule, n in sorted(prof["by_rule"].items())})
    counts.update({f"failure label={label}": n for label, n in sorted(prof["failure_labels"].items())})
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
    noise attempts (`behaviour_counts`). A second call with the same inputs leaves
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
        f"Sums over {len(attempts)} traced attempts ({scope}) of the counts read from `summary.json` `team` "
        "(`loop/behaviour.py`); one column per `evaluate.sh` call.", "", *_table(header, rows)]) + "\n"
    _write_atomic(dest, text)
    return dest


write_rule_activity = write_behaviour_activity  # the name this table has in `decorum/evolver`, kept for callers


# --------------------------------------------------------------------------------------------------------------------
# Failure digest and candidates table (04 sections 7.3, 7.4)


def _mean(total: int, n: int) -> str:
    return _half_up(Fraction(total, n), 1) if n else "-"


TABLE_A_METRICS = ("rounds", "messages delivered", "rule blocks", "wiring blocks", "replies with no tool call",
                   "agents finalized")
TABLE_A_LABELS = ("rounds", "messages", "rule_blocks", "wiring_blocks", "lost_turns", "finalized")
_LABEL = "failure label="  # the prefix of a failure label's metric in `behaviour_counts`


def failure_digest(run_dir: Path, parent_id: str, classes: Mapping[str, str]) -> str:
    """How the parent fails, in counts only, from its attempt folders (04 section 7.3; EP-28): A, per task, the
    behaviour means per traced attempt, the traced attempts that hit the round limit and the failure labels with the
    attempts carrying each; B, each behaviour metric in failed against passed attempts; C, end reasons. `classes`
    maps every EVOLVE task to the parent's class, as in its `tasks/index.md`."""
    attempts = read_attempts(run_dir / "candidates" / parent_id)
    grouped = _by_task(attempts)
    counts_of = {a.folder: behaviour_counts(a.profile()) for a in attempts if a.traced}
    tasks = sorted(_evolve(run_dir)["tasks"], key=lambda t: (CLASSES.index(classes[t]), t))
    rows_a = []
    for task in tasks:
        mine = grouped.get(task, [])
        scored = [a for a in mine if a.data["scored"]]
        trace = [counts_of[a.folder] for a in mine if a.folder in counts_of]
        sums: Counter = Counter()
        for c in trace:
            sums.update(c)
        labels = ", ".join(f"{k.removeprefix(_LABEL)} x{sums[k]}" for k in sorted(sums) if k.startswith(_LABEL))
        ends = Counter(end_label(a.data) for a in mine)
        rows_a.append([task, classes[task], f"{len(scored)}/{len(mine)}", sum(1 for a in scored if a.data["pass"]),
                       *(_mean(sums[k], len(trace)) for k in TABLE_A_METRICS),
                       sums["timed out"] if trace else "-", labels or "-",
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
            "attempt; counts are read from summary.json `team` (`loop/behaviour.py`). `timed_out` is the number of "
            "traced attempts that hit the round limit; `failure_labels` gives each label with the number of traced "
            "attempts carrying it.",
            "", "A. Per task", "",
            *_table(["task", "class", "attempts", "passed", *TABLE_A_LABELS, "timed_out", "failure_labels",
                     "cost_usd", "end_reasons"], rows_a), "",
            "B. Behaviour in failed and passed attempts (mean per attempt; attempts showing it)", "",
            *_table(["behaviour", "mean_failed", "mean_passed", "in_failed", "in_passed"], rows_b[:shown_b]),
            *([f"({cut} behaviour rows not shown: size budget)"] if cut else []), "",
            "C. End reasons", "",
            *_table(["end_reason", "passed", "failed", "unscored"], rows_c)]) + "\n"

    # EP-33: table B gives up its last rows first (those per rule, then per failure label); A and C are never cut.
    return next((text for n in range(len(rows_b), -1, -1)
                 if len((text := render(n)).encode()) <= FAILURE_DIGEST_BYTES),
                render(0) + "(over the size budget even without table B: tables A and C are never cut)\n")


def signature_text(expected: object) -> str:
    """A behaviour signature on one line, as `behaviour.describe` words it (`rule_blocks (rule hear_before_finalize)
    >= 1`, `messages (from 4, to 0) = 0`); `-` for anything that is not a valid signature (`behaviour.problems`)."""
    return "-" if behaviour.problems(expected) else behaviour.describe(expected)


def _expected(plan: Mapping | None) -> str:
    return signature_text((plan or {}).get("expected"))


def _changed(version_dir: Path) -> str:
    manifest = _read_json_if(version_dir / "manifest.json") or {}
    return _names(dict.fromkeys(c["key"] for c in manifest.get("changes", [])))


def _activity_per_attempt(attempts: Iterable[Attempt]) -> list[str]:
    """Mean rounds, messages delivered and blocks (by rules and by the wiring together) per traced attempt, from the
    summaries only (cheap for every candidate)."""
    profiles = [a.profile() for a in attempts if a.traced]
    return [_mean(sum(p[k] for p in profiles), len(profiles)) for k in ("rounds", "messages")] + [
        _mean(sum(p["rule_blocks"] + p["wiring_blocks"] for p in profiles), len(profiles))]


def candidates_table(run_dir: Path, parent_id: str, scores: Mapping[str, Score]) -> str:
    """One row per finished candidate, in id order, the 30 newest kept; the parent's row is marked (04 section 7.4).
    `scores` holds the SC-2 score of every flagged version (`c000` included), as `select.score` computes it; the
    others show their stage 2 total, counted from their attempts as in `tasks/index.md`. `expected` is the check
    plan's behaviour signature; `rounds/att`, `msgs/att` and `blocks/att` are the mean rounds, messages delivered
    and blocks (rules and wiring together) per traced attempt. Size budget (EP-33): when the table is over
    `CANDIDATES_TABLE_BYTES`, `fixes` and `lost` become counts, then the oldest rows are dropped, and the table says
    so."""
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
                     meta.get("outcome") or "-", _expected(_plan(cdir)), score, *_activity_per_attempt(attempts),
                     list(decision.get("fixes") or []), list(decision.get("lost") or []), _changed(cdir / "version")])
    header = ["id", "version", "parent", "outcome", "expected", "score or total", "rounds/att", "msgs/att",
              "blocks/att", "fixes", "lost", "changed"]

    def render(keep: int, counted: bool) -> str:
        def ids(items: list[str]) -> str:
            return (f"{len(items)} task{'s' * (len(items) != 1)}" if items else "-") if counted else _names(items)

        shown = rows[len(rows) - keep:] if keep else []
        lines = _table(header, [[*r[:9], ids(r[9]), ids(r[10]), r[11]] for r in shown])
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
VERSION_ENTRIES = {*paths.VERSION_ENTRIES, paths.MANIFEST}  # rulebook.py, wiring.json, manifest.json
ATTEMPT_FILES = {"attempt.json", "trial.md", SUMMARY, TRANSCRIPT, RULE_LOG}  # and sessions/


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
        problems.append(f"{where}/version: entries are not those of a version folder "
                        f"({', '.join(sorted(VERSION_ENTRIES))})")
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
