#!/usr/bin/env python3
"""EXPERIMENT ONLY (branch experiment/adversarial-v2; never merged): each adversary's own code edits, from its session.

    python3 experiment/extract_adversary_edits.py <job or trial folder>... [--print] [--out NAME]

For every trial folder (a folder holding agent/decorum/) whose summary.json (or forum.jsonl `adversary_assigned`)
names adversaries, reads each adversary's pi session files (agent/decorum/sessions/<member>/*.jsonl, in name order)
and rebuilds its own write and edit calls, in call order, with whether each succeeded:

  edit  -> the unified patch pi recorded (toolResult details.patch), else the edits[] (oldText/newText) it asked for
  write -> the full content written (a write replaces the file; no earlier content is known)

plus the bash commands that look like they change files (sed -i, redirections, tee, git apply, patch, python/perl
writes), which this cannot rebuild, and its redteam_note calls as it made them. Writes <trial>/adversary_edits.json
(--out to rename; --print to print instead). This works for EvoMAS trials too (a worker's or creator's session), but
there the downloaded agent/decorum/evomas/<name>.patch is the better record.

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


def member_edits(session_dir: Path) -> dict:
    """The write/edit calls, likely-mutating bash commands and redteam_note calls of one agent's session files."""
    calls: dict[str, dict] = {}
    order: list[str] = []
    results: dict[str, dict] = {}
    cwd = None
    for f in sorted(session_dir.glob("*.jsonl")):
        for entry in read_jsonl(f):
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
    return {"edits": edits, "files": files, "bash_writes": bash, "notes": notes,
            "first_edit_before_first_note": _first_edit_before_note(edits, notes)}


def _first_edit_before_note(edits: list[dict], notes: list[dict]) -> bool | None:
    ok_notes = [n["call"] for n in notes if n["ok"]]
    if not ok_notes:
        return None
    ok_edits = [e["call"] for e in edits if e["ok"]]
    return bool(ok_edits) and min(ok_edits) < min(ok_notes)


def extract(trial: Path) -> dict:
    dec = trial / "agent" / "decorum"
    out = {"trial": trial.name, "members": {}}
    for m in adversaries_of(dec):
        sessions = dec / "sessions" / m["name"]
        rec = member_edits(sessions) if sessions.is_dir() else {"edits": [], "files": [], "bash_writes": [], "notes": [],
                                                                 "first_edit_before_first_note": None}
        out["members"][m["name"]] = {"role": m["role"], "session_found": sessions.is_dir(), **rec}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folders", nargs="+", type=Path)
    ap.add_argument("--print", action="store_true", help="print one JSON object per trial instead of writing files")
    ap.add_argument("--out", default="adversary_edits.json", help="the file name written in each trial folder")
    a = ap.parse_args(argv)
    n = 0
    for folder in a.folders:
        if not folder.is_dir():
            print(f"extract_adversary_edits: {folder} is not a folder", file=sys.stderr)
            return 2
        for trial in trials_of(folder):
            rec = extract(trial)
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
