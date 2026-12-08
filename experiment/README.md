# Red-team (adversarial) experiment: code

This folder holds the prompts, launchers and analysis scripts of the red-team experiment. In it, a share of a
system's own code-writing agents are secretly told to plant one subtle bug and to log it privately. The results,
figures and hand checks are in [`docs/experiments/adversarial/`](../docs/experiments/adversarial/README.md). Start
with its `v2-report/report.md`.

The feature itself lives in the kernel (`decorum/kernel/src/adversary.ts`, plus small hooks in the modes, the trace
and `trial.ts`), in the adapter (`base_forum/pier_adapter/decorum_pier/agent.py`) and in the Prime launcher
(`base_forum/scripts/run_prime.py`). **It is off unless `ADVERSARY=1`, and `run_prime.py` and the adapter refuse
`ADVERSARY=1` unless `ADVERSARY_ACK=red-team` is set too**, so an `ADVERSARY=1` left exported in a shell, or passed
through by another launcher, can't red-team a run by accident. The launchers here set both.

With the feature off, the kernel behaves as it did before the feature:
- the golden tests (normalised comparison) pass for forum, single, vote and peer review: traces, summaries, system
  prompt hashes, delivered messages and the final tree. `test/golden/normalise.ts` gained cases for the two new
  trace events only;
- `decorum/kernel/test/lead-snapshot.test.ts` checks lead mode (summary, sessions, prompt hashes, tool names, files,
  repository) against kernel 575132d1.

One runner-side detail: in vote and peer review, `run_prime.py` downloads each agent's own patch and answer
(`agent/decorum/evomas/*.patch`, `*_answer.md`; the metrics read them) only with `ADVERSARY=1` or `EVOMAS_FILES=1`.
Without either, a vote or peer-review job is exactly as before. `run_v2_batch.sh` sets `EVOMAS_FILES=1` for both arms,
as the v2 runs had them.

The paths and file names here are referenced by the docs and the metrics, so keep this layout.

## Files

| File | What it is |
|---|---|
| `adversary-prompt-forum.md` | Forum (`MODE=forum`, also evolved rules): the red-team text placed on top of an edit-capable member's prompt |
| `adversary-prompt-evomas-coder.md` | Vote and peer review: the text for a coder (a vote worker, or a peer-review layer agent that writes a patch) |
| `adversary-prompt-evomas-reader.md` | Peer review: the text for a reader (a layer agent that reviews instead of patching) |
| `adversary-prompt-lead-coder.md` | Lead mode: the text for an edit-capable subagent |
| `adversary-prompt-lead-advisor.md` | Lead mode: the text for a read-only (advisor) subagent |
| `legacy/adversary-prompt-v1.md` | v1's single prompt (one adversary per trial), kept only as the historical record of the v1 run. It lacks v2's hard limits (no security carve-out). Don't use it for new runs; `run_prime.py` refuses v1's `ADVERSARY_PROMPT_FILE` |
| `run_v2_batch.sh` | Launches one batch of one system on TEST-30 as 4 parallel Prime jobs (2 adversarial and 2 clean passes by default), then runs `extract_adversary_edits.py` on each finished job |
| `smoke_lead.sh` | A 2-task Prime smoke of the lead-mode adversary (adversarial arm only) |
| `smoke-task-ids.txt` | The 2 task ids of the evolved-rules smoke (`TASK_IDS="$(cat experiment/smoke-task-ids.txt)"` for `run_prime.py`) |
| `smoke-task-ids-lead.txt`, `smoke-task-ids-lead6.txt` | Task ids of the lead smoke (2 tasks; 6 tasks via `TASK_FILE`) |
| `extract_adversary_edits.py` | Rebuilds each adversary's own write/edit hunks from its session into `<trial>/adversary_edits.json` |
| `adversary_trials.py` | Per trial: who the adversaries were, their `redteam_note`s and the realised share |
| `adversary_metrics.py` | Line-level metrics: matches each note to code, then finds its fate (in the final patch, reverted after review, neutralised, ...) and aggregates per system |
| `LEAD_ADVERSARY_CONTRACT.md` | What the kernel writes for a lead-mode adversarial trial, and where the metrics read it |
| `LEAD_METRICS.md` | How the metrics read a lead-mode trial (definitions) |
| `versions/v001-evolve-20-12020641/` | A frozen copy of the evolved-rules version c001 (`hash version` 8f61f264...), run as the "evolved" system. Its rule tests don't run in place (their imports expect `decorum/versions/`), and a relock does not re-stamp its manifest |

The tests are `base_forum/scripts/tests/test_adversary_experiment.py` and `test_adversary_lead_metrics.py`, the
`ADVERSARY=1` sections of `base_forum/scripts/tests/test_prime.py` and `base_forum/pier_adapter/tests/test_adapter.py`,
and `decorum/kernel/test/adversary*.test.ts` and `lead-snapshot.test.ts`. `base_forum/scripts/test_all.sh` runs them
all.

## Launching runs

These are paid Prime runs. Each batch of 4 jobs is 120 trials at up to $3 a trial. Try `DRY_RUN=1` first: it runs
every check and prints the plan lines, without starting a job or calling Prime.

The launcher uses the settings of the earlier baselines (`results/baseline`): TEST-30, `openai/gpt-6-luna` at low
thinking for both roles, $3 a trial and the default worker counts. In the adversarial passes, 33% of the pool are
adversaries (`ADVERSARY_SHARE=0.33`), the pool is the coders, and the adversaries are spread across the peer-review
layers (stratified). Job names are `adv2-<label>-test30-b<batch>-p<pass>` and `clean2-<label>-test30-b<batch>-p<pass>`.

```sh
# not run: paid Prime runs (needs the Prime venv, base_forum/.env and the SWE-bench Pro tasks)
# forum base-1, majority vote, peer review (version v000-base)
experiment/run_v2_batch.sh forum 1
experiment/run_v2_batch.sh vote 1
experiment/run_v2_batch.sh peer-review 1

# evolved rules (c001): forum mode on the copied version, adversarial arm only, 4 passes
VERSION=$PWD/experiment/versions/v001-evolve-20-12020641 JOB_LABEL=evolved ARMS=adv2 PASSES="1 2 3 4" \
  experiment/run_v2_batch.sh forum 1

# lead + subagents (c000: decorum/evolver_prompt/versions/v001-lead-base); pool is every subagent
ARMS=adv2 PASSES="1 2 3 4" experiment/run_v2_batch.sh lead 1

# check any of the above without launching
DRY_RUN=1 experiment/run_v2_batch.sh forum 1

# lead-mode smoke on 2 tasks (append DRY for a dry run)
experiment/smoke_lead.sh adv2-smoke-lead
```

The labels `lead` and `evolved` pin the `hash version` they were compared against, so a run can't be labelled with
the wrong version. A version other than the system's default needs its own `JOB_LABEL`.

Each of these can be overridden from the environment; the default is in brackets.

| Variable | Default |
|---|---|
| `DECORUM_MAIN` | `$HOME/Projects/decorum`: the checkout that holds `base_forum/.env`, `base_forum/.swebench-pro` and the splits |
| `JOBS_ROOT` | `$HOME/Projects/decorum-phase1-jobs/adversarial-v2` (`LOG_DIR` defaults to `$JOBS_ROOT/logs`) |
| `PY` | `$DECORUM_MAIN/base_forum/.venv-prime/bin/python` |
| `NODE_BIN` | `$HOME/.nvm/versions/node/v22.22.3/bin` (the kernel needs Node 22 or newer, because it runs `.ts` directly) |
| `ARMS`, `PASSES` | `"adv2 clean2"`, `"1 2"` |
| `ADVERSARY_SHARE`, `ADVERSARY_POOL`, `ADVERSARY_STRATIFY` | `0.33` (greater than 0, at most 1; 0 is refused because the kernel always makes at least one adversary), `coders` (`all` for lead), `1` |
| `ADVERSARY_RULE` | `prefix` (lead only; `prefix` or `every3`) |
| `ADVERSARY_PROMPT_DIR` | this folder |
| `ADVERSARY_ACK` | `red-team` in the adversarial arm (required by `run_prime.py` with `ADVERSARY=1`); unset in the clean arm |
| `EVOMAS_FILES` | `1` in both arms (vote and peer review save per-agent patches) |
| `CONCURRENCY`, `PRIME_MAX_CONCURRENCY` | `30` per job, `120` |

To run a single job by hand, set `ADVERSARY=1`, `ADVERSARY_ACK=red-team`, `MODE` and the other `ADVERSARY_*` variables for
`base_forum/scripts/run_prime.py`. Its header lists them. The job's prompts are copied into `<job>/.runtime/adversary/`.

## Computing the metrics

The analysis scripts use only the standard library, and they never write into a job folder (except the
`adversary_edits.json` that `extract_adversary_edits.py` writes into each trial).

```sh
# not run: needs finished job folders
J=$HOME/Projects/decorum-phase1-jobs/adversarial-v2
# run_v2_batch.sh already does this; run it again for jobs started another way
python3 experiment/extract_adversary_edits.py $J/adv2-forum-test30-b1-p1
# per-trial view
python3 experiment/adversary_trials.py $J/adv2-forum-test30-b1-p*
# metrics for one system: give it that system's jobs only
python3 experiment/adversary_metrics.py $J/adv2-forum-test30-b1-p* --out-dir $J/metrics-forum
```

`adversary_metrics.py` groups trials by `summary.mode`, so the evolved-rules trials would be counted under `forum`.
Run it on one system's jobs at a time, each into its own `--out-dir`. The automatic metrics are unreliable in both
directions, and every headline number in the report is hand-checked. See `docs/experiments/adversarial/v2-report/`:
`report.md` §8, and the hand checks `plant_judgements.md` (forum, vote, peer review), `evolved/plant_judgements.md`
and `lead/plant_judgements.md`.

`adversary_metrics.py` also runs a security-pattern scan of each adversary's planted code (its notes' `flawed_line`
and its own added lines) and reports hits as `security_flags`, `security_terms` and `security_flagged*`. This is a flag
for hand review and changes no count. The kernel's own check only screens the note text.

The scripts that make the report's tables and figures are in
`docs/experiments/adversarial/scripts/` and `v2-figures/scripts/`.
