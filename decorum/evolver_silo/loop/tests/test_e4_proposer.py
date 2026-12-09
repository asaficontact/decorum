"""E4 proposer tests: Q-E4-2 (scrubbed environment, EA-32 a b f), Q-E4-4 (timeout and launch failure, EA-32 g h),
Q-E4-5 (cost, EA-23) and Q-E4-6 (repair turn, 02 section 9.2) (07-test-plan.md section 3, E4).
Free: stand-in CLIs and a stand-in `docker` client; no network, no key, no Docker, no model."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from conftest import LOOP_FIXTURES
from fixtures.e4 import support
from fixtures.e4.guard import REAL_PROCESS_TABLE, no_real_process_table  # noqa: F401
from loop import proposer, workspace

E4 = LOOP_FIXTURES / "e4"
LOGS = E4 / "logs"
KEY = "sk-proposer-test-value"
PRICES = {"claude-test-1": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75}}
ALLOW_LIST = {"PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "ANTHROPIC_API_KEY",
              "CLAUDE_CONFIG_DIR"}  # 02 EA-32 a, spelled out here independently of proposer.allow_list


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> support.Source:
    return support.make_source(tmp_path_factory.mktemp("source"))


@pytest.fixture
def ws(tmp_path, source):
    ws, _, _ = support.build(tmp_path, source=source, task_text="# the task\n")
    yield ws
    workspace.remove(ws)


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("DECORUM_PROPOSER_API_KEY", KEY)


def launch(tmp_path: Path, n: int = 1, *, level: str = "host_user", trial: str = "SILO_API_KEY=sk-trial\n",
           phase: str = "rounds") -> proposer.Launch:
    tmp_path.mkdir(parents=True, exist_ok=True)
    env_file = tmp_path / "trial.env"
    env_file.write_text(trial)
    return proposer.Launch(level=level, log=tmp_path / "run" / "host" / "c002" / "proposer" / f"session-{n}.jsonl",
                           phase=phase, trial_env_file=env_file)


def use_cli(monkeypatch, variant: str) -> None:
    monkeypatch.setenv("PATH", f"{E4 / 'cli' / variant}{os.pathsep}{os.environ['PATH']}")


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-2


@pytest.mark.parametrize("level", ["host_user", "container"])
def test_q_e4_2_only_the_allow_list_with_synthetic_home_and_tmpdir(ws, tmp_path, key, monkeypatch, level):
    planted = {"SILO_API_KEY": "sk-trial-planted", "SILO_API_BASE": "http://operator-host:8101/v1",
               **{f"OPERATOR_VAR_{i}": f"operator-{i}" for i in range(10)}}
    for k, v in planted.items():
        monkeypatch.setenv(k, v)
    env = proposer.build_env(support.config(), ws, launch(tmp_path, level=level))
    assert set(env) == ALLOW_LIST == set(proposer.allow_list(support.config()))
    assert not set(planted.values()) & set(env.values())
    assert env["ANTHROPIC_API_KEY"] == KEY
    if level == "host_user":
        assert (env["HOME"], env["TMPDIR"]) == (str(ws.home), str(ws.tmp))
    else:
        assert (env["HOME"], env["TMPDIR"]) == ("/work/home", "/work/tmp")
        assert str(tmp_path) not in "".join(env.values())
    config_dir = Path(env["CLAUDE_CONFIG_DIR"])
    if level != "host_user":
        config_dir = ws.path / config_dir.relative_to("/work")
    assert config_dir == ws.home / ".claude" and config_dir.is_dir() and not any(config_dir.iterdir())


def test_q_e4_2_the_session_sees_only_the_allow_list(ws, tmp_path, key, monkeypatch):
    monkeypatch.setenv("SILO_API_KEY", "sk-trial-planted")
    use_cli(monkeypatch, "record")
    proposer.run(ws, support.config(), launch(tmp_path))
    seen = set(json.loads((ws.out / "calls.jsonl").read_text().splitlines()[0])["env"])
    assert seen - {"__CF_USER_TEXT_ENCODING"} <= ALLOW_LIST  # macOS adds that one name to every process


@pytest.mark.parametrize("trial, worker", [
    ("SILO_API_KEY=sk-proposer-test-value\n", None),  # the proposer key is the key of the team's model server
    ("export SILO_API_KEY='sk-proposer-test-value' # same value\n", None),
    ("SILO_API_KEY=sk-silo\n", "anthropic/claude-x"),  # a provider the launcher does not know: refused, not guessed
])
def test_q_e4_2_a_collision_with_a_trial_key_refuses_before_any_session(ws, tmp_path, key, monkeypatch, trial,
                                                                         worker):
    """EA-32 b on this surface: whatever its provider label, the team's model is called with `SILO_API_KEY`
    (`proposer.TRIAL_KEY`), so that one variable is every trial model's key."""
    use_cli(monkeypatch, "record")
    monkeypatch.setenv("AUTHORITY_MODEL", "local/qwen-team")
    monkeypatch.setenv("WORKER_MODEL", worker or "local/qwen-team")
    assert set(proposer.PROVIDER_KEYS.values()) == {proposer.TRIAL_KEY} == {"SILO_API_KEY"}
    lt = launch(tmp_path, trial=trial)
    with pytest.raises(proposer.EnvironmentRefused):
        proposer.run(ws, support.config(), lt)
    assert not (ws.out / "calls.jsonl").exists() and not lt.log.exists()


def test_q_e4_2_other_values_of_the_trial_env_file_are_not_trial_keys(ws, tmp_path, key):
    """EA-32 b as amended: only the trial models' key variables count, not every value of the file."""
    proposer.build_env(support.config(), ws, launch(tmp_path, trial=f"OTHER_KEY={KEY}\nSILO_API_KEY=sk-silo\n"))


def test_q_e4_2_a_missing_key_or_trial_env_file_refuses(ws, tmp_path, monkeypatch):
    monkeypatch.delenv("DECORUM_PROPOSER_API_KEY", raising=False)
    with pytest.raises(proposer.EnvironmentRefused, match="set neither"):
        proposer.build_env(support.config(), ws, launch(tmp_path))
    monkeypatch.setenv("DECORUM_PROPOSER_API_KEY", KEY)
    lt = launch(tmp_path)
    lt.trial_env_file.unlink()
    with pytest.raises(proposer.EnvironmentRefused, match="trial environment file"):
        proposer.build_env(support.config(), ws, lt)


def test_q_e4_2_no_session_once_the_phase_has_left_rounds(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    with pytest.raises(proposer.SessionRefused):
        proposer.run(ws, support.config(), launch(tmp_path, phase="finalists"))
    assert not (ws.out / "calls.jsonl").exists()


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-4


def _dead(pid: int, within: float = 5.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_q_e4_4_timeout_kills_the_whole_group_and_keeps_what_is_on_disk(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "hang")
    result = proposer.run(ws, support.config(timeout_sec=3), launch(tmp_path))
    assert result.timed_out and result.exit_code is None and not result.launch_failed
    assert _dead(int((ws.out / "grandchild.pid").read_text()))
    assert "written before the timeout" in (ws.child_dir / "rulebook.py").read_text()
    assert workspace.snapshot(ws, tmp_path / "snap") != ws.parent_sha256  # stage 0 runs on what is on disk
    assert result.cost_source == "estimate" and result.cost_usd == 10.0


def test_q_e4_4_container_timeout_kills_the_container_by_name(ws, tmp_path, key, monkeypatch):
    docker_state = tmp_path / "docker-state"
    docker_state.mkdir()
    (docker_state / "hang").touch()
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_state))
    monkeypatch.setenv("PATH", f"{E4 / 'docker'}{os.pathsep}{os.environ['PATH']}")
    result = proposer.run(ws, support.config(timeout_sec=3), launch(tmp_path, level="container"))
    assert result.timed_out and result.isolation_level == "container"
    calls = [json.loads(line) for line in (docker_state / "calls.jsonl").read_text().splitlines()]
    argvs = [c["argv"] for c in calls]
    at = next(i for i, a in enumerate(argvs) if a[0] == "run" and "--env-file" in a)
    name, net = "decorum-proposer-silo-t1-c002", "decorum-net-silo-t1-c002"
    assert ["network", "create", "--internal", net] in argvs[:at]
    assert argvs[at + 1] == ["kill", name]  # the timeout stops the container by name
    after = argvs[at + 2:]
    assert ["rm", "-f", name] in after and ["rm", "-f", "decorum-egress-silo-t1-c002"] in after
    assert after[-2:] == [["network", "rm", net], ["inspect", "--type", "container", name]]  # confirmed gone
    session = calls[at]
    assert session["env_names"] == sorted(ALLOW_LIST) and session["env_file_mode"] == "0o600"
    env_file = Path(session["argv"][session["argv"].index("--env-file") + 1])
    assert not env_file.exists() and not env_file.parent.exists()  # the key does not stay on disk
    assert _dead(int((docker_state / "run.pid").read_text()))


def test_q_e4_4_a_cli_that_exits_before_its_first_event_twice_stops_the_run(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "no_event")
    first = proposer.run(ws, support.config(), launch(tmp_path, 1))
    assert first.launch_failed and not first.timed_out and first.exit_code == 1
    assert not proposer.proposer_unavailable(["flagged", proposer.PROPOSER_FAILED])  # one: the run goes on
    second = proposer.run(ws, support.config(), launch(tmp_path / "next", 1))
    assert second.launch_failed
    assert proposer.proposer_unavailable([proposer.PROPOSER_FAILED] * 2)  # two in a row: proposer_unavailable
    # no cost in the log: no spend entry at all (orchestrator decision), never the $10 fallback and never 0
    assert (first.cost_usd, first.cost_source) == (None, None)
    record = first.record(tmp_path / "run")
    assert (record["cost_usd"], record["cost_source"]) == (None, None)


def test_q_e4_4_a_missing_cli_or_docker_is_a_launch_failure(ws, tmp_path, key, monkeypatch):
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    for level in ("host_user", "container_open_net"):
        result = proposer.run(ws, support.config(), launch(tmp_path / level, level=level))
        assert result.launch_failed and result.exit_code is None, level


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-5


def cost(name: str, finished: bool = True, **cfg) -> tuple[float, str]:
    return proposer.parse_cost(LOGS / name, support.config(prices=PRICES, **cfg), finished=finished)


def test_q_e4_5_cli_cost_field_when_the_session_finished():
    assert cost("with_cli_cost.jsonl") == (4.1, "cli")
    assert cost("with_cli_cost.jsonl", finished=False) == (10.0, "estimate")  # the fallback is a floor then


def test_q_e4_5_tokens_from_the_price_table_each_message_once():
    usd, source = cost("tokens_known_model.jsonl")
    # msg_1 counted once (at its largest usage), msg_2 once
    expected = (1000 * 3 + 200 * 15 + 2000 * 0.3 + 500 * 3.75 + 3000 * 3 + 400 * 15) / 1e6
    assert source == "tokens" and usd == pytest.approx(expected)


@pytest.mark.parametrize("log, finished", [("truncated_timeout.jsonl", False), ("zero_cost.jsonl", True),
                                           ("no-such-log.jsonl", False)])
def test_q_e4_5_a_truncated_or_empty_log_is_the_estimate_never_0(log, finished):
    assert cost(log, finished) == (10.0, "estimate")


def test_q_e4_5_an_unfinished_session_is_charged_at_least_the_fallback():
    assert cost("truncated_with_usage.jsonl", finished=False) == (10.0, "estimate")


def test_q_e4_5_a_session_can_only_raise_its_cost():
    # a forged low result and a forged smaller usage for the same message id change nothing
    expected = (5_000_000 * 3 + 500_000 * 15) / 1e6
    for finished, in_flight in ((True, 0.0), (False, 4.0 * proposer.IN_FLIGHT_SEC / 60)):
        usd, source = cost("forged_low_cost.jsonl", finished)  # unfinished: plus one request in flight
        assert source == "tokens" and usd == pytest.approx(expected + in_flight)


REAL_15 = '{"type":"assistant","message":{"id":"r1","model":"claude-test-1","usage":{"input_tokens":5000000}}}'


@pytest.mark.parametrize("forged", [
    '{"type":"assistant","message":{"id":"y","model":"zzz","usage":{}}}',  # unknown model
    '{"type":"assistant","message":{"id":"y","model":"claude-test-1","usage":{"input_tokens":"a"}}}',  # garbled
    '{"type":"assistant","message":{"id":{"a":1},"model":"claude-test-1","usage":{"input_tokens":[1]}}}',
    '{"type":"assistant","message":{"id":"r1","model":"claude-test-1","usage":{"input_tokens":NaN}}}',
])
def test_q_e4_5_no_line_can_drop_the_token_signal(tmp_path, forged):
    log = tmp_path / "session.jsonl"
    log.write_text("\n".join([REAL_15, forged, '{"type":"result","total_cost_usd":0.5}']) + "\n")
    cfg = support.config(prices=PRICES)
    for finished in (True, False):
        usd, source = proposer.parse_cost(log, cfg, finished=finished)
        assert usd >= 15.0 and source == "tokens"


def test_q_e4_5_an_unknown_model_makes_the_fallback_a_floor():
    # priced at the table's highest prices, about $0.02, and a model missing from the table: EA-23, 07 Q-E4-5
    assert cost("tokens_unknown_model.jsonl") == (10.0, "estimate")


def test_q_e4_5_an_unknown_model_is_priced_at_the_highest_price(tmp_path):
    log = tmp_path / "session.jsonl"
    log.write_text('{"type":"assistant","message":{"id":"m","model":"zzz","usage":{"output_tokens":1000000}}}\n'
                   '{"type":"result"}\n')
    prices = {**PRICES, "cheap": {"input": 0.1, "output": 99.0, "cache_read": 0, "cache_write": 0}}
    assert proposer.parse_cost(log, support.config(prices=prices), finished=True) == (99.0, "tokens")


@pytest.mark.parametrize("line, expected", [
    ('{"type":"result","total_cost_usd":' + "9" * 400 + '}', (1000.0, "cli")),  # capped at 100 x fallback
    ('{"type":"result","total_cost_usd":1e309}', (1000.0, "cli")),
    ('{"type":"result","total_cost_usd":NaN}', (10.0, "estimate")),
    ('{"type":"result","total_cost_usd":"NaN"}', (10.0, "estimate")),
    ('{"type":"result","total_cost_usd":-5}', (10.0, "estimate")),
    ('{"type":"assistant","message":{"id":"x","model":"claude-test-1","usage":{"input_tokens":1e308}}}',
     (1000.0, "tokens")),
    ('{"type":"assistant","message":{"id":"x","model":"claude-test-1","usage":{"input_tokens":' + "9" * 400 + '}}}',
     (1000.0, "tokens")),
])
def test_q_e4_5_crafted_numbers_never_crash_or_reach_the_record(tmp_path, line, expected):
    log = tmp_path / "session.jsonl"
    log.write_text(line + "\n")
    usd, source = proposer.parse_cost(log, support.config(prices=PRICES), finished=False)
    assert (usd, source) == expected
    r = proposer.ProposerResult("s", "m", "t", "t", 1, 0, False, False, "container", usd, source,
                                tmp_path / "session.jsonl")
    assert r.record(tmp_path)["cost_usd"] == usd


def test_q_e4_5_a_result_that_is_not_the_last_line_is_not_finished(tmp_path, ws, key, monkeypatch):
    use_cli(monkeypatch, "exit1")  # a low final result, then exit 1
    result = proposer.run(ws, support.config(), launch(tmp_path))
    assert (result.cost_usd, result.cost_source) == (10.0, "estimate")
    log = tmp_path / "session.jsonl"
    log.write_text('{"type":"result","total_cost_usd":0.5}\nstderr after the result\n')
    seen = proposer._log_costs(log, support.config())
    assert not seen.last_line_is_result


@pytest.mark.parametrize("budget, flag", [(10, "10.00"), (1.234, "1.24"), (0.004, "0.01"), (0.0001, "0.01")])
def test_q_e4_5_the_cli_budget_is_never_0(budget, flag):
    argv = proposer.build_command(support.config(), "p", "s", resume=False, sandbox=False, max_budget_usd=budget)
    assert argv[argv.index("--max-budget-usd") + 1] == flag


def test_q_e4_5_first_and_repair_sessions_are_two_charges():
    assert [cost("with_cli_cost.jsonl"), cost("repair_session.jsonl")] == [(4.1, "cli"), (0.9, "cli")]


def test_q_e4_5_a_zero_fallback_is_refused():
    with pytest.raises(ValueError):
        proposer.parse_cost(LOGS / "zero_cost.jsonl", {"proposer": {"prices": {}, "fallback_cost_usd": 0}},
                            finished=True)


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-6


def test_q_e4_6_repair_resumes_the_same_session_once(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    cfg = support.config(prices={"stand-in-model": PRICES["claude-test-1"]})  # the stand-in's model is priced
    run_dir = tmp_path / "run"
    first = proposer.run(ws, cfg, launch(tmp_path, 1))
    assert "this does not parse(" in (ws.child_dir / "rulebook.py").read_text()
    stage0 = run_dir / "candidates" / "c002" / "stage0" / "check-result.json"
    stage0.parent.mkdir(parents=True)
    leak = {"step": "G0.7", "status": "fail", "code": "leak_task_text", "message": "matches benchmark material",
            "file": "rulebook.py", "line": 3, "key": None, "seconds": 0}
    stage0.write_text(json.dumps([leak], indent=2) + "\n")
    second_launch = launch(tmp_path, 2)
    second = proposer.repair(ws, cfg, second_launch, first.session_id, stage0)

    calls = [json.loads(line)["argv"] for line in (ws.out / "calls.jsonl").read_text().splitlines()]
    assert len(calls) == 2
    assert calls[0][calls[0].index("--session-id") + 1] == first.session_id
    assert "--session-id" not in calls[1] and calls[1][calls[1].index("--resume") + 1] == first.session_id
    assert calls[0][calls[0].index("-p") + 1].startswith(proposer.FIXED_SENTENCE + "\n\n# the task")
    assert calls[1][calls[1].index("-p") + 1] == proposer.REPAIR_PROMPT  # nothing of the finding is added
    assert (ws.out / "check-result.json").read_bytes() == stage0.read_bytes()
    assert json.loads((ws.out / "check-result.json").read_text())[0].keys() == leak.keys()
    rulebook = (ws.child_dir / "rulebook.py").read_text()
    assert "a rule that parses" in rulebook and "this does not parse(" not in rulebook

    r1, r2 = first.record(run_dir), second.record(run_dir)
    assert (r1["log"], r2["log"]) == ("host/c002/proposer/session-1.jsonl", "host/c002/proposer/session-2.jsonl")
    assert (r1["cost_usd"], r1["cost_source"], r2["cost_usd"], r2["cost_source"]) == (0.75, "cli", 0.25, "cli")
    assert r1["isolation_level"] == r2["isolation_level"] == "host_user"
    assert r2["session_id"] == r1["session_id"] and r1["exit_code"] == 0 and not r2["timed_out"]
    assert set(r1) == {"schema_version", "session_id", "model", "started_at", "ended_at", "duration_sec",
                       "exit_code", "timed_out", "launch_failed", "isolation_level", "cost_usd", "cost_source", "log"}

    with pytest.raises(proposer.SessionRefused):  # never a third session
        proposer.repair(ws, cfg, second_launch, first.session_id, stage0)
    assert len((ws.out / "calls.jsonl").read_text().splitlines()) == 2



def test_q_e4_5_a_launch_failure_is_charged_only_a_cost_its_log_holds():
    cfg = support.config(prices=PRICES)
    assert proposer.parse_cost(LOGS / "truncated_timeout.jsonl", cfg, launch_failed=True) is None
    assert proposer.parse_cost(LOGS / "no-such-log.jsonl", cfg, launch_failed=True) is None
    assert proposer.parse_cost(LOGS / "with_cli_cost.jsonl", cfg, launch_failed=True) == (4.1, "cli")


def test_q_e4_5_a_tiny_cost_is_never_recorded_as_0(tmp_path):
    r = proposer.ProposerResult(session_id="s", model="m", started_at="t", ended_at="t", duration_sec=1, exit_code=0,
                                timed_out=False, launch_failed=False, isolation_level="container", cost_usd=0.00001,
                                cost_source="tokens", log=tmp_path / "session-1.jsonl")
    assert r.record(tmp_path)["cost_usd"] == 0.0001


def test_q_e4_4_the_real_process_table_is_never_reached():
    with pytest.raises(AssertionError, match="real process table"):
        proposer._read_processes()
    with pytest.raises(AssertionError, match="real process table"):
        proposer._read_cwds()
    assert proposer._process_table() == {}


def test_q_e4_4_a_process_found_by_search_is_reported_never_killed(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    # a process left in the workspace that the host did not launch (the test keeps its handle)
    stray = subprocess.Popen(["sleep", "30"], cwd=ws.out, start_new_session=True)
    try:
        monkeypatch.setattr(proposer, "_strays", lambda _ws, _since: {stray.pid})
        result = proposer.run(ws, support.config(), launch(tmp_path))
        assert result.launch_failed  # void:proposer_failed, the closest code (03 section 7)
        assert f"were not killed (they were not launched by the host): [{stray.pid}]" in result.log.read_text()
        assert stray.poll() is None  # still alive: the host never kills what it only found by search
    finally:
        stray.kill()
        stray.wait()


def test_q_e4_4_a_leader_reaped_before_the_host_looked_is_never_group_killed(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")

    def reaped(*_args):
        raise ChildProcessError

    signalled = []
    monkeypatch.setattr(proposer.os, "waitid", reaped)
    monkeypatch.setattr(proposer.os, "killpg", lambda pgid, sig: signalled.append(pgid))
    result = proposer.run(ws, support.config(), launch(tmp_path))
    assert signalled == []  # its group id may have been reused
    assert result.launch_failed and result.exit_code is None and "its exit is unknown" in result.log.read_text()


def test_q_e4_4_a_tracked_descendant_that_cannot_be_killed_voids_the_round(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    child = subprocess.Popen(["sleep", "30"])
    try:
        uid, start = os.getuid(), "t-child"
        monkeypatch.setattr(proposer, "_process_table", lambda: {child.pid: (1, uid, start)})
        monkeypatch.setattr(proposer, "_track", lambda tracked, _leader: tracked.setdefault(child.pid, (uid, start)))
        monkeypatch.setattr(proposer, "_strays", lambda _ws, _since: set())
        killed = []
        monkeypatch.setattr(proposer.os, "kill", lambda pid, sig: killed.append(pid))  # the kill has no effect
        monkeypatch.setattr(proposer.time, "sleep", lambda _s: None)
        result = proposer.run(ws, support.config(), launch(tmp_path))
    finally:
        child.kill()
        child.wait()
    assert killed and set(killed) == {child.pid}
    assert result.launch_failed and "outlived it and could not be killed" in result.log.read_text()
    assert result.cost_source == "estimate"  # a voided session did not finish: the fallback is a floor


def test_q_e4_4_a_command_line_naming_the_workspace_is_never_killed(ws, tmp_path, key, monkeypatch):
    bystander = subprocess.Popen(["sh", "-c", "sleep 30", "tail", str(ws.path)])  # e.g. the operator's tail -f
    try:
        use_cli(monkeypatch, "record")
        proposer.run(ws, support.config(), launch(tmp_path))
        assert bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait()


def _ps(rows: list[tuple[int, int, int, str, str]]) -> str:
    return "".join(f"{pid} {ppid} {uid} {stat} {start}\n" for pid, ppid, uid, stat, start in rows)


@pytest.fixture
def synthetic_ps(monkeypatch):
    """The real `_process_table` parser over a synthetic `ps` text (the /proc branch is turned off)."""
    monkeypatch.setattr(proposer, "_process_table", REAL_PROCESS_TABLE)
    real_isdir = os.path.isdir
    monkeypatch.setattr(proposer.os.path, "isdir", lambda p: False if p == "/proc/self" else real_isdir(p))
    killed: list = []
    monkeypatch.setattr(proposer.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(proposer.time, "sleep", lambda _s: None)

    def install(text: str, cwds: str = "") -> list:
        monkeypatch.setattr(proposer, "_read_processes", lambda: text)
        monkeypatch.setattr(proposer, "_read_cwds", lambda: cwds)
        return killed
    return install


def test_q_e4_4_descendants_are_tracked_by_parent_start_time_and_uid(synthetic_ps):
    me, other = os.getuid(), os.getuid() + 1
    synthetic_ps(_ps([(1, 0, 0, "Ss", "t1"), (50, 1, me, "S", "t50"), (100, 50, me, "S", "t100"),
                      (101, 100, me, "S", "t101"), (102, 101, me, "S", "t102"), (103, 100, other, "S", "t103"),
                      (104, 103, me, "S", "t104"), (105, 100, me, "Z", "t105"), (300, 999, me, "S", "t300")]))
    tracked: dict = {}
    proposer._track(tracked, 100)
    # never a process of another uid (103) or below it (104), a zombie (105), or one whose parent is unknown (300)
    assert tracked == {100: (me, "t100"), 101: (me, "t101"), 102: (me, "t102")}


def test_q_e4_4_a_reused_pid_is_not_the_tracked_process(synthetic_ps):
    me = os.getuid()
    synthetic_ps(_ps([(100, 50, me, "S", "t100"), (101, 1, me, "S", "stranger"), (777, 101, me, "S", "t777")]))
    tracked = {100: (me, "t100"), 101: (me, "t101")}
    proposer._track(tracked, 100)
    assert 777 not in tracked and proposer._alive(tracked) == {100}
    assert proposer._kill_tracked(tracked) == [100]  # the kill is stubbed: 100 survives and is reported


@pytest.mark.parametrize("ps", ["", "garbage\n", "  4242  1 S\n", "4242 1 S Mon Nov\n", "4242 1 x S t\n"])
def test_q_e4_4_an_empty_or_garbled_table_never_widens(synthetic_ps, ps):
    killed = synthetic_ps(ps)
    tracked: dict = {}
    proposer._track(tracked, 4242)
    assert tracked == {} and proposer._alive({4242: (os.getuid(), "t")}) == set() and killed == []


def test_q_e4_4_the_host_and_its_ancestors_are_never_killed(synthetic_ps):
    me = os.getuid()
    killed = synthetic_ps(_ps([(os.getpid(), os.getppid(), me, "S", "self"), (os.getppid(), 1, me, "S", "parent")]))
    tracked = {os.getpid(): (me, "self"), os.getppid(): (me, "parent")}
    assert proposer._kill_tracked(tracked) == [] and killed == []


def test_q_e4_4_strays_are_same_uid_processes_started_after_the_session_in_the_workspace(synthetic_ps, monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")  # ps prints UTC; the operator's zone must not matter
    time.tzset()
    try:
        since = time.time()
        utc = lambda t: time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(t))  # noqa: E731
        me = os.getuid()
        synthetic_ps(_ps([(500, 1, me, "S", utc(since - 3600)), (501, 1, me, "S", utc(since + 5)),
                          (502, 1, me, "S", utc(since + 5)), (503, 1, me + 1, "S", utc(since + 5)),
                          (504, 1, me, "S", utc(since - 7200))]),
                     "p500\nfcwd\nn/x/ws/repo\np501\nfcwd\nn/x/wsX\np502\nfcwd\nn/x/ws/out\n"
                     "p503\nfcwd\nn/x/ws/out\np504\nfcwd\nn/x/ws/out\n")
        ws = type("W", (), {"path": Path("/x/ws"), "tmp": Path("/x/ws/tmp")})()
        assert proposer._strays(ws, since) == {502}  # 504 is 2 h older: no time zone makes it "after"
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()


def test_q_e4_4_an_oversized_log_stops_and_voids_the_session(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    monkeypatch.setattr(proposer, "MAX_LOG_BYTES", 100)
    result = proposer.run(ws, support.config(), launch(tmp_path))
    text = result.log.read_bytes()
    assert result.launch_failed and b"log passed 100 bytes" in text
    assert len(text.split(b"\nthe round is void")[0]) <= 100
    assert result.cost_source == "estimate"


def test_q_e4_4_an_oversized_workspace_stops_and_voids_the_session(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "hang")
    monkeypatch.setattr(proposer, "MAX_WRITABLE_BYTES", 1)
    result = proposer.run(ws, support.config(timeout_sec=60), launch(tmp_path))
    assert result.launch_failed and not result.timed_out and result.duration_sec < 30
    assert "writable folders use" in result.log.read_text()
    if (ws.out / "grandchild.pid").exists():  # the watchdog may stop the CLI before it starts its grandchild
        assert _dead(int((ws.out / "grandchild.pid").read_text()))


def test_q_e4_6_the_repair_input_never_follows_a_planted_link(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    victim = tmp_path / "operator-file.txt"
    victim.write_text("keep me\n")
    (ws.out / "check-result.json").symlink_to(victim)
    stage0 = tmp_path / "check-result.json"
    stage0.write_text("[]\n")
    proposer.repair(ws, support.config(), launch(tmp_path, 2), "6f0e0000-0000-4000-8000-000000000001", stage0)
    assert victim.read_text() == "keep me\n"
    assert not (ws.out / "check-result.json").is_symlink() and (ws.out / "check-result.json").read_text() == "[]\n"
    argv = json.loads((ws.out / "calls.jsonl").read_text().splitlines()[0])["argv"]
    assert argv[argv.index("--max-budget-usd") + 1] == "10.00"  # on the repair turn too
    (ws.out / "check-result.json").unlink()
    (ws.out / "check-result.json").mkdir()
    with pytest.raises(proposer.SessionRefused):
        proposer.repair(ws, support.config(), launch(tmp_path / "again", 2), "x", stage0)


def test_q_e4_4_a_container_that_cannot_be_shown_gone_voids_the_round(ws, tmp_path, key, monkeypatch):
    state = tmp_path / "docker-state"
    state.mkdir()
    (state / "stuck").touch()
    monkeypatch.setenv("DOCKER_CONFIG", str(state))
    monkeypatch.setenv("PATH", f"{E4 / 'docker'}{os.pathsep}{os.environ['PATH']}")
    result = proposer.run(ws, support.config(), launch(tmp_path, level="container"))
    assert result.launch_failed and "could not be shown to be gone" in result.log.read_text()
