"""Behaviour signatures of Silo-Bench team runs (docs/PRDs/evolver-silo/PLAN.md section 5).

The Silo-Bench arm's counterpart of the rule-decision signature: a check plan's `expected` names something a change
makes the team do, or stop doing, and the gates count it in a trial. Four metrics, all read from the counts a trial's
`summary.json` keeps under `team` (written by Silo-Bench's `src/decorum_bridge.py`):

    {"metric": "rule_blocks",   "rule": "hear_before_finalize", "min_count": 1}
    {"metric": "wiring_blocks", "from": 0, "to": 3,             "min_count": 1}
    {"metric": "messages",      "from": 4, "to": 0,             "max_count": 0}
    {"metric": "actions",       "action": "read",               "min_count": 10}

- `rule_blocks`: actions a rule blocked (`team.blocks.by_rule`); with `rule`, that rule's only.
- `wiring_blocks`: messages the wiring blocked (`team.blocks.by_pair`, keys `<sender>-><recipient>`); `from` and
  `to` (agent numbers) narrow it to one sender, one recipient or one directed pair.
- `messages`: messages that were delivered (`team.messages.by_pair`), narrowed the same way.
- `actions`: actions of one kind the agents took, blocked ones included (`team.actions`): `post`, `read`, `wait`
  or `finalize`.

Exactly one bound: `min_count` (an integer >= 1: the behaviour appears) or `max_count` 0 (it is gone).

A trial folder here is the folder holding `summary.json` (a trial's `agent/decorum/`, or an Evolver attempt folder,
which copies it). Pure reading: no clock, no network, no writes. Standard library only: a copy of this file is put
into every proposer workspace.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

METRICS = ("rule_blocks", "wiring_blocks", "messages", "actions")
ACTIONS = ("post", "read", "wait", "finalize")
PAIR_METRICS = ("wiring_blocks", "messages")
MAX_AGENT = 99
MAX_RULE_NAME = 80


class SignatureError(ValueError):
    """An `expected` mapping that is not a valid behaviour signature."""


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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
        if not _is_int(expected["min_count"]) or expected["min_count"] < 1:
            out.append("expected.min_count must be an integer >= 1")
    elif expected["max_count"] != 0 or isinstance(expected["max_count"], bool):
        out.append("expected.max_count must be 0 (the removal form)")
    allowed = {"metric", "min_count", "max_count"}
    if metric == "rule_blocks":
        allowed |= {"rule"}
        rule = expected.get("rule")
        if "rule" in expected and (not isinstance(rule, str) or not rule.isidentifier() or len(rule) > MAX_RULE_NAME):
            out.append("expected.rule must be a rule's name (the name of its function in rulebook.py)")
    elif metric in PAIR_METRICS:
        allowed |= {"from", "to"}
        for key in ("from", "to"):
            if key in expected and (not _is_int(expected[key]) or not 0 <= expected[key] <= MAX_AGENT):
                out.append(f"expected.{key} must be an agent number (0, 1, 2, ...)")
        if _is_int(expected.get("from")) and expected.get("from") == expected.get("to"):
            out.append("expected.from and expected.to name the same agent")
    elif metric == "actions":
        allowed |= {"action"}
        if expected.get("action") not in ACTIONS:
            out.append(f"expected.action must be one of {', '.join(ACTIONS)}")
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


def team(trial: Path) -> Mapping:
    """The `team` record of a trial's summary ({} when absent)."""
    found = _summary(Path(trial)).get("team")
    return found if isinstance(found, Mapping) else {}


def _counts(record: object) -> dict[str, int]:
    return {str(k): int(v) for k, v in record.items() if _is_int(v)} if isinstance(record, Mapping) else {}


def _pair_sum(by_pair: Mapping[str, int], sender: object, recipient: object) -> int:
    total = 0
    for key, n in by_pair.items():
        a, _, b = key.partition("->")
        if sender is not None and a != str(sender):
            continue
        if recipient is not None and b != str(recipient):
            continue
        total += n
    return total


def count(trial: Path | None, expected: Mapping) -> int:
    """The signature's count in one trial (0 for a missing or untraced trial)."""
    if trial is None or not Path(trial).is_dir():
        return 0
    record = team(Path(trial))
    blocks = record.get("blocks") if isinstance(record.get("blocks"), Mapping) else {}
    metric = expected.get("metric")
    if metric == "rule_blocks":
        by_rule = _counts(blocks.get("by_rule"))
        return by_rule.get(str(expected["rule"]), 0) if "rule" in expected else sum(by_rule.values())
    if metric == "wiring_blocks":
        return _pair_sum(_counts(blocks.get("by_pair")), expected.get("from"), expected.get("to"))
    if metric == "messages":
        messages = record.get("messages") if isinstance(record.get("messages"), Mapping) else {}
        return _pair_sum(_counts(messages.get("by_pair")), expected.get("from"), expected.get("to"))
    if metric == "actions":
        return _counts(record.get("actions")).get(str(expected.get("action")), 0)
    raise SignatureError(f"unknown metric {metric!r}")


def holds(trial: Path | None, expected: Mapping) -> bool:
    """The signature is present: appearance count >= min_count; removal count == 0."""
    n = count(trial, expected)
    return n == 0 if form(expected) == "removal" else n >= int(expected["min_count"])


def describe(expected: Mapping) -> str:
    """One readable phrase for a signature, e.g. `rule_blocks (rule hear_before_finalize) >= 1`."""
    parts = [f"{key} {expected[key]}" for key in ("rule", "action", "from", "to") if key in expected]
    bound = "= 0" if form(expected) == "removal" else f">= {expected.get('min_count')}"
    return f"{expected.get('metric')}" + (f" ({', '.join(parts)})" if parts else "") + f" {bound}"


def profile(trial: Path) -> dict:
    """A trial's behaviour at a glance, for evidence and tables: rounds, messages, blocks, actions and how it ended.
    Every value is a number or a small mapping of numbers, so profiles can be summed."""
    record = team(Path(trial))
    blocks = record.get("blocks") if isinstance(record.get("blocks"), Mapping) else {}
    messages = record.get("messages") if isinstance(record.get("messages"), Mapping) else {}
    by_rule, by_pair = _counts(blocks.get("by_rule")), _counts(blocks.get("by_pair"))

    def number(key: str) -> int:
        return int(record[key]) if _is_int(record.get(key)) else 0

    labels = record.get("failure_labels") if isinstance(record.get("failure_labels"), list) else []
    return {
        "rounds": number("rounds"),
        "messages": int(messages["sent"]) if _is_int(messages.get("sent")) else sum(_counts(messages.get("by_pair")).values()),
        "rule_blocks": sum(by_rule.values()),
        "by_rule": by_rule,
        "wiring_blocks": sum(by_pair.values()),
        "actions": {name: _counts(record.get("actions")).get(name, 0) for name in ACTIONS},
        "replies": number("replies"),
        "unparsed_replies": number("unparsed_replies"),
        "agents_finalized": number("agents_finalized"),
        "timed_out": int(record.get("timed_out") is True),
        "failure_labels": {str(label): 1 for label in labels},
    }


def set_count(summary: dict, signature: Mapping, n: int) -> None:
    """Make `count` of `signature` equal `n` in a summary held in memory (the faux and fake backends' activation
    override): the counts the signature reads are replaced, nothing else is touched."""
    record = summary.setdefault("team", {})
    metric = signature.get("metric")
    if metric == "actions":
        record.setdefault("actions", {})[str(signature["action"])] = n
        return
    if metric == "rule_blocks":
        blocks = record.setdefault("blocks", {})
        by_rule = dict(_counts(blocks.get("by_rule")))
        if "rule" in signature:
            by_rule[str(signature["rule"])] = n
        else:
            by_rule = {"a_rule": n} if n else {}
        blocks["by_rule"] = {k: v for k, v in by_rule.items() if v}
    elif metric in PAIR_METRICS:
        holder = record.setdefault("blocks" if metric == "wiring_blocks" else "messages", {})
        sender, recipient = signature.get("from"), signature.get("to")
        by_pair = {k: v for k, v in _counts(holder.get("by_pair")).items()
                   if _pair_sum({k: v}, sender, recipient) == 0}  # drop what the signature counts
        if n:
            a = sender if sender is not None else (1 if recipient == 0 else 0)
            b = recipient if recipient is not None else (1 if a == 0 else 0)
            by_pair[f"{a}->{b}"] = n
        holder["by_pair"] = dict(sorted(by_pair.items()))
        if metric == "messages":
            holder["sent"] = sum(by_pair.values())
    else:
        raise SignatureError(f"unknown metric {metric!r}")
    if metric != "messages":
        blocks = record.setdefault("blocks", {})
        blocks["total"] = sum(_counts(blocks.get("by_rule")).values()) + sum(_counts(blocks.get("by_pair")).values())
