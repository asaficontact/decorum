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

Two coding-agent CLIs, chosen by `proposer.cli` (02 section 5.1): `claude` (Claude Code; flags confirmed against
2.1.333, `claude --help`, in E4 WE4.6) and `codex` (Codex CLI `codex exec`; flags confirmed against 0.170.0,
`codex exec --help` and `codex exec resume --help`, owner decision O-6). Each is a `CliProfile`: its binary, the
names of its key and configuration-folder variables, its final event and how a session is resumed.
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
import stat
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Mapping, Sequence

from loop import workspace
from loop.workspace import LOOP, Workspace

log = logging.getLogger(__name__)

LEVELS = ("host_user", "container_open_net", "container")  # weakest first (EA-48)
FREE_BACKENDS = ("fake", "faux")
PROPOSER_FAILED = "void:proposer_failed"

BASE_ALLOW_LIST = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR")  # EA-32 a (no kernel packages here)


@dataclass(frozen=True)
class CliProfile:
    """What differs between the two CLIs (02 section 9.2)."""

    binary: str
    key: str  # the variable the CLI reads its key from (EA-32 a)
    config_env: str  # the variable naming its configuration folder, an empty folder under the synthetic HOME
    config_dir: str  # that folder's name under HOME (workspace.CLI_CONFIG_DIRS)
    final_event: str  # the `type` of the event a finished session ends with


CLIS = {"claude": CliProfile("claude", "ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR", ".claude", "result"),
        "codex": CliProfile("codex", "CODEX_API_KEY", "CODEX_HOME", ".codex", "turn.completed")}
# `codex exec` 0.170.0 with an empty CODEX_HOME (no auth.json) authenticates from CODEX_API_KEY only; it sends no
# key at all when given OPENAI_API_KEY (401 "Missing bearer or basic authentication in header", seen 1 December
# 2026). The host still reads the key from `proposer.key_env` (OPENAI_API_KEY); only the session's name differs.
# Codex flags (0.170.0): one machine-readable event per line; no user configuration, no execpolicy rules; no web
# search, no MCP server, no approval prompt (`-c` overrides, the same on the first session and on the repair turn).
CODEX_COMMON = ("--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
                "-c", 'approval_policy="never"', "-c", 'web_search="disabled"', "-c", "mcp_servers={}")
# Features of codex-cli 0.170.0 (`codex features list`) a proposer session never needs: sub-agents, hooks and memories
# (state a first session could leave for the repair turn), the Fast and Ultrafast service tiers (their prices are
# above the configured ones; the model catalog's default tier is the standard one), and the app, plugin, browser,
# computer-use and image tools.
CODEX_DISABLED = ("multi_agent", "multi_agent_v2", "hooks", "memories", "fast_mode", "ultrafast_mode",
                  "image_generation", "apps", "plugins", "remote_plugin", "plugin_sharing", "recommended_plugins",
                  "browser_use", "computer_use", "in_app_browser")
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def cli_profile(cfg: dict) -> CliProfile:
    name = cfg["proposer"].get("cli", "claude")
    if name not in CLIS:
        raise ValueError(f"proposer.cli must be one of {sorted(CLIS)}, not {name!r}")
    return CLIS[name]


def allow_list(cfg: dict) -> tuple[str, ...]:
    """The names of the session's environment: the base list, the CLI's key and its configuration folder."""
    cli = cli_profile(cfg)
    return (*BASE_ALLOW_LIST, cli.key, cli.config_env)


ALLOWED_TOOLS = "Read,Glob,Grep,Write,Edit,Bash"
DISALLOWED_TOOLS = "WebFetch,WebSearch,Agent"
# Shell network denied by the CLI's sandbox: the fallback below level `container` (EA-48). failIfUnavailable makes a
# sandbox that cannot start end the session instead of running it unsandboxed.
SANDBOX_SETTINGS = {"sandbox": {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
                                "network": {"allowedDomains": []}}}

FIXED_SENTENCE = "Your task is below; the same text is in TASK.md in your working directory."  # 04 section 11
REPAIR_PROMPT = """Stage 0 failed. Read out/check-result.json, fix, finish.

Each record has a step, a code, a message and, where known, a file and line: the findings of the loop's free
checks on your child version and your two output files. Fix every record with status "fail". Keep the same single
change: do not start a different idea and do not add unrelated edits. If a finding names a file you may not change
in this run, restore that file to the parent's content. If a finding has the code rulebook_invalid or
wiring_invalid, its message is the validator's own reason: fix the file and run
python3 repo/decorum/evolver_silo/silo/check_version.py on your child until it accepts both files. If the scripted
team run failed (smoke_failed), a check of yours raised an error or returned something other than True or False. If
a finding is about the size of the files or the changed lines, shorten your change. If a finding says a line matches
benchmark material, remove or reword that line; you will not be told more. If manifest.json is named, make it valid
JSON whose changes list names every file you changed, each entry with a what and a why. If a finding is about
out/check_plan.json or out/proposal.md, correct that file; a finding with the detail expected_vs_parent means the
behaviour you expect already shows (or, for a removal, does not always show) in the parent's traces, so choose a
signature or tasks for which it holds, and count it with behaviour.py as before. This is your only repair turn and
it ends in 15 minutes."""  # 04 section 12, for the Silo-Bench surface
PROMPT_TEMPLATE = LOOP / "proposer_prompt.md"
PLACEHOLDERS = ("parent_id", "parent_version", "child_version", "n_treatment", "never_tasks", "recent_ids",
                "version_bytes", "changed_lines", "timeout_min", "candidates_table", "failure_digest", "arm_files",
                "arm_note", "flaky_note", "flaky_choice", "flaky_accept")
# `surface.arm` -> how the prompt names the files a candidate may change, and what the arm holds fixed.
ARM_FILES = {"rules": "`rulebook.py`", "topology": "`wiring.json`", "both": "`rulebook.py` and `wiring.json`"}
ARM_NOTES = {
    "rules": "This run evolves the rules only: `wiring.json` stays as it is (every pair of agents connected, no "
             "prompt changes), so that what is learned is about rules that hold for every agent alike.",
    "topology": "This run evolves the wiring only: `rulebook.py` stays as it is (no rules), so that what is learned "
                "is about who talks to whom and what each agent is told.",
    "both": "Change one of them per candidate unless one idea truly needs both.",
}

# Inside the container (EA-48).
WORK = "/work"
CONTAINER_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
CONTAINER_HARDENING = ("--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only")
# Resource limits of the session's container (decisions of E4; 02 section 5.1 has no keys for them). /tmp is an
# in-memory folder of the container, never the host's, for a tool that ignores TMPDIR.
SESSION_LIMITS = ("--pids-limit", "512", "--memory", "4g", "--memory-swap", "4g",
                  "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m")
CONTAINER_DIR = LOOP / "container"
PROBE_OTHER_HOSTS = ("1.1.1.1", "example.com")  # must be unreachable from the session's network (EA-32 c)
KILL_GRACE_SEC = 10
MAX_LINE_BYTES = 1_000_000  # the cost guard meters lines up to this length
UNREAD_GRACE_SEC = 120  # a Codex session whose rollout shows no usage after this long has unreadable usage
IN_FLIGHT_SEC = 10  # what a request in flight at the end may add: this many seconds of `proposer.max_usd_per_min`
EVENT_MARK = re.compile(r'\{\s*"type"\s*:')  # where an event can start inside a garbled line
POLL_SEC = 0.5  # the supervisor's step: descendants noted, log size checked
WATCH_SEC = 10  # the workspace watchdog's step
MAX_LOG_BYTES = 50_000_000  # the session log; past it the session is stopped and the round voids
MAX_WRITABLE_BYTES = 2_000_000_000  # allocated bytes under the four writable folders (workspace.writable_usage)
REAPED = -1000  # `_exited`: the leader was reaped before the host looked; its exit is unknown
COST_CEILING_FACTOR = 100  # no figure of a session log is charged above 100 times proposer.fallback_cost_usd
FORWARDER_LIMITS = ("--pids-limit", "64", "--memory", "128m", "--memory-swap", "128m")
DOCKER_WAKE_SEC = 120.0  # how long `probe_isolation` waits for a Docker Desktop that is asleep (Resource Saver)
DOCKER_WAKE_POLL_SEC = 5.0
DOCKER_ERROR_CHARS = 300  # Docker's error text in a refusal is cut to this length
_sleep = time.sleep  # the wait between those polls; tests replace it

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
    trial_env_file: Path  # the trial environment file of the main checkout (base_forum/.env, or $ENV_FILE)
    service_tier: str | None = None  # the round's explore setting `proposer_service_tier`; None: the config's tier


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
                recent_ids: list[str], candidates_table: str, failure_digest: str,
                flaky_tasks: Sequence[tuple[str, int, int]] = ()) -> str:
    """`TASK.md`: `proposer_prompt.md` with each placeholder replaced in one pass (never `str.format`; inserted text
    is not scanned again, so braces in a table or digest stay as they are). The size limits of the Silo-Bench surface
    are `limits.version_bytes` (`rulebook.py` and `wiring.json` together) and `limits.changed_lines` (added plus
    deleted); `surface.arm` says which of the two files the session may change. `flaky_tasks` (task, passes, scored
    attempts) are the parent's flaky tasks when the run has `gates.flaky_targets`; then they are targets too and the
    three `flaky_*` placeholders say so (empty otherwise, so the text is the same as without them)."""
    arm = (cfg.get("surface") or {}).get("arm") or "both"
    flaky = [t for t, _, _ in flaky_tasks]
    counted = ", ".join(f"{t} (passed {s} of {k})" for t, s, k in flaky_tasks)
    values = {
        "parent_id": parent_id, "parent_version": parent_version, "child_version": child_version,
        "n_treatment": "1" if len(never_tasks) + len(flaky) == 1 else "2",
        "never_tasks": ", ".join(never_tasks) or ("none" if flaky else ""),
        "flaky_note": (f" This run also targets the tasks this parent passed only sometimes: {counted}. Such a "
                       "treatment task counts as fixed only when your version passes it in every attempt of the "
                       "full pass, so choose one only where the traces show the same habit failing it every time it "
                       "fails.") if flaky else "",
        "flaky_choice": f" or of the tasks it passed only sometimes ({', '.join(flaky)})" if flaky else "",
        "flaky_accept": (" (or, for a treatment task it passed only sometimes, passes in every attempt)"
                         if flaky else ""),
        "recent_ids": ", ".join(recent_ids) or "none", "version_bytes": f"{int(cfg['limits']['version_bytes']):,}",
        "arm_files": ARM_FILES[arm], "arm_note": ARM_NOTES[arm],
        "changed_lines": str(cfg["limits"]["changed_lines"]),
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
    the proposer key (`proposer.key_env`, else that one name from the trial environment file) and, on the host,
    `PATH` are read. Raises `EnvironmentRefused` on a missing key, or when the session would hold a key the trials
    use (EA-32 b): a trial-model key variable (`trial_key_names`) in the session's environment, or a proposer key
    equal to the value of one (in the trial environment file or the host's environment; `env:NAME` is followed to
    the key it names, `resolve_key`). With
    `proposer.allow_shared_trial_key: true` (default false; the owner's one OpenAI key serves both the proposer and
    gpt trials) the second is a logged warning instead; the first is always refused."""
    p = cfg["proposer"]
    trial = _read_env_file(launch.trial_env_file)
    key = environ.get(p["key_env"]) or trial.get(p["key_env"], "")  # read by name; the file is never passed on
    if not key:
        raise EnvironmentRefused(f"the proposer key {p['key_env']} is set neither in the environment nor in the "
                                 "trial environment file")
    if launch.level == "host_user":
        home, tmp, path = str(ws.home), str(ws.tmp), environ.get("PATH", "")
    else:
        home, tmp, path = f"{WORK}/home", f"{WORK}/tmp", CONTAINER_PATH
    cli = cli_profile(cfg)
    env = {"PATH": path, "HOME": home, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TERM": "dumb", "TMPDIR": tmp,
           cli.key: key, cli.config_env: f"{home}/{cli.config_dir}"}
    trial_keys = trial_key_names(environ, cfg.get("trials"))
    clash = sorted(trial_keys & set(env))
    if clash:
        raise EnvironmentRefused(f"the session would hold a trial-model key variable: {', '.join(clash)}")
    known = {**trial, **environ}
    trial_values = {resolve_key(v, known) for name, v in known.items() if name in trial_keys and v} - {""}
    if key in trial_values:
        if p.get("allow_shared_trial_key") is not True:
            raise EnvironmentRefused("the proposer key is a key the trials use")
        log.warning("the proposer key %s is also a key the trials use (proposer.allow_shared_trial_key: true); the "
                    "session gets it as %s only", p["key_env"], cli.key)
    for name, value in env.items():
        if any(c in value for c in "\n\r\0"):
            raise EnvironmentRefused(f"{name} holds a line break or NUL")
    return env


def build_command(cfg: dict, prompt: str, session_id: str | None, *, resume: bool, sandbox: bool,
                  max_budget_usd: float | None = None) -> list[str]:
    """The CLI command (02 section 9.2) of `proposer.cli`. `sandbox` is true below level `container`: the CLI's
    own sandbox then confines the shell (at `container` the container is the sandbox)."""
    if cli_profile(cfg).binary == "codex":
        return _codex_command(cfg, prompt, session_id, resume=resume, sandbox=sandbox)
    return _claude_command(cfg, prompt, session_id, resume=resume, sandbox=sandbox, max_budget_usd=max_budget_usd)


def _claude_command(cfg: dict, prompt: str, session_id: str | None, *, resume: bool, sandbox: bool,
                    max_budget_usd: float | None) -> list[str]:
    """`--bare` makes the key in the environment the only credential (no keychain, no OAuth) and skips hooks and
    CLAUDE.md discovery; `--safe-mode`, `--setting-sources ""`, `--strict-mcp-config` and `--disable-slash-commands`
    ignore the operator's (and the session's own) settings, skills, plugins and MCP servers. The session id is the
    host's (EP-39); `--max-budget-usd` caps the session's spend."""
    argv = ["claude", "-p", prompt, "--model", cfg["proposer"]["model"], "--output-format", "stream-json",
            "--verbose", "--permission-mode", "acceptEdits", "--permission-prompts", "none",
            "--allowedTools", ALLOWED_TOOLS, "--disallowedTools", DISALLOWED_TOOLS,
            "--resume" if resume else "--session-id", str(session_id),
            "--bare", "--safe-mode", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"]
    if sandbox:
        argv += ["--settings", json.dumps(SANDBOX_SETTINGS, separators=(",", ":"))]
    if max_budget_usd is not None:
        argv += ["--max-budget-usd", f"{max(0.01, math.ceil(max_budget_usd * 100) / 100):.2f}"]  # never 0.00
    return argv


def _codex_command(cfg: dict, prompt: str, session_id: str | None, *, resume: bool, sandbox: bool) -> list[str]:
    """`codex exec` (first session) or `codex exec resume <id>` (the repair turn). Codex chooses the session id
    itself and reports it in its first event (`thread.started`), so the host reads it from the log (02 EP-39 as
    amended). `--ignore-user-config` keeps `$CODEX_HOME/config.toml` out (a file the first session could write would
    otherwise steer the repair turn); auth comes from the key variable. At `container` the container is the sandbox
    (`--dangerously-bypass-approvals-and-sandbox`, which Codex names for externally sandboxed environments); below
    it, Codex's own `workspace-write` sandbox with no network. Codex has no spending cap: the timeout bounds a
    session, and a per-run key with a provider-side limit is the owner's cap (contract notes)."""
    model = ["-m", cfg["proposer"]["model"], *(x for name in CODEX_DISABLED for x in ("--disable", name))]
    tier = cfg["proposer"].get("service_tier")
    if tier:  # e.g. flex: OpenAI's half-price tier, slower and sometimes busy (Silo-Bench run, 2026-12-07)
        if tier not in SERVICE_TIERS:
            raise SessionRefused(f"proposer.service_tier {tier!r} is not one of {', '.join(SERVICE_TIERS)}")
        model += ["-c", f'service_tier="{tier}"']
    if sandbox:
        mode = ["-c", 'sandbox_mode="workspace-write"', "-c", "sandbox_workspace_write.network_access=false",
                "-c", "sandbox_workspace_write.exclude_slash_tmp=true"]
    else:
        mode = ["--dangerously-bypass-approvals-and-sandbox"]
    if not resume:
        return ["codex", "exec", *CODEX_COMMON, *model, *mode, "--", prompt]
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        raise SessionRefused(f"no session to resume: {session_id!r}")
    return ["codex", "exec", "resume", *CODEX_COMMON, *model, *mode, "--", session_id, prompt]


# Service tiers a run may ask the Codex proposer for (`proposer.service_tier`, optional; none: the account default).
SERVICE_TIERS = ("flex",)
# OpenAI's price of a tier as a fraction of the standard tier's (flex: half; the account default is standard).
TIER_PRICE = {"flex": 0.5, "standard": 1.0}


def with_service_tier(cfg: dict, tier: str | None) -> dict:
    """The configuration of a session whose explore round asked for `tier` (the round setting
    `proposer_service_tier`, `explore_settings`): `cfg` itself for None; otherwise a copy whose
    `proposer.service_tier` is `tier` (standard: none, so no service tier reaches the request) and whose price
    table is rescaled from the configured tier's prices to `tier`'s, so the ledger charges what the session costs.
    The run's `config.yaml` is frozen at init; this is how a running explore run leaves flex (2026-12-07: Codex
    0.170 ends a turn at once on "Flex capacity unavailable")."""
    if tier is None:
        return cfg
    if tier not in TIER_PRICE:
        raise SessionRefused(f"proposer service tier {tier!r} is not one of {', '.join(TIER_PRICE)}")
    p = cfg["proposer"]
    configured = p.get("service_tier") or "standard"
    if configured not in TIER_PRICE:
        raise SessionRefused(f"proposer.service_tier {configured!r} has no known price")
    factor = TIER_PRICE[tier] / TIER_PRICE[configured]

    def scaled(price: object) -> object:
        if not isinstance(price, dict):
            return price
        return {k: v * factor if isinstance(v, (int, float)) and not isinstance(v, bool) else v
                for k, v in price.items()}

    new = {k: v for k, v in p.items() if k != "service_tier"}
    new["prices"] = {m: scaled(price) for m, price in (p.get("prices") or {}).items()}
    if tier != "standard":
        new["service_tier"] = tier
    return {**cfg, "proposer": new}


# Docker names of this clone (docs/PRDs/evolver-prompt/PLAN.md 4.1): never the rules Evolver's `decorum-proposer-*`,
# so a run of each with the same run id and candidate cannot remove the other's container or network.
CONTAINER_PREFIX = "decorum-proposer-silo"


def container_name(ws: Workspace) -> str:
    return f"{CONTAINER_PREFIX}-{_tag(ws)}"


def _tag(ws: Workspace) -> str:
    """The run id, the owner key of its run folder (two checkouts may run runs of one name) and the candidate."""
    return f"{ws.run_id}-{ws.owner}-{ws.cid}" if ws.owner else f"{ws.run_id}-{ws.cid}"


def container_command(cfg: dict, ws: Workspace, inner: list[str], *, env_file: Path, network: str,
                      egress_ip: str | None) -> list[str]:
    """`docker run` of the session (EA-48): the workspace read-only at /work, read-write over it only the child
    folder, out/ and home/, and tmp/ (TMPDIR) an in-memory folder owned by the session's uid (a bind-mounted host
    folder could not be made writable for it under `--cap-drop ALL`); nothing else of the host. This arm's
    workspace holds no kernel, so no package folder is mounted (the rules Evolver mounts the kernel's node_modules).
    With `egress_ip` the model API host name resolves to the egress forwarder on an internal network. The CLI is
    started through `env -i` with the allow-listed names only, so neither the image's own `ENV` nor Docker's
    `HOSTNAME` reaches the session."""
    child = f"{WORK}/repo/decorum/versions/{ws.child}"
    argv = ["docker", "run", "--rm", "--name", container_name(ws), "--network", network,
            "--user", f"{os.getuid()}:{os.getgid()}", *CONTAINER_HARDENING, *SESSION_LIMITS,
            "--env-file", str(env_file), "-w", WORK,
            "-v", f"{ws.path}:{WORK}:ro",
            "-v", f"{ws.child_dir}:{child}:rw",
            "-v", f"{ws.out}:{WORK}/out:rw", "-v", f"{ws.home}:{WORK}/home:rw",
            "--tmpfs", f"{WORK}/tmp:rw,nosuid,nodev,size=1g,uid={os.getuid()},gid={os.getgid()},mode=0700"]
    if egress_ip is not None:
        argv += ["--add-host", f"{_api_host(cfg)}:{egress_ip}"]
    keep = " ".join(f'{name}="${name}"' for name in allow_list(cfg))
    return [*argv, cfg["proposer"]["container_image"], "/bin/sh", "-c", f'exec env -i {keep} "$@"', "sh", *inner]


# ---------------------------------------------------------------------------------------------------------------
# Isolation level (EA-48)


def _docker_problem(args: list[str], res: subprocess.CompletedProcess) -> str:
    """`docker <verb>` and Docker's own error text (stderr, else stdout), on one line and trimmed."""
    text = " ".join(((res.stderr or "").strip() or (res.stdout or "").strip()).split())
    if len(text) > DOCKER_ERROR_CHARS:
        text = text[:DOCKER_ERROR_CHARS - 3] + "..."
    verb = " ".join(args[:2]) if args[:1] == ["image"] else args[0]
    return f"`docker {verb}` exited {res.returncode}" + (f": {text}" if text else "")


_last_probe_problem: str | None = None


def last_probe_problem() -> str | None:
    """Why the last `probe_isolation` of this process found no usable Docker (Docker's last error text), or None
    when it found one. `evolve.ClaudeCodeProposer` keeps it so the refusal of `host_user` can show it."""
    return _last_probe_problem


def _docker_ready(docker: Docker, image: str, sleep: Callable[[float], object]) -> str | None:
    """None when `docker version` and `docker image inspect <image>` both answer; else Docker's last error text.
    Each is asked twice (a daemon slow to answer). When they still fail, Docker Desktop may be asleep (its Resource
    Saver stops the VM after a while idle, and then every call fails at once until a call wakes it): one wake-up call
    (`docker info`), then both are asked again every `DOCKER_WAKE_POLL_SEC` for up to `DOCKER_WAKE_SEC`. An image
    that is missing while Docker answers ("No such image") is not waited for."""
    problem: list[str] = []

    def answers(args: list[str]) -> bool:
        for _ in range(2):
            res = docker(args, 90)
            if res.returncode == 0:
                return True
            problem[:] = [_docker_problem(args, res)]
        return False

    def ready() -> bool:
        return answers(["version"]) and answers(["image", "inspect", image])

    def missing_image() -> bool:
        return bool(problem) and "no such image" in problem[0].lower()

    if ready():
        return None
    if missing_image():
        return problem[0]
    docker(["info"], 90)  # the wake-up call; its own answer does not matter
    deadline = time.monotonic() + DOCKER_WAKE_SEC
    for _ in range(math.ceil(DOCKER_WAKE_SEC / DOCKER_WAKE_POLL_SEC)):
        if time.monotonic() >= deadline:
            break
        sleep(DOCKER_WAKE_POLL_SEC)
        if ready():
            return None
        if missing_image():
            break
    return problem[0] if problem else "Docker did not answer"


def probe_isolation(cfg: dict, run_id: str, docker: Docker | None = None,
                    sleep: Callable[[float], object] | None = None) -> str:
    """Measure the level a session can run at now: `container` when Docker runs the image and, from the session's
    network, the model API host is reachable while other hosts are not; `container_open_net` when Docker runs the
    image but that egress allow-list cannot be shown to hold; `host_user` without a usable Docker, after waiting for
    a Docker Desktop that is asleep (`_docker_ready`; Docker's last error is kept, `last_probe_problem`)."""
    global _last_probe_problem
    docker = docker or run_docker
    image = cfg["proposer"]["container_image"]
    _last_probe_problem = _docker_ready(docker, image, sleep or _sleep)
    if _last_probe_problem is not None:
        return "host_user"
    api = _api_host(cfg)
    probe_name = f"decorum-probe-silo-{run_id}"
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


def isolation_refusal(measured: str, cfg: dict, backend: str, preregistration_text: str,
                      docker_error: str | None = None) -> str | None:
    """Why a round may not start at the measured level, or None (EA-48; 06 WE4.7; 07 Q-E4-9). The loop exits 2 on a
    reason, before the session. Rounds on `fake` and `faux` are never refused. A paid round needs `container`, or
    the owner's written acceptance of the level in use: `proposer.isolation_accepted: true` and, in
    `preregistration.md`, a line `isolation_level_accepted: <level>`. `container_open_net` is refused until its
    sandbox is shown to start in the container."""
    if backend in FREE_BACKENDS:
        return None
    required = cfg["proposer"]["isolation_level"]
    if LEVELS.index(measured) < LEVELS.index(required):
        why = (" (Docker did not answer, or the image is missing: is Docker running, and does "
               f"`docker image inspect {cfg['proposer']['container_image']}` work?)") if measured == "host_user" else ""
        if measured == "host_user" and docker_error:
            why += f"; Docker's last error, after waiting up to {DOCKER_WAKE_SEC:.0f} s for it to wake: {docker_error}"
        return f"isolation level {measured} is weaker than the required {required}{why}"
    if measured == "container":
        return None
    if measured == "container_open_net":
        return ("isolation level container_open_net is refused for paid rounds, even with the owner's acceptance: "
                "its fallback, the CLI's shell sandbox, has not been shown to start inside the hardened container "
                "(it needs namespaces Docker's defaults deny; unverifiable without the real CLI, EA-48)")
    if cfg["proposer"].get("isolation_accepted") is not True:
        return (f"isolation level {measured} needs proposer.isolation_accepted: true (at host_user the session runs "
                "as the operator: it can read the operator's files, and the host cannot guarantee that no process "
                "of the session outlives it)")
    if measured not in ACCEPTANCE_LINE.findall(preregistration_text):
        return f"preregistration.md holds no line 'isolation_level_accepted: {measured}'"
    return None


def proposer_unavailable(outcomes: list[str]) -> bool:
    """EA-32 h, the one rule (`evolve.should_stop` asks it before each round): the last two rounds' outcomes, in
    order, are both launch failures (`void:proposer_failed`), so the run stops with `proposer_unavailable`."""
    return list(outcomes[-2:]) == [PROPOSER_FAILED] * 2


# ---------------------------------------------------------------------------------------------------------------
# Sessions (EA-32 g, h; 02 section 9.2)


def run(ws: Workspace, cfg: dict, launch: Launch, docker: Docker | None = None,
        max_budget_usd: float | None = None) -> ProposerResult:
    """The first session: the prompt of `TASK.md`, `proposer.timeout_sec`. Claude Code is given a session id chosen
    here (EP-39); Codex chooses its own, read from its `thread.started` event. The CLI's own budget (Claude Code
    only) is `max_budget_usd`, by default `proposer.fallback_cost_usd` (the reserve of EA-22)."""
    task = (ws.path / "TASK.md").read_text(encoding="utf-8")
    session_id = None if cli_profile(cfg).binary == "codex" else str(uuid.uuid4())
    return _session(ws, cfg, launch, session_prompt(task), session_id, resume=False,
                    timeout=float(cfg["proposer"]["timeout_sec"]), docker=docker or run_docker,
                    max_budget_usd=max_budget_usd)


def repair(ws: Workspace, cfg: dict, launch: Launch, session_id: str, check_result: Path,
           docker: Docker | None = None, max_budget_usd: float | None = None) -> ProposerResult:
    """The one repair turn: `check_result` (`stage0/check-result.json`) written byte for byte to
    `out/check-result.json`, then the same session resumed with the repair prompt (04 section 12). Refused when
    this candidate already has a repair log (there is never a third session, EP-35), and when `out/` or the name in
    it is not what the host left (a link, a folder, or a file that reappears: a process of the session is alive)."""
    if Path(launch.log).exists():
        raise SessionRefused(f"a repair turn was already started: {launch.log}")
    _write_new(ws.out, "check-result.json", Path(check_result).read_bytes())
    cli = cli_profile(cfg)
    if cli.binary == "codex":  # only the rollouts the resume needs reach the repair turn, nothing else written there
        workspace.fresh_config_dir(ws, cli.config_dir, keep="sessions")
    return _session(ws, cfg, launch, REPAIR_PROMPT, session_id, resume=True,
                    timeout=float(cfg["proposer"]["repair_timeout_sec"]), docker=docker or run_docker,
                    max_budget_usd=max_budget_usd)


def _write_new(folder: Path, name: str, data: bytes) -> None:
    """Replace `folder/name` with `data`, relative to a descriptor of `folder` opened without following a link, and
    created with O_EXCL | O_NOFOLLOW, so no link planted by the session is ever followed by the host."""
    try:
        dirfd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        raise SessionRefused(f"{folder.name}/ is not a folder ({e.strerror})") from None
    try:
        try:
            st = os.lstat(name, dir_fd=dirfd)
        except FileNotFoundError:
            st = None
        if st is not None:
            if stat.S_ISDIR(st.st_mode):
                raise SessionRefused(f"{folder.name}/{name} is a folder")
            os.unlink(name, dir_fd=dirfd)
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=dirfd)
        except FileExistsError:
            raise SessionRefused(f"{folder.name}/{name} reappeared: a process of the session is alive") from None
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    finally:
        os.close(dirfd)


@dataclass
class _Outcome:
    launched: bool = False
    timed_out: bool = False
    exit_code: int | None = None
    void: str | None = None  # why the session voids the round although it ran (closest code: proposer_failed)
    cost_capped: bool = False  # the live cost guard ended it (recorded as timed_out: the closest outcome)


def _session(ws: Workspace, cfg: dict, launch: Launch, prompt: str, session_id: str | None, *, resume: bool,
             timeout: float, docker: Docker, max_budget_usd: float | None) -> ProposerResult:
    if launch.phase != "rounds":
        raise SessionRefused(f"no proposer session in phase {launch.phase}")
    if launch.level not in LEVELS:
        raise ValueError(f"unknown isolation level {launch.level!r}")
    cfg = with_service_tier(cfg, launch.service_tier)  # the command, the live guard and the charge all use it
    env = build_env(cfg, ws, launch)
    budget = max_budget_usd if max_budget_usd is not None else float(cfg["proposer"]["fallback_cost_usd"])
    inner = build_command(cfg, prompt, session_id, resume=resume, sandbox=launch.level != "container",
                          max_budget_usd=budget)
    Path(launch.log).parent.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    outcome = _Outcome()
    guard = _Guard(cfg, ws, budget)
    with open(launch.log, "wb") as out, _private_dir() as private:
        try:
            if launch.level == "host_user":
                outcome = _supervise(inner, env, ws.path, out, timeout, ws, kill=None, host_user=True, guard=guard)
            else:
                env_file = private / "session.env"
                fd = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.writelines(f"{k}={v}\n" for k, v in env.items())
                with _session_network(cfg, ws, launch.level, docker) as (network, ip), \
                        after_session(lambda: cleanup(ws, docker)):
                    argv = container_command(cfg, ws, inner, env_file=env_file, network=network, egress_ip=ip)
                    outcome = _supervise(argv, _docker_env(), None, out, timeout, ws, host_user=False, guard=guard,
                                         kill=lambda: docker(["kill", container_name(ws)], 30))
        except EgressError as e:
            out.write(f"egress allow-list could not be built: {e}\n".encode())
        finally:
            if launch.level != "host_user" and not cleanup(ws, docker) and outcome.launched:
                outcome.void = (f"the session's container {container_name(ws)} could not be shown to be gone; "
                                "remove it by hand")
        seen = _log_costs(launch.log, cfg)
        if guard.codex and not resume and outcome.launched and seen.events and not seen.session_id \
                and not outcome.void:
            outcome.void = "the session reported no valid thread.started, so it cannot be resumed"
        if outcome.cost_capped:
            out.write(f"\nthe session reached its cost cap of {budget:.2f} USD; ended as at a timeout\n".encode())
        if outcome.void:
            out.write(f"\nthe round is void: {outcome.void}\n".encode())
    ended = datetime.now(timezone.utc)
    guard.poll()
    launch_failed = not outcome.launched or (not outcome.timed_out and not seen.events)
    garbled = seen.garbled or guard.stream.seen.garbled
    finished = (outcome.launched and outcome.exit_code == 0 and not outcome.timed_out and not outcome.void
                and seen.last_line_is_result and not garbled)
    seen.cli = max(seen.cli, guard.stream.seen.cli)  # the charge is never less than what the guard read live
    seen.tokens = max(seen.tokens, guard.stream.seen.tokens, guard.rollout.reading if guard.rollout else 0.0)
    seen.unknown_model = seen.unknown_model or guard.stream.seen.unknown_model
    seen.capped = seen.capped or guard.stream.seen.capped or bool(guard.rollout and guard.rollout.capped)
    cost = _charge(seen, cfg, launch.log, finished=finished, launch_failed=launch_failed and not outcome.void,
                   readable=guard.readable() and not garbled, minutes=guard.minutes())
    return ProposerResult(
        session_id=session_id or seen.session_id, model=cfg["proposer"]["model"], started_at=_iso(started),
        ended_at=_iso(ended),
        duration_sec=int(round(time.monotonic() - t0)), exit_code=None if outcome.timed_out else outcome.exit_code,
        timed_out=outcome.timed_out, launch_failed=launch_failed or outcome.void is not None,
        isolation_level=launch.level, cost_usd=cost[0] if cost else None, cost_source=cost[1] if cost else None,
        log=Path(launch.log))


def _supervise(argv: list[str], env: dict, cwd: Path | None, out, timeout: float, ws: Workspace, *,
               kill: Callable[[], object] | None, host_user: bool, guard: _Guard) -> _Outcome:
    """Start `argv` in its own process group, its output pumped into the log by the host up to `MAX_LOG_BYTES` and
    read as it streams by `guard.stream`. Every `POLL_SEC` the live cost guard estimates the session's spend
    (`_Guard.estimate`: the stream, Codex's rollouts, and the time bound when usage is not readable); at
    `guard.cap` the session is ended exactly as at a timeout (Codex has no spending cap of its own; for Claude Code
    it backs `--max-budget-usd`). Every `POLL_SEC` the host also notes the session's descendants (`host_user`: by
    parent pid, start time and uid, from launch on), and every `WATCH_SEC` it checks the space used under the
    writable folders. A timeout, an oversized log or an oversized workspace stops it.

    The host kills only what it launched (orchestrator decision): `kill` (the container by name), the process group
    of the command it started, and the descendants it noted. The group is signalled while its leader is still
    unreaped (`waitid` with `WNOWAIT`), so its id cannot have been reused. A process found by search
    (`_strays`: started after the session, carrying its TMPDIR or working in the workspace) is never killed: it is
    named in the log and voids the round, as does a noted descendant that survives."""
    outcome = _Outcome()
    try:
        proc = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        out.write(f"launch failed: {e}\n".encode())
        return outcome
    outcome.launched = True
    overflow = threading.Event()
    pump = threading.Thread(target=_pump, args=(proc.stdout, out, overflow, guard.stream), daemon=True)
    pump.start()
    started = time.time()
    tracked: dict[int, tuple[int, str]] = {}
    deadline, next_watch = time.monotonic() + timeout, 0.0
    try:
        while True:
            if (code := _exited(proc.pid)) is not None:
                outcome.exit_code = code
                if code == REAPED:
                    outcome.void = "the session's process was reaped before the host saw it end; its exit is unknown"
                break
            if host_user:
                _track(tracked, proc.pid)
            if guard.estimate() >= guard.cap:  # recorded as a timeout: stage 0 runs on what is on disk (EA-32 g)
                outcome.timed_out = outcome.cost_capped = True
                break
            if overflow.is_set():
                outcome.void = f"the session log passed {MAX_LOG_BYTES} bytes"
                break
            if time.monotonic() >= next_watch:
                next_watch = time.monotonic() + WATCH_SEC
                outcome.void = _over_space(ws)
                if outcome.void:
                    break
            if time.monotonic() >= deadline:
                outcome.timed_out = True
                break
            time.sleep(POLL_SEC)
    finally:  # also after a normal exit: nothing the command started may outlive it
        state = _exited(proc.pid)
        if state is None and kill is not None:
            kill()
        if state != REAPED:  # the leader is not reaped yet, so the group id is still this session's
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        try:
            proc.wait(timeout=KILL_GRACE_SEC)
        except subprocess.TimeoutExpired:
            log.error("process %s did not exit after SIGKILL", proc.pid)
        if host_user:
            survivors = _kill_tracked(tracked)
            strays = sorted(_strays(ws, started) - set(tracked))
            if survivors:
                outcome.void = f"processes of the session outlived it and could not be killed: {survivors}"
            elif strays:
                outcome.void = (f"processes started during the session work in or carry the workspace and were not "
                                f"killed (they were not launched by the host): {strays}")
        pump.join(timeout=KILL_GRACE_SEC)
    if overflow.is_set() and not outcome.void:
        outcome.void = f"the session log passed {MAX_LOG_BYTES} bytes"
    if outcome.void or outcome.timed_out:
        outcome.exit_code = None
    return outcome


def _exited(pid: int) -> int | None:
    """The exit code of the host's child `pid` if it has ended, without reaping it (so its process group id stays
    reserved); a negative signal number when it was killed; `REAPED` when it was already reaped (its group id may
    have been reused, so it is never signalled then). None while it runs."""
    try:
        info = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
    except ChildProcessError:
        return REAPED
    if info is None:
        return None
    return info.si_status if info.si_code == os.CLD_EXITED else -info.si_status


def _pump(src, out, overflow: threading.Event, meter: _Meter) -> None:
    """Copy the session's output into the log, at most `MAX_LOG_BYTES` (the rest is read and dropped), and feed every
    complete line to `meter`. A line longer than `MAX_LINE_BYTES` is not metered (no event of a CLI is that long)."""
    written, pending = 0, b""
    while chunk := os.read(src.fileno(), 1 << 16):
        if written < MAX_LOG_BYTES:
            out.write(chunk[:MAX_LOG_BYTES - written])
            out.flush()
        written += len(chunk)
        if written > MAX_LOG_BYTES:
            overflow.set()
        *lines, pending = (pending + chunk).split(b"\n")
        for line in lines:
            meter.feed(line)
        if len(pending) > MAX_LINE_BYTES:
            pending = b""


def _over_space(ws: Workspace) -> str | None:
    try:
        used = workspace.writable_usage(ws)
    except workspace.TreeError as e:
        return f"the writable folders cannot be measured: {e}"
    return f"the writable folders use {used} bytes, over {MAX_WRITABLE_BYTES}" if used > MAX_WRITABLE_BYTES else None


def _read_processes() -> str:
    """The raw process table: `ps` in UTC on macOS (`pid ppid uid stat lstart`). On Linux /proc is read instead.
    The one reader of the host's process list besides `_read_cwds`; tests replace both."""
    return subprocess.run(["ps", "-axo", "pid=,ppid=,uid=,stat=,lstart="], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"}, timeout=30,
                          stdin=subprocess.DEVNULL).stdout


def _read_cwds() -> str:
    """`lsof` of the working folders of the operator's processes (macOS), `-F pn` form."""
    return subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn", "-u", str(os.getuid())], capture_output=True,
                          text=True, errors="replace", env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "TZ": "UTC"},
                          timeout=60, stdin=subprocess.DEVNULL).stdout


def _process_table() -> dict[int, tuple[int, int, str]]:
    """pid -> (parent pid, uid, start time token) of every live, non-zombie process. An unreadable table is empty
    (nothing is then tracked, and nothing killed)."""
    table: dict[int, tuple[int, int, str]] = {}
    if os.path.isdir("/proc/self"):  # Linux: fields after the command name in /proc/<pid>/stat
        for d in Path("/proc").iterdir():
            if not d.name.isdigit():
                continue
            try:
                fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
                uid = d.stat().st_uid
            except (OSError, IndexError):
                continue
            if len(fields) > 19 and fields[0] != "Z" and fields[1].isdigit():
                table[int(d.name)] = (int(fields[1]), uid, fields[19])
        return table
    try:
        text = _read_processes()
    except (OSError, subprocess.TimeoutExpired):
        return table
    for line in text.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and all(x.isdigit() for x in parts[:3]) and not parts[3].startswith("Z"):
            table[int(parts[0])] = (int(parts[1]), int(parts[2]), parts[4].strip())
    return table


def _track(tracked: dict[int, tuple[int, str]], leader: int) -> None:
    """Add to `tracked` (pid -> (uid, start token)) the leader and every live process of the same uid whose parent
    is tracked with the same start time. A process whose parent is unknown is never added."""
    table, uid = _process_table(), os.getuid()
    if leader in table and table[leader][1] == uid:
        tracked.setdefault(leader, table[leader][1:])
    grown = True
    while grown:
        grown = False
        for pid, (ppid, puid, start) in table.items():
            if pid not in tracked and puid == uid and ppid in tracked and ppid in table \
                    and table[ppid][1:] == tracked[ppid]:
                tracked[pid] = (puid, start)
                grown = True


def _alive(tracked: dict[int, tuple[int, str]]) -> set[int]:
    table = _process_table()
    return {pid for pid, ident in tracked.items() if pid in table and table[pid][1:] == ident}


def _kill_tracked(tracked: dict[int, tuple[int, str]]) -> list[int]:
    """Kill the noted descendants that are still the same processes (never a `_protected` one), up to three times.
    Returns those still alive."""
    protected = _protected()
    for _ in range(3):
        pids = _alive(tracked) - protected
        if not pids:
            return []
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        time.sleep(0.2)
    return sorted(_alive(tracked) - protected)


def _protected() -> set[int]:
    """The host process, its ancestors, and processes 0 and 1: never killed."""
    table, pid, seen = _process_table(), os.getpid(), {0, 1}
    while pid not in seen:
        seen.add(pid)
        pid = table.get(pid, (0, 0, ""))[0]
    return seen


def _strays(ws: Workspace, since: float) -> set[int]:
    """Processes of the operator started after the session began that carry the session: its TMPDIR in their
    environment (Linux, where the environment can be read apart from the command line) or the workspace as their
    working folder. Found by search, so only reported (the round voids), never killed. A command line that merely
    names the workspace never counts."""
    inside, token, uid = str(ws.path) + os.sep, f"TMPDIR={ws.tmp}".encode(), os.getuid()
    table = _process_table()
    found: set[int] = set()
    if not table:  # a stray must be a known process of the operator; an unreadable table finds none
        return found
    if os.path.isdir("/proc/self"):
        booted_at = time.time() - time.monotonic()  # CLOCK_MONOTONIC counts from boot: close enough to the second
        hz = os.sysconf("SC_CLK_TCK")
        for pid, (_, puid, start) in table.items():
            d = Path("/proc") / str(pid)
            try:
                if puid != uid or booted_at + int(start) / hz < since - 1:
                    continue
                if token in (d / "environ").read_bytes().split(b"\0") or \
                        (os.readlink(d / "cwd") + os.sep).startswith(inside):
                    found.add(pid)
            except (OSError, ValueError):
                continue
    else:
        try:
            text = _read_cwds()
        except (OSError, subprocess.TimeoutExpired):
            text = ""
        pid = None
        for line in text.splitlines():
            if line.startswith("p") and line[1:].isdigit():
                pid = int(line[1:])
            elif line.startswith("n") and pid in table and table[pid][1] == uid \
                    and (line[1:] + os.sep).startswith(inside) and _started_after(table[pid][2], since):
                found.add(pid)
    found.discard(os.getpid())
    return found


def _started_after(lstart: str, since: float) -> bool:
    """`lstart` as `ps` prints it with TZ=UTC."""
    try:
        start = datetime.strptime(lstart, "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return False
    return start >= since - 1


# ---------------------------------------------------------------------------------------------------------------
# Cost (EA-23, with the rule that a session can only raise its recorded cost)


@dataclass
class _Seen:
    """What a session's output shows about cost, read line by line."""

    events: int = 0
    cli: float = 0.0  # the largest `total_cost_usd` of any `result` event
    tokens: float = 0.0  # Claude Code: every message id at its largest priced usage; Codex: the turns, summed
    capped: bool = False  # a figure was absurd and was capped at the ceiling
    session_id: str = ""  # Codex: the id of its first `thread.started` event
    unknown_model: bool = False  # a message of a model missing from the price table
    garbled: bool = False  # a line held an event that was not a clean line of its own (stray bytes around it)
    last_line_is_result: bool = False  # the last non-empty line is the CLI's final event, clean


def parse_cost(log_path: Path, cfg: dict, *, finished: bool = False, launch_failed: bool = False,
               readable: bool = True, minutes: float = 0.0) -> tuple[float, str] | None:
    """(usd, source) of one session from its log, never 0, and never lowered by what the session itself printed
    (`_charge`). The loop calls it for a session it lost (a crash): not finished, so the fallback is a floor."""
    return _charge(_log_costs(log_path, cfg), cfg, log_path, finished=finished, launch_failed=launch_failed,
                   readable=readable, minutes=minutes)


def _charge(seen: _Seen, cfg: dict, log_path: Path, *, finished: bool, launch_failed: bool, readable: bool,
            minutes: float) -> tuple[float, str] | None:
    """The charge of a session (EA-23; raise-only, orchestrator decisions of 1 December 2026):

    - the reading is the largest of the CLI's cost field (`cli`) and the priced token usage (`tokens`);
    - finished cleanly (exit 0, the CLI's final event as the last line, no garbled line), no unknown model: the
      reading, or the fallback when there is none;
    - not finished (timeout, kill, cost cap, crash, void) with readable usage: at least the reading plus one request
      in flight (`IN_FLIGHT_SEC` of `proposer.max_usd_per_min`), and at least the fallback;
    - not finished and usage not readable (a garbled line; for Codex, a rollout that is missing, tampered with or
      silent): also at least `minutes` x `proposer.max_usd_per_min`, the time bound;
    - a launch failure (EA-32 h): the reading, or None (no spend entry) when there is none.
    Every figure is read defensively and capped at `COST_CEILING_FACTOR` times the fallback (logged)."""
    fallback = cfg["proposer"]["fallback_cost_usd"]
    if not positive(fallback):
        raise ValueError("proposer.fallback_cost_usd must be above 0 (EA-25)")
    if seen.capped:
        log.warning("proposer cost of %s held a figure over the ceiling; it was capped", log_path)
    best = max([(seen.cli, "cli"), (seen.tokens, "tokens")], key=lambda s: s[0])
    if launch_failed:
        return best if best[0] > 0 else None
    if finished and not seen.unknown_model and best[0] > 0:
        return best
    candidates = [(float(fallback), "estimate")]
    if not finished:
        rate = float(cfg["proposer"]["max_usd_per_min"])
        if readable:
            best = (best[0] + rate * IN_FLIGHT_SEC / 60, best[1]) if best[0] > 0 else best
        else:
            candidates.append((minutes * rate, "estimate"))
    charge = max([best, *candidates], key=lambda s: s[0])
    charge = (min(charge[0], COST_CEILING_FACTOR * float(fallback)), charge[1])  # the ceiling holds for the total too
    if charge[1] == "estimate":
        log.warning("proposer cost of %s is the estimate %.2f USD", log_path, charge[0])
    return charge


def _log_costs(log_path: Path, cfg: dict) -> _Seen:
    meter = _Meter(cfg)
    try:
        f = open(log_path, "rb")
    except FileNotFoundError:
        return meter.seen
    with f:
        for line in f:
            meter.feed(line)
    return meter.seen


class _Meter:
    """The charge signals of a session's output, line by line: the same reading for the finished log (`_log_costs`)
    and, live, for the output the host pumps while the session runs. Claude Code: the largest `total_cost_usd` of any
    `result`, and each assistant message id at its largest priced usage. Codex: no cost field; `thread.started`
    names the session and each `turn.completed` adds its usage, priced with the configured model's prices (the
    events do not name the model). A model missing from the table is priced at the table's highest prices (and the
    fallback is then a floor). Every event found in a line counts, even in a garbled line: forged lines only add."""

    def __init__(self, cfg: dict):
        self.prices = {m: p for m, p in (cfg["proposer"].get("prices") or {}).items() if isinstance(p, dict)}
        self.highest = {k: max((_number(p.get(k)) for p in self.prices.values()), default=0.0)
                        for k in ("input", "output", "cache_read", "cache_write")}
        self.ceiling = COST_CEILING_FACTOR * float(cfg["proposer"]["fallback_cost_usd"])
        self.cli = cli_profile(cfg)
        self.model = cfg["proposer"].get("model")
        self.seen = _Seen()
        self._by_message: dict[str, float] = {}
        self._turns = 0.0

    @property
    def cost(self) -> float:
        return max(self.seen.cli, self.seen.tokens)

    def price(self, model: object) -> Mapping:
        known = isinstance(model, str) and model in self.prices
        self.seen.unknown_model = self.seen.unknown_model or not known
        return self.prices[model] if known else self.highest

    def feed(self, line: bytes) -> None:
        if not line.strip():
            return
        events, clean = _scan(line)
        if not events and clean:  # plain text (stderr) that names no event: the final event is no longer last
            self.seen.last_line_is_result = False
            return
        self.seen.garbled = self.seen.garbled or not clean
        self.seen.last_line_is_result = clean and events[0].get("type") == self.cli.final_event
        for e in events:
            self.seen.events += 1
            if self.cli.binary == "codex":
                self._codex(e)
            else:
                self._claude(e)

    def _claude(self, e: dict) -> None:
        if e.get("type") == "result":
            self.seen.cli = max(self.seen.cli, _capped(_number(e.get("total_cost_usd")), self.ceiling, self.seen))
        msg = e.get("message") if e.get("type") == "assistant" else None
        if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
            price = self.price(msg.get("model"))
            key = msg.get("id") if isinstance(msg.get("id"), str) else f"#{self.seen.events}"
            cost = _capped(_usage_cost(msg["usage"], price), self.ceiling, self.seen)
            self._by_message[key] = max(self._by_message.get(key, 0.0), cost)
            self.seen.tokens = _capped(sum(self._by_message.values()), self.ceiling, self.seen)

    def _codex(self, e: dict) -> None:
        if e.get("type") == "thread.started" and not self.seen.session_id and isinstance(e.get("thread_id"), str) \
                and SESSION_ID.fullmatch(e["thread_id"]):
            self.seen.session_id = e["thread_id"]
        if e.get("type") == "turn.completed" and isinstance(e.get("usage"), dict):
            self._turns += _capped(_codex_usage_cost(e["usage"], self.price(self.model)), self.ceiling, self.seen)
            self.seen.tokens = _capped(self._turns, self.ceiling, self.seen)


class _RolloutMeter:
    """Live usage of a Codex session from Codex's own records: the rollout files under `$CODEX_HOME/sessions/`, one
    JSON object per line, where every request adds an `event_msg` `token_count` whose `info.total_token_usage` is
    the thread's cumulative usage (codex-cli 0.170.0: `TokenCountEvent { info: TokenUsageInfo { total_token_usage,
    last_token_usage, .. }, rate_limits }`; `TokenUsage { input_tokens, cached_input_tokens,
    cache_write_input_tokens, output_tokens, reasoning_output_tokens, total_tokens, .. }`). Any `total_token_usage`
    object found in a line counts. The session can write there, so the reading is a running maximum that never
    falls, and a rollout that disappears, shrinks, is replaced by another file (a new device and inode: a copy
    renamed over it while Codex appends to the unlinked original), gains a second link, has the bytes already read
    rewritten (the last `TAIL_CHECK` of them are read again) or holds a garbled complete line or a figure too large
    for a float marks the meter `tampered`. Each file's value is held to the ceiling. The `baseline` is what the
    rollouts held when the session started (a resumed session's rollout already holds the first session's usage); a
    baseline at the ceiling would hide all further usage, so it marks the meter `tampered` too."""

    TAIL_CHECK = 4096

    def __init__(self, folder: Path, price: Mapping, ceiling: float):
        self.folder, self.price, self.ceiling = folder, price, ceiling
        self.sizes: dict[str, int] = {}
        self.ids: dict[str, tuple[int, int]] = {}  # (st_dev, st_ino) of each file when first seen
        self.read_tail: dict[str, bytes] = {}  # the last TAIL_CHECK bytes read of each file
        self.tails: dict[str, bytes] = {}
        self.best: dict[str, float] = {}
        self.baseline = 0.0
        self.tampered = self.usage_seen = self.capped = False

    def start(self) -> None:
        self.poll()
        self.baseline, self.usage_seen = sum(self.best.values()), False
        if self.capped or not math.isfinite(self.baseline):
            self.tampered = True

    @property
    def reading(self) -> float:
        total = sum(self.best.values()) - self.baseline
        if not math.isfinite(total):
            self.tampered = True
            return self.ceiling
        total = max(total, 0.0)
        if total > self.ceiling:
            self.capped = True
            return self.ceiling
        return total

    def poll(self) -> None:
        if self.tampered:
            return
        if not os.path.lexists(self.folder):
            self.tampered = bool(self.sizes)
            return
        found: set[str] = set()
        try:
            for rel, st, dirfd, name in workspace.walk(self.folder, max_entries=10_000):
                if not (stat.S_ISREG(st.st_mode) and rel.endswith(".jsonl")):
                    continue
                found.add(rel)
                if st.st_nlink != 1 or self.ids.setdefault(rel, (st.st_dev, st.st_ino)) != (st.st_dev, st.st_ino):
                    self.tampered = True
                    return
                old = self.sizes.get(rel, 0)
                if st.st_size < old:
                    self.tampered = True
                    return
                if st.st_size > old:
                    seen = self.read_tail.get(rel, b"")
                    data = workspace.read_range(dirfd, name, old - len(seen), st.st_size)
                    if data is None or data[:len(seen)] != seen:
                        self.tampered = True
                        return
                    self._read(rel, data[len(seen):])
                    self.read_tail[rel] = data[-self.TAIL_CHECK:]
                    self.sizes[rel] = st.st_size
        except workspace.TreeError:
            self.tampered = True
            return
        if set(self.sizes) - found:
            self.tampered = True

    def _read(self, rel: str, data: bytes | None) -> None:
        if data is None:  # no longer a regular file
            self.tampered = True
            return
        *lines, self.tails[rel] = (self.tails.get(rel, b"") + data).split(b"\n")
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                self.tampered = True
                continue
            for usage in _total_usages(record):
                self.usage_seen = True
                cost = _codex_usage_cost(usage, self.price)
                if not math.isfinite(cost):
                    self.tampered = True
                    cost = self.ceiling
                if cost > self.ceiling:
                    self.capped, cost = True, self.ceiling
                self.best[rel] = max(self.best.get(rel, 0.0), cost)


def _total_usages(value: object, depth: int = 0) -> Iterator[dict]:
    """Every `total_token_usage` object inside a rollout record."""
    if depth > 8:
        return
    if isinstance(value, dict):
        usage = value.get("total_token_usage")
        if isinstance(usage, dict):
            yield usage
        for child in value.values():
            yield from _total_usages(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            yield from _total_usages(child, depth + 1)


class _Guard:
    """The live cost guard of one session (orchestrator decisions of 1 December 2026). `estimate()`, called every
    `POLL_SEC`, is the running reading (the stream; for Codex also its rollouts) and, while usage is not readable,
    at least the time bound `minutes()` x `proposer.max_usd_per_min`, so a session is stopped at `cap` even when it
    hides its usage. The session's charge uses the same readings (`_charge`)."""

    def __init__(self, cfg: dict, ws: Workspace, cap: float):
        self.cap, self.rate = cap, float(cfg["proposer"]["max_usd_per_min"])
        self.stream = _Meter(cfg)
        self.codex = cli_profile(cfg).binary == "codex"
        self.rollout = None
        if self.codex:
            self.rollout = _RolloutMeter(ws.home / cli_profile(cfg).config_dir / "sessions",
                                         self.stream.price(self.stream.model), self.stream.ceiling)
            self.rollout.start()
        self.t0 = time.monotonic()

    def minutes(self) -> float:
        return (time.monotonic() - self.t0) / 60

    def poll(self) -> None:
        if self.rollout is not None:
            self.rollout.poll()

    def readable(self) -> bool:
        if self.stream.seen.garbled:
            return False
        if self.rollout is None:
            return True
        return not self.rollout.tampered and (self.rollout.usage_seen
                                              or time.monotonic() - self.t0 < UNREAD_GRACE_SEC)

    def estimate(self) -> float:
        self.poll()
        reading = max(self.stream.cost, self.rollout.reading if self.rollout else 0.0)
        return reading if self.readable() else max(reading, self.minutes() * self.rate)


def metered_usd(ws: Workspace, cfg: dict, log_path: Path) -> float:
    """What a finished session's own records show it spent, with no floor and no bound: its log and, for Codex, its
    rollouts. The paid test fails a charge that rests on the fallback alone."""
    meter = _Meter(cfg)
    seen = _log_costs(log_path, cfg)
    reading = max(seen.cli, seen.tokens)
    if cli_profile(cfg).binary == "codex":
        rollout = _RolloutMeter(ws.home / cli_profile(cfg).config_dir / "sessions", meter.price(meter.model),
                                meter.ceiling)
        rollout.poll()
        reading = max(reading, rollout.reading)
    return reading


def _codex_usage_cost(usage: dict, price: Mapping) -> float:
    """OpenAI usage: `input_tokens` includes the cached ones; reasoning tokens are added to the output (raise-only:
    0.170's usage has no total that would tell whether the output already holds them)."""
    inp, cached = _number(usage.get("input_tokens")), _number(usage.get("cached_input_tokens"))
    out = _number(usage.get("output_tokens")) + _number(usage.get("reasoning_output_tokens"))
    total = (max(inp - cached, 0.0) * _number(price.get("input")) + min(cached, inp) * _number(price.get("cache_read"))
             + _number(usage.get("cache_write_input_tokens")) * _number(price.get("cache_write"))
             + out * _number(price.get("output"))) / 1e6
    return total if math.isfinite(total) else math.inf


def _usage_cost(usage: dict, price: Mapping) -> float:
    total = (_number(usage.get("input_tokens")) * _number(price.get("input"))
             + _number(usage.get("output_tokens")) * _number(price.get("output"))
             + _number(usage.get("cache_read_input_tokens")) * _number(price.get("cache_read"))
             + _number(usage.get("cache_creation_input_tokens")) * _number(price.get("cache_write"))) / 1e6
    return total if math.isfinite(total) else math.inf


def _number(x: object) -> float:
    """A non-negative finite figure, or 0 (a bool, a string, a list, NaN, a negative); a figure too large for a
    float is infinite (and then capped by the caller)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return 0.0
    try:
        f = float(x)
    except OverflowError:
        return math.inf
    return f if f >= 0 and not math.isnan(f) else 0.0


def _capped(x: float, ceiling: float, seen: _Seen) -> float:
    if x > ceiling:
        seen.capped = True
        return ceiling
    return x


def _scan(line: bytes) -> tuple[list[dict], bool]:
    """The events in one output line and whether the line is clean (exactly one event, or no event at all). A line
    that is not one clean event is searched for every `{"type":` it holds, each decoded on its own (`raw_decode`), so
    stray bytes around an event never hide it."""
    text = line.strip().decode("utf-8", errors="replace")
    if not text:
        return [], True
    try:
        e = json.loads(text)
    except (ValueError, RecursionError):
        e = None
    if isinstance(e, dict) and "type" in e:
        return [e], True
    found, decoder, after = [], json.JSONDecoder(), 0
    for mark in EVENT_MARK.finditer(text):
        if mark.start() < after:
            continue  # inside an event already decoded
        try:
            obj, end = decoder.raw_decode(text, mark.start())
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and "type" in obj:
            found.append(obj)
            after = end
    return found, not EVENT_MARK.search(text)


def read_events(log_path: Path) -> Iterator[dict]:
    """The events of a stream log, read line by line (`_scan`)."""
    try:
        f = open(log_path, "rb")
    except FileNotFoundError:
        return
    with f:
        for line in f:
            yield from _scan(line)[0]


def positive(x: object) -> bool:
    """A finite figure above 0 (`_number`)."""
    return _number(x) > 0 and math.isfinite(_number(x))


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
            *CONTAINER_HARDENING, *FORWARDER_LIMITS, image, "node", "-e", code, api])
        ok(["network", "connect", network, forwarder])
        ip = ok(["inspect", "-f", '{{(index .NetworkSettings.Networks "%s").IPAddress}}' % network, forwarder])
        if not ip:
            raise EgressError("the forwarder has no address on the internal network")
        yield network, ip
    finally:
        _remove(docker, [forwarder], network)


def cleanup(ws: Workspace, docker: Docker | None = None) -> bool:
    """Remove the session's container, its egress forwarder and its network by name, and confirm that the
    container is gone: only `docker inspect` answering "no such container" counts; anything else (found, daemon
    unreachable, no answer, no docker) is False, the round voids and the name is logged for removal by hand. Run
    after every container session, and by the loop when it resumes `propose` or `repair` after a crash (02 EA-14:
    killed by name)."""
    docker = docker or run_docker
    network, forwarder = _egress_names(_tag(ws))
    _remove(docker, [container_name(ws), forwarder], network)
    res = docker(["inspect", "--type", "container", container_name(ws)], 30)
    answer = (res.stderr or "").lower()
    if res.returncode != 0 and ("no such container" in answer or "no such object" in answer):
        return True  # only Docker's own answer counts; "No such file or directory: 'docker'" does not
    log.error("container %s could not be shown to be gone (docker inspect exit %s); remove it by hand",
              container_name(ws), res.returncode)
    return False


def _egress_names(tag: str) -> tuple[str, str]:
    return f"decorum-net-silo-{tag}", f"decorum-egress-silo-{tag}"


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
        with _egress(cfg, _tag(ws), docker) as (network, ip):
            yield network, ip
    else:
        yield "bridge", None


@contextmanager
def after_session(cleanup_fn: Callable[[], object] | None = None) -> Iterator[None]:
    """Run the session's `cleanup` once when the block ends, also when the session raised. (The rules Evolver
    mounts the kernel's packages into the workspace here; this arm's workspace holds no kernel.)"""
    try:
        yield
    finally:
        if cleanup_fn is not None:
            cleanup_fn()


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


# The trial models' providers and their key variables, as phase 1's launcher reads them (run_baseline.sh: the env-file
# check of AUTHORITY_MODEL and WORKER_MODEL; contracts/cli.md section 7.2, B-8). The launcher's own defaults apply when
# neither the run's `trials` block nor the host environment sets a model.
# The team's model is `<provider>/<model>`. The launcher (silo/run_silo.py) calls one OpenAI-compatible server
# (SILO_API_BASE) with the key SILO_API_KEY whatever the provider label says, so every provider's key is that one
# variable: `local` is a model server of your own, `scripted` the free stand-in that calls no model.
TRIAL_KEY = "SILO_API_KEY"
TRIAL_MODEL_DEFAULTS = {"AUTHORITY_MODEL": "local/unset", "WORKER_MODEL": "local/unset"}
PROVIDER_KEYS = {"local": TRIAL_KEY, "scripted": TRIAL_KEY, "openai": TRIAL_KEY, "openrouter": TRIAL_KEY,
                 "parley": TRIAL_KEY, "moonshotai": TRIAL_KEY, "together": TRIAL_KEY, "fireworks": TRIAL_KEY}
# The run configuration's optional `trials` block -> the launcher variables `evaluate.sh` passes on to run_silo.py.
TRIAL_SETTINGS = {"manager_model": "AUTHORITY_MODEL", "worker_model": "WORKER_MODEL",
                  "manager_thinking": "AUTHORITY_THINKING", "worker_thinking": "WORKER_THINKING",
                  "api_base": "SILO_API_BASE", "max_rounds": "SILO_MAX_ROUNDS", "temperature": "SILO_TEMPERATURE",
                  "top_p": "SILO_TOP_P", "top_k": "SILO_TOP_K", "max_tokens": "SILO_MAX_TOKENS",
                  "context_limit": "SILO_CONTEXT_LIMIT", "agent_threads": "SILO_AGENT_THREADS",
                  "extra_body": "SILO_EXTRA_BODY", "runs_per_endpoint": "SILO_RUNS_PER_ENDPOINT",
                  "slots_dir": "SILO_SLOTS_DIR", "usd_per_mtok_in": "SILO_USD_PER_MTOK_IN",
                  "usd_per_mtok_out": "SILO_USD_PER_MTOK_OUT", "scripted_pass_rate": "SILO_SCRIPTED_PASS_RATE",
                  "tasks_dir": "SILO_TASKS_DIR", "silo_bench_dir": "SILO_BENCH_DIR", "python": "SILO_PYTHON"}
TRIAL_THINKING = ("on", "off")  # collect.py's THINKING
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:/-]*")


def trial_env(trials: Mapping | None) -> dict[str, str]:
    """The launcher variables of a run's `trials` block (`manager_model` -> `AUTHORITY_MODEL`, ...), only the keys
    it sets; empty without the block (the launcher's environment and defaults apply, as before the block existed)."""
    return {TRIAL_SETTINGS[k]: json.dumps(v) if isinstance(v, (dict, list)) else str(v)
            for k, v in (trials or {}).items() if k in TRIAL_SETTINGS and v is not None}


def resolve_key(value: str, known: Mapping[str, str]) -> str:
    """The key a key variable stands for. The launcher reads `SILO_API_KEY=env:NAME` as "the key is the variable
    NAME" (silo/run_silo.py); `known` is the environment over the trial environment file. Empty when NAME is unset."""
    return known.get(value[4:], "") if value.startswith("env:") else value


def trial_key_names(environ: Mapping[str, str], trials: Mapping | None = None) -> set[str]:
    """The key variables the trials use (EA-32 b): one per trial model's provider, from the launcher's table. Each
    trial model is the run's `trials` block's when it sets one, else the environment's, else the launcher default.
    A provider the table does not know is refused (fail closed), never guessed."""
    names = set()
    configured = trial_env(trials)
    for setting, default in TRIAL_MODEL_DEFAULTS.items():
        model = configured.get(setting) or environ.get(setting) or default
        provider = model.split("/", 1)[0]
        if provider not in PROVIDER_KEYS:
            raise EnvironmentRefused(f"{setting}={model}: provider {provider!r} is not one the launcher knows, so its "
                                     "key cannot be kept from the proposer (EA-32 b)")
        names.add(PROVIDER_KEYS[provider])
    return names


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")
