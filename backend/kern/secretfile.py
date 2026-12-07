"""Create a small secret file exactly once, safely when several processes start at the same time.

The content is written to a private temporary file next to the target, flushed to disk, and then
hard-linked into place. ``os.link`` fails if the target already exists, so the first process wins
and every other one reads what it wrote; nobody ever sees a half-written or empty file.

No Django imports here: kern/settings.py uses it before settings exist.
"""
from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable
from pathlib import Path

_READ_TRIES = 50  # x 0.1 s: how long to wait for a file another process is still creating


def read_or_create(path: Path, make: Callable[[], bytes]) -> bytes:
    """The stripped content of ``path``, creating it with ``make()`` (mode 0600) if it is missing."""
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(make())
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass  # another process was first: use its file
            except OSError:
                _create_exclusive(path, tmp.read_bytes())  # a file system without hard links
        finally:
            tmp.unlink(missing_ok=True)
    for _ in range(_READ_TRIES):
        data = path.read_bytes().strip()
        if data:
            return data
        time.sleep(0.1)  # only an older Kern (plain write) could leave it empty for a moment
    raise RuntimeError(f"{path} is empty. Delete it and start again to create a new one.")


def _create_exclusive(path: Path, data: bytes) -> None:
    """Fallback without os.link: create-if-missing, then write. Readers wait while it is empty."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
