#!/usr/bin/env python3
"""Build the schema 2 reader fixtures (phase 1 M5, tests Q-M5-1 and Q-M5-6). Run by hand; the tests only read what it
wrote (schema2_fixtures.py stages every job folder of fixtures/pier-jobs/ beside the contract trials).

    python3 base_forum/viewer/tests/schema2/build_fixtures.py scripted      # needs node (the kernel's runtime)
    python3 base_forum/viewer/tests/schema2/build_fixtures.py docker --job <jobs>/faux-deepswe-forum-v000-base-<stamp>
    python3 base_forum/viewer/tests/schema2/build_fixtures.py real --jobs <jobs folder holding base1-hard20-20261201>

The fixtures are committed and never rebuilt by a test. Rebuilding one means rewriting its expected/<job>--<trial>.json
by hand (each value checked against the trace) and saying why in the commit.

fixtures/pier-jobs/faux-{smoke,deadlock,rules}-v000-base-20261201T1{0,1,2}0000Z
    Three trials of the real kernel (decorum/kernel/src/main.ts run) on version v000-base with pi's faux provider,
    run with the command line the Pier adapter builds (decorum_pier.agent._command), on a scratch git repository,
    with no Docker and no model key:
      smoke     `--faux smoke` under base-1's values: three members, three closed tasks, no decision;
      deadlock  `--faux deadlock`: m1 and m2 wait on each other, one `quiescent` wake, the manager releases them;
      rules     `--faux smoke --set forum.task.close=manager --set forum.task.start=deps_done`: K3 depends on K1, so
                the kernel's task.start refuses K3's start once (a refusal by the actor `kernel`), and each member's
                close is deferred to the manager (three requests, each approved).
    The Pier half of each folder (the job's and the trial's config.json and result.json, verifier/reward.json,
    agent/decorum/kernel_exit.json) is written here by hand in the shape of a real local Pier job, as the M0 legacy
    builder does; the grades (smoke 1, deadlock 0, rules 1) and Pier's timings are made up. The adapter has no kwarg
    for a rule value, so the rules job records its two --set values only in the job config's `decorum.overrides`
    (layouts.md 9.3). The scratch paths are rewritten to the sandbox's (/app, /tmp/decorum-work,
    /installed-agent/decorum/...). runtime.log is dropped (git ignores *.log, and no reader reads it).
fixtures/pier-jobs/faux-deepswe-forum-v000-base-20261201T075006Z   (Q-M5-6)
    The trial folder written by the M4 Docker smoke (`run_baseline.sh` with FAUX=smoke, a DeepSWE task, Docker), kept
    as the readers read it: the job's config.json and result.json; the trial's config.json, result.json,
    verifier/reward.json and agent/decorum/{summary.json, forum.jsonl, kernel_exit.json, sessions/}. Local paths are
    redacted, and the session text (the task's instruction among it) is replaced as for the real trial below.
fixtures/pier-jobs/base1-hard20-20261201
    One real paid trial (NodeBB-087e6020: reward 1, valid, one refusal), trimmed and redacted as the M0 legacy
    builder does (legacy/build_fixtures.py, "How the real jobs are trimmed and redacted"): the job's config.json cut
    to the kept task, result.json with n_total_trials 1; per trial only the files listed above; every session string
    becomes "[redacted: N chars]" (roles, tool names, ids, usage, cost and timestamps stay); forum.jsonl and
    summary.json keep their text (posts, titles, the plan); local paths and anything key-like are redacted.
fixtures/datasets/schema2-smoke.json
    The named dataset the three scripted jobs record (the task `smoke-task`).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The M0 builder (legacy/build_fixtures.py, same file name): its redaction and JSON writers.
_spec = importlib.util.spec_from_file_location("legacy_build_fixtures", HERE.parent / "legacy" / "build_fixtures.py")
legacy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(legacy)

FIXTURES = HERE / "fixtures"
JOBS = FIXTURES / "pier-jobs"
BASE_FORUM = HERE.parents[2]
KERNEL = BASE_FORUM.parent / "decorum" / "kernel"
VERSION_DIR = BASE_FORUM.parent / "decorum" / "versions" / "v000-base"

SMOKE_TASK = "smoke-task"
SMOKE_DATASET = "schema2-smoke"
INSTRUCTION = "Write smoke files.\n"
MANAGER_MODEL, MEMBER_MODEL = "moonshotai/kimi-k3", "moonshotai/kimi-k2.7-code"

# job -> (trial folder, faux script, --set entries, reward, job number)
SCRIPTED = {
    "faux-smoke-v000-base-20261201T100000Z": ("smoke-task__Smoke1A", "smoke", [], 1.0, 1),
    "faux-deadlock-v000-base-20261201T110000Z": ("smoke-task__Deadlk1", "deadlock", [], 0.0, 2),
    "faux-rules-v000-base-20261201T120000Z": ("smoke-task__RulesD1", "smoke",
                                             ["forum.task.close=manager", "forum.task.start=deps_done"], 1.0, 3),
}  # fmt: skip

DOCKER_JOB = "faux-deepswe-forum-v000-base-20261201T075006Z"
REAL_JOB = "base1-hard20-20261201"
REAL_TRIAL = "instance_NodeBB__NodeBB-087e6020__HGhxsX3"

TRIAL_FILES = ("config.json", "result.json", "verifier/reward.json", "agent/decorum/summary.json",
               "agent/decorum/forum.jsonl", "agent/decorum/kernel_exit.json")  # fmt: skip


# ---------- scripted trials ----------


def run_kernel(name: str, faux: str, sets: list[str], scratch: Path) -> Path:
    repo, work, out = scratch / name / "repo", scratch / name / "work", scratch / name / "out"
    repo.mkdir(parents=True)
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    g("init", "-q", "-b", "main")
    (repo / "README.md").write_text("base\n")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    instruction = scratch / name / "instruction.md"
    instruction.write_text(INSTRUCTION)
    args = ["node", str(KERNEL / "src" / "main.ts"), "run", "--instruction-file", str(instruction), "--repo", str(repo),
            "--out", str(out), "--mode", "forum", "--version-dir", str(VERSION_DIR), "--authority-thinking", "high",
            "--worker-thinking", "high", "--work-dir", str(work), "--commit-policy", "leave", "--wall-clock-sec", "2880"]  # fmt: skip
    for s in sets:
        args += ["--set", s]
    args += ["--faux", faux]
    env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET", k)} | {"PI_TELEMETRY": "0"}
    p = subprocess.run(args, capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise SystemExit(f"{name}: the kernel exited {p.returncode}\n{p.stdout}\n{p.stderr}")
    (out / "kernel_exit.json").write_text(json.dumps({"exit_code": 0}) + "\n")
    rewrites = []
    for path, to in ((repo, "/app"), (work, "/tmp/decorum-work"), (instruction, "/installed-agent/decorum/instruction.md"),
                     (VERSION_DIR, "/installed-agent/decorum/version")):  # fmt: skip
        rewrites += [(str(path.resolve()), to), (str(path), to)]
    for f in sorted(out.rglob("*")):
        if f.is_file():
            text = f.read_text()
            for a, b in rewrites:
                text = text.replace(a, b)
            f.write_text(legacy.scrub(text))
    (out / "runtime.log").unlink(missing_ok=True)
    return out


def write_pier_half(job: Path, trial_name: str, faux: str, sets: list[str], reward: float, n: int, ds_ref: str) -> None:
    trial = job / trial_name
    s = json.loads((trial / "agent" / "decorum" / "summary.json").read_text())
    overrides = {k: v for k, _, v in (e.partition("=") for e in sets)}
    kwargs = {"version": "v000-base", "authority_thinking": "high", "commit": False, "wall_clock_sec": 2880,
              "worker_model": MEMBER_MODEL, "worker_thinking": "high", "faux": faux, "dataset": ds_ref}  # fmt: skip
    agent = {"name": None, "import_path": "decorum_pier:DecorumForum", "model_name": MANAGER_MODEL, "override_timeout_sec": None,
             "override_setup_timeout_sec": None, "max_timeout_sec": None, "kwargs": kwargs, "env": {}}  # fmt: skip
    job_id = f"00000000-0000-4000-8000-0000000002{n:02d}"
    env = {"type": "docker", "import_path": None, "force_build": False, "delete": True, "mounts": None, "env": {}, "kwargs": {}}
    verifier = {"override_timeout_sec": None, "max_timeout_sec": None, "env": {}, "disable": False}
    decorum = {"schema_version": 1, "version": "v000-base", "version_dir": "/redacted/decorum/decorum/versions/v000-base",
               "version_sha256": s["version"]["sha256"], "kernel_sha256": s["kernel"]["sha256"], "mode": "forum",
               "rule_mode": s["rule_mode"], "rule_modes": s["rule_modes"], "overrides": overrides, "dataset": ds_ref,
               "tasks": [SMOKE_TASK], "backend": "local", "concurrency": 1,
               "models": {"manager": MANAGER_MODEL, "member": MEMBER_MODEL}, "thinking": {"manager": "high", "member": "high"},
               "host_arch": "arm64", "pi_version": None, "task_images": {SMOKE_TASK: None},
               "created_at": s["started_at"][:19] + "Z"}  # fmt: skip
    legacy.write_json(job / "config.json", {
        "job_name": job.name, "jobs_dir": "/redacted/decorum/base_forum/jobs", "n_attempts": 1, "timeout_multiplier": 1.0,
        "debug": False, "n_concurrent_trials": 1, "quiet": False, "retry": {"max_retries": 0}, "environment": env,
        "verifier": verifier, "metrics": [], "agents": [agent],
        "datasets": [{"path": "tasks", "name": None, "version": None, "ref": None, "task_names": [SMOKE_TASK]}],
        "tasks": [], "artifacts": [], "decorum": decorum})  # fmt: skip
    task_cfg = {"path": f"tasks/{SMOKE_TASK}", "git_url": None, "git_commit_id": None, "name": None, "ref": None,
                "overwrite": False, "download_dir": None, "source": "tasks"}  # fmt: skip
    trial_cfg = {"task": task_cfg, "trial_name": trial_name, "trials_dir": f"/redacted/decorum/base_forum/jobs/{job.name}",
                 "timeout_multiplier": 1.0, "agent": agent, "environment": env, "verifier": verifier, "artifacts": [],
                 "job_id": job_id}  # fmt: skip
    legacy.write_json(trial / "config.json", trial_cfg)
    started, ended = s["started_at"], s["ended_at"]
    meta = {"schema_version": 2, "mode": "forum", "rulebook": s["rulebook"]["name"], "version_name": "v000-base",
            "end_reason": s["end_reason"], "valid": s["valid"], "validity": s["validity"], "infra_reason": s["infra_reason"],
            "rule_mode": s["rule_mode"], "rule_modes": s["rule_modes"], "rulebook_overrides": s.get("rulebook_overrides"),
            "members": len(s["members"]), "peak_live_members": s.get("peak_live_members"), "tasks": len(s["plan"]["tasks"]),
            "plan_revision": s["plan"]["revision"], "rule_errors": s.get("rule_errors"), "requests": s.get("requests"),
            "manager_wakes": s.get("manager_wakes"), "version": "v000-base", "dataset": ds_ref}  # fmt: skip
    legacy.write_json(trial / "result.json", {
        "id": f"10000000-0000-4000-8000-0000000002{n:02d}", "task_name": f"tasks/{SMOKE_TASK}", "trial_name": trial_name,
        "trial_uri": f"file:///redacted/decorum/base_forum/jobs/{job.name}/{trial_name}", "task_id": {"path": f"tasks/{SMOKE_TASK}"},
        "source": "tasks", "task_checksum": "0" * 64, "config": trial_cfg,
        "agent_info": {"name": "decorum-forum", "version": s["kernel"]["version"],
                       "model_info": {"name": MANAGER_MODEL.split("/")[1], "provider": MANAGER_MODEL.split("/")[0]}},
        "agent_result": {"n_input_tokens": s["tokens"]["input"] + s["tokens"]["cache_read"], "n_cache_tokens": s["tokens"]["cache_read"],
                         "n_output_tokens": s["tokens"]["output"], "cost_usd": s["cost_usd"], "summarization_count": None,
                         "n_agent_steps": s["llm_calls"], "rollout_details": None, "metadata": {"decorum": meta}},
        "verifier_result": {"rewards": {"reward": reward}}, "exception_info": None,
        "started_at": started, "finished_at": ended,
        "agent_execution": {"started_at": started, "finished_at": ended},
        "verifier": {"started_at": ended, "finished_at": ended}, "n_agent_steps": s["llm_calls"], "step_results": None})  # fmt: skip
    legacy.write_json(trial / "verifier" / "reward.json", {"reward": reward})
    local = lambda iso: iso.replace("Z", "")  # noqa: E731  Pier's job times: local, no zone
    legacy.write_json(job / "result.json", {
        "id": job_id, "started_at": local(started), "updated_at": local(ended), "finished_at": local(ended), "n_total_trials": 1,
        "stats": {"n_completed_trials": 1, "n_errored_trials": 0, "n_running_trials": 0, "n_pending_trials": 0,
                  "n_cancelled_trials": 0, "n_retries": 0}})  # fmt: skip


def build_scripted() -> None:
    ds_ref = f"{SMOKE_DATASET}@{legacy.content_hash('deepswe', [SMOKE_TASK])}"
    legacy.write_json(FIXTURES / "datasets" / f"{SMOKE_DATASET}.json", {
        "name": "Schema 2 smoke", "benchmark": "deepswe", "description": "The scripted trials of the schema 2 reader fixtures.",
        "how": "build_fixtures.py", "created_at": "2026-12-01T00:00:00+00:00", "tasks": [SMOKE_TASK]}, indent=2)  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="decorum-schema2-") as tmp:
        for job_name, (trial_name, faux, sets, reward, n) in SCRIPTED.items():
            out = run_kernel(job_name, faux, sets, Path(tmp))
            job = JOBS / job_name
            if job.exists():
                shutil.rmtree(job)
            shutil.copytree(out, job / trial_name / "agent" / "decorum")
            write_pier_half(job, trial_name, faux, sets, reward, n, ds_ref)


# ---------- the Docker smoke trial and a real trial ----------


def copy_trial(src: Path, dst: Path) -> None:
    """The files the readers read, redacted: JSON scrubbed of paths and keys, every session string replaced."""
    for rel in TRIAL_FILES:
        f = src / rel
        if not f.is_file():
            continue
        if rel.endswith(".jsonl"):
            legacy.write_jsonl(dst / rel, [legacy.scrub_all(r) for r in legacy.read_jsonl(f)])
        else:
            legacy.write_json(dst / rel, legacy.scrub_all(json.loads(f.read_text())), indent=2 if "decorum" in rel else 4)
    for sf in sorted((src / "agent" / "decorum" / "sessions").glob("*/*.jsonl")):
        out = dst / "agent" / "decorum" / "sessions" / sf.parent.name / sf.name
        legacy.write_jsonl(out, [legacy.redact_session_entry(e) for e in legacy.read_jsonl(sf)])


def copy_job(src: Path, trials: list[str]) -> None:
    dst = JOBS / src.name
    if dst.exists():
        shutil.rmtree(dst)
    for t in trials:
        copy_trial(src / t, dst / t)
    kept = {Path(json.loads((src / t / "config.json").read_text())["task"]["path"]).name for t in trials}
    cfg = json.loads((src / "config.json").read_text())
    for ds in cfg.get("datasets") or []:
        ds["task_names"] = [n for n in ds.get("task_names") or [] if n in kept]
    dec = cfg.get("decorum") or {}
    if "tasks" in dec:
        dec["tasks"] = [n for n in dec["tasks"] if n in kept]
    if isinstance(dec.get("task_images"), dict):
        dec["task_images"] = {k: v for k, v in dec["task_images"].items() if k in kept}
    legacy.write_json(dst / "config.json", legacy.scrub_all(cfg))
    res = json.loads((src / "result.json").read_text())
    res["n_total_trials"] = len(trials)
    stats = res.get("stats") or {}
    if "n_pending_trials" in stats:  # the kept trials are all there is
        stats["n_completed_trials"], stats["n_pending_trials"] = len(trials), 0
    legacy.write_json(dst / "result.json", legacy.scrub_all(res))


def build_docker(job: Path) -> None:
    copy_job(job, sorted(p.name for p in job.iterdir() if (p / "config.json").is_file()))


def build_real(jobs: Path) -> None:
    copy_job(jobs / REAL_JOB, [REAL_TRIAL])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["scripted", "docker", "real"])
    ap.add_argument("--job", type=Path, help="docker: the M4 Docker smoke's job folder")
    ap.add_argument("--jobs", type=Path, help=f"real: the jobs folder that holds {REAL_JOB}")
    a = ap.parse_args()
    if a.what == "scripted":
        build_scripted()
    elif a.what == "docker":
        if not a.job or a.job.name != DOCKER_JOB:
            ap.error(f"docker needs --job <jobs>/{DOCKER_JOB}")
        build_docker(a.job)
    else:
        if not a.jobs:
            ap.error("real needs --jobs")
        build_real(a.jobs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
