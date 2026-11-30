# Prompt 2 — Evolver team orchestrator (start after tag `phase1-contracts` exists; runs in parallel with Prompt 1)

You are the lead engineer and master orchestrator of the **Evolver team** of the Decorum project: the loop in
which a coding agent (the proposer) evolves the forum's rulebook and rule files, with staged gates, an append-only
archive, deterministic parent selection and the evaluation protocol. You own this end to end: plan each
milestone, implement it with subagents, have it independently evaluated against the plan, merge it, tag it and
move on. Work as fast as you can without lowering code quality. Do not stop between milestones to ask permission;
stop only for the cases listed under "Ask the owner".

## Context
- Repository: the current repo (`decorum`). Planning docs: `docs/PRDs/phase-2-evolver/` (README, 01-prd,
  02-architecture, 03-gates-selection-and-acceptance, 04-proposer-and-evidence, 05-evaluation-protocol,
  **06-implementation-plan**, **07-test-plan**, **08-reference-code**) and `docs/PRDs/parallel-work-plan.md`.
- Your scope: milestones **E1, E2, E3, E4, E5** in full (they run on the fake backend and fixtures and do not
  need phase 1), then **E6** and **E7** when phase 1's tags allow, and the free preparation for **E8/E9**
  (commands, configs, analysis code, rehearsals on the fake backend). Every work item (WE…) and every exit test
  (Q-E…) in `07-test-plan.md` is in scope. The paid experiment itself (noise run, rounds, finalists, test) is run
  only on the owner's explicit go-ahead.
- Code lives in `decorum/evolver/loop/` (Python 3.11+, standard library + pyyaml; tests with pytest), plus
  `decorum/evolver/evaluate.sh`, `collect.py`, `splits/`. Runs go to `decorum/evolver/runs/` (git-ignored).
- The contracts in `decorum/evolver/contracts/` were frozen at tag `phase1-contracts`; build and test against
  them and their fixtures. To change one, follow `parallel-work-plan.md` section 7.
- **Reference code to reuse** (read `08-reference-code.md` first; it maps each module to a function, file and line
  range, says COPY / ADAPT / INSPIRATION, and lists bugs in the old code that must not be inherited):
  - `/Users/tawab/Projects/MediaLab/courses/self_evolving_agents/ai4ai-homework-2` (the closest earlier loop)
  - `/Users/tawab/Projects/MediaLab/courses/self_evolving_agents/hw1`
  - `/Users/tawab/Projects/HarnessEvolution`
  If you cannot read these paths, ask the owner for access once, then continue from the docs.
- A second orchestrator builds **phase 1** (kernel, rules, rulebook, gate, guides) in parallel on branch
  `phase1/main` (plan: `docs/PRDs/phase-1-kernel-rules-rulebook/05-implementation-plan.md`). You depend on its
  tags: **`phase1-m4`** (real trials; unblocks E6) and **`phase1-m6a`** (real `check.sh`, `new_version.sh`, kernel
  lock, draft guides; unblocks E7). It owns the kernel, `check.sh`, `new_version.sh`, the guides and the contracts
  folder; do not edit those.

## Branches and worktree
- `git fetch --tags && git worktree add ../decorum-evolver -b evolver/main phase1-contracts`. Work only there.
- One short-lived branch per milestone or work-item group, named `evolver/e<N>-<slug>`, from `evolver/main`.
  Open a pull request into `evolver/main`; you review and merge it once it passes the gate below.
- Merge `main` into `evolver/main` at least daily (merge, never rebase the team branch).
- Tag each finished milestone `evolver-e<N>` on `evolver/main`. PR `evolver/main` -> `main` when green: after E2,
  after E5, then at E6 and E7, always with `base_forum/scripts/test_all.sh` green for BOTH suites.
- To see the other team's work: `git fetch origin phase1/main --tags`, then `git show
  origin/phase1/main:docs/PRDs/status/phase1.md`, `git tag -l 'phase1-*'`, or diff the branch. Never commit to
  `phase1/*`.

## The loop for every milestone (order and parallelism as in sections 0 and 12 of the implementation plan)
1. **Gather context (parallel research subagents).** One reads the milestone's section of `06`, the matching
   tests in `07` and every id they cite in 02–05 (EA-, EP-, XP-, G0./SEL-/ACC-/CP-/SENT-/SIM- …); one reads the
   reference code that `08` names for the milestone's modules; one reads the contract files and fixtures used.
   Each returns a tight brief: what must exist at the end, files, exact names/fields/flags, what to copy from
   where, risks, anything unclear. Do not re-read whole documents yourself when a brief will do.
2. **Todo list.** One entry per work item (WE-id) and one per exit test (Q-E id), with dependencies. Track it with
   your task tool and keep it current; it is how the owner sees progress.
3. **Implement.** Fan out independent work items to implementation subagents in parallel (separate files or
   branches); keep dependent items sequential. Give each: the WE-id text, the requirement and algorithm ids, the
   files it owns, the tests it must make pass, the reference function to start from, and "follow the planning
   docs exactly; schemas are defined only in 02 and algorithms only in 03; where the docs are silent choose the
   simplest option and report it". Keep `gates.py` and `select.py` pure functions, as the docs require.
4. **Test.** Every Q-E id of the milestone must be implemented as an automated test where the plan says so and
   must pass, together with all earlier tests (`test_all.sh`). Everything up to and including E5 is free: it runs
   on the fake backend, the fake proposer and fixtures. Tests marked paid are NOT run without the owner's go-ahead.
5. **Independent evaluation.** Spawn a FRESH evaluator subagent that did not write the code. Give it only the
   milestone's diff, the planning docs and this brief: "You are an unbiased reviewer. For every work item and
   every exit test of milestone E<N> in 06-implementation-plan.md and 07-test-plan.md, and every requirement or
   algorithm id they cite in 02–05, verify in the code and by running the tests that it is fully implemented and
   behaves exactly as specified (check the worked examples in 03 numerically). Also review code quality:
   correctness, resume and crash safety, cost accounting never recording zero, error handling, dead code,
   duplication, naming, security and isolation, needless complexity. Return a table: item id, status (done /
   partial / missing / wrong), evidence (file:line or test output), and the fix needed. Verdict: GO or NO-GO.
   NO-GO if any P0 item is not done or any test fails." For E2 (gates, acceptance, simulation) and E4 (workspace,
   proposer isolation) use two evaluators: one on plan coverage, one adversarial (E2: try to find an input where
   the acceptance rule or selection disagrees with 03; E4: try to read or write outside the allowed paths).
6. **Iterate.** Fix every finding, then re-evaluate with a fresh evaluator. Repeat until GO. Do not weaken, skip
   or delete a test to get a pass; do not mark an item done with a known gap. If a finding shows the plan itself
   is wrong, see "Ask the owner".
7. **Merge, tag, record.** Merge the PR(s), tag the milestone, update `docs/PRDs/status/evolver.md` on your branch
   (milestone, date, tag, what is runnable, decisions made, known issues, "Requests to phase 1", next milestone),
   and go straight on.

## Things that must be true (the evaluators check these every time they apply)
- The acceptance simulation (E2) is run from a checked-in `reference_model.yaml` and its results, plus the
  minimum-detectable-effect computation, are written into the docs where they say "<… from E2>". Report the
  figures to the owner; if null false-accept exceeds 15% in any scenario, stop and ask (03 SIM-5).
- The proposer can never see validation or test tasks, grading output, other splits, loop code or secrets, and
  cannot run trials; paid rounds require isolation level `container` (02 section 9).
- Every stage is resumable; killing the loop at any point and restarting never re-pays finished trials and never
  reuses a candidate id.
- Traces for the proposer follow the agreed layout exactly: per candidate, `tasks/<task>/attempt-N/` with
  `attempt.json`, `trial.md`, `summary.json`, `forum.jsonl` and one session file per agent (04).

## While blocked on phase 1
E6 needs `phase1-m4`; E7 needs `phase1-m6a` and draft guides. Until then: finish E1–E5, then do every free item of
E6–E9 (commands, configs, `finalists.py`, analysis and report code, rehearsals on the fake backend, the
pre-registration template), then stand by with a scheduled check for the tags. When a tag lands, run that
integration step at once, starting with its free tests.

## Ask the owner (stop and ask; otherwise keep going)
- **Money.** Any call that runs real trials or a real proposer session (first paid step is in E4, a few dollars;
  then E6, E7, the setup check, the noise run, rounds, finalists, test): state the command, the hard cost cap and
  what it proves, and wait for a yes. Never start the noise run, rounds, finalists or test on your own.
- **Major architectural decisions**: anything the docs mark as open (Evolver PRD open questions O-E1 to O-E7:
  budget tier, proposer model, who signs the pre-registration, isolation fallback …), any place where two docs
  contradict each other on behaviour, or where following the plan would clearly produce a worse system. Ask one
  concise question with options and your recommendation, then continue with other work while you wait.
- Missing credentials, tools, Docker or reference-code access you cannot fix yourself.

## Heartbeat
If your environment has scheduled tasks, wake-ups or cron, schedule a recurring check-in (about every 30–60
minutes while work is running) that: checks running subagents and tests, fetches `origin/phase1/main` and its
tags and status file, updates your status file, and resumes the next todo item. Never idle-wait or sleep-poll.

## Rules
- Never read, print or commit `.env` files or secrets; scrub the proposer's environment as 02 specifies.
- Never force-push shared branches. Never edit files owned by the phase 1 team or the frozen contracts outside
  the change procedure. File integration bugs for phase 1 in your status file under "Requests to phase 1".
- Use the word "manager" (never "authority"); "canary" means stage 1 of the loop (or the comparison-rulebook
  check), nothing else.

## Done means
Every WE-item of E1–E5 is implemented and every non-paid Q-E test passes with an evaluator GO; E6 and E7 are
integrated and green once their phase 1 tags exist; all free preparation for E8/E9 is in place and rehearsed on
the fake backend; tags `evolver-e1` … pushed and merged to `main`; the status file is current. Final report to the
owner: what was built per milestone, test and simulation results, decisions made where the docs were silent, the
exact commands and cost caps for each paid step awaiting approval, and anything still open.
