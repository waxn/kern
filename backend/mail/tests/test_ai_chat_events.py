"""The private mail chat (mail/ai_chat.py) and the calendar (mail/events.py)."""
import json

import pytest

from mail import private_ai
from mail.models import Event, Message

pytestmark = pytest.mark.django_db


def model(monkeypatch, replies):
    """Stand in for the private model: each call returns the next reply (a dict message)."""
    calls = []

    def fake(c, path, payload, timeout):
        calls.append(payload)
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return {"choices": [{"message": r}]}

    private_ai._save({"base_url": "http://localhost:1/v1", "model": "m"})
    monkeypatch.setattr(private_ai, "_request", fake)
    return calls


def test_chat_searches_and_stores_nothing(loaded, api, monkeypatch):
    from notes.models import Chat

    subject = Message.objects.first().subject
    calls = model(monkeypatch, [
        {"content": "", "tool_calls": [{"id": "1", "function": {"name": "search_mail",
                                                                 "arguments": json.dumps({"query": subject})}}]},
        {"content": "Found it."}])
    r = api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "find it"}]})
    assert r.status_code == 200, r.content
    data = r.json()
    assert data["reply"] == "Found it." and data["sources"] and data["local"] is True
    assert Chat.objects.count() == 0
    assert {t["function"]["name"] for t in calls[0]["tools"]} == {"search_mail", "read_email_thread", "list_events"}


def test_chat_rejects_bad_history(loaded, api, monkeypatch):
    model(monkeypatch, [])
    for bad in ([], [{"role": "system", "content": "x"}], [{"role": "assistant", "content": "x"}], "hi"):
        assert api.post("/api/ai/chat", {"messages": bad}).status_code == 400


def test_chat_falls_back_without_tool_support(loaded, api, monkeypatch):
    model(monkeypatch, [private_ai.PrivateAIError("The private model answered with an error (400).")])
    monkeypatch.setattr(private_ai, "complete", lambda s, p, **k: "plain answer")
    r = api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "lunch"}]})
    assert r.status_code == 200 and r.json()["reply"] == "plain answer"


def test_chat_needs_a_model(loaded, api):
    private_ai._save({})
    assert api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "hi"}]}).status_code == 503


def test_chat_busy(loaded, api, monkeypatch):
    from mail import ai_chat

    model(monkeypatch, [])
    assert ai_chat._lock.acquire(blocking=False)
    try:
        assert api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "hi"}]}).status_code == 409
    finally:
        ai_chat._lock.release()


def test_events_crud_and_window(api):
    r = api.post("/api/events", {"title": "Dentist", "start": "2026-12-10T09:00:00Z", "end": "2026-12-10T10:00:00Z"})
    assert r.status_code == 200
    eid = r.json()["id"]
    got = api.get("/api/events", **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}).json()
    assert [e["title"] for e in got] == ["Dentist"]
    assert api.get("/api/events", **{"from": "2027-01-01T00:00:00Z", "to": "2027-01-31T00:00:00Z"}).json() == []
    assert api.patch(f"/api/events/{eid}", {"title": "Dentist 2"}).json()["title"] == "Dentist 2"
    assert api.delete(f"/api/events/{eid}").status_code == 200
    assert Event.objects.count() == 0


def test_events_validation(api):
    assert api.post("/api/events", {"title": "", "start": "2026-12-10T09:00:00Z"}).status_code == 400
    assert api.post("/api/events", {"title": "x", "start": "nope"}).status_code == 400
    assert api.post("/api/events", {"title": "x", "start": "2026-12-10T09:00:00Z",
                                    "end": "2026-12-09T09:00:00Z"}).status_code == 400
    assert api.get("/api/events", **{"from": "2026-01-01", "to": "2027-12-31"}).status_code == 400


def test_recurring_event_expands_in_window(api):
    api.post("/api/events", {"title": "Standup", "start": "2026-12-01T09:00:00Z",
                             "recurrence": {"freq": "week", "interval": 1}})
    got = api.get("/api/events", **{"from": "2026-12-08T00:00:00Z", "to": "2026-12-23T00:00:00Z"}).json()
    assert [e["occurrence_start"][:10] for e in got] == ["2026-12-08", "2026-12-15", "2026-12-22"]
