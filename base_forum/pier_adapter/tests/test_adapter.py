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
from decorum_pier.agent import RUNTIME_DIR, DecorumForum, DecorumPeerReview, DecorumSingle, DecorumVote, _evomas_metadata, stage_tree
from decorum_pier.atif import build_trajectory


def make(tmp_path: Path, cls=DecorumForum, **kw):
    kw.setdefault("model_name", "moonshotai/kimi-k3")
    if cls in (DecorumForum, DecorumVote, DecorumPeerReview):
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


def test_command_carries_both_models_and_the_rulebook(tmp_path):
    cmd = make(tmp_path, authority_thinking="max")._command()
    assert "--mode forum" in cmd
    assert "--authority-model moonshotai/kimi-k3" in cmd
    assert "--worker-model moonshotai/kimi-k2.7-code" in cmd
    assert "--authority-thinking max" in cmd
    assert "--rulebook /installed-agent/decorum/rulebook.yaml" in cmd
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
    assert "--min-workers" not in make(tmp_path)._command()
    cmd = make(tmp_path, min_workers="2", max_workers=5, max_live_workers="3", budget_usd="7.5")._command()
    assert "--min-workers 2 --max-workers 5 --max-live-workers 3 --budget-usd 7.5" in cmd
    with pytest.raises(ValueError, match="min_workers must be a whole number"):
        make(tmp_path, min_workers="2.5")
    with pytest.raises(ValueError, match="budget_usd must be a number"):
        make(tmp_path, budget_usd="lots")
    for bad in ("inf", "nan", True):
        with pytest.raises(ValueError, match="must be a number"):
            make(tmp_path, max_workers=bad)
    assert "--budget-usd 1234567 " in make(tmp_path, budget_usd=1234567)._command() + " "  # no rounding


def test_configuration_errors_are_named(tmp_path):
    with pytest.raises(ValueError, match="worker_model"):
        DecorumForum(logs_dir=tmp_path, model_name="moonshotai/kimi-k3")
    with pytest.raises(ValueError, match="-m provider/model-id"):
        DecorumForum(logs_dir=tmp_path, worker_model="moonshotai/kimi-k2.7-code")
    with pytest.raises(ValueError, match="No rulebook 'nope'.*base-0"):
        make(tmp_path, rulebook="nope")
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
            "versions/v000-base0/rulebook.yaml": "visibility: all\n",
            "versions/v000-base0/rules/posting.ts": "// rule\n",
            "versions/v000-base0/rules/posting.test.ts": "// rule test\n",
            "versions/v001-other/rules/x.ts": "// another version: not staged before M3\n",
        }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    (root / "kernel/node_modules/pkg").mkdir(parents=True)
    (root / "kernel/node_modules/pkg/index.js").write_text("not staged")
    return root


STAGED = [
    "kernel/package.json",
    "kernel/src/main.ts",
    "kernel/src/modes/evomas.ts",
    "kernel/src/rulebook.ts",
    "kernel/src/templates/manager.njk",
    "kernel/src/tools/shared.ts",
]
STAGED_VERSION = [
    "versions/v000-base0/rulebook.yaml",
    "versions/v000-base0/rules/posting.test.ts",
    "versions/v000-base0/rules/posting.ts",
]


def test_stage_tree_is_recursive_includes_non_typescript_files_and_the_version_folder(tmp_path):
    decorum = fake_decorum(tmp_path / "decorum")
    assert stage_tree(tmp_path / "stage", decorum) == sorted(STAGED + STAGED_VERSION)
    assert (tmp_path / "stage/kernel/src/templates/manager.njk").read_text() == "{{ not typescript }}\n"


def test_stage_tree_without_a_version_folder_stages_the_kernel_alone(tmp_path):
    decorum = fake_decorum(tmp_path / "decorum", version=False)
    assert stage_tree(tmp_path / "stage", decorum) == STAGED


def test_stage_tree_of_the_repository_stages_every_kernel_source_file(tmp_path):
    src = RUNTIME_DIR / "src"
    expected = {f"kernel/src/{p.relative_to(src).as_posix()}" for p in src.rglob("*") if p.is_file()} | {"kernel/package.json"}
    version = RUNTIME_DIR.parent / "versions/v000-base0"
    expected |= {f"versions/v000-base0/{p.relative_to(version).as_posix()}" for p in version.rglob("*") if p.is_file()}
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


def test_setup_uploads_the_staged_tree_and_links_node_modules_under_the_kernel(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_module, "DECORUM_DIR", fake_decorum(tmp_path / "decorum"))
    forum = make(tmp_path / "logs")
    env = FakeEnvironment(forum.name(), tmp_path / "uploaded")
    asyncio.run(forum.setup(env))
    uploaded = sorted(p.relative_to(env.uploaded).as_posix() for p in env.uploaded.rglob("*") if p.is_file())
    assert uploaded == sorted(STAGED + STAGED_VERSION + ["rulebook.yaml"])
    link = env.commands[-1]
    assert "ln -sfn /opt/decorum/deps/node_modules /installed-agent/decorum/kernel/node_modules" in link
    assert "import('/installed-agent/decorum/kernel/src/rulebook.ts')" in link
    assert "loadRulebook('/installed-agent/decorum/rulebook.yaml')" in link
    assert forum._command().startswith("/opt/decorum/node/bin/node /installed-agent/decorum/kernel/src/main.ts run ")


def test_decorum_root_locates_the_kernel_and_the_rulebooks(tmp_path):
    code = "from decorum_pier import agent as a; print(a.RUNTIME_DIR); print(a.RULEBOOKS_DIR)"
    clean = {k: v for k, v in os.environ.items() if k not in ("DECORUM_ROOT", "DECORUM_BASE_FORUM_DIR")}
    run = lambda env: subprocess.run([sys.executable, "-c", code], env={**clean, **env}, capture_output=True, text=True, check=True).stdout.split()
    default = run({})
    assert Path(default[0]) == Path(__file__).resolve().parents[3] / "decorum" / "kernel"
    assert Path(default[1]) == Path(__file__).resolve().parents[2] / "rulebooks"
    assert run({"DECORUM_ROOT": str(tmp_path)}) == [str(tmp_path / "decorum/kernel"), str(tmp_path / "base_forum/rulebooks")]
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
        ["node", str(RUNTIME_DIR / "src" / "main.ts"), "run", "--instruction", "Write smoke files.", "--repo", str(repo),
         "--out", str(out), "--faux", "smoke", "--work-dir", str(tmp_path / "work")],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    summary = json.loads((out / "summary.json").read_text())
    t = build_trajectory(summary, out, agent_name="decorum-forum", version="test")
    Trajectory.model_validate(t.to_json_dict())  # the schema Pier's viewer reads
    assert t.agent.model_name == "faux/authority"
    assert [s.trajectory_id for s in t.subagent_trajectories or []] == ["w1", "w2", "w3"]
    assign = next(st for st in t.steps if st.tool_calls and st.tool_calls[0].function_name == "assign_workers")
    refs = assign.observation.results[0].subagent_trajectory_ref
    assert [r.trajectory_id for r in refs] == ["w1", "w2", "w3"]
    assert t.final_metrics.total_cost_usd == pytest.approx(summary["cost_usd"])
    assert t.final_metrics.extra["end_reason"] == "authority_done"
    assert t.final_metrics.total_steps == sum(len(x.steps) for x in [t, *t.subagent_trajectories])
