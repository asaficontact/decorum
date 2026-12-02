#!/usr/bin/env python3
"""The local launcher's version and job record (phase 1 W3.5, W3.8; B-5, B-6; contracts/layouts.md section 9.3).

    python3 base_forum/scripts/job_record.py version <VERSION>
        resolve VERSION (a name under decorum/versions/ or the path of a version folder, cli.md 7.2) and print one
        line: <name> TAB <absolute folder> TAB <the adapter kwarg value>. The kwarg is the name for a named version
        and the absolute folder otherwise. Exit 2 with the reason (an unknown name lists the known versions).
    python3 base_forum/scripts/job_record.py rule-mode --version-dir DIR --mode M [ENTRY...]
        check the rule-mode entries (cli.md 5.2, 7.2: all=enforce, all=describe_only, <rule-key>=describe_only; a
        rule key the version does not have, all=enforce with all=describe_only, or anything but all=enforce outside
        forum mode exits 2) and print {"rule_mode": ..., "rule_modes": {...}} as one JSON line.
    python3 base_forum/scripts/job_record.py build --version-dir DIR --mode M --tasks ID[,ID...] --concurrency N
            --manager-model X --manager-thinking T [--member-model Y --member-thinking U] [--dataset REF]
            [--override section.key=value]... [--rule-mode ENTRY]... --out FILE
        write the job config's `decorum` member (layouts.md 9.3) to FILE: the version, both content hashes (computed
        with `node decorum/kernel/src/main.ts hash`, so node must be on PATH or DECORUM_NODE set), the mode, rule mode, overrides,
        dataset, tasks and the run environment. Exit 2 on any error.
    python3 base_forum/scripts/job_record.py add <job folder> <record file>
        add the record as the top-level member `decorum` of <job folder>/config.json (Pier's job config), keeping
        every other member. Exit 1 when the job has no config.json.

run_baseline.sh builds the record before Pier starts and adds it once Pier has exited (Pier writes config.json when
the job starts and ignores unknown members when it reads it again). Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DECORUM_DIR = Path(os.environ["DECORUM_ROOT"]) / "decorum" if os.environ.get("DECORUM_ROOT") else ROOT / "decorum"
VERSIONS_DIR = DECORUM_DIR / "versions"
VERSION_NAME = re.compile(r"(v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+)")
THINKING = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
MODES = ("forum", "single", "vote", "peer-review", "lead")
PI_PACKAGE = "node_modules/@earendil-works/pi-coding-agent"


class RecordError(Exception):
    """A reason to exit 2, named."""


def known_versions(versions_dir: Path = VERSIONS_DIR) -> list[str]:
    if not versions_dir.is_dir():
        return []
    return sorted(p.name for p in versions_dir.iterdir() if p.is_dir() and (p / "manifest.json").is_file())


def resolve_version(value: str, versions_dir: Path = VERSIONS_DIR) -> tuple[str, Path, str]:
    """(name, absolute folder, kwarg) for VERSION; the same rule as the adapter's resolve_version (B-2)."""
    text = value.strip()
    if not text:
        raise RecordError("VERSION must be a version name or the path of a version folder")
    folder = None
    kwarg = None
    if "/" not in text and text not in (".", ".."):
        named = versions_dir / text
        if named.is_dir():
            folder, kwarg = named.resolve(), text
    if folder is None:
        path = Path(text).expanduser()
        if path.is_dir():
            folder = path.resolve()
            kwarg = str(folder)
    if folder is None:
        known = ", ".join(known_versions(versions_dir)) or f"none in {versions_dir}"
        raise RecordError(f"no version '{text}': give a version name ({known}) or the path of a version folder")
    manifest = folder / "manifest.json"
    try:
        name = json.loads(manifest.read_text()).get("name")
    except OSError:
        raise RecordError(f"the version folder {folder} has no manifest.json") from None
    except (ValueError, AttributeError):
        raise RecordError(f"{manifest} is not a JSON object") from None
    if not isinstance(name, str) or not VERSION_NAME.fullmatch(name):
        raise RecordError(f"{manifest} has no valid name (v<3 digits>-<words> or c-<words>), got {name!r}")
    assert kwarg is not None
    return name, folder, kwarg


def node_hash(args: list[str], decorum_dir: Path = DECORUM_DIR) -> str:
    """One `main.ts hash` command (cli.md section 4)."""
    node = os.environ.get("DECORUM_NODE") or shutil.which("node")
    if not node:
        raise RecordError("node is not on PATH (or set DECORUM_NODE): the job record hashes the kernel and the version "
                          "with `node decorum/kernel/src/main.ts hash`")
    p = subprocess.run([node, str(decorum_dir / "kernel" / "src" / "main.ts"), "hash", *args], capture_output=True,
                       text=True, timeout=120)
    sha = p.stdout.strip()
    if p.returncode != 0 or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise RecordError(f"hash {' '.join(args)} failed (exit {p.returncode}): {(p.stderr or p.stdout).strip()}")
    return sha


def pi_version(decorum_dir: Path = DECORUM_DIR) -> str:
    """The pi package's version in kernel/package-lock.json (B-6)."""
    lock = decorum_dir / "kernel" / "package-lock.json"
    try:
        version = json.loads(lock.read_text())["packages"][PI_PACKAGE]["version"]
    except (OSError, ValueError, KeyError, TypeError):
        version = None
    if not isinstance(version, str) or not version:
        raise RecordError(f"no version of {PI_PACKAGE} in {lock}")
    return version


def override_value(text: str) -> object:
    """An override's value as a JSON value: a whole number, a number, or the text."""
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    if re.fullmatch(r"-?[0-9]+\.[0-9]+", text):
        return float(text)
    return text


RULE_KEY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")


def version_rule_keys(folder: Path) -> list[str]:
    """The rule keys of a version folder: its rules/<key>.ts files, test files excluded (R-9, R-16)."""
    rules = folder / "rules"
    if not rules.is_dir():
        return []
    return sorted(p.name[:-3] for p in rules.iterdir() if p.name.endswith(".ts") and not p.name.endswith(".test.ts"))


def rule_modes(entries: list[str], mode: str, folder: Path) -> dict:
    """`rule_mode` and `rule_modes` of the rule-mode entries (TR-5, B-6), checked as cli.md 5.2 says."""
    keys = version_rule_keys(folder)
    alls: set[str] = set()
    described: set[str] = set()
    for e in entries:
        target, _, m = e.partition("=")
        if target == "all" and m in ("enforce", "describe_only"):
            alls.add(m)
        elif target != "all" and RULE_KEY.fullmatch(target) and m == "describe_only":
            if target not in keys:
                raise RecordError(f"RULE_MODE: version {folder.name} has no rule {target!r} (its rules: {', '.join(keys)})")
            described.add(target)
        else:
            raise RecordError(f"RULE_MODE: {e!r} is not all=enforce, all=describe_only or <rule-key>=describe_only")
    if len(alls) > 1:
        raise RecordError("RULE_MODE: all=enforce and all=describe_only cannot be combined")
    if mode != "forum" and any(e != "all=enforce" for e in entries):
        raise RecordError(f"RULE_MODE: mode {mode} loads no rule; only all=enforce is accepted")
    if "describe_only" in alls:
        return {"rule_mode": "describe_only", "rule_modes": {k: "describe_only" for k in keys}}
    if described:
        return {"rule_mode": "per_rule", "rule_modes": {k: "describe_only" for k in sorted(described)}}
    return {"rule_mode": "enforce", "rule_modes": {}}


def build(a: argparse.Namespace, decorum_dir: Path = DECORUM_DIR) -> dict:
    if a.mode not in MODES:
        raise RecordError(f"mode must be one of {', '.join(MODES)}, got {a.mode!r}")
    tasks = [t for t in a.tasks.split(",") if t]
    if not tasks or len(set(tasks)) != len(tasks):
        raise RecordError("tasks must be one or more distinct task ids")
    if a.concurrency < 1:
        raise RecordError("concurrency must be at least 1")
    single = a.mode == "single"
    for name, level in (("manager thinking", a.manager_thinking), ("member thinking", a.member_thinking)):
        if level is not None and level not in THINKING:
            raise RecordError(f"{name} must be one of {', '.join(THINKING)}, got {level!r}")
    if not single and (not a.member_model or not a.member_thinking):
        raise RecordError(f"mode {a.mode} needs the member model and thinking")
    overrides: dict[str, object] = {}
    for item in a.override:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_.-]*", key):
            raise RecordError(f"an override is section.key=value, got {item!r}")
        overrides[key] = override_value(value)
    name, folder, _ = resolve_version(str(a.version_dir))
    return {
        "schema_version": 1,
        "version": name,
        "version_dir": str(folder),
        "version_sha256": node_hash(["version", str(folder)], decorum_dir),
        "kernel_sha256": node_hash(["kernel"], decorum_dir),
        "mode": a.mode,
        **rule_modes(list(a.rule_mode or []), a.mode, folder),
        "overrides": overrides,
        "dataset": a.dataset or None,
        "tasks": tasks,
        "backend": "local",
        "concurrency": a.concurrency,
        "models": {"manager": a.manager_model, "member": None if single else a.member_model},
        "thinking": {"manager": a.manager_thinking, "member": None if single else a.member_thinking},
        "host_arch": os.uname().machine,
        "pi_version": pi_version(decorum_dir),
        # Local task images are built by Pier during the run: their digests are unknown when the job starts.
        "task_images": {t: None for t in tasks},
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def add(job: Path, record_file: Path) -> None:
    """Add the record to <job>/config.json as `decorum`, replacing the file atomically."""
    config_path = job / "config.json"
    config = json.loads(config_path.read_text())
    if not isinstance(config, dict):
        raise ValueError(f"{config_path} is not a JSON object")
    config["decorum"] = json.loads(record_file.read_text())
    fd, tmp = tempfile.mkstemp(prefix=".config.", suffix=".json", dir=job)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(config, indent=4) + "\n")
        os.replace(tmp, config_path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("version", help="resolve VERSION: <name> TAB <folder> TAB <kwarg>")
    v.add_argument("value")
    b = sub.add_parser("build", help="write the job config's decorum member")
    b.add_argument("--version-dir", required=True)
    b.add_argument("--mode", required=True)
    b.add_argument("--tasks", required=True)
    b.add_argument("--concurrency", required=True, type=int)
    b.add_argument("--manager-model", required=True)
    b.add_argument("--manager-thinking", required=True)
    b.add_argument("--member-model")
    b.add_argument("--member-thinking")
    b.add_argument("--dataset")
    b.add_argument("--override", action="append", default=[])
    b.add_argument("--rule-mode", action="append", default=[])
    b.add_argument("--out", required=True, type=Path)
    r = sub.add_parser("rule-mode", help="check rule-mode entries and print rule_mode and rule_modes as JSON")
    r.add_argument("--version-dir", required=True)
    r.add_argument("--mode", required=True)
    r.add_argument("entries", nargs="*")
    d = sub.add_parser("add", help="add the record to <job>/config.json")
    d.add_argument("job", type=Path)
    d.add_argument("record", type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "version":
            name, folder, kwarg = resolve_version(a.value)
            print(f"{name}\t{folder}\t{kwarg}")
        elif a.cmd == "rule-mode":
            _, folder, _ = resolve_version(str(a.version_dir))
            print(json.dumps(rule_modes(list(a.entries), a.mode, folder)))
        elif a.cmd == "build":
            a.out.write_text(json.dumps(build(a), indent=2) + "\n")
        else:
            try:
                add(a.job, a.record)
            except (OSError, ValueError) as e:
                print(f"job_record: could not add the decorum record to {a.job / 'config.json'}: {e}", file=sys.stderr)
                return 1
    except RecordError as e:
        print(f"job_record: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
