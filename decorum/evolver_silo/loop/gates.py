"""Stage 0 to stage 3: the gates and the acceptance rule (`03` sections 3 to 7; `02` section 3), on the Silo-Bench
surface (docs/PRDs/evolver-silo/PLAN.md sections 2, 4 and 5).

The Silo-Bench Evolver changes a Silo version folder: `rulebook.py` (the rules arm), `wiring.json` (the topology
arm) or both (`surface.arm`, `ARMS`), and `manifest.json`. Stage 0 checks that change without phase 1's `check.sh`:
the size of the change (G0.5), the files themselves and the manifest's change entries (G0.6), and the host's stage 0
check of the child (`GateRun`, G0.6): Silo-Bench's own validators of the two files and a free scripted team run
under them. A check plan's `expected` is a behaviour signature (`loop/behaviour.py`): the gates count it in a trial
folder (the folder holding `summary.json`).

No clock, no network, no random source, no backend call. Version folders come in as in-memory file maps
(`version_dir.read_version`). Attempts are `attempt.json` contents (`02` section 5.6) as plain dicts; trials are
trial folders (`Path`, or None for a trial with none), which `behaviour.py` reads. Classes and scores come from
`select.py`; exact fractions throughout.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Iterable, Mapping, NamedTuple, Sequence

from loop import behaviour, leak
from loop import select as selection

Attempt = Mapping[str, object]
Trial = Path  # a trial folder: summary.json (a trial's agent/decorum/, or an attempt folder)
Files = Mapping[str, bytes]  # path relative to the version folder -> bytes

APPEARANCE, REMOVAL = "appearance", "removal"
PLAN_KEYS = {"treatment_tasks", "expected", "rationale", "expected_effect"}
PROPOSAL_HEADINGS = ("Evidence", "Diagnosis", "Change", "Expected effect", "Risk controls",
                     "Generic justification")
TEXT_MAX_CHARS = 2000
RULEBOOK = "rulebook.py"
WIRING = "wiring.json"
MANIFEST = "manifest.json"
SURFACE = (RULEBOOK, WIRING)  # the files of a Silo version a run may evolve
# `surface.arm` -> the files a child may change (and `manifest.json`): the rules arm keeps every pair connected and
# every prompt unchanged; the topology arm keeps the rulebook as it is.
ARMS = {"rules": (RULEBOOK,), "topology": (WIRING,), "both": SURFACE}
DEFAULT_ARM = "both"
COMPONENT = {RULEBOOK: "rule", WIRING: "prompt"}  # the manifest change component that names each file
GATE_CODES = {"rulebook": "rulebook_invalid", "wiring": "wiring_invalid", "smoke": "smoke_failed"}  # by check step
_MISSING = object()  # an absent value: a plan that is absent or does not parse


def editable(arm: str | None) -> tuple[str, ...]:
    """The surface files a child of the run's arm may change (`ARMS`; `both` when none is named)."""
    return ARMS[arm or DEFAULT_ARM]


# ---------------------------------------------------------------------------------------------------- findings


@dataclass(frozen=True)
class Finding:
    """One failed check. `id` is the step (`G0.1` ...); `detail` is the CP detail code of `check_plan_invalid`."""

    id: str
    code: str
    message: str
    file: str | None = None
    line: int | None = None
    key: str | None = None
    detail: str | None = None

    def failed_check(self) -> dict:
        """The `decision.json` `failed_checks` entry."""
        return {"id": self.id, "code": self.code, "message": self.message}

    def record(self) -> dict:
        """The `check-result.json` record of this finding (sync row 13)."""
        return {"step": self.id, "status": "fail", "code": self.code, "message": self.message,
                "file": self.file, "line": self.line, "key": self.key, "seconds": 0}


def first_in_g0_order(findings: Iterable[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: selection.STAGE0_CODES.index(f.code))


# ---------------------------------------------------------------------------- behaviour counts (section 3; 4.3)


def form(expected: Mapping) -> str:
    """The plan's form, told apart by the count key `expected` carries (P2): `behaviour.form`."""
    return behaviour.form(expected)


def _summary(trial: Trial | None) -> dict | None:
    """A trial folder's `summary.json` as a mapping, or None when there is none that parses."""
    if trial is None:
        return None
    try:
        data = json.loads((Path(trial) / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def activation(trial: Trial | None, expected: Mapping) -> int:
    """count(trial, expected): the behaviour signature's count in one trial folder (`behaviour.count`); 0 for a
    missing trial."""
    return behaviour.count(None if trial is None else Path(trial), expected)


def signature(trial: Trial | None, expected: Mapping) -> bool:
    """The expected behaviour signature: count >= min_count (appearance) or count 0 (removal), `behaviour.holds`.
    A trial with no `summary.json` shows no signature in either form."""
    if _summary(trial) is None:
        return False
    return behaviour.holds(Path(trial), expected)


def describe(expected: Mapping) -> str:
    """A behaviour signature in a phrase: `rule_blocks (rule hear_before_finalize) >= 1` (`behaviour.describe`)."""
    return behaviour.describe(expected)


# ----------------------------------------------------------------------------------------------- stage 0 inputs

class Limits(NamedTuple):
    """`config.yaml` `limits` (G0.5): lines changed in `rulebook.py` and `wiring.json` together, and their size in
    bytes together. (Silo-Bench's validators bound the parts: at most 8 rules, 15 lines per check, 200 characters
    per statement, 300 per message, 1,200 per agent's prompt change.)"""

    changed_lines: int = 120
    version_bytes: int = 12000


class GateRun(NamedTuple):
    """The host's stage 0 check of the child (G0.6; `backend.ScriptCommands.check`): its exit code, whether it ran
    past `stage0.gate_timeout_sec`, and its records (steps `rulebook`, `wiring`, `smoke`)."""

    exit_code: int | None
    timed_out: bool
    records: Sequence[Mapping]


NO_SMOKE = GateRun(0, False, ())


@dataclass(frozen=True)
class Stage0Inputs:
    """What one stage 0 try looks at. `proposal` and `plan` are the bytes of `out/proposal.md` and
    `out/check_plan.json` (None when absent). `changed_paths` is the diff of the workspace's `repo/` against
    the baseline commit, tracked and untracked, relative to `repo/`; None when that commit no longer exists.
    `classes` is the parent's S-snapshot (pooled, CLS-6); `parent_traces` maps each task to the parent's own
    traced attempts on it as (attempt label, trial folder) pairs (CP-7); `gate` is the host's stage 0 check (or
    `NO_SMOKE`); `editable` is the arm's surface files (`editable(arm)`). `archived_sha256` maps every earlier
    candidate of the run (other than the parent and the child) to its hash version (`duplicate_version`);
    `flaky_targets` is `gates.flaky_targets` (CP-2, CP-3 over `select.targets`)."""

    try_number: int
    child_name: str
    proposal: bytes | None
    plan: bytes | None
    changed_paths: Sequence[str] | None
    parent_files: Files
    child_files: Files
    parent_sha256: str
    child_sha256: str
    corpus: leak.Corpus
    classes: Mapping[str, str]
    evolve_tasks: Sequence[str]
    parent_traces: Mapping[str, Sequence[tuple[str, Trial]]]
    gate: GateRun = NO_SMOKE
    limits: Limits = Limits()
    editable: tuple[str, ...] = SURFACE
    archived_sha256: Mapping[str, str] = field(default_factory=dict)
    flaky_targets: bool = False


@dataclass(frozen=True)
class Stage0Result:
    findings: list[Finding]           # all of them, in G0 order
    size: dict | None                 # meta.size; None when G0.3 ended the try
    form: str | None                  # the plan's form when the plan is valid (meta.canary.form)
    repair: bool                      # true: give the one repair turn and run stage 0 again
    outcome: str | None               # "rejected:<code>" of the first finding when the candidate is rejected


def stage0(inputs: Stage0Inputs) -> Stage0Result:
    """G0.1 to G0.9 on one try. G0.3 ends the try at once with no repair turn; every other check runs and
    every finding is reported. Findings on try 1 earn the one repair turn; findings on try 2 reject."""
    if inputs.child_sha256 == inputs.parent_sha256:                                                  # G0.3
        f = Finding("G0.3", "no_change", f"hash version of the child equals the parent's ({inputs.child_sha256})")
        return Stage0Result([f], None, None, False, "rejected:no_change")
    findings: list[Finding] = duplicate_findings(inputs.child_sha256, inputs.archived_sha256)          # G0.3
    plan, missing = _outputs(inputs.proposal, inputs.plan)                                           # G0.1
    findings += missing
    findings += outside_child(inputs.changed_paths, inputs.child_name)                               # G0.2
    findings += forbidden_files(inputs.parent_files, inputs.child_files, inputs.editable)            # G0.4
    size = measure_size(inputs.parent_files, inputs.child_files)                                     # G0.5
    findings += size_findings(size, inputs.limits)
    findings += version_findings(inputs.parent_files, inputs.child_files)                            # G0.6
    findings += smoke_findings(inputs.gate)
    findings += leak_scan(inputs.parent_files, inputs.child_files, inputs.corpus)                    # G0.7
    plan_form = None
    if plan is not _MISSING:                                                                         # G0.8
        cp = validate_check_plan(plan, classes=inputs.classes, evolve_tasks=inputs.evolve_tasks,
                                 parent_files=inputs.parent_files, child_files=inputs.child_files,
                                 parent_traces=inputs.parent_traces, editable=inputs.editable,
                                 flaky_targets=inputs.flaky_targets)
        findings += cp
        plan_form = None if cp else form(plan["expected"])
    if inputs.proposal:                                                                              # G0.9
        findings += proposal_findings(inputs.proposal)
    findings = first_in_g0_order(findings)
    rejected = bool(findings) and inputs.try_number >= 2
    return Stage0Result(findings, size, plan_form, bool(findings) and not rejected,
                        f"rejected:{findings[0].code}" if rejected else None)


def duplicate_findings(child_sha256: str, archived_sha256: Mapping[str, str]) -> list[Finding]:
    """The child is byte-identical (hash version) to an earlier candidate of the run: re-testing it would buy the
    same version again. A finding like any other (owner decision 2026-12-07): it earns the one repair turn, in which
    the version must become different, and rejects on the second try. The host passes the earlier candidates only
    in a run with `gates.reject_duplicates` (`decisions.archived_sha256`)."""
    same = sorted(cid for cid, sha in archived_sha256.items() if sha == child_sha256)
    if not same:
        return []
    return [Finding("G0.3", "duplicate_version",
                    f"hash version of the child equals that of {', '.join(same)} ({child_sha256}), an earlier "
                    "candidate of this run: change the version so it differs from every earlier candidate")]


def check_result(gate_records: Sequence[Mapping], findings: Sequence[Finding]) -> list[dict]:
    """`stage0/check-result.json`: the stage 0 check's records, then one record per Evolver finding."""
    return [dict(r) for r in gate_records] + [f.record() for f in findings]


def _outputs(proposal: bytes | None, plan: bytes | None) -> tuple[object, list[Finding]]:
    """G0.1: (the parsed plan, or `_MISSING` when there is none that parses; findings)."""
    findings = [Finding("G0.1", "missing_output", f"out/{name} is missing or empty", file=f"out/{name}")
                for name, data in (("proposal.md", proposal), ("check_plan.json", plan)) if not data]
    if not plan:
        return _MISSING, findings
    try:
        return json.loads(plan.decode("utf-8")), findings
    except (UnicodeDecodeError, ValueError) as e:
        findings.append(Finding("G0.1", "missing_output", f"out/check_plan.json does not parse as JSON: {e}",
                                file="out/check_plan.json"))
        return _MISSING, findings


def outside_child(changed_paths: Sequence[str] | None, child_name: str) -> list[Finding]:
    """G0.2, the diff guard: no changed path outside `decorum/versions/<child>/`, and the baseline commit
    still exists."""
    if changed_paths is None:
        return [Finding("G0.2", "outside_child", "the baseline commit of the workspace no longer exists")]
    prefix = f"decorum/versions/{child_name}/"
    return [Finding("G0.2", "outside_child", f"{p}: changed outside {prefix}", file=p)
            for p in sorted(changed_paths) if not p.startswith(prefix)]


def forbidden_files(parent: Files, child: Files, allowed: Sequence[str] = SURFACE) -> list[Finding]:
    """G0.4: inside the child only the arm's surface files (`allowed`) and manifest.json may differ."""
    may = (*allowed, MANIFEST)
    return [Finding("G0.4", "forbidden_file", f"{p}: only {', '.join(may)} may change in this run", file=p)
            for p in sorted(parent.keys() | child.keys())
            if parent.get(p) != child.get(p) and p not in may]


# --------------------------------------------------------------------------------------------- G0.5 size limits


def _lines(data: bytes) -> list[str]:
    return data.decode("utf-8", errors="replace").splitlines()


def _opcodes(old: bytes, new: bytes) -> list[tuple[str, int, int, int, int]]:
    return difflib.SequenceMatcher(None, _lines(old), _lines(new), autojunk=False).get_opcodes()


def changed(parent: Files, child: Files) -> list[str]:
    """The surface files the child changed against the parent, in `SURFACE` order."""
    return [f for f in SURFACE if parent.get(f) != child.get(f)]


def measure_size(parent: Files, child: Files) -> dict:
    """G0.5: `{ changed_lines, version_bytes }` (`meta.size`): the lines removed plus the lines added in
    `rulebook.py` and `wiring.json`, and the two files of the child in bytes."""
    changed_lines = sum((i2 - i1) + (j2 - j1)
                        for f in SURFACE
                        for tag, i1, i2, j1, j2 in _opcodes(parent.get(f, b""), child.get(f, b""))
                        if tag != "equal")
    return {"changed_lines": changed_lines, "version_bytes": sum(len(child.get(f, b"")) for f in SURFACE)}


def size_findings(size: Mapping[str, int], limits: Limits) -> list[Finding]:
    files = " and ".join(SURFACE)
    checks = (("changed_lines", "too_many_lines", f"lines changed in {files}"),
              ("version_bytes", "version_too_large", f"bytes in {files}"))
    return [Finding("G0.5", code, f"{size[key]} {what}; the limit is {getattr(limits, key)}")
            for key, code, what in checks if size[key] > getattr(limits, key)]


# ------------------------------------------------------------------- G0.6 the version's files and the stage 0 check


def _manifest_changes(data: bytes | None) -> list | None:
    """The `changes` list of a `manifest.json`, or None when it is absent, does not parse or has none."""
    try:
        manifest = json.loads(data.decode("utf-8")) if data else None
    except (UnicodeDecodeError, ValueError):
        return None
    changes = manifest.get("changes") if isinstance(manifest, dict) else None
    return changes if isinstance(changes, list) else None


def names_file(change: object, file: str) -> bool:
    """A manifest change entry names `file`: its component is the file's (`rule` for rulebook.py, `prompt` for
    wiring.json) and its key is the file name, alone or followed by `:` and the part changed
    (`rulebook.py:hear_before_finalize`, `wiring.json:edges`)."""
    key = change.get("key") if isinstance(change, dict) else None
    return (isinstance(key, str) and change.get("component") == COMPONENT[file]
            and (key == file or key.startswith(file + ":")))


def version_findings(parent: Files, child: Files) -> list[Finding]:
    """G0.6, the version's own files: `rulebook.py` and `wiring.json` exist and are UTF-8, and the child's
    `manifest.json` names every surface file it changed (`names_file`), each entry with a `what` and a `why`.
    Whether the two files are a valid rulebook and wiring is the stage 0 check's (`smoke_findings`)."""
    out = []
    for f in SURFACE:
        data = child.get(f)
        if data is None:
            out.append(Finding("G0.6", "version_invalid", f"the child has no {f}", file=f))
            continue
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as e:
            out.append(Finding("G0.6", "version_invalid", f"{f} is not UTF-8: {e}", file=f))
    changes = _manifest_changes(child.get(MANIFEST))
    if changes is None:
        out.append(Finding("G0.6", "version_invalid", f"{MANIFEST} is missing, does not parse or has no changes list",
                           file=MANIFEST))
        return out
    for f in changed(parent, child):
        named = [c for c in changes if names_file(c, f)]
        if not named:
            out.append(Finding("G0.6", "version_invalid",
                               f"{MANIFEST} names no change of {f}: add an entry with component "
                               f"{COMPONENT[f]!r} and key {f!r} (or {f + ':<part>'!r})", file=MANIFEST))
        elif not all(isinstance(c.get(k), str) and c[k].strip() for c in named for k in ("what", "why")):
            out.append(Finding("G0.6", "version_invalid", f"{MANIFEST}: a change entry of {f} lacks `what` or `why`",
                               file=MANIFEST))
    return out


def smoke_findings(gate: GateRun) -> list[Finding]:
    """G0.6, the host's stage 0 check: Silo-Bench's validators must accept `rulebook.py` and `wiring.json`
    (`rulebook_invalid`, `wiring_invalid`, with the validator's own reason) and the scripted team run under the
    child must end without a rule error, in time (`smoke_failed`, `smoke_timeout`)."""
    if gate.timed_out:
        return [Finding("G0.6", "smoke_timeout", "the stage 0 check ran past stage0.gate_timeout_sec")]
    if gate.exit_code == 0:
        return []
    failed = [Finding("G0.6", GATE_CODES.get(str(r.get("step")), "smoke_failed"), f"{r['step']}: {r['message']}",
                      file=r.get("file"), line=r.get("line"), key=r.get("key"))
              for r in gate.records if r.get("status") == "fail"]
    return failed or [Finding("G0.6", "smoke_failed", f"the stage 0 check exited {gate.exit_code}")]


# ---------------------------------------------------------------------------------------------- G0.7 leak scan


def added_hunks(parent: Files, child: Files) -> list[leak.Hunk]:
    """The lines the child adds relative to the parent in `rulebook.py` and `wiring.json` (a new file adds all its
    lines)."""
    hunks = []
    for f in SURFACE:
        if f not in child or parent.get(f) == child[f]:
            continue
        new = _lines(child[f])
        hunks += [leak.Hunk(f, j1 + 1, new[j1:j2])
                  for tag, _, _, j1, j2 in _opcodes(parent.get(f, b""), child[f]) if tag in ("insert", "replace")]
    return hunks


def leak_scan(parent: Files, child: Files, corpus: leak.Corpus) -> list[Finding]:
    """G0.7 over the added lines; a held-out match names the file and line only."""
    return [Finding("G0.7", m.code, m.message, file=m.file, line=m.line)
            for m in leak.audit(added_hunks(parent, child), corpus)]


# ---------------------------------------------------------------------------------------- G0.8 the check plan


def _cp(detail: str, message: str) -> Finding:
    return Finding("G0.8", "check_plan_invalid", f"{detail}: {message}", file="out/check_plan.json", detail=detail)


def _shape(plan: object) -> str | None:
    """CP-1: why the plan does not have the shape of `02` section 5.4, or None. `expected`'s own members are
    CP-5's (`behaviour.problems`)."""
    if not isinstance(plan, dict) or set(plan) != PLAN_KEYS:
        return f"the plan must be a JSON object with exactly the keys {sorted(PLAN_KEYS)}"
    tasks, expected = plan["treatment_tasks"], plan["expected"]
    if not isinstance(tasks, list) or not all(isinstance(t, str) for t in tasks):
        return "treatment_tasks must be a list of task ids"
    if not isinstance(expected, dict):
        return "expected must be an object (a behaviour signature)"
    return None


def _new_against_parent(expected: Mapping, tasks: Sequence[str],
                        parent_traces: Mapping[str, Sequence[tuple[str, Trial]]]) -> list[Finding]:
    """CP-7: every treatment task has a traced attempt of the parent itself, and in each of them the expected
    behaviour is below `min_count` (appearance) or occurs at least once (removal)."""
    out = []
    appearance = form(expected) == APPEARANCE
    for t in tasks:
        traces = parent_traces.get(t, ())
        if not traces:
            out.append(_cp("expected_vs_parent", f"task {t}: the parent has no traced attempt of its own on it, "
                                                 "so its count cannot be shown"))
        for label, trial in traces:
            n = activation(trial, expected)
            if appearance and n >= expected["min_count"]:
                out.append(_cp("expected_vs_parent", f"task {t}, parent attempt {label}: count {n} already "
                                                     f"reaches min_count {expected['min_count']}"))
            elif not appearance and n < 1:
                out.append(_cp("expected_vs_parent", f"task {t}, parent attempt {label}: count {n}; a removal "
                                                     "needs the behaviour in every traced parent attempt"))
    return out


def validate_check_plan(plan: object, *, classes: Mapping[str, str], evolve_tasks: Sequence[str],
                        parent_files: Files, child_files: Files,
                        parent_traces: Mapping[str, Sequence[tuple[str, Trial]]],
                        editable: Sequence[str] = SURFACE, flaky_targets: bool = False) -> list[Finding]:
    """CP-1 to CP-7 (G0.8). `classes` is the parent's S-snapshot (pooled never, CLS-6). With `flaky_targets` the
    treatment tasks may be the parent's flaky tasks too (`select.targets`)."""
    problem = _shape(plan)                                                                           # CP-1
    if problem:
        return [_cp("shape", problem)]
    out: list[Finding] = []
    tasks, expected = plan["treatment_tasks"], plan["expected"]
    distinct = list(dict.fromkeys(tasks))
    allowed = set(selection.targets(classes, flaky=flaky_targets))
    want = min(2, len(allowed))
    evolve = set(evolve_tasks)
    if len(tasks) != want:                                                                           # CP-2
        out.append(_cp("treatment_tasks", f"{len(tasks)} treatment tasks; the parent's never-passed tasks "
                                          f"{'and flaky tasks ' if flaky_targets else ''}call for {want}"))
    if len(distinct) != len(tasks):
        out.append(_cp("treatment_tasks", "the treatment tasks are not distinct"))
    out += [_cp("treatment_tasks", f"{t!r} is not an EVOLVE task") for t in distinct if t not in evolve]
    out += [_cp("treatment_not_never", f"task {t} is {classes.get(t, selection.UNKNOWN)} for the parent, "  # CP-3
                                       "not never-passed (pooled over the parent and its ancestors)"
                                       + (" nor flaky" if flaky_targets else ""))
            for t in distinct if t in evolve and t not in allowed]
    if not any(f in editable for f in changed(parent_files, child_files)):                           # CP-4
        out.append(_cp("surface_not_changed", f"the candidate did not change {' or '.join(editable)}"))
    expected_problems = [_cp("expected", p) for p in behaviour.problems(expected)]                   # CP-5
    out += expected_problems
    for key in ("rationale", "expected_effect"):                                                     # CP-6
        text = plan[key]
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX_CHARS:
            out.append(_cp("text", f"{key} must be a non-empty string of at most {TEXT_MAX_CHARS} characters"))
    if not expected_problems:                                                                        # CP-7
        out += _new_against_parent(expected, [t for t in distinct if t in evolve], parent_traces)
    return out


# ------------------------------------------------------------------------------------------- G0.9 the proposal


def proposal_findings(proposal: bytes) -> list[Finding]:
    """G0.9: exactly the six `## ` headings, in order, each followed by non-blank text. A `## ` line inside a
    fenced code block is not a heading."""
    lines = proposal.decode("utf-8", errors="replace").splitlines()
    heads, fence = [], None
    for i, line in enumerate(lines):
        marker = line.lstrip()[:3]
        if marker in ("```", "~~~") and fence in (None, marker):
            fence = None if fence else marker
        elif fence is None and line.startswith("## "):
            heads.append((i, line[3:].strip()))
    found = [h for _, h in heads]
    out = []
    if tuple(found) != PROPOSAL_HEADINGS:
        out.append(Finding("G0.9", "proposal_incomplete",
                           f"the ## headings are {found}; expected exactly {list(PROPOSAL_HEADINGS)} in this order",
                           file="out/proposal.md"))
    ends = [i for i, _ in heads[1:]] + [len(lines)]
    out += [Finding("G0.9", "proposal_incomplete", f"## {h} has no text under it", file="out/proposal.md",
                    line=i + 1)
            for (i, h), end in zip(heads, ends, strict=True)
            if h in PROPOSAL_HEADINGS and not "".join(lines[i + 1:end]).strip()]
    return out


# ---------------------------------------------------------------------------------------------- stage 1: canary


@dataclass(frozen=True)
class Trials:
    """The trials of one `evaluate.sh` call: attempt dicts (one per task, or N per task for an explore run's full
    pass of `--attempts N`), each task's trial folder (`summary.json` and `sessions/`; None when the attempt is
    untraced; with N attempts the last one's), whether the call was infra-broken (`02` EA-17) and, for a full pass,
    whether it stopped with `too_many_invalid`. `attempt_folders` holds each attempt's trial folder by (task,
    attempt number) when a task has more than one attempt."""

    attempts: Sequence[Attempt]
    folders: Mapping[str, Trial | None] = field(default_factory=dict)
    broken: bool = False
    stopped: bool = False
    attempt_folders: Mapping[tuple[str, int], Trial | None] = field(default_factory=dict)

    def by_task(self) -> dict[str, Attempt]:
        return {a["task"]: a for a in self.attempts}

    def groups(self) -> dict[str, list[Attempt]]:
        """Task -> its attempts in this call (one each, except in a full pass of N attempts)."""
        out: dict[str, list[Attempt]] = {}
        for a in self.attempts:
            out.setdefault(a["task"], []).append(a)
        return out

    def folder_of(self, attempt: Attempt) -> Trial | None:
        """The trial folder of one attempt: its own when recorded by attempt, else its task's."""
        key = (attempt["task"], attempt.get("attempt"))
        return self.attempt_folders[key] if key in self.attempt_folders else self.folders.get(attempt["task"])


@dataclass(frozen=True)
class CanaryResult:
    outcome: str | None              # None: the canary passed
    findings: list[Finding]
    activation: dict[str, int]       # meta.canary.activation, per treatment task
    form: str                        # meta.canary.form


def canary_tasks(treatment: Sequence[str], preservation: str) -> list[str]:
    """G1.1: the treatment tasks plus the preservation task."""
    return [*treatment, preservation]


def canary_gate(trials: Trials, plan: Mapping) -> CanaryResult:
    """G1.2 to G1.5, in that order. Task pass or fail does not block."""
    expected, treatment = plan["expected"], plan["treatment_tasks"]
    counts = {t: activation(trials.folders.get(t), expected) for t in treatment}
    plan_form = form(expected)

    def result(outcome: str | None, findings: list[Finding]) -> CanaryResult:
        return CanaryResult(outcome, findings, counts, plan_form)

    if trials.broken:                                                                                # G1.2
        return result("void:canary_infra", [Finding("G1.2", "canary_infra", "the canary call was infra-broken")])
    rule_errors = [Finding("G1.3", "canary_rule_error", f"task {a['task']}: validity {a['validity']}, "    # G1.3
                                                        f"rule_errors {_rule_errors(a, trials.folders)}")
                   for a in trials.attempts
                   if a["validity"] == "rule_invalid" or _rule_errors(a, trials.folders) > 0]
    if rule_errors:
        return result("rejected:canary_rule_error", rule_errors)
    infra = [Finding("G1.4", "canary_infra", f"task {a['task']}: infra_invalid after its retry")       # G1.4
             for a in trials.attempts if a["validity"] == "infra_invalid"]
    if infra:
        return result("void:canary_infra", infra)
    if not any(signature(trials.folders.get(t), expected) for t in treatment):                      # G1.5
        bound = (f">= min_count {expected['min_count']}" if plan_form == APPEARANCE
                 else f"of {expected['max_count']}")
        shown = ", ".join(f"{t} {n}" for t, n in counts.items())
        return result("rejected:canary_no_activation",
                      [Finding("G1.5", "canary_no_activation",
                               f"{describe(expected)} counts {shown}; "
                               f"the {plan_form} form needs a count {bound} on a treatment task")])
    return result(None, [])


def _rule_errors(attempt: Attempt, folders: Mapping[str, Trial | None]) -> int:
    summary = _summary(folders.get(attempt["task"])) or {}
    return max(int(attempt.get("rule_errors") or 0), int(summary.get("rule_errors") or 0))


# ------------------------------------------------------------------------------------- stage 2: G2.1 to G2.6


def full_pass_outcome(full: Trials, treatment: Sequence[str], *, abort_after_invalid: int = 3) -> str | None:
    """G2.3 to G2.5 on the candidate's full pass: a void or reject outcome, or None to continue."""
    if full.broken:                                                                                  # G2.3
        return "void:infra_broken"
    if full.stopped:                                                                                 # G2.4
        rule_invalid = sum(a["validity"] == "rule_invalid" for a in full.attempts)
        return "rejected:full_rule_errors" if rule_invalid > abort_after_invalid else "void:infra_broken"
    scored = {a["task"] for a in full.attempts if a["scored"]}
    if not scored.intersection(treatment):                                                           # G2.5
        return "void:treatment_unscored"
    return None


def drift_window(parent_attempts: Sequence[Attempt]) -> list[Attempt]:
    """G2.6: the parent's scored always-sentinel trials since its last drift re-run (all of them if it has had
    none). A re-run follows the sentinels of its own round, so that round's sentinels fall before it; ids
    grow with the rounds."""
    reruns = [a["for_candidate"] for a in parent_attempts if a["stage"] == "full" and a["for_candidate"]]
    last = max(reruns, key=selection.id_number, default=None)
    return [a for a in parent_attempts
            if a["stage"] == "sentinel" and a["sentinel_kind"] == "always" and a["scored"]
            and (last is None or selection.id_number(a["for_candidate"]) > selection.id_number(last))]


def drift(flips: int, trials: int, passes: int, *, drift_flips: int = 2, drift_rate_trials: int = 9,
          drift_rate_min: float = 0.80) -> str | None:
    """G2.6: "flips" when this round has `drift_flips` or more always-sentinel flips; else "rate" when the
    cumulative window holds at least `drift_rate_trials` trials with a pass rate below `drift_rate_min`."""
    if flips >= drift_flips:
        return "flips"
    if trials >= drift_rate_trials and Fraction(passes, trials) < Fraction(str(drift_rate_min)):
        return "rate"
    return None


def sentinel_record(parent_attempts: Sequence[Attempt], candidate: str, treatment: Sequence[str],
                    always: Sequence[str], *, call_broken: bool = False, drift_flips: int = 2,
                    drift_rate_trials: int = 9, drift_rate_min: float = 0.80) -> dict:
    """`meta.sentinel` after stage 2's sentinel call (SENT-3, G2.3, G2.6). `parent_attempts` holds every
    attempt of the parent, this round's sentinels included. An infra-broken call gives `scored: 0` and the
    round goes on without its sentinels. `drift_rerun` is true when the trigger fires (G2.7 follows)."""
    def this_round(a: Attempt) -> bool:
        return a["stage"] == "sentinel" and a["for_candidate"] == candidate

    scored = [] if call_broken else [a for a in parent_attempts if this_round(a) and a["scored"]]
    flips = sorted(a["task"] for a in scored if a["sentinel_kind"] == "always" and not selection.passed(a))
    window = [a for a in drift_window(parent_attempts) if not (call_broken and this_round(a))]
    passes = sum(map(selection.passed, window))
    trigger = drift(len(flips), len(window), passes, drift_flips=drift_flips,
                    drift_rate_trials=drift_rate_trials, drift_rate_min=drift_rate_min)
    return {"treatment": list(treatment), "always": list(always), "scored": len(scored),
            "treatment_passes": sorted(a["task"] for a in scored
                                       if a["sentinel_kind"] == "treatment" and selection.passed(a)),
            "flips": flips, "cumulative": {"trials": len(window), "passes": passes},
            "trigger": trigger, "drift_rerun": trigger is not None}


# ------------------------------------------------------------------------------------------- G2.8 pairing


@dataclass(frozen=True)
class Pairing:
    scored: list[str]
    passed: list[str]
    rule_invalid: list[str]
    infra_invalid: list[str]
    fixes: list[str]
    qualifying_fixes: list[str]
    lost: list[str]
    unscored_always: list[str]
    rates: Mapping[str, Fraction] = field(default_factory=dict)  # scored task -> the child's pass rate on it

    @property
    def total(self) -> Fraction:
        """The child's total: the sum of its pass rates over the scored tasks (the count of passed tasks when
        every task has one attempt)."""
        return sum(self.rates.values(), Fraction(0)) if self.rates else Fraction(len(self.passed))


def pair(full: Trials, parent_classes: Mapping[str, str], plan: Mapping, *, flaky_targets: bool = False) -> Pairing:
    """G2.8 against the parent's D-snapshot (pooled never, CLS-6).

    With one attempt per task (every main and setup run, and an explore run at `full_attempts` 1) this is G2.8 as
    written. With N attempts per task (an explore run's full pass of `--attempts N`), per task: scored when any
    attempt is scored; its rate is passes over scored attempts (the total sums the rates, as the parent's mean does);
    passed (so a fix, when the parent never passed it) when any attempt passed; a qualifying fix when a passing
    attempt shows the plan's signature; lost (a parent-always task) when the child passed fewer than half of its
    scored attempts; rule or infra invalid when any attempt is. Each reduces to G2.8 when N is 1.
    With `flaky_targets` (`gates.flaky_targets`) a task the parent passed only sometimes (`flaky`) is a fix when the
    child passed every one of at least 2 scored attempts on it: a flaky task made reliable, not one passed by luck."""
    groups = full.groups()
    scored = sorted(t for t, g in groups.items() if any(a["scored"] for a in g))
    rates = {t: Fraction(sum(map(selection.passed, groups[t])), sum(bool(a["scored"]) for a in groups[t]))
             for t in scored}
    passed = sorted(t for t, g in groups.items() if any(map(selection.passed, g)))
    n_scored = {t: sum(bool(a["scored"]) for a in groups[t]) for t in scored}

    def fixed(t: str) -> bool:
        if parent_classes.get(t) == selection.NEVER:
            return True
        return (flaky_targets and parent_classes.get(t) == selection.FLAKY and rates.get(t) == 1
                and n_scored.get(t, 0) >= 2)
    fixes = [t for t in passed if fixed(t)]
    return Pairing(
        scored=scored, passed=passed,
        rule_invalid=sorted(t for t, g in groups.items() if any(a["validity"] == "rule_invalid" for a in g)),
        infra_invalid=sorted(t for t, g in groups.items() if any(a["validity"] == "infra_invalid" for a in g)),
        fixes=fixes,
        qualifying_fixes=[t for t in fixes if t in plan["treatment_tasks"]
                          and any(selection.passed(a) and signature(full.folder_of(a), plan["expected"])
                                  for a in groups[t])],
        lost=[t for t in scored if parent_classes.get(t) == selection.ALWAYS and rates[t] < Fraction(1, 2)],
        unscored_always=sorted(t for t, c in parent_classes.items() if c == selection.ALWAYS and t not in scored),
        rates=rates)


# ------------------------------------------------------------------------------------ stage 3: G3.1 to G3.4


def stage2_conditions(pairing: Pairing, mean: Fraction) -> tuple[str | None, dict]:
    """G3.1: ACC-1 to ACC-3 in order, stopping at the first that fails: (its code or None, conditions c1 to c3,
    a condition not evaluated having `pass: null`)."""
    checks = (("c1", "below_parent_mean", pairing.total >= mean,
               {"total": _num(pairing.total), "parent_mean": _num(mean)}),
              ("c2", "no_qualifying_fix", len(pairing.qualifying_fixes) >= 1,
               {"qualifying_fixes": pairing.qualifying_fixes}),
              ("c3", "too_many_losses", len(pairing.lost) <= 1, {"lost": pairing.lost}))
    conditions, failed = {}, None
    for name, code, holds, detail in checks:
        conditions[name] = {"pass": None if failed else holds, **detail}
        if not failed and not holds:
            failed = code
    return failed, conditions


def confirm_tasks(pairing: Pairing) -> list[str]:
    """G3.2: the qualifying fixes, the lost tasks and the always-passed tasks the full pass left unscored."""
    return [*pairing.qualifying_fixes, *pairing.lost, *pairing.unscored_always]


def confirm_record(pairing: Pairing, failed: str | None) -> dict:
    """`meta.confirm`, written before the confirmation call (G3.1, G3.2); `failed` is the first failing code of
    `stage2_conditions`, and with one no call is bought (`skipped`)."""
    return {"tasks": [] if failed else confirm_tasks(pairing), "skipped": failed is not None, "retry_tasks": []}


def _status(attempt: Attempt | None) -> str:
    if attempt is None or not attempt["scored"]:
        return "unscored"
    return "pass" if selection.passed(attempt) else "fail"


def retry_tasks(first: Trials, tasks: Sequence[str]) -> list[str]:
    """G3.3: the confirmation tasks still unscored after the first call (`meta.confirm.retry_tasks`)."""
    by_task = first.by_task()
    return [t for t in tasks if _status(by_task.get(t)) == "unscored"]


def confirm_trials(tasks: Sequence[str], first: Trials,
                   retry: Trials | None) -> dict[str, tuple[str, Trial | None]]:
    """G3.3: each confirmation task -> (pass | fail | unscored, the trial folder that counts); a task
    retried in `confirm-2` takes its retry trial. An infra-broken retry call maps its tasks to `unscored`
    (they were unscored after the first call), and ACC-4 decides on what there is."""
    usable = retry if retry is not None and not retry.broken else None
    out = {}
    for t in tasks:
        trials = usable if usable is not None and t in usable.by_task() else first
        out[t] = (_status(trials.by_task().get(t)), trials.folders.get(t))
    return out


class Acc4(NamedTuple):
    a: bool | None             # ACC-4a: a qualifying fix repeats with the signature (None: unknown)
    b: bool | None             # ACC-4b: no stage 2 loss fails twice (None: unknown)
    fix_repeats: list[str]
    loss_repeats: list[str]


def acc4(qualifying: Sequence[str], lost2: Sequence[str], results: Mapping[str, tuple[str, Trial | None]],
         expected: Mapping) -> Acc4:
    """G3.4: a and b of ACC-4 in true, false or unknown, from the confirmation results of `confirm_trials`."""
    repeats = [t for t in qualifying if results[t][0] == "pass" and signature(results[t][1], expected)]
    if repeats:
        a = True
    elif all(results[t][0] in ("pass", "fail") for t in qualifying):
        a = False
    else:
        a = None
    failed_twice = [t for t in lost2 if results[t][0] == "fail"]
    b = False if failed_twice else True if all(results[t][0] == "pass" for t in lost2) else None
    return Acc4(a, b, repeats, failed_twice)


def acc4_outcome(a: bool | None, b: bool | None) -> str:
    if a is False:
        return "rejected:fix_not_repeated"
    if b is False:
        return "rejected:loss_repeated"
    return "flagged" if a and b else "void:confirm_infra"


# ------------------------------------------------------------------------------------------------- decide


@dataclass(frozen=True)
class DecisionInputs:
    """Everything `decide` reads, as the round left it on disk (`02` EA-8). A round that ended early carries
    only the parts it reached. `host_void` is `(reason, stage)` for a void the host raised itself
    (`interrupted`, `workspace_failed`, `proposer_failed`, `evidence_modified`, `budget`). `stage0` holds the
    findings of the last stage 0 try. `parent_attempts` and `ancestor_attempts` are all attempts of the parent
    and of its ancestors at decision time, so the classes computed from them are the D-snapshot (CLS-5).

    Explore runs only (owner decision): `own_full_score` makes a version's own full-pass attempts its score (SC-1
    with `own_full`: the parent's score and mean count its own full pass); `full_attempts` is N of the child's full
    pass (G2.4's invalid-trial limit is `abort_after_invalid` x N, as the call's own limit is); `canary_skipped`:
    the round ran no canary (`--no-canary`), so G1 is not applied; `confirm_skipped`: the round ran no confirmation
    (an explore round started with `full_attempts` 2 or more, `evolve.round_shape`), so ACC-4 is not applied and the
    decision judges the N attempts (ACC-1 to ACC-3 on them); `flaky_targets` is `gates.flaky_targets` (G2.8's fix of
    a flaky task, `pair`). The defaults are every main and setup run."""

    id: str
    parent: str
    tasks: Sequence[str]
    parent_attempts: Sequence[Attempt]
    ancestor_attempts: Sequence[Attempt]
    plan: Mapping | None = None
    host_void: tuple[str, str] | None = None
    stage0: Sequence[Finding] = ()
    canary: Trials | None = None
    full: Trials | None = None
    sentinel: Mapping | None = None
    parent_rerun_broken: bool = False
    confirm: Trials | None = None
    confirm_retry: Trials | None = None
    min_attempts: int = 2
    abort_after_invalid: int = 3
    own_full_score: bool = False
    full_attempts: int = 1
    canary_skipped: bool = False
    confirm_skipped: bool = False
    flaky_targets: bool = False


def _num(x: Fraction | int) -> float | int:
    """A score for JSON: an integer when whole, else a float."""
    return int(x) if Fraction(x).denominator == 1 else float(x)


def _shown(x: Fraction | int) -> str:
    """A score in a sentence: at most two decimals (13.8, 13.33)."""
    return f"{float(x):.2f}".rstrip("0").rstrip(".")


def decide(inputs: DecisionInputs) -> dict:
    """The `decision.json` content (`02` section 5.5) for a round, every outcome of `03` section 7 included.
    `decided_at` is left to the writer: this function reads no clock."""
    tasks = list(inputs.tasks)
    own_full = inputs.own_full_score
    parent_classes = selection.classes(inputs.parent_attempts, inputs.ancestor_attempts, tasks,
                                       min_attempts=inputs.min_attempts)
    doc: dict = {
        "schema_version": 1, "id": inputs.id, "outcome": None, "stage": None, "summary": None,
        "failed_checks": [],
        "parent": {"id": inputs.parent, "passes": selection.score_passes(inputs.parent_attempts, own_full),
                   "mean": _num(selection.score(inputs.parent_attempts, tasks, own_full)),
                   **selection.snapshot(parent_classes)},
        "full": None, "conditions": None, "fixes": [], "qualifying_fixes": [], "lost": [], "late_losses": [],
        "confirm": {}, "confirm_signature": {}, "sentinel": dict(inputs.sentinel) if inputs.sentinel else None,
    }

    def done(outcome: str, stage: str, summary: str, **fields: object) -> dict:
        doc.update(outcome=outcome, stage=stage, summary=summary, **fields)
        return doc

    if inputs.host_void:
        reason, stage = inputs.host_void
        return done(f"void:{reason}", stage, f"Void ({reason}), raised by the host in state {stage}.")
    if inputs.stage0:
        first = first_in_g0_order(inputs.stage0)
        return done(f"rejected:{first[0].code}", "stage0",
                    f"Stage 0 rejected the candidate: {first[0].code} ({first[0].message}); "
                    f"{len(first)} finding(s) in all.", failed_checks=[f.failed_check() for f in first])
    plan = inputs.plan
    canary = None if inputs.canary_skipped and inputs.canary is None else canary_gate(inputs.canary, plan)
    if canary is not None and canary.outcome:
        counts = ", ".join(f"{t} {n}" for t, n in canary.activation.items())
        return done(canary.outcome, "canary", f"Canary: {canary.findings[0].message} (activation {counts}).",
                    failed_checks=[f.failed_check() for f in canary.findings])
    full = inputs.full
    early = full_pass_outcome(full, plan["treatment_tasks"],
                              abort_after_invalid=inputs.abort_after_invalid * inputs.full_attempts)
    if early:
        invalid = [a for a in full.attempts if a["validity"] != "valid"]
        return done(early, "full", f"Full pass: {early} ({len(invalid)} invalid trials, "
                                   f"{sum(a['validity'] == 'rule_invalid' for a in invalid)} of them rule_invalid).")
    if inputs.parent_rerun_broken:
        return done("void:parent_rerun_infra", "parent_rerun", "The drift re-run of the parent was infra-broken.")

    pairing = pair(full, parent_classes, plan, flaky_targets=inputs.flaky_targets)
    mean = selection.parent_mean(inputs.parent_attempts, pairing.scored, own_full)
    doc["full"] = {"scored": pairing.scored, "passed": pairing.passed, "total": _num(pairing.total),
                   "parent_mean_on_scored": _num(mean), "rule_invalid": pairing.rule_invalid,
                   "infra_invalid": pairing.infra_invalid}
    failed, conditions = stage2_conditions(pairing, mean)
    conditions["c4"] = {"pass": None, "fix_repeats": [], "loss_repeats": []}
    doc.update(conditions=conditions, fixes=pairing.fixes, qualifying_fixes=pairing.qualifying_fixes,
               lost=list(pairing.lost))
    head = (f"Total {_shown(pairing.total)} {'>=' if pairing.total >= mean else '<'} parent mean {_shown(mean)} "
            f"on {len(pairing.scored)} scored tasks"
            + (f" ({inputs.full_attempts} attempts per task)" if inputs.full_attempts > 1 else ""))
    if failed:
        return done(f"rejected:{failed}", "decide",
                    f"{head}; {len(pairing.qualifying_fixes)} qualifying fix(es) of {len(pairing.fixes)} fix(es); "
                    f"{len(pairing.lost)} loss(es); no confirmation bought.")

    if inputs.confirm_skipped:  # explore, N >= 2 attempts per task: the N attempts are the evidence, no ACC-4
        conditions["c4"] = {"pass": None, "fix_repeats": [], "loss_repeats": [], "skipped": "no_confirmation"}
        return done("flagged", "decide",
                    f"{head}; qualifying fix(es) {', '.join(pairing.qualifying_fixes)}; {len(pairing.lost)} loss(es); "
                    f"no confirmation stage at {inputs.full_attempts} attempts per task: judged on the N attempts.")
    if inputs.confirm is None:
        raise ValueError(f"{inputs.id}: ACC-1 to ACC-3 hold, so deciding needs the confirmation trials")
    if inputs.confirm.broken:
        return done("void:confirm_infra", "confirm", f"{head}; the confirmation call was infra-broken.")
    expected = plan["expected"]
    results = confirm_trials(confirm_tasks(pairing), inputs.confirm, inputs.confirm_retry)
    late = [t for t in pairing.unscored_always if results[t][0] == "fail"]
    lost = [*pairing.lost, *late]
    a, b, fix_repeats, loss_repeats = acc4(pairing.qualifying_fixes, pairing.lost, results, expected)
    conditions["c3"] = {"pass": len(lost) <= 1, "lost": lost}
    conditions["c4"] = {"pass": False if a is False or b is False else True if a and b else None,
                        "fix_repeats": fix_repeats, "loss_repeats": loss_repeats}
    doc.update(lost=lost, late_losses=late, confirm={t: s for t, (s, _) in results.items()},
               confirm_signature={t: None if results[t][0] == "unscored" else signature(results[t][1], expected)
                                  for t in pairing.qualifying_fixes})
    outcome = "rejected:too_many_losses" if len(lost) > 1 else acc4_outcome(a, b)
    rule = describe(expected)
    return done(outcome, "decide",
                f"{head}; qualifying fix(es) {', '.join(pairing.qualifying_fixes)} ({rule}), repeated with the "
                f"signature: {', '.join(fix_repeats) or 'none'}; {len(lost)} loss(es) ({len(late)} late), "
                f"failed twice: {', '.join(loss_repeats) or 'none'}.")
