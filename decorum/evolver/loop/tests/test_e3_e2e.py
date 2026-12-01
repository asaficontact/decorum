"""E3 end to end (07 section 3, E3): Q-E3-1 (the layout, exactly), Q-E3-4 (index, history, task classes rebuilt to the
same bytes) and Q-E3-6 (failure digest and candidates table at PROPOSE) on a `six_rounds` run; Q-E3-2 (attempt
writing) and Q-E3-5 (only EVOLVE reaches the evidence) through the real `archive.add_attempts`."""

from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path

import pytest

from conftest import FIXTURES
from e1_support import TASKS, config, ready, scenario
from loop import decisions, digest
from loop.archive import Archive, ArchiveError
from six_rounds_support import OUTCOMES, six_rounds

RESULTS = json.loads((FIXTURES / "results-complete.json").read_text())
TRIALS = ("trial-decisions", "trial-failed", "trial-rule-error", "trial-no-summary")
DECOY = "DECORUM-FIXTURE-DECOY-VERIFIER-OUTPUT"
CANDIDATE = {"version", "proposal.md", "check_plan.json", "meta.json", "decision.json", "stage0", "tasks"}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    return six_rounds(tmp_path_factory.mktemp("e3-six-rounds"))


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# ------------------------------------------------------------------------------------------------------ Q-E3-1
def test_q_e3_1_layout_is_exact(run):
    """Q-E3-1 (02 section 2.2; EA-4, EA-6): the layout checker finds nothing; each candidate holds exactly its
    files; every attempt folder holds `attempt.json` and `trial.md`, and a traced one `summary.json`,
    `forum.jsonl` and `sessions/<agent>.jsonl`; nothing of `host/` is inside `candidates/`; sentinel and re-run
    attempts are under the parent; the run level has `history.md`, `spend.json`, `state.json`."""
    assert digest.check_layout(run.run_dir) == []
    assert {"history.md", "spend.json", "state.json", "task_classes.json"} <= {p.name for p in run.run_dir.iterdir()}
    candidates = run.run_dir / "candidates"
    assert {p.name for p in (candidates / "c000").iterdir()} == {"version", "meta.json", "tasks"}
    for cid in OUTCOMES:
        assert {p.name for p in (candidates / cid).iterdir()} == CANDIDATE, cid
        assert [p.name for p in (candidates / cid / "stage0").iterdir()] == ["check-result.json"]
        assert (candidates / cid / "tasks" / "index.md").is_file()
    folders = list(candidates.glob("*/tasks/*/attempt-*"))
    assert folders
    for folder in folders:
        names = {p.name for p in folder.iterdir()}
        assert {"attempt.json", "trial.md"} <= names <= {"attempt.json", "trial.md", "summary.json", "forum.jsonl",
                                                          "sessions"}
        if "summary.json" in names:
            sessions = {p.name for p in (folder / "sessions").iterdir()}
            assert "manager.jsonl" in sessions and all(n.endswith(".jsonl") for n in sessions)
        else:  # only an infra trial has no trace (c005's two treatment tasks)
            assert json.loads((folder / "attempt.json").read_text())["validity"] == "infra_invalid"
    assert sum(not (f / "summary.json").exists() for f in folders) == 2
    assert not list(candidates.rglob("eval")) and not list(candidates.rglob("results.json"))
    for path in candidates.glob("*/tasks/*/attempt-*/attempt.json"):
        record = json.loads(path.read_text())
        assert record["candidate"] == path.parents[3].name
        if record["stage"] == "sentinel" or record["for_candidate"]:
            assert record["candidate"] in ("c000", "c001") and record["for_candidate"] != record["candidate"]
    for task_dir in candidates.glob("*/tasks/*/"):
        assert task_dir.name in TASKS and (task_dir / "task.md").is_file()


# ------------------------------------------------------------------------------------------------------ Q-E3-4
def test_q_e3_4_rebuilt_from_disk_to_the_same_bytes(run, monkeypatch):
    """Q-E3-4: `history.md`, every `tasks/index.md` and `task_classes.json` rebuild to the same bytes, also with
    the file system listing its folders in reverse order."""
    archive = Archive(run.run_dir)
    ids = ["c000", *OUTCOMES]
    paths = [run.run_dir / "history.md", run.run_dir / "task_classes.json",
             *(run.run_dir / "candidates" / c / "tasks" / "index.md" for c in ids)]
    before = {p: p.read_bytes() for p in paths}
    listdir = os.listdir
    monkeypatch.setattr(digest.os, "listdir", lambda path: list(reversed(sorted(listdir(path)))))
    decisions.write_evidence(archive, *ids)
    decisions.write_task_classes(archive)  # written once: the same inputs leave it as it is
    assert {p: p.read_bytes() for p in paths} == before


def test_q_e3_4_history_index_and_task_classes(run):
    """Q-E3-4 (02 sections 5.8 to 5.10): one history row per attempt, sorted by candidate, task, attempt, with
    results PASS, FAIL, RULE_ERROR, INFRA; one index row per EVOLVE task; task_classes.json written once with the
    totals 14, 13, 15, 14, 13 and mean 13.8."""
    archive = Archive(run.run_dir)
    rows = [line.split(" | ") for line in (run.run_dir / "history.md").read_text().splitlines()[2:]]
    attempts = [a for c in ["c000", *OUTCOMES] for a in archive.attempts(c)]
    assert len(rows) == len(attempts)
    keys = [(r[0].lstrip("| "), r[3], int(r[4])) for r in rows]
    assert keys == sorted(keys) and {r[6] for r in rows} <= {"PASS", "FAIL", "RULE_ERROR", "INFRA"}
    assert {"PASS", "FAIL", "RULE_ERROR", "INFRA"} <= {r[6] for r in rows}
    for cid in ["c000", *OUTCOMES]:
        index = (run.run_dir / "candidates" / cid / "tasks" / "index.md").read_text().splitlines()
        assert len(index) == 4 + len(TASKS) and index[2].startswith("| task | class | parent_class |")
    record = json.loads((run.run_dir / "task_classes.json").read_text())
    assert record["totals"] == [14, 13, 15, 14, 13] and record["mean"] == 13.8 and record["passes"] == 5
    assert record["counts"] == {"always": 12, "never": 4, "flaky": 4, "unknown": 0}
    assert record["health"]["passed"] is True
    assert (run.run_dir / "host" / "rule-activity.md").read_text().startswith("# Rule activity of c000")


# ------------------------------------------------------------------------------------------------------ Q-E3-6
def test_q_e3_6_failure_digest_and_candidates_table_at_propose(run):
    """Q-E3-6 (04 sections 7.3, 7.4; EP-33): each round's failure digest of its parent is saved at PROPOSE as
    `host/<id>/proposer/failure-digest.md`; the digest and the candidates table rebuild to the same bytes and
    together stay under 12 KB."""
    archive = Archive(run.run_dir)
    for cid in OUTCOMES:
        saved = run.run_dir / "host" / cid / "proposer" / "failure-digest.md"
        assert saved.read_text().startswith(f"Attempts of {run.meta(cid)['parent']}:")
    inputs = decisions.proposer_inputs(archive, "c006")
    assert inputs == decisions.proposer_inputs(archive, "c006")
    assert "c001 <- parent" in inputs["candidates_table"]
    assert len((inputs["failure_digest"] + inputs["candidates_table"]).encode()) < 12_000


# ------------------------------------------------------------------------------------------------ Q-E3-2, Q-E3-5
OUT = "host/c000/eval/noise-9"


def fixture_results(env, tmp_path: Path, out: str = OUT) -> dict:
    """`results-complete.json` as a noise call of `c000` in this run: its trial folders (with their decoy
    `verifier/`) copied into the call's job folders `<out>/jobs/<job>/`, as `cli.md` places them; the run's
    dataset and hashes."""
    results = copy.deepcopy(RESULTS)
    state, meta = env.state(), env.meta("c000")
    results.update(dataset=f"{state['dataset']['name']}@{state['dataset']['hash']}",
                   version_sha256=meta["version_sha256"], kernel_sha256=state["kernel_sha256"])
    for entry in results["attempts"]:
        job = env.run_dir / out / "jobs" / entry["job"]
        for trial in entry["trials"]:
            name = trial["trial_dir"].split("/")[0]
            if not (job / name).exists():
                shutil.copytree(FIXTURES / name, job / name)
            trial["trial_dir"] = str(job / trial["trial_dir"])
    return results


def test_q_e3_2_attempts_through_add_attempts(tmp_path, monkeypatch):
    """Q-E3-2 (EA-5, EA-14, EA-19): through `archive.add_attempts` only the fixed list is copied, sessions are
    flattened, no verifier file or reward reaches `runs/`; `attempt.json` has the fields of 02 section 5.6 with
    `pass: null` for the infra trial and the key `source`; a second collection adds nothing; a changed source file
    is never copied over a finished folder; one folder per trial; no absolute host path in a copied file."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    archive = Archive(env.run_dir)
    results = fixture_results(env, tmp_path)
    out = OUT
    written = archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=out)
    assert len(written) == 4
    for folder in written:
        assert {p.name for p in folder.iterdir()} <= {"attempt.json", "trial.md", "summary.json", "forum.jsonl",
                                                      "sessions"}
        for path in folder.rglob("*"):
            if path.is_file():
                text = path.read_text(errors="replace")
                assert DECOY not in text and str(tmp_path) not in text and str(Path.home()) not in text
        for session in (folder / "sessions").glob("*"):
            assert session.is_file() and session.suffix == ".jsonl"
    records = [json.loads((f / "attempt.json").read_text()) for f in written]
    assert all(r["source"]["out"] == out and set(r["source"]) == {"out", "attempt_index", "task", "job"}
               for r in records)
    infra = [r for r in records if r["validity"] == "infra_invalid"]
    assert len(infra) == 1 and infra[0]["pass"] is None and infra[0]["scored"] is False
    before = files(env.run_dir / "candidates")
    assert archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=out) == []
    summary = Path(results["attempts"][0]["trials"][0]["trial_dir"]) / "summary.json"
    summary.write_text(summary.read_text().replace('"rule_errors": 0', '"rule_errors": 0 ', 1))
    assert archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=out) == []
    assert files(env.run_dir / "candidates") == before
    # The fake keeps its raw trial folders (verifier/ included) in its job folders under host/, where evaluate.sh's
    # job folders would be outside runs/ (EA-5); none of it is in the evidence.
    evidence = [p for p in env.run_dir.rglob("*") if p.relative_to(env.run_dir).parts[0] != "host"]
    assert not [p for p in evidence if p.name in ("verifier", "reward.json", "test-output.txt")]


def test_q_e3_5_only_evolve_reaches_the_evidence(tmp_path, monkeypatch):
    """Q-E3-5 (02 section 12): `add_attempts` refuses results of another dataset, and a trial of a task outside
    the EVOLVE split writes nothing."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    archive = Archive(env.run_dir)
    results = fixture_results(env, tmp_path)
    before = files(env.run_dir / "candidates")
    other = {**results, "dataset": "validation-20@000000000000"}
    with pytest.raises(ArchiveError, match="EVOLVE"):
        archive.add_attempts("c000", other, "noise", archive.evolve_ref(), out="host/c000/eval/noise-9")
    with pytest.raises(ArchiveError, match="EVOLVE"):
        archive.add_attempts("c000", results, "noise", "validation-20@000000000000", out="host/c000/eval/noise-9")
    outsider = copy.deepcopy(results)
    outsider["attempts"] = [{**outsider["attempts"][0], "trials": [
        {**outsider["attempts"][0]["trials"][0], "task": "instance_heldout__zeta-" + "9" * 40}]}]
    with pytest.raises(ArchiveError, match="not EVOLVE tasks"):
        archive.add_attempts("c000", outsider, "noise", archive.evolve_ref(), out="host/c000/eval/noise-9")
    assert files(env.run_dir / "candidates") == before
    assert "zeta" not in (env.run_dir / "history.md").read_text()


# ---------------------------------------------------------------------------------- add_attempts at the edges
def test_q_e3_2_a_pending_infra_retry_waits_for_the_final_results(tmp_path, monkeypatch):
    """Q-E3-2 (EA-14, EA-19; review F1): an incomplete call's infra trial that may still be retried is not
    archived; the resumed, complete results replace it with its retry, and that valid attempt is written once."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    archive = Archive(env.run_dir)
    final = fixture_results(env, tmp_path)
    trials = [t for e in final["attempts"] for t in e["trials"]]
    infra = next(t for t in trials if t["validity"] == "infra_invalid")
    good = next(t for t in trials if t["validity"] == "valid")
    partial = copy.deepcopy(final)
    partial.update(complete=False, stopped="max_cost")
    for t in (t for e in partial["attempts"] for t in e["trials"] if t["task"] == infra["task"]
              and t["validity"] == "infra_invalid"):
        t["infra_retries"] = 0
    first = archive.add_attempts("c000", partial, "noise", archive.evolve_ref(), out=OUT)
    assert len(first) == 3 and infra["task"] not in {json.loads((f / "attempt.json").read_text())["task"]
                                                      for f in first if f.name == "attempt-2"}
    for key in ("reward", "outcome", "valid", "validity", "infra_reason", "rule_errors", "end_reason", "trial_dir",
                "cost_usd"):
        infra[key] = good[key]
    infra["infra_retries"] = 1
    second = archive.add_attempts("c000", final, "noise", archive.evolve_ref(), out=OUT)
    assert len(second) == 1
    record = json.loads((second[0] / "attempt.json").read_text())
    assert (record["task"], record["validity"], record["infra_retries"]) == (infra["task"], "valid", 1)
    assert archive.add_attempts("c000", final, "noise", archive.evolve_ref(), out=OUT) == []
    mine = [a for a in archive.attempts("c000") if a["source"]["out"] == OUT]
    assert len(mine) == 4 and not [a for a in mine if a["validity"] == "infra_invalid"]
    # An infra trial whose retries are used up is final even in an incomplete call.
    partial["attempts"][1]["trials"][1]["infra_retries"] = 1
    out = "host/c000/eval/noise-10"
    shutil.copytree(env.run_dir / OUT, env.run_dir / out)
    moved = json.loads(json.dumps(partial).replace(OUT, out))
    assert len(archive.add_attempts("c000", moved, "noise", archive.evolve_ref(), out=out)) == 4


def test_q_e3_2_every_task_and_trial_dir_is_checked_before_writing(tmp_path, monkeypatch):
    """Q-E3-2, Q-E3-5 (review F4, F9): one task outside EVOLVE, or one `trial_dir` outside the call's
    `<out>/jobs/` (directly or through a link), refuses the whole results before any attempt is written."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    archive = Archive(env.run_dir)
    results = fixture_results(env, tmp_path)
    before = files(env.run_dir / "candidates")
    mixed = copy.deepcopy(results)
    mixed["attempts"][1]["trials"][1]["task"] = "instance_heldout__zeta-" + "9" * 40
    with pytest.raises(ArchiveError, match="not EVOLVE tasks"):
        archive.add_attempts("c000", mixed, "noise", archive.evolve_ref(), out=OUT)
    outside = tmp_path / "outside"
    shutil.copytree(FIXTURES / "trial-decisions", outside / "trial-decisions")
    jobs = env.run_dir / OUT / "jobs" / "attempt-2"
    os.symlink(outside / "trial-decisions", jobs / "linked")
    for trial_dir in (outside / "trial-decisions/agent/decorum", jobs / "linked/agent/decorum",
                      jobs / "../../../noise-1/agent/decorum"):
        stray = copy.deepcopy(results)
        stray["attempts"][1]["trials"][1]["trial_dir"] = str(trial_dir)
        with pytest.raises(ArchiveError, match="not inside"):
            archive.add_attempts("c000", stray, "noise", archive.evolve_ref(), out=OUT)
    assert files(env.run_dir / "candidates") == before


def test_q_e3_5_another_dataset_is_refused_by_its_hash(tmp_path, monkeypatch):
    """Q-E3-5 (02 section 12): a ref with the EVOLVE name but another hash, or another name with the EVOLVE hash,
    is refused."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    archive = Archive(env.run_dir)
    results = fixture_results(env, tmp_path)
    name, content = archive.evolve_ref().split("@")
    for ref in (f"{name}@{'0' * 12}", f"validation-20@{content}"):
        with pytest.raises(ArchiveError, match="EVOLVE"):
            archive.add_attempts("c000", {**results, "dataset": ref}, "noise", archive.evolve_ref(), out=OUT)
        with pytest.raises(ArchiveError, match="EVOLVE"):
            archive.add_attempts("c000", results, "noise", ref, out=OUT)


def test_q_e3_2_write_attempt_returns_its_warnings(tmp_path, monkeypatch):
    """Review F2 support: the warnings of `digest.write_attempt` reach `add_attempts`' `on_warning`."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    archive = Archive(env.run_dir)
    results = fixture_results(env, tmp_path)
    session_dir = Path(results["attempts"][0]["trials"][0]["trial_dir"]) / "sessions" / "m1"
    (session_dir / "second.jsonl").write_text("{}\n")
    seen: list[str] = []
    archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=OUT, on_warning=seen.append)
    assert len(seen) == 1 and "sessions/m1/" in seen[0] and "EP-15" in seen[0]
