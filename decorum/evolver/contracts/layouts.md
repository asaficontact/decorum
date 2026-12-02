# Layouts

Status: frozen in milestone MC = E0 (phase 1 WC.3, WC.5; phase 2 WE0.1). Changes only by the procedure in
`CHANGELOG.md`.

This file defines the on-disk formats both teams build on: the version folder and its rulebook schema, the
manifest, the content hashes, `kernel.lock`, the dataset file, how a task id resolves to its text and metadata,
the trial and job folders, and where a reward file may be. Command usage, flags, exit codes and the one-line
output of `hash` are in [`cli.md`](cli.md); this file is linked from there.

Sources: phase 1 `02-architecture.md` 1, 5 (V-1 to V-5), 6 (TR-6), 7.1 (B-4 to B-6); `03-rules-and-rulebook.md`
6 and 9; `05-implementation-plan.md` WC.3, WC.5, WC.6, W3.x; `07-evolver-interface.md` E-4a, E-5, E-6, E-7,
E-13, E-15b, E-16; phase 2 `02-architecture.md` 2, 5.13, 9.1; `04-proposer-and-evidence.md` 3, 4;
`05-evaluation-protocol.md` 2; `../parallel-work-plan.md` section 3 points 5 to 7.

Conventions: "MUST" is a requirement a test may check. Paths are POSIX. JSON files are UTF-8. A "hash" is 64
lowercase hexadecimal characters (SHA-256) unless a 12-character prefix is named. Extractable blocks: the
fenced blocks with info strings `json rulebook-schema`, `json hash-vectors`, `json kernel-lock-schema`,
`json dataset-schema` and `json job-config-schema` each hold exactly one JSON document; a test extracts them by
info string.

---

## 1. Version folder

### 1.1 Entries (V-1)

A version folder contains exactly these five entries, and no other:

| Entry | Kind | Hashed by `hash version` | Contract |
|---|---|---|---|
| `rulebook.yaml` | file | yes | Section 2 |
| `rules/` | folder | yes | 1.3 |
| `playbook/` | folder | yes | 1.4 |
| `team/` | folder | yes | 1.5 |
| `manifest.json` | file | no | Section 3; `manifest.schema.json` |

- Any other top-level entry, including a hidden one (a name starting with `.`, e.g. `.DS_Store`), is a
  configuration error: the kernel refuses to run the version (exit 2) and the gate fails (step 4). A missing
  entry is a configuration error too. (So the proposer writes `proposal.md`, `check_plan.json` and hook requests
  to its output folder, never into the version folder; E-2.)
- No entry anywhere in a version folder may be a symbolic link (section 4.2).
- The folder may live anywhere: under `decorum/versions/`, in the host's copy of a candidate, or in the
  Evolver's archive (`candidates/<cNNN>/version/`). The version's name is `manifest.json` `name`; the folder's
  base name normally equals it, but nothing refuses a version whose folder is named otherwise (the archive copy
  is named `version/`). Tools that look a version up by name (the parent lookup of `check.sh`, `new_version.sh`,
  the launcher's `VERSION=<name>`) look for a folder of that name.

### 1.2 Names (E-5)

| What | Pattern (whole string) | Notes |
|---|---|---|
| Version | `v[0-9]{3}-[a-z0-9-]+` | e.g. `v000-base`, `v001-example`, `v900-fixture` |
| Comparison rulebook | `c-[a-z0-9-]+` | `c-hand`, `c-star`, `c-open` (E-17) |
| Root | `v000-base` | The only version with `parent: null`. Every other version, comparison rulebooks included, has a parent |

The Evolver's archive ids (`c000`, `cNNN`) are not folder names and match neither pattern (`c000` has no `-`);
the Evolver's own records map each id to a version name. A name matching neither pattern is a usage error of
`new_version.sh` (exit 1).

### 1.3 `rules/`

- Holds only regular files directly inside it (no subfolders), each named `<key>.ts` or `<key>.test.ts`, where
  `<key>` is the rule key the file declares (R-9) and matches the key pattern of section 2.2.
- Every `<key>.ts` has its sibling `<key>.test.ts` (R-15) and every `<key>.test.ts` has its `<key>.ts`. Any
  other file is a static-check failure (gate step 4).
- The kernel loads `rules/*.ts` except `*.test.ts` (R-16). File contract (shape, imports, sandbox): phase 1
  `03-rules-and-rulebook.md` section 5; types: `decorum/kernel/src/api.ts`. Rule files import types by the
  relative path `../../../kernel/src/api.ts`, so a folder that is run or checked lies at
  `<tree>/decorum/versions/<name>/` beside `<tree>/decorum/kernel/` (E-5), or is run by a kernel that resolves
  types without that path (the kernel strips types and never follows the import).

### 1.4 `playbook/` (V-5)

- `playbook/manager.md` and `playbook/member.md`: strategy text included verbatim in the manager's and the
  members' system prompts. Both MUST exist (either may be empty).
- `playbook/examples/`: any files; not loaded into prompts in phase 1. May be absent or empty (git keeps no
  empty folder; an empty folder adds nothing to the hash, section 4.2).
- `playbook/lead.md` (added 2026-12-02, optional): the evolvable part of the lead agent's system prompt in
  `--mode lead` (cli.md 5); read verbatim in lead mode only and ignored by every other mode. A version that holds
  it is evolved by `decorum/evolver_prompt/`, never by the rules Evolver.
- Nothing else. Frozen in phase 1 (E-2): the gate compares `playbook/` with the parent's.

### 1.5 `team/` (V-5)

- One role card per file, `team/<name>.md`, Markdown with YAML front matter (`name`, `when_to_use`, `tools`:
  `inherit` | `no_edit`, `thread_types`); `<name>` equals the front matter's `name`. Contract: phase 1
  `04-tools-prompts-and-content.md` section 4 (C-5 to C-8). A card that fails to parse is a configuration error.
- Nothing else. Frozen in phase 1 (E-2).

### 1.6 Fixture version folders

Two version folders under `fixtures/` are fixtures of this contract, not versions that run:

| Folder | What it is | `hash version` |
|---|---|---|
| `fixtures/v000-base/` | A stub of the root version, so the gate's step 1 (parent lookup, `parent_sha256`), step 3 (frozen content: `limits`, `norms`, `playbook/`, `team/` equal to the parent's) and any other parent lookup can be tested on fixtures. Its `rulebook.yaml` is the base rulebook of P1 `03` section 9; `rules/` is `v900-fixture`'s without `task.verify`; `playbook/` and `team/` are byte-identical to `v900-fixture`'s; `parent` and `parent_sha256` are null. It is **not** the real `decorum/versions/v000-base/`, which phase 1 writes in M4 (its rule files, playbook and role cards will differ) | `9a83724cf3c3b4d36707aec8cb799de59dc753b748a5044356ac03f7d053054e` |
| `fixtures/v900-fixture/` | The fixture version every trial fixture ran: the stub's rulebook with `task.verify: test_run` added and three base values changed (its `manifest.json` `changes` lists them). Its `parent_sha256` is the stub's hash above | `bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539` |

A test that needs the parent of `v900-fixture` by name copies both folders side by side (1.1: lookup by folder
name). Both hashes are fixed: a change to either folder is a contract change.

---

## 2. Rulebook schema (`rulebook.yaml`)

### 2.1 Sections and keys (R-17; P1 `03` 6.1 and 9)

| Section | Required | Form | Notes |
|---|---|---|---|
| `name` | yes | non-empty string | The rulebook's name (`base-1` in `v000-base`) |
| `description` | no | string | |
| `limits` | yes | mapping with exactly `usd_per_trial` and `wall_clock_sec`, each a number > 0 or `null` | Kernel-enforced; the Evolver may not change it (R-23, E-2) |
| `forum` | yes | mapping, key → value | The forum-wide value of every forum-scoped key (R-18) |
| `thread_types` | yes | mapping, type name → mapping; 1 to 8 entries | R-20 |
| `norms` | yes | string (may be `""`) | Prompt-only text; frozen in phase 1 (E-2) |

No other top-level section (R-17). A thread type mapping holds `description` (required, non-empty string of at
most 300 characters, R-13), `auto_open` (required, bool), `auto_join` (required, bool) and any rule key whose
scope includes `thread_type`.

### 2.2 Keys and value forms (R-12)

- A key (under `forum` or a thread type) matches `[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*`, at most 64
  characters: e.g. `workspace`, `team.max_live`, `task.verify`. The same string names the rule file
  (`rules/<key>.ts`), so a key's last segment may not be `test` (`x.test.ts` is the test file of key `x`).
- Thread type names match `[a-z][a-z0-9_-]{0,23}` (R-20).
- A value is one of: a string (an enum value), a boolean, an integer, `null` (only for an `int` key declared
  `nullable`), or a mapping of field name (`[a-z][a-z0-9_]*`) to one of those four scalars (a rule whose `value`
  is `{ kind: "object", fields }`). No float, no list, no deeper nesting. Which form a key takes is declared by
  its rule or kernel option (section 2.4).
- "Characters" in every cap means Unicode code points of the parsed string.

### 2.3 Parsing

- The kernel parses `rulebook.yaml` as YAML 1.2 (core schema) into the data model above; the JSON Schema of
  2.5 applies to the parsed document.
- Python readers (the Evolver loop uses PyYAML, which implements YAML 1.1) MUST get the same data. To make that
  true for every valid file, `rulebook check` refuses (and the gate's step 6 fails on) a plain, unquoted scalar
  that YAML 1.1 and 1.2 read differently: `y`, `Y`, `yes`, `Yes`, `YES`, `n`, `N`, `no`, `No`, `NO`, `on`, `On`,
  `ON`, `off`, `Off`, `OFF`, base-60 numbers such as `1:30`, integers with a leading zero such as `010`, and
  numbers with `_` such as `1_000`. Such a value is written quoted, e.g.
  `task.verify: "off"`. `rulebook complete` quotes them in its output.
- Comments and key order carry no meaning; `rulebook complete` prints the canonical order (R-24).

### 2.4 Checks the schema does not express (done by `rulebook check`, R-17 to R-22)

The JSON Schema checks structure only. `main.ts rulebook check --version-dir <dir>` (gate step 6) also refuses,
naming the file and the key (R-17 to R-22):

1. A key under `forum` or a thread type that is not a registered rule key (a `rules/<key>.ts` of this version)
   or kernel option (`workspace`, `team.spawn`, `member.idle_turns`, `request.timeout_sec` under `forum`;
   `auto_open`, `auto_join` under a thread type) (R-17).
2. A value outside the key's declared `value` (enum values, `int` `min`/`max`/`nullable`, object fields)
   (R-17).
3. Completeness (R-18): a registered key with `forum` scope missing under `forum`; a thread type missing
   `description`, `auto_open`, `auto_join` or a key whose scope is `thread_type` only.
4. A `forum`-only key under a thread type (R-19, R-8).
5. More than one thread type with `auto_open: true` (R-21).
6. `team.min > team.max` when `team.max` is not null; `team.max_live < 1` (R-22).
7. The YAML 1.1 / 1.2 ambiguity of 2.3.

Caps checked elsewhere: each rule `describe` sentence is at most 200 characters, checked when the rule loads
(R-13, rule files, not the rulebook). `limits` and `norms` equal to the parent's: gate step 3 (E-2).

### 2.5 JSON Schema of the parsed rulebook

It accepts the base rulebook of P1 `03` section 9 (`fixtures/v000-base/rulebook.yaml`) and that rulebook with
`task.verify: test_run` added under `forum` (`fixtures/v900-fixture/rulebook.yaml`).

```json rulebook-schema
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:decorum:contracts:layouts:rulebook",
  "title": "rulebook.yaml, parsed (structure only)",
  "description": "Structure and caps of a version's rulebook.yaml after YAML 1.2 parsing (P1 03 sections 6.1, 6.2, 9). The registry checks of layouts.md section 2.4 come on top.",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "name",
    "limits",
    "forum",
    "thread_types",
    "norms"
  ],
  "properties": {
    "name": {
      "type": "string",
      "minLength": 1
    },
    "description": {
      "type": "string"
    },
    "limits": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "usd_per_trial",
        "wall_clock_sec"
      ],
      "properties": {
        "usd_per_trial": {
          "type": [
            "number",
            "null"
          ],
          "exclusiveMinimum": 0
        },
        "wall_clock_sec": {
          "type": [
            "number",
            "null"
          ],
          "exclusiveMinimum": 0
        }
      }
    },
    "forum": {
      "type": "object",
      "minProperties": 1,
      "propertyNames": {
        "$ref": "#/$defs/key"
      },
      "additionalProperties": {
        "$ref": "#/$defs/value"
      }
    },
    "thread_types": {
      "type": "object",
      "minProperties": 1,
      "maxProperties": 8,
      "propertyNames": {
        "pattern": "^[a-z][a-z0-9_-]{0,23}$"
      },
      "additionalProperties": {
        "$ref": "#/$defs/thread_type"
      }
    },
    "norms": {
      "type": "string"
    }
  },
  "$defs": {
    "key": {
      "type": "string",
      "pattern": "^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$",
      "maxLength": 64
    },
    "scalar": {
      "type": [
        "string",
        "boolean",
        "integer",
        "null"
      ]
    },
    "value": {
      "anyOf": [
        {
          "$ref": "#/$defs/scalar"
        },
        {
          "type": "object",
          "minProperties": 1,
          "propertyNames": {
            "pattern": "^[a-z][a-z0-9_]*$"
          },
          "additionalProperties": {
            "$ref": "#/$defs/scalar"
          }
        }
      ]
    },
    "thread_type": {
      "type": "object",
      "required": [
        "description",
        "auto_open",
        "auto_join"
      ],
      "properties": {
        "description": {
          "type": "string",
          "minLength": 1,
          "maxLength": 300
        },
        "auto_open": {
          "type": "boolean"
        },
        "auto_join": {
          "type": "boolean"
        }
      },
      "propertyNames": {
        "$ref": "#/$defs/key"
      },
      "additionalProperties": {
        "$ref": "#/$defs/value"
      }
    }
  }
}
```

---

## 3. `manifest.json`

Schema: [`manifest.schema.json`](manifest.schema.json) (draft 2020-12). Field semantics (V-2, E-4, E-5, E-16):

| Field | Meaning | Written by |
|---|---|---|
| `name` | The version name (1.2) | `new_version.sh` (the `<name>` argument) |
| `parent` | Parent version name; `null` only for `v000-base` | `new_version.sh` |
| `parent_sha256` | `hash version` of the parent folder at creation; `null` only for `v000-base`. Gate step 1 recomputes it | `new_version.sh` |
| `created_at` | ISO 8601 UTC, `Z` suffix | `new_version.sh` |
| `api_version` | The `API_VERSION` the version was written for; the kernel refuses an unsupported one (V-4) | `new_version.sh` copies it from the parent; the author changes it only for a new API |
| `kernel_sha256` | The locked kernel hash (`kernel.lock` `kernel_sha256`); the kernel warns when it differs from the running kernel (V-4); gate step 1 requires equality | `new_version.sh`; `lock_kernel.sh --relock-versions` |
| `summary` | What the version is, in a sentence or a few | The author (E-1) |
| `changes` | One entry per difference of `rulebook.yaml` or `rules/` from the parent (E-4): `{ component, key, what, why }`, `component` one of `rule`, `rulebook`, `thread_type`. `key`: the rule key (`rule`), the rule or option key whose value changed (`rulebook`; `what` names the section), or the thread type name (`thread_type`). `why` names the failure pattern addressed. Cleared by `new_version.sh` | The author |
| `scores` | Appended by `evaluate.sh` (E-16) only when `complete` is true, `tasks_requested` is null and `--no-manifest-write` is absent: `{ dataset, mode, rule_mode, rule_modes, attempts, pass_rates[], mean, cost_usd, results_path }`. `dataset` is `<slug>@<hash12>` (6.2); `rule_modes` a map; `pass_rates[i]` and `mean` as in `results.json` (null when nothing was scored); `results_path` the absolute path of the `results.json`. Cleared by `new_version.sh`; ignored by the kernel | `evaluate.sh` |

`manifest.json` is not hashed (V-3), so writing `scores` never changes a version's hash.

---

## 4. Content hashes (V-3)

Three commands, one algorithm. Output format, usage and exit codes: [`cli.md`](cli.md) section 4 (one line, 64
lowercase hex and a newline; exit 0; a missing path exits 2).

### 4.1 Which files

| Command | Base folder | Files hashed (relative path = path from the base folder) |
|---|---|---|
| `hash tree <path>`, `<path>` a folder | `<path>` | Every file under `<path>` |
| `hash tree <path>`, `<path>` a file | its parent | The file alone; its relative path is its base name |
| `hash version <dir>` | `<dir>` | Every file under the entries `rulebook.yaml`, `rules`, `playbook`, `team`. `manifest.json` and any other entry are not hashed |
| `hash kernel` | the `decorum/` folder of the tree `main.ts` lies in | Every file under the entries `kernel/src`, `kernel/package.json`, `kernel/package-lock.json`, `prompts` (so `kernel/test/` is not in the kernel hash) |

For `hash version` and `hash kernel` an entry that does not exist contributes nothing; the base folder itself
MUST exist and be a folder (else exit 2). For `hash tree` the path MUST exist (else exit 2). Relative paths of
`hash version` and `hash kernel` start with the entry name: `rules/task.close.ts`, `kernel/src/main.ts`,
`prompts/manager.md.j2`. Relative paths of `hash tree` on a folder do not include the folder's own name:
`hash tree decorum/kernel` hashes `src/main.ts`, `package.json`, ….

### 4.2 Walking the tree

- **`node_modules`**: any directory entry named exactly `node_modules` below the base folder (at any depth, file,
  folder or link) is skipped without being read. The base folder itself is never skipped.
- **Symbolic links**: a symbolic link anywhere in the walk (not skipped as `node_modules`), including the path
  argument itself, is an error: exit 2, reason on standard error. Links are never followed. (A version folder
  written by a proposer can therefore not make the gate read a file outside it.)
- **Other non-regular files** (sockets, devices, FIFOs): error, exit 2.
- **Empty folders** contribute nothing: a folder's files are hashed, folders themselves are not. Two trees that
  differ only by empty folders have the same hash, and the hash of a folder with no files is the SHA-256 of
  the empty stream, `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.
- **Hidden files** (names starting with `.`) are ordinary files and are hashed.
- Nothing is read from git, and nothing is written.

### 4.3 Relative paths and order

1. A file's relative path is the list of its path components from the base folder, joined with `/` (no leading
   `./`, no trailing `/`).
2. Each component is normalised to Unicode NFC. A file name that is not valid UTF-8 is an error (exit 2). Two
   files whose relative paths are equal after NFC normalisation are an error (exit 2).
3. Files are sorted by the UTF-8 bytes of their normalised relative path, bytewise ascending (so `a.md` sorts
   before `a/x.md`, because `.` is 0x2E and `/` is 0x2F; upper case sorts before lower case).

### 4.4 Content and the byte stream

1. A file's content is its bytes with every CR LF pair (`0x0D 0x0A`) replaced by LF (`0x0A`). A lone CR is
   kept. No other change: no decoding, no trimming, no BOM removal. This applies to every file, text or not.
2. For each file, in the order of 4.3, the stream receives: the UTF-8 bytes of the relative path, one `0x00`
   byte, the length of the normalised content as ASCII decimal digits (no sign, no leading zeros; `0` for an
   empty file), one `0x00` byte, the normalised content.
3. The hash is the SHA-256 of the concatenation of all frames, written as 64 lowercase hexadecimal characters.

Example: a folder holding only `b.txt` with bytes `line1\r\nline2\r\n` hashes the stream
`b.txt\0` `12\0` `line1\nline2\n`.

### 4.5 Reference implementation and parity

[`tests/reference_hash.py`](tests/reference_hash.py) (standard library only) implements 4.1 to 4.4:
`hash_tree(path)`, `hash_version(dir)`, `hash_kernel(decorum_root)`, and the command line
`python3 reference_hash.py tree|version|kernel <path>`, which prints one line as `cli.md` section 4 says (its
`kernel` takes the `decorum/` folder as argument; `main.ts hash kernel` finds it from its own path).
`python3 reference_hash.py selftest` rebuilds the vector trees of 4.6 and checks them. The kernel's TypeScript
`main.ts hash kernel | version | tree` MUST print exactly what the reference implementation prints for the same
files; a kernel test runs both on the vector trees of 4.6 and on `decorum/kernel` and `decorum/prompts`.
`kernel_sha256` (manifests, `summary.json`, the job's `config.json`, `results.json`, `kernel.lock`) is always
`hash kernel`; `version.sha256` / `version_sha256` / `parent_sha256` is always `hash version`; `kernel.lock`
`paths` values are `hash tree`.

### 4.6 Test vectors

Each tree is built in an empty folder: every key of `files` is a relative path written to disk as given (JSON
escapes decoded; the key `"cafe\u0301.txt"` is written in NFD on purpose), with its value encoded as UTF-8 as the file's
bytes; every entry of `empty_dirs` is created as an empty folder. `expected` gives, for a command and a path
inside a tree (`""` = the tree's own folder), the value the command prints. These values were computed with
`tests/reference_hash.py` and checked against a hand-built stream.

```json hash-vectors
{
  "trees": {
    "tree-a": {
      "files": {
        "a.md": "dot\n",
        "a/x.md": "hello\n",
        "b.txt": "line1\r\nline2\r\n",
        "cr.txt": "a\rb\r\n",
        "zero.txt": "",
        "cafe\u0301.txt": "x",
        "node_modules/pkg/index.js": "ignored\n",
        "a/node_modules/y.js": "ignored too\n"
      },
      "empty_dirs": [
        "empty",
        "a/empty-too"
      ]
    },
    "tree-b": {
      "files": {
        "rulebook.yaml": "name: t\r\nnorms: \"\"\r\n",
        "rules/task.verify.ts": "export default rule;\n",
        "rules/task.verify.test.ts": "// test\n",
        "playbook/manager.md": "Plan first.\n",
        "playbook/member.md": "Test your work.\n",
        "team/tester.md": "---\nname: tester\ntools: inherit\n---\nYou write and run tests.\n",
        "manifest.json": "{\"name\": \"v001-vector\"}\n",
        "notes.txt": "not hashed by hash version\n"
      },
      "empty_dirs": [
        "playbook/examples"
      ]
    },
    "tree-c": {
      "files": {
        "kernel/src/main.ts": "console.log(1);\n",
        "kernel/src/tools/shared.ts": "export {};\n",
        "kernel/package.json": "{\"name\": \"kernel\"}\n",
        "kernel/package-lock.json": "{}\n",
        "kernel/test/a.test.ts": "// not in hash kernel\n",
        "kernel/node_modules/x/index.js": "never hashed\n",
        "kernel/src/node_modules/y.js": "never hashed\n",
        "prompts/manager.md.j2": "You are the manager.\n",
        "evolver/check.sh": "#!/bin/sh\n"
      },
      "empty_dirs": []
    }
  },
  "expected": [
    {
      "command": "tree",
      "tree": "tree-a",
      "path": "",
      "sha256": "ea2272ca677104271a04ce3c63979eb7e3bac48069692014c1739a3a504ae507"
    },
    {
      "command": "tree",
      "tree": "tree-a",
      "path": "b.txt",
      "sha256": "ae76a3954af714e382ea8c77d2b53195c7ded751d0a543a597085fe2de858fd4"
    },
    {
      "command": "tree",
      "tree": "tree-a",
      "path": "a",
      "sha256": "7716e3c650d089038c7e4145f31bca47f1ce2aa6b378faa9ba2b86aa07b4de91"
    },
    {
      "command": "version",
      "tree": "tree-b",
      "path": "",
      "sha256": "cbbf8cedeab4ce2e26556733a0810ae5db08302c9232487cb2d50ba50a8e11c8"
    },
    {
      "command": "tree",
      "tree": "tree-b",
      "path": "",
      "sha256": "30ac6e8e58bdd6e96f7f338818d3f7aa6c913c8a2253ebfaea765de1107c8f08"
    },
    {
      "command": "kernel",
      "tree": "tree-c",
      "path": "",
      "sha256": "4603de010c2abf4305d5167abc8304884c64277c0569ace467ad8995589e8e9a"
    },
    {
      "command": "tree",
      "tree": "tree-c",
      "path": "kernel",
      "sha256": "b94d185cd2fc85e1e7f3bea202cca639fd63c81436d2f23d899b3964658620b6"
    },
    {
      "command": "tree",
      "tree": "tree-c",
      "path": "prompts",
      "sha256": "e500cfff736b42faefd68cbd80a1c411dfed2ce51ce37f95a231e6d2a080c599"
    },
    {
      "command": "tree",
      "tree": "tree-c",
      "path": "evolver/check.sh",
      "sha256": "bf2e82e008a50d7da9e1bd8f20b3f73b4c7ef7df2bcd00f47fd8ec0add7677fb"
    }
  ]
}
```

What they exercise: `tree-a` has CR LF and a lone CR, an empty file, an NFD file name, a `node_modules` folder
at the top and one nested, two empty folders, and the `a.md` / `a/x.md` order. `tree-b` is a version folder with
a `manifest.json` and an unknown entry (`notes.txt`), so `hash version` and `hash tree` differ on it. `tree-c` is
a `decorum/` folder, so `hash kernel` leaves out `kernel/test/` and `evolver/` while `hash tree kernel` includes
`kernel/test/`; `evolver/check.sh` shows `hash tree` of a single file.

### 4.7 Hashing files on disk, not in git

The hashes are taken from the files on disk, so a file that git ignores or does not track (an editor's backup,
`.DS_Store`) inside a hash-locked path changes the hash. The exported proposer workspace is built with
`git archive` (P2 `02` EA-47) and holds no such file. Therefore `lock_kernel.sh` MUST refuse to write a lock
while any of the seven hash-locked paths holds a file that is not tracked by git at the lock commit (untracked
or ignored, as `git status --porcelain --ignored -- <paths>` lists them, `node_modules/` excepted). A person
who sees step 2 fail on such a file deletes it.

---

## 5. `kernel.lock` (E-7)

- Location: `decorum/evolver/kernel.lock`. Fixture: `decorum/evolver/contracts/fixtures/kernel.lock`
  (constants of the freeze; a FORMAT fixture: its hashes are not the hash of any tree. A loop test that runs faux
  writes its stand-in lock in this format with `kernel_sha256` = `hash kernel` of its tree, `cli.md` section 6).
- Written only by `lock_kernel.sh` (a person, after a reviewed kernel change); read by `new_version.sh`
  (`kernel_sha256`), `check.sh` steps 1 and 2, `evaluate.sh` (kernel-hash check) and the Evolver's `init`.
- A JSON object with exactly these members, 2-space indented, trailing newline:

| Member | Value |
|---|---|
| `schema_version` | `1` |
| `api_version` | The kernel's `API_VERSION` (integer ≥ 1) |
| `kernel_sha256` | `hash kernel` at the lock commit |
| `commit` | The git commit the hashes were taken at: 40 lowercase hex |
| `locked_at` | ISO 8601 UTC with `Z`, e.g. `2026-12-02T12:00:00Z` |
| `paths` | An object with exactly the seven hash-locked paths as keys, each mapped to its `hash tree` value: `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`, `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh`, `decorum/evolver/generate.sh` |

The keys of `paths` are relative to the repository root (the folder holding `decorum/`); `hash tree` is run
on each. A lock taken before `generate.sh` exists cannot be written: all seven keys are required (when
`generate.sh` is dropped, the lock format changes by the contract procedure).

```json kernel-lock-schema
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:decorum:contracts:layouts:kernel-lock",
  "title": "decorum/evolver/kernel.lock",
  "type": "object",
  "additionalProperties": false,
  "required": ["schema_version", "api_version", "kernel_sha256", "commit", "locked_at", "paths"],
  "properties": {
    "schema_version": { "const": 1 },
    "api_version": { "type": "integer", "minimum": 1 },
    "kernel_sha256": { "$ref": "#/$defs/sha256" },
    "commit": { "type": "string", "pattern": "^[0-9a-f]{40}$" },
    "locked_at": {
      "type": "string",
      "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?Z$"
    },
    "paths": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "decorum/kernel",
        "decorum/prompts",
        "decorum/evolver/contracts",
        "decorum/evolver/check.sh",
        "decorum/evolver/new_version.sh",
        "decorum/evolver/lock_kernel.sh",
        "decorum/evolver/generate.sh"
      ],
      "properties": {
        "decorum/kernel": { "$ref": "#/$defs/sha256" },
        "decorum/prompts": { "$ref": "#/$defs/sha256" },
        "decorum/evolver/contracts": { "$ref": "#/$defs/sha256" },
        "decorum/evolver/check.sh": { "$ref": "#/$defs/sha256" },
        "decorum/evolver/new_version.sh": { "$ref": "#/$defs/sha256" },
        "decorum/evolver/lock_kernel.sh": { "$ref": "#/$defs/sha256" },
        "decorum/evolver/generate.sh": { "$ref": "#/$defs/sha256" }
      }
    }
  },
  "$defs": {
    "sha256": { "type": "string", "pattern": "^[0-9a-f]{64}$" }
  }
}
```

---

## 6. Dataset file (WC.5, E-15b)

The file `base_forum/scripts/datasets.py save` writes (6.4): `base_forum/tasks/datasets/<slug>.json` for shared
datasets (the default folder), `decorum/evolver/splits/<slug>.json` for the Evolver's splits (git-ignored;
E-15b; written with `--dir decorum/evolver/splits`). `evaluate.sh <dataset>` takes the path of such a file
(cli.md).

### 6.1 Fields

Today's fields are kept with their meaning; three are added (`schema_version`, `hash`, `task_meta`).

| Field | Form | Meaning |
|---|---|---|
| `schema_version` | `1` | Added. Absent in files written before MC (6.4) |
| `name` | string, 1 to 60 characters, single spaces | The human name (`datasets.py` `_check_name`) |
| `benchmark` | `swebenchpro` or `deepswe` | Selects the task root of section 7 |
| `description` | string, at most 500 characters | |
| `how` | string, at most 500 characters | How the list was made |
| `created_at` | ISO 8601 UTC, seconds; `Z` or `+00:00` | Today's writer emits `+00:00` |
| `tasks` | non-empty list of unique task ids, at most 2000, **in order** | The order is part of the dataset and of its hash |
| `hash` | 12 lowercase hex | Added. The content hash (6.2) |
| `task_meta` | object: task id → `{ repo, language, patch_lines }` | Added. Exactly one entry per id of `tasks`, no other key (6.3) |

A task id matches `[A-Za-z0-9][A-Za-z0-9._-]*` (at most 255 characters), so it is a safe folder name. The
file's **slug** is its stem (base name without `.json`); it matches `[a-z0-9][a-z0-9-]{0,47}` and is what
`datasets.py` derives from `name` (`slugify(name)`): e.g. name `Ansible smoke` → slug `ansible-smoke`, name
`Collaborator's 10` → slug `collaborators-10`. `name` is the human name (it may hold spaces and capitals); a ref
and a file path use the slug, never `name`.

### 6.2 Content hash and the dataset ref

- `hash` = `content_hash(benchmark, tasks)` of `datasets.py`, unchanged from today: the first 12 hex
  characters of SHA-256 over the UTF-8 bytes of `benchmark` and the task ids, in order, joined with `\n` (no
  trailing newline):
  `sha256("\n".join([benchmark, *tasks]).encode())[:12]`.
- It covers `benchmark` and the ordered ids only: not `name`, `description`, `how`, `created_at` or
  `task_meta`. The stored field holds those 12 characters (the full 64 are never stored).
- Every reader recomputes it and refuses a file whose stored `hash` differs (exit 2 for a command).
- The **dataset ref** is `<slug>@<hash>`: the file's slug (6.1), `@`, and its stored 12-character `hash`, e.g.
  `fixture-2@1a28e53ed940`. `results.json` `dataset`, the manifest `scores[].dataset`, the job `config.json`
  `decorum.dataset` (9.3) and the launcher's kwarg `dataset=` hold the ref. `splits.lock.json` (P2 `02` section
  5.13) does not store the ref string: each `splits.<split>` entry records `{ name, hash, tasks }` with the
  split file's slug in `name`, its 12-character `hash` in `hash` and the task count in `tasks`; a reader forms the
  ref as `<name>@<hash>` of that entry. Two refs are equal exactly when the same benchmark tasks were listed in
  the same order.

### 6.3 `task_meta`: repository, language, reference-patch size

| Member | Form | Meaning |
|---|---|---|
| `repo` | string `owner/name` | The task's source repository, e.g. `NodeBB/NodeBB` (the catalog's `repo`) |
| `language` | lowercase string, `[a-z][a-z0-9+#-]*` | The repository's language as the benchmark labels it (the catalog's `language`: `go`, `python`, `js`, `ts` in SWE-bench Pro) |
| `patch_lines` | integer ≥ 0 | Size of the reference (gold) patch: **changed lines = added + removed**. Counted over the reference patch file's lines (split on LF, CR LF treated as LF) as the lines whose first character is `+` or `-`, excluding lines that start with `+++` or `---` (file headers). Context lines, hunk headers and `\ No newline` lines do not count |

Where `datasets.py save` takes them from (the writer; readers never recompute them):

- `repo`, `language`: the benchmark's catalog `base_forum/tasks/catalog/<benchmark>.json` (entry with
  `id` = task id). A task the catalog lacks is refused.
- `patch_lines`: counted as above from the task folder's reference patch (section 7): `solution/gold_patch.diff`
  for `swebenchpro`, `solution/solution.patch` for `deepswe`. For SWE-bench Pro this equals the catalog's
  `patch_lines` for all 642 tasks (checked at the freeze).

### 6.4 Writers, readers and files from before MC

The `datasets.py` command line for writing dataset files is frozen here (B-5: P1 changes requested by the
Evolver team). Two forms:

```
python3 base_forum/scripts/datasets.py save --name <name> [--benchmark swebenchpro|deepswe]
    (--tasks <task id>... | --tasks-file <file> | --from-job <job folder>) [--description <text>] [--dir <folder>]
python3 base_forum/scripts/datasets.py upgrade <dataset file>...
```

- **`save`** keeps today's arguments exactly (`--name` required; `--benchmark`, required unless `--from-job`
  supplies it; exactly one of `--tasks`, `--tasks-file`, `--from-job`; `--description`, default empty) and adds
  one: **`--dir <folder>`**, the folder the file is written into, default `base_forum/tasks/datasets`. The
  file is `<folder>/<slugify(name)>.json`; the name-uniqueness check and the refusal to overwrite apply within
  that folder. It writes all nine fields of 6.1 (`task_meta` as 6.3 says). It never changes a saved file's
  `tasks`. Exit 0 when the file was written; 2 on any refusal (unknown task, duplicate name, file exists, no
  catalog entry or reference patch for a task, I/O error), with the reason on standard error; argparse usage
  errors exit 2 as today.
- **`upgrade <dataset file>...`** takes one or more paths of dataset files and rewrites each old-form file in
  place, adding `schema_version: 1`, `hash` (6.2) and `task_meta` (6.3) and changing no other field. The ref
  does not change (the hash covers neither of the added fields). A file already in the new form is checked
  (6.2 hash, `task_meta` ids) and left byte-for-byte unchanged. Exit 0 when every file named is in the new form
  afterwards; 2 if any file is missing, does not parse, or cannot be upgraded (a task the catalog or the task
  root lacks), with the reason on standard error. This is the one permitted rewrite of a saved file.
- **Who and when.** Phase 1 implements both in M3 (work item W3.9, test Q-M3-9). Before tag `phase1-m3` it
  (a) saves the whole-benchmark file of section 7, name `SWEBench Pro V2 all`, slug `swebench-pro-v2-all`
  (`base_forum/tasks/datasets/swebench-pro-v2-all.json`, benchmark `swebenchpro`, the 642 task ids of
  `base_forum/tasks/catalog/swebenchpro.json` in the catalog's order), and (b) runs `upgrade` on every file in
  `base_forum/tasks/datasets/` (`ansible-smoke.json` included), so every committed dataset file is in the new
  form at `phase1-m3`.
- **Readers.** The launcher reads `benchmark` and `tasks` and accepts both forms. Every Evolver reader
  (`evaluate.sh`, `make_splits.py`, `digest.py`, `leak.py`) requires `schema_version: 1` and keeps refusing an
  old-form file (exit 2 for a command), also after `phase1-m3`; it never upgrades a file itself. Before
  `phase1-m3` the Evolver's tests use the loop's own fixture dataset files, which are in the new form.
- The job's `dataset.json` (section 9.2) is a copy of the dataset object plus `slug`; it is not a dataset file.

### 6.5 JSON Schema

The schema cannot say that `task_meta` has exactly the ids of `tasks` or that `hash` is right; readers check
both (6.2, 6.3).

```json dataset-schema
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:decorum:contracts:layouts:dataset",
  "title": "Dataset file (datasets.py save), schema_version 1",
  "type": "object",
  "additionalProperties": false,
  "required": ["schema_version", "name", "benchmark", "description", "how", "created_at", "tasks", "hash", "task_meta"],
  "properties": {
    "schema_version": { "const": 1 },
    "name": { "type": "string", "minLength": 1, "maxLength": 60, "pattern": "^\\S+( \\S+)*$" },
    "benchmark": { "enum": ["swebenchpro", "deepswe"] },
    "description": { "type": "string", "maxLength": 500 },
    "how": { "type": "string", "maxLength": 500 },
    "created_at": {
      "type": "string",
      "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|\\+00:00)$"
    },
    "tasks": {
      "type": "array",
      "minItems": 1,
      "maxItems": 2000,
      "uniqueItems": true,
      "items": { "$ref": "#/$defs/task_id" }
    },
    "hash": { "type": "string", "pattern": "^[0-9a-f]{12}$" },
    "task_meta": {
      "type": "object",
      "minProperties": 1,
      "propertyNames": { "$ref": "#/$defs/task_id" },
      "additionalProperties": { "$ref": "#/$defs/task_meta" }
    }
  },
  "$defs": {
    "task_id": { "type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$" },
    "task_meta": {
      "type": "object",
      "additionalProperties": false,
      "required": ["repo", "language", "patch_lines"],
      "properties": {
        "repo": { "type": "string", "pattern": "^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$" },
        "language": { "type": "string", "pattern": "^[a-z][a-z0-9+#-]*$" },
        "patch_lines": { "type": "integer", "minimum": 0 }
      }
    }
  }
}
```

---

## 7. Task id → instruction text and metadata (PWP section 3 point 5)

This is the one definition. The Evolver's `task.md` (EP-13), its leak scan and its split script (XP-5) use it
and nothing else.

- **Metadata** (repository, language, reference-patch size) of a task id comes only from the dataset file the
  id was read from: `task_meta[<id>]` (6.3). The split script, which picks tasks before any split exists, reads
  the candidates' metadata from the dataset file that lists the whole benchmark,
  `base_forum/tasks/datasets/swebench-pro-v2-all.json` (name `SWEBench Pro V2 all`, saved by phase 1 before
  `phase1-m3`, 6.4), not from the catalog directly.
- **Instruction text**: the task folder is `<task root>/<task id>/`, where the task root depends on the
  dataset's `benchmark` and the launcher's existing variables (today's `run_baseline.sh` and `run_prime.py`):

  | `benchmark` | Task root | Default of the variable |
  |---|---|---|
  | `swebenchpro` | `$SWEPRO_DIR/v2/tasks` | `SWEPRO_DIR` = `base_forum/.swebench-pro` of the checkout |
  | `deepswe` | `$DEEPSWE_DIR/tasks` | `DEEPSWE_DIR` = `base_forum/.deep-swe` of the checkout |

  The text is the file `instruction.md` in the task folder, read as UTF-8, with exactly one transformation, the
  one Pier applies before handing it to the agent (`strip_canary`, Pier 0.3.1): leading lines that, stripped
  of surrounding whitespace, match `^(<!--.*canary.*-->|#.*canary.*)$` (case-insensitive) are removed, then
  the blank lines that follow them. No other change (no trimming, no line-ending change). No task folder of the
  current SWE-bench Pro V2 or DeepSWE checkout has such a line, so today the text is the file's content. This is
  the text the manager receives (the adapter writes it to the kernel's `--instruction-file`).
- **Override for fixtures and tests**: set `SWEPRO_DIR` (or `DEEPSWE_DIR`) to another folder; tests point
  `SWEPRO_DIR` at a folder laid out the same way (`v2/tasks/<id>/instruction.md`). There is no other override.
- A missing task folder or `instruction.md` is an error for every reader (exit 2 for a command); a missing
  `task_meta` entry likewise.
- The task folder is the benchmark's Harbor task (`task.toml`, `instruction.md`, `environment/`, `solution/`,
  `tests/`). Only `instruction.md` is task text. `solution/` and `tests/` are grading material: the Evolver
  never copies them into evidence, and of the task folder `datasets.py` reads only the reference patch (for
  `patch_lines`).

---

## 8. Trial folder (WC.5, TR-6, E-13)

### 8.1 Where, name, task id

- A trial folder is a direct subfolder of a job folder (section 9) that holds a `config.json` with a string at
  `task.path`. One trial folder per attempt of a task in that job; a job launched by `evaluate.sh` runs one
  attempt, so it holds one trial folder per task (an earlier try that `retry_failed.py` replaced is moved to
  `<job>/.attempts/`, which is not a trial folder), except a task that the job's stop file kept from starting,
  which has none (`cli.md` 7.5).
- Its name is `<prefix of the task id>__<random suffix>`: today the first 32 characters and 7 random characters
  (Pier, local) or the first 55 characters and 8 hex (Prime). Readers MUST NOT parse the name.
- The task id of a trial is the base name of `config.json` `task.path`.

### 8.2 `agent/decorum/` (frozen)

Written by the kernel (through the adapter) into `<trial>/agent/decorum/`; the Prime coordinator syncs the same
tree. The kernel writes no trace file with an extension other than `.json`, `.jsonl`, `.txt`, `.log` (B-4).
After a failure outside the kernel (8.5) the folder, and `agent/` itself, may be missing altogether; a reader
treats a missing folder as a folder with none of the entries below.

| Path under `agent/decorum/` | Status | Content |
|---|---|---|
| `summary.json` | Guaranteed when the kernel ended normally (any mode). Missing or unparseable → `infra_invalid`, `no_summary` (E-16) | Trace schema 2 for forum mode (TR-5; `decorum/kernel/test/trace.schema.json`); schema 1 plus the validity fields for `single`, `vote`, `peer-review` (TR-7) |
| `forum.jsonl` | Guaranteed in forum mode when `summary.json` is | One event per line; first line `trial_started` with `schema: 2` (TR-1) |
| `sessions/<agent>/` | Guaranteed in forum mode, one folder per agent that had a session | `<agent>` is `manager` or a member name (`[a-z][a-z0-9-]{0,23}`). Each folder holds **exactly one** `.jsonl` file (the pi session); its file name is not part of the contract. Zero or several `.jsonl` files is a contract breach (EP-15) |
| `stdout.txt` | Written by the adapter whenever it started the kernel; no reader requires it | The kernel's standard output and error (the adapter's `tee`) |
| `kernel_exit.json` | Written by the adapter whenever the kernel process exited (new from `phase1-m3`, W3.3; see 8.5). Read only by the rules of 8.5 | `{ "exit_code": <integer> }` |
| `runtime.log` | Optional | Kernel diagnostics |

Nothing else under `agent/decorum/` is part of the contract.

### 8.3 Other entries of a trial folder

| Path (relative to the trial folder) | Status | Content |
|---|---|---|
| `config.json` | Guaranteed | The trial's launch record: Pier's trial config (local) or `{ task: { path }, agent, backend: "prime" }` (Prime). `task.path` names the task folder (local: the Pier copy under `$SWEPRO_DIR/pier-tasks/`; Prime: the job's snapshot `<job>/.tasks/<id>`) |
| `result.json` | Present once the backend finished the trial | Pier's trial result (local) or the Prime coordinator's (same field names where they overlap): `task_name`, `started_at`, `finished_at`, `exception_info` (null or `{ exception_type, exception_message, … }`), `verifier_result` (null or `{ "rewards": { "reward": <number> } }`), and locally `agent_result` (`cost_usd`, tokens) |
| `verifier/` | Present when the verifier ran | Verifier output (`reward.txt`, `output.json`, test logs) and possibly `reward.json` (9.4). Never copied by the Evolver (EP-14) |
| `regrade/` | Optional | Written by a person's regrade (`scripts/regrade.sh`, recovery tools): `reward.json` (9.4) and provenance files |
| anything else | Backend-specific, not part of the contract | e.g. `agent/trajectory.json` (ATIF), `agent/setup/`, `artifacts/`, `trial.log` (local); `prime.json`, `model.patch`, `setup/` (Prime) |

### 8.4 `trial_dir`

`trial_dir` in `results.json` is the absolute path of `<trial folder>/agent/decorum`, the folder that holds (or
should hold) `summary.json`. The trial folder is `trial_dir/../..`; the reward places of 9.4 are relative to it.
(Fixture results files write it relative to the folder that holds the results file.)

### 8.5 The launcher's trial record (read by the collector, `cli.md` 5.7)

The trial record is `result.json` and `agent/decorum/kernel_exit.json` of the trial folder.

- `kernel_exit.json` is written by the adapter's command wrapper inside the trial's sandbox, into the same
  `agent/decorum/` folder, as soon as the kernel process exits, with its exit code (the wrapper runs the kernel
  under `pipefail` so the code survives the `tee`); the Prime runner uses the same command, so it gets the
  same file (synced like every `.json`). One member, `exit_code`, an integer. An agent timeout that kills the
  container before the wrapper writes it leaves no file.
- **"The kernel exited 2"** (`config_error`): `kernel_exit.json` exists and its `exit_code` is 2.
- **"A failure outside the kernel"** (`sandbox`): `kernel_exit.json` does not exist, `summary.json` does not
  exist, and either `result.json` has a non-null `exception_info` or the job has ended without a `result.json`
  in the trial folder. (The kernel never started or the container died under it.) Such a trial folder is
  guaranteed to hold only `config.json` (and `result.json` in the first case); everything else of 8.2 and 8.3
  may be missing: `agent/` (or `agent/decorum/`, or any of its entries: `forum.jsonl`, `sessions/`,
  `stdout.txt`, `runtime.log`), `verifier/` and any reward place of 9.4. Whatever of these exists is not read
  for the classification, which is `infra_invalid`, `infra_reason: sandbox` (cli.md 5.7 order 2) whether or
  not a reward place holds a reward. Fixture: `fixtures/trial-no-summary/` (8.6).
- **Cost fallback** when no `summary.json` reports one: `result.json` `agent_result.cost_usd` (a number), else
  none.

### 8.6 Trial fixtures

Whole trial folders under `fixtures/`. Each stands for a trial folder of the same stand-in Prime job
`fixture-2-20261202T100000Z` (its job `config.json` is `fixtures/job-config.json`, 9.3; `fixtures/` itself is not
a job folder); mode `forum`, version `v900-fixture`:

| Folder | Task | What it holds | Collector result (cli.md 5.7) |
|---|---|---|---|
| `trial-decisions/` | TASK_A (`instance_fixture__alpha-1111…-v0000…`) | A complete trial: `summary.json`, `forum.jsonl`, three sessions, `kernel_exit.json` (0), reward 1 in `verifier/reward.json` and `result.json` | `valid`, `outcome: passed`, `grade_source: verifier` |
| `trial-failed/` | TASK_A | Byte-identical to `trial-decisions/` except the grade: `verifier/reward.json` reward 0 (`f2p_passed` 1 of `f2p_total` 3) and `result.json` `verifier_result.rewards.reward` 0 | `valid`, `outcome: failed`, `grade_source: verifier` |
| `trial-rule-error/` | TASK_B (`instance_fixture__beta-2222…-v0000…`) | A complete trial whose `task.verify` handler threw once (`rule_errors: 1`); reward 0 | `rule_invalid`, `outcome: invalid` |
| `trial-no-summary/` | TASK_B | A failure outside the kernel: only `config.json` and `result.json` (`verifier_result: null`, non-null `exception_info` in the Prime coordinator's shape `{ exception_type, exception_message }`); no `agent/`, no `verifier/` | `infra_invalid`, `infra_reason: sandbox`, `outcome: infra_error`, no reward |

---

## 9. Job folder

### 9.1 Location

`$JOBS_DIR/$JOB_NAME`, chosen and announced as `cli.md` section 7.2 (`job folder`) says; `evaluate.sh` uses
`<out>/jobs/attempt-<k>…`. This section defines what is inside.

### 9.2 Entries

| Entry | Backend | Status | Content |
|---|---|---|---|
| `config.json` | both | Guaranteed | The job's launch record (9.3) |
| `<trial folder>/` | both | One per task (per attempt); none for a task the stop file kept from starting | Section 8 |
| `STOP` | local (Prime: from when Prime support lands) | Optional | The stop file of `cli.md` 7.5: created by the caller (`evaluate.sh`) to stop the launcher starting trials; its content is not read |
| `result.json` | both | Present | Job-level progress and totals (Pier's job result; Prime's `{ started_at, finished_at, n_total_trials, stats }`). Not used for grading |
| `dataset.json` | Prime (today); local optional | Optional. Readers use `decorum.dataset` (9.3) | The dataset object (section 6) plus `slug`; its ref is `<slug>@<hash>` |
| `.runtime/` | Prime | Guaranteed | B-4 snapshot: `.runtime/kernel/` (`src/`, `package.json`, `package-lock.json`), `.runtime/prompts/`, `.runtime/version/` (the version folder). Before M3: today's `src/`, package files and `rulebook.yaml` |
| `.tasks/<task id>/` | Prime | Guaranteed | Snapshot of each task folder |
| `.attempts/` | both | Optional | Earlier tries moved aside by `retry_failed.py`, with `attempts.jsonl` |
| `coordinator.json`, `coordinator.lock`, `image-*`, `monitoring-*`, `.verifier-recovery-*` | Prime | Optional | Coordinator state |
| `job.log`, `lock.json` | local | Optional | Pier's |

Readers MUST ignore every entry they do not know. A trial folder is recognised only as in 8.1 (a direct
subfolder, not starting with `.`, holding `config.json` with `task.path`).

### 9.3 The job's `config.json` (B-6)

Local jobs: Pier writes `config.json` (its job config: `job_name`, `n_attempts`, `n_concurrent_trials`,
`agents[0]` with `model_name` and the adapter `kwargs`, `datasets[0]` with `path` and `task_names`, …). Prime
jobs: `run_prime.py` writes it (`backend: "prime"`, `job_name`, `agents`, `datasets`, `runtime_sha256` and, from
M3, `kernel_sha256` and `version_sha256` beside it, B-4). In both, from M3 (W3.8), the launcher adds one
top-level member **`decorum`**, the record B-6 asks for, in the same shape for both backends:

| Member of `decorum` | Form | Meaning |
|---|---|---|
| `schema_version` | `1` | |
| `version` | string | The version name (`manifest.json` `name`) |
| `version_dir` | string | Absolute path of the version folder launched |
| `version_sha256` | hash | `hash version` of that folder |
| `kernel_sha256` | hash | `hash kernel` of the kernel launched |
| `mode` | `forum`, `single`, `vote`, `peer-review` | |
| `rule_mode` | `enforce`, `describe_only`, `per_rule` | As in `summary.json` and `results.json` |
| `rule_modes` | object, rule key → `describe_only` | Always a map; `{}` under `enforce` |
| `overrides` | object, `<section>.<key>` → value as given | Every `--set` override the trials receive, launcher aliases included (`MIN_WORKERS` → `forum.team.min`, `BUDGET_USD` → `limits.usd_per_trial`, …); `{}` when none |
| `dataset` | string or null | The dataset ref `<slug>@<hash>`; null without `DATASET` |
| `tasks` | list of task ids | The tasks launched, in order |
| `backend` | `local`, `prime`, or `faux` (the faux job folder of `cli.md` section 6) | |
| `concurrency` | integer ≥ 1 | Task concurrency |
| `models` | `{ "manager": <model id>, "member": <model id or null> }` | `member` null only in `single` mode |
| `thinking` | `{ "manager": <level>, "member": <level or null> }` | |
| `host_arch` | string | The launching host's architecture (`uname -m`) |
| `pi_version` | string | Version of the pi package in `kernel/package-lock.json` |
| `task_images` | object, task id → image reference with digest, or null | null where the digest is unknown when the job starts (local images built later) |
| `created_at` | ISO 8601 UTC, `Z` | When the job was created |

- Prime: `decorum.kernel_sha256` and `decorum.version_sha256` equal the top-level members of B-4.
- Local: Pier creates `config.json`; the launcher adds `decorum` to it before Pier starts the first trial or,
  if that cannot be ordered, before it exits; Pier ignores unknown top-level members when it re-reads the file
  on resume. Readers that need `decorum` before the job ends take the values they launched with.
- A job whose `config.json` has no `decorum` and whose `agents[0].kwargs` has `rulebook` and no `version` is a
  pre-phase-1 job (B-7).
- `task_images` has one key per id of `tasks`. `models.member` and `thinking.member` are null exactly in
  `single` mode. The schema below cannot express these two rules or the equalities above; readers check them.

JSON Schema of a job `config.json` from M3. Only `decorum` is frozen: the top level is the backend's own config
and stays open (readers ignore members they do not know). Fixture: `fixtures/job-config.json`, the Prime job
`fixture-2-20261202T100000Z` the trial fixtures of 8.6 belong to (version `v900-fixture`, `rule_mode: enforce`,
`rule_modes: {}`, the fixture models and thinking levels).

```json job-config-schema
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:decorum:contracts:layouts:job-config",
  "title": "Job config.json (from M3): the decorum member (B-6)",
  "description": "The top level is the backend's own job config (Pier's or run_prime.py's) and stays open; only the decorum member is frozen (layouts.md section 9.3).",
  "type": "object",
  "required": ["decorum"],
  "properties": {
    "decorum": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "schema_version", "version", "version_dir", "version_sha256", "kernel_sha256", "mode", "rule_mode",
        "rule_modes", "overrides", "dataset", "tasks", "backend", "concurrency", "models", "thinking",
        "host_arch", "pi_version", "task_images", "created_at"
      ],
      "properties": {
        "schema_version": { "const": 1 },
        "version": { "type": "string", "pattern": "^(v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+)$" },
        "version_dir": { "type": "string", "pattern": "^/" },
        "version_sha256": { "$ref": "#/$defs/sha256" },
        "kernel_sha256": { "$ref": "#/$defs/sha256" },
        "mode": { "enum": ["forum", "single", "vote", "peer-review", "lead"] },
        "rule_mode": { "enum": ["enforce", "describe_only", "per_rule"] },
        "rule_modes": {
          "type": "object",
          "propertyNames": { "$ref": "#/$defs/key" },
          "additionalProperties": { "const": "describe_only" }
        },
        "overrides": {
          "type": "object",
          "propertyNames": { "type": "string", "pattern": "^[a-z][a-z0-9_]*\\.[a-z][a-z0-9_.-]*$" },
          "additionalProperties": { "type": ["string", "number", "boolean", "null"] }
        },
        "dataset": {
          "anyOf": [
            { "type": "string", "pattern": "^[a-z0-9][a-z0-9-]{0,47}@[0-9a-f]{12}$" },
            { "type": "null" }
          ]
        },
        "tasks": {
          "type": "array",
          "minItems": 1,
          "uniqueItems": true,
          "items": { "$ref": "#/$defs/task_id" }
        },
        "backend": { "enum": ["local", "prime", "faux"] },
        "concurrency": { "type": "integer", "minimum": 1 },
        "models": {
          "type": "object",
          "additionalProperties": false,
          "required": ["manager", "member"],
          "properties": {
            "manager": { "type": "string", "minLength": 1 },
            "member": { "anyOf": [{ "type": "string", "minLength": 1 }, { "type": "null" }] }
          }
        },
        "thinking": {
          "type": "object",
          "additionalProperties": false,
          "required": ["manager", "member"],
          "properties": {
            "manager": { "enum": ["off", "minimal", "low", "medium", "high", "xhigh", "max"] },
            "member": { "anyOf": [{ "enum": ["off", "minimal", "low", "medium", "high", "xhigh", "max"] }, { "type": "null" }] }
          }
        },
        "host_arch": { "type": "string", "minLength": 1 },
        "pi_version": { "type": "string", "minLength": 1 },
        "task_images": {
          "type": "object",
          "propertyNames": { "$ref": "#/$defs/task_id" },
          "additionalProperties": {
            "anyOf": [
              { "type": "string", "pattern": "^[^@\\s]+@sha256:[0-9a-f]{64}$" },
              { "type": "null" }
            ]
          }
        },
        "created_at": {
          "type": "string",
          "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?Z$"
        }
      }
    }
  },
  "$defs": {
    "sha256": { "type": "string", "pattern": "^[0-9a-f]{64}$" },
    "key": { "type": "string", "pattern": "^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$", "maxLength": 64 },
    "task_id": { "type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$" }
  }
}
```

### 9.4 Reward places (E-16)

Relative to the trial folder, in this order; the first place that holds a reward gives it:

| Order | Place | Shape | The reward |
|---|---|---|---|
| 1 | `regrade/reward.json` | JSON object `{ "reward": <number>, … }`; other members optional (`graded_by`, `f2p_total`, `f2p_passed`, `p2p_total`, `p2p_passed`, `classification`, `provenance`, …) | `reward` |
| 2 | `verifier/reward.json` | JSON object `{ "reward": <number>, … }`; today written by the Prime runner (`graded_by: "prime"` and the f2p/p2p counts) | `reward` |
| 3 | `result.json` (Pier's result, or the Prime coordinator's) | `{ …, "verifier_result": null \| { "rewards": { "reward": <number>, … } } }` | `verifier_result.rewards.reward` |

- A place "holds a reward" when the file exists, parses as a JSON object, and the value at the path above is a
  number (JSON `true`/`false` are not numbers). Otherwise the next place is tried; a file that exists without a
  reward does not stop the search.
- The reward is 1 for a value equal to 1 and 0 for a value equal to 0. Any other number (e.g. `0.5`, `2`,
  `-1`) means that place holds no reward: the collector logs the bad value with the trial and the place in
  `evaluate.log`, and the search moves on to the next place. If no place yields a reward, the trial gets no
  reward (`reward` and `grade_source` null) and, when its summary is valid, it is `infra_invalid` with
  `infra_reason: no_grade` (cli.md 5.7 order 6).
- `grade_source` in `results.json`: `regrade`, `verifier`, `pier` for places 1, 2, 3.
- `verifier/reward.txt` is not a reward place.

---

## 10. What the proposer and the evidence reader may read (PWP section 3 point 7)

Defined elsewhere, not here: the proposer workspace is phase 2 `02-architecture.md` section 9.1 (its tree and
EA-47); phase 1 `07-evolver-interface.md` E-4a lists the same set and must equal it. The evidence the proposer
reads (`evidence/candidates/<cNNN>/…`) is phase 2 `04-proposer-and-evidence.md` section 3; `digest.py` builds it
from the trial folders of section 8 by a fixed allow-list (`summary.json`, `forum.jsonl`, the one `.jsonl` of
each `sessions/<agent>/`, and `task.md` from section 7) and never copies `verifier/`, `regrade/`, `result.json`,
`config.json` or a task's `solution/` or `tests/`.
