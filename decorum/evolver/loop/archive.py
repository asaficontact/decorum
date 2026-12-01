"""The run archive: the only reader and writer of `runs/<run-id>/` (02 sections 2.2, 3, 4, 5 and 7).

- EA-10 every JSON and Markdown file is written to `<name>.tmp`, flushed, and renamed; a finished attempt folder
  is never rewritten (it is built under a hidden temporary name and renamed into place).
- EA-11 `allocate` takes the larger of `state.next_candidate` and one more than the highest `cNNN` folder, and
  writes the counter before it creates the folder, so an id is never reused.
- EA-12 `decision.json` is written exactly once per candidate.
- EA-14 `add_attempts` skips a trial whose `source` key (`out`, `attempt_index`, `task`) is already recorded, and
  accepts only results of the run's EVOLVE dataset (02 section 12) that are not `unlocked` (EA-39).
- EA-20, EA-25 `charge` keeps one ledger whose totals are recomputed from its entries; an entry replaces an
  earlier one with the same id; a charge of 0 is refused unless it is a `results` charge of a `faux` or `fake`
  run.

Two functions stand in for E3's `digest.py` until the integration swaps them in: `write_attempt` (the attempt
folder) and `Archive.write_history`. `Archive.write_task_classes` stands in for `digest.write_task_classes`.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import statistics
import threading
from datetime import datetime, timezone
from pathlib import Path

import yaml

SCHEMA_VERSION = 1
ID_PATTERN = re.compile(r"^c([0-9]{3})$")
ATTEMPT_PATTERN = re.compile(r"^attempt-([0-9]+)$")
BUCKETS = ("noise", "proposer", "repair", "canary", "full", "sentinel", "parent_rerun", "confirm", "fresh",
           "validation", "test")
ROUND_BUCKETS = ("proposer", "repair", "canary", "full", "sentinel", "parent_rerun", "confirm", "fresh")
ATTEMPT_STAGES = ("noise", "canary", "full", "confirm", "sentinel", "fresh")
COST_SOURCES = ("cli", "tokens", "results", "estimate")
FREE_BACKENDS = ("faux", "fake")  # the only backends whose zero trial cost is legal (EA-24, EA-25)
_EFFECT_COUNTS = ("refuse", "defer", "notify", "route")


class ArchiveError(Exception):
    """A write the archive refuses: a second decision, a zero charge, results of another dataset, and so on."""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def money(usd: float) -> float:
    """Dollars as written: rounded to 4 decimals (02 section 5)."""
    return round(float(usd), 4)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_text_atomic(path: str | os.PathLike, text: str) -> None:
    """EA-10: write `<name>.tmp`, flush it to disk, rename it over `<name>`, then flush the folder."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def write_json_atomic(path: str | os.PathLike, obj: object) -> None:
    write_text_atomic(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def read_json(path: str | os.PathLike) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def call_number(out: str | os.PathLike) -> int:
    """The `n` of an out folder named `<stage>-<n>` (1 when the name has no number)."""
    m = re.search(r"-([0-9]+)$", Path(out).name)
    return int(m.group(1)) if m else 1


def trial_cost(trial: dict, backend_label: str, fallback_usd: float) -> tuple[float, str]:
    """EA-24: the cost of one trial of `results.json` and its source.

    A cost that is null or 0 on a backend other than `faux` is charged `eval.fallback_trial_cost_usd` as an
    estimate; a `faux` trial's recorded cost (0 unless the rewards file gives one) is taken as it is.
    """
    usd = trial.get("cost_usd")
    if backend_label == "faux":
        return float(usd or 0.0), "results"
    if usd is None or usd <= 0:
        return float(fallback_usd), "estimate"
    return float(usd), "results"


def write_attempt(trial: dict, dest: Path, record: dict) -> None:
    """Write one attempt folder: E1's stand-in for E3's `digest.write_attempt`.

    `trial` is the trial entry of `results.json` (its `trial_dir` names the kernel's output), `dest` an empty
    folder that the archive renames into place as `attempt-N/` once this returns, and `record` the complete
    `attempt.json` (02 section 5.6). This stand-in writes `attempt.json` only; E3's version also copies
    `summary.json`, `forum.jsonl` and the sessions from `trial_dir` and renders `trial.md` (EA-5, EP-14).
    """
    write_json_atomic(dest / "attempt.json", record)


class Archive:
    """`runs/<run-id>/`: state, candidates, attempts, decisions and the ledger (02 section 3)."""

    def __init__(self, run_dir: str | os.PathLike):
        self.run_dir = Path(run_dir)
        self.candidates_dir = self.run_dir / "candidates"
        self.host_dir = self.run_dir / "host"
        self._config: dict | None = None
        self._state: dict | None = None  # state.json as last read or written; this process is its only writer
        self._spend_lock = threading.Lock()  # the two calls of a stage 2 window charge from two threads

    # ------------------------------------------------------------------------------------------- run files
    def config(self) -> dict:
        if self._config is None:
            self._config = yaml.safe_load((self.run_dir / "config.yaml").read_text(encoding="utf-8"))
        return self._config

    def state(self) -> dict:
        """`state.json`, read once and then kept as written (the run lock makes this process its only writer)."""
        if self._state is None:
            self._state = read_json(self.run_dir / "state.json")
        return copy.deepcopy(self._state)

    def write_state(self, state: dict) -> None:
        state = {"schema_version": SCHEMA_VERSION, **state}
        write_json_atomic(self.run_dir / "state.json", state)
        self._state = copy.deepcopy(state)

    def update_state(self, **fields) -> dict:
        state = self.state()
        state.update(fields)
        self.write_state(state)
        return state

    def evolve_ref(self) -> str:
        """The dataset ref `<name>@<hash>` of the run's EVOLVE split, the only dataset the archive stores."""
        dataset = self.state()["dataset"]
        return f"{dataset['name']}@{dataset['hash']}"

    # ------------------------------------------------------------------------------------------ candidates
    def _folder_ids(self) -> list[str]:
        if not self.candidates_dir.is_dir():
            return []
        return sorted(p.name for p in self.candidates_dir.iterdir() if p.is_dir() and ID_PATTERN.match(p.name))

    def allocate(self) -> str:
        """EA-11: start a round and return its candidate id.

        The id is the larger of `state.next_candidate` and one more than the highest `cNNN` folder. `state.json`
        (`next_candidate`, `current`, `round`) is written first, then the folder is created, so a crash between
        the two never lets the id be handed out again.
        """
        state = self.state()
        highest = max((int(ID_PATTERN.match(i).group(1)) for i in self._folder_ids()), default=-1)
        number = max(int(state.get("next_candidate") or 0), highest + 1)
        cid = f"c{number:03d}"
        state.update(next_candidate=number + 1, current=cid, round=int(state.get("round") or 0) + 1)
        self.write_state(state)
        (self.candidates_dir / cid).mkdir(parents=True)
        return cid

    def meta_less_ids(self) -> list[str]:
        """Candidate folders with no `meta.json` (a crash in `select`, EA-14)."""
        return [i for i in self._folder_ids() if not (self.candidates_dir / i / "meta.json").exists()]

    def version_dir(self, cid: str) -> Path:
        return self.candidates_dir / cid / "version"

    def create(self, meta: dict) -> None:
        """Write a new candidate's `meta.json`, the marker of state `select`."""
        path = self.candidates_dir / meta["id"] / "meta.json"
        if path.exists():
            raise ArchiveError(f"{meta['id']} already has a meta.json")
        write_json_atomic(path, {"schema_version": SCHEMA_VERSION, **meta})

    def get(self, cid: str) -> dict:
        return read_json(self.candidates_dir / cid / "meta.json")

    def all(self) -> list[dict]:
        return [self.get(i) for i in self._folder_ids() if (self.candidates_dir / i / "meta.json").exists()]

    def update(self, cid: str, **fields) -> dict:
        meta = self.get(cid)
        meta.update(fields, updated_at=utc_now())
        write_json_atomic(self.candidates_dir / cid / "meta.json", meta)
        return meta

    def advance(self, cid: str, stage: str) -> dict:
        return self.update(cid, stage=stage)

    def lineage(self, cid: str) -> list[str]:
        """The candidate and its ancestors, nearest first, back to `c000`."""
        chain = [cid]
        while (parent := self.get(chain[-1])["parent"]) is not None:
            chain.append(parent)
        return chain

    # ----------------------------------------------------------------------------------------- decisions
    def decision(self, cid: str) -> dict | None:
        path = self.candidates_dir / cid / "decision.json"
        return read_json(path) if path.exists() else None

    def write_decision(self, cid: str, decision: dict) -> None:
        """EA-12: `decision.json` is written exactly once; a second write is refused."""
        path = self.candidates_dir / cid / "decision.json"
        if path.exists():
            raise ArchiveError(f"{cid}: decision.json is written once and already exists")
        write_json_atomic(path, {"schema_version": SCHEMA_VERSION, **decision})

    # ------------------------------------------------------------------------------------------ attempts
    def attempts(self, cid: str) -> list[dict]:
        tasks = self.candidates_dir / cid / "tasks"
        if not tasks.is_dir():
            return []
        found = [read_json(p) for p in tasks.glob("*/attempt-*/attempt.json")
                 if ATTEMPT_PATTERN.match(p.parent.name)]
        return sorted(found, key=lambda a: (a["task"], a["attempt"]))

    def add_attempts(self, cid: str, results: dict, stage: str, dataset: str, *, out: str,
                     for_candidate: str | None = None, sentinel_kinds: dict[str, str] | None = None) -> list[Path]:
        """Store the trials of one `results.json` as attempts of `cid` and return the folders written.

        `dataset` is the ref of the call's dataset and must be the run's EVOLVE split, as must the results' own
        `dataset`; `unlocked` results are refused (EA-39). `out` is the call's out folder relative to the run
        folder. A trial whose (`out`, `attempt_index`, `task`) is already recorded is skipped (EA-14). Trials are
        written in the order of their attempt index, then task id (EA-19), one folder per trial, valid or not.
        Sentinel attempts give `sentinel_kinds` (task to `treatment` or `always`) and, like a drift re-run,
        `for_candidate` (EA-6).
        """
        if stage not in ATTEMPT_STAGES:
            raise ArchiveError(f"unknown attempt stage {stage!r}")
        evolve = self.evolve_ref()
        if dataset != evolve or results.get("dataset") != evolve:
            raise ArchiveError(f"only results of the EVOLVE dataset {evolve} are stored under candidates/")
        if results.get("unlocked"):
            raise ArchiveError("unlocked results never enter a run (EA-39)")
        meta, state = self.get(cid), self.state()
        if results["version_sha256"] != meta["version_sha256"] or results["kernel_sha256"] != state["kernel_sha256"]:
            raise ArchiveError(f"{cid}: results name another version or kernel hash")
        fallback = self.config()["eval"]["fallback_trial_cost_usd"]
        seen = {(a["source"]["out"], a["source"]["attempt_index"], a["source"]["task"]) for a in self.attempts(cid)}
        rows = sorted(((entry["attempt"], trial["task"], entry["job"], trial)
                       for entry in results["attempts"] for trial in entry["trials"]), key=lambda r: (r[0], r[1]))
        written = []
        for attempt_index, task, job, trial in rows:
            if (out, attempt_index, task) in seen:
                continue
            task_dir = self.candidates_dir / cid / "tasks" / task
            numbers = [int(m.group(1)) for p in task_dir.glob("attempt-*") if (m := ATTEMPT_PATTERN.match(p.name))]
            n = max(numbers, default=0) + 1
            usd, source = trial_cost(trial, results["backend"], fallback)
            validity = trial["validity"]
            record = {
                "schema_version": SCHEMA_VERSION, "candidate": cid, "task": task, "attempt": n, "stage": stage,
                "for_candidate": for_candidate,
                "sentinel_kind": (sentinel_kinds or {}).get(task) if stage == "sentinel" else None,
                "pass": None if validity == "infra_invalid" else trial["outcome"] == "passed",
                "valid": trial["valid"], "validity": validity, "scored": validity != "infra_invalid",
                "rule_errors": trial["rule_errors"], "end_reason": trial["end_reason"],
                "infra_reason": trial["infra_reason"], "infra_retries": trial["infra_retries"],
                "cost_usd": money(usd), "cost_source": source, "duration_sec": trial["duration_sec"],
                "version_sha256": results["version_sha256"], "kernel_sha256": results["kernel_sha256"],
                "source": {"out": out, "attempt_index": attempt_index, "task": task, "job": job},
            }
            tmp = task_dir / f".attempt-{n}.tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            write_attempt(trial, tmp, record)
            dest = task_dir / f"attempt-{n}"
            os.replace(tmp, dest)
            _fsync_dir(task_dir)
            written.append(dest)
        return written

    # ------------------------------------------------------------------------------------------ evidence
    def write_history(self) -> None:
        """`history.md` (02 section 5.8), rebuilt from the attempt files: E1's stand-in for `digest.write_history`."""
        metas = {m["id"]: m for m in self.all()}
        rows = ["| candidate | version | parent | task | attempt | stage | result | cost_usd | sec | end_reason |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        for cid in sorted(metas):
            meta = metas[cid]
            for a in self.attempts(cid):
                result = {"valid": "PASS" if a["pass"] else "FAIL", "rule_invalid": "RULE_ERROR",
                          "infra_invalid": "INFRA"}[a["validity"]]
                sec = "-" if a["duration_sec"] is None else f"{a['duration_sec']:.0f}"
                rows.append(f"| {cid} | {meta['version_name']} | {meta['parent'] or '-'} | {a['task']} | "
                            f"{a['attempt']} | {a['stage']} | {result} | {a['cost_usd']:.2f} | {sec} | "
                            f"{a['end_reason'] or '-'} |")
        write_text_atomic(self.run_dir / "history.md", "\n".join(rows) + "\n")

    def write_task_classes(self) -> dict:
        """`task_classes.json` (02 section 5.10) with the health checks of 05 XP-13, written once after the noise
        run: E1's stand-in for `digest.write_task_classes`. Returns the record."""
        cfg, state, base = self.config(), self.state(), self.get("c000")
        noise = [a for a in self.attempts("c000") if a["stage"] == "noise"]
        outs = sorted({a["source"]["out"] for a in noise}, key=call_number)
        tasks = state["dataset"]["tasks"]
        by_key = {(a["source"]["out"], a["task"]): a for a in noise}
        record_tasks, counts = {}, {"always": 0, "never": 0, "flaky": 0, "unknown": 0}
        for task in tasks:
            pattern = "".join(_pattern_char(by_key.get((out, task))) for out in outs)
            scored = sum(c in "10E" for c in pattern)
            passed = pattern.count("1")
            cls = ("unknown" if scored < 2 else "always" if passed == scored else "never" if passed == 0
                   else "flaky")
            counts[cls] += 1
            record_tasks[task] = {"class": cls, "scored": scored, "passed": passed, "pattern": pattern}
        totals = [sum(1 for a in noise if a["source"]["out"] == out and a["pass"]) for out in outs]
        infra_rates = []
        for out in outs:
            trials = [a for a in noise if a["source"]["out"] == out]
            infra_rates.append(round(sum(a["validity"] == "infra_invalid" for a in trials) / len(trials), 4))
        costs = [a["cost_usd"] for a in noise]
        durations = [a["duration_sec"] for a in noise if a["duration_sec"] is not None]
        end_reasons: dict[str, int] = {}
        for a in noise:
            if a["end_reason"]:
                end_reasons[a["end_reason"]] = end_reasons.get(a["end_reason"], 0) + 1
        validity = {v: sum(a["validity"] == v for a in noise) for v in ("valid", "rule_invalid", "infra_invalid")}
        per_trial_mean = money(sum(costs) / len(costs)) if costs else 0.0
        fallback = cfg["eval"]["fallback_trial_cost_usd"]
        checks = [
            {"check": "infra_errors", "value": max(infra_rates, default=0.0), "threshold": 0.10},
            {"check": "rule_errors", "value": validity["rule_invalid"], "threshold": 0},
            {"check": "never_tasks", "value": counts["never"], "threshold": 2},
            {"check": "always_tasks", "value": counts["always"], "threshold": 5},
            {"check": "cost_per_trial", "value": per_trial_mean, "threshold": money(1.5 * fallback)},
        ]
        for check in checks:  # never and always tasks are minimums; the other three are maximums
            at_least = check["check"] in ("never_tasks", "always_tasks")
            check["pass"] = check["value"] >= check["threshold"] if at_least else check["value"] <= check["threshold"]
        record = {
            "schema_version": SCHEMA_VERSION, "version": base["version_name"],
            "version_sha256": base["version_sha256"], "kernel_sha256": state["kernel_sha256"],
            "dataset": self.evolve_ref(), "passes": len(outs), "totals": totals,
            "mean": money(statistics.fmean(totals)) if totals else 0.0,
            "sd": money(statistics.stdev(totals)) if len(totals) > 1 else 0.0,
            "tasks": record_tasks, "counts": counts,
            "flipped": sum("1" in t["pattern"] and ("0" in t["pattern"] or "E" in t["pattern"])
                           for t in record_tasks.values()),
            "validity": validity, "infra_rate_per_pass": infra_rates,
            "cost_usd": {"total": money(sum(costs)), "per_trial_mean": per_trial_mean,
                         "per_trial_max": money(max(costs, default=0.0))},
            "duration_sec": {"per_trial_mean": round(statistics.fmean(durations), 1) if durations else None,
                             "per_trial_max": max(durations, default=None)},
            "end_reasons": end_reasons, "rule_decisions": self._rule_decisions("c000"),
            "health": {"checks": checks, "passed": all(c["pass"] for c in checks)},
        }
        write_json_atomic(self.run_dir / "task_classes.json", record)
        return record

    def _rule_decisions(self, cid: str) -> dict:
        """Sums of `summary.json` `rules.<key>.by_hook` over a version's attempt folders (refuse, defer, notify,
        route). E1's attempt folders hold no `summary.json`, so this is empty until E3's writer copies them."""
        totals: dict = {}
        for path in sorted((self.candidates_dir / cid / "tasks").glob("*/attempt-*/summary.json")):
            for rule, entry in (read_json(path).get("rules") or {}).items():
                for hook, counts in (entry.get("by_hook") or {}).items():
                    for effect in _EFFECT_COUNTS:
                        if counts.get(effect):
                            slot = totals.setdefault(rule, {}).setdefault(hook, {})
                            slot[effect] = slot.get(effect, 0) + counts[effect]
        return totals

    # ---------------------------------------------------------------------------------------------- spend
    def spend(self) -> dict:
        return read_json(self.run_dir / "spend.json")

    def init_spend(self, run_usd: float, rounds_usd: float, reserved_final_usd: float) -> None:
        self._write_spend({"caps": {"run_usd": money(run_usd), "rounds_usd": money(rounds_usd)},
                           "reserved_final_usd": money(reserved_final_usd), "entries": []})

    def set_run_cap(self, run_usd: float) -> None:
        """`spend.json` `caps.run_usd` mirrors `state.run_cap_usd` (raised only by `evolve.py raise-cap`)."""
        with self._spend_lock:
            spend = self.spend()
            spend["caps"]["run_usd"] = money(run_usd)
            self._write_spend(spend)

    def charge(self, entry: dict) -> None:
        """EA-20, EA-25: add a ledger entry, or replace the earlier entry with the same id.

        `entry` holds `id` (`<candidate>:<bucket>:<n>`), `bucket`, `candidate`, `usd`, `source`, `trials`,
        `estimated_trials` and `ref`; `at` is set here. A negative charge is refused, and so is a charge of 0
        unless its source is `results` and the run's backend is `faux` or `fake`.
        """
        if entry["bucket"] not in BUCKETS or entry["source"] not in COST_SOURCES:
            raise ArchiveError(f"bad spend entry {entry['id']}: bucket {entry['bucket']}, source {entry['source']}")
        if not re.fullmatch(re.escape(f"{entry['candidate']}:{entry['bucket']}:") + r"[1-9][0-9]*", entry["id"]):
            raise ArchiveError(f"spend entry id {entry['id']} is not <candidate>:<bucket>:<n>")
        free = entry["source"] == "results" and self.config()["backend"] in FREE_BACKENDS
        if entry["usd"] < 0 or (entry["usd"] == 0 and not free):
            raise ArchiveError(f"{entry['id']}: a cost of {entry['usd']} is never recorded (EA-25)")
        new = {"id": entry["id"], "at": utc_now(), "bucket": entry["bucket"], "candidate": entry["candidate"],
               "usd": money(entry["usd"]), "source": entry["source"], "trials": entry["trials"],
               "estimated_trials": entry["estimated_trials"], "ref": entry["ref"]}
        with self._spend_lock:
            spend = self.spend()
            spend["entries"] = [e for e in spend["entries"] if e["id"] != new["id"]] + [new]
            self._write_spend(spend)

    def spent(self, buckets: str | tuple[str, ...] | None = None) -> float:
        """The ledger total, or the total of one bucket or of several."""
        if isinstance(buckets, str):
            buckets = (buckets,)
        return money(sum(e["usd"] for e in self.spend()["entries"] if buckets is None or e["bucket"] in buckets))

    def _write_spend(self, spend: dict) -> None:
        entries = sorted(spend["entries"], key=_entry_order)
        by_bucket: dict[str, float] = {}
        for e in entries:
            by_bucket[e["bucket"]] = money(by_bucket.get(e["bucket"], 0.0) + e["usd"])
        write_json_atomic(self.run_dir / "spend.json", {
            "schema_version": SCHEMA_VERSION, "caps": spend["caps"], "reserved_final_usd": spend["reserved_final_usd"],
            "total_usd": money(sum(e["usd"] for e in entries)), "by_bucket": by_bucket, "entries": entries})


def _entry_order(entry: dict) -> tuple:
    """Ledger order: by candidate, then bucket in the order of a round, then call number. Two calls of one window
    charge from two threads, so insertion order would not be reproducible."""
    candidate, bucket, n = entry["id"].split(":")
    return candidate, BUCKETS.index(bucket), int(n)


def _pattern_char(attempt: dict | None) -> str:
    """One character of a `task_classes.json` pattern: `1`, `0`, `E` (rule error) or `-` (not scored)."""
    if attempt is None or not attempt["scored"]:
        return "-"
    if attempt["validity"] == "rule_invalid":
        return "E"
    return "1" if attempt["pass"] else "0"
