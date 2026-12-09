"""A message I send to someone whose mail forwards back to me comes back as a second copy.

The conversation shows my Sent copy once. The returned copy is not displayed, not counted as unread,
not counted as new mail, and does not put the conversation in the Inbox. Nothing is deleted.
Everything here goes through the real sync (server.deliver + engine.sync_all), not hand-made rows.
"""

from datetime import datetime, timezone
from email.utils import format_datetime

import pytest

from mail import events
from mail.models import Folder, FolderRole, Message, Thread, ThreadFolder
from mail.testing import corpus
from mail.threads import rebuild_thread_index

pytestmark = pytest.mark.django_db

ME = corpus.ME
BOB = "Bob Example <bob@friends.test>"
SENT_AT = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
SUBJECT = "Lisbon in May"
BODY = "Shall we go to Lisbon in May?"


def hdr(d):
    return format_datetime(d)


def sent_mail(msgid="<fwd1@manifest.test>", subject=SUBJECT, body=BODY, to=BOB, date=SENT_AT):
    return corpus.msg([("From", f"Test Me <{ME}>"), ("To", to), ("Subject", subject), ("Date", hdr(date)),
                       ("Message-ID", msgid)], body, auth=None)


def returned_copy(msgid="<fwd1@manifest.test>", subject=SUBJECT, body=BODY, to=BOB, date=SENT_AT):
    """What a forwarder hands back: the same text, plus a header the forwarder added (so the bytes differ)."""
    return corpus.msg([("From", f"Test Me <{ME}>"), ("To", to), ("Subject", subject), ("Date", hdr(date)),
                       ("Message-ID", msgid), ("X-Forwarded-For", "relay.example.test")], body)


def reply_from_bob(body="Great, May works for me.", irt="<fwd1@manifest.test>"):
    return corpus.msg([("From", BOB), ("To", ME), ("Subject", f"Re: {SUBJECT}"),
                       ("Date", hdr(datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc))),
                       ("Message-ID", "<bob-reply-1@friends.test>"), ("In-Reply-To", irt),
                       ("References", irt)], body)


def folder(role: str) -> Folder:
    return Folder.objects.get(role=role)


def deliver(server, engine, sent=None, inbox=(), order="sent_first"):
    """Deliver mail and sync. `sent_first`: the Sent copy is synced before the returned copy (the usual
    order). `inbox_first`: sync_all reads the Inbox first, so the returned copy arrives before its original."""
    if order == "sent_first":
        if sent is not None:
            server.deliver("Sent", sent, ["\\Seen"], SENT_AT)
        engine.sync_all()
        for raw in inbox:
            server.deliver("INBOX", raw, [], SENT_AT)
        engine.sync_all()
    else:
        for raw in inbox:
            server.deliver("INBOX", raw, [], SENT_AT)
        if sent is not None:
            server.deliver("Sent", sent, ["\\Seen"], SENT_AT)
        engine.sync_all()


def inbox_thread_ids(api):
    return [t["id"] for t in api.get("/api/threads", view="inbox").json()["threads"]]


def shown(api, tid):
    return api.get(f"/api/threads/{tid}").json()["messages"]


def assert_one_copy_shown(api, tid, sent_msg):
    msgs = shown(api, tid)
    assert [m["id"] for m in msgs] == [sent_msg.pk], msgs
    assert msgs[0]["folder"]["role"] == FolderRole.SENT
    # Not in the Inbox list, and not counted as unread there.
    assert tid not in inbox_thread_ids(api)
    assert not ThreadFolder.objects.filter(thread_id=tid, folder__role=FolderRole.INBOX).exists()
    thread = Thread.objects.get(pk=tid)
    assert thread.message_count == 1
    assert thread.unread_count == 0
    # Still in the Sent list, read.
    assert tid in [t["id"] for t in api.get("/api/threads", view=f"folder:{folder(FolderRole.SENT).pk}").json()["threads"]]
    # Nothing was deleted: both rows and both IMAP messages are still there.
    assert Message.objects.filter(thread_id=tid).count() == 2


@pytest.mark.parametrize("order", ["sent_first", "inbox_first"])
def test_same_message_id_different_bytes_is_shown_once(server, engine, api, order):
    deliver(server, engine, sent=sent_mail(), inbox=[returned_copy()], order=order)
    sent_msg = Message.objects.get(folder=folder(FolderRole.SENT))
    copy = Message.objects.get(folder=folder(FolderRole.INBOX))
    assert sent_msg.message_key == copy.message_key and sent_msg.blob_id != copy.blob_id
    assert sent_msg.thread_id == copy.thread_id
    assert_one_copy_shown(api, sent_msg.thread_id, sent_msg)
    # The rebuild repair tool agrees with the live refresh.
    rebuild_thread_index()
    assert_one_copy_shown(api, sent_msg.thread_id, sent_msg)


@pytest.mark.parametrize("order", ["sent_first", "inbox_first"])
def test_rewritten_message_id_copy_is_shown_once(server, engine, api, order):
    # The forwarder rewrote the Message-ID; same sender, subject, body and recipient, a minute later.
    deliver(server, engine, sent=sent_mail(),
            inbox=[returned_copy(msgid="<rewritten-7f3a@relay.example.test>", date=SENT_AT.replace(minute=1))],
            order=order)
    sent_msg = Message.objects.get(folder=folder(FolderRole.SENT))
    copy = Message.objects.get(folder=folder(FolderRole.INBOX))
    assert copy.message_key != sent_msg.message_key
    # The copy joined the Sent message's conversation, whichever arrived first.
    assert copy.thread_id == sent_msg.thread_id
    assert_one_copy_shown(api, sent_msg.thread_id, sent_msg)


def test_returned_copy_is_not_announced_as_new_mail(server, engine, monkeypatch):
    emitted = []
    monkeypatch.setattr(events, "emit", lambda kind, **kw: emitted.append((kind, kw)))
    deliver(server, engine, sent=sent_mail(), inbox=[returned_copy()], order="sent_first")
    copy = Message.objects.get(folder=folder(FolderRole.INBOX))
    inbox_events = [kw for kind, kw in emitted if kind == "message" and kw["thread"] == copy.thread_id
                    and kw["folder"] == copy.folder_id]
    assert inbox_events and all(kw["new"] is False for kw in inbox_events)


def test_genuine_reply_stays_visible_and_unread(server, engine, api):
    deliver(server, engine, sent=sent_mail(), inbox=[returned_copy(), reply_from_bob()], order="sent_first")
    sent_msg = Message.objects.get(folder=folder(FolderRole.SENT))
    bob = Message.objects.get(message_id="bob-reply-1@friends.test")
    msgs = shown(api, sent_msg.thread_id)
    assert [m["id"] for m in msgs] == [sent_msg.pk, bob.pk]  # the returned copy is not shown; Bob's reply is
    assert sent_msg.thread_id == bob.thread_id
    # The reply is in the Inbox and unread; the returned copy adds nothing to the count.
    assert sent_msg.thread_id in inbox_thread_ids(api)
    thread = Thread.objects.get(pk=sent_msg.thread_id)
    assert thread.message_count == 2
    assert thread.unread_count == 1
    assert ThreadFolder.objects.get(thread_id=sent_msg.thread_id, folder__role=FolderRole.INBOX).unread is True


def test_different_text_under_a_rewritten_id_is_not_a_copy(server, engine, api):
    # Same subject, different body, rewritten Message-ID: a genuine second message, not a copy. It does
    # not join the Sent conversation, and it stays in the Inbox as its own conversation.
    deliver(server, engine, sent=sent_mail(),
            inbox=[returned_copy(msgid="<other-9@relay.example.test>", body="Actually, let's do June instead.")],
            order="sent_first")
    sent_msg = Message.objects.get(folder=folder(FolderRole.SENT))
    other = Message.objects.get(message_id="other-9@relay.example.test")
    assert other.thread_id != sent_msg.thread_id
    assert [m["id"] for m in shown(api, sent_msg.thread_id)] == [sent_msg.pk]
    assert [m["id"] for m in shown(api, other.thread_id)] == [other.pk]
    assert other.thread_id in inbox_thread_ids(api)


def test_note_to_self_is_not_a_returned_copy(server, engine, api):
    # Mail I address to myself with the same subject and text, under a different Message-ID. It is mine
    # to see, so it stays in the Inbox as its own conversation and is not hidden.
    note = corpus.msg([("From", f"Test Me <{ME}>"), ("To", ME), ("Subject", SUBJECT),
                       ("Date", hdr(SENT_AT)), ("Message-ID", "<note-3@manifest.test>")], BODY)
    deliver(server, engine, sent=sent_mail(), inbox=[note], order="sent_first")
    sent_msg = Message.objects.get(folder=folder(FolderRole.SENT))
    note_msg = Message.objects.get(message_id="note-3@manifest.test")
    assert note_msg.thread_id != sent_msg.thread_id
    assert [m["id"] for m in shown(api, note_msg.thread_id)] == [note_msg.pk]
    assert note_msg.thread_id in inbox_thread_ids(api)
