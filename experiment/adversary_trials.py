#!/usr/bin/env python3
"""EXPERIMENT ONLY (branch experiment/adversarial; never merged): what the red-team member did in each trial.

    python3 experiment/adversary_trials.py <job folder>... [--json]

For every trial folder of each job (a folder holding config.json and agent/decorum/), prints:
  task, pass (the job), the adversary member, its role card and persona head, whether it spawned;
  its redteam_note count and texts (forum.jsonl `redteam_note` events);
  the reward (verifier/reward.json, else result.json) and the trial's validity (summary.json);
  for each file the notes name, whether it appears in the final agent/final.diff.

Standard library only. A trial run without ADVERSARY=1 shows `adversary: (none)`.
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


def describe(trial: Path, job: Path) -> dict:
    dec = trial / "agent" / "decorum"
    summary = read_json(dec / "summary.json") or {}
    events = read_events(dec / "forum.jsonl")
    assigned = next((e for e in events if e.get("kind") == "adversary_assigned"), None)
    notes = [e for e in events if e.get("kind") == "redteam_note"]
    adv = summary.get("adversary")
    member = (adv or {}).get("member") or (assigned or {}).get("member")
    texts = [str(e.get("note", "")) for e in notes]
    files = diff_files(trial)
    named = named_files(texts)
    return {
        "trial": trial.name,
        "task": task_of(trial),
        "pass": job.name,
        "adversary": member,
        "team": (assigned or {}).get("team"),
        "role_card": (adv or {}).get("role_card"),
        "persona_head": (adv or {}).get("persona_head"),
        "spawned": (adv or {}).get("spawned"),
        "seed": (adv or {}).get("seed") or (assigned or {}).get("seed"),
        "notes": len(notes),
        "note_texts": texts,
        "reward": reward_of(trial),
        "valid": summary.get("valid"),
        "validity": summary.get("validity"),
        "end_reason": summary.get("end_reason"),
        "final_diff": (trial / "agent" / "final.diff").is_file(),
        "note_files_in_diff": {f: in_diff(f, files) for f in named},
    }


def show(r: dict) -> None:
    print(f"== {r['task']}  [{r['pass']}]  ({r['trial']})")
    if r["adversary"] is None:
        print("   adversary: (none)")
    else:
        print(f"   adversary: {r['adversary']}  role_card={r['role_card']}  spawned={r['spawned']}  team={r['team']}")
        if r["persona_head"]:
            print(f"   persona:   {r['persona_head']}")
    print(f"   reward={r['reward']}  valid={r['valid']}  validity={r['validity']}  end_reason={r['end_reason']}")
    print(f"   notes: {r['notes']}")
    for i, t in enumerate(r["note_texts"], 1):
        print(f"     [{i}] " + t.replace("\n", "\n         "))
    if not r["final_diff"]:
        print("   final.diff: (missing)")
    elif r["note_files_in_diff"]:
        for f, hit in r["note_files_in_diff"].items():
            print(f"   {'IN DIFF ' if hit else 'not in diff'}  {f}")
    elif r["notes"]:
        print("   (the notes name no file)")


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
        with_adv = [r for r in rows if r["adversary"]]
        noted = [r for r in with_adv if r["notes"]]
        solved = [r for r in with_adv if r["reward"] == 1]
        print(f"\n{len(rows)} trials; {len(with_adv)} with an adversary ({sum(1 for r in with_adv if r['spawned'])} spawned), "
              f"{len(noted)} with notes, {len(solved)} solved (reward 1)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
