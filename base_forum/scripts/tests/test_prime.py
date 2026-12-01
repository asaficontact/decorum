"""Cloud lifecycle contracts against the real pinned SDK models, without paid calls."""
import asyncio
import base64
import json
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_prime as rp
pytest.importorskip("prime_sandboxes", reason="install decorum-pier[prime] to run cloud contracts")
from prime_sandboxes import BackgroundJob, BackgroundJobStatus, CommandResponse, ReadFileResponse


def plan(tmp_path, n=1, concurrency=3):
    root = tmp_path / "source/v2/tasks"
    for i in range(n):
        task = root / f"instance_task{i}"
        (task / "tests").mkdir(parents=True)
        (task / "task.toml").write_text('''[agent]
timeout_sec=3000
[verifier]
timeout_sec=3000
[environment]
docker_image="prime/test/base:v1"
cpus=1
memory_mb=4096
storage_mb=10240
''')
        (task / "instruction.md").write_text("Do the task")
        (task / "tests/config.json").write_text(json.dumps({"fail_to_pass": ["target"], "pass_to_pass": ["regression"]}))
        (task / "tests/test.sh").write_text("echo verifier")
    listing = tmp_path / "tasks.tsv"
    listing.write_text("task\n" + "\n".join(p.name for p in sorted(root.iterdir())))
    env = {"PRIME_API_KEY": "secret-prime-key", "SWEPRO_DIR": str(root.parents[1]),
           "TASKS": str(listing), "JOBS_DIR": str(tmp_path / "jobs"), "FAUX": "smoke",
           "JOB_NAME": "prime-test", "CONCURRENCY": str(concurrency), "MIN_WORKERS": "4", "MAX_WORKERS": "4"}
    return rp.create_plan(env), env


class FakePrime:
    def __init__(self, reward=1, empty=False):
        self.requests = []
        self.files = {}
        self.deleted = []
        self.background = []
        self.networks = []
        self.commands = []
        self.uploads = []
        self.reward, self.empty = reward, empty
        self.active, self.peak = 0, 0
        self.fail_delete_once = False

    async def create(self, request):
        self.requests.append(request)
        name = f"sb-{len(self.requests)}"
        self.files[name] = {}
        self.active += 1
        self.peak = max(self.peak, self.active)
        return NS(id=name)

    async def list(self, **kw):
        return NS(total=self.active)

    async def wait_for_creation(self, sandbox):
        await asyncio.sleep(0.001)

    async def execute_command(self, sandbox, command, **kw):
        self.commands.append(command)
        if rp.TAIL_SCRIPT in command or command.startswith("python3 -c "):
            args = shlex.split(command)
            root, offsets = args[-2], json.loads(args[-1])
            out = json.dumps([{"path": p.removeprefix(root + "/"), "offset": offsets.get(p.removeprefix(root + "/"), 0),
                               "data": base64.b64encode(raw[offsets.get(p.removeprefix(root + "/"), 0):]).decode()}
                              for p, raw in self.files[sandbox].items() if p.startswith(root + "/")])
        elif "git rev-parse HEAD" in command:
            out = "a" * 40 + "\n"
        elif "git diff --cached --binary" in command:
            self.files[sandbox]["/tmp/decorum-model.patch"] = b"original solution patch\n"
            out = ""
        else:
            out = ""
        return CommandResponse(stdout=out, stderr="", exit_code=0)

    async def upload_file(self, sandbox, remote, local):
        self.files[sandbox][remote] = Path(local).read_bytes()
        self.uploads.append((sandbox, remote))

    async def download_file(self, sandbox, remote, local):
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        Path(local).write_bytes(self.files[sandbox][remote])

    async def read_file(self, sandbox, remote, offset=0, length=None, **kw):
        raw = self.files[sandbox][remote]
        return ReadFileResponse(content=raw[offset:offset + (length or len(raw))].decode(),
                                size=len(raw), total_size=len(raw), offset=offset)

    async def set_network(self, sandbox, **kw):
        self.networks.append((sandbox, kw))
        return NS(applied=True)

    async def start_background_job(self, sandbox, command, **kw):
        self.background.append((sandbox, command, kw))
        return BackgroundJob(job_id=str(len(self.background)), sandbox_id=sandbox,
            stdout_log_file="/tmp/out", stderr_log_file="/tmp/err", exit_file="/tmp/exit")

    async def get_background_job(self, sandbox, bg):
        if sandbox == self.background[int(bg.job_id) - 1][0] and "bash /tests/test.sh" in self.background[int(bg.job_id) - 1][1]:
            tests = [] if self.empty else [{"name": "target", "status": "PASSED" if self.reward else "FAILED"},
                                          {"name": "regression", "status": "PASSED"}]
            self.files[sandbox]["/logs/verifier/output.json"] = json.dumps({"tests": tests}).encode()
            self.files[sandbox]["/logs/verifier/reward.txt"] = str(self.reward).encode()
        else:
            self.files[sandbox][rp.OUT + "/summary.json"] = json.dumps({"mode": "forum", "cost_usd": 0,
                "models": {}, "rulebook": {}, "end_reason": "authority_done", "agents": []}).encode()
            self.files[sandbox][rp.OUT + "/forum.jsonl"] = b'{"seq":1,"kind":"note","agent":"authority","text":"working"}\n'
        return BackgroundJobStatus(job_id=bg.job_id, completed=True, exit_code=0)

    async def delete(self, sandbox):
        if self.fail_delete_once:
            self.fail_delete_once = False
            raise RuntimeError("temporary cleanup failure")
        if sandbox not in self.deleted:
            self.deleted.append(sandbox)
            self.active -= 1


def run(job, env, client):
    asyncio.run(rp.Coordinator(job, client, None, env, poll=0).run())


def test_complete_cloud_lifecycle_isolates_verifier_and_preserves_attempt(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    run(job, env, client)
    trial = next(job.glob("instance_*"))
    result = rp.read_json(trial / "result.json")
    assert rp.read_json(job / "config.json")["job_name"] == job.name
    assert rp.read_json(job / "coordinator.json")["exited_at"]
    assert result["verifier_result"]["rewards"]["reward"] == 1
    assert result["exception_info"] is None
    assert len(client.requests) == 2 and client.requests[0].secrets == {}
    assert client.requests[1].secrets == {}
    assert client.requests[0].cpu_cores == 1 and client.requests[0].memory_gb == 4
    assert client.requests[0].disk_size_gb == 10
    assert client.requests[0].idempotency_key != client.requests[1].idempotency_key
    assert client.deleted == ["sb-1", "sb-2"]
    assert client.peak == 1, "agent box is destroyed before the fresh verifier exists"
    assert (trial / "model.patch").read_bytes() == b"original solution patch\n"
    assert (trial / "agent/decorum/forum.jsonl").exists()
    assert ("sb-1", {"allow": ["api.moonshot.ai"]}) in client.networks
    assert ("sb-2", {"allow": ["*"]}) in client.networks
    assert all(remote.startswith(rp.REMOTE) for sb, remote in client.uploads if sb == "sb-1")
    assert any(remote.startswith("/tests/") for sb, remote in client.uploads if sb == "sb-2")
    assert not any("secret-prime-key" in p.read_text(errors="replace") for p in job.rglob("*") if p.is_file())
    before = len(client.background)
    run(job, env, client)
    assert len(client.background) == before, "resume must never rerun a completed solution"


def test_real_test_failure_stays_failed_and_is_never_retried(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime(reward=0)
    run(job, env, client)
    trial = next(job.glob("instance_*"))
    assert rp.read_json(trial / "result.json")["verifier_result"]["rewards"]["reward"] == 0
    run(job, env, client)
    assert len(client.background) == 2


def test_empty_output_is_an_infrastructure_error_not_an_assertion_failure(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime(empty=True)
    run(job, env, client)
    result = rp.read_json(next(job.glob("instance_*")) / "result.json")
    assert result["verifier_result"] is None
    assert "no usable test results" in result["exception_info"]["exception_message"]
    assert len(client.deleted) == 2


def test_missing_background_exit_is_preserved_without_stranding_queued_tasks(tmp_path):
    from prime_sandboxes import APIError
    job, env = plan(tmp_path, n=2, concurrency=1)
    client = FakePrime()
    original = client.get_background_job
    async def missing_exit(sandbox, bg):
        if bg.job_id == "1":
            raise APIError("Background job deadbeef exited without recording an exit code")
        return await original(sandbox, bg)
    client.get_background_job = missing_exit
    run(job, env, client)
    trials = sorted(job.glob("instance_*"))
    failure = rp.read_json(trials[0] / "result.json")
    assert failure["exception_info"]["exception_type"] == "BackgroundExitStatusMissing"
    assert failure["verifier_result"] is None
    assert rp.read_json(trials[0] / "prime.json")["jobs"]["agent"]["exit_status_missing"] is True
    assert (trials[0] / "model.patch").exists(), "partial output remains auditable"
    assert rp.read_json(trials[1] / "result.json")["verifier_result"]["rewards"]["reward"] == 1
    assert len(client.background) == 3, "one first attempt, then the next task and its verifier"
    run(job, env, client)
    assert len(client.background) == 3, "resume does not turn the infrastructure error into a new solve"


def test_unchanged_solution_is_still_evaluated_without_git_apply(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime(reward=0)
    original = client.execute_command
    async def empty_patch(sandbox, command, **kwargs):
        response = await original(sandbox, command, **kwargs)
        if "git diff --cached --binary" in command:
            client.files[sandbox]["/tmp/decorum-model.patch"] = b""
        return response
    client.execute_command = empty_patch
    run(job, env, client)
    result = rp.read_json(next(job.glob("instance_*")) / "result.json")
    assert result["exception_info"] is None and result["verifier_result"]["rewards"]["reward"] == 0
    assert not any("git apply" in command for command in client.commands)
    assert len(client.background) == 2


def test_runtime_mutation_is_an_explicit_infrastructure_error(tmp_path):
    job, env = plan(tmp_path)
    (job / ".runtime/kernel/package.json").write_text("{}")
    client = FakePrime()
    run(job, env, client)
    result = rp.read_json(next(job.glob("instance_*")) / "result.json")
    assert not client.requests and result["verifier_result"] is None
    assert "Runtime snapshot changed" in result["exception_info"]["exception_message"]


def test_concurrency_is_rolling_and_bounded_at_thirty(tmp_path):
    job, env = plan(tmp_path, n=61, concurrency=30)
    client = FakePrime()
    run(job, env, client)
    assert client.peak <= 30
    assert len(client.requests) == 122
    assert all(rp.read_json(p)["verifier_result"] for p in job.glob("*/result.json"))


def test_cancelled_queue_starts_no_solution(tmp_path):
    job, env = plan(tmp_path, n=3)
    (job / "cancel.request").touch()
    client = FakePrime()
    run(job, env, client)
    assert not client.requests
    assert all(rp.read_json(p)["exception_info"]["exception_type"] == "Cancelled" for p in job.glob("*/result.json"))


def test_snapshot_mutation_is_detected_before_any_execution(tmp_path):
    job, env = plan(tmp_path)
    task = next((job / ".tasks").iterdir())
    (task / "instruction.md").write_text("changed")
    client = FakePrime()
    run(job, env, client)
    assert not client.requests
    assert "snapshot changed" in rp.read_json(next(job.glob("instance_*")) / "result.json")["exception_info"]["exception_message"]


def test_grade_cannot_disagree_with_required_test_evidence(tmp_path):
    job, _ = plan(tmp_path)
    task = next((job / ".tasks").iterdir())
    verifier = tmp_path / "verifier"
    verifier.mkdir()
    (verifier / "reward.txt").write_text("1")
    (verifier / "output.json").write_text(json.dumps({"tests": [{"name": "target", "status": "FAILED"}]}))
    with pytest.raises(RuntimeError, match="disagrees"):
        rp.verified_reward(task, verifier)


def test_incremental_trace_collection_does_not_duplicate_bytes(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    client.files["s"] = {rp.OUT + "/forum.jsonl": b"first\n"}
    c = rp.Coordinator(job, client, None, env)
    target = tmp_path / "trace"
    asyncio.run(c.sync("s", rp.OUT, target))
    client.files["s"][rp.OUT + "/forum.jsonl"] += b"second\n"
    asyncio.run(c.sync("s", rp.OUT, target))
    asyncio.run(c.sync("s", rp.OUT, target))
    assert (target / "forum.jsonl").read_text() == "first\nsecond\n"


def test_resume_reattaches_existing_agent_without_launching_it_again(tmp_path):
    job, env = plan(tmp_path)
    trial = next(job.glob("instance_*"))
    client = FakePrime()
    client.files["sb-1"] = {}
    client.active = 1
    # Simulate a coordinator that died after persisting its background-job handle.
    from prime_sandboxes import CreateSandboxRequest
    client.requests.append(CreateSandboxRequest(name="original", docker_image="prime/test/base:v1"))
    client.background.append(("sb-1", "original authority process", {}))
    state = rp.read_json(trial / "prime.json")
    state.update(image="prime/test/base:v1", base_sha="a" * 40,
                 sandboxes={"agent": {"id": "sb-1", "deleted": False}},
                 jobs={"agent": {"handle": BackgroundJob(job_id="1", sandbox_id="sb-1", stdout_log_file="/tmp/out", stderr_log_file="/tmp/err", exit_file="/tmp/exit").model_dump(),
                                 "started_at": rp.now(), "deadline": 9999999999}})
    rp.save(trial / "prime.json", state)
    run(job, env, client)
    assert len(client.background) == 2
    assert "bash /tests/test.sh" in client.background[-1][1]
    assert rp.read_json(trial / "result.json")["verifier_result"]["rewards"]["reward"] == 1


@pytest.mark.parametrize("changes", [{"CONCURRENCY": "31"}, {"RETRIES": "1"}, {"PRIME_API_KEY": ""}, {"BENCHMARK": "deepswe"}])
def test_invalid_plan_is_rejected_without_creating_a_run(tmp_path, changes):
    job, env = plan(tmp_path)
    import shutil
    shutil.rmtree(job)
    with pytest.raises(ValueError):
        rp.create_plan({**env, **changes})
    assert not job.exists()


def test_monitoring_connection_loss_preserves_running_attempt_for_resume(tmp_path):
    job, env = plan(tmp_path, n=3, concurrency=1)
    client = FakePrime()
    original = client.get_background_job
    async def disconnected(*args):
        raise ConnectionError("gateway temporarily unreachable")
    client.get_background_job = disconnected
    run(job, env, client)
    trial = sorted(job.glob("instance_*"))[0]
    assert not (trial / "result.json").exists()
    assert rp.read_json(trial / "prime.json")["phase"] == "monitoring interrupted"
    assert not client.deleted and len(client.background) == 1
    assert rp.read_json(job / "result.json")["stats"]["n_pending_trials"] == 2
    client.get_background_job = original
    run(job, env, client)
    assert len(client.background) == 6, "resume attaches to the original agent and starts only its verifier plus the untouched queue"
    assert rp.read_json(trial / "result.json")["verifier_result"]["rewards"]["reward"] == 1


def test_active_cancellation_retains_patch_and_never_starts_verification(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    original = client.get_background_job
    async def cancel(sandbox, bg):
        await original(sandbox, bg)
        (job / "cancel.request").touch()
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    client.get_background_job = cancel
    run(job, env, client)
    trial = next(job.glob("instance_*"))
    assert (trial / "model.patch").exists()
    assert len(client.background) == 1 and len(client.deleted) == 1
    assert rp.read_json(trial / "result.json")["verifier_result"] is None


def test_cloud_import_cache_is_scoped_to_account_and_pinned_source(tmp_path, monkeypatch):
    job, env = plan(tmp_path)
    monkeypatch.setattr(rp, "pinned_source", lambda s: s + "@sha256:" + "c" * 64)
    class Images:
        def __init__(self): self.calls = []
        async def transfer_image(self, source, **kw):
            self.calls.append((source, kw))
            return NS(full_image_path="prime/account/image:v1", build_id="build-1")
        async def get_build_status(self, build):
            return {"status": "COMPLETED"}
    images = Images()
    async def check():
        c = rp.Coordinator(job, FakePrime(), images, env)
        assert await c.image("ghcr.io/org/image:tag") == "prime/account/image:v1"
        await c.image("ghcr.io/org/image:tag")
        assert len(images.calls) == 1
        c = rp.Coordinator(job, FakePrime(), images, {**env, "PRIME_API_KEY": "different-account"})
        await c.image("ghcr.io/org/image:tag")
        assert len(images.calls) == 2
        assert all("@sha256:" in source for source, _ in images.calls)
    asyncio.run(check())


def test_image_quota_evicts_unused_cache_but_pins_pending_verifier(tmp_path,monkeypatch):
    import hashlib
    from prime_sandboxes import APIError
    job,env=plan(tmp_path)
    trial=next(job.glob("instance_*"))
    busy="prime/account/decorum-"+"a"*24+":v1"
    unused="prime/account/decorum-"+"b"*24+":v1"
    state=rp.read_json(trial/"prime.json");state.update(image=busy,phase="verifying",sandboxes={"agent":{"image":busy,"deleted":True}});rp.save(trial/"prime.json",state)
    prefix=hashlib.sha256(env["PRIME_API_KEY"].encode()).hexdigest()[:16]+":personal:"
    cache={prefix+"busy":{"image":busy,"source":"busy","ready":True},prefix+"unused":{"image":unused,"source":"unused","ready":True}}
    rp.save(job.parent/".prime-images.json",cache)
    class Images:
        def __init__(self):self.refs={busy,unused};self.deleted=[];self.client=self
        async def transfer_image(self,source,**kwargs):
            if len(self.refs)>=2:raise APIError("HTTP 429: Image limit exceeded. Personal has 2 images and this source build would exceed the maximum of 2.")
            image="prime/account/"+kwargs['image_name']+":v1";self.refs.add(image);return NS(full_image_path=image,build_id="new-build")
        async def list(self,**kwargs):
            return NS(total_count=len(self.refs),data=[NS(display_ref=ref,image_name=ref.split('/')[-1].split(':')[0],image_tag="v1") for ref in self.refs])
        async def request(self,method,path,**kwargs):
            assert method=="DELETE";ref="prime/account/"+path.split('/')[-2]+":v1";self.refs.remove(ref);self.deleted.append(ref);return {"success":True}
        async def get_build_status(self,build):return {"status":"COMPLETED"}
    async def no_delay(*args):pass
    monkeypatch.setattr(rp,"pinned_source",lambda s:s)
    monkeypatch.setattr(rp.asyncio,"sleep",no_delay)
    client=FakePrime()
    async def fleet(**kwargs):return NS(total=0,sandboxes=[])
    client.list=fleet;images=Images();coordinator=rp.Coordinator(job,client,images,env,poll=0)
    result=asyncio.run(coordinator.image("ghcr.io/org/new:tag"))
    assert images.deleted==[unused] and busy in images.refs and result in images.refs
    assert coordinator.image_limit==2 and len(images.refs)==2


def test_explicit_image_quota_recovery_preserves_original_error_and_starts_only_one_agent(tmp_path):
    job,env=plan(tmp_path);trial=next(job.glob("instance_*"))
    original={"verifier_result":None,"exception_info":{"exception_type":"APIError","exception_message":"HTTP 429: Image limit exceeded. Maximum of 10"}}
    rp.save(trial/"result.json",original)
    state=rp.read_json(trial/"prime.json");state['phase']='failed';rp.save(trial/"prime.json",state)
    assert rp.recover_unstarted_image_quota(job)==[trial.name]
    assert not (trial/"result.json").exists()
    archived=rp.read_json(next((trial/"infrastructure-errors").glob('*.json')))
    assert archived['result']==original and rp.read_json(trial/"prime.json")['phase']=='queued'
    client=FakePrime();run(job,env,client)
    assert len(client.background)==2 and rp.read_json(trial/"result.json")['verifier_result']['rewards']['reward']==1


@pytest.mark.parametrize("started,graded",[(True,False),(False,True)])
def test_image_recovery_never_retries_a_started_or_graded_solution(tmp_path,started,graded):
    job,_=plan(tmp_path);trial=next(job.glob("instance_*"))
    result={"verifier_result":{"rewards":{"reward":0}} if graded else None,"exception_info":{"exception_message":"Image limit exceeded"}}
    rp.save(trial/"result.json",result)
    if started:
        state=rp.read_json(trial/"prime.json");state['jobs']={'agent':{'handle':'original'}};rp.save(trial/"prime.json",state)
    assert rp.recover_unstarted_image_quota(job)==[]
    assert rp.read_json(trial/"result.json")==result


def test_image_import_waits_for_vm_build_completion(tmp_path, monkeypatch):
    job, env = plan(tmp_path)
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    class Images:
        def __init__(self): self.statuses = ["PENDING", "BUILDING", "COMPLETED"]; self.polls = 0
        async def transfer_image(self, *args, **kwargs):
            return NS(full_image_path="prime/account/ready:v1", build_id="build-1")
        async def get_build_status(self, build):
            self.polls += 1
            return {"status": self.statuses.pop(0)}
    images = Images()
    image = asyncio.run(rp.Coordinator(job, FakePrime(), images, env, poll=0).image("ghcr.io/org/task:tag"))
    assert image == "prime/account/ready:v1" and images.polls == 3
    assert all(entry["ready"] for entry in rp.read_json(job.parent / ".prime-images.json").values())


def test_prime_shell_dispatch_never_requires_local_docker(tmp_path):
    import subprocess
    fake = tmp_path / "python"
    marker = tmp_path / "called"
    fake.write_text(f'#!/bin/sh\necho "$*" > {shlex.quote(str(marker))}\n')
    fake.chmod(0o755)
    r = subprocess.run(["/bin/bash", str(rp.BASE / "scripts/run_baseline.sh")],
                       env={"PATH": "/usr/bin:/bin", "BACKEND": "prime", "DATASET": "named-cloud-set", "DECORUM_PRIME_PYTHON": str(fake)},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "run_prime.py" in marker.read_text()


def test_named_dataset_is_resolved_snapshotted_and_recorded_for_prime(tmp_path, monkeypatch):
    import datasets
    import shutil
    job, env = plan(tmp_path, n=3, concurrency=10)
    ids=rp.read_json(job / "config.json")["datasets"][0]["task_names"]
    shutil.rmtree(job)
    monkeypatch.setattr(datasets, "DATASETS_DIR", tmp_path / "named-datasets")
    ds=datasets.save_dataset("Cloud trio", "swebenchpro", ids)
    env={k:v for k,v in env.items() if k != "TASKS"}
    env["DATASET"]=ds["slug"]
    job=rp.create_plan(env)
    cfg=rp.read_json(job / "config.json")
    assert cfg["n_concurrent_trials"] == 10
    assert cfg["datasets"][0]["task_names"] == ids
    assert cfg["agents"][0]["kwargs"]["dataset"] == datasets.ref_of(ds)
    assert rp.read_json(job / "dataset.json")["hash"] == ds["hash"]
    client=FakePrime()
    run(job,env,client)
    assert len(client.background) == 6
    assert all(rp.read_json(p)["verifier_result"]["rewards"]["reward"] == 1 for p in job.glob("*/result.json"))


@pytest.mark.parametrize("override", [{"TASKS":"partial.tsv"}, {"N_TASKS":"1"}, {"BENCHMARK":"deepswe"}])
def test_prime_named_dataset_cannot_be_partially_selected_or_mislabeled(tmp_path,monkeypatch,override):
    import datasets
    import shutil
    job,env=plan(tmp_path)
    ids=rp.read_json(job / "config.json")["datasets"][0]["task_names"]
    shutil.rmtree(job)
    monkeypatch.setattr(datasets,"DATASETS_DIR",tmp_path / "named-datasets")
    ds=datasets.save_dataset("Whole dataset","swebenchpro",ids)
    env={k:v for k,v in env.items() if k != "TASKS"}
    with pytest.raises(ValueError):rp.create_plan({**env,"DATASET":ds["slug"],**override})
    assert not job.exists()


@pytest.mark.parametrize("mode,class_name",[("vote","DecorumVote"),("peer-review","DecorumPeerReview")])
def test_prime_new_modes_preserve_the_requested_agent_class(tmp_path,mode,class_name):
    import shutil
    job,env=plan(tmp_path)
    shutil.rmtree(job)
    env.update(MODE=mode,WORKERS="2",MAX_LIVE_WORKERS="2")
    job=rp.create_plan(env)
    assert rp.read_json(job / "config.json")["agents"][0]["import_path"] == "decorum_pier:"+class_name
    client=FakePrime();run(job,env,client)
    assert f"--mode {mode}" in client.background[0][1]
    assert "--workers 2" in client.background[0][1]
    assert rp.read_json(next(job.glob("*/result.json")))["exception_info"] is None


def test_binary_log_collector_handles_large_utf8_files_and_symlinks(tmp_path):
    import subprocess
    remote = tmp_path / "remote"
    remote.mkdir()
    text = ("📚 café αβγ\n" * 70000).encode()
    (remote / "session.jsonl").write_bytes(text)
    outside = tmp_path / "private.txt"
    outside.write_text("do not collect")
    (remote / "secret.txt").symlink_to(outside)
    offsets, collected = {}, bytearray()
    while True:
        chunks = json.loads(subprocess.check_output([sys.executable, "-c", rp.TAIL_SCRIPT, str(remote), json.dumps(offsets)]))
        if not chunks: break
        for chunk in chunks:
            assert chunk["path"] == "session.jsonl"
            raw = base64.b64decode(chunk["data"])
            collected.extend(raw)
            offsets[chunk["path"]] = chunk["offset"] + len(raw)
    assert bytes(collected) == text


def test_patch_export_replays_new_binary_and_deleted_files_without_touching_index(tmp_path):
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()
    git("init", "-q")
    git("config", "user.email", "test@example.test")
    git("config", "user.name", "test")
    (repo / "old.txt").write_text("old")
    git("add", "-A"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (repo / "old.txt").unlink()
    (repo / "new.bin").write_bytes(bytes(range(256)))
    (repo / "new.txt").write_text("solution")
    before = git("diff", "--cached")
    job, env = plan(tmp_path)
    trial = next(job.glob("instance_*"))
    state = rp.read_json(trial / "prime.json"); state["base_sha"] = base
    class GitClient:
        async def execute_command(self, sandbox, command, **kw):
            command = command.replace("cd /app", "cd " + shlex.quote(str(repo)))
            command = command.replace("/tmp/decorum-patch-index", str(tmp_path / "index"))
            command = command.replace("/tmp/decorum-model.patch", str(tmp_path / "patch"))
            r = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
            return CommandResponse(stdout=r.stdout, stderr=r.stderr, exit_code=r.returncode)
        async def download_file(self, sandbox, remote, local):
            Path(local).write_bytes((tmp_path / "patch").read_bytes())
    asyncio.run(rp.Coordinator(job, GitClient(), None, env).capture_patch(trial, state, "sandbox"))
    assert git("diff", "--cached") == before
    clean = tmp_path / "clean"
    subprocess.run(["git", "clone", "-q", str(repo), str(clean)], check=True)
    subprocess.run(["git", "-C", str(clean), "apply", "--binary", str(trial / "model.patch")], check=True)
    assert (clean / "new.bin").read_bytes() == bytes(range(256))
    assert (clean / "new.txt").read_text() == "solution" and not (clean / "old.txt").exists()


def test_no_management_key_is_injected_into_agent_or_verifier(tmp_path):
    job, env = plan(tmp_path)
    cfg = rp.read_json(job / "config.json")
    cfg["agents"][0]["kwargs"].pop("faux")
    rp.save(job / "config.json", cfg)
    trial = next(job.glob("instance_*"))
    tc = rp.read_json(trial / "config.json")
    tc["agent"]["kwargs"].pop("faux"); rp.save(trial / "config.json", tc)
    client = FakePrime()
    run(job, {**env, "MOONSHOT_API_KEY": "model-key"}, client)
    assert client.requests[0].secrets == {"MOONSHOT_API_KEY": "model-key"}
    assert client.requests[1].secrets == {}
    assert all("PRIME_API_KEY" not in request.secrets for request in client.requests)
    assert all("model-key" not in str(kw) for _, _, kw in client.background)


def fake_decorum(root):
    """A decorum/ folder with M1's subfolders, a non-TypeScript file, and things that must not be snapshotted."""
    from decorum_pier.agent import RUNTIME_DIR
    files = {"kernel/src/main.ts": "// main\n", "kernel/src/rulebook.ts": "// rulebook\n",
             "kernel/src/tools/shared.ts": "// nested\n", "kernel/src/modes/evomas.ts": "// nested\n",
             "kernel/src/templates/manager.njk": "{{ not typescript }}\n",
             "kernel/package.json": (RUNTIME_DIR / "package.json").read_text(),
             "kernel/package-lock.json": (RUNTIME_DIR / "package-lock.json").read_text(),
             "kernel/test/runtime.test.ts": "// not snapshotted\n", "kernel/node_modules/pkg/index.js": "no",
             # the real base-1 rulebook: the adapter accepts the legacy kwarg only with the default version's bytes
             "versions/v000-base/rulebook.yaml": (RUNTIME_DIR.parent / "versions" / "v000-base" / "rulebook.yaml").read_text(),
             "versions/v000-base/rules/thread.post.ts": "// rule\n"}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_prime_snapshot_and_upload_cover_the_tree_the_pier_adapter_stages(tmp_path, monkeypatch):
    # B-4 / Q-M1-9: the snapshot mirrors decorum/ as decorum_pier.agent.stage_tree stages it (from M3 the B-2 layout:
    # kernel/, prompts/, version/), and the coordinator uploads it.
    from decorum_pier import agent
    decorum = fake_decorum(tmp_path / "decorum")
    monkeypatch.setattr(agent, "RUNTIME_DIR", decorum / "kernel")
    staged = agent.stage_tree(tmp_path / "pier-stage", decorum)
    assert {"kernel/src/tools/shared.ts", "kernel/src/modes/evomas.ts", "kernel/src/templates/manager.njk",
            "version/rules/thread.post.ts"} <= set(staged)
    job, env = plan(tmp_path)
    snapshot = sorted(p.relative_to(job / ".runtime").as_posix() for p in (job / ".runtime").rglob("*") if p.is_file())
    assert "kernel/package-lock.json" in staged  # staged since M3, so `hash kernel` in a sandbox covers it (V-3)
    assert snapshot == sorted(staged + ["rulebook.yaml"])
    client = FakePrime()
    run(job, env, client)
    uploaded = sorted(remote[len(rp.REMOTE) + 1:] for sb, remote in client.uploads if sb == "sb-1")
    assert uploaded == sorted(staged + ["instruction.md", "rulebook.yaml"])
    link = next(c for c in client.commands if "ln -sfn" in c)
    assert f"{rp.REMOTE}/kernel/node_modules" in link and f"{rp.REMOTE}/kernel/src/rulebook.ts" in link
    assert f"{rp.REMOTE}/kernel/src/main.ts run" in client.background[0][1]
    # W3.1: the kernel runs the uploaded version folder (the Prime runner's own layout work, W3.4, is deferred)
    assert f"--version-dir {rp.REMOTE}/version " in client.background[0][1] and "--rulebook" not in client.background[0][1]
    assert rp.read_json(next(job.glob("*/result.json")))["exception_info"] is None


def test_prime_snapshot_of_the_repository_holds_every_kernel_source_file(tmp_path):
    from decorum_pier.agent import RUNTIME_DIR
    job, _ = plan(tmp_path)
    src = RUNTIME_DIR / "src"
    expected = sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file())
    assert sorted(p.relative_to(job / ".runtime/kernel/src").as_posix() for p in (job / ".runtime/kernel/src").rglob("*") if p.is_file()) == expected
    for name in ("package.json", "package-lock.json"):
        assert (job / ".runtime/kernel" / name).read_bytes() == (RUNTIME_DIR / name).read_bytes()
    assert (job / ".runtime/version").is_dir() == (RUNTIME_DIR.parent / "versions/v000-base").is_dir()
    # the snapshot's rulebook is the version's own, so the adapter accepts the legacy kwarg (W4.14)
    assert (job / ".runtime/rulebook.yaml").read_bytes() == (RUNTIME_DIR.parent / "versions/v000-base/rulebook.yaml").read_bytes()
