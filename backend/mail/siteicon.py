"""Company icons: the icon of a sender's own website, as the picture of senders who have no other.

Where the icon is found, best first: the icons the site's home page names (``<link rel="icon">``,
``apple-touch-icon``; the largest, and SVG over a small bitmap), then the usual places
(``/apple-touch-icon.png``, ``/favicon.ico``) at the domain and at ``www.``. Some sites leave a server's
request for their home page hanging but hand out ``/favicon.ico``, so that is asked for even then.

Every icon is redrawn here as one clean 160px PNG, the way it will show in a round avatar:
* a full-bleed icon made for home screens (apple-touch-icon, which has its own background) fills it;
* a favicon sits centred on white with room around it, small ones drawn smaller so they stay sharp.

SECURITY (review carefully):
* Only for company domains: never gmail.com-style providers (mail/data/shared_providers.txt). Who it is
  asked for, and when a subdomain may be asked, is decided by mail/contact_photos.py (``_may_visit``,
  ``own_site``).
* A subdomain's icon only counts when it comes from the company's own site, not from wherever a mailing
  service's link domain redirects to.
* Every request goes through the image proxy's guard (mail/imgproxy.py): HTTPS only, public addresses,
  pinned, redirects re-checked, no cookies, a size cap and a deadline.
* The home page is only read for ``<link>`` tags; nothing in it runs and nothing else is fetched.
* An SVG icon must pass mail/brand.py's ``safe_svg`` (no scripts, no references outside itself), and
  resvg renders everything (no scripts, no network): the server stores and serves only its own PNG.
"""

from __future__ import annotations

import base64
import struct
import zlib
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import brand, imgproxy
from .risk.domains import org_domain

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


def candidates(hosts: tuple[str, ...], silent: list[str], within: str = "") -> list[tuple[str, bool]]:
    """Where to look, best first. Hosts that didn't answer are added to ``silent``. ``within``: only
    believe a home page that is still at this organization after its redirects."""
    out: list[tuple[str, bool]] = []
    for host in hosts:
        try:
            page = imgproxy.fetch(f"https://{host}/", types=PAGE_TYPES, limit=MAX_PAGE, https_only=True,
                                  accept="text/html,application/xhtml+xml")
        except imgproxy.ProxyError as exc:
            if _silent(exc):
                silent.append(host)
            continue
        if _at(page.url, within):
            out = from_page(page.url or f"https://{host}/", page.body.decode("utf-8", "replace"))
        break
    tiles = [(f"https://{host}/apple-touch-icon.png", True) for host in hosts]
    icons = [(f"https://{host}/favicon.ico", False) for host in hosts]
    if silent:
        return out + icons + tiles  # slow to answer: the one nearly every site has comes first
    return out + [c for pair in zip(tiles, icons) for c in pair]


def _at(url: str, org: str) -> bool:
    return not org or not url or org_domain(urlsplit(url).hostname or "") == org


def _silent(exc: imgproxy.ProxyError) -> bool:
    """No answer at all, as opposed to one we can't use."""
    return exc.status is None and not _refused(exc)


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
    """The largest picture in an .ico, as PNG (None when it has none we can read). Older icons hold
    plain bitmaps, which browsers draw but phones may not."""
    if len(data) < 6 or data[:4] != b"\x00\x00\x01\x00":
        return None
    count = struct.unpack("<H", data[4:6])[0]
    found = []
    for i in range(min(count, 32)):
        e = data[6 + 16 * i: 22 + 16 * i]
        if len(e) < 16:
            break
        size_, offset = struct.unpack("<II", e[8:16])
        img = data[offset: offset + size_]
        if img.startswith(b"\x89PNG"):
            found.append((_png_size(img), 32, img))
        elif len(img) >= 40:
            found.append((struct.unpack("<i", img[4:8])[0], struct.unpack("<H", img[14:16])[0], img))
    for _, _, img in sorted(found, key=lambda f: f[:2], reverse=True):
        png = img if img.startswith(b"\x89PNG") else _from_bitmap(img)
        if png:
            return png
    return None


def _from_bitmap(dib: bytes) -> bytes | None:
    """An uncompressed bitmap of an .ico as PNG: pixel rows from the bottom up (the height counts the
    picture and the 1-bit mask of see-through pixels after it), then that mask."""
    head, w, h, _, bits, packed, _, _, _, used, _ = struct.unpack("<IiiHHIIiiII", dib[:40])
    h //= 2
    if head < 40 or packed or bits not in (1, 4, 8, 24, 32) or not (0 < w <= 256 and 0 < h <= 256):
        return None
    colors = min(used or 1 << bits, 256) if bits <= 8 else 0
    palette = dib[head: head + 4 * colors]
    start, stride, mask_stride = head + 4 * colors, (w * bits + 31) // 32 * 4, (w + 31) // 32 * 4
    mask_at = start + stride * h
    if len(dib) < mask_at or len(palette) < 4 * colors:
        return None
    mask = dib[mask_at: mask_at + mask_stride * h]
    if len(mask) < mask_stride * h:
        mask = bytes(mask_stride * h)  # left out: nothing is see-through
    alpha = bits == 32 and any(dib[start + 3: mask_at: 4])  # else old 32-bit icons, which go by the mask
    rows = []
    for y in range(h - 1, -1, -1):
        row, m = dib[start + stride * y: start + stride * (y + 1)], mask[mask_stride * y: mask_stride * (y + 1)]
        out = bytearray(b"\0")
        for x in range(w):
            if bits >= 24:
                p = row[x * bits // 8: x * bits // 8 + bits // 8]
            else:
                i = row[x * bits // 8] >> (8 - bits - x * bits % 8) & (1 << bits) - 1
                p = palette[4 * i: 4 * i + 3] or b"\0\0\0"
            out += bytes((p[2], p[1], p[0], p[3] if alpha else 0 if m[x // 8] >> (7 - x % 8) & 1 else 255))
        rows.append(bytes(out))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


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
    """The fetched icon redrawn, or None when it isn't one we take. An .ico we can't read is kept as it
    is: browsers may still draw it."""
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


def find(domain: str, subdomain: bool = False) -> bytes | None:
    """The site's icon, ready to keep; None when it has none. Raises Unreachable.
    ``subdomain``: one that mail comes from. Most have no website, so the first silence ends it."""
    hosts = (domain,) if subdomain else (domain, "www." + domain)
    within = org_domain(domain) if subdomain else ""
    patience = 1 if subdomain else 2  # silences before a host is left alone: each one costs seconds
    silent: list[str] = []
    for url, tile in candidates(hosts, silent, within):
        host = urlsplit(url).hostname or ""
        if silent.count(host) >= patience:
            continue
        try:
            got = imgproxy.fetch(url, types=ICON_TYPES, limit=MAX_ICON, https_only=True,
                                 accept="image/png,image/svg+xml,image/x-icon,image/*;q=0.8")
        except imgproxy.ProxyError as exc:
            if _silent(exc):
                silent.append(host)
            continue
        if host in hosts and not _at(got.url, within):
            continue  # (an icon the page itself names may sit anywhere, such as the company's CDN)
        data = picture(got.body, got.content_type, tile)
        if data:
            return data
    if silent:
        raise Unreachable(f"no answer from {', '.join(dict.fromkeys(silent))}")
    return None
