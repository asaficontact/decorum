# Pre-registration template (pilot run)

This is the template for `docs/PRDs/phase-2-evolver/preregistration.md`, the file `05-evaluation-protocol.md`
section 18 names. To use it: copy it to `preregistration.md`, fill it in, commit, and have the owner sign it in
two steps. This template is not read by the loop. The loop reads only `preregistration.md`, and only the parts
listed under "What the loop checks mechanically" below.

Rules for the file (05 section 18, XP-6):

- It holds hashes, never a task id of VALIDATION or TEST.
- It is committed. Later deviations are appended, dated, under "Deviations". A line is never edited after the
  signature that covers it.
- The signature blocks below are deliberately empty. A block with an empty key is not a signature (05 section 18),
  so an unfilled copy can never pass as signed.

## Who signs, and when

| Step | Signed by | When | Covers | The loop checks |
|---|---|---|---|---|
| Signature 1 | The project owner | After setup-check part (a) passed and the tag `phase1-m6a` exists; before `evolve.py noise` | Every line marked **(N)**: the tier with the pilot deviation, the splits, the lock, the budget | `evolve.py noise` exits 2 without it |
| Signature 2 | The project owner | After the whole setup check passed (parts a, b1, b2) and the comparison rulebooks were frozen and canaried (part c); before round 1 | The whole checklist | `evolve.py run` exits 2 without it |
| Pilot deviation | The project owner | Before the noise run, with signature 1 | 05 XP-43 | Not checked by code; listed first in report table T12 |
| Isolation acceptance | The project owner | Only if a level other than `container` is accepted; before the round that needs it | 02 EA-48 | `loop/proposer.py` `isolation_refusal` |

## What the loop checks mechanically

These are the order gates of 05 XP-41 and section 18, tested by `07` Q-E7-8, plus the checks of E4 and E9.
Everything else in this file is read by people.

1. **`evolve.py noise`** (02 EA-9) needs: setup-check part (a) recorded as passed; the tag `phase1-m6a` present;
   a fenced block with info string `signature-1` holding `signed_by`, `date`, `splits_sha256`, `kernel_sha256`,
   one `key: value` line each, in that order, none empty. `splits_sha256` must equal the SHA-256 of the bytes of
   `decorum/evolver/splits/splits.lock.json` and `kernel_sha256` the value in `decorum/evolver/kernel.lock`;
   otherwise exit 2.
2. **`evolve.py run`** needs, besides a complete noise run and no hold: parts (b1) and (b2) recorded as passed;
   the comparison-rulebook hash lines present (item 4); a `signature-2` block with `signed_by`, `date`,
   `splits_sha256`, `kernel_sha256`, `setup_check_passed`, in that order, none empty, the two hashes equal to the
   files as in item 1; otherwise exit 2.
3. **Isolation acceptance** (`loop/proposer.py`, `docs/PRDs/status/handover/contract-notes.md`): a paid round at
   a measured level other than `container` starts only if `config.yaml` has `proposer.isolation_accepted: true`
   and this file holds a line of its own, exactly `isolation_level_accepted: <level>` (for example
   `isolation_level_accepted: host_user`). `container_open_net` is refused for paid rounds even with the line,
   until its fallback is shown to work. The pilot configuration (`loop/configs/pilot.yaml`) requires `container`
   and sets `isolation_accepted: false`, so no such line is needed unless the owner decides otherwise.
4. **Freeze check before VALIDATION** (`loop/finalists.py` `freeze_check`, `07` Q-E9-2): for `v000-base` and
   `c-hand`, the **last** line of this file that names the version (as a whole word) and holds a 64-character
   lowercase hex hash gives the recorded `hash version`; it must equal the folder's hash, and the same must hold
   in phase 1's `baseline-results.md`. For `c-hand` that line must also hold a `YYYY-MM-DD` date no later than the
   date of round 1 (the first candidate's `created_at`). So: write each hash on one line with its version name and
   date, as in the "Frozen versions" table below, and do not name `v000-base` or `c-hand` on a later line next to
   any other 64-hex value.

---

## Part A: covered by signature 1 (before the noise run)

### A1 (N) Tier

- Tier: **pilot** (`run.tier: pilot`, `loop/configs/pilot.yaml`). Chosen by the owner, phase 1 notice P1-N3,
  2026-12-01.
- Run id: `r1`. Seed (`run.seed`): `20261201`.
- Pilot values (02 section 5.1, 06 WE8.1): 3 noise passes; 3 full passes and at most 3 rounds; minimal
  validation (the best flagged version and the base, 1 pass each; cap $39 per finalist); 2 test arms (`winner`,
  `base`) at 2 attempts each (cap $117 per arm); hard cap $600.
- Backend: `local` (phase 1 notice P1-N1, Prime deferred). Wall clock about 5 hours per 20-task pass on one host.

**Deviation from the agreed protocol (05 XP-43).** I, the project owner, take the pilot tier in place of the full
protocol of `05-evaluation-protocol.md`. I accept that the pilot makes only comparison C1, that the primary
analysis of XP-37 cannot be made, that it has no `c-hand` arm and so says nothing about fixed topologies, that it
says nothing about enforcement unless the `winner-describe` arm can be added, and that it has a substantial
chance of flagging nothing (05 section 17).

Signed (owner): ________________________  Date: ____________

### A2 (N) Splits (05 section 2; values from `decorum/evolver/splits/splits.lock.json`, 02 section 5.13)

| Field | Value |
|---|---|
| SWE-bench Pro dataset revision (`dataset_revision`) | |
| Fixed split seed string (`seed_string`, XP-4) | |
| `make_splits.py` script commit (`script_commit`) | |
| EVOLVE ref (`<name>@<12-hex hash>`, tasks) | `evolve-20@____________`, 20 |
| VALIDATION ref | `validation-20@____________`, 20 |
| TEST ref | `test-30@____________`, 30 |
| `splits_sha256` (SHA-256 of the bytes of `splits.lock.json`, 64 hex; goes in both signatures) | |
| Setup dataset (not a protocol split; 3 EVOLVE tasks, operator's pick: 2 expected to fail, 1 to pass) | `setup-3@____________` |

### A3 (N) Lock and frozen content (05 section 3)

| Field | Value |
|---|---|
| `kernel_sha256` (`decorum/evolver/kernel.lock`; goes in both signatures) | |
| Lock commit (`kernel.lock` `commit`; tag `phase1-m6a`) | |
| Harness commit (`state.harness_commit`: `evaluate.sh`, `collect.py`, launch scripts, `loop/`) | |
| `config.yaml` hash (`state.config_sha256` of run `r1`) | |

Frozen versions (one line each; read by `freeze_check`, see item 4 above):

- v000-base: `<64-hex hash version>` recorded `<YYYY-MM-DD>`

### A4 (N) Guides

- `guides_commit` (`state.guides_commit`, recorded at `init`; the guides and references every proposer of this
  run reads, EA-43): ______________

### A5 (N) Analysis code

- Analysis-code commit (`loop/finalists.py`): ______________
- Seed: `run.seed` = `20261201` (bootstrap and the order in which test arms start).

### A6 (N) Budget and stop conditions (02 section 7; 05 section 7)

| Item | Pilot |
|---|---|
| Planned total | about $525 |
| Hard cap (`budget.run_usd`) | $600 |
| Rounds cap (`budget.rounds_usd`, buckets `proposer` to `fresh`) | $270 |
| Noise stage cap (`budget.stage_caps_usd.noise`) | $115 (plan $90: 3 x 20 trials x $1.50) |
| Reserve for finalists and test (`reserved_final_usd`, EA-50) | $240 = (2 finalists x 1 pass x 20 + 2 arms x 2 attempts x 30) x $1.50 |
| Validation cap per finalist / test cap per arm | $39 / $117 |
| Stop conditions | first of: money (the run or rounds cap cannot admit another round after the reserve); 3 full passes started or 3 rounds started; no flagged version has a never-passed task left; a `STOP` file with an allowed reason |
| Raising a cap | only `evolve.py raise-cap --usd X --reason "..."`, logged as a deviation |

### A7 (N) Remedy of XP-13

With fewer than 2 never-passed tasks or fewer than 5 always-passed tasks after the noise run there are no rounds;
the base is reported as the result and the owner is informed. Any failed health check of XP-13 sets the hold
`noise_health`; only `evolve.py release-hold --reason "..."` clears it.

### A8 (N) Scoring and statistics (05 sections 10 and 11)

- Scoring (E-16): `valid` reward 1 = pass; `valid` reward 0 = fail; `rule_invalid` = fail, never re-run;
  `infra_invalid` re-run once (`--retry-infra 1`), still `infra_invalid` = not scored. No other re-run, no hand
  edit (XP-25).
- Unscored trials, the one rule (XP-26): a task with no scored attempt in an arm is dropped from every comparison
  that uses that arm, and the count is reported; otherwise `y` is computed over the scored attempts. No pass and no
  arm is dropped.
- `y(a,i)` = passes / scored attempts of arm `a` on task `i`. pass@1 = mean of `y` over tasks; pass@k and pass^k
  with k = 2 in the pilot, on tasks with all k attempts scored.
- Paired difference `d(i) = y(A,i) - y(B,i)`, estimate = mean in percentage points; attempts averaged within a task
  first.
- Interval: paired bootstrap over tasks, 10,000 resamples (`stats.bootstrap_resamples`), each task's values for
  both arms kept together, two-sided 95% percentile interval (`stats.ci_level`), seed `run.seed`.
- A comparison is "shown" only if its interval excludes zero (XP-28); estimate and interval are always given.

Signature 1:

```signature-1
signed_by:
date:
splits_sha256:
kernel_sha256:
```

---

## Part B: covered by signature 2 (after the setup check, before round 1)

### B1 Trial setup (05 section 3)

| Field | Value |
|---|---|
| Trial model snapshot ids (manager, members; dated ids, no alias) | |
| Thinking levels | |
| Limits (from `v000-base` rulebook `limits`) | |
| Backend | `local` (P1-N1) |
| Concurrency (`eval.concurrency_full`, `_sentinel`, `_small`, `_total`) | 4, 1, 3, 5 |

### B2 Proposer

| Field | Value |
|---|---|
| Proposer model snapshot id (`proposer.model`) | |
| Prompt template hash (SHA-256 of `decorum/evolver/loop/proposer_prompt.md` at the harness commit) | |
| Container image (`proposer.container_image`) and its digest | |

### B3 Gates, acceptance rule and simulation (`03`; 05 XP-40)

- Gate constants and acceptance rule as in `03` at commit ______________ (the `gates.*` block of
  `loop/configs/pilot.yaml`).
- Acceptance simulation figures obtained in E2 for its three scenarios (base parent with 5 passes, pilot base
  with 3 passes, flagged parent; `07` Q-E2-13): see `decorum/evolver/loop/tests/sim/reports/<acceptance report>`
  at commit ______________. Null false accept per scenario: ______ / ______ / ______.
- If null false accept exceeded 15% in any scenario (`03` SIM-5), the owner's written decision: ______________
- Minimum detectable effect computed in E2 (XP-40; `decorum/evolver/loop/tests/sim/reports/mde.json` at commit
  ______________): pilot (2 passes) ______ points; full (3 passes) ______ points. This figure is written in place
  of "<MDE from E2>" in 05 sections 11, 13, 17 and 19 before this signature.

### B4 Finalists, winner and test (05 sections 8 and 9; pilot of section 17)

- Finalists: the best flagged version by EVOLVE score (score = mean over its fresh passes only; a version with a
  pending fresh pass is ranked on what it has) plus `c000`. With no flagged version VALIDATION is not run and the
  base is final.
- Validation: 1 pass each on `validation-20`, one window, cap per finalist the smaller of $39 and the money left
  divided by the finalists still to run. Validation score = sum over tasks of passes / scored attempts. The evolved
  version wins only if strictly above the base.
- **XP-19:** if the base wins VALIDATION, no evolved version goes to TEST, in any role, ever. In the pilot TEST is
  then not run; the report gives the noise run, the round log and the validation scores.
- Test arms: `winner` and `base`, `--attempts 2`, one window, interleaved in the seeded order, each capped at the
  smaller of $117 and the money left divided by the arms remaining. Command lines: 05 XP-22 with `--attempts 2`.
  No `--abort-after-invalid`, no `--tasks`, never `--allow-unlocked`.
- Optional arms: none planned. If money remains, `winner-describe` is the first arm added (R11); it is written into
  `finalists/plan.json` before the test starts. Decision: ______________

### B5 Analysis (05 sections 1, 11, 13)

- Planned comparisons in the pilot: **C1 only** (winner minus base). The primary analysis of XP-37 (C1, C2 and C3
  all excluding zero in the winner's favour) cannot be made, so the claim cannot be called supported.
- The contrasts of XP-38: base minus `c-hand` is not available (no `c-hand` arm); describe twin minus base only if
  `winner-describe` was added.
- Per-repository estimates and the leave-one-repository-out range of C1 (XP-39).
- Best-of-N bound from the base's attempts for N = 1 to 2, with N* ("above 2" if not reached) (XP-32); spend and
  cost per trial per arm (XP-33, XP-34); the break-even statement of XP-35.
- Wording of conclusions: the table of 05 section 13.

### B6 Isolation of the proposer sessions

- `isolation_level` shown by the setup check (part b2, `meta.json`): ______________ (required: `container`).
- If another level is accepted, the owner adds the acceptance here as a line of its own holding only
  `isolation_level_accepted: <level>` (item 3 above), with the date and a sentence on why on the lines around it.
  This template deliberately holds no such line on its own, so a copy accepts nothing by accident.

### B7 Comparison rulebooks (05 XP-10, XP-42; 06 WE8.5)

- `c-hand` author: ______________ (reads only `c000`'s noise-run evidence).
- `c-star`, `c-open`: used / not used.
- One line per rulebook, read by `freeze_check` (item 4 above); the date is the day it was frozen, which must be
  no later than round 1:

- c-hand: `<64-hex hash version>` frozen `<YYYY-MM-DD>`; check.sh passed `<YYYY-MM-DD>`; 3-task canary passed `<YYYY-MM-DD>`

### B8 Setup check and leakage

- Setup check passed on: part (a) ______; part (b1) ______; part (b2) ______; part (c) ______
  (`runs/setup/`; its spend on its own line, outside the protocol total).
- Leakage checklist of 05 section 15, ticked for the lines that apply so far:
  - [ ] `splits/` is git-ignored and not in the proposer workspace.
  - [ ] The workspace is an exported copy with no project git history; evidence has absolute host paths scrubbed.
  - [ ] No comparison rulebook is in any workspace.
  - [ ] Every paid session so far ran with `isolation_level: container`, or the acceptance is above.
  - [ ] The workspace holds no path containing `validation`, `test-30`, `finalists`, `host`, `splits`.
  - [ ] `candidates/` holds EVOLVE tasks only.
  - [ ] Attempt folders hold no verifier output.
  - [ ] The proposer's environment has no trial-model key and no network.
  - [ ] The leak scan covers all three splits.
  - [ ] `c-hand` was frozen before round 1 and got no run but its canary.
  - [ ] No commit after the lock to a hash-locked path, the playbook or the team library.
  - [ ] No `results.json` used by the run has `unlocked: true`.
  - [ ] No person opened VALIDATION or TEST task text or traces, except the split builder.
  - (after the run) The winner was fixed in `finalists/plan.json` before the first TEST trial; the winner's rule
    files and rulebook were scanned again for TEST identifiers after the test.

### B9 Limits accepted

- [ ] 05 section 19 ("What cannot be concluded at this budget") read and accepted by the owner.

Signature 2:

```signature-2
signed_by:
date:
splits_sha256:
kernel_sha256:
setup_check_passed:
```

---

## Deviations (appended, dated; listed in report table T12)

1. The pilot tier (05 XP-43), signed under A1. Listed first.
2. Backend `local` in place of `prime` (06 WE8.1), because Prime support is deferred (phase 1 notice P1-N1).
