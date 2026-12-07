"""v1 hardening: regression tests for the mail audit's findings (one section per finding)."""
from mail.models import Message
from mail.testing import corpus


# --- a forged From with your own address ---------------------------------------------------

def _self_mail(server, engine, i, auth, extra_auth=None):
    from django.utils import timezone

    now = timezone.now()
    raw = corpus.simple(i, f"Me <{corpus.ME}>", f"About your account {i}", "Pay 500 USD in bitcoin or else.",
                        auth=auth, date=now)
    if extra_auth:
        raw = f"Authentication-Results: {corpus.AUTHSERV}; {extra_auth}\r\n".encode() + raw
    server.deliver("INBOX", raw, [], now)
    engine.sync_all()
    return Message.objects.get(message_id=f"m{i}@sender.test")


def test_spoofed_own_address_gets_every_protection(loaded, server, engine):
    from mail.models import Correspondent

    m = _self_mail(server, engine, 701, auth="fail")  # dmarc=fail from your provider
    assert "risk" in m.pipeline and "spam-filter" in m.pipeline and "category" in m.pipeline
    assert m.auth_results["dmarc"] == "fail"
    # Not shown as yours, and it doesn't make your own address a "known sender" for the next forgery.
    assert not Correspondent.objects.filter(address=corpus.ME, received_count__gt=0).exists()


def test_forged_self_mail_is_not_labelled_yours(loaded, server, engine, api):
    m = _self_mail(server, engine, 704, auth="fail")
    msgs = api.get(f"/api/mail/threads/{m.thread_id}").json()["messages"]
    assert next(x for x in msgs if x["id"] == m.pk)["fromMe"] is False
    ok = _self_mail(server, engine, 705, auth="pass")
    msgs = api.get(f"/api/mail/threads/{ok.thread_id}").json()["messages"]
    assert next(x for x in msgs if x["id"] == ok.pk)["fromMe"] is True


def test_notes_to_self_stay_yours(loaded, server, engine):
    for i, auth in ((702, "pass"), (703, None)):  # results that pass, or none at all
        m = _self_mail(server, engine, i, auth=auth)
        assert "risk" not in m.pipeline and "spam-filter" not in m.pipeline, (auth, m.pipeline)


def test_spoof_rule():
    from mail.identity import is_from_me
    from mail.models import FolderRole

    me = {"me@own.test"}

    def auth(**kw):
        return {"trusted": True, "spf": "", "dkim": [], "dmarc": "", **kw}

    assert is_from_me("me@own.test", auth(dmarc="pass"), me=me)
    assert is_from_me("me@own.test", {}, me=me)
    assert is_from_me("me@own.test", {**auth(dmarc="fail"), "trusted": False}, me=me)  # not your provider's word
    assert not is_from_me("me@own.test", auth(dmarc="fail"), me=me)
    assert not is_from_me("me@own.test", auth(spf="fail"), me=me)
    assert is_from_me("me@own.test", auth(spf="fail", dkim=[{"result": "pass", "domain": "mail.own.test"}]), me=me)
    assert not is_from_me("me@own.test", auth(spf="fail", dkim=[{"result": "pass", "domain": "other.test"}]), me=me)
    assert is_from_me("me@own.test", auth(dmarc="fail"), me=me, folder_role=FolderRole.SENT)
    assert not is_from_me("you@other.test", auth(dmarc="pass"), me=me)


# --- the outbox: a permanent failure never blocks the queue; an interrupted send is never lost ----

def _send_draft(**kw):
    from mail.models import Draft, DraftStatus

    return Draft.objects.create(to_addrs=[{"name": "", "addr": "friend@example.test"}], subject="Hi",
                                body_html="<p>hi</p>", message_id="out1@manifest.test",
                                status=kw.pop("status", DraftStatus.QUEUED), **kw)


def test_op_for_a_deleted_folder_fails_and_later_ops_still_run(loaded, executor, sender):
    from mail import outbox
    from mail.models import Folder, OpStatus, OutboxOp

    m = Message.objects.filter(folder__role="inbox").first()
    gone = Folder.objects.create(name="Projects", delimiter="/")
    move = outbox.enqueue("move", message_ids=[m.pk], dest=gone.pk)
    append = outbox.enqueue("append", folder=gone.pk, blob="0" * 64, flags=[])
    bad = outbox.enqueue("flags", add=["\\Seen"])  # malformed payload: no message_ids
    gone.delete()
    d = _send_draft()
    send = outbox.enqueue("send", draft=d.pk)
    executor.run_pending()
    for op in (move, append, bad):
        op.refresh_from_db()
        assert op.status == OpStatus.FAILED and op.last_error, (op.kind, op.last_error)
    assert OutboxOp.objects.get(pk=send.pk).status == OpStatus.DONE
    assert len(sender.sent) == 1


def test_interrupted_send_is_reported_not_marked_sent(loaded, executor, sender):
    from mail import outbox
    from mail.models import Draft, DraftStatus, OpStatus

    d = _send_draft(status=DraftStatus.SENDING)  # the worker stopped between SENDING and done
    op = outbox.enqueue("send", draft=d.pk)
    executor.run_pending()
    d.refresh_from_db()
    op.refresh_from_db()
    assert d.status == DraftStatus.FAILED and d.error == outbox.INTERRUPTED_SEND
    assert op.status == OpStatus.FAILED and sender.sent == []


def test_a_cancelled_send_cannot_be_claimed(loaded, executor, sender):
    from mail import outbox, sending
    from mail.models import Draft, DraftStatus

    d = _send_draft(status=DraftStatus.SCHEDULED)
    outbox.enqueue("send", draft=d.pk)
    assert sending.unschedule(Draft.objects.get(pk=d.pk))
    assert not outbox.claim_for_sending(d.pk)          # the worker lost the race
    assert Draft.objects.get(pk=d.pk).status == DraftStatus.EDITING

    d2 = _send_draft(status=DraftStatus.SCHEDULED, )
    Draft.objects.filter(pk=d2.pk).update(message_id="out2@manifest.test")
    assert outbox.claim_for_sending(d2.pk)              # the worker won: unschedule now refuses
    assert not sending.unschedule(Draft.objects.get(pk=d2.pk))
    assert Draft.objects.get(pk=d2.pk).status == DraftStatus.SENDING


# --- a broken folder list never wipes the mailbox ------------------------------------------

def test_broken_folder_list_removes_nothing(loaded, server, engine, monkeypatch):
    from mail.models import Folder

    before = set(Folder.objects.values_list("name", flat=True))
    count = Message.objects.count()
    real = server.list_folders()
    for answer in ([], [i for i in real if i.name.upper() != "INBOX"],
                   [i for i in real if i.name.upper() == "INBOX"]):  # empty, no INBOX, most folders gone
        monkeypatch.setattr(server, "list_folders", lambda answer=answer: answer)
        engine.sync_folder_list()
        assert set(Folder.objects.values_list("name", flat=True)) == before
        assert Message.objects.count() == count

    # One folder really deleted on the server: removed here as before.
    victim = next(i for i in real if i.name.upper() != "INBOX")
    monkeypatch.setattr(server, "list_folders", lambda: [i for i in real if i is not victim])
    engine.sync_folder_list()
    assert set(Folder.objects.values_list("name", flat=True)) == before - {victim.name}


# --- a bogus charset never makes a message unreadable -------------------------------------

import pytest


@pytest.mark.parametrize("charset", ["rot13", "hex", "base64", "zlib", "uu", "quopri", "bz2", "idna", "punycode",
                                     "undefined", "unicode_escape"])
def test_non_text_charsets_fall_back(charset):
    from mail.parsing import decode_bytes, parse_message

    raw = (f"From: a@b.test\r\nSubject: =?{charset}?Q?=81=FF_hi?=\r\nContent-Type: text/plain; charset={charset}\r\n"
           "\r\n").encode() + b"\x81\xff body\r\n"
    pm = parse_message(raw)
    assert "body" in pm.text and "hi" in pm.subject
    assert decode_bytes(b"\x81\xff", charset)[0] == "\x81\xff"


# --- long-poll holds are short ----------------------------------------------------------------

def test_long_poll_never_holds_longer_than_the_cap(api, monkeypatch):
    import time

    from mail.api import views

    assert 25 <= views.LONG_POLL <= 55
    monkeypatch.setattr(views, "LONG_POLL", 0.6)
    last = api.get("/api/mail/changes").json()["last"]
    start = time.monotonic()
    r = api.get("/api/mail/changes", since=last, wait=290).json()  # a phone asking for minutes
    assert time.monotonic() - start < 3
    assert r == {"last": last, "events": []}  # an empty answer: the client simply asks again


# --- lows: merged conversations keep their links; bulk limits; local time; Bcc in Sent --------

def test_merging_conversations_keeps_snoozes_nudges_mutes_and_packages(loaded, server, engine):
    from datetime import timedelta

    from django.utils import timezone

    from mail.models import FollowUp, Mute, Shipment, Snooze, Thread

    a = Message.objects.get(message_id="trip0@manifest.test").thread
    b = Message.objects.filter(thread__isnull=False).exclude(thread=a).first().thread
    a, b = sorted((a, b), key=lambda t: t.pk)  # b is the one the merge deletes
    now = timezone.now()
    made = [Snooze.objects.create(thread=b, wake_at=now + timedelta(days=1), message_keys=[]),
            FollowUp.objects.create(thread=b, message_key="x@y", subject="s", sent_at=now, due_at=now + timedelta(days=1)),
            Mute.objects.create(thread=b, message_keys=[]),
            Shipment.objects.create(carrier="test-carrier", number="MERGE-TEST-1", thread=b, message_keys=[])]
    ka = Message.objects.filter(thread=a).first().message_id
    kb = Message.objects.filter(thread=b).first().message_id
    server.deliver("INBOX", corpus.simple(990, "Bridge <bridge@x.test>", "Both", "joins two conversations",
                                          extra=[("References", f"<{ka}> <{kb}>")]), [], now)
    engine.sync_all()
    merged = Message.objects.get(message_id="m990@sender.test").thread
    assert merged.pk == a.pk
    assert not Thread.objects.filter(pk__in={a.pk, b.pk} - {merged.pk}).exists()
    for obj in made:
        obj.refresh_from_db()
        assert obj.thread_id == merged.pk, type(obj).__name__


def test_bulk_actions_refuse_more_than_they_can_do(loaded, api):
    r = api.post("/api/mail/threads/actions", {"action": "read", "ids": list(range(1, 502))})
    assert r.status_code == 400 and "500" in r.json()["detail"]
    assert api.post("/api/mail/threads/actions", {"action": "read", "ids": list(range(1, 501))}).status_code == 200


def test_quote_header_in_your_time_zone(loaded):
    from datetime import UTC, datetime

    from notes.models import Setting

    from mail import sending

    m = Message.objects.first()
    m.sort_date = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
    assert "On Mon, 07 Dec 2026 at 14:00 UTC," in sending.quote_html(m, "")
    Setting.objects.update_or_create(key="timezone", defaults={"value": "Europe/Stockholm"})
    assert "On Mon, 07 Dec 2026 at 15:00," in sending.quote_html(m, "")
    assert "Date: Mon, 07 Dec 2026 15:00<br>" in sending.forward_header_html(m)
    Setting.objects.filter(key="timezone").update(value="Not/AZone")
    assert "14:00 UTC" in sending.quote_html(m, "")


def test_your_sent_copy_keeps_bcc(loaded, executor, sender, settings):
    from mail import outbox, store
    from mail.models import DraftStatus, OutboxOp

    settings.MAIL = {**settings.MAIL, "SERVER_SAVES_SENT": False}
    from mail import account

    account._cache.clear()
    d = _send_draft(bcc_addrs=[{"name": "", "addr": "secret@example.test"}])
    outbox.enqueue("send", draft=d.pk)
    executor.run_pending()
    assert d.__class__.objects.get(pk=d.pk).status == DraftStatus.SENT
    sent_raw = sender.sent[0][2]
    assert b"secret@example.test" not in sent_raw and "secret@example.test" in sender.sent[0][1]
    append = OutboxOp.objects.get(kind="append")
    copy = store.get(append.payload["blob"])
    assert copy.startswith(b"Bcc: secret@example.test\r\n") and copy.endswith(sent_raw)
