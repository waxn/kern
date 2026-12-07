"""Opening files in an app's folder without following anything the app controls.

SECURITY. Kern (the gateway, the AI builder's ``http_request``, the data download) reads files the app's
own user wrote, but runs as ``kern``, which can read all of Kern's data. The app can put symbolic links
anywhere in its folder, and swap a folder for a link while Kern is looking. So nothing here ever opens a
path in one go: it starts at the app's home (whose parent belongs to Kern, so the app cannot replace it)
and opens every component relative to the one before with ``O_NOFOLLOW``. A link anywhere is refused,
not followed, and there is no moment between a check and the open for the app to swap something.
When apps are isolated every folder and file must also belong to the app's user: a hard link to one
of Kern's files is owned by ``kern`` and is refused.
"""
from __future__ import annotations

import os
import posixpath
import stat
from pathlib import Path
from typing import Iterator, NamedTuple

from . import core, isolation

O_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# O_NONBLOCK: opening a FIFO the app planted never hangs Kern.
O_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
MAX_DEPTH = 64  # folders below the data folder that the download walks into


class StaticFile(NamedTuple):
    fd: int  # open, read-only; the caller closes it
    st: os.stat_result
    name: str  # the file's own name (for its content type)


def home_path(app_id: int) -> str:
    """The app's home, through Kern's own folders only (never through a link)."""
    return os.path.join(os.path.realpath(core.apps_root()), str(int(app_id)), "home")


def owned(st: os.stat_result, app_id: int) -> bool:
    """When apps are isolated, everything Kern reads for an app must belong to the app's user."""
    return not isolation.isolated() or st.st_uid == isolation.uid_of(app_id)


def _checked(fd: int, app_id: int, want_dir: bool) -> os.stat_result:
    st = os.fstat(fd)
    kind_ok = stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode)
    if not kind_ok or not owned(st, app_id):
        os.close(fd)
        raise PermissionError("not a plain file or folder of the app")
    return st


def _open_dirs(app_id: int, parts: list[str]) -> int:
    """An fd of home/<parts…>, every component opened with O_NOFOLLOW. Raises OSError."""
    fd = os.open(home_path(app_id), O_DIR)
    _checked(fd, app_id, want_dir=True)
    for part in parts:
        try:
            nxt = os.open(part, O_DIR, dir_fd=fd)
        finally:
            os.close(fd)
        _checked(nxt, app_id, want_dir=True)
        fd = nxt
    return fd


def segments(rel: str) -> list[str] | None:
    """The components of a path inside an app (``a/b/c``), or None when it tries to leave it."""
    if "\0" in rel or "\\" in rel:
        return None
    parts = [p for p in rel.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return None
    return parts


def _root_parts(app_id: int, root: Path) -> list[str] | None:
    """``root`` (a folder under the app's home, as Kern built the path) as components below home."""
    try:
        rel = Path(root).relative_to(core.home_dir(app_id)).as_posix()
    except ValueError:
        return None
    rel = posixpath.normpath(rel)
    if rel == ".":
        return []
    return segments(rel)


def _open_file(dir_fd: int, parts: list[str], app_id: int) -> StaticFile | None:
    """``parts`` below ``dir_fd``: a regular file, or the index.html of a folder. None when there is none."""
    opened: list[int] = []
    cur = dir_fd
    try:
        for part in parts[:-1]:
            cur = os.open(part, O_DIR, dir_fd=cur)
            opened.append(cur)
            _checked(cur, app_id, want_dir=True)
        name = parts[-1] if parts else "index.html"
        fd = os.open(name, O_FILE, dir_fd=cur)
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            opened.append(fd)
            if not owned(st, app_id):
                return None
            name = "index.html"
            fd = os.open(name, O_FILE, dir_fd=fd)
            st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or not owned(st, app_id):
            os.close(fd)
            return None
        return StaticFile(fd, st, name)
    except OSError:  # missing, a link (ELOOP), not a folder, or refused by _checked
        return None
    finally:
        for fd in opened:
            try:
                os.close(fd)
            except OSError:
                pass


def open_static(app_id: int, root: Path, rel: str) -> StaticFile | None:
    """The file a static app serves for ``rel`` (already percent-decoded) from ``root``.

    A folder serves its index.html; a missing path whose last part has no extension serves the root's
    index.html (single-page apps). None for anything else, including every path that leaves ``root``,
    passes through a link or is not a regular file of the app's."""
    root_parts = _root_parts(app_id, root)
    parts = segments(rel)
    if root_parts is None or parts is None:
        return None
    try:
        root_fd = _open_dirs(app_id, root_parts)
    except OSError:
        return None
    try:
        found = _open_file(root_fd, parts, app_id)
        if found is None and (not parts or "." not in parts[-1]):
            found = _open_file(root_fd, [], app_id)
        return found
    finally:
        os.close(root_fd)


def walk_data(app_id: int, open_files: bool = False) -> Iterator[tuple[str, os.stat_result, int | None]]:
    """Every folder and regular file in the app's data folder: ``(path inside it, stat, fd)``.

    ``fd`` is None for folders, and for files unless ``open_files`` (then it is open read-only and the
    caller closes it; its ``stat`` is that of the open file). Links, devices, FIFOs, sockets and
    anything owned by another user are skipped, never followed. Raises dbexplore.DbError when the data
    folder itself is not a plain folder of the app's."""
    from . import dbexplore

    root = dbexplore.data_root(app_id)
    rel_home = root.relative_to(Path(home_path(app_id))).parts
    try:
        top = _open_dirs(app_id, list(rel_home))
    except OSError:
        raise dbexplore.DbError("The app's data folder is not a plain folder, so Kern will not open anything in it.", 403)
    stack: list[tuple[int, str, int]] = [(top, "", 0)]
    try:
        while stack:
            dir_fd, prefix, depth = stack.pop()
            try:
                with os.scandir(dir_fd) as it:
                    names = sorted(e.name for e in it)
                for name in names:
                    rel = f"{prefix}{name}"
                    try:
                        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                    except OSError:
                        continue
                    if not owned(st, app_id):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if depth >= MAX_DEPTH:
                            continue
                        try:
                            sub = os.open(name, O_DIR, dir_fd=dir_fd)
                        except OSError:
                            continue
                        try:
                            sub_st = _checked(sub, app_id, want_dir=True)
                        except OSError:
                            continue
                        yield rel, sub_st, None
                        stack.append((sub, rel + "/", depth + 1))
                    elif stat.S_ISREG(st.st_mode):
                        if not open_files:
                            yield rel, st, None
                            continue
                        try:
                            fd = os.open(name, O_FILE, dir_fd=dir_fd)
                        except OSError:
                            continue
                        try:
                            fst = _checked(fd, app_id, want_dir=False)
                        except OSError:
                            continue
                        yield rel, fst, fd
            finally:
                os.close(dir_fd)
    finally:
        for fd, _p, _d in stack:
            os.close(fd)
