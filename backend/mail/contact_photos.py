"""Contact pictures.

Where a picture can come from, best first:

1. **upload**: you chose it.
2. **email**: it came with their mail: a contact card (.vcf) with an embedded photo, or a
   ``Face`` header. Nothing leaves the server.
3. **gravatar** (opt-in): gravatar.com is asked for the SHA-256 of the address.
4. **site** (opt-in): the icon of the company's website, for addresses at their own domain.

(Profile pictures that Gmail or Outlook show are not part of the email and have no IMAP access.)

SECURITY (review carefully):
* Outside lookups are off until you turn them on, and run only in the mail worker.
* Every fetch goes through the image proxy's guard (mail/imgproxy.py): public addresses only,
  pinned, redirects re-checked, no cookies.
* A website is only contacted for senders you wrote to, added, or whose mail you read, never for
  junk or suspicious mail, and only at the registrable domain, so a per-recipient subdomain in a
  spam address can't be used to learn that your address is live.
* Only small raster pictures, identified by their bytes (never SVG), are stored.
* A card or header only sets the picture of the address the mail is from.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import re
from datetime import timedelta

from django.db.models import F, Q
from django.utils import timezone

from . import imgproxy, preferences, spam
from .identity import my_addresses
from .models import ContactPhoto, Correspondent, FolderRole, Message
from .parsing import normalize_addr
from .risk.domains import org_domain, to_ascii

log = logging.getLogger("kern.mail.photos")

MAX_BYTES = 512 * 1024
MAX_CARD_BYTES = 2 * 1024 * 1024
RANK = {"": 0, "site": 1, "gravatar": 2, "email": 3, "upload": 4}
RECHECK = timedelta(days=30)  # nothing found, or an outside picture that may have changed
RETRY = timedelta(hours=6)    # the lookup itself failed
BATCH = 10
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


def site_domain(address: str) -> str:
    """The company domain whose icon may stand for this address, or "" (gmail.com and friends)."""
    dom = address.rpartition("@")[2].lower()
    if not dom or spam.is_shared_provider(dom):
        return ""
    return to_ascii(org_domain(dom))


def _may_visit(c: Correspondent) -> bool:
    """Whether contacting this sender's website is reasonable (see the module's SECURITY notes)."""
    mail = Message.objects.filter(from_addr=c.address)
    if mail.filter(Q(folder__role=FolderRole.JUNK) | Q(risk_level__in=("medium", "high"))).exists():
        return bool(c.sent_count or c.saved)
    return bool(c.sent_count or c.saved or mail.filter(seen=True).exclude(folder__role=FolderRole.TRASH).exists())


def look_up(c: Correspondent, prefs: dict) -> bool:
    """Find an outside picture for one contact. Raises Unreachable."""
    if prefs["photos_gravatar"]:
        data = _get(gravatar_url(c.address))
        if data and store(c.address, "gravatar", data):
            return True
    dom = site_domain(c.address) if prefs["photos_site_icons"] else ""
    if dom and _may_visit(c):
        failed = None
        for url in (f"https://{dom}/apple-touch-icon.png", f"https://www.{dom}/apple-touch-icon.png",
                    f"https://{dom}/favicon.ico", f"https://www.{dom}/favicon.ico"):
            try:
                data = _get(url)
            except Unreachable as exc:
                failed = exc
                continue
            if data and store(c.address, "site", data):
                return True
        if failed:
            raise failed
    return False


def _due():
    now = timezone.now()
    fresh = ContactPhoto.objects.filter(
        Q(source__in=("upload", "email")) | Q(checked_at__gt=now - RECHECK)).values("address")
    junk_free = Message.objects.exclude(folder__role__in=(FolderRole.JUNK, FolderRole.TRASH)).values("from_addr")
    return (Correspondent.objects.filter(hidden=False)
            .filter(Q(sent_count__gt=0) | Q(saved=True) | Q(automated=False, received_count__gt=0, address__in=junk_free))
            .exclude(address__in=fresh).exclude(address__in=list(my_addresses()))
            .order_by("-starred", "-sent_count", F("last_seen").desc(nulls_last=True), "id"))


def refresh(limit: int = BATCH, stop=None) -> int:
    """Look up the next few contacts that are due. Returns how many were checked."""
    prefs = preferences.get()
    if not (prefs["photos_gravatar"] or prefs["photos_site_icons"]):
        return 0
    done = 0
    for c in list(_due()[:limit]):
        if stop is not None and stop.wait(PAUSE):
            break
        try:
            found = look_up(c, prefs)
            checked = timezone.now()
        except Unreachable as exc:
            log.info("picture lookup failed: %s", exc)
            found, checked = False, timezone.now() - RECHECK + RETRY
        if not found:
            p, _ = ContactPhoto.objects.get_or_create(address=c.address)
            p.checked_at = checked
            p.save(update_fields=["checked_at"])
        done += 1
    return done


def settings_changed(before: dict, after: dict) -> None:
    """Turning a source off deletes what it fetched; turning one on looks everyone up again."""
    for key, source in (("photos_gravatar", "gravatar"), ("photos_site_icons", "site")):
        if before[key] and not after[key]:
            ContactPhoto.objects.filter(source=source).delete()
        elif after[key] and not before[key]:
            ContactPhoto.objects.filter(source="").delete()
