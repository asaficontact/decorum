#!/usr/bin/env python3
"""Build the legacy reader fixtures (phase 1 W0.8, test Q-M0-6). Run by hand; the tests only read what it wrote.

    python3 base_forum/viewer/tests/legacy/build_fixtures.py scripted           # needs node (the kernel's runtime)
    python3 base_forum/viewer/tests/legacy/build_fixtures.py real --jobs base_forum/jobs

The fixtures are schema 1 trial folders, frozen at M0: the readers of schema 2 traces (M5) must still read them as
they do now. They are committed and never rebuilt by a test; rebuilding them means re-recording the snapshots
(SNAPSHOT_RECORD=1) and saying why in the commit.

fixtures/pier-jobs/faux-smoke-<mode>
    The four scripted trials (`--faux smoke`: forum, single, vote, peer-review), run with the command line the Pier
    adapter builds (decorum_pier.agent._command), on a scratch git repository, with no Docker and no model key. Pier
    needs Docker, so the Pier half of each folder (the job's and the trial's config.json and result.json) is written
    here by hand in the shape of a real local Pier job; the grade (reward 1) and Pier's timings are made up. The
    scratch paths are rewritten to the sandbox's (/app, /tmp/decorum-work, /installed-agent/decorum). runtime.log is
    dropped (git ignores *.log, and no reader reads it).
fixtures/pier-jobs/<real job>
    One trimmed and redacted real job per mode that has one (no single-agent job exists in base_forum/jobs: the
    scripted single trial stands for it). See REAL. (Not fixtures/jobs: git ignores every jobs/ folder.)
fixtures/tasks/smoke-task
    The scripted trials' task (task.toml, instruction.md), found by the viewer through the trial's config.json (a
    relative path, resolved against the folder that holds pier-jobs/).
fixtures/datasets
    The named datasets the fixture runs record (the real one is a copy of
    base_forum/tasks/datasets/swe-pro-hard-mix-20-14vh-4h-2m.json).

How the real jobs are trimmed and redacted:
  * kept per job: the trials named in REAL (1 or 2), and an earlier attempt moved aside in .attempts/ when one exists;
    the job's config.json (task_names cut to the kept tasks, so "planned" matches the kept trials) and the files the
    readers read beside it (result.json, with n_total_trials cut likewise; coordinator.json; the rows of
    .attempts/*.jsonl about the kept tasks);
  * kept per trial, and nothing else: config.json, result.json, prime.json, verifier/reward.json, regrade/reward.json,
    agent/decorum/{summary.json, forum.jsonl, sessions/<agent>/*.jsonl}. Dropped: patches, logs, verifier output,
    setup output, runtime.log, stdout.txt, regrade evidence;
  * session files: every entry and every field is kept, except text, which becomes "[redacted: N chars]": message
    text, thinking and its signature, every string argument of a tool call (but `thread` and a worker's `name`, which
    are identifiers), tool-result text and details, user prompts, and compaction summaries. Roles, tool names,
    tool-call ids, usage and cost, stop reasons, model ids and timestamps are untouched;
  * summary.json: an EvoMAS report's patch text (`report`) and the aggregator's `apply.output` become placeholders;
  * forum.jsonl and the rest of summary.json keep their text (posts, titles, personas, instructions): it is public
    benchmark discussion, and the viewer's search, role guess and thread kinds read it;
  * everywhere: local paths (/Users/<name>/...) become /redacted/..., and account, project and key ids in provider
    error messages, and anything that looks like a key or a token, become <redacted>.

Two documented edits make the fixture set hold a compaction and an ungraded failed trial (no trial of any job in
base_forum/jobs ever compacted; every failed trial of these three jobs was regraded later):
  * COMPACTION: one compaction entry, in the shape pi writes (core/session-manager.d.ts CompactionEntry), is inserted
    into the authority's session of the forum job's openlibrary-e8084193 trial, and the runtime's accounting of it
    (runtime.ts, compaction_end) is added to summary.json: the agent's usage (tokens, cost, one more LLM call,
    compactions 1) and the trial's totals;
  * FAILED: the forum job's NodeBB-445b70de trial keeps Pier's RuntimeError and Prime's phase "failed" but loses its
    regrade/ folder: the state it was in before regrade.sh ran, a failed trial with no grade.
The regrades are real (the vote and the peer review trials; the earlier attempt has none).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
JOBS = FIXTURES / "pier-jobs"
BASE_FORUM = HERE.parents[2]
RUNTIME = BASE_FORUM.parent / "decorum" / "kernel"

REAL = {
    # Few trials, to keep the fixtures near 2 MB: a redacted session entry is still ~500 bytes (ids, usage, cost).
    "forum-difficult-20-20261030T053219Z": [
        "instance_internetarchive__openlibrary-e8084193a895d8ee8__6d7df537",  # passed; COMPACTION inserted
        "instance_NodeBB__NodeBB-445b70deda20201b7d9a68f7224da75__42f6e0a3",  # RuntimeError; FAILED (regrade removed)
    ],
    "majority-voting-difficult-20-20261030T120744Z": [
        # vote_no_patch; Pier's RuntimeError superseded by a regrade of the aggregator's recovered patch (reward 1)
        "instance_NodeBB__NodeBB-00c70ce7b0541cfc94afe567921d766__fb40e75d",
    ],
    "peer-review-difficult-20-20261030T145311Z": [
        # AgentExecutionFailure, regraded 0 (agent_execution_failure); its earlier attempt (end_reason signal) was moved
        # aside to .attempts/ and is kept with it
        "instance_NodeBB__NodeBB-f1a80d48cc45877fcbadf34c2345dd9__92f52cbe",
    ],
}
COMPACTION_TRIAL = ("forum-difficult-20-20261030T053219Z", "instance_internetarchive__openlibrary-e8084193a895d8ee8__6d7df537", "authority")
FAILED_TRIAL = ("forum-difficult-20-20261030T053219Z", "instance_NodeBB__NodeBB-445b70deda20201b7d9a68f7224da75__42f6e0a3")
REAL_DATASET = "swe-pro-hard-mix-20-14vh-4h-2m"

TRIAL_FILES = ("config.json", "result.json", "prime.json", "verifier/reward.json", "regrade/reward.json",
               "agent/decorum/summary.json", "agent/decorum/forum.jsonl")
JOB_FILES = ("config.json", "result.json", "coordinator.json")

# ---------- redaction ----------

SCRUB = [
    (re.compile(r"/Users/[^/\s\"']+/Projects/decorum"), "/redacted/decorum"),
    (re.compile(r"/Users/[^/\s\"']+"), "/redacted/home"),
    (re.compile(r"\b(org|proj)-[0-9a-f]{16,}"), r"\1-<redacted>"),
    (re.compile(r"\bak-[a-z0-9]{12,}"), "ak-<redacted>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}"), "sk-<redacted>"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<redacted>"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "<redacted>"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{12,}=*"), "Bearer <redacted>"),
    (re.compile(r"\b([A-Z][A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD))=\S+"), r"\1=<redacted>"),
    # the Prime account in sandbox image names: prime/<account>/decorum-...
    (re.compile(r"\bprime/[a-z0-9]{20,}/"), "prime/<redacted>/"),
]


def scrub(s: str) -> str:
    for pat, rep in SCRUB:
        s = pat.sub(rep, s)
    return s


def scrub_all(v):
    if isinstance(v, str):
        return scrub(v)
    if isinstance(v, list):
        return [scrub_all(x) for x in v]
    if isinstance(v, dict):
        return {k: scrub_all(x) for k, x in v.items()}
    return v


def ph(s: str) -> str:
    return f"[redacted: {len(s)} chars]"


KEEP_ARGS = {"thread", "name"}  # identifiers in tool-call arguments: a thread id (T1), a worker's name (w1)


def redact_strings(v, key: str | None = None):
    """Every string becomes a placeholder (but the identifiers in KEEP_ARGS); numbers, booleans, keys and shape stay."""
    if isinstance(v, str):
        return v if key in KEEP_ARGS or not v else ph(v)
    if isinstance(v, list):
        return [redact_strings(x, key) for x in v]
    if isinstance(v, dict):
        return {k: redact_strings(x, k) for k, x in v.items()}
    return v


def redact_content(content):
    if isinstance(content, str):
        return ph(content)
    out = []
    for c in content or []:
        if not isinstance(c, dict):
            out.append(redact_strings(c))
            continue
        t = c.get("type")
        if t == "toolCall":
            out.append({**c, "arguments": redact_strings(c.get("arguments") or {})})
        else:  # text, thinking (and its signature), image data: every string but the type
            out.append({k: (v if k == "type" else redact_strings(v)) for k, v in c.items()})
    return out


def redact_session_entry(e: dict) -> dict:
    e = dict(e)
    if e.get("type") == "message":
        m = dict(e.get("message") or {})
        if "content" in m:
            m["content"] = redact_content(m["content"])
        if "details" in m:
            m["details"] = redact_strings(m["details"])
        e["message"] = m
    elif e.get("type") in ("compaction", "branch_summary"):
        e["summary"] = ph(e.get("summary") or "")
        if "details" in e:
            e["details"] = redact_strings(e["details"])
    elif e.get("type") == "custom_message":
        e = {k: (v if k in ("type", "id", "parentId", "timestamp", "customType", "display") else redact_strings(v)) for k, v in e.items()}
    return scrub_all(e)


def redact_summary(s: dict) -> dict:
    s = json.loads(json.dumps(s))
    e = s.get("evomas") or s.get("vote") or {}
    for layer in e.get("layers") or []:
        for r in layer.get("reports") or []:
            if isinstance(r.get("report"), str):
                r["report"] = ph(r["report"])
    for r in e.get("reports") or []:  # a vote from before peer review
        if isinstance(r.get("report"), str):
            r["report"] = ph(r["report"])
    apply = (e.get("aggregator") or {}).get("apply") or {}
    if isinstance(apply.get("output"), str):
        apply["output"] = ph(apply["output"])
    return scrub_all(s)


def write_json(path: Path, data, indent: int | None = 4) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=indent, ensure_ascii=False) + "\n")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows))


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# ---------- real jobs ----------


def copy_trial(src: Path, dst: Path) -> None:
    for rel in TRIAL_FILES:
        f = src / rel
        if not f.is_file():
            continue
        if rel.endswith(".jsonl"):
            write_jsonl(dst / rel, [scrub_all(r) for r in read_jsonl(f)])
        elif rel == "agent/decorum/summary.json":
            write_json(dst / rel, redact_summary(json.loads(f.read_text())), indent=2)
        else:
            write_json(dst / rel, scrub_all(json.loads(f.read_text())))
    for sf in sorted((src / "agent" / "decorum" / "sessions").glob("*/*.jsonl")):
        out = dst / "agent" / "decorum" / "sessions" / sf.parent.name / sf.name
        write_jsonl(out, [redact_session_entry(e) for e in read_jsonl(sf)])


def build_real(jobs: Path) -> None:
    for job, trials in REAL.items():
        src, dst = jobs / job, JOBS / job
        if dst.exists():
            shutil.rmtree(dst)
        for t in trials:
            copy_trial(src / t, dst / t)
        kept_tasks = {json.loads((src / t / "config.json").read_text())["task"]["path"].rsplit("/", 1)[-1] for t in trials}
        for name in JOB_FILES:
            if (src / name).is_file():
                data = json.loads((src / name).read_text())
                if name == "config.json":
                    for ds in data.get("datasets") or []:
                        ds["task_names"] = [n for n in ds.get("task_names") or [] if n in kept_tasks]
                if name == "result.json" and "n_total_trials" in data:
                    data["n_total_trials"] = len(trials)
                write_json(dst / name, scrub_all(data))
        attempts = src / ".attempts"
        if attempts.is_dir():
            for log in sorted(attempts.glob("*.jsonl")):
                rows = [r for r in read_jsonl(log) if r.get("task") in kept_tasks]
                write_jsonl(dst / ".attempts" / log.name, [scrub_all(r) for r in rows])
            for earlier in sorted(p for p in attempts.iterdir() if p.is_dir()):
                task = json.loads((earlier / "config.json").read_text())["task"]["path"].rsplit("/", 1)[-1]
                if task in kept_tasks:
                    copy_trial(earlier, dst / ".attempts" / earlier.name)
    insert_compaction(*COMPACTION_TRIAL)
    shutil.rmtree(JOBS / FAILED_TRIAL[0] / FAILED_TRIAL[1] / "regrade")
    (FIXTURES / "datasets").mkdir(parents=True, exist_ok=True)
    shutil.copy(BASE_FORUM / "tasks" / "datasets" / f"{REAL_DATASET}.json", FIXTURES / "datasets" / f"{REAL_DATASET}.json")


def insert_compaction(job: str, trial: str, agent: str) -> None:
    """One compaction, as pi writes it, after the middle assistant message of the agent's session, and the runtime's
    accounting of it in summary.json."""
    dec = JOBS / job / trial / "agent" / "decorum"
    [sf] = sorted((dec / "sessions" / agent).glob("*.jsonl"))
    rows = read_jsonl(sf)
    assistants = [i for i, e in enumerate(rows) if e.get("type") == "message" and (e.get("message") or {}).get("role") == "assistant"]
    at = assistants[len(assistants) // 2]
    prev, nxt = rows[at], rows[at + 1]
    u = prev["message"]["usage"]
    tokens_before = u["input"] + u["cacheRead"] + u["output"]
    rate_in = u["cost"]["input"] / u["input"] if u["input"] else 0.0
    rate_out = u["cost"]["output"] / u["output"] if u["output"] else 0.0
    cu_in, cu_out = tokens_before, 1200
    cost = {"input": cu_in * rate_in, "output": cu_out * rate_out, "cacheRead": 0, "cacheWrite": 0}
    cost["total"] = cost["input"] + cost["output"]
    kept = rows[assistants[max(0, len(assistants) // 2 - 1)]]  # the summary keeps the last exchange before it
    entry = {
        "type": "compaction",
        "id": "c0ffee01",  # an id of pi's shape (8 hex digits), unlike any other in the file
        "parentId": prev["id"],
        "timestamp": prev["timestamp"],
        "summary": ph("x" * 2400),
        "firstKeptEntryId": kept["id"],
        "tokensBefore": tokens_before,
        "usage": {"input": cu_in, "output": cu_out, "cacheRead": 0, "cacheWrite": 0, "totalTokens": cu_in + cu_out, "cost": cost},
    }
    nxt["parentId"] = entry["id"]
    rows.insert(at + 1, entry)
    write_jsonl(sf, rows)
    s = json.loads((dec / "summary.json").read_text())
    [a] = [a for a in s["agents"] if a["name"] == agent]
    a["usage"]["input"] += cu_in
    a["usage"]["output"] += cu_out
    a["usage"]["costUsd"] += cost["total"]
    a["usage"]["llmCalls"] += 1
    a["usage"]["compactions"] += 1
    s["tokens"]["input"] += cu_in
    s["tokens"]["output"] += cu_out
    s["cost_usd"] += cost["total"]
    s["llm_calls"] += 1
    write_json(dec / "summary.json", s, indent=2)


# ---------- scripted trials ----------

SCRIPTED = {  # mode -> (Pier agent, workers per layer, trial folder)
    "forum": ("decorum_pier:DecorumForum", None, "smoke-task__Fo7rumA"),
    "single": ("decorum_pier:DecorumSingle", None, "smoke-task__S1nglEA"),
    "vote": ("decorum_pier:DecorumVote", 3, "smoke-task__V0teAAA"),
    "peer-review": ("decorum_pier:DecorumPeerReview", 2, "smoke-task__PeerRvA"),
}
SMOKE_TASK = "smoke-task"
SMOKE_DATASET = "legacy-smoke"
INSTRUCTION = "Write smoke files.\n"
MODEL = "moonshotai/kimi-k2.7-code"


def content_hash(benchmark: str, tasks: list[str]) -> str:  # scripts/datasets.py
    return hashlib.sha256("\n".join([benchmark, *tasks]).encode()).hexdigest()[:12]


def run_scripted(mode: str, workers: int | None, scratch: Path) -> Path:
    # From M4 (W4.14) v000-base0 is gone and forum mode writes trace schema 2: rebuilding reproduces the comparison
    # modes' legacy fixtures, but a forum run is now a schema 2 trial, not the frozen schema 1 fixture.
    repo, work, out = scratch / mode / "repo", scratch / mode / "work", scratch / mode / "out"
    repo.mkdir(parents=True)
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    g("init", "-q", "-b", "main")
    (repo / "README.md").write_text("base\n")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    (scratch / "instruction.md").write_text(INSTRUCTION)
    args = ["node", str(RUNTIME / "src" / "main.ts"), "run", "--instruction-file", str(scratch / "instruction.md"),
            "--repo", str(repo), "--out", str(out), "--mode", mode, "--version-dir", str(RUNTIME.parent / "versions" / "v000-base"),
            "--authority-thinking", "high", "--worker-thinking", "high", "--work-dir", str(work),
            "--commit-policy", "leave", "--faux", "smoke"]  # fmt: skip
    if workers:
        args += ["--instance-id", SMOKE_TASK, "--workers", str(workers)]
    env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET", k)} | {"PI_TELEMETRY": "0"}
    subprocess.run(args, check=True, capture_output=True, env=env)
    rewrites = []
    for p, to in ((repo, "/app"), (work, "/tmp/decorum-work"), (scratch / "instruction.md", "/installed-agent/decorum/instruction.md"),
                  (BASE_FORUM / "rulebooks" / "base-0.yaml", "/installed-agent/decorum/rulebook.yaml")):
        rewrites += [(str(p.resolve()), to), (str(p), to)]
    for f in sorted(out.rglob("*")):
        if f.is_file():
            text = f.read_text()
            for a, b in rewrites:
                text = text.replace(a, b)
            f.write_text(scrub(text))
    return out


def context_metadata(summary: dict) -> dict:
    """What the Pier adapter records in result.json (decorum_pier.agent._context_metadata), for a dataset-less run."""
    e = summary.get("evomas")
    evomas = None
    if e:
        reports = [r for layer in e.get("layers") or [] for r in layer.get("reports") or []]
        coders = [r for layer in e.get("layers") or [] if layer.get("kind") == "coder" for r in layer.get("reports") or []]
        agg = e.get("aggregator") or {}
        evomas = {"topology": e.get("topology", "vote"), "agents_per_layer": e.get("agents_per_layer"),
                  "patches": sum(1 for r in coders if r.get("ok")), "reports": len(reports),
                  "applied": bool((agg.get("apply") or {}).get("applied")), "same_as": agg.get("same_as")}  # fmt: skip
    return {
        "mode": summary.get("mode"),
        "rulebook": (summary.get("rulebook") or {}).get("name"),
        "end_reason": summary.get("end_reason"),
        "auto_committed": summary.get("auto_committed"),
        "workers": sum(1 for a in summary.get("agents", []) if a.get("role") not in (None, "authority", "aggregator")),
        "forum": summary.get("forum"),
        "refusals": len(summary.get("refusals", [])),
        "evomas": evomas,
    }


def build_scripted() -> None:
    ds_ref = f"{SMOKE_DATASET}@{content_hash('deepswe', [SMOKE_TASK])}"
    task_dir = FIXTURES / "tasks" / SMOKE_TASK
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "task.toml").write_text(
        'display_title = "Write the smoke files"\ndisplay_description = "Each agent writes and commits its own smoke file."\n'
        'language = "markdown"\nrepository_url = "https://github.com/example/smoke"\n\n[agent]\ntimeout_sec = 3000.0\n'
    )
    (task_dir / "instruction.md").write_text(INSTRUCTION)
    write_json(FIXTURES / "datasets" / f"{SMOKE_DATASET}.json", {
        "name": "Legacy smoke", "benchmark": "deepswe", "description": "The scripted trials of the legacy reader fixtures.",
        "how": "build_fixtures.py", "created_at": "2026-11-30T00:00:00+00:00", "tasks": [SMOKE_TASK]}, indent=2)  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="decorum-legacy-") as tmp:
        for mode, (agent_path, workers, trial_name) in SCRIPTED.items():
            out = run_scripted(mode, workers, Path(tmp))
            job = JOBS / f"faux-smoke-{mode}"
            if job.exists():
                shutil.rmtree(job)
            trial = job / trial_name
            shutil.copytree(out, trial / "agent" / "decorum")
            (trial / "agent" / "decorum" / "runtime.log").unlink()
            s = json.loads((trial / "agent" / "decorum" / "summary.json").read_text())
            kwargs = {"rulebook": "base-0", "authority_thinking": "high", "commit": False, "wall_clock_sec": 2880, "faux": "smoke", "dataset": ds_ref}
            if mode != "single":
                kwargs |= {"worker_model": MODEL, "worker_thinking": "high"}
            if workers:
                kwargs["workers"] = workers
            agent = {"name": None, "import_path": agent_path, "model_name": MODEL, "override_timeout_sec": None,
                     "override_setup_timeout_sec": None, "max_timeout_sec": None, "kwargs": kwargs, "env": {}}  # fmt: skip
            job_id = f"00000000-0000-4000-8000-00000000000{list(SCRIPTED).index(mode) + 1}"
            env = {"type": "docker", "import_path": None, "force_build": False, "delete": True, "mounts": None, "env": {}, "kwargs": {}}
            write_json(job / "config.json", {
                "job_name": job.name, "jobs_dir": "/redacted/decorum/base_forum/jobs", "n_attempts": 1, "timeout_multiplier": 1.0,
                "debug": False, "n_concurrent_trials": 1, "quiet": False, "retry": {"max_retries": 0}, "environment": env,
                "verifier": {"override_timeout_sec": None, "max_timeout_sec": None, "env": {}, "disable": False}, "metrics": [],
                "agents": [agent], "datasets": [{"path": "tasks", "name": None, "version": None, "ref": None, "task_names": [SMOKE_TASK]}],
                "tasks": [], "artifacts": []})  # fmt: skip
            task_cfg = {"path": f"tasks/{SMOKE_TASK}", "git_url": None, "git_commit_id": None, "name": None, "ref": None,
                        "overwrite": False, "download_dir": None, "source": "tasks"}  # fmt: skip
            trial_cfg = {"task": task_cfg, "trial_name": trial_name, "trials_dir": f"/redacted/decorum/base_forum/jobs/{job.name}",
                         "timeout_multiplier": 1.0, "agent": agent, "environment": env,
                         "verifier": {"override_timeout_sec": None, "max_timeout_sec": None, "env": {}, "disable": False},
                         "artifacts": [], "job_id": job_id}  # fmt: skip
            write_json(trial / "config.json", trial_cfg)
            started, ended = s["started_at"].replace("Z", "+00:00"), s["ended_at"].replace("Z", "+00:00")
            t = lambda iso: iso.replace("+00:00", "Z")  # noqa: E731
            write_json(trial / "result.json", {
                "id": f"10000000-0000-4000-8000-00000000000{list(SCRIPTED).index(mode) + 1}", "task_name": f"tasks/{SMOKE_TASK}",
                "trial_name": trial_name, "trial_uri": f"file:///redacted/decorum/base_forum/jobs/{job.name}/{trial_name}",
                "task_id": {"path": f"tasks/{SMOKE_TASK}"}, "source": "tasks", "task_checksum": "0" * 64, "config": trial_cfg,
                "agent_info": {"name": {"forum": "decorum-forum", "single": "decorum-single", "vote": "decorum-vote", "peer-review": "decorum-peer-review"}[mode],
                               "version": s.get("decorum_version"), "model_info": {"name": MODEL.split("/")[1], "provider": MODEL.split("/")[0]}},
                "agent_result": {"n_input_tokens": s["tokens"]["input"] + s["tokens"]["cache_read"], "n_cache_tokens": s["tokens"]["cache_read"],
                                 "n_output_tokens": s["tokens"]["output"], "cost_usd": s["cost_usd"], "summarization_count": None,
                                 "n_agent_steps": s["llm_calls"], "rollout_details": None,
                                 "metadata": {"decorum": {**context_metadata(s), "dataset": ds_ref}}},
                "verifier_result": {"rewards": {"reward": 1.0}}, "exception_info": None,
                "started_at": t(started), "finished_at": t(ended),
                "agent_execution": {"started_at": t(started), "finished_at": t(ended)},
                "verifier": {"started_at": t(ended), "finished_at": t(ended)}, "n_agent_steps": s["llm_calls"], "step_results": None})  # fmt: skip
            local = lambda iso: iso.replace("+00:00", "").replace("Z", "")  # noqa: E731  Pier's job times: local, no zone
            write_json(job / "result.json", {
                "id": job_id, "started_at": local(started), "updated_at": local(ended), "finished_at": local(ended), "n_total_trials": 1,
                "stats": {"n_completed_trials": 1, "n_errored_trials": 0, "n_running_trials": 0, "n_pending_trials": 0,
                          "n_cancelled_trials": 0, "n_retries": 0, "cost_usd": s["cost_usd"]}})  # fmt: skip


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["scripted", "real", "all"])
    ap.add_argument("--jobs", type=Path, default=BASE_FORUM / "jobs", help="where the real jobs are (git-ignored)")
    a = ap.parse_args()
    if a.what in ("scripted", "all"):
        build_scripted()
    if a.what in ("real", "all"):
        build_real(a.jobs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
