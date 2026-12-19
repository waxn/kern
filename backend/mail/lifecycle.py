"""The local copy of a user's mail across disconnects, mailbox changes,
backups and restores.

The mail server is the source of truth, so the local copy of messages is a
cache: it can always be thrown away and downloaded again. What the user made
here (snoozes, follow-ups, mutes, labels' colours, templates, block rules,
preferences, scheduled sends) is kept by Message-ID and survives a resync.
"""
from __future__ import annotations

import shutil

from django.db import transaction

from kern import secretbox, tenancy

CACHE_TABLES = [  # deleted in this order (children first)
    "mail_attachment", "mail_messagereference", "mail_message_labels", "mail_threadfolder", "mail_message", "mail_blob",
    "mail_thread", "mail_folder", "mail_outboxop", "mail_changeevent", "mail_workerstatus",
]


def _store_dir():
    return tenancy.data_dir() / "mail"


def clear_cache() -> None:
    """Drop the local copy of messages; the worker downloads them again."""
    from .models import (Attachment, Blob, ChangeEvent, Correspondent, Draft, Folder, Message, MessageReference, OutboxOp,
                         Thread, WorkerStatus)

    with transaction.atomic(using=tenancy.current_alias()):
        Draft.objects.update(server_folder=None, server_uidvalidity=None, server_uid=None)
        Attachment.objects.all().delete()
        MessageReference.objects.all().delete()
        Message.labels.through.objects.all().delete()
        Message.objects.all().delete()
        Blob.objects.all().delete()
        Thread.objects.all().delete()
        Folder.objects.all().delete()
        OutboxOp.objects.all().delete()
        ChangeEvent.objects.all().delete()
        WorkerStatus.objects.all().delete()
        # Contacts stay (names, notes, stars); their counts are rebuilt as mail comes back.
        Correspondent.objects.update(sent_count=0, received_count=0, first_seen=None, last_seen=None, last_sent=None)
    shutil.rmtree(_store_dir() / "blobs", ignore_errors=True)


def forget_local_mail() -> None:
    """Disconnect with "forget", or a different mailbox: remove everything that
    belonged to the old mailbox. Preferences, templates and block rules stay."""
    from .models import ContactPhoto, Correspondent, Draft, FollowUp, Label, Mute, Shipment, Snooze

    clear_cache()
    with transaction.atomic(using=tenancy.current_alias()):
        for m in (Snooze, FollowUp, Mute, Shipment, Label):
            m.objects.all().delete()
        # Contacts you added, starred or edited (and pictures you uploaded) are yours: they stay.
        Correspondent.objects.filter(saved=False, starred=False, hidden=False).delete()
        ContactPhoto.objects.exclude(source="upload").delete()
        for d in Draft.objects.all():
            for up in d.uploads.all():
                up.delete()
            d.delete()
    shutil.rmtree(_store_dir(), ignore_errors=True)
    from . import account

    account.invalidate()


def after_restore() -> None:
    """A workspace backup was restored. Its messages are re-downloaded; a
    password encrypted with another server's key is dropped (re-enter it)."""
    from . import account
    from .models import MailAccount

    clear_cache()
    a = MailAccount.objects.filter(pk=1).first()
    if a and a.password_enc:
        try:
            secretbox.decrypt(a.password_enc)
        except secretbox.SecretBoxError:
            a.password_enc, a.enabled = "", False
    if a:
        a.version += 1
        a.save()
    account.invalidate()


def scrub_backup(db) -> None:
    """Called on the copy of a user's database that goes into a backup zip
    (an sqlite3 connection): messages are left out (they're on the mail
    server, and email content shouldn't spread to every backup copy)."""
    have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table')")}
    # What stays (scheduled sends, snoozes, follow-ups, parcels...) names messages by Message-ID; its links
    # to the rows dropped here are cleared, so nothing in the backup points at a row that isn't there.
    for t in sorted(have - set(CACHE_TABLES)):
        optional = {c[1] for c in db.execute(f'PRAGMA table_info("{t}")') if not c[3]}
        for fk in db.execute(f'PRAGMA foreign_key_list("{t}")').fetchall():
            if fk[2] in CACHE_TABLES and fk[3] in optional:
                db.execute(f'UPDATE "{t}" SET "{fk[3]}" = NULL')
    for t in CACHE_TABLES:
        if t in have:
            db.execute(f'DELETE FROM "{t}"')
    for t in ("mail_message_fts",):
        if t in have:
            db.execute(f"INSERT INTO {t}({t}) VALUES ('delete-all')")
    db.commit()
