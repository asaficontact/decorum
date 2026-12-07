"""A scenario file (`loop/fake/scenarios/*.yaml`): the knobs of 02 section 6.5. Trial outcomes come only from
these knobs; the gates decide every round (`loop/decisions.py`). Keys (all optional):

```yaml
seed: 1                        # seeds the p_pass draws (with version hash, task, out folder, attempt index)
label: faux                    # results.json `backend`: local | faux (a "local-labelled fake")
cost_usd: 0.0                  # cost each run of a trial reports
versions:                      # by version name or hash; "*" for every other version
  "*": {p_pass: 0.9}
  v000-silo-base:
    tasks: {<task id>: {rewards: [1, 1, 0, 1, 1],
                        activation: {metric: rule_blocks, rule: hear_before_finalize, count: 1}, cost_usd: 1.4}}
                               # activation: one, or a list with one entry (or null) per call n. A behaviour
                               #   injection with set semantics (backend.activate_summary): afterwards the
                               #   trial's behaviour.count of the signature is `count`. A behaviour signature
                               #   (loop/behaviour.py) without its bound, plus `count`:
                               #   {metric: rule_blocks, rule: <rule name, optional>, count: n}
                               #   {metric: wiring_blocks | messages, from: <agent, optional>, to: <agent, optional>,
                               #    count: n}
                               #   {metric: actions, action: post|read|wait|finalize, count: n}
calls:                         # by out folder relative to the run folder (matched as a suffix)
  host/c000/eval/noise-2:
    crash_after_trials: 3      # stop after n trials with `exit_code` (default 1), complete: false; with exit
    exit_code: 1               #   code 3 `stopped` is `stop` (default max_cost)
    stop: too_many_invalid
    fail_runs: 1               # how many runs of the call the failure knobs apply to (default 1)
    hang_sec: 30               # sleep before running, with a child process whose pid goes to
                               #   <out>/hang-child.pid (subprocess mode only)
    trial_sec: 0.2             # sleep after each trial (so a test can watch results.json grow)
    bad_results: missing       # missing | invalid_schema | wrong_hash
    rule_error_on: [[<task>, 1]]           # [task, attempt index]: a valid failed trial (reward 0, no
                                           #   activation)
    rule_invalid_on: [[<task>, 1]]         # [task, attempt index]: a rule's check raised: rule_errors 1,
                                           #   rule_invalid, outcome invalid (a fail, never re-run, no activation)
    infra_error_on: [[<task>, 1, 2]]       # [task, attempt index, times]
    zero_cost_on: [[<task>, 1]]            # the trial reports a null cost
    activation_on: [[<task>, 1, {metric, ..., count}]]   # an activation for that trial of this call
    outcomes: {<task> or "*": "110"}       # per attempt of a call with --attempts N (VALIDATION, TEST): 1 pass,
                                           #   0 fail, E rule error (a failed trial), V rule_invalid, I infra error,
                                           #   - no trial; last char repeats
    models: {manager: <id>, member: <id>}  # the `models` written to this call's results.json
    bad_results: unlocked                  # also: results.json with `unlocked: true` (EA-39)
models_returned: [[4, [m-b]]]  # [call index, ids]: model ids of the fingerprint line of that call
check: {exit: 0, findings: []} # the fake gate; findings: [{step, message, file, line, key}]; timed_out: true
new_version: {exit: 0}
dry_run: {exit: 0}
kill_host_at: <point>          # the host kills itself (SIGKILL) at this fault point
proposer: {patch: good, knobs: [], cost_usd: 4.0, model: fake-proposer,
           hook_requests: {<slug>.md: <text>}}   # optional: written to out/hook-requests/ (EA-44)
rounds:                        # per round, the proposer's knobs over `proposer`; the last entry repeats
  - {proposer: {patch: good, knobs: [no_change]}}
```

`rewards[n - 1]` is used for the call whose out folder is `<stage>-<n>` (so the five noise calls take entries 1
to 5); past its end, `p_pass` (default 1) decides.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

SCENARIO_ENV = "DECORUM_FAKE_SCENARIO"
ROUND_DEFAULTS = {"proposer": None}
PROPOSER_DEFAULTS = {"patch": "good", "knobs": [], "cost_usd": 4.0, "model": "fake-proposer"}


class Scenario:
    def __init__(self, data: dict | None = None):
        self.data = data or {}
        self.seed = self.data.get("seed", 1)
        self.label = self.data.get("label", "faux")
        self.cost_usd = float(self.data.get("cost_usd", 0.0))
        self.kill_host_at = self.data.get("kill_host_at")

    @classmethod
    def load(cls, path: str | os.PathLike) -> Scenario:
        return cls(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_env(cls) -> Scenario:
        path = os.environ.get(SCENARIO_ENV)
        if not path:
            raise LookupError(f"{SCENARIO_ENV} must name a scenario file when the backend or proposer is fake")
        return cls.load(path)

    def version(self, name: str, sha256: str) -> dict:
        """The knobs of one version: the "*" entry overlaid by the entry of its name or hash."""
        versions = self.data.get("versions") or {}
        merged = dict(versions.get("*") or {})
        for key in (name, sha256):
            merged.update(versions.get(key) or {})
        return merged

    def task(self, version: dict, task: str) -> dict:
        knobs = {k: v for k, v in version.items() if k != "tasks"}
        knobs.update((version.get("tasks") or {}).get(task) or {})
        return knobs

    def call(self, out: Path) -> dict:
        for key, knobs in (self.data.get("calls") or {}).items():
            if str(out).endswith(key):
                return knobs or {}
        return {}

    def models_for_call(self, index: int) -> list[str] | None:
        for call_index, ids in self.data.get("models_returned") or []:
            if call_index == index:
                return list(ids)
        return None

    def command(self, name: str) -> dict:
        """The knobs of `check`, `new_version` or `dry_run`."""
        return self.data.get(name) or {}

    def round(self, number: int) -> dict:
        """The entry of round `number` (1-based); the last entry repeats."""
        rounds = self.data.get("rounds") or [{}]
        entry = rounds[min(number, len(rounds)) - 1] or {}
        if set(entry) - set(ROUND_DEFAULTS):
            raise ValueError(f"round {number}: only {sorted(ROUND_DEFAULTS)} may be set per round; outcomes come from "
                             f"the trial knobs and the gates, not {sorted(set(entry) - set(ROUND_DEFAULTS))}")
        return {**ROUND_DEFAULTS, **entry}

    def proposer(self, number: int) -> dict:
        spec = dict(PROPOSER_DEFAULTS)
        spec.update(self.data.get("proposer") or {})
        spec.update(self.round(number)["proposer"] or {})
        return spec
