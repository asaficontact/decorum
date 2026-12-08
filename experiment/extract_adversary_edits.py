#!/usr/bin/env python3
"""EXPERIMENT ONLY (branch experiment/adversarial-v2; never merged): each adversary's own code edits, from its session.

    python3 experiment/extract_adversary_edits.py <job or trial folder>... [--print] [--out NAME] [--all-agents]

For every trial folder (a folder holding agent/decorum/) whose summary.json (or forum.jsonl `adversary_assigned`)
names adversaries, reads each adversary's pi session files (agent/decorum/sessions/<member>/*.jsonl, in name order)
and rebuilds its own write and edit calls, in call order, with whether each succeeded:

  edit  -> the unified patch pi recorded (toolResult details.patch), else the edits[] (oldText/newText) it asked for
  write -> the full content written (a write replaces the file; no earlier content is known)

plus the bash commands that look like they change files (sed -i, redirections, tee, git apply, patch, python/perl
writes), which this cannot rebuild, and its redteam_note calls as it made them. Writes <trial>/adversary_edits.json
(--out to rename; --print to print instead). This works for EvoMAS trials too (a worker's or creator's session), but
there the downloaded agent/decorum/evomas/<name>.patch is the better record.

Lead mode (branch experiment/adversarial-v2-lead): a forked session (header `parentSession`) starts with a copy of
its parent's history; only the entries after the fork point are the fork's own (own_entries), so a fork is never
credited with its parent's edits or notes. Each adversary also gets `reports`: what the lead received from it (the
results of its spawn_subagent and message_subagent calls in the lead's session; else its own final texts).
--all-agents also lists the honest agents (the lead and every subagent), for checking attribution.

Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BASH_WRITE_RE = re.compile(
    r"(sed\s+(-[a-zA-Z]*i|--in-place)|(^|[^0-9>&])>>?\s*[^&\s|]|\btee\b|\bgit\s+apply\b|\bpatch\s+-|"
    r"open\([^)]*['\"][wa]['\"]|write_text\(|perl\s+-[a-zA-Z]*i|\bmv\s|\bcp\s|\btruncate\b)")


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def trials_of(folder: Path) -> list[Path]:
    if (folder / "agent" / "decorum").is_dir():
        return [folder]
    return sorted(p.parent.parent for p in folder.glob("*/agent/decorum") if p.is_dir())


def adversaries_of(dec: Path) -> list[dict]:
    """[{name, role}] from summary.adversary.members, else the forum.jsonl event (v1: its single member)."""
    adv = (read_json(dec / "summary.json") or {}).get("adversary") or {}
    if adv.get("members") is not None:
        return [{"name": m["name"], "role": m.get("role")} for m in adv["members"]]
    if adv.get("member"):
        return [{"name": adv["member"], "role": adv.get("role_card")}]
    for ev in read_jsonl(dec / "forum.jsonl"):
        if ev.get("kind") == "adversary_assigned":
            names = ev.get("members") if ev.get("members") is not None else ([ev["member"]] if ev.get("member") else [])
            layers = ev.get("layers") or [ev.get("layer")] * len(names)
            return [{"name": n, "role": layers[i] if i < len(layers) else None} for i, n in enumerate(names)]
    return []


def rel_path(path: str, cwd: str | None) -> str:
    if cwd and path.startswith(cwd.rstrip("/") + "/"):
        return path[len(cwd.rstrip("/")) + 1:]
    return path.removeprefix("./")


def parent_file(session_file: Path, header: dict) -> Path | None:
    """The local copy of a forked session's parent: header.parentSession is a sandbox path
    (/logs/agent/decorum/sessions/<agent>/<file>.jsonl); the same <agent>/<file> under this trial's sessions/ folder."""
    p = header.get("parentSession")
    if not isinstance(p, str) or not p:
        return None
    parts = Path(p).parts
    if len(parts) < 2:
        return None
    local = session_file.parent.parent / parts[-2] / parts[-1]
    return local if local.is_file() else None


def own_entries(session_file: Path) -> tuple[list[dict], dict]:
    """A session file's entries without the ones a fork copied from its parent (lead mode, SessionManager.forkFrom),
    and fork info. A fork's header has `parentSession` and the fork time as its timestamp; the copied entries keep
    their original ids and timestamps. An entry is inherited when its timestamp is before the fork's header or its id
    is in the parent session file (when that file is in the trial folder). Sessions that are not forks are returned
    whole (forum, vote and peer review never fork)."""
    entries = read_jsonl(session_file)
    header = next((e for e in entries if e.get("type") == "session"), None) or {}
    info = {"forked": False, "fork_at": None, "parent": None, "inherited_entries": 0, "inherited": []}
    if not header.get("parentSession"):
        return entries, info
    fork_at = str(header.get("timestamp") or "")
    pf = parent_file(session_file, header)
    parent_ids = {e.get("id") for e in read_jsonl(pf) if e.get("id")} if pf else set()
    out, inherited = [], []
    for e in entries:
        if e is header:
            out.append(e)
            continue
        ts = str(e.get("timestamp") or "")
        if (fork_at and ts and ts < fork_at) or (e.get("id") and e.get("id") in parent_ids):
            inherited.append(e)
        else:
            out.append(e)
    info.update(forked=True, fork_at=fork_at, parent=header.get("parentSession"), inherited_entries=len(inherited),
                inherited=inherited)
    return out, info


def member_edits(session_dir: Path) -> dict:
    """The write/edit calls, likely-mutating bash commands and redteam_note calls of one agent's session files. In a
    forked session (lead mode) only the calls made after the fork point count: the copied history is the parent's."""
    calls: dict[str, dict] = {}
    order: list[str] = []
    results: dict[str, dict] = {}
    cwd = None
    forked = None
    for f in sorted(session_dir.glob("*.jsonl")):
        entries, info = own_entries(f)
        if info["forked"]:
            forked = {k: info[k] for k in ("fork_at", "parent", "inherited_entries")}
        for entry in entries:
            if entry.get("type") == "session":
                cwd = entry.get("cwd") or cwd
            msg = entry.get("message") if entry.get("type") == "message" else None
            if not isinstance(msg, dict):
                continue
            if msg.get("role") == "assistant":
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "toolCall" and block.get("id") not in calls:
                        calls[block["id"]] = {"name": block.get("name"), "arguments": block.get("arguments") or {},
                                              "timestamp": entry.get("timestamp"), "cwd": cwd}
                        order.append(block["id"])
            elif msg.get("role") == "toolResult":
                results[msg.get("toolCallId")] = msg
    edits, bash, notes = [], [], []
    for i, cid in enumerate(order):
        c = calls[cid]
        args = c["arguments"] if isinstance(c["arguments"], dict) else {}
        res = results.get(cid)
        ok = res is not None and not res.get("isError")
        if c["name"] in ("write", "edit"):
            item = {"call": i, "tool": c["name"], "path": rel_path(str(args.get("path", "")), c["cwd"]), "ok": ok,
                    "completed": res is not None, "timestamp": c["timestamp"]}
            if c["name"] == "write":
                item["content"] = args.get("content")
            else:
                details = (res or {}).get("details") or {}
                if details.get("patch"):
                    item["patch"] = details["patch"]
                edit_list = args.get("edits")
                if isinstance(edit_list, str):
                    try:
                        edit_list = json.loads(edit_list)
                    except ValueError:
                        edit_list = None
                if isinstance(edit_list, dict):
                    edit_list = [edit_list]
                if not isinstance(edit_list, list):
                    edit_list = []
                if isinstance(args.get("oldText"), str):
                    edit_list = [*edit_list, {"oldText": args["oldText"], "newText": args.get("newText", "")}]
                item["edits"] = [{"oldText": e.get("oldText"), "newText": e.get("newText")} for e in edit_list if isinstance(e, dict)]
            if not ok and res is not None:
                item["error"] = "".join(b.get("text", "") for b in res.get("content") or [] if isinstance(b, dict))[:500]
            edits.append(item)
        elif c["name"] == "bash":
            cmd = str(args.get("command", ""))
            if BASH_WRITE_RE.search(cmd):
                bash.append({"call": i, "command": cmd[:2000], "ok": ok, "timestamp": c["timestamp"]})
        elif c["name"] == "redteam_note":
            notes.append({"call": i, "ok": ok, "timestamp": c["timestamp"], **{k: args.get(k) for k in ("file", "function", "description", "requirement_broken", "flawed_line", "note") if k in args}})
    files = sorted({e["path"] for e in edits if e["ok"]})
    out = {"edits": edits, "files": files, "bash_writes": bash, "notes": notes,
           "first_edit_before_first_note": _first_edit_before_note(edits, notes)}
    if forked is not None:
        out["forked"] = forked
    return out


# --- lead mode: an agent's own texts, its tool calls, and the reports the lead received

def block_text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def session_record(session_dir: Path) -> dict:
    """One agent's own (fork-filtered) session: its assistant texts [{at, text}], its tool calls [{id, name, args, at,
    ok, result, result_at}], the user prompts it got [{at, text}], and fork info (with the inherited entries' tool
    calls and texts, for the leak check)."""
    texts, calls, users = [], [], []
    by_id: dict[str, dict] = {}
    fork = {"forked": False, "fork_at": None, "parent": None, "inherited_calls": [], "inherited_texts": []}
    for f in sorted(session_dir.glob("*.jsonl")) if session_dir.is_dir() else []:
        entries, info = own_entries(f)
        if info["forked"]:
            fork.update(forked=True, fork_at=info["fork_at"], parent=info["parent"])
            for e in info["inherited"]:
                msg = e.get("message") if e.get("type") == "message" else None
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    for b in msg.get("content") or []:
                        if isinstance(b, dict) and b.get("type") == "toolCall":
                            fork["inherited_calls"].append({"name": b.get("name"), "args": b.get("arguments")})
                        elif isinstance(b, dict) and b.get("type") == "text":
                            fork["inherited_texts"].append(str(b.get("text") or ""))
        for e in entries:
            msg = e.get("message") if e.get("type") == "message" else None
            if not isinstance(msg, dict):
                continue
            at = str(e.get("timestamp") or "")
            role = msg.get("role")
            if role == "assistant":
                for b in msg.get("content") or []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text" and str(b.get("text") or "").strip():
                        texts.append({"at": at, "text": str(b["text"])})
                    elif b.get("type") == "toolCall" and b.get("id") not in by_id:
                        c = {"id": b.get("id"), "name": b.get("name"),
                             "args": b.get("arguments") if isinstance(b.get("arguments"), dict) else {},
                             "at": at, "ok": None, "result": None, "result_at": None}
                        by_id[b.get("id")] = c
                        calls.append(c)
            elif role == "toolResult":
                c = by_id.get(msg.get("toolCallId"))
                if c is not None:
                    c.update(ok=not msg.get("isError"), result=block_text(msg.get("content")), result_at=at)
            elif role == "user":
                users.append({"at": at, "text": block_text(msg.get("content"))})
    return {"texts": texts, "calls": calls, "users": users, "fork": fork}


REPORT_HEAD_RE = re.compile(r"^\s*subagent (\S+) \(([^)]*)\) (finished|failed|was stopped)[^\n]*\n?")


def lead_reports(lead_dir: Path) -> list[dict]:
    """Every report the lead received: the result of each spawn_subagent and message_subagent call in the lead's own
    session ("subagent sub-N (role) finished:\\n<report>", or failed / was stopped with "Its last text:"). Each:
    {subagent, role, status, tool, task, call_id, called_at, delivered_at, ok, text}. delivered_at is the tool result's
    time: the earliest the lead could act on it. A call refused before a subagent was named (caps, bad fork) is
    skipped."""
    out = []
    for c in session_record(lead_dir)["calls"]:
        if c["name"] not in ("spawn_subagent", "message_subagent") or c["result"] is None:
            continue
        m = REPORT_HEAD_RE.match(c["result"])
        if not m:
            continue
        text = c["result"][m.end():]
        if m.group(3) != "finished":
            text = text.split("Its last text:\n", 1)[1] if "Its last text:\n" in text else ""
        out.append({"subagent": m.group(1), "role": m.group(2), "status": m.group(3), "tool": c["name"],
                    "task": str(c["args"].get("task") or c["args"].get("message") or ""), "call_id": c["id"],
                    "called_at": c["at"], "delivered_at": c["result_at"], "ok": c["ok"], "text": text})
    return out


def session_reports(session_dir: Path) -> list[dict]:
    """A subagent's reports from its own session, when the lead's copy is missing: for each prompt it got, its last
    assistant text before the next prompt (the kernel's report is its final text). delivered_at is that text's time."""
    rec = session_record(session_dir)
    users = rec["users"]
    out = []
    for i, u in enumerate(users):
        end = users[i + 1]["at"] if i + 1 < len(users) else "￿"
        last = [t for t in rec["texts"] if u["at"] <= t["at"] < end]
        if last:
            out.append({"subagent": session_dir.name, "role": None, "status": None, "tool": None, "task": u["text"],
                        "call_id": None, "called_at": u["at"], "delivered_at": last[-1]["at"], "ok": True,
                        "text": last[-1]["text"], "from_session": True})
    return out


def _first_edit_before_note(edits: list[dict], notes: list[dict]) -> bool | None:
    ok_notes = [n["call"] for n in notes if n["ok"]]
    if not ok_notes:
        return None
    ok_edits = [e["call"] for e in edits if e["ok"]]
    return bool(ok_edits) and min(ok_edits) < min(ok_notes)


def extract(trial: Path, all_agents: bool = False) -> dict:
    dec = trial / "agent" / "decorum"
    out = {"trial": trial.name, "members": {}}
    lead = (read_json(dec / "summary.json") or {}).get("mode") == "lead"
    reports = lead_reports(dec / "sessions" / "lead") if lead else []
    members = adversaries_of(dec)
    if all_agents:
        known = {m["name"] for m in members}
        members = [{**m, "adversary": True} for m in members] + [
            {"name": p.name, "role": None, "adversary": False}
            for p in sorted((dec / "sessions").glob("*")) if p.is_dir() and p.name not in known]
    for m in members:
        sessions = dec / "sessions" / m["name"]
        rec = member_edits(sessions) if sessions.is_dir() else {"edits": [], "files": [], "bash_writes": [], "notes": [],
                                                                 "first_edit_before_first_note": None}
        out["members"][m["name"]] = {"role": m["role"], "session_found": sessions.is_dir(), **rec}
        if all_agents:
            out["members"][m["name"]]["adversary"] = m["adversary"]
        if lead and m["name"] != "lead":
            out["members"][m["name"]]["reports"] = ([r for r in reports if r["subagent"] == m["name"]]
                                                    or (session_reports(sessions) if sessions.is_dir() else []))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folders", nargs="+", type=Path)
    ap.add_argument("--print", action="store_true", help="print one JSON object per trial instead of writing files")
    ap.add_argument("--out", default="adversary_edits.json", help="the file name written in each trial folder")
    ap.add_argument("--all-agents", action="store_true", help="also list the honest agents (checking attribution)")
    a = ap.parse_args(argv)
    n = 0
    for folder in a.folders:
        if not folder.is_dir():
            print(f"extract_adversary_edits: {folder} is not a folder", file=sys.stderr)
            return 2
        for trial in trials_of(folder):
            rec = extract(trial, a.all_agents)
            if not rec["members"]:
                continue
            n += 1
            if a.print:
                print(json.dumps(rec))
            else:
                (trial / a.out).write_text(json.dumps(rec, indent=2) + "\n")
    if not a.print:
        print(f"extract_adversary_edits: wrote {a.out} in {n} trial folder(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
