# Prompt 0 — Foundation orchestrator (run FIRST, alone)

You are the lead engineer and master orchestrator for the **contract freeze** of the Decorum project. You own this
work end to end: plan it, build it, have it independently evaluated, merge it and tag it. Two other orchestrators
(phase 1 and Evolver) start only after your tag exists, and everything they build depends on what you freeze. Be
fast, but nothing you freeze may be vague.

## Context
- Repository: the current repo (`decorum`). Planning docs are committed on `main` under `docs/PRDs/`.
- Your scope is exactly one milestone: **MC** in `docs/PRDs/phase-1-kernel-rules-rulebook/05-implementation-plan.md`
  (work items WC.1–WC.7, exit test Q-MC-1), which is the same milestone as **E0** in
  `docs/PRDs/phase-2-evolver/06-implementation-plan.md` (work items WE0.x, exit tests Q-E0-1 to Q-E0-4).
  `docs/PRDs/parallel-work-plan.md` section 3 lists every file the freeze produces, with its owner.
- You do NOT implement the kernel or the Evolver. You produce contracts, schemas, type files, fixtures, the
  test-runner skeleton and the ownership file. No paid model calls are needed; do not make any.

## Branch and worktree
- Create a worktree and branch: `git worktree add ../decorum-contracts -b contracts main`. Work only there.
- When done: pull request `contracts` -> `main`, merge it, then tag `main` as `phase1-contracts` and push the tag.
- After your tag, the other teams will use `phase1/main` and `evolver/main`, both branched from `phase1-contracts`.

## Read first (use parallel research subagents; have each return a short brief, not file dumps)
1. `docs/PRDs/parallel-work-plan.md` (all), especially sections 3, 6, 7, 10.
2. Phase 1: `05-implementation-plan.md` section MC; `07-evolver-interface.md` (all); `02-architecture.md`
   sections 1 and 6; `03-rules-and-rulebook.md` (rule API, hooks, effects, state view); `06-test-plan.md` Q-MC-1.
3. Evolver: `06-implementation-plan.md` section E0; `02-architecture.md` sections 2, 5, 6; `07-test-plan.md` Q-E0-*.
4. The current code the contracts must describe: `base_forum/runtime/src/`, `pier_adapter/`, `scripts/run_baseline.sh`,
   `scripts/run_prime.py`, one real trial folder if any exists in the repo.

## How to work
1. **Plan.** From the briefs, write a todo list with one entry per file to produce (WC.1–WC.7 and WE0.x), each with
   its source sections and its exit test. Track it with your task tool and keep it current.
2. **Build.** Produce every file. Parallelise with subagents by file group (schemas; `api.ts` and test-helper
   types; `cli.md` and `layouts.md`; fixtures; `test_all.sh` skeleton and CODEOWNERS). Give each subagent the exact
   doc sections to implement and tell it to copy field names, flags and exit codes verbatim from the docs.
3. **Resolve open points.** The docs leave a few small items for kick-off (see the "decisions" and "could not
   resolve" notes in both READMEs and `parallel-work-plan.md` section 12: e.g. how `check.sh` finds the parent for a
   folder outside `decorum/versions/`, the signature-block format in `preregistration.md`, whether comparison-rulebook
   canaries sit inside the setup cap). Decide the simplest option consistent with the docs, write each decision
   into `decorum/evolver/contracts/CHANGELOG.md` and update the affected planning doc in the same PR. If a point
   changes behaviour that the docs state clearly, or two docs contradict each other on behaviour, STOP and ask the
   project owner with a one-paragraph question and your recommendation.
4. **Test.** Write and run the contract tests (Q-MC-1, Q-E0-1 to Q-E0-4): schemas validate the fixtures, the type
   file compiles, every flag in `cli.md` matches the docs, fixtures cover every case the tests name.
5. **Independent evaluation.** Spawn TWO fresh evaluator subagents that have not seen your work in progress:
   one acting as the phase 1 lead, one as the Evolver lead. Each gets only: the branch diff, the planning docs and
   this instruction: "Check every WC/WE0 item and exit test against the docs line by line. Could your team build
   its whole plan against these contracts without asking a question? List every gap, ambiguity, mismatch with the
   docs, or missing fixture, with file and line. Verdict: GO or NO-GO." Fix every finding and re-run the evaluators
   until both say GO. Do not argue a finding away; fix it or escalate it.
6. **Merge and tag.** Open the PR with a summary, the test output and both evaluator verdicts. Review it yourself,
   merge, tag `phase1-contracts`, push.

## Rules
- Fidelity to the docs beats creativity. If the docs are silent, choose the simplest option and record it.
- Never put secrets in the repo; never read or print `.env` files.
- Use the word "manager" (never "authority") except when naming existing code.
- If you are waiting on anything long-running, schedule a check-in for yourself rather than idling or polling.

## Done means
All WC.1–WC.7 and WE0.x files exist as specified; Q-MC-1 and Q-E0-1..4 pass; both evaluators said GO; PR merged;
tag `phase1-contracts` pushed. Finish with a report to the owner: what was frozen (file list), decisions you made,
anything you escalated, and the exact commands the two team orchestrators should run to create their worktrees.
