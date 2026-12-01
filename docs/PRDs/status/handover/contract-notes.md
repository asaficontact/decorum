# Contract notes for the hand-over

Notes that later documents (the pre-registration checklist of `phase-2-evolver/05` section 18, the guides) must
pick up. They are not contract changes; the frozen contracts under `decorum/evolver/contracts/` are unchanged.

## Accepting an isolation level weaker than `container` (E4; `02` EA-48)

A paid round starts at a measured `isolation_level` other than `container` only when both hold:

1. `config.yaml` sets `proposer.isolation_accepted: true` (and `proposer.isolation_level` to that level or weaker);
2. `preregistration.md` holds the owner's written acceptance as one line of its own, naming the level:

   ```
   isolation_level_accepted: host_user
   ```

`loop/proposer.py` `isolation_refusal` checks both; otherwise the host exits 2 before the session.
`container_open_net` is refused for paid rounds even with this acceptance until a probe shows that its fallback,
the CLI's shell sandbox, can start inside the hardened container (unverified at E4). Rounds on `fake` and `faux`
are never refused.

## Proposer spend on a launch failure (E4; `02` EA-23, EA-25, EA-32 h)

A session whose CLI never reached its first event records no spend entry, unless its log holds a cost (the CLI's
`total_cost_usd`, or priced token usage), which is then charged. `result-N.json` then has `cost_usd` and
`cost_source` null. Every other session is charged by EA-23, never 0.
