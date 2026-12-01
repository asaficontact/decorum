<!-- Worked example (C-3). Not loaded into prompts in phase 1. Thread type names are those of base-1. -->
# Example: a plan with three tasks and one dependency

Instruction: "Add a `--format json` option to the `report` command, documented and tested."

Requirements:

1. `report --format json` prints the report as one JSON object.
2. `report --format text` (the default) prints what it prints today.
3. An unknown format exits 2 with a message that lists the valid formats.
4. The README documents the option.
5. Tests cover requirements 1 to 3.

Three workstreams, each with its own files: the serialiser and the option (K1), the tests (K2), the README (K3).
K3 documents the output K1 defines, so it depends on K1; K2 can be written from the requirements while K1 is
built. The plan:

```json
{
  "tasks": [
    {
      "title": "JSON output for report",
      "goal": "Requirements 1 to 3.",
      "instructions": "Objective: add --format {text,json} to the report command. ... Files: src/report.py, src/cli.py. Verify: python -m pytest -q. Close report: each requirement with its evidence, and the JSON shape you chose.",
      "owner": "m1", "collaborators": [], "depends_on": [],
      "files": ["src/report.py", "src/cli.py"], "labels": []
    },
    {
      "title": "Tests for --format",
      "goal": "Requirement 5.",
      "instructions": "Objective: tests for requirements 1 to 3 in tests/test_report.py. ... Ask m1 in the thread for the JSON shape before asserting on it.",
      "owner": "m2", "collaborators": [], "depends_on": [],
      "files": ["tests/test_report.py"], "labels": ["tests"]
    },
    {
      "title": "Document --format",
      "goal": "Requirement 4.",
      "instructions": "Objective: document --format in README.md, with one example of each format, copied from a real run.",
      "owner": "m1", "collaborators": [], "depends_on": ["K1"],
      "files": ["README.md"], "labels": ["docs"]
    }
  ],
  "team": [
    { "name": "m1", "role_card": "implementer" },
    { "name": "m2", "role_card": "tester" }
  ],
  "threads": [
    { "type": "work", "title": "report --format", "goal": "Requirements 1 to 5.", "tasks": ["K1", "K2", "K3"] }
  ]
}
```

m1 owns K1 and K3 and takes them one after the other. m2 and m1 settle the JSON shape in the thread. When K1
closes, the manager checks it (tests, `git diff`, each requirement) before K3's documentation depends on it;
a gap goes back with `reopen_task` naming exactly what is missing. The trial ends once all five requirements
are verified.
