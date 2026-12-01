#!/usr/bin/env bash
# lock_kernel.sh: write decorum/evolver/kernel.lock (P1 07 E-7; P1 05 W6.1; format: contracts/layouts.md section 5).
#
#   decorum/evolver/lock_kernel.sh [--relock-versions]
#
# Only a person runs it, after a reviewed kernel change, in a git checkout of the repository. In order:
#   1. Checks the tree: a git checkout whose top level is this tree; the seven hash-locked paths and
#      decorum/versions/v000-base exist.
#   2. Runs the kernel tests (in decorum/kernel: `npm test`); refuses (exit 1) when they fail.
#   3. Regenerates what the lock covers and the gate compares with: the forum goldens
#      (`GOLDEN_RECORD=1 node test/golden/record.ts forum --keep-equivalent`; the pinned comparison-mode goldens are
#      never re-recorded, and the script refuses if their bytes changed), the event-and-state corpus (E-8:
#      `node test/golden/corpus.ts record --keep-valid` writes test/golden/corpus.jsonl), and the root's frozen copy
#      decorum/kernel/test/golden/v000-base-frozen/
#      (manifest.json, rulebook.yaml, rules/, playbook/, team/ of decorum/versions/v000-base; gate step 3 compares the
#      root with it, cli.md 3.1, and step 9 runs it as the root's run A, E-6a). All of them lie under decorum/kernel, a
#      hash-locked path. A forum trial interleaves its agents differently from run to run and the corpus is sampled on
#      a real clock, so neither re-recording is ever the same bytes: the committed file is kept when it is still
#      current (every forum golden compares equal to the fresh run; the corpus still meets E-8 against the current API
#      types and holds every gate scenario), and only a file that is not current is rewritten (then step 4 refuses
#      until the new file is reviewed and committed).
#   4. Refuses (exit 1) while any hash-locked path holds an uncommitted change or a file git does not track
#      (untracked or ignored; node_modules excepted; layouts.md 4.7): the hashes must be those of the lock commit.
#      A regeneration that changed a file therefore stops here: review and commit the change, then run again.
#   5. Writes kernel.lock atomically: schema_version 1, api_version (API_VERSION of decorum/kernel/src/api.ts),
#      kernel_sha256 (`hash kernel`), commit (HEAD), locked_at (now, UTC), paths (`hash tree` of each locked path).
#   6. With --relock-versions: sets kernel_sha256 of every manifest under decorum/versions/ to the new lock's value
#      and re-runs check.sh on each version folder; exit 1 if a gate run fails (the lock is written either way).
#      The new kernel.lock is not committed yet, so a full gate run would fail its `outside_change` record on it (and
#      skip every dynamic step); the gate runs with `--workspace --out <scratch>`, which records `outside_change` as a
#      skip and runs every other step (hashes against the new lock, frozen content, static checks, rule tests,
#      default check, base equivalence, smoke). Commit kernel.lock and the manifests, then the full gate passes.
#
# Exit: 0 the lock was written (and, with --relock-versions, every gate run passed); 1 refused (kernel tests failed,
# a hash-locked path is not clean, a regeneration step failed or is not available, a gate run failed); 2 usage or
# environment error (bad arguments, not a git checkout, a hash-locked path or v000-base missing, node/npm/git missing).
#
# Overrides for test trees only (the gate's harness locks temporary copies of the repository with them). Each prints a
# warning; never use them for the real lock:
#   LOCK_KERNEL_TEST_CMD    shell command run in decorum/kernel instead of `npm test`
#   LOCK_KERNEL_REGENERATE  0: do not regenerate the forum goldens and the corpus (the root's frozen copy is still
#                           refreshed)
set -uo pipefail

USAGE="usage: decorum/evolver/lock_kernel.sh [--relock-versions]"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)" || { echo "lock_kernel.sh: cannot find the tree root" >&2; exit 2; }
LOCK="$ROOT/decorum/evolver/kernel.lock"
KERNEL="$ROOT/decorum/kernel"
FROZEN_COPY="decorum/kernel/test/golden/v000-base-frozen"
# The hash-locked paths (cli.md 3.3; kernel.lock `paths`), in the frozen order.
LOCKED_PATHS=(
  decorum/kernel
  decorum/prompts
  decorum/evolver/contracts
  decorum/evolver/check.sh
  decorum/evolver/new_version.sh
  decorum/evolver/lock_kernel.sh
  decorum/evolver/generate.sh
)
export GIT_OPTIONAL_LOCKS=0

say() { echo "lock_kernel.sh: $*" >&2; }
usage_error() { say "$1"; echo "$USAGE" >&2; exit 2; }
env_error() { say "$1"; exit 2; }
refuse() { say "$1"; say "no lock written"; exit 1; }

# The one place this script invokes the kernel CLI (cli.md section 4). main.ts loads no npm package for `hash`.
kernel_hash() { node "$KERNEL/src/main.ts" hash "$@"; }

RELOCK_VERSIONS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --relock-versions) [ "$RELOCK_VERSIONS" -eq 0 ] || usage_error "--relock-versions given twice"; RELOCK_VERSIONS=1; shift ;;
    *) usage_error "unknown argument $1" ;;
  esac
done

# ---- 1. The tree ----
command -v node >/dev/null 2>&1 || env_error "node is not on PATH"
command -v git >/dev/null 2>&1 || env_error "git is not on PATH"
TOP="$(git -C "$ROOT" rev-parse --show-toplevel 2>/dev/null)" || env_error "$ROOT is not a git checkout"
[ "$(cd "$TOP" && pwd -P)" = "$ROOT" ] || env_error "$ROOT is not the top level of its git checkout ($TOP is)"
for p in "${LOCKED_PATHS[@]}"; do
  [ -e "$ROOT/$p" ] || env_error "hash-locked path $p is missing (all seven are required, layouts.md section 5)"
done
[ -d "$ROOT/decorum/versions/v000-base" ] || env_error "decorum/versions/v000-base is missing"

# ---- 2. Kernel tests ----
if [ -n "${LOCK_KERNEL_TEST_CMD+x}" ]; then
  say "WARNING: LOCK_KERNEL_TEST_CMD is set; running '$LOCK_KERNEL_TEST_CMD' instead of the kernel tests (test trees only)"
  (cd "$KERNEL" && bash -c "$LOCK_KERNEL_TEST_CMD") >&2 || refuse "the kernel tests failed"
else
  command -v npm >/dev/null 2>&1 || env_error "npm is not on PATH"
  say "running the kernel tests (npm test in decorum/kernel)"
  (cd "$KERNEL" && npm test --silent) >&2 || refuse "the kernel tests failed"
fi

# ---- 3. Regeneration ----
pinned_digest() {
  # SHA-256 of every pinned golden file, so a change to one is caught whoever made it (W0.6: never re-recorded).
  local f out=""
  while read -r _ name; do
    [ -n "$name" ] || continue
    f="$KERNEL/test/golden/$name"
    if [ -f "$f" ]; then out="$out $(shasum -a 256 "$f" | cut -d' ' -f1)"; else out="$out missing:$name"; fi
  done < <(grep -v '^#' "$KERNEL/test/golden/PINNED" 2>/dev/null)
  echo "$out"
}

regenerate_forum_goldens() {
  say "re-recording the forum goldens (test/golden/record.ts forum)"
  (cd "$KERNEL" && GOLDEN_RECORD=1 node test/golden/record.ts forum --keep-equivalent) >&2 || refuse "re-recording the forum goldens failed"
}

# The event-and-state corpus (W6.2, E-8): test/golden/corpus.ts records it from the gate's scripted scenarios run
# against v000-base (it needs forum v2) and refuses to write a recording that misses a hook (Q-M6-3).
CORPUS_RECORDER="test/golden/corpus.ts"
corpus_recorder_ready() {
  [ -f "$KERNEL/$CORPUS_RECORDER" ] || refuse "the corpus recorder $CORPUS_RECORDER is missing (W6.2, E-8)"
  [ -f "$KERNEL/src/gate_scenarios.ts" ] || refuse "the gate's scenarios (src/gate_scenarios.ts) are missing (W6.2, E-8)"
}
regenerate_corpus() {
  say "re-recording the event-and-state corpus (test/golden/corpus.ts record --keep-valid -> test/golden/corpus.jsonl)"
  (cd "$KERNEL" && node "$CORPUS_RECORDER" record --keep-valid) >&2 || refuse "re-recording the corpus failed"
}

refresh_frozen_copy() {
  # The whole root version folder: step 3 compares the root's rulebook limits and norms, playbook/ and team/ with it;
  # step 9 runs it (rules/ and rulebook.yaml) as the root's run A (E-6a).
  local src="$ROOT/decorum/versions/v000-base" dst="$ROOT/$FROZEN_COPY"
  rm -rf "$dst" && mkdir -p "$dst" || refuse "cannot rewrite $FROZEN_COPY"
  cp "$src/manifest.json" "$dst/manifest.json" && cp "$src/rulebook.yaml" "$dst/rulebook.yaml" && cp -R "$src/rules" "$dst/rules" \
    && cp -R "$src/playbook" "$dst/playbook" && cp -R "$src/team" "$dst/team" \
    || refuse "copying v000-base (manifest.json, rulebook.yaml, rules/, playbook/, team/) to $FROZEN_COPY failed"
}

PINNED_BEFORE="$(pinned_digest)"
if [ "${LOCK_KERNEL_REGENERATE:-1}" = 0 ]; then
  say "WARNING: LOCK_KERNEL_REGENERATE=0; the forum goldens and the corpus are not regenerated (test trees only)"
else
  corpus_recorder_ready
  regenerate_forum_goldens
  regenerate_corpus
fi
refresh_frozen_copy
[ "$(pinned_digest)" = "$PINNED_BEFORE" ] || refuse "a pinned comparison-mode golden changed (test/golden/PINNED); restore it from git"

# ---- 4. Every hash-locked path clean at HEAD (layouts.md 4.7) ----
DIRTY=()
while IFS= read -r -d '' entry; do
  path="${entry:3}"
  case "/$path/" in */node_modules/*) continue ;; esac
  DIRTY+=("$entry")
done < <(git -C "$ROOT" status --porcelain=v1 -z --untracked-files=all --ignored --no-renames -- "${LOCKED_PATHS[@]}")
if [ ${#DIRTY[@]} -gt 0 ]; then
  say "a hash-locked path holds a change or a file git does not track at HEAD:"
  for entry in "${DIRTY[@]}"; do echo "  $entry" >&2; done
  refuse "commit what was regenerated (after review) and delete untracked or ignored files, then run again"
fi

# ---- 5. The lock ----
COMMIT="$(git -C "$ROOT" rev-parse --verify HEAD 2>/dev/null)" || env_error "the checkout has no commit"
KERNEL_SHA="$(kernel_hash kernel)" || refuse "hash kernel failed"
PATH_SHAS=()
for p in "${LOCKED_PATHS[@]}"; do
  sha="$(kernel_hash tree "$ROOT/$p")" || refuse "hash tree $p failed"
  PATH_SHAS+=("$p=$sha")
done
TMP_LOCK="$(mktemp "$ROOT/decorum/evolver/.kernel.lock.XXXXXX")" || env_error "cannot write in decorum/evolver"
trap 'rm -f "$TMP_LOCK"' EXIT
node --input-type=module -e '
  import { writeFileSync } from "node:fs";
  import { pathToFileURL } from "node:url";
  const [apiFile, out, kernelSha, commit, ...pairs] = process.argv.slice(1);
  const { API_VERSION } = await import(pathToFileURL(apiFile).href);
  const hex = /^[0-9a-f]{64}$/;
  if (!Number.isInteger(API_VERSION) || API_VERSION < 1) throw new Error(`API_VERSION is ${API_VERSION}`);
  if (!hex.test(kernelSha)) throw new Error(`hash kernel printed ${kernelSha}`);
  if (!/^[0-9a-f]{40}$/.test(commit)) throw new Error(`commit ${commit} is not 40 lowercase hex`);
  const paths = {};
  for (const pair of pairs) {
    const i = pair.lastIndexOf("=");
    const sha = pair.slice(i + 1);
    if (!hex.test(sha)) throw new Error(`hash tree ${pair.slice(0, i)} printed ${sha}`);
    paths[pair.slice(0, i)] = sha;
  }
  const lock = {
    schema_version: 1,
    api_version: API_VERSION,
    kernel_sha256: kernelSha,
    commit,
    locked_at: new Date().toISOString().replace(/\.[0-9]+Z$/, "Z"),
    paths,
  };
  writeFileSync(out, JSON.stringify(lock, null, 2) + "\n");
' "$KERNEL/src/api.ts" "$TMP_LOCK" "$KERNEL_SHA" "$COMMIT" "${PATH_SHAS[@]}" || refuse "building kernel.lock failed"
mv -f "$TMP_LOCK" "$LOCK" || refuse "writing $LOCK failed"
trap - EXIT
say "wrote decorum/evolver/kernel.lock (kernel $KERNEL_SHA, commit $COMMIT)"

# ---- 6. --relock-versions ----
[ "$RELOCK_VERSIONS" -eq 1 ] || exit 0
FAILED=0
GATE_OUT="$(mktemp -d "${TMPDIR:-/tmp}/lock-kernel-gate.XXXXXX")" || env_error "cannot create a scratch folder under \$TMPDIR"
trap 'rm -rf "$GATE_OUT"' EXIT
for dir in "$ROOT"/decorum/versions/*/; do
  dir="${dir%/}"
  [ -f "$dir/manifest.json" ] || continue
  node --input-type=module -e '
    import { readFileSync, renameSync, writeFileSync } from "node:fs";
    const [file, sha] = process.argv.slice(1);
    const m = JSON.parse(readFileSync(file, "utf8"));
    m.kernel_sha256 = sha;
    writeFileSync(file + ".tmp", JSON.stringify(m, null, 2) + "\n");
    renameSync(file + ".tmp", file);
  ' "$dir/manifest.json" "$KERNEL_SHA" || { say "updating $dir/manifest.json failed"; FAILED=1; continue; }
  say "gate: $(basename "$dir") (--workspace: the new kernel.lock is not committed yet)"
  bash "$ROOT/decorum/evolver/check.sh" "$dir" --workspace --out "$GATE_OUT/$(basename "$dir")" >&2 \
    || { say "the gate failed on $(basename "$dir")"; FAILED=1; }
done
exit "$FAILED"
