"""Conversation threading.

An incremental take on the JWZ algorithm: a message joins every thread that
it references (References / In-Reply-To), that references it (a child that
arrived first), or that holds another copy of it (same Message-ID). Several
matches mean the message bridges two threads, which are merged. With no
links, a reply-looking subject ("Re: ...") joins a recent thread with the
same normalized subject and a shared participant.

Returned copies: when I write to someone whose mail forwards back to me, the
copy that comes back is the same conversation twice. Such a copy is not shown
again (hidden_pks); the Sent copy stands for it. It is not deleted, and it is
not counted as unread or as new mail.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

from django.db import transaction
from django.db.models import Q

from .identity import is_from_me, my_addresses
from .models import FolderRole, Message, MessageReference, Thread, ThreadFolder
from .parsing import is_reply_subject

SUBJECT_WINDOW = timedelta(days=45)
MIN_SUBJECT_LEN = 4
COPY_WINDOW = timedelta(minutes=10)


def _participants(m: Message) -> set[str]:
    addrs = {m.from_addr}
    for field in (m.to_addrs, m.cc_addrs):
        addrs.update(a.get("addr", "") for a in field or [])
    addrs.discard("")
    return addrs


def _addr(m: Message) -> str:
    return (m.from_addr or "").strip().lower()


def _to_addrs(m: Message) -> set[str]:
    return {a.get("addr", "").strip().lower() for a in (m.to_addrs or []) + (m.cc_addrs or []) if a.get("addr")}


def _body_hash(m: Message) -> str:
    text = " ".join((m.body_text or m.snippet or "").split()).casefold()
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""


def _copy_of(copy: Message, original: Message, me: set[str]) -> bool:
    """Whether `copy` is a returned copy of `original`, one of my Sent messages.

    The copy must sit outside Sent and Drafts, come from me (and pass the spoof check), and not be
    addressed to me (a note to self is never a copy). It must have the original's sender, normalized
    subject and non-empty normalized body. Then either the Message-ID matches (a forwarder added
    headers), or the Message-ID was rewritten and the recipients match and the Dates are within
    COPY_WINDOW."""
    if original.pk == copy.pk or original.folder.role != FolderRole.SENT:
        return False
    if copy.folder.role in (FolderRole.SENT, FolderRole.DRAFTS):
        return False
    if _addr(copy) != _addr(original) or copy.subject_norm != original.subject_norm:
        return False
    if _to_addrs(copy) & me:
        return False
    body = _body_hash(copy)
    if not body or body != _body_hash(original):
        return False
    if not is_from_me(copy.from_addr, copy.auth_results, me=me, folder_role=copy.folder.role):
        return False
    if copy.message_key == original.message_key:
        return True
    return _to_addrs(copy) == _to_addrs(original) and abs(copy.sort_date - original.sort_date) <= COPY_WINDOW


def _forwarded_pair(a: Message, b: Message, me: set[str]) -> bool:
    return _copy_of(a, b, me) or _copy_of(b, a, me)


def hidden_pks(msgs: list[Message], me: set[str] | None = None) -> set[int]:
    """The pks of the messages in one conversation that are returned copies of my own sent mail.

    They are not displayed, not counted as unread and not summarized. The data stays: the copy keeps
    its row and its IMAP message."""
    me = my_addresses() if me is None else me
    anchors = [m for m in msgs if m.folder.role == FolderRole.SENT and _addr(m) in me]
    if not anchors:
        return set()
    return {m.pk for m in msgs if any(_copy_of(m, a, me) for a in anchors)}


@transaction.atomic
def assign_thread(message: Message, reply_subject: bool) -> Thread:
    keys = set(message.references or [])
    if message.in_reply_to:
        keys.add(message.in_reply_to)
    keys.discard(message.message_key)

    thread_ids: set[int] = set()
    if keys:
        thread_ids.update(
            Message.objects.filter(message_key__in=keys, thread__isnull=False)
            .exclude(pk=message.pk).values_list("thread_id", flat=True)
        )
    thread_ids.update(
        MessageReference.objects.filter(key=message.message_key, message__thread__isnull=False)
        .exclude(message_id=message.pk).values_list("message__thread_id", flat=True)
    )
    thread_ids.update(
        Message.objects.filter(message_key=message.message_key, thread__isnull=False)
        .exclude(pk=message.pk).values_list("thread_id", flat=True)
    )

    # A returned copy whose forwarder rewrote the Message-ID has no links to its original. It joins the
    # thread of the Sent message it copies, whichever arrives first (Inbox syncs before Sent).
    if not thread_ids and message.subject_norm and message.from_addr:
        me = my_addresses()
        near = Q(sort_date__gte=message.sort_date - COPY_WINDOW) & Q(sort_date__lte=message.sort_date + COPY_WINDOW)
        for cand in (
            Message.objects.filter(near, thread__isnull=False, subject_norm=message.subject_norm,
                                   from_addr__iexact=message.from_addr)
            .exclude(pk=message.pk).select_related("folder").order_by("-sort_date")[:20]
        ):
            if _forwarded_pair(message, cand, me):
                thread_ids.add(cand.thread_id)
                break

    # Subject fallback: either this message or the candidate must look like a
    # reply ("Re: ..."), they must share a participant and be close in time.
    if not thread_ids and len(message.subject_norm) >= MIN_SUBJECT_LEN:
        window = Q(sort_date__gte=message.sort_date - SUBJECT_WINDOW) & Q(
            sort_date__lte=message.sort_date + SUBJECT_WINDOW
        )
        mine = _participants(message)
        for cand in (
            Message.objects.filter(window, subject_norm=message.subject_norm, thread__isnull=False)
            .exclude(pk=message.pk).order_by("-sort_date")[:20]
        ):
            if not (reply_subject or is_reply_subject(cand.subject)):
                continue
            if mine & _participants(cand):
                thread_ids.add(cand.thread_id)
                break

    if not thread_ids:
        thread = Thread.objects.create(subject=message.subject)
    else:
        ordered = sorted(thread_ids)
        thread = Thread.objects.get(pk=ordered[0])
        others = ordered[1:]
        if others:
            from .models import FollowUp, Mute, Shipment, Snooze

            Message.objects.filter(thread_id__in=others).update(thread=thread)
            # What hangs on the merged conversations moves with them (deleting a thread would only
            # null these links, and the list badges and package links would go missing).
            for model in (Snooze, FollowUp, Mute, Shipment):
                model.objects.filter(thread_id__in=others).update(thread=thread)
            Thread.objects.filter(pk__in=others).delete()
    message.thread = thread
    message.save(update_fields=["thread"])
    return thread


def refresh_thread(thread_id: int | None) -> None:
    """Recompute denormalized thread fields from its messages."""
    if thread_id is None:
        return
    msgs = list(
        Message.objects.filter(thread_id=thread_id)
        .select_related("folder")
        .order_by("sort_date", "id")
    )
    if not msgs:
        Thread.objects.filter(pk=thread_id).delete()
        return
    me = my_addresses()
    # Returned copies of my own mail are left out of everything the thread shows or counts.
    hidden = hidden_pks(msgs, me)
    shown = [m for m in msgs if m.pk not in hidden]
    visible = [m for m in shown if m.folder.role not in (FolderRole.TRASH, FolderRole.JUNK)] or shown
    keys = {}
    for m in visible:
        keys.setdefault((m.message_key, m.blob_id), m)
    unique = list(keys.values())
    participants, seen = [], set()
    for m in unique:
        if m.from_addr and m.from_addr not in seen:
            seen.add(m.from_addr)
            participants.append({"name": m.from_name, "addr": m.from_addr})
    # Recipients of my own messages, so a conversation I started can show
    # "To: Alice" instead of my own name.
    for m in unique:
        if m.from_addr in me:
            for a in (m.to_addrs or []) + (m.cc_addrs or []):
                if a.get("addr") and a["addr"] not in seen and a["addr"] not in me:
                    seen.add(a["addr"])
                    participants.append({"name": a.get("name", ""), "addr": a["addr"], "to": True})
    order = {"high": 3, "medium": 2, "low": 1, "": 0}
    risk = max((m.risk_level for m in unique), key=lambda r: order.get(r, 0), default="")
    label_ids = sorted(
        set(
            Message.labels.through.objects.filter(message_id__in=[m.pk for m in shown])
            .values_list("label_id", flat=True)
        )
    )
    latest = unique[-1]
    Thread.objects.filter(pk=thread_id).update(
        subject=unique[0].subject or latest.subject,
        last_date=latest.sort_date,
        message_count=len(unique),
        unread_count=sum(1 for m in unique if not m.seen),
        starred=any(m.flagged for m in unique),
        has_attachments=any(m.has_attachments for m in unique),
        participants=participants[:12],
        snippet=latest.snippet,
        risk_level=risk,
        label_ids=label_ids,
    )
    _index_folders(thread_id, shown, latest.sort_date)


def _index_folders(thread_id: int, msgs: list[Message], last_date) -> None:
    """Keep ThreadFolder in step: one row per folder the thread has mail in."""
    want: dict[int, bool] = {}
    cats: dict[int, str] = {}  # the folder's newest message decides the conversation's tab
    for m in sorted(msgs, key=lambda m: (m.sort_date, m.id)):
        want[m.folder_id] = want.get(m.folder_id, False) or not m.seen
        cats[m.folder_id] = m.category
    have = {r.folder_id: r for r in ThreadFolder.objects.filter(thread_id=thread_id)}
    gone = [fid for fid in have if fid not in want]
    if gone:
        ThreadFolder.objects.filter(thread_id=thread_id, folder_id__in=gone).delete()
    new = []
    for fid, unread in want.items():
        row = have.get(fid)
        if row is None:
            new.append(ThreadFolder(thread_id=thread_id, folder_id=fid, last_date=last_date, unread=unread, category=cats[fid]))
        elif row.unread != unread or row.last_date != last_date or row.category != cats[fid]:
            ThreadFolder.objects.filter(pk=row.pk).update(unread=unread, last_date=last_date, category=cats[fid])
    if new:
        ThreadFolder.objects.bulk_create(new, ignore_conflicts=True)


def rebuild_thread_index() -> int:
    """Recreate every ThreadFolder row from the messages (repair tool; the
    reprocess command and tests use it). Returned copies are left out, as in
    refresh_thread. Threads are read in chunks to keep memory bounded."""
    me = my_addresses()
    with transaction.atomic():
        ThreadFolder.objects.all().delete()
        dates = dict(Thread.objects.values_list("id", "last_date"))
        rows: dict[tuple[int, int], bool] = {}
        cats: dict[tuple[int, int], str] = {}
        tids = list(dates)
        for i in range(0, len(tids), 500):
            by_thread: dict[int, list[Message]] = {}
            for m in (Message.objects.filter(thread_id__in=tids[i:i + 500]).select_related("folder")
                      .order_by("sort_date", "id")):
                by_thread.setdefault(m.thread_id, []).append(m)
            for tid, msgs in by_thread.items():
                hidden = hidden_pks(msgs, me)
                for m in msgs:
                    if m.pk in hidden:
                        continue
                    key = (m.folder_id, tid)
                    rows[key] = rows.get(key, False) or not m.seen
                    cats[key] = m.category
        ThreadFolder.objects.bulk_create(
            [ThreadFolder(folder_id=f, thread_id=t, last_date=dates.get(t), unread=u, category=cats[(f, t)])
             for (f, t), u in rows.items()],
            batch_size=2000,
        )
    return len(rows)
