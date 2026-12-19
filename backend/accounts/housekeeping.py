"""Periodic cleanup of the shared database: expired sessions and old sign-in counters.

Neither ever shrinks on its own: every failed sign-in with a new username or address adds a
throttle row, and Django keeps expired sessions until ``clearsessions`` runs. ``run()`` is called
once at boot (kern_boot) and then every few hours by a daemon thread in each web process
(kern/wsgi.py, next to the bookmark monitor). Two workers doing it at once is harmless.
"""
from __future__ import annotations

import logging
import threading
import time

from django.contrib.sessions.models import Session
from django.db import close_old_connections
from django.utils import timezone

from kern import tenancy

from . import throttle

log = logging.getLogger(__name__)

INTERVAL = 6 * 60 * 60  # seconds between passes
_started = False
_start_lock = threading.Lock()


def run() -> dict:
    """One pass. Returns how many rows went: {"sessions": n, "throttle": n}."""
    now = timezone.now()
    sessions = Session.objects.filter(expire_date__lt=now).delete()[0]
    counters = throttle.purge_stale(now)
    from . import handoff

    handoff.purge(now)
    if sessions or counters:
        log.info("housekeeping: removed %s expired sessions and %s old sign-in counters", sessions, counters)
    return {"sessions": sessions, "throttle": counters}


def start() -> None:
    """Run ``run()`` every INTERVAL seconds in a daemon thread of this process (once)."""
    global _started
    if tenancy.testing():
        return
    with _start_lock:
        if _started:
            return
        _started = True

    def loop():
        while True:
            time.sleep(INTERVAL)
            try:
                run()
            except Exception:
                log.exception("housekeeping pass failed")
            finally:
                close_old_connections()

    threading.Thread(target=loop, name="kern-housekeeping", daemon=True).start()
