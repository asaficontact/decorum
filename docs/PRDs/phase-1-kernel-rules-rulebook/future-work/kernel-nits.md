# Kernel and gate nits (deferred: each needs a relock)

Found after `phase1-m6a`. None blocks the Evolver. Each touches a hash-locked path, so fix them only between
Evolver experiments, with the owner's yes and the Evolver lead's agreement (05-implementation-plan section 0).

| Item | Where | What happens | Fix |
|---|---|---|---|
| Agents told the version's spend limit, not the `--set` one | `decorum/kernel/src/main.ts` (reference guide limits line) | `--set limits.usd_per_trial=3` is applied to rules but the reference guide is rendered from the version's own value, so every BUDGET_USD=3 trial told agents "$10" while stopping them at $3 (found 2026-12-02 by the prompt renderer) | Render the reference guide from the effective (post-`--set`) limits |
| Retry into a half-made kernel copy | `decorum/evolver/check.sh` `kernelNode` / `kernelCopy` | If the first `kernelCopy` throws, `kernelMain` stays null and the next step copies again into the same folder, so the second error names a "previous copy" | Copy into a fresh `mkdtemp` per attempt, or remove the folder before copying |
| Docker Desktop (macOS) bind mount and `cpSync` | Environment, not code | On a virtiofs bind mount, `chmod` of a copy of a read-only file fails with EACCES, so `check.sh` crashes when `$TMPDIR` is bind-mounted. Workaround (in use): `TMPDIR` on the container's tmpfs. Reproduced 2026-12-01 | Optional: copy files with read+write instead of `cpSync` (drops source modes) |
| `compaction_end` can mask a non-retried model error | `decorum/kernel/src/agents.ts` | A model error just before compaction is not counted | Count the error before compaction resets the flag |
| Duplicate hook records on held task starts | kernel task start | A held start logs its hook record twice | Record once when the hold resolves |
| No timeout on a hanging compaction | kernel compaction | K-2 covers model calls only | Apply the call watchdog to compaction calls |
