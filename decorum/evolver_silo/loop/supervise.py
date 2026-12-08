"""`loop/supervise.py`: `evolve-supervise.sh`, the overnight driver of an explore run.

    python decorum/evolver_silo/loop/supervise.py --run <dir> --rounds N [--stop-after-rejections K] [--max-resumes R]
        [any evolve-continue.sh flag: --budget-usd X, --full-attempts N, --no-canary, --canary, --skip-credit-check,
         --release-hold "<reason>", --retest cNNN]

It calls `explore.py continue --run <dir> --rounds 1` (each a fresh process, one at a time) until N more rounds have
ended (accepted, rejected or void all count). After each call it reads the run folder and decides:

- a crash (exit 1, a signal such as a kill, any other code) or a call that left the run mid-round without a stop or a
  hold: resume with the next call, up to R times in a row (a round that ends resets the count); one more and it stops;
- K rounds in a row ended without an accepted (flagged) child (counted from this supervisor's start): stop;
- a budget stop (exit 3), a refusal (exit 2: key or credits, Docker, isolation, the run lock), a stop of the run
  (no never-passed task left, a `STOP` file, the proposer unavailable), a `model_changed` hold or any other hold
  (exit 4): stop and print what to do;
- the hold `noise_health` (the base's health checks; owner decision: it does not stop the overnight run): released
  once with `--release-hold` (logged with its detail), then the run goes on.

With `--then-finalists`, once the rounds end (N rounds ended, or the K-rejections stop; not after a crash limit, a
refusal, a budget stop, a hold or another stop) it runs the run's finalists (`select-and-test.sh`,
`loop/explore_finalists.py`, in its own process) and logs it (`finalists` lines); `--skip-credit-check`,
`--validation-dataset` and `--test-dataset` are passed on.
The supervisor's exit code is then the finalists' when they fail.

Flags given once (`--release-hold`, `--retest`) go to the first call only; the settings flags (`--full-attempts`,
`--canary`, `--no-canary`) and `--skip-credit-check` go to every call; `--budget-usd X` goes to the calls while the
cap is below X. Each event is one timestamped line in `<run>/host/explore/supervisor.log`, printed the same. One
supervisor per run (`host/explore/supervisor.lock`), and no call starts while another process holds the run lock.
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parent))

import argparse
import fcntl
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from loop import evolve, explore
from loop.archive import Archive

EXPLORE_PY = Path(__file__).resolve().parent / "explore.py"
FINALISTS_PY = Path(__file__).resolve().parent / "explore_finalists.py"
FINALISTS_AFTER = ("rounds", "no_progress")  # how the supervisor ended: the finalists follow only these
DEFAULT_STOP_AFTER_REJECTIONS = 4
DEFAULT_MAX_RESUMES = 3
LOG_NAME = "supervisor.log"
LOCK_NAME = "supervisor.lock"
NOISE_HEALTH = "noise_health"


def run_continue(argv: list[str]) -> int:
    """One `explore.py continue` call in its own process (its output goes to this terminal); the exit code, negative
    for a signal. Tests may replace it."""
    return subprocess.run([sys.executable, str(EXPLORE_PY), "continue", *argv]).returncode


def run_finalists(argv: list[str]) -> int:
    """`explore_finalists.py` (`select-and-test.sh`) in its own process; its exit code. Tests may replace it."""
    return subprocess.run([sys.executable, str(FINALISTS_PY), *argv]).returncode


class Supervisor:
    def __init__(self, run_dir: Path, rounds: int, stop_after: int, max_resumes: int, flags: argparse.Namespace):
        self.run_dir, self.rounds, self.stop_after, self.max_resumes = run_dir, rounds, stop_after, max_resumes
        self.flags = flags
        self.ended_by: str | None = None  # "rounds", "no_progress" or None (any other stop)
        self.log_path = explore.explore_dir(run_dir) / LOG_NAME

    # ---------------------------------------------------------------------------------------------- reading
    def say(self, event: str, text: str) -> None:
        line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} {event}: {text}"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(f"supervisor {line}", flush=True)

    def ended(self) -> list[dict]:
        """The rounds that ended (a decision), in round order: `{id, round, outcome}`."""
        archive = Archive(self.run_dir)
        out = []
        for meta in archive.all():
            if meta["id"] == "c000" or not meta["round"]:
                continue
            decision = archive.decision(meta["id"])
            if decision is not None and meta["status"] != "in_progress":
                out.append({"id": meta["id"], "round": meta["round"], "outcome": decision["outcome"]})
        return sorted(out, key=lambda r: (r["round"], r["id"]))

    def state(self) -> dict:
        return Archive(self.run_dir).state()

    # ---------------------------------------------------------------------------------------------- calls
    def argv(self, first: bool, release: str | None) -> list[str]:
        f = self.flags
        argv = ["--run", str(self.run_dir), "--rounds", "1"]
        if f.full_attempts is not None:
            argv += ["--full-attempts", str(f.full_attempts)]
        if f.canary is True:
            argv.append("--canary")
        elif f.canary is False:
            argv.append("--no-canary")
        if f.skip_credit_check:
            argv.append("--skip-credit-check")
        if f.budget_usd is not None and float(self.state()["run_cap_usd"]) < f.budget_usd:
            argv += ["--budget-usd", str(f.budget_usd)]
        if first and f.retest:
            argv += ["--retest", f.retest]
        if release:
            argv += ["--release-hold", release]
        elif first and f.release_hold:
            argv += ["--release-hold", f.release_hold]
        return argv

    def what_to_do_for_hold(self, hold: dict) -> str:
        cont = explore.continue_command(self.run_dir)
        if hold["reason"] == "model_changed":
            return (f"the trial models returned other model ids than the run's first calls ({hold['detail']}): check "
                    f"the provider and the run's trials block, then {cont} --release-hold \"<reason>\" (or this "
                    "supervisor again with --release-hold)")
        return f"look at the run ({hold['detail']}), then clear it with {cont} --release-hold \"<reason>\""

    def then_finalists(self, code: int) -> int:
        """`--then-finalists`: after the rounds ended (N rounds or the K-rejections stop), the finalists; otherwise
        nothing (logged). Returns the supervisor's exit code: the finalists' when they fail, else `code`."""
        if self.ended_by not in FINALISTS_AFTER:
            self.say("finalists", f"not started: the supervisor stopped before the rounds ended (exit {code}); run "
                                  f"select-and-test.sh --run {self.run_dir} when the run is done")
            return code
        f = self.flags
        argv = ["--run", str(self.run_dir)] + (["--skip-credit-check"] if f.skip_credit_check else [])
        for flag, value in (("--validation-dataset", getattr(f, "validation_dataset", None)),
                            ("--test-dataset", getattr(f, "test_dataset", None))):
            argv += [flag, value] if value else []
        self.say("finalists", "select-and-test.sh " + " ".join(argv))
        fcode = run_finalists(argv)
        result = self.run_dir / "finalists" / "finalists.md"
        if fcode == evolve.OK:
            self.say("finalists", f"done (exit 0); {result}")
            return code
        self.say("finalists", f"stopped with exit {fcode} (1 a call broke: run it again; 2 refused; 3 budget: "
                              f"--budget-usd X); select-and-test.sh --run {self.run_dir} resumes it")
        return fcode

    def loop(self) -> int:
        start = self.ended()
        seen = {r["id"] for r in start}
        target = len(start) + self.rounds
        self.say("start", f"run {self.run_dir.name}: {self.rounds} more round(s) (until {target} ended; "
                          f"{len(start)} ended so far); stop after {self.stop_after} round(s) in a row without an "
                          f"accepted child; at most {self.max_resumes} resume(s) in a row")
        resumes, misses, first, released, release = 0, 0, True, False, None
        while True:
            ended = self.ended()
            if len(ended) >= target:
                self.say("done", f"{self.rounds} round(s) ended; report {self.run_dir / 'report' / 'summary.md'}")
                self.ended_by = "rounds"
                return evolve.OK
            if explore.lock_held(self.run_dir):
                self.say("stop", "another process holds the run lock (a round is running elsewhere): nothing was "
                                 "started; wait for it, then run the supervisor again")
                return evolve.ENV
            argv = self.argv(first, release)
            self.say("call", "explore.py continue " + " ".join(argv[2:]))
            code = run_continue(argv)
            first, release = False, None
            new = [r for r in self.ended() if r["id"] not in seen]
            for r in new:
                seen.add(r["id"])
                accepted = r["outcome"] == "flagged"
                misses = 0 if accepted else misses + 1
                self.say("round", f"round {r['round']} {r['id']} ended: {r['outcome']}"
                                  + ("" if accepted else f" ({misses} in a row without an accepted child)"))
            if new:
                resumes = 0
            st = self.state()
            if code == evolve.CAP or (st["stop"] and st["stop"]["reason"] == "budget"):
                self.say("stop", f"budget stop (exit {code}): the run's cap ${st['run_cap_usd']} cannot cover another "
                                 f"round; raise it with --budget-usd X (evolve-continue.sh or this supervisor)")
                return evolve.CAP
            if code == evolve.HOLD or st["hold"]:
                hold = st["hold"]
                if hold and hold["reason"] == NOISE_HEALTH and not released:
                    released, release = True, (f"evolve-supervise.sh: {NOISE_HEALTH} released automatically "
                                               f"(owner decision for explore runs): {hold['detail']}")
                    self.say("release", f"hold {NOISE_HEALTH} ({hold['detail']}): released with the next call; "
                                        "look at the base pass in report/summary.md")
                    continue
                if hold is None:
                    self.say("stop", f"exit {code} (paused by a hold that is no longer set): run the supervisor again")
                    return evolve.HOLD
                self.say("stop", f"hold {hold['reason']}: {self.what_to_do_for_hold(hold)}")
                return evolve.HOLD
            if code == evolve.ENV:
                self.say("stop", f"refused (exit 2): the call's message above says why (key or credits, Docker, the "
                                 "isolation level, the run lock, a damaged run folder); fix it, then run the "
                                 "supervisor again")
                return evolve.ENV
            if code == evolve.OK and st["stop"]:
                self.say("stop", f"the run stopped: {st['stop']['reason']}"
                                 + (" (remove the STOP file to go on)" if st["stop"]["reason"] == "stop_file" else ""))
                return evolve.OK
            if code == evolve.OK and (self.run_dir / "STOP").exists():
                self.say("stop", "STOP file: paused before a paid call; remove it and run the supervisor again")
                return evolve.OK
            if len(seen) < target and misses >= self.stop_after:
                self.say("stop", f"{misses} round(s) in a row ended without an accepted child "
                                 f"(--stop-after-rejections {self.stop_after})")
                self.ended_by = "no_progress"
                return evolve.OK
            if code == evolve.OK and new and st["current"] is None:
                continue
            # a crash, a kill, or a call that left the run mid-round (or did nothing): resume
            why = f"exit {code}" + (f", round in progress ({st['current']})" if st["current"] else "")
            if code == evolve.OK and not new and st["current"] is None:
                why += ", no round ended"
            resumes += 1
            if resumes > self.max_resumes:
                self.say("stop", f"{why}: {self.max_resumes} resume(s) in a row did not end a round; look at "
                                 f"host/evolve.log, then run the supervisor again")
                return evolve.CRASH
            self.say("resume", f"{why}: resuming ({resumes} of {self.max_resumes})")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="evolve-supervise.sh", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", required=True, help="the explore run folder (or its id under decorum/evolver_silo/runs/)")
    p.add_argument("--rounds", type=int, required=True, help="rounds to end (accepted, rejected or void)")
    p.add_argument("--stop-after-rejections", type=int, default=DEFAULT_STOP_AFTER_REJECTIONS, metavar="K",
                   help=f"stop after K rounds in a row without an accepted child (default "
                        f"{DEFAULT_STOP_AFTER_REJECTIONS})")
    p.add_argument("--max-resumes", type=int, default=DEFAULT_MAX_RESUMES, metavar="R",
                   help=f"resume after a crash up to R times in a row (default {DEFAULT_MAX_RESUMES})")
    p.add_argument("--budget-usd", type=float, help="raise the run's cap to this (passed while the cap is below it)")
    p.add_argument("--full-attempts", type=int, metavar="N", help="the round settings, passed to every call")
    canary = p.add_mutually_exclusive_group()
    canary.add_argument("--no-canary", dest="canary", action="store_false", default=None)
    canary.add_argument("--canary", dest="canary", action="store_true", default=None)
    p.add_argument("--skip-credit-check", action="store_true")
    p.add_argument("--release-hold", metavar="REASON", help="passed to the first call")
    p.add_argument("--retest", metavar="cNNN", help="passed to the first call")
    p.add_argument("--then-finalists", action="store_true",
                   help="after the rounds end (N rounds ended, or the --stop-after-rejections stop; not after a crash "
                        "limit, a refusal, a budget stop or a hold), run the finalists (select-and-test.sh): the top "
                        "3 accepted versions on VALIDATION, the winner on TEST (paid)")
    p.add_argument("--validation-dataset", help="with --then-finalists: their VALIDATION split (default: the one "
                                                "validation-*.json under splits/)")
    p.add_argument("--test-dataset", help="with --then-finalists: their TEST split (default: the one test-*.json "
                                          "under splits/)")
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    try:
        if args.rounds < 1 or args.stop_after_rejections < 1 or args.max_resumes < 0:
            raise explore.ExploreError("--rounds and --stop-after-rejections are 1 or more; --max-resumes 0 or more")
        if args.full_attempts is not None and args.full_attempts < 1:
            raise explore.ExploreError("--full-attempts is 1 or more")
        run_dir = explore.run_dir_of(args.run)
        if not (run_dir / "state.json").is_file():
            raise explore.ExploreError(f"{run_dir} is not a run folder (no state.json)")
        cfg = Archive(run_dir).config()
        if cfg["run"]["kind"] != "explore":
            raise explore.ExploreError(f"{run_dir.name} is a {cfg['run']['kind']} run, not an explore run")
        lock = explore.explore_dir(run_dir)
        lock.mkdir(parents=True, exist_ok=True)
        with open(lock / LOCK_NAME, "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise explore.ExploreError(f"{run_dir.name}: another evolve-supervise.sh is running this run") from e
            try:
                sup = Supervisor(run_dir, args.rounds, args.stop_after_rejections, args.max_resumes, args)
                code = sup.loop()
                return sup.then_finalists(code) if args.then_finalists else code
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)
    except evolve.Exit as e:
        print(f"evolve-supervise: {e.message}", file=sys.stderr)
        return e.code
    except explore.ExploreError as e:
        print(f"evolve-supervise: {e}", file=sys.stderr)
        return evolve.ENV


if __name__ == "__main__":
    sys.exit(main())
