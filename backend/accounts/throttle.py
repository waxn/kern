"""Slow down password guessing: too many attempts lock a key (a username, an address, ...) for a while.

Two ways to count:

* ``hit(...)`` counts an attempt *before* the password is checked and refuses it once a key is
  over its limit. Concurrent requests are serialized by the transaction (SQLite takes the write
  lock at BEGIN, see ``transaction_mode`` in settings), so a burst of parallel guesses cannot all
  get past the check before any of them is counted. Give back an attempt that turned out to be
  right with ``refund`` or ``clear``.
* ``fail(key, limit)`` counts a failure after the fact (git and SSH sign-in use it).
"""
import datetime as dt
import ipaddress

from django.db import transaction
from django.utils import timezone

from .models import Throttle

WINDOW = dt.timedelta(minutes=15)
LOCK = dt.timedelta(minutes=15)


def _trusted_hop(addr: str) -> bool:
    """A private or loopback peer: the web container (Caddy) or a proxy on the same network."""
    if addr == "?":  # no address at all: a local socket
        return True
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def client_ip(request) -> str:
    addr = request.META.get("REMOTE_ADDR", "") or "?"
    fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
    # The web container (Caddy) sets this header to the real client (docs: KERN_TRUSTED_PROXIES).
    # Only trust it from a private/loopback hop, never from a client talking to us directly. The
    # right-most entry is the one the hop we trust added itself; anything left of it came from the
    # client and could be made up.
    if fwd and _trusted_hop(addr):
        last = fwd.split(",")[-1].strip()
        try:
            return str(ipaddress.ip_address(last))[:64]
        except ValueError:
            pass
    return addr[:64]


def _seconds(delta: dt.timedelta) -> int:
    return int(delta.total_seconds()) + 1


def locked(key: str) -> int:
    """Seconds left on a lock, or 0."""
    t = Throttle.objects.filter(key=key).first()
    now = timezone.now()
    if t and t.locked_until and t.locked_until > now:
        return _seconds(t.locked_until - now)
    return 0


def hit(*limits: tuple[str, int]) -> int:
    """Count one attempt against every (key, limit). Returns 0 when the attempt may go ahead, or
    the seconds to wait when any key is locked or already at its limit (then nothing is counted,
    and a key at its limit becomes locked)."""
    now = timezone.now()
    wait = 0
    with transaction.atomic():
        rows = []
        for key, limit in limits:
            t, _ = Throttle.objects.select_for_update().get_or_create(key=key, defaults={"window_start": now})
            if t.locked_until and t.locked_until > now:
                wait = max(wait, _seconds(t.locked_until - now))
                continue
            if now - t.window_start > WINDOW:
                t.count, t.window_start, t.locked_until = 0, now, None
            if t.count >= limit:
                t.count, t.window_start, t.locked_until = 0, now, now + LOCK
                t.save()
                wait = max(wait, _seconds(LOCK))
                continue
            rows.append(t)
        if wait:
            return wait
        for t in rows:
            t.count += 1
            t.save()
    return 0


def refund(*keys: str) -> None:
    """Give back one attempt counted by ``hit`` (it turned out to be right)."""
    with transaction.atomic():
        for key in keys:
            t = Throttle.objects.select_for_update().filter(key=key).first()
            if t and t.count > 0:
                t.count -= 1
                t.save(update_fields=["count"])


def fail(key: str, limit: int) -> None:
    """Count a failure; the limit-th failure in a window locks the key."""
    now = timezone.now()
    with transaction.atomic():
        t, _ = Throttle.objects.select_for_update().get_or_create(key=key, defaults={"window_start": now})
        if now - t.window_start > WINDOW:
            t.count, t.window_start, t.locked_until = 0, now, None
        t.count += 1
        if t.count >= limit:
            t.locked_until = now + LOCK
            t.count = 0
            t.window_start = now
        t.save()


def clear(key: str) -> None:
    Throttle.objects.filter(key=key).delete()


def purge_stale(now=None) -> int:
    """Delete counters whose window and lock are both over (housekeeping). Returns how many."""
    now = now or timezone.now()
    stale = Throttle.objects.filter(window_start__lt=now - WINDOW).exclude(locked_until__gt=now)
    return stale.delete()[0]


def unlock_login(username: str) -> int:
    """Remove every sign-in lock and counter of a username (from all addresses). Returns how many."""
    name = username.lower()
    return Throttle.objects.filter(key__in=[f"login:u:{name}"]).delete()[0] + \
        Throttle.objects.filter(key__startswith=f"login:u:{name}:").delete()[0]
