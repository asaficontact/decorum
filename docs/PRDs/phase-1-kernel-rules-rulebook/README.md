# Decorum phase 1 — kernel, rules and rulebook

Planning documents for restructuring the Decorum forum runtime so that its rules can be evolved by a coding
agent. Written 30 November 2026 against the code at git tag `pre-phase1` (commit `9a3e22d`). Revised twice the
same day to match the agreed Evolver design and its further resolutions, once more in a consistency pass
with the Evolver documents, and once more for the decisions on three independent reviews; see "What changed"
and the changelog at the end.

**Schedule position (estimates; an open decision for the owner).** Estimates say no real trial is possible
before `phase1-m4` (working day 17 to 26, counted from 1 December 2026) and `phase1-m6a` (working day 19 to
28). By 11 December 2026 only fake-backend work can be complete. Pilot results are estimated for about 4 to 15
January 2027 and the full protocol for about 12 to 25 January 2027. These are estimates, not measurements or
commitments. The 13 December report therefore cannot contain Evolver results unless the owner changes scope;
this is the owner's open decision (phase 1 O-5, Evolver O-E3).

## Relationship to the Evolver docs

- The Evolver is specified in [`../phase-2-evolver/`](../phase-2-evolver/). "Phase 2" is the PRD folder number
  for the Evolver; it evolves the phase 1 surface (rulebook and rules) only.
- How the two teams work in parallel (the joint foundation, dependencies, integration points, branches) is in
  [`../parallel-work-plan.md`](../parallel-work-plan.md).
- The two teams freeze their shared contracts together on days 1 and 2: milestone MC here, step E0 there, tag
  `phase1-contracts`. After that a contract changes only by a pull request both leads approve.
- These documents stay the source for the kernel, the rules, the rulebook, the version folder, the trace and
  the gate. The Evolver documents are the source for the search loop, the splits, the evaluation protocol and
  `evaluate.sh`'s implementation. `07-evolver-interface.md` is the boundary between them.
- Owned by the Evolver team, although first planned here: `evaluate.sh` and its collector; the coding agent's
  half of the gate dry run; creating the EVOLVE, VALIDATION and TEST splits; the noise run that is also phase
  1's baseline. In the repository these folders are `docs/PRDs/phase-1-kernel-rules-rulebook/` and
  `docs/PRDs/phase-2-evolver/`.

## Read in this order

| # | Document | Read it for |
|---|---|---|
| 1 | [`01-prd.md`](01-prd.md) | What is being built and why; goals, non-goals, decisions, priorities, acceptance criteria, schedule and cut order |
| 2 | [`02-architecture.md`](02-architecture.md) | Repository layout, kernel modules, data model, hook bus, version folders, trace format, launch path, invariants |
| 3 | [`03-rules-and-rulebook.md`](03-rules-and-rulebook.md) | The contract between kernel and rules: hooks, effects, state view, rule files, the rulebook, every built-in rule |
| 4 | [`04-tools-prompts-and-content.md`](04-tools-prompts-and-content.md) | Agent tools, prompt templates, base playbook, team library, scripted agents |
| 5 | [`05-implementation-plan.md`](05-implementation-plan.md) | Milestones MC, M0 to M7 (M6 as M6a and M6b), work items, ownership, what each leaves runnable |
| 6 | [`06-test-plan.md`](06-test-plan.md) | Tests per milestone, acceptance mapping, requirement coverage, negative cases, manual checklist |
| 7 | [`07-evolver-interface.md`](07-evolver-interface.md) | What the Evolver may edit and read, the check gate, the guides, the dry-run exercise, the `evaluate.sh` contract, the splits, the comparison rulebooks |

Files the work itself adds to this folder: `baseline-test-counts.md` (M0), `spike-rule-sandbox.md` (M1),
`viewer-checklist.md` (M5, Q-M5-7), `baseline-results.md` (started in M6b with the frozen hashes, completed in M7).

## Requirement and test ids

| Prefix | Meaning | Defined in |
|---|---|---|
| G, D, N, AC, O | Goals, decisions, cross-cutting requirements, acceptance criteria, open items | 01 |
| K, P, V, TR, B | Kernel, plan and tasks, version folder, trace, bench integration | 02 |
| H, F, S, R, BR | Hooks, effects, state view, rule files and rulebook, built-in rules | 03 |
| T, TP, C | Tools, templates, base content | 04 |
| W | Work items (`WC.<n>` for milestone MC) | 05 |
| Q | Tests (`Q-MC-1` for milestone MC) | 06 |
| E | Evolver interface | 07 |

## Glossary

| Term | Meaning |
|---|---|
| Manager | The main agent. Plans, assigns, verifies. Called `authority` in today's code and in launch settings. |
| Member | An agent on the team, with one session for the whole trial. Called `worker` today. |
| Kernel | The fixed engine. The Evolver cannot edit it. |
| Hook | A point where the kernel consults rules. |
| Rule | One file that answers hooks for one rulebook key. |
| Kernel option | A rulebook key implemented in the kernel. |
| Rulebook | The YAML file holding every key's value. |
| Thread type | A named bundle of thread-scoped values. |
| Version | A folder holding one candidate's rulebook and rule files. |
| Limits | The trial's dollar and wall-clock caps. Fixed per experiment. |
| Trace schema 1 / 2 | The trial record format before and after milestone M4. |
| Gate | `decorum/evolver/check.sh`. With `--workspace` it runs in the proposer workspace. |
| Hash-locked paths | The seven paths `kernel.lock` records a hash for; gate step 2 recomputes them. |
| Check-result record | One entry of the gate's `check-result.json`: an open `step` string and a `status` of `pass`, `fail` or `skip`. |
| Proposer workspace | The exported copy the Evolver's host assembles for its coding agent. It has no project git history and never holds a comparison rulebook. Defined in `../phase-2-evolver/02-architecture.md` section 9.1. |
| Launcher contract | The section of `contracts/cli.md` that fixes how `run_baseline.sh`, the adapter and `run_prime.py` take the version, task list, task concurrency, rule mode, dry run and job folder. |
| Rule mode | `enforce` or `describe_only`, set for all rules or per rule. `rule_modes` is a map from rule key to mode in every file that carries it. |
| Promotion | Committing a flagged version's folder on branch `evolver/main`. Manual, after the rounds (`evolve.py promote <cNNN>`); it reaches `main` by pull request. |
| MC | The contract freeze: a joint milestone with the Evolver team on days 1 and 2, tag `phase1-contracts`. |
| Evolver team | The second team, which builds the Evolver in parallel. Its steps are E0 to E9. |
| Split | One of three repository-disjoint task sets: EVOLVE (20 tasks), VALIDATION (20), TEST (30). |
| Attempt | One trial of one task. `evaluate.sh --attempts N` means N attempts per task. Formerly "repeat". |
| Pass | One run over all tasks of a split, one attempt per task. |
| Noise run | `base-1` run for five passes on EVOLVE (three in the pilot) by the Evolver team, as separate one-pass `evaluate.sh` calls. It is also phase 1's baseline and the Evolver's c000. |
| Real smoke | One real task from the `ansible-smoke` dataset. It is not a canary. |
| Canary | The word has two uses, both 3-task runs of the Evolver team: stage 1 of the Evolver's round, and the one check each comparison rulebook gets before the test (`evolve.py setup-check --part c`, E-17). |
| Validity | A trial is `valid`, `rule_invalid` (a rule error) or `infra_invalid` (a cause outside the rules). |

## Where these documents depart from the agreed proposal

Each departure came from the code review or from the independent reviews. Say so if you want any reversed.

| Proposal | These documents | Why |
|---|---|---|
| Nine refactor steps, with thread types and approvals added before plans and tasks | Eight milestones; the rule machinery and plans land together in M4 | Approvals and joins cannot be exercised on today's tools, so a behaviour-frozen halfway step could not be tested |
| Rename `authority` to `manager` early | Rename in M4, and only in forum prompts, tools and the new trace format; launch settings and the comparison modes keep the old words | The old name is stored in saved setups, job configs and retry paths |
| Thread-type keys written short (`join`) | Written in full (`thread.join`) | One name per rule everywhere |
| `task.close` includes `reviewer` | Values are `self`, `evidence`, `manager` | Approvals are manager-only in phase 1; a member approver needs kernel work |
| A task is assigned to one agent or a group | A task has one owner and any number of collaborators | Every transition needs one accountable actor |
| Thread type has `join: all` | Split into kernel option `auto_join` and rule `thread.join` | Auto-joining is an action, not a decision |
| `tools: read_only` | `thread.tools: no_edit` | The kernel can stop `write` and `edit`, not shell commands; the name says what is enforced |
| `request_thread` tool | `open_thread` for everyone; the rule defers a member's call | One tool, one hook |
| `member.idle: nudge, tell_manager, none` | The kernel always nudges and eventually stalls the task; the rule only chooses whether the manager is told early | A rule must not be able to leave a member stuck |
| A failing rule is treated as allow | Also marks the trial invalid, and an invalid trial counts as a failed task | A broken rule must not look like a clean result |
| `base_forum/` becomes `bench/` | Not renamed | Absolute paths in job records and caches |
| All keys are rules | Six are kernel options | They need actions or timing that effects cannot express |
| 14 forum keys | 19 forum keys | `thread.read`, `thread.post` and `role.tools` are forum-level; two timing constants became visible options |
| (not in proposal) | Rule handlers run in a sandbox with a time limit | A looping rule would freeze the trial and its wall clock |
| (not in proposal) | State view carries history: post metadata with a `kind` tag, tool calls, a rule's own effects | Needed for several rule families |
| (not in proposal) | The kernel wakes the manager when every live member is waiting and no agent is working | Prevents a deadlock that persistent members make possible |
| (not in proposal) | The `evaluate.sh` contract (the Evolver team builds the command), a `describe_only` run setting, and three comparison rulebooks | So later experiments score trials one way and can separate enforcement from prompt text and from the new plan structure |

## What changed on 30 November 2026

The Evolver design was agreed after these documents were first written, and a second team now builds it in
parallel. The documents were brought in line with it. Where the two disagreed, the winner was decided case by
case; the outcomes are below and in the changelog.

| Before | Now | Where |
|---|---|---|
| Contracts frozen in M4a (W4.1) | Frozen jointly on days 1 and 2 as milestone MC (WC.1 to WC.7, test Q-MC-1) | 05, 06 |
| M6 one milestone | M6a (scripts, gate, kernel lock) and M6b (guides, comparison rulebooks, the person's dry run) | 05, 06 |
| Phase 1 builds `evaluate.sh`, creates the datasets and runs both halves of the dry run | The Evolver team owns `evaluate.sh` and its collector, the splits, and the agent's half of the dry run | 01, 05, 07 |
| `evaluate.sh --repeats`; `repeats[]`; `results.json` written at the end | `--attempts`, with `--tasks`, `--max-cost-usd`, `--abort-after-invalid`, `--resume`, `--retry-infra`, `--concurrency`, `--out`, `--no-manifest-write` and `--backend faux`; `attempts[]`; `results.json` rewritten after every trial with `complete` and `trial_dir` | 07 E-15 |
| One `invalid` outcome | `validity`: `valid`, `rule_invalid` (counts as a fail), `infra_invalid` (excluded, retried) | 02 TR-5, 07 E-16 |
| `decision` events carry `outcome`; summary counts per rule | Rule-decision events carry `effect`, `member`, `reason`; summary counts by rule, hook and effect | 02 TR-4a, TR-5 |
| Gate step 2 diffs all of `decorum/evolver`; step 3 rejects any outside change | Both narrowed, so Evolver-team commits and sibling candidate folders do not fail the gate; `--out`; `--workspace` for the proposer's exported copy (see the review fixes below). Step 2 covers exactly the seven hash-locked paths: `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh`, `decorum/evolver/generate.sh`; guides and references are not hash-locked | 07 E-6, E-7 |
| Gate step 11 is `--canary` | `--real-smoke` | 07 E-6 |
| The Evolver may read everything under `evolver/` | The proposer reads the whole of `decorum/kernel/` and `decorum/prompts/`. Under `evolver/` it reads only `guides/` (starting at `guides/README.md`), `reference/`, `contracts/`, `check.sh`, `new_version.sh` and the read-only `kernel.lock`. It writes hook requests to its output folder (`out/hook-requests/`); the host files them | 07 E-4a, E-11 |
| State view `state.decisions[]` carries `outcome` | Carries `effect`, renamed before `api.ts` freezes | 03 S-9, 05 WC.2 |
| `api.ts` grows with the milestones | Frozen complete in MC; M1 to M3 implement a subset; hooks not yet raised are "declared, raised from M4" | 03 section 5.5, 05 MC and M1 to M3 |
| PRD cut 9: stop after M3 and evolve on today's model | Withdrawn; the schedule fallback is the pilot protocol on the M4 plus M6a kernel. The choice stays open for the owner | 01 section 12, O-5 |
| No plan if Evolver steps E7 or E8 slip | M6b closes on the person's dry run; M7 reports the baseline, `c-star` and `c-open` on EVOLVE only (`c-hand` excluded; see the review fixes below) | 01 AC-10, AC-12; 05 M6b, M7; 06 Q-M6-7, Q-M7-3, Q-M7-4 |
| Two datasets (evolve, held-out), made in M7 | Three splits (EVOLVE, VALIDATION, TEST), frozen before the noise run; no `ansible-smoke` repository task in VALIDATION or TEST | 07 E-15b, 05 W7.1 |
| Baseline also on the held-out set; single agent twice (P0) | Phase 1 runs nothing on VALIDATION or TEST; the baseline is the noise run on EVOLVE | 01, 05 W7.3 |
| `describe_only` and `c-hand` are P1 | Both P0: they are arms of the Evolver's test. `describe_only` is settable per rule (`--rule-mode <rule-key>=describe_only`), and the test arm applies it only to the rules the winner added or changed | 01, 02 K-7a, 07 E-15, E-17 |
| `evaluate.sh` refuses any kernel-hash mismatch except on faux | With a non-faux backend it refuses a hash that differs from `kernel.lock`; before the lock exists it runs only with `--allow-unlocked` and marks `results.json` with `unlocked: true`; unlocked results are never used for the noise run, rounds, finalists or test | 07 E-15; 06 Q-M6-5 |
| Playbook, team library and comparison rulebooks frozen "in phase 1" | Playbook and team library frozen before the noise run; comparison rulebooks frozen before round 1; hashes recorded in the preregistration and in `baseline-results.md` | 05 W6.7, 07 E-17 |
| 28 to 37 engineer-days | 25.5 to 34.5 for the phase 1 team. Critical path: MC, M0, M1, M3, M4, M6a, then the Evolver team's noise run (E8), then M7. M2 runs beside M3; M5 and M6b are off the path | 01 section 11, 05 section 0 |

Review fixes (third revision of 30 November 2026; decisions on three independent reviews):

| Before | Now | Where |
|---|---|---|
| The gate assumed a git worktree at the lock commit | The proposer workspace is an exported copy with no project git history. `check.sh --workspace` runs there; the host re-runs the full gate on its own copy | 07 E-4a, E-6; 06 Q-M6-1 |
| Gate step 2 diffed against the lock commit | Step 2 recomputes the hash of each hash-locked path and compares it with `kernel.lock`; no git history needed | 07 E-6, E-7; 02 V-3 |
| Gate step 3 rejected any change since the lock commit | Step 3 checks only uncommitted changes outside the version folder; committed changes to hash-locked paths are step 2's job; the part is skipped with `--workspace` | 07 E-6; 06 section 7 |
| Nothing said where the gate writes | Only to `--out` and `$TMPDIR`; no git lock; it passes on a read-only tree | 07 E-6; 06 Q-M6-1 |
| `kernel.lock` "holds the hash and the commit" | A JSON format frozen in MC, with one hash per hash-locked path; a fixture `kernel.lock`; the output of `hash kernel`, `hash version` and `hash tree` frozen | 07 E-7; 02 V-3; 05 WC.3, WC.4, WC.6 |
| The hook-to-effects table lived only in `api.ts` and in the Evolver's loop | `contracts/hook-effects.json`, frozen in MC and checked against `api.ts` | 05 WC.2; 06 Q-MC-1 |
| The launcher contract belonged to nobody; the rule mode never reached the launcher | A launcher section in `contracts/cli.md` (version, task list, concurrency, rule mode, dry run, job folder); work item W4.24; test Q-M4-25 | 02 B-4, B-5; 05 WC.4, W4.24 |
| Dataset format: task ids and repository | Also language and reference-patch size per task, and how a task id resolves to its instruction text; job folder and reward-file places frozen too | 05 WC.5 |
| Proposer reads three kernel files and any version folder | Whole `decorum/kernel/` and `decorum/prompts/`; the parent and `v000-base`; never a comparison rulebook | 07 E-4a; 06 Q-M6-7 |
| `by_hook` counts unspecified when two rules answer | Counts are per handler return; the fold counts `also_refused` and `also_deferred` | 02 TR-5; 03 F-7, F-8 |
| `evaluate.sh` "dry mode" undefined; `<dataset>` a name or a file | `--dry-run` defined; `<dataset>` is a file path; results carry models and thinking levels; each `infra_reason` has one source | 07 E-15, E-16 |
| Check-result `status` free text; step 9 "skipped" | `step` is an open string; `status` is `pass`, `fail` or `skip` | 07 E-6, E-6a |
| `new_version.sh` exit codes not stated | 0 ok, 1 usage, 2 failure | 07 E-5 |
| Single, vote and peer-review summaries had no validity | They gain `valid`, `validity`, `infra_reason` (TR-7) | 02 TR-7, K-6 |
| Baseline write-up from `results.json` alone | Pass rates, flips and cost from the noise run's `results.json` files; rule activity from c000's `summary.json` files and the Evolver team's rule-activity table | 05 W7.4; 06 Q-M7-4 |
| Fallback reported the baseline and all comparison rulebooks | `c-hand` is excluded; the baseline, `c-star` and `c-open` on EVOLVE only, about $30 per pass, outside the protocol budget; the noise run may start after setup-check part (a), `phase1-m6a` and the signed preregistration of the splits and the lock (signature 1); signature 2, on the full checklist, comes before round 1 | 01 section 10; 05 section 0, M7 |
| Guides arrive in M6b | Draft guides, with Q-M6-8 green, are due with tag `phase1-m6a` (W6.9); M6b revises them | 05 M6a, section 9 |
| Guides silent on check plans | Guides describe the two forms of expected decision (appearance, removal); `allow` is not an expected effect. No kernel change | 07 E-9 |
| Comparison rulebooks frozen before any run on VALIDATION or TEST; `c-hand`'s author reads EVOLVE traces | Frozen before round 1; each passes `check.sh` and a 3-task canary on EVOLVE; never in the proposer workspace; `c-hand`'s author reads only c000's noise-run evidence | 07 E-17; 05 W6.7; 06 Q-M6-9 |
| "Attempt" meant a pass over the task list | An attempt is one trial of one task; a pass is one run over all tasks of a split; the noise run is five one-pass calls | 07 E-15; glossary |
| Candidate version folders never committed | Manual promotion after the rounds on branch `evolver/main`; `main` by pull request | 02 section 1 |
| Budget: one figure used as plan and cap | Plan about $1,260, hard cap $1,400; pilot plan about $525, hard cap $600, with a minimal validation; outside-protocol spend up to about $150 (integration at most $75, setup check at most $60, comparison canaries about $15) | 01 section 12, O-2 |

## How these documents were checked

Before drafting, the current code was audited by two independent reviewers (runtime and tests; adapters, scripts
and viewer) and the design by a third acting as a skeptical engineer. The drafts were then reviewed by three
further reviewers who had not written them: one for implementability against the code, one for test coverage,
one for research validity and Evolver readiness. Together they raised about 60 findings, including five that
would have blocked implementation; the documents were revised for all of them, and a final reviewer checked the
revision for remaining contradictions. None of the reviewers ran the code, and neither did the author: every
statement about current behaviour comes from reading it.

The 30 November revisions were each an edit against a written list of changes, followed by a consistency pass
over all eight files. The first three have since had three independent reviews (implementability, protocol,
and consistency between the phase 1 and Evolver documents); the review-fixes revision applies their decisions
and has not itself been reviewed.

## Changelog

**30 Nov 2026 — synced with the agreed Evolver design.**

- Milestones. New joint milestone MC on days 1 and 2 (WC.1 to WC.7, test Q-MC-1, tag `phase1-contracts`).
  M4a no longer freezes contracts; W4.1 implements to them. M6 split into M6a (tag `phase1-m6a`, kernel
  locked) and M6b. Estimate now 25.5 to 34.5 engineer-days; critical path MC, M0, M1, M3, M4, M6a, the
  Evolver team's noise run (E8), M7 (M3 added to the statement by the review fixes below).
- Ownership. `evaluate.sh` and its collector (W6.5), the agent's half of the gate dry run (W6.8) and the
  creation of the splits (W7.1) moved to the Evolver team, as did launching the noise run (W7.3). Layout of
  `decorum/evolver/` updated: `contracts/`, `loop/`, `splits/`, `runs/`, `collect.py`.
- `evaluate.sh` (E-15, E-16). `--attempts` replaces `--repeats`. New: `--tasks`, `--max-cost-usd`,
  `--abort-after-invalid`, `--resume`, `--retry-infra`, `--concurrency`, `--out`, `--no-manifest-write`,
  `--backend faux` (E-15a). `results.json` is written incrementally with `complete`, `stopped`, `attempts[]`,
  and per trial `trial_dir`, `validity`, `infra_reason`, `infra_retries`. Exit code 3 when a cap stops it.
- Validity. `summary.json` gains `validity` and `rule_errors`; the collector separates rule-caused from
  infrastructure-caused invalid trials.
- Trace and summary. Rule-decision events (`decision`, `notification`, `routing`) carry `effect`, `member` and
  `reason` (TR-4a); `outcome` on `decision` is renamed `effect`. `summary.json` counts by rule, hook and effect
  (`rules.<key>.by_hook`). One `.jsonl` per agent under `sessions/<agent>/` is frozen.
- Gate. `check.sh --out`; step 11 renamed from `--canary` to `--real-smoke`; steps 2 and 3 narrowed; the gate
  runs with sibling candidate folders present (and, since the review fixes below, in the proposer's exported
  copy with `--workspace`). `new_version.sh --dest`, and a parent given as a path.
- Readable paths (E-4a). The proposer reads a listed set under `evolver/`; not `loop/`, `splits/`, `runs/`,
  `results/`.
- Data. Three splits (EVOLVE 20, VALIDATION 20, TEST 30) replace the two datasets (E-15b). The `ansible-smoke`
  repository is excluded from VALIDATION and TEST. VALIDATION and TEST are reserved for the Evolver's finalists
  and its single test; phase 1 runs nothing on them.
- Priorities. `describe_only` and `c-hand` raised to P0. The playbook, team library and comparison rulebooks
  are frozen with hashes recorded (since the review fixes below: before the noise run and before round 1).
- Tests. Added Q-MC-1 and Q-M6-9; rewrote Q-M6-5; updated Q-M4-20, Q-M4-21, Q-M6-1, Q-M6-6, Q-M6-7, Q-M6-8,
  Q-M7-3, Q-M7-4 and the gate's negative cases.
- New ids: D-16, D-17, TR-4a, F-24c, E-15a, E-15b, WC.1 to WC.7, Q-MC-1, Q-M6-9.

**30 Nov 2026, second revision — further resolutions applied.**

- Kernel lock. Gate step 2 was narrowed to `decorum/kernel`, `decorum/evolver/contracts` and
  `decorum/evolver/check.sh` (since widened to seven hash-locked paths; see the consistency pass below). Guides and references are not hash-locked and may be fixed in M6b without a
  relock; step 3 ignores them; the Evolver records the guides' git commit in each run's `state.json` (02
  section 1, 05 W6.1, W6.3, W6.6, 06 Q-M6-1 and section 7, 07 E-6, E-7).
- State view. `state.decisions[].outcome` is renamed `effect` before WC.2 freezes `api.ts` (03 S-9, 05 WC.2,
  W1.5, 06 Q-MC-1, Q-M1-3).
- Readable paths (E-4a). Under `evolver/` the proposer reads `guides/`, `reference/`, `contracts/`,
  `check.sh` and `new_version.sh`, and nothing else (the read-only `kernel.lock` was added in the consistency
  pass below). It writes hook requests to its output folder and the host
  files them (E-2, E-11). The proposer's starting guide is `guides/README.md`; `evolver/README.md` is for people
  (E-9).
- Frozen API. MC freezes the complete `api.ts` (all 20 hooks, the full state view). M1 to M3 implement a
  subset; hooks not yet raised are listed in `contracts/hook-status.md` as "declared, raised from M4". The
  Evolver runs only against M4 or later (01 D-16 and section 10, 02 K-12, 03 section 5.5, 05 MC, M1, M2, M3).
- Cuts. PRD section 12 cut 9 is withdrawn as incompatible with the frozen contracts. The schedule fallback is
  the pilot protocol on the M4 plus M6a kernel. Which fallback to take stays an open decision for the owner
  (O-5).
- Slip fallback. If Evolver steps E7 or E8 slip, M6b closes on the person's half of the dry run and M7
  reports the baseline and comparison rulebooks on EVOLVE only (since the review fixes below: `c-star` and
  `c-open`, never `c-hand`); Evolver results follow when E8 and E9
  complete (01 section 10, AC-10, AC-12; 05 M6b, M7; 06 Q-M6-7, Q-M7-3, Q-M7-4).
- Workspace paths. The agent's half of the dry run refers to `../phase-2-evolver/02-architecture.md` section
  9.1 for the proposer workspace (01 AC-10, 05 W6.8, 06 Q-M6-7, 07 E-4a, E-12).
- Tests. Updated Q-MC-1, Q-M1-3, Q-M3-7, Q-M4-13, Q-M6-1, Q-M6-7, Q-M6-8, Q-M7-3, Q-M7-4 and the gate's
  negative cases.
- New ids: O-6. New contract file: `contracts/hook-status.md`.

**30 Nov 2026 — consistency pass with the Evolver documents (resolutions R8 to R23).** Where this entry
differs from the two above, this entry holds.

- Kernel lock (R9). Gate step 2 covers exactly seven hash-locked paths (by recomputed hash, since the review
  fixes below): `decorum/kernel`, `decorum/prompts`,
  `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`,
  `decorum/evolver/lock_kernel.sh`, `decorum/evolver/generate.sh`. Guides and references stay unlocked. The
  same list is in 02 section 1, 05 section 0, W6.1, W6.3, 06 Q-M6-1 and section 7, 07 E-6 and E-7.
  `generate.sh` (P1) is therefore written in M6a, before the lock (W6.1); M6b only runs it.
- Readable paths (R8, R14). `kernel.lock` is on the proposer's readable list, read-only, because the gate
  reads it (07 E-4a, 06 Q-M6-7). The proposer starts at `guides/README.md`.
- Rule-decision logging (R13). One wording in 01 N-1, 02 TR-4a, 03 F-24c and 07 E-13.
- Rule modes (R16). `describe_only` is settable per rule: `--rule-mode <rule-key>=describe_only`, repeated,
  and `--rule-mode all=describe_only` (02 K-7a, B-1, TR-5 `rule_mode` and `rule_modes`; 05 W4.8; 06 Q-M4-6,
  Q-M6-5, Q-M6-9; 07 E-15, E-17). P0.
- Kernel-hash check (R19). `--allow-unlocked` and `unlocked: true` in `results.json` (07 E-15; 06 Q-M6-5,
  Q-M7-3). W4.18 only provides the kernel's scripted trial; switching the faux backend to it is Evolver work
  item WE6.2 (04 section 5, 05 W4.18, 07 E-15a).
- Contract and fixture file names (R22). WC.3 to WC.7 name `contracts/layouts.md`, `CHANGELOG.md` and the
  fixtures `trial-decisions/`, `trial-rule-error/`, `results-complete.json`, `results-incomplete.json`,
  `check-result.json`, `v900-fixture/`, `faux-rewards.example.json`, as the Evolver's step E0 and
  `../parallel-work-plan.md` do (02 section 1, 05 MC, 06 section 3 and Q-MC-1).
- Fallback launcher (R10). O-6 is settled: the Evolver team launches the EVOLVE passes, or the research lead
  if it is unavailable (01 sections 10 and 14, 05 section 0 and M7).
- Pilot arms (R11), budget statement (R21) and schedule position (R23) are stated in 01 sections 11, 12 and
  14 and at the head of this file, in the same words as the Evolver documents.
- Splits. Their construction is defined only in `../phase-2-evolver/05-evaluation-protocol.md` section 2
  (05 W7.1, 07 E-15b).
- No id was renumbered. No new id.

**30 Nov 2026, review fixes.** Decisions on three independent reviews (implementability, protocol, and the
sync between the phase 1 and Evolver documents; sync rows 1 to 18 and decisions D2, D6, D12, P2, P5, P9, P10).
Where this entry differs from those above, this entry holds.

- Gate and workspace (D2; rows 6, 7, 10). The proposer workspace is an exported copy with no project git
  history, not a git worktree. `check.sh --workspace`: step 2 recomputes the hash of each hash-locked path
  and compares it with `kernel.lock`; the outside-change part of step 3 is skipped; the host re-runs the full
  gate. Step 3 checks only uncommitted changes outside the version folder. The gate writes only to `--out`
  and `$TMPDIR` and takes no git lock. The proposer reads the whole of `decorum/kernel/` and
  `decorum/prompts/`; comparison rulebooks are never in its workspace (07 E-4a, E-5, E-6, E-6a, E-7, E-12;
  05 W6.1, W6.3, W6.4; 06 Q-M6-1, Q-M6-2, Q-M6-6, Q-M6-7 and section 7).
- Contracts frozen in MC (rows 1, 2, 9, 12, 13, 14). Added to WC.2 to WC.6: `contracts/hook-effects.json`;
  the `kernel.lock` format and a fixture `kernel.lock`; the output of `hash kernel`, `hash version` and the
  new `hash tree`; the launcher section of `cli.md`; `check.sh --workspace`; `evaluate.sh --dry-run`;
  `<dataset>` as a file path; `new_version.sh` exit codes 0, 1, 2; the check-result record (open `step`,
  `status` `pass`, `fail` or `skip`); task-id resolution and task metadata; the job folder and reward-file
  places; models, thinking levels and `infra_reason` sources in `results.json` (02 V-3, B-4, B-5; 05 MC; 06
  Q-MC-1; 07 E-15, E-16).
- Launcher (row 1). Rule mode passes from `run_baseline.sh` through the adapter to the kernel: work item
  W4.24, test Q-M4-25; Q-M3-5 extended.
- Trace (rows 11, 14). `by_hook` counts are per handler return and the fold counts `also_refused` and the
  new `also_deferred`; `summary.json` gains `infra_reason`; comparison-mode summaries gain validity fields
  (02 TR-5, TR-7, K-6; 03 F-7, F-8, F-24c; 06 Q-M4-20, Q-M4-23).
- Baseline hand-over (row 3; D6). The noise run is five separate one-pass `evaluate.sh` calls. Rule
  activity in `baseline-results.md` comes from c000's `summary.json` files and the Evolver team's
  rule-activity table, not from `results.json` (05 W7.3, W7.4; 06 Q-M7-3, Q-M7-4; 01 AC-12).
- Fallback (rows 4, 5). `c-hand` is excluded; the baseline, `c-star` and `c-open` are reported on EVOLVE
  only, at about $30 per pass outside the protocol budget; the Evolver team launches, or the research lead.
  `evolve.py noise` may start after setup-check part (a), tag `phase1-m6a` and a signed preregistration of
  the splits and the lock (signature 1; signature 2 before round 1) (01 section 10, AC-12, O-6; 05 section 0, M6b, M7, section 9; 06 Q-M7-3, Q-M7-4).
- Guides (row 8; P2). Draft guides with Q-M6-8 green are due with tag `phase1-m6a` (W6.9). Guides describe
  `check.sh --workspace` and the two forms of expected decision; the kernel does not change for them (07
  E-9; 05 M6a, W6.6, section 9; 06 Q-M6-8).
- Comparison rulebooks (P9, P10). Frozen before round 1 with hashes in the run's `preregistration.md`; each
  passes `check.sh` and a 3-task canary on EVOLVE with zero rule errors; `c-hand`'s author reads only c000's
  noise-run evidence. The base playbook and team library are frozen before the noise run (07 E-17; 05 W6.7;
  06 Q-M6-9; 04 sections 3 and 4).
- Promotion and Prime (D12). Promotion is manual, after the rounds, on branch `evolver/main`; `--backend
  prime` launches through the existing `run_prime.py` (02 section 1, B-4; 07 E-15; 01 section 12 cut 4).
- Sentinels (P5). No kernel change: the Evolver's parent sentinels are a second `evaluate.sh --tasks` call,
  never part of the candidate's job (07 E-15).
- Terms (rows 16, 18). An attempt is one trial of one task; a pass is one run over all tasks of a split;
  `rule_modes` is a map everywhere; one critical-path statement, with M3, in 01, 05 and this file.
- Budget. Plan about $1,260, hard cap $1,400; pilot plan about $525, hard cap $600, with a minimal
  validation; outside-protocol spend up to about $150 (integration at most $75, setup check at most $60, comparison canaries about $15) (01 section 12, O-2, O-5).
- New ids: TR-7, W4.24, W6.9, Q-M4-25. New contract file: `contracts/hook-effects.json`; new fixture:
  `contracts/fixtures/kernel.lock`; new kernel CLI command `hash tree`; new trace field `also_deferred`. No
  id was renumbered; WC.1 to WC.7 keep their numbers and gained content.

**30 Nov 2026, final reconciliation.** One mechanical pass over these eight files, the Evolver documents and
`../parallel-work-plan.md`, after three editors had updated them independently. No design change and no id
renumbered.

- `check.sh` accepts a version folder outside `decorum/versions/` (the Evolver host's own copy of a
  candidate), with the rule for finding the parent and `v000-base` (07 E-6; 05 WC.4, W6.3; 06 Q-MC-1,
  Q-M6-1).
- The preregistration is signed in two steps: signature 1 (splits and lock) before the noise run, signature
  2 (the full checklist, with the setup check passed) before round 1 (01 section 10; 05 section 0, W7.3, M7).
- Spend outside the protocol is up to about $150: integration at most $75, setup check at most $60,
  comparison canaries about $15, run by the Evolver's `evolve.py setup-check --part c` (01 section 12; 07
  E-17; 05 W6.7).
- "Canary" has its own glossary entry with its two uses.
