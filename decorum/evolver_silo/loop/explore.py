"""`loop/explore.py`: the owner's explore runs of the Evolver (`evolve-start.sh`, `evolve-continue.sh`).

An explore run (`run.kind: explore`) evolves one version on one dataset file for as many rounds as the owner asks,
outside the preregistered protocol: no order gate, no signatures, no VALIDATION or TEST split. Everything a round
does is the Evolver's own code; this module only builds the run and drives `evolve.py`'s commands in process:

    start     build the run configuration from a base yaml and the flags, create the run folder (the checks of
              `evolve.py init`, `evolve._create_run`, the `evaluate.sh --dry-run` pre-flight), then the base:
              `noise.passes` real base passes of Silo-Bench team runs (`evolve.py noise`); then `--rounds` rounds
              exactly as `continue` runs them; last the reports. This arm refuses `--base-results`: phase 1's trials
              are forum trials of the Decorum kernel, not team runs (docs/PRDs/evolver-silo/PLAN.md).
    continue  `evolve.py raise-cap` when `--budget-usd` is above the cap, the base if it was cut short, then
              `evolve.py run --rounds N` (which first finishes a round left mid-way), then the reports. With
              `--retest cNNN` the first of the N rounds re-tests a void candidate's proposal (`evolve.py run
              --retest`): no proposer session, the rest of the round as usual.

The round settings (`--full-attempts N`, `--no-canary`, `--canary`, and continue's `--proposer-service-tier T`) live
in `host/explore/settings.json` (`loop/explore_settings.py`): start sets them, continue changes them for the rounds
started from then on. An explore run has no fresh pass: a flagged child is scored on its own full pass
(`decisions.own_full_score`).

Before the paid steps, the credit check (`loop/credits.py`): one tiny request per (provider, key) of the run's trial
models and proposer model, once before a base pass run for real and again before every round (`evolve.before_each_round`);
no credits or a refused key stop the command with exit 2 before anything is spent. `--skip-credit-check` skips it.

The run folder is `decorum/evolver_silo/runs/explore-<UTC stamp>/` by default (a plain run id, so every `evolve.py`
command, `status` included, works on it); the reports are rebuilt from the run folder each time:
`<run>/report/round-<n>.md` (and `round-<n>.diff`) and `<run>/report/summary.md`.

    python decorum/evolver_silo/loop/explore.py start [--version <version>] --dataset <name|path> [options]
    python decorum/evolver_silo/loop/explore.py continue --run <dir> --rounds N [--budget-usd X] [--retest cNNN]
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import copy
import dataclasses
import math
import os
import re
import shutil
import sys
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import yaml

import collect
from loop import credits, dataset_file, evolve, explore_settings, gates, hashes, paths, replay
from loop import proposer as proposer_lib
from loop import select as selection
from loop.archive import Archive, ArchiveError, read_json, write_json_atomic, write_text_atomic
from loop.backend import git_head, trial_models

EVOLVER = paths.OWN
TREE = paths.TREE
DEFAULT_CONFIG = EVOLVER / "loop" / "configs" / "pilot.yaml"
SMOKE_SCENARIO = EVOLVER / "loop" / "fake" / "scenarios" / "explore_smoke.yaml"
SCENARIO_ENV = "DECORUM_FAKE_SCENARIO"
# The team has no default model on a real backend: `--model` names it (`local/<served model>`, `scripted/scripted`).
# The fake backend's trials name `loop.fake.backend.MODELS`.
FAKE_MODEL = "local/fake-team"
DEFAULT_THINKING = "on"
# Every provider's key is the one variable the launcher reads (silo/run_silo.py; proposer.PROVIDER_KEYS).
LAUNCHER_KEYS = {provider: proposer_lib.TRIAL_KEY for provider in proposer_lib.PROVIDER_KEYS}
# The ASSUMED cost of one team run. A local model server is free, so this only sizes the caps and the default budget;
# with prices set (--usd-per-mtok-in/out) give the real figure (a Luna team run of 30 rounds was about $0.06).
DEFAULT_TRIAL_COST_USD = 0.10
DEFAULT_PROPOSER_CAP_USD = 10.0
DEFAULT_PARALLEL = 4  # --backend local: team runs at once on the model server(s); each is five agents
MAX_DEFAULT_PARALLEL = 100  # --backend fake: the default is tasks x full attempts, at most this
# `--<flag>` of evolve-start.sh -> the key of the run's `trials` block (proposer.TRIAL_SETTINGS -> a launcher variable).
TRIAL_FLAGS = ("api_base", "max_rounds", "temperature", "top_p", "top_k", "max_tokens", "context_limit",
               "agent_threads", "extra_body", "runs_per_endpoint", "slots_dir", "usd_per_mtok_in",
               "usd_per_mtok_out", "scripted_pass_rate", "tasks_dir", "silo_bench_dir", "python")
CAP_MARGIN = 1.5  # a stage cap is its planned trials x the trial cost x this margin
CANARY_TRIALS = 3  # two treatment tasks and one preservation task (PRES-1, G1.1)
CONFIRM_TRIALS = 3  # at most the treatment tasks again plus a retry (G3.1); an upper bound for the estimate
BACKENDS = ("local", "fake")
PROPOSERS = ("codex", "fake")
RUN_PREFIX = "explore-"
STAMP = "%Y%m%d-%H%M%S"
EXPLORE_DIR = ("host", "explore")  # this module's own records in the run folder
OUTCOME_WORDS = {"flagged": "accepted (flagged)", "rejected": "rejected", "void": "void"}
SELECTION_WHY = {
    "top": "the highest-scoring version among the base and the flagged versions (SEL-5)",
    "top_stalled": "the top version is stalled (its last judged children were rejected), so the best other "
                   "version within the stall window that still has target tasks (never-passed; with "
                   "gates.flaky_targets also flaky) (SEL-3, SEL-5)",
    "all_stalled": "every candidate within the stall window is stalled, so the top version again (SEL-5)",
    "top_exhausted": "the top version has no target task left (never-passed; with gates.flaky_targets also flaky), so "
                     "the best version that has one (SEL-4)",
    "no_never_tasks": "no version has a target task left (never-passed; with gates.flaky_targets also flaky): the run "
                      "stops (SEL-6)",
    "retest": "a re-test (`evolve-continue.sh --retest`): the parent of the void candidate whose proposal is measured "
              "again",
}
CREDIT_CHECK = credits.check  # (cfg, env_file) -> credits.Result; tests replace it


class ExploreError(Exception):
    """The explore command cannot run as asked (exit 2); nothing paid has started."""


# ------------------------------------------------------------------------------------------------ resolution
def run_dir_of(arg: str | Path) -> Path:
    """A run folder `<tree>/decorum/evolver_silo/runs/<id>` (`evolve._run_dir`; exit 2 otherwise)."""
    return evolve._run_dir(str(arg))


def resolve_dataset(tree: Path, value: str) -> Path:
    """`--dataset`: a dataset file path (absolute, or relative to the working directory or the tree), else a name
    under this arm's `splits/` (with or without `.json`), where `silo/make_datasets.py` writes them."""
    for candidate in (Path(value).expanduser(), tree / value):
        if candidate.is_file():
            return candidate.resolve()
    named = paths.splits(tree) / (value if value.endswith(".json") else f"{value}.json")
    if named.is_file():
        return named.resolve()
    raise ExploreError(f"--dataset {value}: no such dataset file, and no {named.relative_to(tree)}")


def dataset_value(tree: Path, path: Path) -> str:
    """`datasets.evolve` as the run records it: relative to the tree root when inside it (a path with a `/`, so
    `dataset_file.is_path` reads it as a file), else absolute."""
    try:
        return str(path.resolve().relative_to(tree.resolve()))
    except ValueError:
        return str(path.resolve())


def resolve_version(tree: Path, value: str) -> Path:
    """`--version`: a Silo version folder (`rulebook.py`, `wiring.json`, `manifest.json`): a name under this arm's
    `versions/`, or a path (relative to the tree or not)."""
    candidates = [tree / paths.VERSIONS_REL / value] if "/" not in value else []
    candidates += [Path(value).expanduser(), tree / value]
    for candidate in candidates:
        if all((candidate / name).is_file() for name in (paths.MANIFEST, *paths.VERSION_ENTRIES)):
            return candidate.resolve()
    raise ExploreError(f"--version {value}: no Silo version folder (manifest.json, rulebook.py, wiring.json) under "
                       f"{paths.VERSIONS_REL}/ or at that path")


def task_text_root(tree: Path) -> Path | None:
    """Kept for the callers: the rules Evolver looks for the SWE-bench Pro task clone here. This arm's task folders
    are `SILO_TASKS_DIR`, else `decorum/evolver_silo/tasks/` (`paths.tasks`); nothing has to be found."""
    return None


def provider_key(model: str) -> str | None:
    provider = model.split("/", 1)[0]
    return getattr(proposer_lib, "PROVIDER_KEYS", {}).get(provider) or LAUNCHER_KEYS.get(provider)


# --------------------------------------------------------------------------------------------------- money
def sentinels(cfg: dict) -> int:
    return int(cfg["gates"]["sentinels_treatment"]) + int(cfg["gates"]["sentinels_always"])


def round_trials(cfg: dict, n_tasks: int, full_attempts: int = 1, canary: bool = True) -> int:
    """The trials one round can run up to RECORD when it goes the whole way: canary (unless `--no-canary`), full
    pass (`full_attempts` x the tasks), parent sentinels and the confirmation (at `full_attempts` 1 only: with N >= 2
    the decision judges the N attempts). An explore run has no fresh pass (a flagged child is scored on its own full
    pass) and no drift re-run of the parent (its sentinels only monitor)."""
    confirm = evolve.explore_round_shape({"full_attempts": full_attempts})["confirm"]
    return (CANARY_TRIALS if canary else 0) + n_tasks * full_attempts + sentinels(cfg) + \
        (CONFIRM_TRIALS if confirm else 0)


def default_parallel(backend: str, n_tasks: int, full_attempts: int, base_passes: int) -> int:
    """`--parallel` when not given: on the fake and faux backends every trial of the largest call at once, the tasks x
    the larger of `--full-attempts` and the base passes run here, at most `MAX_DEFAULT_PARALLEL`; on this host
    (`local`) `DEFAULT_PARALLEL`."""
    if backend == "local":
        return DEFAULT_PARALLEL
    return max(1, min(MAX_DEFAULT_PARALLEL, n_tasks * max(full_attempts, base_passes)))


def default_budget(cfg: dict, n_tasks: int, rounds: int, base_trials: int, full_attempts: int = 1,
                   canary: bool = True) -> float:
    """The run cap when `--budget-usd` is not given: the base pass(es) run here, then per round its trials at the
    trial cost plus two proposer turns (session and repair) at the proposer cap; rounded up to $10."""
    trial = cfg["eval"]["fallback_trial_cost_usd"]
    per_round = round_trials(cfg, n_tasks, full_attempts, canary) * trial + 2 * cfg["proposer"]["fallback_cost_usd"]
    return float(max(10, math.ceil((base_trials * trial + max(rounds, 1) * per_round) / 10) * 10))


def _cap(trials: int, trial_cost: float) -> float:
    return math.ceil(trials * trial_cost * CAP_MARGIN * 100) / 100


def stage_caps(base_caps: dict, cfg: dict, n_tasks: int, passes: int) -> dict:
    """Each call's `--max-cost-usd` (EA-22): its planned trials x the trial cost x `CAP_MARGIN`; the noise cap holds
    all base passes. The VALIDATION and TEST arm caps (unused by an explore run) are kept from the base yaml. The
    `full` cap is one pass of the tasks: a full pass of `--full-attempts N` gets N times it (`evolve._call_cap`)."""
    t = cfg["eval"]["fallback_trial_cost_usd"]
    full = _cap(n_tasks, t)
    return {**base_caps, "canary": _cap(CANARY_TRIALS, t), "full": full, "sentinel": _cap(sentinels(cfg), t),
            "parent_rerun": full, "confirm": _cap(CONFIRM_TRIALS, t), "fresh": full,
            "noise": _cap(n_tasks * max(passes, 1), t)}


# ------------------------------------------------------------------------------------------- configuration
def slug_for(dataset: dataset_file.Dataset, stamp: str) -> str:
    """`run.slug` (version names `v<NNN>-<slug>`, EA-33): the dataset's slug cut short and the run's stamp."""
    head = re.sub(r"[^a-z0-9-]+", "-", dataset.slug.lower())[:20].strip("-") or "explore"
    return f"{head}-{stamp.replace('-', '')[4:12]}"


def build_config(base: dict, args: argparse.Namespace, dataset: dataset_file.Dataset, evolve_value: str,
                 stamp: str) -> tuple[dict, list[str]]:
    """The explore run's configuration: the base yaml's limits and gates as they are, with the run's own values.
    Returns (config, warnings to print)."""
    cfg = copy.deepcopy(base)
    warnings: list[str] = []
    n = len(dataset.tasks)
    passes = 1 if args.base_results else int(args.base_passes)
    cfg["run"] = {**cfg["run"], "slug": slug_for(dataset, stamp), "kind": "explore"}
    cfg["eval"] = {**cfg["eval"], "mode": "silo"}  # every call runs --mode silo: one Silo-Bench team run per trial
    if args.trial_timeout_sec is not None:
        cfg["eval"]["trial_wall_clock_sec"] = float(args.trial_timeout_sec)
    cfg["surface"] = {**(cfg.get("surface") or {}), "arm": args.arm}
    if args.seed is not None:
        cfg["run"]["seed"] = int(args.seed)
    cfg["datasets"] = {"evolve": evolve_value}
    cfg["backend"] = args.backend
    model = args.model or (FAKE_MODEL if args.backend == "fake" else None)
    if model is None:
        raise ExploreError("--model is needed: the team's model as <provider>/<model>, local/<served model name> "
                           "for your own model server (with --api-base), or scripted/scripted for the free stand-in")
    if model.split("/", 1)[0] != "scripted" and args.backend != "fake" and not (args.api_base or os.environ.get("SILO_API_BASE")):
        raise ExploreError("--api-base is needed with a real model: the model server's /v1 address (several "
                           "separated by commas)")
    cfg["trials"] = {"manager_model": model, "worker_model": model,
                     "manager_thinking": args.thinking, "worker_thinking": args.thinking}
    for key in TRIAL_FLAGS:
        value = getattr(args, key, None)
        if value is None and key == "api_base":
            value = os.environ.get("SILO_API_BASE")
        if value is not None:
            if key in ("tasks_dir", "silo_bench_dir"):
                value = str(Path(value).expanduser().resolve())
            cfg["trials"][key] = value
    cfg["noise"] = {**cfg["noise"], "passes": passes}
    full = int(args.parallel) if args.parallel is not None else \
        default_parallel(args.backend, n, int(args.full_attempts), 0 if args.base_results else passes)
    ev = cfg["eval"]
    # the parent's sentinels run all at once beside the full pass (they only monitor, owner decision 2026-12-02)
    ev.update(concurrency_full=full, concurrency_sentinel=sentinels(cfg), concurrency_small=min(full, CANARY_TRIALS),
              concurrency_total=full + sentinels(cfg), fallback_trial_cost_usd=float(args.trial_cost_usd))
    if args.workspace_root:
        cfg["workspace"] = {**cfg["workspace"], "root": str(Path(args.workspace_root).expanduser())}
    p = cfg["proposer"]
    if args.proposer == "fake":
        p.update(kind="fake", model="fake-proposer")
    else:
        p["kind"] = "claude_code"
        described = p.get("cli") == "codex"
        p["cli"] = "codex"
        for key in ("model", "key_env", "api_host"):
            if not described or replay._placeholder(p.get(key)):
                p[key] = replay.CODEX[key]
        p["prices"] = {**replay.CODEX["prices"], **(p.get("prices") or {})} if described \
            else dict(replay.CODEX["prices"])
        if args.proposer_model:  # another model of the same API (for example gpt-6-luna): its prices must be given
            p["model"] = args.proposer_model
            if args.proposer_model not in p["prices"]:
                if args.proposer_usd_in is None or args.proposer_usd_out is None:
                    raise ExploreError(f"--proposer-model {args.proposer_model}: its prices are not known; give "
                                       "--proposer-usd-in and --proposer-usd-out (USD per million tokens)")
                p["prices"][args.proposer_model] = {
                    "input": float(args.proposer_usd_in), "output": float(args.proposer_usd_out),
                    "cache_read": float(args.proposer_usd_cache_read if args.proposer_usd_cache_read is not None
                                        else args.proposer_usd_in),
                    "cache_write": float(args.proposer_usd_cache_write if args.proposer_usd_cache_write is not None
                                         else args.proposer_usd_in)}
    if replay._placeholder(p.get("container_image")):
        p["container_image"] = replay.DEFAULT_IMAGE
    p["fallback_cost_usd"] = float(args.proposer_cap_usd)
    if args.proposer != "fake" and getattr(args, "proposer_service_tier", None):
        p["service_tier"] = args.proposer_service_tier
    if args.proposer == "codex" and model.split("/", 1)[0] == "openai":
        warnings.append(f"the team's model {model} and the proposer are both on OpenAI: when SILO_API_KEY (the team's "
                        f"key) is the same key as {p.get('key_env')}, the proposer session holds the key the team runs "
                        "spend (the separation of EA-32 b needs two keys)")
    shared = sorted({m for m in (model,) if provider_key(m) == p.get("key_env")})
    if shared and args.proposer == "codex":
        p["allow_shared_trial_key"] = True
        warnings.append(f"the trial model(s) {', '.join(shared)} use the proposer's key {p['key_env']}: "
                        "proposer.allow_shared_trial_key is set, so the proposer session can read the key the "
                        "trials spend (the owner's one key; the refusal of EA-32 b becomes a warning)")
    base_trials = 0 if args.base_results else n * passes
    budget = float(args.budget_usd) if args.budget_usd is not None else \
        default_budget(cfg, n, int(args.rounds), base_trials, int(args.full_attempts), not args.no_canary)
    cfg["budget"] = {**cfg["budget"], "run_usd": budget,
                     # the run cap decides; raise-cap can lift it to 10x run_usd, and rounds_usd never binds before
                     "rounds_usd": float(evolve.RAISE_CAP_CEILING * budget),
                     "stage_caps_usd": stage_caps(cfg["budget"]["stage_caps_usd"], cfg, n, passes)}
    return cfg, warnings


# ------------------------------------------------------------------------------------------- base results
def _finished_key(folder: Path) -> tuple[str, str]:
    result = collect.read_dict(folder / "result.json") or {}
    return str(result.get("finished_at") or ""), str(folder)


def _job_dirs(path: Path) -> list[Path]:
    """The job folders a `--base-results` folder names: an `evaluate.sh` out folder's `jobs/*`, or one job folder
    of `run_baseline.sh` (trial folders with `config.json`)."""
    if (path / "jobs").is_dir():
        found = sorted(d for d in (path / "jobs").iterdir() if d.is_dir() and not d.name.startswith("."))
        if found:
            return found
    if collect.trial_folders(path):
        return [path]
    raise ExploreError(f"--base-results {path}: neither a job folder (trial folders with config.json) nor an "
                       "evaluate.sh out folder (jobs/)")


def trials_from_jobs(paths: list[Path], tasks: tuple[str, ...]) -> list[replay.Trial]:
    """One trial per dataset task from job folders: the latest (result.json `finished_at`) valid graded one."""
    jobs: list[Path] = []
    for path in paths:
        jobs += [j for j in _job_dirs(path) if j not in jobs]
    names = {job: "attempt-1" if i == 0 else f"attempt-1-resume-{i}" for i, job in enumerate(jobs)}
    best: dict[str, tuple[tuple[str, str], Path, Path]] = {}
    for job in jobs:
        for task, folder in collect.trial_folders(job):
            if task not in tasks:
                continue
            run = collect.score_run(folder, task, "forum", lambda message: None)
            if run.validity != "valid" or run.reward is None:
                continue
            key = _finished_key(folder)
            if task not in best or key > best[task][0]:
                best[task] = (key, folder, job)
    missing = [t for t in tasks if t not in best]
    if missing:
        raise ExploreError(f"--base-results: no valid graded trial for {len(missing)} of {len(tasks)} task(s): "
                           + ", ".join(missing))
    return [replay.Trial(t, best[t][1], best[t][2].name, names[best[t][2]]) for t in tasks]


def select_base_trials(paths: list[str], tasks: tuple[str, ...], jobs_dir: str | None) -> list[replay.Trial]:
    """`--base-results`: phase 1's summary markdown (its "Trial folders" list, as `try-proposer.sh` reads it) or
    one or more job folders."""
    resolved = [Path(p).expanduser().resolve() for p in paths]
    for p in resolved:
        if not p.exists():
            raise ExploreError(f"--base-results {p}: no such file or folder")
    summaries = [p for p in resolved if p.is_file()]
    if summaries:
        if len(resolved) != 1 or summaries[0].suffix != ".md":
            raise ExploreError("--base-results: give one phase-1 summary .md, or one or more job folders")
        try:
            return replay.select_trials(summaries[0], Path(jobs_dir).expanduser() if jobs_dir else None, tasks)
        except replay.ReplayError as e:
            raise ExploreError(f"--base-results {summaries[0]}: {e}") from e
    return trials_from_jobs(resolved, tasks)


def _summary(folder: Path) -> dict:
    return collect.read_dict(folder / "agent" / "decorum" / "summary.json") or {}


def check_trial_models(trials: list[replay.Trial], trials_cfg: dict) -> None:
    """Refuse imported trials whose models (the assistant messages of their sessions, `backend.trial_models`, and
    the models their summary requested) are not the run's configured trial models: such a base is not this run's."""
    wanted = {trials_cfg["manager_model"], trials_cfg["worker_model"]}
    wanted_thinking = {"manager": trials_cfg["manager_thinking"], "member": trials_cfg["worker_thinking"]}
    seen: set[str] = set()
    problems = []
    for trial in trials:
        returned = trial_models(trial.source / "agent" / "decorum")
        models = _summary(trial.source).get("models") or {}
        requested = {models.get("manager"), models.get("member")} - {None}
        seen |= returned | requested
        thinking = {k: models.get(f"{k}_thinking") for k in ("manager", "member") if models.get(f"{k}_thinking")}
        if not returned <= wanted or (requested and requested != wanted) or \
                any(wanted_thinking[k] != v for k, v in thinking.items()):
            problems.append(trial.task)
    if problems:
        raise ExploreError(
            f"the imported trials ran other models than this run's trials: {len(problems)} of {len(trials)} trial(s) "
            f"used {', '.join(sorted(seen)) or 'unknown models'}, the run is configured for "
            f"{trials_cfg['manager_model']} ({trials_cfg['manager_thinking']}) as manager and "
            f"{trials_cfg['worker_model']} ({trials_cfg['worker_thinking']}) as worker. Import trials of the same "
            "models (--base-results), set --model to theirs, or omit --base-results to run "
            "the base pass for real")


def check_trial_version(trials: list[replay.Trial], version_dir: Path) -> None:
    """Refuse imported trials of another version than `--version` (collect.py would refuse to combine them)."""
    want = hashes.hash_version(version_dir)
    other = sorted({str((_summary(t.source).get("version") or {}).get("name")) for t in trials
                    if (_summary(t.source).get("version") or {}).get("sha256") not in (None, want)})
    if other:
        raise ExploreError(f"the imported trials ran version(s) {', '.join(other)}, not {version_dir.name} "
                           f"(sha256 {want[:12]}): import trials of --version, or omit --base-results")


# ------------------------------------------------------------------------------------------ run records
def explore_dir(run_dir: Path) -> Path:
    return run_dir.joinpath(*EXPLORE_DIR)


def base_record(run_dir: Path) -> dict | None:
    path = explore_dir(run_dir) / "base.json"
    return read_json(path) if path.is_file() else None


def write_base_record(run_dir: Path, record: dict) -> None:
    explore_dir(run_dir).mkdir(parents=True, exist_ok=True)
    write_json_atomic(explore_dir(run_dir) / "base.json", record)


def recorded_trials(record: dict) -> list[replay.Trial]:
    return [replay.Trial(t["task"], Path(t["source"]), t["job"], t["replay_job"]) for t in record["trials"]]


@contextmanager
def _env(name: str, value: str | None):
    old = os.environ.get(name)
    if value is not None:
        os.environ[name] = value
    try:
        yield
    finally:
        if value is not None:
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old


def ensure_scenario(cfg: dict) -> None:
    """A fake backend or fake proposer reads its scenario from `DECORUM_FAKE_SCENARIO`; the smoke scenario when
    unset (the same file in every process of the run, so a resume sees the same knobs)."""
    if (cfg["backend"] == "fake" or cfg["proposer"]["kind"] == "fake") and not os.environ.get(SCENARIO_ENV):
        os.environ[SCENARIO_ENV] = str(SMOKE_SCENARIO)
        print(f"explore: {SCENARIO_ENV} is not set; using {SMOKE_SCENARIO.relative_to(TREE)}", flush=True)


def ensure_task_text(tree: Path) -> None:
    """Kept for the callers (the rules Evolver finds its task clone here); this arm's paths are `apply_run_paths`."""


def apply_run_paths(run_dir: Path) -> None:
    """The run's `trials.tasks_dir`, `trials.silo_bench_dir` and `trials.python` (when it has them) become this
    process's `SILO_TASKS_DIR`, `SILO_BENCH_DIR` and `SILO_PYTHON`, unless the environment already names them: the
    loop itself reads the task text (`dataset_file.task_text`) and runs the stage 0 check through the bridge."""
    try:
        cfg = yaml.safe_load((Path(run_dir) / "config.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return
    apply_trial_paths(cfg.get("trials") or {})


def apply_trial_paths(trials: dict) -> None:
    for key, name in (("tasks_dir", "SILO_TASKS_DIR"), ("silo_bench_dir", "SILO_BENCH_DIR"), ("python", "SILO_PYTHON")):
        if trials.get(key) and not os.environ.get(name):
            os.environ[name] = str(trials[key])


# ------------------------------------------------------------------------------------------- the run
def create_run(tree: Path, run_dir: Path, cfg: dict, dataset: dataset_file.Dataset, version_dir: Path,
               header: str, base: dict) -> None:
    """`evolve.py init` for an explore run: its checks, `evolve._create_run` with `--version` as c000 and the base
    record (how the base pass is made), the workspace claim, the isolation level and the `evaluate.sh --dry-run`
    pre-flight (EA-53). On any failure nothing is left."""
    problems = evolve.validate_config(cfg)
    if problems:
        raise ExploreError("the run configuration: " + "; ".join(problems))
    lock_path = paths.kernel_lock(tree)
    if not lock_path.is_file():
        raise ExploreError(f"{lock_path} is missing: a run needs a locked kernel (EA-39)")
    lock = read_json(lock_path)
    if hashes.hash_kernel(tree / "decorum") != lock["kernel_sha256"]:
        raise ExploreError("hash kernel of this tree differs from kernel.lock (EA-13)")
    slug = cfg["run"]["slug"]
    homes = (tree / "decorum" / "versions", tree / paths.OWN_REL / "versions")  # rules and prompt versions
    if any(next(d.glob(f"v*-{slug}"), None) for d in homes):
        raise ExploreError(f"versions of run slug {slug} already exist (EA-33)")
    ev = cfg["eval"]
    if ev["concurrency_full"] + ev["concurrency_sentinel"] > ev["concurrency_total"] or \
            ev["concurrency_small"] > ev["concurrency_total"]:
        raise ExploreError("eval concurrency values exceed eval.concurrency_total (EA-52)")
    if cfg["proposer"]["isolation_level"] != "container" and not cfg["proposer"]["isolation_accepted"]:
        raise ExploreError("an isolation level below container needs proposer.isolation_accepted (EA-48)")
    commit = git_head(tree)
    if commit is None:
        raise ExploreError(f"{tree} is not a git checkout: the run records harness_commit and guides_commit")
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        run_dir.mkdir()
    except FileExistsError as e:
        raise ExploreError(f"{run_dir} exists") from e
    try:
        raw = (header + yaml.safe_dump(cfg, sort_keys=False)).encode()
        evolve._create_run(run_dir, raw, cfg, lock, {"name": dataset.slug, "hash": dataset.hash,
                                                     "tasks": list(dataset.tasks)},
                           commit, version_dir, evolve.reserved_final_usd(cfg, 0, 0))
        write_base_record(run_dir, base)
        archive = Archive(run_dir)
        ctx = evolve._make_context(run_dir, archive)
        evolve._claim_workspaces(ctx)
        archive.update_state(isolation_level=evolve.isolation(ctx, None))
        spec = evolve.CallSpec("noise", 1, "c000", None, ev["concurrency_full"], ev["abort_after_invalid"])
        if ctx.backend.dry_run(evolve._request(ctx, "c000", spec, cfg["budget"]["stage_caps_usd"]["full"])) != 0:
            raise ExploreError(f"the evaluate.sh --dry-run pre-flight failed (EA-53): see {run_dir}/host/dry-run.log")
    except BaseException:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise
    ctx.log.event("init", kernel_sha256=lock["kernel_sha256"], harness_commit=commit,
                  dataset=archive.evolve_ref(), run_cap_usd=cfg["budget"]["run_usd"], explore=True)


def import_base(run_dir: Path) -> int:
    """The base pass from imported trials: `evolve.run_noise` with `replay.ReplayBackend` in place of the call
    (the trial folders copied into the noise call's out folder, `results.json` built with collect.py's functions);
    the attempts, the evidence and `task_classes.json` are the loop's own. Resumable (the record lists the trials)."""
    trials = recorded_trials(base_record(run_dir))

    def body() -> int:
        with evolve._session(str(run_dir)) as ctx:
            st = ctx.state()
            if (run_dir / "task_classes.json").exists():
                return evolve.OK
            if st["phase"] not in ("init", "noise"):
                raise evolve.Exit(evolve.ENV, f"the base pass is over (phase {st['phase']})")
            backend = replay.ReplayBackend(run_dir, trials, ctx.backend, label="local",
                                           kernel_sha256=st["kernel_sha256"], harness_commit=st["harness_commit"],
                                           retry_infra=ctx.config["eval"]["retry_infra"],
                                           concurrency_total=ctx.config["eval"]["concurrency_total"],
                                           lock_path=ctx.config["eval"]["lock_path"],
                                           evaluate_sh=paths.evaluate_sh(ctx.tree))
            ctx = dataclasses.replace(ctx, backend=backend)
            ctx.archive.update_state(phase="noise")
            evolve.run_noise(ctx)
            return evolve.OK

    return _evolve_call("base import", body)


def _evolve_call(name: str, body) -> int:
    """Run `body` as `evolve.main` runs a command: an `Exit` is its code and message, an OSError exit 2."""
    try:
        return body()
    except evolve.Exit as e:
        if e.message:
            print(f"explore {name}: {e.message}", file=sys.stderr, flush=True)
        return e.code
    except (collect.UsageError, collect.Refusal, ArchiveError, dataset_file.DatasetError) as e:
        print(f"explore {name}: {e}", file=sys.stderr, flush=True)
        return evolve.ENV


def finish_base(run_dir: Path) -> int:
    """The base pass, unless done: the import again (it resumes), or `evolve.py noise` (which resumes)."""
    if (run_dir / "task_classes.json").exists():
        return evolve.OK
    record = base_record(run_dir)
    if record is None:  # never guess: a missing record could turn an import into paid base trials
        raise ExploreError(f"{run_dir}/host/explore/base.json is missing: not a run evolve-start.sh created")
    if record["mode"] == "imported":
        return import_base(run_dir)
    return evolve.main(["noise", "--run", str(run_dir)])


def env_file(tree: Path) -> Path:
    """The file the keys are read from by name (as `evolve._trial_env_file`): `$ENV_FILE`, else `base_forum/.env`."""
    return Path(os.environ.get("ENV_FILE") or Path(tree) / "base_forum" / ".env")


def share_one_key(cfg: dict, tree: Path, environ: Mapping[str, str] | None = None) -> str | None:
    """When the team's key (SILO_API_KEY, `env:NAME` followed) and a real proposer's key are one value, set
    `proposer.allow_shared_trial_key` and return the warning to print: the owner's one key, so the refusal of EA-32 b
    becomes a warning, as in the prompt Evolver's explore runs. Without this the first proposer session would refuse
    the key after the base passes were paid for. The keys are compared here and never printed. None otherwise."""
    environ = os.environ if environ is None else environ
    p = cfg["proposer"]
    if p.get("kind") != "claude_code" or cfg.get("backend") == "fake" \
            or credits.team_model(cfg, environ)[0] == "scripted":
        return None
    team = credits.team_key(env_file(tree), environ)
    own = credits.read_key(p["key_env"], env_file(tree), environ)
    if not team or team != own:
        return None
    p["allow_shared_trial_key"] = True
    return (f"the team's key {proposer_lib.TRIAL_KEY} and the proposer's key {p['key_env']} are the same key: "
            "proposer.allow_shared_trial_key is set, so the proposer session holds the key the team runs spend "
            "(the owner's one key; the refusal of EA-32 b becomes a warning). Use two keys to keep them apart")


def credit_gate(cfg: dict, tree: Path, when: str) -> None:
    """The credit and key check (`loop/credits.py`, through `CREDIT_CHECK`): its lines and warnings printed; a
    refusal is `evolve.Exit` 2, before anything is spent."""
    result = CREDIT_CHECK(cfg, env_file(tree))
    for line in result.lines:
        print(f"credit check ({when}): {line}", flush=True)
    for warning in result.warnings:
        print(f"warning: credit check ({when}): {warning}", flush=True)
    if result.refusals:
        raise evolve.Exit(evolve.ENV, f"credit check ({when}) refused before anything was spent: "
                          + " | ".join(result.refusals) + " (--skip-credit-check skips the check)")


def _round_gate(ctx: evolve.Ctx, credit_check: bool, retest: str | None) -> None:
    """Before each round's paid steps: before a NEW round, the budget check (`require_round_budget`, one round at
    the settings in force); then the credit check unless `--skip-credit-check`."""
    st = ctx.state()
    if st["current"] is None:
        first_retest = bool(retest) and not any(m.get("retest_of") == retest for m in ctx.archive.all())
        try:
            require_round_budget(ctx.run_dir, ctx.config, explore_settings.read(ctx.run_dir), 1, retest=first_retest)
        except ExploreError as e:
            raise evolve.Exit(evolve.ENV, str(e)) from e
    if credit_check:
        credit_gate(ctx.config, ctx.tree, f"round {st['round'] if st['current'] else st['round'] + 1}")


def run_rounds(run_dir: Path, rounds: int, retest: str | None = None, credit_check: bool = True) -> int:
    """`evolve.py run --rounds n [--retest cNNN]`: the round left mid-way first, then n more; before each new round
    the budget check, and before each round's paid steps the credit check unless `credit_check` is false."""
    argv = ["run", "--run", str(run_dir), "--rounds", str(rounds)] + (["--retest", retest] if retest else [])
    with evolve.before_each_round(lambda ctx: _round_gate(ctx, credit_check, retest)):
        return evolve.main(argv)


def continue_command(run_dir: Path, rounds: int = 1) -> str:
    return f"{EVOLVER / 'evolve-continue.sh'} --run {Path(run_dir).resolve()} --rounds {rounds}"


def say_settings(run_dir: Path, settings: dict, changed: bool) -> None:
    """Print the explore settings in force for the rounds started from now on."""
    print(f"round settings{' (changed)' if changed else ''}: {explore_settings.describe(settings)}, for the rounds "
          "started from now on (a round in progress keeps the settings it started with); a flagged child is scored "
          "on its own full pass (no fresh pass)", flush=True)


def say_parallel(cfg: dict, n_tasks: int, settings: dict, default: bool) -> None:
    """Print the trials at once of a full pass against what a whole round's full pass holds (tasks x N)."""
    p, want = cfg["eval"]["concurrency_full"], n_tasks * settings["full_attempts"]
    line = (f"parallel: {p} trial(s) at once in a full pass{' (the default)' if default else ''}, plus "
            f"{cfg['eval']['concurrency_sentinel']} sentinel(s) beside it")
    if cfg["backend"] != "local" and p < want:
        line += f"; a full pass of {n_tasks} tasks x {settings['full_attempts']} attempt(s) has {want} trials: " \
                f"--parallel {want} starts them all at once"
    print(line, flush=True)


def lock_held(run_dir: Path) -> bool:
    """Whether another process holds the run lock (`evolve._run_lock`): a round is running right now."""
    import fcntl
    with open(run_dir / ".lock", "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False


def _finish(run_dir: Path, code: int) -> int:
    """Rebuild the reports (whatever the code) and print where they are and how to go on."""
    try:
        report = write_reports(run_dir)
    except (OSError, ValueError, KeyError, ArchiveError) as e:
        print(f"explore: the reports could not be written: {type(e).__name__}: {e}", file=sys.stderr)
        return code or evolve.CRASH
    st = Archive(run_dir).state()
    print(f"report: {report / 'summary.md'}")
    if st["hold"]:
        print(f"hold: {st['hold']['reason']}: {st['hold']['detail']}; after looking, clear it with "
              f"{continue_command(run_dir)} --release-hold \"<reason>\"")
    print(f"continue: {continue_command(run_dir)}  [--budget-usd X]")
    return code


# --------------------------------------------------------------------------------------------- commands
BASE_RESULTS_REFUSED = ("--base-results is refused by the Silo-Bench Evolver: it imports phase 1's forum trials (the "
                        "Decorum kernel on SWE-bench Pro), and this run's trials are Silo-Bench team runs (eval.mode "
                        "silo), so forum trials cannot stand for its base. Omit --base-results: the base pass(es) run "
                        "for real (--backend fake for a free run)")


def cmd_start(args: argparse.Namespace) -> int:
    if args.base_results:
        raise ExploreError(BASE_RESULTS_REFUSED)
    if args.base_results and args.base_passes != 1:
        raise ExploreError("--base-results imports one base pass; --base-passes applies to a base run for real")
    if args.rounds < 0 or args.base_passes < 1 or (args.parallel is not None and args.parallel < 1):
        raise ExploreError("--rounds is 0 or more; --base-passes and --parallel are 1 or more")
    for flag in ("trial_cost_usd", "proposer_cap_usd"):
        if not getattr(args, flag) > 0:
            raise ExploreError(f"--{flag.replace('_', '-')} must be above 0")
    if args.full_attempts < 1:
        raise ExploreError("--full-attempts is 1 or more")
    if args.budget_usd is not None and not args.budget_usd > 0:
        raise ExploreError("--budget-usd must be above 0")
    stamp = datetime.now(timezone.utc).strftime(STAMP)
    run_dir = run_dir_of(args.out or paths.runs() / f"{RUN_PREFIX}{stamp}")
    tree = evolve._tree(run_dir)
    apply_trial_paths({"tasks_dir": args.tasks_dir, "silo_bench_dir": args.silo_bench_dir, "python": args.python})
    dataset_path = resolve_dataset(tree, args.dataset)
    dataset = dataset_file.load(dataset_path)
    version_dir = resolve_version(tree, args.version)
    base = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    cfg, warnings = build_config(base, args, dataset, dataset_value(tree, dataset_path), stamp)
    warnings += [w for w in (share_one_key(cfg, tree),) if w]
    for warning in warnings:
        print(f"warning: {warning}", flush=True)
    trials = None
    if args.base_results:
        trials = select_base_trials(args.base_results, dataset.tasks, args.jobs_dir)
        check_trial_models(trials, cfg["trials"])
        check_trial_version(trials, version_dir)
    if cfg["proposer"]["kind"] == "claude_code":
        try:
            replay.check_image(cfg["proposer"]["container_image"], cfg["proposer"].get("cli", "claude"))
        except replay.ReplayError as e:
            raise ExploreError(str(e)) from e
    ensure_scenario(cfg)
    if not trials and not args.skip_credit_check:  # the base pass runs for real
        credit_gate(cfg, tree, "before the base pass")
    header = (f"# Explore run configuration, built by evolve-start.sh (loop/explore.py) on {stamp} UTC from "
              f"{args.config}.\n# Frozen at creation like any run's (02 section 5.1).\n")
    create_run(tree, run_dir, cfg, dataset, version_dir, header, {
        "mode": "imported" if trials else "fresh", "passes": cfg["noise"]["passes"],
        "sources": [str(Path(p).expanduser().resolve()) for p in args.base_results or []],
        "trials": [{"task": t.task, "source": str(t.source), "job": t.job, "replay_job": t.replay_job}
                   for t in trials or []],
        "version": str(version_dir), "dataset": str(dataset_path), "trial_cost_usd": args.trial_cost_usd,
        "budget_default": args.budget_usd is None,
        "base_call": "split"})  # the base passes run as parallel one-pass calls (evolve.noise_split)
    settings = explore_settings.write(run_dir, reason="evolve-start.sh", full_attempts=args.full_attempts,
                                      canary=not args.no_canary)
    print(f"run: {run_dir}\n  dataset {dataset.ref} ({len(dataset.tasks)} tasks), c000 = {version_dir.name}, "
          f"trials {cfg['trials']['manager_model']} ({cfg['trials']['manager_thinking']}) / "
          f"{cfg['trials']['worker_model']} ({cfg['trials']['worker_thinking']}), backend {cfg['backend']}, "
          f"proposer {cfg['proposer'].get('cli', 'fake') if cfg['proposer']['kind'] != 'fake' else 'fake'} "
          f"{cfg['proposer']['model']}, cap ${cfg['budget']['run_usd']:.2f}", flush=True)
    say_settings(run_dir, settings, False)
    say_parallel(cfg, len(dataset.tasks), settings, args.parallel is None)
    code = finish_base(run_dir)
    if code == evolve.OK and args.rounds > 0:
        code = run_rounds(run_dir, args.rounds, credit_check=not args.skip_credit_check)
    return _finish(run_dir, code)


def require_round_budget(run_dir: Path, cfg: dict, settings: dict, rounds: int, *, retest: bool = False) -> None:
    """Refuse, before anything is spent, `rounds` new rounds the run's cap cannot cover at the settings in force:
    each round's reserve as the loop admits it (`evolve.round_reserve`: the proposer fallback and the round's trials
    with `--full-attempts` and the canary setting, at the stage cost). A round left half done is not counted (it is finished
    first; its own calls are capped as they run). Without this a round can be voided by the budget half way, after
    its proposer and canary were paid for."""
    archive = Archive(run_dir)
    st = archive.state()
    new = max(rounds - (1 if st["current"] is not None and rounds > 0 else 0), 0)
    if not new:
        return
    n_tasks = len(dataset_file.load(dataset_file.resolve(evolve._tree(run_dir), cfg["datasets"]["evolve"])).tasks)
    trial = float(cfg["eval"]["fallback_trial_cost_usd"])
    # the loop's own reserve for a round (EA-22), so this check and its admission always agree
    needed = new * evolve.round_reserve(cfg, n_tasks, settings["full_attempts"], settings["canary"],
                                        evolve.explore_round_shape(settings)["confirm"])
    spend = archive.spend()  # as evolve.money_left(rounds=True)
    left = min(float(st["run_cap_usd"]) - spend["total_usd"] - spend["reserved_final_usd"],
               float(cfg["budget"]["rounds_usd"]) - archive.spent(evolve.ROUND_BUCKETS))
    if needed > left + 1e-9:
        suggest = math.ceil((float(st["run_cap_usd"]) - left + needed) / 10) * 10
        raise ExploreError(
            f"{new} more round(s) at {settings['full_attempts']} attempt(s) per task "
            f"(canary {'on' if settings['canary'] else 'off'}) can cost up to about ${needed:,.2f} at the assumed "
            f"${trial:g} per trial, and the run has ${left:,.2f} left of its ${float(st['run_cap_usd']):,.2f} cap. "
            f"Nothing was started. Add --budget-usd {suggest} (or more) to raise the cap.")


def cmd_continue(args: argparse.Namespace) -> int:
    if args.rounds < 0:
        raise ExploreError("--rounds is 0 or more")
    if args.full_attempts is not None and args.full_attempts < 1:
        raise ExploreError("--full-attempts is 1 or more")
    run_dir = run_dir_of(args.run)
    if not (run_dir / "state.json").is_file():
        raise ExploreError(f"{run_dir} is not a run folder (no state.json)")
    archive = Archive(run_dir)
    cfg = archive.config()
    if cfg["run"]["kind"] != "explore":
        raise ExploreError(f"{run_dir.name} is a {cfg['run']['kind']} run, not an explore run: use evolve.py")
    if args.retest:
        if args.rounds < 1:
            raise ExploreError("--retest is one round: --rounds must be 1 or more (the re-test, then N-1 more)")
        if refusal := evolve.retest_refusal(archive, args.retest):
            raise ExploreError(refusal)
    before = explore_settings.read(run_dir)
    settings = explore_settings.write(run_dir, reason="evolve-continue.sh", full_attempts=args.full_attempts,
                                      canary=args.canary, proposer_service_tier=args.proposer_service_tier)
    say_settings(run_dir, settings, settings != before)
    if lock_held(run_dir):
        if args.rounds == 0 and not (args.budget_usd is not None or args.release_hold or args.retest):
            print("another process is running this run: the settings apply from its next round", flush=True)
            return evolve.OK
        raise ExploreError(f"{run_dir.name}: another process holds the run lock (a round is running); to change the "
                           "settings only, give --rounds 0")
    apply_run_paths(run_dir)
    ensure_scenario(cfg)
    if args.budget_usd is not None:
        cap = archive.state()["run_cap_usd"]
        if args.budget_usd > cap:
            code = evolve.main(["raise-cap", "--run", str(run_dir), "--usd", str(args.budget_usd),
                                "--reason", f"evolve-continue.sh --budget-usd {args.budget_usd}"])
            if code:
                return _finish(run_dir, code)
        elif args.budget_usd < cap:
            raise ExploreError(f"--budget-usd {args.budget_usd} is below the cap in force ${cap}; a cap is only raised")
    if args.release_hold:
        code = evolve.main(["release-hold", "--run", str(run_dir), "--reason", args.release_hold])
        if code:
            return _finish(run_dir, code)
    if args.rounds > 0:  # the next new round, before anything runs (each later round is checked as it starts)
        require_round_budget(run_dir, cfg, settings, 1 + (1 if archive.state()["current"] is not None else 0),
                             retest=bool(args.retest))
    record = base_record(run_dir)
    if not (run_dir / "task_classes.json").exists() and record and record["mode"] == "fresh" \
            and not args.skip_credit_check:
        credit_gate(cfg, evolve._tree(run_dir), "before the base pass")
    code = finish_base(run_dir)
    if code == evolve.OK:
        # a round left half done (its candidate still current) is finished first and counts as one of --rounds
        in_progress = Archive(run_dir).state()["current"] is not None
        code = run_rounds(run_dir, args.rounds - 1 if in_progress and args.rounds > 0 else args.rounds,
                          retest=args.retest, credit_check=not args.skip_credit_check)
    return _finish(run_dir, code)


# ------------------------------------------------------------------------------------------------ reports
def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None


def _json(path: Path):
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def _usd(x: float | None) -> str:
    return "n/a" if x is None else f"${x:,.2f}"


def _short(task: str) -> str:
    """A task id short enough for a table: `instance_<repo>-<first 8 of the commit>`."""
    m = re.match(r"instance_(.+?)-([0-9a-f]{8})[0-9a-f]{32}(?:-v[0-9a-f]+)?", task)
    return f"{m.group(1)}-{m.group(2)}" if m else task


def _num(x: Fraction | float | int) -> str:
    return f"{float(x):.2f}".rstrip("0").rstrip(".")


def _result(attempt: dict | None) -> str:
    if attempt is None:
        return "-"
    if attempt["validity"] == "rule_invalid":
        return "rule error"
    if attempt["validity"] == "infra_invalid":
        return "infra error"
    return "pass" if attempt["pass"] else "fail"


class RunView:
    """What the reports read of one run folder (read only)."""

    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.archive = Archive(run_dir)
        self.cfg, self.st, self.spend = self.archive.config(), self.archive.state(), self.archive.spend()
        self.tree = evolve._tree(run_dir)
        self.tasks = list(self.st["dataset"]["tasks"])
        self.metas = {m["id"]: m for m in self.archive.all()}
        self.rounds = sorted((m for m in self.metas.values() if m["id"] != "c000" and m["round"]),
                             key=lambda m: (m["round"], m["id"]))
        self._attempts: dict[str, list[dict]] = {}
        self.base = base_record(run_dir) or {}

    def attempts(self, cid: str) -> list[dict]:
        if cid not in self._attempts:
            self._attempts[cid] = self.archive.attempts(cid)
        return self._attempts[cid]

    def cost(self, cids) -> float:
        cids = set(cids)
        return round(sum(e["usd"] for e in self.spend["entries"] if e["candidate"] in cids), 4)

    def score(self, cid: str) -> Fraction:
        """SC-2 as an explore run scores: a version's own full pass counts (no fresh pass, `own_full`)."""
        return selection.score(self.attempts(cid), self.tasks, own_full=True)

    def provisional(self, cid: str) -> bool:
        return selection.provisional(self.attempts(cid), self.tasks, own_full=True)

    def name(self, cid: str | None) -> str:
        if not cid:
            return "-"
        meta = self.metas.get(cid)
        return f"{cid} ({meta['version_name']})" if meta else cid

    def next_parent(self, meta: dict) -> tuple[str | None, str]:
        """The version the round after `meta`'s builds on: the next round's parent, or what SELECT would choose
        now (read only), or why there is none."""
        later = [m for m in self.rounds if m["round"] > meta["round"]]
        if later:
            return later[0]["parent"], f"round {later[0]['round']} built on it ({later[0]['selection']['reason']})"
        if meta["status"] == "in_progress":
            return None, "this round is still in progress"
        try:
            from loop import decisions
            chosen = decisions.GateDecisions(self.archive, self.tree).select_parent(meta["round"] + 1)
        except Exception as e:  # noqa: BLE001 - a report never fails on a prediction
            return None, f"could not be computed ({type(e).__name__}: {e})"
        if chosen is None:
            return None, SELECTION_WHY["no_never_tasks"]
        return chosen["parent"], f"what SELECT chooses now: {SELECTION_WHY.get(chosen['selection']['reason'], '')}"

    def best(self) -> tuple[str, Fraction]:
        flagged = [c for c in self.st["flagged"] if c in self.metas]
        return max(((c, self.score(c)) for c in flagged), key=lambda x: (x[1], int(x[0][1:])),
                   default=("c000", self.score("c000")))


def outcome_text(meta: dict, decision: dict | None) -> str:
    if decision is None:
        return f"in progress (stage {meta['stage']})"
    kind = decision["outcome"].split(":", 1)[0]
    return f"{OUTCOME_WORDS.get(kind, kind)}: `{decision['outcome']}` at {decision['stage']}"


def round_report(view: RunView, meta: dict) -> tuple[str, str]:
    """(markdown, diff) of one round."""
    cid, parent = meta["id"], meta["parent"]
    archive, run_dir = view.archive, view.run_dir
    decision = archive.decision(cid)
    cand, pdir = archive.candidates_dir / cid, archive.host_dir / cid / "proposer"
    child_dir, parent_dir = archive.version_dir(cid), archive.version_dir(parent) if parent else None
    diff = replay.version_diff(parent_dir, child_dir, meta["parent_version_name"] or parent, meta["version_name"]) \
        if parent_dir and child_dir.is_dir() else ""
    round_ids = {m["id"] for m in view.rounds if m["round"] <= meta["round"]} | {"c000"}
    nxt, why_next = view.next_parent(meta)
    retest = meta.get("retest_of")
    L = [f"# Round {meta['round']}: {view.name(cid)}" + (f", re-test of {retest}'s proposal" if retest else ""), "",
         f"Run `{run_dir.name}`; parent {view.name(parent)}. Rebuilt from the run folder by loop/explore.py.", ""]
    if retest:
        source = archive.decision(retest) or {}
        L += [f"This round is a **re-test of {retest}'s proposal** (`evolve-continue.sh --retest {retest}`): {retest} "
              f"was voided (`{source.get('outcome')}`), so its change was never measured. Its version, `proposal.md` "
              f"and `check_plan.json` were copied in unchanged (renamed to {meta['version_name']}); no proposer "
              f"session ran and no proposer cost was charged. {retest}'s own decision and files are unchanged.", ""]
    L += ["## Outcome", "",
          f"- Decision: **{outcome_text(meta, decision)}**"]
    if decision:
        L.append(f"- Why: {decision['summary']}")
    settings = explore_settings.of_meta(meta)
    L += [f"- Round settings: {explore_settings.describe(settings)}"
          + ("" if meta.get("explore") else " (the defaults: the round started before the settings record existed)"),
          f"- Next round builds on: **{view.name(nxt)}**: {why_next}",
          f"- This round's spend: {_usd(view.cost({cid}))}; run spend through this round: "
          f"{_usd(view.cost(round_ids))} (cap {_usd(view.st['run_cap_usd'])})", ""]
    sel, snap = meta.get("selection") or {}, meta.get("s_snapshot") or {}
    L += ["## Parent chosen", "",
          f"- {view.name(parent)}, score {_num(view.score(parent))} of {len(view.tasks)} now" if parent else "- none",
          f"- Why: {SELECTION_WHY.get(sel.get('reason'), sel.get('reason'))} (`{sel.get('reason')}`); top version "
          f"{sel.get('top')}; passed over: stalled {sel.get('stalled') or 'none'}, exhausted "
          f"{sel.get('exhausted') or 'none'}",
          f"- The parent's task classes at selection: {len(snap.get('never', []))} never, "
          f"{len(snap.get('always', []))} always, {len(snap.get('flaky', []))} flaky, "
          f"{len(snap.get('unknown', []))} unknown", ""]
    L += ["## Proposal", ""]
    if retest:
        L.append(f"- Re-test of {retest}'s proposal: no session, no proposer cost (model of the original session: "
                 f"`{(meta.get('proposer') or {}).get('model')}`)")
    for turn in (1, 2):
        result = _json(pdir / f"result-{turn}.json")
        if result and not retest:
            L.append(f"- {'Session' if turn == 1 else 'Repair turn'}: model `{result.get('model')}`, exit "
                     f"{result.get('exit_code')}, timed out {result.get('timed_out')}, launch failed "
                     f"{result.get('launch_failed')}, {result.get('duration_sec')} s, cost "
                     f"{_usd(result.get('cost_usd'))} ({result.get('cost_source')})")
    if meta.get("size"):
        limits = view.cfg["limits"]
        L.append("- Size: " + ", ".join(f"{k} {meta['size'].get(k)}/{limits.get(k)}"
                                        for k in ("rule_files", "rulebook_keys", "changed_lines")))
    proposal = _read(cand / "proposal.md")
    proposal = re.sub(r"(?m)^(#{1,4}) ", r"\1### ", proposal.strip()) if proposal else "(none)"  # under ###
    L += ["", "### The proposer's rationale (`proposal.md`)", "", proposal, ""]
    lines = diff.splitlines()
    L += [f"### Diff against the parent (`round-{meta['round']}.diff`, {len(lines)} lines: rulebook, rules, "
          "manifest)", "", "```diff", *(lines[:300] or ["(no change, or no child version)"])]
    if len(lines) > 300:
        L.append(f"... {len(lines) - 300} more lines in round-{meta['round']}.diff")
    L += ["```", ""]
    records = _json(cand / "stage0" / "check-result.json")
    L += ["## Stage 0", ""]
    if records is None:
        L.append("- not run")
    else:
        fails = [r for r in records if r.get("status") == "fail"]
        L.append(f"- {'passed' if not fails else f'{len(fails)} failure(s)'} "
                 f"({sum(r.get('status') == 'pass' for r in records)} checks passed)")
        L += [f"  - `{r.get('step')}` {r.get('code') or ''}: {r.get('message')}" for r in fails[:20]]
    own = view.attempts(cid)
    canary = meta.get("canary") or {}
    L += ["", "## Canary", ""]
    canary_attempts = {a["task"]: a for a in own if a["stage"] == "canary"}
    if not canary_attempts and not canary and not settings["canary"]:
        L.append("- skipped: the round started with the canary off (`--no-canary`)")
    elif not canary_attempts and not canary:
        L.append("- not run")
    else:
        activation = {_short(t): n for t, n in (canary.get("activation") or {}).items()}
        L.append(f"- preservation task {_short(canary.get('preservation_task') or '-')}; form "
                 f"{canary.get('form')}; expected decisions seen per treatment task {activation or 'none'}")
        L += ["", "| task | child |", "|---|---|"]
        L += [f"| {_short(t)} | {_result(canary_attempts.get(t))} |" for t in canary.get("tasks", canary_attempts)]
    full: dict[str, list[dict]] = {}
    for a in own:
        if a["stage"] == "full":
            full.setdefault(a["task"], []).append(a)
    n_attempts = settings["full_attempts"]
    L += ["", "## Full pass: child against parent", ""]
    if not full:
        L.append("- not run")
    else:
        if n_attempts > 1:
            L += [f"Each task ran {n_attempts} times; the child's score on a task is its pass rate over them.", ""]
        parent_score = [a for a in view.attempts(parent)
                        if selection.is_score_attempt(a, own_full=True) and a["scored"]]
        classes = {t: c for c in ("never", "always", "flaky", "unknown") for t in snap.get(c, [])}
        L += ["| task | parent class | child | child cost | parent passed | parent mean cost |",
              "|---|---|---|---|---|---|"]
        for t in view.tasks:
            on_task = [a for a in parent_score if a["task"] == t]
            costs = [a["cost_usd"] for a in on_task if a["cost_usd"] is not None]
            mine = full.get(t, [])
            child = _result(mine[0] if mine else None) if len(mine) <= 1 else \
                f"{', '.join(map(_result, mine))} ({sum(a['pass'] is True and a['scored'] for a in mine)}/{len(mine)})"
            child_cost = sum(a["cost_usd"] or 0 for a in mine) if any(a["cost_usd"] is not None for a in mine) else None
            L.append(f"| {_short(t)} | {classes.get(t, '-')} | {child} | "
                     f"{_usd(child_cost)} | {sum(a['pass'] for a in on_task)}/{len(on_task)} | "
                     f"{_usd(sum(costs) / len(costs)) if costs else 'n/a'} |")
        f = (decision or {}).get("full") or {}
        if f:
            L += ["", f"- Child total {f.get('total')} against the parent's mean {f.get('parent_mean_on_scored')} on "
                      f"{len(f.get('scored') or [])} scored tasks; rule errors {len(f.get('rule_invalid') or [])}, "
                      f"infra errors {len(f.get('infra_invalid') or [])}"]
    sent = meta.get("sentinel")
    if sent and sent.get("monitor_only"):
        results = sent.get("results") or []
        L.append(f"- {sentinel_text(sent)} (the parent's sentinels only monitor in an explore run: a drift trigger "
                 "is shown here, never a hold or a re-run of the parent)")
        if results:
            L += ["", "| sentinel task | kind | parent class | parent's result |", "|---|---|---|---|"]
            L += [f"| {_short(r['task'])} | {r['kind']} | {r['parent_class']} | {r['result']} |" for r in results]
            L.append("")
    elif sent:
        L.append(f"- Parent sentinels: {sent.get('scored')} scored, flips {sent.get('flips') or 'none'}, drift "
                 f"trigger {sent.get('trigger')}")
    confirm = meta.get("confirm")
    if confirm:
        tries = [a for a in own if a["stage"] == "confirm"]
        L.append("- Confirmation: " + ("skipped" if confirm.get("skipped") else
                                       ", ".join(f"{_short(a['task'])} {_result(a)}" for a in tries) or "no trial"))
    elif sent is not None and not evolve.round_shape(meta)["confirm"]:
        L.append(f"- Confirmation: none (the round ran {n_attempts} attempts per task; the decision judges them)")
    fresh = meta.get("fresh") or {}
    if fresh.get("state") not in (None, "none"):
        L.append(f"- Fresh pass of the flagged child: {fresh['state']} ({fresh.get('tries')} call(s))")
    if decision and decision["outcome"] == "flagged":
        L.append(f"- Score: {_num(view.score(cid))} of {len(view.tasks)}"
                 + (" (provisional)" if view.provisional(cid) else "")
                 + ", from its own full pass (an explore run has no fresh pass)")
    L += ["", "## Decision", ""]
    if decision is None:
        L.append(f"- none yet: the round is at stage `{meta['stage']}`; `evolve-continue.sh` resumes it")
    else:
        L += [f"- **{decision['outcome']}** at {decision['stage']} ({decision['decided_at']})",
              f"- {decision['summary']}"]
        L += [f"- failed check: {c}" for c in decision.get("failed_checks") or []]
    L += ["", "## Spend of this round", ""]
    costs = meta.get("costs") or {}
    L.append("- " + (", ".join(f"{k} {_usd(v)}" for k, v in costs.items() if v) or "nothing charged"))
    return "\n".join(L) + "\n", diff


def sentinel_text(sent: dict | None) -> str:
    """The sentinels of a round in a few words: `sentinels: 5 run, conditions stable` or `drift: flips (...)`."""
    if not sent:
        return "sentinels: not run"
    ran = len(sent.get("results") or []) or sent.get("scored")
    if sent.get("trigger"):
        flips = ", ".join(_short(t) for t in sent.get("flips") or []) or "none this round"
        return f"drift: {sent['trigger']} ({sent.get('scored')} scored; always-sentinel flips: {flips})"
    if not sent.get("scored"):
        return f"sentinels: {ran} run, none scored"
    return f"sentinels: {ran} run, conditions stable"


def summary_report(view: RunView) -> str:
    cfg, st, spend, run_dir = view.cfg, view.st, view.spend, view.run_dir
    trials, p = cfg.get("trials") or {}, cfg["proposer"]
    classes = _json(run_dir / "task_classes.json") or {}
    L = [f"# Explore run {st['run_id']}", "",
         f"Created {st['created_at']}; rebuilt from the run folder by loop/explore.py. Run folder: `{run_dir}`.", "",
         "## Set-up", "",
         f"- Dataset `{cfg['datasets']['evolve']}` ({st['dataset']['name']}@{st['dataset']['hash']}, "
         f"{len(view.tasks)} tasks); base version c000 = {view.metas['c000']['version_name']}",
         "- Round shape: base (N passes) -> select -> propose -> stage 0 -> child full pass of N attempts per task "
         "with the parent's sentinels beside it (monitoring only) -> decide (no confirmation at N >= 2) -> record",
         f"- Trials: manager {trials.get('manager_model')} ({trials.get('manager_thinking')}), worker "
         f"{trials.get('worker_model')} ({trials.get('worker_thinking')}); backend {cfg['backend']}; parallel "
         f"{cfg['eval']['concurrency_full']}; assumed trial cost {_usd(cfg['eval']['fallback_trial_cost_usd'])}",
         f"- Proposer: {p['kind']}" + (f" {p.get('cli')} `{p.get('model')}`" if p["kind"] != "fake" else "")
         + f", cap {_usd(p['fallback_cost_usd'])} per session",
         "- Round settings in force (for the next round): "
         f"{explore_settings.describe(explore_settings.read(run_dir))}; a flagged child is scored on its own full pass "
         "(no fresh pass)",
         f"- State: phase {st['phase']}, round {st['round']}, current {st['current'] or 'none'}, "
         f"stop {(st['stop'] or {}).get('reason', 'none')}, hold "
         + (f"{st['hold']['reason']} ({st['hold']['detail']})" if st["hold"] else "none"),
         f"- Spend: **{_usd(spend['total_usd'])}** of the cap {_usd(st['run_cap_usd'])}; by bucket "
         + (", ".join(f"{b} {_usd(u)}" for b, u in spend["by_bucket"].items()) or "none")]
    L += [f"- Cap raised {r['at']}: {_usd(r['from_usd'])} -> {_usd(r['to_usd'])} ({r['reason']})"
          for r in st["cap_raises"]]
    base = view.base
    noise = [a for a in view.attempts("c000") if a["stage"] == "noise"]
    L += ["", "## Base pass", ""]
    if base.get("mode") == "imported":
        L.append(f"- Imported: {len(base.get('trials', []))} existing trial(s) as the one base pass, from "
                 + ", ".join(f"`{s}`" for s in base.get("sources", [])) + " (spent earlier, charged $0 here unless "
                 "their results carry a cost)")
    else:
        L.append(f"- Run here: {cfg['noise']['passes']} pass(es) of {view.name('c000')}")
    L.append(f"- Base spend: {_usd(sum(e['usd'] for e in spend['entries'] if e['bucket'] == 'noise'))}")
    if classes:
        health = classes.get("health") or {}
        failed = [c["check"] for c in health.get("checks", []) if not c.get("pass")]
        L.append(f"- Task classes: {classes.get('counts')}; health checks "
                 + ("passed" if health.get("passed") else f"FAILED: {', '.join(failed)}"))
    elif st["phase"] in ("init", "noise"):
        L.append("- not complete: `evolve-continue.sh` resumes it")
    if noise:
        by_task: dict[str, list[dict]] = {}
        for a in noise:
            by_task.setdefault(a["task"], []).append(a)
        L += ["", "| task | class | results | cost |", "|---|---|---|---|"]
        for t in view.tasks:
            runs = by_task.get(t, [])
            L.append(f"| {_short(t)} | {((classes.get('tasks') or {}).get(t) or {}).get('class', '-')} | "
                     f"{' '.join(_result(a) for a in runs) or '-'} | "
                     f"{_usd(sum(a['cost_usd'] or 0 for a in runs))} |")
    L += ["", "## Rounds", ""]
    if not view.rounds:
        L.append("- none yet")
    else:
        L += ["| round | candidate | parent | outcome | child total / parent mean | settings | sentinels | cost | "
              "report |", "|---|---|---|---|---|---|---|---|---|"]
        for m in view.rounds:
            d = view.archive.decision(m["id"])
            f = (d or {}).get("full") or {}
            n_scored = len(f.get("scored") or []) if f else 0
            vs = (f"{f.get('total')} / {f.get('parent_mean_on_scored')} of {n_scored} "
                  f"({_pct(f.get('total'), n_scored)} vs {_pct(f.get('parent_mean_on_scored'), n_scored)})") if f else "-"
            name = view.name(m["id"]) + (f", re-test of {m['retest_of']}'s proposal" if m.get("retest_of") else "")
            rs = explore_settings.of_meta(m)
            shown = f"{rs['full_attempts']} attempt{'s' if rs['full_attempts'] != 1 else ''}, canary " \
                    f"{'on' if rs['canary'] else 'off'}" + \
                    (f", proposer {rs['proposer_service_tier']}" if rs.get("proposer_service_tier") else "")
            sent = m.get("sentinel")
            sentinel_cell = "-" if not sent else (sentinel_text(sent) if sent.get("monitor_only") else
                                                  f"trigger {sent.get('trigger')}")
            L.append(f"| {m['round']} | {name} | {m['parent']} | "
                     f"{d['outcome'] if d else 'in progress: ' + m['stage']} | {vs} | {shown} | {sentinel_cell} | "
                     f"{_usd(view.cost({m['id']}))} | [round-{m['round']}.md](round-{m['round']}.md) |")
    best, score = view.best()
    L += ["", "## Current best version", "",
          f"- **{view.name(best)}**: score {_num(score)} of {len(view.tasks)} ({_pct(score, len(view.tasks))}"
          + ("; provisional" if view.provisional(best) else "") + "; base "
          f"{_num(view.score('c000'))}, {_pct(view.score('c000'), len(view.tasks))}) (the highest-scoring flagged version; "
          f"the base when nothing was accepted); folder `{view.archive.version_dir(best)}`",
          f"- Flagged versions: {', '.join(view.name(c) for c in st['flagged'])}"]
    if view.rounds:
        nxt, why = view.next_parent(view.rounds[-1])
        L.append(f"- The next round would build on {view.name(nxt)}: {why}")
    L += ["", "## Continue", "", "```", f"{continue_command(run_dir)} [--budget-usd X]", "```", ""]
    if st["hold"]:
        L += [f"The run is held ({st['hold']['reason']}); look first, then add `--release-hold \"<reason>\"`.", ""]
    return "\n".join(L)


def _pct(value: object, of: int) -> str:
    try:
        return f"{100 * float(value) / of:.0f}%" if of else "-"
    except (TypeError, ValueError):
        return "-"


def write_reports(run_dir: Path) -> Path:
    """`<run>/report/round-<n>.md` (and `.diff`) for every round and `<run>/report/summary.md`, from the run folder."""
    view = RunView(run_dir)
    report = run_dir / "report"
    report.mkdir(exist_ok=True)
    for meta in view.rounds:
        text, diff = round_report(view, meta)
        write_text_atomic(report / f"round-{meta['round']}.md", text)
        write_text_atomic(report / f"round-{meta['round']}.diff", diff)
    write_text_atomic(report / "summary.md", summary_report(view))
    return report


# ------------------------------------------------------------------------------------------- command line
START_HELP = f"""\
Create an explore run of the Silo-Bench Evolver, run its base and its first round(s), and write the reports.

A trial is one Silo-Bench team run under a version's rulebook.py and wiring.json; it passes when every agent
finalized the correct answer. --model names the team's model: local/<served model name> with --api-base for a model
server of your own, or scripted/scripted for a stand-in that calls no model (free; it checks the pipeline).
--backend fake runs the loop alone on fixture trials.

A round runs up to about canary 3 (none with --no-canary, the default) + full pass (tasks x --full-attempts) +
sentinels 5 + confirmation 3 (none at --full-attempts 2 or more) team runs, plus up to two proposer turns. There is
no fresh pass: an accepted child is scored on its own full pass. The parent's 5 sentinels run all at once beside the
full pass and only monitor. The base passes run as parallel one-pass calls.

Money: team runs on your own model server are free and recorded as $0 (with --usd-per-mtok-in/out their token cost
is recorded instead). The proposer session is paid: at most --proposer-cap-usd each. --trial-cost-usd is the
ASSUMED cost of one team run (default {DEFAULT_TRIAL_COST_USD}): the stage caps (trial cost x planned runs x
{CAP_MARGIN}), the reserve a round needs and the default budget scale with it.

Before a base pass and before every round: one tiny request with the proposer's key, and GET /models on each model
server. A refused key, an account with no credits or a server that does not answer stop the run with exit 2 before
anything is spent; --skip-credit-check skips the check.
"""


FULL_ATTEMPTS_HELP = ("the child's full pass runs every task N times (evaluate.sh --attempts N); its score on a task "
                      "is its pass rate over the N attempts, and the full pass costs N x the tasks")
NO_CANARY_HELP = "skip the canary state: stage 0 goes straight to the full pass"
CREDIT_HELP = ("skip the credit and key check: before a base pass run for real and before every round, one tiny "
               "request (a few tokens, well under a cent) per (provider, key) of the trial and proposer models "
               "(openai, moonshotai); no credits or a refused key stop with exit 2 before anything is spent")
CONTINUE_HELP = """\
Resume an explore run: raise its cap if asked, finish a round left mid-way, run N more rounds, and rebuild the
reports.

--full-attempts N, --no-canary, --canary, --proposer-service-tier T: change the round settings for the rounds
started from now on (a round in progress keeps the settings it started with); the values in force are printed.
While another process runs the run, `--rounds 0` with these flags only changes the settings, and that process's next
round uses them.

--retest cNNN: the first of the N rounds re-tests the proposal of cNNN, a round that was voided (for example
void:canary_infra when the trial account ran out of credits), so its change was never measured. The new candidate
reuses cNNN's version (renamed), proposal.md and check_plan.json on cNNN's parent: no proposer session, no proposer
cost; then stage 0, canary, full pass and the decision as in any round (a stage 0 finding rejects it: there is no
session to repair). With --rounds N, N-1 normal rounds follow. cNNN's own decision and files are never changed.

Credit check: before a base pass run for real and before every round, one tiny request (a few tokens, well under a
cent) per (provider, key) of the trial and proposer models (openai, moonshotai; others skipped with a note). No
credits or a refused key stop with exit 2 before anything is spent; network trouble is a warning.
"""


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="explore.py", description=__doc__.split("\n\n")[0])
    sub = top.add_subparsers(dest="command", required=True)
    s = sub.add_parser("start", prog="evolve-start.sh", description=START_HELP,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    s.add_argument("--version", default=evolve.DEFAULT_BASE_VERSION,
                   help="c000: a Silo version folder (a name under decorum/evolver_silo/versions, or a path; "
                        f"default {evolve.DEFAULT_BASE_VERSION}: no rules, every pair connected)")
    s.add_argument("--dataset", required=True,
                   help="a silobench dataset: a name under decorum/evolver_silo/splits/, or a file path "
                        "(silo/make_datasets.py builds them)")
    s.add_argument("--arm", choices=evolve.ARMS, default=gates.DEFAULT_ARM,
                   help="what a candidate may change: rules (rulebook.py), topology (wiring.json) or both (default)")
    s.add_argument("--base-results", nargs="+", metavar="PATH",
                   help="refused by this arm (it imports phase 1's forum trials): omit it; the base pass(es) run "
                        "for real")
    s.add_argument("--jobs-dir", help="re-root the summary's trial folders under this folder (default: as listed)")
    s.add_argument("--base-passes", type=int, default=1, help="base passes run for real (default 1; with one "
                   "pass every task is always or never)")
    s.add_argument("--model", help="the team's model, <provider>/<model>: local/<served model name> for your own "
                   "model server, scripted/scripted for the free stand-in (needed unless --backend fake)")
    s.add_argument("--thinking", choices=proposer_lib.TRIAL_THINKING, default=DEFAULT_THINKING,
                   help="on (the server's deployed setting, default) or off (enable_thinking: false)")
    s.add_argument("--api-base", help="the model server's /v1 address, or several separated by commas "
                   "(default: $SILO_API_BASE); the key is read from SILO_API_KEY (environment, else ENV_FILE)")
    s.add_argument("--max-rounds", type=int, help="round limit of a team run (launcher default 30)")
    s.add_argument("--temperature", type=float)
    s.add_argument("--top-p", type=float)
    s.add_argument("--top-k", type=int)
    s.add_argument("--max-tokens", type=int, help="output limit per model call, thinking included")
    s.add_argument("--context-limit", type=int, help="an agent whose prompt reaches this many tokens is stopped")
    s.add_argument("--agent-threads", type=int, help="how many agents of one round run at once (0, the default: all; 1: one after "
                   "another, the benchmark's original order)")
    s.add_argument("--extra-body", help="JSON sent with every model request")
    s.add_argument("--runs-per-endpoint", help="at most n team runs on each model server at once (n or n,n,...), "
                   "shared with every other runner that uses the same --slots-dir")
    s.add_argument("--slots-dir", help="the lock files of --runs-per-endpoint")
    s.add_argument("--usd-per-mtok-in", type=float, help="input price, USD per million tokens (default 0: free)")
    s.add_argument("--usd-per-mtok-out", type=float, help="output price, USD per million tokens (default 0: free)")
    s.add_argument("--scripted-pass-rate", type=float, help="scripted/scripted only: the share of team runs that "
                   "submit the right answer (default 1)")
    s.add_argument("--trial-timeout-sec", type=float, help="one team run is ended after this long (default 21600)")
    s.add_argument("--tasks-dir", help="the task folders (default: $SILO_TASKS_DIR, else decorum/evolver_silo/tasks)")
    s.add_argument("--silo-bench-dir", help="the Silo-Bench checkout (default: $SILO_BENCH_DIR, else the folder "
                   "this repository was cloned into)")
    s.add_argument("--python", help="the command that runs Python with Silo-Bench's packages (default: "
                   "$SILO_PYTHON, else the checkout's .venv, else `uv run --project <checkout> python`)")
    s.add_argument("--backend", choices=BACKENDS, default="local",
                   help="local (Silo-Bench team runs through silo/run_silo.py), fake (free: loop/fake, for tests "
                        "and smoke runs)")
    s.add_argument("--parallel", type=int, default=None,
                   help=f"trials at once in a full pass (and the base call), plus the sentinels beside it. Default: "
                        f"local {DEFAULT_PARALLEL}; fake: tasks x the larger of --full-attempts and "
                        f"--base-passes, at most {MAX_DEFAULT_PARALLEL} (e.g. 40 for 20 tasks x 2)")
    s.add_argument("--rounds", type=int, default=1, help="rounds to run after the base (default 1)")
    s.add_argument("--budget-usd", type=float, help="the run's hard cap (default: base + rounds x a whole round at "
                   "--trial-cost-usd, plus two proposer caps per round)")
    s.add_argument("--proposer-cap-usd", type=float, default=DEFAULT_PROPOSER_CAP_USD,
                   help=f"cost cap of one proposer session (default {DEFAULT_PROPOSER_CAP_USD})")
    s.add_argument("--trial-cost-usd", type=float, default=DEFAULT_TRIAL_COST_USD,
                   help=f"ASSUMED cost of one team run (default {DEFAULT_TRIAL_COST_USD}): it sets the stage caps "
                        "and the default budget; a local model is free whatever it says")
    s.add_argument("--proposer-model", help="another model for the Codex proposer (default gpt-6.2-sol), for "
                   "example gpt-6-luna; needs --proposer-usd-in and --proposer-usd-out unless its prices are known")
    s.add_argument("--proposer-usd-in", type=float, help="the proposer model's input price, USD per million tokens")
    s.add_argument("--proposer-usd-out", type=float, help="its output price, USD per million tokens")
    s.add_argument("--proposer-usd-cache-read", type=float, help="its cached-input price (default: the input price)")
    s.add_argument("--proposer-service-tier", choices=proposer_lib.SERVICE_TIERS,
                   help="the OpenAI service tier of the Codex proposer's requests (flex: half price, slower; give "
                        "the flex prices with --proposer-usd-*)")
    s.add_argument("--proposer-usd-cache-write", type=float, help="its cache-write price (default: the input price)")
    s.add_argument("--proposer", choices=PROPOSERS, default="codex",
                   help="codex (gpt-6.2-sol in the decorum-proposer-silo:latest container, paid) or fake (free)")
    s.add_argument("--config", default=str(DEFAULT_CONFIG), help="base yaml (default loop/configs/pilot.yaml)")
    s.add_argument("--seed", type=int, help="run.seed (default: the base yaml's)")
    s.add_argument("--workspace-root", help="proposer workspaces (default: the base yaml's)")
    s.add_argument("--out", help="run folder <tree>/decorum/evolver_silo/runs/<id> (default runs/explore-<UTC stamp>)")
    s.add_argument("--full-attempts", type=int, default=1, metavar="N", help=FULL_ATTEMPTS_HELP + " (default 1)")
    start_canary = s.add_mutually_exclusive_group()
    start_canary.add_argument("--canary", dest="no_canary", action="store_false",
                              help="run the canary (3 trials) before each full pass; off by default for an explore run: "
                                   "with a cheap trial model it saves little and costs a stage of time")
    start_canary.add_argument("--no-canary", dest="no_canary", action="store_true",
                              help=NO_CANARY_HELP + " (the default)")
    s.set_defaults(no_canary=True)
    s.add_argument("--skip-credit-check", action="store_true", help=CREDIT_HELP)
    s.set_defaults(func=cmd_start)
    c = sub.add_parser("continue", prog="evolve-continue.sh", description=CONTINUE_HELP,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    c.add_argument("--run", required=True, help="the run folder (or its id under decorum/evolver_silo/runs/)")
    c.add_argument("--rounds", type=int, default=1, help="more rounds to start (default 1)")
    c.add_argument("--budget-usd", type=float, help="raise the run's cap to this (evolve.py raise-cap)")
    c.add_argument("--release-hold", metavar="REASON", help="clear a hold first (evolve.py release-hold)")
    c.add_argument("--retest", metavar="cNNN", help="the first of the --rounds rounds re-tests the proposal of cNNN, a "
                   "round that was voided (outcome void:...): no proposer session and no proposer cost; then stage 0, "
                   "canary, full pass and the decision as usual. Refused for a rejected or flagged candidate and while "
                   "a round is in progress")
    c.add_argument("--full-attempts", type=int, metavar="N",
                   help=FULL_ATTEMPTS_HELP + ", for the rounds started from now on (default: the value in force)")
    canary = c.add_mutually_exclusive_group()
    canary.add_argument("--no-canary", dest="canary", action="store_false", default=None,
                        help=NO_CANARY_HELP + ", for the rounds started from now on")
    canary.add_argument("--canary", dest="canary", action="store_true", default=None,
                        help="run the canary again (after --no-canary), for the rounds started from now on")
    c.add_argument("--proposer-service-tier", choices=explore_settings.PROPOSER_TIERS,
                   help="the OpenAI service tier of the Codex proposer's sessions, for the rounds started from now "
                   "on (default: the value in force; at first the config's proposer.service_tier). standard sends "
                   "no tier; the session's prices are rescaled from the config's tier (flex is half the standard "
                   "price)")
    c.add_argument("--skip-credit-check", action="store_true", help=CREDIT_HELP)
    c.set_defaults(func=cmd_continue)
    return top


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:  # --help is 0, a usage error 2
        return int(e.code or 0)
    try:
        return args.func(args)
    except evolve.Exit as e:
        print(f"explore {args.command}: {e.message}", file=sys.stderr)
        return e.code
    except (ExploreError, dataset_file.DatasetError, collect.UsageError, ArchiveError) as e:
        print(f"explore {args.command}: {e}", file=sys.stderr)
        return evolve.ENV


if __name__ == "__main__":
    sys.exit(main())
