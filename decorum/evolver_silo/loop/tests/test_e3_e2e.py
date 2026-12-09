"""E3 end to end (07 section 3, E3): Q-E3-1 (the layout, exactly), Q-E3-4 (index, history, task classes rebuilt to the
same bytes), Q-E3-5 (no held-out id, repository or text anywhere the proposer or the evidence reaches), Q-E3-6
(failure digest and candidates table at PROPOSE) and Q-E3-7 (a host path in a trace is scrubbed) on a `six_rounds`
run; Q-E3-2 (attempt writing) and Q-E3-5 (only EVOLVE is stored) through the real `archive.add_attempts`.

The `six_rounds` run here keeps its workspaces (`workspace.keep`), its VALIDATION and TEST split files are the
held-out stand-ins of `fixtures/datasets/heldout-*.json` (disjoint ids, their own hashes, a marker in their text),
and one trace of its third noise call carries host paths (a tool result naming them in agent 0's session, written
into the fake's trial folder by `inject_host_paths`), so the scrub is exercised end to end. Q-E3-2 copies the Silo
fixture trial (`fixtures/trial-silo`) into the trial folders of the contract's `results-complete.json` (its
rule-error trial's summary counts one rule error; its infra trial has no `summary.json`)."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import yaml

from conftest import FIXTURES, LOOP_FIXTURES
from e1_support import GIT_ENV, GIT_ID, SCENARIO_ENV, SWEPRO_DIR, TASKS, Env, config, make_tree, ready, scenario
from loop import decisions, digest
from loop.archive import Archive, ArchiveError
from loop.fake.backend import FakeBackend
from six_rounds_support import OUTCOMES, SIX_ROUNDS
from test_e3_digest import shuffle_listings

RESULTS = json.loads((FIXTURES / "results-complete.json").read_text())
TRIAL_SILO = LOOP_FIXTURES / "trial-silo"
# results-complete.json's trial folders -> the team trial folders they become
SILO_TRIALS = {"trial-decisions": "team-passed", "trial-failed": "team-failed", "trial-rule-error": "team-rule-error",
               "trial-no-summary": "team-infra"}
AGENTS = [f"agent-{i}" for i in range(5)]
TRACE = {"summary.json", "transcript.jsonl", "rule_log.jsonl", "sessions"}  # what a traced attempt folder copies
DECOY = "DECORUM-FIXTURE-DECOY-VERIFIER-OUTPUT"
CANDIDATE = {"version", "proposal.md", "check_plan.json", "meta.json", "decision.json", "stage0", "tasks"}


HELDOUT = {"validation-20": "heldout-validation", "test-30": "heldout-test"}
MARKER = "HELDOUT-TEXT-MARKER-5c1e"
INJECTED_CALL, INJECTED_TASK = "host/c000/eval/noise-3", TASKS[5]


def heldout_terms() -> list[str]:
    """Every held-out task id, repository and the marker of their text."""
    terms = {MARKER}
    for name in HELDOUT.values():
        data = json.loads((LOOP_FIXTURES / "datasets" / f"{name}.json").read_text())
        terms |= set(data["tasks"]) | {m["repo"] for m in data["task_meta"].values()}
    return sorted(terms)


def injected_paths(env: Env) -> list[str]:
    return [str(env.run_dir / "host" / "injected"), str(Path.home() / ".injected")]


def inject_host_paths(env: Env, mp: pytest.MonkeyPatch) -> None:
    """While `mp` holds: the fake backend's trial of `INJECTED_TASK` in `INJECTED_CALL` gets, at the end of agent
    0's session, a tool result that names host paths (as a real team run's trace could, in an error text)."""
    write = FakeBackend._write_trial

    def write_and_inject(self, out, job, trial, summary, attempt=1):
        write(self, out, job, trial, summary, attempt)
        if str(out).endswith(INJECTED_CALL) and trial["task"] == INJECTED_TASK:
            session = Path(trial["trial_dir"]) / "sessions" / "agent-0" / "agent-0.jsonl"
            with open(session, "a", encoding="utf-8") as f:
                f.write(json.dumps({"type": "tool_result", "round": 3, "tool": "wait",
                                    "result": {"paths": injected_paths(env)}}) + "\n")

    mp.setattr(FakeBackend, "_write_trial", write_and_inject)


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """`six_rounds` (`six_rounds_support.py`) with held-out splits, kept workspaces and host paths in one trace."""
    root = tmp_path_factory.mktemp("e3-six-rounds")
    tree = make_tree(root)
    for split, name in HELDOUT.items():
        shutil.copy(LOOP_FIXTURES / "datasets" / f"{name}.json", tree / "decorum/evolver_silo/splits" / f"{split}.json")
    git = {**os.environ, **GIT_ENV}
    subprocess.run(["git", *GIT_ID, "-C", str(tree), "commit", "-q", "-a", "-m", "held-out splits"], check=True,
                   env=git)
    env = Env(root, None, config(root, stop={"max_rounds": 6}, noise={"passes": 5}, workspace={"keep": True}),
              copy.deepcopy(SIX_ROUNDS))
    done = env.evolve_proc("init", "--config", str(env.config_path))
    assert done.returncode == 0, (done.stdout[-2000:], done.stderr)
    with pytest.MonkeyPatch.context() as mp:  # the noise run in this process, so that one trace can be written to
        mp.setenv(SCENARIO_ENV, str(env.scenario_path))
        mp.setenv("SWEPRO_DIR", SWEPRO_DIR)
        inject_host_paths(env, mp)
        assert env.evolve("noise") == 0
    done = env.evolve_proc("run")
    assert done.returncode == 0, (done.stdout[-2000:], done.stderr)
    return env


RAW_NAMES = ("verifier", "regrade", "reward.json", "reward.txt", "test-output.txt", "result.json", "config.json",
             "jobs", "kernel_exit.json", "case", "job.json", "record.json", "bridge.log")


def evidence_files(run_dir: Path) -> list[Path]:
    """The evidence: everything under `candidates/` and the run-level `history.md` and `task_classes.json`."""
    found = [p for p in (run_dir / "candidates").rglob("*")]
    return found + [run_dir / n for n in ("history.md", "task_classes.json") if (run_dir / n).exists()]


def workspace_files(env: Env) -> list[Path]:
    root = Path(yaml.safe_load(env.config_path.read_text())["workspace"]["root"]) / env.run_dir.name
    return list(root.rglob("*"))


def raw_material(paths: list[Path]) -> list[str]:
    """Paths that are, or hold, raw trial output: a raw file or folder name, the verifier decoy, a reward field."""
    hits = [str(p) for p in paths if p.name in RAW_NAMES]
    for p in paths:
        if p.is_file() and not p.is_symlink():
            text = p.read_bytes().decode("utf-8", errors="replace")
            if DECOY in text or re.search(r'"(reward|grade_source)"\s*:', text):
                hits.append(str(p))
    return hits


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# ------------------------------------------------------------------------------------------------------ Q-E3-1
def test_q_e3_1_layout_is_exact(run):
    """Q-E3-1 (02 section 2.2; EA-4, EA-6): the layout checker finds nothing; each candidate holds exactly its
    files; every attempt folder holds `attempt.json` and `trial.md`, and a traced one `summary.json`,
    `transcript.jsonl`, `rule_log.jsonl` and `sessions/agent-<i>/agent-<i>.jsonl` for the five agents; nothing of
    `host/` is inside `candidates/`; sentinel and re-run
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
        assert {"attempt.json", "trial.md"} <= names <= {"attempt.json", "trial.md", *TRACE}
        if "summary.json" in names:
            assert names == {"attempt.json", "trial.md", *TRACE}
            sessions = {p.name: p for p in (folder / "sessions").iterdir()}  # sessions/<agent>/<agent>.jsonl
            assert sorted(sessions) == AGENTS
            assert all([f.name for f in d.iterdir()] == [f"{n}.jsonl"] for n, d in sessions.items())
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
    the file system listing its folders in a random order (`os.listdir` and `os.scandir`)."""
    archive = Archive(run.run_dir)
    ids = ["c000", *OUTCOMES]
    paths = [run.run_dir / "history.md", run.run_dir / "task_classes.json",
             *(run.run_dir / "candidates" / c / "tasks" / "index.md" for c in ids)]
    before = {p: p.read_bytes() for p in paths}
    shuffle_listings(monkeypatch, 7)
    decisions.write_evidence(archive, *ids)
    decisions.write_task_classes(archive)  # written once: the same inputs leave it as it is
    assert {p: p.read_bytes() for p in paths} == before


def test_q_e3_4_history_index_and_task_classes(run):
    """Q-E3-4 (02 sections 5.8 to 5.10): one history row per attempt, sorted by candidate, task, attempt, with
    results PASS, FAIL, INFRA (the fake's trials are never RULE_ERROR); one index row per EVOLVE task; task_classes.json
    written once with the totals 14, 13, 15, 14, 13 and mean 13.8; the noise run's behaviour-activity table."""
    archive = Archive(run.run_dir)
    rows = [line.split(" | ") for line in (run.run_dir / "history.md").read_text().splitlines()[2:]]
    attempts = [a for c in ["c000", *OUTCOMES] for a in archive.attempts(c)]
    assert len(rows) == len(attempts)
    keys = [(r[0].lstrip("| "), r[3], int(r[4])) for r in rows]
    assert keys == sorted(keys) and {r[6] for r in rows} == {"PASS", "FAIL", "INFRA"}
    for cid in ["c000", *OUTCOMES]:
        index = (run.run_dir / "candidates" / cid / "tasks" / "index.md").read_text().splitlines()
        assert len(index) == 4 + len(TASKS) and index[2].startswith("| task | class | parent_class |")
    record = json.loads((run.run_dir / "task_classes.json").read_text())
    assert record["totals"] == [14, 13, 15, 14, 13] and record["mean"] == 13.8 and record["passes"] == 5
    assert record["counts"] == {"always": 12, "never": 4, "flaky": 4, "unknown": 0}
    assert record["health"]["passed"] is True
    assert (run.run_dir / "host" / "behaviour-activity.md").read_text().startswith("# Behaviour activity of c000")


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


def silo_trial(dest: Path, *, infra: bool = False, rule_error: bool = False, passed: bool = True) -> Path:
    """The Silo fixture trial at `dest`, with a decoy verifier output; an infra trial has no `summary.json`; a
    rule-error trial's summary counts one rule error; a failed one says the team did not agree."""
    shutil.copytree(TRIAL_SILO, dest)
    (dest / "verifier" / "test-output.txt").write_text(f"{DECOY}\n")
    path = dest / "agent" / "decorum" / "summary.json"
    if infra:
        path.unlink()
        return dest
    summary = json.loads(path.read_text())
    summary["rule_errors"] = int(rule_error)
    if not passed:
        summary["team"].update(success=False, partial_score=0.0, agents_correct=0.0,
                               failure_labels=["consensus_failure"])
    path.write_text(json.dumps(summary, indent=2) + "\n")
    return dest


def fixture_results(env, tmp_path: Path, out: str = OUT) -> dict:
    """`results-complete.json` as a noise call of `c000` in this run: its four trial folders made from the Silo
    fixture trial (`SILO_TRIALS`) in the call's job folders `<out>/jobs/<job>/`, as `cli.md` places them; the run's
    dataset and hashes; this arm's mode, models and thinking setting."""
    results = copy.deepcopy(RESULTS)
    state, meta = env.state(), env.meta("c000")
    results.update(dataset=f"{state['dataset']['name']}@{state['dataset']['hash']}", mode="silo",
                   version=meta["version_name"], version_sha256=meta["version_sha256"],
                   kernel_sha256=state["kernel_sha256"],
                   models={"manager": "local/fake-team", "member": "local/fake-team"},
                   thinking={"manager": "on", "member": "on"})
    for entry in results["attempts"]:
        job = env.run_dir / out / "jobs" / entry["job"]
        for trial in entry["trials"]:
            old = trial["trial_dir"].split("/")[0]
            name = SILO_TRIALS[old]
            if not (job / name).exists():
                silo_trial(job / name, infra=trial["validity"] == "infra_invalid",
                           rule_error=trial["validity"] == "rule_invalid", passed=trial["reward"] == 1)
            if trial["end_reason"] is not None:
                trial["end_reason"] = "all_finalized"
            trial["trial_dir"] = str(job / name / "agent" / "decorum")
    return results


def test_q_e3_2_attempts_through_add_attempts(tmp_path, monkeypatch):
    """Q-E3-2 (EA-5, EA-14, EA-19): through `archive.add_attempts` only the fixed list is copied (one session file
    per agent), no verifier file or reward reaches `runs/`; `attempt.json` has the fields of 02 section 5.6 with
    `pass: null` for the infra trial, a scored fail for the rule-error trial, and the key `source`; a second
    collection adds nothing; a changed source file is never copied over a finished folder; one folder per trial; no
    absolute host path in a copied file."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    archive = Archive(env.run_dir)
    results = fixture_results(env, tmp_path)
    out = OUT
    written = archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=out)
    assert len(written) == 4
    for folder in written:
        assert {"attempt.json", "trial.md"} <= {p.name for p in folder.iterdir()} <= {"attempt.json", "trial.md", *TRACE}
        for path in folder.rglob("*"):
            if path.is_file():
                text = path.read_text(errors="replace")
                assert DECOY not in text and str(tmp_path) not in text and str(Path.home()) not in text
        for session in (folder / "sessions").glob("*"):  # one file per agent: <agent>/<agent>.jsonl
            assert session.name in AGENTS and [p.name for p in session.iterdir()] == [f"{session.name}.jsonl"]
    records = [json.loads((f / "attempt.json").read_text()) for f in written]
    assert all(r["source"]["out"] == out and set(r["source"]) == {"out", "attempt_index", "task", "job"}
               for r in records)
    infra = [r for r in records if r["validity"] == "infra_invalid"]
    assert len(infra) == 1 and infra[0]["pass"] is None and infra[0]["scored"] is False
    (broken,) = [r for r in records if r["validity"] == "rule_invalid"]  # a rule's check raised: a scored fail
    assert (broken["pass"], broken["scored"], broken["valid"], broken["rule_errors"]) == (False, True, False, 1)
    assert sorted(r["pass"] for r in records if r["validity"] == "valid") == [False, True]
    before = files(env.run_dir / "candidates")
    assert archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=out) == []
    summary = Path(results["attempts"][0]["trials"][0]["trial_dir"]) / "summary.json"
    assert '"llm_calls": 15' in summary.read_text()
    summary.write_text(summary.read_text().replace('"llm_calls": 15', '"llm_calls": 16', 1))
    assert archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=out) == []
    assert files(env.run_dir / "candidates") == before
    # Raw trial folders (verifier/ included) stay in the call's job folders under host/ (cli.md `<out>/jobs/`,
    # EA-5); none of them reaches the evidence.
    assert (env.run_dir / OUT / "jobs" / "attempt-1" / "team-passed" / "verifier").is_dir()
    assert not raw_material(evidence_files(env.run_dir))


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
    # `final` (no later run of the call is collected, review F1): the pending infra trial is archived as it stands
    partial["attempts"][1]["trials"][1]["infra_retries"] = 0
    out = "host/c000/eval/noise-11"
    shutil.copytree(env.run_dir / OUT, env.run_dir / out)
    moved = json.loads(json.dumps(partial).replace(OUT, out))
    written = archive.add_attempts("c000", moved, "noise", archive.evolve_ref(), out=out, final=True)
    assert len(written) == 4
    assert "infra_invalid" in [json.loads((f / "attempt.json").read_text())["validity"] for f in written]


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
    silo_trial(outside / "team-passed")
    jobs = env.run_dir / OUT / "jobs" / "attempt-2"
    os.symlink(outside / "team-passed", jobs / "linked")
    for trial_dir in (outside / "team-passed/agent/decorum", jobs / "linked/agent/decorum",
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
    session_dir = Path(results["attempts"][0]["trials"][0]["trial_dir"]) / "sessions" / "agent-1"
    (session_dir / "second.jsonl").write_text("{}\n")
    seen: list[str] = []
    archive.add_attempts("c000", results, "noise", archive.evolve_ref(), out=OUT, on_warning=seen.append)
    assert len(seen) == 1 and "sessions/agent-1/" in seen[0] and "EP-15" in seen[0]


# -------------------------------------------------------------------- Q-E3-5, Q-E3-7, EA-5 on the six_rounds run
def test_q_e3_5_no_heldout_id_repository_or_text_reaches_evidence_or_workspaces(run):
    """Q-E3-5 (02 section 12; EA-31, EA-47): no VALIDATION or TEST task id, repository or text marker is under
    `candidates/`, in `history.md` or `task_classes.json`, under `host/*/proposer/`, in any kept workspace or in
    `evolve.log`. The terms are in the tree's split files, so the search could find them."""
    splits = b"".join(p.read_bytes() for p in (run.tree / "decorum" / "evolver_silo" / "splits").glob("*.json"))
    terms = heldout_terms()
    assert all(t.encode() in splits for t in terms if t != MARKER)
    workspaces = workspace_files(run)
    kept = {p.parents[1].name for p in workspaces if p.name == "history.md" and p.parent.name == "evidence"}
    assert kept == set(OUTCOMES)  # every round's workspace was kept
    places = [*evidence_files(run.run_dir), *run.run_dir.glob("host/*/proposer/**/*"), *workspaces,
              run.run_dir / "host" / "evolve.log"]
    hits = []
    for path in places:
        if path.is_file() and not path.is_symlink():
            text = path.read_bytes().decode("utf-8", errors="replace")
            hits += [f"{path}: {t}" for t in terms if t in text]
        hits += [f"{path}: {t}" for t in terms if t in path.name]
    assert hits == []


def test_q_e3_7_host_paths_in_a_six_rounds_trace_are_scrubbed(run):
    """Q-E3-7 (EP-43): the host paths injected into one trace of the third noise call (the run folder and the home
    folder) are in the raw trial folder, and in the archive only as `<host>/...`; neither the evidence nor any
    workspace's copy of it names the run folder, the tree or the home folder."""
    archive = Archive(run.run_dir)
    (record,) = [a for a in archive.attempts("c000") if a["source"]["out"] == INJECTED_CALL
                 and a["task"] == INJECTED_TASK]
    folder = run.run_dir / "candidates" / "c000" / "tasks" / INJECTED_TASK / f"attempt-{record['attempt']}"
    session = (folder / "sessions" / "agent-0" / "agent-0.jsonl").read_text()
    assert '"<host>/host/injected"' in session and '"<host>/.injected"' in session
    raw = list((run.run_dir / INJECTED_CALL / "jobs").glob(
        f"*/{INJECTED_TASK[:32]}__*/agent/decorum/sessions/agent-0/*.jsonl"))
    assert len(raw) == 1 and all(f'"{p}"' in raw[0].read_text() for p in injected_paths(run))
    evidence = [*evidence_files(run.run_dir),
                *(p for p in workspace_files(run) if "evidence" in p.relative_to(run.root).parts)]
    assert any(p.name == "agent-0.jsonl" and "<host>/.injected" in p.read_text() for p in evidence
               if "workspaces" in p.parts)  # the scrubbed trace is what a workspace's evidence holds
    needles = (str(run.run_dir), str(run.tree), f"{Path.home()}/")
    assert [str(p) for p in evidence if p.is_file() and not p.is_symlink()
            and any(n in p.read_bytes().decode("utf-8", errors="replace") for n in needles)] == []


def test_ea_5_raw_trial_folders_stay_in_the_job_folders(run):
    """EA-5, Q-E3-2 (as reworded with the E3 milestone review): raw trial folders stay in each call's job folders
    `host/<c>/eval/<stage>-<n>/jobs/` (cli.md `<out>/jobs/`); no raw trial file, verifier output or reward is under
    `candidates/`, in `history.md`, an index or `task_classes.json`, or in any workspace."""
    raw = list(run.run_dir.glob("host/*/eval/*/jobs/*/*/verifier"))
    assert raw and all(p.relative_to(run.run_dir).parts[2] == "eval" for p in raw)
    assert raw_material(evidence_files(run.run_dir)) == []
    assert raw_material(workspace_files(run)) == []
