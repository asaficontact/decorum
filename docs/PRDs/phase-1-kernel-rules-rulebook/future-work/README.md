# Future work: deferred phase 1 items

Owner decision of 1 December 2026 (PRD open item O-5, section 12): cuts 1, 2, 3 and 5 are taken for the phase 1
schedule, and Prime support (cut 4) is deferred. None of them is dropped. Each is written up here so it can be
picked up later without re-planning. The schedule fallback is the **pilot** protocol (section 12). No
capability-costing cut (6 to 8) is taken: shell-edit detection, `c-star`, `c-open` and `defer` stay in scope.

| File | Cut | What is deferred | When to pick it up |
|---|---|---|---|
| [`p2-items.md`](p2-items.md) | 1 | Every P2 item of the plan | After phase 1 acceptance |
| [`generated-references.md`](generated-references.md) | 2 | `evolver/generate.sh` and generated reference pages; the four pages are hand-written instead | When rule or API docs start to drift |
| [`schema2-analysis-scripts.md`](schema2-analysis-scripts.md) | 3 | `analyze_job.py` and `compare_jobs.py` on schema 2 (W5.5, P1) | When the viewer's compare view is not enough |
| [`prime-support.md`](prime-support.md) | 4 (deferred, not cut) | The Prime runner's phase 1 changes (W3.4, Prime parts of W3.9 and W4.24) | After one evolution run works end to end locally |
| [`separate-m2.md`](separate-m2.md) | 5 | M2 as its own milestone: the byte-identical template port | Not needed; recorded for the record |
| [`kernel-nits.md`](kernel-nits.md) | — | Kernel and gate nits found after the lock (check.sh copy retry, compaction edges, duplicate hook records) | Between Evolver experiments; each needs a relock |

Every item keeps its id in `05-implementation-plan.md` and `06-test-plan.md`; those documents are not rewritten.
Where a deferred item touches a frozen contract, the contract is unchanged; only the date it is honoured moves,
and the Evolver team is told in `docs/PRDs/status/phase1.md`.
