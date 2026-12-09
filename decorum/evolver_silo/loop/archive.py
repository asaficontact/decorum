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

Attempt folders are written by `digest.write_attempt` (EA-5, EA-19); the evidence rebuilt from them
(`history.md`, `tasks/index.md`, `task_classes.json`) by the other writers of `digest.py`.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import yaml

from loop import dataset_file, digest
from loop.atomic import write_json_atomic, write_text_atomic  # noqa: F401 (write_text_atomic: imported from here)
from loop.digest import trial_cost  # noqa: F401 (EA-24's one rule, in digest.py; evolve.py imports it from here)

SCHEMA_VERSION = 1
ID_PATTERN = re.compile(r"^c([0-9]{3})$")
ATTEMPT_PATTERN = re.compile(r"^attempt-([0-9]+)$")
BUCKETS = ("noise", "proposer", "repair", "canary", "full", "sentinel", "parent_rerun", "confirm", "fresh",
           "validation", "test")
ROUND_BUCKETS = ("proposer", "repair", "canary", "full", "sentinel", "parent_rerun", "confirm", "fresh")
ATTEMPT_STAGES = ("noise", "canary", "full", "confirm", "sentinel", "fresh")
COST_SOURCES = ("cli", "tokens", "results", "estimate")
FREE_BACKENDS = ("faux", "fake")  # config `backend` values whose zero charge is legal (EA-25); results.json says faux


class ArchiveError(Exception):
    """A write the archive refuses: a second decision, a zero charge, results of another dataset, and so on."""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def money(usd: float) -> float:
    """Dollars as written: rounded to 4 decimals (02 section 5)."""
    return round(float(usd), 4)


def read_json(path: str | os.PathLike) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def call_number(out: str | os.PathLike) -> int:
    """The `n` of an out folder named `<stage>-<n>` (1 when the name has no number)."""
    m = re.search(r"-([0-9]+)$", Path(out).name)
    return int(m.group(1)) if m else 1


class Archive:
    """`runs/<run-id>/`: state, candidates, attempts, decisions and the ledger (02 section 3)."""

    def __init__(self, run_dir: str | os.PathLike):
        self.run_dir = Path(run_dir)
        self.candidates_dir = self.run_dir / "candidates"
        self.host_dir = self.run_dir / "host"
        self._config: dict | None = None
        self._dataset: dataset_file.Dataset | None = None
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

    def evolve_dataset(self) -> dataset_file.Dataset:
        """The run's EVOLVE split file, `decorum/evolver_silo/splits/<name>.json` of the run's tree (in an explore run
        the dataset file `datasets.evolve` may name instead: `dataset_file.resolve`), checked against
        `state.dataset`."""
        if self._dataset is None:
            name = self.state()["dataset"]["name"]
            path = self.run_dir.parents[1] / "splits" / f"{name}.json"
            named = ((self.config() or {}).get("datasets") or {}).get("evolve") \
                if (self.run_dir / "config.yaml").is_file() else None
            if dataset_file.is_path(named):
                path = dataset_file.resolve(self.run_dir.parents[3], named)
            dataset = dataset_file.load(path)
            if dataset.ref != self.evolve_ref():
                raise ArchiveError(f"the split file of {name} is {dataset.ref}, the run's is {self.evolve_ref()}")
            self._dataset = dataset
        return self._dataset

    def host_paths(self) -> tuple[Path, ...]:
        """The host paths scrubbed from copied evidence (04 EP-43)."""
        return digest.host_paths(self.run_dir, Path(self.config()["workspace"]["root"]).expanduser())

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

    def decision_inputs(self, cid: str) -> dict | None:
        """`host/<id>/decision-inputs.json`: how many attempts of the parent's lineage `decide` read (EA-8)."""
        path = self.host_dir / cid / "decision-inputs.json"
        return read_json(path) if path.exists() else None

    def write_decision_inputs(self, cid: str, record: dict) -> None:
        write_json_atomic(self.host_dir / cid / "decision-inputs.json", record)

    # ------------------------------------------------------------------------------------------ attempts
    def attempts(self, cid: str) -> list[dict]:
        tasks = self.candidates_dir / cid / "tasks"
        if not tasks.is_dir():
            return []
        found = [read_json(p) for p in tasks.glob("*/attempt-*/attempt.json")
                 if ATTEMPT_PATTERN.match(p.parent.name)]
        return sorted(found, key=lambda a: (a["task"], a["attempt"]))

    def add_attempts(self, cid: str, results: dict, stage: str, dataset: str, *, out: str,
                     for_candidate: str | None = None, sentinel_kinds: dict[str, str] | None = None,
                     on_warning: Callable[[str], None] | None = None, final: bool = False) -> list[Path]:
        """Store the trials of one `results.json` as attempts of `cid` and return the folders written.

        `dataset` is the ref of the call's dataset and must be the run's EVOLVE split, as must the results' own
        `dataset`: the content hash decides, then the name (02 section 12); `unlocked` results are refused (EA-39).
        Every task must be an EVOLVE task and every `trial_dir` must lie in the call's `<out>/jobs/` (no link out
        of it); both are checked before anything is written. `out` is the call's out folder relative to the run
        folder. A trial whose (`out`, `attempt_index`, `task`) is already recorded is skipped (EA-14). While the
        call is not complete, an `infra_invalid` trial that may still be retried (`infra_retries` below
        `eval.retry_infra`) is left for a later collection: a resumed call replaces it with its retry; unless
        `final`, which the caller passes when no later run of the call will be collected (EA-19: one folder per
        trial, valid or not): such a trial is then archived as it stands. A relative `trial_dir` is refused. Trials are
        written in the order of their attempt index, then task id (EA-19), one folder per trial, valid or not.
        Sentinel attempts give `sentinel_kinds` (task to `treatment` or `always`) and, like a drift re-run,
        `for_candidate` (EA-6). `on_warning` receives each warning of `digest.write_attempt` (for `evolve.log`).
        """
        if stage not in ATTEMPT_STAGES:
            raise ArchiveError(f"unknown attempt stage {stage!r}")
        self._require_evolve(dataset, results.get("dataset"))
        if results.get("unlocked"):
            raise ArchiveError("unlocked results never enter a run (EA-39)")
        meta, state = self.get(cid), self.state()
        if results["version_sha256"] != meta["version_sha256"] or results["kernel_sha256"] != state["kernel_sha256"]:
            raise ArchiveError(f"{cid}: results name another version or kernel hash")
        evolve = self.evolve_dataset()
        rows = sorted(((entry["attempt"], trial["task"], entry["job"], trial)
                       for entry in results["attempts"] for trial in entry["trials"]), key=lambda r: (r[0], r[1]))
        outsiders = sorted({task for _, task, _, _ in rows if task not in evolve.tasks})
        if outsiders:
            raise ArchiveError(f"{len(outsiders)} task(s) of these results are not EVOLVE tasks; nothing is stored")
        jobs = Path(os.path.realpath(self.run_dir / out / "jobs"))
        for _, task, _, trial in rows:
            if not Path(trial["trial_dir"]).is_absolute():
                raise ArchiveError(f"{task}: trial_dir is not an absolute path; nothing is stored")
            if not Path(os.path.realpath(trial["trial_dir"])).is_relative_to(jobs):
                raise ArchiveError(f"{task}: trial_dir is not inside {out}/jobs/; nothing is stored")
        retries = self.config()["eval"]["retry_infra"]
        seen = {(a["source"]["out"], a["source"]["attempt_index"], a["source"]["task"]) for a in self.attempts(cid)}
        written = []
        for attempt_index, task, job, trial in rows:
            if (out, attempt_index, task) in seen:
                continue
            if (not final and not results["complete"] and trial["validity"] == "infra_invalid"
                    and trial["infra_retries"] < retries):
                continue  # its retry may still replace it (EA-14 keys the attempt only once it is final)
            task_dir = self.candidates_dir / cid / "tasks" / task
            numbers = [int(m.group(1)) for p in task_dir.glob("attempt-*") if (m := ATTEMPT_PATTERN.match(p.name))]
            call = digest.Call(out=out, attempt_index=attempt_index, job=job,
                               version_sha256=results["version_sha256"], kernel_sha256=results["kernel_sha256"],
                               dataset=evolve, host_paths=self.host_paths(), backend=results["backend"],
                               fallback_cost_usd=self.config()["eval"]["fallback_trial_cost_usd"],
                               for_candidate=for_candidate)
            kind = (sentinel_kinds or {}).get(task) if stage == "sentinel" else None
            folder, warnings = digest.write_attempt(trial, self.candidates_dir / cid, stage,
                                                    max(numbers, default=0) + 1, call=call, sentinel_kind=kind)
            for warning in warnings if on_warning else ():
                on_warning(warning)
            written.append(folder)
        return written

    def _require_evolve(self, *refs: str | None) -> None:
        """02 section 12: only the run's EVOLVE split is stored; a ref is `<name>@<hash>`, and the content hash is
        what tells two datasets apart (a split copied under another name has the same hash)."""
        evolve = self.state()["dataset"]
        for ref in refs:
            name, _, content = (ref or "").rpartition("@")
            if content != evolve["hash"] or name != evolve["name"]:
                raise ArchiveError(f"only results of the EVOLVE dataset {self.evolve_ref()} are stored under "
                                   f"candidates/, not {ref}")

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
        unless its source is `results`: an estimate is never 0, but recorded costs can be. In this arm a team run on
        a model server of your own, or on the scripted stand-in, records a cost of 0 (`digest.trial_cost`), as a
        `faux` or `fake` trial does.
        """
        if entry["bucket"] not in BUCKETS or entry["source"] not in COST_SOURCES:
            raise ArchiveError(f"bad spend entry {entry['id']}: bucket {entry['bucket']}, source {entry['source']}")
        if not re.fullmatch(re.escape(f"{entry['candidate']}:{entry['bucket']}:") + r"[1-9][0-9]*", entry["id"]):
            raise ArchiveError(f"spend entry id {entry['id']} is not <candidate>:<bucket>:<n>")
        free = entry["source"] == "results"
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
