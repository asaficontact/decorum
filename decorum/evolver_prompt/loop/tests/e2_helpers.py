"""Builders shared by the E2 tests: attempts, summaries and the parent of the worked examples of `03` section 6."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from conftest import LOOP_FIXTURES
from loop import gates, leak

# result letters: P pass, F fail, E rule_invalid (a scored fail), I infra_invalid (not scored); "1 0 E -" in patterns
_RESULT = {"P": (True, "valid"), "F": (False, "valid"), "E": (False, "rule_invalid"), "I": (None, "infra_invalid")}
_PATTERN = {"1": "P", "0": "F", "E": "E", "-": "I"}


def att(cand: str, task: str, stage: str, result: str, *, n: int = 1, for_candidate: str | None = None,
        kind: str | None = None) -> dict:
    """One `attempt.json` (the fields the gates read)."""
    ok, validity = _RESULT[result]
    return {"candidate": cand, "task": task, "attempt": n, "stage": stage, "for_candidate": for_candidate,
            "sentinel_kind": kind, "pass": ok, "valid": validity == "valid", "validity": validity,
            "scored": validity != "infra_invalid", "rule_errors": int(validity == "rule_invalid")}


def pattern(cand: str, task: str, pat: str, stage: str = "noise") -> list[dict]:
    """One attempt per character of a `task_classes.json` pattern (`1`, `0`, `E`, `-`)."""
    return [att(cand, task, stage, _PATTERN[c], n=i) for i, c in enumerate(pat, start=1)]


def summ(refuse: int | None = 0, rule: str = "task.verify", hook: str = "task.close", effect: str = "refuse",
         rule_errors: int = 0) -> dict:
    """A summary.json reduced to what the gates read; `refuse=None` leaves the hook out of `by_hook`."""
    by_hook = {} if refuse is None else {hook: {"evaluations": refuse + 1, "allow": 1, effect: refuse}}
    return {"rule_errors": rule_errors, "rules": {rule: {"by_hook": by_hook}}}


def trials(cand: str, stage: str, results: dict[str, str], refusals: dict[str, int] | None = None,
           **kw) -> gates.Trials:
    """One call's trials: task -> result letter; scored trials carry a summary with their refusal count."""
    refusals = refusals or {}
    return gates.Trials([att(cand, t, stage, r) for t, r in results.items()],
                        {t: None if r == "I" else summ(refusals.get(t, 0)) for t, r in results.items()}, **kw)


# ------------------------------------------------------------------------- the parent of the worked examples

NEVER = ["flipt-a1", "nodebb-b2", "ol-j9", "tele-k1"]
ALWAYS = ["vuls-c3", "ansible-d4", "gin-e5"] + [f"al-{i:02d}" for i in range(1, 9)]
FLAKY = {"qute-h8": "11-01", "navi-p4": "1-000", "fl-1": "01110", "fl-2": "00111", "fl-3": "01110"}
TASKS = sorted(NEVER + ALWAYS + list(FLAKY))
PLAN = {"treatment_tasks": ["flipt-a1", "nodebb-b2"],
        "expected": {"rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1},
        "rationale": "Both tasks closed with no test run and failed.",
        "expected_effect": "Closes are refused until tests ran."}


def base_noise() -> list[dict]:
    """`c000` of `03` sections 1 and 6: 5 noise passes with totals 13, 14, 14, 14, 13 and two unscored trials;
    4 never, 11 always, 5 flaky; `qute-h8` is `11-01` (r = 0.75); score (the sum of r) exactly 13.8."""
    out = []
    for t in TASKS:
        out += pattern("c000", t, "00000" if t in NEVER else "11111" if t in ALWAYS else FLAKY[t])
    return out


def sentinels(treatment: dict[str, str] | None = None, always: dict[str, str] | None = None,
              child: str = "c004") -> list[dict]:
    """The parent's 5 sentinel trials of the round: by default it fails both treatment tasks and passes
    three always tasks (0 flips)."""
    treatment = treatment or {"flipt-a1": "F", "nodebb-b2": "F"}
    always = always or {"al-01": "P", "al-02": "P", "al-03": "P"}
    return ([att("c000", t, "sentinel", r, for_candidate=child, kind="treatment") for t, r in treatment.items()]
            + [att("c000", t, "sentinel", r, for_candidate=child, kind="always") for t, r in always.items()])


def full(passed: set[str], infra: set[str] = frozenset(), refusals: dict[str, int] | None = None) -> gates.Trials:
    """The candidate's stage 2 pass over all 20 tasks."""
    return trials("c004", "full", {t: "I" if t in infra else "P" if t in passed else "F" for t in TASKS}, refusals)


def canary() -> gates.Trials:
    return trials("c004", "canary", {"flipt-a1": "F", "nodebb-b2": "F", "al-01": "P"}, {"flipt-a1": 2})


def inputs(full_trials: gates.Trials, *, parent_extra: list[dict] | None = None, confirm: gates.Trials | None = None,
           confirm_retry: gates.Trials | None = None, plan: dict | None = None,
           canary_trials: gates.Trials | None = None) -> gates.DecisionInputs:
    """`DecisionInputs` of candidate `c004` of parent `c000`; `parent_extra` replaces the default sentinels."""
    parent = base_noise() + (sentinels() if parent_extra is None else parent_extra)
    plan = plan or PLAN
    picks = [a["task"] for a in parent if a["stage"] == "sentinel" and a["sentinel_kind"] == "always"]
    sentinel = gates.sentinel_record(parent, "c004", plan["treatment_tasks"], picks)
    return gates.DecisionInputs(id="c004", parent="c000", tasks=TASKS, parent_attempts=parent, ancestor_attempts=[],
                                plan=plan, canary=canary_trials or canary(), full=full_trials, sentinel=sentinel,
                                confirm=confirm, confirm_retry=confirm_retry)


# ------------------------------------------------------------------------- the leak corpus of the fixture tasks


def split_datasets(dest: Path) -> dict[str, Path]:
    """fixture-20 split by repository: EVOLVE alpha and beta, VALIDATION gamma, TEST delta and epsilon."""
    source = json.loads((LOOP_FIXTURES / "datasets" / "fixture-20.json").read_text())
    repos = {"evolve": ("alpha", "beta"), "validation": ("gamma",), "test": ("delta", "epsilon")}
    out = {}
    for split, names in repos.items():
        tasks = [t for t in source["tasks"] if source["task_meta"][t]["repo"].split("/")[1] in names]
        data = {**source, "name": f"fixture-{split}", "tasks": tasks,
                "hash": hashlib.sha256("\n".join([source["benchmark"], *tasks]).encode()).hexdigest()[:12],
                "task_meta": {t: source["task_meta"][t] for t in tasks}}
        out[split] = dest / f"fixture-{split}.json"
        out[split].write_text(json.dumps(data))
    return out


def corpus(dest: Path, allow: tuple[str, ...] = ()) -> leak.Corpus:
    return leak.load_corpus(split_datasets(dest), allow=allow,
                            env={"SWEPRO_DIR": str(LOOP_FIXTURES / "swebench-pro")})


def fixture_task(repo: str, number: int) -> str:
    """The id of the fixture task `Fixture task <number>` of repository `fixture/<repo>`."""
    root = LOOP_FIXTURES / "swebench-pro" / "v2" / "tasks"
    (task,) = [p.name for p in root.iterdir() if p.name.startswith(f"instance_fixture__{repo}-")
               and f"## Fixture task {number:02d}\n" in (p / "instruction.md").read_text()]
    return task
