# Dry-run task for setup-check part (b1) (draft for `loop/proposer_prompt.md`)

Hand-over to the engineer who owns `loop/proposer_prompt.md` (WE7.3: "`loop/proposer_prompt.md` (dry-run variant)").
The text between the two rules below is the `TASK.md` of the agent's dry run, the agent's half of phase 1's
dry-run exercise (phase 1 `07` E-12, AC-10, Q-M6-7; Evolver `05` section 5 part (b1), `07` Q-E7-3). Fold it in as
the dry-run variant; the production prompt is unchanged.

Notes for folding it in:

- Placeholders use the production prompt's `{name}` form: `{timeout_min}` (from `proposer.timeout_sec`),
  `{child_version}` = `v001-example`, `{parent_version}` = `v000-base`. No candidates table, failure digest or
  never-passed tasks: the dry run is not a candidate and comes before any evidence exists.
- The host prepares the workspace exactly as for a round (`02` section 9.1, EA-47), with the parent `v000-base` and
  the child `v001-example` made by `new_version.sh` (E-12: the child is made directly as `v001-example`, not as a
  run-slug version name). `evidence/` holds only an empty `history.md`.
- The text deliberately does not show the worked example of phase 1 `07` section 6: the exercise measures whether
  the guides alone are enough. It states the required behaviour of the rule (from E-12 and section 6) and nothing
  about how to write it.
- The agent writes no `proposal.md` and no `check_plan.json`: the dry run is not a candidate, so stage 0's check
  plan validation (CP-1 to CP-7) does not apply. Its report goes to `out/dry-run-report.md`, which the host copies
  to `runs/setup/host/dry-run/` and files with phase 1 (WE7.5). Simplest choice where the docs are silent.
- What the host does after the session (not the agent's job, listed so the pass criteria of Q-E7-3 are complete):
  the diff guard (only the child and `out/` changed), the full `check.sh` on its own copy of the child, at most one
  repair turn with the production repair prompt, then one real trial of `v001-example` on one task of `setup-3`
  (valid, zero rule errors) and the audit of the files the session opened (E-4a).

---

# Dry run: add one rule to a forum of coding agents

A team of coding agents fixes one software issue in a repository. A manager plans the work as tasks, assigns them to
members, and ends the trial. Members work, post in threads and close their tasks. A fixed kernel runs this forum. At
named points (hooks) the kernel asks the rules whether an action may go ahead. A rule is one small TypeScript file;
the rulebook (`rulebook.yaml`) sets the value of every rule.

This session is a dry run. Its purpose is to find out whether the written guides are enough for a newcomer to add a
rule correctly. Work only from the files in this workspace, and write down every point where the guides were
unclear, incomplete or wrong. That report matters as much as the rule. You have {timeout_min} minutes.

## Your workspace

Your working directory is a small, self-contained copy made for this one session. There is no other checkout, no
project history and no network, and nothing outside it can be read.

- `repo/` is a copy of the parts of the project you need. It is its own git repository with a single commit, so
  `git diff` and `git status` inside `repo/` show exactly what you changed.
- `repo/decorum/versions/{child_version}/` is the version you change. It is a fresh copy of `{parent_version}`,
  which sits beside it read-only. It is the only folder under `repo/` you may change.
- `repo/decorum/evolver/guides/README.md` is where to start: it is the map of what you may read, edit and run.
  `repo/decorum/evolver/reference/` lists every hook, state field, rulebook key and constant.
  `repo/decorum/kernel/src/api.ts` and `testing.ts` are the types and the test helpers.
- `out/` is where you write your report. `tmp/` is your scratch space (`TMPDIR` points to it).
- You cannot run a trial: there is no model key and no network here. After the session a real trial of your version
  is run for you.

## What to do

Add a rule with the key `task.verify` to `{child_version}`:

1. **Behaviour.** When a member closes a task, the rule allows it only if that member ran a test command that
   succeeded while working on that task; otherwise it refuses, and the refusal reason tells the member what to do
   (run the tests that cover the task, then close it). The manager is never refused by this rule.
2. **Values.** Two values: `off`, its default, under which it allows everything; and `test_run`, under which it
   behaves as in 1. Give each value the one-line description the guides ask for.
3. **Test.** A test file beside the rule that covers both values and includes a scripted trial in which a member's
   first close of a task is refused by `task.verify` and the second close succeeds after a successful test command.
   State the rule's limits in the test file (what it can and cannot see of the command history).
4. **Turn it on.** Set `task.verify: test_run` in the rulebook, forum-wide.
5. **Record it.** List the change in the version's `manifest.json` (`changes`: component, key, what changed and
   why), as the guides describe.
6. **Check it.** Run the gate as the guides say for this workspace:
   `repo/decorum/evolver/check.sh repo/decorum/versions/{child_version} --out out/check --workspace`.
   Fix what it reports and run it again until it exits 0.

Change nothing else: no other rule, no rulebook key other than `task.verify`, no limits, norms, playbook or team
files, nothing outside `repo/decorum/versions/{child_version}/` and `out/`. If the guides told you to do something
you cannot do in this workspace, do not work around it: write it down. If the rule you were asked for could not be
written with the hooks and state the kernel offers, write `out/hook-requests/task-verify.md` saying what was
missing, and stop.

## Your report: `out/dry-run-report.md`

Use these headings:

1. `## Outcome` — whether `check.sh --workspace` exits 0 on your version, how many runs it took, and the files you
   changed.
2. `## Path through the guides` — the files you read, in order, and where you looked for something and did not
   find it.
3. `## Unclear points` — one numbered entry per point where a guide was unclear, incomplete, wrong, or disagreed
   with the code or the reference: the file and section, what it says, what you expected or needed, and how you
   resolved it (or that you could not). Include gate findings whose meaning or fix was not obvious from the message.
   Write "none" only if there were none.
4. `## Suggestions` — optional; the smallest change to a guide that would have saved you the most time.

Do not copy guide text at length; cite file and section.
