"""Sub-pages of templates are templates.

Saving a page with sub-pages as a template used to copy the sub-pages as ordinary pages: they
showed up in search (and in the tree's data) under a parent the tree never shows. Mark every
descendant of a template as a template and drop its search rows, the way the app now copies them.
Reversing is a no-op: which of these pages were leaked copies cannot be told apart afterwards,
and leaving them marked hides nothing the user made on purpose.
"""
from django.db import migrations


def mark_template_children(apps, schema_editor):
    alias = schema_editor.connection.alias
    Document = apps.get_model("notes", "Document")
    SearchEntry = apps.get_model("notes", "SearchEntry")
    marked = []
    while True:  # one level per pass, until no template has a non-template child
        ids = list(
            Document.objects.using(alias)
            .filter(parent__is_template=True, is_template=False)
            .values_list("id", flat=True)
        )
        if not ids:
            break
        Document.objects.using(alias).filter(id__in=ids).update(is_template=True)
        marked += ids
    for i in range(0, len(marked), 500):
        entries = SearchEntry.objects.using(alias).filter(document_id__in=marked[i:i + 500])
        rowids = list(entries.values_list("id", flat=True))
        with schema_editor.connection.cursor() as cur:
            for j in range(0, len(rowids), 500):
                chunk = rowids[j:j + 500]
                cur.execute("DELETE FROM search_fts WHERE rowid IN (%s)" % ",".join(["%s"] * len(chunk)), chunk)
        entries.delete()


class Migration(migrations.Migration):

    dependencies = [
        ("notes", "0020_web_crawl"),
    ]

    operations = [
        migrations.RunPython(mark_template_children, migrations.RunPython.noop),
    ]
