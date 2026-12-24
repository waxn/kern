"""Backups that hold up when things go wrong, and encrypted copies on S3 against a small in-memory S3."""
import datetime as dt
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from notes import backup, offsite
from notes.tests import authed


class FakeS3(BaseHTTPRequestHandler):
    """Path-style put, get, head, delete and list; just enough of S3's answers for boto3."""
    protocol_version = "HTTP/1.1"
    objects: dict
    deny: set

    def log_message(self, *a):
        pass

    def _reply(self, status, body=b"", **headers):
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _go(self):
        u = urlsplit(self.path)
        bucket, _, key = unquote(u.path).lstrip("/").partition("/")
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        err = lambda s, c: self._reply(s, f"<Error><Code>{c}</Code></Error>".encode())
        if "Credential=GOODKEY/" not in self.headers.get("Authorization", ""):
            return err(403, "InvalidAccessKeyId")
        if self.command in self.deny:
            return err(403, "AccessDenied")
        if bucket != "backups":
            return err(404, "NoSuchBucket")
        if self.command == "PUT":
            self.objects[key] = body
            return self._reply(200, ETag='"x"')
        if self.command == "DELETE":
            self.objects.pop(key, None)
            return self._reply(204)
        if not key:
            prefix = parse_qs(u.query).get("prefix", [""])[0]
            rows = "".join(f"<Contents><Key>{k}</Key><Size>{len(v)}</Size></Contents>"
                           for k, v in sorted(self.objects.items()) if k.startswith(prefix))
            return self._reply(200, f"<ListBucketResult><IsTruncated>false</IsTruncated>{rows}</ListBucketResult>".encode())
        if key not in self.objects:
            return err(404, "NoSuchKey")
        self._reply(200, self.objects[key], ETag='"x"')

    do_GET = do_PUT = do_HEAD = do_DELETE = _go


class Base(TransactionTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kern-offsite-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "media").mkdir()
        s = override_settings(DATA_DIR=self.tmp, MEDIA_ROOT=self.tmp / "media", KERN_GIT_ROOT=str(self.tmp / "git"))
        s.enable()
        self.addCleanup(s.disable)
        self.c = authed()

    def names(self, name):
        with zipfile.ZipFile(self.tmp / "backups" / name) as z:
            self.assertIsNone(z.testzip())
            return z.namelist()


class SturdyBackups(Base):
    def test_a_file_deleted_meanwhile_or_very_old_does_not_stop_the_backup(self):
        (self.tmp / "media" / "gone.txt").write_text("x")
        (self.tmp / "media" / "old.txt").write_text("x")
        os.utime(self.tmp / "media" / "old.txt", (0, 0))
        real = backup._walk

        def walk(base):
            for full, rel in real(base):
                if rel == "gone.txt":
                    os.remove(full)
                yield full, rel

        with mock.patch.object(backup, "_walk", walk):
            r = self.c.post("/api/backups")
        self.assertEqual(r.status_code, 201, r.content)
        names = self.names(r.json()["name"])
        self.assertIn("media/old.txt", names)
        self.assertNotIn("media/gone.txt", names)

    def test_a_repository_repacked_meanwhile_is_copied_whole(self):
        self.c.post("/api/git/repos", {"name": "p"}, format="json")
        repo = self.tmp / "git" / "p.git"
        env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        for r in ("AUTHOR", "COMMITTER"):
            env |= {f"GIT_{r}_NAME": "t", f"GIT_{r}_EMAIL": "t@example.org"}
        run = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout
        work = self.tmp / "work"
        run("init", "-q", "-b", "main", str(work))
        for i in range(4):
            (work / "f").write_text(str(i))
            run("add", ".", cwd=work)
            run("commit", "-qm", str(i), cwd=work)
        run("push", "-q", str(repo), "main", cwd=work)
        real, calls = os.link, []

        def link(src, dst, **kw):
            if "/objects/" in str(src) and not calls:  # git gc runs just as the first object is copied
                calls.append(1)
                run("--git-dir", str(repo), "gc", "-q", "--prune=now")
            return real(src, dst, **kw)

        with mock.patch.object(backup.os, "link", link), mock.patch.object(backup.time, "sleep"):
            name = self.c.post("/api/backups").json()["name"]
        self.assertEqual(calls, [1])
        out = self.tmp / "out"
        with zipfile.ZipFile(self.tmp / "backups" / name) as z:
            z.extractall(out, [n for n in z.namelist() if n.startswith("git/")])
        copy = str(out / "git" / "p.git")
        run("--git-dir", copy, "fsck", "--full", "--strict")
        self.assertEqual(run("--git-dir", copy, "rev-parse", "main"), run("rev-parse", "HEAD", cwd=work))

    def test_another_process_holding_the_lock_is_noticed(self):
        path = str(self.tmp / ".backup.lock")
        code = f"import fcntl,sys; f=open({path!r},'w'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); sys.stdin.read()"
        p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            p.stdout.readline()
            self.assertTrue(backup._lock.locked())
            self.assertFalse(backup._lock._l().acquire(blocking=False))
            self.assertFalse(backup.run_auto())
        finally:
            p.communicate()
        self.assertFalse(backup._lock.locked())
        self.assertTrue(backup.run_auto())
        self.assertFalse(backup.run_auto())  # made already: the second worker leaves it

    def test_a_failed_daily_backup_is_reported_leaves_nothing_and_is_tried_again(self):
        with mock.patch.object(backup.os, "replace", wraps=os.replace) as rep, self.assertLogs("notes.backup", "ERROR"):
            rep.side_effect = lambda a, b: (_ for _ in ()).throw(OSError(28, "No space")) if str(b).endswith(".zip") else mock.DEFAULT
            self.assertFalse(backup.run_auto())
        self.assertEqual(self.c.get("/api/backups/status").json()["error"], "The disk is full.")
        self.assertEqual(list((self.tmp / "backups").iterdir()), [])
        self.assertFalse([p for p in self.tmp.iterdir() if p.name.startswith(backup.TMP_PREFIX)])
        self.assertFalse(backup._auto_due())  # not again right away
        backup.write_state(backup.STATUS, {"error": "x", "error_at": (timezone.now() - dt.timedelta(hours=2)).isoformat()})
        self.assertTrue(backup.run_auto())
        self.assertIsNone(self.c.get("/api/backups/status").json()["error"])

    def test_a_damaged_database_is_not_backed_up_but_can_be_restored(self):
        good = self.c.post("/api/backups").json()["name"]
        from mail import lifecycle
        broken = mock.patch.object(lifecycle, "scrub_backup", side_effect=sqlite3.DatabaseError("malformed"))
        with broken, self.assertLogs("notes", "WARNING"):
            r = self.c.post("/api/backups")
            self.assertEqual(r.status_code, 500)
            self.assertIn("damaged", r.json()["detail"])
            r = self.c.post(f"/api/backups/{good}/restore")
        self.assertEqual(r.status_code, 200, r.content)
        with zipfile.ZipFile(self.tmp / "backups" / r.json()["safety_backup"]) as z:
            self.assertTrue(json.loads(z.read("manifest.json"))["damaged"])

    def test_leftovers_of_a_crash_are_removed(self):
        (self.tmp / "backups").mkdir()
        (self.tmp / "backups" / "kern-20260101-000000-auto.zip.part").write_text("half")
        (self.tmp / "backups" / "mine.part").write_text("not ours")
        (self.tmp / (backup.TMP_PREFIX + "x")).mkdir()
        backup.create()
        self.assertFalse((self.tmp / "backups" / "kern-20260101-000000-auto.zip.part").exists())
        self.assertFalse((self.tmp / (backup.TMP_PREFIX + "x")).exists())
        self.assertTrue((self.tmp / "backups" / "mine.part").exists())


class KeyTests(SimpleTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kern-age-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_wrong_key_damage_and_typos_are_told_apart(self):
        import pyrage
        key, public = offsite.new_key()
        other, _ = offsite.new_key()
        src, out = self.tmp / "a.age", self.tmp / "a.zip"
        data = os.urandom(200_000)
        src.write_bytes(pyrage.encrypt(data, [pyrage.x25519.Recipient.from_str(public)]))
        for typed in (f"# created by age\n# public key: {public}\n{key.lower()}\n", f"# made by Kern# public key: {public}{key}"):
            offsite.decrypt_file(src, out, typed)  # the whole key file, also with its line breaks lost
            self.assertEqual(out.read_bytes(), data)
        with self.assertRaisesRegex(offsite.OffsiteError, "doesn't open"):
            offsite.decrypt_file(src, out, other)
        with self.assertRaisesRegex(offsite.OffsiteError, "isn't a recovery key"):
            offsite.decrypt_file(src, out, "hello")
        whole = src.read_bytes()
        for bad in (whole[:-100], whole[:150_000], whole[:-1] + bytes([whole[-1] ^ 1])):
            src.write_bytes(bad)
            with self.assertRaisesRegex(offsite.OffsiteError, "damaged"):
                offsite.decrypt_file(src, out, key)


@mock.patch("notes.remote_guard.local_allowed", return_value=True)
class S3Tests(Base):
    def setUp(self):
        super().setUp()
        handler = type("H", (FakeS3,), {"objects": {}, "deny": set()})
        self.objects, self.deny = handler.objects, handler.deny
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.form = {"endpoint": f"http://127.0.0.1:{server.server_port}", "bucket": "backups", "prefix": "kern/me",
                     "access_key": "GOODKEY", "secret_key": "top-secret-value", "keep": 2}
        # Background work runs right here, in order.
        for target in ("notes.views_data.tenancy.spawn", "notes.offsite.tenancy.spawn"):
            p = mock.patch(target, side_effect=lambda f, *a: f(*a))
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("notes.offsite.tenancy.close_connections")
        p.start()
        self.addCleanup(p.stop)

    def connect(self, **extra):
        r = self.c.put("/api/backups/s3", {**self.form, **extra}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        j = r.json()
        if j["recovery_key"]:
            self.assertEqual(self.c.post("/api/backups/s3/key", {"confirm": j["pending"]}, format="json").status_code, 200)
        return j["recovery_key"]

    def test_nothing_is_uploaded_before_the_key_is_saved_and_secrets_never_come_back(self, _):
        self.c.post("/api/backups")
        j = self.c.put("/api/backups/s3", self.form, format="json").json()
        self.assertTrue(j["recovery_key"].startswith("AGE-SECRET-KEY-1"))
        self.assertTrue(j["needs_confirm"])
        self.assertFalse(offsite.sync(now=True))
        self.assertEqual(self.objects, {})  # the check cleaned up after itself, too
        r = self.c.get("/api/backups/s3")
        on_disk = "".join(p.read_text(errors="replace") for p in self.tmp.glob("*.json"))
        for secret in ("top-secret-value", j["recovery_key"]):
            self.assertNotIn(secret, r.content.decode())
            self.assertNotIn(secret, on_disk)
        self.assertNotIn("secret_enc", r.json())
        self.assertEqual(self.c.post("/api/backups/s3/key", {"confirm": "age1other"}, format="json").status_code, 400)
        self.assertTrue(self.c.post("/api/backups/s3/key", {"confirm": j["pending"]}, format="json").json()["enabled"])
        self.assertEqual(len(self.objects), 1)  # the backup that was waiting went up

    def test_round_trip(self, _):
        key = self.connect()
        doc = self.c.post("/api/documents", {"title": "Very private title"}, format="json").json()["id"]
        name = self.c.post("/api/backups").json()["name"]
        stored = self.objects[f"kern/me/{name}.age"]
        self.assertTrue(stored.startswith(offsite.AGE_MAGIC))
        self.assertNotIn(b"manifest.json", stored)
        self.assertEqual(self.c.get("/api/backups/s3").json()["sync"]["name"], name)
        self.assertFalse(offsite.sync(now=True))  # nothing new

        self.c.delete(f"/api/backups/{name}")
        self.c.patch(f"/api/documents/{doc}", {"title": "changed"}, format="json")
        copies = self.c.get("/api/backups/s3/copies").json()
        self.assertEqual([c["name"] for c in copies], [name + ".age"])
        wrong, _pub = offsite.new_key()
        body = {"name": copies[0]["name"], "recovery_key": wrong}
        j = self.c.post("/api/backups/s3/copies", body, format="json").json()
        self.assertIn("doesn't open", j["fetch"]["error"])
        j = self.c.post("/api/backups/s3/copies", {**body, "recovery_key": key}, format="json").json()
        local = j["fetch"]["local"]
        self.assertEqual(local, name.replace(".zip", "-remote.zip"))
        self.assertEqual(self.c.post(f"/api/backups/{local}/restore").status_code, 200)
        from notes.models import Document
        self.assertEqual(Document.objects.get(id=doc).title, "Very private title")
        self.assertTrue(offsite.ready(offsite.config()))  # a restore leaves the S3 settings alone
        self.assertFalse(offsite.sync(now=True))  # a copy brought back, or a safety copy, isn't sent up again
        self.assertFalse([p.name for p in self.tmp.iterdir() if p.name.startswith(offsite.TMP_PREFIX)])

    def test_a_new_key_that_was_never_saved_changes_nothing(self, _):
        old = self.connect()
        j = self.c.post("/api/backups/s3/key").json()
        self.assertTrue(j["enabled"])
        name = self.c.post("/api/backups").json()["name"]
        (self.tmp / "c").write_bytes(self.objects[f"kern/me/{name}.age"])
        offsite.decrypt_file(self.tmp / "c", self.tmp / "o", old)
        self.c.post("/api/backups/s3/key", {"confirm": j["pending"]}, format="json")
        name = self.c.post("/api/backups").json()["name"]
        (self.tmp / "c").write_bytes(self.objects[f"kern/me/{name}.age"])
        offsite.decrypt_file(self.tmp / "c", self.tmp / "o", j["recovery_key"])

    def test_only_our_own_old_daily_copies_are_deleted(self, _):
        self.connect()
        mine = [f"kern/me/kern-2026010{i}-000000-auto.zip.age" for i in range(1, 5)]
        other = ["kern/me/kern-20250101-000000.zip.age", "kern/me/holiday.jpg", "kern/me/x/kern-20250101-000000-auto.zip.age",
                 "kern/you/kern-20250101-000000-auto.zip.age", "kern-20250101-000000-auto.zip.age"]
        self.objects.update(dict.fromkeys(mine + other, b"x"))
        self.assertTrue(backup.run_auto())
        self.assertTrue(offsite.sync())
        left = set(self.objects)
        self.assertLessEqual(set(other), left)
        self.assertEqual(left & set(mine), {mine[-1]})  # keep=2: the new one and the newest of the old

    def test_failure_is_shown_and_tried_again_later(self, _):
        self.connect()
        self.deny.add("PUT")
        with self.assertLogs("notes.offsite", "WARNING"):
            self.c.post("/api/backups")
        st = self.c.get("/api/backups/s3").json()["sync"]
        self.assertEqual(st["state"], "error")
        self.assertIn("refused access", st["error"])
        self.deny.clear()
        self.assertFalse(offsite.sync())  # waits a while by itself
        with mock.patch.object(backup, "RETRY", dt.timedelta(0)):
            self.assertTrue(offsite.sync())
        self.assertEqual(self.c.get("/api/backups/s3").json()["sync"]["state"], "ok")

    def test_settings_are_checked(self, allowed):
        for change, words in (({"access_key": "BADKEY"}, "doesn't know this access key"), ({"bucket": "nope"}, "no bucket"),
                              ({"bucket": "a/b"}, "name of the bucket"), ({"prefix": "../x"}, "folder"), ({"secret_key": ""}, "secret"),
                              ({"endpoint": ""}, "region"), ({"recovery_key": "zzz"}, "recovery key"),
                              ({"endpoint": "http://127.0.0.1:1"}, "Couldn't reach")):
            with mock.patch("botocore.retries.standard.RetryHandler.needs_retry", return_value=False):
                r = self.c.put("/api/backups/s3", {**self.form, **change}, format="json")
            self.assertEqual(r.status_code, 400, change)
            self.assertIn(words, r.json()["detail"])
        self.assertFalse(self.c.get("/api/backups/s3").json()["configured"])
        allowed.return_value = False
        self.assertIn("private network", self.c.put("/api/backups/s3", self.form, format="json").json()["detail"])

    def test_a_key_that_may_not_delete_works_with_a_warning(self, _):
        self.deny.add("DELETE")
        r = self.c.put("/api/backups/s3", self.form, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertIn("may not delete", r.json()["sync"]["warning"])

    def test_a_new_server_remembers_where_but_needs_the_keys(self, _):
        self.connect()
        name = self.c.post("/api/backups").json()["name"]
        with zipfile.ZipFile(self.tmp / "backups" / name) as z:
            target = json.loads(z.read("offsite.json"))
        self.assertEqual(set(target), set(offsite.FIELDS))
        self.c.delete("/api/backups/s3")  # as on a new server: no settings
        self.assertEqual(self.c.post(f"/api/backups/{name}/restore").status_code, 200)
        j = self.c.get("/api/backups/s3").json()
        self.assertEqual((j["bucket"], j["prefix"], j["enabled"], j["has_secret"]), ("backups", "kern/me/", False, False))

    def test_an_encrypted_file_can_be_uploaded_with_its_key(self, _):
        key = self.connect()
        name = self.c.post("/api/backups").json()["name"]
        blob = self.objects[f"kern/me/{name}.age"]
        send = lambda **f: self.c.post("/api/backups/upload-restore", {"file": io.BytesIO(blob), **f}, format="multipart")
        self.assertIn("recovery key", send().json()["detail"])
        self.assertEqual(send(recovery_key=key).status_code, 200)
