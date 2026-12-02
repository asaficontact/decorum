# Explore runs: evolve-start.sh and evolve-continue.sh

An explore run evolves one version on one dataset file for as many rounds as you ask for. It runs outside the
preregistered protocol: no order gate, no signatures, no VALIDATION or TEST split (`run.kind: explore`). Each round
is the Evolver's normal round: select, propose, stage 0, canary, full pass with parent sentinels, confirm, decide,
then a fresh pass for an accepted child, then record. The code is `decorum/evolver/loop/explore.py`. The two scripts
only find node, `ENV_FILE` and `SWEPRO_DIR`, then call it.

## Commands

```sh
# start: create the run, run the base, run round 1 through its decision, write the reports
decorum/evolver/evolve-start.sh --version v000-base --dataset swe-pro-hard-mix-20-14vh-4h-2m

# the same base, imported from phase 1's base-1 trials (Kimi K3 at max, K2.7-code at high): the base costs
# nothing; the trial models must be set to theirs, since the defaults are Luna at medium
decorum/evolver/evolve-start.sh --version v000-base --dataset swe-pro-hard-mix-20-14vh-4h-2m \
    --manager-model moonshotai/kimi-k3 --manager-thinking max \
    --worker-model moonshotai/kimi-k2.7-code --worker-thinking high \
    --base-results /Users/tawab/Projects/decorum-phase1-notes/base1-hard20-results.md

# continue: finish a round left half done, run 2 more rounds, raise the cap to $400
/Users/tawab/Projects/decorum/decorum/evolver/evolve-continue.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp> --rounds 2 --budget-usd 400

# free smoke run (fake backend and fake proposer, the fixture dataset; no model, no Docker)
SWEPRO_DIR=decorum/evolver/loop/tests/fixtures/swebench-pro decorum/evolver/evolve-start.sh --version v000-base \
    --dataset decorum/evolver/loop/tests/fixtures/datasets/fixture-20.json --backend fake --proposer fake
```

`start` prints the report path and the exact `continue` command last. `--help` on either script lists every flag.

The flags of `start`:

- `--version`: c000, the version folder name under `decorum/versions/` or a path to one.
- `--dataset`: a name under `base_forum/tasks/datasets/` or a dataset file path.
- `--base-results`: imports existing trials as the one base pass. Give either phase 1's summary `.md` (its "Trial
  folders" list) or one or more job folders (`run_baseline.sh` jobs or `evaluate.sh` out folders). From job folders
  the tool takes the latest valid graded trial of each task, and it refuses the import if any task has none.
- Two more refusals, before anything is created: trials of other models than the run's (for example Kimi trials for
  a Luna run), and trials of another version than `--version`.
- `--base-passes N`: without `--base-results`, N real base passes. The default is 1. With one pass every task is
  `always` or `never`; with two or more, `flaky` applies.
- `--manager-model`, `--worker-model`, `--manager-thinking`, `--worker-thinking`: the trial models. They default to
  the launcher's: `openai/gpt-6-luna` for both, at `medium`.
- `--backend local|prime|fake`, `--parallel N`: N trials at once in a full pass, plus 1 sentinel. The default is 4.
- `--rounds N`: the default is 1. `--rounds 0` runs the base only. An explore run ignores `stop.max_rounds`.
- `--proposer codex|fake`: Codex `gpt-6.2-sol` in the `decorum-proposer:latest` container, or the free canned patch.
- `--proposer-cap-usd`: the cost cap of one proposer session. The default is 10.
- `--trial-cost-usd`, `--budget-usd`: see Costs.
- `--config`: the base yaml. The default is `loop/configs/pilot.yaml`; the limits and gates come from it.
- `--out`: the run folder. It must be `decorum/evolver/runs/<id>`.

## Costs

| Step | Trials | Kimi, about $1.65 a trial, 20 tasks |
|---|---|---|
| Base pass, imported (`--base-results`) | 0 | $0 |
| Base pass, run for real | N per pass | about $33 a pass |
| One round | canary 3 + full pass N + sentinels 5 + confirmation up to 3, plus a fresh pass N when the child is accepted | about $50 to $85 |
| Proposer, Codex `gpt-6.2-sol` | 1 session, plus 1 repair turn if stage 0 asks for it | at most `--proposer-cap-usd` each ($10) |

`--trial-cost-usd` is the **assumed** cost of one trial. The default is 1.65, the Kimi forum trials of phase 1's
base-1. It sets two things:

- Each call's cost cap: its planned trials x the trial cost x 1.5. A call that reaches its cap stops, the round is
  `void:budget` and the run stops.
- The default `--budget-usd`: the base passes, plus for each round all its trials and two proposer caps, rounded up
  to $10.

`--budget-usd` is the run's hard cap. `evolve-continue.sh --budget-usd X` raises it through `evolve.py raise-cap`;
it never lowers it. The cap can go up to 10 x the starting cap.

## Luna or Kimi

- **Luna** (the default: `openai/gpt-6-luna` for manager and workers, both at `medium` thinking): the base must run
  for real, because the tool refuses Kimi trials (and trials of other thinking levels) for a Luna run. The cost of a
  Luna forum trial at `medium` is not measured; phase 1's Prime run of base-1 at max/high cost about $0.19 a trial.
  `--trial-cost-usd` still defaults to the Kimi figure (1.65), which over-caps a Luna run: it is only a cap, not a
  charge. Start with `--rounds 0`, read the base pass's cost per trial in `report/summary.md`, then continue.
- **Kimi** (`--manager-model moonshotai/kimi-k3 --worker-model moonshotai/kimi-k2.7-code`): base-1's trials can be
  imported when the thinking levels match theirs (`--manager-thinking max --worker-thinking high`), and the cost per
  trial is known (about $1.65).
- Luna trials use the OpenAI key, and so does the Codex proposer. The tool sees that the two share
  `OPENAI_API_KEY`, sets `proposer.allow_shared_trial_key: true` and prints a warning. The session can then read the
  key that the trials spend. Without the flag the loop refuses the session (EA-32 b).

## Local or Prime

- **local** (the default): `evaluate.sh --backend local` runs the trials on this host through `run_baseline.sh` and
  Docker. Expect about 5 h for a 20-task pass at `--parallel 4`.
- **prime**: `evaluate.sh --backend prime` runs them in Prime Intellect sandboxes through
  `base_forum/scripts/run_prime.py` (phase 1, PR #41; the loop itself stays on this host). Use `--parallel 20` for a
  20-task pass. One-time setup, from the repository root (`PRIME_API_KEY` in the env file):
  `uv venv --python 3.13 base_forum/.venv-prime && uv pip install --python base_forum/.venv-prime/bin/python -e './base_forum/pier_adapter[prime]'`
  (see `base_forum/README.md`, "Prime Intellect"). Phase 1's live smoke ran one Luna trial for $0.17. The Evolver's own
  Prime path is tested with phase 1's mocked SDK only, so try `--rounds 0` on Prime first.

The keys are read by name from `ENV_FILE`. The default is this checkout's `base_forum/.env`, else the main
worktree's. The scripts never read the file.

## Your working checkout

You can keep working in the checkout while a run goes on. Stage 0 runs phase 1's gate (`check.sh`) on a clean copy
of the commit the run started from (`<workspace root>/gate-trees/<run>`, a `git clone --shared`, rebuilt when it is
not clean), so uncommitted or untracked files in the checkout never fail a round. Trials (`evaluate.sh`) and the
loop still run from the checkout's files: do not change `base_forum/`, `decorum/evolver/` or `decorum/kernel` while
a round runs, and do not `git pull` mid-round. `--rounds N` counts a round left half done as one of the N.

## Where results land

- The run folder is `decorum/evolver/runs/explore-<UTC stamp>/`, git-ignored. It is an ordinary run folder, so
  `evolve.py status --run <folder>` works, and so do `raise-cap` and `release-hold`.
- `report/summary.md`: the set-up, the base pass task by task, a table of the rounds, the current best version, the
  total spend and the continue command.
- `report/round-<n>.md`, one per round:
  - the parent chosen and why;
  - the proposer's rationale (`proposal.md`) and its diff against the parent (also in `round-<n>.diff`);
  - stage 0, the canary, and the full pass task by task, child against parent (pass or fail, cost);
  - the decision (accepted, rejected or void, with its reason) and the version the next round builds on;
  - the spend.
- Both reports are rebuilt from the run folder after every `start` and `continue`.
- An accepted version is in `candidates/<cNNN>/version/`. Nothing is promoted or committed.
- A killed or interrupted run resumes with `evolve-continue.sh`: the round that was cut short, or the base pass,
  goes on from where it stopped.
- Rounds need at least 1 never-passed and `gates.sentinels_always` (3) always-passed base tasks in an explore run
  (2 and 5 in a main run), so a base that solves most tasks still evolves.
- A hold, for example `noise_health` after a base pass whose health checks failed, pauses the run. Look at the base
  pass in the report, then add `--release-hold "<reason>"` to `evolve-continue.sh`.
