# Explore runs: evolve-start.sh and evolve-continue.sh

An explore run evolves one version on one dataset file for as many rounds as you ask for. It runs outside the
preregistered protocol: no order gate, no signatures, no VALIDATION or TEST split (`run.kind: explore`). Each round
is the Evolver's normal round: select, propose, stage 0, canary, full pass with parent sentinels, confirm, decide,
then record. Unlike a main run, an accepted child gets **no fresh pass**: its own full pass is its score (see "How an
explore run scores"). The code is `decorum/evolver/loop/explore.py`. The two scripts only find node, `ENV_FILE` and
`SWEPRO_DIR`, then call it.

## Commands

```sh
# start: create the run, run the base, run round 1 through its decision, write the reports
decorum/evolver/evolve-start.sh --version v000-base --dataset swe-pro-hard-mix-20-14vh-4h-2m

# the same base, imported from phase 1's base-1 trials (Kimi K3 at max, K2.7-code at high): the base costs
# nothing; the trial models must be set to theirs, since the defaults are Luna at low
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

The flags of `continue`: `--run` (required), `--rounds N` (default 1), `--budget-usd X`, `--release-hold "<reason>"`,
`--retest cNNN`, `--full-attempts N`, `--no-canary`, `--canary` and `--skip-credit-check` (all below).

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
  the launcher's: `openai/gpt-6-luna` for both, at `low`.
- `--backend local|prime|fake`, `--parallel N`: N trials at once in a full pass, plus 1 sentinel. The default is 4.
- `--rounds N`: the default is 1. `--rounds 0` runs the base only. An explore run ignores `stop.max_rounds`.
- `--proposer codex|fake`: Codex `gpt-6.2-sol` in the `decorum-proposer:latest` container, or the free canned patch.
- `--proposer-cap-usd`: the cost cap of one proposer session. The default is 10.
- `--trial-cost-usd`, `--budget-usd`: see Costs.
- `--config`: the base yaml. The default is `loop/configs/pilot.yaml`; the limits and gates come from it.
- `--out`: the run folder. It must be `decorum/evolver/runs/<id>`.
- `--full-attempts N` (default 1) and `--no-canary`: the round settings (see "Round settings").
- `--skip-credit-check`: skip the credit check (see "Credit and key check").

## How an explore run scores (no fresh pass)

In a main run (the preregistered experiment) a child's own full pass is evidence, never score (SC-1): an accepted
child is scored by one more full pass, the fresh pass (G3.5), and until then its score is provisional. An explore run
has no fresh pass (owner decision, 2026-12-02): an accepted child goes from the decision straight to record, and its
own full-pass attempts **are** its score: per task, its passes over its scored attempts in that pass; the version's
score is the sum over the tasks. That score, not a provisional one, ranks it when the next parent is chosen (SEL),
and it is what "best so far" on the scoreboard line, `report/summary.md`, `report/round-<n>.md` and `evolve.py
status` show. It saves a whole pass per accepted round (about $33 at 20 Kimi trials). Each decision records the rule
it was made under (`host/<cNNN>/decision-inputs.json`, `own_full_score: true`), so `evolve.py readjudicate` and
`evolve.py audit` decide again by that rule and pass.

## Round settings: `--full-attempts N`, `--no-canary`

- `--full-attempts N` (default 1): the child's full pass runs every task N times (`evaluate.sh --attempts N`). Its
  score on a task is its passes over N (over the attempts that were scored, if some were infra errors). With N = 2 a
  child that passes a task once of twice scores 0.5 on it. The decision reads the attempts this way: the child's
  total is the sum of its per-task rates, compared with the parent's mean on the same tasks; a task the parent never
  passed is a fix when any attempt passed it (a qualifying fix when a passing attempt shows the plan's expected
  decision); a task the parent always passed is lost when the child passed fewer than half of its attempts; then the
  confirmation runs as before. N = 1 is exactly the old rule. A full pass costs N x the tasks: the budget check, the
  call's cost cap (the `full` stage cap x N) and its invalid-trial limit (3 x N) scale with N. The parent's sentinels,
  a drift re-run of the parent and the confirmation stay one trial per task: they compare pass rates, which N does
  not bias, and one trial keeps them cheap.
- `--no-canary` (the default of a new explore run; `evolve-start.sh --canary` turns it on): the round skips the canary (stage 0 goes straight to the full pass; saves 3 trials and a stage of time, since a stage takes about as long as its slowest trial). The canary
  checks that the change fires on a treatment task before the full pass is paid for; without it, a change that never
  fires is caught only in the decision (no qualifying fix).
- Both can change during a run. `evolve-start.sh` sets them; `evolve-continue.sh --full-attempts N`, `--no-canary`
  and `--canary` (turns the canary back on) change them for the rounds started from then on. A round keeps the values
  it started with (copied into its `meta.json` as `explore`), so a round killed mid-way and resumed runs as it began.
  A `--retest` round uses the settings in force when it starts.
- They live in `<run>/host/explore/settings.json` (with a history of changes). `start` and `continue` print the values
  in force; `evolve.py status`, `report/round-<n>.md` (the round's own values) and `report/summary.md` (the values in
  force, and a settings column per round) show them; the scoreboard line shows N, for example
  `round 3: c006 18.5/20 (92%; 37/40 trials passed over 2 attempts) vs parent c003 17/20 (85%), flagged | ...`.
- While a round is running in another terminal, change the settings for its next round with `--rounds 0`:

```sh
/Users/tawab/Projects/decorum/decorum/evolver/evolve-continue.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp> --rounds 0 --full-attempts 2
/Users/tawab/Projects/decorum/decorum/evolver/evolve-continue.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp> --rounds 0 --no-canary
/Users/tawab/Projects/decorum/decorum/evolver/evolve-continue.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp> --rounds 2 --canary --full-attempts 1
/Users/tawab/Projects/decorum/decorum/evolver/evolve-start.sh --version v000-base --dataset swe-pro-hard-mix-20-14vh-4h-2m --full-attempts 2 --no-canary
```

## Re-test a voided round's change (`--retest`)

A round that ends `void:...` was never judged: for example `void:canary_infra` when the trial account ran out of
credits during the canary, so the proposal never got measured. Re-test it instead of paying for a new proposal:

```sh
/Users/tawab/Projects/decorum/decorum/evolver/evolve-continue.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-20261202-001030 --retest c004
```

- It starts **one** new round. Its candidate reuses c004's proposal: c004's version folder, copied and renamed to the
  new candidate's version name (`manifest.json` `name`; the rest of the manifest and every rule file are unchanged),
  c004's `proposal.md` and `check_plan.json`, and the diff guard's record of c004's last proposer turn (paths renamed).
  The parent is c004's parent, its task classes taken now. No proposer session runs and no proposer cost is charged.
- Then the round goes on as any round, with the round settings in force: stage 0 on the new candidate, canary
  (unless off), full pass with sentinels, confirmation, decision, record. One difference: there is no session to repair, so a stage 0 finding
  rejects the re-test (no repair turn).
- `--retest` is the one round of the command. With `--rounds N` it is the first of the N: N-1 normal rounds follow.
  `--rounds 0` is refused.
- Refused (exit 2, nothing changed): a candidate whose outcome is not `void:...` (a rejected or flagged change was
  judged and its decision stands), c000, a candidate that left no proposal (its proposer turn never finished), a
  candidate of another run, and any time a round is in progress (finish it first with `evolve-continue.sh --run ...
  --rounds 1`, without `--retest`).
- c004's own files and its `decision.json` are never changed (decisions are written once); `evolve.py audit` passes on
  the run afterwards.
- The new candidate's `meta.json` has `retest_of: c004`; `host/<cNNN>/proposer/retest.json` says what was copied.
  `round-<n>.md` and the summary table say "re-test of c004's proposal".
- A kill during the re-test resumes like any round: `evolve-continue.sh --run <run> --rounds 1` (without `--retest`).
- The same from `evolve.py`: `evolve.py run --run <run> --rounds 1 --retest c004` (explore runs only).

## Credit and key check

Before the paid steps, the scripts make one tiny request per distinct (provider, key) the run uses: the trial models
(unless `--backend fake`) and the proposer model (unless `--proposer fake`; the Codex proposer's `gpt-6.2-sol` on
`proposer.key_env`, `OPENAI_API_KEY`). It runs once before a base pass run for real (on `start`, before the run folder
is created; on `continue` when the base pass is not finished), and again **before every round**, so a multi-round run
that runs dry stops before the next round instead of voiding it.

- openai: `POST https://api.openai.com/v1/responses` with `{"model": <model>, "input": "ping", "max_output_tokens": 16}`.
- moonshotai: `POST https://api.moonshot.ai/v1/chat/completions` with one `ping` message and `"max_tokens": 1`.
- Other providers are skipped with a one-line note. The cost is a few tokens: well under a cent.
- The keys are read by name, as the loop reads them: the environment, else `ENV_FILE`. They are never printed; an
  error text from the API is printed with anything that looks like a key masked.
- HTTP 401 or 403, 402, or an answer that says the account has no credits (OpenAI's `insufficient_quota`, a message
  about credits, billing or the balance), or a missing key: **refused, exit 2, before anything is spent**. The message
  names the provider, the model, the key variable and the API's own text, for example
  `OpenAI (model gpt-6-luna, key OPENAI_API_KEY): the account has no credits left: HTTP 429 insufficient_quota: You
  have no credits remaining...`, and says what to do (add credits, or fix the key).
- Network errors, timeouts, 5xx, a plain rate limit (429) and other answers: a printed warning; the run goes on.
- `--skip-credit-check` (on both scripts) skips it.

## Docker that is asleep

Docker Desktop's Resource Saver stops its VM after about 45 minutes idle; then `docker version` and `docker image
inspect` fail at once until some call wakes it. Before each paid state the loop measures the proposer's isolation
level (`proposer.probe_isolation`); when those two calls fail it now makes one wake-up call (`docker info`) and asks
again every 5 s for up to 120 s. Only then is the level `host_user` and the round refused (exit 2); the refusal ends
with Docker's last error text, for example: Docker's last error, after waiting up to 120 s for it to wake:
docker version exited 1: Cannot connect to the Docker daemon at unix:///...docker.sock. Is the docker daemon
running?
A missing image (`No such image`) while Docker answers is not waited for.

## Costs

| Step | Trials | Kimi, about $1.65 a trial, 20 tasks |
|---|---|---|
| Base pass, imported (`--base-results`) | 0 | $0 |
| Base pass, run for real | N per pass | about $33 a pass |
| One round | canary 3 (0 with `--no-canary`) + full pass (tasks x `--full-attempts`) + sentinels 5 + confirmation up to 3 | about $50 at N = 1, about $85 at N = 2 |
| Proposer, Codex `gpt-6.2-sol` | 1 session, plus 1 repair turn if stage 0 asks for it | at most `--proposer-cap-usd` each ($10) |

`--trial-cost-usd` is the **assumed** cost of one trial. The default is 1.65, the Kimi forum trials of phase 1's
base-1. It sets two things:

- Each call's cost cap: its planned trials x the trial cost x 1.5. A call that reaches its cap stops, the round is
  `void:budget` and the run stops.
- The default `--budget-usd`: the base passes, plus for each round all its trials (at the starting
  `--full-attempts` and canary setting) and two proposer caps, rounded up to $10. Raising `--full-attempts` later
  may need `--budget-usd`.

`--budget-usd` is the run's hard cap. `evolve-continue.sh --budget-usd X` raises it through `evolve.py raise-cap`;
it never lowers it. The cap can go up to 10 x the starting cap.

## Luna or Kimi

- **Luna** (the default: `openai/gpt-6-luna` for manager and workers, both at `low` thinking): the base must run
  for real, because the tool refuses Kimi trials (and trials of other thinking levels) for a Luna run. The cost of a
  Luna forum trial at `low` is not measured; phase 1's Prime run of base-1 at max/high cost about $0.19 a trial.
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

## The budget for each round

Before a new round starts (`evolve-continue.sh`, and between the rounds of one command), the run checks that its
cap can cover the round at the settings in force (`evolve.round_reserve`: the proposer and the round's trials, with
`--full-attempts`, at `--trial-cost-usd`). If not, nothing starts and the message names the `--budget-usd` to give.
The calls of the full-pass window share the money left in proportion when their caps do not all fit, so a larger
`--full-attempts` never leaves the parent's sentinels a cap of 0.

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
