"""`ScriptedDecisions`: E1's answers at the decision points of a round, read from the scenario's `rounds` list
(06 E1: "gate outcomes are scripted by the scenario until E2").

It implements the `Decisions` seam of `loop/evolve.py`; E2 replaces it with an implementation over `select.py` and
`gates.py`. Its picks are deliberately plain: the parent is named by the scenario, the parent's classes are the
base's noise classes (`task_classes.json`), the preservation task and the sentinels are taken in dataset order.
A call that came back infra-broken maps to the void reason of its stage (`03` section 9).
"""

from __future__ import annotations

import json
from statistics import fmean

from loop.archive import Archive, read_json
from loop.backend import EvalResult
from loop.fake.scenario import Scenario

STAGE0_STEPS = {"missing_output": "G0.1", "outside_child": "G0.2", "no_change": "G0.3", "forbidden_file": "G0.4",
                "too_many_rule_files": "G0.5", "too_many_rulebook_keys": "G0.5", "too_many_lines": "G0.5",
                "gate_failed": "G0.6", "gate_timeout": "G0.6", "leak_task_id": "G0.7", "leak_repo_name": "G0.7",
                "leak_task_text": "G0.7", "check_plan_invalid": "G0.8", "proposal_incomplete": "G0.9"}
CLASSES = ("never", "always", "flaky", "unknown")


class ScriptedDecisions:
    def __init__(self, scenario: Scenario, archive: Archive):
        self.scenario = scenario
        self.archive = archive

    def _round(self, cid: str) -> dict:
        return self.scenario.round(self.archive.get(cid)["round"])

    def _base_classes(self) -> dict:
        tasks = read_json(self.archive.run_dir / "task_classes.json")["tasks"]
        order = self.archive.state()["dataset"]["tasks"]
        return {cls: [t for t in order if tasks[t]["class"] == cls] for cls in CLASSES}

    def _plan(self, cid: str) -> dict:
        try:
            plan = json.loads((self.archive.candidates_dir / cid / "check_plan.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return plan if isinstance(plan, dict) else {}

    def _treatment(self, cid: str) -> list[str]:
        """The check plan's treatment tasks, or the parent's first two never-passed tasks without a usable plan."""
        tasks = self._plan(cid).get("treatment_tasks")
        if isinstance(tasks, list) and tasks:
            return list(tasks)
        return self.archive.get(cid)["s_snapshot"]["never"][:2]

    # ------------------------------------------------------------------------------ decision points
    def select_parent(self, round_number: int) -> dict | None:
        """SEL-1 to SEL-6: `{parent, selection, s_snapshot}`, or None when no flagged version has a never-passed
        task (scenario `parent: null`)."""
        script = self.scenario.round(round_number)
        if script["parent"] is None:
            return None
        return {"parent": script["parent"],
                "selection": {"top": script["parent"], "stalled": [], "exhausted": [], "reason": "top"},
                "s_snapshot": script["s_snapshot"] or self._base_classes()}

    def stage0(self, cid: str, inputs) -> dict:
        """G0.1 to G0.9 on one try (`inputs` is `evolve.Stage0Context`): the scenario's `stage0` entry for the
        try (`pass` or a code) decides; without one the gate's exit code does. Sizes are not measured here."""
        script = self._round(cid)["stage0"]
        n, gate = inputs.try_number, inputs.gate
        code = script[n - 1] if n <= len(script) else (
            "gate_timeout" if gate.timed_out else "gate_failed" if gate.exit_code == 1 else "pass")
        if code == "pass":
            return {"findings": [], "size": None, "repair": False, "outcome": None}
        finding = {"id": STAGE0_STEPS[code], "code": code, "message": f"scripted stage 0 finding ({code})",
                   "file": None, "line": None, "key": None}
        repair = n == 1 and code != "no_change"  # G0.3 gets no repair turn; try 2 findings reject
        return {"findings": [finding], "size": None, "repair": repair,
                "outcome": None if repair else f"rejected:{code}"}

    def canary_plan(self, cid: str) -> dict:
        """PRES-1 and the canary's task list: `meta.canary` without `form` and `activation`."""
        treatment = self._treatment(cid)
        snapshot = self.archive.get(cid)["s_snapshot"]
        always = [t for t in snapshot["always"] if t not in treatment]
        fallback = not always
        if fallback:
            always = [t for t in self.archive.state()["dataset"]["tasks"] if t not in treatment]
        return {"preservation_task": always[0], "preservation_fallback": fallback, "tasks": treatment + always[:1]}

    def canary(self, cid: str, result: EvalResult) -> dict:
        """G1.1 to G1.5: `{outcome, findings, activation, form}`; outcome None goes on to stage 2."""
        expected = self._plan(cid).get("expected")
        form = "removal" if isinstance(expected, dict) and "max_count" in expected else "appearance"
        outcome = "void:canary_infra" if result.status == "crash" else _outcome(self._round(cid)["canary"])
        return {"outcome": outcome, "findings": [], "activation": {}, "form": form}

    def pick_sentinels(self, cid: str) -> tuple[list[str], list[str], int]:
        """SENT-1 to SENT-3: (treatment sentinels, always sentinels, the parent's new cursor)."""
        cfg = self.archive.config()["gates"]
        meta = self.archive.get(cid)
        always = meta["s_snapshot"]["always"]
        cursor = self.archive.state()["sentinel_cursor"].get(meta["parent"], 0)
        n = min(cfg["sentinels_always"], len(always))
        picked = [always[(cursor + i) % len(always)] for i in range(n)]
        return self._treatment(cid)[:cfg["sentinels_treatment"]], picked, (cursor + n) % len(always) if always else 0

    def full(self, cid: str, full: EvalResult, sentinels: EvalResult) -> dict:
        """G2.2 to G2.6: `{outcome, sentinel}`. A trigger in `sentinel` starts the parent re-run."""
        start = self.archive.state()["full_start"]
        trials = [t for e in (sentinels.results or {}).get("attempts", []) for t in e["trials"]]
        scored = [t for t in trials if t["outcome"] != "infra_error"]
        script = self._round(cid)["full"]
        block = {"treatment": start["sentinel_treatment"], "always": start["sentinel_always"], "scored": len(scored),
                 "treatment_passes": [], "flips": [], "cumulative": {"trials": len(scored), "passes": len(scored)},
                 "trigger": "flips" if script == "drift" else None, "drift_rerun": False}
        outcome = "void:infra_broken" if full.status == "crash" else None if script == "drift" else _outcome(script)
        return {"outcome": outcome, "sentinel": block}

    def parent_rerun(self, cid: str, result: EvalResult) -> str | None:
        """G2.7: an outcome, or None to go on to the confirmation."""
        if result.status == "crash":
            return "void:parent_rerun_infra"
        return _outcome(self._round(cid)["parent_rerun"])

    def confirm_tasks(self, cid: str) -> list[str] | None:
        """G3.1, G3.2: the confirmation call's tasks, or None when no call is bought (`skip`)."""
        script = self._round(cid)["confirm"]
        return None if script == "skip" else list(script)

    def confirm_retry(self, cid: str, result: EvalResult) -> list[str]:
        """G3.3: the tasks whose confirmation trial is still unscored, retried once."""
        if result.results is None:
            return list(self.archive.get(cid)["confirm"]["tasks"])
        trials = [t for e in result.results["attempts"] for t in e["trials"]]
        done = {t["task"] for t in trials if t["outcome"] != "infra_error"}
        return [t for t in self.archive.get(cid)["confirm"]["tasks"] if t not in done]

    def decide(self, cid: str) -> dict:
        """ACC-1 to ACC-4, G3.4: the fields of `decision.json` after state `decide`."""
        outcome = self._round(cid)["outcome"]
        meta = self.archive.get(cid)
        full = [a for a in self.archive.attempts(cid) if a["stage"] == "full"]
        scored = [a["task"] for a in full if a["scored"]]
        passed = [a["task"] for a in full if a["pass"]]
        snapshot = meta["s_snapshot"]
        return {"outcome": outcome, "summary": f"Scripted outcome of the E1 scenario: {outcome}.",
                "parent": {"id": meta["parent"], "passes": None, "mean": None, **snapshot},
                "full": {"scored": scored, "passed": passed, "total": len(passed), "parent_mean_on_scored": None,
                         "rule_invalid": [a["task"] for a in full if a["validity"] == "rule_invalid"],
                         "infra_invalid": [a["task"] for a in full if a["validity"] == "infra_invalid"]},
                "conditions": {c: {"pass": None} for c in ("c1", "c2", "c3", "c4")}}

    def score(self, cid: str) -> str:
        """SC-2, for `status`: the mean of the totals of the version's score passes (noise or fresh); `*` marks a
        flagged version still scored on its stage 2 pass."""
        stage = "noise" if cid == "c000" else "fresh"
        totals: dict[str, int] = {}
        for a in self.archive.attempts(cid):
            if a["stage"] == stage:
                totals[a["source"]["out"]] = totals.get(a["source"]["out"], 0) + bool(a["pass"])
        if totals:
            return f"{fmean(totals.values()):.2f}"
        return f"{sum(bool(a['pass']) for a in self.archive.attempts(cid) if a['stage'] == 'full')}*"


def _outcome(script: str) -> str | None:
    return None if script == "pass" else script
