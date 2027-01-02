# Mail

Kern can read and send your email. Each user connects their own mailbox (any IMAP/SMTP
provider) in **Settings → Mail**, and gets a mail client inside Kern: conversations, fast
search, folders and labels, snooze, follow-up nudges, send later, reply templates, package
tracking, phishing warnings, spam reporting with sender/domain blocking, and a list of every
attachment. Mail is in the web app (`/mail`, sidebar → Mail, `Alt M`) and in the Android app
(More → Mail).

Mail started as a separate project (Manifest) and was merged in; the engine lives in
`backend/mail/` and the web UI in `frontend/src/lib/mail/`.

## Setting it up

1. **Two-factor sign-in first.** Settings → Account → Two-factor sign-in: scan the QR code with
   an authenticator app (Aegis, 2FAS, 1Password, Bitwarden…), enter a code, save the recovery
   codes. Mail can't be opened without it (see Security below). Turning it on signs out your
   other devices; sign in again there with a code.
2. **Connect.** Settings → Mail: pick your provider (Purelymail, Fastmail, Gmail, iCloud) or
   Other, enter the address and password (an *app password* for Gmail, Fastmail and iCloud),
   **Test**, then **Connect**. The first download of a big mailbox takes a while; the sidebar
   shows progress.
3. The `mail` service in `docker-compose.yml` does the syncing. `docker compose up -d --build`
   starts it with the rest; `docker compose logs mail` shows what it's doing.

Administrators: Settings → Server has **Mail** (on/off for the whole server) and **Mail servers
on the local network** (off by default, see Security).

## How it works

- **The mail server is the source of truth.** A local copy (in your own database, raw
  messages in `users/<id>/mail/`) makes the app and search fast. Changes you make here are
  applied locally at once and written back to the server by the mail service; changes made
  elsewhere (your phone's mail app) come in through IMAP IDLE (Inbox, instantly) and periodic
  checks of the other folders.
- **One worker per mailbox.** `manage.py mail_worker` runs a supervisor that keeps one sync
  thread per connected account, each running as that user, and restarts it when the account's
  settings change. Without Docker, run it next to `runserver`.
- **After a power cut.** If DNS can't answer for any mailbox's server name for 10 minutes, the mail
  service exits and Docker starts it fresh (`KERN_MAIL_DNS_RESTART_SECONDS`, `0` turns this off).
- **New mail arrives in about a second.** The worker holds an IMAP IDLE connection on the
  Inbox; when the server reports new mail it fetches just that (pushed mail jumps ahead of a
  folder sweep that's in progress). The browser long-polls `/api/mail/changes?wait=20`: the
  request is held until the worker stores something, then the list refreshes. The refresh
  button asks the worker to check the mail server right away (`POST /api/mail/check`).
- **The Inbox opens instantly.** `ThreadFolder` is a small per-folder index of conversations
  (newest first, with an unread flag), kept up to date by `threads.refresh_thread()`, so a
  folder's list and counts are an index read instead of a scan of every message. The browser
  also keeps the last folder list and first page of each view on this device (cleared on sign
  out) and shows them while the fresh copy loads. `threads.rebuild_thread_index()` rebuilds the
  index if it ever needs repairing.
- **Mail and Notes are two modes** (the switch at the top of the sidebar, Alt+M). Each has its
  own sidebar with the same top (hide-sidebar, Kern, the switch, then Search, New and Home on the
  same rows), so switching moves nothing; Home, Settings and Intelligence belong to both.
- **Reading a conversation marks it read as mail arrives.** While a conversation is open and the tab is visible, a new message in it is marked read as it lands (the same Settings → Mail → Mark as read choice as opening one: immediately, after 2 s, or never), and it opens so you see it arrive. Web only.
- **Intelligence on an email** (the sparkle in a conversation): the assistant gets that
  conversation's text without asking (you picked it), marked as untrusted data, from a two-factor
  session only. It can make tasks, pages and flashcards from it; it has no way to send,
  move or delete mail.
- **Emails sit on Kern's background.** The server fits each HTML email's colors to the theme
  (`backend/mail/colors.py`): white and grey "pages" become transparent so the email reads on the
  same background as the rest of the app, and in the dark theme light backgrounds are darkened and
  dark text lightened, keeping their hues (pictures are untouched; nothing is inverted). Mail that's
  dark already keeps its colors (only its black page goes), and mail with its own dark mode
  (`prefers-color-scheme`) uses it. The sun button on a message shows its original colors.
  Settings → Mail → Fit emails to the theme turns it off. Web and Android get the same result.
- **Kern Mail for Android** (`android/`, the `mail` flavor) is a mail-only app with instant
  notifications: a foreground service long-polls the same feed, so there's no Firebase. The
  server holds any one request for at most 55 s (`LONG_POLL` in `backend/mail/api/views.py`) and
  the phone asks again at once. Each open tab and each phone keeps one of the web server's request
  threads (2 × 12 by default) busy most of the time; for many users, raise `--threads`.
  Notifications show sender and subject (only "New mail" on the lock screen) with Archive and
  Mark read.
- **Search** (the sidebar's Search row, Ctrl+K or `/`, in the same place as Notes' search) shows
  results while you type: people (Tab completes `from:`), labels, folders and the best
  conversations with the words that matched. Enter shows every result, newest first or best
  match first (bm25, recent mail boosted), with filter chips. It uses SQLite FTS5 (subject, people,
  attachment names, body; every word matches as a prefix, accents folded) plus operators: `from:`
  (`from:me`) `to:` (`to:me`) `cc:` `subject:` `domain:` `list:` `in:` `label:`
  `has:attachment|pdf|image|document|spreadsheet|presentation|calendar|link` `is:unread|read|starred|
  answered|snoozed|muted` `before:` `after:` `older_than:2w` `newer_than:3d` `larger:5M` `smaller:100K`
  `filename:` `risk:high` `"exact words"` `-word` `a OR b`.
- **Tasks.** `t` (or the ✓ button) on a conversation makes a Kern task that links back to the
  email. "Nudge me if nobody replies" also creates a task due on that day; a reply completes it,
  completing or deleting the task ends the nudge, and moving the task's date moves the nudge.
  Home shows unread mail, nudges, snoozed mail coming back today, packages arriving today and
  scheduled sends.
- **Packages** are detected from shipping emails by rules (tracking-number formats with check
  digits, status words) and shown small at the top of the Inbox and on the Packages page (web and
  Android). Each package links to the carrier's own tracking page, which opens when *you* click it.
  A package with no news two days after it was due counts as "probably delivered".
- **Send mail as** (Settings → Mail): other addresses you send from, e.g. a Gmail that forwards to
  this mailbox. With the address's own SMTP server (Gmail: smtp.gmail.com, an app password) mail
  goes out through it and one copy is saved in Sent here; replies default to the address the
  email was written to (`backend/mail/identities.py`).
- **Contacts** (`/mail/contacts`, `g c`) work like Google Contacts. **Contacts** are the people you
  chose: added, starred or edited. **Other contacts** are everyone else you've written to or heard
  from (newsletters, no-reply addresses and senders found only in Junk or Trash are left out, though
  a search finds them); the people you write to most and haven't added are offered as
  **suggestions** (Add, Add all, or Not now). **Frequently contacted** ranks the people you write
  to. Contacts are listed A to Z with starred ones first, with email, phone, job title and company.
  A contact shows how much you've exchanged, when you last wrote, recent conversations, and your
  own name, phone, company, job title and notes for them. Removing one takes it out
  of the lists and suggestions and keeps only the history the safety rules need. People you've saved
  are never junked automatically. Contacts you added, starred or edited are kept when you disconnect
  the mailbox, and all contacts are in backups (`backend/mail/contacts.py`).
- **Contact pictures** (`backend/mail/contact_photos.py`), best first: one you upload; one that came
  with their email (a `.vcf` contact card with an embedded photo, or a `Face` header); the company's
  logo, as Gmail and Apple Mail show it (BIMI, `backend/mail/brand.py`: published in DNS by companies
  that strictly authenticate their mail, looked up once per domain, and shown only next to a message
  that passed DMARC for its From domain); Gravatar; the icon of their company's website. Mail from a
  subdomain (`news@e.example.com`) shows `example.com`'s icon, unless `e.example.com` has one of its
  own. Company logos and website icons are on by default, Gravatar is off until you turn it on in
  Settings → Mail, and turning a source off deletes what it fetched. Opening a message from someone without a
  picture looks them up within seconds. The profile pictures Gmail or Outlook show for personal
  accounts aren't part of the email: Google and Microsoft only give them to someone signed in to
  their own account, so they can't be shown here.
- **Stats** (`/mail/stats`): received and sent per day, time of day, weekdays, read rate, typical
  reply time, newsletters, top senders and domains, mailbox size.
- **Intelligence** asks before reading mail: searching, opening an email or a conversation
  (`read_email_thread`) and a message's full headers (`read_email_headers`) show a permission
  request first. The exception is "Ask about this email", where picking the conversation is the OK.
- **Backups** (Settings → Data & backups) keep your mail *settings and the things you made*
  (snoozes, follow-ups, templates, block rules, labels) but leave the downloaded messages out:
  they're on the mail server, and email content shouldn't spread to every backup copy.
  Restoring clears the local copy and downloads it again. A password saved on another server
  can't be decrypted here (different key), so you enter it again.

### Inbox tabs

The browser tab's title counts the unread mail of the page you are on (inside the Inbox, the open tab: Promotions
shows Promotions' count) and its icon becomes a mail icon with a dot when something is new.

The Inbox can be filtered into **Primary, Promotions, Social, Updates and Forums** (web and Android; "All" shows
everything and is the default). Each message's tab is stored in `Message.category` (`""` is Primary) and the
conversation's tab is its newest Inbox message's, kept in `ThreadFolder.category`. Two things decide it:

- **The normal scan** (`mail/categorize.py`, the `category` pipeline stage): rules over the sender's domain, the
  list headers (`List-Id`, `List-Unsubscribe`, `Precedence`) and the subject. No model, nothing leaves the server.
  Anyone you have written to stays Primary. Mail already in the Inbox is sorted by migration 0008; re-run it with
  `manage.py reprocess --stage category`. Each rule carries a confidence (`scan_scored`); the scan files mail
  on its own only at **90% or more** (a known social network, a promotional subject with an unsubscribe link, a
  bulk sender). Anything less sure stays Primary until the private model has named a tab (if it names none, the
  scan's guess is used); without a model the scan's best guess stands. The model still reads every new Inbox
  message for its junk verdict, so your rules in Settings can junk mail the scan was sure about. The spam filter works the same way: provider flags and senders you
  junked before are certain, a phishing score under 75 is left to the model.
- **The private model**, when on, also names a tab (a `CATEGORY:` line in its answer) and its choice replaces the
  scan's. Junk is still decided as before; ordinary marketing the model calls junk goes to Junk, not to Promotions,
  unless your rules in Settings tell it to keep such mail.
- **Your rules** (Settings → Mail → Private model) are read one line at a time. For each email the model is shown only
  the lines that name its sender's address or domain (a subdomain counts: a rule about `myschool.edu` covers
  `mail.myschool.edu`, but a rule about `alice@bank.example` is not shown for `eve@bank.example`); a line that names no
  address or domain is never shown (`private_ai.split_rules`).

`GET /api/threads?view=inbox&category=promotions` lists one tab (`primary` for Primary), the same `category` goes in
the `all` scope of `POST /api/threads/actions`, and `GET /api/folders` returns `tabs` with each tab's unread and total.

### Weekly recap

With a private model set up (Settings → Mail → Private model), Kern writes you an email every Monday morning
(08:00 server time) and puts it in your Inbox, unread, from "Kern weekly recap" (`backend/mail/digest.py`). It has a
short summary of the week's mail, **things to check on** (conversations the model thinks may need a reply, a
payment or a look, plus any "nudge me if nobody replies" still waiting), and **worth a glance in Junk**: the few
Junk mails that look like they might be meant for you, each with a one-line summary. Mail is shown only to the
private model, never to a public one, and its text is passed as untrusted data (the model returns only numbers
and short reasons; the recap never includes links from an email).

- It is an ordinary message appended to your mailbox, so it shows on your phone's mail app too. Kern's filters,
  sorter, contact list and risk checks leave it alone (`digest.is_recap`).
- If the model is off, nothing is written; the mail worker tries again every hour until it answers. A week without
  mail writes nothing. Turning the feature on never sends one right away: the first recap is the next Monday's.
- **Settings → Mail → Private model → Weekly recap** turns it off, and **Send one now** writes one on demand (it
  arrives when the model has read the week; Recent activity shows "Recap failed" if it couldn't).

### Ask mail

**Ask mail** (in the mail sidebar) is a chat with your private model about your mail, calendar and tasks
(`backend/mail/ai_chat.py`). It searches and reads mail through tools, shows the steps it took and links the
conversations it used. Chats are saved on your server (`MailChat`, one table per user) and listed on the left,
like Intelligence's; only the private model ever reads them. A question that fails (model off, busy, at the
monthly limit) saves nothing. Under each answer: which model wrote it, when, how long it took, how fast the model
wrote (tokens per second) and what it cost (reported by OpenRouter, or "≈" worked out from the model's price). A
model on your own PC shows "Free".

`POST /api/ai/chat {chat, text}` asks in a saved chat (`chat: null` starts one); `GET /api/ai/chats`,
`GET/DELETE /api/ai/chats/<id>`. The older `{messages}` form (the Android app) still works and saves nothing.

Answers stream: the page asks `POST /api/ai/chat/stream` (same body), which answers with server-sent events
(`backend/kern/streaming.py`): `step` for each search or read as it happens, `live` with the answer written so
far (thinking left out), then `done` with what `/ai/chat` returns, or `error`. The model is asked with
`"stream": true` (`backend/kern/sse_chat.py`); a server that won't stream is asked the plain way. The turn runs
on in its own thread, so it still finishes and saves if the page is closed. Intelligence streams the same way
(`/api/chats/<id>/message/stream` and `/permission/stream`) and shows the same line under each answer; for
Anthropic models the price is worked out from Anthropic's list prices (`notes/agent.py` `ANTHROPIC_PRICES`) and
marked "≈". nginx passes `/api/…/stream` through uncompressed and unbuffered (`frontend/nginx/kern-locations.conf`).

### Several private models, and which one does what

**Settings → Mail → Private models** holds any number of OpenAI-compatible endpoints (up to 20): a PC on your
network running LM Studio, Ollama or llama.cpp, a hosted open-model API, or OpenRouter. Each has its own name,
address, model, key, wait time, token limit and price. **Uses** picks which one does each job:

| Use | What it is | Default |
| --- | --- | --- |
| Sorting mail | Inbox or Junk for new mail, its Inbox tab, feedback on a message | the first model |
| Ask mail | the Ask mail chat in the mail sidebar | the first model |
| Questions about an email | the ✨ Intelligence popup on an open email | the same as Intelligence |
| Weekly recap | the Monday recap | the first model |
| Intelligence | new chats in Intelligence | the workspace model (Settings → AI) |

Every private model is also in Intelligence's model menu ("Private model"), so any chat can switch to one. Its
key stays with it (it is never copied into Settings → AI) and Intelligence still refuses private addresses when
an administrator has turned local AI off (`notes/ai.py` `check_base_url`). New chats start on the model chosen
for Intelligence, or for questions about an email (`POST /api/chats {"purpose": "mail"}`; `ai.new_chat_override`);
a model picked by hand always wins.

The uses are defaults. Ask mail has its own model menu under the question box when there are several private
models: a chat can switch to any of them, and a saved chat reopens on the model that last answered in it
(`POST /api/mail/ai/chat/stream {"model": id}`; each answer keeps `modelId`). Intelligence's own menu lists
every private model too.

Several models can share one server: **Another model here** on a model (or picking a server under **Server**
when adding one) adds a model at the same address with the same key, so a dozen OpenRouter models need one key.
Each keeps its own name, model, price and spend. Models with the same address and key are one server: it is
checked once (`private_ai._servers`), and a new key on any of them goes to all of them.

Settings saved before there could be several models keep working: the one model is read as model `main`
doing every use, and the next save moves it into the list (`private_ai._migrated`). `POST /api/mail/private-ai`
takes `saveModel` ({id?, name, baseUrl, model, key, timeout, maxTokens, price, keyFrom}; no id adds one, and
`keyFrom` names a model whose address and key the new one uses),
`removeModel`, `roles` ({use: model id}), `refreshPrices`, and still the older top-level `baseUrl`/`model`/`key`
form, which changes the sorting model. `POST /api/mail/private-ai/test {"model": id}` tests one model. A model
that is off is backed off on its own, so testing or losing one never holds up sorting on another.

### Prices

When a model is saved, Kern finds its price per million tokens in and out (`backend/mail/model_prices.py`) and
keeps it on the model, so no lookup ever happens while mail is delivered:

- **OpenRouter**: its listed price, and every call's exact cost as OpenRouter reports it (always used first).
- **Listed by the server**: Together, DeepInfra and other hosts give prices in their own `/models` list.
- **Local** (a private address, `localhost`, `host.docker.internal`, `.lan`/`.local` names): free. Kern also
  finds the same model on OpenRouter ("qwen3.8:27b" from Ollama, "Qwen3.8-27B-GGUF" from LM Studio and
  "qwen/qwen3.8-27b" are one model) and shows what your local calls would have cost there.
- **Matched on OpenRouter**: a hosted server that lists no prices is estimated at OpenRouter's price for the same model.
- **Set by hand**: any model can have its own price, or be marked free.
- **OpenRouter presets and routers** (`@preset/name`, `model@preset/name`, `openrouter/auto`): no price ahead of
  time, since the model that answers is only known once it has. Each call is priced from the cost OpenRouter
  reports with the answer; when an answer comes without one, Kern asks OpenRouter for that call's cost by its id
  (`GET /generation`, `private_ai.generation_cost`). If even that fails, the call is estimated at what the preset
  has cost per token so far (`private_ai.seen_prices`). Settings shows that rate, the last call's cost and the
  model the preset last went to.

OpenRouter's public model list is fetched (no key, nothing about you sent) when a model is saved or **Refresh
prices** is pressed, and cached for a day. Costs worked out from tokens are marked "≈" everywhere: under Ask mail
and Intelligence answers, in Recent activity and in the spend tables.

### Private model costs and the monthly limit

Every call to a private model is counted in a ledger in your data folder (`private_ai_spend.json`,
`mail/private_ai.py` `record_use`, `budget()`): its tokens always, and its cost when the provider reports one or
Kern can work one out from the model's price. Sorting, Ask mail, questions about an email, the weekly recap,
Intelligence and the test button all count. **Settings → Mail → Private models → Spending** shows
(`private_ai.spending`):

- this month: what was spent, how much of it was reported by providers and how much estimated, where the month
  should end, and an estimate per month and per year from the average day of the last 30 days;
- what local models saved: the same calls at the matching hosted price;
- the last 30 days, a bar per day split by use, and the last 12 months, split by model;
- **by model**: calls, tokens in and out, spend, cost per call and spend per use, for each model (a removed
  model keeps its line under its old name);
- **by use**: calls, tokens and spend for each use (`private_ai.usage_parts`; spend recorded before uses were
  counted apart shows as "Earlier").

Set a **monthly limit** there to cap it: one limit for all private models together, estimates included. It is
Kern's own limit, apart from any limit on an OpenRouter key.

- Up to 80% of the limit nothing changes. From there the built-in rules sort a share of new mail instead of the
  model, growing evenly with the spend: none at 80%, about half at 90%, all of it at the limit
  (`private_ai.thrift_skip`; a hash of the sender and subject decides which mail, so it is the same answer at
  delivery and in the pipeline). Mail that looks risky and senders you have a rule about always go to the model.
  What the model is shown for the rest is unchanged.
- At the limit Kern stops using the model until the 1st of next month: the built-in filter sorts everything
  (phishing included), and Ask mail, the recap and Intelligence chats on a private model pause. Raising the limit
  turns it back on at once.
- Recent activity shows "Saved a call", "Saving mode" and "Limit reached".

### Your picture on mail you send

**Settings → Mail → Writing → Your picture** puts a picture on every email you send, in a `Face` header
(`backend/mail/face.py`): a 48×48 PNG inside the message itself, so there is no attachment and nothing to
fetch. The browser scales your picture down; the server, which has no image library, reduces its colours
until the PNG fits the header's limit (725 bytes) and folds the header by hand so it is never an encoded word.
Drafts saved to the server don't carry it, only mail that is sent.

Kern shows a `Face` (mail/contact_photos.py, for mail that passed DMARC or an aligned DKIM check), as do Gnus,
Claws Mail and a few others. Gmail and Outlook don't: Gmail shows pictures of Google accounts only, so the
setting explains how to make a free Google account with your own address and set a photo there. It also links
to Gravatar, which many apps and sites look up by address, and **Check mine** asks gravatar.com (through the
image proxy's guard) whether it has one for you.

### Sign-in codes

A sign-in or verification email shows its **one-time code** above the email with a **Copy code** button (web and
Android), as Gmail does. A conversation that brought a code in the last 30 minutes also has a copy chip in the list,
and on Android the new-mail notification gets a **Copy code** action (only when notifications show details). The
Android copy is marked sensitive, so the clipboard preview and keyboards keep it hidden.

The `otp-code` pipeline stage (`mail/codes.py`) finds the code with rules and stores it in `Message.otp_code`. It is
careful on purpose: a number needs a code word right beside it ("Your code is 482913", "482913 is your code", or a
line of its own under "Enter this code:"), the email has to read like a sign-in or verification email, and order,
invoice, phone and card numbers, prices, dates, promo and booking codes are left alone. Two different codes in one
email: none is offered. High-risk (phishing) mail never gets a code or a button. API: `code` on each message, and on
each conversation in `GET /api/threads` while it is fresh. Mail from before this existed: `manage.py reprocess
--stage otp-code`.

## Security

Mail makes Kern a much more valuable target, so these are deliberate:

- **Two-factor sign-in is required for mail.** `/api/mail` refuses a session unless the account
  has an authenticator set up *and* this session passed the second step
  (`backend/mail/api/guard.py`). A stolen password, or a browser that signed in before 2FA was
  turned on, never reaches a mailbox. With 2FA on, git over HTTP accepts only the separate git
  password (git clients can't send a code). You can't turn 2FA off while mail is connected.
- **TOTP codes** can't be replayed (the last used 30-second step is stored), wrong codes are
  rate limited like passwords, recovery codes are single use and stored hashed.
- **Secrets at rest.** Mail passwords and TOTP seeds are encrypted (Fernet) with a key that's a
  file outside every database: `DATA_DIR/secrets/kern.key`, created on first use with mode 0600,
  or the file named by `KERN_SECRET_BOX_KEY_FILE` (e.g. a Docker secret). A copy of a database
  or a backup zip alone doesn't reveal them. The password is write-only: the browser is only
  told whether one is stored.
- **Spam filtering** has two layers, both only for new mail (never a first sync's backlog) and
  never for anyone you've written to or a conversation you replied in. The built-in rules
  (`backend/mail/spamfilter.py`) need no model: your provider's own spam verdict
  (`X-Spam-Flag`, `X-Spam`, `X-Spam-Status`, `X-Rspamd-Action`), new senders that look like
  phishing (high risk score), and senders you've junked at least twice and never kept anything
  from. The optional private model then reads what's left. The model runs in the mail worker's
  own thread, so a slow or switched-off model never delays syncing, and mail that arrived while
  it was off is sorted when it's back (within 12 hours). To try the built-in rules on your real
  mail before trusting them: `python manage.py spam_sweep --user <name>` (dry run; add `--apply`
  to move what it found).
- **Email HTML is untrusted.** It's cleaned on the server with an allowlist sanitizer
  (`backend/mail/sanitize.py`: no scripts, event handlers, forms, frames, `javascript:` URLs or
  dangerous CSS) and then shown in a sandboxed iframe that may never run scripts, with its own
  Content-Security-Policy (`frontend/src/lib/mail/emailFrame.js`). The Android app shows it in
  a WebView with JavaScript off and all network and file access blocked.
- **Remote images and trackers are blocked** in the web app until you click "Load images", trust
  the sender, or turn on "Load images" in Settings → Mail. The Android app shows pictures by
  default, as Gmail does (whatever that setting says), except in high-risk mail, where they wait
  for "Load images". Either way they load only through Kern's image proxy, which signs each URL,
  refuses private and local addresses and pins the address it checked, so senders never see your
  IP address or browser and can't use Kern to reach your network. A picture that fails in passing (a
  dropped connection, a busy server, a download that broke off) is asked for again, up to three times;
  one that still fails is logged by the backend with the sender's host and the reason. A tracking pixel still tells
  the sender that the mail was opened, and when, from your server's address.
- **Company logos** (BIMI) need DMARC at quarantine or reject for the domain; the logo address must
  be https. The SVG is fetched through the image proxy's public-address check, capped at 64 KB,
  refused if it refers to anything outside itself (any link but `#...`, images, scripts, entities),
  and rendered by resvg to a 160 px PNG; the SVG is never served. A logo is shown only beside mail
  that passed DMARC for its own From domain and isn't suspicious, so spoofed mail never gets one,
  and never for shared providers such as gmail.com. Only the company's domain is looked up, never
  an address: with the server's own DNS resolver, or Cloudflare's and Quad9's when that one
  doesn't answer.
- **Other contact picture lookups**: Gravatar, off by default, receives a SHA-256 hash of each
  sender's address, newsletters and receipts included. Company icons, on by default, are requested for
  senders with mail in your mailbox, never for junk or suspicious ones (unless you've written to or
  added them). They come from the registrable domain. A subdomain is asked for its own icon only when
  its mail passed DMARC (or you've written to or added the sender) and its name is plain words: one
  like `u8f3a.example.com` may be made for you alone, and asking it would tell the sender that your
  address is live. Both go through the image proxy's public-address check from the mail worker.
  Only raster pictures up to 512 KB are stored (never SVG), in your own database, and a card in an
  email can only set the picture of the address that sent it.
- **Attachments** are served with `Content-Disposition: attachment`, a sandbox CSP and nosniff;
  only plain raster images (PNG, JPEG, GIF, WebP) are ever shown inline.
- **Mail servers must be public.** Users type in IMAP/SMTP hosts and the server connects to
  them, so hosts that resolve to private, loopback or link-local addresses are refused
  (`backend/mail/hosts.py`), at save time and again at every connect. Sending connects to the
  very address that was checked (no second lookup a changed DNS answer could redirect), with TLS
  still checked against the server's name. An administrator can allow local mail servers in
  Settings → Server.
- **Per-user isolation** is Kern's: mail tables live only in each user's own database. The few
  in-memory caches the mail engine keeps (contacts for the phishing rules, worker status) are
  keyed by user.
- **Phishing checks** are rules only (`backend/mail/risk/rules.py`, weights in `rules.yaml`):
  sender/display-name tricks, look-alike domains, link targets, attachment names, and
  Authentication-Results headers, which are only trusted when they carry your provider's
  authserv-id (Settings → Mail → More options). No message content leaves the server; nothing
  is sent to an AI provider.
- **One-click unsubscribe** (RFC 8058) is only offered for DKIM-verified senders and goes
  through the same public-address check as the image proxy.
- Desktop notifications say only "New mail", never the sender or subject (Android shows them
  only when unlocked, if you allow it). A conversation read anywhere else takes its Android
  notification away within about a second.
- **Send-as** passwords are encrypted like mail passwords, and their SMTP hosts must be public
  like the account's.

**Read carefully** if you review the code: `backend/mail/sanitize.py`,
`frontend/src/lib/mail/emailFrame.js`, `backend/mail/api/guard.py`, `backend/accounts/totp.py`,
`backend/kern/secretbox.py`, `backend/mail/hosts.py`, `backend/mail/imgproxy.py`,
`backend/mail/api/views_account.py`, and the `EmailView` WebView in
`android/app/src/main/java/app/kern/ui/screens/MailScreens.kt`.

## Development

```bash
cd backend
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python manage.py mail_worker          # sync every connected mailbox
.venv/bin/python manage.py demo --user alice    # or: a demo mailbox for one user, no mail server
KERN_TESTING=1 .venv/bin/python -m pytest       # mail tests (the rest: manage.py test)
```

`demo` fills an in-memory mailbox with a messy test corpus (broken encodings, hostile HTML,
phishing, duplicate Message-IDs, a 200-message thread, shipping emails) and syncs it as that
user. The user still needs two-factor sign-in to open it.

Frontend: `cd frontend && npm test` runs the mail helpers' unit tests.

## Not included

- Calendar invites are shown as attachments, not as events.
- The Android app reads, sorts and writes plain-text mail; images from the web, attachments
  downloads, labels and settings are in the web app.
- No import from or sync with Google Contacts or CardDAV, and no Google or Microsoft profile
  pictures. Which outside picture sources to use is set in the web app (the Android app shows and
  edits contacts).
- One mailbox per Kern user.
