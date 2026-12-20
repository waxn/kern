"""Archiving a bookmark's linked pages too, a few layers deep, like a small web-archive crawl.

Bookmark a blog's home page with depth 2 and Kern saves the home page, each post it links to
(layer 1), and the pages those posts link to (layer 2). Each saved page is a full snapshot
(see snapshot.py) stored as a ``WebPage``; links between saved pages are rewritten when served,
so clicking through the archive stays inside Kern.

Several pages are saved at once (PAGE_WORKERS), a few per site at a time and spaced a little apart,
over one shared connection pool; every file they share (stylesheets, logos, fonts) is fetched and
stored once. Crawled pages take images no wider than CRAWL_IMAGE_WIDTH from a srcset, and their html
is kept compressed.

Limits are generous and only there so a crawl can't fill the disk: MAX_DEPTH layers, MAX_PAGES pages,
MAX_CRAWL_BYTES, and always MIN_FREE_BYTES left free (KERN_CRAWL_MAX_PAGES and KERN_CRAWL_MAX_BYTES
change the first two). Before the last layer only links on the bookmark's own site are followed. On
the last layer pages on other sites are saved too, but their links are not followed.
"""
import collections
import concurrent.futures
import contextvars
import hashlib
import html as htmllib
import os
import re
import shutil
import threading
import time
import zlib
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from django.db import close_old_connections
from django.utils import timezone

from kern import tenancy

from . import snapshot
from .models_web import WebArchive, WebPage

def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name) or default))
    except ValueError:
        return default


MAX_DEPTH = 3
DEFAULT_DEPTH = 2
MAX_PAGES = _env_int("KERN_CRAWL_MAX_PAGES", 5000)
# Links taken from each page, by the layer they lead to: the bookmark's own links are most of the point.
LINKS_PER_PAGE = {1: 1000, 2: 200, 3: 60}
PAGE_SECONDS = 30  # for a crawled page's stylesheets and assets (a bookmark gets snapshot.TIME_BUDGET)
PAGE_BYTES = 10_000_000  # new files one page may add (a bookmark gets snapshot.MAX_TOTAL)
MAX_CRAWL_ASSET = 2_000_000  # one image, font or stylesheet of a linked page as saved (a bookmark gets snapshot.MAX_ASSET)
MAX_CRAWL_DOWNLOAD = 15_000_000  # one file as fetched: a camera-sized photo, saved once it is shrunk under MAX_CRAWL_ASSET
MAX_CRAWL_BYTES = _env_int("KERN_CRAWL_MAX_BYTES", 5_000_000_000)  # files plus compressed html; stops before going over
MIN_FREE_BYTES = 1_000_000_000  # never fill the disk: the crawl stops while this much is still free
CRAWL_IMAGE_WIDTH = 1100  # the widest image a crawled page takes from a srcset (a bookmark: 1600)
DUPLICATE_MIN_TEXT = 300  # pages with at least this much text, identical html, are saved once
PAGE_WORKERS = 8  # pages saved at once
PER_HOST = 3  # of them on one site at a time
HOST_DELAY = 0.2  # seconds between page requests to one site
STALE = 30 * 60  # a run that has not reported for this long died with its process

SKIP_EXT = re.compile(
    r"\.(jpe?g|png|gif|webp|avif|svg|ico|bmp|tiff?|pdf|zip|gz|tgz|bz2|xz|7z|rar|tar|dmg|exe|msi|apk|deb|rpm|"
    r"mp3|m4a|wav|ogg|flac|mp4|m4v|mov|avi|mkv|webm|css|js|json|xml|rss|atom|txt|csv|woff2?|ttf|otf|eot)$", re.I)
SKIP_PATH = re.compile(
    r"/(wp-admin|wp-login\.php|wp-json|login|log-in|signin|sign-in|signup|sign-up|register|logout|cart|checkout|"
    r"account|my-account|subscribe|unsubscribe|feed|rss|share|sharer|intent|cdn-cgi)(/|$)", re.I)
# Pages that only list other pages: followed last, once the posts themselves are in.
LISTING_PATH = re.compile(r"/(tag|tags|category|categories|author|authors|page|archive|archives|search|topics?)(/|$)", re.I)
SKIP_HOSTS = ("facebook.com", "twitter.com", "x.com", "linkedin.com", "pinterest.com", "reddit.com", "t.me",
              "wa.me", "whatsapp.com", "news.ycombinator.com", "plus.google.com", "tumblr.com", "vk.com",
              "accounts.google.com", "bsky.app", "threads.net", "instagram.com", "tiktok.com")
TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|mc_cid$|mc_eid$|ref$|ref_src$|share$|replytocom$)", re.I)

A_TAG = re.compile(r"<a(?:rea)?\b[^>]*>", re.I)  # links, and image-map areas (they navigate too)
HREF = re.compile(r"""\shref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
TARGET = re.compile(r"""\starget\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
CONTENT = re.compile(r"<(article|main)\b.*?</\1\s*>", re.I | re.S)


def key(archive_id) -> str:
    """The asset folder (and serve key) shared by all of a bookmark's crawled pages."""
    return f"c{archive_id}"


def site(host: str) -> str:
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def normalize(url: str) -> str:
    """One spelling per page: no fragment, no tracking parameters, lower-case host, no default port."""
    p = urlparse(url.strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        return ""
    host = p.hostname.lower()
    if p.port and not ((p.scheme == "http" and p.port == 80) or (p.scheme == "https" and p.port == 443)):
        host += f":{p.port}"
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)])
    return urlunparse((p.scheme, host, p.path or "/", "", query, ""))


def _hrefs(html: str, base: str) -> list[str]:
    out = []
    for tag in A_TAG.findall(html):
        m = HREF.search(tag)
        if not m:
            continue
        raw = htmllib.unescape(m.group(1) or m.group(2) or m.group(3) or "")
        if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        u = normalize(urljoin(base, raw))
        if u:
            out.append(u)
    return out


def worth_following(url: str) -> bool:
    p = urlparse(url)
    host = site(p.hostname or "")
    if any(host == h or host.endswith("." + h) for h in SKIP_HOSTS):
        return False
    return not SKIP_EXT.search(p.path) and not SKIP_PATH.search(p.path)


def links(html: str, base: str, own_site: str, same_site_only: bool, limit: int, left_out: list | None = None) -> list[str]:
    """The links on a page worth saving, best first: those in its article or main content before the
    rest (menus, footers), posts before tag and category listings, the page's own address left out."""
    content = " ".join(m.group(0) for m in CONTENT.finditer(html))
    ordered = _hrefs(content, base) + _hrefs(html, base) if content else _hrefs(html, base)
    me = normalize(base)
    seen, picked = set(), []
    for u in ordered:
        if u in seen or u == me:
            continue
        seen.add(u)
        if not worth_following(u):
            continue
        if same_site_only and site(urlparse(u).hostname or "") != own_site:
            continue
        picked.append(u)
    picked.sort(key=lambda u: bool(LISTING_PATH.search(urlparse(u).path)))  # stable: keeps page order otherwise
    if left_out is not None:
        left_out.extend(picked[limit:])
    return picked[:limit]


class _Pacer:
    """Keeps page requests to one site apart, so a crawl does not hammer it (safe across threads)."""

    def __init__(self):
        self.next: dict[str, float] = {}
        self.lock = threading.Lock()

    def wait(self, url: str):
        host = site(urlparse(url).hostname or "")
        with self.lock:  # each request takes the next free slot of its site
            now = time.monotonic()
            at = max(now, self.next.get(host, 0.0))
            self.next[host] = at + HOST_DELAY
        if at > now:
            time.sleep(at - now)


def _report(a: WebArchive, **progress):
    progress["at"] = time.time()
    WebArchive.objects.filter(id=a.id).update(crawl_progress=progress)


def is_running(a: WebArchive) -> bool:
    return a.crawl_status in ("running", "stopping") and time.time() - float((a.crawl_progress or {}).get("at") or 0) < STALE


def stop(a: WebArchive) -> None:
    """Ask a running crawl to stop: it keeps what it saved."""
    WebArchive.objects.filter(id=a.id, crawl_status="running").update(crawl_status="stopping")


def _stop_asked(a: WebArchive) -> bool:
    return WebArchive.objects.filter(id=a.id, crawl_status="stopping").exists()


def page_html(p: WebPage) -> str:
    """A saved page's html (kept compressed; older crawls kept it as text)."""
    if p.html_z:
        return zlib.decompress(bytes(p.html_z)).decode("utf-8", "replace")
    return p.html


def clear(a: WebArchive) -> None:
    """Remove the bookmark's crawled pages and their files."""
    a.pages.all().delete()
    snapshot.remove(key(a.id))


def run(archive_id: int, depth: int) -> None:
    """Crawl in the background (tenancy.spawn): replaces any earlier crawl of this bookmark."""
    close_old_connections()
    try:
        a = WebArchive.objects.get(id=archive_id)
    except WebArchive.DoesNotExist:
        return
    try:
        crawl(a, depth)
        a.crawl_status = "done"
    except Exception as e:  # keep what was saved; say what stopped it
        a.crawl_status = "error"
        a.crawl_progress = {**(a.crawl_progress or {}), "error": f"{e}"[:300]}
    WebArchive.objects.filter(id=a.id).update(crawl_status=a.crawl_status, crawl_progress=a.crawl_progress,
                                              updated_at=timezone.now())
    close_old_connections()


def _fetch_page(url: str, pacer: _Pacer, a_id, store: snapshot.Store, layer: int):
    """One page, fetched and snapshotted (on a worker thread: no database here). Returns
    ("error", message, final) | ("skip", None, final) | ("page", (html, title, text, digest), final)."""
    from .monitor import page_text
    from .views_web import meta_content, page_title

    pacer.wait(url)
    try:
        final, ctype, data, header = snapshot.fetch(url, "text/html,application/xhtml+xml,*/*;q=0.5", snapshot.MAX_HTML)
    except Exception as e:
        return "error", str(e), ""
    page = snapshot.decode_html(data, header)
    if "html" not in ctype and not page.lstrip()[:200].lower().startswith(("<!doctype html", "<html")):
        return "skip", None, final  # not a page (a file behind an ordinary-looking link): nothing to save
    # The last layers keep stylesheets and small images only (see snapshot.LEAN_IMAGE_BYTES): a photo is
    # fetched up to snapshot.LEAN_DOWNLOAD and kept if it shrinks under that.
    snap = snapshot.Snapshot(key(a_id), final, keep=True, seconds=PAGE_SECONDS, max_bytes=PAGE_BYTES,
                             max_asset=MAX_CRAWL_ASSET, lean=layer >= 2, store=store, widest=CRAWL_IMAGE_WIDTH,
                             max_download=MAX_CRAWL_DOWNLOAD)
    try:
        html = snap.build(page)
    except Exception as e:
        return "error", str(e), final
    text = page_text(html)[:200_000]
    # The same page under another address is kept once. (Only pages with real text: empty JavaScript
    # shells are all alike, and each of them is worth its own row.) Snapshot html has absolute links,
    # so identical html means identical content.
    digest = hashlib.sha256(html.encode("utf-8", "replace")).hexdigest() if len(text) >= DUPLICATE_MIN_TEXT else ""
    title = (meta_content(page, "og:title", "twitter:title") or page_title(page))[:500]
    return "page", (html, title, text, digest), final


def _free(a: WebArchive) -> int:
    try:
        return shutil.disk_usage(str(tenancy.media_root())).free
    except OSError:
        return MIN_FREE_BYTES * 2


def crawl(a: WebArchive, depth: int) -> None:
    depth = max(0, min(MAX_DEPTH, int(depth)))
    clear(a)
    if depth == 0 or not a.html_content:
        a.crawl_progress = {"done": 0, "failed": 0}
        return
    root_url = a.url
    own = site(urlparse(root_url).hostname or "")
    seen = {normalize(root_url)}
    pacer = _Pacer()
    store = snapshot.Store()  # the pages share their stylesheets, images and fonts: each is fetched and kept once
    html_bytes = 0  # the pages' html as stored (compressed), in the database
    saved_digests: set[str] = set()
    done = failed = duplicates = 0
    left_out: list[str] = []  # links over a page's limit
    stopped = ""
    # (url, parent page or None for the bookmark, layer)
    frontier: collections.deque[tuple[str, WebPage | None, int]] = collections.deque(
        (u, None, 1) for u in links(a.html_content, root_url, own, depth > 1, LINKS_PER_PAGE[1], left_out))
    seen.update(u for u, _p, _d in frontier)
    running: dict[concurrent.futures.Future, tuple[str, WebPage | None, int]] = {}
    order: dict[concurrent.futures.Future, int] = {}  # pages are saved in the order they were found...
    finished_early: dict[int, tuple] = {}  # ...so one that finishes first waits for those before it
    started = written = 0
    per_host: collections.Counter[str] = collections.Counter()
    last_report = checked = 0.0

    def start_next(pool) -> bool:
        """Start the first queued page whose site has room; False when none can start now."""
        nonlocal started
        for i, item in enumerate(frontier):
            host = site(urlparse(item[0]).hostname or "")
            if per_host[host] < PER_HOST:
                del frontier[i]
                per_host[host] += 1
                ctx = contextvars.copy_context()  # the worker acts for the same user (tenancy)
                f = pool.submit(ctx.run, _fetch_page, item[0], pacer, a.id, store, item[2])
                running[f], order[f] = item, started
                started += 1
                return True
        return False

    with concurrent.futures.ThreadPoolExecutor(PAGE_WORKERS) as pool:
        while frontier or running:
            now = time.monotonic()
            if not stopped and now - checked > 2:
                checked = now
                if _stop_asked(a):
                    stopped = "asked"
                elif _free(a) < MIN_FREE_BYTES:
                    stopped = "disk"
            if not stopped and done + failed + len(running) >= MAX_PAGES and frontier:
                stopped = "pages"
            if not stopped and html_bytes + store.bytes >= MAX_CRAWL_BYTES:
                stopped = "bytes"
            while not stopped and len(running) < PAGE_WORKERS and frontier and start_next(pool):
                if done + failed + len(running) >= MAX_PAGES:
                    break
            if not running:
                break  # stopped, or nothing can start
            finished, _ = concurrent.futures.wait(running, timeout=1, return_when=concurrent.futures.FIRST_COMPLETED)
            for f in finished:
                item = running.pop(f)
                per_host[site(urlparse(item[0]).hostname or "")] -= 1
                try:
                    result = f.result()
                except Exception as e:  # a bug on one page doesn't end the crawl
                    result = ("error", e, "")
                finished_early[order.pop(f)] = (item, result)
            while written in finished_early:
                (url, parent, layer), (kind, got, final) = finished_early.pop(written)
                written += 1
                if kind == "error":
                    WebPage.objects.create(archive=a, parent=parent, depth=layer, url=url[:2048],
                                           final_url=final[:2048], status="error", error=str(got)[:500])
                    failed += 1
                    continue
                nfinal = normalize(final)
                if nfinal != url and nfinal in seen:
                    continue  # redirected to a page already saved
                seen.add(nfinal)
                if kind == "skip":
                    continue
                html, title, text, digest = got
                if digest:
                    if digest in saved_digests:
                        duplicates += 1
                        continue
                    saved_digests.add(digest)
                packed = zlib.compress(html.encode("utf-8", "replace"), 6)
                html_bytes += len(packed)
                p = WebPage.objects.create(archive=a, parent=parent, depth=layer, url=url[:2048], final_url=final[:2048],
                                           title=title, html_z=packed, text=text, size=len(packed))
                done += 1
                if layer < depth and not stopped:
                    nxt = layer + 1
                    # Before the last layer, stay on the bookmark's site; the last layer may be anywhere.
                    for u in links(html, final, own, nxt < depth, LINKS_PER_PAGE.get(nxt, 60), left_out):
                        if u not in seen:
                            seen.add(u)
                            frontier.append((u, p, nxt))
            if time.monotonic() - last_report > 1 or not (frontier or running):
                last_report = time.monotonic()
                current = next(iter(running.values()))[0] if running else ""
                _report(a, done=done, failed=failed, queued=len(frontier) + len(running), depth=min(
                    (d for _u, _p, d in running.values()), default=depth), current=current,
                    bytes=html_bytes + store.bytes)
    skipped = len(frontier) + len({u for u in left_out if u not in seen})
    a.crawl_progress = {"done": done, "failed": failed, "duplicates": duplicates, "skipped": skipped,
                        "stopped": stopped, "bytes": _folder_size(a) + html_bytes}


def _folder_size(a: WebArchive) -> int:
    d = os.path.join(str(tenancy.media_root()), snapshot.FOLDER, key(a.id))
    try:
        return sum(os.path.getsize(os.path.join(d, n)) for n in os.listdir(d))
    except OSError:
        return 0


# ------------------------------------------------------------------ serving


def page_map(a: WebArchive) -> dict[str, int | None]:
    """Saved address -> page id (None: the bookmark itself), for rewriting links between saved pages."""
    out: dict[str, int | None] = {}
    for pid, url, final in a.pages.filter(status="done").values_list("id", "url", "final_url"):
        out[normalize(url)] = pid
        if final:
            out.setdefault(normalize(final), pid)
    out[normalize(a.url)] = None
    return out


def strip_targets(html: str) -> str:
    """Drop every link's own target, so links open in a new tab (the snapshot's base target)."""
    return A_TAG.sub(lambda m: TARGET.sub("", m.group(0)), html)


def rewrite_links(html: str, a: WebArchive, mapping: dict[str, int | None] | None = None) -> str:
    """Point links to saved pages at Kern's view of them, opened in Kern's own tab.

    Every other ``target`` is removed, so other links open in a new tab (the snapshot's
    ``<base target="_blank">``) and nothing in the page but these links can navigate Kern itself.
    """
    if mapping is None:
        mapping = page_map(a)

    def fix(m):
        tag = TARGET.sub("", m.group(0))
        h = HREF.search(tag)
        if not h:
            return tag
        u = normalize(htmllib.unescape(h.group(1) or h.group(2) or h.group(3) or ""))
        if not u or u not in mapping:
            return tag
        pid = mapping[u]
        href = f"/web?open={a.id}" + (f"&page={pid}" if pid else "")
        return tag[:h.start()] + f' href="{htmllib.escape(href)}" target="_top" data-kern-archived=""' + tag[h.end():]

    return A_TAG.sub(fix, html)
