<!-- Worked example (C-3). Not loaded into prompts in phase 1. Thread type names are those of base-1; whether one member is enough depends on the rulebook's team rules, and this example assumes it is. -->
# Example: a plan with one task

Instruction: "`parse_duration` rejects `1h30m`; make it accept combined units."

The manager reads `src/duration.py` and its tests and writes the requirement list:

1. `parse_duration("1h30m")` returns 5400.
2. Units may appear in any order (`30m1h`).
3. A repeated unit (`1h2h`) raises `ValueError` naming the unit.

The change is small and touches one file, so one task and one member are enough. The plan:

```json
{
  "tasks": [
    {
      "title": "Combined units in parse_duration",
      "goal": "parse_duration accepts combined units such as 1h30m; requirements 1 to 3.",
      "instructions": "Objective: make parse_duration in src/duration.py accept combined units.\nRequirements: (1) parse_duration(\"1h30m\") returns 5400; (2) units may come in any order (30m1h); (3) a repeated unit (1h2h) raises ValueError naming the unit.\nWhat we know: parse_duration matches one number-and-unit pair with UNIT_RE; tests are in tests/test_duration.py.\nFiles: src/duration.py, tests/test_duration.py.\nVerify: python -m pytest tests/test_duration.py -q\nClose report: each requirement with the test that proves it, and the pytest output.",
      "owner": "m1",
      "collaborators": [],
      "depends_on": [],
      "files": ["src/duration.py", "tests/test_duration.py"],
      "labels": []
    }
  ],
  "team": [{ "name": "m1", "role_card": "implementer" }],
  "threads": [{ "type": "work", "title": "Combined units", "goal": "Requirements 1 to 3 of parse_duration.", "tasks": ["K1"] }]
}
```

K1 starts and m1 receives its brief. The manager calls `wait`. m1 closes K1 with a summary that lists the
three requirements and evidence (the pytest command and its output). The manager runs the tests itself, reads
`git diff`, checks each requirement against the code, delivers the result as its commit instructions say,
closes the thread with its outcome, and ends its turn.
