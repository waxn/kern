"""Image proxy for "load images".

SECURITY (review carefully):
* Only URLs signed by the sanitizer (HMAC with SECRET_KEY) are fetched, so
  neither a hostile email nor another site can make your server fetch
  arbitrary URLs. The endpoint also requires your session.
* SSRF guard: the hostname is resolved once, every resolved address must be
  public (no loopback, private, link-local, CGNAT, multicast or reserved
  ranges), and the connection goes to that vetted IP (no DNS-rebinding
  window). Redirects are re-validated the same way.
* The upstream request carries no cookies, no Referer and a generic
  User-Agent. Your browser never contacts the sender's server, so trackers
  only see your server's IP, once.
* Only raster image types are passed through, size-capped, with nosniff and
  a sandbox CSP on the response.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit

from django.conf import settings

ALLOWED_TYPES = {
    "image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp", "image/avif",
    "image/bmp", "image/x-icon", "image/vnd.microsoft.icon",
}
MAX_REDIRECTS = 3
TIMEOUT = 8  # per socket operation
# For a whole fetch, redirects included: TIMEOUT alone lets a server that sends a byte every few
# seconds hold a request thread for days.
TOTAL_DEADLINE = 20
CGNAT = ipaddress.ip_network("100.64.0.0/10")


# Senders' servers often label pictures with a generic type; trust the bytes, not the label.
GENERIC_TYPES = {"", "application/octet-stream", "binary/octet-stream", "application/binary", "application/x-download"}


class ProxyError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # the upstream HTTP status, when that was the problem


def sniff(body: bytes) -> str | None:
    """Raster image type from the file's first bytes (never SVG)."""
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if body[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    if body[:2] == b"BM":
        return "image/bmp"
    return None


def _key() -> bytes:
    return hashlib.sha256(b"manifest-imgproxy:" + settings.SECRET_KEY.encode()).digest()


def sign(url: str) -> str:
    mac = hmac.new(_key(), url.encode("utf-8"), hashlib.sha256).digest()[:18]
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def verify(url: str, sig: str) -> bool:
    return hmac.compare_digest(sign(url), sig or "")


def signed_path(url: str) -> str:
    return f"/api/mail/img?u={quote(url, safe='')}&s={sign(url)}"


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if addr.version == 4 and addr in CGNAT:
        return False
    return bool(addr.is_global) and not addr.is_multicast and not addr.is_reserved


def resolve_public(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ProxyError(f"DNS failed for {host}") from exc
    ips = [info[4][0] for info in infos]
    if not ips:
        raise ProxyError("no address")
    for ip in ips:
        if not is_public_ip(ip):
            raise ProxyError(f"refusing non-public address for {host}")
    return ips[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, ip, port, **kw):
        super().__init__(host, port, timeout=TIMEOUT, context=ssl.create_default_context(), **kw)
        self._ip = ip
        self.raw_fd = None  # the TCP socket's descriptor, also during the TLS handshake (for Deadline)

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.raw_fd = sock.fileno()  # (wrap_socket detaches ``sock``: the descriptor is what stays)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, ip, port, **kw):
        super().__init__(host, port, timeout=TIMEOUT, **kw)
        self._ip = ip
        self.raw_fd = None

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.raw_fd = self.sock.fileno()


class Deadline:
    """Ends a connection that is still busy at a deadline: shuts its socket down from a timer thread,
    which wakes a read (or TLS handshake) blocked on a server that drips its answer. ``fired`` tells
    the caller that what it read, or the error it got, came from the cut. Call cancel() before closing
    the connection: after it returns the timer can no longer touch the descriptor (which the system
    may then reuse for something else)."""

    def __init__(self, conn, seconds: float):
        self.conn = conn
        self.fired = False
        self._done = False
        self._lock = threading.Lock()
        self._timer = threading.Timer(max(0.0, seconds), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self) -> None:
        with self._lock:
            if self._done:
                return
            self.fired = True
            fd = getattr(self.conn, "raw_fd", None)
            if fd is None or fd < 0:
                return  # not connected yet: the connect itself has its own timeout
            sock = socket.socket(fileno=fd)
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            finally:
                sock.detach()  # the connection still owns (and closes) the descriptor

    def cancel(self) -> None:
        with self._lock:
            self._done = True
        self._timer.cancel()


@dataclass
class Fetched:
    content_type: str
    body: bytes
    url: str = ""  # where it came from in the end, after redirects


def fetch(url: str, *, resolver=resolve_public, types=None, limit: int | None = None,
          https_only: bool = False, accept: str = "") -> Fetched:
    """`types`, `limit`, `https_only`, `accept`: for callers that are not the browser's proxy
    (mail/brand.py fetches SVG logos to render them itself; the proxy never serves SVG)."""
    allowed = ALLOWED_TYPES if types is None else types
    deadline = time.monotonic() + TOTAL_DEADLINE
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in (("https",) if https_only else ("http", "https")) or not parts.hostname:
            raise ProxyError("bad url")
        if parts.username or parts.password:
            raise ProxyError("credentials in url")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        ip = resolver(parts.hostname, port)
        cls = _PinnedHTTPSConnection if parts.scheme == "https" else _PinnedHTTPConnection
        conn = cls(parts.hostname, ip, port)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        left = deadline - time.monotonic()
        if left <= 0:
            raise ProxyError("too slow")
        dog = Deadline(conn, left)
        try:
            conn.request("GET", path, headers={
                "User-Agent": "Mozilla/5.0 (compatible; image-proxy)",
                "Accept": accept or "image/avif,image/webp,image/png,image/jpeg,image/gif,image/*;q=0.8",
                "Accept-Encoding": "identity",
            })
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                if not loc:
                    raise ProxyError("redirect without location")
                url = urljoin(url, loc)
                continue
            if resp.status != 200:
                raise ProxyError(f"upstream status {resp.status}", resp.status)
            ctype = (resp.getheader("Content-Type") or "").split(";")[0].strip().lower()
            if ctype not in allowed and ctype not in GENERIC_TYPES:
                raise ProxyError(f"type {ctype!r} not allowed")
            limit = limit or settings.IMAGE_PROXY_MAX_BYTES
            declared = resp.getheader("Content-Length")
            if declared and declared.isdigit() and int(declared) > limit:
                raise ProxyError("too large")
            body = resp.read(limit + 1)
            if dog.fired:
                raise ProxyError("too slow")  # cut off: what was read is only part of it
            if len(body) > limit:
                raise ProxyError("too large")
            if ctype in GENERIC_TYPES and types is None:
                ctype = sniff(body) or ""
                if not ctype:
                    raise ProxyError("not a picture")
            return Fetched(ctype, body, url)
        except (OSError, http.client.HTTPException) as exc:
            if dog.fired:
                raise ProxyError("too slow") from exc
            raise ProxyError(f"fetch failed: {exc.__class__.__name__}") from exc
        finally:
            dog.cancel()
            conn.close()
    raise ProxyError("too many redirects")
