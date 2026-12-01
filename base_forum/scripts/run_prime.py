#!/usr/bin/env python3
"""Prime execution for the Forum. One solution attempt, then clean-image verification.

Uses the same installer, command, rulebook and Pi retry policy as the local adapter.
State and incremental traces use the existing jobs layout. --resume reattaches to
recorded background jobs; it never starts another solution for a completed trial.
Run this coordinator on an always-on host for unattended cloud batches.
"""
from __future__ import annotations

import argparse
import asyncio
import ast
import base64
import fcntl
import hashlib
import json
import os
import re
import shlex
import signal
import sys
import tempfile
import time
import tomllib
import uuid
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath

from retry_failed import read_env_file, read_json

BASE = Path(__file__).resolve().parents[1]
REMOTE = "/installed-agent/decorum"
OUT = "/logs/agent/decorum"
POLL = 3
CHUNK = 512 * 1024
MAX_CONCURRENCY = 30
AGENT_CLASSES = {"forum": "DecorumForum", "single": "DecorumSingle", "vote": "DecorumVote", "peer-review": "DecorumPeerReview"}

# Binary chunks avoid corrupting UTF-8 when a stream splits a code point. Pull
# through the control plane, so log collection does not broaden agent egress.
TAIL_SCRIPT = r'''
import base64, json, os, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
offsets = json.loads(sys.argv[2])
out = []
budget = 4 * 1024 * 1024
for directory, _, names in os.walk(root, followlinks=False):
    for name in sorted(names):
        p = pathlib.Path(directory) / name
        if p.is_symlink() or p.suffix not in {'.json', '.jsonl', '.txt', '.log'}:
            continue
        try:
            rel = p.resolve().relative_to(root).as_posix()
            total = p.stat().st_size
            offset = int(offsets.get(rel, 0))
            if offset > total: offset = 0
            if total == offset or budget <= 0: continue
            with p.open('rb') as f:
                f.seek(offset)
                data = f.read(min(512 * 1024, budget))
            budget -= len(data)
            out.append({'path': rel, 'offset': offset, 'data': base64.b64encode(data).decode()})
        except FileNotFoundError:
            pass
print(json.dumps(out))
'''


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


def settings(env=None):
    """The environment over the env file's values. A missing env file holds nothing (a fresh checkout has none): the
    viewer's New run sheet still opens, and a Prime launch still stops on the missing PRIME_API_KEY."""
    env = dict(os.environ if env is None else env)
    path = Path(env.get("ENV_FILE", BASE / ".env"))
    return {**(read_env_file(path) if path.is_file() else {}), **env}


def connection_status(env=None):
    e = settings(env)
    python = Path(e.get("DECORUM_PRIME_PYTHON", BASE / ".venv-prime/bin/python"))
    return {"configured": bool(e.get("PRIME_API_KEY")), "installed": python.is_file(),
            "max_concurrency": MAX_CONCURRENCY, "benchmarks": ["swebenchpro"]}


def selected_dataset(e):
    if not e.get("DATASET"):
        return None
    if e.get("TASKS") or e.get("N_TASKS"):
        raise ValueError("Give DATASET or TASKS/N_TASKS, not both; save a subset as its own dataset")
    import datasets
    dataset = datasets.load_dataset(e["DATASET"])
    if e.get("BENCHMARK") and e["BENCHMARK"] != dataset["benchmark"]:
        raise ValueError("Dataset benchmark disagrees with BENCHMARK")
    return dataset


def task_paths(e):
    dataset = selected_dataset(e)
    if (dataset["benchmark"] if dataset else e.get("BENCHMARK", "swebenchpro")) != "swebenchpro":
        raise ValueError("Prime currently supports SWE-bench Pro V2; use Local for DeepSWE")
    root = Path(e.get("SWEPRO_DIR", BASE / ".swebench-pro")) / "v2/tasks"
    if dataset:
        ids = dataset["tasks"]
    else:
        listing = Path(e.get("TASKS", BASE / "tasks/swebenchpro-10.tsv"))
        ids = [line.split("\t")[0].strip() for line in listing.read_text().splitlines()
               if line.strip() and not line.startswith("#") and line.split("\t")[0] != "task"]
    ids = list(dict.fromkeys(ids))
    if e.get("N_TASKS"):
        ids = ids[:int(e["N_TASKS"])]
    if not ids:
        raise ValueError("No tasks selected")
    paths = []
    for name in ids:
        p = root / name
        if p.resolve().parent != root.resolve() or not (p / "task.toml").is_file():
            raise ValueError(f"Task unavailable: {name}; prepare the benchmark source tasks first")
        cfg = tomllib.loads((p / "task.toml").read_text())
        if not cfg.get("environment", {}).get("docker_image"):
            raise ValueError(f"Prime requires a prebuilt image: {name}")
        paths.append(p.resolve())
    return paths


def agent_config(e):
    kw = {"rulebook": e.get("RULEBOOK", "v000-base"),  # replaced by the snapshot's rulebook.yaml in plan()
          "worker_model": e.get("WORKER_MODEL", "moonshotai/kimi-k2.7-code"),
          "authority_thinking": e.get("AUTHORITY_THINKING", "max"),
          "worker_thinking": e.get("WORKER_THINKING", "high"), "commit": False}
    for key in ["MIN_WORKERS", "MAX_WORKERS", "MAX_LIVE_WORKERS", "BUDGET_USD", "WORKERS", "AGGREGATOR_RESERVE"]:
        if e.get(key):
            kw[key.lower()] = e[key]
    if e.get("FAUX"):
        kw["faux"] = e["FAUX"]
    if e.get("DATASET_REF"):
        kw["dataset"] = e["DATASET_REF"]
    mode = e.get("MODE", "forum")
    if mode not in AGENT_CLASSES:
        raise ValueError("MODE must be forum, single, vote or peer-review")
    return {"import_path": "decorum_pier:" + AGENT_CLASSES[mode],
            "model_name": e.get("AUTHORITY_MODEL", "moonshotai/kimi-k3"), "kwargs": kw}


def create_plan(e):
    if not e.get("PRIME_API_KEY"):
        raise ValueError("PRIME_API_KEY is not configured in base_forum/.env or the environment")
    concurrency = int(e.get("CONCURRENCY", 2))
    if not 1 <= concurrency <= MAX_CONCURRENCY:
        raise ValueError("Prime concurrency must be from 1 to 30")
    if int(e.get("RETRIES", 0)):
        raise ValueError("Prime does not rerun solution attempts; set crash retries to 0")
    dataset = selected_dataset(e)
    if dataset:
        import datasets
        e = {**e, "DATASET_REF": datasets.ref_of(dataset)}
    tasks = task_paths(e)
    agent = agent_config(e)
    name = e.get("JOB_NAME", "prime-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,120}", name):
        raise ValueError("Invalid job name")
    job = Path(e.get("JOBS_DIR", BASE / "jobs")) / name
    job.mkdir(parents=True, exist_ok=False)
    import shutil
    from decorum_pier.agent import DEFAULT_VERSION, RUNTIME_DIR, _resolve_rulebook, stage_tree
    # The snapshot mirrors decorum/ as the Pier upload stages it (kernel/src/**, kernel/package.json, the version
    # folder), plus the lockfile the install reads and the rulebook.
    runtime = job / ".runtime"
    runtime.mkdir()
    # Prime runs the default version (v000-base from M4, after v000-base0 was deleted, W4.14) and passes the legacy
    # kwarg `rulebook` with a copy of that version's rulebook.yaml; its VERSION / rule-mode work (W4.24) is deferred.
    version = RUNTIME_DIR.parent / "versions" / DEFAULT_VERSION
    stage_tree(runtime, RUNTIME_DIR.parent, version if version.is_dir() else None)
    shutil.copy(RUNTIME_DIR / "package-lock.json", runtime / "kernel" / "package-lock.json")
    shutil.copy(_resolve_rulebook(e["RULEBOOK"]) if e.get("RULEBOOK") else version / "rulebook.yaml", runtime / "rulebook.yaml")
    agent["kwargs"]["rulebook"] = str((runtime / "rulebook.yaml").resolve())
    cfg = {"backend": "prime", "job_name": name, "n_concurrent_trials": concurrency,
           "rulebook_name": e.get("RULEBOOK", DEFAULT_VERSION),
           "agents": [agent], "datasets": [{"path": str(tasks[0].parent), "task_names": [p.name for p in tasks]}],
           "prime": {"team_id": e.get("PRIME_TEAM_ID") or None, "region": e.get("PRIME_REGION") or None},
           "retry": {"max_retries": 0}, "n_attempts": 1}
    cfg["runtime_sha256"] = package_hash(runtime)
    cfg["runner_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    cfg["prime_sdk_version"] = "0.5.1"
    save(job / "config.json", cfg)
    if dataset:
        save(job / "dataset.json", dataset)
    save(job / "result.json", {"started_at": now(), "finished_at": None, "n_total_trials": len(tasks),
                              "stats": {"n_pending_trials": len(tasks)}})
    for task in tasks:
        trial = job / (task.name[:55] + "__" + uuid.uuid4().hex[:8])
        trial.mkdir()
        # Snapshot the task package, so a later source refresh cannot change a running evaluation.
        snapshot = job / ".tasks" / task.name
        shutil.copytree(task, snapshot, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        save(trial / "config.json", {"task": {"path": str(snapshot.resolve())}, "agent": agent, "backend": "prime"})
        save(trial / "prime.json", {"phase": "queued", "created_at": now(), "started_at": None,
                                   "task_sha256": package_hash(snapshot), "sandboxes": {}, "jobs": {}})
    return job


def package_hash(path):
    h = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(path)).encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def safe_relative(path, root):
    relative = PurePosixPath(path).relative_to(root)
    if any(p in {"..", "."} for p in relative.parts):
        raise ValueError("Unsafe artifact path")
    return Path(*relative.parts)


def pinned_source(source):
    """Resolve public GHCR task tags before import; never reuse a mutable tag blindly."""
    if not source.startswith("ghcr.io/") or "@sha256:" in source:
        return source
    repository, tag = source.removeprefix("ghcr.io/").rsplit(":", 1)
    query = urllib.parse.urlencode({"service": "ghcr.io", "scope": f"repository:{repository}:pull"})
    with urllib.request.urlopen("https://ghcr.io/token?" + query, timeout=30) as response:
        token = json.load(response)["token"]
    request = urllib.request.Request(f"https://ghcr.io/v2/{repository}/manifests/{urllib.parse.quote(tag, safe='')}",
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        digest = response.headers.get("Docker-Content-Digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise RuntimeError("GHCR did not return a valid immutable image digest")
    return f"ghcr.io/{repository}@{digest}"


class Cancelled(RuntimeError):
    pass


class MonitoringInterrupted(RuntimeError):
    pass


class BackgroundExitStatusMissing(RuntimeError):
    """The provider confirms the background wrapper ended without an exit record."""


class Coordinator:
    def __init__(self, job, client, images, e, *, poll=POLL):
        self.job, self.client, self.images, self.env, self.poll = Path(job), client, images, e, poll
        self.cfg = read_json(self.job / "config.json")
        self.build_lock = asyncio.Lock()
        self.builds = asyncio.Semaphore(3)
        self.grades = asyncio.Semaphore(5)
        self.image_cache = self.job.parent / ".prime-images.json"
        self.cancelled = False
        self.monitoring_interrupted = False
        self.image_limit = None

    def check_cancel(self):
        if self.cancelled or (self.job / "cancel.request").exists():
            raise Cancelled("Run cancelled; no new solution attempt was started")

    @asynccontextmanager
    async def lease(self, name):
        with (self.job.parent / name).open("a") as lock:
            while True:
                self.check_cancel()
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(self.poll)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    async def image(self, source, *, trial=None, state=None):
        if source.startswith("prime/") or not source.split("/")[0].count("."):
            return source  # Docker Hub and existing Prime references work directly.
        # Serialize cache writes in this coordinator. Deterministic destinations avoid
        # producing a different image name when another run imports the same source.
        source = await asyncio.to_thread(pinned_source, source)
        account = hashlib.sha256(self.env["PRIME_API_KEY"].encode()).hexdigest()[:16]
        key = account + ":" + (self.cfg["prime"].get("team_id") or "personal") + ":" + source
        async with self.builds:
            while True:
                self.check_cancel()
                async with self.build_lock, self.lease(".prime-images.lock"):
                    cache = read_json(self.image_cache) or {}
                    if key not in cache:
                        room = self.image_limit is None or await self.image_room(cache, account + ":" + (self.cfg["prime"].get("team_id") or "personal") + ":")
                        if room:
                            name = "decorum-" + hashlib.sha256(source.encode()).hexdigest()[:24]
                            try:
                                response = await self.images.transfer_image(source, image_name=name, image_tag="v1",
                                    team_id=self.cfg["prime"].get("team_id"), platform="linux/amd64")
                            except Exception as exc:
                                match = re.search(r"Image limit exceeded.*maximum of (\d+)", str(exc), re.I)
                                if not match:
                                    raise
                                # A storage quota is admission control, not a failed
                                # solver attempt. Wait for an unused image slot.
                                self.image_limit = int(match.group(1))
                            else:
                                cache[key] = {"source": source, "image": response.full_image_path,
                                              "build_id": response.build_id, "imported_at": now()}
                                save(self.image_cache, cache)
                    if key in cache:
                        entry = cache[key]
                        if trial is not None and state is not None:
                            state["image_preparing"] = entry["image"]
                            save(trial / "prime.json", state)
                        break
                # Never hold the cache lock while waiting: completed builds and
                # agent/verifier cleanup must be able to release their image pins.
                await asyncio.sleep(max(self.poll, 5))
            if not entry.get("ready"):
                # Image import returns before the VM artifact is built. Never try
                # to provision from a queued image or count build time as agent time.
                async with asyncio.timeout(2700):
                    while True:
                        self.check_cancel()
                        status = await self.images.get_build_status(entry["build_id"])
                        if status.get("status") == "COMPLETED":
                            break
                        if status.get("status") in {"FAILED", "CANCELLED"}:
                            raise RuntimeError("Prime image preparation failed: " + str(status.get("errorMessage") or status.get("status")))
                        await asyncio.sleep(self.poll or 0)
                async with self.build_lock, self.lease(".prime-images.lock"):
                    cache = read_json(self.image_cache) or {}
                    cache[key] = {**entry, "ready": True}
                    save(self.image_cache, cache)
            return entry["image"]

    async def image_room(self, cache, prefix):
        """Reclaim only our unused, reproducible cache images under the cache lock."""
        protected = set()
        for p in self.job.parent.glob("*/*/prime.json"):
            state = read_json(p) or {}
            if not (p.parent / "result.json").exists() or any(not s.get("deleted") for s in state.get("sandboxes", {}).values()):
                protected.update(s.get("image") for s in state.get("sandboxes", {}).values())
                protected.add(state.get("image"))
                protected.add(state.get("image_preparing"))
        # Include live sandboxes outside this coordinator before deleting anything.
        page = 1
        while True:
            fleet = await self.client.list(team_id=self.cfg["prime"].get("team_id"), exclude_terminated=True, per_page=100, page=page)
            protected.update(s.docker_image for s in fleet.sandboxes)
            if page * 100 >= fleet.total:
                break
            page += 1
        listing = await self.images.list(team_id=self.cfg["prime"].get("team_id"), limit=100)
        rows = {r.display_ref: r for r in listing.data}
        # Pending imports consume slots too, before an artifact appears in the API.
        reserved = {v["image"] for k, v in cache.items() if k.startswith(prefix)}
        count = max(listing.total_count, len(set(rows) | reserved))
        if count < self.image_limit:
            return True
        for key, entry in sorted(list(cache.items()), key=lambda item: item[1].get("imported_at", "")):
            image = entry["image"]
            row = rows.get(image)
            if not key.startswith(prefix) or not entry.get("ready") or image in protected:
                continue
            if row:
                if not re.fullmatch(r"decorum-[0-9a-f]{24}", row.image_name):
                    continue
                params = {"teamId": self.cfg["prime"]["team_id"]} if self.cfg["prime"].get("team_id") else None
                await self.images.client.request("DELETE", f"/images/{row.image_name}/{row.image_tag}", params=params)
            del cache[key]
            save(self.image_cache, cache)
            with (self.job / "image-evictions.jsonl").open("a") as log:
                log.write(json.dumps({"at": now(), "image": image, "source": entry["source"], "reason": "unused cache image reclaimed for account quota"}) + "\n")
            count -= 1
            if count < self.image_limit:
                return True
        return False

    async def checked(self, sandbox, command, *, timeout=300, env=None, log=None):
        r = await self.client.execute_command(sandbox, command, timeout=timeout, env=env, user="root")
        if log is not None:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(self.redact(r.stdout + "\n" + r.stderr, limit=None))
        if r.exit_code:
            raise RuntimeError(f"Remote command exited {r.exit_code}: {r.stderr[-1200:]}")
        return r.stdout

    async def upload_tree(self, sandbox, directory, remote):
        # SDK handles binary files and creates missing parent directories.
        for p in sorted(Path(directory).rglob("*")):
            if p.is_file() and not p.is_symlink():
                await self.client.upload_file(sandbox, remote + "/" + p.relative_to(directory).as_posix(), str(p))

    async def network(self, sandbox, allowed):
        status = await self.client.set_network(sandbox, allow=allowed) if allowed else await self.client.set_network(sandbox, deny=["*"])
        async with asyncio.timeout(60):
            while not status.applied:
                await asyncio.sleep(min(self.poll, 1))
                status = await self.client.get_network(sandbox)

    async def sync(self, sandbox, remote, local):
        local = Path(local)
        offsets = {p.relative_to(local).as_posix(): p.stat().st_size for p in local.rglob("*") if p.is_file()}
        command = shlex.join(["python3", "-c", TAIL_SCRIPT, remote, json.dumps(offsets)])
        for chunk in json.loads(await self.checked(sandbox, command)):
            rel = safe_relative("/" + chunk["path"], "/")
            target = local / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("r+b" if target.exists() else "wb") as f:
                f.seek(chunk["offset"])
                f.truncate()
                f.write(base64.b64decode(chunk["data"], validate=True))

    async def sandbox(self, trial, state, role, image, resources, secrets=None):
        from prime_sandboxes import CreateSandboxRequest
        if role not in state["sandboxes"]:
            request = CreateSandboxRequest(name=f"decorum-{self.job.name[-20:]}-{trial.name[-8:]}-{role}",
                docker_image=image, arch="amd64", cpu_cores=resources.get("cpus", 1),
                memory_gb=resources.get("memory_mb", 4096) / 1024,
                disk_size_gb=resources.get("storage_mb", 10240) / 1024,
                timeout_minutes=120, secrets=secrets or {}, labels=["decorum", self.job.name, trial.name, role],
                team_id=self.cfg["prime"].get("team_id"), region=self.cfg["prime"].get("region"),
                idempotency_key=hashlib.sha256(f"{self.job.resolve()}:{trial.name}:{role}".encode()).hexdigest())
            while True:
                async with self.lease(".prime-capacity.lock"):
                    fleet = await self.client.list(team_id=self.cfg["prime"].get("team_id"),
                                                   labels=["decorum"], exclude_terminated=True, per_page=100)
                    if fleet.total < MAX_CONCURRENCY:
                        sb = await self.client.create(request)
                        state["sandboxes"][role] = {"id": sb.id, "deleted": False, "image": image}
                        save(trial / "prime.json", state)
                        break
                await asyncio.sleep(self.poll)
        sandbox = state["sandboxes"][role]["id"]
        await self.client.wait_for_creation(sandbox)
        return sandbox

    async def delete(self, trial, state, role):
        item = state["sandboxes"].get(role)
        if item and not item.get("deleted"):
            await self.client.delete(item["id"])
            item["deleted"] = True
            save(trial / "prime.json", state)

    async def capture_patch(self, trial, state, sandbox):
        base = state["base_sha"]
        if not re.fullmatch(r"[0-9a-f]{40,64}", base):
            raise ValueError("Invalid base commit")
        await self.checked(sandbox, f"cd /app && export GIT_INDEX_FILE=/tmp/decorum-patch-index && "
            f"git read-tree {base} && git add -A && git diff --cached --binary {base} > /tmp/decorum-model.patch")
        await self.client.download_file(sandbox, "/tmp/decorum-model.patch", str(trial / "model.patch"))
        state["patch_sha256"] = hashlib.sha256((trial / "model.patch").read_bytes()).hexdigest()
        state["patch_saved"] = True
        save(trial / "prime.json", state)

    async def run_background(self, trial, state, role, sandbox, command, seconds, remote, local, env=None):
        from prime_sandboxes import BackgroundJob
        self.check_cancel()
        if role not in state["jobs"]:
            # Save intent before launching. A lost launch response must never silently
            # start a second solution on resume.
            state["jobs"][role] = {"launching": True, "started_at": now(), "deadline": time.time() + seconds}
            save(trial / "prime.json", state)
            bg = await self.client.start_background_job(sandbox, command, env=env, user="root")
            state["jobs"][role]["handle"] = bg.model_dump()
            save(trial / "prime.json", state)
        record = state["jobs"][role]
        if not record.get("handle"):
            raise RuntimeError("Background launch outcome unknown; refusing a duplicate solution attempt")
        bg = BackgroundJob.model_validate(record["handle"])
        while True:
            self.check_cancel()
            if time.time() > record["deadline"]:
                raise TimeoutError(f"{role} exceeded its original phase deadline")
            for attempt in range(3):
                try:
                    status = await self.client.get_background_job(sandbox, bg)
                    await self.sync(sandbox, remote, local)
                    break
                except Exception as exc:
                    from prime_sandboxes import APIError
                    if isinstance(exc, APIError) and re.fullmatch(r"Background job [\w-]+ exited without recording an exit code", str(exc)):
                        record["exit_status_missing"] = True
                        record["status_error"] = self.redact(str(exc))
                        save(trial / "prime.json", state)
                        # This is a terminal failure of one job, not a transient
                        # connection loss. Preserve its partial work and let the
                        # other queued tasks proceed; never retry its solution here.
                        raise BackgroundExitStatusMissing(str(exc)) from exc
                    if not isinstance(exc, (APIError, ConnectionError, TimeoutError, OSError)) or getattr(exc, "status_code", None) in (400, 401, 402, 403, 404):
                        raise
                    if attempt == 2:
                        raise MonitoringInterrupted("Cloud monitoring interrupted; resume this coordinator to reattach to the same task") from exc
                    self.check_cancel()
                    await asyncio.sleep(2 ** attempt if self.poll else 0)
            state["heartbeat"] = now()
            save(trial / "prime.json", state)
            if status.completed:
                # Drain files larger than one polling chunk before collecting grades.
                while True:
                    before = sum(p.stat().st_size for p in Path(local).rglob("*") if p.is_file())
                    await self.sync(sandbox, remote, local)
                    after = sum(p.stat().st_size for p in Path(local).rglob("*") if p.is_file())
                    if before == after:
                        break
                record["finished_at"], record["exit_code"] = now(), status.exit_code
                save(trial / "prime.json", state)
                return status.exit_code
            await asyncio.sleep(self.poll)

    async def trial(self, trial):
        if (trial / "result.json").exists():
            state = read_json(trial / "prime.json")
            for role in ["agent", "verifier"]:
                await self.delete(trial, state, role)
            state.pop("cleanup_errors", None)
            save(trial / "prime.json", state)
            return  # graded and failed attempts are immutable, including on resume.
        import decorum_pier
        from decorum_pier.agent import KERNEL, OPT, stage_tree
        runtime_dir = self.job / ".runtime"
        state = read_json(trial / "prime.json")
        cfg = read_json(trial / "config.json")
        task = Path(cfg["task"]["path"])
        result = {"task_name": task.name, "config": cfg, "backend": "prime", "started_at": state.get("started_at") or now(),
                  "verifier_result": None, "exception_info": None}
        state["started_at"] = result["started_at"]
        interrupted = False
        def phase(name):
            state["phase"] = name
            save(trial / "prime.json", state)
        try:
            self.check_cancel()
            if package_hash(runtime_dir) != self.cfg["runtime_sha256"]:
                raise RuntimeError("Runtime snapshot changed; refusing to run different code")
            if package_hash(task) != state["task_sha256"]:
                raise RuntimeError("Task snapshot changed; refusing to evaluate different inputs")
            tc = tomllib.loads((task / "task.toml").read_text())
            resources = tc["environment"]
            ag = cfg["agent"]
            kw = dict(ag["kwargs"])
            kw["wall_clock_sec"] = tc["agent"]["timeout_sec"] - 120
            class_name = ag["import_path"].split(":")[-1]
            if class_name not in AGENT_CLASSES.values():
                raise ValueError("Unsupported Prime agent class: " + class_name)
            cls = getattr(decorum_pier, class_name)
            adapter = cls(logs_dir=trial / "agent", model_name=ag["model_name"], **kw)
            adapter.runtime_dir = runtime_dir / "kernel"
            model_env = {}
            from decorum_pier.agent import PROVIDERS
            if not kw.get("faux"):
                for model in adapter._models():
                    for key in PROVIDERS[model.split("/")[0]][1]:
                        if not self.env.get(key):
                            raise ValueError(f"Missing credential: {key}")
                        model_env[key] = self.env[key]
            phase("preparing image")
            image = state.get("image") or await self.image(resources["docker_image"], trial=trial, state=state)
            state["image"] = image
            if not state.get("patch_saved"):
                phase("provisioning")
                sandbox = await self.sandbox(trial, state, "agent", image, resources, model_env)
                if "agent" not in state["jobs"]:
                    phase("installing")
                    for index, step in enumerate(adapter.install_spec().steps):
                        await self.checked(sandbox, "bash -c " + shlex.quote(step.run), timeout=900,
                                           log=trial / "setup" / f"install-{index}.txt")
                    with tempfile.TemporaryDirectory() as tmp:
                        import shutil
                        stage = Path(tmp)
                        stage_tree(stage, runtime_dir)
                        shutil.copy(adapter.rulebook_path, stage / "rulebook.yaml")
                        (stage / "instruction.md").write_text((task / "instruction.md").read_text())
                        await self.upload_tree(sandbox, stage, REMOTE)
                    await self.checked(sandbox, f"ln -sfn {OPT}/deps/node_modules {KERNEL}/node_modules && mkdir -p {OUT} && "
                        f"{OPT}/node/bin/node -e " + shlex.quote(f"import('{KERNEL}/src/rulebook.ts').then(m => m.loadRulebook('{REMOTE}/rulebook.yaml'))"))
                    state["base_sha"] = (await self.checked(sandbox, "cd /app && git rev-parse HEAD")).strip()
                    await self.network(sandbox, adapter.network_allowlist().domains)
                phase("running")
                # Prime wraps the supplied command in a POSIX subshell, where $$
                # can still refer to its parent. An explicit bash process gives
                # us the actual PID that exec replaces with the Node runtime.
                command = shlex.join(["bash", "-c", "echo $$ > /tmp/decorum-agent.pid; exec " + adapter._command()])
                rc = await self.run_background(trial, state, "agent", sandbox,
                    command + f" > {OUT}/stdout.txt 2>&1", tc["agent"]["timeout_sec"], OUT, trial / "agent/decorum",
                    env={"PI_OFFLINE": "1", "PI_TELEMETRY": "0"})
                result["agent_execution"] = {k: state["jobs"]["agent"][k] for k in ["started_at", "finished_at"]}
                if rc:
                    raise RuntimeError(f"Decorum exited {rc}; see agent/decorum/stdout.txt")
                phase("capturing patch")
                await self.capture_patch(trial, state, sandbox)
            await self.delete(trial, state, "agent")
            async with self.grades:
                self.check_cancel()
                phase("verifying")
                sandbox = await self.sandbox(trial, state, "verifier", image, resources)
                if "verifier" not in state["jobs"]:
                    await self.network(sandbox, ["*"])
                    await self.client.upload_file(sandbox, "/tmp/decorum-model.patch", str(trial / "model.patch"))
                    # A solver may legitimately make no changes. Evaluate the
                    # baseline in that case instead of failing git apply on an empty diff.
                    if (trial / "model.patch").stat().st_size:
                        await self.checked(sandbox, "cd /app && git apply --binary /tmp/decorum-model.patch")
                    await self.upload_tree(sandbox, task / "tests", "/tests")
                    await self.checked(sandbox, "mkdir -p /logs/verifier && chmod -R a+rX /tests")
                await self.run_background(trial, state, "verifier", sandbox,
                    "bash /tests/test.sh > /logs/verifier/test-stdout.txt 2>&1", tc["verifier"]["timeout_sec"],
                    "/logs/verifier", trial / "verifier")
                result["verifier"] = {k: state["jobs"]["verifier"][k] for k in ["started_at", "finished_at"]}
                reward, counts = verified_reward(task, trial / "verifier")
                result["verifier_result"] = {"rewards": {"reward": reward}}
                save(trial / "verifier/reward.json", {"reward": reward, "graded_by": "prime", **counts})
                phase("finished")
        except MonitoringInterrupted:
            interrupted = True
            self.monitoring_interrupted = True
            phase("monitoring interrupted")
        except Exception as exc:
            # No task-level retry, and no conversion of missing output into a failed assertion.
            result["exception_info"] = {"exception_type": type(exc).__name__, "exception_message": self.redact(str(exc))}
            agent = state["sandboxes"].get("agent", {})
            if state.get("base_sha") and not state.get("patch_saved") and agent and not agent.get("deleted"):
                try:
                    await self.checked(agent["id"], 'if [ -f /tmp/decorum-agent.pid ]; then kill -TERM "$(cat /tmp/decorum-agent.pid)" 2>/dev/null || true; sleep 2; fi')
                    await self.sync(agent["id"], OUT, trial / "agent/decorum")
                    await self.capture_patch(trial, state, agent["id"])
                except Exception as capture_error:
                    state["capture_error"] = self.redact(str(capture_error))
            phase("cancelled" if isinstance(exc, Cancelled) else "failed")
        finally:
            if not interrupted:
                for role in ["agent", "verifier"]:
                    try:
                        await self.delete(trial, state, role)
                    except Exception as exc:
                        state.setdefault("cleanup_errors", []).append(self.redact(str(exc)))
                        save(trial / "prime.json", state)
                for role, field in [("agent", "agent_execution"), ("verifier", "verifier")]:
                    timing = state["jobs"].get(role, {})
                    if timing.get("finished_at"):
                        result[field] = {k: timing[k] for k in ["started_at", "finished_at"]}
                result["finished_at"] = now()
                save(trial / "result.json", result)

    def redact(self, text, *, limit=3000):
        for key, value in self.env.items():
            if value and (key.endswith("_KEY") or key.endswith("_TOKEN")):
                text = text.replace(value, "[redacted]")
        return text if limit is None else text[:limit]

    async def run(self):
        # A process lock prevents two coordinators resuming the same run concurrently.
        with (self.job / "coordinator.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            heartbeat_path = self.job / "coordinator.json"
            def heartbeat(exited=False):
                save(heartbeat_path, {"pid": os.getpid(), "heartbeat": now(), "exited_at": now() if exited else None})
            async def keep_alive():
                while True:
                    await asyncio.sleep(max(self.poll, 0.1))
                    heartbeat()
            heartbeat()
            monitor = asyncio.create_task(keep_alive())
            try:
                pending = asyncio.Queue()
                trials = sorted(p.parent for p in self.job.glob("*/config.json"))
                for t in trials:
                    pending.put_nowait(t)
                async def worker():
                    while not pending.empty() and not self.monitoring_interrupted:
                        try:
                            t = pending.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                        await self.trial(t)
                await asyncio.gather(*(worker() for _ in range(min(self.cfg["n_concurrent_trials"], len(trials)))))
                r = read_json(self.job / "result.json")
                unfinished = sum(not (t / "result.json").exists() for t in trials)
                r["finished_at"] = None if unfinished else now()
                queued = sum((read_json(t / "prime.json") or {}).get("phase") == "queued" for t in trials)
                r["stats"] = {"n_pending_trials": queued, "n_running_trials": unfinished - queued,
                              "n_cancelled_trials": sum((read_json(t / "prime.json") or {}).get("phase") == "cancelled" for t in trials)}
                save(self.job / "result.json", r)
            finally:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
                heartbeat(exited=True)


def recover_unstarted_image_quota(job):
    """Explicit recovery of image-admission failures with no solution ever started.

    All graded results and every task with an agent job, sandbox, patch or trace
    remain immutable. Preserve the full original error before requeueing.
    """
    job = Path(job)
    recovered = []
    with (job / "coordinator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for result_path in job.glob("*/result.json"):
            trial = result_path.parent
            result = read_json(result_path) or {}
            state = read_json(trial / "prime.json") or {}
            message = (result.get("exception_info") or {}).get("exception_message", "")
            if "Image limit exceeded" not in message or result.get("verifier_result") is not None:
                continue
            if state.get("jobs") or state.get("sandboxes") or state.get("base_sha") or (trial / "model.patch").exists() or any((trial / "agent").rglob("*.jsonl")):
                continue
            archive = trial / "infrastructure-errors" / (uuid.uuid4().hex + ".json")
            save(archive, {"recovered_at": now(), "reason": "image quota admission failed before any agent attempt", "result": result, "prime_state": state})
            state.setdefault("infrastructure_recoveries", []).append({"at": now(), "archive": str(archive.relative_to(trial))})
            state.update(phase="queued", started_at=None)
            save(trial / "prime.json", state)
            result_path.unlink()
            recovered.append(trial.name)
    return recovered


def verified_reward(task, verifier):
    config = json.loads((task / "tests/config.json").read_text())
    groups = {}
    for k in ["fail_to_pass", "pass_to_pass"]:
        v = config[k]
        groups[k] = set(ast.literal_eval(v) if isinstance(v, str) else v)
    required = groups["fail_to_pass"] | groups["pass_to_pass"]
    output = json.loads((verifier / "output.json").read_text())
    tests = output["tests"]
    if not required or not tests:
        raise RuntimeError("Verifier produced no usable test results; no solution grade assigned")
    passed = {t["name"] for t in tests if t["status"] == "PASSED"}
    failed = {t["name"] for t in tests if t["status"] != "PASSED"}
    reward = float((verifier / "reward.txt").read_text().strip())
    expected = float(required <= passed and not required.intersection(failed))
    if reward not in (0, 1) or reward != expected:
        raise RuntimeError("Verifier reward disagrees with its required test evidence")
    return reward, {"f2p_total": len(groups["fail_to_pass"]), "f2p_passed": len(groups["fail_to_pass"] & passed),
                    "p2p_total": len(groups["pass_to_pass"]), "p2p_passed": len(groups["pass_to_pass"] & passed)}


async def main_async(job, e):
    from prime_sandboxes import AsyncSandboxClient, AsyncImageClient, AsyncAPIClient
    api = AsyncAPIClient(api_key=e["PRIME_API_KEY"])
    async with AsyncSandboxClient(api_key=e["PRIME_API_KEY"]) as client:
        coordinator = Coordinator(job, client, AsyncImageClient(api), e)
        loop = asyncio.get_running_loop()
        for sig in [signal.SIGINT, signal.SIGTERM]:
            loop.add_signal_handler(sig, setattr, coordinator, "cancelled", True)
        try:
            await coordinator.run()
        finally:
            await api.aclose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--recover-unstarted-images", action="store_true", help="Explicitly requeue only image-quota failures that never started an agent; requires --resume")
    args = parser.parse_args()
    if args.recover_unstarted_images and not args.resume:
        parser.error("--recover-unstarted-images requires --resume")
    e = settings()
    if not e.get("PRIME_API_KEY"):
        raise ValueError("PRIME_API_KEY is not configured")
    job = args.resume or create_plan(e)
    if args.recover_unstarted_images:
        print("Recovered pre-agent image admission failures: " + json.dumps(recover_unstarted_image_quota(job)), flush=True)
    print(f"Prime run: {job}; resume with {sys.executable} {__file__} --resume {job}", flush=True)
    asyncio.run(main_async(job, e))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Prime runner: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
