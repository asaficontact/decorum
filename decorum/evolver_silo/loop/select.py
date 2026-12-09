"""Task classes, scores, parent selection and the seeded picks (`03` sections 1, 2, 4 and 5; `02` section 3).

Pure: the same inputs give the same outputs; no clock, no file, no random source. Attempts are `attempt.json`
contents (`02` section 5.6) as plain dicts, of which only `task`, `stage`, `for_candidate`, `sentinel_kind`,
`pass` and `scored` are read. Metas are `meta.json` contents (`02` section 5.3), of which only `id`, `parent`,
`status` and `outcome` are read. Scores are exact fractions.

Import as `from loop import select as selection` (`loop/__init__.py`).
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Mapping, Sequence

ALWAYS, NEVER, FLAKY, UNKNOWN = "always", "never", "flaky", "unknown"
SNAPSHOT_KEYS = (NEVER, ALWAYS, FLAKY, UNKNOWN)  # key order of meta.s_snapshot and decision.parent
BASE = "c000"

# `03` section 9 on the Silo-Bench surface (docs/PRDs/evolver-silo/PLAN.md section 4): the `rejected:` codes a
# round can raise at stage 0, in G0 order (no_change first: it ends the round at once; duplicate_version next: the
# child is byte-identical to an earlier candidate of the run, which the repair turn must change). G0.5 is the size of
# rulebook.py and wiring.json (too_many_lines, version_too_large); G0.6 the version's files and manifest
# (version_invalid) and the host's stage 0 check: Silo-Bench's validators (rulebook_invalid, wiring_invalid) and the
# scripted team run (smoke_failed, smoke_timeout); no check.sh. A child rejected with one of these never counts
# toward a stall (P12).
STAGE0_CODES = (
    "no_change", "duplicate_version", "missing_output", "outside_child", "forbidden_file", "too_many_lines",
    "version_too_large",
    "version_invalid", "rulebook_invalid", "wiring_invalid", "smoke_failed", "smoke_timeout", "leak_task_id",
    "leak_repo_name", "leak_task_text", "check_plan_invalid", "proposal_incomplete",
)

Attempt = Mapping[str, object]
Meta = Mapping[str, object]


# ------------------------------------------------------------------------------------------ classes (CLS-1 to 6)


def passed(attempt: Attempt) -> bool:
    """A scored pass (CLS-1): `rule_invalid` is scored and failed; `infra_invalid` is not scored."""
    return bool(attempt["scored"]) and attempt["pass"] is True


def tally(attempts: Iterable[Attempt]) -> dict[str, tuple[int, int]]:
    """Task -> (scored attempts k, passes s) over every scored attempt, at any stage (CLS-1)."""
    out: dict[str, tuple[int, int]] = {}
    for a in attempts:
        if a["scored"]:
            k, s = out.get(a["task"], (0, 0))
            out[a["task"]] = (k + 1, s + passed(a))
    return out


def classes(attempts: Iterable[Attempt], ancestor_attempts: Iterable[Attempt], tasks: Iterable[str], *,
            min_attempts: int = 2) -> dict[str, str]:
    """CLS-2 with "never" pooled over the lineage (CLS-6).

    `attempts` are the version's own, `ancestor_attempts` those of all its ancestors back to `c000` (empty for
    `c000`). `always` uses the own attempts only; `never` needs `min_attempts` scored attempts of the version
    and its ancestors together, none passed. A task that is neither is `flaky` once the version has
    `min_attempts` of its own, else `unknown`.
    """
    own, anc = tally(attempts), tally(ancestor_attempts)
    out = {}
    for t in tasks:
        k, s = own.get(t, (0, 0))
        ak, a_s = anc.get(t, (0, 0))
        if k >= min_attempts and s == k:
            out[t] = ALWAYS
        elif s == 0 and a_s == 0 and k + ak >= min_attempts:
            out[t] = NEVER
        elif k >= min_attempts:
            out[t] = FLAKY
        else:
            out[t] = UNKNOWN
    return out


def targets(task_classes: Mapping[str, str], *, flaky: bool = False) -> list[str]:
    """The tasks a version can still be improved on, never-passed first (each part sorted): its `never` tasks, and
    with `flaky` (`gates.flaky_targets`, explore runs; owner decision 2026-12-07) its `flaky` ones too. A version
    with none is exhausted (SEL-4); the treatment tasks of a child are targets of its parent (CP-2, CP-3)."""
    never = sorted(t for t, c in task_classes.items() if c == NEVER)
    return never + (sorted(t for t, c in task_classes.items() if c == FLAKY) if flaky else [])


def snapshot(task_classes: Mapping[str, str]) -> dict[str, list[str]]:
    """The `{ never[], always[], flaky[], unknown[] }` record of a class map (CLS-5), each list sorted."""
    return {c: sorted(t for t, v in task_classes.items() if v == c) for c in SNAPSHOT_KEYS}


# ------------------------------------------------------------------------------------------- scores (SC-1 to 3)


def is_score_attempt(attempt: Attempt, own_full: bool = False) -> bool:
    """SC-1: a noise or fresh pass, or a drift re-run of the version as a parent (stage `full` with
    `for_candidate` set). The candidate's own stage 2 pass (`for_candidate` null) is evidence, never score; except
    with `own_full` (explore runs, owner decision: they have no fresh pass), where the candidate's own full-pass
    attempts are its score."""
    return attempt["stage"] in ("noise", "fresh") or (attempt["stage"] == "full"
                                                      and (own_full or bool(attempt["for_candidate"])))


def _is_selecting_trial(attempt: Attempt) -> bool:
    return attempt["stage"] == "full" and not attempt["for_candidate"]


def _rate(on_task: Sequence[Attempt], own_full: bool = False) -> tuple[Fraction, bool]:
    """(r_v(t), provisional) for one task's attempts (SC-1, SC-2 "scored on what it has")."""
    score_attempts = [a for a in on_task if is_score_attempt(a, own_full) and a["scored"]]
    if score_attempts:
        return Fraction(sum(map(passed, score_attempts)), len(score_attempts)), False
    selecting = [a for a in on_task if _is_selecting_trial(a) and a["scored"]]
    return Fraction(int(any(map(passed, selecting)))), True


def _by_task(attempts: Iterable[Attempt]) -> dict[str, list[Attempt]]:
    out: dict[str, list[Attempt]] = defaultdict(list)
    for a in attempts:
        out[a["task"]].append(a)
    return out


def rates(attempts: Iterable[Attempt], tasks: Iterable[str], own_full: bool = False) -> dict[str, Fraction]:
    """r_v(t) for every task (SC-1); 0 for a task with no scored score attempt and no scored stage 2 trial.
    `own_full`: the version's own full-pass attempts are score attempts (explore runs, `is_score_attempt`)."""
    by_task = _by_task(attempts)
    return {t: _rate(by_task.get(t, []), own_full)[0] for t in tasks}


def score(attempts: Iterable[Attempt], tasks: Iterable[str], own_full: bool = False) -> Fraction:
    """SC-2: the sum of r_v(t) over the EVOLVE tasks."""
    return sum(rates(attempts, tasks, own_full).values(), Fraction(0))


def provisional(attempts: Iterable[Attempt], tasks: Iterable[str], own_full: bool = False) -> bool:
    """SC-2: true when some task has no scored score attempt, so its rate falls back (the mark `*`)."""
    by_task = _by_task(attempts)
    return any(_rate(by_task.get(t, []), own_full)[1] for t in tasks)


def parent_mean(attempts: Iterable[Attempt], scored_tasks: Iterable[str], own_full: bool = False) -> Fraction:
    """SC-3: mean_p(S), the sum of r_p(t) over the tasks S scored in the candidate's full pass."""
    return score(attempts, scored_tasks, own_full)


def score_passes(attempts: Iterable[Attempt], own_full: bool = False) -> int:
    """The number of score passes behind a score: a pass holds one attempt of every task, so it is the largest
    number of score attempts (scored or not) on any one task (with `own_full` and a full pass of N attempts per
    task, those N count as N)."""
    counts = _by_task(a for a in attempts if is_score_attempt(a, own_full))
    return max((len(v) for v in counts.values()), default=0)


# --------------------------------------------------------------------------------- parent selection (SEL-1 to 6)


@dataclass(frozen=True)
class Selection:
    parent: str | None
    top: str | None
    stalled: list[str]
    exhausted: list[str]
    reason: str  # top | top_stalled | all_stalled | top_exhausted | no_never_tasks (stop.reason, SEL-6)

    def record(self) -> dict:
        """`meta.selection`."""
        return {"top": self.top, "stalled": self.stalled, "exhausted": self.exhausted, "reason": self.reason}


def id_number(cid: str) -> int:
    return int(cid[1:])


def lineage(cid: str, metas_by_id: Mapping[str, Meta]) -> list[str]:
    """The ancestors of `cid`, parent first, back to `c000`."""
    out = []
    parent = metas_by_id[cid]["parent"]
    while parent:
        out.append(parent)
        parent = metas_by_id[parent]["parent"]
    return out


def lineage_attempts(cid: str, metas_by_id: Mapping[str, Meta],
                     attempts_by_id: Mapping[str, Sequence[Attempt]]) -> list[Attempt]:
    """All attempts of every ancestor of `cid` (the second argument of `classes`)."""
    return [a for anc in lineage(cid, metas_by_id) for a in attempts_by_id.get(anc, ())]


def _rejected_at_stage1_or_later(meta: Meta) -> bool:
    outcome = str(meta["outcome"] or "")
    return outcome.startswith("rejected:") and outcome.split(":", 1)[1] not in STAGE0_CODES


def select_parent(metas: Sequence[Meta], attempts_by_id: Mapping[str, Sequence[Attempt]], tasks: Sequence[str],
                  *, min_attempts: int = 2, stall_children: int = 2,
                  stall_window_tasks: float = 1.0, own_full: bool = False, flaky_targets: bool = False) -> Selection:
    """SEL-1 to SEL-6 over the archive's metas; `attempts_by_id` maps each id to all its attempts. `own_full`: the
    scores count each version's own full pass (explore runs, `is_score_attempt`). `flaky_targets`: a version with a
    flaky task left is not exhausted (SEL-4 over `targets`)."""
    by_id = {m["id"]: m for m in metas}
    pool = [cid for cid, m in by_id.items() if cid == BASE or m["status"] == "flagged"]           # SEL-1
    children: dict[str, list[Meta]] = defaultdict(list)
    for m in metas:
        if m["parent"] and m["status"] in ("rejected", "flagged"):
            children[m["parent"]].append(m)
    scores = {v: score(attempts_by_id.get(v, ()), tasks, own_full) for v in pool}
    order = sorted(pool, key=lambda v: (-scores[v], len(children[v]), id_number(v)))                  # SEL-2

    def stalled(v: str) -> bool:                                                                     # SEL-3
        judged = sorted((m for m in children[v] if m["status"] == "flagged" or _rejected_at_stage1_or_later(m)),
                        key=lambda m: id_number(m["id"]))
        return len(judged) >= stall_children and all(m["status"] == "rejected" for m in judged[-stall_children:])

    def exhausted(v: str) -> bool:                                                                   # SEL-4
        own = attempts_by_id.get(v, ())
        return not targets(classes(own, lineage_attempts(v, by_id, attempts_by_id), tasks, min_attempts=min_attempts),
                           flaky=flaky_targets)

    is_stalled = {v: stalled(v) for v in order}
    is_exhausted = {v: exhausted(v) for v in order}

    def chosen(parent: str | None, reason: str) -> Selection:
        """The record names the stalled and exhausted versions passed over: those ranked above the parent."""
        above = order[:order.index(parent)] if parent else order
        return Selection(parent, order[0] if order else None, [v for v in above if is_stalled[v]],
                         [v for v in above if is_exhausted[v]], reason)

    if not order:
        return chosen(None, "no_never_tasks")
    top, rest = order[0], order[1:]
    window = Fraction(str(stall_window_tasks))
    if not is_stalled[top] and not is_exhausted[top]:                                                # SEL-5
        return chosen(top, "top")
    for v in rest:
        if scores[v] >= scores[top] - window and not is_stalled[v] and not is_exhausted[v]:
            return chosen(v, "top_stalled")
    if not is_exhausted[top]:
        return chosen(top, "all_stalled")
    for v in rest:
        if not is_exhausted[v]:
            return chosen(v, "top_exhausted")
    return chosen(None, "no_never_tasks")                                                            # SEL-6


# --------------------------------------------------------------------------------- seeded picks (PRES-1, SENT-*)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pick_preservation(always: Iterable[str], seed: int | str, child: str, rates_by_task: Mapping[str, Fraction],
                      treatment: Iterable[str] = ()) -> tuple[str, bool]:
    """PRES-1: (task, preservation_fallback). With no always task the fallback of `03` section 10 takes the
    task with the highest r_p, ties to the lowest id; `rates_by_task` holds r_p of every EVOLVE task. Like an
    always task, the fallback is never a treatment task, so the canary holds no task twice."""
    pool = sorted(always)
    if not pool:
        candidates = [t for t in rates_by_task if t not in set(treatment)]
        return min(candidates, key=lambda t: (-rates_by_task[t], t)), True
    return pool[int(_sha256_hex(f"{seed}:{child}:preservation"), 16) % len(pool)], False


def sentinel_order(tasks: Iterable[str], seed: int | str) -> list[str]:
    """SENT-1: the EVOLVE tasks sorted by sha256("<seed>:sentinel:<task>"); fixed once for the run."""
    return sorted(tasks, key=lambda t: (_sha256_hex(f"{seed}:sentinel:{t}"), t))


def pick_sentinels(order: Sequence[str], always: Iterable[str], treatment: Sequence[str], cursor: int,
                   n_always: int = 3) -> tuple[list[str], list[str], int]:
    """SENT-2 and SENT-3: (treatment sentinels, always sentinels, new cursor).

    From `cursor` walk the fixed order forward, wrapping, and take the first `min(n_always, len(always))` tasks
    that are always-passed; the new cursor is the position after the last one taken (unchanged if none)."""
    pool = set(always)
    picked: list[str] = []
    after = cursor
    for step in range(len(order)):
        if len(picked) == min(n_always, len(pool)):
            break
        pos = (cursor + step) % len(order)
        if order[pos] in pool:
            picked.append(order[pos])
            after = pos + 1
    return list(treatment), picked, after % len(order) if order else 0
