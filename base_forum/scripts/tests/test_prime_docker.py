"""Optional real-runtime witness. Docker stands in for Prime's VM transport only.

DECORUM_DOCKER_WITNESS_IMAGE=decorum-prime-witness:local pytest .../test_prime_docker.py
This does not qualify Prime's actual API, image import or VM compatibility.
"""
import asyncio
import json
import os
import shlex
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from test_prime import plan
import run_prime as rp
from prime_sandboxes import BackgroundJob, BackgroundJobStatus, CommandResponse

IMAGE = os.environ.get("DECORUM_DOCKER_WITNESS_IMAGE")
pytestmark = pytest.mark.skipif(not IMAGE, reason="set DECORUM_DOCKER_WITNESS_IMAGE to run real containers")


class DockerTransport:
    def __init__(self):
        self.ids = set()
        self.created = []
        self.offline = set()

    async def cli(self, *args):
        p = await asyncio.create_subprocess_exec("docker", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        stdout, stderr = await p.communicate()
        if p.returncode:
            raise RuntimeError(stderr.decode())
        return stdout.decode()

    async def list(self, **kwargs):
        return NS(total=len(self.ids))

    async def create(self, request):
        assert request.arch == "amd64" and request.cpu_cores == 1 and request.memory_gb == 4
        sandbox = (await self.cli("run", "-d", "--platform", "linux/amd64", "--cpus", "1", "--memory", "4g", "--label", "decorum-prime-witness", IMAGE)).strip()
        self.ids.add(sandbox); self.created.append(sandbox)
        return NS(id=sandbox)

    async def wait_for_creation(self, sandbox):
        await self.cli("exec", sandbox, "python3", "-c", "print('ready')")

    async def execute_command(self, sandbox, command, env=None, **kwargs):
        args = ["exec"]
        for k, v in (env or {}).items(): args += ["-e", f"{k}={v}"]
        p = await asyncio.create_subprocess_exec("docker", *args, sandbox, "bash", "-c", command,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await p.communicate()
        return CommandResponse(stdout=out.decode(), stderr=err.decode(), exit_code=p.returncode)

    async def upload_file(self, sandbox, remote, local):
        await self.cli("exec", sandbox, "mkdir", "-p", str(Path(remote).parent))
        await self.cli("cp", str(local), f"{sandbox}:{remote}")

    async def download_file(self, sandbox, remote, local):
        await self.cli("cp", f"{sandbox}:{remote}", str(local))

    async def set_network(self, sandbox, allow=None, deny=None):
        # The scripted agent never calls a model; deny all network for its phase.
        if allow == ["*"]:
            if sandbox in self.offline:
                await self.cli("network", "connect", "bridge", sandbox)
                self.offline.remove(sandbox)
        elif sandbox not in self.offline:
            await self.cli("network", "disconnect", "bridge", sandbox)
            self.offline.add(sandbox)
        return NS(applied=True)

    async def start_background_job(self, sandbox, command, env=None, **kwargs):
        name = "verifier" if "bash /tests/test.sh" in command else "agent"
        shell = shlex.join(["bash", "-c", command]) + f"; echo $? > /tmp/{name}.exit"
        args = ["exec", "-d"]
        for k, v in (env or {}).items(): args += ["-e", f"{k}={v}"]
        await self.cli(*args, sandbox, "bash", "-c", shell)
        return BackgroundJob(job_id=name, sandbox_id=sandbox, stdout_log_file="/tmp/out", stderr_log_file="/tmp/err", exit_file=f"/tmp/{name}.exit")

    async def get_background_job(self, sandbox, job):
        out = await self.cli("exec", sandbox, "bash", "-c", f"if [ -f {job.exit_file} ]; then cat {job.exit_file}; else echo pending; fi")
        return BackgroundJobStatus(job_id=job.job_id, completed=out.strip() != "pending",
                                   exit_code=None if out.strip() == "pending" else int(out.strip()))

    async def delete(self, sandbox):
        if sandbox in self.ids:
            await self.cli("rm", "-f", sandbox)
            self.ids.remove(sandbox)


@pytest.mark.parametrize("mode", ["single", "forum"])
def test_real_scripted_agent_exports_patch_and_passes_a_fresh_verifier(tmp_path, mode):
    job, env = plan(tmp_path)
    cfg = rp.read_json(job / "config.json")
    agent_class = "decorum_pier:DecorumSingle" if mode == "single" else "decorum_pier:DecorumForum"
    cfg["agents"][0]["import_path"] = agent_class
    cfg["agents"][0]["kwargs"].update(min_workers="3", max_workers="3", max_live_workers="3")
    rp.save(job / "config.json", cfg)
    trial = next(job.glob("instance_*"))
    cfg = rp.read_json(trial / "config.json")
    cfg["agent"] = rp.read_json(job / "config.json")["agents"][0]
    rp.save(trial / "config.json", cfg)
    task = Path(cfg["task"]["path"])
    expected = {"DECORUM_SMOKE_single.md": "written by the single agent\n"} if mode == "single" else {
        f"DECORUM_SMOKE_w{i}.md": f"written by w{i}\n" for i in range(1, 4)}
    (task / "tests/test.sh").write_text('''#!/bin/bash
mkdir -p /logs/verifier
cd /app
python3 - <<'PY'
import json,pathlib
expected=''' + repr(expected) + '''
ok=all(pathlib.Path(name).read_text() == content for name,content in expected.items())
tests=[{'name':'target','status':'PASSED' if ok else 'FAILED'}, {'name':'regression','status':'PASSED' if pathlib.Path('README.md').read_text()=='baseline\\n' else 'FAILED'}]
pathlib.Path('/logs/verifier/output.json').write_text(json.dumps({'tests':tests}))
pathlib.Path('/logs/verifier/reward.txt').write_text(str(int(all(t['status']=='PASSED' for t in tests))))
PY
''')
    state = rp.read_json(trial / "prime.json")
    state["task_sha256"] = rp.package_hash(task)
    rp.save(trial / "prime.json", state)
    client = DockerTransport()
    async def witness():
        try:
            await rp.Coordinator(job, client, None, env, poll=0.5).run()
        finally:
            for sandbox in list(client.ids): await client.delete(sandbox)
    asyncio.run(witness())
    result = rp.read_json(trial / "result.json")
    assert result["exception_info"] is None, result
    assert result["verifier_result"]["rewards"]["reward"] == 1
    assert len(client.created) == 2 and client.created[0] != client.created[1]
    assert all(name in (trial / "model.patch").read_text() for name in expected)
    assert rp.read_json(trial / "agent/decorum/summary.json")["mode"] == mode
    assert not client.ids
