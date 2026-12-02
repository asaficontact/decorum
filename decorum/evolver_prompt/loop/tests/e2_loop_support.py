"""Shared set-up of the loop-level E2 tests (07 section 3, E2): scenarios built over the E1 defaults, and a run
that has had its noise run, cloned per case so the noise run is paid for once."""

from __future__ import annotations

import copy

from e1_support import ACTIVATION, BASE_SCENARIO, BASE_VERSION, EXPECTED, NEVER, NO_ACTIVATION, TASKS, Env, config, \
    scenario
from loop import select as selection

ALWAYS = TASKS[2:]
SEED = 20261201  # run.seed of the test configuration


def scen(versions: dict | None = None, **overrides) -> dict:
    """The default scenario (the base never passes NEVER; a child passes everything with the plan's signature)
    with per-version knobs merged in (`tasks` merged task by task) and other keys replaced."""
    data = scenario(**overrides)
    merged = copy.deepcopy(BASE_SCENARIO["versions"])
    for name, knobs in (versions or {}).items():
        entry = merged.setdefault(name, {})
        tasks = {**entry.get("tasks", {}), **knobs.get("tasks", {})}
        entry.update({k: v for k, v in knobs.items() if k != "tasks"})
        if tasks:
            entry["tasks"] = tasks
    data["versions"] = merged
    return data


def all_always_flip() -> dict:
    """Every always-task sentinel of every round is a rule error (in lead mode a valid failed trial, the fake's
    rule-error knob): the drift trigger `flips` fires."""
    return {"eval/sentinel-1": {"rule_error_on": [[t, 1] for t in ALWAYS]}}


def sentinel_picks(always: list[str], rounds: int, n: int = 3) -> list[list[str]]:
    """The always-task sentinels of `rounds` successive rounds of one parent (SENT-1, SENT-2)."""
    order = selection.sentinel_order(TASKS, SEED)
    cursor, picks = 0, []
    for _ in range(rounds):
        _, chosen, cursor = selection.pick_sentinels(order, always, [], cursor, n_always=n)
        picks.append(chosen)
    return picks


def template(root, max_rounds: int = 1, data: dict | None = None, **cfg) -> Env:
    """A run after `init` and the noise run, on the default scenario unless `data` is given (subprocesses, so no
    monkeypatch is needed)."""
    env = Env(root, None, config(root, stop={"max_rounds": max_rounds}, **cfg), data or scenario(), run="template")
    for command in ("init", "noise"):
        done = env.evolve_proc(command, *(["--config", str(env.config_path)] if command == "init" else []))
        assert done.returncode == 0, done.stderr
    return env


__all__ = ["ACTIVATION", "ALWAYS", "BASE_VERSION", "EXPECTED", "NEVER", "NO_ACTIVATION", "TASKS", "all_always_flip",
           "scen", "sentinel_picks", "template"]
