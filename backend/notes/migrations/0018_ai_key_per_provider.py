"""API keys are saved per provider ("ai_secret:<provider>") instead of one shared "ai_secret" row.

The old row was saved for whichever provider was set up when it was typed, so the move goes to that
provider. Without this, switching the workspace to another provider would send the old key to it."""

from django.db import migrations


def forward(apps, schema_editor):
    Setting = apps.get_model("notes", "Setting")
    db = schema_editor.connection.alias
    legacy = Setting.objects.using(db).filter(key="ai_secret").first()
    if legacy is None:
        return
    cfg = Setting.objects.using(db).filter(key="ai").first()
    provider = str(((cfg.value or {}) if cfg else {}).get("provider") or "")
    if provider:
        Setting.objects.using(db).update_or_create(key=f"ai_secret:{provider}", defaults={"value": legacy.value})
        legacy.delete(using=db)


class Migration(migrations.Migration):

    dependencies = [
        ("notes", "0017_chat_ai_override"),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
