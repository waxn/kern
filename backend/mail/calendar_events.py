"""Calendar events: validation, serialising and expanding repeats inside a window."""
from __future__ import annotations

import datetime as dt

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from notes.tasks import shift

from .models import Event

MAX_OCCURRENCES = 500
FREQS = {"day", "week", "month", "year"}


class EventError(ValueError):
    pass


def _dt(value, name):
    if isinstance(value, str):
        d = parse_datetime(value.strip())
        if d is None:
            try:
                d = dt.datetime.combine(dt.date.fromisoformat(value.strip()), dt.time())
            except ValueError:
                d = None
    else:
        d = None
    if d is None:
        raise EventError(f"{name} must be an ISO date and time.")
    return timezone.make_aware(d) if timezone.is_naive(d) else d


def clean_recurrence(r):
    if not r:
        return None
    if not isinstance(r, dict) or r.get("freq") not in FREQS:
        raise EventError("Repeat must be day, week, month or year.")
    try:
        n = int(r.get("interval") or 1)
    except (TypeError, ValueError):
        raise EventError("Repeat interval must be a number.") from None
    return {"freq": r["freq"], "interval": max(1, min(n, 365))}


def apply(e: Event, data: dict) -> Event:
    if "title" in data:
        e.title = str(data["title"] or "").strip()[:300]
    if not e.title:
        raise EventError("An event needs a title.")
    if "start" in data:
        e.start = _dt(data["start"], "start")
    if "end" in data:
        e.end = _dt(data["end"], "end") if data["end"] else None
    if "all_day" in data:
        e.all_day = bool(data["all_day"])
    if "location" in data:
        e.location = str(data["location"] or "")[:300]
    if "notes" in data:
        e.notes = str(data["notes"] or "")[:5000]
    if "recurrence" in data:
        e.recurrence = clean_recurrence(data["recurrence"])
    if "message_key" in data:
        e.message_key = str(data["message_key"] or "")[:500]
    if e.end and e.end < e.start:
        raise EventError("An event can't end before it starts.")
    return e


def _json(e: Event, start: dt.datetime) -> dict:
    end = e.end + (start - e.start) if e.end else None
    return {"id": e.id, "title": e.title, "start": e.start.isoformat(), "end": e.end.isoformat() if e.end else None,
            "all_day": e.all_day, "location": e.location, "notes": e.notes, "recurrence": e.recurrence,
            "message_key": e.message_key, "occurrence_start": start.isoformat(),
            "occurrence_end": end.isoformat() if end else None}


def between(lo: dt.datetime, hi: dt.datetime) -> list[dict]:
    """Every occurrence starting in [lo, hi). Only repeating events starting before hi are scanned."""
    out = []
    for e in Event.objects.filter(start__lt=hi, recurrence__isnull=False):
        tz = timezone.get_current_timezone()
        cur, n = e.start, 0
        while cur < hi and n < MAX_OCCURRENCES:
            if cur >= lo:
                out.append(_json(e, cur))
            local = shift(timezone.localtime(cur, tz).date(), e.recurrence)
            cur = timezone.make_aware(dt.datetime.combine(local, timezone.localtime(e.start, tz).time()), tz)
            n += 1
    for e in Event.objects.filter(start__gte=lo, start__lt=hi, recurrence__isnull=True):
        out.append(_json(e, e.start))
    # a one-off event that began earlier but is still running inside the window
    for e in Event.objects.filter(start__lt=lo, end__gt=lo, recurrence__isnull=True):
        out.append(_json(e, e.start))
    out.sort(key=lambda x: (x["occurrence_start"], x["id"]))
    return out
