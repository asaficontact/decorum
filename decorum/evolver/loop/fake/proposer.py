"""`FakeProposer`: applies a canned patch to the child and writes `out/proposal.md` and `out/check_plan.json`
(02 section 6.5; 04 section 13, EP-36, EP-37; 06 WE1.5).

The six patches are folders under `patches/`: `files/` (overlaid on the child, relative to the version folder),
`patch.yaml` (`base`: a patch applied first; `rulebook`: `forum` keys set in `rulebook.yaml`; `changes`: the
entries appended to the manifest's `changes`, replacing the base's when given), and the two output files.
`__TREATMENT_JSON__`, `__TREATMENT_1__` and `__REPO_1__` in any of them are replaced by the round's treatment
tasks and the first one's repository.

Knobs (scenario `proposer.knobs`): `no_change`, `oversize` and `leak` select the patches `null`, `oversize` and
`leaking`; `bad_plan`, `missing_heading`, `touch_outside`, `modify_evidence`, `fail_then_repair` (EP-36: `broken`,
`oversize` or `leaking` first, `good` on the repair turn), `timeout`, `no_cost_field` and `launch_failure`; for the
stage 0 rows of 07 section 6.1, `forbidden_file` (a `notes.md` in the child), `many_keys` (three more forum keys
set) and `long_rule` (151 comment lines added to the rule file). Two more keys of `proposer`: `extra_line`, a line
appended to `rules/task.verify.ts` (placeholders filled), and `check_plan`, an object written as the plan.

A session returns the fields of `result-N.json` (02 section 5.11) except `log`; `cost_usd` is None when the log
holds no cost, so the host charges the fallback (EA-23).
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path

import yaml

from loop.archive import read_json, utc_now, write_json_atomic, write_text_atomic
from loop.fake.scenario import Scenario

PATCHES = Path(__file__).resolve().parent / "patches"
KNOB_PATCHES = {"no_change": "null", "oversize": "oversize", "leak": "leaking"}
FIRST_TURN_PATCHES = ("broken", "oversize", "leaking")


class FakeProposer:
    def __init__(self, scenario: Scenario, isolation_level: str):
        self.scenario = scenario
        self.isolation_level = isolation_level  # with a fake proposer the configured level is recorded (02 6.5)

    def run(self, ws: Path, context: dict, log: Path) -> dict:
        """The first session. `context` holds `candidate`, `round`, `parent`, `child` (version names),
        `treatment` (task ids) and `repos` (task id to repository)."""
        spec = self.scenario.proposer(context["round"])
        knobs = set(spec["knobs"])
        session_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fake-proposer/{self.scenario.seed}/{context['candidate']}"))
        if "launch_failure" in knobs:
            return self._session(log, spec, session_id, cost=None, exit_code=1, launch_failed=True)
        patch = next((KNOB_PATCHES[k] for k in KNOB_PATCHES if k in knobs), spec["patch"])
        if "fail_then_repair" in knobs and patch not in FIRST_TURN_PATCHES:
            patch = "broken"
        apply_patch(patch, _child(ws, context), ws / "out", context)
        _stage0_knobs(_child(ws, context), ws / "out", knobs, spec, context)
        if "bad_plan" in knobs:
            write_text_atomic(ws / "out" / "check_plan.json", "{ not json\n")
        if "missing_heading" in knobs:
            text = (ws / "out" / "proposal.md").read_text(encoding="utf-8")
            write_text_atomic(ws / "out" / "proposal.md", text.replace("## Risk controls\n", "", 1))
        if "touch_outside" in knobs:
            write_text_atomic(ws / "repo" / "decorum" / "versions" / "notes.md", "a file beside the child\n")
        if "modify_evidence" in knobs:
            evidence = ws / "evidence" / "history.md"
            evidence.parent.mkdir(parents=True, exist_ok=True)
            with open(evidence, "a", encoding="utf-8") as f:
                f.write("| edited by the proposer |\n")
        timed_out = "timeout" in knobs
        cost = None if timed_out or "no_cost_field" in knobs else spec["cost_usd"]
        return self._session(log, spec, session_id, cost=cost, exit_code=None if timed_out else 0,
                             timed_out=timed_out)

    def repair(self, ws: Path, context: dict, log: Path, session_id: str, check_result: Path) -> dict:
        """The repair turn, resuming `session_id` with `check_result` (EP-35). With `fail_then_repair` it resets
        the child to the parent and applies `good`; otherwise it changes nothing."""
        spec = self.scenario.proposer(context["round"])
        if "fail_then_repair" in spec["knobs"]:
            child = _child(ws, context)
            parent = ws / "repo" / "decorum" / "versions" / context["parent"]
            shutil.rmtree(child / "rules")
            shutil.copytree(parent / "rules", child / "rules")
            shutil.copy2(parent / "rulebook.yaml", child / "rulebook.yaml")
            manifest = read_json(child / "manifest.json")
            write_json_atomic(child / "manifest.json", {**manifest, "changes": []})
            apply_patch("good", child, ws / "out", context)
        return self._session(log, spec, session_id, cost=spec["cost_usd"], exit_code=0)

    def parse_cost(self, log: Path) -> tuple[float, str] | None:
        """EA-23 step 1 on the fake's stream log: `total_cost_usd` of the last `result` event, if above 0."""
        if not log.exists():
            return None
        for line in reversed(log.read_text(encoding="utf-8").splitlines()):
            event = json.loads(line)
            if event.get("type") == "result" and (event.get("total_cost_usd") or 0) > 0:
                return float(event["total_cost_usd"]), "cli"
        return None

    def _session(self, log: Path, spec: dict, session_id: str, *, cost: float | None, exit_code: int | None,
                 timed_out: bool = False, launch_failed: bool = False) -> dict:
        started = utc_now()
        events = [] if launch_failed else [{"type": "system", "subtype": "init", "session_id": session_id}]
        if cost is not None:
            events.append({"type": "result", "session_id": session_id, "total_cost_usd": cost})
        write_text_atomic(log, "".join(json.dumps(e) + "\n" for e in events))
        return {"session_id": session_id, "model": spec["model"], "started_at": started, "ended_at": utc_now(),
                "duration_sec": 0, "exit_code": exit_code, "timed_out": timed_out, "launch_failed": launch_failed,
                "isolation_level": self.isolation_level, "cost_usd": cost, "cost_source": "cli" if cost else None}


def _stage0_knobs(child: Path, out: Path, knobs: set, spec: dict, context: dict) -> None:
    """The knobs that give one stage 0 finding each (07 section 6.1)."""
    rule = child / "rules" / "task.verify.ts"
    if "forbidden_file" in knobs:
        write_text_atomic(child / "notes.md", "a file the child may not hold (G0.4)\n")
    if "many_keys" in knobs:
        text = (child / "rulebook.yaml").read_text(encoding="utf-8")
        for key in ("task.scope", "task.reopen", "task.extra"):
            text = _set_forum_key(text, key, "on")
        write_text_atomic(child / "rulebook.yaml", text)
    if "long_rule" in knobs and rule.is_file():
        write_text_atomic(rule, rule.read_text(encoding="utf-8") + "".join(f"// line {i}\n" for i in range(151)))
    if spec.get("extra_line") and rule.is_file():
        write_text_atomic(rule, rule.read_text(encoding="utf-8") + _fill(spec["extra_line"], context) + "\n")
    if spec.get("check_plan") is not None:
        write_text_atomic(out / "check_plan.json", json.dumps(spec["check_plan"], indent=2) + "\n")


def _child(ws: Path, context: dict) -> Path:
    return ws / "repo" / "decorum" / "versions" / context["child"]


def apply_patch(name: str, child: Path, out: Path, context: dict) -> None:
    """Apply patch `name` to the version folder `child` and write its two output files to `out`. A `base` patch
    is applied first; the patch's own `changes`, when it has them, replace the base's in the manifest."""
    changes = _apply_files(name, child, context)
    if changes:
        manifest = read_json(child / "manifest.json")
        write_json_atomic(child / "manifest.json", {**manifest, "changes": manifest["changes"] + changes})
    for output in ("proposal.md", "check_plan.json"):
        write_text_atomic(out / output, _fill((PATCHES / name / output).read_text(encoding="utf-8"), context))


def _apply_files(name: str, child: Path, context: dict) -> list[dict]:
    """Overlay the files and set the rulebook keys of `name` (after its base); return its manifest changes."""
    spec = yaml.safe_load((PATCHES / name / "patch.yaml").read_text(encoding="utf-8")) or {}
    inherited = _apply_files(spec["base"], child, context) if spec.get("base") else []
    files = PATCHES / name / "files"
    for source in sorted(p for p in files.rglob("*") if p.is_file()) if files.is_dir() else []:
        write_text_atomic(child / source.relative_to(files), _fill(source.read_text(encoding="utf-8"), context))
    rulebook = child / "rulebook.yaml"
    text = rulebook.read_text(encoding="utf-8")
    for key, value in (spec.get("rulebook") or {}).items():
        text = _set_forum_key(text, key, value)
    write_text_atomic(rulebook, text)
    return spec.get("changes") or inherited


def _set_forum_key(text: str, key: str, value: str) -> str:
    """Set `forum.<key>` in a rulebook's text, keeping every other line (and comment) as it is."""
    line = re.compile(rf"^(  {re.escape(key)}:[ \t]*)\S+", re.M)
    if line.search(text):
        return line.sub(lambda m: m.group(1) + str(value), text, count=1)
    lines = text.split("\n")
    start = lines.index("forum:")
    end = start + 1
    while end < len(lines) and lines[end].startswith("  "):
        end += 1
    lines.insert(end, f"  {key}: {value}")
    return "\n".join(lines)


def _fill(text: str, context: dict) -> str:
    treatment = context["treatment"]
    return (text.replace("__TREATMENT_JSON__", json.dumps(treatment))
            .replace("__TREATMENT_1__", treatment[0])
            .replace("__REPO_1__", context["repos"].get(treatment[0], "")))
