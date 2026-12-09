"""Blog CMS for apps started from a blog template: posts are Markdown files with a small front matter in
``posts/``; every save commits the post together with a regenerated ``posts/index.json`` the site reads."""
from __future__ import annotations

import json
import re
from datetime import date

from . import source

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
MARKER = "posts/index.json"


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:80].strip("-")
    return s or "post"


def parse(text: str) -> tuple[dict, str]:
    meta: dict = {}
    body = text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.S)
    if m:
        body = text[m.end():]
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip():
                meta[k.strip().lower()] = v.strip()
    return meta, body


def render(meta: dict, body: str) -> str:
    def one(v):
        return str(v or "").replace("\n", " ").strip()

    head = "\n".join(f"{k}: {one(meta.get(k))}" for k in ("title", "date", "summary", "draft"))
    return f"---\n{head}\n---\n\n{body.strip()}\n"


def _post(path: str, blob: bytes) -> dict:
    meta, body = parse(blob.decode("utf-8", errors="replace"))
    slug = path[len("posts/"):-len(".md")]
    return {"slug": slug, "title": meta.get("title") or slug, "date": meta.get("date", ""),
            "summary": meta.get("summary", ""), "draft": meta.get("draft", "").lower() == "true", "body": body.strip()}


def posts(app, gd, sha) -> list[dict] | None:
    """All posts (newest first), or None when the app is not a blog."""
    files = source.list_files(app, gd, sha)
    paths = {f["path"] for f in files}
    if MARKER not in paths:
        return None
    out = []
    for p in sorted(paths):
        if p.startswith("posts/") and p.endswith(".md") and p.count("/") == 1:
            blob = source.read_file(app, gd, sha, p)
            if blob is not None:
                out.append(_post(p, blob))
    out.sort(key=lambda x: (x["date"], x["slug"]), reverse=True)
    return out


def index_json(items: list[dict]) -> str:
    pub = [{k: p[k] for k in ("slug", "title", "date", "summary")} for p in items if not p["draft"]]
    return json.dumps(pub, indent=1, ensure_ascii=False) + "\n"


def save(app, gd, sha, data: dict, author: str) -> tuple[str, str]:
    items = posts(app, gd, sha)
    if items is None:
        raise source.SourceError("This app is not a blog.")
    title = str(data.get("title") or "").strip()[:200]
    if not title:
        raise source.SourceError("Give the post a title.")
    old = str(data.get("slug") or "")
    slug = str(data.get("new_slug") or old or slugify(title)).strip().lower()
    if not SLUG.match(slug):
        raise source.SourceError("The address can use lowercase letters, numbers and dashes.")
    if slug != old and any(p["slug"] == slug for p in items):
        raise source.SourceError(f"There is already a post at “{slug}”.")
    meta = {"title": title, "date": str(data.get("date") or date.today().isoformat())[:10],
            "summary": str(data.get("summary") or "").strip()[:300], "draft": "true" if data.get("draft") else "false"}
    body = str(data.get("body") or "")
    entry = {"slug": slug, "draft": meta["draft"] == "true", **{k: meta[k] for k in ("title", "date", "summary")}}
    rest = [p for p in items if p["slug"] not in (old, slug)]
    changes: dict = {f"posts/{slug}.md": render(meta, body), MARKER: index_json(rest + [entry])}
    if old and old != slug:
        changes[f"posts/{old}.md"] = None
    sha2 = source.commit(app, changes, f"{'Update' if old else 'New'} post: {title}", author, "kern:" + author)
    return sha2, slug


def delete(app, gd, sha, slug: str, author: str) -> str:
    items = posts(app, gd, sha)
    if items is None or not SLUG.match(slug):
        raise source.SourceError("No such post.")
    rest = [p for p in items if p["slug"] != slug]
    return source.commit(app, {f"posts/{slug}.md": None, MARKER: index_json(rest)}, f"Delete post: {slug}", author, "kern:" + author)
