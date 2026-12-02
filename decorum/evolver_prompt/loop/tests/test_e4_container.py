"""Q-E4-9: the container command and the `isolation_level` gate (02 EA-48; 06 WE4.7) (07-test-plan.md, E4).
Free: the command is built and inspected, Docker is never run (a fake client and a stand-in `docker` script)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import LOOP_FIXTURES
from test_e4_workspace import prompt_source
from fixtures.e4 import support
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from loop import proposer, workspace

SID = "6f0e0000-0000-4000-8000-000000000001"


@pytest.fixture(autouse=True)
def no_wake_wait(monkeypatch):
    """A probe that finds no Docker waits for it to wake (`proposer._docker_ready`); not here."""
    monkeypatch.setattr(proposer, "_sleep", lambda seconds: None)


@pytest.fixture(scope="module")
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("container")
    ws, _, _ = support.build(tmp, source=prompt_source(tmp))
    yield ws
    workspace.remove(ws)


def _mounts(argv: list[str]) -> list[tuple[str, str, str]]:
    return [tuple(argv[i + 1].split(":")) for i, a in enumerate(argv) if a == "-v"]


def _flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


def test_q_e4_9_mounts_only_the_workspace_with_four_writable_folders(ws, tmp_path):
    cfg = support.config()
    env_file, node_modules = tmp_path / "private" / "session.env", tmp_path / "node_modules"
    inner = proposer.build_command(cfg, "the prompt", SID, resume=False, sandbox=False)
    argv = proposer.container_command(cfg, ws, inner, env_file=env_file, node_modules=node_modules,
                                      network="decorum-net-prompt-t1-c002", egress_ip="172.30.0.2")
    child = f"/work/repo/decorum/versions/{ws.child}"
    assert sorted(_mounts(argv)) == sorted([
        (str(ws.path), "/work", "ro"), (str(ws.child_dir), child, "rw"), (str(ws.out), "/work/out", "rw"),
        (str(ws.home), "/work/home", "rw"),
        (str(node_modules), "/deps/node_modules", "ro"),
        (str(node_modules), "/work/repo/decorum/kernel/node_modules", "ro")])  # node and main.ts work from repo/
    for src, _, mode in _mounts(argv):  # evidence/ and repo/ outside the child stay under the read-only /work
        if mode == "rw":
            assert Path(src) in ws.writable
            assert ws.evidence not in Path(src).parents and Path(src) != ws.evidence
    assert argv[:3] == ["docker", "run", "--rm"]
    assert _flag(argv, "--name") == "decorum-proposer-prompt-t1-c002"
    assert _flag(argv, "--network") == "decorum-net-prompt-t1-c002"
    assert _flag(argv, "--add-host") == "api.anthropic.com:172.30.0.2"  # egress only to the model API endpoint
    assert _flag(argv, "--user") == f"{os.getuid()}:{os.getgid()}"
    assert _flag(argv, "--cap-drop") == "ALL" and "--read-only" in argv
    assert _flag(argv, "--security-opt") == "no-new-privileges"
    assert _flag(argv, "-w") == "/work" and _flag(argv, "--env-file") == str(env_file)
    assert (_flag(argv, "--pids-limit"), _flag(argv, "--memory"), _flag(argv, "--memory-swap")) == ("512", "4g", "4g")
    tmpfs = {t.split(":")[0]: t for t in (argv[i + 1] for i, a in enumerate(argv) if a == "--tmpfs")}
    assert set(tmpfs) == {"/work/tmp", "/tmp"}  # in-memory, inside the container: never a host folder
    assert f"uid={os.getuid()},gid={os.getgid()},mode=0700" in tmpfs["/work/tmp"]  # TMPDIR is the session uid's
    image_at = argv.index("decorum-proposer:test")
    assert argv[image_at + 1:image_at + 3] == ["/bin/sh", "-c"] and argv[image_at + 4:] == ["sh", *inner]
    script = argv[image_at + 3]  # exec env -i NAME="$NAME"... "$@": the allow-list, nothing of the image's ENV
    assert script.startswith("exec env -i ") and script.endswith(' "$@"')
    assert script.split()[3:-1] == [f'{n}="${n}"' for n in proposer.allow_list(cfg)]
    values_checked = {i + 1 for i, a in enumerate(argv) if a in ("-v", "-w", "--tmpfs")}
    others = [a for i, a in enumerate(argv[:image_at]) if a.startswith("/") and i not in values_checked]
    assert others == [str(env_file)]  # read by the docker client; never mounted
    assert not any(str(tmp_path) in a or str(ws.path) in a for a in inner)


def test_q_e4_9_the_cli_command_confirmed_flags(ws):
    cfg = support.config()
    first = proposer.build_command(cfg, "the prompt", SID, resume=False, sandbox=False)
    assert first[:3] == ["claude", "-p", "the prompt"]
    assert _flag(first, "--model") == "test-model" and _flag(first, "--output-format") == "stream-json"
    assert "--verbose" in first and _flag(first, "--permission-mode") == "acceptEdits"
    assert _flag(first, "--allowedTools") == "Read,Glob,Grep,Write,Edit,Bash"
    assert _flag(first, "--disallowedTools") == "WebFetch,WebSearch,Agent"
    assert _flag(first, "--session-id") == SID and "--resume" not in first
    for f in ("--bare", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands"):
        assert f in first
    assert _flag(first, "--setting-sources") == "" and "--settings" not in first
    again = proposer.build_command(cfg, proposer.REPAIR_PROMPT, SID, resume=True, sandbox=True)
    assert _flag(again, "--resume") == SID and "--session-id" not in again
    sandbox = json.loads(_flag(again, "--settings"))["sandbox"]
    assert sandbox["enabled"] and sandbox["failIfUnavailable"] and not sandbox["allowUnsandboxedCommands"]
    assert sandbox["network"]["allowedDomains"] == []


class FakeDocker:
    """A docker client that runs nothing: it records calls and answers from a script."""

    def __init__(self, fail: tuple[str, ...] = (), probe: dict | None = None):
        self.calls: list[list[str]] = []
        self.fail, self.probe = fail, probe

    def __call__(self, args: list[str], timeout: float) -> subprocess.CompletedProcess:
        self.calls.append(args)
        verb = " ".join(args[:2]) if args[0] in ("network", "image") else args[0]
        if verb in self.fail:
            return subprocess.CompletedProcess(args, 1, "", f"{verb} failed")
        out = ""
        if verb == "inspect":
            out = "172.30.0.2\n"
        elif verb == "run" and "node" in args and "-d" not in args:
            out = json.dumps(self.probe) + "\n"
        return subprocess.CompletedProcess(args, 0, out, "")


ALLOWED = {"api": True, "others": {"1.1.1.1": False, "example.com": False}}


@pytest.mark.parametrize("docker, level", [
    (FakeDocker(fail=("version",)), "host_user"),
    (FakeDocker(fail=("image inspect",)), "host_user"),
    (FakeDocker(probe=ALLOWED), "container"),
    (FakeDocker(probe={"api": True, "others": {"1.1.1.1": False, "example.com": True}}), "container_open_net"),
    (FakeDocker(probe={"api": False, "others": {"1.1.1.1": False, "example.com": False}}), "container_open_net"),
    (FakeDocker(fail=("network create",), probe=ALLOWED), "container_open_net"),
])
def test_q_e4_9_probe_isolation_measures_the_level(docker, level):
    assert proposer.probe_isolation(support.config(), "t1", docker) == level


def test_q_e4_9_a_docker_slow_to_wake_is_asked_again_before_host_user():
    class Waking(FakeDocker):
        def __call__(self, args, timeout):
            if args[0] == "version" and not any(c[0] == "version" for c in self.calls):
                self.calls.append(args)
                return subprocess.CompletedProcess(args, 124, "", "no answer in 90 s")
            return super().__call__(args, timeout)
    docker = Waking(probe=ALLOWED)
    assert proposer.probe_isolation(support.config(), "t1", docker) == "container"
    assert [c[0] for c in docker.calls[:3]] == ["version", "version", "image"]
    why = proposer.isolation_refusal("host_user", support.config(), "local", "")
    assert why.startswith("isolation level host_user is weaker than the required container") and \
        "Docker did not answer" in why


def test_q_e4_9_egress_forwarder_setup_and_teardown():
    docker = FakeDocker(probe=ALLOWED)
    proposer.probe_isolation(support.config(), "t1", docker)
    verbs = [" ".join(c[:2]) if c[0] == "network" else c[0] for c in docker.calls]
    assert verbs == ["version", "image", "rm", "rm", "network rm", "network create", "run", "network connect",
                     "inspect", "run", "rm", "network rm", "rm"]  # names a crashed host left are removed first
    assert docker.calls[2] == docker.calls[-1] == ["rm", "-f", "decorum-probe-prompt-t1"]  # the probe container too
    create, forwarder, probe = docker.calls[5], docker.calls[6], docker.calls[9]
    assert create == ["network", "create", "--internal", "decorum-net-prompt-t1-probe"]
    assert _flag(forwarder, "--network") == "bridge" and forwarder[-1] == "api.anthropic.com"
    assert (_flag(forwarder, "--pids-limit"), _flag(forwarder, "--memory")) == ("64", "128m")
    assert "server.maxConnections = 64" in forwarder[forwarder.index("-e") + 1]
    assert forwarder[forwarder.index("-e") + 1] == (proposer.CONTAINER_DIR / "egress_forwarder.js").read_text()
    assert _flag(probe, "--network") == "decorum-net-prompt-t1-probe"
    assert _flag(probe, "--add-host") == "api.anthropic.com:172.30.0.2"
    assert probe[-3:] == ["api.anthropic.com", "1.1.1.1", "example.com"]
    failing = FakeDocker(fail=("network connect",))
    with pytest.raises(proposer.EgressError):
        with proposer._egress(support.config(), "t1-c002", failing):
            pass
    assert failing.calls[-2:] == [["rm", "-f", "decorum-egress-prompt-t1-c002"], ["network", "rm", "decorum-net-prompt-t1-c002"]]


def test_q_e4_9_a_weaker_level_records_itself_and_runs_with_the_cli_sandbox(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("DECORUM_PROPOSER_API_KEY", "sk-proposer-test")
    state = tmp_path / "docker-state"
    state.mkdir()
    monkeypatch.setenv("DOCKER_CONFIG", str(state))
    monkeypatch.setenv("PATH", f"{LOOP_FIXTURES / 'e4' / 'docker'}{os.pathsep}{os.environ['PATH']}")
    trial = tmp_path / "trial.env"
    trial.write_text("MOONSHOT_API_KEY=sk-trial\n")
    launch = proposer.Launch(level="container_open_net", log=tmp_path / "host" / "session-1.jsonl", phase="rounds",
                             node_modules=tmp_path / "node_modules", trial_env_file=trial)
    result = proposer.run(ws, support.config(), launch)
    assert result.record(tmp_path)["isolation_level"] == "container_open_net"
    assert (result.cost_usd, result.cost_source, result.launch_failed) == (0.5, "cli", False)
    calls = [json.loads(line)["argv"] for line in (state / "calls.jsonl").read_text().splitlines()]
    session = calls[0]
    assert _flag(session, "--network") == "bridge" and "--add-host" not in session
    assert json.loads(_flag(session, "--settings"))["sandbox"]["enabled"] is True
    assert calls[1] == ["rm", "-f", "decorum-proposer-prompt-t1-c002"]


PAID, FREE = "local", ("fake", "faux")


@pytest.mark.parametrize("measured, required, accepted, prereg, refused", [
    ("container", "container", False, "", False),
    ("container_open_net", "container", True, "isolation_level_accepted: container_open_net\n", True),
    ("container_open_net", "container_open_net", False, "", True),
    ("container_open_net", "container_open_net", True, "isolation_level_accepted: host_user\n", True),
    # refused even with the owner's acceptance until its CLI sandbox is shown to start in the container
    ("container_open_net", "container_open_net", True, "isolation_level_accepted: container_open_net\n", True),
    ("host_user", "host_user", False, "isolation_level_accepted: host_user\n", True),
    ("host_user", "host_user", True, "signed_by: owner\nisolation_level_accepted: host_user\n", False),
    ("host_user", "container_open_net", True, "isolation_level_accepted: host_user\n", True),
])
def test_q_e4_9_a_paid_round_needs_container_or_the_owners_written_acceptance(measured, required, accepted, prereg,
                                                                            refused):
    cfg = support.config(isolation_level=required, isolation_accepted=accepted)
    reason = proposer.isolation_refusal(measured, cfg, PAID, prereg)
    assert (reason is not None) is refused, reason
    for backend in FREE:  # fake and faux rounds are never refused
        assert proposer.isolation_refusal(measured, cfg, backend, "") is None


def test_q_e4_9_container_open_net_refusal_says_why():
    cfg = support.config(isolation_level="container_open_net", isolation_accepted=True)
    reason = proposer.isolation_refusal("container_open_net", cfg, PAID, "isolation_level_accepted: container_open_net")
    assert "sandbox" in reason and "even with the owner's acceptance" in reason
    assert not hasattr(proposer, "NESTED_SANDBOX")


@pytest.mark.parametrize("stderr, gone", [("Error: No such container: decorum-proposer-prompt-t1-c002", True),
                                          ("Error response from daemon: No such object: x", True),
                                          ("Cannot connect to the Docker daemon at unix:///var/run/docker.sock", False),
                                          ("no answer in 30 s", False), ("", False),
                                          ("[Errno 2] No such file or directory: 'docker'", False)])  # no docker
def test_q_e4_9_cleanup_counts_only_no_such_container_as_gone(ws, stderr, gone):
    def docker(args, timeout):
        rc = 1 if args[0] == "inspect" else 0
        return subprocess.CompletedProcess(args, rc, "", stderr if args[0] == "inspect" else "")

    assert proposer.cleanup(ws, docker) is gone
