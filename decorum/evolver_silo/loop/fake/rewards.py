#!/usr/bin/env python3
"""The rewards file (`DECORUM_FAUX_REWARDS`, contracts/cli.md 6.2) that makes a faux call behave as the same call on
the fake backend under a scenario (06 WE6.6, 07 Q-E6-6: full parity of the two free backends).

    rewards.py for-call <evaluate.sh arguments>   # writes the call's rewards file, prints its path

A fake scenario keys trial knobs by version name or hash, by task and by call (`<stage>-<n>`, 02 section 6.5); the
rewards file keys them by version hash, task and attempt. One file per call bridges the two: for the call's version
and every task it runs, each attempt's entry is what `FakeBackend` makes of that trial (`plan_trial`, the same
function the fake backend uses):

| Fake trial | Rewards-file entry |
|---|---|
| valid, reward r, activations a, cost c | `{"reward": r, "activation": a, "cost_usd": c}` (empty members left out) |
| the rule-error knob (`rule_error_on`, outcome `E`): a valid failed trial | `{"reward": 0}` |
| the rule-invalid knob (`rule_invalid_on`, outcome `V`): `rule_errors` 1, `rule_invalid` | `"rule_error"` |
| infra_invalid on every run (`infra_error_on` times >= runs, outcome `I`) | `"infra_error"` |
| infra_invalid on its first run only, then reward 1 with no override and no cost | `"infra_error_once"` |

The fake's trials are Silo trials: a behaviour activation (rule or wiring blocks, messages, actions) is written as
it is; the faux collector applies it to its copy of the fixture trial with the fake backend's own SET semantics
(`behaviour.set_count`, as `FakeBackend.activate_summary` does).
A knob the rewards file cannot say (a crash, a hang, bad results, scripted models, a null or non-zero cost on a
rule or infra error, an infra error followed by a failed or overridden run, no trial at all) raises
`NotEquivalent`: such a call has no faux twin. The scenario's `label` must be `faux`, the faux backend's own.

`for-call` reads the scenario from `DECORUM_FAKE_SCENARIO`, the version folder, dataset file, `--tasks`,
`--attempts`, `--retry-infra` and `--out` from the evaluate.sh arguments, and writes the file into
`DECORUM_FAUX_REWARDS_DIR` (else a temporary folder). A test's wrapper `evaluate.sh` runs it and then the real
collector with `DECORUM_FAUX_REWARDS` set to the printed path.
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/fake/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parents[1]))

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from loop import hashes
from loop.fake.backend import TrialPlan, plan_trial
from loop.fake.scenario import Scenario

# Call knobs a rewards-file entry can carry (the per-trial ones); any other knob of a call has no faux twin.
TRIAL_KNOBS = {"rule_error_on", "rule_invalid_on", "infra_error_on", "activation_on", "outcomes", "zero_cost_on",
               "trial_sec"}


class NotEquivalent(ValueError):
    """A fake trial or call the rewards file cannot reproduce."""


def entry_of(plan: TrialPlan, where: str) -> object:
    """The rewards-file entry of one planned fake trial (see the module table)."""
    if plan.code == "-":
        raise NotEquivalent(f"{where}: no trial (outcome '-')")
    if plan.cost is None:
        raise NotEquivalent(f"{where}: a null cost (zero_cost_on)")
    if plan.rule_invalid:  # the faux `rule_error` entry: the fixture's summary with rule_errors 1 -> rule_invalid
        if plan.cost:
            raise NotEquivalent(f"{where}: a rule_invalid trial with a cost ({plan.cost})")
        return "rule_error"
    if plan.rule_error:  # the rule-error knob: a valid failed trial
        if plan.cost:
            raise NotEquivalent(f"{where}: a failed trial (rule-error knob) with a cost ({plan.cost})")
        return {"reward": 0}
    if plan.infra:
        if plan.cost:
            raise NotEquivalent(f"{where}: an infra error with a cost ({plan.cost})")
        return "infra_error"
    if plan.infra_times:
        if plan.infra_times == 1 and plan.reward == 1 and not plan.activations and not plan.cost:
            return "infra_error_once"
        raise NotEquivalent(f"{where}: an infra error followed by a run other than a plain pass")
    entry: dict = {"reward": plan.reward}
    if plan.activations:
        entry["activation"] = [dict(a) for a in plan.activations]
    if plan.cost:
        entry["cost_usd"] = plan.cost
    return entry


def call_rewards(scenario: Scenario, version: str, version_sha: str, out: str | os.PathLike, tasks: list[str],
                 attempts: int = 1, retry_infra: int = 1) -> dict:
    """The rewards file of one call: `{version_sha: {task: [entry per attempt]}}`."""
    if scenario.label != "faux":
        raise NotEquivalent(f"scenario label {scenario.label!r}: the faux backend records `faux`")
    knobs = scenario.call(Path(out))
    extra = set(knobs) - TRIAL_KNOBS
    if extra:
        raise NotEquivalent(f"call {out}: knobs {sorted(extra)} have no rewards-file form")
    vknobs = scenario.version(version, version_sha)
    entries = {}
    for task in tasks:
        tknobs = scenario.task(vknobs, task)
        entries[task] = [entry_of(plan_trial(scenario, retry_infra, knobs, tknobs, version_sha, task, Path(out).name,
                                             k), f"{out} {task} attempt {k}")
                         for k in range(1, attempts + 1)]
    return {version_sha: entries}


def _arguments(argv: list[str]) -> tuple[list[str], dict[str, str]]:
    """(positional arguments, last value of each value flag) of an evaluate.sh argument vector."""
    switches = {"--resume", "--no-manifest-write", "--allow-unlocked", "--dry-run"}
    pos, values, i = [], {}, 0
    while i < len(argv):
        if argv[i] in switches:
            i += 1
        elif argv[i].startswith("--"):
            values[argv[i]] = argv[i + 1]
            i += 2
        else:
            pos.append(argv[i])
            i += 1
    return pos, values


def for_call(argv: list[str]) -> Path:
    """Write the rewards file of the evaluate.sh call `argv`; return its path."""
    pos, values = _arguments(argv)
    version_dir, dataset = Path(pos[0]).resolve(), Path(pos[1]).resolve()
    version = json.loads((version_dir / "manifest.json").read_text(encoding="utf-8"))["name"]
    tasks = values["--tasks"].split(",") if "--tasks" in values else \
        json.loads(dataset.read_text(encoding="utf-8"))["tasks"]
    out = Path(values["--out"]).resolve()
    data = call_rewards(Scenario.from_env(), version, hashes.hash_version(version_dir), out, tasks,
                        int(values.get("--attempts", 1)), int(values.get("--retry-infra", 0)))
    folder = Path(os.environ.get("DECORUM_FAUX_REWARDS_DIR") or tempfile.mkdtemp(prefix="decorum-faux-rewards-"))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{out.name}-{hashlib.sha256(str(out).encode()).hexdigest()[:12]}.json"
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "for-call":
        print("usage: rewards.py for-call <evaluate.sh arguments>", file=sys.stderr)
        return 2
    try:
        print(for_call(argv[1:]))
    except NotEquivalent as e:
        print(f"rewards.py: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
