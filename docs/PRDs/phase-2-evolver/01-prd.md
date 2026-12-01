# 01 — Product requirements: the Decorum Evolver

Status: draft for implementation · Owner: Tawab Safi · Team: Tawab Safi, Anthony Baez, Max Holschneider ·
Written 30 November 2026. Course report due 13 December 2026.
Builds on the Evolver design agreed with the project owner on 30 November 2026 and on the phase 1 documents in
`../phase-1-kernel-rules-rulebook/`. Requirement ids here start with `EV-`. Schemas are defined only in
`02-architecture.md`; algorithms only in `03-gates-selection-and-acceptance.md`. `R1` to `R25` are the
resolutions added to the agreed design the same day; where one overrides earlier text, this document follows it.
The fixes agreed after the three independent reviews of 30 November 2026 override both where they conflict;
they are listed as decisions D-E14 to D-E24 (section 13) and requirements EV-61 to EV-72 (section 7).

Figures marked *design-review simulation* come from the design review. They are not measurements and they have
not been reproduced. The E2 simulation (EV-24) replaces them in every document once it has run.

Words used the same way in every document: a **pass** is one run over all tasks of a split; an **attempt** is
one trial of one task; `--attempts N` means N attempts per task.

---

## 1. Summary

The Evolver is the search loop that changes a forum's enforced rules and keeps the changes that help. Each round
it picks a parent version, lets one coding-agent session (the proposer) edit a copy of it, and passes the copy
through four gates of rising cost. Host code makes every decision. No model judges a candidate.

It edits only the phase 1 surface: `rulebook.yaml`, `rules/*.ts` with their tests, and `manifest.json`, inside
one version folder. The kernel, prompts, playbook, team library and trial limits stay frozen.

The Evolver also owns the experiment around the loop: the three task splits, the noise run, the finalists run
on VALIDATION, the single run on TEST, and the data for the report.

## 2. Problem and the claim it serves

The claim under test: **evolving the enforced rules of interaction of a multi-agent forum beats fixed
communication topologies**, at equal model and budget.

Phase 1 makes the rules editable. It does not search them. A search must work under these constraints:

| Constraint | Figure | Consequence for the design |
|---|---|---|
| Evaluation is expensive | One 20-task pass: about $30 and 83 minutes on Prime Intellect; a trial about $1.50 | Tens of full passes in total, not hundreds |
| Evaluation is noisy | Binary tasks; one or two flips on 20 tasks are within noise | A single better total proves nothing; acceptance needs more than a total |
| Data is small | 70 tasks across three splits | Held-out sets are used once; the test can detect only large effects |
| Budget is small | About $1,260 planned for the full protocol (hard cap $1,400), about $525 for the pilot (hard cap $600), each plus up to about $150 of integration, setup-check and comparison-canary spend (section 11) | One candidate per round; cheap gates first |
| Rule text reaches prompts | Describe sentences and refusal reasons | A gain could come from prompting, not enforcement; a control arm is needed |
| The proposer is a coding agent | One session per round | It must be isolated from keys, held-out data and grades: a container around an exported copy of the repository |

## 3. Goals

- **G1** Run a complete search unattended: rounds resume after any crash, and no paid trial is lost or charged
  twice.
- **G2** Accept a change only on evidence that a rule decision the proposer predicted occurred on a task that
  the change fixed, and that the fix repeats.
- **G3** Keep the false-accept rate low enough that six rounds give a real expected gain (false accept
  by the E2 simulation on the real gate code, seed 20261201, 20,000 rounds per cell: 2.2% with the base as
  parent, 5.9% in the pilot, 0.3% with a second-generation parent, `03` section 8; the expected true gain of
  about +1.6 tasks of 20 over 6 rounds with a healthy proposer is a *design-review simulation*, not
  reproduced). Above 15% in any scenario the owner would decide before E8 (O-E7); no scenario is.
- **G4** Protect the claim: no held-out task, grade, verifier output or trial-model key ever reaches the
  proposer, and no benchmark identifier enters a rule.
- **G5** Produce one pre-registered held-out comparison: the winner against the base, against the winner with
  its evolved rules described but not enforced, and against one hand-written fixed rulebook. The claim counts
  as supported only if all three differences have 95% intervals that exclude zero (EV-67).
- **G6** Account for every dollar by bucket, so the report can state the Evolver's own spend and a matched
  compute baseline.
- **G7** Be buildable in parallel with phase 1, against frozen contracts and a fake backend, before the real
  kernel exists.

## 4. Non-goals

- Editing the kernel, prompts, playbook, team library or trial limits.
- Population search, islands, Pareto fronts, candidate merging, more than one proposal per round.
- A model critic or any model call in the host.
- Curated ledgers, summaries that replace raw traces, or more than one proposer role.
- Per-round use of VALIDATION, and more than one run on TEST.
- Significance claims for a single round, or reporting EVOLVE scores as results.
- Benchmarks other than SWE-bench Pro; the transfer experiment; adversarial members.
- A general-purpose evolution framework. This serves one experiment.

## 5. Users

| User | Needs from the Evolver |
|---|---|
| The research team | A protocol that can be signed before any paid run; results files that generate every report table; honest limits |
| The Evolver team developers | Modules with one responsibility each, schemas in one place, a free fake backend, tests that cite step ids |
| The proposer agent | A small editable folder, raw evidence for EVOLVE tasks, a fast gate it can run itself, one clear task per session |
| The phase 1 team | A stable list of what the Evolver calls and reads (section 9), and the noise run as its baseline |

## 6. The approach in one page

```
 flagged set: c000 (base) + every candidate that passed acceptance        archive: append-only, nothing deleted
        |
        v
 SELECT PARENT ---> PROPOSE ---> STAGE 0 ---> STAGE 1 ---> STAGE 2 ----------> STAGE 3 ---------> RECORD
 host code:         1 session    free         canary       full pass           confirm + decide   decision,
 best flagged,      45 min,      checks,      3 trials     20 trials + 5       re-run qualifying  history,
 or the next one    <= 400       1 repair     ~$5          parent sentinels    fixes and lost     spend
 if it stalled      lines        turn                      ~$30                tasks ~$3;
                                                                               4 conditions
                                                                                   |
                                 flagged: fresh full pass ~$30 (the only pass in its score), joins the flagged set
 after the last round:  FINALISTS (top 2 flagged + base, 2 passes on VALIDATION)  --->  TEST (once, 4 arms x 3 passes)
```

- **Staged.** A candidate pays for the next stage only after passing the cheaper one: free checks, then about
  $5, then about $30, then about $3.
- **Greedy with a flagged set.** The parent is the best flagged version. If its last two children were both
  rejected, the host moves to the next flagged version within 1.0 task. The proposer never chooses.
- **Deterministic acceptance.** Four conditions (ACC-1 to ACC-4): total at least the parent's mean; a predicted
  fix with the expected rule decision on it; at most one always-passed task lost; the fix repeats and no loss
  repeats. Confirmation re-runs cover only qualifying fixes and lost tasks (`03` G3.2), and a fix repeats only
  if the confirmation trial again shows the expected decision signature. E2 simulation of the real
  gate code (seed 20261201, 20,000 rounds per cell; `03` section 8), base parent with 5 noise passes: 2.2% false
  accept; 55.4% power for a true 2-task fix, 79.0% for a 3-task fix; 0.4% for a harmful change (13.4% when the
  harm comes with a 2-task fix). Pilot base: 5.9%, 56.5%, 73.7%, 1.2%. Second-generation parent: 0.3%, 40.1%,
  58.4%, 0.1% (EV-24).
- **A declared prediction with two forms.** The check plan predicts either that a rule decision appears where
  the parent never showed it, or that a refusal or deferral the parent always showed is removed (EV-64).
- **Sentinels.** Five trials of the parent run beside each full pass: 2 on the candidate's treatment tasks and
  3 on rotating always-passed tasks. They detect drift and catch a "never-passed" task that was only unlucky.
- **Scores without selection bias.** A flagged version's score is the mean of its fresh passes only; the pass
  that selected it is evidence, not score. The base's score is the mean of its noise passes.
- **Finalists and one test.** EVOLVE scores are selected for being high, so they are inflated (*design-review
  simulation*, not reproduced: by 0.6 to 1.0 task after 6 rounds). VALIDATION picks the winner; TEST measures it
  once. If the base wins on VALIDATION, no evolved version goes to TEST.
- **Manual promotion.** Nothing is committed during the rounds. After them, `evolve.py promote <cNNN>` commits
  a flagged version on branch `evolver/main`; it reaches `main` by pull request.

Why this and not the alternatives. The one-line groundings summarise the design review; they were not checked
again when this document was written.

| Alternative | Why not | Grounding |
|---|---|---|
| A plain greedy loop with a model critic (the homework-2 loop) | Kept as the skeleton; the critic is replaced by the activation gate | Homework 2: a one-proposal greedy loop took the search score from 0.30 to 0.70 and the held-out score from 0.27 to 0.67 for about $47. Its report asks for tighter admission when the intended mechanism never fires |
| Summaries or ledgers in place of raw traces | The proposer reads raw traces and a deterministic rendering | Meta-Harness ablation: proposers given raw traces did better than those given summaries |
| Accept on a higher total alone | Totals within the noise band are not evidence; small changes are preferred | RRSI: accept only outside a noise band measured on repeated base runs, and regularise change size |
| A strict "must beat the best" gate | ACC-1 asks for the parent's mean, not its best pass; evidence of mechanism carries the decision | AGORA: a relaxed gate keeps useful changes that a strict one drops under noise |
| Population or archive search (DGM, AlphaEvolve, the owner's homework 1) | Needs hundreds of evaluations; the budget buys about 12 full passes | DGM: the value is the archive of all attempts and choosing under-explored parents. Both are kept: append-only archive, fewest-children tie-break |
| Pareto fronts over tasks (GEPA) | 20 binary tasks at one attempt give fronts made of noise; merging breaks attribution | Same noise figures as above |
| Ledger pipeline with several roles (the owner's HarnessEvolution) | More sessions, more cost, more places for a leak; one proposer with the archive does the same job | Homework 2 result above |
| In-team reflection (the team edits its own rules per task) | No outer gate, no held-out check, and it changes the kernel | "Rethinking": multi-agent gains shrink or vanish at matched compute, so the comparison must be gated and cost-matched |
| No declared prediction | Without one, any flip counts as success | AHE: each change declares a checkable prediction, scored against measured flips. Here: `check_plan.json` and ACC-2 |

## 7. Requirements

**P0** is required to call the Evolver done. **P1** should ship. **P2** is cut first. Detail columns point to
`02` (architecture), `03` (gates, selection, acceptance), `04` (proposer and evidence) and `05` (evaluation
protocol). Pointers name sections (§) or ids of those documents.

| Id | Requirement | P | Detail |
|---|---|---|---|
| | **Loop** | | |
| EV-1 | A round runs SELECT, PROPOSE, STAGE 0, STAGE 1, STAGE 2, STAGE 3, RECORD and ends in exactly one outcome: `flagged`, `rejected:<code>` or `void:<reason>` | P0 | 02 §1, §4 |
| EV-2 | The host never calls a model. Gate, selection and decision code is pure: same inputs, same outputs | P0 | 02 EA-3, EA-8 |
| EV-3 | The loop stops on a dollar cap, the maximum number of full passes (default 6), the maximum number of rounds, a `STOP` file, or when no flagged version has a never-passed task. It does not stop on consecutive rejections. A hold (EV-63) pauses the run without ending it | P0 | 02 EA-2, EA-27, EA-46 |
| EV-4 | One CLI: `init`, `noise`, `run`, `status`, `setup-check`, `promote`, `finalists`, `test`, `report`, `raise-cap`, `release-hold`, with the stated exit codes. Every command takes `--run` | P0 | 02 EA-9 (exit code 4, paused by a hold: EA-46) |
| EV-5 | `readjudicate <cNNN>` recomputes a stored decision from disk and prints any difference, without rewriting it | P1 | 02 EA-8 |
| | **Archive** | | |
| EV-6 | The archive is append-only. Every candidate, whatever its outcome, keeps its version folder, proposal, check plan, gate results, traces, costs and decision | P0 | 02 §2.2 |
| EV-7 | Archive ids are `cNNN` from a run-global counter and are never reused. `meta.json` maps each id to a version folder named `v<NNN>-<slug>` | P0 | 02 EA-11, EA-33 |
| EV-8 | Every file under `runs/` is written atomically. `decision.json` is written exactly once per candidate | P0 | 02 EA-10, EA-12 |
| EV-9 | Promotion is manual and happens after the rounds: `evolve.py promote <cNNN>` commits a flagged version to `decorum/versions/` on branch `evolver/main`, by one commit that contains that folder only; it reaches `main` by pull request. Nothing is committed during the rounds, so promotion can never block the loop | P1 | 02 §10 |
| | **Selection** | | |
| EV-10 | Task classes (`always`, `never`, `flaky`, `unknown`) are recomputed from scored attempts each time they are used. For a treatment task, "the parent never passed it" means 0 passes pooled over all attempts of the parent and of all its ancestors | P0 | 03 §1 (CLS-1 to CLS-6) |
| EV-11 | The score of a flagged version is the mean of the totals of its fresh passes only; the stage 2 pass that selected it is evidence, not score. The base's score is the mean of its noise passes. Scores are exact fractions. Classes still use all attempts | P0 | 03 SC-1 to SC-3 |
| EV-12 | The host selects the parent: the top flagged version, or the next one within 1.0 task when the top has stalled. Void candidates do not count, and only rejections at stage 1 or later count toward a stall | P0 | 03 §2 |
| EV-13 | The preservation task and the sentinels are picked by the host from a seed, and any implementation reproduces the pick. The sentinel order is fixed once over all 20 tasks | P0 | 03 PRES-1, SENT-1, SENT-2 |
| | **Proposer** | | |
| EV-14 | One session per round, 45-minute timeout, model set in the configuration, in a container around an exported copy of the kernel-lock commit (EV-61) | P0 | 02 §9 (EA-47, EA-48); 04 §1, EP-5, EP-6 |
| EV-15 | It may change only the child version folder: `rulebook.yaml`, `rules/*.ts`, rule tests, `manifest.json`. Limits: 3 rule files, 5 rulebook keys, 400 changed lines | P0 | 03 G0.2 to G0.5 |
| EV-16 | It writes `proposal.md` (six headings) and `check_plan.json` to `out/`, outside the version folder. Hook requests go to `out/hook-requests/` and the host files them | P0 | 02 §5.4, EA-44; 03 G0.1, G0.9; 04 EP-2, EP-41 |
| EV-17 | One repair turn in the same session if stage 0 fails; none after later stages. An unchanged child is rejected with no repair turn | P0 | 03 §3; 02 §4 |
| EV-18 | The prompt is one committed template. It asks for one mechanism, a diagnosis from raw traces, and a justification that does not depend on any one task | P0 | 04 §11, §12 |
| | **Gates** | | |
| EV-19 | Stage 0 runs the phase 1 gate and the Evolver checks (outputs present, diff guard, change present, allowed files, size, leak scan, check plan, proposal headings) and reports every finding | P0 | 03 §3 |
| EV-20 | Stage 1 runs 2 treatment tasks and 1 host-picked preservation task once. It passes only if all trials are valid, there are zero rule errors, and activation holds on a treatment task for the check plan's form (EV-64): the expected rule, hook and effect count reaches `min_count`, or is 0 for a removal. Task pass or fail does not block | P0 | 03 §4 |
| EV-21 | Stage 2 runs all 20 EVOLVE tasks once, with 5 sentinel trials of the parent started in the same window: 2 on the candidate's treatment tasks and 3 on rotating always-passed tasks. A treatment task the parent passes is marked flaky and cannot count as a fix. Two or more always-sentinel flips in one round, or a cumulative always-sentinel pass rate below 80% after at least 9 trials, set a hold (EV-63) and cause one full re-run of the parent. More than 3 invalid trials stop the pass early | P0 | 03 §5 (SENT-1 to SENT-3, G2.6, G2.7); 02 EA-46 |
| EV-22 | Stage 3 applies ACC-1 to ACC-4. Confirmation trials are bought only when ACC-1 to ACC-3 hold. Confirmation re-runs cover only qualifying fixes and lost tasks, and a fix repeats only if its confirmation trial passes and shows the expected decision signature. A flagged version then gets one fresh full pass, tracked in `state.fresh_pending` and retried once. If the budget stops the fresh pass (exit 3), the version stays flagged, is scored on what it has, and the run stops with reason `budget` | P0 | 03 §6, G3.2, G3.5; 02 EA-51 |
| EV-23 | Outcome strings are a fixed list. A void candidate is neither rejected nor a child of its parent | P0 | 03 §7, §9 |
| EV-24 | A checked-in simulation runs the real gate and selection code on `reference_model.yaml`, which the Evolver team writes from the design-review parameters. It reports false accept and power for three scenarios: a base parent with 5 passes, the pilot base with 3 passes, and a flagged (second-generation) parent. Its figures replace the design-review figures in every document. The gates are not tuned to any figure; if null false accept exceeds 15% in any scenario the owner decides before E8 | P1 | 03 §8 (SIM-1 to SIM-6) |
| | **Evidence** | | |
| EV-25 | `runs/<run-id>/candidates/` has exactly the agreed evidence layout. `digest.py` builds it from trial folders | P0 | 02 §2.2; 04 §3, §4 (EP-10 to EP-18) |
| EV-26 | Evidence holds EVOLVE tasks only, pass or fail only, and no verifier output | P0 | 02 EA-5, §12 |
| EV-27 | `trial.md`, `tasks/index.md` and `history.md` are rendered by deterministic code: same input, same bytes | P0 | 02 §5.8, §5.9; 04 §6, §7 (EP-18, EP-22 to EP-28) |
| EV-28 | The workspace holds a read-only copy of the evidence (hard links where the file system allows, never symbolic links), with absolute host paths scrubbed from the copied files. A changed evidence file voids the candidate and stops the run | P0 | 02 EA-32 e, EA-47; 04 EP-43 |
| | **Backend** | | |
| EV-29 | Every trial runs through `evaluate.sh` with the flags frozen at the contract freeze. A non-zero exit is returned to the host, never raised | P0 | 02 §6 |
| EV-30 | `evaluate.sh` and `collect.py` implement phase 1 E-15 and E-16: incremental `results.json`, `--attempts`, `--resume`, `--retry-infra`, `--tasks`, per-rule `--rule-mode`, `--dry-run`, cost and invalid caps, and validity as `valid`, `rule_invalid` or `infra_invalid` | P0 | Phase 1 07 §8; 02 §6.3 (EA-53) |
| EV-31 | A fake backend and a fake proposer drive whole rounds in-process at no cost; the simulation uses the same fake backend in memory. The `faux` backend runs the real command line at no cost | P0 | 02 §6.4, §6.5 |
| EV-32 | At most one paid evaluation window runs per host | P1 | 02 §8 (EA-52) |
| | **Cost** | | |
| EV-33 | Every charge is an entry in `spend.json` with a bucket, written before the state's marker. Totals are recomputed from entries | P0 | 02 EA-20 |
| EV-34 | A run cap and a rounds cap are checked before each round and each paid state. Every stage reserve is the planned number of trials times the fallback trial cost ($1.50), not a fixed dollar figure. The money for the finalists and the test is reserved before the rounds: a round is admitted only if the money left, less that reserve, covers the round's reserve. Every paid call carries `--max-cost-usd` | P0 | 02 EA-21, EA-22, EA-50 |
| EV-35 | No cost is recorded as 0 on a paid backend. A missing cost is charged at a stated fallback, and every spend report prints the estimated share | P0 | 02 EA-23 to EA-25 |
| | **Resumability** | | |
| EV-36 | `run` always resumes, and so does `noise`, call by call. A kill in any state loses no finished trial, charges nothing twice and leaves at most one candidate void. Files of a state are written in a fixed order with the stage marker last | P0 | 02 EA-14, EA-45, EA-49 |
| EV-37 | A timeout kills the whole process group. A failing runner, gate or proposer ends in a recorded outcome, never a crash of the loop | P0 | 02 EA-16, EA-17, EA-32 g, h |
| EV-38 | Before every paid state the host checks the kernel hash, the candidate's version hash and the configuration hash | P0 | 02 EA-13 |
| | **Isolation and leaks** | | |
| EV-39 | The proposer's environment is built from an allow-list, with a synthetic `HOME` and `TMPDIR` inside the workspace. It holds no trial-model key, has no web access and cannot run trials | P0 | 02 EA-32 a to c, f |
| EV-40 | The proposer reads the whole of `decorum/kernel/` and `decorum/prompts/`, and under `decorum/evolver/` only `guides/` (starting at `guides/README.md`), `reference/`, `contracts/`, `check.sh`, `new_version.sh` and the read-only `kernel.lock`. `README.md`, `evaluate.sh`, `collect.py`, `loop/`, `splits/`, `runs/`, `results/`, the lock scripts and `hook-requests/` are not in the workspace. Nor are the project's git history, any version folder other than the child, the parent, `v000-base` and those in the evidence, or any comparison rulebook (`c-hand`, `c-star`, `c-open`) | P0 | 02 §9.1, EA-31, EA-47; 04 EP-7 to EP-9 |
| EV-41 | VALIDATION and TEST task lists and results are never in a workspace or under `candidates/`. No proposer session starts after the rounds have ended | P0 | 02 §12 |
| EV-42 | No task id, repository name or 8-token span of task text from any split appears in an added line of a rule file or the rulebook | P0 | 03 G0.7 |
| EV-43 | A change outside the child folder and `out/` is detected after the session by the host's diff guard and rejects the candidate | P0 | 02 EA-32 d, e; 03 G0.2 |
| | **Evaluation protocol** | | |
| EV-44 | Three repository-disjoint splits (EVOLVE 20, VALIDATION 20, TEST 30) are built by a seeded script (SHA-256 ordering with a fixed seed string recorded in the pre-registration) and frozen with hashes before the noise run | P0 | 05 §2 (XP-1 to XP-7) |
| EV-45 | The pre-registration checklist is committed and signed in two steps. Signature 1 (`signed_by`, date, splits hash, kernel hash) covers the tier, the splits and the lock and comes before the noise run; `evolve.py noise` requires it. Signature 2 covers the full checklist, with "setup check passed" and the comparison-rulebook line, and comes before round 1; `evolve.py run` requires it | P0 | 05 §18; 02 EA-9 |
| EV-46 | Noise run: the base version, 5 passes on EVOLVE (3 in the pilot), made as separate one-pass `evaluate.sh` calls that resume one by one. It sets the task classes and the score of `c000` and is phase 1's baseline | P0 | 05 §4 (XP-11); 02 EA-49 |
| EV-47 | Setup check, in its own run (part (a) before the noise run, parts (b1) and (b2) before round 1 and normally before the noise run too), hard cap $60: whole rounds on the fake backend and fake proposer; the agent's dry run; one real round on 3 tasks, preceded by a 2-pass noise run on those tasks, with no fresh pass and at most one task swap. The 3-task canaries of the comparison rulebooks (EV-65) are its part (c), `evolve.py setup-check --part c`: about $15 for three, entered in the setup run's ledger and counted beside the $60 in the spend outside the protocol. Nothing from it can be flagged in the real run | P0 | 05 §5; 02 EA-9 |
| EV-48 | Finalists: the top 2 flagged versions (by EV-11 score) and the base, 2 passes each on VALIDATION. The winner is the highest mean; an evolved version must beat the base to win. If the base wins, no evolved version goes to TEST | P0 (full tier) | 05 §8 |
| EV-49 | TEST runs once: winner, base, winner with `describe_only` applied only to the rules added or changed relative to the base (the evolved delta), `c-hand`; 3 passes each (`test.attempts: 3`), started together in one window. Limit: a change to a rulebook value cannot be made describe-only | P0 | 05 §9 (XP-21, XP-22, XP-36), §13 |
| EV-50 | Optional arms at 1 pass: `c-star`, `c-open`, single agent. Reported as descriptive only | P2 | 05 §9 |
| EV-51 | Scoring is identical across arms: one infra re-run, rule-caused invalid counts as a fail. Unscored trials are handled by one rule only: a task with no scored attempt in an arm is dropped from that arm's comparisons (XP-26) | P0 | 05 §10 |
| | **Reporting** | | |
| EV-52 | `finalists.py` computes pass@1, pass@k, pass^k and paired bootstrap intervals over tasks from the results files, with a fixed seed | P0 | 05 §11 |
| EV-53 | The report data include the best-of-N curve of the base (an upper bound, from an oracle selector) with N*, the smallest N at which it reaches the winner's pass@1; the Evolver's spend by bucket; and the cost per trial per arm | P0 | 05 §12 |
| EV-54 | EVOLVE scores are never reported as results, and no per-round significance is claimed | P0 | 05 §11 |
| EV-55 | Every report table and figure is generated by a script from a named data file | P1 | 05 §16 |
| EV-56 | `status` prints phase, round, flagged versions with scores, the current state, and spend per bucket with money left | P1 | 02 EA-38 |
| EV-57 | One JSON log line per transition, call, charge and decision. No environment value is logged | P1 | 02 §11 |
| | **Added by resolutions R18, R19** | | |
| EV-58 | With a non-faux backend `evaluate.sh` refuses a kernel hash that differs from `kernel.lock`. Before `kernel.lock` exists it runs only with `--allow-unlocked`, and `results.json` then carries `unlocked: true`. Unlocked results are never used for the noise run, the rounds, the finalists or the test | P0 | 02 EA-39; phase 1 E-15 |
| EV-59 | Each run records in `state.json` the git commit of the guides its proposers read (`guides_commit`); guides and references are not hash-locked | P0 | 02 §5.2, EA-43 |
| EV-60 | The finalists (validation) and test runs have their configuration keys, stage cost caps and commands (`finalists`, `test`, `report`) defined in the architecture, and `finalists/plan.json` freezes the winner and the arms before the first TEST trial | P0 | 02 EA-9, §5.14, §6.6; 05 §8, §9 |
| | **Added by the review fixes of 30 November 2026** | | |
| EV-61 | Proposer isolation. The workspace is an exported copy assembled by the host (`git archive` of the lock commit, then `git init` and one commit), not a git worktree: it has no project git history, no loop code, no splits and no runs. The session runs in a container (Docker) with only the workspace mounted read-write (`evidence/` and every repository path other than the child folder and `out/` read-only), a synthetic `HOME`, an allow-listed environment, `TMPDIR` inside the workspace, and network egress limited to the model API endpoint. `meta.json` records `isolation_level` (`container`, `container_open_net` or `host_user`). Paid rounds require `container`; anything else needs the owner's written acceptance in `preregistration.md` | P0 | 02 §9 (EA-47, EA-48, EA-54); 04 EP-43 |
| EV-62 | `budget.run_usd` is a hard cap: 1,400 for the full protocol (plan about $1,260) and 600 for the pilot (plan about $525). A validation or test call is capped at the smaller of its arm cap and the money left divided by the arms remaining. A cap is raised only by `evolve.py raise-cap --usd X --reason "..."`, which is logged and reported as a deviation | P0 | 02 §7 (EA-21, EA-41, EA-50) |
| EV-63 | Holds. `backend.py` appends one line to `host/fingerprints.jsonl` per `evaluate.sh` call. A changed returned model id, a failed noise-run health check or the drift trigger of EV-21 sets `state.hold {reason}`. No round starts under a hold. Only `evolve.py release-hold --reason "..."` clears it, and the reason is logged | P0 | 02 EA-46, §5.2, §5.16; 05 §14 (XP-44) |
| EV-64 | The check plan has two forms and `allow` is not a permitted effect. Appearance: the effect is `refuse`, `defer`, `notify` or `route` with `min_count` at least 1, and in every traced parent attempt on each treatment task the count for that rule, hook and effect is below `min_count` (CP-7). Removal: the effect is `refuse` or `defer` with `max_count` 0, valid only if the parent's count is at least 1 in every traced attempt on that task. Activation (EV-20) and ACC-2 are evaluated against the chosen form | P0 | 03 CP-1 to CP-7 |
| EV-65 | The comparison rulebooks (`c-hand`, and `c-star`, `c-open` if used) are frozen before round 1 with their hashes in `preregistration.md`. Each must pass `check.sh` and one 3-task EVOLVE canary with zero rule errors (`evolve.py setup-check --part c`; about $5 each, about $15 for three, counted in the spend outside the protocol); that canary is the only run they get before TEST. They are never in a proposer workspace. The `c-hand` author reads only `c000`'s noise-run evidence | P0 | 05 §3 (XP-10, XP-42), §5; 02 EA-9 |
| EV-66 | E2 computes the minimum detectable effect of the test with the real analysis code (the pre-registered two-sided paired bootstrap), for 3 passes per arm and for the pilot. That figure is written into `05` and the wording of conclusions before signature 2 of the pre-registration (EV-45) | P0 | 05 §11 (XP-40) |
| EV-67 | Primary analysis, pre-registered. The claim is "supported" only if C1 (winner minus base), C2 (winner minus `c-hand`) and C3 (winner minus its `describe_only`-delta twin) all have 95% intervals that exclude zero. Otherwise each comparison is reported on its own as shown or not shown. Also reported: base minus `c-hand`, the describe twin minus base (the effect of the rule text), estimates per repository and the leave-one-repository-out range | P0 | 05 §1, §11 (XP-37 to XP-39) |
| EV-68 | Hand-over to phase 1 after the noise run: `c000`'s attempt folders (each with its `summary.json`) and a generated rule-activity table (rule decisions by rule, hook and effect). `results.json` alone does not carry rule activity | P0 | 05 XP-12; 06 WE8.2 |
| EV-69 | Paid runs launch on Prime Intellect by default (`backend: prime`, about 10 trials in parallel, R24), through the existing `scripts/run_prime.py`. One local host is the fallback | P0 | 02 §6; 06 WE5.9 |
| EV-70 | The pilot tier is a deviation from the agreed protocol and the owner must sign it. It includes a minimal validation: the best flagged version and the base, 1 pass each on VALIDATION (about $60) | P0 (pilot tier) | 05 §17 (XP-43) |
| EV-71 | Fallback order when E7 slips: `evolve.py noise` may start once setup-check part (a) has passed, tag `phase1-m6a` exists and the pre-registration carries signature 1, which covers the splits and the lock (EV-45). Parts (b1) and (b2) and signature 2 gate only the rounds. The fallback report on EVOLVE covers the baseline, `c-star` and `c-open`, never `c-hand` | P0 | 05 XP-41; 06 §12 |
| EV-72 | The leak scan also flags rare tokens: a token of task text that occurs in no other task and in no kernel, prompt or guide file, when it appears in an added line | P2 | 03 G0.7 |

## 8. Dependencies on phase 1

Ids refer to the phase 1 documents as amended at the contract freeze.

| Needed | Phase 1 ids | Needed by |
|---|---|---|
| Frozen contracts and fixtures, tag `phase1-contracts` | Milestone MC, WC.1 to WC.7, Q-MC-1 | E0; everything after |
| Version folder, manifest, hashes | V-1 to V-3; E-1 to E-5 | E1, E4 |
| `new_version.sh --dest`; `check.sh --out`, which writes only to `--out` and `$TMPDIR` and takes no git locks; `check.sh --workspace` for the proposer's exported copy (step 2 recomputes the hash over the hash-locked paths and compares it with `kernel.lock`, needing no git history; of step 3 the record `outside_change` is skipped there with code `workspace`, because the host's diff guard enforces it, and `frozen_content` still runs; `02` EA-54). In the main checkout step 3 looks only at uncommitted changes outside the version folder, and `check.sh` accepts a version folder outside `decorum/versions/` (the host's own copy) | E-5, E-6, E-6a; Q-M6-1 | E4 (stubbed), E7 (real) |
| `evaluate.sh` contract (with `--allow-unlocked`, `--dry-run` and the per-rule `--rule-mode`), faux backend, scoring rules | E-15, E-15a, E-16 | E5 |
| Launcher contract: a `run_baseline.sh` and adapter section in `contracts/cli.md` (version, task list, concurrency, rule mode, dry run, job folder), owned by phase 1, with rule mode passed through to the launcher | WC.4; W3.5 | E5 |
| Frozen at MC besides the schemas: the `kernel.lock` format (JSON, phase 1 E-7; with a fixture `kernel.lock`), the output of `hash kernel`, `hash version` and `hash tree`, the job folder and reward file locations, and the hook-to-effects table `contracts/hook-effects.json` (the Evolver's `loop/hook_effects.json` is generated from it and checked against it) | WC.3, WC.4, WC.6; Q-MC-1 | E0, E2 |
| Trial folder: `summary.json` with counts by rule, hook and effect, `rule_errors`, `validity`; `forum.jsonl` rule-decision events; one `.jsonl` per agent | TR-4a, TR-5, TR-6; E-13; N-1, N-3 | E2, E3 |
| Complete `api.ts` (20 hooks, state view, `effect` field) | WC.2; H-1 to H-20; resolutions R2, R4 | E2 (check plan), E4 |
| Real forum trials | Milestone M4, tag `phase1-m4` | E6 |
| Real gate and kernel lock; guides (not hash-locked, starting at `guides/README.md`). A tagged artefact "draft guides, Q-M6-8 green" is due with `phase1-m6a` | Milestone M6a, tag `phase1-m6a`; E-7, E-9; Q-M6-8 | E7, E8 |
| Rule mode `describe_only`, settable per rule (`--rule-mode <rule-key>=describe_only`, R16) | K-7a (P0); E-15 | E9 |
| `c-hand` frozen with hashes (and `c-star`, `c-open` if used) before round 1; its author works from `c000`'s noise-run evidence, so W6.7 is fed by E8. Playbook and team library frozen | E-17; W6.7; milestone M6b; Q-M6-9 | E8 (round 1), E9 |
| Dataset file format, and in `contracts/layouts.md` how a task id resolves to its instruction text and metadata (repository, language, reference-patch size); `datasets.py save` | WC.5; E-15b | E3, E5 |
| No commit to a hash-locked path between the lock and the end of the test | Phase 1 05 §0; E-6 step 2; resolutions R1, R9 | E8, E9 |

What phase 1 gets back: the noise run as its baseline (AC-12), handed over as `c000`'s attempt folders with
their `summary.json` files and a generated rule-activity table (EV-68); the agent's half of the dry run (AC-10,
E-12); and the `evaluate.sh` text for guide `04-checking-and-evaluating.md`.

**Rule-decision logging.** Every refuse, defer, notify and route decision is one event in `forum.jsonl` (rule,
hook, effect, task, thread, member, reason). Allow decisions are counted (evaluations and allows per rule and
hook in `summary.json`) but not logged one by one. Rule errors are logged as events. This is what "the kernel
logs every rule decision" means in all documents. The gates read the counts only
(`04` EP-19, EP-20).

## 9. Acceptance criteria

The Evolver is done when all of these hold. `07-test-plan.md` maps each to named tests.

| Id | Criterion |
|---|---|
| AC-E1 | On the fake backend and fake proposer, a scripted run produces at least one `flagged`, one rejection at each of stages 0 to 3 and one void candidate, with the outcome codes of `03` §9, and the same seed gives byte-identical `decision.json`, `history.md` and `tasks/index.md` files. |
| AC-E2 | Every worked example and edge case of `03` §6 and §10 is a passing unit test of `gates.py` and `select.py`. |
| AC-E3 | Killing the host in each state of `02` §4 and running `run` again ends in the same archive as an uninterrupted run, with equal `spend.json` totals. |
| AC-E4 | The acceptance simulation runs the real `gates.py` and `select.py` on `reference_model.yaml` and reports false accept and power for the three scenarios of EV-24; the minimum detectable effect is computed with the real analysis code (EV-66). Both sets of figures are recorded for the report and replace the design-review figures. |
| AC-E5 | `evaluate.sh --backend faux` passes phase 1 test Q-M6-5, `evaluate.sh --dry-run` launches nothing, and one real 2-task call on the M4 kernel (made with `--allow-unlocked`, so marked `unlocked: true`) returns a `results.json` that validates against the frozen schema. |
| AC-E6 | Isolation, live: a real proposer session ran with `isolation_level: container`. From it a network call to anything but the model API fails; no trial-model key is in the environment; `HOME` is synthetic; the workspace holds no project git objects, no absolute host path, no sibling candidate and no comparison rulebook; a write outside the child folder and `out/` is refused or detected; and no VALIDATION or TEST file is reachable. |
| AC-E7 | The evidence folder of a real trial validates against the layout of `02` §2.2 and contains no verifier output and no non-EVOLVE task. |
| AC-E8 | The setup check of `05` §5 passes inside its $60 hard cap: the agent's dry run (phase 1 AC-10) and one real round on 3 tasks reach a recorded outcome, with cost taken from the session and the results, not estimated. |
| AC-E9 | The splits exist, are repository-disjoint, exclude the `ansible-smoke` repository from VALIDATION and TEST, and their hashes are in the signed pre-registration file. |
| AC-E10 | Every call of the noise run finished and `task_classes.json` is written; phase 1 has `c000`'s attempt folders and the rule-activity table for its baseline write-up (EV-68). |
| AC-E11 | The rounds ended on a stated stop condition, and every candidate has a `decision.json`. |
| AC-E12 | The test ran once, and `finalists.py` regenerates every table and figure of `05` §16 from the data files, among them the verdict of the primary analysis (EV-67). |
| AC-E13 | `spend.json` totals equal the sum of the `results.json` costs and proposer costs, and the estimated share is stated. |
| AC-E14 | The comparison rulebooks used in the test were frozen before round 1 with their hashes in the pre-registration, passed `check.sh` and their 3-task canary with zero rule errors, and were in no proposer workspace (EV-65). |
| AC-E15 | On fakes: a changed model id and a failed noise health check each set `state.hold` and no round starts until `release-hold`; a run at its cap goes on only after `raise-cap`; a round is refused when the money left, less the reserve for finalists and test, does not cover it. All three are in the log (EV-34, EV-62, EV-63). |

AC-E1 to AC-E7 and AC-E15 can be met before the kernel lock. AC-E8 to AC-E14 need phase 1 milestones M4, M6a
and M6b.

## 10. Milestones

Ids are fixed. Work items, owners and estimates are in `06-implementation-plan.md`.

| Step | Outcome | Needs from phase 1 | Paid runs |
|---|---|---|---|
| E0 | Contracts and fixtures frozen (joint; equals MC), tag `phase1-contracts` | Joint work, days 1 and 2 | None |
| E1 | Archive, fake backend, loop skeleton: whole rounds run on the fake | MC | None |
| E2 | Gates, selection, acceptance simulation | MC | None |
| E3 | Digest and rendering: evidence layout from fixture trials | MC | None |
| E4 | Workspace (exported copy), container isolation and the real proposer session, against a stubbed gate | MC | One proposer session, at most $10 |
| E5 | `evaluate.sh`, collector, the launch through `scripts/run_prime.py`, the three splits | MC; M3 for a real launch | None (`faux`, dry run) |
| E6 | Integration with real trials (unlocked, EV-58) | M4 | At most $25 |
| E7 | Integration with the real gate; the setup check, which includes the agent's dry run | M6a; draft guides (Q-M6-8 green) | Integration at most $40; setup check at most $60 |
| E8 | Noise run, then the comparison rulebooks frozen, then the rounds | Kernel lock (M6a); splits frozen; setup check part (a) passed and signature 1 before the noise run; the whole setup check passed and signature 2 before round 1 (EV-45); `c-hand` delivered before round 1 | About $150 + $330 + $60 (planned) |
| E9 | Finalists, test, report data | M6b; `describe_only` | About $180 + $540 (planned) |

E1 to E5 run in parallel with phase 1 M0 to M4. E6 to E9 are in sequence and wait for phase 1. Under the
fallback of EV-71 the noise run of E8 may start before parts (b1) and (b2) of the setup check have passed.

**Schedule position (estimates; an open decision for the owner).** Estimates say no real trial is possible
before `phase1-m4` (working day 17 to 26, counted from 1 December 2026) and `phase1-m6a` (working day 19 to
28). By 11 December 2026 only fake-backend work can be complete. Pilot results are estimated for about 4 to 15
January 2027 and the full protocol for about 12 to 25 January 2027. These are estimates, not measurements or
commitments. The 13 December report therefore cannot contain Evolver results unless the owner changes scope;
this is the owner's open decision (phase 1 O-5, Evolver O-E3).

## 11. Budget tiers

Planned at about $1.50 a trial. These are plans, not measurements.

| Item | Full | Pilot (a signed deviation, EV-70) |
|---|---|---|
| Noise run | 5 passes: $150 | 3 passes: $90 |
| Rounds (proposer, canary, full pass, sentinels, confirmation) | 6 rounds: about $330 | 3 rounds: about $165 |
| Fresh passes of flagged versions | About $60 | About $30 |
| Finalists on VALIDATION | 3 versions x 2 passes: $180 | Minimal: best flagged and base x 1 pass: $60 |
| TEST | 4 arms x 3 passes: $540 | 2 arms (winner, base) x 2 passes: $180 |
| **Planned total of the protocol** | **About $1,260** | **About $525** |
| Hard cap of the run (`budget.run_usd`) | $1,400 | $600 |
| Setup check, outside the total | At most $60 (hard cap) | At most $60 (hard cap) |
| Canaries of the comparison rulebooks (`setup-check --part c`), outside the total | About $15 (3 rulebooks, about $5 each) | About $5 per comparison rulebook frozen for the run; none if none is used |
| Integration (E4, E6, E7), outside the total | At most $75 | At most $75 |
| Minimum detectable effect on TEST at 80% power: design-review approximation (one-sided 5%, no effect heterogeneity; optimistic) | 11 points (3 passes) | 14 points (2 passes) |
| The same: independent check with the pre-registered two-sided bootstrap | About 14 to 18 points | About 17 to 21 points |
| The same: computed in E2 with the real analysis code (EV-66), sparse fixes | About 18 points | About 21 points |
| The same, diffuse effects | About 13 points | About 16 points |
| Arms that address the claim | Base, `describe_only`, `c-hand` | Base only (`describe_only` is added first if money remains, R11) |

**Budget.** The full protocol is planned at about $1,260. The run's hard cap (`budget.run_usd`) is $1,400; the
difference is contingency for early-rejected rounds and drift re-runs, not planned spend. Up to about $150 of
integration, setup-check and comparison-canary spend is outside that total (E4, E6 and E7 integration at most
$75; setup check at most $60, a hard cap; the 3-task canaries of the three comparison rulebooks, about $5 each,
about $15). The pilot is planned at about $525 with a hard cap of $600, plus the same.

The gap between plan and hard cap is contingency: rounds rejected early cost less than planned and leave room
for more rounds, and a drift re-run of the parent costs about $30. The money for the finalists and the test is
reserved before the rounds (EV-34), so the rounds cannot spend it. A cap moves only by `evolve.py raise-cap`
(EV-62).

Optional arms (`c-star`, `c-open`, single agent, 1 pass each) add up to about $135 and are in neither total.
If the fallback of EV-71 is taken, phase 1's fallback report needs one EVOLVE pass each of `c-star` and
`c-open`, about $30 per pass, also outside the protocol budget.
Running time, derived and not measured. Paid runs use Prime Intellect at about 10 trials in parallel by default
(R24; 83 minutes per 20-task pass): about 65 run hours for the full tier (3 to 4 days with margins) and about
28 for the pilot (1.5 to 2 days). One local host at about 5 hours per 20-task pass is the fallback only: about
210 run hours for the full tier and about 90 for the pilot. The binding constraint for dates is phase 1's build
time, not run time.

## 12. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| The kernel lock (M6a) arrives after the 13 December report (by the estimates of section 10 it does) | High | High | The report states the design, the E2 acceptance-simulation figures, the design-review simulation figures that remain (labelled not reproduced) and the fake rounds; pilot tier afterwards; resolution R6 (phase 1 reports the baseline first); open question O-E3 |
| The test cannot detect the expected effect: about +1.6 tasks of 20 (8 points) expected (*design-review simulation*, not reproduced) against a minimum detectable effect of about 18 points with sparse fixes and about 13 with diffuse effects, computed in E2 with the real analysis code (EV-66; about 14 to 18 points by an independent check; the design review's 11 points is an optimistic approximation) | High | High for the claim | Stated before the run (`05` §19): the experiment can support "beat the base and one hand-written rulebook by a large margin" or "not detected"; intervals are always reported |
| No candidate is flagged in 6 rounds | Medium | Medium | A valid result: the base is final and the report says so (`05` §8) |
| A false accept is flagged (E2 simulation, seed 20261201, 20,000 rounds per cell: 2.2% per no-effect candidate with the base as parent, 5.9% in the pilot, 0.3% with a second-generation parent; `03` section 8) | Medium | Medium | The fresh pass alone sets the score; VALIDATION picks the winner; the base can win, and then no evolved version goes to TEST; above 15% in any E2 scenario the owner decides before E8 |
| The gain comes from rule text in prompts, not enforcement | High | High for the claim | The `describe_only` arm, applied to the evolved delta only; its limits are stated in `05` §13 |
| Provider or model drift between the noise run and later rounds | Medium | High | Parent sentinels each round (3 always-passed tasks, with a per-round and a cumulative trigger), drift re-run, a fingerprint per call and a hold on a changed model id (EV-63), pinned model snapshot, all test arms in one window |
| A leak of held-out data or grades to the proposer | Low | Fatal for the claim | EV-39 to EV-43; the container and the exported copy of EV-61; `05` §15 checklist; AC-E6 |
| The proposer games the activation gate (a rule that fires but does nothing useful) | Medium | Low | Activation alone never flags: ACC-2 needs a fix on that task and ACC-4 needs it to repeat |
| E2's figures differ from the design-review figures | Medium | Medium | E2's figures replace them in every document; the gates are not tuned; null false accept above 15% in any scenario goes to the owner before E8 (O-E7) |
| Proposer spend or a trial's cost is recorded wrongly (a homework-2 bug) | Medium | Medium | EV-35; AC-E13 |
| A kernel relock during the run | Low | High | The host stops on a changed hash (EV-38); a relock voids the run |
| Infrastructure failures consume rounds | Medium | Medium | One infra retry; void outcomes do not count against a parent; early abort |
| `c-hand` is weak, so beating it shows little | Medium | Medium | Frozen with its reasoning before round 1; reported as one hand-written rulebook, not as "fixed topologies" in general; base minus `c-hand` is reported beside C2 |
| The container's egress allow-list cannot be built | Medium | Isolation weaker than specified | Fallback: no web tools and shell network denied by the CLI sandbox setting; `isolation_level` records what ran; paid rounds then need the owner's written acceptance (O-E6) |
| The pilot flags nothing | High (a substantial chance) | Medium | Said before the run; the pilot is a signed deviation (EV-70); its report then gives the noise run and the round log |
| Spend runs past the plan (early-rejected rounds admit more rounds; drift re-runs) | Medium | Medium | Hard cap $1,400 with the finalists and test money reserved first (EV-34, EV-62); `raise-cap` is logged |

## 13. Decisions already made (30 November 2026)

| Id | Decision |
|---|---|
| D-E1 | Staged greedy loop with an append-only archive and a flagged set. One proposal per round. |
| D-E2 | Host code selects the parent and decides acceptance. No model critic anywhere. |
| D-E3 | The proposer edits rules and the rulebook only, within 3 rule files, 5 rulebook keys and 400 changed lines (owner decision of 2026-12-01; was 2, 3 and 150). |
| D-E4 | Treatment tasks must be tasks the parent never passed: 0 passes pooled over all attempts of the parent and all its ancestors. The host picks the preservation task. |
| D-E5 | The acceptance rule has four conditions (ACC-1 to ACC-4). A flagged version gets one fresh full pass, and its score is the mean of its fresh passes only. |
| D-E6 | Splits: EVOLVE 20, VALIDATION 20, TEST 30, repository-disjoint, frozen before the noise run. |
| D-E7 | TEST runs once with four arms at 3 passes: winner, base, winner with `describe_only` on the evolved delta (R16), `c-hand`. |
| D-E8 | Archive ids are `cNNN`; `proposal.md` and `check_plan.json` live beside the version folder, not in it. |
| D-E9 | Parent sentinels are a second `evaluate.sh` call in the same window: 2 on the candidate's treatment tasks and 3 on rotating always-passed tasks. "Canary" has two uses: stage 1 of a round, and the 3-task check of a comparison rulebook (EV-65); the sentinels are neither. |
| D-E10 | The contract freeze is the joint milestone MC on days 1 and 2. The Evolver team owns `evaluate.sh`, the collector, the splits and the agent's half of the dry run. |
| D-E11 | The Evolver runs only against the M4 kernel or later. Phase 1's cut 9 (evolve on the M3 kernel) is withdrawn (R5). |
| D-E12 | The loop is Python 3.11+, standard library and pyyaml, tested with pytest. |
| D-E13 | The homework-2 bugs listed in the agreed design are not inherited; each has a requirement here (EV-7, EV-35, EV-37, EV-39, EV-26). |
| | **Review fixes, 30 November 2026** (they override D-E1 to D-E13 and the resolutions where they conflict) |
| D-E14 | The proposer works in a container around an exported copy of the lock commit. The git-worktree design is dropped. Evidence is copied, never linked by symbolic links (EV-61, EV-28). |
| D-E15 | The plan stays about $1,260; the hard cap is $1,400 (pilot: plan about $525, cap $600). Finalists and test money is reserved before the rounds. Reserves are planned trials times $1.50 (EV-34, EV-62). |
| D-E16 | Promotion is manual, after the rounds, by `evolve.py promote <cNNN>` on branch `evolver/main`, merged to `main` by pull request (EV-9). |
| D-E17 | The check plan has an appearance form and a removal form; `allow` is not a permitted effect; CP-7 is added; a fix repeats only with the expected decision signature (EV-64, EV-22). |
| D-E18 | Sentinels are 2 treatment-task trials and 3 rotating always-task trials; the drift trigger has a per-round and a cumulative form and sets a hold (EV-21, EV-63). |
| D-E19 | The primary analysis is the conjunction of C1, C2 and C3; base minus `c-hand` and the text effect are also reported (EV-67). |
| D-E20 | If the base wins on VALIDATION, no evolved version goes to TEST (EV-48). |
| D-E21 | Comparison rulebooks are frozen before round 1, get one 3-task canary, and are never in a workspace (EV-65). |
| D-E22 | The pilot is a deviation the owner signs, with a minimal validation (EV-70). |
| D-E23 | E2's simulation and minimum-detectable-effect figures replace the design-review figures in every document (EV-24, EV-66). |
| D-E24 | The noise run is five one-pass calls. It may start after setup-check part (a), tag `phase1-m6a` and signature 1 of the pre-registration (signature 2 comes before round 1); the fallback report never includes `c-hand` (EV-46, EV-71). |

## 14. Open questions for the owner

| Id | Question | Options | Needed by |
|---|---|---|---|
| O-E1 | Budget tier | Full (planned about $1,260, hard cap $1,400) or pilot (planned about $525, hard cap $600), each plus up to about $150 of integration, setup-check and comparison-canary spend. The pilot is a deviation from the agreed protocol that the owner must sign (EV-70). It has only a minimal VALIDATION (best flagged and base, 1 pass each), no `c-hand` arm, and a `describe_only` arm only if money remains (R11), so it tests "evolution improves on the base" only, and it has a substantial chance of flagging nothing | Before the noise run |
| O-E2 | Is `c-hand` the one powered fixed comparison? | Yes (as agreed): `c-star` and `c-open` are descriptive at 1 pass. Or drop the optional arms. Or fund one of them at 3 passes (about $135 more) | Before signature 2 of the pre-registration (before round 1) |
| O-E3 | Schedule position for 13 December (R5, R6, R23). By the estimates no Evolver result can exist on that date | (a) Keep the scope: the 13 December report holds the design, the E2 acceptance-simulation figures, the design-review simulation figures that remain (labelled as not reproduced) and the fake rounds; the pilot on the M4 and M6a kernel follows (results estimated for about 4 to 15 January 2027). (b) As (a), with the full protocol (about 12 to 25 January 2027). (c) Change the scope so that a real result can exist earlier; only the owner can do this. Under R6, if E7 or E8 slip, phase 1 reports the baseline, `c-star` and `c-open` on EVOLVE first (never `c-hand`; about $30 per pass, outside the protocol budget); the noise run may then start as EV-71 says; the Evolver team launches those passes, or the research lead if the team is unavailable (R10) | Now |
| O-E4 | Proposer model | One pinned model snapshot for the whole run. It may differ from the trial models. A stronger model costs more per session, but proposer sessions are a small share of planned spend | Before E4 ends |
| O-E5 | Who signs the pre-registration, and who may read VALIDATION and TEST task text | Proposed: all three team members sign; only the person who builds the splits reads the lists | Before the noise run |
| O-E6 | If the container's network allow-list cannot be built, do paid rounds run at `isolation_level` `container_open_net` or `host_user`? | Accept in writing in `preregistration.md`, with the fallback of EV-61 in force; or wait until `container` works | Before round 1 |
| O-E7 | If E2 finds a null false-accept rate above 15% in any of its three scenarios | Accept and state it; tighten the rule (a design change, re-simulated); or reduce the rounds | Before E8 |

## 15. Decisions made here

Where the agreed design is silent, the simplest option was chosen.

1. Goals G1 to G7 and acceptance criteria AC-E1 to AC-E13 are new wording of the agreed design; they add no
   behaviour.
2. Priorities: promotion to `decorum/versions/`, `readjudicate`, the host lock, the simulation, `status` and
   logging are P1; the optional test arms are P2; everything else is P0.
3. The setup check is capped at $60 and kept outside the tier totals, as are the integration spend of E4, E6
   and E7 (at most $75) and the comparison canaries (about $15): up to about $150 in all (R21, R25, as amended
   by the review fixes).
4. The pilot's two test arms are the winner and the base, 2 passes each; `describe_only` is added first if
   money remains (R11). The pilot's minimal validation is the best flagged version and the base, 1 pass each.
5. Milestone table lists dependencies and paid runs only; estimates and owners are left to `06`.
6. The review fixes are added as EV-61 to EV-72, AC-E14, AC-E15, D-E14 to D-E24, O-E6 and O-E7, at the end of
   their series; no id was renumbered. Where a fix changes an earlier requirement, the row was reworded in
   place.
7. In the pilot, if the base wins the minimal validation, TEST is not run: the pilot's one comparison (C1)
   needs an evolved winner, and no evolved version may go to TEST after losing on VALIDATION.

Conflicts found while writing, all settled by the resolutions and the consistency pass of 30 November 2026:

1. Workspace contents and hook requests. Settled by R3, R8 and R12: `02` §9.1, EA-31, EA-32 d and `03` G0.2
   now match EV-16 and EV-40. Under `decorum/evolver/` the workspace holds only `guides/`, `reference/`,
   `contracts/`, `check.sh`, `new_version.sh` and the read-only `kernel.lock`; hook requests go to
   `out/hook-requests/` and the host files them. Since the review fixes the workspace is an exported copy in a
   container, not a git worktree (EV-61).
2. Guides commit. Settled by R1 and R18: `state.json` has the field `guides_commit` (`02` §5.2, EA-43).
3. Finalists and test. Settled by R18: `02` EA-9 and §6.6 define the commands, keys and caps; `05` uses them
   and `finalists/plan.json` (`02` §5.14) records the arms.
4. Confirmation re-runs. Settled by R17: they cover only qualifying fixes and lost tasks, as `03` G3.2 says,
   and the E2 simulation models exactly this.
