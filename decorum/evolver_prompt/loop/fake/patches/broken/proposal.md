## Evidence

The parent never passed __TREATMENT_1__; in each of its traces on that task the lead finished after its subagents
reported their edits, with no test command run by anyone (the delegation table and the commands per subagent).

## Diagnosis

The lead takes the implementers' reports on their word. Nobody runs the tests, so an untested change ends the trial.

## Change

Append a section "Test before you finish" to playbook/lead.md: spawn a fresh tester subagent to run the
covering tests and a reproduction before finishing, and do not finish on a failing report.
The section also names the subagent cap as a template variable.

## Expected effect

On the treatment tasks the lead spawns at least one subagent with role tester (summary.json
lead.subagents). If no tester is spawned, or tasks the parent always passed start to fail, the hypothesis is wrong.

## Risk controls

The tester only runs tests and reports; it edits nothing, so it cannot collide with the implementers' files. The
lead still decides when the task is done; one tester per round of checks keeps the cost small.

## Generic justification

Running the tests that cover a change before finishing helps on any repository that has tests; the prompt assumes
only that the project can run them.
