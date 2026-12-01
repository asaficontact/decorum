# M4 streams: the S0 interfaces

What S0 (`phase1/m4`, "interfaces first") put in place for the parallel streams A to F of milestone M4 (Forum v2).
Every stub is exported, typed, and throws `not implemented (stream X)`; you replace the body and may extend the
signature only through the integrator. The brief (m4-brief.md section 2) sets the file ownership; nobody edits a
file another stream owns. Spec references: 02 = 02-architecture.md, 03 = 03-rules-and-rulebook.md, 04 =
04-tools-prompts-and-content.md.

## Shared, already in place

- **Deps** (`package.json`, lockfile): `nunjucks` 3.2.4, `ajv` 8.20.0, dev `@types/nunjucks` 3.2.6. Nobody
  else touches package.json. Worktrees whose `node_modules` is the shared symlink already see them.
- **`src/constants.ts`** (section "forum v2"): `MANAGER` ("manager"), `LEGACY_AUTHORITY` ("authority"),
  `TICK_SEC` 30, `NOTIFY_MIN_GAP_SEC` 60, `NOTIFY_MAX_PER_TRIAL` 20, `THREAD_TYPES_MAX` 8, `MEMBER_NAME_RE`,
  `RESERVED_MEMBER_NAMES` (manager, all, kernel), `memberDefaultName(n)` (m1, m2, ...), `agentMarker(name, role)`
  and `AGENT_MARKER_RE` (TP-10). New constants go through the integrator.
- **Comparison modes are frozen** (W4.19 part 1): `src/modes/legacy_trace.ts` is a copy of `forum.ts` (classes
  renamed `LegacyForum`, `LegacyEvent`) plus `LegacySummary` and `buildLegacySummary` (a copy of today's
  `buildSummary`). `ForumRuntime.legacy` is a `LegacyForum` in single/vote/peer-review and null in forum mode;
  they write forum.jsonl and summary.json through it. Mode branches: `limits.ts` `stop`/`stopAll`, `agents.ts`
  (`evomas.own_copy` refusal), `trial.ts` (constructor, summary). In comparison modes `rt.forum` is an unused,
  log-less `Forum`. You may now rewrite `forum.ts`, `trace.ts buildSummary`, `delivery.ts`, `manager_loop.ts`,
  `member_loop.ts`, `prompts.ts` forum parts freely: the three PINNED goldens must stay green. Still shared with
  the comparison modes (keep their behaviour): `agents.ts`, `limits.ts`, `workspace.ts`, `options.ts`
  `maxLiveWorkers`, `rt.rulebook` (legacy `Rulebook`: `budget.wall_clock_sec`, `budget.usd_per_trial`,
  `budget.max_live_workers`), `rt.o.authorityModel/workerModel/...Thinking`, `rt.authorityWakes`, `rt.evomas`,
  `manager_loop.authorityLoop`'s `single` early return, `prompts.ts AUTHORITY`.
- **How a forum trial gets its version** (M3): `main.ts run --version-dir <dir>` (required in every mode) sets
  `RuntimeOptions.versionDir`, which `trial.ts` keeps as `rt.versionDir` (e.g. `decorum/versions/v000-base`; in
  the container `/installed-agent/decorum/version`). Tests pick the folder through `DECORUM_TEST_VERSION_DIR`
  (`test/helpers.ts`). `loadForumVersion(rt.versionDir, ...)` (A) is called with that folder.
- **New `ForumRuntime` fields** (`trial.ts`), inert today: `plan: PlanStore`, `requests: Requests`,
  `members: Map<string, MemberRecord>`, `trace: TraceLog` (no file until emit), `registry: ForumVersion | null`,
  `ruleModes: RuleModes` (`ENFORCE_ALL`), `stats: TrialStats` (`emptyStats()`).
- **Shared types live with their owner** (import as types): schema 2 trace types in `trace.ts` (D); `TaskRecord`
  in `plan.ts` (C); `RequestRecord` in `requests.ts` (B); `InboxItem` in `delivery.ts` (B); `MemberRecord` in
  `member_loop.ts` (C); `RuleModes`, `RoleCard`, `Playbook`, `ForumVersion` in `registry.ts` (A); template
  contexts in `prompts.ts` (E); `HookObservation`/`HookObserver` in `hooks.ts` (B). `api.ts` is frozen (contract).

## A: rulebook, CLI, bench (`registry.ts`, `options.ts`, `main.ts`, delete `rulebook.ts`)

- `registry.ts`: `loadForumVersion<R>(dir, { set, ruleModes, load }) -> ForumVersion<R>` = `{ dir, registry,
  rulebook (RulebookView, complete), overrides, ruleModes, roleCards, playbook }`. `set` and `ruleModes` are the
  raw CLI strings (`key=value`, `thread_types.<t>.<k>=v`; `enforce`, `describe_only`, `all=<m>`, `<key>=<m>`);
  `all=silent` and unknown keys throw `RuleConfigError` (exit 2). `load` is the per-file rule loader: K-11 forbids
  registry.ts importing sandbox.ts, so the caller passes hooks.ts's loader (`loadRuleFile`). Named to avoid
  `manifest.ts loadVersion`. Types: `RuleModes` (summary's `rule_mode`/`rule_modes`), `ENFORCE_ALL`, `RoleCard`,
  `Playbook`, `ForumVersion`.
- Called from: the forum path of `trial.ts` (C) at trial start, result stored in `rt.registry` and
  `rt.ruleModes`; `rulebook check/complete` in `main.ts`; `--faux smoke` (F).
- `options.ts`: kernel option specs (value/default/describe) and a comparison-mode accessor replacing
  `maxLiveWorkers(Rulebook)` once `rulebook.ts` is deleted.

## B: hook bus and delivery (`hooks.ts`, `requests.ts`, `delivery.ts`, `state.ts`, `sandbox.ts`)

- `hooks.ts`: `HookBus.observe(o) / observers` (registration works today); B calls each observer once per
  handler evaluation with a `HookObservation` (`hook, seq, probe, rule, value, effects, errors, ms, event`). All
  20 hooks raisable (drop `RAISED_HOOKS` subset), R-6 thread resolution, describe_only skip from `rt.ruleModes`,
  per-handler counts into `rt.stats.rules` / `rt.stats.rule_errors`, decision/rule_error events via `rt.trace`.
- `requests.ts`: `Requests.open(r) -> RequestRecord`, `.decide(id, "approve"|"reject", by, note) -> string`
  (tool result), `.expire(now, all?)`, `.pending() -> RequestView[]` (state view S-8), `.counts()` (summary).
  Called from: the bus on `defer` (B), `tools/manager.ts decide` (C), trial end (C), `buildSummary2` (D).
- `delivery.ts`: `routeMessage(rt, msg: RoutedMessage, event: Schema2Event)`, `deliverTo(rt, name, item:
  InboxItem)`, `queueTo(rt, name, item)`, `notify(rt, n: Notification, from: { hook, value })`. Called from: the
  tools after emitting post/task_*/thread_closed (C), the bus for rule notifications (B), member_loop (C).
  Today's `route`/`deliver`/`wait`/`drain`/`reclaimSteers` stay until forum mode switches over; `wait` is shared
  with tools.
- `state.ts`: state view part 2 reads `rt.plan.view()`, `rt.members`, `rt.requests.pending()`.

## C: plan, members, tools (`plan.ts`, `forum.ts`, `member_loop.ts`, `manager_loop.ts`, `tools/*`, `trial.ts` forum path, `workspace.ts`)

- `plan.ts`: `PlanStore` with `revision`, `submitted`, `tasks: Map<string, TaskRecord>`, `team`, `threads`;
  methods `check(plan) -> string|null` (P-4), `nextTaskId()`, `submit(plan, by, at)`, `amend(change, by, at)`,
  `task(id)`, `setState(id, state, at, fields?)`, `currentTaskOf(member)`, `view() -> PlanView` (read by B's
  state view), `traceTasks() -> TraceTask[]` (read by D's summary and `plan_submitted`).
- `member_loop.ts`: `MemberRecord` (kept in `rt.members`), `finalizeMembers(rt) -> MemberEntry[]` (called by
  `trial.ts` at the end; its result goes to `buildSummary2`).
- Tools call `rt.raise(...)` (B's bus), `rt.trace.emit(...)` (D), `routeMessage`/`deliverTo` (B) and the
  `render*` functions (E). Mark the member live before awaiting the session (F-12a).

## D: trace and tool boundary (`trace.ts`, `modes/*`, `agents.ts`, `limits.ts`, `golden/normalise.ts`)

- `trace.ts`: `TraceLog` (`events`, `emit(ev: NewSchema2Event) -> Schema2Event`, `subscribe`), the union
  `Schema2Event` / `NewSchema2Event` / `Schema2Kind` (from test/trace.schema.json `$defs.ev_*`; the schema is the
  authority), `Summary2` (`$defs.summary`), `buildSummary2(rt, x) -> Summary2`, `TrialStats` + `emptyStats()`,
  `RuleStats`, `HookCounts`, `MemberEntry`, `TraceTask`, `TracePlan`, `TraceThread`, `TracePost`, `EndReason2`.
  `buildLegacySummary` / `LegacySummary` are re-exported from `modes/legacy_trace.ts` and already work.
- `modes/legacy_trace.ts` (W4.19 part 2 / TR-7) and `modes/single.ts` are D's; keep the comparison-mode
  branches in `agents.ts`/`limits.ts`. `limit_stop` replaces `budget.*` refusals in forum mode only.
- Writes `rt.stats.edits` and `rt.stats.model_call_retries` (pi `auto_retry_start/end`).

## E: templates and content (`prompts.ts`, `decorum/prompts/**`, `versions/v000-base/{playbook,team}/**`)

- `prompts.ts`: `renderManager(ManagerPromptContext)`, `renderMember(MemberPromptContext)`,
  `renderReferenceGuide(ReferenceGuideContext)`, `renderBrief(BriefContext)`, `renderDigest(DigestContext)`,
  `renderNudge(NudgeContext)`, `renderRefusal(RefusalContext)`, `renderManagerSentBack(ManagerSentBackContext)`;
  `GuideRuleLine`. Context fields mirror the templates' `@var` headers exactly. Manager/member prompts end
  with `agentMarker(...)` (constants.ts). Called from: C (tools, member_loop, manager_loop), B (`renderDigest`
  in delivery), A (reference guide context built from `ForumVersion`). The single-mode prompt stays as it is.

## F: rules and test infra (`versions/v000-base/{rules,rulebook.yaml,manifest.json}`, `test/fixtures/rules/**`, `testing.ts`, `faux.ts`)

- No new kernel stubs. Uses `HookBus.observe` (coverage, W4.9), `AGENT_MARKER_RE` (faux/helpers marker
  identification), `loadForumVersion` (A) for `--faux smoke`, and `runScriptedTrial` (testing.ts:514) once B and C
  land.

## Not done in S0 (left to the integrator)

- The forum tests were not renamed to `.pending`: the kernel still behaves like base-0, so they pass. When a
  stream flips forum mode over, the integrator renames or replaces them (06 successor table).
