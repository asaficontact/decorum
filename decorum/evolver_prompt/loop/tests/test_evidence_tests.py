"""The grading output in the evidence: `tests.md` and trial.md's `## Test result` section (owner request 2026-12-02,
ported from the rules Evolver's PR #50), and the leak scan that keeps that text out of `playbook/lead.md`.

Free tests on small synthetic verifier folders (go test, testify, ginkgo, pytest, jest), a build failure, regrade
precedence, the caps, the faux lead-mode trial fixture, and G0.7 with the evidence's test output; one
`needs_phase1_jobs` test on a real base-1 trial read in place (the grading logs do not depend on the mode). The rules
Evolver's verified system prompts (`prompts/<agent>.md`) are not ported: phase 1 renders forum-mode prompts only.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import LOOP_FIXTURES, PHASE1_JOBS
from e2_helpers import corpus
from loop import dataset_file, decisions, digest, gates, grading, leak

LEAD_TRIAL = LOOP_FIXTURES / "trial-lead"
ESC = "\x1b"
ATTEMPT = {"task": "t", "candidate": "c001", "attempt": 2}


def verifier(trial: Path, stdout: str = "", stderr: str | None = None, *, required: int = 1, passed: int = 0,
             missing: list[str] | None = None, output: list[tuple[str, str]] | None = None,
             folder: str = "verifier") -> Path:
    """A verifier folder in the format of phase 1's Pier and Prime jobs."""
    v = trial / folder
    v.mkdir(parents=True, exist_ok=True)
    result = "PASSED" if missing is None else "FAILED"
    summary = (f"Applying test patch...\nRequired tests: {required}\nPassed tests: {passed}\n"
               f"Required tests that passed: {passed}\n\nRESULT: {result}\n")
    if missing is not None:
        summary += f"Missing tests: {missing!r}\n"
    (v / "test-stdout.txt").write_text(summary)
    (v / "output.json").write_text(json.dumps({"tests": [{"name": n, "status": s} for n, s in output or []]}))
    (v / "run-script-stdout.txt").write_text(stdout)
    if stderr is not None:
        (v / "run-script-stderr.txt").write_text(stderr)
    (v / "reward.txt").write_text("1" if missing is None else "0")
    return trial


GO = f"""Running selected tests: TestLoad TestServer
=== RUN   TestLoad
=== RUN   TestLoad/defaults
    config_test.go:10: Setting env 'X=1'
    config_test.go:98:
        \tError Trace:\t/app/internal/config/config_test.go:98
        \tError:      \tNot equal:
        \t            \texpected: &config.Config{{Ratio:0.5}}
        \t            \tactual  : &config.Config{{Ratio:1}}
        \t            \tDiff:
        \t            \t--- Expected
        \t            \t+++ Actual
        \t            \t-   Ratio: 0.5
        \t            \t+   Ratio: 1
        \tTest:       \tTestLoad/defaults
--- FAIL: TestLoad (0.23s)
    --- FAIL: TestLoad/defaults (0.00s)
    --- PASS: TestLoad/other (0.00s)
{ESC}[31mFAIL{ESC}[0m
FAIL\tgo.example.io/app/internal/config\t0.273s
FAIL\tgo.example.io/app/internal/server [build failed]
"""
GO_STDERR = """# go.example.io/app/internal/server
internal/server/grpc.go:32:24: undefined: tracing.NewPropagator
"""
GINKGO = (f"Running Suite: Artwork Suite - /app\n{ESC}[38;5;243m------------------------------{ESC}[0m\n"
          f"{ESC}[38;5;9m• [FAILED] [0.001 seconds]{ESC}[0m\n"
          f"{ESC}[0mArtwork {ESC}[38;5;243mreader {ESC}[38;5;9m{ESC}[1m[It] returns a PNG for a PNG{ESC}[0m\n"
          f"  {ESC}[38;5;9m[FAILED] Expected\n      <string>: \n  to equal\n      <string>: image/png{ESC}[0m\n"
          f"  In [It] at: /app/core/artwork/artwork_internal_test.go:185\n"
          f"{ESC}[38;5;9m{ESC}[1mFAIL!{ESC}[0m -- 19 Passed | 1 Failed\n--- FAIL: TestArtwork (0.01s)\n")
PYTEST = """[gw0] [ 48%] PASSED test/units/test_api.py::test_publish_failure[Error when publishing: 500]
[gw1] [ 50%] FAILED test/units/test_api.py::test_cache_dir
=================================== FAILURES ===================================
________________________________ test_cache_dir ________________________________

    def test_cache_dir(tmp_path):
>       assert api.cache_dir() == str(tmp_path)
E       AssertionError: assert '/root/.cache' == '/tmp/x'
E         - /tmp/x
E         + /root/.cache

test/units/test_api.py:42: AssertionError
__________________ ERROR collecting test_prepare_multipart.py __________________
E   ImportError: cannot import name 'prepare_multipart' from 'app.urls'
=========================== short test summary info ============================
FAILED test/units/test_api.py::test_cache_dir - AssertionError: assert '/root/.cache' == '/tmp/x'
ERROR test/units/test_prepare_multipart.py
========================= 1 failed, 40 passed in 7.50s =========================
"""
JEST = """PASS test/other-test.tsx
  ✓ renders (21 ms)
FAIL test/components/Tab-test.tsx
  <Tab />
    ✓ renders the tab (12 ms)
    ✕ does not render the login section when disabled (25 ms)

  ● <Tab /> › login › does not render the login section when disabled

    expect(jest.fn()).toHaveBeenCalledWith(...expected)

    Expected: "feature_login_show"
    Received
           1: "feature_login_show", null

      1353 |             const { queryByText } = render(getComponent());
    > 1355 |             expect(spy).toHaveBeenCalledWith("feature_login_show");
           |                         ^

      at Object.toHaveBeenCalledWith (test/components/Tab-test.tsx:1355:38)

Tests:       1 failed, 58 passed, 59 total
"""


def result(tmp_path: Path, stdout: str, stderr: str | None = None, **kw) -> grading.TestResult:
    r = grading.read_result(verifier(tmp_path / "trial", stdout, stderr, **kw))
    assert r is not None
    return r


def test_go_testify_and_build_failure(tmp_path):
    r = result(tmp_path, GO, GO_STDERR, required=2, passed=0, missing=["TestLoad", "TestServer"],
               output=[("TestLoad", "FAILED")])
    assert (r.result, r.required, r.passed, r.missing, r.others) == ("FAILED", 2, 0, ["TestLoad", "TestServer"], [])
    text = "\n".join(r.excerpt)
    for line in ("--- FAIL: TestLoad", "--- FAIL: TestLoad/defaults", "Error Trace:  /app/internal/config/config_test",
                 "-  Ratio: 0.5", "+  Ratio: 1", "[build failed]", "[stderr]",
                 "internal/server/grpc.go:32:24: undefined: tracing.NewPropagator"):
        assert line in text, line
    assert ESC not in text and "--- PASS" not in text and "Setting env" not in text
    assert r.excerpt.index("[stderr]") > max(i for i, x in enumerate(r.excerpt) if "build failed" in x)


def test_ginkgo_ansi_stripped(tmp_path):
    r = result(tmp_path, GINKGO, missing=["TestArtwork"])
    text = "\n".join(r.excerpt)
    assert ESC not in text and "[38;5" not in text
    assert "[FAILED] Expected" in text and "<string>: image/png" in text and "[It] returns a PNG for a PNG" in text
    assert "--- FAIL: TestArtwork" in text


def test_pytest_failures_and_collection_error(tmp_path):
    missing = ["test/units/test_api.py::test_cache_dir", "test/units/test_prepare_multipart.py::test_empty"]
    r = result(tmp_path, PYTEST, required=42, passed=40, missing=missing)
    text = "\n".join(r.excerpt)
    for line in ("E  AssertionError: assert '/root/.cache' == '/tmp/x'", "ERROR collecting test_prepare_multipart.py",
                 "ImportError: cannot import name 'prepare_multipart'", "test/units/test_api.py:42: AssertionError",
                 "FAILED test/units/test_api.py::test_cache_dir - AssertionError"):
        assert line in text, line
    assert "PASSED" not in text and "Error when publishing" not in text  # a passing line is never an excerpt


def test_jest_block(tmp_path):
    name = "test/components/Tab-test.tsx | login | does not render the login section when disabled"
    r = result(tmp_path, JEST, required=59, passed=58, missing=[name])
    text = "\n".join(r.excerpt)
    for line in ("FAIL test/components/Tab-test.tsx", "✕ does not render the login section",
                 "● <Tab /> › login › does not render the login section when disabled",
                 'Expected: "feature_login_show"', '> 1355 |'):
        assert line in text, line
    assert "✓" not in text and "at Object." not in text and "1353 |" not in text


def test_build_failure_with_missing_tests_rendered(tmp_path):
    stdout = "FAIL\tgo.example.io/app/internal/cmd [build failed]\nFAIL\n"
    r = result(tmp_path, stdout, "internal/cmd/x.go:3:1: syntax error: unexpected }\n", required=3, passed=0,
               missing=["TestA", "TestB", "TestC"])
    md = grading.render_tests_md(ATTEMPT, r)
    assert md.startswith("# Test result · t · c001 · attempt 2\nfailed · required 3 · passed 0 · source: verifier/")
    assert "- `TestA`\n- `TestB`\n- `TestC`" in md and "never ran (for example after a build failure)" in md
    assert "x.go:3:1: syntax error: unexpected }" in md
    (head, line) = grading.trial_section(r)
    assert head == "## Test result"
    assert line == "failed · required 3 · passed 0 · not passed: TestA, TestB, TestC · 3 excerpt lines in tests.md"


def test_others_are_listed_apart_and_required_blocks_come_first(tmp_path):
    """Tests reported failing that are not required are listed apart; when the cap bites, the excerpt keeps the
    blocks of the required tests first."""
    noise = "".join(f"___ test_noise_{i} ___\nE   NoiseError: unrelated failure number {i}\n" for i in range(80))
    stdout = noise + "___ test_wanted ___\nE   AssertionError: wanted 3, got 4\n"
    r = result(tmp_path, stdout, required=5, passed=4, missing=["a.py::test_wanted"],
               output=[("a.py::test_wanted", "FAILED"), *((f"a.py::test_noise_{i}", "FAILED") for i in range(80))])
    assert r.missing == ["a.py::test_wanted"] and len(r.others) == 80
    assert "E  AssertionError: wanted 3, got 4" in r.excerpt and r.omitted > 0
    md = grading.render_tests_md(ATTEMPT, r)
    assert grading.HEAD_OTHERS in md and f"- … {80 - grading.OTHERS_CAP} more" in md


def test_caps_dedup_and_line_clip(tmp_path):
    distinct = "".join(f"--- FAIL: TestCase{i} (0.0{i % 10}s)\n" for i in range(500))
    repeated = "E   ValueError: same message\n" * 50
    long = "E   " + "x" * 2000 + "\n"
    names = [f"TestMissing{i}" for i in range(100)]  # never named in the log: the excerpt keeps log order
    r = result(tmp_path, repeated + long + distinct, required=100, passed=0, missing=names)
    assert len(r.excerpt) <= grading.EXCERPT_LINES
    assert sum(len(x.encode()) + 1 for x in r.excerpt) <= grading.EXCERPT_BYTES
    assert r.excerpt.count("E  ValueError: same message") == 1
    assert max(len(x) for x in r.excerpt) <= grading.LINE_CLIP and r.omitted > 400
    md = grading.render_tests_md(ATTEMPT, r)
    assert f"… {r.omitted} more lines omitted" in md and f"- … {100 - grading.NAMES_CAP} more" in md
    assert len(md.encode()) < 16_000


def test_passed_absent_and_regrade(tmp_path):
    trial = verifier(tmp_path / "trial", "--- FAIL: TestX\n", missing=["TestX"])
    assert grading.read_result(trial).source == "verifier"
    verifier(trial, "ok\n", folder="regrade/verifier", required=4, passed=4)
    assert grading.read_result(trial).source == "verifier"  # regrade/verifier without regrade/reward.json
    (trial / "regrade" / "reward.json").write_text('{"reward": 1.0}')
    r = grading.read_result(trial)
    assert (r.source, r.result, r.excerpt) == ("regrade/verifier", "PASSED", [])
    assert grading.trial_section(r) == ["## Test result", "passed · required 4 · passed 4 · tests.md"]
    assert grading.render_tests_md(ATTEMPT, r).splitlines()[2] == "All required tests passed."
    assert grading.read_result(tmp_path / "none") is None
    (tmp_path / "decoy" / "verifier").mkdir(parents=True)
    (tmp_path / "decoy" / "verifier" / "test-output.txt").write_text("not a grading log read here")
    assert grading.read_result(tmp_path / "decoy") is None
    assert grading.render_tests_md(ATTEMPT, None).splitlines()[1].startswith("no test output recorded")
    assert grading.trial_section(None) == ["## Test result", "no test output recorded"]


def test_leak_material_reads_back_what_was_written(tmp_path):
    r = result(tmp_path, GO, GO_STDERR, required=2, passed=0, missing=["TestLoad", "TestServer"],
               output=[("TestOther", "FAILED")])
    names, lines = grading.leak_material(grading.render_tests_md(ATTEMPT, r))
    assert names == ["TestLoad", "TestServer", "TestOther"]
    assert lines == [x for x in r.excerpt if x != "[stderr]"]


# ------------------------------------------------------------------------------------------------- write_attempt


@pytest.fixture
def trial(tmp_path, monkeypatch):
    """The faux lead-mode trial fixture copied, and the arguments of `write_attempt` for it."""
    monkeypatch.setenv("SWEPRO_DIR", str(LOOP_FIXTURES / "swebench-pro"))
    shutil.copytree(LEAD_TRIAL, tmp_path / "jobs" / "trial-lead")
    decorum = tmp_path / "jobs" / "trial-lead" / "agent" / "decorum"
    ds = dataset_file.load(LOOP_FIXTURES / "datasets" / "fixture-2.json")
    t = {"task": ds.tasks[0], "reward": 0, "valid": True, "validity": "valid", "infra_reason": None,
         "infra_retries": 0, "rule_errors": 0, "end_reason": "authority_done", "cost_usd": 0.5, "duration_sec": 60.0}
    call = digest.Call("host/c000/eval/noise-1", 1, "attempt-1", "ab" * 32, "cd" * 32, ds, (Path.home(),), "local",
                       1.5)
    return {**t, "trial_dir": str(decorum)}, call


def test_write_attempt_writes_tests_md_for_a_lead_trial(trial, run_dir):
    entry, call = trial
    decorum = Path(entry["trial_dir"])
    home = str(Path.home())
    verifier(decorum.parents[1], f"--- FAIL: TestLoad (0.1s)\n    Error: open {home}/secret: denied\n",
             required=2, passed=1, missing=["TestLoad"])
    (decorum.parents[1] / "verifier" / "decoy.txt").write_text("DECORUM-DECOY-VERIFIER-OUTPUT\n")
    written = digest.write_attempt(entry, run_dir / "candidates" / "c000", "noise", 1, call=call)
    folder = written.folder
    assert not (folder / "prompts").exists() and not (folder / "verifier").exists()
    tests_md = (folder / "tests.md").read_text()
    assert "- `TestLoad`" in tests_md and "open <host>/secret: denied" in tests_md and home not in tests_md
    trial_md = (folder / "trial.md").read_text()
    assert trial_md.index("## Test result") < trial_md.index("## Signals") < trial_md.index("## Delegation")
    assert "failed · required 2 · passed 1 · not passed: TestLoad · 2 excerpt lines in tests.md" in trial_md
    assert "System prompts" not in trial_md
    files = trial_md.split("## Files\n", 1)[1]
    assert "changes.md · tests.md" in files and "sessions/lead/lead.jsonl" in files
    for path in folder.rglob("*"):
        if path.is_file():
            assert "DECORUM-DECOY-VERIFIER-OUTPUT" not in path.read_text(errors="replace")
    assert digest._check_attempt(folder, "x", "c000", entry["task"], 1) == []
    (folder / "prompts").mkdir()
    assert digest._check_attempt(folder, "x", "c000", entry["task"], 1) == ["x/prompts: not part of an attempt folder"]


def test_a_lead_trial_without_grading_logs_says_so(trial, run_dir):
    entry, call = trial
    folder = digest.write_attempt(entry, run_dir / "candidates" / "c000", "noise", 1, call=call).folder
    trial_md = (folder / "trial.md").read_text()
    assert "## Test result\nno test output recorded" in trial_md  # the fixture's verifier/ holds no grading log
    assert (folder / "tests.md").read_text().splitlines()[1].startswith("no test output recorded")


def test_an_untraced_lead_trial_still_gets_its_test_result(trial, run_dir):
    entry, call = trial
    decorum = Path(entry["trial_dir"])
    shutil.rmtree(decorum / "sessions")
    (decorum / "summary.json").unlink()
    verifier(decorum.parents[1], "--- FAIL: TestLoad (0.1s)\n", missing=["TestLoad"])
    folder = digest.write_attempt(entry, run_dir / "candidates" / "c000", "noise", 1, call=call).folder
    assert {p.name for p in folder.iterdir()} == {"attempt.json", "trial.md", "tests.md"}
    lines = (folder / "trial.md").read_text().splitlines()
    assert lines[2].startswith("No usable kernel output") and lines[4] == "## Test result"
    assert "not passed: TestLoad" in lines[5]


def test_evidence_digest_and_layout_accept_tests_md(trial, run_dir, tmp_path):
    """The workspace's evidence digest covers tests.md (so a change to it is `evidence_modified`)."""
    from loop import workspace
    entry, call = trial
    verifier(Path(entry["trial_dir"]).parents[1], "--- FAIL: TestX\n", missing=["TestX"])
    folder = digest.write_attempt(entry, run_dir / "candidates" / "c000", "noise", 1, call=call).folder

    class Ws:
        evidence = tmp_path / "evidence"

    shutil.copytree(run_dir / "candidates", Ws.evidence / "candidates")
    paths = {f["path"] for f in workspace.evidence_digest(Ws)["files"]}
    rel = folder.relative_to(run_dir).as_posix()
    assert f"{rel}/tests.md" in paths


# ----------------------------------------------------------------------------------------------- the leak scan


LEAD = "playbook/lead.md"
PROMPT = b"# Lead playbook\n\nPlan the work and delegate separate files.\nHave a subagent run the tests.\n"
PARENT = {LEAD: PROMPT, "manifest.json": b'{"changes": []}'}
MESSAGE = "AssertionError: expected the propagator list to be tracecontext and baggage"


@pytest.fixture(scope="module")
def graded_corpus(tmp_path_factory) -> leak.Corpus:
    base = corpus(tmp_path_factory.mktemp("datasets"))
    return leak.with_grading(base, {"task-a": (["pkg/a_test.py::TestPropagators::test_from_config[b3]", "TestLoad",
                                                "suite | should work"], [MESSAGE, "--- FAIL: TestLoad (0.23s)"])})


def child(text: str) -> dict[str, bytes]:
    return {**PARENT, LEAD: PROMPT + text.encode()}


def test_failing_test_keys():
    assert leak.failing_test_keys("pkg/a_test.py::TestPropagators::test_from_config[b3]") == [
        ("pkg", "a_test", "py", "testpropagators", "test_from_config"),
        ("pkg", "a_test", "py", "testpropagators", "test_from_config", "b3"), ("test_from_config",),
        ("testpropagators",)]
    assert leak.failing_test_keys("suite | should work") == []  # ordinary words are not looked for
    assert leak.failing_test_keys("TestKeyStore/raw_keystore") == [("raw_keystore",), ("testkeystore",)]


def test_gate_rejects_a_prompt_quoting_the_evidence_test_output(graded_corpus):
    findings = gates.leak_scan(PARENT, child(f'Watch for "{MESSAGE.lower()}".\n'), graded_corpus)
    assert [f.code for f in findings] == ["leak_task_text"] and findings[0].file == LEAD
    assert "consecutive tokens of the test output of task task-a" in findings[0].message
    (f,) = gates.leak_scan(PARENT, child("Before you finish, make sure TestLoad passes.\n"), graded_corpus)
    assert f.code == "leak_task_text" and "names a failing test of task task-a" in f.message
    (f,) = gates.leak_scan(PARENT, child("Ask a subagent to run test_from_config.\n"), graded_corpus)
    assert "names a failing test" in f.message


def test_gate_still_accepts_generic_prompt_lines(graded_corpus):
    """A generic lead instruction, with `should work` and `testing`, passes."""
    assert gates.leak_scan(PARENT, child("Subagents should work on separate files; testing comes before you "
                                         "finish.\n"), graded_corpus) == []


def test_gate_decisions_corpus_reads_tests_md_of_the_archive(tmp_path, monkeypatch):
    attempt = tmp_path / "candidates" / "c001" / "tasks" / "task-b" / "attempt-1"
    attempt.mkdir(parents=True)
    r = result(tmp_path, GO, GO_STDERR, required=2, passed=0, missing=["TestLoad", "TestServer"])
    (attempt / "tests.md").write_text(grading.render_tests_md(ATTEMPT, r))

    class Archive:
        candidates_dir = tmp_path / "candidates"

    gd = decisions.GateDecisions(Archive(), tmp_path)
    material = gd.grading_material()
    assert list(material) == ["task-b"] and material["task-b"][0] == ["TestLoad", "TestServer"]
    monkeypatch.setattr(gd, "task_corpus", lambda: corpus(tmp_path / "ds"))
    (tmp_path / "ds").mkdir()
    (f,) = gates.leak_scan(PARENT, child("Check internal/server/grpc.go:32:24: undefined: tracing.NewPropagator\n"),
                           gd.corpus())
    assert f.code == "leak_task_text" and "test output of task task-b" in f.message


# ------------------------------------------------------------------------------------------------- real trials


@pytest.mark.needs_phase1_jobs
def test_real_base1_trial_tests_md():
    """The failing navidrome trial of base-1 (a Go build failure): the required test, the compile errors."""
    (trial,) = (PHASE1_JOBS / "base1-hard20-20261201").glob("instance_navidrome__navidrome-87__*")
    r = grading.read_result(trial)
    assert (r.source, r.result, r.required, r.passed, r.missing) == ("verifier", "FAILED", 1, 0, ["TestPersistence"])
    md = grading.render_tests_md({"task": trial.name, "candidate": "c000", "attempt": 1}, r)
    assert "[build failed]" in md and "undefined: " in md and ESC not in md
    assert len(md.encode()) < grading.EXCERPT_BYTES + 2_000
