"""The E2 milestone reviews' P2/P3 findings with the orchestrator's decisions, at loop level (02 EA-17, EA-27, EA-51,
section 10; 03 G2.3, G2.6, CLS-1; EA-8): one resume per call counted by exits, the drift trigger only at G2.6, a
broken sentinel call collects nothing, a read-only `readjudicate`, the budget stop at RECORD, pending fresh passes
retried before any stop but `budget`, `meta.costs` after a retry, and `promote`'s hash of the copy."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from e1_support import GIT_ENV, config, ready, scenario
from e2_loop_support import ALWAYS, NEVER, scen, sentinel_picks, template
from loop import evolve
from loop.archive import Archive

CRASH_TWICE = {"crash_after_trials": 2, "exit_code": 1, "fail_runs": 2}


def git(tree, *argv) -> str:
    return subprocess.run(["git", "-C", str(tree), *argv], capture_output=True, text=True, check=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def test_one_resume_per_call_counted_by_exits(tmp_path):
    """EA-17 (orchestrator decision): a resume is used up only when a `--resume` run EXITS failed; a host kill during
    it continues the same resume. A full pass whose run and resume both fail is infra-broken; killed in the middle
    of its resume and restarted, it reaches the same `void:infra_broken`, not an extra resume."""
    base = template(tmp_path)
    data = scen(calls={"host/c001/eval/full-1": CRASH_TWICE})
    straight = base.clone("straight", None, data)
    assert straight.evolve_proc("run").returncode == evolve.OK
    assert straight.decision("c001")["outcome"] == "void:infra_broken"

    killed = base.clone("killed", None, data)
    cut = killed.evolve_proc("run", scen={**data, "kill_host_at": "trial:host/c001/eval/full-1:3"})
    assert cut.returncode == -9, cut.stderr
    assert killed.evolve_proc("run").returncode == evolve.OK
    assert killed.decision("c001")["outcome"] == "void:infra_broken"
    exits = (killed.run_dir / "host/c001/eval/full-1.exits.json").read_text()
    assert '"failed": 2' in exits


def test_drift_trigger_only_when_the_round_reaches_g2_6(tmp_path):
    """03 G2.6 read literally (orchestrator decision): an infra-broken full pass ends the round at G2.3 with
    `void:infra_broken`; its two always-sentinel flips are recorded (they enter the cumulative window) but no trigger
    is evaluated, no hold set and no parent re-run started."""
    picked = sentinel_picks(ALWAYS, 1)[0]
    data = scen(calls={"host/c001/eval/full-1": {"crash_after_trials": 3, "exit_code": 1, "fail_runs": 2},
                       "host/c001/eval/sentinel-1": {"rule_error_on": [[t, 1] for t in picked[:2]]}})
    env = template(tmp_path).clone("drift", None, data)
    assert env.evolve_proc("run").returncode == evolve.OK
    assert env.decision("c001")["outcome"] == "void:infra_broken"
    sentinel = env.meta("c001")["sentinel"]
    assert sentinel["flips"] == sorted(picked[:2]) and sentinel["trigger"] is None
    assert env.state()["hold"] is None and not (env.run_dir / "host/c001/eval/parent_rerun-1").exists()


def test_a_broken_sentinel_call_collects_no_attempts(tmp_path):
    """G2.3 wins over CLS-1 (orchestrator decision): the partial trials of a sentinel call that is infra-broken are
    not attempts of the parent (its raw results stay under host/), so `meta.sentinel.scored` is 0 and the parent's
    classes (the D-snapshot) do not see them."""
    data = scen(calls={"host/c001/eval/sentinel-1": {"crash_after_trials": 1, "exit_code": 1, "fail_runs": 2,
                                                       "outcomes": {NEVER[0]: "1"}}})
    env = template(tmp_path).clone("sentinel", None, data)
    assert env.evolve_proc("run", "--rounds", "1").returncode == evolve.OK
    assert [a for a in Archive(env.run_dir).attempts("c000") if a["stage"] == "sentinel"] == []
    assert env.meta("c001")["sentinel"]["scored"] == 0
    assert (env.run_dir / "host/c001/eval/sentinel-1/results.json").exists()  # kept for audit


def test_readjudicate_is_strictly_read_only(tmp_path, monkeypatch, capsys):
    """EA-8: without `host/<id>/decision-inputs.json` the candidate is reported as having no recorded inputs; the
    file is not written and nothing newer than the decision is read."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run") == evolve.OK
    inputs = env.run_dir / "host/c001/decision-inputs.json"
    inputs.unlink()
    capsys.readouterr()
    assert evolve.main(["readjudicate", "c001", "--run", str(env.run_dir)]) == evolve.OK
    assert "no recorded inputs" in capsys.readouterr().out
    assert not inputs.exists()


def test_the_budget_stop_is_set_at_record_and_promote_waits_for_it(tmp_path, monkeypatch, capsys):
    """EA-27 (orchestrator decision): `void:budget` sets `state.stop` at RECORD, never while the candidate is before
    it; `promote` refuses while `state.current` is set."""
    paid = scenario(label="local", cost_usd=1.0, proposer={"cost_usd": 20.0})
    cap = 360.0 + 2 * 20 * 1.0 + 60
    env = ready(tmp_path, monkeypatch, config(tmp_path, budget={"run_usd": cap}), paid)
    straight = env.evolve_proc("run")
    assert straight.returncode == evolve.CAP and env.decision("c001")["outcome"] == "void:budget"
    stage = env.decision("c001")["stage"]

    other = ready(tmp_path / "k", monkeypatch, config(tmp_path / "k", budget={"run_usd": cap}), paid)
    cut = other.evolve_proc("run", scen={**paid, "kill_host_at": f"{stage}:after_marker"})
    assert cut.returncode == -9, cut.stderr
    assert other.decision("c001")["outcome"] == "void:budget"
    assert other.state()["stop"] is None and other.state()["current"] == "c001"
    cut = other.evolve_proc("run", scen={**paid, "kill_host_at": "record:before_marker"})
    assert cut.returncode == -9 and other.state()["stop"]["reason"] == "budget"
    assert other.state()["current"] == "c001"
    git(other.tree, "checkout", "-q", "-b", "evolver/main")
    capsys.readouterr()
    assert other.evolve("promote", "c000") == evolve.ENV
    assert "still in progress" in capsys.readouterr().err
    assert other.evolve_proc("run").returncode == evolve.CAP and other.state()["current"] is None


def test_a_pending_fresh_pass_is_retried_before_the_run_stops(tmp_path, monkeypatch):
    """EA-51 (P3): a fresh pass left pending in the last round is retried before the run stops with `max_rounds`,
    so the finalists are not scored provisionally for want of a retry; the retry's spend joins `meta.costs`."""
    data = scenario(label="local", cost_usd=1.0,
                    calls={"host/c001/eval/fresh-1": {"crash_after_trials": 0, "exit_code": 1, "fail_runs": 2}})
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), data)
    assert env.evolve("run") == evolve.OK
    assert env.state()["stop"]["reason"] == "max_rounds"
    assert env.meta("c001")["fresh"] == {"state": "done", "tries": 2} and env.state()["fresh_pending"] == []
    fresh = sum(e["usd"] for e in env.spend()["entries"] if e["candidate"] == "c001" and e["bucket"] == "fresh")
    assert fresh == 20.0 and env.meta("c001")["costs"]["fresh"] == fresh


def test_promote_refuses_a_parent_whose_hash_differs(tmp_path, monkeypatch, capsys):
    """02 section 10 (P3): the parent's folder in the checkout must have the manifest's `parent_sha256`; otherwise
    exit 2 and nothing is promoted."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert env.evolve("run") == evolve.OK and env.decision("c001")["outcome"] == "flagged"
    git(env.tree, "checkout", "-q", "-b", "evolver/main")
    rulebook = env.tree / "decorum/evolver_prompt/versions/v001-lead-base/rulebook.yaml"  # the parent (c000)
    rulebook.write_text(rulebook.read_text() + "# changed\n")
    capsys.readouterr()
    assert env.evolve("promote", "c001") == evolve.ENV
    assert "parent_sha256" in capsys.readouterr().err
    assert not (env.tree / "decorum/evolver_prompt/versions/v001-r1").exists()
    assert env.meta("c001")["promotion"]["state"] == "none"


def test_attempt_warnings_reach_evolve_log(tmp_path, monkeypatch):
    """EP-15 (E3 review F2): a warning of `digest.write_attempt` (here a session folder with two `.jsonl` files, a
    contract breach of TR-6) is logged to `evolve.log` at the collecting call site, with the owner, stage and out."""
    from loop.fake.backend import FakeBackend
    write = FakeBackend._write_trial

    def breach(self, out, job, trial, summary, attempt=1):
        write(self, out, job, trial, summary, attempt)
        sessions = Path(trial["trial_dir"]) / "sessions" / "lead"
        if out.name == "canary-1" and sessions.is_dir():
            (sessions / "extra.jsonl").write_text("{}\n")

    monkeypatch.setattr(FakeBackend, "_write_trial", breach)
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    env.evolve("run")
    warnings = [e for e in env.log() if e["event"] == "attempt_warning"]
    assert warnings and all(e["level"] == "warning" and e["state"] == "canary" and e["candidate"] == "c001"
                            and e["out"] == "host/c001/eval/canary-1" for e in warnings)
    assert any("EP-15" in e["message"] for e in warnings)
