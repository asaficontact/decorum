# Guides: start here

Five language-model agents solve a puzzle together. Each holds one slice of the data, and no agent can solve the task
alone. In every round each agent takes one turn, in which it can post a message to one other agent, read the messages
sent to it, wait, or finalize an answer. A fixed engine (Silo-Bench) runs the rounds and grades the run: **it passes
only if every agent finalized the correct answer.** Two files of a **version** shape how the team works:
`rulebook.py` (rules enforced on every agent alike) and `wiring.json` (who may message whom, plus extra prompt text
for single agents).

You improve one version so that the team solves more tasks it has never seen.

| Guide | What it covers |
|---|---|
| this file | What you may edit, read and run, the workspace, the free checks and their codes, the limits |
| [`01-how-a-team-run-goes.md`](01-how-a-team-run-goes.md) | Rounds and turns, the four actions, when a message arrives, how a run ends and is graded, the limits |
| [`02-reading-a-team-trace.md`](02-reading-a-team-trace.md) | `trial.md`, `summary.json`, `transcript.jsonl`, `rule_log.jsonl`, the session files, the failure labels, finding where a run went wrong |
| [`03-writing-rules.md`](03-writing-rules.md) | The rule format in full, every field a check may read, what is rejected, risks, worked examples |
| [`04-writing-a-wiring.md`](04-writing-a-wiring.md) | The wiring format in full, the text it adds to prompts, risks, worked examples |
| [`05-the-check-plan.md`](05-the-check-plan.md) | `out/check_plan.json` and `out/proposal.md`, the behaviour signature, the manifest entries, how the plan is used |

## The map

Your working directory is the workspace root. Every path in these guides starts there.

```text
TASK.md                             your task (the text you were given)
render_session.py                   prints part of an agent's session file (guide 02)
behaviour.py                        counts a behaviour signature in a trial folder (guide 05)
out/                                you write proposal.md and check_plan.json here
tmp/                                scratch files (TMPDIR points here)
evidence/                           read only: every candidate so far and its team runs (guide 02)
  history.md                        one row per trial of every candidate
  candidates/<cNNN>/
    version/                        the rulebook.py, wiring.json and manifest.json that candidate ran
    proposal.md, check_plan.json    what its proposer changed and predicted (the base, c000, has none)
    decision.json, meta.json        the outcome and the numbers behind it
    tasks/index.md                  one row per task: its class, every attempt and its result
    tasks/<task>/task.md            what the agents of that instance are asked (no agent's data, no answer)
    tasks/<task>/attempt-N/         one team run: attempt.json, trial.md, summary.json, transcript.jsonl,
                                    rule_log.jsonl, sessions/agent-<i>/agent-<i>.jsonl
repo/                               a git repository of its own, with one commit
  decorum/versions/
    <parent>/                       the version you start from (read only)
    <child>/                        your version: the one folder you edit
    <base>/                         the root version of this run (read only), when it is not the parent
  decorum/evolver_silo/guides/      these pages
  decorum/evolver_silo/silo/check_version.py   the validator command (below)
  decorum/evolver_silo/new_version.sh          made your child from the parent; you do not run it
  decorum/evolver/contracts/        frozen formats (manifest.schema.json describes manifest.json)
  silo-bench/                       the engine's own sources for what you edit (read only)
    src/rules.py                    the rule format, its limits, the validator, how a rule is checked
    src/wiring.py                   the wiring format and the text it adds to prompts
    src/transcript.py               how each field of a rule's view is counted; the failure labels
    src/vote.py                     how two answers are compared (`_key`)
    src/utils/metrics.py            how an answer is normalised before comparing (vote.py imports it)
    src/utils/prompts.py            what every agent is told: the tools and their call syntax
    decorum_rules.py                what a rulebook imports
    prompts/agents_profile.md       how these agents behaved in earlier baseline runs (dated; may be out of date)
```

A version folder holds exactly three files: `rulebook.py`, `wiring.json` and `manifest.json`. A task is one
generated instance, named `<task type>_s<seed>`. The engine's round loop itself is not in the workspace; guide 01
describes it.

## What you may change

`TASK.md` names the files this run lets you change ("In this run you may change ..."). There are three kinds of run:

| Run | You may change | Held fixed |
|---|---|---|
| rules | `rulebook.py` | `wiring.json` (every pair connected, no prompt changes) |
| topology | `wiring.json` | `rulebook.py` (no rules) |
| both | `rulebook.py` and `wiring.json` | nothing; change one of them per candidate unless one idea truly needs both |

In your child version only:

- the file or files of your run, as above;
- `manifest.json`: `summary`, and in `changes` one entry for each file you changed (guide 05 has the exact form).
  Leave its other members as they are.

Nothing else: not the other file of the version in a rules or topology run, not the parent, the base, the guides,
the engine's sources or the evidence. You cannot change the engine, the benchmark's own prompts, the tasks, the
model, the round limit or the context limit.

## What you may read

Everything under `repo/` and `evidence/`, `TASK.md`, `render_session.py` and `behaviour.py`. There is no network and
no other checkout. The expected answers are not in the workspace, by design: a trace says whether the run passed and
how many agents were right, never what the right answer was (guide 02, "What you cannot see").

## Where your files go

- `out/proposal.md` and `out/check_plan.json`: what you changed, why, and how the loop can see it act (guide 05).
  Never put them in the version folder.
- `tmp/`: scratch files, and nowhere else.
- Create nothing under `repo/` except your edits to the child's own files. A new file anywhere else in `repo/`
  (a backup copy, an editor's swap file, a `__pycache__` folder) is a change outside your child and fails the
  checks; a new file inside the child folder fails them too. Never write into `evidence/`.

## Commands

Python 3 and git are installed. Run from the workspace root.

```sh
# what you changed
git -C repo diff
git -C repo status --short

# the validators the host runs first: are the child's rulebook.py and wiring.json accepted, and if not, why
python3 repo/decorum/evolver_silo/silo/check_version.py repo/decorum/versions/<child>

# the two files in bytes, and the lines added and deleted per file (the limits are in TASK.md)
wc -c repo/decorum/versions/<child>/rulebook.py repo/decorum/versions/<child>/wiring.json
git -C repo diff --numstat

# part of an agent's session, by line numbers or by text (guide 02)
python3 render_session.py evidence/candidates/<id>/tasks/<task>/attempt-1/sessions/agent-0/agent-0.jsonl --from 4 --to 13
python3 render_session.py <session file> --grep submit_result

# a behaviour signature counted in every trial of a candidate (the count the check plan uses; guide 05)
python3 -c 'import sys, json, glob, pathlib, behaviour
x = json.loads(sys.argv[2])
for f in sorted(glob.glob(f"evidence/candidates/{sys.argv[1]}/tasks/*/attempt-*/")):
    print(f, behaviour.count(pathlib.Path(f), x))' <parent-id> '{"metric": "rule_blocks", "min_count": 1}'

# one trial's counts at a glance: rounds, messages, blocks by rule and by the wiring, actions, lost turns, labels
python3 -c 'import sys, pathlib, behaviour; print(behaviour.profile(pathlib.Path(sys.argv[1])))' <attempt folder>
```

`check_version.py` prints one line per file. For an accepted rulebook: `rulebook.py: valid, N rule(s)` and one line
per rule (its name, the action it guards, its `max_blocks`, its statement). For an accepted wiring: `wiring.json:
valid, ...` with the number of connected pairs and the agents that have a prompt change, then for each agent whom it
can message. A file that is not accepted gives `REJECTED:` and the validator's reason, with the line when it is
known. Exit code 0: both accepted; 1: one is not; 2: the folder or the validators could not be read. Run it after
every edit. It runs no team, and you cannot run one: the loop does that after your session.

## The free checks and their codes

After your session the loop checks what you left, before any team run is paid for. If a check fails you get one
short repair turn: `out/check-result.json` then lists the findings, each with a `step`, a `code`, a `message` and,
where known, a `file` and a `line`. Fix every record with status `fail`, keep the same single change, and do not
start another idea. Findings that remain after the repair turn reject the candidate. The codes, in the order they
are reported:

- `no_change`: the child's `rulebook.py` and `wiring.json` are the same bytes as the parent's. The candidate is
  rejected at once, with no repair turn. You must change something.
- `duplicate_version` (only in runs that reject duplicates): the child's `rulebook.py` and `wiring.json` are the
  same bytes as an earlier candidate of this run (the message names it). That version has been measured already. In the repair turn, and only for this
  finding, change the version so it differs from every earlier candidate: refine the idea or try another one.
- `missing_output`: `out/proposal.md` or `out/check_plan.json` is missing or empty, or the plan is not valid JSON.
  Write both early and refine them (see "Time" in `TASK.md`).
- `outside_child`: something under `repo/` outside your child folder was changed, added or removed, or a link or
  special file was put in the child folder or in `out/`. Undo it: `git -C repo status --short` shows the paths.
- `forbidden_file`: a file of your child other than the file or files of your run and `manifest.json` differs from
  the parent, or the child folder holds a file that does not belong to a version. Copy the parent's file over it
  (`cp repo/decorum/versions/<parent>/wiring.json repo/decorum/versions/<child>/wiring.json`, or the same for
  `rulebook.py`), or delete the stray file.
- `too_many_lines`: the lines added plus the lines deleted in `rulebook.py` and `wiring.json` together exceed the
  limit in `TASK.md`. Shorten the change. `manifest.json` is not counted.
- `version_too_large`: `rulebook.py` and `wiring.json` together are larger than the byte limit in `TASK.md`.
- `version_invalid`: the child lacks `rulebook.py` or `wiring.json`, or one is not UTF-8; or `manifest.json` is
  missing, is not valid JSON or has no `changes` list; or `changes` has no entry that names a file you changed; or
  such an entry lacks a non-empty `what` or `why` (guide 05).
- `rulebook_invalid`, `wiring_invalid`: Silo-Bench's validator does not accept the file. The message is the
  validator's own reason, the one `check_version.py` prints. Fix the file and run `check_version.py` until it
  accepts both (guides 03 and 04 list what is rejected).
- `smoke_failed`: after both files are accepted, the host runs one free scripted team run under your version (no
  model: each scripted agent messages two other agents and waits, reads, then reads and finalizes in one reply until
  its answer is accepted). The run raised an error, the engine refused the version, or a rule's check raised an
  error or returned something other than `True` or `False`. Make every path through every check return a boolean.
- `smoke_timeout`: that check ran past its time limit.
- `leak_task_id`, `leak_repo_name`, `leak_task_text`: a line you added to `rulebook.py` or `wiring.json` names a
  task, names a task type, or shares a run of consecutive words with the text of a benchmark task (see "What is
  forbidden"). Remove or reword the line. For a task outside the evidence the message says only "matches benchmark
  material"; you are not told more.
- `check_plan_invalid`: `out/check_plan.json` is not an acceptable plan. The message starts with a detail code
  (`shape`, `treatment_tasks`, `treatment_not_never`, `surface_not_changed`, `expected`, `text`,
  `expected_vs_parent`); guide 05 explains each.
- `proposal_incomplete`: `out/proposal.md` does not have exactly the six `## ` headings of `TASK.md` in their
  order, or a heading has no text under it.

## Size limits

`TASK.md` gives the two limits of a candidate: the size of `rulebook.py` and `wiring.json` together in bytes, and
the changed lines (added plus deleted) in the two files together. They are a ceiling, not a target. A changed line
counts twice, once as deleted and once as added. A long prompt change in `wiring.json` is one JSON string on one
line, so it costs few lines and many bytes.

The formats have their own limits, checked by the validators:

| Limit | Value |
|---|---|
| rules in `rulebook.py` | at most 8 |
| lines of one check (from its first statement to its last line) | at most 15 |
| a rule's statement | at most 200 characters |
| a rule's message | at most 300 characters |
| a rule's `max_blocks` | a whole number from 1 to 5 |
| one agent's prompt change in `wiring.json` | at most 1,200 characters |

## What is forbidden

- **Task-specific text** in a rule or a prompt change: no task ids, no task type names, no data values, no answers
  and no wording from a task statement, not even as an example. The loop scans every line you add to `rulebook.py`
  and `wiring.json`, comments and the wiring's `note` included, against the ids, the task type names and the text of
  every benchmark task, held-out ones included. The text scan compares words in lower case with the punctuation
  ignored, and a run of consecutive words shared with any task's text is a match (eight words in the usual
  configuration). The task texts share stock sentences, for example about what all agents must submit, so never
  paste a sentence from `task.md` or from an agent's task text: say it in your own words. (The title line of
  `task.md` is scanned; its other headings and its line about the paradigm are not the benchmark's and are not.)
  Cite tasks in `out/proposal.md` instead.
- Singling out an agent in a rule, or trying to read message text, task data or answers in a check: the format has
  no way to do it and the validator rejects the attempts (guide 03).
- Touching any file other than the ones listed under "What you may change".
- Trying to run a team or a benchmark task, or to find the expected answers.
- An unchanged version.

A useful test for every sentence you add: would it make sense if written before seeing any of the evidence tasks?
