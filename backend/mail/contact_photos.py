"""Contact pictures.

Where a picture can come from, best first:

1. **upload**: you chose it.
2. **email**: it came with their mail: a contact card (.vcf) with an embedded photo, or a
   ``Face`` header. Nothing leaves the server.
3. **bimi** (on unless turned off): the company's own logo, published in DNS for mail that
   passes DMARC (mail/brand.py). Kept per domain under ``@<domain>`` and only shown next to a
   message that itself passed (the message's ``from.brand``).
4. **gravatar** (opt-in): gravatar.com is asked for the SHA-256 of the address.
5. **site** (on unless turned off): the icon of the company's own website (mail/siteicon.py), for
   addresses at a company domain that have no other picture and no company logo beside their mail.
   Looked up once per registrable domain and kept under ``~<domain>``; every address at that domain or
   under it (noreply@eu.us.example.com: example.com) shows it (``site_shared``), unless the subdomain
   has an icon of its own (``own_site``). Never for gmail.com-style providers.

(Profile pictures that Gmail or Outlook show are not part of the email: Google and Microsoft
only give them to someone signed in to their own accounts.)

Opening a message whose sender has no picture asks for one (``want``): the worker looks that
sender up first, within seconds.

SECURITY (review carefully):
* Outside lookups are off until you turn them on, and run only in the mail worker.
* Every fetch goes through the image proxy's guard (mail/imgproxy.py): public addresses only,
  pinned, redirects re-checked, no cookies.
* A website is only contacted for senders whose mail is in your mailbox and not junk or suspicious
  (or whom you wrote to or added), and at the registrable domain. A per-recipient subdomain in a spam
  address could be used to learn that your address is live, so a subdomain is only asked when its mail
  passed DMARC (or you wrote to or added the sender) and its name is plain words (``own_site``). The
  server asks from its own address, for the site's home page and icon only: nothing says which address
  it is for or whether the mail was read.
* A company's icon never stands for an address whose mail went to Junk or looked suspicious, so a
  spoofed sender can't borrow a real company's face.
* Only small raster pictures, identified by their bytes (never SVG), are stored.
* A card or header only sets the picture of the address the mail is from.
"""

from __future__ import annotations

import base64
import functools
import binascii
import hashlib
import logging
import re
from datetime import timedelta

from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from . import brand, imgproxy, preferences, siteicon, spam
from .identity import my_addresses
from .models import ContactPhoto, Correspondent, FolderRole, Message
from .parsing import normalize_addr
from .risk.domains import org_domain, to_ascii

log = logging.getLogger("kern.mail.photos")

MAX_BYTES = 512 * 1024
MAX_CARD_BYTES = 2 * 1024 * 1024
RANK = {"": 0, "site": 1, "gravatar": 2, "bimi": 3, "email": 4, "upload": 5}
RECHECK = timedelta(days=30)  # nothing found, or an outside picture that may have changed
RETRY = timedelta(hours=6)    # the lookup itself failed
BATCH = 10
WANTED = timedelta(minutes=10)  # how long an opened message's request stays first in line
PAUSE = 0.5                   # seconds between addresses
STAGE = "contact-photo"       # pipeline/stages.ContactPhotoStage
CARD_TYPES = ("text/vcard", "text/x-vcard", "text/directory")
NOT_FROM = (FolderRole.JUNK, FolderRole.TRASH, FolderRole.DRAFTS)


def sniff(data: bytes) -> str | None:
    if data[:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    return imgproxy.sniff(data)


def store(address: str, source: str, data: bytes) -> bool:
    """Keep a picture unless a better source already gave one. False: refused or not better."""
    ctype = sniff(data) if 0 < len(data) <= MAX_BYTES else None
    if not ctype:
        return False
    p, _ = ContactPhoto.objects.get_or_create(address=address)
    if RANK[p.source] > RANK[source]:
        return False
    if p.source != source or bytes(p.data or b"") != data:
        p.source, p.content_type, p.data, p.version = source, ctype, data, p.version + 1
    p.checked_at = timezone.now()
    p.save()
    return True


def remove(address: str) -> None:
    """Forget a picture; the next lookup may find another."""
    p = ContactPhoto.objects.filter(address=address).first()
    if p:
        p.source, p.content_type, p.data, p.checked_at, p.version = "", "", b"", None, p.version + 1
        p.save()


# --- from the email itself -----------------------------------------------------------

def card_photo(text: str, address: str) -> bytes | None:
    """The embedded photo of the vCard in `text` that lists `address`. Links are not followed."""
    lines = re.sub(r"\r?\n[ \t]", "", text).splitlines()  # unfold continuation lines
    emails, photo = set(), None
    for line in lines:
        head, sep, value = line.partition(":")
        if not sep:
            continue
        params = head.upper().split(";")
        key = params[0].rsplit(".", 1)[-1]  # "item1.EMAIL"
        if key == "BEGIN":
            emails, photo = set(), None
        elif key == "EMAIL":
            emails.add(normalize_addr(value.strip()))
        elif key == "PHOTO":
            v = value.strip()
            if v.lower().startswith("data:"):
                v = v.partition("base64,")[2]
            elif not any(p in ("ENCODING=B", "ENCODING=BASE64", "BASE64") for p in params[1:]):
                continue
            photo = _b64(v)
        elif key == "END" and photo and address in emails:
            return photo
    return None


def _b64(value: str) -> bytes | None:
    try:
        return base64.b64decode(re.sub(r"\s", "", value), validate=True) or None
    except (binascii.Error, ValueError):
        return None


def from_email(message, parsed) -> None:
    """A picture from the sender's own card or Face header, only when your provider verified that the
    mail really comes from the From address's domain (DMARC pass, or a DKIM signature of that domain):
    otherwise anyone could set a lasting fake face on a colleague's address."""
    from .brand import authenticated
    from .risk.auth import aligned_dkim_pass

    if not (authenticated(message) or aligned_dkim_pass(message.auth_results, message.from_addr)):
        return
    for a in parsed.attachments:
        if a.content_type not in CARD_TYPES \
                and not (a.filename or "").lower().endswith(".vcf"):
            continue
        raw = a.payload()
        if len(raw) > MAX_CARD_BYTES:
            continue
        data = card_photo(raw.decode("utf-8", "replace"), message.from_addr)
        if data and store(message.from_addr, "email", data):
            return
    face = parsed.msg.get("Face") if parsed.msg is not None else None
    if face and len(str(face)) < 4000:
        data = _b64(str(face))
        if data and data.startswith(b"\x89PNG"):
            store(message.from_addr, "email", data)


def scan_cards(limit: int = 50) -> int:
    """Mail stored before contact pictures existed: read the contact cards attached to it."""
    from . import store as mail_store
    from .parsing import parse_message
    from .pipeline import run_pipeline

    todo = list(Message.objects.filter(Q(attachments__filename__iendswith=".vcf")
                                       | Q(attachments__content_type__in=CARD_TYPES))
                .exclude(pipeline__has_key=STAGE).exclude(folder__role__in=NOT_FROM)
                .exclude(risk_level__in=("medium", "high")).exclude(from_addr__in=list(my_addresses()))
                .exclude(from_addr="").select_related("folder").distinct().order_by("-sort_date")[:limit])
    for m in todo:
        try:
            run_pipeline(m, parse_message(mail_store.get(m.blob_id)), only={STAGE})
        except Exception:  # noqa: BLE001 - one unreadable message mustn't stop the rest
            log.exception("could not read the contact card of message %s", m.pk)
            m.pipeline = {**(m.pipeline or {}), STAGE: 0}
            m.save(update_fields=["pipeline"])
    return len(todo)


# --- outside lookups (opt-in) --------------------------------------------------------

class Unreachable(Exception):
    pass


def _get(url: str) -> bytes | None:
    """The picture at `url`; None when there is none; Unreachable when we couldn't find out."""
    try:
        body = imgproxy.fetch(url).body
    except imgproxy.ProxyError as exc:
        if exc.status is not None and 400 <= exc.status < 500 and exc.status != 429:
            return None
        if "not allowed" in str(exc) or "not a picture" in str(exc) or "too large" in str(exc):
            return None  # e.g. a web page where the icon should be
        raise Unreachable(str(exc)) from exc
    return body if len(body) <= MAX_BYTES and sniff(body) else None


def gravatar_url(address: str) -> str:
    return f"https://gravatar.com/avatar/{hashlib.sha256(address.strip().lower().encode()).hexdigest()}?s=160&d=404&r=g"


@functools.lru_cache(maxsize=16384)
def site_domain(address: str) -> str:
    """The company domain whose icon may stand for this address, or "" (gmail.com and friends)."""
    dom = address.rpartition("@")[2].lower()
    if not dom or spam.is_shared_provider(dom):
        return ""
    return to_ascii(org_domain(dom))


_WORDS = re.compile(r"[a-z]{1,15}(-[a-z]{1,15})?")


def own_site(c: Correspondent) -> str:
    """The subdomain this sender writes from (e.example.com), when it may be asked for an icon of its own,
    else "" (see the module's SECURITY notes): "news" and "e" are names, "u8f3a" may be made for you."""
    org = site_domain(c.address)
    dom = to_ascii(c.address.rpartition("@")[2].lower())
    if not org or not dom.endswith("." + org) or not (c.brand or c.sent_count or c.saved):
        return ""
    return dom if all(_WORDS.fullmatch(label) for label in dom[: -len(org) - 1].split(".")) else ""


def _sites(c: Correspondent) -> list[str]:
    """The sites whose icon may stand for this sender, best first."""
    return [d for d in (own_site(c), site_domain(c.address)) if d]


def _suspect() -> Q:
    """Mail that may not be from who it says: in Junk, marked suspicious, or failed DMARC for its domain."""
    return Q(folder__role=FolderRole.JUNK) | Q(risk_level__in=("medium", "high")) | Q(auth_results__dmarc="fail")


def _may_visit(c: Correspondent) -> bool:
    """Whether contacting this sender's website is reasonable (see the module's SECURITY notes): their mail
    is in your mailbox and none of it is junk or suspicious, or you wrote to them or added them."""
    if c.sent_count or c.saved:
        return True
    mail = Message.objects.filter(from_addr=c.address)
    if mail.filter(_suspect()).exists():
        return False
    return mail.exclude(folder__role__in=NOT_FROM).exists()


SHARED_VERSIONS = 1_000_000  # a company icon's versions, apart from an address's own (1, 2, …): its URL changes when
                             # the address later gets a picture of its own. Numbers: the Android app reads ints.


def site_shared(addresses=None) -> dict[str, int]:
    """address -> version of its company's website icon (``~<domain>``), for addresses with no picture
    of their own: one lookup per company covers every address at it. Not for senders with mail in Junk
    or marked suspicious (unless you wrote to them), nor where the company's own logo (BIMI) shows:
    beside mail that passed DMARC. Without that the icon stands in, so there is always a picture."""
    if not preferences.get()["photos_site_icons"]:
        return {}
    icons = dict(ContactPhoto.objects.filter(address__startswith="~", source="site").exclude(data=b"")
                 .values_list("address", "version"))
    if not icons:
        return {}
    logos = set(ContactPhoto.objects.filter(address__startswith="@", source="bimi").values_list("address", flat=True))
    people = Correspondent.objects.all()
    if addresses is not None:
        people = people.filter(address__in=list(addresses))
    bad = set(Message.objects.filter(_suspect()).values_list("from_addr", flat=True).distinct())
    out = {}
    for addr, sent, saved, passed in people.values_list("address", "sent_count", "saved", "brand"):
        if addr in bad and not (sent or saved):
            continue
        own, company = _shared_keys(addr)
        if own in icons:
            v = 2 * SHARED_VERSIONS + icons[own]  # apart from the company's, which a browser may have kept
        elif company in icons:
            v = SHARED_VERSIONS + icons[company]
        else:
            continue
        dom = brand.domain_of(addr)
        if passed and dom and brand.key(dom) in logos:
            continue
        out[addr] = v
    return out


def _shared_keys(address: str) -> tuple[str, str]:
    """Where the icon of this address's own subdomain would be kept, and its company's ("" for neither)."""
    org = site_domain(address)
    if not org:
        return "", ""
    dom = to_ascii(address.rpartition("@")[2].lower())
    return (site_key(dom) if dom != org else ""), site_key(org)


def shared_photo(address: str):
    """The company icon ``site_shared`` gives this address, or None."""
    if address not in site_shared([address]):
        return None
    keys = _shared_keys(address)
    found = {p.address: p for p in ContactPhoto.objects.filter(address__in=keys, source="site").exclude(data=b"")}
    return found.get(keys[0]) or found.get(keys[1])


def _has_logo(address: str) -> bool:
    """The company has its own logo (BIMI), which beats its website's icon."""
    dom = brand.domain_of(address)
    return bool(dom) and ContactPhoto.objects.filter(address=brand.key(dom), source="bimi").exists()


def site_key(domain: str) -> str:
    return "~" + domain


def site_icon(domain: str) -> bytes | None:
    """The website's icon, looked up once per domain and month (kept under ``~<domain>``).
    Raises Unreachable, and then remembers nothing, so the next lookup tries again. A subdomain that
    doesn't answer just has none: most only send mail, and the company's icon is next in line."""
    sub = domain != to_ascii(org_domain(domain))
    k = site_key(domain)
    p = ContactPhoto.objects.filter(address=k).first()
    if p and p.checked_at and p.checked_at > timezone.now() - RECHECK:
        return bytes(p.data) if p.source == "site" and p.data else None
    try:
        data = siteicon.find(domain, subdomain=sub)
    except siteicon.Unreachable as exc:
        if not sub:
            raise Unreachable(str(exc)) from exc
        data = None
    if data and store(k, "site", data):
        return data
    remove(k)
    ContactPhoto.objects.update_or_create(address=k, defaults={"checked_at": timezone.now()})
    return None


def look_up(c: Correspondent, prefs: dict) -> bool:
    """Find an outside picture for one contact. Raises Unreachable."""
    if prefs["photos_gravatar"]:
        data = _get(gravatar_url(c.address))
        if data and store(c.address, "gravatar", data):
            return True
    logo = _has_logo(c.address)
    if not prefs["photos_site_icons"] or (logo and c.brand) or not _may_visit(c):
        return False
    for dom in _sites(c):
        data = site_icon(dom)
        if data:
            # Where there is a logo the icon only fills in until their mail passes DMARC again, so it
            # isn't made this address's own picture, which would go before the logo (site_shared).
            return not logo and store(c.address, "site", data)
    return False


def _due():
    """Addresses to look up, the ones you just opened first. Businesses (newsletters, receipts)
    count too: their mail is where a company picture helps most."""
    now = timezone.now()
    fresh = ContactPhoto.objects.filter(
        Q(source__in=("upload", "email")) | Q(checked_at__gt=now - RECHECK)).values("address")
    wanted = ContactPhoto.objects.filter(wanted_at__gt=now - WANTED).values("address")
    junk_free = Message.objects.exclude(folder__role__in=(FolderRole.JUNK, FolderRole.TRASH)).values("from_addr")
    return (Correspondent.objects.filter(hidden=False)
            .filter(Q(sent_count__gt=0) | Q(saved=True) | Q(received_count__gt=0, address__in=junk_free))
            .exclude(address__in=fresh).exclude(address__in=list(my_addresses()))
            .annotate(is_wanted=Exists(wanted.filter(address=OuterRef("address"))))
            # Who you'd see first: opened just now, starred, then by their latest mail, so the top of the
            # inbox fills in first (company mail too: it's where a company's icon helps most).
            .order_by("-is_wanted", "-starred", F("last_seen").desc(nulls_last=True), "-sent_count", "id"))


def want(addr: str) -> None:
    """Someone opened mail from `addr` and it has no picture: look it (and its company logo) up next."""
    addr = normalize_addr(addr)
    now = timezone.now()
    prefs = preferences.get()
    keys = []
    if prefs["photos_gravatar"] or prefs["photos_site_icons"]:
        keys.append(addr)
    dom = brand.domain_of(addr)
    if prefs["photos_brand_logos"] and dom and Correspondent.objects.filter(address=addr, brand=True).exists():
        keys.append(brand.key(dom))  # only for mail that can show a logo
    for k in keys:
        p, _ = ContactPhoto.objects.get_or_create(address=k)
        if p.source in ("upload", "email") or (p.data and p.checked_at and p.checked_at > now - RECHECK):
            continue
        if p.wanted_at and p.wanted_at > now - WANTED:
            continue  # already asked; don't let a page that keeps asking hammer anyone
        p.wanted_at = now
        if not p.source and p.checked_at and p.checked_at > now - RETRY:
            p.save(update_fields=["wanted_at"])  # looked very recently and found none
            continue
        p.checked_at = None
        p.save(update_fields=["wanted_at", "checked_at"])


def has_wanted(since) -> bool:
    """Whether a message was opened without a picture after `since` (the worker's last pass), so
    each request wakes the worker once, whether or not that address can be looked up."""
    return ContactPhoto.objects.filter(wanted_at__gt=since).exists()


# --- company logos (BIMI) -------------------------------------------------------------

def _brand_due(limit: int) -> list[str]:
    """From domains (newest mail first) whose mail passed DMARC and whose logo is due."""
    now = timezone.now()
    done = set(ContactPhoto.objects.filter(address__startswith="@", checked_at__gt=now - RECHECK)
               .values_list("address", flat=True))
    wanted = list(ContactPhoto.objects.filter(address__startswith="@", wanted_at__gt=now - WANTED,
                                              checked_at__isnull=True).values_list("address", flat=True))
    mine = list(my_addresses())
    out, seen = [], set()
    candidates = (Message.objects.filter(auth_results__dmarc="pass")
                  .exclude(folder__role__in=NOT_FROM).exclude(risk_level__in=("medium", "high"))
                  .exclude(from_addr__in=mine).exclude(from_addr="")
                  .order_by("-sort_date").select_related("folder"))
    # Wanted domains first (still only if some of their mail passed), then by newest mail.
    wanted_doms = {w[1:] for w in wanted}
    for pass_ in (True, False):
        if pass_ and not wanted_doms:
            continue
        qs = candidates
        if pass_:
            q = Q()
            for d in wanted_doms:
                q |= Q(from_addr__iendswith="@" + d)
            qs = qs.filter(q)
        for m in qs[:2000].iterator():
            dom = brand.domain_of(m.from_addr)
            k = brand.key(dom) if dom else ""
            if not k or k in seen or k in done or not brand.shows_logo(m):
                continue
            seen.add(k)
            out.append(dom)
            if len(out) >= limit:
                return out
    return out


def refresh_brands(limit: int = BATCH, stop=None) -> int:
    if not preferences.get()["photos_brand_logos"]:
        return 0
    done = 0
    for dom in _brand_due(limit):
        if stop is not None and stop.wait(PAUSE):
            break
        k = brand.key(dom)
        try:
            data = brand.look_up(dom)
        except brand.Unreachable as exc:
            log.info("logo lookup failed: %s", exc)
            ContactPhoto.objects.update_or_create(
                address=k, defaults={"checked_at": timezone.now() - RECHECK + RETRY, "wanted_at": None})
        else:
            if data and store(k, "bimi", data):
                # The logo stands in for this domain's mail now (the frontend shows an address's own
                # picture first), so their website's icon steps aside.
                ContactPhoto.objects.filter(source="site", address__iendswith="@" + dom).delete()
            else:
                remove(k)  # none (any more): they may have taken it down
            ContactPhoto.objects.update_or_create(address=k, defaults={"checked_at": timezone.now(), "wanted_at": None})
        done += 1
    return done


def _needs_network(c: Correspondent, prefs: dict) -> bool:
    """Whether looking this contact up asks anyone outside (else its company's icon is already known)."""
    if prefs["photos_gravatar"]:
        return True
    for dom in _sites(c) if prefs["photos_site_icons"] else ():
        p = ContactPhoto.objects.filter(address=site_key(dom)).first()
        if not (p and p.checked_at and p.checked_at > timezone.now() - RECHECK):
            return True
        if p.data:
            return False
    return False


def refresh(limit: int = BATCH, stop=None) -> int:
    """Look up the next contacts that are due: at most ``limit`` that ask a website or Gravatar, and any
    number in between whose company's icon is already known. Returns how many were checked."""
    prefs = preferences.get()
    if not (prefs["photos_gravatar"] or prefs["photos_site_icons"]):
        return 0
    done = asked = 0
    for c in list(_due()[:limit * 20]):
        if stop is not None and stop.is_set():
            break
        if _needs_network(c, prefs):
            if asked >= limit:
                break
            asked += 1
            if stop is not None and stop.wait(PAUSE):
                break
        try:
            found = look_up(c, prefs)
            checked = timezone.now()
        except Unreachable as exc:
            log.info("picture lookup failed: %s", exc)
            found, checked = False, timezone.now() - RECHECK + RETRY
        p, _ = ContactPhoto.objects.get_or_create(address=c.address)
        if not found:
            p.checked_at = checked
        p.wanted_at = None
        p.save(update_fields=["checked_at", "wanted_at"])
        done += 1
    return done


def settings_changed(before: dict, after: dict) -> None:
    """Turning a source off deletes what it fetched; turning one on looks everyone up again."""
    for key, source in (("photos_gravatar", "gravatar"), ("photos_site_icons", "site"), ("photos_brand_logos", "bimi")):
        if before[key] and not after[key]:
            ContactPhoto.objects.filter(source=source).delete()
        elif after[key] and not before[key]:
            if source == "bimi":
                ContactPhoto.objects.filter(source="", address__startswith="@").delete()
            else:
                ContactPhoto.objects.filter(source="").exclude(address__startswith="@").delete()
