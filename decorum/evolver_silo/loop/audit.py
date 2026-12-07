"""`evolve.py audit --run <id>`: the audit of the archive and the ledger after a run (06 WE8.4; 07 Q-E8-4; 02 EA-8,
EA-18 to EA-20, EA-25).

Read-only. Checks, each reported as pass or FAIL:

- `readjudicate` (EA-8) reports no difference for any candidate with a parent;
- the rows of `history.md` are exactly the attempt files (`candidates/*/tasks/*/attempt-N/attempt.json`);
- `spend.json`: its totals are the sums of its entries; each evaluate entry equals the costs of the trials of the
  `results.json` it names (EA-24: a trial without a cost, on a backend other than faux, at the fallback); each
  proposer or repair entry equals the `cost_usd` of its `result-N.json`; every `results.json` the run owns (under
  `host/` and under `finalists/`, the VALIDATION and TEST calls) has its entry; an explore run's finalists
  (`select-and-test.sh`) keep their own ledger, `finalists/finalists.json` `spend`, checked the same way;
- no ESTIMATED entry of 0 dollars unless the run's backend is `fake` or `faux` (EA-25). An entry of 0 dollars that
  comes from the trials' own `results.json` passes: a team on a model server of your own costs nothing;
- the share of the spend that is estimated (stated, not judged);
- the layout check of Q-E3-1;
- `host/fingerprints.jsonl` has one line per `evaluate.sh` call of `evolve.log`, and every returned model change
  has a hold `model_changed` (set or released);
- git: nothing committed during the rounds and one commit per promotion, checked on the tree's `evolver/main` when
  it has that branch; otherwise listed as a MANUAL CHECK for the operator (not judged);
- promotion: which flagged versions were promoted, and which not (listed).

Exit 0 when every check passes, 1 otherwise; 2 for a run that does not exist.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from loop import digest
from loop.archive import ROUND_BUCKETS, Archive, money, read_json, trial_cost
from loop.backend import models_changed

SESSION_BUCKETS = ("proposer", "repair")
_ROW = re.compile(r"^\|(.*)\|\s*$")


def _check(name: str, ok: bool, detail: str = "") -> dict:
    return {"check": name, "pass": bool(ok), "detail": detail}


# ---------------------------------------------------------------------------------------------- readjudicate
def readjudicate(archive: Archive, tree: Path, cid: str) -> list[str] | None:
    """EA-8 as `evolve.py readjudicate` does it: the differences between the stored `decision.json` and a decision
    made again from disk; None for a candidate with nothing to adjudicate (no decision, or no parent)."""
    from loop import decisions

    if not (archive.candidates_dir / cid / "meta.json").exists():
        return None
    stored = archive.decision(cid)
    if stored is None or archive.get(cid)["parent"] is None:
        return None
    reason = stored["outcome"].split(":", 1)[1] if stored["outcome"].startswith("void:") else None
    host_void = (reason, stored["stage"]) if reason in decisions.HOST_VOIDS else None
    again = decisions.GateDecisions(archive, tree).decide(cid, host_void)
    skip = {"schema_version", "decided_at", "id"}
    return [f"{key}: stored {json.dumps(stored.get(key))}, now {json.dumps(again.get(key))}"
            for key in sorted((set(stored) | set(again)) - skip) if stored.get(key) != again.get(key)]


# ------------------------------------------------------------------------------------------------- history
def history_rows(run_dir: Path) -> Counter:
    """(candidate, task, attempt) of each data row of `history.md`."""
    path = Path(run_dir) / "history.md"
    rows: Counter = Counter()
    if not path.is_file():
        return rows
    lines = [m.group(1) for m in map(_ROW.match, path.read_text(encoding="utf-8").splitlines()) if m]
    for line in lines[2:]:  # header and separator
        cells = [c.strip() for c in line.split("|")]
        if len(cells) >= 5:
            rows[(cells[0], cells[3], cells[4])] += 1
    return rows


def attempt_files(run_dir: Path) -> Counter:
    found: Counter = Counter()
    for path in Path(run_dir).glob("candidates/*/tasks/*/attempt-*/attempt.json"):
        data = read_json(path)
        found[(data["candidate"], data["task"], str(data["attempt"]))] += 1
    return found


# -------------------------------------------------------------------------------------------------- ledger
def _trials(results: object) -> list[dict] | None:
    attempts = results.get("attempts") if isinstance(results, dict) else None
    if not isinstance(attempts, list):
        return None
    return [t for e in attempts if isinstance(e, dict) for t in e.get("trials") or [] if isinstance(t, dict)]


def ledger_problems(run_dir: Path) -> list[str]:
    """Every way `spend.json` departs from the calls and sessions it names (EA-18 to EA-20, EA-24, EA-25)."""
    run_dir = Path(run_dir)
    archive = Archive(run_dir)
    cfg, spend = archive.config(), archive.spend()
    fallback = cfg["eval"]["fallback_trial_cost_usd"]
    entries = spend["entries"]
    problems = []
    if money(sum(e["usd"] for e in entries)) != money(spend["total_usd"]):
        problems.append(f"total_usd {spend['total_usd']} is not the sum of the entries")
    by_bucket: dict[str, float] = {}
    for e in entries:
        by_bucket[e["bucket"]] = money(by_bucket.get(e["bucket"], 0.0) + e["usd"])
    if by_bucket != {k: money(v) for k, v in spend["by_bucket"].items()}:
        problems.append("by_bucket is not the sum of the entries per bucket")
    refs = set()
    for e in entries:
        ref = run_dir / e["ref"]
        refs.add(ref.resolve())
        if e["usd"] == 0 and e["source"] != "results":  # recorded costs may be 0 (a free model); an estimate never
            problems.append(f"{e['id']}: an estimated entry of $0 on backend {cfg['backend']} (EA-25)")
        if e["bucket"] in SESSION_BUCKETS:
            turn = 1 if e["bucket"] == "proposer" else 2
            result = ref.parent / f"result-{turn}.json"
            if result.is_file() and money(read_json(result)["cost_usd"]) != money(e["usd"]):
                problems.append(f"{e['id']}: ${e['usd']} but {result.relative_to(run_dir)} records "
                                f"${read_json(result)['cost_usd']}")
            continue
        if not ref.is_file():
            problems.append(f"{e['id']}: {e['ref']} does not exist")
            continue
        try:
            results = json.loads(ref.read_text(encoding="utf-8"))
        except ValueError:
            continue  # an unreadable results.json is charged its planned trials at the fallback (EA-25)
        trials = _trials(results)
        if trials is None:
            continue
        label = results.get("backend")
        costs = [trial_cost({"cost_usd": t["cost_usd"] if isinstance(t.get("cost_usd"), (int, float))
                             and not isinstance(t.get("cost_usd"), bool) else None}, label, fallback)
                 for t in trials]
        usd = money(sum(c for c, _ in costs))
        if usd != money(e["usd"]) or len(trials) != e["trials"]:
            problems.append(f"{e['id']}: ${e['usd']} for {e['trials']} trials, but {e['ref']} shows ${usd} for "
                            f"{len(trials)} trials")
    explore = cfg["run"]["kind"] == "explore"
    for results in sorted(run_dir.rglob("results.json")):  # host/ and finalists/ (validation, test)
        if "jobs" in results.relative_to(run_dir).parts:
            continue  # a trial's own files inside a job folder, not a call's results
        if explore and results.relative_to(run_dir).parts[0] == "finalists":
            continue  # an explore run's finalists keep their own ledger (finalists/finalists.json), checked below
        if results.resolve() not in refs:
            problems.append(f"{results.relative_to(run_dir)} has no ledger entry: its cost is not recorded")
    if explore:
        from loop import explore_finalists
        problems += explore_finalists.ledger_problems(run_dir)
    return problems


def estimated_share(run_dir: Path) -> tuple[float, float]:
    """The estimated dollars of the ledger (whole estimated entries plus the estimated trials of the others at the
    fallback) and their share of the total."""
    archive = Archive(run_dir)
    spend, fallback = archive.spend(), archive.config()["eval"]["fallback_trial_cost_usd"]
    estimated = sum(e["usd"] if e["source"] == "estimate" else e["estimated_trials"] * fallback
                    for e in spend["entries"])
    total = spend["total_usd"]
    return money(estimated), (estimated / total if total else 0.0)


# ---------------------------------------------------------------------------------------------- fingerprints
def fingerprint_problems(run_dir: Path) -> list[str]:
    run_dir = Path(run_dir)
    log = run_dir / "host" / "evolve.log"
    events = [json.loads(line) for line in log.read_text().splitlines() if line.strip()] if log.exists() else []
    calls = [e for e in events if e.get("event") == "call" and e.get("out")]
    path = run_dir / "host" / "fingerprints.jsonl"
    prints = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    problems = []
    if Counter(e["out"] for e in calls) != Counter(p["out"] for p in prints):
        problems.append(f"{len(prints)} fingerprint lines for {len(calls)} evaluate.sh calls in evolve.log")
    st = read_json(run_dir / "state.json")
    holds = [h for h in st["holds_released"] + ([st["hold"]] if st["hold"] else []) if h["reason"] == "model_changed"]
    baseline = st.get("models_baseline") or []
    # the run's one model-change rule (backend.models_changed): ids outside the baseline or outside what the call
    # requested are a change; a subset of both (a member that never spoke) is not
    changes = [p["out"] for p in prints if p.get("model_changed")
               or models_changed(p.get("models_returned"), baseline, p.get("models_requested"))]
    if changes and not holds:
        problems.append(f"returned model ids changed ({', '.join(changes[:3])}) and no model_changed hold was set")
    return problems


def git_problems(run_dir: Path, tree: Path) -> tuple[list[str] | None, str]:
    """EA-33 to EA-35 (`02` section 10): the loop commits nothing, and each promotion is one commit. Checked on the
    tree's branch `evolver/main` when the tree is a git repository that has it: no commit between the run's
    `created_at` and its stop other than a promotion's, and each promoted candidate's `promotion.commit` exists,
    once. Returns (problems, how it was checked); problems is None when it cannot be checked mechanically."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True)

    if git("rev-parse", "--verify", "--quiet", "refs/heads/evolver/main").returncode != 0:
        return None, ("manual: the tree has no branch evolver/main; check that nothing was committed during the "
                      "rounds and that each promotion is one commit")
    st = read_json(run_dir / "state.json")
    start = st["created_at"]
    stop = (st.get("stop") or {}).get("at")
    promotions = {m["id"]: m["promotion"]["commit"] for m in Archive(run_dir).all()
                  if (m.get("promotion") or {}).get("state") == "done"}
    allowed = set(promotions.values())
    window = ["log", "evolver/main", "--format=%H", f"--since={start}"] + ([f"--until={stop}"] if stop else [])
    problems = [f"commit {c[:12]} on evolver/main during the run (between {start} and {stop or 'now'}) is not a "
                "promotion" for c in git(*window).stdout.split() if c not in allowed]
    for cid, commit in sorted(promotions.items()):
        if not commit or git("cat-file", "-e", f"{commit}^{{commit}}").returncode != 0:
            problems.append(f"{cid}: its promotion commit {commit} is not in the tree")
    repeated = [c for c in allowed if list(promotions.values()).count(c) > 1]
    if repeated:
        problems.append(f"one commit records more than one promotion: {sorted(repeated)}")
    return problems, f"on evolver/main from {start} to {stop or 'now'}"


# --------------------------------------------------------------------------------------------------- audit
def audit(run_dir: Path, tree: Path) -> list[dict]:
    """The checks of Q-E8-4 on one run."""
    archive = Archive(run_dir)
    checks = []
    differ, adjudicated = [], 0
    for meta in archive.all():
        found = readjudicate(archive, tree, meta["id"])
        if found is None:
            continue
        adjudicated += 1
        if found:
            differ.append(f"{meta['id']}: {'; '.join(found)}")
    checks.append(_check(f"readjudicate: no difference for any of {adjudicated} candidates", not differ,
                         " | ".join(differ)))
    rows, files = history_rows(run_dir), attempt_files(run_dir)
    extra, missing = rows - files, files - rows
    checks.append(_check(f"history.md rows equal the attempt files ({sum(files.values())})", not extra and not missing,
                         f"rows without a file {sorted(extra)[:5]}; files without a row {sorted(missing)[:5]}"))
    ledger = ledger_problems(run_dir)
    checks.append(_check("spend.json equals the results.json costs plus the proposer entries; no estimated $0 "
                         "entry", not ledger, "; ".join(ledger[:10])))
    usd, share = estimated_share(run_dir)
    checks.append(_check("estimated share stated", True, f"${usd:.2f} estimated, {share:.0%} of the spend"))
    layout = digest.check_layout(run_dir)
    checks.append(_check("layout of 02 section 2.2 (Q-E3-1)", not layout, "; ".join(layout[:10])))
    prints = fingerprint_problems(run_dir)
    checks.append(_check("one fingerprint per call; one set of returned model ids, or a hold per change", not prints,
                         "; ".join(prints)))
    found, how = git_problems(run_dir, tree)
    name = "nothing committed during the rounds; one commit per promotion"
    if found is None:  # listed for the operator, not judged
        checks.append(_check(f"MANUAL CHECK: {name}", True, how))
    else:
        checks.append(_check(name, not found, "; ".join(found) or how))
    flagged = [m for m in archive.all() if m["status"] == "flagged" and m["id"] != "c000"]
    promoted = [m["id"] for m in flagged if m["promotion"]["state"] == "done"]
    checks.append(_check("promotion listed", True, f"promoted {promoted or 'none'}; not promoted "
                                                    f"{[m['id'] for m in flagged if m['id'] not in promoted] or 'none'}"))
    spent_rounds = archive.spent(ROUND_BUCKETS)
    checks.append(_check("spend within the caps", archive.spent() <= archive.state()["run_cap_usd"]
                         and spent_rounds <= archive.config()["budget"]["rounds_usd"] + 1e-9,
                         f"total ${archive.spent():.2f} of ${archive.state()['run_cap_usd']}; rounds "
                         f"${spent_rounds:.2f} of ${archive.config()['budget']['rounds_usd']}"))
    return checks


def cmd_audit(args: argparse.Namespace) -> int:
    """`evolve.py audit --run <id>` (Q-E8-4): prints the report; exit 0 all pass, 1 otherwise."""
    from loop import evolve

    try:
        archive = evolve._existing_archive(args.run)
    except evolve.Exit as e:
        print(f"evolve.py audit: {e.message}", file=sys.stderr)
        return e.code
    checks = audit(archive.run_dir, evolve._tree(archive.run_dir))
    print(f"audit of run {archive.run_dir.name}")
    for c in checks:
        print(f"  [{'pass' if c['pass'] else 'FAIL'}] {c['check']}" + (f": {c['detail']}" if c["detail"] else ""))
    ok = all(c["pass"] for c in checks)
    print("audit: " + ("every check passed" if ok else f"{sum(not c['pass'] for c in checks)} check(s) failed"))
    return 0 if ok else 1
