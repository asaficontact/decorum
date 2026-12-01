# 05 — Evaluation protocol

Status: draft for pre-registration · Phase 2 (Evolver).
Read after `01-prd.md` and `03-gates-selection-and-acceptance.md`. Step ids here start with `XP-`. Round rules
are in `03`; schemas, commands and flags are in `02-architecture.md`; this document does not restate them. It
is written so that it can be signed in two steps (section 18): signature 1, on the tier, the splits and the
lock, before the noise run; signature 2, on the full checklist, before round 1. Only the setup check and the
canaries of the comparison rulebooks, which are outside the protocol budget, are paid runs that need no
signature of their own. It is the single source
for the protocol: split construction (section 2), the setup check (section 5), the finalists, the test arms
and their command lines (sections 8 and 9). The commands (`evolve.py finalists`, `test`, `report`,
`setup-check`), configuration keys, cost caps and file schemas it uses are defined in `02` (EA-9, sections
5.1, 5.13 to 5.16 and 6.6).

Figures marked *design-review simulation* come from the design review. They are not measurements and have not
been reproduced; the figures E2 obtains replace them here and in every other document. Task ids, hashes and
dollar figures in examples are placeholders.

Words: a **pass** is one run over all tasks of a split; an **attempt** is one trial of one task; `--attempts N`
means N attempts per task, so a call with `--attempts 3` makes 3 passes. The configuration key for the test is
`test.attempts`.

---

## 1. Claim, comparisons and order of work

Claim under test: evolving the **enforced** rules of interaction of a multi-agent forum beats fixed
communication topologies, at equal models and limits.

Three planned comparisons on TEST, all on pass@1, each reported with a 95% interval (section 11):

| Id | Comparison | Question |
|---|---|---|
| C1 | Winner minus base | Did the search improve on its starting rulebook? |
| C2 | Winner minus `c-hand` | Does the evolved rulebook beat the best fixed rulebook a person wrote by hand? |
| C3 | Winner minus its `describe_only`-delta twin: the winner with its evolved rules in `describe_only` mode (XP-36) | Is the gain of the evolved change due to enforcement, or to the text the changed rules add to prompts? |

- **XP-37 Primary analysis (pre-registered).** The claim is called **supported** only if C1, C2 and C3 all
  have 95% intervals that exclude zero, each in the winner's favour. In every other case the claim is not
  called supported, and each comparison is reported on its own as shown or not shown (section 13). A
  conjunction of three tests needs no correction for multiplicity, and none is made; all three are always
  reported with estimate and interval. Everything else is descriptive (XP-38, XP-39).

Order: splits frozen (2) → lock and freeze (3) → setup check (5; part (a) at least) → signature 1 (18) →
noise run (4) → comparison rulebooks frozen and canaried (3, XP-42; `evolve.py setup-check --part c`) → setup
check parts (b1) and (b2) passed, if not already → signature 2 (18) → rounds (6, 7) → finalists on VALIDATION (8) → TEST once (9) →
analysis (10 to 13). `state.phase` only moves forward. Normally the whole setup check runs before the noise
run; XP-41 says what the noise run needs when parts (b1) and (b2) are late.

## 2. Splits

- **XP-1 Source.** SWE-bench Pro, public set, at one recorded dataset revision. Three splits: EVOLVE 20 tasks,
  VALIDATION 20, TEST 30.
- **XP-2 Repository-disjoint.** Every repository is assigned whole to one split. The public set has few
  repositories, so assignment is by repository, not by task.
- **XP-3 Exclusions**, applied before any draw:

  | Excluded | From | Why |
  |---|---|---|
  | The `ansible-smoke` repository | VALIDATION and TEST (it may be in EVOLVE) | Used for real smoke runs during development |
  | The task or tasks of the `ansible-smoke` dataset itself | All three splits | Run many times while building |
  | Every task run during development before the freeze (the October hard set: `base_forum/tasks/datasets/swe-pro-hard-mix-20-14vh-4h-2m.json`, ref `swe-pro-hard-mix-20-14vh-4h-2m@8d02c6a1daca`; `make_splits.py --dev-tasks`) | VALIDATION and TEST (they may be in EVOLVE) | The kernel, playbook and prompts were written with those traces in view |
  | Tasks whose image does not build or whose reference patch does not pass the verifier on our backend | All three splits | An environment fault is not a task. This check uses no agent run |

- **XP-4 Stratification.** No agent result is used. Every draw is made without a random generator: the
  candidates are ordered by the SHA-256 of `<seed string>:<candidate>` and taken in that order. The seed string
  is fixed, and it is recorded in `preregistration.md` and in `splits.lock.json`.
  1. Repositories are assigned so that each split has at least two programming languages and no repository
     supplies more than half of a split. Among assignments that satisfy this and XP-3, the first in the
     SHA-256 order is taken.
  2. Within a split, each repository gets an equal quota (remainders to repositories in name order).
  3. Within a repository, tasks are sorted by reference-patch size (changed lines) and cut at the median; the
     quota is drawn half from each side, in the SHA-256 order.
- **XP-5 Procedure.** A task's instruction text and its metadata (repository, language, reference-patch size)
  are resolved from its id as `contracts/layouts.md` defines; the script reads them that way and from nowhere
  else. One seeded script (`loop/make_splits.py`) builds the three lists and saves them with
  `datasets.py save` as `evolve-20`, `validation-20` and `test-30` under `decorum/evolver/splits/`
  (git-ignored). The same inputs and seed give the same lists. The script also writes
  `splits/splits.lock.json` (schema: `02` section 5.13): dataset revision, seed string, script commit,
  repository assignment, and per split the name, content hash and task count.
- **XP-6 Freezing.** The three content hashes are copied into the pre-registration file (section 18), which is
  committed. After that no task is added, removed or replaced, for any reason. A task that later proves
  unrunnable is excluded for every arm and listed in the report.
- **XP-7 Who may read what.**

  | Material | Proposer | `c-hand` author | Team | Host code |
  |---|---|---|---|---|
  | EVOLVE list and task text | Yes | Yes | Yes | Yes |
  | EVOLVE traces and evidence | Yes, of every finished candidate | Only `c000`'s noise-run evidence (XP-10) | Yes | Yes |
  | Comparison rulebooks (`c-hand`, `c-star`, `c-open`) | Never: they are in no workspace | Its own | Yes | `finalists.py` and the canary of XP-42 only |
  | VALIDATION and TEST lists and task text | Never | Never | Only the person who builds the splits | The leak scan (`leak.py` loads the task text of all three splits on the host and never returns held-out text) and `finalists.py` only |
  | VALIDATION and TEST results and traces | Never | Never | After the run that produced them | `finalists.py` only |

## 3. Kernel lock and frozen content

Nothing paid runs until every row is frozen and its hash or id is in the pre-registration file.

| Frozen | Recorded as | Frozen before |
|---|---|---|
| Kernel and prompts, with the other hash-locked paths (contracts, `check.sh`, `new_version.sh`, the lock scripts) | `kernel.lock` hash and commit (tag `phase1-m6a`) | The noise run |
| Guides and references (not hash-locked) | `state.guides_commit`, frozen at `init` and copied into the pre-registration | `init` |
| Base version `v000-base` (rulebook, rules, playbook, team library, limits) | `hash version` | The noise run |
| Trial models, thinking levels, backend, concurrency | Pinned model snapshot ids; `config.yaml` hash | The noise run |
| Harness: `evaluate.sh`, `collect.py`, launch scripts, `loop/` | Git commit | The noise run |
| Gate constants and budget caps | `config.yaml` hash (`02` §5.1) | `init` |
| Proposer model and prompt template | Model snapshot id; file hash | The first round |
| The three splits | Content hashes | The noise run |
| `c-hand` (and `c-star`, `c-open` if used) | `hash version`, in `preregistration.md` and in phase 1's `baseline-results.md` | Round 1 (after the noise run; XP-42) |
| Analysis code (`finalists.py`) and its seed | Git commit, in `preregistration.md` | The signature |

- **XP-8** A kernel relock after the noise run voids the run (`02` EA-13). The protocol restarts from the noise
  run.
- **XP-9** A harness fix after the noise run is allowed only if it does not change how a trial is launched or
  scored. It is logged as a deviation with its commit. A fix that changes scoring repeats the noise run.
- **XP-10** `c-hand`'s author reads the noise-run evidence of `c000` only (`runs/<run-id>/candidates/c000/`,
  handed over after the noise run): no candidate's proposal, version or traces. `c-hand` gets one run before
  the test and no other: the canary of XP-42.
- **XP-42 Comparison rulebooks: freeze and canary.** `c-hand`, and `c-star` and `c-open` if they are used, are
  frozen before round 1, and their `hash version` values are written, dated, into `preregistration.md`. Each
  must pass `check.sh` and one canary: 3 EVOLVE tasks, 1 attempt each, with zero rule errors. Task results of
  the canary do not matter and are not reported as results. The canaries are run by
  `evolve.py setup-check --part c` (`02` EA-9). Each costs about $5, about $15 for three; they are entered in
  the setup run's ledger and counted in the spend outside the protocol (section 17), not in the protocol total.
  This is the second use of the word "canary"; the first is stage 1 of a round (`03` section 4). A rulebook that fails `check.sh` or shows a rule error
  is fixed by its author and frozen again before round 1; after round 1 it does not change. The comparison
  rulebooks are never present in a proposer workspace (`02` EA-47).

## 4. Noise run

- **XP-11** `evolve.py noise`: the base version, 5 passes over EVOLVE in one window (3 in the pilot). The
  passes are 5 separate one-pass `evaluate.sh` calls (`02` EA-49: the call of `02` §6.3 with `--attempts 1` and
  `--abort-after-invalid 3`), made one after another. Each call resumes on its own: after a crash or a kill
  `evolve.py noise` continues the unfinished call with `--resume` and does not repeat a finished one. About
  $150; about 7 hours on Prime at 10 tasks in parallel (about 25 hours on one local host, the fallback). These
  are `c000`'s attempts and phase 1's baseline (AC-12). The base's score is the mean of the totals of these
  passes.
- **XP-12 Recorded.** In `task_classes.json` (`02` §5.10): total per pass, mean and standard deviation of
  totals; per task the pass pattern and class (`always` 5/5, `never` 0/5, `flaky`); the number of tasks that
  flipped; valid, `rule_invalid` and `infra_invalid` counts; cost and duration per trial; end reasons. Rule
  decisions by rule, hook and effect are not in `results.json`: they are read from the `summary.json` of each
  attempt folder of `c000` and written as a generated rule-activity table. Phase 1 receives the attempt
  folders and that table for its baseline write-up (`06` WE8.2).
- **XP-13 Checks before the rounds.** A failed check sets `state.hold` with reason `noise_health` (XP-44; `02` EA-46)
  and is reported to the owner. No round starts under a hold; after the owner answers, the operator clears it
  with `evolve.py release-hold --reason "..."`. Remedy fixed in advance for two of the checks: with fewer than
  2 never-passed tasks or fewer than 5 always-passed tasks there are no rounds; the base is reported as the
  result and the owner is informed.

  | Check | Threshold |
  |---|---|
  | Infrastructure errors after one retry | At most 10% in every pass |
  | Rule errors under the base | Zero |
  | Never-passed tasks | At least 2 (a check plan needs them). Fewer: no rounds |
  | Always-passed tasks | At least 5 (sentinels need them). Fewer: no rounds |
  | Cost per trial | Within 1.5 times the planned $1.50, or the budget is re-planned |

- The noise run measures variation inside one window. Variation between days is covered by sentinels (14).
- **XP-41 Fallback order.** If parts (b1) and (b2) of the setup check are late (step E7 slips), `evolve.py
  noise` may start once three things hold: part (a) of the setup check has passed, the tag `phase1-m6a` exists
  (the kernel is locked), and `preregistration.md` carries signature 1, which covers at least the tier, the splits
  and the lock (section 18; the host checks it). Parts (b1) and (b2) then gate only the rounds: `evolve.py run`
  refuses to start a round until both have passed and the full checklist carries signature 2. Phase 1's fallback report on EVOLVE (the baseline,
  `c-star` and `c-open`, about $30 per pass, outside the protocol budget) never includes `c-hand`, which gets
  no run before the test except the canary of XP-42.

## 5. Setup check

Purpose: prove the pipeline, not a candidate. This section is the one definition of the setup check (R20);
`02` EA-9, `06` step E7 and `07` Q-E7-2, Q-E7-3 and Q-E7-6 follow it. It is its own run. Part (a) passes before
signature 1 and the noise run; parts (b1) and (b2) pass before signature 2 and round 1, and normally before the
noise run too (XP-41); part (c) runs after the noise run and before round 1 (XP-42). Run folder `setup` (`--run setup`,
`run.kind: setup`, `run.slug: setup`), so nothing in it can be flagged in the real run, and `promote` is
refused in it. Its complete configuration is printed in `02` section 5.1 (`datasets.evolve: setup-3`,
`noise.passes: 2`, the caps). Its spend is reported on its own line.

| Part | What runs | Pass criteria |
|---|---|---|
| (a) Fake, free | `evolve.py setup-check --part a` with `backend: fake` and `proposer.kind: fake`, in a temporary run folder: rounds ending flagged, rejected at each stage and void; one kill and resume per state | `01` AC-E1 and AC-E3 |
| (b1) Agent dry run | `evolve.py setup-check --part b1`. A real proposer session in the real workspace, given phase 1's exercise (E-12): add `task.verify` as `v001-example`, a child of the base. Then real `check.sh`, then one real trial of the result on one task of `setup-3`. The dry run is not a candidate of the archive: its files are under `runs/setup/host/dry-run/` and its costs are entries of the setup run's `spend.json` | Gate exits 0; the trial is valid with zero rule errors; no change outside the child folder and `out/`; the agent's notes on the guides are filed with phase 1 |
| (b2) Capped real round | `evolve.py setup-check --part b2`. Dataset `setup-3`: 3 EVOLVE tasks picked by the operator, 2 expected to fail and 1 expected to pass. A 2-pass noise run on them (two one-pass calls, 6 trials), then one round with the normal prompt through every state the outcome allows. No fresh pass is run in the setup check, even if the candidate is flagged | Below |
| (c) Comparison canaries | `evolve.py setup-check --part c`, after the noise run and before round 1. For each frozen comparison rulebook (`c-hand`, and `c-star`, `c-open` if used): one `evaluate.sh` call on 3 EVOLVE tasks, 1 attempt each (XP-42). About $5 each | Every trial valid with zero rule errors; task results do not matter |

Pass criteria for (b2). Task results do not matter.

- The session ends inside its timeout; its cost comes from the session log, not the fallback.
- Live isolation: `meta.json` records `isolation_level: container`; a network call from the session to
  anything but the model API fails; no trial-model key is in its environment; `HOME` is synthetic; the
  workspace has no project git history, no absolute host path in its evidence, no comparison rulebook and no
  VALIDATION or TEST path. A level other than `container` passes only with the owner's written acceptance in
  `preregistration.md`.
- Stage 0 runs the real gate and writes `check-result.json`; the diff guard reports only allowed paths.
- Every `evaluate.sh` call finishes and returns a schema-valid `results.json` with `complete: true`; validity
  is classified; the activation count is read from `summary.json`.
- Evidence folders match the layout of `02` §2.2 and hold no verifier output.
- The host is killed once during the canary and `run` resumes with no lost or repeated trial.
- The round ends in a recorded outcome other than `void:workspace_failed`, `void:proposer_failed`,
  `void:evidence_modified`.
- `spend.json` equals the sum of the calls' costs.

Hard cap: `budget.run_usd: 60` for the setup run. It covers (b1) and (b2). The canaries of part (c) (XP-42,
about $5 each, about $15 for three) are entered in this run's ledger beside that cap, each call with the
canary stage cap of $8 (`02` EA-9); with them the spend outside the protocol is up to about $150 (section 17).
If the 2-pass noise run leaves no never-passed task, the operator swaps one task and repeats it, at most once,
inside the cap. A failed setup check is fixed and run again. Signature 2 of the pre-registration is given only
after the whole setup check has passed, and round 1 starts only after it; the noise run needs part (a) and
signature 1 (section 18).

## 6. Rounds

`evolve.py run`. The rules are `03` §2 to §7; nothing here changes them. Logged for the report, per round,
from `meta.json`, `decision.json` and `spend.json`:

- Selection: parent, reason, versions passed over (`meta.selection`).
- Change: rule files, rulebook keys, changed lines, the proposal's Diagnosis and Change text (`meta.size`,
  `proposal.md`); the declared prediction (`check_plan.json`).
- Result: stage reached, outcome code, canary activation counts, full-pass total, parent mean, fixes,
  qualifying fixes, lost tasks, confirmation results (`decision.json`, `meta.canary`). Confirmation re-runs
  cover only qualifying fixes and lost tasks (`03` G3.2).
- Drift and cost: sentinel results (treatment-task and always-task trials apart), flips, holds, drift re-run,
  cost by bucket, proposer duration, repaired or not, `isolation_level` (`meta.sentinel`, `meta.costs`,
  `meta.proposer`).

- **XP-14** No person edits a candidate, a check plan, a decision or the prompt during the rounds. An operator
  action (restart, `STOP`, `evolve.py raise-cap`, `evolve.py release-hold`) is logged with its reason; a raised
  cap is also a deviation (section 18). Nothing is promoted during the rounds: promotion is a manual step
  after them (`evolve.py promote <cNNN>`, `02` section 10).
- **XP-15** VALIDATION and TEST are not run, read or opened during the rounds.

## 7. Stopping rule

The rounds end at the first of these (`02` EA-27), and the reason is recorded in `state.stop`:

1. Money: the run cap or the rounds cap cannot admit another round. The money for the finalists and the test
   is reserved first: a round is admitted only if the money left under the run cap, less that reserve, covers
   the round's reserve (`02` EA-22, EA-50). The run cap is a hard cap of $1,400 ($600 in the pilot) over a plan of
   about $1,260 (about $525); it moves only by `evolve.py raise-cap --usd X --reason "..."`, logged as a
   deviation.
2. Six full passes started (three in the pilot), or twelve rounds started.
3. No flagged version has a never-passed task left.
4. A `STOP` file. Allowed reasons, written into the file: the schedule date, an infrastructure outage, a
   protocol fault. Not allowed: stopping because the scores so far look good or bad.

There is no stop on consecutive rejections and no extension after a good round. A hold (XP-44; `02` EA-46) pauses the
rounds, with exit code 4, and is not a stop: after `release-hold` the run goes on under the same stop conditions. Once the rounds
end, no proposer session ever starts again in this run.

## 8. Finalists on VALIDATION

- **XP-16 Who.** The 2 flagged versions with the highest EVOLVE scores other than `c000` (order of `03` SEL-2),
  plus `c000`. The score of a flagged version is the mean over its fresh passes only: the stage 2 pass that
  selected it is evidence, not score. The base's score is the mean of its noise passes. A flagged version
  whose fresh pass could not be run (`state.fresh_pending`, `02` EA-51, `03` G3.5) is ranked on what it has, and the
  report says so. With one flagged version: that one plus `c000`. With none: VALIDATION is not run and the
  base is final.
- **XP-17 Runs.** `evolve.py finalists`. Each finalist, 2 passes on `validation-20`
  (`finalists.validation_passes`), all finalists started together in one window (the call form of section 9
  with `--attempts 2`, every rule enforced, cost cap per finalist the smaller of
  `stage_caps_usd.validation_arm` and the money left divided by the finalists still to run). About $180. Results go to `finalists/validation/<cNNN>/`, the scores to `finalists/validation.json`.
- **XP-18 Winner.** Validation score = sum over tasks of passes / scored attempts (the rule of `03` SC-2). The
  winner is the highest score. An evolved version wins only if its score is strictly above the base's. Ties
  between evolved versions: higher EVOLVE score, then lower id.
- **XP-19 If the base wins.** The base is final and the report says so, as the main result of the search. No
  evolved version goes to TEST then: not as an arm, not as a descriptive arm, never. The test runs three
  arms: base, base in `describe_only` mode (`--rule-mode all=describe_only`, because there is no evolved
  delta), `c-hand`. C1 is reported as "no evolved version beat the base on VALIDATION"; C2 and C3 are reported
  for the base; the claim is not supported (XP-37). The report adds that validation selection is noisy (2
  passes on 20 tasks), so this outcome does not show that no evolved version is better.
- **XP-20** VALIDATION is used once. Its scores choose the winner and are reported as selection data, not as
  the result.

## 9. The test

Run once, with `evolve.py test`, after the winner and the arms are fixed in `finalists/plan.json` (`02`
section 5.14). No arm is added, dropped or run again afterwards.

| Arm | Version | Mode | Rule mode | Passes | Role |
|---|---|---|---|---|---|
| `winner` | Winner's archived version folder | forum | `all=enforce` | 3 | C1, C2, C3 |
| `base` | `c000`'s version folder | forum | `all=enforce` | 3 | C1; best-of-N bound |
| `winner-describe` (the describe twin) | Same folder as `winner` | forum | `<rule-key>=describe_only` for each rule of the evolved delta; every other rule enforced (XP-36) | 3 | C3; the text effect (XP-38) |
| `c-hand` | `decorum/versions/c-hand` | forum | `all=enforce` | 3 | C2; base minus `c-hand` (XP-38) |
| `c-star`, `c-open` (optional) | `decorum/versions/c-star`, `c-open` | forum | `all=enforce` | 1 | Descriptive |
| `single` (optional) | `v000-base` | single | `all=enforce` | 1 | Descriptive |

90 trials per main arm, 360 in all, about $540. Derived running time: about 25 hours on Prime at 10 tasks in
parallel (about 90 hours on one local host, the fallback).

- **XP-21 One window, interleaved.** The host takes the evaluation lock once and starts one `evaluate.sh` call
  per arm within 60 seconds, in a seeded order. Every call makes its 3 passes in sequence, so pass `r` of every
  arm runs at about the same time. The arms share the task concurrency equally, and the total over all calls
  of the window is capped (`02` EA-52). Optional arms start in the same window.
- **XP-22 Invocations.** `<R>` is the run folder, `<W>` the winner's id, `<c>` the per-arm concurrency, `<x>`
  the arm's cost cap: the smaller of `budget.stage_caps_usd.test_arm`, which is 1.3 times the arm's planned
  cost ($175.50 at 3 passes), and the money left divided by the arms remaining (`02` EA-41). `<k1>`, `<k2>`, ... are the rule keys of the
  evolved delta (XP-36). `<T>` is the path of the TEST dataset file, `decorum/evolver/splits/test-30.json` (a
  dataset argument is always a file path, `contracts/cli.md`). These are the only definition of the test command lines.

  ```
  common: --backend <backend> --attempts 3 --concurrency <c> --retry-infra 1 --no-manifest-write --max-cost-usd <x>

  evaluate.sh <R>/candidates/<W>/version   <T>     --mode forum  --rule-mode all=enforce   <common> --out <R>/finalists/test/winner
  evaluate.sh <R>/candidates/c000/version  <T>     --mode forum  --rule-mode all=enforce   <common> --out <R>/finalists/test/base
  evaluate.sh <R>/candidates/<W>/version   <T>     --mode forum  --rule-mode <k1>=describe_only [--rule-mode <k2>=describe_only ...]
                                                                                           <common> --out <R>/finalists/test/winner-describe
  evaluate.sh decorum/versions/c-hand      <T>     --mode forum  --rule-mode all=enforce   <common> --out <R>/finalists/test/c-hand
  only if the base won VALIDATION (XP-19), in place of the two winner arms:
  evaluate.sh <R>/candidates/c000/version  <T>     --mode forum  --rule-mode all=describe_only <common> --out <R>/finalists/test/base-describe
  optional, with --attempts 1:
  evaluate.sh decorum/versions/c-star      <T>     --mode forum  --rule-mode all=enforce   <common> --out <R>/finalists/test/c-star
  evaluate.sh decorum/versions/c-open      <T>     --mode forum  --rule-mode all=enforce   <common> --out <R>/finalists/test/c-open
  evaluate.sh decorum/versions/v000-base   <T>     --mode single --rule-mode all=enforce   <common> --out <R>/finalists/test/single
  ```

  No `--abort-after-invalid`, no `--tasks` and never `--allow-unlocked`. A crash or timeout is followed by the
  same call with `--resume`.
- **XP-23 Finished calls.** "Complete" means only that the call finished (`complete: true` in its
  `results.json`). The analysis uses every scored trial of every finished call of all planned main arms; no
  pass is dropped because another arm lacks a trial. Unscored trials are handled by XP-26 and by nothing else.
  A call stopped by its cost cap is resumed after the owner agrees and the cap is raised with
  `evolve.py raise-cap --usd X --reason "..."` (`02` EA-50); that is logged as a deviation.
- **XP-24** Each call's cost is charged to bucket `test` (VALIDATION: `validation`) in `spend.json`.
- **XP-36 The describe arm (R16).** `winner-describe` applies `describe_only` only to the rules that were added
  or changed relative to the base (the evolved delta): every rule key whose file `rules/<key>.ts` is in the
  winner's version folder and is absent from `c000`'s or differs from it. `finalists.delta_rules` computes the
  list, `finalists/plan.json` records it as `describe_rules`, and the call passes one
  `--rule-mode <rule-key>=describe_only` per key (phase 1 K-7a, E-15). Every other rule stays enforced, so C3
  isolates enforcement of the evolved change. Limits, stated in the report:
  1. A change to a rulebook value (a rule's value, a kernel option, a thread type) cannot be made
     describe-only. Such a change stays enforced in both arms and C3 does not measure it.
  2. For a built-in rule the winner changed, the whole rule is described and not enforced in this arm,
     including what it enforced in the base.
  3. If the delta has no rule file (the winner changed rulebook values only, or only deleted a rule), the arm
     is left out of `plan.json` before the test starts and C3 is reported as "not testable for this winner".
     The claim cannot then be called supported (XP-37).
  4. A described but unenforced `defer` or `route` rule may mislead agents: they read that an action will be
     deferred or routed, and it is not. The twin can do worse for that reason alone, so C3 can overstate what
     enforcement adds.

## 10. Scoring rules

The same for every arm, every split and every stage. They are phase 1's rules (E-16), applied by `collect.py`.

| Trial | Counts as |
|---|---|
| `valid`, reward 1 | Pass |
| `valid`, reward 0 | Fail |
| `rule_invalid` (a rule error) | Fail. Never re-run |
| `infra_invalid` | Re-run once (`--retry-infra 1`); only the last run is scored. Still `infra_invalid`: not scored |

- **XP-25** No trial is re-run for any other reason, and no result is edited by hand.
- **XP-26 Unscored trials: the one rule.** A task with no scored attempt in an arm is dropped from every
  comparison that uses that arm, and the count is reported. A task with at least one scored attempt stays,
  with `y` computed over its scored attempts. Dropping is per task only: no pass and no arm is dropped. An arm
  with more than 10% unscored trials in a pass is marked in the tables.
- **XP-27** `finalists.py` refuses to combine results whose kernel hash, models, limits, backend or harness
  commit differ, refuses arms whose version hash is not the one in `finalists/plan.json`, and refuses any
  `results.json` with `unlocked: true` (`02` EA-39).

## 11. Statistics

Notation: arm `a`, task `i` of the 30, `y(a,i)` = passes / scored attempts of arm `a` on task `i`.

| Quantity | Definition |
|---|---|
| pass@1 of an arm | Mean of `y(a,i)` over tasks |
| pass@k | Share of tasks passed in at least one of `k` attempts (`k` = 3; tasks with all `k` scored) |
| pass^k | Share of tasks passed in all `k` attempts (same tasks) |
| Paired difference | `d(i) = y(A,i) - y(B,i)`; the estimate is the mean of `d(i)` in percentage points. Attempts are averaged within a task before differencing |
| Interval | Paired bootstrap over tasks: resample the 30 tasks with replacement 10,000 times, keeping each task's values for both arms together; two-sided 95% percentile interval; seed = `run.seed` |
| Interval for one arm's pass@1 | The same bootstrap on `y(a,i)` |
| Also reported per comparison | Tasks where `d(i) > 0`, `= 0`, `< 0` |

Minimum detectable effect (MDE) at 80% power with a paired comparison on 30 tasks. Three sets of figures
exist, and each is quoted with its label wherever the MDE is stated:

| Passes per arm | 1 | 2 | 3 | 5 |
|---|---|---|---|---|
| Design-review approximation (one-sided 5%, no effect heterogeneity), percentage points. It is optimistic | 19 | 14 | 11 | 9 |
| Independent check with the pre-registered two-sided bootstrap | | about 17 to 21 (the pilot) | about 14 to 18 | |
| Computed in E2 with the real analysis code (XP-40), sparse fixes (a share of tasks goes to p = 0.9) | | about 21 | about 18 | |
| The same, diffuse effects (a logit shift with a per-task spread) | | about 16 | about 13 | |

- **XP-40 MDE from E2.** Step E2 computes the MDE with the real analysis code of `finalists.py` (the two-sided
  paired bootstrap of this section, 30 tasks, 3 passes per arm, and the pilot's 2), on task models from
  `reference_model.yaml`, with effects that differ between tasks (`06` WE2.11; `07` Q-E2-22). That figure replaced
  the placeholder "<MDE from E2>" here, in sections 13, 17 and 19, and in the other documents, before signature 2
  of the pre-registration (section 18). E2 has computed it (`loop/tests/sim/reports/mde.json`; seed 20261201,
  2,000 simulated tests per effect and design, 10,000 resamples, the `mde` block of `reference_model.yaml`). The
  figure depends on how the effect is spread over tasks, so two are stated, each with its model, the conservative
  one first. **Sparse fixes** (a share of the tasks below p = 0.9 goes to p = 0.9, the shape of the reference
  model's fix-2 and fix-3): 17.9 points at 3 passes and 21.3 at 2, quoted as about 18 and about 21. **Diffuse
  effects** (a logit shift with a per-task spread of 1.0 on the logit scale): 13.4 and 15.9, quoted as about 13
  and about 16. With no effect, the share of intervals that exclude zero in either direction is 7.3% and 5.8%
  (sparse runs: 7.95% and 5.45%; pooled 7.6% and 5.6%); the share above zero is 3.5% and 2.75% (4.05% and 2.3%;
  pooled 3.8% and 2.5%). This exceeds the design figure of 6%; the owner decided (O-3, 2026-12-01) to keep this
  percentile bootstrap and state its measured calibration: `07` Q-E2-22 now bounds the null rate at 9% two-sided
  and 5% above zero (`docs/PRDs/status/handover/owner-decision-mde-calibration.md`).

Rules of reporting:

- **XP-28** A comparison is called "shown" (a difference "detected") only if its 95% interval excludes zero.
  Otherwise it is "not shown" and the wording of section 13 for a null applies. The estimate and interval are
  always given. Whether the claim is supported is decided by XP-37, not by any one comparison.
- **XP-29** No significance is claimed for any single round. Round outcomes are reported as decisions of the
  acceptance rule, with its simulated error rates (`03` SIM-1 to SIM-6).
- **XP-30** EVOLVE scores are never reported as results. They appear only in the search trajectory, labelled
  "EVOLVE, selected, biased upward" (*design-review simulation*, not reproduced: recorded scores exceed true
  gain by 0.6 to 1.0 task after 6 rounds, where the expected true gain is about +1.6 tasks of 20).
- **XP-31** Optional arms at 1 pass get an estimate and interval but no comparison claim.
- **XP-38 Two more contrasts, always reported**, with estimate and interval, as descriptive results: base
  minus `c-hand` (did the starting rulebook already beat the hand-written one?), and the describe twin minus
  base (the text effect: what the evolved rules' text does without enforcement). They are not part of the
  primary analysis.
- **XP-39 Per repository.** Every planned comparison is also reported per repository (estimate and number of
  tasks, no interval), with the leave-one-repository-out range: the smallest and largest estimate obtained
  when each repository in turn is left out. A result that depends on one repository is said to do so.

## 12. Matched compute

The search costs money once; the question is what the same money buys without it.

- **XP-32 Best-of-N bound.** From the base arm's attempts on TEST, the bound at N = the mean over tasks of the
  chance that at least one of `N` attempts drawn from that task's `k` scored attempts passed:
  `1 - C(k - s, N) / C(k, N)`, for `N` = 1 to 3 (1 to 2 in the pilot). The curve is called a bound in every
  table, figure and sentence: it is an upper bound on best-of-N, because it assumes an oracle that always
  picks a passing attempt, and no real selector reaches it. **N\*** is the smallest N at which the bound
  reaches the winner's pass@1; if it does not within the attempts measured, N* is reported as "above 3" ("above
  2" in the pilot). *Design-review simulation*, not reproduced, for the base: 64% at N=1, 73% at N=2, 77% at
  N=3, 84% at N=8. The same curve to N=5 from the noise run is shown labelled EVOLVE.
- **XP-33 Evolver spend**, from `spend.json`: each bucket, the estimated share, and three sums: rounds
  (`proposer` to `fresh`), search (rounds + `noise` + `validation`), everything. The setup run is a separate
  line, and so is the integration spend of E4, E6 and E7 (from the paid tests' reports); both are outside the
  protocol total.
- **XP-34 Cost per trial per arm**: mean, median and total cost of scored trials, so a winner that passes more
  by spending more per trial is visible.
- **XP-35 Break-even statement**, filled from the data:

  > The search cost $S. The winner's pass@1 on TEST was W%. The base's best-of-N bound reaches W% at N*
  > attempts per task (or does not reach it within the 3 attempts measured), at N* times the cost per
  > task. The search therefore pays for itself after about S / ((N* - 1) x c) tasks, where c is the base's
  > cost per trial; below that number, repeated attempts with a perfect selector are cheaper.

  If the winner's pass@1 is not above the base's, the statement is: "At this budget the search did not buy a
  gain that repeated attempts could not buy more cheaply."

## 13. Prompt versus enforcement, and wording of conclusions

`describe_only` (phase 1 K-7a) is set per rule: for a rule in that mode no handler runs and what it would
have judged is allowed, while the reference guide the agents read is byte-identical. `winner-describe` puts
only the rules of the evolved delta in that mode (XP-36). So that arm gives the agents the winner's full rule
text, enforces everything the base enforced through unchanged rules, and does not enforce the evolved rules.
Refusal reasons and notices of the evolved rules never appear in that arm, because those rules refuse nothing.

| Result | Wording to use |
|---|---|
| C1, C2 and C3 all above zero (XP-37) | "The claim is supported in this experiment: this evolved rulebook beat the base and one hand-written rulebook by a large margin, and enforcing its evolved rules added to describing them." |
| Any of C1, C2, C3 not above zero | "The claim is not supported by this experiment." Then each comparison in the words of its row below, as shown or not shown |
| C1 interval above zero | "The evolved rulebook passed more held-out tasks than the base (estimate, interval)." |
| C1 interval includes zero | "No difference between the evolved rulebook and the base was detected. The test could detect about 18 points if the gain is concentrated on a few tasks, or about 13 if it is spread over many (pilot: about 21 or 16); smaller effects are not excluded." |
| C1 interval below zero | "The evolved rulebook passed fewer held-out tasks than the base." Reported as the main result |
| C2 above zero | "The evolved rulebook beat one hand-written fixed rulebook." Not "fixed topologies" in general |
| C2 includes zero or below | "The evolved rulebook was not shown to beat a hand-written fixed rulebook." |
| C3 above zero | "Enforcing the winner's evolved rules passed more tasks than describing them. The gain is not explained by rule text alone." |
| C3 includes zero | "Enforcement was not shown to add to the rule text. A gain over the base, if any, may come from the text." |
| C1 above zero and C3 includes zero | "The search found a better rulebook; this experiment cannot say that enforcement is why." |
| The base won VALIDATION | "The search did not produce a rulebook that beat the base on VALIDATION." (XP-19). Caveat stated with it: "Validation selection is noisy (2 passes on 20 tasks); this does not show that no evolved version is better." |

What the wording may and may not say, at this size. The experiment can support "this evolved rulebook beat the
base and one hand-written rulebook by a large margin", or it can report "not detected". It cannot support a
general claim about all fixed topologies. The pilot has a substantial chance of flagging nothing.

Limits of C3 (XP-36). The describe arm covers rule files only: a change to a rulebook value cannot be made
describe-only, so C3 says nothing about that part of the winner's change. A changed built-in rule is switched
off whole, base behaviour included. A described but unenforced `defer` or `route` rule may mislead agents,
which can make the twin worse for a reason other than missing enforcement. And when the base won VALIDATION
the arm uses `all=describe_only`, which measures enforcement of the base's whole rulebook, not of an evolved
change.

## 14. Drift controls

| Control | What it does | Where |
|---|---|---|
| Parent sentinels | 5 trials of the parent beside every full pass: 2 on the candidate's treatment tasks and 3 on rotating always-passed tasks. If the parent passes a treatment task, that task is marked flaky and cannot count as a fix under ACC-2. Drift trigger, on the always-task sentinels only: 2 or more flips in one round, or a cumulative pass rate below 80% after at least 9 trials, counted per parent. On a trigger `state.hold` is set (reason `sentinel_drift`) and the parent is re-run in full; that re-run counts as a score pass of the parent (`03` SC-1) | `03` SENT-1 to SENT-3, G2.6, G2.7; `02` EA-46 |
| One window per comparison | Finalists together; all test arms together; no arm is compared with a run from another day | XP-17, XP-21 |
| Pinned model snapshot | Dated model ids for manager, members and proposer; no alias that can move | Section 3 |
| Provider fingerprint | Written by `backend.py` after every `evaluate.sh` call: requested model ids, the distinct model ids the provider returned in the session files, backend, start and end time | `runs/<run-id>/host/fingerprints.jsonl` (`02` section 5.16, EA-46) |
| Harness commit | Recorded at `init` and with every call; a change is a deviation (XP-9) | `host/evolve.log`, `fingerprints.jsonl` |
| Kernel hash | Checked before every paid state | `02` EA-13 |
| Guides commit | Recorded per run (guides are not hash-locked, resolutions R1 and R9) | `state.json` `guides_commit` |

- **XP-44 Holds.** `state.hold {reason}` is set when a returned model id differs from the one recorded at the
  noise run (reason `model_changed`), when a health check of the noise run fails (XP-13; `noise_health`), and
  when the drift trigger fires (`sentinel_drift`). Holds behave as `02` EA-46 says, which lists the states each
  reason blocks: under a hold no round starts, `evolve.py run` exits with code 4, and the owner is told. Only `evolve.py release-hold --reason "..."` clears it; the
  reason is logged and listed in the report. A drift re-run of the parent that the trigger started is
  finished before the hold is looked at again.

If a returned model id changes during the test window, the test is not stopped: it is reported with that
fact, per pass.

## 15. Leakage controls checklist

Each line is checked by a test or by the operator, and ticked in the pre-registration file.

- [ ] `splits/` is git-ignored and is not in the proposer workspace (`02` EA-31).
- [ ] The workspace is an exported copy: it holds no project git history, and its evidence is copied with
      absolute host paths scrubbed (`02` EA-47; `04` EP-43).
- [ ] No comparison rulebook (`c-hand`, `c-star`, `c-open`) is in any workspace.
- [ ] Every paid round ran with `isolation_level: container`, or the owner accepted another level in writing
      (`02` EA-48).
- [ ] The workspace holds no path containing `validation`, `test-30`, `finalists`, `host`, `splits`.
- [ ] `candidates/` holds EVOLVE tasks only; `archive.add_attempts` refuses any other dataset hash.
- [ ] Attempt folders hold no verifier output; evidence shows pass or fail only (`02` EA-5).
- [ ] The proposer's environment has no trial-model key and no network (`02` EA-32).
- [ ] The leak scan covers all three splits and reports held-out matches without detail (`03` G0.7).
- [ ] No proposer session starts once `state.phase` has left `rounds`.
- [ ] `c-hand` was frozen before round 1, got no run but its canary, and its author read `c000`'s noise-run
      evidence only (XP-10, XP-42).
- [ ] No commit after the lock to a hash-locked path (kernel, prompts, contracts, `check.sh`,
      `new_version.sh`, `lock_kernel.sh`, `generate.sh`), to the playbook or to the team library.
- [ ] No `results.json` used by the run has `unlocked: true`.
- [ ] No person opened VALIDATION or TEST task text or traces before the test finished, except the split
      builder (XP-7).
- [ ] The winner was fixed in `finalists/plan.json` before the first TEST trial.
- [ ] After the test, every rule file and rulebook of the winner was scanned again for TEST identifiers.

## 16. Report tables and figures

All are generated by `finalists.py` (`evolve.py report`) into `finalists/analysis/`. No number is typed by
hand.

| # | Table or figure | Data file |
|---|---|---|
| T1 | Splits: tasks per repository and language, hashes, exclusions | `splits/splits.lock.json` |
| T2 | Noise run: total per pass, mean, spread, class counts, flips, cost, invalid counts, rule activity | `task_classes.json`; the five noise `results.json` files; `c000`'s attempt folders |
| T3 | Round log: one row per candidate (fields of section 6) | `candidates/*/meta.json`, `decision.json` |
| T4 | Spend by bucket with the estimated share; setup run | `spend.json` (both runs) |
| T5 | VALIDATION: score per finalist per pass, the winner | `finalists/validation.json` |
| T6 | TEST arms: pass@1 with interval, pass@k, pass^k, unscored and rule-invalid counts, cost per trial | `finalists/test/<arm>/results.json` → `analysis/arms.csv` |
| T7 | Primary analysis: the verdict of XP-37; planned comparisons C1 to C3 and the two contrasts of XP-38: estimate, interval, tasks better, equal, worse | `analysis/paired.csv` |
| T8 | Minimum detectable effect as computed in E2 (XP-40), beside the two earlier sets of figures with their labels; the acceptance rule's simulated error rates as obtained in E2 for its three scenarios | `loop/tests/sim/` output |
| T9 | Matched compute: the best-of-N bound, N*, break-even statement | `analysis/oracle.csv`; `spend.json` |
| T10 | What the winner changed: lineage, rule files, rulebook keys, the proposals' Change text | Winner's and ancestors' `manifest.json`, `proposal.md` |
| T11 | Rule decisions by rule, hook and effect, per arm | `summary.json` through each `trial_dir` → `analysis/rule_activity.csv` |
| T12 | Deviations from this protocol (the pilot tier if taken, raised caps, released holds, an accepted isolation level) | `preregistration.md`; `host/evolve.log` |
| T13 | Per-repository estimates and the leave-one-repository-out range of each planned comparison (XP-39) | `analysis/per_repository.csv` |
| F1 | Search trajectory on EVOLVE, flagged and rejected, labelled "not a result" | `history.md`; `meta.json` |
| F2 | Per-task results on TEST, tasks by arms | `analysis/per_task.csv` |
| F3 | Planned comparisons with intervals | `analysis/paired.csv` |
| F4 | Best-of-N bound of the base with the winner's pass@1 and N* | `analysis/oracle.csv` |
| F5 | Lineage of candidates with outcomes | `meta.json` |

## 17. Pilot variant

The fallback of resolution R5, on the M4 and M6a kernel. Everything not listed is as in the full protocol.

- **XP-43 A signed deviation.** The pilot tier is a deviation from the agreed protocol. It is taken only if the
  owner signs it as such in `preregistration.md` before the noise run, and the report lists it first among the
  deviations (T12).

| Step | Full | Pilot |
|---|---|---|
| Noise run | 5 passes | 3 passes; `always` = 3/3, `never` = 0/3 |
| Rounds | 6 full passes | 3 full passes |
| VALIDATION | 3 finalists x 2 passes | Minimal validation: the best flagged version and the base, 1 pass each (about $60; `finalists.top_k: 1`, `finalists.validation_passes: 1`, cap $39 per finalist, `02` section 5.1). The evolved version is the winner only if its validation score is strictly above the base's (XP-18) |
| TEST | 4 arms x 3 passes | 2 arms (`winner`, `base`) x 2 passes, `--attempts 2`. If money remains, `winner-describe` is the first arm added (R11); it is written into `plan.json` before the test starts |
| Planned comparisons | C1, C2, C3 | C1 only; the primary analysis of XP-37 cannot be made |
| Minimum detectable effect: design-review approximation (optimistic) | 11 points | 14 points |
| The same: independent check with the two-sided bootstrap | About 14 to 18 points | About 17 to 21 points |
| The same: computed in E2 (XP-40), sparse fixes | About 18 points | About 21 points |
| The same: computed in E2 (XP-40), diffuse effects | About 13 points | About 16 points |
| Best-of-N bound | N = 1 to 3 | N = 1 to 2 |
| Planned cost | About $1,260 | About $525 |
| Hard cap of the run | $1,400 | $600 |

**Budget.** The full protocol is planned at about $1,260. The run's hard cap (`budget.run_usd`) is $1,400; the
difference is contingency for early-rejected rounds and drift re-runs, not planned spend. Up to about $150 of
integration, setup-check and comparison-canary spend is outside that total (E4, E6 and E7 integration at most
$75; setup check at most $60, a hard cap; the 3-task canaries of the three comparison rulebooks, about $5 each,
about $15). The pilot is planned at about $525 with a hard cap of $600, plus the same.

If no version is flagged in the pilot, or the base wins the minimal validation, TEST is not run (XP-19: no
evolved version goes to TEST after losing on VALIDATION); the report gives the noise run, the round log and
the validation scores. The pilot has a substantial chance of flagging nothing. It says nothing about fixed
topologies, because it has no `c-hand` arm, and nothing about enforcement unless the `describe_only` arm could
be added. The tier is chosen and written down before the noise run and is not changed afterwards.

## 18. Pre-registration checklist

Saved as `docs/PRDs/phase-2-evolver/preregistration.md`, committed and signed in two steps. It holds hashes,
never task ids of VALIDATION or TEST. Later deviations are appended, dated.

- **Signature 1, before the noise run.** It covers the lines marked (N): the pre-registration of the tier, the
  splits and the lock. It records `signed_by`, the date, the splits hash and the kernel hash. `evolve.py noise`
  requires it, with setup-check part (a) passed and the tag `phase1-m6a` (XP-41), and exits 2 without it.
- **Signature 2, before round 1.** It covers the whole checklist, with "setup check passed" (parts a, b1 and
  b2) and the comparison-rulebook line, which is always completed after the noise run. `evolve.py run` requires
  it and exits 2 without it.
- **Signature format** (MC decision, `decorum/evolver/contracts/CHANGELOG.md`). Each signature is one fenced
  block whose info string is `signature-1` or `signature-2`, holding `key: value` lines, one per key, in this
  order. `evolve.py` reads only these blocks; a block with a missing or empty key is not a signature.

  ```signature-1
  signed_by: <full name>
  date: <YYYY-MM-DD>
  splits_sha256: <SHA-256 of the bytes of decorum/evolver/splits/splits.lock.json, 64 lowercase hex>
  kernel_sha256: <kernel_sha256 of decorum/evolver/kernel.lock>
  ```

  ```signature-2
  signed_by: <full name>
  date: <YYYY-MM-DD>
  splits_sha256: <as in signature 1>
  kernel_sha256: <as in signature 1>
  setup_check_passed: <YYYY-MM-DD, the date parts a, b1 and b2 had all passed>
  ```

  `evolve.py noise` and `evolve.py run` compare `splits_sha256` and `kernel_sha256` with the files and exit 2 on
  a difference.

- [ ] (N) Tier: full or pilot. If pilot: the owner's signature under "deviation from the agreed protocol"
      (XP-43). Run id and seed.
- [ ] (N) Splits: dataset revision, the fixed split seed string, script commit, three content hashes
      (section 2).
- [ ] (N) Kernel hash and lock commit; base version hash; harness commit; `config.yaml` hash (section 3).
- [ ] (N) `guides_commit` (the guides and references every proposer of this run reads).
- [ ] (N) Analysis-code commit (`finalists.py`) and its seed.
- [ ] Trial model snapshot ids, thinking levels, limits, backend, concurrency.
- [ ] Proposer model snapshot id and prompt template hash.
- [ ] Gate constants and acceptance rule as in `03` at commit ___; simulation figures obtained in E2 for its
      three scenarios, and the owner's decision if null false accept exceeded 15% in any of them (`03` SIM-5).
- [ ] The minimum detectable effect computed in E2 (XP-40), written into sections 11, 13, 17 and 19.
- [ ] (N) Budget: planned total, hard cap (`budget.run_usd`), the reserve for finalists and test, and the stop
      conditions (section 7).
- [ ] (N) The remedy of XP-13: with fewer than 2 never-passed tasks or fewer than 5 always-passed tasks there
      are no rounds, the base is reported and the owner is informed.
- [ ] Finalist and winner rules (section 8), with the branch of XP-19: if the base wins on VALIDATION, no
      evolved version goes to TEST. Test arms, passes and invocations (section 9).
- [ ] Optional arms: which, if any.
- [ ] (N) Scoring rules (section 10), with the one rule for unscored trials (XP-26); statistics, seed and
      bootstrap size (section 11).
- [ ] The primary analysis (XP-37), the three planned comparisons, the two extra contrasts (XP-38), the
      per-repository reporting (XP-39) and the wording table (sections 1, 11 and 13).
- [ ] `isolation_level` of the proposer sessions as shown by the setup check: `container`, or the owner's
      written acceptance of another level, here.
- [ ] `c-hand` (and `c-star`, `c-open` if used): author named; hashes added, dated, before round 1, with the
      date `check.sh` and the 3-task canary passed (XP-42).
- [ ] Setup check passed on (date); leakage checklist of section 15 ticked for the lines that apply so far.
- [ ] Section 19 read and accepted.

## 19. What cannot be concluded at this budget

- **Small effects.** The minimum detectable effect of the test, computed in E2 with the real analysis code
  (XP-40), is about 18 points at 3 passes and about 21 in the pilot when the gain comes from fixing a share of
  tasks (sparse fixes), and about 13 and 16 when it is spread over many tasks (diffuse effects). Two earlier sets of figures stay quoted
  with their labels: the design-review approximation, 11 points at 3 passes and 14 in the pilot
  (one-sided 5%, no effect heterogeneity; optimistic), and an independent check with the pre-registered
  two-sided bootstrap, about 14 to 18 points at 3 passes and about 17 to 21 in the pilot. The expected true
  gain of the search is about 8 points on EVOLVE (*design-review simulation*, not reproduced) and probably
  less on held-out tasks. A null result is the likely outcome even if the search works, and it does not show
  that evolution has no effect.
- **What can be said at all.** The experiment can support "this evolved rulebook beat the base and one
  hand-written rulebook by a large margin", or it can report "not detected". It cannot support a general claim
  about all fixed topologies. The pilot has a substantial chance of flagging nothing.
- **Reliability of the search.** This is one run of the Evolver with one proposer model and one seed. It cannot
  say how often a run finds an improvement.
- **Fixed topologies in general.** Only `c-hand` is compared at full power, and it had an afternoon of a
  person's time and no evaluation run but one 3-task canary. `c-star` and `c-open` are one pass each. Vote and peer review are not
  in the test.
- **Why the winner works.** C3 covers the evolved rule files, not changes to rulebook values, switches a
  changed built-in rule off whole, and can be distorted by described but unenforced `defer` and `route` rules
  (section 13). The round log shows which rule decisions occurred on fixed
  tasks; that is evidence of mechanism on EVOLVE, not proof.
- **Matched compute beyond 3 attempts.** The best-of-N curve is measured to N=3 and is a bound: it assumes a
  perfect selector.
- **Other settings.** One benchmark, a few repositories, one pair of models, manager-led forums, one kernel.
  Tasks from one repository are not independent, so the task-level intervals are somewhat too narrow, and
  there are too few repositories to resample by repository. The per-repository estimates and the
  leave-one-repository-out range (XP-39) show how much one repository carries a result; they do not repair
  the intervals.
- **EVOLVE numbers.** Scores on EVOLVE and VALIDATION are selection data. Only TEST numbers are results.

## 20. Decisions made here

Where the agreed design is silent, the simplest option was chosen.

1. Step ids use the prefix `XP-`.
2. Splits: assignment by whole repository; equal quotas per repository; a median cut on reference-patch size;
   tasks run during development barred from VALIDATION and TEST; no replacement after the freeze (XP-2 to XP-6).
3. Hashes live in `splits/splits.lock.json` and in a committed `preregistration.md`.
4. `c-hand`'s author reads `c000`'s noise-run evidence only (XP-10); the comparison rulebooks are frozen
   before round 1 and get one 3-task canary (XP-42).
5. Health checks after the noise run and their thresholds (XP-13).
6. The setup check is a separate run with a 3-task dataset, a 2-pass noise run and a $60 hard cap, with no
   fresh pass and at most one task swap; the agent's dry run is its part (b1). Part (a) passes before signature
   1 and the noise run, the whole of it before signature 2 and round 1 (XP-41, section 18). Its part (c) is the
   canaries of the comparison rulebooks. Resolution R20 makes this the one definition.
7. Validation score uses the scoring of `03` SC-2; an evolved version must be strictly above the base (XP-18).
8. If the base wins, the test has three arms: base, base in `describe_only`, `c-hand`, and no evolved version
   goes to TEST (XP-19). With no flagged version, VALIDATION is skipped.
9. Interleaving: one call per arm with `--attempts 3`, all started together; cost cap 1.3 times plan, or the
   money left divided by the arms remaining if smaller; no `--abort-after-invalid` in the test (XP-21, XP-22).
10. "Complete" means the call finished. Unscored trials are handled per task only: a task with no scored
    attempt in an arm is dropped from that arm's comparisons (XP-23, XP-26).
11. Three planned comparisons whose conjunction is the primary analysis (XP-37), no multiplicity correction,
    two-sided 95% percentile bootstrap with 10,000 resamples.
12. Search spend for matched compute includes the noise run and VALIDATION; the break-even formula of XP-35.
13. `host/fingerprints.jsonl`, `finalists/plan.json`, `finalists/validation.json` and `finalists/analysis/` are
    files this protocol needs; since the consistency pass their schemas and the `finalists/` layout are in
    `02` (sections 2.2 and 5.13 to 5.16; R15, R18).
14. Pilot: a signed deviation (XP-43); minimal validation of the best flagged version and the base, 1 pass
    each; arms `winner` and `base`; no test if nothing is flagged or the base wins the validation.
    `describe_only` is the first arm added if money remains (R11).
15. The describe arm applies `describe_only` to the evolved delta only, with the limits of XP-36 (R16). When
    the base wins, its describe arm uses `all=describe_only`.
16. Added by the review fixes of 30 November 2026, at the end of the series: XP-37 (primary analysis), XP-38
    (two more contrasts), XP-39 (per-repository reporting), XP-40 (MDE from E2), XP-41 (fallback order),
    XP-42 (comparison rulebooks), XP-43 (pilot as a signed deviation), XP-44 (holds); table T13. Reworded in
    place: XP-4, XP-5, XP-7, XP-10 to XP-14, XP-16, XP-17, XP-19, XP-21 to XP-23, XP-26, XP-28, XP-32, XP-36,
    sections 5, 13, 14, 15, 17, 18 and 19.
17. Where the review left a detail open, the simplest reading was taken: "exclude zero" in XP-37 means in the
    winner's favour; in the pilot, a base that wins the minimal validation means no test; the canaries of
    XP-42 run after the noise run (`setup-check --part c`) and are entered in the setup run's ledger, counted
    in the spend outside the protocol (about $15), as decided; N* is reported as "above 3"
    when the bound does not reach the winner's pass@1.
