#!/usr/bin/env bash
# Remove the temporary folders that test runs left in the system temp folder ($TMPDIR, else /tmp).
#
#   base_forum/scripts/clean_tmp.sh               # delete what is older than 6 hours
#   base_forum/scripts/clean_tmp.sh --hours 24    # older than 24 hours
#   base_forum/scripts/clean_tmp.sh --dry-run     # list what it would delete, and the size, and delete nothing
#
# What it deletes: the folders $TMPDIR/decorum-* (kernel, gate and Evolver tests, test_all.sh runs) and pytest's
# $TMPDIR/pytest-of-$USER/pytest-* basetemps when the folder AND everything inside it is older than --hours (by
# modification time), and every $TMPDIR/pytest-of-$USER/garbage-* whatever its age: pytest renames an old basetemp
# to garbage-* to delete it, so nothing uses one, and each new pytest session retries the deletion (it fails on a
# read-only tree), which keeps their times recent. Age is the only test otherwise, so it is safe while other runs are
# active: a folder anything was written into within the window is kept. Tests build read-only trees, so each folder
# is made writable (u+rwX) before it is removed. Symbolic links (pytest-current) and plain files are never touched.
# It prints the size freed.
#
# test_all.sh cleans up after itself; this is for what older runs, killed runs (SIGKILL, a frozen machine) and test
# commands run outside test_all.sh left behind.
set -uo pipefail

HOURS=6 DRY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --hours) [ $# -ge 2 ] || { echo "clean_tmp: --hours needs a number" >&2; exit 2; }; HOURS="$2"; shift ;;
    --hours=*) HOURS="${1#--hours=}" ;;
    -h|--help) sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "clean_tmp: unknown argument '$1' (--hours N, --dry-run)" >&2; exit 2 ;;
  esac
  shift
done
case "$HOURS" in ''|*[!0-9.]*) echo "clean_tmp: --hours must be a number, not '$HOURS'" >&2; exit 2 ;; esac

exec python3 -I - "${TMPDIR:-/tmp}" "$HOURS" "$DRY" <<'PY'
import getpass, os, shutil, stat, sys, time
from pathlib import Path

base, hours, dry = Path(sys.argv[1]), float(sys.argv[2]), sys.argv[3] == "1"
cutoff = time.time() - hours * 3600


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def real_dir(p: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(p).st_mode)
    except OSError:
        return False


def scan(top: Path) -> tuple[float, int]:
    """Newest modification time and disk usage (allocated blocks) of the tree, without following links. A folder
    that cannot be read counts by its own entry only."""
    st = os.lstat(top)
    newest, size, stack = st.st_mtime, st.st_blocks * 512, [str(top)]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for e in entries:
            try:
                s = e.stat(follow_symlinks=False)
            except OSError:
                continue
            newest, size = max(newest, s.st_mtime), size + s.st_blocks * 512
            if stat.S_ISDIR(s.st_mode):
                stack.append(e.path)
    return newest, size


def make_writable(top: Path) -> None:
    """u+rwX on every folder of the tree (a folder is chmod-ed before it is listed), never through a link."""
    stack = [str(top)]
    while stack:
        d = stack.pop()
        try:
            os.chmod(d, stat.S_IMODE(os.lstat(d).st_mode) | stat.S_IRWXU)
            entries = list(os.scandir(d))
        except OSError:
            continue
        stack.extend(e.path for e in entries if e.is_dir(follow_symlinks=False))


candidates = []
try:
    candidates += sorted(p for p in base.iterdir() if p.name.startswith("decorum-") and real_dir(p))
except OSError as e:
    sys.exit(f"clean_tmp: cannot list {base}: {e}")
pytest_root = base / f"pytest-of-{getpass.getuser()}"
if real_dir(pytest_root):
    candidates += sorted(p for p in pytest_root.iterdir()
                         if p.name.startswith(("pytest-", "garbage-")) and real_dir(p))

young = active = done = failed = 0
freed = 0
for c in candidates:
    abandoned = c.parent == pytest_root and c.name.startswith("garbage-")  # any age: pytest gave it up
    try:
        if not abandoned and os.lstat(c).st_mtime > cutoff:
            young += 1
            continue
        newest, size = scan(c)
    except OSError:
        continue  # gone meanwhile
    if not abandoned and newest > cutoff:
        active += 1  # an old folder with something recent inside: in use
        continue
    if dry:
        print(f"{human(size):>10}  {(time.time() - newest) / 3600:6.1f} h  {c}")
        done, freed = done + 1, freed + size
        continue
    make_writable(c)
    size = scan(c)[1]  # now that every folder can be read
    shutil.rmtree(c, ignore_errors=True)
    if os.path.lexists(c):
        left = scan(c)[1]
        failed, freed = failed + 1, freed + size - left
        print(f"clean_tmp: could not delete all of {c} ({human(left)} left)", file=sys.stderr)
    else:
        freed += size
    done += 1

verb = "would free" if dry else "freed"
print(f"clean_tmp: {verb} {human(freed)} in {done} folder(s) under {base} (older than {hours:g} h, or pytest garbage-*); "
      f"kept {young} younger and {active} with recent content" + (f"; {failed} not fully deleted" if failed else ""))
sys.exit(1 if failed else 0)
PY
