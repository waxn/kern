"""The private mail chat (mail/ai_chat.py) and the calendar (mail/events.py)."""
import json

import pytest

from mail import private_ai
from mail.models import Event, Message

pytestmark = pytest.mark.django_db


def model(monkeypatch, replies):
    """Stand in for the private model: each call returns the next reply (a dict message)."""
    calls = []

    def fake(c, path, payload, timeout, kind="other"):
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
    assert {t["function"]["name"] for t in calls[0]["tools"]} == {"search_mail", "read_email_thread", "list_events", "list_tasks"}


def tool_call(i, query):
    return {"content": "", "tool_calls": [{"id": str(i), "function": {"name": "search_mail",
                                                                      "arguments": json.dumps({"query": query})}}]}


def test_chat_still_answers_after_the_search_rounds_run_out(loaded, api, monkeypatch):
    """The bug that showed only emails: the model kept searching, so no answer was ever written."""
    from mail import ai_chat

    subject = Message.objects.first().subject
    replies = [tool_call(i, subject) for i in range(ai_chat.MAX_STEPS)] + [{"content": "Sam wants the invoice by Friday."}]
    calls = model(monkeypatch, replies)
    r = api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "what does Sam want?"}]})
    data = r.json()
    assert data["reply"] == "Sam wants the invoice by Friday."
    assert "tools" in calls[0] and "tools" not in calls[-1]  # the last call asks for the answer, with no tools
    assert calls[-1]["messages"][-1]["role"] == "user"
    assert len(data["steps"]) == ai_chat.MAX_STEPS and data["steps"][0]["label"].startswith("Searched mail")
    assert data["sources"]


def test_chat_asks_again_when_the_answer_is_empty(loaded, api, monkeypatch):
    """A reasoning model that used its whole token budget thinking sends back no content at all."""
    calls = model(monkeypatch, [{"content": "", "reasoning_content": "hmm, let me think"}, {"content": "It is Tuesday."}])
    data = api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "when?"}]}).json()
    assert data["reply"] == "It is Tuesday." and data["thinking"] == "hmm, let me think"
    assert len(calls) == 2 and calls[0]["max_tokens"] >= private_ai.DEFAULT_TOKENS


def test_chat_keeps_thinking_out_of_the_answer(loaded, api, monkeypatch):
    model(monkeypatch, [{"content": "<think>first I check</think>The answer is 4."}])
    data = api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "2+2"}]}).json()
    assert data["reply"] == "The answer is 4." and data["thinking"] == "first I check"


def test_split_message_shapes():
    from mail.ai_chat import split_message

    assert split_message({"content": "a", "reasoning": "r"}) == ("a", "r")
    assert split_message({"content": "t</think>done"}) == ("done", "t")  # opening tag swallowed by the template
    assert split_message({"content": "ok<think>cut off"}) == ("ok", "cut off")
    assert split_message({"content": [{"type": "text", "text": "x"}]}) == ("x", "")


def test_chat_lists_tasks(loaded, api, monkeypatch):
    from notes.models import Task

    Task.objects.create(title="Pay rent", due="2026-12-12")
    calls = model(monkeypatch, [
        {"content": "", "tool_calls": [{"id": "1", "function": {"name": "list_tasks", "arguments": "{}"}}]},
        {"content": "Pay rent on the 12th."}])
    data = api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "what is due?"}]}).json()
    assert data["reply"] == "Pay rent on the 12th." and data["steps"][0]["detail"] == "1 open"
    assert "Pay rent" in calls[1]["messages"][-1]["content"]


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


# --- saved Ask mail chats and the line under each reply -------------------------------------

def priced(monkeypatch, replies):
    """Like model(), with OpenRouter-style usage (tokens written, price) on each answer."""
    calls = []

    def fake(c, path, payload, timeout, kind="other"):
        calls.append(payload)
        return {"choices": [{"message": replies.pop(0)}], "usage": {"completion_tokens": 40, "cost": 0.0021}}

    private_ai._save({"base_url": "http://localhost:1/v1", "model": "m"})
    monkeypatch.setattr(private_ai, "_request", fake)
    return calls


def test_saved_chat_keeps_both_turns_and_sends_the_history(loaded, api, monkeypatch):
    from mail.models import MailChat

    calls = priced(monkeypatch, [{"content": "First answer."}, {"content": "Second answer."}])
    r = api.post("/api/ai/chat", {"chat": None, "text": "  What came in today?  "}).json()
    assert r["reply"] == "First answer." and r["chat"]["title"] == "What came in today?"
    assert r["tokens"] == 40 and r["cost"] == pytest.approx(0.0021) and r["tps"] > 0 and r["at"]
    cid = r["chat"]["id"]
    r2 = api.post("/api/ai/chat", {"chat": cid, "text": "And yesterday?"}).json()
    sent = [m["content"] for m in calls[1]["messages"] if m["role"] in ("user", "assistant")]
    assert sent == ["What came in today?", "First answer.", "And yesterday?"]
    msgs = r2["chat"]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[3]["content"] == "Second answer." and msgs[3]["cost"] == pytest.approx(0.0021) and msgs[0]["at"]
    assert MailChat.objects.count() == 1
    listed = api.get("/api/ai/chats").json()
    assert [c["id"] for c in listed] == [cid]
    assert api.get(f"/api/ai/chats/{cid}").json()["messages"] == msgs
    assert api.delete(f"/api/ai/chats/{cid}").status_code == 200
    assert api.get("/api/ai/chats").json() == [] and api.get(f"/api/ai/chats/{cid}").status_code == 404
    assert api.post("/api/ai/chat", {"chat": cid, "text": "hi"}).status_code == 404


def test_failed_turn_saves_nothing(loaded, api, monkeypatch):
    from mail import ai_chat
    from mail.models import MailChat

    model(monkeypatch, [])
    assert ai_chat._lock.acquire(blocking=False)
    try:
        assert api.post("/api/ai/chat", {"chat": None, "text": "hi"}).status_code == 409
    finally:
        ai_chat._lock.release()
    private_ai._save({})
    assert api.post("/api/ai/chat", {"chat": None, "text": "hi"}).status_code == 503
    assert MailChat.objects.count() == 0


def test_old_shape_still_saves_nothing_and_local_models_have_no_price(loaded, api, monkeypatch):
    from mail.models import MailChat

    model(monkeypatch, [{"content": "ok"}])
    r = api.post("/api/ai/chat", {"messages": [{"role": "user", "content": "hi"}]}).json()
    assert r["reply"] == "ok" and r["cost"] is None and r["tokens"] is None and r["tps"] is None and "chat" not in r
    assert MailChat.objects.count() == 0
