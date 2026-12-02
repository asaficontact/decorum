"""`FakeProposer`: applies a canned patch to the child and writes `out/proposal.md` and `out/check_plan.json`
(02 section 6.5; 04 section 13, EP-36, EP-37; 06 WE1.5).

The prompt surface (docs/PRDs/evolver-prompt/PLAN.md 4.2): the proposer edits only `playbook/lead.md` (and the
manifest, change component `prompt`). The six patches are folders under `patches/`: `append/` (each file's text
appended to the child's file of the same path, which is created when missing), `files/` (overlaid whole),
`patch.yaml` (`base`: a patch applied first; `rulebook`: `forum` keys set in `rulebook.yaml`, for a knob that must
touch a file outside the surface; `changes`: the entries appended to the manifest's `changes`, replacing the base's
when given), and the two output files. `__TREATMENT_JSON__`, `__TREATMENT_1__` and `__REPO_1__` in any of them are
replaced by the round's treatment tasks and the first one's repository.

| Patch | playbook/lead.md | check_plan.json `expected` |
|---|---|---|
| `good` | a section asking for a fresh `tester` subagent before finishing | spawns, role tester, min_count 1 |
| `null` | unchanged | as good |
| `broken` | good + a line with template syntax (`{{ max_subagents }}`): the stage 0 prompt check fails | as good |
| `non_activating` | a section asking for a `reviewer` | spawns, role reviewer (never shown by default) |
| `oversize` | good + a 430-line checklist (over 6000 bytes and 400 changed lines) | as good |
| `leaking` | good + a line naming the first treatment task and its repository | as good |

Knobs (scenario `proposer.knobs`): `no_change`, `oversize` and `leak` select the patches `null`, `oversize` and
`leaking`; `bad_plan`, `missing_heading`, `touch_outside`, `modify_evidence`, `fail_then_repair` (EP-36: `broken`,
`oversize` or `leaking` first, `good` on the repair turn), `timeout`, `no_cost_field` and `launch_failure`; for the
stage 0 rows of 07 section 6.1, `forbidden_file` (a `notes.md` in the child), `many_keys` (five forum keys set in
`rulebook.yaml`, a file outside the prompt surface) and `long_prompt` (alias `long_rule`: 401 lines appended to
`playbook/lead.md`). Two more keys of `proposer`: `extra_line`, a line appended to `playbook/lead.md` (placeholders
filled), and `check_plan`, an object written as the plan.

It acts on the real exported workspace that `workspace.create` built (EA-47), as a session would: the child folder
and `out/` are writable; the knobs that write elsewhere (`touch_outside`, `modify_evidence`) first give themselves
the write bit, as a session running as the operator (`host_user`) could.

A session returns the fields of `result-N.json` (02 section 5.11) except `log`; `cost_usd` is None when the log
holds no cost, so the host charges the fallback (EA-23). A launch failure's cost is what `parse_cost` reads from
its log (None: no spend entry, EA-32 h).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path

import yaml

from loop import proposer as real_proposer
from loop.archive import read_json, utc_now, write_json_atomic, write_text_atomic
from loop.fake.scenario import Scenario
from loop.workspace import Workspace

PATCHES = Path(__file__).resolve().parent / "patches"
LEAD_MD = "playbook/lead.md"  # the one editable prompt file (PLAN.md 4.2)
KNOB_PATCHES = {"no_change": "null", "oversize": "oversize", "leak": "leaking"}
FIRST_TURN_PATCHES = ("broken", "oversize", "leaking")


class FakeProposer:
    def __init__(self, scenario: Scenario, isolation_level: str):
        self.scenario = scenario
        self.isolation_level = isolation_level  # with a fake proposer the configured level is recorded (02 6.5)

    def measure_isolation(self, run_id: str) -> str:
        """02 section 6.5: no container is started; the configured level is the measured one."""
        return self.isolation_level

    def link_evidence(self, level: str) -> bool:
        return False  # no container mounts the evidence read-only: real copies (EA-47 step 6)

    def cleanup(self, ws: Workspace) -> bool:
        return True  # no container to remove

    def run(self, ws: Workspace, context: dict, launch: real_proposer.Launch) -> dict:
        """The first session. `context` holds `candidate`, `round`, `parent`, `child` (version names),
        `treatment` (task ids) and `repos` (task id to repository)."""
        spec = self.scenario.proposer(context["round"])
        knobs = set(spec["knobs"])
        session_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fake-proposer/{self.scenario.seed}/{context['candidate']}"))
        write_text_atomic(launch.log, "")  # a session's log exists from its start (02 section 4, crash table)
        if "launch_failure" in knobs:
            return self._session(launch, spec, session_id, cost=None, exit_code=1, launch_failed=True)
        patch = next((KNOB_PATCHES[k] for k in KNOB_PATCHES if k in knobs), spec["patch"])
        if "fail_then_repair" in knobs and patch not in FIRST_TURN_PATCHES:
            patch = "broken"
        apply_patch(patch, ws.child_dir, ws.out, context)
        _stage0_knobs(ws.child_dir, ws.out, knobs, spec, context)
        if "bad_plan" in knobs:
            write_text_atomic(ws.out / "check_plan.json", "{ not json\n")
        if "missing_heading" in knobs:
            text = (ws.out / "proposal.md").read_text(encoding="utf-8")
            write_text_atomic(ws.out / "proposal.md", text.replace("## Risk controls\n", "", 1))
        if "touch_outside" in knobs:
            with _writable(ws.versions):
                write_text_atomic(ws.versions / "notes.md", "a file beside the child\n")
        if "modify_evidence" in knobs:
            evidence = ws.evidence / "history.md"
            with _writable(ws.evidence), _writable(evidence):
                with open(evidence, "a", encoding="utf-8") as f:
                    f.write("| edited by the proposer |\n")
        for name, body in (spec.get("hook_requests") or {}).items():  # EA-44: out/hook-requests/<slug>.md
            (ws.out / "hook-requests").mkdir(exist_ok=True)
            write_text_atomic(ws.out / "hook-requests" / name, body)
        timed_out = "timeout" in knobs
        cost = None if timed_out or "no_cost_field" in knobs else spec["cost_usd"]
        return self._session(launch, spec, session_id, cost=cost, exit_code=None if timed_out else 0,
                             timed_out=timed_out)

    def repair(self, ws: Workspace, context: dict, launch: real_proposer.Launch, session_id: str,
               check_result: Path) -> dict:
        """The repair turn, resuming `session_id` with `check_result` (EP-35), which is written byte for byte to
        `out/check-result.json` as the real repair turn does (never through a link the session left there). With
        `fail_then_repair` it resets the child to the parent (`playbook/`, `rules/`, `rulebook.yaml`, no `notes.md`,
        no manifest changes) and applies `good`; otherwise it changes nothing."""
        spec = self.scenario.proposer(context["round"])
        if Path(launch.log).exists():
            raise real_proposer.SessionRefused(f"a repair turn was already started: {launch.log}")
        write_text_atomic(launch.log, "")
        real_proposer._write_new(ws.out, "check-result.json", Path(check_result).read_bytes())
        if "fail_then_repair" in spec["knobs"]:
            child, parent = ws.child_dir, ws.parent_dir
            for folder in ("rules", "playbook"):
                shutil.rmtree(child / folder, ignore_errors=True)
                if (parent / folder).is_dir():
                    shutil.copytree(parent / folder, child / folder, copy_function=shutil.copyfile)
                    for path, _, _ in os.walk(child / folder):
                        os.chmod(path, 0o755)
            shutil.copyfile(parent / "rulebook.yaml", child / "rulebook.yaml")
            (child / "notes.md").unlink(missing_ok=True)
            manifest = read_json(child / "manifest.json")
            write_json_atomic(child / "manifest.json", {**manifest, "changes": []})
            apply_patch("good", child, ws.out, context)
        return self._session(launch, spec, session_id, cost=spec["cost_usd"], exit_code=0)

    def parse_cost(self, log: Path) -> tuple[float, str] | None:
        """EA-23 step 1 on the fake's stream log: `total_cost_usd` of the last `result` event, if above 0."""
        if not log.exists():
            return None
        for line in reversed(log.read_text(encoding="utf-8").splitlines()):
            event = json.loads(line)
            if event.get("type") == "result" and (event.get("total_cost_usd") or 0) > 0:
                return float(event["total_cost_usd"]), "cli"
        return None

    def _session(self, launch: real_proposer.Launch, spec: dict, session_id: str, *, cost: float | None,
                 exit_code: int | None, timed_out: bool = False, launch_failed: bool = False) -> dict:
        started = utc_now()
        events = [] if launch_failed else [{"type": "system", "subtype": "init", "session_id": session_id}]
        if cost is not None:
            events.append({"type": "result", "session_id": session_id, "total_cost_usd": cost})
        write_text_atomic(launch.log, "".join(json.dumps(e) + "\n" for e in events))
        source = "cli" if cost else None
        if launch_failed:  # EA-32 h: charged only when its log holds a cost
            cost, source = self.parse_cost(Path(launch.log)) or (None, None)
        return {"session_id": session_id, "model": spec["model"], "started_at": started, "ended_at": utc_now(),
                "duration_sec": 0, "exit_code": exit_code, "timed_out": timed_out, "launch_failed": launch_failed,
                "isolation_level": launch.level, "cost_usd": cost, "cost_source": source}


@contextmanager
def _writable(path: Path):
    """Give `path` its owner's write bit for a write, then take it back (a session at `host_user` runs as the
    operator, so the read-only modes of EA-47 step 7 do not stop it; the diff guard does)."""
    mode = os.lstat(path).st_mode
    os.chmod(path, stat.S_IMODE(mode) | stat.S_IWUSR)
    try:
        yield
    finally:
        if path.exists():
            os.chmod(path, stat.S_IMODE(mode))


def _stage0_knobs(child: Path, out: Path, knobs: set, spec: dict, context: dict) -> None:
    """The knobs that give one stage 0 finding each (07 section 6.1)."""
    lead = child / LEAD_MD
    if "forbidden_file" in knobs:
        write_text_atomic(child / "notes.md", "a file the child may not hold (G0.4)\n")
    if "many_keys" in knobs:
        text = (child / "rulebook.yaml").read_text(encoding="utf-8")
        for key in ("task.scope", "task.reopen", "task.handoff", "task.extra", "task.more"):
            text = _set_forum_key(text, key, "on")
        write_text_atomic(child / "rulebook.yaml", text)
    if knobs & {"long_prompt", "long_rule"}:
        _append(lead, "".join(f"- line {i}\n" for i in range(401)))
    if spec.get("extra_line"):
        _append(lead, _fill(spec["extra_line"], context) + "\n")
    if spec.get("check_plan") is not None:
        write_text_atomic(out / "check_plan.json", json.dumps(spec["check_plan"], indent=2) + "\n")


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
    """Overlay and append the files and set the rulebook keys of `name` (after its base); return its manifest
    changes."""
    spec = yaml.safe_load((PATCHES / name / "patch.yaml").read_text(encoding="utf-8")) or {}
    inherited = _apply_files(spec["base"], child, context) if spec.get("base") else []
    files = PATCHES / name / "files"
    for source in sorted(p for p in files.rglob("*") if p.is_file()) if files.is_dir() else []:
        write_text_atomic(child / source.relative_to(files), _fill(source.read_text(encoding="utf-8"), context))
    appended = PATCHES / name / "append"
    for source in sorted(p for p in appended.rglob("*") if p.is_file()) if appended.is_dir() else []:
        _append(child / source.relative_to(appended), _fill(source.read_text(encoding="utf-8"), context))
    if spec.get("rulebook"):
        rulebook = child / "rulebook.yaml"
        text = rulebook.read_text(encoding="utf-8")
        for key, value in spec["rulebook"].items():
            text = _set_forum_key(text, key, value)
        write_text_atomic(rulebook, text)
    return spec.get("changes") or inherited


def _append(path: Path, text: str) -> None:
    """Append `text` to a child file (created, with its folder, when missing)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    write_text_atomic(path, old + text)


def _set_forum_key(text: str, key: str, value: str) -> str:
    """Set `forum.<key>` in a rulebook's text, keeping every other line (and comment) as it is. A string YAML 1.1
    would read as something else (`off`, `on`, `yes`, a number) is quoted, as the kernel requires (layouts.md 2.3)."""
    if isinstance(value, str) and yaml.safe_load(value) != value:
        value = json.dumps(value)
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
