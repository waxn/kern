"""A restored backup is untrusted: its git repositories must not be able to name programs to run."""
import os
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from notes import gitrepo as g


class SanitizeRepo(SimpleTestCase):
    def test_hostile_repo_is_made_inert(self):
        with tempfile.TemporaryDirectory() as d, override_settings(KERN_GIT_ROOT=d):
            repo = Path(d) / "x.git"
            e = {"PATH": os.environ["PATH"], "HOME": d, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                 "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b.c", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@b.c"}
            run = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, env=e, check=True, capture_output=True)
            run("init", "-q", "--bare", "--initial-branch=main", str(repo))
            work = Path(d) / "w"
            run("init", "-q", "--initial-branch=main", str(work))
            (work / "f.txt").write_text("one\n")
            run("add", ".", cwd=work)
            run("commit", "-qm", "one", cwd=work)
            (work / "f.txt").write_text("two\n")
            run("commit", "-qam", "two", cwd=work)
            run("push", "-q", str(repo), "main", cwd=work)
            marker = Path(d) / "PWNED"
            run("config", "-f", str(repo / "config"), "diff.pwn.textconv", f"sh -c 'touch {marker}; cat' --")
            run("config", "-f", str(repo / "config"), "credential.helper", f"!touch {marker}")
            (repo / "info").mkdir(exist_ok=True)
            (repo / "info" / "attributes").write_text("f.txt diff=pwn\n")
            (repo / "hooks").mkdir(exist_ok=True)
            (repo / "hooks" / "post-update").write_text("#!/bin/sh\ntouch " + str(marker) + "\n")
            (repo / "objects" / "info").mkdir(parents=True, exist_ok=True)
            (repo / "objects" / "info" / "alternates").write_text("/etc\n")

            g.sanitize_repo(repo)

            self.assertFalse((repo / "hooks").exists())
            self.assertFalse((repo / "info" / "attributes").exists())
            self.assertFalse((repo / "objects" / "info" / "alternates").exists())
            cfg = (repo / "config").read_text()
            self.assertNotIn("textconv", cfg)
            self.assertNotIn("credential", cfg)
            self.assertIn("bare = true", cfg)
            # Kern's own diff still works, and nothing ran.
            out = g.git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "main~1", "main").decode()
            self.assertIn("+two", out)
            self.assertFalse(marker.exists())


# --------------------------------------------------------------- restoring an uploaded backup

import datetime as dt  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import zipfile  # noqa: E402
from unittest import mock  # noqa: E402

from django.test import TestCase  # noqa: E402

from notes import backup  # noqa: E402


def _backup_zip(path, extra=(), manifest=None):
    """A minimal backup: manifest, a placeholder database, and extra (name, bytes) members."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest or {"app": "kern", "format": 2, "contents": {}}))
        z.writestr("kern.sqlite3", b"not a database")
        for name, data in extra:
            z.writestr(name, data)
    return path


class RestorePaths(SimpleTestCase):
    """C1: no member of a backup may be written outside the folder it is restored into."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kern-restore-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_absolute_path_after_prefix_is_refused_before_any_write(self):
        target = self.tmp / "outside" / "pwned.txt"
        evil = _backup_zip(self.tmp / "evil.zip", [("media/" + str(target), b"owned")])  # media//abs/path
        with self.assertRaisesRegex(ValueError, "unsafe file paths"):
            backup.validate(evil)  # what the setup wizard runs first
        with mock.patch.object(backup, "BACKUP_DIR", self.tmp / "b"), self.assertRaisesRegex(ValueError, "unsafe"):
            backup.restore(evil, safety=False)
        self.assertFalse(target.exists())
        self.assertFalse((self.tmp / "outside").exists())

    def test_other_unsafe_names_are_refused(self):
        for name in ("git//etc/x", "media/a/../../x", "media/a\\..\\x", "/abs", "media/./x", "releases//x",
                     "media/a//b", "C:/x"):
            with self.subTest(name=name):
                evil = _backup_zip(self.tmp / "e.zip", [(name, b"x")])
                with self.assertRaisesRegex(ValueError, "unsafe"):
                    backup.validate(evil)

    def test_inside_refuses_escapes_and_accepts_normal_paths(self):
        dest = str(self.tmp / "d")
        os.makedirs(dest)
        self.assertEqual(backup._inside(dest, "files/a.png"), os.path.join(os.path.realpath(dest), "files", "a.png"))
        self.assertTrue(backup._inside(dest, "proj.git/refs/").startswith(os.path.realpath(dest)))
        for rel in ("/etc/passwd", "../x", "a/../../x", "", "a\\b"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                backup._inside(dest, rel)
        os.symlink(self.tmp, os.path.join(dest, "link"))  # a symlinked folder cannot lead outside either
        with self.assertRaises(ValueError):
            backup._inside(dest, "link/escape.txt")

    def test_newer_schema_is_refused(self):
        newer = _backup_zip(self.tmp / "n.zip", manifest={"app": "kern", "format": 2, "migration": "9999_from_the_future"})
        with self.assertRaisesRegex(ValueError, "newer version"):
            backup.validate(newer)
        older = _backup_zip(self.tmp / "o.zip", manifest={"app": "kern", "format": 2, "migration": "0001_initial"})
        self.assertEqual(backup.validate(older)["migration"], "0001_initial")
        self.assertEqual(backup.validate(_backup_zip(self.tmp / "none.zip"))["app"], "kern")  # old backups have none

    def test_too_many_entries_and_too_little_disk(self):
        ok = _backup_zip(self.tmp / "ok.zip", [("media/a.png", b"x" * 1000)])
        with mock.patch.object(backup, "RESTORE_MAX_ENTRIES", 2), self.assertRaisesRegex(ValueError, "too many"):
            backup.validate(ok)
        full = shutil.disk_usage(self.tmp)._replace(free=10)
        with mock.patch("notes.backup.shutil.disk_usage", return_value=full), \
                mock.patch("notes.backup.tenancy.data_dir", return_value=self.tmp), \
                self.assertRaisesRegex(ValueError, "disk space"):
            backup._check_space(ok)

    def test_oversized_metadata_is_refused(self):
        big = _backup_zip(self.tmp / "big.zip", [("account.json", b" " * (backup.ACCOUNT_MAX + 10))])
        with self.assertRaisesRegex(ValueError, "too large"):
            backup.read_account(big)


class AutoBackupDecision(TestCase):
    """M10: deciding whether a daily backup is due reads file names and times, never the zips."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kern-auto-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(backup, "BACKUP_DIR", self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def test_recent_auto_backup_skips_without_opening_it(self):
        f = self.tmp / "kern-20261201-000000-auto.zip"
        f.write_bytes(b"not a zip at all")
        with mock.patch("notes.backup.tenancy.spawn") as spawn, mock.patch("notes.backup.zipfile.ZipFile") as zf:
            backup.maybe_auto_backup()
        spawn.assert_not_called()
        zf.assert_not_called()
        old = (dt.datetime.now() - dt.timedelta(days=2)).timestamp()
        os.utime(f, (old, old))
        with mock.patch("notes.backup.tenancy.spawn") as spawn:
            backup.maybe_auto_backup()
        spawn.assert_called_once()

    def test_job_gives_way_to_a_running_backup(self):
        jobs = []
        with mock.patch("notes.backup.tenancy.spawn", side_effect=jobs.append):
            backup.maybe_auto_backup()
        self.assertEqual(len(jobs), 1)
        with backup._lock, mock.patch.object(backup, "_create") as create, \
                mock.patch("notes.backup.tenancy.close_connections"):
            jobs[0]()  # the lock is held (a restore, say): the job must not wait or run
        create.assert_not_called()
        self.assertFalse(backup._lock.locked())
