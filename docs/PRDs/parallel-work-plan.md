# Parallel work plan — phase 1 and the Evolver

Status: draft for the kick-off · 30 November 2026 (consistency pass the same day, against resolutions R1 to
R25 of the agreed Evolver design; then the fixes agreed after the review of the sync between phase 1 and the
Evolver, also 30 November 2026, which override earlier text where they conflict).
The question: can phase 1 (kernel, rules, rulebook) and the Evolver be built in parallel by two teams on
different branches; which parts can run in parallel; and which foundation must be built first, alone, so the
rest can proceed in parallel.

Sources: `phase-1-kernel-rules-rulebook/05-implementation-plan.md` (milestones MC, M0 to M7, work items `W`),
`phase-2-evolver/06-implementation-plan.md` (steps E0 to E9, work items `WE`), and the two test plans (`Q-M`,
`Q-E`). File paths are relative to the repository root.

---

## 1. Short answer

- **Yes.** The two teams can work in parallel on separate branches from working day 3.
- **The foundation is small: two days, done jointly.** It is the contract freeze, milestone **MC = E0**: the
  schemas, command-line contracts, the rule API file and the fixtures both teams test against. Tag
  `phase1-contracts`. Nothing else has to be built first.
- **In parallel after that:** all phase 1 milestones, and Evolver steps E1 to E5 (with E0 and the E9 code,
  about 37 of the Evolver's 48 engineer-days). The Evolver team builds and tests its whole loop on fixtures, a fake backend and a faux
  evaluation backend, free of charge.
- **Not in parallel:** the Evolver's work with real trials. E6 waits for `phase1-m4`, E7 and E8 for
  `phase1-m6a` (kernel locked), E9 for `phase1-m6`. Phase 1's last milestone (M7) waits for the Evolver's
  noise run, and so does the `c-hand` rulebook (W6.7), whose author works from the noise run's evidence;
  round 1 in turn waits for `c-hand` to be frozen.
- **The date.** Parallel work removes the Evolver's build time from the critical path. It does not remove the
  kernel's: no real Evolver result can exist before `phase1-m6a`, which phase 1 estimates at working day 19
  to 28. The 13 December date is working day 9. Section 9 gives the honest position and the fallback.

## 2. The two tracks

```
day     1-2        3 ...... 10          17-26          19-28         21-30            then
               +--> M0 --> M1 --> M2,M3 ------> M4 ---------> M6a ---------> M6b ---------------> M7
               |                   |             |  \--> M5    | (kernel lock)  |                  ^
MC = E0 -------+               phase1-m3     phase1-m4     phase1-m6a      phase1-m6               |
joint, 2 days  |                   | I2          | I3          | I4, I5         | I7               | I6
tag            |                   v             v             v                v                  |
phase1-        +--> E1 --> E2, E3, E4, E5 ----> E6 ---------> E7 --> E8 ----------------------> E9
contracts (I1)      fixtures, fake backend,     real          real   noise run (I6), rounds     validation,
                    faux backend: free          trials        gate                              test
```

Upper track: phase 1 team, branch `phase1/main`. Lower track: Evolver team, branch `evolver/main`. I1 to I8
are the integration points of section 5 (I8, `c-hand` before round 1, sits inside E8 and is not drawn).

## 3. The foundation: milestone MC = E0

| Item | Detail |
|---|---|
| Who | A joint group: the phase 1 kernel owner and Evolver engineer A. Both leads review and sign |
| How long | Working days 1 and 2 (Tue 1 and Wed 2 December 2026). About 2 engineer-days from each team |
| Meanwhile | Phase 1: W0.1, W0.2. Evolver engineer B: WE0.5, WE1.1 (they need only the Evolver's own schemas) |
| Exit test | Q-MC-1, with the Evolver's Q-E0-1 to Q-E0-4 |
| Tag | `phase1-contracts`, on `main`, signed by both leads. Both teams branch from it |
| After it | A contract changes only by the procedure of section 7 |

What is produced, file by file:

| Work item | File | Content | Written by | Reviewed by |
|---|---|---|---|---|
| WC.1 | `decorum/kernel/test/trace.schema.json` | Every schema 2 `forum.jsonl` event and `summary.json`: rule-decision fields (TR-4a), `rules.<key>.by_hook`, `rule_errors`, `validity` | Kernel owner | Engineer A (WE0.1) |
| WC.2 | `decorum/kernel/src/api.ts` | `API_VERSION = 1`, types only, complete: 20 hooks, 5 effects, full state view; `state.decisions[].effect` (renamed from `outcome` before the freeze) | Kernel owner | Phase 1 lead |
| WC.2 | `decorum/kernel/src/testing.ts` | Exported signatures of the rule-test harness | Kernel owner | Phase 1 lead |
| WC.2 | `decorum/evolver/contracts/hook-status.md` | One row per hook: "raised from M1" or "declared, raised from M4" | Kernel owner | Engineer A |
| WC.3 | `decorum/evolver/contracts/manifest.schema.json` | Manifest (V-2) | Kernel owner | Engineer A |
| WC.3, WC.5 | `decorum/evolver/contracts/layouts.md` | Version folder entry list (V-1), name patterns (E-5), the rulebook schema, the dataset file format, the trial folder layout. Also, newly frozen here: how a task id resolves to its instruction text and metadata (repository, language, reference-patch size); the `kernel.lock` format (JSON: `schema_version`, `api_version`, `kernel_sha256`, `commit`, `locked_at`, and `paths` with one hash per hash-locked path; phase 1 E-7); the output of `hash kernel`, `hash version` and `hash tree <path>`; the job folder and reward file locations | Kernel owner | Engineer A |
| WC.4 | `decorum/evolver/contracts/cli.md` | `new_version.sh` and `check.sh` sections: exit codes of `new_version.sh` (0 ok, 1 usage, 2 failure); `check.sh` writes only to `--out` and `$TMPDIR` and takes no git locks; `check.sh --workspace` for the proposer's exported copy (step 2 recomputes the hash over the hash-locked paths and compares it with `kernel.lock`, without `lock_kernel.sh` and `generate.sh`, which are absent there; of step 3 the record `frozen_content` still runs and the record `outside_change` is skipped with code `workspace`); in the main checkout step 3 checks only uncommitted changes outside the version folder; `check.sh` accepts a version folder that is outside `decorum/versions/` (the host's own copy, phase-2 `02` EA-54) | Kernel owner | Engineer A |
| WC.4 | `decorum/evolver/contracts/cli.md` | Launcher section, owned by phase 1: `run_baseline.sh` and the adapter (version, task list, concurrency, rule mode, dry run, job folder). Phase 1 adds the work item that passes the rule mode through to the launcher | Kernel owner | Engineer A (WE0.2) |
| WC.4 | `decorum/evolver/contracts/cli.md` | `evaluate.sh` section (every flag of E-15, among them `--rule-mode` and `--dry-run`, exit codes; `<dataset>` is a dataset file path) and the faux backend section (E-15a, rewards file) | Engineer A (WE0.2) | Kernel owner |
| WC.4 | `decorum/evolver/contracts/check-result.schema.json` | Gate result records (`step` is an open string; `status` is `pass`, `fail` or `skip`) | Kernel owner | Engineer A |
| WC.2, WC.4 | `decorum/evolver/contracts/hook-effects.json` | The hook-to-effects table for the 20 hooks. The Evolver's `loop/hook_effects.json` is generated from it and checked against it | Kernel owner | Engineer A (WE0.1) |
| WC.4 | `decorum/evolver/contracts/results.schema.json` | `results.json` of `evaluate.sh`, with models and thinking levels, the source of `infra_reason`, `rule_modes` as a map, and validity on single-agent arm summaries | Engineer A (WE0.2) | Kernel owner |
| WC.6 | `decorum/evolver/contracts/fixtures/trial-decisions/`, `trial-rule-error/` | Two whole schema 2 trial folders; `trial-decisions/` includes a double refusal (counts are per handler return) | Kernel owner | Engineer A adds `verifier/` decoys (WE0.3) |
| WC.6 | `.../fixtures/results-complete.json`, `results-incomplete.json`, `faux-rewards.example.json` | Results examples and the faux rewards example | Engineer A (WE0.3) | Kernel owner |
| WC.6 | `.../fixtures/check-result.json`, `.../fixtures/v900-fixture/`, `.../fixtures/kernel.lock` | One gate result; one version folder; one lock file in the frozen format | Kernel owner | Engineer A |
| WC.7 | `decorum/evolver/contracts/CHANGELOG.md` | Empty, with the change procedure at the top | Both leads | |
| WC.7 | `decorum/evolver/{loop,splits,runs,results}/`, `.gitignore`, `CODEOWNERS` | Skeleton; ignore `splits/`, `runs/`, `results/`; owners as in section 6 | Phase 1 lead | Evolver lead |
| WC.7 | `base_forum/scripts/test_all.sh` | The script (W0.2) with the pytest entry for `decorum/evolver/loop/tests` | Phase 1 team | Engineer A (WE0.4) |

Seven points must be settled inside these two days, because both teams build on them:

1. `api.ts` is frozen complete. M1 to M3 implement a subset; the Evolver never runs against them.
2. The faux backend's behaviour (fixture replay before `phase1-m4`, the rewards file) is written into `cli.md`.
3. What `evaluate.sh` does about the kernel hash before `kernel.lock` exists (E6 runs at `phase1-m4`, before
   the lock). Settled by resolution R19 and written into `cli.md`: with a non-faux backend it refuses a kernel
   hash that differs from `kernel.lock`; before the lock exists it runs only with `--allow-unlocked`, and
   `results.json` carries `unlocked: true`; unlocked results are never used for the noise run, the rounds, the
   finalists or the test.
4. Who owns the launcher contract. Phase 1 does: WC.4 adds the `run_baseline.sh` and adapter section to
   `cli.md` (version, task list, concurrency, rule mode, dry run, job folder), and phase 1 adds a work item
   that passes the rule mode through to the launcher. The Evolver's dry-launch test Q-E5-5 carries
   `--rule-mode`.
5. Where a task's text and metadata come from. `layouts.md` defines how a task id resolves to its instruction
   text and to its repository, language and reference-patch size. The Evolver's evidence (`task.md`), leak
   scan and split script all use that one definition.
6. Four items that were used by both teams and frozen by neither: the `kernel.lock` format; the output of
   `hash kernel`, `hash version` and `hash tree`; the job folder and reward file locations; the hook-to-effects table.
   All four go into `layouts.md`, `cli.md` and `contracts/hook-effects.json`, with a fixture `kernel.lock`,
   and Q-MC-1 checks them.
7. What the proposer can read. The whole of `decorum/kernel/` and `decorum/prompts/` is present and readable
   in the workspace, with the six entries under `decorum/evolver/` (phase-2 `02` section 9.1, EA-47). Phase 1 E-4a
   and Q-M6-7 say the same. Under `decorum/versions/` the workspace keeps the parent's folder and `v000-base`
   beside the child, because gate steps need them, and no other version. The workspace is an exported copy in
   a container (EA-48), so `check.sh` there runs as `check.sh --workspace` (EA-54), writes only to `--out` and
   `$TMPDIR`, and needs no git history.

The fixture and contract file names in the table above are the ones used by phase 1 `05` (WC.1 to WC.7), by
phase-2 `06` (step E0), by phase-2 `07` (Q-E0-1 to Q-E0-4) and by phase-2 `02` section 2.1.

## 4. What can run in parallel

Phase 1:

| Milestone or group | Depends on | Parallel with the other team | Blocked by the other team |
|---|---|---|---|
| MC (WC.1 to WC.7) | Nothing | **No: joint** | It is the foundation |
| M0 (W0.1 to W0.8) | W0.2 with MC | Yes | No |
| M1 (W1.1 to W1.9) | M0; `api.ts` from MC | Yes | No |
| M2 (W2.1 to W2.5) | M1 | Yes | No |
| M3 (W3.1 to W3.8) | M1; manifest schema | Yes. W3.3 and W3.5 feed E5, with the rule mode passed through to the launcher | No. Owns the launcher contract; takes launcher requests from the Evolver team |
| M4a, M4b (W4.1 to W4.9) | M2, M3; MC schemas | Yes | No |
| M4c (W4.10 to W4.23) | M4b | Yes. W4.1, W4.16, W4.18 feed E6 | No |
| M5 (W5.1 to W5.7) | MC fixtures to start; M4 to finish | Yes | No |
| M6a (W6.1 to W6.4) | M4 | Yes. Feeds E7 | No |
| Draft guides, tagged artefact "draft guides, Q-M6-8 green" | M4; due with `phase1-m6a` | Yes. It is an entry condition of E7 | Needs the `evaluate.sh` text (WE5.8) |
| M6b guides (W6.6) | M6a | Partly | Needs the `evaluate.sh` text (WE5.8) and the agent's dry-run report (WE7.5); closes without the report if E7 slips |
| M6b comparison rulebooks (W6.7) | M4; `c-hand` also needs the noise run | `c-star`, `c-open`: yes. `c-hand`: no | **`c-hand` is fed by E8**: its author reads only `c000`'s noise-run evidence, at `decorum/evolver/runs/<run-id>/candidates/c000/` (handed over by WE8.2). It must be frozen before round 1 (I8) |
| M6b person's dry run (W6.8) | M6a, W6.6 | Yes | No |
| M7 real smoke (W7.2) | M4 | Yes | No |
| M7 write-up, acceptance (W7.4, W7.5) | M5, M6 | **No** | **Waits for the noise run (E8)**; fallback in section 9 |

Evolver:

| Step | Depends on | Parallel with phase 1 | Blocked by phase 1 |
|---|---|---|---|
| E0 contracts and fixtures | Nothing | **No: joint** | It is the foundation |
| E1 archive, fake backend, loop skeleton | E0 | Yes | No |
| E2 gates, selection, simulation | E1 | Yes | No |
| E3 digest and render | E1 | Yes | No |
| E4 workspace, real proposer | E1 | Yes (gate and version script faked) | No |
| E5 `evaluate.sh`, collector, splits | E0 | Yes | Partly: the dry-launch tests Q-E5-5 (a) and Q-E5-7 and the real split files (the whole-benchmark dataset file and `datasets.py save --dir`, W3.9) need `phase1-m3`; Q-E5-5 (b) needs `phase1-m4`. Until then E5 works on the loop's fixture datasets |
| E9 code (WE9.1 to WE9.3) | E5 | Yes | No |
| E6 real trials | E3, E5 | **No** | **`phase1-m4`** |
| E7 real gate, setup check, agent dry run | E4, E6 | **No** | **`phase1-m6a`**; the tagged artefact "draft guides, Q-M6-8 green" |
| E8 noise run, rounds | E7; splits frozen | **No** | **`phase1-m6a`**; no kernel commit after the lock; `c-hand` frozen before round 1 (W6.7). Under the fallback of section 9 the noise run alone may start before E7 ends |
| E9 validation and test runs | E8 | **No** | **`phase1-m6`** (the playbook and team library, frozen before the noise run, are re-hashed, Q-M6-9; `describe_only` per rule) |

## 5. Integration points, in order

| # | Artefact | Phase 1 tag | Evolver step | What is tested | If it fails |
|---|---|---|---|---|---|
| I1 | Schemas, `cli.md`, `api.ts`, fixtures | `phase1-contracts` | E0 | Q-MC-1, Q-E0-1 to Q-E0-4 | Do not tag. Fix in the joint group; neither team branches |
| I2 | `run_baseline.sh` with `VERSION`, a task list, a concurrency, a rule mode and a dry run; the adapter's `version`; the job folder; all as the launcher section of `cli.md` freezes them (phase 1 owns it). The Prime launcher `scripts/run_prime.py` the same way | `phase1-m3` | E5 | Q-E5-5 and Q-E5-7: a dry launch prints the right command, rule mode included | Evolver lead files a launcher request; phase 1 fixes it in M3 or early M4. E5 stays on faux meanwhile |
| I3 | Real schema 2 trial folders; regenerated fixtures (W4.1); the kernel's scripted trial for faux (W4.18) | `phase1-m4` | E6 | Q-E6-1 to Q-E6-5 | A difference between fixture and real output is a contract change (section 7), decided the same day. The side that deviates from the frozen file changes |
| I4 | `new_version.sh`, `check.sh` (with `--workspace`, and accepting a version folder outside `decorum/versions/`), `kernel.lock` | `phase1-m6a` | E7 | Q-E7-1, Q-E7-5, Q-E7-7; phase 1's Q-M6-1 (a read-only tree, two runs at once; a version folder outside `decorum/versions/`; step 3 on uncommitted changes only, so later phase 1 commits to paths that are not hash-locked do not fail the gate) | A gate bug before any paid run: phase 1 fixes it and relocks at once. This is the last cheap moment to relock |
| I5 | Guides: the tagged artefact "draft guides, Q-M6-8 green" | Due with `phase1-m6a`; W6.6 finishes them after it | E7 (an entry condition) | Q-M6-8; Q-E7-3 (the agent's dry run), Q-E7-4 | Unclear points go in the report; phase 1 fixes the guides. Guides are not hash-locked, so no relock |
| I6 | The noise run, handed over as `c000`'s attempt folders (each with its `summary.json`) plus a generated rule-activity table. `results.json` alone has no rule-activity fields | consumed by W7.4 | E8 (WE8.2) | Q-E8-2, Q-E8-6, Q-M7-3, Q-M7-4 (which cites `summary.json`) | Invalid trials or more than 10% infra errors: fix the cause, re-run the pass. If E8 slips: section 9 fallback; the Evolver team launches the EVOLVE passes, or the research lead if the team is unavailable (R10, phase 1 O-6) |
| I7 | Playbook and team hashes (frozen before the noise run with `v000-base`, re-hashed here); `describe_only` settable per rule (K-7a) | `phase1-m6` | E9 | Q-M6-9, Q-E9-2 | No run on VALIDATION or TEST until the hashes are recorded |
| I8 | `c-hand` (and `c-star`, `c-open` if used), written after the noise run, frozen with hashes in `preregistration.md` | W6.7, after I6 | E8, before round 1 (WE8.5) | Q-E8-5: `check.sh` and a 3-task EVOLVE canary with zero rule errors (`evolve.py setup-check --part c`), about $5 each, about $15 for three, counted in the spend outside the protocol. This canary is the only run a comparison rulebook gets before the test; the one exception is the slip fallback of section 9, under which `c-star` and `c-open`, never `c-hand`, get EVOLVE passes | Round 1 does not start. The author fixes the rulebook and it is frozen again; after round 1 it never changes |

## 6. Branches, reviews and file owners

Branch plan:

| Branch | From | Holds | Merges to | When | Reviewed by |
|---|---|---|---|---|---|
| `contracts` | `main` | MC = E0 | `main`, then tag `phase1-contracts` | Day 2 | Both leads |
| `phase1/main` | tag `phase1-contracts` | Phase 1 integration | `main` | At each `phase1-m<N>` tag | Phase 1 lead |
| `phase1/m0` … `phase1/m7` | `phase1/main` | One milestone each | `phase1/main` | When the milestone's tests pass | A phase 1 engineer; kernel owner for kernel files |
| `evolver/main` | tag `phase1-contracts` | Evolver integration | `main` | When green: after E2, after E5, then at E6 and E7 | Evolver lead |
| `evolver/e1` … `evolver/e9` | `evolver/main` | One step each | `evolver/main` | When the step's tests pass | The other Evolver engineer |
| `contract/<topic>` | `main` | One contract change | `main` | Section 7 | Both leads |

Rules:

1. Both team branches merge `main` into themselves every working day. Shared branches are merged, never
   rebased. A personal step or milestone branch may be rebased onto its team branch before review.
2. A team merges to `main` only with `test_all.sh` green for both suites.
3. Contract files change only on `main`, through a `contract/<topic>` branch.
4. E6 starts from `main` at `phase1-m4`; E7 from `main` at `phase1-m6a`.
5. After `phase1-m6a`: no commit to a hash-locked path until E9 ends. The hash-locked paths (gate step 2,
   phase 1 E-6) are `decorum/kernel`, `decorum/prompts`, `decorum/evolver/contracts`,
   `decorum/evolver/check.sh`, `decorum/evolver/new_version.sh`, `decorum/evolver/lock_kernel.sh` and
   `decorum/evolver/generate.sh`. A relock voids the noise run and every candidate. `guides/` and `reference/`
   are not hash-locked: they may be fixed without a relock, and each Evolver run records the guides' commit in
   its `state.json`.
6. Candidate version folders are never committed, and nothing is committed during the rounds. Promotion is a
   manual step after them: `evolve.py promote <cNNN>` makes one commit per flagged version on branch
   `evolver/main`, in the main checkout of that branch (phase-2 `02` section 10). Promoted versions reach
   `main` by pull request after the run. On the same branch the host may add files under
   `decorum/evolver/hook-requests/` (the proposers' hook requests, filed by the host).

Owners (CODEOWNERS) and merge-conflict hot spots:

| Path | Owner | Hot spot | Rule |
|---|---|---|---|
| `decorum/kernel/`, `decorum/prompts/` | Phase 1 (kernel owner) | No | Evolver team never edits |
| `decorum/kernel/src/api.ts`, `decorum/kernel/test/trace.schema.json` | Both leads | **Yes** | Section 7 only |
| `decorum/evolver/contracts/` | Both leads | **Yes** | Section 7 only |
| `decorum/versions/v000-base/`, `c-*` | Phase 1 | No | `v000-base` (with its playbook and team library) is frozen before the noise run; the comparison rulebooks `c-*` before round 1 |
| `decorum/versions/v<NNN>-<slug>/` | Evolver team | No | Written only by the manual promotion commit on `evolver/main`; reaches `main` by pull request |
| `decorum/evolver/check.sh`, `new_version.sh`, `lock_kernel.sh`, `generate.sh`, `kernel.lock` | Phase 1 | No | Evolver team requests changes |
| `decorum/evolver/hook-requests/` | Phase 1 owns the folder and answers the requests | No | The Evolver host may add files (one per filed hook request) on `evolver/main`; nobody edits a filed request |
| `decorum/evolver/README.md`, `guides/`, `reference/` | Phase 1 | **Yes** | They describe `evaluate.sh`: the Evolver team sends text, phase 1 edits the files |
| `decorum/evolver/evaluate.sh`, `collect.py`, `loop/`, `splits/` | Evolver team | No | Phase 1 never edits; gate step 2 ignores them (they are not hash-locked), and step 3 looks only at uncommitted changes outside the version folder |
| `base_forum/scripts/run_baseline.sh`, `run_prime.py`, `datasets.py`, `base_forum/pier_adapter/` | Phase 1 | **Yes** | E5 needs a task list, a concurrency, a rule mode and a dry run. Their contract is the launcher section of `cli.md`, which phase 1 owns; the Evolver team requests, phase 1 edits |
| `base_forum/scripts/test_all.sh` | Phase 1 | **Yes** | Created in MC with the Evolver's line; later edits to that line go through the phase 1 lead |
| `.gitignore`, `CODEOWNERS` | Phase 1 lead | **Yes** | Created in MC; one pull request per change, both leads |
| `docs/PRDs/phase-1-kernel-rules-rulebook/` | Phase 1 | Partly | `07-evolver-interface.md` is the boundary: changes need both leads |
| `docs/PRDs/phase-2-evolver/`, `docs/PRDs/parallel-work-plan.md` | Evolver team; this file both leads | No | |

## 7. Changing a contract after the freeze

1. Whoever finds the problem opens an issue that names the file, the field or flag, and the evidence (a
   failing test or a real trial folder).
2. The two leads decide within one working day: change the contract, or change the code that deviates.
3. A change is one pull request to `main` from `contract/<topic>` containing: the contract file, every
   affected fixture regenerated, a line in `contracts/CHANGELOG.md` (date, what, why, who is affected), and a
   version bump where one applies (`schema_version` in `results.json`; `API_VERSION` only when an existing
   type changes).
4. Both leads approve. `test_all.sh` is green for both suites in the pull request.
5. Both team branches merge `main` the same day.
6. Additive changes (a new optional field, a new flag) are preferred over changes of meaning.
7. After `phase1-m6a` the contracts are hash-locked. A change then needs a relock, which voids the noise run
   and every candidate. It needs the project owner's approval as well, and is made only if the experiment
   cannot run without it.

## 8. Combined timeline

Working days from Tuesday 1 December 2026; weekdays only, public holidays not removed. Phase 1 figures are its
own estimates (best and worst case for the kernel owner's path). Run hours are for Prime Intellect at about 10
trials in parallel, the default for paid runs (R24); one local host, the fallback, is in brackets. Dates are
bound by phase 1's build time, not by run time.

| Working day | Date | Phase 1 | Evolver | Integration |
|---|---|---|---|---|
| 1–2 | 1–2 Dec | **MC**; W0.1, W0.2 | **E0**; WE1.1 started | I1, tag `phase1-contracts` |
| 3–6 | 3–8 Dec | M0 | E1 (ends day 6) | |
| 5–9 | 7–11 Dec | M1 (best case ends day 8) | E2, E3 | |
| 9 | Fri 11 Dec | M1 done at best; M2, M3 starting | E0, E1 done; of E2 the gates and the acceptance rule as tested functions; of E3 attempt writing and `trial.md` | **Last working day before 13 December** |
| 10–18 | 14–24 Dec | M2, M3 (`phase1-m3` day 10 to 14); M4 starts | E3 done (day 11), E2 done with the simulation and the MDE (day 12); E5 (to about day 17), E4 (to about day 18); then E9 code | I2 |
| 17–26 | 23 Dec – 5 Jan | **`phase1-m4`** | E6 (2 days) | I3 |
| 19–28 | 25 Dec – 7 Jan | **`phase1-m6a`**, kernel locked; M5 in parallel | E7 (2 days) | I4, I5 |
| 21–30 | 29 Dec – 11 Jan | M6b, `phase1-m6` (the tag follows the noise run); `c-hand` written after the noise run (W6.7) | E8: signature 1, then the noise run about 7 h (25 h), then `c-hand` frozen and canaried (`setup-check --part c`), signature 2, then rounds about 25 h (65 h); pilot: about 4 h (15 h) and 12 h (33 h) | I6, I8, I7 |
| 25–34 | 4–15 Jan | M7 (after the noise run) | Pilot: minimal validation about 3 h (10 h), test about 8 h (30 h) | Pilot results |
| 31–40 | 12–25 Jan | | Full protocol: validation about 8 h (30 h), test about 25 h (90 h) | Full results |

**Critical path:** MC = E0, then phase 1's M0, M1, M2, M3, M4 and M6a (one kernel owner), then the Evolver's E6
(at `phase1-m4`), E7 (at `phase1-m6a`), E8 and E9; phase 1's M7 follows the noise run. The Evolver's build (E1
to E5) is off the critical path as long as E3 and E5 end by `phase1-m4` and E4 by `phase1-m6a`.
This is the one statement of the critical path; phase-2 `06` section 10 repeats it word for word and phase 1
uses the same. By the estimates E3 and E5 end about day 17 and E4 about day 18, against `phase1-m4` at day 17
to 26 and `phase1-m6a` at day 19 to 28: no slack in phase 1's best case, and a wide margin otherwise.

## 9. Position against 13 December 2026

**Schedule position (estimates; an open decision for the owner).** Estimates say no real trial is possible
before `phase1-m4` (working day 17 to 26, counted from 1 December 2026) and `phase1-m6a` (working day 19 to
28). By 11 December 2026 only fake-backend work can be complete. Pilot results are estimated for about 4 to 15
January 2027 and the full protocol for about 12 to 25 January 2027. These are estimates, not measurements or
commitments. The 13 December report therefore cannot contain Evolver results unless the owner changes scope;
this is the owner's open decision (phase 1 O-5, Evolver O-E3).

**Budget.** The full protocol is planned at about $1,260. The run's hard cap (`budget.run_usd`) is $1,400; the
difference is contingency for early-rejected rounds and drift re-runs, not planned spend. Up to about $150 of
integration, setup-check and comparison-canary spend is outside that total (E4, E6 and E7 integration at most
$75; setup check at most $60, a hard cap; the 3-task canaries of the three comparison rulebooks, about $5 each,
about $15). The pilot is planned at about $525 with a hard cap of $600, plus the same.

- 13 December is a Sunday; the last working day before it is day 9 (Friday 11 December).
- On that day, if estimates hold: phase 1 has finished M1 at best. The Evolver team has a loop that runs
  whole rounds on fakes with resume, cost caps and holds, and the gates and the acceptance rule as tested
  functions (they are wired into the loop on day 10; the simulation ends about day 12). All of it is free.
- **No real Evolver trial, noise run, round or result is possible by then.** The kernel the Evolver must run
  on (`phase1-m4`, then the lock at `phase1-m6a`) does not exist before working day 17 to 19 at the earliest.
  Parallel work cannot change that; only a smaller phase 1 could.
- **Fallback.** The agreed schedule fallback is the pilot protocol on the `phase1-m4` plus `phase1-m6a`
  kernel: 3 noise passes, 3 rounds, a minimal validation (the best flagged version and the base, 1 pass
  each), 2 test arms (the winner and the base) with 2 passes, planned at about $525 with a hard cap of $600;
  `describe_only` is the first arm added if money remains (R11). The pilot is a deviation from the agreed
  protocol that the owner must sign, and it has a substantial chance of flagging nothing. It ends about
  4 to 15 January 2027. The full protocol ends about 12 to 25 January. Evolving on the `phase1-m3` kernel is
  not an option: it conflicts with the frozen contracts.
- If E7 or E8 slip, phase 1 closes without them: M6b on the person's half of the dry run, M7 with the
  baseline, `c-star` and `c-open` on EVOLVE only; the Evolver's results follow. The mechanics:
  - `c-hand` is excluded from the fallback. It gets no evaluation run before the test except its 3-task
    canary (I8), so the fallback report cannot contain it.
  - Cost: about $30 per EVOLVE pass of `c-star` and of `c-open`, outside the protocol budget. The baseline is
    the noise run itself, which is inside it.
  - The noise run stays reachable: `evolve.py noise` may start once setup-check part (a) has passed, the tag
    `phase1-m6a` exists and the pre-registration carries signature 1, which covers the splits and the lock.
    Parts (b1) and (b2) of the setup check gate only the rounds (phase-2 `05` XP-41). The signing is in two
    steps in every case (phase-2 `05` section 18): signature 1 before the noise run, and signature 2, on the
    full checklist with "setup check passed", before round 1.
  - The tag `phase1-m6` follows the noise run, because `c-hand` needs `c000`'s noise-run evidence. If E8
    slips, M6b closes without `c-hand`.
  - Under this fallback `c-star` and `c-open` get EVOLVE passes: the one stated exception to "the canary is
    the only run a comparison rulebook gets before TEST".
  - The Evolver team, as owner of `evaluate.sh`, launches these passes; if the Evolver team is unavailable
    the research lead runs the same `evaluate.sh` commands (R10).
- What the test can show, whichever tier runs: "this evolved rulebook beat the base and one hand-written
  rulebook by a large margin", or "not detected". The minimum detectable effect is quoted with its label: 11
  points at 3 passes and 14 in the pilot by the design-review approximation (optimistic); about 14 to 18 and
  about 17 to 21 by an independent check with the pre-registered two-sided bootstrap; as computed in step E2
  with the real analysis code, about 18 and 21 points with sparse fixes and about 13 and 16 with diffuse effects.
- What can honestly be reported on 13 December: the design, the frozen contracts, phase 1's progress, the
  Evolver's acceptance-simulation figures (E2, seed 20261201, 20,000 rounds per cell: false accept 2.2%, pilot
  5.9%; power 55.4% and 79.0% for a 2-task and a 3-task fix), the design-review simulation figures that remain
  labelled "not reproduced", and the Evolver's fake rounds. No measured
  effect.
- Decision for the project owner (phase 1 open item O-5; Evolver O-E1 and O-E3): which phase 1 cuts to take,
  full protocol or pilot, and whether to change scope so that a result can exist by 13 December. It is needed
  before M1 starts and at the latest before the noise run.

## 10. Kick-off checklist

- [ ] Name the two leads, the kernel owner, Evolver engineers A and B, and the operator for paid runs.
- [ ] Both teams have read `07-evolver-interface.md` and phase-2 `02` and `03`.
- [ ] Agree the list of section 3, file by file, with a writer and a reviewer for each.
- [ ] Decide the seven points at the end of section 3. In particular: phase 1 owns the launcher section of
      `cli.md` and the rule-mode pass-through; `layouts.md` defines task text and metadata; the four newly
      frozen items (the `kernel.lock` format, the `hash` outputs, the job folder and reward file locations,
      `contracts/hook-effects.json`) have a writer each; the readable set is agreed.
- [ ] Agree the branch names and rules of section 6; create `contracts`; protect `main`. Agree that promotion
      is manual, on `evolver/main`, and reaches `main` by pull request; and that the Evolver host may add
      files under `hook-requests/`, which phase 1 owns and answers.
- [ ] Agree the contract change procedure (section 7) and who may approve when a lead is away.
- [ ] Create `CODEOWNERS` and `.gitignore` entries in the first commit on `contracts`.
- [ ] Give the Evolver team read access to the three reference code bases.
- [ ] Record the project owner's decisions: phase 1 cuts 1 to 5; full protocol or pilot and the schedule
      position (O-5, O-E3); budget (O-2): plan about $1,260 with hard cap $1,400, or the pilot at about $525
      with hard cap $600, which the owner signs as a deviation; each plus up to about $150 outside the protocol
      (integration, setup check, comparison canaries). Who launches EVOLVE passes if E8 slips is
      settled (R10): the Evolver team, or the research lead if it is unavailable; name the research lead. The
      fallback covers the baseline, `c-star` and `c-open`, not `c-hand` (about $30 per pass, outside the
      protocol budget).
- [ ] Name the `c-hand` author. Agree the hand-over (I6): `c000`'s attempt folders and the rule-activity
      table, at `decorum/evolver/runs/<run-id>/candidates/c000/`; and the date rule of I8: `c-hand` frozen
      before round 1.
- [ ] Agree the tagged artefact "draft guides, Q-M6-8 green", due with `phase1-m6a`, and who tags it.
- [ ] Separate keys: a proposer key that is not a trial-model key. Agree where each is stored.
- [ ] Name the Prime Intellect account for paid runs and its task concurrency (about 10), the local host that
      is the fallback, and the host with Docker on which proposer sessions run in their container.
- [ ] Fix a 15-minute daily sync and the dates of the integration points I2 to I8 as they become known.
- [ ] Book the two leads for the tag review at the end of day 2.

## 11. Risks specific to parallel work

| # | Risk | Likelihood | Effect | Response |
|---|---|---|---|---|
| 1 | A contract frozen on day 2 is wrong, and it shows only at I3 (first real trials, day 17 or later) | Medium | Rework on both sides late | W4.1 regenerates the fixtures from the real kernel and the Evolver re-runs its contract tests the same day (Q-E6-1); phase 1 validates every scripted trial against the schema from M4 on; changes take one day (section 7) |
| 2 | The fixtures are hand-written before the kernel can produce them, so they may not be what the kernel writes | Medium | The loop passes on fixtures and fails on real trials | Fixtures are validated by schema on both sides; the faux backend switches to the kernel's scripted trial at `phase1-m4`; E6 exists for this |
| 3 | `evaluate.sh` refuses to start when the kernel hash differs from `kernel.lock`, and no lock exists at `phase1-m4` | Settled (R19) | E6 could not run real trials | Written into `cli.md` at MC: before `kernel.lock` exists a non-faux call runs only with `--allow-unlocked` and marks `results.json` with `unlocked: true`; unlocked results are never used for the noise run, the rounds, the finalists or the test |
| 4 | The Evolver team needs launcher changes (task list, concurrency, rule mode, dry run) that phase 1 has not scheduled | Medium | E5's real launch slips; the describe arm of the test could not run | The launcher contract has an owner (phase 1, `cli.md`); W3.5 covers the task list and the concurrency and a phase 1 work item passes the rule mode through; the dry launches at I2 check it early |
| 5 | A kernel or contract commit after the lock | Low | Voids the noise run and candidates; paid work repeated | Rule 5 of section 6; the loop stops on a changed hash; branch protection on the locked paths |
| 6 | Phase 1 slips and the Evolver team idles | High | Lost time, pressure to run on an unfinished kernel | E9 code, fault tests and the simulation fill the wait; the Evolver never runs on a kernel before `phase1-m4` |
| 7 | The two teams drift apart on shared files (`test_all.sh`, guides, `.gitignore`) | Medium | Merge conflicts | One owner per file (section 6); daily merges of `main` |
| 8 | The guides are written without knowing what the proposer can read, or arrive after `phase1-m6a` | Medium | The agent's dry run fails on missing files; E7 cannot start | The readable set is one agreed list (section 3, point 7); the tagged artefact "draft guides, Q-M6-8 green" is due with `phase1-m6a` and is an entry condition of E7; I5 tests it with the real workspace |
| 9 | The two days of MC are not enough | Medium | Both teams start late | Start from the drafts already in the phase 1 and phase 2 documents; freeze what both teams read first (WC.1, WC.4, WC.6) and let WC.2's review finish on day 3 if it must, without moving the tag past day 3 |
| 10 | One person is the kernel owner for MC, M1, M4 and M6a | High | The whole critical path depends on one person | A second reader for every kernel pull request from M1; M2, M3, M5 and M6b done by others |
| 11 | `c-hand` is late: it can only be written after the noise run and must be frozen before round 1 | Medium | The rounds wait while the kernel is locked and money is idle | The hand-over (I6) happens the day the noise run ends; the author is named at the kick-off; `check.sh` and the canary (I8) take under an hour |
| 12 | The fallback is taken and someone runs `c-hand` on EVOLVE for phase 1's report | Low | `c-hand` has seen evaluation feedback; comparison C2 is spoiled | The fallback excludes `c-hand` in all three plans; Q-E8-5 checks that no trial of it exists before the test beyond its canary |
| 13 | The proposer's container cannot limit network egress on the chosen host | Medium | Paid rounds need the owner's written acceptance of a weaker isolation level | Tried in E4, weeks before E7; the fallback (no web tools, shell network denied) is specified; `isolation_level` is recorded per session |

## 12. Decisions made here

1. The file `decorum/evolver/contracts/layouts.md` holds the version folder list, name patterns, rulebook
   schema reference, dataset format and trial folder layout. Resolution R22 accepts it; phase 1 `05` (WC.3,
   WC.5) now names it.
2. Fixture file names as in section 3. Resolution R22 accepts them; phase 1 `05` (WC.6) and phase-2 `06`
   (E0) use the same names.
3. Branch names `contracts`, `phase1/*`, `evolver/*`, `contract/<topic>`; shared branches are merged, personal
   branches may be rebased.
4. Contract disputes are decided by the two leads within one working day; after the lock the project owner
   must also approve.
5. Timeline dates count weekdays only and use phase 1's own estimate ranges; run hours use Prime Intellect at
   about 10 trials in parallel (83 minutes per 20-task pass), with one local host at about 5 hours per pass
   as the fallback in brackets.
6. Added by the review of the sync between the two teams (30 November 2026): the launcher contract has an
   owner (phase 1); `layouts.md` defines task text and metadata; four more items are frozen at MC; the noise
   run is handed over as `c000`'s attempt folders plus a rule-activity table; the fallback excludes `c-hand`,
   costs about $30 per pass outside the protocol budget, and lets the noise run start early (after signature 1); the draft
   guides are a tagged artefact; the readable set is stated once; the critical path is stated once and
   includes M2 and M3; promotion is manual on `evolver/main`; `hook-requests/` is owned by phase 1 and
   written to by the Evolver host. New integration point I8, added at the end of the series.
7. Dollar figures in this file are planned figures unless they say "cap" or "at most".
8. Added at the freeze (MC = E0, tag `phase1-contracts`): the decisions taken while the contracts were written,
   among them the project owner's decision that every hook except `message.route` accepts `notify`, are listed in
   `decorum/evolver/contracts/CHANGELOG.md`, section "The freeze". The planning documents they touch were edited
   in the same pull request.
