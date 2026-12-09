"""Builders shared by the E2 tests: attempts, trial folders and the parent of the worked examples of `03` section 6,
on the Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md sections 2, 4 and 5): a plan's `expected` is a behaviour
signature, counted in a trial folder (`summary.json` `team`); a version folder holds `rulebook.py`, `wiring.json`
and `manifest.json`."""

from __future__ import annotations

import atexit
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

from conftest import EVOLVER, LOOP_FIXTURES
from loop import gates, hashes, leak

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


_TRIALS = Path(tempfile.mkdtemp(prefix="ep-e2-trials-"))  # a handful of tiny folders, removed at exit
atexit.register(shutil.rmtree, _TRIALS, True)


RULE = "hear_before_finalize"  # the rule of the worked examples' plan (the fake proposer's `good` patch adds it)


def summ(blocks: int | None = 0, rule: str = RULE, rule_errors: int = 0, wiring_blocks: int = 0) -> Path:
    """A team trial folder reduced to what the gates read: `summary.json` whose `team.blocks` holds `blocks` blocks
    by `rule` (and `wiring_blocks` messages from agent 0 to agent 3 blocked by the wiring) and `rule_errors`, and an
    empty `sessions/`; `blocks=None` leaves the `team` member out. Folders are shared between calls with the same
    arguments (never changed after creation)."""
    folder = _TRIALS / f"{blocks}-{rule}-{rule_errors}-{wiring_blocks}"
    if not folder.exists():
        tmp = folder.with_name(folder.name + ".tmp")
        (tmp / "sessions").mkdir(parents=True)
        summary: dict = {"mode": "silo", "valid": True, "validity": "valid", "rule_errors": rule_errors}
        if blocks is not None:
            by_pair = {"0->3": wiring_blocks} if wiring_blocks else {}
            summary["team"] = {"success": True, "rounds": 3, "agents_finalized": 5,
                               "actions": {"post": 10, "read": 10, "wait": 5, "finalize": 5 + blocks},
                               "messages": {"sent": 10, "by_pair": {"0->1": 5, "1->0": 5}},
                               "blocks": {"total": blocks + wiring_blocks, "by_rule": {rule: blocks} if blocks else {},
                                          "by_pair": by_pair}}
        (tmp / "summary.json").write_text(json.dumps(summary))
        tmp.rename(folder)
    return folder


def trials(cand: str, stage: str, results: dict[str, str], blocks: dict[str, int] | None = None,
           **kw) -> gates.Trials:
    """One call's trials: task -> result letter; scored trials carry a trial folder with their blocks by `RULE`."""
    blocks = blocks or {}
    return gates.Trials([att(cand, t, stage, r) for t, r in results.items()],
                        {t: None if r == "I" else summ(blocks.get(t, 0)) for t, r in results.items()}, **kw)


# ------------------------------------------------------------------------- the parent of the worked examples

NEVER = ["flipt-a1", "nodebb-b2", "ol-j9", "tele-k1"]
ALWAYS = ["vuls-c3", "ansible-d4", "gin-e5"] + [f"al-{i:02d}" for i in range(1, 9)]
FLAKY = {"qute-h8": "11-01", "navi-p4": "1-000", "fl-1": "01110", "fl-2": "00111", "fl-3": "01110"}
TASKS = sorted(NEVER + ALWAYS + list(FLAKY))
PLAN = {"treatment_tasks": ["flipt-a1", "nodebb-b2"],
        "expected": {"metric": "rule_blocks", "rule": RULE, "min_count": 1},
        "rationale": "On both tasks agents finalized before they had read the others' messages, and the answers "
                     "differed.",
        "expected_effect": "The rule blocks a finalize that comes too early, so the agents read first and agree."}
REMOVAL_EXPECTED = {"metric": "rule_blocks", "rule": RULE, "max_count": 0}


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


def full(passed: set[str], infra: set[str] = frozenset(), blocks: dict[str, int] | None = None) -> gates.Trials:
    """The candidate's stage 2 pass over all 20 tasks."""
    return trials("c004", "full", {t: "I" if t in infra else "P" if t in passed else "F" for t in TASKS}, blocks)


def canary() -> gates.Trials:
    return trials("c004", "canary", {"flipt-a1": "F", "nodebb-b2": "F", "al-01": "P"}, {"flipt-a1": 2})


# ------------------------------------------------------------------------- the Silo base and its children

RULEBOOK, WIRING = "rulebook.py", "wiring.json"
BASE_VERSION = "v000-silo-base"
SILO_BASE = EVOLVER / "versions" / BASE_VERSION  # the arm's root version: no rules, every pair connected
CHAIN = json.dumps({"edges": [[0, 1], [1, 2], [2, 3], [3, 4]]}, indent=1) + "\n"  # a valid wiring: a chain


def rule_text(name: str = RULE, peers: int = 3) -> str:
    """One rule in the rulebook's format, appended to a child's `rulebook.py` (10 lines)."""
    return f'''

@rule(
    applies_to="finalize",
    max_blocks=3,
    statement="Do not finalize before you have heard from at least {peers} other agents.",
    message="You have heard from {{peers_heard_from}} agent(s). Read your messages before finalizing.",
)
def {name}(event, view):
    return view.peers_heard_from >= {peers}
'''


def silo_base(dest: Path, name: str = BASE_VERSION) -> Path:
    """A copy of the arm's root version `decorum/evolver_silo/versions/v000-silo-base` at `dest/<name>`, its
    manifest named `name`."""
    shutil.copytree(SILO_BASE, dest / name)
    manifest = json.loads((dest / name / "manifest.json").read_text())
    manifest["name"] = name
    (dest / name / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return dest / name


def silo_version(dest: Path, name: str = "v900-fixture", rules: tuple[str, ...] = (RULE,)) -> Path:
    """A Silo version folder `dest/<name>` that is a child of the base: the base's files with one rule per name of
    `rules` appended to `rulebook.py`, and a manifest naming `name`, its parent `v000-silo-base` with its hash and
    one `rule` change per rule. It stands where the kernel's contract fixture `v900-fixture` stood in the tests of
    the other arms (a version that is not the root)."""
    folder = silo_base(dest, name)
    (folder / RULEBOOK).write_text((SILO_BASE / RULEBOOK).read_text() + "".join(rule_text(r) for r in rules))
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest.update(parent=BASE_VERSION, parent_sha256=hashes.hash_version(SILO_BASE),
                    summary="A child of the Silo base (loop tests).", changes=[rule_change(r) for r in rules])
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return folder


def rule_change(name: str = RULE, what: str = "added a rule: an agent hears three others before it finalizes") -> dict:
    """The manifest change entry of a change to `rulebook.py` (component `rule`)."""
    return {"component": "rule", "key": f"{RULEBOOK}:{name}", "what": what,
            "why": "agents finalized before reading what the others had sent"}


def wiring_change(what: str = "the agents form a chain") -> dict:
    """The manifest change entry of a change to `wiring.json` (component `prompt`: the contract's list is closed)."""
    return {"component": "prompt", "key": WIRING, "what": what, "why": "too many messages crossed"}


def set_changes(version: Path, changes: list[dict]) -> None:
    """Rewrite a version folder's manifest `changes` (as a proposer records its change)."""
    manifest = json.loads((version / "manifest.json").read_text())
    manifest["changes"] = changes
    (version / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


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
