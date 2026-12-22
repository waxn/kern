"""Forget every "looked, found no picture" mark, so each sender is looked up again under the new rules.

Before, a company's icon was only fetched for senders you had written to or saved, and everyone else
was marked "nothing found" for a month (mail/contact_photos.py RECHECK). Now every sender at a company
that isn't junk or suspicious gets its icon, but those marks kept them from being looked at again.
Pictures that were found (and BIMI logos, kept under "@domain") are untouched.
"""

from django.db import migrations


def forget_misses(apps, schema_editor):
    ContactPhoto = apps.get_model("mail", "ContactPhoto")
    db = schema_editor.connection.alias
    (ContactPhoto.objects.using(db).filter(source="")
     .exclude(address__startswith="@").delete())


class Migration(migrations.Migration):

    dependencies = [
        ("mail", "0013_mail_chats"),
    ]

    operations = [
        migrations.RunPython(forget_misses, migrations.RunPython.noop),
    ]
