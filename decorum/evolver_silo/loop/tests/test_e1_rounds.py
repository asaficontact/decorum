"""Q-E1-3 (skeleton rounds, EA-1, 02 section 4), Q-E1-4 (kill at every state and resume, EA-14, EA-45) and
Q-E1-10 (log and status, EA-3, EA-36 to EA-38)."""

from __future__ import annotations

import json
import re

import pytest
import yaml

from conftest import EVOLVER
from e1_support import Env, config, ready, snapshot
from loop import evolve
from loop.archive import Archive

SCENARIOS = EVOLVER / "loop" / "fake" / "scenarios"
SKELETON = yaml.safe_load((SCENARIOS / "skeleton_three.yaml").read_text())
EVERY_STATE = yaml.safe_load((SCENARIOS / "every_state.yaml").read_text())
KILL_POINTS = [f"{s}:{w}" for s in evolve.STATES for w in ("before_marker", "after_marker")] + ["full:after_full_start"]
VOIDED = {"select:before_marker", "propose:before_marker"}  # the two void cases of the crash table


def _marker_written(archive: Archive, cid: str, stage: str, following: str) -> bool:
    """The marker of `stage` (02 section 4 table) exists."""
    meta = archive.get(cid)
    proposer = archive.host_dir / cid / "proposer"
    if following == "record" and stage != "decide" and stage != "fresh":
        return archive.decision(cid) is not None  # an early end: decision.json first (EA-12)
    return {"select": True,
            "propose": (proposer / "result-1.json").exists(),
            "stage0": (archive.candidates_dir / cid / "stage0" / "check-result.json").exists(),
            "repair": (proposer / "result-2.json").exists(),
            "canary": meta["canary"] is not None,
            "full": meta["sentinel"] is not None,
            "parent_rerun": bool(meta["sentinel"] and meta["sentinel"]["drift_rerun"]),
            "confirm": meta["confirm"] is not None,
            "decide": archive.decision(cid) is not None,
            "fresh": meta["fresh"]["state"] != "none",
            "record": meta["status"] != "in_progress"}[stage]


def test_q_e1_3_skeleton_rounds(tmp_path, monkeypatch):
    """Q-E1-3: scenario skeleton_three (flagged, rejected, void): each round visits its states in table order,
    writes each marker before advancing, ends in exactly one outcome; state.flagged is c000 plus the flagged
    one; the workspace is removed at RECORD."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 3}), SKELETON)
    archive_advance = Archive.advance
    unmarked = []

    def checked_advance(self, cid, stage):
        if not _marker_written(self, cid, self.get(cid)["stage"], stage):
            unmarked.append((cid, self.get(cid)["stage"], stage))
        return archive_advance(self, cid, stage)

    monkeypatch.setattr(Archive, "advance", checked_advance)
    assert env.evolve("run") == 0
    assert unmarked == []
    paths = {}
    for event in env.log():
        if event["event"] == "transition":
            paths.setdefault(event["candidate"], [event["state"]]).append(event["to"])
    order = list(evolve.STATES) + ["done"]
    assert paths["c001"] == ["select", "propose", "stage0", "canary", "full", "confirm", "decide", "fresh", "record",
                             "done"]
    assert paths["c002"] == ["select", "propose", "stage0", "canary", "record", "done"]
    assert paths["c003"] == ["select", "propose", "stage0", "canary", "full", "record", "done"]
    for path in paths.values():
        assert [order.index(s) for s in path] == sorted(order.index(s) for s in path)
    outcomes = {c: env.decision(c)["outcome"] for c in paths}
    assert outcomes == {"c001": "flagged", "c002": "rejected:canary_no_activation", "c003": "void:treatment_unscored"}
    assert [e["candidate"] for e in env.log() if e["event"] == "decision"] == ["c001", "c002", "c003"]
    assert {c: env.meta(c)["status"] for c in paths} == {"c001": "flagged", "c002": "rejected", "c003": "void"}
    assert env.state()["flagged"] == ["c000", "c001"] and env.state()["current"] is None
    assert [p.name for p in (tmp_path / "workspaces" / "r1").iterdir()] == [".owner"]  # workspaces gone, marker kept


@pytest.fixture(scope="module")
def every_state(tmp_path_factory):
    """A run after `init` and the noise run, on the every_state scenario, and its uninterrupted outcome."""
    root = tmp_path_factory.mktemp("every-state")
    template = Env(root, None, config(root), EVERY_STATE, run="template")
    for command in ("init", "noise"):
        done = template.evolve_proc(command, *(["--config", str(template.config_path)] if command == "init" else []))
        assert done.returncode == 0, done.stderr
    baseline = template.clone("baseline")
    done = baseline.evolve_proc("run")
    assert done.returncode == evolve.HOLD, done.stderr  # the drift trigger leaves the hold sentinel_drift
    return template, baseline


@pytest.mark.parametrize("point", KILL_POINTS)
def test_q_e1_4_kill_at_every_state_and_resume(every_state, point):
    """Q-E1-4: the host is killed (SIGKILL) at each state, before and after its marker, and between the sentinel
    picks and the stage 2 calls; `run` again. The crash table holds: `select` before meta.json and `propose`
    become void:interrupted (the latter charged); every other kill ends in a run folder equal to the
    uninterrupted run's byte for byte (outside host/, timestamps normalised), with no call and no proposer
    session repeated, so no trial is paid twice and no attempt collected twice."""
    template, baseline = every_state
    case = template.clone(re.sub(r"[^a-z0-9]+", "-", point))
    killed = case.evolve_proc("run", scen={**EVERY_STATE, "kill_host_at": point})
    assert killed.returncode == -9, killed.stderr
    resumed = case.evolve_proc("run")
    assert resumed.returncode == evolve.HOLD, resumed.stderr
    if point in VOIDED:
        assert case.decision("c001")["outcome"] == "void:interrupted"
        charged = [(e["bucket"], e["usd"]) for e in case.spend()["entries"] if e["candidate"] == "c001"]
        if point.startswith("propose"):
            assert len(charged) == 1 and charged[0][0] == "proposer" and charged[0][1] > 0
        else:
            assert charged == []
        assert case.decision("c002")["outcome"] == "flagged"
        return
    assert snapshot(case.run_dir) == snapshot(baseline.run_dir)
    assert len(case.fingerprints()) == len(baseline.fingerprints())
    assert len([e for e in case.log() if e["event"] == "session"]) == \
        len([e for e in baseline.log() if e["event"] == "session"])
    for out in case.run_dir.glob("host/*/eval/*"):
        assert [p.name for p in (out / "jobs").iterdir()] == ["attempt-1"]  # no call was resumed or repeated
    if point == "full:after_full_start":
        assert case.state()["full_passes_started"] == 1
        assert case.state()["sentinel_cursor"] == baseline.state()["sentinel_cursor"]  # picked once (SENT-2)


def test_q_e1_10_log_and_status(tmp_path, monkeypatch, capsys):
    """Q-E1-10: every line of evolve.log is JSON with the listed fields; a value planted in the environment
    appears in no file of the run and not on standard output; standard output has one line per transition and
    decision; status shows phase, round, flagged versions, spend per bucket, money left, the reserve for
    finalists and test, and a hold; every command takes --run (no socket is opened: the conftest guard)."""
    marker = "marker-value-5f0c2e"
    monkeypatch.setenv("DECORUM_PLANTED_SECRET", marker)
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 3}), SKELETON)
    capsys.readouterr()
    assert env.evolve("run") == 0
    out = capsys.readouterr().out
    events = env.log()
    assert events and all({"at", "level", "run", "round", "candidate", "state", "event"} <= set(e) for e in events)
    for path in env.run_dir.rglob("*"):
        if path.is_file():
            assert marker not in path.read_text(errors="replace"), path
    assert marker not in out
    transitions = [e for e in events if e["event"] == "transition"]
    decisions = [e for e in events if e["event"] == "decision"]
    lines = out.splitlines()
    assert len([line for line in lines if re.fullmatch(r"r\d+ c\d{3} \w+ -> \w+", line)]) == len(transitions)
    assert len([line for line in lines if re.match(r"r\d+ c\d{3} \w+  (flagged|rejected:|void:)", line)]) == \
        len(decisions) == 3
    assert {e["event"] for e in events} >= {"transition", "call", "charge", "decision", "stop"}

    assert env.evolve("status") == 0
    status = capsys.readouterr().out
    assert "phase rounds" in status and "round 3" in status
    assert "c000 v000-silo-base" in status and "c001 v001-r1" in status
    assert "by bucket: noise $" in status and "proposer $" in status
    assert "reserved for finalists and test $360.00" in status and "left $" in status
    assert "hold: none" in status
    Archive(env.run_dir).update_state(hold={"reason": "model_changed", "at": "2026-12-01T00:00:00Z", "detail": "x"})
    assert env.evolve("status") == 0
    assert "hold: model_changed since 2026-12-01T00:00:00Z: x" in capsys.readouterr().out
    for command in ("init", "noise", "run", "status", "raise-cap", "release-hold"):
        assert evolve.main([command]) == evolve.ENV  # --run is required by every command
        assert "--run" in capsys.readouterr().err
    assert json.loads((env.run_dir / "state.json").read_text())["run_id"] == "r1"
