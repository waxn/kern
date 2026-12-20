"""Web page snapshots: the page as it looks, saved for offline viewing.

The page's stylesheets (and their @imports) are fetched and inlined; images, CSS backgrounds and
web fonts are saved under ``MEDIA_ROOT/web-pages/<bookmark>/`` and the page is rewritten to use
them. Scripts, frames, embeds, event handlers and ``javascript:`` links are removed. The result
is meant to be served by ``web_snapshot`` with a sandboxing Content-Security-Policy, so nothing in
it can run or load from the internet even if something slipped past the rewriting.
"""
import base64
from kern import tenancy
import concurrent.futures
import hashlib
import html as htmllib
import io
import os
import re
import shutil
import threading
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests
from django.conf import settings

MARKER = "<!-- kern:snapshot 1 -->"
FOLDER = "web-pages"

MAX_HTML = 5_000_000
MAX_CSS = 2_000_000
MAX_ASSET = 10_000_000
LEAN_IMAGE_BYTES = 300_000  # a crawl's last layers: no fonts, and no image larger than this as saved
LEAN_DOWNLOAD = 3_000_000  # ...but a photo up to this is fetched: shrunk, it usually fits (see shrink_image)
DOWNLOAD_FACTOR = 4  # one capture fetches at most this many times what it may save
MAX_TOTAL = 60_000_000
MAX_ASSETS = 300
TIME_BUDGET = 40  # seconds for all stylesheets and assets
WORKERS = 8
HOST_FILES = 6  # a page's (or a crawl's) files fetched at once from one host

# Content type -> file extension. Only these are saved; the URL's own extension is never trusted.
IMAGE_TYPES = {
    "image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/gif": "gif", "image/webp": "webp",
    "image/avif": "avif", "image/bmp": "bmp", "image/x-icon": "ico", "image/vnd.microsoft.icon": "ico",
}
FONT_TYPES = {
    "font/woff2": "woff2", "font/woff": "woff", "font/ttf": "ttf", "font/otf": "otf", "font/sfnt": "ttf",
    "application/font-woff": "woff", "application/font-woff2": "woff2", "application/x-font-woff": "woff",
    "application/x-font-ttf": "ttf", "application/x-font-otf": "otf", "application/vnd.ms-fontobject": "eot",
}
FONT_EXT = re.compile(r"\.(woff2?|ttf|otf|eot)$", re.I)

# Photos are kept at reading size: a JPEG, PNG or WebP over SHRINK_SIDE px or SHRINK_BYTES is scaled to fit
# SHRINK_SIDE and saved as WebP, if that is smaller. SVG, GIF, icons and fonts are never touched; neither is
# a strip (a CSS sprite, a long infographic or screenshot) longer than SHRINK_RATIO times its width. Pictures
# a stylesheet uses keep their size (a sprite sheet's offsets are in pixels): they are only re-encoded.
SHRINK_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
SHRINK_SIDE = 1200
SHRINK_BYTES = 300_000
SHRINK_QUALITY = 80
SHRINK_RATIO = 4
SHRINK_MAX_PIXELS = 50_000_000  # larger than this (a decompression bomb, or near enough) is kept as it came
SHRINK_AT_ONCE = 4  # images decoded at once, across every snapshot and crawl: each can take a few hundred MB

DROP_WITH_CONTENT = {"script", "iframe", "frame", "frameset", "object", "embed", "applet", "portal", "noembed"}
DROP_TAG = {"base", "param"}  # dropped, children (if any) kept
UNWRAP = {"noscript"}  # scripts never run here, so show what a no-script browser would see
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
URL_ATTRS = {"href", "src", "action", "poster", "cite", "background", "xlink:href", "data"}
LAZY_SRC = ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-url")
LAZY_SRCSET = ("data-srcset", "data-lazy-srcset")
LAZY_BG = ("data-bg", "data-background", "data-background-image", "data-bg-src")  # any element's background image

CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"\s][^)]*?))\s*\)""", re.I)
CSS_IMPORT = re.compile(r"""@import\s+(?:url\(\s*)?["']?([^"')\s;]+)["']?\s*\)?\s*([^;]*);""", re.I)


class Budget:
    def __init__(self, seconds: float = TIME_BUDGET):
        self.deadline = time.monotonic() + seconds
        self.bytes = 0  # saved
        self.downloaded = 0
        self.count = 0

    def left(self) -> float:
        return self.deadline - time.monotonic()


_session = None
_session_lock = threading.Lock()


def session() -> requests.Session:
    """One connection pool for every snapshot and crawl: a site's pages and files reuse open
    connections instead of a new connection and TLS handshake each. Cookies are never kept, so
    nothing a site sets is sent back to it (or anyone) later."""
    global _session
    with _session_lock:
        if _session is None:
            from http.cookiejar import DefaultCookiePolicy

            s = requests.Session()
            s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
            adapter = requests.adapters.HTTPAdapter(pool_connections=64, pool_maxsize=16, max_retries=0)
            s.mount("http://", adapter)
            s.mount("https://", adapter)
            _session = s
        return _session


def fetch(url: str, accept: str, limit: int, budget: Budget | None = None):
    """GET url, re-checking every redirect hop against the SSRF guard. Returns (final url, type, bytes)."""
    from .views_web import USER_AGENT, check_url
    for _ in range(5):
        err = check_url(url)
        if err:
            raise ValueError(err)
        timeout = 20 if budget is None else max(1.0, min(15.0, budget.left()))
        r = session().get(url, timeout=timeout, stream=True, allow_redirects=False,
                          headers={"User-Agent": USER_AGENT, "Accept": accept})
        try:
            if r.is_redirect and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            r.raise_for_status()
            size = int(r.headers.get("content-length") or 0)
            if size > limit:
                raise ValueError("too large")
            data = r.raw.read(limit + 1, decode_content=True)
            if len(data) > limit:
                raise ValueError("too large")
            return url, (r.headers.get("content-type") or "").split(";")[0].strip().lower(), data, r.headers.get("content-type", "")
        finally:
            r.close()
    raise ValueError("Too many redirects.")


def decode_html(data: bytes, header_type: str) -> str:
    m = re.search(r"charset=([\w-]+)", header_type or "", re.I)
    enc = m.group(1) if m else None
    if not enc:
        m = re.search(rb"""<meta[^>]+charset=["']?([\w-]+)""", data[:4096], re.I)
        enc = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return data.decode(enc, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def absolute(url: str, base: str) -> str | None:
    url = (url or "").strip()
    if not url or url.startswith(("#", "data:", "about:", "mailto:", "tel:")):
        return None
    full = urljoin(base, url)
    return full if urlparse(full).scheme in ("http", "https") else None


def safe_href(url: str, base: str) -> str:
    """Absolute link for <a href> and friends; anything that is not a web/mail link is dropped."""
    url = (url or "").strip()
    if url.startswith(("#", "mailto:", "tel:")):
        return url
    full = urljoin(base, url)
    return full if urlparse(full).scheme in ("http", "https") else "#"


def srcset_candidates(srcset: str, base: str, widest: int = 1600) -> list[str]:
    """A srcset's candidates in order of preference: the largest up to `widest` px, then the smallest above."""
    cands = []
    for part in srcset.split(","):
        bits = part.strip().split()
        if not bits:
            continue
        w = 0
        if len(bits) > 1:
            d = bits[1].lower()
            try:
                w = float(d[:-1]) * (1 if d.endswith("w") else 800) if d[-1] in "wx" else 0
            except ValueError:
                w = 0
        u = absolute(bits[0], base)
        if u:
            cands.append((w, u))
    under = sorted((c for c in cands if c[0] <= widest), reverse=True)
    over = sorted(c for c in cands if c[0] > widest)
    return [u for _w, u in under + over]


def best_from_srcset(srcset: str, base: str) -> str | None:
    """One good candidate from a srcset (see srcset_candidates)."""
    cands = srcset_candidates(srcset, base)
    return cands[0] if cands else None


_shrink_slots = threading.BoundedSemaphore(SHRINK_AT_ONCE)


def shrink_image(data: bytes, ctype: str, resize: bool = True) -> tuple[bytes, str]:
    """A large photo at reading size, as WebP: (bytes, content type). Anything else, anything Pillow can't
    read, and any result that isn't smaller comes back as it was. resize=False re-encodes at the same size."""
    if ctype not in SHRINK_TYPES:
        return data, ctype
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return data, ctype
    Image.MAX_IMAGE_PIXELS = SHRINK_MAX_PIXELS
    try:
        with _shrink_slots, Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as im:
            w, h = im.size
            if w * h > SHRINK_MAX_PIXELS or getattr(im, "is_animated", False) or max(w, h) > SHRINK_RATIO * min(w, h):
                return data, ctype
            if max(w, h) <= SHRINK_SIDE and len(data) <= SHRINK_BYTES:
                return data, ctype
            if im.format == "JPEG" and resize:
                im.draft("RGB", (SHRINK_SIDE, SHRINK_SIDE))  # decoded at a fraction of its size: far faster
            icc = im.info.get("icc_profile") if im.mode in ("RGB", "RGBA") else None
            alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info  # an alpha channel, or a colour key
            out = ImageOps.exif_transpose(im)  # WebP keeps no EXIF: a camera's rotation goes into the pixels
            out = out.convert("RGBA" if alpha else "RGB")
            if resize:
                out.thumbnail((SHRINK_SIDE, SHRINK_SIDE), Image.LANCZOS)
            buf = io.BytesIO()
            out.save(buf, "WEBP", quality=SHRINK_QUALITY, **({"icc_profile": icc} if icc else {}))
    except Exception:  # truncated, corrupt, a bomb, a mode WebP can't take: the original is kept
        return data, ctype
    small = buf.getvalue()
    return (small, "image/webp") if len(small) < len(data) else (data, ctype)


class Store:
    """What the pages of one crawl share. Each asset and stylesheet is fetched once, and a file is kept
    once per content: two URLs that serve the same bytes (a logo with a cache-busting query) share one file."""

    def __init__(self):
        self.lock = threading.Lock()
        self.urls: dict[str, str] = {}  # asset url -> local url (or a data: uri)
        self.css: dict[str, str] = {}  # stylesheet url -> its text as fetched
        self.files: set[str] = set()  # file names written to the folder
        self.bytes = 0  # what those files hold
        self.failed: set[tuple[str, int]] = set()  # (url, size limit) that could not be saved: not asked again
        self.busy: dict[str, threading.Event] = {}  # being fetched right now, for another page
        self.hosts: dict[str, threading.BoundedSemaphore] = {}  # files fetched at once from one host

    def save(self, folder: str, data: bytes, ext: str) -> str:
        name = hashlib.sha1(data).hexdigest()[:20] + "." + ext
        with self.lock:
            if name not in self.files:
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(data)
                self.files.add(name)
                self.bytes += len(data)
        return name

    def claim(self, key: str) -> threading.Event | None:
        """None: fetch `key` yourself, then call ``release``. An event: another page is fetching it;
        wait on the event, then look in the store."""
        with self.lock:
            ev = self.busy.get(key)
            if ev is None:
                self.busy[key] = threading.Event()
            return ev

    def host(self, url: str) -> threading.BoundedSemaphore:
        h = (urlparse(url).hostname or "").lower()
        with self.lock:
            sem = self.hosts.get(h)
            if sem is None:
                sem = self.hosts[h] = threading.BoundedSemaphore(HOST_FILES)
            return sem

    def release(self, key: str) -> None:
        with self.lock:
            ev = self.busy.pop(key, None)
        if ev is not None:
            ev.set()


class Snapshot:
    """keep=True adds to the folder instead of starting it afresh, and stylesheets go in it as files: the
    pages of one crawl share a folder and a Store, so each asset and stylesheet is fetched and kept once.
    seconds and max_bytes bound this one capture; max_asset caps one file as saved, and max_download (at
    least max_asset) one file as fetched, so a large photo can be fetched and kept once shrink_image has
    made it small enough. lean (a crawl's last layers) skips fonts and large images. Crawled pages get less
    than a bookmark."""

    def __init__(self, archive_id, page_url: str, keep: bool = False, seconds: float = TIME_BUDGET,
                 max_bytes: int = MAX_TOTAL, max_asset: int = MAX_ASSET, lean: bool = False,
                 store: Store | None = None, widest: int = 1600, max_download: int | None = None):
        self.dir = os.path.join(str(tenancy.media_root()), FOLDER, str(archive_id))
        self.url_prefix = f"{settings.MEDIA_URL}{FOLDER}/{archive_id}/"
        self.page_url = page_url
        self.base = page_url
        self.keep = keep
        self.max_bytes = max_bytes
        self.max_asset = max_asset
        self.max_download = max(max_asset, max_download or 0)
        self.lean = lean  # no fonts, and only small images (a crawl's last layers)
        self.widest = widest  # the widest image taken from a srcset (smaller for a crawl's pages)
        self.budget = Budget(seconds)
        self.store = store or Store()
        self.assets = self.store.urls  # remote url -> local url (or data: uri); shared by a crawl's pages
        self.wanted: set[str] = set()
        self.css_assets: set[str] = set()  # wanted by a stylesheet or style attribute: kept at their own size
        self.styles: dict[str, str] = {}  # stylesheet url -> rewritten css (filled later)
        self.fallbacks: dict[str, str] = {}  # a srcset's best candidate -> the next one, fetched only if it fails

    # ------------------------------------------------------------- css
    def collect_css(self, css: str, base: str, depth: int = 0) -> list[str]:
        """Note the assets a stylesheet uses; returns its @imported stylesheet urls."""
        imports = []
        for m in CSS_IMPORT.finditer(css):
            u = absolute(m.group(1), base)
            if u and depth < 3:
                imports.append(u)
        for m in CSS_URL.finditer(css):
            u = absolute(m.group(1) or m.group(2) or m.group(3) or "", base)
            if u:
                self.wanted.add(u)
                self.css_assets.add(u)
        return imports

    def rewrite_css(self, css: str, base: str, depth: int = 0) -> str:
        def imp(m):
            u = absolute(m.group(1), base)
            media = m.group(2).strip()
            if u and u in self.styles and depth < 3:
                inner = self.rewrite_css(self.styles[u], u, depth + 1)
                return f"@media {media} {{{inner}}}" if media and media.lower() != "all" else inner
            return ""

        css = CSS_IMPORT.sub(imp, css)

        def url(m):
            raw = m.group(1) or m.group(2) or m.group(3) or ""
            if raw.strip().startswith("data:"):
                return m.group(0)
            u = absolute(raw, base)
            local = self.assets.get(u) if u else None
            return f'url("{local}")' if local else 'url("")'

        # Keep inlined CSS from closing its <style> element early.
        return CSS_URL.sub(url, css).replace("</style", "<\\/style")

    # ------------------------------------------------------------- fetching
    def fetch_styles(self, urls: list[str]):
        pending = [(u, 0) for u in dict.fromkeys(urls)]
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
            while pending and self.budget.left() > 0:
                batch, pending = pending, []
                futures = {pool.submit(self._get_css, u): (u, d) for u, d in batch if u not in self.styles}
                for f in concurrent.futures.as_completed(futures):
                    u, d = futures[f]
                    css = f.result()
                    if css is None:
                        continue
                    self.styles[u] = css
                    for imp in self.collect_css(css, u, d):
                        if imp not in self.styles:
                            pending.append((imp, d + 1))

    def fetch(self, url: str, accept: str, limit: int):
        """Where the page's stylesheets and assets come from (the web; a subclass may look elsewhere).
        At most HOST_FILES at once from one host, across all the pages of a crawl."""
        sem = self.store.host(url)
        if not sem.acquire(timeout=max(0.1, self.budget.left())):
            raise TimeoutError("busy")
        try:
            return fetch(url, accept, limit, self.budget)
        finally:
            sem.release()

    def _get_css(self, url):
        with self.store.lock:
            cached = self.store.css.get(url)
        if cached is not None:  # an earlier page of the same crawl already has it
            return cached
        busy = self.store.claim("css " + url)
        if busy is not None:  # another page of the crawl is fetching it now
            busy.wait(max(0.0, self.budget.left()))
            with self.store.lock:
                return self.store.css.get(url)
        try:
            try:
                _final, ctype, data, _h = self.fetch(url, "text/css,*/*;q=0.1", MAX_CSS)
            except Exception:
                return None
            if ctype not in ("text/css", "text/plain", ""):
                return None
            text = data.decode("utf-8", errors="replace")
            with self.store.lock:
                self.store.css[url] = text
            return text
        finally:
            self.store.release("css " + url)

    def fetch_assets(self):
        urls = list(self.wanted)[:MAX_ASSETS]
        os.makedirs(self.dir, exist_ok=True)
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
            for f in concurrent.futures.as_completed([pool.submit(self._get_asset, u) for u in urls]):
                f.result()  # _get_asset records what it saved in self.assets

    def _get_asset(self, url):
        with self.store.lock:
            done = self.assets.get(url)
        if done:  # saved already (by this page or an earlier page of the same crawl)
            return done
        limit, download = self.max_asset, self.max_download
        if self.lean:
            if FONT_EXT.search(urlparse(url).path):
                return None
            limit, download = min(limit, LEAN_IMAGE_BYTES), min(download, max(LEAN_DOWNLOAD, LEAN_IMAGE_BYTES))
        if self.budget.left() <= 0 or self.budget.bytes > self.max_bytes \
                or self.budget.downloaded > self.max_bytes * DOWNLOAD_FACTOR:
            return None
        with self.store.lock:
            if (url, limit) in self.store.failed:
                return None
        claim = f"{limit} {url}"  # a lean page's smaller limit can't stand in for a page that takes more
        busy = self.store.claim(claim)
        if busy is not None:  # another page of the crawl is fetching it now: use its copy
            busy.wait(max(0.0, self.budget.left()))
            with self.store.lock:
                return self.assets.get(url)
        refused = False
        try:
            local, refused = self._fetch_asset(url, limit, download)
        finally:
            self.store.release(claim)
        if refused:  # gone, too big or not a picture: no other page of the crawl asks again
            with self.store.lock:
                self.store.failed.add((url, limit))
        return local

    def _fetch_asset(self, url, limit, download=None) -> tuple[str | None, bool]:
        """(local url or None, whether the file itself was refused: too big, gone, not allowed; a timeout,
        a busy server or this page's budget running out is not, so another page may still get it).
        Fetched up to `download` bytes; kept only if it is at most `limit` once shrink_image is done."""
        try:
            final, ctype, data, _h = self.fetch(url, "image/*,font/*,*/*;q=0.1", max(limit, download or 0))
        except ValueError:  # too large, an address that isn't allowed, too many redirects
            return None, True
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 0
            return None, code in (400, 401, 403, 404, 410, 451)
        except Exception:
            return None, False
        self.budget.downloaded += len(data)
        if self.lean and ctype in FONT_TYPES:
            return None, False
        if ctype != "image/svg+xml":
            data, ctype = shrink_image(data, ctype, resize=url not in self.css_assets)
        if len(data) > limit:  # too large even shrunk (or not a photo that shrinks): refused for its size
            return None, True
        self.budget.bytes += len(data)
        if self.budget.bytes > self.max_bytes:
            return None, False
        if ctype == "image/svg+xml":
            # Inline: an SVG file served from Kern's own address could run scripts if opened directly.
            local = "data:image/svg+xml;base64," + base64.b64encode(data).decode("ascii")
        else:
            ext = IMAGE_TYPES.get(ctype) or FONT_TYPES.get(ctype)
            if not ext and ctype in ("application/octet-stream", "binary/octet-stream", ""):
                m = FONT_EXT.search(urlparse(final).path)
                ext = m.group(1).lower() if m else None
            if not ext:
                return None, True
            try:
                local = self.url_prefix + self.store.save(self.dir, data, ext)
            except OSError:
                return None, False
        with self.store.lock:
            self.assets[url] = local
        return local, False

    def stylesheet_tag(self, css: str, media: str | None) -> str:
        """A stylesheet as the page holds it. In a crawl (keep) it is a file in the shared folder, so the
        pages that use it store it once; self_contained puts it back inline when the page is served."""
        m = f' media="{htmllib.escape(media)}"' if media else ""
        if self.keep:
            name = self.store.save(self.dir, css.encode("utf-8", "replace"), "css")
            return f'<link rel="stylesheet" href="{self.url_prefix}{name}"{m}>'
        return f"<style{m}>{css}</style>"

    # ------------------------------------------------------------- run
    def build(self, page: str) -> str:
        if not self.keep:
            shutil.rmtree(self.dir, ignore_errors=True)
        self.base = self.page_url
        collector = _Pass(self, collect=True)
        collector.feed(page)
        collector.close()
        self.fetch_styles(collector.stylesheets)
        self.fetch_assets()
        # A srcset's best candidate that could not be saved: its next candidate is tried now.
        self.wanted = {nxt for best, nxt in self.fallbacks.items() if not self.assets.get(best)}
        self.fetch_assets()
        self.base = self.page_url  # the collecting pass moved it on a <base href>; the writing pass starts again
        writer = _Pass(self, collect=False)
        writer.feed(page)
        writer.close()
        body = "".join(writer.out)
        head = '<meta charset="utf-8"><base target="_blank">'
        if re.search(r"<head[^>]*>", body, re.I):
            body = re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + head, body, count=1, flags=re.I)
        else:
            body = head + body
        return MARKER + "\n" + body


class _Pass(HTMLParser):
    """Walks the page twice: first to find what to download, then to write the snapshot."""

    def __init__(self, snap: Snapshot, collect: bool):
        super().__init__(convert_charrefs=True)
        self.s = snap
        self.collect = collect
        self.out: list[str] = []
        self.stylesheets: list[str] = []
        self.skip = 0  # inside a dropped element
        self.skip_tag = ""
        self.in_style = False
        self.style_buf: list[str] = []

    # helpers
    def asset(self, url):
        u = absolute(url, self.s.base)
        if not u:
            return url if (url or "").strip().startswith("data:") else None
        if self.collect:
            self.s.wanted.add(u)
            return None
        return self.s.assets.get(u)

    def emit_tag(self, tag, attrs, close=False):
        parts = [tag]
        for k, v in attrs:
            if v is None:
                parts.append(k)
            else:
                parts.append(f'{k}="{htmllib.escape(v, quote=True)}"')
        self.out.append("<" + " ".join(parts) + (" />" if close else ">"))

    def clean_attrs(self, tag, attrs):
        a = {}
        order = []
        for k, v in attrs:
            k = k.lower()
            if k.startswith("on") or k in ("srcdoc", "formaction", "ping", "integrity", "nonce", "crossorigin", "http-equiv"):
                continue
            if k not in a:
                order.append(k)
            a[k] = v
        # Lazy-loading: promote the real image source.
        if tag in ("img", "source"):
            for lk in LAZY_SRC:
                if a.get(lk):
                    if "src" not in a:
                        order.append("src")
                    a["src"] = a[lk]
                    break
            for lk in LAZY_SRCSET:
                if a.get(lk):
                    if "srcset" not in a:
                        order.append("srcset")
                    a["srcset"] = a[lk]
                    break
        if a.get("srcset"):
            # The two best candidates: the second is fetched (see Snapshot.build) only if the first cannot be saved.
            cands = srcset_candidates(a["srcset"], self.s.base, self.s.widest)[:2]
            if self.collect:
                if cands:
                    self.s.wanted.add(cands[0])
                if len(cands) > 1:
                    self.s.fallbacks[cands[0]] = cands[1]
            else:
                local = next((self.s.assets[c] for c in cands if self.s.assets.get(c)), None)
                if local:
                    if tag == "img":
                        if "src" not in a:
                            order.append("src")
                        a["src"] = local
                        a.pop("srcset", None)
                        a.pop("sizes", None)
                    else:
                        a["srcset"] = local
                        a.pop("sizes", None)
        # A background image kept in a data attribute (lazy-loaders): give it to the element's style.
        for lk in LAZY_BG:
            v = a.pop(lk, None)
            if v and not (set(v) & set("\"'")) and "url(" not in (a.get("style") or ""):
                if "style" not in a:
                    order.append("style")
                a["style"] = (a.get("style") or "") + f";background-image:url('{v}')"
                break
        for k in list(a):
            v = a[k]
            if v is None:
                continue
            if k == "style":
                if self.collect:
                    self.s.collect_css(v, self.s.base)
                else:
                    a[k] = self.s.rewrite_css(v, self.s.base)
            elif (k in ("src", "poster", "background") and tag in ("img", "source", "video", "input", "image", "td", "table", "body")) \
                    or (tag == "image" and k in ("href", "xlink:href")):  # SVG <image>: its picture
                if tag == "source" and k == "src":  # <video>/<audio> media: not downloaded
                    a.pop(k)
                    continue
                if v.startswith(self.s.url_prefix):  # already the saved copy (from srcset)
                    continue
                local = self.asset(v)
                if not self.collect:
                    if local:
                        a[k] = local
                    else:
                        a.pop(k)
            elif k == "srcset":
                if not self.collect and not a[k].startswith(self.s.url_prefix):
                    a.pop(k)
            elif k in URL_ATTRS or k.endswith(":href"):
                if tag in ("video", "audio") and k == "src":
                    a.pop(k)
                    continue
                if not self.collect:
                    a[k] = safe_href(v, self.s.base)
        return [(k, a[k]) for k in order if k in a]

    # parser events
    def handle_decl(self, decl):
        if not self.collect and not self.skip:
            self.out.append(f"<!{decl}>")

    def handle_starttag(self, tag, attrs, close=False):
        if self.skip:
            if tag == self.skip_tag and not close:
                self.skip += 1
            return
        if tag in DROP_WITH_CONTENT:
            if not close and tag not in VOID:
                self.skip, self.skip_tag = 1, tag
            return
        if tag in DROP_TAG or tag in UNWRAP:
            if tag == "base":
                href = dict(attrs).get("href")
                if href:
                    self.s.base = urljoin(self.s.base, href)
            return
        if tag == "meta":
            names = {k.lower() for k, _ in attrs}
            if "http-equiv" in names or "charset" in names:
                return
        if tag == "link":
            d = {k.lower(): (v or "") for k, v in attrs}
            rel = d.get("rel", "").lower().split()
            if "stylesheet" in rel and d.get("href"):
                u = absolute(d["href"], self.s.base)
                if not u:
                    return
                if self.collect:
                    self.stylesheets.append(u)
                elif u in self.s.styles:
                    self.out.append(self.s.stylesheet_tag(self.s.rewrite_css(self.s.styles[u], u), d.get("media")))
                return
            if not ({"icon", "shortcut", "apple-touch-icon"} & set(rel)):
                return  # preload, prefetch, manifest, alternate, ...: nothing to keep offline
            local = self.asset(d.get("href"))
            if self.collect or not local:
                return
            attrs = [(k, local if k.lower() == "href" else v) for k, v in attrs]
            self.emit_tag(tag, attrs, close)
            return
        if tag == "style":
            self.in_style = True
            self.style_buf = []
        attrs = self.clean_attrs(tag, attrs)
        if not self.collect:
            self.emit_tag(tag, attrs, close)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs, close=True)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip_tag:
                self.skip -= 1
            return
        if tag in DROP_WITH_CONTENT or tag in DROP_TAG or tag in UNWRAP or tag in VOID:
            return
        if tag == "style" and self.in_style:
            self.in_style = False
            css = "".join(self.style_buf)
            if self.collect:
                for imp in self.s.collect_css(css, self.s.base):
                    self.stylesheets.append(imp)
            else:
                self.out.append(self.s.rewrite_css(css, self.s.base))
        if not self.collect:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_style:
            self.style_buf.append(data)
            return
        if not self.collect:
            self.out.append(htmllib.escape(data, quote=False))

    def handle_comment(self, data):
        pass

    def handle_pi(self, data):
        pass


def capture(archive_id, url: str) -> tuple[str, str, str]:
    """Fetch url and snapshot it. Returns (final url, content type, snapshot html)."""
    final, ctype, data, header = fetch(url, "text/html,application/xhtml+xml,*/*;q=0.5", MAX_HTML)
    page = decode_html(data, header)
    if "html" not in ctype and not page.lstrip()[:200].lower().startswith(("<!doctype html", "<html")):
        return final, ctype, ""
    return final, ctype, Snapshot(archive_id, final).build(page)


def remove(archive_id) -> None:
    shutil.rmtree(os.path.join(str(tenancy.media_root()), FOLDER, str(archive_id)), ignore_errors=True)


def is_snapshot(html: str) -> bool:
    return bool(html) and html.startswith(MARKER)


MIME_BY_EXT = {
    **{ext: t for t, ext in IMAGE_TYPES.items() if t not in ("image/jpg", "image/vnd.microsoft.icon")},
    **{"woff2": "font/woff2", "woff": "font/woff", "ttf": "font/ttf", "otf": "font/otf", "eot": "application/vnd.ms-fontobject"},
}


def self_contained(archive_id, html: str) -> str:
    """The snapshot with its saved assets inlined as data: URIs.

    The page is shown sandboxed (an opaque origin), and browsers increasingly refuse requests
    from such pages to the local network, Kern itself included. Inlining at serve time means
    the browser makes no requests at all, while the assets stay as files on disk.
    """
    prefix = f"{settings.MEDIA_URL}{FOLDER}/{archive_id}/"
    folder = os.path.join(str(tenancy.media_root()), FOLDER, str(archive_id))
    cache: dict[str, str] = {}
    asset = re.escape(prefix) + r"([0-9a-f]{20}\.[a-z0-9]{2,5})"

    def inline(m):
        name = m.group(1)
        if name not in cache:
            ext = name.rsplit(".", 1)[-1].lower()
            path = os.path.join(folder, name)
            mime = MIME_BY_EXT.get(ext)
            try:
                with open(path, "rb") as f:
                    cache[name] = f"data:{mime};base64," + base64.b64encode(f.read()).decode("ascii") if mime else ""
            except OSError:
                cache[name] = ""
        return cache[name]

    def css(m):
        # A stylesheet file of the crawl (see Snapshot.stylesheet_tag): its text, with its assets inlined.
        try:
            with open(os.path.join(folder, m.group(1)), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return ""
        return f"<style{m.group(2)}>{re.sub(asset, inline, text)}</style>"

    html = re.sub(r'<link\b[^>]*?\shref="' + re.escape(prefix) + r'([0-9a-f]{20}\.css)"([^>]*)>', css, html)
    return re.sub(asset, inline, html)
