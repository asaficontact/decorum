# Explore runs: evolve-start.sh and evolve-continue.sh

An explore run evolves one version on one dataset file for as many rounds as you ask for. It runs outside the
preregistered protocol: no order gate, no signatures, no VALIDATION or TEST split (`run.kind: explore`). The run
is the **overnight round shape** (owner decisions, 2026-12-02; see "The overnight round shape"):

    base = N passes of the tasks, as ONE parallel call
      -> each round: select -> propose -> stage 0 -> (canary, only with --canary)
         -> the child's full pass of N attempts per task, with the parent's 5 sentinels beside it (all at once,
            monitoring only)
         -> decide (the child's N-attempt score against the parent's score; no confirmation at N >= 2) -> record

An accepted child gets **no fresh pass**: its own full pass is its score (see "How an explore run scores"). The code
is `decorum/evolver/loop/explore.py` (and `loop/supervise.py` for `evolve-supervise.sh`). The three scripts only find
node, `ENV_FILE`, `SWEPRO_DIR` and `PRIME_MAX_CONCURRENCY`, then call it.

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

`start` prints the report path and the exact `continue` command last. `--help` on any of the scripts lists every
flag. For a long unattended run use `evolve-supervise.sh` (see "Overnight: evolve-supervise.sh").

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
- `--backend local|prime|fake`, `--parallel N`: N trials at once in a full pass (and in the base call), plus the
  5 sentinels beside it (`concurrency_total` = N + 5). The default: `local` 4 (this host runs the trials in Docker);
  `prime` and `fake` the tasks x the larger of `--full-attempts` and `--base-passes`, at most 100 (40 for 20 tasks x
  2), so every trial of a full pass starts at once. The canary and confirmation calls use min(N, 3). `start` prints
  the value and, on Prime, the `--parallel` that starts a whole full pass at once when N is smaller.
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

## The overnight round shape

Every explore round started from 2026-12-02 on records its shape in `meta.json` (`round_shape`); rounds started
before keep the old behaviour when resumed, and main and setup runs are unchanged.

- **Every pass of a base or a full pass runs at the same time.** `contracts/cli.md` runs a call's attempts one
  after another (attempt 2 starts when attempt 1's slowest trial ends), so N attempts run as N one-attempt calls
  started together in one window: the base as `noise-1` .. `noise-N`, a round's full pass (at `--full-attempts` N
  >= 2) as `full-1` .. `full-N` beside `sentinel-1`, each call at `--parallel` / N trials at once (20 + 20 + 5 = 45 at
  once for 20 tasks x 2). Each call resumes on its own (`evolve-continue.sh`). The archive numbers each task's
  attempts across the calls; the decision reads all N calls as the full pass. The task classes come from the N
  passes (`always`/`never`, `flaky` with 2 or more). Recorded per run (`host/explore/base.json` `base_call:
  split`) and per round (`meta.round_shape.split_full`); runs and rounds created before keep their one call of
  `--attempts N` (`base_call: one`), which runs the passes one after another.
- **The parent's sentinels run all at once and only monitor.** The 5 sentinel trials of the parent run as one call
  with concurrency 5 beside the full pass (before, one after another, about 5 trials' time). Their drift trigger
  (G2.6) never sends the round to a parent re-run and never sets the `sentinel_drift` hold: it is recorded in
  `meta.sentinel` (`trigger`, `monitor_only: true`, and `results`: each sentinel task, its kind, the parent's class
  at selection and the parent's result), copied into `decision.json` (`sentinel`), and shown in `round-<n>.md`
  ("sentinels: 5 run, conditions stable" or "drift: flips (...)", with a table of the sentinel tasks), in a
  `sentinels` column of `summary.md`, and on the scoreboard line (`| sentinels ok` or `| drift: flips`). The
  sentinel trials do **not** count toward the parent's score (SC-1 as before: they are 5 tasks picked as always-
  passed or as treatment tasks, so counting them would bias the parent's mean toward those tasks; the score stays
  the base passes plus, for a flagged version, its own full pass).
- **No confirmation at N >= 2.** A round that starts with `--full-attempts` 2 or more goes from the full pass
  straight to `decide`: there is no confirmation call (G3.1 to G3.3). The decision judges the N attempts: ACC-1 to
  ACC-3 as in "Round settings" (total of the child's per-task rates against the parent's mean, at least one
  qualifying fix, at most one loss); ACC-4 (the confirmation's repeat of the fix and of a loss) is not applied and
  is recorded as `conditions.c4.skipped: no_confirmation`. An always-passed task the full pass left unscored on every
  attempt is not re-run. At N = 1 the confirmation runs exactly as before.
- **One stage of time per round.** With `--parallel` = tasks x N on Prime, a round's paid part is one window as long
  as its slowest trial (plus the proposer session and stage 0).

## Round settings: `--full-attempts N`, `--no-canary`

- `--full-attempts N` (default 1): the child's full pass runs every task N times (`evaluate.sh --attempts N`). Its
  score on a task is its passes over N (over the attempts that were scored, if some were infra errors). With N = 2 a
  child that passes a task once of twice scores 0.5 on it. The decision reads the attempts this way: the child's
  total is the sum of its per-task rates, compared with the parent's mean on the same tasks; a task the parent never
  passed is a fix when any attempt passed it (a qualifying fix when a passing attempt shows the plan's expected
  decision); a task the parent always passed is lost when the child passed fewer than half of its attempts. With
  N >= 2 there is no confirmation (see "The overnight round shape"); N = 1 is exactly the old rule, confirmation
  included. A full pass costs N x the tasks: the budget check, the call's cost cap (the `full` stage cap x N) and its
  invalid-trial limit (3 x N) scale with N. The parent's sentinels stay one trial per task (they only monitor), and so
  does the confirmation at N = 1.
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
| One round | canary 3 (0 by default, `--no-canary`) + full pass (tasks x `--full-attempts`) + sentinels 5 + confirmation up to 3 (none at N >= 2) | about $45 at N = 1, about $75 at N = 2 |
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
  `base_forum/scripts/run_prime.py` (phase 1, PR #41; the loop itself stays on this host). The default `--parallel`
  is tasks x N (40 for 20 tasks x 2), so a full pass starts every trial at once; with the 5 sentinels a window
  starts 45 sandboxes.
- **`PRIME_MAX_CONCURRENCY`**: `run_prime.py` caps the sandboxes at once at 30 unless this is set, so a 45-trial window
  would queue. `evolve-start.sh`, `evolve-continue.sh` and `evolve-supervise.sh` export
  `PRIME_MAX_CONCURRENCY="${PRIME_MAX_CONCURRENCY:-150}"` (a value already set is kept) and, with `--backend prime`,
  print the value in force (and warn when it is below the window's trials). Every `run_prime` process on this Mac
  shares one per-host admission ledger, `~/.cache/decorum/prime-capacity.json`, so all of them (other runs, phase 1's
  baselines) should use the same value.
- At this scale about 4% of Prime trials hit OpenAI-side infra failures (stream hangs, moderation false positives);
  the existing infra retry (`eval.retry_infra`) re-runs them, and a trial still infra-broken is unscored, not failed. One-time setup, from the repository root (`PRIME_API_KEY` in the env file):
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

## Overnight: `evolve-supervise.sh`

`evolve-supervise.sh --run <dir> --rounds N [--stop-after-rejections K] [--max-resumes R] [continue flags]` keeps a
run going unattended. It calls `evolve-continue.sh`'s logic (`explore.py continue --rounds 1`, a fresh process each
time, one at a time) until N more rounds have **ended** (accepted, rejected or void all count), then stops.

- **Crash or kill**: a call that exits 1, dies on a signal, or leaves the run mid-round is resumed by the next call
  (the round goes on from where it stopped), up to R times in a row (default 3; a round that ends resets the count).
- **No progress**: K rounds in a row (default 4, counted from this supervisor's start) end without an accepted
  (flagged) child: stop.
- **Stops, with what to do printed**: a budget stop (exit 3: raise with `--budget-usd X`), a refusal (exit 2: key or
  credits, Docker asleep or missing, the isolation level, a damaged run folder), a stop of the run (no never-passed
  task left, a `STOP` file, the proposer unavailable twice), a `model_changed` hold or any other hold (exit 4: look,
  then `--release-hold "<reason>"`).
- **The `noise_health` hold** (the base's health checks, for example the cost per trial above 1.5 x the assumed trial
  cost, which is likely for Luna): it does not stop an overnight run. The supervisor releases it once with
  `--release-hold "evolve-supervise.sh: noise_health released automatically ...: <detail>"` (logged) and goes on;
  look at the base pass in `report/summary.md` in the morning.
- **Flags passed through**: `--full-attempts`, `--canary`, `--no-canary` and `--skip-credit-check` go to every call;
  `--budget-usd X` to the calls while the cap is below X; `--release-hold` and `--retest` to the first call only.
- **One loop at a time**: a second supervisor on the same run is refused (`host/explore/supervisor.lock`), and no call
  starts while another process holds the run lock (a round running in another terminal): the supervisor stops
  with exit 2 instead.
- **Log**: `<run>/host/explore/supervisor.log`, one timestamped line per event (`start`, `call`, `round`, `resume`,
  `release`, `stop`, `done`), printed the same with a `supervisor` prefix. The reports are rebuilt after every call.
- Exit codes: 0 done (or stopped normally: K rounds without an accepted child, no never task, `STOP`), 1 resumes
  exhausted, 2 refused, 3 budget, 4 hold.

Example, Luna at low thinking on the 20 EVOLVE tasks, two base passes, two attempts per task, on Prime, 10 rounds
(the Luna trial cost is unknown: `--trial-cost-usd` is only an assumed cost that sets the caps; read the base's
cost per trial in `report/summary.md`):

```sh
# 1. create the run and run the base only (two passes as two parallel calls, 40 trials at once)
/Users/tawab/Projects/decorum/decorum/evolver/evolve-start.sh --version v000-base \
    --dataset /Users/tawab/Projects/decorum/decorum/evolver/splits/evolve-20.json \
    --manager-model openai/gpt-6-luna --worker-model openai/gpt-6-luna \
    --manager-thinking low --worker-thinking low \
    --backend prime --base-passes 2 --full-attempts 2 --rounds 0 \
    --trial-cost-usd 0.50 --budget-usd 400

# 2. the overnight loop: 10 rounds, resumed after crashes, stopped after 4 rounds in a row without an accepted child
/Users/tawab/Projects/decorum/decorum/evolver/evolve-supervise.sh \
    --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp> --rounds 10 --full-attempts 2

# the log while it runs
tail -f /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp>/host/explore/supervisor.log
```

`--parallel` defaults to 40 here (20 tasks x 2), so each full pass starts 40 trials and the 5 sentinels together. A
round costs about (40 + 5) trials plus the proposer session (at most `--proposer-cap-usd`, $10); the budget check
before each round refuses a round the cap cannot cover and names the `--budget-usd` to give (pass it to the
supervisor). `start` with `--rounds 10` instead of step 2 also runs the rounds, but stops at the first crash or hold.

## Finalists: `evolve-finalists.sh`

After the rounds, the run's best versions are checked on held-out tasks. The protocol, the output formats and the
`finalists.json` fields are shared with the prompt arm: `docs/PRDs/status/handover/finalists-protocol.md`. The code is
`decorum/evolver/loop/explore_finalists.py`.

The steps:

1. **Picks.** The 3 accepted (flagged) versions with the highest EVOLVE scores (the run's own score), c000 excluded.
   Ties go to the lower candidate id (the earlier round). With none, there is no winner: that is written and the
   step exits 0.
2. **VALIDATION** (`decorum/evolver/splits/validation-20.json`). Each pick runs 2 passes as 2 one-pass calls, and
   all 6 calls start together in one window (`Backend.evaluate_window`), every trial of a call at once: 120 trials.
3. **The winner** is the pick with the best validation pass rate (passed / valid graded trials over both passes).
   Ties go to the higher EVOLVE score, then the lower candidate id.
4. **TEST** (`decorum/evolver/splits/test-30.json`). The winner runs once: 2 one-pass calls in one window, 60 trials.
   The settings are those of phase 1's TEST baselines: the run's trial models (Luna low/low), the run's backend
   (Prime), and **`BUDGET_USD=3`** in each `evaluate.sh` call's environment. The launcher turns that into the
   trials' `limits.usd_per_trial=3` override (`run_prime.py` `agent_config`; the baselines' `config.json` shows
   `budget_usd: "3"`, and their `summary.json` shows `rulebook_overrides`). The VALIDATION calls run with the same
   settings. The 2880 s wall clock is `run_prime.py`'s own (the task timeout less 120 s).
5. **Outputs** go to `<run>/finalists/`:
   - the `evaluate.sh` out folders `validation/<cNNN>/pass-<n>/` and `test/<cNNN>/pass-<n>/`;
   - `test_trials.csv`, with phase 1's 17 columns and condition `rules-evolved`;
   - `finalists.json` and `finalists.md`.

   Nothing enters `candidates/`, so the proposer never sees these trials.

```sh
# what it would do: the picks, their scores and the exact evaluate.sh commands; spends nothing (works while a round runs)
/Users/tawab/Projects/decorum/decorum/evolver/evolve-finalists.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp> --dry-run

# run it (paid), or resume it after a kill; once done, running it again prints the result
/Users/tawab/Projects/decorum/decorum/evolver/evolve-finalists.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp>

# overnight: the rounds, then the finalists automatically
/Users/tawab/Projects/decorum/decorum/evolver/evolve-supervise.sh --run /Users/tawab/Projects/decorum/decorum/evolver/runs/explore-<stamp> \
    --rounds 10 --full-attempts 2 --then-finalists
```

The flags:

- `--dry-run`
- `--skip-credit-check`: skips the credit check of the trial models, which otherwise runs before each paid stage.
- `--parallel P`: the trials at once per call. The default is every task of the split.
- `--budget-usd X`: the finalists' total cap (see Money).
- `--validation-dataset PATH` and `--test-dataset PATH`: other split files.

The wrapper exports `PRIME_MAX_CONCURRENCY` (default 150), because the VALIDATION window starts 120 sandboxes.

Refusals and resumes:

- **Refused (exit 2)** while another process holds the run lock or a round is in progress. The step holds the run
  lock while it runs, so no round starts meanwhile.
- **Resumable.** `finalists.json` `stage` says what is done. After a kill, a call with a `results.json` resumes with
  `--resume`, and a finished call is read, not run again. A call that crashes gets one `--resume`; if it is still
  broken, the step exits 1, and running it again resumes it.
- **Picks are frozen** when the step starts.
- **Exit codes:** 0 done or no winner, 1 a call is still broken, 2 refused, 3 budget.

**`--then-finalists`** (`evolve-supervise.sh`) runs the finalists after the supervisor's rounds end:

- It runs them when N rounds ended, or when the `--stop-after-rejections` stop came.
- It does not run them after a crash limit, a refusal, a budget stop, a hold or another stop of the run (no
  never-passed task, a `STOP` file). Then it logs `finalists: not started`; run `evolve-finalists.sh` by hand.
- It logs `finalists` lines in `supervisor.log`. When the finalists fail, the supervisor exits with their code.
- An already running supervisor (started before this change) cannot take the flag: run `evolve-finalists.sh` by hand
  after it ends.

**Money:**

- Each call's `--max-cost-usd` is its trials x the run's assumed trial cost (`--trial-cost-usd`) x 1.5, like the
  stage caps.
- `--budget-usd` caps the finalists' total. The default is every planned call's cap. A stage the budget cannot
  cover is refused with exit 3, naming the `--budget-usd` to give.
- The spend is kept in `finalists.json` `spend`, the finalists' own ledger, never in the run's `spend.json`. The
  run's cap and its round accounting stay as they were. `evolve.py audit` checks that ledger against the
  finalists' `results.json` files, and the run's audit still passes.
- Fingerprint lines go to `finalists/fingerprints.jsonl`.

**Costs and time with Luna low** (phase 1's forum TEST baselines: $0.044 a trial; agent time median 5 min, p90
12 min, at most 40 min; wall clock cap 48 min):

| Stage | Trials | Cost | Time |
|---|---|---|---|
| VALIDATION (3 picks x 2 x 20) | 120 | about $6 | about 40 to 50 min (one window, as long as its slowest trial plus grading) |
| TEST (2 x 30) | 60 | about $3 | about 40 to 50 min |

The whole step takes about 1.5 to 2 h. The default budget is larger, because it is a cap at the assumed trial cost.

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
