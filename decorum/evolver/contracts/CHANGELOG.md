# Contracts changelog

The contracts in this folder, with `decorum/kernel/src/api.ts` and `decorum/kernel/test/trace.schema.json`, were
frozen in milestone MC = E0 (tag `phase1-contracts`). Both teams build against them.

## How a contract changes

This is the procedure of `docs/PRDs/parallel-work-plan.md` section 7. Nothing in this folder, in `api.ts` or in
`trace.schema.json` changes any other way.

1. Whoever finds the problem opens an issue that names the file, the field or flag, and the evidence (a failing test
   or a real trial folder).
2. The two leads decide within one working day: change the contract, or change the code that deviates.
3. A change is one pull request to `main` from a branch `contract/<topic>` containing: the contract file; every
   affected fixture regenerated; one entry in this file (date, what, why, who is affected); and a version bump where
   one applies (`schema_version` in `results.json`; `API_VERSION` only when an existing type changes).
4. Both leads approve. `base_forum/scripts/test_all.sh` is green for both suites in the pull request.
5. Both team branches (`phase1/main`, `evolver/main`) merge `main` the same day.
6. Additive changes (a new optional field, a new flag) are preferred over changes of meaning.
7. After tag `phase1-m6a` the contracts are hash-locked (`decorum/evolver/contracts` is one of the seven
   hash-locked paths). A change then needs a relock, which voids the noise run and every candidate. It also needs
   the project owner's approval, and is made only if the experiment cannot run without it.

Entry format:

```
## <YYYY-MM-DD> — <short title>
- What: <files, fields or flags>
- Why: <evidence>
- Who is affected: <phase 1 | Evolver | both>; <what each must do>
- Approved by: <phase 1 lead>, <Evolver lead>
```

## Entries

## 2026-12-02 — Lead mode for the prompt Evolver (relock #3)
- What: `--mode lead` added to `cli.md` (evaluate.sh flag table, rule-mode and comparison-mode notes), the job-config schema of `layouts.md` 9.3,
  `results.schema.json` (mode enum; classed as a comparison mode: rule mode `enforce`, never `rule_invalid`),
  `manifest.schema.json` (scores mode enum; change component `prompt`, key = the file such as `playbook/lead.md`),
  `layouts.md` 1.4 (`playbook/lead.md`: read in lead mode only). The kernel gains `modes/lead.ts`: a lead agent with
  the full coding tools that delegates to subagents (fresh by default, or a fork of an existing session; follow-ups
  to a subagent), with a hard maximum of `team.max` subagents and `team.max_live` at once; no rules, legacy trace,
  summary member `lead`. Existing modes unchanged (pinned goldens identical).
- Why: the owner's prompt-evolution arm (`decorum/evolver_prompt/`, a clone of the rules Evolver that evolves only
  `playbook/lead.md`), to compare evolving a lead's prompt with evolving the forum's rules on the same tasks, models
  and limits. Plan: `docs/PRDs/evolver-prompt/PLAN.md`.
- Who is affected: both teams. Additive only: no rules-Evolver call, fixture or schema field changes meaning. The
  kernel hash changes, so this is relock #3 (owner-approved 2026-12-02, before any noise run).
- Approved by: the project owner (relock and contract change, 2026-12-02).

## 2026-12-01 — M4: trial fixtures regenerated from the real kernel, every hook raised, root base equivalence (W4.1, W4.13, E-6a)
- What:
  1. `fixtures/trial-decisions/`, `fixtures/trial-rule-error/` and `fixtures/trial-failed/` regenerated from the
     real M4 kernel (`phase1/m4`) by the scripted scenarios on `v900-fixture` in `decorum/kernel/test/fixture-trials.ts`
     (regenerate: `node --import ./test/isolate-git.ts test/fixture-trials.ts write` in `decorum/kernel`; checked by
     `test/fixture-trials.test.ts`). `trial-failed/` is `trial-decisions/` with reward 0; `trial-no-summary/` stays
     hand-made. Kept, as W4.1 requires: the layout, every event kind (and the count of each), every field, the
     decisions (the double refusal `task.close` refuse with `also_refused: ["task.verify"]`, refuse 1 for each rule;
     the `plan.amend` deferral with request R1; the `member.idle` notification; the `thread.notify` routing), every
     refuse/defer/notify/route/errors count of `by_hook`, the validity, and the rule error (`task.verify`,
     `task.close`, `threw`). The identity fields keep the fixture constants (`version.sha256` `bbc93695…`,
     `kernel.sha256` `78363fc3…`, `kernel.version` `0.2.0-fixture`), as do the values only the fixture world fixes
     (the models and thinking levels `config.json` names, the repository `/app`, `base_sha`/`final_sha`); times are
     shifted by one offset so each trial starts when the replaced one did; `config.json`, `result.json`, `verifier/`
     and `kernel_exit.json` are unchanged. Changed, as values only a real run fixes: times (each trial now lasts under
     a second), tool-call, session and post ids, the session files (now the real pi sessions of the scripted agents),
     costs, tokens, usage, `system_prompt_sha256`, `evaluations`, `allow`, `probe_evaluations`, `max_handler_ms`
     and text (the rule reasons, the notification text, the rule error's message). Differences of the real kernel
     from the hand-made folders, kept because they are what the kernel writes and validate against the frozen
     schema: `summary.json` has the additional fields `auto_committed`, `commits_undone`, `errors` and `kernel.constants.MODEL_RETRIES_MAX`;
     `members[].state` is `idle`; the proposal's decision and request events carry task `K3` (was null) and posts
     and assignment joins task null (was the author's task); K2 closes before K1. `results-complete.json` and
     `results-incomplete.json`: `cost_usd` and `duration_sec` of the three derived rows and `summary.cost_usd`.
     `v900-fixture`'s own `task.verify.ts` cannot throw, so the rule-error trial ran a copy of `v900-fixture` with one
     injected line in `task.verify.ts` (an unguarded `event.evidence.trim()`; nothing else differs, tested); the
     trace records `v900-fixture`'s hash, like every identity field.
  2. `hook-status.md`: the 13 hooks that read "declared, raised from M4" read "raised from M4"; no hook is declared
     only (W4.13, decision 35).
  3. `cli.md` 3.1 step 9 (`base_equivalence`): the traces are compared as multisets of normalised events (times,
     `seq`, tool-call ids and scratch paths dropped; the arrival-order ids `P`, `R`, `K`, `T` lose their number), and
     for the root version run A runs the frozen copy of the root that `lock_kernel.sh` records (which now holds its
     `rules/` and `manifest.json` too) on the spot, instead of comparing run B with recorded trace goldens.
  No schema, `schema_version` or `API_VERSION` change. No relock: this lands before `phase1-m6a`, and the fixtures
  keep the fixture constants, so `kernel.lock` and the `v900-fixture` hash are unchanged.
- Why: P1 05 W4.1 (the fixtures regenerated from the real kernel at M4, decisions 29 and 40), W4.13 (decision 35).
  Step 9: phase 1's implementation (`decorum/evolver/check.sh`, `decorum/kernel/src/gate.ts` on `phase1/m4`) keeps
  the root's frozen copy at `decorum/kernel/test/golden/v000-base-frozen/` (decision 36) and runs it; recorded
  traces would carry scratch paths, times and arrival orders that differ between runs, and a run on the spot
  compares like with like.
- Who is affected: both. Evolver: nothing for code that reads the TR-4a fields, the fold, the validity or the
  timeline fields; tests that pin the old fixture costs and durations (`0.05296`, `570.0`) must read the fixtures;
  step 9's record names and codes are unchanged. Phase 1: `phase1/m4` carries the kernel side, so that the real
  kernel writes what the fixtures hold (the trace's rulebook keeps `description`; action events always carry
  `task`, `thread` and `thread_type`, null when none applies; `member_spawned` names its task's thread; a
  `plan_amended` change names an added task by id and title and an added member by name, as
  `$defs.ev_plan_amended` describes, not as the whole `PlannedTask` or `TeamEntry`), and the scenario test; it
  merges `main` after this pull request.
- Approved by: <phase 1 lead>, <Evolver lead> (pending: `APPROVED (Evolver lead)` on the pull request)

## 2026-12-01 — Launcher dry-run scope and stop file (R-E-1, R-E-2)
- What: `cli.md` 7.2 `dry run` row (what a `run_baseline.sh` dry run checks and what it skips); new `cli.md` 7.5
  (the stop file `<job>/STOP`: the launcher starts no further trial while it exists, lets running trials finish,
  prints `stopped: <n> task(s) not started: <ids>` and exits 3; a start after the first `CONCURRENCY` waits 10 s
  after the last trial end before it checks); `cli.md` 7.4 (exit 3) and 5.4 (`--max-cost-usd` creates the stop
  file on a local job); `layouts.md` 8.1 and 9.2 (a task the stop file kept from starting has no trial folder;
  the `STOP` entry). No schema, fixture or `API_VERSION` change; the 7.2 table keeps its six rows.
- Why: requested by phase 1 and by the Evolver (`docs/PRDs/status/evolver.md` on `evolver/main`, requests R-E-1
  and R-E-2). R-E-1: the 7.2 cell said "Runs every check of a real launch", but a dry run that checked Pier,
  Docker, the clone and the env file needed Docker, the network and secrets (Q-E5-5 (a)); phase 1 implemented the
  dry run that exits before those (`phase1/main` `base_forum/scripts/run_baseline.sh`), and the contract now says
  so. R-E-2: on `--max-cost-usd` `evaluate.sh` had to end the launcher's job, killing the trials Pier started
  after the cap with their cost unrecorded (EA-21, EA-25; Q-E6-5 expects the second trial never to start). Pier
  (`datacurve-pier` 0.3.1) queues every trial of a `pier run` at once behind a semaphore and has no way to stop
  starting trials (SIGTERM cancels the running ones too), so the stop file is checked by the launcher at the
  moment a slot frees, before Pier creates the trial; the 10 s wait lets a caller that polls every few seconds
  win the race at concurrency 1.
- Who is affected: both. Phase 1: `run_baseline.sh` implements 7.5 in W3.9 (before `phase1-m3`) by starting
  Pier through a small entry point of the Pier adapter that gates Pier's trial queue on the stop file (same
  `run` arguments; Pier version pinned and checked), and exits 3 after a stop; the dry run is already as stated.
  `run_prime.py`: from when Prime support lands (deferred). Evolver: `evaluate.sh` (`collect.py`) creates
  `<job>/STOP` instead of ending a local job on `--max-cost-usd`, polls at least every 5 s, treats the
  launcher's exit 3 as expected, and keeps ending the job on `--abort-after-invalid`, on a signal, and on Prime.
- Approved by: <phase 1 lead>, <Evolver lead> (pending: `APPROVED (Evolver lead)` on the pull request)

## The freeze (MC = E0)

Tag `phase1-contracts`, 2026-12-01. Files frozen: `decorum/kernel/test/trace.schema.json` (WC.1);
`decorum/kernel/src/api.ts`, `decorum/kernel/src/testing.ts`, `hook-status.md`, `hook-effects.json` (WC.2);
`manifest.schema.json`, `layouts.md` (WC.3, WC.5); `cli.md`, `check-result.schema.json`, `results.schema.json`
(WC.4); `fixtures/` (WC.6); this file (WC.7). Tests: Q-MC-1 in `tests/test_contracts.py`; Q-E0-1 to Q-E0-4 in
`decorum/evolver/loop/tests/test_e0_contracts.py`; both run by `base_forum/scripts/test_all.sh`.

### Decided by the project owner at the freeze

1. **`notify` is accepted on every hook except `message.route`.** The hook table of P1 `03` section 2.2 listed
   `notify` only on the six after hooks, while F-4 ("may accompany any other effect") and F-10 ("applied
   whatever the outcome") assume it on before hooks too. The table, `hook-effects.json`, `api.ts` and the trace
   schema now say: every hook except `message.route` accepts `notify`; `message.route` accepts only `route`.

### Decisions taken at the freeze (the docs were silent or said it two ways; the simplest reading was chosen)

Rule API (`api.ts`, `hook-effects.json`, P1 `03`)

2. `allow()` is accepted by every hook, because it is the same as returning nothing (F-1); it is never discarded
   under F-11. `hook-effects.json` lists `allow` only where the hook can also stop the action, as the table does.
   Q-M4-13's "pairs not accepted" therefore never include `allow`. (P1 `03` section 2.2 and F-11 edited.)
3. `api.ts` exports three runtime values only: `API_VERSION`, and the `as const` arrays `HOOKS` and `EFFECTS`.
   The hook-to-effects table is the type `HookAccepts`; handler return types reject an effect the hook does not
   accept at gate step 5 already. An unknown hook key in a rule's `on` map is not a type error: rule loading
   (R-14) catches it, and the guides must say so.
4. A probe raise (F-13a) counts as "raised": `member.resume` is raised only as a probe in M1 and is still
   "raised from M1" (`hook-status.md`; P1 `06` Q-M1-3 edited).
5. A handler that throws counts in `evaluations`, `errors` and `allow` of `by_hook` (TR-5 literally: allow is an
   evaluation that returned none of refuse, defer, route; F-12 treats a thrown handler as returning nothing).
6. Event and state-view details not fixed by P1 `03` (field forms such as ids versus objects, nullable fields,
   the `PlanChange` union) are as declared in `api.ts` and `trace.schema.json`; both carry the reasons in comments.

Gate and version scripts (`cli.md`)

7. Gate step 5 runs `tsc` with fixed options (`--module preserve --moduleResolution bundler` and the rest listed in
   `cli.md` step 5), so a version folder type-checks wherever it lies, with no `package.json` above it.
8. A failing gate step writes one `fail` record per finding; a passing or skipped step one record (step 3: two).
   P1 `07` E-6 edited.
9. `check.sh` on a folder outside `decorum/versions/` finds the parent first as a sibling folder named as the
   parent, then under the tree's `decorum/versions/`; `v000-base` from the tree. This was already E-6; confirmed.
10. The details of `new_version.sh`, `check.sh` and `evaluate.sh` that E-5, E-6 and E-15 leave open (flag order,
    `@file` task lists, `--resume` rules, `--out` handling, the faux job folder, pass-rate formula, the optional
    `summary.infra_flagged_attempts` for the 10% flag, the order in which the collector assigns `infra_reason`)
    are written in `cli.md`; each is marked there as a freeze decision where the docs were silent.

Faux backend

11. One rewards-file format satisfies both wordings in the docs ("task id to a list per attempt", P1 `07` E-15a
    and P2 `06` E0; "keyed by version hash with an optional activation override", P2 `02` 6.4, WE0.2, WE5.7):
    top-level keys are a version hash or `"*"`, then task id to a list of entries; an entry is `1`, `0`,
    `"rule_error"`, `"infra_error"`, `"infra_error_once"` or `{ "reward", "activation": [{rule, hook, effect,
    count}] }`. `cli.md` section 6.2. P1 `07` E-15a and P2 `06` E0 now cite it.

Launcher (`cli.md` section 7, owned by phase 1)

12. Settings: `VERSION`; `DATASET` (a name or a dataset file path) with `TASK_IDS` (comma-separated subset);
    `CONCURRENCY`; `RULE_MODE` (space-separated entries; adapter kwarg `rule_mode`); `DRY_RUN=1`; `JOBS_DIR` and
    `JOB_NAME`, the job being exactly `$JOBS_DIR/$JOB_NAME`, and both launchers print `job: <path>`. Until W4.24 a
    rule mode other than `all=enforce` exits 2, so it is never dropped silently.
13. `evaluate.sh` relies on the six settings, the entry points and Prime resume (`cli.md` 7.4) and the job and
    trial records of `layouts.md`. P1 `07` E-15 and P1 `02` B-5 edited to say so.
14. The adapter writes `agent/decorum/kernel_exit.json` (`{"exit_code": n}`); the collector's `config_error`
    (kernel exit 2) and `sandbox` reasons are read from it and from `result.json` (`layouts.md` 8.5).
15. The B-6 fields go in one top-level `decorum` object of the job `config.json`, the same for both backends
    (`layouts.md` 9.3). Pier ignores it on resume; the local launcher merges it in after Pier writes the file.

Layouts (`layouts.md`)

16. The hash algorithm of V-3 is fixed byte for byte (`layouts.md` section 4) with test vectors, and
    `contracts/tests/reference_hash.py` is its reference implementation; the kernel's `hash` must print the same
    values. `lock_kernel.sh` refuses to lock while a hash-locked path holds a file git does not track
    (e.g. `__pycache__`, `.DS_Store`); `test_all.sh` sets `PYTHONDONTWRITEBYTECODE=1`.
17. Dataset file: today's fields plus `schema_version`, `hash` (first 12 hex of today's `content_hash`) and
    `task_meta` (`repo`, `language`, `patch_lines` = added plus removed lines of the gold patch). The ref is
    `<slug>@<hash>` (decision 33). `datasets.py` needs small additions in M3 (writing `task_meta`; upgrading old files in place,
    which does not change their ref).
18. Task text: `instruction.md` in `$SWEPRO_DIR/v2/tasks/<id>/` (or `$DEEPSWE_DIR/tasks/<id>/`) with only Pier's
    canary-line strip; metadata only from the dataset file's `task_meta`. Fixtures override `SWEPRO_DIR`. The
    split script reads candidates' metadata from a dataset file that lists the whole benchmark.
19. `v000-base0` (W1.6 to W4.14) is outside this contract until it is deleted; the manifest schema allows a null
    parent only for `v000-base`.
20. A version folder's directory name may differ from `manifest.name` (the Evolver archives a copy as `version/`).

Fixtures

21. `v900-fixture` is the base rulebook of P1 `03` section 9 plus `task.verify: test_run`, `team.min: 2`,
    `plan.amend: propose` and `member.idle: tell_manager`, so its fixture trial can show a deferral, a
    notification and a two-member team. Its rule files carry the real keys, scopes, values and defaults of P1
    `03` section 8 with simple handlers; `task.verify.ts` is the worked example of P1 `07` section 6 verbatim.
    It is a layout and type fixture, not a reference implementation of the base rules.
22. In fixture results files `trial_dir` is relative to the folder of the results file; a real `results.json`
    holds an absolute path. Every trial of `results-complete.json` is what the collector derives from its folder
    (tested): passed `trial-decisions/`, invalid `trial-rule-error/`, failed `trial-failed/` (reward 0),
    infra_error `trial-no-summary/` (sandbox: no summary, no `kernel_exit.json`).
23. Fixture constants: kernel hash `78363fc3…`, lock commit `0123456…`, task ids
    `instance_fixture__alpha-…`/`instance_fixture__beta-…`, dataset `fixture-2@1a28e53ed940`.

Process and files outside this folder

24. CODEOWNERS names the repository owner for every role until the kick-off names the leads; then each role's
    lines get that person's handle.
25. `test_all.sh` runs `base_forum/scripts/tests/test_prime_docker.py` (a live Docker witness) by hand only; the
    scripts suite installs `prime-sandboxes==0.5.1` and the adapter, so `test_prime.py` runs instead of skipping.
26. The pre-registration's two signatures are fenced blocks `signature-1` and `signature-2` with `key: value`
    lines (P2 `05` section 18 edited). The comparison canaries (`setup-check --part c`) are entered in the setup
    run's ledger beside its $60 cap, not inside it; the docs already agreed, confirmed.
27. Doc wording aligned with these contracts: P2 `05` XP-22 passes the TEST dataset as a file path; P2 `02` 6.3
    says a row's own `--out` replaces the common one.

Added after the independent review (both evaluators, round 1)

28. Fixtures added: `trial-failed/`, `trial-no-summary/`, the root stub `v000-base/` (the parent of `v900-fixture`,
    so gate step 1, step 3 and the parent lookup can be tested on fixtures; it is not the real `v000-base`, which
    phase 1 writes in M4) and `job-config.json` with a `json job-config-schema` block in `layouts.md` 9.3.
29. W4.1 regenerates the trial fixtures from the real kernel with a scripted scenario on `v900-fixture`, then
    sets the identity fields (hashes, kernel version, times, session ids) to the fixture constants; the fixtures
    never carry a real kernel hash. Any other difference is a contract change. (P1 `05` W4.1 edited.)
30. The `datasets.py` command line is frozen (`layouts.md` 6.4): today's `save` arguments plus `--dir <folder>`,
    and `upgrade <dataset file>...`. New phase 1 work item W3.9 with test Q-M3-9 owns every launcher, adapter and
    dataset obligation these contracts add (`TASK_IDS`, the existing-job refusal, the `job:` line, `run_prime.py`
    `DRY_RUN`, `RULE_MODE` refused before W4.24, `kernel_exit.json`, the job `config.json` `decorum` member, the
    dataset fields, the whole-benchmark file `swebench-pro-v2-all`, upgrading `base_forum/tasks/datasets/`), all
    before tag `phase1-m3`. Q-M4-1 gains the two new `rulebook check` cases. (P1 `05`, `06` edited.)
31. Faux: the copied `summary.json` takes the call's `mode`, `rule_mode` and `rule_modes` (single: member model
    null); the copy's `task.path`, `task_name` and reward places name the trial's own task; an object entry of the
    rewards file may carry `cost_usd`; `--max-cost-usd 0` launches nothing and exits 3. Faux records `kernel_sha256`
    as `hash kernel` of its tree; the fixture `kernel.lock` is a format fixture, and a loop test writes its own
    stand-in lock with that value.
32. `results.json` is first written just before the first job and rewritten when a job starts, after every trial
    and at the end; a missing file means nothing was launched. A resume never reuses a job folder
    (`attempt-<k>-resume-<r>`), except `--backend prime`, which reattaches with `run_prime.py --resume <job>` in
    the same folder, because Q-E5-7 requires the runner's own resume.
33. The dataset ref is `<slug>@<hash>` everywhere; the slug is the file's stem (`slugify(name)`).
34. A reward place whose value is not 0 or 1 holds no reward; the search moves on; with no reward anywhere a
    trial with a valid summary is `infra_invalid`, `no_grade`.
35. The contract tests (hash-locked) never read `docs/`: the hook table and the usage-line flags are pinned in
    `tests/test_contracts.py`. The Evolver suite (not hash-locked) checks that the documents still agree.
    `hook-status.md` may read "raised from M4" once M4 raises the 13 later hooks (W4.13).
36. Not expressible in `hook-effects.json`: `defer` on `thread.join` only for cause `self` (F-14); it is in
    `api.ts`'s comments and enforced by the kernel. Where `lock_kernel.sh` keeps the root's frozen copy and goldens
    (gate steps 3 and 9) is phase 1's internal choice, made in M6a.
37. More doc edits in this pull request: P1 `03` section 5.5 (the three values of `api.ts`) and the section 8.1
    heading; P1 `05` WC.2, W3.9, W4.1; P1 `06` Q-M3-9, Q-M4-1; P2 `04` section 6.1 row 3 (a rule row also when
    `errors` > 0); P2 `05` XP-22 (every arm takes `<T>`; the base-won describe arm); P2 `07` Q-E5-5 (split into
    `needs_m3` and `needs_m4` parts); `parallel-work-plan.md` sections 3, 4 and 5 (Q-E0-4; E5's dependencies).

Added after round 2 of the review (both evaluators GO)

38. Of `testing.ts` only the exported declarations are frozen. Replacing the `declare` stubs with code (W1.4,
    W4.18) is not a contract change; changing an exported signature is.
39. Faux calls in `--mode single`, `vote` or `peer-review` write a schema 1 comparison summary with the TR-7
    fields instead of the copied schema 2 one; a `"rule_error"` entry or an activation override on such a call
    exits 2 (`cli.md` section 6.1). The job `config.json` `backend` may be `faux`, and its thinking levels use the
    enum of `results.schema.json`.
40. W4.1 lists what a regenerated fixture must keep and what may change (P1 `05` W4.1). `trial_dir` is always set;
    its folder may be missing after a failure outside the kernel. `splits.lock.json`'s `name` holds the slug
    (P2 `02` section 5.13 edited). P2 `06` E5 row and WE0.5 and P1 `07` E-15 updated to match.
41. Left as they are: `also_deferred` is exercised by a synthetic fold test, not by a trial fixture (no base rule
    defers on the same hook as another); `loop/hook_effects.json` is a key-sorted copy compared by parsed value.
