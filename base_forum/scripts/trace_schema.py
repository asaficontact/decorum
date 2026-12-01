"""Which trace schema a trial wrote, and one normalised view of it for every reader (phase 1 W5.1).

Two trace schemas exist (decorum/kernel/test/trace.schema.json, P1 02-architecture.md section 6):

  * schema 1, before M4: the forum of an authority and its workers (`assigned`, `finished`, `refusal` events) and the
    single, vote and peer-review modes. Its summary.json has no `schema_version`.
  * schema 2, from M4: a manager, its members, a plan of tasks, typed threads, rule decisions and requests. The first
    line of forum.jsonl is `trial_started` with `schema: 2` (TR-1) and summary.json has `schema_version: 2` (TR-5).

The viewer backend (base_forum/viewer/forum_view.py), watch.py and summarize.py read a trial through this module:

    detect(events, summary)        -> 1 or 2 (None when neither file says, e.g. a trial that has not started)
    view(events, summary)          -> Trace: the normalised view below
    load(trial_folder)             -> Trace of <trial>/agent/decorum/ (missing files read as empty)
    fold(events, summary)          -> the schema 2 state (plan, threads, members, decisions, requests, rule errors,
                                      validity); a schema 1 trace folds to empty lists
    actor_of(event)                -> the agent an event is about, in either schema

Trace (the normalised view):
    schema         1 or 2
    mode           forum, single, vote, peer-review (None when unknown)
    lead           the agent that leads: "manager" (2), "authority" or "aggregator" (1)
    words          {"lead": "manager" | "authority" | "aggregator", "member": "member" | "worker"}
    model_keys     the summary's `models` keys: {"lead": "manager" | "authority", "member": "member" | "worker"}
    models         {"lead", "member", "lead_thinking", "member_thinking"}: the summary's models under the neutral keys
    agents         [{"name", "role", "lead", "role_card", "tasks", "state", "usage"}]: the lead first, then members or
                   workers; `role` is the schema's own word (manager, member, authority, aggregator, worker)
    events         every event, in file order
    by_kind        {kind: [events]}
    kinds_known    the kinds of the schema; an event of another kind is still kept and shown generically

Standard library only, so every script that imports it runs with any python3.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA_1 = 1
SCHEMA_2 = 2

# The event kinds of each schema. Schema 2: the `kind` values of trace.schema.json `$defs/event` (P1 02 6.2).
KINDS_1 = ("thread_opened", "assigned", "post", "finished", "thread_closed", "refusal", "note")
KINDS_2 = (
    "trial_started", "plan_submitted", "plan_amended", "thread_opened", "thread_closed", "thread_joined", "post",
    "task_assigned", "member_spawned", "task_started", "task_closed", "task_stalled", "task_reopened",
    "task_cancelled", "decision", "notification", "routing", "quiescent", "request_opened", "request_closed",
    "rule_error", "limit_stop", "note",
)  # fmt: skip

# The forum tools an agent calls (not its coding tools). Schema 2: P1 04-tools-prompts-and-content.md section 1.
FORUM_TOOLS_1 = frozenset(
    {"open_thread", "assign_workers", "post", "finish", "close_thread", "read_thread", "list_threads", "wait", "merge_worker"}
)
FORUM_TOOLS_2 = frozenset(
    {"post", "read_thread", "list_threads", "list_tasks", "open_thread", "join_thread", "wait", "submit_plan",
     "amend_plan", "assign_task", "reopen_task", "close_thread", "decide", "merge_member", "claim_task", "close_task",
     "propose_task"}
)  # fmt: skip

MODEL_KEYS = {SCHEMA_1: {"lead": "authority", "member": "worker"}, SCHEMA_2: {"lead": "manager", "member": "member"}}
LEADS_1 = ("authority", "aggregator")


def read_json(path: Path) -> dict | None:
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def read_events(path: Path) -> list[dict]:
    """Every JSON object line of a forum.jsonl; a missing file, a torn last line or a bad line is skipped."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in text.split("\n"):
        if line.strip():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
    return out


def detect(events: list[dict] | None = None, summary: dict | None = None) -> int | None:
    """2 when forum.jsonl starts with `trial_started` of schema 2 or, with no events yet, when summary.json says
    `schema_version: 2`; 1 for any other trace; None when there is nothing to read yet."""
    if events:
        first = events[0]
        return SCHEMA_2 if first.get("kind") == "trial_started" and first.get("schema") == 2 else SCHEMA_1
    if summary:
        return SCHEMA_2 if summary.get("schema_version") == 2 else SCHEMA_1
    return None


def _name(v: object) -> str | None:
    return v if isinstance(v, str) and v else None


def actor_of(e: dict) -> str | None:
    """The agent an event is about: schema 2 `actor.name` (`kernel` for kernel actions), else the post's author, the
    assignment's worker or the event's `agent`."""
    a = e.get("actor")
    if isinstance(a, dict) and _name(a.get("name")):
        return a["name"]
    post = e.get("post")
    if isinstance(post, dict) and _name(post.get("author")):
        return post["author"]
    asg = e.get("assignment")
    if isinstance(asg, dict) and _name(asg.get("worker")):
        return asg["worker"]
    return _name(e.get("agent"))


def thread_id(e: dict) -> str | None:
    """The thread an event belongs to: an id string in most schema 2 events, the thread object in thread_opened and
    thread_closed, the post's thread, or a schema 1 assignment's thread."""
    t = e.get("thread")
    if isinstance(t, dict):
        return _name(t.get("id"))
    if _name(t):
        return t
    post = e.get("post")
    if isinstance(post, dict) and _name(post.get("thread")):
        return post["thread"]
    asg = e.get("assignment")
    if isinstance(asg, dict):
        return _name(asg.get("thread"))
    return None


@dataclass
class Trace:
    schema: int
    mode: str | None
    lead: str
    words: dict
    model_keys: dict
    models: dict
    agents: list[dict]
    events: list[dict]
    by_kind: dict[str, list[dict]] = field(default_factory=dict)
    summary: dict = field(default_factory=dict)

    @property
    def kinds_known(self) -> tuple[str, ...]:
        return KINDS_2 if self.schema == SCHEMA_2 else KINDS_1

    def unknown_events(self) -> list[dict]:
        return [e for e in self.events if e.get("kind") not in self.kinds_known]


def _by_kind(events: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for e in events:
        out.setdefault(str(e.get("kind")), []).append(e)
    return out


def _models(summary: dict, schema: int) -> dict:
    m = summary.get("models") if isinstance(summary.get("models"), dict) else {}
    keys = MODEL_KEYS[schema]
    return {
        "lead": m.get(keys["lead"]),
        "member": m.get(keys["member"]),
        "lead_thinking": m.get(f"{keys['lead']}_thinking"),
        "member_thinking": m.get(f"{keys['member']}_thinking"),
    }


def view(events: list[dict] | None, summary: dict | None) -> Trace:
    """The normalised view of one trial's forum.jsonl events and summary.json (either may be missing or empty)."""
    events = list(events or [])
    summary = summary if isinstance(summary, dict) else {}
    schema = detect(events, summary) or SCHEMA_1
    if schema == SCHEMA_2:
        f = fold(events, summary)
        agents = [{"name": "manager", "role": "manager", "lead": True, "role_card": None, "tasks": [],
                   "state": None, "usage": (summary.get("manager") or {}).get("usage")}]  # fmt: skip
        agents += [{**m, "role": "member", "lead": False} for m in f["members"]]
        return Trace(SCHEMA_2, summary.get("mode") or "forum", "manager", {"lead": "manager", "member": "member"},
                     MODEL_KEYS[SCHEMA_2], _models(summary, SCHEMA_2), agents, events, _by_kind(events), summary)  # fmt: skip
    mode = summary.get("mode")
    lead = "aggregator" if mode in ("vote", "peer-review") else "authority"
    agents = []
    for a in summary.get("agents") or []:
        if isinstance(a, dict) and _name(a.get("name")):
            role = a.get("role") or ("authority" if a["name"] == "authority" else "worker")
            asg = a.get("assignment") or {}
            agents.append({"name": a["name"], "role": role, "lead": role in LEADS_1, "role_card": asg.get("persona"),
                           "tasks": [], "state": asg.get("status"), "usage": a.get("usage")})  # fmt: skip
    if not agents:  # no summary yet: the lead, then each worker as it is assigned
        agents.append({"name": lead, "role": lead, "lead": True, "role_card": None, "tasks": [], "state": None, "usage": None})
        for e in events:
            asg = e.get("assignment") if e.get("kind") == "assigned" else None
            if isinstance(asg, dict) and _name(asg.get("worker")) and all(x["name"] != asg["worker"] for x in agents):
                agents.append({"name": asg["worker"], "role": "worker", "lead": False, "role_card": asg.get("persona"),
                               "tasks": [], "state": None, "usage": None})  # fmt: skip
    agents.sort(key=lambda a: not a["lead"])
    return Trace(SCHEMA_1, mode, lead, {"lead": lead, "member": "worker"}, MODEL_KEYS[SCHEMA_1],
                 _models(summary, SCHEMA_1), agents, events, _by_kind(events), summary)  # fmt: skip


def load(trial: Path) -> Trace:
    """The normalised view of a trial folder (its agent/decorum/forum.jsonl and summary.json)."""
    dec = Path(trial) / "agent" / "decorum"
    return view(read_events(dec / "forum.jsonl"), read_json(dec / "summary.json"))


# ---------- schema 2: the state a trace folds to ----------

TASK_FIELDS = ("id", "title", "goal", "owner", "collaborators", "depends_on", "files", "thread", "state", "created_by",
               "created_at", "started_at", "closed_at", "closed_by", "summary", "evidence", "reopened")  # fmt: skip


def _task(t: dict) -> dict:
    out = {k: copy.deepcopy(t.get(k)) for k in TASK_FIELDS}
    for k in ("collaborators", "depends_on", "files"):
        out[k] = list(out[k] or [])
    out["reopened"] = out["reopened"] or 0
    return out


def fold(events: list[dict] | None, summary: dict | None = None) -> dict:
    """The schema 2 state of a trial: what the viewer and watch.py show. summary.json, when there is one, gives the
    final plan, members and validity; forum.jsonl gives the rest and stands in for the summary while a trial runs.

    {
      "started":    {"version", "kernel", "rulebook"} from trial_started (None before it),
      "plan":       {"revision", "tasks": [task], "team": [team entry]},
      "threads":    [thread object with "posts" (count)], in opening order,
      "members":    [{"name", "role_card", "persona", "state", "tasks", "spawned", "usage", "session_file"}],
      "decisions":  [decision event fields], "decisions_by_rule": {rule: {"value", "refuse", "defer", "seqs"}},
      "notifications": [...], "routings": [...],
      "requests":   [{"id", "hook", "requester", "approver", "rule", "question", "state", "note", "opened_at",
                      "closed_at", "closed_by"}],
      "rule_errors": [{"seq", "at", "rule", "hook", "code", "message", "member"}],
      "limit_stops": [...], "notes": [...], "unknown": [events of kinds schema 2 does not define],
      "validity":   {"valid", "validity", "infra_reason", "rule_mode", "rule_modes"},
    }
    """
    events = list(events or [])
    summary = summary if isinstance(summary, dict) else {}
    started = next((e for e in events if e.get("kind") == "trial_started"), None)
    plan: dict = {"revision": 0, "tasks": [], "team": []}
    tasks: dict[str, dict] = {}
    threads: dict[str, dict] = {}
    spawned: dict[str, dict] = {}
    decisions, notifications, routings, rule_errors, limit_stops, notes, unknown = [], [], [], [], [], [], []
    requests: dict[str, dict] = {}

    def task(tid: object) -> dict | None:
        return tasks.get(tid) if isinstance(tid, str) else None

    for e in events:
        k = e.get("kind")
        at = e.get("at")
        who = actor_of(e)
        if k == "plan_submitted" and isinstance(e.get("plan"), dict):
            p = e["plan"]
            plan["revision"] = p.get("revision") or 1
            for t in p.get("tasks") or []:
                if isinstance(t, dict) and _name(t.get("id")):
                    tasks[t["id"]] = _task(t)
            plan["team"] = [dict(m) for m in p.get("team") or [] if isinstance(m, dict)]
            plan["threads"] = [dict(t) for t in p.get("threads") or [] if isinstance(t, dict)]
        elif k == "plan_amended":
            plan["revision"] = e.get("revision") or plan["revision"]
            ch = e.get("change") if isinstance(e.get("change"), dict) else {}
            if ch.get("kind") == "add_task" and _name(ch.get("task")) and ch["task"] not in tasks:
                tasks[ch["task"]] = _task({"id": ch["task"], "title": ch.get("title"), "state": "pending",
                                           "created_by": who, "created_at": at})  # fmt: skip
            elif ch.get("kind") == "update_task" and task(ch.get("task")):
                for f, v in ch.items():
                    if f in TASK_FIELDS and f not in ("id", "state"):
                        tasks[ch["task"]][f] = copy.deepcopy(v)
            elif ch.get("kind") == "cancel_task" and task(ch.get("task")):  # closed at the amendment (TR-5 plan)
                # the kernel keeps the reason as the cancelled task's summary (plan.ts): the summary.json plan says so
                tasks[ch["task"]].update(state="cancelled", closed_at=at, closed_by=who,
                                         summary=ch.get("reason") or tasks[ch["task"]]["summary"])  # fmt: skip
            elif ch.get("kind") == "add_member" and _name(ch.get("member")):
                if all(m.get("name") != ch["member"] for m in plan["team"]):
                    plan["team"].append({"name": ch["member"], "role_card": ch.get("role_card"), "persona": ch.get("persona")})
        elif k in ("thread_opened", "thread_closed") and isinstance(e.get("thread"), dict):
            th = e["thread"]
            tid = _name(th.get("id"))
            if tid:
                posts = threads.get(tid, {}).get("posts", 0)
                threads[tid] = {**threads.get(tid, {}), **copy.deepcopy(th), "posts": posts}
                threads[tid]["participants"] = list(th.get("participants") or [])
        elif k == "thread_joined":
            th = threads.get(e.get("thread"))
            if th is not None and _name(e.get("member")) and e["member"] not in th["participants"]:
                th["participants"].append(e["member"])
        elif k == "post" and isinstance(e.get("post"), dict):
            th = threads.get(e["post"].get("thread"))
            if th is not None:
                th["posts"] += 1
        elif k == "task_assigned" and task(e.get("task")):
            tasks[e["task"]]["owner"] = e.get("assignee")
        elif k == "member_spawned" and _name(e.get("member")):
            spawned[e["member"]] = {"role_card": e.get("role_card"), "at": at, "spawned_by": e.get("spawned_by")}
        elif k == "task_started" and task(e.get("task")):
            tasks[e["task"]].update(state="in_progress", started_at=tasks[e["task"]]["started_at"] or at)
        elif k == "task_closed" and task(e.get("task")):
            tasks[e["task"]].update(state="closed", closed_at=at, closed_by=e.get("by"), summary=e.get("summary"),
                                    evidence=e.get("evidence"))  # fmt: skip
        elif k == "task_stalled" and task(e.get("task")):
            tasks[e["task"]]["state"] = "stalled"
        elif k == "task_reopened" and task(e.get("task")):
            t = tasks[e["task"]]
            t.update(state="pending", closed_at=None, closed_by=None, reopened=(t["reopened"] or 0) + 1)
        elif k == "task_cancelled" and task(e.get("task")) and tasks[e["task"]]["state"] != "cancelled":
            tasks[e["task"]].update(state="cancelled", closed_at=at, closed_by=e.get("by"),
                                    summary=e.get("reason") or tasks[e["task"]]["summary"])  # fmt: skip
        elif k == "decision":
            decisions.append({f: e.get(f) for f in ("seq", "at", "rule", "value", "hook", "effect", "member", "tool",
                                                    "tool_call_id", "task", "thread", "thread_type", "reason",
                                                    "request", "also_refused", "also_deferred")} | {"actor": who})  # fmt: skip
        elif k == "notification":
            notifications.append({f: e.get(f) for f in ("seq", "at", "rule", "value", "hook", "member", "task", "thread",
                                                        "recipients", "text", "queued", "dropped")} | {"actor": who})  # fmt: skip
        elif k == "routing":
            routings.append({f: e.get(f) for f in ("seq", "at", "rule", "value", "hook", "member", "thread",
                                                   "message_seq", "deliver", "queue")} | {"actor": who})  # fmt: skip
        elif k == "request_opened" and _name(e.get("request")):
            requests[e["request"]] = {"id": e["request"], "hook": e.get("hook"), "requester": e.get("requester") or who,
                                      "approver": e.get("approver"), "rule": e.get("rule"), "question": e.get("question"),
                                      "state": e.get("state") or "pending", "note": e.get("note"), "opened_at": at,
                                      "closed_at": None, "closed_by": None}  # fmt: skip
        elif k == "request_closed" and _name(e.get("request")):
            r = requests.setdefault(e["request"], {"id": e["request"], "hook": None, "requester": None, "approver": None,
                                                   "rule": None, "question": None, "opened_at": None})  # fmt: skip
            r.update(state=e.get("state"), note=e.get("note"), closed_at=at, closed_by=who)
        elif k == "rule_error":
            rule_errors.append({f: e.get(f) for f in ("seq", "at", "rule", "hook", "code", "message", "member")})
        elif k == "limit_stop":
            limit_stops.append({f: e.get(f) for f in ("seq", "at", "limit", "reason")})
        elif k == "note":
            notes.append({f: e.get(f) for f in ("seq", "at", "agent", "text")})
        elif k not in KINDS_2:
            unknown.append(e)

    # summary.json, written at the end, holds the final plan and members (TR-5)
    sp = summary.get("plan") if isinstance(summary.get("plan"), dict) else None
    if sp and isinstance(sp.get("tasks"), list):
        plan["revision"] = sp.get("revision", plan["revision"])
        final = [_task(t) for t in sp["tasks"] if isinstance(t, dict) and _name(t.get("id"))]
        tasks = {t["id"]: t for t in final}
    plan["tasks"] = list(tasks.values())

    team = {m.get("name"): m for m in plan["team"] if _name(m.get("name"))}
    members: list[dict] = []
    if isinstance(summary.get("members"), list):
        for m in summary["members"]:
            if isinstance(m, dict) and _name(m.get("name")):
                members.append({"name": m["name"], "role_card": m.get("role_card"),
                                "persona": (team.get(m["name"]) or {}).get("persona"), "state": m.get("state"),
                                "tasks": list(m.get("tasks") or []), "spawned": m.get("spawned_by") is not None,
                                "usage": m.get("usage"), "session_file": m.get("session_file")})  # fmt: skip
    else:
        names = list(dict.fromkeys([*team, *spawned]))
        for n in names:
            owned = [t["id"] for t in plan["tasks"] if t["owner"] == n or n in t["collaborators"]]
            members.append({"name": n, "role_card": (spawned.get(n) or {}).get("role_card") or (team.get(n) or {}).get("role_card"),
                            "persona": (team.get(n) or {}).get("persona"), "state": "working" if n in spawned else "unspawned",
                            "tasks": owned, "spawned": n in spawned, "usage": None, "session_file": None})  # fmt: skip

    by_rule: dict[str, dict] = {}
    for d in decisions:
        for rule, primary in [(d["rule"], True), *((r, False) for r in d.get("also_refused") or []),
                              *((r, False) for r in d.get("also_deferred") or [])]:  # fmt: skip
            if not _name(rule):
                continue
            effect = d["effect"] if primary else ("refuse" if rule in (d.get("also_refused") or []) else "defer")
            row = by_rule.setdefault(rule, {"value": None, "refuse": 0, "defer": 0, "seqs": []})
            if primary:
                row["value"] = d.get("value")
            if effect in ("refuse", "defer"):
                row[effect] += 1
            row["seqs"].append(d.get("seq"))
    # a rule only named in also_refused gets its value from the trial's rulebook
    rb = (started or {}).get("rulebook") or summary.get("rulebook") or {}
    for rule, row in by_rule.items():
        if row["value"] is None:
            sec = (rb.get("forum") or {}) if isinstance(rb, dict) else {}
            row["value"] = sec.get(rule)

    has_summary = bool(summary)
    validity = {
        "valid": summary.get("valid") if has_summary else (False if rule_errors else None),
        "validity": summary.get("validity") if has_summary else ("rule_invalid" if rule_errors else None),
        "infra_reason": summary.get("infra_reason") if has_summary else None,
        "rule_mode": summary.get("rule_mode") if has_summary else None,
        "rule_modes": summary.get("rule_modes") if has_summary else None,
    }
    return {
        "started": {k: (started or {}).get(k) for k in ("version", "kernel", "rulebook")} if started else None,
        "plan": plan,
        "threads": list(threads.values()),
        "members": members,
        "decisions": decisions,
        "decisions_by_rule": by_rule,
        "notifications": notifications,
        "routings": routings,
        "requests": list(requests.values()),
        "rule_errors": rule_errors,
        "limit_stops": limit_stops,
        "notes": notes,
        "unknown": unknown,
        "validity": validity,
    }
