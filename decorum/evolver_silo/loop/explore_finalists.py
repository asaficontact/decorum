"""`loop/explore_finalists.py`: `select-and-test.sh`, the finalists of a Silo-Bench explore run (the rules arm's
finalists step, PR #56, as the prompt arm ported it: same protocol and outputs, `finalists-protocol.md`; the second
TEST arm is the unevolved base c000 as `silo-base`).

The protocol (`docs/PRDs/status/handover/finalists-protocol.md`):

1. Picks: the `TOP_K` (3) accepted (flagged) versions of the run with the highest EVOLVE scores, the score the run
   itself ranks by (`select.score` with `own_full`: per task its passes over its scored attempts, summed), c000
   excluded. Ties: the lower candidate id (the earlier round). In a run with `gates.reject_duplicates`, versions
   with the same hash version (byte-identical `rulebook.py` and `wiring.json`) count once, as their best-ranked copy
   (owner decision 2026-12-07), so the picks are distinct versions. Fewer accepted: those. None: no winner (exit 0).
2. VALIDATION (the one `validation-*.json` under `decorum/evolver_silo/splits/`, or `--validation-dataset`): each
   pick runs `PASSES` (2) passes as 2 one-pass calls (`contracts/cli.md` runs a call's attempts one after another),
   and every call of the stage starts together in ONE window (`Backend.evaluate_window`), each call with
   `--parallel` team runs at once (default: every task of the split, so give `--parallel` on a model server that
   cannot hold that many).
3. The winner: the best validation pass rate (passed / valid graded trials, over both passes); ties: the higher
   EVOLVE score, then the lower candidate id, the earlier round (`TIE_RULE`).
4. TEST (the one `test-*.json` under `decorum/evolver_silo/splits/`, or `--test-dataset`): the winner and the base
   c000 once each, 2 passes as one-pass calls, all 4 in one window, with the run's own launch settings (its
   `trials` block: model, endpoint, round limit, sampling).
5. Outputs, all under `<run>/finalists/` (never under `candidates/`: the proposer never sees them, and no attempt
   enters the archive): the `evaluate.sh` out folders `validation/<cNNN>/pass-<n>/` and `test/<cNNN>/pass-<n>/`,
   `test_trials.csv` (phase 1's columns, conditions `silo-evolved` and `silo-base`), `finalists.json` (the state of
   the step, the picks, the validation results, the winner, the TEST summary and the spend) and `finalists.md`.

Money: each call's `--max-cost-usd` is its trials x the run's assumed trial cost (`eval.fallback_trial_cost_usd`,
the run's `--trial-cost-usd`) x `CAP_MARGIN` (as explore's stage caps); `--budget-usd` caps the finalists' total
(default: every planned call's cap). The spend is kept in `finalists.json` `spend`, its own ledger, never in the
run's `spend.json` (the run's cap and its audit stay those of the rounds); `evolve.py audit` checks that ledger
against the finalists' `results.json` files (`ledger_problems`). The fingerprint line of each call goes to
`finalists/fingerprints.jsonl`, not to the run's `host/fingerprints.jsonl`.

Resumable: the step's stage is in `finalists.json`; a killed step continues where it stopped (a call with a
`results.json` resumes with `--resume`, a finished call is read, not run again); run again after it finished, it
prints the result. Refused (exit 2) while another process holds the run lock or a round is in progress; it holds
the run lock while it runs, so no round starts meanwhile.

    python decorum/evolver_silo/loop/explore_finalists.py --run <dir> [--dry-run] [--skip-credit-check] [--parallel P]
        [--budget-usd X] [--validation-dataset PATH] [--test-dataset PATH]

Exit codes: 0 done (or no winner), 1 a call still broken after its resume (run again), 2 refused, 3 budget.
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import csv
import io
import json
import math
import os
import shlex
import statistics
import subprocess
import sys
import threading
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from loop import dataset_file, evolve, explore, paths
from loop import proposer as proposer_lib
from loop import select as selection
from loop.archive import Archive, ArchiveError, money, read_json, trial_cost, utc_now, write_json_atomic, \
    write_text_atomic
from loop.backend import Backend, EvalRequest, EvalResult, EvaluateShBackend, models_changed

OK, CRASH, ENV, CAP = 0, 1, 2, 3
SCHEMA_VERSION = 1
BASE = "c000"
ARM = "silo"
CONDITION = "silo-evolved"  # the `condition` of test_trials.csv (the rules arm: `rules-evolved`)
BASE_CONDITION = "silo-base"  # the second TEST arm: the unevolved base c000 (no rules, every pair connected)
TOP_K = 3
TIE_RULE = "the higher EVOLVE score, then the lower candidate id (the earlier round)"
PASSES = 2
PER_TRIAL_USD = None  # a team run has no per-trial money cap (its round limit and time limit bound it)
LAUNCH_OVERRIDES: dict[str, str] = {}  # nothing is laid over the run's own launch settings
CAP_MARGIN = explore.CAP_MARGIN
VALIDATION_SPLIT = Path(paths.SPLITS_REL) / "validation-*.json"  # a pattern: the one file that matches it
TEST_SPLIT = Path(paths.SPLITS_REL) / "test-*.json"
STAGES = ("validation", "test")
CSV_COLUMNS = ("instance_id", "reward", "valid", "end", "infra", "cost", "dur_min", "calls", "agents", "sandbox_h",
               "condition", "pass", "order", "job", "cls", "repo", "language")
# instance_id -> cls, repo, language: phase 1's TEST baseline rows (the same for every condition), else its split table
JOIN_CSVS = (Path("results") / "baseline" / "test_baselines_trials.csv",
             Path("dataset_selection") / "data" / "split70.csv")
JOIN_ENV = "DECORUM_TASK_CLASSES"  # a CSV with instance_id, cls (and repo, language) columns, read first
STATE_NAME = "finalists.json"
REPORT_NAME = "finalists.md"
CSV_NAME = "test_trials.csv"
PRINTS_NAME = "fingerprints.jsonl"
SCRIPT = Path(__file__).resolve().parents[1] / "select-and-test.sh"


class FinalistsError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ============================================================================================ pure rules
def pick_finalists(versions: list[dict], top_k: int = TOP_K) -> list[dict]:
    """Rule 1: the `top_k` accepted versions other than c000 with the highest EVOLVE score; ties: the lower candidate
    id (the earlier round). `versions`: {id, round, score (Fraction), version_name, version_sha256 (optional)}.
    Copies with the same `version_sha256` count once, as the best-ranked one. Returns them in rank order."""
    ranked = sorted((v for v in versions if v["id"] != BASE),
                    key=lambda v: (-Fraction(v["score"]), selection.id_number(v["id"])))
    seen: set[str] = set()
    distinct = []
    for v in ranked:
        sha = v.get("version_sha256")
        if sha:
            if sha in seen:
                continue
            seen.add(sha)
        distinct.append(v)
    return distinct[:top_k]


def tally(results_list: list[dict | None]) -> dict:
    """The validation count of one version over its calls (one per pass): passes, valid graded trials, trials; per
    pass the same; the pass rate passes / valid (None without a valid trial)."""
    per_pass = []
    for n, results in enumerate(results_list, start=1):
        trials = [t for entry in (results or {}).get("attempts", []) for t in entry["trials"]]
        valid = [t for t in trials if t["validity"] == "valid" and t["reward"] is not None]
        per_pass.append({"pass": n, "passed": sum(t["outcome"] == "passed" for t in valid), "valid": len(valid),
                         "trials": len(trials)})
    passed, valid = sum(p["passed"] for p in per_pass), sum(p["valid"] for p in per_pass)
    return {"pass_rate": (passed / valid) if valid else None, "passed": passed, "valid": valid,
            "trials": sum(p["trials"] for p in per_pass), "per_pass": per_pass}


def choose_winner(picks: list[dict], validation: dict[str, dict]) -> tuple[dict | None, str, list[str]]:
    """Rule 3: the best validation pass rate; ties: `TIE_RULE`. A version without a valid validation trial cannot
    win. Returns (the pick, why, the ids tied with it on the pass rate) or (None, why, [])."""
    rated = [p for p in picks if validation.get(p["id"], {}).get("pass_rate") is not None]
    if not rated:
        return None, "no finalist has a valid graded VALIDATION trial", []
    order = sorted(rated, key=lambda p: (-validation[p["id"]]["pass_rate"], -Fraction(p["score"]),
                                         selection.id_number(p["id"])))
    best = order[0]
    rate = validation[best["id"]]["pass_rate"]
    tied = [p["id"] for p in order[1:] if validation[p["id"]]["pass_rate"] == rate]
    why = f"the best VALIDATION pass rate ({_pct(rate)})"
    if tied:
        why += f", tied with {', '.join(tied)}: {TIE_RULE} decides"
    return best, why, tied


def _main_worktree(tree: Path) -> Path:
    done = subprocess.run(["git", "-C", str(tree), "worktree", "list", "--porcelain"], capture_output=True, text=True)
    if done.returncode == 0 and done.stdout.startswith("worktree "):
        return Path(done.stdout.splitlines()[0][len("worktree "):])
    return tree


def condition_of(cid: str) -> str:
    return BASE_CONDITION if cid == BASE else CONDITION


def call_cap(trials: int, trial_cost_usd: float) -> float:
    """A call's `--max-cost-usd`: its trials x the assumed trial cost x `CAP_MARGIN` (explore's stage caps)."""
    return math.ceil(trials * trial_cost_usd * CAP_MARGIN * 100) / 100


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None, float | None]:
    """The Wilson 95% interval (phase 1's `analyze_test_baselines.wilson`)."""
    if n == 0:
        return None, None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.1f}%"


def _usd(x: float | None) -> str:
    return "-" if x is None else f"${x:,.2f}"


def _frac(x: Fraction) -> str:
    return f"{float(x):.2f}".rstrip("0").rstrip(".")


# ============================================================================================ the run
class Step:
    """One explore run's finalists: its folders, its state (`finalists.json`), its backend."""

    def __init__(self, run_dir: Path, args: argparse.Namespace):
        self.run_dir = run_dir
        self.archive = Archive(run_dir)
        self.cfg, self.st = self.archive.config(), self.archive.state()
        self.tree = evolve._tree(run_dir)
        self.dir = run_dir / "finalists"
        self.state_path = self.dir / STATE_NAME
        self.args = args
        self.trial_cost = float(self.cfg["eval"]["fallback_trial_cost_usd"])
        self.datasets = {"validation": self._dataset(args.validation_dataset, VALIDATION_SPLIT),
                         "test": self._dataset(args.test_dataset, TEST_SPLIT)}
        self._lock = threading.Lock()
        self.data: dict | None = read_json(self.state_path) if self.state_path.is_file() else None

    # ------------------------------------------------------------------------------------------ reading
    def _dataset(self, given: str | None, default: Path) -> dataset_file.Dataset:
        if given:
            path = Path(given).expanduser().resolve()
        else:  # git-ignored local files: this tree's, else the main worktree's; the pattern must match one file
            found = sorted((self.tree / default.parent).glob(default.name)) or \
                sorted((_main_worktree(self.tree) / default.parent).glob(default.name))
            if len(found) != 1:
                raise FinalistsError(ENV, f"{len(found)} files match {self.tree / default}: the finalists need one "
                                          "split file (silo/make_datasets.py builds them; or name it with "
                                          "--validation-dataset / --test-dataset)")
            path = found[0]
        if not path.is_file():
            raise FinalistsError(ENV, f"{path} is missing: the finalists need the split file (give another with "
                                      "--validation-dataset / --test-dataset)")
        try:
            return dataset_file.load(path)
        except dataset_file.DatasetError as e:
            raise FinalistsError(ENV, str(e)) from e

    def accepted(self) -> list[dict]:
        """Every accepted (flagged) version but c000, with its EVOLVE score as the run ranks it; with its hash version
        only in a run with `gates.reject_duplicates` (rule 1: only those runs count identical versions once)."""
        view = explore.RunView(self.run_dir)
        dedupe = (self.cfg.get("gates") or {}).get("reject_duplicates") is True
        out = []
        for meta in view.metas.values():
            if meta["status"] == "flagged" and meta["id"] != BASE:
                out.append({"id": meta["id"], "round": meta["round"], "version_name": meta["version_name"],
                            "score": view.score(meta["id"]),
                            "version_sha256": meta.get("version_sha256") if dedupe else None})
        return out

    def fresh_picks(self) -> list[dict]:
        n = len(self.st["dataset"]["tasks"])
        return [{"rank": i, "id": p["id"], "version_name": p["version_name"], "round": p["round"],
                 "evolve_score": float(p["score"]), "evolve_score_exact": str(p["score"]),
                 "evolve_tasks": n, "evolve_pass_rate": float(p["score"]) / n if n else None}
                for i, p in enumerate(pick_finalists(self.accepted()), start=1)]

    def out(self, stage: str, cid: str, n: int) -> Path:
        return self.dir / stage / cid / f"pass-{n}"

    def rel(self, path: Path) -> str:
        return str(Path(path).relative_to(self.run_dir))

    def concurrency(self, stage: str) -> int:
        return int(self.args.parallel or len(self.datasets[stage].tasks))

    def launch_env(self) -> dict[str, str]:
        """The launcher settings of every finalists call: the run's own `trials` block."""
        return {**proposer_lib.trial_env(self.cfg.get("trials")), **LAUNCH_OVERRIDES}

    def request(self, stage: str, cid: str, n: int, cap: float) -> EvalRequest:
        out = self.out(stage, cid, n)
        return EvalRequest(version_dir=self.archive.version_dir(cid), dataset=self.datasets[stage].path, out=out,
                           bucket=stage, candidate=cid, concurrency=self.concurrency(stage), max_cost_usd=cap,
                           version_sha256=self.archive.get(cid)["version_sha256"], tasks=None,
                           abort_after_invalid=None, attempts=1, resume=(out / "results.json").exists(),
                           models_baseline=tuple(self.st["models_baseline"]))

    def calls(self, stage: str, cids: list[str]) -> list[tuple[str, int]]:
        return [(cid, n) for cid in cids for n in range(1, PASSES + 1)]

    def planned_budget(self, n_picks: int) -> float:
        v, t = len(self.datasets["validation"].tasks), len(self.datasets["test"].tasks)
        return float(math.ceil(n_picks * PASSES * call_cap(v, self.trial_cost)
                               + 2 * PASSES * call_cap(t, self.trial_cost)))  # TEST: the winner and the base

    # ------------------------------------------------------------------------------------------ backend
    def backend(self, total: int, *, dry: bool = False) -> Backend:
        """The run's backend for one window of `total` trials at once: `evaluate.sh` (local or faux) with
        `launch_env` over the environment, or the fake. Its fingerprint lines go to `finalists/fingerprints.jsonl`."""
        common = {"kernel_sha256": self.st["kernel_sha256"], "harness_commit": self.st["harness_commit"],
                  "retry_infra": self.cfg["eval"]["retry_infra"], "concurrency_total": total,
                  "lock_path": self.cfg["eval"]["lock_path"]}
        evaluate_sh = self.tree / "decorum" / "evolver_silo" / "evaluate.sh"
        if dry:
            return Backend(None, label=self.cfg["backend"], evaluate_sh=evaluate_sh, **common)
        if self.cfg["backend"] == "fake":
            from loop.fake.backend import FakeBackend
            from loop.fake.scenario import Scenario
            explore.ensure_scenario(self.cfg)
            backend: Backend = FakeBackend(Scenario.from_env(), self.run_dir, **common)
        else:
            backend = EvaluateShBackend(self.run_dir, label=self.cfg["backend"], evaluate_sh=evaluate_sh,
                                        trial_margin_sec=self.cfg["eval"]["trial_margin_sec"],
                                        trial_env=self.launch_env(),
                                        on_wait=lambda m: print(f"finalists: {m}", flush=True), **common)
        prints = self.dir / PRINTS_NAME

        def record(result: EvalResult) -> None:  # never the run's host/fingerprints.jsonl (its audit counts calls)
            result.fingerprint = backend.fingerprint(result.request, result)
            prints.parent.mkdir(parents=True, exist_ok=True)
            with open(prints, "a", encoding="utf-8") as f:
                f.write(json.dumps(result.fingerprint) + "\n")
        backend._record = record  # type: ignore[method-assign]
        return backend

    def command_line(self, backend: Backend, req: EvalRequest) -> str:
        env = " ".join(f"{k}={shlex.quote(v)}" for k, v in self.launch_env().items())
        return f"{env} {shlex.join(backend.command(req))}"

    # ------------------------------------------------------------------------------------------ state
    def save(self) -> None:
        with self._lock:
            self.data["updated_at"] = utc_now()
            self.dir.mkdir(parents=True, exist_ok=True)
            write_json_atomic(self.state_path, self.data)

    def new_state(self, picks: list[dict], budget: float) -> dict:
        ds = {k: {"ref": d.ref, "path": str(d.path), "tasks": len(d.tasks)} for k, d in self.datasets.items()}
        evolve_tasks = set(self.st["dataset"]["tasks"])
        overlap = {k: sorted(set(d.tasks) & evolve_tasks) for k, d in self.datasets.items()}
        return {"schema_version": SCHEMA_VERSION, "kind": "explore-finalists", "arm": ARM, "condition": CONDITION,
                "run": self.run_dir.name, "created_at": utc_now(), "updated_at": utc_now(),
                "stage": "validation" if picks else "test",  # no pick: TEST still runs silo-base
                "protocol": {"top_k": TOP_K, "passes": PASSES, "score": "select.score own_full (the run's score)",
                             "winner": "the best validation pass rate (passed / valid, over both passes)",
                             "tie_rule": TIE_RULE,
                             "validation": str(VALIDATION_SPLIT), "test": str(TEST_SPLIT)},
                "settings": {"backend": self.cfg["backend"], "trials": self.cfg.get("trials"),
                             "launch_env": self.launch_env(), "per_trial_usd": PER_TRIAL_USD,
                             "trial_cost_usd": self.trial_cost, "cap_margin": CAP_MARGIN,
                             "retry_infra": self.cfg["eval"]["retry_infra"],
                             "concurrency": {s: self.concurrency(s) for s in STAGES}},
                "datasets": ds, "overlap_with_evolve": overlap,
                "picks": picks, "validation": {}, "winner": None, "winner_reason": None, "test": None,
                "result": None if picks else "no_winner",
                "budget": {"usd": budget, "history": [{"at": utc_now(), "usd": budget}]},
                "spend": {"entries": [], "total_usd": 0.0}, "outputs": {}}

    # ------------------------------------------------------------------------------------------ money
    def call_usd(self, results: dict | None) -> tuple[float, int, int]:
        """(dollars, trials, estimated trials) of one call's results, by the run's one cost rule (EA-24)."""
        if not results:
            return 0.0, 0, 0
        usd, n, est = 0.0, 0, 0
        for entry in results.get("attempts", []):
            for t in entry["trials"]:
                cost, source = trial_cost(t, results["backend"], self.trial_cost)
                usd, n, est = usd + cost, n + 1, est + (source == "estimate")
        return money(usd), n, est

    def charge(self, stage: str, cid: str, n: int, results: dict | None) -> None:
        usd, trials, est = self.call_usd(results)
        ref = self.rel(self.out(stage, cid, n) / "results.json")
        with self._lock:
            entries = [e for e in self.data["spend"]["entries"] if e["ref"] != ref]
            entries.append({"id": f"{stage}:{cid}:pass-{n}", "stage": stage, "candidate": cid, "pass": n,
                            "ref": ref, "usd": usd, "trials": trials, "estimated_trials": est, "at": utc_now()})
            entries.sort(key=lambda e: (STAGES.index(e["stage"]), e["candidate"], e["pass"]))
            self.data["spend"] = {"entries": entries, "total_usd": money(sum(e["usd"] for e in entries)),
                                  "by_stage": {s: money(sum(e["usd"] for e in entries if e["stage"] == s))
                                               for s in STAGES}}

    def spent_on_disk(self, exclude: set[str] = frozenset()) -> float:
        total = 0.0
        for path in sorted(self.dir.rglob("results.json")) if self.dir.is_dir() else []:
            if "jobs" in path.relative_to(self.dir).parts or self.rel(path) in exclude:
                continue
            try:
                total += self.call_usd(read_json(path))[0]
            except (OSError, ValueError):
                continue
        return money(total)

    # ------------------------------------------------------------------------------------------ a stage
    def finished(self, backend: Backend, req: EvalRequest) -> EvalResult | None:
        if not (req.out / "results.json").exists():
            return None
        prior = backend.read(req)
        if prior.problem is None and prior.results is not None and prior.results["complete"]:
            return prior
        return None

    def run_stage(self, stage: str, cids: list[str]) -> list[dict]:
        """Every call of a stage in one window (finished calls are read, not run again; a crashed call gets one
        `--resume`); charged in `finalists.json`. Returns each call's results (pass order per candidate)."""
        calls = self.calls(stage, cids)
        conc = self.concurrency(stage)
        backend = self.backend(conc * len(calls))
        results: list[EvalResult | None] = [self.finished(backend, self.request(stage, c, n, 0.0)) for c, n in calls]
        todo = [i for i, r in enumerate(results) if r is None]
        if todo:
            refs = {self.rel(self.out(stage, *calls[i]) / "results.json") for i in todo}
            left = money(self.data["budget"]["usd"] - self.spent_on_disk(exclude=refs))
            trials = len(self.datasets[stage].tasks)
            reserve = money(len(todo) * trials * self.trial_cost)
            if left < reserve:
                need = math.ceil(self.data["budget"]["usd"] + reserve - left)
                raise FinalistsError(CAP, f"{stage}: ${left:.2f} of the finalists' budget is left, below the "
                                          f"{len(todo)} call(s)' {len(todo) * trials} trials at the assumed "
                                          f"${self.trial_cost}/trial (${reserve:.2f}); run again with "
                                          f"--budget-usd {need} or more")
            wanted = [call_cap(trials, self.trial_cost) for _ in todo]
            scale = min(1.0, left / sum(wanted))
            requests = [self.request(stage, *calls[i], math.floor(cap * scale * 10_000) / 10_000)
                        for i, cap in zip(todo, wanted)]
            shown: dict[str, int] = {}

            def progress(req: EvalRequest, res: dict) -> None:
                cid, n = req.candidate, int(req.out.name.split("-")[1])
                self.charge(stage, cid, n, res)
                self.save()
                trials_now = [t for e in res.get("attempts", []) for t in e["trials"]]
                key = self.rel(req.out)
                if shown.get(key) != len(trials_now):
                    shown[key] = len(trials_now)
                    passed = sum(t["outcome"] == "passed" for t in trials_now)
                    print(f"finalists {stage} {cid} pass {n}: {len(trials_now)}/{trials} trials, {passed} passed",
                          flush=True)

            for c, n in [calls[i] for i in todo]:
                print(f"finalists {stage}: {self.command_line(backend, self.request(stage, c, n, 0.0))}", flush=True)
            launched = backend.evaluate_window(requests, on_progress=progress)
            crashed = [r for r in launched if r.status == "crash"]
            if crashed:  # one `--resume` for each crashed call, together (EA-17)
                print(f"finalists {stage}: {len(crashed)} call(s) crashed; one --resume each", flush=True)
                retried = backend.evaluate_window([replace(r.request, resume=True) for r in crashed],
                                                  on_progress=progress)
                again = iter(retried)
                launched = [next(again) if r.status == "crash" else r for r in launched]
            for i, r in zip(todo, launched):
                results[i] = r
        for (c, n), r in zip(calls, results):
            self.charge(stage, c, n, r.results)
        self.save()
        for r in results:
            if r.status in ("env_error", "unlocked"):
                raise FinalistsError(ENV, f"{self.rel(r.request.out)}: evaluate.sh "
                                          f"{'returned unlocked results' if r.status == 'unlocked' else 'exited 2'}: "
                                          f"see its stdout.log")
        stopped = [r for r in results if r.status == "max_cost"]
        if stopped:
            raise FinalistsError(CAP, f"{stage}: {', '.join(self.rel(r.request.out) for r in stopped)} stopped at "
                                      "its cost cap; raise the finalists' budget with --budget-usd and run again "
                                      "(the calls resume)")
        broken = [r for r in results if r.status != "complete"]
        if broken:
            raise FinalistsError(CRASH, f"{stage}: {', '.join(self.rel(r.request.out) for r in broken)} did not "
                                        f"complete ({', '.join(r.status for r in broken)}); run "
                                        f"{SCRIPT} --run {self.run_dir} again to resume")
        return [r.results for r in results]

    def call_records(self, stage: str, cid: str, results: list[dict]) -> list[dict]:
        out = []
        for n, res in enumerate(results, start=1):
            usd, trials, est = self.call_usd(res)
            prints = self._prints(self.out(stage, cid, n))
            out.append({"pass": n, "out": self.rel(self.out(stage, cid, n)), "complete": res["complete"],
                        "trials": trials, "cost_usd": usd, "estimated_trials": est, "models": res.get("models"),
                        "thinking": res.get("thinking"), "backend": res.get("backend"),
                        "models_returned": prints.get("models_returned"),
                        "model_changed": bool(prints.get("model_changed"))})
        return out

    def _prints(self, out: Path) -> dict:
        path = self.dir / PRINTS_NAME
        if not path.is_file():
            return {}
        found = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                p = json.loads(line)
            except ValueError:
                continue
            if Path(p.get("out", "")).name == out.name and str(p.get("out", "")).endswith(self.rel(out)):
                found = p
        if found and not found.get("model_changed"):
            found["model_changed"] = models_changed(found.get("models_returned"), self.st["models_baseline"],
                                                    found.get("models_requested"))
        return found

    # ------------------------------------------------------------------------------------------ the steps
    def validation(self) -> None:
        picks = self.data["picks"]
        results = self.run_stage("validation", [p["id"] for p in picks])
        by: dict[str, dict] = {}
        for i, p in enumerate(picks):
            mine = results[i * PASSES:(i + 1) * PASSES]
            record = tally(mine)
            record["calls"] = self.call_records("validation", p["id"], mine)
            record["cost_usd"] = money(sum(c["cost_usd"] for c in record["calls"]))
            by[p["id"]] = record
        self.data["validation"] = by
        winner, why, tied = choose_winner([{**p, "score": Fraction(p["evolve_score_exact"])} for p in picks], by)
        if winner is None:
            self.data.update(winner=None, winner_reason=why, stage="test", result="no_winner")  # silo-base still runs
        else:
            self.data.update(winner={"id": winner["id"], "version_name": winner["version_name"],
                                     "round": winner["round"], "evolve_score": winner["evolve_score"],
                                     "validation_pass_rate": by[winner["id"]]["pass_rate"],
                                     "tied_with": tied, "tie_rule_applied": bool(tied), "tie_rule": TIE_RULE},
                             winner_reason=why, stage="test")
        self.save()
        print(f"finalists: validation done; winner {self.data['winner']['id'] if winner else 'none'} ({why})",
              flush=True)

    def test(self) -> None:
        """The winner and the base c000 (`silo-base`), all 4 one-pass calls in one window. With no winner the
        base still runs (2 calls), so the run still has the base's TEST result."""
        cid = self.data["winner"]["id"] if self.data["winner"] else None
        if cid is None:
            base_results = self.run_stage("test", [BASE])
            base_rows = self.csv_rows(BASE, base_results)
            csv_path = self.dir / CSV_NAME
            write_text_atomic(csv_path, render_csv(base_rows))
            base_summary = test_summary(base_rows, BASE_CONDITION)
            base_summary["ledger_usd"] = money(sum(c["cost_usd"] for c in self.call_records("test", BASE,
                                                                                             base_results)))
            self.data["test"] = {"candidate": None, "version_name": None,
                                 "dataset": self.data["datasets"]["test"]["ref"], "calls": [], "summary": None,
                                 "base": {"candidate": BASE, "version_name": self.archive.get(BASE)["version_name"],
                                          "calls": self.call_records("test", BASE, base_results),
                                          "summary": base_summary}}
            self.data["outputs"] = {"csv": self.rel(csv_path), "report": self.rel(self.dir / REPORT_NAME),
                                    "test_jobs": [self.rel(self.out("test", BASE, n)) for n in range(1, PASSES + 1)]}
            self.data.update(stage="done", result="no_winner")
            self.save()
            return
        both = self.run_stage("test", [cid, BASE])
        results, base_results = both[:PASSES], both[PASSES:]
        rows = self.csv_rows(cid, results)
        base_rows = self.csv_rows(BASE, base_results)
        csv_path = self.dir / CSV_NAME
        write_text_atomic(csv_path, render_csv(sorted(rows + base_rows, key=lambda r: (r["condition"] != CONDITION,
                                                                                        r["instance_id"], r["pass"]))))
        summary = test_summary(rows)
        summary["ledger_usd"] = money(sum(c["cost_usd"] for c in self.call_records("test", cid, results)))
        base_summary = test_summary(base_rows, BASE_CONDITION)
        base_summary["ledger_usd"] = money(sum(c["cost_usd"] for c in self.call_records("test", BASE, base_results)))
        self.data["test"] = {"candidate": cid, "version_name": self.data["winner"]["version_name"],
                             "dataset": self.data["datasets"]["test"]["ref"],
                             "calls": self.call_records("test", cid, results), "summary": summary,
                             "base": {"candidate": BASE, "version_name": self.archive.get(BASE)["version_name"],
                                      "calls": self.call_records("test", BASE, base_results),
                                      "summary": base_summary}}
        self.data["outputs"] = {"csv": self.rel(csv_path), "report": self.rel(self.dir / REPORT_NAME),
                                "test_jobs": [self.rel(self.out("test", c, n)) for c in (cid, BASE)
                                              for n in range(1, PASSES + 1)]}
        self.data.update(stage="done", result="winner")
        self.save()

    # ------------------------------------------------------------------------------------------ the CSV
    def csv_rows(self, cid: str, results: list[dict]) -> list[dict]:
        ds = self.datasets["test"]
        joined = class_table(self.tree)
        rows = []
        for n, res in enumerate(results, start=1):
            jobs = job_order(self.out("test", cid, n))
            for entry in res["attempts"]:
                for t in entry["trials"]:
                    folder = Path(t["trial_dir"]).parents[1]
                    row = trial_row(folder) or fallback_row(t)
                    if not row["instance_id"]:
                        row["instance_id"] = t["task"]
                    job = folder.parent.name
                    meta, join = ds.task_meta.get(t["task"], {}), joined.get(t["task"], {})
                    cond = condition_of(cid)
                    row.update(condition=cond, **{"pass": n}, order=jobs.get(job, 0),
                               job=f"{cond}-{cid}-p{n}" + ("" if job == "attempt-1" else f"-{job}"),
                               cls=join.get("cls") or meta.get("cls") or "",
                               repo=join.get("repo") or meta.get("repo") or _repo_of(t["task"]),
                               language=join.get("language") or meta.get("language") or "")
                    rows.append(row)
        return sorted(rows, key=lambda r: (r["instance_id"], r["pass"]))


# ============================================================================================ trial rows
def _jload(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - phase 1's reader: anything unreadable is absent
        return None


def trial_row(folder: Path) -> dict | None:
    """One trial folder as phase 1's `dataset_selection/scripts/analyze_test_baselines.py` `trial_row` reads it:
    reward (regrade > verifier > result; a grader `RESULT: FAILED` with no reward counts 0), validity (summary valid
    and a reward), end reason, infra reason, cost, agent minutes, model calls, agents, sandbox hours (phase 1's Prime
    column, kept for the CSV format: always 0 here, this arm has no Prime). None when the folder has no readable
    `result.json`."""
    t = str(folder)
    r = _jload(Path(t) / "result.json")
    if r is None:
        return None
    iid = (r.get("task_name") or "").split("/")[-1]
    reward = None
    for p in ("regrade/reward.json", "verifier/reward.json"):
        d = _jload(Path(t) / p)
        if isinstance(d, dict) and isinstance(d.get("reward"), (int, float)):
            reward = float(d["reward"])
            break
    if reward is None:
        vr = (r.get("verifier_result") or {}).get("rewards") or {}
        reward = vr.get("reward") if isinstance(vr, dict) else None
    if reward is None:
        rt, out = Path(t) / "verifier/reward.txt", Path(t) / "verifier/test-stdout.txt"
        if rt.is_file() and rt.read_text().strip() in ("0", "0.0") and out.is_file() and \
                "RESULT: FAILED" in out.read_text(errors="replace"):
            reward = 0.0
    s = _jload(Path(t) / "agent/decorum/summary.json") or {}
    agents = s.get("agents")
    n_agents = len(agents) if isinstance(agents, (list, dict)) else (1 + len(s.get("members") or []) if s else None)
    ex = r.get("exception_info") or {}
    return {"instance_id": iid, "reward": None if reward is None else float(reward),
            "valid": bool(s.get("valid")) and reward is not None, "end": s.get("end_reason"),
            "infra": s.get("infra_reason") or (ex.get("exception_type") if not s else None),
            "cost": s.get("cost_usd"), "dur_min": (s.get("duration_sec") or 0) / 60 if s else None,
            "calls": s.get("llm_calls"), "agents": n_agents,
            "sandbox_h": 0.0}


def fallback_row(t: dict) -> dict:
    """A trial with no readable trial folder, from its `results.json` entry (invalid unless graded and valid)."""
    reward = None if t["reward"] is None else float(t["reward"])
    return {"instance_id": t["task"], "reward": reward, "valid": bool(t["valid"]) and reward is not None,
            "end": t["end_reason"], "infra": t["infra_reason"], "cost": t["cost_usd"],
            "dur_min": t["duration_sec"] / 60 if t["duration_sec"] is not None else None, "calls": None,
            "agents": None, "sandbox_h": 0.0}


def job_order(out: Path) -> dict[str, int]:
    """The order of a call's jobs as phase 1 numbers its reruns: the first job 0, then the retries and resumes."""
    jobs = out / "jobs"
    names = sorted((p.name for p in jobs.iterdir() if p.is_dir()), key=lambda n: (n != "attempt-1", n)) \
        if jobs.is_dir() else []
    return {n: i for i, n in enumerate(names)}


def _repo_of(task: str) -> str:
    """`owner/name` from a SWE-bench Pro id `instance_<owner>__<name>-<commit>...` (the test fixtures' ids), when
    the dataset has no meta; empty for a Silo-Bench id (`I-02_s101`)."""
    body = task.removeprefix("instance_")
    owner, _, rest = body.partition("__")
    return f"{owner}/{rest.split('-')[0]}" if rest else ""


def class_table(tree: Path) -> dict[str, dict[str, str]]:
    """instance_id -> {cls, repo, language}, joined as the prompt arm joins them: phase 1's TEST baseline rows
    (`results/baseline/test_baselines_trials.csv`, the same for every condition), else phase 1's split table
    (`dataset_selection/data/split70.csv`); `$DECORUM_TASK_CLASSES` first, then this tree's, then the main
    worktree's. Empty when none is found (cls then empty; repo and language from the dataset's task_meta)."""
    roots = [tree]
    done = subprocess.run(["git", "-C", str(tree), "worktree", "list", "--porcelain"], capture_output=True, text=True)
    if done.returncode == 0 and done.stdout.startswith("worktree "):
        roots.append(Path(done.stdout.splitlines()[0][len("worktree "):]))
    candidates = [Path(os.environ[JOIN_ENV])] if os.environ.get(JOIN_ENV) else []
    candidates += [root / rel for rel in JOIN_CSVS for root in roots]
    for path in candidates:
        if path.is_file():
            with open(path, newline="", encoding="utf-8") as f:
                return {r["instance_id"]: {k: r.get(k) or "" for k in ("cls", "repo", "language")}
                        for r in csv.DictReader(f) if r.get("instance_id")}
    return {}


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return str(value)


def render_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for r in rows:
        writer.writerow([_cell(r.get(c)) for c in CSV_COLUMNS])
    return buf.getvalue()


def test_summary(rows: list[dict], condition: str = CONDITION) -> dict:
    """The TEST numbers of phase 1's table, from the CSV rows: solve rate over valid trials (Wilson 95%), per pass,
    by class, pass@2, valid/trials, cost per trial and in total, agent minutes."""
    valid = [r for r in rows if r["valid"]]
    k, n = int(sum(r["reward"] for r in valid)), len(valid)
    rate, lo, hi = wilson(k, n)
    per_pass = {}
    for p in sorted({r["pass"] for r in rows}):
        v = [r for r in valid if r["pass"] == p]
        pr = wilson(int(sum(r["reward"] for r in v)), len(v))
        per_pass[str(p)] = {"n": len(v), "solved": int(sum(r["reward"] for r in v)), "rate": pr[0], "lo": pr[1],
                            "hi": pr[2]}
    by_cls = {}
    for c in sorted({r["cls"] for r in valid if r["cls"]}):
        v = [r for r in valid if r["cls"] == c]
        by_cls[c] = {"n": len(v), "rate": sum(r["reward"] for r in v) / len(v)}
    tasks: dict[str, float] = {}
    for r in valid:
        tasks[r["instance_id"]] = max(tasks.get(r["instance_id"], 0.0), r["reward"])
    p2 = wilson(int(sum(tasks.values())), len(tasks))
    costs = [r["cost"] for r in rows if isinstance(r["cost"], (int, float))]
    durs = [r["dur_min"] for r in valid if isinstance(r["dur_min"], (int, float))]
    return {"condition": condition, "trials": len(rows), "valid": n, "infra": len(rows) - n, "solved": k,
            "solve_rate": rate, "lo": lo, "hi": hi, "per_pass": per_pass, "by_class": by_cls,
            "pass_at_2": {"tasks": len(tasks), "solved": int(sum(tasks.values())), "rate": p2[0], "lo": p2[1],
                          "hi": p2[2]},
            "usd_per_trial": statistics.fmean(costs) if costs else None, "cost_usd": money(sum(costs)),
            "cost_per_solve": money(sum(costs)) / k if k else None,
            "dur_median_min": statistics.median(durs) if durs else None}


# ============================================================================================ the report
def report(step: Step) -> str:
    d = step.data
    lines = [f"# Finalists of explore run {d['run']}", "",
             f"Arm: {d['arm']}; condition `{d['condition']}`. Protocol: "
             "docs/PRDs/status/handover/finalists-protocol.md. Stage: "
             f"**{d['stage']}**; result: **{d['result'] or 'in progress'}**.", "",
             f"Launch settings: backend {d['settings']['backend']}; "
             + " ".join(f"`{k}={v}`" for k, v in d["settings"]["launch_env"].items())
             + " (the run's own trial settings).", ""]
    lines += ["## Picks (EVOLVE score: the run's own score)", "",
              "| rank | candidate | version | round | EVOLVE score |", "|---|---|---|---|---|"]
    for p in d["picks"]:
        lines.append(f"| {p['rank']} | {p['id']} | {p['version_name']} | {p['round']} | "
                     f"{_frac(Fraction(p['evolve_score_exact']))}/{p['evolve_tasks']} |")
    if not d["picks"]:
        lines.append("| - | none: the run has no accepted (flagged) version besides c000, so there is no winner | "
                     "| | |")
    ds = d["datasets"]
    lines += ["", f"## VALIDATION ({ds['validation']['ref']}, {PASSES} passes as parallel one-pass calls)", "",
              "| candidate | pass 1 | pass 2 | pass rate (passed/valid) | valid/trials | cost |",
              "|---|---|---|---|---|---|"]
    for p in d["picks"]:
        v = d["validation"].get(p["id"])
        if not v:
            lines.append(f"| {p['id']} | - | - | - | - | - |")
            continue
        per = [f"{x['passed']}/{x['valid']}" for x in v["per_pass"]]
        lines.append(f"| {p['id']} | {per[0]} | {per[1] if len(per) > 1 else '-'} | {_pct(v['pass_rate'])} "
                     f"({v['passed']}/{v['valid']}) | {v['valid']}/{v['trials']} | {_usd(v['cost_usd'])} |")
    if d["winner"]:
        w = d["winner"]
        lines += ["", f"**Winner: {w['id']} ({w['version_name']})**: {d['winner_reason']}."]
    elif d["winner_reason"]:
        lines += ["", f"**No winner**: {d['winner_reason']}."]
    t = d.get("test")
    if t:
        s = t["summary"]
        lines += ["", f"## TEST ({t['dataset']}, {PASSES} passes, winner {t['candidate'] or 'none: silo-base only'})", "",
                  "| condition | valid/trials | solve rate (Wilson 95%) | pass 1 | pass 2 | pass@2 | $/trial | cost | "
                  "time median |", "|---|---|---|---|---|---|---|---|---|"]
        for s in ([s] if s else []) + ([t["base"]["summary"]] if t.get("base") else []):
            pp = [s["per_pass"].get(str(i), {}) for i in (1, 2)]
            dur = "-" if s["dur_median_min"] is None else f"{s['dur_median_min']:.1f} min"
            lines.append(f"| {s['condition']} | {s['valid']}/{s['trials']} | {_pct(s['solve_rate'])} "
                         f"({_pct(s['lo'])} to {_pct(s['hi'])}) | "
                         + " | ".join(f"{x.get('solved', 0)}/{x.get('n', 0)}" for x in pp)
                         + f" | {_pct(s['pass_at_2']['rate'])} | {_usd(s['usd_per_trial'])} | {_usd(s['cost_usd'])} | "
                         f"{dur} |")
        lines += ["", f"Per-trial rows (phase 1's columns): `{d['outputs']['csv']}`. TEST job folders: "
                  + ", ".join(f"`{x}`" for x in d["outputs"]["test_jobs"]) + "."]
    lines += ["", f"Spend (own ledger, not the run's spend.json): {_usd(d['spend']['total_usd'])} of the finalists' "
              f"budget {_usd(d['budget']['usd'])}.", ""]
    return "\n".join(lines)


# ============================================================================================ audit
def ledger_problems(run_dir: Path) -> list[str]:
    """For `evolve.py audit` of an explore run: every `results.json` under `finalists/` has its entry in
    `finalists/finalists.json` `spend`, with the dollars and trials of that file, and the total is their sum."""
    run_dir = Path(run_dir)
    folder = run_dir / "finalists"
    files = [p for p in sorted(folder.rglob("results.json")) if "jobs" not in p.relative_to(folder).parts] \
        if folder.is_dir() else []
    path = folder / STATE_NAME
    if not files and not path.is_file():
        return []
    if not path.is_file():
        return [f"finalists/ holds {len(files)} results.json but no {STATE_NAME}: their cost is not recorded"]
    data = read_json(path)
    fallback = Archive(run_dir).config()["eval"]["fallback_trial_cost_usd"]
    entries = {e["ref"]: e for e in data["spend"]["entries"]}
    problems = []
    if money(sum(e["usd"] for e in entries.values())) != money(data["spend"]["total_usd"]):
        problems.append(f"{STATE_NAME}: total_usd is not the sum of its entries")
    for f in files:
        ref = str(f.relative_to(run_dir))
        if ref not in entries:
            problems.append(f"{ref} has no entry in {STATE_NAME}: its cost is not recorded")
            continue
        try:
            results = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        trials = [t for e in results.get("attempts", []) for t in e["trials"]]
        usd = money(sum(trial_cost(t, results["backend"], fallback)[0] for t in trials))
        if usd != money(entries[ref]["usd"]) or len(trials) != entries[ref]["trials"]:
            problems.append(f"{ref}: {STATE_NAME} records ${entries[ref]['usd']} for {entries[ref]['trials']} "
                            f"trials, the file shows ${usd} for {len(trials)}")
    return problems


# ============================================================================================ commands
def _credit_gate(step: Step, when: str) -> None:
    """The credit check of the trial models (the proposer is not used here); a refusal is exit 2."""
    cfg = {**step.cfg, "proposer": {**step.cfg["proposer"], "kind": "fake"}}
    result = explore.CREDIT_CHECK(cfg, explore.env_file(step.tree))
    for line in result.lines:
        if not line.startswith("proposer not checked"):
            print(f"credit check ({when}): {line}", flush=True)
    for warning in result.warnings:
        print(f"warning: credit check ({when}): {warning}", flush=True)
    if result.refusals:
        raise FinalistsError(ENV, f"credit check ({when}) refused before anything was spent: "
                                  + " | ".join(result.refusals) + " (--skip-credit-check skips the check)")


def dry_run(step: Step, picks: list[dict]) -> int:
    print(f"finalists of {step.run_dir.name} (dry run: nothing runs, nothing is written, nothing is spent)")
    print(f"picks (top {TOP_K} accepted versions by EVOLVE score, c000 excluded):")
    if not picks:
        print("  none: no accepted version besides c000, so no winner; TEST runs the base c000 (silo-base) only")
    for p in picks:
        print(f"  {p['rank']}. {p['id']} {p['version_name']} round {p['round']}: EVOLVE score "
              f"{_frac(Fraction(p['evolve_score_exact']))}/{p['evolve_tasks']}")
    budget = step.args.budget_usd or (step.data or {}).get("budget", {}).get("usd") or step.planned_budget(len(picks))
    v, t = (len(step.datasets[s].tasks) for s in STAGES)
    print(f"budget ${budget:.2f}; assumed trial cost ${step.trial_cost} (the run's); per-call caps "
          f"${call_cap(v, step.trial_cost)} (validation, {v} trials) and ${call_cap(t, step.trial_cost)} "
          f"(test, {t} trials)")
    calls = step.calls("validation", [p["id"] for p in picks])
    backend = step.backend(max(1, step.concurrency("validation") * len(calls)), dry=True)
    print(f"VALIDATION: {len(calls)} one-pass calls in one window, {step.concurrency('validation')} trials at once "
          f"each ({step.concurrency('validation') * len(calls)} at once):")
    for c, n in calls:
        print("  " + step.command_line(backend, step.request("validation", c, n, call_cap(v, step.trial_cost))))
    winner = (step.data or {}).get("winner")
    who = [winner["id"]] if winner else [p["id"] for p in picks]
    print(f"TEST: the winner and the base c000 once, {2 * PASSES} one-pass calls in one window, "
          f"{step.concurrency('test')} trials at once each ({'winner ' + who[0] if winner else 'for whichever pick wins'}):")
    backend = step.backend(step.concurrency("test") * 2 * PASSES, dry=True)
    for cid in who[:1] + [BASE]:  # (no pick: who is empty, the base only)
        for n in range(1, PASSES + 1):
            print("  " + step.command_line(backend, step.request("test", cid, n, call_cap(t, step.trial_cost))))
    return OK


def run(args: argparse.Namespace) -> int:
    run_dir = explore.run_dir_of(args.run)
    if not (run_dir / "state.json").is_file():
        raise FinalistsError(ENV, f"{run_dir} is not a run folder (no state.json)")
    cfg = Archive(run_dir).config()
    if cfg["run"]["kind"] != "explore":
        raise FinalistsError(ENV, f"{run_dir.name} is a {cfg['run']['kind']} run: its finalists are "
                                  "`evolve.py finalists` and `evolve.py test`")
    if args.budget_usd is not None and not args.budget_usd > 0:
        raise FinalistsError(ENV, "--budget-usd must be above 0")
    if args.parallel is not None and args.parallel < 1:
        raise FinalistsError(ENV, "--parallel is 1 or more")
    step = Step(run_dir, args)
    if step.data and step.data["stage"] == "done":
        print(report(step))
        print(f"finalists: already done ({step.data['result']}); {step.dir / REPORT_NAME}")
        return OK
    picks = step.data["picks"] if step.data else step.fresh_picks()
    if step.data and [p["id"] for p in step.fresh_picks()] != [p["id"] for p in picks]:
        print(f"warning: the run's top {TOP_K} changed since the finalists started ({[p['id'] for p in picks]} were "
              "picked); the finalists go on with their picks", flush=True)
    busy = None
    if explore.lock_held(run_dir):
        busy = (f"{run_dir.name}: another process holds the run lock (a round is running); run the finalists after "
                "the rounds end")
    elif step.st["current"] is not None:
        busy = (f"{run_dir.name}: round {step.st['round']} ({step.st['current']}) is in progress; finish it first "
                f"({explore.continue_command(run_dir)}), then run the finalists")
    if args.dry_run:  # read only: also while a round runs (the picks are those of now)
        if busy:
            print(f"note: {busy}")
        return dry_run(step, picks)
    if busy:
        raise FinalistsError(ENV, busy)
    explore.apply_run_paths(step.run_dir)
    with evolve._run_lock(run_dir):
        if step.data is None:
            step.data = step.new_state(picks, float(args.budget_usd or step.planned_budget(len(picks))))
            if not picks:
                step.data["winner_reason"] = "the run has no accepted (flagged) version besides c000"
            step.save()
        elif args.budget_usd is not None and args.budget_usd != step.data["budget"]["usd"]:
            step.data["budget"]["usd"] = float(args.budget_usd)
            step.data["budget"]["history"].append({"at": utc_now(), "usd": float(args.budget_usd)})
            step.save()
        for name, overlap in step.data["overlap_with_evolve"].items():
            if overlap:
                print(f"warning: {len(overlap)} {name} task(s) are also in the run's EVOLVE dataset: {overlap}",
                      flush=True)
        try:
            for stage in STAGES:
                if step.data["stage"] != stage:
                    continue
                if not args.skip_credit_check:
                    _credit_gate(step, f"before {stage}")
                step.validation() if stage == "validation" else step.test()
        finally:
            write_text_atomic(step.dir / REPORT_NAME, report(step))
    print(report(step))
    print(f"finalists: {step.data['result']}; {step.dir / REPORT_NAME}" +
          (f"; {step.dir / CSV_NAME}" if step.data["result"] == "winner" else ""))
    return OK


HELP = __doc__.split("\n\n")[0] + """

Runs the finalists of an explore run after its rounds: the top 3 accepted versions by EVOLVE score on VALIDATION (2
passes each, every call at once), the best validation pass rate wins, and the winner runs once on TEST (2 passes at
once) with the base c000 beside it, under the run's own trial settings. Writes <run>/finalists/ (finalists.json,
finalists.md, test_trials.csv and the evaluate.sh out folders). It costs what the run's trials cost (picks x 2 x
the validation tasks, then 4 x the test tasks); --dry-run prints the picks and the exact commands and spends
nothing. Resumable: run it again after a kill. Exit 0 done or no winner, 1 a call broke (run again), 2 refused, 3
budget.
"""


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="select-and-test.sh", description=HELP,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", required=True, help="the explore run folder (or its id under decorum/evolver_silo/runs/)")
    p.add_argument("--dry-run", action="store_true", help="print the picks, scores and the exact evaluate.sh "
                   "commands; run nothing, write nothing, spend nothing")
    p.add_argument("--skip-credit-check", action="store_true", help="skip the credit and key check of the trial "
                   "models before each paid stage")
    p.add_argument("--parallel", type=int, help="trials at once per call (default: every task of the split)")
    p.add_argument("--budget-usd", type=float, help="the finalists' total cap (default: every planned call's cap, "
                   "its trials x the run's assumed trial cost x 1.5)")
    p.add_argument("--validation-dataset", help=f"the VALIDATION split (default {VALIDATION_SPLIT})")
    p.add_argument("--test-dataset", help=f"the TEST split (default {TEST_SPLIT})")
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    try:
        return run(args)
    except FinalistsError as e:
        print(f"select-and-test: {e.message}", file=sys.stderr, flush=True)
        return e.code
    except evolve.Exit as e:
        print(f"select-and-test: {e.message}", file=sys.stderr, flush=True)
        return e.code
    except (explore.ExploreError, dataset_file.DatasetError, ArchiveError) as e:
        print(f"select-and-test: {e}", file=sys.stderr, flush=True)
        return ENV


if __name__ == "__main__":
    sys.exit(main())
