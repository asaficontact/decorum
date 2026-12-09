## Evidence

The parent never passed __TREATMENT_1__; in each of its traces on that task at least one agent finalized in the
round after it posted its own part, before reading any message (trial.md, the Rounds section), and the agents
submitted different answers (failure label consensus_failure).

## Diagnosis

Agents treat their own part as the answer. Nothing makes them read what the others sent before they finalize.

## Change

Add the rule hear_before_finalize to rulebook.py: a finalize is blocked until the agent has heard from three
other agents; the rule blocks an agent at most 3 times, so it cannot freeze the team.

## Expected effect

On the treatment tasks the rule blocks at least one finalize (summary.json team.blocks.by_rule). If it never
blocks, or tasks the parent always passed start to fail, the hypothesis is wrong.

## Risk controls

The rule guards one action and gives way after three blocks per agent. It reads counts only; it names no
agent and no task.

## Generic justification

Hearing from the other agents before finalizing helps on any task where each agent holds part of the data; the
rule assumes nothing about what the task computes.
