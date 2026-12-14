import csv
import json
import os
import random
import re
import secrets
import sqlite3
import unicodedata
from datetime import timedelta
from functools import wraps

from flask import (
    Flask,
    jsonify,
    render_template,
    request,
    send_from_directory,
    session,
)

import contacts_sync
from contacts_sync import normalize_phone

for var in ("GAMMU_DB_PATH", "GAMMU_GUI_PASSWORD"):
    if var not in os.environ:
        raise SystemExit(f"Missing required environment variable: {var}. Copy .env.example to .env and fill it in.")

app = Flask(__name__)
# Without a fixed SECRET_KEY each restart makes a new key and logs everyone out.
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
# Keep the login when the browser or the installed app closes. Each request
# renews the cookie, so only a year without use logs the user out.
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=365)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

GAMMU_DB_PATH = os.environ["GAMMU_DB_PATH"]
GAMMU_GUI_PASSWORD = os.environ["GAMMU_GUI_PASSWORD"]
CONTACTS_CSV = os.environ.get("CONTACTS_CSV")


def load_contacts_csv():
    """Load the Google CSV export.

    Returns (lookup, entries): lookup maps a normalized number to a name,
    entries is one {name, number, label} per phone number, sorted by name,
    for the search in the new-message dialog.
    """
    contacts, entries = {}, []
    with open(contacts_csv_path(), encoding='utf-8') as f:
        for row in csv.DictReader(f):
            # Build display name from first/last or fall back to org
            parts = [row.get('First Name', ''), row.get('Last Name', '')]
            name = ' '.join(p for p in parts if p).strip()
            if not name:
                name = row.get('Organization Name', '').strip()
            if not name:
                continue
            # Check all phone columns ("Phone 1 - Value", label in "Phone 1 - Label")
            seen = set()
            for key in row:
                if key.startswith('Phone') and key.endswith('Value') and row[key]:
                    label = (row.get(key[:-len('Value')] + 'Label') or '').lstrip('* ').strip()
                    for num in row[key].split(':::'):
                        normalized = normalize_phone(num.strip())
                        if normalized:
                            contacts[normalized] = name
                            if normalized not in seen:
                                seen.add(normalized)
                                entries.append({"name": name, "number": normalized, "label": label})
    entries.sort(key=lambda e: contacts_sync.sort_key(e["name"]))
    return contacts, entries


def load_contacts_json():
    """Load contacts.json written by contacts_sync.py (Google People API)."""
    with open(contacts_sync.json_path(), encoding="utf-8") as f:
        data = json.load(f)
    contacts, entries = {}, []
    for c in data.get("contacts", []):
        entries.append({"name": c["name"], "number": c["number"], "label": c.get("label", "")})
        for number in [c["number"], *c.get("aliases", [])]:
            contacts.setdefault(number, c["name"])
    return contacts, entries, data.get("synced")


def contacts_csv_path():
    return os.path.join(os.path.dirname(__file__), CONTACTS_CSV) if CONTACTS_CSV else None


def contacts_source():
    """contacts.json from the Google sync wins over the CSV export."""
    path = contacts_sync.json_path()
    if os.path.exists(path):
        return "google", path
    csv_path = contacts_csv_path()
    if csv_path and os.path.exists(csv_path):
        return "csv", csv_path
    return None, None


_contacts = {"key": "not loaded", "lookup": {}, "list": [], "source": None, "synced": None}


def get_contacts():
    """Current contacts. Reloads when the source file changes (sync, new export),
    so no restart is needed. One stat() per call."""
    source, path = contacts_source()
    try:
        key = (path, os.stat(path).st_mtime_ns) if path else None
    except OSError:
        key = None
    if key == _contacts["key"]:
        return _contacts
    lookup, entries, synced = {}, [], None
    try:
        if source == "google":
            lookup, entries, synced = load_contacts_json()
        elif source == "csv":
            lookup, entries = load_contacts_csv()
    except (OSError, ValueError, KeyError) as e:
        print(f"Warning: cannot load contacts from {path}: {e}")
        if _contacts["list"]:
            return _contacts  # keep the last good copy
    if source is None and CONTACTS_CSV:
        print(f"Warning: CONTACTS_CSV={CONTACTS_CSV} not found and no contacts.json, no contact names")
    _contacts.update(key=key, lookup=lookup, list=entries, source=source, synced=synced)
    write_contacts_tsv(lookup)
    return _contacts


def write_contacts_tsv(contacts):
    """Write number<TAB>name next to the database for pushover-notify.sh.

    gammu-smsd runs the hook, possibly in another container without Python,
    so it gets a ready lookup table. Same mode as the database file.
    """
    db_dir = os.path.dirname(os.path.abspath(GAMMU_DB_PATH))
    path = os.path.join(db_dir, "contacts.tsv")
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            for number, name in sorted(contacts.items()):
                name = re.sub(r"[\t\r\n]+", " ", name)
                f.write(f"{number}\t{name}\n")
        if os.path.exists(GAMMU_DB_PATH):
            os.chmod(tmp, os.stat(GAMMU_DB_PATH).st_mode & 0o666)
        os.replace(tmp, path)
    except OSError as e:
        print(f"Warning: cannot write {path}: {e}")


get_contacts()


def get_db():
    conn = sqlite3.connect(GAMMU_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def session_problem():
    """Why the request has no valid login, for the log. Never logs the cookie."""
    if app.config["SESSION_COOKIE_NAME"] not in request.cookies:
        return "no session cookie"
    if not session:
        return "session cookie not valid (other SECRET_KEY, or changed)"
    return "session cookie valid, but not logged in"


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("authenticated"):
            print(f"401 {request.method} {request.path}: {session_problem()}", flush=True)
            return jsonify({"error": "unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/sw.js")
def service_worker():
    # Served from the root, not /static/, so its scope covers the whole app.
    # no-cache makes the browser check for a new worker on every load.
    resp = send_from_directory(app.static_folder, "sw.js", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json()
    if data and data.get("password") == GAMMU_GUI_PASSWORD:
        session.permanent = True
        session["authenticated"] = True
        return jsonify({"ok": True})
    print("Login refused: wrong password", flush=True)
    return jsonify({"error": "wrong password"}), 401


@app.route("/api/session")
def session_status():
    """The page asks this at start. It always answers 200, so the page can
    tell "not logged in" from "server not reachable" (a proxy error)."""
    if not session.get("authenticated"):
        print(f"Session check: {session_problem()}", flush=True)
        return jsonify({"authenticated": False})
    return jsonify({"authenticated": True})


@app.route("/api/contacts")
@login_required
def contacts():
    return jsonify(get_contacts()["list"])


def sync_status():
    c = get_contacts()
    return {"enabled": contacts_sync.configured(), "source": c["source"],
            "synced": c["synced"], "count": len(c["list"])}


@app.route("/api/contacts/sync", methods=["GET", "POST"])
@login_required
def contacts_sync_route():
    if request.method == "POST":
        try:
            contacts_sync.sync()
        except (contacts_sync.SyncError, OSError) as e:
            return jsonify({**sync_status(), "error": str(e)}), 502
    return jsonify(sync_status())


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})


# Every message with its number: incoming from inbox (without the empty
# continuation parts), sent ones reassembled from sentitems/outbox_multipart,
# pending ones from outbox. Same shape as in conversation_messages().
ALL_MESSAGES_SQL = """
                SELECT
                    SenderNumber AS number,
                    TextDecoded AS text,
                    ReceivingDateTime AS timestamp,
                    'incoming' AS direction
                FROM inbox
                WHERE TextDecoded != ''
                UNION ALL
                SELECT
                    s.DestinationNumber AS number,
                    (SELECT GROUP_CONCAT(TextDecoded, '' ORDER BY SequencePosition) FROM (
                        SELECT TextDecoded, SequencePosition FROM sentitems WHERE ID = s.ID
                        UNION ALL
                        SELECT TextDecoded, SequencePosition FROM outbox_multipart WHERE ID = s.ID
                    )) AS text,
                    datetime(s.InsertIntoDB, 'localtime') AS timestamp,
                    'outgoing' AS direction
                FROM sentitems s
                WHERE s.SequencePosition = 1
                UNION ALL
                SELECT
                    o.DestinationNumber AS number,
                    o.TextDecoded || COALESCE((SELECT GROUP_CONCAT(TextDecoded, '' ORDER BY SequencePosition)
                                               FROM outbox_multipart WHERE ID = o.ID), '') AS text,
                    datetime(o.InsertIntoDB, 'localtime') AS timestamp,
                    'outgoing' AS direction
                FROM outbox o
                WHERE NOT EXISTS (SELECT 1 FROM sentitems WHERE ID = o.ID)
"""


def fold(text):
    """Lowercase without diacritics, for search: "Štefan" -> "stefan"."""
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


@app.route("/api/conversations")
@login_required
def conversations():
    db = get_db()
    try:
        rows = db.execute(f"""
            SELECT number, text, timestamp, direction
            FROM ({ALL_MESSAGES_SQL})
            ORDER BY timestamp DESC, direction DESC
        """).fetchall()
    finally:
        db.close()

    names = get_contacts()["lookup"]
    convos = {}
    for row in rows:
        num = row["number"]
        if num not in convos:
            convos[num] = {
                "number": num,
                "name": names.get(normalize_phone(num), ""),
                "last_message": row["text"],
                "last_time": row["timestamp"],
                "direction": row["direction"],
            }

    # Count unread (inbox messages) per number
    db = get_db()
    try:
        unread_rows = db.execute("""
            SELECT SenderNumber, COUNT(*) as cnt
            FROM inbox
            WHERE Processed = 'false' AND TextDecoded != ''
            GROUP BY SenderNumber
        """).fetchall()
    except sqlite3.OperationalError:
        # Processed column may not exist in all gammu versions
        unread_rows = []
    finally:
        db.close()

    for row in unread_rows:
        num = row["SenderNumber"]
        if num in convos:
            convos[num]["unread_count"] = row["cnt"]

    result = sorted(convos.values(), key=lambda c: c["last_time"], reverse=True)
    return jsonify(result)


@app.route("/api/search")
@login_required
def search():
    """Messages whose text contains every word of q (case and diacritics
    ignored), newest first. At most 100."""
    words = fold(request.args.get("q", "")).split()
    if not words or sum(map(len, words)) < 2:
        return jsonify([])
    db = get_db()
    try:
        rows = db.execute(f"""
            SELECT number, text, timestamp, direction FROM ({ALL_MESSAGES_SQL})
            ORDER BY timestamp DESC, direction DESC
        """).fetchall()
    finally:
        db.close()
    names = get_contacts()["lookup"]
    hits = []
    for r in rows:
        text = fold(r["text"])
        if all(w in text for w in words):
            hits.append({**dict(r), "name": names.get(normalize_phone(r["number"]), "")})
            if len(hits) == 100:
                break
    return jsonify(hits)


@app.route("/api/inbox/<int:sms_id>")
@login_required
def inbox_sender(sms_id):
    """Sender of one inbox message: the Pushover link has only the ID."""
    db = get_db()
    try:
        row = db.execute("SELECT SenderNumber FROM inbox WHERE ID = ?", (sms_id,)).fetchone()
    finally:
        db.close()
    if not row:
        return jsonify({"error": "not found"}), 404
    return jsonify({"number": row["SenderNumber"]})


@app.route("/api/conversations/<path:number>")
@login_required
def conversation_messages(number):
    db = get_db()
    try:
        messages = db.execute("""
            SELECT text, timestamp, direction, unread
            FROM (
                SELECT
                    TextDecoded AS text,
                    ReceivingDateTime AS timestamp,
                    'incoming' AS direction,
                    CASE WHEN Processed = 'false' THEN 1 ELSE 0 END AS unread
                FROM inbox
                WHERE SenderNumber = ? AND TextDecoded != ''
                UNION ALL
                SELECT
                    (SELECT GROUP_CONCAT(TextDecoded, '' ORDER BY SequencePosition) FROM (
                        SELECT TextDecoded, SequencePosition FROM sentitems WHERE ID = s.ID
                        UNION ALL
                        SELECT TextDecoded, SequencePosition FROM outbox_multipart WHERE ID = s.ID
                    )) AS text,
                    datetime(s.InsertIntoDB, 'localtime') AS timestamp,
                    'outgoing' AS direction,
                    0 AS unread
                FROM sentitems s
                WHERE s.DestinationNumber = ? AND s.SequencePosition = 1
                UNION ALL
                SELECT
                    o.TextDecoded || COALESCE((SELECT GROUP_CONCAT(TextDecoded, '' ORDER BY SequencePosition)
                                               FROM outbox_multipart WHERE ID = o.ID), '') AS text,
                    datetime(o.InsertIntoDB, 'localtime') AS timestamp,
                    'outgoing' AS direction,
                    0 AS unread
                FROM outbox o
                WHERE o.DestinationNumber = ?
                  AND NOT EXISTS (SELECT 1 FROM sentitems WHERE ID = o.ID)
            )
            ORDER BY timestamp ASC, direction DESC
        """, (number, number, number)).fetchall()
    finally:
        db.close()

    return jsonify([dict(m) for m in messages])


@app.route("/api/conversations/<path:number>/read", methods=["POST"])
@login_required
def mark_read(number):
    db = get_db()
    try:
        db.execute("UPDATE inbox SET Processed = 'true' WHERE SenderNumber = ? AND Processed = 'false'", (number,))
        db.commit()
    finally:
        db.close()

    return jsonify({"ok": True})


@app.route("/api/send", methods=["POST"])
@login_required
def send():
    data = request.get_json()
    to = data.get("to", "").replace(" ", "").replace("-", "").replace("(", "").replace(")", "").strip()
    text = data.get("text", "").strip()

    if not to or not text:
        return jsonify({"error": "missing 'to' or 'text'"}), 400

    # Unicode SMS: 70 chars single-part, 67 chars per multipart segment (UDH overhead).
    # For multipart, generate UDH 050003<ref><total><seq> so the recipient reassembles.
    if len(text) <= 70:
        parts = [text]
        udhs = [None]
    else:
        parts = [text[i:i + 67] for i in range(0, len(text), 67)]
        ref = random.randint(0, 255)
        total = len(parts)
        udhs = [f"050003{ref:02X}{total:02X}{seq:02X}" for seq in range(1, total + 1)]

    db = get_db()
    try:
        cursor = db.execute("""
            INSERT INTO outbox
                (DestinationNumber, TextDecoded, Coding, UDH, CreatorID, MultiPart, Class)
            VALUES
                (?, ?, 'Unicode_No_Compression', ?, 'gammu-smsd-gui', ?, -1)
        """, (to, parts[0], udhs[0], 'true' if len(parts) > 1 else 'false'))
        msg_id = cursor.lastrowid
        for seq, (part, udh) in enumerate(zip(parts[1:], udhs[1:]), start=2):
            db.execute("""
                INSERT INTO outbox_multipart
                    (ID, SequencePosition, TextDecoded, Coding, UDH, Class)
                VALUES
                    (?, ?, ?, 'Unicode_No_Compression', ?, -1)
            """, (msg_id, seq, part, udh))
        db.commit()
    finally:
        db.close()

    return jsonify({"ok": True})


@app.route("/api/conversations/<path:number>", methods=["DELETE"])
@login_required
def delete_conversation(number):
    db = get_db()
    try:
        db.execute("DELETE FROM inbox WHERE SenderNumber = ?", (number,))
        db.execute("DELETE FROM sentitems WHERE DestinationNumber = ?", (number,))
        db.commit()
    finally:
        db.close()

    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=True)
