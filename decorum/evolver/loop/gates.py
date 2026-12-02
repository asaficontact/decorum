"""Stage 0 to stage 3: the gates and the acceptance rule (`03` sections 3 to 7; `02` section 3).

Pure: no clock, no network, no random source, no file access, no backend call. Version folders come in as
in-memory file maps (`version_dir.read_version`). Attempts are `attempt.json` contents (`02` section 5.6) and
summaries are `summary.json` contents (TR-5), as plain dicts. Classes and scores come from `select.py`; exact
fractions throughout.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterable, Mapping, NamedTuple, Sequence

import yaml

from loop import leak
from loop import select as selection

Attempt = Mapping[str, object]
Summary = Mapping[str, object]
Files = Mapping[str, bytes]  # path relative to the version folder -> bytes

APPEARANCE, REMOVAL = "appearance", "removal"
APPEARANCE_EFFECTS = ("refuse", "defer", "notify", "route")
REMOVAL_EFFECTS = ("refuse", "defer")
PLAN_KEYS = {"treatment_tasks", "expected", "rationale", "expected_effect"}
PROPOSAL_HEADINGS = ("Evidence", "Diagnosis", "Change", "Expected effect", "Risk controls",
                     "Generic justification")
TEXT_MAX_CHARS = 2000
RULEBOOK = "rulebook.yaml"
_RULE_FILE = re.compile(r"rules/[^/]+\.ts")  # a rule file or its test, directly inside rules/
_ALLOWED_IN_CHILD = re.compile(r"rulebook\.yaml|manifest\.json|rules/[^/]+\.ts")
_MISSING = object()  # an absent value: a key not in a mapping, or a plan that is absent or does not parse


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


# ------------------------------------------------------------------------------------ summary counts (section 3)


def form(expected: Mapping) -> str:
    """The plan's form, told apart by the count key `expected` carries (P2)."""
    return APPEARANCE if "min_count" in expected else REMOVAL


def activation(summary: Summary | None, expected: Mapping) -> int:
    """count(summary, expected): `rules[rule].by_hook[hook][effect]`, a missing key (or summary) being 0."""
    node: object = summary or {}
    for key in ("rules", expected["rule"], "by_hook", expected["hook"], expected["effect"]):
        node = node.get(key, {}) if isinstance(node, Mapping) else {}
    return node if isinstance(node, int) else 0


def signature(summary: Summary | None, expected: Mapping) -> bool:
    """The expected decision signature: count >= min_count (appearance) or count <= max_count, 0 (removal).
    A trial with no `summary.json` shows no signature in either form."""
    if summary is None:
        return False
    n = activation(summary, expected)
    return n >= expected["min_count"] if form(expected) == APPEARANCE else n <= expected["max_count"]


# ----------------------------------------------------------------------------------------------- stage 0 inputs

class Limits(NamedTuple):
    """`config.yaml` `limits` (G0.5)."""

    rule_files: int = 3
    rulebook_keys: int = 5
    changed_lines: int = 400


class GateRun(NamedTuple):
    """The host's full `check.sh` run (G0.6): its exit code, whether it ran past `stage0.gate_timeout_sec`,
    and the records of its `check-result.json`."""

    exit_code: int | None
    timed_out: bool
    records: Sequence[Mapping]


@dataclass(frozen=True)
class Stage0Inputs:
    """What one stage 0 try looks at. `proposal` and `plan` are the bytes of `out/proposal.md` and
    `out/check_plan.json` (None when absent). `changed_paths` is the diff of the workspace's `repo/` against
    the baseline commit, tracked and untracked, relative to `repo/`; None when that commit no longer exists.
    `classes` is the parent's S-snapshot (pooled, CLS-6); `parent_traces` maps each task to the parent's own
    traced attempts on it as (attempt label, summary) pairs (CP-7); `hook_effects` is `loop/hook_effects.json`
    `hooks`."""

    try_number: int
    child_name: str
    proposal: bytes | None
    plan: bytes | None
    changed_paths: Sequence[str] | None
    parent_files: Files
    child_files: Files
    parent_sha256: str
    child_sha256: str
    gate: GateRun
    corpus: leak.Corpus
    classes: Mapping[str, str]
    evolve_tasks: Sequence[str]
    parent_traces: Mapping[str, Sequence[tuple[str, Summary]]]
    hook_effects: Mapping[str, Sequence[str]]
    limits: Limits = Limits()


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
    findings: list[Finding] = []
    plan, missing = _outputs(inputs.proposal, inputs.plan)                                           # G0.1
    findings += missing
    findings += outside_child(inputs.changed_paths, inputs.child_name)                               # G0.2
    findings += forbidden_files(inputs.parent_files, inputs.child_files)                             # G0.4
    size = measure_size(inputs.parent_files, inputs.child_files)                                     # G0.5
    findings += size_findings(size, inputs.limits)
    findings += gate_findings(inputs.gate)                                                           # G0.6
    findings += leak_scan(inputs.parent_files, inputs.child_files, inputs.corpus)                    # G0.7
    plan_form = None
    if plan is not _MISSING:                                                                         # G0.8
        cp = validate_check_plan(plan, classes=inputs.classes, evolve_tasks=inputs.evolve_tasks,
                                 parent_files=inputs.parent_files, child_files=inputs.child_files,
                                 parent_traces=inputs.parent_traces, hook_effects=inputs.hook_effects)
        findings += cp
        plan_form = None if cp else form(plan["expected"])
    if inputs.proposal:                                                                              # G0.9
        findings += proposal_findings(inputs.proposal)
    findings = first_in_g0_order(findings)
    rejected = bool(findings) and inputs.try_number >= 2
    return Stage0Result(findings, size, plan_form, bool(findings) and not rejected,
                        f"rejected:{findings[0].code}" if rejected else None)


def check_result(gate_records: Sequence[Mapping], findings: Sequence[Finding]) -> list[dict]:
    """`stage0/check-result.json`: the gate's records, then one record per Evolver finding."""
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


def forbidden_files(parent: Files, child: Files) -> list[Finding]:
    """G0.4: inside the child only rulebook.yaml, rules/*.ts, rules/*.test.ts and manifest.json may differ."""
    return [Finding("G0.4", "forbidden_file", f"{p}: only rulebook.yaml, rules/*.ts and manifest.json may change",
                    file=p)
            for p in sorted(parent.keys() | child.keys())
            if parent.get(p) != child.get(p) and not _ALLOWED_IN_CHILD.fullmatch(p)]


# --------------------------------------------------------------------------------------------- G0.5 size limits


def _is_rule(path: str) -> bool:
    return bool(_RULE_FILE.fullmatch(path)) and not path.endswith(".test.ts")


def _lines(data: bytes) -> list[str]:
    return data.decode("utf-8", errors="replace").splitlines()


def _opcodes(old: bytes, new: bytes) -> list[tuple[str, int, int, int, int]]:
    return difflib.SequenceMatcher(None, _lines(old), _lines(new), autojunk=False).get_opcodes()


def _rulebook(data: bytes | None) -> dict | None:
    """The parsed rulebook, or None when it is absent or is not a YAML mapping (the gate's steps 4 and 6 fail
    such a version, G0.6)."""
    try:
        parsed = yaml.safe_load(data.decode("utf-8")) if data else None
    except (UnicodeDecodeError, yaml.YAMLError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _section(rulebook: Mapping, name: str) -> dict:
    value = rulebook.get(name)
    return value if isinstance(value, dict) else {}


def _canonical(value: object) -> object:
    """A form of a parsed YAML value in which `1` and `true` (equal in Python) differ."""
    if isinstance(value, dict):
        return "map", sorted((repr(k), _canonical(v)) for k, v in value.items())
    if isinstance(value, list):
        return "list", [_canonical(v) for v in value]
    return type(value).__name__, repr(value)


def _differs(a: object, b: object) -> bool:
    if a is _MISSING or b is _MISSING:
        return a is not b
    return _canonical(a) != _canonical(b)


def _changed_entries(old: Mapping, new: Mapping, prefix: str) -> list[str]:
    return [f"{prefix}{k}" for k in sorted(old.keys() | new.keys(), key=str)
            if _differs(old.get(k, _MISSING), new.get(k, _MISSING))]


def rulebook_changes(parent: bytes | None, child: bytes | None) -> list[str]:
    """The changed rulebook entries of G0.5: `forum.<key>`; `thread_types.<type>` for a type added or removed
    (it counts 1); `thread_types.<type>.<key>` inside a type present in both. A rulebook that does not parse
    adds no entry."""
    old, new = _rulebook(parent), _rulebook(child)
    if old is None or new is None:
        return []
    out = _changed_entries(_section(old, "forum"), _section(new, "forum"), "forum.")
    old_types, new_types = _section(old, "thread_types"), _section(new, "thread_types")
    for t in sorted(old_types.keys() | new_types.keys(), key=str):
        if t in old_types and t in new_types:
            a, b = old_types[t], new_types[t]
            out += _changed_entries(a if isinstance(a, dict) else {}, b if isinstance(b, dict) else {},
                                    f"thread_types.{t}.")
        else:
            out.append(f"thread_types.{t}")
    return out


def measure_size(parent: Files, child: Files) -> dict:
    """G0.5: `{ rule_files, rulebook_keys, changed_lines }` (`meta.size`)."""
    rule_files = [p for p in sorted(parent.keys() | child.keys())
                  if _is_rule(p) and parent.get(p) != child.get(p)]
    changed_lines = 0
    for p in [RULEBOOK, *rule_files]:
        for tag, i1, i2, j1, j2 in _opcodes(parent.get(p, b""), child.get(p, b"")):
            if tag != "equal":
                changed_lines += (i2 - i1) + (j2 - j1)
    return {"rule_files": len(rule_files),
            "rulebook_keys": len(rulebook_changes(parent.get(RULEBOOK), child.get(RULEBOOK))),
            "changed_lines": changed_lines}


def size_findings(size: Mapping[str, int], limits: Limits) -> list[Finding]:
    checks = (("rule_files", "too_many_rule_files", "rule files changed"),
              ("rulebook_keys", "too_many_rulebook_keys", "rulebook keys changed"),
              ("changed_lines", "too_many_lines", "lines changed in rulebook.yaml and rules/*.ts"))
    return [Finding("G0.5", code, f"{size[key]} {what}; the limit is {getattr(limits, key)}")
            for key, code, what in checks if size[key] > getattr(limits, key)]


# ------------------------------------------------------------------------------------------ G0.6 the full gate


def gate_findings(gate: GateRun) -> list[Finding]:
    """G0.6: the host's `check.sh` must exit 0 in time; its failed steps are copied into the findings: the message is
    `<step>: <message>`, followed by ` [<code>]` when the gate's record has a code (`type_error`, `test_failed`,
    `step_timeout`, ...; `cli.md` section 3.1), with the record's file, line and key."""
    if gate.timed_out:
        return [Finding("G0.6", "gate_timeout", "check.sh ran past stage0.gate_timeout_sec")]
    if gate.exit_code == 0:
        return []
    def message(r: Mapping) -> str:
        return f"{r['step']}: {r['message']}" + (f" [{r['code']}]" if r.get("code") else "")

    failed = [Finding("G0.6", "gate_failed", message(r), file=r.get("file"), line=r.get("line"), key=r.get("key"))
              for r in gate.records if r.get("status") == "fail"]
    return failed or [Finding("G0.6", "gate_failed", f"check.sh exited {gate.exit_code}")]


# ---------------------------------------------------------------------------------------------- G0.7 leak scan


def added_hunks(parent: Files, child: Files) -> list[leak.Hunk]:
    """The lines the child adds relative to the parent in rulebook.yaml and every rules/*.ts, tests included
    (a new file adds all its lines)."""
    hunks = []
    for p in sorted(child):
        if (p == RULEBOOK or _RULE_FILE.fullmatch(p)) and parent.get(p) != child[p]:
            new = _lines(child[p])
            hunks += [leak.Hunk(p, j1 + 1, new[j1:j2])
                      for tag, _, _, j1, j2 in _opcodes(parent.get(p, b""), child[p]) if tag in ("insert", "replace")]
    return hunks


def leak_scan(parent: Files, child: Files, corpus: leak.Corpus) -> list[Finding]:
    """G0.7 over the added lines; a held-out match names the file and line only."""
    return [Finding("G0.7", m.code, m.message, file=m.file, line=m.line)
            for m in leak.audit(added_hunks(parent, child), corpus)]


# ---------------------------------------------------------------------------------------- G0.8 the check plan


def _cp(detail: str, message: str) -> Finding:
    return Finding("G0.8", "check_plan_invalid", f"{detail}: {message}", file="out/check_plan.json", detail=detail)


def _shape(plan: object) -> str | None:
    """CP-1: why the plan does not have the shape of `02` section 5.4, or None."""
    if not isinstance(plan, dict) or set(plan) != PLAN_KEYS:
        return f"the plan must be a JSON object with exactly the keys {sorted(PLAN_KEYS)}"
    tasks, expected = plan["treatment_tasks"], plan["expected"]
    if not isinstance(tasks, list) or not all(isinstance(t, str) for t in tasks):
        return "treatment_tasks must be a list of task ids"
    if not isinstance(expected, dict):
        return "expected must be an object"
    counts = set(expected) & {"min_count", "max_count"}
    if set(expected) - counts != {"rule", "hook", "effect"} or len(counts) != 1:
        return "expected must have exactly rule, hook, effect and one of min_count, max_count"
    if not all(isinstance(expected[k], str) for k in ("rule", "hook", "effect")):
        return "expected.rule, expected.hook and expected.effect must be strings"
    return None


def _rule_value_changed(parent: Files, child: Files, rule: str) -> bool:
    """CP-4: the key's value differs under `forum` or under any thread type."""
    old, new = _rulebook(parent.get(RULEBOOK)) or {}, _rulebook(child.get(RULEBOOK)) or {}
    if _differs(_section(old, "forum").get(rule, _MISSING), _section(new, "forum").get(rule, _MISSING)):
        return True
    old_types, new_types = _section(old, "thread_types"), _section(new, "thread_types")
    for t in old_types.keys() | new_types.keys():
        a, b = old_types.get(t), new_types.get(t)
        if _differs(a.get(rule, _MISSING) if isinstance(a, dict) else _MISSING,
                    b.get(rule, _MISSING) if isinstance(b, dict) else _MISSING):
            return True
    return False


def _quotes(source: bytes | None, hook: str) -> bool:
    """The hook appears as a quoted string ('...', "..." or `...`) in a rule file."""
    pattern = r"(['\"`])" + re.escape(hook) + r"\1"
    return source is not None and re.search(pattern, source.decode("utf-8", errors="replace")) is not None


def _expected_findings(expected: Mapping, rule_file: str, parent: Files, child: Files,
                       hook_effects: Mapping[str, Sequence[str]]) -> list[Finding]:
    """CP-5."""
    out = []
    hook, effect, plan_form = expected["hook"], expected["effect"], form(expected)
    source, whose = (child.get(rule_file), "child") if plan_form == APPEARANCE else (parent.get(rule_file), "parent")
    if hook not in hook_effects:
        out.append(_cp("expected", f"{hook!r} is not one of the {len(hook_effects)} hooks"))
    elif (source is not None or plan_form == REMOVAL) and not _quotes(source, hook):
        out.append(_cp("expected", f"the hook {hook!r} does not appear as a quoted string in the {whose}'s "
                                   f"{rule_file}"))
    permitted = APPEARANCE_EFFECTS if plan_form == APPEARANCE else REMOVAL_EFFECTS
    if effect == "allow":
        out.append(_cp("expected", "allow is not a permitted effect: an allow proves nothing about a change; "
                                   "a change that loosens a rule uses the removal form"))
    elif effect not in permitted:
        out.append(_cp("expected", f"effect {effect!r} is not permitted in the {plan_form} form "
                                   f"(permitted: {', '.join(permitted)})"))
    elif hook in hook_effects and effect not in hook_effects[hook]:
        out.append(_cp("expected", f"the hook {hook!r} does not accept {effect!r} "
                                   f"(it accepts {', '.join(hook_effects[hook])})"))
    if plan_form == APPEARANCE:
        n = expected["min_count"]
        if type(n) is not int or n < 1:
            out.append(_cp("expected", f"min_count must be an integer >= 1, not {n!r}"))
    elif type(expected["max_count"]) is not int or expected["max_count"] != 0:
        out.append(_cp("expected", f"max_count must be 0, not {expected['max_count']!r}"))
    return out


def _new_against_parent(expected: Mapping, tasks: Sequence[str],
                        parent_traces: Mapping[str, Sequence[tuple[str, Summary]]]) -> list[Finding]:
    """CP-7: every treatment task has a traced attempt of the parent itself, and in each of them the expected
    decision is below `min_count` (appearance) or occurs at least once (removal)."""
    out = []
    appearance = form(expected) == APPEARANCE
    for t in tasks:
        traces = parent_traces.get(t, ())
        if not traces:
            out.append(_cp("expected_vs_parent", f"task {t}: the parent has no traced attempt of its own on it, "
                                                 "so its count cannot be shown"))
        for label, summary in traces:
            n = activation(summary, expected)
            if appearance and n >= expected["min_count"]:
                out.append(_cp("expected_vs_parent", f"task {t}, parent attempt {label}: count {n} already "
                                                     f"reaches min_count {expected['min_count']}"))
            elif not appearance and n < 1:
                out.append(_cp("expected_vs_parent", f"task {t}, parent attempt {label}: count {n}; a removal "
                                                     "needs the decision in every traced parent attempt"))
    return out


def validate_check_plan(plan: object, *, classes: Mapping[str, str], evolve_tasks: Sequence[str],
                        parent_files: Files, child_files: Files,
                        parent_traces: Mapping[str, Sequence[tuple[str, Summary]]],
                        hook_effects: Mapping[str, Sequence[str]]) -> list[Finding]:
    """CP-1 to CP-7 (G0.8). `classes` is the parent's S-snapshot (pooled never, CLS-6)."""
    problem = _shape(plan)                                                                           # CP-1
    if problem:
        return [_cp("shape", problem)]
    out: list[Finding] = []
    tasks, expected = plan["treatment_tasks"], plan["expected"]
    distinct = list(dict.fromkeys(tasks))
    want = min(2, sum(c == selection.NEVER for c in classes.values()))
    evolve = set(evolve_tasks)
    if len(tasks) != want:                                                                           # CP-2
        out.append(_cp("treatment_tasks", f"{len(tasks)} treatment tasks; the parent's never-passed tasks "
                                          f"call for {want}"))
    if len(distinct) != len(tasks):
        out.append(_cp("treatment_tasks", "the treatment tasks are not distinct"))
    out += [_cp("treatment_tasks", f"{t!r} is not an EVOLVE task") for t in distinct if t not in evolve]
    out += [_cp("treatment_not_never", f"task {t} is {classes.get(t, selection.UNKNOWN)} for the parent, "  # CP-3
                                       "not never-passed (pooled over the parent and its ancestors)")
            for t in distinct if t in evolve and classes.get(t) != selection.NEVER]
    rule_file = f"rules/{expected['rule']}.ts"                                                       # CP-4
    if not _is_rule(rule_file):
        out.append(_cp("rule_not_changed", f"{expected['rule']!r} is not a rule key: a rule file is rules/<key>.ts, "
                                           "never a *.test.ts"))
    elif rule_file not in child_files:
        out.append(_cp("rule_not_changed", f"the child has no rule file {rule_file}"))
    elif (child_files[rule_file] == parent_files.get(rule_file)
          and not _rule_value_changed(parent_files, child_files, expected["rule"])):
        out.append(_cp("rule_not_changed", f"the candidate changed neither {rule_file} nor the value of "
                                           f"{expected['rule']}"))
    expected_problems = _expected_findings(expected, rule_file, parent_files, child_files, hook_effects)  # CP-5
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
    pass of `--attempts N`), each task's `summary.json` (None when the trial folder has none; with N attempts the
    last one's), whether the call was infra-broken (`02` EA-17) and, for a full pass, whether it stopped with
    `too_many_invalid`. `attempt_summaries` holds each attempt's summary by (task, attempt number) when a task has
    more than one attempt."""

    attempts: Sequence[Attempt]
    summaries: Mapping[str, Summary | None] = field(default_factory=dict)
    broken: bool = False
    stopped: bool = False
    attempt_summaries: Mapping[tuple[str, int], Summary | None] = field(default_factory=dict)

    def by_task(self) -> dict[str, Attempt]:
        return {a["task"]: a for a in self.attempts}

    def groups(self) -> dict[str, list[Attempt]]:
        """Task -> its attempts in this call (one each, except in a full pass of N attempts)."""
        out: dict[str, list[Attempt]] = {}
        for a in self.attempts:
            out.setdefault(a["task"], []).append(a)
        return out

    def summary_of(self, attempt: Attempt) -> Summary | None:
        """The summary of one attempt: its own when recorded by attempt, else its task's."""
        key = (attempt["task"], attempt.get("attempt"))
        return self.attempt_summaries[key] if key in self.attempt_summaries else self.summaries.get(attempt["task"])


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
    counts = {t: activation(trials.summaries.get(t), expected) for t in treatment}
    plan_form = form(expected)

    def result(outcome: str | None, findings: list[Finding]) -> CanaryResult:
        return CanaryResult(outcome, findings, counts, plan_form)

    if trials.broken:                                                                                # G1.2
        return result("void:canary_infra", [Finding("G1.2", "canary_infra", "the canary call was infra-broken")])
    rule_errors = [Finding("G1.3", "canary_rule_error", f"task {a['task']}: validity {a['validity']}, "    # G1.3
                                                        f"rule_errors {_rule_errors(a, trials.summaries)}")
                   for a in trials.attempts
                   if a["validity"] == "rule_invalid" or _rule_errors(a, trials.summaries) > 0]
    if rule_errors:
        return result("rejected:canary_rule_error", rule_errors)
    infra = [Finding("G1.4", "canary_infra", f"task {a['task']}: infra_invalid after its retry")       # G1.4
             for a in trials.attempts if a["validity"] == "infra_invalid"]
    if infra:
        return result("void:canary_infra", infra)
    if not any(signature(trials.summaries.get(t), expected) for t in treatment):                    # G1.5
        bound = (f">= min_count {expected['min_count']}" if plan_form == APPEARANCE
                 else f"<= max_count {expected['max_count']}")
        shown = ", ".join(f"{t} {n}" for t, n in counts.items())
        return result("rejected:canary_no_activation",
                      [Finding("G1.5", "canary_no_activation",
                               f"{expected['rule']} / {expected['hook']} / {expected['effect']} counts {shown}; "
                               f"the {plan_form} form needs a count {bound} on a treatment task")])
    return result(None, [])


def _rule_errors(attempt: Attempt, summaries: Mapping[str, Summary | None]) -> int:
    summary = summaries.get(attempt["task"]) or {}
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


def pair(full: Trials, parent_classes: Mapping[str, str], plan: Mapping) -> Pairing:
    """G2.8 against the parent's D-snapshot (pooled never, CLS-6).

    With one attempt per task (every main and setup run, and an explore run at `full_attempts` 1) this is G2.8 as
    written. With N attempts per task (an explore run's full pass of `--attempts N`), per task: scored when any
    attempt is scored; its rate is passes over scored attempts (the total sums the rates, as the parent's mean does);
    passed (so a fix, when the parent never passed it) when any attempt passed; a qualifying fix when a passing
    attempt shows the plan's signature; lost (a parent-always task) when the child passed fewer than half of its
    scored attempts; rule or infra invalid when any attempt is. Each reduces to G2.8 when N is 1."""
    groups = full.groups()
    scored = sorted(t for t, g in groups.items() if any(a["scored"] for a in g))
    rates = {t: Fraction(sum(map(selection.passed, groups[t])), sum(bool(a["scored"]) for a in groups[t]))
             for t in scored}
    passed = sorted(t for t, g in groups.items() if any(map(selection.passed, g)))
    fixes = [t for t in passed if parent_classes.get(t) == selection.NEVER]
    return Pairing(
        scored=scored, passed=passed,
        rule_invalid=sorted(t for t, g in groups.items() if any(a["validity"] == "rule_invalid" for a in g)),
        infra_invalid=sorted(t for t, g in groups.items() if any(a["validity"] == "infra_invalid" for a in g)),
        fixes=fixes,
        qualifying_fixes=[t for t in fixes if t in plan["treatment_tasks"]
                          and any(selection.passed(a) and signature(full.summary_of(a), plan["expected"])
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
                   retry: Trials | None) -> dict[str, tuple[str, Summary | None]]:
    """G3.3: each confirmation task -> (pass | fail | unscored, the summary of the trial that counts); a task
    retried in `confirm-2` takes its retry trial. An infra-broken retry call maps its tasks to `unscored`
    (they were unscored after the first call), and ACC-4 decides on what there is."""
    usable = retry if retry is not None and not retry.broken else None
    out = {}
    for t in tasks:
        trials = usable if usable is not None and t in usable.by_task() else first
        out[t] = (_status(trials.by_task().get(t)), trials.summaries.get(t))
    return out


class Acc4(NamedTuple):
    a: bool | None             # ACC-4a: a qualifying fix repeats with the signature (None: unknown)
    b: bool | None             # ACC-4b: no stage 2 loss fails twice (None: unknown)
    fix_repeats: list[str]
    loss_repeats: list[str]


def acc4(qualifying: Sequence[str], lost2: Sequence[str], results: Mapping[str, tuple[str, Summary | None]],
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
    decision judges the N attempts (ACC-1 to ACC-3 on them). The defaults are every main and setup run."""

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

    pairing = pair(full, parent_classes, plan)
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
    rule = f"{expected['rule']} {expected['effect']}"
    return done(outcome, "decide",
                f"{head}; qualifying fix(es) {', '.join(pairing.qualifying_fixes)} ({rule}), repeated with the "
                f"signature: {', '.join(fix_repeats) or 'none'}; {len(lost)} loss(es) ({len(late)} late), "
                f"failed twice: {', '.join(loss_repeats) or 'none'}.")
