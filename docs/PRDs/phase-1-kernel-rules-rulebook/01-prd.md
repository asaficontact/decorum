# 01 — Product requirements: Decorum phase 1 (kernel, rules, rulebook)

Status: draft for implementation · Owner: Tawab Safi · Written 30 November 2026; revised the same day to
match the agreed Evolver design, its further resolutions and the decisions on three independent reviews (see
the changelog in `README.md`).
Builds on the agreed proposal "Decorum phase 1: kernel, rules and rulebook proposal" and on a review of the code
at git tag `pre-phase1` (commit `9a3e22d`).

---

## 1. Summary

Decorum's claim is that evolving the *rules* of a multi-agent forum beats fixed topologies. Today the forum
works, but its rules are five switches spread over five source files, and nothing separates what an optimizer
may change from what must stay fixed.

Phase 1 restructures the runtime into:

- a **fixed kernel** that hosts agents, stores the forum and the plan, and raises 20 hooks;
- **rule files**, one per rule, that answer those hooks with one of five effects;
- a complete **rulebook** that sets every rule's value, forum-wide and per thread type;
- a **version folder** that holds the rule files and rulebook of one candidate.

It also changes how work is organised: the manager submits a **plan** of tasks with dependencies and a team,
and members keep one session for the whole trial.

Phase 1 ends when a person or coding agent can add a rule by following the guides, pass an automated gate, and
run a graded trial, with the kernel untouched. The Evolver itself is phase 2. A second team builds it in
parallel (`../phase-2-evolver/`, `../parallel-work-plan.md`); the two teams freeze their shared contracts
together on days 1 and 2 (milestone MC).

## 2. Background and problem

| Problem today | Evidence in the code | Consequence |
|---|---|---|
| A rule is spread over five files | Value type and description in `rulebook.ts`, decision in `enforce.ts`, call sites in `tools.ts` and `runtime.ts`, wording in `prompts.ts` | Adding a rule is a five-file change; a coding agent would edit the engine to add a rule |
| Much coordination policy is hard-coded | Routing (`route`), who wakes whom (`wakesFinished`), join-on-post (`Forum.post`), nudge count, wake limit | These cannot be evolved or even seen in the rulebook |
| The search space is small | 5 two-valued rules, 5 budget numbers | 32 combinations; little room for different topologies |
| No task object | A worker has one assignment on one thread; dependencies live in prompt text | Dependencies, ownership and closing cannot be enforced |
| Prompts are TypeScript strings that branch on rule values | `authoritySystemPrompt`, `workerSystemPrompt` | A changed rule can contradict the prompt |
| Missing keys take defaults silently | `parseRulebook` fills from `BASE_RULEBOOK` | Deleting a key still enforces something |

## 3. Goals

- **G1** A kernel/rule boundary that a coding agent cannot cross by accident and that a check can verify.
- **G2** Every coordination policy that could reasonably differ between team designs is a rulebook value with a
  visible default.
- **G3** New rules can be written, tested and run without changing the kernel, for the eight rule families in
  the proposal.
- **G4** Every rule decision is attributable in the trace to a rule key, a value and a hook.
- **G5** A plan-and-task model with enforced dependencies and closing, and thread types that give different
  communication patterns inside one forum.
- **G6** The existing comparison conditions (single agent, majority vote, peer review) keep working unchanged.
- **G7** A new baseline (`base-1`) measured on a fixed split (EVOLVE), with its noise level.

## 4. Non-goals

- The Evolver, its search loop, and evaluation orchestration (phase 2). They are built in parallel by the
  Evolver team in `decorum/evolver/loop/`.
- Evolving the playbook or the team library (later phases; phase 1 ships a frozen base of each).
- New benchmarks, adversarial members, the research-domain transfer experiment.
- Fixed-topology baselines beyond the existing vote and peer review.
- Member approvers for deferred actions (manager only in phase 1), and rules that act by themselves (create a
  task, open a thread). Phase 1's search space is manager-led forums.
- Renaming `base_forum/` or the launch plumbing's `authority` variable names (decision D-5).
- Preventing shell commands from editing files or reading the trace (documented limits; edits are detected).
- Retrying or resuming jobs created before phase 1 with the new kernel.

## 5. Users

| User | Needs from phase 1 |
|---|---|
| The dev team | A sequence of milestones that each end green, with a clear test for "nothing changed" |
| The Evolver (phase 2, a coding agent) | A small editable surface, generated references, a fast gate, attributable traces |
| Researchers running experiments | A launcher setting for the version, comparable baselines, a viewer that shows plans, rules and decisions |
| Collaborators reading results | Honest statements of what is enforced, detected or prompt-only |

## 6. Decisions taken

These were open in the proposal or surfaced in review. They are settled here as drafted; change them before M1
if you disagree.

| Id | Decision | Reason |
|---|---|---|
| D-1 | `defer` is in the first build, with the manager as the only approver | Needed for the `request`, `propose` and `manager` values you agreed; member approvers add deadlock cases |
| D-2 | Templates use Nunjucks (Jinja2 syntax) inside the kernel | The kernel is TypeScript and renders per-member prompts during a trial |
| D-3 | `base-1` has a `general` thread (auto-opened, everyone joined, notify on mention) and `work` threads | As drafted in the proposal |
| D-4 | Rulebook keys are written in full everywhere (`thread.join`, not `join`) | One name per rule in files, traces and guides |
| D-5 | The agents become `manager` and `member` in forum prompts, tools and trace schema 2, in milestone M4. Launch plumbing (environment variables, adapter kwargs, saved setups, CLI flags) keeps `authority` and `worker`, with new CLI aliases. Single, vote and peer-review trials keep today's names | The old names are stored in saved setups, job configs, retry and resume paths |
| D-6 | `base-0` is not kept runnable after M4. Tags `pre-phase1` and `phase1-m3` preserve it | The tool surface changes; a compatibility mode would double the test matrix |
| D-7 | `task.close: reviewer` is not a base value, and cannot be written as a rule in phase 1 | It needs a member as approver (D-1). It is the first planned kernel extension. The acceptance exercise uses a different rule, `task.verify` |
| D-8 | Rule handlers run in a sandbox with a time limit | A looping rule would otherwise block the wall-clock timer and freeze the trial |
| D-9 | Six keys are kernel options, not rules: `workspace`, `team.spawn`, `member.idle_turns`, `request.timeout_sec`, `auto_open`, `auto_join` | They need actions or timing that effects cannot express, but they are policy and so are visible in the rulebook |
| D-10 | Missing rulebook keys are errors. Every rule added after the base has a no-op default; built-in rules are exempt | Removes silent enforcement; makes the gate's default and equivalence checks meaningful |
| D-11 | Vote, peer-review and single modes keep trace schema 1 and raise no hooks | They are comparison conditions; their behaviour must not move |
| D-12 | A task has one owner and any number of collaborators | You asked for tasks that one agent or a group can work on. One accountable owner gives every transition a defined actor; collaborators share the task's thread |
| D-13 | The kernel, not a rule, nudges an idle member and stalls its task | Guarantees a member is always freed, whatever the rulebook says |
| D-14 | Phase 1 defines one evaluation command (`evaluate.sh`; its contract is frozen in MC and the Evolver team builds it) and ships a run setting that turns enforcement off, for all rules or per rule, while keeping rule text | Every later experiment must score trials the same way, and the kernel is closed to change once the Evolver runs. The run setting lets the experiment separate enforcement from the text rules add to prompts |
| D-15 | The first tool-surface change and the rule machinery land together in one milestone (M4) | Approvals and joins cannot be exercised on today's tools; a behaviour-frozen halfway step could not be tested honestly |
| D-16 | The contracts the two teams share (trace schema 2, rule API, version folder, CLI contracts, dataset and trial folder formats) are frozen jointly on days 1 and 2 (milestone MC), not in M4 | The Evolver team builds against fixtures from day 3. Later changes need both leads' approval. `api.ts` is frozen complete (all 20 hooks, the full state view); M1 to M3 implement a subset of it, and the Evolver runs only against M4 or later |
| D-17 | Three repository-disjoint splits (EVOLVE, VALIDATION, TEST) replace the two datasets. The Evolver team creates them and launches every run on them. VALIDATION and TEST are used only for the Evolver's finalists and its single test | Protects the test set. Phase 1's baseline is the Evolver's noise run on EVOLVE, paid for once |

## 7. Scope and priorities

**P0** is required for phase 1 acceptance. **P1** should ship; cutting it weakens a stated capability. **P2** is
cut first.

| Area | P0 | P1 | P2 |
|---|---|---|---|
| Kernel | Extraction; hook bus; 20 hooks; 5 effects; sandbox; state view with history; limits; quiescence wake; rule mode `describe_only`, settable per rule (`--rule-mode <rule-key>=describe_only`, K-7a) | | Rule mode `silent` |
| Rules | 19 built-in rule files with tests; fixture rule per hook | | |
| Rulebook | New schema; completeness; thread types; object values; overrides via `--set`; `rulebook check` and `complete` | | |
| Plan and tasks | Plan, tasks, dependencies, member lifecycle, new tools, stall handling | | Isolated workspace across several tasks (P-9) |
| Prompts | Nunjucks templates; generated reference guide; forum marker line | | |
| Content | Base playbook; four role cards; scripted smoke and deadlock trials | | Playbook examples |
| Version folder | Loader, manifest, hashes | | |
| Enforcement honesty | `write`/`edit` prevented; limits documented; enforcement class per rule | Shell edits detected through `git status` (H-18) | |
| Bench | Pier adapter; launcher `VERSION`; viewer schema 1 and 2 with plan panel and version selector; `watch`, `summarize`, ATIF | Prime runner; `analyze_job`, `compare_jobs` | `export_outcomes`, `analyze_mixed_run` (guard only) |
| Contracts | The joint freeze (MC): schemas, `cli.md`, fixtures, skeleton | | |
| Evolver interface | `new_version.sh`; `check.sh` (with `--workspace`, for the proposer's exported copy); hand-written guides (drafts due with tag `phase1-m6a`); dry-run exercise by a person; comparison rulebook `c-hand`; rule mode passed through the launcher (W4.24). Owned by the Evolver team and required for acceptance: `evaluate.sh` with its collector (with the per-rule `--rule-mode`, the kernel-hash check, `--allow-unlocked` and `--dry-run`, E-15), and the coding agent's half of the dry run | Generated references; comparison rulebooks `c-star` and `c-open` | |
| Baseline | `base-1` three passes on EVOLVE (the shared noise run, launched by the Evolver team) | Five passes; `base-0` once on EVOLVE at `phase1-m3` | Vote and peer review once on EVOLVE |

Phase 1 runs nothing on VALIDATION or TEST. The single agent, `c-star` and `c-open` are optional arms of the
Evolver's test, not phase 1 baseline runs.

## 8. Requirements

Detailed, numbered requirements are in the specifications. This table is the index.

| Group | Ids | Document |
|---|---|---|
| Kernel | K-1 to K-12 (with K-7a) | `02-architecture.md` |
| Plan and tasks | P-1 to P-9 (with P-4a) | `02-architecture.md` |
| Version folder | V-1 to V-5 | `02-architecture.md` |
| Trace | TR-1 to TR-7 (with TR-4a) | `02-architecture.md` |
| Bench integration | B-1 to B-8 | `02-architecture.md` |
| Hooks | H-1 to H-20 | `03-rules-and-rulebook.md` |
| Effects | F-1 to F-30 | `03-rules-and-rulebook.md` |
| State view | S-1 to S-11 | `03-rules-and-rulebook.md` |
| Rule files and rulebook | R-1 to R-25 | `03-rules-and-rulebook.md` |
| Built-in rules | BR-1 to BR-19 | `03-rules-and-rulebook.md` |
| Tools | T-1 to T-5 and the tool tables | `04-tools-prompts-and-content.md` |
| Templates | TP-1 to TP-10 | `04-tools-prompts-and-content.md` |
| Base content | C-1 to C-12 | `04-tools-prompts-and-content.md` |
| Evolver interface | E-1 to E-17 (with E-4a, E-6a, E-15a, E-15b) | `07-evolver-interface.md` |

Cross-cutting requirements:

- **N-1 Attribution.** Every refusal, deferral, notification and routing change is logged with the rule key,
  the value in force, the hook, the effect, the actor, the member whose action was judged, the task, the
  thread, the thread type and the reason. The summary reports, per rule and hook, how often the rule was
  consulted and how often it produced each effect (allow, refuse, defer, notify, route). These counts are per
  handler return: when two rules refuse one action, both are counted (TR-5).
  **Rule-decision logging.** Every refuse, defer, notify and route decision is one event in `forum.jsonl` (rule,
  hook, effect, task, thread, member, reason). Allow decisions are counted (evaluations and allows per rule and
  hook in `summary.json`) but not logged one by one. Rule errors are logged as events. This is what "the kernel
  logs every rule decision" means in all documents.
- **N-2 Determinism.** Rule evaluation order is fixed; handlers are pure; the same event and state give the
  same effects.
- **N-3 Fail visibly.** A rule that throws or times out is logged, counted, and marks the trial invalid
  (`rule_invalid`). A rule-invalid trial counts as a failed task in evaluation. A trial that is invalid for a
  reason outside the rules (a crash, a signal, exhausted model retries, no grade) is classed `infra_invalid`:
  it is excluded from the pass rate, reported, and may be retried.
- **N-4 Liveness.** When no agent is in a model turn, nothing is undelivered and at least one member is
  waiting, the kernel wakes the manager. No rulebook can leave a trial idle until the wall clock.
- **N-5 No silent defaults.** A rulebook missing a registered key does not load.
- **N-6 Honesty about enforcement.** Each rule declares whether it prevents, detects or only prompts. The
  reference guide, the Evolver guides and result write-ups say so, and say that shell commands can edit files
  and read the trace.
- **N-7 Behaviour preservation.** Milestones M1 to M3 do not change the behaviour of any mode. No milestone
  changes the behaviour of single, vote or peer-review mode.
- **N-8 Old data stays readable.** Every job folder created before phase 1 opens in the viewer, `watch.py` and
  `summarize.py` as it does today.

## 9. Acceptance criteria

Phase 1 is complete when all of these hold. The test plan maps each to named tests.

| Id | Criterion |
|---|---|
| AC-1 | Every suite passes through `test_all.sh` with zero skips and counts at or above the M0 record; `tsc --noEmit` passes over the kernel and `versions/v000-base`. |
| AC-2 | The traces of single, vote and peer-review scripted trials equal the goldens pinned at M0. |
| AC-3 | For each of the 20 hooks, every effect it accepts has been applied and every effect it does not accept has been discarded, in a test; a coverage test proves it from the hook table itself. |
| AC-4 | Every value of every built-in rule and kernel option has been in force in a test, and for each rule a paired test shows the value changing the outcome. Every rule added after the base allows under its default. |
| AC-5 | A rulebook with a missing key, an unknown key, an unknown value, a forum-only key under a thread type, or more than one auto-opened type fails to load with the key named. |
| AC-6 | A scripted forum trial under `base-1` runs end to end locally through Pier and Docker, and the viewer shows that trial's plan, tasks, thread types, decisions and members. |
| AC-7 | In the scripted deadlock trial the manager is woken within one tick of every member waiting, and the trial ends with `manager_done`. |
| AC-8 | A rule that loops, throws, or returns a hostile value does not stop the trial: the handler is cut off, a rule error is logged, the trial is marked invalid, and the wall clock still fires. |
| AC-9 | `check.sh` exits 0 on `v000-base` and fails, at the stated step with the stated code, on every negative case in the test plan. |
| AC-10 | Dry-run exercise, done by a person who did not write the kernel (phase 1) and by a coding agent in the Evolver's proposer workspace (Evolver team; the workspace and its exact paths are defined in `../phase-2-evolver/02-architecture.md` section 9.1), with a fresh context and read access only to the paths of E-4a: each adds the `task.verify` rule as `v001-example` and passes `check.sh` (the agent runs `check.sh --workspace` in its exported copy, and the host re-runs the full gate), and one real task run on the result ends valid with zero rule errors (the person runs it; the Evolver loop runs it for the agent). No file outside the version folder and the results folder changes (for the agent: outside the child version folder and its output folder). Fallback: if Evolver step E7 slips, this criterion and M6b close on the person's half alone, and the agent's half is reported when E7 completes. |
| AC-11 | One real task (`ansible-smoke` dataset) under `base-1` ends valid with zero rule errors and passes in at least one of two attempts, locally, and on Prime if Prime support shipped. |
| AC-12 | Baseline through `evaluate.sh` on the EVOLVE split (the noise run, launched by the Evolver team): `base-1` at least three passes (each pass a separate one-pass `evaluate.sh` call), with pass rates, per-task flips between passes, the smallest detectable difference and cost recorded in `baseline-results.md` from the `results.json` files, and rule activity recorded there from c000's `summary.json` files and the Evolver team's rule-activity table. Fallback: if Evolver steps E7 or E8 slip, M7 reports, on EVOLVE only, the baseline (the noise run) and the comparison rulebooks `c-star` and `c-open` (P1, if kept); `c-hand` is excluded, because it gets no evaluation run before the test; the Evolver's results are reported as soon as E8 and E9 complete. |
| AC-13 | Every pre-phase-1 job folder in `base_forum/jobs` (at least 10) opens in the viewer with the same counts as at tag `pre-phase1`. |
| AC-14 | The root `README.md`, `base_forum/README.md` and the Evolver guides name every tool and rulebook key, contain no removed name, and every command in them that needs no key runs successfully. |

## 10. Milestones

Full detail is in `05-implementation-plan.md`.

| Milestone | Outcome | Behaviour change |
|---|---|---|
| MC | Frozen contracts and fixtures (joint); `api.ts` frozen complete | None |
| M0 | Safety net: tag, injectable time, missing invariant tests, golden traces, prompt corpus, legacy fixtures | None |
| M1 | Kernel extraction, hook bus, sandbox, today's rules as rule files, recursive upload. Implements a subset of the frozen `api.ts` | None |
| M2 | Prompts as templates | None (byte-identical) |
| M3 | Version folders, manifest, hashes, launcher `VERSION` | None |
| M4 | Forum v2: new schema, all hooks and effects, plan and tasks, tools, rules, `base-1`, rename, trace schema 2 | **New baseline** |
| M5 | Viewer, watch, summarize and analysis read schema 2 | n/a |
| M6a | `new_version.sh`, `check.sh`, kernel lock, draft guides (Q-M6-8 green) | n/a |
| M6b | Guides, comparison rulebooks (`c-hand` P0), the person's dry run | n/a |
| M7 | Baseline write-up from the Evolver team's noise run, and acceptance | n/a |

`evaluate.sh`, the splits, the agent's half of the dry run and the noise run belong to the Evolver team (steps
E5, E7, E8 in `../phase-2-evolver/`).

The frozen API and the milestones. MC freezes the complete `api.ts`: all 20 hooks and the full state view.
M1 to M3 implement a subset of it. Hooks the kernel does not raise yet are listed in the contracts as
"declared, raised from M4". The Evolver runs only against M4 or later; before that it works on fixtures.

Fallback if Evolver steps E7 or E8 slip:

- M6b closes on the person's half of the dry run alone.
- M7 reports, on EVOLVE only, the baseline (the noise run) and the comparison rulebooks `c-star` and `c-open`
  (P1, if kept). `c-hand` is excluded from the fallback: it gets no evaluation run before the test other
  than its 3-task canary (E-17).
- The noise run stays reachable: `evolve.py noise` may start once part (a) of the Evolver's setup check has
  passed, tag `phase1-m6a` exists and the preregistration of the splits and the lock is signed (signature 1). Parts
  (b1) and (b2) of the setup check gate only the rounds, as does signature 2, which covers the full
  preregistration checklist with "setup check passed" and is given before round 1.
- Each `c-star` or `c-open` pass costs about $30 and is outside the protocol budget.
- The Evolver's results are reported as soon as E8 and E9 complete.
- Under this fallback the Evolver team, as owner of `evaluate.sh`, launches the noise run and the `c-star`
  and `c-open` passes on EVOLVE; if the Evolver team is unavailable the research lead runs the same
  `evaluate.sh` commands.

## 11. Effort and schedule

Rough estimates in engineer-days for people who know the codebase. They are my estimates from the size of the
code involved, checked against an independent reviewer's reading, not measurements. Treat the upper figures as
the likely ones: M1 splits a 1,144-line class with shared private state, and M4 is most of the new design.

| MC | M0 | M1 | M2 | M3 | M4 | M5 | M6 | M7 |
|---|---|---|---|---|---|---|---|---|
| 2 (joint) | 2 to 3 | 4 to 7 | 1.5 | 2 | 7 to 12 | 3 | 3 | 1 |

That is 25.5 to 34.5 engineer-days for the phase 1 team. Against the first estimate: the two days of contract
work moved from M4 to MC; `evaluate.sh` left M6, and dataset creation and the baseline runs left M7, all to the
Evolver team. Critical path: MC, M0, M1, M3, M4, M6a, then the Evolver team's noise run (E8), then M7. M2
runs beside M3; M5 and M6b are off the path. `evaluate.sh`, splits and baseline runs are off it too. That is
about 19 to 28 working days to `phase1-m6a` (MC 2, M0 2 to 3, M1 4 to 7, M3 2, M4 7 to 12, M6a about 2 of
M6's 3), then the wait for the noise run, then M7 (1 day), with M2, M5, the draft guides and M6b done by
others in parallel. The kernel lock (M6a) now gates the noise run and every candidate; relocking afterwards
voids them. The guides and
references are outside the lock, so M6b can fix them without a relock.

**The final report is due 13 December, 13 calendar days from now. The Evolver is now built in parallel, but its
noise run, rounds and test still wait for the kernel lock at M6a. The plan as specified does not fit.** The
decision to take now is which cut or fallback in section 12 to take, not whether to take one.

**Schedule position (estimates; an open decision for the owner).** Estimates say no real trial is possible
before `phase1-m4` (working day 17 to 26, counted from 1 December 2026) and `phase1-m6a` (working day 19 to
28). By 11 December 2026 only fake-backend work can be complete. Pilot results are estimated for about 4 to 15
January 2027 and the full protocol for about 12 to 25 January 2027. These are estimates, not measurements or
commitments. The 13 December report therefore cannot contain Evolver results unless the owner changes scope;
this is the owner's open decision (phase 1 O-5, Evolver O-E3).

## 12. What to cut, and what each cut costs

Cuts that cost the research nothing; take them now:

1. All P2 items.
2. Generated references: write the four reference pages by hand. The kernel is locked afterwards, so they will
   not drift.
3. `analyze_job` and `compare_jobs` on schema 2: `evaluate.sh` and the viewer's compare view replace them.
4. Prime support: run baselines locally (a 20-task local run took about 5 hours on 29 October). One backend also
   removes a grading difference between conditions. This cut is free only if the paid runs are local too:
   the owner's stated intent is to run them on Prime at about 10 parallel trials, through the existing
   `run_prime.py`, and then the Prime runner (W3.4) and its rule-mode pass-through (W4.24) are required.
5. M2 as a separate milestone: keep prompts as TypeScript functions through M3 and write the templates once, in
   M4, for the new design. The byte-identical port exists only to be replaced.

Cuts that cost capability; take them only if the date requires it:

6. Shell-edit detection. Evasion of file rules becomes unmeasurable; say so in results.
7. The comparison rulebooks `c-star` and `c-open`. The claim "rules, not prompt text or the new plan
   structure, caused the gain" loses two of its controls. No longer available as a cut: `describe_only` and
   `c-hand` are test arms of the Evolver experiment and are P0.
8. `defer` and the values that need it. The rule space becomes veto-only.
9. Withdrawn. The earlier cut 9 (stop after M3 and evolve rules on today's `assign_workers` model) is
   incompatible with the frozen contracts: the Evolver is built against the complete `api.ts`, trace schema 2
   and the plan-and-task model, and runs only against M4 or later. It is replaced by the pilot fallback.

The schedule fallback is the pilot protocol, run on the M4 plus M6a kernel:

| | Full protocol | Pilot fallback |
|---|---|---|
| Noise passes of `base-1` on EVOLVE | 5 | 3 |
| Evolver rounds | 6 (default) | 3 |
| Validation of finalists | Yes: top 2 flagged versions and the base, 2 passes each | Minimal: the best flagged version and the base, 1 pass each (about $60) |
| Test | 4 arms, 3 passes each | 2 arms, 2 passes each |
| Budget: plan | About $1,260 | About $525 |
| Budget: hard cap | $1,400 | $600 |

**Budget.** The full protocol is planned at about $1,260. Its hard cap is $1,400; the difference is
contingency for early-rejected rounds and drift re-runs, not planned spend. Up to about $150 of integration,
setup-check and comparison-canary spend is outside the protocol total (E4, E6 and E7 integration at most $75;
setup check at most $60; the 3-task canaries of the three comparison rulebooks, about $5 each, about $15). The
pilot is planned at about $525, with a hard cap of $600, plus the same outside-protocol spend. Under the slip
fallback of section 10, each `c-star` or `c-open` pass on EVOLVE costs about $30 and is also outside the
protocol budget.

The pilot is a deviation from the agreed protocol, and the owner must sign it. It keeps the whole design and
the new baseline. It costs statistical power: a noisier baseline, fewer candidates, only a minimal validation
step, and a smaller test. Its two test arms are the winner and the base, 2 passes each; `describe_only` is
added first if money remains.

My recommendation for the 13 December date is cuts 1 to 5 now. Which fallback to take after that remains an
open decision for the project owner (O-5): the full protocol on the full M4, with a later report on the
complete system (estimated for about 12 to 25 January 2027), or the pilot fallback for a smaller and earlier
result (estimated for about 4 to 15 January 2027). By the estimates neither produces an Evolver result by 13
December.

## 13. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| M4 changes results, so 30 October numbers stop being comparable | Certain | Medium | M7 re-baselines; old runs stay viewable |
| The kernel extraction changes behaviour without anyone noticing | Medium | High | M0 golden traces and invariant tests; M1 to M3 keep the existing tests unchanged; mutation tests |
| Vote and peer review drift because they share session and trace code | Medium | High | K-6; goldens pinned by hash and never re-recorded |
| The sandbox does not work as needed on Node 24 in task images, or times out under load | Low | Medium | Spike at the start of M1; hostile-input and load tests; worker-thread fallback |
| Persistent members deadlock | Medium | High | Quiescence wake; property tests over interleavings and rule values |
| Rule-authored text (describe sentences, refusal reasons, notices, type descriptions) is a prompt channel that confounds "enforcement" | High | High for the claim | Length caps; every string logged with its rule and length; per-agent prompt hash; the `describe_only` run setting |
| The forum is compared with conditions that lack its playbook, role cards and persistent sessions | High | High for the claim | Comparison rulebooks in the same kernel (`c-hand` P0, a test arm; `c-star` and `c-open` P1); vote and peer review kept as external references |
| `base-1` is handicapped (forced team of 3, dependencies not enforced), so early "evolution" only removes handicaps | Medium | Medium | A hand-tuned comparison rulebook (`c-hand`) as the bar to clear; `base-0` run once for reference |
| Baseline noise hides real effects | High | High | At least three passes, five preferred; flips and smallest detectable difference reported; splits chosen independently of the runs and frozen before the noise run |
| The test set leaks into design choices | Medium | High for the claim | VALIDATION and TEST are used only for the Evolver's finalists and its single test; the playbook and team library are frozen before the noise run and the comparison rulebooks before round 1, with hashes recorded in the preregistration; a comparison rulebook gets only a 3-task canary on EVOLVE before the test and is never in the proposer workspace; `c-hand`'s author reads only c000's noise-run evidence; no `ansible-smoke` repository task is in VALIDATION or TEST |
| A kernel or prompt change after the M6a lock voids the noise run and every candidate | Medium | High | No commit to a hash-locked path (kernel, prompts, contracts, `check.sh`, `new_version.sh`, `lock_kernel.sh`, `generate.sh`; E-6 step 2) after `phase1-m6a` until the Evolver's test ends; contract changes need both leads. Guides and references are not hash-locked and may still be fixed in M6b |
| The hook list turns out incomplete | Medium | Low | Hook request path; state view carries history; known gaps listed in the Evolver interface |
| Schedule | High | High | Sections 11 and 12; the pilot fallback |
| Evolver steps E7 or E8 slip | Medium | Medium | M6b closes on the person's half of the dry run; M7 reports the baseline, `c-star` and `c-open` on EVOLVE only (`c-hand` excluded); the noise run may start after setup-check part (a), `phase1-m6a` and the signed preregistration of the splits and the lock (signature 1; signature 2 comes before round 1); Evolver results follow when E8 and E9 complete |

## 14. Open items

| Id | Item | Owner | Needed by |
|---|---|---|---|
| O-1 | Choose the three splits (repository-disjoint, from SWE-bench Pro: EVOLVE 20, VALIDATION 20, TEST 30; no `ansible-smoke` repository task in VALIDATION or TEST), by criteria that do not use the baseline runs | Evolver team | Before the noise run |
| O-2 | Budget for the baseline: a forum pass over 20 hard tasks cost about $30 on 30 October, so the noise run is roughly $90 for three `base-1` passes and $150 for five. It is paid once, inside the Evolver's budget (planned at about $1,260 full, hard cap $1,400, or about $525 pilot, hard cap $600, plus up to about $150 of integration, setup-check and comparison-canary spend outside that total) | Tawab | The noise run |
| O-3 | Who performs the person's half of the dry-run exercise (AC-10); must not be the kernel's author. The agent's half is the Evolver team's setup check | Team | M6b |
| O-4 | Add EvoTeam (arXiv 2610.39813) to the literature review | Research lead | Report |
| O-5 | Which cuts from section 12 to take, and which schedule fallback: the full protocol with a later report, or the pilot fallback (3 noise passes, 3 rounds, a minimal validation of the best flagged version and the base with 1 pass each, 2 test arms, the winner and the base, with 2 passes each; a deviation from the agreed protocol that the owner must sign) on the M4 plus M6a kernel; and whether to change scope, since by the estimates of section 11 the 13 December report cannot contain Evolver results | Tawab | Before M1 |
| O-6 | If Evolver steps E7 or E8 slip: who launches the passes on EVOLVE that M7 then reports (the baseline, `c-star` and `c-open`; never `c-hand`). Settled: the Evolver team, as owner of `evaluate.sh`; if the Evolver team is unavailable the research lead runs the same `evaluate.sh` commands | Tawab, both leads | Settled 30 November 2026 |
