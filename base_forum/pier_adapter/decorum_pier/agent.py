"""Pier agents for the Decorum base forum.

``DecorumForum`` runs one trial of the base forum inside a Pier task sandbox: the authority agent and its
workers (pi sessions in one Node process, the kernel ``decorum/kernel``) work in the task checkout, the rulebook is
enforced at every tool call, and the trial's trace lands in ``/logs/agent/decorum``. ``DecorumSingle`` runs
the same runtime with one agent and no forum, the single-agent condition the forum is compared with.
``DecorumVote`` and ``DecorumPeerReview`` run two of EvoMAS's systems on the same runtime: N coding agents solve the
task apart, each in its own worktree; in peer review N reviewers and then N revisers read every earlier report; and an
aggregator (the -m model) writes the final patch.

    pier run -p deep-swe/tasks --agent-import-path decorum_pier:DecorumForum \\
        -m moonshotai/kimi-k3 --ak worker_model=moonshotai/kimi-k2.7-code --ak rulebook=base-0
    pier run -p ... --agent-import-path decorum_pier:DecorumVote \\
        -m moonshotai/kimi-k2.7-code --ak worker_model=moonshotai/kimi-k2.7-code --ak workers=5
    pier run -p ... --agent-import-path decorum_pier:DecorumPeerReview \\
        -m moonshotai/kimi-k2.7-code --ak worker_model=moonshotai/kimi-k2.7-code --ak workers=6

Build-time install (network open): Node and the runtime's npm dependencies, pinned by the kernel's
package-lock.json. Setup (network closed): the kernel's source tree, the version folder and the rulebook are uploaded
(``stage_tree``). Run: only the model providers' API hosts are reachable, through Pier's egress proxy.
"""

from __future__ import annotations

import base64
import gzip
import json
import math
import os
import shlex
import shutil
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
BASE_FORUM_DIR = Path(os.environ.get("DECORUM_BASE_FORUM_DIR", DECORUM_ROOT / "base_forum"))
RULEBOOKS_DIR = BASE_FORUM_DIR / "rulebooks"
# The version folder the kernel loads from a fixed path until M3 (decorum/versions/v000-base0); uploaded when present.
BASE_VERSION = "v000-base0"

NODE_VERSION = "24.21.0"
OPT = "/opt/decorum"
REMOTE = "/installed-agent/decorum"
KERNEL = f"{REMOTE}/kernel"
OUT = "/logs/agent/decorum"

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

# What never goes to the sandbox from the staged tree.
_STAGE_IGNORE = ("node_modules", "__pycache__", "*.pyc", ".DS_Store")


def stage_tree(stage: Path, decorum_dir: Path = DECORUM_DIR) -> list[str]:
    """Copy what the sandbox runs into ``stage``, mirroring ``decorum/``; return the staged files' relative paths.

    Staged, recursively and including non-TypeScript files: ``kernel/src/**``, ``kernel/package.json`` and, when it
    exists, ``versions/v000-base0/**``. Uploaded to /installed-agent/decorum, the kernel runs as
    /installed-agent/decorum/kernel/src/main.ts and finds the version folder at kernel/../versions/v000-base0.
    The Pier upload and the Prime snapshot both use this, so the two cannot stage different trees.
    """
    ignore = shutil.ignore_patterns(*_STAGE_IGNORE)
    shutil.copytree(decorum_dir / "kernel" / "src", stage / "kernel" / "src", ignore=ignore, dirs_exist_ok=True)
    shutil.copyfile(decorum_dir / "kernel" / "package.json", stage / "kernel" / "package.json")
    version = decorum_dir / "versions" / BASE_VERSION
    if version.is_dir():
        shutil.copytree(version, stage / "versions" / BASE_VERSION, ignore=ignore, dirs_exist_ok=True)
    return sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file())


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
    """A rulebook is a name under base_forum/rulebooks (base-0) or a path to a YAML file."""
    named = RULEBOOKS_DIR / f"{value}.yaml"
    if named.is_file():
        return named
    path = Path(value).expanduser()
    if path.is_file():
        return path
    known = sorted(p.stem for p in RULEBOOKS_DIR.glob("*.yaml"))
    raise ValueError(f"No rulebook {value!r}: give a name ({', '.join(known)}) or a path to a YAML file")


class DecorumForum(BaseInstalledAgent):
    """The Decorum base forum: an authority agent that opens threads and assigns workers."""

    SUPPORTS_ATIF = True
    MODE = "forum"

    def __init__(
        self,
        *args: Any,
        worker_model: str | None = None,
        rulebook: str = "base-0",
        authority_thinking: str = "high",
        worker_thinking: str = "high",
        repo: str = "/app",
        faux: str | None = None,
        commit: bool | str = True,
        wall_clock_sec: float | str | None = None,
        min_workers: int | str | None = None,
        max_workers: int | str | None = None,
        max_live_workers: int | str | None = None,
        budget_usd: float | str | None = None,
        workers: int | str | None = None,
        aggregator_reserve: float | str | None = None,
        dataset: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.worker_model = worker_model
        self.rulebook_path = _resolve_rulebook(rulebook)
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
        # A run started from the viewer sets the rulebook's worker range and spend cap per task; the runtime checks them
        # as it checks a rulebook file (min <= max, whole numbers).
        self.budget_flags: list[str] = []
        for name, value, flag, whole in (
            ("min_workers", min_workers, "--min-workers", True),
            ("max_workers", max_workers, "--max-workers", True),
            ("max_live_workers", max_live_workers, "--max-live-workers", True),
            ("budget_usd", budget_usd, "--budget-usd", False),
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
            self.budget_flags += [flag, str(int(number)) if whole or number.is_integer() else repr(number)]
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
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "decorum"
            stage_tree(stage, DECORUM_DIR)
            (stage / "rulebook.yaml").write_text(self.rulebook_path.read_text())
            await environment.upload_dir(stage, REMOTE)
        await self.exec_as_root(
            environment,
            command=f"ln -sfn {OPT}/deps/node_modules {KERNEL}/node_modules && chmod -R a+rX {REMOTE} && "
            f"{OPT}/node/bin/node -e \"import('{KERNEL}/src/rulebook.ts').then(m => m.loadRulebook('{REMOTE}/rulebook.yaml'))\"",
        )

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
            "--rulebook", f"{REMOTE}/rulebook.yaml",
            "--authority-thinking", self.authority_thinking,
            "--worker-thinking", self.worker_thinking,
            "--work-dir", "/tmp/decorum-work",
            "--commit-policy", "commit" if self.commit else "leave",
        ]  # fmt: skip
        if self.wall_clock_sec is not None:
            args += ["--wall-clock-sec", str(int(self.wall_clock_sec))]
        args += self.budget_flags
        if self.faux:
            args += ["--faux", self.faux]
        else:
            args += ["--authority-model", self.model_name or ""]
            if self.MODE != "single":
                args += ["--worker-model", self.worker_model or ""]
        if self.MODE in ("vote", "peer-review"):
            args += ["--instance-id", self._instance_id()]
            if self.workers is not None:
                args += ["--workers", str(self.workers)]
            if self.aggregator_reserve is not None:
                args += ["--aggregator-reserve", repr(self.aggregator_reserve)]
        return " ".join(shlex.quote(a) for a in args)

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
        try:
            await self.exec_as_agent(
                environment,
                command=f"{self._command()} 2>&1 | tee {OUT}/stdout.txt",
                env=env,
            )
        except NonZeroAgentExitCodeError as e:
            raise NonZeroAgentExitCodeError(f"decorum runtime failed; see agent/decorum/stdout.txt. {e}") from e

    # ---------- after the run ----------

    def populate_context_post_run(self, context: AgentContext) -> None:
        out = self.logs_dir / "decorum"
        summary_path = out / "summary.json"
        if not summary_path.exists():
            self.logger.warning(f"decorum: no {summary_path}; the runtime did not finish")
            return
        try:
            summary = json.loads(summary_path.read_text())
            trajectory = build_trajectory(summary, out, agent_name=self.name(), version=self.version() or "unknown")
        except Exception:
            self.logger.exception("decorum: could not build the ATIF trajectory")
            return
        (self.logs_dir / "trajectory.json").write_text(format_trajectory_json(trajectory.to_json_dict()))
        if trajectory.final_metrics:
            populate_context_from_final_metrics(context, trajectory.final_metrics)
        context.metadata = {**(context.metadata or {}), "decorum": {**_context_metadata(summary), "dataset": self.dataset}}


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


def _context_metadata(summary: dict[str, Any]) -> dict[str, Any]:
    return {
        "mode": summary.get("mode"),
        "rulebook": (summary.get("rulebook") or {}).get("name"),
        "end_reason": summary.get("end_reason"),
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
