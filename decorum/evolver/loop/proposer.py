"""The proposer session: environment, command, container, timeout, repair turn and cost (02 sections 7 and 9.2;
EA-23, EA-32 a b c g h, EA-48; 04 sections 1, 11, 12, 15).

Where the loop calls this module (02 section 4):

- `init`: `probe_isolation` gives `state.isolation_level`; `isolation_refusal` with the configured level (exit 2 when
  it returns a reason).
- `propose`: `probe_isolation` again, then `isolation_refusal` (exit 2, before the session); `render_task` for
  `TASK.md`; `workspace.create`; `run`; `parse_cost` is inside `run`, and `ProposerResult.record` is the content of
  `result-1.json`, written last (EA-45). `EnvironmentRefused` from `run` is exit 2 before any session (EA-32 b).
  A result with `launch_failed` is `void:proposer_failed`; `proposer_unavailable` tells when that stops the run.
  A result whose `cost_usd` is None (a launch failure with no cost in its log) gets no spend entry.
- `repair`: `repair` with `stage0/check-result.json`; `result-2.json` likewise.
- Resuming `propose` or `repair` after a crash: `cleanup` removes the session's container by name (EA-14).

The CLI flag spellings were confirmed against the installed CLI (Claude Code 2.1.333, `claude --help`) in E4 (WE4.6).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Mapping

from loop.workspace import CLI_CONFIG_DIR, LOOP, Workspace

log = logging.getLogger(__name__)

LEVELS = ("host_user", "container_open_net", "container")  # weakest first (EA-48)
FREE_BACKENDS = ("fake", "faux")
PROPOSER_FAILED = "void:proposer_failed"

CLI = "claude"
CLI_KEY = "ANTHROPIC_API_KEY"  # the name the CLI reads its key from (EA-32 a)
CLI_CONFIG_ENV = "CLAUDE_CONFIG_DIR"  # the CLI's configuration folder (EA-32 a)
ALLOW_LIST = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "DECORUM_NODE_MODULES", CLI_KEY, CLI_CONFIG_ENV)
ALLOWED_TOOLS = "Read,Glob,Grep,Write,Edit,Bash"
DISALLOWED_TOOLS = "WebFetch,WebSearch,Agent"
# Shell network denied by the CLI's sandbox: the fallback below level `container` (EA-48). failIfUnavailable makes a
# sandbox that cannot start end the session instead of running it unsandboxed.
SANDBOX_SETTINGS = {"sandbox": {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
                                "network": {"allowedDomains": []}}}

FIXED_SENTENCE = "Your task is below; the same text is in TASK.md in your working directory."  # 04 section 11
REPAIR_PROMPT = """Stage 0 failed. Read out/check-result.json, fix, finish.

Each record has a step, a code, a message and, where known, a file and line. Fix every record with status
"fail". Keep the same single change: do not start a different idea and do not add unrelated edits. If a finding
says a line matches benchmark material, remove or reword that line; you will not be told more. If a finding is
about out/check_plan.json or out/proposal.md, correct that file; a finding with the detail expected_vs_parent
means the rule decision you expect already occurs (or, for a removal, does not always occur) in the parent's
traces, so choose a decision or tasks for which it holds. Run check.sh again as before, with --workspace. This
is your only repair turn and it ends in 15 minutes."""  # 04 section 12, verbatim
PROMPT_TEMPLATE = LOOP / "proposer_prompt.md"
PLACEHOLDERS = ("parent_id", "parent_version", "child_version", "n_treatment", "never_tasks", "recent_ids",
                "max_rule_files", "max_rulebook_keys", "max_lines", "timeout_min", "candidates_table",
                "failure_digest")

# Inside the container (EA-48).
WORK = "/work"
DEPS = "/deps/node_modules"
CONTAINER_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
CONTAINER_HARDENING = ("--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only")
# Resource limits of the session's container (decisions of E4; 02 section 5.1 has no keys for them). /tmp is an
# in-memory folder of the container, never the host's, for a tool that ignores TMPDIR.
SESSION_LIMITS = ("--pids-limit", "512", "--memory", "4g", "--memory-swap", "4g",
                  "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m")
CONTAINER_DIR = LOOP / "container"
PROBE_OTHER_HOSTS = ("1.1.1.1", "example.com")  # must be unreachable from the session's network (EA-32 c)
KILL_GRACE_SEC = 10

ACCEPTANCE_LINE = re.compile(r"^\s*isolation_level_accepted:\s*(\S+)\s*$", re.MULTILINE)
HOST_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")

Docker = Callable[[list[str], float], subprocess.CompletedProcess]


class EnvironmentRefused(Exception):
    """The session must not start: the loop exits 2 before it (EA-32 b; a missing key, EA-9)."""


class SessionRefused(Exception):
    """No proposer session once `state.phase` has left `rounds` (02 section 12)."""


@dataclass(frozen=True)
class Launch:
    """How one session is started, beside the workspace and the configuration."""

    level: str  # the isolation level `probe_isolation` measured for this session (EA-48)
    log: Path  # host/<cNNN>/proposer/session-N.jsonl
    phase: str  # state.phase
    node_modules: Path  # <main checkout>/decorum/kernel/node_modules
    trial_env_file: Path  # the trial environment file of the main checkout (base_forum/.env, or $ENV_FILE)


@dataclass(frozen=True)
class ProposerResult:
    session_id: str
    model: str
    started_at: str
    ended_at: str
    duration_sec: int
    exit_code: int | None  # None when the process group was killed
    timed_out: bool
    launch_failed: bool
    isolation_level: str
    cost_usd: float | None  # None only for a launch failure whose log holds no cost: no spend entry is written
    cost_source: str | None  # cli | tokens | estimate
    log: Path

    def record(self, run_dir: Path) -> dict:
        """The content of `result-N.json` (02 section 5.11)."""
        return {"schema_version": 1, "session_id": self.session_id, "model": self.model,
                "started_at": self.started_at, "ended_at": self.ended_at, "duration_sec": self.duration_sec,
                "exit_code": self.exit_code, "timed_out": self.timed_out, "launch_failed": self.launch_failed,
                "isolation_level": self.isolation_level,
                "cost_usd": None if self.cost_usd is None else math.ceil(self.cost_usd * 1e4) / 1e4,
                "cost_source": self.cost_source, "log": Path(self.log).relative_to(run_dir).as_posix()}


# ---------------------------------------------------------------------------------------------------------------
# Prompt (04 sections 11 and 12)


def render_task(cfg: dict, *, parent_id: str, parent_version: str, child_version: str, never_tasks: list[str],
                recent_ids: list[str], candidates_table: str, failure_digest: str) -> str:
    """`TASK.md`: `proposer_prompt.md` with each placeholder replaced in one pass (never `str.format`; inserted text
    is not scanned again, so braces in a table or digest stay as they are)."""
    values = {
        "parent_id": parent_id, "parent_version": parent_version, "child_version": child_version,
        "n_treatment": "1" if len(never_tasks) == 1 else "2", "never_tasks": ", ".join(never_tasks),
        "recent_ids": ", ".join(recent_ids) or "none", "max_rule_files": str(cfg["limits"]["rule_files"]),
        "max_rulebook_keys": str(cfg["limits"]["rulebook_keys"]), "max_lines": str(cfg["limits"]["changed_lines"]),
        "timeout_min": str(int(cfg["proposer"]["timeout_sec"]) // 60), "candidates_table": candidates_table,
        "failure_digest": failure_digest,
    }
    pattern = re.compile("{(" + "|".join(PLACEHOLDERS) + ")}")
    return pattern.sub(lambda m: values[m.group(1)], PROMPT_TEMPLATE.read_text(encoding="utf-8"))


def session_prompt(task_text: str) -> str:
    return f"{FIXED_SENTENCE}\n\n{task_text}"


# ---------------------------------------------------------------------------------------------------------------
# Environment and command (EA-32 a, b; 02 section 9.2)


def build_env(cfg: dict, ws: Workspace, launch: Launch, environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The session's environment, built from the allow-list only (EA-32 a). From the operator's environment only
    the proposer key and, on the host, `PATH` are read. Raises `EnvironmentRefused` on a missing key or a collision
    with the trial environment file (EA-32 b)."""
    p = cfg["proposer"]
    key = environ.get(p["key_env"], "")
    if not key:
        raise EnvironmentRefused(f"the proposer key {p['key_env']} is not set")
    if launch.level == "host_user":
        home, tmp, deps, path = str(ws.home), str(ws.tmp), str(launch.node_modules), environ.get("PATH", "")
    else:
        home, tmp, deps, path = f"{WORK}/home", f"{WORK}/tmp", DEPS, CONTAINER_PATH
    env = {"PATH": path, "HOME": home, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TERM": "dumb", "TMPDIR": tmp,
           "DECORUM_NODE_MODULES": deps, CLI_KEY: key, CLI_CONFIG_ENV: f"{home}/{CLI_CONFIG_DIR}"}
    trial = _read_env_file(launch.trial_env_file)
    clash = sorted(set(trial) & set(env))
    if clash:
        raise EnvironmentRefused(f"variables of the trial environment file are in the session's: {', '.join(clash)}")
    if key in {v for v in trial.values() if v}:
        raise EnvironmentRefused("the proposer key equals a value of the trial environment file")
    for name, value in env.items():
        if any(c in value for c in "\n\r\0"):
            raise EnvironmentRefused(f"{name} holds a line break or NUL")
    return env


def build_command(cfg: dict, prompt: str, session_id: str, *, resume: bool, sandbox: bool,
                  max_budget_usd: float | None = None) -> list[str]:
    """The CLI command (02 section 9.2). `--bare` makes the key in the environment the only credential (no keychain,
    no OAuth) and skips hooks and CLAUDE.md discovery; `--safe-mode`, `--setting-sources ""`, `--strict-mcp-config`
    and `--disable-slash-commands` ignore the operator's (and the session's own) settings, skills, plugins and MCP
    servers. `max_budget_usd` is used only by the paid integration test."""
    argv = [CLI, "-p", prompt, "--model", cfg["proposer"]["model"], "--output-format", "stream-json", "--verbose",
            "--permission-mode", "acceptEdits", "--permission-prompts", "none",
            "--allowedTools", ALLOWED_TOOLS, "--disallowedTools", DISALLOWED_TOOLS,
            "--resume" if resume else "--session-id", session_id,
            "--bare", "--safe-mode", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"]
    if sandbox:
        argv += ["--settings", json.dumps(SANDBOX_SETTINGS, separators=(",", ":"))]
    if max_budget_usd is not None:
        argv += ["--max-budget-usd", f"{max_budget_usd:.2f}"]
    return argv


def container_name(ws: Workspace) -> str:
    return f"decorum-proposer-{ws.run_id}-{ws.cid}"


def container_command(cfg: dict, ws: Workspace, inner: list[str], *, env_file: Path, node_modules: Path,
                      network: str, egress_ip: str | None) -> list[str]:
    """`docker run` of the session (EA-48): the workspace read-only at /work, read-write over it only the child
    folder, out/, tmp/ and home/; the kernel's node_modules read-only at /deps/node_modules; nothing else of the host.
    With `egress_ip` the model API host name resolves to the egress forwarder on an internal network. The CLI is
    started through `env -i` with the allow-listed names only, so neither the image's own `ENV` nor Docker's
    `HOSTNAME` reaches the session."""
    child = f"{WORK}/repo/decorum/versions/{ws.child}"
    argv = ["docker", "run", "--rm", "--name", container_name(ws), "--network", network,
            "--user", f"{os.getuid()}:{os.getgid()}", *CONTAINER_HARDENING, *SESSION_LIMITS,
            "--env-file", str(env_file), "-w", WORK,
            "-v", f"{ws.path}:{WORK}:ro",
            "-v", f"{ws.child_dir}:{child}:rw",
            "-v", f"{ws.out}:{WORK}/out:rw", "-v", f"{ws.tmp}:{WORK}/tmp:rw", "-v", f"{ws.home}:{WORK}/home:rw",
            "-v", f"{node_modules}:{DEPS}:ro"]
    if egress_ip is not None:
        argv += ["--add-host", f"{_api_host(cfg)}:{egress_ip}"]
    keep = " ".join(f'{name}="${name}"' for name in ALLOW_LIST)
    return [*argv, cfg["proposer"]["container_image"], "/bin/sh", "-c", f'exec env -i {keep} "$@"', "sh", *inner]


# ---------------------------------------------------------------------------------------------------------------
# Isolation level (EA-48)


def probe_isolation(cfg: dict, run_id: str, docker: Docker | None = None) -> str:
    """Measure the level a session can run at now: `container` when Docker runs the image and, from the session's
    network, the model API host is reachable while other hosts are not; `container_open_net` when Docker runs the
    image but that egress allow-list cannot be shown to hold; `host_user` without a usable Docker."""
    docker = docker or run_docker
    image = cfg["proposer"]["container_image"]
    if docker(["version"], 30).returncode != 0 or docker(["image", "inspect", image], 30).returncode != 0:
        return "host_user"
    api = _api_host(cfg)
    probe_name = f"decorum-probe-{run_id}"
    docker(["rm", "-f", probe_name], 30)
    try:
        with _egress(cfg, f"{run_id}-probe", docker) as (network, ip):
            probe = (CONTAINER_DIR / "egress_probe.js").read_text(encoding="utf-8")
            out = docker(["run", "--rm", "--name", probe_name, "--network", network,
                          "--add-host", f"{api}:{ip}", "--user", f"{os.getuid()}:{os.getgid()}",
                          *CONTAINER_HARDENING, image, "node", "-e", probe, api, *PROBE_OTHER_HOSTS], 60)
            seen = json.loads(out.stdout)
            if out.returncode == 0 and seen["api"] is True and not any(seen["others"].values()):
                return "container"
    except (EgressError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass
    finally:
        docker(["rm", "-f", probe_name], 30)
    return "container_open_net"


def isolation_refusal(measured: str, cfg: dict, backend: str, preregistration_text: str) -> str | None:
    """Why a round may not start at the measured level, or None (EA-48; 06 WE4.7; 07 Q-E4-9). The loop exits 2 on a
    reason, before the session. Rounds on `fake` and `faux` are never refused. A paid round needs `container`, or
    the owner's written acceptance of the level in use: `proposer.isolation_accepted: true` and, in
    `preregistration.md`, a line `isolation_level_accepted: <level>`. `container_open_net` is refused until its
    sandbox is shown to start in the container."""
    if backend in FREE_BACKENDS:
        return None
    required = cfg["proposer"]["isolation_level"]
    if LEVELS.index(measured) < LEVELS.index(required):
        return f"isolation level {measured} is weaker than the required {required}"
    if measured == "container":
        return None
    if measured == "container_open_net":
        return ("isolation level container_open_net is refused for paid rounds, even with the owner's acceptance: "
                "its fallback, the CLI's shell sandbox, has not been shown to start inside the hardened container "
                "(it needs namespaces Docker's defaults deny; unverifiable without the real CLI, EA-48)")
    if cfg["proposer"].get("isolation_accepted") is not True:
        return f"isolation level {measured} needs proposer.isolation_accepted: true"
    if measured not in ACCEPTANCE_LINE.findall(preregistration_text):
        return f"preregistration.md holds no line 'isolation_level_accepted: {measured}'"
    return None


def proposer_unavailable(previous_outcome: str | None, result: ProposerResult) -> bool:
    """EA-32 h: a launch failure right after another stops the run with `proposer_unavailable`."""
    return result.launch_failed and previous_outcome == PROPOSER_FAILED


# ---------------------------------------------------------------------------------------------------------------
# Sessions (EA-32 g, h; 02 section 9.2)


def run(ws: Workspace, cfg: dict, launch: Launch, docker: Docker | None = None,
        max_budget_usd: float | None = None) -> ProposerResult:
    """The first session: a new session id chosen here (EP-39), the prompt of `TASK.md`, `proposer.timeout_sec`.
    `max_budget_usd` is passed to the CLI by the paid integration test only."""
    task = (ws.path / "TASK.md").read_text(encoding="utf-8")
    return _session(ws, cfg, launch, session_prompt(task), str(uuid.uuid4()), resume=False,
                    timeout=float(cfg["proposer"]["timeout_sec"]), docker=docker or run_docker,
                    max_budget_usd=max_budget_usd)


def repair(ws: Workspace, cfg: dict, launch: Launch, session_id: str, check_result: Path,
           docker: Docker | None = None) -> ProposerResult:
    """The one repair turn: `check_result` (`stage0/check-result.json`) copied byte for byte to
    `out/check-result.json`, then the same session resumed with the repair prompt (04 section 12). Refused when
    this candidate already has a repair log: there is never a third session (EP-35)."""
    if Path(launch.log).exists():
        raise SessionRefused(f"a repair turn was already started: {launch.log}")
    if os.path.islink(ws.out) or not os.path.isdir(ws.out):
        raise SessionRefused(f"out/ is not a folder: {ws.out}")
    target = ws.out / "check-result.json"
    if os.path.isdir(target) and not os.path.islink(target):  # whatever the first session left under that name
        shutil.rmtree(target)
    elif os.path.lexists(target):
        target.unlink()
    shutil.copyfile(check_result, target)
    return _session(ws, cfg, launch, REPAIR_PROMPT, session_id, resume=True,
                    timeout=float(cfg["proposer"]["repair_timeout_sec"]), docker=docker or run_docker)


def _session(ws: Workspace, cfg: dict, launch: Launch, prompt: str, session_id: str, *, resume: bool,
             timeout: float, docker: Docker, max_budget_usd: float | None = None) -> ProposerResult:
    if launch.phase != "rounds":
        raise SessionRefused(f"no proposer session in phase {launch.phase}")
    if launch.level not in LEVELS:
        raise ValueError(f"unknown isolation level {launch.level!r}")
    env = build_env(cfg, ws, launch)
    inner = build_command(cfg, prompt, session_id, resume=resume, sandbox=launch.level != "container",
                          max_budget_usd=max_budget_usd)
    Path(launch.log).parent.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    exit_code: int | None = None
    timed_out = launched = lingered = False
    with open(launch.log, "wb") as out, _private_dir() as private:
        try:
            if launch.level == "host_user":
                launched, timed_out, exit_code = _supervise(inner, env, ws.path, out, timeout, kill=None)
                survivors = _end_lingering(ws)
                if survivors:
                    out.write(f"processes of the session outlived it and could not be killed: {survivors}\n".encode())
                    lingered = True
            else:
                env_file = private / "session.env"
                fd = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.writelines(f"{k}={v}\n" for k, v in env.items())
                with _session_network(cfg, ws, launch.level, docker) as (network, ip):
                    argv = container_command(cfg, ws, inner, env_file=env_file, node_modules=launch.node_modules,
                                             network=network, egress_ip=ip)
                    launched, timed_out, exit_code = _supervise(
                        argv, _docker_env(), None, out, timeout,
                        kill=lambda: docker(["kill", container_name(ws)], 30))
        except EgressError as e:
            out.write(f"egress allow-list could not be built: {e}\n".encode())
        finally:
            if launch.level != "host_user":
                cleanup(ws, docker)
    ended = datetime.now(timezone.utc)
    events = read_events(launch.log)
    # A process that outlived the session voids the round like a failed launch (the closest code, 03 section 7).
    launch_failed = not launched or (not timed_out and not events) or lingered
    cost, source = _cost(events, cfg, launch.log, launch_failed and not lingered) or (None, None)
    return ProposerResult(
        session_id=session_id, model=cfg["proposer"]["model"], started_at=_iso(started), ended_at=_iso(ended),
        duration_sec=int(round(time.monotonic() - t0)), exit_code=None if timed_out else exit_code,
        timed_out=timed_out, launch_failed=launch_failed, isolation_level=launch.level, cost_usd=cost,
        cost_source=source, log=Path(launch.log))


def _supervise(argv: list[str], env: dict, cwd: Path | None, out, timeout: float,
               kill: Callable[[], object] | None) -> tuple[bool, bool, int | None]:
    """Start `argv` in its own process group and wait. On timeout run `kill` (the container) and kill the whole
    group. Returns (launched, timed_out, exit code)."""
    try:
        proc = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        out.write(f"launch failed: {e}\n".encode())
        return False, False, None
    try:
        return True, False, proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return True, True, None
    finally:  # also after a normal exit: nothing the command started may outlive it
        if proc.poll() is None and kill is not None:
            kill()
        _kill_group(proc)


def _end_lingering(ws: Workspace) -> list[int]:
    """At `host_user`, kill what the session left running outside its process group (a `setsid` child): every
    process found by `_session_processes`. Returns those still alive afterwards. Best effort: `host_user` cannot
    guarantee this (it already needs the owner's written acceptance, EA-48)."""
    for _ in range(3):
        pids = _session_processes(ws)
        if not pids:
            return []
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        time.sleep(0.2)
    return sorted(_session_processes(ws))


def _session_processes(ws: Workspace) -> set[int]:
    """Processes that still carry the workspace: its path in their environment (the session's HOME and TMPDIR
    point into it) or as their working folder. A process that left both behind is not found."""
    inside = str(ws.path) + os.sep
    found: set[int] = set()
    if os.path.isdir("/proc/self"):  # Linux
        for d in Path("/proc").iterdir():
            try:
                if d.name.isdigit() and ((os.readlink(d / "cwd") + os.sep).startswith(inside)
                                         or inside.encode() in (d / "environ").read_bytes()):
                    found.add(int(d.name))
            except OSError:
                continue
    else:  # macOS: environments through `ps -E`, working folders through `lsof`
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}
        for argv in (["ps", "-E", "-ww", "-axo", "pid=,command="], ["lsof", "-a", "-d", "cwd", "-Fpn",
                                                                     "-u", str(os.getuid())]):
            try:
                text = subprocess.run(argv, capture_output=True, text=True, errors="replace", env=env,
                                      timeout=60, stdin=subprocess.DEVNULL).stdout
            except (OSError, subprocess.TimeoutExpired):
                continue
            pid = None
            for line in text.splitlines():
                if argv[0] == "ps":
                    head, _, rest = line.strip().partition(" ")
                    if head.isdigit() and inside in rest:
                        found.add(int(head))
                elif line.startswith("p") and line[1:].isdigit():
                    pid = int(line[1:])
                elif line.startswith("n") and pid is not None and (line[1:] + os.sep).startswith(inside):
                    found.add(pid)
    found.discard(os.getpid())
    return found


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=KILL_GRACE_SEC)
    except subprocess.TimeoutExpired:
        log.error("process %s did not exit after SIGKILL", proc.pid)


# ---------------------------------------------------------------------------------------------------------------
# Cost (EA-23)


def parse_cost(log_path: Path, cfg: dict, *, launch_failed: bool = False) -> tuple[float, str] | None:
    """(usd, source), never 0: the CLI's `total_cost_usd` of the last `result` event when above 0 (`cli`); else
    the token usage of the assistant messages priced with `proposer.prices` (`tokens`; a model missing from the
    table makes this step fail); else `proposer.fallback_cost_usd` (`estimate`, logged as a warning). For a launch
    failure (EA-32 h) with no cost in its log: None, and the loop writes no spend entry (orchestrator decision; EA-25
    forbids recording 0, not recording nothing)."""
    return _cost(read_events(log_path), cfg, log_path, launch_failed)


def _cost(events: list[dict], cfg: dict, log_path: Path, launch_failed: bool) -> tuple[float, str] | None:
    results = [e for e in events if e.get("type") == "result"]
    if results:
        c = results[-1].get("total_cost_usd")
        if _positive(c):
            return float(c), "cli"
    priced = _token_cost(events, cfg["proposer"].get("prices") or {})
    if priced is not None and priced > 0:
        return priced, "tokens"
    if launch_failed:
        return None
    fallback = cfg["proposer"]["fallback_cost_usd"]
    if not _positive(fallback):
        raise ValueError("proposer.fallback_cost_usd must be above 0 (EA-25)")
    log.warning("proposer cost of %s is the estimate %.2f USD", log_path, fallback)
    return float(fallback), "estimate"


def _token_cost(events: list[dict], prices: dict) -> float | None:
    """Sum over assistant messages, each counted once (the stream repeats a message's usage on every content
    block, so the last usage seen per message id counts). None when there is no usage or a model has no price."""
    usage_by_message: dict[str, tuple[str, dict]] = {}
    for i, e in enumerate(events):
        msg = e.get("message") if e.get("type") == "assistant" else None
        if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
            usage_by_message[str(msg.get("id") or f"#{i}")] = (msg.get("model"), msg["usage"])
    if not usage_by_message:
        return None
    total = 0.0
    for model, usage in usage_by_message.values():
        price = prices.get(model)
        if not isinstance(price, dict):
            return None
        try:
            total += (usage.get("input_tokens", 0) * price["input"]
                      + usage.get("output_tokens", 0) * price["output"]
                      + usage.get("cache_read_input_tokens", 0) * price["cache_read"]
                      + usage.get("cache_creation_input_tokens", 0) * price["cache_write"]) / 1e6
        except (KeyError, TypeError):
            return None
    return total


def read_events(log_path: Path) -> list[dict]:
    """The JSON objects with a `type` in a stream log; other lines (stderr, a line cut by a kill) are skipped."""
    try:
        lines = Path(log_path).read_bytes().splitlines()
    except FileNotFoundError:
        return []
    events = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and "type" in e:
            events.append(e)
    return events


def _positive(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


# ---------------------------------------------------------------------------------------------------------------
# Docker and the egress allow-list (EA-48; loop/container/)


class EgressError(Exception):
    """The internal network or the egress forwarder could not be set up."""


def _docker_env() -> dict[str, str]:
    """The docker client's own environment: what it needs to find the daemon, nothing else of the operator's."""
    names = ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY")
    return {k: os.environ[k] for k in names if k in os.environ}


def run_docker(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], env=_docker_env(), capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except FileNotFoundError as e:
        return subprocess.CompletedProcess(["docker", *args], 127, "", str(e))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["docker", *args], 124, "", f"no answer in {timeout} s")


@contextmanager
def _egress(cfg: dict, tag: str, docker: Docker) -> Iterator[tuple[str, str]]:
    """An internal network with no route out, and on it the egress forwarder: the one container that also sits on
    the default bridge and relays TCP port 443 to `proposer.api_host` only. Yields (network, forwarder address)."""
    network, forwarder = _egress_names(tag)
    image, api = cfg["proposer"]["container_image"], _api_host(cfg)
    code = (CONTAINER_DIR / "egress_forwarder.js").read_text(encoding="utf-8")

    def ok(args: list[str]) -> str:
        res = docker(args, 60)
        if res.returncode != 0:
            raise EgressError(f"docker {args[0]} {args[1]} failed: {res.stderr.strip()}")
        return res.stdout.strip()

    _remove(docker, [forwarder], network)  # what a crashed host may have left under these names
    try:
        ok(["network", "create", "--internal", network])
        ok(["run", "-d", "--rm", "--name", forwarder, "--network", "bridge", "--user", f"{os.getuid()}:{os.getgid()}",
            *CONTAINER_HARDENING, image, "node", "-e", code, api])
        ok(["network", "connect", network, forwarder])
        ip = ok(["inspect", "-f", '{{(index .NetworkSettings.Networks "%s").IPAddress}}' % network, forwarder])
        if not ip:
            raise EgressError("the forwarder has no address on the internal network")
        yield network, ip
    finally:
        _remove(docker, [forwarder], network)


def cleanup(ws: Workspace, docker: Docker | None = None) -> None:
    """Remove the session's container, its egress forwarder and its network by name. Run after every container
    session, and by the loop when it resumes `propose` or `repair` after a crash (02 EA-14: killed by name)."""
    network, forwarder = _egress_names(f"{ws.run_id}-{ws.cid}")
    _remove(docker or run_docker, [container_name(ws), forwarder], network)


def _egress_names(tag: str) -> tuple[str, str]:
    return f"decorum-net-{tag}", f"decorum-egress-{tag}"


def _remove(docker: Docker, containers: list[str], network: str) -> None:
    for name in containers:
        docker(["rm", "-f", name], 30)
    docker(["network", "rm", network], 30)


def _api_host(cfg: dict) -> str:
    host = cfg["proposer"]["api_host"]
    if not isinstance(host, str) or not HOST_NAME.fullmatch(host):
        raise ValueError(f"proposer.api_host is not a host name: {host!r}")
    return host


@contextmanager
def _session_network(cfg: dict, ws: Workspace, level: str, docker: Docker) -> Iterator[tuple[str, str | None]]:
    if level == "container":
        with _egress(cfg, f"{ws.run_id}-{ws.cid}", docker) as (network, ip):
            yield network, ip
    else:
        yield "bridge", None


@contextmanager
def _private_dir() -> Iterator[Path]:
    """A 0700 folder outside the workspace for the session's env file (it holds the key); removed afterwards."""
    d = Path(tempfile.mkdtemp(prefix="decorum-session-"))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines (an optional `export `, quotes, # comments), as the launcher reads the trial environment
    file. A missing file is refused: the collision check of EA-32 b cannot be made without it."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise EnvironmentRefused(f"cannot read the trial environment file {path}: {e.strerror}") from None
    env: dict[str, str] = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        if s.startswith("export "):
            s = s[7:].lstrip()
        k, v = (part.strip() for part in s.split("=", 1))
        if v[:1] in ("'", '"') and v[0] in v[1:]:
            v = v[1:v.index(v[0], 1)]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        if k:
            env[k] = v
    return env


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")
