"""Q-E2-14 (07): whole rounds on the fake backend and the fake proposer with the real gates (EA-1, EA-8), on the
scenario `six_rounds`: flagged, stage 0 reject after repair, canary reject, stage 3 reject, void, flagged from a
non-base parent. Run twice; then `readjudicate` every candidate."""

from __future__ import annotations

import ast
from fractions import Fraction

import pytest

from conftest import EVOLVER
from e1_support import TASKS, snapshot
from loop import evolve
from loop import select as selection
from loop.archive import Archive
from six_rounds_support import OUTCOMES, head, six_rounds

TRACE_READERS = {"gates", "behaviour"}  # read trial folders (summary.json, sessions/), read-only
FORBIDDEN = {"time", "datetime", "random", "secrets", "uuid", "socket", "ssl", "http", "urllib", "requests", "os",
             "io", "pathlib", "shutil", "subprocess", "tempfile", "glob", "fcntl"}


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    root = tmp_path_factory.mktemp("six-rounds")
    first = six_rounds(root, "first")
    commit = head(first.tree)
    return first, six_rounds(root, "second"), commit


def test_q_e2_14_outcomes_parents_and_scores(runs):
    first, _, _ = runs
    assert {c: first.decision(c)["outcome"] for c in OUTCOMES} == OUTCOMES
    assert {c: first.meta(c)["parent"] for c in OUTCOMES} == {"c001": "c000", **{c: "c001" for c in list(OUTCOMES)[1:]}}
    assert first.meta("c002")["proposer"]["repaired"] is True and first.decision("c002")["stage"] == "stage0"
    assert first.decision("c004")["stage"] == "decide" and first.decision("c004")["conditions"]["c4"]["pass"] is False
    assert first.meta("c005")["selection"]["reason"] == "all_stalled"
    archive = Archive(first.run_dir)
    assert selection.score(archive.attempts("c006"), TASKS) == 19  # its fresh pass, not its stage 2 total of 20
    assert sum(a["pass"] is True for a in archive.attempts("c006") if a["stage"] == "full") == 20
    assert selection.score(archive.attempts("c000"), TASKS) == Fraction(69, 5)  # 13.8, from the noise passes
    assert first.state()["flagged"] == ["c000", "c001", "c006"] and first.state()["stop"]["reason"] == "max_rounds"
    assert all(first.decision(c)["parent"]["id"] == first.meta(c)["parent"] for c in OUTCOMES)


def test_q_e2_14_nothing_committed_during_the_rounds(runs):
    first, second, commit = runs
    assert head(first.tree) == commit
    assert not list((first.tree / "decorum" / "versions").glob("v*-r1"))
    assert all(first.meta(c)["promotion"] == {"state": "none", "commit": None} for c in OUTCOMES)
    assert "pending_promotion" not in first.state() and "promotions" not in first.state()


def test_q_e2_14_two_runs_are_byte_identical(runs):
    first, second, _ = runs

    def normal(env):
        return {k: v.replace(f'"{env.run_dir.name}"', '"<run>"') for k, v in snapshot(env.run_dir).items()}

    assert normal(first) == normal(second)


def test_q_e2_14_readjudicate_reports_no_difference(runs, capsys):
    first, _, _ = runs
    for cid in OUTCOMES:
        before = (first.run_dir / "candidates" / cid / "decision.json").read_bytes()
        capsys.readouterr()
        assert evolve.main(["readjudicate", cid, "--run", str(first.run_dir)]) == 0
        assert f"{cid}: {OUTCOMES[cid]}: no difference" in capsys.readouterr().out
        assert (first.run_dir / "candidates" / cid / "decision.json").read_bytes() == before


def test_q_e2_14_readjudicate_reports_a_difference(runs, tmp_path, capsys):
    """A stored decision that no longer matches its inputs is reported, and still not rewritten."""
    first, _, _ = runs
    path = first.run_dir / "candidates" / "c003" / "decision.json"
    original = path.read_text()
    try:
        path.write_text(original.replace('"rejected:canary_no_activation"', '"flagged"', 1))
        capsys.readouterr()
        assert evolve.main(["readjudicate", "c003", "--run", str(first.run_dir)]) == 0
        out = capsys.readouterr().out
        assert "1 difference(s)" in out and 'outcome: stored "flagged", now "rejected:canary_no_activation"' in out
        assert '"flagged"' in path.read_text()
    finally:
        path.write_text(original)


# The corpus loaders of leak.py (D8): the host builds the corpus through them (decisions.GateDecisions.corpus); the
# pure modules never call them, so leak's file reading (and dataset_file, which it imports) is confined to them.
CORPUS_LOADERS = {"read_dataset", "task_text", "load_corpus"}
FILE_SIDE = {"leak", "dataset_file"}


def _loop_imports(tree: ast.AST) -> tuple[set[str], set[str]]:
    """(top-level modules imported, loop modules imported) of a parsed module."""
    imported, loop = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
            if node.module == "loop":
                loop |= {a.name for a in node.names}
            elif node.module.startswith("loop."):
                loop.add(node.module.split(".")[1])
    return imported, loop


@pytest.mark.parametrize("module", ["gates", "select"])
def test_q_e2_14_gates_and_select_are_pure(module):
    """EA-8, transitively over the loop modules they import: no clock, network, random or file module is imported
    and no file is opened, except in leak.py's corpus loaders (and dataset_file, which only they use), which the
    pure modules never call. The prompt Evolver's gates count behaviour signatures in trial folders (PLAN.md 4.3):
    `gates` and `behaviour` may import `pathlib` to read `summary.json` and the session files, nothing else."""
    seen, todo = set(), [module]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        tree = ast.parse((EVOLVER / "loop" / f"{name}.py").read_text())
        imported, loop = _loop_imports(tree)
        todo += sorted(loop - {"dataset_file"} if name == "leak" else loop)
        if name == "leak":
            for fn in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
                names = {x.id for x in ast.walk(fn) if isinstance(x, ast.Name)}
                assert not names & {"os", "dataset_file", "open"} or fn.name in CORPUS_LOADERS, fn.name
            continue
        for node in ast.walk(tree):
            assert not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "open"), name
            used = {x.attr for x in ast.walk(node) if isinstance(x, ast.Attribute)
                    and isinstance(x.value, ast.Name) and x.value.id == "leak"}
            assert not used & CORPUS_LOADERS, (name, used)
        allowed = {"pathlib"} if name in TRACE_READERS else set()
        assert not imported & (FORBIDDEN - allowed), (name, imported & (FORBIDDEN - allowed))
    assert seen <= {"gates", "select", "leak", "behaviour"}, seen