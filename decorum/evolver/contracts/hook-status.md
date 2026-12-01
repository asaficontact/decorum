# Hook status

Frozen in milestone MC (WC.2) at `API_VERSION = 1`; changed only by the MC change procedure (`CHANGELOG.md`).

`decorum/kernel/src/api.ts` declares all 20 hooks (H-1 to H-20 of P1 `03-rules-and-rulebook.md` section 2.2).
This file says, for each hook, from which milestone the kernel raises it. Every hook is raised: none is declared
only (M4, W4.13; Q-M4-13 has a fixture rule and a test for each hook, `decorum/kernel/test/fixtures/rules/`).

- **raised from M1**: the kernel raises the hook from milestone M1 on. A probe raise (P1 03 F-13a) counts:
  in M1 `member.resume` is raised only as a probe (P1 05, the M1 mapping of `checkResume`).
- **raised from M4**: the kernel raises the hook from milestone M4 on (before M4 it was a valid key of a rule's
  `on` map whose handler loaded but was never called).

The Evolver runs only against M4 or later, so every hook is raised for it. The effects each hook accepts are in
`hook-effects.json`.

| # | Hook | Status |
|---|---|---|
| H-1 | `trial.start` | raised from M4 |
| H-2 | `trial.end` | raised from M1 |
| H-3 | `plan.submit` | raised from M4 |
| H-4 | `plan.amend` | raised from M4 |
| H-5 | `task.assign` | raised from M4 |
| H-6 | `task.start` | raised from M4 |
| H-7 | `task.close` | raised from M1 |
| H-8 | `member.spawn` | raised from M1 |
| H-9 | `member.resume` | raised from M1 |
| H-10 | `member.idle` | raised from M4 |
| H-11 | `thread.create` | raised from M4 |
| H-12 | `thread.join` | raised from M4 |
| H-13 | `thread.read` | raised from M1 |
| H-14 | `thread.post` | raised from M1 |
| H-15 | `thread.close` | raised from M4 |
| H-16 | `message.route` | raised from M4 |
| H-17 | `tool.call` | raised from M1 |
| H-18 | `tool.result` | raised from M4 |
| H-19 | `usage.update` | raised from M4 |
| H-20 | `clock.tick` | raised from M4 |

Notes for M1 to M3 (P1 `05-implementation-plan.md`, mapping for W1.6 and W1.7): `task.close` is raised by
today's `finish` tool; `member.spawn` once per `assign_workers` batch with cause `assign_workers`;
`member.resume` as a probe (F-13a) from `revive` and `onWorkerIdle`; the agent names stay `authority` and
`worker` until M4.
