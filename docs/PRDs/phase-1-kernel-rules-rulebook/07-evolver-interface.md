# 07 — Evolver interface

Status: draft for implementation · Phase 1.
Requirement ids here start with `E-`. This document defines everything the Evolver (phase 2) will be handed:
what it may edit, the gate its output must pass, how a version is evaluated, and the guides it reads. Phase 1
builds and proves this interface; it does not build the Evolver.

The Evolver is built in parallel by a second team (`../phase-2-evolver/`, `../parallel-work-plan.md`). The
contracts in this document are frozen jointly in milestone MC (days 1–2, tag `phase1-contracts`) in
`decorum/evolver/contracts/`. Three parts of this interface are owned by the Evolver team and are marked so
below: `evaluate.sh` with its collector (E-15, E-16), the coding agent's half of the dry run (E-12), and the
dataset splits (E-15b).

---

## 1. The editable surface

- **E-1** The Evolver works on a copy of a parent version folder. It may change, inside that copy only:
  `rulebook.yaml` (sections `forum` and `thread_types`), files under `rules/`, and `manifest.json`
  (`summary`, `changes`).
- **E-2** It may not change `limits` or `norms` in the rulebook, anything under `playbook/` or `team/`, or
  anything outside its version folder. The gate checks each of these against the parent. A version folder
  holds only the entries of V-1, so the Evolver's proposer writes its own files (`proposal.md`,
  `check_plan.json`, and any hook request, E-11) to an output folder outside the version folder. It does not
  write under `evolver/hook-requests/`; the host files its requests there.
- **E-3** Allowed moves:

  | Move | Example |
  |---|---|
  | Change a value | `task.start: deps_done` |
  | Add, remove or rename a thread type; change its description or values | A `review` type with `thread.tools: no_edit` |
  | Add a rule: one file, one test, one key in the rulebook | `task.verify` (the worked example below) |
  | Change a built-in rule's code, with its test | Add a value to `thread.notify` |
  | Remove a rule file and its key | Only if no other rule reads it through `state.rulebook` |

- **E-4** Every change is listed in `manifest.json` `changes` with the component, the key, what changed and why
  (the failure pattern it addresses). The gate fails if the rulebook or `rules/` differ from the parent in a way
  no `changes` entry names.
- **E-4a** The Evolver's proposer may read, but not change: the whole of `decorum/kernel/` and the whole of
  `decorum/prompts/` (both are present and readable in its workspace; the gate's dynamic steps need the
  kernel's code, goldens and corpus), the parent's version folder and `v000-base` (the gate compares with
  both), the version folders copied into its evidence, and under `evolver/` exactly this list:

  | Under `decorum/evolver/` | Readable by the proposer |
  |---|---|
  | `guides/` (starting at `guides/README.md`), `reference/`, `contracts/`, `check.sh`, `new_version.sh`, `kernel.lock` | Yes |
  | Everything else: `README.md`, `evaluate.sh`, `collect.py`, `loop/`, `splits/`, `runs/`, `results/`, `lock_kernel.sh`, `generate.sh`, `hook-requests/` | No; not in the workspace |

  `kernel.lock` is on the readable list because the gate reads it (steps 1 and 2): it is physically present,
  read-only, in the proposer workspace. The workspace is an exported copy that the Evolver's host assembles,
  not a checkout: it holds no project git history. The comparison rulebooks (`c-hand`, `c-star`, `c-open`,
  E-17) are never in it, and neither is any version folder other than those named above. So the proposer
  never sees the VALIDATION or TEST task lists, any run, a grade, or a comparison rulebook; it reads its own
  gate result from the folder it names with `check.sh --workspace --out`. A hook request is
  written to the proposer's output folder (`out/hook-requests/`) and filed by the host (E-11). The exact
  workspace paths are defined in `../phase-2-evolver/02-architecture.md` section 9.1; that section is the
  definition, and this list must equal it.

## 2. Creating a version

- **E-5** `decorum/evolver/new_version.sh <parent> <name> [--dest <versions-dir>]` copies the parent (a name
  or a directory path) to `<versions-dir>/<name>` (default `decorum/versions/`). `<versions-dir>` must be the
  `decorum/versions/` folder of a tree that holds `decorum/kernel/` beside it (a checkout, or the exported
  copy of the proposer workspace), because rule files import types by the relative
  path `../../../kernel/src/api.ts`. The script sets `parent` and `parent_sha256`, clears `changes` and
  `scores`, sets `created_at`, and writes the locked kernel hash, read from `kernel.lock`. It runs no git
  command, so it needs no git history. Exit codes: 0 the folder was created; 1 usage error (bad arguments, a
  name that does not match the pattern); 2 failure (the parent is missing, the destination exists,
  `kernel.lock` is missing or unreadable, a write failed). On 1 or 2 nothing is left at the destination.
  Version names match `v[0-9]{3}-[a-z0-9-]+`;
  comparison rulebooks use `c-[a-z0-9-]+`. `v000-base` is the only version with no parent (the root). The
  Evolver's archive ids (`c000`, `cNNN`) are not folder names; its own records map each id to a version folder
  named by this pattern.

## 3. The check gate

`decorum/evolver/check.sh <version-dir> [--real-smoke] [--out <dir>] [--workspace]`

- **E-6** The gate has static steps and dynamic steps.
  - Steps 1 to 6 are static. All of them run, and every failure is reported, so one run shows every static
    problem.
  - Steps 7 to 11 are dynamic. They run only if the static steps passed, and stop at the first failure.
  - Each step prints `PASS <step>`, `FAIL <step>: <message>` or `SKIP <step>: <message>`. The full result is
    written to `<dir>/check-result.json` when `--out` is given, otherwise to
    `decorum/evolver/results/<version name>/check-result.json`, as a list of check-result records
    `{ step, status, code, message, file, line, key, seconds }` (`check-result.schema.json`, frozen in MC).
    Nothing is written inside the version folder.
  - The check-result record. `step` is an open string: a reader must accept a name it does not know. The
    names written today are `manifest`, `kernel_hash`, `frozen_content`, `outside_change`, `static_checks`,
    `type_check`, `rulebook_check`, `rule_tests`, `default_check`, `base_equivalence`, `smoke` and
    `real_smoke` (a step that passes or is skipped writes one record, step 3 two; a failing step writes one `fail`
    record per finding, so every static problem is reported; `contracts/cli.md` section 3.1). `status` is fixed: exactly one of `pass`,
    `fail`, `skip`. A step or part that did not run is recorded as `skip` with a `code` that says why:
    `static_failed` (a dynamic step after a static failure), `earlier_failure` (a dynamic step after a failed
    dynamic step), `not_requested` (step 11 without `--real-smoke`), `workspace` (below) or `rule_removed`
    (E-6a). A `skip` never fails the gate.
  - Where it runs. The gate runs in two kinds of tree: a checkout of the repository (the main checkout, or
    the host's checkout of branch `evolver/main`) at the lock commit or any later commit; and, with
    `--workspace`, the exported copy the Evolver's host assembles for its proposer
    (`../phase-2-evolver/02-architecture.md` section 9.1), which holds no project git history. The gate finds
    the root of the tree from its own path (`decorum/evolver/check.sh`), never from git, and takes
    `node_modules` from `DECORUM_NODE_MODULES` when the tree has none. Besides the version folder it needs,
    under `decorum/versions/` of that tree, the parent's folder and `v000-base`; read-only is enough. Two gate
    runs on different version folders may run at once.
  - The version folder may be outside `decorum/versions/`. `check.sh <version folder>` accepts any path to a
    version folder, as `evaluate.sh` does: the Evolver's host runs the full gate on its own copy of a
    candidate, which lies under its run folder and not under `decorum/versions/`
    (`../phase-2-evolver/02-architecture.md` EA-54). The tree whose kernel, lock and git state are checked is
    still the one `check.sh` itself lies in. The parent is then looked up first beside the version folder (a
    sibling folder with the parent's name) and then under `decorum/versions/` of the tree; `v000-base` is
    taken from `decorum/versions/` of the tree. A version folder outside the tree is never an "outside
    change" of step 3.
  - `--workspace` is how the proposer runs the gate. It requires `--out`, and `--real-smoke` with it is a
    usage error. Step 2 compares hashes only and runs no git command; it does not compare the two
    `kernel.lock` tooling paths (`lock_kernel.sh`, `generate.sh`), which are not in the workspace (E-4a). The
    outside-change part of step 3 is recorded as `skip` with code `workspace`, because the Evolver's host
    enforces it with its own diff guard (`../phase-2-evolver/03-gates-selection-and-acceptance.md` G0.2).
    Every other step is the same. The host then re-runs the full gate, without `--workspace`, on its own
    copy; that run is the one that decides.
  - What it writes. The gate writes only under the result folder (`--out`, or the default above) and under
    `$TMPDIR` (the temporary repositories of steps 9 and 10, test scratch files). It writes nowhere else, so
    it passes on a tree in which everything except those two folders is read-only. It takes no git lock: it
    runs no git command that writes, and its read-only git commands run with `GIT_OPTIONAL_LOCKS=0`.
    `$TMPDIR` must name a writable folder; the Evolver's host sets it to a scratch folder inside the
    workspace.
  - Exit codes: 0 no step failed; 1 a step failed; 2 usage or environment error.
  - Each step has a time limit (120 s; 300 s for steps 9 and 10; the trial's wall clock plus 10 minutes for
    step 11); exceeding it is a failure with code `step_timeout`.

  | # | Step | What it does |
  |---|---|---|
  | 1 | manifest | Parses `manifest.json`; `api_version` supported; `kernel_sha256` equals `evolver/kernel.lock`; the parent exists and `parent_sha256` matches it. The root version has no parent and skips the parent checks |
  | 2 | kernel hash | Recomputes the hash of every hash-locked path from the files in the tree (`main.ts hash tree <path>`, V-3) and compares each with the value `evolver/kernel.lock` records for that path (E-7); `main.ts hash kernel` must equal the lock's `kernel_sha256`. No git history is needed, and a change to a hash-locked path fails here whether it is committed or not. In a checkout (no `--workspace`) in which the lock commit is reachable, the step also runs `git diff --quiet <lock commit> -- decorum/kernel decorum/prompts decorum/evolver/contracts decorum/evolver/check.sh decorum/evolver/new_version.sh decorum/evolver/lock_kernel.sh decorum/evolver/generate.sh`, so a kernel edit committed together with a new lock is caught. The hash-locked paths are exactly these seven: `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh` and `decorum/evolver/generate.sh` (the last two are the `kernel.lock` tooling; `prompts/` is also covered by the kernel hash, V-3). `guides/` and `reference/` are not hash-locked: they may be fixed in M6b without a relock, and the Evolver records the guides' git commit in each run's `state.json` (`guides_commit`). The Evolver team's files (`evaluate.sh`, `collect.py`, `loop/`) are not in the list either, so its commits do not fail the gate |
  | 3 | frozen content | Two parts, one record each. `frozen_content`: `limits`, `norms`, `playbook/` and `team/` equal the parent's (the root is compared with the copy recorded by `lock_kernel.sh`). `outside_change`: the tree has no uncommitted change (a modified, staged, deleted or untracked file that is not git-ignored, as `git status --porcelain` lists them) outside the version folder, ignoring other folders under `decorum/versions/` (the parent and sibling candidates), `decorum/evolver/hook-requests/` (the host or a person files requests there), `decorum/evolver/guides/` and `decorum/evolver/reference/` (not hash-locked, step 2), the Evolver team's files (`decorum/evolver/evaluate.sh`, `decorum/evolver/collect.py`, `decorum/evolver/loop/`), and the git-ignored `results/`, `runs/`, `splits/`. Only uncommitted changes count. A commit made after the lock (a later phase 1 milestone, the Evolver team's files, a version promoted on branch `evolver/main`) never fails this part; a committed change to a hash-locked path is step 2's job. With `--workspace` this part is skipped (`skip`, code `workspace`) |
  | 4 | static checks | Each rule file: file name equals `<key>.ts`; only type imports; default export is the last statement; no forbidden identifier (R-10); strippable syntax (R-11); a sibling test file exists. `changes` covers every difference from the parent (E-4) |
  | 5 | type check | `tsc --noEmit` over the kernel API and the version's `rules/` |
  | 6 | rulebook check | `main.ts rulebook check`: schema, completeness, text caps (R-13, R-17 to R-22) |
  | 7 | rule tests | `node --test` over `rules/*.test.ts` |
  | 8 | default check | For every rule key that does not exist in `v000-base`: every handler, called under the rule's default value on each matching entry of the recorded corpus, returns allow and no other effect (R-3). Built-in keys are skipped |
  | 9 | base equivalence | See E-6a |
  | 10 | smoke | The scripted forum trial runs with this version's own rulebook. It must end before the wall clock with `valid` true, zero rule errors and zero notifications dropped by the caps. It does not have to complete its tasks: a restrictive rule may legitimately refuse what the script does |
  | 11 | real smoke (with `--real-smoke`) | One real task from the `ansible-smoke` dataset runs with `valid` true and zero rule errors. Its pass or fail is reported, not required. The Evolver's proposer never uses this step: it has no trial-model key. (The word "canary" names 3-task runs of the Evolver team only: stage 1 of its loop, and the check of each comparison rulebook, E-17) |

- **E-6a Base equivalence (step 9).** It answers one question: do this version's rule *files* change anything
  before its rulebook turns them on? Run A: the golden scripted scenarios against the parent folder as it is.
  Run B: the same scenarios against the parent's `rulebook.yaml` with this version's `rules/` folder, where each
  key this version adds is set to its default and each key it removes is dropped. The normalised traces of A
  and B must be equal. Both runs are made on the spot, so no stored goldens are needed for a non-root parent.
  For the root version, B is compared with the goldens recorded by `lock_kernel.sh`. If the version removes a
  rule whose value in the parent was not a no-op, the step is recorded with status `skip` and code
  `rule_removed`, which does not fail the gate; the change is then a matter for evaluation.
- **E-7** `evolver/kernel.lock` is a JSON file. Its format is frozen in MC (`contracts/layouts.md`, WC.3;
  fixture `contracts/fixtures/kernel.lock`):

  ```json
  { "schema_version": 1, "api_version": 1,
    "kernel_sha256": "<output of hash kernel>",
    "commit": "<git commit the hashes were taken at>", "locked_at": "<ISO time>",
    "paths": { "decorum/kernel": "<sha256>", "decorum/prompts": "<sha256>",
               "decorum/evolver/contracts": "<sha256>", "decorum/evolver/check.sh": "<sha256>",
               "decorum/evolver/new_version.sh": "<sha256>", "decorum/evolver/lock_kernel.sh": "<sha256>",
               "decorum/evolver/generate.sh": "<sha256>" } }
  ```

  `kernel_sha256` is what `hash kernel` prints and what every manifest and `results.json` carries. `paths`
  holds one `hash tree` value (V-3) per hash-locked path; step 2 recomputes them, so the gate needs the file
  and the tree and nothing else. The lock covers the
  seven hash-locked paths of step 2: `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`,
  `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh` and
  `decorum/evolver/generate.sh`. It does not cover
  `guides/` or `reference/`: a guide fix needs no relock and voids no run, and the Evolver records the guides'
  git commit in each run's `state.json` (`guides_commit`, fixed when the run is initialised: a run reads the
  guides at that commit, and a later fix reaches later runs only). Only a person changes the lock,
  with `evolver/lock_kernel.sh`, after a reviewed kernel change. The script refuses to run if the kernel tests
  fail; regenerates the forum goldens and the corpus; never regenerates the pinned comparison-mode goldens; and
  with `--relock-versions` re-runs the gate on every version and updates each manifest's `kernel_sha256`.
- **E-8** The corpus for step 8 (`kernel/test/golden/corpus.jsonl`) holds pairs of event and state view,
  recorded while the golden scenarios run. It has at least 20 pairs for each hook that fires more than once per
  trial and every occurrence for hooks that fire once (`trial.start`, `trial.end`, `plan.submit`). A test
  asserts that every hook appears in it.

Step 9 proves that new or changed rule code has no effect until the rulebook turns it on. It runs on scripted
agents, so it does not prove a version is harmless with real models; that is what evaluation is for.

## 4. Guides

- **E-9** Hand-written guides in `decorum/evolver/guides/`, each under 300 lines. The proposer reads `guides/`
  and `reference/` but not `evolver/README.md` (E-4a), so every guide is complete without that file and links
  to no path the proposer cannot read. Guides are not hash-locked (E-6 step 2).

  | File | Must contain |
  |---|---|
  | `README.md` (in `evolver/`) | For people; the proposer cannot read it. Who owns which file under `evolver/`; the commands a person runs: evaluate, run one scripted trial, run one real task, lock the kernel; a pointer to `guides/README.md` |
  | `guides/README.md` | Where the proposer starts. The map of `decorum/`; the editable and readable surface (E-1 to E-4a); the two commands it may run: new version, check (`check.sh --workspace --out`); where its own files go (the output folder: gate result, proposal, check plan, hook requests); the two forms an expected decision in a check plan may take (below) |
  | `01-how-a-trial-runs.md` | Manager, members, plan, tasks, threads and types, from the first prompt to grading; where each hook fires on that timeline; the fixed frame every rulebook shares |
  | `02-writing-a-rule.md` | The rule file contract; the worked example in section 6, step by step; both levels of the test harness; how to add the key to the rulebook; common mistakes (a default that is not a no-op, forbidden identifiers, deferring to a non-manager, text over the caps) |
  | `03-reading-a-trace.md` | Trace schema 2 event kinds; how to find refusals, deferrals, stalls, reopened tasks and rule errors; how to tell which rule, value, hook and effect produced a decision (TR-4a); the per-rule, per-hook evaluation and effect counts in `summary.json`, and that they count handler returns, so a rule listed in `also_refused` is counted too (TR-5); how to read those counts for an expected decision (below); what `valid: false` and each `validity` value mean |
  | `04-checking-and-evaluating.md` | Each gate step, what a failure of each looks like and how to fix it; the check-result record and its three `status` values; `check.sh --out` and `--workspace`: what the proposer's own run skips, and that the host re-runs the full gate; how a version is evaluated and what a result records, as background: the proposer cannot run `evaluate.sh`, read it or see `results.json` (this text is supplied by the Evolver team; phase 1 owns the file) |
  | `05-limits.md` | What rules cannot do: no model calls, no I/O, no actions of their own (a rule can stop, hold, notify or reroute, not create), no tool-input changes, no prompt edits, no limit changes, manager-only approvals; what is prevented, detected and prompt-only; how to ask for a hook: the proposer writes the request file to its output folder and the host files it (E-11) |

  Expected decisions. The Evolver's proposer names, in its check plan, the rule decision it expects its
  change to produce. The guides (`guides/README.md` and guide 03) describe the two permitted forms:

  | Form | Effect | Count | Valid when |
  |---|---|---|---|
  | Appearance | `refuse`, `defer`, `notify` or `route` | `min_count` of at least 1 | In every traced attempt of the parent on each treatment task, the count for that rule, hook and effect is below `min_count` |
  | Removal | `refuse` or `defer` | `max_count` 0 | The parent's count is at least 1 in every traced attempt on that task |

  `allow` is not a permitted expected effect: allows are counted, not logged, and a rule that only allows
  shows nothing a trace can confirm. Both forms read the per-rule, per-hook effect counts of `summary.json`
  (TR-5), so the kernel needs no change for them. The check plan itself (`check_plan.json`) is defined in
  `../phase-2-evolver/02-architecture.md`; the Evolver team supplies this guide text and phase 1 owns the
  files.

  Draft guides are due with tag `phase1-m6a` (W6.9), with Q-M6-8 passing on them: the Evolver's setup check
  and its proposer read them from that tag on. M6b revises them from the two dry-run reports (W6.6).

- **E-10** Generated references (P1), written by `decorum/evolver/generate.sh` and checked by a test that fails
  if regenerating changes them:

  | File | Generated from |
  |---|---|
  | `reference/hooks.md` | `kernel/src/api.ts`: each hook, when it fires, its event fields, the effects it accepts |
  | `reference/state.md` | `kernel/src/api.ts`: every field and helper of the state view |
  | `reference/rulebook.md` | The registry for a given version: every key, scope, values, default, enforcement class, the `describe` sentence for each value, and which file implements it |
  | `reference/constants.md` | `kernel/src/constants.ts` |

  If P1 is cut, these four are written by hand once and marked "not generated". `generate.sh` is hash-locked
  (E-6 step 2), so if it is kept the script is committed in M6a, before the lock (W6.1); M6b only runs it. The
  generated files under `reference/` are not hash-locked.

## 5. Hook requests

- **E-11** When a wanted rule cannot be expressed, a hook request is written: a file `<date>-<slug>.md` with
  the rule that was wanted, the failure pattern in traces that motivated it, the hook, event field, state
  field or effect that is missing, and the nearest expressible alternative. The Evolver's proposer writes the
  file to its output folder, and the host files it as `decorum/evolver/hook-requests/<date>-<slug>.md`. The
  proposer cannot read or write `hook-requests/` (E-4a). A person adds the file there directly. The dev team
  decides. Extending the kernel bumps `API_VERSION` only when an existing type
  changes; adding a hook or a state field does not.

Known gaps to expect requests for, recorded now so nobody rediscovers them:

| Wanted | Missing in phase 1 |
|---|---|
| A member, not the manager, approves a close | Member approvers for `defer` |
| A rule that creates a review task or opens a thread by itself | Effects that act; rules can only stop, hold, notify or reroute |
| Restricting who sees the plan | A hook on `list_tasks` |
| Rules that depend on what a post says | Post text in the state view; only the post's `kind` tag is visible |

Phase 1's search space is therefore manager-led forums. Say so in any write-up.

## 6. Worked example and dry-run exercise

The example rule is **`task.verify`**: a task may not close unless its owner ran a successful test command while
working on it. It is chosen because it uses the tool-call history in the state view, is easy to check in a
trace, and is not in the base.

```ts
// versions/v001-example/rules/task.verify.ts
import type { RuleFactory } from "../../../kernel/src/api.ts";

const TEST_COMMAND = /\b(pytest|go test|npm (run )?test|yarn test|cargo test|mvn test|tox|rspec|jest|mocha)\b/;

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.verify",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["off", "test_run"] },
  default: "off",
  describe: {
    off: "Verification: nothing is required before closing a task.",
    test_run: "Verification: a task closes only after its owner ran a test command that succeeded while working on it.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (value === "off" || event.actor.role === "manager") return allow();
      const ran = state.toolCalls(event.actor.name).some(
        (c) => c.task === event.task && c.tool === "bash" && !c.is_error && TEST_COMMAND.test(c.command),
      );
      return ran ? allow() : refuse("Run the tests that cover this task and close it once they pass.");
    },
  },
});
export default rule;
```

Its limits should be stated in its test file: it sees the first 200 characters of a command and the last 200
tool calls, and it trusts `is_error`.

- **E-12** The dry-run exercise (acceptance criterion AC-10) has two halves. Phase 1 performs the first: a
  person who did not write the kernel. The Evolver team performs the second as part (b1) of its setup check
  (step E7; defined in `../phase-2-evolver/05-evaluation-protocol.md` section 5): a
  coding agent started in the Evolver's real proposer workspace, with no context except read access to the
  paths in E-4a. The workspace and its exact paths are defined in `../phase-2-evolver/02-architecture.md`
  section 9.1; this document does not repeat them. The agent runs the gate as `check.sh --workspace --out`; the
  host re-runs the full gate on its own copy. Each creates `v001-example` from `v000-base`, adds `task.verify` with a test that includes a
  scripted trial in which a member's first `close_task` is refused by `task.verify` and its second succeeds
  after a test command, sets `task.verify: test_run`, records the change in the manifest, and passes
  `check.sh`. One real task then runs on the result and ends with `valid` true and zero rule errors: the person
  runs it; for the agent the Evolver loop runs it, because the proposer workspace holds no trial-model key.
  Each writes down every point where the guides were unclear, and phase 1 fixes the guides from both reports;
  the fixes need no relock (E-7). Afterwards `git status` shows no change outside
  `decorum/versions/v001-example/` and `decorum/evolver/results/` (for the agent: outside the child version
  folder and the output folder of its workspace, as that section defines them).
  Fallback: if Evolver step E7 slips, M6b and AC-10 close on the person's half alone; the agent's half is run
  and reported when E7 completes.

## 7. What a run gives back

- **E-13** For each trial the Evolver can rely on these, all in the trial's `agent/decorum/` folder:

  | File | Use |
  |---|---|
  | `summary.json` | `valid`; `validity`; `infra_reason`; `rule_errors`; cost; per rule and hook: evaluations and counts of allow, refuse, defer, notify, route, errors, counted per handler return (TR-5); per rule: text characters; plan and task outcomes; version and kernel hashes; rule mode (`rule_mode` and the map `rule_modes`) |
  | `forum.jsonl` | Every event; each rule-decision event (`decision`, `notification`, `routing`; TR-4a) carries rule, value, hook, effect, task, thread, thread type, member and reason; a `decision` also carries the tool call id, which joins it to the session file, and lists in `also_refused` and `also_deferred` the other rules that answered |
  | `sessions/<agent>/` | Each agent's full session: one folder per agent, holding exactly one `.jsonl` file |

  **Rule-decision logging.** Every refuse, defer, notify and route decision is one event in `forum.jsonl` (rule,
  hook, effect, task, thread, member, reason). Allow decisions are counted (evaluations and allows per rule and
  hook in `summary.json`) but not logged one by one. Rule errors are logged as events. This is what "the kernel
  logs every rule decision" means in all documents.

  The trial's grade is in `results.json` from `evaluate.sh`, not in `summary.json`. This trial folder layout is
  frozen in MC (WC.5), together with the job folder around it and the places a reward file may be
  (`contracts/layouts.md`). Rule activity (decisions by rule, hook and effect, rule-text characters, edits by
  tool) is in `summary.json` only; `results.json` does not carry it. The evidence layout the proposer reads (`sessions/<member>.jsonl` and rendered files) is
  a different thing: the Evolver team's `digest.py` produces it from these folders.
- **E-14** Phase 1 does not provide the search loop, candidate selection, a train and validation protocol, or
  accounting for the Evolver's own spend. Those belong to phase 2. The Evolver team builds them in
  `decorum/evolver/loop/`.

## 8. Evaluating a version

One command scores every trial of every later experiment the same way. Phase 1 defines its contract here; the
contract is frozen in MC (`contracts/cli.md`, `results.schema.json`); the Evolver team builds the command
(step E5).

- **E-15** `decorum/evolver/evaluate.sh <version> <dataset> [--attempts n] [--tasks id,id,…|@file]
  [--mode forum|single|vote|peer-review] [--backend local|prime|faux]
  [--rule-mode all=enforce|all=describe_only|<rule-key>=describe_only]... [--concurrency n] [--max-cost-usd x]
  [--abort-after-invalid n] [--retry-infra n] [--resume] [--out dir] [--no-manifest-write]
  [--allow-unlocked] [--dry-run]`. Owned by the Evolver team; the contract is frozen in MC.
  - `<version>` is a name under `decorum/versions/` or a directory path. One call evaluates one version; two
    calls with different output folders may run at once, also on the same version (the Evolver's parent
    sentinels are a second call with `--tasks`, started in the same window as the candidate's call, never
    part of its job).
  - `<dataset>` is the path of a dataset file in the format frozen in WC.5 (E-15b). It is a file path, not a
    name. `results.json` records it as `<slug>@<first 12 characters of the content hash>`, the slug being the dataset file's stem.
  - `--attempts n` (default 1): n attempts per task. An attempt is one trial of one task. Attempt k of every
    requested task is launched as one `run_baseline.sh` job, with no overrides, so `attempts[]` has one entry
    per attempt number. A pass is one run over all tasks of a split: a call with no `--tasks` and
    `--attempts 1` is one pass. The Evolver's noise run is five separate one-pass calls, each with its own
    `--out`, so each can be resumed and aborted alone. Replaces `--repeats`.
  - `--backend local|prime` launches through `run_baseline.sh` and, for Prime, the existing
    `base_forum/scripts/run_prime.py`, under the launcher section of `contracts/cli.md` (WC.4): version, task
    list, task concurrency, rule mode, dry run, job folder. `evaluate.sh` relies on no other launcher
    behaviour than these six settings, the launcher entry points and Prime resume (`cli.md` section 7.4), and the
    job and trial records `contracts/layouts.md` defines. Paid runs use Prime at about 10 parallel trials by default (the owner's stated intent); local
    is the fallback.
  - `--tasks`: run only these tasks of the dataset; recorded as `tasks_requested`.
  - `--rule-mode` (P0), repeatable, passed to the kernel (K-7a). `all=enforce` is the default.
    `all=describe_only` puts every rule in `describe_only` mode. `<rule-key>=describe_only` puts one rule in
    that mode and leaves the others enforced; give it once per rule. The Evolver's test arm "winner,
    describe_only" passes it for exactly the rules the winner added or changed relative to the base, so the
    comparison isolates enforcement of the evolved change. Limit: a change to a rulebook value cannot be made
    describe-only. An unknown rule key is a usage error (exit 2). `all=silent` is P2. Recorded as `rule_mode`
    and `rule_modes` (a map from rule key to `describe_only`, as in `summary.json`; never a list), and passed
    to the launcher, which passes it to the kernel (W4.24).
  - `--concurrency n`: task concurrency, recorded.
  - `--max-cost-usd x`: launch no further trial once recorded cost reaches x; `stopped: "max_cost"`.
  - `--abort-after-invalid n`: stop as soon as more than n trials are `invalid` or `infra_error` (after
    retries); `stopped: "too_many_invalid"`.
  - `--retry-infra n` (default 0): re-run each `infra_error` trial up to n times; only the last run is scored;
    `infra_retries` records the count.
  - `--resume`: with `--out` naming a folder whose `results.json` has `complete: false`, run only the missing
    trials.
  - `--out dir`: write there, not under
    `decorum/evolver/results/<version>/<dataset>@<hash>/<timestamp>/`.
  - `--no-manifest-write`: do not append to `manifest.json` `scores`.
  - `--backend faux`: free; see E-15a.
  - `--dry-run`: checks everything a real call checks before it launches (the arguments, the version folder,
    the dataset file, the task list, the rule keys of `--rule-mode`, and the kernel-hash check below), prints
    the launcher command of each job it would start (the launcher's own dry run), and stops. It launches no
    trial, spends nothing, and writes no `results.json` and no `scores` entry. Exit 0, or 2 with the message
    the real call would give.
  - Exit codes: 0 complete; 3 stopped by a cap; 2 usage or environment; 1 crash.
  - Kernel-hash check. With a non-faux backend it refuses to start (exit 2) when `hash kernel` differs from
    `kernel.lock`. Before `kernel.lock` exists (the Evolver's integration at `phase1-m4`) it runs only with
    `--allow-unlocked`, and `results.json` then carries `unlocked: true`. Unlocked results are never used for
    the noise run, the rounds, the finalists or the test. `--backend faux` makes no kernel-hash check.
  - `results.json` is rewritten atomically (temporary file, then rename) after every finished trial:

  ```json
  { "schema_version": 1, "complete": false, "stopped": null, "unlocked": false,
    "version": "v000-base", "version_sha256": "...", "kernel_sha256": "...",
    "dataset": "evolve-20@8d02c6a1daca", "tasks_requested": null,
    "mode": "forum", "rule_mode": "enforce", "rule_modes": {}, "backend": "local", "concurrency": 4,
    "models": { "manager": "...", "member": "..." },
    "thinking": { "manager": "...", "member": "..." },
    "attempts": [ { "attempt": 1, "job": "<job name>", "started_at": "...", "complete": true, "trials": [
      { "task": "<task id>", "trial_dir": "<absolute path to the folder holding summary.json>",
        "reward": 1, "outcome": "passed", "valid": true, "validity": "valid",
        "infra_reason": null, "infra_retries": 0, "rule_errors": 0, "end_reason": "manager_done",
        "cost_usd": 1.23, "duration_sec": 912, "grade_source": "verifier" } ] } ],
    "summary": { "pass_rate_per_attempt": [0.65], "mean": 0.65, "tasks_that_flipped": 0,
                 "invalid": 0, "infra_errors": 0, "cost_usd": 29.4 } }
  ```

  The numbers above are placeholders that show the shape, not results. `models` and `thinking` are the model
  ids and thinking levels of the job, read from its `config.json` (B-6). `rule_modes` is a map.
- **E-15a Faux backend.** No Docker, model key or verifier. Before M4 each trial is a copy of a WC.6
  fixture folder (`trial-decisions/`, or `trial-rule-error/` for a trial marked as a rule error); from M4 it
  is the kernel's `--faux smoke` trial run on the host against a temporary git
  repository with the given version, so a version's rule files really run. Phase 1 provides that scripted
  trial (W4.18); switching the faux backend to it is the Evolver team's work item WE6.2. `reward` comes from the file named
  by `DECORUM_FAUX_REWARDS` (keyed by version hash or `"*"`, then task id → list of rewards per attempt, with an
  optional activation override; default 1; the format is frozen in `contracts/cli.md` section 6); `grade_source: "faux"`,
  `cost_usd: 0`. The same file may mark a trial `infra_error`.
- **E-15b Splits.** The Evolver team creates three repository-disjoint splits from SWE-bench Pro, replacing the
  two datasets (evolve and held-out) of the earlier plan: EVOLVE (20 tasks), VALIDATION (20) and TEST (30).
  They are saved with `datasets.py save` under `decorum/evolver/splits/` (git-ignored; content hashes
  recorded) and frozen before the noise run. No task from the `ansible-smoke` repository is in VALIDATION or
  TEST, because that repository is used for real smoke runs during development. VALIDATION is used only for
  the Evolver's finalists and TEST only for its single test; phase 1 runs nothing on either. How the splits
  are built (exclusions, stratification, the seeded script, the hash record `splits/splits.lock.json`) is
  defined only in `../phase-2-evolver/05-evaluation-protocol.md` section 2. `v000-base`'s `playbook/` and
  `team/` are frozen before the noise run and the comparison rulebooks before round 1 (E-17).
  How a task id resolves to its instruction text and its metadata (repository, language, reference-patch
  size) is part of the frozen dataset format (`contracts/layouts.md`, WC.5).
- **E-16** Scoring rules, applied by one collector script and stated in its output:
  - Reward is read with today's precedence: `regrade/reward.json`, then `verifier/reward.json`, then Pier's
    result.
  - `validity` is `valid`, `rule_invalid` or `infra_invalid`. `rule_invalid`: `summary.json` reports
    `rule_errors > 0`; it takes precedence. `infra_invalid`: `summary.json` is missing or unparseable, or its
    `validity` is `infra_invalid` (TR-5), or no grade exists; `infra_reason` is one of `no_summary`,
    `kernel_crash`, `config_error`, `model_api`, `signal`, `sandbox`, `no_grade`.
  - Each `infra_reason` value has one source. `kernel_crash`, `signal` and `model_api` are copied from
    `summary.json` (`infra_reason`, TR-5). The collector sets the other four itself, in this order: `sandbox`
    when the launcher's trial record reports a failure outside the kernel (image, container or Prime
    sandbox); `config_error` when that record shows the kernel exited 2; `no_summary` when the summary is
    missing or does not parse for any other reason; `no_grade` when the summary is valid and none of the
    three reward places holds a reward.
  - A `--mode single`, `vote` or `peer-review` trial is classed the same way: its summary carries `valid`,
    `validity` and `infra_reason` too (TR-7). It is never `rule_invalid`, because those modes load no rule.
  - `outcome`: `passed`, `failed` (graded, reward 0), `invalid` (`rule_invalid`; counts as a fail, never
    retried) or `infra_error` (`infra_invalid`; excluded from the pass rate, retried under `--retry-infra`).
  - An `invalid` trial counts as a fail in the pass rate, so a broken rule cannot drop hard tasks from the
    score. An `infra_error` trial is excluded from the pass rate and reported separately; an `attempts[]`
    entry (one pass, when the task list is a whole split) with more than 10% infrastructure errors after
    retries is flagged.
  - The collector refuses to combine trials whose kernel hash, version hash, models, thinking levels, limits
    or rule mode (`rule_mode` and the `rule_modes` map) differ.
  - Unless `--no-manifest-write` is given and only when `complete` is true and `tasks_requested` is null,
    `evaluate.sh` appends one entry to the version's `manifest.json` `scores`:
    `{ dataset, mode, rule_mode, rule_modes, attempts, pass_rates[], mean, cost_usd, results_path }`.
- **E-17 Comparison rulebooks (`c-hand` P0; `c-star`, `c-open` P1).** Three version folders that differ from
  `v000-base` in values only, so fixed topologies can be compared with evolved rules inside the same kernel,
  playbook and team library:
  - `c-star`: no general thread; `thread.create: manager`; `thread.join: assigned`; `thread.read: participants`.
    Members talk only to the manager.
  - `c-open`: general thread with `thread.notify: all`; `thread.create: open`; `thread.join: open`;
    `task.assign: self_claim`; `plan.amend: any`. A flat team.
  - `c-hand`: the best rulebook a person on the team can write by hand in an afternoon, recorded with its
    reasoning. It is the bar an evolved rulebook has to clear, and a named arm of the Evolver's test. Its
    author reads only c000's noise-run evidence: the base version's attempts on EVOLVE, handed over by the
    Evolver team (the access path is in `../parallel-work-plan.md`). It is therefore written after the noise
    run and before round 1. Its author reads no candidate's evidence and no VALIDATION or TEST material.

  All three are frozen before round 1 of the Evolver's run: their `hash version` values are recorded in the
  run's `preregistration.md` and in `baseline-results.md`. Before the freeze each must pass `check.sh` and a
  3-task canary on EVOLVE with every trial valid and zero rule errors (launched by the Evolver team with
  `evolve.py setup-check --part c`, which calls `evaluate.sh --tasks`; about $5 each, about $15 for three,
  counted in the spend outside the protocol, which is up to about $150 in all). That canary is the only run a comparison
  rulebook gets before the test. The one exception is the slip fallback of `05-implementation-plan.md`, under
  which `c-star` and `c-open`, and never `c-hand`, are scored on EVOLVE. None of the three is ever present in
  the proposer workspace (E-4a). `v000-base`'s `playbook/` and `team/` are frozen earlier, before the noise
  run: `v000-base` is the Evolver's c000, and its `hash version` is recorded in the same two files. The rule
  mode `describe_only`, settable per
  rule (K-7a, P0; `--rule-mode <rule-key>=describe_only`, E-15), is the other test arm phase 1 must deliver.

  The existing vote and peer-review modes remain as external reference points. They do not share the forum's
  playbook, role cards or persistent sessions, so a forum win over them alone would not isolate the effect of
  rules.
