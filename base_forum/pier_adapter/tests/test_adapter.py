"""The Pier adapter without Docker: install spec, allowlist, command, and the trajectory built from a real trial.

The trajectory test runs the runtime's scripted smoke trial (node, no model, no key) and converts its output.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pier.models.trajectories import Trajectory

from decorum_pier import agent as agent_module
from decorum_pier.agent import (
    RUNTIME_DIR,
    VERSIONS_DIR,
    DecorumForum,
    DecorumLead,
    DecorumPeerReview,
    DecorumSingle,
    DecorumVote,
    _evomas_metadata,
    host_hashes,
    resolve_version,
    stage_tree,
)
from decorum_pier.atif import build_trajectory


def make(tmp_path: Path, cls=DecorumForum, **kw):
    kw.setdefault("model_name", "moonshotai/kimi-k3")
    if cls in (DecorumForum, DecorumVote, DecorumPeerReview, DecorumLead):
        kw.setdefault("worker_model", "moonshotai/kimi-k2.7-code")
    return cls(logs_dir=tmp_path, **kw)


def test_install_spec_pins_node_and_the_runtime_lockfile(tmp_path):
    spec = make(tmp_path).install_spec()
    assert [s.user for s in spec.steps] == ["root", "root", "root"]
    assert "host=https://nodejs.org/dist" in spec.steps[1].run
    assert "node-v24.21.0-linux-" in spec.steps[1].run
    blob = spec.steps[2].run.split("echo ", 1)[1].split(" ", 1)[0]
    manifest = json.loads(gzip.decompress(base64.b64decode(blob)))
    assert manifest["package-lock.json"] == (RUNTIME_DIR / "package-lock.json").read_text()
    assert "npm ci --omit=dev" in spec.steps[2].run
    assert spec.fingerprint() == make(tmp_path).install_spec().fingerprint(), "deterministic, so the image is cached"


def run_package_install(tmp_path, tools, *, fail_update=False, fail_install=False, provide_fd=True, alpine=False, empty_version_tool=None):
    """Run the real install shell with a fake package manager and tools, never the host's package manager."""
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True)
    log = tmp_path / "install.log"

    def executable(name, body):
        path = bindir / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    for tool in tools:
        executable(tool, "exit 0" if tool == empty_version_tool else "echo mock-tool-1.0")
    if alpine:
        executable("apk", r'''
if [ "$1" = info ]; then exit 1; fi
printf '%s\n' "$*" >> "$INSTALL_LOG"
if [ "$FAIL_INSTALL" != 0 ]; then exit "$FAIL_INSTALL"; fi
for tool in curl xz rg fd; do
    printf '#!/bin/sh\necho mock-tool-1.0\n' > "$FAKE_BIN/$tool"
    /bin/chmod +x "$FAKE_BIN/$tool"
done
''')
    else:
        executable("apt-get", r'''
printf '%s\n' "$*" >> "$INSTALL_LOG"
case "$*" in
  *update*) exit "$FAIL_UPDATE" ;;
  *install*)
    if [ "$FAIL_INSTALL" != 0 ]; then exit "$FAIL_INSTALL"; fi
    if [ "$PROVIDE_FD" = 1 ]; then
      printf '#!/bin/sh\necho mock-tool-1.0\n' > "$FAKE_BIN/fdfind"
      /bin/chmod +x "$FAKE_BIN/fdfind"
    fi ;;
esac
''')
    # Redirect the alias into the fixture; do not write /usr/local/bin/fd on the test machine.
    executable("ln", '/bin/ln -sf "$2" "$FAKE_BIN/fd"')
    env = {
        **os.environ,
        "PATH": str(bindir),
        "FAKE_BIN": str(bindir),
        "INSTALL_LOG": str(log),
        "FAIL_UPDATE": "100" if fail_update else "0",
        "FAIL_INSTALL": "100" if fail_install else "0",
        "PROVIDE_FD": "1" if provide_fd else "0",
    }
    result = subprocess.run(
        ["/bin/bash", "-c", make(tmp_path).install_spec().steps[0].run],
        env=env, capture_output=True, text=True, timeout=10,
    )
    return result, log.read_text().splitlines() if log.exists() else [], bindir


@pytest.mark.parametrize("finder", ["fd", "fdfind"])
def test_existing_prerequisites_do_not_contact_the_package_manager(tmp_path, finder):
    result, calls, bindir = run_package_install(tmp_path, ["curl", "xz", "git", "rg", finder])
    assert result.returncode == 0, result.stderr
    assert calls == []
    assert (bindir / "fd").exists()


def test_only_missing_fd_is_installed_without_upgrading_existing_tools(tmp_path):
    result, calls, bindir = run_package_install(tmp_path, ["curl", "xz", "git", "rg"])
    assert result.returncode == 0, result.stderr
    assert calls == [
        "-o Acquire::Retries=3 update -qq",
        "-o Acquire::Retries=3 install -y -qq --no-install-recommends --no-upgrade fd-find",
    ]
    assert (bindir / "fd").resolve() == bindir / "fdfind"


@pytest.mark.parametrize("failure", ["fail_update", "fail_install"])
def test_package_manager_failures_stop_the_install(tmp_path, failure):
    result, calls, bindir = run_package_install(tmp_path, ["curl", "xz", "git", "rg"], **{failure: True})
    assert result.returncode == 100
    assert len(calls) == (1 if failure == "fail_update" else 2)
    assert not (bindir / "fd").exists()


def test_a_successful_package_manager_must_actually_supply_the_required_tools(tmp_path):
    result, _, _ = run_package_install(tmp_path, ["curl", "xz", "git", "fd"], provide_fd=False)
    assert result.returncode != 0
    assert "required tool missing: rg" in result.stderr


def test_an_empty_executable_cannot_silently_pass_the_tool_check(tmp_path):
    result, calls, _ = run_package_install(tmp_path, ["curl", "xz", "git", "rg", "fd"], empty_version_tool="git")
    assert result.returncode != 0
    assert calls == []
    assert "required tool broken (empty --version output): git" in result.stderr


def test_alpine_installs_its_missing_tools_and_the_musl_node_dependency(tmp_path):
    result, calls, _ = run_package_install(tmp_path, ["git"], alpine=True)
    assert result.returncode == 0, result.stderr
    assert calls == ["add --no-cache curl xz ripgrep fd libstdc++"]


def test_alpine_package_manager_failure_stops_setup(tmp_path):
    result, _, _ = run_package_install(tmp_path, ["git"], alpine=True, fail_install=True)
    assert result.returncode == 100


@pytest.mark.parametrize("alpine", [False, True])
def test_node_download_matches_the_images_libc(tmp_path, alpine):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    opt = tmp_path / "opt"
    (opt / "node/bin").mkdir(parents=True)
    log = tmp_path / "download-url"
    release = tmp_path / "alpine-release"
    if alpine:
        release.write_text("3.18.3\n")
    scripts = {
        "uname": "echo x86_64",
        "curl": 'printf "%s\\n" "$2" > "$DOWNLOAD_LOG"',
        "tar": "exit 0",
    }
    for name, body in scripts.items():
        p = bindir / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)
    node = opt / "node/bin/node"
    node.write_text("#!/bin/sh\necho v24.21.0\n")
    node.chmod(0o755)
    command = make(tmp_path).install_spec().steps[1].run.replace("/etc/alpine-release", str(release)).replace("/opt/decorum", str(opt))
    result = subprocess.run(
        ["/bin/bash", "-c", command], capture_output=True, text=True, timeout=10,
        env={**os.environ, "PATH": f"{bindir}:/usr/bin:/bin", "DOWNLOAD_LOG": str(log)},
    )
    assert result.returncode == 0, result.stderr
    host = "https://unofficial-builds.nodejs.org/download/release" if alpine else "https://nodejs.org/dist"
    suffix = "-musl" if alpine else ""
    assert log.read_text().strip() == f"{host}/v24.21.0/node-v24.21.0-linux-x64{suffix}.tar.xz"


def test_allowlist_is_only_the_model_providers(tmp_path):
    assert make(tmp_path).network_allowlist().domains == ["api.moonshot.ai"]
    mixed = make(tmp_path, model_name="openrouter/moonshotai/kimi-k3", worker_model="moonshotai/kimi-k2.7-code")
    assert mixed.network_allowlist().domains == ["api.moonshot.ai", "openrouter.ai"]
    assert make(tmp_path, model_name=None, worker_model=None, faux="smoke").network_allowlist().domains == []


def test_command_carries_both_models_and_the_version(tmp_path):
    cmd = make(tmp_path, authority_thinking="max")._command()
    assert "--mode forum" in cmd
    assert "--authority-model moonshotai/kimi-k3" in cmd
    assert "--worker-model moonshotai/kimi-k2.7-code" in cmd
    assert "--authority-thinking max" in cmd
    assert "--worker-thinking low" in cmd  # the default for both roles
    # Q-M3-3: `_command` uses --version-dir, the uploaded version folder, and never --rulebook (B-1, W3.1).
    assert "--version-dir /installed-agent/decorum/version " in cmd and "--rulebook" not in cmd
    # whatever the version is called, the kernel runs the one staged as version/
    assert "--version-dir /installed-agent/decorum/version " in make(tmp_path, version=str(RUNTIME_DIR.parent / "evolver" / "contracts" / "fixtures" / "v900-fixture"))._command()
    single = make(tmp_path, cls=DecorumSingle)._command()
    assert "--mode single" in single and "--worker-model" not in single
    assert DecorumSingle.name() == "decorum-single"


def test_vote_runs_n_workers_and_an_aggregator_with_the_tasks_id(tmp_path):
    trial = tmp_path / "instance_x__y-abc__Q1"
    (trial / "agent").mkdir(parents=True)
    (trial / "config.json").write_text(json.dumps({"task": {"path": "/tasks/instance_x__y-abcdef0123"}}))
    vote = make(trial / "agent", cls=DecorumVote, model_name="moonshotai/kimi-k2.7-code", workers="6")
    cmd = vote._command()
    assert DecorumVote.name() == "decorum-vote"
    assert "--mode vote" in cmd
    assert "--authority-model moonshotai/kimi-k2.7-code --worker-model moonshotai/kimi-k2.7-code" in cmd
    assert "--instance-id instance_x__y-abcdef0123 --workers 6" in cmd
    assert "--aggregator-reserve" not in cmd
    assert "--aggregator-reserve 0.25" in make(trial / "agent", cls=DecorumVote, aggregator_reserve="0.25")._command()
    # without a config.json, the trial folder's name less Pier's suffix
    bare = tmp_path / "instance_x__y-abc__Q2" / "agent"
    bare.mkdir(parents=True)
    assert make(bare, cls=DecorumVote, workers=5)._command().endswith("--instance-id instance_x__y-abc --workers 5")
    assert "--workers" not in make(bare, cls=DecorumVote)._command(), "without workers= the runtime's default (5) applies"
    assert "--workers" not in make(tmp_path)._command(), "the forum takes no worker count"
    for bad in ("0", "21", "2.5", "many"):
        with pytest.raises(ValueError, match="workers must be a whole number from 1 to 20"):
            make(tmp_path, cls=DecorumVote, workers=bad)
    with pytest.raises(ValueError, match="aggregator_reserve"):
        make(tmp_path, cls=DecorumVote, aggregator_reserve="1")
    with pytest.raises(ValueError, match="worker_model"):
        DecorumVote(logs_dir=tmp_path, model_name="moonshotai/kimi-k2.7-code")


def test_peer_review_runs_creators_reviewers_revisers_and_an_aggregator(tmp_path):
    pr = make(tmp_path, cls=DecorumPeerReview, model_name="moonshotai/kimi-k2.7-code", workers="4", aggregator_reserve="0.5", dataset="hard-51@1a2b3c4d5e6f")
    cmd = pr._command()
    assert DecorumPeerReview.name() == "decorum-peer-review"
    assert "--mode peer-review" in cmd and "--workers 4" in cmd and "--aggregator-reserve 0.5" in cmd
    assert "--worker-model moonshotai/kimi-k2.7-code" in cmd
    assert "dataset" not in cmd, "the dataset is recorded in the job's config, not given to the runtime"
    assert pr.dataset == "hard-51@1a2b3c4d5e6f"
    with pytest.raises(ValueError, match="worker_model"):
        DecorumPeerReview(logs_dir=tmp_path, model_name="moonshotai/kimi-k2.7-code")


def test_lead_runs_the_kernels_lead_mode_with_the_managers_and_the_members_models(tmp_path):
    """Lead mode (Evolver_prompt PLAN 3): the lead on -m and the authority's thinking, its subagents on the worker
    model and thinking, the uploaded version folder, and none of vote's or peer review's flags."""
    import decorum_pier

    assert decorum_pier.DecorumLead is DecorumLead and "DecorumLead" in decorum_pier.__all__
    lead = make(tmp_path, cls=DecorumLead, authority_thinking="max", worker_thinking="medium")
    cmd = lead._command()
    assert DecorumLead.name() == "decorum-lead"
    assert "--mode lead " in cmd
    assert "--authority-model moonshotai/kimi-k3 --worker-model moonshotai/kimi-k2.7-code" in cmd
    assert "--authority-thinking max --worker-thinking medium" in cmd
    assert "--version-dir /installed-agent/decorum/version " in cmd
    assert "--instance-id" not in cmd and "--workers" not in cmd and "--aggregator-reserve" not in cmd
    assert lead._models() == ["moonshotai/kimi-k3", "moonshotai/kimi-k2.7-code"]
    assert lead.network_allowlist().domains == ["api.moonshot.ai"]
    # the subagent cap and the live cap reach the kernel as the rulebook overrides
    capped = make(tmp_path, cls=DecorumLead, max_workers="5", max_live_workers=3)._command()
    assert "--set forum.team.max=5" in capped and "--set forum.team.max_live=3" in capped
    # a faux lead needs no model
    faux = make(tmp_path, cls=DecorumLead, model_name=None, worker_model=None, faux="smoke")._command()
    assert "--mode lead " in faux and "--faux smoke" in faux and "--authority-model" not in faux
    with pytest.raises(ValueError, match="worker_model"):
        DecorumLead(logs_dir=tmp_path, model_name="moonshotai/kimi-k3")
    # no rules in lead mode: only all=enforce
    with pytest.raises(ValueError, match="lead mode loads no rule"):
        make(tmp_path, cls=DecorumLead, rule_mode="all=describe_only")
    with pytest.raises(ValueError, match="lead mode loads no rule"):
        make(tmp_path, cls=DecorumLead, rule_mode="task.close=describe_only")
    assert "--rule-mode all=enforce" in make(tmp_path, cls=DecorumLead, rule_mode="all=enforce")._command()


def test_the_trials_metadata_says_what_became_of_a_vote_or_a_peer_review():
    rep = lambda name, ok: {"agent": name, "ok": ok}
    peer = {
        "evomas": {
            "topology": "peer-review",
            "agents_per_layer": 2,
            "layers": [
                {"role": "creator", "kind": "coder", "reports": [rep("creator1", True), rep("creator2", False)]},
                {"role": "reviewer", "kind": "reader", "reports": [rep("reviewer1", True), rep("reviewer2", True)]},
                {"role": "reviser", "kind": "reader", "reports": [rep("reviser1", True), rep("reviser2", True)]},
            ],
            "aggregator": {"apply": {"applied": True}, "same_as": None},
        }
    }
    assert _evomas_metadata(peer) == {"topology": "peer-review", "agents_per_layer": 2, "patches": 1, "reports": 6, "applied": True, "same_as": None}
    # a vote run before peer review existed wrote "vote"
    old = {"vote": {"workers": 3, "reports": [rep("worker1", True)] * 3, "aggregator": {"apply": {"applied": True}, "same_as": "worker1"}}}
    assert _evomas_metadata(old) == {"topology": "vote", "agents_per_layer": 3, "patches": 3, "reports": 3, "applied": True, "same_as": "worker1"}
    assert _evomas_metadata({}) is None


def test_a_vote_trajectory_has_the_aggregator_at_its_root(tmp_path):
    usage = {"input": 10, "output": 5, "cacheRead": 0, "cacheWrite": 0, "costUsd": 0.01, "llmCalls": 1}
    agents = [{"name": f"worker{i}", "role": "worker", "model": "m/w", "usage": usage, "session_file": None} for i in (1, 2)]
    summary = {"mode": "vote", "models": {"authority": "m/a"}, "end_reason": "vote_done", "cost_usd": 0.03, "evomas": {"topology": "vote"}}
    t = build_trajectory({**summary, "agents": [*agents, {"name": "aggregator", "role": "aggregator", "model": "m/a", "usage": usage, "session_file": None}]}, tmp_path, agent_name="decorum-vote", version="test")
    Trajectory.model_validate(t.to_json_dict())
    assert t.agent.model_name == "m/a"
    assert [s.trajectory_id for s in t.subagent_trajectories or []] == ["worker1", "worker2"]
    assert t.final_metrics.extra["evomas"] == {"topology": "vote"}
    # stopped before the aggregator started: still a trajectory, rooted at an empty aggregator
    early = build_trajectory({**summary, "agents": agents}, tmp_path, agent_name="decorum-vote", version="test")
    assert early.agent.model_name == "m/a" and len(early.subagent_trajectories or []) == 2


def test_swebench_pro_settings_reach_the_runtime(tmp_path):
    default = make(tmp_path)._command()
    assert "--commit-policy commit" in default and "--wall-clock-sec" not in default
    pro = make(tmp_path, commit="false", wall_clock_sec="2880")._command()
    assert "--commit-policy leave" in pro and "--wall-clock-sec 2880" in pro
    assert "--commit-policy leave" in make(tmp_path, commit=False)._command()
    with pytest.raises(ValueError, match="commit must be true or false"):
        make(tmp_path, commit="sometimes")
    with pytest.raises(ValueError, match="wall_clock_sec must be positive"):
        make(tmp_path, wall_clock_sec=0)


def test_a_runs_worker_range_and_spend_cap_reach_the_runtime(tmp_path):
    """B-5 (M4): the worker range and spend cap reach the kernel as --set overrides (R-25)."""
    assert "--set" not in make(tmp_path)._command()
    cmd = make(tmp_path, min_workers="2", max_workers=5, max_live_workers="3", budget_usd="7.5")._command()
    assert "--set forum.team.min=2 --set forum.team.max=5 --set forum.team.max_live=3 --set limits.usd_per_trial=7.5" in cmd
    with pytest.raises(ValueError, match="min_workers must be a whole number"):
        make(tmp_path, min_workers="2.5")
    with pytest.raises(ValueError, match="budget_usd must be a number"):
        make(tmp_path, budget_usd="lots")
    for bad in ("inf", "nan", True):
        with pytest.raises(ValueError, match="must be a number"):
            make(tmp_path, max_workers=bad)
    assert "--set limits.usd_per_trial=1234567 " in make(tmp_path, budget_usd=1234567)._command() + " "  # no rounding


def test_configuration_errors_are_named(tmp_path):
    with pytest.raises(ValueError, match="worker_model"):
        DecorumForum(logs_dir=tmp_path, model_name="moonshotai/kimi-k3")
    with pytest.raises(ValueError, match="-m provider/model-id"):
        DecorumForum(logs_dir=tmp_path, worker_model="moonshotai/kimi-k2.7-code")
    with pytest.raises(ValueError, match="No version 'nope': give a version name \\(.*v000-base.*\\) or the path of a version folder"):
        make(tmp_path, version="nope")
    with pytest.raises(ValueError, match="authority_thinking"):
        make(tmp_path, authority_thinking="huge")
    with pytest.raises(ValueError, match="Unknown provider"):
        make(tmp_path, model_name="acme/model")


# ---------- the staged tree (B-2, Q-M1-9): recursive, non-TypeScript files included, the version folder when present ----------


def fake_decorum(root: Path, *, version: bool = True) -> Path:
    """A decorum/ folder with the subfolders M1 creates, a non-TypeScript file, and things that must not be staged."""
    files = {
        "kernel/src/main.ts": "// main\n",
        "kernel/src/rulebook.ts": "// rulebook\n",
        "kernel/src/tools/shared.ts": "// nested\n",
        "kernel/src/modes/evomas.ts": "// nested\n",
        "kernel/src/templates/manager.njk": "{{ not typescript }}\n",
        "kernel/package.json": (RUNTIME_DIR / "package.json").read_text(),
        "kernel/package-lock.json": (RUNTIME_DIR / "package-lock.json").read_text(),
        "kernel/test/runtime.test.ts": "// not staged\n",
        "kernel/src/__pycache__/x.pyc": "not staged",
    }
    if version:
        files |= {
            "versions/v000-base/manifest.json": json.dumps({"name": "v000-base"}),
            "versions/v000-base/rulebook.yaml": "name: base-1\n",
            "versions/v000-base/rules/posting.ts": "// rule\n",
            "versions/v000-base/rules/posting.test.ts": "// rule test\n",
            "versions/v001-other/manifest.json": json.dumps({"name": "v001-other"}),
            "versions/v001-other/rulebook.yaml": "visibility: own\n",
            "versions/v001-other/rules/x.ts": "// another version: staged only when chosen\n",
            "versions/v001-other/playbook/README.md": "# playbook\n",
            "prompts/manager.md": "the manager's prompt\n",
        }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    (root / "kernel/node_modules/pkg").mkdir(parents=True)
    (root / "kernel/node_modules/pkg/index.js").write_text("not staged")
    return root


STAGED = [
    "kernel/package-lock.json",
    "kernel/package.json",
    "kernel/src/main.ts",
    "kernel/src/modes/evomas.ts",
    "kernel/src/rulebook.ts",
    "kernel/src/templates/manager.njk",
    "kernel/src/tools/shared.ts",
]
STAGED_PROMPTS = ["prompts/manager.md"]
STAGED_VERSION = [
    "version/manifest.json",
    "version/rulebook.yaml",
    "version/rules/posting.test.ts",
    "version/rules/posting.ts",
]
STAGED_OTHER = [
    "version/manifest.json",
    "version/playbook/README.md",
    "version/rulebook.yaml",
    "version/rules/x.ts",
]


def test_stage_tree_is_recursive_includes_non_typescript_files_and_the_version_folder(tmp_path):
    """B-2: kernel/src/**, kernel/package.json (and the lockfile, so `hash kernel` in the sandbox covers what the
    host's covers), prompts/** and the chosen version folder as version/**."""
    decorum = fake_decorum(tmp_path / "decorum")
    assert stage_tree(tmp_path / "stage", decorum) == sorted(STAGED + STAGED_PROMPTS + STAGED_VERSION)
    assert (tmp_path / "stage/kernel/src/templates/manager.njk").read_text() == "{{ not typescript }}\n"
    # the chosen version is staged as version/, whatever it is called, and no other version is staged
    other = stage_tree(tmp_path / "stage2", decorum, decorum / "versions/v001-other")
    assert other == sorted(STAGED + STAGED_PROMPTS + STAGED_OTHER)
    # a staged tree (the Prime snapshot of B-4 has the same layout) stages to itself
    assert stage_tree(tmp_path / "stage3", tmp_path / "stage2") == other


def test_stage_tree_stages_the_lead_playbook_with_the_version_folder(tmp_path):
    """Lead mode reads the version's playbook/lead.md: the whole version folder is staged, so it is uploaded."""
    decorum = fake_decorum(tmp_path / "decorum")
    (decorum / "versions/v001-other/playbook/lead.md").write_text("# lead\n")
    staged = stage_tree(tmp_path / "stage", decorum, decorum / "versions/v001-other")
    assert "version/playbook/lead.md" in staged and "version/playbook/README.md" in staged
    assert (tmp_path / "stage/version/playbook/lead.md").read_text() == "# lead\n"


def test_stage_tree_without_a_version_folder_stages_the_kernel_alone(tmp_path):
    decorum = fake_decorum(tmp_path / "decorum", version=False)
    assert stage_tree(tmp_path / "stage", decorum) == STAGED


def test_stage_tree_of_the_repository_stages_every_kernel_source_file(tmp_path):
    src = RUNTIME_DIR / "src"
    expected = {f"kernel/src/{p.relative_to(src).as_posix()}" for p in src.rglob("*") if p.is_file()} | {"kernel/package.json", "kernel/package-lock.json"}
    version = RUNTIME_DIR.parent / "versions/v000-base"
    expected |= {f"version/{p.relative_to(version).as_posix()}" for p in version.rglob("*") if p.is_file()}
    prompts = RUNTIME_DIR.parent / "prompts"
    if prompts.is_dir():
        expected |= {f"prompts/{p.relative_to(prompts).as_posix()}" for p in prompts.rglob("*") if p.is_file()}
    staged = stage_tree(tmp_path / "stage")
    assert set(staged) == expected
    assert "kernel/src/main.ts" in staged and "kernel/src/api.ts" in staged


class FakeEnvironment:
    """Records what setup uploads and runs; Pier's preinstalled path, so no install step runs."""

    def __init__(self, agent_name: str, uploaded: Path):
        self.agent_install_spec = SimpleNamespace(agent_name=agent_name)
        self.uploaded = uploaded
        self.commands: list[str] = []

    async def exec(self, command, **kw):
        self.commands.append(command)
        return SimpleNamespace(return_code=0, stdout="", stderr="")

    def agent_process_env(self, env):
        return env

    async def upload_dir(self, source, target):
        assert target == "/installed-agent/decorum"
        shutil.copytree(source, self.uploaded)


def fake_hashes(calls: list):
    def hashes(version_dir, decorum_dir):
        calls.append((Path(version_dir), Path(decorum_dir)))
        return {"kernel_sha256": "k" * 64, "version_sha256": "v" * 64}
    return hashes


@pytest.mark.parametrize("version", [None, "v001-other", "path"])
def test_setup_uploads_the_b2_layout_checks_the_version_and_hashes_it_on_the_host(tmp_path, monkeypatch, version):
    """Q-M3-3: the remote layout of B-2 (kernel/, prompts/, version/ under /installed-agent/decorum), the setup check,
    and both hashes taken on the host before the trial runs."""
    decorum = fake_decorum(tmp_path / "decorum")
    monkeypatch.setattr(agent_module, "DECORUM_DIR", decorum)
    monkeypatch.setattr(agent_module, "VERSIONS_DIR", decorum / "versions")
    calls: list = []
    monkeypatch.setattr(agent_module, "host_hashes", fake_hashes(calls))
    kw = {} if version is None else {"version": str(decorum / "versions/v001-other") if version == "path" else version}
    forum = make(tmp_path / "logs", **kw)
    env = FakeEnvironment(forum.name(), tmp_path / "uploaded")
    asyncio.run(forum.setup(env))
    uploaded = sorted(p.relative_to(env.uploaded).as_posix() for p in env.uploaded.rglob("*") if p.is_file())
    want = STAGED_VERSION if version is None else STAGED_OTHER
    assert uploaded == sorted(STAGED + STAGED_PROMPTS + want)
    chosen = (decorum / "versions" / ("v000-base" if version is None else "v001-other")).resolve()
    assert calls == [(chosen, decorum)]
    assert (forum.kernel_sha256, forum.version_sha256) == ("k" * 64, "v" * 64)
    link = env.commands[-1]
    assert "ln -sfn /opt/decorum/deps/node_modules /installed-agent/decorum/kernel/node_modules" in link
    assert link.endswith(
        "&& /opt/decorum/node/bin/node /installed-agent/decorum/kernel/src/main.ts rulebook check "
        "--version-dir /installed-agent/decorum/version"
    )
    assert forum._command().startswith("/opt/decorum/node/bin/node /installed-agent/decorum/kernel/src/main.ts run ")


def test_the_setup_check_is_rulebook_check_of_the_uploaded_version(tmp_path):
    """B-2: `node kernel/src/main.ts rulebook check --version-dir /installed-agent/decorum/version`."""
    forum = make(tmp_path)
    assert forum._check_command() == (
        "/opt/decorum/node/bin/node /installed-agent/decorum/kernel/src/main.ts rulebook check "
        "--version-dir /installed-agent/decorum/version"
    )


def test_decorum_root_locates_the_kernel_and_the_rulebooks(tmp_path):
    code = "from decorum_pier import agent as a; print(a.RUNTIME_DIR); print(a.RULEBOOKS_DIR); print(a.VERSIONS_DIR)"
    clean = {k: v for k, v in os.environ.items() if k not in ("DECORUM_ROOT", "DECORUM_BASE_FORUM_DIR")}
    run = lambda env: subprocess.run([sys.executable, "-c", code], env={**clean, **env}, capture_output=True, text=True, check=True).stdout.split()
    default = run({})
    assert Path(default[0]) == Path(__file__).resolve().parents[3] / "decorum" / "kernel"
    assert Path(default[1]) == Path(__file__).resolve().parents[2] / "rulebooks"
    assert Path(default[2]) == Path(__file__).resolve().parents[3] / "decorum" / "versions"
    assert run({"DECORUM_ROOT": str(tmp_path)}) == [
        str(tmp_path / "decorum/kernel"), str(tmp_path / "base_forum/rulebooks"), str(tmp_path / "decorum/versions")
    ]
    assert run({"DECORUM_ROOT": str(tmp_path), "DECORUM_BASE_FORUM_DIR": str(tmp_path / "bf")})[1] == str(tmp_path / "bf/rulebooks")


@pytest.mark.skipif(
    shutil.which("node") is None or not (RUNTIME_DIR / "node_modules").exists(),
    reason="needs node and npm ci in decorum/kernel/",
)
def test_trajectory_from_a_real_smoke_trial(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q")
    (repo / "README").write_text("x\n")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    out = tmp_path / "out"
    subprocess.run(
        ["node", str(RUNTIME_DIR / "src" / "main.ts"), "run", "--version-dir", str(VERSIONS_DIR / "v000-base"), "--instruction", "Write smoke files.", "--repo", str(repo),
         "--out", str(out), "--faux", "smoke", "--work-dir", str(tmp_path / "work")],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    summary = json.loads((out / "summary.json").read_text())
    # Q-M4-24: a base-1 forum v2 trial (trace schema 2); members are linked from the manager's tool call by spawned_by
    assert summary["schema_version"] == 2
    t = build_trajectory(summary, out, agent_name="decorum-forum", version="test")
    Trajectory.model_validate(t.to_json_dict())  # the schema Pier's viewer reads
    assert t.agent.model_name == "faux/manager"
    assert [s.trajectory_id for s in t.subagent_trajectories or []] == ["m1", "m2", "m3"]
    spawning = [st for st in t.steps if st.observation and any(r.subagent_trajectory_ref for r in st.observation.results)]
    assert len(spawning) == 1, "one manager tool call (the accepted submit_plan) spawned all three members"
    assert spawning[0].tool_calls[0].function_name == "submit_plan"
    refs = [r for res in spawning[0].observation.results for r in (res.subagent_trajectory_ref or [])]
    assert [r.trajectory_id for r in refs] == ["m1", "m2", "m3"]
    assert {m["spawned_by"] for m in summary["members"]} == {spawning[0].tool_calls[0].tool_call_id}
    assert t.final_metrics.total_cost_usd == pytest.approx(summary["cost_usd"])
    assert t.final_metrics.extra["end_reason"] == "manager_done"
    assert t.final_metrics.total_steps == sum(len(x.steps) for x in [t, *t.subagent_trajectories])


# ---------- the version kwarg, the hashes and the trial record (W3.3, Q-M3-3, Q-M3-9) ----------

CONTRACTS = RUNTIME_DIR.parent / "evolver" / "contracts"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def test_version_is_a_name_under_decorum_versions_or_a_folder_path(tmp_path, monkeypatch):
    base = (VERSIONS_DIR / "v000-base").resolve()
    assert make(tmp_path).version_dir == base, "default v000-base from M4 (W4.14)"
    assert make(tmp_path, version="v000-base").version_dir == base
    fixture = CONTRACTS / "fixtures" / "v900-fixture"
    forum = make(tmp_path, version=str(fixture))
    assert forum.version_dir == fixture.resolve() and forum.version_name == "v900-fixture"
    # a relative path is a path too, resolved once
    monkeypatch.chdir(CONTRACTS)
    assert make(tmp_path, version="fixtures/v900-fixture").version_dir == fixture.resolve()
    # an unknown name lists the known versions
    with pytest.raises(ValueError) as e:
        make(tmp_path, version="v999-nope")
    assert "No version 'v999-nope'" in str(e.value) and "v000-base" in str(e.value)
    with pytest.raises(ValueError, match="not-a-folder"):
        make(tmp_path, version=str(tmp_path / "not-a-folder"))
    # a version name wins over a folder of the same name where Pier runs
    (tmp_path / "v000-base").mkdir()
    monkeypatch.chdir(tmp_path)
    assert resolve_version("v000-base") == base


def test_the_rulebook_kwarg_is_replaced_by_version(tmp_path):
    """cli.md 7.2: `version` replaces the kwarg `rulebook`. A different rulebook is refused naming `version`; only the
    Prime runner's legacy copy of the version's own rulebook (W3.4 deferred) is accepted."""
    other = tmp_path / "other.yaml"
    other.write_text("visibility: own\n")
    with pytest.raises(ValueError, match="The kwarg rulebook is replaced by version"):
        make(tmp_path, rulebook=str(other))
    legacy = tmp_path / "rulebook.yaml"
    # the Prime runner (deferred) passes its snapshot's copy of the default version's rulebook with no version kwarg
    legacy.write_bytes((VERSIONS_DIR / "v000-base" / "rulebook.yaml").read_bytes())
    forum = make(tmp_path, rulebook=str(legacy))
    assert forum.version_name == "v000-base"
    # the kernel still runs the uploaded version folder: the legacy kwarg changes nothing on the command line
    assert forum.rulebook_path == legacy and forum._command() == make(tmp_path)._command()
    assert make(tmp_path).rulebook_path == VERSIONS_DIR.resolve() / "v000-base" / "rulebook.yaml"


@needs_node
def test_host_hashes_are_the_kernels_hash_command_and_match_the_reference(tmp_path):
    """Both hashes come from `node decorum/kernel/src/main.ts hash`; they equal contracts/tests/reference_hash.py (V-3) and, for
    the contract fixture, the value its job config records."""
    # no __pycache__ under the hash-locked contracts/tests (test_all.sh sets PYTHONDONTWRITEBYTECODE for the same reason)
    sys.path.insert(0, str(CONTRACTS / "tests"))
    sys.dont_write_bytecode, before = True, sys.dont_write_bytecode
    try:
        import reference_hash
    finally:
        sys.path.pop(0)
        sys.dont_write_bytecode = before
    fixture = CONTRACTS / "fixtures" / "v900-fixture"
    hashes = host_hashes(fixture)
    assert hashes["version_sha256"] == reference_hash.hash_version(fixture)
    assert hashes["version_sha256"] == json.loads((CONTRACTS / "fixtures" / "job-config.json").read_text())["decorum"]["version_sha256"]
    assert hashes["kernel_sha256"] == reference_hash.hash_kernel(RUNTIME_DIR.parent)
    with pytest.raises(RuntimeError, match="hash version .* failed"):
        host_hashes(tmp_path / "missing")


def test_the_trial_metadata_records_the_version_and_both_hashes(tmp_path, monkeypatch):
    """The version and the hashes are in the trial's metadata (result.json agent_result.metadata.decorum), also when
    the kernel wrote no summary."""
    calls: list = []
    monkeypatch.setattr(agent_module, "host_hashes", fake_hashes(calls))
    forum = make(tmp_path, dataset="fixture-2@1a28e53ed940")
    forum._compute_hashes()
    forum._compute_hashes()
    assert len(calls) == 1, "computed once per trial"
    context = SimpleNamespace(metadata=None)
    forum.populate_context_post_run(context)
    assert context.metadata["decorum"] == {
        "version": "v000-base",
        "version_dir": str((VERSIONS_DIR / "v000-base").resolve()),
        "version_sha256": "v" * 64,
        "kernel_sha256": "k" * 64,
        "rule_mode": "enforce",
        "rule_modes": {},
        "dataset": "fixture-2@1a28e53ed940",
    }


def test_the_kernel_runs_under_pipefail_and_its_exit_code_is_recorded(tmp_path):
    """layouts.md 8.5: tee'd to stdout.txt, under pipefail, and kernel_exit.json written as soon as it exits."""
    forum = make(tmp_path)
    cmd = forum._run_command()
    assert cmd.startswith("set -o pipefail; " + forum._command() + " 2>&1 | tee /logs/agent/decorum/stdout.txt; rc=$?; ")
    assert "> /logs/agent/decorum/kernel_exit.json" in cmd and cmd.endswith('exit "$rc"')


@pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("bash") is None or not (RUNTIME_DIR / "node_modules").exists(),
    reason="needs node, bash and npm ci in decorum/kernel/",
)
@pytest.mark.parametrize("good", [True, False], ids=["exit-0", "bad-version-exit-2"])
def test_kernel_exit_json_holds_the_kernels_exit_code(tmp_path, good):
    """Q-M3-9: the trial's agent/decorum/kernel_exit.json has the kernel's exit code, 0, and 2 on a bad version. The
    adapter's own command runs against the staged B-2 tree, with the sandbox's paths moved under tmp_path."""
    version = tmp_path / "v001-test"
    shutil.copytree(VERSIONS_DIR / "v000-base", version, ignore=shutil.ignore_patterns("*.test.ts"))
    if not good:
        (version / "rulebook.yaml").write_text("no_such_section: {}\n")
    forum = make(tmp_path / "logs", model_name=None, worker_model=None, faux="smoke", version=str(version), repo=str(tmp_path / "repo"))
    remote, out, work = tmp_path / "installed-agent/decorum", tmp_path / "logs/agent/decorum", tmp_path / "work"
    stage_tree(remote, RUNTIME_DIR.parent, forum.version_dir)
    (remote / "kernel/node_modules").symlink_to(RUNTIME_DIR / "node_modules")
    (remote / "instruction.md").write_text("Write smoke files.\n")
    out.mkdir(parents=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q")
    (repo / "README").write_text("x\n")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    cmd = (forum._run_command().replace("/opt/decorum/node/bin/node", shutil.which("node"))
           .replace("/installed-agent/decorum", str(remote)).replace("/logs/agent/decorum", str(out))
           .replace("/tmp/decorum-work", str(work)))  # fmt: skip
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=180)
    want = 0 if good else 2
    assert r.returncode == want, r.stdout + r.stderr
    assert json.loads((out / "kernel_exit.json").read_text()) == {"exit_code": want}
    assert (out / "stdout.txt").exists()
    assert (out / "summary.json").exists() == good


# ---------- W4.24 rule mode (Q-M4-25) and W4.21 schema 2 summaries (Q-M4-24 ATIF) ----------


def test_q_m4_25_the_rule_mode_kwarg_gives_one_kernel_rule_mode_per_entry(tmp_path):
    assert "--rule-mode" not in make(tmp_path)._command()
    cmd = make(tmp_path, rule_mode="task.close=describe_only thread.join=describe_only")._command()
    assert "--rule-mode task.close=describe_only --rule-mode thread.join=describe_only" in cmd
    assert cmd.count("--rule-mode") == 2
    assert "--rule-mode all=describe_only" in make(tmp_path, rule_mode="all=describe_only")._command()
    assert make(tmp_path, rule_mode="all=enforce")._command().count("--rule-mode") == 1
    for bad, msg in [
        ("task.nope=describe_only", "the version has no rule 'task.nope'"),
        ("all=silent", "is not all=enforce, all=describe_only"),
        ("task.close=enforce", "is not all=enforce"),
        ("all=enforce all=describe_only", "cannot be combined"),
    ]:
        with pytest.raises(ValueError, match=msg):
            make(tmp_path, rule_mode=bad)
    with pytest.raises(ValueError, match="single mode loads no rule"):
        make(tmp_path, cls=DecorumSingle, rule_mode="task.close=describe_only")
    assert "--rule-mode all=enforce" in make(tmp_path, cls=DecorumSingle, rule_mode="all=enforce")._command()


def test_q_m4_25_the_trial_metadata_records_rule_mode_and_rule_modes(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_module, "host_hashes", fake_hashes([]))
    forum = make(tmp_path, rule_mode="thread.join=describe_only task.close=describe_only")
    forum._compute_hashes()
    context = SimpleNamespace(metadata=None)
    forum.populate_context_post_run(context)
    d = context.metadata["decorum"]
    assert (d["rule_mode"], d["rule_modes"]) == ("per_rule", {"task.close": "describe_only", "thread.join": "describe_only"})
    every = make(tmp_path, rule_mode="all=describe_only")
    every._compute_hashes()
    every.populate_context_post_run(context)
    assert context.metadata["decorum"]["rule_mode"] == "describe_only" and len(context.metadata["decorum"]["rule_modes"]) == 19


TRIAL_DECISIONS = CONTRACTS / "fixtures" / "trial-decisions" / "agent" / "decorum"


def test_q_m4_24_a_schema_2_trajectory_has_the_manager_at_its_root_and_members_linked_by_spawned_by():
    """W4.21: the manager is the root; each member an embedded subagent, referenced from the manager's tool call
    named by members[].spawned_by (contracts fixture trial-decisions)."""
    summary = json.loads((TRIAL_DECISIONS / "summary.json").read_text())
    t = build_trajectory(summary, TRIAL_DECISIONS, agent_name="decorum-forum", version="test").to_json_dict()
    assert t["agent"]["name"] == "decorum-forum" and t["agent"]["extra"]["role"] == "manager"
    assert t["agent"]["model_name"] == summary["manager"]["model"]
    assert [s["trajectory_id"] for s in t["subagent_trajectories"]] == [m["name"] for m in summary["members"]]
    for sub, m in zip(t["subagent_trajectories"], summary["members"]):
        assert sub["agent"]["extra"]["role_card"] == m["role_card"] and sub["agent"]["extra"]["spawned_by"] == m["spawned_by"]
        assert sub["steps"] and sub["steps"][0]["source"] != "system", "the member's own session"
    linked = {
        r["source_call_id"]: [x["trajectory_id"] for x in r["subagent_trajectory_ref"]]
        for step in t["steps"]
        for r in ((step.get("observation") or {}).get("results") or [])
        if r.get("subagent_trajectory_ref")
    }
    want: dict = {}
    for m in summary["members"]:
        want.setdefault(m["spawned_by"], []).append(m["name"])
    assert linked == want
    fm = t["final_metrics"]
    assert fm["total_cost_usd"] == summary["cost_usd"] and fm["extra"]["validity"] == summary["validity"]
    assert fm["extra"]["end_reason"] == summary["end_reason"] and fm["extra"]["members"] == len(summary["members"])


def test_w4_21_context_metadata_reads_schema_2_and_schema_1():
    from decorum_pier.agent import _context_metadata

    s2 = json.loads((TRIAL_DECISIONS / "summary.json").read_text())
    m = _context_metadata(s2)
    assert m["schema_version"] == 2 and m["members"] == len(s2["members"]) and m["rulebook"] == s2["rulebook"]["name"]
    assert (m["valid"], m["validity"], m["end_reason"], m["rule_mode"]) == (s2["valid"], s2["validity"], s2["end_reason"], s2["rule_mode"])
    assert m["tasks"] == len(s2["plan"]["tasks"]) and m["requests"] == s2["requests"]
    s1 = {"mode": "single", "rulebook": {"name": "base-0"}, "end_reason": "authority_done", "agents": [{"name": "authority", "role": "authority"}]}
    assert _context_metadata(s1)["workers"] == 0 and "schema_version" not in _context_metadata(s1)


# ---------- agent/final.diff: the team's code change at trial end ----------


def _git_repo(repo: Path) -> callable:
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True).stdout
    g("init", "-q")
    (repo / ".gitignore").write_text("build/\n")
    (repo / "a.py").write_text("one\n")
    (repo / "gone.txt").write_text("bye\n")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return g


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")
def test_final_diff_holds_commits_edits_untracked_and_binary_files_and_leaves_the_repo_untouched(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    g = _git_repo(repo)
    base = g("rev-parse", "HEAD").strip()
    (repo / "a.py").write_text("one\ntwo\n")
    g("add", "a.py")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "auto commit")  # commit policy `commit`
    (repo / "a.py").write_text("one\ntwo\nthree\n")  # a later, uncommitted edit
    (repo / "new.py").write_text("print('new')\n")  # untracked
    (repo / "blob.bin").write_bytes(bytes(range(256)))  # untracked binary
    (repo / "gone.txt").unlink()
    (repo / "build").mkdir()
    (repo / "build" / "out.o").write_text("ignored\n")
    status_before = g("status", "--porcelain")
    objects_before = g("count-objects", "-v")
    index_before = (repo / ".git" / "index").read_bytes()
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(agent_module, "FINAL_DIFF", str(logs / "final.diff"))
    monkeypatch.setattr(agent_module, "FINAL_DIFF_META", str(logs / "final_diff.json"))
    forum = make(tmp_path / "trial", repo=str(repo))
    subprocess.run(["bash", "-c", "set -o pipefail; " + forum._final_diff_command(base)], check=True, timeout=60)
    diff = (logs / "final.diff").read_text()
    assert "+three" in diff and "+two" in diff  # the committed and the uncommitted change, both against the base
    assert "new.py" in diff and "blob.bin" in diff and "GIT binary patch" in diff
    assert "deleted file mode" in diff and "gone.txt" in diff
    assert "build/out.o" not in diff  # .gitignore respected
    meta = json.loads((logs / "final_diff.json").read_text())
    assert meta["base_sha"] == base and meta["head_sha"] == g("rev-parse", "HEAD").strip()
    assert meta["truncated"] is False and meta["bytes"] == len(diff.encode()) and meta["files"] == 4
    assert meta["gitlinks"] == 0 and meta["kernel"] == "ok"
    # the repository is untouched: same status, same objects, same index
    assert g("status", "--porcelain") == status_before
    assert g("count-objects", "-v") == objects_before
    assert (repo / ".git" / "index").read_bytes() == index_before
    # the diff applies to the base
    g("stash", "-u", "-q")
    g("checkout", "-q", base)
    g("apply", "--binary", str(logs / "final.diff"))
    assert (repo / "a.py").read_text() == "one\ntwo\nthree\n" and (repo / "blob.bin").read_bytes() == bytes(range(256))


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")
def test_final_diff_is_capped_and_says_so(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    g = _git_repo(repo)
    base = g("rev-parse", "HEAD").strip()
    (repo / "big.txt").write_text("x" * 5000 + "\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(agent_module, "FINAL_DIFF", str(logs / "final.diff"))
    monkeypatch.setattr(agent_module, "FINAL_DIFF_META", str(logs / "final_diff.json"))
    monkeypatch.setattr(agent_module, "FINAL_DIFF_MAX_BYTES", 1000)
    forum = make(tmp_path / "trial", repo=str(repo))
    subprocess.run(["bash", "-c", forum._final_diff_command(base)], check=True, timeout=60)
    assert (logs / "final.diff").stat().st_size == 1000
    meta = json.loads((logs / "final_diff.json").read_text())
    assert meta["truncated"] is True and meta["bytes"] == 1000 and meta["max_bytes"] == 1000


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")
def test_final_diff_applies_whatever_the_diff_config_and_counts_nested_repos(tmp_path, monkeypatch):
    """Review findings: diff.noprefix / diff.relative in the repo config must not change the patch; a nested repository
    is a gitlink (its content is not in the diff) and is counted; the kernel's end is recorded."""
    repo = tmp_path / "repo"
    g = _git_repo(repo)
    base = g("rev-parse", "HEAD").strip()
    g("config", "diff.noprefix", "true")
    g("config", "diff.mnemonicPrefix", "true")
    (repo / "a.py").write_text("one\nchanged\n")
    (repo / "my file.txt").write_text("spaces\n")
    nested = repo / "vendor"
    nested.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=nested, check=True)
    (nested / "x").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=nested, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "n"], cwd=nested, check=True)
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(agent_module, "FINAL_DIFF", str(logs / "final.diff"))
    monkeypatch.setattr(agent_module, "FINAL_DIFF_META", str(logs / "final_diff.json"))
    forum = make(tmp_path / "trial", repo=str(repo))
    subprocess.run(["bash", "-c", "set -o pipefail; " + forum._final_diff_command(base, "cancelled", 30)], check=True, timeout=60)
    diff = (logs / "final.diff").read_text()
    assert "diff --git a/a.py b/a.py" in diff and "my file.txt" in diff
    meta = json.loads((logs / "final_diff.json").read_text())
    assert meta["gitlinks"] == 1 and meta["files"] == 3 and meta["kernel"] == "cancelled"
    shutil.rmtree(nested)
    g("checkout", "-q", "--", ".")
    g("clean", "-fdq")
    g("apply", "--binary", "--exclude=vendor", str(logs / "final.diff"))
    assert (repo / "a.py").read_text() == "one\nchanged\n" and (repo / "my file.txt").read_text() == "spaces\n"


def test_the_final_diff_command_runs_under_a_timeout_inside_the_container(tmp_path):
    forum = make(tmp_path)
    cmd = forum._final_diff_command("a" * 40, "ok", 100)
    assert cmd.startswith("if command -v timeout >/dev/null 2>&1; then timeout -k 5 100 bash -c ")


class RunEnvironment:
    """Answers rev-parse with a sha and records every command; the kernel command fails when `fail` is set."""

    def __init__(self, fail: bool = False, base: str = "a" * 40):
        self.commands: list[str] = []
        self.fail, self.base = fail, base

    async def exec(self, command, **kw):
        self.commands.append(command)
        if "rev-parse --verify -q HEAD" in command:
            return SimpleNamespace(return_code=0, stdout=self.base + "\n", stderr="")
        if self.fail and "main.ts run" in command:
            return SimpleNamespace(return_code=1, stdout="", stderr="boom")
        return SimpleNamespace(return_code=0, stdout="", stderr="")

    def agent_process_env(self, env):
        return env

    async def upload_file(self, source, target):
        pass


@pytest.mark.parametrize("fail", [False, True], ids=["kernel-ok", "kernel-failed"])
def test_run_records_the_final_diff_after_the_kernel_even_when_it_fails(tmp_path, fail):
    forum = make(tmp_path)
    env = RunEnvironment(fail=fail)
    if fail:
        with pytest.raises(Exception):
            asyncio.run(forum.run("do it", env, SimpleNamespace(metadata=None)))
    else:
        asyncio.run(forum.run("do it", env, SimpleNamespace(metadata=None)))
    kernel = next(i for i, c in enumerate(env.commands) if "main.ts run" in c)
    base = next(i for i, c in enumerate(env.commands) if "rev-parse --verify -q HEAD" in c)
    diff = [i for i, c in enumerate(env.commands) if "final.diff" in c and "main.ts run" not in c]
    assert base < kernel and len(diff) == 1 and diff[0] > kernel
    assert f"read-tree {'a' * 40}" in env.commands[diff[0]]
    assert ("failed" if fail else "ok") in env.commands[diff[0]].split("max_bytes")[1]


def test_a_cancelled_run_still_records_the_final_diff_with_a_short_budget(tmp_path):
    forum = make(tmp_path)

    class Cancelling(RunEnvironment):
        async def exec(self, command, **kw):
            if "main.ts run" in command:
                self.commands.append(command)
                raise asyncio.CancelledError
            return await super().exec(command, **kw)

    env = Cancelling()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(forum.run("do it", env, SimpleNamespace(metadata=None)))
    last = env.commands[-1]
    assert "read-tree" in last and "timeout -k 5 30 " in last and "cancelled" in last


def test_no_base_commit_means_no_final_diff_and_no_error(tmp_path):
    forum = make(tmp_path)
    env = RunEnvironment(base="")
    asyncio.run(forum.run("do it", env, SimpleNamespace(metadata=None)))
    assert not any("read-tree" in c for c in env.commands)


# ---------- models newer than the kernel's pi (pi-models.json) ----------


def test_luna_trials_get_a_pi_models_file_and_kimi_trials_none(tmp_path):
    luna = make(tmp_path / "a", model_name="openai/gpt-6-luna", worker_model="openai/gpt-6-luna")
    doc = json.loads(luna.pi_models_json())
    assert [m["id"] for m in doc["providers"]["openai"]["models"]] == ["gpt-6-luna"]  # once, though used twice
    assert make(tmp_path / "b").pi_models_json() is None
    assert make(tmp_path / "c", model_name="openai/gpt-6-luna", faux="smoke").pi_models_json() is None
    assert "--work-dir /tmp/decorum-work" in luna._command()


def test_run_writes_the_pi_models_file_before_the_kernel_starts(tmp_path):
    forum = make(tmp_path, model_name="openai/gpt-6-luna", worker_model="openai/gpt-6-luna")
    uploads = []

    class Env(RunEnvironment):
        async def upload_file(self, source, target):
            uploads.append((target, Path(source).read_text()))
            self.commands.append(f"upload {target}")

    env = Env()
    asyncio.run(forum.run("do it", env, SimpleNamespace(metadata=None)))
    targets = [t for t, _ in uploads]
    assert "/tmp/decorum-work/pi-models.json" in targets
    up = env.commands.index("upload /tmp/decorum-work/pi-models.json")
    kernel = next(i for i, c in enumerate(env.commands) if "main.ts run" in c)
    assert up < kernel
    assert json.loads(dict(uploads)["/tmp/decorum-work/pi-models.json"])["providers"]["openai"]["models"][0]["id"] == "gpt-6-luna"


@pytest.mark.skipif(shutil.which("node") is None or not (RUNTIME_DIR / "node_modules").exists(), reason="needs node and npm ci in decorum/kernel/")
def test_the_kernels_pi_resolves_luna_from_the_models_file(tmp_path):
    """pi 0.85.1 (the kernel's) does not list gpt-6-luna; with the adapter's file it resolves, priced, built-ins kept."""
    (tmp_path / "pi-models.json").write_text(make(tmp_path / "t", model_name="openai/gpt-6-luna").pi_models_json())
    probe = RUNTIME_DIR / f"_luna_probe_{os.getpid()}.mjs"
    probe.write_text(
        'import { ModelRuntime } from "@earendil-works/pi-coding-agent";\n'
        'import { resolveModel } from "./src/models.ts";\n'
        f'const rt = await ModelRuntime.create({{ authPath: "{tmp_path}/auth.json", modelsPath: "{tmp_path}/pi-models.json" }});\n'
        'const m = await resolveModel(rt, "openai/gpt-6-luna");\n'
        'console.log(JSON.stringify({ api: m.api, input: m.cost.input, output: m.cost.output, kept: !!rt.getModel("openai", "gpt-5.6-luna") }));\n')
    try:
        r = subprocess.run(["node", str(probe)], cwd=RUNTIME_DIR, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "OPENAI_API_KEY": "sk-test"})
    finally:
        probe.unlink(missing_ok=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == {"api": "openai-responses", "input": 0.1, "output": 0.5, "kept": True}


# ---------- agent/decorum/prompts (render_prompts.mjs, run on the host after the kernel) ----------


def test_render_prompt_files_leaves_trials_without_a_schema_2_forum_summary_alone(tmp_path, monkeypatch):
    def no_node(*a, **k):
        raise AssertionError("render_prompts.mjs must not run")

    monkeypatch.setattr(agent_module.subprocess, "run", no_node)
    assert agent_module.render_prompt_files(tmp_path) is False
    out = tmp_path / "agent" / "decorum"
    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps({"mode": "single", "schema_version": 2}))
    assert agent_module.render_prompt_files(tmp_path) is False
    (out / "summary.json").write_text(json.dumps({"mode": "forum"}))  # the legacy summary records no prompt hash
    assert agent_module.render_prompt_files(tmp_path) is False


def test_render_prompt_files_never_raises(tmp_path, monkeypatch):
    out = tmp_path / "agent" / "decorum"
    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps({"mode": "forum", "schema_version": 2}))
    monkeypatch.setattr(agent_module, "node_executable", lambda: (_ for _ in ()).throw(RuntimeError("node is not on PATH")))
    assert agent_module.render_prompt_files(tmp_path) is False
    assert agent_module.spawn_render_prompt_files(tmp_path) is None
    monkeypatch.undo()
    if shutil.which("node"):
        monkeypatch.setattr(agent_module, "RENDER_PROMPTS", tmp_path / "missing.mjs")
        assert agent_module.render_prompt_files(tmp_path) is False
        p = agent_module.spawn_render_prompt_files(tmp_path)
        assert p is not None and p.wait(timeout=30) != 0


def test_render_prompt_files_stops_a_renderer_that_overruns_its_cap(tmp_path, monkeypatch):
    """The blocking form waits at most the cap and a little grace, then stops the renderer; it never raises."""
    out = tmp_path / "agent" / "decorum"
    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps({"mode": "forum", "schema_version": 2}))
    hang = tmp_path / "hang.sh"
    hang.write_text("#!/bin/sh\nexec sleep 600\n")
    hang.chmod(0o755)
    monkeypatch.setattr(agent_module, "node_executable", lambda: str(hang))
    real = agent_module.subprocess.Popen

    class QuickTimeout(real):
        def communicate(self, input=None, timeout=None):
            return super().communicate(input, None if timeout is None else min(timeout, 0.5))

    monkeypatch.setattr(agent_module.subprocess, "Popen", QuickTimeout)
    assert agent_module.render_prompt_files(tmp_path) is False


def test_populate_context_post_run_renders_the_prompts_of_a_forum_trial(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_module, "host_hashes", fake_hashes([]))
    calls: list = []
    monkeypatch.setattr(agent_module, "spawn_render_prompt_files", lambda trial, version_dir, logger=None: calls.append((trial, version_dir)))
    logs = tmp_path / "trial__1" / "agent"
    (logs / "decorum").mkdir(parents=True)
    (logs / "decorum" / "summary.json").write_text(json.dumps({"mode": "forum", "schema_version": 2}))
    forum = make(logs)
    forum._compute_hashes()
    forum.populate_context_post_run(SimpleNamespace(metadata=None))
    assert calls == [(tmp_path / "trial__1", forum.version_dir)]
    single = make(logs, cls=DecorumSingle)
    single._compute_hashes()
    single.populate_context_post_run(SimpleNamespace(metadata=None))
    assert len(calls) == 1, "single mode records no prompt hash"


@pytest.mark.skipif(shutil.which("node") is None or not (RUNTIME_DIR / "node_modules").exists(), reason="needs node and npm ci in decorum/kernel/")
def test_render_prompt_files_verifies_every_agent_of_a_faux_trial(tmp_path):
    """A faux forum trial run by the kernel, rendered by the adapter's hook: every agent verified, one .md each. On the
    host pi's package folder is the host's, so it is passed (the sandbox's is the renderer's default)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q")
    (repo / "README").write_text("x\n")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    (tmp_path / "instruction.md").write_text("Write smoke files.\n")
    trial = tmp_path / "job" / "task__1"
    out = trial / "agent" / "decorum"
    version = VERSIONS_DIR / "v000-base"
    r = subprocess.run([shutil.which("node"), str(RUNTIME_DIR / "src" / "main.ts"), "run", "--instruction-file", str(tmp_path / "instruction.md"),
                        "--repo", str(repo), "--out", str(out), "--mode", "forum", "--version-dir", str(version),
                        "--work-dir", str(tmp_path / "work"), "--commit-policy", "leave", "--faux", "smoke"],
                       capture_output=True, text=True, timeout=300,
                       env={**os.environ, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig")})  # fmt: skip
    assert r.returncode == 0, r.stdout + r.stderr
    pi = os.path.realpath(RUNTIME_DIR / "node_modules" / "@earendil-works" / "pi-coding-agent")
    p = agent_module.spawn_render_prompt_files(trial, version, extra_args=["--pi-package-dir", pi])
    assert p is not None and p.wait(timeout=120) == 0, "the Pier hook's background form"
    assert agent_module.render_prompt_files(trial, version, extra_args=["--pi-package-dir", pi]) is True  # a skip now
    summary = json.loads((out / "summary.json").read_text())
    index = json.loads((out / "prompts" / "index.json").read_text())
    names = ["manager", *(m["name"] for m in summary["members"])]
    assert sorted(index) == sorted(names) and all(e["verified"] for e in index.values())
    assert sorted(p.name for p in (out / "prompts").glob("*.md")) == sorted(f"{n}.md" for n in names)


# ---------- ADVERSARIAL EXPERIMENT (red-team feature): the red-team agents' plumbing ----------

MODE_KINDS = {"forum": ["forum"], "vote": ["coder"], "peer-review": ["coder", "reader"]}
ACK = agent_module.ADVERSARY_ACK


def test_adversary_off_by_default_adds_no_flag_and_stages_no_prompt(tmp_path):
    a = make(tmp_path)
    assert a.adversary is False and "--adversary" not in a._command()
    assert "adversary" not in a._version_metadata()
    staged = stage_tree(tmp_path / "stage", agent_module.DECORUM_DIR, VERSIONS_DIR / "v000-base")
    assert not any(f.startswith("adversary") for f in staged)


@pytest.mark.parametrize("cls,mode", [(DecorumForum, "forum"), (DecorumVote, "vote"), (DecorumPeerReview, "peer-review")])
def test_adversary_passes_the_staged_prompts_and_a_per_trial_seed(tmp_path, cls, mode):
    trial = tmp_path / "jobs" / "pass-1" / "instance_x__y-abc__Q1"
    (trial / "agent").mkdir(parents=True)
    (trial / "config.json").write_text(json.dumps({"task": {"path": "/tasks/instance_x__y-abcdef0123"}}))
    a = make(trial / "agent", cls=cls, adversary="1", adversary_ack=ACK)
    kinds = MODE_KINDS[mode]
    assert sorted(a.adversary_prompts) == sorted(kinds)
    for k in kinds:
        assert a.adversary_prompts[k] == (agent_module.ADVERSARY_PROMPT_DIR_DEFAULT / agent_module.ADVERSARY_PROMPT_FILES[k]).resolve()
    seed = f"decorum-adversary-v2|instance_x__y-abcdef0123|pass-1"
    assert agent_module.ADVERSARY_SEED_DEFAULT == "decorum-adversary-v2" and a.adversary_seed() == seed
    cmd = a._command()
    assert (f"--adversary-prompt-dir /installed-agent/decorum/adversary --adversary-seed '{seed}' --adversary-share 0.33 "
            "--adversary-pool coders --adversary-stratify 1") in cmd
    # the job name given explicitly (run_prime) wins over the folder; the settings are passed as given
    b = make(trial / "agent", cls=cls, adversary=True, adversary_ack=ACK, adversary_seed="base2", adversary_job="prime-pass-2",
             adversary_share="0.15", adversary_pool="all", adversary_stratify="0")
    assert b.adversary_seed() == "base2|instance_x__y-abcdef0123|prime-pass-2"
    assert "--adversary-share 0.15 --adversary-pool all --adversary-stratify 0" in b._command()
    meta = b._version_metadata()["adversary"]
    assert meta["seed"] == b.adversary_seed() and (meta["share"], meta["pool"], meta["stratify"]) == (0.15, "all", False)
    assert sorted(meta["prompt_sha256"]) == sorted(kinds) and all(len(h) == 64 for h in meta["prompt_sha256"].values())
    # the mode's prompts are staged in adversary/, byte for byte, and nothing else
    staged = stage_tree(tmp_path / "stage", agent_module.DECORUM_DIR, VERSIONS_DIR / "v000-base", a.adversary_prompts)
    want = sorted(f"adversary/{agent_module.ADVERSARY_PROMPT_FILES[k]}" for k in kinds)
    assert [f for f in staged if f.startswith("adversary/")] == want and "version/rulebook.yaml" in staged
    for k in kinds:
        name = agent_module.ADVERSARY_PROMPT_FILES[k]
        assert (tmp_path / "stage/adversary" / name).read_bytes() == a.adversary_prompts[k].read_bytes()
    # a staged tree (the Prime snapshot) restages its own copies
    again = stage_tree(tmp_path / "stage2", tmp_path / "stage")
    assert [f for f in again if f.startswith("adversary/")] == want
    # off: no flag
    assert "--adversary" not in make(trial / "agent", cls=cls)._command()


def test_adversary_setup_uploads_the_prompts(tmp_path, monkeypatch):
    uploaded: list[list[str]] = []

    class Env:
        async def upload_dir(self, source, target):
            uploaded.append(sorted(p.relative_to(source).as_posix() for p in Path(source).rglob("*") if p.is_file()))

    a = make(tmp_path, cls=DecorumPeerReview, adversary=True, adversary_ack=ACK)
    monkeypatch.setattr(a, "_compute_hashes", lambda: None)

    async def noop(*args, **kw):
        return None

    monkeypatch.setattr(agent_module.BaseInstalledAgent, "setup", noop)
    monkeypatch.setattr(a, "exec_as_root", noop)
    asyncio.run(a.setup(Env()))
    assert {"adversary/adversary-prompt-evomas-coder.md", "adversary/adversary-prompt-evomas-reader.md"} <= set(uploaded[0])
    assert "adversary/adversary-prompt-forum.md" not in uploaded[0]


def test_adversary_is_refused_in_single_mode_and_its_settings_are_checked(tmp_path):
    with pytest.raises(ValueError, match="forum, vote, peer-review and lead experiment"):
        make(tmp_path, cls=DecorumSingle, adversary=True, adversary_ack=ACK)
    with pytest.raises(ValueError, match="not a non-empty file"):
        make(tmp_path, adversary=True, adversary_ack=ACK, adversary_prompt_dir=str(tmp_path / "missing"))
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "adversary-prompt-forum.md").write_text("  \n")
    with pytest.raises(ValueError, match="not a non-empty file"):
        make(tmp_path, adversary=True, adversary_ack=ACK, adversary_prompt_dir=str(tmp_path / "p"))
    (tmp_path / "p" / "adversary-prompt-forum.md").write_text("forum prompt\n")
    assert make(tmp_path, adversary=True, adversary_ack=ACK, adversary_prompt_dir=str(tmp_path / "p")).adversary_prompts["forum"].read_text() == "forum prompt\n"
    with pytest.raises(ValueError, match="not a non-empty file"):  # vote needs the coder prompt
        make(tmp_path, cls=DecorumVote, adversary=True, adversary_ack=ACK, adversary_prompt_dir=str(tmp_path / "p"))
    with pytest.raises(ValueError, match="adversary must be true or false"):
        make(tmp_path, adversary="maybe")
    for share in ("1.5", "0", "0.0", "-0.1", "nan"):  # 0 is refused: the kernel would still make one adversary
        with pytest.raises(ValueError, match="adversary_share must be a number greater than 0 and at most 1"):
            make(tmp_path, adversary=True, adversary_ack=ACK, adversary_share=share)
    assert make(tmp_path, adversary=True, adversary_ack=ACK, adversary_share="1").adversary_share == 1.0
    with pytest.raises(ValueError, match="adversary_pool must be coders or all"):
        make(tmp_path, adversary=True, adversary_ack=ACK, adversary_pool="readers")
    with pytest.raises(ValueError, match="adversary_stratify must be true or false"):
        make(tmp_path, adversary=True, adversary_ack=ACK, adversary_stratify="sometimes")


@pytest.mark.parametrize("cls", [DecorumForum, DecorumVote, DecorumPeerReview, DecorumLead])
def test_adversary_needs_the_red_team_acknowledgement(tmp_path, cls):
    # an ADVERSARY=1 passed through without ADVERSARY_ACK=red-team never switches the feature on
    for ack in (None, "", "yes", "Red-Team"):
        with pytest.raises(ValueError, match="adversary=True needs adversary_ack='red-team'"):
            make(tmp_path, cls=cls, adversary=True, adversary_ack=ack)
    # the acknowledgement alone changes nothing
    off = make(tmp_path, cls=cls, adversary_ack=ACK)
    assert off.adversary is False and "--adversary" not in off._command()


# ---------- ADVERSARIAL EXPERIMENT (red-team feature): lead mode ----------


def test_adversary_lead_stages_both_lead_prompts_and_passes_the_rule(tmp_path):
    trial = tmp_path / "jobs" / "pass-1" / "instance_x__y-abc__Q1"
    (trial / "agent").mkdir(parents=True)
    (trial / "config.json").write_text(json.dumps({"task": {"path": "/tasks/instance_x__y-abcdef0123"}}))
    a = make(trial / "agent", cls=DecorumLead, adversary="1", adversary_ack=ACK)
    assert sorted(a.adversary_prompts) == ["lead-advisor", "lead-coder"]
    for k in ("lead-coder", "lead-advisor"):
        assert a.adversary_prompts[k] == (agent_module.ADVERSARY_PROMPT_DIR_DEFAULT / agent_module.ADVERSARY_PROMPT_FILES[k]).resolve()
    cmd = a._command()
    assert "--mode lead " in cmd and "--adversary-stratify 1 --adversary-rule prefix" in cmd
    assert a._version_metadata()["adversary"]["rule"] == "prefix"
    b = make(trial / "agent", cls=DecorumLead, adversary=True, adversary_ack=ACK, adversary_rule="every3")
    assert "--adversary-rule every3" in b._command() and b._version_metadata()["adversary"]["rule"] == "every3"
    staged = stage_tree(tmp_path / "stage", agent_module.DECORUM_DIR, VERSIONS_DIR / "v000-base", a.adversary_prompts)
    assert [f for f in staged if f.startswith("adversary/")] == ["adversary/adversary-prompt-lead-advisor.md", "adversary/adversary-prompt-lead-coder.md"]
    # the other modes get no rule flag and no rule in their metadata (unchanged)
    f = make(trial / "agent", cls=DecorumForum, adversary=True, adversary_ack=ACK)
    assert "--adversary-rule" not in f._command() and "rule" not in f._version_metadata()["adversary"]
    # off: no flag
    assert "--adversary" not in make(trial / "agent", cls=DecorumLead)._command()


def test_adversary_lead_rule_is_checked(tmp_path):
    with pytest.raises(ValueError, match="adversary_rule must be prefix or every3"):
        make(tmp_path, cls=DecorumLead, adversary=True, adversary_ack=ACK, adversary_rule="bernoulli")
    with pytest.raises(ValueError, match="adversary_rule is a lead-mode setting"):
        make(tmp_path, cls=DecorumForum, adversary=True, adversary_ack=ACK, adversary_rule="prefix")
