"""Q-E8-4 (06 WE8.4; 02 EA-8, EA-18 to EA-20, EA-25): `evolve.py audit --run <id>` on a fake `six_rounds` run, and
on copies of it with a tampered ledger, history and decision."""

from __future__ import annotations

import json
import shutil

import pytest
import yaml

from e7_support import main
from loop import audit
from six_rounds_support import six_rounds


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    return six_rounds(tmp_path_factory.mktemp("audit"), "r1")


def _copy(env, name: str):
    dest = env.run_dir.parent / name
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(env.run_dir, dest)
    return dest


def _audit(run_dir, capsys) -> tuple[int, str]:
    code = main(["audit", "--run", str(run_dir)])
    return code, capsys.readouterr().out


def test_q_e8_4_a_clean_run_passes_every_check(run, capsys):
    code, out = _audit(run.run_dir, capsys)
    assert code == 0, out
    assert "readjudicate: no difference for any of 6 candidates" in out
    assert "history.md rows equal the attempt files" in out
    assert "estimated share stated" in out and "promoted none; not promoted ['c001', 'c006']" in out
    assert "FAIL" not in out and "audit: every check passed" in out


def test_q_e8_4_a_tampered_ledger_entry_fails(run, capsys):
    run_dir = _copy(run, "tampered")
    spend = json.loads((run_dir / "spend.json").read_text())
    entry = next(e for e in spend["entries"] if e["bucket"] == "full")
    entry["usd"] += 1.5
    spend["total_usd"] += 1.5
    spend["by_bucket"]["full"] += 1.5
    (run_dir / "spend.json").write_text(json.dumps(spend, indent=2))
    code, out = _audit(run_dir, capsys)
    assert code == 1
    assert f"{entry['id']}: ${entry['usd']} for {entry['trials']} trials, but" in out
    spend["total_usd"] += 3.0  # the total no longer the sum of the entries
    (run_dir / "spend.json").write_text(json.dumps(spend, indent=2))
    assert "is not the sum of the entries" in _audit(run_dir, capsys)[1]


def test_q_e8_4_a_missing_ledger_entry_and_a_proposer_entry_that_differs(run, capsys):
    run_dir = _copy(run, "missing")
    spend = json.loads((run_dir / "spend.json").read_text())
    dropped = next(e for e in spend["entries"] if e["bucket"] == "canary")
    proposer = next(e for e in spend["entries"] if e["bucket"] == "proposer")
    spend["entries"] = [e for e in spend["entries"] if e is not dropped]
    proposer["usd"] = 99.0
    (run_dir / "spend.json").write_text(json.dumps(spend, indent=2))
    code, out = _audit(run_dir, capsys)
    assert code == 1
    assert f"{dropped['ref']} has no ledger entry" in out
    assert f"{proposer['id']}: $99.0 but" in out


def test_q_e8_4_a_zero_entry_is_a_problem_only_as_an_estimate(run):
    """EA-25 as this arm has it: a recorded cost of 0 is legal on every backend (a team run on a model server of
    your own, or on the scripted stand-in, is free), so the run's $0 entries are no problem when its backend is
    `local`; an estimate is never 0, so a $0 entry whose source is `estimate` is reported."""
    run_dir = _copy(run, "zero")
    config = run_dir / "config.yaml"
    config.chmod(0o644)
    cfg = yaml.safe_load(config.read_text())
    cfg["backend"] = "local"
    config.write_text(yaml.safe_dump(cfg))
    spend = json.loads((run_dir / "spend.json").read_text())
    free = [e for e in spend["entries"] if e["usd"] == 0]
    assert free and all(e["source"] == "results" for e in free)  # the fake's trials cost nothing
    assert not [p for p in audit.ledger_problems(run_dir) if "$0" in p]
    free[0]["source"] = "estimate"
    (run_dir / "spend.json").write_text(json.dumps(spend, indent=2))
    problems = audit.ledger_problems(run_dir)
    assert [p for p in problems if "$0" in p] == [f"{free[0]['id']}: an estimated entry of $0 on backend local (EA-25)"]


def test_q_e8_4_history_and_decision_tampering_fail(run, capsys):
    run_dir = _copy(run, "history")
    history = run_dir / "history.md"
    lines = history.read_text().splitlines()
    history.write_text("\n".join(lines[:-1]) + "\n")  # one attempt has no row
    decision = run_dir / "candidates" / "c003" / "decision.json"
    data = json.loads(decision.read_text())
    data["summary"] = "edited by hand"
    decision.write_text(json.dumps(data, indent=2))
    code, out = _audit(run_dir, capsys)
    assert code == 1
    assert "[FAIL] history.md rows equal the attempt files" in out and "files without a row" in out
    assert "[FAIL] readjudicate" in out and "c003: summary: stored" in out


def test_q_e8_4_a_fingerprint_without_its_call_fails(run, capsys):
    run_dir = _copy(run, "prints")
    prints = run_dir / "host" / "fingerprints.jsonl"
    prints.write_text(prints.read_text() + prints.read_text().splitlines()[0] + "\n")
    code, out = _audit(run_dir, capsys)
    assert code == 1 and "fingerprint lines for" in out
