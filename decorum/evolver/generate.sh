#!/usr/bin/env bash
# generate.sh: the generated references (P1 07 E-10; P1 05 W6.1, W6.6). DEFERRED (cut 2).
#
# This is the stub the owner decision of docs/PRDs/phase-1-kernel-rules-rulebook/future-work/generated-references.md
# requires: generate.sh is one of the seven hash-locked paths (contracts/cli.md section 3.3; kernel.lock `paths`), and
# `hash tree` exits 2 on a missing path, so the file must exist when the kernel is locked. It generates nothing: it
# prints why on standard error and exits 2. The four reference pages are written by hand (M6a/M6b).
#
# Picking it up: write the real script before a relock window (it is hash-locked), generate the pages and diff them
# with the hand-written ones.
echo "generated references are deferred (docs/PRDs/phase-1-kernel-rules-rulebook/future-work/generated-references.md)" >&2
exit 2
