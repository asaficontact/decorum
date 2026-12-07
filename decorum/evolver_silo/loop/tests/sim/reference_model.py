"""The reference model of the simulations (`03` section 8, D10): `reference_model.yaml` read into plain data.

Shared by the acceptance simulation (WE2.10) and the minimum-detectable-effect simulation (WE2.11, `mde.py`).
Every draw takes a `random.Random` the caller seeded, so the same seed gives the same figures.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path

import yaml

PATH = Path(__file__).resolve().parent / "reference_model.yaml"


@dataclass(frozen=True)
class Task:
    id: str
    cls: str  # stable_pass | stable_fail | flaky
    p: float | None  # fixed pass probability; None for a flaky task (drawn per run)
    p_range: tuple[float, float] | None  # U(lo, hi) of a flaky task


@dataclass(frozen=True)
class ReferenceModel:
    tasks: tuple[Task, ...]
    candidates: dict  # name -> {task id: p}
    mde: dict  # the `mde` block of the file

    def draw_parent(self, rng: random.Random) -> dict[str, float]:
        """One simulated run's parent: task id -> pass probability (a flaky task's p drawn once)."""
        return {t.id: t.p if t.p is not None else rng.uniform(*t.p_range) for t in self.tasks}

    def candidate(self, name: str, parent: dict[str, float]) -> dict[str, float]:
        """A candidate's pass probabilities: the parent's, with the candidate's listed tasks replaced."""
        changes = self.candidates[name]
        return {t: changes.get(t, p) for t, p in parent.items()}

    def draw_task(self, rng: random.Random) -> tuple[Task, float]:
        """One task drawn uniformly from the model's tasks, with its pass probability for this draw."""
        task = self.tasks[rng.randrange(len(self.tasks))]
        return task, task.p if task.p is not None else rng.uniform(*task.p_range)


def load(path: str | Path = PATH) -> ReferenceModel:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    classes = data["classes"]
    tasks = []
    for entry in data["tasks"]:
        spec = classes[entry["class"]]
        p_range = tuple(spec["p_uniform"]) if "p_uniform" in spec else None
        tasks.append(Task(entry["id"], entry["class"], spec.get("p"), p_range))
    candidates = {str(name): dict(changes or {}) for name, changes in data["candidates"].items()}
    return ReferenceModel(tuple(tasks), candidates, data["mde"])
