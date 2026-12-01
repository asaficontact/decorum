# 03: Reading a trace

Draft (phase 1, W6.9). Every trial leaves three things: `forum.jsonl` (every event, one JSON object per line),
`summary.json` (identity, validity, outcomes and the rule counts) and `sessions/<agent>/` (each agent's full model
session, one `.jsonl` file per agent). The evidence you are given holds copies of these files for each attempt of
each task. Two complete sample trials you can practise on are under `decorum/evolver/contracts/fixtures/`:
`trial-decisions/agent/decorum/` (refusals, a deferral, a notice, a routing change) and
`trial-rule-error/agent/decorum/` (a rule that threw). Their version is a fixture with `task.verify` turned on.

```sh
T=decorum/evolver/contracts/fixtures/trial-decisions/agent/decorum
ls "$T" "$T/sessions"
head -c 300 "$T/forum.jsonl"; echo
```

## Event kinds (trace schema 2)

Every event has `seq` (rising by one), `at` (time) and `kind`. Events about an action carry `actor`
(`{ name, role }`) and, where they apply, `task`, `thread` and `thread_type`. The first line is `trial_started` with
`schema: 2`, the version's name and hash, the kernel's hash and the resolved rulebook.

| Kind | Payload | When |
|---|---|---|
| `trial_started` | `schema`, `mode`, `version`, `kernel`, `rulebook` | First line |
| `plan_submitted` | `plan` | `submit_plan` accepted |
| `plan_amended` | `revision`, `change` | A plan change accepted (add, update, cancel, reopen, add member) |
| `thread_opened`, `thread_closed` | `thread` (with `type`, `tasks`) | |
| `thread_joined` | `thread`, `member`, `cause` (`self`, `assignment`, `auto`, `post`) | |
| `post` | `post` (`id`, `thread`, `author`, `text`, `kind`, `mentions`) | |
| `task_assigned` | `task`, `assignee`, `previous_owner`, `claim` | |
| `member_spawned` | `member`, `role_card`, `cwd`, `branch`, `spawned_by` | A member's session was created |
| `task_started` | `task`, `member` | The owner got the brief |
| `task_closed` | `task`, `by`, `summary`, `evidence` | |
| `task_stalled` | `task`, `member`, `last_text` | The member ended `member.idle_turns` turns in a row without progress |
| `task_reopened`, `task_cancelled` | `task`, `by`, `reason` | The manager sent work back, or cancelled it |
| `decision` | `rule`, `value`, `hook`, `effect` (`refuse` or `defer`), `member`, `reason`, `text_chars`, `tool`, `tool_call_id`, `request`, `also_refused[]`, `also_deferred[]` | A rule refused or deferred an action |
| `notification` | `rule`, `value`, `hook`, `effect: "notify"`, `member`, `reason`, `recipients`, `text`, `text_chars`, `queued`, `dropped` | A rule sent a notice |
| `routing` | `message_seq`, `rule`, `value`, `hook`, `effect: "route"`, `member`, `deliver`, `queue` | A rule changed who receives a message (logged only when it differs from the default) |
| `request_opened`, `request_closed` | `request`, `state` (`pending`, `approved`, `rejected`, `expired`, `approved_then_refused`), `note` | A deferral and its outcome |
| `quiescent` | `waiting[]` | Every live member was waiting; the kernel woke the manager |
| `rule_error` | `rule`, `hook`, `code` (`threw`, `timeout`, `effect_not_accepted`), `message` | A handler failed |
| `limit_stop` | `limit`, `reason` | The trial hit `limits.usd_per_trial` or `limits.wall_clock_sec` |
| `note` | `agent`, `text` | A tool error that is not a rule decision (a closed thread, a bad id, an invalid plan) |

The full schemas are in `decorum/kernel/test/trace.schema.json`.

## Finding what happened

`decision`, `notification` and `routing` are the **rule-decision events**. Each names the `rule`, its `value` in
force, the `hook`, the `effect`, the `task`, `thread`, `thread_type`, the `member` whose action was judged (null for
the kernel) and the `reason`. Every refuse, defer, notify and route is one such event. Allows are not logged one by
one: they are counted in `summary.json`.

```sh
T=decorum/evolver/contracts/fixtures/trial-decisions/agent/decorum
grep -E '"kind":"(decision|notification|routing)"' "$T/forum.jsonl"
grep -E '"kind":"(request_opened|request_closed)"' "$T/forum.jsonl"
grep '"kind":"rule_error"' decorum/evolver/contracts/fixtures/trial-rule-error/agent/decorum/forum.jsonl
```

- **Refusals**: `decision` with `effect: "refuse"`. `reason` is the text the agent received; `tool` and
  `tool_call_id` name the call. When several rules refused the same action, one event names the first rule in key
  order and lists the others in `also_refused`.
- **Deferrals**: `decision` with `effect: "defer"` and a `request` id, then `request_opened` and later
  `request_closed` with the outcome. An approved request re-raises the hook; a refusal then closes it as
  `approved_then_refused`.
- **Stalls**: `task_stalled`. Look at the member's session before it: what it was doing in its last turns.
- **Reopened tasks**: `task_reopened` with the manager's `reason`: work the manager judged incomplete.
- **Rule errors**: `rule_error`. Each one makes the trial invalid (below).
- **Dropped notices**: `notification` with `dropped: true` (the caps of guide 01).
- **What the agent saw**: `decision.tool_call_id` appears in the acting agent's session file, at the tool call and
  its error result, so you can read the model's reasoning around a refusal.

The state view a rule receives has the same words: `state.decisions` holds the last 200 non-allow decisions, each
`{ seq, at, rule, hook, effect, actor, task, thread }`, where the field `effect` is `refuse`, `defer`, `notify` or
`route`, as in the trace.

## `summary.json`

| Field | Meaning |
|---|---|
| `schema_version` | 2 for forum trials |
| `valid`, `validity`, `infra_reason` | Below |
| `end_reason` | `manager_done`, `manager_wake_limit`, `limits.usd_per_trial`, `limits.wall_clock_sec`, `signal` or `error` |
| `version`, `kernel`, `rulebook`, `rulebook_overrides` | What ran: version name and hash, kernel hash, the resolved rulebook |
| `rule_mode`, `rule_modes` | `enforce`, or rules put in `describe_only` (their sentence is in the prompt but the rule is not evaluated, so it has no events and no counts) |
| `plan`, `members`, `peak_live_members` | The final plan and each member's role card, state, tasks and usage |
| `rules` | Per rule: `enforcement`, `chars` (rule text delivered to agents), `max_handler_ms`, `errors`, `probe_evaluations`, and `by_hook.<hook>`: `evaluations`, `allow`, `refuse`, `defer`, `notify`, `route`, `errors` |
| `rule_errors` | Rule errors in the whole trial |
| `notifications_dropped`, `requests` | Notices dropped by the caps; requests `opened`, `approved`, `rejected`, `expired`, `approved_then_refused` |
| `edits.by_tool` | File edits by `write`, `edit` and `bash` (shell edits are detected after the fact) |
| `cost_usd`, `duration_sec`, `manager_wakes` | |

The counts in `rules.<key>.by_hook.<hook>` **count handler returns**, not events. A rule listed in `also_refused`
has that refusal in its own `refuse` count, and a rule listed in `also_deferred` in its `defer` count, although the
`decision` event names another rule. `allow` is the number of evaluations that returned none of refuse, defer and
route. Probes (the kernel asking a rule without an action taking place: retrying `task.start` or a held
`member.resume`, checking read permission for routing and `list_threads`, trying out a plan before accepting it)
log no event and are counted only in `probe_evaluations`, never in `evaluations` or the effect counts.

In the sample, `task.close` refused `m2`'s close of a task it does not own; `task.verify` refused it too. The trace
has one `decision` event naming `task.close`, with `also_refused: ["task.verify"]`, and the summary counts one
refusal for each rule:

```sh
node -e 'const s = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8")); for (const [rule, r] of Object.entries(s.rules)) for (const [hook, c] of Object.entries(r.by_hook)) if (c.refuse + c.defer + c.notify + c.route + c.errors > 0) console.log(rule, hook, JSON.stringify(c))' decorum/evolver/contracts/fixtures/trial-decisions/agent/decorum/summary.json
```

## Reading the counts for an expected decision

Your check plan names one rule, hook and effect, in one of two forms (guide README, "The expected decision"). The
host compares that decision with the parent's traces before it accepts the plan. Read the same counts yourself
first.

**Which traces.** For each treatment task, every attempt folder
`evidence/candidates/<parent>/tasks/<task>/attempt-N/` that holds both `summary.json` and `forum.jsonl` (from the
tree root the evidence is `../evidence/`). These are the parent's traced attempts, of every stage. Attempts of the
versions the parent descends from do not count: they ran other rules. An attempt with no trace (an infra failure)
is skipped. Each treatment task needs at least one traced attempt.

**Which count.** `rules.<rule>.by_hook.<hook>.<effect>` in each `summary.json`. A missing rule, hook or effect
reads as 0; a rule the parent does not have has no entry at all. The `## Rule decisions` table of each attempt's
`trial.md` shows the same counts, but only for rules and hooks with a decision other than allow or an error; a rule
and hook missing from the table counted 0.

**The condition**, in every traced attempt on each treatment task:

- **Appearance** (`min_count`): the count is below `min_count`. A decision the parent already makes that often
  shows nothing.
- **Removal** (`"max_count": 0`, effect `refuse` or `defer`): the count is at least 1, because the change is
  meant to remove that decision.

One attempt that breaks the condition is enough to refuse the plan, with the detail `expected_vs_parent`; the
message names the task, the attempt folder and the count found. A treatment task with no traced attempt of the
parent is refused the same way. Then choose another decision or other tasks.

Only real raises count, never probes. A decision your rule makes only on a probe (for example a plan it refuses
during `submit_plan`'s try-out, when the manager then changes the plan) is not counted for the treatment either.

The count in one trace, here `task.verify` refusals on `task.close` in the sample:

```sh
node -e 'const [f, r, h, e] = process.argv.slice(1); const s = JSON.parse(require("fs").readFileSync(f, "utf8")); console.log(f, s.rules?.[r]?.by_hook?.[h]?.[e] ?? 0)' decorum/evolver/contracts/fixtures/trial-decisions/agent/decorum/summary.json task.verify task.close refuse
```

The same over every traced attempt of the parent on one task:

```sh
# not run: the evidence folder exists only in your workspace; set P, T and the decision first
P="<parent id>" T="<task id>" RULE=task.verify HOOK=task.close EFFECT=refuse
for d in ../evidence/candidates/"$P"/tasks/"$T"/attempt-*/; do
  [ -f "${d}summary.json" ] && [ -f "${d}forum.jsonl" ] || continue
  node -e 'const [f, r, h, e] = process.argv.slice(1); const s = JSON.parse(require("fs").readFileSync(f, "utf8")); console.log(f, s.rules?.[r]?.by_hook?.[h]?.[e] ?? 0)' "${d}summary.json" "$RULE" "$HOOK" "$EFFECT"
done
```

`allow` is never an expected effect: a rule that only allows shows nothing a trace can confirm.

## Validity

| `validity` | `valid` | Meaning |
|---|---|---|
| `valid` | true | The kernel ran normally. The trial is graded and counts as passed or failed |
| `rule_invalid` | false | `rule_errors > 0`: a handler threw, timed out or returned an effect its hook does not accept. It takes precedence over everything else. Such a trial counts as a **fail** and is never re-run |
| `infra_invalid` | false | The run broke for a reason outside the rules; `infra_reason` says which |

`infra_reason` is null for a valid or rule-invalid trial. The kernel writes `kernel_crash` (`end_reason: "error"`),
`signal` (`end_reason: "signal"`) or `model_api` (model calls kept failing after their retries). The evaluation adds
four of its own: `sandbox` (the sandbox failed before the kernel ran), `config_error` (the kernel refused its
configuration), `no_summary` (no readable `summary.json`) and `no_grade` (no grade exists). An infra-invalid trial
is left out of the score.

```sh
node -e 'const s = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8")); console.log(s.valid, s.validity, s.infra_reason, s.rule_errors, s.end_reason)' decorum/evolver/contracts/fixtures/trial-rule-error/agent/decorum/summary.json
```

## Reading a failed task

A useful order: `summary.json` (did the trial end normally, how many tasks closed, who refused what), then the
rule-decision events and `note` events in `forum.jsonl` (what the rules and the kernel said), then the posts (what
the agents told each other), then the sessions of the agents involved, at the `tool_call_id`s of the decisions.
Patterns worth noticing: tasks closed with no test run and failed afterwards; a member stalled while waiting on
another; the manager sent back many times by `trial.end`; repeated refusals of the same call (an agent that does not
understand a rule's reason); members editing the same files; a thread nobody reads.
