"""Contacts like Google's: phone, company and job title; "not now" on suggestions; company logos
(mail/brand.py) and pictures asked for when a message is opened (mail/contact_photos.py)."""

from django.db import migrations, models


def forward(apps, schema_editor):
    ContactPhoto = apps.get_model("mail", "ContactPhoto")
    Correspondent = apps.get_model("mail", "Correspondent")
    Message = apps.get_model("mail", "Message")
    db = schema_editor.connection.alias
    # "Looked, found none" was decided under the old rules (businesses were never looked up):
    # look everyone up again.
    ContactPhoto.objects.using(db).filter(source="").delete()
    # Whose newest mail passed DMARC for its own domain (as ContactsStage keeps it from now on).
    newest = {}
    rows = (Message.objects.using(db).exclude(from_addr="")
            .exclude(folder__role__in=("junk", "trash", "drafts"))
            .order_by("-sort_date").values_list("from_addr", "auth_results", "risk_level").iterator())
    for addr, auth, risk in rows:
        if addr in newest:
            continue
        auth = auth or {}
        dom = addr.rpartition("@")[2].lower()
        header_from = (auth.get("dmarc_from") or "").lower()
        newest[addr] = bool(auth.get("trusted") and auth.get("dmarc") == "pass"
                            and (not header_from or header_from == dom) and risk not in ("medium", "high"))
    yes = [a for a, ok in newest.items() if ok]
    for i in range(0, len(yes), 500):
        Correspondent.objects.using(db).filter(address__in=yes[i:i + 500]).update(brand=True)


class Migration(migrations.Migration):

    dependencies = [
        ("mail", "0010_otp_code"),
    ]

    operations = [
        migrations.AddField("correspondent", "dismissed", models.BooleanField(default=False)),
        migrations.AddField("correspondent", "phone", models.CharField(blank=True, default="", max_length=64)),
        migrations.AddField("correspondent", "company", models.CharField(blank=True, default="", max_length=200)),
        migrations.AddField("correspondent", "job_title", models.CharField(blank=True, default="", max_length=200)),
        migrations.AddField("correspondent", "brand", models.BooleanField(default=False)),
        migrations.AddField("contactphoto", "wanted_at", models.DateTimeField(null=True)),
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
