"""Atomic writes (02 EA-10), the one helper of `archive.py` and `digest.py`: write `<name>.tmp`, flush it to disk,
rename it over `<name>`, then flush the folder. A failed write leaves neither the file nor `<name>.tmp`.
`fsync_file` and `fsync_dir` are the two flushes, also used for a folder built under a temporary name."""

from __future__ import annotations

import json
import os
from pathlib import Path


def fsync_dir(path: str | os.PathLike) -> None:
    """Flush a folder's entries (a rename or a new file in it) to disk."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_file(f) -> None:
    """Flush an open file's buffers and contents to disk."""
    f.flush()
    os.fsync(f.fileno())


def write_text_atomic(path: str | os.PathLike, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            fsync_file(f)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    fsync_dir(path.parent)


def write_json_atomic(path: str | os.PathLike, obj: object) -> None:
    write_text_atomic(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
