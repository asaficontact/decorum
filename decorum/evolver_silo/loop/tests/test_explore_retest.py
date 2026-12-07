"""`evolve-continue.sh --retest cNNN` (`evolve.py run --retest`) and the credit check before every round of an explore
run. Free: the fake backend and fake proposer on fixture-20 (the smoke scenario), in the temporary tree of the E1
tests; round 1's canary call is broken twice (`void:canary_infra`, as when the trial account ran out of credits), so
round 1's proposal is never measured. Commands that a test kills run as subprocesses (a fault point SIGKILLs the
host); the credit-check counts run in process with a fake checker (no request is ever made)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from loop import credits, evolve, explore
from loop.archive import read_json
from test_explore import env, explore_proc, run_dir, start_args, state, tree  # noqa: F401  (tree is a fixture)

CANARY_BROKEN = {"host/c001/eval/canary-1": {"crash_after_trials": 1, "exit_code": 1, "fail_runs": 2}}


def scenario(tmp_path: Path, name: str = "void.yaml", **extra) -> Path:
    data = yaml.safe_load(explore.SMOKE_SCENARIO.read_text())
    data["calls"] = dict(CANARY_BROKEN)
    data.update(extra)
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data))
    return path


def meta(run: Path, cid: str) -> dict:
    return read_json(run / "candidates" / cid / "meta.json")


def decision(run: Path, cid: str) -> dict | None:
    path = run / "candidates" / cid / "decision.json"
    return read_json(path) if path.is_file() else None


def files_of(run: Path, cid: str) -> dict[str, bytes]:
    """Every file of a candidate's own record: its candidate folder and host/<cid>/."""
    found = {}
    for root in (run / "candidates" / cid, run / "host" / cid):
        for p in sorted(root.rglob("*")):
            if p.is_file():
                found[str(p.relative_to(run))] = p.read_bytes()
    return found


def version_files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture
def voided(tree, tmp_path):  # noqa: F811
    """A run whose round 1 (c001) was voided at the canary: (run folder, the scenario file)."""
    scen = scenario(tmp_path)
    done = explore_proc("start", *start_args(tree), scenario=scen)
    assert done.returncode == 0, done.stderr
    run = run_dir(tree)
    assert decision(run, "c001")["outcome"] == "void:canary_infra"
    return run, scen


def audit(run: Path) -> int:
    return evolve.main(["audit", "--run", str(run)])


def test_retest_measures_the_void_rounds_proposal_without_a_session(voided, capsys):
    run, scen = voided
    before = files_of(run, "c001")
    done = explore_proc("continue", "--run", str(run), "--retest", "c001", "--rounds", "2", scenario=scen)
    assert done.returncode == 0, done.stderr
    assert "c002: re-test of c001's proposal on parent c000 (no proposer session)" in done.stdout
    st = state(run)
    assert st["round"] == 3 and st["current"] is None
    m = meta(run, "c002")
    assert m["retest_of"] == "c001" and m["parent"] == "c000" and m["round"] == 2
    assert m["selection"]["reason"] == "retest" and m["selection"]["retest_of"] == "c001"
    assert m["proposer"]["retest_of"] == "c001" and m["proposer"]["session_id"] is None
    assert m["version_name"].startswith("v002-") and decision(run, "c002")["outcome"] == "flagged"
    # the version: c001's, renamed (manifest name) and nothing else
    old, new = version_files(run / "candidates/c001/version"), version_files(run / "candidates/c002/version")
    assert old.keys() == new.keys()
    assert {k for k in old if old[k] != new[k]} == {"manifest.json"}
    manifest_old, manifest_new = (json.loads(x["manifest.json"]) for x in (old, new))
    assert manifest_new["name"] == m["version_name"] and manifest_old["name"] == meta(run, "c001")["version_name"]
    assert {k: v for k, v in manifest_new.items() if k != "name"} == {k: v for k, v in manifest_old.items() if k != "name"}
    for name in ("proposal.md", "check_plan.json"):
        assert (run / "candidates/c002" / name).read_bytes() == (run / "candidates/c001" / name).read_bytes()
    guard = read_json(run / "host/c002/proposer/diff-guard-1.json")
    assert guard["changed_paths"] and all(p.startswith(f"decorum/versions/{m['version_name']}/")
                                          for p in guard["changed_paths"])
    record = read_json(run / "host/c002/proposer/retest.json")
    assert record["retest_of"] == "c001" and record["source_outcome"] == "void:canary_infra"
    result = read_json(run / "host/c002/proposer/result-1.json")
    assert (result["cost_usd"], result["cost_source"], result["retest_of"]) == (0.0, "retest", "c001")
    assert not (run / "host/c002/proposer/session-1.jsonl").exists()
    # no proposer cost for the re-test; the normal round after it ran its session
    entries = [e["id"] for e in read_json(run / "spend.json")["entries"]]
    assert not any(e.startswith("c002:proposer") or e.startswith("c002:repair") for e in entries)
    assert "c003:proposer:1" in entries and meta(run, "c003").get("retest_of") is None
    assert meta(run, "c002")["costs"]["proposer"] == 0.0
    # c001 is untouched; the audit (readjudicate of every candidate included) passes
    assert files_of(run, "c001") == before
    capsys.readouterr()
    assert audit(run) == 0, capsys.readouterr().out
    report = (run / "report" / "round-2.md").read_text()
    assert report.startswith("# Round 2: c002 (v002-") and "re-test of c001's proposal" in report
    assert "no proposer session ran and no proposer cost was charged" in report and "`void:canary_infra`" in report
    summary = (run / "report" / "summary.md").read_text()
    assert f"| 2 | c002 ({m['version_name']}), re-test of c001's proposal | c000 | flagged |" in summary
    assert "re-test" not in (run / "report" / "round-3.md").read_text().splitlines()[0]


def test_retest_refusals(voided, tmp_path, monkeypatch, capsys):
    run, scen = voided
    monkeypatch.setenv(explore.SCENARIO_ENV, str(scen))
    monkeypatch.setenv("SWEPRO_DIR", env()["SWEPRO_DIR"])

    def refused(*args: str) -> str:
        assert explore.main(["continue", "--run", str(run), *args]) == 2
        return capsys.readouterr().err

    assert "--rounds must be 1 or more" in refused("--retest", "c001", "--rounds", "0")
    assert "no such candidate" in refused("--retest", "c007")
    assert "no such candidate" in refused("--retest", "../x")
    assert "c000 is the base version" in refused("--retest", "c000")
    assert explore.main(["continue", "--run", str(run), "--rounds", "1"]) == 0  # c002, a normal round: flagged
    assert decision(run, "c002")["outcome"] == "flagged"
    err = refused("--retest", "c002")
    assert "c002 was flagged, a judged outcome that stands" in err and "void:" in err
    assert state(run)["round"] == 2 and not (run / "candidates" / "c003").exists()
    # evolve.py run refuses it too, and so does a run of another kind
    assert evolve.main(["run", "--run", str(run), "--retest", "c002"]) == 2
    assert "judged outcome" in capsys.readouterr().err
    main_run = SimpleNamespace(config=lambda: {"run": {"kind": "main"}})
    assert evolve.retest_refusal(main_run, "c001") == "--retest is for explore runs only"


def test_a_kill_mid_retest_resumes_like_any_round(voided, tmp_path, capsys):
    run, scen = voided
    before = files_of(run, "c001")
    kill_copy = scenario(tmp_path, "kill1.yaml", kill_host_at="retest:before_marker")
    done = explore_proc("continue", "--run", str(run), "--retest", "c001", scenario=kill_copy)
    assert done.returncode == -9, (done.returncode, done.stderr)
    m = meta(run, "c002")
    assert m["stage"] == "propose" and m["retest_of"] == "c001"
    assert not (run / "host/c002/proposer/result-1.json").exists()
    # a round is in progress: a second --retest is refused
    again = explore_proc("continue", "--run", str(run), "--retest", "c001", scenario=scen)
    assert again.returncode == 2 and "a round is in progress (c002)" in again.stderr
    kill_canary = scenario(tmp_path, "kill2.yaml", kill_host_at="canary:before_marker")
    done = explore_proc("continue", "--run", str(run), "--rounds", "1", scenario=kill_canary)
    assert done.returncode == -9, (done.returncode, done.stderr)
    assert meta(run, "c002")["stage"] == "canary" and decision(run, "c002") is None
    done = explore_proc("continue", "--run", str(run), "--rounds", "1", scenario=scen)
    assert done.returncode == 0, done.stderr
    assert decision(run, "c002")["outcome"] == "flagged" and state(run)["current"] is None
    assert not (run / "candidates" / "c003").exists()  # the resumed re-test was the one round
    assert not (run / "candidates/c002/version.partial").exists()
    assert files_of(run, "c001") == before
    capsys.readouterr()
    assert audit(run) == 0, capsys.readouterr().out


def test_a_retest_whose_stage0_fails_is_rejected_without_a_repair_turn(voided, tmp_path):
    run, _ = voided
    failing = scenario(tmp_path, "check.yaml", check={"exit": 1, "findings": [
        {"step": "rulebook", "message": "line 14: loops are not allowed"}]})  # the host's stage 0 check (G0.6) fails
    done = explore_proc("continue", "--run", str(run), "--retest", "c001", scenario=failing)
    assert done.returncode == 0, done.stderr
    d = decision(run, "c002")
    assert d["outcome"] == "rejected:rulebook_invalid" and d["stage"] == "stage0"
    assert not (run / "host/c002/proposer/result-2.json").exists()
    assert "c002:repair:1" not in [e["id"] for e in read_json(run / "spend.json")["entries"]]


# ------------------------------------------------------------------------------- the credit check per round
class Counting:
    def __init__(self, refuse_at: int | None = None):
        self.calls: list[str] = []
        self.refuse_at = refuse_at

    def __call__(self, cfg: dict, env_file: Path) -> credits.Result:
        self.calls.append(cfg["run"]["slug"])
        if self.refuse_at is not None and len(self.calls) >= self.refuse_at:
            return credits.Result(refusals=["OpenAI (model gpt-6-luna, key OPENAI_API_KEY): the account has no "
                                            "credits left: HTTP 429 insufficient_quota: You have no credits remaining."])
        return credits.Result(lines=["ok"])


@pytest.fixture
def in_process(monkeypatch):
    monkeypatch.setenv(explore.SCENARIO_ENV, str(explore.SMOKE_SCENARIO))
    monkeypatch.setenv("SWEPRO_DIR", env()["SWEPRO_DIR"])


def test_the_credit_check_runs_before_each_round_of_a_multi_round_continue(tree, monkeypatch, in_process,  # noqa: F811
                                                                           capsys):
    check = Counting()
    monkeypatch.setattr(explore, "CREDIT_CHECK", check)
    assert explore.main(["start", *start_args(tree, "--rounds", "0")]) == 0
    assert len(check.calls) == 1  # once before the base pass, which runs for real here (fake backend)
    run = run_dir(tree)
    assert explore.main(["continue", "--run", str(run), "--rounds", "3"]) == 0
    assert len(check.calls) == 4 and state(run)["round"] == 3
    out = capsys.readouterr().out
    assert "credit check (before the base pass): ok" in out
    assert all(f"credit check (round {n}): ok" in out for n in (1, 2, 3))
    assert explore.main(["continue", "--run", str(run), "--rounds", "2", "--skip-credit-check"]) == 0
    assert len(check.calls) == 4 and state(run)["round"] == 5


def test_a_run_that_runs_dry_stops_before_the_next_round(tree, monkeypatch, in_process, capsys):  # noqa: F811
    check = Counting(refuse_at=3)
    monkeypatch.setattr(explore, "CREDIT_CHECK", check)
    assert explore.main(["start", *start_args(tree, "--rounds", "0")]) == 0
    run = run_dir(tree)
    capsys.readouterr()
    assert explore.main(["continue", "--run", str(run), "--rounds", "3"]) == 2
    err = capsys.readouterr().err
    assert "credit check (round 2) refused before anything was spent" in err
    assert "You have no credits remaining." in err
    st = state(run)
    assert st["round"] == 1 and st["current"] is None and not (run / "candidates" / "c002").exists()
    assert (run / "report" / "summary.md").is_file()  # the reports are still rebuilt


def test_a_refused_check_stops_start_before_the_run_exists(tree, monkeypatch, in_process, capsys):  # noqa: F811
    monkeypatch.setattr(explore, "CREDIT_CHECK", Counting(refuse_at=1))
    assert explore.main(["start", *start_args(tree)]) == 2
    assert "credit check (before the base pass) refused" in capsys.readouterr().err
    assert not run_dir(tree).exists()
    check = Counting(refuse_at=1)
    monkeypatch.setattr(explore, "CREDIT_CHECK", check)
    assert explore.main(["start", *start_args(tree, "--rounds", "0", "--skip-credit-check")]) == 0
    assert check.calls == []


def test_the_real_check_is_skipped_for_the_fakes(tree, monkeypatch, in_process):  # noqa: F811
    """With the real `credits.check`, a fake backend and a fake proposer make no request (urlopen would fail)."""
    import urllib.request

    def refuse(*a, **k):
        raise AssertionError("a request was made")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    assert explore.main(["start", *start_args(tree, "--rounds", "1")]) == 0
    assert state(run_dir(tree))["round"] == 1
