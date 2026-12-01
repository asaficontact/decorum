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
from loop import proposer, workspace

E4 = LOOP_FIXTURES / "e4"
LOGS = E4 / "logs"
KEY = "sk-proposer-test-value"
PRICES = {"claude-test-1": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75}}
ALLOW_LIST = {"PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "DECORUM_NODE_MODULES", "ANTHROPIC_API_KEY",
              "CLAUDE_CONFIG_DIR"}  # 02 EA-32 a, spelled out here independently of proposer.ALLOW_LIST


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


def launch(tmp_path: Path, n: int = 1, *, level: str = "host_user", trial: str = "MOONSHOT_API_KEY=sk-trial\n",
           phase: str = "rounds") -> proposer.Launch:
    tmp_path.mkdir(parents=True, exist_ok=True)
    env_file = tmp_path / "trial.env"
    env_file.write_text(trial)
    return proposer.Launch(level=level, log=tmp_path / "run" / "host" / "c002" / "proposer" / f"session-{n}.jsonl",
                           phase=phase, node_modules=tmp_path / "node_modules", trial_env_file=env_file)


def use_cli(monkeypatch, variant: str) -> None:
    monkeypatch.setenv("PATH", f"{E4 / 'cli' / variant}{os.pathsep}{os.environ['PATH']}")


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-2


@pytest.mark.parametrize("level", ["host_user", "container"])
def test_q_e4_2_only_the_allow_list_with_synthetic_home_and_tmpdir(ws, tmp_path, key, monkeypatch, level):
    planted = {"MOONSHOT_API_KEY": "sk-trial-planted", **{f"OPERATOR_VAR_{i}": f"operator-{i}" for i in range(10)}}
    for k, v in planted.items():
        monkeypatch.setenv(k, v)
    env = proposer.build_env(support.config(), ws, launch(tmp_path, level=level))
    assert set(env) == ALLOW_LIST == set(proposer.ALLOW_LIST)
    assert not set(planted.values()) & set(env.values())
    assert env["ANTHROPIC_API_KEY"] == KEY
    if level == "host_user":
        assert (env["HOME"], env["TMPDIR"]) == (str(ws.home), str(ws.tmp))
        assert env["DECORUM_NODE_MODULES"] == str(tmp_path / "node_modules")
    else:
        assert (env["HOME"], env["TMPDIR"], env["DECORUM_NODE_MODULES"]) == ("/work/home", "/work/tmp",
                                                                             "/deps/node_modules")
        assert str(tmp_path) not in "".join(env.values())
    config_dir = Path(env["CLAUDE_CONFIG_DIR"])
    if level != "host_user":
        config_dir = ws.path / config_dir.relative_to("/work")
    assert config_dir == ws.home / ".claude" and config_dir.is_dir() and not any(config_dir.iterdir())


def test_q_e4_2_the_session_sees_only_the_allow_list(ws, tmp_path, key, monkeypatch):
    monkeypatch.setenv("MOONSHOT_API_KEY", "sk-trial-planted")
    use_cli(monkeypatch, "record")
    proposer.run(ws, support.config(), launch(tmp_path))
    seen = set(json.loads((ws.out / "calls.jsonl").read_text().splitlines()[0])["env"])
    assert seen - {"__CF_USER_TEXT_ENCODING"} <= ALLOW_LIST  # macOS adds that one name to every process


@pytest.mark.parametrize("trial", ["MOONSHOT_API_KEY=sk-proposer-test-value\n",
                                   "export OTHER_KEY='sk-proposer-test-value' # same value\n",
                                   "ANTHROPIC_API_KEY=sk-a-trial-key\n"])
def test_q_e4_2_a_collision_with_the_trial_env_file_refuses_before_any_session(ws, tmp_path, key, monkeypatch,
                                                                              trial):
    use_cli(monkeypatch, "record")
    lt = launch(tmp_path, trial=trial)
    with pytest.raises(proposer.EnvironmentRefused):
        proposer.run(ws, support.config(), lt)
    assert not (ws.out / "calls.jsonl").exists() and not lt.log.exists()


def test_q_e4_2_a_missing_key_or_trial_env_file_refuses(ws, tmp_path, monkeypatch):
    monkeypatch.delenv("DECORUM_PROPOSER_API_KEY", raising=False)
    with pytest.raises(proposer.EnvironmentRefused, match="not set"):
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
    assert "written before the timeout" in (ws.child_dir / "rulebook.yaml").read_text()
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
    name, net = "decorum-proposer-t1-c002", "decorum-net-t1-c002"
    assert ["network", "create", "--internal", net] in argvs[:at]
    assert argvs[at + 1] == ["kill", name]  # the timeout stops the container by name
    after = argvs[at + 2:]
    assert ["rm", "-f", name] in after and ["rm", "-f", "decorum-egress-t1-c002"] in after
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
    assert not proposer.proposer_unavailable(None, first)  # void:proposer_failed, the run goes on
    second = proposer.run(ws, support.config(), launch(tmp_path / "next", 1))
    assert second.launch_failed
    assert proposer.proposer_unavailable(proposer.PROPOSER_FAILED, second)  # two in a row: proposer_unavailable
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


@pytest.mark.parametrize("log, finished", [("tokens_unknown_model.jsonl", True), ("truncated_timeout.jsonl", False),
                                           ("zero_cost.jsonl", True), ("no-such-log.jsonl", False)])
def test_q_e4_5_unknown_model_truncated_or_empty_log_is_the_estimate_never_0(log, finished):
    assert cost(log, finished) == (10.0, "estimate")


def test_q_e4_5_an_unfinished_session_is_charged_at_least_the_fallback():
    assert cost("truncated_with_usage.jsonl", finished=False) == (10.0, "estimate")


def test_q_e4_5_a_session_can_only_raise_its_cost():
    # a forged low result and a forged smaller usage for the same message id change nothing
    expected = (5_000_000 * 3 + 500_000 * 15) / 1e6
    for finished in (True, False):
        usd, source = cost("forged_low_cost.jsonl", finished)
        assert source == "tokens" and usd == pytest.approx(expected)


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
    cfg = support.config()
    run_dir = tmp_path / "run"
    first = proposer.run(ws, cfg, launch(tmp_path, 1))
    assert "this does not compile" in (ws.child_dir / "rules" / "task.verify.ts").read_text()
    stage0 = run_dir / "candidates" / "c002" / "stage0" / "check-result.json"
    stage0.parent.mkdir(parents=True)
    leak = {"step": "G0.7", "status": "fail", "code": "leak_task_text", "message": "matches benchmark material",
            "file": "rules/task.verify.ts", "line": 3, "key": None, "seconds": 0}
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
    assert "export default" in (ws.child_dir / "rules" / "task.verify.ts").read_text()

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


def test_q_e4_4_a_process_that_outlives_the_session_is_killed(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "linger")
    result = proposer.run(ws, support.config(), launch(tmp_path))
    assert not result.launch_failed and result.cost_source == "cli"
    time.sleep(4)
    assert not (ws.out / "late.md").exists()  # the setsid daemon was found by the workspace path and killed


def test_q_e4_4_a_process_that_cannot_be_killed_voids_the_round(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    child = subprocess.Popen(["sleep", "30"])
    try:
        monkeypatch.setattr(proposer, "_strays", lambda _ws, _since: {child.pid})
        monkeypatch.setattr(proposer.signal, "SIGKILL", 0)  # signal 0 kills nothing: the process survives
        monkeypatch.setattr(proposer.time, "sleep", lambda _s: None)
        result = proposer.run(ws, support.config(), launch(tmp_path))
    finally:
        child.kill()
        child.wait()
    assert result.launch_failed  # void:proposer_failed, the closest code (03 section 7)
    assert result.cost_source == "estimate"  # a voided session did not finish: the fallback is a floor
    assert "outlived" in result.log.read_text()


def test_q_e4_4_a_command_line_naming_the_workspace_is_never_killed(ws, tmp_path, key, monkeypatch):
    bystander = subprocess.Popen(["sh", "-c", "sleep 30", "tail", str(ws.path)])  # e.g. the operator's tail -f
    try:
        use_cli(monkeypatch, "linger")
        proposer.run(ws, support.config(), launch(tmp_path))
        assert bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait()


def test_q_e4_4_descendants_are_tracked_by_parent_and_start_time(monkeypatch):
    table = {1: (0, "t1"), 50: (1, "t50"), 100: (50, "t100"), 101: (100, "t101"), 102: (101, "t102"),
             200: (1, "t200"), 300: (999, "t300")}
    monkeypatch.setattr(proposer, "_process_table", lambda: table)
    tracked: dict[int, str] = {}
    proposer._track(tracked, 100)
    assert tracked == {100: "t100", 101: "t101", 102: "t102"}  # never a process whose parent is unknown (300)
    table[101] = (1, "reused")  # the pid now belongs to another process
    assert proposer._alive(tracked) == {100, 102}


def test_q_e4_4_the_host_and_its_ancestors_are_never_killed(monkeypatch):
    killed = []
    monkeypatch.setattr(proposer.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(proposer.time, "sleep", lambda _s: None)
    proposer._kill_all(lambda: {os.getpid(), os.getppid(), 1})
    assert killed == []


def test_q_e4_4_an_oversized_log_stops_and_voids_the_session(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "record")
    monkeypatch.setattr(proposer, "MAX_LOG_BYTES", 100)
    result = proposer.run(ws, support.config(), launch(tmp_path))
    text = result.log.read_bytes()
    assert result.launch_failed and b"log passed 100 bytes" in text
    assert len(text.split(b"the round is void")[0]) <= 100
    assert result.cost_source == "estimate"


def test_q_e4_4_an_oversized_workspace_stops_and_voids_the_session(ws, tmp_path, key, monkeypatch):
    use_cli(monkeypatch, "hang")
    monkeypatch.setattr(proposer, "MAX_WRITABLE_BYTES", 1)
    result = proposer.run(ws, support.config(timeout_sec=60), launch(tmp_path))
    assert result.launch_failed and not result.timed_out and result.duration_sec < 30
    assert "writable folders use" in result.log.read_text()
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
