# AGENTS.md

Guidance for coding agents working in this repository.

## What this is

A single-page Flask web app for reading/sending SMS through a `gammu-smsd` modem daemon, meant to run on a small always-on box (Raspberry Pi / DietPi) and be reached over Tailscale. It does not talk to the modem directly — it reads and writes the SQLite database that `gammu-smsd` itself polls (`inbox`, `outbox`, `sentitems`, `outbox_multipart` tables, schema owned by gammu, not this repo). Incoming SMS notifications go out via Pushover through a shell script gammu-smsd invokes directly (`RunOnReceive`), independent of the Flask app; the Flask app can also send Web Push (`push.py`). Spam rules (`spam.py`) move incoming messages into a Spam folder and stop their notification.

```
Phone browser (via Tailscale) → Flask app (Pi :5001) → gammu-smsd SQLite DB ← gammu-smsd daemon ↔ modem
Incoming SMS → gammu-smsd RunOnReceive → pushover-notify.sh → Pushover
```

## Running locally

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
python create_test_db.py   # (re)creates test_smsd.db with sample conversations
GAMMU_DB_PATH=test_smsd.db GAMMU_GUI_PASSWORD=sms CONTACTS_CSV=contacts.example.csv venv/bin/python app.py
# http://localhost:5001, password: sms
```

There is no test suite, linter, or build step, only a self-check of the Web Push sender: `venv/bin/python test_push.py`. `app.py` requires `GAMMU_DB_PATH` and `GAMMU_GUI_PASSWORD` env vars at startup and will refuse to boot without them (see `.env.example` for the full set, including `PUSHOVER_USER`/`PUSHOVER_TOKEN`/`GAMMU_GUI_URL`/`CONTACTS_CSV`). `create_test_db.py` hand-builds gammu's `inbox`/`outbox`/`sentitems` table schema from scratch — if gammu's real schema changes, update it there too.

## Architecture

- **`app.py`** — the entire backend: Flask routes, auth (single shared password, session cookie signed with `SECRET_KEY` from `.env`; without it a random key is made per process, so every restart logs the user out), SQLite access (`get_db()`, one connection per request, WAL mode), and the contacts CSV loader. No ORM, no migrations — raw SQL against gammu's tables.
- **`templates/index.html`** + **`static/app.js`** + **`static/style.css`** — single-page app, no build tooling/framework. `app.js` does auth (every request goes through `api()`: only a 401 shows the login; a network error or a proxy 502–504, e.g. while the server restarts, shows the "not reachable" bar and retries; at start the page asks `/api/session`, which always answers 200), history (an open chat is a history entry `#number`, so the back gesture returns to the list), a link from another app (`/?text=...#%2B<number>` opens that chat with the text in the field and sends nothing; the text leaves the address at once), polling (15s interval via `setInterval`), conversation list rendering, delete (swipe on touch, with a 5 s Undo before the DELETE request: `deleteWithUndo()`, flushed by a second swipe or when the page is hidden; a hover trash button in the list and one in the chat header, both with `confirm()`), and message compose, all via vanilla `fetch`.
- **`static/sw.js`** / **`static/manifest.json`** — PWA install support (mobile-first dark UI, installable to home screen). `sw.js` is served by the `/sw.js` route in `app.py`, not from `/static/`, so its scope covers `/`; keep it there. It is network-first, so a deploy needs no cache-name bump; when the proxy answers 502–504 it serves the cached page. PNG icons (`icon-192/512.png`, `apple-touch-icon.png`) are rendered from `icon.svg` with `rsvg-convert`. Browsers only install a PWA and run a service worker over HTTPS (or on localhost).
- **Contacts** — two sources: `contacts.json` from the Google sync (`contacts_sync.py`, People API, read-only, stdlib only; `python contacts_sync.py` syncs, `... auth` prints a refresh token) wins over `contacts.csv` (Google Contacts CSV export, gitignored; the tracked `contacts.example.csv` is a 5-line sample). `get_contacts()` in `app.py` stats the source on each call and reloads on change; it holds the phone→name lookup and the name/number/label list served by `/api/contacts` (the search in the New Message dialog runs in `app.js`). `/api/contacts/sync` (GET status, POST sync) backs the ⟳ button, shown only when the `GOOGLE_*` variables are set. Each load writes `contacts.tsv` for `pushover-notify.sh`. Never read, print, or commit real contact data (`contacts.csv`, `contacts.json`, `contacts.tsv`) — the GitHub repo is public.
- **Spam** — `spam.py` (stdlib only) holds the rules and the matching: a rule has a sender condition, a text condition or both, each plain or `/regex/`, folded for case and diacritics. Rules and the allow list live in `spam-rules.json` next to the database (gitignored, may hold real numbers: never read, print or commit it). Nothing is stored per message: `spam_checker()` in `app.py` decides at read time, and `?spam=1` on `/api/conversations`, `/api/conversations/<number>` (GET, DELETE, `/read`) and `/api/search` selects the Spam folder; without it the same routes leave the spam out. Only incoming messages can be spam, and a contact never is. `/api/spam/rules` and `/api/spam/allow` back the Rules dialog, Block and Not spam. In `app.js` the folder is `spamView` with its own history entry (`#spam`); every request adds `viewQuery()`. `pushover-notify.sh` calls `python3 spam.py check` and fails open (no Python, no file, broken file: the notification goes out). Keep `spam.py` free of imports from the app: the gammu image copies only that file.
- **`pushover-notify.sh`** — invoked directly by gammu-smsd's `RunOnReceive` hook (not by the Flask app), reads Pushover creds from the environment (Docker) or from `.env` next to it, and posts a push notification for incoming SMS. By default the notification carries no number, name or text, only a link `#sms-<inbox ID>` (gammu appends the inbox ID as `$1`); `app.js` resolves it through `/api/inbox/<id>` after login. `PUSHOVER_SHOW_SENDER=1` adds the sender to the title; `PUSHOVER_SHOW_TEXT=1` restores sender and text. Runs independently of whether the Flask app is up. The sender name comes from `contacts.tsv`, which `app.py` (`write_contacts_tsv()`) writes next to the database on each contacts load; keep its number normalization the same as `normalize_phone()` (in `contacts_sync.py`).
- **Web Push** — `push.py` runs one thread in the web app: every 3 s it compares the inbox with the last ID sent to each subscription and sends one push per SMS, encrypted for that browser (`encrypt()`, RFC 8291), so Google sees no data. `new_sms()` in `app.py` makes the payload (at most 4 KB) and leaves out spam and empty parts. `push.json` next to the database (gitignored, mode 600) holds the VAPID private key and the subscriptions: never read, print or commit it. One gunicorn worker only, more would send duplicates. `sw.js` shows the notifications, which give the badge on the Android icon; a tap opens `#sms-<inbox ID>` (`openSms()`), and `closeNotifications()` takes away those of read conversations. `/api/push` backs the bell button.
- **`docker/gammu.Dockerfile`** / **`docker/gui.Dockerfile`** — images for the Docker install (README "Docker"); context is the repo root. Deployments may build them straight from GitHub `main`, so whatever is pushed to `main` ships on the next build.
- **`gammu-smsd-gui.service`** / **`gammu-smsd.service.d/restart.conf`** — systemd unit for the web app (runs under gunicorn) and a drop-in for gammu-smsd's own auto-restart-on-failure behavior, for the plain (non-Docker) install. Not used in local dev.

### Search

The search field filters `convosCache` by name/number in `app.js` (`matchConversation()`), and `/api/search` returns messages whose text contains every word. Both fold case and diacritics (`fold()` in `app.py` and in `app.js`). `/api/search` and `/api/conversations` share `ALL_MESSAGES_SQL`; the per-conversation query in `conversation_messages()` is the same union filtered by number, so keep the three in step. A hit opens the chat with `focus` (timestamp + text) and `renderMessages()` scrolls to it. `loadMessages()` redraws only when the messages changed, so polling keeps the scroll position.

### Conversations model

There's no message/conversation table — conversations are synthesized in SQL by `UNION ALL`-ing three gammu tables (`inbox` for incoming, `sentitems` for sent, `outbox`/`outbox_multipart` for pending-not-yet-sent) and grouping by phone number in Python (`conversations()` and `conversation_messages()` in `app.py`). Any change to how messages are listed or ordered likely needs to touch both of those routes symmetrically, plus mirror logic in `app.js`'s renderers.

### Multipart (long) SMS

Outgoing text over 70 chars is split client-side in `send()` (`app.py`) into 67-char segments with a manual concatenation UDH (`050003<ref><total><seq>`) so the recipient's phone reassembles them; segment 1 goes to `outbox`, the rest to `outbox_multipart`. Both `conversations()` and `conversation_messages()` reassemble outgoing multipart text by `GROUP_CONCAT`-ing `sentitems`/`outbox_multipart` by `SequencePosition`, and use `InsertIntoDB` (not gammu's sent/delivery timestamp) so a message's position in the list doesn't jump when gammu moves it from `outbox` to `sentitems`. `pushover-notify.sh` prefers gammu's own reassembled `DECODED_1_TEXT` over the per-part `SMS_1_TEXT` and skips empty continuation-part invocations. See the README's "Long messages" section for the full rationale before changing any of this — the ordering/timestamp choices are deliberate workarounds, not incidental.

## Gotchas

- Emoji in incoming SMS are limited by gammu itself (outside the Basic Multilingual Plane) — this is a known upstream limitation, not a bug in this app.
- `Processed` column on `inbox` (used for unread tracking) may not exist in all gammu versions — `conversations()` already catches `sqlite3.OperationalError` for this; preserve that if touching unread logic.
- gammu-smsd logs `DBI error -6: An invalid or out-of-range index was passed to libdbi` every 30 s. This is known log noise, not a fault and not from this app: do not report it and do not investigate it again. On each poll gammu-smsd reads the `outbox`; when it is empty, `dbi_result_next_row()` correctly finds no row, but Debian's libdbi (patch `re-enable_call_to_error_handler.patch`) also sends `DBI_ERROR_BADIDX` (-6) to the error callback, and gammu-smsd logs each callback error. It shows on the Docker image and on the plain install. A different DBI error number is a real finding.
- gammu-smsd must be pointed at the modem via `/dev/serial/by-id/...`, never `/dev/ttyUSB0`. If the modem drops off USB while the daemon holds the port, it re-enumerates as `ttyUSB1` and gammu-smsd retries the old path forever without exiting — so the `Restart=on-failure` drop-in never fires. With a by-id path the daemon's own 30 s retry reconnects by itself.

## Deployment

The generic install and deploy procedure is in the README. Details of the actual production host are deliberately kept out of this public repo. They live in the private sibling repo `../gammu-smsd-gui-deploy` (HTTPS proxy, DNS, host config, deploy script): if it exists, read its `AGENTS.md` before doing anything deployment-related. Never put host-specific details (hostnames, addresses, users, versions) into this repo.

Git workflow: everything goes straight to `main` — no feature branches.
