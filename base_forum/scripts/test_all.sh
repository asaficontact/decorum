#!/usr/bin/env bash
# Every test suite of both teams, in one command (phase 1 W0.2; the Evolver entry was added in MC = E0, WC.7/WE0.4).
#
#   base_forum/scripts/test_all.sh                    # every suite
#   base_forum/scripts/test_all.sh contracts evolver  # only the named suites
#   base_forum/scripts/test_all.sh --list             # the suite names
#
# It prints the pass count of each suite and fails (exit 1) on any failed, errored or SKIPPED test, and on a suite
# that cannot run (a missing tool is a failure, never a skip). The failures of each failed suite (node: its `not ok`
# lines; pytest: one FAILED/ERROR line per test, from its JUnit report) are printed again above the summary. Deselected is not skipped: Evolver tests marked
# needs_m3, needs_m4 or needs_m6a are deselected until the tag phase1-m3, phase1-m4 or phase1-m6a is an ancestor of
# HEAD, and tests marked sim_full are deselected always (run them by hand: docs/PRDs/phase-2-evolver/07-test-plan.md).
#
# Suites:
#   runtime      kernel tests (node --test): decorum/kernel/test, and the version folders' rule tests once they exist,
#                with the hook coverage collector on (test/coverage-preload.ts); test/coverage.test.ts is not among them
#   coverage     Q-M4-13 (test/coverage.test.ts) on the runtime suite's collection when runtime ran first in this
#                invocation; run alone, it runs the kernel tests once itself with collection on
#   typecheck    tsc --noEmit over the kernel package
#   adapter      base_forum/pier_adapter pytest
#   scripts      base_forum/scripts/tests pytest (the live Docker witness test_prime_docker.py is run by hand)
#   viewer-py    base_forum/viewer pytest
#   viewer-node  base_forum/viewer node --test
#   contracts    the contract tests of MC (Q-MC-1): decorum/evolver/contracts/tests
#   evolver      the Evolver's free tests: decorum/evolver/loop/tests (Q-E0-1 to Q-E0-4 from E0 on)
#   evolver-prompt  the prompt Evolver clone's free tests: decorum/evolver_prompt/loop/tests, in its own pytest
#                process (its package is also named `loop`), with the evolver suite's markers
#   evolver-silo    the Silo-Bench Evolver clone's free tests: decorum/evolver_silo/loop/tests, in its own pytest
#                   process. The tests that run Silo-Bench's bridge (marker needs_silo_bench; no model) are
#                   deselected unless a Silo-Bench checkout and its Python are found (SILO_BENCH_DIR, SILO_PYTHON)
#   gate         the version scripts and the check gate in temporary trees (W6.4): decorum/evolver/tests
#
# Temporary files: every suite runs with TMPDIR set to its own fresh folder under one per-run root
# ($TMPDIR/decorum-test-all.XXXXXX), and pytest suites get --basetemp inside it. On exit (success, failure, Ctrl-C or
# TERM) the root is made writable again (tests build read-only trees) and removed, so a run leaves nothing behind in
# the system temp folder. scripts/clean_tmp.sh removes what killed runs and tests run by hand left there.
#
# Tools: node and npm on PATH (the runtime's own engines field gives the version); uv on PATH (Python suites run in
# uv-managed environments with pytest, jsonschema and pyyaml). TypeScript comes from DECORUM_NODE_MODULES, else the
# kernel package's node_modules (run `npm ci` there first).
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ALL_SUITES=(runtime coverage typecheck adapter scripts viewer-py viewer-node contracts evolver evolver-prompt evolver-silo gate)
PY_TEST_DEPS=(--with pytest --with jsonschema --with pyyaml)

if [ "${1:-}" = --list ]; then printf '%s\n' "${ALL_SUITES[@]}"; exit 0; fi
SUITES=("$@"); [ ${#SUITES[@]} -gt 0 ] || SUITES=("${ALL_SUITES[@]}")
for s in "${SUITES[@]}"; do
  case " ${ALL_SUITES[*]} " in *" $s "*) ;; *) echo "test_all: unknown suite '$s' (--list)" >&2; exit 2 ;; esac
done

# No __pycache__ under a hash-locked path (decorum/evolver/contracts/tests): it would change `hash tree`.
export PYTHONDONTWRITEBYTECODE=1

# No double slash ($TMPDIR ends in / on macOS): the suites' TMPDIR must be a normalised path, since tests compare
# os.tmpdir() with paths built by path.join (the golden normaliser's <tmp>).
TMP_BASE="${TMPDIR:-/tmp}"; TMP_BASE="${TMP_BASE%/}"
TMP="$(mktemp -d "${TMP_BASE:-/tmp}/decorum-test-all.XXXXXX")" || { echo "test_all: cannot create a folder under \$TMPDIR" >&2; exit 2; }
# Read-only trees (the Evolver's workspaces, the gate's read-only folders) need their write bit back before rm can
# delete them; u+rwX also makes a folder without x traversable again.
cleanup() { chmod -R u+rwX "$TMP" 2>/dev/null; rm -rf "$TMP"; }
trap cleanup EXIT
trap 'exit 129' HUP; trap 'exit 130' INT; trap 'exit 143' TERM
# suite_tmp <suite>: a fresh folder for the suite's TMPDIR (and pytest's basetemp under it).
suite_tmp() { local d="$TMP/tmp/$1"; rm -rf "$d"; mkdir -p "$d" && echo "$d"; }
# The runtime's prepareGit adds safe.directory to the global git config on every trial, and the runtime and adapter
# suites run trials: give every suite a private global config so the developer's ~/.gitconfig never grows.
: >"$TMP/gitconfig"
export GIT_CONFIG_GLOBAL="$TMP/gitconfig"

# The kernel package: decorum/kernel from M1 on, base_forum/runtime before.
if [ -f "$ROOT/decorum/kernel/package.json" ]; then KERNEL_PKG="$ROOT/decorum/kernel"; else KERNEL_PKG="$ROOT/base_forum/runtime"; fi
NODE_MODULES="${DECORUM_NODE_MODULES:-$KERNEL_PKG/node_modules}"
export DECORUM_NODE_MODULES="$NODE_MODULES"

# The SWE-bench Pro task clone (base_forum/.swebench-pro) is untracked, so a git worktree has none of its own: the
# Evolver tests marked needs_m3 read it through SWEPRO_DIR. When neither SWEPRO_DIR nor this tree has v2/tasks, use the
# main worktree's clone. With no clone anywhere, those tests skip, and a skip fails this script, as it should.
if [ -z "${SWEPRO_DIR:-}" ] && [ ! -d "$ROOT/base_forum/.swebench-pro/v2/tasks" ]; then
  main_tree="$(git -C "$ROOT" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')"
  if [ -n "$main_tree" ] && [ -d "$main_tree/base_forum/.swebench-pro/v2/tasks" ]; then
    export SWEPRO_DIR="$main_tree/base_forum/.swebench-pro"
  fi
fi

declare -a REPORT=()
FAILED=0

# record <suite> <passed> <failed> <skipped> <exit status of the runner>
record() {
  local suite="$1" passed="$2" failed="$3" skipped="$4" rc="$5" verdict=ok
  if [ "$rc" -ne 0 ] || [ "$failed" -ne 0 ] || [ "$skipped" -ne 0 ] || [ "$passed" -eq 0 ]; then verdict=FAIL; FAILED=1; fi
  REPORT+=("$(printf '%-14s %-4s passed %4s   failed %3s   skipped %3s' "$suite" "$verdict" "$passed" "$failed" "$skipped")")
}

# pytest_suite <suite> <dir to run in> <uv run prefix...> -- <pytest args...>
pytest_suite() {
  local suite="$1" dir="$2"; shift 2
  local -a prefix=(); while [ "$1" != -- ]; do prefix+=("$1"); shift; done; shift
  local xml="$TMP/$suite.xml" rc tmp
  echo "== $suite"
  tmp="$(suite_tmp "$suite")" || { echo "cannot create the suite's TMPDIR" >"$TMP/$suite.failures"; record "$suite" 0 1 0 2; return; }
  (cd "$dir" && TMPDIR="$tmp" "${prefix[@]}" python -m pytest -q -rs -p no:cacheprovider --basetemp="$tmp/pytest" --junitxml="$xml" "$@"); rc=$?
  if [ ! -f "$xml" ]; then echo "pytest wrote no report (exit $rc)" >"$TMP/$suite.failures"; record "$suite" 0 1 0 "$rc"; return; fi
  read -r passed failed skipped < <(python3 - "$xml" "$TMP/$suite.failures" <<'PY'
import sys, xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
t = sum(int(s.get("tests", 0)) for s in suites)
f = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
k = sum(int(s.get("skipped", 0)) for s in suites)
with open(sys.argv[2], "w") as out:
    for case in root.iter("testcase"):
        for child in case:
            if child.tag in ("failure", "error"):
                message = (child.get("message") or "").splitlines()
                name = "::".join(x for x in (case.get("classname"), case.get("name")) if x)
                print(f"{'FAILED' if child.tag == 'failure' else 'ERROR'} {name} - {message[0] if message else ''}"[:400], file=out)
print(t - f - k, f, k)
PY
)
  # pytest exit 5 = nothing collected; that is a failure here (a suite with no tests proves nothing).
  record "$suite" "$passed" "$failed" "$skipped" "$rc"
}

# node_suite <suite> <dir> <node --test args...>
node_suite() {
  local suite="$1" dir="$2"; shift 2
  local out="$TMP/$suite.out" rc tmp
  echo "== $suite"
  tmp="$(suite_tmp "$suite")" || { echo "cannot create the suite's TMPDIR" >"$TMP/$suite.failures"; record "$suite" 0 1 0 2; return; }
  (cd "$dir" && TMPDIR="$tmp" node --test "$@") >"$out" 2>&1; rc=$?
  tail -n 12 "$out"
  local passed failed skipped todo
  passed=$(sed -n 's/^# pass \([0-9]*\)$/\1/p' "$out" | tail -1); failed=$(sed -n 's/^# fail \([0-9]*\)$/\1/p' "$out" | tail -1)
  skipped=$(sed -n 's/^# skipped \([0-9]*\)$/\1/p' "$out" | tail -1); todo=$(sed -n 's/^# todo \([0-9]*\)$/\1/p' "$out" | tail -1)
  record "$suite" "${passed:-0}" "${failed:-1}" "$(( ${skipped:-0} + ${todo:-0} ))" "$rc"
  grep -E '^[[:space:]]*not ok ' "$out" >"$TMP/$suite.failures"
  if [ "$rc" -ne 0 ] && [ ! -s "$TMP/$suite.failures" ]; then tail -n 40 "$out" >"$TMP/$suite.failures"; fi
}

# Marker expression for the Evolver suite: deselect what needs a phase 1 tag that HEAD does not contain yet.
evolver_markers() {
  local expr="not sim_full" tag
  for tag in m3 m4 m6a; do
    if ! git -C "$ROOT" merge-base --is-ancestor "phase1-$tag" HEAD 2>/dev/null; then expr="$expr and not needs_$tag"; fi
  done
  echo "$expr"
}

for suite in "${SUITES[@]}"; do
  case "$suite" in
    runtime)
      # The globs are quoted: node --test expands them (the rule-test glob matches nothing before a version folder
      # exists). The coverage test reads this run's collection (the coverage suite), so it is left out here.
      mkdir -p "$TMP/coverage"
      DECORUM_COVERAGE_DIR="$TMP/coverage" node_suite runtime "$KERNEL_PKG" --import ./test/coverage-preload.ts 'test/!(coverage).test.ts' '../versions/**/rules/*.test.ts' ;;
    coverage)
      if [ -f "$KERNEL_PKG/test/coverage.test.ts" ]; then
        # Without a collection from the runtime suite above, the test runs the kernel tests itself with collection on.
        if [ -f "$TMP/runtime.out" ]; then
          DECORUM_COVERAGE_DIR_DONE="$TMP/coverage" node_suite coverage "$KERNEL_PKG" test/coverage.test.ts
        else
          node_suite coverage "$KERNEL_PKG" test/coverage.test.ts
        fi
      else
        echo "== coverage"; echo "coverage: no $KERNEL_PKG/test/coverage.test.ts" >"$TMP/coverage.failures"; record coverage 0 1 0 2
      fi ;;
    typecheck)
      echo "== typecheck"
      if [ -x "$NODE_MODULES/.bin/tsc" ]; then
        (cd "$KERNEL_PKG" && TMPDIR="$(suite_tmp typecheck)" "$NODE_MODULES/.bin/tsc" --noEmit); rc=$?
        if [ $rc -eq 0 ]; then record typecheck 1 0 0 0; else record typecheck 0 1 0 $rc; fi
      else
        echo "typecheck: no tsc under $NODE_MODULES (run npm ci in $KERNEL_PKG)" >&2; record typecheck 0 1 0 2
      fi ;;
    adapter)
      pytest_suite adapter "$ROOT/base_forum/pier_adapter" uv run --with pytest --with-editable . -- tests ;;
    scripts)
      pytest_suite scripts "$ROOT/base_forum" uv run --no-project "${PY_TEST_DEPS[@]}" --with prime-sandboxes==0.5.1 --with-editable "$ROOT/base_forum/pier_adapter" -- scripts/tests \
        --ignore=scripts/tests/test_prime_docker.py ;;
    viewer-py)
      pytest_suite viewer-py "$ROOT/base_forum/viewer" uv run --no-project "${PY_TEST_DEPS[@]}" -- tests ;;
    viewer-node)
      node_suite viewer-node "$ROOT/base_forum/viewer" tests/*.test.mjs ;;
    contracts)
      pytest_suite contracts "$ROOT" uv run --no-project "${PY_TEST_DEPS[@]}" -- decorum/evolver/contracts/tests ;;
    evolver)
      pytest_suite evolver "$ROOT" uv run --no-project "${PY_TEST_DEPS[@]}" -- decorum/evolver/loop/tests \
        -m "$(evolver_markers)" ;;
    evolver-prompt)
      pytest_suite evolver-prompt "$ROOT" uv run --no-project "${PY_TEST_DEPS[@]}" -- decorum/evolver_prompt/loop/tests \
        -m "$(evolver_markers)" ;;
    evolver-silo)
      pytest_suite evolver-silo "$ROOT" uv run --no-project "${PY_TEST_DEPS[@]}" -- decorum/evolver_silo/loop/tests \
        -m "$(evolver_markers)" ;;
    gate)
      pytest_suite gate "$ROOT" uv run --no-project "${PY_TEST_DEPS[@]}" -- decorum/evolver/tests ;;
  esac
done

# The failures again, gathered here because a long suite's output scrolls them away (and $TMP goes on exit).
for suite in "${SUITES[@]}"; do
  if [ -s "$TMP/$suite.failures" ]; then echo; echo "== $suite failures"; cat "$TMP/$suite.failures"; fi
done

echo
echo "== test_all summary"
printf '%s\n' "${REPORT[@]}"
if [ "$FAILED" -ne 0 ]; then echo "test_all: FAILED (a failure, an error, a skip, or a suite that could not run)"; exit 1; fi
echo "test_all: all suites passed with zero skips"
