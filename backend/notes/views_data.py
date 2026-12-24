"""Files, version history, import/export, backups and storage."""
import hashlib
import base64
import json
import logging
import os
import re
import sqlite3
import tempfile
import zipfile

from django.conf import settings
from django.db import transaction
from kern import tenancy
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from . import backup, offsite, porting, versions
from .models import Attachment, Block, CardNote, Database, Document, DocVersion, FileFolder
from .views import as_uuid, attachment_json, bad, block_json, get_doc
from .views_db import get_db

log = logging.getLogger(__name__)


def download(data: bytes, filename: str, mime: str, inline=False) -> HttpResponse:
    r = HttpResponse(data, content_type=mime)
    from urllib.parse import quote
    disp = "inline" if inline else "attachment"
    r["Content-Disposition"] = f"{disp}; filename*=UTF-8''{quote(filename)}"
    return r


# The print view is HTML served from Kern's own origin: nothing in it may run except the one
# script that opens the print dialog (allowed by its hash).
PRINT_CSP = (
    "default-src 'none'; style-src 'unsafe-inline' https://cdn.jsdelivr.net; font-src https://cdn.jsdelivr.net; "
    "img-src * data:; media-src *; "
    "script-src 'sha256-" + base64.b64encode(hashlib.sha256(porting.PRINT_SCRIPT.encode()).digest()).decode() + "'"
)


# ------------------------------------------------------------------ files


MEDIA_REF_RE = re.compile(r"/media/[A-Za-z0-9_./%~+-]+")


def usage_map(attachments) -> dict:
    """{attachment id: [pages and flashcards that use it]} for many files in one pass over the
    workspace (one query per kind of reference, instead of three full scans per file)."""
    by_url = {a.file.url: a.id for a in attachments if a.file}
    if not by_url:
        return {}
    docs_of: dict = {}  # attachment id -> set of document ids
    cards_of: dict = {}  # attachment id -> number of card notes

    def refs(*texts) -> set:
        found = set()
        for t in texts:
            for m in MEDIA_REF_RE.findall(t or ""):
                if m in by_url:
                    found.add(by_url[m])
        return found

    blocks = Block.objects.filter(Q(html__contains="/media/") | Q(props__icontains="/media/")).values_list(
        "document_id", "html", "props")
    for doc_id, html, props in blocks.iterator(chunk_size=2000):
        for aid in refs(html, json.dumps(props) if props else ""):
            docs_of.setdefault(aid, set()).add(doc_id)
    for doc_id, cover in Document.objects.filter(cover__in=list(by_url)).values_list("id", "cover"):
        docs_of.setdefault(by_url[cover], set()).add(doc_id)
    notes = CardNote.objects.filter(Q(image__contains="/media/") | Q(front__contains="/media/") | Q(back__contains="/media/"))
    for image, front, back in notes.values_list("image", "front", "back").iterator(chunk_size=2000):
        for aid in refs(image, front, back):
            cards_of[aid] = cards_of.get(aid, 0) + 1
    all_docs = set().union(*docs_of.values()) if docs_of else set()
    info = {d: (t, tr) for d, t, tr in Document.objects.filter(id__in=all_docs).values_list("id", "title", "trashed_at")}
    out = {}
    for a_id in by_url.values():
        items = [{"id": str(d), "title": info[d][0], "trashed": bool(info[d][1])}
                 for d in sorted(docs_of.get(a_id, ()), key=str) if d in info]
        cards = cards_of.get(a_id, 0)
        if cards:
            items.append({"id": None, "title": f"{cards} flashcard{'s' if cards != 1 else ''}", "trashed": False})
        out[a_id] = items
    return out


def usage(a: Attachment) -> list[dict]:
    """Pages and flashcards that use one file."""
    return usage_map([a]).get(a.id, [])


@api_view(["GET"])
def files(request):
    q = request.query_params
    qs = Attachment.objects.all().order_by("-created_at")
    kind = q.get("type")
    if kind in ("image", "video", "audio"):
        qs = qs.filter(mime__startswith=kind + "/")
    elif kind == "pdf":
        qs = qs.filter(mime="application/pdf")
    elif kind == "other":
        qs = qs.exclude(mime__startswith="image/").exclude(mime__startswith="video/").exclude(
            mime__startswith="audio/").exclude(mime="application/pdf")
    if q.get("q"):
        qs = qs.filter(name__icontains=q["q"])  # a search looks in every folder
    elif "folder" in q:
        qs = qs.filter(folder_id=as_uuid(q["folder"])) if q["folder"] not in ("", "root") else qs.filter(folder__isnull=True)
    page = list(qs[:1000])
    used = usage_map(page) if q.get("usage") != "0" else {}
    out = []
    for a in page:
        data = attachment_json(a)
        data["used_in"] = used.get(a.id, [])
        out.append(data)
    return Response(out)


@api_view(["PATCH", "DELETE"])
def file_detail(request, file_id):
    try:
        a = Attachment.objects.get(id=as_uuid(file_id))
    except Attachment.DoesNotExist:
        raise Http404
    if request.method == "DELETE":
        from .views_files import delete_version_files
        path = a.file.path if a.file else None
        delete_version_files(a)
        from . import snapshot
        snapshot.remove(f"f{a.id}")  # its page view (an HTML file shown as a page)
        from .views_files import remove_page_cache
        remove_page_cache(a.id)
        a.delete()
        if path and os.path.exists(path):
            os.remove(path)
        return Response(status=204)
    name = str(request.data.get("name", "")).strip()[:255]
    fields = []
    if name:
        a.name = name
        fields.append("name")
    if "folder" in request.data:  # move: a folder id, or null for the top level
        fid = request.data.get("folder")
        folder = FileFolder.objects.filter(id=as_uuid(fid)).first() if fid else None
        if fid and folder is None:
            return bad("That folder doesn't exist.")
        a.folder = folder
        fields.append("folder")
    if fields:
        a.save(update_fields=fields)
    return Response(attachment_json(a))


def folder_json(f: FileFolder) -> dict:
    # The list annotates both counts (file_folders); a single folder counts them itself.
    files = getattr(f, "n_files", None)
    folders = getattr(f, "n_folders", None)
    return {"id": str(f.id), "name": f.name, "parent": str(f.parent_id) if f.parent_id else None,
            "files": f.files.count() if files is None else files,
            "folders": f.children.count() if folders is None else folders}


@api_view(["GET", "POST"])
def file_folders(request):
    """Every folder (the tree is small), or POST {name, parent} to make one."""
    if request.method == "POST":
        name = str(request.data.get("name", "")).strip()[:255]
        if not name:
            return bad("Give the folder a name.")
        pid = request.data.get("parent")
        parent = FileFolder.objects.filter(id=as_uuid(pid)).first() if pid else None
        if pid and parent is None:
            return bad("That folder doesn't exist.")
        return Response(folder_json(FileFolder.objects.create(name=name, parent=parent)), status=201)
    folders = FileFolder.objects.annotate(
        n_files=Count("files", distinct=True), n_folders=Count("children", distinct=True)).order_by("name")
    return Response([folder_json(f) for f in folders])


@api_view(["PATCH", "DELETE"])
def file_folder_detail(request, folder_id):
    try:
        f = FileFolder.objects.get(id=as_uuid(folder_id))
    except FileFolder.DoesNotExist:
        raise Http404
    if request.method == "DELETE":
        # Deleting a folder never deletes files: what is inside moves up to the folder above.
        with transaction.atomic():
            f.files.update(folder=f.parent)
            f.children.update(parent=f.parent)
            f.delete()
        return Response(status=204)
    fields = []
    name = str(request.data.get("name", "")).strip()[:255]
    if name:
        f.name = name
        fields.append("name")
    if "parent" in request.data:
        pid = request.data.get("parent")
        parent = FileFolder.objects.filter(id=as_uuid(pid)).first() if pid else None
        if pid and parent is None:
            return bad("That folder doesn't exist.")
        up = parent
        while up is not None:  # not into itself or one of its own subfolders
            if up.id == f.id:
                return bad("A folder can't go inside itself.")
            up = up.parent
        f.parent = parent
        fields.append("parent")
    if fields:
        f.save(update_fields=fields)
    return Response(folder_json(f))


@api_view(["POST"])
def file_new(request):
    """Make a new text file (Markdown, text, CSV, code…) in Files: {name, content, folder}."""
    from django.core.files.base import ContentFile
    import mimetypes
    name = os.path.basename(str(request.data.get("name", "")).strip())[:255]
    if not name:
        return bad("Give the file a name.")
    content = str(request.data.get("content", "") or "")
    fid = request.data.get("folder")
    folder = FileFolder.objects.filter(id=as_uuid(fid)).first() if fid else None
    mime = mimetypes.guess_type(name)[0] or "text/plain"
    if name.lower().endswith((".md", ".markdown")):
        mime = "text/markdown"
    a = Attachment(name=name, mime=mime, size=len(content.encode("utf-8")), folder=folder)
    ext = "".join(c for c in (name.rsplit(".", 1)[-1] if "." in name else "") if c.isalnum())
    a.file.save(f"{a.id}.{ext.lower()}" if ext else str(a.id), ContentFile(content.encode("utf-8")), save=True)
    return Response(attachment_json(a), status=201)


# --------------------------------------------------------------- versions


def version_json(v: DocVersion, full=False) -> dict:
    data = {"id": str(v.id), "created_at": v.created_at, "title": v.title, "icon": v.icon,
            "reason": v.reason, "block_count": v.block_count}
    if full:
        data["blocks"] = v.blocks
    return data


@api_view(["GET", "POST"])
def doc_versions(request, doc_id):
    doc = get_doc(doc_id)
    if request.method == "POST":
        return Response(version_json(versions.snapshot(doc, "manual")), status=201)
    return Response([version_json(v) for v in doc.versions.all()[:500]])


@api_view(["GET"])
def version_detail(request, version_id):
    try:
        v = DocVersion.objects.get(id=as_uuid(version_id))
    except DocVersion.DoesNotExist:
        raise Http404
    return Response(version_json(v, full=True))


@api_view(["POST"])
def version_restore(request, version_id):
    try:
        v = DocVersion.objects.select_related("document").get(id=as_uuid(version_id))
    except DocVersion.DoesNotExist:
        raise Http404
    with tenancy.atomic():
        versions.restore(v.document, v)
    return Response({"ok": True, "blocks": [block_json(b) for b in v.document.blocks.all()]})


# ----------------------------------------------------------------- export


@api_view(["GET"])
def export_document(request, doc_id):
    doc = get_doc(doc_id, include_trashed=False)
    fmt = request.query_params.get("as", "md")
    children = request.query_params.get("children") == "1"
    if fmt == "json":
        data = json.dumps(porting.export_kern_json([doc.id], include_children=children), ensure_ascii=False, indent=1)
        return download(data.encode(), f"{porting.safe_name(doc.title)}.json", "application/json")
    if fmt == "opml":
        return download(porting.export_opml(doc), f"{porting.safe_name(doc.title)}.opml", "text/x-opml")
    if fmt in ("print", "pdf"):
        r = HttpResponse(porting.Exporter().html(doc, print_mode=True), content_type="text/html")
        r["Content-Security-Policy"] = PRINT_CSP
        r["X-Content-Type-Options"] = "nosniff"
        return r
    if fmt not in ("md", "html"):
        return bad("Unknown format.")
    data, name, mime = porting.export_tree(doc, fmt, include_children=children)
    return download(data, name, mime)


@api_view(["GET"])
def export_database(request, db_id):
    db = get_db(db_id)
    fmt = request.query_params.get("as", "csv")
    if fmt == "json":
        data = json.dumps(porting.export_kern_json([db.page_id]), ensure_ascii=False, indent=1)
        return download(data.encode(), f"{porting.safe_name(db.page.title)}.json", "application/json")
    data, name, mime = porting.export_database_csv(db)
    return download(data, name, mime)


@api_view(["GET"])
def export_cards(request):
    qs = CardNote.objects.filter(active=True).select_related("deck", "document")
    deck = request.query_params.get("deck")
    if deck == "none":
        qs = qs.filter(deck__isnull=True)
    elif deck:
        qs = qs.filter(deck_id=as_uuid(deck))
    qs = qs.filter(Q(document__isnull=True) | Q(document__trashed_at__isnull=True))
    if request.query_params.get("as") == "apkg":
        data, name, mime = porting.export_anki(list(qs))
    else:
        data, name, mime = porting.export_cards_csv(qs)
    return download(data, name, mime)


@api_view(["GET"])
def export_workspace(request):
    fmt = request.query_params.get("as", "md")
    if fmt == "json":
        roots = list(Document.objects.filter(parent__isnull=True, entry_of__isnull=True, trashed_at__isnull=True,
                                             is_template=False).values_list("id", flat=True))
        data = json.dumps(porting.export_kern_json(roots), ensure_ascii=False, indent=1)
        return download(data.encode(), "Kern workspace.json", "application/json")
    data, name, mime = porting.export_tree(None, "html" if fmt == "html" else "md")
    if mime != "application/zip":  # a single page: still give a zip for "the whole workspace"
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(name, data)
        data, name = buf.getvalue(), "Kern workspace.zip"
    return download(data, name, "application/zip")


# ----------------------------------------------------------------- import


@api_view(["POST"])
@parser_classes([MultiPartParser])
def import_view(request):
    uploads = request.FILES.getlist("files")
    paths = request.POST.getlist("paths")
    if not uploads:
        return bad("Choose at least one file.")
    parent = get_doc(request.POST["parent"], include_trashed=False) if request.POST.get("parent") else None
    if len(uploads) > porting.IMPORT_MAX_ENTRIES:
        return bad("Too many files to import at once.")
    if sum(f.size or 0 for f in uploads) > porting.IMPORT_MAX_TOTAL or any(
            (f.size or 0) > porting.IMPORT_MAX_FILE for f in uploads):
        return bad("These files are too large to import.", 413)
    entries = []
    for i, f in enumerate(uploads):
        name = paths[i] if i < len(paths) and paths[i] else f.name
        entries.append((name, f.read()))
    try:
        with tenancy.atomic():
            summary = porting.import_files(entries, parent)
    except (ValueError, KeyError) as e:
        return bad(str(e))
    return Response(summary, status=201)


# ---------------------------------------------------------------- backups


@api_view(["GET", "POST"])
def backups(request):
    if request.method == "POST":
        try:
            made = backup.create("manual")
        except (OSError, ValueError, sqlite3.DatabaseError) as e:
            log.exception("a manual backup failed")
            return bad(f"The backup could not be made. {backup.explain(e)}", 507 if "disk is full" in backup.explain(e) else 500)
        _sync_later()
        return Response(made, status=201)
    return Response(backup.list_backups())


def _sync_later() -> None:
    """Send the newest backup to S3 in the background, if that is set up."""
    if not offsite.ready(offsite.config()):
        return

    def run():
        try:
            offsite.sync(now=True)
        finally:
            tenancy.close_connections()

    tenancy.spawn(run)


@api_view(["GET"])
def backup_status(request):
    return Response(backup.auto_status())


@api_view(["GET", "PUT", "DELETE"])
def backup_s3(request):
    """Encrypted copies on S3 (offsite.py): the settings and how the last upload went."""
    if request.method == "DELETE":
        offsite.disconnect()
        return Response(status=204)
    if request.method == "PUT":
        if not isinstance(request.data, dict):
            return bad("Expected an object.")
        try:
            out = offsite.save(request.data)
        except offsite.OffsiteError as e:
            return bad(str(e))
        _sync_later()
        return Response(out)
    return Response(offsite.public())


@api_view(["POST"])
def backup_s3_key(request):
    """A new recovery key (shown this once), or {"confirm": <public half>}: the user has saved it."""
    try:
        if request.data.get("confirm"):
            out = offsite.confirm(str(request.data["confirm"]))
            _sync_later()
            return Response(out)
        return Response(offsite.renew_key())
    except offsite.OffsiteError as e:
        return bad(str(e))


@api_view(["POST"])
def backup_s3_sync(request):
    """Try the upload of the newest backup again now."""
    _sync_later()
    return Response(offsite.public(), status=202)


@api_view(["GET", "POST"])
def backup_s3_copies(request):
    """List the copies in the bucket, or bring one back into the list of backups: {name, recovery_key}."""
    try:
        if request.method == "POST":
            return Response(offsite.fetch(str(request.data.get("name") or ""), request.data.get("recovery_key")), status=202)
        return Response(offsite.remote_list())
    except offsite.OffsiteError as e:
        return bad(str(e))


@api_view(["GET", "DELETE"])
def backup_detail(request, name):
    try:
        path = backup.path_for(name)
    except FileNotFoundError:
        raise Http404
    if request.method == "DELETE":
        os.remove(path)
        return Response(status=204)
    return FileResponse(open(path, "rb"), as_attachment=True, filename=name)


@api_view(["POST"])
def backup_restore(request, name):
    try:
        path = backup.path_for(name)
    except FileNotFoundError:
        raise Http404
    try:
        return Response(backup.restore(path))
    except (ValueError, OSError, KeyError) as e:
        return bad(str(e))
    except zipfile.BadZipFile as e:
        return bad(f"Could not read this backup: {e}")


@api_view(["POST"])
@parser_classes([MultiPartParser])
def backup_upload_restore(request):
    f = request.FILES.get("file")
    if not f:
        return bad("Choose a backup file.")
    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False, dir=tenancy.data_dir())
    try:
        for chunk in f.chunks():
            tmp.write(chunk)
        tmp.close()
        offsite.open_upload(tmp.name, request.data.get("recovery_key"))  # an encrypted copy from S3
        return Response(backup.restore(tmp.name))
    except (ValueError, OSError, KeyError) as e:
        return bad(str(e))
    except Exception as e:  # zipfile.BadZipFile and friends
        return bad(f"Could not read this backup: {e}")
    finally:
        if os.path.exists(tmp.name):
            os.remove(tmp.name)


@api_view(["GET"])
def storage(request):
    return Response(backup.storage())


@api_view(["POST"])
def clear_recent(request):
    Document.objects.update(last_opened_at=None)
    return Response({"ok": True})


# --------------------------------------------------------------------- AI

from . import ai as ai_mod  # noqa: E402


def _ai_error(e):
    return Response({"detail": str(e), "setup": e.status == 409}, status=e.status)


@api_view(["GET", "PUT"])
def ai_config(request):
    if request.method == "PUT":
        try:
            return Response(ai_mod.save_config(request.data))
        except ai_mod.AIError as e:
            return _ai_error(e)
    return Response(ai_mod.public_config())


def _ai_action(fn):
    try:
        fn()
    except ai_mod.AIError as e:
        return _ai_error(e)
    return Response(ai_mod.public_config())


@api_view(["POST"])
def ai_saved(request):
    """Add a model to the list (``default`` makes it the default)."""
    return _ai_action(lambda: ai_mod.add_model(request.data))


@api_view(["POST"])
def ai_saved_edit(request):
    return _ai_action(lambda: ai_mod.edit_model(str(request.data.get("id") or ""), request.data))


@api_view(["POST"])
def ai_saved_default(request):
    return _ai_action(lambda: ai_mod.make_default(str(request.data.get("id") or "")))


@api_view(["POST"])
def ai_saved_remove(request):
    return _ai_action(lambda: ai_mod.remove_model(str(request.data.get("id") or "")))


@api_view(["POST"])
def ai_key_remove(request):
    return _ai_action(lambda: ai_mod.remove_key(str(request.data.get("provider") or "")))


@api_view(["POST"])
def ai_models(request):
    try:
        models = ai_mod.list_models(
            str(request.data.get("provider") or ""),
            str(request.data.get("base_url") or ""),
            str(request.data.get("api_key") or ""),
        )
    except ai_mod.AIError as e:
        return _ai_error(e)
    ai_mod.remember_url(str(request.data.get("provider") or ""), str(request.data.get("base_url") or ""))
    return Response({"models": models})


@api_view(["POST"])
def ai_test(request):
    try:
        text = ai_mod.complete("You are a connection test. Reply with exactly: OK", "Reply with OK.")
    except ai_mod.AIError as e:
        return _ai_error(e)
    return Response({"ok": True, "reply": text[:200]})


def _doc_from(request):
    doc_id = request.data.get("doc")
    return get_doc(doc_id, include_trashed=False) if doc_id else None


@api_view(["POST"])
def ai_write(request):
    prompt = str(request.data.get("prompt", "")).strip()
    if not prompt:
        return bad("Tell the assistant what to write.")
    doc = _doc_from(request)
    context, truncated = ai_mod.page_context(doc)
    selection = str(request.data.get("selection", "")).strip()
    parts = []
    if context:
        parts.append(f"<page>\n{context}\n</page>")
    if selection:
        parts.append(f"<current_block>\n{selection}\n</current_block>")
    parts.append(f"Request: {prompt}")
    try:
        text = ai_mod.complete(ai_mod.WRITE_SYSTEM, "\n\n".join(parts))
    except ai_mod.AIError as e:
        return _ai_error(e)
    return Response({"markdown": text, "truncated": truncated})


@api_view(["POST"])
def ai_cards(request):
    prompt = str(request.data.get("prompt", "")).strip()
    doc = _doc_from(request)
    if not prompt and not doc:
        return bad("Give a topic, paste some text, or choose a page.")
    try:
        count = max(1, min(50, int(request.data.get("count") or 10)))
    except (TypeError, ValueError):
        count = 10
    context, truncated = ai_mod.page_context(doc)
    parts = [f"<source>\n{context}\n</source>"] if context else []
    if prompt:
        parts.append(f"<request>\n{prompt}\n</request>")
    parts.append(f"Write about {count} flashcards.")
    try:
        data = ai_mod.parse_json(ai_mod.complete(ai_mod.CARDS_SYSTEM, "\n\n".join(parts)))
    except ai_mod.AIError as e:
        return _ai_error(e)
    if isinstance(data, dict):
        data = data.get("cards") or []
    cards = []
    for c in data if isinstance(data, list) else []:
        if not isinstance(c, dict):
            continue
        kind = c.get("kind") if c.get("kind") in ("basic", "cloze", "concept") else "basic"
        front, back = str(c.get("front", "")).strip(), str(c.get("back", "")).strip()
        if not front or (kind != "cloze" and not back) or (kind == "cloze" and "{{" not in front):
            continue
        cards.append({"kind": kind, "front": front[:2000], "back": back[:4000]})
    if not cards:
        return bad("The assistant did not return any usable cards. Try rephrasing.")
    return Response({"cards": cards, "truncated": truncated})


@api_view(["POST"])
def ai_template(request):
    prompt = str(request.data.get("prompt", "")).strip()
    if not prompt:
        return bad("Describe the template you want.")
    try:
        data = ai_mod.parse_json(ai_mod.complete(ai_mod.TEMPLATE_SYSTEM, prompt))
    except ai_mod.AIError as e:
        return _ai_error(e)
    if not isinstance(data, dict) or not str(data.get("markdown", "")).strip():
        return bad("The assistant did not return a usable template. Try rephrasing.")
    from .views_db import template_json
    with tenancy.atomic():
        t = Document.objects.create(is_template=True, title=str(data.get("title") or "New template")[:500],
                                    icon=str(data.get("icon") or "")[:8])
        blocks = porting.insert_trees(t, porting.markdown_to_trees(str(data["markdown"]), porting.Ctx()))
        porting.finish_doc(t, blocks)
    return Response(template_json(t), status=201)


# ------------------------------------------------------------- Intelligence

from . import agent  # noqa: E402
from .models import Chat  # noqa: E402


def chat_json(c: Chat, full=False) -> dict:
    out = {"id": str(c.id), "title": c.title or "New chat", "updated_at": c.updated_at.isoformat(),
           "created_at": c.created_at.isoformat(), "ai": dict(c.ai_override or {})}
    if full:
        # The model this chat really uses, with the workspace's filled in where the chat chose none.
        resolved = ai_mod.config_for_chat(c.ai_override)
        out["resolved"] = {"provider": resolved["provider"], "model": resolved["model"], "base_url": resolved["base_url"]}
        if resolved.get("provider") == ai_mod.PRIVATE:
            out["resolved"].update(private_id=resolved.get("private_id") or "", name=resolved.get("name") or "")
        out["messages"] = c.transcript
        out["pending"] = agent.pending_json(c)
        out["granted"] = agent._perms(c)["granted"]
    return out


def _mail_ok(request) -> bool:
    """The same rule as /api/mail (mail/api/guard.py): two-factor on, and this session passed it."""
    from accounts import totp
    user = request.user
    return bool(user and user.is_authenticated and totp.enabled(user) and totp.session_verified(request))


@api_view(["GET", "POST"])
def chats(request):
    if request.method == "POST":
        try:
            if request.data.get("ai"):
                override = ai_mod.chat_override(request.data.get("ai"))
            else:  # no model picked: the private model chosen for Intelligence (or for mail questions), if any
                override = ai_mod.new_chat_override(str(request.data.get("purpose") or ""))
        except ai_mod.AIError as e:
            return _ai_error(e)
        c = Chat.objects.create(title=str(request.data.get("title") or "")[:200], ai_override=override)
        return Response(chat_json(c, True), status=201)
    return Response([chat_json(c) for c in Chat.objects.all()[:200]])


def _get_chat(chat_id) -> Chat:
    c = Chat.objects.filter(id=as_uuid(chat_id)).first()
    if not c:
        raise Http404
    return c


@api_view(["GET", "PATCH", "DELETE"])
def chat_detail(request, chat_id):
    c = _get_chat(chat_id)
    if request.method == "DELETE":
        c.delete()
        return Response(status=204)
    if request.method == "PATCH":
        if "title" in request.data:
            c.title = str(request.data.get("title") or "")[:200]
        if "ai" in request.data:
            # This chat's own model; null or {} goes back to the workspace's.
            try:
                c.ai_override = ai_mod.chat_override(request.data.get("ai"))
            except ai_mod.AIError as e:
                return _ai_error(e)
        c.save(update_fields=["title", "ai_override", "updated_at"])
    return Response(chat_json(c, True))


@api_view(["POST"])
def chat_message(request, chat_id):
    c = _get_chat(chat_id)
    text = str(request.data.get("text") or "").strip()
    if not text:
        return bad("Write a message first.")
    mail_thread = request.data.get("mail_thread")
    if mail_thread is not None:
        # Reading mail needs the same two-factor session as /api/mail (mail/api/guard.py).
        from accounts import site

        if not site.get_all().get("allow_mail", True) or not _mail_ok(request):
            return bad("Mail needs two-factor sign-in on this device.")
    try:
        agent.chat_turn(c, text[:20000], request.data.get("page"), mail_ok=_mail_ok(request), mail_thread=mail_thread)
    except ai_mod.AIError as e:
        return _ai_error(e)
    return Response(chat_json(c, True))


@api_view(["POST"])
def chat_permission(request, chat_id):
    """Answer a permission request: {"id": pending id, "decision": "once" | "chat" | "deny"}."""
    c = _get_chat(chat_id)
    try:
        agent.answer_permission(c, str(request.data.get("id") or ""), str(request.data.get("decision") or ""),
                                mail_ok=_mail_ok(request))
    except ai_mod.AIError as e:
        return _ai_error(e)
    return Response(chat_json(c, True))


def _chat_stream(c, go):
    """Answer as server-sent events (kern/streaming.py): "live" with the answer being written, then "done"
    with the chat as the plain endpoint returns it, or "error". Setup problems still answer plainly."""
    from kern import streaming

    resolved = ai_mod.config_for_chat(c.ai_override)
    if resolved.get("missing"):
        return Response({"detail": "This chat's private model was removed. Pick another model for it."}, status=409)
    if not ai_mod.is_ready(resolved):
        return Response({"detail": "The AI assistant is not set up yet. Choose a provider in Settings → AI.", "setup": True}, status=409)

    def work(emit):
        go(emit)
        c.refresh_from_db()
        return {"chat": chat_json(c, True)}

    return streaming.respond(work, (ai_mod.AIError,))


@api_view(["POST"])
def chat_message_stream(request, chat_id):
    """POST /chats/<id>/message, streamed."""
    c = _get_chat(chat_id)
    text = str(request.data.get("text") or "").strip()
    if not text:
        return bad("Write a message first.")
    mail_thread, page, mail_ok = request.data.get("mail_thread"), request.data.get("page"), _mail_ok(request)
    if mail_thread is not None:
        from accounts import site

        if not site.get_all().get("allow_mail", True) or not mail_ok:
            return bad("Mail needs two-factor sign-in on this device.")
    return _chat_stream(c, lambda emit: agent.chat_turn(c, text[:20000], page, mail_ok=mail_ok, mail_thread=mail_thread, emit=emit))


@api_view(["POST"])
def chat_permission_stream(request, chat_id):
    """POST /chats/<id>/permission, streamed."""
    c = _get_chat(chat_id)
    pid, decision, mail_ok = str(request.data.get("id") or ""), str(request.data.get("decision") or ""), _mail_ok(request)
    return _chat_stream(c, lambda emit: agent.answer_permission(c, pid, decision, mail_ok=mail_ok, emit=emit))


@api_view(["DELETE"])
def chat_grant(request, chat_id, scope):
    """Take back an "allow in this chat" permission."""
    c = _get_chat(chat_id)
    perms = dict(c.permissions or {})
    perms["granted"] = [s for s in perms.get("granted") or [] if s != scope]
    c.permissions = perms
    c.save(update_fields=["permissions"])
    return Response(chat_json(c, True))
