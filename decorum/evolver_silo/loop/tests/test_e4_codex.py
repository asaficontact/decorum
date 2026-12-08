"""The Codex CLI as the proposer (owner decision O-6): command, environment, EA-32 b, session id, repair resume, cost,
timeout and launch failure (07 Q-E4-2, Q-E4-4, Q-E4-5, Q-E4-6, Q-E4-9 for `proposer.cli: codex`).
Free: stand-in `codex` scripts; no network, no key, no Docker, no model."""

from __future__ import annotations

import dataclasses
import json
import os
import time
from pathlib import Path

import pytest

from conftest import LOOP_FIXTURES
from fixtures.e4 import support
from fixtures.e4.guard import no_real_process_table  # noqa: F401
from loop import proposer, workspace

E4 = LOOP_FIXTURES / "e4"
LOGS = E4 / "logs"
KEY = "sk-openai-proposer-test"
SID = "019b0000-0000-7000-8000-00000000c0de"
PRICE = {"input": 4.0, "output": 15.0, "cache_read": 0.2, "cache_write": 10.0}
ALLOWANCE = 4.0 * proposer.IN_FLIGHT_SEC / 60  # one request in flight at max_usd_per_min 4.00
CODEX_NAMES = {"PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "CODEX_API_KEY",
               "CODEX_HOME"}


# A team on a model server of its own. Whatever its provider label, the team's model is called with SILO_API_KEY
# (proposer.TRIAL_KEY), so the codex proposer's OPENAI_API_KEY is a trial key only when the two hold the same value
# (see test_a_team_on_the_proposers_own_account_shares_the_codex_key).
TEAM_TRIALS = {"manager_model": "local/qwen-team", "worker_model": "local/qwen-team"}


def codex_config(*, trials: dict | None = TEAM_TRIALS, **kwargs) -> dict:
    cfg = support.config(prices={"gpt-6.2-sol": PRICE}, **kwargs)
    cfg["proposer"].update(cli="codex", model="gpt-6.2-sol", key_env="OPENAI_API_KEY", api_host="api.openai.com")
    if trials is not None:
        cfg["trials"] = dict(trials)
    return cfg


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> support.Source:
    return support.make_source(tmp_path_factory.mktemp("source"))


@pytest.fixture
def ws(tmp_path, source):
    ws, _, _ = support.build(tmp_path, source=source, task_text="# the task\n")
    yield ws
    workspace.remove(ws)


def launch(tmp_path: Path, n: int = 1, *, level: str = "host_user",
           trial: str = "SILO_API_KEY=sk-silo-trial\n") -> proposer.Launch:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "trial.env").write_text(trial)
    return proposer.Launch(level=level, log=tmp_path / "run" / "host" / "c002" / "proposer" / f"session-{n}.jsonl",
                           phase="rounds", trial_env_file=tmp_path / "trial.env")


def use_cli(monkeypatch, variant: str) -> None:
    monkeypatch.setenv("PATH", f"{E4 / 'cli' / variant}{os.pathsep}{os.environ['PATH']}")


def _flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


# ---------------------------------------------------------------------------------------------------------------
# Command (02 section 9.2; flags of codex-cli 0.170.0)


def test_codex_first_session_command_container_level():
    argv = proposer.build_command(codex_config(), "the prompt", None, resume=False, sandbox=False)
    assert argv[:2] == ["codex", "exec"] and argv[-2:] == ["--", "the prompt"]
    for flag in ("--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
                 "--dangerously-bypass-approvals-and-sandbox"):
        assert flag in argv
    assert _flag(argv, "-m") == "gpt-6.2-sol"
    overrides = [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
    assert overrides == ['approval_policy="never"', 'web_search="disabled"', "mcp_servers={}"]
    assert "--search" not in argv and "-s" not in argv  # no web search; the container is the sandbox
    disabled = [argv[i + 1] for i, a in enumerate(argv) if a == "--disable"]
    assert {"multi_agent", "multi_agent_v2", "hooks", "memories", "fast_mode", "ultrafast_mode"} <= set(disabled)


def test_codex_flex_service_tier_is_a_config_override_on_both_turns():
    cfg = codex_config()
    cfg["proposer"]["service_tier"] = "flex"
    for argv in (proposer.build_command(cfg, "p", None, resume=False, sandbox=False),
                 proposer.build_command(cfg, proposer.REPAIR_PROMPT, SID, resume=True, sandbox=False)):
        assert 'service_tier="flex"' in [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
    assert 'service_tier="flex"' not in proposer.build_command(codex_config(), "p", None, resume=False, sandbox=False)


def test_codex_unknown_service_tier_is_refused():
    cfg = codex_config()
    cfg["proposer"]["service_tier"] = "priority"
    with pytest.raises(proposer.SessionRefused):
        proposer.build_command(cfg, "p", None, resume=False, sandbox=False)


def test_a_round_tier_replaces_the_config_tier_and_rescales_the_prices():
    flex = codex_config()
    flex["proposer"]["service_tier"] = "flex"
    assert proposer.with_service_tier(flex, None) is flex
    standard = proposer.with_service_tier(flex, "standard")
    assert "service_tier" not in standard["proposer"] and flex["proposer"]["service_tier"] == "flex"
    assert standard["proposer"]["prices"]["gpt-6.2-sol"] == {k: 2 * v for k, v in PRICE.items()}
    assert flex["proposer"]["prices"]["gpt-6.2-sol"] == PRICE  # the run's config is never changed
    argv = proposer.build_command(standard, "p", None, resume=False, sandbox=False)
    assert not any(a.startswith("service_tier=") for a in argv)
    halved = proposer.with_service_tier(codex_config(), "flex")  # a config with no tier is at standard prices
    assert halved["proposer"]["service_tier"] == "flex"
    assert halved["proposer"]["prices"]["gpt-6.2-sol"] == {k: v / 2 for k, v in PRICE.items()}
    assert proposer.with_service_tier(flex, "flex")["proposer"]["prices"] == flex["proposer"]["prices"]
    with pytest.raises(proposer.SessionRefused):
        proposer.with_service_tier(flex, "priority")


def test_codex_below_container_uses_its_own_sandbox_without_network():
    argv = proposer.build_command(codex_config(), "p", None, resume=False, sandbox=True)
    assert "--dangerously-bypass-approvals-and-sandbox" not in argv
    overrides = [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
    assert 'sandbox_mode="workspace-write"' in overrides and "sandbox_workspace_write.network_access=false" in overrides
    assert "sandbox_workspace_write.exclude_slash_tmp=true" in overrides


def test_codex_repair_resumes_the_session_by_id():
    argv = proposer.build_command(codex_config(), proposer.REPAIR_PROMPT, SID, resume=True, sandbox=False)
    assert argv[:3] == ["codex", "exec", "resume"] and argv[-3:] == ["--", SID, proposer.REPAIR_PROMPT]
    assert "--ignore-user-config" in argv and _flag(argv, "-m") == "gpt-6.2-sol"
    for bad in (None, "", "--last", "x" * 200, "a b"):
        with pytest.raises(proposer.SessionRefused):
            proposer.build_command(codex_config(), "p", bad, resume=True, sandbox=False)


def test_codex_container_command_passes_its_names_and_resolves_the_openai_host(ws, tmp_path):
    cfg = codex_config()
    inner = proposer.build_command(cfg, "p", None, resume=False, sandbox=False)
    argv = proposer.container_command(cfg, ws, inner, env_file=tmp_path / "e.env", network="decorum-net-t1-c002",
                                      egress_ip="172.30.0.2")
    assert _flag(argv, "--add-host") == "api.openai.com:172.30.0.2"
    script = argv[argv.index("-c", argv.index(cfg["proposer"]["container_image"])) + 1]
    assert {part.split("=")[0] for part in script.split()[3:-1]} == CODEX_NAMES


# ---------------------------------------------------------------------------------------------------------------
# Environment and EA-32 b


def test_codex_environment_is_the_allow_list_with_an_empty_codex_home(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("OPERATOR_VAR", "operator")
    env = proposer.build_env(codex_config(), ws, launch(tmp_path))
    assert set(env) == CODEX_NAMES and env["CODEX_API_KEY"] == KEY and "OPENAI_API_KEY" not in env
    assert Path(env["CODEX_HOME"]) == ws.home / ".codex" and not any((ws.home / ".codex").iterdir())


def test_the_proposer_key_is_read_by_name_from_the_trial_env_file(ws, tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    trial = f"SILO_API_KEY=sk-silo\nOPENAI_API_KEY={KEY}\n"
    env = proposer.build_env(codex_config(), ws, launch(tmp_path, trial=trial))
    assert env["CODEX_API_KEY"] == KEY and "SILO_API_KEY" not in env and "sk-silo" not in env.values()


def test_an_openai_proposer_key_beside_the_teams_key_passes(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    for setting in ("AUTHORITY_MODEL", "WORKER_MODEL"):
        monkeypatch.delenv(setting, raising=False)
    assert proposer.trial_key_names(os.environ, TEAM_TRIALS) == {"SILO_API_KEY"}
    assert proposer.trial_key_names(os.environ) == {"SILO_API_KEY"}  # no model named: the placeholder is a local one
    proposer.build_env(codex_config(), ws, launch(tmp_path, trial=f"SILO_API_KEY=sk-silo\nOPENAI_API_KEY={KEY}\n"))


def test_a_proposer_key_equal_to_the_trial_key_is_refused(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-the-same")
    with pytest.raises(proposer.EnvironmentRefused, match="key the trials use"):
        proposer.build_env(codex_config(), ws, launch(tmp_path, trial="SILO_API_KEY=sk-the-same\n"))


def test_a_trial_provider_the_launcher_does_not_know_is_refused(ws, tmp_path, monkeypatch):
    """EA-32 b fails closed: an unknown provider's key cannot be named, so it cannot be kept from the proposer."""
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("WORKER_MODEL", "mistral/devstral-9")
    with pytest.raises(proposer.EnvironmentRefused, match="provider 'mistral' is not one the launcher knows"):
        proposer.build_env(codex_config(trials=None), ws, launch(tmp_path))


def test_a_team_on_the_proposers_own_account_shares_the_codex_key(ws, tmp_path, monkeypatch):
    """A team whose model is served by the proposer's provider with the same key (`--model openai/<model>`, the
    key given as SILO_API_KEY): the codex proposer's key is then a key the trials use, refused unless
    proposer.allow_shared_trial_key; allowed, the session gets it under the CLI's own name only."""
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("SILO_API_KEY", KEY)
    shared = {"manager_model": "openai/gpt-6-luna", "worker_model": "openai/gpt-6-luna"}
    assert proposer.trial_key_names(os.environ, shared) == {"SILO_API_KEY"}
    with pytest.raises(proposer.EnvironmentRefused, match="key the trials use"):
        proposer.build_env(codex_config(trials=shared), ws, launch(tmp_path, trial=""))
    cfg = codex_config(trials=shared)
    cfg["proposer"]["allow_shared_trial_key"] = True
    env = proposer.build_env(cfg, ws, launch(tmp_path, trial=""))
    assert env["CODEX_API_KEY"] == KEY and "SILO_API_KEY" not in env and "OPENAI_API_KEY" not in env


def test_the_trial_model_table_matches_the_launcher():
    """This arm's launcher (`silo/run_silo.py`) has no model default (AUTHORITY_MODEL is required), one key variable
    whatever the provider label, and two thinking settings; the proposer's tables say the same, and every launcher
    variable a run's `trials` block can set is one the launcher side reads."""
    import collect
    from loop import paths
    from silo import bridge, run_silo

    assert not {"AUTHORITY_MODEL", "WORKER_MODEL"} & set(collect.LAUNCHER_DEFAULTS)
    assert set(proposer.TRIAL_MODEL_DEFAULTS) == {"AUTHORITY_MODEL", "WORKER_MODEL"}
    assert all(model.split("/")[0] in proposer.PROVIDER_KEYS for model in proposer.TRIAL_MODEL_DEFAULTS.values())
    assert proposer.TRIAL_KEY == run_silo.KEY_ENV and set(proposer.PROVIDER_KEYS.values()) == {run_silo.KEY_ENV}
    assert {"local", "scripted"} <= set(proposer.PROVIDER_KEYS)
    assert proposer.TRIAL_THINKING == collect.THINKING == run_silo.THINKING
    assert proposer.MODEL_ID.pattern == collect.MODEL_ID.pattern == run_silo.MODEL_ID.pattern
    read = "".join(Path(module.__file__).read_text() for module in (run_silo, bridge, collect, paths))
    for key, variable in proposer.TRIAL_SETTINGS.items():
        assert f'"{variable}"' in read, (key, variable)
    assert proposer.trial_env({"api_base": "http://a/v1,http://b/v1", "max_rounds": 30, "runs_per_endpoint": "4,6",
                               "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}, "top_k": None,
                               "not_a_key": 1}) == {
        "SILO_API_BASE": "http://a/v1,http://b/v1", "SILO_MAX_ROUNDS": "30", "SILO_RUNS_PER_ENDPOINT": "4,6",
        "SILO_EXTRA_BODY": '{"chat_template_kwargs": {"enable_thinking": false}}'}


# ---------------------------------------------------------------------------------------------------------------
# Sessions through a stand-in codex


def test_codex_session_and_repair_resume_the_id_codex_chose(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    use_cli(monkeypatch, "codex_record")
    cfg = codex_config()
    first = proposer.run(ws, cfg, launch(tmp_path, 1))
    assert first.session_id == SID and not first.launch_failed and first.exit_code == 0
    assert (first.cost_usd, first.cost_source) == (pytest.approx((60000 * 4 + 40000 * 0.2 + 2000 * 15) / 1e6),
                                                   "tokens")
    stage0 = tmp_path / "check-result.json"
    stage0.write_text("[]\n")
    second = proposer.repair(ws, cfg, launch(tmp_path, 2), first.session_id, stage0)
    calls = [json.loads(line) for line in (ws.out / "calls.jsonl").read_text().splitlines()]
    assert calls[0]["argv"][:1] == ["exec"] and calls[1]["argv"][:2] == ["exec", "resume"]
    assert calls[1]["argv"][-3:] == ["--", SID, proposer.REPAIR_PROMPT]
    assert set(calls[0]["env"]) - {"__CF_USER_TEXT_ENCODING"} <= CODEX_NAMES
    # codex-cli 0.170.0 with no auth.json reads its key from CODEX_API_KEY only (the stand-in fails like it with 401
    # "Missing bearer" otherwise); the host's OPENAI_API_KEY never reaches the session under its own name.
    assert all("CODEX_API_KEY" in c["env"] and "OPENAI_API_KEY" not in c["env"] for c in calls)
    assert second.session_id == SID and (ws.out / "check-result.json").read_text() == "[]\n"
    assert "a rule that parses" in (ws.child_dir / "rulebook.py").read_text()


def test_a_session_of_a_standard_round_drops_flex_and_is_charged_the_standard_price(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    use_cli(monkeypatch, "codex_record")
    cfg = codex_config()
    cfg["proposer"]["service_tier"] = "flex"  # PRICE is then the flex price
    result = proposer.run(ws, cfg, dataclasses.replace(launch(tmp_path, 1), service_tier="standard"))
    flex_usd = (60000 * 4 + 40000 * 0.2 + 2000 * 15) / 1e6
    assert (result.cost_usd, result.cost_source) == (pytest.approx(2 * flex_usd), "tokens")
    argv = json.loads((ws.out / "calls.jsonl").read_text().splitlines()[0])["argv"]
    assert not any(a.startswith("service_tier=") for a in argv)


def test_codex_timeout_kills_the_group_and_charges_at_least_the_fallback(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    use_cli(monkeypatch, "codex_hang")
    result = proposer.run(ws, codex_config(timeout_sec=3), launch(tmp_path))
    assert result.timed_out and result.exit_code is None and not result.launch_failed
    assert result.session_id == "019b0000-0000-7000-8000-0000000000aa"
    assert (result.cost_usd, result.cost_source) == (10.0, "estimate")
    assert _dead(int((ws.out / "grandchild.pid").read_text()))


def _dead(pid: int, within: float = 5.0) -> bool:
    """Signal 0 only asks whether the process still exists."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_codex_that_exits_before_its_first_event_is_a_launch_failure(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    use_cli(monkeypatch, "codex_no_event")
    result = proposer.run(ws, codex_config(), launch(tmp_path))
    assert result.launch_failed and result.session_id == "" and (result.cost_usd, result.cost_source) == (None, None)


# ---------------------------------------------------------------------------------------------------------------
# Cost (EA-23; raise-only)


def codex_cost(name: str, finished: bool = True, **cfg) -> tuple[float, str]:
    return proposer.parse_cost(LOGS / name, codex_config(**cfg), finished=finished)


def test_codex_tokens_priced_with_cached_input_apart():
    expected = (600_000 * 4 + 400_000 * 0.2 + 50_000 * 15) / 1e6
    assert codex_cost("codex_tokens.jsonl") == (pytest.approx(expected), "tokens")
    assert codex_cost("codex_tokens.jsonl", finished=False) == (10.0, "estimate")  # unfinished: the floor


def test_codex_reasoning_reported_apart_is_billed_as_output():
    assert codex_cost("codex_reasoning_apart.jsonl") == (pytest.approx((1_000_000 * 4 + 500_000 * 15) / 1e6),
                                                         "tokens")


def test_codex_unknown_model_is_priced_high_and_floored():
    cfg = codex_config()
    cfg["proposer"]["model"] = "gpt-unpriced"
    assert proposer.parse_cost(LOGS / "codex_tokens.jsonl", cfg, finished=True) == (10.0, "estimate")


def test_codex_truncated_log_is_the_estimate():
    assert codex_cost("codex_truncated.jsonl", finished=False) == (10.0, "estimate")


def test_codex_forged_turns_can_only_add(tmp_path):
    log = tmp_path / "s.jsonl"
    real = (LOGS / "codex_tokens.jsonl").read_text()
    log.write_text(real + '{"type":"turn.completed","usage":{"input_tokens":0,"output_tokens":0}}\n'
                   '{"type":"thread.started","thread_id":"forged-later"}\n'
                   '{"type":"turn.completed","usage":{"input_tokens":"a","output_tokens":-5}}\n')
    usd, source = proposer.parse_cost(log, codex_config(), finished=True)
    assert source == "tokens" and usd == pytest.approx((600_000 * 4 + 400_000 * 0.2 + 50_000 * 15) / 1e6)
    assert proposer._log_costs(log, codex_config()).session_id == "019b0000-0000-7000-8000-000000000001"


# ---------------------------------------------------------------------------------------------------------------
# The live cost guard (Codex has no spending cap; for Claude Code it backs --max-budget-usd)


@pytest.mark.parametrize("cli", ["codex", "claude"])
def test_the_live_cost_guard_ends_a_session_at_its_cap(ws, tmp_path, monkeypatch, cli):
    use_cli(monkeypatch, "spender")
    if cli == "codex":
        monkeypatch.setenv("OPENAI_API_KEY", KEY)
        cfg = codex_config(timeout_sec=60)
    else:
        monkeypatch.setenv("DECORUM_PROPOSER_API_KEY", KEY)
        cfg = support.config(timeout_sec=60, prices={"claude-test-1": {"input": 3.0, "output": 15.0,
                                                                        "cache_read": 0.3, "cache_write": 3.75}})
    signalled, groups = [], []
    real_killpg = proposer.os.killpg
    monkeypatch.setattr(proposer.os, "kill", lambda pid, sig: signalled.append(pid))  # nothing found by search
    monkeypatch.setattr(proposer.os, "killpg", lambda pgid, sig: (groups.append(pgid), real_killpg(pgid, sig)))
    result = proposer.run(ws, cfg, launch(tmp_path))  # cap: proposer.fallback_cost_usd, $10
    turns = int((ws.out / "turns.txt").read_text())
    assert result.timed_out and result.exit_code is None and not result.launch_failed
    assert result.duration_sec < 15 and turns < 20  # ended promptly, at the fourth $3 message or soon after
    assert result.cost_usd >= 12.0 and result.cost_source == "tokens"  # never less than the usage that crossed it
    assert "reached its cost cap of 10.00 USD" in result.log.read_text()
    assert signalled == [] and len(groups) == 1  # only the group the host launched


def test_the_cost_guard_cap_is_the_callers_when_given(ws, tmp_path, monkeypatch):
    use_cli(monkeypatch, "spender")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    result = proposer.run(ws, codex_config(timeout_sec=60), launch(tmp_path), max_budget_usd=5.0)
    assert result.timed_out and "cost cap of 5.00 USD" in result.log.read_text()
    assert int((ws.out / "turns.txt").read_text()) < 10
    assert result.cost_usd >= 10.0  # an unfinished session: at least the fallback, and never less than the $6 read


# ---------------------------------------------------------------------------------------------------------------
# Cost of real-like Codex sessions (codex-cli 0.170: one turn.completed at the end; usage live only in rollouts)


def real(monkeypatch, mode: str) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    use_cli(monkeypatch, f"codex_real_{mode}")


def test_a_finished_session_is_charged_its_usage(ws, tmp_path, monkeypatch):
    real(monkeypatch, "finish")
    result = proposer.run(ws, codex_config(), launch(tmp_path))
    assert not result.timed_out and result.exit_code == 0 and (result.cost_usd, result.cost_source) == (6.0, "tokens")


def test_the_guard_reads_the_rollout_live_and_stops_the_session_at_its_cap(ws, tmp_path, monkeypatch):
    real(monkeypatch, "spender")  # never prints a turn.completed: only the rollout shows the spend
    groups = []
    real_killpg = proposer.os.killpg
    monkeypatch.setattr(proposer.os, "killpg", lambda pgid, sig: (groups.append(pgid), real_killpg(pgid, sig)))
    result = proposer.run(ws, codex_config(timeout_sec=60), launch(tmp_path))
    assert result.timed_out and result.duration_sec < 15 and len(groups) == 1
    assert "reached its cost cap of 10.00 USD" in result.log.read_text()
    assert result.cost_source == "tokens" and result.cost_usd >= 12.0 + ALLOWANCE  # 4 requests and one in flight


def test_a_failed_turn_is_charged_what_the_rollout_shows(ws, tmp_path, monkeypatch):
    real(monkeypatch, "failed")  # turn.failed carries no usage; the rollout shows $15
    result = proposer.run(ws, codex_config(), launch(tmp_path))
    assert result.exit_code == 1 and result.cost_source == "tokens"
    assert result.cost_usd == pytest.approx(15.0 + ALLOWANCE)


def test_a_tampered_rollout_falls_back_to_the_time_bound(ws, tmp_path, monkeypatch):
    real(monkeypatch, "tamper")  # truncates its rollout: usage no longer readable
    cfg = codex_config(timeout_sec=60)
    cfg["proposer"]["max_usd_per_min"] = 600.0  # $10 a second, so the bound reaches the cap at once
    result = proposer.run(ws, cfg, launch(tmp_path))
    assert result.timed_out and result.duration_sec < 15 and "cost cap" in result.log.read_text()
    assert result.cost_source == "estimate" and result.cost_usd >= 10.0


def test_stray_bytes_before_the_final_event_hide_nothing(ws, tmp_path, monkeypatch):
    real(monkeypatch, "garbled")  # $30 on a line that starts with stray bytes
    result = proposer.run(ws, codex_config(), launch(tmp_path))
    assert result.cost_usd >= 30.0 and result.cost_source == "tokens"
    assert proposer._log_costs(result.log, codex_config()).garbled


def test_a_session_without_a_valid_thread_started_voids_the_candidate(ws, tmp_path, monkeypatch):
    real(monkeypatch, "noid")
    result = proposer.run(ws, codex_config(), launch(tmp_path))
    assert result.launch_failed and result.session_id == ""  # void:proposer_failed, not exit 2 for the run
    assert "no valid thread.started" in result.log.read_text()


def test_the_repair_turn_gets_a_fresh_codex_home_and_is_charged_only_its_own_usage(ws, tmp_path, monkeypatch):
    real(monkeypatch, "finish")
    cfg = codex_config()
    first = proposer.run(ws, cfg, launch(tmp_path, 1))
    assert (ws.home / ".codex" / "config.toml").exists()  # the first session left configuration, hooks, memories
    stage0 = tmp_path / "check-result.json"
    stage0.write_text("[]\n")
    second = proposer.repair(ws, cfg, launch(tmp_path, 2), first.session_id, stage0)
    seen = json.loads((ws.out / "repair_home.json").read_text())
    assert all(p.startswith("sessions") for p in seen) and any(p.endswith(".jsonl") for p in seen)
    assert (second.cost_usd, second.cost_source) == (6.0, "tokens")  # not the first session's $6 again


# ---------------------------------------------------------------------------------------------------------------
# The meters on their own


def test_scan_finds_every_event_around_stray_bytes():
    line = b'\x1b[0mjunk{"type":"turn.completed","usage":{"output_tokens":5}} tail {"type":"x"}'
    events, clean = proposer._scan(line)
    assert [e["type"] for e in events] == ["turn.completed", "x"] and not clean
    assert proposer._scan(b'{"type":"item.completed","item":{"type":"agent_message"}}')[1]
    assert proposer._scan(b"plain stderr text") == ([], True)


def _rollout_line(output_tokens: int) -> str:
    return json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": 0, "output_tokens": output_tokens}}}}) + "\n"


def test_the_rollout_reading_never_falls_and_tampering_is_seen(tmp_path):
    folder = tmp_path / "sessions" / "2026"
    folder.mkdir(parents=True)
    rollout = folder / "rollout-x.jsonl"
    rollout.write_text(_rollout_line(200_000))
    meter = proposer._RolloutMeter(tmp_path / "sessions", PRICE, 1000.0)
    meter.poll()
    assert meter.reading == pytest.approx(3.0) and meter.usage_seen and not meter.tampered
    with open(rollout, "a") as f:
        f.write(_rollout_line(100) + '{"type":"event_msg","payload":{"type":"tok')  # a lower total; a partial line
    meter.poll()
    assert meter.reading == pytest.approx(3.0) and not meter.tampered  # never lower; a partial line waits
    rollout.write_text(_rollout_line(1))  # shrinks
    meter.poll()
    assert meter.tampered


@pytest.mark.parametrize("damage", ["garbled", "removed"])
def test_a_garbled_or_removed_rollout_is_tampering(tmp_path, damage):
    rollout = tmp_path / "sessions" / "rollout-x.jsonl"
    rollout.parent.mkdir()
    rollout.write_text(_rollout_line(200_000))
    meter = proposer._RolloutMeter(tmp_path / "sessions", PRICE, 1000.0)
    meter.poll()
    if damage == "garbled":
        with open(rollout, "a") as f:
            f.write("not json at all\n")
    else:
        rollout.unlink()
    meter.poll()
    assert meter.tampered


def _open_rollout(tmp_path: Path) -> tuple[Path, int, "proposer._RolloutMeter"]:
    """A rollout Codex holds open for appending (as codex-cli does), and a meter that has read its first count."""
    rollout = tmp_path / "sessions" / "2026" / "12" / "01" / "rollout-x.jsonl"
    rollout.parent.mkdir(parents=True)
    fd = os.open(rollout, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    meter = proposer._RolloutMeter(tmp_path / "sessions", PRICE, 1000.0)
    meter.start()
    os.write(fd, _rollout_line(200_000).encode())
    meter.poll()
    assert meter.reading == pytest.approx(3.0) and not meter.tampered
    return rollout, fd, meter


def test_a_copy_renamed_over_the_rollout_is_tampering(tmp_path):
    """The session renames a padded copy over the rollout while Codex appends to the unlinked original: the file
    under that name grows but never shows the real usage. A new inode marks the meter tampered (the time bound)."""
    rollout, fd, meter = _open_rollout(tmp_path)
    try:
        copy = rollout.with_suffix(".new")
        copy.write_bytes(rollout.read_bytes() + b"\n" * 10)
        os.replace(copy, rollout)
        os.write(fd, _rollout_line(2_000_000).encode())  # the real spend, now unseen
        meter.poll()
        assert meter.tampered
    finally:
        os.close(fd)


def test_a_second_link_to_the_rollout_is_tampering(tmp_path):
    rollout, fd, meter = _open_rollout(tmp_path)
    try:
        os.link(rollout, tmp_path / "kept")
        meter.poll()
        assert meter.tampered
    finally:
        os.close(fd)


def test_bytes_already_read_rewritten_in_place_are_tampering(tmp_path):
    """The session rewrites the rollout in place to a larger size: the bytes the meter read before have changed."""
    rollout, fd, meter = _open_rollout(tmp_path)
    try:
        size = rollout.stat().st_size
        with open(rollout, "r+b") as f:
            f.write(b" " * (size - 1) + b"\n" + b"\n" * 50)
        meter.poll()
        assert meter.tampered
    finally:
        os.close(fd)


def test_honest_appends_keep_the_meter_readable(tmp_path):
    rollout, fd, meter = _open_rollout(tmp_path)
    try:
        for tokens in (300_000, 400_000):
            os.write(fd, _rollout_line(tokens).encode())
            meter.poll()
        assert meter.reading == pytest.approx(6.0) and not meter.tampered
    finally:
        os.close(fd)


def test_a_figure_too_large_for_a_float_is_tampering_and_never_blinds_a_repair_baseline(tmp_path):
    """1e400 parses as infinity: as a baseline it would make every later reading NaN, which never reaches a cap."""
    rollout = tmp_path / "sessions" / "rollout-x.jsonl"
    rollout.parent.mkdir()
    rollout.write_text('{"payload":{"info":{"total_token_usage":{"input_tokens":1e400}}}}\n')
    meter = proposer._RolloutMeter(tmp_path / "sessions", PRICE, 1000.0)
    meter.start()
    assert meter.tampered and meter.reading == meter.reading  # not NaN
    huge = tmp_path / "huge" / "rollout-y.jsonl"
    huge.parent.mkdir()
    huge.write_text(_rollout_line(10**12))  # $15 million: held to the ceiling, and a baseline there is tampering
    meter = proposer._RolloutMeter(tmp_path / "huge", PRICE, 1000.0)
    meter.start()
    assert meter.best["rollout-y.jsonl"] == 1000.0 and meter.tampered


def test_charge_rules_for_unfinished_sessions():
    cfg = codex_config()
    seen = proposer._Seen(tokens=5.0)
    assert proposer._charge(seen, cfg, Path("x"), finished=True, launch_failed=False, readable=True,
                            minutes=30) == (5.0, "tokens")
    assert proposer._charge(seen, cfg, Path("x"), finished=False, launch_failed=False, readable=True,
                            minutes=30) == (10.0, "estimate")  # 5 + one request in flight < the fallback
    assert proposer._charge(proposer._Seen(tokens=20.0), cfg, Path("x"), finished=False, launch_failed=False,
                            readable=True, minutes=30) == (pytest.approx(20.0 + ALLOWANCE), "tokens")
    assert proposer._charge(seen, cfg, Path("x"), finished=False, launch_failed=False, readable=False,
                            minutes=30) == (120.0, "estimate")  # 30 minutes at 4.00 when usage cannot be read
