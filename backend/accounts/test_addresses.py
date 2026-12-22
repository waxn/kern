"""Separate addresses for home, notes, mail and apps: routing per address and signing in once."""
import datetime as dt
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.utils import timezone
from rest_framework.test import APIClient

from django.test import TestCase

from accounts import handoff, site, totp
from accounts.models import HandoffTicket

PW = "correct horse battery"
ADDR = {"home": "https://kern.example.com", "notes": "https://notes.example.com",
        "mail": "https://mail.example.com", "apps": "https://apps.example.com"}
TWO = {"home": ADDR["home"], "apps": ADDR["apps"]}


def on(surface, user=None):
    c = APIClient(HTTP_X_KERN="1", HTTP_X_KERN_SURFACE=surface, HTTP_SEC_FETCH_SITE="same-origin")
    if user:
        c.force_login(user)
    return c


def qs(location):
    return {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


class Base(TestCase):
    def setUp(self):
        site.mark_setup_complete()
        self.user = User.objects.create_user("me", password=PW, is_staff=True)
        site._addr_cache.clear()

    def separate(self):
        site.update({"addresses": ADDR})


class AddressTests(Base):
    def test_validation(self):
        self.assertEqual(site.clean_addresses({}), {})
        self.assertEqual(site.clean_address("Kern.Example.com/"), "https://kern.example.com")
        for bad in ("javascript:alert(1)", "https://a.example.com/path", "https://u@a.example.com", "ftp://a.example.com",
                    "https://a.example.com?x=1", "https://a.example.com#f"):
            with self.assertRaises(ValueError, msg=bad):
                site.clean_address(bad)
        with self.assertRaises(ValueError):
            site.clean_addresses({**ADDR, "mail": ADDR["notes"]})  # two parts on one address
        self.assertEqual(site.clean_addresses(TWO), TWO)  # Kern on one address, apps on another
        for bad in ({"home": ADDR["home"]}, {"home": ADDR["home"], "notes": ADDR["notes"], "apps": ADDR["apps"]},
                    {"home": ADDR["home"], "apps": ADDR["home"]}, {"apps": ADDR["apps"]}):
            with self.assertRaises(ValueError, msg=bad):
                site.clean_addresses(bad)

    def test_admin_sets_and_clears_addresses(self):
        c = on("home", self.user)
        r = c.patch("/api/admin/site", {"addresses": ADDR}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(site.addresses(), ADDR)
        # Server settings now live on the notes address only.
        self.assertEqual(c.patch("/api/admin/site", {"addresses": {}}, format="json").status_code, 404)
        notes = on("notes", self.user)
        self.assertEqual(notes.patch("/api/admin/site", {"addresses": {**ADDR, "apps": "https://x/y"}}, format="json").status_code, 400)
        self.assertEqual(notes.patch("/api/admin/site", {"addresses": {}}, format="json").status_code, 200)
        self.assertEqual(site.addresses(), {})


class SurfaceTests(Base):
    def test_single_address_is_unchanged(self):
        c = on("mail", self.user)  # any header is ignored on a single address
        self.assertEqual(c.get("/api/site").json()["surface"], "all")
        self.assertNotEqual(c.get("/api/tree").status_code, 404)
        self.assertEqual(on("home", self.user).get("/api/mail/account/status").status_code, 200)

    def test_each_address_answers_only_its_own_routes(self):
        self.separate()
        u = self.user
        self.assertEqual(on("home", u).get("/api/site").json()["surface"], "home")
        self.assertEqual(on("mail", u).get("/api/site").json()["addresses"], ADDR)
        cases = [
            ("notes", "/api/mail/account/status", 404), ("notes", "/api/tree", 200),
            ("mail", "/api/tree", 404), ("mail", "/api/mail/account/status", 200), ("mail", "/media/x", 404),
            ("mail", "/api/ai/config", 200), ("mail", "/api/chats", 200), ("mail", "/api/tasks", 404),
            ("mail", "/api/documents", 404), ("mail", "/api/files", 404),
            ("home", "/api/tree", 404), ("home", "/api/mail/account/status", 404),
            ("apps", "/api/site", 404), ("apps", "/api/tree", 404), ("apps", "/api/auth/password", 404),
            ("", "/api/tree", 404), ("forged", "/api/mail/account/status", 404),
        ]
        for surface, path, want in cases:
            r = on(surface, u).get(path)
            if want == 404:
                self.assertEqual(r.status_code, 404, (surface, path))
                self.assertEqual(r.json().get("code"), "wrong_surface", (surface, path))
            else:
                self.assertNotEqual(r.status_code, 404, (surface, path, r.content[:200]))
        for surface in ("home", "notes", "mail", ""):
            self.assertEqual(on(surface).get("/api/health").status_code, 200, surface)

    def test_health_says_which_part_answered_to_any_page(self):
        self.separate()
        r = on("mail").get("/api/health")
        self.assertEqual(r["Access-Control-Allow-Origin"], "*")
        self.assertEqual(r.json()["surface"], "mail")
        self.assertEqual(on("notes").get("/api/health").json()["port_surface"], "notes")


class OneKernAddressTests(Base):
    """Home, notes and mail on Kern's one address; apps on their own (so an app never runs where Kern's session is)."""

    def setUp(self):
        super().setUp()
        site.update({"addresses": TWO})

    def test_kerns_address_serves_all_of_kern_and_apps_only_sign_in(self):
        u = self.user
        self.assertFalse(site.separate())
        self.assertTrue(site.apps_apart())
        self.assertEqual(on("home", u).get("/api/site").json()["surface"], "all")
        for path in ("/api/tree", "/api/mail/account/status", "/api/chats", "/api/home/today"):
            self.assertNotEqual(on("home", u).get(path).status_code, 404, path)
        # The apps port, the old notes and mail ports and requests that bypass the web container: never Kern.
        for surface, path in (("apps", "/api/tree"), ("apps", "/api/site"), ("apps", "/api/mail/account/status"),
                              ("notes", "/api/tree"), ("mail", "/api/mail/account/status"), ("", "/api/tree"),
                              ("forged", "/api/tree")):
            r = on(surface, u).get(path)
            self.assertEqual((r.status_code, r.json().get("code")), (404, "wrong_surface"), (surface, path))
        # The old addresses still say where Kern is now, so their pages can move there.
        self.assertEqual(on("notes").get("/api/site").json()["addresses"], TWO)
        self.assertEqual(on("home", u).patch("/api/admin/site", {"site_name": "K"}, format="json").status_code, 200)

    def test_apps_sign_in_through_kerns_address(self):
        home = on("home")
        home.post("/api/auth/login", {"username": "me", "password": PW}, format="json")
        apps = on("apps")
        r = apps.get("/api/auth/start", {"next": "/blog/"})
        self.assertTrue(r["Location"].startswith(TWO["home"] + "/api/auth/handoff?"), r["Location"])
        params = qs(r["Location"])
        r = home.get("/api/auth/handoff", params)
        self.assertTrue(r["Location"].startswith(TWO["apps"] + "/api/auth/accept?"), r["Location"])
        self.assertEqual(apps.get("/api/auth/accept", qs(r["Location"]))["Location"], "/blog/")
        for to in ("notes", "mail", "home"):  # no such addresses here
            self.assertEqual(home.get("/api/auth/handoff", {**params, "to": to}).status_code, 404, to)
        self.assertEqual(on("apps", self.user).get("/api/auth/handoff", params).status_code, 404)  # only on Kern's

    def test_four_addresses_become_kern_and_apps(self):
        from importlib import import_module

        from django.apps import apps as registry

        from accounts.models import SiteSetting

        SiteSetting.objects.update_or_create(key="addresses", defaults={"value": ADDR})
        import_module("accounts.migrations.0006_one_kern_address").merge(registry, None)
        site._addr_cache.clear()
        self.assertEqual(site.addresses(), TWO)


class HandoffTests(Base):
    def setUp(self):
        super().setUp()
        self.separate()
        self.home = on("home")
        self.home.post("/api/auth/login", {"username": "me", "password": PW}, format="json")

    def start(self, browser, surface="mail", nxt="/mail/inbox"):
        r = browser.get("/api/auth/start", {"next": nxt})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith(ADDR["home"] + "/api/auth/handoff?"), r["Location"])
        return qs(r["Location"])

    def ticket(self, params):
        r = self.home.get("/api/auth/handoff", params)
        self.assertEqual(r.status_code, 302, r.content)
        self.assertTrue(r["Location"].startswith(ADDR[params["to"]] + "/api/auth/accept?"), r["Location"])
        return qs(r["Location"])

    def test_sign_in_once_then_mail(self):
        mail = on("mail")
        self.assertEqual(mail.get("/api/mail/account/status").status_code, 401)
        params = self.start(mail)
        self.assertEqual(params["to"], "mail")
        t = self.ticket(params)
        self.assertEqual(HandoffTicket.objects.count(), 1)
        self.assertNotIn(t["ticket"], str(HandoffTicket.objects.values_list("token_hash", flat=True)))  # only a hash
        r = mail.get("/api/auth/accept", t)
        self.assertEqual((r.status_code, r["Location"]), (302, "/mail/inbox"))
        self.assertEqual(mail.get("/api/site").json()["user"]["username"], "me")
        # Used up: the same ticket again does nothing.
        other = on("mail")
        other.cookies[handoff.STATE_COOKIE] = params["state"]
        self.assertTrue(other.get("/api/auth/accept", t)["Location"].endswith("/login"))
        self.assertIsNone(other.get("/api/site").json()["user"])

    def test_two_factor_mark_travels_with_the_ticket(self):
        totp.start_setup(self.user)
        totp.TOTPDevice.objects.filter(user=self.user).update(confirmed=True)
        s = self.home.session
        s[totp.SESSION_KEY] = 1
        s.save()
        mail = on("mail")
        mail.get("/api/auth/accept", self.ticket(self.start(mail)))
        self.assertTrue(mail.get("/api/mail/account/status").json()["two_factor"]["session_verified"])

    def test_ticket_planted_by_a_link_is_refused(self):
        # An attacker gets a ticket for their own account and sends the link to someone else.
        attacker_browser = on("mail")
        t = self.ticket(self.start(attacker_browser))
        victim = on("mail")
        victim.get("/api/auth/start")  # even with a state cookie of its own
        r = victim.get("/api/auth/accept", t)
        self.assertTrue(r["Location"].endswith("/login"))
        self.assertIsNone(victim.get("/api/site").json()["user"])

    def test_wrong_surface_expired_and_foreign_targets(self):
        mail = on("mail")
        params = self.start(mail)
        t = self.ticket(params)
        notes = on("notes")
        notes.cookies[handoff.STATE_COOKIE] = params["state"]
        self.assertTrue(notes.get("/api/auth/accept", t)["Location"].endswith("/login"))  # made for mail
        params = self.start(mail)
        t = self.ticket(params)
        HandoffTicket.objects.update(expires=timezone.now() - dt.timedelta(seconds=1))
        self.assertTrue(mail.get("/api/auth/accept", t)["Location"].endswith("/login"))
        for to in ("home", "evil", "https://evil.example"):
            self.assertEqual(self.home.get("/api/auth/handoff", {**params, "to": to}).status_code, 404, to)
        self.assertEqual(self.home.get("/api/auth/handoff", {**params, "state": "short"}).status_code, 404)
        self.assertEqual(on("mail", self.user).get("/api/auth/handoff", params).status_code, 404)  # only on home
        # next stays on the target address.
        for evil in ("//evil.example/x", "https://evil.example", "\\\\evil.example", "/\\evil"):
            self.assertEqual(handoff.safe_next(evil), "/", evil)

    def test_not_signed_in_on_home_goes_to_sign_in_and_back(self):
        params = self.start(on("mail"))
        r = on("home").get("/api/auth/handoff", params)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/login?next=%2Fapi%2Fauth%2Fhandoff"))

    def test_signing_out_anywhere_signs_out_everywhere(self):
        mail = on("mail")
        mail.get("/api/auth/accept", self.ticket(self.start(mail)))
        apps = on("apps")
        r = apps.get("/api/auth/start", {"next": "/blog/"})
        apps.get("/api/auth/accept", self.ticket(qs(r["Location"])))
        stranger = on("home")
        stranger.post("/api/auth/login", {"username": "me", "password": PW}, format="json")  # another browser
        self.assertEqual(Session.objects.count(), 4)
        mail.post("/api/auth/logout")
        self.assertIsNone(self.home.get("/api/site").json()["user"])
        self.assertEqual(Session.objects.count(), 1)  # only the other browser's
        self.assertIsNotNone(stranger.get("/api/site").json()["user"])


class CommandTests(Base):
    def test_set_show_and_clear(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        out = StringIO()
        call_command("kern_addresses", "--set", *[f"{k}={v}" for k, v in ADDR.items()], stdout=out)
        self.assertIn("mail   https://mail.example.com", out.getvalue())
        self.assertEqual(site.addresses(), ADDR)
        with self.assertRaises(CommandError):
            call_command("kern_addresses", "--set", "home=x", "notes=x", "mail=x", "apps=x", stdout=StringIO())
        out = StringIO()
        call_command("kern_addresses", "--set", *[f"{k}={v}" for k, v in TWO.items()], stdout=out)
        self.assertEqual(site.addresses(), TWO)
        self.assertNotIn("mail ", out.getvalue())
        call_command("kern_addresses", "--clear", stdout=StringIO())
        self.assertEqual(site.addresses(), {})

    def test_setup_can_choose_separate_addresses(self):
        from accounts.models import SiteSetting

        SiteSetting.objects.filter(key="setup_complete").delete()
        User.objects.all().delete()
        r = APIClient(HTTP_X_KERN="1").post("/api/setup", {
            "code": site.setup_code(), "username": "admin", "password": PW,
            "site": {"addresses": {**ADDR, "apps": ADDR["home"]}}}, format="json")
        self.assertEqual(r.status_code, 400)  # two parts on one address
        self.assertFalse(User.objects.exists())
        r = APIClient(HTTP_X_KERN="1").post("/api/setup", {
            "code": site.setup_code(), "username": "admin", "password": PW, "site": {"addresses": ADDR}}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["addresses"], ADDR)
