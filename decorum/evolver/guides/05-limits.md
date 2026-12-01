# 05: What rules cannot do

Draft (phase 1, W6.9). Rules are a narrow interface on purpose: they judge actions, they do not act. Knowing the
limits saves you from proposing a change that cannot work, and tells you when to ask for a hook instead.

## What a rule cannot do

- **No model calls, no I/O, no outside world.** A handler is a pure, synchronous function of `(event, state,
  value)`. It reads no file, network, process or clock (time comes only from `state.clock`), draws no random number,
  and keeps nothing between calls. To know what it did before, it reads `state.effects(<its key>)`;
  `state.decisions` shows every rule's recent non-allow decisions.
- **No actions of its own.** A rule can **stop** an action (`refuse`), **hold** it for the manager (`defer`),
  **notify** agents (`notify`) or **reroute** a message (`route`). It cannot create anything: no task, thread, post,
  assignment, member or close. A rule that wants a review task cannot open one; it can refuse the close until a
  review happened, or notify the manager that one is needed.
- **No changes to tool input or output.** A rule sees the input of every tool call (`tool.call`) and the head of its
  output (`tool.result`), and can refuse the call; it cannot rewrite either. Tool parameter schemas are fixed, and
  which tools an agent has never depends on a rule.
- **No prompt edits.** The prompt templates, the playbook, the role cards and the norms are frozen. The only text a
  rule puts before agents is its `describe` sentences (in every agent's prompt, at most 200 characters each), its
  refusal reasons, notice texts and defer questions (each cut at 500 characters), and thread type descriptions (at
  most 300). All of it is logged and counted (`chars` per rule in `summary.json`).
- **No limit changes.** `limits.usd_per_trial` and `limits.wall_clock_sec` are fixed per experiment, and so are the
  kernel's constants (the manager wake limit of 60, the notice caps, the handler time limit; see
  [`../reference/constants.md`](../reference/constants.md)).
- **Manager-only approvals.** `defer` goes to the manager or nowhere: any other approver, or a defer on the
  manager's own action, is discarded and the action proceeds. Members cannot approve each other's work.
- **No content of past posts.** The state view shows post metadata (author, time, `kind` tag, mentions, length),
  never the text. Only the `thread.post` event carries the text of the post being made.
- **No hook on reading the plan.** `list_tasks` raises no hook: every agent always sees the whole plan.
- **Not everything is evaluated.** Probes (the kernel asking a rule without an action taking place) log nothing
  and drop notices. A rule in `describe_only` mode is not called at all: its sentence is in the prompt but nothing
  is enforced.

## Prevented, detected, prompt-only

Every rule declares its `enforcement`, and write-ups must keep the three apart:

| Class | Meaning | Examples |
|---|---|---|
| Prevented | The kernel stops the action before it happens | `write` and `edit` refused by `manager.edits`, `task.files`, `role.tools`, `thread.tools`; a close refused by `task.close`; a join refused by `thread.join` |
| Detected | The rule learns after the fact and can only notify | Files changed by a `bash` command: the kernel compares `git status` before and after and reports the paths in `tool.result` (with `paths_exact: false` when another agent was editing at the same time); idle members (`member.idle`) |
| Prompt-only | Only text; nothing checks it | The norms, the playbook, a role card's `thread_types`, any `describe` sentence of a rule whose handlers never refuse |

The kernel does not parse shell commands. A `bash` command that writes files cannot be prevented by a rule (the
`paths` of its `tool.call` event are empty), only detected afterwards. Reading the trace folder through `bash` is
not prevented either. The prompt's "Limits of enforcement" paragraph tells the agents the same.

## The fixed frame

One task in progress per member; task closes are routed to the manager; the plan is visible to every agent; only
the manager approves requests; the manager wake limit. No rulebook changes these (guide 01). The search space of
this phase is therefore manager-led forums: say so in any account of a result.

## Built-in tests pin some base values

Your child carries copies of the built-in rule tests, and a few of them assert base values read from the version's
own `rulebook.yaml`. So a values-only change such as `forum.thread.read: participants`, `forum.task.close: evidence`
or `work.thread.tools: no_edit` fails gate step 7 although no rule changed. Guide 02, "Value changes that trip a
built-in test", lists the six cases, the placements that pass, and how to update a copied test (a rule change).

## Asking for a hook

When the rule you want cannot be written with the hooks, event fields, state fields and effects that exist, do not
work around it: write a **hook request**. Write it to your output folder as `out/hook-requests/<slug>.md` (a short
lowercase slug, for example `member-approvers.md`); the host files it with the date after your session, and the
kernel team decides. It is never a gate finding. The host takes at most 20 such files, each at most 200,000 bytes,
named with letters, digits, `.`, `_` and `-` and ending in `.md`; it ignores anything else, links included. The
file says:

```text
# <the rule that was wanted, in one line>

Wanted rule: what it would do, its values and its default.
Failure pattern: what the traces show that motivated it (attempts and events; no task text).
Missing: the hook, event field, state field or effect that does not exist.
Nearest expressible alternative: what you can write today instead, and why it is weaker.
```

Gaps already known, so you need not rediscover them:

| Wanted | Missing |
|---|---|
| A member, not the manager, approves a close | Member approvers for `defer` |
| A rule that creates a review task or opens a thread by itself | Effects that act; rules can only stop, hold, notify or reroute |
| Restricting who sees the plan | A hook on `list_tasks` |
| Rules that depend on what a post says | Post text in the state view; only the post's `kind` tag is visible |

A request does not stop you from making a change in the same session with what does exist.
