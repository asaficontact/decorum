# Writing the lead prompt

`playbook/lead.md` is plain Markdown appended verbatim to the lead's system prompt, after the fixed frame
(`decorum/prompts/lead.md.j2`). The frame already explains the tools, fresh, fork and follow-up, the caps, the shared
checkout and how to finish; your prompt says **how to lead**: when to investigate, delegate, verify and stop, and
what good task texts contain.

## General, not task-specific

The version that survives is scored on tasks it has never seen, in other repositories and languages. A useful test
for every sentence: would it make sense if written before seeing any of the evidence tasks?

| General (good) | Task-specific (worthless or harmful) |
|---|---|
| "Before finishing, rerun the tests that cover each changed file." | "Run `tests/test_parser.py` before finishing." |
| "Copy each requirement of the issue word for word into the implementer's task." | "Remember that the default timeout must be 30." |
| "Give a reviewer the issue text and the diff; ask it to check each requirement." | "Check the `--force` flag in the CLI." |
| "If two subagents' reports disagree, read the code yourself before deciding." | "The bug is usually in the serializer." |

Name behaviours, not facts about a codebase: what to read first, what to put in a task text, which checks to run
before the final turn, when to fork rather than spawn, when a follow-up beats a new subagent, when to work alone.

## One coherent change

Each candidate tests one hypothesis about how the lead works. Change one thing (a rule of thumb, a step, a check
before finishing) and leave the rest; rewrite the prompt only if the evidence shows the whole approach fails. Every
added sentence costs attention in every trial: keep it short and concrete. A prompt that asks for more process
costs model calls from a fixed budget and clock; check the end reasons and costs in the evidence before adding work.

Prefer instructions the lead can act on at a specific moment ("before you end your turn, ...", "in every task text
for a subagent, ...") to general advice ("be careful", "think hard"), which a lead that believes it complies ignores.

## Limits and forbidden content

- Size: `TASK.md` gives the maximum size of `playbook/lead.md` in bytes and the maximum changed lines (added plus
  deleted). They are a ceiling, not a target.
- No template syntax: `{{`, `{%` and `{#` are rejected (the frame is a template; your text is inserted as is).
- No leak: no task id, repository name, file path from a task, or text from any task statement, not even as an
  example. Every added line is scanned against all the benchmark material the host holds; a match rejects the
  candidate and the repair turn is told only that a line matches. Cite tasks in `out/proposal.md` instead.
- UTF-8 text only. The file must exist (an empty prompt is allowed but rarely wise).

## The behaviour signature (`check_plan.json` `expected`)

The loop runs your version on your treatment tasks and checks that the behaviour you predicted shows in the trial.
A fix counts only when the task passes **and** the signature holds, twice. The signature has one metric:

```json
{"metric": "spawns", "role": "tester", "min_count": 1}
{"metric": "spawns", "fork": true, "min_count": 1}
{"metric": "commands", "pattern": "\\bpytest\\b", "scope": "subagents", "min_count": 1}
{"metric": "commands", "pattern": "git diff", "scope": "lead", "min_count": 2}
```

- `spawns` counts accepted `spawn_subagent` calls (from `summary.json` `lead.subagents`); optional `role` (a role
  card name, or `general` for none) and `fork` (`true`: forks only; `false`: fresh only). Refused calls never count.
- `commands` counts `bash` calls whose command matches `pattern` (a Python regular expression, searched anywhere in
  the command; escape backslashes in JSON), in `scope`: `lead`, `subagents` or `all` (default `all`).
- No other key is allowed.

It has one of two forms:

- **Appearance**: `min_count` (an integer >= 1). Your prompt makes a behaviour happen that did not. In every trial
  of the parent on each treatment task the count must be below `min_count`, or the plan is refused: a behaviour
  that already happens shows nothing.
- **Removal**: `"max_count": 0` in place of `min_count`. Your prompt stops a behaviour that hurt (for example forks,
  or a lead that runs the whole test suite itself). The parent must show it at least once in every trial on each
  treatment task.

Choose a signature that is **falsifiable and reliable**: it should follow from your change on nearly every run of
the treatment tasks, and be absent without it. "At least one spawn" is useless when the parent already spawns in
every trial; "a tester subagent" or "at least one test command run by a subagent" can be good when the parent never
does it. A signature counts; it cannot express order ("after the last edit"). Check it on the parent's trials with the count command in the README before writing the plan.

## Before you finish

- `git -C repo diff` shows only `playbook/lead.md` and `manifest.json` of your child.
- `manifest.json` `changes` has the one `prompt` entry for `playbook/lead.md`, with `what` and `why`.
- The prompt is within the size limits and reads as general advice to a lead on any software task.
- `out/proposal.md` has the six headings of `TASK.md`; `out/check_plan.json` names your treatment tasks and a
  signature you counted on the parent's trials.
