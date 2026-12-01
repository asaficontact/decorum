# Guides text for phase 1: the expected decision and the stage 0 checks

From the Evolver team to phase 1 (P1 `07` E-9; phase 2 `04` section 14). Phase 1 owns the guides and pastes the
three blocks below in place of its drafts. Written against phase 1's drafts on `origin/phase1/m4` at `28fd603` and
the Evolver code on `evolver/main` at `f8f9948` (`loop/gates.py`, `loop/leak.py`, `loop/workspace.py`,
`loop/decisions.py`, `collect.py`). Where this text and `contracts/` ever differ, the contracts win.

| Block | File | Replaces |
|---|---|---|
| 1 | `decorum/evolver/guides/README.md` | From the heading `## The expected decision` (with its marker line "Draft text by phase 1 from the frozen interface; the Evolver team's own text for this section is to be supplied.") to the end of the file |
| 2 | `decorum/evolver/guides/03-reading-a-trace.md` | From the heading `## Reading the counts for an expected decision` up to, not including, `## Validity`. This section has no "to be supplied" marker of its own; `README.md` "State of this draft" names it |
| 3 | `decorum/evolver/guides/04-checking-and-evaluating.md` | From the heading `## Before the evaluation` (with its marker sentence "The Evolver team's text for this section (the host's checks of your output and of your check plan) is to be supplied.") up to, not including, `## How your version is evaluated (background)` |

After pasting, delete the last bullet of `decorum/evolver/README.md` "State of this draft" ("The Evolver team's
text on the expected decision ... marked as such.").

## Notes to phase 1 (read first)

**Checked against your documentation test.** The blocks contain none of the forbidden strings of
`tests/test_docs_commands.py`, never write an effect key with the value allow, link only to `../reference/hooks.md`,
name under `evolver/` only `contracts/`, `guides/`, `reference/` and `check.sh`, and contain no task id or
repository name (examples use the placeholders `task-a` and `task-b`, and `abc-x1` for a task id). Blocks 1 and 2
each contain `min_count`, `max_count`, `Appearance` and `Removal`. Block 2 has one `sh` block that runs on the
contract fixture and one marked `# not run:` (it reads the workspace's evidence folder). Approximate lengths after
pasting: `README.md` 245 lines, guide 03 184, guide 04 251; all stay under 300.

**Where the code and phase 2 `03` differ.** The blocks follow the code. The Evolver team will bring `03` in line;
nothing here changes a contract.

1. **G0.9 heading order.** `03` asks for "exactly these `## ` headings". The code (`gates.proposal_findings`) also
   requires them **in the stated order**, ignores `## ` lines inside fenced code blocks, and accepts no other
   `## ` heading (subsections must use `###`).
2. **Traced parent attempt (CP-7).** `03` says an attempt folder that holds `summary.json`. The code
   (`digest.Attempt.traced`) requires both `summary.json` **and** `forum.jsonl`.
3. **G0.2 and G0.4 cover more than the `03` table.** The host's diff guard (`workspace.diff_guard`) adds
   `outside_child` findings for a symbolic link or special file in the child folder or `out/`, a `.git` anywhere
   under `repo/` other than `repo/.git`, a changed parent copy and a tree too deep or too large to walk; and
   `forbidden_file` findings for any entry of the child that a version folder does not hold (anything beside the
   five entries, any `node_modules`) and for a name with a line break or control character.
4. **Not every check runs on every try.** `03` says "all checks run and every finding is reported". In the code
   G0.8 does not run when `out/check_plan.json` is missing or does not parse (only the G0.1 finding is reported),
   G0.9 does not run when `out/proposal.md` is missing or empty, a CP-1 (`shape`) failure stops the other plan
   checks, and CP-7 runs only when CP-5 found nothing. A repaired plan can therefore show a new finding on the
   second try, which rejects. Block 3 tells the proposer to check every plan rule during the repair, not only the
   one reported.
5. **Clarifications, not differences.** G0.3 runs first and alone (an unchanged child gets only `no_change`).
   The CP detail code is not a separate record field: it is the first word of the message
   (`expected_vs_parent: task ...`). Each failed record of the host's gate run appears twice in
   `check-result.json`: as the gate's own record, and as a G0.6 `gate_failed` record whose message starts with the
   gate step. Rulebook entries are compared as parsed YAML values (type-aware: `1` and `true` differ), and a
   rulebook that does not parse adds 0 keys (the gate fails it). A held-out leak message is
   `<file>:<line>: matches benchmark material`.
6. **A nit in `03` itself.** The CP-5 example says "`task.close` accepts refuse and defer"; per
   `contracts/hook-effects.json` it also accepts notify. The example's conclusion (route is refused) stands.

---

## Block 1: `guides/README.md`, section "The expected decision"

````markdown
## The expected decision

Your check plan, `out/check_plan.json`, names the treatment tasks your change should fix and one rule decision
that will show, in their traces, that your change acted. The host uses that decision three times: when it checks
the plan against the parent's traces, in the canary (the first short run of your version), and when it decides
whether to keep your version.

The plan is a JSON object with exactly these four keys:

| Key | Value |
|---|---|
| `treatment_tasks` | 2 distinct task ids from the parent's never-passed tasks (1 when the parent has only one). `TASK.md` lists them |
| `expected` | `rule`, `hook`, `effect`, and exactly one of `min_count` or `max_count` |
| `rationale` | Why these tasks show the mechanism and why the decision will occur on them. Non-empty, at most 2,000 characters |
| `expected_effect` | What should change in the traces and in the outcome of these tasks. Non-empty, at most 2,000 characters |

**Treatment tasks** must be never-passed: tasks that the parent and the versions it descends from have run at
least twice in total and never passed. `evidence/candidates/<parent>/tasks/index.md` gives each task's class
(`never`, `flaky`, `always`, `unknown`); a task of any class but `never` is refused. Choose the tasks whose parent
traces show your mechanism most clearly, in every attempt.

**The two forms.** The count key in `expected` decides the form.

| Form | `effect` | Count key | Valid only when, on each treatment task, every traced attempt of the parent shows |
|---|---|---|---|
| Appearance | `refuse`, `defer`, `notify` or `route` | `"min_count"`: an integer, at least 1 | A count below `min_count` |
| Removal | `refuse` or `defer` | `"max_count": 0` (always 0) | A count of at least 1 |

- **Appearance**: your change makes a decision occur that did not occur before (a new rule, or a value that turns
  a rule on). Use `"min_count": 1` unless the evidence supports more. A higher `min_count` lets you name a
  decision the parent already makes a few times: with `"min_count": 3`, the parent's count must be at most 2 in
  every traced attempt.
- **Removal**: your change stops a refusal or deferral that occurred in every traced attempt of the parent. A
  change that loosens a rule uses this form.
- `allow` is never an expected effect, in either form: allows are counted, not logged, and an allow proves nothing
  about a change. A plan that names it is refused.
- The count is `rules.<rule>.by_hook.<hook>.<effect>` in a trial's `summary.json`. A missing entry reads as 0. It
  counts real raises only, never probes (guide 03).
- A **traced attempt** of the parent is an attempt of the parent itself whose folder holds both `summary.json` and
  `forum.jsonl`. Attempts of the versions it descends from do not count: they ran other rules. Each treatment task
  needs at least one. Guide 03, "Reading the counts for an expected decision", shows how to read them.

**Rule, hook and effect.**

- `rule` is a rule key with a file `rules/<rule>.ts` in your child version, and your change touched it: the file
  differs from the parent's, or the key's value differs under `forum` or under a thread type. A removal cannot
  name a rule you deleted, because the child has no file for it; to stop a rule's refusals, change its value or
  its code instead.
- `hook` is one of the 20 hooks and must appear as a quoted string (for example `"task.close"`) in the rule file:
  your child's file for an appearance, the parent's file for a removal. In practice: a hook the rule handles in
  its `on` table.
- `effect` must be one that hook accepts (`decorum/evolver/contracts/hook-effects.json`, and
  [`../reference/hooks.md`](../reference/hooks.md)):

| Hooks | Effects they accept that can be expected |
|---|---|
| `plan.amend`, `task.assign`, `task.close`, `thread.create`, `thread.join` | `refuse`, `defer`, `notify` |
| `trial.end`, `plan.submit`, `task.start`, `member.spawn`, `member.resume`, `thread.read`, `thread.post`, `thread.close`, `tool.call` | `refuse`, `notify` |
| `trial.start`, `member.idle`, `tool.result`, `usage.update`, `clock.tick` | `notify` |
| `message.route` | `route` |

Every hook except `message.route` accepts `notify`; only `message.route` accepts `route`; only the five hooks of
the first row accept `defer`. A removal therefore names `refuse` or `defer` on a hook of the first two rows.

**What the canary checks.** Once the host's own checks pass (guide 04), the host runs your version once on each
treatment task and once on a task the parent always passed, which it picks itself. A rule error in any of these
trials rejects your version. Then, on each treatment task, it reads `rules.<rule>.by_hook.<hook>.<effect>` in that
trial's `summary.json`. The canary passes if, on at least one treatment task, the count reaches `min_count`
(appearance) or is 0 (removal). A treatment trial with no `summary.json` passes neither form. Whether the tasks
pass or fail does not matter here. If no treatment task shows the count, the version is rejected with
`canary_no_activation`. Later, your version is kept only if a treatment task now passes with the same count in its
trace, and passes again, with the same count, in a repeat trial.

**Examples.** `task-a` and `task-b` stand for two of the parent's never-passed tasks.

An appearance plan. The child adds `task.verify` (guide 02) and sets it to `test_run`. In every traced attempt of
the parent on both tasks, a member closed its task without running the tests, and the parent has no `task.verify`,
so the count is 0 everywhere, below `min_count` 1:

```json
{
  "treatment_tasks": ["task-a", "task-b"],
  "expected": { "rule": "task.verify", "hook": "task.close", "effect": "refuse", "min_count": 1 },
  "rationale": "In every parent attempt on both tasks a member closed its task without running a test, and the task failed.",
  "expected_effect": "A close with no test run is refused; the member runs the tests, fixes what fails, then closes."
}
```

A removal plan. The child sets `manager.edits: true`. In every traced attempt of the parent on both tasks,
`manager.edits` refused at least one of the manager's `edit` calls on `tool.call`, so the count is at least 1
everywhere:

```json
{
  "treatment_tasks": ["task-a", "task-b"],
  "expected": { "rule": "manager.edits", "hook": "tool.call", "effect": "refuse", "max_count": 0 },
  "rationale": "In every parent attempt on both tasks the manager's small edit was refused, and the hand-off that followed ran out of time.",
  "expected_effect": "The manager's edits are no longer refused; small fixes are made at once and the trial ends in time."
}
```
````

---

## Block 2: guide 03, section "Reading the counts for an expected decision"

````markdown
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
````

---

## Block 3: guide 04, section "Before the evaluation"

````markdown
## Before the evaluation: the host's checks

After your session the host checks your output and your version before it runs any trial. It runs every check
and reports every finding at once. The one exception is an unchanged version: it is rejected at once.

| # | Check | Code |
|---|---|---|
| G0.1 | `out/proposal.md` and `out/check_plan.json` exist and are not empty; the plan parses as JSON | `missing_output` |
| G0.2 | Nothing under `repo/` changed outside your child folder | `outside_child` |
| G0.3 | Your version differs from its parent (`hash version`) | `no_change` |
| G0.4 | Inside your child folder only `rulebook.yaml`, `rules/*.ts` (tests included) and `manifest.json` differ from the parent | `forbidden_file` |
| G0.5 | The change is within the size limits | `too_many_rule_files`, `too_many_rulebook_keys`, `too_many_lines` |
| G0.6 | The full gate passes on the host's own copy | `gate_failed`, `gate_timeout` |
| G0.7 | No task id, repository name or task text in what you added | `leak_task_id`, `leak_repo_name`, `leak_task_text` |
| G0.8 | The check plan is valid | `check_plan_invalid` |
| G0.9 | `out/proposal.md` has its six headings | `proposal_incomplete` |

**G0.2, changed paths.** The host compares `repo/` with its single commit, tracked and untracked files alike. A
finding is any path changed, added or deleted outside `decorum/versions/<child>/` (a scratch file counts: put
those in `tmp/`); that commit missing (do not rewrite `repo/`'s git history); a symbolic link or special file in
your child folder or in `out/`; a `.git` under `repo/` other than `repo/.git`; the parent's copy changed. Fix:
restore the file, or move it to `out/` or `tmp/`. Do not change `evidence/`: the host then discards the round.

**G0.4, files.** A finding is any other file of the child that differs from the parent (`playbook/`, `team/`), an
entry a version folder does not hold (anything beside its five entries, a `node_modules`), or a file name with a
line break or control character. Fix: restore it, or move your own file to `out/`.

**G0.5, size.** The limits are in `TASK.md`: by default 2 rule files, 3 rulebook keys and 150 lines.

- **Rule files**: each `rules/<name>.ts` that is not a `.test.ts`, added, deleted, or with different bytes from
  the parent's. Tests never count.
- **Rulebook keys**: the parsed `forum` and `thread_types` sections are compared. Each `forum.<key>` added,
  removed or with a different value counts 1. A thread type added or removed counts 1 as a whole. Inside a thread
  type both have, each key added, removed or changed counts 1, `description`, `auto_open` and `auto_join`
  included. Renaming a thread type counts 2 (one removed, one added). Values are compared as parsed YAML, so
  comments and spacing are not keys, but `1` and `true` differ.
- **Lines**: over `rulebook.yaml` and every counted rule file, deleted lines plus inserted lines of a line diff
  against the parent (Python's `difflib.SequenceMatcher`, without autojunk). A changed line counts 2, a new or
  deleted file all its lines; blank lines and comments count. Tests and `manifest.json` do not.

Example: one new rule file of 58 lines, its test of 90 lines, one value changed in `rulebook.yaml`: 1 rule file,
1 key, 60 lines (58 + 1 deleted + 1 inserted). Fix a size finding by making the change smaller, not by splitting
one mechanism across rounds.

**G0.6, the full gate.** The host runs `check.sh` itself, without `--workspace`, on its own copy of your child
with the parent beside it (steps 1 to 10, never `--real-smoke`). Your own `--workspace` run does not count, but a
version that passes yours normally passes the host's: only step 2's comparison and step 3's `outside_change`
differ. Each failed record of the host's run becomes a `gate_failed` finding whose message starts with the gate
step (for example `static_checks: ...`), with the same file, line and key. `gate_timeout`: the gate ran over 30
minutes, usually a hanging test or a rule that loops. Fix as for the step (above).

**G0.7, the leak scan.** Scanned: only the lines your child adds relative to the parent, in `rulebook.yaml` and
every `rules/*.ts`, tests included, comments and strings too. `manifest.json`, `proposal.md` and `check_plan.json`
are not scanned: cite tasks there. Text is split into tokens, lowercase runs of letters, digits and `_`; matches
are whole tokens, whatever the case.

- `leak_task_id`: the tokens of a task id in a row on one added line (for `abc-x1`, also `ABC X1` or `abc.x1`).
- `leak_repo_name`: a repository name, as `owner/name` or as `name` alone, in a row on one added line.
- `leak_task_text`: 8 consecutive tokens of consecutive added lines (line breaks do not separate them) that occur
  in a row in the statement of any task. The finding names the line where the run starts.

The scan covers the tasks of all the benchmark material the host holds, not only those in your evidence. A match
with a task in your evidence names it (`names task ...`, `names repository ...`,
`8 consecutive tokens of the text of task ...`). Any other match says only `matches benchmark material`, with file
and line, and you will not be told more. Fix: remove or reword that line. Write reasons, comments and test names in
your own general words about how the team works; never copy a sentence from a task statement, and never name a
task, project, repository or file path of a task.

**G0.8, the check plan.** The rules are in the guide README, "The expected decision". The record's message starts
with a detail word:

| Detail | What is wrong |
|---|---|
| `shape` | Not an object with exactly `treatment_tasks`, `expected`, `rationale`, `expected_effect`; or `expected` does not have exactly `rule`, `hook`, `effect` and one of `min_count`, `max_count`; or a value has the wrong type |
| `treatment_tasks` | Not 2 tasks (1 when the parent has one never-passed task), not distinct, or not a task of the evidence |
| `treatment_not_never` | A task whose class for the parent is `flaky`, `always` or `unknown` (the message names it) |
| `rule_not_changed` | No file `rules/<rule>.ts` in the child, or neither that file nor the key's value changed |
| `expected` | An unknown hook; the hook not quoted in the rule file (child's for an appearance, parent's for a removal); `allow`; an effect the form does not permit or the hook does not accept; `min_count` not an integer of at least 1; `max_count` not 0 |
| `text` | `rationale` or `expected_effect` empty or longer than 2,000 characters |
| `expected_vs_parent` | A traced attempt of the parent breaks the form's condition, or a treatment task has none (guide 03) |

A `shape` finding stops the other plan checks, and `expected_vs_parent` is checked only when `expected` is
otherwise valid. When you repair the plan, check it against every rule above, not only the one reported.

**G0.9, the proposal.** Exactly these six `## ` headings, in this order, each followed by text before the next:
`Evidence`, `Diagnosis`, `Change`, `Expected effect`, `Risk controls`, `Generic justification`. No other `## `
heading: use `###` for subsections. A title line `# ...` is allowed; a `## ` line inside a code block is ignored.

### The result and the one repair turn

If there is a finding (other than `no_change`), you get **one repair turn**: the host resumes your session with
"Stage 0 failed. Read out/check-result.json, fix, finish." and 15 minutes. `out/check-result.json` is the host's
file, not your own gate result under `out/check/`. It holds the records of the host's gate run (steps `manifest`
to `smoke`), then one record per finding, in the same shape: `step` is `G0.1` to `G0.9`, `status` is `fail`, then
`code`, `message`, `file`, `line`, `key`. `file` is relative to your version folder for its files, starts with
`out/` for your outputs, and is a path under `repo/` for G0.2.

Fix every record with status `fail`. Keep the same single change. Run `check.sh` again with `--workspace`. Then
every check runs again: any finding on this second try rejects your version, and there is no second repair turn.
A rejection names the first finding in this order: `no_change`, `missing_output`, `outside_child`,
`forbidden_file`, `too_many_rule_files`, `too_many_rulebook_keys`, `too_many_lines`, `gate_failed`,
`gate_timeout`, `leak_task_id`, `leak_repo_name`, `leak_task_text`, `check_plan_invalid`, `proposal_incomplete`.

Later stages have codes of their own, which you will see in earlier candidates' `decision.json` as
`rejected:<code>`: `canary_rule_error` (a rule error in the canary), `canary_no_activation` (the expected count did
not show on any treatment task), `full_rule_errors` (more than 3 trials with rule errors in the full run),
`below_parent_mean` (fewer tasks passed than the parent's mean), `no_qualifying_fix` (no treatment task passed
with the expected count), `too_many_losses` (more than one task the parent always passed was lost),
`fix_not_repeated` and `loss_repeated` (the repeat trial did not confirm the fix, or confirmed a loss). A `void:`
outcome is not blamed on the change.
````

---

## Corrections to the rest of phase 1's drafts

Checked against `collect.py`, `evaluate.sh` and `contracts/cli.md` sections 5 and 7.5 as they are on `evolver/main`
now. The WE5.8 text was pasted verbatim (parts A and B match `WE5.8-evaluate-text.md` apart from the pending
markers); the corrections below are where the code is more precise or has moved on. Each gives the exact text to
replace and its replacement.

### C-1 `decorum/evolver/README.md`, `evaluate.sh` flags, the "Caps" bullet

The prime and faux cost cap, and the count of `--abort-after-invalid` (an `infra_error` trial still waiting for its
retry is not counted, `collect.py` `check_caps`).

Replace:

```text
  by a later `--resume`, in a new job. `--abort-after-invalid n` stops once more than n trials are `invalid` or
  `infra_error` (the running job is ended at once). Both exit 3.
```

with:

```text
  by a later `--resume`, in a new job. On `prime` and `faux` the job is instead ended once the trials running at
  the cap have finished; on `prime` a trial the launcher started after the cap is ended with it, its cost
  unrecorded, and a `--resume` runs it again (until `run_prime.py` supports the stop file).
  `--abort-after-invalid n` stops once more than n trials are `invalid` or `infra_error` after their retries (the
  running job is ended at once). Both exit 3.
```

### C-2 `decorum/evolver/README.md`, the `--resume` bullet

A non-resume call on an out folder that already holds `results.json` exits 2 (`cli.md` 5, `--out`).

Replace:

```text
- `--resume --out <dir>` finishes a call that crashed or was stopped: it collects every trial that finished, runs
  only the missing ones and never re-runs a finished trial.
```

with:

```text
- `--resume --out <dir>` finishes a call that crashed or was stopped: it collects every trial that finished, runs
  only the missing ones and never re-runs a finished trial. Without `--resume`, an out folder that already holds a
  `results.json` is refused (exit 2).
```

### C-3 `decorum/evolver/README.md`, exit codes

A stop signal also exits 1, after the running launcher job is ended (`collect.py` `SIGNALS`).

Replace:

```text
Exit codes: `0` complete; `3` stopped by a cap; `2` usage or environment error (also a refused kernel hash, or
trials that cannot be combined); `1` crash. A crash or a cap stop is followed by the same call with `--resume`.
```

with:

```text
Exit codes: `0` complete; `3` stopped by a cap; `2` usage or environment error (also a refused kernel hash, or
trials that cannot be combined); `1` crash, or ended by a signal (`SIGTERM`, `SIGINT`, `SIGHUP`; the running
launcher job is ended first). A crash, a signal or a cap stop is followed by the same call with `--resume`.
```

### C-4 `decorum/evolver/README.md`, "What a call writes", the lock and the stop file

The lock is an `flock`: after a call killed outright the file stays but no longer locks (`collect.py` `lock_out`).
The stop file exists only in `local` job folders.

Replace:

```text
- `.evaluate.lock`, held by the call for its whole run: a second call on the same out folder (for example a
  `--resume` started while the first still runs) exits 2. It is removed when the call ends.
```

with:

```text
- `.evaluate.lock`, held by the call for its whole run: a second call on the same out folder (for example a
  `--resume` started while the first still runs) exits 2. It is removed when the call ends; after a call that was
  killed outright the file may stay, but it no longer locks, and the next call takes it. A `--dry-run` takes no
  lock.
```

and replace:

```text
A job folder that a cost cap stopped also holds the empty file `STOP`; it stays there (a job folder is never
launched into again).
```

with:

```text
A `local` job folder that a cost cap stopped also holds the empty file `STOP`; it stays there (a job folder is
never launched into again).
```

### C-5 `decorum/evolver/README.md`, `results.json`, when it is written

`--max-cost-usd 0` writes `results.json` without launching anything (`cli.md` 5.3).

Replace:

```text
Schema: `decorum/evolver/contracts/results.schema.json`. It is first written just before the first job starts and
rewritten (atomically) when a job starts and after every finished trial, so it is always a whole, valid file; a
missing `results.json` means nothing was launched.
```

with:

```text
Schema: `decorum/evolver/contracts/results.schema.json`. It is first written just before the first job starts and
rewritten (atomically) when a job starts, after every finished trial and when the call ends, so it is always a
whole, valid file; a missing `results.json` means nothing was launched. The one call that writes it without
launching is `--max-cost-usd 0`: once, with `stopped: "max_cost"` and `attempts: []`.
```

### C-6 `decorum/evolver/README.md`, `results.json`, the pass rate

An attempt with no scored trial has rate null and is left out of `mean` (`collect.py` `summarize`).

Replace:

```text
- **Pass rate** of an attempt: passed / (passed + failed + invalid); `mean` is the mean over the attempts.
```

with:

```text
- **Pass rate** of an attempt: passed / (passed + failed + invalid), null when the attempt has no such trial;
  `mean` is the mean over the attempts that have a rate.
```

### C-7 `guides/04-checking-and-evaluating.md`, "How your version is evaluated", the rule_invalid bullet

A rule error is a throw, a timeout or an effect the hook does not accept (guide 03, "Validity"), not only a throw.

Replace:

```text
  - **rule_invalid**: a rule handler threw at least once (`rule_errors > 0` in `summary.json`). The trial counts
    as a **fail**, even if the task passed, and it is never re-run. A rule that throws costs you every task it
    throws on, so test the unusual paths of your handlers (guide 02).
```

with:

```text
  - **rule_invalid**: a rule handler failed at least once: it threw, timed out or returned an effect its hook does
    not accept (`rule_errors > 0` in `summary.json`). The trial counts as a **fail**, even if the task passed, and
    it is never re-run. A rule that fails costs you every task it fails on, so test the unusual paths of your
    handlers (guide 02).
```

### C-8 `guides/04-checking-and-evaluating.md`, "Common mistakes"

The treatment task rule is "never-passed", not "fails consistently".

Replace:

```text
- A treatment task the parent does not fail consistently, or whose parent traces already show the decision.
```

with:

```text
- A treatment task whose class for the parent is not `never`, or whose parent traces already show the decision
  (appearance) or do not show it in every attempt (removal).
```

### C-9 `guides/README.md`, "What you may read" and "Where your own files go"

The workspace root also holds `TASK.md`, `render_session.py`, `out/`, `tmp/` and `home/` (`workspace.py` step 7),
and the host writes `out/check-result.json` before the repair turn.

Replace:

```text
and the evidence folder the host gave you (copies of earlier versions and their traces). Nothing else is in your
workspace: no other version, no project history, no evaluation results.
```

with:

```text
and the evidence folder the host gave you (copies of earlier versions and their traces). Beside `repo/` and
`evidence/` your workspace holds only `TASK.md` (your task), `render_session.py` (renders part of a session file),
`out/`, `tmp/` (your scratch folder; `TMPDIR` points to it) and `home/`: no other version, no project history, no
evaluation results.
```

and add this row at the end of the table of "Where your own files go":

```text
| `out/check-result.json` | Written by the host before your one repair turn (guide 04); read it, do not write it |
```

### C-10 `guides/05-limits.md`, "Asking for a hook"

The host's limits on hook requests (`workspace.py` `collect_hook_requests`).

Replace:

```text
lowercase slug, for example `member-approvers.md`); the host files it with the date after your session, and the
kernel team decides. It is never a gate finding. The file says:
```

with:

```text
lowercase slug, for example `member-approvers.md`); the host files it with the date after your session, and the
kernel team decides. It is never a gate finding. The host takes at most 20 such files, each at most 200,000 bytes,
named with letters, digits, `.`, `_` and `-` and ending in `.md`; it ignores anything else, links included. The
file says:
```

### Checked, no correction needed

- README `evaluate.sh`: the usage line, backends, `--rule-mode`, `--retry-infra` and the order of trials, `--dry-run`,
  the kernel-lock rule, the default out folder, job folder names, `launcher.json` (written while a `local` or
  `prime` job runs, removed when the job ends, ended by a later `--resume`, refused by a `--resume --dry-run`), the
  `scores` entry, the scoring rules (reward places, validity order, outcomes), `infra_flagged_attempts`, and the
  stop file behaviour on `local` (`<job>/STOP`, the launcher's `stopped: ...` line and exit 3, the not-started
  tasks run by a later `--resume` in a new job).
- README "The splits": the `make_splits.py` flags and the four files it writes.
- README: the guides' commit recorded when a run starts; the host filing hook requests itself.
- Guide 04 "How your version is evaluated", apart from C-7.
