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
and the evidence folder the host gave you (copies of earlier versions and their traces). Nothing else is in your
workspace: no other version, no project history, no evaluation results.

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
# pending: W6.3 (gate steps 4 to 11 are completed with M4/M6a; until then the gate records them as not implemented)
decorum/evolver/check.sh decorum/versions/v001-example --workspace --out ../out/check
```

It prints `PASS <step>`, `FAIL <step>: <message>` or `SKIP <step>: <message>` per step and writes
`<dir>/check-result.json`. Exit 0 no step failed, 1 a step failed, 2 usage or environment error. `--workspace` skips
only what an exported copy with no project history cannot check (the uncommitted-change part of step 3); the host
then re-runs the full gate on its own copy, and that run decides. Guide 04 explains every step.

Besides these two you may run your rule tests and the kernel's read-only commands; none needs a key:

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

## The expected decision

Draft text by phase 1 from the frozen interface; the Evolver team's own text for this section is to be supplied.

Your check plan names the rule decision your change should produce on the tasks it targets (the treatment tasks), so
the host can confirm in the traces that your change acted. It is written as
`"expected": { "rule", "hook", "effect", and one of "min_count" or "max_count" }`. There are exactly two forms:

| Form | `effect` | Count | Valid when |
|---|---|---|---|
| Appearance | `refuse`, `defer`, `notify` or `route` | `"min_count"`, at least 1 | In every traced attempt of the parent on each treatment task, the count for that rule, hook and effect is below `min_count` |
| Removal | `refuse` or `defer` | `"max_count": 0` | The parent's count is at least 1 in every traced attempt on that task |

An appearance plan's `expected`, and a removal plan's:

```json
"expected": { "rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1 }
```

```json
"expected": { "rule": "manager.edits", "hook": "tool.call", "effect": "refuse", "max_count": 0 }
```

- Appearance: your change makes a decision occur that did not occur before. Removal: your change stops a refusal or
  deferral that blocked the team; a change that loosens a rule uses this form.
- `allow` is never an expected effect: allows are counted, not logged, so an allow shows nothing a trace can confirm.
- `rule` is a rule your version changed; `hook` is a hook that rule handles; `effect` must be one that hook accepts
  ([`../reference/hooks.md`](../reference/hooks.md)).
- Both forms read the per-rule, per-hook counts in each trial's `summary.json`:
  `rules.<rule>.by_hook.<hook>.<effect>`. Guide 03 shows how to read them in the parent's traces before you choose.
