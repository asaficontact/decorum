# decorum/evolver_prompt: the prompt Evolver

A clone of the rules Evolver's team code (`decorum/evolver/`), made so that a second arm can evolve only the lead
agent's system prompt (`playbook/lead.md`) instead of the rulebook and rule files. The plan is
`docs/PRDs/evolver-prompt/PLAN.md` (section 4).

Status: step 4.2, the surface changes, in progress. Done here: the base version, the evidence (digest) for lead-mode
trials, the guides, the proposer prompt and the workspace of the prompt surface. Nothing here changes the rules
Evolver.

## The prompt surface

- **What evolves**: only `playbook/lead.md` of a version folder (and its `manifest.json`: one change
  `{component: "prompt", key: "playbook/lead.md"}`). Trials run in kernel `--mode lead`: one lead agent with the full
  coding tools that delegates to subagents with `spawn_subagent` (fresh or fork) and `message_subagent`.
- **Base version**: `versions/v001-lead-base/` = `decorum/versions/v000-base` unchanged plus `playbook/lead.md`
  (`docs/PRDs/evolver-prompt/lead.base.md`). Kept outside `decorum/versions/` so the rules gate never sees it. The
  run's root comes from `eval.base_version` (default this folder's `v001-lead-base`; `workspace.base_version_dir`).
- **Evidence** (`loop/digest.py`): an attempt copies `summary.json` and one session per agent
  (`sessions/<agent>/<agent>.jsonl`, `lead` and `sub-N`); `trial.md` shows signals, the delegation table, the lead's
  timeline, each subagent's tasks, commands and edits, and the final change; the failure digest, candidates table,
  `task_classes.json` and the activity table show behaviour counts (`loop/behaviour.py`).
- **Check plan**: `expected` is a behaviour signature (`metric` `spawns` or `commands`; PLAN 4.3).
- **Proposer**: `loop/proposer_prompt.md` (limits `limits.prompt_bytes`, `limits.changed_lines`); its workspace
  exports the kernel, the prompt frames, the contracts, this clone's `guides/`, `render_session.py` and
  `behaviour.py`; no `check.sh`, no rule reference pages.

## What is here

- `evaluate.sh`, `collect.py`, `evolve-start.sh`, `evolve-continue.sh`, `try-proposer.sh`: the same commands as in
  `decorum/evolver/`, run from this folder.
- `loop/`: the loop package (with `tests/`, `fake/`, `configs/`, `container/`). `loop/paths.py` builds every path:
  `paths.OWN` is this folder, `paths.SHARED` is `decorum/evolver`.
- `runs/`, `splits/`, `results/`: git-ignored, this clone's own (never the rules Evolver's).
- `versions/v001-lead-base/`: the base version of the prompt surface; `guides/`: the proposer's guides.

## What it shares with `decorum/evolver` (for now)

Phase 1's files are not copied; the clone reads them from `decorum/evolver/`:
`kernel.lock`, `contracts/`, `check.sh`, `new_version.sh` and `hook-requests/`. The guides are this clone's own
(`guides/`, `paths.GUIDES_REL`).

## Separate defaults

- Workspace root `~/decorum-evolver-prompt-work` (the configs; replay's `--workspace-root`).
- Docker names `decorum-proposer-prompt-*`, `decorum-net-prompt-*`, `decorum-egress-prompt-*`,
  `decorum-probe-prompt-*`; default image tag `decorum-proposer-prompt:latest`
  (`docker build -t decorum-proposer-prompt:latest decorum/evolver_prompt/loop/container`).
- The host evaluate lock (`eval.lock_path`, `~/.decorum/evaluate.lock`) stays shared on purpose: one host, one
  evaluation at a time.

## Tests

`base_forum/scripts/test_all.sh evolver-prompt` runs `decorum/evolver_prompt/loop/tests` in its own pytest process
(the package is also named `loop`), with the same markers as the `evolver` suite.

## Shared with the rules Evolver, on purpose

- `decorum/evolver/kernel.lock`, `contracts/` and `new_version.sh`: one kernel and one set of contracts for both arms.
- The host evaluation lock `~/.decorum/evaluate.lock`: one evaluation at a time on the machine.
- Hook requests are filed in `decorum/evolver/hook-requests/`, and `promote` commits on the branch the run's checkout
  is on (by default `evolver/main`, as the rules arm does); promoted prompt versions go to
  `decorum/evolver_prompt/versions/`, never to `decorum/versions/`.
- A main (protocol) run reads its own pre-registration, `docs/PRDs/evolver-prompt/preregistration.md` (not created
  yet: explore runs do not need it). A bare version name resolves to this clone's `versions/` first; a name present
  in both folders is refused.
- A fork's session file starts with a copy of its source's session, including the source's model entries; the fork
  itself runs on the member model (the evidence and `behaviour.py` skip the copied part).


## The overnight run (Luna on Prime, the rules arm's settings)

Run from the main checkout (`/Users/tawab/Projects/decorum`, where the Luna 70 splits and `results/baseline/` live;
both are git-ignored). The settings are the rules arm's run: `evolve-20`, Luna at low for the lead and its subagents,
two base passes as one call, two attempts per task each round, no canary, 10 rounds, caps of $0.30 per trial
assumed and $300 for the run (caps, not charges; a Luna trial cost about $0.05 on TEST).

```sh
cd /Users/tawab/Projects/decorum

# 1. the base: the run folder and two passes of the lead base on evolve-20 (40 trials at once); then read the cost
#    per trial in <run>/report/summary.md
decorum/evolver_prompt/evolve-start.sh --version v001-lead-base \
    --dataset /Users/tawab/Projects/decorum/decorum/evolver/splits/evolve-20.json \
    --lead-model openai/gpt-6-luna --subagent-model openai/gpt-6-luna \
    --lead-thinking low --subagent-thinking low \
    --backend prime --base-passes 2 --full-attempts 2 --rounds 0 \
    --trial-cost-usd 0.30 --budget-usd 300

# 2. overnight: 10 rounds, resumed after a crash, stopped after 4 rounds in a row without an accepted child; with
#    --then-finalists, step 3 runs by itself when the rounds end normally
decorum/evolver_prompt/evolve-supervise.sh --run decorum/evolver_prompt/runs/explore-<stamp> --rounds 10 \
    --full-attempts 2 --then-finalists
tail -f decorum/evolver_prompt/runs/explore-<stamp>/host/explore/supervisor.log

# 3. (by itself with --then-finalists; else in the morning) VALIDATION of the top 3 accepted (2 passes on validation-20), the best once on TEST
#    (2 passes on test-30, $3 per-trial cap as the baselines) with the lead base beside it; every pass its own
#    one-attempt call, all at once; <run>/finalists/{finalists.json,test_trials.csv,finalists.md}, conditions
#    prompt-evolved and prompt-base (the rules arm's finalists step, PR #56, ported:
#    docs/PRDs/status/handover/finalists-protocol.md)
decorum/evolver_prompt/select-and-test.sh --run decorum/evolver_prompt/runs/explore-<stamp> --dry-run
decorum/evolver_prompt/select-and-test.sh --run decorum/evolver_prompt/runs/explore-<stamp>
open decorum/evolver_prompt/runs/explore-<stamp>/finalists/finalists.md
```

- The two arms share the host's evaluation lock (`~/.decorum/evaluate.lock`): with both overnight runs going, their
  paid windows take turns (the proposer sessions still overlap). Expect about twice one arm's time.
- A stop prints what to do: a budget stop (`--budget-usd X` on the supervisor or on `evolve-continue.sh --rounds 0`),
  a hold (`--release-hold "<reason>"`), a refusal (keys, credits, Docker for the proposer).
- `select-and-test.sh` can be run again after a kill (finished calls are kept, never repeated); its finalists and
  passes are fixed once it starts; `--report` writes the report again. `--no-base-arm` drops the lead-base TEST arm.
- Running both arms at the same time (2026-12-02, owner decision): give the prompt run its own host lock with a copy of
  `loop/configs/pilot.yaml` whose `eval.lock_path` is `~/.decorum/evaluate-prompt.lock` (`evolve-start.sh --config`),
  and run it from a checkout whose kernel is the new lock's (the rules run's checkout keeps its own kernel).

