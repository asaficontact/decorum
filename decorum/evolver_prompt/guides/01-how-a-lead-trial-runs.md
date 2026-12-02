# How a lead trial runs

The source of truth is `decorum/kernel/src/modes/lead.ts` (the team and the caps), `decorum/kernel/src/tools/lead.ts`
(the two tools) and the two frames in `decorum/prompts/`. This page summarises them.

## The agents

- **lead**: one agent, named `lead`, working in the task's repository. It receives the task text as its first user
  message. Its tools are the full coding tools (read, bash, edit, write, grep, find, ls) plus `spawn_subagent` and
  `message_subagent`. Its system prompt is the coding agent's own, then the frame `lead.md.j2`, then your
  `playbook/lead.md` verbatim.
- **subagents**: `sub-1`, `sub-2`, ... in the order they start. Each works in the **same checkout** as the lead,
  with the full coding tools, or the read-only tools when its role card says `tools: no_edit` (in the base team:
  `investigator` and `reviewer`). Subagents cannot start subagents (one level deep). Their system prompt is the
  frame `subagent.md.j2` (do the task, change only your files, never revert others' changes, end with a concise
  report), then the role card's text when the lead gave a role. They never see `playbook/lead.md` or the task text:
  they know only what the lead writes in the task.

The lead and the subagents use different models (the manager's and the member's models of the run); both are fixed.

## The two team tools

`spawn_subagent(task, role?, fork?)` starts a subagent, **waits until it finishes**, and returns
`subagent sub-N (<role or general>) finished:` followed by the subagent's final text (cut at 20,000 characters).

- **Fresh** (default): the subagent starts with an empty conversation and knows only `task`.
- **Fork**: `fork` is `"lead"` or the name of a finished subagent. The new subagent starts from a copy of that
  session's conversation so far, then receives `task`. Its session file begins with the copied lines.
- **Role**: `role` names one of the version's role cards (`team/*.md`); an unknown role is an error.

`message_subagent(name, message)` continues a finished subagent's session with a follow-up and returns its new
report. It is refused while that subagent is still running.

Several of these calls in one assistant message run **in parallel**; the lead gets all their reports when they have
all finished. A subagent that fails or is stopped returns its last text and the reason, as a tool error.

## The caps

- At most `team.max` subagents in a trial (6 in the base rulebook; 6 when it is null).
- At most `team.max_live` running at once (4 in the base rulebook).

The caps are checked before any subagent starts, parallel calls included. A call over a cap fails at once with
`Refused (max_subagents): ...` or `Refused (max_live): ...`; the refused call starts no subagent and is not counted.
No minimum is enforced: the frame recommends 3 to the maximum subagents whenever they help, and a lead that works
alone is allowed.

## The shared checkout

Everyone edits the same files at the same time. Two agents editing one file in parallel can overwrite each other;
a subagent told to "fix the tests" can undo the lead's change. The frame tells the lead to give parallel subagents
separate files. Nothing else coordinates them: no locks, threads or plan.

## Limits that end a trial

The rulebook's `limits` apply to the whole team: `usd_per_trial` (cost of all model calls, lead and subagents) and
`wall_clock_sec`. When one is reached, every agent is stopped and the trial ends with that limit as its end reason
(for example `budget.usd_per_trial`). Subagents that were running are reported `stopped`.

## How a trial ends and is graded

The trial ends when the lead **ends its turn** (a final answer with no tool call): end reason `authority_done`. Any
subagent still running is stopped. Then the hidden tests of the task run against the repository as the team left
it: the trial **passes** only if they all pass. The team never sees them. You see only the names of the tests
that failed and short excerpts (`tests.md` in the evidence), as a pointer to where the delegation went wrong.

A trial is `valid` when the kernel and the infrastructure worked; an `infra_invalid` trial (a sandbox or model
failure before the work could happen) is not scored and is retried by the loop. Lead mode has no rules, so there are
no rule errors.

## What this means for a prompt

- The lead decides everything about the team: whether to delegate, to whom, with what instructions, and when the
  task is done. Your prompt is the only lever on those decisions.
- A subagent is only as good as its task text: a fresh subagent that is not told the requirement cannot meet it.
- Each spawn, fork and follow-up costs model calls from the same budget and clock as the lead's own work, and the
  lead waits while its subagents run.
- The lead's last turn ends the trial: finishing before the change is checked is final.
