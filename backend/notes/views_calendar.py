"""The calendar in Notes: events and dated tasks in one place.

Events live in the mail app's tables (mail/calendar_events.py does the validating and the repeats) but
are served here too, so the calendar works for someone who has no mail account or whose server has
mail turned off. Tasks come straight from the task list: a task shows on the day it is due.
"""
import datetime as dt

from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import tasks
from .clock import user_tz
from .models import Task
from .views import bad

MAX_DAYS = 100


def _day(value, name):
    try:
        return dt.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        raise ValueError(f"{name} must be a date like 2026-12-31.") from None


def _midnight(d: dt.date) -> dt.datetime:
    return dt.datetime.combine(d, dt.time(), tzinfo=user_tz())


@api_view(["GET"])
def calendar(request):
    """Everything between two days (the end day is not included): ?from=2026-12-01&to=2027-01-01."""
    from mail import calendar_events as ev

    try:
        lo, hi = _day(request.query_params.get("from"), "from"), _day(request.query_params.get("to"), "to")
    except ValueError as e:
        return bad(str(e))
    if hi <= lo or (hi - lo).days > MAX_DAYS:
        return bad("Ask for at most about three months at a time.")
    events = ev.between(_midnight(lo), _midnight(hi))
    rows = (Task.objects.exclude(document__trashed_at__isnull=False).prefetch_related("tags")
            .filter(due__gte=lo, due__lt=hi).order_by("due", "done", "-priority", "position")[:500])
    return Response({"events": events, "tasks": [tasks.task_json(t) for t in rows]})


@api_view(["POST"])
def event_create(request):
    from mail import calendar_events as ev
    from mail.models import Event

    try:
        e = ev.apply(Event(start=timezone.now()), {"title": "", **(request.data or {})})
    except ev.EventError as err:
        return bad(str(err))
    e.save()
    return Response(ev._json(e, e.start), status=201)


@api_view(["PATCH", "DELETE"])
def event_detail(request, pk: int):
    from mail import calendar_events as ev
    from mail.models import Event

    e = Event.objects.filter(pk=pk).first()
    if not e:
        return Response({"error": "not_found"}, status=404)
    if request.method == "DELETE":
        e.delete()
        return Response({"ok": True})
    try:
        ev.apply(e, request.data or {})
    except ev.EventError as err:
        return bad(str(err))
    e.save()
    return Response(ev._json(e, e.start))
