"""Company icons: the icon of a sender's own website, as the picture of senders who have no other.

Where the icon is found, best first: the icons the site's home page names (``<link rel="icon">``,
``apple-touch-icon``; the largest, and SVG over a small bitmap), then the usual places
(``/apple-touch-icon.png``, ``/favicon.ico``) at the domain and at ``www.``.

Every icon is redrawn here as one clean 160px PNG, the way it will show in a round avatar:
* a full-bleed icon made for home screens (apple-touch-icon, which has its own background) fills it;
* a favicon sits centred on white with room around it, small ones drawn smaller so they stay sharp.

SECURITY (review carefully):
* Only for company domains: never gmail.com-style providers (mail/data/shared_providers.txt) and only
  at the registrable domain, so a per-recipient subdomain can't tell a sender that your mail was read.
  Who it is asked for is decided by mail/contact_photos.py (``_may_visit``).
* Every request goes through the image proxy's guard (mail/imgproxy.py): HTTPS only, public addresses,
  pinned, redirects re-checked, no cookies, a size cap and a deadline.
* The home page is only read for ``<link>`` tags; nothing in it runs and nothing else is fetched.
* An SVG icon must pass mail/brand.py's ``safe_svg`` (no scripts, no references outside itself), and
  resvg renders everything (no scripts, no network): the server stores and serves only its own PNG.
"""

from __future__ import annotations

import base64
import struct
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import brand, imgproxy

SIZE = 160
MAX_PAGE = 512 * 1024
MAX_ICON = 256 * 1024
PAGE_TYPES = {"text/html", "application/xhtml+xml"}
ICON_TYPES = imgproxy.ALLOWED_TYPES | brand.SVG_TYPES | {"image/svg+xml"}
RASTER = {"image/png", "image/jpeg", "image/gif", "image/webp"}


class Unreachable(Exception):
    pass


# --- finding it ----------------------------------------------------------------------

class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[dict[str, str]] = []
        self.done = False

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        if tag == "body":
            self.done = True
        elif tag == "link":
            self.links.append({k.lower(): (v or "") for k, v in attrs})


def _size(sizes: str) -> int:
    best = 0
    for s in sizes.lower().split():
        if s == "any":
            best = max(best, 512)
        w, _, h = s.partition("x")
        if w.isdigit() and h.isdigit():
            best = max(best, min(int(w), int(h)))
    return best


def from_page(base: str, html: str) -> list[tuple[str, bool]]:
    """The icons a home page names, best first: (https URL, is a home-screen tile)."""
    p = _Links()
    try:
        p.feed(html)
    except Exception:  # noqa: BLE001 - a broken page just names no icons
        pass
    found = []
    for a in p.links:
        rel = a.get("rel", "").lower().split()
        if "mask-icon" in rel or not any(r in ("icon", "apple-touch-icon", "apple-touch-icon-precomposed") for r in rel):
            continue
        href = a.get("href", "").strip()
        if not href or href.startswith("data:"):
            continue
        url = urljoin(base, href)
        if urlsplit(url).scheme != "https":
            continue
        tile = any(r.startswith("apple-touch-icon") for r in rel)
        svg = "svg" in a.get("type", "").lower() or urlsplit(url).path.lower().endswith(".svg")
        size = _size(a.get("sizes", "")) or (512 if svg else 180 if tile else 16 if url.lower().endswith(".ico") else 32)
        found.append((size, tile, url))
    found.sort(key=lambda f: (-f[0], not f[1]))
    seen, out = set(), []
    for _, tile, url in found:
        if url not in seen:
            seen.add(url)
            out.append((url, tile))
    return out[:4]


def candidates(domain: str) -> list[tuple[str, bool]]:
    """Where to look, best first. Raises Unreachable when the site didn't answer at all."""
    out: list[tuple[str, bool]] = []
    for host in (domain, "www." + domain):
        try:
            page = imgproxy.fetch(f"https://{host}/", types=PAGE_TYPES, limit=MAX_PAGE, https_only=True,
                                  accept="text/html,application/xhtml+xml")
        except imgproxy.ProxyError as exc:
            if exc.status is None and not _refused(exc) and host != domain:
                raise Unreachable(str(exc)) from exc
            continue
        out = from_page(page.url or f"https://{host}/", page.body.decode("utf-8", "replace"))
        break
    for host in (domain, "www." + domain):
        out += [(f"https://{host}/apple-touch-icon.png", True), (f"https://{host}/favicon.ico", False)]
    return out


def _refused(exc: imgproxy.ProxyError) -> bool:
    return any(s in str(exc) for s in ("not allowed", "too large", "bad url", "non-public", "not a picture"))


# --- drawing it ------------------------------------------------------------------------

def _png_size(data: bytes) -> int:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return min(w, h)
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        w, h = struct.unpack("<HH", data[6:10])
        return min(w, h)
    return 256  # JPEG, WebP: big enough not to matter


def _from_ico(data: bytes) -> bytes | None:
    """The largest picture in an .ico that is stored as PNG (bitmap-only icons: None)."""
    if len(data) < 6 or data[:4] != b"\x00\x00\x01\x00":
        return None
    count = struct.unpack("<H", data[4:6])[0]
    best, best_size = None, -1
    for i in range(min(count, 32)):
        e = data[6 + 16 * i: 22 + 16 * i]
        if len(e) < 16:
            break
        size_, offset = struct.unpack("<II", e[8:16])
        img = data[offset: offset + size_]
        if img.startswith(b"\x89PNG") and _png_size(img) > best_size:
            best, best_size = img, _png_size(img)
    return best


def draw(href: str, tile: bool, px: int) -> bytes | None:
    """The icon at `href` (a data: URL) as the 160px PNG kept for the avatar."""
    if tile:
        image = f'<image width="{SIZE}" height="{SIZE}" preserveAspectRatio="xMidYMid slice" href="{href}"/>'
    else:
        # Room around it, as in a round avatar; a small bitmap is drawn smaller so it doesn't blur.
        side = max(48, min(100, px * 3))
        at = (SIZE - side) / 2
        image = f'<image x="{at}" y="{at}" width="{side}" height="{side}" preserveAspectRatio="xMidYMid meet" href="{href}"/>'
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{SIZE}" height="{SIZE}" viewBox="0 0 {SIZE} {SIZE}">'
           f'<rect width="{SIZE}" height="{SIZE}" fill="#fff"/>{image}</svg>')
    try:
        import resvg_py

        png = bytes(resvg_py.svg_to_bytes(svg_string=svg, width=SIZE, height=SIZE))
    except Exception:  # noqa: BLE001 - a broken icon is just no icon
        return None
    return png if png.startswith(b"\x89PNG") else None


def picture(body: bytes, ctype: str, tile: bool) -> bytes | None:
    """The fetched icon redrawn, or None when it isn't one we take. A bitmap-only .ico is kept as it is
    (browsers draw those; resvg doesn't)."""
    svg = brand.safe_svg(body) if (ctype in brand.SVG_TYPES or body.lstrip()[:5] in (b"<svg ", b"<?xml")) else None
    if svg:
        # Drawn on white with room around it: an SVG favicon is a mark, not a home-screen tile.
        return draw("data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode(), False, 512)
    kind = imgproxy.sniff(body)
    if body[:4] == b"\x00\x00\x01\x00":
        inner = _from_ico(body)
        if inner is None:
            return body if len(body) <= MAX_ICON else None
        body, kind = inner, "image/png"
    if kind not in RASTER:
        return None
    px = _png_size(body)
    if px < 16:
        return None
    return draw(f"data:{kind};base64," + base64.b64encode(body).decode(), tile and px >= 120, px)


def find(domain: str) -> bytes | None:
    """The site's icon, ready to keep; None when it has none. Raises Unreachable."""
    failed = None
    for url, tile in candidates(domain):
        try:
            got = imgproxy.fetch(url, types=ICON_TYPES, limit=MAX_ICON, https_only=True,
                                 accept="image/png,image/svg+xml,image/x-icon,image/*;q=0.8")
        except imgproxy.ProxyError as exc:
            if exc.status is None and not _refused(exc):
                failed = exc
            continue
        data = picture(got.body, got.content_type, tile)
        if data:
            return data
    if failed:
        raise Unreachable(str(failed))
    return None
