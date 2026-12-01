"""Schema 2 trial folders for the reader tests of M5 (Q-M5-1 to Q-M5-3), staged as Pier jobs in a temporary folder.

Where the trials come from:

  * CONTRACT_JOBS: the trial fixtures frozen at MC (decorum/evolver/contracts/fixtures/trial-*, layouts.md 8.6), read
    in place and never copied into the repository a second time (regenerated from the real kernel at M4, W4.1).
  * fixtures/pier-jobs/<job>/<trial>/: whole job folders dropped in as they are, written by build_fixtures.py (this
    folder): three trials of the real kernel on v000-base with the faux provider (smoke, deadlock, and smoke with
    two --set rule values that give a refusal and three deferrals), the trial folder of the M4 Docker smoke (Q-M5-6)
    and one trimmed, redacted real trial. Each schema 2 trial has one hand-checked expected/<job>--<trial>.json and
    every test of this folder runs on it too. A schema 2 trial without an expectation file fails
    test_every_staged_trial_has_an_expectation_and_every_expectation_a_trial.

Staging pins what the legacy snapshots pin (legacy/legacy_snapshots.py): every modification time is FIXED_MTIME, and
the named datasets are read from fixtures/datasets/.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
CONTRACT_FIXTURES = REPO / "decorum" / "evolver" / "contracts" / "fixtures"
TRACE_SCHEMA = REPO / "decorum" / "kernel" / "test" / "trace.schema.json"
DROPPED_JOBS = HERE / "fixtures" / "pier-jobs"
DATASETS = HERE / "fixtures" / "datasets"
EXPECTED = HERE / "expected"
FIXED_MTIME = 1793491200  # 2026-11-01T00:00:00Z, as in the legacy snapshots

TASK_A = "instance_fixture__alpha-1111111111111111111111111111111111111111-v0000000000000000000000000000000000000000"
TASK_B = "instance_fixture__beta-2222222222222222222222222222222222222222-v0000000000000000000000000000000000000000"


def trial_name(task: str, suffix: str) -> str:
    """Pier's local trial folder name: the first 32 characters of the task id and 7 random ones (layouts.md 8.1)."""
    return f"{task[:32]}__{suffix}"


# job -> (job config source, {trial folder name: contract fixture folder}). The two jobs are one attempt per task each:
# a passed trial and a rule-invalid one, then a failed trial and one that never produced a summary.
CONTRACT_JOBS: dict[str, tuple[Path, dict[str, Path]]] = {
    "fixture-2-20261202T100000Z": (
        CONTRACT_FIXTURES / "job-config.json",
        {
            trial_name(TASK_A, "Decisn1"): CONTRACT_FIXTURES / "trial-decisions",
            trial_name(TASK_B, "RuleEr1"): CONTRACT_FIXTURES / "trial-rule-error",
        },
    ),
    "fixture-2b-20261202T120000Z": (
        CONTRACT_FIXTURES / "job-config.json",
        {
            trial_name(TASK_A, "Failed1"): CONTRACT_FIXTURES / "trial-failed",
            trial_name(TASK_B, "NoSumm1"): CONTRACT_FIXTURES / "trial-no-summary",
        },
    ),
}
# The Prime job result of layouts.md 9.2 (`{ started_at, finished_at, n_total_trials, stats }`); the contract fixtures
# hold none, so staging writes this one for each contract job.
JOB_RESULT = {"started_at": "2026-12-02T09:58:00Z", "finished_at": "2026-12-02T12:00:00Z", "n_total_trials": 2, "stats": {}}


def stage(dest: Path) -> Path:
    """A jobs folder (dest/schema2/pier-jobs) holding the contract jobs and every dropped-in job, with every
    modification time set to FIXED_MTIME; returns dest/schema2."""
    root = dest / "schema2"
    jobs = root / "pier-jobs"
    jobs.mkdir(parents=True)
    for job, (config, trials) in CONTRACT_JOBS.items():
        (jobs / job).mkdir()
        cfg = json.loads(config.read_text())
        (jobs / job / "config.json").write_text(json.dumps({**cfg, "job_name": job}, indent=2) + "\n")
        (jobs / job / "result.json").write_text(json.dumps(JOB_RESULT, indent=2) + "\n")
        for name, src in trials.items():
            shutil.copytree(src, jobs / job / name)
    if DROPPED_JOBS.is_dir():
        for job in sorted(p for p in DROPPED_JOBS.iterdir() if p.is_dir()):
            shutil.copytree(job, jobs / job.name)
    shutil.copytree(DATASETS, root / "datasets")
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in [*filenames, *dirnames]:
            os.utime(Path(dirpath) / name, (FIXED_MTIME, FIXED_MTIME))
    os.utime(root, (FIXED_MTIME, FIXED_MTIME))
    return root


def trials(root: Path) -> list[tuple[str, str]]:
    """(job, trial) of every trial folder of a staged jobs folder."""
    out = []
    for job in sorted(p for p in (root / "pier-jobs").iterdir() if p.is_dir()):
        for t in sorted(p for p in job.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if (t / "config.json").is_file():
                out.append((job.name, t.name))
    return out


def expectations() -> list[dict]:
    """Every hand-written expectation (expected/<job>--<trial>.json), with its file name."""
    return [{**json.loads(p.read_text()), "_file": p.name} for p in sorted(EXPECTED.glob("*.json"))]


def schema_validator(ref: str):
    """A jsonschema validator for one definition of trace.schema.json (`event` or `summary`)."""
    import jsonschema

    schema = json.loads(TRACE_SCHEMA.read_text())
    return jsonschema.Draft202012Validator({"$schema": schema.get("$schema"), "$defs": schema["$defs"], "$ref": f"#/$defs/{ref}"})
