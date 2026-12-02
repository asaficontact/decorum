"""Behaviour signatures of lead-mode trials (docs/PRDs/evolver-prompt/PLAN.md section 4.3).

The prompt Evolver's counterpart of the rule-decision signature: a check plan's `expected` names a behaviour of the
lead or its subagents, and the gates count it in a trial. Two metrics:

    {"metric": "spawns",   "role": "tester", "fork": false,                 "min_count": 1}
    {"metric": "commands", "pattern": "\\bpytest\\b", "scope": "subagents", "min_count": 1}

`spawns` counts accepted `spawn_subagent` calls, from `summary.json` `lead.subagents` (one record per accepted spawn;
calls refused by a cap are not there): optional `role` (a role card name, or "general" for none) and `fork` (true:
forks only; false: fresh subagents only). `commands` counts `bash` tool calls whose command matches `pattern` (a
Python regular expression, `re.search`), in the session files of `scope`: `lead` (sessions/lead/), `subagents`
(sessions/sub-N/) or `all`.

A trial folder here is the folder holding `summary.json` and `sessions/` (a trial's `agent/decorum/`, or an
Evolver attempt folder, which copies both). Pure reading: no clock, no network, no writes.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Mapping

METRICS = ("spawns", "commands")
SCOPES = ("lead", "subagents", "all")
LEAD = "lead"
SUBAGENT_RE = re.compile(r"^sub-[0-9]+$")
MAX_PATTERN = 200  # a short pattern keeps a proposer's regular expression cheap to run on the host


class SignatureError(ValueError):
    """An `expected` mapping that is not a valid behaviour signature."""


def problems(expected: object) -> list[str]:
    """Every reason `expected` is not a valid behaviour signature (empty when it is). Used by check-plan CP-1/CP-5."""
    if not isinstance(expected, Mapping):
        return ["expected must be an object"]
    out: list[str] = []
    metric = expected.get("metric")
    if metric not in METRICS:
        out.append(f"expected.metric must be one of {', '.join(METRICS)}")
    bounds = [k for k in ("min_count", "max_count") if k in expected]
    if len(bounds) != 1:
        out.append("expected needs exactly one of min_count (appearance) or max_count (removal)")
    elif bounds[0] == "min_count":
        v = expected["min_count"]
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            out.append("expected.min_count must be an integer >= 1")
    else:
        if expected["max_count"] != 0 or isinstance(expected["max_count"], bool):
            out.append("expected.max_count must be 0 (the removal form)")
    allowed = {"metric", "min_count", "max_count"}
    if metric == "spawns":
        allowed |= {"role", "fork"}
        if "role" in expected and (not isinstance(expected["role"], str) or not expected["role"].strip()):
            out.append("expected.role must be a non-empty string (a role card name, or general)")
        if "fork" in expected and not isinstance(expected["fork"], bool):
            out.append("expected.fork must be true or false")
    elif metric == "commands":
        allowed |= {"pattern", "scope"}
        pattern = expected.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            out.append("expected.pattern must be a non-empty regular expression")
        elif len(pattern) > MAX_PATTERN:
            out.append(f"expected.pattern is longer than {MAX_PATTERN} characters")
        else:
            try:
                re.compile(pattern)
            except re.error as e:
                out.append(f"expected.pattern does not compile: {e}")
        if expected.get("scope", "all") not in SCOPES:
            out.append(f"expected.scope must be one of {', '.join(SCOPES)}")
    extra = sorted(set(expected) - allowed)
    if extra:
        out.append(f"expected has unknown members: {', '.join(extra)}")
    return out


def form(expected: Mapping) -> str:
    """`appearance` (min_count) or `removal` (max_count 0)."""
    return "removal" if "max_count" in expected else "appearance"


def _summary(trial: Path) -> Mapping:
    try:
        data = json.loads((trial / "summary.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, Mapping) else {}


def subagents(trial: Path) -> list[Mapping]:
    """The accepted spawns of a lead trial, in spawn order (`summary.json` `lead.subagents`); [] when absent."""
    lead = _summary(trial).get("lead")
    subs = lead.get("subagents") if isinstance(lead, Mapping) else None
    return [s for s in subs if isinstance(s, Mapping)] if isinstance(subs, list) else []


def _session_agents(trial: Path) -> list[str]:
    d = trial / "sessions"
    return sorted(p.name for p in d.iterdir() if p.is_dir()) if d.is_dir() else []


def _in_scope(agent: str, scope: str) -> bool:
    if scope == "lead":
        return agent == LEAD
    if scope == "subagents":
        return bool(SUBAGENT_RE.match(agent))
    return agent == LEAD or bool(SUBAGENT_RE.match(agent))


def _entries(trial: Path, agent: str) -> list[Mapping]:
    out: list[Mapping] = []
    for f in sorted((trial / "sessions" / agent).glob("*.jsonl")):
        for line in f.read_text(errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, Mapping):
                out.append(entry)
    return out


def _own_entries(trial: Path, agent: str) -> list[Mapping]:
    """An agent's session entries without a fork's copied context: a fork (`summary.json` `lead.subagents[].fork_of`)
    starts with its source's entries under the same ids; those leading entries are the source's and are skipped (the
    same rule as digest.py's fork handling), so a behaviour is counted once, for the agent that did it."""
    entries = _entries(trial, agent)
    source = next((s.get("fork_of") for s in subagents(trial) if s.get("name") == agent), None)
    if not isinstance(source, str):
        return entries
    copied = {e.get("id") for e in _entries(trial, source) if e.get("type") != "session" and e.get("id")}
    i = 0
    while i < len(entries) and (entries[i].get("type") == "session" or entries[i].get("id") in copied):
        i += 1
    return entries[i:]


def tool_calls(trial: Path, agent: str) -> list[tuple[str, Mapping]]:
    """(tool name, arguments) of every tool call in an agent's own session entries (a fork's copied context
    excluded), in order."""
    out: list[tuple[str, Mapping]] = []
    for entry in _own_entries(trial, agent):
        msg = entry.get("message") if entry.get("type") == "message" else None
        if not isinstance(msg, Mapping) or msg.get("role") != "assistant":
            continue
        for part in msg.get("content") or []:
            if isinstance(part, Mapping) and part.get("type") == "toolCall":
                args = part.get("arguments")
                out.append((str(part.get("name")), args if isinstance(args, Mapping) else {}))
    return out


def commands(trial: Path, scope: str = "all") -> list[tuple[str, str]]:
    """(agent, command) of every bash tool call in scope, in agent then call order."""
    return [(agent, str(args.get("command", "")))
            for agent in _session_agents(trial) if _in_scope(agent, scope)
            for name, args in tool_calls(trial, agent) if name == "bash"]


def count(trial: Path | None, expected: Mapping) -> int:
    """The signature's count in one trial (0 for a missing or untraced trial)."""
    if trial is None or not Path(trial).is_dir():
        return 0
    trial = Path(trial)
    if expected.get("metric") == "spawns":
        role, fork = expected.get("role"), expected.get("fork")
        n = 0
        for s in subagents(trial):
            if role is not None and (s.get("role") or "general") != role:
                continue
            if fork is not None and (s.get("fork_of") is not None) != fork:
                continue
            n += 1
        return n
    if expected.get("metric") == "commands":
        rx = re.compile(str(expected.get("pattern", "")))
        return sum(1 for _, cmd in commands(trial, str(expected.get("scope", "all"))) if rx.search(cmd))
    raise SignatureError(f"unknown metric {expected.get('metric')!r}")


def holds(trial: Path | None, expected: Mapping) -> bool:
    """The signature is present: appearance count >= min_count; removal count == 0."""
    n = count(trial, expected)
    return n == 0 if form(expected) == "removal" else n >= int(expected["min_count"])


TEST_COMMAND = re.compile(r"\b(pytest|py\.test|go test|npm (run )?test|yarn test|pnpm test|cargo test|mvn test|"
                          r"gradle test|tox|rspec|jest|mocha|vitest|phpunit|make test|ctest)\b")


def profile(trial: Path) -> dict:
    """A trial's behaviour at a glance, for evidence and tables: spawns by role, forks, follow-ups, and bash and
    test commands by agent."""
    subs = subagents(trial)
    lead = _summary(trial).get("lead")
    by_agent: dict[str, dict[str, int]] = {}
    for agent in _session_agents(trial):
        if not _in_scope(agent, "all"):
            continue
        cmds = [str(a.get("command", "")) for n, a in tool_calls(trial, agent) if n == "bash"]
        by_agent[agent] = {"bash": len(cmds), "tests": sum(1 for c in cmds if TEST_COMMAND.search(c))}
    return {
        "spawns": len(subs),
        "by_role": dict(Counter((s.get("role") or "general") for s in subs)),
        "forks": sum(1 for s in subs if s.get("fork_of") is not None),
        "messages": int(lead.get("messages", 0)) if isinstance(lead, Mapping) else 0,
        "commands": by_agent,
    }
