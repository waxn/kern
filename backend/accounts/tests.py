import shutil
import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from accounts import site
from kern import tenancy

PW = "correct horse battery"


def client(user=None):
    c = APIClient(HTTP_X_KERN="1")
    if user:
        c.force_login(user)
    return c


class SetupTests(TestCase):
    def test_site_info_is_public_and_says_setup_needed(self):
        j = client().get("/api/site").json()
        self.assertTrue(j["needs_setup"])
        self.assertIsNone(j["user"])

    def test_setup_needs_the_code_and_a_strong_password(self):
        c = client()
        body = {"code": "WRONG", "username": "admin", "password": PW}
        self.assertEqual(c.post("/api/setup", body, format="json").status_code, 403)
        body["code"] = site.setup_code()
        body["password"] = "12345678"
        self.assertEqual(c.post("/api/setup", body, format="json").status_code, 400)
        self.assertFalse(User.objects.exists())

    def test_setup_creates_admin_signs_in_and_locks_itself(self):
        c = client()
        r = c.post("/api/setup", {
            "code": site.setup_code().lower(), "username": "Admin", "password": PW,
            "site": {"site_name": "My Kern", "landing_enabled": True, "signup_mode": "approval", "allow_git": False},
        }, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        j = r.json()
        self.assertFalse(j["needs_setup"])
        self.assertEqual((j["site_name"], j["landing_enabled"], j["signup_mode"], j["allow_git"]),
                         ("My Kern", True, "approval", False))
        self.assertTrue(j["user"]["is_admin"])
        self.assertEqual(c.get("/api/tree").status_code, 200)  # signed in by setup
        again = client().post("/api/setup", {"code": "x", "username": "evil", "password": PW}, format="json")
        self.assertEqual(again.status_code, 409)
        self.assertEqual(User.objects.count(), 1)

    def test_login_before_setup_is_refused(self):
        r = client().post("/api/auth/login", {"username": "a", "password": "b"}, format="json")
        self.assertEqual(r.status_code, 409)


def fake_backup(path, account=None):
    """A minimal valid Kern backup zip (the restore itself is mocked in these tests)."""
    import json
    import sqlite3
    import zipfile
    db = str(path) + ".db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE notes_document (id integer)")
    con.commit()
    con.close()
    with zipfile.ZipFile(path, "w") as z:
        z.write(db, "kern.sqlite3")
        z.writestr("manifest.json", json.dumps({"app": "kern", "format": 2, "counts": {"documents": 3},
                                                "contents": {"account": account is not None}}))
        if account is not None:
            z.writestr("account.json", json.dumps(account))
    return path


class SetupRestoreTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kern-setup-restore-"))
        from unittest import mock
        from notes import backup
        self.restore = mock.patch.object(backup, "restore", return_value={
            "restored": {"counts": {"documents": 3}, "created_at": "2026-01-01T00:00:00Z"},
            "contents": {"database": True}, "safety_backup": None})
        self.mock = self.restore.start()

    def tearDown(self):
        self.restore.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, zip_path, **fields):
        with open(zip_path, "rb") as f:
            return client().post("/api/setup/restore", {"code": site.setup_code(), "file": f, **fields}, format="multipart")

    def test_restores_the_account_and_server_settings_from_the_backup(self):
        from django.contrib.auth.hashers import make_password
        acct = {"username": "linus", "email": "l@example.org", "password": make_password(PW), "is_admin": True,
                "site": {"site_name": "Home Kern", "signup_mode": "approval", "landing_enabled": True, "allow_git": False}}
        r = self.post(fake_backup(self.tmp / "b.zip", acct))
        self.assertEqual(r.status_code, 201, r.content)
        j = r.json()
        self.assertEqual(j["user"]["username"], "linus")
        self.assertTrue(j["user"]["is_admin"])
        self.assertEqual((j["site_name"], j["signup_mode"], j["landing_enabled"], j["allow_git"]),
                         ("Home Kern", "approval", True, False))
        self.assertEqual(j["restored"]["counts"], {"documents": 3})
        self.assertFalse(self.mock.call_args.kwargs["safety"])  # nothing to keep on a new server
        self.assertTrue(site.setup_complete())
        # The old password works; setup is locked now.
        self.assertEqual(client().post("/api/auth/login", {"username": "linus", "password": PW}, format="json").status_code, 200)
        self.assertEqual(self.post(fake_backup(self.tmp / "c.zip", acct)).status_code, 409)

    def test_wrong_code_and_not_a_backup_are_refused(self):
        zp = fake_backup(self.tmp / "b.zip", {"username": "linus", "password": "x"})
        with open(zp, "rb") as f:
            r = client().post("/api/setup/restore", {"code": "WRONG", "file": f}, format="multipart")
        self.assertEqual(r.status_code, 403)
        junk = self.tmp / "junk.zip"
        junk.write_bytes(b"not a zip")
        self.assertEqual(self.post(junk).status_code, 400)
        self.assertFalse(User.objects.exists())

    def test_old_backups_ask_for_an_account(self):
        zp = fake_backup(self.tmp / "old.zip")
        r = self.post(zp)
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.json()["need_account"])
        self.assertFalse(User.objects.exists())
        r = self.post(zp, username="admin", password=PW)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["user"]["username"], "admin")

    def test_a_failed_restore_leaves_the_server_unset(self):
        from django.contrib.auth.hashers import make_password
        self.mock.side_effect = ValueError("The database in this backup is damaged.")
        r = self.post(fake_backup(self.tmp / "b.zip", {"username": "linus", "password": make_password(PW)}))
        self.assertEqual(r.status_code, 400)
        self.assertIn("damaged", r.json()["detail"])
        self.assertFalse(User.objects.exists())
        self.assertFalse(site.setup_complete())


class AuthTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", password=PW, is_staff=True, is_superuser=True)
        site.mark_setup_complete()

    def test_api_needs_a_session(self):
        for path in ("/api/tree", "/api/settings", "/api/admin/users", "/api/git/repos"):
            self.assertEqual(client().get(path).status_code, 401, path)
        # Minimal when signed out: "ok" and which part of Kern answered (for the address check), no version.
        self.assertEqual(client().get("/api/health").json(), {"ok": True, "surface": "all", "port_surface": ""})

    def test_site_info_knows_the_signed_in_user(self):
        c = client()
        c.post("/api/auth/login", {"username": "admin", "password": PW}, format="json")
        self.assertEqual(c.get("/api/site").json()["user"]["username"], "admin")
        self.assertEqual(c.get("/api/health").json()["ok"], True)
        c.post("/api/auth/logout", {}, format="json")
        self.assertIsNone(c.get("/api/site").json()["user"])

    def test_login_and_logout(self):
        c = client()
        self.assertEqual(c.post("/api/auth/login", {"username": "admin", "password": "nope"}, format="json").status_code, 401)
        r = c.post("/api/auth/login", {"username": "ADMIN", "password": PW}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["username"], "admin")
        self.assertEqual(c.get("/api/tree").status_code, 200)
        c.post("/api/auth/logout", {}, format="json")
        self.assertEqual(c.get("/api/tree").status_code, 401)

    def test_repeated_failures_lock_the_account(self):
        c = client()
        for _ in range(8):
            c.post("/api/auth/login", {"username": "admin", "password": "bad"}, format="json")
        r = c.post("/api/auth/login", {"username": "admin", "password": PW}, format="json")
        self.assertEqual(r.status_code, 429)

    def test_writes_need_header_and_same_origin(self):
        c = client(self.admin)
        self.assertEqual(APIClient().post("/api/documents", {}, format="json").status_code, 403)
        r = c.post("/api/documents", {}, format="json", HTTP_ORIGIN="https://evil.example")
        self.assertEqual(r.status_code, 403)
        r = c.post("/api/documents", {}, format="json", HTTP_ORIGIN="http://testserver")
        self.assertEqual(r.status_code, 201)
        # Browsers that send Sec-Fetch-Site are judged by it, whatever the Host header says.
        r = c.post("/api/documents", {}, format="json", HTTP_SEC_FETCH_SITE="cross-site", HTTP_ORIGIN="http://testserver")
        self.assertEqual(r.status_code, 403)
        r = c.post("/api/documents", {}, format="json", HTTP_SEC_FETCH_SITE="same-site")
        self.assertEqual(r.status_code, 403)
        r = c.post("/api/documents", {}, format="json", HTTP_SEC_FETCH_SITE="same-origin", HTTP_ORIGIN="http://other-proxy-host")
        self.assertEqual(r.status_code, 201)

    def test_signup_modes(self):
        c = client()
        body = {"username": "newbie", "password": "a long enough phrase"}
        self.assertEqual(c.post("/api/auth/signup", body, format="json").status_code, 403)  # closed
        site.update({"signup_mode": "approval"})
        r = c.post("/api/auth/signup", body, format="json")
        self.assertEqual((r.status_code, r.json()), (202, {"pending": True}))
        u = User.objects.get(username="newbie")
        self.assertFalse(u.is_active)
        r = c.post("/api/auth/login", {"username": "newbie", "password": body["password"]}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(client().get("/api/tree").status_code, 401)
        # An admin approves.
        a = client(self.admin)
        self.assertEqual(a.patch(f"/api/admin/users/{u.id}", {"is_active": True}, format="json").status_code, 200)
        self.assertEqual(c.post("/api/auth/login", {"username": "newbie", "password": body["password"]}, format="json").status_code, 200)
        site.update({"signup_mode": "open"})
        r = client().post("/api/auth/signup", {"username": "other", "password": "a long enough phrase"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(client().post("/api/auth/signup", {"username": "OTHER", "password": "a long enough phrase"}, format="json").status_code, 400)

    def test_admin_only_endpoints(self):
        user = User.objects.create_user("bob", password=PW)
        b = client(user)
        self.assertEqual(b.get("/api/admin/users").status_code, 403)
        self.assertEqual(b.patch("/api/admin/site", {"signup_mode": "open"}, format="json").status_code, 403)
        self.assertEqual(b.patch(f"/api/admin/users/{self.admin.id}", {"is_active": False}, format="json").status_code, 403)
        self.assertEqual(client(self.admin).get("/api/admin/users").status_code, 200)

    def test_last_admin_is_protected(self):
        a = client(self.admin)
        self.assertEqual(a.patch(f"/api/admin/users/{self.admin.id}", {"is_admin": False}, format="json").status_code, 400)
        self.assertEqual(a.delete(f"/api/admin/users/{self.admin.id}").status_code, 400)
        other = User.objects.create_user("second", password=PW, is_staff=True)
        self.assertEqual(a.patch(f"/api/admin/users/{other.id}", {"is_admin": False}, format="json").status_code, 200)

    def test_change_password_logs_out_other_sessions(self):
        mine, other = client(), client()
        for c in (mine, other):
            c.post("/api/auth/login", {"username": "admin", "password": PW}, format="json")
        r = mine.post("/api/auth/password", {"current": "wrong", "new": "brand new passphrase"}, format="json")
        self.assertEqual(r.status_code, 403)
        r = mine.post("/api/auth/password", {"current": PW, "new": "brand new passphrase"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(mine.get("/api/tree").status_code, 200)
        self.assertEqual(other.get("/api/tree").status_code, 401)

    def test_git_hosting_can_be_switched_off(self):
        site.update({"allow_git": False})
        r = APIClient().get("/git/x.git/info/refs?service=git-upload-pack")
        self.assertEqual(r.status_code, 403)


class IsolationTests(TransactionTestCase):
    """The real multi-user layout: one database and one media folder per user."""


    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kern-tenancy-"))
        self._o = override_settings(KERN_TESTING=False, DATA_DIR=self.tmp, MEDIA_ROOT=self.tmp / "unused")
        self._o.enable()
        site.mark_setup_complete()
        self.alice = User.objects.create_user("alice", password=PW)
        self.bob = User.objects.create_user("bob", password=PW)
        # Django's test guard only knows the databases that existed when the class was set up. User ids keep
        # counting across the whole run (other suites make users first), so cover the ids this test will use,
        # not a fixed 1 to 11: with a fixed range the test failed whenever it ran after another suite.
        self._ids = range(1, self.bob.id + 10)
        extra = {tenancy.alias_of(i) for i in self._ids}
        type(self).databases = frozenset(type(self).databases) | extra

    def tearDown(self):
        for i in self._ids:
            tenancy.forget_db(i)
        type(self).databases = frozenset({"default"})  # so the end-of-test flush skips the user databases
        self._o.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_users_cannot_see_each_others_data(self):
        a, b = client(self.alice), client(self.bob)
        doc = a.post("/api/documents", {"title": "Alice's diary"}, format="json").json()
        up = a.post("/api/files", {"file": __import__("django.core.files.uploadedfile", fromlist=["x"]).SimpleUploadedFile("n.txt", b"private", "text/plain")}, format="multipart")
        self.assertEqual(up.status_code, 201, up.content)
        url = up.json()["url"]
        self.assertTrue((self.tmp / "users" / str(self.alice.id) / "kern.sqlite3").exists())
        self.assertTrue((self.tmp / "users" / str(self.alice.id) / "media").exists())
        # Alice sees her page and her file; Bob sees neither, by list or by id or by URL.
        self.assertEqual([d["title"] for d in a.get("/api/tree").json()], ["Alice's diary"])
        self.assertEqual(a.get(url).status_code, 200)
        self.assertEqual(b.get("/api/tree").json(), [])
        self.assertEqual(b.get(f"/api/documents/{doc['id']}").status_code, 404)
        self.assertEqual(b.patch(f"/api/documents/{doc['id']}", {"title": "pwned"}, format="json").status_code, 404)
        self.assertEqual(b.get("/api/library").json(), [])
        self.assertEqual(b.get(url).status_code, 404)
        self.assertEqual(b.get("/api/search", {"q": "diary"}).json().get("results", b.get("/api/search", {"q": "diary"}).json()), [])
        # Search, settings and backups are per user as well.
        a.patch("/api/settings", {"theme_x": 1}, format="json")
        self.assertNotIn("theme_x", b.get("/api/settings").json())
        self.assertEqual(b.get("/api/backups").json(), [])
        self.assertEqual(a.post("/api/backups").status_code, 201)
        self.assertEqual(len(a.get("/api/backups").json()), 1)
        self.assertEqual(b.get("/api/backups").json(), [])

    def test_deleting_a_user_removes_their_data(self):
        admin = User.objects.create_user("root", password=PW, is_staff=True)
        client(self.bob).post("/api/documents", {"title": "x"}, format="json")
        folder = self.tmp / "users" / str(self.bob.id)
        self.assertTrue(folder.exists())
        self.assertEqual(client(admin).delete(f"/api/admin/users/{self.bob.id}").status_code, 204)
        self.assertFalse(folder.exists())
        self.assertFalse(User.objects.filter(username="bob").exists())


# ------------------------------------------------------------------ v1 hardening


def _retrying(fn, tries=200):
    """Run fn, retrying while the in-memory test database reports a lock (shared cache has no busy wait)."""
    import time

    from django.db import OperationalError
    for _ in range(tries):
        try:
            return fn()
        except OperationalError as e:
            if "locked" not in str(e):
                raise
            time.sleep(0.005)
    raise AssertionError("database stayed locked")


class ThrottleRaceTests(TransactionTestCase):
    """Parallel requests must each be counted (gunicorn runs 2 workers x 12 threads)."""

    def _parallel(self, n, fn):
        import threading

        from django.db import connection
        barrier = threading.Barrier(n)
        out, errors = [], []

        def run():
            try:
                barrier.wait()
                out.append(_retrying(fn))
            except Exception as e:  # reported below
                errors.append(e)
            finally:
                connection.close()

        threads = [threading.Thread(target=run) for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        return out

    def test_concurrent_failures_are_all_counted(self):
        from accounts import throttle
        from accounts.models import Throttle
        self._parallel(40, lambda: throttle.fail("race", 1000))
        self.assertEqual(Throttle.objects.get(key="race").count, 40)

    def test_a_burst_gets_no_more_attempts_than_the_limit(self):
        from accounts import throttle
        waits = self._parallel(24, lambda: throttle.hit(("burst", 8)))
        self.assertEqual(sum(1 for w in waits if w == 0), 8)
        self.assertTrue(throttle.locked("burst"))


class HardeningTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", password=PW, is_staff=True, is_superuser=True)
        site.mark_setup_complete()

    def login(self, c, password, ip="127.0.0.1", **extra):
        return c.post("/api/auth/login", {"username": "admin", "password": password, **extra}, format="json",
                      REMOTE_ADDR=ip)

    def test_a_stranger_cannot_lock_out_the_real_user(self):
        for _ in range(8):
            self.assertEqual(self.login(client(), "bad", ip="203.0.113.9").status_code, 401)
        self.assertEqual(self.login(client(), PW, ip="203.0.113.9").status_code, 429)  # the guesser is locked
        self.assertEqual(self.login(client(), PW, ip="198.51.100.7").status_code, 200)  # the admin is not

    def test_guessing_one_username_from_many_addresses_is_limited_too(self):
        from unittest import mock

        from accounts import views
        self.assertGreater(views.LOGIN_USER_LIMIT, views.LOGIN_LIMIT)
        with mock.patch.object(views, "LOGIN_USER_LIMIT", 3):  # each try is a slow password hash
            for i in range(3):
                self.assertEqual(self.login(client(), "bad", ip=f"203.0.113.{i}").status_code, 401)
            r = self.login(client(), PW, ip="198.51.100.7")
        self.assertEqual(r.status_code, 429)
        self.assertGreater(r.json()["retry_after"], 0)

    def test_successful_sign_ins_do_not_use_up_the_limits(self):
        from unittest import mock

        from accounts import views
        with mock.patch.multiple(views, LOGIN_LIMIT=2, LOGIN_USER_LIMIT=2, LOGIN_IP_LIMIT=2):
            for _ in range(4):
                self.assertEqual(self.login(client(), PW).status_code, 200)

    def test_two_factor_confirm_says_how_long_to_wait(self):
        from accounts import throttle, totp
        totp.start_setup(self.admin)
        for _ in range(6):
            throttle.fail(f"2fa:{self.admin.id}", 6)
        r = client(self.admin).post("/api/auth/2fa/confirm", {"code": "123456"}, format="json")
        self.assertEqual(r.status_code, 429)
        self.assertGreater(r.json()["retry_after"], 0)

    def test_usernames_that_differ_only_in_case_or_race_are_a_clean_400(self):
        from unittest import mock

        from accounts import views
        a = client(self.admin)
        r = a.post("/api/admin/users", {"username": "ADMIN", "password": PW}, format="json")
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "That username is taken."))
        # The other request won the race after this one's check: the database refuses, not a 500.
        with mock.patch.object(views, "check_username", side_effect=lambda name, exclude_id=None: name):
            r = a.post("/api/admin/users", {"username": "admin", "password": PW}, format="json")
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "That username is taken."))
        self.assertEqual(User.objects.filter(username__iexact="admin").count(), 1)

    def test_admin_can_sign_a_user_out_everywhere(self):
        bob = User.objects.create_user("bob", password=PW)
        b1, b2 = client(), client()
        for c in (b1, b2):
            c.post("/api/auth/login", {"username": "bob", "password": PW}, format="json")
        self.assertEqual(client(bob).post(f"/api/admin/users/{bob.id}/sign-out").status_code, 403)
        r = client(self.admin).post(f"/api/admin/users/{bob.id}/sign-out")
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(r.json()["signed_out"], 2)
        self.assertEqual(b1.get("/api/tree").status_code, 401)
        self.assertEqual(b2.get("/api/tree").status_code, 401)

    def test_housekeeping_removes_old_counters_and_sessions(self):
        import datetime as dt

        from django.contrib.sessions.models import Session
        from django.utils import timezone

        from accounts import housekeeping
        from accounts.models import Throttle
        now = timezone.now()
        old = now - dt.timedelta(hours=2)
        Throttle.objects.create(key="old", count=3, window_start=old)
        Throttle.objects.create(key="old-lock-over", count=0, window_start=old, locked_until=old + dt.timedelta(minutes=15))
        Throttle.objects.create(key="old-but-locked", count=0, window_start=old, locked_until=now + dt.timedelta(minutes=5))
        Throttle.objects.create(key="fresh", count=1, window_start=now)
        Session.objects.create(session_key="x" * 32, session_data="", expire_date=old)
        Session.objects.create(session_key="y" * 32, session_data="", expire_date=now + dt.timedelta(days=1))
        self.assertEqual(housekeeping.run(), {"sessions": 1, "throttle": 2})
        self.assertEqual(sorted(Throttle.objects.values_list("key", flat=True)), ["fresh", "old-but-locked"])
        self.assertTrue(Session.objects.filter(session_key="y" * 32).exists())

    def test_client_ip_trusts_only_private_hops_and_the_last_forwarded_entry(self):
        from django.test import RequestFactory

        from accounts.throttle import client_ip
        rf = RequestFactory()

        def ip(remote, fwd=""):
            return client_ip(rf.get("/", REMOTE_ADDR=remote, HTTP_X_FORWARDED_FOR=fwd))

        self.assertEqual(ip("172.18.0.3", "203.0.113.5"), "203.0.113.5")
        self.assertEqual(ip("10.0.0.2", "6.6.6.6, 203.0.113.5"), "203.0.113.5")  # left entries can be made up
        self.assertEqual(ip("fd00::1", "2001:db8::7"), "2001:db8::7")
        self.assertEqual(ip("172.32.0.1", "203.0.113.5"), "172.32.0.1")  # not a private address
        self.assertEqual(ip("8.8.8.8", "203.0.113.5"), "8.8.8.8")
        self.assertEqual(ip("127.0.0.1", "not an address"), "127.0.0.1")


class SetupCodeTests(TestCase):
    def test_code_is_64_bits_grouped_and_forgiving_to_type(self):
        import re
        code = site.setup_code()
        self.assertRegex(code, r"^[0-9A-F]{4}(-[0-9A-F]{4}){3}$")
        self.assertTrue(site.check_setup_code(code.lower().replace("-", "")))
        self.assertTrue(site.check_setup_code(" " + re.sub("-", " ", code) + " "))
        self.assertFalse(site.check_setup_code(code[:-1]))
        self.assertFalse(site.check_setup_code(""))

    def test_setup_codes_are_limited_across_all_addresses(self):
        from accounts import views
        for i in range(views.SETUP_ANY_LIMIT):
            r = client().post("/api/setup", {"code": "WRONG"}, format="json", REMOTE_ADDR=f"203.0.113.{i % 200}")
            self.assertEqual(r.status_code, 403)
        r = client().post("/api/setup", {"code": site.setup_code(), "username": "admin", "password": PW},
                          format="json", REMOTE_ADDR="198.51.100.1")
        self.assertEqual(r.status_code, 429)
        self.assertFalse(User.objects.exists())


class RestoreErrorTests(SetupRestoreTests):
    def test_an_old_backup_with_a_weak_password_says_what_is_wrong(self):
        zp = fake_backup(self.tmp / "old.zip")
        r = self.post(zp, username="admin", password="short")
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("older version", r.json()["detail"])
        self.assertIn("too short", r.json()["detail"])
        self.assertTrue(r.json()["need_account"])


class CommandTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", password=PW, is_staff=True, is_superuser=True)
        site.mark_setup_complete()

    def call(self, *args):
        import io

        from django.core.management import call_command
        out = io.StringIO()
        call_command(*args, stdout=out)
        return out.getvalue()

    def test_reset_password_signs_out_and_unlocks(self):
        from django.core.management.base import CommandError

        from accounts import throttle
        c = client()
        c.post("/api/auth/login", {"username": "admin", "password": PW}, format="json")
        for _ in range(8):
            client().post("/api/auth/login", {"username": "admin", "password": "bad"}, format="json")
        with self.assertRaises(CommandError):
            self.call("kern_reset_password", "admin", "--password", "short")
        out = self.call("kern_reset_password", "ADMIN", "--password", "a brand new passphrase")
        self.assertIn("New password set for admin", out)
        self.assertEqual(c.get("/api/tree").status_code, 401)
        self.assertFalse(throttle.locked("login:u:admin:127.0.0.1"))
        r = client().post("/api/auth/login", {"username": "admin", "password": "a brand new passphrase"}, format="json")
        self.assertEqual(r.status_code, 200)
        with self.assertRaises(CommandError):
            self.call("kern_reset_password", "nobody", "--password", "a brand new passphrase")

    def test_disable_2fa(self):
        from accounts import totp
        totp.start_setup(self.admin)
        d = totp.device(self.admin)
        d.confirmed = True
        d.save()
        totp.new_recovery_codes(self.admin, count=1)
        self.assertIn("is off for admin", self.call("kern_disable_2fa", "admin"))
        self.assertFalse(totp.enabled(self.admin))
        self.assertEqual(totp.recovery_left(self.admin), 0)
        self.assertIn("Nothing to do", self.call("kern_disable_2fa", "admin"))

    def test_boot_survives_one_broken_user_database(self):
        from unittest import mock

        from accounts.management.commands import kern_boot
        User.objects.create_user("bob", password=PW)
        seen = []

        def ensure(uid):
            seen.append(uid)
            if uid == self.admin.id:
                raise RuntimeError("database disk image is malformed")

        with mock.patch.object(kern_boot.tenancy, "ensure_db", side_effect=ensure), \
                self.assertLogs("accounts.management.commands.kern_boot", "ERROR") as logs:
            import io

            from django.core.management import call_command
            err = io.StringIO()
            call_command("kern_boot", stdout=io.StringIO(), stderr=err)
        self.assertEqual(len(seen), 2)  # went on to the next user
        self.assertIn(f"user {self.admin.id}", logs.output[0])
        self.assertIn("could not be prepared", err.getvalue())


class MediaHeaderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("alice", password=PW)
        from django.conf import settings
        self.root = Path(settings.MEDIA_ROOT)
        self.root.mkdir(parents=True, exist_ok=True)
        self.names = []

    def tearDown(self):
        for n in self.names:
            (self.root / n).unlink(missing_ok=True)

    def put(self, name, data=b"x"):
        self.names.append(name)
        (self.root / name).write_bytes(data)
        return client(self.user).get(f"/media/{name}")

    def test_only_safe_types_open_in_the_browser(self):
        r = self.put("kern-test-page.html", b"<script>alert(1)</script>")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        self.assertIn("sandbox", r["Content-Security-Policy"])
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        r = self.put("kern-test-pic.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        r = self.put("kern-test-pic.png", b"\x89PNG")
        self.assertTrue(r["Content-Disposition"].startswith("inline"))
        self.assertNotIn("Content-Security-Policy", r)

    def test_stored_archives_are_not_sent_as_a_transfer_encoding(self):
        r = self.put("kern-test-a.tar.gz", b"\x1f\x8b")
        self.assertNotIn("Content-Encoding", r)
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
