# Contract notes: candidates for the next contract round

Items found while building against the frozen contracts (`decorum/evolver/contracts/`, tag `phase1-contracts`). None
is a change yet; each goes through `contracts/CHANGELOG.md` "How a contract changes" if it is taken up. The
sections after the list are notes that later documents (the pre-registration checklist of `phase-2-evolver/05`
section 18, the guides, phase 1's `new_version.sh`) must pick up.

- `cli.md` 5.3 ("What `<out>` holds") lists `results.json`, `evaluate.log` and `jobs/<job>/`. `evaluate.sh` (E5)
  also keeps two transient files there: `.evaluate.lock` (held for the whole call, so two calls cannot share an out
  folder; removed when the call ends) and `launcher.json` (the running launcher's process group id and start time,
  so a `--resume` after a SIGKILL can end an orphaned launcher; removed when the job ends). Candidate: name both in
  5.3. Source: E5 review rounds 1 and 2; `docs/PRDs/status/handover/WE5.8-evaluate-text.md`.
- `new_version.sh` (phase 1, `phase1-m6a`; `cli.md` section 2) runs on the host, inside the proposer's exported
  workspace, over a parent folder copied from the archive of an earlier session (E4, `02` section 6.1). Requirement to
  pass to phase 1: it must copy regular files and folders only, never follow or create a link, never read or run
  configuration found in the tree (no git, no `.gitattributes`, no `node_modules` scripts), and refuse a parent that
  holds anything else. Source: E4 adversarial review round 2.

## Accepting an isolation level weaker than `container` (E4; `02` EA-48)

A paid round starts at a measured `isolation_level` other than `container` only when both hold:

1. `config.yaml` sets `proposer.isolation_accepted: true` (and `proposer.isolation_level` to that level or weaker);
2. `preregistration.md` holds the owner's written acceptance as one line of its own, naming the level:

   ```
   isolation_level_accepted: host_user
   ```

`loop/proposer.py` `isolation_refusal` checks both; otherwise the host exits 2 before the session.
`container_open_net` is refused for paid rounds even with this acceptance until a probe shows that its fallback,
the CLI's shell sandbox, can start inside the hardened container (unverified at E4). At `host_user` the session runs
as the operator and the host cannot guarantee that none of its processes outlives it. Rounds on `fake` and `faux`
are never refused.

## Proposer spend (E4; `02` EA-23, EA-25, EA-32 h)

- A session can only raise its recorded cost: the charge is the largest of every `result` event's `total_cost_usd`
  and the token usage priced with `proposer.prices` (each message id at its largest usage); when the session did not
  end with its own final `result` (timeout, kill, crash, a voided session), `proposer.fallback_cost_usd` is a floor.
  `result-N.json` `cost_source` names the signal that set the charge (`cli`, `tokens`, `estimate`).
- With Claude Code every session is started with the CLI's `--max-budget-usd` at `proposer.fallback_cost_usd`.
  The Codex CLI (`proposer.cli: codex`, owner decision O-6) has no spending cap: its stream reports token usage per
  turn (`turn.completed`) and no cost, so the charge is the tokens priced at `gpt-6.2-sol`'s long-context rates (an
  upper bound) with the same floors. The host's live cost guard reads the stream as it arrives (every
  `turn.completed`; for Claude Code every assistant usage and `result`) and ends the session at its cap
  (`proposer.fallback_cost_usd`, the reserve of EA-22; a paid test's `--max-cost-usd`) exactly as at a timeout:
  recorded `timed_out`, charged at least what it read. The overshoot is at most the turn that crossed the cap; the
  per-run key below stays the only hard cap.
- A session whose CLI never reached its first event records no spend entry, unless its log holds a cost, which is
  then charged; `result-N.json` then has `cost_usd` and `cost_source` null.
- Precondition of every paid round (owner action; the runbook's first step before Q-E4-8 and the rounds): each run
  has its own proposer API key (an OpenAI project key) with a spending limit set at the provider. It is the hard
  backstop: the host's guard and charge rules (02 EA-23 as amended with O-6) bound what a session can spend and is
  charged, but a session that hides its usage can only be stopped by the time bound, and a request in flight at the
  end is billed whatever the host does.
