# Splits for signature 1 — ON HOLD (not frozen)

Status 2026-12-01: **the splits are not frozen.** The owner put the experiment on hold (design to be finalised
later), so the XP-3 oracle checks stopped part way. This note records the draw state, what is verified and how
to resume. When the splits are finally built, replace this note with the values signature 1 records
(preregistration-template A2: revision, seed, `script_commit`, three refs, `splits_sha256`; A3: kernel lock).

## Fixed inputs (decided, keep them)

| Input | Value |
|---|---|
| Benchmark file | `base_forum/tasks/datasets/swebench-pro-v2-all.json` (642 tasks, ref `swebench-pro-v2-all@8d70f3cb6704`) |
| `--dataset-revision` | `scaleapi/SWE-bench_Pro-os v2/tasks @ 66f92766bba642462d4bbe5479e83f91f9211862 (v2.0.0)` |
| Seed string (`--seed`) | `decorum-splits-2026-12-01` (05 XP-4 and the template fix none; owner accepted this one) |
| Development sets excluded from VALIDATION and TEST (O-1) | `swe-pro-hard-mix-20-14vh-4h-2m.json` (`@8d02c6a1daca`) and `collaborators-10.json` (`@a8de0769531e`), both passed as `--dev-tasks`; 30 benchmark tasks |
| Smoke | `ansible-smoke` (`@da164719e92a`): its 1 task out of all splits, `ansible/ansible` out of VALIDATION and TEST (82 tasks) |
| Draw | fresh draw as pre-registered (owner, 2026-12-01; not the October hard set as EVOLVE) |
| Kernel lock (final, for A3) | `phase1-m6a.2`, `kernel_sha256` `e577c38e86310e88bb9798026f6c395c730f0e5d69705d6ba9e01791c195a090`, lock commit `92159d5` |

## Clarification of 05 XP-4 (owner decision (A), 2026-12-01)

A repository whose eligible tasks (after the XP-3 exclusions, environment faults included) cannot fill, by XP-4
step 3, the smallest quota any split could give it is excluded from every split and recorded as its own fifth
row of `splits.lock.json` `exclusions` (reason "too few runnable tasks for an XP-4 quota", with its counts).
The smallest quota of a split of n tasks is n // (R - 4) for R repositories, the other two splits holding two
each; the bound is recomputed until no repository drops. `loop/make_splits.py` at commit `cfea9a1`
(branch `evolver/splits`), with a Q-E5-4 free test in `loop/tests/test_e5_splits.py` (16 passed).

Why: `tutao/tutanota` has **4 tasks** in SWE-bench Pro v2; **3 are environment faults** (518182, f373ac, f3ffe1,
below) and **de49d48 passes**. With one eligible task it could fill no quota, and before the rule
`make_splits.py` refused to draw at all ("no repository assignment satisfies XP-2 to XP-4"). Name this rule in
the pre-registration as a clarification of XP-4.

## Environment faults found (XP-3; oracle reward 0, Pier oracle, linux/amd64, `-n 2`)

```
# instance_gravitational__teleport-769b4b5eec7286b7b14e179f2cc52e6b15d2d9f3-v626ec2a48416b10a88641359a169d99e935ff037
#   required TestMakeClient fails: the test proxy never starts ("tls: bad record MAC" under amd64 emulation)
# instance_tutao__tutanota-51818218c6ae33de00cbea3a4d30daac8c34142e-vc4e41fd0029957297843cb9dec4a25c7c756f029
#   the verifier's test build never produced test/build/bootstrapTests-api.js; 0 of 4 required tests ran
# instance_tutao__tutanota-f373ac3808deefce8183dad8d16729839cc330c1-v2939aa9f4356f0dc9f523ee5ce19d09e08ab979b
#   esbuild test build fails (plugin keytar-native-plugin: "npm exec" exit 1; the verifier runs offline)
# instance_tutao__tutanota-f3ffe17af6e8ab007e8d461355057ad237846d9d-vbc0d9ba8f0071fbe982809910959a6ff8884dbbf
#   "1 out of 8094 assertions failed ... Bailed out 2 times"; 0 of 3 required suites passed
```

They are in `decorum/evolver/splits/xp3/env-faults.txt` (git-ignored, the `--env-faults` file).

## Draw state (provisional draw 3, not frozen)

Iterations: draw 0 (no faults) → draw 1 (teleport fault: only that task replaced) → draw 2 (plus one tutanota
fault: the whole repository assignment changed) → draw 3 refused until the rule above, then drew with all four
faults at `cfea9a1`. Each new fault can reshuffle the whole draw, not only replace the faulty task (the median
cut and the quota feasibility move), so re-check every newly drawn task after each redraw.

| | Draw 3 (provisional) | Oracle passes so far |
|---|---|---|
| EVOLVE | `evolve-20@614df03b3063`: NodeBB, ansible, flipt-io/flipt, qutebrowser, 5 each | 8 of 20 |
| VALIDATION | `validation-20@56b5564daf35`: future-architect/vuls 7, teleport 7, openlibrary 6 | 3 of 20 (carried from draw 0) |
| TEST | `test-30@46112c752b94`: element-web, navidrome, protonmail, 10 each | 8 of 30 (carried from draw 0) |

Draw 3 exclusions counts: smoke repository 82, smoke task 1, development tasks 30, environment faults 4, too
small for a quota 1. Its lock (`xp3/draw3-provisional/splits.lock.json`) is not the final lock; the final
`splits_sha256` exists only once every drawn task passes.

EVOLVE tasks of draw 3 still to check (12; EVOLVE lists may be shown, XP-7): NodeBB-f9ce92df98,
ansible-622a493ae0, flipt-1737085488, flipt-56a620b8fc, flipt-b2170346dc, flipt-b22f5f02e4, flipt-cd18e54a03,
qutebrowser-01d1d14944, qutebrowser-0833b5f6f1, qutebrowser-2dd8966fdc, qutebrowser-7b603dd6bf,
qutebrowser-a84ecfb80a. VALIDATION and TEST task ids are not listed here (XP-7); they are in the git-ignored
files below.

## Where things are (all git-ignored, under `decorum/evolver/splits/xp3/` of the `evolver/splits` worktree)

- `verdicts.tsv`: one line per oracle trial (task, PASS/FAULT/INVALID, reward, error, job/trial). Two INVALID
  lines are a launch error of the first batch (no `DOCKER_DEFAULT_PLATFORM`), re-checked and passed.
- `env-faults.txt`; `draw0-provisional/`, `draw1-provisional/`, `draw3-provisional/` (split files, lock, lists).
- `tools/`: `oracle_batch2.sh` (one Pier oracle job: `pier_tasks.py` offline copies, `DOCKER_DEFAULT_PLATFORM=linux/amd64`,
  `-n ${ORACLE_N:-2}`, verdicts appended, refuses below 40 GB free, removes only its own trial images),
  `run_list.sh` (4 tasks per job, skips ids that already have PASS/FAULT, waits while the 1-minute load is 40 or
  more), `draw.sh` (the `make_splits.py` command above into an output folder), `verdicts.py`.
- Pier jobs: `/Users/tawab/Projects/decorum-evolver-jobs/xp3-oracle-*`.

## How to resume

1. Confirm the design still uses these splits (sizes, seed, dev sets); if any input changes, start from step 3.
2. `cd` the worktree on `evolver/splits` (or merge `cfea9a1` into the branch that builds the splits).
3. `xp3/tools/draw.sh <scratch dir>`, then `xp3/tools/run_list.sh <prefix> <scratch dir>/drawn.txt` (EVOLVE
   first: the first 20 lines). Add each fault with its reason to `env-faults.txt`, redraw, check the new tasks;
   repeat until every drawn task has a PASS.
4. Only then run `make_splits.py` into `decorum/evolver/splits/` (the real out-dir, written once), run
   `test_e5_splits.py` (incl. the `needs_m3` test), check no split task is in either development set, and fill
   signature 1: the three refs, `script_commit`, `splits_sha256` = SHA-256 of `splits.lock.json`, the kernel lock above.

Disk: a batch of 4 uses about 6 to 12 GB at peak; Pier removes the pulled task images and Docker Desktop gives the
space back to macOS after it trims its disk image (a few minutes). Keep `-n 2` unless phase 1 agrees to more.
