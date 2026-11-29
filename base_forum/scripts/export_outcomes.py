#!/usr/bin/env python3
"""Export completed runs and their recorded evidence without modifying source jobs.

Standard library only, Python 3.11+. The copied script can verify a shared bundle:
  python tools/export_outcomes.py --verify /path/to/export
"""
from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import html
import io
import json
import math
import os
import re
import shlex
import shutil
import sys
import tomllib
import uuid
import zipfile
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
MODES = {"forum": "forum", "majority voting": "vote", "peer review": "peer-review"}
OMIT_NAMES = {".env", ".DS_Store", "coordinator.lock"}
ACCOUNT = re.compile(r"\borg-[A-Za-z0-9_-]{8,}|\bproj-[A-Za-z0-9_-]{8,}|<ak-[A-Za-z0-9_-]{8,}>?")
KEYLIKE = re.compile(r"\bsk-[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{20,}|\bAKIA[A-Z0-9]{16}\b")


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def tree_hash(path):
    digest = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        if p.is_file():
            digest.update(str(p.relative_to(path)).encode() + b"\0" + p.read_bytes())
    return digest.hexdigest()


def table_csv(path, rows):
    if not rows:
        return
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    for row in rows:
        writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in row.items()})
    path.write_text(stream.getvalue())


def secret_values(env_file=None):
    values = dict(os.environ)
    if env_file and env_file.exists():
        for line in env_file.read_text().splitlines():
            match = re.match(r"(?:export\s+)?([A-Za-z_][A-Za-z_0-9]*)=(.*)", line.strip())
            if match:
                values.setdefault(match[1], match[2].strip().strip("\"'"))
    return [v for k, v in values.items() if (k.endswith("_KEY") or k.endswith("_TOKEN")) and len(v) >= 12]


class Redactor:
    def __init__(self, secrets=(), root=ROOT):
        self.secrets = sorted(set(secrets), key=len, reverse=True)
        self.root = str(root.resolve())
        self.home = str(Path.home())

    def clean(self, text):
        counts = Counter()
        for value in self.secrets:
            if value in text:
                counts["known_credential"] += text.count(value)
                text = text.replace(value, "<REDACTED_CREDENTIAL>")
        def substitute(pattern, replacement, kind, value):
            def sub(m):
                counts[kind] += 1
                return replacement(m)
            return pattern.sub(sub, value)
        text = substitute(KEYLIKE, lambda _: "<REDACTED_CREDENTIAL>", "credential_pattern", text)
        text = substitute(ACCOUNT, lambda m: "<ACCOUNT:" + sha(m[0].encode())[:12] + ">", "account_identifier", text)
        text = substitute(re.compile(r"prime/[A-Za-z0-9_-]{12,}/"), lambda _: "prime/<WORKSPACE>/", "prime_workspace", text)
        for value, replacement in [(self.root, "<WORKSPACE>"), (self.home, "<USER_HOME>")]:
            if value and value != "/" and value in text:
                counts["machine_path"] += text.count(value)
                text = text.replace(value, replacement)
        text = substitute(re.compile(r"/Users/[^/\s\"']+/"), lambda _: "<USER_HOME>/", "machine_path", text)
        return text, dict(counts)

    def obj(self, value):
        return json.loads(self.clean(json.dumps(value, ensure_ascii=False))[0])


def effective_grade(trial):
    for path in [trial / "regrade/reward.json", trial / "verifier/reward.json"]:
        if path.exists() and "reward" in (grade := read(path)):
            return grade, path.relative_to(trial).as_posix()
    result = read(trial / "result.json")
    rewards = (result.get("verifier_result") or {}).get("rewards") or {}
    if "reward" in rewards:
        return {"reward": rewards["reward"]}, "result.json"
    raise ValueError(f"Unresolved grade: {trial.name}; reconcile it before exporting a final run")


def text_content(message):
    content = message.get("content", [])
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")


def required_checks(task, evidence, grade_source):
    config = read(task / "tests/config.json")
    directory = evidence / Path(grade_source).parent
    output = read(directory / "output.json") if (directory / "output.json").exists() else {"tests": []}
    results = {}
    for result in output["tests"]:
        name = result["name"]
        if name in results and results[name]["status"] != result["status"]:
            raise ValueError(f"Conflicting test results for {name}")
        results[name] = result
    rows = []
    for group in ["fail_to_pass", "pass_to_pass"]:
        names = config[group]
        names = ast.literal_eval(names) if isinstance(names, str) else names
        for name in sorted(set(names)):
            result = results.get(name)
            rows.append({"group": group, "name": name, "status": result["status"] if result else "MISSING",
                         "executed": result.get("executed") if result else False})
    return rows


def clean_patch(answer):
    """Derive the archived runtime's text cleaning; verify bytes against its summary."""
    content = answer.strip()
    fenced = re.search(r"```diff\s*\n([\s\S]*?)\n```", content)
    plain = re.search(r"```\s*\n([\s\S]*?)\n```", content)
    if fenced:
        content = fenced[1].strip()
    elif plain and plain[1].strip().startswith("diff "):
        content = plain[1].strip()
    blocks, current, header = [], [], ""
    excluded = [".sweagent_output/", ".traj", "_helpers", "Subproject commit"]
    for line in content.split("\n"):
        if line.startswith("diff "):
            if current and not any(x in header for x in excluded):
                blocks.append("\n".join(current))
            current, header = [line], line
        elif current:
            current.append(line)
    if current and not any(x in header for x in excluded):
        blocks.append("\n".join(current))
    if not blocks:
        return content.strip() if content.strip().startswith("diff ") else ""
    lines = "\n".join(blocks).strip().split("\n")
    last = len(lines) - 1
    prefixes = ("diff ", "---", "+++", "@@", "+", "-", " ", "index ", "new file", "deleted file", "Binary files", "\\")
    for i in range(len(lines) - 1, -1, -1):
        line, stripped = lines[i], lines[i].strip()
        if stripped == "```":
            last = i - 1
            continue
        if not stripped:
            continue
        if not (line.startswith(prefixes) or stripped.startswith(tuple(x for x in prefixes if x != " "))):
            last = i - 1
            continue
        last = i
        break
    result = "\n".join(lines[:last + 1]).strip()
    return result + "\n" if result and not result.endswith("\n") else result


def page(title, body):
    return '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>' + html.escape(title) + '</title><style>body{font:16px/1.5 system-ui;max-width:1200px;margin:36px auto;padding:0 20px;color:#172334}table{border-collapse:collapse;width:100%}td,th{padding:9px;border-bottom:1px solid #ddd;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f6f8;padding:12px}details{border-top:1px solid #ddd;padding:8px 0}summary{cursor:pointer}a{color:#215ca5}small{color:#596474}input{padding:10px;width:95%;margin:12px 0}.pass{color:#157443}.fail{color:#a33}</style><h1>' + html.escape(title) + '</h1>' + body + '</html>'


class Exporter:
    def __init__(self, output, redactor=None, root=ROOT):
        self.output, self.root = Path(output), Path(root).resolve()
        self.redactor = redactor or Redactor(root=self.root)
        self.sources, self.omissions = [], []
        self.runs = {}
        self.catalog = {}
        cat = self.root / "base_forum/tasks/catalog/swebenchpro.json"
        if cat.exists():
            self.catalog = {x["id"]: x for x in read(cat)["tasks"]}

    def source_name(self, path):
        try:
            return str(path.resolve().relative_to(self.root))
        except ValueError:
            return path.parent.name + "/" + path.name

    def copy_file(self, src, dest):
        if src.is_symlink():
            raise ValueError("Required source artifact is a symbolic link")
        raw = src.read_bytes()
        text, counts = self.redactor.clean(raw.decode("utf-8"))
        if src.suffix in (".patch", ".diff") and counts:
            raise ValueError(f"Patch requires redaction; refusing to silently alter replayable evidence: {src.name}")
        data = text.encode("utf-8")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        self.sources.append({"source": self.source_name(src), "source_sha256": sha(raw), "export": dest.relative_to(self.output).as_posix(),
                             "export_sha256": sha(data), "redactions": counts})

    def copy_tree(self, src, dest, omit_solutions=False):
        for p in sorted(src.rglob("*")):
            if not p.is_file() and not p.is_symlink():
                continue
            relative = p.relative_to(src)
            reason = "symbolic link" if p.is_symlink() else "operational or credential file" if p.name in OMIT_NAMES or p.suffix in (".lock", ".pyc") else "reference solution, not agent output" if omit_solutions and "solution" in relative.parts else None
            if reason:
                self.omissions.append({"source": self.source_name(p), "reason": reason})
            else:
                self.copy_file(p, dest / relative)

    def image_sources(self, jobs):
        records = []
        cache = jobs[0].parent / ".prime-images.json"
        if cache.exists():
            records.extend(read(cache).values())
        for job in jobs:
            p = job / "image-evictions.jsonl"
            if p.exists():
                records.extend(json.loads(line) for line in p.read_text().splitlines() if line.strip())
        return {r["image"]: r["source"] for r in records if r.get("image") and r.get("source")}

    def trajectories(self, trial, target, summary, label, task_id):
        timeline, agents, tools = [], [], []
        total_rate_errors = 0
        for agent in summary["agents"]:
            name = agent["name"]
            expected = trial / "agent/decorum" / agent["session_file"]
            if not expected.exists():
                raise ValueError(f"Missing session: {trial.name}/{name}")
            files = sorted(expected.parent.glob("*.jsonl"))
            prompts, answers, counts, calls, results = [], [], Counter(), {}, []
            per_agent_rates = 0
            recorded_usage = Counter()
            for f in files:
                for line_no, line in enumerate(f.read_text().splitlines(), 1):
                    event = json.loads(line)
                    message = event.get("message", {})
                    role = message.get("role")
                    counts[event.get("type", "unknown")] += 1
                    if role:
                        counts["role:" + role] += 1
                    text = text_content(message)
                    if role == "user" and text:
                        prompts.append(text)
                    if role == "assistant":
                        usage = message.get("usage") or {}
                        for key in ["input", "output", "cacheRead", "cacheWrite"]:
                            recorded_usage[key] += usage.get(key, 0)
                        recorded_usage["costUsd"] += (usage.get("cost") or {}).get("total", 0)
                        if text:
                            answers.append(text.strip())
                        err = message.get("errorMessage", "")
                        if "429" in err or "rate_limit_reached_error" in err:
                            per_agent_rates += 1
                        for item in message.get("content", []):
                            if isinstance(item, dict) and item.get("type") == "toolCall":
                                calls[item["id"]] = {"tool": item["name"], "arguments": item.get("arguments"), "timestamp": event.get("timestamp")}
                    if role == "toolResult":
                        call = calls.get(message.get("toolCallId"), {})
                        results.append({"topology": label, "task_id": task_id, "agent": name, "tool_call_id": message.get("toolCallId"),
                                        "tool": message.get("toolName") or call.get("tool"), "started_at": call.get("timestamp"),
                                        "finished_at": event.get("timestamp"), "is_error": bool(message.get("isError")),
                                        "call_found": bool(call), "source_line": line_no, "source_file": str(f.relative_to(trial))})
                    timeline.append({"timestamp": event.get("timestamp") or message.get("timestamp"), "agent": name, "agent_role": agent["role"],
                                     "source_file": "evidence/" + str(f.relative_to(trial)), "source_line": line_no, "record": event})
            total_rate_errors += per_agent_rates
            if agent["usage"]["compactions"] != 0:
                raise ValueError("Compaction usage needs an explicit accounting policy before final export")
            if counts["role:assistant"] != agent["usage"]["llmCalls"] or any(recorded_usage[k] != agent["usage"][k] for k in ["input", "output", "cacheRead", "cacheWrite"]) or not math.isclose(recorded_usage["costUsd"], agent["usage"]["costUsd"], abs_tol=1e-6):
                raise ValueError(f"Recorded trajectory usage disagrees with agent summary: {trial.name}/{name}")
            objectives = target / "objectives"
            objectives.mkdir(exist_ok=True)
            objective = {"agent": name, "role": agent["role"], "assignment": agent.get("assignment"),
                         "initial_recorded_prompt": prompts[0] if prompts else None, "recorded_user_messages": len(prompts)}
            dump(objectives / (name + ".json"), self.redactor.obj(objective))
            markdown = f"# {name}: {agent['role']}\n\n## Recorded objective\n\n" + (prompts[0] if prompts else "No user prompt was recorded.")
            if agent.get("assignment"):
                markdown += "\n\n## Assignment and agent-reported finish evidence\n\n```json\n" + json.dumps(agent["assignment"], ensure_ascii=False, indent=2) + "\n```\n"
            markdown += "\n\n## Last recorded textual response (agent claim, not a verifier result)\n\n" + (answers[-1] if answers else "No textual answer was recorded.") + "\n"
            (objectives / (name + ".md")).write_text(self.redactor.clean(markdown)[0])
            agents.append(self.redactor.obj({"topology": label, "task_id": task_id, **agent, "recorded_entry_counts": dict(counts),
                                            "recorded_429_responses": per_agent_rates, "objective_file": "objectives/" + name + ".json",
                                            "session_files": ["evidence/" + str(f.relative_to(trial)) for f in files]}))
            tools.extend(results)
            if name == "aggregator":
                answer = answers[-1] if answers else ""
                e = summary["evomas"]["aggregator"]
                if len(answer.encode("utf-16-le")) // 2 != e["answer_chars"]:
                    raise ValueError(f"Aggregator answer reconstruction mismatch: {trial.name}")
                (target / "patches/aggregator-answer.txt").write_text(self.redactor.clean(answer)[0])
                proposed = clean_patch(answer)
                if len(proposed.encode()) != e["patch_bytes"]:
                    raise ValueError(f"Aggregator cleaned patch reconstruction mismatch: {trial.name}")
                cleaned, substitutions = self.redactor.clean(proposed)
                if substitutions:
                    raise ValueError("Derived aggregator patch needs review before sharing")
                (target / "patches/aggregator-proposed.patch").write_text(cleaned)
        for event in (trial / "agent/decorum/forum.jsonl").read_text().splitlines():
            record = json.loads(event)
            timeline.append({"timestamp": record.get("at"), "agent": "coordination", "agent_role": "coordination",
                             "source_file": "evidence/agent/decorum/forum.jsonl", "source_sequence": record.get("seq"), "record": record})
        timeline.sort(key=lambda e: (e.get("timestamp") or "", e["agent"], e.get("source_file", ""), e.get("source_line", e.get("source_sequence", 0))))
        timeline = self.redactor.obj(timeline)
        traces = target / "trajectories"
        traces.mkdir()
        with (traces / "timeline.jsonl").open("w") as f:
            for event in timeline:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        dump(traces / "agents.json", agents)
        table_csv(traces / "tools.csv", tools)
        body = '<p><a href="../index.html">Task outcome</a> · <a href="timeline.jsonl">Structured timeline</a> · <a href="agents.json">Agent metadata</a></p><p>Recorded prompts, responses, provider-returned thinking, tool calls/results and coordination. Thinking is collapsed with the other record details. This is not a wire-level provider request capture. Concurrent timestamps do not establish causality; original entry IDs and source ordering are preserved.</p><input id="q" placeholder="Filter by agent, role, tool or text" aria-label="Filter trajectory">'
        for event in timeline:
            record = event["record"]
            message = record.get("message", {})
            description = message.get("role") or record.get("kind") or record.get("type")
            body += '<details class="evt"><summary>' + html.escape(f"{event.get('timestamp') or ''} · {event['agent']} · {description}") + '</summary><pre>' + html.escape(json.dumps(event, ensure_ascii=False, indent=2)) + '</pre></details>'
        body += '<script>document.getElementById("q").oninput=e=>{let q=e.target.value.toLowerCase();document.querySelectorAll(".evt").forEach(x=>x.hidden=!x.textContent.toLowerCase().includes(q));};</script>'
        (traces / "index.html").write_text(page(task_id + " — recorded trajectory", body))
        return agents, self.redactor.obj(tools), total_rate_errors, len(timeline)

    def task(self, label, trial, task, target, cfg, images):
        target.mkdir(parents=True)
        self.copy_tree(trial, target / "evidence")
        self.copy_tree(task, target / "task", omit_solutions=True)
        (target / "patches").mkdir()
        self.copy_file(trial / "model.patch", target / "patches/submitted.patch")
        summary, state, original = read(trial / "agent/decorum/summary.json"), read(trial / "prime.json"), read(trial / "result.json")
        if tree_hash(task) != state["task_sha256"] or sha((trial / "model.patch").read_bytes()) != state["patch_sha256"]:
            raise ValueError(f"Task or submitted patch drifted: {trial.name}")
        grade, grade_source = effective_grade(trial)
        provenance_path = trial / Path(grade_source).parent / "provenance.json"
        recovery = read(provenance_path) if provenance_path.exists() else {}
        classification = grade.get("classification") or recovery.get("classification")
        review_file = trial.parent / "failure-classifications.json"
        review = read(review_file).get("classifications", {}).get(trial.name, {}) if review_file.exists() else {}
        if review:
            evidence = (trial.parent / review["source"]).resolve()
            if not evidence.is_relative_to(trial.parent.resolve()) or sha(evidence.read_bytes()) != review["source_sha256"]:
                raise ValueError("Reviewed failure evidence changed")
            classification = classification or review["classification"]
        if grade["reward"] not in (0, 1):
            raise ValueError("Only resolved binary benchmark grades can be exported as final")
        checks = required_checks(task, trial, grade_source)
        if grade["reward"] == 1 and any(c["status"] != "PASSED" for c in checks):
            raise ValueError(f"Pass lacks required evidence: {trial.name}")
        info = self.catalog.get(task.name, {})
        instruction = (task / "instruction.md").read_text()
        title = info.get("title") or next((l.lstrip("# ").removeprefix("Title:").strip() for l in instruction.splitlines() if l.startswith("#")), task.name)
        agents, tools, rate_count, entries = self.trajectories(trial, target, summary, label, task.name)
        evomas = summary.get("evomas") or {}
        aggregator = evomas.get("aggregator") or {}
        reports = []
        for layer in evomas.get("layers", []):
            for report in layer["reports"]:
                reports.append(report)
                ext = ".patch" if report.get("ok") else ".txt"
                content = report.get("report", "")
                clean, changes = self.redactor.clean(content)
                if ext == ".patch" and changes:
                    raise ValueError("Worker proposal needs review before sharing")
                (target / "patches" / (report["agent"] + ext)).write_text(clean)
        dump(target / "patches/provenance.json", self.redactor.obj({
            "submitted.patch": {"source": "evidence/model.patch", "sha256": state["patch_sha256"], "derived": False, "description": "Actual final working-tree patch captured for verification; may be empty or contain only runtime files."},
            "worker_reports": {"derived": True, "source": "evidence/agent/decorum/summary.json", "records": reports},
            "aggregator": {"derived": True, "source": "recorded aggregator session; last textual assistant response, using archived runtime cleaning", "recorded_metadata": aggregator},
            "limitations": "The normal collector did not synchronize standalone VM .patch/.md files. Any separately recovered originals are retained under evidence/. Derived proposals are not fresh agent attempts. Forum has a shared working tree; individual final worker patches are not available as separate complete snapshots."}))
        if grade["reward"] == 1:
            category, reason = "passed", "The effective verifier evidence satisfies every required benchmark check."
        elif classification:
            category, reason = classification, grade.get("reason") or recovery.get("reason") or review.get("reason") or recovery.get("method") or "See the explicit recovery provenance for the confirmed solution failure."
        elif (aggregator.get("apply") or {}).get("applied") is False:
            category, reason = "invalid_aggregator_submission", "The aggregator returned a patch that could not be applied. This is a submission failure, not evidence that an applied worker solution failed assertions."
        elif aggregator and not aggregator.get("answer_chars"):
            category, reason = "no_final_submission", "The topology produced no final aggregator answer before it ended; inspect the deadline and provider error evidence."
        else:
            category, reason = "required_checks_not_satisfied", "The actual submitted solution did not satisfy every required check. Inspect failed, blocked and missing checks separately."
        counts = dict(Counter(c["status"] for c in checks))
        changed_files = []
        for line in (trial / "model.patch").read_text().splitlines():
            if line.startswith("diff --git "):
                header = shlex.split(line)
                if len(header) == 4:
                    changed_files.append(header[3].removeprefix("b/"))
        original_reward = (original.get("verifier_result") or {}).get("rewards", {}).get("reward")
        tc = tomllib.loads((task / "task.toml").read_text())
        result = self.redactor.obj({"schema_version": 1, "task_id": task.name, "title": title, "topology": label, "run_id": trial.parent.name,
            "trial_id": trial.name, "repository": info.get("repo"), "catalog_metadata": info, "status": "passed" if grade["reward"] == 1 else "did_not_pass",
            "reward": grade["reward"], "failure_category": category, "explanation": reason, "grade_source": "evidence/" + grade_source,
            "effective_grade": grade, "original_reward": original_reward, "original_exception": original.get("exception_info"),
            "originals_preserved": True, "end_reason": summary["end_reason"], "agent_process_exit_code": state["jobs"]["agent"].get("exit_code"),
            "objectives": "task/instruction.md; objectives/<agent>.json and .md", "actual_agent_count": len(agents),
            "actual_agent_roles": dict(Counter(a["role"] for a in agents)), "agent_execution": original.get("agent_execution"),
            "started_at": original.get("started_at"), "finished_at": original.get("finished_at"), "agent_duration_sec": summary["duration_sec"],
            "model_cost_usd": summary["cost_usd"], "prime_infrastructure_cost_usd": None, "tokens": summary["tokens"],
            "llm_calls": summary["llm_calls"], "tool_result_count": len(tools), "recorded_429_responses": rate_count, "recorded_timeline_entries": entries,
            "checks": {"required_total": len(checks), "status_counts": counts, "details_file": "checks.json", "blocked_required_checks": grade.get("blocked_required_checks", review.get("required_checks_blocked", 0)),
                       "note": "MISSING is not an executed assertion failure; ERROR/executed=false marks a blocked check. PASSED includes benchmark-accepted XFAIL statuses when the bundled parser treats them that way."},
            "aggregator": aggregator or None, "task_snapshot_sha256": state["task_sha256"], "submitted_patch_sha256": state["patch_sha256"],
            "runtime_snapshot_sha256": cfg["runtime_sha256"], "base_sha": state.get("base_sha"), "base_image_source": images.get(state.get("image")),
            "submitted_changed_files": changed_files,
            "task_environment": tc.get("environment"), "agent_timeout_sec": tc.get("agent", {}).get("timeout_sec"),
            "verifier_timeout_sec": tc.get("verifier", {}).get("timeout_sec"), "new_agent_attempts_during_export": 0})
        if review:
            result["failure_review"] = self.redactor.obj(review)
        dump(target / "outcome.json", result)
        dump(target / "checks.json", self.redactor.obj(checks))
        failed = [c for c in checks if c["status"] != "PASSED"]
        sections = [f"# {title}", "", f"Task: `{task.name}`", "", f"**Outcome: {result['status']}** · {category}", "", reason, "",
                    f"Grade source: `{result['grade_source']}`. Original reward: `{original_reward}`; original errors remain in `evidence/result.json`.", "",
                    "## Objective", "", "The full benchmark objective and requirements are in [task/instruction.md](task/instruction.md). Per-agent objectives and their recorded finish claims are under `objectives/`.", "",
                    "## What happened", "", f"The runtime ended with `{summary['end_reason']}` after {summary['duration_sec']:.1f} seconds. It recorded {len(agents)} agents, {len(tools)} tool results, {rate_count} HTTP 429 responses and ${summary['cost_usd']:.4f} model usage (Prime billing excluded).", "",
                    f"Required checks: {json.dumps(counts)}. Checks may be blocked or missing rather than executed; see [checks.json](checks.json).", "",
                    "The actual patch sent to evaluation is [patches/submitted.patch](patches/submitted.patch). Proposed worker/aggregator patches, when recorded, are separate and are not proof of what was applied.", "",
                    "### Files in the actual submitted diff", "", *(["- `" + name + "`" for name in changed_files] or ["The actual submitted patch is empty; no file changes were delivered for grading."]), "",
                    "## Recorded agent work", ""]
        for agent in agents:
            sections += [f"- [{agent['name']} — {agent['role']}](objectives/{agent['name']}.md): {agent['usage']['llmCalls']} model responses, ${agent['usage']['costUsd']:.4f}; {agent['recorded_429_responses']} recorded 429 responses."]
        sections += ["", "## Check evidence", "", *[f"- **{c['status']}**: `{c['name']}`" for c in failed], "", "## Evidence navigation", "",
                     "- [Readable outcome and trace links](index.html)", "- [Full recorded trajectory](trajectories/index.html)", "- [Original runtime summary](evidence/agent/decorum/summary.json)",
                     f"- [Effective grading evidence](evidence/{Path(grade_source).parent.as_posix()}/)", "- [Patch provenance](patches/provenance.json)", "",
                     "Agent finish reports are claims. The canonical reward and recorded test evidence determine the outcome. No source task, patch, grade or agent was changed during export."]
        (target / "README.md").write_text("\n".join(sections) + "\n")
        body = '<p><a href="../../index.html">Run overview</a> · <a href="README.md">Detailed task notes</a> · <a href="task/instruction.md">Task objective</a> · <a href="trajectories/index.html">Recorded trajectory</a> · <a href="outcome.json">Outcome JSON</a></p>'
        body += '<p><b>' + html.escape(result["status"]) + '</b> — ' + html.escape(reason) + '</p><p>Category: ' + html.escape(category) + ' · End: ' + html.escape(summary["end_reason"]) + '</p><h2>Agents and objectives</h2><ul>'
        for agent in agents:
            body += '<li><a href="objectives/' + quote(agent["name"]) + '.md">' + html.escape(agent["name"] + ' — ' + agent["role"]) + '</a></li>'
        body += '</ul><h2>Files in the actual submitted diff</h2><pre>' + html.escape("\n".join(changed_files) or "Empty actual submitted patch") + '</pre><h2>Required checks</h2><pre>' + html.escape(json.dumps(checks, ensure_ascii=False, indent=2)) + '</pre>'
        (target / "index.html").write_text(page(title, body))
        return result, agents, tools

    def export(self, sources):
        jobs = [p for _, p in sources]
        images = self.image_sources(jobs)
        dataset_ids, dataset_ref = None, None
        summaries, all_comparisons = [], {}
        for label, job in sources:
            config, result, dataset = read(job / "config.json"), read(job / "result.json"), read(job / "dataset.json")
            if not result.get("finished_at"):
                raise ValueError(f"Run is still active: {job.name}")
            ids = config["datasets"][0]["task_names"]
            if len(ids) != len(set(ids)) or len(ids) != result["n_total_trials"]:
                raise ValueError("Task count or uniqueness mismatch")
            mode = config["agents"][0]["import_path"].split(":")[-1]
            if mode != {"forum": "DecorumForum", "majority voting": "DecorumVote", "peer review": "DecorumPeerReview"}[label]:
                raise ValueError("Run label disagrees with its agent topology")
            ref = config["agents"][0]["kwargs"]["dataset"]
            if dataset_ids is not None and (ids != dataset_ids or ref != dataset_ref):
                raise ValueError("Runs do not use identical ordered dataset IDs and references")
            dataset_ids, dataset_ref = ids, ref
            if dataset["tasks"] != ids:
                raise ValueError("Recorded dataset disagrees with run configuration")
            if self.runs:
                first_runtime = next(iter(self.runs.values()))[0]["runtime_snapshot_sha256"]
                if config["runtime_sha256"] != first_runtime:
                    raise ValueError("Runs have different frozen runtimes; do not present them as a matched-runtime comparison")
            if tree_hash(job / ".runtime") != config["runtime_sha256"]:
                raise ValueError("Frozen runtime changed")
            group = self.output / "outcomes" / label
            group.mkdir(parents=True)
            self.copy_tree(job / ".runtime", group / "runtime")
            trials = {}
            for p in sorted(job.glob("instance_*/config.json")):
                task = Path(read(p)["task"]["path"])
                if task.name in trials:
                    raise ValueError("Multiple attempts for one task require explicit selection")
                trials[task.name] = (p.parent, task)
            if set(trials) != set(ids):
                raise ValueError("Missing or extra canonical task directories")
            for p in sorted(job.iterdir()):
                if p.name in (".runtime", ".tasks"):
                    continue
                if p.name.startswith("instance_"):
                    if p.is_dir() and not (p / "config.json").exists():
                        self.copy_tree(p, group / "run_artifacts/coordination-only" / p.name)
                    continue
                if p.is_file():
                    if p.name in OMIT_NAMES or p.suffix == ".lock":
                        self.omissions.append({"source": self.source_name(p), "reason": "operational or credential file"})
                    else:
                        self.copy_file(p, group / "run_artifacts" / p.name)
                elif p.is_dir():
                    self.copy_tree(p, group / "run_artifacts" / p.name)
            prior_report = self.root / "base_forum/analysis" / job.name / "monitoring-report.md"
            if prior_report.exists():
                self.copy_file(prior_report, group / "run_artifacts/prior-monitoring-report.txt")
            outcomes, agents, tools = [], [], []
            for task_id in ids:
                trial, task = trials[task_id]
                outcome, aa, tt = self.task(label, trial, task, group / "tasks" / task_id, config, images)
                outcomes.append(outcome)
                agents.extend(aa)
                tools.extend(tt)
                all_comparisons.setdefault(task_id, {"task_id": task_id, "title": outcome["title"], "repository": outcome["repository"]})[label] = outcome
            costs = sum(o["model_cost_usd"] for o in outcomes)
            tokens = {key: sum(o["tokens"][key] for o in outcomes) for key in outcomes[0]["tokens"]}
            if abs(costs - sum(a["usage"]["costUsd"] for a in agents)) > 1e-6:
                raise ValueError("Agent/task model costs disagree")
            for key, usage_key in [("input", "input"), ("output", "output"), ("cache_read", "cacheRead"), ("cache_write", "cacheWrite")]:
                if tokens[key] != sum(a["usage"][usage_key] for a in agents):
                    raise ValueError("Agent/task token counts disagree")
            run = self.redactor.obj({"schema_version": 1, "topology": label, "run_id": job.name, "dataset": dataset, "dataset_ref": ref,
                "planned_tasks": len(ids), "graded_tasks": len(outcomes), "passed": sum(o["reward"] == 1 for o in outcomes),
                "not_passed": sum(o["reward"] == 0 for o in outcomes), "agent_count": len(agents),
                "session_files": sum(len(a["session_files"]) for a in agents), "tool_results": len(tools), "tokens": tokens,
                "model_cost_usd": costs, "prime_infrastructure_cost_usd": None, "llm_calls": sum(o["llm_calls"] for o in outcomes),
                "recorded_429_responses": sum(o["recorded_429_responses"] for o in outcomes),
                "started_at": result["started_at"], "finished_at": result["finished_at"],
                "elapsed_sec": (datetime.fromisoformat(result["finished_at"]) - datetime.fromisoformat(result["started_at"])).total_seconds(),
                "task_concurrency": config["n_concurrent_trials"], "agent_config": config["agents"], "runtime_sha256": config["runtime_sha256"],
                "failure_categories": dict(Counter(o["failure_category"] for o in outcomes)),
                "export_has_new_agent_attempts": False, "original_result_files_preserved": True})
            diagnostics = []
            for cp in sorted(job.glob(".attempts/*/config.json")):
                diagnostic = read(cp)
                if not diagnostic.get("diagnostic_only"):
                    continue
                archived = cp.parent
                ds = read(archived / "agent/decorum/summary.json")
                diagnostics.append({"trial_id": archived.name, "task_id": Path(diagnostic["task"]["path"]).name,
                    "scored": False, "score_policy": diagnostic.get("score_policy"), "model_cost_usd": ds["cost_usd"],
                    "session_files": len(list((archived / "agent/decorum/sessions").rglob("*.jsonl"))),
                    "evidence_directory": "run_artifacts/" + archived.relative_to(job).as_posix()})
            if diagnostics:
                run["excluded_diagnostic_attempts"] = self.redactor.obj(diagnostics)
                run["excluded_diagnostic_model_cost_usd"] = sum(d["model_cost_usd"] for d in diagnostics)
            dump(group / "run.json", run)
            dump(group / "outcomes.json", outcomes)
            compact = [{k: o[k] for k in ["task_id", "title", "status", "failure_category", "grade_source", "end_reason", "actual_agent_count", "agent_duration_sec", "model_cost_usd", "llm_calls", "recorded_429_responses"]} for o in outcomes]
            table_csv(group / "outcomes.csv", compact)
            table_csv(group / "agents.csv", [{k: a.get(k) for k in ["task_id", "name", "role", "model", "thinking", "usage", "recorded_429_responses", "objective_file"]} for a in agents])
            table_csv(group / "tools.csv", tools)
            rows = ''.join('<tr><td><a href="tasks/' + quote(o["task_id"]) + '/index.html">' + html.escape(o["title"]) + '</a></td><td>' + html.escape(o["status"]) + '</td><td>' + html.escape(o["failure_category"]) + '</td><td>$' + f'{o["model_cost_usd"]:.3f}' + '</td></tr>' for o in outcomes)
            (group / "index.html").write_text(page(label + " — outcomes", '<p><a href="../../index.html">Comparison</a> · <a href="outcomes.csv">CSV</a> · <a href="run.json">Run metadata</a></p><p>' + f'{run["passed"]}/{len(outcomes)} passed · {len(agents)} recorded agents · ${costs:.2f} model usage</p><table><tr><th>Task and detailed evidence</th><th>Outcome</th><th>Category</th><th>Model cost</th></tr>' + rows + '</table>'))
            summaries.append(run)
            self.runs[label] = outcomes
        if "peer review" not in self.runs:
            placeholder = self.output / "outcomes/peer review"
            placeholder.mkdir()
            (placeholder / "README.md").write_text("# Peer review — not exported yet\n\nThe active peer-review run was deliberately excluded. Add its reconciled results only after completion. This directory is not an experiment result.\n")
        dump(self.output / "dataset.json", self.redactor.obj(read(jobs[0] / "dataset.json")))
        self.comparison(summaries, all_comparisons, dataset_ids)
        (self.output / "tools").mkdir()
        shutil.copyfile(Path(__file__), self.output / "tools/export_outcomes.py")
        self.documentation(summaries)
        self.finish()

    def comparison(self, summaries, matched, ids):
        labels = list(self.runs)
        rows = []
        for task_id in ids:
            item = matched[task_id]
            row = {k: item[k] for k in ["task_id", "title", "repository"]}
            for label in labels:
                o = item[label]
                for key in ["status", "reward", "failure_category", "model_cost_usd", "agent_duration_sec", "recorded_429_responses"]:
                    row[label + ":" + key] = o[key]
            rows.append(row)
        table_csv(self.output / "comparison.csv", rows)
        pairs = []
        for i, a in enumerate(labels):
            for b in labels[i + 1:]:
                aa = {o["task_id"]: o["reward"] for o in self.runs[a]}
                bb = {o["task_id"]: o["reward"] for o in self.runs[b]}
                pairs.append({"a": a, "b": b, "both_passed": sum(aa[t] == bb[t] == 1 for t in ids),
                              "a_only_passed": sum(aa[t] == 1 and bb[t] == 0 for t in ids),
                              "b_only_passed": sum(aa[t] == 0 and bb[t] == 1 for t in ids), "neither_passed": sum(aa[t] == bb[t] == 0 for t in ids)})
        dump(self.output / "comparison.json", {"schema_version": 1, "runs": summaries, "matched_task_count": len(ids), "paired_outcomes": pairs,
             "interpretation": "Descriptive comparison of one selected scored attempt per task. Excluded diagnostics are archived separately and do not contribute to scores or scored model costs. Provider rate limiting/overload and malformed/absent submissions affect interpretation; these results do not isolate topology causality."})
        body = '<p>Open this file locally; the report needs no server, model calls, or network access.</p><p><a href="README.md">Export guide</a> · <a href="comparison.csv">Comparison CSV</a> · <a href="comparison.json">Comparison JSON</a> · <a href="manifest.json">Provenance</a> · <a href="verification.json">Validation</a></p><table><tr><th>Run</th><th>Passed</th><th>Not passed</th><th>Model cost</th><th>Concurrency</th><th>Recorded 429s</th></tr>'
        for run in summaries:
            body += '<tr><td><a href="outcomes/' + quote(run["topology"]) + '/index.html">' + html.escape(run["topology"]) + '</a></td><td>' + str(run["passed"]) + '/' + str(run["planned_tasks"]) + '</td><td>' + str(run["not_passed"]) + '</td><td>$' + f'{run["model_cost_usd"]:.2f}' + '</td><td>' + str(run["task_concurrency"]) + '</td><td>' + str(run["recorded_429_responses"]) + '</td></tr>'
        body += '</table><p>Costs cover recorded model usage, not Prime billing. Rate limiting and patch-submission failures confound causal topology claims. Agent finish reports are claims; verifier/recovery evidence determines the canonical grade.</p><h2>Paired results</h2><pre>' + html.escape(json.dumps(pairs, indent=2)) + '</pre><h2>Same-task comparison</h2><table><tr><th>Task</th>' + ''.join('<th>' + html.escape(l) + '</th>' for l in labels) + '</tr>'
        for task_id in ids:
            body += '<tr><td>' + html.escape(matched[task_id]["title"]) + '</td>'
            for label in labels:
                o = matched[task_id][label]
                body += '<td><a class="' + ('pass' if o["reward"] == 1 else 'fail') + '" href="outcomes/' + quote(label) + '/tasks/' + quote(task_id) + '/index.html">' + ('Passed' if o["reward"] == 1 else 'Did not pass') + '</a><br><small>' + html.escape(o["failure_category"]) + '</small></td>'
            body += '</tr>'
        (self.output / "index.html").write_text(page(", ".join(labels) + " — matched task results", body + '</table>'))

    def documentation(self, summaries):
        text = """# Recorded benchmark outcomes export

Start with [index.html](index.html) for an offline, task-by-task comparison. No server or network is needed.

## Contents and navigation

- `comparison.csv` / `comparison.json`: aligned full task IDs, canonical outcomes, failure categories, model costs, durations, provider errors and paired results.
- `outcomes/<topology>/run.json`: actual run configuration, dataset reference, totals and provenance.
- `outcomes/<topology>/tasks/<task-id>/README.md` / `index.html`: objective, outcome, what happened, agents and evidence links.
- `task/instruction.md` and `objectives/`: benchmark requirements, recorded agent prompts, assignments and agent-reported finish evidence.
- `trajectories/index.html`: searchable offline record viewer. `timeline.jsonl` preserves original event IDs, parent IDs, source files and line numbers; ordering across concurrent agents is only a timestamp merge.
- `evidence/agent/decorum/sessions/`: all recorded session segments, with sharing redactions. Captured provider-returned thinking is included and should be treated as confidential collaborator material.
- `evidence/`: original configuration, result, runtime summary, operational state, logs, verifier output and explicit regrade evidence. Source filenames/layout are preserved within each task.
- `patches/submitted.patch`: exact actual patch captured for grading. Worker proposals and aggregator answers/cleaned proposals are DERIVED from recorded summaries/sessions and labelled in `patches/provenance.json`. A proposed patch is not evidence that it was applied.
- `runtime/`: frozen runtime sources, rulebook and dependency lockfile. `run_artifacts/` contains original run-level metadata and recovery records; helper directories are not extra benchmark tasks.
PEER_REVIEW_CONTENTS

## Outcome interpretation

Explicit `regrade/reward.json` overrides `verifier/reward.json`, then the original result reward. Earlier exceptions remain archived. Outcome categories distinguish assertion failures, invalid/empty submissions, deadline stops, confirmed solution build/setup failures and grading recoveries.

`checks.json` lists required fail-to-pass and pass-to-pass checks. MISSING is not a failed executed assertion. ERROR with `executed=false` means blocked by a known solution build/setup failure. Executed is otherwise unknown unless the saved record states it explicitly. The bundled parser may treat expected XFAIL as PASSED; raw outputs are included. No tests or agents were rerun by this export.

## Limits of the record

These are recorded trajectories, not an exact capture of the provider's wire-level request payload or unavailable hidden reasoning. Tool outputs may have been truncated by the original tool implementation. No missing trace content is fabricated.

The normal cloud log collector did not download standalone VM `.patch` and `.md` files; deleted VMs cannot supply missing files now. Any files recovered separately are retained in `evidence/`. Summary-embedded worker/reviewer/reviser reports and recorded aggregator answers are available for derivation. Unsuccessful reports remain error reports. Forum uses a shared working tree, so no independent final patch snapshot is promised for each worker. Actual agent membership, rather than the configured maximum, is exported.

Scored tasks live only under `tasks/`. `run_artifacts/.attempts/` preserves any excluded diagnostic attempts with their original sessions, patches and results; these are not additional scored tasks. Their recorded costs are reported separately in `run.json`, and recovery/cause-correction records explain selection of the original scored attempt. `run_artifacts/coordination-only/` contains operational completion markers, not task outcomes. Earlier monitoring snapshots can be stale; final outcomes and completion audits take precedence.

Original task snapshots include reference solutions; those reference/gold solutions are deliberately omitted from the sharing copy. Instructions, tests and authored task configuration remain. Original task-package hashes describe the launch package, not the reduced exported task directory. Original host coordinator code was not fully snapshotted at launch; the frozen agent runtime and available coordinator hashes/recovery history are preserved. No Docker images, dependencies, `.env`, credentials or operational locks are bundled.

Provider credentials are removed if detected; provider account/key identifiers are replaced with deterministic aliases. Machine-specific checkout/home prefixes and private Prime workspace prefixes are replaced with placeholders. Benchmark fixture passwords are task data, not automatically removed. Patch files are required to remain byte-identical; export fails if a patch itself requires redaction. Source and exported file hashes differ where redaction was applied, and the manifest records counts by redaction type without leaking the removed values.

## Reproduce validation

From any directory with Python 3.11+:

```sh
python /path/to/export/tools/export_outcomes.py --verify /path/to/export
```

`manifest.json` records copied source hashes, exported hashes, omissions and all payload files. `verification.json` records the build-time validation. `SHA256SUMS` covers the manifest, verification report and all other files (except itself). The sibling ZIP contains this complete directory. The ZIP is not recursively included in itself.

Model costs exclude Prime compute/storage charges, which were not archived as a reconciled billing ledger. One run per topology on a selected 20-task dataset is descriptive evidence, not a causal ranking. Concurrency, rate limiting, engine overload, interrupted monitoring and patch-submission failures must remain visible when interpreting the comparison.

## Recorded totals

"""
        text = text.replace("PEER_REVIEW_CONTENTS", "- `outcomes/peer review/` contains the completed peer-review run and all 20 scored outcomes." if "peer review" in self.runs else "- `outcomes/peer review/` is a placeholder only. No active peer-review files are in this export.")
        for run in summaries:
            text += f"- **{run['topology']}**: {run['passed']}/{run['planned_tasks']} passed, {run['not_passed']} did not pass; {run['session_files']} session files; ${run['model_cost_usd']:.4f} recorded model cost.\n"
            if run.get("excluded_diagnostic_attempts"):
                text += f"  Excluded diagnostics: {len(run['excluded_diagnostic_attempts'])} attempt(s), ${run['excluded_diagnostic_model_cost_usd']:.4f} model cost, preserved separately and excluded from scores and the scored model cost above.\n"
        (self.output / "README.md").write_text(text)

    def finish(self):
        dump(self.output / "verification.json", {"ok": False, "status": "Validation in progress"})
        payloads = [{"path": p.relative_to(self.output).as_posix(), "sha256": sha(p.read_bytes()), "bytes": p.stat().st_size}
                    for p in sorted(self.output.rglob("*")) if p.is_file() and p.name != "verification.json"]
        dump(self.output / "manifest.json", {"schema_version": 1, "created_at": now(), "exporter_sha256": sha(Path(__file__).read_bytes()),
             "files": payloads, "copied_sources": self.sources, "intentional_omissions": self.omissions,
             "hash_scope_excludes": ["manifest.json", "verification.json", "SHA256SUMS"], "source_jobs_modified": False})
        # All copied source files must still match the bytes read before transformation.
        for source in self.sources:
            original = self.root / source["source"]
            if not original.exists() or sha(original.read_bytes()) != source["source_sha256"]:
                raise ValueError("A source file changed during export")
        result = verify_export(self.output, self.redactor.secrets)
        dump(self.output / "verification.json", {**result, "verified_at": now(), "source_files_verified_unchanged": len(self.sources)})
        lines = [sha(p.read_bytes()) + "  " + p.relative_to(self.output).as_posix() for p in sorted(self.output.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
        (self.output / "SHA256SUMS").write_text("\n".join(lines) + "\n")
        verify_export(self.output, self.redactor.secrets)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        self.hrefs.extend(value for key, value in attrs if key in ("href", "src") and value)


def verify_export(root, secrets=()):
    root = Path(root).resolve()
    manifest = read(root / "manifest.json")
    for f in manifest["files"]:
        relative = Path(f["path"])
        if relative.is_absolute() or ".." in relative.parts or not (root / relative).resolve().is_relative_to(root):
            raise ValueError("Unsafe manifest path")
    expected = {f["path"] for f in manifest["files"]}
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual - expected - {"manifest.json", "verification.json", "SHA256SUMS"}:
        raise ValueError("Unexpected files outside export manifest")
    for f in manifest["files"]:
        p = root / f["path"]
        if not p.is_file() or p.is_symlink() or sha(p.read_bytes()) != f["sha256"] or p.stat().st_size != f["bytes"]:
            raise ValueError(f"Export payload failed integrity: {f['path']}")
    for source in manifest["copied_sources"]:
        if sha((root / source["export"]).read_bytes()) != source["export_sha256"]:
            raise ValueError("Copied evidence digest mismatch")
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        raw = p.read_bytes()
        if p.name in OMIT_NAMES or p.name == "gold_patch.diff":
            raise ValueError("Disallowed file in shareable bundle")
        if any(secret.encode() in raw for secret in secrets):
            raise ValueError("Known credential remains in sharing copy")
        if p.suffix != ".py":
            text = raw.decode("utf-8")
            if ACCOUNT.search(text) or KEYLIKE.search(text) or re.search(r"/Users/[^/\s]+/", text):
                raise ValueError(f"Unsanitized identifier or machine path: {p.relative_to(root)}")
        if p.suffix == ".json":
            json.loads(raw)
        if p.suffix == ".jsonl":
            for line in raw.decode().splitlines():
                json.loads(line)
        if p.suffix == ".html":
            parser = Links()
            parser.feed(raw.decode())
            for href in parser.hrefs:
                u = urlsplit(href)
                if not u.scheme and u.path and not (p.parent / unquote(u.path)).exists():
                    raise ValueError(f"Broken offline HTML link: {p.name}: {href}")
    comparison = read(root / "comparison.json")
    dataset_ids = set(read(root / "dataset.json")["tasks"])
    sessions = timeline_entries = tools = diagnostic_sessions = 0
    results = {}
    for run in comparison["runs"]:
        group = root / "outcomes" / run["topology"]
        outcomes = read(group / "outcomes.json")
        if len(outcomes) != len(dataset_ids) or {o["task_id"] for o in outcomes} != dataset_ids:
            raise ValueError("Exported tasks do not match the dataset")
        if sum(o["reward"] == 1 for o in outcomes) != run["passed"] or sum(o["reward"] == 0 for o in outcomes) != run["not_passed"]:
            raise ValueError("Run and task outcomes disagree")
        for diagnostic in run.get("excluded_diagnostic_attempts", []):
            archived = (group / diagnostic["evidence_directory"]).resolve()
            if not archived.is_relative_to(group.resolve()) or diagnostic["scored"] is not False:
                raise ValueError("Invalid diagnostic archive")
            config, summary = read(archived / "config.json"), read(archived / "agent/decorum/summary.json")
            count = len(list((archived / "agent/decorum/sessions").rglob("*.jsonl")))
            if not config.get("diagnostic_only") or count != diagnostic["session_files"] or summary["cost_usd"] != diagnostic["model_cost_usd"] or archived.name in {o["trial_id"] for o in outcomes}:
                raise ValueError("Diagnostic attempt mixed with scored outcomes")
            diagnostic_sessions += count
        for outcome in outcomes:
            task = group / "tasks" / outcome["task_id"]
            if read(task / "outcome.json") != outcome:
                raise ValueError("Per-task and run outcome records disagree")
            if sha((task / "patches/submitted.patch").read_bytes()) != outcome["submitted_patch_sha256"]:
                raise ValueError("Submitted patch was modified")
            grade, source = effective_grade(task / "evidence")
            if grade != outcome["effective_grade"] or "evidence/" + source != outcome["grade_source"]:
                raise ValueError("Exported outcome differs from effective grading evidence")
            if required_checks(task / "task", task / "evidence", source) != read(task / "checks.json"):
                raise ValueError("Exported checks differ from original grading evidence")
            agents = read(task / "trajectories/agents.json")
            if len(agents) != outcome["actual_agent_count"]:
                raise ValueError("Agent count disagrees")
            origin_counts = Counter()
            originals = {}
            for line in (task / "trajectories/timeline.jsonl").open():
                event = json.loads(line)
                relative = Path(event["source_file"])
                if relative.is_absolute() or ".." in relative.parts or not (task / relative).resolve().is_relative_to(task):
                    raise ValueError("Unsafe trajectory source path")
                source = event["source_file"]
                if source not in originals:
                    originals[source] = [json.loads(x) for x in (task / source).read_text().splitlines()]
                if "source_line" in event and event["record"] != originals[source][event["source_line"] - 1]:
                    raise ValueError("Normalized trajectory differs from recorded evidence")
                if "source_sequence" in event and event["record"] not in originals[source]:
                    raise ValueError("Coordination record differs from source")
                origin_counts[event["source_file"]] += 1
                timeline_entries += 1
            for agent in agents:
                if not (task / agent["objective_file"]).exists():
                    raise ValueError("Missing agent objective")
                for session in agent["session_files"]:
                    file = task / session
                    count = sum(1 for _ in file.open())
                    if origin_counts[session] != count:
                        raise ValueError("Timeline omitted or duplicated recorded session entries")
                    sessions += 1
            coord = task / "evidence/agent/decorum/forum.jsonl"
            if origin_counts["evidence/agent/decorum/forum.jsonl"] != sum(1 for _ in coord.open()):
                raise ValueError("Timeline omitted coordination events")
            tool_rows = list(csv.DictReader((task / "trajectories/tools.csv").open())) if (task / "trajectories/tools.csv").exists() else []
            if len(tool_rows) != outcome["tool_result_count"]:
                raise ValueError("Tool records incomplete")
            tools += len(tool_rows)
        results[run["topology"]] = {"tasks": len(outcomes), "passed": run["passed"], "not_passed": run["not_passed"], "session_files": run["session_files"]}
    sums = root / "SHA256SUMS"
    if sums.exists():
        for line in sums.read_text().splitlines():
            digest, name = line.split("  ", 1)
            if sha((root / name).read_bytes()) != digest:
                raise ValueError("SHA256SUMS validation failed")
    return {"ok": True, "files_verified": len(manifest["files"]), "copied_source_records": len(manifest["copied_sources"]),
            "runs": results, "recorded_session_files": sessions, "excluded_diagnostic_session_files": diagnostic_sessions, "timeline_entries": timeline_entries, "tool_results": tools,
            "checks": ["payload hashes", "source/export mappings", "dataset identity", "canonical outcomes", "agent objectives", "all recorded session and coordination entries", "actual patch hashes", "offline HTML links", "JSON/JSONL parsing", "credential and identifier scan"],
            "limitations": ["Unavailable wire-level request fields and truncated original tool output cannot be reconstructed", "Gold/reference solutions deliberately omitted", "Derived proposals are labelled; no reruns were performed"]}


def create_export(sources, output, secrets=(), root=ROOT, archive=True):
    output = Path(output).resolve()
    if any(output.is_relative_to(job.resolve()) for _, job in sources):
        raise ValueError("Export output must be outside source jobs")
    if output.exists():
        raise ValueError("Export destination already exists; choose a new directory to preserve previous exports")
    archive_path = output.with_name(output.name + "-" + "-".join(label.replace(" ", "-") for label, _ in sources) + ".zip")
    if archive and archive_path.exists():
        raise ValueError("Archive already exists; choose a new export destination")
    stage = output.with_name("." + output.name + ".building-" + uuid.uuid4().hex[:8])
    stage.mkdir(parents=True)
    try:
        exporter = Exporter(stage, Redactor(secrets, root), root)
        exporter.export(sources)
        stage.rename(output)
        verification = verify_export(output, secrets)
        if archive:
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for p in sorted(output.rglob("*")):
                    if p.is_file():
                        z.write(p, output.name + "/" + p.relative_to(output).as_posix())
            with zipfile.ZipFile(archive_path) as z:
                if z.testzip() is not None or len(z.namelist()) != sum(p.is_file() for p in output.rglob("*")):
                    raise ValueError("Archive integrity validation failed")
                for info in z.infolist():
                    relative = Path(info.filename).relative_to(output.name)
                    if sha(z.read(info)) != sha((output / relative).read_bytes()):
                        raise ValueError("Archive file does not match verified export")
        return {"output": str(output), "archive": str(archive_path) if archive else None, **verification}
    except Exception:
        # Discard only our incomplete staging copy; never touch a source job.
        if stage.exists():
            shutil.rmtree(stage)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append", default=[], help="label=completed-job-path; labels: forum, majority voting, peer review")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    try:
        if args.verify:
            print(json.dumps(verify_export(args.verify), indent=2))
            return
        if not args.run or not args.output:
            parser.error("Provide --run and --output, or --verify")
        sources = []
        for spec in args.run:
            label, path = spec.split("=", 1)
            if label not in MODES or label in [x[0] for x in sources]:
                raise ValueError("Unknown or duplicate topology label")
            sources.append((label, Path(path).resolve()))
        print(json.dumps(create_export(sources, args.output, secret_values(ROOT / "base_forum/.env")), indent=2))
    except (ValueError, OSError, KeyError) as exc:
        print("Export refused: " + str(exc), file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
