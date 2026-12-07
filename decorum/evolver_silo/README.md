# decorum/evolver_silo: the Evolver on Silo-Bench

The Evolver's loop and its coding-agent proposer, retargeted from the Decorum kernel on SWE-bench Pro to team runs of
[Silo-Bench](https://github.com/jwyjohn/acl26-silo-bench): five peer agents, each holding one slice of the data, that
post, read, wait and finalize over synchronous rounds. What evolves is how the team works together:

- `rulebook.py`: up to eight rules every agent is held to (an action a rule's check refuses is blocked);
- `wiring.json`: which pairs of agents may message each other, and extra prompt text for some agents.

A trial passes when every agent finalized the correct answer. The design, the decisions taken and what is not
ported are in `docs/PRDs/evolver-silo/PLAN.md`. This folder is a clone of `decorum/evolver_prompt/`; the rules
Evolver and the prompt Evolver are untouched by it.

Status (2026-12-06): the free end-to-end runs below pass. No run with a real model or a real proposer has been made.

## What you need

- **The Silo-Bench checkout** with `src/decorum_bridge.py` (the DECORUM working copy; the bridge runs one team under
  a version and validates a version). It is `SILO_BENCH_DIR` (`--silo-bench-dir`), else the folder this repository
  was cloned into. Its Python is `SILO_PYTHON` (`--python`), else the checkout's `.venv/bin/python`, else
  `uv run --project <checkout> python`.
- **A model server** with an OpenAI-compatible API for the team (`--model local/<served model name> --api-base
  http://host:port/v1`, several addresses separated by commas). The key is read by name from `SILO_API_KEY` (the
  environment, else `ENV_FILE`); a local server needs none. `SILO_API_KEY=env:NAME` means "the key is the variable
  `NAME`", so one key need not be written twice.
- **For a real proposer**: Docker, the image (`docker build -t decorum-proposer-silo:latest
  decorum/evolver_silo/loop/container`) and the proposer's key (`OPENAI_API_KEY`) in `ENV_FILE`. `ENV_FILE` defaults
  to `decorum/evolver_silo/.env`, else `base_forum/.env`.
- Python 3.11 or later with `pyyaml` (the wrapper scripts use `uv` when there is one). Node is not needed.
- The arm's files must be **committed** in the checkout a run starts from: a run records the commit and exports the
  proposer's workspace from it with `git archive`.

## Datasets

A task is one generated instance, `<task type>_s<seed>`. From the frozen instance sets of the Silo-Bench search
(`sets.json`, written by `python -m src.evolve_sets` in the Silo-Bench checkout):

```sh
# on the machine that holds the instances; --path-map when sets.json names container paths
decorum/evolver_silo/silo/make_datasets.py --sets /work/instances/evolve
```

writes `splits/evolve-<n>.json` (the `training` set), `validation-<n>.json`, `test-<n>.json` (`final_check`) and
`heldout-<n>.json` (`held_out`: held-out task types, for the reported result only), and one folder per instance under
`tasks/` (`instruction.md`: what the agents are asked, without data or answer; `instance.json`). Both folders are
git-ignored. For a preregistered run add `--lock`: it also writes `splits/splits.lock.json`, once (the Silo-Bench
split it was made from, `split_sha256`, and each dataset file's hash), which `evolve.py preflight` and the order gate
check. For a smoke dataset from the benchmark's own files:

```sh
decorum/evolver_silo/silo/make_datasets.py --instances ../benchmarks/I-01_n5.json ../benchmarks/I-02_n5.json --name smoke-2
```

## One evaluation

```sh
# free: the real engine and hooks, a scripted stand-in for the model
AUTHORITY_MODEL=scripted/scripted decorum/evolver_silo/evaluate.sh v000-silo-base \
    decorum/evolver_silo/splits/smoke-2.json --backend local --no-manifest-write --out /tmp/eval-smoke

# a real model server (team runs on a local server cost nothing)
AUTHORITY_MODEL=local/<served model> SILO_API_BASE=http://127.0.0.1:8101/v1 SILO_MAX_ROUNDS=30 \
    decorum/evolver_silo/evaluate.sh v000-silo-base decorum/evolver_silo/splits/evolve-20.json \
    --backend local --concurrency 4 --attempts 2 --no-manifest-write --out <folder>
```

`evaluate.sh` has the flags and exit codes of `decorum/evolver/evaluate.sh` (`contracts/cli.md` section 5), with
`--mode silo` (the only mode) and backends `local` (the launcher `silo/run_silo.py`, whose header lists every
`SILO_*` setting) and `faux` (copies of a fixture trial; with `DECORUM_FAUX_TRIAL=engine`, a real scripted team run
of the Silo-Bench engine under the version, so its rules run, with the rewards file still deciding the reward).
`--rule-mode all=describe_only` shows the rules'
statements to the agents without enforcing them. Each trial's trace is in `<out>/jobs/<job>/<trial>/agent/decorum/`
(`summary.json`, `transcript.jsonl`, `rule_log.jsonl`, `sessions/`).

## An explore run

```sh
# 1. the base only: two passes of the plain team on the evolve split; read the time per team run in the report
decorum/evolver_silo/evolve-start.sh --dataset evolve-20 \
    --model local/<served model> --api-base http://127.0.0.1:8101/v1,http://127.0.0.1:8102/v1 \
    --max-rounds 30 --temperature 1.0 --top-p 0.95 --top-k 20 --max-tokens 8192 --context-limit 17408 \
    --runs-per-endpoint 4,6 --slots-dir /work/runs/.slots \
    --arm rules --base-passes 2 --full-attempts 2 --parallel 10 --rounds 0 \
    --proposer codex --proposer-model gpt-6-luna --trial-cost-usd 0.01

# 2. the rounds, unattended: resumed after a crash, stopped after 4 rounds in a row without an accepted child;
#    --then-finalists runs step 3 when the rounds end normally
decorum/evolver_silo/evolve-supervise.sh --run decorum/evolver_silo/runs/explore-<stamp> --rounds 10 \
    --full-attempts 2 --then-finalists
tail -f decorum/evolver_silo/runs/explore-<stamp>/host/explore/supervisor.log

# 3. the top 3 accepted versions on the validation split (2 passes each), the best once on the test split with the
#    base beside it
decorum/evolver_silo/select-and-test.sh --run decorum/evolver_silo/runs/explore-<stamp> --parallel 10 --dry-run
decorum/evolver_silo/select-and-test.sh --run decorum/evolver_silo/runs/explore-<stamp> --parallel 10
```

- `--arm rules` lets a candidate change `rulebook.py` only, `--arm topology` `wiring.json` only, `--arm both`
  (the default) either. One run is one arm.
- A round is: select a parent, one proposer session, stage 0 (free checks, section 4 of the plan), the child's full
  pass with five sentinel runs of the parent beside it, the decision. `report/summary.md` and `report/round-<n>.md`
  in the run folder are rebuilt after every command; the continue command is printed last.
- **Money.** Team runs on your own server are free and recorded as $0. The proposer session is paid: at most
  `--proposer-cap-usd` (10) each. `--trial-cost-usd` (0.10) is an assumed cost per team run: it sizes the stage caps,
  the reserve a round needs and the default budget, so give a small figure for a free model. With prices for the
  team's model (`--usd-per-mtok-in/out`) the cost recorded is tokens times those prices (cached input is not
  discounted, so it is an upper bound).
- **The proposer's model.** The default is Codex on `gpt-6.2-sol` ($4 / $15 per million tokens). `--proposer-model
  gpt-6-luna` uses the prices the owner gave ($0.10 / $0.50); another model needs `--proposer-usd-in` and
  `--proposer-usd-out`. The Codex CLI has not been run with `gpt-6-luna` here yet.
- **The team on a paid API.** Any OpenAI-compatible server works as the team's model (`--model openai/<model>
  --api-base https://api.openai.com/v1`, the key in `SILO_API_KEY`, `--extra-body '{"service_tier": "flex"}'` for
  the flex tier). Two test runs on 2026-12-06 found that `gpt-6-luna` does not write Silo-Bench's text tool calls
  (no agent sent a message or submitted an answer), so a team on that model first needs native function calling in
  Silo-Bench's model client (`src/utils/llm.py`).
- **One key for the team and the proposer.** The proposer session is normally refused a key the team runs spend.
  When `SILO_API_KEY` and the proposer's key are the same key (written twice, or `SILO_API_KEY=env:OPENAI_API_KEY`),
  `evolve-start.sh` finds that before anything is paid, prints a warning and sets
  `proposer.allow_shared_trial_key`, so the run goes on with the proposer holding that key. Use two keys (for
  example two OpenAI project keys) to keep the separation.
- **Before each round** the proposer's key is checked with one tiny request and each model server must answer
  `GET /models`; a refused key, an account with no credits or a server that does not answer stops the run (exit 2)
  before anything is spent.
- **Time.** A round lasts as long as its slowest team run, and a full pass is tasks x attempts runs at `--parallel`
  at once. `--trial-timeout-sec` (21600) ends a run that hangs.
- `--parallel` plus the five sentinels is how many team runs are in flight; each is five agents. Keep it within
  what the model servers hold (`--runs-per-endpoint` enforces a number per server across every runner that shares
  `--slots-dir`).

Free runs of the same commands:

```sh
# the loop alone: fake trials on six Silo-Bench tasks (two of each paradigm, five agents), the fake proposer
# (which adds one rule)
SILO_TASKS_DIR=decorum/evolver_silo/loop/tests/fixtures/silo-tasks decorum/evolver_silo/evolve-start.sh \
    --dataset decorum/evolver_silo/loop/tests/fixtures/datasets/silo-fixture-6.json --backend fake --proposer fake

# real team runs with the scripted stand-in, the fake proposer: the launcher, the bridge, the stage 0 check and
# the evidence all run for real
decorum/evolver_silo/evolve-start.sh --dataset smoke-2 --model scripted/scripted --scripted-pass-rate 0.55 \
    --max-rounds 12 --backend local --proposer fake --base-passes 2 --full-attempts 2

# one proposer round on an earlier run's noise trials, up to the end of stage 0: no team run runs again (start the
# earlier run with --rounds 0 for the base pass only); --proposer claude, codex or stub-container for a real session
decorum/evolver_silo/try-proposer.sh --run decorum/evolver_silo/runs/<earlier run> --proposer fake
```

`try-proposer.sh` uses the earlier run's configuration and its calls' team models; collect.py's combine checks run
on every replayed trial (another version, team model or Silo-Bench engine is refused). The report is
`runs/replay/<stamp>/report/report.md`; the earlier run is not changed.

## What is here

- `evaluate.sh`, `collect.py`: the evaluation command. `new_version.sh`: a child version from a parent.
- `evolve-start.sh`, `evolve-continue.sh`, `evolve-supervise.sh`, `select-and-test.sh`: explore runs.
- `silo/`: `run_silo.py` (the launcher), `bridge.py` (how the Silo-Bench checkout is called), `make_datasets.py`,
  `new_version.py`, `check_version.py` (the validators, for a person or the proposer).
- `loop/`: the loop (with `fake/`, `configs/`, `container/`, `tests/`). `loop/paths.py` builds every path:
  `paths.OWN` is this folder, `paths.SHARED` is `decorum/evolver` (`kernel.lock`, `contracts/`).
- `versions/v000-silo-base/`: the root version (no rules, every pair connected). `guides/`: what the proposer reads.
- `runs/`, `splits/`, `results/`, `tasks/`: git-ignored, this arm's own.

## Separate defaults

- Workspace root `~/decorum-evolver-silo-work` (`--workspace-root`).
- Docker names `decorum-proposer-silo-*`, `decorum-net-silo-*`, `decorum-egress-silo-*`, `decorum-probe-silo-*`.
- The host evaluation lock `~/.decorum/evaluate.lock` is shared with the other arms on purpose: one evaluation
  window at a time on a machine. Give a run its own with a copy of `loop/configs/pilot.yaml` whose `eval.lock_path`
  differs (`evolve-start.sh --config`).

## Not ported

`setup-check`, the order gate, `preflight`, `calibrate`, `promote`, `handover` and the finalists commands
(`finalists`, `test`, `report`) are on the Silo surface and tested on the fakes and the stand-in bridge, but have not
run for real. The order gate's signatures carry the Silo-Bench engine hash (`silo_sha256`). There is no Prime backend.
`try-proposer.sh` replays an earlier run of this arm (below). Still the prompt arm's: `make_splits.py` (this arm's
splits come from `silo/make_datasets.py`); see section 8 of the plan.

## Tests

`base_forum/scripts/test_all.sh evolver-silo` runs `decorum/evolver_silo/loop/tests` in its own pytest process (the
package is also named `loop`); the whole suite takes about 40 minutes, so during work run one file at a time:

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --with pytest --with jsonschema --with pyyaml -- \
  python -m pytest decorum/evolver_silo/loop/tests/test_fake_silo.py -q -p no:cacheprovider -m "not sim_full"
```

- The suite was cloned from the prompt arm and ported file by file (kept where it passed, rewritten where its
  subject exists here, deleted where it does not); `docs/PRDs/evolver-silo/HANDOFF.md` lists every deleted and
  replaced test.
- Tests marked `needs_silo_bench` run Silo-Bench's bridge or engine with the scripted stand-in (no model): set
  `SILO_BENCH_DIR` and `SILO_PYTHON` (a Python with Silo-Bench's packages, outside the checkout), or they are
  deselected. Among them is the engine form of the parity test (`test_e6_parity.py`: the fake and faux backends
  agree when every faux trial is a real scripted team run, `DECORUM_FAUX_TRIAL=engine`).
- `test_silo_keys.py` covers one key for the team and the proposer (the warning and
  `proposer.allow_shared_trial_key`).
- Most loop tests use the SWE-bench-shaped `fixture-20` dataset (made-up ids and text) and the Silo fixture trial;
  `loop/tests/fixtures/datasets/silo-fixture-6.json` with `silo-tasks/` is a real Silo-Bench dataset for the free
  fake run above.
- Silo-Bench's own side: `tests/test_decorum_bridge.py` in the Silo-Bench checkout.
