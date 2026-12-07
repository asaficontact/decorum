# Dry-run task for setup-check part (b1) (Silo-Bench Evolver)

The text after the rule below is the `TASK.md` of the agent's dry run in setup-check part (b1)
(`decorum/evolver_silo/loop/setup_check.py`, `DRY_RUN_TASK`; 05 section 5 part (b1), 07 Q-E7-3). It is this arm's
counterpart of `docs/PRDs/status/handover/dry-run-task.md` (phase 1's exercise of adding a rule to the kernel's
forum): here the agent adds one rule to a Silo version's `rulebook.py`.

Notes:

- Placeholders use the production prompt's `{name}` form: `{timeout_min}` (from `proposer.timeout_sec`),
  `{child_version}` = `v001-example`, `{parent_version}` = `v000-silo-base` (c000's version, the run's base). No
  candidates table, failure digest or never-passed tasks: the dry run is not a candidate and comes before any
  evidence exists.
- The host prepares the workspace exactly as for a round (`loop/workspace.py`, EA-47), with the parent
  `v000-silo-base` and the child `v001-example` made by this arm's `new_version.sh`. `evidence/` holds only an empty
  `history.md`.
- The text states the behaviour of the rule and nothing about how to write it: the exercise measures whether the
  guides (`decorum/evolver_silo/guides/`) alone are enough.
- The agent writes no `proposal.md` and no `check_plan.json`: the dry run is not a candidate, so stage 0's check plan
  validation does not apply. Its report goes to `out/dry-run-report.md`, which the host copies to
  `runs/setup/host/dry-run/`.
- What the host does after the session (not the agent's job, listed so the pass criteria are complete): the diff
  guard (only the child and `out/` changed), stage 0's check on its own copy of the child (Silo-Bench's validators,
  then one free scripted team run under the child), at most one repair turn with the production repair prompt, then
  one real team run of `v001-example` on one task of `setup-3` (valid, zero rule errors).

---

# Dry run: add one rule to a Silo-Bench team

Five language-model agents solve a puzzle together. Each holds one slice of the data, and no agent can solve the
task alone. In every round each agent takes one turn: it can post a message to another agent, read the messages
sent to it, wait, or finalize an answer. A fixed engine runs the rounds. A version's `rulebook.py` holds rules that
every agent is held to: before an action goes ahead, the rules that guard that action decide whether it may.

This session is a dry run. Its purpose is to find out whether the written guides are enough for a newcomer to add a
rule correctly. Work only from the files in this workspace, and write down every point where the guides were
unclear, incomplete or wrong. That report matters as much as the rule. You have {timeout_min} minutes.

## Your workspace

Your working directory is a small, self-contained copy made for this one session. There is no other checkout, no
project history and no network, and nothing outside it can be read.

- `repo/` is a copy of the parts of the project you need. It is its own git repository with a single commit, so
  `git -C repo diff` and `git -C repo status` show exactly what you changed.
- `repo/decorum/versions/{child_version}/` is the version you change. It is a fresh copy of `{parent_version}`,
  which sits beside it read-only. It is the only folder under `repo/` you may change.
- `repo/decorum/evolver_silo/guides/README.md` is where to start: it is the map of what you may read, edit and run.
  `repo/silo-bench/src/rules.py` is the rule format and its validator.
- `out/` is where you write your report. `tmp/` is your scratch space (`TMPDIR` points to it).
- You cannot run a team: there is no model and no network here. After the session the host checks your version
  and runs one real team under it.

## What to do

Add one rule to `repo/decorum/versions/{child_version}/rulebook.py`:

1. **Behaviour.** The rule is named `read_before_finalize`. It guards finalizing an answer: an agent may finalize
   only when it has no unread messages; otherwise the finalize is refused, and the refusal message tells the agent
   how many messages it has not read yet and what to do (read them, then finalize). It may block the same agent at
   most twice in one run.
2. **Statement.** Give the rule a statement, one plain sentence in the agents' own words, that every agent reads
   from its first turn.
3. **Record it.** List the change in the version's `manifest.json` (`changes`: the component, the key naming the
   file and the rule, what changed and why), and update its `summary`, as the guides describe.
4. **Check it.** Run the validator the guides name for this workspace on your version. Fix what it reports and run
   it again until it accepts both files.

Change nothing else: no other rule, not `wiring.json`, nothing outside `repo/decorum/versions/{child_version}/` and
`out/`. If the guides told you to do something you cannot do in this workspace, do not work around it: write it
down. If the rule you were asked for could not be written with the fields a check may read, say in your report what
was missing, and stop.

## Your report: `out/dry-run-report.md`

Use these headings:

1. `## Outcome` — whether the validator accepts your version, how many runs it took, and the files you changed.
2. `## Path through the guides` — the files you read, in order, and where you looked for something and did not
   find it.
3. `## Unclear points` — one numbered entry per point where a guide was unclear, incomplete, wrong, or disagreed
   with the engine's sources: the file and section, what it says, what you expected or needed, and how you resolved
   it (or that you could not). Include validator messages whose meaning or fix was not obvious. Write "none" only if
   there were none.
4. `## Suggestions` — optional; the smallest change to a guide that would have saved you the most time.

Do not copy guide text at length; cite file and section.
