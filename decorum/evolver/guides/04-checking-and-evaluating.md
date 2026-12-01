# 04: Checking and evaluating

Draft (phase 1, W6.9). The gate (`check.sh`): how to run it, how to read its result, what each step checks, what
a failure looks like and how to fix it. Then, as background, how a version is evaluated after you finish.

## Running the gate

```text
decorum/evolver/check.sh <version-dir> [--out <dir>] [--workspace] [--real-smoke]
```

In your workspace you always run it with `--workspace` and an output folder, on your child version, here on the
base version itself:

```sh
# pending: W6.3 (gate steps 4 to 11 are completed with M4/M6a; until then they are recorded as not implemented)
decorum/evolver/check.sh decorum/versions/v000-base --workspace --out ../out/check-base
```

- `--out <dir>`: where `check-result.json` is written (created if missing). Without it (outside a workspace only)
  the gate writes to its default result folder. Nothing is ever written inside the version folder.
- `--workspace`: run as the proposer does, in an exported copy of the tree with no project git history. It requires
  `--out`. It changes two things only: step 2 compares hashes and runs no git command, and the `outside_change`
  part of step 3 is recorded as `skip` with code `workspace` (the host checks changes outside your folder itself).
  Every other step is the same. After your session the host re-runs the full gate, without `--workspace`, on its
  own copy of your version; that run is the one that decides.
- `--real-smoke` runs one real task with a model (step 11). It needs a key, so you never use it; with
  `--workspace` it is a usage error.
- `TMPDIR` must name a writable folder (the gate puts its temporary repositories there); `DECORUM_NODE_MODULES`
  names a `node_modules` folder when the tree has none. In your workspace both are set for you.
- Exit codes: `0` no step failed; `1` a step failed; `2` usage or environment error (bad arguments, `kernel.lock`
  or `v000-base` missing, no `node_modules`, `TMPDIR` not writable).

Each step has a time limit: 120 s, 300 s for steps 9 and 10. Exceeding it fails the step with code `step_timeout`.

## Reading the result

The gate prints one line per record as each step finishes, and writes all records to `check-result.json`:

```text
PASS manifest
FAIL static_checks: rules/task.verify.ts: forbidden identifier 'Date' (R-10)
SKIP outside_change: run with --workspace; the host's diff guard checks changes outside the version folder
```

`check-result.json` is a JSON array of records `{ step, status, code, message, file, line, key, seconds }`:

- `step`: `manifest`, `kernel_hash`, `frozen_content`, `outside_change`, `static_checks`, `type_check`,
  `rulebook_check`, `rule_tests`, `default_check`, `base_equivalence`, `smoke`, `real_smoke`. Accept a name you do
  not know.
- `status`: exactly one of three values. `pass`: the step passed. `fail`: a finding; a failing step writes one
  record per finding. `skip`: the step did not run, and `code` says why: `static_failed` (a dynamic step after a
  static failure), `earlier_failure` (a dynamic step after a failed dynamic step), `not_requested` (step 11 without
  `--real-smoke`), `workspace` (`outside_change` under `--workspace`) or `rule_removed` (step 9, below). A `skip`
  never fails the gate.
- `message`, `file` (relative to the version folder when inside it), `line` (1-based) and `key` locate a finding.

Steps 1 to 6 are static: all of them run and every finding is reported, so one run shows every static problem.
Steps 7 to 11 are dynamic: they run only if every static step passed, and stop at the first failure. Fix every
static finding at once, then iterate on the dynamic ones.

The contracts folder holds a sample result; this prints its failures and skips:

```sh
node -e 'for (const r of JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"))) if (r.status !== "pass") console.log(r.status, r.step, r.code ?? "", r.file ?? "", r.line ?? "", r.message)' decorum/evolver/contracts/fixtures/check-result.json
```

## The steps

| # | Step (`step`) | What it checks | A failure looks like | Fix |
|---|---|---|---|---|
| 1 | `manifest` | `manifest.json` parses; `api_version` is supported; `kernel_sha256` equals `kernel.lock`; the parent exists and `parent_sha256` is its `hash version` | Codes `manifest_invalid`, `api_version`, `parent`, `kernel_hash` | Do not edit fields other than `summary` and `changes`; make versions with `new_version.sh` |
| 2 | `kernel_hash` | Every hash-locked path (`decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `check.sh`, `new_version.sh`, ...) hashes to the value in `kernel.lock` | `kernel_changed`, with the first differing path | You changed a file outside your version: restore it |
| 3 | `frozen_content`, `outside_change` | `limits`, `norms`, `playbook/` and `team/` equal the parent's. Outside a workspace: no uncommitted change outside the version folder | `frozen_changed` with the key or path; `outside_change` | Restore the frozen parts; write your own files to the output folder |
| 4 | `static_checks` | The folder holds only its five entries; each rule file is named `<key>.ts`, has only type imports, ends with `export default <name>;`, uses no forbidden identifier, uses strippable syntax, and has a sibling test; `changes` names every difference from the parent | `file_name`, `import`, `export`, `forbidden_identifier` (with the name), `syntax`, `no_test`, `unlisted_change` | Guide 02, "The rule file contract"; add the missing `changes` entry |
| 5 | `type_check` | `tsc --noEmit` (strict) over `api.ts`, `testing.ts` and your `rules/*.ts`, tests included | `type_error`, with file and line | Fix the type; use the types of `api.ts` |
| 6 | `rulebook_check` | `main.ts rulebook check`: schema, every key present, values in range, text caps, at most 8 thread types, at most one with `auto_open: true`, `team.min` at most `team.max` | `missing_key`, `bad_value`, `text_cap` | Add the key; shorten the sentence (200) or type description (300) |
| 7 | `rule_tests` | `node --test` over `rules/*.test.ts` | `test_failed`, with the test name; `step_timeout` for a hanging test | Run the test yourself (guide 02, step 6) |
| 8 | `default_check` | For every rule key that is not in `v000-base`: every handler, under the rule's default, on every recorded event of its hook, allows with no other effect | `default_not_noop`, with the key and hook | Make the default a no-op (below) |
| 9 | `base_equivalence` | Your rule files change nothing until the rulebook turns them on (below) | `not_equivalent`, naming the first differing event | Branch on `value`; keep the parent's behaviour at the parent's values |
| 10 | `smoke` | The scripted forum trial with your rulebook ends before its wall clock, `valid`, with zero rule errors and zero notices dropped by the caps. It need not complete its tasks: a strict rule may refuse what the script does | `rule_error` (with the key; code `timeout` for a loop), `notifications_dropped`, `smoke_no_end` | Guard every handler against unusual events; notify less often |
| 11 | `real_smoke` | Only with `--real-smoke`: one real task runs valid with zero rule errors | | Not for you |

**Step 8, worked.** You add `review.close` with values `off` and `reviewer`, default `off`, and its `task.close`
handler refuses a close with no review post whatever the value. The gate calls the handler under `off` on every
recorded `task.close` event and gets a refusal: a `fail` record of step `default_check`, code `default_not_noop`,
key `review.close`, naming the hook `task.close`. Fix: return `allow()` first when `value === "off"`. A default that only notifies fails the same way: a
no-op default returns nothing at all.

**Step 9, worked.** It answers one question: do your rule files change anything before your rulebook turns them on?
Run A plays the recorded scripted scenarios against the parent as it is. Run B plays them against the parent's
`rulebook.yaml` with your `rules/` folder, each key you added set to its default and each key you removed dropped.
The traces must be equal. Say you edit the built-in `thread.notify` to add a value `owners`, and while doing so
change what `mentions` does: under the parent's rulebook (`general` uses `mentions`) a post is now routed
differently, and the step fails naming the first event that differs. Fix: leave the existing values' behaviour
exactly as it was and put the new behaviour only under the new value. If you remove a rule whose value in the
parent was not a no-op, the step is recorded as `skip` with code `rule_removed`: it does not fail, and the effect of
the removal is judged by evaluation.

What steps 8 to 10 do not prove: they run scripted agents, so they show your rules are harmless to the script, not
that they help real models. That is what evaluation is for.

## Before the evaluation

The Evolver team's text for this section (the host's checks of your output and of your check plan) is to be
supplied. Draft from the frozen interface: after your session the host checks that your output files exist, that
nothing outside your child folder changed, that your version differs from its parent, that inside it only
`rulebook.yaml`, `rules/` and `manifest.json` changed, the size of the change, that no task id, repository name or
text from a task statement appears in your rules or rulebook, that the full gate passes on its own copy, that your
check plan is valid (two forms of expected decision: guide README and guide 03), and that `proposal.md` has its
required sections. A failure of one of these gives you one short repair turn, except an unchanged version.

## How your version is evaluated (background)

Text supplied by the Evolver team (WE5.8, part B).

You do not evaluate your version yourself and you cannot see the evaluation: the host runs it after your session,
once the full gate has passed on its own copy. What follows tells you what is measured, so you know what counts.

- The host runs your version on the EVOLVE tasks, one trial per task per pass, in the same harness for every
  version (same kernel, same models and thinking levels, same limits). A trial is one attempt by the forum to
  solve one task; the task's hidden tests grade it afterwards: pass (1) or fail (0).
- Each trial is classified from its trace:
  - **valid**: the kernel ran normally and the trial was graded. It counts as passed or failed.
  - **rule_invalid**: a rule handler threw at least once (`rule_errors > 0` in `summary.json`). The trial counts
    as a **fail**, even if the task passed, and it is never re-run. A rule that throws costs you every task it
    throws on, so test the unusual paths of your handlers (guide 02).
  - **infra_invalid**: the trial failed for a reason outside your rules: the sandbox did not start, the
    kernel refused its configuration, the model API failed, the run was killed, or no grade exists. Such a
    trial is left out of the score and may be run again.
- The score of a pass is passed / (passed + failed + rule-invalid trials). Infra failures are reported
  separately and do not count either way.
- A trial is only ever compared with trials of the same kernel, the same version content and the same settings;
  your version is identified by the hash of its `rulebook.yaml`, `rules/`, `playbook/` and `team/`, so any change
  to those files makes a new version.
- What decides whether your change is kept is in the host's gates (canary, full pass, confirmation); what you can
  influence is that your rules do not throw, that the decision you named in your check plan really appears in
  the traces, and that the version solves tasks.

The evaluation command (`evaluate.sh`) and its results file belong to the host: you cannot run it, read it or see
its results. A version's `manifest.json` `scores` is written by it and cleared by `new_version.sh`; leave it alone.

## Common mistakes

- The value left at the default: an added rule with its key at `off` does nothing, so no decision can appear.
- An expected hook the rule does not handle, or an effect that hook does not accept.
- A treatment task the parent does not fail consistently, or whose parent traces already show the decision.
- A difference from the parent with no `changes` entry, or a `changes` entry with no `why`.
- A file written into the version folder (`proposal.md`, notes, a backup of a rule): only the five entries are
  allowed. Your own files go to the output folder.
