"""Contacts: who you know, built from your mail (the Correspondent table) plus what you add.

Like Google Contacts it splits in two: **Contacts** are the people you chose: added, starred or
edited (a name, phone, company or note). **Other contacts** are everyone else you've been in
touch with: people you wrote to, and people who wrote to you. Newsletters, no-reply addresses and
senders whose mail is only in Junk or Trash are left out of the latter (a search still finds
them). The people you write to most and haven't added yet are offered as **suggestions**.
The counts follow incoming mail (pipeline/stages.ContactsStage); names, phones, notes, stars and
"removed" are yours and mail never overwrites them.
"""

from __future__ import annotations

import re

from django.db.models import F, IntegerField, ExpressionWrapper, Q

from .identity import my_addresses
from .models import ContactPhoto, Correspondent, FolderRole, Message

VIEWS = ("contacts", "frequent", "other", "starred", "hidden")
PAGE = 100
ADDR = re.compile(r"[^@\s<>()\[\],;:\"]+@[^@\s<>()\[\],;:\"]+\.[^@\s<>()\[\],;:\"]+")

_ROBOT = re.compile(
    r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon|postmaster|bounces?|notifications?|notify|"
    r"newsletters?|news|marketing|offers|deals|promo(tion)?s?|alerts?|receipts?|billing|auto(mated)?|updates?)"
    r"([-_.+].*)?$|(no[-_.]?reply|do[-_.]?not[-_.]?reply)", re.I)


class ContactError(ValueError):
    pass


def is_automated(addr: str, headers: dict) -> bool:
    """True when a machine seems to have sent it: a no-reply style address or bulk-mail headers."""
    h = {k.lower(): (v or "").strip().lower() for k, v in (headers or {}).items()}
    if _ROBOT.search((addr or "").split("@", 1)[0]):
        return True
    if h.get("auto-submitted", "no") not in ("", "no"):
        return True
    if h.get("precedence") in ("bulk", "junk"):
        return True
    # People posting to a mailing list carry its unsubscribe header too; they are still people.
    return bool(h.get("list-unsubscribe")) and not h.get("list-id")


def _visible():
    """Rows that mean something: some mail with them, or something you did."""
    return Correspondent.objects.exclude(address__in=list(my_addresses())).filter(
        Q(sent_count__gt=0) | Q(received_count__gt=0) | Q(saved=True) | Q(starred=True) | Q(hidden=True))


_MINE = Q(saved=True) | Q(starred=True)
SUGGESTIONS = 8


def _wanted_senders():
    return Message.objects.exclude(folder__role__in=(FolderRole.JUNK, FolderRole.TRASH)).values("from_addr")


def _scored(qs):
    """Writing to someone says more than hearing from them."""
    return qs.annotate(score=ExpressionWrapper(F("sent_count") * 3 + F("received_count"), output_field=IntegerField()))


def view_queryset(view: str, q: str = ""):
    if view not in VIEWS:
        raise ContactError("Unknown list.")
    qs = _visible()
    if view == "hidden":
        qs = qs.filter(hidden=True)
    else:
        qs = qs.filter(hidden=False)
        if view == "contacts":
            qs = qs.filter(_MINE)
        elif view == "frequent":
            qs = qs.filter(sent_count__gt=0)
        elif view == "starred":
            qs = qs.filter(starred=True)
        else:
            qs = qs.exclude(_MINE)
            if not q:
                qs = qs.filter(Q(sent_count__gt=0) | Q(automated=False, address__in=_wanted_senders()))
    if q:
        qs = qs.filter(_matches(q))
    if view == "frequent":
        return _scored(qs).order_by("-score", F("last_sent").desc(nulls_last=True), "address")
    if view == "other":
        return qs.order_by(F("last_seen").desc(nulls_last=True), "address")
    return qs.extra(select={"sort_name": "lower(coalesce(nullif(custom_name, ''), nullif(name, ''), address))"},
                    order_by=["sort_name", "address"])


def _matches(q: str) -> Q:
    return (Q(address__icontains=q) | Q(name__icontains=q) | Q(custom_name__icontains=q)
            | Q(company__icontains=q) | Q(phone__icontains=q))


def suggestions(limit: int = SUGGESTIONS) -> list:
    """People you write to most who aren't in your contacts yet (and you haven't said "not now")."""
    qs = (_visible().filter(hidden=False, saved=False, starred=False, dismissed=False, automated=False,
                            sent_count__gt=0))
    return list(_scored(qs).order_by("-score", F("last_sent").desc(nulls_last=True), "address")[:limit])


def counts() -> dict:
    return {v: view_queryset(v).count() for v in ("contacts", "other", "starred", "hidden")}


def suggest(q: str, limit: int = 12) -> list:
    """For To/Cc fields and search: starred first, then the people you write to most."""
    qs = _visible().filter(hidden=False)
    if q:
        qs = qs.filter(_matches(q))
    return list(_scored(qs).order_by("-starred", "automated", "-score", F("last_seen").desc(nulls_last=True), "address")[:limit])


def photo_versions(addresses=None) -> dict[str, int | str]:
    """address -> picture version: each address's own picture, else its company's website icon."""
    from .contact_photos import site_shared

    qs = ContactPhoto.objects.exclude(source="").exclude(address__startswith="~")  # ~: per-domain store
    if addresses is not None:
        addresses = list(addresses)
        qs = qs.filter(address__in=addresses)
    return {**site_shared(addresses), **dict(qs.values_list("address", "version"))}


def as_json(c: Correspondent, photos: dict[str, int]) -> dict:
    return {
        "id": c.id, "addr": c.address, "name": c.shown_name, "mailName": c.name, "customName": c.custom_name,
        "sent": c.sent_count, "received": c.received_count,
        "firstSeen": c.first_seen.isoformat() if c.first_seen else None,
        "lastSeen": c.last_seen.isoformat() if c.last_seen else None,
        "lastSent": c.last_sent.isoformat() if c.last_sent else None,
        "starred": c.starred, "saved": c.saved, "hidden": c.hidden, "automated": c.automated,
        "phone": c.phone, "company": c.company, "jobTitle": c.job_title,
        "photo": photos.get(c.address), "brand": c.brand,
    }


def add(data: dict) -> Correspondent:
    addr = str(data.get("address") or "").strip().lower()
    if not ADDR.fullmatch(addr) or len(addr) > 320:
        raise ContactError("Enter an email address like name@example.com.")
    if addr in my_addresses():
        raise ContactError("That's your own address.")
    c, _ = Correspondent.objects.get_or_create(address=addr)
    c.saved, c.hidden = True, False
    c.save(update_fields=["saved", "hidden"])
    return change(c, {k: v for k, v in data.items() if k in ("name", "notes", "starred", "phone", "company", "jobTitle")})


def change(c: Correspondent, data: dict) -> Correspondent:
    fields = []
    if "name" in data:
        c.custom_name = " ".join(str(data.get("name") or "").split())[:200]
        fields.append("custom_name")
    if "notes" in data:
        c.notes = str(data.get("notes") or "").replace("\r\n", "\n")[:10_000]
        fields.append("notes")
    for key, field, limit in (("phone", "phone", 64), ("company", "company", 200), ("jobTitle", "job_title", 200)):
        if key in data:
            setattr(c, field, " ".join(str(data.get(key) or "").split())[:limit])
            fields.append(field)
    for key in ("starred", "saved", "hidden", "dismissed"):
        if key in data:
            setattr(c, key, bool(data[key]))
            fields.append(key)
    # Editing or starring someone makes them yours, unless this very change says otherwise.
    edited = c.custom_name or c.notes or c.starred or c.phone or c.company or c.job_title
    if "saved" not in data and edited and not c.saved:
        c.saved = True
        fields.append("saved")
    if fields:
        c.save(update_fields=fields)
    return c


def remove(c: Correspondent) -> None:
    """Take someone out of contacts and suggestions. The history counts stay (the phishing and
    spam rules need to know you have written to them), so the row is hidden, not deleted."""
    c.custom_name, c.notes, c.starred, c.saved, c.hidden = "", "", False, False, True
    c.phone = c.company = c.job_title = ""
    c.save(update_fields=["custom_name", "notes", "starred", "saved", "hidden", "phone", "company", "job_title"])
    ContactPhoto.objects.filter(address=c.address, source="upload").delete()
