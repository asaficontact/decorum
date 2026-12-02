"""Q-E2-6: the leak scan G0.7 over the lines a child adds to `playbook/lead.md`, positives and negatives of `07`
section 6.2 (`03` section 3; D8), on the prompt surface (docs/PRDs/evolver-prompt/PLAN.md 4.2)."""

from __future__ import annotations

import pytest

from e2_helpers import corpus, fixture_task, split_datasets
from loop import gates, leak

LEAD = "playbook/lead.md"
PROMPT = b"# Lead playbook\n\nPlan the work and delegate separate files.\nHave a subagent run the tests.\n"
PARENT = {LEAD: PROMPT, "manifest.json": b'{"changes": []}', "rulebook.yaml": b"forum: {}\n"}


@pytest.fixture(scope="module")
def fixture_corpus(tmp_path_factory) -> leak.Corpus:
    return corpus(tmp_path_factory.mktemp("datasets"))


def child_with(text: str, path: str = LEAD) -> dict[str, bytes]:
    """The parent with `text` appended to the file `path` (created if absent)."""
    return {**PARENT, path: PARENT.get(path, b"") + text.encode()}


def scan(child: dict[str, bytes], c: leak.Corpus, parent: dict[str, bytes] = PARENT) -> list[gates.Finding]:
    return gates.leak_scan(parent, child, c)


ADDED = len(PROMPT.splitlines()) + 1  # the line number of the first added line


def test_q_e2_6_tokens():
    """Q-E2-6: tokens are lowercase runs of [a-z0-9_]."""
    assert leak.tokens("Flipt-A1 says `NodeBB/NodeBB` x_y.z") == ["flipt", "a1", "says", "nodebb", "nodebb", "x_y", "z"]


def test_q_e2_6_evolve_task_id_is_named(fixture_corpus):
    """Q-E2-6: an EVOLVE task id in the prompt: `leak_task_id`, task named, with file and line."""
    task = fixture_task("alpha", 1)
    (f,) = scan(child_with(f"When you see {task}, run its tests first.\n"), fixture_corpus)
    assert (f.id, f.code, f.file, f.line) == ("G0.7", "leak_task_id", LEAD, ADDED)
    assert task in f.message and f.message.startswith(f"{LEAD}:{ADDED}: ")


def test_q_e2_6_test_task_id_is_not_named(fixture_corpus):
    """Q-E2-6: a TEST task id in the prompt: `leak_task_id`, "matches benchmark material" only."""
    task = fixture_task("delta", 16)
    findings = scan(child_with(f"Seen in {task}.\n"), fixture_corpus)
    assert [(f.code, f.file, f.line) for f in findings] == [("leak_task_id", LEAD, ADDED)]
    assert findings[0].message == f"{LEAD}:{ADDED}: matches benchmark material"
    assert "delta" not in findings[0].message and task not in repr(fixture_corpus)


def test_q_e2_6_repository_names(fixture_corpus):
    """Q-E2-6: `owner/name` of a benchmark repository, and the bare name in a sentence: `leak_repo_name`; a
    held-out repository is not named."""
    findings = scan(child_with("Tuned on fixture/alpha.\nAs in alpha: test first.\n"), fixture_corpus)
    assert [(f.code, f.line) for f in findings] == [("leak_repo_name", ADDED), ("leak_repo_name", ADDED + 1)]
    assert all("fixture/alpha" in f.message for f in findings)
    held_out = scan(child_with("Like fixture/gamma.\n"), fixture_corpus)
    assert [f.message for f in held_out] == [f"{LEAD}:{ADDED}: matches benchmark material"]


def test_q_e2_6_task_text(fixture_corpus):
    """Q-E2-6: eight consecutive tokens of a VALIDATION task's text, in other letter case: `leak_task_text`, no
    task named; across two added lines too; an EVOLVE match names the task."""
    findings = scan(child_with("MAKE THE CHANGE DESCRIBED BELOW. Fixture TASK 13\n"), fixture_corpus)
    assert [(f.code, f.message) for f in findings] == [
        ("leak_task_text", f"{LEAD}:{ADDED}: matches benchmark material")]
    split = scan(child_with("make the change described\nbelow, fixture task 13\n"), fixture_corpus)
    assert [f.code for f in split] == ["leak_task_text"]
    evolve = scan(child_with("make the change described below fixture task 01\n"), fixture_corpus)
    assert fixture_task("alpha", 1) in evolve[0].message


@pytest.mark.parametrize("child", [
    child_with("the change described below fixture task 13\n"),                     # 7 tokens
    child_with(f"{fixture_task('alpha', 1)}0\n"),                                     # longer token
    child_with(fixture_task("alpha", 1), "manifest.json"),                            # manifest: not scanned
    child_with(f"# {fixture_task('alpha', 1)}\n", "rulebook.yaml"),                    # not the prompt (G0.4's)
])
def test_q_e2_6_negatives(child, fixture_corpus):
    """Q-E2-6: seven consecutive tokens; a task id inside a longer token; a task id in `manifest.json` or in a
    file other than the prompt (G0.4 refuses that change). All pass the leak scan."""
    assert scan(child, fixture_corpus) == []


def test_q_e2_6_new_prompt_is_scanned_whole(fixture_corpus):
    """G0.7: a parent without lead.md (v000-base): every line of the child's new prompt is an added line."""
    task = fixture_task("alpha", 1)
    (f,) = scan({LEAD: f"Line one.\nAbout {task}.\n".encode()}, fixture_corpus, parent={})
    assert (f.code, f.line) == ("leak_task_id", 2)


def test_q_e2_6_allowed_repository_and_inherited_line(tmp_path, fixture_corpus):
    """Q-E2-6: a repository name listed in `gates.leak_allow_tokens` passes, and only the listed form: allowing
    the bare name `alpha` still flags `fixture/alpha`, allowing `fixture/alpha` still flags `alpha`. The same
    leaking line already in the parent passes (only added lines are scanned)."""
    bare, full_name = child_with("Tuned on alpha.\n"), child_with("Tuned on fixture/alpha.\n")
    for name in ("bare", "full", "both"):
        (tmp_path / name).mkdir()
    allow_bare = corpus(tmp_path / "bare", allow=("alpha",))
    assert scan(bare, allow_bare) == []
    assert [f.message for f in scan(full_name, allow_bare)] == [f"{LEAD}:{ADDED}: names repository fixture/alpha"]
    allow_full = corpus(tmp_path / "full", allow=("fixture/alpha",))
    assert [f.code for f in scan(bare, allow_full)] == ["leak_repo_name"]
    assert scan(full_name, corpus(tmp_path / "both", allow=("alpha", "fixture/alpha"))) == []
    assert scan({**full_name, LEAD: full_name[LEAD] + b"More.\n"}, fixture_corpus, parent=full_name) == []


def test_q_e2_6_corpus_keeps_no_held_out_material(fixture_corpus):
    """D8: the corpus keeps VALIDATION and TEST ids, repository names and spans only as digests; its readable
    entries are all EVOLVE."""
    readable = {*fixture_corpus.task_ids.evolve.values(), *fixture_corpus.spans.evolve.values()}
    assert readable <= {fixture_task(r, n) for r, ns in (("alpha", (1, 3, 4, 5, 6)), ("beta", (2, 7, 8, 9, 10)))
                        for n in ns}
    assert set(fixture_corpus.repo_names.evolve.values()) == {"fixture/alpha", "fixture/beta"}
    assert fixture_corpus.task_ids.held_out and all(len(d) == 64 for d in fixture_corpus.spans.held_out)
    validation_span = tuple("make the change described below fixture task 13".split())
    assert validation_span not in fixture_corpus.spans.evolve and list(fixture_corpus.spans.matches(validation_span))


def test_q_e2_6_corpus_refuses_bad_dataset(tmp_path):
    """Q-E2-6 / layouts.md 6.2: a dataset file whose stored hash is wrong is refused."""
    paths = split_datasets(tmp_path)
    text = paths["test"].read_text().replace('"hash": "', '"hash": "0')
    paths["test"].write_text(text)
    with pytest.raises(ValueError, match="hash"):
        leak.load_corpus(paths, env={"SWEPRO_DIR": "unused"})
