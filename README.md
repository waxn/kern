# Kern

A self-hosted, multi-user knowledge base: an outliner-style block editor with
linked pages, tags with properties, Notion-style relational databases, templates,
transclusion and a knowledge graph. Django + DRF + SQLite (FTS5) on the backend,
Svelte 5 / SvelteKit on the frontend, all in Docker.

## Run it

```bash
docker compose up -d --build
```

Then open `http://<your server>:8420` (the port is `KERN_PORT`; pick an unusual
one in `.env`). The first visit shows the **setup wizard**:

1. **Setup code** (like `1A2B-3C4D-5E6F-7A8B`; dashes optional): printed in the server log,
   so only someone with access to the server can claim it: `docker compose logs backend`.
2. **Administrator**: your username and password.
3. **Access**: whether people can sign up (invite only / approve each / open),
   and whether visitors who are not signed in see a **public landing page** at `/`
   or go straight to the sign-in form.
4. **Server name** and whether git hosting is on.

Everything chosen there can be changed later under **Settings → Server**; add,
approve, disable and remove accounts under **Settings → Users**.

**Moving to a new server, or starting over:** on the second step of the wizard choose
**Restore from a backup** and upload a backup from Settings → Data & backups. It recreates
the account it was made with (same username and password) and, if that account was an
administrator, the server settings, then restores the whole workspace. Backups made before
this existed have no account in them; the wizard then asks for a username and password.
Other people's accounts are not part of your backup: each user restores their own after
signing up. An encrypted copy from S3 (`kern-….zip.age`) works too, with its recovery key.

- Data lives in the `kern_data` Docker volume and survives rebuilds,
  `docker compose down` and updates. Only `docker compose down -v` deletes it.
- Kern listens on `0.0.0.0` by default so you can reach it on a server. Set
  `KERN_BIND=127.0.0.1` in `.env` to keep it on the machine, for example behind a
  reverse proxy. Kern itself speaks plain HTTP: put it behind HTTPS (nginx, Traefik,
  Caddy, a tunnel such as Pangolin) and set `KERN_HTTPS=1` so the session cookie is `Secure`. Also set
  `KERN_TRUSTED_PROXIES` (see [Behind a reverse proxy](#behind-a-reverse-proxy)).
- Every other setting is an environment variable in `.env`; `.env.example` lists them all with
  their defaults. Only variables named in `docker-compose.yml` reach the containers.
- Update: `git pull && docker compose up -d --build`. Database migrations run
  automatically when the backend starts.
- **Upgrading from a version without accounts:** the first administrator you create
  takes over the existing notes, files and repositories, so nothing is lost.
- Logs: `docker compose logs backend` (and `mail`, `apps`, ...). Errors are logged with their
  traceback; `KERN_LOG_LEVEL=DEBUG|INFO|WARNING|ERROR` sets the detail (default `INFO`).

### Behind a reverse proxy

Kern limits sign-in attempts per address, so it needs to know each visitor's real address. Behind
another proxy, every request comes from that proxy, and until you tell Kern to trust it, all
visitors share one address: a burst of wrong passwords from anyone would then lock sign-in for
everybody for 15 minutes.

1. In `.env`: `KERN_BIND=127.0.0.1` (when the proxy runs on the same machine), `KERN_HTTPS=1`, and
   `KERN_TRUSTED_PROXIES` set to the proxy's address **as the web container sees it**, space
   separated if there are several (not commas). For a proxy on the same host that is the Docker
   network's gateway, shown by
   `docker network inspect kern_default -f '{{(index .IPAM.Config 0).Gateway}}'`
   (e.g. `KERN_TRUSTED_PROXIES=172.18.0.1`); for a proxy elsewhere on the LAN its own address,
   e.g. `192.168.1.10`. Empty (the default) trusts no proxy.
2. The proxy must pass the visitor's address in `X-Forwarded-For` (all of the ones below do).
   Kern's web container reads that header right to left and stops at the first address it does
   not trust, so a visitor cannot make one up.
3. `docker compose up -d` again.

```
# nginx (on the host)
location / {
	proxy_pass http://127.0.0.1:8420;
	proxy_set_header Host $host;
	proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
	proxy_set_header X-Forwarded-Proto $scheme;
	proxy_http_version 1.1;                    # WebSockets for apps
	proxy_set_header Upgrade $http_upgrade;
	proxy_set_header Connection "upgrade";
	client_max_body_size 0;                    # big uploads, backups and git pushes
	proxy_read_timeout 1h;
}
```

If your proxy rewrites the `Host` header, also list the public host name in `KERN_TRUSTED_HOSTS`.

### Separate addresses for home, notes, mail and apps

Kern can answer on one address, on two (recommended: Kern on one, apps on their own), or on four,
each its own site in your proxy or tunnel:

| Layout | Addresses (example) |
|---|---|
| One address | `kern.example.com` → port 8420: everything, apps included at `/<app>/` |
| Kern and apps (recommended) | `kern.example.com` → 8420: home, notes and mail; `kernapps.example.com` → 8424: apps only |
| Four addresses | as below |

| Address (example) | Serves | Port on this machine |
|---|---|---|
| `kern.example.com` | Home: web search (Kern's own SearXNG), today's tasks and events, mail at a glance, weather; sign-in | `KERN_PORT` (8420) |
| `kernnotes.example.com` | Notes, files, tasks, git, settings, app management | `KERN_NOTES_PORT` (8422) |
| `kernmail.example.com` | Mail only | `KERN_MAIL_PORT` (8423) |
| `kernapps.example.com` | The apps people build here, and nothing of Kern's | `KERN_APPS_PORT` (8424) |

With two addresses, an app's code never runs on the address that holds Kern's sign-in, so it can't
reach your mail or notes; notes and mail share one address and one sign-in. Servers that had four
addresses move to two on update (the home address becomes Kern's, the apps address stays), and the
old notes and mail addresses send visitors on to Kern's. Settings → Server → Addresses can choose
four again.

With four addresses each part is a separate origin: an app (or a page with a bug) on one address can't read
or act on another, so an app can't reach your mail or notes. Each address has its own sign-in
cookie; you sign in once on home, which hands each other address a one-time ticket, and signing
out on any of them signs you out of all.

The addresses are never in Kern's files: you enter them in Kern and they are stored in its
database.

- **New server:** the setup wizard asks (step *Addresses*) and suggests names from the address
  you opened it on.
- **Existing server:** `git pull && docker compose up -d --build` keeps everything on one address
  as before. Then add the three new sites in your proxy or tunnel, each pointed at its port, and
  enter all four in Settings → Server → Addresses. The form checks each one (a tick when it
  reaches the right port). Saving switches over; sign in again on the home address.
- Set `KERN_HTTPS=1` and `KERN_TRUSTED_PROXIES` as above: they apply to all four ports.
- Health checks (Pangolin, Traefik, uptime monitors): `/api/health` on home, notes and mail;
  `/health` (or `/`) on the apps address, which serves no Kern API.
- A wrong address? `docker compose exec backend python manage.py kern_addresses --clear` goes back
  to one address (`kern_addresses` alone shows them, `--set home=… notes=… mail=… apps=…` sets them).

### Locked out?

Run these on the server, in the folder with `docker-compose.yml` (they work while Kern is running,
and run as Kern's own user, like the services):

- Forgot the password, or the account is locked after too many attempts:
  `docker compose run --rm backend python manage.py kern_reset_password <username>` asks for a new
  password (or pass `--password …`), signs that account out everywhere and lifts its sign-in locks.
- Lost the authenticator app and the recovery codes:
  `docker compose run --rm backend python manage.py kern_disable_2fa <username>` turns two-factor
  sign-in off for that account (the password stays). Turn it on again before using mail.
- A wrong address under Settings → Server → Addresses:
  `docker compose exec backend python manage.py kern_addresses --clear` serves everything on one
  address again.
- An administrator can also sign someone out on every device: `POST /api/admin/users/<id>/sign-out`.

### Accounts and privacy

Every user gets a completely separate workspace: `/data/users/<id>/` holds their own
SQLite database, uploaded files, git repositories and backups, and the server only ever
opens the folder of the signed-in user. There is no shared notes table to filter, so a
bug in a query cannot leak one person's pages to another. Administrators manage accounts,
and Kern gives them no screen or API to read anyone's pages.

**Apps are the exception, so only open apps you trust.** An app ([Apps](#apps)) is served from
Kern's own address, so its JavaScript runs in your browser as Kern and can do anything you can
do in Kern while you have it open: read your pages, files and (after two-factor sign-in) your
mail. Whoever writes an app's code can therefore act as whoever opens it. With apps for
*Administrators* (the default), that means any administrator; with *Everyone*, any user can
write an app that takes over the account of anybody, administrators included, who opens it.
Anyone with shell access to the server can of course read everything.

- Passwords are hashed (PBKDF2), at least 10 characters, and checked against common
  passwords. 8 wrong passwords for a username from one address lock that username from that
  address for 15 minutes (so a stranger cannot lock you out); 50 from all addresses together, or
  60 from one address for any usernames, lock as well. The setup code is limited the same way.
- Sessions use an HTTP-only, `SameSite=Lax` cookie. Writes need an `X-Kern` header
  and are refused when the browser says they come from another site.
- Uploaded files (`/media/…`) are served by the backend after checking the session,
  from the signed-in user's own folder, never straight from disk. Only images, PDFs, plain text,
  audio and video open in the browser; everything else (HTML, SVG, ...) is downloaded, so a
  file cannot run script on Kern's address. Kern's own viewers still show them, sandboxed.
- Changing a password signs out every other device. Signing out clears the offline copies this
  browser kept.
- **Two-factor sign-in** (Settings → Account): an authenticator app code at every sign-in, with
  single-use recovery codes. Required for mail. Turning it on signs out other devices; with it
  on, git over HTTP needs the separate git password. Seeds are encrypted with a key file outside
  the databases (`DATA_DIR/secrets/kern.key`, or `KERN_SECRET_BOX_KEY_FILE`); back it up with
  your data.
- Backend: `KERN_SETUP_CODE` sets the setup code yourself instead of a random one.

### Backups

Settings → Data & backups creates a backup of **your** workspace, restores one, and keeps an
automatic daily backup (the last 7) inside the data volume, also on days nobody opens Kern.
If one fails, Settings says why and Kern tries again every hour. A backup is one
`.zip` with everything: pages, databases, cards, tasks, uploaded files and
their versions, bookmarks and their saved pages, git repositories, and
settings (including the AI key), and your account: username, email and password hash,
plus the server settings for administrators — so keep backups private. Videos downloaded
for bookmarks are left out unless you turn on "Include downloaded videos",
since they are large and can be downloaded again. Restoring always saves a
safety copy first; restoring a backup without videos keeps the videos you have. Your apps and
their data are in the `.zip` (under `apps/`), but a restore doesn't put them back.

**Encrypted copies on S3.** A backup on the same disk doesn't survive losing the disk. Under
Settings → Data & backups → *Encrypted copies on S3*, give Kern a bucket on Amazon S3 or any
service that speaks its protocol (Cloudflare R2, Backblaze B2, Hetzner, MinIO…). After each daily or
manual backup, the newest one is encrypted on your server and uploaded.

- **The recovery key** is shown once, when you set this up, and Kern doesn't keep it. Without it
  the copies can't be opened by anyone, you included. Store it away from the server.
- **Getting one back:** *Get a copy back…* downloads and decrypts a copy into your list of
  backups. On a new server, either upload the `.zip.age` file in the setup wizard, or finish
  setup, connect the same bucket and get it from there. Without Kern, use
  [age](https://age-encryption.org): `age -d -i kern-recovery-key.txt -o kern.zip kern-….zip.age`.
- **The S3 key** needs to list, read and write in the bucket. Deleting is optional: Kern deletes
  daily copies beyond the number you keep (30), never manual ones. To keep copies safe
  from someone who breaks into the server, turn on versioning or Object Lock for the bucket and use a
  key that can't delete: a key that can write could still overwrite a copy. A lifecycle rule that ends incomplete multipart uploads is a good idea either way.
- Each person using a shared bucket needs a folder of their own (the default has their username).
- A bucket on your local network needs Settings → Server → *Git mirrors, webhooks and S3 on the
  local network*.

To copy backups off the machine by hand:

```bash
docker compose cp backend:/data/users ./kern-users   # each user's backups/ folder is inside
```

### Git server

Kern can host git repositories. Open **Git** in the sidebar, create a
repository, then push to it from any git client:

```bash
git remote add kern http://<your server>:8420/git/my-project.git
git push -u kern main
git clone http://<your server>:8420/git/my-project.git
```

The Git page lists your repositories (size, last push, clone URL); each
repository has a file browser for any branch, tag or commit with a rendered
README, the commit log, single-commit diffs, branches and tags, and a Stats tab
(contribution heatmap, commits per month, when commits happen, languages, top
contributors, totals).

- Repositories are bare repos in your folder of the data volume
  (`/data/users/<id>/git/<name>.git`). They are included in your backups
  (Settings → Data & backups).
- Clone, fetch and push use git's smart HTTP protocol (`git http-backend`). Pushing
  always needs credentials: your Kern username with your account password, a separate
  git password you set under **Git → Sign-in** (so your account password never ends up
  in a git credential helper), or a repository's write token. Reading can also use a
  repository's pull password or a read token, and public repositories can be cloned
  anonymously (see docs/git-access.md); SSH uses registered keys (docs/git-ssh.md).
  Pushes are limited to `KERN_GIT_MAX_PUSH_MB` (2048 MB by default). Administrators can
  turn git hosting off for the whole server in Settings → Server.
- Repository names: letters, digits, `.`, `-`, `_`, up to 64 characters. Repositories
  never run their own hooks (only Kern's, which enforce protected branches) and pushed
  objects are checked (`receive.fsckObjects`).

Each repository's **Settings** tab and the extra tabs cover the rest:

| Feature | Where | Docs |
| --- | --- | --- |
| Protected branches (no force-push or delete), zip/tar.gz downloads | Settings, Code tab | below |
| Access tokens per repository, public repositories, `/git/<user>/<repo>.git` URLs | Settings → Access | [docs/git-access.md](docs/git-access.md) |
| Git over SSH with account and deploy keys (`ssh` service, port 2222) | Git → SSH keys, Settings → Deploy keys | [docs/git-ssh.md](docs/git-ssh.md) |
| CI/CD pipelines in `.kern/ci.yml` (or GitHub workflows), run in Docker by the `ci` service through `docker-guard` | Runs tab, Settings → CI secrets | [docs/git-ci.md](docs/git-ci.md) |
| Releases with attached files (CI can publish to them) | Releases tab | [docs/git-releases.md](docs/git-releases.md) |
| Push mirrors (e.g. to GitHub) and signed webhooks | Settings → Push mirrors, Webhooks | [docs/git-mirrors-webhooks.md](docs/git-mirrors-webhooks.md) |

**Protected branches:** add a branch name or pattern (`main`, `release/*`) under Settings →
Protected branches. Pushes that would rewrite (force-push) or delete it are refused over
HTTP and SSH alike; each rule can allow either one again.

CI jobs run in containers on the host. The `docker-guard` service holds the host's Docker
socket and passes on only the calls CI needs, for containers it labelled itself. Still,
pipelines run whatever code you push, with that repository's CI secrets. Remove the `ci` and
`docker-guard` services from `docker-compose.yml` if you don't want CI, and the `ssh` service
if you don't want an SSH port.

### Mail

**Mail** in the sidebar (`Alt M`) is a full mail client for your own mailbox (any IMAP/SMTP
provider), connected in Settings → Mail: conversations, fast search with operators, folders and
labels, archive/star/move, compose with drafts, attachments, signature and undo send, send later,
snooze, "nudge me if nobody replies", mute, reply templates, one-click unsubscribe, package
tracking from shipping emails, contacts built from your mail with pictures, rule-based phishing warnings with the reasons shown, spam
reporting with sender or domain blocking, and every attachment in one list. Remote images are
blocked until you load them (through a privacy proxy), and email HTML can never run code.

It's tied into the rest of Kern: `t` turns a conversation into a task that links back to the
email, follow-up nudges are tasks too (a reply completes them), Home shows what's new and what's
coming back today, and the sidebar counts unread mail. Each user connects their own mailbox;
two-factor sign-in is required. The `mail` service in `docker-compose.yml` keeps every mailbox in
sync. Details, and the security decisions behind it: [docs/mail.md](docs/mail.md).

### Apps

**Apps** in the sidebar runs small programs of your own on the server, each at its own address
(`http://<server>:8420/chickens/`), as a page of its own with no Kern around it: a tracker for
your chickens' weights, a dashboard your machines report usage to, anything. Describe one and the
**AI builder** writes, deploys and tests it; or start from a template, one of your git
repositories (deployed on every push) or any git URL. Kern builds Python, Node.js and static apps,
keeps them running (restarts, zero-downtime deploys, one-click rollback), shows their logs, CPU and
memory, and lets you choose per app who can open it: only you, signed-in users or everyone, with
public paths for device APIs. Every app runs in the one `apps` service under a user of its own.
Details: [docs/apps.md](docs/apps.md).

Who may create apps is set in Settings → Server → Apps: *Off*, *Administrators* (the default) or
*Everyone*. **Warning:** on a single address, apps run on Kern's own address, so an app's code acts
as whoever opens it (see [Accounts and privacy](#accounts-and-privacy)). *Everyone* then lets any
user write an app that takes over the account of anyone who opens it, administrators included.
With [separate addresses](#separate-addresses-for-home-notes-mail-and-apps) apps live on their own
address and can't reach Kern; still choose *Everyone* only when you trust every user.

### Bookmarks

**Bookmarks** in the sidebar saves web pages, images and videos from a URL.

- Web pages are saved as a full snapshot: the page with its stylesheets, images
  and web fonts stored locally (`media/web-pages/<id>/` in your folder), so it looks like
  the real page and still opens when the site changes or goes away. Scripts,
  frames and embeds are removed, and the snapshot is shown sandboxed with a
  policy that blocks scripts and every request to the internet. Use the refresh
  button on a bookmark to re-capture it.
- Videos (YouTube, Vimeo, …) play in place from the site, or can be downloaded
  with yt-dlp (video or audio only, a chosen quality) with live progress.
  YouTube downloads need a JavaScript runtime; the Docker image includes Deno.
- **Tags**: bookmarks use the same tags as pages and tasks. Filter the list by tag;
  a tag's page lists its bookmarks too.
- **Watch for changes**: turn it on for a page and Kern fetches it on a schedule
  (hourly to weekly) and flags what changed: *new posts* (from the site's RSS/Atom
  feed, or new article links), *price* (from the product's structured data, else the
  page text) or *any change* to the text. *Automatic* picks one on the first check.
  Changed bookmarks get a "new" badge, and the sidebar counts them.
- **History**: every change (and "Save snapshot now") keeps a full snapshot of the
  page, like the Wayback Machine. View any version, or compare its text with the one
  before. Versions share unchanged images and fonts (hard links), and the newest 100
  are kept, plus the original. Checks run in the server process; set `KERN_NO_MONITOR=1`
  to turn them off.

## Android app

`android/` holds a native Android client (Kotlin, Jetpack Compose) with the same look as the
web app: pages and the block editor, databases, tasks, flashcard review, Intelligence,
bookmarks, search, git browsing, a Stats screen with charts, plus reminders for due tasks
and cards (repeating card reminders with a cooldown, quiet hours, weekdays and filters under
Settings → Reminders), home-screen widgets and a share target. Build it with `cd android && ./gradlew assembleRelease`; see
[android/README.md](android/README.md).

## What is implemented

**Priority 1 — core knowledge management**
- Sidebar with nested pages (drag to reorder/nest, rename, favorite, archive,
  trash), favorites, recent pages, databases, tabs, global search (`Ctrl/⌘ K`).
- Block editor: paragraphs, headings, bulleted/numbered/to-do/toggle lists,
  quotes, callouts, dividers, code, equations (KaTeX), tables, images, video,
  audio, files, bookmarks. Arbitrary nesting, indent/outdent, drag and drop,
  collapse, multi-select, copy/paste (including Markdown and HTML), duplicate,
  convert, slash menu, Markdown shortcuts, inline formatting, undo/redo,
  autosave with save-state indicator.
- Focus mode: the expand button in a page's top bar hides the sidebar, tabs
  and right panel for distraction-free writing; Esc brings them back.
- `[[` page links, `((` block references, `#` tags, backlinks with context.
- Link to a page from your own words: select text and press the page-link button in the
  formatting bar (or `Ctrl/⌘ Shift K`), then pick a page. Clicking the link opens a small
  read-only preview of that page with an Open button (`Ctrl/⌘`-click opens it straight away).
  These links count as references (backlinks, graph) and show struck through if the page is deleted.
- Tags as first-class objects with their own property definitions; per-page
  properties (text, number, checkbox, date, URL, select, multi-select,
  relation, rating).
- Full-text search across pages, blocks, tags and property values with
  highlighting and type filters.

**Priority 2 — advanced organization**
- Databases, full-page or inline in any page. Entries are pages.
- Property types: title, text, number (with formats), checkbox, date, URL,
  email, phone, select, multi-select, status, relation (one- or two-way, across
  databases), rollup, formula, created time, last edited time.
- Views: table (editable cells, resizable columns, row selection, quick entry),
  board (drag cards between groups, collapsible groups), calendar (month/week,
  drag to reschedule, create on a day), gallery (card sizes, covers) and list.
  Each view saves its own filters (nested AND/OR groups), multi-level sorts,
  grouping and visible properties.
- Formula language: `prop("Name")`, arithmetic, comparisons, `and/or/not`,
  `if`, `cond ? a : b` and functions for text, numbers and dates (see the
  reference inside the formula editor).
- Templates for pages and database entries (title, icon, tags, properties,
  nested blocks); tag-bound templates insert their structure when the tag is
  applied. Any page can be saved as a template.
- Transclusion: embed a whole page or a single block anywhere; edits show up
  everywhere. Synced blocks can be mirrored by copying a synced reference from
  the block menu and pasting it into another page. Circular embeds are detected
  and not rendered.
- Copy blocks on one page and paste them on another: they arrive as a live embed in a box
  that names the original page (with a link to it), keeping headings, lists and formatting.
  Edits go both ways, and new lines written inside it stay part of it. "Keep a copy" turns
  it into ordinary blocks; the toast after pasting offers "Paste a copy instead". The embed
  keeps its last saved content, so if the original page is deleted or trashed it shows that
  copy and offers to keep it. Pasting on the same page still makes a copy, and a cut always does.
- Knowledge graph: hierarchy, references, tags and database relations; zoom,
  pan, drag, search, per-type filters, focus mode (1–3 steps) and a
  connection panel.

**Priority 3 — learning and productivity**
- Flashcards linked to your notes: write `Question :: Answer`,
  `Term ;; Definition` (two cards, both directions) or `{{cloze}}` gaps
  (`{{answer::hint}}`, `{{c1::…}}` groups) in any block. With nothing after
  `::`, the block's children are the answer. Cards update when the text
  changes and keep their history if the syntax is removed and restored.
- Cards can also be made from a block's menu ("Create flashcard…"), from
  selected text (toolbar `{}` button or `Ctrl/⌘ Shift C`) and in the card
  editor, including image occlusion (upload an image, drag boxes to hide).
- FSRS-5 scheduling with learning steps, sibling burying, configurable
  desired retention and daily new/review limits.
- Full-screen review: Space to reveal, `1`–`4` for Again/Hard/Good/Easy (with
  the next interval on each button), undo, edit, suspend, jump to source.
  Study everything, a deck, a page and its sub-pages, or pages with a tag.
- Dashboard: due today, new available, reviews and time today, 30-day
  recall, streak, 30-day forecast, 26-week activity, decks. Card browser
  with search, filters and bulk suspend/reset/move/delete.
- Tasks with description, priority, due and start dates, recurrence,
  project, page, tags. Views: Inbox, Today (with overdue), Upcoming,
  All open, Completed; search, filters and sorting. Quick add understands
  `tomorrow`, weekdays, `in 3 days`, `!1`–`!3`, `#tag`, `every week`.
- Checklist blocks become tasks (`Alt T` or block menu) and stay in sync both
  ways; completing a recurring task moves it to its next date. A task attached
  to a database entry marks the entry done (status or checkbox).
- Home shows today's tasks and cards; the sidebar shows badge counts; global
  search covers cards and tasks.

**Priority 4 — advanced functionality**
- File library (sidebar → Files): every upload with where it is used,
  previews (images, PDF, audio, video), rename, download, delete with a
  warning when still in use. Media blocks can reuse any uploaded file; PDF
  file blocks show an inline viewer.
- Built-in viewers in Files:
  - Audio/video player with seek bar (buffered range), volume, speed,
    keyboard shortcuts (Space/K, ←/→, J/L, ↑/↓, M, F, P, 0–9, `<` `>`),
    full screen and picture-in-picture for video, a waveform and cover view
    for audio. Esc or the minimise button keeps it playing in a corner dock
    while you browse other files and pages.
  - PDF viewer (pdf.js): thumbnails, zoom, page navigation, search, text
    selection, coloured highlights and notes. Annotations are stored in Kern,
    never in the file; "Save a copy" writes a new PDF with them burned in.
  - Text, Markdown and code files are editable in place (Markdown has a
    live preview). Each save keeps the previous content as a version
    (History, last 50), restorable at any time.
  - Word (.docx) documents are viewable, converted to HTML in the browser;
    they cannot be edited. Other office formats are download-only.
  - Media is streamed with HTTP range requests (by the backend, which checks
    the session; nginx passes `/media` through), so big files seek instantly.
- Import: Markdown files or whole folders (front-matter tags, `[[wiki
  links]]` resolved by title, images brought along, Notion/Obsidian folder
  layout), HTML, OPML, CSV (becomes a database with inferred column types),
  Kern JSON, Anki `.apkg`, and `.zip` files of any of these.
- Export: a page (with or without sub-pages) as Markdown, HTML, PDF (print
  view), Kern JSON or OPML; databases as CSV or JSON; flashcards as CSV or
  Anki `.apkg`; the whole workspace as Markdown/HTML folders with attachments
  or as JSON.
- Version history: a snapshot is kept when you come back to a page after a
  pause, before restores, and on demand; older ones thin out to one per day
  and then per week. Browse, preview, compare with the current page
  (line diff) and restore.
- Offline: a service worker keeps the app and every page you have opened
  available offline. Edits made offline (or when the server is down) are
  stored on the device, survive reloads, and are saved when the connection
  returns. Every save carries the version it was based on; if the same blocks
  changed elsewhere, nothing is overwritten and you choose: keep both (your
  version becomes a separate page), use theirs, or use yours.
- Backups and restore, encrypted copies on S3 (see above), storage overview.
- Saved searches: the search page (`/search`, or "All results" in the search
  palette) can save a query; saved searches appear in the sidebar as live
  views.
- Customization: theme, accent, font, text size, width, density, default
  block type, autosave speed, open-in-new-tab, sidebar sections, favorites,
  clear recent, configurable app shortcuts, flashcard limits and retention.
- API documentation at `/developer` (Settings → Data & backups links to it).

**Groups**

- A group is a dashboard for one subject, such as a class or a project
  (sidebar → Groups, or New page ▾ → Group; any page can be turned into one
  from its ⋯ menu). It shows its name large, buttons to create notes,
  calendars, boards and databases inside it, every database it holds working
  in place (calendars with month and week views), an Upcoming list of dated
  tasks and calendar entries from anywhere inside the group with quick task
  entry, the nested notes, and an overview page below.

**AI (optional)**

- Choose a provider in Settings → AI: Anthropic (Claude, through the official
  SDK), OpenAI, Gemini, OpenRouter, Ollama or any OpenAI-compatible server.
  The key stays on the server and is never sent back to the browser.
- Writing help in the editor (type `/` then a space), flashcards from a page
  (the ✦ next to New card), templates from a description (next to New
  template).
- Intelligence (sidebar) is a chat that can read and change the workspace:
  search, read and edit pages, create groups, add or move cards on boards and
  events on calendars, manage tasks and make flashcards. Each change is listed
  under its reply with a link. Pages it edits get a version-history snapshot
  first, and what it deletes goes to the trash. With non-Claude providers the
  model must support tool calling.
- Press Alt+I anywhere (also while typing; changeable in Settings →
  Shortcuts), or the ✦ in a page's top bar, to open Intelligence over the
  current page: ask about it, have it edit it, get quizzed on it (one question
  at a time, with a score and the missed questions offered as flashcards), or
  have it look things up. Each page keeps its own conversation, which also
  appears on the Intelligence page.
- Bookmarks and mail: it can always read your bookmarks. Before it saves or changes a bookmark,
  or searches or reads your email, the chat shows what it wants to do with Allow once, Allow in
  this chat, or Don't allow (an "allow in this chat" can be taken back from the chip under the
  conversation). Mail is read only: there is no tool to send, change, move or delete email, and
  it needs the same two-factor sign-in as the Mail screen. These rules are enforced on the server
  (`notes/agent_access.py`), not just in the chat screen. Once a chat has read email its web tools
  are switched off, so text inside an email cannot make it send your data to a website.
- It can search the web and read web pages, and lists the sources under its
  answer. Claude uses its built-in search; other providers (OpenRouter, OpenAI,
  Ollama, ...) get `web_search` and `web_fetch` tools that Kern runs itself
  (DuckDuckGo, no key needed), so the model must support tool calling.

## Development without Docker

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py kern_boot && .venv/bin/python manage.py runserver 127.0.0.1:8421
```

```bash
cd frontend && npm install && npm run dev
```

The Vite dev server proxies `/api`, `/media` and git traffic (`/git/<name>.git/…`) to
`127.0.0.1:8421`. Large pushes are sent chunked, which `runserver` cannot read; run the
backend with gunicorn (as in Docker) to test those.
Backend tests: `cd backend && .venv/bin/python manage.py test` (accounts, per-user isolation, and the notes app),
and for mail `KERN_TESTING=1 .venv/bin/python -m pytest` (needs `requirements-dev.txt`).
Apps run separately: `.venv/bin/python manage.py apps_worker` (the Vite dev server sends app paths to it).
Mail sync runs separately: `.venv/bin/python manage.py mail_worker`, or `manage.py demo --user <name>` for a
demo mailbox with no mail server (see [docs/mail.md](docs/mail.md)).
The setup code for a development server is printed by `kern_boot` (or set `KERN_SETUP_CODE`).
Test mode (one shared database) is on only for `manage.py test` or with `KERN_TESTING=1`.
The service worker only runs in a production build: `npm run build && npm run preview`
(also proxies the API).
Frontend checks: `cd frontend && npm run check`; unit tests: `npm test`.

## Layout

```
backend/   Django project (kern/), apps notes/, accounts/, mail/ and kernapps/
  kernapps/           Apps: registry, builds, supervisor + gateway (apps_worker), AI builder, starters/
  mail/               mail: IMAP sync, sending, search, sanitizer, phishing rules, snooze, packages…
  mail/api/           /api/mail endpoints; guard.py requires two-factor sign-in
  accounts/totp.py    two-factor sign-in
  kern/secretbox.py   encryption for mail passwords and 2FA seeds
  notes/views.py      documents, blocks, links, tags, properties, search
  notes/views_db.py   databases, views, entries, templates, graph
  notes/views_learn.py flashcard and task endpoints
  notes/learning.py   card syntax, queues, statistics
  notes/fsrs.py       FSRS-5 scheduler
  notes/tasks.py      recurrence, task ⇄ block/entry sync
  notes/views_data.py files, versions, import/export, backups endpoints
  notes/gitrepo.py    git hosting: repo storage, safe git calls, tree/log/diff/stats
  notes/views_git.py  git API (/api/git) and smart-HTTP protocol (/git/<name>.git)
  notes/views_files.py in-place file edits with versions, PDF annotations, range-aware /media
  notes/porting.py    Markdown/HTML/OPML/CSV/JSON/Anki import and export
  notes/versions.py   version snapshots, pruning, restore
  notes/backup.py     backups, restore, automatic daily backup
  notes/offsite.py    encrypted copies of backups on S3
  notes/dbcompute.py  rollups and formula evaluation per row
  notes/formula.py    formula parser/evaluator
  notes/search.py     SQLite FTS5 index
frontend/  SvelteKit single-page app, served by nginx in production (frontend/nginx/)
  src/lib/editor/     block editor
  src/lib/db/         database views
  src/lib/learn/      flashcard editor and card rendering
  src/lib/tasks/      task list, detail panel, quick-add parser
  src/lib/mail/       mail client (plain JavaScript, tested with npm test)
  src/service-worker/ offline caching
docker-compose.yml
```
