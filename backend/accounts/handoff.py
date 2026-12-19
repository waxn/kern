"""Sign in once, on the home address, and be signed in on Kern's other addresses (accounts/site.py).

SECURITY (read carefully):
* Every address keeps its own session cookie, host-only (``__Host-kern_sid`` over HTTPS, see
  kern/settings.py). There is never a cookie for the parent domain: the apps address would receive it,
  and an app's server code could replay it.
* Another address with no session sends the browser to its own ``/api/auth/start?next=``, which sets a
  random ``state`` in a short-lived cookie on that address and goes on to
  ``<home>/api/auth/handoff?to=<surface>&state=…&next=``.
  If the home session is valid, a ticket is made: 32 random bytes, stored only as a SHA-256 hash, valid
  for 60 seconds, good once, bound to that user and that one surface. The browser is sent to
  ``<that address>/api/auth/accept?ticket=…``, which uses it up and starts that address's own session,
  but only if the browser still holds the matching ``state`` cookie. A ticket made for someone else's
  account therefore can't be planted in your browser with a link (sign-in CSRF).
* Where tickets go is never taken from the request: only the saved addresses, so this can't redirect
  anywhere else. ``next`` must be a path on the target address.
* The new session inherits the home session's two-factor mark (accounts/totp.py), so mail still needs
  a sign-in that passed the second step, and its sign-in family: signing out on any address signs this
  browser out on all of them (``sign_out_family``).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets

from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from . import site, totp
from .models import HandoffTicket

TTL = dt.timedelta(seconds=60)
FAMILY_KEY = "kern_family"
STATE_COOKIE = "kern_handoff"
STATE_RE = re.compile(r"^[A-Za-z0-9_-]{32,100}$")
_NEXT = re.compile(r"^/(?!/)[^\\\x00-\x1f]*$")


def _hash(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


def family(request) -> str:
    """This browser's sign-in family (made on first use)."""
    f = request.session.get(FAMILY_KEY)
    if not f:
        f = secrets.token_hex(16)
        request.session[FAMILY_KEY] = f
    return f


def safe_next(nxt) -> str:
    nxt = str(nxt or "")
    return nxt if _NEXT.match(nxt) and len(nxt) <= 2000 else "/"


def new_state() -> str:
    return secrets.token_urlsafe(32)


def issue(request, surface: str, state: str) -> str:
    """A ticket for ``surface`` for the user signed in on this request, bound to the browser's ``state``."""
    ticket = secrets.token_urlsafe(32)
    HandoffTicket.objects.create(token_hash=_hash(ticket), user=request.user, surface=surface,
                                 family=family(request), two_factor=totp.session_verified(request),
                                 state_hash=_hash(state), expires=timezone.now() + TTL)
    return ticket


def redeem(ticket: str, surface: str, state: str) -> HandoffTicket | None:
    """The ticket's record if it is real, unexpired, for this surface, made for this browser (``state``)
    and unused (and it is now used)."""
    if not ticket or len(ticket) > 100 or not STATE_RE.match(state or ""):
        return None
    with transaction.atomic():
        t = HandoffTicket.objects.select_related("user").filter(token_hash=_hash(ticket)).first()
        if t is None:
            return None
        t.delete()  # good once, whatever happens next
    from django.utils.crypto import constant_time_compare

    if (t.expires < timezone.now() or t.surface != surface or not t.user.is_active
            or not constant_time_compare(t.state_hash, _hash(state))):
        return None
    return t


def target(surface: str) -> str | None:
    """The saved address a ticket for ``surface`` may be sent to."""
    if surface not in ("notes", "mail", "apps"):
        return None
    return site.addresses().get(surface) or None


def sign_out_family(request) -> int:
    """End every session of this browser's sign-in family, on every address."""
    f = request.session.get(FAMILY_KEY)
    if not f:
        return 0
    n = 0
    for s in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        try:
            if s.get_decoded().get(FAMILY_KEY) == f:
                s.delete()
                n += 1
        except Exception:
            continue
    return n


def purge(now=None) -> int:
    return HandoffTicket.objects.filter(expires__lt=now or timezone.now()).delete()[0]
