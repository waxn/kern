import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def titles(apps, schema_editor):
    Chat = apps.get_model("kernapps", "BuilderChat")
    for c in Chat.objects.all():
        first = next((t.get("text", "") for t in (c.transcript or []) if t.get("role") == "user"), "")
        c.title = " ".join(first.split())[:80]
        c.created = c.updated or django.utils.timezone.now()
        c.save(update_fields=["title", "created"])


class Migration(migrations.Migration):
    dependencies = [("kernapps", "0001_initial")]

    operations = [
        migrations.AlterField(
            model_name="builderchat", name="app",
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="chats", to="kernapps.app"),
        ),
        migrations.AddField(model_name="builderchat", name="title", field=models.CharField(blank=True, default="", max_length=120)),
        migrations.AddField(model_name="builderchat", name="created", field=models.DateTimeField(auto_now_add=True, null=True)),
        migrations.RunPython(titles, migrations.RunPython.noop),
    ]
