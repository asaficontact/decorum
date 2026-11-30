# Orchestrator prompts — order of use

1. **Commit the planning docs to `main`.**
2. **Run Prompt 0 alone** (`0-foundation-contracts.md`): one orchestrator freezes the contracts (milestone MC = E0)
   on branch `contracts`, merges to `main` and tags `phase1-contracts`.
3. **Then start Prompt 1 and Prompt 2 at the same time**, in separate sessions:
   - `1-phase1-team.md` — branch `phase1/main`, worktree `../decorum-phase1`
   - `2-evolver-team.md` — branch `evolver/main`, worktree `../decorum-evolver`
4. The two teams integrate at the phase 1 tags `phase1-m4` and `phase1-m6a` (see `../parallel-work-plan.md`
   section 5). Each merges to `main` only with the shared test script green for both suites.
5. Paid runs (real trials, the noise run, rounds, finalists, test) happen only when you approve them.

Each team keeps a status file on its branch: `docs/PRDs/status/phase1.md` and `docs/PRDs/status/evolver.md`.
