"""Look senders without a picture up again: a subdomain may have an icon of its own, a site whose home page
hangs is still asked for its favicon, and mail that passed DMARC for its organization's domain counts
(mail/contact_photos.py, mail/siteicon.py, risk/auth.dmarc_aligned).

Icons kept as .ico files, which phones may not draw, are fetched again to be redrawn as PNG.
"Looked, found none" was decided under the old rules and would stand for a month. Pictures that were
found (and BIMI logos, kept under "@domain") are untouched.
"""

from django.db import migrations

from mail.risk.auth import dmarc_aligned


def forward(apps, schema_editor):
    ContactPhoto = apps.get_model("mail", "ContactPhoto")
    Correspondent = apps.get_model("mail", "Correspondent")
    Message = apps.get_model("mail", "Message")
    db = schema_editor.connection.alias
    ContactPhoto.objects.using(db).filter(source="").exclude(address__startswith="@").delete()
    ContactPhoto.objects.using(db).filter(source="site", content_type="image/x-icon").update(checked_at=None)
    # Whose newest mail may show a logo, as ContactsStage keeps it from now on (0011 did this first).
    unmarked = set(Correspondent.objects.using(db).filter(brand=False, received_count__gt=0)
                   .values_list("address", flat=True))
    seen, yes = set(), []
    rows = (Message.objects.using(db).exclude(from_addr="")
            .exclude(folder__role__in=("junk", "trash", "drafts"))
            .order_by("-sort_date").values_list("from_addr", "auth_results", "risk_level").iterator())
    for addr, auth, risk in rows:
        if addr in seen or addr not in unmarked:
            continue
        seen.add(addr)
        if dmarc_aligned(auth, addr) and risk not in ("medium", "high"):
            yes.append(addr)
    for i in range(0, len(yes), 500):
        Correspondent.objects.using(db).filter(address__in=yes[i:i + 500]).update(brand=True)


class Migration(migrations.Migration):

    dependencies = [
        ("mail", "0014_look_again_for_company_icons"),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
