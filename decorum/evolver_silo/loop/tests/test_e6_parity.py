"""Q-E6-6 (07; 06 WE6.6, moved from Q-E5-3): full parity of the two free backends. The `six_rounds` scenario (init, a
5-pass noise run and six rounds, as subprocesses) runs once with `backend: fake` and once with `backend: faux`, the
tree's real `evaluate.sh` with the equivalent rewards file; both reach the same outcomes, scores, `decision.json`
contents and `history.md` after normalisation, and every faux call is the command line of `02` section 6.3.

The equivalent rewards file is built per call by `loop/fake/rewards.py` (the fake scenario keys knobs by call, the
rewards file by version hash, task and attempt): the faux tree's `evaluate.sh` is a wrapper that records its
arguments, writes the call's rewards file, then runs the real collector with `DECORUM_FAUX_REWARDS` set to it.

Two forms: on the Silo-Bench engine's scripted trial (`DECORUM_FAUX_TRIAL=engine`, `needs_silo_bench`: every faux
trial is a real scripted team run under the candidate's version; the form 07 asks for, phase 1's kernel trial on the
other arms), and on the fixture replay (free; no Silo-Bench checkout). Normalised: the run's root folder and the
tree's kernel hash, and timestamps; the fake backend's trial duration (570 s) and the faux trials' own are not
compared.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

import pytest

from conftest import EVOLVER, normalise_timestamps
from e1_support import TASKS, Env, config
from loop import hashes, paths
from loop import select as selection
from loop.archive import Archive
from six_rounds_support import OUTCOMES, SIX_ROUNDS, six_rounds
from test_integration_e5 import check_call

REWARDS_PY = EVOLVER / "loop" / "fake" / "rewards.py"
CAPTURE = "calls.jsonl"


def faux_wrapper(tree: Path, capture: Path) -> None:
    """The tree's `evaluate.sh`: record the arguments, build the call's rewards file, run the real collector."""
    evaluate = tree / "decorum" / "evolver_silo" / "evaluate.sh"
    record = "import json, sys; open(sys.argv[1], 'a').write(json.dumps(sys.argv[2:]) + '\\n')"
    evaluate.write_text("#!/usr/bin/env bash\n"
                        f"{sys.executable} -c \"{record}\" '{capture}' \"$@\"\n"
                        f"rewards=$({sys.executable} '{REWARDS_PY}' for-call \"$@\") || exit 2\n"
                        f"DECORUM_FAUX_REWARDS=\"$rewards\" exec python3 '{evaluate.parent / 'collect.py'}' "
                        "evaluate \"$@\"\n")
    evaluate.chmod(0o755)


def six_rounds_faux(root: Path, trial: str) -> Env:
    env = Env(root, None, config(root, backend="faux", stop={"max_rounds": 6}, noise={"passes": 5}), SIX_ROUNDS,
              run="r1", faux=True)
    faux_wrapper(env.tree, root / CAPTURE)
    extra = {"DECORUM_FAUX_TRIAL": trial, "DECORUM_FAUX_REWARDS_DIR": str(root / "rewards")}
    if trial == "engine":  # the engine's trials run on the operator's checkout, not the tree's stand-in
        from silo import bridge

        extra.update(SILO_BENCH_DIR=str(paths.silo_bench_dir()), SILO_PYTHON=shlex.join(bridge.python_argv()))
    for command in ("init", "noise", "run"):
        done = env.evolve_proc(command, *(["--config", str(env.config_path)] if command == "init" else []), env=extra)
        assert done.returncode == 0, (command, done.stdout[-2000:], done.stderr[-4000:])
    return env


def normalised(env: Env, text: str) -> str:
    text = normalise_timestamps(text).replace(str(env.root), "<root>")
    kernel = hashes.hash_kernel(env.tree / "decorum")
    text = text.replace(kernel, "<kernel>")
    text = re.sub(r'"(duration_sec|duration)": [0-9.]+', r'"\1": <d>', text)
    # history.md rows: | candidate | version | parent | task | n | stage | outcome | cost | duration | end |
    return re.sub(r"^((?:\|[^|\n]*){8})\|[^|\n]*\|", r"\1| <d> |", text, flags=re.M)


def decisions(env: Env) -> dict[str, dict]:
    return {c: json.loads(normalised(env, (env.run_dir / "candidates" / c / "decision.json").read_text()))
            for c in ["c000", *OUTCOMES] if (env.run_dir / "candidates" / c / "decision.json").exists()}


def scores(env: Env) -> dict[str, object]:
    archive = Archive(env.run_dir)
    return {c: selection.score(archive.attempts(c), TASKS) for c in ["c000", *OUTCOMES]}


def compare(fake: Env, faux: Env) -> None:
    assert {c: faux.decision(c)["outcome"] for c in OUTCOMES} == OUTCOMES
    assert {c: fake.decision(c)["outcome"] for c in OUTCOMES} == OUTCOMES
    assert {c: faux.meta(c)["version_sha256"] for c in OUTCOMES} == {c: fake.meta(c)["version_sha256"]
                                                                      for c in OUTCOMES}
    assert scores(faux) == scores(fake)
    assert decisions(faux) == decisions(fake)
    assert faux.state()["flagged"] == fake.state()["flagged"] == ["c000", "c001", "c006"]
    assert normalised(faux, (faux.run_dir / "history.md").read_text()) == \
        normalised(fake, (fake.run_dir / "history.md").read_text())
    made = [json.loads(line) for line in (faux.root / CAPTURE).read_text().splitlines()]
    assert made and "--dry-run" in made[0]  # init's pre-flight; every other call is a state's call of 02 6.3
    outs = [check_call(argv, faux.run_dir, faux.tree) for argv in made[1:]]
    assert sorted(f["out"] for f in faux.fingerprints()) == sorted(outs)
    assert sorted(f["out"] for f in fake.fingerprints()) == sorted(outs)


@pytest.fixture(scope="module")
def fake_run(tmp_path_factory):
    return six_rounds(tmp_path_factory.mktemp("parity-fake"), "r1")


def test_q_e6_6_parity_of_fake_and_faux_on_the_fixture_replay(fake_run, tmp_path_factory):
    faux = six_rounds_faux(tmp_path_factory.mktemp("parity-faux-fixture"), "fixture")
    compare(fake_run, faux)


@pytest.mark.needs_silo_bench
def test_q_e6_6_parity_of_fake_and_faux_on_the_engines_scripted_trial(fake_run, tmp_path_factory):
    faux = six_rounds_faux(tmp_path_factory.mktemp("parity-faux-engine"), "engine")
    jobs = list((faux.run_dir / "host").glob("c*/eval/*/jobs/*/config.json"))
    assert jobs and all(json.loads(p.read_text())["faux_trial"] == "engine" for p in jobs)
    compare(fake_run, faux)


def test_the_rewards_builder_maps_each_fake_trial_kind_and_refuses_what_has_no_faux_form():
    """`loop/fake/rewards.py`: a fake call's trials as rewards-file entries (cli.md 6.2), or NotEquivalent. The fake's
    trials are Silo trials: the rule-error knob is a failed trial (`{"reward": 0}`), and a behaviour activation is
    written as it is (the faux collector applies it to the Silo trial with the fake's semantics)."""
    from loop.fake.rewards import NotEquivalent, call_rewards
    from loop.fake.scenario import Scenario

    a, b, c, d = TASKS[:4]
    act = {"metric": "rule_blocks", "rule": "hear_before_finalize", "count": 1}
    scen = Scenario({"seed": 1, "label": "faux", "versions": {"v001-r1": {"tasks": {d: {"rewards": [1, 0]}}}},
                     "calls": {"host/c001/eval/full-1": {"rule_error_on": [[a, 1]], "infra_error_on": [[b, 1, 1],
                                                                                                        [c, 1, 2]]}}})
    sha = "f" * 64
    got = call_rewards(scen, "v001-r1", sha, "/run/host/c001/eval/full-1", [a, b, c, d], retry_infra=1)
    assert got == {sha: {a: [{"reward": 0}], b: ["infra_error_once"], c: ["infra_error"], d: [{"reward": 1}]}}
    assert call_rewards(scen, "v001-r1", sha, "/run/host/c001/eval/full-2", [d])[sha][d] == \
        [{"reward": 0}]  # rewards[n - 1] for the call `<stage>-<n>`
    assert call_rewards(Scenario({"label": "faux", "versions": {"*": {"activation": act}}}), "v001-r1", sha,
                        "/run/host/c001/eval/full-1", [a]) == {sha: {a: [{"reward": 1, "activation": [act]}]}}
    invalid = Scenario({"label": "faux", "calls": {"full-1": {"rule_invalid_on": [[a, 1]], "outcomes": {b: "V"}}}})
    assert call_rewards(invalid, "v001-r1", sha, "/run/host/c001/eval/full-1", [a, b]) == \
        {sha: {a: ["rule_error"], b: ["rule_error"]}}  # the faux entry the collector makes rule_invalid
    for knobs in ({"crash_after_trials": 1}, {"zero_cost_on": [[a, 1]]}, {"outcomes": {"*": "-"}}):
        bad = Scenario({"label": "faux", "calls": {"full-1": knobs}})
        with pytest.raises(NotEquivalent):
            call_rewards(bad, "v001-r1", sha, "/run/host/c001/eval/full-1", [a])
    with pytest.raises(NotEquivalent):  # an infra error then a failed run: "infra_error_once" re-runs as a pass
        call_rewards(Scenario({"label": "faux", "versions": {"*": {"p_pass": 0}},
                               "calls": {"full-1": {"infra_error_on": [[a, 1, 1]]}}}),
                     "v001-r1", sha, "/run/host/c001/eval/full-1", [a], retry_infra=1)
    with pytest.raises(NotEquivalent):
        call_rewards(Scenario({"label": "local"}), "v001-r1", sha, "/run/full-1", [a])
