# Guides: start here

Draft (phase 1, W6.9). Revised after the dry runs (W6.6). These guides are complete on their own: everything they
point to is a file you can read.

A team of coding agents works on one software issue. A **manager** plans the work as tasks, gives each task to a
**member**, follows the work in threads and ends the trial. A fixed **kernel** runs this forum. At named points
(**hooks**) the kernel asks the **rules** whether an action may go ahead. A rule is one small TypeScript file; the
**rulebook** (`rulebook.yaml`) sets the value of every rule. A **version** is one folder holding a rulebook, its rule
files, a playbook, a team library and a manifest. You improve the forum by making a new version whose rules work
better, and nothing else.

Read in this order:

| Guide | What it covers |
|---|---|
| this file | The map, what you may edit and read, the commands, where your files go, the expected decision |
| [`01-how-a-trial-runs.md`](01-how-a-trial-runs.md) | A trial from the first prompt to grading, where each hook fires, the fixed frame |
| [`02-writing-a-rule.md`](02-writing-a-rule.md) | The rule file contract and the worked example `task.verify`, step by step |
| [`03-reading-a-trace.md`](03-reading-a-trace.md) | `forum.jsonl` and `summary.json`: refusals, deferrals, stalls, rule errors, counts |
| [`04-checking-and-evaluating.md`](04-checking-and-evaluating.md) | Each gate step, its failures and fixes; how a version is evaluated |
| [`05-limits.md`](05-limits.md) | What rules cannot do, and how to ask for a hook |

The reference pages list everything exactly: [`../reference/hooks.md`](../reference/hooks.md) (every hook, its event
fields and the effects it accepts), [`../reference/state.md`](../reference/state.md) (the state view),
[`../reference/rulebook.md`](../reference/rulebook.md) (every rulebook key of `v000-base`) and
[`../reference/constants.md`](../reference/constants.md) (the kernel's constants).

## The map of `decorum/`

Paths in the guides are relative to the **tree root**, the folder that holds `decorum/`. In your workspace that is
`repo/`; in a checkout of the repository it is the repository root. Every command below is run from there.

```text
decorum/
  kernel/                      the fixed kernel (read only)
    src/api.ts                 every type a rule may use: the 20 hooks, the 5 effects, the state view
    src/testing.ts             the rule-test harness (handler level and scripted trials)
    src/main.ts                the kernel's command line: run, rulebook check, rulebook complete, hash
    src/constants.ts           the kernel's constants
    test/                      kernel tests, goldens and the recorded event corpus the gate uses
  prompts/                     the fixed prompt templates (.md.j2) (read only)
  versions/
    v000-base/                 the base version, root of every other version (read only)
    <parent>/                  the version you start from (read only; may be v000-base itself)
    <child>/                   your version: the one folder you edit
  evolver/
    guides/  reference/        these pages
    contracts/                 frozen formats: cli.md, layouts.md, hook-effects.json, schemas, fixtures
    check.sh                   the gate
    new_version.sh             makes a version folder from a parent
    kernel.lock                the locked kernel hashes the gate compares with
```

A version folder holds exactly five entries and nothing else (no hidden files, no symbolic links):

| Entry | What it is |
|---|---|
| `rulebook.yaml` | `name`, `description`, `limits`, `forum` (one value per forum-scoped key), `thread_types` (each with `description`, `auto_open`, `auto_join` and its thread-scoped keys), `norms` |
| `rules/` | One `<key>.ts` per rule and its test `<key>.test.ts`, nothing else |
| `playbook/` | `manager.md`, `member.md`, `examples/`: strategy text in the agents' prompts |
| `team/` | Role cards (`implementer`, `tester`, `reviewer`, `investigator`) |
| `manifest.json` | `name`, `parent`, `parent_sha256`, `created_at`, `api_version`, `kernel_sha256`, `summary`, `changes`, `scores` |

## What you may change

Inside your child version only:

- `rulebook.yaml`: the sections `forum` and `thread_types`. Change a value; add, remove or rename a thread type;
  change a thread type's description or values; add the key of a rule you add.
- `rules/`: add a rule (one file, one test, one key in the rulebook); change a built-in rule's code with its test;
  remove a rule file, its test and its key, but only if no other rule reads that key through `state.rulebook`.
- `manifest.json`: `summary` and `changes`. Every difference of `rulebook.yaml` or `rules/` from the parent is one
  entry of `changes`: `{ "component": "rule" | "rulebook" | "thread_type", "key", "what", "why" }`, where `why`
  names the failure pattern in the traces that the change addresses. The gate fails on a difference no entry names.

You may not change `limits` or `norms` in the rulebook, anything under `playbook/` or `team/`, any other field of
the manifest, or anything outside your child folder. The gate compares each of these with the parent.

## What you may read

The whole of `decorum/kernel/` and `decorum/prompts/`; the parent's folder and `v000-base`; under
`decorum/evolver/` exactly `guides/`, `reference/`, `contracts/`, `check.sh`, `new_version.sh` and `kernel.lock`;
and the evidence folder the host gave you (copies of earlier versions and their traces). Beside `repo/` and
`evidence/` your workspace holds only `TASK.md` (your task), `render_session.py` (renders part of a session file),
`out/`, `tmp/` (your scratch folder; `TMPDIR` points to it) and `home/`: no other version, no project history, no
evaluation results.

## The commands

Two scripts are yours to run.

**Make a version** (`new_version.sh`). In your workspace the host has already made your child from its parent, so
you do not need it there; it is how a version folder is made anywhere else:

```text
decorum/evolver/new_version.sh <parent> <name> [--dest <versions-dir>]
```

It copies the parent (a name under `decorum/versions/` or a folder path) to `decorum/versions/<name>`, sets
`parent` and `parent_sha256`, clears `changes` and `scores`, sets `created_at` and the locked `kernel_sha256`, and
prints the new folder's path. Names match `v[0-9]{3}-[a-z0-9-]+`. Exit 0 created, 1 usage error, 2 failure (the
parent is missing, the destination exists, `kernel.lock` is missing); on 1 or 2 nothing is left behind.

```sh
decorum/evolver/new_version.sh v000-base v001-example
```

**Check a version** (`check.sh`), in your workspace always with `--workspace` and an output folder:

```text
decorum/evolver/check.sh <version-dir> --workspace --out <dir>
```

```sh
decorum/evolver/check.sh decorum/versions/v001-example --workspace --out ../out/check
```

It prints `PASS <step>`, `FAIL <step>: <message>` or `SKIP <step>: <message>` per step and writes
`<dir>/check-result.json`. Exit 0 no step failed, 1 a step failed, 2 usage or environment error. `--workspace` skips
only what an exported copy with no project history cannot check (the uncommitted-change part of step 3); the host
then re-runs the full gate on its own copy, and that run decides. Guide 04 explains every step.

Besides these two you may run your rule tests and the kernel's read-only commands, from the tree root (`repo/` in
your workspace, where the kernel's packages are mounted read-only at `decorum/kernel/node_modules`); none needs a
key:

```sh
node decorum/kernel/src/main.ts rulebook check --version-dir decorum/versions/v000-base
node decorum/kernel/src/main.ts hash version decorum/versions/v000-base
node --test decorum/versions/v000-base/rules/task.close.test.ts
```

You cannot run a trial with a model: there is no model key in the workspace. The host runs your version after you
finish (guide 04).

## Where your own files go

Into your **output folder** (`out/` beside `repo/` in your workspace), never into the version folder, which may
hold only its five entries:

| File | What |
|---|---|
| `out/check/check-result.json` | Your gate result (`--out ../out/check` from the tree root) |
| `out/proposal.md` | Your proposal |
| `out/check_plan.json` | Your check plan, with the expected decision below |
| `out/hook-requests/<slug>.md` | A hook request, when the rule you want cannot be written (guide 05); the host files it |
| `out/check-result.json` | Written by the host before your one repair turn (guide 04); read it, do not write it |

## The expected decision

Your check plan, `out/check_plan.json`, names the treatment tasks your change should fix and one rule decision
that will show, in their traces, that your change acted. The host uses that decision three times: when it checks
the plan against the parent's traces, in the canary (the first short run of your version), and when it decides
whether to keep your version.

The plan is a JSON object with exactly these four keys:

| Key | Value |
|---|---|
| `treatment_tasks` | 2 distinct task ids from the parent's never-passed tasks (1 when the parent has only one). `TASK.md` lists them |
| `expected` | `rule`, `hook`, `effect`, and exactly one of `min_count` or `max_count` |
| `rationale` | Why these tasks show the mechanism and why the decision will occur on them. Non-empty, at most 2,000 characters |
| `expected_effect` | What should change in the traces and in the outcome of these tasks. Non-empty, at most 2,000 characters |

**Treatment tasks** must be never-passed: tasks that the parent and the versions it descends from have run at
least twice in total and never passed. `evidence/candidates/<parent>/tasks/index.md` gives each task's class
(`never`, `flaky`, `always`, `unknown`); a task of any class but `never` is refused. Choose the tasks whose parent
traces show your mechanism most clearly, in every attempt.

**The two forms.** The count key in `expected` decides the form.

| Form | `effect` | Count key | Valid only when, on each treatment task, every traced attempt of the parent shows |
|---|---|---|---|
| Appearance | `refuse`, `defer`, `notify` or `route` | `"min_count"`: an integer, at least 1 | A count below `min_count` |
| Removal | `refuse` or `defer` | `"max_count": 0` (always 0) | A count of at least 1 |

- **Appearance**: your change makes a decision occur that did not occur before (a new rule, or a value that turns
  a rule on). Use `"min_count": 1` unless the evidence supports more. A higher `min_count` lets you name a
  decision the parent already makes a few times: with `"min_count": 3`, the parent's count must be at most 2 in
  every traced attempt.
- **Removal**: your change stops a refusal or deferral that occurred in every traced attempt of the parent. A
  change that loosens a rule uses this form.
- `allow` is never an expected effect, in either form: allows are counted, not logged, and an allow proves nothing
  about a change. A plan that names it is refused.
- The count is `rules.<rule>.by_hook.<hook>.<effect>` in a trial's `summary.json`. A missing entry reads as 0. It
  counts real raises only, never probes (guide 03).
- A **traced attempt** of the parent is an attempt of the parent itself whose folder holds both `summary.json` and
  `forum.jsonl`. Attempts of the versions it descends from do not count: they ran other rules. Each treatment task
  needs at least one. Guide 03, "Reading the counts for an expected decision", shows how to read them.

**Rule, hook and effect.**

- `rule` is a rule key with a file `rules/<rule>.ts` in your child version, and your change touched it: the file
  differs from the parent's, or the key's value differs under `forum` or under a thread type. A removal cannot
  name a rule you deleted, because the child has no file for it; to stop a rule's refusals, change its value or
  its code instead.
- `hook` is one of the 20 hooks and must appear as a quoted string (for example `"task.close"`) in the rule file:
  your child's file for an appearance, the parent's file for a removal. In practice: a hook the rule handles in
  its `on` table.
- `effect` must be one that hook accepts (`decorum/evolver/contracts/hook-effects.json`, and
  [`../reference/hooks.md`](../reference/hooks.md)):

| Hooks | Effects they accept that can be expected |
|---|---|
| `plan.amend`, `task.assign`, `task.close`, `thread.create`, `thread.join` | `refuse`, `defer`, `notify` |
| `trial.end`, `plan.submit`, `task.start`, `member.spawn`, `member.resume`, `thread.read`, `thread.post`, `thread.close`, `tool.call` | `refuse`, `notify` |
| `trial.start`, `member.idle`, `tool.result`, `usage.update`, `clock.tick` | `notify` |
| `message.route` | `route` |

Every hook except `message.route` accepts `notify`; only `message.route` accepts `route`; only the five hooks of
the first row accept `defer`. A removal therefore names `refuse` or `defer` on a hook of the first two rows.

**What the canary checks.** Once the host's own checks pass (guide 04), the host runs your version once on each
treatment task and once on a task the parent always passed, which it picks itself. A rule error in any of these
trials rejects your version. Then, on each treatment task, it reads `rules.<rule>.by_hook.<hook>.<effect>` in that
trial's `summary.json`. The canary passes if, on at least one treatment task, the count reaches `min_count`
(appearance) or is 0 (removal). A treatment trial with no `summary.json` passes neither form. Whether the tasks
pass or fail does not matter here. If no treatment task shows the count, the version is rejected with
`canary_no_activation`. Later, your version is kept only if a treatment task now passes with the same count in its
trace, and passes again, with the same count, in a repeat trial.

**Examples.** `task-a` and `task-b` stand for two of the parent's never-passed tasks.

An appearance plan. The child adds `task.verify` (guide 02) and sets it to `test_run`. In every traced attempt of
the parent on both tasks, a member closed its task without running the tests, and the parent has no `task.verify`,
so the count is 0 everywhere, below `min_count` 1:

```json
{
  "treatment_tasks": ["task-a", "task-b"],
  "expected": { "rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1 },
  "rationale": "In every parent attempt on both tasks a member closed its task without running a test, and the task failed.",
  "expected_effect": "A close with no test run is refused; the member runs the tests, fixes what fails, then closes."
}
```

A removal plan. The child sets `manager.edits: true`. In every traced attempt of the parent on both tasks,
`manager.edits` refused at least one of the manager's `edit` calls on `tool.call`, so the count is at least 1
everywhere:

```json
{
  "treatment_tasks": ["task-a", "task-b"],
  "expected": { "rule": "manager.edits", "hook": "tool.call", "effect": "refuse", "max_count": 0 },
  "rationale": "In every parent attempt on both tasks the manager's small edit was refused, and the hand-off that followed ran out of time.",
  "expected_effect": "The manager's edits are no longer refused; small fixes are made at once and the trial ends in time."
}
```
