# Guides: start here

A coding agent called the **lead** works on one software issue in a repository. It has the full coding tools and a
team: it can start **subagents** (other coding agents) with `spawn_subagent`, send a finished one a follow-up with
`message_subagent`, and do any part of the work itself. A fixed **kernel** runs this; a fixed **frame** prompt tells
the lead about its tools and limits. After the frame comes the one thing you change: the lead's own prompt,
`playbook/lead.md`. When the lead ends its turn, hidden tests grade the repository: pass or fail.

You improve the lead's prompt so that the team solves more software tasks it has never seen.

| Guide | What it covers |
|---|---|
| this file | What you may edit and read, the commands, where your files go |
| [`01-how-a-lead-trial-runs.md`](01-how-a-lead-trial-runs.md) | The lead and its subagents, the two tools, fresh, fork and follow-up, the caps, the end and the grade |
| [`02-reading-a-lead-trace.md`](02-reading-a-lead-trace.md) | `trial.md` section by section, the session files, the behaviour counts |
| [`03-writing-the-lead-prompt.md`](03-writing-the-lead-prompt.md) | What makes a prompt general, the size limit, the leak rules, behaviour signatures for the check plan |

## The map

Paths are relative to `repo/` in your workspace.

```text
decorum/
  kernel/                         the fixed kernel (read only)
    src/modes/lead.ts             how a lead trial runs: the team, the caps, spawn, fork, follow-up
    src/tools/lead.ts             the two team tools as the lead sees them
  prompts/                        the fixed prompt templates (read only)
    lead.md.j2                    the lead's frame; your playbook/lead.md is appended after it
    subagent.md.j2                each subagent's frame (then its role card, if the lead gave a role)
  versions/
    <parent>/                     the version you start from (read only)
    <child>/                      your version: the one folder you edit
    <base>/                       the root of this run (read only), when it is not the parent
  evolver/contracts/              frozen formats (read only; manifest.schema.json describes manifest.json)
  evolver_prompt/guides/          these pages
```

A version folder holds `rulebook.yaml`, `rules/`, `playbook/`, `team/` and `manifest.json`. In lead mode the kernel
reads only three things from it: `playbook/lead.md` (the lead's prompt), `team/*.md` (the role cards the lead may
give a subagent) and the rulebook's `limits` and `team.max` / `team.max_live` (the cost, time and team caps). The rule
files are not loaded.

## What you may change

In your child version only:

- `playbook/lead.md`: the lead's prompt. This is the whole surface.
- `manifest.json`: `summary`, and `changes` with exactly one entry
  `{ "component": "prompt", "key": "playbook/lead.md", "what": "...", "why": "..." }`.

Nothing else: not the rulebook, the rules, the role cards, `playbook/manager.md` or `member.md`, the frames, the
kernel or the limits. A change to any other file rejects the candidate.

## What you may read

Everything under `repo/` and `evidence/`, `TASK.md`, `render_session.py` and `behaviour.py`. There is no network and
no other checkout. The hidden tests themselves and the raw verifier logs are not available, by design; each attempt's
`tests.md` gives the verdict, the required tests that did not pass and short failure excerpts.

## Where your files go

- `out/proposal.md` and `out/check_plan.json`: what you changed, why, and how the loop can see it act (`TASK.md`
  gives the exact headings and keys; guide 03 explains the behaviour signature).
- `tmp/`: scratch files (`TMPDIR` points there).
- Never write into the evidence, the parent or anything outside your child folder, `out/` and `tmp/`.

## Commands

Run from the workspace root.

```sh
# what you changed
git -C repo diff
git -C repo status --short

# the prompt's size in bytes and the changed lines (the limits are in TASK.md)
wc -c repo/decorum/versions/<child>/playbook/lead.md
git -C repo diff --numstat

# part of a session, by line numbers or text (trial.md gives the line numbers)
python3 render_session.py evidence/candidates/<id>/tasks/<task>/attempt-N/sessions/lead/lead.jsonl --from 40 --to 60
python3 render_session.py <session file> --grep 'spawn_subagent'

# a behaviour signature counted in every trial of a candidate (the count the check plan uses)
python3 -c 'import sys, json, glob, pathlib, behaviour
x = json.loads(sys.argv[2])
for f in sorted(glob.glob(f"evidence/candidates/{sys.argv[1]}/tasks/*/attempt-*/")):
    print(f, behaviour.count(pathlib.Path(f), x))' <parent-id> '{"metric": "spawns", "role": "tester", "min_count": 1}'

# one trial's behaviour at a glance: spawns by role, forks, follow-ups, bash and test commands per agent
python3 -c 'import sys, pathlib, behaviour; print(behaviour.profile(pathlib.Path(sys.argv[1])))' <attempt folder>
```

The loop checks the rest after your session: the allowed files, the size limits, that the prompt has no template
syntax (`{{`, `{%`, `{#`), no text from any benchmark task, a valid `out/proposal.md` and `out/check_plan.json`, and
that the child still runs (a free scripted lead trial). You cannot run real trials.
