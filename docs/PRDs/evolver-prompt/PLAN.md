# Evolver_prompt: implementation plan

Status: plan, 2026-12-02. Branch `evolver-prompt` (from `main` at 1223bb4). Owner decisions of 2026-12-02 are
in section 1. This file is the single interface all implementers build against.

## 1. Goal and owner decisions

Compare two multi-agent systems on the same tasks, models and limits:

| | Forum arm (existing) | Lead arm (new) |
|---|---|---|
| Coordinator | manager, threads, plan, rules | `lead`: one agent that delegates with tools |
| Team | members | subagents spawned by the lead |
| What evolves | rulebook and rule files (`decorum/evolver/`) | only the lead's system prompt `playbook/lead.md` (`decorum/evolver_prompt/`) |

Owner decisions:
1. Subagents work like Claude Code: a **fresh context by default**; the lead may instead **fork** an existing
   session (its own or a subagent's), and may send a **follow-up** to an existing subagent.
2. The lead has the full coding tools (it may edit code itself).
3. Team size: only a **hard maximum**. The prompt recommends using 3 to the maximum subagents, whenever they help;
   using none is allowed.
4. The base `lead.md` is written by us: concise, general, a good starting point.
5. A kernel relock is approved (no noise run has started). Existing kernel modes must not change behaviour.
6. The prompt Evolver is a **clone** of the rules Evolver with the same structure, in `decorum/evolver_prompt/`. It
   must not affect the rules Evolver. Cross-arm comparisons are run separately, later.

## 2. Part A: kernel mode `lead` (hash-locked paths; one relock at the end)

### 2.1 CLI and dispatch
- `main.ts`: `--mode lead` accepted (list at the mode check and in USAGE); worker model required (subagents use
  `--member-model`/`--worker-model`, the lead `--manager-model`/`--authority-model`). Faux models: the lead and its
  subagents use the faux registry like forum (a scripted lead, 2.6).
- `trial.ts`: `Mode` gains `"lead"`; lead mode keeps `versionDir` (role cards, playbook) and uses the legacy trace
  (`LegacyForum`, schema 1), `hooks = null`, no rules (like single/vote/peer-review: `--rule-mode all=enforce` only).
  `run()` dispatches `mode === "lead"` to `leadTrial(rt)` in a new `modes/lead.ts`.
- Nothing else changes for forum, single, vote, peer-review: their prompts, tool lists, traces and summaries stay
  byte-identical (pinned goldens).

### 2.2 Agents
- **lead**: agent name `lead`, cwd = the repo, model/thinking = the manager's, tools = `AGENT_TOOLS_DEFAULT` (full
  coding tools) + `spawn_subagent` + `message_subagent`. System prompt (appendPrompt) = the rendered fixed frame
  `decorum/prompts/lead.md.j2` + the version's `playbook/lead.md` verbatim (empty string when absent).
- **subagents**: names `sub-1`, `sub-2`, … in spawn order (match `[a-z][a-z0-9-]{0,23}`); cwd = the repo (shared
  workspace, like forum's default); model/thinking = the member's; tools = `AGENT_TOOLS_DEFAULT`, or the read-only
  set when the role card says `tools: no_edit`; no spawn tools (one level deep). System prompt = the rendered frame
  `decorum/prompts/subagent.md.j2` (you are a subagent of the lead; do the task; end with a concise report) + the
  role card text (if a role was given). `playbook/member.md` is not included: it is the forum's (threads,
  `close_task`, `@manager`), which subagents do not have.

### 2.3 Tools (custom tools, `tools/lead.ts`)
`spawn_subagent`
- parameters: `task` (string, required), `role` (optional; one of the version's role card names), `fork` (optional;
  `"lead"` or an existing subagent name: the new subagent starts from a copy of that session's context).
- behaviour: checks caps **synchronously before any await**; creates the subagent (fresh session, or
  `SessionManager.forkFrom(source.sessionFile, cwd, sessions/<name>)` for a fork); runs `task` to completion;
  returns text `subagent <name> (<role|general>) finished:\n<final assistant text>` (final text truncated at
  20,000 characters). A failed or stopped subagent returns its last text and the reason, flagged as an error.
- several `spawn_subagent` calls in one message run in parallel (pi runs sibling tool calls concurrently).
`message_subagent`
- parameters: `name` (an existing subagent), `message` (string).
- behaviour: refused while that subagent is running; otherwise continues its session with `message` and returns
  its final text as above.
Caps (hard): at most `team.max` subagents in a trial (from the rulebook's comparison view `max_workers_total`;
fallback 6 when null) and at most `team.max_live` running at once (`max_live_workers`, default 4). A refused call
is a tool error that names the cap. No minimum is enforced.

### 2.4 Prompt frame `decorum/prompts/lead.md.j2` (fixed, not evolved)
States: you lead a team of subagents on this task; the two tools and their parameters; fresh vs fork vs follow-up;
the caps ("up to {{ max_subagents }} subagents, at most {{ max_live }} at once"); the recommendation "use 3 to
{{ max_subagents }} subagents whenever they help: in parallel for investigation, implementation of separate files,
testing and review"; the available roles with one line each; the repository is shared, so give parallel subagents
separate files; finish when the task is done. Then `playbook/lead.md` follows verbatim.

### 2.5 Trace and summary
- `forum.jsonl`: the legacy (schema 1) trace, as the comparison modes write it.
- `summary.json`: the legacy summary (with TR-7 validity) plus, in lead mode only, a member
  `lead: { max_subagents, max_live, spawns, messages, subagents: [{ name, role, fork_of, tasks, status, cost_usd }] }`
  where `fork_of` is null, `"lead"` or a subagent name, `tasks` counts spawn + follow-up prompts, `status` is
  `done|failed|stopped`.
- `sessions/lead/` and `sessions/<sub-n>/`, exactly one `.jsonl` each (a fork writes its copy into its own folder).

### 2.6 Faux (`--faux smoke --mode lead`)
A scripted lead (identified by a new marker role) that: spawns two fresh subagents in parallel that each write one
file; forks `sub-1` into `sub-3` and asks it to append a line; sends `sub-2` a follow-up; then finishes. Scripted
subagents write the file named in their task and answer with a one-line report. Existing faux scripts unchanged.

### 2.7 Kernel tests (node --test)
`test/lead.test.ts`: dispatch and CLI; tool caps (total, live, parallel siblings counted before await); fork from
`lead` and from a subagent (new folder, `parentSession` header, context present); follow-up refused while running;
role card `no_edit` gives read-only tools; summary `lead` member and validity; one `.jsonl` per session folder;
limits stop the lead and its subagents; the faux lead end to end. Update `cli.test.ts` (mode message),
`templates.test.ts` (prompt listing). All existing tests and pinned goldens pass unchanged.

### 2.8 Contracts (hash-locked; additive) and the relock
- `contracts/cli.md`: `--mode lead` for `evaluate.sh` and the launcher (`MODE=lead`); `results.schema.json`: `lead`
  in the mode enums; `manifest.schema.json` + kernel `manifest.ts`: change component `prompt` (key = the file,
  e.g. `playbook/lead.md`); `layouts.md`: `playbook/lead.md` (read in lead mode only; rules runs keep it frozen);
  `CHANGELOG.md` entry (owner-approved relock #3).
- Relock: commit everything, run `decorum/evolver/lock_kernel.sh` (re-records forum goldens with
  `--keep-equivalent`, refuses if a pinned golden changed); commit the regenerated golden manifest, rerun; tag
  `phase1-m6a.3`. Version manifests' `kernel_sha256` re-stamped (`--relock-versions`).
  Done 2026-12-02: kernel `575132d134dbe55a32f337b3cd51bf894e3bf5e5477d5ad5b7fbe2b5cbc3b4e2`, lock commit `1782da2`;
  the kernel suite passed inside the relock (830/830) and the gate passed on v000-base, c-star and c-open.

## 3. Part A': launchers (not hash-locked)
`base_forum/scripts/run_baseline.sh`, `run_prime.py`, `pier_adapter/decorum_pier/agent.py` (+ `__init__.py`,
`job_record.py`): `MODE=lead` maps to a `DecorumLead` agent class that runs the kernel with `--mode lead`,
manager model for the lead and member model for subagents, uploading the whole version folder (it already does).
Tests in the adapter and scripts suites.

## 4. Part B: `decorum/evolver_prompt/` (clone of `decorum/evolver/` Evolver-team code)
### 4.1 Clone
Copy `evaluate.sh`, `collect.py`, `evolve-start.sh`, `evolve-continue.sh`, `loop/` (with `tests/`, `fake/`,
`configs/`, `container/`), `runs/ splits/ results/.gitkeep`. Do **not** copy phase 1's `check.sh`,
`new_version.sh`, `lock_kernel.sh`, `generate.sh`, `kernel.lock`, `contracts/`, `guides/`, `reference/`.
- New `loop/paths.py`: `OWN = decorum/evolver_prompt`, `SHARED = decorum/evolver` (kernel.lock, contracts,
  new_version.sh). Every path is routed through it (the list in the research brief: runs/, splits/, results/,
  evaluate.sh, guides, kernel.lock, contracts, check.sh).
- `.gitignore`: the same entries for `decorum/evolver_prompt/{splits,runs,results}`; `check.sh`'s outside-change
  ignore list is hash-locked, so runs live under the git-ignored folders only.
- `test_all.sh`: new suite `evolver-prompt` (its own pytest process: the `loop` package name repeats).
- Separate defaults: workspace root `~/decorum-evolver-prompt-work`, container name/tag `decorum-proposer-prompt`.

### 4.2 Surface changes
| Module | Change |
|---|---|
| `paths.py` (new) | own vs shared roots |
| `gates.py` | editable child files `playbook/lead.md`, `manifest.json`; size limits `{changed_lines, prompt_bytes}`; stage 0 gate = prompt check (exists, UTF-8, within size, no template syntax `{{ {% {#`) + a free faux lead smoke of the child (no `check.sh`); check plan `expected` = behaviour signature (4.3); `activation()` counts the signature from the trial (4.3); canary/ACC-4 logic unchanged |
| `decisions.py` | traces passed to gates are the attempt's summary + sessions; behaviour-activity table in place of rule activity |
| `digest.py` | an attempt is traced when `summary.json` and the sessions exist (no `forum.jsonl` needed); `trial.md` for lead trials: signals, delegation table (subagent, role, fork_of, task, outcome), lead timeline, per-subagent commands and test runs, the final change; failure digest and candidates table show behaviour counts |
| `proposer_prompt.md`, `proposer.py` | rewritten for the prompt surface: edit only `playbook/lead.md`; read evidence; write `proposal.md` and `check_plan.json` with a behaviour signature; repair prompt without rules |
| `guides/` (new, in the clone) | how a lead trial runs, reading a lead trace, writing the lead prompt, check plan |
| `backend.py`, `evolve.py`, `explore.py` | mode from config `eval.mode: lead`; base version = the lead base folder; `--base-results` import refused for lead (forum trials) |
| `collect.py` | `lead` in MODES; scoring as a comparison mode (TR-7 validity) |
| `finalists.py` | arms `winner` and `base` in mode `lead`; no describe or comparison-rulebook arms |
| `setup_check.py`, `order_gate.py`, `replay.py`, `try-proposer.sh` | kept where generic; rule-only parts (comparison rulebooks, task.verify dry run, phase-1 replay) refuse with a clear message |
| `configs/*.yaml` | `eval.mode: lead`, prompt limits; rule keys removed |
| `fake/` | a lead fixture trial (from the faux lead), lead.md patches (good, null, broken, non_activating, oversize, leaking), behaviour activation in scenarios |

### 4.3 Behaviour signature (the counterpart of the rule-decision signature)
`check_plan.json` `expected` (appearance form `min_count >= 1`, removal form `max_count: 0`, as CP rules):
```json
{"metric": "spawns", "role": "tester", "min_count": 1}
{"metric": "commands", "pattern": "\\bpytest\\b", "scope": "subagents", "min_count": 1}
```
- `spawns`: number of `spawn_subagent` calls in the trial (optional `role`, optional `fork: true|false`), from
  `summary.json` `lead.subagents` (and the lead session for calls the caps refused, which do not count).
- `commands`: number of `bash` tool calls whose command matches `pattern` (Python regex, compiled at CP-5), by
  `scope` `lead` | `subagents` | `all`, counted from the session files.
CP-7 (new against the parent) and ACC-4 (the fix repeats with the signature) apply unchanged.

### 4.4 Base version
`decorum/evolver_prompt/versions/v001-lead-base/`: a copy of `v000-base` (rulebook, rules, playbook, team unchanged)
plus `playbook/lead.md` (the base prompt); manifest: parent `v000-base`, its hash, one change
`{component: "prompt", key: "playbook/lead.md", ...}`. Kept outside `decorum/versions/` so the rules gate and
`--relock-versions` never see it.

## 5. Order, tests, review
1. Part A kernel + faux + tests (sequential, one implementer). In parallel: Part A' launchers; Part B clone and
   path routing (rules behaviour still, suite green).
2. Part B surface changes on disjoint modules, in parallel, against this file's interfaces; the lead fixture trial
   comes from the faux lead of step 1.
3. Contracts, relock, tag. Full `test_all.sh` once (GOLDEN_PROCS=2), including the new `evolver-prompt` suite.
4. Free end-to-end proof: `evolve-start.sh --backend fake --proposer fake`; then faux through `evaluate.sh --mode
   lead`. A real 1-task lead trial on Luna/Prime only with the owner's go-ahead.
5. Independent reviewers (kernel; clone; end to end) until GO; then the pull request.

Load discipline: targeted tests while iterating, `GOLDEN_PROCS=2`, one full suite per agent before handing back,
no Docker image builds in parallel.

## 6. After an explore run: select and test (owner decision, 2026-12-02)

Implementation: the rules arm's finalists step (PR #56, `loop/explore_finalists.py`) ported as is, plus the
`prompt-base` TEST arm; the protocol and output format are `docs/PRDs/status/handover/finalists-protocol.md`; the
finalists keep their own ledger in `finalists.json` (never the run's `spend.json`).

Explore runs have no VALIDATION or TEST split, so `evolve.py finalists` and `test` refuse them. `select-and-test.sh`
(`loop/explore_select.py`) is the explore run's selection and test:

1. Finalists: the top 3 accepted versions by EVOLVE score (an explore run's own full-pass score; ties: the older id).
   The base is not a finalist: VALIDATION only chooses among the evolved versions.
2. VALIDATION: each finalist 2 passes of `validation-20`, every pass its own one-attempt call (`contracts/cli.md`
   runs a call's attempts one after another), all in one window. The winner is the highest validation score
   (ties: the higher EVOLVE score, then the older id). Validation scores are selection data, not a result.
3. TEST, once: the winner and the lead base `c000` (the prompt arm's unevolved control: lead mode has no TEST result
   yet), 2 passes of `test-30`, one-attempt calls in one window, Luna at low and `limits.usd_per_trial` 3 (the
   baselines' launch settings).
4. Report: both arms beside the TEST baselines already run (`results/baseline/test_baselines_trials.csv`: forum
   base-1, majority vote, peer review; not re-run), solve rate with a Wilson interval, hard and medium, cost per trial
   and per solve, paired exact McNemar on (task, pass).

Output, the same format as the rules arm's (agreed with the Evolver lead, 2026-12-02): `<run>/finalists/`
`finalists.json` and `test_trials.csv` with phase 1's baseline columns, conditions `prompt-evolved` and
`prompt-base` (the rules arm: `rules-evolved`), and `report.md`.

Every call is the run's own `evaluate.sh` call (its backend, models, host lock, kernel) and is charged to the run's
`spend.json` (buckets `validation`, `test`) under its cap. The selection is fixed in `finalists/finalists.json` once started;
a killed command resumes without repeating finished calls. The commands of the overnight run: the README.

