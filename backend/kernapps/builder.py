"""The AI builder: a conversation that writes and fixes one app.

Runs in the apps worker (not the web server) because a turn can take minutes: the model reads and
writes the app's files, deploys, reads the logs and tries the app over HTTP until it works. It uses
the owner's AI provider (Settings → AI), so it runs with the owner's tenant active.

File changes are collected during a turn and committed together when the model deploys (or when the
turn ends), as an ordinary commit on the app's branch: every change is in the repository's history.
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import re
import time

from django.db import close_old_connections, connections
from django.utils import timezone

from kern import openrouter, tenancy
from notes import ai

from . import core, dbexplore, deploy, source, tasks
from .models import App, BuilderChat, Deployment

log = logging.getLogger("kern.apps")

MAX_STEPS = 40
MAX_TOKENS = 64000
CONCURRENT = 2
MAX_HISTORY_BYTES = 1_500_000
DEPLOY_WAIT = deploy.BUILD_TIMEOUT + 120
MAX_TOOL_RESULT = 20_000  # characters of a database answer handed to the model
READ_MAX_CHARS = 200_000  # a file longer than this is read in numbered parts (read_file)
SEARCH_MAX_MATCHES = 100  # search_files stops after this many lines
SEARCH_MAX_CHARS = 20_000  # and after this many characters of answer
SEARCH_FILE_MAX = 200_000  # bytes: bigger files are not searched
SEARCH_LINE_MAX = 2_000  # characters of a line that are matched (bounds what a regular expression can cost)
BATCH_MAX_FILES = 20  # write_files: most files in one call

SYSTEM = """You build and maintain one small web app that runs on the user's own server, inside Kern
(their self-hosted workspace). You work on the app's files through the tools, deploy it, and check that
it works. Be the careful, practical engineer who ships something that works today.

How apps run on Kern:
- Each app is served at /<path>/ on the user's server (the path is in the context). Kern removes that
  prefix before requests reach the app, so the server sees "/" and "/api/x". In HTML and JavaScript
  ALWAYS use relative URLs ("api/items", "style.css", never "/api/items"), so the app works under its path.
- A server app must listen on 127.0.0.1 and the port in the PORT environment variable.
- Keep data in the folder in APP_DATA_DIR (it survives deploys). SQLite is a good default.
- Runtimes: static (HTML/CSS/JS only, no server), python (python 3; app.py/main.py/server.py; a
  requirements.txt is installed into a venv), node (package.json; dependencies are installed with npm,
  "npm run build" runs if present, "npm start" or server.js starts it).
- Prefer no dependencies: Python's standard library (http.server, sqlite3, json) or Node's built-in
  modules are enough for most of these apps and never break on install.
- Add .kern/app.yml to say how to run it, e.g.:
    runtime: python
    start: python app.py
    health: /healthz      # a path that answers 200 once the app is ready
- Who can open the app is set in Kern (only the owner by default). Kern sends the signed-in Kern
  user's name in the X-Kern-User header, and X-Kern-App-Secret with the value of the KERN_APP_SECRET
  environment variable: trust X-Kern-User only when that secret matches.
- REQUIRED: other programs on the server can reach the app's port directly, without going through Kern.
  So the app must refuse (403) every request whose X-Kern-App-Secret header is not exactly
  KERN_APP_SECRET (compare in constant time, e.g. hmac.compare_digest or crypto.timingSafeEqual), except
  its health check path (Kern checks that without the header). Kern adds the header to every request it
  forwards, public paths included, so this never locks out real visitors.
- Paths that devices or scripts must reach without signing in to Kern (e.g. an ingest API) must be
  public paths, and the app must check its own token there (e.g. a bearer token from an environment
  variable the user sets in Kern, or one generated into APP_DATA_DIR). You can't open paths yourself:
  tell the user which public path to add in the app's Settings (Public paths).

How to work:
- Look before you change: list_files to see the files, search_files to find where something is, then
  read_file. A big file comes in numbered parts (start_line, end_line); the numbers are not part of the file.
- Write complete files with write_file (several at once with write_files), or make small exact changes with
  edit_file (its text must match exactly once, or set replace_all to change every occurrence). Rename or move
  a file with move_file. None of this is live until you deploy.
- After changing files, call deploy. Read its result: if the build or start failed, fix the cause and
  deploy again. When it is live, try it with http_request (e.g. GET / and the API routes) and look at
  read_logs for errors.
- To check what the app stored, use query_db (read-only SQL on the SQLite files in APP_DATA_DIR; start with
  SELECT name, sql FROM sqlite_master). To see what is running (processes, CPU, memory, deployments in
  progress), use list_processes.
- Make it look good: a clean, modern, mobile-friendly design with light and dark mode
  (prefers-color-scheme), system fonts, comfortable spacing, clear empty states.
- Keep it small and readable: a few files, no frameworks or build steps unless asked for.
- When done, reply briefly: what the app does now, anything the user has to do (e.g. set an
  environment variable), and what you'd suggest next. Don't paste the code back."""


def tool(name, description, props, required=()):
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": props, "required": list(required),
                             "additionalProperties": False}}


S = {"type": "string"}
TOOLS = [
    tool("list_files", "List the app's files (with changes not deployed yet).", {}),
    tool("search_files", "Search the text of the app's files (deployed and not yet deployed) for a regular expression, "
                         "like grep. Returns path:line: text. Stops after 100 matches: narrow the pattern or path_glob then.",
         {"pattern": {"type": "string", "description": "A regular expression (plain words work too)."},
          "path_glob": {"type": "string", "description": "Only files whose path matches, e.g. \"*.py\" or \"static/*\"."}},
         ["pattern"]),
    tool("read_file", "Read one file of the app. A small file comes whole. For a big file, or with start_line/end_line, "
                      "the lines come numbered: the numbers are not part of the file, so never copy them into edit_file "
                      "or write_file. A read that is cut off says which start_line to ask for next.",
         {"path": S, "start_line": {"type": "integer", "description": "First line to show (1 is the first line)."},
          "end_line": {"type": "integer", "description": "Last line to show, inclusive. Default: to the end."}}, ["path"]),
    tool("write_file", "Create or replace a whole file.", {"path": S, "content": S}, ["path", "content"]),
    tool("write_files", "Create or replace several whole files in one step. All of them are checked first: if one is "
                        "wrong, none is saved.",
         {"files": {"type": "array", "maxItems": BATCH_MAX_FILES, "description": "The files to write.",
                    "items": {"type": "object", "properties": {"path": S, "content": S},
                              "required": ["path", "content"], "additionalProperties": False}}}, ["files"]),
    tool("edit_file", "Replace an exact piece of text in a file. The text must occur exactly once, unless replace_all "
                      "is true, which changes every occurrence (e.g. to rename something everywhere).",
         {"path": S, "old": S, "new": S,
          "replace_all": {"type": "boolean", "description": "Change every occurrence instead of exactly one. Default false."}},
         ["path", "old", "new"]),
    tool("move_file", "Rename or move one file of the app; its content moves with it. The old path is removed. "
                      "Not live until you deploy.",
         {"from": {"type": "string", "description": "The file's current path."}, "to": {"type": "string", "description": "The new path."}},
         ["from", "to"]),
    tool("delete_file", "Delete a file.", {"path": S}, ["path"]),
    tool("deploy", "Commit the changes made so far and deploy the app. Waits until it is live or has failed; "
                   "returns the result with the end of the build log and the app log.",
         {"message": {"type": "string", "description": "A short commit message: what changed."}}, ["message"]),
    tool("read_logs", "The newest lines of what the running app printed (stdout and stderr).",
         {"lines": {"type": "integer", "description": "How many lines (default 80)."}}),
    tool("http_request", "Send an HTTP request to the running app, as the owner would. The path is inside "
                         "the app (\"/\", \"/api/items\"). Returns status and the start of the body.",
         {"method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]}, "path": S,
          "body": {"description": "JSON value or text to send."},
          "headers": {"type": "object", "description": "Extra request headers."}}, ["method", "path"]),
    tool("query_db", "Run ONE read-only SQL statement (SELECT, WITH, EXPLAIN or PRAGMA table_info) on a SQLite "
                     "database in the app's data folder (APP_DATA_DIR). It can't change anything. Returns columns "
                     "and up to 100 rows. Start with: SELECT name, sql FROM sqlite_master.",
         {"sql": S, "file": {"type": "string", "description": "Database file relative to APP_DATA_DIR, e.g. "
                                                              "\"app.db\". Optional when there is only one."}}, ["sql"]),
    tool("list_processes", "What the app is running now: its state, the processes (pid, command, CPU %, memory, age), "
                           "the deployment being built, the ones waiting and whether the builder is busy.", {}),
    tool("update_settings", "Change the app's settings in Kern: description, icon (one emoji), public paths "
                            "(path prefixes reachable without signing in). Public paths can only be removed or "
                            "narrowed here; to open a new one, ask the user to add it in the app's Settings. "
                            "Only when the app needs it or the user asks.",
         {"description": S, "icon": S, "public_paths": {"type": "array", "items": S}}),
]


def _line_arg(value, default: int, name: str) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a whole number of lines.")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number of lines, not {value!r}.") from None


def _lines_of(text: str, needle: str, limit: int = 10) -> list[int]:
    """The line numbers where ``needle`` starts, the same non-overlapping matches str.count counts."""
    out, i = [], text.find(needle)
    while i != -1 and len(out) < limit:
        out.append(text.count("\n", 0, i) + 1)
        i = text.find(needle, i + len(needle))
    return out


class Stop(Exception):
    pass


class Session:
    """The tools, for one turn."""

    def __init__(self, app: App, chat: BuilderChat, call):
        self.app = app
        self.chat = chat
        self.call = call  # run a coroutine in the worker's loop (http_request)
        self.staged: dict[str, str | None] = {}
        self.actions: list[dict] = []
        self.last_save = 0.0

    # --------------------------------------------------------------- helpers

    def act(self, verb: str, detail: str = "", ok: bool | None = None):
        a = {"verb": verb, "detail": detail[:200]}
        if ok is not None:
            a["ok"] = ok
        self.actions.append(a)
        BuilderChat.objects.filter(pk=self.chat.pk).update(progress=self.actions, updated=timezone.now())

    def check_stop(self):
        if BuilderChat.objects.filter(pk=self.chat.pk, stop=True).exists():
            raise Stop()

    def _head(self):
        gd = source.git_dir(self.app, fetch=False)
        if not (gd / "HEAD").is_file():
            return gd, None
        try:
            return gd, source.resolve(self.app, gd)[0]
        except source.SourceError:
            return gd, None

    def _reader(self):
        """A function giving one file's text (the staged version, else the deployed one). The repository is
        resolved once, so reading many files (search_files) does not ask git again for each."""
        gd, sha = self._head()

        def read(rel: str) -> str | None:
            if rel in self.staged:
                return self.staged[rel]
            if not sha:
                return None
            blob = source.read_file(self.app, gd, sha, rel)
            return None if blob is None else blob.decode("utf-8", errors="replace")

        return read

    def _read(self, rel: str) -> str | None:
        return self._reader()(source.clean_rel(rel))

    def _read_text(self, rel: str) -> str | None:
        """Like _read, but a deployed file that is not UTF-8 text is refused, not copied with its bytes changed."""
        if rel in self.staged:
            return self.staged[rel]
        gd, sha = self._head()
        blob = source.read_file(self.app, gd, sha, rel) if sha else None
        if blob is None:
            return None
        try:
            return blob.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(f"{rel} is not a text file, so it can't be moved with this tool.")

    def _in_head(self, rel: str) -> bool:
        gd, sha = self._head()
        return bool(sha) and source.read_file(self.app, gd, sha, rel) is not None

    def _sizes(self) -> dict[str, int]:
        """Every file the app has now (deployed, and the changes not deployed yet) with its size in bytes."""
        gd, sha = self._head()
        files = {f["path"]: f["size"] for f in (source.list_files(self.app, gd, sha) if sha else [])}
        for p, c in self.staged.items():
            if c is None:
                files.pop(p, None)
            else:
                files[p] = len(c.encode())
        return files

    # ----------------------------------------------------------------- tools

    def list_files(self):
        files = self._sizes()
        self.act("Looked at the files", f"{len(files)} files")
        if not files:
            return "The app has no files yet."
        return "\n".join(f"{p}  ({n} bytes){'  [changed]' if p in self.staged else ''}" for p, n in sorted(files.items()))

    def search_files(self, pattern, path_glob=None):
        if not isinstance(pattern, str) or not pattern:
            return json.dumps({"error": "Give the text or regular expression to search for."})
        try:
            rx = re.compile(pattern)
        except re.error as e:
            return json.dumps({"error": f"That is not a valid regular expression ({e}). Use plain words or escape the "
                                        "special characters."})
        sizes = self._sizes()
        paths = sorted(sizes)
        if path_glob:
            paths = [p for p in paths if fnmatch.fnmatchcase(p, str(path_glob))]
        read = self._reader()
        rows, chars, searched, stopped = [], 0, 0, False
        for p in paths:
            if sizes[p] > SEARCH_FILE_MAX:
                continue
            text = read(p)
            if text is None or "\0" in text:  # not there, or not text
                continue
            searched += 1
            for n, line in enumerate(text.splitlines(), 1):
                if not rx.search(line[:SEARCH_LINE_MAX]):
                    continue
                shown = line.strip()
                row = f"{p}:{n}: {shown[:300]}{' …' if len(shown) > 300 else ''}"
                if len(rows) >= SEARCH_MAX_MATCHES or chars + len(row) > SEARCH_MAX_CHARS:
                    stopped = True
                    break
                rows.append(row)
                chars += len(row) + 1
            if stopped:
                break
        self.act("Searched the files", f"{pattern} ({len(rows)} lines)")
        if not rows:
            return f"No line matches {pattern!r} in {searched} text files."
        out = "\n".join(rows)
        if stopped:
            out += (f"\n…(stopped after {len(rows)} lines: there are more. Narrow the pattern or path_glob "
                    "to see the rest.)")
        return out

    def read_file(self, path, start_line=None, end_line=None):
        c = self._read(path)
        if c is None:
            return json.dumps({"error": f"{path} does not exist."})
        rel = source.clean_rel(path)
        if start_line is None and end_line is None and len(c) <= READ_MAX_CHARS:
            self.act("Read", rel)
            return c
        lines = c.splitlines()
        if not lines:
            self.act("Read", rel)
            return f"{rel} is empty."
        total = len(lines)
        first = _line_arg(start_line, 1, "start_line")
        last = min(_line_arg(end_line, total, "end_line"), total)
        if first < 1:
            raise ValueError("start_line must be 1 or more.")
        if first > total:
            raise ValueError(f"start_line {first} is past the end: {rel} has {total} lines.")
        if last < first:
            raise ValueError("end_line must be the same as or after start_line.")
        self.act("Read", f"{rel} (lines {first}-{last})")
        shown, used, out = first - 1, 0, []
        for n in range(first, last + 1):
            row = f"{n:>6}  {lines[n - 1][:READ_MAX_CHARS]}"
            if out and used + len(row) > READ_MAX_CHARS:
                break
            out.append(row)
            used += len(row) + 1
            shown = n
        text = f"{rel}: lines {first}-{shown} of {total} (the line numbers are not part of the file)\n" + "\n".join(out)
        if shown < last:
            text += (f"\n…(cut off after line {shown} of {total}. Read the rest with read_file start_line={shown + 1}"
                     f"{'' if last == total else f' and end_line={last}'}.)")
        return text

    def write_file(self, path, content):
        rel = source.clean_rel(path)
        if not isinstance(content, str):
            return json.dumps({"error": "content must be text."})
        existed = self._read(rel) is not None
        self.staged[rel] = content
        self.act("Edited" if existed else "Created", rel)
        return f"Saved {rel} ({len(content.encode())} bytes). Not live until you deploy."

    def edit_file(self, path, old, new, replace_all=False):
        rel = source.clean_rel(path)
        c = self._read(rel)
        if c is None:
            return json.dumps({"error": f"{rel} does not exist."})
        if not isinstance(old, str) or not old:
            return json.dumps({"error": "old must be the exact text to replace; it can't be empty."})
        if not isinstance(new, str):
            return json.dumps({"error": "new must be text."})
        every = replace_all is True or (isinstance(replace_all, str) and replace_all.strip().lower() == "true")
        n = c.count(old)
        if n == 0:
            return json.dumps({"error": f"The text to replace was not found in {rel}. It must match exactly, spaces and "
                                        "line breaks included: read those lines again (read_file with start_line and end_line)."})
        if n > 1 and not every:
            where = _lines_of(c, old)
            return json.dumps({"error": f"The text to replace occurs {n} times in {rel} (line"
                                        f"{'s' if len(where) > 1 else ''} {', '.join(map(str, where))}"
                                        f"{' and more' if n > len(where) else ''}); it must occur exactly once. "
                                        "Include more surrounding lines, or set replace_all to true to change all of them."})
        self.staged[rel] = c.replace(old, new) if every else c.replace(old, new, 1)
        self.act("Edited", rel if n == 1 else f"{rel} ({n} places)")
        return f"Edited {rel}" + (f" ({n} places)" if every and n > 1 else "") + ". Not live until you deploy."

    def write_files(self, files):
        """Every file is checked before any is staged: one wrong item saves nothing."""
        if not isinstance(files, list) or not files:
            return json.dumps({"error": "files must be a list of {path, content} objects, with at least one file."})
        if len(files) > BATCH_MAX_FILES:
            return json.dumps({"error": f"At most {BATCH_MAX_FILES} files per call. Nothing was saved; write the rest in another call."})
        batch: dict[str, str] = {}
        for i, f in enumerate(files, 1):
            if (not isinstance(f, dict) or set(f) != {"path", "content"} or not isinstance(f["path"], str)
                    or not isinstance(f["content"], str)):
                return json.dumps({"error": f"File {i} must be an object with exactly a text path and a text content. "
                                            "Nothing was saved."})
            try:
                rel = source.clean_rel(f["path"])
            except source.SourceError as e:
                return json.dumps({"error": f"File {i}: {e} Nothing was saved."})
            if rel in batch:
                return json.dumps({"error": f"{rel} is in the list twice. Nothing was saved."})
            batch[rel] = f["content"]
        self.staged.update(batch)
        self.act("Wrote files", f"{len(batch)}: " + ", ".join(batch))
        return f"Saved {len(batch)} files: {', '.join(batch)}. Not live until you deploy."

    def move_file(self, to, **args):
        """``from`` is a word of Python's, so it arrives as a keyword argument of its own."""
        old_path = args.pop("from", None)
        if args:
            raise TypeError(f"unexpected arguments: {', '.join(args)}")
        if not isinstance(old_path, str) or not isinstance(to, str):
            return json.dumps({"error": "Give the current path as from and the new path as to."})
        old, new = source.clean_rel(old_path), source.clean_rel(to)
        if old == new:
            return json.dumps({"error": f"{old} is already called that."})
        text = self._read_text(old)
        if text is None:
            return json.dumps({"error": f"{old} does not exist."})
        if self._read(new) is not None:
            return json.dumps({"error": f"{new} already exists. Delete it first, or choose another path."})
        if self._in_head(old):
            self.staged[old] = None  # removed when deployed
        else:
            self.staged.pop(old, None)  # only ever in this turn's changes: just forget it
        self.staged[new] = text
        self.act("Moved", f"{old} → {new}")
        return f"Moved {old} to {new}. Not live until you deploy."

    def delete_file(self, path):
        rel = source.clean_rel(path)
        if self._read(rel) is None:
            return json.dumps({"error": f"{rel} does not exist."})
        self.staged[rel] = None
        self.act("Deleted", rel)
        return f"Deleted {rel}. Not live until you deploy."

    def commit(self, message: str) -> str | None:
        if not self.staged:
            return None
        username = self._owner_name()
        sha = source.commit(self.app, dict(self.staged), message or "Changes by the AI builder",
                            f"{username} (AI builder)", "kern:ai")
        self.staged = {}
        return sha

    def _owner_name(self) -> str:
        from django.contrib.auth.models import User

        return User.objects.filter(pk=self.app.owner).values_list("username", flat=True).first() or "Kern"

    def deploy(self, message=""):
        sha = self.commit(message)
        if sha is None:
            gd, sha = self._head()
            if not sha:
                return json.dumps({"error": "There is nothing to deploy: write the app's files first."})
        dep = deploy.queue(self.app, "ai", "AI builder", sha=sha, subject=message or "")
        App.objects.filter(pk=self.app.pk).update(enabled=True)
        self.act("Deploying", f"#{dep.number}: {message}"[:200])
        start = time.monotonic()
        while time.monotonic() - start < DEPLOY_WAIT:
            self.check_stop()
            dep.refresh_from_db()
            if dep.status in ("live", "failed", "cancelled"):
                break
            time.sleep(1.5)
        build_log = deploy.tail(core.deploy_log(self.app.id, dep.number), 3500)
        ok = dep.status == "live"
        self.actions[-1] = {"verb": f"Deployed #{dep.number}" if ok else f"Deploy #{dep.number} failed",
                            "detail": message[:200] if ok else dep.error[:200], "ok": ok}
        BuilderChat.objects.filter(pk=self.chat.pk).update(progress=self.actions)
        out = {"deployment": dep.number, "status": dep.status, "error": dep.error, "build_log_end": build_log}
        if ok:
            time.sleep(1)
            out["app_log_end"] = deploy.tail(core.app_log(self.app.id), 2000)
            out["url_path"] = f"/{self.app.slug}/"
        elif dep.status not in ("failed", "cancelled"):
            out["note"] = "Still not finished; check again later with read_logs."
        return json.dumps(out)

    def read_logs(self, lines=80):
        lines = max(5, min(400, int(lines or 80)))
        text = deploy.tail(core.app_log(self.app.id), 200_000)
        self.act("Read the logs")
        return "\n".join(text.splitlines()[-lines:]) or "(The log is empty.)"

    def http_request(self, method, path, body=None, headers=None):
        from .gateway import call_app

        sup = self.call.sup
        rt = sup.apps.get(self.app.id)
        result = self.call(call_app(sup, rt, method, path, body, headers or {}))
        status = result.get("status")
        self.act("Tried", f"{method} {path} → {status if status else result.get('error', '')[:80]}",
                 ok=bool(status and status < 500) if status or result.get("error") else None)
        return json.dumps(result)

    def query_db(self, sql, file=None):
        try:
            rel = dbexplore.pick_file(self.app.id, file)
            out = dbexplore.run_query(self.app.id, rel, sql, max_rows=100)
        except dbexplore.DbError as e:
            self.act("Queried the database", str(e), ok=False)
            return json.dumps({"error": str(e)})
        self.act("Queried the database", f"{rel}: {str(sql).strip()[:120]}", ok=True)
        out["file"] = rel
        text = json.dumps(out, default=str)
        if len(text) > MAX_TOOL_RESULT:
            while out["rows"] and len(text) > MAX_TOOL_RESULT:
                out["rows"] = out["rows"][: max(0, len(out["rows"]) // 2)]
                out["truncated"] = True
                text = json.dumps(out, default=str)
        return text

    def list_processes(self):
        sup = self.call.sup
        status = sup.status()
        live = (status.get("apps") or {}).get(str(self.app.id))
        self.app.refresh_from_db(fields=["state", "state_detail", "enabled"])
        out = tasks.build(self.app, live, sup.processes(self.app.id), worker_up=True)
        self.act("Looked at the processes", f"{len(out['processes'])} running")
        return json.dumps(out, default=str)

    def update_settings(self, description=None, icon=None, public_paths=None):
        """Only the fields given are written (a change the user made during the turn survives). The model may
        close public paths but never open one: what it reads (rows posted to a public path, request bodies,
        logs) can be written by anyone, and an injected "make /api public" must not open the app."""
        fields, changed, refused = {}, [], []
        if description is not None:
            fields["description"] = str(description)[:300]
            changed.append("description")
        if icon:
            fields["icon"] = str(icon)[:16]
            changed.append("icon")
        if public_paths is not None:
            current = App.objects.filter(pk=self.app.pk).values_list("public_paths", flat=True).first() or []
            wanted = core.clean_public_paths(public_paths)
            refused = [p for p in wanted if not core.under_paths(p, current)]
            if not refused:
                fields["public_paths"] = wanted
                changed.append("public paths: " + (", ".join(wanted) or "none"))
        if fields:
            App.objects.filter(pk=self.app.pk).update(**fields, updated=timezone.now())
            for k, v in fields.items():
                setattr(self.app, k, v)
            deploy.kick()
        if refused:
            self.act("Asked to open public paths", ", ".join(refused), ok=False)
            return json.dumps({
                "saved": "; ".join(changed) or "nothing",
                "error": "You can't open public paths. Ask the user to add these in the app's Settings "
                         f"(Public paths) if the app needs them: {', '.join(refused)}. The public paths are unchanged."})
        self.act("Changed settings", "; ".join(changed))
        return "Saved: " + ("; ".join(changed) or "nothing")


def _execute(sess: Session, name: str, args: dict) -> str:
    fn = getattr(sess, name, None) if name in {t["name"] for t in TOOLS} else None
    if fn is None:
        return json.dumps({"error": f"Unknown tool {name}."})
    try:
        r = fn(**(args or {}))
    except Stop:
        raise
    except TypeError as e:
        return json.dumps({"error": f"Bad arguments: {e}"})
    except (source.SourceError, core.PlanError, ValueError) as e:
        return json.dumps({"error": str(e)})
    except Exception as e:  # keep the turn going; the model can react
        log.exception("builder tool %s failed", name)
        return json.dumps({"error": f"Kern hit an error: {e}"})
    return r if isinstance(r, str) else json.dumps(r, default=str)


def _context(app: App, sess: Session) -> str:
    dep = app.deployments.order_by("-number").first()
    gd, sha = sess._head()
    files = [f["path"] for f in source.list_files(app, gd, sha)] if sha else []
    lines = [
        f"App: {app.name} — served at /{app.slug}/ (Kern strips /{app.slug} before requests reach it: "
        f"{'yes' if app.strip_prefix else 'no'}).",
        f"Description: {app.description or '(none)'}",
        f"Who can open it: {dict(App._meta.get_field('access').choices)[app.access]}. Public paths: {', '.join(app.public_paths or []) or 'none'}.",
        f"State: {app.state}{' — ' + app.state_detail if app.state_detail else ''}.",
        f"Code: {'Kern repository ' + app.repo if app.source == 'kern' else app.git_url}, branch {app.branch}.",
        f"Environment variables set in Kern: {', '.join(sorted(core.get_env(app))) or 'none'}.",
        f"Files: {', '.join(files[:80]) or 'none yet'}{' …' if len(files) > 80 else ''}.",
    ]
    if dep:
        lines.append(f"Newest deployment: #{dep.number}, {dep.status}{' — ' + dep.error if dep.error else ''}.")
    lines.append(f"Today is {timezone.localdate():%A %Y-%m-%d}.")
    return "\n".join(lines)


# ---------------------------------------------------------------------- loops


def _anthropic_loop(cfg, sess: Session, messages: list, key: str) -> str:
    import anthropic

    client = anthropic.Anthropic(api_key=key, timeout=600.0, max_retries=2)
    use_fallbacks = cfg["model"] in ("claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2", "claude-sonnet-5-5")
    reply = ""
    for _ in range(MAX_STEPS):
        sess.check_stop()
        kwargs = dict(model=cfg["model"], max_tokens=MAX_TOKENS, system=SYSTEM, tools=TOOLS, messages=messages)
        if cfg["model"].startswith(ai.EFFORT_MODELS):
            kwargs["output_config"] = {"effort": "high"}  # writing and debugging code repays the extra thought
        try:
            if use_fallbacks:
                with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs) as s:
                    msg = s.get_final_message()
            else:
                with client.messages.stream(**kwargs) as s:
                    msg = s.get_final_message()
        except anthropic.AuthenticationError:
            raise ai.AIError("Anthropic rejected the API key. Check it in Settings → AI.")
        except anthropic.NotFoundError:
            raise ai.AIError(f"Model “{cfg['model']}” was not found. Check Settings → AI.")
        except anthropic.RateLimitError:
            raise ai.AIError("Anthropic's rate limit was reached. Try again in a minute.")
        except anthropic.BadRequestError as e:
            raise ai.AIError(f"Anthropic refused the request: {e.message}")
        except anthropic.APIStatusError as e:
            raise ai.AIError(f"Anthropic returned an error ({e.status_code}). Try again shortly.")
        except anthropic.APIConnectionError:
            raise ai.AIError("Could not reach Anthropic.")
        # Keep the assistant turn exactly as returned (thinking blocks included) so the history stays valid.
        content = [b.model_dump(mode="json", exclude_none=True) for b in msg.content]
        messages.append({"role": "assistant", "content": content})
        text = "".join(b.text for b in msg.content if b.type == "text").strip()
        if text:
            reply = text
        if msg.stop_reason == "refusal":
            return "I can't help with that request."
        if msg.stop_reason == "pause_turn":
            continue
        calls = [b for b in msg.content if b.type == "tool_use"]
        if msg.stop_reason == "max_tokens" and calls:
            # A cut-off tool call has incomplete input: say so instead of running it.
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": c.id, "is_error": True,
                 "content": "Your answer was cut off before this call was complete. Write smaller files or use edit_file."}
                for c in calls]})
            continue
        if not calls:
            return reply
        results = []
        for c in calls:
            results.append({"type": "tool_result", "tool_use_id": c.id, "content": _execute(sess, c.name, c.input or {})})
        messages.append({"role": "user", "content": results})
    return (reply + "\n\n(I stopped after many steps. Ask me to continue.)").strip()


def _openai_loop(cfg, sess: Session, messages: list, key: str) -> str:
    import urllib.error
    import urllib.request

    tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
             for t in TOOLS]
    reply = ""
    for _ in range(MAX_STEPS):
        sess.check_stop()
        body = json.dumps({"model": cfg["model"], "messages": [{"role": "system", "content": SYSTEM}, *messages],
                           "tools": tools, "max_tokens": ai.MAX_TOKENS}).encode()
        headers = {"Content-Type": "application/json", **openrouter.headers(cfg["base_url"]),
                   **({"Authorization": f"Bearer {key}"} if key else {})}
        req = urllib.request.Request(cfg["base_url"] + "/chat/completions", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=600) as res:
                data = json.loads(res.read().decode())
        except urllib.error.HTTPError as e:
            raise ai.AIError(f"The provider returned an error ({e.code}). Does this model support tools?")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ai.AIError(f"Could not reach {cfg['base_url']} ({getattr(e, 'reason', e)}).")
        try:
            m = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise ai.AIError("The provider sent an answer Kern could not read.")
        entry = {"role": "assistant", "content": m.get("content") or ""}
        if m.get("tool_calls"):
            entry["tool_calls"] = m["tool_calls"]
        messages.append(entry)
        if m.get("content"):
            reply = m["content"]
        if not m.get("tool_calls"):
            return reply
        for call in m["tool_calls"]:
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except ValueError:
                args = None
            result = (json.dumps({"error": "The arguments were not valid JSON."}) if not isinstance(args, dict)
                      else _execute(sess, call["function"]["name"], args))
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
    return (reply + "\n\n(I stopped after many steps. Ask me to continue.)").strip()


def _close_dangling(family: str, messages: list) -> None:
    """After a stop in the middle of tool calls, answer the open calls so the history stays valid."""
    last = messages[-1] if messages else None
    if not last or last.get("role") != "assistant":
        return
    if family == "anthropic":
        ids = [b["id"] for b in last.get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_use"]
        if ids:
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": i, "is_error": True, "content": "Stopped by the user."} for i in ids]})
    else:
        for c in last.get("tool_calls") or []:
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": "Stopped by the user."})


def run_turn(chat_id: int, call) -> None:
    """One message of the conversation, start to end. Runs in a worker thread."""
    close_old_connections()
    try:
        chat = BuilderChat.objects.select_related("app").filter(pk=chat_id, status="queued").first()
        if chat is None:
            return
        BuilderChat.objects.filter(pk=chat.pk).update(status="running", progress=[])
        app = chat.app
        sess = Session(app, chat, call)
        text = chat.pending
        error = False
        with tenancy.use(app.owner):
            try:
                cfg = ai.config(app.slug)
                if not ai.public_config(app.slug)["configured"]:
                    raise ai.AIError("The AI assistant is not set up yet. Choose a provider in Settings → AI.")
                key = ai.api_key(app.slug)
                family = "anthropic" if cfg["provider"] == "anthropic" else "openai"
                history = chat.history if chat.provider == family else [
                    {"role": t["role"], "content": t["text"]} for t in chat.transcript[:-1] if t.get("text")]
                if len(json.dumps(history)) > MAX_HISTORY_BYTES:
                    # Too long to send again: carry on from the visible conversation only.
                    history = [{"role": t["role"], "content": t["text"]} for t in chat.transcript[-20:-1] if t.get("text")]
                messages = [*history, {"role": "user", "content": f"<context>\n{_context(app, sess)}\n</context>\n\n{text}"}]
                loop = _anthropic_loop if family == "anthropic" else _openai_loop
                try:
                    reply = loop(cfg, sess, messages, key)
                except Stop:
                    reply = "Stopped."
                    _close_dangling(family, messages)
                if sess.staged:
                    # Changes the model made but did not deploy: keep them (a commit; auto-deploy picks it up).
                    try:
                        sess.commit("Changes by the AI builder")
                        sess.act("Saved the changes", "committed; deploying" if app.auto_deploy else "committed")
                    except source.SourceError as e:
                        sess.act("Could not save the changes", str(e), ok=False)
                chat.history = messages
                chat.provider = family
            except ai.AIError as e:
                reply, error = str(e), True
            except Exception as e:
                log.exception("builder turn failed")
                reply, error = f"Something went wrong: {e}", True
        turn = {"role": "assistant", "text": reply or "Done.", "actions": sess.actions, "at": timezone.now().isoformat()}
        if error:
            turn["error"] = True
        BuilderChat.objects.filter(pk=chat.pk).update(
            transcript=[*chat.transcript, turn], history=chat.history, provider=chat.provider,
            status="idle", pending="", progress=[], stop=False, updated=timezone.now())
    finally:
        connections.close_all()


class Builder:
    """Picks up queued messages and runs them, a few at a time."""

    def __init__(self, sup):
        self.sup = sup
        self.running: dict[int, asyncio.Task] = {}
        self.recovered = False

    async def poll(self):
        from .supervisor import db

        if not self.recovered:
            await db(self._recover)
            self.recovered = True
        if len(self.running) >= CONCURRENT:
            return
        ids = await db(lambda: list(BuilderChat.objects.filter(status="queued").order_by("updated").values_list("pk", flat=True)))
        loop = asyncio.get_running_loop()

        def call(coro):
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=60)

        call.sup = self.sup
        for pk in ids:
            if pk in self.running or len(self.running) >= CONCURRENT:
                continue
            task = asyncio.create_task(asyncio.to_thread(run_turn, pk, call))
            self.running[pk] = task
            task.add_done_callback(lambda _t, pk=pk: (self.running.pop(pk, None), self.sup.wake.set()))

    @staticmethod
    def _recover():
        for c in BuilderChat.objects.filter(status="running"):
            c.transcript = [*c.transcript, {"role": "assistant", "text": "(Interrupted: the apps service restarted. Send the message again.)",
                                            "error": True, "at": timezone.now().isoformat()}]
            c.status, c.pending, c.progress = "idle", "", []
            c.save()

    async def shutdown(self):
        for pk in list(self.running):
            await asyncio.to_thread(lambda: BuilderChat.objects.filter(pk=pk).update(stop=True))
