"""Select and test: VALIDATION and TEST after an explore run (owner decision, 2026-12-02).

An explore run (`run.kind: explore`) evolves on one dataset and has no VALIDATION or TEST split, so `evolve.py
finalists` and `test` refuse it (`finalists.refuse`). This command is the explore run's selection and test:

    finalists = the top K accepted (flagged) versions by EVOLVE score (default 3; c000 is not a finalist)
      -> VALIDATION: each finalist N passes (default 2) of the validation dataset, all in one window
      -> winner = the highest validation score (ties: the higher EVOLVE score, then the lower id)
      -> TEST, once: the winner, and the run's base c000 (`--no-base-arm` drops it), M passes (default 2) of the test
         dataset, in one window (each pass its own one-attempt call)
      -> report: the arms beside the TEST baselines already run (`results/baseline/test_baselines_trials.csv`:
         forum base-1, majority vote, peer review), with paired exact McNemar tests on (task, pass)

The base is not a VALIDATION finalist: VALIDATION only chooses among the evolved versions, and the TEST compares
the winner with the existing baselines. The base arm on TEST is the prompt arm's unevolved control (lead mode has no
existing TEST result). Validation scores are selection data, never the result: the winner's is a best-of-K.

    python decorum/evolver_prompt/loop/explore_select.py --run <run> [--dry-run]
        [--finalists 3] [--validation-passes 2] [--test-passes 2] [--no-base-arm]
        [--validation <dataset file>] [--test <dataset file>] [--baselines <csv>] [--parallel N]
    python decorum/evolver_prompt/loop/explore_select.py --run <run> --report      (the report again, no calls)

Files, all under `<run>/finalists/` (the rules arm's layout; explore runs never use finalists.py's folder):
`finalists.json` (finalists, settings, validation scores, winner, test arms; frozen at the first call: VALIDATION
is used once and the TEST runs once), `validation/<cNNN>/pass-<n>/`, `test/<arm>/pass-<n>/` (every pass its own
one-attempt call: contracts/cli.md runs a call's attempts one after another, so all passes start together in one
window), `test_trials.csv` (phase 1's baseline columns; conditions `prompt-evolved` and `prompt-base`; the rules arm
writes `rules-evolved`), `report.md`. Every trial runs with the TEST baselines' per-trial cap
(`--usd-per-trial`, default 3: `BUDGET_USD` -> `limits.usd_per_trial`). Every call is the run's own `evaluate.sh`
call (the run's backend, models, thinking levels, host lock and kernel), charged to the run's `spend.json` (buckets
`validation`, `test`) under its cap. A killed command is resumed by running it again: finished calls are read,
never repeated; an unfinished call resumes with `--resume`.

Exit codes as `evolve.py`: 0 done (or `--dry-run`), 1 a call failed after its resume, 2 refused, 3 the run's cap.
"""

from __future__ import annotations

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import csv
import json
import math
import os
import sys
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Mapping, Sequence

from loop import finalists as fin
from loop import hashes
from loop import select as selection
from loop.archive import money, read_json, utc_now, write_json_atomic
from loop.backend import EvalRequest

OK, CRASH, ENV, CAP = fin.OK, fin.CRASH, fin.ENV, fin.CAP
BASE = "c000"
SELECT = "finalists"  # <run>/finalists/ as the rules arm (explore runs never use finalists.py's folder)
RECORD = "finalists.json"
ARM = "prompt"
CONDITIONS = {"winner": "prompt-evolved", "base": "prompt-base"}  # the rules arm writes rules-evolved
DEFAULT_VALIDATION = "decorum/evolver/splits/validation-20.json"
DEFAULT_TEST = "decorum/evolver/splits/test-30.json"
DEFAULT_BASELINES = "results/baseline/test_baselines_trials.csv"
CSV_COLUMNS = ("instance_id", "reward", "valid", "end", "infra", "cost", "dur_min", "calls", "agents", "sandbox_h",
               "condition", "pass", "order", "job", "cls", "repo", "language")
PRIME_MAX_PARALLEL = 150  # every planned trial at once on Prime, up to the shared admission ledger (150)
CAP_MARGIN = 1.5  # a call's cost cap: planned trials x the assumed trial cost x 1.5 (as the explore rounds)
RESAMPLES = 10_000


class SelectError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ------------------------------------------------------------------------------------------- pure parts
def evolve_scores(state: Mapping, attempts_of) -> dict[str, Fraction]:
    """SC-2 of every flagged version other than c000, its own full pass counting (`own_full`: an explore run's score
    rule, `decisions.own_full_score`)."""
    tasks = state["dataset"]["tasks"]
    return {cid: selection.score(attempts_of(cid), tasks, True) for cid in state["flagged"] if cid != BASE}


def pick(scores: Mapping[str, Fraction], k: int) -> list[str]:
    """The top `k` by EVOLVE score; ties: the lower id (the older version)."""
    return sorted(scores, key=lambda c: (-scores[c], selection.id_number(c)))[:k]


def choose(validation: Mapping[str, Fraction], scores: Mapping[str, Fraction]) -> str:
    """The highest validation score; ties: the higher EVOLVE score, then the lower id."""
    return min(validation, key=lambda c: (-validation[c], -scores.get(c, Fraction(0)), selection.id_number(c)))


def parallel_total(backend_label: str, configured: int, planned: Sequence[int], given: int | None) -> int:
    """Trials at once in a window: `--parallel`, else on Prime (and the fake backend) every planned trial at once up to
    100, else the run's `eval.concurrency_total` (a local host)."""
    if given is not None:
        return max(1, given)
    if backend_label in ("prime", "fake"):
        return max(1, min(PRIME_MAX_PARALLEL, sum(planned)))
    return configured


def call_cap(trials: int, trial_cost: float) -> float:
    return math.ceil(trials * trial_cost * CAP_MARGIN * 100) / 100


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """The Wilson score interval of k of n (percent): the interval the baseline table uses for solve rates."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (100 * (centre - half), 100 * (centre + half))


def condition_rows(rows: Sequence[Mapping]) -> dict[str, list[Mapping]]:
    out: dict[str, list[Mapping]] = {}
    for r in rows:
        out.setdefault(r["condition"], []).append(r)
    return out


def _valid(r: Mapping) -> bool:
    return str(r.get("valid")).lower() == "true"


def summary_line(name: str, rows: Sequence[Mapping]) -> str:
    """One table row: valid/trials, solve rate (Wilson 95%), per pass, hard, medium, $/trial, $/solve."""
    valid = [r for r in rows if _valid(r)]
    solved = [r for r in valid if float(r["reward"] or 0) >= 1]
    lo, hi = wilson(len(solved), len(valid))
    per_pass = []
    for p in sorted({str(r["pass"]) for r in rows}):
        v = [r for r in valid if str(r["pass"]) == p]
        per_pass.append(f"{100 * sum(float(r['reward'] or 0) >= 1 for r in v) / len(v):.0f}%" if v else "-")
    by_cls = []
    for cls in ("hard", "medium"):
        v = [r for r in valid if r.get("cls") == cls]
        by_cls.append(f"{100 * sum(float(r['reward'] or 0) >= 1 for r in v) / len(v):.0f}%" if v else "-")
    cost = sum(float(r["cost"] or 0) for r in rows)
    rate = f"{100 * len(solved) / len(valid):.0f}% ({lo:.0f}–{hi:.0f})" if valid else "-"
    per_trial = f"${cost / len(rows):.3f}" if rows else "-"
    per_solve = f"${cost / len(solved):.3f}" if solved else "-"
    return (f"| {name} | {len(valid)}/{len(rows)} | {rate} | {' / '.join(per_pass)} | {by_cls[0]} | {by_cls[1]} | "
            f"{per_trial} | {per_solve} |")


def paired(a: Sequence[Mapping], b: Sequence[Mapping]) -> tuple[int, int, int, float]:
    """Exact McNemar on the (task, pass) pairs both conditions scored: (pairs, a only, b only, p)."""
    def solved(rows):
        return {(r["instance_id"], str(r["pass"])): float(r["reward"] or 0) >= 1 for r in rows if _valid(r)}
    sa, sb = solved(a), solved(b)
    keys = sorted(set(sa) & set(sb))
    only_a = sum(1 for k in keys if sa[k] and not sb[k])
    only_b = sum(1 for k in keys if sb[k] and not sa[k])
    return len(keys), only_a, only_b, fin.mcnemar_exact(only_a, only_b)


# ------------------------------------------------------------------------------------------- the run
def _open(run_arg: str, need_backend: bool):
    from loop import evolve

    from loop import explore

    archive = evolve._existing_archive(run_arg)
    cfg = archive.config()
    if cfg["run"]["kind"] != "explore":
        raise SelectError(ENV, "select-and-test is for explore runs; a main run has evolve.py finalists and test")
    explore.ensure_scenario(cfg)  # a fake backend reads the run's scenario, as the rounds did
    explore.ensure_task_text(evolve._tree(archive.run_dir))
    return archive


def _run(archive, need_backend: bool) -> fin.Run:
    return fin._open(argparse.Namespace(run=str(archive.run_dir)), None, need_backend=need_backend)


def _select_dir(run: fin.Run) -> Path:
    return run.run_dir / SELECT


def _dataset(run: fin.Run, value: str) -> dict:
    from loop import evolve

    path = Path(value)
    if not path.is_absolute():
        path = run.tree / value
    try:
        return evolve.load_dataset(run.tree, str(path))
    except evolve.Exit as e:
        raise SelectError(ENV, e.message) from e


def refuse_while_running(run: fin.Run) -> None:
    """Every round must have ended: a candidate still `in_progress` is a round to finish first
    (`evolve-continue.sh --run <run> --rounds 1`)."""
    busy = [m["id"] for m in run.archive.all() if m["status"] == "in_progress"]
    if busy:
        raise SelectError(ENV, f"{', '.join(busy)} is in progress: finish the round first "
                               f"(evolve-continue.sh --run {run.run_dir} --rounds 1)")
    if not (run.run_dir / "task_classes.json").exists():
        raise SelectError(ENV, "the base pass has not finished: there is nothing to select")


def _record_path(run: fin.Run) -> Path:
    return _select_dir(run) / RECORD


def make_plan(run: fin.Run, args: argparse.Namespace) -> dict:
    """`finalists/finalists.json`, frozen at the first call: the finalists, the datasets (hashes), passes, arms and
    the per-trial cap. A command run again uses the frozen record; other flags are refused rather than silently
    changing a started selection."""
    path = _record_path(run)
    scores = evolve_scores(run.state(), run.archive.attempts)
    validation = _dataset(run, args.validation)
    test = _dataset(run, args.test)
    plan = {"schema_version": 1, "arm": ARM, "created_at": utc_now(), "run": run.run_dir.name,
            "finalists": pick(scores, args.finalists),
            "evolve_scores": {c: float(s) for c, s in scores.items()},
            "usd_per_trial": args.usd_per_trial,
            "validation": {"dataset": validation["ref"], "path": str(validation["path"]), "hash": validation["hash"],
                           "passes": args.validation_passes, "scores": None},
            "test": {"dataset": test["ref"], "path": str(test["path"]), "hash": test["hash"],
                     "passes": args.test_passes, "arms": None, "base_arm": not args.no_base_arm,
                     "started_at": None, "completed_at": None},
            "winner": None}
    if path.exists():
        old = read_json(path)
        same = old["finalists"] == plan["finalists"] and old["usd_per_trial"] == plan["usd_per_trial"] and all(
            old[s][k] == plan[s][k] for s in ("validation", "test") for k in ("hash", "passes")) and \
            old["test"]["base_arm"] == plan["test"]["base_arm"]
        if not same:
            raise SelectError(ENV, f"{path} was made with other finalists, datasets, passes or per-trial cap; the "
                                   "selection is fixed once started (run with the same flags, or --report)")
        return old
    write_json_atomic(path, plan)
    return plan


def pass_dir(base: Path, n: int) -> Path:
    """One pass = one one-attempt call (contracts/cli.md runs a call's attempts one after another): `pass-<n>`, so the
    ledger entry is `<owner>:<bucket>:<n>`."""
    return base / f"pass-{n}"


def _requests(run: fin.Run, items: Sequence[tuple[str, str, Path]], dataset: dict, passes: int,
              bucket: str, total: int) -> list[EvalRequest]:
    """One one-attempt request per (owner, cid, folder) and pass, all for one window; concurrency split evenly."""
    st = run.state()
    calls = [(owner, cid, pass_dir(folder, n)) for owner, cid, folder in items for n in range(1, passes + 1)]
    per = max(1, total // max(1, len(calls)))
    return [EvalRequest(version_dir=run.archive.version_dir(cid), dataset=dataset["path"], out=out, bucket=bucket,
                        candidate=owner, concurrency=per, max_cost_usd=0.0,
                        version_sha256=run.archive.get(cid)["version_sha256"], attempts=1,
                        resume=(out / "results.json").exists(), models_baseline=tuple(st["models_baseline"]),
                        mode=fin.MODE)
            for owner, cid, out in calls]


def _call_usd(run: fin.Run, req: EvalRequest) -> float:
    entry_id = f"{req.candidate}:{req.bucket}:{req.out.name.rsplit('-', 1)[-1]}"
    return sum(e["usd"] for e in run.archive.spend()["entries"] if e["id"] == entry_id)


def _window(run: fin.Run, requests: list[EvalRequest], n_tasks: int, what: str,
            usd_per_trial: float) -> dict[Path, dict]:
    """Run the unfinished calls in one window (finished ones read and charged), each capped at its planned trials x
    the assumed trial cost x 1.5, after checking the run's cap covers them; every trial under the baselines' per-trial
    cap (`BUDGET_USD` -> `limits.usd_per_trial`). Returns results.json by out folder."""
    done: dict[Path, dict] = {}
    todo = []
    for req in requests:
        prior = fin._finished(run, req)
        if prior is not None:
            done[req.out] = prior.results
        else:
            todo.append(req)
    if todo:
        fin._pause_on_stop_file(run, what)
        fin._check_kernel(run)
        for req in todo:
            if hashes.hash_version(req.version_dir) != req.version_sha256:
                raise SelectError(ENV, f"the archived version of {req.candidate} changed (EA-42)")
        trial_cost = float(run.config["eval"]["fallback_trial_cost_usd"])
        own = sum(_call_usd(run, r) for r in todo)
        left = money(run.state()["run_cap_usd"] - run.archive.spent() + own)
        caps = [call_cap(r.attempts * n_tasks, trial_cost) for r in todo]
        if left < sum(caps):
            raise SelectError(CAP, f"{what} needs up to ${sum(caps):.2f} (planned trials x ${trial_cost:g} x "
                                   f"{CAP_MARGIN}) and ${left:.2f} is left under the run's cap: raise it with "
                                   f"evolve-continue.sh --run {run.run_dir} --rounds 0 --budget-usd <X>")
        run.backend.concurrency_total = max(run.backend.concurrency_total, sum(r.concurrency for r in todo))
        os.environ["BUDGET_USD"] = f"{usd_per_trial:g}"  # read by the launcher (run_prime.py, run_baseline.sh)
        launched = fin._launch(run, [replace(r, max_cost_usd=c) for r, c in zip(todo, caps)], retry_under_hold=False)
        try:
            fin._raise_on_status(run, launched, what)
        except fin.FinalistsError as e:
            raise SelectError(e.code, e.message) from e
        done.update({r.request.out: r.results for r in launched})
    return done


def _trials_by_owner(requests: Sequence[EvalRequest], results: Mapping[Path, dict], fallback: float) -> dict:
    """Each owner's trials over its pass calls, `attempt` set to the pass number."""
    out: dict[str, list[dict]] = {}
    for req in requests:
        n = int(req.out.name.rsplit("-", 1)[-1])
        out.setdefault(req.candidate, []).extend({**t, "attempt": n} for t in fin.read_trials(results[req.out],
                                                                                              fallback))
    return out


def run_validation(run: fin.Run, plan: dict, parallel: int | None) -> dict:
    """VALIDATION once: each finalist `passes` one-attempt calls, all in one window; the scores and the winner go
    into finalists.json (VALIDATION is used once)."""
    if plan["validation"]["scores"] is not None:
        return plan
    finalists = plan["finalists"]
    dataset = _dataset(run, plan["validation"]["path"])
    if dataset["hash"] != plan["validation"]["hash"]:
        raise SelectError(ENV, "the validation dataset changed since finalists.json was written")
    passes = plan["validation"]["passes"]
    total = parallel_total(run.config["backend"], run.config["eval"]["concurrency_total"],
                           [len(dataset["tasks"])] * passes * len(finalists), parallel)
    requests = _requests(run, [(cid, cid, _select_dir(run) / "validation" / cid) for cid in finalists], dataset,
                         passes, "validation", total)
    results = _window(run, requests, len(dataset["tasks"]), "VALIDATION", plan["usd_per_trial"])
    trials = _trials_by_owner(requests, results, float(run.config["eval"]["fallback_trial_cost_usd"]))
    scores, record = {}, {}
    for cid in finalists:
        score, totals, scored = fin.validation_score(trials[cid], dataset["tasks"])
        scores[cid] = score
        record[cid] = {"evolve_score": plan["evolve_scores"][cid], "score": float(score),
                       "pass_rate": round(float(score) / len(dataset["tasks"]), 4), "totals": totals,
                       "scored": scored, "cost_usd": round(sum(t["cost_usd"] or 0 for t in trials[cid]), 4)}
    plan["winner"] = choose(scores, {c: Fraction(plan["evolve_scores"][c]).limit_denominator() for c in finalists})
    plan["validation"]["scores"] = record
    write_json_atomic(_record_path(run), plan)
    run.event("select_validation", winner=plan["winner"], scores={c: float(s) for c, s in scores.items()})
    return plan


def test_arms(plan: Mapping) -> list[tuple[str, str]]:
    """(arm name, candidate id): the winner, then the base unless `--no-base-arm`."""
    arms = [("winner", plan["winner"])]
    if plan["test"]["base_arm"]:
        arms.append(("base", BASE))
    return arms


def test_requests(run: fin.Run, plan: Mapping, dataset: dict, total: int) -> list[EvalRequest]:
    return _requests(run, [(name, cid, _select_dir(run) / "test" / name) for name, cid in test_arms(plan)], dataset,
                     plan["test"]["passes"], "test", total)


def run_test(run: fin.Run, plan: dict, parallel: int | None) -> dict[Path, dict]:
    """TEST once: every pass of every arm a one-attempt call, all in one window. Run again after a kill, it resumes;
    after it completed, it only reads."""
    dataset = _dataset(run, plan["test"]["path"])
    if dataset["hash"] != plan["test"]["hash"]:
        raise SelectError(ENV, "the test dataset changed since finalists.json was written")
    arms = test_arms(plan)
    if plan["test"]["started_at"] is None:
        plan["test"]["started_at"] = utc_now()
        plan["test"]["arms"] = {name: {"candidate": cid, "condition": CONDITIONS[name],
                                       "version_sha256": run.archive.get(cid)["version_sha256"]} for name, cid in arms}
        write_json_atomic(_record_path(run), plan)
    total = parallel_total(run.config["backend"], run.config["eval"]["concurrency_total"],
                           [len(dataset["tasks"])] * plan["test"]["passes"] * len(arms), parallel)
    results = _window(run, test_requests(run, plan, dataset, total), len(dataset["tasks"]), "TEST",
                      plan["usd_per_trial"])
    if plan["test"]["completed_at"] is None:
        plan["test"]["completed_at"] = utc_now()
        write_json_atomic(_record_path(run), plan)
        run.event("select_test", arms=[a for a, _ in arms])
    return results


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def trial_extras(out: Path, trial_dir: str) -> dict:
    """The CSV's `calls`, `agents` and `sandbox_h` from a trial's files, when they are there: the kernel summary's
    `llm_calls` and `agents` (the lead and its subagents), and Prime's `prime.json` sandboxes (agent and verifier)
    `seconds`, summed, in hours. Empty when a file is missing (a local trial has no prime.json)."""
    folder = Path(trial_dir) if Path(trial_dir).is_absolute() else out / trial_dir
    if folder.name == "decorum" and folder.parent.name == "agent":  # results.json names <trial>/agent/decorum
        folder = folder.parent.parent
    summary = _read(folder / "agent" / "decorum" / "summary.json")
    agents = summary.get("agents")
    prime = _read(folder / "prime.json").get("sandboxes")
    seconds = [b.get("seconds") for b in prime.values() if isinstance(b, dict)] if isinstance(prime, dict) else []
    return {"calls": summary.get("llm_calls", ""),
            "agents": len(agents) if isinstance(agents, (list, dict)) else (agents if agents is not None else ""),
            "sandbox_h": sum(seconds) / 3600 if seconds and all(isinstance(x, (int, float)) for x in seconds) else ""}


def test_rows(run: fin.Run, plan: Mapping, baseline: Sequence[Mapping]) -> list[dict]:
    """The arms' TEST trials in phase 1's baseline CSV columns: task class, repository and language from the
    baseline rows of the same task; agents = the lead + its subagents; fields this harness does not record empty."""
    meta = {r["instance_id"]: r for r in baseline}
    rows = []
    for name, _cid in test_arms(plan):
        for n in range(1, plan["test"]["passes"] + 1):
            out = pass_dir(_select_dir(run) / "test" / name, n)
            res = read_json(out / "results.json")
            for entry in res["attempts"]:
                for trial in entry["trials"]:
                    m = meta.get(trial["task"], {})
                    extras = trial_extras(out, trial.get("trial_dir") or "")
                    rows.append({"instance_id": trial["task"],
                                 "reward": 1.0 if trial["outcome"] == "passed" else 0.0,
                                 "valid": trial["validity"] != "infra_invalid", "end": trial.get("end_reason") or "",
                                 "infra": trial.get("infra_reason") or "", "cost": trial.get("cost_usd"),
                                 "dur_min": (trial["duration_sec"] / 60) if trial.get("duration_sec") else "",
                                 **extras, "condition": CONDITIONS[name], "pass": n, "order": "",
                                 "job": f"{run.run_dir.name}/{SELECT}/test/{name}/pass-{n}", "cls": m.get("cls", ""),
                                 "repo": m.get("repo", ""), "language": m.get("language", "")})
    return rows


def read_baselines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_report(run: fin.Run, plan: Mapping, rows: Sequence[Mapping], baseline: Sequence[Mapping],
                 baselines_path: Path) -> Path:
    out = _select_dir(run)
    scores = plan["validation"]["scores"]
    if rows:
        with open(out / "test_trials.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
            w.writeheader()
            w.writerows(rows)
    L = [f"# Select and test: {run.run_dir.name}", "",
         f"Finalists (top {len(plan['finalists'])} accepted by EVOLVE score): "
         + (", ".join(f"{c} ({plan['evolve_scores'][c]:g})" for c in plan["finalists"]) or "none"), ""]
    if scores:
        L += [f"## VALIDATION ({plan['validation']['dataset']}, {plan['validation']['passes']} passes): selection "
              "data, not a result", "", "| finalist | EVOLVE score | validation score | pass rate | per pass | scored | "
              "cost |", "|---|---|---|---|---|---|---|"]
        for cid, f in scores.items():
            L.append(f"| {cid}{' (winner)' if cid == plan['winner'] else ''} | {f['evolve_score']:g} | "
                     f"{f['score']:g} | {100 * f['pass_rate']:.0f}% | {' / '.join(map(str, f['totals']))} | "
                     f"{f['scored']} | ${f['cost_usd']:.2f} |")
        L += ["", "The winner's validation score is a best-of-K and reads high; only the TEST below is the result.", ""]
    if rows:
        conds = condition_rows(baseline)
        mine = condition_rows(rows)
        L += [f"## TEST ({plan['test']['dataset']}, {plan['test']['passes']} passes, per-trial cap "
              f"${plan['usd_per_trial']:g})", "",
              "| condition | valid/trials | solve rate (95% Wilson) | per pass | hard | medium | $/trial | $/solve |",
              "|---|---|---|---|---|---|---|---|"]
        L += [summary_line(n, r) for n, r in mine.items()]
        L += [summary_line(n, r) for n, r in conds.items()]
        if conds:
            L += ["", "Paired on (task, pass), exact McNemar:", "", "| arm | vs | pairs | arm only | other only | p |",
                  "|---|---|---|---|---|---|"]
            names = list(mine)
            for i, (n, r) in enumerate(mine.items()):
                for other, orows in [(m, mine[m]) for m in names[i + 1:]] + list(conds.items()):
                    pairs, a, b, p = paired(r, orows)
                    L.append(f"| {n} | {other} | {pairs} | {a} | {b} | {p:.2f} |")
            L += ["", f"Baselines: `{baselines_path}` (run before this test, same TEST split, models and passes; "
                      "not re-run here)."]
        else:
            L += ["", f"No baseline file at `{baselines_path}`: no comparison."]
    path = out / "report.md"
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path


def dry_run(run: fin.Run, args: argparse.Namespace) -> None:
    scores = evolve_scores(run.state(), run.archive.attempts)
    finalists = pick(scores, args.finalists)
    val, test = _dataset(run, args.validation), _dataset(run, args.test)
    cost = float(run.config["eval"]["fallback_trial_cost_usd"])
    nv = len(finalists) * args.validation_passes * len(val["tasks"])
    nt = (1 + (not args.no_base_arm)) * args.test_passes * len(test["tasks"])
    print(f"finalists: {', '.join(f'{c} ({float(scores[c]):g})' for c in finalists) or 'none (nothing accepted)'}")
    print(f"VALIDATION: {val['ref']}, {len(finalists)} x {args.validation_passes} passes x {len(val['tasks'])} tasks "
          f"= {nv} trials")
    print(f"TEST: {test['ref']}, arms winner{'' if args.no_base_arm else ' + base c000'}, {args.test_passes} passes "
          f"x {len(test['tasks'])} tasks = {nt} trials")
    calls = len(finalists) * args.validation_passes, (1 + (not args.no_base_arm)) * args.test_passes
    print(f"calls: {calls[0]} one-attempt calls in the VALIDATION window, {calls[1]} in the TEST window; "
          f"per-trial cap ${args.usd_per_trial:g}")
    print(f"assumed trial cost ${cost:g}: caps up to ${call_cap(nv + nt, cost):.2f}; "
          f"run cap ${run.state()['run_cap_usd']:.2f}, spent ${run.archive.spent():.2f}")


def main(argv: list[str] | None = None) -> int:
    from loop import evolve

    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--run", required=True, help="the explore run folder (or its id)")
    p.add_argument("--finalists", type=int, default=3)
    p.add_argument("--validation-passes", type=int, default=2)
    p.add_argument("--test-passes", type=int, default=2)
    p.add_argument("--no-base-arm", action="store_true", help="TEST the winner only (no c000 arm)")
    p.add_argument("--validation", default=DEFAULT_VALIDATION, help="validation dataset file (tree-relative or absolute)")
    p.add_argument("--test", default=DEFAULT_TEST, help="test dataset file (tree-relative or absolute)")
    p.add_argument("--baselines", default=None, help=f"baseline trials CSV (default <main checkout>/{DEFAULT_BASELINES})")
    p.add_argument("--parallel", type=int, help="trials at once in a window (default: all planned, at most 150, on Prime)")
    p.add_argument("--usd-per-trial", type=float, default=3.0,
                   help="each trial's cost limit, limits.usd_per_trial (default 3, the TEST baselines' setting)")
    p.add_argument("--dry-run", action="store_true", help="print the finalists, trials and caps; no call")
    p.add_argument("--report", action="store_true", help="write the report from finished calls; no call")
    args = p.parse_args(argv)
    if args.finalists < 1 or args.validation_passes < 1 or args.test_passes < 1:
        print("select-and-test: --finalists and the passes must be >= 1", file=sys.stderr)
        return ENV
    try:
        archive = _open(args.run, need_backend=not (args.dry_run or args.report))
        with evolve._run_lock(archive.run_dir):
            run = _run(archive, need_backend=not (args.dry_run or args.report))
            refuse_while_running(run)
            if args.dry_run:
                dry_run(run, args)
                return OK
            baselines_path = Path(args.baselines) if args.baselines else _main_checkout(run.tree) / DEFAULT_BASELINES
            baseline = read_baselines(baselines_path)
            if args.report:
                plan = read_json(_record_path(run))
                rows = test_rows(run, plan, baseline) if plan["test"]["completed_at"] else []
                print(write_report(run, plan, rows, baseline, baselines_path))
                return OK
            plan = make_plan(run, args)
            if not plan["finalists"]:
                print("select-and-test: no accepted version: nothing to select; the base is final")
                write_report(run, plan, [], baseline, baselines_path)
                return OK
            plan = run_validation(run, plan, args.parallel)
            print(f"winner {plan['winner']} (validation pass rate "
                  f"{100 * plan['validation']['scores'][plan['winner']]['pass_rate']:.0f}%); the test runs next")
            run_test(run, plan, args.parallel)
            rows = test_rows(run, plan, baseline)
            path = write_report(run, plan, rows, baseline, baselines_path)
            print(f"report: {path}")
            return OK
    except SelectError as e:
        print(f"select-and-test: {e.message}", file=sys.stderr)
        return e.code
    except fin.FinalistsError as e:
        print(f"select-and-test: {e.message}", file=sys.stderr)
        return e.code
    except evolve.Exit as e:
        if e.message:
            print(f"select-and-test: {e.message}", file=sys.stderr)
        return e.code


def _main_checkout(tree: Path) -> Path:
    """The main worktree (where `results/` lives locally), else this tree."""
    import subprocess

    try:
        out = subprocess.run(["git", "-C", str(tree), "worktree", "list", "--porcelain"], capture_output=True,
                             text=True, timeout=10).stdout
        first = next((ln[len("worktree "):] for ln in out.splitlines() if ln.startswith("worktree ")), None)
        return Path(first) if first else tree
    except (OSError, subprocess.SubprocessError):
        return tree


if __name__ == "__main__":
    sys.exit(main())
