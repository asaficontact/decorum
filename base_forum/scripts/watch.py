#!/usr/bin/env python3
"""Follow a running decorum job live: the forum, each agent's tool calls, and the cost, as they happen.

    python3 base_forum/scripts/watch.py base_forum/jobs/<job>          # follow every trial in the job
    python3 base_forum/scripts/watch.py base_forum/jobs/<job> --quiet  # forum only, no tool calls
    python3 base_forum/scripts/watch.py base_forum/jobs/<job> --once   # print what is there and exit

Reads the files the runtime writes while it works (<trial>/agent/decorum/forum.jsonl and sessions/*/*.jsonl);
Docker bind-mounts them to the host, so this needs nothing but python3. Ctrl-C to stop. Both trace schemas are read
(trace_schema.py): schema 1, an authority and its workers; schema 2 (from M4), a manager, its members, a plan of
tasks, rule decisions and requests. An event of a kind it does not know is printed as a generic line.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import trace_schema  # same folder: which schema a trial wrote

COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
PALETTE = ["36", "33", "35", "32", "34", "31", "96", "93"]


def paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


class Tail:
    """New complete lines of a growing file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.pos = 0
        self.buf = ""

    def lines(self) -> list[str]:
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(self.pos)
                chunk = f.read()
                self.pos = f.tell()
        except FileNotFoundError:
            return []
        self.buf += chunk
        *done, self.buf = self.buf.split("\n")
        return [line for line in done if line.strip()]


# Tool calls whose effect the forum already shows as an event: not printed again as a tool call.
SHOWN_ELSEWHERE_1 = {"post", "open_thread", "assign_workers", "finish", "close_thread"}
SHOWN_ELSEWHERE_2 = {"post", "open_thread", "close_thread", "join_thread", "submit_plan", "amend_plan", "assign_task",
                     "reopen_task", "decide", "claim_task", "close_task", "propose_task"}  # fmt: skip


class Trial:
    def __init__(self, path: Path, label: str) -> None:
        self.path = path
        self.label = label
        self.forum = Tail(path / "agent" / "decorum" / "forum.jsonl")
        self.sessions: dict[Path, Tail] = {}
        self.cost: dict[str, float] = {}
        self.colors: dict[str, str] = {}
        self.done = False
        self.schema: int | None = None  # from the first forum event (trace_schema.detect)

    def who(self, agent: str) -> str:
        if agent not in self.colors:
            self.colors[agent] = PALETTE[len(self.colors) % len(PALETTE)]
        return paint(agent, self.colors[agent])

    def poll(self, quiet: bool) -> list[str]:
        out: list[str] = []
        for line in self.forum.lines():
            e = json.loads(line)
            if self.schema is None:
                self.schema = trace_schema.detect([e])
            out.append(self.forum_line2(e) if self.schema == trace_schema.SCHEMA_2 else self.forum_line(e))
        sess_dir = self.path / "agent" / "decorum" / "sessions"
        if not quiet and sess_dir.exists():
            for f in sorted(sess_dir.glob("*/*.jsonl")):
                self.sessions.setdefault(f, Tail(f))
        for f, tail in self.sessions.items():
            agent = f.parent.name
            for line in tail.lines():
                out.extend(self.session_lines(agent, json.loads(line)))
        summary = self.path / "agent" / "decorum" / "summary.json"
        if not self.done and summary.exists():
            try:
                s = json.loads(summary.read_text())
            except json.JSONDecodeError:
                return out
            self.done = True
            if s.get("schema_version") == 2:
                out.append(paint(self.ended2(s), "1"))
                return out
            out.append(paint(f"■ trial ended: {s.get('end_reason')}, ${s.get('cost_usd', 0):.2f}, {s.get('duration_sec', 0) / 60:.1f} min, "
                             f"{(s.get('forum') or {}).get('posts', 0)} posts, auto-commit {s.get('auto_committed')}", "1"))  # fmt: skip
        return out

    def ended2(self, s: dict) -> str:
        """The last line of a schema 2 trial: why it ended, what it cost, its plan, and whether it counts."""
        tasks = ((s.get("plan") or {}).get("tasks")) or []
        closed = sum(1 for t in tasks if isinstance(t, dict) and t.get("state") == "closed")
        valid = "valid" if s.get("valid") else f"INVALID ({s.get('validity')}{', ' + s['infra_reason'] if s.get('infra_reason') else ''})"
        modes = s.get("rule_modes") or {}
        return (f"■ trial ended: {s.get('end_reason')}, ${s.get('cost_usd') or 0:.2f}, {(s.get('duration_sec') or 0) / 60:.1f} min, "
                f"{closed} of {len(tasks)} tasks closed, {len(s.get('members') or [])} members, "
                f"{s.get('rule_errors', 0)} rule errors, rule mode {s.get('rule_mode')}"
                f"{' (' + ', '.join(sorted(modes)) + ' described only)' if modes else ''}, {valid}")  # fmt: skip

    def forum_line2(self, e: dict) -> str:
        """One line for a schema 2 event (trace.schema.json, P1 02 6.2): who acted, and the kind's key fields."""
        k = e.get("kind")
        actor = trace_schema.actor_of(e) or "kernel"
        a = self.who(actor)
        tid = trace_schema.thread_id(e)
        where = f" in {tid}" + (f" [{e['thread_type']}]" if e.get("thread_type") else "") if tid else ""
        try:
            if k == "trial_started":
                v, rb, kn = e.get("version") or {}, e.get("rulebook") or {}, e.get("kernel") or {}
                return paint(f"▶ {a}: trial started, version {v.get('name')}, rulebook {rb.get('name')}, kernel {kn.get('version')}", "1")
            if k == "plan_submitted":
                p = e.get("plan") or {}
                tasks = ", ".join(f"{t.get('id')} {short(t.get('title', ''), 40)} → {t.get('owner') or 'unowned'}" for t in p.get("tasks") or [])
                team = ", ".join(f"{m.get('name')} ({m.get('role_card') or 'no role card'})" for m in p.get("team") or [])
                return paint(f"▶ {a} submitted plan r{p.get('revision')}: {tasks}", "1") + (f"; team {team}" if team else "")
            if k == "plan_amended":
                ch = e.get("change") or {}
                rest = ", ".join(f"{x}: {short(v, 80)}" for x, v in ch.items() if x not in ("kind", "task"))
                return f"  ✎ {a} amended the plan to r{e.get('revision')}: {ch.get('kind')} {ch.get('task') or ''}" + (f" ({rest})" if rest else "")
            if k == "thread_opened":
                t = e.get("thread") or {}
                return paint(f"▶ {t.get('id')} [{t.get('type')}] opened by ", "1") + a + paint(f": {t.get('title')}", "1") + f" — {short(t.get('goal') or '', 120)}"
            if k == "thread_closed":
                t = e.get("thread") or {}
                return paint(f"■ {t.get('id')} [{t.get('type')}] closed by ", "1") + a + paint(f": {short(t.get('closing_summary') or '', 160)}", "1")
            if k == "thread_joined":
                return f"  + {a}: {self.who(e.get('member') or '?')} joins {e.get('thread')}" + (f" [{e['thread_type']}]" if e.get("thread_type") else "") + f" ({e.get('cause')})"
            if k == "post":
                p = e.get("post") or {}
                kind = f" ({p.get('kind')})" if p.get("kind") and p.get("kind") != "note" else ""
                return f"  {p.get('thread')}{' [' + e['thread_type'] + ']' if e.get('thread_type') else ''} {a}{kind}: {short(p.get('text', ''), 300)}"
            if k == "task_assigned":
                how = "claimed" if e.get("claim") else "assigned"
                prev = f" (was {e['previous_owner']})" if e.get("previous_owner") else ""
                return f"  → {a} {how} {e.get('task')} to {self.who(e.get('assignee') or '?')}{prev}{where}"
            if k == "member_spawned":
                return f"  + {a} spawned {self.who(e.get('member') or '?')} ({e.get('role_card') or 'no role card'}) for {e.get('task') or 'no task'}{where}"
            if k == "task_started":
                return f"  ▷ {a}: {self.who(e.get('member') or '?')} started {e.get('task')}{where}"
            if k == "task_closed":
                ev = f" · evidence: {short(e['evidence'], 160)}" if e.get("evidence") else ""
                return f"  ✓ {a} closed {e.get('task')} (by {e.get('by')}): {short(e.get('summary') or '', 200)}{ev}"
            if k == "task_stalled":
                return paint(f"  ✗ {e.get('task')} stalled ({actor}; member {e.get('member')}): {short(e.get('last_text') or '', 160)}", "33")
            if k in ("task_reopened", "task_cancelled"):
                verb = "reopened" if k == "task_reopened" else "cancelled"
                return f"  {'↺' if verb == 'reopened' else '✗'} {a} {verb} {e.get('task')} (by {e.get('by')}): {short(e.get('reason') or '', 160)}"
            if k == "decision":
                also = [*(e.get("also_refused") or []), *(e.get("also_deferred") or [])]
                rule = f"{e.get('rule')} = {json.dumps(e.get('value'))}" + (f"; also {', '.join(also)}" if also else "")
                target = f" on {e['task']}" if e.get("task") else ""
                if e.get("effect") == "defer":
                    return paint(f"  ? deferred {actor} {e.get('tool')}{target} ({rule}), request {e.get('request')}: {short(e.get('reason') or '', 160)}", "33")
                return paint(f"  ! refused {actor} {e.get('tool')}{target} ({rule}): {short(e.get('reason') or '', 160)}", "31")
            if k == "notification":
                flags = "dropped" if e.get("dropped") else "queued" if e.get("queued") else "sent"
                to = ", ".join(e.get("recipients") or []) or "nobody"
                return paint(f"  » {e.get('rule')} = {json.dumps(e.get('value'))} told {to} ({flags}; about {actor}): {short(e.get('text') or '', 160)}", "36")
            if k == "routing":
                return paint(f"  » {e.get('rule')} = {json.dumps(e.get('value'))} routed #{e.get('message_seq')} from {actor}: "
                             f"deliver {', '.join(e.get('deliver') or []) or 'none'}; queue {', '.join(e.get('queue') or []) or 'none'}", "2")  # fmt: skip
            if k == "quiescent":
                return paint(f"  … {actor}: quiescent, waiting {', '.join(e.get('waiting') or []) or 'nobody'}", "2")
            if k == "request_opened":
                return paint(f"  ? {e.get('request')} opened by {a} ({e.get('requester')} asks {e.get('approver')}; rule {e.get('rule')} on {e.get('hook')}): "
                             f"{short(e.get('question') or '', 160)}", "33")  # fmt: skip
            if k == "request_closed":
                return paint(f"  ? {e.get('request')} {e.get('state')} by {actor}" + (f": {short(e['note'], 160)}" if e.get("note") else ""), "33")
            if k == "rule_error":
                return paint(f"  !! rule error in {e.get('rule')} on {e.get('hook')} ({e.get('code')}; {actor}): {short(e.get('message') or '', 160)}", "1;31")
            if k == "limit_stop":
                return paint(f"■ {actor}: limit {e.get('limit')} stopped the trial: {short(e.get('reason') or '', 160)}", "1;31")
            if k == "note":
                return f"  · {self.who(e.get('agent') or actor)}: {short(e.get('text', ''), 160)}"
        except (AttributeError, TypeError, ValueError):
            pass  # a known kind with an unexpected shape: the generic line below
        rest = {x: v for x, v in e.items() if x not in ("seq", "at", "kind", "actor")}
        return f"  · {a}: {k} {short(json.dumps(rest, ensure_ascii=False), 160)}"

    def forum_line(self, e: dict) -> str:
        k = e.get("kind")
        if k == "thread_opened":
            t = e["thread"]
            return (
                paint(f"▶ {t['id']} opened by {t['owner']}: {t['title']}", "1")
                + f" — {short(t.get('goal', ''), 120)}"
            )
        if k == "assigned":
            a = e["assignment"]
            return f"  + {self.who(a['worker'])} joins {a['thread']} as {short(a['persona'], 70)}\n      instructions: {short(a['instructions'], 160)}"
        if k == "post":
            p = e["post"]
            return f"  {p['thread']} {self.who(p['author'])}: {short(p['text'], 300)}"
        if k == "finished":
            a = e["assignment"]
            mark = "✓" if a["status"] == "finished" else "✗"
            return f"  {mark} {self.who(a['worker'])} {a['status']}: {short(a.get('summary', ''), 200)}"
        if k == "thread_closed":
            t = e["thread"]
            return paint(
                f"■ {t['id']} closed: {short(t.get('closingSummary', ''), 160)}", "1"
            )
        if k == "refusal":
            return paint(
                f"  ! refused {e['agent']} {e['tool']} ({e['rule']}): {short(e['reason'], 160)}",
                "31",
            )
        return f"  · {e.get('agent', '')}: {short(e.get('text', ''), 160)}"

    def session_lines(self, agent: str, entry: dict) -> list[str]:
        msg = entry.get("message") or {}
        if entry.get("type") != "message" or msg.get("role") != "assistant":
            return []
        cost = ((msg.get("usage") or {}).get("cost") or {}).get("total") or 0.0
        self.cost[agent] = self.cost.get(agent, 0.0) + cost
        lines = []
        schema2 = self.schema == trace_schema.SCHEMA_2
        shown = SHOWN_ELSEWHERE_2 if schema2 else SHOWN_ELSEWHERE_1
        for c in msg.get("content") or []:
            if c.get("type") != "toolCall" or c.get("name") in shown:
                continue
            args = c.get("arguments") or {}
            detail = (
                args.get("command")
                or args.get("path")
                or args.get("thread")
                or (args.get("task") or args.get("request") if schema2 else None)
                or json.dumps(args)[:120]
            )
            lines.append(paint(f"    {agent} › {c['name']} {short(detail, 140)}", "2"))
        if msg.get("stopReason") == "error":
            lines.append(
                paint(
                    f"    {agent} › model error: {short(msg.get('errorMessage', ''), 160)}",
                    "31",
                )
            )
        return lines

    def total(self) -> float:
        return sum(self.cost.values())


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "job",
        type=Path,
        help="a job directory (base_forum/jobs/<job>) or one trial inside it",
    )
    ap.add_argument(
        "--quiet", action="store_true", help="forum events only, no tool calls"
    )
    ap.add_argument(
        "--once", action="store_true", help="print what is there now and exit"
    )
    ap.add_argument("--interval", type=float, default=1.0)
    a = ap.parse_args()
    trials: dict[Path, Trial] = {}
    last_cost = -1.0
    try:
        while True:
            dirs = (
                [a.job]
                if (a.job / "agent").exists()
                else sorted(p for p in a.job.iterdir() if (p / "agent").is_dir())
                if a.job.exists()
                else []
            )
            for d in dirs:
                if d not in trials:
                    trials[d] = Trial(d, d.name.split("__")[0])
                    print(paint(f"══ {trials[d].label} ({d.name})", "1;4"))
            for t in trials.values():
                lines = t.poll(a.quiet)
                if lines and len(trials) > 1:
                    print(paint(f"── {t.label}", "1"))
                for line in lines:
                    print(line)
            total = sum(t.total() for t in trials.values())
            if not a.quiet and total - last_cost >= 0.25:
                print(
                    paint(
                        f"    $ {total:.2f} spent so far across {len(trials)} trial(s)",
                        "2",
                    )
                )
                last_cost = total
            sys.stdout.flush()
            if a.once or (
                trials
                and all(t.done for t in trials.values())
                and (a.job / "result.json").exists()
            ):
                return 0
            time.sleep(a.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
