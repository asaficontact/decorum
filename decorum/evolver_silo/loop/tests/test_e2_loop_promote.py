"""Q-E2-16 (07): manual promotion (02 section 10, EA-33 to EA-35), in the temporary git checkout of the test tree,
never the real repository. Run `r1` flags `c004` (three no-change rounds first); the rounds commit nothing; after
them `promote c004` makes one commit on `evolver/main` holding only `decorum/evolver_silo/versions/v004-r1/`
(this arm's versions live beside its base, outside `decorum/versions/`; loop/promote.py). `promote` is one of the
commands of the preregistered protocol this arm has not ported (docs/PRDs/evolver-silo/PLAN.md section 8); this
test holds because the command copies a version folder whatever it holds."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess

from e1_support import GIT_ENV, Env, config, ready, scenario
from loop import evolve, hashes
from loop.archive import Archive

ROUNDS = [{"proposer": {"knobs": ["no_change"]}}] * 3 + [{}]


def git(tree, *argv) -> str:
    return subprocess.run(["git", "-C", str(tree), *argv], capture_output=True, text=True, check=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def test_q_e2_16_manual_promotion(tmp_path, monkeypatch, capsys):
    for key, value in (("GIT_AUTHOR_NAME", "operator"), ("GIT_COMMITTER_NAME", "operator"),
                       ("GIT_AUTHOR_EMAIL", "operator@example.invalid"),
                       ("GIT_COMMITTER_EMAIL", "operator@example.invalid"), *GIT_ENV.items()):
        monkeypatch.setenv(key, value)
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 4}), scenario(rounds=ROUNDS))
    git(env.tree, "checkout", "-q", "-b", "evolver/main")
    start = git(env.tree, "rev-parse", "HEAD")

    assert env.evolve("run", "--rounds", "4") == 0  # the rounds are still running: no state.stop
    assert env.decision("c004")["outcome"] == "flagged" and env.state()["stop"] is None
    assert git(env.tree, "rev-parse", "HEAD") == start  # RECORD committed nothing
    assert not (env.tree / "decorum/evolver_silo/versions/v004-r1").exists()
    assert set(env.state()) == set(json.loads((env.run_dir / "state.json").read_text()))
    assert not [k for k in env.state() if "promot" in k]
    assert env.evolve("promote", "c004") == evolve.ENV
    assert "state.stop is not set" in capsys.readouterr().err
    assert env.evolve("run") == 0 and env.state()["stop"]["reason"] == "max_rounds"

    # failed preconditions: exit 2, nothing changed
    dest = env.tree / "decorum/evolver_silo/versions/v004-r1"
    git(env.tree, "checkout", "-q", "-b", "other")
    assert env.evolve("promote", "c004") == evolve.ENV
    git(env.tree, "checkout", "-q", "evolver/main")
    assert env.evolve("promote", "c001") == evolve.ENV  # rejected:no_change
    assert env.evolve("promote", "c000") == evolve.ENV
    dest.mkdir()
    assert env.evolve("promote", "c004") == evolve.ENV
    dest.rmdir()
    base = env.tree / "decorum/evolver_silo/versions/v000-silo-base"
    base.rename(base.with_name("moved"))
    assert env.evolve("promote", "c004") == evolve.ENV  # the parent's folder is missing
    base.with_name("moved").rename(base)
    rulebook = env.run_dir / "candidates/c004/version/rulebook.py"
    original = rulebook.read_bytes()
    rulebook.write_bytes(original + b"\n# edited\n")
    assert env.evolve("promote", "c004") == evolve.ENV  # the archived copy no longer has its hash
    rulebook.write_bytes(original)
    lock = env.tree / ".git" / "index.lock"
    lock.write_text("")
    assert env.evolve("promote", "c004") == evolve.ENV  # git fails
    assert "git failed" in capsys.readouterr().err
    lock.unlink()
    assert git(env.tree, "rev-parse", "HEAD") == start and not dest.exists()
    assert git(env.tree, "status", "--porcelain", "--", "decorum/versions", "decorum/evolver_silo/versions") == ""
    assert env.meta("c004")["promotion"] == {"state": "none", "commit": None}

    assert env.evolve("promote", "c004") == 0
    commit = git(env.tree, "rev-parse", "HEAD")
    assert git(env.tree, "rev-parse", f"{commit}~1") == start and git(env.tree, "rev-parse", "--abbrev-ref",
                                                                       "HEAD") == "evolver/main"
    changed = git(env.tree, "show", "--name-only", "--format=", commit).splitlines()
    assert sorted(changed) == [f"decorum/evolver_silo/versions/v004-r1/{f}"
                               for f in ("manifest.json", "rulebook.py", "wiring.json")]
    title, body = git(env.tree, "log", "-1", "--format=%s"), git(env.tree, "log", "-1", "--format=%b")
    meta, state = env.meta("c004"), env.state()
    assert title == "evolver: flag v004-r1 (c004, parent v000-silo-base, run r1)"
    assert body.strip() == (f"version_sha256: {meta['version_sha256']}  parent_sha256: "
                            f"{env.meta('c000')['version_sha256']}  kernel_sha256: {state['kernel_sha256']}  "
                            "score: 20 (1 fresh pass)")
    manifest = json.loads((dest / "manifest.json").read_text())
    assert manifest == json.loads((env.run_dir / "candidates/c004/version/manifest.json").read_text())
    assert manifest["scores"] == [] and hashes.hash_version(dest) == meta["version_sha256"]
    assert meta["promotion"] == {"state": "done", "commit": commit}
    assert [e["candidate"] for e in env.log() if e["event"] == "promote"] == ["c004"]

    Archive(env.run_dir).update("c004", promotion={"state": "none", "commit": None})
    assert env.evolve("promote", "c004") == 0  # a repeat: no new commit, the promotion recorded
    assert git(env.tree, "rev-parse", "HEAD") == commit and env.meta("c004")["promotion"]["commit"] == commit

    again = Env(tmp_path, monkeypatch, config(tmp_path), run="r1-again")
    assert again.evolve("init") == evolve.ENV and not again.run_dir.exists()  # v*-r1 exists now (EA-33)


def test_q_e2_16_a_setup_run_refuses_promote(tmp_path, monkeypatch, capsys):
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run") == 0 and env.decision("c001")["outcome"] == "flagged"
    frozen = env.run_dir / "config.yaml"
    os.chmod(frozen, 0o644)
    frozen.write_text(frozen.read_text().replace("kind: main", "kind: setup"))
    # as if init had frozen a setup configuration (an edited copy alone is refused first, 02 section 5.1)
    Archive(env.run_dir).update_state(config_sha256=hashlib.sha256(frozen.read_bytes()).hexdigest())
    assert env.evolve("promote", "c001") == evolve.ENV
    assert "setup run" in capsys.readouterr().err
