"""The home page (the home address, or "/" on a single address): web search through Kern's own SearXNG,
today's tasks and events, mail at a glance and the weather.

Every answer is built here, so the browser only ever talks to Kern: SearXNG has no published port, and
the weather service learns a place, never who asked.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.http import JsonResponse
from rest_framework.decorators import api_view
from rest_framework.response import Response

from notes.clock import user_today, user_tz
from notes.models import Setting

UA = {"User-Agent": "Kern (self-hosted)"}
CATEGORIES = {"general", "images", "news", "videos", "it", "science", "map", "music"}
WEATHER_KEY = "home_place"  # the user's own setting: {"name", "lat", "lon", "tz"}
_weather: dict[tuple, tuple[float, dict]] = {}
_weather_lock = threading.Lock()


def bad(detail: str, status: int = 400):
    return Response({"detail": detail}, status=status)


def _clean_url(u) -> str | None:
    """Only http(s) links reach the page (never javascript: or data:)."""
    if not isinstance(u, str) or len(u) > 2000:
        return None
    p = urlsplit(u)
    return u if p.scheme in ("http", "https") and p.netloc else None


@api_view(["GET"])
def search(request):
    q = str(request.GET.get("q") or "").strip()[:400]
    if not q:
        return Response({"results": [], "suggestions": [], "answers": []})
    category = request.GET.get("category") or "general"
    if category not in CATEGORIES:
        category = "general"
    try:
        page = max(1, min(int(request.GET.get("page") or 1), 20))
    except ValueError:
        page = 1
    params = {"q": q, "format": "json", "pageno": page, "categories": category, "safesearch": 1,
              "language": str(request.GET.get("lang") or "auto")[:12]}
    try:
        r = requests.get(settings.KERN_SEARXNG_URL.rstrip("/") + "/search", params=params, headers=UA, timeout=12)
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError):
        return bad("Search isn't answering. Is the searxng service running? (docker compose ps)", 502)
    results = []
    for x in (data.get("results") or [])[:30]:
        url = _clean_url(x.get("url"))
        if not url:
            continue
        results.append({
            "url": url, "title": str(x.get("title") or url)[:300], "content": str(x.get("content") or "")[:600],
            "engine": str(x.get("engine") or "")[:40], "published": str(x.get("publishedDate") or "")[:40] or None,
            "thumbnail": _clean_url(x.get("thumbnail_src") or x.get("thumbnail") or x.get("img_src")),
        })
    answers = [str(a.get("answer") if isinstance(a, dict) else a)[:600] for a in (data.get("answers") or [])[:3]]
    return Response({"results": results, "answers": [a for a in answers if a],
                     "suggestions": [str(s)[:120] for s in (data.get("suggestions") or [])[:8]],
                     "infobox": _infobox(data.get("infoboxes") or [])})


def _infobox(boxes):
    if not boxes or not isinstance(boxes[0], dict):
        return None
    b = boxes[0]
    return {"title": str(b.get("infobox") or "")[:200], "content": str(b.get("content") or "")[:1200],
            "url": _clean_url((b.get("urls") or [{}])[0].get("url") if b.get("urls") else None),
            "image": _clean_url(b.get("img_src"))}


@api_view(["GET"])
def today(request):
    """Today's open tasks (including overdue ones) and today's events."""
    from notes.models import Task
    from notes.tasks import task_json

    day = user_today()
    tasks = (Task.objects.filter(done=False, due__lte=day).exclude(document__trashed_at__isnull=False)
             .prefetch_related("tags").order_by("due", "-priority", "position")[:30])
    events = []
    if _mail_usable(request):
        from mail import calendar_events as ev

        tz = user_tz()
        lo = dt.datetime.combine(day, dt.time.min, tz)
        try:
            events = ev.between(lo, lo + dt.timedelta(days=1))[:30]
        except Exception:  # noqa: BLE001 - the calendar lives in mail; a hiccup there must not empty Home
            events = []
    return Response({"date": day.isoformat(), "tasks": [task_json(t) for t in tasks], "events": events})


@api_view(["POST"])
def task_done(request, pk):
    """Tick a task off (or back on) from the home page."""
    from kern import tenancy
    from notes import tasks
    from notes.models import Task
    from notes.views import as_uuid

    t = Task.objects.filter(id=as_uuid(pk)).first()
    if not t:
        return bad("That task isn't there any more.", 404)
    with tenancy.atomic():
        tasks.set_done(t, bool((request.data or {}).get("done", True)))
        tasks.index_task(t)
    return Response(tasks.task_json(t))


def _mail_usable(request) -> bool:
    from accounts import totp

    return bool(totp.enabled(request.user) and totp.session_verified(request))


@api_view(["GET"])
def mail(request):
    """Mail at a glance: counts, senders and subjects, never a message's text. Same rule as Mail itself:
    a session that passed two-factor sign-in (mail/api/guard.py)."""
    from accounts import totp
    from mail.api import views as mail_views

    if not totp.enabled(request.user):
        return Response({"connected": False, "needs": "2fa"})
    if not totp.session_verified(request):
        return Response({"connected": False, "needs": "2fa_session"})
    r = mail_views.today(request._request)
    return r if isinstance(r, JsonResponse) else Response(r)


@api_view(["GET", "PUT"])
def weather(request):
    """The weather where the user said (Open-Meteo, no account needed), cached for 15 minutes."""
    if request.method == "PUT":
        name = str((request.data or {}).get("place") or "").strip()[:120]
        if not name:
            Setting.objects.filter(key=WEATHER_KEY).delete()
            return Response({"place": None})
        try:
            r = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                             params={"name": name, "count": 1, "format": "json"}, headers=UA, timeout=10)
            r.raise_for_status()
            hit = (r.json().get("results") or [None])[0]
        except (requests.RequestException, ValueError):
            return bad("The weather service isn't answering. Try again in a moment.", 502)
        if not hit:
            return bad(f"No place called “{name}” was found.")
        place = {"name": ", ".join(x for x in (hit.get("name"), hit.get("admin1"), hit.get("country_code")) if x)[:160],
                 "lat": round(float(hit["latitude"]), 3), "lon": round(float(hit["longitude"]), 3),
                 "tz": str(hit.get("timezone") or "auto")[:64]}
        Setting.objects.update_or_create(key=WEATHER_KEY, defaults={"value": place})
    place = Setting.objects.filter(key=WEATHER_KEY).values_list("value", flat=True).first()
    if not isinstance(place, dict) or "lat" not in place:
        return Response({"place": None})
    key = (place["lat"], place["lon"])
    with _weather_lock:
        hit = _weather.get(key)
    if hit and time.monotonic() - hit[0] < 900:
        return Response({"place": place, **hit[1]})
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", headers=UA, timeout=10, params={
            "latitude": place["lat"], "longitude": place["lon"], "timezone": place.get("tz") or "auto",
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "forecast_days": 5,
        })
        r.raise_for_status()
        d = r.json()
    except (requests.RequestException, ValueError):
        if hit:
            return Response({"place": place, **hit[1], "stale": True})
        return bad("The weather service isn't answering. Try again in a moment.", 502)
    cur, daily = d.get("current") or {}, d.get("daily") or {}
    out = {
        "current": {"temp": cur.get("temperature_2m"), "feels": cur.get("apparent_temperature"),
                    "code": cur.get("weather_code"), "wind": cur.get("wind_speed_10m"), "day": bool(cur.get("is_day", 1))},
        "days": [{"date": day, "code": c, "max": hi, "min": lo, "rain": p} for day, c, hi, lo, p in zip(
            daily.get("time") or [], daily.get("weather_code") or [], daily.get("temperature_2m_max") or [],
            daily.get("temperature_2m_min") or [], daily.get("precipitation_probability_max") or [])],
        "units": {"temp": (d.get("current_units") or {}).get("temperature_2m", "°C"),
                  "wind": (d.get("current_units") or {}).get("wind_speed_10m", "km/h")},
    }
    with _weather_lock:
        _weather[key] = (time.monotonic(), out)
    return Response({"place": place, **out})
