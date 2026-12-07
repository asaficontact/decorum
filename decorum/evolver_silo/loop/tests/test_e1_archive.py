"""Q-E1-1 (archive files, EA-4, EA-10, EA-12, 02 section 5) and Q-E1-2 (ids are never reused, EA-11)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys

import pytest
import yaml

from conftest import EVOLVER, REPO_ROOT
from e1_support import Env, config, ready, scenario
from loop import hashes
from loop.archive import Archive, ArchiveError, read_json, write_json_atomic

ARCH = (REPO_ROOT / "docs/PRDs/phase-2-evolver/02-architecture.md").read_text()
SCENARIOS = EVOLVER / "loop" / "fake" / "scenarios"


def section(number: str) -> str:
    m = re.search(rf"^### {re.escape(number)} .*?(?=^### |^## )", ARCH, flags=re.M | re.S)
    assert m, number
    return m.group(0)


def table_fields(number: str) -> set[str]:
    """The field names of a schema table of 02 section 5: every backticked name of a row's first cell."""
    names = set()
    for line in section(number).splitlines():
        if line.startswith("| `"):
            names |= {n.removesuffix("[]") for n in re.findall(r"`([^`]+)`", line.split("|")[1])}
    return names


def example(number: str) -> dict:
    block = re.search(r"```json\n(.*?)```", section(number), flags=re.S).group(1)
    return json.loads(block)


def skeleton(root, monkeypatch, **cfg) -> Env:
    env = ready(root, monkeypatch, config(root, stop={"max_rounds": 3}, **cfg),
                yaml.safe_load((SCENARIOS / "skeleton_three.yaml").read_text()))
    assert env.evolve("run") == 0
    return env


def test_q_e1_1_init_writes_state_meta_and_spend_of_section_5(tmp_path, monkeypatch):
    """Q-E1-1: `init` writes state.json, spend.json and c000's meta.json with exactly the fields of 02 section 5
    and `schema_version: 1`; c000 is the base and has no proposal.md, check_plan.json or stage0/ (EA-4)."""
    env = Env(tmp_path, monkeypatch)
    assert env.evolve("init") == 0
    state, spend, meta = env.state(), env.spend(), env.meta("c000")
    assert set(state) == table_fields("5.2") | {"schema_version"}
    assert set(meta) == table_fields("5.3") | {"schema_version"}
    assert set(spend) == table_fields("5.7") | {"schema_version"}
    assert state["schema_version"] == meta["schema_version"] == spend["schema_version"] == 1
    assert state["flagged"] == ["c000"] and state["next_candidate"] == 1 and state["phase"] == "init"
    assert meta["version_name"] == "v000-silo-base" and meta["parent"] is None and meta["status"] == "flagged"
    base = env.run_dir / "candidates" / "c000"
    assert {p.name for p in base.iterdir()} == {"version", "meta.json"}
    silo_base = env.tree / "decorum/evolver_silo/versions/v000-silo-base"  # run.base_version
    assert sorted(p.name for p in (base / "version").iterdir()) == ["manifest.json", "rulebook.py", "wiring.json"]
    for rel in ("rulebook.py", "wiring.json", "manifest.json"):
        assert (base / "version" / rel).read_bytes() == (silo_base / rel).read_bytes()
    assert meta["version_sha256"] == hashes.hash_version(silo_base)


def test_q_e1_1_files_of_a_round_have_the_fields_of_section_5(tmp_path, monkeypatch):
    """Q-E1-1: the files a round writes (decision.json, attempt.json, result-N.json, spend entries, fingerprint
    lines) carry exactly the fields of their 02 section 5 tables."""
    env = skeleton(tmp_path, monkeypatch)
    for cid in ("c001", "c002", "c003"):
        assert set(env.decision(cid)) == table_fields("5.5") | {"schema_version"}
        assert set(env.meta(cid)) == table_fields("5.3") | {"schema_version"}
    attempts = list((env.run_dir / "candidates").glob("*/tasks/*/attempt-*/attempt.json"))
    assert attempts
    for path in attempts:
        record = read_json(path)
        assert set(record) == table_fields("5.6") | {"schema_version"}
        assert set(record["source"]) == {"out", "attempt_index", "task", "job"}
    result = read_json(env.run_dir / "host/c001/proposer/result-1.json")
    assert set(result) == table_fields("5.11") | {"schema_version"}
    entry_fields = set(re.search(r"`\{ (id, at.*?) \}`", section("5.7")).group(1).split(", "))
    assert all(set(e) == entry_fields for e in env.spend()["entries"])
    assert all(set(f) == table_fields("5.16") for f in env.fingerprints())


def test_q_e1_1_examples_of_section_5_round_trip(tmp_path):
    """Q-E1-1: every JSON example of 02 section 5 that the archive writes round-trips through its writer."""
    archive = Archive(tmp_path / "run")
    state = {k: v for k, v in example("5.2").items() if k != "schema_version"}
    archive.write_state(state)
    assert archive.state() == example("5.2")
    meta = example("5.3")
    archive.create(meta)
    assert archive.get(meta["id"]) == meta
    decision = example("5.5")
    archive.write_decision(decision["id"], decision)
    assert archive.decision(decision["id"]) == decision
    for number in ("5.6", "5.7", "5.10", "5.14"):  # attempt.json itself is digest.write_attempt's (Q-E3-2)
        write_json_atomic(tmp_path / f"{number}.json", example(number))
        assert read_json(tmp_path / f"{number}.json") == example(number)


def test_q_e1_1_add_attempts_guards_and_idempotency(tmp_path, monkeypatch):
    """Q-E1-1, EA-14, EA-39, 02 section 12: `add_attempts` skips trials whose source key is recorded, and refuses
    results of a dataset other than EVOLVE and unlocked results."""
    env = ready(tmp_path, monkeypatch)
    archive = Archive(env.run_dir)
    results = read_json(env.run_dir / "host/c000/eval/noise-1/results.json")
    ref = archive.evolve_ref()
    before = archive.attempts("c000")
    assert archive.add_attempts("c000", results, "noise", ref, out="host/c000/eval/noise-1") == []
    assert archive.attempts("c000") == before
    with pytest.raises(ArchiveError):
        archive.add_attempts("c000", {**results, "dataset": "validation-20@00ab8dfeb0cf"}, "noise",
                             "validation-20@00ab8dfeb0cf", out="host/c000/eval/noise-9")
    with pytest.raises(ArchiveError):
        archive.add_attempts("c000", {**results, "unlocked": True}, "noise", ref, out="host/c000/eval/noise-9")
    with pytest.raises(ArchiveError):
        archive.add_attempts("c000", {**results, "version_sha256": "0" * 64}, "noise", ref, out="x")
    assert archive.attempts("c000") == before


def test_q_e1_1_decision_is_written_once(tmp_path, monkeypatch):
    """Q-E1-1, EA-12: a second decision.json write is refused and the first is kept."""
    env = skeleton(tmp_path, monkeypatch)
    archive = Archive(env.run_dir)
    before = (env.run_dir / "candidates/c002/decision.json").read_bytes()
    with pytest.raises(ArchiveError):
        archive.write_decision("c002", {"id": "c002", "outcome": "flagged"})
    assert (env.run_dir / "candidates/c002/decision.json").read_bytes() == before


def test_q_e1_1_kill_between_temporary_write_and_rename(tmp_path):
    """Q-E1-1, EA-10: a process killed after writing `<name>.tmp` and before the rename leaves the old file whole,
    and nothing reads the partial file."""
    path = tmp_path / "state.json"
    write_json_atomic(path, {"value": "old"})
    script = (
        "import os, signal, sys\n"
        f"sys.path.insert(0, {str(EVOLVER)!r})\n"
        "from loop import archive\n"
        "os.replace = lambda *a: os.kill(os.getpid(), signal.SIGKILL)\n"
        f"archive.write_json_atomic({str(path)!r}, {{'value': 'new' * 100000}})\n")
    done = subprocess.run([sys.executable, "-c", script], capture_output=True)
    assert done.returncode == -9
    assert read_json(path) == {"value": "old"}
    assert (tmp_path / "state.json.tmp").exists()


def _folder_digest(folder):
    return hashlib.sha256(b"".join(p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file())).hexdigest()


def test_q_e1_2_ids_never_reused(tmp_path, monkeypatch):
    """Q-E1-2, EA-11: (a) a crash before meta.json leaves c003 with no meta; (b) state.next_candidate below the
    highest folder; (c) the counter deleted. The next id is c004 in every case; the orphan becomes
    void:interrupted; no existing folder is deleted or overwritten."""
    env = ready(tmp_path, monkeypatch, scen=scenario(proposer={"knobs": ["no_change"]}))
    assert env.evolve("run", "--rounds", "2") == 0
    digests = {c: _folder_digest(env.run_dir / "candidates" / c) for c in ("c001", "c002")}
    killed = env.evolve_proc("run", "--rounds", "1",
                             scen=scenario(proposer={"knobs": ["no_change"]}, kill_host_at="select:before_marker"))
    assert killed.returncode == -9, killed.stderr
    orphan = env.run_dir / "candidates" / "c003"
    assert orphan.is_dir() and not (orphan / "meta.json").exists()

    archive = Archive(env.run_dir)
    state = archive.state()
    for broken in ({**state, "next_candidate": 1},  # (b) the counter below the highest folder
                   {k: v for k, v in state.items() if k != "next_candidate"}):  # (c) the counter deleted
        archive.write_state({k: v for k, v in broken.items() if k != "schema_version"})
        assert archive.allocate() == "c004"
        (env.run_dir / "candidates" / "c004").rmdir()
    archive.write_state({k: v for k, v in state.items() if k != "schema_version"})

    assert env.evolve("run", "--rounds", "1") == 0  # (a): the orphan is voided, the round gets c004
    assert env.meta("c003")["outcome"] == "void:interrupted" and env.decision("c003")["stage"] == "select"
    assert env.meta("c004")["status"] == "rejected"
    assert {c: _folder_digest(env.run_dir / "candidates" / c) for c in ("c001", "c002")} == digests


def test_q_e1_2_ids_unique_and_increasing_over_30_rounds(tmp_path, monkeypatch):
    """Q-E1-2: over a 30-round run the ids are unique and increasing."""
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 30}),
                scenario(proposer={"knobs": ["no_change"]}))
    assert env.evolve("run") == 0
    ids = sorted(p.name for p in (env.run_dir / "candidates").iterdir())
    assert ids == [f"c{i:03d}" for i in range(31)]
    rounds = [env.meta(c)["round"] for c in ids[1:]]
    assert rounds == list(range(1, 31))
    assert env.state()["stop"]["reason"] == "max_rounds"
