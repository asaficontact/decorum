# Cut 2: generated references (deferred)

What is deferred: `decorum/evolver/generate.sh` (E-10, P1 in W6.1) and the reference pages it would generate
(W6.6, P1).

What is done instead: the four reference pages are written by hand in M6a/M6b. The kernel is locked at
`phase1-m6a`, so the pages cannot drift from the code during the Evolver's runs.

Lock note: `decorum/evolver/generate.sh` is one of the seven hash-locked paths (E-6 step 2; `contracts/cli.md`
section 3.3). The path list is frozen and is not changed. `main.ts hash tree` exits 2 on a missing path
(`cli.md` section 4), so the path must exist when the kernel is locked. Phase 1 therefore commits a stub
`generate.sh` at M6a (before `lock_kernel.sh` runs) that prints "generated references are deferred
(docs/PRDs/phase-1-kernel-rules-rulebook/future-work/generated-references.md)" on standard error and exits 2. No
contract changes.

Picking it up: write `generate.sh` before a relock window (it is hash-locked), generate the pages, diff them with
the hand-written ones.
