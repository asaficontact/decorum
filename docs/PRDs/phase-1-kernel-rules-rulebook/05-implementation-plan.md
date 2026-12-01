# 05 — Implementation plan

Status: draft for implementation · Phase 1.
Each milestone ends with every listed test green and a git tag `phase1-m<N>`. Test ids (`Q-M<N>-<n>`) are
defined in `06-test-plan.md`. Work-item ids are `W<N>.<n>`. The joint contract freeze is milestone MC: work
items `WC.<n>`, test `Q-MC-1`, tag `phase1-contracts`. M6 is split into M6a (tag `phase1-m6a`) and M6b (tag
`phase1-m6`).

The Evolver is built in parallel by a second team. Its steps are E0 to E9 (`../phase-2-evolver/`); how the two
teams split and join is in `../parallel-work-plan.md`.

---

## 0. Order and parallel work

```
MC ──> M0 ──> M1 ──┬──> M2 ──┐
                   └──> M3 ──┴──> M4 ──┬──> M5 ─────────────────────────────┐
                                       └──> M6a ──┬──> M6b ─────────────────┴──> M7
                                                  └──> noise run (Evolver team, E8) ──┘
```

MC and W0.1–W0.2 run on the same two days. The Evolver team branches at tag `phase1-contracts`.

| Milestone | Outcome | Behaviour |
|---|---|---|
| MC | Contract freeze (joint with the Evolver team) | unchanged |
| M0 | Safety net | unchanged |
| M1 | Kernel extraction, hook bus, sandbox, today's rules as rule files | unchanged |
| M2 | Prompts as templates | unchanged |
| M3 | Version folders, manifest, hashes, launcher `VERSION` | unchanged |
| M4 | Forum v2: new rulebook schema, all hooks and effects, plan and tasks, new tools and rules, `base-1`, rename, trace schema 2 | **new baseline** |
| M5 | Readers of trace data | n/a |
| M6a | Version scripts, check gate, kernel lock | n/a |
| M6b | Guides, comparison rulebooks, the person's dry run | n/a |
| M7 | Baseline write-up and acceptance | n/a |

**Owner decision of 1 December 2026 (O-5).** Cuts 1, 2, 3 and 5 of the PRD's section 12 are taken and Prime
support (cut 4) is deferred until one evolution run works end to end locally; none is dropped, each is written up
in [`future-work/`](future-work/README.md). With cut 5, M2 is folded into M4 (no tag `phase1-m2`; M4 starts once
M3 is tagged). The schedule fallback is the pilot protocol. No capability-costing cut (6 to 8) is taken. The rest
of this plan is unchanged; where it lists a deferred item, `future-work/` says what happens to it.

- M2 and M3 touch different files and run in parallel after M1.
- M5 and M6 run in parallel after M4. Work on M5, M6 and the Evolver loop begins against fixtures at tag
  `phase1-contracts` (MC).
- One person owns the kernel through MC, M1, M4 and M6a. Critical path: MC, M0, M1, M3, M4, M6a, then the
  Evolver team's noise run (E8), then M7. M2 runs beside M3; M5 and M6b are off the path. This is the one
  statement of the critical path; the PRD, the README and `../parallel-work-plan.md` use the same words.
- The kernel lock at M6a gates the noise run and every candidate. The noise run does not wait for the whole
  of Evolver step E7: `evolve.py noise` may start once three things hold: part (a) of the Evolver's setup
  check has passed (full rounds on the fake backend), tag `phase1-m6a` exists, and the preregistration of
  the splits and the lock is signed (signature 1). Parts (b1) and (b2) of the setup check (the agent's dry run
  and the 3-task real round) gate only the rounds, as does signature 2: the full preregistration checklist,
  with "setup check passed", is completed and signed before round 1
  (`../phase-2-evolver/05-evaluation-protocol.md` section 18).
- Draft guides are a tagged artefact: they are due with `phase1-m6a`, with Q-M6-8 passing on them (W6.9),
  because the Evolver's setup check and proposer read them from that tag on. No kernel or prompt commit lands after
  `phase1-m6a` until the Evolver's test (E9) ends; relocking voids the noise run and every candidate. The lock
  covers the hash-locked paths of E-6 step 2: `decorum/kernel`, `decorum/prompts`,
  `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`,
  `decorum/evolver/lock_kernel.sh` and `decorum/evolver/generate.sh`. Guides and
  references are not hash-locked, so M6b can fix them without a relock.
- `api.ts` is frozen complete in MC. M1 to M3 implement a subset of it; all 20 hooks are raised from M4. The
  Evolver runs only against M4 or later.
- Fallback if Evolver steps E7 or E8 slip: M6b closes on the person's half of the dry run alone; M7 reports,
  on EVOLVE only, the baseline (the noise run) and the comparison rulebooks `c-star` and `c-open` (P1, if
  kept); the Evolver's results are reported as soon as E8 and E9 complete. `c-hand` is excluded from the
  fallback: it gets no evaluation run before the test other than its 3-task canary (E-17). The noise run
  stays reachable under the fallback, by the start condition above. Each `c-star` or `c-open` pass costs
  about $30 and is outside the protocol budget. Under this fallback the Evolver team, as owner of
  `evaluate.sh`, launches the noise run and the `c-star` and `c-open` passes on EVOLVE; if the Evolver team
  is unavailable the research lead runs the same `evaluate.sh` commands.

Ownership. The phase 1 team builds everything in this plan except the items marked "Evolver team":

| Item | Owner | Evolver step | Phase 1's part |
|---|---|---|---|
| `evolver/evaluate.sh` and the collector `evolver/collect.py` (W6.5) | Evolver team | E5 | Freezes the contract in MC (WC.4), the launcher section included; makes the launcher changes the Evolver team requests (W3.5, W4.24) |
| The three splits (W7.1) | Evolver team | E5 | Freezes the dataset file format in MC (WC.5) |
| The coding agent's half of the gate dry run (W6.8), in the proposer workspace of `../phase-2-evolver/02-architecture.md` section 9.1 | Evolver team | E7 | Does the person's half; fixes the guides from both reports |
| The noise run and every run on VALIDATION or TEST (W7.3); the 3-task canary of each comparison rulebook (E-17) | Evolver team | E8, E9 | Writes `baseline-results.md` from the noise run's `results.json` files, c000's attempt folders (`summary.json`) and the rule-activity table the Evolver team hands over (W7.4) |
| The search loop, `decorum/evolver/loop/` | Evolver team | E1 to E4 | None |

The Evolver team does not edit `run_baseline.sh`, `datasets.py`, the Pier adapter, the kernel, the prompts or
the contract files. It requests changes; the contract files change only by the MC procedure.

Rules for every milestone:

1. A milestone is tagged only when its tests pass. Parallel milestones (M2 with M3, M5 with M6) may be in
   progress together; M4 starts only after M2 and M3 are tagged.
2. M1, M2 and M3 promise "no behaviour change". They may edit existing test files only as their exit criteria
   state. Any other test edit is a review blocker.
3. `scripts/test_all.sh` (created in M0) is the one command that runs every suite.

The tag `phase1-m3` is the last build that behaves like `base-0`.

---

## MC — Contract freeze (days 1–2, joint)

**Goal.** Fix every contract the two teams share, so that both can build against fixtures from day 3.

Kernel owner plus one Evolver-team engineer. Nothing below changes afterwards without a pull request to `main`
approved by both leads and an entry in `decorum/evolver/contracts/CHANGELOG.md`.

| Id | Work item |
|---|---|
| WC.1 | `kernel/test/trace.schema.json`: every schema 2 `forum.jsonl` event and `summary.json` (TR-1 to TR-6), including the rule-decision fields (TR-4a), `also_refused` and `also_deferred` on `decision`, `rules.<key>.by_hook` with its per-handler-return counts, and `infra_reason`; and the three validity fields that comparison-mode summaries gain (TR-7). |
| WC.2 | `kernel/src/api.ts` at `API_VERSION = 1`, complete and types only (its only values are `API_VERSION` and the name lists `HOOKS` and `EFFECTS`, 03 section 5.5): all 20 hooks with their event types, the 5 effects and the full state view (S-1 to S-11). Before the freeze, the field `outcome` of `state.decisions[]` is renamed `effect` (S-9). Also the exported signatures of `kernel/src/testing.ts`, and `decorum/evolver/contracts/hook-status.md`: one row per hook, marked "raised from M1" or "declared, raised from M4". Also `decorum/evolver/contracts/hook-effects.json`, the hook-to-effects table: for each of the 20 hooks, the list of effects it accepts (H-1 to H-20). A test checks it against `api.ts`; the Evolver's `loop/hook_effects.json` is generated from it (`python3 -m json.tool --sort-keys --indent 2`) and checked against it. |
| WC.3 | Version folder: the V-1 entry list, the rulebook schema and the name patterns of E-5, written in `decorum/evolver/contracts/layouts.md`; `decorum/evolver/contracts/manifest.schema.json` (V-2). Also in `layouts.md`: the `kernel.lock` format (E-7: `kernel_sha256`, `commit`, and one hash per hash-locked path). |
| WC.4 | CLI contracts in `decorum/evolver/contracts/cli.md`: usage, flags, exit codes and output files of `new_version.sh`, `check.sh` and `evaluate.sh` (with the per-rule `--rule-mode`, `--allow-unlocked` and the faux backend with its rewards file); `contracts/check-result.schema.json`; `contracts/results.schema.json` (with the `unlocked` field). `cli.md` also holds: (a) a launcher section for `run_baseline.sh`, the Pier adapter and `run_prime.py`, fixing the setting names and behaviour of the version, the task list, the task concurrency, the rule mode, the dry run and the job folder (B-5); (b) `check.sh --workspace`, that the gate writes only to `--out` and `$TMPDIR` and takes no git lock, and that `check.sh` accepts a version folder outside `decorum/versions/` (the host's copy), with the rule for finding the parent and `v000-base` then (E-6); (c) `evaluate.sh --dry-run`, and `<dataset>` as a dataset file path (E-15); (d) the exit codes of `new_version.sh`: 0 ok, 1 usage, 2 failure (E-5); (e) the output of `hash kernel`, `hash version` and `hash tree` (V-3). The check-result record has an open `step` string and a `status` that is one of `pass`, `fail`, `skip`. `results.schema.json` carries models and thinking levels, `infra_reason` with its sources (E-16), and `rule_modes` as a map. |
| WC.5 | Dataset file format (the file `datasets.py save` writes: name, content hash, ordered task ids, and per task its repository, language and reference-patch size) and the trial folder layout (`agent/decorum/summary.json`, `forum.jsonl`, `sessions/<agent>/` holding exactly one `.jsonl`). Both are written in `contracts/layouts.md`. Also in `layouts.md`: how a task id resolves to its instruction text (the task's folder and the file in it that holds the text) and to its metadata (repository, language, reference-patch size); the job folder layout (the job's `config.json`, one trial folder per task); and the places a reward file may be, in the order of E-16 (`regrade/reward.json`, `verifier/reward.json`, Pier's result). |
| WC.6 | Fixtures in `decorum/evolver/contracts/fixtures/`: two schema 2 trial folders, `trial-decisions/` (with a refusal, a deferral, a notification and a routing change, and one action refused by two rules, so `also_refused` and the per-handler counts of TR-5 are exercised) and `trial-rule-error/` (with a rule error); `results-complete.json` and `results-incomplete.json`; `check-result.json` (with a `pass`, a `fail` and a `skip` record); one version folder, `v900-fixture/`; `faux-rewards.example.json`; a fixture `kernel.lock` in the frozen format. All validate against the schemas. |
| WC.7 | Skeleton: `decorum/evolver/{loop,splits,runs,results}/`; `.gitignore` entries for `splits/`, `runs/`, `results/`; CODEOWNERS (ownership as in `02-architecture.md` section 1); `decorum/evolver/contracts/CHANGELOG.md` with the change procedure; the pytest entry for `evolver/loop/tests` in `test_all.sh` (W0.2). |

The contract and fixture file names above are the same in `../parallel-work-plan.md` section 3 and in the
Evolver's step E0 (`../phase-2-evolver/06-implementation-plan.md`).

The kernel still lives in `base_forum/runtime` on these days. WC.1 and WC.2 create their files at their final
paths under `decorum/kernel/`; W1.1 moves the runtime in beside them.

What "frozen" means for `api.ts`:

- MC freezes the complete file: all 20 hooks and the full state view. It is not extended milestone by
  milestone.
- M1 to M3 implement a subset of it. They raise seven hooks (`thread.read`, `thread.post`, `task.close`,
  `tool.call`, `member.spawn`, `member.resume`, `trial.end`) and fill the state fields that exist today.
- The other 13 hooks are listed in `contracts/hook-status.md` as "declared, raised from M4". A handler for
  one of them loads and is not called before M4.
- The Evolver runs only against M4 or later. Before M4 it works on the WC.6 fixtures.

**Exit:** Q-MC-1. Tag `phase1-contracts`.

---

## M0 — Safety net

**Goal.** Make "nothing changed" checkable before anything moves.

| Id | Work item |
|---|---|
| W0.1 | Tag the current commit `pre-phase1`. Correct the root `README.md`, which still says there is no implementation. |
| W0.2 | `base_forum/scripts/test_all.sh`: runtime tests and `tsc --noEmit`, adapter pytest, script pytest, viewer pytest and the viewer's Node test. It prints per-suite pass counts and fails on any skipped test. Record the counts in `baseline-test-counts.md`. Written on the MC days, because WC.7 adds the Evolver team's pytest entry to it. |
| W0.3 | Injectable time. Today only `now` is injectable and every timer is real. Add one scheduler object (now, set and clear timeout) passed through `RuntimeOptions` and used for the wall clock, `wait` timeouts, the aggregator warning and layer ends. Production uses the real one. This is the only source change in M0; the existing tests must pass unchanged. |
| W0.4 | Write the four invariant tests that do not exist today: steer reclaim; a post arriving between `finish()` and the end of the worker's loop is not lost; compaction is counted as a model call with its cost; the price-table fallback. |
| W0.5 | Golden traces: the normaliser and comparer in section 2 of the test plan, and recordings for `--faux smoke` in forum, single, vote and peer-review mode plus the deterministic scripted scenarios. Scripted agents in golden scenarios decide from forum state, not from timing. Wall-clock scenarios are excluded from goldens. |
| W0.6 | Pin the three comparison-mode goldens (single, vote, peer review) by SHA-256 in `runtime/test/golden/PINNED`. Nothing in phase 1 may re-record them. |
| W0.7 | Prompt corpus for M2: every text `prompts.ts` produces, over the matrix in Q-M0-4. |
| W0.8 | Legacy reader fixtures: the trial folders written by the four scripted trials at this point, plus one trimmed and redacted real job per mode from `base_forum/jobs` (session text replaced by placeholders, structure kept). Save the outputs of every viewer API endpoint, `watch.py` and `summarize.py` for them. |

**Exit:** Q-M0-1 to Q-M0-6.

---

## M1 — Kernel extraction, hook bus, sandbox, rules as files

**Goal.** Same behaviour, new structure. Rule decisions leave the engine.

**Starts with a spike (half a day),** written up in `spike-rule-sandbox.md`: load a TypeScript rule file from
text into a `node:vm` context on Node 24 inside one task image; call a handler with a timeout; confirm an
infinite loop in a handler and at the top level of the file are both interrupted; confirm what pi reports for a
`bash` command that exits non-zero (`is_error`, exit code). If `vm` fails, use the worker-thread fallback
(R-16e).

| Id | Work item |
|---|---|
| W1.1 | `git mv` the contents of `base_forum/runtime` into `decorum/kernel`, which already holds the MC files (`src/api.ts`, the `src/testing.ts` signatures, `test/trace.schema.json`). Update path constants in the adapter, the Prime runner and the export tool (`RUNTIME_DIR`, the `parents[2]` assumptions, `DECORUM_BASE_FORUM_DIR`); add `DECORUM_ROOT`. Make the Pier upload recursive and include non-TypeScript files; make the Prime snapshot cover the same tree. Without this the new subfolders never reach the sandbox. |
| W1.2 | Split `runtime.ts` into the modules of `02-architecture.md` section 2, moving code without changing it. Add `constants.ts`. |
| W1.3 | `hooks.ts`: event construction, dispatch in rule-key order, resolution (refuse, allow, notify), probes (F-13a), decision logging in today's `refusal` row format. Only the seven hooks of the mapping below are raised; a handler for any other declared hook loads and is not called. |
| W1.4 | `sandbox.ts`, `registry.ts`, `testing.ts` (handler-level harness, to the signatures frozen in WC.2). `api.ts` is the MC file; it is used as frozen, not rewritten. |
| W1.5 | `state.ts` for what exists today: threads, post metadata, workers, usage, limits, decisions (each entry carries `effect`, S-9), tool-call history. Fields of the frozen state view with nothing behind them yet (plan, requests) are present and empty. |
| W1.6 | `decorum/versions/v000-base0/`: `rulebook.yaml` in today's format and keys, and one rule file plus test per existing rule (mapping below). The kernel loads this folder from a fixed path until M3. A minimal `rulebook check` command validates it. |
| W1.7 | Replace every direct `check*` call with `raise(...)` or a probe. Delete `enforce.ts`. `checkBudget` logic moves to `limits.ts`. `parseRulebook`, `BASE_RULEBOOK`, `withBudget` and `describeRules` stay as kernel functions with today's signatures until M4, because tests and prompts use them. |
| W1.8 | The comparison modes call `limits.ts` and a kernel accessor for `max_live_workers`; they raise no hooks. `evomas.own_copy` and the layer-share stop stay hard-coded. |
| W1.9 | Lint tests (import graph; no rule-key string literal in `kernel/src` outside `options.ts`, the legacy rulebook functions and the comparison-mode accessor). Mutation test: replacing any one rule file with a no-op makes its paired behaviour test fail. |

Mapping for W1.6 and W1.7:

| Today | Rule file in `v000-base0/rules/` | Hook | Call site |
|---|---|---|---|
| `checkRead` (`visibility`) | `visibility.ts` | `thread.read` | `read_thread` |
| `checkPost` (`posting`) | `posting.ts` | `thread.post` | `post` |
| `checkFinish` (`closing`) | `closing.ts` | `task.close` (raised by `finish`) | `finish` |
| `checkAuthorityTool` (`authority`) | `authority.ts` | `tool.call` | the `tool_call` extension |
| `checkSpawn` live, then total | `budget.max_live_workers.ts`, `budget.max_workers_total.ts` | `member.spawn` (one event per `assign_workers` batch) | `assignWorkersNow` |
| `checkResume` | `budget.max_live_workers.ts` | `member.resume`, as a probe | `revive`, `onWorkerIdle`; `revive` keeps writing today's `note` |
| `checkFinishTrial` (`budget.min_workers_total`) | `budget.min_workers_total.ts` | `trial.end` | the manager loop |
| `checkBudget` | none: `limits.ts` | none | unchanged |
| `workspace` | none: kernel option | none | unchanged |

Rule-key order gives the same precedence as today: `budget.max_live_workers` sorts before
`budget.max_workers_total`, and today the live cap is checked first.

One deliberate, test-visible difference: the `finish` tool no longer marks `evidence` as required under
`closing: evidence` (T-4). The rule still refuses a finish without it.

Frozen API. `api.ts` was frozen complete in MC; M1 does not edit it. M1 implements a subset: the seven hooks
in the mapping above and today's state fields. The 13 hooks not yet raised are listed in
`contracts/hook-status.md` as "declared, raised from M4".

**Exit:** Q-M1-1 to Q-M1-10.

---

## M2 — Prompts as templates

**Goal.** Prompts move to `.md.j2` files with no change in the text agents receive.

| Id | Work item |
|---|---|
| W2.1 | Add the pinned Nunjucks dependency; update the lockfile. Every task image rebuilds once (B-3). |
| W2.2 | `kernel/src/prompts.ts` becomes the template environment and render functions with today's signatures. |
| W2.3 | Port `authoritySystemPrompt`, `workerSystemPrompt`, `workerFirstPrompt`, `digest`, `WORKER_NUDGE` and the min-team re-prompt to templates in `decorum/prompts/`, branching on rule values where the TypeScript does. The rules block is still produced by the kernel's `describeRules`. |
| W2.4 | The forum-mode marker line (TP-10). `test/helpers.ts` and `faux.ts` identify forum agents by it and keep their existing fallbacks for the other modes. |
| W2.5 | Template variable comments and the contract test (TP-3). |

Frozen API. M2 does not touch `api.ts` and raises no new hook. The implemented subset is M1's; the other
hooks stay "declared, raised from M4".

**Exit:** Q-M2-1 to Q-M2-6.

---

## M3 — Version folders and the launch path

**Goal.** A trial runs against a named version folder, locally and on Prime.

| Id | Work item |
|---|---|
| W3.1 | Kernel CLI: `--version-dir` replaces `--rulebook` and the fixed path. `hash kernel`, `hash version`. Manifest parsing, `api_version` check, kernel-hash warning. |
| W3.2 | `v000-base0/manifest.json`; empty `playbook/` and `team/` folders with a README each. |
| W3.3 | Pier adapter: `version` kwarg (name or path), the remote layout of B-2, validation with `rulebook check`, hashes in the trial metadata. Remove `_resolve_rulebook`. |
| W3.4 | Prime runner: snapshot layout, the two hashes, verification before each trial (B-4). |
| W3.5 | `run_baseline.sh`: `VERSION` replaces `RULEBOOK` (setting `RULEBOOK` is an error that names `VERSION`). It accepts an explicit task list and a task concurrency (B-5), which the Evolver team's `evaluate.sh` needs for `--tasks` and `--concurrency`. The version, task list, concurrency, dry run and job folder behave as the launcher section of `cli.md` says (WC.4); the rule mode follows in W4.24. |
| W3.6 | Viewer: `start()` sends `VERSION`; the New-run sheet lists `decorum/versions/*`; saved setups gain an optional `version`; the hard-coded `"rulebook": "base-0"` goes; the run list shows the version. |
| W3.7 | `retry_failed.py` and `run_prime.py --resume` refuse pre-phase-1 jobs with the message in B-7. |
| W3.8 | Job `config.json` records the version, both hashes and the run environment (B-6) for local runs too. |
| W3.9 | The launcher and dataset obligations the MC contracts freeze, so that `evaluate.sh` can rely on them (WC.4, WC.5). Launcher (`contracts/cli.md` section 7): `TASK_IDS` with `DATASET` (a name or a dataset file path); a launch into an existing job folder exits 2; both launchers print `job: <absolute job path>`; `run_prime.py` honours `DRY_RUN=1` with its one `plan: <JSON>` line, no network call and no key; `RULE_MODE` other than empty or `all=enforce` exits 2 until W4.24. Adapter and Prime runner write `agent/decorum/kernel_exit.json` (`contracts/layouts.md` section 8.5; the adapter's kernel command runs under `pipefail`). The job `config.json` carries the `decorum` member of `layouts.md` section 9.3 (with W3.8; fixture `contracts/fixtures/job-config.json`). `datasets.py` (`layouts.md` section 6): `save` writes `schema_version`, `hash` and `task_meta` and gains `--dir <folder>`; new `upgrade <dataset file>...`; before tag `phase1-m3` phase 1 saves the whole-benchmark file `swebench-pro-v2-all` and upgrades every file in `base_forum/tasks/datasets/` (`ansible-smoke` included). |

Frozen API. M3 does not touch `api.ts` and raises no new hook: `phase1-m3` still implements M1's subset, with
the other hooks "declared, raised from M4". The Evolver does not run against this tag; it runs against M4 or
later.

**Exit:** Q-M3-1 to Q-M3-9. Tag `phase1-m3`.

---

## M4 — Forum v2

**Goal.** The whole design of documents 02 to 04. This milestone changes behaviour and creates the new
baseline. It is the largest; it is split in three so that each part can be reviewed.

### M4a — Implement to the frozen contracts

The contracts themselves were frozen in MC (WC.1 to WC.6); M4 does not redefine them.

| Id | Work item |
|---|---|
| W4.1 | Replace the MC stubs with real code. Every scripted trial validates against the MC schema; any deviation goes through the MC change procedure. Regenerate the fixture trial folders `trial-decisions/` and `trial-rule-error/` from the real kernel with a scripted scenario on `v900-fixture` (written here, in `kernel/test/`) that produces the same decisions: the double refusal, the deferral, the notification, the routing change and, for the second, the rule error; `trial-failed/` is `trial-decisions/` with reward 0, and `trial-no-summary/` stays hand-made. The identity fields are then set to the fixture constants (`version.sha256`, `kernel.sha256`, `kernel.version`), so the fixtures never carry a real kernel hash and Q-MC-1 keeps passing. The regenerated folders replace the committed ones by the change procedure (`../parallel-work-plan.md` section 7: a contract pull request at M4, before the lock, so no relock). They must keep the layout, every event kind and field, the decisions (rule, value, hook, effect, `also_refused`, the counts of the double refusal), the validity and the rule error; values only a real run fixes may change: times, tool-call, session and post ids, costs, tokens, usage, `system_prompt_sha256`, `evaluations`, `allow` and `probe_evaluations`, and text. Then confirm both contract suites still pass. |

### M4b — Rule machinery

| Id | Work item |
|---|---|
| W4.2 | Rulebook schema: `limits`, `forum`, `thread_types`, `norms`; validation R-17 to R-22; full `rulebook check` and `rulebook complete`; `--set` and the legacy flag aliases (R-25). Remove `parseRulebook`, `BASE_RULEBOOK`, `withBudget` and `describeRules`. |
| W4.3 | Scope resolution (R-5 to R-8b); object values (R-12); `enforcement` and the text caps (R-13, R-13a). |
| W4.4 | `options.ts`: `workspace`, `team.spawn`, `member.idle_turns`, `request.timeout_sec`, `auto_open`, `auto_join`. |
| W4.5 | Routing: default routing (F-25), `message.route`, deliver and queue, read permission across routing (F-29), `list_threads` filtering (F-30). |
| W4.6 | `requests.ts`, the `decide` tool, the defer state machine (F-14 to F-22). |
| W4.7 | Notification caps and queuing (F-23 to F-24b); quiescence wake. |
| W4.8 | Rule modes `enforce` and `describe_only` (K-7a), settable per rule: `--rule-mode all=describe_only` and `--rule-mode <rule-key>=describe_only`, repeated (P0); `rule_mode` and `rule_modes` in `summary.json`. P2: `silent`. |
| W4.9 | The (hook, effect) coverage collector used by the tests. |

### M4c — Plans, tasks, members, content

| Id | Work item |
|---|---|
| W4.10 | `plan.ts`: stores, structural validation, atomic `submit_plan` (P-1 to P-5), the transition table (P-6 to P-8). |
| W4.11 | Member lifecycle: unspawned entries, spawn on first started task or upfront, one session per member, states, live cap, next-task hand-off, kernel nudge and stall (H-10), deliveries to unspawned members held. |
| W4.12 | Tools of `04-tools-prompts-and-content.md` section 1, including `post` kinds; remove `assign_workers` and `finish`. |
| W4.13 | All 20 hooks raised at their points, with a fixture rule and test for each. `contracts/hook-status.md` is updated by the MC procedure: no hook is left as declared only. |
| W4.14 | `versions/v000-base/`: the 19 rule files with tests, `rulebook.yaml` (`base-1`), base playbook, four role cards, manifest. Delete `versions/v000-base0/`. Change the default version to `v000-base` in the adapter, launcher, Prime runner, viewer and saved setups. |
| W4.15 | Rename (D-5): agent name and role `manager`, role `member`; schema 2 summary keys and `end_reason` values; CLI aliases. |
| W4.16 | Trace schema 2 in `trace.ts` (TR-1 to TR-6), as frozen in WC.1: the rule-decision fields (TR-4a), `rules.<key>.by_hook` counted per handler return (with `also_refused` and `also_deferred`), `rule_errors`, `validity` and `infra_reason` in `summary.json`. |
| W4.17 | Templates rewritten (TP-9): policy-free core prompts, generated reference guide, `brief.md.j2`, new digest lines. |
| W4.18 | Scripted agents: new forum smoke script, the deadlock script, and the scripted-trial level of `testing.ts` (C-10 to C-11a). This item only provides the kernel's scripted trial (`--faux smoke`); switching the faux backend of `evaluate.sh` from a fixture copy to it is the Evolver team's work item WE6.2 (E-15a). |
| W4.19 | Comparison modes: move the assignment-style store calls they use into `modes/legacy_trace.ts`; they keep schema 1 and today's names. Their `summary.json` gains the three validity fields of TR-7 (`valid`, `validity`, `infra_reason`) and nothing else. |
| W4.20 | K-7 (file tools refused on the trace directory). |
| W4.21 | `atif.py` and the adapter's `_context_metadata` for schema 2 (the adapter reads every trial's summary, so this cannot wait for M5). |
| W4.22 | Rewrite the forum tests as their successors (table in the test plan). Re-record the forum goldens; the pinned comparison-mode goldens must still match. |
| W4.23 | P1: shell-edit detection (H-18). P2: isolated workspace across several tasks (P-9). The single-task isolated path is P0. |
| W4.24 | Rule-mode pass-through to the launcher (P0). `run_baseline.sh` accepts the rule mode (one or more `all=<mode>` or `<rule-key>=describe_only` entries), the Pier adapter takes it as a kwarg and adds one `--rule-mode` per entry to the kernel command, and the job `config.json` records `rule_mode` and `rule_modes` (B-5, B-6). The Prime runner does the same if Prime is kept (B-4). `DRY_RUN=1` prints the command with the rule mode in it. Setting names as frozen in the launcher section of `cli.md` (WC.4). Without this item `evaluate.sh --rule-mode` cannot reach the kernel. |

Key mapping from M1 to M3 names to M4 names:

| Before | After | Section |
|---|---|---|
| `visibility` | `thread.read` | forum, thread type |
| `posting` | `thread.post` | forum, thread type |
| `closing` | `task.close` | forum, thread type |
| `authority: manager \| player` | `manager.edits: false \| true` | forum |
| `budget.max_live_workers` | `team.max_live` | forum |
| `budget.max_workers_total` | `team.max` | forum |
| `budget.min_workers_total` | `team.min` | forum |
| `budget.usd_per_trial`, `budget.wall_clock_sec` | `limits.usd_per_trial`, `limits.wall_clock_sec` | limits |

Note that `team.max` now sorts before `team.max_live`, so when both would refuse a spawn the reason given is
the total cap, the reverse of today. This is a new baseline, so it is recorded here, not preserved.

**Exit:** Q-M4-1 to Q-M4-25. Tag `phase1-m4`. The Evolver team's integration with real trials (E6) starts from
this tag.

---

## M5 — Readers of trace data

| Id | Work item |
|---|---|
| W5.1 | `base_forum/scripts/trace_schema.py`: detect the schema and expose one normalised view (agents with role, events by kind, model keys) used by the viewer backend, `watch.py`, `summarize.py`. |
| W5.2 | Viewer backend: overview, detail, team analysis, search and compare over schema 2 (plan and tasks, members with role cards, decisions by rule, requests, rule errors, `valid` and `validity`, rule mode); schema 1 paths untouched. |
| W5.3 | Viewer frontend: plan panel, thread type badges, decision rows with rule key and value, request rows, an "invalid trial" banner, a generic row for unknown kinds, manager/member wording for schema 2 trials. |
| W5.4 | `watch.py` and `summarize.py` on both schemas, with the tests that do not exist today. |
| W5.5 | P1: `analyze_job.py` and `compare_jobs.py` read schema 2 forum jobs. |
| W5.6 | P2 guards: `analyze_mixed_run.py` and `export_outcomes.py` stop with a clear message on schema 2 jobs. |
| W5.7 | `base_forum/README.md` rewritten for the new layout, tools, rulebook, trace files and commands. |

**Exit:** Q-M5-1 to Q-M5-7.

---

## M6 — Gate, guides, comparison rulebooks, dry run

M6 is split in two so that the kernel can be locked as early as possible. The lock is what the Evolver team's
noise run and every candidate wait for.

### M6a — Version scripts, gate, kernel lock

| Id | Work item |
|---|---|
| W6.1 | `evolver/new_version.sh` with `--dest` and the exit codes 0, 1, 2 of E-5, `evolver/lock_kernel.sh` and `evolver/kernel.lock` in the format frozen in WC.3 (E-5, E-7), with the kernel CLI's `hash tree` (V-3). P1: the script `evolver/generate.sh` (E-10), written here because it is hash-locked. The lock covers `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh` and `decorum/evolver/generate.sh`; guides and references are not hash-locked. |
| W6.2 | The event-and-state corpus recorder (E-8). |
| W6.3 | `evolver/check.sh` with every step of E-6, structured output (check-result records with `status` `pass`, `fail` or `skip`), per-step time limits, `--out`, `--real-smoke`, `--workspace`, and the path lists of steps 2 and 3. Step 2 recomputes the hash of exactly the seven hash-locked paths (`decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh`, `decorum/evolver/generate.sh`) and compares each with `kernel.lock`, with no git history; with `--workspace` it does not compare `lock_kernel.sh` and `generate.sh`, which are absent there. Step 3 writes two records: `frozen_content`, which always runs, and `outside_change`, which checks only uncommitted changes outside the version folder, ignores `guides/` and `reference/`, and is skipped with code `workspace` under `--workspace`. The gate works in a checkout at or after the lock commit, beside sibling candidate folders, and in an exported copy with no project git history; it accepts a version folder that lies outside `decorum/versions/` (the Evolver host's own copy of a candidate, with the parent's folder beside it; E-6); it writes only to `--out` and `$TMPDIR` and takes no git lock. |
| W6.4 | Negative-case fixtures and the temporary-tree harness for cases that are not a version folder (a kernel edit), with an exported-copy mode (no project git history) and a read-only-tree mode. |
| W6.9 | Draft guides (E-9): every hand-written file of the E-9 table, complete enough that Q-M6-8 passes on them, committed before tag `phase1-m6a`. They include the Evolver team's text on `evaluate.sh` and on the two forms of expected decision if it has arrived; a missing part is marked as such. M6b revises the drafts (W6.6). Written by the guide author in parallel with W6.1 to W6.4; not on the kernel owner's path. |

**Exit:** Q-M6-1 to Q-M6-4, Q-M6-6, and Q-M6-8 on the draft guides. Tag `phase1-m6a`; the kernel is locked
and the draft guides are in the tag. The Evolver team's integration with the real gate (E7) starts from this
tag, and its noise run may start under the condition of section 0.

### M6b — Guides, comparison rulebooks, dry run

| Id | Work item |
|---|---|
| W6.5 | (Evolver team, step E5; not on the phase 1 path) `evolver/evaluate.sh` and the results collector (E-15, E-16). Listed here so the id stays defined; the contract was frozen in WC.4. |
| W6.6 | Hand-written guides (E-9), revised from the M6a drafts (W6.9) and the two dry-run reports, written for a reader who sees only the proposer-readable paths of E-4a. They describe `check.sh --workspace` and the two forms of expected decision (E-9). The proposer starts at `guides/README.md`; `evolver/README.md` is for people. The text on `evaluate.sh` in `evolver/README.md` and guide 04 is supplied by the Evolver team; phase 1 owns the files. P1: the generated references (E-10), produced by running `evolver/generate.sh` (written in W6.1). Guides and references are not hash-locked: fixes made here need no relock, and the Evolver records the guides' commit in each run's `state.json` (fixed when the run is initialised, so a fix reaches later runs only). |
| W6.7 | Comparison rulebooks as version folders that change values only (E-17): `c-hand` P0 (a test arm); `c-star`, `c-open` P1. `c-hand` is fed by the Evolver's step E8: its author reads only c000's noise-run evidence (access path in `../parallel-work-plan.md`), so it is written after the noise run. All three are frozen before round 1, with their `hash version` values recorded in the run's `preregistration.md` and in `baseline-results.md`; each first passes `check.sh` and a 3-task canary on EVOLVE with zero rule errors (launched by the Evolver team with `evolve.py setup-check --part c`; about $5 each, about $15 for three, counted in the spend outside the protocol). None is ever placed in the proposer workspace. `v000-base`'s `playbook/` and `team/` are frozen before the noise run, with `v000-base`'s hash recorded in the same two files. |
| W6.8 | The dry-run exercise by a person (phase 1) (E-12). The coding-agent half is run by the Evolver team as part (b1) of its setup check (E7), in the real proposer workspace defined in `../phase-2-evolver/02-architecture.md` section 9.1; phase 1 fixes the guides from both reports. |

**Exit:** Q-M6-7 to Q-M6-9. Tag `phase1-m6`. Q-M6-5 belongs to the Evolver team (E5) and must pass before the
noise run. Order inside M6b: `c-hand` waits for the noise run and must be frozen before round 1, so the tag
follows the noise run.

Fallback. If Evolver step E7 slips, M6b closes on the person's half of the dry run alone: Q-M6-7 passes on
the person's report, and the guides are fixed from it. The agent's half is reported when E7 completes; guide
fixes that follow from it need no relock. If the noise run (E8) slips, M6b closes without `c-hand`: Q-M6-9
passes on the hashes that exist, and its `c-hand` clauses are checked when `c-hand` is frozen, before round
1.

---

## M7 — Baseline and acceptance

| Id | Work item |
|---|---|
| W7.1 | (Evolver team, E5) Three repository-disjoint splits from SWE-bench Pro (open item O-1): EVOLVE 20, VALIDATION 20, TEST 30, saved with `datasets.py save` under `decorum/evolver/splits/` (git-ignored; hashes recorded). The construction rules are defined only in `../phase-2-evolver/05-evaluation-protocol.md` section 2. No task from the `ansible-smoke` repository is in VALIDATION or TEST. Chosen by criteria that do not use the runs below. Frozen before the noise run. |
| W7.2 | Real smoke: `DATASET=ansible-smoke VERSION=v000-base` locally, then on Prime if supported. |
| W7.3 | (Evolver team, E8) Noise run: `base-1` five passes on EVOLVE (pilot: three), run as five separate one-pass `evaluate.sh` calls (each with its own output folder, each resumable, `--abort-after-invalid 3` each), after `phase1-m6a`, same models, thinking levels and limits, no overrides; these are the baseline and c000's attempts. It may start under the condition of section 0 (setup-check part (a), tag `phase1-m6a`, signed preregistration of the splits and the lock: signature 1; signature 2, on the full checklist, comes before round 1). Phase 1 runs nothing on VALIDATION or TEST: those splits are reserved for the Evolver's finalists and its single test. Single agent, `c-star`, `c-open`: optional test arms (E9). P1: `base-0` once on EVOLVE at `phase1-m3`. P2: vote and peer review once on EVOLVE. |
| W7.4 | `baseline-results.md`, written by phase 1 from two hand-overs of the Evolver team. From the noise run's `results.json` files (one per pass): pass rate per pass; per-task flip count across passes; the smallest difference the passes can detect; cost. From c000's attempt folders (the `summary.json` of every trial) and the rule-activity table the Evolver team generates from them: rule decisions by rule, hook and effect; rule-text characters delivered; share of file edits made through the shell. `results.json` carries no rule activity, so these three never come from it. The file already holds the frozen hashes of W6.7. |
| W7.5 | Run the acceptance checklist; tag `phase1`. |

**Exit:** Q-M7-1 to Q-M7-5 and every acceptance criterion in the PRD.

Fallback. If Evolver steps E7 or E8 slip, M7 does not wait for the Evolver's rounds. `baseline-results.md`
then reports, on EVOLVE only: the baseline (the noise run, W7.3) and the comparison rulebooks `c-star` and
`c-open` (P1, if kept), each scored with `evaluate.sh` under the conditions of Q-M7-3. `c-hand` is excluded:
it gets no evaluation run before the test other than its 3-task canary (E-17), so the fallback reports no
`c-hand` number. Nothing runs on VALIDATION or TEST. The noise run is still reachable: it may start after
setup-check part (a), tag `phase1-m6a` and the signed preregistration of the splits and the lock (signature
1; section 0). A `c-star` or `c-open` pass costs about $30 and is outside the protocol budget. The Evolver's results
are reported as soon as E8 and E9 complete. The Evolver team, as owner of `evaluate.sh`, launches these
passes; if the Evolver team is unavailable the research lead runs the same `evaluate.sh` commands (open item
O-6, now settled).

---

## 9. What each milestone leaves runnable

| After | You can run | You cannot yet |
|---|---|---|
| MC | Validate the fixtures against the schemas; write rule files against the complete `api.ts`; the Evolver team's loop on its fake backend and on `evaluate.sh --backend faux` (fixture replay) | Run anything new in the kernel |
| M1 | Everything as today, from `decorum/kernel` | Choose a version; use the 13 hooks that are "declared, raised from M4" |
| M3 | `VERSION=<name>` locally and on Prime | Use the new schema, plans or tasks |
| M4 | `base-1` trials end to end, with trajectories | Inspect them properly in the viewer |
| M5 | Inspect schema 2 trials | Hand the system to the Evolver |
| M6a | Create a version and pass the gate against the locked kernel, in a checkout and in an exported copy (`check.sh --workspace`); read the draft guides (Q-M6-8 green on them). The Evolver team can start its noise run once setup-check part (a) has passed and the preregistration of the splits and the lock is signed (signature 1); its rounds also need parts (b1) and (b2) and signature 2 on the full checklist | Rely on guides revised from the dry runs; compare against a baseline |
| M6b | Add a rule by the book, from the revised guides; `c-hand`, written from c000's noise-run evidence, and `c-star` and `c-open` are frozen before round 1. Under the fallback, M6b closes on the person's dry run alone, and without `c-hand` if the noise run is late | Compare against a baseline |
| M7 | Report the baseline; hand phase 1 over as accepted. Under the fallback: the baseline, `c-star` and `c-open` on EVOLVE only | n/a |
