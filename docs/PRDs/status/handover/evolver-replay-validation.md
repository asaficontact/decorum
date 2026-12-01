# Evolver validation on phase 1's base-1 results (2026-12-01)

The experiment is on hold (owner, 2026-12-01). This note records how the Evolver was tested end to end on real data
instead: phase 1's base-1 run of `v000-base` on the October hard-20 set (14/18 valid passed) was replayed into one
proposer round with `decorum/evolver/try-proposer.sh`, a real `gpt-6.2-sol` session (Codex CLI 0.170, isolation level
`container`) proposed a change, phase 1's real gate checked it, and three independent LLM judges (Claude Opus, Fable,
Sonnet; lenses: coordination, engineering practice, adversarial/statistics) reviewed each proposal blind. The judges
could read the hidden-test output; the proposer could not (by design).

## Runs

| Run | Prompt | Proposal | Cost / time | Gate | Judges (Opus / Fable / Sonnet) |
|---|---|---|---|---|---|
| 0 | v2 | none: Codex sent no API key (401) | $0 real | - | - |
| 1 | v2 (expert-reviewed rewrite) | `task.start: tester_after_active_deps`: hold testers while prerequisites are worked | $1.09 / 152 s | pass (1 rule, 1 key, 19 lines) | neutral / neutral / neutral |
| 2 | v3 (+ per-failure cause analysis, discrimination counts) | `task.review_probe`: one-time refusal of a reviewer's first close asking for an expected/observed probe | $1.93 / 226 s | pass (1, 1, 36) | likely improvement (marginal) / neutral / neutral |
| 3 | v4 (+ requirement chain: issue → brief → change → checks) + final change per trial in evidence | `plan.contract`: guide line + trial.start notice asking the manager to keep the issue's contract in briefs | $2.57 / 251 s | pass (1, 1, 25) | neutral / neutral (leaning +) / neutral |

Total proposer spend $5.59. Every proposal was small, generic (no task leakage), well tested and passed stage 0.

## What the judges established (hidden tests)

- The 4 base-1 failures: ansible-b748 (the manager's brief added outer MIME headers the issue never asked for),
  ansible-de5858 (the brief replaced "read the configured default at init time" with the import-time constant
  `C.GALAXY_CACHE_DIR`), element-web-f0359a (an extra `null` argument), element-web-ecfd17 (a 31-minute hung manager
  call, K-2; fixed in phase1-m6a.2). Two of the three planned failures are the manager's brief narrowing or
  substituting an issue requirement; members never see the issue text, so every downstream check inherited it.
- Run 3 found that root cause from the evidence alone (fully for b748, as a class for de5858). Runs 1–2 stopped at
  correlations.
- No proposal was judged harmful; none was judged a clear improvement. Run 3's lever was too weak (advice only) and
  mistimed: a trial.start notice reaches the manager only after it has submitted its plan.
- With one attempt per task, LLM judges cannot tell a few points from noise; a pass-rate difference needs roughly 40+
  trials per arm. Real acceptance needs the canary/full trials of the protocol.

## Changes made because of this test

- Proposer prompt v2 → v5: goal (unseen tasks) and how candidates are judged; commands that work in the workspace;
  per-failure cause analysis through the requirement chain; discrimination counts; act at the first divergence;
  timing (mechanism must reach the agent before the decision); falsifiable check plans; enforced over advisory levers.
- Evidence: each attempt now has `changes.md` and a "Final change" section (the team's final code change, from
  phase 1's new `agent/final.diff` when present, otherwise reconstructed from the sessions).
- Proposer: Codex CLI with `gpt-6.2-sol` (`CODEX_API_KEY` inside the session), live cost meter from Codex's rollout
  files with tamper detection, time-based upper bound when usage is unreadable, kernel `node_modules` mounted in the
  workspace, `/work/tmp` on a tmpfs (Docker Desktop virtiofs chmod bug), plugins/sub-agents/web search off.
- Size limits 3 rule files / 5 rulebook keys / 400 changed lines (owner decision).

## Open design questions for the experiment discussion

- Role cards, playbook and prompts are frozen for the proposer (EP-1, G0.4). The diagnosed failure class (the brief
  narrows the issue) would be easiest to fix there (e.g. "quote requirements verbatim in briefs"); allowing it needs a
  spec change.
- The judges' consistent suggestions for the next proposal: refuse the manager's first `plan.submit` once and ask it to
  mark each brief line as "requirement" or "my design"; paste the issue's requirement text into verifier/reviewer
  briefs; `task.start: deps_done` for reviewers (phase 1's R-1).

## How to run it yourself

From a clean checkout of `evolver/main` (Node 22.18+ first on PATH, Docker running):

    decorum/evolver/try-proposer.sh                                   # free: fake proposer, ~20 s
    decorum/evolver/try-proposer.sh --proposer stub-container          # free: real container path, no model call
    decorum/evolver/try-proposer.sh --proposer codex --max-cost-usd 10 --timeout-sec 900   # paid: ~$1–3, ~3–5 min

The paid run reads `OPENAI_API_KEY` by name from `base_forum/.env` (or the main checkout's). The report path is the
last line printed: `report.md` (what changed, the proposer's rationale, gate result, cost), `candidate.diff`, and the
evidence the proposer saw. Usage notes: `docs/PRDs/status/handover/try-proposer.md`.
