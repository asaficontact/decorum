"""D1 and D6 of the lifecycle review (02 EA-17, EA-20, EA-27; 05 XP-17, XP-21): `finalists` and `test` on a faux
run, through the tree's real `evaluate.sh`.

The host (`evolve.py finalists` or `test`, a subprocess this test launches) is killed with SIGKILL while its window
runs. Its `evaluate.sh` calls run in their own process groups, so they go on and finish without it. Running the
command again must read those finished calls, not repeat them, and enter their cost in `spend.json` once each: the
ledger entry equals the costs of the call's `results.json`. The audit (`loop/audit.py`) checks every `results.json`
the run owns, `finalists/` included, and fails while a finished call has no entry.

A `STOP` file pauses `finalists` and `test` before their paid calls (exit 0), and they resume once it is removed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from e1_support import BASE_VERSION, EVOLVE_PY, NEVER, SCENARIO_ENV, TASKS, Env, config
from e9_support import add_c_hand, add_candidate, stop_rounds
from loop import audit, hashes
from loop.archive import money, read_json

COST = 0.25


def faux_run(root: Path) -> tuple[Env, dict]:
    """A faux run after init and a 2-pass noise run, two flagged versions and a stopped round; every faux trial
    costs $0.25 and passes, except the base's two never-passed tasks (the rewards file, cli.md 6.2); `c-hand`
    exists in the tree."""
    env = Env(root, None, config(root, backend="faux"), {"seed": 3}, faux=True)
    rewards = root / "rewards.json"
    base = hashes.hash_version(env.tree / "decorum" / "evolver_prompt" / "versions" / BASE_VERSION)  # c000
    passing = {t: [{"reward": 1, "cost_usd": COST}] * 3 for t in TASKS}
    rewards.write_text(json.dumps({"*": passing, base: {**passing, **{t: [{"reward": 0, "cost_usd": COST}] * 3
                                                                       for t in NEVER}}}))
    extra = {"DECORUM_FAUX_REWARDS": str(rewards)}
    for command, args in (("init", ["--config", str(env.config_path)]), ("noise", [])):
        done = env.evolve_proc(command, *args, env=extra)
        assert done.returncode == 0, done.stderr
    add_candidate(env, "c001", fresh={t: "1" for t in TASKS},
                  files={"playbook/lead.md": "Delegate the tests to a tester subagent.\n"})
    add_candidate(env, "c002", fresh={t: "1" for t in TASKS[:15]} | {t: "0" for t in TASKS[15:]},
                  files={"playbook/lead.md": "Delegate each part of the change to a subagent.\n"})
    stop_rounds(env)
    add_c_hand(env)
    return env, extra


def host(env: Env, command: str, extra: dict) -> subprocess.Popen:
    argv = [sys.executable, str(EVOLVE_PY), command, "--run", str(env.run_dir)]
    full = {**os.environ, SCENARIO_ENV: str(env.scenario_path), "PYTHONDONTWRITEBYTECODE": "1", **extra}
    return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=full, cwd=env.root)


def kill_mid_window(env: Env, command: str, folder: str, extra: dict) -> None:
    """Start the host, SIGKILL it (only it) once the first call of its window has written results.json, then wait
    for the orphaned calls to finish."""
    calls = env.run_dir / "finalists" / folder
    proc = host(env, command, extra)
    deadline = time.time() + 120
    while not list(calls.glob("*/results.json")) and proc.poll() is None and time.time() < deadline:
        time.sleep(0.01)
    assert proc.poll() is None, f"{command} ended before the kill: {proc.communicate()}"
    proc.kill()
    proc.wait()
    while time.time() < deadline:  # the calls of the window run on without the host
        found = list(calls.glob("*/results.json"))
        if found and all(_complete(p) for p in found) and _quiet(calls):
            return
        time.sleep(0.1)
    raise AssertionError("the orphaned calls did not finish")


def _complete(path: Path) -> bool:
    try:
        return read_json(path)["complete"] is True
    except (OSError, ValueError, KeyError):
        return False


def _quiet(calls: Path, seconds: float = 1.0) -> bool:
    """No results.json under `calls` changed in the last `seconds` (a call that had not started yet never will)."""
    newest = max((p.stat().st_mtime for p in calls.rglob("results.json")), default=0)
    return time.time() - newest > seconds


def ledger_of(env: Env, folder: str) -> dict[str, dict]:
    return {e["ref"]: e for e in read_json(env.run_dir / "spend.json")["entries"]
            if e["ref"].startswith(f"finalists/{folder}/")}


def check_charged_once(env: Env, folder: str) -> None:
    entries = read_json(env.run_dir / "spend.json")["entries"]
    assert len({e["id"] for e in entries}) == len(entries)
    ledger = ledger_of(env, folder)
    found = sorted((env.run_dir / "finalists" / folder).glob("*/results.json"))
    assert found and sorted(ledger) == sorted(str(p.relative_to(env.run_dir)) for p in found)
    for path in found:
        results = read_json(path)
        trials = [t for a in results["attempts"] for t in a["trials"]]
        entry = ledger[str(path.relative_to(env.run_dir))]
        assert entry["usd"] == money(sum(t["cost_usd"] for t in trials)) == money(COST * len(trials))
        assert entry["trials"] == len(trials)


def test_killed_host_resumes_and_charges_every_finished_call_once(tmp_path):
    env, extra = faux_run(tmp_path)
    kill_mid_window(env, "finalists", "validation", extra)
    assert not ledger_of(env, "validation")  # the host died before it charged anything
    assert any("finalists/validation/" in p and "no ledger entry" in p for p in audit.ledger_problems(env.run_dir))
    done = env.evolve_proc("finalists", env=extra)
    assert done.returncode == 0, done.stderr
    assert (env.run_dir / "finalists" / "plan.json").is_file()
    check_charged_once(env, "validation")
    assert audit.ledger_problems(env.run_dir) == []

    kill_mid_window(env, "test", "test", extra)
    assert any("finalists/test/" in p for p in audit.ledger_problems(env.run_dir))
    done = env.evolve_proc("test", env=extra)
    assert done.returncode == 0, done.stderr
    check_charged_once(env, "test")
    assert audit.ledger_problems(env.run_dir) == []
    before = read_json(env.run_dir / "spend.json")
    assert env.evolve_proc("report", env=extra).returncode == 0
    assert read_json(env.run_dir / "spend.json")["entries"] == before["entries"]  # charged once, not again


def test_a_stop_file_pauses_finalists_and_test_before_their_calls(tmp_path):
    env, extra = faux_run(tmp_path)
    (env.run_dir / "STOP").write_text("schedule date\n")
    done = env.evolve_proc("finalists", env=extra)
    assert done.returncode == 0 and "STOP file" in done.stderr + done.stdout
    assert not (env.run_dir / "finalists" / "validation").exists()
    assert not (env.run_dir / "finalists" / "plan.json").exists()
    (env.run_dir / "STOP").unlink()
    assert env.evolve_proc("finalists", env=extra).returncode == 0
    (env.run_dir / "STOP").write_text("schedule date\n")
    done = env.evolve_proc("test", env=extra)
    assert done.returncode == 0 and "STOP file" in done.stderr + done.stdout
    assert not (env.run_dir / "finalists" / "test").exists()
    assert read_json(env.run_dir / "finalists" / "plan.json")["test"]["completed_at"] is None
    (env.run_dir / "STOP").unlink()
    assert env.evolve_proc("test", env=extra).returncode == 0
    assert read_json(env.run_dir / "finalists" / "plan.json")["test"]["completed_at"]
    assert audit.ledger_problems(env.run_dir) == []
