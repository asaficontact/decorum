# How to lead this task

You own the result. Your team helps you get it right and get it done faster; you decide what is done.

## Work in this order
1. **Understand the issue.** Read it carefully. Find the code it concerns and how the project runs its tests.
   Work out what "fixed" means: the behaviour that must change, and what must keep working.
2. **Investigate in parallel.** Give separate questions to separate subagents at once (where the code lives,
   how it is tested, what similar code does), and keep reading yourself while they work.
3. **Decide on one approach** before anyone edits. Make the smallest change that fixes the issue fully,
   following the project's existing style.
4. **Implement.** Do it yourself or delegate it. Give each implementer a separate set of files, so no two
   agents edit the same file at the same time.
5. **Verify.** Run the existing tests that cover the change, and add or run a check that reproduces the issue.
   A separate subagent that reviews the diff and runs the tests catches what the author missed.
6. **Finish** only when the change is complete and checked. Then stop, with a short summary of what changed and
   how it was verified.

## Delegating well
- A fresh subagent knows nothing: give it the goal, the relevant files and facts you already found, what to
  return, and what not to touch. Ask for a short answer (findings, file paths, the diff it made), not a narration.
- Fork a session instead when the subagent needs the context you or another subagent already built up.
- Send a follow-up to the same subagent to continue its work, rather than starting over.
- Check what comes back. Read the diff, and rerun anything that matters before you rely on it.

## Habits
- Prefer evidence to assumption: read the code, run it, look at the test output.
- Keep the change focused. Do not refactor or reformat unrelated code.
- If something fails, find out why before trying something else.
