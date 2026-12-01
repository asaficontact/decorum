# Decorum phase 2 — the Evolver

Planning documents for the Evolver: the search loop that edits a forum's enforced rules, and the experiment
that tests whether evolved rules beat fixed communication topologies. Written 30 November 2026 from the design
agreed with the project owner that day, and amended the same day by the fixes agreed after three independent
reviews (changelog below).

"Phase 2" is the PRD folder number for the Evolver. It is not a later stage of the kernel: the Evolver is built
in parallel with phase 1 and evolves only the phase 1 surface, that is `rulebook.yaml` and the rule files of a
version folder. The kernel, prompts, playbook and team library stay frozen.

## Relationship to the other documents

- [`../phase-1-kernel-rules-rulebook/`](../phase-1-kernel-rules-rulebook/) is the source for the kernel, the
  rules, the rulebook, the version folder, the trace and the gate. Its `07-evolver-interface.md` is the boundary:
  what the Evolver may edit and read, `check.sh`, and the `evaluate.sh` contract.
- These documents are the source for the search loop, the proposer, the evidence layout, the splits, the
  evaluation protocol and the implementation of `evaluate.sh` and its collector.
- [`../parallel-work-plan.md`](../parallel-work-plan.md) says how the two teams work side by side: the joint
  contract freeze (phase 1 milestone MC, step E0 here, tag `phase1-contracts`), dependencies, integration
  points and branches.
- Shared contracts change only by a pull request both leads approve. Phase 1 ids (`E-`, `TR-`, `V-`, `K-`,
  `H-`, `WC.`) cited here mean the phase 1 documents as amended at the freeze.
- Single sources inside this folder: schemas, commands, configuration keys, cost caps and the proposer
  workspace tree are defined only in 02; algorithms and outcome codes only in 03; `trial.md` sections, clip
  limits and size budget only in 04; split construction, the setup check and the test arms only in 05. Where
  two of these documents disagree and the agreed design is silent, 02 and 03 win over 04 to 07, and 05 wins
  on protocol.
- In the repository this folder is `docs/PRDs/phase-2-evolver/`.

## Reading order by role

| Role | Read |
|---|---|
| Project owner | 01 (sections 1, 6, 11 to 14), then 05 (sections 1, 13, 17 to 19) |
| Research team | 01, 05, then 03 section 8 |
| Evolver team developer | 01, 02, 03, 04, then 06, 07 and 08 for the work item in hand |
| Phase 1 developer | 01 section 8, 02 sections 6 and 9, then `../parallel-work-plan.md` |
| Whoever writes the proposer prompt | 04, 03 section 3, phase 1 `07-evolver-interface.md` |
| Operator of the paid runs | 05, 02 sections 4, 7 and 8 |

## Files

| # | Document | Read it for |
|---|---|---|
| 1 | [`01-prd.md`](01-prd.md) | What is built and why; goals, the approach in one page, requirements EV-1 to EV-72, acceptance criteria AC-E1 to AC-E15, decisions D-E1 to D-E24, milestones E0 to E9, the schedule position, budget tiers, risks, open questions O-E1 to O-E7 |
| 2 | [`02-architecture.md`](02-architecture.md) | Repository and run layout, modules, commands, the round as a state machine, every schema (sections 5.1 to 5.16), the backend interface, the validation and test calls, cost caps and reserves, holds, the proposer workspace (an exported copy) and its container, manual promotion; requirements EA-1 to EA-54 (EA-45 to EA-54 were added by the review fixes) |
| 3 | [`03-gates-selection-and-acceptance.md`](03-gates-selection-and-acceptance.md) | Task classes (CLS-1 to CLS-6), scores (SC-1 to SC-3), parent selection (SEL-1 to SEL-6), stages 0 to 3 (G0.1 to G3.5), the check plan and its two forms (CP-1 to CP-7), the preservation task (PRES-1), sentinels (SENT-1 to SENT-3), the acceptance rule (ACC-1 to ACC-4) with worked examples, outcome codes, hold reasons, simulated error rates (SIM-1 to SIM-6) |
| 4 | [`04-proposer-and-evidence.md`](04-proposer-and-evidence.md) | The proposer session and its prompt, `proposal.md` and the check plan from the proposer's side, how trial folders become evidence, rendering rules with the `trial.md` clip limits and size budget; requirements EP-1 to EP-43 |
| 5 | [`05-evaluation-protocol.md`](05-evaluation-protocol.md) | The experiment, written to be pre-registered: splits, noise run, setup check, finalists, the single test with its describe arm, the primary analysis, statistics and the minimum detectable effect, matched compute, the pilot as a signed deviation, what cannot be concluded; steps XP-1 to XP-44 |
| 6 | [`06-implementation-plan.md`](06-implementation-plan.md) | Work items per step E0 to E9 (47.75 engineer-days), ownership, what each step leaves runnable, the first ten working days and the schedule position |
| 7 | [`07-test-plan.md`](07-test-plan.md) | Tests per step, the mapping to acceptance criteria and to `EA-`, `EV-`, `EP-` and `XP-` ids, negative cases |
| 8 | [`08-reference-code.md`](08-reference-code.md) | What to reuse from the owner's earlier code and from public repositories, with the known bugs not to inherit |

A file the work adds to this folder: `preregistration.md`, signed in two steps (`05` section 18): signature 1
(tier, splits and lock) before the noise run, signature 2 (the full checklist, with the setup check passed)
before round 1.

## Ids

| Prefix | Meaning | Defined in |
|---|---|---|
| G, AC-E, D-E, O-E | Goals (G1 to G7), acceptance criteria (AC-E1 to AC-E15), decisions (D-E1 to D-E24), open questions (O-E1 to O-E7) | 01 |
| EV- | Product requirements (EV-1 to EV-72) | 01 |
| EA- | Architecture requirements (EA-1 to EA-54; EA-45 to EA-54 added by the review fixes: write order, holds, workspace assembly, container and isolation level, the noise run as separate calls, money reserved for the finalists and the test with `raise-cap`, fresh pass pending, total concurrency, dry-run pre-flight, `check.sh --workspace`) | 02 |
| CLS-, SC- | Task classes (CLS-1 to CLS-6; CLS-6 is the pooled "never"), scores (SC-1 to SC-3) | 03 |
| SEL- | Parent selection (SEL-1 to SEL-6) | 03 |
| G0. to G3. | Steps of stages 0 to 3 (G0.1 to G0.9, G1.1 to G1.5, G2.1 to G2.8, G3.1 to G3.5) | 03 |
| CP-, PRES-, SENT- | Check plan (CP-1 to CP-7; CP-7 has the detail code `expected_vs_parent`), preservation task (PRES-1), sentinels (SENT-1 to SENT-3; SENT-3 is the treatment sentinels) | 03 |
| ACC-, SIM- | Acceptance conditions (ACC-1 to ACC-4), simulation (SIM-1 to SIM-6) | 03 |
| EP- | Proposer and evidence (EP-1 to EP-43; EP-43 is the path scrub) | 04 |
| XP- | Evaluation protocol steps (XP-1 to XP-44) | 05 |
| C1 to C3; T1 to T13, F1 to F5 | Planned comparisons; report tables and figures | 05 |
| WE | Work items | 06 |
| Q-E | Tests | 07 |
| B1 to B15 | Known bugs of the reference code that must not be inherited | 08 |
| E0 to E9 | Evolver steps (milestones) | 01, 06 |
| R1 to R25 | Resolutions added to the agreed design on 30 November 2026 | cited in every document |
| (no series) | The review fixes of 30 November 2026. They have no id series of their own in these documents: each is a requirement, step, work item or test added at the end of its series, and `01` lists them as D-E14 to D-E24 | 01 section 13 |

Schemas (`config.yaml`, `state.json`, `meta.json`, `check_plan.json`, `decision.json`, `attempt.json`,
`spend.json`, `history.md`, `tasks/index.md`, `task_classes.json`, `result-N.json`, `evidence-digest.json`,
`splits.lock.json`, `finalists/plan.json`, `finalists/validation.json`, `host/fingerprints.jsonl`) are defined
only in 02. Outcome codes are defined only in 03. Names fixed by the review fixes and used the same way in
every document: the commands `evolve.py raise-cap` (EA-50), `evolve.py release-hold` (EA-46), `evolve.py promote` (EA-34) and
`evolve.py setup-check --part c` (EA-9); exit code 4, paused by a hold (EA-9, EA-46); the flags
`check.sh --workspace` (EA-54) and `evaluate.sh --dry-run` (EA-53); the fields `state.fresh_pending` (EA-51),
`state.hold` with the reasons `model_changed`, `noise_health` and `sentinel_drift` (EA-46), `meta.confirm`
(EA-45), `isolation_level` (EA-48) and `attempt.source.attempt_index` (EA-14); the keys `test.attempts`,
`run.tier`, `eval.concurrency_total` (EA-52), `gates.sentinels_treatment` and `gates.sentinels_always`; the
check-plan rule CP-7 with its detail code `expected_vs_parent`.

## Glossary

| Term | Meaning |
|---|---|
| Version | A version folder: `rulebook.yaml`, `rules/`, `playbook/`, `team/`, `manifest.json`. |
| Candidate | A version produced by the Evolver in a run. Archive id `cNNN`; `c000` is the base. |
| Flagged | Passed the acceptance rule. Flagged versions and the base form the flagged set. |
| Parent | The flagged version a candidate was copied from. Chosen by host code. |
| Proposer | The coding agent that edits the candidate: one session per round. |
| Workspace | What the proposer sees: an exported copy of the lock commit with one commit of its own, the parent's version folder, `v000-base`, the child version folder and a copy of the evidence (02 EA-47). It runs inside a container (EA-48). It is not a git worktree. |
| Isolation level | `isolation_level` in `meta.json`: `container`, `container_open_net` or `host_user`. Paid rounds require `container`, or the owner's written acceptance of another level. |
| Host | The loop code. It makes every decision and never calls a model. |
| Canary | The word has two uses. (1) Stage 1 of a round: 2 treatment tasks and 1 preservation task, once each (03 section 4). (2) The 3-task check of a comparison rulebook before round 1, run by `evolve.py setup-check --part c` (05 XP-42). (Phase 1's one-task real run is "real smoke".) |
| Pass | One run over all tasks of a split. |
| Attempt | One trial of one task (of one version). The CLI flag `--attempts N` means N attempts per task, so a call with `--attempts 3` makes 3 passes. The test's configuration key is `test.attempts`. |
| Full pass | One pass over the 20 EVOLVE tasks. |
| Fresh pass | One more full pass of a newly flagged version. A flagged version's score is the mean of its fresh passes only (a stage 2 total of 15 and a fresh pass of 14 give a score of 14); the pass that selected it is evidence, not score. Outstanding fresh passes are listed in `state.fresh_pending`. |
| Sentinel | A trial of the parent run beside a full pass. Five per round: 2 on the candidate's treatment tasks (if the parent passes one, that task is flaky and cannot count as a fix) and 3 on rotating always-passed tasks, which detect drift. |
| Check plan | The proposer's declared prediction. Two forms: a rule decision appears (`min_count`), or a refusal or deferral is removed (`max_count` 0). `allow` is not a permitted effect. |
| Hold | `state.hold {reason}` (02 EA-46): set on a changed model id (`model_changed`), a failed noise-run health check (`noise_health`) or the drift trigger (`sentinel_drift`). No round starts until `evolve.py release-hold --reason`; a paused `run` exits with code 4. |
| Void | An outcome for a candidate that could not be judged (infrastructure, budget, interruption). Neither rejected nor a child. |
| Noise run | The base run for 5 passes on EVOLVE (3 in the pilot), as separate one-pass calls. Sets the first task classes and the base's score; also phase 1's baseline. |
| Task class | `always`, `never`, `flaky` or `unknown`: how a version did on a task over its scored attempts. |
| Finalists | The top 2 flagged versions and the base, run on VALIDATION to pick the winner. If the base wins, no evolved version goes to TEST. |
| Primary analysis | The claim is "supported" only if C1, C2 and C3 all have 95% intervals that exclude zero. Otherwise each is reported as shown or not shown. |
| Comparison rulebooks | `c-hand` (and `c-star`, `c-open`): frozen before round 1, one 3-task canary each (`setup-check --part c`, about $5 each), never in a workspace. |
| Best-of-N bound | The base's oracle pass@N curve: an upper bound on what N attempts with a perfect selector could reach. N* is the smallest N at which it reaches the winner's pass@1. |
| MDE | Minimum detectable effect of the test at 80% power. Quoted with its label: the design-review approximation (optimistic), the independent check, or the figures E2 computed with the real analysis code (about 18 points at 3 passes and 21 in the pilot with sparse fixes; about 13 and 16 with diffuse effects). |
| Promotion | Manual, after the rounds: `evolve.py promote <cNNN>` commits a flagged version on branch `evolver/main`; it reaches `main` by pull request. |
| Evolved delta | The rules of the winner that were added or changed relative to the base. The describe arm of the test puts only these in `describe_only` mode. |
| Setup check | A separate run, hard cap $60, that proves the pipeline: fake rounds (part a, before the noise run), the agent's dry run (b1) and one real round on 3 tasks (b2), both before round 1. It cannot flag anything in the real run. Its part (c) is the canaries of the comparison rulebooks, about $15 beside the cap. |
| Unlocked | A `results.json` made with `--allow-unlocked` before `kernel.lock` exists. Never used for the noise run, the rounds, the finalists or the test. |
| Splits | Three repository-disjoint task sets: EVOLVE (20), VALIDATION (20), TEST (30). |
| Manager | The main agent of the forum. Called `authority` only in existing code. |

## Status and changelog

Draft for implementation. 02 and 03 were written first and are normative for schemas and algorithms; 01, 05
and this file were written against them. Nothing in these documents has been run. The conflicts first listed
in `01-prd.md` section 15 and `04` section 16 are settled; both lists now say how. The fixes agreed after the
three independent reviews of 30 November 2026 are applied in all nine files (last changelog entry).

**What the experiment can show.** It can support "this evolved rulebook beat the base and one hand-written
rulebook by a large margin", or it can report "not detected". It cannot support a general claim about all
fixed topologies. The minimum detectable effect is quoted with its label: 11 points at 3 passes and 14 in the
pilot by the design-review approximation (one-sided 5%, no effect heterogeneity; optimistic); about 14 to 18
and about 17 to 21 by an independent check with the pre-registered two-sided bootstrap; and the figures step E2
computed with the real analysis code, which are the ones used, with the two earlier sets still quoted beside
them: about 18 and 21 points with sparse fixes, about 13 and 16 with diffuse effects. The acceptance figures are
E2's simulation of the real gate code (seed 20261201, 20,000 rounds per cell; `03` section 8): false accept
2.2% with the base as parent, 5.9% in the pilot, 0.3% with a second-generation parent; power 55.4% for a true
2-task fix and 79.0% for a 3-task fix (pilot 56.5% and 73.7%); 0.4% for a harmful change (pilot 1.2%). They
replace the design review's 11%, 58%, 73% and 2%. The pilot is a deviation from the agreed protocol that
the owner must sign, and it has a substantial chance of flagging nothing.

**Schedule position (estimates; an open decision for the owner).** Estimates say no real trial is possible
before `phase1-m4` (working day 17 to 26, counted from 1 December 2026) and `phase1-m6a` (working day 19 to
28). By 11 December 2026 only fake-backend work can be complete. Pilot results are estimated for about 4 to 15
January 2027 and the full protocol for about 12 to 25 January 2027. These are estimates, not measurements or
commitments. The 13 December report therefore cannot contain Evolver results unless the owner changes scope;
this is the owner's open decision (phase 1 O-5, Evolver O-E3).

**Budget.** The full protocol is planned at about $1,260. The run's hard cap (`budget.run_usd`) is $1,400; the
difference is contingency for early-rejected rounds and drift re-runs, not planned spend. Up to about $150 of
integration, setup-check and comparison-canary spend is outside that total (E4, E6 and E7 integration at most
$75; setup check at most $60, a hard cap; the 3-task canaries of the three comparison rulebooks, about $5 each,
about $15). The pilot is planned at about $525 with a hard cap of $600, plus the same.

**30 Nov 2026 — first version.**

**30 Nov 2026 — consistency pass.** All nine files, `../parallel-work-plan.md` and the phase 1 documents were
brought in line with the agreed design and its resolutions R1 to R23, and with each other.

- Workspace (R3, R8, R12, R14): under `decorum/evolver/` only `guides/` (start at `guides/README.md`),
  `reference/`, `contracts/`, `check.sh`, `new_version.sh`, `kernel.lock`; `render_session.py` at the workspace
  root; hook requests go to `out/hook-requests/` and the host files them (02 section 9.1, EA-31, EA-32, EA-43,
  EA-44; 03 G0.2; 04 section 2; 07 Q-E4-1, Q-E4-3).
- Schemas (R15, R18, R22): 02 gains `guides_commit` in `state.json`, schemas 5.11 to 5.16 (`result-N.json`
  moved from 04), the modules `leak.py`, `make_splits.py`, `render_session.py`, `hook_effects.json`, the
  commands `finalists`, `test`, `report`, the parts of `setup-check`, and the keys and caps of the validation
  and test runs (section 6.6).
- Describe arm (R16): `describe_only` is set per rule and the test arm applies it to the evolved delta only
  (05 XP-36, section 13; 02 section 6.6).
- Kernel-hash check (R19): `--allow-unlocked` and `unlocked: true` (02 EA-39; 06 E5, E6; 07 Q-E5-1, Q-E6-3).
- Setup check (R20): the definition of 05 section 5 is now the only one; 02 EA-9, 06 E7 and 07 Q-E7-2, Q-E7-3,
  Q-E7-6 follow it.
- Wording made identical: rule-decision logging (R13), confirmation re-runs (R17), the budget statement (R21),
  the schedule position (R23), the gate's hash-locked paths (R9), the pilot arms (R11), the fallback launcher
  (R10).
- Cross-references: 01 points to section numbers and ids of 04 and 05; 07 maps `EV-`, `EP-` and `XP-` ids.
- New ids, added at the end of their series: EV-58 to EV-60, EA-39 to EA-44, XP-36, WE3.5, WE7.6, Q-E3-6,
  Q-E7-6. Engineer-days were then 40.75.

**30 Nov 2026, review fixes.** The decisions taken on the three independent reviews (implementability,
protocol, and the sync between phase 1 and the Evolver) are applied. They override the documents and the
earlier resolutions where they conflict.

- Isolation: the proposer works in a container around an exported copy of the lock commit, not in a git
  worktree; evidence is copied and scrubbed of host paths; `isolation_level` is recorded and paid rounds
  require `container`; `check.sh --workspace`.
- Budget: plan about $1,260, hard cap `budget.run_usd` $1,400; pilot plan about $525, hard cap $600; reserves
  are planned trials times $1.50; finalists and test money is reserved before the rounds;
  `evolve.py raise-cap`; setup check hard cap $60; spend outside the protocol up to about $150 (integration at most $75, setup check at most $60, comparison
  canaries about $15).
- Loop: `state.fresh_pending`; fixed write order on resume; `meta.confirm`; the noise run as five one-pass
  calls; `host/fingerprints.jsonl` per call; `state.hold` and `evolve.py release-hold`; promotion is manual
  (`evolve.py promote <cNNN>` on branch `evolver/main`); `--run` on every command; `backend: prime` through
  `scripts/run_prime.py`; `test.repeats` renamed `test.attempts`.
- Gates: check-plan forms and CP-7, no `allow`; never-passed pooled over ancestors; sentinels split 2 and 3
  with a per-round and a cumulative drift trigger; a flagged version's score from fresh passes only; a fix
  repeats only with the expected decision signature; only stage 1 or later rejections count toward a stall.
- Protocol: primary analysis (C1, C2 and C3 together) and two more contrasts; if the base wins VALIDATION no
  evolved version goes to TEST; unscored trials dropped per task only; comparison rulebooks frozen before
  round 1 with a 3-task canary; pre-registration signed after the setup check, with a longer checklist; the
  pilot as a signed deviation with a minimal validation; the MDE computed in E2; per-repository reporting;
  the best-of-N curve called a bound, with N*.
- Simulation: `reference_model.yaml` is written by the Evolver team; E2 reports three scenarios and its
  figures replace the design-review figures.
- Sync with phase 1: launcher contract owned by phase 1 with rule mode passed through; task text and metadata
  defined in `contracts/layouts.md`; four more items frozen at MC; hand-over of `c000`'s attempt folders and a
  rule-activity table; fallback mechanics (the noise run may start early; `c-hand` is excluded); the tagged
  artefact "draft guides, Q-M6-8 green"; one statement of the critical path.
- New ids, added at the end of their series (none renumbered): EV-61 to EV-72, AC-E14, AC-E15, D-E14 to
  D-E24, O-E6, O-E7; XP-37 to XP-44, T13; WE1.9, WE2.11, WE3.6, WE4.7, WE4.8, WE5.9, WE6.6, WE8.5, WE8.6;
  Q-E0-4, Q-E1-11 to Q-E1-14, Q-E2-17 to Q-E2-22, Q-E3-7, Q-E4-9, Q-E4-10, Q-E5-7, Q-E6-6, Q-E7-7, Q-E7-8,
  Q-E8-5, Q-E8-6, Q-E9-6; I8 in `../parallel-work-plan.md`; CP-7 in 03. Ids added in 02, 03 and 04 are listed
  in those files. Engineer-days are now 47.75. The schedule position is unchanged.

**30 Nov 2026, final reconciliation.** One mechanical pass over the nine files, `../parallel-work-plan.md` and
the phase 1 documents, after three editors had updated them independently. No design change and no id
renumbered.

- Names and ids of 02, 03 and 04 are now cited everywhere in place of section numbers: EA-45 (write order),
  EA-46 (holds, reasons `model_changed`, `noise_health`, `sentinel_drift`; exit code 4), EA-47 (workspace
  assembly), EA-48 (container, `isolation_level`), EA-49 (noise run as one-pass calls), EA-50
  (`reserved_final_usd`, `raise-cap`), EA-51 (`fresh_pending`), EA-52 (`eval.concurrency_total`), EA-53
  (dry-run pre-flight), EA-54 (`check.sh --workspace`), CLS-6, CP-7 (detail code `expected_vs_parent`), SENT-3,
  SIM-5, SIM-6, EP-43. The id table above and the requirement-to-test map of 07 list them, each with a test.
- Spend outside the protocol is "up to about $150" everywhere: integration at most $75, setup check at most
  $60, comparison canaries about $15. The canaries are `evolve.py setup-check --part c`.
- The pre-registration is signed in two steps: signature 1 (tier, splits, lock) before the noise run,
  signature 2 (the full checklist, with the setup check passed) before round 1 (01 EV-45, 02 EA-9, 05 section
  18, 06 E8, 07 Q-E7-8 and Q-E8-1).
- `budget.rounds_usd` is 530 (pilot 270); the pilot values `finalists.top_k: 1`, `finalists.validation_passes:
  1` and the cap of 39 per finalist agree in 02, 05, 06 and 07.
- `attempt.source.attempt_index` replaces `attempt.source.pass`. The `trial.md` middle-drop never drops
  refusals or rule errors (04 EP-23, EP-24).
- The workspace keeps the parent's version folder and `v000-base`; under `check.sh --workspace` the record
  `outside_change` is skipped with code `workspace` and `frozen_content` still runs; the host's full gate runs
  on a copy outside `decorum/versions/`; `kernel.lock` is JSON; `hash tree`; `also_deferred`.
- `evolve.py promote` is refused while the rounds are running (02 EA-9, EA-34; 07 Q-E2-16). "Canary" has two
  uses (glossary). Engineer-days stay 47.75; the schedule position is unchanged.
