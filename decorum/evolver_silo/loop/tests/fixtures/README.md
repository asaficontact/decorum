# Evolver test fixtures (WE0.5)

Evolver-only test inputs. They are **not contracts**: nothing outside `decorum/evolver_silo/loop/` may depend on them,
and they change without the contract procedure. The contracts and their fixtures live in
`decorum/evolver/contracts/` (`layouts.md`, `fixtures/`). The contracts fixture
`decorum/evolver/contracts/fixtures/kernel.lock` gives the lock's format only: its hashes are not the hash of any
tree. A loop test that runs faux writes its own stand-in lock in that format, with `kernel_sha256` set to `hash
kernel` of its tree (`contracts/cli.md` section 6).

| Path | What |
|---|---|
| `datasets/fixture-2.json` | Dataset file in the format of `contracts/layouts.md` section 6: TASK_A, TASK_B in that order. Ref `fixture-2@1a28e53ed940` |
| `datasets/fixture-20.json` | TASK_A, TASK_B and 18 made-up ids: 5 repositories (`fixture/alpha`, `beta`, `gamma`, `delta`, `epsilon`), 3 languages (`python`, `go`, `js`). Ref `fixture-20@00ab8dfeb0cf` |
| `datasets/heldout-validation.json`, `datasets/heldout-test.json` | Stand-ins for VALIDATION and TEST in a test tree (copied over its `validation-20.json` and `test-30.json`): 3 made-up ids each, `instance_heldout__<repo>-...`, repositories `heldout/omega`, `heldout/sigma`, `heldout/tau`, disjoint from fixture-20, so their own hashes (`d8945afc4d33`, `6d99d9c9cc0c`). Their instruction text carries the marker `HELDOUT-TEXT-MARKER-5c1e`. Q-E3-5 greps the evidence, the workspaces and `evolve.log` of a `six_rounds` run for their ids, repositories and marker |
| `swebench-pro/v2/tasks/<task id>/instruction.md` | The instruction text of every task id of the datasets above (made-up text). One file, of task `instance_fixture__gamma-06aa07d9f6751292cb6e0d1b2c487c9eaa29a081-v0000000000000000000000000000000000000000` (fixture-20 only), starts with a canary comment line and a blank line, so the canary strip rule of `contracts/layouts.md` section 7 is exercised: its task text is the file without those two lines. Its `task_meta` (`patch_lines` etc.) is unchanged |
| `swebench-pro/v2/tasks/<task id>/solution/gold_patch.diff` | A made-up reference patch whose changed-line count equals the dataset's `patch_lines`, so the count rule of `layouts.md` section 6.3 can be checked. Never read by the digest or the leak scan |
| `datasets/silo-fixture-6.json`, `silo-tasks/<task id>/` | A `silobench` dataset of six tasks, two of each paradigm (`I-01_s0`, `I-02_s0`, `II-11_s0`, `II-12_s0`, `III-21_s0`, `III-22_s0`), and their task folders (`instruction.md`, `instance.json`), made by `silo/make_datasets.py --instances` from Silo-Bench's own `benchmarks/<type>_n5.json` (five agents each). Ref `silo-fixture-6@7ff93381a6eb`. The README's free fake run uses it with `SILO_TASKS_DIR=decorum/evolver_silo/loop/tests/fixtures/silo-tasks`; `explore_smoke.yaml` makes the base fail `I-01_s0` and `I-02_s0` and pass the other four (an explore run needs `gates.sentinels_always`, 3, always-pass tasks) |
| `trial-silo/` | One Silo-Bench team run in the launcher's trial layout (layouts.md section 8): the scripted stand-in for the model on I-01 under `v000-silo-base` (five agents, three rounds, ten messages, no block, every agent finalized the right answer). `agent/decorum/` holds `summary.json` (`mode: silo`), `transcript.jsonl`, `rule_log.jsonl` and `sessions/agent-<i>/`. The fake backend and the faux backend copy it for every trial (`loop/fake/backend.py`, `collect.py` `SILO_FIXTURE`) and write the scenario's behaviour activations into its summary |
| `silo-bench-stand-in/decorum_bridge.py` | A stand-in of Silo-Bench's `src/decorum_bridge.py` (`check` and `hash` only; markers in a version's files decide its answers), for the stage 0 check of a real backend without a Silo-Bench checkout (`conftest.make_stand_in_silo_bench`) |
| `summary-variants/*.json` | Schema 2 `summary.json` variants (TR-5 shape) of a TASK_A trial on `v900-fixture`, for the activation gate (`03` G1.3 to G1.5). Kept from the clone; no test of this arm reads them (they are forum summaries of the kernel) |

## Resolving task text

The folder is laid out as the task-text rule of `contracts/layouts.md` section 7 expects for benchmark
`swebenchpro`. Point the rule at it with the existing launcher variable:

```
SWEPRO_DIR=decorum/evolver_silo/loop/tests/fixtures/swebench-pro
```

(`layouts.md` section 7 does not name this folder: these fixtures are not contracts.)

Then task `<id>` resolves to `$SWEPRO_DIR/v2/tasks/<id>/instruction.md`, and its repository, language and
reference-patch size come from the dataset file's `task_meta[<id>]`.

## Summary variants

All are `valid` forum trials of TASK_A on `v900-fixture` unless the name says otherwise. The constants they
share with the contract fixtures (`decorum/evolver/contracts/fixtures/`):

- TASK_A = `instance_fixture__alpha-1111111111111111111111111111111111111111-v0000000000000000000000000000000000000000`
- `version`: name `v900-fixture`, parent `v000-base`, `sha256` (its `hash version`)
  `bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539`
- `kernel.sha256` (the fixture kernel hash of `contracts/fixtures/kernel.lock`)
  `78363fc35b9157e49d588ceaf169754a831d24db0192aff3c19fc91403bb2f54`; `kernel.version` `0.2.0-fixture`;
  `api_version` 1
- models: manager `moonshotai/kimi-k3` (thinking `max`), member `moonshotai/kimi-k2.7-code` (thinking `high`)

 What differs is the count the activation gate reads,
`rules["task.verify"].by_hook["task.close"].refuse`:

| File | `task.verify` / `task.close` | Other |
|---|---|---|
| `task-verify-refuse-0.json` | refuse 0 (evaluations 2) | Removal form passes (`max_count` 0); appearance fails |
| `task-verify-refuse-1.json` | refuse 1 (evaluations 3) | Appearance with `min_count` 1 passes |
| `task-verify-refuse-3.json` | refuse 3 (evaluations 5) | Appearance with `min_count` 3 passes |
| `task-verify-no-hook-entry.json` | no `task.close` key under `by_hook` | A missing key counts 0 (`03` section 3) |
| `rule-error.json` | evaluations 2, allow 2, errors 1 | `validity: rule_invalid`, `rule_errors: 1` (G1.3). A handler that threw counts in `evaluations`, `errors` and `allow` (TR-5 literally: F-12 treats a thrown handler as returning nothing), as in `contracts/fixtures/trial-rule-error/` |
| `infra-signal.json` | refuse 0 | `validity: infra_invalid`, `infra_reason: signal`, `end_reason: signal` (G1.4) |

The field set follows TR-5 (phase 1 `02-architecture.md`). At the freeze each file validates against the
`summary` definition of `decorum/kernel/test/trace.schema.json`; if that schema changes, adjust these files, not
the schema. They are regenerated from the real kernel in Q-E6-1.
