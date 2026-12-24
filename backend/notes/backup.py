"""Full workspace backups and restore.

A backup holds everything in the data folder that matters: the database (pages, settings,
bookmarks with their saved pages, the AI key), uploaded files and their versions, and the git
repositories. Downloaded videos are optional ("backup_downloads" in the "data" setting), since
they are large and can be downloaded again. account.json holds the account the backup belongs
to (username, email, password hash) and, for administrators, the server settings, so a new
server can be set up straight from a backup. apps/<slug>/ holds each of the owner's apps: its
settings (app.json) and its own data folder (data/), so one download has everything. offsite.json
says where encrypted copies go (notes/offsite.py), without any key. Not included:
the backups themselves and the secret key (a new one is made when missing), so settings Kern keeps
encrypted (mail and AI keys, an app's environment) only open again on the server that made the backup.
"""
import datetime as dt
import errno
import fcntl
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile

from django.conf import settings
from django.core.management import call_command
from django.db import DatabaseError
from kern import tenancy
from django.utils import timezone

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"^kern-\d{8}-\d{6}(?:-\d+)?(?:-[a-z]+)?\.zip$")
AUTO_RE = re.compile(r"^kern-(\d{8}-\d{6})(?:-\d+)?-auto\.zip$")
_locks: dict = {}


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


# A backup holds whole git repositories (many small files) and possibly videos, so the entry cap is
# generous; the real limit on size is the free disk space, checked before anything is extracted.
RESTORE_MAX_ENTRIES = _env_int("KERN_RESTORE_MAX_ENTRIES", 2_000_000)
RESTORE_DISK_HEADROOM = _env_int("KERN_RESTORE_DISK_HEADROOM", 200 * 1024 * 1024)  # bytes kept free
ACCOUNT_MAX = 1_000_000  # bytes of account.json / manifest.json read into memory


def _bdir():
    return globals().get("BACKUP_DIR") or tenancy.backup_dir()  # BACKUP_DIR: tests point it elsewhere


def __getattr__(name):  # backup.BACKUP_DIR: the active user's backup folder
    if name == "BACKUP_DIR":
        return _bdir()
    raise AttributeError(name)


class _FileLock:
    """A lock shared by every thread and process (Kern runs several web workers): a thread lock for
    this process and flock() on a file for the others. The system lets go of it when a process dies."""

    def __init__(self, path):
        self.path = path
        self._thread = threading.Lock()
        self._fd = None

    def _open(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        return os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)

    def acquire(self, blocking: bool = True) -> bool:
        if not self._thread.acquire(blocking):
            return False
        fd = None
        try:
            fd = self._open()
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BaseException as e:
            if fd is not None:
                os.close(fd)
            self._thread.release()
            if isinstance(e, BlockingIOError):
                return False
            raise
        self._fd = fd
        return True

    def release(self) -> None:
        fd, self._fd = self._fd, None
        os.close(fd)  # lets go of the flock
        self._thread.release()

    def locked(self) -> bool:
        if self._thread.locked():
            return True
        if not os.path.exists(self.path):
            return False
        fd = self._open()
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False


class _UserLock:
    """One job of a kind at a time per user, whichever web worker it runs in."""

    def __init__(self, name: str):
        self.name = name

    def _l(self) -> _FileLock:
        path = str(tenancy.data_dir() / f".{self.name}.lock")
        return _locks.setdefault(path, _FileLock(path))

    def __enter__(self):
        self._l().acquire()

    def __exit__(self, *a):
        self._l().release()

    def locked(self):
        return self._l().locked()


_lock = _UserLock("backup")  # one backup or restore at a time


def read_state(name: str) -> dict:
    """A small JSON file in the user's folder. Kept out of the database, which a restore replaces."""
    try:
        with open(tenancy.data_dir() / name, encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(name: str, value: dict) -> None:
    path = tenancy.data_dir() / name
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{name}-")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def explain(e: BaseException) -> str:
    """Why a backup failed, in words for Settings (the details are in the server log)."""
    if isinstance(e, OSError):
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            return "The disk is full."
        return e.strerror or str(e) or "A file could not be read or written."
    if isinstance(e, sqlite3.OperationalError) and "disk is full" in str(e):
        return "The disk is full."
    if isinstance(e, ValueError):
        return str(e)
    return "Something went wrong; the server log has the details."


def _db_path():
    return tenancy.db_path()


DOWNLOADS = "web"  # media/web/<bookmark>/: videos downloaded for bookmarks


def _data_settings() -> dict:
    from .models import Setting
    cfg = Setting.objects.filter(key="data").values_list("value", flat=True).first() or {}
    return cfg if isinstance(cfg, dict) else {}


def include_downloads_default() -> bool:
    return bool(_data_settings().get("backup_downloads", False))


def _git_root():
    from .gitrepo import root
    return root()


def _walk(base):
    """Files under base as (full path, path relative to base with forward slashes)."""
    for dirpath, _dirs, files in os.walk(base):
        for f in files:
            full = os.path.join(dirpath, f)
            yield full, os.path.relpath(full, base).replace(os.sep, "/")


def _size(path) -> int:
    total = 0
    for full, _rel in _walk(path):
        try:
            total += os.path.getsize(full)
        except OSError:
            pass
    return total


def _latest_migration() -> str:
    from django.db.migrations.recorder import MigrationRecorder
    names = [n for (a, n) in MigrationRecorder(tenancy.conn()).applied_migrations() if a == "notes"]
    return max(names) if names else ""


def _account() -> dict | None:
    """The signed-in owner of this workspace, for restoring onto a fresh server."""
    uid = tenancy.current_uid()
    if uid is None:
        return None
    from django.contrib.auth.models import User
    u = User.objects.filter(id=uid).first()
    if u is None:
        return None
    out = {"username": u.username, "email": u.email, "password": u.password,
           "is_admin": u.is_staff, "date_joined": u.date_joined.isoformat()}
    if u.is_staff:
        from accounts import site
        out["site"] = site.get_all()
    return out


def read_account(zip_path) -> dict | None:
    """account.json from a backup (None for backups made before it existed)."""
    with zipfile.ZipFile(zip_path) as z:
        if "account.json" not in z.namelist():
            return None
        data = json.loads(_read_small(z, "account.json"))
    return data if isinstance(data, dict) else None


def create(kind: str = "manual", downloads: bool | None = None) -> dict:
    """Write kern-YYYYmmdd-HHMMSS[-kind].zip: a consistent copy of the database, all files and
    the git repositories, plus downloaded videos when asked (default: the backup setting)."""
    with _lock:
        return _create(kind, downloads)


TMP_PREFIX = ".backup-work-"  # working folders of _create; any found while the lock is held were left by a crash


def _clean_leftovers() -> None:
    """What a backup cut short (a restart, a full disk) left behind. The caller holds the lock."""
    for n in os.listdir(tenancy.data_dir()):
        if n.startswith(TMP_PREFIX):
            shutil.rmtree(tenancy.data_dir() / n, ignore_errors=True)
    for n in os.listdir(_bdir()):
        if n.endswith(".zip.part") and NAME_RE.match(n[:-5]):
            (_bdir() / n).unlink(missing_ok=True)


def _stage_repo(repo, dest: str) -> bool:
    """A consistent copy of a repository (hard links, so it takes no space). Git may be receiving a
    push or tidying up at the same time: branches are read before objects, so none can name an object
    that is not in the copy, and when an object goes away (repacked into another file) it starts over.
    False if the repository was deleted meanwhile."""
    for attempt in range(6):
        shutil.rmtree(dest, ignore_errors=True)
        try:
            _link_repo(str(repo), dest)
            return True
        except FileNotFoundError:
            if not os.path.isdir(repo):
                shutil.rmtree(dest, ignore_errors=True)
                return False
            time.sleep(0.2 * (attempt + 1))
    raise ValueError(f"The git repository {os.path.basename(repo)} kept changing while it was backed up.")


def _link_repo(repo: str, dest: str) -> None:
    def fail(e):
        raise e

    def take(rel_dir, strict, skip=()):
        for dirpath, dirs, files in os.walk(os.path.join(repo, rel_dir), onerror=fail if strict else None):
            if dirpath == os.path.join(repo, rel_dir):
                dirs[:] = [d for d in dirs if d not in skip]
            dirs[:] = [d for d in dirs if not d.startswith("tmp_")]  # a push still coming in
            out = os.path.join(dest, os.path.relpath(dirpath, repo))
            os.makedirs(out, exist_ok=True)
            for f in files:
                link(os.path.join(dirpath, f), os.path.join(out, f), strict)

    def link(src, dst, strict):
        name = os.path.basename(src)
        if name.endswith(".lock") or name.startswith("tmp_"):  # a write in progress; its result is not final yet
            return
        try:
            try:
                os.link(src, dst)
            except FileNotFoundError:
                raise
            except OSError:  # another disk, or one without hard links
                shutil.copy2(src, dst)
        except FileNotFoundError:
            if strict:
                raise

    os.makedirs(dest)
    # Loose branches, then packed ones (git packs a branch before it removes the loose file), then the
    # rest, then loose objects and last the packs they may be moved into.
    take("refs", False)
    if os.path.exists(os.path.join(repo, "packed-refs")):
        link(os.path.join(repo, "packed-refs"), os.path.join(dest, "packed-refs"), False)
    for e in list(os.scandir(repo)):
        if e.is_dir(follow_symlinks=False):
            if e.name not in ("refs", "objects"):
                take(e.name, False)
        elif e.name != "packed-refs":
            link(e.path, os.path.join(dest, e.name), False)
    take("objects", True, skip=("pack",))
    if os.path.isdir(os.path.join(repo, "objects", "pack")):
        take(os.path.join("objects", "pack"), True)


def _add(z: zipfile.ZipFile, full, name: str, compress_type=zipfile.ZIP_DEFLATED) -> None:
    """Add a file, unless it was deleted since the folder was listed."""
    try:
        z.write(full, name, compress_type=compress_type)
    except FileNotFoundError:
        log.info("backup: %s was removed while the backup was made", name)


def _create(kind: str, downloads: bool | None) -> dict:
    """create() without taking the lock (the caller holds it)."""
    if downloads is None:
        downloads = include_downloads_default()
    _bdir().mkdir(parents=True, exist_ok=True)
    _clean_leftovers()
    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    suffix = "" if kind == "manual" else "-" + kind
    name = f"kern-{stamp}{suffix}.zip"
    n = 1
    while (_bdir() / name).exists():  # several backups within one second
        n += 1
        name = f"kern-{stamp}-{n}{suffix}.zip"
    path = _bdir() / name
    partial = str(path) + ".part"
    tmpdir = tempfile.mkdtemp(dir=tenancy.data_dir(), prefix=TMP_PREFIX)
    try:
        snap = os.path.join(tmpdir, "kern.sqlite3")
        tenancy.conn().ensure_connection()
        dst = sqlite3.connect(snap)
        damaged = False
        try:
            with dst:
                tenancy.conn().connection.backup(dst)  # consistent even while the app is writing
            if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("quick_check found damage")
            from mail import lifecycle as mail_lifecycle
            mail_lifecycle.scrub_backup(dst)  # downloaded messages stay out (they're on the mail server)
            dst.execute("VACUUM")
        except sqlite3.DatabaseError as e:
            if isinstance(e, sqlite3.OperationalError):  # a full disk, say
                raise
            if kind != "prerestore":
                # It must not push the good backups out of the last seven.
                raise ValueError("The database is damaged, so no backup was made. Your older backups are kept; "
                                 "restore one of them.") from e
            damaged = True  # about to be replaced by a good one: keep what there is, as it is
            log.warning("the database is damaged; the safety copy before the restore holds it as it is")
        finally:
            dst.close()
        from .models import Attachment, Card, Document
        from .models_web import WebArchive
        from . import offsite
        git = _git_root()
        git_copy = os.path.join(tmpdir, "git")
        repos = [d for d in sorted(os.listdir(git)) if d.endswith(".git") and os.path.isdir(git / d)
                 and _stage_repo(git / d, os.path.join(git_copy, d))]
        account = _account()

        def ask(fn, default):
            try:
                return fn()
            except DatabaseError:
                if not damaged:
                    raise
                return default

        manifest = {
            "app": "kern", "format": 2, "created_at": timezone.now().isoformat(), "kind": kind,
            "migration": ask(_latest_migration, ""),
            "contents": {"database": True, "files": True, "git": True, "downloads": bool(downloads),
                         "account": account is not None, "server_settings": bool(account and "site" in account),
                         "apps": True},
            "owner": account["username"] if account else None,
            "counts": {"documents": ask(Document.objects.count, 0), "cards": ask(Card.objects.count, 0),
                       "files": ask(Attachment.objects.count, 0), "bookmarks": ask(WebArchive.objects.count, 0),
                       "repositories": len(repos), "apps": len(_owned_apps())},
        }
        if damaged:
            manifest["damaged"] = True
        # strict_timestamps: a file dated before 1980 is stored as 1980 rather than failing the backup.
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            z.write(snap, "kern.sqlite3")
            for full, rel in _walk(tenancy.media_root()):
                if not downloads and rel.startswith(DOWNLOADS + "/"):
                    continue
                # Videos are already compressed: store them as they are (much faster).
                big = rel.startswith(DOWNLOADS + "/")
                _add(z, full, "media/" + rel, zipfile.ZIP_STORED if big else zipfile.ZIP_DEFLATED)
            for repo in repos:
                # Directory entries too: git needs its (often empty) refs/ and objects/ folders.
                copy = os.path.join(git_copy, repo)
                for dirpath, _dirs, _files in os.walk(copy):
                    rel = os.path.relpath(dirpath, copy).replace(os.sep, "/")
                    z.writestr(f"git/{repo}/" + ("" if rel == "." else rel + "/"), b"")
                for full, rel in _walk(copy):
                    z.write(full, f"git/{repo}/{rel}")
            from .git_releases import DIR as RELEASES, base_dir
            for full, rel in _walk(base_dir()):
                if not os.path.basename(rel).startswith(".upload-"):  # an upload in progress
                    _add(z, full, f"{RELEASES}/{rel}", zipfile.ZIP_STORED)
            apps_incomplete = _write_apps(z)
            if apps_incomplete:
                manifest["apps_incomplete"] = apps_incomplete
            if account is not None:
                z.writestr("account.json", json.dumps(account, indent=2))
            target = offsite.portable()
            if target:
                z.writestr("offsite.json", json.dumps(target, indent=2))
            z.writestr("manifest.json", json.dumps(manifest, indent=2))
        with open(partial, "rb") as f:
            os.fsync(f.fileno())  # on the disk before it counts as a backup
        os.replace(partial, path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        if os.path.exists(partial):
            os.unlink(partial)
    prune()
    return info(path)


# An app's settings as they go into a backup. Left out: its id, owner and run state (they belong to the
# server it runs on) and the two secrets Kern hands it, which a server makes anew.
APP_FIELDS = ("slug", "name", "description", "icon", "color", "source", "repo", "git_url", "git_token_enc", "branch",
              "subdir", "auto_deploy", "runtime", "build_cmd", "start_cmd", "health_path", "env_enc", "access",
              "public_paths", "strip_prefix", "enabled")


def _owned_apps() -> list:
    uid = tenancy.current_uid()
    if uid is None:
        return []
    from kernapps.models import App
    return list(App.objects.filter(owner=uid).order_by("slug"))


# What one backup takes from all apps' data folders together. An app writes what it likes there (caches,
# thousands of small files): past this the rest of that app's files are left out and it is marked partial,
# so an app can never make a backup too big, or too many files, to restore.
APPS_MAX_ENTRIES = _env_int("KERN_BACKUP_APPS_MAX_FILES", 50_000)
APPS_MAX_BYTES = _env_int("KERN_BACKUP_APPS_MAX_BYTES", 5 * 1024 ** 3)


def _write_apps(z: zipfile.ZipFile) -> dict:
    """apps/<slug>/app.json and apps/<slug>/data/...: the owner's apps and the data each keeps.
    Returns {slug: "partial" | "skipped"} for apps whose data is not all in the backup.

    SECURITY. The data folder belongs to the app, which can put links in it or swap a folder for one at
    any moment, so it is read through kernapps.safefs (as the app's own data download is): links and
    files of other users are skipped, never followed. Nothing an app does may break the backup: names
    a restore would refuse are left out, and an error in one app skips that app only."""
    from kernapps import dbexplore, safefs
    budget = {"entries": APPS_MAX_ENTRIES, "bytes": APPS_MAX_BYTES}
    notes = {}
    for a in _owned_apps():
        base = f"apps/{a.slug}/"
        z.writestr(base + "app.json", json.dumps({f: getattr(a, f) for f in APP_FIELDS}, indent=2))
        z.writestr(base + "data/", b"")
        entries = None
        try:
            entries = safefs.walk_data(a.id, open_files=True)
            for rel, st, fd in entries:
                name = base + "data/" + rel + ("/" if fd is None else "")
                fits = budget["entries"] > 0 and (fd is None or st.st_size <= budget["bytes"])
                try:
                    name.encode("utf-8")
                    usable = not _unsafe_name(name)
                except UnicodeEncodeError:
                    usable = False
                if not (usable and fits):
                    if fd is not None:
                        os.close(fd)
                    if not fits:
                        notes[a.slug] = "partial"
                    continue
                budget["entries"] -= 1
                if fd is None:
                    z.writestr(name, b"")
                    continue
                budget["bytes"] -= st.st_size
                with open(fd, "rb", closefd=True) as fh, z.open(name, "w", force_zip64=True) as out:
                    left = st.st_size  # what was there when it was opened; a file still growing is cut there
                    while left > 0:
                        chunk = fh.read(min(left, 1 << 20))
                        if not chunk:
                            break
                        out.write(chunk)
                        left -= len(chunk)
        except dbexplore.DbError:
            continue  # no data folder yet, or not a plain one: nothing of the app's to keep
        except Exception:
            log.exception("backup: the data of app %s could not be read", a.slug)
            notes[a.slug] = "skipped"
        finally:
            if entries is not None and hasattr(entries, "close"):
                entries.close()  # closes the folders the walk still holds open
    return notes


def contents_of(manifest: dict) -> dict:
    """What a backup holds. Backups from before format 2 had the database and all files (videos
    included, as they lived under media/) but no git repositories."""
    if manifest.get("format", 1) >= 2:
        return {"database": True, "files": True, "git": False, "downloads": False, "account": False,
                "server_settings": False, "apps": False, **(manifest.get("contents") or {})}
    return {"database": True, "files": True, "git": False, "downloads": True, "account": False, "server_settings": False,
            "apps": False}


def info(path) -> dict:
    st = os.stat(path)
    kind = "manual"
    m = re.search(r"-([a-z]+)\.zip$", os.path.basename(path))
    if m:
        kind = m.group(1)
    contents = None
    try:
        with zipfile.ZipFile(path) as z:
            contents = contents_of(json.loads(z.read("manifest.json")))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        pass
    return {"name": os.path.basename(path), "size": st.st_size,
            "created_at": dt.datetime.fromtimestamp(st.st_mtime, dt.UTC).isoformat(), "kind": kind,
            "contents": contents}


def list_backups() -> list[dict]:
    if not _bdir().exists():
        return []
    items = [info(_bdir() / n) for n in os.listdir(_bdir()) if NAME_RE.match(n)]
    # Newest first, by file time (names alone misorder several backups made in one second).
    return sorted(items, key=lambda i: (os.stat(_bdir() / i["name"]).st_mtime_ns, i["name"]), reverse=True)


def path_for(name: str):
    if not NAME_RE.match(name or ""):
        raise FileNotFoundError(name)
    p = _bdir() / name
    if not p.exists():
        raise FileNotFoundError(name)
    return p


def prune(keep_auto: int = 7, keep_safety: int = 3) -> None:
    items = list_backups()
    for kind, keep in (("auto", keep_auto), ("prerestore", keep_safety)):
        for i in [x for x in items if x["kind"] == kind][keep:]:
            os.remove(_bdir() / i["name"])


def _read_small(z: zipfile.ZipFile, name: str) -> bytes:
    """A small metadata member, refusing one that inflates beyond ACCOUNT_MAX."""
    with z.open(name) as f:
        data = f.read(ACCOUNT_MAX + 1)
    if len(data) > ACCOUNT_MAX:
        raise ValueError("This backup's metadata is too large.")
    return data


def _unsafe_name(n: str) -> bool:
    """A member name that could land outside the folder it is extracted into."""
    if not n or "\\" in n or "\x00" in n or n.startswith("/") or os.path.isabs(n) or re.match(r"^[A-Za-z]:", n):
        return True
    parts = n.split("/")
    if parts[-1] == "":  # a directory entry ("dir/")
        parts = parts[:-1]
    return any(p in ("", ".", "..") for p in parts)


def _inside(dest: str, rel: str) -> str:
    """dest/rel, refusing any rel that resolves outside dest (absolute paths, .., symlinked parents)."""
    if not rel or _unsafe_name(rel):
        raise ValueError("The backup contains unsafe file paths.")
    root = os.path.realpath(dest)
    target = os.path.realpath(os.path.join(root, rel))
    if target != root and not target.startswith(root + os.sep):
        raise ValueError("The backup contains unsafe file paths.")
    return target


def _known_migrations() -> set:
    from django.db.migrations.loader import MigrationLoader
    loader = MigrationLoader(None, ignore_no_migrations=True)
    return {name for (app, name) in loader.disk_migrations if app == "notes"}


def validate(zip_path) -> dict:
    """Check a backup before anything is written: its manifest, every member name, its size and its
    schema. Raises ValueError with a message for the user."""
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        names = {i.filename for i in infos}
        if "manifest.json" not in names or "kern.sqlite3" not in names:
            raise ValueError("This is not a Kern backup (manifest.json or kern.sqlite3 is missing).")
        manifest = json.loads(_read_small(z, "manifest.json"))
        if not isinstance(manifest, dict) or manifest.get("app") != "kern":
            raise ValueError("This is not a Kern backup.")
        if len(infos) > RESTORE_MAX_ENTRIES:
            raise ValueError("This backup has too many files to restore.")
        for i in infos:
            if _unsafe_name(i.filename):
                raise ValueError("The backup contains unsafe file paths.")
    migration = manifest.get("migration")
    if migration and isinstance(migration, str) and migration not in _known_migrations():
        raise ValueError("This backup is from a newer version of Kern. Update Kern first, then restore it.")
    return manifest


def _check_space(zip_path) -> None:
    """Refuse a restore that would fill the disk (the backup is unpacked next to the live data)."""
    with zipfile.ZipFile(zip_path) as z:
        need = sum(i.file_size for i in z.infolist() if not i.filename.startswith("apps/"))  # apps/ is not unpacked
    free = shutil.disk_usage(tenancy.data_dir()).free
    if need + RESTORE_DISK_HEADROOM > free:
        raise ValueError(f"Not enough free disk space to restore this backup "
                         f"(it needs about {need // (1024 * 1024)} MB, {free // (1024 * 1024)} MB are free).")


def restore(zip_path, safety: bool = True) -> dict:
    """Replace the whole workspace with a backup. A safety backup is taken first, unless the
    workspace is brand new (restoring during setup)."""
    manifest = validate(zip_path)
    _check_space(zip_path)
    contents = contents_of(manifest)
    # The safety copy holds whatever the restore replaces (videos too, if the backup brings its own).
    safety_copy = create("prerestore", downloads=contents["downloads"]) if safety else None
    git = _git_root()
    with _lock:
        tmpdir = tempfile.mkdtemp(dir=tenancy.data_dir())
        git_tmp = tempfile.mkdtemp(dir=git.parent, prefix=".git-restore-") if contents["git"] else None
        from .git_releases import DIR as RELEASES, base_dir
        rel_live = str(base_dir())
        rel_tmp = tempfile.mkdtemp(dir=tenancy.data_dir(), prefix=".releases-restore-")
        try:
            def extract(z, prefix, dest):
                os.makedirs(dest, exist_ok=True)
                members = [n for n in z.namelist() if n.startswith(prefix) and n != prefix]
                # Every target is checked before the first byte is written.
                targets = [(n, _inside(dest, n[len(prefix):])) for n in members]
                for n, target in targets:
                    if n.endswith("/"):
                        os.makedirs(target, exist_ok=True)
                        continue
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with z.open(n) as src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out)

            with zipfile.ZipFile(zip_path) as z:
                z.extract("kern.sqlite3", tmpdir)
                media_tmp = os.path.join(tmpdir, "media")
                extract(z, "media/", media_tmp)
                if git_tmp:
                    extract(z, "git/", git_tmp)
                    from . import gitrepo
                    for entry in os.scandir(git_tmp):  # a backup is untrusted input: make its repositories inert
                        if entry.is_dir(follow_symlinks=False):
                            gitrepo.sanitize_repo(entry.path)
                extract(z, RELEASES + "/", rel_tmp)
            db_file = os.path.join(tmpdir, "kern.sqlite3")
            check = sqlite3.connect(db_file)
            ok = check.execute("PRAGMA integrity_check").fetchone()[0]
            has = check.execute("SELECT count(*) FROM sqlite_master WHERE name='notes_document'").fetchone()[0]
            if ok != "ok" or not has:
                check.close()
                raise ValueError("The database in this backup is damaged.")
            # Copy pages into the live database in place: other connections stay valid.
            tenancy.conn().ensure_connection()
            live = tenancy.conn().connection
            check.backup(live)
            check.close()
            tenancy.conn().close()
            media = str(tenancy.media_root())
            current_downloads = os.path.join(media, DOWNLOADS)
            if not contents["downloads"] and os.path.isdir(current_downloads):
                # The backup has no videos: keep the ones on disk rather than lose them.
                shutil.rmtree(os.path.join(media_tmp, DOWNLOADS), ignore_errors=True)
                shutil.move(current_downloads, os.path.join(media_tmp, DOWNLOADS))
            _swap(media_tmp, media)
            if git_tmp:
                _swap(git_tmp, str(git))
                git_tmp = None
            # The restored database has the releases of the backup; their files come with it.
            _swap(rel_tmp, rel_live)
            rel_tmp = None
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
            if git_tmp:
                shutil.rmtree(git_tmp, ignore_errors=True)
            if rel_tmp:
                shutil.rmtree(rel_tmp, ignore_errors=True)
    call_command("migrate", "notes", database=tenancy.current_alias(), interactive=False, verbosity=0)  # backups from older versions
    call_command("migrate", "mail", database=tenancy.current_alias(), interactive=False, verbosity=0)
    from mail import lifecycle as mail_lifecycle
    mail_lifecycle.after_restore()
    _forget_missing_videos()
    from . import offsite
    with zipfile.ZipFile(zip_path) as z:
        if "offsite.json" in z.namelist():
            offsite.adopt(_read_small(z, "offsite.json"))
    return {"restored": manifest, "contents": contents, "safety_backup": safety_copy["name"] if safety_copy else None}


def _swap(new: str, live: str) -> None:
    """Put the folder new in place of live (moving the old one aside until it succeeds)."""
    old = live.rstrip("/") + ".before-restore"
    if os.path.exists(live):  # if not, a restore was cut short and old is the only copy: keep it for now
        shutil.rmtree(old, ignore_errors=True)
        os.replace(live, old)
    shutil.move(new, live)
    shutil.rmtree(old, ignore_errors=True)


def _forget_missing_videos() -> None:
    """Bookmarks whose downloaded video is not on disk go back to "not downloaded"."""
    from .models_web import WebArchive
    for a in WebArchive.objects.exclude(video_path=""):
        if not os.path.isfile(os.path.join(tenancy.media_root(), a.video_path)):
            a.video_path = ""
            a.video_status = ""
            a.save(update_fields=["video_path", "video_status"])


def _last_auto_time():
    """When the newest automatic backup was made, from file names and times only (no zip is opened)."""
    d = _bdir()
    if not d.exists():
        return None
    newest = None
    for n in os.listdir(d):
        if not AUTO_RE.match(n):
            continue
        try:
            t = dt.datetime.fromtimestamp(os.stat(d / n).st_mtime, dt.UTC)
        except OSError:
            continue
        newest = t if newest is None or t > newest else newest
    return newest


STATUS = "backup-status.json"  # {"error", "error_at"} of the last automatic backup, {} after a good one
RETRY = dt.timedelta(hours=1)  # after a failed one


def auto_status() -> dict:
    """For Settings: when the newest automatic backup was made and why the last try failed, if it did."""
    last = _last_auto_time()
    st = read_state(STATUS)
    return {"last_at": last.isoformat() if last else None, "error": st.get("error"), "error_at": st.get("error_at")}


def _parse_time(value):
    try:
        t = dt.datetime.fromisoformat(value)
        return t if t.tzinfo else None
    except (TypeError, ValueError):
        return None


def _auto_due() -> bool:
    if _data_settings().get("auto_backup") is False:
        return False
    now = timezone.now()
    last = _last_auto_time()
    if last and now - last < dt.timedelta(hours=24):
        return False
    failed = _parse_time(read_state(STATUS).get("error_at"))
    return not (failed and now - failed < RETRY)


def run_auto() -> bool:
    """Make the daily backup now if it is due and nothing else is running. Never raises."""
    lock = _lock._l()
    if not lock.acquire(blocking=False):  # another backup or restore started meanwhile
        return False
    try:
        if not _auto_due():  # another web worker just made it
            return False
        try:
            _create("auto", None)
            write_state(STATUS, {})
            return True
        except Exception as e:
            log.exception("the automatic backup of user %s failed", tenancy.current_uid())
            write_state(STATUS, {"error": explain(e), "error_at": timezone.now().isoformat()})
    except Exception:
        log.exception("the automatic backup could not run")
    finally:
        lock.release()
    return False


def maybe_auto_backup() -> None:
    """Daily automatic backup, started in the background when the app is used."""
    if not _auto_due() or _lock.locked():  # cheap early exit; the job itself takes the lock without waiting
        return

    def run():
        try:
            if run_auto():
                from . import offsite
                offsite.sync()
        finally:
            tenancy.close_connections()

    tenancy.spawn(run)


# ------------------------------------------------------------------ scheduler
# Without it a day nobody opens Kern has no backup, though git pushes, mail and apps change things.

TICK = 15 * 60  # seconds between passes
_started = False
_start_lock = threading.Lock()


def tick() -> None:
    """One pass: every user's daily backup if it is due, then its encrypted copy (one user at a time)."""
    from django.contrib.auth import get_user_model

    from . import offsite
    for uid in list(get_user_model().objects.filter(is_active=True).values_list("id", flat=True)):
        if not (tenancy.user_dir(uid) / "kern.sqlite3").exists():
            continue
        try:
            with tenancy.use(uid):
                if _auto_due():
                    run_auto()
                offsite.sync()
        except Exception:
            log.exception("backup pass for user %s failed", uid)
    tenancy.close_connections()


def start() -> None:
    """Run the scheduler in a daemon thread of this process (once). KERN_NO_AUTO_BACKUP=1 turns it off."""
    global _started
    if os.environ.get("KERN_NO_AUTO_BACKUP") or tenancy.testing():
        return
    with _start_lock:
        if _started:
            return
        _started = True

    def loop():
        time.sleep(60)
        while True:
            try:
                tick()
            except Exception:
                log.exception("backup pass failed")
            time.sleep(TICK)

    threading.Thread(target=loop, name="kern-backup", daemon=True).start()


def storage() -> dict:
    size = _size
    db = _db_path()
    db_size = sum(os.path.getsize(p) for p in (db, db + "-wal") if os.path.exists(p))
    from .models import Attachment, Block, Card, Database, Document, DocVersion, Task
    return {
        "database_bytes": db_size,
        "media_bytes": size(tenancy.media_root()),
        "downloads_bytes": size(os.path.join(tenancy.media_root(), DOWNLOADS)),
        "git_bytes": size(_git_root()),
        "backups_bytes": size(_bdir()) if _bdir().exists() else 0,
        "counts": {
            "pages": Document.objects.filter(entry_of__isnull=True, trashed_at__isnull=True).count(),
            "entries": Document.objects.filter(entry_of__isnull=False, trashed_at__isnull=True).count(),
            "databases": Database.objects.count(), "blocks": Block.objects.count(),
            "cards": Card.objects.count(), "tasks": Task.objects.count(), "files": Attachment.objects.count(),
            "versions": DocVersion.objects.count(),
            "trashed": Document.objects.filter(trashed_at__isnull=False).count(),
        },
        "data_dir": str(tenancy.data_dir()),
    }
