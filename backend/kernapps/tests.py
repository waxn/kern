"""Apps: names and routes, the build plan, the gateway's rules, the API, and a real deployment of a
template run by the supervisor and served through the gateway."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings

from notes.tests import TEST_PASSWORD, authed

from . import api, builder, core, dbexplore, deploy, gateway, isolation, safefs, source, tasks
from .models import App, BuilderChat, Deployment

REPO = Path(__file__).resolve().parents[2]


class RoutesTests(SimpleTestCase):
    """An app may never take a path the Kern web app uses."""

    def test_reserved_covers_every_frontend_route(self):
        routes = REPO / "frontend" / "src" / "routes"
        if not routes.is_dir():
            self.skipTest("frontend not checked out")
        top = {p.name for p in routes.iterdir() if p.is_dir() and not p.name.startswith(("(", "["))}
        self.assertEqual(top - core.KERN_ROUTES, set(), "add these to core.KERN_ROUTES and kernRoutes.ts")
        ts = (REPO / "frontend" / "src" / "lib" / "kernRoutes.ts").read_text()
        listed = set(re.findall(r"'([a-z-]+)'", ts.split("KERN_SYSTEM")[0]))
        self.assertEqual(listed, core.KERN_ROUTES)

    def test_slugs(self):
        for ok in ("chickens", "claude-usage", "a", "x1"):
            self.assertTrue(core.valid_slug(ok), ok)
        for bad in ("api", "mail", "git", "Apps", "-x", "x-", "a--b", "a_b", "a.b", "", "x" * 41, "_app", "pdfjs"):
            self.assertFalse(core.valid_slug(bad), bad)
        self.assertEqual(core.suggest_slug("Chicken Weights!"), "chicken-weights")
        self.assertEqual(core.suggest_slug("Mail"), "mail-app")

    def test_public_paths(self):
        self.assertEqual(core.clean_public_paths(["api/ingest", "/api/ingest", "/", "../x", "/hook/"]), ["/api/ingest", "/hook"])
        app = App(public_paths=["/api/ingest"])
        self.assertTrue(core.path_is_public(app, "/api/ingest"))
        self.assertTrue(core.path_is_public(app, "/api/ingest/batch"))
        self.assertFalse(core.path_is_public(app, "/api/ingestx"))
        self.assertFalse(core.path_is_public(app, "/"))


class PlanTests(SimpleTestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.app = App(runtime="", build_cmd="", start_cmd="", health_path="")

    def tearDown(self):
        shutil.rmtree(self.d)

    def write(self, name, text=""):
        p = self.d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_static(self):
        self.write("index.html", "<h1>hi</h1>")
        p = core.make_plan(self.app, self.d)
        self.assertEqual((p.runtime, p.start, p.build), ("static", "", []))

    def test_python_with_requirements(self):
        self.write("main.py")
        self.write("requirements.txt", "flask")
        p = core.make_plan(self.app, self.d)
        self.assertEqual(p.runtime, "python")
        self.assertEqual(p.start, "python main.py")
        self.assertIn("requirements.txt", p.build[0])

    def test_node_start_script_and_deps(self):
        self.write("package.json", '{"scripts": {"start": "node x.js", "build": "vite build"}, "dependencies": {"a": "1"}}')
        self.write("package-lock.json", "{}")
        p = core.make_plan(self.app, self.d)
        self.assertEqual(p.start, "npm start")
        self.assertEqual(p.build, ["npm ci --no-audit --no-fund", "npm run build"])

    def test_node_frontend_only_is_served_static(self):
        self.write("package.json", '{"scripts": {"build": "vite build"}, "devDependencies": {"vite": "1"}}')
        p = core.make_plan(self.app, self.d)
        self.assertEqual(p.runtime, "static")
        self.write("dist/index.html", "x")
        self.assertEqual(core.static_root(self.d, p), self.d / "dist")

    def test_manifest_wins_and_settings_win_over_it(self):
        self.write("app.py")
        self.write(".kern/app.yml", "runtime: command\nstart: ./run.sh\nhealth: /up\nenv: {MODE: x, PORT: 1}\n")
        p = core.make_plan(self.app, self.d)
        self.assertEqual((p.runtime, p.start, p.health, p.env), ("command", "./run.sh", "/up", {"MODE": "x"}))
        self.app.start_cmd = "./other.sh"
        self.assertEqual(core.make_plan(self.app, self.d).start, "./other.sh")

    def test_unknown_project_explains(self):
        self.write("notes.txt")
        with self.assertRaisesRegex(core.PlanError, "could not tell"):
            core.make_plan(self.app, self.d)
        self.write(".kern/app.yml", "static: ../../etc\nruntime: static\n")
        with self.assertRaisesRegex(core.PlanError, "outside"):
            core.make_plan(self.app, self.d)

    def test_env_is_built_from_nothing(self):
        app = App(id=7, slug="x", name="X", secret="s3", env_enc="")
        with mock.patch.dict(os.environ, {"KERN_SECRET_KEY": "leak", "KERN_DATA_DIR": "/data", "AWS_SECRET": "z"}):
            env = core.app_env(app, 9300, self.d, core.Plan(runtime="python"), self.d)
        self.assertNotIn("KERN_SECRET_KEY", env)
        self.assertNotIn("KERN_DATA_DIR", env)
        self.assertNotIn("AWS_SECRET", env)
        self.assertEqual((env["PORT"], env["KERN_BASE_PATH"], env["KERN_APP_SECRET"]), ("9300", "/x", "s3"))


class IsolationTests(SimpleTestCase):
    def test_wrap_drops_everything_without_needing_setpcap(self):
        with mock.patch.object(isolation, "_isolated", True):
            cmd = isolation.wrap(["sh", "-c", "x"], 5)
        self.assertEqual(cmd[:2], ["setpriv", "--reuid=20005"])
        for flag in ("--regid=20005", "--clear-groups", "--inh-caps=-all", "--ambient-caps=-all", "--no-new-privs"):
            self.assertIn(flag, cmd)
        # Changing the bounding set needs CAP_SETPCAP, which the apps service doesn't keep.
        self.assertFalse([f for f in cmd if f.startswith("--bounding-set")])
        self.assertEqual(cmd[-4:], ["--", "sh", "-c", "x"])
        with mock.patch.object(isolation, "_isolated", False):
            self.assertEqual(isolation.wrap(["true"], 5), ["true"])


class GatewayRuleTests(SimpleTestCase):
    def setUp(self):
        self.gw = gateway.Gateway(mock.Mock())
        self.a = {"slug": "hens", "owner": 1, "access": "private", "public_paths": ["/api/ingest"], "strip_prefix": True,
                  "secret": "sek", "name": "Hens", "icon": ""}

    def test_access(self):
        me, other = {"id": 1, "username": "me"}, {"id": 2, "username": "you"}
        allowed = gateway.Gateway.allowed
        self.assertTrue(allowed(self.a, me, "/"))
        self.assertFalse(allowed(self.a, other, "/"))
        self.assertFalse(allowed(self.a, None, "/"))
        self.assertTrue(allowed(self.a, None, "/api/ingest"))
        self.assertTrue(allowed({**self.a, "access": "users"}, other, "/"))
        self.assertFalse(allowed({**self.a, "access": "users"}, None, "/"))
        self.assertTrue(allowed({**self.a, "access": "public"}, None, "/"))

    def test_location_and_cookies(self):
        rl = self.gw.rewrite_location
        self.assertEqual(rl("/login", self.a, 9200), "/hens/login")
        self.assertEqual(rl("/hens/x", self.a, 9200), "/hens/x")
        self.assertEqual(rl("http://127.0.0.1:9200/a?b=1", self.a, 9200), "/hens/a?b=1")
        self.assertEqual(rl("https://example.com/", self.a, 9200), "https://example.com/")
        self.assertEqual(rl("//evil.com", self.a, 9200), "//evil.com")
        rc = self.gw.rewrite_cookie
        self.assertIsNone(rc("kern_sid=abc; Path=/", self.a))
        self.assertEqual(rc("s=1; Path=/; HttpOnly", self.a), "s=1; Path=/hens/; HttpOnly")
        self.assertEqual(rc("s=1", self.a), "s=1; Path=/hens/")

    def test_upstream_headers_hide_kern_session(self):
        req = mock.Mock()
        req.headers = {"Cookie": "kern_sid=SECRET; theme=dark", "X-Kern-User": "forged", "Accept": "*/*", "Host": "k"}
        req.remote, req.scheme, req.host = "1.2.3.4", "http", "k"
        h = self.gw.upstream_headers(req, self.a, {"id": 1, "username": "me"})
        self.assertEqual(h["Cookie"], "theme=dark")
        self.assertEqual((h["X-Kern-User"], h["X-Kern-App-Secret"], h["X-Forwarded-Prefix"]), ("me", "sek", "/hens"))
        h = self.gw.upstream_headers(req, self.a, None)
        self.assertNotIn("X-Kern-User", h)


class GatewayAddressTests(SimpleTestCase):
    """nginx acts on X-Accel-* headers, and with separate addresses apps live only on the apps address."""

    ADDR = {"home": "https://kern.example.com", "notes": "https://notes.example.com",
            "mail": "https://mail.example.com", "apps": "https://apps.example.com"}

    def setUp(self):
        self.a = {"slug": "hens", "owner": 1, "access": "private", "public_paths": [], "strip_prefix": True,
                  "secret": "sek", "name": "Hens", "icon": ""}

    def test_an_app_can_never_send_x_accel_headers(self):
        gw = gateway.Gateway(mock.Mock())
        out = dict(gw.response_headers({"X-Accel-Redirect": "/_kern_spa", "x-accel-buffering": "no",
                                        "X-Kern-Noapp": "1", "Content-Type": "text/html"}, self.a, 9200))
        self.assertEqual(out, {"Content-Type": "text/html"})

    def run_gw(self, addrs, path, surface=None, find=None, cookie_user=None):
        async def go():
            sup = mock.Mock()
            sup.find.return_value = find
            gw = gateway.Gateway(sup)
            gw.addresses = mock.AsyncMock(return_value=addrs)
            gw.sessions.user = mock.AsyncMock(return_value=cookie_user)
            await gw.start()
            client = TestClient(TestServer(gw.app()))
            await client.start_server()
            try:
                headers = {"Accept": "text/html"}
                if surface:
                    headers["X-Kern-Surface"] = surface
                res = await client.get(path, headers=headers, allow_redirects=False)
                return res.status, dict(res.headers)
            finally:
                await client.close()
                await gw.close()
        return asyncio.run(go())

    def test_no_app_on_a_single_address_shows_kern(self):
        status, h = self.run_gw({}, "/mail/inbox", "home")
        self.assertEqual((status, h.get("X-Accel-Redirect"), h.get("X-Kern-Noapp")), (404, "/_kern_spa", "1"))
        # nginx serves index.html with this Content-Type: it must be HTML, or the page shows as text.
        self.assertTrue(h.get("Content-Type", "").startswith("text/html"), h.get("Content-Type"))

    def test_no_app_on_the_apps_port_is_a_plain_404_before_addresses_are_set(self):
        # The apps port has no Kern page: a redirect to one made nginx loop (a 500 at its root).
        status, h = self.run_gw({}, "/nothing/", "apps")
        self.assertEqual(status, 404)
        self.assertNotIn("X-Accel-Redirect", h)

    def test_the_apps_port_root_and_health_answer_200(self):
        # Reverse proxies (Pangolin, Traefik…) health-check "/" or "/health": a 404 took the address offline.
        for addrs in ({}, self.ADDR):
            for path in ("/", "/health"):
                status, h = self.run_gw(addrs, path, "apps")
                self.assertEqual(status, 200, (path, addrs))
                self.assertNotIn("X-Accel-Redirect", h)
        # Not on Kern's own addresses: there "/" and "/health" stay Kern's page.
        status, h = self.run_gw(self.ADDR, "/health", "home")
        self.assertEqual(h.get("X-Accel-Redirect"), "/_kern_spa")

    def test_separate_addresses_serve_apps_only_on_the_apps_address(self):
        rt = mock.Mock(app={**self.a, "owner_ok": True})
        status, h = self.run_gw(self.ADDR, "/hens/", "home", find=rt)  # an app path on the home address
        self.assertEqual(h.get("X-Accel-Redirect"), "/_kern_spa")
        status, h = self.run_gw(self.ADDR, "/nothing/", "apps")  # no such app on the apps address: plain 404
        self.assertEqual(status, 404)
        self.assertNotIn("X-Accel-Redirect", h)
        self.assertIn("frame-ancestors 'self' https://notes.example.com https://kern.example.com",
                      h.get("Content-Security-Policy", ""))
        # Signed out on the apps address: sign in through its own /api/auth/start (accounts/handoff.py).
        status, h = self.run_gw(self.ADDR, "/hens/", "apps", find=rt)
        self.assertEqual(status, 302)
        from urllib.parse import parse_qs, urlsplit
        loc = urlsplit(h["Location"])
        self.assertEqual((loc.path, parse_qs(loc.query)["next"]), ("/api/auth/start", ["/hens/"]))


class AppsRoot:
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix="kern-apps-test-")
        self.git_root = tempfile.mkdtemp(prefix="kern-git-test-")
        self._o = override_settings(KERN_APPS_DIR=self.root, KERN_GIT_ROOT=self.git_root)
        self._o.enable()
        self._kick = mock.patch.object(deploy, "kick")
        self._kick.start()
        self._iso = mock.patch.object(isolation, "_isolated", False)
        self._iso.start()

    def tearDown(self):
        self._iso.stop()
        self._kick.stop()
        self._o.disable()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.git_root, ignore_errors=True)
        super().tearDown()


class ApiTests(AppsRoot, TestCase):
    def setUp(self):
        super().setUp()
        self.c = authed()

    def test_create_from_template_commits_and_queues(self):
        r = self.c.post("/api/apps", {"kind": "template", "template": "tracker", "name": "Hens", "slug": "hens"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        a = App.objects.get(slug="hens")
        self.assertEqual((a.source, a.repo, a.icon), ("kern", "app-hens", "📈"))
        deps = list(a.deployments.all())
        self.assertEqual(len(deps), 1)  # the push listener and the API queue the same commit once
        self.assertEqual(deps[0].status, "queued")
        files = self.c.get("/api/apps/hens/files").json()
        self.assertIn("app.py", [f["path"] for f in files["files"]])
        self.assertIn("python", self.c.get("/api/apps/hens/files?path=.kern/app.yml").json()["content"])

    def test_names_are_checked(self):
        r = self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "Mail", "slug": "mail"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "A", "slug": "taken"}, format="json")
        r = self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "B", "slug": "taken"}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertFalse(self.c.get("/api/apps/check-slug?slug=taken").json()["ok"])

    def test_app_ai_config_follows_workspace_until_overridden(self):
        from notes import ai
        from notes.models import Setting

        self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "A", "slug": "a"}, format="json")
        Setting.objects.update_or_create(key="ai", defaults={"value": {"provider": "ollama", "model": "llama", "base_url": "http://x/v1"}})
        r = self.c.get("/api/apps/a/ai").json()
        self.assertTrue(r["inherited"])
        self.assertEqual((r["provider"], r["model"]), ("ollama", "llama"))
        r = self.c.put("/api/apps/a/ai", {"provider": "openai", "model": "gpt-5", "base_url": "https://api.openai.com/v1",
                                          "api_key": "sk-test-12345678"}, format="json").json()
        self.assertFalse(r["inherited"])
        self.assertEqual((r["provider"], r["model"]), ("openai", "gpt-5"))
        self.assertTrue(r["own_key"])
        # Only this app changed: the workspace keeps its provider.
        self.assertEqual(ai.config()["provider"], "ollama")
        self.assertEqual(ai.config("a")["provider"], "openai")
        # Back to the workspace settings.
        r = self.c.put("/api/apps/a/ai", {"inherit": True}, format="json").json()
        self.assertTrue(r["inherited"])
        self.assertEqual(r["provider"], "ollama")

    def test_app_ai_models_detects_from_the_entered_url(self):
        class Reply:
            def __init__(self, payload): self.payload = payload
            def read(self, n=-1): return json.dumps(self.payload).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False

        self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "A", "slug": "a"}, format="json")
        with mock.patch("notes.ai.urllib.request.urlopen",
                        return_value=Reply({"data": [{"id": "local-model"}, {"id": "other-model"}]})) as m:
            r = self.c.post("/api/apps/a/ai/models", {"provider": "lmstudio", "base_url": "http://studio:1234/v1"},
                            format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["models"], ["local-model", "other-model"])
        self.assertEqual(m.call_args[0][0].full_url, "http://studio:1234/v1/models")

    def test_settings_env_and_edit(self):
        self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "S", "slug": "s"}, format="json")
        r = self.c.patch("/api/apps/s", {"access": "public", "public_paths": ["api/in"], "slug": "s2"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["access"], r.json()["public_paths"], r.json()["slug"]), ("public", ["/api/in"], "s2"))
        r = self.c.put("/api/apps/s2/env", {"vars": {"TOKEN": "abc"}}, format="json")
        self.assertEqual(r.json()["vars"], [{"name": "TOKEN", "value": "abc"}])
        self.assertNotIn("abc", App.objects.get(slug="s2").env_enc)  # encrypted at rest
        self.assertEqual(self.c.put("/api/apps/s2/env", {"vars": {"PORT": "1"}}, format="json").status_code, 400)
        r = self.c.put("/api/apps/s2/files", {"path": "about.html", "content": "<p>hi</p>"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(App.objects.get(slug="s2").deployments.filter(trigger="edit").count(), 1)

    def test_other_users_and_non_admins(self):
        self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "Mine", "slug": "mine"}, format="json")
        other = User.objects.create_user("other", password=TEST_PASSWORD, is_staff=False)
        from rest_framework.test import APIClient

        c2 = APIClient(HTTP_X_KERN="1")
        c2.force_login(other)
        self.assertEqual(c2.get("/api/apps").status_code, 403)  # apps are for administrators by default
        from accounts import site

        site.update({"apps_access": "everyone"})
        self.assertEqual(c2.get("/api/apps").json()["apps"], [])
        self.assertEqual(c2.get("/api/apps/mine").status_code, 404)


class DeployTests(AppsRoot, TransactionTestCase):
    """The whole path: a template app is built, started on its own port and served by the gateway."""

    def setUp(self):
        super().setUp()
        self.c = authed()
        self._ctl = mock.patch.object(core, "control_token", return_value="t")
        self._ctl.start()

    def tearDown(self):
        self._ctl.stop()
        super().tearDown()

    def test_deploy_serve_crash_and_rollback(self):
        from .supervisor import Supervisor

        r = self.c.post("/api/apps", {"kind": "template", "template": "tracker", "name": "Hens", "slug": "hens"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        app = App.objects.get(slug="hens")
        user = User.objects.get(username="tester")

        async def run():
            sup = Supervisor()
            gw = gateway.Gateway(sup)
            await gw.start()
            client = TestClient(TestServer(gw.app()))
            await client.start_server()
            try:
                await sup.sync()
                for _ in range(200):
                    await asyncio.sleep(0.1)
                    if not sup.deploy_tasks:
                        break
                rt = sup.find("hens")
                self.assertIsNotNone(rt.current, deploy.tail(core.deploy_log(app.id, 1)))
                gw.sessions.user = mock.AsyncMock(return_value={"id": user.id, "username": "tester", "admin": True})
                res = await client.get("/hens/api/entries")
                self.assertEqual(res.status, 200)
                self.assertEqual(await res.json(), [])
                res = await client.post("/hens/api/entries", json={"subject": "Hen", "value": 2.5})
                self.assertEqual(res.status, 201)
                res = await client.get("/hens", allow_redirects=False)
                self.assertEqual(res.status, 308)
                res = await client.get("/mail/inbox")
                self.assertEqual(res.headers.get("X-Kern-Noapp"), "1")
                # Signed out: browsers are sent to sign in, other clients get 401.
                gw.sessions.user = mock.AsyncMock(return_value=None)
                res = await client.get("/hens/", headers={"Accept": "text/html"}, allow_redirects=False)
                self.assertEqual((res.status, res.headers["Location"]), (302, "/login?next=/hens/"))
                self.assertEqual((await client.get("/hens/api/entries")).status, 401)

                # A second deployment that can't start leaves the first one serving.
                await asyncio.to_thread(lambda: (
                    App.objects.filter(pk=app.pk).update(start_cmd="python -c 'import sys; print(\"boot trouble: no config\", file=sys.stderr); raise SystemExit(3)'"),
                    deploy.queue(App.objects.get(pk=app.pk), "manual", "t")))
                await sup.sync()
                for _ in range(200):
                    await asyncio.sleep(0.1)
                    if not sup.deploy_tasks:
                        break
                d2 = await asyncio.to_thread(lambda: Deployment.objects.get(app=app, number=2))
                self.assertEqual(d2.status, "failed")
                self.assertIn("exited with code 3", d2.error)
                self.assertEqual(rt.current.number, 1)
                gw.sessions.user = mock.AsyncMock(return_value={"id": user.id, "username": "tester", "admin": True})
                self.assertEqual((await client.get("/hens/api/entries")).status, 200)

                # The app's data lives in APP_DATA_DIR, outside the release.
                self.assertTrue((core.data_dir(app.id) / "tracker.db").is_file())

                async def settle():
                    await sup.sync()
                    for _ in range(200):
                        await asyncio.sleep(0.1)
                        if not sup.deploy_tasks and rt.current and rt.current.alive() and not rt.starting:
                            return
                    self.fail("the app did not come up")

                # Roll back to #1 (reusing its files), then restart: it must start from #1's folder.
                await asyncio.to_thread(lambda: (
                    App.objects.filter(pk=app.pk).update(start_cmd=""),
                    deploy.queue(App.objects.get(pk=app.pk), "rollback", "t", sha=d2.sha, rollback_of=1)))
                await settle()
                d3 = await asyncio.to_thread(lambda: Deployment.objects.get(app=app, number=3))
                self.assertEqual(d3.status, "live", d3.error)
                self.assertEqual(rt.app["release"], 1)
                await sup.restart(app.id)
                await settle()
                self.assertEqual((await client.get("/hens/api/entries")).status, 200)
                self.assertEqual(len(await (await client.get("/hens/api/entries")).json()), 1)

                # A crash is restarted by itself.
                pid = rt.current.pid
                os.killpg(pid, 9)
                for _ in range(100):
                    await asyncio.sleep(0.1)
                    if rt.current is None:
                        break
                await asyncio.sleep(1.2)  # first backoff is 1 s
                await settle()
                self.assertNotEqual(rt.current.pid, pid)
                self.assertEqual(rt.restarts, 1)
                self.assertEqual((await client.get("/hens/api/entries")).status, 200)
            finally:
                await sup.shutdown()
                await client.close()
                await gw.close()

        asyncio.run(run())
        self.check_logs(app)

    def check_logs(self, app):
        """Every phase of the three deployments left a timestamped line, and the failed one says why."""
        stamp = r"\[\d\d:\d\d:\d\d\]"
        r1 = self.c.get("/api/apps/hens/deploys/1/log").json()
        self.assertTrue(r1["done"])
        for header in ("Get the code", "Write the release", "Plan", "Start on port", "Wait for the app to answer",
                       "Switch traffic"):
            self.assertRegex(r1["text"], rf"(?m)^{stamp} ▸ {header}", header)
        self.assertRegex(r1["text"], rf"(?m)^{stamp} ✓ Live .*in total")
        self.assertEqual(r1["phases"][0]["name"], "Get the code")
        self.assertEqual({p["status"] for p in r1["phases"]}, {"ok"})
        self.assertTrue(all(p["seconds"] is not None and p["started"] for p in r1["phases"]))

        r2 = self.c.get("/api/apps/hens/deploys/2/log").json()
        self.assertEqual((r2["status"], r2["done"]), ("failed", True))
        self.assertIn("boot trouble: no config", r2["text"])  # the app's stderr, from its startup
        self.assertIn("exited with code 3", r2["text"])
        self.assertRegex(r2["text"], rf"(?m)^{stamp} ✗ Deployment failed: .*exited with code 3")
        self.assertRegex(r2["text"], r"(?m)^  ! boot trouble")  # marked as stderr
        self.assertEqual([p["status"] for p in r2["phases"]][-1], "fail")
        self.assertEqual(r2["phases"][-1]["name"], "Wait for the app to answer")
        # The end of the file is the last thing written: nothing after the final line.
        self.assertRegex(r2["text"].rstrip().splitlines()[-1], rf"^{stamp} ✗ Deployment failed")

        r3 = self.c.get("/api/apps/hens/deploys/3/log").json()
        self.assertRegex(r3["text"], rf"(?m)^{stamp} ▸ Roll back to deployment #1")
        self.assertRegex(r3["text"], rf"(?m)^{stamp} ▸ Stop the old version #1")
        # "Live" is the last line: the old process is stopped (and logged) before the deployment is over.
        self.assertRegex(r3["text"].rstrip().splitlines()[-1], rf"^{stamp} ✓ Live")
        names = [p["name"] for p in r3["phases"]]
        self.assertLess(names.index("Switch traffic"), names.index("Stop the old version #1"))


# ------------------------------------------------------------------------------------ deploy log


class DeployLogTests(AppsRoot, TestCase):
    def setUp(self):
        super().setUp()
        self.c = authed()
        self.user = User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h")

    def test_build_steps_leave_exit_code_and_duration(self):
        lg = deploy.Log(core.deploy_log(self.app.id, 1))
        env = {"PATH": os.environ["PATH"]}
        deploy._run_step(self.app, "echo building; echo oops >&2", Path(self.root), env, lg, lambda: False)
        with self.assertRaises(deploy.DeployError) as cm:
            deploy._run_step(self.app, "echo before; exit 3", Path(self.root), env, lg, lambda: False, " 2/2")
        self.assertIn("exit code 3", str(cm.exception))
        lg.close()
        text = core.deploy_log(self.app.id, 1).read_text()
        self.assertIn("oops", text)  # stderr is in the log
        self.assertRegex(text, r"(?m)^\[\d\d:\d\d:\d\d\] ▸ Build: echo building; echo oops >&2")
        self.assertRegex(text, r"(?m)^\[\d\d:\d\d:\d\d\] ✓ exit 0 · [\d.]+ s")
        self.assertRegex(text, r"(?m)^\[\d\d:\d\d:\d\d\] ✗ exit 3 · [\d.]+ s")
        ph = deploy.read_phases(self.app.id, 1)
        self.assertEqual([(p["status"]) for p in ph], ["ok", "fail"])
        self.assertTrue(ph[1]["name"].startswith("Build 2/2: "))

    def test_phases_survive_a_second_log_and_a_dead_worker(self):
        a = deploy.Log(core.deploy_log(self.app.id, 4))
        a.phase("One")
        a.end(True, "fine")
        a.phase("Two")
        a.close()
        b = deploy.Log(core.deploy_log(self.app.id, 4))  # picks up where the first stopped
        self.assertEqual(b.running["name"], "Two")
        b.phase("Three")
        b.close()
        self.assertEqual([(p["name"], p["status"]) for p in deploy.read_phases(self.app.id, 4)],
                         [("One", "ok"), ("Two", "ok"), ("Three", "running")])
        self.assertEqual(deploy.read_phases(self.app.id, 4, finished=True)[-1]["status"], "fail")
        self.assertEqual(deploy.read_phases(self.app.id, 99), [])  # an old deployment: no phases, no error

    def test_done_waits_for_the_worker_to_finish_writing(self):
        d = Deployment.objects.create(app=self.app, number=1, status="building")
        core.deploy_log(self.app.id, 1).parent.mkdir(parents=True, exist_ok=True)
        core.deploy_log(self.app.id, 1).write_text("[10:00:00] ▸ Build\n")
        url = "/api/apps/hens/deploys/1/log"
        r = self.c.get(url).json()
        self.assertFalse(r["done"])
        # Cancelled from the UI while building: the status says so, but the worker is still writing.
        Deployment.objects.filter(pk=d.pk).update(status="cancelled")
        r = self.c.get(url).json()
        self.assertEqual((r["status"], r["done"]), ("cancelled", False))
        with open(core.deploy_log(self.app.id, 1), "a") as f:
            f.write("[10:00:01] ✗ Cancelled\n")
        Deployment.objects.filter(pk=d.pk).update(finished=deploy.timezone.now())
        r = self.c.get(url + "?offset=" + str(r["offset"])).json()
        self.assertEqual((r["text"], r["done"]), ("[10:00:01] ✗ Cancelled\n", True))
        self.assertEqual(r["phases"], [])

    def test_a_long_log_is_not_cut_and_not_done_until_read(self):
        Deployment.objects.create(app=self.app, number=1, status="live", finished=deploy.timezone.now())
        line = "x" * 99 + "\n"
        core.deploy_log(self.app.id, 1).parent.mkdir(parents=True, exist_ok=True)
        core.deploy_log(self.app.id, 1).write_text(line * 6000)  # 600 KB: more than one chunk
        got, off, done = "", 0, False
        for _ in range(10):
            r = self.c.get(f"/api/apps/hens/deploys/1/log?offset={off}").json()
            got, off, done = got + r["text"], r["offset"], r["done"]
            if done:
                break
            self.assertFalse(done)
        self.assertEqual(got, line * 6000)
        self.assertTrue(done)

    def test_recover_ends_the_log_of_a_cut_off_deployment(self):
        Deployment.objects.create(app=self.app, number=1, status="starting", started=deploy.timezone.now())
        lg = deploy.Log(core.deploy_log(self.app.id, 1))
        lg.phase("Wait for the app to answer")
        lg.close()
        deploy.recover()
        self.assertEqual(Deployment.objects.get(app=self.app, number=1).status, "failed")
        self.assertRegex(core.deploy_log(self.app.id, 1).read_text(), r"(?m)^\[.*\] ✗ The apps service restarted")
        self.assertEqual(deploy.read_phases(self.app.id, 1, finished=True)[0]["status"], "fail")


# ------------------------------------------------------------------------- database explorer


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class DbExploreTests(AppsRoot, TestCase):
    def setUp(self):
        super().setUp()
        self.c = authed()
        self.user = User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h")
        self.data = core.data_dir(self.app.id)
        self.data.mkdir(parents=True)
        self.outside = Path(tempfile.mkdtemp(prefix="kern-outside-"))  # stands for Kern's own files
        self.secret_db = self.outside / "kern.sqlite3"
        con = sqlite3.connect(self.secret_db)
        con.execute("CREATE TABLE secrets (v TEXT)")
        con.execute("INSERT INTO secrets VALUES ('the-key-to-everything')")
        con.commit()
        con.close()
        self.db = self.data / "app.db"
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, weight REAL, pic BLOB, note TEXT);
            CREATE VIEW heavy AS SELECT name FROM items WHERE weight > 2;
        """)
        con.executemany("INSERT INTO items (name, weight, pic, note) VALUES (?,?,?,?)",
                        [(f"hen {i}", i / 2, b"\x00" * 1000, "n" * 5000 if i == 3 else "short") for i in range(1, 8)])
        con.commit()
        con.close()
        self.before = sha(self.db)

    def tearDown(self):
        shutil.rmtree(self.outside, ignore_errors=True)
        super().tearDown()

    def get(self, path):
        return self.c.get("/api/apps/hens/" + path)

    def query(self, sql, file="app.db"):
        return self.c.post("/api/apps/hens/db/query", {"file": file, "sql": sql}, format="json")

    # -- structure
    def test_files_and_tables(self):
        (self.data / "sub").mkdir()
        shutil.copy(self.db, self.data / "sub" / "other.db")
        (self.data / "notes.db").write_text("not a database")
        (self.data / "deep" / "a" / "b" / "c" / "d").mkdir(parents=True)
        shutil.copy(self.db, self.data / "deep" / "a" / "b" / "c" / "d" / "too-deep.db")
        r = self.get("db").json()
        self.assertEqual({f["path"]: f["is_sqlite"] for f in r["files"]},
                         {"app.db": True, "sub/other.db": True, "notes.db": False})
        self.assertIsNone(r["file"])  # two databases: the caller chooses
        self.assertEqual(r["tables"], [])
        (self.data / "sub" / "other.db").unlink()
        r = self.get("db").json()  # exactly one SQLite file: selected
        self.assertEqual(r["file"], "app.db")
        t = {x["name"]: x for x in r["tables"]}
        self.assertEqual((t["items"]["kind"], t["items"]["rows"]), ("table", 7))
        self.assertEqual((t["heavy"]["kind"], t["heavy"]["rows"]), ("view", 3))
        self.assertEqual(t["items"]["columns"][0], {"name": "id", "type": "INTEGER", "pk": True})
        self.assertEqual([c["name"] for c in t["items"]["columns"]], ["id", "name", "weight", "pic", "note"])
        self.assertNotIn("sqlite_sequence", t)
        self.assertEqual(self.get("db?file=app.db").json()["file"], "app.db")
        self.assertEqual(sha(self.db), self.before)

    def test_a_table_that_cannot_be_counted_still_lists(self):
        con = sqlite3.connect(self.db)
        con.execute("CREATE VIEW broken AS SELECT * FROM gone")
        con.commit()
        con.close()
        t = {x["name"]: x for x in self.get("db?file=app.db").json()["tables"]}
        self.assertEqual((t["broken"]["rows"], t["broken"]["rows_unknown"], t["broken"]["kind"]), (0, True, "view"))
        self.assertNotIn("rows_unknown", t["items"])

    def test_no_data_folder_and_other_users(self):
        shutil.rmtree(self.data)
        self.assertEqual(self.get("db").json(), {"files": [], "file": None, "tables": []})
        other = User.objects.create_user("other", password=TEST_PASSWORD, is_staff=True)
        from rest_framework.test import APIClient

        c2 = APIClient(HTTP_X_KERN="1")
        c2.force_login(other)
        self.assertEqual(c2.get("/api/apps/hens/db").status_code, 404)
        self.assertEqual(c2.get("/api/apps/hens/tasks").status_code, 404)
        self.assertEqual(c2.post("/api/apps/hens/db/query", {"sql": "select 1"}, format="json").status_code, 404)

    # -- rows
    def test_rows_paging_order_blobs_and_long_text(self):
        r = self.get("db/rows?file=app.db&table=items&limit=3&offset=2&order=weight&dir=desc").json()
        self.assertEqual((r["total"], r["offset"], r["limit"]), (7, 2, 3))
        self.assertEqual(r["columns"], ["id", "name", "weight", "pic", "note"])
        self.assertEqual([row[1] for row in r["rows"]], ["hen 5", "hen 4", "hen 3"])
        self.assertEqual(r["rows"][0][3], {"blob": 1000})
        self.assertEqual(r["rows"][0][4], "short")
        self.assertEqual((len(r["rows"][2][4]), r["truncated_cells"]), (2000, [[2, 4, 5000]]))  # [row, column, full length]
        self.assertEqual(len(self.get("db/rows?table=items&limit=100000").json()["rows"]), 7)  # file chosen by itself
        self.assertEqual(self.get("db/rows?table=items&limit=2").json()["limit"], 2)
        self.assertEqual(self.get("db/rows?table=heavy").json()["total"], 3)

    def test_names_must_exist_and_are_never_trusted(self):
        for bad in ('nope', 'items" ; DROP TABLE items; --', "items; select 1", 'sqlite_master"'):
            self.assertEqual(self.get("db/rows?table=" + bad.replace(" ", "%20").replace(";", "%3B").replace('"', "%22")).status_code, 404, bad)
        r = self.get("db/rows?table=items&order=" + 'id"%3B DROP TABLE items')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.get("db/rows?table=items&dir=sideways").status_code, 400)
        self.assertEqual(self.get("db/rows?table=items&offset=x").status_code, 400)
        self.assertEqual(self.get("db/rows").status_code, 400)
        self.assertEqual(sha(self.db), self.before)

    # -- queries
    def test_select_and_caps(self):
        r = self.query("SELECT name, weight FROM items ORDER BY id LIMIT 2;").json()
        self.assertEqual((r["columns"], r["rows"], r["truncated"]), (["name", "weight"], [["hen 1", 0.5], ["hen 2", 1.0]], False))
        self.assertIsInstance(r["seconds"], float)
        r = self.query("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x < 1000) SELECT x FROM n").json()
        self.assertEqual((len(r["rows"]), r["truncated"]), (500, True))
        r = self.query("SELECT pic, note, 1e999 AS inf FROM items WHERE id = 3").json()
        self.assertEqual(r["rows"][0][0], {"blob": 1000})
        self.assertEqual((len(r["rows"][0][1]), r["truncated_cells"]), (2000, [[0, 1, 5000]]))
        self.assertEqual(r["rows"][0][2], "inf")  # JSON has no infinity
        self.assertEqual(self.query("EXPLAIN SELECT * FROM items").status_code, 200)
        r = self.query("PRAGMA table_info(items)").json()
        self.assertEqual(r["rows"][1][1], "name")
        self.assertEqual(self.query("  -- a comment\n select 1").status_code, 200)

    def test_nothing_can_be_written(self):
        for sql in ("DELETE FROM items", "UPDATE items SET name = 'x'", "INSERT INTO items (name) VALUES ('x')",
                    "DROP TABLE items", "CREATE TABLE t (x)", "VACUUM", "REINDEX",
                    "ATTACH DATABASE '" + str(self.outside / "evil.db") + "' AS evil",
                    "WITH x AS (SELECT 1) DELETE FROM items",
                    "EXPLAIN DELETE FROM items",
                    "SELECT 1; DELETE FROM items", "SELECT 1; SELECT 2",
                    "PRAGMA query_only = OFF", "PRAGMA writable_schema = ON", "PRAGMA journal_mode = DELETE",
                    "PRAGMA user_version = 5", "PRAGMA database_list", "SELECT * FROM pragma_database_list",
                    "SELECT load_extension('/lib/x86_64-linux-gnu/libm.so.6')", "SELECT writefile('/tmp/x', 'y')",
                    "", "   ", "select" + " " * 5 + ";" + "delete from items"):
            r = self.query(sql)
            self.assertEqual(r.status_code // 100, 4, (sql, r.status_code, r.content))
            self.assertEqual(sha(self.db), self.before, sql)
        # The same through the module, with the checks of the first word skipped: the authorizer alone stops it.
        con = dbexplore.connect(self.app.id, "app.db", dbexplore.Clock())
        for sql in ("DELETE FROM items", "PRAGMA query_only = OFF", "ATTACH ':memory:' AS m", "CREATE TABLE t (x)",
                    "UPDATE items SET name = 'x'"):
            with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                con.execute(sql)
        con.close()
        self.assertFalse((self.outside / "evil.db").exists())
        self.assertEqual(sha(self.db), self.before)
        self.assertEqual(self.query("SELECT count(*) FROM items").json()["rows"], [[7]])

    def test_slow_queries_are_stopped(self):
        with mock.patch.object(dbexplore, "TIME_CAP", 0.4):
            r = self.query("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT count(*) FROM c")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("stopped", r.json()["detail"])

    def test_wal_database_in_a_folder_that_cannot_be_written(self):
        con = sqlite3.connect(self.data / "wal.db")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE t (x)")
        con.execute("INSERT INTO t VALUES (1)")
        con.commit()
        con.close()  # a clean close removes -wal and -shm
        os.chmod(self.data, 0o555)
        try:
            self.assertEqual(self.query("SELECT x FROM t", "wal.db").json()["rows"], [[1]])
        finally:
            os.chmod(self.data, 0o755)

    # -- hostile data folders
    def test_symlinked_file_is_refused_and_not_listed(self):
        os.symlink(self.secret_db, self.data / "link.db")
        self.assertNotIn("link.db", [f["path"] for f in self.get("db").json()["files"]])
        for url in ("db?file=link.db", "db/rows?file=link.db&table=secrets"):
            r = self.get(url)
            self.assertEqual(r.status_code, 403, url)
            self.assertNotIn("the-key", r.content.decode())
        r = self.query("SELECT v FROM secrets", "link.db")
        self.assertEqual(r.status_code, 403)
        self.assertNotIn("the-key", r.content.decode())

    def test_symlinked_folder_component_is_refused(self):
        os.symlink(self.outside, self.data / "dir")
        self.assertEqual(self.get("db?file=dir/kern.sqlite3").status_code, 403)
        self.assertEqual(self.query("SELECT v FROM secrets", "dir/kern.sqlite3").status_code, 403)
        self.assertEqual([f["path"] for f in self.get("db").json()["files"]], ["app.db"])

    def test_swapped_data_folder_is_refused(self):
        # The app owns its home folder, so it can replace "data" by a link to anywhere.
        shutil.copy(self.secret_db, self.outside / "app.db")
        shutil.rmtree(self.data)
        os.symlink(self.outside, self.data)
        r = self.get("db")
        self.assertEqual(r.json(), {"files": [], "file": None, "tables": []})
        for r in (self.get("db?file=app.db"), self.get("db?file=kern.sqlite3"), self.query("SELECT v FROM secrets", "app.db")):
            self.assertEqual(r.status_code, 403)
            self.assertNotIn("the-key", r.content.decode())

    def test_swapped_home_folder_is_refused(self):
        home = core.home_dir(self.app.id)
        moved = home.with_name("home-real")
        home.rename(moved)
        os.symlink(moved, home)  # realpath(data) is no longer <apps>/<id>/home/data
        self.assertEqual(self.get("db?file=app.db").status_code, 403)

    def test_path_tricks(self):
        for f in ("../kern.sqlite3", "a/../app.db", "/etc/passwd", str(self.secret_db), "./app.db", "app.db/", "x\0y", "..",
                  "sub//app.db", "..\\app.db"):
            r = self.get("db?file=" + f.replace("\0", "%00").replace("\\", "%5C"))
            self.assertIn(r.status_code, (400, 403, 404), (f, r.status_code))
            self.assertNotIn("the-key", r.content.decode())
        self.assertEqual(self.get("db?file=missing.db").status_code, 404)
        self.assertEqual(self.get("db?file=" + "a/" * 300 + "x.db").status_code, 400)

    def test_files_of_another_owner_are_refused(self):
        # A hard link to a file of Kern's is owned by Kern, not by the app's user.
        real = os.lstat

        def fake(path, *a, **kw):
            st = real(path, *a, **kw)
            if str(path).endswith("app.db"):
                return types.SimpleNamespace(st_mode=st.st_mode, st_uid=st.st_uid + 1, st_size=st.st_size, st_dev=st.st_dev, st_ino=st.st_ino)
            return st

        with mock.patch.object(dbexplore.os, "lstat", fake):
            r = self.get("db?file=app.db")
        self.assertEqual(r.status_code, 403)
        self.assertIn("does not belong", r.json()["detail"])

    def test_planted_wal_or_journal_symlink_is_refused(self):
        for suffix in ("-wal", "-shm", "-journal"):
            os.symlink(self.secret_db, str(self.db) + suffix)
            self.assertEqual(self.get("db?file=app.db").status_code, 403, suffix)
            os.unlink(str(self.db) + suffix)
        self.assertEqual(self.get("db?file=app.db").status_code, 200)

    def test_fifo_and_non_database_files(self):
        os.mkfifo(self.data / "pipe.db")
        (self.data / "plain.txt").write_text("hello")
        (self.data / "fake.db").write_text("not sqlite at all")
        files = {f["path"]: f["is_sqlite"] for f in self.get("db").json()["files"]}  # must not hang on the FIFO
        self.assertEqual(files, {"app.db": True, "fake.db": False})
        self.assertEqual(self.get("db?file=pipe.db").status_code, 400)
        self.assertEqual(self.get("db?file=fake.db").status_code, 400)
        self.assertEqual(self.get("db?file=plain.txt").status_code, 400)

    def test_file_name_cannot_inject_uri_parameters(self):
        odd = self.data / "x?mode=rwc&y.db"
        shutil.copy(self.db, odd)
        before = sha(odd)
        self.assertEqual(self.query("SELECT count(*) FROM items", odd.name).json()["rows"], [[7]])
        self.assertEqual(self.query("WITH x AS (SELECT 1) DELETE FROM items", odd.name).status_code, 403)
        self.assertEqual(sha(odd), before)

    def test_file_swapped_after_the_check_is_caught(self):
        real_safe, real_sniff = dbexplore.safe_file, dbexplore._sniff

        def swap(path):
            ok = real_sniff(path)
            os.unlink(path)  # the app replaces the file after the checks, right before SQLite opens it
            os.symlink(self.secret_db, path)
            return ok

        with mock.patch.object(dbexplore, "_sniff", swap):
            r = self.query("SELECT v FROM secrets")
        self.assertEqual(r.status_code, 409, r.content)  # SQLite opened a file other than the one that was checked
        self.assertNotIn("the-key", r.content.decode())
        # ... and a swap between the path check and the header check is caught by the header check (no links followed).
        os.unlink(self.db)
        shutil.copy(self.outside / "kern.sqlite3", self.db)

        def swap_early(app_id, rel):
            path, st = real_safe(app_id, rel)
            os.unlink(path)
            os.symlink(self.secret_db, path)
            return path, st

        with mock.patch.object(dbexplore, "safe_file", swap_early):
            r = self.query("SELECT v FROM secrets")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertNotIn("the-key", r.content.decode())


class DatabaseEditTests(AppsRoot, TestCase):
    """Row edits: the API hands them to the apps worker, here replaced by a direct call to what it runs."""

    def setUp(self):
        super().setUp()
        self.c = authed()
        user = User.objects.get(username="tester")
        self.app = App.objects.create(owner=user.id, slug="hens", name="Hens", secret="s", hook_secret="h")
        data = core.data_dir(self.app.id)
        data.mkdir(parents=True)
        self.db = data / "app.db"
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, weight REAL, note TEXT DEFAULT 'none');
            INSERT INTO items VALUES (1, 'hen', 1.5, 'a'), (9007199254740993, 'big', NULL, 'b');
            CREATE TABLE pairs (a TEXT, b INTEGER, v, PRIMARY KEY (a, b)) WITHOUT ROWID;
            INSERT INTO pairs VALUES ('x', 1, 5);
            CREATE TABLE odd ("rowid" TEXT, v TEXT);
            INSERT INTO odd VALUES ('same', 'first'), ('same', 'second');
            CREATE VIEW names AS SELECT name FROM items;
        """)
        con.close()

        def worker(path, change=None, timeout=3):
            try:
                dbexplore.write(int(path.rsplit("/", 1)[1]), change.pop("file"), change)
            except dbexplore.DbError as e:
                return {"error": str(e), "status": e.status}
            return {"ok": True}

        patch = mock.patch.object(api, "worker_post", worker)
        patch.start()
        self.addCleanup(patch.stop)

    def rows(self, table):
        return self.c.get(f"/api/apps/hens/db/rows?file=app.db&table={table}").json()

    def send(self, table, op, **more):
        return self.c.post("/api/apps/hens/db/write", {"file": "app.db", "table": table, "op": op, **more}, format="json")

    def sql(self, q):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(q).fetchall()
        finally:
            con.close()

    def test_update_insert_delete(self):
        r = self.rows("items")
        self.assertTrue(r["editable"])
        self.assertEqual(r["rows"][1][0], "9007199254740993")  # as text: a browser would round the number
        big = r["keys"][1]
        r2 = self.send("items", "update", key=big, values={"name": "huge", "weight": "2.5"}, expect={"name": "big", "weight": None})
        self.assertEqual(r2.status_code, 200, r2.content)
        self.assertEqual(self.sql("SELECT name, weight FROM items WHERE id = 9007199254740993"), [("huge", 2.5)])
        self.assertEqual(self.send("items", "insert", values={"name": "new"}).status_code, 200)
        self.assertEqual(self.sql("SELECT note FROM items WHERE name = 'new'"), [("none",)])
        self.assertEqual(self.send("items", "delete", key=big, expect={"name": "huge"}).status_code, 200)
        self.assertEqual(self.sql("SELECT count(*) FROM items"), [(2,)])

    def test_without_rowid_and_a_column_called_rowid(self):
        key = self.rows("pairs")["keys"][0]
        self.assertEqual(self.send("pairs", "update", key=key, values={"v": 6}, expect={"v": 5}).status_code, 200)
        self.assertEqual(self.sql("SELECT v FROM pairs"), [(6,)])
        key = self.rows("odd")["keys"][1]
        self.assertEqual(self.send("odd", "delete", key=key).status_code, 200)
        self.assertEqual(self.sql("SELECT v FROM odd"), [("first",)])

    def test_full_value_of_long_text(self):
        long = "y" * 5000
        self.send("items", "update", key="[1]", values={"note": long})
        r = self.c.get("/api/apps/hens/db/cell?file=app.db&table=items&key=%5B1%5D&column=note")
        self.assertEqual(r.json(), {"value": long})

    def test_the_longest_editable_value_gets_through(self):
        long = "\u65e5" * dbexplore.EDIT_TEXT
        self.assertEqual(self.send("items", "update", key="[1]", values={"note": long}).status_code, 200)
        r = self.send("items", "update", key="[1]", values={"note": long[::-1] + ""}, expect={"note": long})
        self.assertEqual(r.status_code, 200, r.content[:300])

    def test_large_integers_and_infinity_in_untyped_columns(self):
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE loose (a, b)")
        con.execute("INSERT INTO loose VALUES (?, 9e999)", (2 ** 60,))
        con.commit()
        con.close()
        r = self.rows("loose")
        shown = dict(zip(r["columns"], r["rows"][0]))
        self.assertEqual(shown, {"a": str(2 ** 60), "b": "inf"})
        up = self.send("loose", "update", key=r["keys"][0], values={"a": str(2 ** 60 + 1)}, expect={"a": shown["a"]})
        self.assertEqual(up.status_code, 200, up.content)
        self.assertEqual(self.sql("SELECT a, typeof(a) FROM loose"), [(2 ** 60 + 1, "integer")])
        gone = self.send("loose", "delete", key=r["keys"][0], expect={"a": str(2 ** 60 + 1), "b": "inf"})
        self.assertEqual(gone.status_code, 200, gone.content)

    def test_refusals_change_nothing(self):
        before = sha(self.db)
        for status, args in (
            (409, dict(table="items", op="update", key="[1]", values={"name": "z"}, expect={"name": "stale"})),
            (409, dict(table="items", op="delete", key="[77]")),
            (400, dict(table="items", op="update", key="[1]", values={"name": None})),
            (400, dict(table="items", op="update", key="[1]", values={"nope": 1})),
            (400, dict(table="items", op="update", key="[1]", values={"name": {"a": 1}})),
            (400, dict(table="items", op="delete", key="[1, 2]")),
            (400, dict(table="items", op="drop", key="[1]")),
            (400, dict(table="names", op="insert", values={"name": "z"})),
            (404, dict(table='items"; DROP TABLE items; --', op="insert")),
        ):
            r = self.send(args.pop("table"), args.pop("op"), **args)
            self.assertEqual(r.status_code, status, r.content)
        self.assertEqual(sha(self.db), before)

    def test_links_are_not_written_through(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        outside = Path(folder) / "secret.db"
        shutil.copy(self.db, outside)
        before = sha(outside)
        os.symlink(outside, core.data_dir(self.app.id) / "link.db")
        r = self.c.post("/api/apps/hens/db/write", {"file": "link.db", "table": "items", "op": "delete", "key": "[1]"}, format="json")
        self.assertEqual(r.status_code, 403, r.content)
        self.assertEqual(sha(outside), before)

    def test_someone_else_and_a_silent_worker(self):
        from rest_framework.test import APIClient

        other = User.objects.create_user("other", password=TEST_PASSWORD, is_staff=True)
        c2 = APIClient(HTTP_X_KERN="1")
        c2.force_login(other)
        self.assertEqual(c2.post("/api/apps/hens/db/write", {"table": "items", "op": "insert"}, format="json").status_code, 404)
        with mock.patch.object(api, "worker_post", return_value=None):
            self.assertEqual(self.send("items", "insert", values={"name": "z"}).status_code, 503)


# ---------------------------------------------------------------------------------------- tasks


class TasksTests(AppsRoot, TestCase):
    def setUp(self):
        super().setUp()
        self.c = authed()
        self.user = User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h", state="running")

    def test_builder_keeps_several_conversations(self):
        one = BuilderChat.objects.create(app=self.app, title="Add a chart", transcript=[{"role": "user", "text": "Add a chart"}])
        two = BuilderChat.objects.create(app=self.app, title="Dark theme", transcript=[{"role": "user", "text": "Dark theme"}])
        listed = self.c.get("/api/apps/hens/builder/chats").json()
        self.assertEqual({c["id"] for c in listed}, {one.pk, two.pk})
        self.assertEqual(self.c.get(f"/api/apps/hens/builder?chat={one.pk}").json()["title"], "Add a chart")
        self.assertEqual(self.c.get("/api/apps/hens/builder?chat=new").json()["transcript"], [])
        self.assertEqual(self.c.delete(f"/api/apps/hens/builder?chat={one.pk}").status_code, 200)
        self.assertEqual([c["id"] for c in self.c.get("/api/apps/hens/builder/chats").json()], [two.pk])

    def test_shape_with_the_worker_up(self):
        now = deploy.timezone.now()
        Deployment.objects.create(app=self.app, number=1, status="live", finished=now)
        Deployment.objects.create(app=self.app, number=2, status="building", started=now, subject="Add chart", trigger="ai")
        Deployment.objects.create(app=self.app, number=3, status="queued", trigger="push")
        Deployment.objects.create(app=self.app, number=4, status="queued", trigger="manual")
        BuilderChat.objects.create(app=self.app, status="running", progress=[{"verb": "Read", "detail": "app.py"}])
        live = {"running": True, "pid": 77, "uptime": 120, "restarts": 2, "cpu": 3.5, "rss": 4096}
        procs = [{"pid": 77, "ppid": 1, "cmd": "python app.py", "cpu": 3.5, "mem_bytes": 4096, "age_s": 120}]
        with mock.patch.object(api, "worker_status", return_value={"apps": {str(self.app.id): live}}), \
                mock.patch.object(api, "worker_get", return_value={"processes": procs}) as wg:
            r = self.c.get("/api/apps/hens/tasks")
        self.assertEqual(r.status_code, 200, r.content)
        wg.assert_called_once_with(f"/processes/{self.app.id}")
        j = r.json()
        self.assertEqual(j["state"], "running")
        self.assertEqual(j["process"], {"pid": 77, "uptime_s": 120, "restarts": 2, "cpu": 3.5, "mem_bytes": 4096})
        self.assertEqual(j["processes"], procs)
        self.assertEqual(j["deploy"], {"number": 2, "status": "building", "started": now.isoformat(), "subject": "Add chart"})
        self.assertEqual(j["queued"], [{"number": 3, "status": "queued", "trigger": "push"},
                                        {"number": 4, "status": "queued", "trigger": "manual"}])
        self.assertEqual(j["builder"], {"status": "running", "step": "Read: app.py"})
        self.assertTrue(j["worker_up"])

    def test_degrades_when_the_worker_is_down(self):
        with mock.patch.object(api, "worker_status", return_value=None):
            j = self.c.get("/api/apps/hens/tasks").json()
        self.assertEqual((j["worker_up"], j["process"], j["processes"], j["deploy"], j["queued"], j["builder"]),
                         (False, None, [], None, [], None))
        # The worker answers /status but not /processes
        with mock.patch.object(api, "worker_status", return_value={"apps": {str(self.app.id): {"running": True, "pid": 5}}}), \
                mock.patch.object(api, "worker_get", return_value=None):
            j = self.c.get("/api/apps/hens/tasks").json()
        self.assertEqual((j["worker_up"], j["process"]["pid"], j["processes"]), (True, 5, []))

    def test_real_process_tree(self):
        from .supervisor import Instance, Runtime, Supervisor

        env = {**os.environ, "SECRET_TOKEN_FOR_TEST": "hunter2"}
        p = subprocess.Popen(["sh", "-c", "sleep 30 & sleep 30 & wait"], env=env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            sup = Supervisor()
            rt = Runtime(app={"id": 1})
            rt.current = Instance(1, 1, core.Plan(runtime="command"), Path(self.root), port=1,
                                  proc=types.SimpleNamespace(pid=p.pid, returncode=None))
            sup.apps[1] = rt
            deadline = __import__("time").time() + 5
            while __import__("time").time() < deadline and len(sup.processes(1)) < 3:
                __import__("time").sleep(0.1)
            procs = sup.processes(1)
            self.assertEqual(len(procs), 3, procs)
            self.assertEqual(procs[0]["pid"], p.pid)  # the root comes first
            self.assertEqual({q["ppid"] for q in procs[1:]}, {p.pid})
            self.assertEqual(sorted(q["cmd"] for q in procs[1:]), ["sleep 30", "sleep 30"])
            for q in procs:
                self.assertEqual(set(q), {"pid", "ppid", "cmd", "cpu", "mem_bytes", "age_s"})
                self.assertGreater(q["mem_bytes"], 0)
                self.assertLessEqual(len(q["cmd"]), 200)
            self.assertNotIn("hunter2", json.dumps(procs))  # command lines only, never the environment
            self.assertEqual(Supervisor().processes(1), [])
            rt.current = None
            self.assertEqual(sup.processes(1), [])
        finally:
            os.killpg(p.pid, 9)
            p.wait()

    def test_control_route_needs_the_token(self):
        from .supervisor import Supervisor

        async def run():
            sup = Supervisor()
            sup.processes = lambda app_id: [{"pid": app_id}]
            with mock.patch.object(core, "control_token", return_value="tok"):
                client = TestClient(TestServer(gateway.Control(sup).app()))
                await client.start_server()
                try:
                    self.assertEqual((await client.get("/processes/5")).status, 403)
                    r = await client.get("/processes/5", headers={"X-Kern-Control": "tok"})
                    self.assertEqual(await r.json(), {"processes": [{"pid": 5}]})
                    change = {"file": "a.db", "op": "insert", "table": "t", "values": {}}
                    self.assertEqual((await client.post("/db/5", json=change)).status, 403)
                    with mock.patch.object(dbexplore, "write") as write:
                        r = await client.post("/db/5", json=change, headers={"X-Kern-Control": "tok"})
                        self.assertEqual(await r.json(), {"ok": True})
                    write.assert_called_once_with(5, "a.db", {"op": "insert", "table": "t", "key": None, "values": {}, "expect": None})
                finally:
                    await client.close()

        asyncio.run(run())


class BuilderToolTests(AppsRoot, TestCase):
    def setUp(self):
        super().setUp()
        self.user = authed() and User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h")
        self.chat = BuilderChat.objects.create(app=self.app, status="running")
        self.sup = mock.Mock()
        self.sess = builder.Session(self.app, self.chat, types.SimpleNamespace(sup=self.sup))

    def test_tools_are_declared_and_dispatch(self):
        names = {t["name"] for t in builder.TOOLS}
        self.assertTrue({"query_db", "list_processes"} <= names)
        for n in names:
            self.assertTrue(callable(getattr(builder.Session, n)), n)
        self.assertIn("query_db", builder.SYSTEM)
        self.assertIn("list_processes", builder.SYSTEM)
        self.assertTrue({"search_files", "write_files", "move_file"} <= names)
        for word in ("search_files", "write_files", "move_file", "start_line", "replace_all"):
            self.assertIn(word, builder.SYSTEM, word)
        self.assertIn('"replace_all"', json.dumps(builder.TOOLS))

    def test_query_db_reads_and_cannot_write(self):
        self.assertIn("no SQLite database", json.loads(builder._execute(self.sess, "query_db", {"sql": "select 1"}))["error"])
        d = core.data_dir(self.app.id)
        d.mkdir(parents=True)
        con = sqlite3.connect(d / "app.db")
        con.execute("CREATE TABLE t (x)")
        con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(300)])
        con.commit()
        con.close()
        before = sha(d / "app.db")
        out = json.loads(builder._execute(self.sess, "query_db", {"sql": "SELECT x FROM t"}))
        self.assertEqual((len(out["rows"]), out["truncated"], out["file"], out["columns"]), (100, True, "app.db", ["x"]))
        err = json.loads(builder._execute(self.sess, "query_db", {"sql": "DELETE FROM t", "file": "app.db"}))
        self.assertIn("error", err)
        self.assertIn("error", json.loads(builder._execute(self.sess, "query_db", {"sql": "select 1", "file": "../x"})))
        self.assertEqual(sha(d / "app.db"), before)

    def test_list_processes_is_what_the_tasks_endpoint_shows(self):
        self.sup.status.return_value = {"apps": {str(self.app.id): {"running": True, "pid": 9, "uptime": 3, "restarts": 0, "cpu": 1, "rss": 2}}}
        self.sup.processes.return_value = [{"pid": 9, "ppid": 1, "cmd": "node server.js", "cpu": 1, "mem_bytes": 2, "age_s": 3}]
        out = json.loads(builder._execute(self.sess, "list_processes", {}))
        self.assertEqual(set(out), set(tasks.build(self.app).keys()))
        self.assertEqual((out["process"]["pid"], out["processes"][0]["cmd"]), (9, "node server.js"))


class BuilderFileToolTests(AppsRoot, TestCase):
    """The file tools, on both kinds of file: changes not deployed yet (staged) and files already in the repository."""

    def setUp(self):
        super().setUp()
        self.user = authed() and User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h",
                                      source="kern", repo="app-hens", branch="main")
        api.g.create("app-hens", "Source")
        source.commit(self.app, {"app.py": "def hen():\n    return 1\n", "old.txt": "moved\n",
                                 "bin.dat": b"\xff\xfe\x00\x01", "notes.txt": "one\ntwo\n"},
                      "Start", "tester", "kern:create")
        self.chat = BuilderChat.objects.create(app=self.app, status="running")
        self.sess = builder.Session(self.app, self.chat, types.SimpleNamespace(sup=mock.Mock()))

    def run_tool(self, name, **args):
        return builder._execute(self.sess, name, args)

    def err(self, name, **args):
        out = json.loads(self.run_tool(name, **args))
        self.assertIn("error", out, out)
        return out["error"]

    def paths(self):
        return [line.split("  ")[0] for line in self.run_tool("list_files").splitlines()]

    def test_dispatch_is_whitelisted_to_the_declared_tools(self):
        self.assertIn("Unknown tool", json.loads(self.run_tool("drop_everything"))["error"])
        self.assertIn("Unknown tool", json.loads(builder._execute(self.sess, "__init__", {}))["error"])

    def test_read_file_whole_small_and_numbered_ranges(self):
        self.sess.write_file("staged.txt", "one\ntwo\nthree\n")
        self.assertEqual(self.run_tool("read_file", path="staged.txt"), "one\ntwo\nthree\n")
        out = self.run_tool("read_file", path="staged.txt", start_line=2, end_line=3)
        self.assertIn("lines 2-3 of 3", out)
        self.assertIn("     2  two\n     3  three", out)
        self.assertEqual(self.run_tool("read_file", path="notes.txt"), "one\ntwo\n")  # deployed file, whole
        self.assertIn("     2  two", self.run_tool("read_file", path="notes.txt", start_line="2"))  # numbers as text are fine
        self.assertIn("past the end", self.err("read_file", path="notes.txt", start_line=9))
        self.assertIn("whole number", self.err("read_file", path="notes.txt", start_line="two"))
        self.assertIn("1 or more", self.err("read_file", path="notes.txt", start_line=0))
        self.assertIn("same as or after", self.err("read_file", path="notes.txt", start_line=2, end_line=1))
        self.assertIn("does not exist", self.err("read_file", path="nope.txt"))
        self.assertIn("valid file path", self.err("read_file", path="../secret"))

    def test_a_big_file_comes_in_numbered_parts_that_say_how_to_read_on(self):
        self.sess.write_file("big.txt", "".join(f"line{i:05d}\n" for i in range(1, 25001)))  # 250,000 characters
        parts = [self.run_tool("read_file", path="big.txt")]
        self.assertIn("lines 1-", parts[0])
        while "cut off after line" in parts[-1]:
            nxt = int(re.search(r"read_file start_line=(\d+)", parts[-1]).group(1))
            parts.append(self.run_tool("read_file", path="big.txt", start_line=nxt))
        self.assertGreaterEqual(len(parts), 3)
        self.assertIn(" 25000  line25000", parts[-1])
        self.assertLessEqual(max(len(p) for p in parts), builder.READ_MAX_CHARS + 500)

    def test_search_files_finds_lines_in_changes_and_deployed_files(self):
        self.sess.write_file("index.html", "<h1>hens</h1>\nhens everywhere\n")
        self.sess.delete_file("old.txt")
        out = self.run_tool("search_files", pattern="hens")
        self.assertIn("index.html:1: <h1>hens</h1>", out)
        self.assertIn("index.html:2: hens everywhere", out)
        self.assertNotIn("app.py", out)
        self.assertIn("app.py:1: def hen", self.run_tool("search_files", pattern="def h", path_glob="*.py"))
        self.assertNotIn("index.html", self.run_tool("search_files", pattern="hens", path_glob="*.py"))
        self.assertIn("No line matches", self.run_tool("search_files", pattern="moved"))  # deleted: not searched
        self.assertNotIn("bin.dat", self.run_tool("search_files", pattern="."))  # binary: skipped
        self.assertIn("valid regular expression", self.err("search_files", pattern="(unclosed"))
        self.assertIn("Give the text", self.err("search_files", pattern=""))

    def test_search_files_stops_at_its_cap_and_says_so(self):
        self.sess.write_file("many.txt", "x\n" * 150)
        out = self.run_tool("search_files", pattern="^x$", path_glob="many.txt")
        rows = [line for line in out.splitlines() if line.startswith("many.txt:")]
        self.assertEqual(len(rows), builder.SEARCH_MAX_MATCHES)
        self.assertIn(f"stopped after {builder.SEARCH_MAX_MATCHES} lines", out)

    def test_edit_file_counts_the_matches_and_replace_all_changes_them_all(self):
        self.sess.write_file("s.txt", "a\nb\na\nc a\n")
        msg = self.err("edit_file", path="s.txt", old="a", new="x")
        self.assertIn("occurs 3 times", msg)
        self.assertIn("lines 1, 3, 4", msg)
        self.assertIn("replace_all", msg)
        self.assertIn("(3 places)", self.run_tool("edit_file", path="s.txt", old="a", new="x", replace_all=True))
        self.assertEqual(self.run_tool("read_file", path="s.txt"), "x\nb\nx\nc x\n")
        before = self.run_tool("read_file", path="s.txt")
        self.assertIn("not found", self.err("edit_file", path="s.txt", old="zzz", new="y"))
        self.assertIn("can't be empty", self.err("edit_file", path="s.txt", old="", new="y", replace_all=True))
        self.assertEqual(self.run_tool("read_file", path="s.txt"), before)  # refusals change nothing
        self.assertIn("Edited notes.txt", self.run_tool("edit_file", path="notes.txt", old="two", new="TWO"))  # deployed
        self.assertEqual(self.run_tool("read_file", path="notes.txt"), "one\nTWO\n")

    def test_write_files_checks_everything_before_saving_anything(self):
        self.assertIn("valid file path", self.err("write_files", files=[
            {"path": "ok.txt", "content": "fine"}, {"path": "../x", "content": "no"}]))
        self.assertIsNone(self.sess._read("ok.txt"))  # the good one was not saved either
        self.assertIn("twice", self.err("write_files", files=[{"path": "a.txt", "content": "1"}, {"path": "/a.txt", "content": "2"}]))
        self.assertIn("exactly a text path", self.err("write_files", files=[{"path": "a.txt", "content": "1", "mode": "x"}]))
        self.assertIn("At most", self.err("write_files", files=[{"path": f"f{i}.txt", "content": ""} for i in range(21)]))
        self.assertIn("list", self.err("write_files", files="nope"))
        self.assertIn("list", self.err("write_files", files=[]))
        self.assertIsNone(self.sess._read("a.txt"))
        self.assertIn("Saved 2 files", self.run_tool("write_files", files=[
            {"path": "a.txt", "content": "1"}, {"path": "dir/b.txt", "content": "2"}]))
        self.assertEqual(self.run_tool("read_file", path="dir/b.txt"), "2")
        self.run_tool("write_files", files=[{"path": "notes.txt", "content": "new\n"}])  # over a deployed file
        self.assertEqual(self.run_tool("read_file", path="notes.txt"), "new\n")

    def test_move_file_renames_changed_and_deployed_files(self):
        self.assertIn("Moved old.txt to sub/new.txt", self.run_tool("move_file", to="sub/new.txt", **{"from": "old.txt"}))
        self.assertEqual(self.run_tool("read_file", path="sub/new.txt"), "moved\n")
        self.assertNotIn("old.txt", self.paths())
        self.assertIn("sub/new.txt", self.paths())
        # A file made in this turn and then moved simply has its new name.
        self.sess.write_file("tmp.txt", "t")
        self.run_tool("move_file", to="final.txt", **{"from": "tmp.txt"})
        self.assertNotIn("tmp.txt", self.sess.staged)
        self.assertEqual(self.sess.staged["final.txt"], "t")
        # Refusals change nothing.
        self.assertIn("already exists", self.err("move_file", to="notes.txt", **{"from": "sub/new.txt"}))
        self.assertIn("already called that", self.err("move_file", to="sub/new.txt", **{"from": "sub/new.txt"}))
        self.assertIn("does not exist", self.err("move_file", to="x.txt", **{"from": "missing.txt"}))
        self.assertIn("valid file path", self.err("move_file", to="../escape.txt", **{"from": "notes.txt"}))
        self.assertIn("valid file path", self.err("move_file", to=".git/config", **{"from": "notes.txt"}))
        self.assertIn("valid file path", self.err("move_file", to="x.txt", **{"from": ".git/config"}))
        self.assertIn("not a text file", self.err("move_file", to="bin2.dat", **{"from": "bin.dat"}))
        self.assertIn("Bad arguments", self.run_tool("move_file", **{"from": "notes.txt"}))  # no "to"
        self.assertIn("unexpected", self.run_tool("move_file", to="x.txt", **{"from": "notes.txt", "extra": "1"}))
        self.assertIn("notes.txt", self.paths())
        # Moving a deployed file stages its old name as a deletion (committed by deploy; see the expected failure below).
        self.assertIsNone(self.sess.staged["old.txt"])
        self.assertEqual(self.sess.staged["sub/new.txt"], "moved\n")

    def test_a_file_made_and_moved_in_one_turn_is_committed_under_its_new_name(self):
        self.sess.write_file("tmp.txt", "t")
        self.run_tool("move_file", to="final.txt", **{"from": "tmp.txt"})
        self.sess.commit("Add final")
        self.assertEqual(self.sess._read("final.txt"), "t")
        self.assertIsNone(self.sess._read("tmp.txt"))

    def test_a_deployed_file_can_be_deleted_and_committed(self):
        self.sess.delete_file("old.txt")
        self.sess.commit("Delete old")
        self.assertIsNone(self.sess._read("old.txt"))


# ------------------------------------------------------------------------------- hardening (v1 review)


def _static_app(slug="site", owner=1, **extra) -> dict:
    return {"id": 5, "slug": slug, "owner": owner, "name": "Site", "icon": "", "access": "private",
            "public_paths": ["/api/ingest"], "strip_prefix": True, "secret": "sek", "state": "running",
            "owner_ok": True, "hook_secret": "h", **extra}


class StaticFilesBase(AppsRoot):
    """A static app (id 5) with links planted by its own user, and files of Kern's next to it."""

    APP = 5

    def setUp(self):
        super().setUp()
        root = Path(self.root)
        self.release = core.release_dir(self.APP, 1)
        (self.release / "sub").mkdir(parents=True)
        (self.release / "index.html").write_text("INDEX")
        (self.release / "sub" / "page.txt").write_text("PAGE")
        (self.release / "app.mjs").write_text("export {}")
        data = core.data_dir(self.APP)
        data.mkdir(parents=True)
        (data / "app.db").write_text("APP-DATA")
        (root / "secret.txt").write_text("KERN-SECRET")  # stands for kern.sqlite3 and secrets/kern.key
        (root / "kern").mkdir()
        (root / "kern" / "secret.txt").write_text("KERN-SECRET")
        os.symlink(root / "secret.txt", self.release / "link.txt")
        os.symlink(root / "secret.txt", self.release / "link")
        os.symlink(root / "kern", self.release / "linkdir")

    def read(self, rel, root=None):
        f = safefs.open_static(self.APP, root or self.release, rel)
        if f is None:
            return None
        try:
            return os.read(f.fd, 1000).decode()
        finally:
            os.close(f.fd)


class SafeStaticTests(StaticFilesBase, SimpleTestCase):
    def test_serves_files_folders_and_single_page_fallback(self):
        self.assertEqual(self.read(""), "INDEX")
        self.assertEqual(self.read("sub/page.txt"), "PAGE")
        self.assertEqual(self.read("sub"), "INDEX")  # a folder without index.html: the app's own page
        self.assertEqual(self.read("some/route"), "INDEX")
        self.assertIsNone(self.read("missing.css"))

    def test_never_leaves_the_static_folder(self):
        for rel in ("../../data/app.db", "sub/../../../data/app.db", "../../../../secret.txt", "./index.html",
                    "sub/..", "a\\..\\b", "x\0y"):
            self.assertIsNone(safefs.open_static(self.APP, self.release, rel), rel)

    def test_links_are_refused_not_followed(self):
        self.assertIsNone(self.read("link.txt"))
        self.assertIsNone(self.read("linkdir/secret.txt"))
        self.assertEqual(self.read("link"), "INDEX")  # refused, then the single-page fallback; never the target
        self.assertEqual(self.read("linkdir"), "INDEX")

    def test_a_swapped_releases_folder_is_refused(self):
        evil = Path(self.root) / "kern" / "releases" / "1"
        evil.mkdir(parents=True)
        (evil / "index.html").write_text("KERN-SECRET")
        rel = core.releases_dir(self.APP)
        os.rename(rel, Path(self.root) / "moved")
        os.symlink(evil.parent, rel)
        self.assertIsNone(self.read(""))
        self.assertIsNone(self.read("index.html"))

    def test_isolated_only_files_of_the_apps_user(self):
        with mock.patch.object(isolation, "_isolated", True):
            with mock.patch.object(isolation, "uid_of", return_value=os.getuid()):
                self.assertEqual(self.read("sub/page.txt"), "PAGE")
            with mock.patch.object(isolation, "uid_of", return_value=os.getuid() + 1):
                self.assertIsNone(self.read("sub/page.txt"))  # e.g. a hard link to a file of Kern's

    def test_builder_http_request_uses_the_same_checks(self):
        from .supervisor import Instance, Runtime

        rt = Runtime(app=_static_app(), current=Instance(self.APP, 1, core.Plan("static"), self.release, static_root=self.release))
        call = lambda p: asyncio.run(gateway.call_app(None, rt, "GET", p))  # noqa: E731
        self.assertEqual(call("/sub/page.txt"), {"status": 200, "body": "PAGE"})
        for p in ("/../../../../secret.txt", "/link.txt", "/linkdir/secret.txt", "/%2e%2e/%2e%2e/data/app.db",
                  "/../../data/app.db"):
            self.assertEqual(call(p)["status"], 404, p)


class GatewayHardeningTests(StaticFilesBase, SimpleTestCase):
    def setUp(self):
        super().setUp()
        from .supervisor import Instance, Runtime

        self.rt = Runtime(app=_static_app(), current=Instance(self.APP, 1, core.Plan("static"), self.release,
                                                               static_root=self.release))
        sup = mock.Mock()
        sup.find = lambda slug: self.rt if slug == "site" else None
        sup.apps = {self.APP: self.rt}
        self.gw = gateway.Gateway(sup)
        self.gw.sessions.user = mock.AsyncMock(return_value={"id": 1, "username": "me", "admin": True})

    def run_client(self, fn):
        async def go():
            client = TestClient(TestServer(self.gw.app()))
            await client.start_server()
            try:
                return await fn(client)
            finally:
                await client.close()

        return asyncio.run(go())

    @staticmethod
    async def raw(client, path: str, method: str = "GET") -> int:
        """The status for ``path`` sent exactly as written (the test client would remove dot segments)."""
        r, w = await asyncio.open_connection(client.host, client.port)
        w.write(f"{method} {path} HTTP/1.1\r\nHost: k\r\nConnection: close\r\n\r\n".encode())
        await w.drain()
        line = await r.readline()
        w.close()
        return int(line.split()[1])

    def test_static_files_through_the_gateway(self):
        async def go(client):
            out = {}
            for p in ("/site/sub/page.txt", "/site/link.txt", "/site/linkdir/secret.txt", "/site/app.mjs"):
                res = await client.get(p)
                out[p] = (res.status, await res.text(), res.headers.get("Content-Type", ""))
            res = await client.get("/site/sub/page.txt", headers={"Range": "bytes=1-2"})
            out["range"] = (res.status, await res.text())
            res = await client.head("/site/sub/page.txt")
            out["head"] = (res.status, res.headers.get("Content-Length"))
            out["escape"] = await self.raw(client, "/site/../../secret.txt")
            out["escape2"] = await self.raw(client, "/site/%2e%2e/%2e%2e/data/app.db")
            return out

        out = self.run_client(go)
        self.assertEqual(out["/site/sub/page.txt"][:2], (200, "PAGE"))
        self.assertTrue(out["/site/sub/page.txt"][2].startswith("text/plain"))
        self.assertIn("javascript", out["/site/app.mjs"][2])  # modules keep a script type
        self.assertEqual(out["/site/link.txt"][0], 404)
        self.assertEqual(out["/site/linkdir/secret.txt"][0], 404)
        self.assertEqual(out["range"], (206, "AG"))
        self.assertEqual(out["head"], (200, "4"))
        self.assertEqual(out["escape"], 400)
        self.assertEqual(out["escape2"], 400)

    def test_dot_segments_are_refused_before_the_access_check(self):
        self.rt.app = _static_app(access="private")
        self.gw.sessions.user = mock.AsyncMock(return_value=None)

        async def go(client):
            paths = ["/site/api/ingest/../summary", "/site/api/ingest/%2e%2e/summary", "/site/api/ingest/%2E%2e/summary",
                     "/site/api/ingest/%252e%252e/summary", "/site/api/ingest/..%5csummary", "/site/api/ingest/./x",
                     "/site/api/ingest\\..\\summary"]
            return {p: await self.raw(client, p) for p in paths}

        for p, status in self.run_client(go).items():
            self.assertEqual(status, 400, p)
        for ok in ("/api/ingest/x", "/a..b/c.txt", "/file.v2.txt", "/"):
            self.assertFalse(gateway.bad_path(ok), ok)

    def test_apps_of_an_owner_who_may_no_longer_run_apps_are_refused(self):
        self.rt.app = _static_app(owner_ok=False)

        async def go(client):
            res = await client.get("/site/sub/page.txt")
            hook = await client.post(f"/_apps/hook/{self.APP}/h")
            return res.status, await res.text(), hook.status

        status, body, hook = self.run_client(go)
        self.assertEqual(status, 503)
        self.assertNotIn("PAGE", body)
        self.assertEqual(hook, 404)

    def test_service_worker_allowed_is_never_passed_on(self):
        from multidict import CIMultiDict

        up = CIMultiDict([("Content-Type", "text/javascript"), ("Service-Worker-Allowed", "/"),
                          ("service-worker-allowed", "/"), ("Location", "/x"), ("Connection", "close")])
        out = self.gw.response_headers(up, _static_app(), 9200)
        self.assertEqual(out, [("Content-Type", "text/javascript"), ("Location", "/site/x")])


class ReleaseRemovalTests(AppsRoot, TestCase):
    """C3: an app that swaps its releases folder for a link must not make Kern delete what it points to."""

    def setUp(self):
        super().setUp()
        self.user = authed() and User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h")
        isolation.prepare(self.app.id)
        self.victim = Path(self.root) / "users"  # stands for DATA_DIR/users/<id>/
        for n in (1, 2, 3):
            (self.victim / str(n)).mkdir(parents=True)
            (self.victim / str(n) / "kern.sqlite3").write_text("precious")
        self.rel = core.releases_dir(self.app.id)

    def victims_intact(self):
        for n in (1, 2, 3):
            self.assertEqual((self.victim / str(n) / "kern.sqlite3").read_text(), "precious")

    def link_releases(self):
        shutil.rmtree(self.rel)
        os.symlink(self.victim, self.rel)

    def test_a_linked_releases_folder_is_never_walked_or_deleted_through(self):
        self.link_releases()
        self.assertFalse(isolation.releases_ok(self.app.id))
        isolation.remove_tree(self.app.id, self.rel / "2")
        deploy.prune(self.app.id)
        self.victims_intact()

    def test_prune_removes_a_linked_entry_itself(self):
        (self.rel / "7").mkdir()
        os.symlink(self.victim / "1", self.rel / "8")
        deploy.prune(self.app.id)
        self.assertFalse(os.path.lexists(self.rel / "7"))
        self.assertFalse(os.path.lexists(self.rel / "8"))
        self.victims_intact()

    def test_prepare_replaces_the_link_with_a_folder(self):
        self.link_releases()
        isolation.prepare(self.app.id)
        self.assertTrue(isolation.releases_ok(self.app.id))
        self.assertFalse(self.rel.is_symlink())
        self.victims_intact()

    def test_isolated_deletes_only_as_the_apps_user(self):
        (self.rel / "4").mkdir()
        with mock.patch.object(isolation, "_isolated", True), \
                mock.patch.object(isolation, "uid_of", return_value=os.getuid()), \
                mock.patch.object(isolation, "run_as") as run_as, \
                mock.patch.object(isolation.shutil, "rmtree") as rmtree:
            self.assertTrue(isolation.releases_ok(self.app.id))
            isolation.remove_tree(self.app.id, self.rel / "4")
        rmtree.assert_not_called()
        self.assertEqual(run_as.call_args[0][1], ["rm", "-rf", "--one-file-system", "--", str(self.rel / "4")])
        with mock.patch.object(isolation, "_isolated", True), mock.patch.object(isolation, "uid_of", return_value=os.getuid() + 1):
            self.assertFalse(isolation.releases_ok(self.app.id))  # not the app's own folder

    def test_remove_tree_stays_inside_the_home(self):
        with self.assertRaises(ValueError):
            isolation.remove_tree(self.app.id, self.victim / "1")
        with self.assertRaises(ValueError):
            isolation.remove_tree(self.app.id, self.rel / ".." / ".." / ".." / "users")
        self.victims_intact()

    def test_build_refuses_a_releases_folder_it_cannot_repair(self):
        dep = Deployment.objects.create(app=self.app, number=1)
        with mock.patch.object(isolation, "releases_ok", return_value=False):
            with self.assertRaises(deploy.DeployError) as e:
                deploy.build(dep)
        self.assertIn("not a plain folder", str(e.exception))

    def test_orphan_folders_are_removed_on_start(self):
        from . import supervisor

        orphan = core.app_dir(999)
        (orphan / "home" / "data").mkdir(parents=True)
        os.symlink(self.victim, core.apps_root() / "998")  # never followed
        self.assertEqual(supervisor.remove_orphans(), [999])
        self.assertFalse(orphan.exists())
        self.assertTrue(core.app_dir(self.app.id).is_dir())
        self.victims_intact()

    def test_no_folder_is_removed_when_the_database_has_no_apps(self):
        """A worker started against an empty or wrong database must not wipe every app's data."""
        from . import supervisor

        App.objects.all().delete()
        self.assertEqual(supervisor.remove_orphans(), [])
        self.assertTrue(core.app_dir(self.app.id).is_dir())


class ProcessTests(SimpleTestCase):
    """M2: leftover processes of an app's user are killed, and only ever when apps have users of their own."""

    def test_never_without_isolation(self):
        with mock.patch.object(isolation, "_isolated", False), mock.patch.object(isolation.os, "kill") as kill:
            self.assertEqual(isolation.kill_processes(3), 0)
        kill.assert_not_called()

    def test_never_kern_itself(self):
        with mock.patch.object(isolation, "_isolated", True), mock.patch.object(isolation, "uid_of", return_value=os.getuid()), \
                mock.patch.object(isolation.os, "kill") as kill:
            self.assertEqual(isolation.kill_processes(3), 0)
        kill.assert_not_called()

    def test_kills_all_but_the_spared_until_none_is_left(self):
        rounds = iter([[101, 102, 103], [104], []])
        with mock.patch.object(isolation, "_isolated", True), mock.patch.object(isolation, "uid_of", return_value=60001), \
                mock.patch.object(isolation, "_pids_of_uid", side_effect=lambda uid: next(rounds)), \
                mock.patch.object(isolation.os, "kill") as kill:
            self.assertEqual(isolation.kill_processes(3, spare=lambda: {102}), 3)
        self.assertEqual([c.args[0] for c in kill.call_args_list], [101, 103, 104])

    def test_finds_processes_by_uid(self):
        self.assertIn(os.getpid(), isolation._pids_of_uid(os.getuid()))

    def test_limits_reach_the_process(self):
        import sys

        def limit(name, isolated):
            with mock.patch.object(isolation, "_isolated", isolated), mock.patch.object(isolation, "MAX_FILES", 123), \
                    mock.patch.object(isolation, "MAX_PROCS", 77):
                fn = isolation.limits()
            code = f"import resource; print(resource.getrlimit(resource.{name})[0])"
            return subprocess.run([sys.executable, "-I", "-c", code], preexec_fn=fn, capture_output=True, text=True).stdout.strip()

        self.assertEqual(limit("RLIMIT_NOFILE", False), "123")
        self.assertEqual(limit("RLIMIT_NPROC", True), "77")
        self.assertNotEqual(limit("RLIMIT_NPROC", False), "77")  # Kern's own user: no process cap


class SupervisorHardeningTests(AppsRoot, TransactionTestCase):
    """Committed rows: the supervisor reads them from its own threads."""

    def setUp(self):
        super().setUp()
        self.c = authed()
        self.user = User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h")

    def test_owner_may_run_apps(self):
        from accounts import site

        from .supervisor import load_snapshots

        self.assertTrue(load_snapshots()[0]["owner_ok"])
        self.assertEqual(core.allowed_owners({self.user.id, 12345}), {self.user.id})
        User.objects.filter(pk=self.user.pk).update(is_staff=False)
        self.assertEqual(core.allowed_owners({self.user.id}), set())  # apps are for administrators
        site.update({"apps_access": "everyone"})
        self.assertEqual(core.allowed_owners({self.user.id}), {self.user.id})
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertFalse(load_snapshots()[0]["owner_ok"])
        User.objects.filter(pk=self.user.pk).update(is_active=True)
        site.update({"apps_access": "off"})
        self.assertFalse(load_snapshots()[0]["owner_ok"])

    def test_no_free_port_fails_the_start(self):
        from . import supervisor

        rt = supervisor.Runtime(app=supervisor.snapshot(self.app))
        with mock.patch.object(supervisor, "free_port", side_effect=supervisor.NoFreePort("No free port for the app.")):
            inst, err = asyncio.run(supervisor.Supervisor().launch(rt, 1, core.Plan("python", start="true"), Path(self.root)))
        self.assertIsNone(inst)
        self.assertIn("No free port", err)

    def test_an_error_of_kerns_ends_the_deployment_as_failed(self):
        from . import supervisor

        dep = Deployment.objects.create(app=self.app, number=1)
        rt = supervisor.Runtime(app=supervisor.snapshot(self.app))
        sup = supervisor.Supervisor()
        with mock.patch.object(deploy, "build", return_value=(core.Plan("python", start="true"), Path(self.root))), \
                mock.patch.object(sup, "launch", side_effect=RuntimeError("boom")):
            asyncio.run(sup.run_deployment(rt, dep.pk))
        dep.refresh_from_db()
        self.assertEqual(dep.status, "failed")
        self.assertIn("Kern hit an error: boom", dep.error)
        self.assertIsNotNone(dep.finished)
        self.assertEqual(rt.app["state"], "failed")


class ApiHardeningTests(AppsRoot, TestCase):
    def setUp(self):
        super().setUp()
        self.c = authed()
        r = self.c.post("/api/apps", {"kind": "template", "template": "static", "name": "S", "slug": "s"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.app = App.objects.get(slug="s")

    def test_renaming_a_running_app_restarts_it(self):
        with mock.patch.object(api, "worker_post") as post:
            r = self.c.patch("/api/apps/s", {"slug": "s2"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        post.assert_called_once_with(f"/restart/{self.app.id}")
        with mock.patch.object(api, "worker_post") as post:
            self.c.patch("/api/apps/s2", {"name": "Other"}, format="json")
        post.assert_not_called()

    def test_a_path_taken_meanwhile_is_a_conflict_not_a_crash(self):
        from django.db import IntegrityError

        with mock.patch.object(App, "save", side_effect=IntegrityError("UNIQUE constraint failed: kernapps_app.slug")):
            r = self.c.patch("/api/apps/s", {"slug": "s3"}, format="json")
        self.assertEqual(r.status_code, 409, r.content)

    def test_subdir_cannot_climb_out_on_create(self):
        r = self.c.post("/api/apps", {"kind": "repo", "repo": self.app.repo, "name": "R", "slug": "r", "subdir": "a/../../b"},
                        format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(App.objects.filter(slug="r").exists())

    def test_data_download_skips_links_and_never_reads_through_them(self):
        d = core.data_dir(self.app.id)
        (d / "sub").mkdir(parents=True)
        (d / "a.txt").write_text("hello")
        (d / "sub" / "b.txt").write_text("world")
        outside = Path(tempfile.mkdtemp(prefix="kern-outside-"))
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "kern.sqlite3").write_text("KERN-SECRET")
        os.symlink(outside / "kern.sqlite3", d / "secret.db")
        os.symlink(outside, d / "kern")
        os.mkfifo(d / "pipe")
        info = self.c.get("/api/apps/s/data").json()
        self.assertEqual(info, {"size": 10, "files": 2})
        r = self.c.get("/api/apps/s/data?download=1")
        self.assertEqual(r.status_code, 200)
        import io as _io
        import tarfile as _tar

        raw = b"".join(r.streaming_content)
        with _tar.open(fileobj=_io.BytesIO(raw)) as tar:
            self.assertEqual(sorted(tar.getnames()), ["data", "data/a.txt", "data/sub", "data/sub/b.txt"])
            self.assertEqual(tar.extractfile("data/sub/b.txt").read(), b"world")
            for m in tar.getmembers():
                if m.isfile():
                    self.assertNotIn(b"KERN-SECRET", tar.extractfile(m).read())
        # The data folder itself swapped for a link: refused.
        shutil.rmtree(d)
        os.symlink(outside, d)
        self.assertEqual(self.c.get("/api/apps/s/data?download=1").status_code, 403)

    def test_paging_with_equal_values_shows_every_row_once(self):
        d = core.data_dir(self.app.id)
        d.mkdir(parents=True)
        con = sqlite3.connect(d / "app.db")
        con.execute("CREATE TABLE t (v INTEGER, w TEXT)")
        con.executemany("INSERT INTO t VALUES (?, ?)", [(i % 2, str(i)) for i in range(25)])
        con.commit()
        con.close()
        for direction in ("asc", "desc"):
            seen = []
            for off in range(0, 25, 4):
                page = dbexplore.table_rows(self.app.id, "app.db", "t", off, 4, "v", direction)
                seen += page["keys"]
            self.assertEqual(len(seen), 25)
            self.assertEqual(len(set(seen)), 25, direction)


class BuilderSettingsTests(AppsRoot, TestCase):
    def setUp(self):
        super().setUp()
        self.user = authed() and User.objects.get(username="tester")
        self.app = App.objects.create(owner=self.user.id, slug="hens", name="Hens", secret="s", hook_secret="h",
                                      public_paths=["/api/ingest"], description="mine")
        self.chat = BuilderChat.objects.create(app=self.app, status="running")
        self.sess = builder.Session(self.app, self.chat, types.SimpleNamespace(sup=mock.Mock()))

    def call(self, **args):
        return builder._execute(self.sess, "update_settings", args)

    def test_the_builder_cannot_open_public_paths(self):
        out = json.loads(self.call(public_paths=["/api/ingest", "/api"]))
        self.assertIn("can't open public paths", out["error"])
        self.assertEqual(App.objects.get(pk=self.app.pk).public_paths, ["/api/ingest"])
        self.call(public_paths=["/api/ingest/batch"])  # narrower: allowed
        self.assertEqual(App.objects.get(pk=self.app.pk).public_paths, ["/api/ingest/batch"])
        self.call(public_paths=[])
        self.assertEqual(App.objects.get(pk=self.app.pk).public_paths, [])
        self.assertIn("never locks out", builder.SYSTEM)
        self.assertIn("X-Kern-App-Secret", builder.SYSTEM)

    def test_only_the_fields_given_are_written(self):
        App.objects.filter(pk=self.app.pk).update(description="changed by the user meanwhile", access="users")
        self.call(icon="🐔")
        a = App.objects.get(pk=self.app.pk)
        self.assertEqual((a.icon, a.description, a.access), ("🐔", "changed by the user meanwhile", "users"))


class AiBuildModelTests(AppsRoot, TestCase):
    """The model picked when an app is built with AI: saved for that app, checked before anything is made."""

    def setUp(self):
        super().setUp()
        from notes.models import Setting

        self.c = authed()
        Setting.objects.update_or_create(key="ai", defaults={"value": {"provider": "ollama", "model": "llama", "base_url": "http://x/v1"}})
        Setting.objects.update_or_create(key="ai_models", defaults={"value": {"items": [
            {"provider": "openai", "model": "gpt-5", "base_url": "https://api.openai.com/v1"}]}})

    def create(self, slug, **extra):
        return self.c.post("/api/apps", {"kind": "ai", "name": slug.title(), "slug": slug, "prompt": "A hen log", **extra},
                           format="json")

    def give_openai_key(self):
        from notes.models import Setting

        Setting.objects.update_or_create(key="ai_secret:openai", defaults={"value": {"api_key": "sk-test-12345678"}})

    def test_a_picked_model_becomes_this_apps_model(self):
        from notes import ai

        self.give_openai_key()
        r = self.create("hens", model="openai|gpt-5|https://api.openai.com/v1")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual((ai.config("hens")["provider"], ai.config("hens")["model"]), ("openai", "gpt-5"))
        self.assertFalse(ai.public_config("hens")["inherited"])
        self.assertEqual(ai.config()["provider"], "ollama")  # the workspace default is unchanged
        self.assertTrue(BuilderChat.objects.filter(app__slug="hens", status="queued").exists())

    def test_the_model_can_also_be_sent_as_its_parts(self):
        from notes import ai

        self.give_openai_key()
        r = self.create("hens", model={"provider": "openai", "model": "gpt-5", "base_url": "https://api.openai.com/v1"})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(ai.config("hens")["model"], "gpt-5")

    def test_the_default_model_is_inherited_and_nothing_is_saved(self):
        from notes import ai
        from notes.models import Setting

        r = self.create("hens", model="ollama|llama|http://x/v1")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(ai.public_config("hens")["inherited"])
        self.assertFalse(Setting.objects.filter(key="app:hens:ai").exists())

    def test_no_model_sent_keeps_the_workspace_default(self):
        from notes import ai

        r = self.create("hens")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(ai.public_config("hens")["inherited"])

    def test_a_model_without_its_key_is_refused_before_anything_is_made(self):
        with mock.patch.object(api.g, "create") as g_create:
            r = self.create("hens", model="openai|gpt-5|https://api.openai.com/v1")
        self.assertEqual(r.status_code, 409)
        self.assertIn("needs an API key", r.json()["detail"])
        self.assertFalse(App.objects.filter(slug="hens").exists())
        g_create.assert_not_called()

    def test_a_model_that_is_not_saved_is_refused(self):
        with mock.patch.object(api.g, "create") as g_create:
            r = self.create("hens", model="anthropic|claude-made-up|")
        self.assertEqual(r.status_code, 400)
        self.assertIn("saved models", r.json()["detail"])
        self.assertFalse(App.objects.filter(slug="hens").exists())
        g_create.assert_not_called()

    def test_a_ready_model_works_when_the_default_has_no_key(self):
        from notes import ai
        from notes.models import Setting

        Setting.objects.update_or_create(key="ai", defaults={"value": {"provider": "openai", "model": "gpt-5", "base_url": "https://api.openai.com/v1"}})
        Setting.objects.update_or_create(key="ai_models", defaults={"value": {"items": [
            {"provider": "ollama", "model": "llama", "base_url": "http://x/v1"}]}})
        r = self.create("hens", model="ollama|llama|http://x/v1")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(ai.config("hens")["provider"], "ollama")
        # With no model sent, the default has no key, so the app is refused as before.
        r = self.create("hens2")
        self.assertEqual(r.status_code, 409)
        self.assertFalse(App.objects.filter(slug="hens2").exists())


class TemplateSecretTests(SimpleTestCase):
    """H4: the templates refuse requests that did not come through Kern (other programs can reach the port)."""

    def start(self, cmd, cwd, env):
        port = self.free_port()
        data = tempfile.mkdtemp(prefix="kern-tpl-")
        self.addCleanup(shutil.rmtree, data, True)
        full = {"PATH": os.environ.get("PATH", ""), "PORT": str(port), "APP_DATA_DIR": data, "KERN_APP_SECRET": "sek",
                **env}
        p = subprocess.Popen(cmd, cwd=cwd, env=full, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        import time
        import urllib.request

        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1).read()
                return port, p
            except OSError:
                time.sleep(0.1)
        self.fail(f"{cmd} did not start")

    @staticmethod
    def free_port():
        import socket

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    @staticmethod
    def status(port, path, method="GET", secret=None, body=None, headers=None):
        import urllib.error
        import urllib.request

        h = {**({"X-Kern-App-Secret": secret} if secret is not None else {}), **(headers or {})}
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_python_templates(self):
        import sys

        starters_dir = Path(__file__).resolve().parent / "starters"
        port, _ = self.start([sys.executable, "app.py"], starters_dir / "tracker", {})
        self.assertEqual(self.status(port, "/healthz"), 200)
        self.assertEqual(self.status(port, "/api/entries"), 403)
        self.assertEqual(self.status(port, "/api/entries", secret="wrong"), 403)
        self.assertEqual(self.status(port, "/api/entries", secret="sëk"), 403)  # non-ASCII never crashes the check
        self.assertEqual(self.status(port, "/", method="HEAD"), 403)
        self.assertEqual(self.status(port, "/api/entries", secret="sek"), 200)

        port, _ = self.start([sys.executable, "app.py"], starters_dir / "collector", {"INGEST_TOKEN": "tok"})
        self.assertEqual(self.status(port, "/api/summary"), 403)
        self.assertEqual(self.status(port, "/api/summary", secret="sek"), 200)
        # The public path works without the secret and checks its own token.
        self.assertEqual(self.status(port, "/api/ingest", "POST", body=b'{"value": 1}',
                                     headers={"Authorization": "Bearer tok"}), 201)
        self.assertEqual(self.status(port, "/api/ingest", "POST", body=b'{"value": 1}',
                                     headers={"Authorization": "Bearer tök"}), 401)

    def test_node_template(self):
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        port, p = self.start(["node", "server.js"], Path(__file__).resolve().parent / "starters" / "node", {})
        self.assertEqual(self.status(port, "/api/messages"), 403)
        self.assertEqual(self.status(port, "/api/messages", secret="sek"), 200)
        for _ in range(3):  # bad JSON is an answer, not a crash
            self.assertEqual(self.status(port, "/api/messages", "POST", secret="sek", body=b"{nope"), 400)
        self.assertIsNone(p.poll())
        self.assertEqual(self.status(port, "/api/messages", "POST", secret="sek", body=b'{"text": "hi"}'), 201)
