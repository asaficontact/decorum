#!/usr/bin/env bash
# new_version.sh: create a version folder from a parent (P1 07 E-5; P1 05 W6.1; contracts/cli.md section 2).
#
#   decorum/evolver/new_version.sh <parent> <name> [--dest <versions-dir>]
#
# Copies the parent's five V-1 entries (rulebook.yaml, rules/, playbook/, team/, manifest.json) to
# <versions-dir>/<name> and rewrites the copy's manifest.json: name, parent (the parent's version name),
# parent_sha256 (`hash version` of the parent), changes [], scores [], created_at (now), kernel_sha256 (from
# decorum/evolver/kernel.lock of the tree this script lies in). api_version and summary are copied unchanged.
#
# <parent> containing a `/` is a directory path (relative to the working directory); otherwise a version name looked
# up under <versions-dir>. <versions-dir> (default: decorum/versions/ of this tree) must be the decorum/versions/
# folder of a tree that holds decorum/kernel/ beside it, because rule files import ../../../kernel/src/api.ts.
#
# Runs no git command. Atomic: the copy is built under a hidden temporary name inside <versions-dir> and renamed into
# place last; on exit 1 or 2 nothing is left at the destination and no temporary folder is left.
# On exit 0 it prints exactly one line on standard output: the absolute path of the new folder.
#
# Exit: 0 created; 1 usage error (bad arguments, a name matching neither v[0-9]{3}-[a-z0-9-]+ nor c-[a-z0-9-]+, a
# --dest that is not a decorum/versions/ folder beside a decorum/kernel/); 2 failure (parent missing or lacking a V-1
# entry, destination exists, kernel.lock missing or unreadable, a write failed).
set -uo pipefail

USAGE="usage: decorum/evolver/new_version.sh <parent> <name> [--dest <versions-dir>]"
# The tree root: two levels above decorum/evolver/<script>, from this file's own path (cli.md 1.2), never from git.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)" || { echo "new_version.sh: cannot find the tree root" >&2; exit 2; }
LOCK="$ROOT/decorum/evolver/kernel.lock"

usage_error() { echo "new_version.sh: $1" >&2; echo "$USAGE" >&2; exit 1; }
fail() { echo "new_version.sh: $1" >&2; exit 2; }

# The one place this script invokes the kernel CLI (cli.md section 4). Until main.ts wires its `hash` subcommand,
# hash.ts is run directly; at that point this becomes: node "$ROOT/decorum/kernel/src/main.ts" hash "$@".
kernel_hash() { node "$ROOT/decorum/kernel/src/hash.ts" "$@"; }

# ---- Arguments (cli.md 1.2: any order; a value flag takes the next argument; --flag=value is not accepted) ----
POSITIONAL=()
DEST=""
DEST_SET=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dest)
      [ "$DEST_SET" -eq 0 ] || usage_error "--dest given twice"
      [ $# -ge 2 ] || usage_error "--dest needs a value"
      DEST="$2"; DEST_SET=1; shift 2 ;;
    -?*) usage_error "unknown flag $1" ;;
    *) POSITIONAL+=("$1"); shift ;;
  esac
done
[ ${#POSITIONAL[@]} -eq 2 ] || usage_error "expected <parent> and <name>, got ${#POSITIONAL[@]} argument(s)"
PARENT_ARG="${POSITIONAL[0]}"
NAME="${POSITIONAL[1]}"
[ -n "$PARENT_ARG" ] || usage_error "<parent> is empty"
if ! printf '%s' "$NAME" | grep -Eq '^(v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+)$' || [ "$(printf '%s' "$NAME" | wc -l)" -ne 0 ]; then
  usage_error "name '$NAME' matches neither v[0-9]{3}-[a-z0-9-]+ nor c-[a-z0-9-]+"
fi

# ---- The versions folder ----
[ "$DEST_SET" -eq 1 ] || DEST="$ROOT/decorum/versions"
[ -d "$DEST" ] || usage_error "--dest $DEST is not a folder"
VERSIONS="$(cd "$DEST" && pwd -P)" || usage_error "--dest $DEST cannot be entered"
if [ "$(basename "$VERSIONS")" != versions ] || [ "$(basename "$(dirname "$VERSIONS")")" != decorum ] \
   || [ ! -d "$(dirname "$VERSIONS")/kernel" ]; then
  usage_error "--dest $DEST is not a decorum/versions/ folder beside a decorum/kernel/"
fi

command -v node >/dev/null 2>&1 || fail "node is not on PATH"

# ---- The parent ----
case "$PARENT_ARG" in
  */*) PARENT_DIR="$PARENT_ARG" ;;
  *) PARENT_DIR="$VERSIONS/$PARENT_ARG" ;;
esac
[ -d "$PARENT_DIR" ] && [ ! -L "$PARENT_DIR" ] || fail "parent $PARENT_ARG not found (no folder $PARENT_DIR)"
PARENT_DIR="$(cd "$PARENT_DIR" && pwd -P)" || fail "parent folder $PARENT_DIR cannot be entered"
for entry in rulebook.yaml manifest.json; do
  [ -f "$PARENT_DIR/$entry" ] && [ ! -L "$PARENT_DIR/$entry" ] || fail "parent $PARENT_DIR lacks the V-1 entry $entry"
done
for entry in rules playbook team; do
  [ -d "$PARENT_DIR/$entry" ] && [ ! -L "$PARENT_DIR/$entry" ] || fail "parent $PARENT_DIR lacks the V-1 entry $entry/"
done

TARGET="$VERSIONS/$NAME"
[ ! -e "$TARGET" ] && [ ! -L "$TARGET" ] || fail "destination $TARGET exists"

# ---- kernel.lock of this tree ----
[ -f "$LOCK" ] || fail "kernel.lock missing: $LOCK"
KERNEL_SHA="$(node --input-type=module -e '
  import { readFileSync } from "node:fs";
  const lock = JSON.parse(readFileSync(process.argv[1], "utf8"));
  if (typeof lock?.kernel_sha256 !== "string" || !/^[0-9a-f]{64}$/.test(lock.kernel_sha256)) throw new Error("no kernel_sha256 of 64 lowercase hex");
  process.stdout.write(lock.kernel_sha256);
' "$LOCK" 2>&1)" || fail "kernel.lock unreadable: $LOCK: $KERNEL_SHA"

# ---- parent_sha256 (V-3); refuses a parent with a symbolic link anywhere ----
PARENT_SHA="$(kernel_hash version "$PARENT_DIR")" || fail "hash version of the parent $PARENT_DIR failed"
printf '%s' "$PARENT_SHA" | grep -Eq '^[0-9a-f]{64}$' || fail "hash version of the parent printed '$PARENT_SHA'"

# ---- Build the copy under a temporary name in the versions folder, then rename it into place ----
TMP_DIR="$(mktemp -d "$VERSIONS/.new_version.$NAME.XXXXXX")" || fail "cannot create a temporary folder in $VERSIONS"
cleanup() { [ -n "${TMP_DIR:-}" ] && rm -rf "$TMP_DIR"; }
trap cleanup EXIT
trap 'exit 2' INT TERM HUP

for entry in rulebook.yaml rules playbook team manifest.json; do
  cp -R "$PARENT_DIR/$entry" "$TMP_DIR/$entry" || fail "copying $entry failed"
done
# The new folder is the author's to edit, even when the parent was read-only (an exported workspace).
chmod -R u+w "$TMP_DIR" || fail "making $TMP_DIR writable failed"

# The manifest: the parent's members in their order with the E-5 fields rewritten; 2-space JSON and a newline.
# The rename is done here too: renameSync refuses a non-empty destination (no move *into* a folder that appeared).
OUT="$(node --input-type=module -e '
  import { readFileSync, renameSync, writeFileSync } from "node:fs";
  import { basename, join } from "node:path";
  const [parentDir, tmpDir, target, name, parentSha, kernelSha] = process.argv.slice(1);
  let parent;
  try { parent = JSON.parse(readFileSync(join(parentDir, "manifest.json"), "utf8")); }
  catch (e) { process.stderr.write(`the parent manifest.json does not parse: ${e.message}\n`); process.exit(2); }
  if (typeof parent !== "object" || parent === null || Array.isArray(parent)) { process.stderr.write("the parent manifest.json is not a JSON object\n"); process.exit(2); }
  // The parent version name is its manifest name (cli.md 1.2); the folder base name when that is not a string.
  const parentName = typeof parent.name === "string" && parent.name ? parent.name : basename(parentDir);
  const m = { ...parent };
  m.name = name;
  m.parent = parentName;
  m.parent_sha256 = parentSha;
  m.created_at = new Date().toISOString().replace(/\.[0-9]+Z$/, "Z");
  m.kernel_sha256 = kernelSha;
  m.changes = [];
  m.scores = [];
  writeFileSync(join(tmpDir, "manifest.json"), JSON.stringify(m, null, 2) + "\n");
  renameSync(tmpDir, target);
' "$PARENT_DIR" "$TMP_DIR" "$TARGET" "$NAME" "$PARENT_SHA" "$KERNEL_SHA" 2>&1)" || fail "writing $TARGET failed: $OUT"
TMP_DIR=""
printf '%s\n' "$TARGET"
exit 0
