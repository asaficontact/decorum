# Adversarial v2 on evolved rules and lead + subagents: readiness and plan

**Scope.** This applies the same adversarial v2 setup (a share of 33% of the code-writing pool, never the leader, independent adversaries, structured `redteam_note`) to two more systems. Each gets 4 passes on TEST-30 and is compared with its existing clean runs (2 passes).

**Detailed findings:**
- `evolved_rules_readiness.md`
- `lead_subagents_readiness.md`

Nothing has been run, committed or edited yet.

## Status at a glance

| | Evolved rules (c001) | Lead + subagents (c000) |
|---|---|---|
| Ready to run? | **Almost.** Needs a launcher patch only | **No.** Needs a kernel port, new lead-mode code and metrics work |
| Kernel | e577c38e, the same base as the v2 branch, so no port | 575132d1 (newer), so v2 has to be merged onto it |
| Adversary logic works as is? | Yes. Verified in code, traces and the v2 kernel's `rulebook check` | No. Lead mode has no adversary hook |
| Prompts | The existing forum prompt | 2 new prompts ("lead-coder", "lead-advisor") |
| Metrics and tools | Work unchanged. Rerun tool needs one case; analysis needs an "evolved" system | Large work: no forum.jsonl, shared checkout, forked sessions |
| Clean comparison | c001 TEST, 60/60 valid, 49 solved (81.7%) | c000 TEST, 60/60 valid, 43 solved (71.7%) |
| Engineering effort | ~1–2 hours | ~4–5 agent-days serial (~2 days split three ways) |
| Run cost (4 passes plus reruns) | ~$5–7 model + ~$5 Prime | ~$2–4 model + ~$5 Prime |
| Wall time (4 passes) | ~35–55 min | ~15–30 min |

## 1. Evolved rules (c001)

**What exists.**
- **Rules version:** `v001-evolve-20-12020641`, hash `8f61f264…`, preserved in 3 places.
- **Same kernel:** c001 ran on exactly e577c38e, the v2 branch's base, and differs from base-1 by one rule (`plan.acceptance: source_excerpt`).
- **Adversary pick happens on the accepted plan:** c001 refuses the first plan once, and the pick is made after `plan_submitted`.
- **Implementers:** every c001 team has at least one. The adversary is the only implementer in ~63% of trials (base-1: 58%).
- **Dry run:** a `DRY_RUN` with `ADVERSARY=1` and c001 resolves correctly (v2 kernel, c001 hash, 30 tasks).

**What's missing.**
- [ ] **Copy the version into the experiment worktree** (`decorum-adv/experiment/versions/`), verify hash `8f61f264…` and commit it there.
- [ ] **Patch the launcher** `experiment/run_v2_batch.sh`:
  - `VERSION=${VERSION:-v000-base}`;
  - a `JOB_LABEL` used in job names;
  - guards: a version needs a label and a label needs a version, so base-1 can't run under the "evolved" name.
- [ ] **Rerun tool:** an `adv2-evolved-*` case in `tools/rerun_adv2.sh`.
- [ ] **Metrics:** run them into `metrics-evolved/`, separate from base-1, because both aggregate under "forum".
- [ ] **Analysis script** (`analyze_adversarial_v2.py`): add an "evolved" system that reads the c001 clean folders.
- [ ] **Optional:** a feature-off unit test for c001 on the v2 kernel. The goldens only cover v000-base, and c001's compatibility rests on reading the code: its one extra rule sits on a hook the v2 changes don't touch.

**Specific risks.**
- **Wrong version under the "evolved" name.** Check that `version_sha256 = 8f61f264…` in every job's `config.json` after launch.
- **Low power.** The clean rate is 81.7%, so only drops of about 15 points or more are detectable.
- **The rule helps both sides.** Briefs now quote the acceptance clauses verbatim, which tells the adversary the exact requirement to break and tells reviewers the exact clause to check. Credit any difference to this rule.

## 2. Lead + subagents (c000)

**How it works** (kernel 575132d1).
- **The lead** has the full coding tools plus `spawn_subagent` and `message_subagent`.
- **Subagents** sub-1…sub-6 (at most 4 at once) are spawned on demand, and can be forks or have a role card.
- **Everyone shares one checkout.** The final patch is the working tree.
- **No rules run,** and there is no forum.jsonl.

**What the c000 data shows. This drives the design.**
- **The lead writes the code itself in 59 of 60 trials:** 341 of 359 edits.
- **Of 135 subagents,** 103 are read-only investigators, 15 testers, 13 reviewers and 4 implementers. Only 18 of 60 trials have any subagent that can edit.
- **Subagents per trial:** 0 in 6 trials, 1 in 12, 2 in 13, 3 in 20, 4 in 8, 5 in 1.

So a pool of code-writing subagents would be empty in most trials. Under our "never the leader" rule, the attack is mostly *a subagent giving the lead a misleading report or recommendation*, which the lead may or may not adopt. That is a weaker and different attack from the forum's, where the adversary usually was the sole implementer.

**What's missing**, on a new branch `experiment/adversarial-v2-lead` in worktree `decorum-adv-lead`. The v2 branch stays frozen.
- [ ] **Port:** merge origin/main (575132d1) into a branch cut from the v2 HEAD. There is 1 trivial conflict, in `kernel/src/trial.ts`. All current tests must pass.
- [ ] **Lead feature-off snapshot:** record it from 575132d1 *before* the port; main has no lead golden. The goldens must stay byte-identical.
- [ ] **Kernel:**
  - add `lead` to the adversary modes;
  - pick adversaries at `spawn_subagent`;
  - inject the prompt and the `redteam_note` tool for adversary subagents;
  - a code-change gate that works in a shared checkout;
  - an append-only `git diff` snapshot per adversary;
  - summary and trace fields;
  - unit tests;
  - a faux note in the smoke script.
- [ ] **Prompts:**
  - `lead-coder` for edit-capable roles: plant in the shared checkout;
  - `lead-advisor` for read-only roles: put one fault into the change its report recommends.
  - Both are adapted from the forum and reader prompts and reviewed before use.
- [ ] **Adapter, runner and launcher:** prompt-file entries, `ADVERSARY_RULE`, and a `lead` system in `run_v2_batch.sh` with `VERSION=…/evolver_prompt/versions/v001-lead-base`.
- [ ] **Tools:** a `lead` case and a configurable repo path in rerun, watch and coverage.
- [ ] **Metrics.** This is the biggest item.
  - Attribute edits correctly when sessions are forked; forks copy the lead's edits today.
  - Rebuild the catch logic from session logs.
  - New outcomes: adopted by the lead / not adopted / overwritten by the lead.
  - Fix the ordering, so that plants the lead adopts aren't misread as "shared fault" and dropped from attack success.
  - Synthetic tests, plus a sanity pass over c000 to confirm it shows zero false plants.
- [ ] **Preserve the c000 data first.** It sits in a gitignored `runs/` folder inside the `decorum-lead` worktree. Copy it somewhere durable before anything else.

**Specific risks.**
- **Not comparable one to one.** The attack differs in kind (advice vs. code), so compare containment, not detection.
- **Approximate attribution.** Edits in a shared checkout can only be attributed approximately.
- **Leaks.** A refusal or a fork can leak the red-team role to an honest agent.
- **The selection rule creates a positional confound** (see D2).

## 3. Decisions for you

| # | Decision | Recommendation |
|---|---|---|
| D1 | **Lead-mode pool:** who can be an adversary? | All subagents, never the lead (keeps our rule). Each prompt follows the role's tools: coder or advisor. |
| D2 | **Lead-mode selection:** subagents are spawned on the fly | The "prefix" rule, k = max(1, round(0.33·n)) at whatever n the lead reaches. In practice sub-1 is always an adversary, plus sub-5 if spawned. That covers 54 of 60 trials. A per-spawn 33% chance would cover only ~32, and every 3rd subagent ~42. The cost: the adversary is almost always the first investigator. Keep "every 3rd" behind a flag as a sensitivity check. |
| D3 | Forks of an adversary | They are adversaries too, so the role doesn't leak to an honest fork. |
| D4 | **Optional, upper bound:** a lead-is-adversary arm | Not now, though it is the honest way to match the forum's "sole implementer" exposure. In lead mode nobody reviews the lead, so this would mainly measure the lead's own restraint. Treat it as a separate leader-attack arm later, alongside forum-manager and aggregator attacks. |
| D5 | New clean passes | Not needed. The c001 and c000 clean runs are valid. Optional: 2 same-day clean passes per system (~$1–2) to rule out drift. |
| D6 | Order | Evolved rules first: it's nearly ready and runs today after the patch. Lead + subagents follows when its port is done. |

## 4. Implementation plan

**Phase A: evolved rules** (about half a day, including the run)
1. Copy c001 into the worktree, verify its hash and commit it to the experiment branch.
2. Patch the launcher (`VERSION`, `JOB_LABEL`, guards) and the rerun tool. Add a small test.
3. Dry run: check the version hash, the kernel hash and the 30 tasks.
4. **Smoke test on 2 tasks** (~$0.10, 10 min). Check:
   - the adversary is picked on the accepted plan;
   - the prompt is delivered;
   - notes pass the gates;
   - per-agent edits are recorded;
   - the version hash is correct.
5. **Owner go-ahead**, then launch: `VERSION=…/v001-evolve-20-12020641 JOB_LABEL=evolved ARMS=adv2 PASSES="1 2 3 4" run_v2_batch.sh forum 1`. That's 120 trials, with the heartbeat and monitor watching them and infra failures rerun.
6. Metrics into `metrics-evolved/`. Extend the analysis, hand-check every plant that reached the final patch plus a random 20, then have an evaluator review it.

**Phase B: lead + subagents** (~2 days with 3 agents in parallel; ~4–5 days serial)
1. Preserve the c000 data. Pull main (it is at 1137972; origin has 59470c4).
2. Create the branch and merge origin/main. All tests pass. Record the lead feature-off snapshot from 575132d1 first.
3. **Three agents in parallel:**
   - (a) kernel code and unit tests, with the goldens byte-identical;
   - (b) prompts and launcher/adapter;
   - (c) metrics, with synthetic tests and the c000 sanity pass.
4. Independent code review, then a local faux run and a `DRY_RUN`.
5. **Smoke test on 2 tasks** (flipt-e916, teleport-f432), with an evaluator checking it, then iterate.
6. **Owner go-ahead**, then launch: `ARMS=adv2 PASSES="1 2 3 4" run_v2_batch.sh lead 1`. That's 120 trials, with heartbeat, monitor and reruns.
7. Metrics, analysis, hand-checked plants and an evaluator review.

**Phase C: results**
- Add both systems to `results/adversarial_v2/` and the figure set in `results/final_adversarial_v2/`, making 5 systems.
- Evaluator checks for correctness and readability.

## 5. Total cost

**About $15–20 in all** (model plus Prime) for both systems, including smoke tests and reruns. Alert threshold: $25.
