# try-proposer.sh: one proposer round on phase 1's real base-1 results

`decorum/evolver/try-proposer.sh` checks that the Evolver works end to end on real data. It takes phase 1's base-1
run of `v000-base` on the October hard-20 set and replays it as the noise run of a scratch Evolver run. It uses one
kept trial per task, as `base1-hard20-results.md` lists them: 18 valid trials and 2 infra_invalid. Round 1 then runs
up to the end of stage 0 through the loop's own code:

- `collect.py` builds `results.json`;
- `digest.py` writes `trial.md`, the index, `history.md` and the task classes;
- `workspace.py` exports the workspace, and phase 1's `new_version.sh` creates the child;
- one `proposer.run` session runs;
- the host's diff guard and snapshot follow, then phase 1's `check.sh` and G0.1 to G0.9.

The replay stops before the canary, before a repair turn and before RECORD, so nothing is spent after the session.

Run it from a clean checkout of `evolver/replay` (or of `evolver/main` once that branch is merged). `check.sh`'s
`outside_change` step fails while the checkout has uncommitted files outside the ignored folders.

## Commands

| What | Command | Cost |
|---|---|---|
| Free run, fake proposer (a canned rule change) | `decorum/evolver/try-proposer.sh` | $0, about 30 s |
| Free container check: a stub CLI that makes no API call, running in the real hardened container | `decorum/evolver/try-proposer.sh --proposer stub-container` | $0, about 40 s |
| Paid run, Codex `gpt-6.2-sol` in the container | `decorum/evolver/try-proposer.sh --proposer codex` | at most `--max-cost-usd` (default $10) |
| Paid run, Claude CLI | `decorum/evolver/try-proposer.sh --proposer claude --model <id>` | at most `--max-cost-usd` |

Other options:

- `--max-cost-usd 10`: the session's cost cap (`proposer.fallback_cost_usd`).
- `--timeout-sec 900`: the session's time limit.
- `--config decorum/evolver/loop/configs/pilot.yaml` (the default): the G0.5 size limits and the gates come from
  this file. Pass another file to try other limits.
- `--image decorum-proposer:latest`: the container image.
- `--out <folder>`, `--summary`, `--jobs-dir`: where the run goes and where phase 1's data is read from.

Before the Codex run:

1. Merge `evolver/proposer-codex`. Until then the tool refuses `--proposer codex` (exit 2).
2. Rebuild the image so that it holds the Codex CLI:
   `docker build -t decorum-proposer:latest decorum/evolver/loop/container`. The tool checks the image for the CLI before
   it starts.
3. The key is read **by name** by `loop/proposer.py` from `ENV_FILE`. The default is this checkout's
   `base_forum/.env`, else the main checkout's. Only that key is passed into the container. The script never reads
   the file.

## Where the report lands

The run folder is `decorum/evolver/runs/replay/<timestamp>/` (git-ignored). The script prints the report path last:
`<run folder>/report/report.md`. The report folder holds:

- `report.md`:
  - the outcome: stage 0 passed (a real round would go to the canary), a repair was needed, or an early end;
  - the session's exit code, duration, cost and log path (`host/c001/proposer/session-1.jsonl`);
  - the candidate's size (rule files, rulebook keys, changed lines) against the limits;
  - the `check.sh` result and the stage 0 findings;
  - the proposer's own `proposal.md` and `check_plan.json`;
  - the evidence counts and the differences between a replay and a real round.
- `candidate.diff`: the rulebook, rule and manifest diff against `v000-base`.
- The evidence the proposer saw: `evidence-index.md`, `history.md`, `task_classes.json`, `TASK.md` and
  `failure-digest.md`.
- `workspace.diff`.

The workspace is kept under `~/decorum-evolver-work/replay/<timestamp>/c001` for inspection. It is read-only by
design. To remove it, run `chmod -R u+w <folder>` and then `rm -rf <folder>`.

## How a replay differs from a real round

- **One noise pass, not 3.** It is replayed, not run fresh. Classes come from one attempt each
  (`min_attempts_for_class: 1`): 14 always, 4 never, 2 unknown (the 2 infra trials).
- **Older kernels.** The trials ran kernels `f5b4c1df` (9), `209b4dcf` (10) and `c468dc28` (1), not the locked
  `e577c38e`. Their results carry the locked hash. collect.py's combine check still runs on the version, the rule
  mode, the models and the limits.
- **No retries.** The 2 infra_invalid trials are archived as they are. A real call would retry each one once.
- **One split only.** The EVOLVE split is the hard-20 set. There is no VALIDATION or TEST split, so the G0.7 leak
  corpus holds only these 20 tasks.
- **No repair turn.** A real round would give the proposer one repair turn after a repairable stage 0 failure. The
  replay stops there.

## Known issue found by the container check (2026-12-01)

The stub-container run showed that the container itself works: the egress probe gives level `container`, the
hardened `docker run` and its mounts work, the host supervises the session, and no container or network is left
behind. The same run found a problem inside the container. `check.sh --workspace` (the self-check a real session
runs) fails `static_checks` and `rulebook_check` with `EACCES ... chmod` while it copies the read-only kernel into
`$TMPDIR` (`/work/tmp`). The same command passes on the host in the same workspace.

A minimal reproduction: node's `fs.cpSync` of a read-only (0555) tree, made twice into the same destination,
inside the container (`--cap-drop ALL`). The host's own `check.sh` decides stage 0, so rounds are not blocked. A
real proposer would still see its self-check crash. `check.sh` is hash-locked, so this goes to phase 1 and E4.
