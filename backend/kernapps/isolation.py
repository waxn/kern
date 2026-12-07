"""Running app code under its own user.

SECURITY: an app (and every package its build installs) is code you did not necessarily read. In
Docker the worker runs as ``kern`` with just the CAP_SETUID, CAP_SETGID, CAP_CHOWN and CAP_KILL capabilities
(entrypoint.sh), and starts each app's builds and process as a user of its own, uid/gid
``APP_UID_BASE + app id``, through ``setpriv`` with every capability dropped and no_new_privs set.
That user can read its own folder (``apps/<id>/home``) and nothing of Kern's: the data folder is
0711 and everything in it except ``apps/`` is closed to other users (:func:`harden_data_dir`).

Without those capabilities (running Kern from a checkout on your own machine) apps run as the same
user as Kern, which the UI and docs call "not isolated".
"""
from __future__ import annotations

import logging
import os
import resource
import shutil
import signal
import stat
import subprocess
from pathlib import Path
from typing import Callable, Collection

from django.conf import settings

from . import core

log = logging.getLogger("kern.apps")



def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        log.warning("%s is not a number; using %s", name, default)
        return default


APP_UID_BASE = _env_int("KERN_APPS_UID_BASE", 20000)
# Per app user (processes, counted across all of its processes) and per process (open files). 0 or less: no limit.
MAX_PROCS = _env_int("KERN_APPS_MAX_PROCS", 512)
MAX_FILES = _env_int("KERN_APPS_MAX_FILES", 4096)
KILL_ROUNDS = 20  # passes over /proc: a process that forks while being killed is caught by the next one
CAP_CHOWN, CAP_KILL, CAP_SETGID, CAP_SETUID = 0, 5, 6, 7

_isolated: bool | None = None


def _cap_eff() -> int:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("CapEff:"):
                return int(line.split()[1], 16)
    except (OSError, ValueError):
        pass
    return 0


def isolated() -> bool:
    """True when apps run as their own users (needs setpriv and the four capabilities)."""
    global _isolated
    if _isolated is None:
        if os.environ.get("KERN_APPS_ISOLATION", "auto") == "off":
            _isolated = False
        else:
            caps = _cap_eff()
            need = (1 << CAP_SETUID) | (1 << CAP_SETGID) | (1 << CAP_CHOWN) | (1 << CAP_KILL)
            _isolated = (os.geteuid() == 0 or caps & need == need) and shutil.which("setpriv") is not None
            if os.environ.get("KERN_APPS_ISOLATION") == "require" and not _isolated:
                raise RuntimeError("KERN_APPS_ISOLATION=require, but the worker can't switch users "
                                   "(needs setpriv and CAP_SETUID, CAP_SETGID, CAP_CHOWN, CAP_KILL).")
    return _isolated


def uid_of(app_id: int) -> int:
    return APP_UID_BASE + int(app_id)


def wrap(cmd: list[str], app_id: int) -> list[str]:
    """``cmd`` run as the app's own user (or unchanged when isolation is off)."""
    if not isolated():
        return cmd
    uid = uid_of(app_id)
    # A non-zero uid with empty inheritable and ambient sets and no_new_privs ends up with no capabilities.
    # (--bounding-set would need CAP_SETPCAP, which the worker doesn't have.)
    return ["setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups",
            "--inh-caps=-all", "--ambient-caps=-all", "--no-new-privs", "--", *cmd]


def _limit(res: int, want: int) -> tuple[int, tuple[int, int]] | None:
    if want <= 0:
        return None
    _soft, hard = resource.getrlimit(res)
    value = want if hard == resource.RLIM_INFINITY else min(want, hard)  # never above the hard limit: exec would fail
    return res, (value, value)


def limits() -> Callable[[], None]:
    """A ``preexec_fn`` that caps the open files of an app process and, when isolated, the processes of the
    app's user (one app's fork bomb or file leak can't take the server down). The values are worked out
    here, in the parent: the child only calls setrlimit. Without isolation the app runs as Kern's own user,
    whose process count includes Kern's, so RLIMIT_NPROC is left alone."""
    wanted = [_limit(resource.RLIMIT_NOFILE, MAX_FILES)]
    if isolated():
        wanted.append(_limit(resource.RLIMIT_NPROC, MAX_PROCS))
    caps = [w for w in wanted if w is not None]

    def apply():
        for res, value in caps:
            resource.setrlimit(res, value)

    return apply


def _pids_of_uid(uid: int) -> list[int]:
    """Live (not zombie) processes whose real, effective, saved or filesystem uid is ``uid``."""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/status") as f:
                text = f.read()
        except OSError:
            continue
        state, uids = "", []
        for line in text.splitlines():
            if line.startswith("State:"):
                state = line.split()[1] if len(line.split()) > 1 else ""
            elif line.startswith("Uid:"):
                uids = [int(x) for x in line.split()[1:] if x.isdigit()]
        if uid in uids and state not in ("Z", "X"):
            out.append(int(d))
    return out


def kill_processes(app_id: int, spare: Callable[[], Collection[int]] = lambda: ()) -> int:
    """SIGKILL every process of the app's own user except ``spare()`` (the pids of its running release, worked
    out only when there is something to do).
    Catches what escaped its process group (setsid, double fork). Returns how many were killed.

    Only when isolated: without isolation the app's user is Kern's own user, and this would kill Kern."""
    if not isolated():
        return 0
    uid = uid_of(app_id)
    if uid < APP_UID_BASE or uid in (0, os.getuid(), os.geteuid()):
        log.error("refusing to kill the processes of uid %s (app %s)", uid, app_id)
        return 0
    me, killed, spared = os.getpid(), 0, set(spare())
    for _ in range(KILL_ROUNDS):
        victims = [pid for pid in _pids_of_uid(uid) if pid not in spared and pid != me]
        if not victims:
            break
        for pid in victims:
            try:
                os.kill(pid, signal.SIGKILL)
                killed += 1
            except ProcessLookupError:
                pass
            except PermissionError:
                log.error("not allowed to stop pid %s of app %s: the worker needs CAP_KILL", pid, app_id)
                return killed
    if killed:
        log.info("app %s: killed %s leftover process(es)", app_id, killed)
    return killed


class IsolationError(Exception):
    pass


def _chown(p: Path, uid: int, gid: int):
    try:
        os.chown(p, uid, gid, follow_symlinks=False)
    except PermissionError:
        raise IsolationError(f"Kern may not hand {p} to the app's user (the apps service needs CAP_CHOWN).")


def prepare(app_id: int) -> None:
    """Create the app's folders with the right owners. Safe to call again."""
    base = core.app_dir(app_id)
    for d in (base, core.logs_dir(app_id)):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o711)
    os.chmod(core.logs_dir(app_id), 0o700)
    home = core.home_dir(app_id)
    home.mkdir(exist_ok=True)
    _unlink_if_not_folder(app_id, core.releases_dir(app_id))
    if isolated():
        uid = uid_of(app_id)
        if home.stat().st_uid != uid:
            # The app owns its home; Kern (the group) may read it, e.g. to serve a static app's files.
            # chmod first: once the app owns it, Kern may no longer change its mode (no CAP_FOWNER).
            # The setgid bit survives the chown.
            os.chmod(home, 0o2750)
            _chown(home, uid, os.getegid())
        r = run_as(app_id, ["mkdir", "-p", str(core.data_dir(app_id)), str(core.releases_dir(app_id)),
                            str(home / ".cache")])
        if r.returncode:
            raise IsolationError("Could not prepare the app's folder as its own user: "
                                 + r.stderr.decode(errors="replace").strip()[:300])
    else:
        for d in (core.data_dir(app_id), core.releases_dir(app_id), home / ".cache"):
            d.mkdir(parents=True, exist_ok=True)


def _unlink_if_not_folder(app_id: int, path: Path) -> None:
    """``mkdir -p`` is happy with a link to a folder: remove a link (or file) where a folder of the app's belongs.
    The link itself goes, never what it points to."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode):
        return
    log.warning("app %s: %s is not a folder; removing it", app_id, path)
    if isolated():
        run_as(app_id, ["rm", "-f", "--", str(path)])
    else:
        path.unlink(missing_ok=True)


def run_as(app_id: int, cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("env", {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(core.home_dir(app_id)), "LANG": "C.UTF-8"})
    kw.setdefault("preexec_fn", limits())
    return subprocess.run(wrap(cmd, app_id), **kw)


def releases_ok(app_id: int) -> bool:
    """True when ``home/releases`` is a real folder of the app's own, where Kern put it. The app owns its
    home and could replace the folder with a link (to the users' data, say): then Kern must not walk,
    read or delete anything in it."""
    p = core.releases_dir(app_id)
    expected = os.path.join(os.path.realpath(core.apps_root()), str(int(app_id)), "home", "releases")
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return (stat.S_ISDIR(st.st_mode) and os.path.realpath(p) == expected
            and (not isolated() or st.st_uid == uid_of(app_id)))


def remove_tree(app_id: int, path: Path) -> None:
    """Delete a folder (or a link) under the app's home, which the app's own user wrote.

    Never follows a link: when isolated it is deleted only by the app's own user (``rm`` doesn't follow a
    link it is given, and that user can't delete anything of Kern's even through one); otherwise only
    when no folder between home and ``path`` is a link, and a link at ``path`` itself is unlinked."""
    home = core.home_dir(app_id)
    try:
        parts = Path(path).relative_to(home).parts
    except ValueError:
        raise ValueError(f"{path} is not inside the home of app {app_id}")
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"{path} is not a path below the home of app {app_id}")
    cur = home
    for part in ("", *parts[:-1]):
        cur = cur / part if part else cur
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            log.warning("app %s: not removing %s: %s is not a plain folder", app_id, path, cur)
            return
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if isolated():
        run_as(app_id, ["rm", "-rf", "--one-file-system", "--", str(path)], timeout=600)
    elif stat.S_ISDIR(st.st_mode):
        shutil.rmtree(path, ignore_errors=True)
    else:
        os.unlink(path)


def remove_app(app_id: int) -> None:
    """Delete everything of an app on disk. Its processes must be gone first (:func:`kill_processes`)."""
    home = core.home_dir(app_id)
    if home.exists() and isolated():
        # Empty the home as its owner, then remove the (now empty) folder as Kern. ``find`` doesn't follow links.
        run_as(app_id, ["find", str(home), "-mindepth", "1", "-delete"], timeout=600)
    # app_dir and its parents are Kern's; rmtree never follows a link below the folder it is given.
    shutil.rmtree(core.app_dir(app_id), ignore_errors=True)


def harden_data_dir() -> None:
    """Close Kern's own files to other users so app users can't read them (only when isolating)."""
    if not isolated():
        return
    data = Path(settings.DATA_DIR)
    try:
        os.chmod(data, 0o711)
    except OSError:
        log.warning("cannot chmod %s", data)
    apps = core.apps_root()
    for entry in data.iterdir():
        if entry.resolve() == apps.resolve():
            continue
        try:
            mode = entry.lstat().st_mode
            if stat.S_ISLNK(mode):
                continue
            os.chmod(entry, stat.S_IMODE(mode) & ~0o007)
        except OSError:
            log.warning("cannot close %s", entry)
    os.chmod(apps, 0o711)
