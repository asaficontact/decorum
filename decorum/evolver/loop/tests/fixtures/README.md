# Evolver test fixtures (WE0.5)

Evolver-only test inputs. They are **not contracts**: nothing outside `decorum/evolver/loop/` may depend on them,
and they change without the contract procedure. The contracts and their fixtures live in
`decorum/evolver/contracts/` (`layouts.md`, `fixtures/`). The stand-in `kernel.lock` is the contracts fixture
`decorum/evolver/contracts/fixtures/kernel.lock`; there is no copy here.

| Path | What |
|---|---|
| `datasets/fixture-2.json` | Dataset file in the format of `contracts/layouts.md` section 6: TASK_A, TASK_B in that order. Ref `fixture-2@1a28e53ed940` |
| `datasets/fixture-20.json` | TASK_A, TASK_B and 18 made-up ids: 5 repositories (`fixture/alpha`, `beta`, `gamma`, `delta`, `epsilon`), 3 languages (`python`, `go`, `js`). Ref `fixture-20@00ab8dfeb0cf` |
| `swebench-pro/v2/tasks/<task id>/instruction.md` | The instruction text of every task id of both datasets (made-up text) |
| `swebench-pro/v2/tasks/<task id>/solution/gold_patch.diff` | A made-up reference patch whose changed-line count equals the dataset's `patch_lines`, so the count rule of `layouts.md` section 6.3 can be checked. Never read by the digest or the leak scan |
| `summary-variants/*.json` | Schema 2 `summary.json` variants (TR-5 shape) of a TASK_A trial on `v900-fixture`, for the activation gate (`03` G1.3 to G1.5) |

## Resolving task text

The folder is laid out as the task-text rule of `contracts/layouts.md` section 7 expects for benchmark
`swebenchpro`. Point the rule at it with the existing launcher variable:

```
SWEPRO_DIR=decorum/evolver/loop/tests/fixtures/swebench-pro
```

Then task `<id>` resolves to `$SWEPRO_DIR/v2/tasks/<id>/instruction.md`, and its repository, language and
reference-patch size come from the dataset file's `task_meta[<id>]`.

## Summary variants

All are `valid` forum trials of TASK_A on `v900-fixture` (`version.sha256` is the placeholder
`9000…0` of the conventions) unless the name says otherwise. What differs is the count the activation gate reads,
`rules["task.verify"].by_hook["task.close"].refuse`:

| File | `task.verify` / `task.close` | Other |
|---|---|---|
| `task-verify-refuse-0.json` | refuse 0 (evaluations 2) | Removal form passes (`max_count` 0); appearance fails |
| `task-verify-refuse-1.json` | refuse 1 (evaluations 3) | Appearance with `min_count` 1 passes |
| `task-verify-refuse-3.json` | refuse 3 (evaluations 5) | Appearance with `min_count` 3 passes |
| `task-verify-no-hook-entry.json` | no `task.close` key under `by_hook` | A missing key counts 0 (`03` section 3) |
| `rule-error.json` | errors 1 | `validity: rule_invalid`, `rule_errors: 1` (G1.3) |
| `infra-signal.json` | refuse 0 | `validity: infra_invalid`, `infra_reason: signal`, `end_reason: signal` (G1.4) |

The field set follows TR-5 (phase 1 `02-architecture.md`). At the freeze each file validates against the
`summary` definition of `decorum/kernel/test/trace.schema.json`; if that schema changes, adjust these files, not
the schema. They are regenerated from the real kernel in Q-E6-1.
