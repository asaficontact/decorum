# Hook status

Frozen in milestone MC (WC.2) at `API_VERSION = 1`; changed only by the MC change procedure (`CHANGELOG.md`).

`decorum/kernel/src/api.ts` declares all 20 hooks (H-1 to H-20 of P1 `03-rules-and-rulebook.md` section 2.2).
Milestones M1 to M3 raise a subset of them. This file says, for each hook, from which milestone the kernel
raises it.

- **raised from M1**: the kernel raises the hook from milestone M1 on. A probe raise (P1 03 F-13a) counts:
  in M1 `member.resume` is raised only as a probe (P1 05, the M1 mapping of `checkResume`).
- **declared, raised from M4**: the hook is a valid key of a rule's `on` map, and a handler for it loads, but
  the kernel does not call it before M4.

The Evolver runs only against M4 or later, so every hook is raised for it. In M4 (W4.13) every row below
becomes "raised from M1" or "raised from M4" by the MC procedure; no hook is left as declared only. The effects
each hook accepts are in `hook-effects.json`.

| # | Hook | Status |
|---|---|---|
| H-1 | `trial.start` | declared, raised from M4 |
| H-2 | `trial.end` | raised from M1 |
| H-3 | `plan.submit` | declared, raised from M4 |
| H-4 | `plan.amend` | declared, raised from M4 |
| H-5 | `task.assign` | declared, raised from M4 |
| H-6 | `task.start` | declared, raised from M4 |
| H-7 | `task.close` | raised from M1 |
| H-8 | `member.spawn` | raised from M1 |
| H-9 | `member.resume` | raised from M1 |
| H-10 | `member.idle` | declared, raised from M4 |
| H-11 | `thread.create` | declared, raised from M4 |
| H-12 | `thread.join` | declared, raised from M4 |
| H-13 | `thread.read` | raised from M1 |
| H-14 | `thread.post` | raised from M1 |
| H-15 | `thread.close` | declared, raised from M4 |
| H-16 | `message.route` | declared, raised from M4 |
| H-17 | `tool.call` | raised from M1 |
| H-18 | `tool.result` | declared, raised from M4 |
| H-19 | `usage.update` | declared, raised from M4 |
| H-20 | `clock.tick` | declared, raised from M4 |

Notes for M1 to M3 (P1 `05-implementation-plan.md`, mapping for W1.6 and W1.7): `task.close` is raised by
today's `finish` tool; `member.spawn` once per `assign_workers` batch with cause `assign_workers`;
`member.resume` as a probe (F-13a) from `revive` and `onWorkerIdle`; the agent names stay `authority` and
`worker` until M4.
