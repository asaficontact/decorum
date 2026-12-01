# 03 — Gates, selection and acceptance

Status: draft for implementation · Phase 2 (Evolver) · Normative.
Read after `02-architecture.md`, which defines every file, schema, command and configuration key named here. Step ids: `CLS-` (task classes),
`SC-` (scores), `SEL-` (parent selection), `G0.` to `G3.` (stages), `CP-` (check plan), `PRES-`, `SENT-`,
`ACC-` (acceptance), `SIM-` (simulation). Tests cite these ids. All of this is host code in `select.py` and `gates.py`: pure,
deterministic, no model. Phase 1 ids (`E-`, `TR-`, `V-`, `H-`, `F-`, `R-`) are as amended at the contract freeze.
`D1` to `D12` and `P1` to `P12` are the decisions on the three independent reviews; "sync row n" is a row of the
phase 1 sync review. Algorithms are defined here and only here; schemas only in `02`.

Words: a **pass** is one run over all tasks of a split; an **attempt** is one trial of one task (sync row 18).

Task ids and numbers in the examples are placeholders.

---

## 1. Attempts, task classes and scores

An **attempt** is one trial of one version on one EVOLVE task (`attempt.json`). From `results.json` (E-16):

| `validity` | Counts as | Scored |
|---|---|---|
| `valid`, reward 1 | pass | yes |
| `valid`, reward 0 | fail | yes |
| `rule_invalid` | fail (a broken rule cannot remove a hard task) | yes |
| `infra_invalid` (after the one retry) | nothing | no |

- **CLS-1** The **scored attempts** of version `v` on task `t` are all its attempts on `t` with `scored: true`, at
  any stage (`noise`, `canary`, `full`, `confirm`, `sentinel`, `fresh`). `k` is their number, `s` the passes.
- **CLS-2** Class of `t` for `v`:

  | Condition | Class |
  |---|---|
  | `k < 2` | `unknown` |
  | `s = k` | `always` ("`v` always passed `t`") |
  | `s = 0` | `never` ("`v` never passed `t`": 0 of `k`) |
  | otherwise | `flaky` |

- **CLS-3** Classes are recomputed from the attempt files every time they are needed. They are never stored as
  truth. As attempts accumulate a task can move from `unknown` to any class and from `always` or `never` to
  `flaky`. It can never leave `flaky`.
- **CLS-4** For `c000` the first classes come from the noise run (5 one-pass calls; 3 in the pilot):
  `always` = 5/5, `never` = 0/5, the rest `flaky`. `task_classes.json` freezes that picture for the report.
- **CLS-5** A round uses two snapshots of the parent's classes. The **S-snapshot** is taken at SELECT and used for
  CP-3, PRES-1 and SENT-2. The **D-snapshot** is taken when stage 2 has ended (after sentinels and any
  parent re-run are collected) and used for ACC-1 to ACC-4. Both are recorded (`meta.json` `s_snapshot`,
  `decision.json` `parent`).
- **CLS-6 "Never passed" is pooled over the lineage (P4).** Wherever a rule speaks of a task the parent never
  passed (CP-3, SEL-4, the fix of ACC-2, the prompt's list), `never` means: zero passes among all scored
  attempts on `t` of the parent **and of every ancestor of the parent** back to `c000`, at any stage, with at
  least 2 such attempts. In both snapshots, and in `tasks/index.md`, a task that is `never` by the version's own
  attempts but that an ancestor passed at least once is `flaky`; a task that is `unknown` by the version's own
  attempts and has no pass in the lineage is `never` once the pooled attempts number 2 or more. `always` is not
  pooled: it uses the version's own attempts only. For `c000` pooled and own classes are the same.
- **SC-1** A **score attempt** of `v` is an attempt of a pass that was bought to measure `v`, not to select it
  (P6): stage `noise` (the base's noise passes), stage `fresh` (a flagged version's fresh passes), and a drift
  re-run of `v` as a parent (stage `full` with `for_candidate` set, G2.7), which is an unselected full pass.
  The candidate's own stage 2 pass (stage `full`, `for_candidate` null) is the pass that selected it: it is
  evidence, never score. `r_v(t)` = passes / scored, over the score attempts of `v` on `t`.
- **SC-2** **Version score** `score(v)` = sum of `r_v(t)` over the 20 EVOLVE tasks. When every score trial is
  scored, this equals the mean of the per-pass totals over the score passes: the fresh passes only for a flagged
  version, the noise passes for the base (plus any drift re-run of either). When a trial is unscored the two
  differ, and the sum of `r_v(t)` is normative. Canary, confirm, sentinel and stage 2 attempts
  never enter a score; classes still use every scored attempt (CLS-1). Scores are kept as exact fractions
  (`fractions.Fraction`). **Scored on what it has:** while a flagged version has no score attempt on a task `t`
  (its fresh pass is pending, failed or stopped part-way, `02` EA-51), `r_v(t)` falls back to its stage 2 trial
  of `t`, and 0 if that is unscored too; such a score is provisional and is shown with the mark `*` in `status`
  and in the candidates table.
- **SC-3** **Parent mean on a task set** `S`: `mean_p(S)` = sum of `r_p(t)` for `t` in `S`. With `S` = all tasks
  it is `score(p)`.

Example. `c000`, five noise passes with totals 13, 14, 14, 14, 13 and two unscored trials: 11 tasks `11111`, 4
`00000`, `qute-h8` `11-01`, `navi-p4` `1-000` and three tasks with 3 passes of 5, so `score` = 11 + 0.75 + 0.25 +
3 x 0.6 = 13.8 (the mean of the totals, 13.6, would count the unscored trials as fails). Task `flipt-a1` has
pattern `00000`: `never`. Task `qute-h8` has `11-01` (one infra error): `k = 4`, `s = 3`, `flaky`, `r = 0.75`. Later a
sentinel trial of `c000` on `vuls-c3` (`11111`) fails: `k = 6`, `s = 5`, so `vuls-c3` becomes `flaky` for `c000`,
while `r` and the score do not change. Candidate `c004` (parent `c000`) is flagged with a stage 2 total of 15;
its fresh pass totals 14, so `score(c004)` = 14, not 14.5. On task `ol-j9` `c004` has two scored attempts,
both failed (own class `never`), and `c000` has `00000`: pooled 0 of 7, `never`. On task `caddy-m2` `c004` failed
twice but `c000` has `00100`: an ancestor passed it, so for `c004` it is `flaky` and cannot be a treatment task.

---

## 2. Parent selection

```
select_parent(flagged, candidates):
  SEL-1  pool    = flagged versions (c000 and every candidate with status flagged)
  SEL-2  order   = pool sorted by (score descending, children ascending, id ascending)
         top     = order[0]
  SEL-3  judged(v)    = children of v that are flagged or were rejected at stage 1 or later
         stalled(v)   = judged(v) has >= 2 members and the 2 with the highest ids are both rejected
  SEL-4  exhausted(v) = v has no task of class never (S-snapshot; pooled, CLS-6)
  SEL-5  if not stalled(top) and not exhausted(top): return top                       # reason "top"
         for v in order[1:]:
             if score(v) >= score(top) - 1.0 and not stalled(v) and not exhausted(v): return v   # "top_stalled"
         if not exhausted(top): return top                                            # "all_stalled"
         for v in order[1:]:
             if not exhausted(v): return v                                            # "top_exhausted"
  SEL-6  return none: the run stops with stop.reason "no_never_tasks"
```

- **Children** of `v` are the candidates with `parent = v` and status `rejected` or `flagged`. Void candidates
  and the candidate in progress are not children: they do not count in SEL-2 or SEL-3.
- **Only stage 1 or later rejections count toward a stall (P12).** A child rejected at stage 0 (any G0 code,
  `no_change` included) never reached a trial; it says the proposer failed, not that the parent is hard to
  improve. It is still a child for the tie-break of SEL-2, but SEL-3 skips it.
- "Within 1.0 task" is inclusive: `score(v) >= score(top) - 1.0`.
- `score` is SC-2: fresh passes only for a flagged version, noise passes for the base. A flagged version whose
  fresh pass is pending or failed is in the pool with its provisional score. Before SEL-1 the host retries a
  pending fresh pass once (`02` EA-51).
- The proposer never chooses. `meta.selection` records `top`, the stalled and exhausted versions passed over, and
  the reason string.
- No round starts while a hold is set (`02` EA-46).

Example. Flagged: `c000` (13.8; children `c001` rejected, `c002` flagged, `c003` rejected, `c005` rejected,
`c007` flagged), `c002` (14.5; children `c004` rejected, `c006` rejected), `c007` (14.0; no children). Order: `c002`, `c007`,
`c000`. `c004` was `rejected:below_parent_mean` and `c006` `rejected:canary_no_activation`: both stage 1 or
later, so `c002` is stalled. `c007`: 14.0 >= 13.5 and not stalled, so the parent is `c007`, reason
`top_stalled`. Had `c006` been `void:infra_broken`, or `rejected:gate_failed` (stage 0), `judged(c002)` would
have one member and `c002` would not be stalled.

---

## 3. Stage 0: free checks

All checks run and every finding is reported, so the one repair turn sees everything. The one exception is G0.3,
which ends the round at once. If try 1 has findings, the
proposer gets one repair turn (`02` section 9.2) and the checks run again; findings on try 2 reject the
candidate. The reject reason is the code of the first finding in the order below.

| Step | Check | Code |
|---|---|---|
| G0.1 | `out/proposal.md` and `out/check_plan.json` exist and are non-empty; the plan parses as JSON | `missing_output` |
| G0.2 | Diff guard (`02` EA-32 e): the diff of the workspace's `repo/` against the baseline commit the host recorded (`meta.proposer.baseline_commit`) shows no changed path outside `decorum/versions/<child>/`, and that commit still exists. This is the check that replaces gate step 3 in a workspace, where `check.sh --workspace` skips it (`02` EA-54). Hook requests are written to `out/hook-requests/` and filed by the host (`02` EA-44); they are not a finding | `outside_child` |
| G0.3 | `hash version` of the child differs from the parent's (V-3). Equal: rejected at once, no repair turn | `no_change` |
| G0.4 | Inside the child, only `rulebook.yaml`, `rules/*.ts`, `rules/*.test.ts` and `manifest.json` differ from the parent (E-1, E-2) | `forbidden_file` |
| G0.5 | Size limits (below) | `too_many_rule_files`, `too_many_rulebook_keys`, `too_many_lines` |
| G0.6 | The host runs the full `check.sh` (without `--workspace`) on its own copy of the child and it exits 0 (E-6, steps 1 to 10; never `--real-smoke`; `02` section 6.2, EA-54). A gate run the proposer made itself with `--workspace` does not count. The failed steps are copied into the findings | `gate_failed`, `gate_timeout` |
| G0.7 | Leak scan (below) | `leak_task_id`, `leak_repo_name`, `leak_task_text` |
| G0.8 | Check plan valid (CP-1 to CP-7) | `check_plan_invalid` |
| G0.9 | `proposal.md` has exactly these `## ` headings, each followed by non-blank text: Evidence, Diagnosis, Change, Expected effect, Risk controls, Generic justification | `proposal_incomplete` |

`stage0/check-result.json` holds phase 1's records followed by one record per Evolver finding, in the same shape
(`step` is an open string, here the G0 id; `status` is `pass`, `fail` or `skip`; `code` as above; sync row 13).

**G0.5 size limits.** Compare the parent and child folders.

```
rule_files     = number of paths rules/<key>.ts (not *.test.ts) added, deleted or with different bytes       # <= 3
rulebook_keys  = number of changed entries, where an entry is                                                # <= 5
                   forum.<key>                      (added, removed or value differs)
                   thread_types.<type>              (the whole type added or removed: counts 1)
                   thread_types.<type>.<key>        (inside a type present in both; description counts)
changed_lines  = sum over rulebook.yaml and every rules/<key>.ts (not tests, not manifest.json) of           # <= 400
                   deleted lines + inserted lines, from difflib.SequenceMatcher(autojunk=False) opcodes
                   on the files' lines (a new or deleted file counts all its lines)
```

Example: one new rule file of 58 lines, its test of 90 lines, one line changed in `rulebook.yaml` (1 deleted +
1 inserted): `rule_files` 1, `rulebook_keys` 1, `changed_lines` 60. Passes.

**G0.7 leak scan.** Input: the lines the child adds relative to the parent in `rulebook.yaml` and every
`rules/*.ts`, tests included. `manifest.json` and `proposal.md` are not scanned (they may cite evidence).
Corpus: every task of EVOLVE, VALIDATION and TEST. `leak.py` loads the task text of all three splits on the
host, through the dataset text field that `contracts/layouts.md` defines, and never returns held-out text (D8).

```
tokens(x)  = lowercase runs of [a-z0-9_]
G0.7a  a task id appears as a whole-token sequence in an added line             -> leak_task_id
G0.7b  a repository name (owner/name, or name alone) appears as whole tokens,
       unless listed in gates.leak_allow_tokens                                 -> leak_repo_name
G0.7c  any 8 consecutive tokens of an added hunk occur consecutively in
       tokens(task text) of any task                                            -> leak_task_text
```

A finding names the file and line. It names the task only when the task is in EVOLVE; for VALIDATION and TEST
the message is "matches benchmark material" and nothing else, because the finding goes back to the proposer.
Only added lines are scanned, so text inherited from the parent is not flagged again.

**Check plan (G0.8).** `classes` is the parent's S-snapshot. A plan has one of two **forms** (P2), told apart by
which count key `expected` carries:

| Form | `expected` | Meaning |
|---|---|---|
| Appearance | `effect` in `refuse`, `defer`, `notify`, `route`; `min_count` >= 1 | The change makes a rule decision occur on the treatment tasks that did not occur under the parent |
| Removal | `effect` in `refuse`, `defer`; `max_count` 0 | The change makes a refusal or deferral that always occurred under the parent on these tasks stop occurring |

`allow` is not a permitted effect in either form: allows are counted but an allow proves nothing about a change.

```
count(summary, expected)      = summary.rules[expected.rule].by_hook[expected.hook][expected.effect]   # TR-5; a missing key is 0
signature(summary, expected)  = count >= expected.min_count      (appearance)
                                count <= expected.max_count      (removal; max_count is 0)
```

Counts are per handler return, and the fold counts `also_refused` and `also_deferred` (TR-5, sync row 11). Probes are not counted.

| Step | Rule | Detail code |
|---|---|---|
| CP-1 | A JSON object with exactly the keys `treatment_tasks`, `expected`, `rationale`, `expected_effect`; `expected` has exactly `rule`, `hook`, `effect` and one of `min_count`, `max_count` | `shape` |
| CP-2 | `treatment_tasks` is a list of distinct EVOLVE task ids of length `min(2, number of never tasks of the parent)` | `treatment_tasks` |
| CP-3 | Every treatment task has class `never` for the parent, pooled over the parent and all its ancestors (CLS-6). `flaky`, `always` and `unknown` are refused, and the message names the class | `treatment_not_never` |
| CP-4 | `expected.rule` is a key with a rule file `rules/<key>.ts` in the child, and the candidate changed it: the file differs from the parent's, or the key's value differs under `forum` or any thread type | `rule_not_changed` |
| CP-5 | `expected.hook` is one of the 20 hooks and appears as a quoted string in that rule file (appearance: the child's file; removal: the parent's file). Appearance: `expected.effect` is one of `refuse`, `defer`, `notify`, `route` and is accepted by that hook (`loop/hook_effects.json`, table H-1 to H-20), and `min_count` is an integer >= 1. Removal: `expected.effect` is `refuse` or `defer` and is accepted by that hook, and `max_count` is 0. `allow` is refused with a message that says so | `expected` |
| CP-6 | `rationale` and `expected_effect` are non-empty strings of at most 2,000 characters | `text` |
| CP-7 | The expected decision is new against the parent (P2). A **traced parent attempt** on `t` is an attempt of the parent itself (not of an ancestor, which ran other rules) on `t` whose folder holds `summary.json`. Every treatment task must have at least one. Appearance: in every traced parent attempt on each treatment task, `count < min_count`. Removal: in every traced parent attempt on each treatment task, `count >= 1`. The message names the task, the attempt and the count found | `expected_vs_parent` |

Example. Parent `c000`; never tasks `flipt-a1`, `nodebb-b2`, `ol-j9`, `tele-k1`. A plan naming `flipt-a1` and
`qute-h8` fails CP-3 (`qute-h8` is flaky, 3 of 4). A plan with `"effect": "route", "hook": "task.close"` fails
CP-5: `task.close` accepts refuse and defer. A plan with `"effect": "allow"` fails CP-5. A plan expecting
`manager.edits` / `tool.call` / `refuse` / `min_count: 1` on `flipt-a1` fails CP-7 when the parent's traced
attempts on `flipt-a1` already show 2 refusals there: the decision would occur with no change at all. The same
plan with `min_count: 3` passes CP-7 if no parent attempt reached 3.

---

## 4. Stage 1: canary

- **PRES-1 Preservation task.** Picked by the host after stage 0 passes, never by the proposer:

  ```
  A     = sorted(tasks with class always for the parent, S-snapshot)
  i     = int(sha256("<run.seed>:<child id>:preservation").hexdigest(), 16) mod len(A)
  task  = A[i]
  ```

  If `A` is empty, see section 10.
- **G1.1** Tasks = the treatment tasks plus the preservation task (3 trials; 2 if only one never task exists).
- **G1.2** One `evaluate.sh --tasks ... --attempts 1 --retry-infra 1` call (`02` section 6.3; 1 attempt per
  task). Infra-broken call (`02` EA-17): `void:canary_infra`.
- **G1.3** Rule errors: any trial with `validity: rule_invalid`, or `summary.json` `rule_errors > 0`:
  `rejected:canary_rule_error`. This is checked before G1.4.
- **G1.4** Validity: any trial still `infra_invalid` after its retry: `void:canary_infra`. The candidate is not
  blamed and the round does not count as a child.
- **G1.5** Activation, evaluated against the form of the plan. For each treatment task `t`:

  ```
  activation(summary_t, expected) = count(summary_t, expected)                     # section 3
  pass  <=>  signature(summary_t, expected) holds for at least one treatment task t
             appearance: activation >= expected.min_count
             removal:    activation <= expected.max_count (0)
  ```

  Fail: `rejected:canary_no_activation`. The counts and the form are stored in `meta.canary`.
- Task pass or fail does not block, for treatment and preservation tasks alike. The three attempts are recorded
  with stage `canary` and count in the candidate's classes (CLS-1).

Example. Expected `task.verify` / `task.close` / `refuse` / `min_count` 1 (appearance; under the parent the
count is 0 on both tasks, so CP-7 held). `summary.json` of `flipt-a1` has
`rules["task.verify"].by_hook["task.close"] = { evaluations: 5, allow: 3, refuse: 2, ... }`: activation 2.
`nodebb-b2` has no `task.close` entry: 0. One treatment task reaches 1, so the gate passes. Both trials failed
their tasks; that is not checked here.

---

## 5. Stage 2: full pass and parent sentinels

Each round buys 5 trials of the parent beside the candidate's full pass (P5): 2 on the candidate's treatment
tasks and 3 on rotating always-passed tasks.

- **SENT-1 Order.** One order for the whole run: all 20 EVOLVE tasks sorted by
  `sha256("<run.seed>:sentinel:<task>")`. It is fixed once, is the same for every parent, and is a pure
  function of the seed and the task list (D12).
- **SENT-2 Always-sentinels (rotation).** `A` = the parent's always tasks (S-snapshot).
  `n = min(gates.sentinels_always, len(A))` (3). Start at position `cursor = state.sentinel_cursor[parent]`
  (0 at first) of the SENT-1 order and walk forward, wrapping at 20; the sentinels are the first `n` tasks met
  that are in `A`. The new cursor is the position after the last task taken. A task that has left `always` is
  simply not in `A` and is passed over.
- **SENT-3 Treatment sentinels.** The parent also runs once on each of the candidate's treatment tasks
  (`gates.sentinels_treatment`, 2; 1 when the plan has one). If the parent passes one, that task is no longer
  never-passed: in the D-snapshot it is `flaky` (CLS-6), so it cannot count as a fix under ACC-2. The pass is
  recorded in `meta.sentinel.treatment_passes`. A treatment sentinel is never a flip and does not enter the
  drift trigger.
- **G2.1** Pick the sentinels (SENT-2, SENT-3). Before any call starts, write the picks, the advanced cursor and
  the incremented `state.full_passes_started` in one atomic write of `state.json` (`full_start`, `02` EA-45). A
  resumed round reuses that record.
- **G2.2** In one lock window (`02` EA-29) start (a) the candidate on all 20 tasks, 1 attempt per task,
  `--abort-after-invalid 3`, and (b) the parent on the 5 sentinel tasks, 1 attempt per task. Both use
  `--retry-infra 1`. Collect (a) under the candidate, stage `full`; (b) under the parent, stage `sentinel`, with
  `sentinel_kind` `treatment` or `always`.
- **G2.3** Call (a) infra-broken: `void:infra_broken`. Call (b) infra-broken, or no sentinel scored: continue
  without sentinels and record `sentinel.scored: 0`. Sentinels are a safeguard, not a gate.
- **G2.4 Early abort.** (a) stopped with `too_many_invalid` (more than 3 trials `rule_invalid` or
  `infra_invalid` after retries). Let `R` = number of `rule_invalid` trials:
  `R > 3`: `rejected:full_rule_errors`; otherwise `void:infra_broken`.
- **G2.5** (a) complete. `S` = tasks with a scored trial (at most 3 are missing). If no treatment task is in `S`:
  `void:treatment_unscored`.
- **G2.6 Drift trigger (P5).** A **flip** is a scored always-sentinel trial that failed. The trigger fires when
  either holds:

  ```
  flips in this round >= gates.drift_flips (2)                                              # trigger "flips"
  T >= gates.drift_rate_trials (9)  and  P / T < gates.drift_rate_min (0.80)                # trigger "rate"
      where T, P = scored always-sentinel trials of this parent, and the passes among them,
                   collected since this parent's last drift re-run (all of them if it has had none),
                   this round included
  ```

  When it fires, the host sets `state.hold` with reason `sentinel_drift` and goes to G2.7. Otherwise go to
  stage 3.
- **G2.7 Parent re-run** (at most once per round). The parent runs all 20 tasks once (`02` section 6.3),
  collected under the parent with stage `full` and `for_candidate` set. Infra-broken or stopped:
  `void:parent_rerun_infra`. The re-run is an unselected full pass of the parent: it enters `score(parent)`
  (SC-1) and its classes, and it restarts the cumulative count of G2.6. The round then continues to its
  decision; the hold stays set, so no further round starts until the owner runs
  `evolve.py release-hold --reason "..."` (`02` EA-46).
- **G2.8 Pairing.** Take the D-snapshot (CLS-5) and compute, from the candidate's stage 2 trials:

  ```
  passed            = tasks in S the candidate passed
  total             = len(passed)
  fixes             = [t in passed if class_parent(t) == never]                    # pooled never (CLS-6)
  qualifying_fixes  = [t in fixes if t in treatment_tasks and signature(summary_t, expected)]
  lost              = [t in S if class_parent(t) == always and t not in passed]
  unscored_always   = [t not in S if class_parent(t) == always]                    # re-run in G3.2
  ```

No parent trial is bought for the comparison, apart from sentinels and a drift re-run: the candidate is paired
against the parent's cached attempts through its classes and `r_p`.

Example of the trigger. Parent `c000`, rounds 1 to 3, 3 always-sentinels each. Round 1: 3 passes. Round 2:
1 flip (below 2: no trigger; `T` = 6). Round 3: 1 flip. Now `T` = 9, `P` = 7, 7 / 9 = 0.78 < 0.80: the trigger
fires with reason `rate`, although no single round had 2 flips.

---

## 6. Stage 3: confirmation and the acceptance rule

Definitions, all against the D-snapshot of the parent:

| Term | Exact meaning |
|---|---|
| Parent never passed `t` | `class_parent(t) = never` in the pooled sense of CLS-6: at least 2 scored attempts of the parent and its ancestors together, none passed. A treatment task the parent passed in its sentinel trial this round is therefore not never-passed (SENT-3) |
| Parent always passed `t` | `class_parent(t) = always`: at least 2 scored attempts of the parent itself, all passed |
| Fix | A task the parent never passed that the candidate passed in its stage 2 trial |
| Expected decision signature | `signature(summary, expected)` of section 3, in the form of the plan: the count is >= `min_count` (appearance) or 0 (removal) |
| Qualifying fix | A fix that is in `check_plan.treatment_tasks` and whose stage 2 `summary.json` shows the expected decision signature |
| Loss (lost task) | A task the parent always passed whose stage 2 trial of the candidate is scored and not a pass (a rule error counts) |
| Late loss | A task the parent always passed whose stage 2 trial was unscored and whose trial in the confirmation call is scored and not a pass (G3.2). It counts in ACC-3 |
| Parent mean | `mean_p(S)` (SC-3) over the tasks `S` scored in the candidate's full pass, using the parent's score attempts (SC-1: noise passes for the base, fresh passes for a flagged parent, any drift re-run). With `S` complete it is `score(parent)` |
| Repeats | The fix's `confirm` trial is scored, passed, **and shows the expected decision signature** (P2). A pass without the signature does not repeat the fix |
| Fails twice | The task was lost in stage 2 and its `confirm` trial is scored and not a pass |

A candidate is **flagged** only if all four hold:

- **ACC-1** `total >= mean_p(S)`. Exact comparison of an integer with a fraction; no rounding.
- **ACC-2** `len(qualifying_fixes) >= 1`.
- **ACC-3** `len(lost) <= 1`, late losses included.
- **ACC-4** After one confirmation trial of each qualifying fix and each lost task:
  (a) at least one qualifying fix repeats, with the signature, and (b) no lost task fails twice.

Steps:

- **G3.1** Evaluate ACC-1 to ACC-3 on the stage 2 result. If any fails, no confirmation trial is bought
  (`meta.confirm.skipped: true`): the outcome is the first failing condition's code (`below_parent_mean`,
  `no_qualifying_fix`, `too_many_losses`).
- **G3.2** Write `meta.confirm.tasks` and then run one `evaluate.sh --tasks ... --attempts 1 --retry-infra 1`
  call for the candidate on: the qualifying fixes, the lost tasks, and the always-passed tasks that were
  unscored in the full pass (`unscored_always`, P12). At most 2 + 1 + 3 = 6 trials. Collect with stage
  `confirm`. Infra-broken call: `void:confirm_infra`. An infra-broken retry call of G3.3 does not void by
  itself: its tasks stay `unscored` and G3.4 decides. A fix that is not qualifying is never re-run (R17); the
  unscored always-passed tasks are the one addition to R17.
- **G3.3** Map each task to `pass`, `fail` or `unscored` (`infra_invalid` after the call's own retry). If any
  task is `unscored`, run one retry call on exactly those tasks (`confirm-2`, recorded in
  `meta.confirm.retry_tasks`) and map them again. A trial still `unscored` after that retry stays `unscored`
  (P12). Then: every `unscored_always` task mapped to `fail` is added to `lost` and to `late_losses`; one mapped
  to `pass` or `unscored` is not a loss.
- **G3.4** The decision, with unknowns. `sig(t)` is `signature(summary, expected)` on the confirmation trial of
  `t`; `lost2` is the set of tasks lost in stage 2 (late losses have only one scored trial and cannot fail
  twice):

  ```
  if len(lost) > 1: rejected:too_many_losses                 # only reachable through a late loss
  a = true   if any qualifying fix is "pass" and sig(t)
      false  if every qualifying fix is "fail", or "pass" without sig(t)
      unknown otherwise
  b = false  if any task of lost2 is "fail"
      true   if every task of lost2 is "pass" (or there is none)
      unknown otherwise
  if a is false: rejected:fix_not_repeated
  elif b is false: rejected:loss_repeated
  elif a is true and b is true: flagged
  else: void:confirm_infra
  ```

- **G3.5 Fresh pass.** A flagged version runs all 20 tasks once more (stage `fresh`). Its score is SC-2 over its
  fresh passes only: the stage 2 total overstates a flagged version, because the version was selected for it,
  so it never enters the score; the fresh pass is what parent selection and finalist ranking rely on. If the
  fresh pass is infra-broken or stops early, the version stays flagged, is listed in `state.fresh_pending`, and
  the pass is retried once (`--resume`) before the next SELECT. If the fresh pass is not admitted by the budget,
  or stops with exit 3 on its cost cap, the version stays flagged, is scored on what it has (SC-2), and the run
  stops with stop reason `budget` (`02` EA-51). A run of kind `setup` never starts a fresh pass.

`decide(inputs)` is one pure function that returns the `decision.json` content, with a `summary` sentence that
carries the numbers (`02` EA-8).

### Worked examples

Parent `c000`: the 5 noise passes of the example of section 1, score 13.8. Never: `flipt-a1`, `nodebb-b2`, `ol-j9`,
`tele-k1`. Always: 11 tasks, among them `vuls-c3`, `ansible-d4`, `gin-e5`. Flaky: 5. The check plan names
`flipt-a1` and `nodebb-b2`, expected `task.verify` / `task.close` / `refuse` / `min_count` 1; under the parent
that count is 0 in every traced attempt on both tasks (CP-7 holds). Sentinels unless stated: 5 scored, the
parent failed both treatment tasks, 0 flips, cumulative rate above 80%.

| # | Stage 2 result of the candidate | ACC-1 | ACC-2 | ACC-3 | Confirm | Outcome |
|---|---|---|---|---|---|---|
| 1 | Total 15. `flipt-a1` passed, 2 refusals. `ol-j9` passed. Lost: `vuls-c3` | 15 >= 13.8 | 1 qualifying fix (`ol-j9` is a fix, not qualifying) | 1 | `flipt-a1` pass with 1 refusal, `vuls-c3` pass | `flagged` |
| 2 | As 1 | yes | yes | yes | `flipt-a1` fail, `vuls-c3` pass | `rejected:fix_not_repeated` |
| 3 | As 1 | yes | yes | yes | `flipt-a1` pass with 1 refusal, `vuls-c3` fail | `rejected:loss_repeated` |
| 4 | Total 13. `flipt-a1` passed, 2 refusals | 13 < 13.8 | - | - | not run | `rejected:below_parent_mean` |
| 5 | Total 15. `ol-j9` and `tele-k1` passed; no treatment task passed | yes | 0 | - | not run | `rejected:no_qualifying_fix` |
| 6 | Total 14. `flipt-a1` passed with 0 refusals on it (the canary's activation was on `nodebb-b2`) | yes | 0 | - | not run | `rejected:no_qualifying_fix` |
| 7 | Total 14. `flipt-a1` passed, 1 refusal. Lost: `vuls-c3`, `ansible-d4` | yes | yes | 2 | not run | `rejected:too_many_losses` |
| 8 | Total 14 on 19 scored tasks; `qute-h8` (`r` = 0.75, flaky) is `infra_invalid`. `flipt-a1` passed, 1 refusal | 14 >= 13.8 - 0.75 = 13.05 | yes | 0 | `flipt-a1` unscored; retried once; unscored again | `void:confirm_infra` |
| 9 | As 1, but 2 always-sentinels flip (`vuls-c3`, `ansible-d4`): the hold `sentinel_drift` is set. Parent re-run total 11, and it fails `vuls-c3` and passes `flipt-a1` | the re-run also passes `qute-h8` and the always tasks but `vuls-c3` and `ansible-d4`, so over 6 score passes the mean is now 13.33 (sum of `r`); 15 >= 13.33 | `flipt-a1` is now flaky for the parent: not a fix. 0 | - | not run | `rejected:no_qualifying_fix`; the next round waits for `release-hold` |
| 10 | As 1, but the parent passes `flipt-a1` in its treatment sentinel trial | yes | `flipt-a1` is flaky in the D-snapshot (SENT-3): not a fix. 0 | - | not run | `rejected:no_qualifying_fix` |
| 11 | As 1 | yes | yes | yes | `flipt-a1` pass with 0 refusals (no signature), `vuls-c3` pass | `rejected:fix_not_repeated` |
| 12 | Total 14 on 19 scored tasks; the always-passed `gin-e5` is `infra_invalid`. `flipt-a1` passed, 1 refusal. Lost: `vuls-c3` | 14 >= 13.8 - 1 = 12.8 | yes | 1 | `gin-e5` is re-run in the confirmation call and fails: a late loss, 2 losses | `rejected:too_many_losses` |
| 13 | As 12 | yes | yes | 1 | `gin-e5` pass, `flipt-a1` pass with 1 refusal, `vuls-c3` pass | `flagged` |

In example 1 the fresh pass then scores 14: `score(c004)` = 14. The stage 2 total of 15 is evidence and does
not enter the score (SC-1).

---

## 7. Decision outcomes

Every candidate is kept in the archive with its evidence, whatever the outcome, and every attempt has its line in
`history.md`. "Child" means it counts in SEL-2 (fewest children); "counts toward a stall" means it is in
`judged(v)` of SEL-3, which holds only flagged children and children rejected at stage 1 or later (P12).

| Outcome | Raised by | Flagged set | Child of its parent | Counts toward a stall | Notes |
|---|---|---|---|---|---|
| `flagged` | G3.4 | added | yes | no (it breaks a run of rejections) | Fresh pass; promoted later by hand with `evolve.py promote` (`02` section 10) |
| `rejected:no_change` | G0.3 | no | yes | no (stage 0, SEL-3) | No repair turn |
| `rejected:missing_output`, `outside_child`, `forbidden_file`, `too_many_rule_files`, `too_many_rulebook_keys`, `too_many_lines`, `gate_failed`, `gate_timeout`, `leak_task_id`, `leak_repo_name`, `leak_task_text`, `check_plan_invalid`, `proposal_incomplete` | G0, on try 2 | no | yes | no (stage 0, SEL-3) | First finding in G0 order; all findings in `failed_checks` |
| `rejected:canary_rule_error` | G1.3 | no | yes | yes | |
| `rejected:canary_no_activation` | G1.5 | no | yes | yes | |
| `rejected:full_rule_errors` | G2.4 | no | yes | yes | |
| `rejected:below_parent_mean` | ACC-1 | no | yes | yes | |
| `rejected:no_qualifying_fix` | ACC-2 | no | yes | yes | |
| `rejected:too_many_losses` | ACC-3 (G3.1, or G3.4 through a late loss) | no | yes | yes | |
| `rejected:fix_not_repeated` | ACC-4a | no | yes | yes | Also when the fix passed again without the expected decision signature |
| `rejected:loss_repeated` | ACC-4b | no | yes | yes | |
| `void:interrupted` | Host crash in `select` or `propose` | no | no | no | |
| `void:workspace_failed` | `new_version.sh` failed | no | no | no | Run stops, exit 2 |
| `void:proposer_failed` | Session did not start | no | no | no | Two in a row stop the run |
| `void:evidence_modified` | Diff guard | no | no | no | Run stops for the operator, exit 2 |
| `void:canary_infra` | G1.2, G1.4 | no | no | no | |
| `void:infra_broken` | G2.3, G2.4 | no | no | no | |
| `void:treatment_unscored` | G2.5 | no | no | no | |
| `void:parent_rerun_infra` | G2.7 | no | no | no | |
| `void:confirm_infra` | G3.2, G3.4 | no | no | no | Only after the one retry of G3.3 |
| `void:budget` | Admission or `max_cost` | no | no | no | Run stops, exit 3. A fresh pass that hits the budget does not void its version: it stays flagged (G3.5) |

- Outcome strings are stable: tests, `history.md` readers and the report match on them. A new code needs a
  change to this table.
- The attempts of a rejected or void candidate stay in the evidence. Sentinel and re-run attempts collected in a
  void round stay with the parent and count in its classes and score.
- A void candidate's spend stays in `spend.json`. A void round does count toward `max_rounds`, and its full pass,
  if started, toward `max_full_passes`.
- A hold is not an outcome. It is run state (`02` EA-46) with the reasons `model_changed`, `noise_health` and
  `sentinel_drift`; the round in which a drift hold is set still ends in one of the outcomes above.

---

## 8. Simulated operating characteristics

**Figures (E2, Q-E2-13).** `loop/tests/sim/acceptance.py` ran the rule as written above, through the real
`select.py` and `gates.py`, with `FakeBackend` in its memory mode as the outcome source; seed 20261201, 20,000
rounds per scenario and candidate, `reference_model.yaml` and `loop/tests/sim/acceptance.yaml` as checked in,
`signature_rate` 1.0. The report is `loop/tests/sim/reports/acceptance.json`. Share of candidates flagged, with
the 95% Monte Carlo interval (Wilson; the standard error is at most 0.35 points):

| Candidate (E2 simulation, seed 20261201, 20,000 rounds per cell) | A: base, 5 noise passes | B: pilot base, 3 noise passes | C: second-generation parent |
|---|---|---|---|
| `null` (false accept) | 2.2% [2.0, 2.4] | 5.9% [5.6, 6.2] | 0.3% [0.2, 0.4] |
| `fix-2` (power) | 55.4% [54.7, 56.1] | 56.5% [55.8, 57.1] | 40.1% [39.4, 40.8] |
| `fix-3` (power) | 79.0% [78.5, 79.6] | 73.7% [73.0, 74.3] | 58.4% [57.7, 59.0] |
| `harm-2` | 0.4% [0.4, 0.5] | 1.2% [1.1, 1.4] | 0.1% [0.0, 0.1] |
| `trade` | 13.4% [12.9, 13.9] | 12.5% [12.0, 12.9] | 7.7% [7.4, 8.1] |

No null false accept exceeds 15% (SIM-5): the highest is 5.9%, in the pilot. The report also gives, per cell,
the share rejected by each condition (CP-7 rejects none: the simulated plan satisfies it by construction, SIM-1),
the mean spend per round (28 to 46 trials besides the noise run), the drift trigger with no drift present (0.6%
of rounds in A, 1.2% in B, 1.9% in C, all through 2 flips) and the figures with `drift_flips` 1 and 3 (no figure
moves by more than 1.6 points). Modelled as follows where this section is silent: each round is the parent's
first round as a parent (sentinel cursor 0, empty drift window, so the rate trigger, which needs 9 trials, cannot
fire); the model has no infra or rule errors, so no void outcome occurs; the five effects of a round share the
parent and its noise run (common random numbers); in C the parent is the first `fix-2` candidate of the base that
the rule flags in a scenario A round, and the effects act on tasks it did not change (`sf-02`, `sf-03`, `fl-02`).

The design review simulated an earlier form of the rule (about 11% false accept, 58% and 73% power, 2% for a
harmful change). Those figures are replaced by the table above and are not a target (SIM-3).

**The reference model (D10).** `loop/tests/sim/reference_model.yaml` is created by the Evolver team in work item
WE2.10 with these design-review parameters:

| Item | Value |
|---|---|
| Tasks | 20: 10 stable-pass (`p` = 0.97), 4 stable-fail (`p` = 0.03), 6 flaky (`p` drawn from U(0.3, 0.7), once per simulated run) |
| Candidate `null` | Same pass probabilities as the parent |
| Candidate `fix-2` | One stable-fail task and one flaky task raised to `p` = 0.9 |
| Candidate `fix-3` | `fix-2` plus a second stable-fail task raised to 0.9 |
| Candidate `harm-2` | Two stable-pass tasks dropped to `p` = 0.3; nothing fixed |
| Candidate `trade` | `fix-2` and `harm-2` together |

**The three parent scenarios (D10).** E2 must report false accept and power for each:

| Scenario | Parent | Evidence the classes rest on |
|---|---|---|
| A | The base, full protocol | 5 noise passes |
| B | The base, pilot | 3 noise passes |
| C | A flagged, second-generation parent: a `fix-2` candidate of the base that the rule itself accepted in scenario A | Its own canary, stage 2, confirmation and fresh attempts; "never" pooled with the base's 5 passes (CLS-6, P4) |

- **SIM-1** E2 delivers `loop/tests/sim/`: a seeded Monte Carlo that draws per-task pass probabilities from
  `reference_model.yaml`, simulates the noise run (as separate one-pass calls), the canary, the 2 treatment and
  3 always sentinels with the drift trigger, the full pass, the confirmation trials (exactly G3.2 and G3.3:
  qualifying fixes, lost tasks and unscored always-passed tasks) and the fresh pass with `FakeBackend`, and runs
  the real `select.py` and `gates.py` code (not a re-statement of the rule) for at least 20,000 rounds per
  cell. The simulated proposer names as treatment tasks the truly changed tasks that are never-passed for the
  parent, filling up with other never-passed tasks in id order; for `null` and `harm-2` it names never-passed
  tasks in id order. The expected decision occurs on every treatment task under the candidate and never under
  the parent (so CP-7 holds); a second model parameter, `signature_rate`, default 1.0, lets E2 lower it.
- **SIM-2** E2 reports, for each of the scenarios A, B and C: the false accept rate (candidate `null` flagged),
  the power for `fix-2` and for `fix-3`, and the share of `harm-2` and `trade` candidates flagged. Each figure
  comes with its Monte Carlo standard error. These are the figures that replace the design-review table.
- **SIM-3** There is no tolerance band against the design-review figures: the rule has changed, so they are not
  a target. The gates are not tuned to reach any figure; the report quotes what E2 obtains.
- **SIM-4** The same harness reports, per scenario and candidate: the share rejected by each ACC condition and
  by CP-7, the mean spend per round, how often the drift trigger fires with no drift present, and how the
  figures move with `drift_flips` 1 and 3. Scenario C is the second-generation-parent scenario that P4 asks for.
- **SIM-5** If the false accept rate of candidate `null` exceeds 15% in any of the scenarios A, B or C, that is
  a finding the project owner decides on before E8 (D10). The rounds do not start until the owner has answered
  in writing.
- **SIM-6** The simulation is deterministic: same seed and same `reference_model.yaml`, same figures. The
  parameter file and the output table are checked in.

---

## 9. Reason code index

`rejected:` codes, in the order a round can raise them: `no_change`, `missing_output`, `outside_child`,
`forbidden_file`, `too_many_rule_files`, `too_many_rulebook_keys`, `too_many_lines`, `gate_failed`,
`gate_timeout`, `leak_task_id`, `leak_repo_name`, `leak_task_text`, `check_plan_invalid`, `proposal_incomplete`,
`canary_rule_error`, `canary_no_activation`, `full_rule_errors`, `below_parent_mean`, `no_qualifying_fix`,
`too_many_losses`, `fix_not_repeated`, `loss_repeated`.

`void:` reasons: `interrupted`, `workspace_failed`, `proposer_failed`, `evidence_modified`, `canary_infra`,
`infra_broken`, `treatment_unscored`, `parent_rerun_infra`, `confirm_infra`, `budget`.

Detail codes of `check_plan_invalid` (CP-1 to CP-7): `shape`, `treatment_tasks`, `treatment_not_never`,
`rule_not_changed`, `expected`, `text`, `expected_vs_parent`.

Drift trigger values (`meta.sentinel.trigger`): `flips`, `rate`. Hold reasons (`state.hold.reason`, defined in
`02` EA-46): `model_changed`, `noise_health`, `sentinel_drift`. Stop reasons are in `02` section 5.2.

---

## 10. Edge cases

| Case | Rule |
|---|---|
| The parent has no never-passed task | It is exhausted (SEL-4) and is not selected. If every flagged version is exhausted the run stops with `no_never_tasks` (SEL-6): ACC-2 could never hold |
| The parent has exactly one never-passed task | The check plan names that one task (CP-2). The canary has 2 trials. Everything else is unchanged |
| The parent has no always-passed task | PRES-1 uses the task with the highest `r_p` among those that are not treatment tasks (ties: lowest id) and records `meta.canary.preservation_fallback: true`. No always-sentinels are run; the treatment sentinels still are. ACC-3 and ACC-4b hold trivially |
| Fewer than 3 always-passed tasks | `n = len(A)` always-sentinels (SENT-2), each task once. The flip trigger stays at 2 flips; with one always task only the rate trigger can fire |
| The parent has exactly one never-passed task | One treatment sentinel instead of two (SENT-3): 4 parent trials in the round |
| The parent passes a treatment task in its sentinel trial | The task is `flaky` in the D-snapshot and cannot be a fix (SENT-3, worked example 10). If both treatment tasks are passed, ACC-2 cannot hold: `rejected:no_qualifying_fix` |
| A treatment sentinel is unscored | Nothing follows from it: the task stays never-passed on the attempts there are |
| The parent is a flagged version with 2 own attempts per task | "Never" is pooled with its ancestors (CLS-6), so a treatment task rests on the base's noise passes too. "Always" uses its own attempts only |
| A treatment task has no traced attempt of the parent itself | CP-7 fails (`expected_vs_parent`): the parent's count cannot be shown. The proposer picks another never-passed task |
| A removal plan, and the candidate's trial ends before the hook is ever raised | The count is 0, so the signature holds. This is accepted: the task must still pass, and the fix must repeat with the signature |
| An always-passed task is unscored in the full pass | It is not a loss in G3.1. It is re-run in the confirmation call; a fail there is a late loss (G3.3) |
| A late loss makes 2 losses | `rejected:too_many_losses` at G3.4, after the confirmation call |
| The proposer names a flaky, always or unknown task | CP-3 fails with `check_plan_invalid` (detail `treatment_not_never`). It is a stage 0 finding, so the repair turn can fix it |
| A treatment task stops being `never` for the parent during the round (drift re-run) | It can no longer be a fix (D-snapshot). See worked example 9 |
| A canary trial is `infra_invalid` after its retry | `void:canary_infra` (G1.4), even if another treatment task showed activation |
| All treatment tasks unscored in the full pass | `void:treatment_unscored` (G2.5) |
| One treatment task unscored, the other scored | Decide as normal on the scored one |
| Up to 3 tasks unscored in a complete full pass | ACC-1 compares on the scored set `S` (SC-3). Unscored always-passed tasks are re-run in the confirmation call; other unscored tasks are not re-run |
| A confirmation trial is unscored | It is retried once (G3.3). Still unscored: it leaves its part of ACC-4 unknown, which voids the candidate unless the other trials already decide |
| A sentinel trial is unscored | It is not a flip and is not in `T`. Flips and the rate are counted among scored always-sentinels only |
| A lost task was also a sentinel that flipped | The flip makes it `flaky` in the D-snapshot, so it is not a loss |
| The candidate passes a never task that is not a treatment task | It is a fix and adds to `total`; it is not a qualifying fix and gets no confirmation trial |
| Activation in the canary, none in the full pass on the fixed task | ACC-2 fails: the count is read from the stage 2 trial of the fixed task itself |
| `expected.effect` is `allow` | Refused by CP-5 (`check_plan_invalid`, detail `expected`). A change that loosens a rule uses the removal form: the refusal or deferral it removes, with `max_count` 0 |
| A flagged version's fresh pass is pending or failed | It stays flagged with a provisional score (SC-2) and can be selected as a parent; the pass is retried once before the next SELECT (G3.5) |
| A hold is set | No new round starts; the round in progress finishes (for `model_changed`: it pauses at the next paid state). `evolve.py release-hold` resumes (`02` EA-46) |
| A child rejected at stage 0 | It is a child for SEL-2 but is skipped by SEL-3: it never counts toward a stall |
| Two flagged versions with equal scores | SEL-2: fewest children, then lowest id |
| Top is stalled and no other flagged version is within 1.0 | Stay with Top (SEL-5, `all_stalled`). The loop never stops on rejections |
| The parent is `c000` in the pilot (3 noise passes) | Same rules with `k = 3`: `never` is 0 of 3, `always` is 3 of 3 |
| A rejected candidate's own classes | Mostly `unknown` (one attempt per task). It is never a parent, so they are informative only |

---

## 11. Decisions made here

Where the agreed design is silent, the simplest option was chosen.

1. Classes use every scored attempt of a version at any stage, need at least 2 scored attempts, and a
   `rule_invalid` trial counts as a fail (CLS-1, CLS-2). "Never" is pooled over the parent and its ancestors;
   "always" is not (CLS-6, P4).
2. Two snapshots of the parent's classes: at SELECT for the plan, preservation and sentinel picks; after stage 2
   for acceptance, so sentinel and re-run results are used in the same round (CLS-5).
3. Score is the sum of per-task pass rates over score attempts: fresh passes for a flagged version, noise passes
   for the base. The selecting stage 2 pass is evidence, not score (P6). A drift re-run of a parent is treated
   as a score attempt because it is an unselected full pass; P6 does not name it, and this is the reading
   chosen here. A version with no fresh attempt on a task falls back to its stage 2 trial and is marked
   provisional (SC-2, D4). ACC-1 compares on the tasks scored in the candidate's pass (SC-3).
4. Stall: among the children that are flagged or were rejected at stage 1 or later, the two with the highest
   ids are both rejected; stage 0 rejections never count (P12). "Within 1.0" is inclusive; a parent with no
   never task is skipped (SEL-3 to SEL-6).
5. An unchanged child is rejected with no repair turn; every other stage 0 finding gets the one repair turn.
6. Size counting: deleted rule files count; an added or removed thread type counts as one rulebook key;
   `manifest.json` and tests are outside the line count (G0.5).
7. The leak scan covers added lines of the rulebook and rule files including tests, not the manifest or the
   proposal; `leak.py` loads all three splits on the host and reports validation and test matches without
   detail (G0.7, D8).
8. `expected.rule` must be a rule the candidate changed, and the hook must appear in its file (CP-4, CP-5).
   The plan has two forms, appearance and removal; `allow` is not a permitted effect; the expected decision must
   be new against every traced attempt of the parent itself (CP-7, P2). Ancestors are not consulted for CP-7
   because they ran other rules.
9. Exactly 2 treatment tasks, or 1 when the parent has a single never task (CP-2).
10. Seeded picks use SHA-256 of a string, not a random generator, so any language reproduces them (PRES-1,
    SENT-1). The sentinel order is fixed once over all 20 tasks and is the same for every parent (D12).
11. Canary: rule error rejects; infra error after one retry voids (G1.3, G1.4). Activation is the plan's
    signature on at least one treatment task (G1.5).
12. Early abort: more than 3 rule-invalid trials rejects; otherwise it is void (G2.4).
13. Sentinels are 2 trials on the treatment tasks plus 3 on rotating always-passed tasks (P5). A failed sentinel
    call does not block the decision. The drift trigger is 2 always-sentinel flips in a round, or a cumulative
    always-sentinel pass rate below 80% after at least 9 trials; the cumulative count is per parent and restarts
    after that parent's drift re-run, which is the reading chosen here. On the trigger the host sets a hold and
    re-runs the parent once; the round finishes and the next one waits for `release-hold` (G2.6, G2.7).
14. Confirmation trials are bought only when ACC-1 to ACC-3 hold, for qualifying fixes, lost tasks and
    always-passed tasks that were unscored in the full pass (R17 as extended by P12).
    "A fix repeats" means a qualifying fix passes again and its confirmation trial shows the expected decision
    signature (P2). An unscored confirmation trial is retried once; one that is still unscored and leaves the
    answer open voids the candidate (G3.3, G3.4). A late loss counts in ACC-3 but cannot "fail twice".
15. A flagged version whose fresh pass could not finish stays flagged, is listed in `state.fresh_pending` for
    one retry, and is scored on what it has; a budget stop during the fresh pass stops the run with reason
    `budget` (G3.5, D4).
16. The reference model, the five candidate types and the three parent scenarios of section 8 are fixed by D10.
    E2's figures replace the design-review figures, which are quoted only as "design-review simulation, not
    reproduced"; a null false accept above 15% in any scenario goes to the owner before E8 (SIM-2, SIM-5).
17. New ids in this document after the reviews: CLS-6, CP-7, SENT-3, SIM-5, SIM-6; the detail code
    `expected_vs_parent`; the drift trigger values `flips` and `rate`. No outcome code was added or renamed.
