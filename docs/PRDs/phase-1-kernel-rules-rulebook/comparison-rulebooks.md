# Comparison rulebooks (W6.7)

The comparison rulebooks of `07-evolver-interface.md` E-17: version folders that differ from `v000-base` only in
`rulebook.yaml`, so fixed topologies can be compared with evolved rules inside the same kernel, playbook and team
library. This file records what each one is, its exact changes from base-1, its gate result and its
`hash version`. It feeds `baseline-results.md` (W7.4) and the Evolver run's `preregistration.md` (WE8.5).

| Rulebook | Priority | Status |
|---|---|---|
| `c-star` | P1 (optional arm, descriptive at 1 pass; `../phase-2-evolver/01-prd.md` EV-50) | Written; passes `check.sh` |
| `c-open` | P1 (as `c-star`) | Written; passes `check.sh` |
| `c-hand` | P0 (a named test arm) | **Not written.** Its author works only from c000's noise-run evidence, so it is written after the noise run and before round 1 (E-17; W6.7; `../parallel-work-plan.md` I6, I8). It gets its own section here when it exists |

What happens next is not phase 1's to run. Before round 1 the Evolver team runs `check.sh` on each comparison
rulebook and a 3-task canary on EVOLVE with every trial valid and zero rule errors (`evolve.py setup-check --part
c`, about $5 each; `../phase-2-evolver/06-implementation-plan.md` WE8.5). It then writes the hashes below, dated,
into the run's `preregistration.md`; that entry, not this file, is the freeze. None of these folders is ever placed in
a proposer workspace (E-4a; `../phase-2-evolver/02-architecture.md` EA-47). Under the slip fallback of
`05-implementation-plan.md` section 0, `c-star` and `c-open` (never `c-hand`) are also scored on EVOLVE.

## Hashes

Taken on 2026-12-01 at kernel `209b4dcf49689cfafb835733b65a75686e63d3c4aaa3f6a9baeb0a4bca284e11` (tag
`phase1-m6a`), with `node decorum/kernel/src/main.ts hash version decorum/versions/<name>`. `manifest.json` is not
hashed (V-3). Any edit to `rulebook.yaml`, `rules/`, `playbook/` or `team/` of these folders changes the value; the
gate suite (`decorum/evolver/tests/test_gate_comparison.py`) re-hashes each folder against this table.

| Version | `hash version` |
|---|---|
| `v000-base` | `c81d739827a3e4309fb8803dbd9b3a38e3c9ca898f25794bb014cc7497af12c4` |
| `c-star` | `61ab362ab6c974eb07b5a2d190bb73d791e38866c171043ec6c7103cedc8fd10` |
| `c-open` | `d2f1b5746979525ebad8e558ed0fd038945c0a1e0e22d4bd43bf2a2e393bb9b5` |

`v000-base` is listed because both children record it as `parent_sha256`, and because its hash (which covers its
`playbook/` and `team/`) is the one recorded before the noise run (E-17; `06-test-plan.md` Q-M6-9).

## How the folders were made

`decorum/evolver/new_version.sh v000-base c-star` and `... v000-base c-open`. Both names match the comparison-rulebook
pattern `c-[a-z0-9-]+` of `decorum/evolver/contracts/layouts.md` section 1.2. Then only `rulebook.yaml` was edited,
plus the manifest's `summary` and `changes` (E-4: one entry per difference). `rules/`, `playbook/` and `team/` are
byte-identical to `v000-base`'s; `limits` and `norms` are unchanged (gate step 3). The rulebook `name` is set to the
folder name, so a trace's `rulebook` field and the reference guide name the comparison rulebook; the top-level
`description` says what it is. Neither is a rule value and neither is compared by the gate.

## `c-star`

Definition (E-17): "no general thread; `thread.create: manager`; `thread.join: assigned`; `thread.read:
participants`. Members talk only to the manager." A star: every thread is a work thread between task owners and the
manager, opened by the manager, joined only by assignment, and read only by its participants and the manager.

| Change from base-1 | Base value | `c-star` value | Rationale |
|---|---|---|---|
| Thread type `general` | present: `auto_open: true`, `auto_join: true`, `thread.join: open`, `thread.notify: mentions` | **removed** | E-17 "no general thread". Removing the type (rather than only setting `auto_open: false`) also means no thread of it can be opened later, so `work` is the only thread type |
| `thread_types.work.thread.read` | not set (inherits `forum.thread.read: all`) | `participants` | E-17 `thread.read: participants`. Set under `work`, not under `forum`: see the note below |
| `forum.thread.create` | `manager` | `manager` (unchanged) | E-17 `thread.create: manager`; already the base value |
| `thread_types.work.thread.join` | `assigned` | `assigned` (unchanged) | E-17 `thread.join: assigned`; already the base value of the one remaining type |

Manifest `changes`: `{ thread_type, general }` and `{ rulebook, thread.read }`.

Two things a reader of c-star's results should know:

- Why `thread.read` is set under `work` and not under `forum`. With `forum.thread.read: participants` the gate
  fails at step 7: the unchanged built-in test `rules/thread.read.test.ts` ("scope: a thread type's value overrides
  the forum value") builds its state from the version's own `rulebook.yaml` and asserts that a `general`-type
  thread resolves to `all`. With `general` removed and `work` the only type, `work.thread.read: participants`
  decides every read, so the effect is exactly E-17's; the forum value `all` applies to no thread.
- Removing a thread type is a change of `rulebook.yaml` (the gate records it as component `thread_type`), not of a
  rule file, playbook or role card, so `c-star` still differs from `v000-base` only in `rulebook.yaml` (Q-M6-9).
  If the owner reads E-17's "values only" more strictly, as "no thread type removed", the verified alternative is
  to keep `general` with `auto_open: false`, `auto_join: false`, `thread.join: assigned` and a description saying
  it is not opened at the start. It passes the gate too (checked on 2026-12-01), but a general-type thread the
  manager opens later would then stay readable by everyone, because `general.thread.read: participants` fails the
  same built-in test. The removal was chosen because it realises all four E-17 values.
- E-17 does not list `thread.post`, so it stays `all`: a member may post into a work thread it is not in (posting
  does not make it a participant, and `thread.join: assigned` refuses the join that follows, H-12), though it cannot
  read that thread. "Members talk only to the manager" holds for reading and for the threads members are in; it is
  not a hard block on posting.

## `c-open`

Definition (E-17): "general thread with `thread.notify: all`; `thread.create: open`; `thread.join: open`;
`task.assign: self_claim`; `plan.amend: any`. A flat team."

| Change from base-1 | Base value | `c-open` value | Rationale |
|---|---|---|---|
| `thread_types.general.thread.notify` | `mentions` | `all` | E-17 "general thread with `thread.notify: all`": every post in the general thread reaches every participant |
| `forum.thread.create` | `manager` | `open` | E-17 `thread.create: open`: any agent opens a thread |
| `thread_types.work.thread.join` | `assigned` | `open` | E-17 `thread.join: open` (`general` was already `open`): any agent joins any thread |
| `forum.task.assign` | `manager` | `self_claim` | E-17 `task.assign: self_claim`: a member claims a pending task that has no owner |
| `forum.plan.amend` | `manager` | `any` | E-17 `plan.amend: any`: a member changes the plan without the manager's approval |

Manifest `changes`: one `rulebook` entry each for `thread.notify`, `thread.create`, `thread.join`, `task.assign`,
`plan.amend`. The general thread keeps `auto_open: true`, `auto_join: true` and its description; the work type keeps
its description.

## Gate result

`decorum/evolver/check.sh decorum/versions/<name> --out <tmp>`, run on 2026-12-01 in the worktree of branch
`phase1/m6b-comparison` (from `phase1-m6a`), exit 0 for both:

| Step | `c-star` | `c-open` |
|---|---|---|
| 1 manifest, 2 kernel hash, 3 frozen content and outside change, 4 static checks, 5 type check, 6 rulebook check | pass | pass |
| 7 rule tests (19 files) | pass | pass |
| 8 default check | pass (no rule added) | pass (no rule added) |
| 9 base equivalence | pass (7 of 7 scenarios, equal traces) | pass (7 of 7 scenarios, equal traces) |
| 10 smoke | pass (`manager_done`, valid, 0 rule errors, 0 notifications dropped) | pass (same) |
| 11 real smoke | skip (not requested; nothing paid) | skip |

Step 9 compares the parent's scripted runs with runs of the parent's `rulebook.yaml` over this version's `rules/`
(E-6a). A values-only child has the parent's `rules/`, so the two runs are equal by construction: the step passes,
and says nothing about the new values. Step 10 runs the scripted trial under the comparison rulebook's own values,
which is the gate's only behavioural check of them. The 3-task canary (WE8.5) is the first real one.

## Note for `c-hand` and for the Evolver: built-in tests tied to base values

Some built-in rule tests of `v000-base` read the version's own `rulebook.yaml` (the default rulebook of
`makeState` in `decorum/kernel/src/testing.ts` is `../rulebook.yaml` of the test file) and assert base values in
their scope tests. A values-only child that sets one of the values below therefore fails gate step 7 unless it
also edits the test, which makes it a rule-file change. Each single value change of base-1 was checked on
2026-12-01 by running the 19 built-in tests against it:

| Value change | Failing test |
|---|---|
| `forum.task.close: evidence` or `manager` | `task.close.test.ts`: scope, a thread type's value overrides the forum value |
| `thread_types.general.task.close: evidence` or `manager` | the same |
| `forum.thread.read: participants` | `thread.read.test.ts`: scope, a thread type's value overrides the forum value |
| `thread_types.general.thread.read: participants` | the same |
| `thread_types.general.thread.create`: any value but `open`, `manager` included (the test sets `forum.thread.create: open` and asserts `general` inherits it; corrected 2026-12-01) | `thread.create.test.ts`: scope, the value is resolved with the requested type |
| `thread_types.work.thread.tools: no_edit` | `thread.tools.test.ts`: scope, the value of the current task's thread type |

Every other single change tried passed: each other enum value of every forum key and one other value of each
integer key, and the values of `thread.join`, `thread.notify`, `thread.tools`, `thread.max_members`, `thread.read`,
`thread.post`, `thread.create` and `task.close` under `general` or `work` not listed above. The
kernel and `v000-base` are locked, so this is recorded rather than fixed. A `c-hand` that needs one of these values
can set it under the thread type where the test does not look (as `c-star` does for `thread.read`), or remove the
type.
The Evolver's guides carry the same table with the placements that pass the gate instead and the test-edit route
(`decorum/evolver/guides/02-writing-a-rule.md`, "Value changes that trip a built-in test").
