"""Answers that arrive as they are written: a chat turn runs in a thread and its events go out as
server-sent events (``data: {json}`` lines) on one response.

The work runs as the signed-in user (tenancy.spawn) and is not tied to the request: if the browser goes
away, the turn still finishes and saves, as it did before answers streamed. The page reads the events
with fetch (frontend ``streamPost``). Event types are up to the caller; the last one is always
``{"type": "done", ...}`` with what the plain endpoint would have returned, or
``{"type": "error", "message", "status"}``.
"""

from __future__ import annotations

import json
import logging
import queue

from django.db import connections
from django.http import StreamingHttpResponse

from . import tenancy

log = logging.getLogger(__name__)

KEEPALIVE = 15  # seconds between comments while the model is quiet, so no proxy closes the stream


def _event(ev: dict) -> str:
    return "data: " + json.dumps(ev, ensure_ascii=False, default=str) + "\n\n"


def respond(work, errors: tuple = ()) -> StreamingHttpResponse:
    """Run ``work(emit)`` and stream what it emits, then its result as the "done" event. ``errors`` are
    the exception types whose message is meant for the user (with a ``status`` attribute, or 502)."""
    q: queue.Queue = queue.Queue()

    def run():
        try:
            q.put({"type": "done", **(work(q.put) or {})})
        except errors as e:
            q.put({"type": "error", "message": str(e), "status": getattr(e, "status", 502)})
        except Exception:  # noqa: BLE001 - the page must hear that it failed
            log.exception("streamed turn failed")
            q.put({"type": "error", "message": "Something went wrong. Try again.", "status": 500})
        finally:
            q.put(None)
            if not tenancy.testing():
                connections.close_all()  # this thread's own connections

    if tenancy.testing():
        run()  # tests: the same thread and transaction, so the test's data is visible
    else:
        tenancy.spawn(run)

    def events():
        yield ":" + " " * 2048 + "\n\n"  # a first chunk big enough to get past any buffering on the way
        while True:
            try:
                ev = q.get(timeout=KEEPALIVE)
            except queue.Empty:
                yield ": still working\n\n"
                continue
            if ev is None:
                return
            yield _event(ev)

    r = StreamingHttpResponse(events(), content_type="text/event-stream; charset=utf-8")
    r["Cache-Control"] = "no-cache, no-transform"
    r["X-Accel-Buffering"] = "no"
    return r


def read(response) -> list[dict]:
    """The events of a streamed response (for tests)."""
    body = b"".join(response.streaming_content).decode()
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
