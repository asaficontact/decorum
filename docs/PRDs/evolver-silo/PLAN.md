# Evolver_silo: the Evolver on Silo-Bench

Status: built, 2026-12-06, on branch `silo-bench` (from `main` at 59470c4). Free end-to-end runs pass (section 9);
no run with a real model or a real proposer has been made yet (section 10). This file is the interface the code in
`decorum/evolver_silo/` refers to.

## 1. Goal

Run the Evolver (the staged loop of `docs/PRDs/phase-2-evolver/`, with a coding-agent proposer that reads every
earlier trial) on a different benchmark and a different kind of team:

| | Rules Evolver, prompt Evolver | Silo-Bench Evolver |
|---|---|---|
| Benchmark | SWE-bench Pro (one repository, hidden tests) | Silo-Bench (data split over the agents, one exact answer) |
| A trial | the Decorum kernel: a manager or lead and its team of coding agents | one Silo-Bench team run: five peer agents that post, read, wait and finalize over synchronous rounds |
| Passes when | the hidden tests pass | every agent finalized the correct answer |
| What evolves | `rulebook.yaml` and rule files; or `playbook/lead.md` | `rulebook.py` (rules every agent is held to) and `wiring.json` (who may message whom, extra prompt text per agent) |
| Models | provider APIs | any OpenAI-compatible server (a local vLLM server; free), or a scripted stand-in |

It replaces the plain GEPA search of the earlier Silo-Bench experiment (`DECORUM.md` in the Silo-Bench checkout,
"The evolver"): there one model call per proposal saw a few transcript tails; here a proposer session reads the
whole archive, and a candidate must pass stage 0, show the behaviour it predicted, fix a task its parent never
passed and lose almost none of the tasks its parent always passed.

Decisions taken while building (the owner can change any of them):

1. **A clone, not a rewrite.** `decorum/evolver_silo/` is a clone of `decorum/evolver_prompt/` (the arm least tied to
   the kernel), as that arm is a clone of `decorum/evolver/` (`../evolver-prompt/PLAN.md` 4.1). The two existing arms
   are untouched.
2. **Reward is Silo-Bench's own success: 0 or 1.** The loop's classes (`always`, `never`, `flaky`), its acceptance
   rule and `results.json` are built on pass or fail. The partial score stays in every trial's `summary.json`
   (`team.partial_score`) and in `trial.md`; no decision reads it.
3. **Both hooks are on in every trial.** The base version holds no rules and every pair connected, which is the
   plain benchmark. `surface.arm` (`rules`, `topology`, `both`) says which file a run's candidates may change, so
   the two arms of the earlier experiment are two runs of the same code.
4. **The kernel lock stays as the tree's lock.** `results.json` and manifests keep `kernel_sha256` (the contract
   requires it), read from `decorum/evolver/kernel.lock`. What a team run's behaviour depends on is the Silo-Bench
   engine; its hash is recorded in every job (`config.json` `decorum.silo.sha256`) and every trial
   (`summary.json` `silo.sha256`).
5. **Explore runs first.** Of the preregistered protocol's commands, `setup-check`, the order gate, `handover` and
   the finalists commands were brought onto the Silo surface with the test port, and `preflight`, `calibrate`,
   `promote` and the replay (`try-proposer.sh`) in the third pass; only `make_splits.py` is still the prompt
   arm's; section 8.

## 2. A Silo version

```
<versions>/<name>/
  rulebook.py     up to 8 rules (Silo-Bench src/rules.py): @rule(applies_to, max_blocks, statement, message) + a check
  wiring.json     {"edges": [[a, b], ...], "prompt_changes": {"<agent>": "..."}, "note": "..."} (src/wiring.py)
  manifest.json   contracts/manifest.schema.json, as every version's
```

- `hash version` covers `rulebook.py` and `wiring.json`, framed as the contract frames a version's entries
  (`loop/hashes.py`, the reference implementation's own functions). The kernel's `main.ts hash version` covers
  other entries, so it is not used.
- `decorum/evolver_silo/new_version.sh <parent> <name> [--dest <versions dir>]` has the command line and exit codes
  of phase 1's (`contracts/cli.md` section 2); `silo/new_version.py` does the work, standard library only.
- The root is `decorum/evolver_silo/versions/v000-silo-base` (`parent: null`): an empty rulebook, all ten pairs.
- A manifest change entry names the file it changes: component `rule` and key `rulebook.py` or
  `rulebook.py:<rule name>`; component `prompt` and key `wiring.json` or `wiring.json:<part>`. (The contract's
  component list is closed, so the wiring uses `prompt`.)

## 3. A trial, a task, a dataset

- **The bridge** is one module in the Silo-Bench checkout, `src/decorum_bridge.py`: `trial <job.json>` runs one team
  under a version's two files and writes the trace; `check <version> --out <dir>` is the stage 0 gate; `hash`
  prints the engine hash; `task-text <instance>` prints what the agents are asked. `silo/bridge.py` starts it: the
  checkout is `SILO_BENCH_DIR`, else the folder this repository was cloned into; its Python is `SILO_PYTHON`, else
  the checkout's `.venv`, else `uv run --project <checkout> python`.
- **The launcher** is `silo/run_silo.py`, behind `evaluate.sh --backend local`. It follows the launcher contract
  (`contracts/cli.md` section 7: `VERSION`, `DATASET`, `TASK_IDS`, `CONCURRENCY`, `RULE_MODE`, `JOBS_DIR`,
  `JOB_NAME`, `MODE=silo`, `DRY_RUN`, the stop file, exit 3) and writes trial folders in the launcher layout
  (`layouts.md` section 8), so `collect.py` scores them as it scores Pier's. The team's model comes from
  `AUTHORITY_MODEL` (`<provider>/<model>`; `local/<served model>` or `scripted/scripted`) and `SILO_*` variables
  (its header lists them); the run's `trials` block sets them (`proposer.TRIAL_SETTINGS`).
- **A trial folder's `agent/decorum/`** holds `summary.json` (what happened: `team` has success, partial score,
  rounds, messages by pair, blocks by rule and by pair, replies the engine could not read, failure labels; it holds
  no task data and no answer), `transcript.jsonl` (one line per action), `rule_log.jsonl` (one line per block by a
  rule), `sessions/agent-<i>/agent-<i>.jsonl` (prompt, replies, tool results) and `case/` (the engine's files, with
  the expected answers: never copied into evidence).
- **Scoring** (`collect.py`): reward 1 when `team.success`; a rule whose check raised makes the trial
  `rule_invalid`; a run cut off by an unreachable model server is `infra_invalid` (`model_api`) and is re-run under
  `--retry-infra`; `--rule-mode all=describe_only` shows the rules' statements without enforcing them.
- **Cost**: tokens times `SILO_USD_PER_MTOK_IN` / `_OUT`; 0 without prices, and a 0 is then the trial's real cost.
- **`results.json`** has the contract's shape (`results.schema.json`) with two values outside its closed lists,
  because the lists are the kernel's and the contract is hash-locked: `mode` is `silo`, and the thinking setting is
  `on` (the model server's deployed setting) or `off`. The loop's own check of a results file accepts both.
- **`scripted/scripted`** runs the real engine and hooks with a stand-in for the model that calls no server (agents
  message two peers, read, submit). `--scripted-pass-rate` is the share of teams that submit the right answer. It
  checks the pipeline; it is never a result.
- **A task** is one generated instance, `<task type>_s<generator seed>`. Its folder under the task root
  (`SILO_TASKS_DIR`, else `decorum/evolver_silo/tasks/`, git-ignored) holds `instruction.md` (what the agents are
  asked; no agent's data, no answer, and none of the benchmark's metadata that the agents never see) and
  `instance.json`. The leak scan (G0.7) reads that text without the few lines this arm adds around the benchmark's
  own (`dataset_file.benchmark_text`). The benchmark's stock sentences, which many task types share, are still
  task text to the scan: a candidate that repeats eight words of one in a row is rejected (`leak_task_text`).
- **A dataset file** keeps the format of `layouts.md` section 6 with `benchmark: silobench`; `task_meta` keeps its
  three keys: `repo` is `silo-bench/<task type>`, `language` the paradigm, `patch_lines` the number of agents.
  `silo/make_datasets.py --sets <sets.json>` writes `splits/evolve-<n>.json` (the search's `training` set),
  `validation-<n>.json`, `test-<n>.json` (`final_check`) and `heldout-<n>.json` (`held_out`: held-out task types,
  for the reported result only) and the task folders.

## 4. Stage 0

| Step | Check | Code |
|---|---|---|
| G0.3 | the child differs from the parent | `no_change` |
| G0.1 | `out/proposal.md` and `out/check_plan.json` exist and parse | `missing_output` |
| G0.2 | nothing changed outside the child | `outside_child` |
| G0.4 | only the arm's files and `manifest.json` differ (`gates.editable`) | `forbidden_file` |
| G0.5 | at most `limits.changed_lines` (120) lines changed and `limits.version_bytes` (12000) bytes, both files together | `too_many_lines`, `version_too_large` |
| G0.6 | both files exist, UTF-8; the manifest names every file changed, with a `what` and a `why` | `version_invalid` |
| G0.6 | the host's check (`src.decorum_bridge check`): Silo-Bench's validators accept the two files | `rulebook_invalid`, `wiring_invalid` |
| G0.6 | then a scripted team run under the child ends without a rule error, in time (`stage0.smoke`, on by default) | `smoke_failed`, `smoke_timeout` |
| G0.7 | no added line holds task text, a task id or a task type name | `leak_*` |
| G0.8 | the check plan (section 5) | `check_plan_invalid` |
| G0.9 | the proposal's six headings | `proposal_incomplete` |

The proposer can run the validators itself: `silo/check_version.py <version folder>` is exported into its
workspace with Silo-Bench's `src/rules.py` and `src/wiring.py`. A check that cannot run at all (no Silo-Bench
checkout, no Python with its packages) is the host's environment: it stops the run (exit 2) instead of rejecting
the candidate.

## 5. Behaviour signature (`loop/behaviour.py`)

A check plan's `expected` is one of, with exactly one bound (`min_count` >= 1, or `max_count` 0):

```json
{"metric": "rule_blocks",   "rule": "hear_before_finalize", "min_count": 1}
{"metric": "wiring_blocks", "from": 0, "to": 3,             "min_count": 1}
{"metric": "messages",      "from": 4, "to": 0,             "max_count": 0}
{"metric": "actions",       "action": "read",               "min_count": 10}
```

All four are counted from `summary.json` `team` alone (`blocks.by_rule`, `blocks.by_pair`, `messages.by_pair`,
`actions`). CP-7 (new against the parent), the canary's activation and the acceptance rule's "fix with the
signature" apply unchanged.

## 6. The proposer's workspace (`loop/workspace.py`)

`repo/decorum/versions/` (parent, child, base); `repo/decorum/evolver_silo/guides/` (five guides and the map);
`new_version.sh` and `silo/check_version.py` with the modules they import; `repo/decorum/evolver/contracts/` and
`kernel.lock`; `repo/silo-bench/` (copies of `src/rules.py`, `src/wiring.py`, `src/transcript.py`, `src/vote.py`,
`src/utils/metrics.py`, `src/utils/prompts.py`, `decorum_rules.py`, `prompts/agents_profile.md` from the Silo-Bench
checkout: enough to validate a version and to replay a transcript into the views a check saw); beside it
`evidence/`, `out/`, `tmp/`, `TASK.md`, `render_session.py`, `behaviour.py`. No kernel, no prompt frames, no
`check.sh`. The container mounts no package folder. An attempt folder in the evidence holds `attempt.json`,
`trial.md`, `summary.json`, `transcript.jsonl`, `rule_log.jsonl` and `sessions/`.

## 7. What changed against the prompt arm, by module

| Module | Change |
|---|---|
| `silo/` (new) | `run_silo.py`, `bridge.py`, `new_version.py`, `check_version.py`, `make_datasets.py` |
| `loop/paths.py` | own `new_version.sh`, `versions/`, `tasks/`, `silo/`; `silo_bench_dir()` |
| `loop/hashes.py` | `hash_version` over `rulebook.py` and `wiring.json` |
| `loop/dataset_file.py` | benchmark `silobench`, its task root and `instance_file` |
| `collect.py` | mode `silo`; `local` starts `run_silo.py`; no Prime (its resume paths removed); faux copies `loop/tests/fixtures/trial-silo`; `rule_errors` counted; one model for the team; trials naming different Silo-Bench engines (`summary.silo.sha256`, the job's `decorum.silo`) are refused, not combined |
| `loop/backend.py` | stage 0 check through the bridge; the call timeout from `eval.trial_wall_clock_sec` |
| `loop/gates.py`, `select.py` | section 4; `Stage0Inputs.editable`; CP-4 is "the arm's file changed" |
| `loop/behaviour.py` | section 5; `profile`, `describe`, `set_count` |
| `loop/decisions.py` | the activity table's measures; the arm passed to stage 0 |
| `loop/digest.py`, `render_session.py` | evidence of a team run (`trial.md`: signals, rules, wiring, agents, rounds); no code-change reconstruction, no test output |
| `loop/workspace.py`, `proposer.py`, `proposer_prompt.md`, `guides/` | section 6; `trials` block keys for the model server; the task text |
| `loop/explore.py`, `evolve.py`, the wrapper scripts | `--model`, `--api-base`, `--arm` and the other team flags; `--proposer-model`; no Node, SWE-bench or Prime set-up; no clean copy of the checkout for stage 0 |
| `loop/credits.py` | the proposer's key as before; the team's model server must answer `GET /models` |
| the team's key | one variable, `SILO_API_KEY`, whatever the provider; `env:NAME` is followed to the key it names by the launcher, the credit check and the proposer's environment check; a run whose team and proposer hold one key gets `proposer.allow_shared_trial_key` and a warning at the start (`explore.share_one_key`) instead of a refusal at the first proposer session |
| `loop/explore_finalists.py` | conditions `silo-evolved` and `silo-base`; the splits found under `splits/`; no per-trial money cap |
| `loop/fake/` | the Silo fixture trial; patches that add a rule; activations are behaviour signatures with a count; a rule-invalid trial (`rule_invalid_on`, code `V`; the faux rewards entry `rule_error`) |
| `silo/make_datasets.py --lock`, `loop/preflight.py`, `loop/order_gate.py` | the splits lock names Silo-Bench's frozen split (`split_sha256` of `sets.json`); preflight checks it and the preregistration's statement of it; both order-gate signatures carry the engine hash `silo_sha256`, compared with the bridge's `hash` |
| `loop/proposer.py`, `loop/workspace.py` | no kernel: no `DECORUM_NODE_MODULES`, no kernel packages or mount; the Q-E4-10 probe writes to the guides, the evolver and the parent version |
| `loop/configs/*.yaml` | `eval.mode: silo`, `eval.trial_wall_clock_sec`, `limits.version_bytes`, `surface.arm`, the base version |

## 8. Not ported

Brought onto the Silo surface with the test port (2026-12-06), tested on the fakes and on the stand-in or real
bridge, never yet run with a real model or proposer:

- `setup_check.py`: part (a) on the fakes in a temporary tree (with this arm's base and `new_version.sh`); part (b1)'s
  dry run, in which the session adds one rule to `v001-example` made from `v000-silo-base`
  (`docs/PRDs/evolver-silo/dry-run-task.md`), then the host's stage 0 check of it and one team run; on a real
  backend parts (b1) and (b2) need the Silo-Bench checkout; part (c) is refused (no comparison rulebook).
- `order_gate.py`: this arm's own `docs/PRDs/evolver-silo/preregistration.md` (template
  `preregistration-template.md` beside it); the tag `phase1-m6a` and `kernel.lock` as the tree's lock (decision 4).
- `finalists.py` (`evolve.py finalists`, `test`, `report`): VALIDATION and TEST in silo mode with every rule enforced;
  the arms are the winner and the base; T10 lists the evolved files' manifest changes, T11 the teams' behaviour
  (`decisions.behaviour_rows`); a version's run limits are not compared (a Silo version holds none).
- `handover.py`: the noise run's bundle with the Silo behaviour table; no `c-hand` author.

Brought over in the third pass (2026-12-07), tested on the fakes and the stand-in bridge:

- `silo/make_datasets.py --sets <sets.json> --lock` writes `splits/splits.lock.json` once: Silo-Bench's
  `split_sha256`, the SHA-256 of `sets.json`, the task types, the generator seeds, `--limit`, the script's commit and
  each dataset file's name, hash and size. It refuses a `sets.json` without a frozen split, `--only`, and a second lock.
- `preflight.py`: the lock must name a Silo-Bench split (64-hex `split_sha256` and `sets_sha256`) and
  `preregistration.md` must state that `split_sha256`.
- `order_gate.py`: signatures 1 and 2 carry `silo_sha256`; the gate refuses a signature whose value is not the
  bridge's `hash` of the Silo-Bench engine, or when the hash cannot be read.
- `promote.py` speaks of Silo versions beside `v000-silo-base`; `calibrate.py` needed no change (tested on fake Silo
  team runs).
- Prime is gone: `backend: prime` is refused by the configuration check, and the Prime branches of `collect.py`,
  `explore.py`, `explore_finalists.py` and `supervise.py` are removed.
- `replay.py` (`try-proposer.sh --run <earlier run>`) replays an earlier run of this arm, the owner's choice
  (2026-12-07), into one proposer round up to the end of stage 0. The earlier run is any run whose noise run is
  complete (`task_classes.json`), e.g. an explore run started with `--rounds 0`; it is only read. Each of its noise
  calls (`noise-1` .. `noise-<n>`, as many as its configuration and `host/explore/base.json` make) becomes the
  replay's call of the same name: the recorded trial of each task and attempt is copied, and collect.py's combine
  checks run on it (version, rule mode, the team's models and thinking from that call's `results.json`, limits,
  the Silo-Bench engine). The configuration is the earlier run's (`--config` gives another) with the replay's
  proposer (`fake`, `stub-container`, `claude`, `codex`); `host/explore/` (the base calls' shape, the round
  settings) is copied. Then parent selection, one proposer session and stage 0 with Silo-Bench's check; the replay
  stops before the canary or the full pass and before a repair turn. No team run runs again; only the proposer's
  session can cost money.

Still the prompt arm's logic: `make_splits.py` (SWE-bench Pro splits; this arm's splits come from
`silo/make_datasets.py`).

## 9. Tests

- The suite in `loop/tests/` was cloned from the prompt arm and ported file by file: a test that passed on the Silo
  surface was kept, a test whose subject still exists here was rewritten to the Silo surface, and a test whose
  subject is gone was deleted. `HANDOFF.md` in this folder records every deletion and replacement and every change
  outside the tests. Whole files replaced: `test_e6_faux_kernel.py` by `test_e6_faux_engine.py`, `test_fake_lead.py`
  by `test_fake_silo.py`; deleted: `test_digest_changes.py` (the code-change reconstruction is gone).
- The arm's own tests: `test_silo_*.py` (the evidence digest, the keys, the launcher and collector, the gates and
  signatures), `test_fake_silo.py` (the fake backend and proposer on the Silo fixture trial).
- Markers: `needs_silo_bench` runs Silo-Bench's bridge or engine with the scripted stand-in, no model
  (`test_silo_launch.py`, `test_e6_faux_engine.py`, `test_e7_real_gate.py`, the engine form of `test_e6_parity.py`);
  it is deselected unless a Silo-Bench checkout and a Python for it are named (`SILO_BENCH_DIR`, `SILO_PYTHON`).
  `needs_m6a` (`test_e7_real_lock.py`: phase 1's real lock) runs whenever the tag is an ancestor of HEAD, as it is
  on this branch. `sim_full` is run by hand.
- Parity (Q-E6-6, `test_e6_parity.py`): the `six_rounds` scenario reaches the same outcomes, scores, decisions and
  `history.md` on the fake backend and on the faux backend, with the faux trial taken from the fixture and with
  `DECORUM_FAUX_TRIAL=engine` (each faux trial a real scripted team run under the version, the rewards file still
  deciding the reward; `test_e6_faux_engine.py`). The engine form runs Silo-Bench's validators at stage 0, which the
  fake does not, so the scenario's versions must be valid Silo versions.
- One key for the team and the proposer: `test_silo_keys.py` (the warning and `proposer.allow_shared_trial_key`, and
  `SILO_API_KEY=env:NAME` followed to the key it names).
- Run one file at a time (`base_forum/scripts/test_all.sh evolver-silo` runs them all in one process, about 40
  minutes). Silo-Bench side: `tests/test_decorum_bridge.py` in the Silo-Bench checkout.
- Free end-to-end proofs (run from a checkout where the arm's files are committed, since a workspace is exported
  with `git archive`):
  - the loop alone: `evolve-start.sh --dataset loop/tests/fixtures/datasets/silo-fixture-6.json --backend fake
    --proposer fake` (with `SILO_TASKS_DIR=decorum/evolver_silo/loop/tests/fixtures/silo-tasks`: six Silo-Bench
    tasks, two of each paradigm, made from the benchmark's `<type>_n5.json`; the tests keep the SWE-bench-shaped
    `fixture-20`);
  - with real team runs and no model: a dataset made by `silo/make_datasets.py --instances`, then `evolve-start.sh
    --dataset <it> --model scripted/scripted --scripted-pass-rate 0.55 --backend local --proposer fake`, once with
    `--arm topology` and once with `--arm rules`. The fake proposer's patch adds a rule to `rulebook.py`, so the
    topology run's child stops at stage 0 with `forbidden_file` and the rules run's child gets a full pass of team
    runs. Last run 2026-12-07: all three audits pass (`HANDOFF.md`, "When the tests are done").
  - the replay: `try-proposer.sh --run <a base-only run (--rounds 0) of the scripted team> --proposer fake`. The
    replayed noise calls equal the earlier run's; with `--arm rules` the child passes Silo-Bench's stage 0 check,
    with `--arm topology` it stops at stage 0 with `forbidden_file`, as a real round's would. `test_replay.py`
    replays a fake-backend run with the stand-in bridge.

## 10. Before a real run

1. Commit the branch (a run records `harness_commit` and exports the guides at it).
2. On the machine that runs the loop: this checkout; the Silo-Bench checkout with its packages; the model
   server(s); Docker for the proposer and its image (`docker build -t decorum-proposer-silo:latest
   decorum/evolver_silo/loop/container`); the proposer's key in `ENV_FILE` (`OPENAI_API_KEY`).
3. `silo/make_datasets.py --sets <the frozen sets.json> --lock` for the splits, the task folders and the splits lock;
   for a preregistered run, `preregistration.md` states the lock's `split_sha256`, both signatures carry `silo_sha256`
   (`python -m src.decorum_bridge hash` in the Silo-Bench checkout), and `evolve.py preflight` passes.
4. A scripted run of one round on the real splits (free), then `--rounds 0` with the real model to see the base
   pass and its time per team run, then `evolve-supervise.sh`.

Open points for the owner: whether 0/1 success is the reward to optimise (decision 2); whether the first runs are
one arm each (`--arm rules`, `--arm topology`) as in the earlier experiment, or `both`; the proposer's model (the
default is Codex on `gpt-6.2-sol`; `--proposer-model gpt-6-luna` with its prices is supported but untried).
