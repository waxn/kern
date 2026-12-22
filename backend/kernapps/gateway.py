"""The gateway: serves ``/<slug>/…`` for every app (the web container sends it every path that is not
one of Kern's own files or routes), plus the worker's control port for the backend.

For a path that is no app on a single address it answers with ``X-Accel-Redirect: /_kern_spa`` (and
``X-Kern-Noapp: 1``), and the web container (nginx) serves Kern's page instead. With separate addresses
(accounts/site.py) apps are served only on the apps address; anywhere else every path is "no app". Otherwise it checks who may open the app, then serves a static app's files or proxies
to the app's process (HTTP, streaming responses, server-sent events and WebSockets).

SECURITY: the gateway never lets Kern's session reach an app: the session cookie is taken out of every
request, an app can't set it, and the identity headers it adds (``X-Kern-User``) come with the app's own
secret so the app can tell they are real. An app's response may never carry ``X-Accel-*`` headers: nginx
acts on them (an internal redirect could serve any file or route the web container can reach).
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import time
import weakref
from pathlib import Path
from urllib.parse import quote, unquote

import aiohttp
from aiohttp import web
from aiohttp.web_fileresponse import CONTENT_TYPES
from django.conf import settings

from . import core, dbexplore, safefs
from .supervisor import Runtime, Supervisor, db

log = logging.getLogger("kern.apps")

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers",
       "transfer-encoding", "upgrade", "proxy-connection"}
STRIP_IN = {"x-kern-user", "x-kern-user-id", "x-kern-app-secret", "x-forwarded-prefix", "x-kern-control", "x-kern-surface"}
# Never passed from an app to the browser. Service-Worker-Allowed would let an app's service worker take
# over every page of Kern (scope "/"); without it the browser keeps it inside /<slug>/.
STRIP_OUT = HOP | {"service-worker-allowed", "x-kern-noapp"}
# Where an open file can be opened again by its descriptor (the file itself, not its path).
FD_DIR = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
SESSION_TTL = 15
SPA = "/_kern_spa"  # nginx's internal location for Kern's own page (frontend/nginx/kern.conf.template)


class Sessions:
    """Kern session cookie → signed-in user, cached for a few seconds."""

    def __init__(self):
        self.cache: dict[str, tuple[float, dict | None]] = {}

    async def user(self, key: str | None) -> dict | None:
        if not key or len(key) > 100:
            return None
        hit = self.cache.get(key)
        if hit and time.monotonic() - hit[0] < SESSION_TTL:
            return hit[1]
        u = await db(self._lookup, key)
        if len(self.cache) > 2000:
            self.cache.clear()
        self.cache[key] = (time.monotonic(), u)
        return u

    @staticmethod
    def _lookup(key: str) -> dict | None:
        from django.contrib.auth import get_user
        from django.contrib.sessions.backends.db import SessionStore

        class Req:
            pass

        r = Req()
        r.session = SessionStore(session_key=key)
        try:
            u = get_user(r)
        except Exception:
            return None
        if not (u and u.is_authenticated and u.is_active):
            return None
        return {"id": u.id, "username": u.username, "admin": u.is_staff}


def _page(title: str, body: str, status: int, icon: str = "", actions: str = "") -> web.Response:
    """A small page in Kern's style (stopped app, sign-in needed…)."""
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>
:root{{color-scheme:dark;--bg:#0f0f11;--text:#e7e5e0;--text2:#a5a39d;--line:#26262b;--accent:#e2a85a}}
@media (prefers-color-scheme:light){{:root{{color-scheme:light;--bg:#fcfbf9;--text:#23221f;--text2:#696761;--line:#e6e3dc;--accent:#b4721f}}}}
body{{margin:0;min-height:100dvh;display:grid;place-items:center;background:var(--bg);color:var(--text);
font:15px/1.5 ui-sans-serif,system-ui,-apple-system,'Segoe UI',sans-serif;padding:24px;box-sizing:border-box}}
main{{max-width:420px;text-align:center}} .i{{font-size:40px;line-height:1;margin-bottom:14px}}
h1{{font-size:19px;font-weight:650;margin:0 0 6px}} p{{color:var(--text2);margin:0 0 18px}}
a.b{{display:inline-block;padding:7px 14px;border-radius:7px;background:var(--accent);color:#17130c;text-decoration:none;font-weight:550}}
a.g{{color:var(--text2);margin-left:12px}}
</style></head><body><main><div class="i">{html.escape(icon or '◇')}</div><h1>{html.escape(title)}</h1><p>{body}</p>{actions}</main></body></html>"""
    return web.Response(text=doc, status=status, content_type="text/html",
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


def _no_app(spa: bool = True) -> web.Response:
    """No app here. On a Kern address the web container serves Kern's page instead (X-Accel-Redirect);
    on the apps address there is no Kern page, so it stays a 404."""
    headers = {"X-Kern-Noapp": "1", "Cache-Control": "no-store"}
    if spa:
        headers["X-Accel-Redirect"] = SPA
        # nginx keeps this response's Content-Type for the page it serves instead: text/plain here made
        # browsers show Kern's page as source text (nosniff), on every address but the root.
        resp = web.Response(status=404, body=b"", content_type="text/html", charset="utf-8", headers=headers)
    else:
        resp = web.Response(status=404, text="Not an app.", headers=headers)
    resp._kern_own = True  # the one response allowed to carry X-Accel-* (see _finish)
    return resp


def _is_accel(name: str) -> bool:
    return name.lower().startswith("x-accel-")


def bad_path(rest: str) -> bool:
    """True when a segment of the path is "." or "..", as sent or once or twice percent-decoded, with "/" or
    "\\" between segments. Upstream URL handling (yarl, the app's framework) removes dot segments, so
    "/api/ingest/../summary" would pass the public-path check and reach "/api/summary"."""
    once = unquote(rest)
    for form in (rest, once, unquote(once)):
        if any(seg in (".", "..") for seg in re.split(r"[/\\]", form)):
            return True
    return False


def _close_once(holder: list):
    if holder:
        try:
            os.close(holder.pop())
        except OSError:
            pass


class _OpenFileResponse(web.FileResponse):
    """A FileResponse for a file Kern has already opened and checked (safefs): it is read through its
    descriptor, so the app can't swap the path for a link in between. Keeps ranges, ETag and 304s.
    The descriptor is closed once the response is sent, or when the response is dropped unsent."""

    def __init__(self, f: safefs.StaticFile, headers: dict):
        super().__init__(f"{FD_DIR}/{f.fd}", headers=headers)
        self._fd_holder = [f.fd]
        weakref.finalize(self, _close_once, self._fd_holder)

    async def prepare(self, request):
        if self.prepared:  # the server prepares a response once more after the handler; nothing to send again
            return await web.StreamResponse.prepare(self, request)
        try:
            return await super().prepare(request)
        finally:
            _close_once(self._fd_holder)


class Gateway:
    def __init__(self, sup: Supervisor):
        self.sup = sup
        self.sessions = Sessions()
        self.client: aiohttp.ClientSession | None = None
        self.cookie_name = settings.SESSION_COOKIE_NAME

    async def start(self):
        self.client = aiohttp.ClientSession(
            auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None),
            connector=aiohttp.TCPConnector(limit=0, force_close=False))

    async def close(self):
        if self.client:
            await self.client.close()

    def app(self) -> web.Application:
        a = web.Application(client_max_size=1024 ** 3)
        a.router.add_route("POST", r"/_apps/hook/{id:\d+}/{secret}", self.hook)
        a.router.add_route("*", "/{tail:.*}", self.handle)
        a.on_response_prepare.append(self._finish)
        return a

    @staticmethod
    async def _finish(request: web.Request, resp: web.StreamResponse) -> None:
        """Last look at every response: no X-Accel-* unless it is the gateway's own "no app" answer, and
        on the apps address only Kern's notes and home addresses may show an app in a frame."""
        if not getattr(resp, "_kern_own", False):
            for k in [k for k in resp.headers if _is_accel(k)]:
                del resp.headers[k]
        frame = request.get("kern_frame_ancestors")
        if frame:
            resp.headers.add("Content-Security-Policy", f"frame-ancestors {frame}")

    # --------------------------------------------------------------------- hook

    async def hook(self, request: web.Request) -> web.Response:
        """Deploy hook (Settings → Source): POST from GitHub, Gitea, CI… queues a deployment."""
        from django.utils.crypto import constant_time_compare

        from . import deploy
        from .models import App

        app_id = int(request.match_info["id"])
        rt = self.sup.apps.get(app_id)
        if rt is None or not rt.app.get("owner_ok", True) or not constant_time_compare(request.match_info["secret"], rt.app["hook_secret"]):
            return web.json_response({"error": "Unknown hook."}, status=404)

        def go():
            a = App.objects.filter(pk=app_id).first()
            return deploy.queue(a, "hook", "deploy hook").number if a else None

        n = await db(go)
        self.sup.wake.set()
        return web.json_response({"queued": n}, status=202)

    # ------------------------------------------------------------------- routing

    async def addresses(self) -> dict:
        from accounts import site

        return await db(site.addresses)

    async def handle(self, request: web.Request) -> web.StreamResponse:
        path = request.raw_path.split("?", 1)[0]
        addrs = await self.addresses()
        on_apps = request.headers.get("X-Kern-Surface") == "apps"
        if addrs and not on_apps:
            return _no_app()  # separate addresses: apps only on the apps address
        spa = not on_apps  # the apps port has no Kern page to fall back to, with or without separate addresses
        if on_apps and path in ("/", "/health"):
            # The apps address's own root (no app is at "/"; "health" can't be a slug, core.RESERVED). A 200
            # here is what reverse proxies and tunnels check (Pangolin, Traefik, uptime monitors): a 404
            # marked the whole address unhealthy, and they stopped sending it any traffic. Answered by
            # this service, not nginx, so the check still fails while the apps service is down.
            if path == "/health":
                return web.Response(text="ok", headers={"Cache-Control": "no-store"})
            return _page("Apps", "Each app here has a path of its own, like <code>/my-app/</code>. "
                         "Open one from Kern's Apps page.", 200, "◇")
        if addrs:
            request["kern_frame_ancestors"] = " ".join(["'self'", *(addrs[k] for k in ("notes", "home") if addrs.get(k))])
        m = re.match(r"^/([a-z0-9][a-z0-9-]{0,39})(/.*)?$", path)
        if not m:
            return _no_app(spa)
        slug, rest = m.group(1), m.group(2)
        rt = self.sup.find(slug)
        if rt is None:
            return _no_app(spa)
        a = rt.app
        if rest is None:  # "/slug" → "/slug/" so relative links work
            qs = request.query_string
            raise web.HTTPPermanentRedirect(f"/{slug}/" + (f"?{qs}" if qs else ""))
        if bad_path(rest):
            return web.Response(status=400, text="Bad path.")
        if not a.get("owner_ok", True):
            # The owner was deactivated or may no longer run apps (the supervisor stops it at its next look).
            return _page(f"{a['name']} is not available", "This app is turned off on this server.", 503, a["icon"])

        user = await self.sessions.user(request.cookies.get(self.cookie_name))
        if not self.allowed(a, user, rest):
            return self.refuse(request, a, user, addrs)

        inst = rt.current
        if inst is None or not inst.alive():
            return self.unavailable(rt, user, addrs)
        if inst.static_root is not None:
            return await self.static(request, inst.app_id, inst.static_root, rest)
        upstream_path = rest if a["strip_prefix"] else path
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await self.websocket(request, a, inst.port, upstream_path, user)
        return await self.proxy(request, a, inst.port, upstream_path, user)

    @staticmethod
    def allowed(a: dict, user: dict | None, rest: str) -> bool:
        if a["access"] == "public" or core.under_paths(rest, a["public_paths"]):
            return True
        if user is None:
            return False
        return a["access"] == "users" or user["id"] == a["owner"]

    def refuse(self, request: web.Request, a: dict, user: dict | None, addrs: dict | None = None) -> web.Response:
        wants_html = "text/html" in request.headers.get("Accept", "") and request.method in ("GET", "HEAD")
        if user is None:
            if wants_html:
                nxt = quote(request.raw_path, safe="/?=&")
                if addrs:  # sign in on the home address, which hands this address a session (accounts/handoff.py)
                    raise web.HTTPFound(f"/api/auth/start?next={quote(request.raw_path, safe='')}")
                raise web.HTTPFound(f"/login?next={nxt}")
            return web.json_response({"error": "Sign in to Kern to use this app."}, status=401)
        if wants_html:
            home = html.escape(addrs["home"] if addrs else "", quote=True) + "/"
            return _page("This app is private", f"{html.escape(a['name'])} belongs to someone else.", 403, a["icon"],
                         f'<a class="b" href="{home}">Back to Kern</a>')
        return web.json_response({"error": "This app is private."}, status=403)

    def unavailable(self, rt: Runtime, user: dict | None, addrs: dict | None = None) -> web.Response:
        a = rt.app
        owner = user is not None and user["id"] == a["owner"]
        state = a.get("state", "")
        if rt.deploying is not None or state in ("building", "starting"):
            title, body = f"{a['name']} is starting", "It will be ready in a moment. This page reloads by itself."
            resp = _page(title, html.escape(body), 503, a["icon"],
                         f'<script>setTimeout(()=>location.reload(),2500)</script>')
            resp.headers["Retry-After"] = "3"
            return resp
        if state == "crashed":
            title, body = f"{a['name']} has stopped working", "It crashed. " + ("Check its log in Kern." if owner else "Try again later.")
        elif state in ("failed", "new") and a.get("live") is None:
            title, body = f"{a['name']} isn't deployed yet", "There's no working version of it yet." if not owner else "Its first deployment hasn't succeeded."
        else:
            title, body = f"{a['name']} is stopped", "Its owner has turned it off." if not owner else "You turned it off. Start it in Kern."
        notes = html.escape(addrs["notes"], quote=True) if addrs else ""
        actions = f'<a class="b" href="{notes}/apps/{a["slug"]}">Open in Kern</a>' if owner else ""
        return _page(title, html.escape(body), 503, a["icon"], actions)

    # -------------------------------------------------------------------- static

    async def static(self, request: web.Request, app_id: int, root: Path, rest: str) -> web.StreamResponse:
        if request.method not in ("GET", "HEAD"):
            return web.Response(status=405, text="Static app: only GET.")
        f = await asyncio.to_thread(safefs.open_static, app_id, root, unquote(rest))
        if f is None:
            return web.Response(status=404, text="Not found.")
        suffix = os.path.splitext(f.name)[1]
        headers = {"Cache-Control": "no-cache" if suffix in (".html", ".htm", "") else "public, max-age=300",
                   "Content-Type": CONTENT_TYPES.guess_type(f.name)[0] or "application/octet-stream"}
        return _OpenFileResponse(f, headers)

    # --------------------------------------------------------------------- proxy

    def upstream_headers(self, request: web.Request, a: dict, user: dict | None) -> dict:
        h = {}
        for k, v in request.headers.items():
            lk = k.lower()
            if lk in HOP or lk in STRIP_IN or lk == "host" or lk.startswith("sec-websocket"):
                continue
            if lk == "cookie":
                kept = [c for c in v.split(";") if c.strip() and c.split("=", 1)[0].strip() not in (self.cookie_name, "csrftoken")]
                if not kept:
                    continue
                v = ";".join(kept).strip()
            h[k] = v
        peer = request.remote or ""
        fwd = request.headers.get("X-Forwarded-For")
        h["X-Forwarded-For"] = f"{fwd}, {peer}" if fwd else peer
        h["X-Forwarded-Proto"] = request.headers.get("X-Forwarded-Proto", request.scheme)
        h["X-Forwarded-Host"] = request.headers.get("X-Forwarded-Host", request.host)
        h["X-Forwarded-Prefix"] = f"/{a['slug']}"
        h["Host"] = request.host
        h["X-Kern-App-Secret"] = a["secret"]
        if user:
            h["X-Kern-User"] = user["username"]
            h["X-Kern-User-Id"] = str(user["id"])
        return h

    def rewrite_location(self, loc: str, a: dict, port: int) -> str:
        prefix = f"/{a['slug']}"
        for origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            if loc.startswith(origin):
                loc = loc[len(origin):] or "/"
                break
        if a["strip_prefix"] and loc.startswith("/") and not loc.startswith("//") and not (loc == prefix or loc.startswith(prefix + "/")):
            loc = prefix + loc
        return loc

    def rewrite_cookie(self, c: str, a: dict) -> str | None:
        name = c.split("=", 1)[0].strip()
        if name == self.cookie_name:
            return None  # an app may never set Kern's session
        if not a["strip_prefix"]:
            return c
        prefix = f"/{a['slug']}"

        def fix(m):
            p = m.group(2).strip()
            if p.startswith("/") and not (p == prefix or p.startswith(prefix + "/")):
                p = prefix + (p if p != "/" else "/")
            return f"{m.group(1)}{p}"

        if re.search(r";\s*path=", c, re.I):
            return re.sub(r"(;\s*path=)([^;]*)", fix, c, flags=re.I)
        return c + f"; Path={prefix}/"

    def response_headers(self, up_headers, a: dict, port: int) -> list[tuple[str, str]]:
        """The app's response headers as they go to the browser."""
        out = []
        for k, v in up_headers.items():
            lk = k.lower()
            if lk in STRIP_OUT or _is_accel(lk):
                continue
            if lk == "location":
                v = self.rewrite_location(v, a, port)
            elif lk == "set-cookie":
                v = self.rewrite_cookie(v, a)
                if v is None:
                    continue
            out.append((k, v))
        return out

    async def proxy(self, request: web.Request, a: dict, port: int, upath: str, user: dict | None) -> web.StreamResponse:
        qs = request.query_string
        url = f"http://127.0.0.1:{port}{upath}" + (f"?{qs}" if qs else "")
        headers = self.upstream_headers(request, a, user)
        data = request.content if request.body_exists else None
        try:
            up = await self.client.request(request.method, url, headers=headers, data=data, allow_redirects=False,
                                           skip_auto_headers=("Accept-Encoding", "User-Agent", "Content-Type"))
        except (aiohttp.ClientError, OSError) as e:
            log.info("app %s unreachable: %s", a["slug"], e)
            return _page(f"{a['name']} didn't answer", "The app is running but did not answer. Try again in a moment.",
                         502, a["icon"])
        try:
            resp = web.StreamResponse(status=up.status, reason=up.reason)
            for k, v in self.response_headers(up.headers, a, port):
                resp.headers.add(k, v)
            if "content-length" not in {k.lower() for k in up.headers}:
                resp.enable_chunked_encoding()
            await resp.prepare(request)
            if request.method != "HEAD":
                async for chunk in up.content.iter_any():
                    await resp.write(chunk)
            await resp.write_eof()
            return resp
        except (ConnectionResetError, aiohttp.ClientConnectionError, asyncio.CancelledError):
            raise
        finally:
            up.release()

    async def websocket(self, request: web.Request, a: dict, port: int, upath: str, user: dict | None):
        qs = request.query_string
        url = f"ws://127.0.0.1:{port}{upath}" + (f"?{qs}" if qs else "")
        protocols = [p.strip() for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()]
        headers = self.upstream_headers(request, a, user)
        headers.pop("Origin", None)
        try:
            upstream = await self.client.ws_connect(url, headers=headers, protocols=protocols, autoping=False,
                                                    max_msg_size=0)
        except (aiohttp.ClientError, OSError):
            return web.Response(status=502, text="The app did not accept the WebSocket.")
        server = web.WebSocketResponse(protocols=[upstream.protocol] if upstream.protocol else (), autoping=False,
                                       max_msg_size=0)
        await server.prepare(request)

        async def pump(src, dst):
            async for msg in src:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    await dst.send_str(msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    await dst.send_bytes(msg.data)
                elif msg.type == aiohttp.WSMsgType.PING:
                    await dst.ping(msg.data)
                elif msg.type == aiohttp.WSMsgType.PONG:
                    await dst.pong(msg.data)
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED,
                                  aiohttp.WSMsgType.ERROR):
                    break
            await dst.close()

        try:
            await asyncio.gather(pump(server, upstream), pump(upstream, server), return_exceptions=True)
        finally:
            await upstream.close()
            await server.close()
        return server


# ----------------------------------------------------------------------- control


class Control:
    """The backend's line to the worker: status numbers, kicks and restarts. Needs the control token."""

    def __init__(self, sup: Supervisor):
        self.sup = sup
        self.token = core.control_token()

    def app(self) -> web.Application:
        a = web.Application(middlewares=[self.auth], client_max_size=16 * 1024 * 1024)
        a.router.add_get("/status", self.status)
        a.router.add_get(r"/processes/{id:\d+}", self.processes)
        a.router.add_post(r"/db/{id:\d+}", self.db_write)
        a.router.add_post("/kick", self.kick)
        a.router.add_post(r"/restart/{id:\d+}", self.restart)
        a.router.add_post(r"/request/{id:\d+}", self.request)
        return a

    @web.middleware
    async def auth(self, request, handler):
        from django.utils.crypto import constant_time_compare

        if not constant_time_compare(request.headers.get("X-Kern-Control", ""), self.token):
            return web.json_response({"error": "forbidden"}, status=403)
        return await handler(request)

    async def status(self, request):
        return web.json_response(self.sup.status())

    async def processes(self, request):
        """What runs for one app (its process group and children): pid, parent, command line, cpu, memory, age."""
        procs = await asyncio.to_thread(self.sup.processes, int(request.match_info["id"]))
        return web.json_response({"processes": procs})

    async def db_write(self, request):
        """Change a row of one of the app's databases, as the app's user (only this service can become it)."""
        body = await request.json()
        change = {k: body.get(k) for k in ("op", "table", "key", "values", "expect")}
        try:
            await asyncio.to_thread(dbexplore.write, int(request.match_info["id"]), str(body.get("file") or ""), change)
        except dbexplore.DbError as e:
            return web.json_response({"error": str(e), "status": e.status})
        return web.json_response({"ok": True})

    async def kick(self, request):
        self.sup.wake.set()
        return web.json_response({"ok": True})

    async def restart(self, request):
        await self.sup.restart(int(request.match_info["id"]))
        return web.json_response({"ok": True})

    async def request(self, request):
        """Make an HTTP request to the app as its owner would (the AI builder's test tool)."""
        rt = self.sup.apps.get(int(request.match_info["id"]))
        body = await request.json()
        out = await call_app(self.sup, rt, body.get("method", "GET"), body.get("path", "/"), body.get("body"),
                             body.get("headers") or {})
        return web.json_response(out)


async def call_app(sup: Supervisor, rt: Runtime | None, method: str, path: str, body=None, headers=None) -> dict:
    if rt is None:
        return {"error": "No such app."}
    inst = rt.current
    if inst is None or not inst.alive():
        return {"error": f"The app is not running (state: {rt.app.get('state')}). {rt.app.get('detail', '')}".strip()}
    path = "/" + str(path or "").lstrip("/")
    if inst.static_root is not None:
        # The same checked opener as the gateway: never outside the static folder, never through a link.
        f = await asyncio.to_thread(safefs.open_static, inst.app_id, inst.static_root, unquote(path.split("?")[0]))
        if f is None:
            return {"status": 404, "body": "Not found."}
        try:
            data = os.read(f.fd, 6000 * 4)
        finally:
            os.close(f.fd)
        return {"status": 200, "body": data.decode("utf-8", errors="replace")[:6000]}
    data = body if isinstance(body, (str, bytes)) or body is None else json.dumps(body)
    h = {str(k): str(v) for k, v in (headers or {}).items()}
    if isinstance(body, (dict, list)):
        h.setdefault("Content-Type", "application/json")
    h["X-Kern-App-Secret"] = rt.app["secret"]
    h["X-Forwarded-Prefix"] = f"/{rt.app['slug']}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            async with s.request(method.upper(), f"http://127.0.0.1:{inst.port}{path}", data=data, headers=h,
                                 allow_redirects=False) as r:
                text = await r.text(errors="replace")
                return {"status": r.status, "content_type": r.headers.get("Content-Type", ""),
                        "location": r.headers.get("Location", ""), "body": text[:6000],
                        "truncated": len(text) > 6000}
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
        return {"error": f"Request failed: {e}"}
