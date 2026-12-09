"""The team's key and the proposer's key on the Silo surface. The team's model server is called with SILO_API_KEY,
which the launcher also accepts as `env:NAME` ("the key is the variable NAME"). Three places must read it the same
way: the proposer's environment check (EA-32 b), the credit check's request to the model server, and the start of an
explore run, which finds out before anything is paid whether the team and the proposer share one key.
Free: no network, no key, no model."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from fixtures.e4 import support as e4_support
from loop import credits, explore, proposer, workspace

ONE = "sk-one-key-for-both-0123456789"
OTHER = "sk-the-teams-own-key-9876543210"
KEY_NAMES = ("AUTHORITY_MODEL", "WORKER_MODEL", "OPENAI_API_KEY", "SILO_API_KEY", "TEAM_KEY", "SILO_API_BASE")


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for name in KEY_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> e4_support.Source:
    return e4_support.make_source(tmp_path_factory.mktemp("source"))


@pytest.fixture
def ws(tmp_path, source):
    ws, _, _ = e4_support.build(tmp_path, source=source, task_text="# the task\n")
    yield ws
    workspace.remove(ws)


def codex_config(allow: bool | None = None) -> dict:
    cfg = e4_support.config(prices={"gpt-6.2-sol": {"input": 4.0, "output": 15.0, "cache_read": 0.2,
                                                    "cache_write": 10.0}})
    cfg["proposer"].update(cli="codex", model="gpt-6.2-sol", key_env="OPENAI_API_KEY", api_host="api.openai.com")
    if allow is not None:
        cfg["proposer"]["allow_shared_trial_key"] = allow
    cfg["trials"] = {"manager_model": "openai/gpt-6-luna", "worker_model": "openai/gpt-6-luna"}
    return cfg


def launch(tmp_path: Path, env_text: str) -> proposer.Launch:
    (tmp_path / "trial.env").write_text(env_text)
    return proposer.Launch(level="host_user", log=tmp_path / "run" / "host" / "c001" / "proposer" / "session-1.jsonl",
                           phase="rounds", trial_env_file=tmp_path / "trial.env")


# ------------------------------------------------------------------------------------------- resolve_key
def test_resolve_key_follows_env_name():
    known = {"OPENAI_API_KEY": ONE, "EMPTY_ONE": ""}
    assert proposer.resolve_key(ONE, known) == ONE  # a key is itself
    assert proposer.resolve_key("env:OPENAI_API_KEY", known) == ONE
    assert proposer.resolve_key("env:EMPTY_ONE", known) == ""
    assert proposer.resolve_key("env:NOT_SET", known) == ""


# ------------------------------------------------------------------------------- the proposer's environment
def test_a_team_key_given_by_name_is_still_the_proposers_key(ws, tmp_path):
    """`SILO_API_KEY=env:OPENAI_API_KEY`: the team spends the proposer's key. Comparing the text `env:...` with the
    key would let the session start without the refusal or the warning of EA-32 b."""
    text = f"OPENAI_API_KEY={ONE}\nSILO_API_KEY=env:OPENAI_API_KEY\n"
    with pytest.raises(proposer.EnvironmentRefused, match="key the trials use"):
        proposer.build_env(codex_config(), ws, launch(tmp_path, text))
    env = proposer.build_env(codex_config(True), ws, launch(tmp_path, text))
    assert env["CODEX_API_KEY"] == ONE and "SILO_API_KEY" not in env and "OPENAI_API_KEY" not in env


def test_a_team_key_given_by_name_in_the_environment(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("SILO_API_KEY", "env:TEAM_KEY")
    monkeypatch.setenv("TEAM_KEY", ONE)
    with pytest.raises(proposer.EnvironmentRefused, match="key the trials use"):
        proposer.build_env(codex_config(), ws, launch(tmp_path, f"OPENAI_API_KEY={ONE}\n"))


def test_two_keys_one_of_them_given_by_name_pass(ws, tmp_path, caplog):
    text = f"OPENAI_API_KEY={ONE}\nTEAM_KEY={OTHER}\nSILO_API_KEY=env:TEAM_KEY\n"
    with caplog.at_level(logging.WARNING, logger=proposer.log.name):
        env = proposer.build_env(codex_config(), ws, launch(tmp_path, text))
    assert env["CODEX_API_KEY"] == ONE and OTHER not in env.values()
    assert not any("allow_shared_trial_key" in r.getMessage() for r in caplog.records)


def test_a_name_that_is_not_set_matches_nothing(ws, tmp_path):
    env = proposer.build_env(codex_config(), ws, launch(tmp_path, f"OPENAI_API_KEY={ONE}\nSILO_API_KEY=env:GONE\n"))
    assert env["CODEX_API_KEY"] == ONE


# ---------------------------------------------------------------------------------------- the credit check
def test_team_key_reads_the_key_the_launcher_would_use(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"OPENAI_API_KEY={ONE}\nSILO_API_KEY=env:OPENAI_API_KEY\n")
    assert credits.team_key(env_file, {}) == ONE
    assert credits.team_key(env_file, {"SILO_API_KEY": OTHER}) == OTHER  # the environment comes first
    assert credits.team_key(env_file, {"SILO_API_KEY": "env:TEAM_KEY", "TEAM_KEY": OTHER}) == OTHER
    assert credits.team_key(env_file, {"SILO_API_KEY": "env:GONE"}) == ""
    assert credits.team_key(tmp_path / "missing.env", {}) == ""


def test_the_server_check_sends_the_named_key(tmp_path):
    """The request to the team's model server carries the key itself, never the text `env:NAME`."""
    env_file = tmp_path / ".env"
    env_file.write_text(f"TEAM_KEY={OTHER}\nSILO_API_KEY=env:TEAM_KEY\n")
    seen = []

    class Answer:
        status = 200

        def read(self):
            return b'{"data": [{"id": "qwen-team"}]}'

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout=None):
        seen.append(request.get_header("Authorization"))
        return Answer()

    cfg = {"backend": "local", "proposer": {"kind": "fake"},
           "trials": {"manager_model": "local/qwen-team", "api_base": "http://127.0.0.1:8101/v1"}}
    result = credits.check(cfg, env_file, environ={}, opener=opener)
    assert seen == [f"Bearer {OTHER}"] and not result.refusals


# ------------------------------------------------------------------------------------ the start of a run
def run_config(**proposer_settings) -> dict:
    return {"backend": "local", "proposer": {"kind": "claude_code", "cli": "codex", "key_env": "OPENAI_API_KEY",
                                             **proposer_settings},
            "trials": {"manager_model": "openai/gpt-6-luna", "worker_model": "openai/gpt-6-luna"}}


@pytest.mark.parametrize("text, environ", [
    (f"OPENAI_API_KEY={ONE}\nSILO_API_KEY={ONE}\n", {}),
    (f"OPENAI_API_KEY={ONE}\nSILO_API_KEY=env:OPENAI_API_KEY\n", {}),
    (f"OPENAI_API_KEY={ONE}\n", {"SILO_API_KEY": ONE}),
    ("", {"OPENAI_API_KEY": ONE, "SILO_API_KEY": "env:OPENAI_API_KEY"}),
])
def test_one_key_for_the_team_and_the_proposer_is_found_at_the_start(tmp_path, monkeypatch, text, environ):
    """The first proposer session would refuse the shared key only after the base passes were paid for, so the
    start of the run finds it: the flag is set and the warning names the two variables, never the key."""
    (tmp_path / ".env").write_text(text)
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    cfg = run_config()
    warning = explore.share_one_key(cfg, tmp_path, environ)
    assert cfg["proposer"]["allow_shared_trial_key"] is True
    assert "SILO_API_KEY" in warning and "OPENAI_API_KEY" in warning and "allow_shared_trial_key" in warning
    assert ONE not in warning


@pytest.mark.parametrize("text, change", [
    (f"OPENAI_API_KEY={ONE}\nSILO_API_KEY={OTHER}\n", {}),  # two keys
    (f"OPENAI_API_KEY={ONE}\nTEAM_KEY={OTHER}\nSILO_API_KEY=env:TEAM_KEY\n", {}),
    (f"OPENAI_API_KEY={ONE}\n", {}),  # a model server of your own without a key
    (f"SILO_API_KEY={ONE}\n", {}),  # no proposer key: the credit check refuses that, not this
    (f"OPENAI_API_KEY={ONE}\nSILO_API_KEY={ONE}\n", {"proposer": {"kind": "fake", "key_env": "OPENAI_API_KEY"}}),
    (f"OPENAI_API_KEY={ONE}\nSILO_API_KEY={ONE}\n", {"backend": "fake"}),
    (f"OPENAI_API_KEY={ONE}\nSILO_API_KEY={ONE}\n", {"trials": {"manager_model": "scripted/scripted"}}),
])
def test_nothing_is_shared_otherwise(tmp_path, monkeypatch, text, change):
    (tmp_path / ".env").write_text(text)
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env"))
    cfg = {**run_config(), **change}
    assert explore.share_one_key(cfg, tmp_path, {}) is None
    assert "allow_shared_trial_key" not in cfg["proposer"]
