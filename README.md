# gammu-smsd-gui

Web UI for reading and replying to SMS via a gammu-smsd modem. Pushover notifications for incoming messages. Designed to run on a Raspberry Pi / DietPi and be accessed over Tailscale.

```
Phone browser (via Tailscale) → Flask app (Pi :5001) → gammu-smsd SQLite DB
Incoming SMS → gammu-smsd RunOnReceive → pushover-notify.sh → Pushover
```

- **Read**: queries `inbox` + `sentitems` tables
- **Send**: inserts into `outbox` table (gammu-smsd picks it up and sends)
- **Notify**: Pushover push notification on incoming SMS with link to web UI
- **Contacts**: resolves phone numbers to names via Google Contacts CSV export
- Conversations grouped by phone number, swipe left to delete
- Mobile-first dark UI, installable as PWA
- Password-protected via session cookie

## Why this project

I was looking for a cheap international calls solution with some privacy. I use a data-only SIM in my phone and keep my original SIM card in a small GSM modem attached to a Raspberry Pi Zero 2 back home. Phone calls are redirected to a VoIP provider, so I can make and receive calls worldwide at local rates. But I still needed a way to receive occasional SMS messages — 2FA/MFA codes, bank notifications, and similar — and occasionally reply to retro people who still text. Hence this project.

## Hardware

Works with any hardware compatible with gammu-smsd. Example setup:

- [Raspberry Pi Zero 2 W](https://rpishop.cz/raspberry-pi-zero/5114-raspberry-pi-zero-2-w-s-pripajenym-gpio-headerem.html)
- [Waveshare R800C GSM/GPRS HAT](https://rpishop.cz/iot-karty/5983-waveshare-r800c-gsmgprs-hat.html)
- SIM card with SMS plan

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

`.env` and `contacts.csv` are gitignored, so pulls never touch them.

## Contacts

Export your Google Contacts as "Google CSV" and place the file as `contacts.csv` in the project directory (gitignored; `contacts.example.csv` is a sample of the format). The app resolves phone numbers to contact names in the conversation list and chat header.

To update contacts, re-export and replace the file, then restart the service.

## Gammu unicode support

For emoji in outgoing SMS, the app uses `Unicode_No_Compression` coding. For incoming SMS, gammu has limited emoji support — this is a known gammu limitation with characters outside the Basic Multilingual Plane.

## Long messages (multipart SMS)

Outgoing messages longer than 70 characters (Unicode SMS single-part limit) are split into 67-char segments. The first segment goes into `outbox` with `MultiPart='true'`, the rest into `outbox_multipart`. Each segment carries a concatenation UDH (`050003<ref><total><seq>`) so the recipient's phone reassembles them into one SMS.

In the UI, outgoing messages are reassembled from `sentitems` (sent parts) plus any remaining parts still pending in `outbox_multipart`, and pending `outbox` rows are shown immediately so the message appears without a delay. Timestamps use `InsertIntoDB` (click time) so a message doesn't jump in the list when gammu moves parts from outbox to sentitems. Empty inbox rows (continuation parts of reassembled incoming multipart) are filtered out.

Pushover notifications prefer gammu's `DECODED_1_TEXT` (full reassembled text) over per-part `SMS_1_TEXT`, and skip continuation parts with empty body.
