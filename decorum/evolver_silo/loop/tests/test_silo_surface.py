"""The Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md sections 2 to 5): a Silo version and its hash,
`new_version.sh`, `silobench` datasets and `silo/make_datasets.py`, behaviour signatures, the stage 0 checks that
are the surface's own, the launcher's settings, and `evaluate.sh --backend faux` on the Silo fixture trial.

Free and self-contained: no Silo-Bench checkout, no model. The tests that run the bridge are in
`test_silo_launch.py` (marker `needs_silo_bench`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from conftest import CONTRACTS, EVOLVER, LOOP_FIXTURES
from loop import behaviour, dataset_file, gates, hashes, leak, paths
from loop import select as selection

sys.path.insert(0, str(EVOLVER))
from silo import make_datasets, run_silo  # noqa: E402

BASE = EVOLVER / "versions" / "v000-silo-base"
FIXTURE = LOOP_FIXTURES / "trial-silo"
SUMMARY = FIXTURE / "agent" / "decorum" / "summary.json"
RULE = '''

@rule(
    applies_to="finalize",
    max_blocks=2,
    statement="Read before you finalize.",
    message="You have {unread} unread message(s).",
)
def read_first(event, view):
    return view.unread == 0
'''


def files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


def instance(case_id: str = "I-01", agents: int = 5, shard: str = "[5, 7, 11]") -> dict:
    """A small Silo-Bench instance in the benchmark's own shape."""
    return {"case_id": case_id, "case_name": "Made-up Sum", "paradigm": "Paradigm II",
            "task_description": "Add up every agent's numbers.\nYou (Agent {agent_id}) hold: {input_shard}",
            "metadata": {"optimal_topology": "Star", "optimal_message_count": "8 messages"},
            "agent_configs": [{"agent_id": i, "input_shard": shard, "expected_output": 4242} for i in range(agents)],
            "expected_output": {"is_segmented": False, "format_description": "All agents submit the same number."}}


# ------------------------------------------------------------------------------------------ a Silo version
def test_the_base_version_is_a_silo_version_folder_with_a_schema_valid_manifest():
    assert sorted(p.name for p in BASE.iterdir()) == ["manifest.json", "rulebook.py", "wiring.json"]
    manifest = json.loads((BASE / "manifest.json").read_text())
    schema = json.loads((CONTRACTS / "manifest.schema.json").read_text())
    errors = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(manifest)]
    # the contract lets only `v000-base` be a root; this arm's root is the one manifest that differs there
    assert all("parent" in e or "None is not" in e for e in errors), errors
    assert (manifest["name"], manifest["parent"], manifest["changes"]) == ("v000-silo-base", None, [])
    assert len(json.loads((BASE / "wiring.json").read_text())["edges"]) == 10


def test_hash_version_covers_the_rulebook_and_the_wiring_and_not_the_manifest(tmp_path):
    v = shutil.copytree(BASE, tmp_path / "v")
    base = hashes.hash_version(v)
    assert base == hashes.hash_version(BASE) and len(base) == 64
    (v / "manifest.json").write_text("{}")
    (v / "notes.md").write_text("not a version entry")
    assert hashes.hash_version(v) == base
    (v / "rulebook.py").write_text((BASE / "rulebook.py").read_text() + RULE)
    changed = hashes.hash_version(v)
    assert changed != base
    (v / "wiring.json").write_text(json.dumps({"edges": [[0, 1], [1, 2], [2, 3], [3, 4]]}))
    assert hashes.hash_version(v) not in (base, changed)


def test_new_version_copies_the_parent_and_rewrites_the_manifest(tmp_path):
    versions = tmp_path / "versions"
    versions.mkdir()
    shutil.copytree(BASE, versions / "v000-silo-base")
    script = EVOLVER / "new_version.sh"
    done = subprocess.run([str(script), "v000-silo-base", "v001-child", "--dest", str(versions)],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    child = versions / "v001-child"
    assert done.stdout.strip() == str(child.resolve())
    manifest = json.loads((child / "manifest.json").read_text())
    lock = json.loads(paths.kernel_lock().read_text())
    assert (manifest["name"], manifest["parent"], manifest["changes"], manifest["scores"]) == \
        ("v001-child", "v000-silo-base", [], [])
    assert manifest["parent_sha256"] == hashes.hash_version(BASE)
    assert manifest["kernel_sha256"] == lock["kernel_sha256"]
    assert (child / "rulebook.py").read_bytes() == (BASE / "rulebook.py").read_bytes()
    for args, code in ((["v000-silo-base", "v001-child", "--dest", str(versions)], 2),  # the destination exists
                       (["nope", "v002-x", "--dest", str(versions)], 2),
                       (["v000-silo-base", "Bad Name", "--dest", str(versions)], 1),
                       (["v000-silo-base"], 1)):
        assert subprocess.run([str(script), *args], capture_output=True).returncode == code, args
    assert sorted(p.name for p in versions.iterdir()) == ["v000-silo-base", "v001-child"]  # nothing left behind


# ------------------------------------------------------------------------------------------------ datasets
def test_make_datasets_writes_a_dataset_file_and_task_folders_without_data_or_answer(tmp_path, monkeypatch):
    source = tmp_path / "I-01_n5.json"
    source.write_text(json.dumps(instance()))
    out, tasks = tmp_path / "splits", tmp_path / "tasks"
    assert make_datasets.main(["--instances", str(source), "--name", "smoke-1", "--out", str(out),
                               "--tasks-dir", str(tasks)]) == 0
    data = dataset_file.load(out / "smoke-1.json")
    assert (data.benchmark, data.tasks, data.ref.split("@")[0]) == ("silobench", ("I-01_s0",), "smoke-1")
    assert data.task_meta["I-01_s0"] == {"repo": "silo-bench/I-01", "language": "paradigm-ii", "patch_lines": 5}
    text = (tasks / "I-01_s0" / "instruction.md").read_text()
    assert "Made-up Sum" in text and "{input_shard}" in text
    assert "[5, 7, 11]" not in text and "4242" not in text
    monkeypatch.setenv("SILO_TASKS_DIR", str(tasks))
    assert dataset_file.task_text("silobench", "I-01_s0") == text
    assert json.loads(dataset_file.instance_file("I-01_s0").read_text())["case_id"] == "I-01"
    with pytest.raises(dataset_file.DatasetError):
        dataset_file.instance_file("I-99_s0")


def test_make_datasets_from_the_sets_of_a_search(tmp_path):
    instances = tmp_path / "instances"
    instances.mkdir()
    sets = {"split_sha256": "ab" * 32}
    for name, first in (("training", 101), ("validation", 201), ("final_check", 301), ("held_out", 401)):
        rows = []
        for task_type in ("I-01", "II-11"):
            for seed in (first, first + 1):
                f = instances / f"{task_type}_{seed}.json"
                f.write_text(json.dumps(instance(task_type)))
                rows.append({"id": f"{task_type}_s{seed}", "task_type": task_type, "seed": seed,
                             "task_file": f"/work/instances/{f.name}"})
        sets[name] = rows
    (tmp_path / "sets.json").write_text(json.dumps(sets))
    out, tasks = tmp_path / "splits", tmp_path / "tasks"
    args = ["--sets", str(tmp_path), "--out", str(out), "--tasks-dir", str(tasks),
            "--path-map", f"/work/instances={instances}"]
    assert make_datasets.main(args) == 0
    assert sorted(p.name for p in out.iterdir()) == ["evolve-4.json", "heldout-4.json", "test-4.json",
                                                      "validation-4.json"]
    assert dataset_file.load(out / "evolve-4.json").tasks == ("I-01_s101", "I-01_s102", "II-11_s101", "II-11_s102")
    assert len(list(tasks.iterdir())) == 16
    assert make_datasets.main([*args, "--only", "evolve", "--limit", "1", "--out", str(tmp_path / "small")]) == 0
    assert dataset_file.load(tmp_path / "small" / "evolve-2.json").tasks == ("I-01_s101", "II-11_s101")
    assert make_datasets.main(args) == 0  # the same again changes nothing and is not refused
    (instances / "I-01_101.json").write_text(json.dumps(instance("I-01", shard="[1]")))
    with pytest.raises(SystemExit):  # another instance under a task id that exists
        make_datasets.main(args)


def _search_sets(tmp_path: Path, **extra) -> tuple[Path, list[str]]:
    """A search's `sets.json` (two task types, two instances of each per set), and make_datasets' arguments."""
    instances = tmp_path / "instances"
    instances.mkdir()
    sets = {"n_agents": 5, "train_task_types": ["I-01", "II-11"], "held_out_task_types": ["III-21"],
            "seeds": {"training": [101, 102]}, "split_sha256": "ab" * 32, **extra}
    for name, first in (("training", 101), ("validation", 201), ("final_check", 301), ("held_out", 401)):
        rows = []
        for task_type in ("I-01", "II-11"):
            for seed in (first, first + 1):
                f = instances / f"{task_type}_{seed}.json"
                f.write_text(json.dumps(instance(task_type)))
                rows.append({"id": f"{task_type}_s{seed}", "task_type": task_type, "seed": seed,
                             "task_file": f"/work/instances/{f.name}"})
        sets[name] = rows
    (tmp_path / "sets.json").write_text(json.dumps(sets))
    return tmp_path / "sets.json", ["--sets", str(tmp_path), "--out", str(tmp_path / "splits"), "--tasks-dir",
                                    str(tmp_path / "tasks"), "--path-map", f"/work/instances={instances}"]


def test_make_datasets_lock_records_the_silo_bench_split_and_the_files(tmp_path):
    import hashlib

    sets_file, args = _search_sets(tmp_path)
    assert make_datasets.main([*args, "--lock", "--limit", "2"]) == 0
    out = tmp_path / "splits"
    lock = json.loads((out / "splits.lock.json").read_text())
    assert (lock["split_sha256"], lock["sets_sha256"]) == ("ab" * 32, hashlib.sha256(sets_file.read_bytes()).hexdigest())
    assert (lock["train_task_types"], lock["held_out_task_types"], lock["seeds"], lock["limit"], lock["n_agents"]) == \
        (["I-01", "II-11"], ["III-21"], {"training": [101, 102]}, 2, 5)
    assert re.fullmatch(r"[0-9a-f]{40}", lock["script_commit"])
    assert set(lock["splits"]) == {"evolve", "validation", "test", "heldout"}
    for split, entry in lock["splits"].items():
        data = dataset_file.load(out / f"{entry['name']}.json")
        assert (entry["hash"], entry["tasks"], entry["set"]) == (data.hash, len(data.tasks), make_datasets.SETS[split])
    before = (out / "splits.lock.json").read_bytes()
    with pytest.raises(SystemExit, match="locked once"):  # never replaced, even with --force
        make_datasets.main([*args, "--lock", "--force"])
    assert (out / "splits.lock.json").read_bytes() == before
    assert make_datasets.main(args) == 0  # the dataset files alone may be written again


@pytest.mark.parametrize("extra, problem", [
    (["--only", "evolve"], "without --only"),
    (["--instances", "x.json"], None),  # argparse refuses --sets with --instances first
])
def test_make_datasets_lock_needs_the_whole_sets(tmp_path, extra, problem, capsys):
    _, args = _search_sets(tmp_path)
    with pytest.raises(SystemExit):
        make_datasets.main([*args, "--lock", *extra])
    if problem:
        assert problem in capsys.readouterr().err
    assert not (tmp_path / "splits" / "splits.lock.json").exists()


def test_make_datasets_lock_refuses_sets_without_a_frozen_split(tmp_path):
    _, args = _search_sets(tmp_path, split_sha256=None)
    with pytest.raises(SystemExit, match="no split_sha256"):
        make_datasets.main([*args, "--lock"])
    assert not (tmp_path / "splits").exists()


# ------------------------------------------------------------------------------------- behaviour signatures
def fixture_trial(tmp_path: Path, **team) -> Path:
    folder = tmp_path / "trial"
    folder.mkdir(exist_ok=True)
    summary = json.loads(SUMMARY.read_text())
    summary["team"].update(team)
    (folder / "summary.json").write_text(json.dumps(summary))
    return folder


@pytest.mark.parametrize("expected", [
    {"metric": "rule_blocks", "min_count": 1},
    {"metric": "rule_blocks", "rule": "hear_before_finalize", "min_count": 2},
    {"metric": "wiring_blocks", "from": 0, "to": 3, "min_count": 1},
    {"metric": "messages", "from": 4, "max_count": 0},
    {"metric": "actions", "action": "read", "min_count": 10},
])
def test_a_valid_signature_has_no_problems(expected):
    assert behaviour.problems(expected) == []


@pytest.mark.parametrize("expected", [
    {"metric": "spawns", "min_count": 1},
    {"metric": "rule_blocks"},
    {"metric": "rule_blocks", "min_count": 1, "max_count": 0},
    {"metric": "rule_blocks", "min_count": 0},
    {"metric": "rule_blocks", "max_count": 1},
    {"metric": "rule_blocks", "rule": "not a name", "min_count": 1},
    {"metric": "messages", "from": 2, "to": 2, "min_count": 1},
    {"metric": "messages", "from": "0", "min_count": 1},
    {"metric": "actions", "action": "think", "min_count": 1},
    {"metric": "actions", "min_count": 1},
    {"metric": "wiring_blocks", "rule": "x", "min_count": 1},
    "rule_blocks",
])
def test_an_invalid_signature_is_named(expected):
    assert behaviour.problems(expected)


def test_counts_are_read_from_the_summary(tmp_path):
    trial = fixture_trial(tmp_path, blocks={"total": 7, "by_rule": {"a": 3, "b": 2}, "by_pair": {"0->3": 1, "4->3": 1}},
                          messages={"sent": 6, "by_pair": {"0->1": 2, "1->0": 1, "2->1": 3}},
                          actions={"post": 8, "read": 5, "wait": 2, "finalize": 9})
    count = lambda **sig: behaviour.count(trial, sig)  # noqa: E731
    assert (count(metric="rule_blocks"), count(metric="rule_blocks", rule="a"), count(metric="rule_blocks", rule="z")) \
        == (5, 3, 0)
    assert (count(metric="wiring_blocks"), count(metric="wiring_blocks", to=3),
            count(metric="wiring_blocks", **{"from": 4, "to": 3}), count(metric="wiring_blocks", **{"from": 3})) \
        == (2, 2, 1, 0)
    assert (count(metric="messages"), count(metric="messages", to=1), count(metric="messages", **{"from": 1})) \
        == (6, 5, 1)
    assert count(metric="actions", action="finalize") == 9
    assert behaviour.holds(trial, {"metric": "rule_blocks", "rule": "a", "min_count": 3})
    assert not behaviour.holds(trial, {"metric": "rule_blocks", "rule": "a", "min_count": 4})
    assert behaviour.holds(trial, {"metric": "messages", "from": 3, "max_count": 0})
    assert not behaviour.holds(trial, {"metric": "messages", "from": 0, "max_count": 0})
    assert behaviour.count(None, {"metric": "rule_blocks"}) == 0
    assert behaviour.count(tmp_path / "missing", {"metric": "rule_blocks"}) == 0
    assert behaviour.describe({"metric": "rule_blocks", "rule": "a", "min_count": 1}) == "rule_blocks (rule a) >= 1"
    assert behaviour.describe({"metric": "messages", "from": 4, "to": 0, "max_count": 0}) == \
        "messages (from 4, to 0) = 0"


@pytest.mark.parametrize("signature,n", [
    ({"metric": "rule_blocks", "rule": "hear_before_finalize"}, 3), ({"metric": "rule_blocks"}, 2),
    ({"metric": "rule_blocks", "rule": "hear_before_finalize"}, 0), ({"metric": "wiring_blocks"}, 4),
    ({"metric": "wiring_blocks", "from": 0, "to": 3}, 1), ({"metric": "wiring_blocks", "to": 0}, 2),
    ({"metric": "messages", "from": 4, "to": 0}, 0), ({"metric": "messages"}, 0),
    ({"metric": "messages", "from": 1}, 5), ({"metric": "actions", "action": "wait"}, 11),
])
def test_set_count_makes_the_count_of_a_signature_what_was_asked(tmp_path, signature, n):
    summary = json.loads(SUMMARY.read_text())
    behaviour.set_count(summary, signature, n)
    folder = tmp_path / "t"
    folder.mkdir()
    (folder / "summary.json").write_text(json.dumps(summary))
    assert behaviour.count(folder, signature) == n
    blocks = summary["team"]["blocks"]
    assert blocks["total"] == sum(blocks["by_rule"].values()) + sum(blocks["by_pair"].values())
    assert summary["team"]["messages"]["sent"] == sum(summary["team"]["messages"]["by_pair"].values())


def test_the_profile_of_the_fixture_trial(tmp_path):
    prof = behaviour.profile(fixture_trial(tmp_path))
    assert (prof["rounds"], prof["messages"], prof["rule_blocks"], prof["wiring_blocks"], prof["replies"],
            prof["unparsed_replies"], prof["agents_finalized"], prof["timed_out"]) == (3, 10, 0, 0, 15, 0, 5, 0)
    assert prof["actions"] == {"post": 10, "read": 10, "wait": 5, "finalize": 5}
    assert behaviour.profile(tmp_path / "missing")["rounds"] == 0


# ------------------------------------------------------------------------------------------------- stage 0
def child_of(parent: dict[str, bytes], *, rulebook: bytes | None = None, wiring: bytes | None = None,
             changes: list | None = None) -> dict[str, bytes]:
    child = dict(parent)
    if rulebook is not None:
        child["rulebook.py"] = rulebook
    if wiring is not None:
        child["wiring.json"] = wiring
    manifest = json.loads(parent["manifest.json"])
    manifest["changes"] = changes if changes is not None else []
    child["manifest.json"] = json.dumps(manifest).encode()
    return child


RULE_CHANGE = {"component": "rule", "key": "rulebook.py:read_first", "what": "added a rule", "why": "agents did not read"}
WIRING_CHANGE = {"component": "prompt", "key": "wiring.json", "what": "a chain", "why": "too many messages"}
CHAIN = json.dumps({"edges": [[0, 1], [1, 2], [2, 3], [3, 4]]}).encode()


def test_an_arm_names_the_files_a_child_may_change():
    assert gates.editable("rules") == ("rulebook.py",)
    assert gates.editable("topology") == ("wiring.json",)
    assert gates.editable("both") == gates.editable(None) == ("rulebook.py", "wiring.json")
    parent = files(BASE)
    both = child_of(parent, rulebook=parent["rulebook.py"] + RULE.encode(), wiring=CHAIN)
    codes = lambda arm: [(f.code, f.file) for f in gates.forbidden_files(parent, both, gates.editable(arm))]  # noqa: E731
    assert codes("both") == []
    assert codes("rules") == [("forbidden_file", "wiring.json")]
    assert codes("topology") == [("forbidden_file", "rulebook.py")]
    stray = {**both, "notes.md": b"x"}
    assert [f.file for f in gates.forbidden_files(parent, stray)] == ["notes.md"]


def test_the_size_of_a_change_is_measured_over_both_files():
    parent = files(BASE)
    child = child_of(parent, rulebook=parent["rulebook.py"] + RULE.encode(), wiring=CHAIN)
    size = gates.measure_size(parent, child)
    assert size["version_bytes"] == len(child["rulebook.py"]) + len(child["wiring.json"])
    assert size["changed_lines"] == len(RULE.splitlines()) + len(parent["wiring.json"].splitlines()) + 1
    assert gates.size_findings(size, gates.Limits()) == []
    codes = [f.code for f in gates.size_findings(size, gates.Limits(changed_lines=3, version_bytes=10))]
    assert codes == ["too_many_lines", "version_too_large"]
    assert all(code in selection.STAGE0_CODES for code in codes)


def test_the_manifest_must_name_every_changed_file_with_a_what_and_a_why():
    parent = files(BASE)
    rulebook = parent["rulebook.py"] + RULE.encode()
    find = lambda child: [(f.code, f.file) for f in gates.version_findings(parent, child)]  # noqa: E731
    assert find(child_of(parent, rulebook=rulebook, changes=[RULE_CHANGE])) == []
    assert find(child_of(parent, rulebook=rulebook, changes=[{**RULE_CHANGE, "key": "rulebook.py"}])) == []
    assert find(child_of(parent, rulebook=rulebook, wiring=CHAIN, changes=[RULE_CHANGE, WIRING_CHANGE])) == []
    for changes in ([], [WIRING_CHANGE], [{**RULE_CHANGE, "component": "prompt"}], [{**RULE_CHANGE, "why": " "}],
                    [{**RULE_CHANGE, "key": "rulebook.pyx"}]):
        assert find(child_of(parent, rulebook=rulebook, changes=changes)) == [("version_invalid", "manifest.json")]
    assert find(child_of(parent, rulebook=rulebook, wiring=CHAIN, changes=[RULE_CHANGE])) == \
        [("version_invalid", "manifest.json")]
    broken = child_of(parent, rulebook=rulebook, changes=[RULE_CHANGE])
    broken["manifest.json"] = b"{ not json"
    assert find(broken) == [("version_invalid", "manifest.json")]
    missing = child_of(parent, rulebook=rulebook, changes=[RULE_CHANGE])
    del missing["wiring.json"]
    assert ("version_invalid", "wiring.json") in find(missing)
    assert find(child_of(parent, rulebook=b"\xff\xfe", changes=[RULE_CHANGE]))[0] == ("version_invalid", "rulebook.py")


def test_the_stage0_checks_records_become_findings_with_the_surface_codes():
    record = lambda step, status, message=None: {"step": step, "status": status, "code": None, "message": message,  # noqa: E731
                                                 "file": None, "line": None, "key": None, "seconds": 0}
    assert gates.smoke_findings(gates.GateRun(0, False, [record("rulebook", "pass")])) == []
    failed = gates.GateRun(1, False, [record("rulebook", "fail", "line 8: loops are not allowed"),
                                      record("wiring", "fail", "the network is not connected"),
                                      record("smoke", "skip", "not run")])
    found = gates.smoke_findings(failed)
    assert [(f.code, f.id) for f in found] == [("rulebook_invalid", "G0.6"), ("wiring_invalid", "G0.6")]
    assert "loops are not allowed" in found[0].message
    assert [f.code for f in gates.smoke_findings(gates.GateRun(1, False, [record("smoke", "fail", "a rule raised")]))] \
        == ["smoke_failed"]
    assert [f.code for f in gates.smoke_findings(gates.GateRun(1, False, []))] == ["smoke_failed"]
    assert [f.code for f in gates.smoke_findings(gates.GateRun(None, True, []))] == ["smoke_timeout"]
    for code in ("rulebook_invalid", "wiring_invalid", "smoke_failed", "smoke_timeout", "version_invalid"):
        assert code in selection.STAGE0_CODES


def test_the_leak_scan_reads_the_lines_added_to_either_file():
    parent = files(BASE)
    child = child_of(parent, rulebook=parent["rulebook.py"] + b"# about I-02_s101\n",
                     wiring=json.dumps({"edges": json.loads(parent["wiring.json"])["edges"],
                                        "prompt_changes": {"0": "collect the parts"}}, indent=1).encode())
    hunks = gates.added_hunks(parent, child)
    assert {h.file for h in hunks} == {"rulebook.py", "wiring.json"}
    assert any("I-02_s101" in line for h in hunks for line in h.lines)
    assert gates.added_hunks(parent, dict(parent)) == []
    assert isinstance(hunks[0], leak.Hunk)


def plan(tasks: list[str], expected: dict) -> dict:
    return {"treatment_tasks": tasks, "expected": expected, "rationale": "r", "expected_effect": "e"}


def test_the_check_plan_needs_a_change_of_the_arms_file_and_a_signature_new_against_the_parent(tmp_path):
    parent = files(BASE)
    rules_child = child_of(parent, rulebook=parent["rulebook.py"] + RULE.encode(), changes=[RULE_CHANGE])
    wiring_child = child_of(parent, wiring=CHAIN, changes=[WIRING_CHANGE])
    quiet = fixture_trial(tmp_path)  # the parent's trace: no block
    classes = {"t1": "never", "t2": "never", "t3": "always"}
    check = lambda p, child, arm="both", traces=None: [  # noqa: E731
        f.detail for f in gates.validate_check_plan(
            p, classes=classes, evolve_tasks=["t1", "t2", "t3"], parent_files=parent, child_files=child,
            parent_traces=traces if traces is not None else {t: [("attempt-1", quiet)] for t in ("t1", "t2", "t3")},
            editable=gates.editable(arm))]
    good = plan(["t1", "t2"], {"metric": "rule_blocks", "rule": "read_first", "min_count": 1})
    assert check(good, rules_child) == []
    assert check(good, rules_child, "rules") == []
    assert check(good, wiring_child, "rules") == ["surface_not_changed"]
    assert check(good, rules_child, "topology") == ["surface_not_changed"]
    assert check(plan(["t1", "t2"], {"metric": "spawns", "min_count": 1}), rules_child) == ["expected"]
    assert check(plan(["t1", "t3"], good["expected"]), rules_child) == ["treatment_not_never"]
    assert check(plan(["t1"], good["expected"]), rules_child) == ["treatment_tasks"]
    # an appearance must be new: the parent already delivers messages, so `messages >= 1` proves nothing
    assert check(plan(["t1", "t2"], {"metric": "messages", "min_count": 1}), rules_child) == \
        ["expected_vs_parent", "expected_vs_parent"]
    # a removal needs the behaviour in every parent trace: the parent sends 0->1, and never 0->3
    assert check(plan(["t1", "t2"], {"metric": "messages", "from": 0, "to": 1, "max_count": 0}), wiring_child) == []
    assert check(plan(["t1", "t2"], {"metric": "messages", "from": 0, "to": 3, "max_count": 0}), wiring_child) == \
        ["expected_vs_parent", "expected_vs_parent"]
    assert check(good, rules_child, traces={}) == ["expected_vs_parent", "expected_vs_parent"]


def test_stage0_as_a_whole_on_a_good_child_and_on_an_unchanged_one(tmp_path):
    parent = files(BASE)
    child = child_of(parent, rulebook=parent["rulebook.py"] + RULE.encode(), changes=[RULE_CHANGE])
    quiet = fixture_trial(tmp_path)
    proposal = "".join(f"## {h}\n\ntext\n\n" for h in gates.PROPOSAL_HEADINGS).encode()
    good = plan(["t1", "t2"], {"metric": "rule_blocks", "rule": "read_first", "min_count": 1})
    inputs = dict(try_number=1, child_name="v001-x", proposal=proposal, plan=json.dumps(good).encode(),
                  changed_paths=["decorum/versions/v001-x/rulebook.py", "decorum/versions/v001-x/manifest.json"],
                  parent_files=parent, child_files=child, parent_sha256="a" * 64, child_sha256="b" * 64,
                  corpus=leak.load_corpus({}, span=8, allow=[]),
                  classes={"t1": "never", "t2": "never"}, evolve_tasks=["t1", "t2"],
                  parent_traces={"t1": [("attempt-1", quiet)], "t2": [("attempt-1", quiet)]},
                  editable=gates.editable("rules"))
    result = gates.stage0(gates.Stage0Inputs(**inputs))
    assert (result.findings, result.outcome, result.repair, result.form) == ([], None, False, "appearance")
    assert result.size == gates.measure_size(parent, child)
    same = gates.stage0(gates.Stage0Inputs(**{**inputs, "child_sha256": "a" * 64}))
    assert same.outcome == "rejected:no_change"
    outside = gates.stage0(gates.Stage0Inputs(**{**inputs, "editable": gates.editable("topology"), "try_number": 2}))
    assert outside.outcome == "rejected:forbidden_file"
    assert [f.code for f in outside.findings] == ["forbidden_file", "check_plan_invalid"]


# ------------------------------------------------------------------------------------------- the launcher
def settings(**env) -> tuple:
    return run_silo.team_settings({"AUTHORITY_MODEL": "local/qwen", "SILO_API_BASE": "http://a/v1", **env})


def test_the_launcher_builds_the_teams_settings_from_its_environment():
    s, models, thinking, extra = settings(SILO_API_BASE="http://a/v1, http://b/v1", SILO_MAX_ROUNDS="12",
                                          SILO_TEMPERATURE="1.0", SILO_TOP_K="20", SILO_MAX_TOKENS="8192",
                                          SILO_CONTEXT_LIMIT="17408", SILO_RUNS_PER_ENDPOINT="4,6",
                                          SILO_USD_PER_MTOK_IN="0.1", SILO_API_KEY="secret-value",
                                          AUTHORITY_THINKING="off")
    assert (s["provider"], s["model"], s["api_bases"]) == ("local", "qwen", ["http://a/v1", "http://b/v1"])
    assert (s["max_rounds"], s["context_limit"], s["runs_per_endpoint"], s["usd_per_mtok_in"]) == (12, 17408, [4, 6], 0.1)
    assert s["llm_params"] == {"temperature": 1.0, "top_k": 20, "max_tokens": 8192,
                               "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    assert models == {"manager": "local/qwen", "member": "local/qwen"}
    assert thinking == {"manager": "off", "member": "off"}
    # the key never enters the settings a job file carries: it is named, and handed to the trial's process
    assert s["api_key"] == "env:SILO_API_KEY" and "secret-value" not in json.dumps(s)
    assert extra == {"SILO_API_KEY": "secret-value"}
    assert settings()[0]["max_rounds"] == 30 and settings()[3] == {"SILO_API_KEY": "EMPTY"}


def test_the_scripted_stand_in_needs_no_server_and_no_key():
    s, models, _, extra = run_silo.team_settings({"AUTHORITY_MODEL": "scripted/scripted",
                                                   "SILO_SCRIPTED_PASS_RATE": "0.25"})
    assert (s["model"], s["scripted"], s["api_key"], extra) == ("scripted", {"pass_rate": 0.25}, "unused", {})
    assert models["manager"] == "scripted/scripted"


@pytest.mark.parametrize("env", [
    {"AUTHORITY_MODEL": ""}, {"AUTHORITY_MODEL": "qwen"}, {"WORKER_MODEL": "local/other"},
    {"AUTHORITY_THINKING": "high"}, {"WORKER_THINKING": "off"}, {"SILO_API_BASE": ""},
    {"SILO_MAX_ROUNDS": "0"}, {"SILO_TEMPERATURE": "warm"}, {"SILO_EXTRA_BODY": "[1]"},
    {"SILO_RUNS_PER_ENDPOINT": "4,x"}, {"SILO_API_KEY": "env:NOT_SET_ANYWHERE"},
])
def test_the_launcher_refuses_a_bad_setting(env):
    with pytest.raises(run_silo.Refused):
        settings(**env)


def test_the_key_can_come_from_the_env_file_by_name(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("OTHER=1\nexport SILO_API_KEY='from-file'\nPARLEY_API_KEY=parley\n")
    assert settings(ENV_FILE=str(env_file))[3] == {"SILO_API_KEY": "from-file"}
    assert settings(ENV_FILE=str(env_file), SILO_API_KEY="env:PARLEY_API_KEY")[3] == {"SILO_API_KEY": "parley"}
    assert settings(ENV_FILE=str(env_file), SILO_API_KEY="from-env")[3] == {"SILO_API_KEY": "from-env"}


def test_the_rule_mode_of_a_job_switches_the_rulebook_as_a_whole(tmp_path):
    v = shutil.copytree(BASE, tmp_path / "v")
    (v / "rulebook.py").write_text((BASE / "rulebook.py").read_text() + RULE)
    assert run_silo.rule_names(v) == ["read_first"]
    assert run_silo.rule_mode("", v) == ("enforce", {}, "enforce")
    assert run_silo.rule_mode("all=enforce", v) == ("enforce", {}, "enforce")
    assert run_silo.rule_mode("all=describe_only", v) == ("describe_only", {"read_first": "describe_only"}, "announce")
    for bad in ("read_first=describe_only", "all=enforce all=describe_only", "all=off"):
        with pytest.raises(run_silo.Refused):
            run_silo.rule_mode(bad, v)
    assert (run_silo.attempt_of("attempt-3-retry-1"), run_silo.attempt_of("job"), run_silo.task_seed("I-02_s101"),
            run_silo.task_seed("I-02")) == (3, 1, 101, None)


# --------------------------------------------------------------------------- evaluate.sh on the faux backend
def evaluate(tmp_path: Path, *flags: str, rewards: dict | None = None, env: dict | None = None,
             dataset: Path | None = None) -> tuple[subprocess.CompletedProcess, Path]:
    out = tmp_path / "eval"
    e = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})}
    if rewards is not None:
        (tmp_path / "rewards.json").write_text(json.dumps(rewards))
        e["DECORUM_FAUX_REWARDS"] = str(tmp_path / "rewards.json")
    done = subprocess.run([str(EVOLVER / "evaluate.sh"), str(BASE),
                           str(dataset or LOOP_FIXTURES / "datasets" / "fixture-2.json"), "--backend", "faux",
                           "--no-manifest-write", "--out", str(out), *flags], capture_output=True, text=True, env=e)
    return done, out


def test_a_faux_evaluation_writes_schema_valid_results_of_mode_silo(tmp_path):
    tasks = json.loads((LOOP_FIXTURES / "datasets" / "fixture-2.json").read_text())["tasks"]
    activation = [{"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 2}]
    done, out = evaluate(tmp_path, "--attempts", "2", "--retry-infra", "1", rewards={"*": {
        tasks[0]: [{"reward": 1, "activation": activation, "cost_usd": 0.25}, 0],
        tasks[1]: ["infra_error_once", "rule_error"]}})
    assert done.returncode == 0, done.stderr
    results = json.loads((out / "results.json").read_text())
    schema = json.loads((CONTRACTS / "results.schema.json").read_text())
    problems = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(results)]
    # the contract's lists are the kernel's: this arm's mode (`silo`) and thinking setting (`on`) are the only
    # values outside them (docs/PRDs/evolver-silo/PLAN.md section 3)
    assert all("'silo' is not one of" in p or "'on' is not" in p for p in problems), problems
    assert (results["complete"], results["mode"], results["backend"], results["rule_mode"]) == \
        (True, "silo", "faux", "enforce")
    assert results["models"] == {"manager": "scripted/scripted", "member": "scripted/scripted"}
    assert results["version_sha256"] == hashes.hash_version(BASE)
    first, second = ({t["task"]: t for t in a["trials"]} for a in results["attempts"])
    assert (first[tasks[0]]["outcome"], first[tasks[0]]["cost_usd"], second[tasks[0]]["outcome"]) == ("passed", 0.25, "failed")
    assert (first[tasks[1]]["outcome"], first[tasks[1]]["infra_retries"]) == ("passed", 1)
    assert (second[tasks[1]]["outcome"], second[tasks[1]]["validity"], second[tasks[1]]["rule_errors"]) == \
        ("invalid", "rule_invalid", 1)
    trial = Path(first[tasks[0]]["trial_dir"])
    summary = json.loads((trial / "summary.json").read_text())
    assert (summary["mode"], summary["version"]["name"], summary["task"]["id"]) == ("silo", "v000-silo-base", tasks[0])
    assert behaviour.count(trial, {"metric": "rule_blocks", "rule": "hear_before_finalize"}) == 2
    assert sorted(p.name for p in trial.iterdir()) == ["kernel_exit.json", "rule_log.jsonl", "sessions",
                                                        "summary.json", "transcript.jsonl"]
    failed = json.loads((Path(second[tasks[0]]["trial_dir"]) / "summary.json").read_text())
    assert (failed["team"]["success"], failed["team"]["failure_labels"]) == (False, ["consensus_failure"])


@pytest.mark.parametrize("flags,env,needle", [
    (("--mode", "lead"), {}, "--mode"),
    (("--backend", "prime"), {}, "--backend"),
    (("--rule-mode", "some_rule=describe_only"), {}, "all=enforce or all=describe_only"),
])
def test_evaluate_refuses_what_this_arm_does_not_have(tmp_path, flags, env, needle):
    done, out = evaluate(tmp_path, *flags, env=env)
    assert done.returncode == 2 and needle in done.stderr
    assert not (out / "results.json").exists()


def test_describe_only_is_recorded_for_the_whole_rulebook(tmp_path):
    done, out = evaluate(tmp_path, "--rule-mode", "all=describe_only")
    assert done.returncode == 0, done.stderr
    results = json.loads((out / "results.json").read_text())
    assert (results["rule_mode"], results["rule_modes"]) == ("describe_only", {})  # the base version has no rule


def test_a_real_backend_needs_the_teams_model_named(tmp_path):
    out = tmp_path / "eval"
    env = {k: v for k, v in os.environ.items() if k not in ("AUTHORITY_MODEL", "WORKER_MODEL")}
    done = subprocess.run([str(EVOLVER / "evaluate.sh"), str(BASE), str(LOOP_FIXTURES / "datasets" / "fixture-2.json"),
                           "--backend", "local", "--no-manifest-write", "--out", str(out), "--dry-run"],
                          capture_output=True, text=True, env={**env, "PYTHONDONTWRITEBYTECODE": "1"})
    assert done.returncode == 2 and "AUTHORITY_MODEL" in done.stderr
