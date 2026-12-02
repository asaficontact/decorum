"""render_prompts.mjs: each agent's exact system prompt saved into a forum trial, verified against summary.json's
system_prompt_sha256. The end-to-end tests run one faux forum trial with the real kernel (main.ts run --faux smoke,
with --set limits.usd_per_trial=3 as the Prime and Pier launchers pass it) and render its prompts on this host, where
pi's package folder is the host's (--pi-package-dir) rather than the sandbox's."""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parents[1]
KERNEL = ROOT / "decorum" / "kernel"
RENDER = SCRIPTS / "render_prompts.mjs"
VERSION = ROOT / "decorum" / "versions" / "v000-base"
PI_DIR = KERNEL / "node_modules" / "@earendil-works" / "pi-coding-agent"
NODE = shutil.which("node")

needs_kernel = pytest.mark.skipif(NODE is None or not PI_DIR.exists(), reason="needs node and npm ci in decorum/kernel/")


def render(*args, check=True, env=None):
    r = subprocess.run([NODE, str(RENDER), *map(str, args), "--pi-package-dir", os.path.realpath(PI_DIR)],
                       capture_output=True, text=True, timeout=300, env=env)
    if check:
        assert r.returncode == 0, r.stdout + r.stderr
    return r


def node_eval(code):
    """Run an ES module snippet that imports render_prompts.mjs as `rp`; returns its JSON output."""
    src = f"import * as rp from {json.dumps(RENDER.as_uri())};\n{code}"
    r = subprocess.run([NODE, "--input-type=module", "-e", src], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.fixture(scope="module")
def faux_trial(tmp_path_factory):
    """One finished faux forum trial: <trial>/agent/decorum with summary.json, forum.jsonl and sessions/."""
    base = tmp_path_factory.mktemp("faux")
    repo = base / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q")
    (repo / "README").write_text("x\n")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    (base / "instruction.md").write_text("Write smoke files.\n")
    trial = base / "job" / "task__abc"
    out = trial / "agent" / "decorum"
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(base / "gitconfig")}
    r = subprocess.run([NODE, str(KERNEL / "src" / "main.ts"), "run", "--instruction-file", str(base / "instruction.md"),
                        "--repo", str(repo), "--out", str(out), "--mode", "forum", "--version-dir", str(VERSION),
                        "--work-dir", str(base / "work"), "--commit-policy", "leave", "--faux", "smoke",
                        "--set", "limits.usd_per_trial=3", "--wall-clock-sec", "600"],
                       capture_output=True, text=True, timeout=300, env=env)  # fmt: skip
    assert r.returncode == 0, r.stdout + r.stderr
    (trial / "result.json").write_text("{}\n")
    (base / "job" / "result.json").write_text("{}\n")  # a job folder has a result.json of its own
    return trial


@pytest.fixture
def trial(faux_trial, tmp_path):
    dst = tmp_path / "job" / faux_trial.name
    shutil.copytree(faux_trial, dst)
    (tmp_path / "job" / "result.json").write_text("{}\n")
    return dst


def prompts(trial):
    return trial / "agent" / "decorum" / "prompts"


def summary(trial):
    return json.loads((trial / "agent" / "decorum" / "summary.json").read_text())


@needs_kernel
def test_every_agent_of_a_faux_trial_is_reconstructed_byte_for_byte(trial):
    r = render(trial)
    s = summary(trial)
    index = json.loads((prompts(trial) / "index.json").read_text())
    agents = {"manager": s["manager"]["system_prompt_sha256"], **{m["name"]: m["system_prompt_sha256"] for m in s["members"]}}
    assert index == {name: {"sha256": h, "verified": True} for name, h in agents.items()}
    for name, h in agents.items():
        text = (prompts(trial) / f"{name}.md").read_bytes()
        assert hashlib.sha256(text).hexdigest() == h
    manager = (prompts(trial) / "manager.md").read_text()
    assert manager.startswith("You are an expert coding assistant operating inside pi")
    assert "<!-- decorum-agent: manager role: manager -->" in manager
    # the kernel tells agents the version's own spend limit, not the --set one (see guideCandidates)
    assert "spent $10 on model calls" in manager and s["rulebook"]["limits"]["usd_per_trial"] == 3
    assert f"{len(agents)}/{len(agents)} agents verified in 1 trials" in r.stdout


@needs_kernel
def test_a_job_folder_is_expanded_and_a_rerun_skips_verified_trials(trial):
    job = trial.parent
    render(job)
    before = {p.name: p.stat().st_mtime_ns for p in prompts(trial).iterdir()}
    r = render(job)
    assert "in 0 trials" in r.stdout and "skipped 1 already verified" in r.stdout
    assert {p.name: p.stat().st_mtime_ns for p in prompts(trial).iterdir()} == before
    assert "in 1 trials" in render(job, "--force").stdout


@needs_kernel
def test_an_agent_whose_hash_does_not_match_gets_no_md_file(trial):
    render(trial)
    assert (prompts(trial) / "m2.md").exists()
    path = trial / "agent" / "decorum" / "summary.json"
    s = summary(trial)
    s["members"][1]["system_prompt_sha256"] = "0" * 64
    path.write_text(json.dumps(s))
    render(trial)  # not every agent was verified any more after the edit: rendered again, even without --force
    index = json.loads((prompts(trial) / "index.json").read_text())
    assert index["m2"]["verified"] is False and index["m2"]["sha256"] == "0" * 64
    assert index["m2"]["reason"].startswith("reconstruction hashes to ")
    assert not (prompts(trial) / "m2.md").exists(), "an unverified prompt is never written as .md"
    assert index["m1"]["verified"] is True and (prompts(trial) / "m1.md").exists()


@needs_kernel
def test_a_version_whose_hash_differs_is_refused(trial, tmp_path):
    other = tmp_path / "v000-edited"
    shutil.copytree(VERSION, other)
    (other / "playbook" / "member.md").write_text((other / "playbook" / "member.md").read_text() + "\nOne more line.\n")
    path = trial / "agent" / "decorum" / "summary.json"
    s = summary(trial)
    s["version"]["sha256"] = "f" * 64
    path.write_text(json.dumps(s))
    render(trial, "--version-dir", other)
    index = json.loads((prompts(trial) / "index.json").read_text())
    assert all(e["verified"] is False and "no version folder matches version_sha256" in e["reason"] for e in index.values())
    assert [p.name for p in prompts(trial).iterdir()] == ["index.json"]


@needs_kernel
def test_a_trial_without_summary_or_outside_forum_mode_is_left_alone(trial, tmp_path):
    bare = tmp_path / "bare__1"
    (bare / "agent" / "decorum").mkdir(parents=True)
    (bare / "result.json").write_text("{}\n")
    single = tmp_path / "single__1"
    (single / "agent" / "decorum").mkdir(parents=True)
    (single / "agent" / "decorum" / "summary.json").write_text(json.dumps({"mode": "single"}))
    r = render(bare, single)
    assert "1 not forum mode; 1 without summary.json" in r.stdout
    assert not (bare / "agent" / "decorum" / "prompts").exists() and not (single / "agent" / "decorum" / "prompts").exists()


@needs_kernel
def test_no_scratch_folder_is_left_behind(trial, tmp_path):
    """The kernel work folders and pi agent dirs (render-prompts-* under the temp dir) are removed after a run, after
    a run cut short by --timeout-sec, and after SIGTERM."""
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(tmp)}
    render(trial, "--force", env=env)
    assert json.loads((prompts(trial) / "index.json").read_text())["manager"]["verified"] is True
    assert list(tmp.iterdir()) == []
    r = render(trial, "--force", "--timeout-sec", "0.001", env=env)
    assert "stopped after 0.001 s" in r.stderr
    assert list(tmp.iterdir()) == []
    p = subprocess.Popen([NODE, str(RENDER), str(trial), "--force", "--pi-package-dir", os.path.realpath(PI_DIR)],
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for _ in range(200):  # until the kernel's work folder exists, then stop it
        if any(tmp.iterdir()) or p.poll() is not None:
            break
        subprocess.run(["sleep", "0.05"])
    p.terminate()
    p.communicate(timeout=60)
    assert list(tmp.iterdir()) == []


@needs_kernel
def test_bad_arguments_exit_2():
    r = render("--nope", check=False)
    assert r.returncode == 2 and "unknown flag --nope" in r.stderr


@needs_kernel
def test_trial_and_job_detection(tmp_path):
    job = tmp_path / "job"
    (job / "a__1" / "agent" / "decorum").mkdir(parents=True)
    (job / "a__1" / "agent" / "decorum" / "summary.json").write_text("{}")
    (job / "b__2").mkdir()
    (job / "b__2" / "result.json").write_text("{}")
    (job / "notatrial").mkdir()
    (job / "result.json").write_text("{}")
    got = node_eval(f"console.log(JSON.stringify([rp.trialDirs([{json.dumps(str(job))}]), rp.trialDirs([{json.dumps(str(job / 'b__2'))}])]))")
    assert got == [[str(job / "a__1"), str(job / "b__2")], [str(job / "b__2")]]


@needs_kernel
def test_set_entries_and_guide_limits():
    got = node_eval(
        "const s = rp.setEntries({'limits.usd_per_trial': 3, 'forum.team.max': 4, 'forum.workspace': 'isolated'});\n"
        "const v = {rulebook: {limits: {usd_per_trial: 3, wall_clock_sec: 2880}}};\n"
        "const base = {rulebook: {limits: {usd_per_trial: 10, wall_clock_sec: 2880}}};\n"
        "const g = rp.guideCandidates({rulebook: {limits: {usd_per_trial: 3, wall_clock_sec: 600}}}, v, base);\n"
        "console.log(JSON.stringify({s, g}));"
    )
    assert got["s"] == ["limits.usd_per_trial=3", "forum.team.max=4", 'forum.workspace="isolated"']
    assert got["g"][0] == {"usd_per_trial": 10, "wall_clock_sec": 600}
    assert {"usd_per_trial": 3, "wall_clock_sec": 600} in got["g"]


@needs_kernel
def test_an_added_members_persona_comes_from_the_managers_amend_plan_call(tmp_path):
    out = tmp_path / "agent" / "decorum"
    (out / "sessions" / "manager").mkdir(parents=True)
    call = {"type": "toolCall", "name": "amend_plan", "arguments": {"add_members": [{"name": "m5", "role_card": "reviewer", "persona": "  A careful reviewer. "}]}}
    lines = [{"type": "session"}, {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}, call]}}]
    (out / "sessions" / "manager" / "s.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    events = [
        {"kind": "plan_submitted", "plan": {"team": [{"name": "m1", "role_card": "implementer", "persona": "P1"}]}},
        {"kind": "member_spawned", "member": "m1", "role_card": "implementer", "cwd": "/app", "branch": None},
        {"kind": "member_spawned", "member": "m5", "role_card": "reviewer", "cwd": "/app", "branch": None},
    ]
    got = node_eval(
        f"const am = rp.amendMembers({json.dumps(str(tmp_path))}, 'sessions/manager/s.jsonl');\n"
        f"const sp = rp.memberSpawns({json.dumps(events)}, am);\n"
        "console.log(JSON.stringify({am, sp: Object.fromEntries(sp)}));"
    )
    assert got["am"] == [{"name": "m5", "persona": "A careful reviewer."}]
    assert got["sp"]["m1"] == [{"role_card": "implementer", "cwd": "/app", "branch": None, "personas": ["P1"]}]
    assert got["sp"]["m5"][0]["personas"] == ["A careful reviewer.", None]


def test_run_prime_renders_after_the_sync_and_never_raises(tmp_path, monkeypatch):
    """run_prime.py's hook: render_prompt_files on the trial (with the job's .runtime version) when summary.json is
    there; nothing without it; an exception is reported, not raised."""
    sys.path.insert(0, str(SCRIPTS))
    try:
        import run_prime as rp
    finally:
        sys.path.pop(0)
    from decorum_pier import agent as agent_module
    calls = []
    monkeypatch.setattr(agent_module, "render_prompt_files", lambda trial, version_dir: calls.append((trial, version_dir)) or True)
    runner = NS(redact=lambda text, limit=3000: text)
    trial = tmp_path / "t__1"
    asyncio.run(rp.Coordinator.render_prompts(runner, trial, tmp_path / ".runtime"))
    assert calls == []
    (trial / "agent" / "decorum").mkdir(parents=True)
    (trial / "agent" / "decorum" / "summary.json").write_text("{}")
    asyncio.run(rp.Coordinator.render_prompts(runner, trial, tmp_path / ".runtime"))
    assert calls == [(trial, tmp_path / ".runtime" / "version")]

    def boom(*a):
        raise RuntimeError("no node")

    monkeypatch.setattr(agent_module, "render_prompt_files", boom)
    asyncio.run(rp.Coordinator.render_prompts(runner, trial, tmp_path / ".runtime"))
