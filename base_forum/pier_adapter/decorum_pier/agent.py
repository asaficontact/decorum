"""Pier agents for the Decorum base forum.

``DecorumForum`` runs one trial of the base forum inside a Pier task sandbox: the authority agent and its
workers (pi sessions in one Node process, the kernel ``decorum/kernel``) work in the task checkout, the version
folder's rulebook is enforced at every tool call, and the trial's trace lands in ``/logs/agent/decorum``.
``DecorumSingle`` runs the same runtime with one agent and no forum, the single-agent condition the forum is compared
with. ``DecorumVote`` and ``DecorumPeerReview`` run two of EvoMAS's systems on the same runtime: N coding agents solve
the task apart, each in its own worktree; in peer review N reviewers and then N revisers read every earlier report;
and an aggregator (the -m model) writes the final patch. ``DecorumLead`` runs the kernel's lead mode: one lead agent
(the -m model) that delegates to subagents it spawns, forks or messages with tools (the worker model), steered by the
version's ``playbook/lead.md``.

    pier run -p deep-swe/tasks --agent-import-path decorum_pier:DecorumForum \\
        -m moonshotai/kimi-k3 --ak worker_model=moonshotai/kimi-k2.7-code --ak version=v000-base
    pier run -p ... --agent-import-path decorum_pier:DecorumVote \\
        -m moonshotai/kimi-k2.7-code --ak worker_model=moonshotai/kimi-k2.7-code --ak workers=5
    pier run -p ... --agent-import-path decorum_pier:DecorumPeerReview \\
        -m moonshotai/kimi-k2.7-code --ak worker_model=moonshotai/kimi-k2.7-code --ak workers=6
    pier run -p ... --agent-import-path decorum_pier:DecorumLead \\
        -m moonshotai/kimi-k3 --ak worker_model=moonshotai/kimi-k2.7-code --ak version=v000-base

The kwarg ``version`` (phase 1 B-2; decorum/evolver/contracts/cli.md section 7.2) is a version name under
``decorum/versions/`` or the path of a version folder; default ``v000-base`` (from M4). The kwarg
``rule_mode`` (W4.24, cli.md 7.2) is one or more space-separated entries ``all=enforce``, ``all=describe_only`` or
``<rule-key>=describe_only``; the kernel command gets one ``--rule-mode <entry>`` per entry. The worker range and
spend-cap kwargs (``min_workers``, ``max_workers``, ``max_live_workers``, ``budget_usd``) become the kernel's
``--set`` overrides ``forum.team.min``, ``forum.team.max``, ``forum.team.max_live`` and ``limits.usd_per_trial``
(R-25, B-5).

Build-time install (network open): Node and the runtime's npm dependencies, pinned by the kernel's
package-lock.json. Setup (network closed): the kernel's source tree, ``prompts/`` and the version folder are uploaded
(``stage_tree``) to /installed-agent/decorum/{kernel,prompts,version} and the version is checked with
``main.ts rulebook check --version-dir``; the two content hashes (``main.ts hash kernel``, ``hash version``) are
computed on the host and recorded in the trial's metadata. The kernel runs with ``--version-dir
/installed-agent/decorum/version`` (B-1). Run: only the model providers' API hosts are reachable, through Pier's egress proxy; the kernel's
exit code is written to agent/decorum/kernel_exit.json (contracts/layouts.md section 8.5).
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
import logging
import math
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from pier.agents.installed.base import BaseInstalledAgent, NonZeroAgentExitCodeError, with_prompt_template
from pier.environments.base import BaseEnvironment
from pier.models.agent.context import AgentContext
from pier.models.agent.install import AgentInstallSpec, InstallStep
from pier.models.agent.network import NetworkAllowlist
from pier.utils.trajectory_metrics import populate_context_from_final_metrics
from pier.utils.trajectory_utils import format_trajectory_json

from decorum_pier.atif import build_trajectory

# The repository root (default: found from this file, base_forum/pier_adapter/decorum_pier/agent.py). The kernel and
# the version folders live under DECORUM_ROOT/decorum; the legacy rulebooks under base_forum/rulebooks.
DECORUM_ROOT = Path(os.environ.get("DECORUM_ROOT", Path(__file__).resolve().parents[3]))
DECORUM_DIR = DECORUM_ROOT / "decorum"
# The kernel package (the name RUNTIME_DIR is kept from base_forum/runtime, where it lived before phase 1 M1).
RUNTIME_DIR = DECORUM_DIR / "kernel"
# Version folders by name (B-2): decorum/versions/<name>/.
VERSIONS_DIR = DECORUM_DIR / "versions"
# The version a trial runs when the kwarg `version` is not given (cli.md 7.2): v000-base from M4 (W4.14).
DEFAULT_VERSION = "v000-base"
# A rule key (contracts/layouts.md 2.2) and the rule-mode entries the launcher accepts (cli.md 5.2, 7.2).
RULE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
BASE_FORUM_DIR = Path(os.environ.get("DECORUM_BASE_FORUM_DIR", DECORUM_ROOT / "base_forum"))
# Only for the legacy `rulebook` kwarg the Prime runner still passes (W3.4 deferred); see _resolve_rulebook.
RULEBOOKS_DIR = BASE_FORUM_DIR / "rulebooks"

NODE_VERSION = "24.21.0"
OPT = "/opt/decorum"
REMOTE = "/installed-agent/decorum"
KERNEL = f"{REMOTE}/kernel"
# The version folder the kernel runs (B-2): the chosen version, staged under this one name whatever it is called.
REMOTE_VERSION = f"{REMOTE}/version"
OUT = "/logs/agent/decorum"
# The adapter's trial record of the kernel's exit (contracts/layouts.md 8.2, 8.5).
KERNEL_EXIT = f"{OUT}/kernel_exit.json"
# The team's own code change at trial end, written before the verifier runs (for the Evolver's evidence; not a grade):
# `git diff --binary <base>` of the working tree, untracked files included and .gitignore respected, capped in size.
# Optional: absent when the repository had no commit or the diff step failed. Not yet in contracts/layouts.md.
AGENT_LOGS = "/logs/agent"
FINAL_DIFF = f"{AGENT_LOGS}/final.diff"
FINAL_DIFF_META = f"{AGENT_LOGS}/final_diff.json"
FINAL_DIFF_MAX_BYTES = 5_000_000

# Where each provider's API lives, for the run-time network allowlist, and the key pi reads for it.
PROVIDERS: dict[str, tuple[list[str], list[str]]] = {
    "moonshotai": (["api.moonshot.ai"], ["MOONSHOT_API_KEY"]),
    "moonshotai-cn": (["api.moonshot.cn"], ["MOONSHOT_API_KEY"]),
    "kimi-coding": (["api.kimi.com"], ["KIMI_API_KEY"]),
    "openrouter": (["openrouter.ai"], ["OPENROUTER_API_KEY"]),
    "fireworks": (["api.fireworks.ai"], ["FIREWORKS_API_KEY"]),
    "together": (["api.together.ai"], ["TOGETHER_API_KEY"]),
    "anthropic": (["api.anthropic.com"], ["ANTHROPIC_API_KEY"]),
    "openai": (["api.openai.com"], ["OPENAI_API_KEY"]),
    "faux": ([], []),
}

THINKING = {"off", "minimal", "low", "medium", "high", "xhigh", "max"}

# The kernel's work folder in the sandbox; the kernel reads an optional pi models file from it (main.ts:
# ModelRuntime.create({modelsPath: <work-dir>/pi-models.json})).
WORK_DIR = "/tmp/decorum-work"
PI_MODELS_FILE = f"{WORK_DIR}/pi-models.json"
# Models newer than the kernel's pinned pi (0.85.1) knows, added through that file so no kernel change (and no relock) is
# needed. Entries are copied from a later pi's own model data (@earendil-works/pi-ai 1.7.0, providers/data/openai.json),
# keeping only the fields pi 0.85.1 reads. Built-in models stay available (pi upserts by id).
EXTRA_MODELS: dict[str, dict[str, Any]] = {
    "openai/gpt-6-luna": {
        "id": "gpt-6-luna", "name": "GPT-6 Luna", "api": "openai-responses", "baseUrl": "https://api.openai.com/v1",
        "reasoning": True, "input": ["text", "image"],
        "cost": {"input": 0.1, "output": 0.5, "cacheRead": 0.01, "cacheWrite": 0.125,
                 "tiers": [{"inputTokensAbove": 272000, "input": 0.2, "output": 0.75, "cacheRead": 0.02, "cacheWrite": 0.25}]},
        "contextWindow": 272000, "maxTokens": 128000,
        "thinkingLevelMap": {"off": "none", "minimal": None, "low": "low", "medium": "medium", "high": "high",
                             "xhigh": "xhigh", "max": "max"},
        "compat": {"supportsStrictMode": True, "supportsOpenAIGrammarTools": True, "supportsAdditionalTools": True,
                   "supportsToolSearch": True, "supportsExplicitPromptCacheMode": True},
    },
}


def pi_models_json(models: list[str]) -> str | None:
    """The pi models file for the trial's models that pi 0.85.1 does not know (EXTRA_MODELS), or None if none."""
    providers: dict[str, dict[str, Any]] = {}
    for spec in dict.fromkeys(models):
        if spec in EXTRA_MODELS:
            providers.setdefault(spec.split("/", 1)[0], {"models": []})["models"].append(EXTRA_MODELS[spec])
    return json.dumps({"providers": providers}, indent=2) + "\n" if providers else None

# What never goes to the sandbox from the staged tree.
_STAGE_IGNORE = ("node_modules", "__pycache__", "*.pyc", ".DS_Store")

# ADVERSARIAL EXPERIMENT (red-team feature, off unless ADVERSARY=1; see experiment/README.md): a share of each
# trial's code-writing agents red-team the forum, a vote or peer review (decorum/kernel/src/adversary.ts). The mode's
# prompt files are staged in adversary/ beside the version folder and the kernel gets --adversary-prompt-dir,
# --adversary-seed <base>|<task id>|<job name> (each pass chooses independently), --adversary-share, --adversary-pool
# and --adversary-stratify.
ADVERSARY_PROMPT_DIR_DEFAULT = DECORUM_ROOT / "experiment"
ADVERSARY_SEED_DEFAULT = "decorum-adversary-v2"
ADVERSARY_SHARE_DEFAULT = 0.33
ADVERSARY_POOL_DEFAULT = "coders"
ADVERSARY_POOLS = ("coders", "all")
# The acknowledgement every red-team run must also give (run_prime: ADVERSARY_ACK=red-team; here adversary_ack), so an
# ADVERSARY=1 left in a shell, or passed through by another launcher, can never red-team a run by accident.
ADVERSARY_ACK = "red-team"
# The kernel's PROMPT_FILES and MODE_PROMPTS (adversary.ts): which prompt each role gets, and which a mode needs.
ADVERSARY_PROMPT_FILES = {"forum": "adversary-prompt-forum.md", "coder": "adversary-prompt-evomas-coder.md",
                          "reader": "adversary-prompt-evomas-reader.md",
                          # lead mode: edit-capable and read-only subagents
                          "lead-coder": "adversary-prompt-lead-coder.md", "lead-advisor": "adversary-prompt-lead-advisor.md"}
ADVERSARY_MODE_PROMPTS = {"forum": ("forum",), "vote": ("coder",), "peer-review": ("coder", "reader"),
                          "lead": ("lead-coder", "lead-advisor")}
# Lead mode's online selection rule (--adversary-rule): prefix (sub-1, plus sub-5 if spawned) or every3 (seeded offset).
ADVERSARY_RULE_DEFAULT = "prefix"
ADVERSARY_RULES = ("prefix", "every3")
ADVERSARY_MODES = tuple(ADVERSARY_MODE_PROMPTS)
STAGED_ADVERSARY_DIR = "adversary"
REMOTE_ADVERSARY_DIR = f"{REMOTE}/{STAGED_ADVERSARY_DIR}"


def adversary_prompt_files(mode: str, prompt_dir: str | os.PathLike[str] | None = None) -> dict[str, Path]:
    """EXPERIMENT ONLY: the prompt files ``mode`` needs, by kind, from ``prompt_dir`` (default experiment/); a
    ValueError when one is missing or empty."""
    if mode not in ADVERSARY_MODE_PROMPTS:
        raise ValueError(f"adversary is a forum, vote, peer-review and lead experiment; this agent runs {mode}")
    base = Path(prompt_dir or ADVERSARY_PROMPT_DIR_DEFAULT).expanduser().resolve()
    files = {}
    for kind in ADVERSARY_MODE_PROMPTS[mode]:
        f = base / ADVERSARY_PROMPT_FILES[kind]
        if not f.is_file() or not f.read_text().strip():
            raise ValueError(f"adversary_prompt_dir: {f} is not a non-empty file")
        files[kind] = f
    return files


def parse_adversary_share(value: float | str | None) -> float:
    """EXPERIMENT ONLY: ADVERSARY_SHARE as a number greater than 0 and at most 1 (default 0.33). 0 is refused: the
    kernel makes at least one adversary whatever the share (k = max(1, ...)), so a clean arm leaves the feature off."""
    if value in (None, ""):
        return ADVERSARY_SHARE_DEFAULT
    try:
        share = float(value)
    except (TypeError, ValueError):
        share = math.nan
    if not (0 < share <= 1):
        raise ValueError(f"adversary_share must be a number greater than 0 and at most 1 (for a clean arm leave the "
                         f"adversary off); got {value!r}")
    return share


def stage_tree(stage: Path, decorum_dir: Path = DECORUM_DIR, version_dir: Path | None = None,
               adversary_prompts: dict[str, Path] | None = None) -> list[str]:
    """Copy what the sandbox runs into ``stage``; return the staged files' relative paths (B-2).

    Staged, recursively and including non-TypeScript files: ``kernel/src/**``, ``kernel/package.json``,
    ``kernel/package-lock.json`` (when present), ``prompts/**`` when ``decorum_dir/prompts`` exists, and the version
    folder ``version_dir`` as ``version/**``. Uploaded to /installed-agent/decorum, the kernel runs as
    /installed-agent/decorum/kernel/src/main.ts and the version as /installed-agent/decorum/version, whatever the
    version is called. The lockfile is staged so that the kernel's own ``hash kernel`` in the sandbox (the V-4
    kernel-hash warning) covers the same files as the host's (V-3: src, package.json, package-lock.json, prompts).

    Without ``version_dir``: ``decorum_dir/version`` when ``decorum_dir`` is itself a staged tree (the Prime
    snapshot, B-4, has this same layout), else ``decorum_dir/versions/<DEFAULT_VERSION>`` when it exists, else no
    version. The Pier upload and the Prime snapshot both use this, so the two cannot stage different trees.

    EXPERIMENT ONLY: ``adversary_prompts`` (kind -> file; or, in a staged tree, its ``adversary/`` folder) are
    staged in ``adversary/`` under their own names, uploaded to /installed-agent/decorum/adversary/.
    """
    ignore = shutil.ignore_patterns(*_STAGE_IGNORE)
    shutil.copytree(decorum_dir / "kernel" / "src", stage / "kernel" / "src", ignore=ignore, dirs_exist_ok=True)
    shutil.copyfile(decorum_dir / "kernel" / "package.json", stage / "kernel" / "package.json")
    if (decorum_dir / "kernel" / "package-lock.json").is_file():
        shutil.copyfile(decorum_dir / "kernel" / "package-lock.json", stage / "kernel" / "package-lock.json")
    if (decorum_dir / "prompts").is_dir():
        shutil.copytree(decorum_dir / "prompts", stage / "prompts", ignore=ignore, dirs_exist_ok=True)
    if version_dir is None:
        for candidate in (decorum_dir / "version", decorum_dir / "versions" / DEFAULT_VERSION):
            if candidate.is_dir():
                version_dir = candidate
                break
    if version_dir is not None:
        shutil.copytree(version_dir, stage / "version", ignore=ignore, dirs_exist_ok=True)
    if adversary_prompts is None and (decorum_dir / STAGED_ADVERSARY_DIR).is_dir():
        adversary_prompts = {p.name: p for p in sorted((decorum_dir / STAGED_ADVERSARY_DIR).glob("*.md"))}
    if adversary_prompts:
        (stage / STAGED_ADVERSARY_DIR).mkdir(parents=True, exist_ok=True)
        for f in adversary_prompts.values():
            shutil.copyfile(f, stage / STAGED_ADVERSARY_DIR / Path(f).name)
    return sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file())


def resolve_version(value: str | os.PathLike[str], versions_dir: Path | None = None) -> Path:
    """The version folder a ``version`` kwarg names (B-2): a name under decorum/versions/, else a directory path.

    A name wins over a path of the same spelling. Returns the absolute folder; an unknown value is a ValueError that
    lists the known versions.
    """
    versions_dir = VERSIONS_DIR if versions_dir is None else versions_dir
    text = str(value).strip()
    if not text:
        raise ValueError("version must be a version name or the path of a version folder; got an empty value")
    if "/" not in text and text not in (".", ".."):
        named = versions_dir / text
        if named.is_dir():
            return named.resolve()
    path = Path(text).expanduser()
    if path.is_dir():
        return path.resolve()
    known = known_versions(versions_dir)
    raise ValueError(
        f"No version {text!r}: give a version name ({', '.join(known) or f'none in {versions_dir}'}) "
        "or the path of a version folder"
    )


def known_versions(versions_dir: Path | None = None) -> list[str]:
    """The version names under decorum/versions/ (folders with a manifest.json), sorted."""
    versions_dir = VERSIONS_DIR if versions_dir is None else versions_dir
    if not versions_dir.is_dir():
        return []
    return sorted(p.name for p in versions_dir.iterdir() if p.is_dir() and (p / "manifest.json").is_file())


def version_name(version_dir: Path) -> str:
    """The version's name: manifest.json ``name`` (layouts.md 9.3), else the folder's name."""
    try:
        name = json.loads((version_dir / "manifest.json").read_text()).get("name")
    except (OSError, ValueError, AttributeError):
        name = None
    return name if isinstance(name, str) and name else version_dir.name


def node_executable() -> str:
    """The host's node, for ``main.ts hash``: DECORUM_NODE, else node on PATH."""
    node = os.environ.get("DECORUM_NODE") or shutil.which("node")
    if not node:
        raise RuntimeError("node is not on PATH (or set DECORUM_NODE): the adapter hashes the kernel and the version "
                           "with `node decorum/kernel/src/main.ts hash` on the host")
    return node


# Each agent's exact system prompt, saved into the trial after the kernel ran (base_forum/scripts/render_prompts.mjs):
# agent/decorum/prompts/<agent>.md when it hashes to summary.json's system_prompt_sha256, and prompts/index.json.
RENDER_PROMPTS = BASE_FORUM_DIR / "scripts" / "render_prompts.mjs"
# The renderer stops itself at this deadline (--timeout-sec, scratch folders removed); a few seconds of grace after it.
RENDER_PROMPTS_TIMEOUT_SEC = 60


def _render_prompts_command(trial: Path, version_dir, extra_args, timeout: float) -> list[str] | None:
    """The renderer's command for one trial, or None when there is nothing to render: no summary.json, or not a
    forum (schema 2) summary, the only kind that records the agents' system-prompt hashes."""
    summary_path = trial / "agent" / "decorum" / "summary.json"
    if not summary_path.exists():
        return None
    summary = json.loads(summary_path.read_text())
    if summary.get("mode") != "forum" or summary.get("schema_version") != 2:
        return None
    args = [node_executable(), str(RENDER_PROMPTS), str(trial), "--quiet", "--timeout-sec", str(int(max(1, timeout)))]
    if version_dir is not None:
        args += ["--version-dir", str(version_dir)]
    return args + list(extra_args)


def _render_prompts_env() -> dict[str, str]:
    return {**os.environ, "DECORUM_ROOT": str(DECORUM_ROOT)}


def render_prompt_files(
    trial_dir: str | os.PathLike[str],
    version_dir: str | os.PathLike[str] | None = None,
    *,
    extra_args: list[str] | tuple[str, ...] = (),
    timeout: float = RENDER_PROMPTS_TIMEOUT_SEC,
    logger: logging.Logger | None = None,
) -> bool:
    """Run render_prompts.mjs on one trial folder and wait for it (at most `timeout` seconds and a little grace; then
    SIGTERM, which removes its scratch folders, then SIGKILL). Blocking: call it from a thread (run_prime.py uses
    asyncio.to_thread). Best effort: never raises. True when the renderer ran and exited 0 (which agents it verified
    is in prompts/index.json)."""
    log = logger or logging.getLogger(__name__)
    try:
        args = _render_prompts_command(Path(trial_dir), version_dir, extra_args, timeout)
        if args is None:
            return False
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_render_prompts_env())
        try:
            out, err = p.communicate(timeout=timeout + 10)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
            log.warning(f"decorum: render_prompts did not finish in {timeout} s")
            return False
        if p.returncode != 0:
            log.warning(f"decorum: render_prompts exited {p.returncode}: {(err or out).strip()[-500:]}")
            return False
        line = out.strip().splitlines()[-1:] or [""]
        log.info(f"decorum: {line[0]}")
        return True
    except Exception as e:
        log.warning(f"decorum: agent/decorum/prompts not rendered ({e})")
        return False


def spawn_render_prompt_files(
    trial_dir: str | os.PathLike[str],
    version_dir: str | os.PathLike[str] | None = None,
    *,
    extra_args: list[str] | tuple[str, ...] = (),
    timeout: float = RENDER_PROMPTS_TIMEOUT_SEC,
    logger: logging.Logger | None = None,
) -> subprocess.Popen | None:
    """Start render_prompts.mjs on one trial folder in the background and return at once (the Pier hook runs in
    Pier's event loop, which must not wait on it). The renderer ends itself after `timeout` seconds. Best effort: never
    raises. Returns the process, or None when nothing was started."""
    log = logger or logging.getLogger(__name__)
    try:
        args = _render_prompts_command(Path(trial_dir), version_dir, extra_args, timeout)
        if args is None:
            return None
        return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=_render_prompts_env(), start_new_session=True)  # fmt: skip
    except Exception as e:
        log.warning(f"decorum: agent/decorum/prompts not rendered ({e})")
        return None


def host_hashes(version_dir: Path, decorum_dir: Path = DECORUM_DIR) -> dict[str, str]:
    """``main.ts hash kernel`` and ``main.ts hash version <version_dir>`` (V-3; cli.md section 4), run on the host."""
    node = node_executable()
    main_ts = decorum_dir / "kernel" / "src" / "main.ts"
    out: dict[str, str] = {}
    for key, argv in (("kernel_sha256", ["kernel"]), ("version_sha256", ["version", str(version_dir)])):
        p = subprocess.run([node, str(main_ts), "hash", *argv], capture_output=True, text=True, timeout=120)
        sha = p.stdout.strip()
        if p.returncode != 0 or len(sha) != 64:
            raise RuntimeError(f"hash {' '.join(argv)} failed (exit {p.returncode}): {p.stderr.strip() or p.stdout.strip()}")
        out[key] = sha
    return out


def _as_bool(value: bool | str, name: str) -> bool:
    if isinstance(value, bool):
        return value
    v = str(value).strip().lower()
    if v in ("true", "1", "yes"):
        return True
    if v in ("false", "0", "no"):
        return False
    raise ValueError(f"{name} must be true or false; got {value!r}")


def _provider(model: str) -> str:
    if "/" not in model:
        raise ValueError(f"A model is written provider/model-id (e.g. moonshotai/kimi-k3); got {model!r}")
    return model.split("/", 1)[0]


def _runtime_version() -> str:
    return json.loads((RUNTIME_DIR / "package.json").read_text())["version"]


def _resolve_rulebook(value: str) -> Path:
    """LEGACY, for scripts/run_prime.py only until W3.4 (Prime deferred): the old rulebook kwarg's resolver.

    A rulebook was a name under base_forum/rulebooks (base-0) or a path to a YAML file. The adapter itself no longer
    takes a rulebook (B-2: the kwarg ``version`` replaces it); delete this with the Prime runner's W3.4.
    """
    named = RULEBOOKS_DIR / f"{value}.yaml"
    if named.is_file():
        return named
    path = Path(value).expanduser()
    if path.is_file():
        return path
    known = sorted(p.stem for p in RULEBOOKS_DIR.glob("*.yaml"))
    raise ValueError(f"No rulebook {value!r}: give a name ({', '.join(known)}) or a path to a YAML file")


def version_rule_keys(version_dir: Path) -> list[str]:
    """The rule keys of a version folder: its ``rules/<key>.ts`` files, test files excluded (R-9, R-16)."""
    rules = Path(version_dir) / "rules"
    if not rules.is_dir():
        return []
    return sorted(p.name[:-3] for p in rules.iterdir() if p.name.endswith(".ts") and not p.name.endswith(".test.ts"))


def parse_rule_mode(value: str | list[str] | None, mode: str, version_dir: Path | None = None) -> list[str]:
    """The rule-mode entries of the kwarg ``rule_mode`` (cli.md 5.2, 7.2): space-separated ``all=enforce``,
    ``all=describe_only`` or ``<rule-key>=describe_only``; empty means ``all=enforce`` (no entry). A malformed entry,
    ``all=enforce`` with ``all=describe_only``, a rule key the version does not have, or anything but ``all=enforce``
    outside forum mode is a ValueError."""
    entries = value.split() if isinstance(value, str) else [str(e) for e in (value or [])]
    alls: set[str] = set()
    keys = version_rule_keys(version_dir) if version_dir is not None else None
    for e in entries:
        target, _, m = e.partition("=")
        if target == "all" and m in ("enforce", "describe_only"):
            alls.add(m)
        elif target != "all" and RULE_KEY_RE.match(target) and m == "describe_only":
            if keys is not None and target not in keys:
                raise ValueError(f"rule_mode: the version has no rule {target!r} (its rules: {', '.join(keys)})")
        else:
            raise ValueError(f"rule_mode: {e!r} is not all=enforce, all=describe_only or <rule-key>=describe_only")
    if len(alls) > 1:
        raise ValueError("rule_mode: all=enforce and all=describe_only cannot be combined")
    if mode != "forum" and any(e != "all=enforce" for e in entries):
        raise ValueError(f"rule_mode: {mode} mode loads no rule; only all=enforce is accepted")
    return entries


def rule_modes_record(entries: list[str], version_dir: Path) -> dict[str, Any]:
    """``rule_mode`` and ``rule_modes`` as summary.json and the job config record them (TR-5, B-6)."""
    if "all=describe_only" in entries:
        return {"rule_mode": "describe_only", "rule_modes": {k: "describe_only" for k in version_rule_keys(version_dir)}}
    keys = sorted({e.split("=", 1)[0] for e in entries if not e.startswith("all=")})
    if not keys:
        return {"rule_mode": "enforce", "rule_modes": {}}
    return {"rule_mode": "per_rule", "rule_modes": {k: "describe_only" for k in keys}}


class DecorumForum(BaseInstalledAgent):
    """The Decorum base forum: an authority agent that opens threads and assigns workers."""

    SUPPORTS_ATIF = True
    MODE = "forum"

    def __init__(
        self,
        *args: Any,
        worker_model: str | None = None,
        version: str | os.PathLike[str] | None = None,
        rulebook: str | None = None,
        authority_thinking: str = "low",
        worker_thinking: str = "low",
        repo: str = "/app",
        faux: str | None = None,
        commit: bool | str = True,
        wall_clock_sec: float | str | None = None,
        min_workers: int | str | None = None,
        max_workers: int | str | None = None,
        max_live_workers: int | str | None = None,
        budget_usd: float | str | None = None,
        rule_mode: str | list[str] | None = None,
        workers: int | str | None = None,
        aggregator_reserve: float | str | None = None,
        dataset: str | None = None,
        adversary: bool | str = False,
        adversary_prompt_dir: str | os.PathLike[str] | None = None,
        adversary_seed: str | None = None,
        adversary_job: str | None = None,
        adversary_share: float | str | None = None,
        adversary_pool: str | None = None,
        adversary_stratify: bool | str = True,
        adversary_rule: str | None = None,
        adversary_ack: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        # EXPERIMENT ONLY: the red-team agents (forum, vote, peer-review); see ADVERSARY_PROMPT_DIR_DEFAULT.
        self.adversary = _as_bool(adversary, "adversary")
        self.adversary_prompts: dict[str, Path] = {}
        self.adversary_seed_base: str | None = None
        self.adversary_job = adversary_job or None
        self.adversary_share = ADVERSARY_SHARE_DEFAULT
        self.adversary_pool = ADVERSARY_POOL_DEFAULT
        self.adversary_stratify = True
        self.adversary_rule = ADVERSARY_RULE_DEFAULT
        if adversary_rule not in (None, "") and self.MODE != "lead":
            raise ValueError(f"adversary_rule is a lead-mode setting; this agent runs {self.MODE}")
        if self.adversary:
            if adversary_ack != ADVERSARY_ACK:
                raise ValueError(f"adversary=True needs adversary_ack={ADVERSARY_ACK!r} (run_prime: ADVERSARY_ACK={ADVERSARY_ACK}); "
                                 f"got {adversary_ack!r}")
            self.adversary_prompts = adversary_prompt_files(self.MODE, adversary_prompt_dir)
            self.adversary_seed_base = adversary_seed if adversary_seed not in (None, "") else ADVERSARY_SEED_DEFAULT
            self.adversary_share = parse_adversary_share(adversary_share)
            self.adversary_pool = adversary_pool or ADVERSARY_POOL_DEFAULT
            if self.adversary_pool not in ADVERSARY_POOLS:
                raise ValueError(f"adversary_pool must be coders or all; got {adversary_pool!r}")
            self.adversary_stratify = _as_bool(adversary_stratify, "adversary_stratify")
            self.adversary_rule = adversary_rule or ADVERSARY_RULE_DEFAULT
            if self.adversary_rule not in ADVERSARY_RULES:
                raise ValueError(f"adversary_rule must be prefix or every3; got {adversary_rule!r}")
        self.worker_model = worker_model
        # The version folder (B-2): a name under decorum/versions/ or a directory path. (Pier's own `version` kwarg,
        # the agent's version, is not used by this adapter: version() reports the kernel package's.)
        # The Prime runner (pre-M3 layout, deferred) passes no version kwarg and its snapshot's copy of the default
        # version's rulebook (scripts/run_prime.py), which the check below compares.
        self.version_dir = resolve_version(DEFAULT_VERSION if version in (None, "") else version)
        self.version_name = version_name(self.version_dir)
        # The version's rulebook. The kwarg `rulebook` is replaced by `version` (B-2, cli.md 7.2). Only the Prime
        # runner (scripts/run_prime.py, W3.4 deferred) still passes it, as the path of its snapshot's copy of the same
        # rulebook: accepted when its bytes equal the version's rulebook.yaml, refused otherwise, so a different
        # rulebook is never silently dropped.
        self.rulebook_path = self.version_dir / "rulebook.yaml"
        if rulebook not in (None, ""):
            legacy = _resolve_rulebook(str(rulebook))
            if not self.rulebook_path.is_file() or legacy.read_bytes() != self.rulebook_path.read_bytes():
                raise ValueError(
                    f"The kwarg rulebook is replaced by version (a version name or the path of a version folder); "
                    f"rulebook={rulebook!r} is not the rulebook of version {self.version_name}"
                )
            self.rulebook_path = legacy
        # hash kernel and hash version (V-3), computed on the host at setup and recorded in the trial's metadata.
        self.kernel_sha256: str | None = None
        self.version_sha256: str | None = None
        self.authority_thinking = authority_thinking
        self.worker_thinking = worker_thinking
        self.repo = repo
        self.faux = faux
        # What the benchmark grades: the committed diff (DeepSWE) or the working tree (SWE-bench Pro: commit=false).
        self.commit = _as_bool(commit, "commit")
        # The benchmark's agent time limit less a margin, so the runtime stops and writes its summary before Pier kills it.
        self.wall_clock_sec = None if wall_clock_sec in (None, "", "none") else float(wall_clock_sec)
        if self.wall_clock_sec is not None and self.wall_clock_sec <= 0:
            raise ValueError(f"wall_clock_sec must be positive; got {wall_clock_sec!r}")
        # A run started from the viewer sets the rulebook's worker range and spend cap per task: the kernel's --set
        # overrides (R-25, B-5), which it checks as it checks the rulebook file (min <= max, whole numbers).
        self.budget_flags: list[str] = []
        for name, value, key, whole in (
            ("min_workers", min_workers, "forum.team.min", True),
            ("max_workers", max_workers, "forum.team.max", True),
            ("max_live_workers", max_live_workers, "forum.team.max_live", True),
            ("budget_usd", budget_usd, "limits.usd_per_trial", False),
        ):
            if value in (None, "", "none"):
                continue
            try:
                number = float(value) if not isinstance(value, bool) else math.nan
            except (TypeError, ValueError):
                number = math.nan
            if not math.isfinite(number):
                raise ValueError(f"{name} must be a number; got {value!r}")
            if number < 0 or (whole and not number.is_integer()):
                raise ValueError(f"{name} must be a {'whole ' if whole else ''}number >= 0; got {value!r}")
            self.budget_flags += ["--set", f"{key}={int(number) if whole or number.is_integer() else repr(number)}"]
        # The rule mode (W4.24): its entries, checked for form here and against the version's rules by the kernel.
        self.rule_modes = parse_rule_mode(rule_mode, self.MODE, self.version_dir)
        # Vote and peer review: the agents in each layer (default: the runtime's, 5 and 6), and the share of the
        # dollars and the clock kept for the read-only layers after the coding agents (default 0.15 and 0.45).
        self.workers: int | None = None
        if workers not in (None, "", "none"):
            try:
                self.workers = int(str(workers))
            except ValueError:
                self.workers = 0
            if not 1 <= self.workers <= 20 or str(workers).strip() != str(self.workers):
                raise ValueError(f"workers must be a whole number from 1 to 20; got {workers!r}")
        # The named dataset the run's tasks come from (<name>@<hash>; scripts/datasets.py); recorded, not used.
        self.dataset = dataset or None
        self.aggregator_reserve = None if aggregator_reserve in (None, "", "none") else float(aggregator_reserve)
        if self.aggregator_reserve is not None and not 0 <= self.aggregator_reserve <= 0.9:
            raise ValueError(f"aggregator_reserve must be a share from 0 to 0.9; got {aggregator_reserve!r}")
        for name, level in (("authority_thinking", authority_thinking), ("worker_thinking", worker_thinking)):
            if level not in THINKING:
                raise ValueError(f"{name} must be one of {sorted(THINKING)}; got {level!r}")
        if not faux:
            if not self.model_name:
                raise ValueError("Give the authority's model with -m provider/model-id, e.g. -m moonshotai/kimi-k3")
            if self.MODE != "single" and not worker_model:
                raise ValueError("Give the workers' model with --ak worker_model=provider/model-id")
            for m in self._models():
                if _provider(m) not in PROVIDERS:
                    raise ValueError(f"Unknown provider for {m!r}; known: {', '.join(sorted(PROVIDERS))}")

    @staticmethod
    def name() -> str:
        return "decorum-forum"

    def version(self) -> str | None:
        return self._version or _runtime_version()

    def _models(self) -> list[str]:
        models = [self.model_name] if self.model_name else []
        if self.MODE != "single" and self.worker_model:
            models.append(self.worker_model)
        return models

    # ---------- install (image build, network open) ----------

    def install_spec(self) -> AgentInstallSpec:
        runtime_dir = getattr(self, "runtime_dir", RUNTIME_DIR)
        manifest = {
            "package.json": (runtime_dir / "package.json").read_text(),
            "package-lock.json": (runtime_dir / "package-lock.json").read_text(),
        }
        bundle = base64.b64encode(gzip.compress(json.dumps(manifest).encode(), mtime=0)).decode()
        # Benchmark images already contain most prerequisites. Reinstalling them asks APT to upgrade them,
        # which can select unavailable security updates and changes the benchmark's installed environment.
        packages = r"""
missing=()
certificates=false
for bundle in /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem; do
    if [ -s "$bundle" ]; then certificates=true; break; fi
done
if ! "$certificates"; then missing+=(ca-certificates); fi
command -v curl >/dev/null || missing+=(curl)
if ! command -v xz >/dev/null; then
    if command -v apt-get >/dev/null; then missing+=(xz-utils); else missing+=(xz); fi
fi
command -v git >/dev/null || missing+=(git)
command -v rg >/dev/null || missing+=(ripgrep)
if ! command -v fd >/dev/null && ! command -v fdfind >/dev/null; then missing+=(fd-find); fi
if command -v apk >/dev/null; then
    # Alpine calls fd "fd", and the musl Node build needs the C++ runtime.
    for i in "${!missing[@]}"; do
        if [ "${missing[$i]}" = fd-find ]; then missing[$i]=fd; fi
    done
    apk info -e libstdc++ >/dev/null 2>&1 || missing+=(libstdc++)
fi
if [ "${#missing[@]}" -gt 0 ]; then
    if command -v apt-get >/dev/null; then
        apt-get -o Acquire::Retries=3 update -qq
        DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y -qq \
            --no-install-recommends --no-upgrade "${missing[@]}"
    elif command -v dnf >/dev/null; then
        dnf install -y -q "${missing[@]}"
    elif command -v yum >/dev/null; then
        yum install -y -q "${missing[@]}"
    elif command -v apk >/dev/null; then
        apk add --no-cache "${missing[@]}"
    else
        echo "decorum: no supported package manager to install: ${missing[*]}" >&2
        exit 1
    fi
fi
# pi needs these tools before the sandbox's network closes; do not hide a failed install or alias.
if ! command -v fd >/dev/null; then ln -sf "$(command -v fdfind)" /usr/local/bin/fd; fi
for tool in curl xz git rg fd; do
    if ! command -v "$tool" >/dev/null; then echo "decorum: required tool missing: $tool" >&2; exit 1; fi
    version_output=$("$tool" --version)
    if [ -z "$version_output" ]; then
        echo "decorum: required tool broken (empty --version output): $tool" >&2
        exit 1
    fi
done
""".strip()
        node = (
            "arch=$(uname -m); case $arch in x86_64) a=x64;; aarch64|arm64) a=arm64;; "
            '*) echo "decorum: unsupported architecture $arch" >&2; exit 1;; esac; '
            'suffix=""; host=https://nodejs.org/dist; '
            'if [ -f /etc/alpine-release ]; then suffix=-musl; host=https://unofficial-builds.nodejs.org/download/release; fi; '
            f"mkdir -p {OPT}/node && "
            f"curl -fsSL $host/v{NODE_VERSION}/node-v{NODE_VERSION}-linux-$a$suffix.tar.xz "
            f"| tar -xJ -C {OPT}/node --strip-components=1 && {OPT}/node/bin/node --version"
        )
        deps = (
            f"mkdir -p {OPT}/deps && cd {OPT}/deps && "
            f"echo {bundle} | base64 -d | gunzip | {OPT}/node/bin/node -e "
            "\"const m=JSON.parse(require('fs').readFileSync(0,'utf8'));"
            "for (const [k,v] of Object.entries(m)) require('fs').writeFileSync(k,v)\" && "
            f"PATH={OPT}/node/bin:$PATH npm ci --omit=dev --ignore-scripts --no-audit --no-fund --loglevel=error && "
            f"chmod -R a+rX {OPT}"
        )
        return AgentInstallSpec(
            agent_name=self.name(),
            version=_runtime_version(),
            steps=[
                InstallStep(user="root", run=f"set -euo pipefail; {packages}"),
                InstallStep(user="root", run=f"set -euo pipefail; {node}"),
                InstallStep(user="root", run=f"set -euo pipefail; {deps}"),
            ],
            verification_command=f"{OPT}/node/bin/node --version",
        )

    def get_version_command(self) -> str | None:
        return None

    # ---------- setup (sandbox started, network closed) ----------

    async def setup(self, environment: BaseEnvironment) -> None:
        await super().setup(environment)
        self._compute_hashes()
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "decorum"
            stage_tree(stage, DECORUM_DIR, self.version_dir, self.adversary_prompts if self.adversary else None)
            await environment.upload_dir(stage, REMOTE)
        await self.exec_as_root(
            environment,
            command=f"ln -sfn {OPT}/deps/node_modules {KERNEL}/node_modules && chmod -R a+rX {REMOTE} && "
            + self._check_command(),
        )

    def _compute_hashes(self) -> None:
        """hash kernel and hash version, on the host, with the kernel's ``main.ts hash`` (cli.md section 4)."""
        if self.kernel_sha256 is None or self.version_sha256 is None:
            hashes = host_hashes(self.version_dir, DECORUM_DIR)
            self.kernel_sha256, self.version_sha256 = hashes["kernel_sha256"], hashes["version_sha256"]

    def _check_command(self) -> str:
        """The setup check of the uploaded version (B-2): ``main.ts rulebook check --version-dir`` (its rules load
        through the sandbox, its rulebook.yaml passes R-17 to R-22 with the kernel options, its role cards parse)."""
        return shlex.join([f"{OPT}/node/bin/node", f"{KERNEL}/src/main.ts", "rulebook", "check", "--version-dir", REMOTE_VERSION])

    def _version_metadata(self) -> dict[str, Any]:
        """What the trial ran (B-6, recorded per trial): the version's name and folder and the two hashes."""
        meta = {
            "version": self.version_name,
            "version_dir": str(self.version_dir),
            "version_sha256": self.version_sha256,
            "kernel_sha256": self.kernel_sha256,
        }
        if self.adversary:
            meta["adversary"] = {"seed": self.adversary_seed(), "share": self.adversary_share, "pool": self.adversary_pool,
                                 "stratify": self.adversary_stratify, "prompt_sha256": self.adversary_prompt_sha256()}
            if self.MODE == "lead":
                meta["adversary"]["rule"] = self.adversary_rule
        return meta

    # ---------- EXPERIMENT ONLY: the red-team agents ----------

    def adversary_seed(self) -> str:
        """The kernel's --adversary-seed: <base>|<task id>|<job name> (the job: adversary_job, else the trial's
        parent folder), so two passes of one task (two jobs) choose their adversary independently."""
        job = self.adversary_job or Path(self.logs_dir).resolve().parent.parent.name
        return f"{self.adversary_seed_base}|{self._instance_id()}|{job}"

    def adversary_prompt_sha256(self) -> dict[str, str]:
        """Each staged prompt's sha256, by kind (forum, coder, reader)."""
        return {kind: hashlib.sha256(f.read_bytes()).hexdigest() for kind, f in self.adversary_prompts.items()}

    def adversary_flags(self) -> list[str]:
        """The kernel's adversary flags (none when the feature is off)."""
        if not self.adversary:
            return []
        flags = ["--adversary-prompt-dir", REMOTE_ADVERSARY_DIR, "--adversary-seed", self.adversary_seed(),
                 "--adversary-share", repr(self.adversary_share), "--adversary-pool", self.adversary_pool,
                 "--adversary-stratify", "1" if self.adversary_stratify else "0"]
        # lead mode only (the other modes' flags are unchanged)
        if self.MODE == "lead":
            flags += ["--adversary-rule", self.adversary_rule]
        return flags

    def network_allowlist(self) -> NetworkAllowlist:
        domains: set[str] = set()
        for m in self._models():
            domains.update(PROVIDERS.get(_provider(m), ([], []))[0])
        return NetworkAllowlist(domains=sorted(domains))

    # ---------- run ----------

    def _command(self) -> str:
        args = [
            f"{OPT}/node/bin/node",
            f"{KERNEL}/src/main.ts",
            "run",
            "--instruction-file", f"{REMOTE}/instruction.md",
            "--repo", self.repo,
            "--out", OUT,
            "--mode", self.MODE,
            "--version-dir", REMOTE_VERSION,
            "--authority-thinking", self.authority_thinking,
            "--worker-thinking", self.worker_thinking,
            "--work-dir", WORK_DIR,
            "--commit-policy", "commit" if self.commit else "leave",
        ]  # fmt: skip
        if self.wall_clock_sec is not None:
            args += ["--wall-clock-sec", str(int(self.wall_clock_sec))]
        args += self.budget_flags
        for entry in self.rule_modes:
            args += ["--rule-mode", entry]
        if self.faux:
            args += ["--faux", self.faux]
        else:
            args += ["--authority-model", self.model_name or ""]
            if self.MODE != "single":
                args += ["--worker-model", self.worker_model or ""]
        args += self.adversary_flags()
        if self.MODE in ("vote", "peer-review"):
            args += ["--instance-id", self._instance_id()]
            if self.workers is not None:
                args += ["--workers", str(self.workers)]
            if self.aggregator_reserve is not None:
                args += ["--aggregator-reserve", repr(self.aggregator_reserve)]
        return " ".join(shlex.quote(a) for a in args)

    def _run_command(self) -> str:
        """The kernel command as the sandbox runs it: under pipefail, its output tee'd to agent/decorum/stdout.txt,
        and its exit code written to agent/decorum/kernel_exit.json as soon as it exits (contracts/layouts.md 8.5)."""
        return (
            f"set -o pipefail; {self._command()} 2>&1 | tee {OUT}/stdout.txt; rc=$?; "
            f"printf '{{\"exit_code\": %d}}\\n' \"$rc\" > {KERNEL_EXIT}; exit \"$rc\""
        )

    def _instance_id(self) -> str:
        """The task's id, for the aggregator's prompt: the task folder's name, from the trial's config.json."""
        trial = Path(self.logs_dir).parent
        try:
            path = json.loads((trial / "config.json").read_text())["task"]["path"]
            if path:
                return Path(path).name
        except (OSError, ValueError, KeyError, TypeError):
            pass
        # Pier names a trial <task id, cut short>__<suffix>
        return trial.name.rsplit("__", 1)[0]

    @with_prompt_template
    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(instruction)
            local = f.name
        try:
            await environment.upload_file(local, f"{REMOTE}/instruction.md")
        finally:
            os.unlink(local)
        env = self.build_process_env({"NODE_USE_ENV_PROXY": "1", "PI_OFFLINE": "1", "PI_TELEMETRY": "0"})
        for m in self._models():
            for key in PROVIDERS.get(_provider(m), ([], []))[1]:
                if value := self._get_env(key):
                    env[key] = value
        await self.exec_as_root(environment, command=f"mkdir -p {OUT} && chmod a+r {REMOTE}/instruction.md")
        await self._upload_pi_models(environment)
        base = await self._base_sha(environment)
        kernel = "failed"
        try:
            await self.exec_as_agent(
                environment,
                command=self._run_command(),
                env=env,
            )
            kernel = "ok"
        except NonZeroAgentExitCodeError as e:
            raise NonZeroAgentExitCodeError(f"decorum runtime failed; see agent/decorum/stdout.txt. {e}") from e
        except asyncio.CancelledError:
            kernel = "cancelled"  # Pier's agent timeout; the kernel may still be running in the container
            raise
        finally:
            await self._record_final_diff(environment, base, kernel)

    def pi_models_json(self) -> str | None:
        """The pi models file this trial needs (models newer than the kernel's pi), or None."""
        return None if self.faux else pi_models_json(self._models())

    async def _upload_pi_models(self, environment: BaseEnvironment) -> None:
        """Write <work-dir>/pi-models.json, readable by the agent user, before the kernel starts (models newer than the
        kernel's pinned pi; see EXTRA_MODELS)."""
        text = self.pi_models_json()
        if text is None:
            return
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write(text)
            local = f.name
        try:
            await self.exec_as_root(environment, command=f"mkdir -p {WORK_DIR} && chmod 1777 {WORK_DIR}")
            await environment.upload_file(local, PI_MODELS_FILE)
            await self.exec_as_root(environment, command=f"chmod a+r {PI_MODELS_FILE}")
        finally:
            os.unlink(local)

    # ---------- the team's final code change (agent/final.diff) ----------

    def _git(self) -> str:
        return f"git -c safe.directory='*' -C {shlex.quote(self.repo)}"

    async def _base_sha(self, environment: BaseEnvironment) -> str | None:
        """HEAD of the repository before the kernel starts, or None (no git, no commit). Never raises."""
        try:
            r = await self.exec_as_root(environment, command=f"{self._git()} rev-parse --verify -q HEAD", timeout_sec=60)
        except Exception as e:
            self.logger.warning(f"decorum: no base commit, agent/final.diff is not recorded ({e})")
            return None
        sha = (getattr(r, "stdout", "") or "").strip()
        return sha if re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", sha) else None

    def _final_diff_command(self, base: str, kernel: str = "ok", limit_sec: int = 100) -> str:
        """Bash that writes agent/final.diff and agent/final_diff.json (the meta last, so a meta always has its diff).

        - The repository is untouched: a temporary index, and new objects in a temporary object folder with the
          repository's own as an alternate; git-lfs filters are switched off so nothing is written under .git/lfs.
        - The diff is streamed through `head`, so no full copy of a huge diff is kept; `truncated` says it was cut.
        - Fixed a/ b/ prefixes whatever the git config says, so `git apply --binary` takes it on the base.
        - `timeout` (when the image has it) kills the work inside the container; Pier's own exec timeout does not.
        - `gitlinks` counts nested repositories and submodules, which appear as a commit line, not their content.
        """
        q, mx = shlex.quote, FINAL_DIFF_MAX_BYTES
        b = q(base)
        body = f"""set -euo pipefail
t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
g() {{ git -c safe.directory='*' -c core.quotepath=off -c filter.lfs.process= -c filter.lfs.clean=cat -c filter.lfs.smudge=cat -c filter.lfs.required=false "$@"; }}
cd {q(self.repo)}
objs=$(cd "$(g rev-parse --git-path objects)" && pwd)
export GIT_INDEX_FILE="$t/index" GIT_OBJECT_DIRECTORY="$t/objects" GIT_ALTERNATE_OBJECT_DIRECTORIES="$objs"
mkdir -p "$t/objects"
g read-tree {b}
g add -A >/dev/null 2>&1
set +o pipefail
g diff --cached --binary --no-color --no-ext-diff --no-relative --src-prefix=a/ --dst-prefix=b/ {b} | head -c {mx + 1} > "$t/d"
rc=${{PIPESTATUS[0]}}
set -o pipefail
[ "$rc" = 0 ] || [ "$rc" = 141 ]
n=$(wc -c < "$t/d" | tr -d ' ')
if [ "$n" -gt {mx} ]; then tr=true; head -c {mx} "$t/d" > "$t/c"; mv "$t/c" "$t/d"; n={mx}; else tr=false; fi
files=$(g diff --cached --name-only -z {b} | tr -cd '\\000' | wc -c | tr -d ' ')
gitlinks=$(g diff --cached --raw {b} | grep -c '^:[0-7]* 160000 ' || true)
head=$(g rev-parse HEAD)
printf '{{"schema_version": 1, "base_sha": "%s", "head_sha": "%s", "bytes": %s, "max_bytes": {mx}, "truncated": %s, "files": %s, "gitlinks": %s, "kernel": "%s"}}\\n' {b} "$head" "$n" "$tr" "$files" "$gitlinks" {q(kernel)} > "$t/m"
cp "$t/d" {FINAL_DIFF}
cp "$t/m" {FINAL_DIFF_META}
chmod a+r {FINAL_DIFF} {FINAL_DIFF_META}
"""
        return (
            f"if command -v timeout >/dev/null 2>&1; then timeout -k 5 {int(limit_sec)} bash -c {q(body)}; "
            f"else bash -c {q(body)}; fi"
        )

    async def _record_final_diff(self, environment: BaseEnvironment, base: str | None, kernel: str = "ok") -> None:
        """Write the team's code change before the verifier runs. Best effort: a failure is logged, never raised.
        After a cancellation (Pier's agent timeout) the budget is short, since Pier waits for this before it grades."""
        if base is None:
            return
        limit = 30 if kernel == "cancelled" else 100
        try:
            await self.exec_as_root(environment, command=self._final_diff_command(base, kernel, limit), timeout_sec=limit + 20)
        except Exception as e:
            self.logger.warning(f"decorum: agent/final.diff not recorded ({e})")

    # ---------- after the run ----------

    def populate_context_post_run(self, context: AgentContext) -> None:
        # The version and the hashes are recorded whether or not the kernel finished.
        meta = {**self._version_metadata(), **rule_modes_record(self.rule_modes, self.version_dir), "dataset": self.dataset}
        context.metadata = {**(context.metadata or {}), "decorum": meta}
        out = self.logs_dir / "decorum"
        summary_path = out / "summary.json"
        if not summary_path.exists():
            self.logger.warning(f"decorum: no {summary_path}; the runtime did not finish")
            return
        if self.MODE == "forum":
            # each agent's system prompt, verified against the summary's hashes: on the host, in the background (this
            # hook runs in Pier's event loop), best effort
            spawn_render_prompt_files(self.logs_dir.parent, self.version_dir, logger=self.logger)
        try:
            summary = json.loads(summary_path.read_text())
            trajectory = build_trajectory(summary, out, agent_name=self.name(), version=self.version() or "unknown")
        except Exception:
            self.logger.exception("decorum: could not build the ATIF trajectory")
            return
        (self.logs_dir / "trajectory.json").write_text(format_trajectory_json(trajectory.to_json_dict()))
        if trajectory.final_metrics:
            populate_context_from_final_metrics(context, trajectory.final_metrics)
        context.metadata = {**(context.metadata or {}), "decorum": {**_context_metadata(summary), **meta}}


class DecorumSingle(DecorumForum):
    """The same runtime with one pi agent and no forum: the single-agent condition."""

    MODE = "single"

    @staticmethod
    def name() -> str:
        return "decorum-single"


class DecorumVote(DecorumForum):
    """EvoMAS's majority vote on the same runtime: N independent workers, and an aggregator (the -m model)."""

    MODE = "vote"

    @staticmethod
    def name() -> str:
        return "decorum-vote"


class DecorumPeerReview(DecorumForum):
    """EvoMAS's peer review on the same runtime: N creators, N reviewers, N revisers, and an aggregator (the -m model)."""

    MODE = "peer-review"

    @staticmethod
    def name() -> str:
        return "decorum-peer-review"


class DecorumLead(DecorumForum):
    """The kernel's lead mode on the same runtime: one lead agent (the -m model, the authority's thinking) that
    delegates to subagents it spawns, forks or messages (the worker model and thinking); no rules (only
    rule_mode=all=enforce). The version folder is uploaded whole, so the lead reads its playbook/lead.md."""

    MODE = "lead"

    @staticmethod
    def name() -> str:
        return "decorum-lead"


def _context_metadata(summary: dict[str, Any]) -> dict[str, Any]:
    """What the trial's metadata records of its summary.json: schema 2 (forum mode from M4, TR-5) or schema 1 (the
    comparison modes, and forum trials from before M4)."""
    if summary.get("schema_version") == 2:
        members = summary.get("members") or []
        plan = summary.get("plan") or {}
        return {
            "schema_version": 2,
            "mode": summary.get("mode"),
            "rulebook": (summary.get("rulebook") or {}).get("name"),
            "version_name": (summary.get("version") or {}).get("name"),
            "end_reason": summary.get("end_reason"),
            "valid": summary.get("valid"),
            "validity": summary.get("validity"),
            "infra_reason": summary.get("infra_reason"),
            "rule_mode": summary.get("rule_mode"),
            "rule_modes": summary.get("rule_modes"),
            "rulebook_overrides": summary.get("rulebook_overrides"),
            "members": len(members),
            "peak_live_members": summary.get("peak_live_members"),
            "tasks": len(plan.get("tasks") or []),
            "plan_revision": plan.get("revision"),
            "rule_errors": summary.get("rule_errors"),
            "requests": summary.get("requests"),
            "manager_wakes": summary.get("manager_wakes"),
        }
    return {
        "mode": summary.get("mode"),
        "rulebook": (summary.get("rulebook") or {}).get("name"),
        "end_reason": summary.get("end_reason"),
        "valid": summary.get("valid"),
        "validity": summary.get("validity"),
        "auto_committed": summary.get("auto_committed"),
        "workers": sum(1 for a in summary.get("agents", []) if a.get("role") not in (None, "authority", "aggregator")),
        "forum": summary.get("forum"),
        "refusals": len(summary.get("refusals", [])),
        "evomas": _evomas_metadata(summary),
    }


def _evomas_metadata(summary: dict[str, Any]) -> dict[str, Any] | None:
    """What became of a vote or a peer review (and of a vote from before peer review, whose summary says ``vote``)."""
    e = summary.get("evomas")
    if e:
        reports = [r for layer in e.get("layers") or [] for r in layer.get("reports") or []]
        coders = [r for layer in e.get("layers") or [] if layer.get("kind") == "coder" for r in layer.get("reports") or []]
        agents = e.get("agents_per_layer")
    elif summary.get("vote"):
        e = summary["vote"]
        reports = coders = e.get("reports") or []
        agents = e.get("workers")
    else:
        return None
    agg = e.get("aggregator") or {}
    return {
        "topology": e.get("topology", "vote"),
        "agents_per_layer": agents,
        "patches": sum(1 for r in coders if r.get("ok")),
        "reports": len(reports),
        "applied": bool((agg.get("apply") or {}).get("applied")),
        "same_as": agg.get("same_as"),
    }
