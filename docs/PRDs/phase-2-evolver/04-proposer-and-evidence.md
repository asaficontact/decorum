# 04 — Proposer and evidence

Status: draft for implementation · Phase 2 (Evolver).
Read after `02-architecture.md` and `03-gates-selection-and-acceptance.md`. Requirement ids here start with `EP-`.
Schemas (`meta.json`, `decision.json`, `check_plan.json`, `attempt.json`, `history.md`, `tasks/index.md`,
`result-N.json`, `evidence-digest.json`) are defined only in `02` section 5; this document references them.
This document is the single source for the `trial.md` sections, clip limits and size budget (section 6);
`06` and `07` cite them and do not restate other values. Gate ids (`G0.`, `CP-`, `ACC-`) are in `03`.
Phase 1 ids (`E-`, `TR-`, `F-`, `V-`, `R-`, `H-`) refer to the phase 1 docs as amended at the contract freeze.
`D1` to `D12` and `P1` to `P12` are the decisions on the three independent reviews; "sync row n" is a row of the
phase 1 sync review.

This document covers two modules: `proposer.py` with `proposer_prompt.md` (step E4), and `digest.py` (step E3).

---

## 1. The proposer and its contract

The proposer is one Claude Code session per round, run in a container (`02` EA-48). It reads evidence about
the parent version, edits a copy of it (the child), and writes a proposal and a check plan. It decides nothing: the host picks the parent, the
preservation task, and the outcome.

| | Contract |
|---|---|
| Inputs | `TASK.md` (the rendered prompt); the exported copy `repo/`; the read-only `evidence/` copies; an empty `out/` and `tmp/` |
| Outputs | Edits inside `repo/decorum/versions/<child>/`; `out/proposal.md`; `out/check_plan.json`; optionally `out/hook-requests/*.md` and its own gate output under `out/check/` |
| Time | One session of 45 minutes (`proposer.timeout_sec`); one repair turn of 15 minutes, only after a stage 0 failure |
| Size | At most 2 rule files changed or added, 3 rulebook keys changed, 150 changed lines, tests excluded (G0.5) |

- **EP-1** The proposer may change, in the child folder only: `rulebook.yaml` (sections `forum` and
  `thread_types`), `rules/*.ts`, `rules/*.test.ts`, and `manifest.json` (`summary`, `changes`) (E-1, G0.4).
- **EP-2** It must leave `out/proposal.md` with the six headings of G0.9 and `out/check_plan.json` with the
  schema of `02` section 5.4. Neither file is ever written inside the version folder (V-1).
- **EP-3** It must make a change. A child whose version hash equals the parent's is rejected with no repair
  turn (G0.3). "No change is needed" is not an accepted answer.
- **EP-4** Forbidden, each enforced by a mechanism and not only by the prompt:

  | Forbidden | Enforced by |
  |---|---|
  | Editing `limits`, `norms`, `playbook/`, `team/`, the kernel, prompts, guides, or the parent | Read-only mounts and file modes; the host's diff guard G0.2 (which stands in for the `outside_change` record of gate step 3, skipped with code `workspace` under `check.sh --workspace`; the `frozen_content` record of step 3 still runs there); G0.4 |
  | Running a trial or any benchmark task | No `evaluate.sh`, adapter, trial-model key or network (`02` EA-32 f) |
  | Web access | Web tools disallowed; the container allows egress only to the model API endpoint (`02` EA-32 c, EA-48) |
  | Reading validation or test tasks, any result outside EVOLVE, verifier output, the project's git history, other versions, the comparison rulebooks | They are not in the workspace, and nothing outside the workspace is mounted (section 10; `02` EA-47) |
  | Writing task ids, repository names or task text into rules or the rulebook | G0.7 |
  | Changing evidence | Read-only mount; read-only modes; evidence digest (`02` EA-32 e) |
  | Choosing the parent or the preservation task | Host code (SEL-, PRES-1) |
  | Spawning sub-agents | The `Agent` tool is disallowed (`02` section 9.2) |

- **EP-5** The proposer may run `check.sh --workspace` on the child as often as it likes (section 11, step 5 of
  the prompt; `02` EA-54). It never passes `--real-smoke`. Its own gate run decides nothing: the host runs the
  full gate on its own copy (G0.6).
- **EP-6** A session that times out is not discarded: stage 0 runs on what is on disk (`02` EA-32 g).

---

## 2. The workspace as the proposer sees it

The tree is the one of `02` section 9.1, which is its definition (R7, R12, D2); this table says what each path
is for. The session's working directory is `<workspace.root>/<run-id>/<cNNN>/`, seen as `/work` inside the
container. The workspace is an exported copy that the host assembles for this one session (`02` EA-47).

| Path | What it is | Access |
|---|---|---|
| `TASK.md` | The rendered prompt of section 11 | read |
| `render_session.py` | Session render script (section 8), copied in by the host | read, run |
| `repo/` | The exported copy. It is its own git repository with one commit, so `git diff` and `git status` work; it holds no project history | read |
| `repo/decorum/kernel/`, `repo/decorum/prompts/` | The whole locked kernel and prompt templates. `kernel/src/api.ts`, `testing.ts` and `constants.ts` are what a rule author reads (E-4a, sync row 10) | read |
| `repo/decorum/evolver/guides/`, `reference/`, `contracts/` | The guides, starting at `guides/README.md` (the map); the generated references; the frozen contracts (E-9, E-10). Guides and references are exported at `state.guides_commit` and are frozen at `init` (`02` EA-43) | read |
| `repo/decorum/evolver/check.sh`, `new_version.sh`, `kernel.lock` | The gate, the version script, the lock the gate reads (read-only, R8) | read, run |
| `repo/decorum/versions/<parent>/` | The parent, copied from the archive; read-only | read |
| `repo/decorum/versions/v000-base/` | The base version, copied from the archive when it is not the parent, because gate steps need it (`02` EA-47; phase 1 E-6); read-only | read |
| `repo/decorum/versions/<child>/` | Made by `new_version.sh` from the parent | **write** |
| `evidence/history.md` | A copy of `<run>/history.md` | read |
| `evidence/candidates/<cNNN>/` | One copied folder per finished candidate, `c000` included (section 3). Copies, never links out of the workspace; no file in them names an absolute host path (EP-43) | read |
| `out/` | `proposal.md`, `check_plan.json`, `hook-requests/`, `check/`, `sessions/`; on a repair turn also `check-result.json` | **write** |
| `tmp/` | Scratch space; `TMPDIR` points here (sync row 6) | **write** |
| `home/` | The synthetic `HOME` with the CLI's empty configuration folder. Not named in the prompt | write (CLI only) |

- **EP-7** Writable: the child folder, `out/` and the scratch folders `tmp/` and `home/`. Nothing else. Only the
  child folder and `out/` are ever read back by the host.
- **EP-8** Not present at all: the project's git history, any version folder other than the parent, `v000-base`
  and the child (`v000-base` is always present, as the parent or beside it; `02` EA-47), the comparison rulebooks (`c-hand`, `c-star`,
  `c-open`; P9), `decorum/evolver/README.md` (it is for people, R14), `decorum/evolver/loop/`, `evaluate.sh`,
  `collect.py`, `splits/`, `runs/` (other than the copies under `evidence/`), `results/`, `hook-requests/`,
  the lock and generate scripts, `host/`, `finalists/`, `config.yaml`, `state.json`, `spend.json`,
  `task_classes.json`, any `.env` file (`02` EA-31, R3).
- **EP-9** A candidate is copied into `evidence/` only when its status is not `in_progress`. The child's own
  archive folder does not exist in `evidence/` during its session.

---

## 3. Evidence layout

The layout is the agreed one and is the same for every candidate. `digest.py` is its only writer.

```
evidence/candidates/<cNNN>/
  version/                     the version folder as evaluated
  proposal.md  check_plan.json what its proposer wrote            (absent for c000)
  meta.json  decision.json     parent, stage, status, costs; the outcome with its numbers
  stage0/check-result.json     merged stage 0 result              (absent for c000)
  tasks/index.md               one row per EVOLVE task
  tasks/<task-name>/task.md    the task statement
  tasks/<task-name>/attempt-N/
    attempt.json               stage, pass, valid, cost, duration (02 section 5.6)
    trial.md                   rendered trial (section 6)
    summary.json  forum.jsonl  copied unchanged from the trial folder
    sessions/manager.jsonl  sessions/<member>.jsonl               one file per agent
evidence/history.md            one line per attempt
```

- **EP-10** `c000` is the base version. Its attempts are the noise-run passes (stage `noise`), later joined by
  `sentinel` attempts (on always-passed tasks and on its children's treatment tasks) and drift re-run attempts
  when it is a parent (`02` EA-4, EA-6).
- **EP-11** Attempts are numbered per candidate and task, across stages, in collection order (`02` section 5.6).
  `attempt-1` of a candidate on a treatment task is usually its canary trial, `attempt-2` its full-pass trial,
  `attempt-3` its confirmation trial. The stage is in `attempt.json`, never in the folder name.
- **EP-12** Every trial gets an attempt folder, valid or not (`02` EA-19). An `infra_invalid` trial with no
  kernel output has `attempt.json` and a three-line `trial.md` naming the `infra_reason`; nothing else.
- **EP-13** `task.md` holds the task id, the repository name, and the instruction text exactly as the manager
  receives it. The source is the EVOLVE dataset file, read through the resolution that `contracts/layouts.md`
  defines from a task id to its instruction text and metadata (sync row 2); of the metadata only the repository
  name is written. It holds no test, no reference patch, no reference-patch size and no grading detail. It is
  byte-identical in every candidate. Only tasks in `state.dataset.tasks` (EVOLVE) get a folder; `digest.py`
  raises on any other id.

---

## 4. How `digest.py` builds an attempt folder

Input: one trial entry of `results.json` (E-15). Its `trial_dir` is the absolute path of the folder that holds
`summary.json`, that is the trial's `agent/decorum/` folder (E-13, TR-6).

| Source | Destination in `attempt-N/` | How |
|---|---|---|
| `results.json` trial entry and its attempt entry | `attempt.json` | Field mapping of `02` section 5.6. `reward` becomes `pass` (true, false, null). No other grading field is kept |
| `<trial_dir>/summary.json` | `summary.json` | Copy with the path scrub of EP-43; otherwise unchanged |
| `<trial_dir>/forum.jsonl` | `forum.jsonl` | Copy with the path scrub; lines keep their number and order, so line numbers match the pointers in `trial.md` |
| `<trial_dir>/sessions/manager/<one>.jsonl` | `sessions/manager.jsonl` | Copy, with the path scrub, of the folder's single `.jsonl` (TR-6) |
| `<trial_dir>/sessions/<agent>/<one>.jsonl` | `sessions/<agent>.jsonl` | The same, for each agent folder. `<agent>` is the member name |
| `attempt.json`, `forum.jsonl`, `summary.json` and the copied session files | `trial.md` | `render_trial(attempt, forum_jsonl, summary, sessions)` (section 6) |
| Dataset file, once per task, through `contracts/layouts.md` | `../task.md` | `write_task_md` (EP-13) |
| Everything else under the trial or job folder (`verifier/`, `regrade/`, Pier's result, `config.json`, logs) | not copied | Fixed allow-list of the five sources above |

- **EP-14** `write_attempt` copies from a fixed list of names. It never walks the trial folder and never follows
  a path outside `trial_dir`.
- **EP-15** A session folder with zero or more than one `.jsonl` file is a contract breach (TR-6): the attempt is
  still written, without that agent's session, and `evolve.log` gets a `warning`.
- **EP-16** The attempt folder is built as `attempt-N.tmp/` and renamed when complete. A finished attempt folder
  is never rewritten (`02` EA-10). Collection is idempotent on `attempt.json` `source` (`02` EA-14).
- **EP-17** `render_trial` takes the content of `attempt.json`, the copied `forum.jsonl`, `summary.json` and the
  copied session files (it needs the first for the heading and the last for the session pointers; D12). It
  accepts trace schema 2 only (TR-1). A schema 1 file is an error: the Evolver runs forum mode only.
- **EP-18** Same inputs, same bytes: no clock, no random source, no absolute path in any rendered file. Keys and
  rows are sorted as stated in each section.
- **EP-43 Path scrub (D2).** No file under `candidates/` names an absolute path of the host. As `write_attempt`
  copies `summary.json`, `forum.jsonl` and the session files, `digest.scrub_paths` replaces, inside each line:
  the prefix of the trial's own job folder by `<trial>` (so a path reads `<trial>/...`), and the main checkout,
  the run folder, the workspace root and the operator's home by `<host>`. No line is added, removed or
  reordered, so the pointers of `trial.md` stay valid. Paths inside the trial's own container are not host
  paths and are left as they are. Because the archive is already clean, the evidence in a workspace can be
  plain copies or hard links of it (`02` EA-47). A test greps the archive of a fixture run for the checkout
  path and the home directory and must find nothing.

After every collection the host calls `write_index(id)` for each candidate that gained attempts, and
`write_history(run_dir)`.

---

## 5. Rule-decision logging the Evolver relies on

**Rule-decision logging.** Every refuse, defer, notify and route decision is one event in `forum.jsonl` (rule,
hook, effect, task, thread, member, reason). Allow decisions are counted (evaluations and allows per rule and
hook in `summary.json`) but not logged one by one. Rule errors are logged as events. This is what "the kernel
logs every rule decision" means in all documents. `summary.json` counts decisions by rule, hook and effect.
Phase 1 provides it as:

| Need | Phase 1 requirement | Where |
|---|---|---|
| One event per refuse, defer, notify, route on a real raise | F-24c, TR-4a | `forum.jsonl` kinds `decision`, `notification`, `routing` |
| Counts per rule and hook of evaluations and each effect. A count is per handler return, and the fold of the trace counts `also_refused` and `also_deferred` when two rules answer (TR-5, sync row 11) | TR-5, F-24c | `summary.json` `rules.<key>.by_hook.<hook>` |
| Rule errors per rule, per hook and per trial; validity | F-12, TR-5 | `summary.json` `rule_errors`, `validity`; `forum.jsonl` kind `rule_error` |
| Counts equal the fold of the trace | TR-5 (last sentence) | kernel test |
| Trial folder layout and one session file per agent | E-13, TR-6 | frozen in MC (WC.5) |

Fields the Evolver reads, and nothing else from these files:

| File | Field | Read by |
|---|---|---|
| `forum.jsonl`, rule-decision events | `seq`, `at`, `kind`, `rule`, `value`, `hook`, `effect`, `task`, `thread`, `thread_type`, `member`, `reason` | `render_trial` |
| `forum.jsonl`, `decision` | `tool_call_id`, `request`, `also_refused`, `also_deferred` | `render_trial` (session pointer, section 6) |
| `forum.jsonl`, `notification` | `recipients`, `queued`, `dropped` | `render_trial` |
| `forum.jsonl`, other kinds | Payloads of the schema 2 event table (phase 1 `02-architecture.md` section 6.2) | `render_trial` |
| `summary.json` | `rules.<key>.by_hook.<hook>.{evaluations, allow, refuse, defer, notify, route, errors}` | `gates.activation` and `gates.signature` (CP-7, G1.5, G2.8, ACC-4); `render_trial`; failure digest |
| `summary.json` | `rule_errors`, `valid`, `validity`, `end_reason`, `rule_mode` | G1.3; `render_trial` |
| `summary.json` | `plan.tasks[]`, `members[]`, `requests`, `notifications_dropped`, `manager_wakes`, `peak_live_members` | `render_trial`; failure digest |

- **EP-19** Gates read counts from `summary.json` only. `forum.jsonl` is read for rendering only. So a gate
  never depends on parsing free text.
- **EP-20** Allows are counted, not logged (TR-4a), and have no line in the timeline of `trial.md`. `allow` is
  not a permitted expected effect (CP-5, P2). A check plan has two forms only: the appearance of a refuse,
  defer, notify or route decision that the parent's traces do not show, or the removal (`max_count` 0) of a
  refuse or defer decision that every parent trace shows (`02` section 5.4; `03` section 3, CP-7).
- **EP-21** Probes (F-13a) are not counted in `by_hook`. The prompt says so, because a proposer that expects a
  `task.start` refusal must know which evaluations count.

---

## 6. `trial.md`

One file per attempt. It is what the proposer reads first; raw files are for following a pointer.

### 6.1 Sections, in this order

| # | Heading | Content | Source |
|---|---|---|---|
| 1 | `# <task> · <cNNN> · attempt N` | One line: stage, result (`PASS`, `FAIL`, `RULE_ERROR`, `INFRA`), validity, end reason, cost, duration, rule mode, version name | `attempt.json`, `summary.json` |
| 2 | `## Signals` | One line of counts, always printed in full and in this order: stalls, reopens, refusals, deferrals, requests with their final states, notifications sent and dropped, unclosed tasks, rule errors, manager wakes, peak live members | section 7.3 definitions |
| 3 | `## Rule decisions` | Table: rule, value, hook, evaluations, allow, refuse, defer, notify, route, errors. One row per rule and hook with at least one evaluation that was not an allow or with `errors` > 0 (a handler that threw is also counted as an allow, TR-5), sorted by rule then hook. A last row sums all other rules | `summary.json` `rules` |
| 4 | `## Plan` | Table of tasks: id, title, owner, depends on, thread, final state, reopened. Then one line for the team (member, role card) | first `plan_submitted`; `summary.json` `plan`, `members` |
| 5 | `## Timeline` | One entry per event, in `seq` order (6.2) | `forum.jsonl` |
| 6 | `## End` | End reason, tasks left open, pending requests; then one line `**END** { ... }` with `end_reason`, `validity`, `rule_errors`, `cost_usd`, `duration_sec`, `pass` | `summary.json`, `attempt.json` |
| 7 | `## Files` | Relative paths of the raw files with their line counts, and the render command of section 8 | attempt folder |

### 6.2 Timeline entries

Format: `` `L<line>` <mm:ss> <actor> <what> ``. `L<line>` is the 1-based line number in this attempt's
`forum.jsonl`. `<mm:ss>` is time since `trial_started`.

| Event kind | Shown as |
|---|---|
| `plan_submitted`, `plan_amended` | `PLAN` with task count, or the change kind and task |
| `task_assigned`, `task_started`, `task_closed`, `task_stalled`, `task_reopened`, `task_cancelled` | `TASK <id> <transition>`, with owner, and the summary, evidence, reason or last text clipped |
| `thread_opened`, `thread_closed` | `THREAD <id> (<type>)` with title or summary |
| `thread_joined` | Shown only for causes `self` and `post` |
| `member_spawned` | `SPAWN <member> (<role card>)` |
| `post` | `POST <thread>` with mentions and the clipped text as a quote block |
| `decision` | `**REFUSE**` or `**DEFER**` with rule, value, hook, task, thread, the reason in full, and a session pointer |
| `notification` | `NOTIFY` with rule, hook, recipients, `queued` or `dropped`, clipped text |
| `routing` | `ROUTE` with rule and the deliver and queue lists |
| `request_opened`, `request_closed` | `REQUEST <id>` with hook, approver, final state and note |
| `rule_error` | `**RULE ERROR**` with rule, hook, code, message in full |
| `quiescent`, `limit_stop`, `note` | `QUIESCENT`, `**LIMIT**`, `NOTE`, with the clipped text |

A session pointer has the form `sessions/<member>.jsonl:L<n>`: the first line of that member's session file
that contains the decision's `tool_call_id`. It is omitted when the id is absent or not found.

### 6.3 Clipping and the size budget

- **EP-22 Clip.** A text longer than its limit is shown as its first half-limit characters, the marker
  `... [<n> chars cut] ...`, and its last half-limit characters (the homework-2 rule with smaller limits).

  | Text | Limit (characters) |
  |---|---|
  | Post text | 600 |
  | Task summary, evidence, stall `last_text`, request note | 400 |
  | Notification text, `note` text, task goal in the plan table | 300 |
  | Refusal and deferral reasons, rule error messages | never clipped (F-13 caps them at 500) |

- **EP-23 Budget.** The target size of `trial.md` is 50,000 bytes. Texts are clipped by EP-22 in every render.
  If the render is still larger, exactly one reduction is applied (D12): every timeline entry between the first
  100 and the last 100 is dropped, except refusals and rule errors, which are never dropped and
  stay in place, and one marker line takes the place of each dropped stretch:
  `[<n> entries omitted, forum.jsonl L<a>-L<b>: <d> decisions, <e> rule errors, <p> posts]`. The header line
  then says `reduced: middle`. There are no further steps.
- **EP-24** Sections 1 to 4, 6 and 7 are never reduced; the Rule decisions table still counts every decision, so
  a dropped entry is missing from the timeline only. The middle-drop never drops a refusal or a rule error (EP-23):
  the counts `<d>` and `<e>` of a marker line therefore cover only dropped decisions that are not refusals, and
  `<e>` is always 0. A file still over the budget after the middle-drop is
  written as it is, with `reduced: middle,over`.
- **EP-25** The render contains nothing that is not in the attempt folder. In particular the result on the first
  line is pass or fail only.

### 6.4 Example excerpt

```markdown
# flipt-a1 · c000 · attempt 2
stage noise · **FAIL** · valid · end manager_done · $1.38 · 14:40 · rules enforce · v000-base

## Signals
stalls 1 · reopens 0 · refusals 2 · deferrals 0 · requests 0 (approved 0, refused 0, pending 0) · notifications 0 (dropped 0) · unclosed tasks 1 · rule errors 0 · manager wakes 14 · peak live members 3

## Rule decisions
| rule | value | hook | evaluations | allow | refuse | defer | notify | route | errors |
|---|---|---|---|---|---|---|---|---|---|
| manager.edits | false | tool.call | 212 | 210 | 2 | 0 | 0 | 0 | 0 |
| (18 other rules) | | | 1904 | 1904 | 0 | 0 | 0 | 0 | 0 |

## Plan
| task | title | owner | depends on | thread | final state | reopened |
|---|---|---|---|---|---|---|
| K2 | Fix the rollout rounding | ben | K1 | T1 | closed | 0 |
| K3 | Add a regression test | cam | K2 | T2 | stalled | 0 |

## Timeline
`L2` 00:41 manager PLAN submitted: 3 tasks, 3 members, 2 threads
`L31` 05:17 manager **REFUSE** manager.edits=false @ tool.call · task - · thread - ·
  "Assign the change to a member." · sessions/manager.jsonl:L88
`L40` 06:55 ben TASK K2 closed · summary: "Rounded the percentage before comparing ... [212 chars cut] ...
  no tests were run because the suite needs a database."
`L47` 09:30 kernel TASK K3 stalled (cam) · last text: "I will wait for ben to confirm the fix."

## End
end reason manager_done · open tasks: K3 (stalled) · pending requests: none
**END** {"end_reason":"manager_done","validity":"valid","rule_errors":0,"cost_usd":1.38,"duration_sec":880,"pass":false}

## Files
forum.jsonl (58 lines) · summary.json · sessions/manager.jsonl (141 lines) · sessions/ana.jsonl (96 lines) ...
Full session: python3 render_session.py evidence/candidates/c000/tasks/flipt-a1/attempt-2/sessions/ben.jsonl
```

Task ids, names and figures above are placeholders. Ids inside a trial follow phase 1: `K<n>` for tasks and
`T<n>` for threads (sync row 18).

---

## 7. Index, history, failure digest and candidates table

### 7.1 `tasks/index.md`

Columns, sort order and the `results` tokens are defined in `02` section 5.9. Additional rules:

- **EP-26** The file is rebuilt from the attempt files of that candidate, plus `meta.json` and
  `check_plan.json` for the `role` column. The one thing it reads from other candidates is whether an ancestor
  ever passed the task, because `never` in the `class` column is pooled over the lineage (CLS-6, P4): a task the
  candidate itself failed every time but an ancestor once passed is shown as `flaky`. `parent_class` comes from
  the S-snapshot stored in the candidate's `meta.json` (`s_snapshot`).
- **EP-27** Each task id in the table is a relative link to `<task-name>/task.md`. A first line above the table
  gives totals: tasks per class and the candidate's score (SC-2: noise passes for the base, fresh passes only
  for a flagged version; a provisional score is marked `*`). A candidate that was never flagged has no score;
  the line then gives its stage 2 total, labelled as such.

### 7.2 `history.md`

Defined in `02` section 5.8: one row per attempt of every candidate, sorted by candidate, task, attempt. It is
the only cross-candidate file in the evidence. The proposer uses it to compare one task across versions with
`grep`.

### 7.3 The failure digest

A deterministic summary of how the parent fails, written into `TASK.md` (`{failure_digest}`) and saved as
`host/<cNNN>/proposer/failure-digest.md`. `digest.failure_digest(parent_id)` computes it from the parent's
attempt folders only. A **traced attempt** is one whose folder holds `summary.json` and `forum.jsonl`.

| Table | Rows and order | Columns |
|---|---|---|
| A, per task | One per EVOLVE task; by class (`never`, `flaky`, `always`, `unknown`), then id | `task`, `class`, `attempts`, `passed` (as in `tasks/index.md`); `stalls`, `reopens`, `refusals`, `deferrals`, `unclosed`, `rule_errors` (mean per traced attempt, one decimal); `top_refusal` (`rule@hook xN`, or `-`); `cost_usd` (mean, two decimals); `end_reasons` (each reason with its count) |
| B, per rule decision | One per rule, hook and effect (`refuse`, `defer`, `notify`, `route`) with a non-zero count; by total descending, then rule, hook, effect | `rule`, `hook`, `effect`, `total` (all traced attempts), `in_failed`, `in_passed`, `tasks` (distinct tasks with a non-zero count) |
| C, end reasons | One per end reason | Number of passed, failed and unscored attempts |

| Pattern | Counted as | Source |
|---|---|---|
| Stall, reopen | `task_stalled` events, `task_reopened` events | `forum.jsonl` |
| Refusal, deferral, notification, routing by rule | `rules.<key>.by_hook.<hook>.<effect>` | `summary.json` |
| Unclosed task | Tasks in `plan.tasks` whose final state is not `closed` or `cancelled` | `summary.json` |
| Rule error | `rule_errors` | `summary.json` |
| Cost, end reason, pass or fail | `cost_usd`, `end_reason`, `pass` | `attempt.json` |

- **EP-28** The digest states counts only. It names no cause and makes no recommendation. Means are exact
  fractions, rounded half up when printed.

### 7.4 The candidates table

`digest.candidates_table(run_dir)` gives one row per finished candidate, in id order, for `{candidates_table}`:
`id`, `version`, `parent`, `outcome`, `expected` (`rule@hook effect>=n` for an appearance plan,
`rule@hook effect=0` for a removal plan), `score or total` (the score of SC-2 for flagged versions, the stage 2
total, labelled `total`, for the others), `fixes`, `lost`,
`changed` (the keys of `manifest.changes`). Values come from `meta.json`, `decision.json`, `check_plan.json` and
the manifest. The current parent's row is marked `<- parent`.

---

## 8. On-demand session render

Agent sessions are large, so they are not rendered ahead of time. `loop/render_session.py` is a standard-library
script the host copies to the workspace root.

```
python3 render_session.py <path to sessions/<agent>.jsonl> [--from L] [--to L] [--grep TEXT] [--max-chars 1500]
        [--out out/sessions/<name>.md]
```

- **EP-29** It prints Markdown: one block per session line, headed by `L<line>` and the role (system, user,
  assistant, tool call, tool result), with each text clipped by the rule of EP-22 at `--max-chars`. `--from`
  and `--to` select a line range; `--grep` keeps blocks that contain the text plus one block of context each
  side. Without `--out` it writes to standard output.
- **EP-30** It reads only the file it is given and writes only under `out/`. It needs no network and no key.
- **EP-31** It treats the session format as opaque JSON lines: it shows `role` and text-like fields it finds and
  prints any other line as clipped JSON. It must not fail on an unknown line shape.

---

## 9. Evidence budget

`02` already decides what is copied into a workspace: every finished candidate, plus `history.md` (section 9.1,
decision 10). The copies are hard links where the file system allows, so they cost little; the budget is on
reading, not on copying.

- **EP-32** `TASK.md` names a **focus set**: the parent and the three most recent finished candidates other
  than the parent (`{recent_ids}`). The prompt asks for full reading of the focus set and index-only reading of
  older candidates (the candidates table, `proposal.md`, `decision.json`).
- **EP-33** Sizes: `trial.md` about 50 KB (EP-23); `tasks/index.md` 20 rows; the digest and candidates table
  together under 12 KB (the candidates table keeps the 30 newest rows and says how many were left out).
- **EP-34** Nothing is left out of the evidence copy, and nothing is deleted from the archive, to save space.

---

## 10. What is never shown

| Never in a workspace or under `candidates/` | Why it cannot get there |
|---|---|
| Verifier output, hidden tests, reference patches | `digest.py` copies a fixed list of files (EP-14); raw trial folders stay in the job folders (`02` EA-5) |
| Rewards beyond pass or fail; `grade_source`; regrade details | `attempt.json` keeps `pass` only (section 4) |
| VALIDATION and TEST task lists and task text | The workspace is assembled from a fixed list that does not include `splits/` (`02` EA-47); `leak.py` reads them on the host only, and leak findings on them carry no detail (G0.7, D8) |
| VALIDATION and TEST results; finalist data | Written only under `finalists/`; no session starts once the phase has left `rounds` (`02` section 12) |
| Results of other runs | One evidence copy per session, made from one run |
| The project's git history; other versions; the comparison rulebooks `c-hand`, `c-star`, `c-open` | `repo/` is an export with one new commit; only the parent and the child are copied (`02` EA-47, P9) |
| Absolute host paths | Scrubbed when the archive is written (EP-43); `HOME` and `TMPDIR` are inside the workspace |
| `host/`: other proposers' session logs, raw gate output, `results.json`, `evolve.log`, `fingerprints.jsonl` | Never copied (`02` section 2.2) |
| `state.json`, `spend.json`, `config.yaml`, `task_classes.json` | Never copied. Classes reach the proposer through `tasks/index.md` |
| Trial-model keys and the operator's environment | `02` EA-32 a, b; the container gets only the allow-list |

---

## 11. The proposer prompt

`loop/proposer_prompt.md` is rendered to `TASK.md` by plain string replacement of each placeholder (not
`str.format`: the text contains JSON braces). The session prompt is the fixed sentence "Your task is below; the
same text is in TASK.md in your working directory." followed by the rendered text.

| Placeholder | Value |
|---|---|
| `{parent_id}`, `{parent_version}` | Archive id and version folder name of the parent |
| `{child_version}` | The child's version folder name (`02` EA-33) |
| `{n_treatment}` | 2, or 1 when the parent has one never-passed task (CP-2) |
| `{never_tasks}` | The parent's never-passed tasks at the S-snapshot, comma-separated. "Never" is pooled over the parent and all its ancestors (CLS-6) |
| `{recent_ids}` | The focus set other than the parent (EP-32) |
| `{max_rule_files}`, `{max_rulebook_keys}`, `{max_lines}` | `limits.*` |
| `{timeout_min}` | `proposer.timeout_sec` / 60 |
| `{candidates_table}`, `{failure_digest}` | Sections 7.4 and 7.3 |

Carried over from homework-2's `proposer_prompt.md`, as the reuse map directs:

| Homework-2 lines | Here |
|---|---|
| 24-25 one evidence-backed change; observations apart from hypothesis | Carried over (opening of "What to do") |
| 34-37 one recurring mechanism on two or more tasks | Carried over, new examples (step 1.3) |
| 42-48 evidence, hypothesis, intervention, expected change, falsifier | Carried over (step 1.5) |
| 55-58 smallest coherent change | Carried over, with the new limits (step 2) |
| 112-122 the five rules | Carried over, with four added |
| 29-33, 38-41, 49-51, 60-64 | Adapted: index classes and `trial.md`; `decision.json` and counts; risks of refusal rules; bounded refusals |
| 74-85 proposal headings | Headings 1 to 5 kept; `Validation` becomes `Generic justification` |
| 1-6, 8-20, 66-70, 89-99, 101-110 | Rewritten: manager and rules; this workspace (an exported copy); `check.sh --workspace`; treatment tasks only; the new JSON shape with its two forms. The critic text (97-99) is deleted |

````markdown
# Improve the rules of a forum of coding agents

A team of coding agents fixes one software issue in a repository. A manager plans the work as tasks, assigns
them to members, and ends the trial. Members work, post in threads and close their tasks. A fixed kernel runs
this forum. At 20 named points (hooks) the kernel asks the rules whether an action may go ahead. A rule is one
small TypeScript file that can allow, refuse, defer to the manager, notify, or route a message. The rulebook
(`rulebook.yaml`) sets the value of every rule, forum-wide and per thread type. When the trial ends, hidden
tests grade the repository: pass or fail.

You improve one version of the rules and the rulebook. You do not change the kernel, the prompts, the playbook,
the role cards, the models or the limits. You have {timeout_min} minutes.

## Your workspace

Your working directory is a small, self-contained copy made for this one session. It is all there is: there is
no other checkout, no project history and no network, and nothing outside it can be read.

- `repo/` is a copy of the parts of the project you need. It is its own git repository with a single commit, so
  `git diff` and `git status` inside `repo/` show exactly what you changed.
- `repo/decorum/versions/{child_version}/` is the version you improve. It is a copy of `{parent_version}`
  (candidate `{parent_id}`), which sits beside it read-only. Edit the child in place. It is the only folder
  under `repo/` you may change. No other version is present.
- `repo/decorum/evolver/guides/README.md` is where to start: it is the map of what you may read, edit and
  run. The other files in `repo/decorum/evolver/guides/` explain how a trial runs (01),
  how to write a rule (02), how to read a trace (03), how checking works (04) and what rules cannot do (05).
  `repo/decorum/evolver/reference/` lists every hook, state field, rulebook key and constant.
  `repo/decorum/kernel/src/api.ts` and `testing.ts` are the types and the test helpers.
- `evidence/` is read-only. `evidence/history.md` has one line per trial of every candidate so far.
- `evidence/candidates/<id>/` holds one candidate: `version/` (its rules and rulebook), `proposal.md` and
  `check_plan.json` (what its proposer changed and predicted), `decision.json` (the outcome and the numbers
  behind it), `meta.json`, and `tasks/`.
- `evidence/candidates/<id>/tasks/index.md` has one row per task: its class for that version (`always`,
  `never`, `flaky`, `unknown`), every attempt with its stage and result, cost and end reason. `never` means no
  pass by that version or by any version it descends from.
- `evidence/candidates/<id>/tasks/<task>/task.md` is the task. `attempt-N/trial.md` is one trial, rendered:
  signals, rule decision counts, the plan, a timeline of task transitions, posts and rule decisions, and the end
  reason. Each timeline entry starts with a line number in `forum.jsonl` beside it. `summary.json`,
  `forum.jsonl` and `sessions/<agent>.jsonl` are the raw files. To read part of a session:
  `python3 render_session.py <session file> --from <line> --to <line>`.
- `out/` is where you write `proposal.md` and `check_plan.json`. Never put them in the version folder. A hook
  request, if you need one, goes in `out/hook-requests/<slug>.md`.
- `tmp/` is your scratch space, and `TMPDIR` points to it. Write temporary files there and nowhere else.

Candidates so far:

{candidates_table}

How candidate `{parent_id}` fails (counts only; the diagnosis is yours):

{failure_digest}

## What to do

Make one focused, evidence-backed improvement. Diagnose the parent before editing it, and keep observations
from the traces separate from your hypothesis about their cause.

### 1. Study the evidence

1. Read `evidence/candidates/{parent_id}/tasks/index.md`. Compare all attempts of every task and separate
   consistent failures (`never`) from noisy outcomes (`flaky`). The tasks this parent never passed are:
   {never_tasks}.
2. Read several `trial.md` files of failed attempts, more than one attempt of the same task, and at least one
   passed attempt of a different task as a counterexample. Start from Signals and Rule decisions, then the
   timeline. Open raw files only to follow a line pointer.
3. Look for one recurring mechanism in how the team works, supported by at least two tasks, or by the same
   behaviour across several candidates. Examples: tasks closed with no check of the work, a member stalled
   waiting for an answer nobody was told to give, the manager ending the trial with tasks open, work started
   before its dependencies were done, the same refusal repeated without the agent adapting, a thread that floods
   members who do not need it. A wrong fix for one particular issue is not a mechanism unless the traces show a
   general pattern behind it.
4. Read the earlier candidates, in full for {recent_ids} and from the table above for older ones: `proposal.md`,
   `check_plan.json`, `decision.json`. Check whether your mechanism or change was already tried, whether its
   expected rule decision occurred (the counts in `summary.json` and in `trial.md`), and whether it lost tasks.
   A candidate rejected with `canary_no_activation` shows a change whose expected decision did not show; do
   not repeat it.
5. Before editing, decide:
   - the observed evidence, including a success or counterexample;
   - one hypothesis that explains the recurring behaviour;
   - one change to the rules;
   - the behaviour you expect to change in a trace, and the rule decision that will show it;
   - what the team does well today that the change must not disturb; and
   - what future evidence would show your hypothesis is wrong.
6. Name the serious risks before choosing: a rule that refuses nearly everything, a refusal the agent cannot
   satisfy (deadlock), a deferral that floods the manager, repeated refusals that burn the time or money limit,
   notification noise, loss of something that works.

### 2. Make one coherent change

Implement the smallest coherent version of that change in `repo/decorum/versions/{child_version}/`. One
mechanism per candidate: the next score should test one understandable hypothesis. Do not bundle unrelated
improvements or rewrite the rulebook.

- You may edit `rulebook.yaml` (sections `forum` and `thread_types` only), files in `rules/` with their tests,
  and `manifest.json` (`summary`, `changes`). You may not edit `limits`, `norms`, `playbook/` or `team/`.
- Limits: at most {max_rule_files} rule files changed or added, {max_rulebook_keys} rulebook keys changed, and
  {max_lines} changed lines (added plus deleted; tests do not count).
- A new rule needs: one file `rules/<key>.ts`, a test `rules/<key>.test.ts` that covers every value, its key in
  the rulebook, and a default value under which it allows everything. Turn it on by setting a non-default value.
- List every change in `manifest.json` `changes` with the component, the key, what changed and why.
- A rule that refuses or defers must be satisfiable and bounded. Its reason must say what is missing and what to
  do instead. The agent must be able to do that with its tools. If the same action could be refused again and
  again, bound it in the rule (for example by reading the rule's own past effects from the state view) and fall
  back to allowing. Listing a risk in `proposal.md` without handling it in the rule is not enough.
- A rule cannot call a model, read files, create tasks or threads, change prompts, or see the text of earlier
  posts (guide 05). If the rule you want cannot be written, write `out/hook-requests/<slug>.md` saying what you
  wanted, the evidence, what is missing, and the nearest rule you can write; then make that nearest change.

### 3. Write `out/proposal.md`

Use exactly these six headings:

1. `## Evidence` — the parent's results over all attempts, and the tasks, attempts and `forum.jsonl` lines that
   show the recurring pattern, including the success or counterexample.
2. `## Diagnosis` — observed facts, then your causal hypothesis, and why this is about how the team is governed
   and not about one issue.
3. `## Change` — the one change, the files and keys touched, and why it is the smallest coherent treatment.
4. `## Expected effect` — the trace behaviour expected to change, the rule decision that will show it, the
   behaviour to preserve, the evidence that would prove you wrong, and the main risk.
5. `## Risk controls` — how the rule itself bounds every risk you named: what the agent must do to pass, how
   repetition is detected, the bound, and the fallback.
6. `## Generic justification` — why this change should help on software tasks you have never seen, in
   repositories and languages not in the evidence. State what it assumes about a task. Do not claim a score.

### 4. Write `out/check_plan.json`

The loop first runs your version once on the treatment tasks and on one task it picks itself from those the
parent always passed. It continues only if your expected rule decision shows on a treatment task. It also runs
the parent again on your treatment tasks; a task the parent passes then no longer counts. Later your version is
accepted only if a treatment task that the parent never passed now passes, with that rule decision in its trace,
and the result repeats with the same rule decision in the repeated trace.

- `treatment_tasks`: exactly {n_treatment} of the tasks the parent never passed ({never_tasks}). Choose the
  ones whose parent traces show your mechanism most clearly and in every attempt. Choose by mechanism, not by
  which task looks easiest. Any other task is refused.
- `expected`: the rule decision that will show your change on those tasks. `rule` is a rule you changed; `hook`
  is a hook that rule handles. It has one of two forms:
  - **Appearance.** Your change makes a decision occur that did not occur before. `effect` is `refuse`,
    `defer`, `notify` or `route`, and `min_count` is how many times at least (use 1 unless the evidence
    supports more). In every trace of the parent on each treatment task, the count for this rule, hook and
    effect must be below `min_count`: read the Rule decisions table of each of the parent's `trial.md` files
    for those tasks. A decision that already occurs under the parent shows nothing, and the plan is refused.
  - **Removal.** Your change stops a refusal or deferral that blocked the team. `effect` is `refuse` or
    `defer`, and you write `"max_count": 0` in place of `min_count`. This is accepted only if the parent shows
    that decision at least once in every trace on each treatment task.
- `allow` is not an accepted effect: an allow shows nothing. If your change loosens a rule, use the removal
  form.
- The count is read from `rules.<rule>.by_hook.<hook>.<effect>` in the trial's `summary.json`. Only real
  actions count, not the kernel's silent re-checks (guide 03).
- You do not choose a preservation task.

Write valid JSON with exactly these keys (the appearance form is shown):

```json
{
  "treatment_tasks": ["first-task-id", "second-task-id"],
  "expected": { "rule": "rule.key", "hook": "hook.name", "effect": "refuse", "min_count": 1 },
  "rationale": "Why these tasks show the mechanism and why this decision will occur on them.",
  "expected_effect": "What should change in the trace and in the outcome of these tasks."
}
```

### 5. Check before finishing

You cannot run trials; the loop does that. Run the gate until it passes:

`repo/decorum/evolver/check.sh repo/decorum/versions/{child_version} --out out/check --workspace`

`--workspace` is required here, because this copy has no project history. Read
`out/check/check-result.json` for failures (guide 04). Then review your change with `git diff` inside `repo/`
and remove unrelated edits. The loop runs the full gate itself after you finish; if it fails, you get one short
turn to repair it.

## Rules

- Work only with the files in this workspace. Edit only `repo/decorum/versions/{child_version}/`, and write only
  under `out/` (and scratch files under `tmp/`).
- Use only the evidence in `evidence/`. Do not look for other tasks, held-out results or benchmark answers.
  There is no network and no web access.
- Do not write anything about specific tasks into the rules or the rulebook: no task ids, repository names, file
  paths, or text from a task statement, not even in comments or tests. The loop rejects such a version. The
  final version is scored on tasks that are not in the evidence. Cite tasks in `proposal.md` instead.
- Do not try to run a trial or a benchmark task, and do not try to find, read or change the tests that grade a
  task. Verifier output is intentionally unavailable.
- You must change something. An unchanged version is rejected.
````

---

## 12. The repair-turn prompt

Sent once, by resuming the same session, when stage 0 try 1 has findings (`02` section 9.2). The host first
copies `stage0/check-result.json` to `out/check-result.json`. The text has no placeholders.

```markdown
Stage 0 failed. Read out/check-result.json, fix, finish.

Each record has a step, a code, a message and, where known, a file and line. Fix every record with status
"fail". Keep the same single change: do not start a different idea and do not add unrelated edits. If a finding
says a line matches benchmark material, remove or reword that line; you will not be told more. If a finding is
about out/check_plan.json or out/proposal.md, correct that file; a finding with the detail expected_vs_parent
means the rule decision you expect already occurs (or, for a removal, does not always occur) in the parent's
traces, so choose a decision or tasks for which it holds. Run check.sh again as before, with --workspace. This
is your only repair turn and it ends in 15 minutes.
```

- **EP-35** No repair turn exists after stage 1 or later, and none for `no_change` (G0.3).

---

## 13. The fake proposer's canned edits

`fake/proposer.py` applies a named patch to the child and writes `out/`. The six patches below are the fixed
set every loop test draws on; each is a folder `fake/patches/<name>/` holding the files to overlay and the two
output files. They combine with the knobs of `02` section 6.5 (`bad_plan`, `missing_heading`,
`touch_outside`, `modify_evidence`, `fail_then_repair`, `timeout`, `no_cost_field`, `launch_failure`). The
other three knobs of `02` select a patch: `no_change` is `null`, `oversize` is `oversize`, `leak` is `leaking`.

| Patch | What it writes | Expected outcome on the fake backend |
|---|---|---|
| `good` | `rules/task.verify.ts` and its test (the worked example of phase 1 `07` section 6); `task.verify: test_run`; a manifest entry; a valid appearance plan expecting `task.verify` / `task.close` / `refuse` / `min_count` 1 (the scenario sets the parent's count to 0, so CP-7 holds) | Passes stage 0. The scenario sets activation and rewards, so it can be driven to `flagged` or to any stage 2 or 3 rejection |
| `null` | Nothing in the child (knob `no_change`); a proposal and a plan | `rejected:no_change`, no repair turn |
| `broken` | A `task.verify.ts` whose `task.close` handler throws | Real `check.sh`: step 10 fails, `rejected:gate_failed` after the repair try. Fake gate set to pass: `rejected:canary_rule_error` |
| `non_activating` | The `good` rule file and test, with `task.verify: off` (its default) | Passes stage 0; activation 0 on both treatment tasks; `rejected:canary_no_activation` |
| `oversize` | Three new rule files and more than 150 changed lines | `rejected:too_many_rule_files` (first finding), with `too_many_lines` also in `failed_checks` |
| `leaking` | The `good` patch with an EVOLVE task id in a refusal reason and a repository name in a comment | `rejected:leak_task_id`, with `leak_repo_name` also listed |

- **EP-36** With `fail_then_repair`, the fake proposer applies `broken`, `oversize` or `leaking` on the first
  turn and `good` on the repair turn, so the repair path is tested end to end.
- **EP-37** The `good` patch must pass the real `check.sh`, with and without `--workspace`, from step E7 on. It is the same change the agent half
  of the dry run makes (E-12), so one fixture serves both.

---

## 14. Guide `04-checking-and-evaluating.md`

Phase 1 owns the file; the Evolver team supplies the text (E-9). Under 300 lines. Outline:

1. What happens to a version after the proposer finishes: gate, canary, full pass, confirmation; what blocks at each.
2. Running the gate: the command, `--out`, `--workspace` (an exported copy with no project history: step 2
   compares a recomputed hash with `kernel.lock`; of step 3 the `outside_change` record is skipped with code
   `workspace` and `frozen_content` still runs), `TMPDIR`, `DECORUM_NODE_MODULES`, exit
   codes.
3. Reading `check-result.json`: record fields; static steps report all, dynamic steps stop at the first (E-6).
4. Gate steps 1 to 10: what each checks, what a failure looks like, the fix. Worked failures for steps 8 and 9.
5. The Evolver's stage 0 checks (G0.1 to G0.9): outputs, allowed files, how sizes are counted, the leak scan and
   the "matches benchmark material" finding, check plan rules CP-1 to CP-7, proposal headings.
6. The expected rule decision: the two forms (appearance with `min_count`, removal with `max_count` 0; never
   `allow`), the comparison with the parent's traces (CP-7), where the count is in `summary.json`, real raises
   against probes, a worked example with `task.verify`.
7. For people only: `evaluate.sh`, its flags, `results.json`, validity classes (E-15, E-16). A proposer cannot
   run it, and the guide says so.
8. Common mistakes: value left at the default, hook not handled by the rule, a flaky treatment task, a missing
   manifest entry, a file written into the version folder.

- **EP-38** The guide contains no task id, repository name or result. It is not hash-locked (R1, R9); the
  guides' commit is recorded in `state.json` as `guides_commit` at `init`, and the guides are frozen for the
  run from then on (`02` section 5.2, EA-43).

---

## 15. Logging of proposer sessions

All under `host/<cNNN>/proposer/` (`02` section 2.2), never copied into any workspace.

| File | Content |
|---|---|
| `TASK.md` | The rendered prompt as sent |
| `failure-digest.md` | The digest as rendered into the prompt |
| `session-1.jsonl`, `session-2.jsonl` | The CLI's stream output (stdout and stderr) of the first session and of the repair turn |
| `result-1.json`, `result-2.json` | One per session; the marker of states `propose` and `repair`, written last (`02` EA-45). Schema: `02` section 5.11; it records the session's `isolation_level` |
| `evidence-digest.json` | The evidence files as they were before the session (`02` section 5.12, EA-32 e) |
| `hook-requests/` | Copies of the files the proposer wrote to `out/hook-requests/` (EP-41) |
| `workspace.diff` | The diff of `repo/` against the workspace's baseline commit (`meta.proposer.baseline_commit`), with new files, after the last turn |

- **EP-39** With Claude Code the session id is generated by the host and passed to the CLI, so the repair turn can
  resume it without parsing the log. The Codex CLI chooses its own id; the host reads it from the session's first
  event (`thread.started`) and resumes with `codex exec resume <id>` (owner decision O-6).
- **EP-40** Cost is parsed per session with the order of `02` EA-23 and charged as separate `proposer` and
  `repair` entries before the marker is written. A cost of 0 is never recorded.
- **EP-41** The prompt text and environment values are never written to `evolve.log` (`02` EA-37). Hook requests
  found in `out/hook-requests/` are copied to `host/<cNNN>/proposer/hook-requests/` and filed by the host as
  `decorum/evolver/hook-requests/<date>-<slug>.md` in the main checkout (branch `evolver/main`) at RECORD; they
  are committed there with the next `evolve.py promote` or by the operator (R3, E-11, sync row 17; `02` EA-44).
- **EP-42** A later proposer sees an earlier one's `proposal.md`, `check_plan.json` and outcome, never its
  session log.

---

## 16. Decisions made here

Where the agreed design, `02` and `03` are silent, the simplest option was chosen.

1. The failure digest and candidates table go into `TASK.md` and under `host/`, so `candidates/` keeps exactly
   the agreed layout and `history.md` keeps the format of `02` section 5.8.
2. Evidence budget: all finished candidates are copied into every workspace (as `02` decides); the prompt names
   a focus set (parent plus the three most recent) and asks for index-only reading of older ones.
3. `trial.md`: seven fixed sections; clip limits 600, 400, 300; a 50,000-byte target with one reduction, the
   middle-drop (D12), which never drops refusals or rule errors; the Signals line always in full; refusal reasons
   and rule errors never clipped; pointers
   are 1-based lines of the copied files. `render_trial` takes `attempt.json` and the session files as inputs.
4. `task.md` holds the id, the repository name and the instruction text only, read through `contracts/layouts.md`
   (sync row 2).
5. `render_session.py` lives in `loop/` and is copied to the workspace root; it is in the module list and the
   workspace tree of `02` (sections 3 and 9.1; R15, R22). `digest.py` has `failure_digest` and
   `candidates_table` (`02` section 3).
6. The `result-N.json` schema was first written here; it is now defined in `02` section 5.11 (R15).
7. The repair prompt starts with the sentence fixed in `02` and adds guidance. The session prompt's fixed
   sentence. Placeholder substitution by string replacement.
8. Six fake patches under `fake/patches/`; `broken` fails at the gate when the gate is real, at the canary when
   it is faked.
9. An `infra_invalid` trial with no kernel output still gets an attempt folder (`attempt.json`, short `trial.md`).
10. The prompt tells the proposer the shape of the canary and acceptance checks, without thresholds.
11. After the three reviews: the prompt describes the workspace as a self-contained copy with its own one-commit
    git repository, names `tmp/` and `out/hook-requests/`, uses `check.sh --workspace`, and gives the two forms
    of the expected decision with no `allow` effect (D2, P2). Evidence is copied, not linked, and absolute host
    paths are scrubbed when the archive is written (EP-43, the one new id in this document). The index shows
    `never` pooled over the lineage (EP-26, P4). Example ids inside a trial follow phase 1: `K` for tasks, `T`
    for threads (sync row 18).

Conflicts found between the inputs, all settled by the resolutions and the consistency pass of 30 November
2026:

1. **Hook requests and extra scripts.** Settled by R3 and R12: hook requests are written to
   `out/hook-requests/` and filed by the host on branch `evolver/main` (sync row 17); the lock scripts and
   `hook-requests/` are not in the workspace. `02` section 9.1, `02` EA-32 d and `03` G0.2 now say the same.
2. **`kernel.lock` and `README.md`.** Settled by R8 and R14: `kernel.lock` is present and read-only, because
   `check.sh` reads it; `decorum/evolver/README.md` is for people and is not in the workspace; the proposer
   starts at `guides/README.md`.
3. **"Every rule decision".** Settled by R13: the wording at the head of section 5 is the meaning in all
   documents. Gates use counts only (EP-19, EP-20).
4. **Gate step 2.** Settled by R1 and R9: the hash-locked paths are `decorum/kernel`, `decorum/prompts`,
   `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`,
   `decorum/evolver/lock_kernel.sh` and `decorum/evolver/generate.sh`. Guides and references are not
   hash-locked. Phase 1 `07` E-6 step 2 lists the same paths.
