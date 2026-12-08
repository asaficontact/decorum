"""The acceptance simulation (`03` section 8, SIM-1 to SIM-6; `06` WE2.10; `07` Q-E2-13).

A seeded Monte Carlo of whole rounds. The outcomes come from the one fake backend, `FakeBackend`, in its memory
mode (`06` WE1.4: no second fake), with per-task pass probabilities from `reference_model.yaml`; every decision is
made by the real `loop/select.py` and `loop/gates.py`: the classes and the pooled "never" (CLS-1 to CLS-6), the
scores (SC-1 to SC-3), the check plan (G0.8, CP-1 to CP-7, both forms), the preservation pick (PRES-1), the
canary gate (G1.1 to G1.5), the sentinel split and the drift trigger (SENT-1 to SENT-3, G2.1 to G2.7), the
pairing (G2.8), the confirmation tasks of G3.2 and G3.3 (qualifying fixes, lost tasks, unscored always-passed
tasks) and `decide` (ACC-1 to ACC-4, G3.4). Nothing of the rule is re-stated here.

One simulated round group draws a parent (a flaky task's p once), runs the parent's noise passes as separate
one-pass calls, and then runs one round for each of the five candidate effects against that same parent (common
random numbers: the effects share the parent and every draw that does not depend on the effect). Scenario C first
runs scenario A rounds with a fix-2 candidate until one is flagged (with its fresh pass), and that candidate is
the parent; its "never" is pooled with the base's attempts. Each round is the parent's first round as a parent:
sentinel cursor 0 and an empty drift window.

Every round group is seeded by (seed, scenario, index), so the same seed gives the same figures whatever the
number of worker processes or the chunk size (SIM-6).

The prompt Evolver (docs/PRDs/evolver-prompt/PLAN.md 4.3): the simulated plan's `expected` is a behaviour signature,
`{metric: spawns, role: sim-<child>}` (one role per generation, so a later plan never meets an earlier generation's
spawns, CP-7), and the fake's activation injects that many spawn records into a trial's `summary.json`. The gates
read trial folders, so each memory-mode summary is written once into a small folder cache (`trace`), keyed by its
content: the statistics are those of the rules simulation, with a signature-agnostic activation (the signature is
shown or not, per trial, exactly as before).

Command line (the full run; writes the report):

    python decorum/evolver_prompt/loop/tests/sim/acceptance.py [--workers N] [--rounds R] [--out reports/acceptance.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import random
import shutil
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if __package__ in (None, ""):  # the import root of the loop package (loop/__init__.py), and this folder
    for p in (str(_HERE.parents[2]), str(_HERE)):
        if p not in sys.path:
            sys.path.insert(0, p)

import yaml  # noqa: E402

import reference_model  # noqa: E402

from loop import gates, hashes, version_dir  # noqa: E402
from loop import select as selection  # noqa: E402
from loop.backend import EvalRequest  # noqa: E402
from loop.fake.backend import FakeBackend  # noqa: E402
from loop.fake.scenario import Scenario  # noqa: E402

PARAMS = _HERE / "acceptance.yaml"
REPORT = _HERE / "reports" / "acceptance.json"
KERNEL_SHA256 = hashlib.sha256(b"decorum acceptance simulation kernel").hexdigest()
VERSIONS = ("c000", "c001", "c002")
RUN = Path("/sim-run")  # memory mode: out folders are names only, nothing is written
STAGES = ("canary", "full", "sentinel", "parent_rerun", "confirm", "fresh")
Z95 = 1.959963984540054


def load_params(path: str | Path = PARAMS) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def role_key(child: str) -> str:
    """The subagent role a candidate's plan names: one role per generation, so a later plan never meets an earlier
    generation's activations (CP-7)."""
    return f"sim-{child}"


def next_id(cid: str) -> str:
    return f"c{int(cid[1:]) + 1:03d}"


def make_workspace(root: Path, tasks: list[str]) -> None:
    """Three tiny version folders (every `playbook/lead.md` differs between any two, so CP-4 holds) and the EVOLVE
    dataset file the fake backend reads."""
    for v in VERSIONS:
        d = root / v
        (d / "playbook").mkdir(parents=True, exist_ok=True)
        (d / "manifest.json").write_text(json.dumps({"name": v}), encoding="utf-8")
        (d / "rulebook.yaml").write_text("forum: {}\nthread_types: {}\n", encoding="utf-8")
        (d / "playbook" / "lead.md").write_text(f"# The simulated lead prompt of {v}\n", encoding="utf-8")
    (root / "evolve.json").write_text(json.dumps({"hash": "sim", "tasks": tasks}), encoding="utf-8")


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + Z95 ** 2 / n
    mid = (p + Z95 ** 2 / (2 * n)) / den
    half = Z95 * math.sqrt(p * (1 - p) / n + Z95 ** 2 / (4 * n * n)) / den
    return (max(0.0, mid - half), min(1.0, mid + half))


class Simulator:
    """One worker's simulator: the model, the parameters and the version folders."""

    def __init__(self, params: dict, model: reference_model.ReferenceModel, root: Path):
        self.params = params
        self.model = model
        self.root = root
        self.tasks = [t.id for t in model.tasks]
        self.dataset = root / "evolve.json"
        self.files = {v: version_dir.read_version(root / v) for v in VERSIONS}
        self.sha = {v: hashes.hash_version(root / v) for v in VERSIONS}
        self.seed = params["seed"]
        self.order = selection.sentinel_order(self.tasks, self.seed)  # SENT-1, fixed once for the run
        self.plan_cfg = params["plan"]
        self.gates_cfg = params["gates"]
        self.traces = root / "traces" / str(os.getpid())  # this worker's folder cache (`trace`)
        self._trace_cache: dict[str, Path] = {}

    def trace(self, summary: dict | None) -> Path | None:
        """A trial folder holding `summary` (what the gates read: `summary.json`; the spawns signature needs no
        session), shared by every trial whose summary has the same content."""
        if summary is None:
            return None
        text = json.dumps(summary, sort_keys=True)
        key = hashlib.sha256(text.encode()).hexdigest()[:20]
        if key not in self._trace_cache:
            folder = self.traces / key
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "summary.json").write_text(text, encoding="utf-8")
            self._trace_cache[key] = folder
        return self._trace_cache[key]

    # ------------------------------------------------------------------------------------------- backend
    def backend(self, key: str, probs: dict[str, dict[str, float]]) -> FakeBackend:
        """A memory-mode `FakeBackend` whose scenario gives each version its per-task pass probabilities. In the
        removal form a version shows the spawn its child's plan will remove, on every task."""
        versions = {}
        for v, ps in probs.items():
            knobs: dict = {"tasks": {t: {"p_pass": p} for t, p in ps.items()}}
            if self.plan_cfg["form"] == "removal":
                knobs["activation"] = self._activation(next_id(v), 1)
            versions[v] = knobs
        scenario = Scenario({"seed": key, "label": "faux", "cost_usd": 0.0, "versions": versions, "calls": {}})
        return FakeBackend(scenario, None, memory=True, kernel_sha256=KERNEL_SHA256, retry_infra=1)

    def _activation(self, child: str, count: int) -> dict:
        return {"metric": "spawns", "role": role_key(child), "count": count}

    def call(self, backend: FakeBackend, key: str, version: str, folder: str, bucket: str, tasks: list[str], *,
             stage: str, for_candidate: str | None = None, kinds: dict[str, str] | None = None,
             signature_on: list[str] = (), abort: int | None = None) -> gates.Trials:
        """One `evaluate.sh` call of `version` (1 attempt per task) on the fake backend, collected as attempts.
        `signature_on`: the candidate's treatment tasks, on which its expected behaviour occurs with probability
        `signature_rate` per trial (SIM-1)."""
        rel = f"host/{folder}/eval/{bucket}"
        activation_on = []
        rate = float(self.plan_cfg["signature_rate"])
        appearance = self.plan_cfg["form"] == "appearance"
        for t in signature_on:
            if t not in tasks:
                continue
            shows = rate >= 1.0 or random.Random(f"{key}|signature|{version}|{rel}|{t}").random() < rate
            if appearance and shows:
                activation_on.append([t, 1, self._activation(version, 1)])
            elif not appearance and not shows:  # removal: the spawn is still there
                activation_on.append([t, 1, self._activation(version, 1)])
        if activation_on:
            backend.scenario.data["calls"][rel] = {"activation_on": activation_on}
        req = EvalRequest(version_dir=self.root / version, dataset=self.dataset, out=RUN / rel,
                          bucket=bucket.rsplit("-", 1)[0], candidate=folder, concurrency=1,
                          max_cost_usd=float("inf"), version_sha256=self.sha[version], tasks=tuple(tasks),
                          abort_after_invalid=abort, mode="lead")
        result = backend.evaluate(req)
        if result.problem is not None or result.results is None:
            raise RuntimeError(f"{rel}: unusable results ({result.problem})")
        attempts, folders = [], {}
        for entry in result.results["attempts"]:
            for trial in entry["trials"]:
                validity = trial["validity"]
                folder = self.trace(result.summaries.get((entry["attempt"], trial["task"])))
                attempts.append({  # the fields of attempt.json that select.py and gates.py read (02 section 5.6)
                    "candidate": version, "task": trial["task"], "stage": stage, "for_candidate": for_candidate,
                    "sentinel_kind": (kinds or {}).get(trial["task"]) if stage == "sentinel" else None,
                    "pass": None if validity == "infra_invalid" else trial["outcome"] == "passed",
                    "valid": trial["valid"], "validity": validity, "scored": validity != "infra_invalid",
                    "rule_errors": trial["rule_errors"], "trace": folder})
                folders[trial["task"]] = folder
        broken = result.exit_code not in (0, 3)
        stopped = result.results["stopped"] == "too_many_invalid"
        return gates.Trials(attempts, folders, broken, stopped)

    def noise(self, backend: FakeBackend, key: str, passes: int) -> list[dict]:
        """The base's noise run: `passes` separate one-pass calls (CLS-4)."""
        out = []
        for n in range(1, passes + 1):
            out += self.call(backend, key, "c000", "c000", f"noise-{n}", self.tasks, stage="noise").attempts
        return out

    # ---------------------------------------------------------------------------------------------- a round
    def round(self, key: str, parent: str, child: str, ancestors: list[str], attempts: dict[str, list[dict]],
              probs: dict[str, dict[str, float]], drift_flips: list[int]) -> dict:
        """One round of `child` against `parent`. Returns, per drift_flips value, the branch result
        `{outcome, decision, trials, rerun, drift, child_attempts, parent_attempts}`, plus `cp_details`."""
        tasks, g, cfg = self.tasks, self.gates_cfg, self.plan_cfg
        backend = self.backend(key, probs)
        parent_atts = list(attempts[parent])
        anc_atts = [a for anc in ancestors for a in attempts[anc]]
        s_classes = selection.classes(parent_atts, anc_atts, tasks)                                  # CLS-5 S
        never = sorted(t for t, c in s_classes.items() if c == selection.NEVER)
        base = {"trials": Counter(), "rerun": False, "drift": None, "child_attempts": [],
                "parent_attempts": parent_atts, "decision": None}

        def same_for_all(result: dict) -> dict:
            return {df: result for df in drift_flips}

        if not never:                                                                                 # SEL-4/6
            return same_for_all({**base, "outcome": "stop:no_never_tasks"})
        raised = sorted(t for t in tasks if probs[child][t] > probs[parent][t])
        treatment = ([t for t in raised if t in never] + [t for t in never if t not in raised])[:min(2, len(never))]
        count = {"min_count": 1} if cfg["form"] == "appearance" else {"max_count": 0}
        plan = {"treatment_tasks": treatment, "rationale": "simulated", "expected_effect": "simulated",
                "expected": {"metric": "spawns", "role": role_key(child), **count}}
        traces = {t: [(f"{a['stage']}-{i}", a["trace"]) for i, a in enumerate(parent_atts)
                      if a["task"] == t and a["trace"] is not None] for t in treatment}

        def decide(**kw) -> dict:
            return gates.decide(gates.DecisionInputs(id=child, parent=parent, tasks=tasks, plan=plan,
                                                     ancestor_attempts=anc_atts,
                                                     **{"parent_attempts": parent_atts, **kw}))

        findings = gates.validate_check_plan(plan, classes=s_classes, evolve_tasks=tasks,               # G0.8
                                             parent_files=self.files[parent], child_files=self.files[child],
                                             parent_traces=traces)
        if findings:
            d = decide(stage0=findings)
            return same_for_all({**base, "outcome": d["outcome"], "decision": d,
                                 "cp_details": sorted({f.detail for f in findings})})

        always = sorted(t for t, c in s_classes.items() if c == selection.ALWAYS)
        trials = Counter()
        preservation, _ = selection.pick_preservation(always, self.seed, child,                       # PRES-1
                                                      selection.rates(parent_atts, tasks), treatment)
        canary_tasks = gates.canary_tasks(treatment, preservation)                                    # G1.1
        canary = self.call(backend, key, child, child, "canary-1", canary_tasks, stage="canary",
                           signature_on=treatment)
        trials["canary"] += len(canary_tasks)
        child_atts = list(canary.attempts)
        if gates.canary_gate(canary, plan).outcome:                                                   # G1.2-5
            d = decide(canary=canary)
            return same_for_all({**base, "outcome": d["outcome"], "decision": d, "trials": trials,
                                 "child_attempts": child_atts})

        treat_s, always_s, _cursor = selection.pick_sentinels(                                        # G2.1
            self.order, always, treatment[:g["sentinels_treatment"]], 0, g["sentinels_always"])
        kinds = {**{t: "always" for t in always_s}, **{t: "treatment" for t in treat_s}}
        full = self.call(backend, key, child, child, "full-1", tasks, stage="full", signature_on=treatment,
                         abort=g["abort_after_invalid"])                                              # G2.2 (a)
        sent = self.call(backend, key, parent, child, "sentinel-1", [*treat_s, *always_s], stage="sentinel",
                         for_candidate=child, kinds=kinds)                                            # G2.2 (b)
        trials["full"] += len(full.attempts)
        trials["sentinel"] += len(sent.attempts)
        child_atts += full.attempts
        parent_atts = parent_atts + list(sent.attempts)
        if gates.full_pass_outcome(full, treatment, abort_after_invalid=g["abort_after_invalid"]):   # G2.3-5
            d = decide(canary=canary, full=full)
            return same_for_all({**base, "outcome": d["outcome"], "decision": d, "trials": trials,
                                 "child_attempts": child_atts, "parent_attempts": parent_atts})

        branches: dict[bool, dict] = {}
        out = {}
        for df in drift_flips:                                                                        # G2.6
            record = gates.sentinel_record(parent_atts, child, treat_s, always_s, call_broken=sent.broken,
                                           drift_flips=df, drift_rate_trials=g["drift_rate_trials"],
                                           drift_rate_min=g["drift_rate_min"])
            rerun = record["drift_rerun"]
            if rerun not in branches:
                branches[rerun] = self._after_sentinels(backend, key, child, parent, plan, treatment, canary, full,
                                                        record, parent_atts, anc_atts, child_atts,
                                                        Counter(trials), probs)
            out[df] = branches[rerun]
        return out

    def _after_sentinels(self, backend, key, child, parent, plan, treatment, canary, full, record, parent_atts,
                         anc_atts, child_atts, trials, probs) -> dict:
        tasks = self.tasks
        parent_atts, child_atts = list(parent_atts), list(child_atts)
        broken_rerun = False
        if record["drift_rerun"]:                                                                     # G2.7
            rerun = self.call(backend, key, parent, child, "parent_rerun-1", tasks, stage="full",
                              for_candidate=child)
            trials["parent_rerun"] += len(rerun.attempts)
            broken_rerun = rerun.broken or rerun.stopped
            parent_atts += rerun.attempts
        d_classes = selection.classes(parent_atts, anc_atts, tasks)                                  # CLS-5 D
        pairing = gates.pair(full, d_classes, plan)                                                   # G2.8
        failed, _ = gates.stage2_conditions(pairing, selection.parent_mean(parent_atts, pairing.scored))  # G3.1
        confirm = retry = None
        if not failed and not broken_rerun:
            confirm_tasks = gates.confirm_tasks(pairing)                                              # G3.2
            confirm = self.call(backend, key, child, child, "confirm-1", confirm_tasks, stage="confirm",
                                signature_on=treatment)
            trials["confirm"] += len(confirm_tasks)
            child_atts += confirm.attempts
            again = gates.retry_tasks(confirm, confirm_tasks)                                         # G3.3
            if again and not confirm.broken:
                retry = self.call(backend, key, child, child, "confirm-2", again, stage="confirm",
                                  signature_on=treatment)
                trials["confirm"] += len(again)
                child_atts += retry.attempts
        d = gates.decide(gates.DecisionInputs(                                                        # G3.4
            id=child, parent=parent, tasks=tasks, parent_attempts=parent_atts, ancestor_attempts=anc_atts,
            plan=plan, canary=canary, full=full, sentinel=record, parent_rerun_broken=broken_rerun,
            confirm=confirm, confirm_retry=retry))
        if d["outcome"] == "flagged":                                                                 # G3.5
            fresh = self.call(backend, key, child, child, "fresh-1", tasks, stage="fresh")
            trials["fresh"] += len(fresh.attempts)
            child_atts += fresh.attempts
        return {"outcome": d["outcome"], "decision": d, "trials": trials, "rerun": record["drift_rerun"],
                "drift": record["trigger"], "child_attempts": child_atts, "parent_attempts": parent_atts}

    # ---------------------------------------------------------------------------------------- a round group
    def group(self, scenario: str, index: int) -> dict:
        """One round group: the parent of `scenario` and one round per candidate effect. Returns
        `{effect: {drift_flips: branch}}` and, for scenario C, the tries it took to flag the parent."""
        spec = self.params["scenarios"][scenario]
        key = f"{self.seed}|{scenario}|{index}"
        base_p = self.model.draw_parent(random.Random(f"{key}|parent"))
        variants = [self.gates_cfg["drift_flips"], *self.params.get("drift_flips_variants", [])]
        variants = list(dict.fromkeys(variants))
        tries = 0
        if "parent_effect" not in spec:
            parent, child, ancestors = "c000", "c001", []
            attempts = {"c000": self.noise(self.backend(key, {"c000": base_p}), key, spec["noise_passes"])}
            parent_p = base_p
            mapping: dict[str, str] = {}
        else:
            first_p = self.model.candidate(spec["parent_effect"], base_p)
            for tries in range(1, spec["max_tries"] + 1):
                tkey = f"{key}|try{tries}"
                noise = self.noise(self.backend(tkey, {"c000": base_p}), tkey, spec["noise_passes"])
                r = self.round(tkey, "c000", "c001", [], {"c000": noise}, {"c000": base_p, "c001": first_p},
                               [self.gates_cfg["drift_flips"]])[self.gates_cfg["drift_flips"]]
                if r["outcome"] == "flagged":
                    break
            else:
                raise RuntimeError(f"{key}: no {spec['parent_effect']} candidate flagged in {spec['max_tries']} tries")
            parent, child, ancestors = "c001", "c002", ["c000"]
            attempts = {"c000": r["parent_attempts"], "c001": r["child_attempts"]}
            parent_p = first_p
            mapping = dict(spec.get("candidate_task_map") or {})
            key = f"{key}|gen2"
        out = {}
        for effect in self.params["effects"]:
            changes = {mapping.get(t, t): p for t, p in self.model.candidates[effect].items()}
            child_p = {t: changes.get(t, p) for t, p in parent_p.items()}
            out[effect] = self.round(key, parent, child, ancestors, attempts, {parent: parent_p, child: child_p},
                                     variants)
        return {"effects": out, "tries": tries}


# ------------------------------------------------------------------------------------------------ the tallies


def _empty_tally(variants: list[int]) -> dict:
    return {"rounds": 0, "outcomes": Counter(), "cp_details": Counter(), "trials": Counter(), "drift_fired": 0,
            "drift_triggers": Counter(), "flagged_by_df": Counter({df: 0 for df in variants})}


_SIMULATORS: dict[tuple, Simulator] = {}


def _simulator(params_json: str, model_path: str, root: str) -> Simulator:
    k = (params_json, model_path, root)
    if k not in _SIMULATORS:
        _SIMULATORS[k] = Simulator(json.loads(params_json), reference_model.load(model_path), Path(root))
    return _SIMULATORS[k]


def _chunk(job: tuple) -> dict:
    """Worker: round groups [start, stop) of one scenario. Returns the tallies per effect."""
    params_json, model_path, root, scenario, start, stop = job
    sim = _simulator(params_json, model_path, root)
    main = sim.gates_cfg["drift_flips"]
    variants = list(dict.fromkeys([main, *sim.params.get("drift_flips_variants", [])]))
    tallies = {e: _empty_tally(variants) for e in sim.params["effects"]}
    tries = []
    for index in range(start, stop):
        g = sim.group(scenario, index)
        tries.append(g["tries"])
        for effect, by_df in g["effects"].items():
            t = tallies[effect]
            r = by_df[main]
            t["rounds"] += 1
            t["outcomes"][r["outcome"]] += 1
            for detail in r.get("cp_details", ()):
                t["cp_details"][detail] += 1
            t["trials"].update(r["trials"])
            if r["drift"]:
                t["drift_fired"] += 1
                t["drift_triggers"][r["drift"]] += 1
            for df in variants:
                t["flagged_by_df"][df] += by_df[df]["outcome"] == "flagged"
    return {"tallies": tallies, "tries": tries}


def _cell(t: dict, variants: list[int], main: int) -> dict:
    n = t["rounds"]
    k = t["outcomes"]["flagged"]
    rate = k / n
    lo, hi = wilson(k, n)
    cell = {
        "rounds": n, "flagged": k, "rate": round(rate, 6), "se": round(math.sqrt(rate * (1 - rate) / n), 6),
        "ci95": [round(lo, 6), round(hi, 6)],
        "outcomes": {o: {"count": c, "share": round(c / n, 6)} for o, c in sorted(t["outcomes"].items())},
        "check_plan_details": {d: round(c / n, 6) for d, c in sorted(t["cp_details"].items())},
        "cp7_share": round(t["cp_details"].get("expected_vs_parent", 0) / n, 6),
        "drift_trigger_share": round(t["drift_fired"] / n, 6),
        "drift_triggers": dict(sorted(t["drift_triggers"].items())),
        "mean_trials": {s: round(t["trials"].get(s, 0) / n, 4) for s in STAGES},
    }
    cell["mean_trials"]["total"] = round(sum(t["trials"].values()) / n, 4)
    cell["drift_flips"] = {}
    for df in variants:
        kf = t["flagged_by_df"][df]
        lo, hi = wilson(kf, n)
        cell["drift_flips"][str(df)] = {"flagged": kf, "rate": round(kf / n, 6),
                                        "se": round(math.sqrt((kf / n) * (1 - kf / n) / n), 6),
                                        "ci95": [round(lo, 6), round(hi, 6)]}
    return cell


def model_digest(model_path: str | Path = reference_model.PATH) -> dict:
    """The part of `reference_model.yaml` this simulation reads (the tasks and the five candidates; not the
    `mde` block), with its SHA-256, so the report names the model it was computed on."""
    data = yaml.safe_load(Path(model_path).read_text(encoding="utf-8"))
    used = {k: data[k] for k in ("classes", "tasks", "candidates")}
    return {**used, "sha256": hashlib.sha256(json.dumps(used, sort_keys=True).encode()).hexdigest()}


def simulate(*, params: dict | None = None, params_path: str | Path = PARAMS,
             model_path: str | Path = reference_model.PATH, rounds: int | None = None,
             scenarios: list[str] | None = None, workers: int = 1, chunk: int = 200,
             with_variants: bool = True) -> dict:
    """The acceptance figures per scenario and candidate effect (SIM-2, SIM-4), the SIM-5 finding, and the
    cross-check variants."""
    params = params or load_params(params_path)
    rounds = rounds or params["rounds"]
    scenarios = scenarios or list(params["scenarios"])
    model = reference_model.load(model_path)
    main = params["gates"]["drift_flips"]
    variants = list(dict.fromkeys([main, *params.get("drift_flips_variants", [])]))
    started = time.time()
    root = Path(tempfile.mkdtemp(prefix="decorum-acceptance-"))
    try:
        make_workspace(root, [t.id for t in model.tasks])
        params_json = json.dumps(params, sort_keys=True)
        jobs = [(params_json, str(model_path), str(root), s, a, min(rounds, a + chunk))
                for s in scenarios for a in range(0, rounds, chunk)]
        if workers > 1:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                outputs = list(pool.map(_chunk, jobs))
        else:
            outputs = [_chunk(job) for job in jobs]
    finally:
        shutil.rmtree(root, ignore_errors=True)
    merged = {s: {e: _empty_tally(variants) for e in params["effects"]} for s in scenarios}
    tries: dict[str, list[int]] = {s: [] for s in scenarios}
    for job, output in zip(jobs, outputs):
        s = job[3]
        tries[s] += output["tries"]
        for e, t in output["tallies"].items():
            m = merged[s][e]
            m["rounds"] += t["rounds"]
            m["drift_fired"] += t["drift_fired"]
            for field in ("outcomes", "cp_details", "trials", "drift_triggers", "flagged_by_df"):
                m[field].update(t[field])
    report = {
        "schema_version": 1, "seed": params["seed"], "rounds": rounds,
        "reference_model": model_digest(model_path), "parameters": params,
        "code": "real loop.select and loop.gates (classes, scores, validate_check_plan, pick_preservation, "
                "canary_gate, sentinel_order, pick_sentinels, sentinel_record, full_pass_outcome, pair, "
                "stage2_conditions, confirm_tasks, retry_tasks, decide); outcomes from loop.fake.backend."
                "FakeBackend in memory mode",
        "scenarios": {},
    }
    for s in scenarios:
        cells = {e: _cell(merged[s][e], variants, main) for e in params["effects"]}
        entry = {"spec": params["scenarios"][s], "effects": cells}
        if tries[s] and any(tries[s]):
            entry["parent_tries"] = {"mean": round(sum(tries[s]) / len(tries[s]), 4), "max": max(tries[s])}
        report["scenarios"][s] = entry
    threshold = params["sim5_threshold"]
    nulls = {s: report["scenarios"][s]["effects"]["null"]["rate"] for s in scenarios if "null" in params["effects"]}
    report["sim5"] = {"threshold": threshold, "null_false_accept": nulls,
                      "exceeded": sorted(s for s, r in nulls.items() if r > threshold)}
    if with_variants:
        report["variants"] = {}
        for name, spec in (params.get("variants") or {}).items():
            vparams = _merge(params, {k: v for k, v in spec.items() if k != "rounds"})
            vparams.pop("variants", None)
            sub = simulate(params=vparams, params_path=params_path, model_path=model_path, rounds=spec["rounds"],
                           scenarios=["A"], workers=workers, chunk=chunk, with_variants=False)
            report["variants"][name] = {
                "rounds": spec["rounds"], "scenario": "A", "override": {k: v for k, v in spec.items() if k != "rounds"},
                "rates": {e: {k: c[k] for k in ("rate", "se", "ci95")}
                          for e, c in sub["scenarios"]["A"]["effects"].items()}}
    report["seconds"] = round(time.time() - started, 1)
    report["workers"] = workers
    report["python"] = platform.python_version()
    return report


def table(report: dict) -> str:
    """The figures table: scenario x effect, accept rate with its 95% Monte Carlo interval."""
    effects = list(next(iter(report["scenarios"].values()))["effects"])
    lines = ["| Scenario | " + " | ".join(effects) + " |", "|---|" + "---|" * len(effects)]
    for s, entry in report["scenarios"].items():
        cells = [f"{100 * c['rate']:.1f}% [{100 * c['ci95'][0]:.1f}, {100 * c['ci95'][1]:.1f}]"
                 for c in entry["effects"].values()]
        lines.append(f"| {s} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def stable(report: dict) -> dict:
    """The report without the fields that depend on the machine (for SIM-6 comparisons)."""
    out = json.loads(json.dumps(report))
    for k in ("seconds", "workers", "python"):
        out.pop(k, None)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The acceptance simulation of 03 section 8 (full run).")
    parser.add_argument("--workers", type=int, default=min(4, max(1, (os.cpu_count() or 2) - 2)))
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--out", default=str(REPORT))
    args = parser.parse_args(argv)
    if args.workers > 4:
        parser.error("at most 4 worker processes")
    report = simulate(rounds=args.rounds, workers=args.workers)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(table(report))
    if report["sim5"]["exceeded"]:
        print(f"SIM-5 FINDING: null false accept above {report['sim5']['threshold']:.0%} in scenario(s) "
              f"{', '.join(report['sim5']['exceeded'])}: the owner decides before E8")
    print(f"{report['seconds']} s on {args.workers} workers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
