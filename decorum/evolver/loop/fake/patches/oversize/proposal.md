## Evidence

The parent never passed __TREATMENT_1__; in each of its traces on that task a member closed its task without a
test run (forum.jsonl, task_closed with no bash test call before it). 

## Diagnosis

Members close tasks on their own word. The manager does not check, so an untested change ends the trial.

## Change

Add rules task.verify, task.scope, task.reopen and task.handoff with their tests and turn all four on.

## Expected effect

On the treatment tasks task.verify refuses at least one task.close; closes after a passing test still succeed.
If the refusal never shows, or tasks the parent always passed start to fail, the hypothesis is wrong.

## Risk controls

A member passes the rule by running any recognised test command that succeeds; the refusal names what to do.
The manager's own close is never refused, so a task can always be closed.

## Generic justification

Running the tests that cover a change before closing it helps on any repository that has tests; the rule assumes
only that a task's owner can run them.
