"""Kern's four separate addresses become one address for Kern (the home address) and one for apps.

Home, notes and mail now share Kern's own address; apps keep theirs, so an app's JavaScript still never
runs where Kern's session is (accounts/site.py). The home address already reaches the home port, which
serves all of Kern in this layout, and the apps address keeps its port, so no proxy or tunnel needs
changing. The old notes and mail addresses send their visitors on to Kern's address. Settings → Server →
Addresses can choose four again.
"""
from django.db import migrations


def merge(apps, schema_editor):
    SiteSetting = apps.get_model("accounts", "SiteSetting")
    row = SiteSetting.objects.filter(key="addresses").first()
    v = row.value if row else None
    if isinstance(v, dict) and all(v.get(k) for k in ("home", "notes", "mail", "apps")):
        row.value = {"home": v["home"], "apps": v["apps"]}
        row.save(update_fields=["value"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_handoff_ticket")]
    operations = [migrations.RunPython(merge, migrations.RunPython.noop)]
