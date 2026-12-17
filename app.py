import csv
import json
import os
import random
import re
import secrets
import sqlite3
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
import push
import spam
from contacts_sync import normalize_phone
from spam import fold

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

    gammu-smsd runs the hook, possibly in another container, so it gets a
    ready lookup table. Same mode as the database file.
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


_spam = {"key": "not loaded", "rules": spam.Rules()}


def get_spam_rules():
    """Current spam rules. Reloads when spam-rules.json changes."""
    try:
        key = os.stat(spam.rules_path()).st_mtime_ns
    except OSError:
        key = None
    if key != _spam["key"]:
        _spam.update(key=key, rules=spam.load(spam.rules_path()))
    return _spam["rules"]


def save_spam_rules(rules):
    """Same mode as the database file: the gammu-smsd hook reads the rules."""
    mode = os.stat(GAMMU_DB_PATH).st_mode & 0o666 if os.path.exists(GAMMU_DB_PATH) else None
    spam.save(spam.rules_path(), rules, mode)
    _spam["key"] = "saved"  # the next request loads the file again


def spam_checker():
    """A function (number, text) -> bool: is this incoming message spam?
    A contact is never spam."""
    rules = get_spam_rules()
    if not rules.rules:
        return lambda number, text: False
    names = get_contacts()["lookup"]

    def check(number, text):
        if names.get(normalize_phone(number)):
            return False
        return rules.match(number, text) is not None
    return check


def spam_view():
    """True when the request is for the Spam folder (?spam=1)."""
    return request.args.get("spam") == "1"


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


@app.route("/api/conversations")
@login_required
def conversations():
    """The conversations of the Messages list, or with ?spam=1 of the Spam
    folder. A message is in exactly one of the two: an incoming message that a
    spam rule matches is in Spam, every other message is in Messages."""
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
    is_spam = spam_checker()
    want_spam = spam_view()
    convos = {}
    spam_numbers = set()
    for row in rows:
        num = row["number"]
        row_spam = row["direction"] == "incoming" and is_spam(num, row["text"])
        if row_spam:
            spam_numbers.add(num)
        if row_spam != want_spam:
            continue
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
            SELECT SenderNumber, TextDecoded
            FROM inbox
            WHERE Processed = 'false' AND TextDecoded != ''
        """).fetchall()
    except sqlite3.OperationalError:
        # Processed column may not exist in all gammu versions
        unread_rows = []
    finally:
        db.close()

    spam_unread = 0
    for row in unread_rows:
        num = row["SenderNumber"]
        row_spam = is_spam(num, row["TextDecoded"])
        spam_unread += row_spam
        if row_spam == want_spam and num in convos:
            convos[num]["unread_count"] = convos[num].get("unread_count", 0) + 1

    result = sorted(convos.values(), key=lambda c: c["last_time"], reverse=True)
    return jsonify({
        "conversations": result,
        "spam": {"conversations": len(spam_numbers), "unread": spam_unread},
    })


@app.route("/api/search")
@login_required
def search():
    """Messages whose text contains every word of q (case and diacritics
    ignored), newest first. At most 100. With ?spam=1 it searches the Spam
    folder, else the Messages list."""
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
    is_spam = spam_checker()
    want_spam = spam_view()
    hits = []
    for r in rows:
        if (r["direction"] == "incoming" and is_spam(r["number"], r["text"])) != want_spam:
            continue
        text = fold(r["text"])
        if all(w in text for w in words):
            hits.append({**dict(r), "name": names.get(normalize_phone(r["number"]), "")})
            if len(hits) == 100:
                break
    return jsonify(hits)


@app.route("/api/inbox/<int:sms_id>")
@login_required
def inbox_sender(sms_id):
    """One inbox message: the link of a notification has only the ID."""
    db = get_db()
    try:
        row = db.execute("SELECT SenderNumber, ReceivingDateTime, TextDecoded FROM inbox WHERE ID = ?", (sms_id,)).fetchone()
    finally:
        db.close()
    if not row:
        return jsonify({"error": "not found"}), 404
    return jsonify({"number": row["SenderNumber"], "timestamp": row["ReceivingDateTime"],
                    "text": row["TextDecoded"]})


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

    is_spam = spam_checker()
    want_spam = spam_view()
    return jsonify([
        dict(m) for m in messages
        if (m["direction"] == "incoming" and is_spam(number, m["text"])) == want_spam
    ])


def view_ids(number, rows):
    """The inbox IDs of this request's view: with ?spam=1 the spam messages of
    the number, else its other messages. Empty continuation parts go with both."""
    is_spam = spam_checker()
    want_spam = spam_view()
    return [(r["ID"],) for r in rows
            if not r["TextDecoded"] or is_spam(number, r["TextDecoded"]) == want_spam]


@app.route("/api/conversations/<path:number>/read", methods=["POST"])
@login_required
def mark_read(number):
    db = get_db()
    try:
        rows = db.execute(
            "SELECT ID, TextDecoded FROM inbox WHERE SenderNumber = ? AND Processed = 'false'", (number,)
        ).fetchall()
        db.executemany("UPDATE inbox SET Processed = 'true' WHERE ID = ?", view_ids(number, rows))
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
        rows = db.execute("SELECT ID, TextDecoded FROM inbox WHERE SenderNumber = ?", (number,)).fetchall()
        db.executemany("DELETE FROM inbox WHERE ID = ?", view_ids(number, rows))
        if not spam_view():
            db.execute("DELETE FROM sentitems WHERE DestinationNumber = ?", (number,))
        db.commit()
    finally:
        db.close()

    return jsonify({"ok": True})


# --- Spam rules ---

def incoming_messages():
    db = get_db()
    try:
        return db.execute("""
            SELECT SenderNumber AS number, TextDecoded AS text FROM inbox
            WHERE TextDecoded != '' ORDER BY ReceivingDateTime DESC
        """).fetchall()
    finally:
        db.close()


def rule_hits(rule, rules, messages):
    """The stored incoming messages that this rule moves to Spam. Contacts
    and allowed senders stay out."""
    names = get_contacts()["lookup"]
    return [m for m in messages
            if rule.matches(m["number"], m["text"])
            and not names.get(normalize_phone(m["number"]))
            and not rules.allowed(m["number"])]


def spam_rules_json():
    rules = get_spam_rules()
    messages = incoming_messages()
    return jsonify({
        "rules": [{**r.as_dict(), "matches": len(rule_hits(r, rules, messages))} for r in rules.rules],
        "allow": rules.allow,
    })


@app.route("/api/spam/rules", methods=["GET", "POST"])
@login_required
def spam_rules():
    """GET: the rules, each with the count of stored messages it matches.
    POST {from, text}: add a rule. With "preview": true nothing is saved; the
    answer says what the rule would match."""
    if request.method == "GET":
        return spam_rules_json()
    data = request.get_json(silent=True) or {}
    try:
        rule = spam.Rule(str(data.get("from") or ""), str(data.get("text") or ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    rules = get_spam_rules()
    if data.get("preview"):
        hits = rule_hits(rule, rules, incoming_messages())
        return jsonify({"matches": len(hits), "samples": [dict(m) for m in hits[:3]]})
    if not any(r.sender == rule.sender and r.text == rule.text for r in rules.rules):
        rules.rules.append(rule)
    if rule.blocks_sender(rule.sender):
        # "Block" after "Not spam": the sender must not stay allowed.
        rules.allow = [a for a in rules.allow if spam.sender_key(a) != spam.sender_key(rule.sender)]
    try:
        save_spam_rules(rules)
    except OSError as e:
        return jsonify({"error": f"Cannot save the rules: {e}"}), 500
    return spam_rules_json()


@app.route("/api/spam/rules/<rule_id>", methods=["DELETE"])
@login_required
def delete_spam_rule(rule_id):
    rules = get_spam_rules()
    rules.rules = [r for r in rules.rules if r.id != rule_id]
    try:
        save_spam_rules(rules)
    except OSError as e:
        return jsonify({"error": f"Cannot save the rules: {e}"}), 500
    return spam_rules_json()


@app.route("/api/spam/allow", methods=["POST", "DELETE"])
@login_required
def spam_allow():
    """POST {sender}: "Not spam". Removes the rule that blocks only this
    sender. When another rule still matches the sender's messages, the sender
    goes to the allow list. DELETE {sender}: take the sender off that list."""
    sender = str((request.get_json(silent=True) or {}).get("sender") or "").strip()
    if not sender:
        return jsonify({"error": "missing 'sender'"}), 400
    rules = get_spam_rules()
    key = spam.sender_key(sender)
    rules.allow = [a for a in rules.allow if spam.sender_key(a) != key]
    if request.method == "POST":
        rules.rules = [r for r in rules.rules if not r.blocks_sender(sender)]
        texts = [m["text"] for m in incoming_messages() if m["number"] == sender]
        if any(r.matches(sender, t) for r in rules.rules for t in texts):
            rules.allow.append(sender)
    try:
        save_spam_rules(rules)
    except OSError as e:
        return jsonify({"error": f"Cannot save the rules: {e}"}), 500
    return spam_rules_json()


# --- Web Push ---

def new_sms(after):
    """The SMS after the inbox ID `after`, without spam, oldest first, for sw.js."""
    db = get_db()
    try:
        rows = db.execute("""
            SELECT ID, SenderNumber, TextDecoded FROM inbox
            WHERE ID > ? AND TextDecoded != '' ORDER BY ID
        """, (after,)).fetchall()
    finally:
        db.close()
    is_spam = spam_checker()
    names = get_contacts()["lookup"]
    # A push holds at most 4 KB, so cut long values.
    return [{
        "id": r["ID"],
        "number": r["SenderNumber"],
        "title": (names.get(normalize_phone(r["SenderNumber"])) or r["SenderNumber"])[:80],
        "text": r["TextDecoded"][:800],
    } for r in rows if not is_spam(r["SenderNumber"], r["TextDecoded"])]


@app.route("/api/push", methods=["GET", "POST", "DELETE"])
@login_required
def push_subscription():
    """GET: the public key. POST {endpoint, p256dh, auth}: add this
    browser. DELETE {endpoint}: remove it."""
    if request.method == "GET":
        return jsonify({"key": push.public_key()})
    data = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint")
    if not isinstance(endpoint, str) or not endpoint.startswith("https://"):
        return jsonify({"error": "missing 'endpoint'"}), 400
    if request.method == "DELETE":
        push.unsubscribe(endpoint)
    else:
        db = get_db()
        try:
            newest = db.execute("SELECT COALESCE(MAX(ID), 0) FROM inbox").fetchone()[0]
        finally:
            db.close()
        try:
            push.subscribe(endpoint, str(data.get("p256dh")), str(data.get("auth")), newest)
        except ValueError:
            return jsonify({"error": "bad keys"}), 400
    return jsonify({"ok": True})


# With "python app.py" the Flask reloader runs this file in two processes: only
# the one that serves starts the loop.
if __name__ != "__main__" or os.environ.get("WERKZEUG_RUN_MAIN"):
    push.start(new_sms)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=True)
