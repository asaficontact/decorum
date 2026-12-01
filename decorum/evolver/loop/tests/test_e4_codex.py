"""The Codex CLI as the proposer (owner decision O-6): command, environment, EA-32 b, session id, repair resume, cost,
timeout and launch failure (07 Q-E4-2, Q-E4-4, Q-E4-5, Q-E4-6, Q-E4-9 for `proposer.cli: codex`).
Free: stand-in `codex` scripts; no network, no key, no Docker, no model."""

from __future__ import annotations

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
PRICE = {"input": 4.0, "output": 15.0, "cache_read": 0.2, "cache_write": 5.0}
CODEX_NAMES = {"PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "DECORUM_NODE_MODULES", "OPENAI_API_KEY",
               "CODEX_HOME"}


def codex_config(**kwargs) -> dict:
    cfg = support.config(prices={"gpt-6.2-sol": PRICE}, **kwargs)
    cfg["proposer"].update(cli="codex", model="gpt-6.2-sol", key_env="OPENAI_API_KEY", api_host="api.openai.com")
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
           trial: str = "MOONSHOT_API_KEY=sk-moonshot-trial\n") -> proposer.Launch:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "trial.env").write_text(trial)
    return proposer.Launch(level=level, log=tmp_path / "run" / "host" / "c002" / "proposer" / f"session-{n}.jsonl",
                           phase="rounds", node_modules=tmp_path / "node_modules",
                           trial_env_file=tmp_path / "trial.env")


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


def test_codex_below_container_uses_its_own_sandbox_without_network():
    argv = proposer.build_command(codex_config(), "p", None, resume=False, sandbox=True)
    assert "--dangerously-bypass-approvals-and-sandbox" not in argv
    overrides = [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
    assert 'sandbox_mode="workspace-write"' in overrides and "sandbox_workspace_write.network_access=false" in overrides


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
    argv = proposer.container_command(cfg, ws, inner, env_file=tmp_path / "e.env", node_modules=tmp_path / "nm",
                                      network="decorum-net-t1-c002", egress_ip="172.30.0.2")
    assert _flag(argv, "--add-host") == "api.openai.com:172.30.0.2"
    script = argv[argv.index("-c", argv.index(cfg["proposer"]["container_image"])) + 1]
    assert {part.split("=")[0] for part in script.split()[3:-1]} == CODEX_NAMES


# ---------------------------------------------------------------------------------------------------------------
# Environment and EA-32 b


def test_codex_environment_is_the_allow_list_with_an_empty_codex_home(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("OPERATOR_VAR", "operator")
    env = proposer.build_env(codex_config(), ws, launch(tmp_path))
    assert set(env) == CODEX_NAMES and env["OPENAI_API_KEY"] == KEY
    assert Path(env["CODEX_HOME"]) == ws.home / ".codex" and not any((ws.home / ".codex").iterdir())


def test_the_proposer_key_is_read_by_name_from_the_trial_env_file(ws, tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    trial = f"MOONSHOT_API_KEY=sk-moon\nOPENAI_API_KEY={KEY}\n"
    env = proposer.build_env(codex_config(), ws, launch(tmp_path, trial=trial))
    assert env["OPENAI_API_KEY"] == KEY and "MOONSHOT_API_KEY" not in env


def test_an_openai_proposer_key_beside_moonshot_trial_keys_passes(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    for setting in ("AUTHORITY_MODEL", "WORKER_MODEL"):
        monkeypatch.delenv(setting, raising=False)
    assert proposer.trial_key_names(os.environ) == {"MOONSHOT_API_KEY"}
    proposer.build_env(codex_config(), ws, launch(tmp_path, trial=f"MOONSHOT_API_KEY=sk-moon\nOPENAI_API_KEY={KEY}\n"))


def test_a_proposer_key_equal_to_the_trial_key_is_refused(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-the-same")
    with pytest.raises(proposer.EnvironmentRefused, match="key the trials use"):
        proposer.build_env(codex_config(), ws, launch(tmp_path, trial="MOONSHOT_API_KEY=sk-the-same\n"))


def test_trials_on_openai_make_the_openai_key_a_trial_key(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("WORKER_MODEL", "openai/gpt-6.2-sol")
    assert proposer.trial_key_names(os.environ) == {"MOONSHOT_API_KEY", "OPENAI_API_KEY"}
    with pytest.raises(proposer.EnvironmentRefused, match="trial-model key variable: OPENAI_API_KEY"):
        proposer.build_env(codex_config(), ws, launch(tmp_path))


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
    assert second.session_id == SID and (ws.out / "check-result.json").read_text() == "[]\n"
    assert "export default" in (ws.child_dir / "rules" / "task.verify.ts").read_text()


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
