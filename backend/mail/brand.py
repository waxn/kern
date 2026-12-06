"""Company logos, the way Gmail, Apple Mail and Yahoo show them: BIMI.

A company that authenticates its mail strictly (DMARC at quarantine or reject) can publish its
logo in DNS at ``default._bimi.<domain>``: ``v=BIMI1; l=https://.../logo.svg``. We look that up
for the domains whose mail passed DMARC, render the SVG to a PNG here, and keep it under the key
``@<domain>`` (mail/contact_photos.py stores it like any other picture).

SECURITY (review carefully):
* A logo is only ever *shown* next to a message that itself passed DMARC for its From domain and
  isn't suspicious (``shows_logo``). Spoofed "PayPal" mail fails DMARC, so it gets initials, not
  PayPal's logo. The lookup is per domain, so no per-recipient address ever reaches anyone.
* Never for shared providers (gmail.com, outlook.com, ...): their logo isn't the sender's.
* DNS: the server's own resolver; when it doesn't answer, public resolvers (Cloudflare, Quad9)
  are asked instead. Only company domain names (``_dmarc.<domain>``, ``default._bimi.<domain>``)
  are looked up, never an address.
* The SVG is fetched over HTTPS only, through the image proxy's guard (public addresses, pinned,
  redirects re-checked), capped at ``MAX_SVG`` bytes, and refused if it references anything
  outside itself (no ``href`` but ``#...``, no ``<image>``, scripts, entities or ``@import``).
  resvg renders it (no scripts, no network) to a fixed-size PNG; the SVG itself is never served.
"""

from __future__ import annotations

import logging
import re

from . import imgproxy, spam
from .models import FolderRole
from .risk.domains import org_domain, to_ascii

log = logging.getLogger("kern.mail.brand")

MAX_SVG = 64 * 1024
SIZE = 160
SVG_TYPES = {"image/svg+xml", "image/svg", "text/xml", "application/xml", "text/plain"}
_UNSAFE = re.compile(
    r"<!(DOCTYPE|ENTITY)|<\s*(script|foreignObject|image|iframe|use\s[^>]*href\s*=\s*[\"'](?!#))|@import"
    r"|\b(xlink:)?href\s*=\s*[\"']\s*(?!#)|url\(\s*[\"']?\s*(?!#)",
    re.I,
)


class Unreachable(Exception):
    pass


def key(domain: str) -> str:
    return "@" + domain.lower()


def domain_of(addr: str) -> str:
    """The From domain a logo may stand for, or "" (none for shared providers)."""
    dom = (addr or "").rpartition("@")[2].strip().lower().rstrip(".")
    if not dom or spam.is_shared_provider(dom):
        return ""
    return to_ascii(dom)


def authenticated(m) -> bool:
    """The message passed DMARC for its own From domain, by the receiving server's own account."""
    auth = m.auth_results or {}
    if not auth.get("trusted") or auth.get("dmarc") != "pass":
        return False
    header_from = (auth.get("dmarc_from") or "").lower().rstrip(".")
    dom = (m.from_addr or "").rpartition("@")[2].lower().rstrip(".")
    return bool(dom) and (not header_from or header_from == dom)


def shows_logo(m) -> bool:
    """Whether this message may show its company's logo (see SECURITY above)."""
    return (authenticated(m) and m.risk_level not in ("medium", "high")
            and getattr(m.folder, "role", "") not in (FolderRole.JUNK, FolderRole.TRASH)
            and bool(domain_of(m.from_addr)))


# --- DNS -----------------------------------------------------------------------------

PUBLIC_DNS = ["1.1.1.1", "9.9.9.9"]
_public = None


def _resolvers():
    """The server's own resolver, then public ones (some hosts' resolvers don't answer TXT)."""
    global _public
    import dns.resolver

    out = []
    try:
        out.append(dns.resolver.get_default_resolver())
    except Exception:  # noqa: BLE001 - no usable resolv.conf
        pass
    if _public is None:
        _public = dns.resolver.Resolver(configure=False)
        _public.nameservers = PUBLIC_DNS
    out.append(_public)
    return out


def _txt(name: str) -> list[str]:
    """TXT records at `name`; [] when there are none; Unreachable when DNS didn't answer.
    (A resolver that fails, SERVFAIL included, is "didn't answer", never "none": that would be
    remembered for a month.)"""
    import dns.exception
    import dns.resolver

    failed = None
    for resolver in _resolvers():
        try:
            answer = resolver.resolve(name, "TXT", lifetime=4)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return []
        except dns.exception.DNSException as exc:  # timeouts, NoNameservers (SERVFAIL)
            failed = exc
            continue
        return [b"".join(r.strings).decode("utf-8", "replace") for r in answer]
    raise Unreachable(f"DNS failed for {name}: {failed.__class__.__name__}")


def _tags(record: str) -> dict[str, str]:
    out = {}
    for part in record.split(";"):
        k, sep, v = part.partition("=")
        if sep:
            out[k.strip().lower()] = v.strip()
    return out


def _record(name: str, version: str) -> dict[str, str] | None:
    for txt in _txt(name):
        tags = _tags(txt)
        if tags.get("v", "").upper() == version:
            return tags
    return None


def enforced(domain: str) -> bool:
    """DMARC at quarantine or reject (BIMI's own requirement), for the domain or its organization."""
    org = org_domain(domain)
    rec = _record(f"_dmarc.{domain}", "DMARC1")
    if rec is None and org != domain:
        rec = _record(f"_dmarc.{org}", "DMARC1")
        policy = (rec or {}).get("sp") or (rec or {}).get("p", "")
    else:
        policy = (rec or {}).get("p", "")
    return policy.lower() in ("quarantine", "reject") and (rec or {}).get("pct", "100") == "100"


def logo_url(domain: str) -> str:
    """The https URL of the domain's BIMI logo, or ""."""
    org = org_domain(domain)
    rec = _record(f"default._bimi.{domain}", "BIMI1")
    if rec is None and org != domain:
        rec = _record(f"default._bimi.{org}", "BIMI1")
    url = (rec or {}).get("l", "").split(",")[0].strip()
    return url if url.lower().startswith("https://") else ""


# --- the picture ---------------------------------------------------------------------

def safe_svg(data: bytes) -> str | None:
    if not data or len(data) > MAX_SVG:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "<svg" not in text or _UNSAFE.search(text):
        return None
    return text


def render(svg: str) -> bytes | None:
    import resvg_py

    try:
        png = bytes(resvg_py.svg_to_bytes(svg_string=svg, width=SIZE, height=SIZE, background="#ffffff"))
    except Exception:  # noqa: BLE001 - a broken logo is just no logo
        return None
    return png if png.startswith(b"\x89PNG") else None


def fetch_logo(url: str) -> bytes | None:
    """The rendered PNG; None when the logo is missing or not acceptable; Unreachable on failure."""
    try:
        body = imgproxy.fetch(url, types=SVG_TYPES, limit=MAX_SVG, https_only=True,
                              accept="image/svg+xml,image/*;q=0.5").body
    except imgproxy.ProxyError as exc:
        if exc.status is not None and 400 <= exc.status < 500 and exc.status != 429:
            return None
        if any(s in str(exc) for s in ("not allowed", "too large", "bad url", "non-public")):
            return None
        raise Unreachable(str(exc)) from exc
    svg = safe_svg(body)
    return render(svg) if svg else None


def look_up(domain: str) -> bytes | None:
    """The domain's logo as a PNG, or None. Raises Unreachable."""
    if not enforced(domain):
        return None
    url = logo_url(domain)
    return fetch_logo(url) if url else None
