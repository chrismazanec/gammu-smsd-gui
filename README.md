# gammu-smsd-gui

Web UI for reading and replying to SMS via a gammu-smsd modem. Pushover notifications for incoming messages. Designed to run on a Raspberry Pi / DietPi and be accessed over Tailscale.

```
Phone browser (via Tailscale) → Flask app (Pi :5001) → gammu-smsd SQLite DB
Incoming SMS → gammu-smsd RunOnReceive → pushover-notify.sh → Pushover
Incoming SMS → gammu-smsd SQLite DB → Flask app → Web Push → installed app
```

- **Read**: queries `inbox` + `sentitems` tables
- **Send**: inserts into `outbox` table (gammu-smsd picks it up and sends)
- **Notify**: Pushover push notification on incoming SMS. By default Pushover gets only "New SMS" and a link with the inbox ID, never the number, the name or the text. The link opens the conversation after login. Set `PUSHOVER_SHOW_SENDER=1` to put the sender (contact name or number) into the title, or `PUSHOVER_SHOW_TEXT=1` to put the sender and the text into the notification
- **Web Push** (optional): the installed app shows its own notification with sender and text, encrypted, and Android puts a badge on the app icon
- **Contacts**: resolves phone numbers to names via Google Contacts CSV export; search by name or number when you write a new SMS
- Conversations grouped by phone number. Delete one: swipe left (touch; an Undo button shows for 5 s before the server deletes), the trash icon on hover (mouse), or the trash icon in the chat header (both ask first)
- **Search**: one field for names, numbers and message text (case and diacritics do not matter); a message hit opens the conversation at that message
- Mobile-first dark UI, installable as PWA
- Password-protected via session cookie

## Why this project

I was looking for a cheap international calls solution with some privacy. I use a data-only SIM in my phone and keep my original SIM card in a small GSM modem attached to a Raspberry Pi Zero 2 back home. Phone calls are redirected to a VoIP provider, so I can make and receive calls worldwide at local rates. But I still needed a way to receive occasional SMS messages — 2FA/MFA codes, bank notifications, and similar — and occasionally reply to retro people who still text. Hence this project.

## Hardware

Works with any hardware compatible with gammu-smsd. Example setup:

- [Raspberry Pi Zero 2 W](https://rpishop.cz/raspberry-pi-zero/5114-raspberry-pi-zero-2-w-s-pripajenym-gpio-headerem.html)
- [Waveshare R800C GSM/GPRS HAT](https://rpishop.cz/iot-karty/5983-waveshare-r800c-gsmgprs-hat.html)
- SIM card with SMS plan

## Two ways to install

- **Docker** (below): gammu-smsd, the web UI and a reverse proxy as containers. Good for a server that already runs Docker.
- **Plain install** (the sections after it): Debian packages, a Python venv and systemd. Lightest, and the better choice for a small board such as a Raspberry Pi Zero 2.

## Docker

The repo has two images, built with the repo root as context:

- `docker/gammu.Dockerfile`: Debian `gammu-smsd` plus `pushover-notify.sh` and `spam.py` (with `python3`, for the spam rules). Mount the config at `/etc/gammu-smsdrc` and the database directory at `/var/lib/gammu`.
- `docker/gui.Dockerfile`: the web UI under gunicorn on port 5001.

Compose can build them straight from GitHub:

```yaml
x-app-repo: &app_repo https://github.com/chrismazanec/gammu-smsd-gui.git#main

services:
  gammu:
    build: { context: *app_repo, dockerfile: docker/gammu.Dockerfile }
    restart: unless-stopped
    user: "1000:1000"
    group_add: ["20"]                 # dialout
    env_file: app.env                 # PUSHOVER_USER, PUSHOVER_TOKEN, GAMMU_GUI_URL
    environment: { TZ: Europe/Prague } # gammu writes local times
    volumes:
      - ./gammu-smsdrc:/etc/gammu-smsdrc:ro
      - ./data:/var/lib/gammu
      - /dev:/hostdev
    device_cgroup_rules: ["c 188:* rmw"]  # ttyUSB*

  gui:
    build: { context: *app_repo, dockerfile: docker/gui.Dockerfile }
    restart: unless-stopped
    user: "1000:1000"
    env_file: app.env                 # GAMMU_GUI_PASSWORD, SECRET_KEY
    environment:
      TZ: Europe/Prague
      GAMMU_DB_PATH: /var/lib/gammu/smsd.db
      CONTACTS_CSV: /app/contacts.csv
    ports: ["127.0.0.1:5001:5001"]    # put an HTTPS proxy in front
    volumes:
      - ./data:/var/lib/gammu
      - ./contacts.csv:/app/contacts.csv:ro
```

In `gammu-smsdrc` set `logfile = stderr`, `RunOnReceive = /usr/local/bin/pushover-notify.sh` and `device = /hostdev/serial/by-id/<your modem>`.

Why the whole `/dev` and not `devices:`: Docker resolves a passed device once, when the container starts. When the modem drops off USB and comes back as another `ttyUSB` node, the device inside the container stays dead and gammu-smsd retries it forever. With the host `/dev` mounted, the by-id link always points to the live node. The cgroup rule still blocks every device except `ttyUSB*`.

Name the env file `app.env`, not `.env`: Compose reads `.env` for its own variable substitution.

## DietPi configuration

TODO

## Install gammu-smsd

```bash
apt -y install sqlite3 libdbd-sqlite3 gammu-smsd
```

### Configure gammu-smsd

```bash
cat > /etc/gammu-smsdrc << EOF
[gammu]
device = /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0
connection = at115200

[smsd]
logfile = syslog
debuglevel = 0

service = sql
driver = sqlite3
dbdir = /var/lib/gammu
database = smsd.db

RunOnReceive = /home/dietpi/gammu-smsd-gui/pushover-notify.sh
EOF
```

### Initialize the SQLite database

```bash
mkdir -p /var/lib/gammu
sqlite3 /var/lib/gammu/smsd.db < /usr/share/doc/gammu/examples/sql/sqlite.sql

systemctl enable --now gammu-smsd.service
systemctl status gammu-smsd.service
```

### Auto-restart on modem failure

USB modems occasionally drop due to protocol errors or timeouts. Install the systemd drop-in to auto-restart gammu-smsd on failure (max 5 restarts per 5 minutes):

```bash
sudo cp -r gammu-smsd.service.d /etc/systemd/system/
sudo systemctl daemon-reload
```

### Test sending a message

```bash
gammu-smsd-inject TEXT +1234567890 -unicode -text "hello world from the daemon!"
```

### Check sent/received messages

```bash
sqlite3 -header -column /var/lib/gammu/smsd.db "SELECT ReceivingDateTime,SenderNumber,TextDecoded FROM inbox"
sqlite3 -header -column /var/lib/gammu/smsd.db "SELECT SendingDateTime,DestinationNumber,TextDecoded FROM sentitems"
```

### Tips

- Use `ls -l /dev/serial/by-id/` to find your modem's stable device path and put that in the `device` line in `/etc/gammu-smsdrc`
- Don't use `/dev/ttyUSB0` directly: if the modem briefly drops off USB while gammu-smsd holds the port open, it comes back as `/dev/ttyUSB1` and the daemon retries the old path forever (it doesn't exit, so systemd's `Restart=on-failure` never fires)
- Check `journalctl -u gammu-smsd -f` to watch logs in real time
- Increase `debuglevel` to `1` or `2` in the config for troubleshooting

## Setup gammu-smsd-gui

```bash
sudo apt install python3-venv
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

## Run locally (development)

```bash
python create_test_db.py
GAMMU_DB_PATH=test_smsd.db GAMMU_GUI_PASSWORD=sms CONTACTS_CSV=contacts.example.csv venv/bin/python app.py
# Open http://localhost:5001, password: sms
```

## Deploy

First install, on the server:

```bash
git clone https://github.com/chrismazanec/gammu-smsd-gui.git ~/gammu-smsd-gui
cd ~/gammu-smsd-gui
sudo apt install python3-venv -y
python3 -m venv venv
venv/bin/pip install -r requirements.txt

# Create .env from example and edit (set SECRET_KEY, or every restart logs you out)
cp .env.example .env
chmod 600 .env
vim .env

# Ensure your user can write to the gammu DB directory
sudo chown root:gammu /var/lib/gammu
sudo chmod g+w /var/lib/gammu
sudo usermod -aG gammu dietpi

# Install and start web app
sudo cp gammu-smsd-gui.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now gammu-smsd-gui
```

Updates, from the dev machine (the server always tracks `main`):

```bash
git push
ssh dietpi@<host> 'cd ~/gammu-smsd-gui && git pull --ff-only && venv/bin/pip install -q -r requirements.txt && sudo systemctl restart gammu-smsd-gui'
```

`.env`, `contacts.csv`, `spam-rules.json` and `push.json` are gitignored, so pulls never touch them.

## HTTPS (needed for the PWA)

Browsers install a PWA and run its service worker only over HTTPS. Put a reverse proxy in front of gunicorn, for example Caddy, and bind gunicorn to `127.0.0.1`. To keep the app private (LAN and Tailscale only), get the certificate through the ACME DNS challenge, so no port has to be open to the internet. Then set `GAMMU_GUI_URL` in `.env` to the HTTPS address.

If the installed app shows "Server not reachable" on the home Wi-Fi but works over the VPN, the browser may not reach devices in the local network. Newer Android versions give this permission to each app. The installed app runs in the browser that installed it, so allow it there: Android settings → Apps → Chrome → Permissions → **Nearby devices**. Over a VPN the traffic goes through the tunnel, so it works without the permission.

## Web Push

The app can send its own notifications, next to Pushover or in place of it. It needs HTTPS. Tap the bell in the list header and allow notifications, once on each device. It cannot be on by default: the browser and Android ask for your permission. The first time can take up to a minute. Later it stays on.

Android may show the notification only on the lock screen and as a badge, with no pop-up at the top. A web app cannot change this. Turn it on once in the Android settings: Apps → SMS → Notifications → the category → **Banners** (other phones call it "Pop on screen").

Each SMS gets its own notification with the sender and the text, and a tap opens the conversation at that message. Android shows a badge on the app icon while a notification is there: a dot, or a number, as the launcher decides.

The push is encrypted for the one browser that subscribed (RFC 8291). The push service (Google for Chrome) sees when one was sent and its size, but no number, name or text. The phone can show the text on the lock screen; Android's settings can hide it there. A text over 800 characters is cut in the notification. Spam sends no push. The app closes the notifications of a conversation that you have read. An SMS that you read on another device keeps its notification until you open the app.

There is nothing to configure. The web app looks for new SMS every 3 s and sends the push itself, so it must run, with one gunicorn worker (the default), and reach the internet. `push.json` next to the database holds the signing key and the subscriptions. Keep it private. If you lose it, tap the bell again on each device.

## Contacts

The app shows contact names in the conversation list, in the chat header and, with `PUSHOVER_SHOW_SENDER=1` or `PUSHOVER_SHOW_TEXT=1`, in the Pushover title. In the New Message dialog, type part of a name or at least 3 digits of a number: the app lists matching contacts (case and diacritics do not matter, so "stefan" finds "Štefan"). A contact with more numbers shows each number with its Google label.

The contacts come from one of two sources:

1. **Google sync** (`contacts_sync.py`, Google People API): writes `contacts.json` next to the database. When this file exists, the app uses it.
2. **CSV export**: export your Google Contacts as "Google CSV" and save it as `contacts.csv` in the project directory (gitignored; `contacts.example.csv` shows the format). Set `CONTACTS_CSV`.

The app checks the source file on each request and reloads it when it changes. No restart is needed. Each load also writes `contacts.tsv` (number, tab, name) next to the database. `pushover-notify.sh` reads it, so the notification needs no Python for the name. Set `CONTACTS_TSV` if the file is not at `/var/lib/gammu/contacts.tsv`.

### Google sync

The sync reads your contacts with the read-only scope `contacts.readonly`. It needs an OAuth client and a refresh token, made once:

1. Open [Google Cloud console](https://console.cloud.google.com/), create a project, for example `sms-contacts`. With Google Workspace, create it in your organization.
2. **APIs & Services → Library**: search "Google People API" and click **Enable**.
3. **Google Auth Platform → Branding** (or **OAuth consent screen**): click **Get started**. App name `SMS contacts`, your e-mail as support e-mail. **Audience**:
   - **Internal** if your contacts are in a Google Workspace account. Only users of your organization can log in. The refresh token does not expire.
   - **External** for a personal `@gmail.com` account. Then go to **Audience** and click **Publish app** (status *In production*). In status *Testing*, Google revokes the refresh token after 7 days. Google does not need to verify the app for your own use; the login only shows the warning "Google hasn't verified this app" (click **Advanced → Go to SMS contacts**).
4. **Data access → Add or remove scopes**: add `https://www.googleapis.com/auth/contacts.readonly`. Save.
5. **Clients → Create client**: application type **Desktop app**, name `sms-contacts`. Copy the client ID and the client secret.
6. On a computer with a browser, get the refresh token:

   ```bash
   GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... python3 contacts_sync.py auth > refresh-token
   ```

   Log in with the account that has the contacts and allow read access. The script prints only the token, on stdout. Pipe it into your password manager instead of a file if you can.
7. Put `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_REFRESH_TOKEN` into the web app's environment (`.env`, or an env file for Docker). Delete the `refresh-token` file.

Then:

- The ⟳ button in the header appears and syncs on a tap. Its tooltip shows the last sync.
- For a daily sync, run `python contacts_sync.py` from a timer. Docker: `docker exec <gui container> python contacts_sync.py`. Plain install, as a systemd service: `EnvironmentFile=/home/dietpi/gammu-smsd-gui/.env`, `ExecStart=/home/dietpi/gammu-smsd-gui/venv/bin/python contacts_sync.py`, `WorkingDirectory=/home/dietpi/gammu-smsd-gui`. It exits non-zero when the sync fails.
- To stop the access: [Google Account → Security → Your connections to third-party apps](https://myaccount.google.com/connections), remove `SMS contacts`.

Google returns a number in E.164 form (`+421905123456`) when it can parse it, so a contact saved as `0905 123 456` still matches the sender numbers that gammu stores.

## Spam

Spam rules move incoming messages into a Spam folder. A spam message is not in the Messages list, it does not count as unread, and it sends no Pushover notification. Nothing is deleted: the rules only decide where the app shows a message. When you change a rule, the stored messages move at once.

Open the folder with the Spam button (a crossed circle) in the list header. **Rules** in the folder opens the rule list. A rule has a sender condition, a text condition, or both. With both, both must match.

| Condition | Plain value | `/regex/` |
|-----------|-------------|-----------|
| Sender | the whole sender: a number (`+421900123456`, spaces do not matter) or a name (`InfoSMS`) | searched in the sender, for example `/^(info\|promo)/` |
| Text | the message contains it, for example `výhra` | searched in the text, for example `/bit\.ly\|tinyurl/` |

Case and diacritics do not matter, so `vyhra` matches "VÝHRA". The regex syntax is that of Python. While you type a rule, the dialog shows how many stored messages it matches, with three examples. Each saved rule shows this count too.

Two shortcuts make rules from a chat:

- The crossed circle in the chat header blocks that sender.
- **Not spam** in a spam chat removes the block of that sender. If another rule still matches, the sender goes to the "Never spam" list, which wins over all rules.

A contact is never spam, so a text rule cannot hide a message from a person you know. Outgoing messages are never spam. A long incoming SMS is stored in parts, and a text rule sees each part alone.

The rules are in `spam-rules.json` next to the database (set `SPAM_RULES` for another path). `spam-rules.example.json` is a sample with common Slovak spam patterns (link shorteners, casino, prizes, loans, fake parcel fees) and one combined rule. To start from it, copy it to that place, or type its rules into the dialog. Check each count: a pattern like the link shorteners also matches honest senders. `spam.py` holds the matching. The web app imports it, and `pushover-notify.sh` runs `python3 spam.py check` from its own directory, so both decide the same. The hook needs `python3` for this; the Docker image has it. Without `python3`, without `spam.py` or without the rules file, the hook treats nothing as spam and sends the notification.

## Gammu unicode support

For emoji in outgoing SMS, the app uses `Unicode_No_Compression` coding. For incoming SMS, gammu has limited emoji support — this is a known gammu limitation with characters outside the Basic Multilingual Plane.

## Long messages (multipart SMS)

Outgoing messages longer than 70 characters (Unicode SMS single-part limit) are split into 67-char segments. The first segment goes into `outbox` with `MultiPart='true'`, the rest into `outbox_multipart`. Each segment carries a concatenation UDH (`050003<ref><total><seq>`) so the recipient's phone reassembles them into one SMS.

In the UI, outgoing messages are reassembled from `sentitems` (sent parts) plus any remaining parts still pending in `outbox_multipart`, and pending `outbox` rows are shown immediately so the message appears without a delay. Timestamps use `InsertIntoDB` (click time) so a message doesn't jump in the list when gammu moves parts from outbox to sentitems. Empty inbox rows (continuation parts of reassembled incoming multipart) are filtered out.

Pushover notifications prefer gammu's `DECODED_1_TEXT` (full reassembled text) over per-part `SMS_1_TEXT`, and skip continuation parts with empty body.
