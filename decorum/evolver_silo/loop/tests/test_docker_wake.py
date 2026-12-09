"""`proposer.probe_isolation` and a Docker Desktop that is asleep (its Resource Saver stops the VM after a while idle;
then `docker version` and `docker image inspect` fail at once until a call wakes it). The probe makes one wake-up call
(`docker info`), then asks again every 5 s for up to 120 s; the refusal of `host_user` shows Docker's last error.
Free: a fake docker client, the wait replaced by a recorder; nothing is run."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from fixtures.e4 import support
from loop import evolve, proposer

ASLEEP = ("Cannot connect to the Docker daemon at unix:///Users/x/.docker/run/docker.sock. Is the docker daemon "
          "running?\n")
ALLOWED = {"api": True, "others": {"1.1.1.1": False, "example.com": False}}


class SleepyDocker:
    """Fails `version` and `image inspect` at once (exit 1, Docker's own text) until `wakes_after` failed calls, then
    answers everything as a working Docker does; `never` keeps failing."""

    def __init__(self, wakes_after: int = 0, never: bool = False, stderr: str = ASLEEP):
        self.calls: list[list[str]] = []
        self.failures, self.wakes_after, self.never, self.stderr = 0, wakes_after, never, stderr

    def __call__(self, args: list[str], timeout: float) -> subprocess.CompletedProcess:
        self.calls.append(args)
        if args[0] in ("version", "image") and (self.never or self.failures < self.wakes_after):
            self.failures += 1
            return subprocess.CompletedProcess(args, 1, "", self.stderr)
        if args[0] == "info" and (self.never or self.failures < self.wakes_after):
            return subprocess.CompletedProcess(args, 1, "", self.stderr)
        out = "172.30.0.2\n" if args[0] == "inspect" else ""
        if args[0] == "run" and "node" in args and "-d" not in args:
            out = json.dumps(ALLOWED) + "\n"
        return subprocess.CompletedProcess(args, 0, out, "")


@pytest.fixture
def waits():
    seen: list[float] = []
    return seen


def test_a_sleeping_docker_is_woken_and_polled_until_it_answers(waits):
    docker = SleepyDocker(wakes_after=5)
    assert proposer.probe_isolation(support.config(), "t1", docker, sleep=waits.append) == "container"
    verbs = [c[0] for c in docker.calls]
    assert verbs[:3] == ["version", "version", "info"]  # asked twice, then the one wake-up call
    assert verbs.count("info") == 1
    assert waits and set(waits) == {proposer.DOCKER_WAKE_POLL_SEC} and len(waits) <= 3
    assert proposer.last_probe_problem() is None


def test_a_docker_that_never_wakes_gives_host_user_with_its_last_error(waits):
    docker = SleepyDocker(never=True)
    assert proposer.probe_isolation(support.config(), "t1", docker, sleep=waits.append) == "host_user"
    assert len(waits) == int(proposer.DOCKER_WAKE_SEC / proposer.DOCKER_WAKE_POLL_SEC) == 24  # about 120 s
    assert [c[0] for c in docker.calls].count("info") == 1
    problem = proposer.last_probe_problem()
    assert problem.startswith("`docker version` exited 1: Cannot connect to the Docker daemon")
    assert "\n" not in problem and problem.endswith("Is the docker daemon running?")
    why = proposer.isolation_refusal("host_user", support.config(), "local", "", problem)
    assert why.startswith("isolation level host_user is weaker than the required container")
    assert "Docker did not answer" in why and "after waiting up to 120 s" in why
    assert "Cannot connect to the Docker daemon at unix:///Users/x/.docker/run/docker.sock" in why


def test_a_missing_image_is_not_waited_for(waits):
    docker = SleepyDocker(never=True, stderr="Error response from daemon: No such image: decorum-proposer:test\n")
    real = docker.__call__

    def only_image_fails(args, timeout):
        if args[0] == "version":
            docker.calls.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")
        return real(args, timeout)

    assert proposer.probe_isolation(support.config(), "t1", only_image_fails, sleep=waits.append) == "host_user"
    assert waits == [] and "info" not in [c[0] for c in docker.calls]
    assert "No such image: decorum-proposer:test" in proposer.last_probe_problem()


def test_the_error_text_is_trimmed():
    res = subprocess.CompletedProcess(["version"], 1, "", "x" * 1000)
    text = proposer._docker_problem(["version"], res)
    assert len(text) < 400 and text.endswith("...")


def test_the_loop_refusal_shows_dockers_last_error(tmp_path, monkeypatch, waits):
    """`evolve.isolation` through `ClaudeCodeProposer` (the real probe, its docker client replaced): exit 2 and the
    message carries Docker's stderr."""
    docker = SleepyDocker(never=True)
    monkeypatch.setattr(proposer, "run_docker", docker)
    monkeypatch.setattr(proposer, "_sleep", waits.append)
    cfg = support.config()
    run_dir = tmp_path / "decorum" / "evolver" / "runs" / "explore-x"
    events: list[dict] = []
    ctx = SimpleNamespace(proposer=evolve.ClaudeCodeProposer(cfg), run_dir=run_dir, config=cfg,
                          backend=SimpleNamespace(label="local"), tree=tmp_path,
                          log=SimpleNamespace(event=lambda *a, **k: events.append(k)))
    with pytest.raises(evolve.Exit) as e:
        evolve.isolation(ctx, None)
    assert e.value.code == evolve.ENV
    assert "refused before any paid call: isolation level host_user" in e.value.message
    assert "Cannot connect to the Docker daemon" in e.value.message and len(waits) == 24
    assert "Cannot connect to the Docker daemon" in events[0]["reason"]
    # once Docker answers again, the kept error is gone
    monkeypatch.setattr(proposer, "run_docker", SleepyDocker())
    assert evolve.isolation(ctx, None) == "container" and ctx.proposer.docker_error is None
