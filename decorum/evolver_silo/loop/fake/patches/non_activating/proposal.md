## Evidence

The parent never passed __TREATMENT_1__; in each of its traces on that task agents posted a second and a third
time while messages to them waited unread (trial.md, the Agents table).

## Diagnosis

Agents add to the conversation without reading it, so later messages repeat or contradict earlier ones.

## Change

Add the rule read_before_post to rulebook.py: a post is blocked while the agent has unread messages; the rule
blocks an agent at most 2 times.

## Expected effect

On the treatment tasks the rule blocks at least one post (summary.json team.blocks.by_rule). If it never blocks,
the hypothesis is wrong.

## Risk controls

The rule guards one action and gives way after two blocks per agent. It reads counts only.

## Generic justification

Reading before posting helps on any task whose answer needs every agent's part; the rule assumes nothing about
the task.
