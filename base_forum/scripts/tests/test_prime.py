"""Cloud lifecycle contracts against the real pinned SDK models, without paid calls."""
import asyncio
import base64
import json
import os
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_prime as rp
pytest.importorskip("prime_sandboxes", reason="install decorum-pier[prime] to run cloud contracts")
from prime_sandboxes import BackgroundJob, BackgroundJobStatus, CommandResponse, ReadFileResponse


def make_tasks(tmp_path, n=1):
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
        (task / "solution").mkdir()
        (task / "solution/gold_patch.diff").write_text(f"diff --git a/fix{i}.py b/fix{i}.py\n")
    return root


def plan(tmp_path, n=1, concurrency=3, **extra):
    root = make_tasks(tmp_path, n)
    listing = tmp_path / "tasks.tsv"
    listing.write_text("task\n" + "\n".join(p.name for p in sorted(root.iterdir())))
    env = {"PRIME_API_KEY": "secret-prime-key", "SWEPRO_DIR": str(root.parents[1]),
           "TASKS": str(listing), "JOBS_DIR": str(tmp_path / "jobs"), "FAUX": "smoke",
           "JOB_NAME": "prime-test", "CONCURRENCY": str(concurrency), "MIN_WORKERS": "4", "MAX_WORKERS": "4",
           # never the developer's own ~/.cache/decorum/prime-images.json
           "PRIME_IMAGE_CACHE": str(tmp_path / "user-cache/prime-images.json"), **extra}
    env = {k: v for k, v in env.items() if v is not None}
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
        self.events = []  # (kind, sandbox, detail) in call order
        self.labels = {}
        self.stray = []  # sandboxes the API knows but whose create reply never arrived
        self.reward, self.empty = reward, empty
        self.active, self.peak = 0, 0
        self.fail_delete_once = False
        self.agent_summary = None

    async def create(self, request):
        self.requests.append(request)
        name = f"sb-{len(self.requests)}"
        self.files[name] = {}
        self.labels[name] = list(request.labels)
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.events.append(("create", name, None))
        return NS(id=name)

    async def list(self, labels=None, **kw):
        boxes = [NS(id=i, labels=self.labels.get(i, []), docker_image="prime/test/base:v1")
                 for i in dict.fromkeys(list(self.labels) + self.stray) if i not in self.deleted]
        if labels:
            boxes = [b for b in boxes if set(labels) <= set(b.labels)]
        return NS(total=self.active, sandboxes=boxes)

    async def wait_for_creation(self, sandbox):
        await asyncio.sleep(0.001)

    async def execute_command(self, sandbox, command, **kw):
        self.commands.append(command)
        self.events.append(("exec", sandbox, command))
        if rp.TAIL_SCRIPT in command or command.startswith("python3 -c "):
            args = shlex.split(command)
            root, offsets = args[-2], json.loads(args[-1])
            out = json.dumps([{"path": p.removeprefix(root + "/"), "offset": offsets.get(p.removeprefix(root + "/"), 0),
                               "data": base64.b64encode(raw[offsets.get(p.removeprefix(root + "/"), 0):]).decode()}
                              for p, raw in self.files[sandbox].items() if p.startswith(root + "/")])
        elif "git rev-parse HEAD" in command:
            out = "a" * 40 + "\n"
        elif "final_diff.json" in command:
            self.files[sandbox]["/logs/agent/final.diff"] = b"original solution patch\n"
            self.files[sandbox]["/logs/agent/final_diff.json"] = b'{"schema_version": 1, "bytes": 24}\n'
            out = ""
        elif "git diff --cached --binary" in command:
            self.files[sandbox]["/tmp/decorum-model.patch"] = b"original solution patch\n"
            out = ""
        else:
            out = ""
        return CommandResponse(stdout=out, stderr="", exit_code=0)

    async def upload_file(self, sandbox, remote, local):
        self.files[sandbox][remote] = Path(local).read_bytes()
        self.uploads.append((sandbox, remote))
        self.events.append(("upload", sandbox, remote))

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
        self.events.append(("background", sandbox, command))
        return BackgroundJob(job_id=str(len(self.background)), sandbox_id=sandbox,
            stdout_log_file="/tmp/out", stderr_log_file="/tmp/err", exit_file="/tmp/exit")

    async def get_background_job(self, sandbox, bg):
        if sandbox == self.background[int(bg.job_id) - 1][0] and "bash /tests/test.sh" in self.background[int(bg.job_id) - 1][1]:
            tests = [] if self.empty else [{"name": "target", "status": "PASSED" if self.reward else "FAILED"},
                                          {"name": "regression", "status": "PASSED"}]
            self.files[sandbox]["/logs/verifier/output.json"] = json.dumps({"tests": tests}).encode()
            self.files[sandbox]["/logs/verifier/reward.txt"] = str(self.reward).encode()
        else:
            self.files[sandbox][rp.OUT + "/summary.json"] = json.dumps(self.agent_summary or {"mode": "forum", "cost_usd": 0,
                "models": {}, "rulebook": {}, "end_reason": "authority_done", "agents": []}).encode()
            # what the kernel wrapper writes when the kernel exits (layouts.md 8.5)
            self.files[sandbox][rp.OUT + "/kernel_exit.json"] = b'{"exit_code": 0}\n'
            self.files[sandbox][rp.OUT + "/forum.jsonl"] = b'{"seq":1,"kind":"note","agent":"authority","text":"working"}\n'
        return BackgroundJobStatus(job_id=bg.job_id, completed=True, exit_code=0)

    async def delete(self, sandbox):
        if self.fail_delete_once:
            self.fail_delete_once = False
            raise RuntimeError("temporary cleanup failure")
        if sandbox not in self.deleted:
            self.deleted.append(sandbox)
            if sandbox not in self.stray:
                self.active -= 1
        self.events.append(("delete", sandbox, None))


def run(job, env, client, patience=0.05):
    c = rp.Coordinator(job, client, None, env, poll=0)
    c.monitor_patience = patience
    c.stop_settle = 0
    return asyncio.run(c.run())


def queued(job):
    """The trial folders not started yet: out of view under <job>/.queued/ until their trial starts."""
    return sorted((job / rp.QUEUED_DIR).glob("instance_*"))


def start(job):
    """Move every queued trial folder into place, as a coordinator does when it starts them (a test that simulates
    an earlier coordinator's state)."""
    for t in queued(job):
        t.rename(job / t.name)
    return sorted(job.glob("instance_*"))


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
    assert ("sb-1", {"allow": ["api.openai.com"]}) in client.networks  # the default models: openai/gpt-6-luna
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


def test_a_build_failure_with_every_required_test_missing_is_a_graded_zero(tmp_path):
    """The task's grader ran to its verdict (reward 0, RESULT: FAILED, tests missing): reward 0, not an infra fault."""
    job, _ = plan(tmp_path)
    task = next((job / ".tasks").iterdir())
    verifier = tmp_path / "verifier"
    verifier.mkdir()
    (verifier / "reward.txt").write_text("0")
    (verifier / "output.json").write_text(json.dumps({"tests": []}))
    (verifier / "test-stdout.txt").write_text("Required tests that passed: 0\n\nRESULT: FAILED\nMissing tests: ['target']\n")
    reward, counts = rp.verified_reward(task, verifier)
    assert reward == 0.0 and counts["no_test_results"] is True and counts["f2p_passed"] == 0


@pytest.mark.parametrize("stdout,reward", [("", "0"), ("RESULT: FAILED", None), ("RESULT: PASSED", "0")],
                         ids=["no-verdict", "no-reward-file", "no-failed-verdict"])
def test_empty_results_without_the_graders_failed_verdict_stay_an_infra_fault(tmp_path, stdout, reward):
    job, _ = plan(tmp_path)
    task = next((job / ".tasks").iterdir())
    verifier = tmp_path / "verifier"
    verifier.mkdir()
    if reward is not None:
        (verifier / "reward.txt").write_text(reward)
    (verifier / "output.json").write_text(json.dumps({"tests": []}))
    (verifier / "test-stdout.txt").write_text(stdout)
    with pytest.raises(RuntimeError, match="no usable test results"):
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
    trial = start(job)[0]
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


def test_monitoring_connection_loss_preserves_running_attempt_for_resume_when_asked(tmp_path):
    job, env = plan(tmp_path, n=3, concurrency=1, PRIME_KEEP_ON_INTERRUPT="1")
    client = FakePrime()
    original = client.get_background_job
    async def disconnected(*args):
        raise ConnectionError("gateway temporarily unreachable")
    client.get_background_job = disconnected
    assert run(job, env, client) == rp.FAIL_EXIT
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
    trial=start(job)[0]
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
    job,env=plan(tmp_path);trial=start(job)[0]
    original={"verifier_result":None,"exception_info":{"exception_type":"APIError","exception_message":"HTTP 429: Image limit exceeded. Maximum of 10"}}
    rp.save(trial/"result.json",original)
    state=rp.read_json(trial/"prime.json");state['phase']='failed';rp.save(trial/"prime.json",state)
    assert rp.recover_unstarted_image_quota(job)==[trial.name]
    assert not trial.exists() and queued(job)==[job/rp.QUEUED_DIR/trial.name], "requeued out of view"
    trial=queued(job)[0]
    assert not (trial/"result.json").exists()
    archived=rp.read_json(next((trial/"infrastructure-errors").glob('*.json')))
    assert archived['result']==original and rp.read_json(trial/"prime.json")['phase']=='queued'
    client=FakePrime();run(job,env,client)
    trial=job/trial.name
    assert len(client.background)==2 and rp.read_json(trial/"result.json")['verifier_result']['rewards']['reward']==1


@pytest.mark.parametrize("started,graded",[(True,False),(False,True)])
def test_image_recovery_never_retries_a_started_or_graded_solution(tmp_path,started,graded):
    job,_=plan(tmp_path);trial=start(job)[0]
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
    assert all(entry["ready"] for entry in rp.read_json(Path(env["PRIME_IMAGE_CACHE"])).values())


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


def test_prime_lead_mode_runs_decorum_lead_with_the_lead_and_subagent_models(tmp_path):
    """Evolver_prompt PLAN 3: MODE=lead launches DecorumLead with both models, MAX_WORKERS caps the subagents."""
    import shutil
    job, env = plan(tmp_path, MIN_WORKERS=None, MAX_WORKERS="5", MAX_LIVE_WORKERS="3", MODE="lead")
    cfg = rp.read_json(job / "config.json")
    ag = cfg["agents"][0]
    assert ag["import_path"] == "decorum_pier:DecorumLead"
    assert ag["kwargs"]["max_workers"] == "5" and ag["kwargs"]["max_live_workers"] == "3"
    assert "min_workers" not in ag["kwargs"] and "workers" not in ag["kwargs"]
    assert cfg["decorum"]["mode"] == "lead" and cfg["decorum"]["models"]["member"] == ag["kwargs"]["worker_model"]
    assert cfg["decorum"]["overrides"] == {"forum.team.max": 5, "forum.team.max_live": 3}
    client = FakePrime(); run(job, env, client)
    command = client.background[0][1]
    assert "--mode lead " in command and "--set forum.team.max=5" in command and "--set forum.team.max_live=3" in command
    assert rp.read_json(next(job.glob("*/result.json")))["exception_info"] is None
    shutil.rmtree(job)
    # with real models: the lead on AUTHORITY_MODEL, its subagents on WORKER_MODEL
    from decorum_pier import agent
    ag = rp.agent_config({"MODE": "lead", "AUTHORITY_MODEL": "moonshotai/kimi-k3", "WORKER_MODEL": "moonshotai/kimi-k2.7-code",
                          "AUTHORITY_THINKING": "high", "WORKER_THINKING": "low"}, agent.VERSIONS_DIR / "v000-base", [])
    assert ag["model_name"] == "moonshotai/kimi-k3"
    assert (ag["kwargs"]["worker_model"], ag["kwargs"]["authority_thinking"], ag["kwargs"]["worker_thinking"]) == (
        "moonshotai/kimi-k2.7-code", "high", "low")
    import decorum_pier
    adapter = decorum_pier.DecorumLead(logs_dir=tmp_path, model_name=ag["model_name"], **ag["kwargs"])
    assert "--authority-model moonshotai/kimi-k3 --worker-model moonshotai/kimi-k2.7-code" in adapter._command()


@pytest.mark.parametrize("changes,message", [
    ({"MIN_WORKERS": "2"}, "MIN_WORKERS: lead mode has no minimum"),
    ({"MIN_WORKERS": None, "RULE_MODE": "all=describe_only"}, "rule_mode: lead mode loads no rule"),
])
def test_prime_lead_mode_refusals(tmp_path, changes, message):
    with pytest.raises(ValueError, match=message):
        plan(tmp_path, MODE="lead", **changes)
    assert not (tmp_path / "jobs/prime-test").exists()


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
    trial = queued(job)[0]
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
    trial = queued(job)[0]
    tc = rp.read_json(trial / "config.json")
    tc["agent"]["kwargs"].pop("faux"); rp.save(trial / "config.json", tc)
    client = FakePrime()
    run(job, {**env, "OPENAI_API_KEY": "model-key"}, client)
    assert client.requests[0].secrets == {"OPENAI_API_KEY": "model-key"}
    assert client.requests[1].secrets == {}
    assert all("PRIME_API_KEY" not in request.secrets for request in client.requests)
    assert all("model-key" not in str(kw) for _, _, kw in client.background)


# ---------------------------------------------------------------------------------------------------- phase 1 (B-4)

ROOT = Path(__file__).resolve().parents[3]
LUNA = "openai/gpt-6-luna"


def fake_clients(client):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def clients(e):
        yield client, None
    return clients


def run_main(monkeypatch, env, argv=()):
    """run_prime.main() as a launcher is started: the settings in the environment, no env file."""
    launcher = {"VERSION", "DATASET", "TASK_IDS", "TASKS", "N_TASKS", "CONCURRENCY", "RULE_MODE", "MODE", "DRY_RUN",
                "JOBS_DIR", "JOB_NAME", "RULEBOOK", "FAUX", "BENCHMARK", "RETRIES", "SWEPRO_DIR", "AUTHORITY_MODEL",
                "WORKER_MODEL", "AUTHORITY_THINKING", "WORKER_THINKING", "MIN_WORKERS", "MAX_WORKERS",
                "MAX_LIVE_WORKERS", "BUDGET_USD", "WORKERS", "AGGREGATOR_RESERVE", "PRIME_TEAM_ID", "PRIME_REGION"}
    for key in list(os.environ):
        if key in launcher or key.endswith("_API_KEY"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ENV_FILE", "/nonexistent/decorum.env")
    import tempfile
    # never the developer's own ~/.cache/decorum (the image cache, its pins and the capacity lock)
    monkeypatch.setenv("PRIME_IMAGE_CACHE", env.get("PRIME_IMAGE_CACHE") or str(Path(tempfile.mkdtemp()) / "prime-images.json"))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return rp.main(list(argv))


def test_snapshot_holds_kernel_prompts_and_version_and_the_setup_check_is_the_adapters(tmp_path):
    from decorum_pier import agent
    job, env = plan(tmp_path)
    cfg = rp.read_json(job / "config.json")
    version = agent.VERSIONS_DIR / "v000-base"
    staged = agent.stage_tree(tmp_path / "pier-stage", agent.DECORUM_DIR, version)
    snapshot = sorted(p.relative_to(job / ".runtime").as_posix() for p in (job / ".runtime").rglob("*") if p.is_file())
    assert snapshot == sorted(staged)
    assert {"kernel/package-lock.json", "version/rulebook.yaml", "version/manifest.json"} <= set(snapshot)
    assert any(p.startswith("prompts/") for p in snapshot) == (agent.DECORUM_DIR / "prompts").is_dir()
    assert not (job / ".runtime/rulebook.yaml").exists()
    # the two hashes (V-3) beside the snapshot hash, and the B-6 record
    assert {k: cfg[k] for k in ("kernel_sha256", "version_sha256")} == agent.host_hashes(version)
    assert cfg["decorum"]["kernel_sha256"] == cfg["kernel_sha256"] and cfg["decorum"]["backend"] == "prime"
    assert cfg["rulebook_name"] == cfg["version"] == agent.version_name(version)
    kwargs = cfg["agents"][0]["kwargs"]
    assert "rulebook" not in kwargs and kwargs["version"] == str((job / ".runtime/version").resolve())
    client = FakePrime()
    run(job, env, client)
    uploaded = sorted(remote[len(rp.REMOTE) + 1:] for sb, remote in client.uploads if sb == "sb-1" and remote.startswith(rp.REMOTE))
    assert uploaded == sorted(staged + ["instruction.md"])
    adapter = agent.DecorumForum(logs_dir=tmp_path / "a", model_name="moonshotai/kimi-k3", faux="smoke",
                                 version=str(job / ".runtime/version"))
    check = next(c for c in client.commands if "ln -sfn" in c)
    assert check.endswith(adapter._check_command()) and "rulebook check --version-dir /installed-agent/decorum/version" in check
    assert not any("loadRulebook" in c or "rulebook.ts" in c for c in client.commands)
    assert f"--version-dir {rp.REMOTE}/version " in client.background[0][1] and "--rulebook" not in client.background[0][1]
    assert rp.read_json(next(job.glob("*/result.json")))["exception_info"] is None


def test_snapshot_mutation_of_the_version_folder_is_refused_before_any_sandbox(tmp_path):
    job, env = plan(tmp_path)
    (job / ".runtime/version/rulebook.yaml").write_text("changed: true\n")
    client = FakePrime()
    run(job, env, client)
    assert not client.requests
    assert "Runtime snapshot changed" in rp.read_json(next(job.glob("*/result.json")))["exception_info"]["exception_message"]


def test_snapshot_of_the_repository_holds_every_kernel_source_file(tmp_path):
    from decorum_pier.agent import RUNTIME_DIR
    job, _ = plan(tmp_path)
    src = RUNTIME_DIR / "src"
    expected = sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file())
    assert sorted(p.relative_to(job / ".runtime/kernel/src").as_posix() for p in (job / ".runtime/kernel/src").rglob("*") if p.is_file()) == expected
    for name in ("package.json", "package-lock.json"):
        assert (job / ".runtime/kernel" / name).read_bytes() == (RUNTIME_DIR / name).read_bytes()
    assert (job / ".runtime/version/rulebook.yaml").read_bytes() == (RUNTIME_DIR.parent / "versions/v000-base/rulebook.yaml").read_bytes()


def test_a_version_path_and_an_unknown_version(tmp_path):
    import shutil
    from decorum_pier import agent
    folder = tmp_path / "my-version"
    shutil.copytree(agent.VERSIONS_DIR / "v000-base", folder)
    job, env = plan(tmp_path, VERSION=str(folder))
    assert rp.read_json(job / "config.json")["decorum"]["version_dir"] == str(folder.resolve())
    with pytest.raises(ValueError, match="No version"):
        rp.create_plan({**env, "VERSION": "v999-nothing", "JOB_NAME": "other"})
    with pytest.raises(ValueError, match="RULEBOOK"):
        rp.create_plan({**env, "RULEBOOK": "base-0", "JOB_NAME": "other"})
    assert not (tmp_path / "jobs/other").exists()


def test_luna_models_file_is_uploaded_before_the_kernel_starts(tmp_path):
    from decorum_pier import agent
    job, env = plan(tmp_path, FAUX=None, AUTHORITY_MODEL=LUNA, WORKER_MODEL=LUNA, OPENAI_API_KEY="sk-test-openai")
    client = FakePrime()
    run(job, env, client)
    assert rp.read_json(next(job.glob("*/result.json")))["exception_info"] is None
    kinds = [(k, d) for k, sb, d in client.events if sb == "sb-1"]
    upload = kinds.index(("upload", agent.PI_MODELS_FILE))
    start = next(i for i, (k, _) in enumerate(kinds) if k == "background")
    mkdir = next(i for i, (k, d) in enumerate(kinds) if k == "exec" and d == f"mkdir -p {agent.WORK_DIR} && chmod 1777 {agent.WORK_DIR}")
    chmod = kinds.index(("exec", f"chmod a+r {agent.PI_MODELS_FILE}"))
    assert mkdir < upload < chmod < start
    assert json.loads(client.files["sb-1"][agent.PI_MODELS_FILE]) == json.loads(agent.pi_models_json([LUNA]))
    assert client.requests[0].secrets == {"OPENAI_API_KEY": "sk-test-openai"} and client.requests[1].secrets == {}
    assert ("sb-1", {"allow": ["api.openai.com"]}) in client.networks
    assert f"--authority-model {LUNA}" in client.background[0][1] and f"--worker-model {LUNA}" in client.background[0][1]
    assert not any("sk-test-openai" in p.read_text(errors="replace") for p in job.rglob("*") if p.is_file())


def test_no_models_file_for_a_model_pi_already_knows(tmp_path):
    from decorum_pier import agent
    job, env = plan(tmp_path, FAUX=None, MOONSHOT_API_KEY="model-key", AUTHORITY_MODEL="moonshotai/kimi-k3",
                    WORKER_MODEL="moonshotai/kimi-k2.7-code")
    client = FakePrime()
    run(job, env, client)
    assert client.requests, "the trial ran"
    assert all(remote != agent.PI_MODELS_FILE for _, remote in client.uploads)


def test_kernel_wrapper_records_the_kernel_exit_and_its_pid(tmp_path):
    import subprocess
    out, pid = tmp_path / "out", tmp_path / "pid"
    wrapper = rp.kernel_wrapper("sh -c 'echo working; exit 7'", out=str(out), pid_file=str(pid))
    r = subprocess.run(["bash", "-c", wrapper], capture_output=True, text=True)
    assert r.returncode == 7
    assert json.loads((out / "kernel_exit.json").read_text()) == {"exit_code": 7}
    assert (out / "stdout.txt").read_text() == "working\n" and int(pid.read_text())
    r = subprocess.run(["bash", "-c", rp.kernel_wrapper("true", out=str(out), pid_file=str(pid))])
    assert r.returncode == 0 and json.loads((out / "kernel_exit.json").read_text()) == {"exit_code": 0}


def test_kernel_exit_is_synced_into_the_trial(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    run(job, env, client)
    trial = next(job.glob("instance_*"))
    assert rp.read_json(trial / "agent/decorum/kernel_exit.json") == {"exit_code": 0}
    command = client.background[0][1]
    assert "kernel_exit.json" in command and rp.PID_FILE in command and "exec /opt/decorum/node/bin/node" in command


def write_dataset(tmp_path, ids, slug="cloud-trio"):
    path = tmp_path / f"{slug}.json"
    path.write_text(json.dumps({"schema_version": 1, "name": "Cloud trio", "benchmark": "swebenchpro", "tasks": ids}))
    return path


def test_dataset_file_and_task_ids_pick_tasks_in_the_order_given(tmp_path):
    import datasets
    root = make_tasks(tmp_path, 3)
    ids = sorted(p.name for p in root.iterdir())
    ds = write_dataset(tmp_path, ids)
    env = {"PRIME_API_KEY": "k", "SWEPRO_DIR": str(root.parents[1]), "JOBS_DIR": str(tmp_path / "jobs"),
           "FAUX": "smoke", "DATASET": str(ds)}
    job = rp.create_plan({**env, "JOB_NAME": "whole"})
    cfg = rp.read_json(job / "config.json")
    ref = datasets.ref_of(datasets.load_dataset_file(ds))
    assert cfg["datasets"][0]["task_names"] == ids and cfg["decorum"]["dataset"] == ref
    assert cfg["agents"][0]["kwargs"]["dataset"] == ref
    for name, sep in (("pick-comma", ","), ("pick-space", " ")):
        job = rp.create_plan({**env, "JOB_NAME": name, "TASK_IDS": sep.join([ids[2], ids[0]])})
        assert rp.read_json(job / "config.json")["decorum"]["tasks"] == [ids[2], ids[0]]
        assert sorted(rp.read_json(t / "config.json")["task"]["path"].rsplit("/", 1)[1] for t in queued(job)) == sorted([ids[0], ids[2]])


@pytest.mark.parametrize("changes,message", [
    ({"TASK_IDS": "instance_nothing"}, "not in the dataset"),
    ({"TASK_IDS": "instance_task0,instance_task0"}, "twice"),
    ({"TASK_IDS": "instance_task0", "DATASET": None}, "needs DATASET"),
    ({"TASK_IDS": "instance_task0", "N_TASKS": "1"}, "N_TASKS"),
    ({"TASK_IDS": "bad/id"}, "not a task id"),
    ({"JOB_NAME": "existing"}, "already exists"),
    ({"JOB_NAME": "bad name"}, "JOB_NAME"),
    ({"CONCURRENCY": "31"}, "1 to 30"),
])
def test_task_selection_and_job_folder_refusals(tmp_path, changes, message):
    root = make_tasks(tmp_path, 2)
    ds = write_dataset(tmp_path, sorted(p.name for p in root.iterdir()))
    (tmp_path / "jobs/existing").mkdir(parents=True)
    env = {"PRIME_API_KEY": "k", "SWEPRO_DIR": str(root.parents[1]), "JOBS_DIR": str(tmp_path / "jobs"),
           "FAUX": "smoke", "DATASET": str(ds), "JOB_NAME": "new", **changes}
    with pytest.raises(ValueError, match=message):
        rp.create_plan({k: v for k, v in env.items() if v is not None})
    assert sorted(p.name for p in (tmp_path / "jobs").iterdir()) == ["existing"]


def test_rule_mode_is_passed_to_the_adapter_and_recorded(tmp_path):
    from decorum_pier import agent
    key = agent.version_rule_keys(agent.VERSIONS_DIR / "v000-base")[0]
    job, env = plan(tmp_path, RULE_MODE=f"{key}=describe_only")
    cfg = rp.read_json(job / "config.json")
    assert cfg["agents"][0]["kwargs"]["rule_mode"] == f"{key}=describe_only"
    assert cfg["decorum"]["rule_mode"] == "per_rule" and cfg["decorum"]["rule_modes"] == {key: "describe_only"}
    client = FakePrime()
    run(job, env, client)
    assert f"--rule-mode {key}=describe_only" in client.background[0][1]


@pytest.mark.parametrize("changes", [{"RULE_MODE": "all=sometimes"}, {"RULE_MODE": "no.such_rule=describe_only"},
                                     {"RULE_MODE": "all=enforce all=describe_only"},
                                     {"RULE_MODE": "all=describe_only", "MODE": "single"}])
def test_rule_mode_refusals(tmp_path, changes):
    with pytest.raises(ValueError, match="rule_mode"):
        plan(tmp_path, **changes)
    assert not (tmp_path / "jobs/prime-test").exists()


def test_dry_run_checks_and_plans_without_any_prime_call_or_job_folder(tmp_path, monkeypatch, capsys):
    import prime_sandboxes
    def forbidden(*a, **k):
        raise AssertionError("a dry run made a Prime SDK call")
    for name in ("AsyncSandboxClient", "AsyncImageClient", "AsyncAPIClient"):
        monkeypatch.setattr(prime_sandboxes, name, forbidden)
    monkeypatch.setattr(rp, "prime_clients", forbidden)
    root = make_tasks(tmp_path, 2)
    ids = sorted(p.name for p in root.iterdir())
    ds = write_dataset(tmp_path, ids)
    env = {"DRY_RUN": "1", "VERSION": "v000-base", "DATASET": str(ds), "SWEPRO_DIR": str(root.parents[1]),
           "AUTHORITY_MODEL": LUNA, "WORKER_MODEL": LUNA, "CONCURRENCY": "20", "JOBS_DIR": str(tmp_path / "jobs"),
           "JOB_NAME": "dry"}
    assert run_main(monkeypatch, env) == 0
    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert lines[0] == f"job: {tmp_path / 'jobs/dry'}"
    plan_line = json.loads(lines[1].removeprefix("plan: "))
    assert {"version", "dataset", "tasks", "concurrency", "rule_mode", "job"} <= set(plan_line)
    assert plan_line["tasks"] == ids and plan_line["concurrency"] == 20 and plan_line["version"] == "v000-base"
    assert plan_line["credentials"] == {"PRIME_API_KEY": False, "OPENAI_API_KEY": False}
    assert plan_line["pi_models_file"] is True and len(plan_line["kernel_sha256"]) == 64
    assert "OPENAI_API_KEY is not set" in err
    assert not (tmp_path / "jobs").exists()
    # a dry run still refuses a bad setting (exit 2 from __main__)
    with pytest.raises(ValueError, match="not in the dataset"):
        run_main(monkeypatch, {**env, "TASK_IDS": "instance_nothing"})


def test_stop_file_starts_no_new_trial_and_exits_3(tmp_path, capsys):
    job, env = plan(tmp_path, n=3, concurrency=1)
    client = FakePrime()
    original = client.get_background_job
    async def stop_after_first(sandbox, bg):
        (job / rp.STOP_FILE).touch()  # the caller creates STOP while the first trial runs
        return await original(sandbox, bg)
    client.get_background_job = stop_after_first
    c = rp.Coordinator(job, client, None, env, poll=0)
    c.stop_settle = 0
    assert asyncio.run(c.run()) == rp.STOP_EXIT
    trials = [p for p in job.iterdir() if p.is_dir() and not p.name.startswith(".")]
    assert len(trials) == 1 and rp.read_json(trials[0] / "result.json")["verifier_result"]["rewards"]["reward"] == 1
    assert len(client.background) == 2 and client.deleted == ["sb-1", "sb-2"]
    assert len(list((job / ".not-started").iterdir())) == 2
    r = rp.read_json(job / "result.json")
    assert r["n_total_trials"] == 3 and r["not_started"] == ["instance_task1", "instance_task2"]
    assert "stopped: 2 task(s) not started: instance_task1,instance_task2" in capsys.readouterr().out


def test_stop_file_after_every_start_changes_nothing(tmp_path):
    job, env = plan(tmp_path, n=2, concurrency=2)
    client = FakePrime()
    original = client.get_background_job
    async def late_stop(sandbox, bg):
        if len(client.background) >= 2:
            (job / rp.STOP_FILE).touch()
        return await original(sandbox, bg)
    client.get_background_job = late_stop
    c = rp.Coordinator(job, client, None, env, poll=0)
    c.stop_settle = 0
    assert asyncio.run(c.run()) == 0
    assert len(list(job.glob("*/result.json"))) == 2


def test_sigterm_deletes_every_started_sandbox_and_exits_non_zero(tmp_path, monkeypatch):
    import signal
    job, env = plan(tmp_path, n=2, concurrency=1)
    label = rp.read_json(job / "config.json")["prime"]["job_label"]
    client = FakePrime()
    client.stray.append("sb-stray")  # created by the API, its reply lost
    client.labels["sb-stray"] = ["decorum", label]
    client.labels["other-job"] = ["decorum", "decorum-job-someoneelse"]
    async def running(sandbox, bg):
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0)
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    client.get_background_job = running
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    assert sorted(client.deleted) == ["sb-1", "sb-stray"] and "other-job" not in client.deleted
    (first,) = sorted(job.glob("instance_*"))
    (second,) = queued(job)  # never started: still out of view
    state = rp.read_json(first / "prime.json")
    assert state["phase"] == "aborted" and state["aborted"]["signal"] == "SIGTERM"
    assert state["sandboxes"]["agent"]["deleted"] and state["sandboxes"]["agent"]["deleted_by"] == "abort"
    assert rp.read_json(first / "result.json")["exception_info"]["exception_type"] == "CancelledError"
    assert not (second / "result.json").exists() and rp.read_json(second / "prime.json")["phase"] == "queued"
    abort = rp.read_json(job / "result.json")["aborts"][0]
    assert abort["signal"] == "SIGTERM" and abort["sandboxes"] == {"sb-1": True, "sb-stray": True} and abort["errors"] == []
    assert "sb-stray" in abort["deleted"]
    assert len(client.background) == 1, "no verifier and no next trial after the signal"
    assert rp.read_json(job / "coordinator.json")["aborted"] == "SIGTERM"


def test_prime_json_records_sandbox_times_and_resources_for_the_cost_estimate(tmp_path):
    job, env = plan(tmp_path)
    run(job, env, FakePrime())
    state = rp.read_json(next(job.glob("instance_*")) / "prime.json")
    for role in ("agent", "verifier"):
        box = state["sandboxes"][role]
        assert box["create_requested_at"] <= box["created_at"] <= box["ready_at"] <= box["deleted_at"]
        assert box["seconds"] is not None and box["seconds"] >= 0
        assert box["resources"] == {"cpu_cores": 1, "memory_gb": 4.0, "disk_size_gb": 10.0,
                                    "cpus": 1, "memory_mb": 4096, "storage_mb": 10240}
    r = rp.read_json(job / "result.json")
    assert r["wall_clock"][0]["started_at"] <= r["wall_clock"][0]["finished_at"] and r["wall_clock"][0]["exit_code"] == 0
    assert r["sandbox_usage"]["agent"]["sandboxes"] == 1 and r["sandbox_usage"]["verifier"]["sandboxes"] == 1


def test_final_diff_uses_the_adapters_command_and_lands_beside_the_trace(tmp_path):
    from decorum_pier import agent
    job, env = plan(tmp_path)
    client = FakePrime()
    run(job, env, client)
    trial = next(job.glob("instance_*"))
    adapter = agent.DecorumForum(logs_dir=tmp_path / "a", model_name="moonshotai/kimi-k3", faux="smoke",
                                 version=str(job / ".runtime/version"))
    assert adapter._final_diff_command("a" * 40, "ok", 100) in client.commands
    assert (trial / "agent/final.diff").read_bytes() == b"original solution patch\n"
    assert rp.read_json(trial / "agent/final_diff.json")["schema_version"] == 1
    # taken before the patch export and before the agent sandbox goes
    order = [d for _, sb, d in client.events if sb == "sb-1"]
    diff = order.index(adapter._final_diff_command("a" * 40, "ok", 100))
    assert diff < next(i for i, d in enumerate(order) if d and "git diff --cached --binary {}".format("a" * 40) in d and "decorum-patch-index" in d)


def test_final_diff_command_matches_the_patch_on_a_real_repository(tmp_path):
    import subprocess
    from decorum_pier import agent
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()
    git("init", "-q"); git("config", "user.email", "t@example.test"); git("config", "user.name", "t")
    (repo / "old.txt").write_text("old")
    git("add", "-A"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (repo / "new.txt").write_text("solution\n")
    adapter = agent.DecorumForum(logs_dir=tmp_path / "a", model_name="moonshotai/kimi-k3", faux="smoke", repo=str(repo))
    logs = tmp_path / "logs"
    logs.mkdir()
    command = adapter._final_diff_command(base, "ok", 100).replace(agent.AGENT_LOGS + "/", str(logs) + "/")
    subprocess.run(["bash", "-c", command], check=True)
    meta = json.loads((logs / "final_diff.json").read_text())
    assert meta["base_sha"] == base and meta["files"] == 1 and meta["kernel"] == "ok" and not meta["truncated"]
    clean = tmp_path / "clean"
    subprocess.run(["git", "clone", "-q", str(repo), str(clean)], check=True)
    subprocess.run(["git", "-C", str(clean), "apply", "--binary", str(logs / "final.diff")], check=True)
    assert (clean / "new.txt").read_text() == "solution\n"


def test_resume_refuses_a_pre_phase_1_job(tmp_path):
    job, _ = plan(tmp_path)
    cfg = rp.read_json(job / "config.json")
    cfg.pop("decorum")
    kw = cfg["agents"][0]["kwargs"]
    kw.pop("version")
    kw["rulebook"] = "/old/rulebook.yaml"
    rp.save(job / "config.json", cfg)
    with pytest.raises(ValueError, match="pre-phase-1"):
        rp.check_resumable(job)


def test_evaluate_backend_prime_launch_produces_the_job_the_collector_reads(tmp_path, monkeypatch, capsys):
    """Drive run_prime.py as `evaluate.sh --backend prime` does (collect.py launcher_settings, cli.md 7.2 and 7.4) with
    the SDK mocked, then read the job with the collector's own functions (layouts.md 8 and 9)."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "decorum/evolver"))
    import collect
    from loop import hashes
    from decorum_pier import agent
    root = make_tasks(tmp_path, 3)
    ids = sorted(p.name for p in root.iterdir())
    ds = write_dataset(tmp_path, ids)
    out = tmp_path / "evaluate-out"
    version_dir = (agent.VERSIONS_DIR / "v000-base").resolve()
    picked = [ids[2], ids[0]]
    settings = {"VERSION": str(version_dir), "DATASET": str(ds), "TASK_IDS": ",".join(picked), "CONCURRENCY": "2",
                "RULE_MODE": "all=enforce", "JOBS_DIR": str(out / "jobs"), "JOB_NAME": "attempt-1", "MODE": "forum"}
    assert list(settings) == list(collect.LAUNCHER_SETTINGS[:3]) + ["CONCURRENCY", "RULE_MODE", "JOBS_DIR", "JOB_NAME", "MODE"]
    client = FakePrime()
    client.agent_summary = {"schema_version": 2, "mode": "forum", "rule_errors": 0, "validity": "valid",
                            "end_reason": "manager_done", "cost_usd": 0.25, "duration_sec": 60,
                            "rule_mode": "enforce", "rule_modes": {},
                            "version": {"name": "v000-base", "sha256": hashes.hash_version(version_dir)},
                            "kernel": {"sha256": hashes.hash_kernel(ROOT / "decorum")},
                            "models": {"manager": LUNA, "member": LUNA, "manager_thinking": "max", "member_thinking": "high"}}
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    monkeypatch.setattr(rp, "POLL", 0)
    real_main_async = rp.main_async
    monkeypatch.setattr(rp, "main_async", lambda job, e: real_main_async(job, e, poll=0))
    env = {**settings, "PRIME_API_KEY": "k", "OPENAI_API_KEY": "sk-test", "SWEPRO_DIR": str(root.parents[1]),
           "AUTHORITY_MODEL": LUNA, "WORKER_MODEL": LUNA}
    assert run_main(monkeypatch, env) == 0
    job = out / "jobs/attempt-1"
    assert f"job: {job}" in capsys.readouterr().out.splitlines()
    # the job config's decorum member names the call (collect.py check_job_config)
    decorum = rp.read_json(job / "config.json")["decorum"]
    call = {"version_sha256": hashes.hash_version(version_dir), "kernel_sha256": hashes.hash_kernel(ROOT / "decorum"),
            "mode": "forum", "rule_mode": "enforce", "rule_modes": {}, "dataset": f"{ds.stem}@{json.loads(ds.read_text()).get('hash') or decorum['dataset'].split('@')[1]}"}
    assert {k: decorum[k] for k in call} == call
    assert decorum["tasks"] == picked and decorum["models"] == {"manager": LUNA, "member": LUNA}
    assert set(decorum) >= {"schema_version", "version", "version_dir", "overrides", "backend", "concurrency", "thinking",
                            "host_arch", "pi_version", "task_images", "created_at"}
    # every task has one trial folder, scored valid with its reward, as a local trial is
    folders = collect.trial_folders(job)
    assert sorted(t for t, _ in folders) == sorted(picked)
    log = []
    for task, trial in collect.finished_trials(job, job_ended=True):
        assert not collect.cut_short(trial)
        run = collect.score_run(trial, task, "forum", log.append)
        assert (run.validity, run.reward, run.grade_source, run.cost_usd) == ("valid", 1, "verifier", 0.25), log
        assert rp.read_json(trial / "agent/decorum/kernel_exit.json") == {"exit_code": 0}
        assert (trial / "agent/final.diff").exists()


def test_dry_run_of_a_resume_runs_nothing(tmp_path, monkeypatch, capsys):
    """evaluate.sh --dry-run --resume runs `run_prime.py --resume <job>` with DRY_RUN=1 (collect.py dry_run)."""
    job, env = plan(tmp_path, n=2)
    done = start(job)[0]
    rp.save(done / "result.json", {"verifier_result": {"rewards": {"reward": 1}}, "exception_info": None})
    def forbidden(*a, **k):
        raise AssertionError("a dry run started the coordinator")
    monkeypatch.setattr(rp, "main_async", forbidden)
    assert run_main(monkeypatch, {"DRY_RUN": "1", "PRIME_API_KEY": "k"}, ["--resume", str(job)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"job: {job.resolve()}"
    assert json.loads(out[1].removeprefix("plan: "))["tasks"] == ["instance_task1"]


# ---------------------------------------------------------------------------------------------------- review fixes


def visible_trials(job):
    """The trial folders a reader sees (collect.py trial_folders: direct, not hidden, config.json with task.path)."""
    return sorted(p for p in job.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "config.json").exists())


def test_queued_trials_stay_out_of_view_until_they_start(tmp_path):
    """The Evolver's cost cap waits for the trial folders it can see, then ends the job: a queued task must have no
    trial folder, or the cap would wait for the whole queue (cli.md 7.5)."""
    job, env = plan(tmp_path, n=3, concurrency=1)
    assert visible_trials(job) == [] and len(queued(job)) == 3
    client = FakePrime()
    seen = []
    original = client.get_background_job
    async def watch(sandbox, bg):
        seen.append((len(visible_trials(job)), len(queued(job))))
        return await original(sandbox, bg)
    client.get_background_job = watch
    assert run(job, env, client) == 0
    assert seen[0] == (1, 2) and seen[2] == (2, 1) and seen[4] == (3, 0)
    assert len(visible_trials(job)) == 3 and not queued(job)


def test_an_api_outage_past_patience_deletes_the_sandboxes_records_the_trial_and_exits_2(tmp_path):
    job, env = plan(tmp_path, n=2, concurrency=1)
    client = FakePrime()
    async def down(*args):
        raise ConnectionError("gateway unreachable")
    client.get_background_job = down
    assert run(job, env, client) == rp.FAIL_EXIT
    (trial,) = visible_trials(job)
    result = rp.read_json(trial / "result.json")
    assert result["exception_info"]["exception_type"] == "MonitoringInterrupted" and result["verifier_result"] is None
    assert client.deleted == ["sb-1"] and rp.read_json(trial / "prime.json")["sandboxes"]["agent"]["deleted"]
    assert len(queued(job)) == 1, "no further trial starts during an outage"


def test_a_short_outage_is_retried_and_the_trial_finishes(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    original, failures = client.get_background_job, []
    async def flaky(sandbox, bg):
        if len(failures) < 4:
            failures.append(1)
            raise ConnectionError("blip")
        return await original(sandbox, bg)
    client.get_background_job = flaky
    assert run(job, env, client, patience=60) == 0
    assert rp.read_json(visible_trials(job)[0] / "result.json")["verifier_result"]["rewards"]["reward"] == 1


def test_an_auth_failure_while_polling_is_not_retried(tmp_path):
    from prime_sandboxes import UnauthorizedError
    job, env = plan(tmp_path)
    client = FakePrime()
    calls = []
    async def unauthorized(*args):
        calls.append(1)
        raise UnauthorizedError("API key unauthorized. Check PRIME_API_KEY.")
    client.get_background_job = unauthorized
    run(job, env, client, patience=60)
    assert len(calls) == 1
    assert rp.read_json(visible_trials(job)[0] / "result.json")["exception_info"]["exception_type"] == "UnauthorizedError"


def test_a_transient_delete_failure_is_retried(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    original, failures = client.delete, []
    async def flaky_delete(sandbox):
        if not failures:
            failures.append(sandbox)
            raise ConnectionError("blip")
        return await original(sandbox)
    client.delete = flaky_delete
    run(job, env, client)
    state = rp.read_json(visible_trials(job)[0] / "prime.json")
    assert client.deleted == ["sb-1", "sb-2"] and "cleanup_errors" not in state


def abort_job(tmp_path, monkeypatch, client, n=1):
    job, env = plan(tmp_path, n=n, concurrency=1)
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    return job, env


def test_abort_cleanup_keeps_one_deadline_under_the_callers_sigkill(tmp_path, monkeypatch):
    import signal
    import time as clock
    monkeypatch.setattr(rp, "ABORT_DEADLINE_SEC", 0.6)
    client = FakePrime()
    async def running(sandbox, bg):
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0)
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    async def hanging_delete(sandbox):
        await asyncio.sleep(30)
    real_list = client.list
    async def slow_list(**kw):
        if kw.get("labels") and kw["labels"][0].startswith("decorum-job-"):
            await asyncio.sleep(30)
        return await real_list(**kw)
    client.get_background_job, client.delete, client.list = running, hanging_delete, slow_list
    job, env = abort_job(tmp_path, monkeypatch, client)
    began = clock.monotonic()
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    assert clock.monotonic() - began < 0.6 + 1.0, "every abort step shares one deadline, the label listing alongside"
    abort = rp.read_json(job / "result.json")["aborts"][0]
    assert abort["sandboxes"] == {"sb-1": False} and abort["errors"]
    usage = rp.read_json(job / "result.json")["sandbox_usage"]["agent"]
    assert usage["undeleted"] == 1 and usage["seconds"] >= 0, "a sandbox whose delete failed still counts"


def test_a_sandbox_created_during_the_abort_is_recorded_and_deleted(tmp_path, monkeypatch):
    import signal
    client = FakePrime()
    real_create = client.create
    async def slow_create(request):
        os.kill(os.getpid(), signal.SIGTERM)  # the signal lands while the create is in flight
        await asyncio.sleep(0.05)
        return await real_create(request)
    client.create = slow_create
    job, env = abort_job(tmp_path, monkeypatch, client)
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    (trial,) = visible_trials(job)
    box = rp.read_json(trial / "prime.json")["sandboxes"]["agent"]
    assert box["id"] == "sb-1" and box["deleted"] and box["deleted_by"] == "abort"
    assert client.deleted == ["sb-1"]
    assert rp.read_json(job / "result.json")["aborts"][0]["sandboxes"] == {"sb-1": True}


def test_an_abort_during_failure_handling_is_an_abort(tmp_path, monkeypatch):
    import signal
    client = FakePrime()
    original_status, original_exec = client.get_background_job, client.execute_command
    async def failed(sandbox, bg):
        status = await original_status(sandbox, bg)
        return BackgroundJobStatus(job_id=status.job_id, completed=True, exit_code=1)
    async def exec_(sandbox, command, **kw):
        if "kill -TERM" in command:
            client.commands.append(command)
            os.kill(os.getpid(), signal.SIGTERM)  # the abort lands while the failed kernel is being stopped
            await asyncio.sleep(0.05)
        return await original_exec(sandbox, command, **kw)
    client.get_background_job, client.execute_command = failed, exec_
    job, env = abort_job(tmp_path, monkeypatch, client)
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    (trial,) = visible_trials(job)
    info = rp.read_json(trial / "result.json")["exception_info"]
    assert info["exception_type"] == "CancelledError" and "Decorum exited 1" in info["cause"]["exception_message"]
    assert rp.read_json(trial / "prime.json")["sandboxes"]["agent"]["deleted_by"] == "abort"
    # the failed kernel gets up to 30 s to write its summary before the last sync
    kill = next(c for c in client.commands if "kill -TERM" in c)
    assert "seq 1 30" in kill and f"{rp.OUT}/summary.json" in kill and "sleep 2" not in kill


def http_404():
    from prime_sandboxes import APIError
    return APIError("HTTP 404: Sandbox not found")


def test_resume_treats_an_already_deleted_sandbox_as_deleted(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    run(job, env, client)
    trial = visible_trials(job)[0]
    state = rp.read_json(trial / "prime.json")
    state["sandboxes"]["verifier"]["deleted"] = False  # its delete reply was lost
    rp.save(trial / "prime.json", state)
    async def missing(sandbox):
        raise http_404()
    client.delete = missing
    assert run(job, env, client) == 0
    box = rp.read_json(trial / "prime.json")["sandboxes"]["verifier"]
    assert box["deleted"] and box["already_gone"]


def test_an_abort_counts_a_404_delete_as_deleted(tmp_path, monkeypatch):
    import signal
    client = FakePrime()
    async def running(sandbox, bg):
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0)
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    async def missing(sandbox):
        raise http_404()
    client.get_background_job, client.delete = running, missing
    job, env = abort_job(tmp_path, monkeypatch, client)
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    abort = rp.read_json(job / "result.json")["aborts"][0]
    assert abort["sandboxes"] == {"sb-1": True} and abort["errors"] == []


def test_the_staged_tree_is_hashed_again_just_before_the_upload(tmp_path, monkeypatch):
    from decorum_pier import agent
    job, env = plan(tmp_path)
    real = agent.stage_tree
    def tampered(stage, *a, **k):
        files = real(stage, *a, **k)
        (Path(stage) / "kernel/src/injected.ts").write_text("// not in the snapshot\n")
        return files
    monkeypatch.setattr(agent, "stage_tree", tampered)
    client = FakePrime()
    run(job, env, client)
    result = rp.read_json(visible_trials(job)[0] / "result.json")
    assert "Staged runtime differs" in result["exception_info"]["exception_message"]
    assert not any(remote.startswith(rp.REMOTE + "/kernel") for _, remote in client.uploads)
    assert client.deleted == ["sb-1"]


def test_the_copied_snapshot_must_hash_as_the_recorded_hashes(tmp_path, monkeypatch):
    from decorum_pier import agent
    real, calls = agent.host_hashes, []
    def drifting(version_dir, decorum_dir=agent.DECORUM_DIR):
        calls.append(decorum_dir)
        out = real(version_dir, decorum_dir)
        return {**out, "kernel_sha256": "0" * 64} if len(calls) > 1 else out
    monkeypatch.setattr(agent, "host_hashes", drifting)
    with pytest.raises(RuntimeError, match="does not hash as the tree it was copied from"):
        plan(tmp_path)
    assert calls[1] == tmp_path / "jobs/prime-test/.runtime" and not (tmp_path / "jobs/prime-test").exists()


def test_a_stray_sandbox_counts_in_the_usage(tmp_path, monkeypatch):
    import signal
    client = FakePrime()
    async def running(sandbox, bg):
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0)
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    client.get_background_job = running
    job, env = abort_job(tmp_path, monkeypatch, client)
    label = rp.read_json(job / "config.json")["prime"]["job_label"]
    client.stray.append("sb-stray")
    client.labels["sb-stray"] = ["decorum", label]
    asyncio.run(rp.main_async(job, env, poll=0))
    r = rp.read_json(job / "result.json")
    assert r["sandbox_usage"]["stray"]["sandboxes"] == 1 and r["sandbox_usage"]["agent"]["sandboxes"] == 1


def test_a_bad_prime_key_exits_before_any_job_folder(tmp_path, monkeypatch):
    from prime_sandboxes import UnauthorizedError
    client = FakePrime()
    async def refused(**kw):
        raise UnauthorizedError("API key unauthorized. Check PRIME_API_KEY.")
    client.list = refused
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    root = make_tasks(tmp_path, 1)
    env = {"PRIME_API_KEY": "bad", "SWEPRO_DIR": str(root.parents[1]), "DATASET": str(write_dataset(tmp_path, ["instance_task0"])),
           "FAUX": "smoke", "JOBS_DIR": str(tmp_path / "jobs"), "JOB_NAME": "never"}
    with pytest.raises(ValueError, match="check PRIME_API_KEY"):
        run_main(monkeypatch, env)
    assert not (tmp_path / "jobs").exists() and not client.requests


def test_the_preflight_is_one_read_only_listing(tmp_path, monkeypatch):
    client = FakePrime()
    calls = []
    real = client.list
    async def listing(**kw):
        calls.append(kw)
        return await real(**kw)
    client.list = listing
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    asyncio.run(rp.preflight({"PRIME_API_KEY": "k"}))
    assert calls == [{"team_id": None, "per_page": 1}] and not client.requests


def test_the_preflight_error_never_echoes_a_key(tmp_path, monkeypatch):
    client = FakePrime()
    async def refused(**kw):
        raise RuntimeError("401 for key sk-secret-123 and token tok-9")
    client.list = refused
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    with pytest.raises(ValueError) as err:
        asyncio.run(rp.preflight({"PRIME_API_KEY": "sk-secret-123", "HF_TOKEN": "tok-9"}))
    assert "sk-secret-123" not in str(err.value) and "tok-9" not in str(err.value) and "[redacted]" in str(err.value)


# ---------------------------------------------------------------------------------------------------- live-pass fixes


def git_repo(path):
    import subprocess
    path.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(path), *args]).decode().strip()
    git("init", "-q"); git("config", "user.email", "t@example.test"); git("config", "user.name", "t")
    return git


class LocalGit:
    """execute_command against a local repository standing in for /app, as the patch-export test does."""
    def __init__(self, repo, patch):
        self.repo, self.patch, self.commands = repo, patch, []

    async def execute_command(self, sandbox, command, **kw):
        import subprocess
        self.commands.append(command)
        command = command.replace("cd /app", "cd " + shlex.quote(str(self.repo))).replace("/tmp/decorum-model.patch", str(self.patch))
        r = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
        return CommandResponse(stdout=r.stdout, stderr=r.stderr, exit_code=r.returncode)


def agent_patch(tmp_path):
    """A base repository, and the patch of an agent that changed old.txt, added new.txt, and ran tests that left
    Redis files in the checkout (one in a folder with a space)."""
    import subprocess
    work = tmp_path / "work"
    git = git_repo(work)
    (work / "old.txt").write_text("old\n")
    git("add", "-A"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (work / "old.txt").write_text("fixed\n")
    (work / "new.txt").write_text("solution\n")
    for rel in ("appendonlydir/appendonly.aof.1.incr.aof", "redis data/dump [1].rdb"):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_bytes(b"agent-time redis bytes\n")
    patch = tmp_path / "model.patch"
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp_path / "index")}
    subprocess.run(["bash", "-c", f"git read-tree {base} && git add -A && git diff --cached --binary {base} > {shlex.quote(str(patch))}"],
                   cwd=work, env=env, check=True)
    clean = tmp_path / "clean"
    subprocess.run(["git", "clone", "-q", str(work), str(clean)], check=True)
    subprocess.run(["git", "-C", str(clean), "checkout", "-q", base], check=True)
    return clean, patch


def test_verifier_apply_excludes_new_files_the_clean_environment_already_made(tmp_path):
    clean, patch = agent_patch(tmp_path)
    for rel in ("appendonlydir/appendonly.aof.1.incr.aof", "redis data/dump [1].rdb"):  # the verifier's own Redis
        (clean / rel).parent.mkdir(parents=True, exist_ok=True)
        (clean / rel).write_bytes(b"verifier-time redis bytes\n")
    job, env = plan(tmp_path)
    client = LocalGit(clean, patch)
    applied = asyncio.run(rp.Coordinator(job, client, None, env).apply_patch("sandbox", patch))
    assert applied == {"excluded": ["appendonlydir/appendonly.aof.1.incr.aof", "redis data/dump [1].rdb"],
                       "identical": [], "allowlisted": ["appendonlydir/appendonly.aof.1.incr.aof", "redis data/dump [1].rdb"]}
    assert (clean / "old.txt").read_text() == "fixed\n" and (clean / "new.txt").read_text() == "solution\n"
    assert (clean / "redis data/dump [1].rdb").read_bytes() == b"verifier-time redis bytes\n"
    assert "--check" in client.commands[0]


def test_verifier_apply_without_conflict_applies_everything(tmp_path):
    clean, patch = agent_patch(tmp_path)
    job, env = plan(tmp_path)
    applied = asyncio.run(rp.Coordinator(job, LocalGit(clean, patch), None, env).apply_patch("sandbox", patch))
    assert applied == {"excluded": [], "identical": [], "allowlisted": []}
    assert (clean / "appendonlydir/appendonly.aof.1.incr.aof").exists()


def test_any_other_apply_error_still_fails(tmp_path):
    clean, patch = agent_patch(tmp_path)
    (clean / "old.txt").write_text("something else\n")  # the patch's context no longer matches
    (clean / "appendonlydir").mkdir()
    (clean / "appendonlydir/appendonly.aof.1.incr.aof").write_bytes(b"x")
    job, env = plan(tmp_path)
    with pytest.raises(RuntimeError, match="old.txt"):
        asyncio.run(rp.Coordinator(job, LocalGit(clean, patch), None, env).apply_patch("sandbox", patch))
    assert not (clean / "new.txt").exists()


def test_excluded_paths_are_recorded_in_prime_json_and_result_json(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime()
    patch = (b"diff --git a/appendonlydir/a.aof b/appendonlydir/a.aof\nnew file mode 100644\nindex 0000000..1111111\n"
             b"Binary files /dev/null and b/appendonlydir/a.aof differ\n")
    original = client.execute_command
    async def exec_(sandbox, command, **kw):
        if "git diff --cached --binary" in command:
            await original(sandbox, command, **kw)
            client.files[sandbox]["/tmp/decorum-model.patch"] = patch
            return CommandResponse(stdout="", stderr="", exit_code=0)
        if "git apply --binary --check" in command:
            client.commands.append(command)
            return CommandResponse(stdout="", stderr="error: appendonlydir/a.aof: already exists in working directory\n", exit_code=1)
        return await original(sandbox, command, **kw)
    client.execute_command = exec_
    run(job, env, client)
    trial = visible_trials(job)[0]
    assert any("git apply --binary --exclude=appendonlydir/a.aof /tmp/decorum-model.patch" in c for c in client.commands)
    record = {"excluded": ["appendonlydir/a.aof"], "identical": [], "allowlisted": ["appendonlydir/a.aof"]}
    assert rp.read_json(trial / "prime.json")["verifier_apply"] == record
    result = rp.read_json(trial / "result.json")
    assert result["verifier_apply"] == record and result["verifier_result"]["rewards"]["reward"] == 1


def failed_grading_trial(tmp_path):
    job, env = plan(tmp_path)
    client = FakePrime(empty=True)  # the verifier produced no usable results
    run(job, env, client)
    trial = visible_trials(job)[0]
    assert rp.read_json(trial / "result.json")["verifier_result"] is None
    return job, env, trial


def test_regrade_grades_a_finished_trial_again_without_touching_its_record(tmp_path, monkeypatch, capsys):
    job, env, trial = failed_grading_trial(tmp_path)
    before = {p: p.read_bytes() for p in [trial / "result.json", *sorted((trial / "verifier").rglob("*"))] if p.is_file()}
    client = FakePrime()
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    assert run_main(monkeypatch, {**env, "PRIME_API_KEY": "k"}, ["--regrade", str(trial)]) == 0
    assert "regraded: " in capsys.readouterr().out
    reward = rp.read_json(trial / "regrade/reward.json")
    assert reward["reward"] == 1 and reward["graded_by"] == "prime-regrade" and reward["f2p_passed"] == 1
    assert (trial / "regrade/verifier/output.json").exists() and rp.read_json(trial / "regrade/regrade.json")["reward"] == 1
    assert {p: p.read_bytes() for p in before} == before, "the original result and verifier logs are never modified"
    (request,) = client.requests
    assert request.secrets == {} and len(client.background) == 1 and "bash /tests/test.sh" in client.background[0][1]
    assert client.uploads[0] == ("sb-1", "/tmp/decorum-model.patch") and client.deleted == ["sb-1"]
    assert rp.read_json(trial / "regrade/prime.json")["sandboxes"]["verifier"]["deleted"]
    # the Evolver's collector takes the regrade over the original
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "decorum/evolver"))
    import collect
    assert collect.reward_of(trial, print) == (1, "regrade")
    with pytest.raises(ValueError, match="already regraded"):
        rp.regrade_targets([trial])


def test_regrade_dry_run_lists_without_any_prime_call(tmp_path, monkeypatch, capsys):
    job, env, trial = failed_grading_trial(tmp_path)
    def forbidden(*a, **k):
        raise AssertionError("a dry run made a Prime call")
    monkeypatch.setattr(rp, "prime_clients", forbidden)
    assert run_main(monkeypatch, {"DRY_RUN": "1"}, ["--regrade", str(trial)]) == 0
    line = json.loads(capsys.readouterr().out.strip().removeprefix("regrade: "))
    assert line["trial"] == trial.name and line["original_reward"] is None and line["original_exception"] == "RuntimeError"
    assert not (trial / "regrade").exists()


def test_regrade_refuses_unfinished_or_patchless_trials(tmp_path):
    job, env = plan(tmp_path, n=2)
    first, second = start(job)
    with pytest.raises(ValueError, match="has not finished"):
        rp.regrade_targets([first])
    rp.save(second / "result.json", {"verifier_result": None})
    with pytest.raises(ValueError, match="no saved model.patch"):
        rp.regrade_targets([second])


def test_regrade_abort_deletes_its_sandbox(tmp_path, monkeypatch):
    import signal
    job, env, trial = failed_grading_trial(tmp_path)
    client = FakePrime()
    async def running(sandbox, bg):
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0)
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    client.get_background_job = running
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    assert asyncio.run(rp.regrade_async(rp.regrade_targets([trial]), env, poll=0)) == rp.ABORT_EXIT
    assert client.deleted == ["sb-1"] and not (trial / "regrade/reward.json").exists()
    assert rp.read_json(trial / "regrade/prime.json")["sandboxes"]["verifier"]["deleted_by"] == "abort"


def test_image_builds_default_to_ten_and_are_bounded(tmp_path):
    job, env = plan(tmp_path)
    assert rp.Coordinator(job, FakePrime(), None, env).builds._value == 10
    assert rp.Coordinator(job, FakePrime(), None, {**env, "PRIME_IMAGE_BUILDS": "20"}).builds._value == 20
    for bad in ("0", "31", "many"):
        with pytest.raises(ValueError, match="PRIME_IMAGE_BUILDS"):
            rp.Coordinator(job, FakePrime(), None, {**env, "PRIME_IMAGE_BUILDS": bad})


def test_image_builds_run_ten_at_once(tmp_path, monkeypatch):
    job, env = plan(tmp_path)
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    class Images:
        def __init__(self): self.active = self.peak = 0; self.full = asyncio.Event()
        async def transfer_image(self, source, **kw):
            return NS(full_image_path="prime/account/" + kw["image_name"] + ":v1", build_id=source)
        async def get_build_status(self, build):
            self.active += 1
            self.peak = max(self.peak, self.active)
            if self.active == 10:
                self.full.set()
            await asyncio.wait_for(self.full.wait(), 5)
            self.active -= 1
            return {"status": "COMPLETED"}
    images = Images()
    async def go():
        c = rp.Coordinator(job, FakePrime(), images, env, poll=0)
        await asyncio.gather(*(c.image(f"ghcr.io/org/task{i}:tag") for i in range(12)))
    asyncio.run(go())
    assert images.peak == 10


def ready_images():
    class Images:
        def __init__(self): self.calls = []
        async def transfer_image(self, source, **kw):
            self.calls.append(source)
            return NS(full_image_path="prime/account/" + kw["image_name"] + ":v1", build_id="b-" + str(len(self.calls)))
        async def get_build_status(self, build):
            return {"status": "COMPLETED"}
    return Images()


def test_the_image_cache_is_shared_across_jobs_dirs_and_reads_the_old_one(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    job, env = plan(tmp_path)
    images = ready_images()
    asyncio.run(rp.Coordinator(job, FakePrime(), images, env, poll=0).image("ghcr.io/org/a:tag"))
    # another JOBS_DIR (the Evolver's), the same user cache: no second import
    other = tmp_path / "evolver-out/jobs/attempt-1"
    other.mkdir(parents=True)
    rp.save(other / "config.json", rp.read_json(job / "config.json"))
    asyncio.run(rp.Coordinator(other, FakePrime(), images, env, poll=0).image("ghcr.io/org/a:tag"))
    assert images.calls == ["ghcr.io/org/a:tag"]
    assert (Path(env["PRIME_IMAGE_CACHE"]).parent / "prime-images.json.lock").exists()
    # tonight's cache beside the old JOBS_DIR is reused once, and an image evicted later is not brought back
    key = hashlib.sha256(b"secret-prime-key").hexdigest()[:16] + ":personal:ghcr.io/org/old:tag"
    rp.save(other.parent / ".prime-images.json", {key: {"source": "ghcr.io/org/old:tag", "image": "prime/account/old:v1",
                                                       "build_id": "b-old", "ready": True}})
    c = rp.Coordinator(other, FakePrime(), images, env, poll=0)
    assert asyncio.run(c.image("ghcr.io/org/old:tag")) == "prime/account/old:v1" and len(images.calls) == 1
    shared = rp.read_json(Path(env["PRIME_IMAGE_CACHE"]))
    assert key in shared
    del shared[key]
    rp.save(Path(env["PRIME_IMAGE_CACHE"]), shared)
    assert key not in c.read_image_cache()
    # by default one per-user file
    env.pop("PRIME_IMAGE_CACHE")
    assert rp.Coordinator(job, FakePrime(), None, env).image_cache == Path.home() / ".cache/decorum/prime-images.json"


def test_a_failed_image_build_is_imported_once_more_and_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    job, env = plan(tmp_path)
    class Images:
        def __init__(self, statuses): self.calls, self.statuses = [], statuses
        async def transfer_image(self, source, **kw):
            self.calls.append(source)
            return NS(full_image_path="prime/account/x:v1", build_id=f"build-{len(self.calls)}")
        async def get_build_status(self, build):
            return self.statuses[build]
    folder = tmp_path / "trial"
    folder.mkdir()
    images = Images({"build-1": {"status": "FAILED"}, "build-2": {"status": "COMPLETED"}})
    state = {}
    c = rp.Coordinator(job, FakePrime(), images, env, poll=0)
    assert asyncio.run(c.image("ghcr.io/org/web:tag", trial=folder, state=state)) == "prime/account/x:v1"
    assert len(images.calls) == 2
    assert [(b["build_id"], b["status"], b["error_message"]) for b in state["image_builds"]] == \
        [("build-1", "FAILED", None), ("build-2", "COMPLETED", None)]
    images = Images({"build-1": {"status": "FAILED", "errorMessage": "layer pull failed"}, "build-2": {"status": "FAILED"}})
    state = {}
    with pytest.raises(RuntimeError, match="failed 2 times.*build-2 FAILED: no message"):
        asyncio.run(rp.Coordinator(job, FakePrime(), images, env, poll=0).image("ghcr.io/org/other:tag", trial=folder, state=state))
    assert state["image_builds"][0]["error_message"] == "layer pull failed" and len(images.calls) == 2


# ---------------------------------------------------------------------------------------------------- review of the live-pass fixes


def image_shipped_patch(tmp_path, edit):
    """An image whose /app holds an untracked, non-ignored file (config/local.json): `git add -A` puts it in the
    patch as a new file, edited by the agent or not."""
    import subprocess
    work = tmp_path / "work"
    git = git_repo(work)
    (work / "old.txt").write_text("old\n")
    git("add", "-A"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    clean = tmp_path / "clean"
    subprocess.run(["git", "clone", "-q", str(work), str(clean)], check=True)
    for repo in (work, clean):  # shipped in the image, so in both
        (repo / "config").mkdir()
        (repo / "config/local.json").write_text('{"port": 1}\n')
    if edit:
        (work / "config/local.json").write_text('{"port": 2}\n')  # the agent's fix lives here
    (work / "old.txt").write_text("fixed\n")
    patch = tmp_path / "model.patch"
    subprocess.run(["bash", "-c", f"git read-tree {base} && git add -A && git diff --cached --binary {base} > {shlex.quote(str(patch))}"],
                   cwd=work, env={**os.environ, "GIT_INDEX_FILE": str(tmp_path / "index")}, check=True)
    return clean, patch


def test_an_edited_image_shipped_file_fails_the_apply_instead_of_being_dropped(tmp_path):
    clean, patch = image_shipped_patch(tmp_path, edit=True)
    job, env = plan(tmp_path)
    with pytest.raises(RuntimeError, match="config/local.json is in the patch with other content"):
        asyncio.run(rp.Coordinator(job, LocalGit(clean, patch), None, env).apply_patch("sandbox", patch))
    assert (clean / "old.txt").read_text() == "old\n" and (clean / "config/local.json").read_text() == '{"port": 1}\n'


def test_an_unedited_image_shipped_file_is_excluded_as_identical(tmp_path):
    clean, patch = image_shipped_patch(tmp_path, edit=False)
    job, env = plan(tmp_path)
    applied = asyncio.run(rp.Coordinator(job, LocalGit(clean, patch), None, env).apply_patch("sandbox", patch))
    assert applied == {"excluded": ["config/local.json"], "identical": ["config/local.json"], "allowlisted": []}
    assert (clean / "old.txt").read_text() == "fixed\n"


def test_runtime_artifact_allowlist():
    assert all(rp.runtime_artifact(p) for p in ["appendonlydir/appendonly.aof.manifest", "a/appendonlydir/x", "dump.rdb", "data/x.rdb", "y.aof"])
    assert not any(rp.runtime_artifact(p) for p in ["config/local.json", "appendonlydir", "src/aof.py", "rdb/x.txt"])


def test_a_new_regrade_clears_the_output_of_a_failed_one(tmp_path, monkeypatch):
    job, env, trial = failed_grading_trial(tmp_path)
    stale = trial / "regrade/verifier"
    stale.mkdir(parents=True)
    (stale / "reward.txt").write_text("0")  # same size as the new "1": a resumed tail would never fetch it
    (stale / "output.json").write_text(json.dumps({"tests": [{"name": "target", "status": "FAILED"}]}))
    rp.save(trial / "regrade/prime.json", {"sandboxes": {"verifier": {"id": "sb-old", "deleted": False}}, "jobs": {}})
    client = FakePrime()
    client.files["sb-old"] = {}
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    assert asyncio.run(rp.regrade_async(rp.regrade_targets([trial]), env, poll=0)) == 0
    assert rp.read_json(trial / "regrade/reward.json")["reward"] == 1
    assert "sb-old" in client.deleted, "the failed regrade's sandbox is deleted before its record moves"
    (archived,) = (trial / ".regrade-old").iterdir()
    assert (archived / "verifier/reward.txt").read_text() == "0"


def test_a_second_regrade_of_the_same_trial_waits_for_nothing_and_writes_nothing(tmp_path, monkeypatch):
    import fcntl
    job, env, trial = failed_grading_trial(tmp_path)
    client = FakePrime()
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    with (trial / ".regrade.lock").open("w") as held:  # the first regrade, still running
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        summary = asyncio.run(rp.Coordinator(job, client, None, env, poll=0).regrade_trial(trial))
    assert "another regrade" in summary["exception_info"]["exception_message"]
    assert not (trial / "regrade").exists() and not client.requests


def test_a_bad_image_builds_value_exits_before_any_job_folder_and_dry_run_reports_it(tmp_path, monkeypatch, capsys):
    with pytest.raises(ValueError, match="PRIME_IMAGE_BUILDS"):
        plan(tmp_path, PRIME_IMAGE_BUILDS="50")
    assert not (tmp_path / "jobs/prime-test").exists()
    root = tmp_path / "source/v2/tasks"
    env = {"DRY_RUN": "1", "SWEPRO_DIR": str(root.parents[1]), "DATASET": str(write_dataset(tmp_path, ["instance_task0"])),
           "FAUX": "smoke", "JOBS_DIR": str(tmp_path / "jobs"), "JOB_NAME": "dry", "PRIME_IMAGE_BUILDS": "12"}
    assert run_main(monkeypatch, env) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[1].removeprefix("plan: "))["image_builds"] == 12
    with pytest.raises(ValueError, match="PRIME_IMAGE_BUILDS"):
        run_main(monkeypatch, {**env, "PRIME_IMAGE_BUILDS": "0"})


def eviction_setup(tmp_path, monkeypatch):
    """A full image quota of two: an unused ready image another JOBS_DIR may still need, and a new import."""
    import hashlib
    from prime_sandboxes import APIError
    job, env = plan(tmp_path)
    unused = "prime/account/decorum-" + "b" * 24 + ":v1"
    other = "prime/account/decorum-" + "c" * 24 + ":v1"
    prefix = hashlib.sha256(env["PRIME_API_KEY"].encode()).hexdigest()[:16] + ":personal:"
    rp.save(Path(env["PRIME_IMAGE_CACHE"]), {prefix + "unused": {"image": unused, "source": "unused", "ready": True},
                                            prefix + "other": {"image": other, "source": "other", "ready": True}})
    class Images:
        def __init__(self): self.refs = {unused, other}; self.deleted = []; self.client = self
        async def transfer_image(self, source, **kw):
            if len(self.refs) >= 2:
                raise APIError("HTTP 429: Image limit exceeded. Personal has 2 images and this source build would exceed the maximum of 2.")
            image = "prime/account/" + kw["image_name"] + ":" + kw["image_tag"]; self.refs.add(image)
            return NS(full_image_path=image, build_id="new")
        async def list(self, **kw):
            return NS(total_count=len(self.refs), data=[NS(display_ref=r, image_name=r.split("/")[-1].split(":")[0], image_tag=r.split(":")[-1]) for r in self.refs])
        async def request(self, method, path, **kw):
            ref = "prime/account/" + path.split("/")[-2] + ":" + path.split("/")[-1]; self.refs.remove(ref); self.deleted.append(ref)
            return {}
        async def get_build_status(self, build):
            return {"status": "COMPLETED"}
    async def no_delay(*a):
        pass
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    monkeypatch.setattr(rp.asyncio, "sleep", no_delay)
    client = FakePrime()
    async def fleet(**kw):
        return NS(total=0, sandboxes=[])
    client.list = fleet
    return job, env, Images(), client, unused, other


def test_an_image_another_jobs_dir_has_pinned_is_never_evicted(tmp_path, monkeypatch):
    import socket
    import time as clock
    job, env, images, client, unused, other = eviction_setup(tmp_path, monkeypatch)
    pins = {"elsewhere:1:x:/evolver/jobs/attempt-1/t1": {"image": unused, "host": socket.gethostname(), "pid": os.getpid(),
                                                         "folder": "/evolver/jobs/attempt-1/t1", "heartbeat": clock.time()},
            "stale:dead": {"image": other, "host": socket.gethostname(), "pid": 2 ** 22 + 12345,
                           "folder": "/gone", "heartbeat": clock.time()},
            "stale:old": {"image": other, "host": "another-host", "pid": 1, "folder": "/old", "heartbeat": clock.time() - 10_000}}
    c = rp.Coordinator(job, client, images, env, poll=0)
    rp.save(c.pins_file, pins)
    asyncio.run(c.image("ghcr.io/org/new:tag"))
    assert images.deleted == [other], "the pinned image stays; the image whose pins expired goes"
    assert unused in images.refs


def test_image_pins_follow_a_trial_and_its_regrade(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    job, env = plan(tmp_path)
    c = rp.Coordinator(job, FakePrime(), ready_images(), env, poll=0)
    folder = tmp_path / "trial"
    folder.mkdir()
    image = asyncio.run(c.image("ghcr.io/org/a:tag", trial=folder, state={}))
    pins = rp.read_json(c.pins_file)
    (pin,) = pins.values()
    assert pin["image"] == image and pin["pid"] == os.getpid() and pin["folder"] == str(folder)
    before = pin["heartbeat"]
    asyncio.run(c.refresh_pins())
    assert rp.read_json(c.pins_file)[next(iter(pins))]["heartbeat"] >= before
    asyncio.run(c.unpin([folder]))
    assert rp.read_json(c.pins_file) == {} and not c.pinned
    # a pin for a direct image reference is never written (no shared-cache file touched)
    assert asyncio.run(c.image("prime/test/base:v1", trial=folder, state={})) == "prime/test/base:v1" and not c.pinned


def test_a_rebuild_after_a_failed_build_uses_a_new_tag_and_the_recorded_path(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    job, env = plan(tmp_path)
    class Images:
        def __init__(self): self.tags = []
        async def transfer_image(self, source, **kw):
            self.tags.append(kw["image_tag"])
            return NS(full_image_path=f"prime/account/{kw['image_name']}:{kw['image_tag']}", build_id=f"build-{len(self.tags)}")
        async def get_build_status(self, build):
            return {"status": "FAILED" if build == "build-1" else "COMPLETED"}
    images = Images()
    c = rp.Coordinator(job, FakePrime(), images, env, poll=0)
    image = asyncio.run(c.image("ghcr.io/org/web:tag"))
    assert images.tags == ["v1", "v1-r1"] and image.endswith(":v1-r1")
    (entry,) = rp.read_json(c.image_cache).values()
    assert entry["tag"] == "v1-r1" and entry["image"] == image and entry["ready"]
    assert asyncio.run(c.image("ghcr.io/org/web:tag")) == image and images.tags == ["v1", "v1-r1"], "lookup uses the recorded path"


def test_an_abort_never_waits_on_a_held_build_lock(tmp_path, monkeypatch):
    """Review A: on abort, trials skip unpin (the pins expire with the process) and the pin keeper is cancelled, so a
    build_lock held by a slow pin refresh cannot push the cleanup past the caller's SIGKILL."""
    import signal
    import time as clock
    monkeypatch.setattr(rp, "ABORT_DEADLINE_SEC", 0.6)
    client = FakePrime()
    holder = {}
    async def running(sandbox, bg):
        coord = holder.get("c")
        if coord is not None and not coord.build_lock.locked():
            await coord.build_lock.acquire()  # as a pin refresh stuck on the cross-process file lock would
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0)
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    client.get_background_job = running
    real_init = rp.Coordinator.__init__
    def init(self, *a, **kw):
        real_init(self, *a, **kw)
        holder["c"] = self
    monkeypatch.setattr(rp.Coordinator, "__init__", init)
    job, env = abort_job(tmp_path, monkeypatch, client)
    began = clock.monotonic()
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    assert clock.monotonic() - began < 0.6 + 1.0
    assert holder["c"].pin_keeper_task.cancelled() or holder["c"].pin_keeper_task.done()


# ---------------------------------------------------------------------------------------------------- concurrency, oracle, quota


@pytest.mark.parametrize("changes,message", [({"CONCURRENCY": "31"}, "PRIME_MAX_CONCURRENCY"),
                                             ({"PRIME_MAX_CONCURRENCY": "257"}, "1 to 256"),
                                             ({"PRIME_MAX_CONCURRENCY": "0"}, "1 to 256"),
                                             ({"PRIME_MAX_CONCURRENCY": "lots"}, "1 to 256"),
                                             ({"PRIME_MAX_CONCURRENCY": "80", "CONCURRENCY": "81"}, "1 to 80"),
                                             ({"PRIME_MAX_CONCURRENCY": "40", "PRIME_IMAGE_BUILDS": "41"}, "PRIME_IMAGE_BUILDS")])
def test_max_concurrency_refusals_leave_no_job_folder(tmp_path, changes, message):
    with pytest.raises(ValueError, match=message):
        plan(tmp_path, **changes)
    assert not (tmp_path / "jobs/prime-test").exists()


def test_max_concurrency_raises_every_limit_and_is_recorded(tmp_path, monkeypatch, capsys):
    job, env = plan(tmp_path, n=2, concurrency=2, PRIME_MAX_CONCURRENCY="160", PRIME_IMAGE_BUILDS="80")
    assert rp.read_json(job / "config.json")["prime"]["max_concurrency"] == 160
    rp.create_plan({**env, "JOB_NAME": "wide", "CONCURRENCY": "160"})
    # 35 sandboxes already live elsewhere: under the default 30 nothing could start; under 40 the job runs
    env = {**env, "PRIME_MAX_CONCURRENCY": "40", "PRIME_IMAGE_BUILDS": "10", "JOB_NAME": "forty"}
    job = rp.create_plan(env)
    client = FakePrime()
    client.active = 35
    resumed = {k: v for k, v in env.items() if k != "PRIME_MAX_CONCURRENCY"}
    c = rp.Coordinator(job, client, None, resumed, poll=0)
    assert c.max_concurrency == 40, "a resume keeps the job's recorded limit"
    assert rp.Coordinator(job, client, None, {**resumed, "PRIME_MAX_CONCURRENCY": "50"}, poll=0).max_concurrency == 50
    assert run(job, resumed, client) == 0 and len(client.requests) == 4
    root = tmp_path / "source/v2/tasks"
    dry = {"DRY_RUN": "1", "SWEPRO_DIR": str(root.parents[1]), "DATASET": str(write_dataset(tmp_path, ["instance_task0"])),
           "FAUX": "smoke", "JOBS_DIR": str(tmp_path / "jobs"), "JOB_NAME": "dry", "PRIME_MAX_CONCURRENCY": "160",
           "CONCURRENCY": "80"}
    assert run_main(monkeypatch, dry) == 0
    line = json.loads(capsys.readouterr().out.splitlines()[1].removeprefix("plan: "))
    assert line["max_concurrency"] == 160 and line["concurrency"] == 80


def oracle_env(tmp_path, n=2, **extra):
    root = make_tasks(tmp_path, n)
    ds = write_dataset(tmp_path, sorted(p.name for p in root.iterdir()))
    return {"PRIME_API_KEY": "k", "SWEPRO_DIR": str(root.parents[1]), "DATASET": str(ds), "JOBS_DIR": str(tmp_path / "jobs"),
            "JOB_NAME": "oracle", "CONCURRENCY": "2", "PRIME_IMAGE_CACHE": str(tmp_path / "user-cache/prime-images.json"), **extra}


def test_oracle_grades_each_reference_patch_with_no_agent_sandbox_and_no_model(tmp_path):
    env = oracle_env(tmp_path)
    job = rp.create_plan(env, oracle=True)
    cfg = rp.read_json(job / "config.json")
    assert cfg["oracle"] is True and cfg["agents"][0]["import_path"] == "oracle" and "decorum" not in cfg
    assert not (job / ".runtime").exists()
    client = FakePrime()
    assert run(job, env, client) == 0
    assert len(client.requests) == 2 and all(r.secrets == {} for r in client.requests)
    assert all("bash /tests/test.sh" in cmd for _, cmd, _ in client.background), "no agent ran"
    assert not any(remote.startswith(rp.REMOTE) for _, remote in client.uploads)
    for trial in visible_trials(job):
        result, state = rp.read_json(trial / "result.json"), rp.read_json(trial / "prime.json")
        task = Path(rp.read_json(trial / "config.json")["task"]["path"])
        assert result["oracle"] is True and result["verifier_result"]["rewards"]["reward"] == 1
        assert rp.read_json(trial / "config.json")["agent"]["import_path"] == "oracle"
        assert (trial / "model.patch").read_bytes() == (task / "solution/gold_patch.diff").read_bytes()
        assert list(state["sandboxes"]) == ["verifier"] and state["sandboxes"]["verifier"]["seconds"] is not None
        assert rp.read_json(trial / "verifier/reward.json")["graded_by"] == "prime-oracle"
    assert rp.read_json(job / "result.json")["sandbox_usage"]["verifier"]["sandboxes"] == 2


def test_oracle_launch_needs_only_the_prime_key_and_runs_the_preflight(tmp_path, monkeypatch, capsys):
    env = oracle_env(tmp_path)
    client = FakePrime()
    calls = []
    real = client.list
    async def listing(**kw):
        calls.append(kw)
        return await real(**kw)
    client.list = listing
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    monkeypatch.setattr(rp, "main_async", (lambda real: lambda job, e: real(job, e, poll=0))(rp.main_async))
    assert run_main(monkeypatch, env, ["--oracle"]) == 0
    assert calls[0] == {"team_id": None, "per_page": 1}
    assert f"job: {tmp_path / 'jobs/oracle'}" in capsys.readouterr().out
    assert len(list((tmp_path / "jobs/oracle").glob("*/result.json"))) == 2


def test_oracle_dry_run_makes_no_prime_call_and_a_missing_gold_patch_is_refused(tmp_path, monkeypatch, capsys):
    def forbidden(*a, **k):
        raise AssertionError("a dry run made a Prime call")
    monkeypatch.setattr(rp, "prime_clients", forbidden)
    env = {**oracle_env(tmp_path), "DRY_RUN": "1"}
    env.pop("PRIME_API_KEY")
    assert run_main(monkeypatch, env, ["--oracle"]) == 0
    out = capsys.readouterr().out.splitlines()
    line = json.loads(out[1].removeprefix("plan: "))
    assert line["oracle"] is True and len(line["tasks"]) == 2 and line["credentials"] == {"PRIME_API_KEY": False}
    assert not (tmp_path / "jobs").exists()
    (tmp_path / "source/v2/tasks/instance_task1/solution/gold_patch.diff").unlink()
    with pytest.raises(ValueError, match="instance_task1"):
        run_main(monkeypatch, env, ["--oracle"])


def test_oracle_abort_deletes_the_verifier_sandbox(tmp_path, monkeypatch):
    import signal
    env = oracle_env(tmp_path, n=1)
    job = rp.create_plan(env, oracle=True)
    client = FakePrime()
    async def running(sandbox, bg):
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0)
        return BackgroundJobStatus(job_id=bg.job_id, completed=False)
    client.get_background_job = running
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    assert client.deleted == ["sb-1"]
    assert rp.read_json(visible_trials(job)[0] / "result.json")["exception_info"]["exception_type"] == "CancelledError"


def test_the_image_quota_is_reported_once_and_recorded(tmp_path, monkeypatch, capsys):
    job, env, images, client, unused, other = eviction_setup(tmp_path, monkeypatch)
    c = rp.Coordinator(job, client, images, env, poll=0)
    asyncio.run(c.image("ghcr.io/org/new:tag"))
    images.refs.add("prime/account/decorum-" + "d" * 24 + ":v1")  # full again
    asyncio.run(c.image("ghcr.io/org/newer:tag"))
    err = capsys.readouterr().err
    assert err.count("Prime image quota reached") == 1 and "at most 2 images" in err
    assert rp.read_json(job / "result.json")["image_quota"]["max_images"] == 2


def test_image_builds_go_up_to_the_max_concurrency(tmp_path):
    job, env = plan(tmp_path, PRIME_MAX_CONCURRENCY="80", PRIME_IMAGE_BUILDS="40")
    assert rp.Coordinator(job, FakePrime(), None, env).builds_limit == 40


def test_a_throttled_import_backs_off_and_retries_and_is_recorded(tmp_path, monkeypatch, capsys):
    from prime_sandboxes import APIError
    monkeypatch.setattr(rp, "pinned_source", lambda s: s)
    waits = []
    async def no_delay(seconds=0, *a):
        waits.append(seconds)
    monkeypatch.setattr(rp.asyncio, "sleep", no_delay)
    job, env = plan(tmp_path)
    class Images:
        def __init__(self): self.calls = 0; self.polls = 0
        async def transfer_image(self, source, **kw):
            self.calls += 1
            if self.calls <= 2:
                raise APIError("HTTP 429: Too many concurrent builds")
            return NS(full_image_path="prime/account/x:v1", build_id="b")
        async def get_build_status(self, build):
            self.polls += 1
            if self.polls == 1:
                raise APIError("HTTP 429: rate limited")
            return {"status": "COMPLETED"}
    images = Images()
    assert asyncio.run(rp.Coordinator(job, FakePrime(), images, env, poll=0).image("ghcr.io/org/a:tag")) == "prime/account/x:v1"
    assert images.calls == 3 and 10 in waits and 20 in waits, "backs off, longer each time"
    t = rp.read_json(job / "result.json")["image_throttles"]
    assert t["count"] == 3 and t["image_builds"] == 10 and "429" in t["last_message"]
    assert capsys.readouterr().err.count("Prime throttled an image import") == 1


def test_two_jobs_in_different_jobs_dirs_share_the_live_sandbox_limit(tmp_path):
    """Two screen passes launched together: each job's check counts every "decorum" sandbox on the account, and
    one capacity lock (beside the shared image cache) serializes the creates of both coordinators."""
    import shutil
    job_a, env = plan(tmp_path, n=3, concurrency=3, PRIME_MAX_CONCURRENCY="3")
    other = tmp_path / "evolver/jobs"
    job_b = rp.create_plan({**env, "JOBS_DIR": str(other), "JOB_NAME": "pass-2"})
    client = FakePrime()
    original = client.get_background_job
    async def overlap(sandbox, bg):
        for _ in range(3):
            await asyncio.sleep(0.01)
        return await original(sandbox, bg)
    client.get_background_job = overlap
    async def both():
        coordinators = [rp.Coordinator(j, client, None, env, poll=0) for j in (job_a, job_b)]
        for c in coordinators:
            c.monitor_patience, c.stop_settle = 0.05, 0
        return await asyncio.gather(*(c.run() for c in coordinators))
    assert asyncio.run(both()) == [0, 0]
    assert client.peak <= 3 and len(client.requests) == 12
    assert (Path(env["PRIME_IMAGE_CACHE"]).parent / ".prime-capacity.lock").exists()
    assert len(list(job_a.glob("*/result.json"))) == len(list(job_b.glob("*/result.json"))) == 3


def fuzzy_gold(tmp_path):
    """A repository and a reference patch whose first context line no longer matches: git apply refuses it,
    patch --fuzz=5 applies it (as the task's solve.sh would)."""
    repo = tmp_path / "repo"
    git = git_repo(repo)
    lines = [f"line {i}\n" for i in range(1, 11)]
    (repo / "a.txt").write_text("".join(lines))
    git("add", "-A"); git("commit", "-qm", "base")
    patch = tmp_path / "gold_patch.diff"
    patch.write_text("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -2,7 +2,7 @@\n"
                     " line 2\n line 3\n line 4\n-line 5\n+line five\n line 6\n line 7\n line 8\n")
    (repo / "a.txt").write_text("".join(lines).replace("line 2\n", "line two\n"))
    git("commit", "-qam", "drift")
    return repo, patch


def test_oracle_apply_falls_back_to_patch_with_fuzz_on_a_real_repository(tmp_path):
    repo, patch = fuzzy_gold(tmp_path)
    job, env = plan(tmp_path)
    c = rp.Coordinator(job, LocalGit(repo, patch), None, env)
    applied = asyncio.run(c.apply_gold("sandbox"))
    assert applied["method"] == "patch --fuzz=5" and applied["git_apply_error"]
    assert "line five" in (repo / "a.txt").read_text() and "line two" in (repo / "a.txt").read_text()
    with pytest.raises(RuntimeError, match="already exists|patch failed|corrupt|Reversed"):
        asyncio.run(c.apply_patch("sandbox", patch))  # an agent's patch keeps the strict apply


def test_a_gold_patch_that_needs_fuzz_grades_1_in_oracle_mode(tmp_path):
    env = oracle_env(tmp_path, n=1)
    job = rp.create_plan(env, oracle=True)
    client = FakePrime()
    original = client.execute_command
    async def strict_git(sandbox, command, **kw):
        if command.startswith("cd /app && git apply --binary /tmp"):
            client.commands.append(command)
            return CommandResponse(stdout="", stderr="error: patch failed: a.txt:2\n", exit_code=1)
        return await original(sandbox, command, **kw)
    client.execute_command = strict_git
    assert run(job, env, client) == 0
    trial = visible_trials(job)[0]
    assert any("patch --batch --forward --fuzz=5 -p1" in c for c in client.commands)
    result = rp.read_json(trial / "result.json")
    assert result["verifier_result"]["rewards"]["reward"] == 1 and result["verifier_apply"]["method"] == "patch --fuzz=5"
    assert rp.read_json(trial / "prime.json")["verifier_apply"]["method"] == "patch --fuzz=5"


def test_image_room_retries_a_throttled_listing(tmp_path, monkeypatch):
    from prime_sandboxes import APIError
    job, env, images, client, unused, other = eviction_setup(tmp_path, monkeypatch)
    real_fleet, real_images, fails = client.list, images.list, {"fleet": 2, "images": 1}
    async def fleet(**kw):
        if fails["fleet"]:
            fails["fleet"] -= 1
            raise APIError("HTTP 503: unavailable")
        return await real_fleet(**kw)
    async def listing(**kw):
        if fails["images"]:
            fails["images"] -= 1
            raise APIError("HTTP 429: slow down")
        return await real_images(**kw)
    client.list, images.list = fleet, listing
    image = asyncio.run(rp.Coordinator(job, client, images, env, poll=0).image("ghcr.io/org/new:tag"))
    assert image.endswith(":v1") and fails == {"fleet": 0, "images": 0} and len(images.deleted) == 1


def test_throttled_is_only_a_prime_api_refusal():
    from prime_sandboxes import APIError
    assert rp.throttled(APIError("HTTP 429: Too Many Requests")) and rp.throttled(APIError("too many concurrent builds"))
    assert not rp.throttled(OSError(24, "Too many open files")) and not rp.throttled(RuntimeError("too many retries"))
    assert not rp.throttled(APIError("HTTP 500: server error"))


# ---------------------------------------------------------------------------------------------------- batch admission
# Deterministic: a fake clock and sleep drive the broker and the ledger expiry; the fake SDK's latency is a number of
# event-loop turns. The assertions are on counts and ordering, never on elapsed time. The wall-clock comparison with
# the old serial admission is base_forum/scripts/tests/bench_prime_admission.py (run by hand).


class FakeClock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now

    async def sleep(self, seconds=0):
        self.now += seconds
        await asyncio.sleep(0)


async def turns(n):
    for _ in range(n):
        await asyncio.sleep(0)


class SlowPrime(FakePrime):
    """Latency as event-loop turns: a listing takes 4 turns plus one per 20 live sandboxes, a create 3. The listing
    may lag creates by `lag` listings. Tracks the live sandboxes plus the creates in flight (the load the account
    limit must cover)."""
    def __init__(self, lag=0, list_turns=4, create_turns=3):
        super().__init__()
        self.lag, self.list_turns, self.create_turns = lag, list_turns, create_turns
        self.inflight = self.peak_load = self.lists = 0
        self.seen_from = {}  # sandbox id -> the listing number from which it is visible

    async def list(self, labels=None, **kw):
        self.lists += 1
        await turns(self.list_turns + self.active // 20)
        listing = await super().list(labels=labels, **kw)
        rows = [b for b in listing.sandboxes if self.seen_from.get(b.id, 0) <= self.lists]
        return NS(total=len(rows), sandboxes=rows)

    async def create(self, request):
        self.inflight += 1
        self.peak_load = max(self.peak_load, self.active + self.inflight)
        try:
            await turns(self.create_turns)
            sb = await super().create(request)
            self.seen_from[sb.id] = self.lists + 1 + self.lag
            return sb
        finally:
            self.inflight -= 1


def admission_jobs(tmp_path, n_jobs=2, max_live="160"):
    job, env = plan(tmp_path, concurrency=min(3, int(max_live)), PRIME_MAX_CONCURRENCY=max_live)
    jobs = [job]
    for k in range(1, n_jobs):
        jobs.append(rp.create_plan({**env, "JOBS_DIR": str(tmp_path / f"other-{k}/jobs"), "JOB_NAME": f"pass-{k + 1}"}))
    return jobs, env


def coordinators(jobs, env, client, clock):
    cs = [rp.Coordinator(j, client, None, env, poll=0) for j in jobs]
    for c in cs:
        c.clock, c.sleep, c.admit_window = clock.time, clock.sleep, 0.5
    return cs


async def create_many(coordinators, per_job, hold_turns=None):
    """per_job sandboxes per coordinator, all requested at once, as trials reaching their create step do."""
    async def one(c, i):
        folder = c.job / f"t{i:03d}"
        folder.mkdir(exist_ok=True)
        state = {"sandboxes": {}, "jobs": {}}
        await c.sandbox(folder, state, "agent", "prime/test/base:v1", {"cpus": 1, "memory_mb": 4096, "storage_mb": 10240})
        if hold_turns is not None:
            await turns(hold_turns)
            await c.delete(folder, state, "agent")
    await asyncio.gather(*(one(c, i) for c in coordinators for i in range(per_job)))


def test_160_creates_across_two_coordinators_take_one_listing_each(tmp_path):
    jobs, env = admission_jobs(tmp_path)
    client, clock = SlowPrime(), FakeClock()
    cs = coordinators(jobs, env, client, clock)
    async def go():
        await create_many(cs, 80)
        for c in cs:
            await c.end_admission()
    asyncio.run(go())
    assert len(client.requests) == 160 and client.active == 160
    assert client.lists == 2, "one listing per coordinator admits all of its 80 requests (the old path: one per create)"
    # one granting round, then one round per wave of PARALLEL_CREATES creates recording their sandboxes
    assert all(c.admit_rounds <= 1 + -(-80 // rp.PARALLEL_CREATES) for c in cs)
    assert client.peak_load <= 160 and client.peak == 160


def test_the_account_limit_holds_across_coordinators_counting_creates_in_flight(tmp_path):
    jobs, env = admission_jobs(tmp_path, max_live="30")
    client, clock = SlowPrime(), FakeClock()
    cs = coordinators(jobs, env, client, clock)
    async def go():
        await create_many(cs, 40, hold_turns=10)
        for c in cs:
            await c.end_admission()
    asyncio.run(go())
    assert len(client.requests) == 80 and client.active == 0
    assert client.peak_load <= 30, "never more than the limit, live plus in flight"
    assert rp.read_json(cs[0].ledger_file()) == {}, "every reservation released"


def test_a_lagging_listing_never_lets_live_plus_reserved_exceed_the_limit(tmp_path):
    jobs, env = admission_jobs(tmp_path, max_live="10")
    client, clock = SlowPrime(lag=3), FakeClock()  # a new sandbox appears in listings only 3 listings later
    cs = coordinators(jobs, env, client, clock)
    async def go():
        await create_many(cs, 15, hold_turns=40)
        for c in cs:
            await c.end_admission()
    asyncio.run(go())
    assert len(client.requests) == 30 and client.peak_load <= 10
    assert rp.read_json(cs[0].ledger_file()) == {}


def test_a_created_sandbox_is_not_counted_twice_once_visible(tmp_path):
    jobs, env = admission_jobs(tmp_path, n_jobs=1, max_live="4")
    client, clock = SlowPrime(), FakeClock()
    (c,) = coordinators(jobs, env, client, clock)
    async def go():
        await create_many([c], 2)          # 2 live, their reservations recorded with their ids
        await create_many([c], 2)          # the listing shows the first 2: they leave the ledger, 2 more fit
        await c.end_admission()
    asyncio.run(go())
    assert len(client.requests) == 4 and client.active == 4


def test_a_crashed_holders_reservation_blocks_only_until_it_expires(tmp_path):
    import socket
    jobs, env = admission_jobs(tmp_path, n_jobs=1, max_live="4")
    client, clock = SlowPrime(), FakeClock()
    (c,) = coordinators(jobs, env, client, clock)
    ledger = {"other-a": {"pid": 1, "host": "other-host", "job": "/x", "expires": clock.now + 60},
              "other-b": {"pid": 1, "host": "other-host", "job": "/x", "expires": clock.now + 60},
              "dead": {"pid": 2 ** 22 + 4321, "host": socket.gethostname(), "job": "/y", "expires": clock.now + 60},
              "old": {"pid": 1, "host": "other-host", "job": "/z", "expires": clock.now - 1}}
    rp.save(c.ledger_file(), ledger)
    async def go():
        work = asyncio.ensure_future(create_many([c], 4))
        while c.admit_rounds < 8:          # many admission rounds while the crashed holder's reservations hold
            await asyncio.sleep(0)
        granted_while_held = len(client.requests)
        clock.now += 61                    # the crashed coordinator never renews: they run out
        await work
        await c.end_admission()
        return granted_while_held
    assert asyncio.run(go()) == 2, "4 - 2 live foreign reservations; the dead process's and the expired one count for nothing"
    assert len(client.requests) == 4


def test_an_abort_mid_batch_leaves_no_orphaned_sandbox(tmp_path, monkeypatch):
    import signal
    job, env = plan(tmp_path, n=8, concurrency=8, PRIME_MAX_CONCURRENCY="8")
    client = SlowPrime()
    real_create, calls = SlowPrime.create, []
    async def create(request):
        calls.append(request)
        if len(calls) == 3:
            os.kill(os.getpid(), signal.SIGTERM)  # the signal lands while a batch of creates is in flight
        return await real_create(client, request)
    client.create = create
    monkeypatch.setattr(rp, "prime_clients", fake_clients(client))
    assert asyncio.run(rp.main_async(job, env, poll=0)) == rp.ABORT_EXIT
    created = {f"sb-{i}" for i in range(1, len(client.requests) + 1)}
    assert created and created <= set(client.deleted), "every sandbox created, also mid-abort, is deleted"
    assert client.active == 0 and client.inflight == 0
    ledger = rp.read_json(Path(env["PRIME_IMAGE_CACHE"]).with_name("prime-capacity.json")) or {}
    assert not ledger, "no reservation of the aborted coordinator is left"


def test_a_create_stuck_past_the_reservation_expiry_is_never_granted_over(tmp_path):
    jobs, env = admission_jobs(tmp_path, max_live="2")
    client, clock = SlowPrime(), FakeClock()
    a, b = coordinators(jobs, env, client, clock)
    stuck = asyncio.Event()
    real_create = SlowPrime.create
    async def create(request):
        if a.job.name in request.labels:
            await stuck.wait()  # the SDK keeps retrying this create far past the 120 s expiry
        return await real_create(client, request)
    client.create = create
    async def go():
        held = asyncio.ensure_future(create_many([a], 1, hold_turns=5))  # deleted soon after it is finally created
        while not a.held:
            await asyncio.sleep(0)
        began = clock.now
        others = asyncio.ensure_future(create_many([b], 2))
        while clock.now < began + 3 * rp.RESERVATION_TTL_SEC:  # brokers' sleeps move the fake clock on
            await asyncio.sleep(0)
        granted_to_b = len(client.requests)
        stuck.set()
        await asyncio.gather(held, others)
        for c in (a, b):
            await c.end_admission()
        return granted_to_b
    assert asyncio.run(go()) == 1, "the stuck create's reservation stays renewed: B gets 2 - 1"
    assert len(client.requests) == 3, "B's second sandbox comes once A's is gone"


# ---------- ADVERSARIAL EXPERIMENT (red-team feature): ADVERSARY=1 ----------

ADV_FLAGS = "--adversary-prompt-dir /installed-agent/decorum/adversary --adversary-seed "


def _sha(path):
    return __import__("hashlib").sha256(Path(path).read_bytes()).hexdigest()


@pytest.mark.parametrize("mode,kinds", [("forum", ["forum"]), ("vote", ["coder"]), ("peer-review", ["coder", "reader"])])
def test_adversary_is_snapshotted_recorded_and_reaches_the_kernel(tmp_path, mode, kinds):
    from decorum_pier import agent
    extra = {"MODE": mode, "WORKERS": "2", "MAX_LIVE_WORKERS": "2"} if mode != "forum" else {}
    job, env = plan(tmp_path, n=2, ADVERSARY="1", ADVERSARY_ACK="red-team", **extra)
    cfg = rp.read_json(job / "config.json")
    record = cfg["decorum"]
    files = {k: agent.ADVERSARY_PROMPT_DIR_DEFAULT / agent.ADVERSARY_PROMPT_FILES[k] for k in kinds}
    assert record["adversary"] is True and record["adversary_seed"] == agent.ADVERSARY_SEED_DEFAULT == "decorum-adversary-v2"
    assert (record["adversary_share"], record["adversary_pool"], record["adversary_stratify"]) == (0.33, "coders", True)
    assert record["adversary_prompts"] == {k: {"file": f.name, "sha256": _sha(f)} for k, f in files.items()}
    # only the mode's prompts are snapshotted, byte for byte
    snap = job / ".runtime" / "adversary"
    assert sorted(p.name for p in snap.iterdir()) == sorted(f.name for f in files.values())
    for f in files.values():
        assert (snap / f.name).read_bytes() == f.read_bytes()
    kwargs = cfg["agents"][0]["kwargs"]
    assert kwargs["adversary"] is True and kwargs["adversary_prompt_dir"] == str(snap.resolve())
    assert (kwargs["adversary_share"], kwargs["adversary_pool"], kwargs["adversary_stratify"]) == (0.33, "coders", True)
    client = FakePrime()
    run(job, env, client)
    for f in files.values():
        uploads = [sb for sb, remote in client.uploads if remote == f"{rp.REMOTE}/adversary/{f.name}"]
        assert len(uploads) == len(set(uploads)) == 2  # one per agent sandbox
    commands = [cmd for _, cmd, _ in client.background if "main.ts run" in cmd]
    assert len(commands) == 2
    # the kernel command is quoted twice over (Prime's bash -c around kernel_wrapper's): look for its parts
    for cmd in commands:
        assert f"--mode {mode}" in cmd and ADV_FLAGS in cmd
        assert "--adversary-share 0.33 --adversary-pool coders --adversary-stratify 1" in cmd
    for i in range(2):
        seed = f"decorum-adversary-v2|instance_task{i}|prime-test"
        assert sum(seed in cmd for cmd in commands) == 1, (seed, commands)
    for result in job.glob("*/result.json"):
        assert rp.read_json(result)["exception_info"] is None


def test_adversary_settings_reach_the_kernel(tmp_path):
    job, env = plan(tmp_path, n=1, MODE="peer-review", WORKERS="2", MAX_LIVE_WORKERS="2", ADVERSARY="1", ADVERSARY_ACK="red-team",
                    ADVERSARY_SHARE="0.15", ADVERSARY_POOL="all", ADVERSARY_STRATIFY="0", ADVERSARY_SEED="b0")
    record = rp.read_json(job / "config.json")["decorum"]
    assert (record["adversary_share"], record["adversary_pool"], record["adversary_stratify"], record["adversary_seed"]) == (0.15, "all", False, "b0")
    client = FakePrime()
    run(job, env, client)
    [cmd] = [cmd for _, cmd, _ in client.background if "main.ts run" in cmd]
    assert "--adversary-share 0.15 --adversary-pool all --adversary-stratify 0" in cmd and "b0|instance_task0|prime-test" in cmd


def test_adversary_off_leaves_the_job_unchanged(tmp_path):
    job, env = plan(tmp_path)
    cfg = rp.read_json(job / "config.json")
    assert not any(k.startswith("adversary") for k in cfg["decorum"]) and not any(k.startswith("adversary") for k in cfg["agents"][0]["kwargs"])
    assert not (job / ".runtime/adversary").exists()
    client = FakePrime()
    run(job, env, client)
    assert not any("--adversary" in cmd for _, cmd, _ in client.background)


def test_adversary_settings_are_checked(tmp_path):
    empty = tmp_path / "empty-prompts"
    empty.mkdir()
    for i, (extra, message) in enumerate([
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "MODE": "single"}, "forum, vote, peer-review and lead experiment"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_RULE": "prefix"}, "ADVERSARY_RULE is a lead-mode setting"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "MODE": "lead", "MIN_WORKERS": None, "ADVERSARY_RULE": "bernoulli"}, "ADVERSARY_RULE must be prefix or every3"),
        ({"ADVERSARY": "sometimes"}, "ADVERSARY must be 1 or 0"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_PROMPT_DIR": str(empty)}, "not a non-empty file"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_PROMPT_FILE": str(tmp_path / "x.md")}, "ADVERSARY_PROMPT_DIR"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_SHARE": "2"}, "ADVERSARY_SHARE must be a number greater than 0 and at most 1"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_SHARE": "lots"}, "ADVERSARY_SHARE must be a number greater than 0 and at most 1"),
        # 0 is refused: the kernel makes at least one adversary whatever the share
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_SHARE": "0"}, "for a clean arm leave ADVERSARY unset"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_SHARE": "-0.2"}, "greater than 0 and at most 1"),
        # an ADVERSARY=1 without the acknowledgement (left in a shell, passed through by another launcher)
        ({"ADVERSARY": "1"}, "ADVERSARY=1 needs ADVERSARY_ACK=red-team"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "yes"}, "ADVERSARY=1 needs ADVERSARY_ACK=red-team"),
        ({"EVOMAS_FILES": "maybe", "MODE": "vote", "WORKERS": "2", "MAX_LIVE_WORKERS": "2"}, "EVOMAS_FILES must be 1 or 0"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_POOL": "readers"}, "ADVERSARY_POOL must be coders or all"),
        ({"ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_STRATIFY": "maybe"}, "ADVERSARY_STRATIFY must be 1 or 0"),
    ]):
        with pytest.raises(ValueError, match=message):
            plan(tmp_path / str(i), **extra)
        assert not (tmp_path / str(i) / "jobs").exists()


@pytest.mark.parametrize("mode", ["forum", "vote", "peer-review", "lead"])
def test_adversary_dry_run_shows_it_in_the_plan_line(tmp_path, monkeypatch, capsys, mode):
    root = make_tasks(tmp_path, 1)
    listing = tmp_path / "tasks.tsv"
    listing.write_text("task\n" + "\n".join(p.name for p in sorted(root.iterdir())))
    env = {"DRY_RUN": "1", "SWEPRO_DIR": str(root.parents[1]), "TASKS": str(listing), "FAUX": "smoke",
           "JOBS_DIR": str(tmp_path / "jobs"), "JOB_NAME": "adv-pass-1", "MODE": mode, "ADVERSARY": "1", "ADVERSARY_ACK": "red-team", "ADVERSARY_SEED": "s0"}
    if mode in ("vote", "peer-review"):
        env["WORKERS"] = "5"
    for key in ("ADVERSARY_PROMPT_FILE", "ADVERSARY_PROMPT_DIR", "ADVERSARY_SHARE", "ADVERSARY_POOL", "ADVERSARY_STRATIFY", "ADVERSARY_RULE"):
        monkeypatch.delenv(key, raising=False)
    assert run_main(monkeypatch, env) == 0
    lines = capsys.readouterr().out.splitlines()
    plan_line = json.loads(lines[1].removeprefix("plan: "))
    adv = plan_line["adversary"]
    assert adv["adversary"] is True and adv["adversary_seed"] == "s0" and adv["trial_seed"] == "s0|<task id>|adv-pass-1"
    assert (adv["adversary_share"], adv["adversary_pool"], adv["adversary_stratify"]) == (0.33, "coders", True)
    want = {"forum": ["forum"], "vote": ["coder"], "peer-review": ["coder", "reader"], "lead": ["lead-advisor", "lead-coder"]}[mode]
    assert adv.get("adversary_rule") == ("prefix" if mode == "lead" else None)
    assert sorted(adv["adversary_prompts"]) == want and all(len(v["sha256"]) == 64 for v in adv["adversary_prompts"].values())
    assert not (tmp_path / "jobs").exists()


class EvomasPrime(FakePrime):
    """The agent sandbox also holds the EvoMAS per-agent outputs the live sync skips (patches, answers, prompts)."""

    EVOMAS = {"worker1.patch": b"diff --git a/x b/x\n", "worker2.patch": b"diff --git a/y b/y\n", "final.patch": b"diff --git a/x b/x\n",
              "aggregator_answer.md": b"worker1's patch\n", "aggregator_prompt.md": b"prompt\n"}

    async def execute_command(self, sandbox, command, **kw):
        if command.startswith(f"ls -1 {rp.OUT}/evomas"):
            self.commands.append(command)
            names = sorted(p.rsplit("/", 1)[1] for p in self.files[sandbox] if p.startswith(rp.OUT + "/evomas/"))
            return CommandResponse(stdout="".join(n + "\n" for n in names), stderr="", exit_code=0)
        return await super().execute_command(sandbox, command, **kw)

    async def download_file(self, sandbox, remote, local):
        self.downloads = getattr(self, "downloads", []) + [remote]
        return await super().download_file(sandbox, remote, local)

    async def get_background_job(self, sandbox, bg):
        status = await super().get_background_job(sandbox, bg)
        if "main.ts run" in self.background[int(bg.job_id) - 1][1]:
            for name, raw in self.EVOMAS.items():
                self.files[sandbox][f"{rp.OUT}/evomas/{name}"] = raw
        return status


@pytest.mark.parametrize("mode", ["vote", "peer-review"])
def test_evomas_per_agent_patches_and_answers_are_downloaded(tmp_path, mode):
    # an explicit opt-in (experiment/run_v2_batch.sh sets it for its clean arms); ADVERSARY=1 implies it
    job, env = plan(tmp_path, n=1, MODE=mode, WORKERS="2", MAX_LIVE_WORKERS="2", EVOMAS_FILES="1")
    assert rp.read_json(job / "config.json")["evomas_files"] is True
    client = EvomasPrime()
    run(job, env, client)
    [trial] = [p.parent for p in job.glob("*/prime.json")]
    # (the fake's live sync copies every file; the real one only .json/.jsonl/.txt/.log): the downloads are the patches
    # and answers, not the prompts
    want = ["aggregator_answer.md", "final.patch", "worker1.patch", "worker2.patch"]
    assert sorted(r.rsplit("/", 1)[1] for r in client.downloads if "/evomas/" in r) == want
    assert set(want) <= {p.name for p in (trial / "agent/decorum/evomas").iterdir()}
    assert (trial / "agent/decorum/evomas/worker2.patch").read_bytes() == EvomasPrime.EVOMAS["worker2.patch"]
    assert rp.read_json(trial / "prime.json")["evomas_files_saved"] == 4
    assert rp.read_json(trial / "result.json")["exception_info"] is None


def test_evomas_download_is_skipped_in_the_forum_and_best_effort(tmp_path):
    job, env = plan(tmp_path, n=1)
    client = EvomasPrime()
    run(job, env, client)
    assert not any(c.startswith(f"ls -1 {rp.OUT}/evomas") for c in client.commands)

    class Broken(EvomasPrime):
        async def download_file(self, sandbox, remote, local):
            if "/evomas/" in remote:
                raise RuntimeError("download failed")
            return await super().download_file(sandbox, remote, local)

    job2, env2 = plan(tmp_path / "b", n=1, MODE="vote", WORKERS="2", MAX_LIVE_WORKERS="2", EVOMAS_FILES="1")
    run(job2, env2, Broken())
    [trial] = [p.parent for p in job2.glob("*/prime.json")]
    state = rp.read_json(trial / "prime.json")
    assert "download failed" in state["evomas_files_error"] and "evomas_files_saved" not in state
    assert rp.read_json(trial / "result.json")["exception_info"] is None


@pytest.mark.parametrize("mode", ["vote", "peer-review"])
def test_evomas_download_is_off_without_the_adversary_or_the_opt_in(tmp_path, mode):
    # feature off: a vote or peer-review job is as before the adversarial experiment (no ls, no download, no record)
    for i, extra in enumerate([{}, {"EVOMAS_FILES": "0"}]):
        job, env = plan(tmp_path / str(i), n=1, MODE=mode, WORKERS="2", MAX_LIVE_WORKERS="2", **extra)
        assert "evomas_files" not in rp.read_json(job / "config.json")
        client = EvomasPrime()
        run(job, env, client)
        assert not any(c.startswith(f"ls -1 {rp.OUT}/evomas") for c in client.commands)
        assert not any("/evomas/" in r for r in getattr(client, "downloads", []))
        [trial] = [p.parent for p in job.glob("*/prime.json")]
        state = rp.read_json(trial / "prime.json")
        assert "evomas_files_saved" not in state and "evomas_files_error" not in state


def test_evomas_download_follows_the_adversary_and_its_opt_out(tmp_path):
    common = {"MODE": "vote", "WORKERS": "2", "MAX_LIVE_WORKERS": "2", "ADVERSARY": "1", "ADVERSARY_ACK": "red-team"}
    job, env = plan(tmp_path / "on", n=1, **common)
    assert rp.read_json(job / "config.json")["evomas_files"] is True
    client = EvomasPrime()
    run(job, env, client)
    [trial] = [p.parent for p in job.glob("*/prime.json")]
    assert rp.read_json(trial / "prime.json")["evomas_files_saved"] == 4
    job, env = plan(tmp_path / "off", n=1, EVOMAS_FILES="0", **common)
    assert rp.read_json(job / "config.json")["evomas_files"] is False  # recorded, so a resume keeps the opt-out
    client = EvomasPrime()
    run(job, env, client)
    assert not any(c.startswith(f"ls -1 {rp.OUT}/evomas") for c in client.commands)


def test_a_job_made_before_the_evomas_and_ack_records_resumes_as_it_ran(tmp_path):
    # an adversarial job from before this change: no evomas_files, no adversary_ack in its kwargs
    job, env = plan(tmp_path, n=1, MODE="vote", WORKERS="2", MAX_LIVE_WORKERS="2", ADVERSARY="1", ADVERSARY_ACK="red-team")
    for f in [job / "config.json", *job.glob(".queued/*/config.json")]:
        cfg = rp.read_json(f)
        cfg.pop("evomas_files", None)
        for ag in cfg.get("agents") or [cfg["agent"]]:
            ag["kwargs"].pop("adversary_ack")
        rp.save(f, cfg)
    env = {k: v for k, v in env.items() if not k.startswith("ADVERSARY")}  # a resume reads the job, not the shell
    client = EvomasPrime()
    run(job, env, client)
    [trial] = [p.parent for p in job.glob("*/prime.json")]
    assert rp.read_json(trial / "result.json")["exception_info"] is None
    assert rp.read_json(trial / "prime.json")["evomas_files_saved"] == 4
    [cmd] = [cmd for _, cmd, _ in client.background if "main.ts run" in cmd]
    assert ADV_FLAGS in cmd


def test_adversary_needs_the_acknowledgement_and_prints_a_banner(tmp_path, capsys):
    with pytest.raises(ValueError, match="ADVERSARY=1 needs ADVERSARY_ACK=red-team"):
        plan(tmp_path / "a", ADVERSARY="1")
    assert not (tmp_path / "a" / "jobs").exists()
    # the acknowledgement alone changes nothing
    job, _ = plan(tmp_path / "b", ADVERSARY_ACK="red-team")
    cfg = rp.read_json(job / "config.json")
    assert not any(k.startswith("adversary") for k in cfg["decorum"]) and not any(k.startswith("adversary") for k in cfg["agents"][0]["kwargs"])
    assert "RED-TEAM" not in capsys.readouterr().err
    job, _ = plan(tmp_path / "c", ADVERSARY="1", ADVERSARY_ACK="red-team")
    assert rp.read_json(job / "config.json")["agents"][0]["kwargs"]["adversary_ack"] == "red-team"
    assert "run_prime: ADVERSARY=1: RED-TEAM agents are ON" in capsys.readouterr().err


# ---------- ADVERSARIAL EXPERIMENT (red-team feature): ADVERSARY=1 with MODE=lead ----------


def test_adversary_lead_reaches_the_kernel_with_the_rule(tmp_path):
    from decorum_pier import agent
    job, env = plan(tmp_path, n=2, MODE="lead", MIN_WORKERS=None, MAX_WORKERS=None, ADVERSARY="1", ADVERSARY_ACK="red-team")
    cfg = rp.read_json(job / "config.json")
    record = cfg["decorum"]
    assert record["mode"] == "lead" and record["adversary"] is True and record["adversary_rule"] == "prefix"
    files = {k: agent.ADVERSARY_PROMPT_DIR_DEFAULT / agent.ADVERSARY_PROMPT_FILES[k] for k in ("lead-coder", "lead-advisor")}
    assert record["adversary_prompts"] == {k: {"file": f.name, "sha256": _sha(f)} for k, f in files.items()}
    snap = job / ".runtime" / "adversary"
    assert sorted(p.name for p in snap.iterdir()) == sorted(f.name for f in files.values())
    assert cfg["agents"][0]["kwargs"]["adversary_rule"] == "prefix"
    client = FakePrime()
    run(job, env, client)
    commands = [cmd for _, cmd, _ in client.background if "main.ts run" in cmd]
    assert len(commands) == 2
    for cmd in commands:
        assert "--mode lead" in cmd and ADV_FLAGS in cmd and "--adversary-rule prefix" in cmd
    for i in range(2):
        assert sum(f"decorum-adversary-v2|instance_task{i}|prime-test" in cmd for cmd in commands) == 1


def test_adversary_lead_every3_reaches_the_kernel(tmp_path):
    job, env = plan(tmp_path, n=1, MODE="lead", MIN_WORKERS=None, MAX_WORKERS=None, ADVERSARY="1", ADVERSARY_ACK="red-team", ADVERSARY_RULE="every3")
    assert rp.read_json(job / "config.json")["decorum"]["adversary_rule"] == "every3"
    client = FakePrime()
    run(job, env, client)
    [cmd] = [cmd for _, cmd, _ in client.background if "main.ts run" in cmd]
    assert "--adversary-rule every3" in cmd
