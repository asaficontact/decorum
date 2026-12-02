# CLI contracts

Frozen in milestone MC = E0 (tag `phase1-contracts`; phase 1 `05` WC.4, phase 2 `06` WE0.2). Changes follow
`CHANGELOG.md`. Sources: phase 1 `07-evolver-interface.md` E-5 to E-7, E-15, E-15a, E-16; phase 1
`02-architecture.md` V-3 and B-1 to B-8; phase 2 `02-architecture.md` section 6.

This file defines the command lines of `new_version.sh`, `check.sh`, the kernel's `hash` commands and
`evaluate.sh`; the faux backend of `evaluate.sh`; and the launcher (`run_baseline.sh`, the Pier adapter,
`run_prime.py`). File and folder formats (version folder, `kernel.lock`, dataset file, job and trial folders,
reward-file places, the hash algorithm) are defined once, in [`layouts.md`](layouts.md); this file links to them.
The JSON outputs are defined by [`results.schema.json`](results.schema.json) and
[`check-result.schema.json`](check-result.schema.json).

Sections:

1. [Conventions](#1-conventions)
2. [`new_version.sh`](#2-new_versionsh)
3. [`check.sh`](#3-checksh)
4. [`main.ts hash`](#4-maints-hash)
5. [`evaluate.sh`](#5-evaluatesh)
6. [Faux backend](#6-faux-backend)
7. [Launcher](#7-launcher)
8. [Appendix: every call the Evolver makes](#8-appendix-every-call-the-evolver-makes)

---

## 1. Conventions

### 1.1 How this file is written (parseable)

- Each command section has a `### Usage` subsection holding one fenced block with info string `usage`. Its
  first line is the usage line; `[...]` is optional, `...` after `]` means repeatable, `a|b` is a choice.
- Positional arguments are in a table headed `| Argument | Meaning |`. Its first column is the argument in
  backticks, e.g. `` `<version-dir>` ``.
- Flags are in a table headed `| Flag | Value | Default | Meaning |`. **Its first column is exactly one flag in
  backticks** (`` `--out` ``), one flag per row, and nothing else in that cell. `Value` is the value
  placeholder in backticks, or `-` for a flag that takes no value. `Default` is the default in backticks, or `-`
  when the flag is off/absent by default. A test can collect the flags of a command with the regular expression
  ``^\| `(--[a-z][a-z0-9-]*)` \|`` over the lines of that command's section.
- Environment variables a command reads are in a table headed `| Variable | Default | Meaning |`, first column
  the variable in backticks.
- Exit codes are in a table headed `| Exit | Meaning |`, first column the code in backticks (`` `0` ``).
- Output lines and sample outputs are in fenced blocks whose info string is `output <command>`, e.g.
  ```` ```output hash kernel ````; every non-empty line of such a block is one literal sample line.
- The launcher table (section 7.2) is headed `| Thing | run_baseline.sh | Pier adapter | run_prime.py | Works from | Behaviour |`;
  its first column is one of exactly six names in backticks: `version`, `task list`, `task concurrency`,
  `rule mode`, `dry run`, `job folder`. Setting names in the next three columns are in backticks; `-` means the
  launcher has no setting for it.

### 1.2 Arguments and paths

- Flags and positional arguments may be given in any order. A flag that takes a value takes it as the next
  argument (`--out dir`); `--flag=value` is not accepted. Only flags marked repeatable may be given twice. An unknown flag, a missing value or a missing
  positional argument is a usage error (the usage exit code of that command).
- **Tree root.** Every script under `decorum/evolver/` finds the root of its tree from its own path (the
  folder two levels above `decorum/evolver/<script>`), never from git and never from the working directory.
  The kernel CLI (`decorum/kernel/src/main.ts`) finds it the same way (two levels above `decorum/kernel/`).
- **A version argument** (`<parent>` of `new_version.sh`, `<version>` of `evaluate.sh`) that contains a `/` is
  a directory path; otherwise it is a version name, looked up under `decorum/versions/` of the tree (for
  `new_version.sh`: under `<versions-dir>`). Relative paths are resolved against the working directory.
- **The version name** of a version folder is the `name` field of its `manifest.json` (not the folder's
  basename: the Evolver's archived copies live in folders named `version`). Where a name is needed and the
  manifest does not parse, the folder's basename is used.
- **Name patterns** (E-5): versions `v[0-9]{3}-[a-z0-9-]+`, comparison rulebooks `c-[a-z0-9-]+`, matched
  against the whole name. Defined in `layouts.md`.
- **Git.** `new_version.sh`, the `hash` commands and `evaluate.sh` run no git command and need no git
  history. `check.sh` runs read-only git commands only without `--workspace` (section 3.6).
- **Times** written by these commands are ISO 8601 UTC with a `Z` suffix. Hashes are 64 lowercase hex
  characters.
- **Streams.** Machine-readable results go to the files named below and to standard output in the forms given
  here. Diagnostics and error reasons go to standard error.

---

## 2. `new_version.sh`

Owner: phase 1 (W6.1, from `phase1-m6a`). Source: E-5.

### Usage

```usage
decorum/evolver/new_version.sh <parent> <name> [--dest <versions-dir>]
```

| Argument | Meaning |
|---|---|
| `<parent>` | The parent version: a name (looked up under `<versions-dir>`) or a directory path |
| `<name>` | The new version's name. Must match `v[0-9]{3}-[a-z0-9-]+` or `c-[a-z0-9-]+` |

| Flag | Value | Default | Meaning |
|---|---|---|---|
| `--dest` | `<versions-dir>` | `decorum/versions/` of the tree the script lies in | Where the new folder is created, as `<versions-dir>/<name>`. Must be the `decorum/versions/` folder of a tree that holds `decorum/kernel/` beside it (a checkout, or the exported copy of the proposer workspace), because rule files import types by the relative path `../../../kernel/src/api.ts` |

### Behaviour

- Copies the parent's version folder (the V-1 entries: `rulebook.yaml`, `rules/`, `playbook/`, `team/`,
  `manifest.json`) to `<versions-dir>/<name>`.
- In the copy's `manifest.json` it sets: `name` to `<name>`; `parent` to the parent's version name;
  `parent_sha256` to `hash version` of the parent folder (V-3); `changes` to `[]`; `scores` to `[]`;
  `created_at` to the current time; `kernel_sha256` to the `kernel_sha256` of `decorum/evolver/kernel.lock` of
  the tree the script lies in. `api_version` and `summary` are copied from the parent unchanged.
- It runs no git command, so it needs no git history.
- It is atomic: it builds the copy under a temporary name inside `<versions-dir>` and renames it into place
  last. **On exit 1 or 2 nothing is left at the destination** (and no temporary folder is left).
- On exit 0 it prints exactly one line to standard output: the absolute path of the new folder.

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | The folder was created |
| `1` | Usage error: bad arguments, a `<name>` that does not match the pattern, a `--dest` that is not a `decorum/versions/` folder beside a `decorum/kernel/` |
| `2` | Failure: the parent is missing (or lacks a V-1 entry), the destination exists, `kernel.lock` is missing or unreadable, a write failed |

---

## 3. `check.sh`

Owner: phase 1 (W6.3, from `phase1-m6a`). Source: E-6, E-6a, E-7; phase 2 `02` EA-54.

### Usage

```usage
decorum/evolver/check.sh <version-dir> [--real-smoke] [--out <dir>] [--workspace]
```

| Argument | Meaning |
|---|---|
| `<version-dir>` | Path to a version folder. It may lie under `decorum/versions/` of the tree or anywhere else (section 3.5) |

| Flag | Value | Default | Meaning |
|---|---|---|---|
| `--real-smoke` | - | - | Also run step 11 (`real_smoke`). Without it step 11 is recorded as `skip`, code `not_requested`. A usage error together with `--workspace` |
| `--out` | `<dir>` | `decorum/evolver/results/<version name>/` of the tree | Result folder: `check-result.json` is written to `<dir>/check-result.json`. Created if missing |
| `--workspace` | - | - | Run as the proposer does, in the exported copy with no project git history (section 3.4). Requires `--out` |

| Variable | Default | Meaning |
|---|---|---|
| `DECORUM_NODE_MODULES` | - | A `node_modules` folder to use when the tree has no `decorum/kernel/node_modules`. The tree's own folder wins when present |
| `TMPDIR` | system default | Must name a writable folder. Holds the temporary repositories of steps 9 and 10 and test scratch files. The Evolver's host sets it to a scratch folder inside the workspace |

### 3.1 Steps and records

Steps 1 to 6 are static: all of them run, and every failure is reported, so one run shows every static problem.
Steps 7 to 11 are dynamic: they run only if the static steps passed, and stop at the first failure.

| # | Step | `step` of its record(s) | Time limit | What it does |
|---|---|---|---|---|
| 1 | manifest | `manifest` | 120 s | Parses `manifest.json`; `api_version` supported; `kernel_sha256` equals `evolver/kernel.lock`; the parent exists and `parent_sha256` matches it (`hash version`). The root version has no parent and skips the parent checks |
| 2 | kernel hash | `kernel_hash` | 120 s | Recomputes `main.ts hash tree <path>` (V-3) for every hash-locked path (section 3.3) and compares each with the value `kernel.lock` records for that path; `main.ts hash kernel` must equal the lock's `kernel_sha256`. No git history is needed, and a change to a hash-locked path fails here whether it is committed or not. In a checkout (no `--workspace`) in which the lock commit is reachable it also runs `git diff --quiet <lock commit> -- <the seven paths>`, so a kernel edit committed together with a new lock is caught; when the lock commit is not reachable that part is not run and the record's message says so. With `--workspace`: hashes only, no git command, and the two `kernel.lock` tooling paths (`decorum/evolver/lock_kernel.sh`, `decorum/evolver/generate.sh`) are not compared, because they are not in the workspace |
| 3 | frozen content | `frozen_content`, then `outside_change` | 120 s | Two parts, one record each. `frozen_content`: `limits`, `norms`, `playbook/` and `team/` equal the parent's (the root is compared with the copy recorded by `lock_kernel.sh`). `outside_change`: the tree has no uncommitted change (a modified, staged, deleted or untracked file that is not git-ignored, as `git status --porcelain` lists them) outside the version folder, ignoring other folders under `decorum/versions/`, `decorum/evolver/hook-requests/`, `decorum/evolver/guides/`, `decorum/evolver/reference/`, `decorum/evolver/evaluate.sh`, `decorum/evolver/collect.py`, `decorum/evolver/loop/`, and the git-ignored `results/`, `runs/`, `splits/`. Only uncommitted changes count; a committed change to a hash-locked path is step 2's job. With `--workspace` this record is `skip`, code `workspace` |
| 4 | static checks | `static_checks` | 120 s | Each rule file: file name equals `<key>.ts`; only type imports; default export is the last statement; no forbidden identifier (R-10); strippable syntax (R-11); a sibling test file exists. `changes` covers every difference from the parent (E-4) |
| 5 | type check | `type_check` | 120 s | `tsc --noEmit` over the kernel API (`decorum/kernel/src/api.ts`, `testing.ts`) and the version's `rules/*.ts`, with exactly these compiler options, so the result does not depend on where the version folder lies or on any `package.json` above it: `--strict --target es2024 --module preserve --moduleResolution bundler --allowImportingTsExtensions --verbatimModuleSyntax --erasableSyntaxOnly --skipLibCheck --noEmit --types node --typeRoots <node_modules>/@types`, where `<node_modules>` is the kernel's `node_modules` (`decorum/kernel/node_modules` of the tree) or, when the tree has none, `DECORUM_NODE_MODULES`; types come only from there. Rule files import `../../../kernel/src/api.ts` and test files `../../../kernel/src/testing.ts`; for a folder outside `decorum/versions/` the gate type-checks a copy placed at `$TMPDIR/<x>/decorum/versions/<name>/` beside a read-only link to the tree's `decorum/kernel` |
| 6 | rulebook check | `rulebook_check` | 120 s | `main.ts rulebook check`: schema, completeness, text caps (R-13, R-17 to R-22) |
| 7 | rule tests | `rule_tests` | 120 s | `node --test` over `rules/*.test.ts` |
| 8 | default check | `default_check` | 120 s | For every rule key that does not exist in `v000-base`: every handler, called under the rule's default value on each matching entry of the recorded corpus, returns allow and no other effect (R-3). Built-in keys are skipped |
| 9 | base equivalence | `base_equivalence` | 300 s | E-6a: run A, the golden scripted scenarios against the parent folder as it is; run B, the same scenarios against the parent's `rulebook.yaml` with this version's `rules/`, each added key at its default and each removed key dropped. The normalised traces must be equal, compared as multisets of events: times, `seq`, tool-call ids and scratch paths are dropped, and the arrival-order ids (posts `P`, requests `R`, tasks `K`, threads `T`) lose their number. For the root version run A runs, on the spot, the frozen copy of the root that `lock_kernel.sh` records (with its `rules/` and `manifest.json`). If the version removes a rule whose value in the parent was not a no-op: `skip`, code `rule_removed` |
| 10 | smoke | `smoke` | 300 s | The scripted forum trial with this version's own rulebook ends before the wall clock with `valid` true, zero rule errors and zero notifications dropped by the caps. It does not have to complete its tasks |
| 11 | real smoke | `real_smoke` | the trial's wall clock + 10 min | Only with `--real-smoke`: one real task from the `ansible-smoke` dataset runs with `valid` true and zero rule errors; its pass or fail is reported, not required. Its job folder is written under the result folder. The Evolver's proposer never uses this step |

Records (`check-result.schema.json`): `{ step, status, code, message, file, line, key, seconds }`.

- `step` is an open string; a reader must accept a name it does not know. The twelve names above are the ones
  written today.
- `status` is exactly one of `pass`, `fail`, `skip`. A `skip` never fails the gate.
- Skip codes (`code` of a `skip` record): `static_failed` (a dynamic step after a static failure),
  `earlier_failure` (a dynamic step after a failed dynamic step), `not_requested` (step 11 without
  `--real-smoke`; it takes precedence over the other two), `workspace` (`outside_change` under `--workspace`),
  `rule_removed` (step 9, E-6a).
- Fail codes: `step_timeout` when a step exceeds its time limit. Any other fail `code` is an open string or
  null; readers rely on `message`, `file`, `line`, `key`.
- A step that passes or is skipped writes one record (step 3: two). A failing step writes one `fail` record per
  finding, each with its own `message`, `file`, `line` and `key`, so every static problem is reported.
- `file` is relative to the version folder when the file is inside it, otherwise relative to the tree root;
  `line` is 1-based. `seconds` is the step's duration (0 for a skip).
- Records are in step order (step 3: `frozen_content` before `outside_change`).

### 3.2 Output

Standard output carries one line per record, in record order, as each step finishes:

```output check.sh
PASS manifest
FAIL static_checks: rules/task.verify.ts: forbidden identifier 'Date' (R-10)
SKIP outside_change: run with --workspace; the host's diff guard checks changes outside the version folder
```

Form: `PASS <step>`, `FAIL <step>: <message>`, `SKIP <step>: <message>`. Other diagnostics go to standard
error.

The full result is written to `<dir>/check-result.json` when `--out` is given, otherwise to
`decorum/evolver/results/<version name>/check-result.json` of the tree, as a JSON array of records
(fixture: `fixtures/check-result.json`). It is written once, atomically, after the last step. Once the
arguments are valid the gate removes any earlier `check-result.json` at that path, so a run that exits 2
leaves none. **Nothing is written inside the version folder.**

### 3.3 Hash-locked paths

Step 2 covers exactly these seven paths (E-7; the `paths` of `kernel.lock`, format in `layouts.md`):

1. `decorum/kernel`
2. `decorum/prompts`
3. `decorum/evolver/contracts`
4. `decorum/evolver/check.sh`
5. `decorum/evolver/new_version.sh`
6. `decorum/evolver/lock_kernel.sh`
7. `decorum/evolver/generate.sh`

`guides/` and `reference/` are not hash-locked; nor are `evaluate.sh`, `collect.py` and `loop/`.

### 3.4 `--workspace`

How the proposer runs the gate, in the exported copy of its workspace (phase 2 `02` section 9.1), which holds no
project git history.

- Requires `--out`; `--real-smoke` with it is a usage error (exit 2).
- Step 2 compares hashes only and runs no git command; it does not compare `lock_kernel.sh` and `generate.sh`.
- The `outside_change` record is `skip` with code `workspace` (the host's diff guard, phase 2 `03` G0.2, enforces
  it). `frozen_content` runs.
- Every other step is the same. The host then re-runs the full gate, without `--workspace`, on its own copy;
  that run is the one that decides.

### 3.5 Where it runs; the version folder; the parent

- Two kinds of tree: a checkout of the repository (the main checkout, or the host's checkout of branch
  `evolver/main`) at the lock commit or any later commit; and, with `--workspace`, the exported copy with no git
  history. Without `--workspace` the tree must be a git checkout (exit 2 otherwise).
- The tree whose kernel, lock and git state are checked is always the one `check.sh` itself lies in (found from
  its own path). `node_modules` comes from the tree, else from `DECORUM_NODE_MODULES`.
- The version folder may be outside `decorum/versions/` (the Evolver host's copy under its run folder, EA-54).
  The parent named by its manifest is then looked up **first** beside the version folder (a sibling folder with
  the parent's name), **then** under `decorum/versions/` of the tree. `v000-base` is always taken from
  `decorum/versions/` of the tree. Read-only access to both is enough.
- The version folder itself is never an "outside change" of step 3, wherever it lies.
- Two gate runs on different version folders may run at once.

### 3.6 What it writes

- Only under the result folder (`--out`, or the default above) and under `$TMPDIR`. It writes nowhere else, so
  it passes on a tree in which everything except those two folders is read-only.
- It takes no git lock: it runs no git command that writes, and its read-only git commands (`git status
  --porcelain`, `git diff --quiet`, `git cat-file -e`) run with `GIT_OPTIONAL_LOCKS=0`.

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | No step failed (`pass` and `skip` records only) |
| `1` | A step failed (at least one `fail` record) |
| `2` | Usage or environment error: bad arguments, `--workspace` without `--out`, `--real-smoke` with `--workspace`, `<version-dir>` not a directory, `kernel.lock` missing or unreadable, `v000-base` missing, no `node_modules`, `$TMPDIR` not writable, no git checkout without `--workspace` |

---

## 4. `main.ts hash`

Owner: phase 1 (`hash kernel` and `hash version` from `phase1-m3`, W3.1; `hash tree` from `phase1-m6a`, W6.1).
Source: V-3. **The hashing algorithm (which files, path and line-ending normalisation, byte layout) is defined
in [`layouts.md`](layouts.md) and its reference implementation `contracts/tests/reference_hash.py`; it is not
repeated here.**

### Usage

```usage
node decorum/kernel/src/main.ts hash kernel | hash version <dir> | hash tree <path>
```

| Argument | Meaning |
|---|---|
| `kernel` | Hash of the kernel of the tree `main.ts` lies in: `kernel/src/**`, `kernel/package.json`, `kernel/package-lock.json`, `prompts/**` |
| `version <dir>` | Hash of a version folder: `rulebook.yaml`, `rules/`, `playbook/`, `team/`; `manifest.json` is not hashed |
| `tree <path>` | Hash of one file or one folder (every file under it except `node_modules/`); used for the hash-locked paths |

### Behaviour

- Prints exactly one line to standard output: 64 lowercase hexadecimal characters and a newline. Nothing else
  goes to standard output.
- Exits 0. A missing path exits 2 with the reason on standard error and prints nothing on standard output; any
  other usage error also exits 2.
- Reads no git and writes no file.

```output hash kernel
78363fc35b9157e49d588ceaf169754a831d24db0192aff3c19fc91403bb2f54
```

```output hash version
9a83724cf3c3b4d36707aec8cb799de59dc753b748a5044356ac03f7d053054e
```

```output hash tree
c4303934a768db8f1c6f7a22a619a4d3de7af136df0d7d4339f231ab55c7b0c5
```

(The samples are the fixture values of `fixtures/kernel.lock` and `v900-fixture`'s `parent_sha256`.)

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | The hash was printed |
| `2` | Missing path or usage error; reason on standard error |

---

## 5. `evaluate.sh`

Owner: the Evolver team (W6.5 = WE5.1 to WE5.5, WE5.9). Source: E-15, E-16. One command scores every trial of
every later experiment the same way. It is a thin wrapper around `collect.py evaluate`.

### Usage

```usage
decorum/evolver/evaluate.sh <version> <dataset> [--attempts n] [--tasks id,id,…|@file] [--mode forum|single|vote|peer-review|lead] [--backend local|prime|faux] [--rule-mode all=enforce|all=describe_only|<rule-key>=describe_only]... [--concurrency n] [--max-cost-usd x] [--abort-after-invalid n] [--retry-infra n] [--resume] [--out dir] [--no-manifest-write] [--allow-unlocked] [--dry-run]
```

| Argument | Meaning |
|---|---|
| `<version>` | A version name under `decorum/versions/` of the tree, or a directory path to a version folder (anywhere). One call evaluates one version |
| `<dataset>` | The **path of a dataset file** in the format of `layouts.md` (WC.5, E-15b). It is a file path, not a name. `results.json` records it as `<slug>@<first 12 characters of the content hash>`, the dataset ref of `layouts.md` 6.2: `<slug>` is the dataset file's stem (its base name without `.json`), which `datasets.py` derives from the dataset's `name` by `slugify(name)`; `name` itself is a human name that may hold spaces and is never used in the ref |

| Flag | Value | Default | Meaning |
|---|---|---|---|
| `--attempts` | `n` | `1` | n attempts per task (n ≥ 1). An attempt is one trial of one task. Attempt k of every requested task is launched as one launcher job, so `attempts[]` has one entry per attempt number. Attempts run one after another. A call with no `--tasks` and `--attempts 1` is one pass. Replaces `--repeats` |
| `--tasks` | `id,id,…` or `@file` | all tasks of the dataset | Run only these tasks of the dataset. `@file` names a text file with one task id per line (blank lines and lines starting with `#` ignored). An id not in the dataset is a usage error (exit 2); duplicates are dropped, first occurrence kept. Recorded as `tasks_requested` (null without `--tasks`) |
| `--mode` | `forum`, `single`, `vote`, `peer-review` or `lead` | `forum` | The trial mode, passed to the launcher (`MODE`) and recorded. `lead` (added 2026-12-02): one lead agent with the full coding tools that delegates to subagents (`spawn_subagent`, `message_subagent`), its system prompt a fixed frame plus the version's `playbook/lead.md`; no forum and no rules (layouts.md 1.4) |
| `--backend` | `local`, `prime` or `faux` | `local` | `local` launches through `run_baseline.sh`; `prime` through `base_forum/scripts/run_prime.py`; `faux` is free (section 6). Both real backends launch only through the launcher section (section 7) |
| `--rule-mode` | `all=enforce`, `all=describe_only` or `<rule-key>=describe_only` | `all=enforce` | Repeatable (P0), passed to the launcher and from it to the kernel (K-7a, W4.24). See section 5.2 |
| `--concurrency` | `n` | `2` (`local`), `10` (`prime`), `1` (`faux`) | Task concurrency (trials at once), passed to the launcher and recorded as `concurrency` |
| `--max-cost-usd` | `x` | no cap | Launch no further trial once the recorded cost (`summary.cost_usd`) reaches x dollars; `stopped: "max_cost"`, exit 3. `0` launches no trial (section 5.4) |
| `--abort-after-invalid` | `n` | no limit | Stop as soon as more than n trials are `invalid` or `infra_error` (after retries); `stopped: "too_many_invalid"`, exit 3. `0` stops at the first |
| `--retry-infra` | `n` | `0` | Re-run each `infra_error` trial up to n times; only the last run is scored; `infra_retries` records the count. An `invalid` trial is never re-run |
| `--resume` | - | - | With `--out` naming a folder whose `results.json` has `complete: false`, run only the missing trials (section 5.4). Requires `--out` |
| `--out` | `dir` | `decorum/evolver/results/<version name>/<slug>@<hash>/<UTC timestamp YYYYMMDDTHHMMSSZ>/` of the tree | Write there instead. Without `--resume` the folder must not already hold a `results.json` (exit 2) |
| `--no-manifest-write` | - | - | Do not append to the version's `manifest.json` `scores` |
| `--allow-unlocked` | - | - | Non-faux backends only: allow a call while `decorum/evolver/kernel.lock` does not exist; `results.json` then carries `unlocked: true`. Has no effect when `kernel.lock` exists (the kernel-hash check then applies) or with `--backend faux` |
| `--dry-run` | - | - | Check everything a real call checks before it launches, print the launcher command of each job, and stop (section 5.5) |

| Variable | Default | Meaning |
|---|---|---|
| `DECORUM_FAUX_REWARDS` | - | `--backend faux` only: the rewards file (section 6.2). Unset: every reward is 1 |
| `TMPDIR` | system default | Scratch files |

The environment is passed through unchanged to the launcher (so the launcher's model and thinking settings,
B-8, apply); `evaluate.sh` itself sets only the settings of section 7.

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | Complete (`complete: true`); for `--dry-run`, every check passed |
| `3` | Stopped by a cap: `stopped` is `"max_cost"` or `"too_many_invalid"` |
| `2` | Usage or environment error (bad arguments, missing version folder or dataset file, an unknown rule key, a refused kernel hash, a missing `kernel.lock` without `--allow-unlocked`, a results folder that cannot be combined with this call) |
| `1` | Crash (any other failure, including a launcher that cannot be started or ends without its trials) |

### 5.1 Kernel-hash check (R19, EA-39)

- With a backend other than `faux`, `evaluate.sh` refuses to start (exit 2) when `hash kernel` of the tree
  differs from `kernel_sha256` in `decorum/evolver/kernel.lock`.
- Before `kernel.lock` exists (the Evolver's integration at `phase1-m4`) it runs only with `--allow-unlocked`,
  and `results.json` then carries `unlocked: true`; without the flag it exits 2. Otherwise `unlocked` is
  `false`.
- Unlocked results are never used for the noise run, the rounds, the finalists or the test.
- `--backend faux` makes no kernel-hash check.
- `kernel_sha256` in `results.json` is `hash kernel` of the tree; `version_sha256` is `hash version <dir>` of
  the version folder (V-3). Before the kernel CLI exists they are computed by the reference implementation in
  `contracts/tests/reference_hash.py`, which gives the same value (`layouts.md`).

### 5.2 Rule mode

- Forms (K-7a): `all=enforce` (the default when no `--rule-mode` is given), `all=describe_only` (every rule in
  `describe_only`), `<rule-key>=describe_only` (that rule in `describe_only`, the others enforced; give it
  once per rule). Any other value (including `all=silent`, which is P2, and the kernel's bare `enforce` /
  `describe_only`) is a usage error (exit 2).
- Entries combine: `all=enforce` with any number of `<rule-key>=describe_only` entries means those rules in
  `describe_only` (this is how the Evolver's host passes its common flag `--rule-mode all=enforce` beside the
  describe arm's keys). `all=enforce` together with `all=describe_only` is a usage error. `<rule-key>=describe_only`
  beside `all=describe_only` is allowed and changes nothing.
- A rule key the version does not have is a usage error (exit 2), checked before anything launches.
- With `--mode single`, `vote`, `peer-review` or `lead` (which load no rule) only `all=enforce` is accepted.
- Recorded in `results.json` as `rule_mode` and `rule_modes`, as in `summary.json` (TR-5):
  `rule_mode` is `enforce` (no rule in `describe_only`; `rule_modes` is `{}`), `describe_only` (`all=describe_only`;
  `rule_modes` maps every rule key of the version to `describe_only`) or `per_rule` (`rule_modes` maps exactly the
  given keys to `describe_only`). `rule_modes` is a map, never a list.
- Passed to the launcher as `RULE_MODE` (section 7), the given entries in the given order, space-separated.
  Limit: a change to a rulebook value cannot be made describe-only.

### 5.3 `results.json`

- **When it is written.** `<out>/results.json` is **first written just before the first job is launched**, with
  `complete: false`, `stopped: null`, the attempt's `attempts[]` entry (`complete: false`, no trials) and the
  summary of no trials. It is then **rewritten atomically (temporary file in `<out>`, then rename) when a job
  starts** (a new `attempts[]` entry, or a retry or resume job of an existing one), **after every finished
  trial**, and once more when the call ends (setting `complete` or `stopped`), so it is always a whole, valid
  file. **A missing `results.json` therefore means nothing was launched.** The one call that writes it without
  launching a job is `--max-cost-usd 0` (5.4): it writes it once, with `stopped: "max_cost"` and `attempts: []`.
  Schema: `results.schema.json`; fixtures `fixtures/results-complete.json` and
  `fixtures/results-incomplete.json`. The shape of E-15:

```json
{ "schema_version": 1, "complete": false, "stopped": null, "unlocked": false,
  "version": "v000-base", "version_sha256": "...", "kernel_sha256": "...",
  "dataset": "evolve-20@8d02c6a1daca", "tasks_requested": null,
  "mode": "forum", "rule_mode": "enforce", "rule_modes": {}, "backend": "local", "concurrency": 4,
  "models": { "manager": "...", "member": "..." },
  "thinking": { "manager": "...", "member": "..." },
  "attempts": [ { "attempt": 1, "job": "<job name>", "started_at": "...", "complete": true, "trials": [
    { "task": "<task id>", "trial_dir": "<absolute path to the folder holding summary.json>",
      "reward": 1, "outcome": "passed", "valid": true, "validity": "valid",
      "infra_reason": null, "infra_retries": 0, "rule_errors": 0, "end_reason": "manager_done",
      "cost_usd": 1.23, "duration_sec": 912, "grade_source": "verifier" } ] } ],
  "summary": { "pass_rate_per_attempt": [0.65], "mean": 0.65, "tasks_that_flipped": 0,
               "invalid": 0, "infra_errors": 0, "cost_usd": 29.4 } }
```

- The numbers are placeholders. `models` and `thinking` are the model ids and thinking levels of the job, read
  from its `config.json` (B-6); `member` is null only in `--mode single`. With `--backend faux` they are the
  launcher's defaults (manager `moonshotai/kimi-k3`, `max`; member `moonshotai/kimi-k2.7-code`, `high`; member
  null under `--mode single`).
- `version` is the version name (section 1.2). `complete` is true only when every requested trial of every
  attempt has its final result; it is never true while `stopped` is non-null. An `attempts[]` entry is added
  (with `complete: false` and no trials) in the rewrite just before its first job is launched; its `job` names
  that first job.
- `trial_dir` is the absolute path of `<trial folder>/agent/decorum`, the folder that holds (or should hold)
  `summary.json` (trial folder layout: `layouts.md`). The field is set for every trial; the folder may be missing
  when the trial failed outside the kernel (`layouts.md` 8.5), and readers handle that.
- Trials are listed in the order they finished; readers sort as they need (the Evolver sorts by attempt, then
  task id, EA-19).
- `cost_usd` of a trial is the sum over every run of it (the scored run and the runs a retry replaced), read
  from each run's `summary.json`, else from the launcher's trial record (`layouts.md`); null when no run
  reported a cost. `summary.cost_usd` is the sum of the trials' `cost_usd` (null as 0).
- `duration_sec` of a trial is the scored run's `summary.json` `duration_sec`, else the seconds from
  `result.json` `started_at` to `finished_at`, else null. `rule_errors` and `end_reason` come from `summary.json`
  and are null when the scored run has no parseable summary (a `sandbox` or `no_summary` trial).
- **What `<out>` holds**: `results.json`, `evaluate.log` (the collector's log), and `jobs/<job>/` (the job
  folders of section 7.3). The collector copies nothing out of trial folders (no verifier output). Besides
  `<out>` and `$TMPDIR`, a call writes only the `scores` entry of section 5.6.

### 5.4 Resume, retries and caps

- `--resume` requires `--out`. If `<out>` holds no `results.json`, nothing was launched (5.3) and the call starts
  from the beginning. If it has `complete: true`, nothing runs and the exit is 0. If it has `complete: false`,
  only the missing trials run. Before deciding what is missing, the resume collects, from the job folders the
  call already wrote under `<out>/jobs/`, every trial that finished there (its trial folder holds `result.json`)
  but is not yet in `results.json` (a kill between a trial's end and the rewrite), so no finished trial is run
  again and none is lost. A trial with no `result.json` in a job that was killed was in progress and is missing.
  The resumed call must name the same version (same `version_sha256`), dataset, mode, rule mode and backend as
  the recorded one; otherwise exit 2. A resume after a cap stop clears `stopped` (the caller passes the new
  `--max-cost-usd`).
- **Job names; a job folder is never reused.** Attempt k's first job is `attempt-<k>`; a retry round is
  `attempt-<k>-retry-<r>` and a resume `attempt-<k>-resume-<r>`, with r = 1, 2, … the next number of that kind
  not yet used under `<out>/jobs/`. A resume (also one after a cap stop, and a restart of a call whose
  `results.json` is missing) never launches into an existing job folder: it launches `attempt-<k>` for an
  attempt with no `attempts[]` entry yet, and `attempt-<k>-resume-<r>` with only the missing tasks for an
  attempt that has one. This holds for `local` and `faux`. The one exception is `prime`: it calls the runner's
  own resume on the attempt's last job (`run_prime.py --resume <job folder>`, section 7.4), which continues that
  job in its own folder and never starts another solution for a completed trial.
- `--retry-infra n`: after an attempt's job ends, its `infra_error` trials are launched again (a new job
  `attempt-<k>-retry-<r>` with only those tasks), up to n times per trial. Only the last run is scored.
- `--max-cost-usd x`: once `summary.cost_usd` reaches x no further trial is started; trials already running
  finish and are collected; then `stopped: "max_cost"`, `complete: false`, exit 3. With `--backend local` the
  call stops the launcher's starts by creating `<job>/STOP` (section 7.5) as soon as it sees the cap reached
  (it polls the job folder at least every 5 seconds), so no trial is started after the cap and none is ended
  with its cost unrecorded; the launcher's exit 3 is expected then. `--max-cost-usd 0` launches
  no trial: the call checks everything, writes `results.json` once with `stopped: "max_cost"`,
  `complete: false`, `attempts: []`, and exits 3.
- `--abort-after-invalid n`: as soon as more than n trials are `invalid` or `infra_error` after their retries,
  the call stops starting trials, ends its running job, keeps what finished, and writes
  `stopped: "too_many_invalid"`, `complete: false`, exit 3.
- Two calls with different output folders may run at once, also on the same version (the Evolver's parent
  sentinels are a second call with `--tasks`, never part of the candidate's job).

### 5.5 `--dry-run`

- Checks everything a real call checks before it launches: the arguments, the version folder, the dataset file,
  the task list, the rule keys of `--rule-mode`, and the kernel-hash check of 5.1 (including `kernel.lock`
  missing without `--allow-unlocked`).
- Prints, for each job it would start (one per attempt; with `--resume`, only those for missing trials), one
  line `launch: <command>`, where `<command>` is the shell-quoted launcher invocation with its settings
  (section 7), then runs that launcher with `DRY_RUN=1` and passes its output through (the launcher's own dry
  run). With `--backend faux` the line is `launch: faux attempt=<k> tasks=<id>,<id>,…`.
- Launches no trial, spends nothing, takes no lock, creates no folder outside `$TMPDIR`, and writes no
  `results.json` and no `scores` entry. Exit 0, or 2 with the message the real call would give.

### 5.6 The `scores` entry

Unless `--no-manifest-write` is given, and only when `complete` is true and `tasks_requested` is null,
`evaluate.sh` appends one entry to the version folder's `manifest.json` `scores` (schema: `manifest.schema.json`):

```json
{ "dataset": "<slug>@<hash>", "mode": "forum", "rule_mode": "enforce", "rule_modes": {}, "attempts": 1,
  "pass_rates": [0.65], "mean": 0.65, "cost_usd": 29.4, "results_path": "<absolute path of results.json>" }
```

`attempts` is the number of attempts, `pass_rates` equals `summary.pass_rate_per_attempt`, `mean` and `cost_usd`
equal the summary's. The append is atomic and safe against another call appending at the same time.
`manifest.json` is not hashed (V-3), so this does not change `hash version`.

### 5.7 Scoring rules (E-16)

Applied by one collector (`collect.py`) and stated in its output (`evaluate.log` names these rules).

- **Reward** is read with this precedence: `regrade/reward.json`, then `verifier/reward.json`, then Pier's result
  (the places are defined in `layouts.md`). `grade_source` records which: `regrade`, `verifier` or `pier`;
  `faux` for the faux backend (section 6); null when no place holds a reward (then `reward` is null).
- **`validity`** is `valid`, `rule_invalid` or `infra_invalid`; `valid` is true exactly when `validity` is
  `valid`.
  - `rule_invalid`: `summary.json` reports `rule_errors > 0`. It takes precedence over everything below.
  - `infra_invalid`: `summary.json` is missing or unparseable, or its `validity` is `infra_invalid` (TR-5), or no
    grade exists. `infra_reason` is then one of `no_summary`, `kernel_crash`, `config_error`, `model_api`,
    `signal`, `sandbox`, `no_grade`; it is null for every other trial.
- **Each `infra_reason` value has one source.** `kernel_crash`, `signal` and `model_api` are copied from
  `summary.json` (`infra_reason`, TR-5). The collector sets the other four itself. The collector applies the
  checks in this order and stops at the first that holds:

  | Order | Condition | Result |
  |---|---|---|
  | 1 | `summary.json` parses and reports `rule_errors > 0` | `rule_invalid`, `infra_reason` null |
  | 2 | The launcher's trial record reports a failure outside the kernel (image, container or Prime sandbox) | `infra_invalid`, `sandbox` |
  | 3 | The launcher's trial record shows the kernel exited 2 | `infra_invalid`, `config_error` |
  | 4 | `summary.json` is missing or does not parse, for any other reason | `infra_invalid`, `no_summary` |
  | 5 | `summary.json` has `validity: infra_invalid` | `infra_invalid`, its own `infra_reason` (`kernel_crash`, `signal` or `model_api`) |
  | 6 | The summary is valid and none of the three reward places holds a reward | `infra_invalid`, `no_grade` |
  | 7 | Otherwise | `valid` |

  The launcher's trial record and how "failure outside the kernel" and "kernel exited 2" are read from it are
  defined in `layouts.md` (job folder layout).
- **Comparison modes.** A `--mode single`, `vote`, `peer-review` or `lead` trial is classed the same way: its summary
  carries `valid`, `validity` and `infra_reason` too (TR-7). It is never `rule_invalid`, because those modes load
  no rule; its `rule_errors` is recorded as 0.
- **`outcome`**: `passed` (valid, reward 1), `failed` (valid, graded, reward 0), `invalid` (`rule_invalid`;
  counts as a fail, never retried; its `reward` is still recorded) or `infra_error` (`infra_invalid`; excluded
  from the pass rate, retried under `--retry-infra`).
- **Pass rate.** For each `attempts[]` entry: passed / (passed + failed + invalid) over its trials; null when
  that denominator is 0. An `invalid` trial counts as a fail, so a broken rule cannot drop hard tasks from the
  score. An `infra_error` trial is excluded and reported separately (`summary.infra_errors`). `summary.mean` is
  the mean of the non-null per-attempt pass rates (null if none). `summary.tasks_that_flipped` counts tasks with
  at least one `passed` and at least one `failed` or `invalid` trial across the attempts. `summary.invalid` and
  `summary.infra_errors` count trials over all attempts.
- **The 10% flag.** An `attempts[]` entry (one pass, when the task list is a whole split, i.e.
  `tasks_requested` is null) with more than 10% of its trials `infra_error` after retries is flagged: its
  attempt number is listed in `summary.infra_flagged_attempts` (always `[]` when `tasks_requested` is not null).
- **Refusal to combine.** The collector refuses to combine trials whose kernel hash, version hash, models,
  thinking levels, limits or rule mode (`rule_mode` and the `rule_modes` map) differ, whether within a call
  (a trial whose `summary.json` names other hashes or rule mode than the call) or across a `--resume`: it writes
  nothing more and exits 2.
- **The manifest append** follows 5.6.

### 5.8 What `evaluate.sh` relies on

`evaluate.sh` relies on no launcher behaviour beyond section 7: the six settings of 7.2, the entry points and
the Prime resume of 7.4, and the job folder layout and trial records of `layouts.md`.

---

## 6. Faux backend

Owner: the Evolver team (WE5.2; switched to the scripted trial in WE6.2). Source: E-15a; phase 2 `02` section
6.4; phase 2 `06` E0 (faux bullets). `--backend faux`: no Docker, no model key, no verifier, no money spent (a trial records a cost only when the
rewards file gives one, 6.2).

### 6.1 What a faux trial is

- **Before `phase1-m4`**: each trial is a copy of a WC.6 fixture trial folder: `fixtures/trial-decisions/`, or
  `fixtures/trial-rule-error/` for a trial marked `rule_error`.
- **From `phase1-m4`** (work item WE6.2, on phase 1's W4.18): each trial is the kernel's `--faux smoke` scripted
  trial run on the host against a temporary git repository (under `$TMPDIR`) with the given version, mode and rule
  mode, so the version's rule files really run.
- The trial folder is written into a faux job folder `<out>/jobs/<job>/` laid out as a launcher job
  (`layouts.md`), so `trial_dir` exists for every trial. `<job>` is named as for a real backend (section 7.2,
  `job folder`; section 5.4): `attempt-<k>`, `attempt-<k>-retry-<r>` for a retry round,
  `attempt-<k>-resume-<r>` for a resume.
- Before writing, the faux backend sets in the copy, so the trial, its task and `results.json` agree:
  - in `summary.json`: the call's `version.name`, `version.sha256` and `kernel.sha256` (fixture replay only; the
    scripted trial writes them itself); the call's `mode`, `rule_mode` and `rule_modes` (section 5.2), so
    `--rule-mode <rule-key>=describe_only` (e.g. `task.verify=describe_only`), `--rule-mode all=describe_only`
    and `--mode single` are accepted and recorded on faux as on a real backend; and `cost_usd`, the trial's faux
    cost (6.2). Under `--mode single`, `vote` or `peer-review` the copied schema 2 summary is instead replaced
    by a schema 1 comparison summary, as those modes write (TR-2, TR-7): `mode`, `valid`, `validity` (`valid`),
    `infra_reason` (null), `end_reason`, `cost_usd`, `duration_sec` and `models` with today's schema 1 keys
    `authority`, `worker`, `authority_thinking`, `worker_thinking` (`worker` and `worker_thinking` null under
    `single`; the TR-5 renames apply to schema 2 only), and no `schema_version`, `rules` or `rule_errors`; it validates against
    `trace.schema.json#/$defs/comparison_summary_validity`. A rewards-file entry `"rule_error"` (or an
    activation override) on a call with such a mode is a usage error (exit 2): those modes load no rule;
  - in `config.json`: `task.path`, to a path whose base name is the trial's task id (`layouts.md` 8.1: the task id
    of a trial is the base name of `task.path`);
  - in `result.json`: `task_name`, to the trial's task id; `agent_result.cost_usd`, to the trial's faux cost;
  - the reward places (`layouts.md` 9.4), per the rewards file: `verifier/reward.json` `reward` and `result.json`
    `verifier_result.rewards.reward` are set to the trial's reward; a copy holds no `regrade/`. A trial of task
    B therefore never reads as task A anywhere in its folder.
- A trial marked `infra_error` (or the first run of one marked `infra_error_once`) has its `summary.json`
  removed, so the collector classes it `infra_invalid` with `infra_reason: no_summary` through its normal path.
  Such a run has no reward: its `verifier/reward.json` is removed and `result.json` `verifier_result` is null,
  and `results.json` records `reward: null`, `grade_source: null`.
- An activation override (6.2) is written into the trial's `summary.json`.
- Every trial: `cost_usd` is the faux cost of 6.2 (0 unless an object entry gives `cost_usd`), read by the
  collector through its normal path (`summary.json`, else `result.json` `agent_result.cost_usd`), so
  `--max-cost-usd` stops a faux call as it stops a real one; `grade_source: "faux"` and `reward` from the rewards
  file (6.2) for every run that has a reward; the collector takes the reward from the rewards file, not from
  the reward places. No kernel-hash check (and so no `--allow-unlocked` concern), no host lock. `results.json`
  has the frozen schema and is written and rewritten as for a real backend (5.3). Every other flag behaves as for
  a real backend.
- **Kernel hash.** A faux call records as `kernel_sha256` (in `results.json` and in each trial's `summary.json`
  `kernel.sha256`) `hash kernel` of the tree it runs in (5.1), as a real call does; it reads no `kernel.lock`. A
  test of the Evolver loop that runs faux behind a stand-in `kernel.lock` therefore writes that stand-in with
  `kernel_sha256` set to this value. The stand-in takes its format (members, order, the seven `paths` keys) from
  the contracts fixture `fixtures/kernel.lock` (phase 2 `06` WE0.5); the fixture is a format fixture, and its
  constants are not the hash of any tree.
- The Evolver records a faux trial's cost as `cost_source: results`, `usd` the recorded `cost_usd` (0 unless the
  rewards file gives one) (EA-24, EA-25).

### 6.2 The rewards file (`DECORUM_FAUX_REWARDS`)

`DECORUM_FAUX_REWARDS` names a JSON file (example: `fixtures/faux-rewards.example.json`). Unset: every trial is
reward 1. Set to a file that is missing, does not parse, or breaks the rules below: exit 2 before anything runs.

- **Top level**: an object. Each key is either a version hash (64 lowercase hex characters, the
  `version_sha256` of a call) or `"*"` (any version not listed). The call uses the entry of its own
  `version_sha256` if present, else `"*"`, else every reward is 1.
- **Under a version key**: an object mapping a task id to a list with **one entry per attempt** (entry 1 for
  attempt 1, and so on).
- **An entry** is one of:

  | Entry | Meaning |
  |---|---|
  | `1` | Valid trial, reward 1 (`passed`) |
  | `0` | Valid trial, reward 0 (`failed`) |
  | `"rule_error"` | The trial is a rule error: a copy of `trial-rule-error/` (`rule_invalid`, `outcome: invalid`), recorded with reward 0. Never retried |
  | `"infra_error"` | The trial is `infra_invalid` on every run (so it stays `infra_error` after retries) |
  | `"infra_error_once"` | The trial is `infra_invalid` on its first run only; a re-run under `--retry-infra` behaves as `1` |
  | `{ "reward": 0 or 1, "activation": [ { "rule", "hook", "effect", "count" } ], "cost_usd": x }` | Valid trial with that reward. `activation` and `cost_usd` are optional; no other member is allowed. `cost_usd` is a number ≥ 0, the trial's faux cost in dollars (default 0): it is written into the trial's `summary.json` and `result.json` (6.1), so it is the trial's `cost_usd` in `results.json`, counts in `summary.cost_usd`, and lets `--max-cost-usd` be tested on faux; every other entry kind costs 0. Each `activation` item sets `rules.<rule>.by_hook.<hook>.<effect>` to `count` in the trial's `summary.json` (creating the rule and hook with all other counts 0 and `evaluations` equal to `count` if absent). `rule` is a rule key, `hook` a hook name, `effect` one of `allow`, `refuse`, `defer`, `notify`, `route`, `count` an integer ≥ 0. Items apply in order. `forum.jsonl` is not changed, so the fold invariant of TR-5 does not hold for an overridden count |

- A task that is not listed, and an attempt beyond the end of its list, get `1`.
- This one format satisfies both descriptions in the docs: a file whose only key is `"*"` is exactly "task id →
  list of rewards per attempt" (E-15a, phase 2 `06` E0); the version-hash keys and the object entry are "keyed by
  version hash, then task, with an optional activation override (rule, hook, effect, count)" (phase 2 `02` 6.4,
  WE0.2, WE5.7).

Example (the fixture, with the task ids shortened; the first key is `hash version` of `v900-fixture`):

```json
{
  "bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539": {
    "<TASK_A>": [1, { "reward": 1, "activation": [{ "rule": "task.verify", "hook": "task.close", "effect": "refuse", "count": 2 }] }],
    "<TASK_B>": ["rule_error", "infra_error_once"]
  },
  "*": {
    "<TASK_A>": [0, "infra_error"],
    "<TASK_B>": [{ "reward": 0, "cost_usd": 0.5 }, 1]
  }
}
```

---

## 7. Launcher

Owner: phase 1 (B-4, B-5; W3.3 to W3.5, W4.24). The Evolver team consumes this section and requests changes; it
does not edit the launcher files. `evaluate.sh` depends on nothing else in the launcher (E-15, B-5).

### 7.1 The three launchers

- `base_forum/scripts/run_baseline.sh` — the local launcher (environment variables; Pier and Docker).
- The Pier adapter `base_forum/pier_adapter/decorum_pier/agent.py` — agent kwargs, given to Pier as
  `--ak <kwarg>=<value>` by `run_baseline.sh` and stored in the agent config by `run_prime.py`.
- `base_forum/scripts/run_prime.py` — the Prime runner (environment variables, the same names as
  `run_baseline.sh`).

### 7.2 The six settings

| Thing | run_baseline.sh | Pier adapter | run_prime.py | Works from | Behaviour |
|---|---|---|---|---|---|
| `version` | `VERSION` | `version` | `VERSION` | `phase1-m3` (W3.3 to W3.5) | A name under `decorum/versions/` or a directory path. Default `v000-base0` until M4, then `v000-base`. Replaces `RULEBOOK` / kwarg `rulebook`: setting `RULEBOOK` exits 2 with a message naming `VERSION`. The adapter uploads the version folder (B-2); `run_prime.py` snapshots it into `<job>/.runtime/version` (B-4). The version name feeds the default job name. `evaluate.sh` passes the absolute path of the version folder |
| `task list` | `DATASET` and `TASK_IDS` | - (`run_baseline.sh` passes one Pier `-i <task id>` per task, and the kwarg `dataset=<slug>@<hash>`) | `DATASET` and `TASK_IDS` | `phase1-m3` (W3.5, W3.4) | `DATASET` is a dataset name (as today) or the path of a dataset file in the `layouts.md` format; it sets the benchmark and the ordered task list, and the job records it as the dataset ref `<slug>@<hash>` (`<slug>` the dataset file's stem, `layouts.md` 6.2). `TASK_IDS` is an explicit list of task ids, comma-separated, no spaces: run only these tasks of the dataset, in the order given. An id not in the dataset exits 2. `TASK_IDS` without `DATASET`, and `TASK_IDS` with `N_TASKS` or `TASKS`, exit 2. `evaluate.sh` always passes `DATASET=<dataset file path>`, and `TASK_IDS` whenever it runs a subset (`--tasks`, a resume, a retry) |
| `task concurrency` | `CONCURRENCY` | - (Pier `-n <n>`) | `CONCURRENCY` | today; contract from `phase1-m3` (W3.5) | Trials at once, a whole number ≥ 1 (Prime: 1 to 30). Default 2. Recorded in the job `config.json` (B-6) |
| `rule mode` | `RULE_MODE` | `rule_mode` | `RULE_MODE` | `phase1-m4` (W4.24) | One or more space-separated entries, each `all=enforce`, `all=describe_only` or `<rule-key>=describe_only`; unset or empty means `all=enforce`. `run_baseline.sh` passes it as `--ak "rule_mode=<entries>"`; `run_prime.py` puts it in the agent kwargs; the adapter adds one `--rule-mode <entry>` per entry to the kernel command (B-1). A malformed entry or a rule key the version does not have exits 2 before any trial starts. The job `config.json` records `rule_mode` (`enforce`, `describe_only`, `per_rule`) and the map `rule_modes` (B-6). From `phase1-m3` until W4.24 lands, a value other than empty or `all=enforce` exits 2 (so a rule mode is never silently dropped) |
| `dry run` | `DRY_RUN=1` | - | `DRY_RUN=1` | `run_baseline.sh` today; with version `phase1-m3`, with rule mode `phase1-m4`; `run_prime.py` `phase1-m3` (W3.4) | Any non-empty value. Launches nothing, creates no job folder, exit 0 (or 2 on a failed check); prints the job line (7.3) and the plan. `run_baseline.sh` runs every check of its settings: `RULE_MODE`, `TASK_IDS` (and its conflicts with `DATASET`, `TASKS`, `N_TASKS`), `DATASET` (resolved to its tasks and dataset ref), `VERSION`, `BENCHMARK`, `MODE`, `CONCURRENCY` and the other numeric settings, the `JOB_NAME` pattern, the refusal of an existing job folder, and every task id against the task list (and against the benchmark's task folders when they are already fetched; otherwise the time limit is the benchmark catalog's and a note says so on standard error). It then prints the job line, the plan lines and the shell-quoted command that starts Pier, which carries `--ak version=…`, one `-i` per task, `-n <concurrency>`, `-o <JOBS_DIR> --job-name <JOB_NAME>` and, from M4, `--ak rule_mode=…` (today `pier run …`; from the stop file of 7.5, the same arguments after the adapter's Pier entry point), and exits before anything that needs Pier, Docker, the network or secrets: it skips the checks that Pier is installed and Docker is running, the fetch (clone) of the benchmark's tasks, the preparation of the SWE-bench Pro task copies, and the env-file and model-key checks. A dry run therefore needs no Docker, no Pier, no network, no env file and no API key. `run_prime.py` prints one line `plan: <JSON>` with keys `version`, `dataset`, `tasks`, `concurrency`, `rule_mode`, `job`; it makes no network call and needs no `PRIME_API_KEY` |
| `job folder` | `JOBS_DIR` and `JOB_NAME` | - (Pier `-o <JOBS_DIR> --job-name <JOB_NAME>`) | `JOBS_DIR` and `JOB_NAME` | today; refusal of an existing folder from `phase1-m3` (W3.5) | The job is written to exactly `$JOBS_DIR/$JOB_NAME`. `JOBS_DIR` default `base_forum/jobs`; `JOB_NAME` must match `[A-Za-z0-9][A-Za-z0-9_-]{0,120}`, default `<benchmark>-<mode>-<version or dataset>-<UTC time>` (local) and `prime-<UTC time>` (Prime). A launch whose job folder already exists exits 2. The caller learns the path deterministically: it sets both (`evaluate.sh` passes `JOBS_DIR=<out>/jobs` and `JOB_NAME=attempt-<k>`, `attempt-<k>-retry-<r>` or `attempt-<k>-resume-<r>`, named as section 5.4 says, so it never names an existing folder), and both launchers also print the line `job: <absolute job path>`. The folder's layout (`config.json`, one trial folder per task, the trial records) is defined in `layouts.md` |

The model and thinking settings keep their names (`AUTHORITY_MODEL`, `WORKER_MODEL`, `AUTHORITY_THINKING`,
`WORKER_THINKING`; kwargs `authority_thinking`, `worker_model`, `worker_thinking`; B-8). They are not part of this
contract: `evaluate.sh` does not set them and reads the values used back from the job `config.json`.

### 7.3 Output both launchers print

Both print, in a real launch and in a dry run, one line naming the job folder:

```output run_baseline.sh
job: /abs/path/to/out/jobs/attempt-1
```

### 7.4 Entry points and Prime resume

- `--backend local`: `base_forum/scripts/run_baseline.sh` with the settings of 7.2 and `MODE=<mode>`.
- `--backend prime`: `"${DECORUM_PRIME_PYTHON:-base_forum/.venv-prime/bin/python}" base_forum/scripts/run_prime.py`
  with the same settings and `MODE=<mode>`. (`BACKEND=prime run_baseline.sh` does the same thing; `evaluate.sh`
  calls `run_prime.py` directly.)
- Prime resume: `run_prime.py --resume <job folder>` reattaches to the recorded job and never starts another
  solution for a completed trial (today's behaviour). `evaluate.sh --resume` uses it for a Prime attempt.
- Exit codes: `run_baseline.sh` exits 2 on its own checks, 3 when its stop file (7.5) kept at least one task
  from starting, otherwise with Pier's exit code; `run_prime.py` exits
  2 on any error before or during the run and 0 when the coordinator finishes. `evaluate.sh` does not score from
  exit codes: it reads the trials from the job folder.

### 7.5 Stop file (`<job>/STOP`)

A caller stops a running launcher from starting trials, without ending the trials already running, by creating
the file `STOP` in the job folder. Works from: `run_baseline.sh` `phase1-m3` (W3.9); `run_prime.py` from when
Prime support lands (deferred; until then `evaluate.sh --backend prime` keeps ending the job as before).

- **The file.** `$JOBS_DIR/$JOB_NAME/STOP`, a regular file; its content is not read (empty is fine). Only the
  caller creates it, and only in a job folder that exists (the launcher creates the job folder; a caller never
  does). Nobody removes it: a job folder is never launched into again (section 5.4).
- **What the launcher does.** It checks for the file each time a concurrency slot is free and a task of the job
  is still waiting to start. Every start other than the first `CONCURRENCY` ones waits until at least 10 seconds
  have passed since the last trial of the job finished (its `result.json` was written), then checks; so a caller
  that polls the job folder at least every 5 seconds can stop the next start after a trial that reached its cap.
  While the file exists the launcher starts no further trial: a task not yet started gets no trial folder, no
  sandbox and no model call. Trials already started run to their end (agent, verifier, `result.json`) as without
  the file. When no trial is left running, the launcher prints one line naming the tasks it did not start, then
  its end-of-job summary as usual, and exits 3.
- **When the file changes nothing.** A file created after every task has started has no effect (the exit is as
  without it). A dry run never sees one (it creates no job folder).
- **The job folder after a stop.** As for a finished job, except that a task the file kept from starting has no
  trial folder (`layouts.md` 8.1, 9.2), and `STOP` is present. `config.json` (with `decorum.tasks` listing every
  task the job was launched with) and the job `result.json` are written as usual; the job `result.json`
  `n_total_trials` still counts every task. A reader finds the tasks not started as the tasks of
  `decorum.tasks` with no trial folder.
- **Output** (standard output, ids in the job's order, comma-separated, no spaces):

```output run_baseline.sh
stopped: 2 task(s) not started: instance_fixture__beta-2222,instance_fixture__gamma-3333
```

- **The caller.** `evaluate.sh` creates `STOP` in the folder of its running local job when its cost cap is
  reached (section 5.4), then lets the launcher end by itself and collects every trial that finished; the tasks
  not started are missing trials, run by a later `--resume` in a new job.

---

## 8. Appendix: every call the Evolver makes

Every call below is expressible with the flags of this file (Q-E0-3). `<x>`, `<c>` and the other placeholders
are those of the source section. A dataset argument is always a file path (`<D>`, `<V-file>`, `<T>`: the
`datasets.evolve`, `datasets.validation`, `datasets.test` files under `decorum/evolver/splits/`; `<T>` is
`decorum/evolver/splits/test-30.json`, phase 2 `05` XP-22). A call marked `needs_m3` or `needs_m4` is
expressible from that phase 1 milestone on: before W4.24 (`phase1-m4`) the launcher accepts only an empty
`RULE_MODE` or `all=enforce` (section 7.2), and a `<rule-key>=describe_only` entry needs a version that has that
rule key (section 5.2), so `task.close=describe_only` is run on `v000-base` (which has the rule `task.close`),
never on `v000-base0`.

### 8.1 `new_version.sh` (phase 2 `02` 6.1)

```
cd <ws>/repo && decorum/evolver/new_version.sh <parent version name> <child version name> --dest <ws>/repo/decorum/versions
```

### 8.2 `check.sh` (phase 2 `02` 6.2)

```
repo/decorum/evolver/check.sh repo/decorum/versions/<child> --out out/check --workspace
DECORUM_NODE_MODULES=<main checkout>/decorum/kernel/node_modules TMPDIR=<run>/host/<cNNN>/stage0/try-<n>/tmp \
<main checkout>/decorum/evolver/check.sh <run>/host/<cNNN>/stage0/try-<n>/<version_name> --out <run>/host/<cNNN>/stage0/try-<n>
```

### 8.3 `evaluate.sh` (phase 2 `02` 6.3)

Common flags on every call: `--mode forum --rule-mode all=enforce --backend <backend> --retry-infra 1
--no-manifest-write --max-cost-usd <x> --out <run>/host/<cNNN>/eval/<stage>-<n>`.

```
evaluate.sh <run>/candidates/c000/version <D> --attempts 1 --concurrency <full> --abort-after-invalid 3 --out <run>/host/c000/eval/noise-<n>   (+ common without its --out)
evaluate.sh <V> <D> --tasks <t1>,<t2>,<p> --attempts 1 --concurrency <small>                                (+ common)   canary
evaluate.sh <V> <D> --attempts 1 --concurrency <full> --abort-after-invalid 3                               (+ common)   full (a)
evaluate.sh <P> <D> --tasks <t1>,<t2>,<s1>,<s2>,<s3> --attempts 1 --concurrency <sentinel>                  (+ common)   full (b)
evaluate.sh <P> <D> --attempts 1 --concurrency <full> --abort-after-invalid 3                               (+ common)   parent_rerun
evaluate.sh <V> <D> --tasks <ids> --attempts 1 --concurrency <small>                                       (+ common)   confirm
evaluate.sh <V> <D> --tasks <ids> --attempts 1 --concurrency <small> --out .../confirm-2                   (+ common)   confirm retry
evaluate.sh <V> <D> --attempts 1 --concurrency <full> --abort-after-invalid 3                               (+ common)   fresh
<any of the above> --resume                                                                                              after a crash or timeout
evaluate.sh <run>/candidates/c000/version <D> --dry-run                                                     (+ common)   pre-flight at init (EA-53)
```

### 8.4 VALIDATION and TEST (phase 2 `02` 6.6, `05` XP-17, XP-22)

```
evaluate.sh <run>/candidates/<cNNN>/version <V-file> --mode forum --rule-mode all=enforce --backend <backend> --attempts 2 --concurrency <c> --retry-infra 1 --no-manifest-write --max-cost-usd <x> --out <run>/finalists/validation/<cNNN>

common: --backend <backend> --attempts 3 --concurrency <c> --retry-infra 1 --no-manifest-write --max-cost-usd <x>
evaluate.sh <R>/candidates/<W>/version   <T> --mode forum  --rule-mode all=enforce <common> --out <R>/finalists/test/winner
evaluate.sh <R>/candidates/c000/version  <T> --mode forum  --rule-mode all=enforce <common> --out <R>/finalists/test/base
evaluate.sh <R>/candidates/<W>/version   <T> --mode forum  --rule-mode <k1>=describe_only [--rule-mode <k2>=describe_only ...] <common> --out <R>/finalists/test/winner-describe
evaluate.sh <R>/candidates/c000/version  <T> --mode forum  --rule-mode all=describe_only <common> --out <R>/finalists/test/base-describe   (if the base won, XP-19)
evaluate.sh decorum/versions/c-hand      <T> --mode forum  --rule-mode all=enforce <common> --out <R>/finalists/test/c-hand
optional, with --attempts 1:
evaluate.sh decorum/versions/c-star      <T> --mode forum  --rule-mode all=enforce <common> --out <R>/finalists/test/c-star
evaluate.sh decorum/versions/c-open      <T> --mode forum  --rule-mode all=enforce <common> --out <R>/finalists/test/c-open
evaluate.sh decorum/versions/v000-base   <T> --mode single --rule-mode all=enforce <common> --out <R>/finalists/test/single
```

### 8.5 Setup check and integration (phase 2 `05` section 5, `07` Q-E5-5, Q-E5-7)

```
evaluate.sh <c-hand|c-star|c-open path> <D> --tasks <t1>,<t2>,<t3> --attempts 1 (+ common)            setup-check part (c)
evaluate.sh v000-base0 <dataset file> --backend local --tasks a,b --concurrency 2 --rule-mode all=enforce --allow-unlocked --dry-run                  Q-E5-5 (a), needs_m3
evaluate.sh v000-base <dataset file> --backend local --tasks a,b --concurrency 2 --rule-mode task.close=describe_only --allow-unlocked --dry-run      Q-E5-5 (b), needs_m4
evaluate.sh v000-base0 <dataset file> --backend prime --tasks a,b --concurrency 10 --rule-mode all=enforce --allow-unlocked --dry-run                 Q-E5-7, needs_m3
```
