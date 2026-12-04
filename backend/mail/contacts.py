"""Contacts: who you know, built from your mail (the Correspondent table) plus what you add.

Like Google Contacts it splits in two: **Contacts** are people you have written to, starred or
added yourself; **Other contacts** are people who have only written to you. Newsletters,
no-reply addresses and senders whose mail is only in Junk or Trash are left out of the latter
(a search still finds them). The counts follow incoming mail (pipeline/stages.ContactsStage);
names, notes, stars and "removed" are yours and mail never overwrites them.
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


_MINE = Q(sent_count__gt=0) | Q(saved=True) | Q(starred=True)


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
                qs = qs.filter(automated=False, address__in=_wanted_senders())
    if q:
        qs = qs.filter(Q(address__icontains=q) | Q(name__icontains=q) | Q(custom_name__icontains=q))
    if view == "frequent":
        return _scored(qs).order_by("-score", F("last_sent").desc(nulls_last=True), "address")
    if view == "other":
        return qs.order_by(F("last_seen").desc(nulls_last=True), "address")
    return qs.extra(select={"sort_name": "lower(coalesce(nullif(custom_name, ''), nullif(name, ''), address))"},
                    order_by=["sort_name", "address"])


def counts() -> dict:
    return {v: view_queryset(v).count() for v in ("contacts", "other", "starred", "hidden")}


def suggest(q: str, limit: int = 12) -> list:
    """For To/Cc fields and search: starred first, then the people you write to most."""
    qs = _visible().filter(hidden=False)
    if q:
        qs = qs.filter(Q(address__icontains=q) | Q(name__icontains=q) | Q(custom_name__icontains=q))
    return list(_scored(qs).order_by("-starred", "automated", "-score", F("last_seen").desc(nulls_last=True), "address")[:limit])


def photo_versions(addresses=None) -> dict[str, int]:
    qs = ContactPhoto.objects.exclude(source="")
    if addresses is not None:
        qs = qs.filter(address__in=list(addresses))
    return dict(qs.values_list("address", "version"))


def as_json(c: Correspondent, photos: dict[str, int]) -> dict:
    return {
        "id": c.id, "addr": c.address, "name": c.shown_name, "mailName": c.name, "customName": c.custom_name,
        "sent": c.sent_count, "received": c.received_count,
        "firstSeen": c.first_seen.isoformat() if c.first_seen else None,
        "lastSeen": c.last_seen.isoformat() if c.last_seen else None,
        "lastSent": c.last_sent.isoformat() if c.last_sent else None,
        "starred": c.starred, "saved": c.saved, "hidden": c.hidden, "automated": c.automated,
        "photo": photos.get(c.address),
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
    return change(c, {k: v for k, v in data.items() if k in ("name", "notes", "starred")})


def change(c: Correspondent, data: dict) -> Correspondent:
    fields = []
    if "name" in data:
        c.custom_name = " ".join(str(data.get("name") or "").split())[:200]
        fields.append("custom_name")
    if "notes" in data:
        c.notes = str(data.get("notes") or "").replace("\r\n", "\n")[:10_000]
        fields.append("notes")
    for key in ("starred", "saved", "hidden"):
        if key in data:
            setattr(c, key, bool(data[key]))
            fields.append(key)
    # Editing or starring someone makes them yours, unless this very change says otherwise.
    if "saved" not in data and (c.custom_name or c.notes or c.starred) and not c.saved:
        c.saved = True
        fields.append("saved")
    if fields:
        c.save(update_fields=fields)
    return c


def remove(c: Correspondent) -> None:
    """Take someone out of contacts and suggestions. The history counts stay (the phishing and
    spam rules need to know you have written to them), so the row is hidden, not deleted."""
    c.custom_name, c.notes, c.starred, c.saved, c.hidden = "", "", False, False, True
    c.save(update_fields=["custom_name", "notes", "starred", "saved", "hidden"])
    ContactPhoto.objects.filter(address=c.address, source="upload").delete()
