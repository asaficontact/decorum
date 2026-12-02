"""Q-E7-8 (05 XP-41, section 18; 02 EA-9): the order gates of `noise` and `run`, on the fake backend at a stand-in
locked kernel, with `DECORUM_ORDER_GATE=1` (the gate applies on its own only to paid backends)."""

from __future__ import annotations

import shutil
from datetime import date

import pytest

from e1_support import Env, config
from e7_support import (RECORDED_AT, TEMPLATE, cli, gate_scripts, git, preregistration, record, setup3, setup_config,
                        setup_env, sig1, sig2, tag, write_splits_lock)
from loop import evolve, hashes, order_gate, setup_check

HEX = "a" * 64


# ------------------------------------------------------------------------------------- signature parsing
def test_the_unfilled_template_is_never_a_signature():
    text = TEMPLATE.read_text()
    for kind in order_gate.SIGNATURE_KEYS:
        fields, why = order_gate.read_signature(text, kind)
        assert fields is None and "signed_by is empty" in why


def _block(kind: str, lines: list[str]) -> str:
    return "# x\n\n```" + kind + "\n" + "\n".join(lines) + "\n```\n"


GOOD1 = ["signed_by: Ada Owner", "date: 2026-11-21", f"splits_sha256: {HEX}", f"kernel_sha256: {HEX}"]


@pytest.mark.parametrize("lines, reason", [
    (GOOD1[:3], "missing kernel_sha256"),
    ([GOOD1[1], GOOD1[0], *GOOD1[2:]], "expected 'signed_by'"),
    (GOOD1 + ["extra: x"], "expected 'nothing more'"),
    (["signed_by: <full name>", *GOOD1[1:]], "placeholder"),
    (["signed_by: ____", *GOOD1[1:]], "placeholder"),
    ([GOOD1[0], "date: 2026-13-40", *GOOD1[2:]], "not a date"),
    ([GOOD1[0], "date: 3 December", *GOOD1[2:]], "not a date"),
    ([*GOOD1[:2], "splits_sha256: ABC", GOOD1[3]], "not 64 lowercase hex"),
    ([*GOOD1[:2], f"splits_sha256: {HEX.upper()}", GOOD1[3]], "not 64 lowercase hex"),
    ([GOOD1[0], "date", *GOOD1[2:]], "expected 'date'"),
])
def test_a_malformed_block_is_not_a_signature(lines, reason):
    fields, why = order_gate.read_signature(_block("signature-1", lines), "signature-1")
    assert fields is None and reason in why


def test_a_well_formed_block_two_blocks_and_an_unclosed_one():
    fields, why = order_gate.read_signature(_block("signature-1", GOOD1), "signature-1")
    assert why is None and fields["signed_by"] == "Ada Owner"
    assert order_gate.read_signature(_block("signature-1", GOOD1) * 2, "signature-1")[0] is None
    assert order_gate.read_signature("```signature-1\n" + "\n".join(GOOD1) + "\n", "signature-1")[0] is None
    assert order_gate.read_signature(_block("signature-2", GOOD1), "signature-2")[0] is None  # no setup_check_passed
    two = GOOD1 + ["setup_check_passed: 2026-11-22"]
    assert order_gate.read_signature(_block("signature-2", two), "signature-2")[1] == \
        "signature-2: setup_check_passed is later than the signature's date"
    two[1] = "date: 2026-11-23"
    assert order_gate.read_signature(_block("signature-2", two), "signature-2")[1] is None


def test_signature_hashes_must_equal_the_files(tmp_path):
    env = Env(tmp_path)
    preregistration(env.tree, sig1=sig1(env.tree))
    assert order_gate.signature_problems(env.tree, "signature-1") == []
    preregistration(env.tree, sig1=sig1(env.tree, kernel_sha256=HEX))
    assert order_gate.signature_problems(env.tree, "signature-1") == [
        "signature-1: kernel_sha256 differs from decorum/evolver/kernel.lock"]
    preregistration(env.tree, sig1=sig1(env.tree))
    (env.tree / order_gate.SPLITS_LOCK).write_text("{}\n")  # the splits changed after the signature
    assert order_gate.signature_problems(env.tree, "signature-1") == [
        "signature-1: splits_sha256 differs from the SHA-256 of decorum/evolver_prompt/splits/splits.lock.json"]


def test_the_tag_must_exist_and_be_an_ancestor_of_head(tmp_path):
    env = Env(tmp_path)
    assert "does not exist" in order_gate.tag_problems(env.tree)[0]
    tag(env.tree)
    assert order_gate.tag_problems(env.tree) == []
    git(env.tree, "checkout", "-q", "--orphan", "other")
    git(env.tree, "commit", "-q", "--allow-empty", "-m", "unrelated")
    assert "not an ancestor of HEAD" in order_gate.tag_problems(env.tree)[0]


def test_the_gate_applies_to_paid_main_runs_or_when_forced():
    main = {"run": {"kind": "main"}, "backend": "local"}
    assert order_gate.applies(main, {})
    assert not order_gate.applies({**main, "backend": "fake"}, {})
    assert not order_gate.applies({**main, "backend": "faux"}, {})
    assert order_gate.applies({**main, "backend": "fake"}, {order_gate.FORCE_ENV: "1"})
    assert order_gate.applies({"run": {"kind": "setup"}, "backend": "local"}, {})
    assert not order_gate.applies({"run": {"kind": "setup"}, "backend": "fake"}, {})
    assert not order_gate.applies({"run": {"kind": "other"}, "backend": "local"}, {order_gate.FORCE_ENV: "1"})


def test_comparison_versions_of_the_full_and_pilot_plans():
    assert order_gate.comparison_versions({"test": {"arms": ["winner", "base", "winner-describe", "c-hand"],
                                                    "optional_arms": [], "comparison_version": "c-hand"}}) == ["c-hand"]
    assert order_gate.comparison_versions({"test": {"arms": ["winner", "base"], "optional_arms": []}}) == []
    assert order_gate.comparison_versions({"test": {"arms": ["c-hand"], "optional_arms": ["c-star", "c-open"],
                                                    "comparison_version": "c-hand-v2"}}) == \
        ["c-hand-v2", "c-star", "c-open"]


# ---------------------------------------------------------------------------------------- Q-E7-8 end to end
def _fail(capsys) -> str:
    return capsys.readouterr().err


def test_q_e7_8_order_gates_noise_then_rounds(tmp_path, monkeypatch, capsys):
    """Q-E7-8: with part (a) recorded, the tag and signature 1, `noise` starts; with any one of them missing it
    exits 2 naming it. `run` refuses a round until (b1) and (b2) are recorded, the comparison-rulebook hash is in
    the pre-registration and signature 2 is present, and starts after that."""
    monkeypatch.setenv(order_gate.FORCE_ENV, "1")
    env = Env(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    tree = env.tree
    assert cli(env, "init", "--config", str(env.config_path)) == 0
    record(tree, "a")
    tag(tree)
    preregistration(tree, sig1=sig1(tree))
    spend_before = env.spend()

    # each of the three missing in turn
    record(tree, "a", passed=False)
    assert cli(env, "noise") == evolve.ENV and "setup-check part (a) is recorded as failed" in _fail(capsys)
    record(tree, "a")
    git(tree, "tag", "-d", order_gate.TAG)
    assert cli(env, "noise") == evolve.ENV and "the tag phase1-m6a does not exist" in _fail(capsys)
    tag(tree)
    preregistration(tree)  # the template, unsigned
    assert cli(env, "noise") == evolve.ENV and "signature-1: signed_by is empty" in _fail(capsys)
    assert env.spend() == spend_before and not (env.run_dir / "host" / "c000" / "eval").exists()

    preregistration(tree, sig1=sig1(tree))
    assert cli(env, "noise") == evolve.OK
    assert (env.run_dir / "task_classes.json").exists()

    # the rounds: b1, b2, the comparison hash and signature 2, each missing in turn
    assert cli(env, "run") == evolve.ENV
    err = _fail(capsys)
    assert "part (b1) is not recorded" in err and "part (b2) is not recorded" in err
    assert "comparison rulebook c-hand" in err and "no signature-2 block" not in err  # the template has the block
    assert "signature-2: signed_by is empty" in err
    record(tree, "b1")
    record(tree, "b2", backend="local")  # a pass on another backend proves nothing for this run
    assert cli(env, "run") == evolve.ENV and "part (b2) passed on backend local, not on this run's fake" in _fail(capsys)
    record(tree, "b2", kernel_sha256=HEX)  # a pass at another lock proves nothing for this one
    assert cli(env, "run") == evolve.ENV and "part (b2) passed at kernel aaaaaaaaaaaa, not at the kernel" in \
        _fail(capsys)
    record(tree, "b2")
    folder = env.tree / "decorum" / "versions" / "c-hand"
    shutil.copytree(env.tree / "decorum" / "versions" / "v000-base", folder)
    hand = f"c-hand: `{hashes.hash_version(folder)}` frozen 2026-11-21; check.sh passed 2026-11-21"
    preregistration(tree, sig1=sig1(tree), sig2=sig2(tree), extra_lines=())
    assert cli(env, "run") == evolve.ENV and "comparison rulebook c-hand" in _fail(capsys)
    preregistration(tree, sig1=sig1(tree), sig2=sig2(tree), extra_lines=(hand,))
    assert cli(env, "run") == evolve.ENV and "setup-check part (c) is not recorded" in _fail(capsys)
    record(tree, "c", hash_version={"c-hand": HEX})
    assert cli(env, "run") == evolve.ENV and "part (c) did not canary c-hand at its present hash" in _fail(capsys)
    record(tree, "c", hash_version={"c-hand": hashes.hash_version(folder)})
    preregistration(tree, sig1=sig1(tree), extra_lines=(hand,))
    assert cli(env, "run") == evolve.ENV and "signature-2: signed_by is empty" in _fail(capsys)
    assert not (env.run_dir / "candidates" / "c001").exists() and env.state()["round"] == 0

    preregistration(tree, sig1=sig1(tree), sig2=sig2(tree), extra_lines=(hand,))
    assert cli(env, "run") == evolve.OK
    assert env.state()["round"] == 1 and (env.run_dir / "candidates" / "c001" / "decision.json").exists()


def test_q_e7_8_a_comparison_rulebook_needs_its_folder_hash_line_and_canary(tmp_path):
    env = Env(tmp_path)
    folder = env.tree / "decorum" / "versions" / "c-hand"
    cfg = {"backend": "fake", "test": {"arms": ["c-hand"], "optional_arms": [], "comparison_version": "c-hand"}}
    preregistration(env.tree, extra_lines=(f"- c-hand: `{HEX}` frozen 2026-11-21",))
    record(env.tree, "c", hash_version={"c-hand": HEX})
    assert order_gate.comparison_problems(env.tree, cfg) == [  # no folder: any dated hex line used to pass
        "decorum/versions/c-hand is missing, so the hash of the comparison rulebook c-hand cannot be checked "
        "(05 XP-42)"]
    shutil.copytree(env.tree / "decorum" / "versions" / "v000-base", folder)
    actual = hashes.hash_version(folder)
    assert order_gate.comparison_problems(env.tree, cfg) == [
        "the hash of c-hand in preregistration.md differs from decorum/versions/c-hand",
        "setup-check part (c) did not canary c-hand at its present hash (05 XP-42)"]
    preregistration(env.tree, extra_lines=(f"- c-hand: `{actual}` frozen 2026-11-21",))
    record(env.tree, "c", hash_version={"c-hand": actual})
    assert order_gate.comparison_problems(env.tree, cfg) == []
    record(env.tree, "c", passed=False)
    assert order_gate.comparison_problems(env.tree, cfg)[0].startswith("setup-check part (c) is recorded as failed")
    record(env.tree, "c", hash_version={"c-hand": actual})
    preregistration(env.tree, extra_lines=(f"- c-hand: `{actual}` (no date)",))
    assert "no dated hash line" in order_gate.comparison_problems(env.tree, cfg)[0]
    pilot = {"backend": "fake", "test": {"arms": ["winner", "base"], "optional_arms": []}}
    shutil.rmtree(folder)
    (env.tree / "decorum" / "evolver_prompt" / "runs").joinpath("setup", "host", "setup-check.json").unlink()
    assert order_gate.comparison_problems(env.tree, pilot) == []  # the pilot plans no comparison arm


def test_q_e7_8_a_free_main_run_is_not_gated_without_the_switch(tmp_path, monkeypatch):
    monkeypatch.delenv(order_gate.FORCE_ENV, raising=False)
    env = Env(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}))
    assert cli(env, "init", "--config", str(env.config_path)) == 0
    assert cli(env, "noise") == evolve.OK  # no tag, no record, no pre-registration
    write_splits_lock(env.tree)


# ------------------------------------------------------------------------- review fixes: blocks and dates
_SIG = "".join(line + "\n" for line in GOOD1)


@pytest.mark.parametrize("text", [
    f"<!--\n```signature-1\n{_SIG}```\n-->\n",                         # inside an HTML comment
    f"<!-- note\n```signature-1\n{_SIG}```\n",                          # an unclosed comment runs to the end
    f"````signature-1\n{_SIG}```\n",                                     # four backticks, closed by three
    f"````signature-1\n{_SIG}````\n",                                    # a four-backtick fence at all
    "    ```signature-1\n" + "".join("    " + line + "\n" for line in GOOD1) + "    ```\n",  # indented code
    "  ```signature-1\n" + "".join("  " + line + "\n" for line in GOOD1) + "  ```\n",  # indented fence
    f"~~~signature-1\n{_SIG}~~~\n",                                       # a tilde fence
    f"```markdown\n```signature-1\n{_SIG}```\n```\n",                    # inside another fence
    f"> ```signature-1\n> {_SIG.replace(chr(10), chr(10) + '> ')}```\n",  # a blockquote
])
def test_hidden_or_odd_blocks_are_not_signatures(text):
    assert order_gate.read_signature(text, "signature-1")[0] is None


@pytest.mark.parametrize("name", ["x", "?", "<owner", "O", "___", "Owner?"])
def test_signed_by_must_be_a_name(name):
    lines = [f"signed_by: {name}", *GOOD1[1:]]
    assert "signed_by is empty or a placeholder" in order_gate.read_signature(_block("signature-1", lines),
                                                                               "signature-1")[1]


def test_a_date_after_today_is_refused():
    lines = [GOOD1[0], "date: 2026-11-22", *GOOD1[2:]]
    assert order_gate.read_signature(_block("signature-1", lines), "signature-1", date(2026, 11, 22))[1] is None
    fields, why = order_gate.read_signature(_block("signature-1", lines), "signature-1", date(2026, 11, 21))
    assert fields is None and why == "signature-1: date 2026-11-22 is after today (2026-11-21)"
    two = [*GOOD1, "setup_check_passed: 2099-01-01"]
    two[1] = "date: 2099-01-02"
    assert "after today" in order_gate.read_signature(_block("signature-2", two), "signature-2")[1]


def test_signatures_are_dated_after_the_setup_check_passes_they_follow(tmp_path):
    env = Env(tmp_path)
    tree = env.tree
    record(tree, "a", at="2026-11-21T10:00:00Z")
    preregistration(tree, sig1=sig1(tree, date="2026-11-20"))
    assert order_gate.signature_problems(tree, "signature-1") == [
        "signature-1: dated 2026-11-20, before setup-check part (a) passed on 2026-11-21"]
    preregistration(tree, sig1=sig1(tree, date="2026-11-21"))
    assert order_gate.signature_problems(tree, "signature-1") == []

    for part in ("b1", "b2"):
        record(tree, part, at="2026-11-25T08:00:00Z")
    old = sig2(tree, date="2020-01-01", setup_check_passed="2020-01-01")  # the reviewer's repro
    preregistration(tree, sig2=old)
    found = order_gate.signature_problems(tree, "signature-2")
    assert "signature-2: dated 2020-01-01, before setup-check part (b1) passed on 2026-11-25" in found
    assert "signature-2: dated 2020-01-01, before setup-check part (b2) passed on 2026-11-25" in found
    assert any("setup_check_passed 2020-01-01 is before the day parts (a), (b1) and (b2) had all passed "
               "(2026-11-25)" in p for p in found)
    preregistration(tree, sig2=sig2(tree, date="2026-11-26", setup_check_passed="2026-11-25"))
    assert order_gate.signature_problems(tree, "signature-2") == []
    planned = {"test": {"arms": ["c-hand"], "optional_arms": [], "comparison_version": "c-hand"}}
    record(tree, "c", at="2026-11-27T08:00:00Z")
    assert order_gate.signature_problems(tree, "signature-2", planned) == [
        "signature-2: dated 2026-11-26, before setup-check part (c) passed on 2026-11-27"]
    assert order_gate.signature_problems(tree, "signature-2", {"test": {"arms": ["winner", "base"]}}) == []


def test_a_b1_or_b2_pass_is_tied_to_the_present_lock(tmp_path):
    env = Env(tmp_path)
    record(env.tree, "b1")
    assert order_gate.part_problems(env.tree, "b1", "fake") == []
    record(env.tree, "b1", kernel_sha256=HEX)
    assert "passed at kernel aaaaaaaaaaaa, not at the kernel of the present kernel.lock" in \
        order_gate.part_problems(env.tree, "b1", "fake")[0]
    setup_check.record_part(env.tree / "decorum/evolver_prompt/runs/setup", "b2",
                            {"passed": True, "at": RECORDED_AT, "backend": "fake", "checks": []})  # no kernel recorded
    assert "passed at kernel None" in order_gate.part_problems(env.tree, "b2", "fake")[0]


# ------------------------------------------------------------------------------- review fixes: the setup run
def test_init_refuses_a_setup_run_outside_runs_setup_or_the_setup_configuration(tmp_path, monkeypatch, capsys):
    """A setup run on a paid backend (here forced on the fakes) is initialised only as `runs/setup` and only with
    the run, datasets, noise, stop and budget sections of loop/configs/setup.yaml (the $60 cap)."""
    monkeypatch.setenv(order_gate.FORCE_ENV, "1")
    other = Env(tmp_path, monkeypatch, setup_config(tmp_path), run="r9")
    setup3(other.tree)
    assert cli(other, "init", "--config", str(other.config_path)) == evolve.ENV
    assert "a setup run's id is setup, not r9" in _fail(capsys) and not other.run_dir.exists()
    rich = Env(tmp_path, monkeypatch, setup_config(tmp_path, budget={"run_usd": 1400}), run="setup")
    assert cli(rich, "init", "--config", str(rich.config_path)) == evolve.ENV
    assert "its budget differ from loop/configs/setup.yaml" in _fail(capsys) and not rich.run_dir.exists()
    ok = Env(tmp_path, monkeypatch, setup_config(tmp_path), run="setup")
    assert cli(ok, "init", "--config", str(ok.config_path)) == evolve.OK


def test_noise_and_run_of_a_setup_run_need_the_setup_check_preconditions(tmp_path, monkeypatch, capsys):
    """`noise` or `run` started by hand in a setup run is refused without the preconditions of
    `setup-check --part b2` (part (a), the tag, the real scripts, part (b1)...): nothing is spent."""
    monkeypatch.setenv(order_gate.FORCE_ENV, "1")
    env = setup_env(tmp_path, monkeypatch)
    spend = env.spend()
    assert cli(env, "noise") == evolve.ENV
    err = _fail(capsys)
    assert "the noise run of the setup run may not start" in err and "setup-check part (a) is not recorded" in err
    assert "the tag phase1-m6a does not exist" in err and "part (b1) is not recorded" in err
    assert env.spend() == spend and not (env.run_dir / "host" / "c000" / "eval").exists()
    tag(env.tree)
    gate_scripts(env.tree)
    record(env.tree, "a")
    record(env.tree, "b1")
    # with the preconditions of setup-check --part b2 it runs (and, on 3 tasks, stops at the always_tasks health
    # check, which setup-check --part b2 releases; 05 section 5)
    assert cli(env, "noise") == evolve.HOLD and (env.run_dir / "task_classes.json").exists()
