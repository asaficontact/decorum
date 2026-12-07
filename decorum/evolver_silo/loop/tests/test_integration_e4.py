"""E4 in the loop (02 sections 4 and 9; EA-31, EA-32, EA-44, EA-47, EA-48; 07 Q-E4-3, Q-E4-6 and Q-E4-9 at loop
level, Q-E2-12's `void:evidence_modified`): every round builds a real exported workspace with `workspace.create`, the
proposer (fake, or E4's session with a stand-in CLI) acts on it, and the host reads it back only through
`workspace.py`. Free: no network, no key, no Docker; the process table is stubbed (`fixtures/e4/guard.py`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from e1_support import EVOLVER, NEVER, Env, config, make_tree, ready, scenario
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from loop import evolve, order_gate
from loop import proposer as proposer_lib
from loop.archive import read_json
from loop.fake import proposer as fake_proposer


def watch_sessions(monkeypatch) -> list[dict]:
    """Record what each fake session saw of its workspace."""
    seen: list[dict] = []
    run, repair = fake_proposer.FakeProposer.run, fake_proposer.FakeProposer.repair

    def run_and_look(self, ws, context, launch):
        seen.append({"turn": 1, "ws": ws, "launch": launch, "entries": sorted(p.name for p in ws.path.iterdir()),
                     "versions": sorted(p.name for p in ws.versions.iterdir()),
                     "evidence": sorted(p.name for p in (ws.evidence / "candidates").iterdir()),
                     "commits": subprocess.run(["git", "-C", str(ws.repo), "rev-list", "--all", "--count"],
                                               capture_output=True, text=True).stdout.strip(),
                     "task": (ws.path / "TASK.md").read_text()})
        return run(self, ws, context, launch)

    def repair_and_look(self, ws, context, launch, session_id, check_result):
        handed = Path(check_result).read_bytes()
        result = repair(self, ws, context, launch, session_id, check_result)
        seen.append({"turn": 2, "ws": ws, "session_id": session_id, "handed": handed,
                     "written": (ws.out / "check-result.json").read_bytes()})
        return result

    monkeypatch.setattr(fake_proposer.FakeProposer, "run", run_and_look)
    monkeypatch.setattr(fake_proposer.FakeProposer, "repair", repair_and_look)
    return seen


def test_a_round_runs_in_a_real_exported_workspace(tmp_path, monkeypatch):
    """EA-47, EA-45: the fake proposer works in the workspace `workspace.create` built (one commit, the parent and
    the child only, the finished candidates as evidence, TASK.md as rendered and kept under host/); after the session
    the host writes the evidence digest, the snapshot, the outputs, `workspace.diff` and `diff-guard-1.json`, and
    `meta.proposer.baseline_commit`; RECORD removes the workspace and its host-side baseline copy."""
    seen = watch_sessions(monkeypatch)
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run") == evolve.OK and env.decision("c001")["outcome"] == "flagged"
    first = seen[0]
    ws = first["ws"]
    assert first["entries"] == ["TASK.md", "behaviour.py", "evidence", "home", "out", "render_session.py", "repo",
                                "tmp"]
    assert first["versions"] == ["v000-silo-base", "v001-r1"] and first["evidence"] == ["c000"]
    assert first["commits"] == "1"
    proposer_dir = env.run_dir / "host" / "c001" / "proposer"
    assert first["task"] == (proposer_dir / "TASK.md").read_text()
    assert "v001-r1" in first["task"] and NEVER[0] in first["task"] and "{" + "failure_digest}" not in first["task"]
    assert env.meta("c001")["proposer"]["baseline_commit"] == ws.baseline_commit
    for name in ("evidence-digest.json", "workspace.diff", "diff-guard-1.json", "result-1.json", "failure-digest.md"):
        assert (proposer_dir / name).is_file(), name
    diff = (proposer_dir / "workspace.diff").read_text()  # the good patch adds a rule, and names it in the manifest
    assert "+++ b/decorum/versions/v001-r1/rulebook.py" in diff and "+def hear_before_finalize(event, view):" in diff
    assert "+++ b/decorum/versions/v001-r1/manifest.json" in diff and "v001-r1/wiring.json" not in diff
    assert read_json(proposer_dir / "diff-guard-1.json")["findings"] == []
    assert env.meta("c001")["isolation_level"] == "container"  # a fake proposer records the configured level
    assert first["launch"].level == "container" and first["launch"].phase == "rounds"
    assert not ws.path.exists() and not ws.baseline_dir.exists()


def test_q_e2_12_evidence_modified_voids_the_round_and_stops_the_run(tmp_path, monkeypatch):
    """EA-32 e, Q-E4-3, Q-E2-12: a session that edits `evidence/` gives `void:evidence_modified` (the last of the 32
    outcome strings), its spend stays, the run stops with exit 2 for the operator; the archive's own files were
    never reached (the evidence is a copy without a container)."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 3}),
                scenario(proposer={"knobs": ["modify_evidence"]}))
    assert env.evolve("run") == evolve.ENV
    decision = env.decision("c001")
    assert decision["outcome"] == "void:evidence_modified" and decision["stage"] == "propose"
    assert [e["id"] for e in env.spend()["entries"] if e["candidate"] == "c001"] == ["c001:proposer:1"]
    assert "edited by the proposer" not in (env.run_dir / "history.md").read_text()
    assert env.state()["round"] == 1 and env.state()["current"] is None
    assert not (env.run_dir / "candidates" / "c001" / "version").exists()
    assert any(e["event"] == "evidence_modified" for e in env.log())


def test_q_e4_3_hook_requests_are_copied_and_filed_at_record_never_a_finding(tmp_path, monkeypatch):
    """EA-44: `out/hook-requests/<slug>.md` is copied to `host/<id>/proposer/hook-requests/` and filed at RECORD
    as `decorum/evolver/hook-requests/<date>-<slug>.md` in the main checkout (committed later by `promote`); it is
    never a finding. A file the session writes under `repo/decorum/evolver/hook-requests/` is `outside_child`."""
    body = "# A hook request\n\nPlease add a hook before merge.\n"
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"hook_requests": {"merge-hook.md": body}}))
    assert env.evolve("run") == evolve.OK and env.decision("c001")["outcome"] == "flagged"
    assert (env.run_dir / "host/c001/proposer/hook-requests/merge-hook.md").read_text() == body
    date = env.decision("c001")["decided_at"][:10]
    filed = env.tree / "decorum" / "evolver" / "hook-requests" / f"{date}-merge-hook.md"
    assert filed.read_text() == body
    assert any(e["event"] == "hook_requests_filed" for e in env.log())

    run = fake_proposer.FakeProposer.run

    def into_repo(self, ws, context, launch):
        result = run(self, ws, context, launch)
        target = ws.repo / "decorum" / "evolver"
        os.chmod(target, 0o755)
        (target / "hook-requests").mkdir()
        (target / "hook-requests" / "x.md").write_text("in the wrong place\n")
        return result

    monkeypatch.setattr(fake_proposer.FakeProposer, "run", into_repo)
    other = ready(tmp_path / "other", monkeypatch, config(tmp_path / "other", stop={"max_rounds": 1}))
    assert other.evolve("run") == evolve.OK
    decision = other.decision("c001")
    assert decision["outcome"] == "rejected:outside_child"
    records = read_json(other.run_dir / "candidates/c001/stage0/check-result.json")
    assert any(r["code"] == "outside_child" and "hook-requests" in (r["file"] or "") for r in records)


def test_q_e4_3_an_unarchived_entry_in_the_child_is_a_guard_finding(tmp_path, monkeypatch):
    """G0.4 through the guard: a file the version folder does not hold is not archived by the snapshot; the guard's
    `forbidden_file` record reaches stage 0 and rejects on try 2."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"knobs": ["forbidden_file"]}))
    assert env.evolve("run") == evolve.OK
    assert env.decision("c001")["outcome"] == "rejected:forbidden_file"
    assert not (env.run_dir / "candidates/c001/version/notes.md").exists()


def test_q_e4_6_repair_turn_gets_stage0_result_byte_for_byte_never_through_a_link(tmp_path, monkeypatch):
    """Q-E4-6: the repair turn resumes the same session with `stage0/check-result.json` written to
    `out/check-result.json` by the proposer module (no host copy through a link the session planted there)."""
    seen = watch_sessions(monkeypatch)
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched\n")
    run = fake_proposer.FakeProposer.run

    def plant(self, ws, context, launch):
        result = run(self, ws, context, launch)
        (ws.out / "check-result.json").symlink_to(outside)
        return result

    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(proposer={"patch": "oversize", "knobs": ["fail_then_repair"]}))
    monkeypatch.setattr(fake_proposer.FakeProposer, "run", plant)
    assert env.evolve("run") == evolve.OK
    assert env.decision("c001")["outcome"] == "flagged"
    repair = next(s for s in seen if s["turn"] == 2)
    assert repair["written"] == repair["handed"] and outside.read_text() == "untouched\n"
    assert repair["session_id"] == env.meta("c001")["proposer"]["session_id"]
    assert env.meta("c001")["proposer"]["repaired"] is True
    assert (env.run_dir / "host/c001/proposer/diff-guard-2.json").is_file()


@pytest.mark.parametrize("level,accepted,line,code", [
    ("container", False, None, evolve.OK),
    ("container_open_net", True, "container_open_net", evolve.ENV),
    ("host_user", True, None, evolve.ENV),
    ("host_user", True, "host_user", evolve.OK),
])
def test_q_e4_9_paid_rounds_need_container_or_the_written_acceptance(tmp_path, monkeypatch, level, accepted, line,
                                                                     code):
    """Q-E4-9 (loop part), EA-48: on a paid-labelled fake run (`label: local`), `init` measures the level (a fake
    proposer reports the configured one) and refuses, exit 2 and no run left, anything but `container` without the
    owner's acceptance (`proposer.isolation_accepted` and `isolation_level_accepted: <level>` in
    `preregistration.md`); `container_open_net` is refused even with it. Accepted, the run records the level in
    `state.json` and in `meta.json` for every session."""
    root = tmp_path
    if line:
        prereg = root / "tree" / order_gate.PREREGISTRATION
        make_tree(root)
        prereg.parent.mkdir(parents=True, exist_ok=True)
        prereg.write_text(f"# Pre-registration\n\nisolation_level_accepted: {line}\n")
    cfg = config(root, stop={"max_rounds": 1},
                 proposer={"isolation_level": level, "isolation_accepted": accepted})
    env = Env(root, monkeypatch, cfg, scenario(label="local", cost_usd=1.0))
    assert env.evolve("init") == code
    if code != evolve.OK:
        assert not env.run_dir.exists()
        return
    assert env.state()["isolation_level"] == level
    assert env.evolve("noise") == evolve.OK and env.evolve("run") == evolve.OK
    assert env.meta("c001")["isolation_level"] == level
    assert read_json(env.run_dir / "host/c001/proposer/result-1.json")["isolation_level"] == level


def test_q_e4_9_the_level_is_measured_again_before_every_paid_state(tmp_path, monkeypatch):
    """EA-48: the acceptance is checked before each paid state, not only at `init`: when the line is gone from
    `preregistration.md` the next round is refused, exit 2, before its session (no log, no spend); fake- and
    faux-labelled rounds are never refused."""
    make_tree(tmp_path)
    prereg = tmp_path / "tree" / order_gate.PREREGISTRATION
    prereg.parent.mkdir(parents=True, exist_ok=True)
    prereg.write_text("isolation_level_accepted: host_user\n")
    cfg = config(tmp_path, stop={"max_rounds": 1}, proposer={"isolation_level": "host_user", "isolation_accepted": True})
    env = ready(tmp_path, monkeypatch, cfg, scenario(label="local", cost_usd=1.0))
    prereg.write_text("no acceptance any more\n")
    assert env.evolve("run") == evolve.ENV
    assert not (env.run_dir / "host/c001/proposer/session-1.jsonl").exists()
    assert not [e for e in env.spend()["entries"] if e["candidate"] == "c001"]
    assert any(e["event"] == "isolation_refused" for e in env.log())

    faux = ready(tmp_path / "faux", monkeypatch, config(tmp_path / "faux", stop={"max_rounds": 1},
                 proposer={"isolation_level": "host_user", "isolation_accepted": True}))
    assert faux.evolve("run") == evolve.OK  # a faux-labelled round is never refused


def test_a_lost_session_is_cleaned_up_by_name_on_resume(tmp_path, monkeypatch):
    """Crash table (`propose`): a host killed during the session; on resume the proposer's `cleanup` removes the
    session's container by name before the round is voided (`void:interrupted`, charged)."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 2}))
    killed = env.evolve_proc("run", scen={**scenario(), "kill_host_at": "propose:before_marker"})
    assert killed.returncode == -9, killed.stderr
    cleaned = []
    monkeypatch.setattr(fake_proposer.FakeProposer, "cleanup", lambda self, ws: cleaned.append(ws.cid) or True)
    assert env.evolve("run") == evolve.OK
    assert cleaned == ["c001"] and env.decision("c001")["outcome"] == "void:interrupted"
    assert env.decision("c002")["outcome"] == "flagged"


def test_the_model_change_rule_is_one_rule_for_fingerprint_and_hold(tmp_path, monkeypatch):
    """EA-46 (orchestrator decision): ids within the baseline and within what the call requested are no change, in
    the fingerprint line and for the hold alike; a new id is a change in both."""
    same = [[3, ["local/fake-team"]]]  # the one model of the fake's teams: the baseline, and what every call asks for
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario(models_returned=same))
    assert env.state()["models_baseline"] == ["local/fake-team"]
    assert env.evolve("run") == evolve.OK and env.state()["hold"] is None
    assert [f["model_changed"] for f in env.fingerprints()] == [False] * len(env.fingerprints())

    other = ready(tmp_path / "o", monkeypatch, config(tmp_path / "o", stop={"max_rounds": 1}),
                  scenario(models_returned=[[3, ["local/fake-team", "someone/else"]]]))
    assert other.evolve("run") == evolve.HOLD
    changed = [f["model_changed"] for f in other.fingerprints()]
    assert changed[2] is True and other.state()["hold"]["reason"] == "model_changed"


# --------------------------------------------------------------------------------- E4's session in the loop
CLI = """#!{python}
import json, os, sys
from pathlib import Path
sys.path.insert(0, {evolver!r})
from loop.fake.proposer import apply_patch
argv = sys.argv[1:]
session = argv[argv.index("--session-id") + 1]
print(json.dumps({{"type": "system", "subtype": "init", "session_id": session}}), flush=True)
child = next(p for p in Path("repo/decorum/versions").iterdir() if os.access(p, os.W_OK))
apply_patch("good", child, Path("out"), {{"treatment": {never!r}, "repos": {{}}}})
print(json.dumps({{"type": "result", "subtype": "success", "session_id": session, "total_cost_usd": 0.5}}), flush=True)
"""


def test_e4_session_through_the_loop_at_host_user(tmp_path, monkeypatch):
    """`proposer.kind: claude_code` drives E4's `proposer.run` from the loop (a stand-in CLI, `host_user`, the
    process table stubbed): the session runs in the exported workspace with the scrubbed environment, its cost is
    read from its log (`cli`, 0.5), and the round is decided as with the fake."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cli = bin_dir / "claude"
    cli.write_text(CLI.format(python=sys.executable, evolver=str(EVOLVER), never=NEVER))
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("DECORUM_PROPOSER_API_KEY", "sk-proposer-test")
    monkeypatch.setattr(proposer_lib, "probe_isolation", lambda cfg, run_id, docker=None: "host_user")
    monkeypatch.setattr(proposer_lib, "cleanup", lambda ws, docker=None: True)
    tree = make_tree(tmp_path)
    (tree / "base_forum").mkdir()
    (tree / "base_forum" / ".env").write_text("MOONSHOT_API_KEY=sk-trial-value\n")
    cfg = config(tmp_path, stop={"max_rounds": 1},
                 proposer={"kind": "claude_code", "cli": "claude", "isolation_level": "host_user",
                           "isolation_accepted": True})
    env = ready(tmp_path, monkeypatch, cfg)
    assert env.evolve("run") == evolve.OK
    assert env.decision("c001")["outcome"] == "flagged", env.decision("c001")["summary"]
    result = read_json(env.run_dir / "host/c001/proposer/result-1.json")
    assert result["isolation_level"] == "host_user" and result["exit_code"] == 0
    assert (result["cost_usd"], result["cost_source"]) == (0.5, "cli")
    assert ("c001:proposer:1", 0.5) in [(e["id"], e["usd"]) for e in env.spend()["entries"]]
    assert env.meta("c001")["proposer"]["session_id"] == result["session_id"]
