#!/usr/bin/env bash
# new_version.sh: create a Silo version folder from a parent (the Silo-Bench arm's own; the same command line and
# exit codes as decorum/evolver/new_version.sh, contracts/cli.md section 2).
#
#   decorum/evolver_silo/new_version.sh <parent> <name> [--dest <versions-dir>]
#
# Copies the parent's rulebook.py, wiring.json and manifest.json to <versions-dir>/<name> and rewrites the copy's
# manifest.json: name, parent, parent_sha256 (`hash version` of the parent), changes [], scores [], created_at,
# kernel_sha256 (from decorum/evolver/kernel.lock of the tree this script lies in). Runs no git command. Atomic.
# On exit 0 it prints one line: the absolute path of the new folder.
# Exit: 0 created; 1 usage error; 2 failure (parent missing or incomplete, destination exists, kernel.lock missing).
set -u
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/silo/new_version.py" "$@"
