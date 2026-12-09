"""The host's glue between the archive and the pure decision code (`02` section 3; `06` WE2.9, WE3.3).

`select.py` and `gates.py` are pure; this module reads what they need from the run folder (`archive.Archive`)
and hands their answers back to `evolve.py`, which holds no gate, selection or scoring logic of its own. It holds:

- the evidence inputs of `digest.py`: a version's classes and score for `tasks/index.md`, the noise-only classes
  and the health checks of `05` XP-13 for `task_classes.json`;
- the behaviour-activity table of the noise run (`write_behaviour_activity`, from `behaviour.profile`), the
  Silo-Bench surface's counterpart of the rule-activity table;
- `GateDecisions`, the `evolve.Decisions` seam over `select.py` and `gates.py`. The gates count behaviour signatures
  in trial folders (`behaviour.py`), so the trials handed to them are attempt folders (`summary.json` and the
  copied trace), not parsed summaries.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from loop import behaviour, dataset_file, digest, explore_settings, gates, grading, leak
from loop import select as selection
from loop.archive import Archive, read_json, write_text_atomic
from loop.backend import read_results
from loop.version_dir import read_version


# ---------------------------------------------------------------------------------------------- evidence inputs
def tasks_of(archive: Archive) -> list[str]:
    return list(archive.state()["dataset"]["tasks"])


def min_attempts(archive: Archive) -> int:
    """The scored attempts a task class needs (CLS-2): `gates.min_attempts_for_class`, but never more than
    `noise.passes` (owner decision, explore runs): with one base pass every task is `always` or `never` and nothing
    is flaky; with two or more passes `flaky` applies. The noise classes and every later round use this value."""
    cfg = archive.config()
    wanted = int(cfg["gates"]["min_attempts_for_class"])
    passes = (cfg.get("noise") or {}).get("passes")
    return min(wanted, int(passes)) if isinstance(passes, int) and passes >= 1 else wanted


def version_classes(archive: Archive, cid: str, cut: dict | None = None) -> dict[str, str]:
    """CLS-2 with `never` pooled over the lineage (CLS-6), from every attempt of `cid` and of its ancestors (only
    those within `cut`, when given: see `GateDecisions.cut`)."""
    own = attempts(archive, cid, cut)
    ancestors = [a for anc in archive.lineage(cid)[1:] for a in attempts(archive, anc, cut)]
    return selection.classes(own, ancestors, tasks_of(archive), min_attempts=min_attempts(archive))


def attempts(archive: Archive, cid: str, cut: dict | None = None) -> list[dict]:
    """The attempts of `cid`; with `cut` only those numbered at most the cut's count on their task."""
    found = archive.attempts(cid)
    if cut is None:
        return found
    limit = cut.get(cid, {})
    return [a for a in found if a["attempt"] <= limit.get(a["task"], 0)]


def own_full_score(archive: Archive) -> bool:
    """Explore runs (owner decision, 2026-12-02): a version's own full-pass attempts are its score (SC-1 with
    `own_full`, `select.is_score_attempt`), and a flagged child gets no fresh pass. Main and setup runs: never."""
    return archive.config()["run"]["kind"] == "explore"


def flaky_targets(archive: Archive) -> bool:
    """`gates.flaky_targets` (owner decision 2026-12-07; default off): a parent's flaky tasks are targets like its
    never-passed ones (`select.targets`): they keep it a parent (SEL-4), may be treatment tasks (CP-2, CP-3) and
    are fixed when the child passes every attempt (G2.8, `gates.pair`)."""
    return bool((archive.config().get("gates") or {}).get("flaky_targets", False))


def flaky_passes(archive: Archive, cid: str, tasks: list[str]) -> list[tuple[str, int, int]]:
    """(task, passes, scored attempts) of `cid`'s own attempts on each of `tasks` (its flaky tasks, for `TASK.md`)."""
    counts = selection.tally(archive.attempts(cid))
    return [(t, counts.get(t, (0, 0))[1], counts.get(t, (0, 0))[0]) for t in tasks]


def archived_sha256(archive: Archive, cid: str) -> dict[str, str]:
    """With `gates.reject_duplicates` (owner decision 2026-12-07; default off), every earlier candidate of the run
    other than `cid` and its parent, with its hash version: what `duplicate_version` compares the child with. Void
    candidates were never judged, so they are left out. Off: none (no child is a duplicate)."""
    if not (archive.config().get("gates") or {}).get("reject_duplicates", False):
        return {}
    parent = archive.get(cid)["parent"]
    return {m["id"]: m["version_sha256"] for m in archive.all()
            if m["id"] not in (cid, parent) and m.get("version_sha256")
            and not str(m.get("outcome") or "").startswith("void:")}


def is_flagged(archive: Archive, cid: str) -> bool:
    """`c000`, a version with status `flagged`, or a candidate whose decision is `flagged` (before its RECORD)."""
    if cid == selection.BASE or archive.get(cid)["status"] == "flagged":
        return True
    decision = archive.decision(cid)
    return decision is not None and decision["outcome"] == "flagged"


def version_score(archive: Archive, cid: str) -> digest.Score | None:
    """SC-2 of a flagged version (provisional while it has no score attempt on some task); None otherwise. In an
    explore run its own full pass is score (`own_full_score`), so a flagged child is scored on it, not provisional."""
    if not is_flagged(archive, cid):
        return None
    own, tasks, own_full = archive.attempts(cid), tasks_of(archive), own_full_score(archive)
    return digest.Score(selection.score(own, tasks, own_full), selection.provisional(own, tasks, own_full))


def write_evidence(archive: Archive, *cids: str) -> None:
    """`tasks/index.md` of each named candidate, then `history.md` (02 sections 5.8, 5.9; EA-45 step 4)."""
    for cid in dict.fromkeys(c for c in cids if c):
        digest.write_index(archive.run_dir, cid, version_classes(archive, cid), version_score(archive, cid))
    digest.write_history(archive.run_dir)


def proposer_inputs(archive: Archive, cid: str) -> dict:
    """The failure digest of the parent and the candidates table (04 sections 7.3, 7.4; EP-28, EP-32, EP-33), the
    parent's classes as in its `tasks/index.md`, every flagged version's SC-2 score; and the focus set of EP-32:
    `recent_ids`, the three most recent finished candidates other than the parent (newest first; `TASK.md`'s
    `{recent_ids}`), and `focus`, the parent followed by them."""
    parent = archive.get(cid)["parent"]
    metas = archive.all()
    recent = [m["id"] for m in sorted(metas, key=lambda m: m["id"], reverse=True)
              if m["status"] != "in_progress" and m["id"] not in (cid, parent)][:3]
    scores = {m["id"]: version_score(archive, m["id"]) for m in metas if m["id"] != cid}
    return {"recent_ids": recent, "focus": [parent, *recent],
            "failure_digest": digest.failure_digest(archive.run_dir, parent, version_classes(archive, parent)),
            "candidates_table": digest.candidates_table(archive.run_dir, parent,
                                                        {c: s for c, s in scores.items() if s is not None})}


def sentinel_results(archive: Archive, cid: str, parent: str, start: dict) -> list[dict]:
    """The parent's sentinel trials of `cid`'s round against the parent's classes at selection (`meta.s_snapshot`):
    one `{task, kind, parent_class, result}` per sentinel task, `result` pass, fail, rule error, infra error or
    none (no trial). An always sentinel that fails is a flip; a treatment sentinel that passes is the parent passing
    a task it never passed. Recorded in `meta.sentinel.results` when the sentinels only monitor (explore runs)."""
    snap = archive.get(cid)["s_snapshot"] or {}
    classes = {t: c for c, tasks in snap.items() for t in tasks}
    trials = {a["task"]: a for a in archive.attempts(parent)
              if a["stage"] == "sentinel" and a["for_candidate"] == cid}

    def result(a: dict | None) -> str:
        if a is None:
            return "none"
        if a["validity"] == "rule_invalid":
            return "rule error"
        if not a["scored"]:
            return "infra error"
        return "pass" if selection.passed(a) else "fail"

    kinds = [(t, "treatment") for t in start["sentinel_treatment"]] + [(t, "always") for t in start["sentinel_always"]]
    return [{"task": t, "kind": k, "parent_class": classes.get(t, "unknown"), "result": result(trials.get(t))}
            for t, k in kinds]


def class_minimums(cfg: dict) -> tuple[int, int]:
    """05 XP-13: the never-passed and always-passed tasks the noise run must find before rounds start: 2 and 5; in an
    explore run (owner decision) 1 and `gates.sentinels_always`, so a base that solves most tasks still evolves
    (one never task is a treatment; the always sentinels need that many always tasks)."""
    if cfg["run"]["kind"] == "explore":
        return 1, int(cfg["gates"]["sentinels_always"])
    return 2, 5


def noise_health(archive: Archive, classes: dict[str, str]) -> dict:
    """The health checks of `05` XP-13 over `c000`'s noise attempts: `{ checks[], passed }`."""
    noise = [a for a in archive.attempts(selection.BASE) if a["stage"] == "noise"]
    explore = own_full_score(archive)

    def pass_of(a: dict) -> tuple[str, int]:  # a call; in an explore run (one base call) also its attempt index
        return a["source"]["out"], int(a["source"].get("attempt_index") or 1) if explore else 1
    outs = sorted({pass_of(a) for a in noise})
    infra = [Fraction(sum(not a["scored"] for a in noise if pass_of(a) == out),
                      sum(pass_of(a) == out for a in noise)) for out in outs]
    counts = {c: sum(v == c for v in classes.values()) for c in selection.SNAPSHOT_KEYS}
    targets = len(selection.targets(classes, flaky=flaky_targets(archive)))
    costs = [Fraction(str(a["cost_usd"])) for a in noise]
    per_trial = float(sum(costs) / len(costs)) if costs else 0.0
    fallback = archive.config()["eval"]["fallback_trial_cost_usd"]
    never_min, always_min = class_minimums(archive.config())
    checks = [
        {"check": "infra_errors", "value": float(max(infra, default=0)), "threshold": 0.10},
        {"check": "rule_errors", "value": sum(a["validity"] == "rule_invalid" for a in noise), "threshold": 0},
        {"check": "never_tasks", "value": targets, "threshold": never_min},
        {"check": "always_tasks", "value": counts["always"], "threshold": always_min},
        {"check": "cost_per_trial", "value": round(per_trial, 4), "threshold": round(1.5 * fallback, 4)},
    ]
    for check in checks:  # never and always tasks are minimums; the other three are maximums
        at_least = check["check"] in ("never_tasks", "always_tasks")
        check["pass"] = check["value"] >= check["threshold"] if at_least else check["value"] <= check["threshold"]
    return {"checks": checks, "passed": all(c["pass"] for c in checks)}


def write_task_classes(archive: Archive) -> dict:
    """`task_classes.json` once after the noise run: the classes of the noise attempts alone (CLS-4) and the
    health checks; then the behaviour-activity table of the noise run (the lead's delegation and the commands run).
    Returns the record."""
    noise = [a for a in archive.attempts(selection.BASE) if a["stage"] == "noise"]
    classes = selection.classes(noise, [], tasks_of(archive), min_attempts=min_attempts(archive))
    path = digest.write_task_classes(archive.run_dir, classes, noise_health(archive, classes),
                                     by_attempt=own_full_score(archive))  # explore: one base call of N attempts
    write_behaviour_activity(archive.run_dir, selection.BASE, behaviour_activity_path(archive.run_dir), stage="noise")
    return read_json(path)


def behaviour_activity_path(run_dir: Path) -> Path:
    """The noise run's behaviour-activity table, a host file outside `candidates/`."""
    return Path(run_dir) / "host" / "behaviour-activity.md"


MEASURES = ("team runs", "rounds", "messages", "blocks", "replies", "actions")
BEHAVIOUR_ROWS = (("team runs", "all"), ("team runs", "timed out"), ("rounds", "all"), ("messages", "delivered"),
                  ("blocks", "by rules"), ("blocks", "by the wiring"), ("replies", "all"),
                  ("replies", "no readable tool call"), *(("actions", a) for a in behaviour.ACTIONS))


def behaviour_rows(profiles: list[dict]) -> Counter:
    """(measure, scope) -> the sum over the trials' `behaviour.profile`s: team runs (and how many hit the round
    limit), rounds, messages delivered, blocks by rules (all, and by rule) and by the wiring, replies (all, and those
    with no readable tool call) and actions by kind."""
    total: Counter = Counter({k: 0 for k in BEHAVIOUR_ROWS})  # the standard rows, shown even when 0
    for p in profiles:
        total[("team runs", "all")] += 1
        total[("team runs", "timed out")] += p["timed_out"]
        total[("rounds", "all")] += p["rounds"]
        total[("messages", "delivered")] += p["messages"]
        total[("blocks", "by rules")] += p["rule_blocks"]
        total.update({("blocks", f"rule {name}"): n for name, n in p["by_rule"].items()})
        total[("blocks", "by the wiring")] += p["wiring_blocks"]
        total[("replies", "all")] += p["replies"]
        total[("replies", "no readable tool call")] += p["unparsed_replies"]
        for action, n in p["actions"].items():
            total[("actions", action)] += n
    return total


def write_behaviour_activity(run_dir: Path, cid: str, dest: Path, stage: str | None = None) -> Path:
    """The behaviour-activity table of a version: one row per measure of `behaviour.profile` (`behaviour_rows`), one
    column per pass (an `evaluate.sh` call, `source.out`) and the total, summed over the candidate's traced attempts
    (of one stage if given)."""
    cdir = Path(run_dir) / "candidates" / cid
    meta = read_json(cdir / "meta.json")
    attempts = [a for a in digest.read_attempts(cdir) if a.traced and (stage is None or a.data["stage"] == stage)]
    calls: dict[str, list] = defaultdict(list)
    for a in attempts:
        calls[a.data["source"]["out"]].append(a)
    natural = lambda text: [int(x) if x.isdigit() else x for x in re.split(r"([0-9]+)", text)]  # noqa: E731
    passes = [(out, behaviour_rows([behaviour.profile(a.folder) for a in calls[out]]))
              for out in sorted(calls, key=natural)]
    total: Counter = Counter({k: 0 for k in BEHAVIOUR_ROWS})
    for _, counts in passes:
        for key, n in counts.items():
            total[key] += n
    order = {key: i for i, key in enumerate(BEHAVIOUR_ROWS)}
    keys = sorted(total, key=lambda k: (MEASURES.index(k[0]), order.get(k, len(order)), k[1]))
    header = ["measure", "scope", *(out for out, _ in passes), "total"]
    rows = [[*key, *(counts[key] for _, counts in passes), total[key]] for key in keys]
    line = lambda cells: "| " + " | ".join(str(c) for c in cells) + " |"  # noqa: E731
    scope = f"stage {stage}" if stage else "all stages"
    text = "\n".join([
        f"# Behaviour activity of {cid} ({meta['version_name']})", "",
        f"Sums of `behaviour.profile` over {len(attempts)} traced attempts ({scope}); one column per `evaluate.sh` "
        "call.", "", line(header), "|" + "---|" * len(header), *(line(r) for r in rows)]) + "\n"
    write_text_atomic(Path(dest), text)
    return Path(dest)


# ------------------------------------------------------------------------------------------------- the decisions
HOST_VOIDS = ("interrupted", "workspace_failed", "proposer_failed", "evidence_modified", "budget")


def shown(x: Fraction) -> str:
    """A score as `status` prints it: at most two decimals (13.8, 13.33, 20)."""
    return f"{float(x):.2f}".rstrip("0").rstrip(".")


class GateDecisions:
    """The decision points of a round (`evolve.Decisions`) answered by `select.py` and `gates.py`.

    Every answer is computed from the run folder as it stands (`02` EA-8): the trials of a call are the attempts
    collected from its out folder, and whether the call was infra-broken (`02` EA-17) or stopped is read from its
    `results.json`. So a resumed state asks again and gets the same answer, and `readjudicate` rebuilds the inputs
    of `decide` from disk. The one input that moves on after a decision is the attempts of the parent and its
    ancestors (later rounds add sentinels, re-runs and fresh passes); `decide` therefore records, before
    `decision.json`, how many attempts of each lineage member and task it read (`host/<id>/decision-inputs.json`),
    and `readjudicate` reads no more than that.
    """

    def __init__(self, archive: Archive, tree: Path):
        self.archive = archive
        self.tree = Path(tree)
        self._corpus = None

    # ------------------------------------------------------------------------------------------ reading
    @property
    def cfg(self) -> dict:
        return self.archive.config()

    def plan(self, cid: str) -> dict | None:
        """`check_plan.json` when it parses as an object (stage 0 has checked it when the round got past it)."""
        path = self.archive.candidates_dir / cid / "check_plan.json"
        try:
            plan = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return plan if isinstance(plan, dict) else None

    def s_classes(self, cid: str) -> dict[str, str]:
        """The parent's S-snapshot (`meta.s_snapshot`) as task -> class."""
        snap = self.archive.get(cid)["s_snapshot"] or {}
        return {t: cls for cls, tasks in snap.items() for t in tasks}

    def full_trials(self, cid: str, *, ran: bool) -> gates.Trials | None:
        """The candidate's full pass: `full-1`, or `full-1` .. `full-N` for an explore round that split its N
        attempts into parallel one-attempt calls (`evolve.round_shape` `split_full`)."""
        meta = self.archive.get(cid)
        if (meta.get("round_shape") or {}).get("split_full"):
            n = explore_settings.of_meta(meta)["full_attempts"]
            return self.trials(cid, cid, [f"full-{k}" for k in range(1, n + 1)], ran=ran)
        return self.trials(cid, cid, "full-1", ran=ran)

    def trials(self, owner: str, cid: str, call: str | list[str], *, ran: bool = False) -> gates.Trials | None:
        """The trials of the call `host/<cid>/eval/<call>` of version `owner` (or of several calls together, read as
        one: an explore round's split full pass). A call whose `results.json` is unusable, or incomplete with no stop,
        is infra-broken (EA-17); so is a call that `ran` but left no `results.json`. Without one and without `ran`:
        None (the call was never made)."""
        calls = [call] if isinstance(call, str) else list(call)
        outs = [f"host/{cid}/eval/{c}" for c in calls]
        broken = stopped = False
        made = False
        for out in outs:
            path = self.archive.run_dir / out / "results.json"
            if not path.exists():
                broken = broken or ran
                continue
            made = True
            results, problem = read_results(path, self.archive.get(owner)["version_sha256"],
                                            self.archive.state()["kernel_sha256"])
            usable = problem is None and results is not None
            broken = broken or not usable or (not results["complete"] and results["stopped"] is None)
            stopped = stopped or (usable and results["stopped"] == "too_many_invalid")
        if not made:
            return gates.Trials([], {}, broken=True) if ran else None
        mine = [a for a in self.archive.attempts(owner) if a["source"]["out"] in outs]
        read = [a for a in digest.read_attempts(self.archive.candidates_dir / owner) if a.data["source"]["out"] in outs]
        folders = {a.data["task"]: a for a in read}
        by_attempt = {}
        if len(read) > len(folders):  # N attempts per task (an explore run's full pass): each attempt's own folder
            by_attempt = {(a.data["task"], a.data["attempt"]): (a.folder if a.traced else None) for a in read}
        return gates.Trials(mine, {t: (a.folder if a.traced else None) for t, a in folders.items()}, broken, stopped,
                            by_attempt)

    def corpus(self) -> leak.Corpus:
        """G0.7: the task text of every split the run names (EVOLVE alone in a setup run), loaded once, with the
        grading output in the evidence as it stands now (`grading_material`), read again on every call."""
        if self._corpus is None:
            self._corpus = self.task_corpus()
        return leak.with_grading(self._corpus, self.grading_material())

    def task_corpus(self) -> leak.Corpus:
        gate_cfg = self.cfg["gates"]
        return leak.load_corpus({k: dataset_file.resolve(self.tree, v) for k, v in self.cfg["datasets"].items()},
                                span=gate_cfg["leak_span_tokens"], allow=gate_cfg["leak_allow_tokens"])

    def grading_material(self) -> dict[str, tuple[list[str], list[str]]]:
        """Per task, the failing test names and failure excerpt lines of every `tests.md` in the archive (all
        candidates, all attempts): what a proposer can read in its evidence."""
        material: dict[str, tuple[list[str], list[str]]] = {}
        for path in sorted(self.archive.candidates_dir.glob(f"c*/tasks/*/attempt-*/{grading.TESTS_MD}")):
            if path.is_symlink() or not path.is_file():
                continue
            names, lines = grading.leak_material(path.read_text(encoding="utf-8", errors="replace"))
            task_names, task_lines = material.setdefault(path.parents[1].name, ([], []))
            task_names += names
            task_lines += lines
        return material

    def parent_traces(self, parent: str) -> dict[str, list[tuple[str, Path]]]:
        """CP-7: the parent's own traced attempts, as (attempt label, attempt folder) per task."""
        traces: dict[str, list[tuple[str, Path]]] = {}
        for a in digest.read_attempts(self.archive.candidates_dir / parent):
            if a.traced:
                traces.setdefault(a.data["task"], []).append((a.folder.name, a.folder))
        return traces

    def limits(self) -> gates.Limits:
        """G0.5: `config.yaml` `limits` (`changed_lines`, `version_bytes`); a key left out keeps its default."""
        given = self.cfg.get("limits") or {}
        return gates.Limits(**{k: int(given[k]) for k in gates.Limits._fields if k in given})

    # ------------------------------------------------------------------------------------ decision points
    def select_parent(self, round_number: int) -> dict | None:
        """SEL-1 to SEL-6 and the S-snapshot of the parent chosen (CLS-5); None for SEL-6."""
        metas = [m for m in self.archive.all() if m["status"] != "in_progress"]
        gate_cfg = self.cfg["gates"]
        chosen = selection.select_parent(metas, {m["id"]: self.archive.attempts(m["id"]) for m in metas},
                                         tasks_of(self.archive), min_attempts=min_attempts(self.archive),
                                         stall_children=gate_cfg["stall_children"],
                                         stall_window_tasks=gate_cfg["stall_window_tasks"],
                                         own_full=own_full_score(self.archive),
                                         flaky_targets=flaky_targets(self.archive))
        if chosen.parent is None:
            return None
        return {"parent": chosen.parent, "selection": chosen.record(),
                "s_snapshot": selection.snapshot(version_classes(self.archive, chosen.parent))}

    def stage0(self, cid: str, inputs) -> dict:
        """G0.1 to G0.9 on one try (`inputs` is `evolve.Stage0Context`; `inputs.gate` is the host's stage 0 check of
        the child: the validators, and the scripted team run unless `stage0.smoke` is off). The diff guard's own records
        (`inputs.guard`, E4's `workspace.diff_guard`: G0.2 and G0.4 findings that the changed paths alone do not
        show) join the gate's findings in G0 order, with the same repair and rejection rule."""
        meta = self.archive.get(cid)
        result = gates.stage0(gates.Stage0Inputs(
            try_number=inputs.try_number, child_name=inputs.child_name, proposal=inputs.proposal, plan=inputs.plan,
            changed_paths=inputs.changed_paths, parent_files=read_version(inputs.parent_dir),
            child_files=read_version(inputs.child_dir), parent_sha256=inputs.parent_sha256,
            child_sha256=inputs.child_sha256,
            gate=gates.GateRun(inputs.gate.exit_code, inputs.gate.timed_out, inputs.gate.records),
            corpus=self.corpus(), classes=self.s_classes(cid), evolve_tasks=tasks_of(self.archive),
            parent_traces=self.parent_traces(meta["parent"]), limits=self.limits(),
            editable=gates.editable((self.cfg.get("surface") or {}).get("arm")),
            archived_sha256=archived_sha256(self.archive, cid), flaky_targets=flaky_targets(self.archive)))
        findings, repair, outcome = result.findings, result.repair, result.outcome
        guard = [gates.Finding(r["step"], r["code"], r["message"], file=r.get("file"), line=r.get("line"),
                               key=r.get("key")) for r in getattr(inputs, "guard", ())]
        if guard and outcome != "rejected:no_change":  # G0.3 ends the try at once (no repair, nothing else)
            findings = gates.first_in_g0_order([*findings, *guard])
            rejected = inputs.try_number >= 2
            repair, outcome = not rejected, f"rejected:{findings[0].code}" if rejected else None
        return {"findings": [_finding(f) for f in findings], "size": result.size, "repair": repair,
                "outcome": outcome}

    def canary_plan(self, cid: str) -> dict:
        """PRES-1 and G1.1: `meta.canary` without `form` and `activation`."""
        meta, treatment = self.archive.get(cid), self.plan(cid)["treatment_tasks"]
        rates = selection.rates(self.archive.attempts(meta["parent"]), tasks_of(self.archive),
                                own_full_score(self.archive))
        task, fallback = selection.pick_preservation(meta["s_snapshot"]["always"], self.cfg["run"]["seed"], cid,
                                                     rates, treatment)
        return {"preservation_task": task, "preservation_fallback": fallback,
                "tasks": gates.canary_tasks(treatment, task)}

    def canary(self, cid: str) -> dict:
        """G1.2 to G1.5 on the canary call's trials."""
        result = gates.canary_gate(self.trials(cid, cid, "canary-1", ran=True), self.plan(cid))
        return {"outcome": result.outcome, "findings": [_finding(f) for f in result.findings],
                "activation": result.activation, "form": result.form}

    def pick_sentinels(self, cid: str) -> tuple[list[str], list[str], int]:
        """SENT-1 to SENT-3: (treatment sentinels, always sentinels, the parent's new cursor)."""
        meta, gate_cfg = self.archive.get(cid), self.cfg["gates"]
        order = selection.sentinel_order(tasks_of(self.archive), self.cfg["run"]["seed"])
        cursor = self.archive.state()["sentinel_cursor"].get(meta["parent"], 0)
        treatment = self.plan(cid)["treatment_tasks"][:gate_cfg["sentinels_treatment"]]
        return selection.pick_sentinels(order, meta["s_snapshot"]["always"], treatment, cursor,
                                        n_always=gate_cfg["sentinels_always"])

    def full(self, cid: str) -> dict:
        """G2.3 to G2.6: `{outcome, sentinel}`. The sentinel record's `drift_rerun` is false until the re-run of
        G2.7 is collected. The trigger (G2.6) is evaluated only when G2.3 to G2.5 did not end the round
        (orchestrator decision, 03 read literally): after an early end it is null and no hold is set."""
        meta, gate_cfg, start = self.archive.get(cid), self.cfg["gates"], self.archive.state()["full_start"]
        sentinels = self.trials(meta["parent"], cid, "sentinel-1")
        record = gates.sentinel_record(self.archive.attempts(meta["parent"]), cid, start["sentinel_treatment"],
                                       start["sentinel_always"], call_broken=sentinels is None or sentinels.broken,
                                       drift_flips=gate_cfg["drift_flips"],
                                       drift_rate_trials=gate_cfg["drift_rate_trials"],
                                       drift_rate_min=gate_cfg["drift_rate_min"])
        outcome = gates.full_pass_outcome(self.full_trials(cid, ran=True),
                                          self.plan(cid)["treatment_tasks"],
                                          abort_after_invalid=self.cfg["eval"]["abort_after_invalid"]
                                          * explore_settings.of_meta(meta)["full_attempts"])
        if outcome is not None:  # 03 literally: G2.6 is reached only when G2.3 to G2.5 did not end the round; the
            record = {**record, "trigger": None}  # round's flips still enter the cumulative window
        return {"outcome": outcome, "sentinel": {**record, "drift_rerun": False}}

    def parent_rerun(self, cid: str) -> str | None:
        """G2.7: `void:parent_rerun_infra` when the re-run was infra-broken or stopped, else None."""
        return "void:parent_rerun_infra" if self._rerun_broken(cid, self.archive.get(cid)["parent"], True) else None

    def _rerun_broken(self, cid: str, parent: str, ran: bool) -> bool:
        rerun = self.trials(parent, cid, "parent_rerun-1", ran=ran)
        return rerun is not None and (rerun.broken or rerun.stopped)

    def _pairing(self, cid: str):
        """G2.8 on the D-snapshot (the parent's attempts now, after stage 2 and any re-run) and SC-3's mean."""
        parent = self.archive.get(cid)["parent"]
        pairing = gates.pair(self.full_trials(cid, ran=True), version_classes(self.archive, parent),
                             self.plan(cid), flaky_targets=flaky_targets(self.archive))
        return pairing, selection.parent_mean(self.archive.attempts(parent), pairing.scored,
                                              own_full_score(self.archive))

    def confirm_record(self, cid: str) -> dict:
        """G3.1, G3.2: `meta.confirm` on the D-snapshot, written before the confirmation call."""
        pairing, mean = self._pairing(cid)
        failed, _ = gates.stage2_conditions(pairing, mean)
        return gates.confirm_record(pairing, failed)

    def confirm_retry(self, cid: str) -> list[str]:
        """G3.3: the tasks still unscored after the confirmation call; none when the call itself was
        infra-broken (G3.2 voids the round)."""
        first = self.trials(cid, cid, "confirm-1", ran=True)
        return [] if first.broken else gates.retry_tasks(first, self.archive.get(cid)["confirm"]["tasks"])

    def inputs_record(self, cid: str) -> dict:
        """`host/<id>/decision-inputs.json`, recorded at the first decision and read back after it: `attempts`, the
        attempts of the parent and its ancestors that `decide` reads (task -> highest attempt number per lineage
        member), and in an explore run `own_full_score: true` (its scoring rule, so `readjudicate` decides again by
        the rule the decision was made under; a record without it was made under SC-1 as written)."""
        recorded = self.archive.decision_inputs(cid)
        if recorded is not None:
            return recorded
        parent = self.archive.get(cid)["parent"]
        cut = {}
        for member in self.archive.lineage(parent):
            for a in self.archive.attempts(member):
                cut.setdefault(member, {})[a["task"]] = max(cut.get(member, {}).get(a["task"], 0), a["attempt"])
        record = {"attempts": cut, **({"own_full_score": True} if own_full_score(self.archive) else {})}
        self.archive.write_decision_inputs(cid, record)
        return record

    def cut(self, cid: str) -> dict:
        """The attempts of the parent and its ancestors that `decide` reads (`inputs_record`)."""
        return self.inputs_record(cid)["attempts"]

    def decide(self, cid: str, host_void: tuple[str, str] | None = None) -> dict:
        """ACC-1 to ACC-4 and every early end (`02` section 5.5, without `decided_at`), on the D-snapshot."""
        meta, record = self.archive.get(cid), self.inputs_record(cid)
        cut, settings = record["attempts"], explore_settings.of_meta(meta)
        parent = meta["parent"]
        records = _read_records(self.archive.candidates_dir / cid / "stage0" / "check-result.json")
        confirm = meta["confirm"] or {}
        no_confirm = not (meta.get("round_shape") or {}).get("confirm", True)  # explore at N >= 2 (evolve.round_shape)
        return gates.decide(gates.DecisionInputs(
            id=cid, parent=parent, tasks=tasks_of(self.archive),
            parent_attempts=attempts(self.archive, parent, cut),
            ancestor_attempts=[a for anc in self.archive.lineage(parent)[1:] for a in attempts(self.archive, anc, cut)],
            plan=self.plan(cid), host_void=host_void,
            stage0=[gates.Finding(r["step"], r["code"], r["message"], r.get("file"), r.get("line"), r.get("key"))
                    for r in records if STAGE0_STEP.fullmatch(str(r.get("step")))],
            canary=self.trials(cid, cid, "canary-1", ran=meta["canary"] is not None),
            full=self.full_trials(cid, ran=meta["sentinel"] is not None),
            sentinel=meta["sentinel"],
            parent_rerun_broken=self._rerun_broken(cid, parent, bool((meta["sentinel"] or {}).get("drift_rerun"))),
            confirm=None if confirm.get("skipped", True) else self.trials(cid, cid, "confirm-1", ran=True),
            confirm_retry=self.trials(cid, cid, "confirm-2"),
            min_attempts=min_attempts(self.archive), abort_after_invalid=self.cfg["eval"]["abort_after_invalid"],
            own_full_score=bool(record.get("own_full_score")), full_attempts=settings["full_attempts"],
            canary_skipped=not settings["canary"], confirm_skipped=no_confirm,
            flaky_targets=flaky_targets(self.archive)))

    def score(self, cid: str) -> str:
        """SC-2 as `status` prints it, `*` when provisional."""
        score = version_score(self.archive, cid)
        return "-" if score is None else shown(score.value) + ("*" if score.provisional else "")


STAGE0_STEP = re.compile(r"G0\.[1-9]")


def _finding(f: gates.Finding) -> dict:
    return {"id": f.id, "code": f.code, "message": f.message, "file": f.file, "line": f.line, "key": f.key}


def _read_records(path: Path) -> list[dict]:
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return records if isinstance(records, list) else []
