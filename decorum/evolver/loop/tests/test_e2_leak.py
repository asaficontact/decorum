"""Q-E2-6: the leak scan G0.7, positives and negatives of `07` section 6.2 (`03` section 3; D8)."""

from __future__ import annotations

import pytest

from conftest import FIXTURES
from e2_helpers import corpus, fixture_task, split_datasets
from loop import gates, leak

PARENT = gates.read_version(FIXTURES / "v000-base")
RULE = "rules/task.verify.ts"
TEST = "rules/task.verify.test.ts"
RULE_SOURCE = (FIXTURES / "v900-fixture" / RULE).read_bytes()


@pytest.fixture(scope="module")
def fixture_corpus(tmp_path_factory) -> leak.Corpus:
    return corpus(tmp_path_factory.mktemp("datasets"))


def child_with(path: str, text: str) -> dict[str, bytes]:
    """The parent with the good rule file, and `text` appended to the file `path` (created if absent)."""
    child = {**PARENT, RULE: RULE_SOURCE}
    child[path] = child.get(path, b"") + text.encode()
    return child


def scan(child: dict[str, bytes], c: leak.Corpus, parent: dict[str, bytes] = PARENT) -> list[gates.Finding]:
    return gates.leak_scan(parent, child, c)


def test_q_e2_6_tokens():
    """Q-E2-6: tokens are lowercase runs of [a-z0-9_]."""
    assert leak.tokens("Flipt-A1 says `NodeBB/NodeBB` x_y.z") == ["flipt", "a1", "says", "nodebb", "nodebb", "x_y", "z"]


def test_q_e2_6_evolve_task_id_is_named(fixture_corpus):
    """Q-E2-6: an EVOLVE task id in a rule's refusal text: `leak_task_id`, task named, with file and line."""
    task = fixture_task("alpha", 1)
    source = RULE_SOURCE.replace(b'refuse("Run', f'refuse("{task}: run'.encode())
    (f,) = scan({**PARENT, RULE: source}, fixture_corpus)
    line = source.decode().splitlines().index(next(x for x in source.decode().splitlines() if task in x)) + 1
    assert (f.id, f.code, f.file, f.line) == ("G0.7", "leak_task_id", RULE, line)
    assert task in f.message and f.message.startswith(f"{RULE}:{line}: ")


def test_q_e2_6_test_task_id_is_not_named(fixture_corpus):
    """Q-E2-6: a TEST task id in a rule test file: `leak_task_id`, "matches benchmark material" only."""
    task = fixture_task("delta", 16)
    findings = scan(child_with(TEST, f"// seen in {task}\n"), fixture_corpus)
    assert [(f.code, f.file, f.line) for f in findings] == [("leak_task_id", TEST, 1)]
    assert findings[0].message == f"{TEST}:1: matches benchmark material"
    assert "delta" not in findings[0].message and task not in repr(fixture_corpus)


def test_q_e2_6_repository_names(fixture_corpus):
    """Q-E2-6: `owner/name` of a benchmark repository in `rulebook.yaml`, and the bare name in a `describe`
    sentence: `leak_repo_name`."""
    rulebook = PARENT["rulebook.yaml"] + b"# tuned on fixture/alpha\n"
    source = RULE_SOURCE.replace(b'"Verification: nothing', b'"As in alpha: nothing')
    findings = scan({**PARENT, "rulebook.yaml": rulebook, RULE: source}, fixture_corpus)
    by_file = {(f.code, f.file) for f in findings}
    assert by_file == {("leak_repo_name", "rulebook.yaml"), ("leak_repo_name", RULE)}
    assert all("fixture/alpha" in f.message for f in findings)
    held_out = scan({**PARENT, "rulebook.yaml": PARENT["rulebook.yaml"] + b"# like fixture/gamma\n"}, fixture_corpus)
    assert [f.message for f in held_out] == [f"rulebook.yaml:{len(PARENT['rulebook.yaml'].splitlines()) + 1}: "
                                             "matches benchmark material"]


def test_q_e2_6_task_text(fixture_corpus):
    """Q-E2-6: eight consecutive tokens of a VALIDATION task's text in a comment, in other letter case:
    `leak_task_text`, no task named; across two added lines too; an EVOLVE match names the task."""
    findings = scan(child_with(RULE, "// MAKE THE CHANGE DESCRIBED BELOW. Fixture TASK 13\n"),
                    fixture_corpus)
    assert [(f.code, f.message) for f in findings] == [
        ("leak_task_text", f"{RULE}:{len(RULE_SOURCE.splitlines()) + 1}: matches benchmark material")]
    split = scan(child_with(RULE, "// make the change described\n// below, fixture task 13\n"),
                 fixture_corpus)
    assert [f.code for f in split] == ["leak_task_text"]
    evolve = scan(child_with(RULE, "// make the change described below fixture task 01\n"),
                  fixture_corpus)
    assert fixture_task("alpha", 1) in evolve[0].message


@pytest.mark.parametrize("child", [
    child_with(RULE, "// the change described below fixture task 13\n"),          # 7 tokens
    child_with(RULE, f"// {fixture_task('alpha', 1)}0\n"),                          # longer token
    {**PARENT, "manifest.json": PARENT["manifest.json"] + fixture_task("alpha", 1).encode()},               # manifest
])
def test_q_e2_6_negatives(child, fixture_corpus):
    """Q-E2-6: seven consecutive tokens; a task id inside a longer token; a task id in `manifest.json` (not
    scanned). All pass."""
    assert scan(child, fixture_corpus) == []


def test_q_e2_6_allowed_repository_and_inherited_line(tmp_path, fixture_corpus):
    """Q-E2-6: a repository name listed in `gates.leak_allow_tokens` passes; the same leaking line already in the
    parent passes (only added lines are scanned)."""
    rulebook = PARENT["rulebook.yaml"] + b"# tuned on fixture/alpha\n"
    assert scan({**PARENT, "rulebook.yaml": rulebook}, corpus(tmp_path, allow=("alpha",))) == []
    parent = {**PARENT, "rulebook.yaml": rulebook}
    assert scan({**parent, "rulebook.yaml": rulebook + b"# more\n"}, fixture_corpus, parent=parent) == []


def test_q_e2_6_corpus_refuses_bad_dataset(tmp_path):
    """Q-E2-6 / layouts.md 6.2: a dataset file whose stored hash is wrong is refused."""
    paths = split_datasets(tmp_path)
    text = paths["test"].read_text().replace('"hash": "', '"hash": "0')
    paths["test"].write_text(text)
    with pytest.raises(ValueError, match="hash"):
        leak.load_corpus(paths, env={"SWEPRO_DIR": "unused"})
