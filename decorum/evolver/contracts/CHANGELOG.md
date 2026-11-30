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

(None yet. The freeze itself and the decisions taken in it are recorded below.)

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
    `<name>@<hash>`. `datasets.py` needs small additions in M3 (writing `task_meta`; upgrading old files in place,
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
    holds an absolute path. In `results-complete.json` attempt 1 (passed, invalid) matches its trial folders;
    attempt 2 (failed, infra_error) reuses the same two folders to show the shape only.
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
