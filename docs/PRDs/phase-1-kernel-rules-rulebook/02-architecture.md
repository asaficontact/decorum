# 02 — Architecture

Status: draft for implementation · Phase 1.
Read after `01-prd.md`. Requirement ids here start with `K-` (kernel), `P-` (plan and tasks), `V-` (version
folder), `TR-` (trace) and `B-` (bench integration). "Today" refers to the code at git tag `pre-phase1`
(commit `9a3e22d`), under `base_forum/runtime/src`.

---

## 1. Repository layout after phase 1

```
decorum/                         new top-level folder
  kernel/                        FIXED. Read-only to the Evolver.
    package.json, package-lock.json, tsconfig.json
    src/
      main.ts                    CLI: run, rulebook check, rulebook complete, hash
      trial.ts                   trial driver (today ForumRuntime.run)
      agents.ts                  pi session creation, agent handles, usage accounting
      manager_loop.ts            the manager's wake loop (today authorityLoop)
      member_loop.ts             the member lifecycle (today workerLoop, revive)
      delivery.ts                inbox, steer, wait, wake (today deliver, reclaimSteers, wait)
      forum.ts                   thread and post store
      plan.ts                    plan, task and team store                          (new, M4)
      requests.ts                pending approval requests                          (new, M4)
      hooks.ts                   hook bus: build event, resolve scope, run handlers, resolve effects
      sandbox.ts                 rule loading and the vm sandbox
      registry.ts                rule and option registry; rulebook parse, validate, complete
      options.ts                 kernel options (workspace, team.spawn, member.idle_turns, request.timeout_sec, auto_open, auto_join)
      state.ts                   state view builder and helper prelude
      limits.ts                  dollars and wall clock (today checkBudget, the wall timer, stop)
      tools/shared.ts, manager.ts, member.ts
      prompts.ts                 Nunjucks environment and render functions
      trace.ts                   forum.jsonl writer and summary.json builder
      workspace.ts               git plumbing (unchanged)
      models.ts, faux.ts
      api.ts                     types exported to rule authors; API_VERSION
      testing.ts                 rule-test harness for rule authors
      constants.ts               every kernel constant, in one file (section 9)
      modes/single.ts, modes/evomas.ts, modes/legacy_trace.ts   comparison conditions, behaviour frozen
    test/                        kernel tests and fixtures
  prompts/                       FIXED templates (.md.j2)
  versions/
    v000-base/                   the base version; later versions are siblings
      rulebook.yaml
      rules/<key>.ts, rules/<key>.test.ts
      playbook/manager.md, member.md, examples/      frozen in phase 1
      team/<card>.md                                   frozen in phase 1
      manifest.json
  evolver/
    README.md, guides/, reference/, hook-requests/, contracts/,
    check.sh, new_version.sh, lock_kernel.sh, generate.sh, kernel.lock     (phase 1 team)
    evaluate.sh, collect.py                                                (Evolver team)
    loop/      evolve.py archive.py backend.py workspace.py proposer.py gates.py select.py
               digest.py finalists.py leak.py make_splits.py render_session.py hook_effects.json
               proposer_prompt.md config.yaml fake/ tests/   (Evolver team; Python 3.11+, pyyaml, pytest)
    splits/, runs/, results/                                               (git-ignored)
base_forum/                      stays where it is: adapters, launcher, datasets, viewer, analysis, jobs
  pier_adapter/, scripts/, viewer/, tasks/, jobs/
  runtime/                       REMOVED in M1 (moved to decorum/kernel with git mv)
  rulebooks/                     REMOVED in M3 (base-0 becomes a version folder)
docs/PRDs/phase-1-kernel-rules-rulebook/
docs/PRDs/phase-2-evolver/, docs/PRDs/parallel-work-plan.md       the Evolver's documents
```

Ownership under `evolver/` is recorded in CODEOWNERS (created in milestone MC, WC.7):

| Path | Owner | Holds |
|---|---|---|
| `contracts/` | Both teams; changes only by the MC procedure (`05-implementation-plan.md`) | `cli.md`, `layouts.md`, `hook-status.md`, `hook-effects.json` (the effects each hook accepts; the Evolver's `loop/hook_effects.json` is generated from it and checked against it), `manifest.schema.json`, `check-result.schema.json`, `results.schema.json`, `fixtures/` (`trial-decisions/`, `trial-rule-error/`, `results-complete.json`, `results-incomplete.json`, `check-result.json`, `v900-fixture/`, `faux-rewards.example.json`, a fixture `kernel.lock`), `CHANGELOG.md` |
| `README.md`, `guides/`, `reference/`, `hook-requests/`, `check.sh`, `new_version.sh`, `lock_kernel.sh`, `generate.sh`, `kernel.lock` | Phase 1 team | The Evolver interface of `07-evolver-interface.md` |
| `evaluate.sh`, `collect.py` | Evolver team | The evaluation command and its collector (E-15, E-16) |
| `loop/` | Evolver team | The search loop; specified in `../phase-2-evolver/` |
| `splits/` | Evolver team; git-ignored | The EVOLVE, VALIDATION and TEST splits (E-15b) |
| `runs/`, `results/` | Git-ignored | Evolver runs and archive; gate and evaluation output |

Candidate version folders under `versions/` are not committed while a run is in progress. Promotion is
manual and happens after the rounds: a person runs `evolve.py promote <cNNN>`, which commits that version's
folder on branch `evolver/main`, in the checkout of that branch; it reaches `main` by pull request after the
run. Nothing is promoted automatically. On that branch the host may also add files under
`evolver/hook-requests/`. Neither kind of commit touches a hash-locked path, so neither fails the gate
(E-6 steps 2 and 3).

What the kernel lock covers under `decorum/` (gate step 2, E-6):

| Path | Hash-locked | Notes |
|---|---|---|
| `kernel/`, `prompts/` | Yes | `prompts/` is also covered by the kernel hash (V-3) |
| `evolver/contracts/`, `evolver/check.sh`, `evolver/new_version.sh` | Yes | |
| `evolver/lock_kernel.sh`, `evolver/generate.sh` | Yes | The `kernel.lock` tooling. `generate.sh` is P1; when kept it is committed before the lock |
| `evolver/guides/`, `evolver/reference/` | No | May be fixed in M6b without a relock. The Evolver records the guides' git commit in each run's `state.json` (`guides_commit`) |
| `evolver/hook-requests/` | No | Filed by the Evolver's host or by a person. The proposer writes a request to its output folder and never writes here (E-11) |

Decision: `base_forum/` is not renamed to `bench/` in phase 1. Job folders, the Prime image cache, the `.env`
file, saved setups and recovery records hold absolute paths under it; moving it buys nothing for the experiment.

---

## 2. Kernel: responsibilities and where today's code goes

| Kernel module | Responsibility | Comes from (today) |
|---|---|---|
| `trial.ts` | Start-up, mode dispatch, end-of-trial git handling, summary | `ForumRuntime.run`, constructor |
| `agents.ts` | Create pi sessions with the `decorum-kernel` extension; usage and compaction accounting | `createAgent` |
| `manager_loop.ts` | Prompt, wait for mail, wake, `trial.end` | `authorityLoop`, `untilAuthorityHasMail` |
| `member_loop.ts` | Brief, turn, idle, resume, stall | `workerLoop`, `revive`, `onWorkerIdle` |
| `delivery.ts` | Inbox, steer, steer reclaim, `wait`, routing execution | `route`, `deliver`, `reclaimSteers`, `wait`, `drain` |
| `forum.ts` | Threads, posts, participants | `forum.ts` |
| `hooks.ts`, `sandbox.ts`, `registry.ts`, `state.ts` | The rule machinery | `enforce.ts`, `rulebook.ts` and their call sites |
| `limits.ts` | Dollar and wall-clock stop, `stop`, `stopAll` | `checkBudget` and its three call sites, `stop`, `stopAll` |
| `tools/*` | pi tool definitions; each raises its hook through `hooks.ts` | `tools.ts`, `ForumHost` methods |
| `prompts.ts` | Render templates | `prompts.ts` |
| `trace.ts` | `forum.jsonl`, `summary.json`, `runtime.log` | `Forum.emit`, `summary`, `log` |
| `modes/evomas.ts` | Vote and peer review | `evomas.ts`, `layeredTrial` and helpers |

Requirements:

- **K-1** The kernel raises the 20 hooks of `03-rules-and-rulebook.md` at the points listed there and applies
  effects exactly as specified there. No rule decision is made anywhere else in the kernel.
- **K-2** The kernel contains no import from `versions/`. It receives a version folder path at start-up
  (`--version-dir`) and loads `rulebook.yaml`, `rules/`, `playbook/`, `team/` and `manifest.json` from it.
- **K-3** Trial limits are enforced by `limits.ts` directly, not by rule files: before every tool call, after
  every model response and compaction, and by the wall timer. A limit stop returns `terminate` to pi and stops
  every agent, as today. The enforced wall clock is the tighter of the rulebook's and the launcher's
  `--wall-clock-sec`.
- **K-4** The behaviours in section 8 ("invariants to preserve") hold after every milestone.
- **K-5** Every kernel constant lives in `constants.ts` and appears in section 9. A constant that shapes agent
  behaviour is recorded in `summary.json` under `kernel.constants`.
- **K-6** `single`, `vote` and `peer-review` modes keep their behaviour, their prompts and their trace format.
  They share `agents.ts`, `limits.ts`, `workspace.ts`, `trace.ts` and the rulebook accessor with forum mode and
  nothing else. They do
  not load rule files or raise hooks. One additive exception: from M4 their `summary.json` carries the
  validity fields of TR-7, so one collector can class every trial.
- **K-7** In forum mode, from milestone M4, the kernel refuses pi's `read`, `grep`, `find` and `ls` on paths
  inside the trace directory (`--out`) and pi's own agent directory, and logs a `note`. It does not cover the
  work directory as a whole, because isolated worktrees live under it and a member must read its own. This is a
  kernel invariant, not a rule. `bash` access to those paths is not prevented and is a documented limitation.
- **K-7a Rule modes.** A run setting `--rule-mode` selects how rules act, for ablations that separate
  enforcement from the text rules add to prompts. It is set per rule and may be given more than once:
  `all=enforce` (the default when the flag is absent), `all=describe_only`, and `<rule-key>=describe_only` for
  one rule; the bare values `enforce` and `describe_only` mean `all=enforce` and `all=describe_only`.
  `enforce`: as specified. `describe_only` (P0, the per-rule form included: it is an arm of the Evolver's
  test): for a rule in this mode no handler runs, so the rule refuses, defers, notifies and reroutes nothing;
  the reference guide is unchanged, that rule's `describe` sentence included. Under `all=describe_only` every
  action is allowed. A rule key the version does not have is a configuration error. The mode switches a
  rule's handlers, not a value: a kernel option or a rulebook value cannot be made describe-only. The
  Evolver's test applies `describe_only` only to the rules an evolved version added or changed relative to
  the base, so the comparison isolates enforcement of the evolved change. `silent` (P2, `all=silent`):
  handlers run, the
  reference guide lists keys and values without `describe` sentences, and a refusal carries only the rule key.
  The mode is recorded in `summary.json` (`rule_mode`, `rule_modes`; TR-5) and the job config. These exist in
  phase 1 because the kernel is closed to change afterwards.
- **K-8** Exit codes are unchanged: 0 the trial ran, 2 a configuration error (named), 1 a crash. A bad version
  folder, rulebook, rule file or manifest is a configuration error.

---

## 3. Data model

### 3.1 Agents

| Kind | Name | Role string | Notes |
|---|---|---|---|
| Manager | `manager` | `manager` | One per trial. Owns every auto-opened thread. |
| Member | chosen in the plan, `[a-z][a-z0-9-]{0,23}`, not `manager`; default `m1`, `m2`, ... | `member` | One pi session for the whole trial. |

Until milestone M4 the names stay `authority` and `worker`, so that the existing tests pass unchanged through
M3. The rename happens once, in M4, together with the tool, prompt and trace changes (decision D-5 in the
PRD). Single, vote and peer-review trials keep today's names (`authority`, `aggregator`, `worker1`...) for good.

Member states: `unspawned` → `working` ⇄ `waiting` ⇄ `idle` → `stopped`. A member with a task in progress is
live (`working` or `waiting`) and counts against `team.max_live`; an `idle` member does not.

### 3.2 Plan, tasks and team (M4)

- **P-1** A plan is `{ revision, tasks[], team[] }`. `revision` starts at 1 and increases on every accepted
  amendment.
- **P-2** A task is `{ id, title, goal, instructions, labels[], owner, collaborators[], depends_on[], files[],
  thread, state, created_by, created_at, started_at, closed_at, closed_by, summary, evidence, reopened }`. Ids
  are `K1`, `K2`, ... in creation order (threads are `T`, posts `P`, requests `R`). A task has at most one
  owner. The owner is briefed, is subject to the task's rules and closes it. Collaborators are joined to the
  task's thread and receive its messages; nothing else is asked of them. `labels` are free strings for rules to
  read (for example `review`).
- **P-3** A team entry is `{ name, role_card, persona }`. `role_card` names a file in the version's `team/`
  folder or is null; `persona` overrides or replaces the card's persona.
- **P-4** Structural validity is the kernel's job and is checked before any hook: unique member names, every
  dependency exists, the dependency graph has no cycle, every owner and collaborator is a team entry, every
  `files` entry is a repository-relative glob, every named thread type exists. A structurally invalid plan is a
  tool error (no decision is logged), with the first problem named.
- **P-4a** `submit_plan` is atomic. The kernel raises `plan.submit`, then probes (F-13a) `thread.create` for
  every thread and `task.assign` for every task with an owner. If anything refuses, nothing is created and the
  tool error lists every refusal with its rule. Only then are the plan, threads and assignments created and
  logged.
- **P-5** A plan with one task and one member is valid.
- **P-6** Task transitions. Anything not in this table is a tool error.

  | From | To | Trigger | Who | Who is told |
  |---|---|---|---|---|
  | `pending` | `in_progress` | `task.start` allowed (kernel, when the owner is free) | kernel | owner (the brief) |
  | `in_progress` | `closed` | `close_task` allowed | owner or manager | manager; thread participants per routing |
  | `in_progress` | `close_pending` | `close_task` deferred | owner | manager (the request) |
  | `close_pending` | `closed` | request approved | manager | owner |
  | `close_pending` | `in_progress` | request rejected, expired or approved-then-refused | kernel | owner, with the reason |
  | `in_progress` | `stalled` | `member.idle_turns` reached | kernel | manager |
  | `closed`, `stalled` | `pending` | `reopen_task` | manager | owner and collaborators; owners of tasks that depend on it |
  | `pending`, `stalled` | `pending` (new owner) | `assign_task` | manager | old and new owner |
  | `pending` with no owner | `pending` (owner) | `claim_task` allowed | member | manager |
  | `stalled` | `closed` | `close_task` | manager | owner |
  | `in_progress` | `pending` (new owner) | `assign_task` | manager | old owner is told to stop work on it and becomes free; new owner |
  | `pending`, `in_progress`, `stalled` | `cancelled` | `amend_plan` cancel | manager | owner and collaborators; an owner mid-task is told to stop and becomes free |

  Reopening a closed task does not stop tasks that depend on it and have already started; their owners are
  told. A cancelled dependency counts as satisfied; a stalled one as open.
- **P-7** A member owns at most one `in_progress` or `close_pending` task. Its other owned tasks wait in
  `pending` and start in assignment order.
- **P-8** When a task closes the kernel, in this order: logs `task_closed`; routes it; re-evaluates `task.start`
  for every pending task that has an owner; then gives the closing member its next startable task or marks it
  idle.
- **P-9** Under `workspace: isolated`, when a member starts a task after its first, the kernel merges the
  checkout's `HEAD` into the member's branch first; a conflict is reported to the member in its brief.
  (Priority P2: the base uses `shared`.)

### 3.3 Threads

A thread is `{ id, type, title, goal, owner, participants[], tasks[], status, opened_at, closed_at,
closing_summary }`. `type` is a thread type name from the rulebook and never changes. `tasks` links the thread to
zero or more tasks; a task has at most one thread. The owner of a thread is its creator, except auto-opened
threads, which the manager owns.

### 3.4 Requests

See `03-rules-and-rulebook.md` section 3.3. Stored in `requests.ts`; states `pending`, `approved`, `rejected`,
`approved_then_refused`, `expired`.

---

## 4. The hook bus

One function does all rule consultation:

```
raise(hookName, fields) -> Outcome
  1. build event   = common fields + fields; resolve event.thread for thread-less hooks (R-6)
  2. build state   = state view at this moment
  3. for each active rule with a handler for hookName, in rule-key order:
        value  = resolve scope (R-5..R-7)
        effect = sandbox.call(rule, hookName, event, state, value)   // timeout, catch
  4. resolve: refuse > defer > allow; collect notify and route (F-6..F-11)
  5. log every non-allow decision and every rule error
  6. return outcome
```

- **K-9** Steps 1 to 6 and the caller's state mutation happen synchronously, with no `await` between them
  (F-12a).
- **K-10** Asynchronous kernel actions that change membership (spawning a session, creating a worktree) run
  through one FIFO action queue, the generalisation of today's `assignLock`. `stopAll` awaits it.
- **K-11** `raise` is the only way kernel code consults rules. A lint test fails if any kernel module other than
  `hooks.ts` imports `sandbox.ts`.
- **K-12** In milestones M1 to M3 the rule keys and the YAML format are today's (`visibility`, `posting`,
  `closing`, `authority`, `workspace`, `budget.*`). M4 introduces the new schema and key names; the mapping is
  in the implementation plan under M4. `api.ts` is frozen complete in MC (all 20 hooks, the full state view);
  M1 to M3 implement a subset of it, and the hooks not yet raised are listed in `contracts/hook-status.md` as
  "declared, raised from M4". The Evolver runs only against M4 or later.

---

## 5. Version folders

- **V-1** A version folder contains exactly: `rulebook.yaml`, `rules/`, `playbook/`, `team/`, `manifest.json`.
  Unknown top-level entries are a configuration error. (So the Evolver's proposer writes `proposal.md`,
  `check_plan.json` and any hook request to an output folder outside the version folder.) This entry list, the manifest schema
  (`manifest.schema.json`) and the rulebook schema are frozen in milestone MC (WC.3).
- **V-2** `manifest.json`:

  ```json
  {
    "name": "v000-base",
    "parent": null,
    "parent_sha256": null,
    "created_at": "2026-12-..T..Z",
    "api_version": 1,
    "kernel_sha256": "<hash the version was checked against>",
    "summary": "Base version: manager-led forum with plan, general and work threads.",
    "changes": [],
    "scores": []
  }
  ```

  `parent` is null only for the root version `v000-base`. `changes` is a list of
  `{ component: "rule" | "rulebook" | "thread_type", key, what, why }`. `scores` is appended by
  `evaluate.sh` (schema in `07-evolver-interface.md`) and ignored by the kernel (not written under
  `--no-manifest-write`; the Evolver keeps scores in its archive).
- **V-3** `node kernel/src/main.ts hash kernel` prints the SHA-256 over the sorted relative paths and bytes of
  `kernel/src/**`, `kernel/package.json`, `kernel/package-lock.json` and `prompts/**`. `hash version <dir>` does
  the same over `rulebook.yaml`, `rules/`, `playbook/` and `team/`; `manifest.json` is not hashed, so two
  candidates with the same content have the same hash. Line endings and Unicode normalisation of file names are
  normalised before hashing. Both hashes are written to `summary.json` and to the job's `config.json` (local and
  Prime). `hash tree <path>` hashes one file or one folder the same way (every file under it except
  `node_modules/`); `lock_kernel.sh` and gate step 2 use it for the hash-locked paths (E-6, E-7).
  Output, frozen in MC (`contracts/cli.md`, WC.4): each `hash` command prints exactly one line to standard
  output, 64 lowercase hexadecimal characters and a newline, and exits 0; a missing path exits 2 with the
  reason on standard error. None of them reads git or writes a file.
- **V-4** The kernel refuses a version whose `api_version` it does not support. It warns, and does not refuse,
  when `kernel_sha256` differs from the running kernel (the check gate is what enforces equality).
- **V-5** `playbook/` holds `manager.md` and `member.md` (strategy text included verbatim in the system prompts)
  and an `examples/` folder (not loaded into prompts in phase 1). `team/` holds role cards (see
  `04-tools-prompts-and-content.md`).

---

## 6. Trace

### 6.1 Format versions

The schema 2 formats below are frozen in milestone MC as `kernel/test/trace.schema.json` (WC.1), before the
kernel writes them; M4 implements them.

- **TR-1** Forum-mode trials write trace schema 2 from milestone M4. The first line of `forum.jsonl` is
  `{ "seq": 1, "kind": "trial_started", "schema": 2, "mode", "version": { "name", "sha256" },
  "kernel": { "version", "sha256", "api_version" }, "rulebook": <resolved rulebook> }`.
- **TR-2** `single`, `vote` and `peer-review` trials keep writing schema 1 (no header line, today's kinds).
  Their `summary.json` gains only the validity fields of TR-7.
- **TR-3** Readers detect the schema from the first event's `schema` field, falling back to schema 1 when it is
  absent. `summary.json` carries `schema_version` (2) for forum mode.

### 6.2 Schema 2 event kinds

Every event has `seq`, `at`, `kind`. Events about an action carry `actor`, and `task`, `thread` and
`thread_type` where they apply.

| Kind | Payload | Replaces (schema 1) |
|---|---|---|
| `trial_started` | see TR-1 | none |
| `plan_submitted` | `plan` | none |
| `plan_amended` | `revision`, `change` | none |
| `thread_opened`, `thread_closed` | `thread` (with `type`, `tasks`) | same names |
| `thread_joined` | `thread`, `member`, `cause` | implicit |
| `post` | `post` | same |
| `task_assigned` | `task`, `assignee`, `previous_owner`, `claim` | `assigned` |
| `member_spawned` | `member`, `role_card`, `cwd`, `branch`, `spawned_by` (tool call id) | `assigned` |
| `task_started` | `task`, `member` | `assigned` |
| `task_closed` | `task`, `by`, `summary`, `evidence` | `finished` (status finished) |
| `task_stalled` | `task`, `member`, `last_text` | `finished` (status stopped) |
| `task_reopened`, `task_cancelled` | `task`, `by`, `reason` | none (reopen was silent) |
| `decision` | `rule`, `value`, `hook`, `effect` (`refuse`, `defer`), `member`, `reason`, `text_chars`, `tool`, `tool_call_id`, `request`, `also_refused[]`, `also_deferred[]` (rule keys; TR-5) | `refusal` |
| `notification` | `rule`, `value`, `hook`, `effect: "notify"`, `member`, `reason` (equal to `text`), `recipients`, `text`, `text_chars`, `queued` (bool), `dropped` (bool) | none |
| `routing` | `message_seq`, `rule`, `value`, `hook`, `effect: "route"`, `member`, `deliver`, `queue` (logged only when a rule changed the default) | none |
| `quiescent` | `waiting[]` | none |
| `request_opened`, `request_closed` | `request`, `state`, `note` | none |
| `rule_error` | `rule`, `hook`, `code`, `message` | none |
| `limit_stop` | `limit`, `reason` | `refusal` with rule `budget.*` |
| `note` | `agent`, `text` | same |

- **TR-4** Tool errors that are not rule decisions (closed thread, bad name, structural plan errors) are logged
  as `note` with `agent` and the error, so a trace shows them. Today they leave no row.
- **TR-4a** `decision`, `notification` and `routing` are the rule-decision events. Each carries `rule`,
  `value`, `hook`, `effect`, `task`, `thread`, `thread_type`, `member` (the agent whose action was judged; null
  for a kernel actor) and `reason`. Allows are not logged; they are counted (TR-5).
  **Rule-decision logging.** Every refuse, defer, notify and route decision is one event in `forum.jsonl` (rule,
  hook, effect, task, thread, member, reason). Allow decisions are counted (evaluations and allows per rule and
  hook in `summary.json`) but not logged one by one. Rule errors are logged as events. This is what "the kernel
  logs every rule decision" means in all documents.
- **TR-5** `summary.json` schema 2 adds:
  - identity: `schema_version`, `valid`, `validity`, `infra_reason` (below), `rule_mode` (`enforce`,
    `describe_only`, or `per_rule`
    when only some rules are in `describe_only`), `rule_modes` (a map from rule key to `describe_only` for
    every rule not enforced; empty under `enforce`; a map in every file that carries it, never a list), `version { name, parent, sha256 }`,
    `kernel { version, sha256, api_version, constants }`, `rulebook` (resolved), `rulebook_overrides`;
  - work: `plan { revision, tasks[] }`, `members[]` (name, role_card, state, tasks, `spawned_by`, usage, session
    file, `system_prompt_sha256`, `rule_text_chars`), `peak_live_members`;
  - rules: `rules { <key>: { enforcement, chars, max_handler_ms, errors, probe_evaluations, by_hook: { <hook>:
    { evaluations, allow, refuse, defer, notify, route, errors } } } }`, `rule_errors` (trial total). Counts
    cover real raises only; probes (F-13a) are counted in `probe_evaluations`. `allow` is the number of
    evaluations whose handler returned none of refuse, defer, route. The counts are per handler return, not
    per event. When two rules refuse one action, one `decision` event is logged (F-7): it names the first
    rule and lists the other in `also_refused`, and the `refuse` count of each of the two rules rises by
    one. A `defer` that lost to a refusal, or to a deferring rule earlier in key order, is listed in
    `also_deferred` and counted the same way. A `defer` ignored on the re-raise after an approval (F-19) is
    not counted. `notify` counts the notify effects returned, one `notification` event each, dropped ones
    included. Then `notifications_dropped`,
    `requests { opened, approved, rejected, expired, approved_then_refused }`;
  - edits: `edits { by_tool: { write, edit, bash } }` (shell edits counted when detection is on);
  - renames: `models.authority*` to `models.manager*`, `models.worker*` to `models.member*`, `authority_wakes`
    to `manager_wakes`; `end_reason` values become `manager_done`, `manager_wake_limit`,
    `limits.usd_per_trial`, `limits.wall_clock_sec`, `signal`, `error`.
  `validity` is `valid`; `rule_invalid` when `rule_errors > 0`; or `infra_invalid` when `end_reason` is `error`
  or `signal` or model-call retries were exhausted. `rule_invalid` takes precedence. `valid` is true only for
  `valid`. `infra_reason` is null unless `validity` is `infra_invalid`; then the kernel writes
  `kernel_crash` (`end_reason` `error`), `signal` (`end_reason` `signal`) or `model_api` (model-call retries
  exhausted). The collector copies these three and sets the other reasons itself (E-16). A trial whose kernel
  wrote no summary is classed `infra_invalid` by the collector (E-16).
  Every count in the summary equals the count obtained by folding `forum.jsonl`, except `evaluations`, `allow`
  and `probe_evaluations`, which have no events; a test asserts this. The fold counts a `decision` event once
  for its `rule` and once more for each rule in `also_refused` (as `refuse`) and in `also_deferred` (as
  `defer`).
- **TR-6** Session files stay at `sessions/<agent name>/`, one pi session per agent. Each agent's folder holds
  exactly one `.jsonl` file. The trial folder layout (`agent/decorum/summary.json`, `forum.jsonl`,
  `sessions/<agent>/`) is frozen in MC (WC.5), with the job folder around it and the places a reward file
  may be (`contracts/layouts.md`).
- **TR-7 Validity in the comparison modes.** From M4 the `summary.json` of a `single`, `vote` or
  `peer-review` trial (schema 1) gains three additive fields: `valid`, `validity` and `infra_reason`,
  computed as in TR-5 from that mode's own `end_reason` and model-call retries. `validity` is `valid` or
  `infra_invalid`, never `rule_invalid`: these modes load no rule file. Nothing else in their summary or
  trace changes (K-6). The collector can therefore class a single-agent arm of the Evolver's test like any
  other trial (E-16).

---

## 7. Bench integration

### 7.1 Launch contract

- **B-1** Kernel CLI: `node kernel/src/main.ts run --version-dir <dir> --instruction-file F --repo DIR --out DIR
  [--mode ...] [--rule-mode all=<mode> | <rule-key>=describe_only]... [--set section.key=value]... [existing flags]`. `--rulebook` is removed in M3;
  `--set` arrives in M4 (until then the existing budget flags are unchanged). The model and thinking flags keep
  today's names (`--authority-model`, `--worker-model`, ...) and gain aliases `--manager-model`,
  `--member-model`, `--manager-thinking`, `--member-thinking` in M4.
- **B-2** Pier adapter (`decorum_pier/agent.py`): from M1 the upload is recursive and includes
  non-TypeScript files, because M1 already creates subfolders (`src/tools/`, `src/modes/`, the rule files). From
  M3 the kwarg `version` (a name under `decorum/versions/` or a
  directory path) replaces `rulebook`. The adapter locates the tree from `DECORUM_ROOT` (default: the repository
  root found from its own path). It uploads, recursively and including non-TypeScript files:
  `decorum/kernel/src`, `decorum/kernel/package.json`, `decorum/prompts`, and the version folder, to
  `/installed-agent/decorum/{kernel,prompts,version}`. It validates with
  `node kernel/src/main.ts rulebook check --version-dir /installed-agent/decorum/version` (a minimal form of
  this command ships in M1; the full schema check in M4).
  Today's upload is a flat `runtime/src/*.ts` glob, which would silently drop `rules/`, templates and YAML.
- **B-3** The install fingerprint is still `package.json` plus the lockfile. Adding Nunjucks changes it, so every
  task image rebuilds once, locally and in the Prime image cache. Plan the first run after M2 accordingly.
- **B-4** Prime runner (`run_prime.py`): `create_plan` snapshots `kernel/` (src, package files), `prompts/` and
  the version folder into `<job>/.runtime/{kernel,prompts,version}`; records `kernel_sha256` and
  `version_sha256` beside the existing combined `runtime_sha256`; the coordinator verifies and uploads the same
  tree. From M4 it takes the rule mode and passes it to the kernel, as the local launcher does (B-5, W4.24);
  `evaluate.sh --backend prime` launches through this script. The log sync whitelist (`.json`, `.jsonl`, `.txt`, `.log`) already covers every trace file; the kernel
  MUST NOT write trace files with other extensions.
- **B-5** `run_baseline.sh`: `VERSION` (default `v000-base0` until M4, then `v000-base`) replaces `RULEBOOK`, feeds the default job name and
  the adapter kwarg. `MIN_WORKERS`, `MAX_WORKERS`, `MAX_LIVE_WORKERS` and `BUDGET_USD` are passed as before; from
  M4 the adapter turns them into `--set` overrides. From M3 it also accepts an explicit list of task ids and a
  task concurrency, which `evaluate.sh --tasks` and `--concurrency`
  pass through. From M4 it accepts the rule mode (one or more `all=<mode>` or `<rule-key>=describe_only`
  entries) and passes it through the adapter to the kernel's `--rule-mode` (W4.24); before that the rule
  mode never reached the launcher. The launcher contract is a section of `contracts/cli.md`, frozen in MC
  (WC.4). It fixes the setting names and behaviour of exactly six things for `run_baseline.sh`, the adapter
  and `run_prime.py`: the version; the task list; the task concurrency; the rule mode; the dry run
  (`DRY_RUN=1` prints the command and launches nothing); and the job folder (where a job is written, how its
  path is chosen and how the caller learns it). `evaluate.sh` depends on nothing else in the launcher beyond the
  entry points and Prime resume of `contracts/cli.md` section 7.4 and the job and trial records of
  `contracts/layouts.md`. The
  Evolver team requests changes to the launcher, `datasets.py` and the adapter; it does not
  edit them.
- **B-6** Job `config.json` (local and Prime) records `version`, `version_sha256`, `kernel_sha256`, `rule_mode`
  and `rule_modes`,
  any overrides, and the run environment: backend, task concurrency, host architecture, pi package version,
  task image digest, model ids with thinking levels, and the date. `summary.json` records model-call retry
  counts.
- **B-7** Jobs created before M3 cannot be retried or resumed with the new kernel. `retry_failed.py` and
  `run_prime.py --resume` detect a job whose config has `rulebook` and no `version` and stop with a message
  naming the git tag `pre-phase1`.
- **B-8** Environment variable names, adapter kwarg names for models and thinking, saved-setup keys and the
  viewer's API body keep the word `authority`. They are launch plumbing, not part of the agents' world, and
  renaming them would break saved setups and recorded job configs.

### 7.2 Readers of trace data

| Reader | Phase 1 requirement | Priority |
|---|---|---|
| Viewer backend and frontend | Read schema 1 and 2. Schema 2 adds: a plan and task panel, thread type on each thread, decisions with rule key, requests, rule errors, member role cards, "valid" flag with its `validity` class. "Sent back" counts `task_reopened`. New-run sheet gains a version selector; the hard-coded `base-0` goes. | P0 |
| `watch.py`, `summarize.py` | Read both schemas. | P0 |
| `atif.py` and the adapter's `_context_metadata` | Schema 2: the manager is the root; each member is an embedded subagent linked through `members[].spawned_by`, replacing the regex over `assign_workers` result text. Built in M4, because the adapter reads the summary of every trial. | P0 |
| `retry_failed.py` | B-7 only. | P0 |
| `analyze_job.py`, `compare_jobs.py` | Read schema 2 for forum jobs (roles, kinds, rule ids, model keys). | P1 |
| `analyze_mixed_run.py`, `export_outcomes.py` | Out of scope. Each stops with a clear message on a schema 2 job. | P2 (guard only) |

---

## 8. Invariants to preserve

Invariants 1 (reclaim), 3 and 6 have no test today; M0 writes them before anything moves. Invariant 9 is new
behaviour and gets its first test in M4. The others are covered by existing tests. Every one must keep passing, or its direct successor after M4.

1. **Steering.** A message for an agent that is mid-turn is steered into its session; a steer left in pi's queue
   when the run ends is reclaimed into the inbox, in order (`reclaimSteers`).
2. **Wake rules.** An idle manager is woken by any delivery. A member that has closed its task is woken by a
   delivered message subject to `member.resume`; a refused resume keeps the message and is retried when a slot
   frees.
3. **No lost wake.** A message that arrives after a member closed its task but before its loop ended is not
   lost (comment at `workerLoop`).
4. **Stop.** `stop` is idempotent, empties pi's queues before aborting, resolves every `wait`, and wakes the
   manager. `stopAll` marks the trial stopped before aborting, awaits the action queue and every loop.
5. **End of trial.** Remove a stale `index.lock`; under commit policy `commit`, commit everything left; under
   `leave`, move `HEAD` back to the base keeping changes; then write the summary.
6. **Accounting.** Compaction counts as a model call with its cost; cost falls back to the model's price table.
7. **Manager wake limit.** A manager that is sent back `MANAGER_WAKES_MAX` times ends the trial with
   `manager_wake_limit`.
8. **Parallel tool calls.** Two spawning calls in one message never exceed the caps and never reuse a name.
9. **Dropped deliveries.** A delivery to an agent whose session is not yet registered is queued for it (today it
   is dropped; with members that exist in the plan before they are spawned this becomes a queue).

---

## 9. Kernel constants

| Constant | Value | Today | Shapes agent behaviour |
|---|---|---|---|
| `MANAGER_WAKES_MAX` | 60 (CLI `--max-authority-wakes`) | `maxAuthorityWakes` | yes |
| `WAIT_MIN_SEC`, `WAIT_MAX_SEC`, `WAIT_DEFAULT_SEC` | 10, 1800, 600 | same | yes |
| `TICK_SEC` | 30 | none | yes |
| `HANDLER_TIMEOUT_MS` | 1,000 | none | no |
| `RULE_LOAD_TIMEOUT_MS` | 2,000 | none | no |
| `NOTIFY_MIN_GAP_SEC`, `NOTIFY_MAX_PER_TRIAL` | 60, 20 (per rule and recipient) | none | yes |
| `RULE_TEXT_MAX_CHARS`, `DESCRIBE_MAX_CHARS`, `TYPE_DESCRIPTION_MAX_CHARS` | 500, 200, 300 | none | yes |
| `STATE_HISTORY_MAX` | 200 | none | no |
| `THREAD_TYPES_MAX` | 8 | none | no |
| `LAUNCH_MARGIN_SEC` | 120 (launcher) | `MARGIN_SEC` | yes |

Two former constants are rulebook kernel options instead, because they are policy: `member.idle_turns` and
`request.timeout_sec`.

Fixed policy that stays in the kernel and must be named in any write-up as the frame all rulebooks share: one
task in progress per member; task closes are routed to the manager; the plan is visible to every agent; only
the manager approves requests; the manager wake limit.

Run settings that are not rules and not constants: `--rule-mode` (per rule, K-7a), `--commit-policy` (set by the benchmark), `--mode`,
models and thinking levels, `--workers` and `--aggregator-reserve` (vote and peer review).
