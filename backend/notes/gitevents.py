"""What happens after a push, whichever way it arrived (smart HTTP, SSH).

Callers snapshot the refs with :func:`snapshot` before running ``git-receive-pack`` and call
:func:`after_push` once it exits, whatever its exit code (a client that disconnects can leave
updated refs behind). That compares the refs with the snapshot, does Kern's own bookkeeping (HEAD,
last push, stats cache) and then hands the list of changed refs to every registered listener (CI,
mirrors, webhooks…) on a background thread, so a slow listener never holds up the git client.

Two pushes to one repository can overlap, and then each one's before/after comparison also sees
the other's refs. The comparison therefore runs under a per-repository file lock (pushes arrive in
several processes: web workers, the SSH server) and remembers which ref values were already
reported (``kern-pushed.json``), so every update reaches the listeners once. When two pushes
overlap exactly like that, an update can be attributed to the other push's pusher.

Register a listener from your own module with ``@gitevents.on_push`` and add the module to
:data:`LISTENER_MODULES` so it is imported before the first push.
"""
import fcntl
import importlib
import json
import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from kern import tenancy

from . import gitrepo as g

log = logging.getLogger(__name__)

ZERO = "0" * 40
LOCK_FILE = "kern-push.lock"
REPORTED_FILE = "kern-pushed.json"  # ref -> the value last handed to listeners
LOCK_WAIT = 30  # seconds

# Modules that register push listeners; imported lazily on the first push.
LISTENER_MODULES: list[str] = [
    "notes.ci",
    "notes.gitmirrors",
    "notes.gitwebhooks",
    "kernapps.events",
]

_listeners = []
_loaded = False


@dataclass(frozen=True)
class RefUpdate:
    ref: str  # full name, e.g. refs/heads/main
    old: str  # ZERO when the ref was created
    new: str  # ZERO when the ref was deleted

    @property
    def created(self) -> bool:
        return self.old == ZERO

    @property
    def deleted(self) -> bool:
        return self.new == ZERO

    @property
    def branch(self) -> str | None:
        return self.ref[len("refs/heads/"):] if self.ref.startswith("refs/heads/") else None

    @property
    def tag(self) -> str | None:
        return self.ref[len("refs/tags/"):] if self.ref.startswith("refs/tags/") else None


@dataclass(frozen=True)
class PushEvent:
    uid: int  # the owner of the repository (whose tenant is active)
    repo: str  # repository name
    path: Path
    updates: tuple[RefUpdate, ...]
    pusher: str  # who pushed: a username, or e.g. "token:ci" / "key:laptop"
    via: str  # "http" or "ssh"


def on_push(fn):
    """Register ``fn(event: PushEvent)``. It runs with the owner's tenant active."""
    _listeners.append(fn)
    return fn


def _load():
    global _loaded
    if not _loaded:
        for m in LISTENER_MODULES:
            importlib.import_module(m)
        _loaded = True


class Snapshot(dict):
    """refname → object SHA, plus when it was taken (``taken``, seconds since the epoch)."""
    taken = 0.0


def snapshot(path: Path) -> Snapshot:
    """refname → object SHA for every branch and tag."""
    out = Snapshot()
    out.taken = time.time()
    raw = g.text(path, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags", check=False)
    for line in raw.splitlines():
        ref, _, sha = line.partition(" ")
        if ref and sha:
            out[ref] = sha
    return out


def diff(before: dict[str, str], after: dict[str, str]) -> list[RefUpdate]:
    ups = []
    for ref in sorted(set(before) | set(after)):
        old, new = before.get(ref, ZERO), after.get(ref, ZERO)
        if old != new:
            ups.append(RefUpdate(ref, old, new))
    return ups


@contextmanager
def _repo_lock(path: Path):
    """An exclusive lock on the repository's push bookkeeping, across processes. After LOCK_WAIT
    seconds it goes ahead without the lock (a stuck holder must not stop every later push)."""
    fd = None
    try:
        fd = os.open(path / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    log.warning("push lock of %s is held for too long; going ahead without it", path.name)
                    break
                time.sleep(0.05)
    except OSError:
        log.exception("could not open the push lock of %s", path.name)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)  # releases the lock


def _unreported(path: Path, updates: list[RefUpdate], since: float) -> list[RefUpdate]:
    """The updates that no other push has reported since ``since`` (when this push's "before" snapshot
    was taken: only a push overlapping this one can have reported the same change); records them as
    reported. An older report of the same value is a different update (the ref was deleted and pushed
    again in between). Call under _repo_lock."""
    f = path / REPORTED_FILE
    try:
        seen = json.loads(f.read_text())
        if not isinstance(seen, dict):
            seen = {}
    except (OSError, ValueError):
        seen = {}

    def dup(u):
        rec = seen.get(u.ref)
        return isinstance(rec, list) and len(rec) == 2 and rec[0] == u.new and isinstance(rec[1], (int, float)) \
            and rec[1] >= since

    fresh = [u for u in updates if not dup(u)]
    if not fresh:
        return fresh
    now = time.time()
    for u in fresh:
        seen[u.ref] = [u.new, now]
    if len(seen) > 2000:  # only overlapping pushes need these: forget old ones
        seen = {k: v for k, v in seen.items() if isinstance(v, list) and len(v) == 2 and v[1] > now - 86400}
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(seen))
    os.replace(tmp, f)
    return fresh


def after_push(uid: int, name: str, path: Path, before: dict[str, str], pusher: str, via: str,
               background: bool = True) -> list[RefUpdate]:
    """Compare the refs with ``before`` (a snapshot taken before receive-pack ran), do Kern's
    bookkeeping when any moved, then notify listeners. Call with the owner's tenant active, whatever
    receive-pack's exit code. Returns the ref updates (each one reported by exactly one push)."""
    try:
        with _repo_lock(path):
            updates = _unreported(path, diff(before, snapshot(path)), getattr(before, "taken", 0.0))
    except (g.GitError, OSError):
        log.exception("could not compare the refs of %s after a push", name)
        updates = []
    if not updates:
        return updates
    try:
        g.fix_head(path)
        g.write_meta(path, last_push=g.now_iso())
        (path / g.STATS_FILE).unlink(missing_ok=True)
    except (OSError, g.GitError):
        log.exception("post-push bookkeeping failed for %s", name)
    _load()
    if not _listeners:
        return updates
    event = PushEvent(uid, name, path, tuple(updates), pusher, via)
    if background and not tenancy.testing():
        tenancy.spawn(_notify, event)
    else:
        with tenancy.use(uid):
            _notify(event)
    return updates


def _notify(event: PushEvent):
    for fn in list(_listeners):
        try:
            fn(event)
        except Exception:  # one broken listener must not stop the others
            log.exception("push listener %s failed for %s", getattr(fn, "__name__", fn), event.repo)
