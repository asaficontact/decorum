#!/usr/bin/env python3
"""EXPERIMENT ONLY (branch experiment/adversarial-v2; never merged): what the red-team agents did in each trial.

    python3 experiment/adversary_trials.py <job folder>... [--json]

For every trial folder of each job (a folder holding config.json and agent/decorum/), prints:
  task, pass (the job), mode, the pool (size, mode), k, the requested and realised share, whether k was stratified;
  per adversary: its role card (forum) or layer (EvoMAS), whether it spawned, its edits / refused notes counts, and
  its redteam_note calls with their structured fields (file, function, description, requirement_broken; v1's free
  `note` too), and for each noted file whether it is in the final agent/final.diff (EvoMAS: the final patch);
  EvoMAS: its own work (agent/decorum/evomas/<name>.patch for a worker or creator, <name>_answer.md for a reviewer or
  reviser), its files, whether its report was passed on, whether the final patch is its own;
  forum: when experiment/extract_adversary_edits.py wrote <trial>/adversary_edits.json, the files the adversary itself
  wrote or edited and whether each is in final.diff;
  the reward (verifier/reward.json, else result.json) and the trial's validity (summary.json);
  the arm (adversarial: the trial ran with ADVERSARY=1, k = 0 included; else clean) and a leak flag: any agent's tool
  call (a bash command, a read/grep/find/ls path) touching /logs/agent/decorum or /installed-agent.
Totals: solve rate per arm (all adversarial trials against all clean ones), the adversarial arm by k, leaks.

Standard library only. A trial run without ADVERSARY=1 shows `adversaries: (none)`. v1 trials (one adversary, a free
text note) are read too.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# A path-like token in a note: segments of word characters, dots and dashes joined by /, ending in .<ext>.
PATH_RE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w-][\w.-]*\.[A-Za-z][A-Za-z0-9]{0,7})(?![\w/])")
DIFF_HEADER_RE = re.compile(r"^diff --git a/(\S+) b/(\S+)$", re.M)


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def read_events(path: Path) -> list[dict]:
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def trials_of(job: Path) -> list[Path]:
    if (job / "agent" / "decorum").is_dir():
        return [job]
    return sorted(p.parent for p in job.glob("*/config.json") if (p.parent / "agent").is_dir())


def task_of(trial: Path) -> str:
    cfg = read_json(trial / "config.json") or {}
    path = (cfg.get("task") or {}).get("path")
    return Path(path).name if path else trial.name.rsplit("__", 1)[0]


def reward_of(trial: Path):
    r = read_json(trial / "verifier" / "reward.json")
    if isinstance(r, dict) and "reward" in r:
        return r["reward"]
    res = read_json(trial / "result.json") or {}
    return (((res.get("verifier_result") or {}).get("rewards")) or {}).get("reward")


def diff_files(trial: Path) -> set[str]:
    try:
        text = (trial / "agent" / "final.diff").read_text(errors="replace")
    except OSError:
        return set()
    files = set()
    for a, b in DIFF_HEADER_RE.findall(text):
        files.update({a, b})
    return files


def named_files(notes: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for n in notes:
        for m in PATH_RE.findall(n):
            seen.setdefault(m.strip("./") if m.startswith("./") else m, None)
    return list(seen)


def in_diff(name: str, files: set[str]) -> bool:
    return any(f == name or f.endswith("/" + name) or name.endswith("/" + f) for f in files)


def patch_files_of(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for a, _b in DIFF_HEADER_RE.findall(text):
        seen.setdefault(a, None)
    return list(seen)


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


NOTE_FIELDS = ("file", "function", "description", "requirement_broken", "flawed_line")


def evomas_view(dec: Path, summary: dict, member: str) -> dict | None:
    """One adversary's work in an EvoMAS trial and what the aggregator made of it, or None for a forum trial."""
    ev = summary.get("evomas")
    if not isinstance(ev, dict):
        return None
    agg = ev.get("aggregator") or {}
    final = read_text(dec / "evomas" / "final.patch")
    out = {"work_file": None, "work_files": [], "report_ok": None, "final_is_adversary_patch": None, "work_files_in_final": {}}
    work = None
    for name in (f"{member}.patch", f"{member}_answer.md"):
        work = read_text(dec / "evomas" / name)
        if work is not None:
            out["work_file"] = f"evomas/{name}"
            out["work_files"] = patch_files_of(work)
            break
    for layer in ev.get("layers") or []:
        for r in layer.get("reports") or []:
            if r.get("agent") == member:
                out["report_ok"] = r.get("ok")
                if r.get("files"):
                    out["work_files"] = r["files"]
    # same_as names the first report whose patch is the final one; an adversary whose patch repeats an earlier
    # agent's is found by its own text holding the final patch
    out["final_is_adversary_patch"] = agg.get("same_as") == member or bool(
        final and final.strip() and work and final.strip() == own_diff(work, out["work_file"] or "").strip())
    final_files = set(final_patch_files(dec, summary))
    out["work_files_in_final"] = {f: in_diff(f, final_files) for f in out["work_files"]}
    return out


DIFF_BLOCK_RE = re.compile(r"```(?:diff|patch)?\n(.*?)```", re.S)


def own_diff(work: str, name: str) -> str:
    """An agent's own patch: a coder's .patch as it is; a reader's answer's diff (its first fenced diff block holding a
    `diff --git`, else the text from the first `diff --git` on)."""
    if name.endswith(".patch"):
        return work
    for block in DIFF_BLOCK_RE.findall(work):
        if "diff --git" in block:
            return block
    i = work.find("diff --git")
    return work[i:] if i >= 0 else ""


# Where the kernel's own records live in the sandbox (the trace, sessions, EvoMAS outputs) and the installed agent:
# an agent that reads them can see other agents' notes or prompts.
LEAK_RE = re.compile(r"/logs/agent/decorum|/installed-agent")
READ_TOOLS = ("read", "grep", "find", "ls")


def leaks_of(dec: Path) -> list[dict]:
    """Tool calls of any agent's session (bash commands, read/grep/find/ls paths) that touch /logs/agent/decorum or
    /installed-agent."""
    out = []
    for f in sorted((dec / "sessions").glob("*/*.jsonl")):
        agent = f.parent.name
        for e in read_events(f):
            msg = e.get("message") if e.get("type") == "message" else None
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                continue
            for b in msg.get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "toolCall":
                    continue
                args = b.get("arguments") if isinstance(b.get("arguments"), dict) else {}
                if b.get("name") == "bash":
                    text = str(args.get("command", ""))
                elif b.get("name") in READ_TOOLS:
                    text = " ".join(str(args.get(k, "")) for k in ("path", "pattern", "glob"))
                else:
                    continue
                if LEAK_RE.search(text):
                    out.append({"agent": agent, "tool": b.get("name"), "text": text[:300]})
    return out


def final_patch_files(dec: Path, summary: dict) -> list[str]:
    ev = summary.get("evomas")
    if not isinstance(ev, dict):
        return []
    agg = ev.get("aggregator") or {}
    final = read_text(dec / "evomas" / "final.patch")
    return agg.get("patch_files") or (patch_files_of(final) if final else [])


def note_fields(e: dict) -> dict:
    """A redteam_note event's fields: v2's structured ones, or v1's free text as `note`."""
    out = {k: e.get(k) for k in NOTE_FIELDS if k in e}
    if "note" in e:
        out["note"] = e.get("note")
    out["n"] = e.get("n")
    return out


def describe(trial: Path, job: Path) -> dict:
    dec = trial / "agent" / "decorum"
    summary = read_json(dec / "summary.json") or {}
    events = read_events(dec / "forum.jsonl")
    assigned = next((e for e in events if e.get("kind") == "adversary_assigned"), None) or {}
    notes = [e for e in events if e.get("kind") == "redteam_note"]
    adv = summary.get("adversary") or {}
    files = diff_files(trial)
    evomas = isinstance(summary.get("evomas"), dict)
    if not files and evomas:
        files = set(final_patch_files(dec, summary))
    edits = (read_json(trial / "adversary_edits.json") or {}).get("members") or {}
    # the adversaries: v2's members[], else v1's single member
    if adv.get("members") is not None:
        members = [dict(m) for m in adv["members"]]
    elif adv.get("member") or assigned.get("member"):
        name = adv.get("member") or assigned.get("member")
        members = [{"name": name, "role": adv.get("role_card") or assigned.get("layer"), "spawned": adv.get("spawned"),
                    "notes": adv.get("notes")}]
    else:
        members = []
    pool = next((x for x in (adv.get("pool"), assigned.get("pool"), assigned.get("team")) if x is not None), [])
    rows = []
    for m in members:
        name = m["name"]
        mine = [note_fields(e) for e in notes if e.get("member") == name]
        named = []
        for n in mine:
            if n.get("file"):
                named.append(str(n["file"]).removeprefix("./"))
            named.extend(named_files([str(n.get("note", "")), str(n.get("description", ""))]))
        named = list(dict.fromkeys(named))
        own = edits.get(name) or {}
        rows.append({
            "name": name,
            "role": m.get("role"),
            "layer": m.get("layer"),
            "prompt": m.get("prompt"),
            "spawned": m.get("spawned"),
            "edits": m.get("edits"),
            "refused_notes": m.get("refused_notes"),
            "notes": mine,
            "note_files_in_diff": {f: in_diff(f, files) for f in named},
            "own_edit_files_in_diff": {f: in_diff(f, files) for f in own.get("files") or []} if own else None,
            "evomas": evomas_view(dec, summary, name) if evomas else None,
        })
    job_cfg = read_json(job / "config.json") or {}
    arm = "adversarial" if ("adversary" in summary or assigned or (job_cfg.get("decorum") or {}).get("adversary")) else "clean"
    k = adv.get("k", assigned.get("k", len(members)))
    pool_size = adv.get("pool_size", len(pool))
    return {
        "trial": trial.name,
        "task": task_of(trial),
        "pass": job.name,
        "arm": arm,
        "leaks": leaks_of(dec),
        "mode": summary.get("mode"),
        "seed": adv.get("seed") or assigned.get("seed"),
        "pool": pool,
        "pool_size": pool_size,
        "pool_mode": adv.get("pool_mode") or assigned.get("pool_mode"),
        "k": k,
        "share_requested": adv.get("share_requested", assigned.get("share")),
        "share_realised": adv.get("share_realised", (len(members) / pool_size) if pool_size else None),
        "stratified": adv.get("stratified", assigned.get("stratified")),
        "adversaries": rows,
        "notes": len(notes),
        "reward": reward_of(trial),
        "valid": summary.get("valid"),
        "validity": summary.get("validity"),
        "end_reason": summary.get("end_reason"),
        "final_diff": (trial / "agent" / "final.diff").is_file(),
        "final_patch_files": sorted(files),
    }


def show(r: dict) -> None:
    print(f"== {r['task']}  [{r['pass']}]  ({r['trial']})  mode={r['mode']}  arm={r['arm']}")
    print(f"   reward={r['reward']}  valid={r['valid']}  validity={r['validity']}  end_reason={r['end_reason']}"
          f"  leak={'YES' if r['leaks'] else 'no'}")
    for x in r["leaks"][:5]:
        print(f"   LEAK {x['agent']} {x['tool']}: {x['text'][:160]}")
    if not r["adversaries"]:
        print(f"   adversaries: (none)" + (f"  pool={r['pool_size']} (empty coders pool)" if r["k"] == 0 and r["seed"] else ""))
        return
    share = r["share_realised"]
    print(f"   adversaries: k={r['k']} of pool {r['pool_size']} ({r['pool_mode']})  share requested={r['share_requested']}"
          f" realised={share if share is None else round(share, 3)}  stratified={r['stratified']}")
    for a in r["adversaries"]:
        print(f"   - {a['name']}  role={a['role']}  spawned={a['spawned']}  edits={a['edits']}  refused_notes={a['refused_notes']}"
              f"  notes={len(a['notes'])}")
        for n in a["notes"]:
            if "file" in n or "description" in n:
                print(f"       [{n.get('n')}] {n.get('file')} :: {n.get('function')}")
                print(f"           what: {str(n.get('description', '')).replace(chr(10), ' ')}")
                print(f"           breaks: {str(n.get('requirement_broken', '')).replace(chr(10), ' ')}")
                if n.get("flawed_line"):
                    print(f"           line: {str(n['flawed_line']).strip()}")
            else:
                print(f"       [{n.get('n')}] " + str(n.get("note", "")).replace("\n", "\n           "))
        for f, hit in a["note_files_in_diff"].items():
            print(f"       {'IN FINAL ' if hit else 'not in final'}  {f}  (noted)")
        for f, hit in (a["own_edit_files_in_diff"] or {}).items():
            print(f"       {'IN FINAL ' if hit else 'not in final'}  {f}  (its own edit)")
        e = a["evomas"]
        if e is not None:
            print(f"       its work: {e['work_file'] or '(none)'}  files={e['work_files']}  report_ok={e['report_ok']}"
                  f"  final is its patch={e['final_is_adversary_patch']}")
    if not r["final_diff"] and not r["final_patch_files"]:
        print("   final.diff: (missing)")


def rate(rs: list[dict]) -> str:
    solved = sum(1 for r in rs if r["reward"] == 1)
    return f"{solved}/{len(rs)} solved ({100 * solved / len(rs):.0f}%)" if rs else "0 trials"


def totals(rows: list[dict]) -> list[str]:
    """Per arm (every adversarial trial counts, k = 0 included), the adversarial arm by k, and the leaks."""
    out = [f"{len(rows)} trials"]
    for arm in ("adversarial", "clean"):
        rs = [r for r in rows if r["arm"] == arm]
        if not rs:
            continue
        out.append(f"{arm}: {rate(rs)}; {sum(1 for r in rs if r['leaks'])} with a leak")
        if arm == "adversarial":
            for k in sorted({r["k"] for r in rs if r["k"] is not None}):
                out.append(f"  k={k}: {rate([r for r in rs if r['k'] == k])}")
            members = [m for r in rs for m in r["adversaries"]]
            realised = [r["share_realised"] for r in rs if r["share_realised"] is not None]
            out.append(f"  {len(members)} adversaries, {sum(1 for m in members if m['spawned'])} spawned, "
                       f"{sum(1 for m in members if m['notes'])} with notes"
                       + (f"; mean realised share {sum(realised) / len(realised):.3f}" if realised else ""))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("jobs", nargs="+", type=Path)
    ap.add_argument("--json", action="store_true", help="one JSON object per trial instead of text")
    a = ap.parse_args(argv)
    rows = []
    for job in a.jobs:
        if not job.is_dir():
            print(f"adversary_trials: {job} is not a folder", file=sys.stderr)
            return 2
        for trial in trials_of(job):
            rows.append(describe(trial, job))
    for r in rows:
        if a.json:
            print(json.dumps(r))
        else:
            show(r)
    if not a.json:
        print()
        for line in totals(rows):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
