"""The E9 commands wired into `evolve.py` (EA-9): `finalists`, `test` and `report` each run through
`evolve.main` on a fake run whose rounds stopped (one flagged candidate, decided by the real gates), with the
run's own fake backend. Their behaviour is tested in `test_e9_*`; this checks only the wiring."""

from __future__ import annotations

from e1_support import config, ready, scenario
from e9_support import add_c_hand
from loop import evolve


def test_finalists_test_and_report_run_from_the_command_line(tmp_path, monkeypatch, capsys):
    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}), scenario())
    add_c_hand(env)
    assert env.evolve("run") == 0 and env.state()["stop"]["reason"] == "max_rounds"
    assert env.decision("c001")["outcome"] == "flagged"
    for command in ("finalists", "test", "report"):
        assert env.evolve(command) == 0, capsys.readouterr().err
    finalists = env.run_dir / "finalists"
    assert (finalists / "plan.json").is_file() and (finalists / "validation.json").is_file()
    assert list((finalists / "analysis").iterdir())
    for command in ("finalists", "test", "report"):
        assert evolve.main([command]) == evolve.ENV  # --run is required (EA-9)


def test_a_subset_of_the_baseline_is_no_model_change(tmp_path, monkeypatch):
    """EA-46: a call that returns only some of the baseline's model ids (a short canary in which one of two served
    models never answered) sets no hold; an id outside the baseline does. (A team's agents all run one model, so the
    fake's own trials return one id; the two ids of this run's calls are the scenario's.)"""
    both = ["local/team-a", "local/team-b"]

    def returned(third: list[str]) -> list:
        return [[i, third if i == 3 else both] for i in range(1, 15)]  # call 3 is the canary of round 1

    env = ready(tmp_path, monkeypatch, config(tmp_path, stop={"max_rounds": 1}),
                scenario(models_returned=returned(["local/team-a"])))
    assert env.state()["models_baseline"] == both
    assert env.evolve("run") == 0 and env.state()["hold"] is None
    assert env.fingerprints()[2]["models_returned"] == ["local/team-a"]
    assert [f["model_changed"] for f in env.fingerprints()] == [False] * len(env.fingerprints())

    other = ready(tmp_path / "other", monkeypatch, config(tmp_path / "other", stop={"max_rounds": 1}),
                  scenario(models_returned=returned(["local/team-a", "someone/else"])))
    assert other.evolve("run") == evolve.HOLD and other.state()["hold"]["reason"] == "model_changed"
    assert other.fingerprints()[2]["model_changed"] is True
