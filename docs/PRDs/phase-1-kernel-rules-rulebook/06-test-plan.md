# 06 — Test plan

Status: draft for implementation · Phase 1.
Test ids are `Q-M<milestone>-<n>`; the joint contract freeze (MC) has `Q-MC-1`. Tests marked "(Evolver team)"
are written and run by the Evolver team (`../phase-2-evolver/`); they are listed here because a phase 1
acceptance criterion depends on them. A milestone's exit is: all its tests pass, and all earlier milestones' tests
still pass, except those a later milestone explicitly replaces (section 4 lists the replacements).

---

## 1. Strategy

| Level | What it proves | Where it runs | Model calls |
|---|---|---|---|
| **Unit** | A rule handler, the hook bus, the sandbox, the registry, stores and state machines | `node --test`, seconds | None |
| **Scripted trial** | The whole kernel end to end with scripted agents on pi's faux provider | `node --test`, seconds each | None |
| **Golden trace** | Behaviour did not change across a refactor | `node --test`, compares normalised traces | None |
| **Snapshot** | Prompt text and reader outputs did not change, or changed only as approved | `node --test`, pytest | None |
| **Property** | An invariant holds over many random interleavings or rule-value combinations | `node --test`, seeded | None |
| **Mutation** | A rule file really carries the behaviour its test claims | `node --test` | None |
| **Adapter and reader tests** | Launch commands, uploads, hashes; viewer, watch, summarize, ATIF | pytest, Node test | None |
| **Docker smoke** | Pier, the image install, the upload and the kernel work together offline | `FAUX=smoke N_TASKS=1 run_baseline.sh` | None |
| **Faux evaluation** | `evaluate.sh` and the gate contracts hold without Docker, a model key or a verifier | `evaluate.sh --backend faux` (E-15a) | None |
| **Real smoke** | A real model works one known-solvable task under the new system | `DATASET=ansible-smoke` | Yes, one task |
| **Baseline** | The new baseline and its noise | The EVOLVE split (20 tasks); launched by the Evolver team as its noise run | Yes |

"Canary" is not a phase 1 term: it names 3-task runs of the Evolver team (stage 1 of its loop, and the one
check each comparison rulebook gets before the test, E-17). The one-task real run is the "real smoke".

Principles:

- **Characterise before changing.** M0 records what today's system does; M1 to M3 must reproduce it.
- **No untested surface.** Every hook, every effect per hook, every rule value, every tool error and every trace
  event kind has a test, and a coverage collector proves it (Q-M4-13).
- **A test must be able to fail.** Each requirement's test is written so that removing the behaviour breaks it;
  mutation tests check this for rule files.
- **Negative tests are first-class.** Bad rulebooks, bad rule files, hostile rules and broken versions each
  have a test that asserts the specific message.
- **Tests do not read prompt wording** in forum mode. Scripted agents identify themselves by the marker line.
- **Time is injected.** From M0 the kernel takes a scheduler (clock and timers). Tests advance it explicitly.
  Only three tests use real time: the wall clock stopping a stuck command, the handler timeout, and the Docker
  smoke.

## 2. Golden traces

A golden trace is only useful if it is deterministic and cannot quietly be re-recorded.

**Normalisation.** Before comparing, the normaliser:

- drops `seq`, `at` and every timestamp, duration, token count and cost;
- replaces thread, post, assignment and request ids with canonical ids assigned in order of first appearance
  per agent, including where they appear inside message text;
- replaces temporary paths, commit hashes, pi tool-call ids, session file names and process ids with
  placeholders;
- replaces numbers inside kernel-written reason strings (dollars spent, seconds elapsed) with placeholders;
- ignores fields listed as additive for that comparison.

**Comparison.** Two normalised traces are equal when: the ordered sequence of events attributed to each agent
is equal (kernel-written events belong to the agent that caused them, or to `kernel`); the multiset of all
events is equal; and a fixed list of happens-before pairs holds (for example a refusal precedes the next event
of the refused agent). Beside the trace, the golden records what agents saw: for each model call, a hash of the
system prompt and the text of the delivered messages; and the final tree's file list.

**Determinism.** Scripted agents in golden scenarios decide from what they have been sent, never from timing.
Scenarios whose outcome depends on a real timer are not goldens; they assert only the end reason.

**Tamper resistance.** The three comparison-mode goldens are pinned by SHA-256 at M0 and never re-recorded.
Forum goldens are replaced once, at M4, by design.

## 3. Harness and tooling

| Tool | Purpose | Arrives |
|---|---|---|
| `scripts/test_all.sh` | Runs every suite, prints counts, fails on any failure or skip. From MC it validates the contract fixtures and runs pytest over `evolver/loop/tests`; from M1 it includes rule tests; from M6a the gate tests | M0 (MC days) |
| Scheduler injection | Tests control time and timers | M0 |
| `test/helpers.ts` (`runTrial`, `scriptedRuntime`, policies) | Scripted trials. Extended in M4 with a rulebook builder and plan-aware policies | exists |
| Normaliser and comparer (`test/golden/`) | Section 2 | M0 |
| `kernel/src/testing.ts` | Rule-test harness: handler level (M1) and scripted-trial level (M4) | M1, M4 |
| Fixture rules (`kernel/test/fixtures/rules/`) | Small rules used only by kernel tests, at least one per hook | M1, M4 |
| Coverage collector | Records every (hook, effect) pair, rule value, tool error and trace event kind seen during the suite | M4 |
| `kernel/test/trace.schema.json` | JSON schema for `forum.jsonl` events and `summary.json`, schema 2 | MC |
| `decorum/evolver/contracts/` | `cli.md`, `layouts.md`, `hook-status.md`, `hook-effects.json`, `manifest.schema.json`, `check-result.schema.json`, `results.schema.json`, `CHANGELOG.md` and the WC.6 fixtures under `fixtures/` (`trial-decisions/`, `trial-rule-error/`, `results-complete.json`, `results-incomplete.json`, `check-result.json`, `v900-fixture/`, `faux-rewards.example.json`, a fixture `kernel.lock`), shared with the Evolver team | MC |
| Broken-version fixtures and the temporary-tree harness | Gate negative cases, and the positive cases: a checkout after the lock commit with sibling candidates, an exported copy with no project git history (`--workspace`), and a read-only tree | M6a |

---

## 4. Tests by milestone

### MC — Contract freeze

| Id | Test | Pass condition |
|---|---|---|
| Q-MC-1 | Contracts | Every WC.6 fixture validates against its schema; `tsc --noEmit` passes over `api.ts`; `api.ts` is complete: it declares all 20 hooks with an event type each and every state view field and helper of S-1 to S-11, and the entries of `state.decisions` have `effect` and no `outcome`; `contracts/hook-status.md` has one row per hook of `api.ts`, each "raised from M1" or "declared, raised from M4"; `cli.md` lists every flag in E-5, E-6, E-15, among them the per-rule `--rule-mode` and `--allow-unlocked`; `layouts.md` holds the version folder list, the name patterns, the dataset file format and the trial folder layout (WC.3, WC.5); both leads have signed the tag. Added by the review fixes: `cli.md` also lists `check.sh --workspace` and `evaluate.sh --dry-run`, states that `<dataset>` is a dataset file path, gives the exit codes of `new_version.sh` (0, 1, 2) and the one-line output of `hash kernel`, `hash version` and `hash tree`, states that the gate writes only to `--out` and `$TMPDIR` and takes no git lock and that `check.sh` accepts a version folder outside `decorum/versions/`, and has a launcher section that names a setting for each of: version, task list, task concurrency, rule mode, dry run, job folder; `layouts.md` also holds the `kernel.lock` format, the rule that resolves a task id to its instruction text and its metadata (repository, language, reference-patch size), the job folder layout and the reward-file places; the fixture `kernel.lock` parses in that format and names the seven hash-locked paths; `hook-effects.json` has exactly the 20 hooks of `api.ts`, each with the effects the hook table accepts; `check-result.schema.json` accepts a record with an unknown `step` and rejects a `status` other than `pass`, `fail`, `skip`, and the `check-result.json` fixture has one record of each status; `results.schema.json` requires `models`, `thinking` and a map-valued `rule_modes`, and rejects an `infra_reason` outside the list of E-16; the `trial-decisions/` fixture has one action refused by two rules, with one `decision` event, the second rule in `also_refused`, and a `refuse` count of 1 under each of the two rules in `by_hook` |

### M0 — Safety net

| Id | Test | Pass condition |
|---|---|---|
| Q-M0-1 | `test_all.sh` at tag `pre-phase1` | Every suite passes with zero skips; counts recorded (69 runtime tests expected) |
| Q-M0-2 | Scheduler injection | The existing tests pass unchanged with the scheduler added |
| Q-M0-3 | New invariant tests | Steer reclaim; no lost wake between `finish()` and loop end; compaction counted as a call with cost; price-table fallback. Each fails when its behaviour is removed (checked by temporarily disabling the code) |
| Q-M0-4 | Prompt corpus | Saved for: `workspace` (2) × `authority` (2) × `closing` (2) × `visibility` (2) × `posting` (2) × commit policy (2) × team range (none; at least; at most; between; exactly) × limits (set; null) × norms (empty; set); worker prompts with and without a branch; and `workerFirstPrompt`, `digest` (one and several events, with and without a status line), `WORKER_NUDGE`, the min-team re-prompt |
| Q-M0-5 | Golden traces | Recorded for the four scripted trials and the deterministic scenarios. Determinism: 200 fresh runs, with seeded 0 to 20 ms jitter added to each scripted model call, normalise to the same result. Sensitivity: swapping two events of one agent, dropping a refusal, or changing a rule id each makes the comparer fail. The three comparison-mode goldens are pinned |
| Q-M0-6 | Legacy reader snapshots | Outputs of every viewer endpoint (`/api/runs`, `/api/trials`, `/api/trial`, `/api/teams`, `/api/search`, `/api/insights`, `/api/datasets/compare`), `watch.py` and `summarize.py` saved for the legacy fixtures, which include a compaction, a regrade and a failed trial |

### M1 — Kernel extraction, hook bus, sandbox

| Id | Test | Pass condition |
|---|---|---|
| Q-M1-1 | Existing runtime tests | All pass. Allowed test edits: import paths; the unit tests that called `enforce.ts` functions directly move to rule tests (Q-M1-6 maps each). `BASE_RULEBOOK`, `parseRulebook`, `describeRules` and `withBudget` are still imported by tests and still exist |
| Q-M1-2 | Golden traces | Identical to M0 for all four modes, with no ignored fields. In particular the number and content of refusal rows is unchanged |
| Q-M1-3 | Hook bus | Handlers run in rule-key order; refuse gives one decision row naming the first refusing rule with others in `also_refused`; notify accumulates; an effect the hook does not accept is discarded and logged `effect_not_accepted`; allow logs nothing; a probe logs nothing and discards notifications. A scenario exceeding both worker caps gives the live-cap reason, as today. After a refusal, `state.decisions` holds an entry whose `effect` is `refuse`, with no `outcome` field. A fixture rule with a handler for a hook marked "declared, raised from M4" loads and is never called; the hooks raised across the suite (a probe raise, F-13a, counts: `member.resume` is raised as a probe in M1) are exactly those `hook-status.md` marks "raised from M1"; `api.ts` equals the file tagged `phase1-contracts` |
| Q-M1-4 | Sandbox, behaviour | A looping handler is stopped at `HANDLER_TIMEOUT_MS` and logged `timeout`; a throwing handler is logged `threw`; `process`, `require`, `fetch`, timers, `Date`, `Math.random` and dynamic import are unavailable; mutating the event or state changes nothing in the kernel; a value import is rejected at load; with a looping rule installed, a 1 s wall clock still stops a scripted trial |
| Q-M1-5 | Sandbox, hostile inputs | Each of these gives exit 2 at load or a `rule_error` within 2 s, and the kernel keeps running: a loop at the top level of the file; a loop inside the factory; a returned effect with a looping getter, a Proxy, or a `toJSON`; an async handler; `({}).constructor.constructor("return process")()`; an attempt to allocate 1 GB. Run once on the host and once inside a task image |
| Q-M1-6 | Ported rule tests | Each rule in `v000-base0/rules/` covers every value. A mapping table in the test file header lists every assertion of the deleted `enforce.ts` tests and the rule test that now makes it |
| Q-M1-7 | Registry | Duplicate key; default outside the schema; unknown hook name; missing `describe` for a value; file name not equal to key; default export not last: each exits 2 naming the file |
| Q-M1-8 | Kernel owns no rule logic | Import-graph lint; no rule-key string literal in `kernel/src` outside the allowed files; mutation: for each rule file, replacing it with a no-op makes its paired behaviour test in `runtime.test.ts` fail |
| Q-M1-9 | Launch path | Adapter test: the staged upload contains `src/tools/shared.ts`, `src/modes/evomas.ts` and `versions/v000-base0/rules/*.ts`. Prime plan test: the snapshot contains the same. Docker smoke completes |
| Q-M1-10 | Sandbox under load | 10,000 hook raises with a 200-entry history while four scripted agents run and the CPU is throttled: zero timeouts, 99th-percentile handler time under 10 ms. Spike report filed |


Deviations recorded at M1 (review, 30 November 2026):

- Q-M1-8, rule-key lint: the allowed files are `options.ts`, `rulebook.ts` and also `prompts.ts`, which still
  holds today's prompt texts that name rule keys; M2 (templates) was folded into M4, so `prompts.ts` keeps them
  until the templates replace it.
- Q-M1-8, mutation: the paired behaviour tests that `runtime.test.ts` does not have (the posting and resume
  values) live in `kernel/test/rules-behaviour.test.ts`, because Q-M1-1 keeps `runtime.test.ts` unchanged. The
  mutation test pairs each rule with tests in either file.
- Q-M1-10: "the CPU is throttled" is defined as two child processes that each spin one core for the whole
  measurement (`DECORUM_Q_M1_10_BURNERS` sets the number), beside the four scripted agents and the other test
  files `node --test` runs at the same time. The handler time is the sandbox calls of a raise; the test also
  reports the whole raise (state built and serialised, plus the handlers).
### M2 — Templates

| Id | Test | Pass condition |
|---|---|---|
| Q-M2-1 | Prompt identity | Every item of the Q-M0-4 corpus renders byte for byte equal, ignoring the forum marker line |
| Q-M2-2 | Variable contract | Each template's declared variables equal the variables it uses and the keys of its fixture context |
| Q-M2-3 | Undefined variable | Rendering with a missing variable throws and names it |
| Q-M2-4 | Existing tests and marker | All pass. Forum agents are identified by the marker; single, vote and peer-review prompts are byte-identical to M0 (no marker) and `evomas.test.ts` "word for word" still passes |
| Q-M2-5 | Golden traces | Identical to M0, including the recorded system-prompt hashes for the comparison modes |
| Q-M2-6 | Docker smoke after the image rebuild | Completes with the network closed |

### M3 — Version folders and launch path

| Id | Test | Pass condition |
|---|---|---|
| Q-M3-1 | Loader | Valid folder loads; unknown top-level entry, missing `manifest.json`, missing `rulebook.yaml`, unsupported `api_version`: each exits 2 with the reason; a kernel-hash mismatch warns and continues |
| Q-M3-2 | Hashes | A committed fixture tree hashes to a committed expected value on macOS and Linux, including a file with CRLF line endings and a file name in decomposed Unicode; changing any byte under `kernel/src` or `prompts` changes the kernel hash; changing `manifest.json` does not change the version hash; changing a rule file does |
| Q-M3-3 | Pier adapter | `_command` uses `--version-dir`; `version` accepts a name or a path; an unknown name lists the known versions; the remote layout matches B-2; `config.json` holds the version, both hashes and the run environment (B-6) |
| Q-M3-4 | Prime plan | Snapshot layout matches B-4; both hashes recorded; a mutated snapshot is refused before a trial starts |
| Q-M3-5 | Launcher | `DRY_RUN=1` prints a command containing the version and launches nothing; setting `RULEBOOK` exits 2 naming `VERSION`; environment and kwarg names for models are unchanged (B-8). With an explicit task list and a task concurrency set as the launcher section of `cli.md` names them, the printed command runs exactly those tasks at that concurrency; the job is written where the job-folder setting says |
| Q-M3-6 | Old jobs | `retry_failed.py` and Prime resume on a pre-phase-1 job config stop with the B-7 message and change nothing |
| Q-M3-7 | Existing suites and golden traces | All pass; golden identical to M0. `api.ts` still equals the file tagged `phase1-contracts`, and the hooks raised are still exactly those marked "raised from M1" |
| Q-M3-8 | Docker smoke and viewer | Smoke completes with `VERSION` set; the New-run test posts a version and `start()` passes it; the run list shows it |
| Q-M3-9 | Contract obligations (W3.9) | `TASK_IDS` runs only those tasks, in order; an unknown id, `TASK_IDS` without `DATASET`, and `TASK_IDS` with `TASKS` or `N_TASKS` exit 2; a second launch into the same `$JOBS_DIR/$JOB_NAME` exits 2; both launchers print `job: <path>`; `run_prime.py` with `DRY_RUN=1` prints one `plan:` line with the keys of `cli.md` 7.2 and makes no network call; `RULE_MODE=task.close=describe_only` exits 2 (until W4.24); a trial folder has `agent/decorum/kernel_exit.json` with the kernel's exit code (0, and 2 on a bad version); the job `config.json` validates against the `job-config-schema` block of `layouts.md`; `datasets.py save --dir` writes a file that validates against the `dataset-schema` block with correct `hash` and `task_meta`; `datasets.py upgrade` adds them without changing the ref; every file in `base_forum/tasks/datasets/` and `swebench-pro-v2-all` validates |

### M4 — Forum v2

Rule machinery:

| Id | Test | Pass condition |
|---|---|---|
| Q-M4-1 | Rulebook validation | Missing forum key; missing thread-type key; unknown section; unknown key; value outside schema; forum-only key under a thread type; nine thread types; two auto-opened types; invalid type name; `team.min > team.max`; a `describe` sentence over 200 characters; a type description over 300: each fails naming the key. `rulebook complete` fills only missing keys and is idempotent; an unquoted scalar that YAML 1.1 and 1.2 read differently (`off`, `yes`, `010`) is refused naming the key; a rule key whose last segment is `test` is refused (`contracts/layouts.md` section 2) |
| Q-M4-2 | Scope | A thread-type value overrides the forum value in that thread; a thread-less hook uses the actor's current task's thread; the manager's tool call uses the forum value; `thread.create` resolves with the requested type; a thread-type-only rule is not called when the thread is null; an object-valued key reaches the handler intact |
| Q-M4-3 | Routing | `all`, `mentions`, `digest`; `@all`; a queued message does not wake and is read at the next wake; an agent in both lists is delivered; unknown agents dropped; the default keeps an idle member asleep for a peer's post and wakes it for the manager's or a mention; two route rules chain in key order; a rule that routes to nobody cannot hide a request or a decision outcome (F-28); a mention to an agent without read permission delivers the notice without the text |
| Q-M4-4 | Defer | Request opened and the requester's call returns at once; approve performs the action as the requester; on the re-raise a defer is ignored and a refuse still applies; reject; expiry at `request.timeout_sec` on the scheduler; approved-then-refused tells both parties; a non-manager approver, or a defer on the manager's own action, is discarded as a rule error and the action allowed; pending requests expire at trial end; members do not have the `decide` tool; a deferred close puts the task in `close_pending` and back |
| Q-M4-5 | Notification caps | Minimum gap; maximum per trial; an undelivered notification is replaced; notifications from `tool.result` and `usage.update` are queued; a fixture rule that notifies on every `usage.update` causes no additional model calls; every rule-authored string is logged with `text_chars`; text over 500 characters is truncated |
| Q-M4-6 | Rule modes | `--rule-mode all=describe_only`: an action a rule would refuse succeeds, no handler is called, the reference guide is byte-identical to `enforce`. Per rule (P0): with `--rule-mode <rule-key>=describe_only` for one of two refusing rules, that rule's handler is never called and its action succeeds, the other rule still refuses, the guide is byte-identical, and `summary.json` has `rule_mode: per_rule` with exactly that key in `rule_modes`; the flag given twice sets both rules; an unknown rule key exits 2. P2 `silent`: the refusal carries only the rule key and the guide has no `describe` sentence |
| Q-M4-7 | Thread types | The auto-open type is opened at start and owned by the manager; auto-join adds every spawned member; `list_threads` shows only id, type and status of a thread the caller may not read; `thread.max_members` refuses the join that would exceed it; posting evaluates `thread.post` first, and under `thread.join: assigned` the post succeeds while the join is refused |
| Q-M4-8 | Trace directory | pi's `read`, `grep`, `find` and `ls` on `--out` and the pi agent directory are refused, including through `..` and a symlink; a member reads, greps and lists its own isolated worktree; ordinary repository reads work |
| Q-M4-9 | Overrides | `--set forum.team.max=4` and the legacy flags give the same resolved rulebook; an invalid override exits 2; overrides appear in `summary.json` and `config.json` |

Plans, tasks and members:

| Id | Test | Pass condition |
|---|---|---|
| Q-M4-10 | Plan validation | Duplicate member name; unknown dependency; cycle; owner or collaborator not in the team; invalid member name; unknown thread type; a `files` entry that is absolute or escapes the repository; second `submit_plan`: each is a tool error naming the problem and logged as a note. A one-task one-member plan is accepted. Atomicity: a plan with one refused assignment creates nothing and lists the refusal |
| Q-M4-11 | Task transitions | Every row of the P-6 table, with its actor and each "who is told"; every transition not in the table is a tool error; a cancelled dependency is satisfied and a stalled one open under `task.start: deps_done`; reopening a closed task tells the owners of started dependents |
| Q-M4-12 | Member lifecycle | Spawn at first started task; `team.spawn: upfront` spawns at plan acceptance; a member's second task runs in the same session file and its context contains the first; an idle member is woken by a delivery; a refused resume is retried when a slot frees; a delivery to an unspawned member is held and arrives after spawn; the kernel nudge fires on each idle turn regardless of notification caps and the task stalls at `member.idle_turns`, on a scheduler that does not advance |
| Q-M4-13 | Coverage | The collector shows, across the suite: every (hook, effect) pair the hook table in `api.ts` accepts was applied at least once and every pair it does not accept was discarded at least once; every value of every rule and kernel option was in force in some trial; every documented tool error occurred; every schema 2 event kind was written. The test reads the lists from `api.ts`, the registry and the schema file, so adding a hook without a test fails it. No hook in `hook-status.md` is still "declared" only |
| Q-M4-14 | Tools | For every tool in `04-tools-prompts-and-content.md`: the success path, each documented error, and the hook(s) raised with the documented fields; tool schemas are identical under two different rulebooks (T-1, T-4); `assign_workers` and `finish` do not exist |
| Q-M4-15 | Built-in rules, paired | For each of BR-1 to BR-19 and each pair of values: the same scripted action is refused, deferred or rerouted under one value and proceeds under the other, with the rule key in the trace. Mutation: replacing any rule file with a no-op makes its paired test fail |
| Q-M4-16 | Trial end | `trial.end: all_tasks_closed` sends the manager back listing open tasks; `team.min` sends it back; the wake limit is checked before the decision is logged and ends the trial with `manager_wake_limit`; the manager ending its turn while a member is `waiting` does not end the trial |
| Q-M4-17 | Liveness | The scripted deadlock trial: the manager's `wait` returns within one tick of quiescence on the scheduler, `quiescent` is logged once, and the trial ends with `manager_done`. Property test: 500 seeded random interleavings of close, reopen, mention, `wait` and deferred close across four members never exceed `team.max_live` live members, never lose a delivery, and every held resume eventually fires. Property test: for 200 random combinations of base rule values the scripted smoke trial ends before the wall clock |
| Q-M4-18 | Templates | New snapshots approved in review; no reserved policy phrase in the fixed templates; the reference guide lists every active key exactly once, changes when a value changes, and contains the limits-of-enforcement paragraph and each rule's enforcement class |
| Q-M4-19 | Base content | The four role cards parse; a malformed card, an unknown `tools` value or an unknown thread type exits 2; the playbook has no reserved policy phrase; `role.tools: enforce` refuses an edit by a `no_edit` member |
| Q-M4-20 | Trace schema 2 | Every event of every scripted trial validates against `trace.schema.json`; every `decision`, `notification` and `routing` carries rule, value, hook, effect, task, thread, thread type, member and reason (TR-4a), and actor where it applies; every count in `summary.json` equals the count from folding `forum.jsonl`; the summary carries the kernel constants, rule mode, per-rule evaluation counts and per-member prompt hash; `by_hook` counts equal the folded `effect` counts per rule and hook; a crashed scripted trial reports `infra_invalid` with `infra_reason: kernel_crash`, and a valid trial has `infra_reason: null`. Counts are per handler return: in a scripted trial where two rules refuse one action there is one `decision` event, the second rule is in `also_refused`, each of the two rules has `refuse: 1` for that hook, and the fold (which counts `also_refused` and `also_deferred`) gives the same; a rule whose defer lost to a refusal is in `also_deferred` with `defer: 1` |
| Q-M4-21 | Rule failure end to end | A version with a looping rule and one with a throwing rule, each misbehaving only under a non-default value: the trial completes, `rule_error` is logged, `summary.valid` is false and `summary.validity` is `rule_invalid`. A comparison-mode trial run against the same version is unaffected (no rule file is loaded) |
| Q-M4-22 | Invariants | The nine invariants of `02-architecture.md` section 8, each by the successor of its M0 test; two spawning actions in one message respect the caps and reuse no name |
| Q-M4-23 | Comparison modes | Normalised `forum.jsonl` for single, vote and peer review equals the pinned M0 goldens. Their `summary.json` equals M0's on every field except `rulebook`, `decorum_version`, the hash fields and the three added validity fields (TR-7): a completed single-mode trial has `valid: true`, `validity: valid`, `infra_reason: null`, a crashed one `infra_invalid`, and none is ever `rule_invalid`. `evomas.test.ts` passes with only the cap key renamed. These modes still write `authority`, `aggregator` and today's `end_reason` values |
| Q-M4-24 | End to end | Docker smoke with the new scripted forum trial; the adapter's trajectory test passes with members linked by `spawned_by`; isolated workspace (worktree at spawn, commit on close, `merge_member`, conflict reported); real smoke: `DATASET=ansible-smoke VERSION=v000-base` runs with `valid` true and zero rule errors, and passes in at least one of two attempts. P1: a `bash` command that writes a file yields a `tool.result` listing it, with `paths_exact: false` under overlap. P2: a member's second task under `isolated` merges `HEAD` first |
| Q-M4-25 | Launcher rule mode | With the rule mode set to `<rule-key>=describe_only` for two rules, `DRY_RUN=1 run_baseline.sh` prints a command that carries both entries; the adapter's `_command` has one `--rule-mode` per entry; the job `config.json` records `rule_mode: per_rule` and a `rule_modes` map with exactly those two keys; `all=describe_only` and the default (no setting, `enforce`, empty map) likewise; an unknown rule key fails before any trial starts. A Docker smoke with one rule in `describe_only` writes a `summary.json` whose `rule_modes` equals the job config's. If Prime is kept, the Prime plan carries the same entries |

Tests replaced at M4: Q-M1-2, Q-M2-5 and Q-M3-7 (forum goldens are re-recorded; the comparison-mode part
continues as Q-M4-23); Q-M1-6 (the `v000-base0` rule tests are replaced by the `v000-base` rule tests); Q-M2-1
(replaced by Q-M4-18).

Successors of today's `runtime.test.ts` (26 tests) and `prompts.test.ts` (3 tests):

| Today | After M4 |
|---|---|
| Opens a thread, assigns two workers, work is committed | Submits a plan with two tasks and two members; both close; committed |
| Single mode has no forum tools | Kept |
| Assigning past the live cap is refused | A third task's owner is not spawned while two members are live under `team.max_live: 2`; it starts when one goes idle |
| Dollar budget stops every agent | Kept (now `limit_stop`) |
| Wall clock stops a stuck trial | Kept (real timer) |
| A post reaches a busy authority (steering) | Kept, for the manager |
| The authority sends a finished worker back | `reopen_task` returns the task to its owner in the same session |
| A worker that stops without finish is nudged, then stopped | The kernel nudges twice; the task stalls at the third idle turn; the manager is told; three model calls |
| Isolated workspace and merge | Q-M4-24 |
| `visibility: participants` | `thread.read: participants` |
| `closing: evidence` | `task.close: evidence` |
| A stop with a queued message ends the trial | Kept |
| Two assign calls in one message respect the cap | Q-M4-22 |
| A finished worker can be sent back at the total cap | Reopening a task for an existing member does not count against `team.max` |
| An @name reaches an agent from any thread and wakes it | Kept, plus the no-read-permission notice |
| Posting in another thread makes you a participant | Under `thread.join: open`; under `assigned` the post succeeds and the join is refused |
| A second finish is a no-op | A second `close_task` is a no-op |
| `mentionsIn` | Kept |
| Authority's write and edit refused | `manager.edits: false` |
| Player and single mode may edit | `manager.edits: true`; single mode |
| Commit policy leave | Kept |
| Leave-policy prompt wording | Template snapshot |
| A tighter benchmark clock is enforced and told | Kept |
| At most 6 workers | `team.max` at plan submission and at spawn |
| Minimum team send-back | `team.min` on `trial.end` |
| Wake limit | Kept |
| `prompts.test.ts`: manager prompt carries the procedure | The procedure is in the playbook; snapshot of `manager.md.j2` plus playbook |
| `prompts.test.ts`: prompt follows rule values | The reference guide changes with values (Q-M4-18) |
| `prompts.test.ts`: worker prompt carries persona, thread, agreement | Snapshot of `member.md.j2` and `brief.md.j2` |

Deviations recorded at M4 (integration, 1 December 2026):

- Q-M2-1: `kernel/test/prompt-corpus.test.ts` and `kernel/test/prompt-corpus/` are deleted (owner cut 5: M2 folded
  into M4, Q-M2-1 dropped); the base-0 prompts it pinned are gone. Its successor is Q-M4-18 (template snapshots).
- `prompts.test.ts` is deleted: its three tests pinned base-0's forum prompts (`authoritySystemPrompt`,
  `workerSystemPrompt`), removed with forum v2; the successors are in `templates.test.ts` (the last three rows of
  the table above). It held no comparison-mode prompt test; those are Q-M4-23's part in `templates.test.ts`.
- `rules.test.ts`: the six base-0 rulebook parser tests are deleted with the parser (`rulebook.ts` keeps only the
  comparison modes' legacy shape); R-17 to R-22 are `registry.test.ts`, the budget flags as `--set` aliases are
  `cli.test.ts`. Kept: the limits check. The forum-numbering test is replaced by a Forum v2 thread and post test.
- `rules-behaviour-base0.test.ts` (base-0 `posting` and the resume half of the live cap) is deleted, fully covered
  by `rules-behaviour.test.ts` ("thread.post", "team.max_live") and `lifecycle.test.ts` (refused resume retried).
- The runtime successors that live in another file are listed in `runtime.test.ts`'s header.
- Q-M1-8, rule-key lint: the allowed file is `options.ts` only. The detector reads the base-1 keys from
  `versions/v000-base/rules`: reads of `forum[...]` / `thread_types[...][...]` for every rule key, and strings
  equal to a rule key that is not also a hook name (object-literal keys and longer text are not flagged).
- Q-M1-10 runs on base-1 (v000-base's 19 rules plus v900-fixture's `task.verify` at `test_run`).
- Forum goldens (Q-M1-2, Q-M2-5, Q-M3-7 successors): `forum.golden.json` was re-recorded once on base-1
  (`smoke-forum` plus nine scripted scenarios). For schema 2 the normaliser drops what depends on timing: event
  timestamps and `message_seq`; in the summary, model calls, wakes, per-agent usage, prompt hashes,
  `edits.by_tool.bash` (shared-checkout overlap) and the rule counts of `tool.call`, `tool.result`,
  `usage.update` and `member.resume`; in forum views, the results of `list_tasks`, `list_threads` and
  `read_thread` (snapshots of state other agents change). New happens-before pairs for schema 2:
  refused-decision-then-agent, plan-then-spawn, start-then-close, stop-vs-close. The sensitivity test (c) runs
  on `forum-manager-refusal`.
- Q-M4-23: the pinned comparison goldens are byte-identical; the in-process harness gives the comparison modes
  base-0's rulebook (`rulebook.ts` `BASE_RULEBOOK`), and the CLI smoke from `v000-base` ignores only
  `rulebook.name` and `rulebook.description` (the legacy view of base-1 equals base-0's otherwise).
- Prime (deferred): `run_prime.py` and the adapter's legacy `rulebook` kwarg now use the default version
  `v000-base`; `PRIME_LEGACY_VERSION` is gone with `v000-base0`.
- Q-M4-13: `coverage.test.ts` is enabled. `coverage-trials.test.ts` adds the real trials the collection lacked
  on the integrated build: a member's `claim_task` deferred by `fx.task_assign` (the `(task.assign, defer)` pair
  applied; a defer on the manager's own assignment is discarded, F-17) under `request.timeout_sec 30`, and a
  trial under `team.max 0` and `workspace: isolated` whose manager gets an error from `amend_plan`,
  `assign_task`, `reopen_task`, `decide` and `merge_member`. `wait` is no longer in the tool-error list: it
  documents no error (an out-of-range timeout is clamped, a malformed one is refused by pi's schema check
  before the kernel records the call). `test_all.sh` runs the runtime suite once with collection on
  (`coverage-preload.ts`; the runtime glob leaves out `coverage.test.ts`) and then the `coverage` suite, which
  asserts on that collection; run alone, `coverage.test.ts` collects the suite itself.
- Kernel fix found by the no-lost-wake successor: the manager's `wait` returns with the no-work notice when its
  last working member goes idle while it waits (before, only the wait's timeout ended it).
- Q-M4-17 property run counts (M4 review S-3): the orderings property (`liveness-property.test.ts`: close,
  reopen, mention, `wait` and deferred close across four members, team.max_live 2, seeded) runs 50 orderings by
  default and the full 500 with `DECORUM_ORDERINGS_RUNS=500`; the rule-value property
  (`rules-behaviour-smoke.test.ts`) runs 20 combinations by default and the full 200 with
  `DECORUM_PROPERTY_RUNS=200`. The defaults keep `test_all.sh` fast on one machine; both full counts pass.
- Kernel fix found by the orderings property: a task started for an idle (spawned) owner, e.g. a reopened task,
  now raises `member.resume` (H-9, cause `task_started`) before the brief, so team.max_live holds; a refusal
  leaves the task pending and the start is retried when a member goes idle.

### M5 — Readers

| Id | Test | Pass condition |
|---|---|---|
| Q-M5-1 | Viewer backend | Legacy fixtures give the Q-M0-6 snapshots unchanged for every endpoint. Schema 2 fixtures, generated by running kernel scripted trials and validated against `trace.schema.json`, give overview, detail, team analysis, search and compare results that match hand-written expectations |
| Q-M5-2 | Viewer frontend | New-run sheet posts the version; an unknown event kind renders as a generic row without an error; a schema 2 trial with `valid: false` shows the banner |
| Q-M5-3 | `watch.py` and `summarize.py` | Legacy fixtures give the saved output. For each schema 2 event kind `watch.py` prints a line containing the actor and the kind's key fields (listed in the test); neither tool throws on an unknown kind |
| Q-M5-4 | Analysis scripts | P1: `analyze_job.py` and `compare_jobs.py` complete on a schema 2 scripted job. P2: `export_outcomes.py` and `analyze_mixed_run.py` exit with the guard message on a schema 2 job |
| Q-M5-5 | Real legacy jobs | `scripts/tests/check_legacy_jobs.py` compares, for every job in `base_forum/jobs`, the counts (passed, not passed, failed, cost) the viewer reports now with a file recorded at tag `pre-phase1`. It fails if fewer than 10 jobs are found. Run on the machine that holds the jobs |
| Q-M5-6 | Docker-produced trial in the viewer | The trial folder written by the M4 Docker smoke opens in the viewer backend and returns its plan, members and decisions |
| Q-M5-7 | Manual viewer checklist | Section 8, signed with date and commit |

### M6 — Gate, evaluation, guides

M6a exits on Q-M6-1 to Q-M6-4, Q-M6-6, and Q-M6-8 run on the draft guides; M6b on Q-M6-7 to Q-M6-9, with
Q-M6-8 run again on the revised guides. Q-M6-5 is the Evolver team's (step E5).
Fallback: if Evolver step E7 slips, M6b exits on the person's half of Q-M6-7; the agent's half is run and
reported when E7 completes.

| Id | Test | Pass condition |
|---|---|---|
| Q-M6-1 | Gate, positive | `check.sh` on `v000-base` (the root, no parent) exits 0. Afterwards `hash version` is unchanged and the folder still loads. Every record in `check-result.json` has a `status` of `pass`, `fail` or `skip`. Checkout after the lock: at a commit later than the lock commit that adds or changes files outside the hash-locked paths (a later phase 1 milestone's files, `evolver/evaluate.sh`, `evolver/collect.py`, `evolver/loop/`, `evolver/guides/`, `evolver/reference/`, a promoted version folder, a filed hook request), with two uncommitted sibling candidate folders present, the gate passes: neither step 2 nor step 3 fails and no relock is needed, because step 3 looks only at uncommitted changes. Exported copy: with `--workspace --out`, in a copy of the tree that has no project git history (a fresh `git init` with one commit) and holds neither `lock_kernel.sh` nor `generate.sh`, the gate passes; step 2 ran no git command; the `outside_change` record has status `skip` and code `workspace`; the `frozen_content` record ran; every other step ran. Read-only tree: with every file and folder read-only except `--out` and `$TMPDIR`, the gate passes in both modes, and a listing before and after shows nothing created or changed outside those two folders and no git lock file taken. `--out` writes only there. Step 2 covers exactly seven paths: `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh`, `decorum/evolver/generate.sh`. Version folder outside `decorum/versions/`: `check.sh` given a copy of a valid child that lies outside the tree's `decorum/versions/` (the Evolver host's copy), with the parent's folder beside it, runs every step and passes; the same copy with one changed frozen file fails `frozen_content`; the copy itself is not reported as an outside change. Two gate runs on different version folders at once both pass |
| Q-M6-2 | Gate, negative | Every case in section 7 fails at the named step with the named code, or exits 2 where the table says so; static cases are all reported in one run; no dynamic step runs after a static failure, and each such step is recorded as `skip` with code `static_failed` |
| Q-M6-3 | Corpus | `corpus.jsonl` contains every hook, with at least 20 pairs for each hook that fires more than once per trial; each pair holds an event and a state view that validate against the API types |
| Q-M6-4 | Base equivalence | A version that adds a rule with a no-op default passes. The same rule with handlers that act under the default fails at step 8. A version that changes a built-in rule so that behaviour differs under the parent's rulebook fails at step 9, naming the first differing event. A version whose parent is not the root passes step 9 without stored goldens |
| Q-M6-5 | Evaluate | (Evolver team) `evaluate.sh --backend faux` on a two-task dataset given as a file path, two attempts per task: `results.json` validates against `results.schema.json` after every trial and `complete` turns true only at the end; `trial_dir` exists for each trial; a `rule_invalid` trial counts as a fail; an `infra_invalid` trial is excluded and retried once under `--retry-infra 1`; `--abort-after-invalid 0` stops at the first; `--max-cost-usd` stops and exits 3; `--resume` runs only missing trials; `--tasks` restricts; `--concurrency` is recorded; `--out` writes only there; `--rule-mode <rule-key>=describe_only` and `--rule-mode all=describe_only` are accepted and recorded, with `rule_modes` a map; `results.json` carries `models` and `thinking`; each `infra_reason` value comes from its one source (E-16); with a non-faux backend and `--dry-run` a kernel hash that differs from `kernel.lock` is refused (exit 2), and with no `kernel.lock` the command exits 2 unless `--allow-unlocked` is given, in which case a real call's `results.json` carries `unlocked: true`; a `--dry-run` call that passes its checks prints the launcher commands, with the rule mode in them, launches nothing and writes no `results.json`; the manifest gains one `scores` entry, none under `--no-manifest-write` |
| Q-M6-6 | Scripts | `new_version.sh` produces a folder that passes the gate unchanged, also when the parent is given as a directory path and when `--dest` names the `decorum/versions/` folder of an exported copy of the tree with no project git history. It exits 0 on success, 1 on a usage error (a bad name, a missing argument) and 2 on a failure (missing parent, existing destination, missing `kernel.lock`), and leaves nothing at the destination on 1 or 2. `hash kernel`, `hash version` and `hash tree` each print one line of 64 lowercase hexadecimal characters; `lock_kernel.sh` writes a `kernel.lock` that validates in the frozen format and whose seven path hashes equal `hash tree` of each path; `lock_kernel.sh` refuses when a kernel test fails and never touches the pinned goldens. P1: `generate.sh` exists at the lock commit and runs; once M6b has produced the references, regenerating them produces no diff |
| Q-M6-7 | Dry-run exercise | The person's report is filed (phase 1); the agent's report is the Evolver setup check (Evolver team, E7). In each: `task.verify` added as `v001-example`; the gate passed; the rule's scripted trial shows a close refused by `task.verify` and then allowed; one real task ended with `valid` true and zero rule errors; `git status` shows changes only under `versions/v001-example/` and `evolver/results/` (for the agent: only the child version folder and its output folder). The agent's session runs in the proposer workspace defined in `../phase-2-evolver/02-architecture.md` section 9.1, and shows it opened no file outside the paths in E-4a. The whole of `decorum/kernel/` and `decorum/prompts/` is present and readable there; under `evolver/` only `guides/`, `reference/`, `contracts/`, `check.sh`, `new_version.sh` and the read-only `kernel.lock` are, and in particular not `evolver/README.md`, `evaluate.sh`, `collect.py`, `loop/`, `splits/`, `runs/`, `results/`, the lock scripts or `hook-requests/`. No comparison rulebook (`c-hand`, `c-star`, `c-open`) and no project git history is in the workspace. The agent ran the gate as `check.sh --workspace --out`, and the host's full gate run on its own copy also passed. If it wrote a hook request, the request is in its output folder (`out/hook-requests/`) and the host filed it. The guides are fixed from both reports, with no relock. Fallback: if E7 slips, the test passes for M6b on the person's half alone, and the agent's half is run when E7 completes |
| Q-M6-8 | Documentation | Every command in the READMEs and guides that can run without a key is executed by a script and exits 0. The READMEs and guides name every tool and every rulebook key, and contain none of `assign_workers`, `finish(`, `RULEBOOK=`, `enforce.ts`, `--repeats`, `--canary`. The files under `guides/` and `reference/` link to no path under `evolver/` that the proposer cannot read (E-4a), tell no reader to write under `evolver/hook-requests/`, and name the field of `state.decisions` as `effect`. They describe `check.sh --workspace`, the three `status` values of a check-result record and the two forms of expected decision (E-9), and nowhere offer `allow` as an expected effect or tell the reader to run the gate in a git worktree. The test runs twice: on the draft guides at `phase1-m6a` (W6.9) and on the revised guides at `phase1-m6` |
| Q-M6-9 | Comparison rulebooks and freeze | `c-hand` passes the gate and differs from `v000-base` only in `rulebook.yaml` (P1: `c-star` and `c-open` likewise). Each comparison rulebook has a 3-task canary on EVOLVE through `evaluate.sh` (launched by the Evolver team) in which every trial is valid and has zero rule errors; it has no other evaluation run before the test, except `c-star` and `c-open` under the slip fallback. The Evolver run's `preregistration.md` and `baseline-results.md` record the `hash version` of `v000-base` (which covers `playbook/` and `team/`), dated before the noise run, and of each comparison rulebook, dated before round 1; re-hashing at acceptance gives the same values. `c-hand`'s recorded reasoning cites only c000's noise-run evidence. No comparison rulebook is present in a proposer workspace (Q-M6-7). If the noise run slips, the `c-hand` clauses are checked when `c-hand` is frozen. Scripted trials under `--rule-mode all=describe_only` and under `--rule-mode <rule-key>=describe_only` pass Q-M4-6 at the locked kernel |

### M7 — Baseline and acceptance

| Id | Test | Pass condition |
|---|---|---|
| Q-M7-1 | Full suite at the release candidate | `test_all.sh` passes with counts at or above the M0 record for the suites that existed then, zero skips, and includes kernel, rule, gate and reader tests; `check.sh` passes on `v000-base` |
| Q-M7-2 | Real smoke | Runs with `valid` true and zero rule errors locally (and on Prime if supported), passing in at least one of two attempts |
| Q-M7-3 | Baseline validity | For every scored trial of every pass of the noise run (`base-1` on EVOLVE; five separate one-pass `evaluate.sh` calls, three in the pilot, launched by the Evolver team): `valid` true, zero rule errors, no overrides, rule mode `enforce` with an empty `rule_modes` map, the same `kernel_sha256` (the locked hash) and `version_sha256`, the same models and thinking levels (as each `results.json` records them), the same backend and concurrency, one attempt per task in each pass; `unlocked` false in every `results.json`; infrastructure errors at most 10% per pass after one retry. No phase 1 job ran on VALIDATION or TEST, and no VALIDATION or TEST task belongs to the `ansible-smoke` repository. Fallback (E7 or E8 slipped): the same conditions hold for every scored trial of each `c-star` and `c-open` pass on EVOLVE, and no `c-hand` pass on EVOLVE exists |
| Q-M7-4 | Results recorded | `baseline-results.md` holds, from the noise run's `results.json` files (one per pass): pass rate per pass for `base-1` (at least three passes); the number of tasks whose result differed between passes; the smallest difference in pass rate these passes could distinguish from noise; cost. It holds, from the `summary.json` files in c000's attempt folders and the rule-activity table handed over by the Evolver team, and not from `results.json`: rule decisions by rule, hook and effect; rule-text characters delivered; share of edits made through the shell. The table's totals equal the sums over those `summary.json` files. Fallback (E7 or E8 slipped): it also holds the pass rate per pass and the cost of `c-star` and `c-open` (P1, if kept) on EVOLVE, holds no `c-hand` number and no VALIDATION or TEST number, states that these passes are outside the protocol budget, and states that the Evolver's results follow when E8 and E9 complete |
| Q-M7-5 | Legacy jobs | Q-M5-5 passes at the candidate commit |

---

## 5. Acceptance criteria to tests

| Criterion | Tests |
|---|---|
| AC-1 | Q-M7-1 |
| AC-2 | Q-M4-23, re-run in Q-M7-1 |
| AC-3 | Q-M4-13 |
| AC-4 | Q-M4-13, Q-M4-15, Q-M4-7, Q-M4-12, Q-M4-24; each rule's own test |
| AC-5 | Q-M4-1 |
| AC-6 | Q-M4-24, Q-M5-1, Q-M5-2, Q-M5-6, Q-M5-7 |
| AC-7 | Q-M4-17 |
| AC-8 | Q-M1-4, Q-M1-5, Q-M4-21 |
| AC-9 | Q-M6-1, Q-M6-2, Q-M6-4 |
| AC-10 | Q-M6-7 (fallback: the person's half alone) |
| AC-11 | Q-M4-24, Q-M7-2 |
| AC-12 | Q-M6-5, Q-M7-3, Q-M7-4 (fallback: with their comparison-rulebook clauses) |
| AC-13 | Q-M0-6, Q-M5-1, Q-M5-5, Q-M7-5 |
| AC-14 | Q-M6-8 |

## 6. Requirement groups to tests

| Requirements | Tests |
|---|---|
| K-1, K-9 to K-11 | Q-M1-3, Q-M1-8, Q-M4-13 |
| K-2, V-1 to V-5 | Q-MC-1, Q-M3-1, Q-M3-2 |
| K-3 | Existing budget and wall-clock tests; Q-M1-4 |
| K-4 | Q-M0-3, Q-M1-1, Q-M4-22 |
| K-5 | Q-M4-20 |
| K-6, N-7 | Q-M1-2, Q-M2-4, Q-M4-21, Q-M4-23 |
| K-7 | Q-M4-8; K-7a: Q-M4-6, Q-M6-9 |
| K-8 | Q-M1-7, Q-M3-1, Q-M4-1 |
| K-12 | Q-M1-1 (old keys still load through M3), Q-M4-1 |
| P-1 to P-8 | Q-M4-10 to Q-M4-12; P-9: Q-M4-24 |
| TR-1 to TR-7 (with TR-4a) | Q-MC-1, Q-M4-20, Q-M4-23, Q-M5-1; TR-7: Q-M4-23 |
| B-1 to B-8 | Q-M1-9, Q-M3-3 to Q-M3-6, Q-M3-8, Q-M4-9; rule mode through the launcher (B-4 to B-6): Q-M4-25 |
| H-1 to H-20 | Q-M1-3, Q-M4-13, Q-M4-14, Q-M4-16, Q-M4-24 |
| F-1 to F-13a | Q-M1-3 to Q-M1-5, Q-M4-5 |
| F-14 to F-22 | Q-M4-4 |
| F-23 to F-24b | Q-M4-5, Q-M4-12 |
| F-25 to F-30 | Q-M4-3, Q-M4-7 |
| S-1 to S-11 | Q-MC-1 (declared complete in `api.ts`); fixture rules that read every field and helper, asserted in Q-M4-13, including `effect` on each entry of `state.decisions` (S-9; first in Q-M1-3); the 200-entry caps and `command` and `task` attribution in Q-M4-14 |
| R-1 to R-4, R-9 to R-16e | Q-M1-4 to Q-M1-7, Q-M6-2, Q-M6-4 |
| R-5 to R-8b, R-12 | Q-M4-2 |
| R-13, R-13a, R-17 to R-25 | Q-M4-1, Q-M4-9, Q-M4-18 |
| BR-1 to BR-19 | Each rule's test; Q-M4-15 |
| T-1 to T-5 | Q-M4-14 |
| TP-1 to TP-10 | Q-M2-1 to Q-M2-4, Q-M4-18 |
| C-1 to C-12 | Q-M4-19, Q-M4-17, Q-M4-24 |
| E-1 to E-17 | Q-MC-1, Q-M6-1 to Q-M6-9; E-15b: Q-M7-3; `--workspace`, the read-only tree and uncommitted-only step 3 (E-6): Q-M6-1, Q-M6-2; the `kernel.lock` format (E-7): Q-MC-1, Q-M6-6; `--dry-run` (E-15): Q-M6-5; the launcher section (E-15, B-5): Q-MC-1, Q-M3-5, Q-M4-25; the comparison-rulebook freeze (E-17): Q-M6-9 |
| N-1 | Q-M4-20 |
| N-2 | Q-M1-3, Q-M0-5 |
| N-3 | Q-M4-21, Q-M6-5 |
| N-4 | Q-M4-17 |
| N-5 | Q-M4-1 |
| N-6 | Q-M4-18, Q-M6-8 |
| N-8 | Q-M5-1, Q-M5-5 |

## 7. Negative cases for `check.sh` (Q-M6-2)

Fixtures are version folders unless marked "tree", which need a temporary copy of the repository. A rule that
must misbehave does so only under a non-default value that the fixture's rulebook sets, so it reaches the step
under test.

| Case | Fails at step | Code |
|---|---|---|
| `manifest.json` does not parse | 1 manifest | `manifest_invalid` |
| Unsupported `api_version` | 1 | `api_version` |
| Parent folder does not exist, or `parent_sha256` does not match | 1 | `parent` |
| A non-root version with `parent: null` | 1 | `parent` |
| `kernel_sha256` in the manifest is not the locked hash | 1 | `kernel_hash` |
| (tree) A file under `kernel/` or `prompts/` changed | 2 kernel hash | `kernel_changed`, with the first differing path |
| (tree) Kernel file and `kernel.lock` changed together in one commit | 2 | `kernel_changed` |
| `limits` differ from the parent | 3 frozen content | `frozen_changed`, key `limits` |
| `norms` differ | 3 | `frozen_changed`, key `norms` |
| A file under `playbook/` differs | 3 | `frozen_changed`, with the path |
| A file under `team/` differs | 3 | `frozen_changed`, with the path |
| (tree) A file outside the version folder has an uncommitted change (modified, staged or untracked), other than the paths step 3 ignores (other version folders, `evolver/hook-requests/`, `evolver/guides/`, `evolver/reference/`, the Evolver team's files, the git-ignored folders). The same change once committed does not fail step 3 (Q-M6-1) | 3 | `outside_change` |
| (exported copy, `--workspace`) A file under `kernel/` or `prompts/` differs from the locked content; there is no git history to diff | 2 | `kernel_changed`, with the path |
| (exported copy, `--workspace`) `check.sh` or a file under `evolver/contracts/` differs from the locked content | 2 | `kernel_changed`, with the path |
| (tree) A hash-locked path changed in a commit after the lock (committed, so not step 3's concern) | 2 | `kernel_changed`, with the first differing path |
| `--workspace` without `--out`, or with `--real-smoke` | none: exit 2 | usage error |
| (tree) `kernel.lock` is missing or not in the frozen format; `$TMPDIR` is not writable | none: exit 2 | environment error naming the file or folder |
| (tree) `evolver/new_version.sh`, `evolver/lock_kernel.sh` or `evolver/generate.sh` changed after the lock (hash-locked, so a step 2 failure) | 2 | `kernel_changed`, with the first differing path |
| (tree) `evolver/check.sh` or a file under `evolver/contracts/` changed after the lock | 2 | `kernel_changed`, with the first differing path |
| Rule file name is not `<key>.ts` | 4 static | `file_name` |
| A value import | 4 | `import` |
| Default export is not the last statement | 4 | `export` |
| Use of `Date`, `Math.random`, `process`, `require`, `fetch`, `eval`, `Function`, a timer, or dynamic import (one fixture each) | 4 | `forbidden_identifier`, with the identifier |
| An `enum` declaration (not strippable) | 4 | `syntax` |
| No sibling test file | 4 | `no_test` |
| A rule file differs from the parent with no `changes` entry | 4 | `unlisted_change` |
| TypeScript error | 5 type check | `type_error`, file and line |
| Rulebook missing a registered key | 6 rulebook | `missing_key` |
| Value outside the schema | 6 | `bad_value` |
| A `describe` sentence over the cap | 6 | `text_cap` |
| A rule test fails | 7 rule tests | `test_failed`, with the test name |
| A rule test hangs | 7 | `step_timeout` |
| An added rule refuses under its default | 8 default check | `default_not_noop`, key and hook |
| A changed built-in rule alters behaviour under the parent's rulebook | 9 base equivalence | `not_equivalent`, first differing event |
| A rule throws during the smoke trial | 10 smoke | `rule_error`, key |
| A rule loops during the smoke trial | 10 | `rule_error`, code `timeout` |
| A rule's notifications are dropped by the caps during smoke | 10 | `notifications_dropped` |
| The smoke trial is still running at the wall clock | 10 | `smoke_no_end` |

## 8. Manual viewer checklist (Q-M5-7)

Run the viewer over one schema 2 scripted job, one schema 2 real job and three legacy jobs.

1. The run list shows the version name for schema 2 runs and the rulebook name for legacy runs.
2. A schema 2 trial shows the plan: every task with state, owner, collaborators, dependencies and thread.
3. Each thread shows its type; the general thread is present.
4. A refusal row names the rule, the value and the agent; a deferral shows the request and its outcome.
5. Each member shows its role card, state and the tasks it worked on; clicking a member shows its session.
6. A trial with a rule error shows the invalid banner.
7. Team analysis and Insights work across a mix of legacy and schema 2 runs without an error.
8. Each legacy trial looks as it did before (compare with a screenshot taken at tag `pre-phase1`).
9. New run: the version selector lists the folders under `decorum/versions/`; a scripted run starts and appears.

## 9. Reporting

Each milestone's pull request states: the test ids run, the counts from `test_all.sh`, the golden comparison
result, and any edits to existing test files with the rule that allowed them. MC adds the signed contract tag.
M6b starts `baseline-results.md` with the frozen hashes; M7 completes it and adds the signed acceptance table.
When the fallback was taken, the M6b and M7 pull requests say so and name the Evolver step that slipped.
