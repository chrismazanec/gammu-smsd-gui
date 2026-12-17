"""Web Push to the installed app: an empty "there is a new SMS" signal.

The push service (Google for Chrome) sees that a signal was sent, never a
number, a name, a text or an ID. push.json next to the database holds the VAPID
key, made on first use, and the subscriptions: {endpoint: last inbox ID
signalled}. A failed signal keeps its ID, so the next round sends it again.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

LOOK_SECONDS = 3
# After a fault of the push service or of the network.
PAUSE_SECONDS = 60

# The web requests and the loop both change push.json.
_lock = threading.Lock()


def path():
    return os.path.join(os.path.dirname(os.path.abspath(os.environ["GAMMU_DB_PATH"])), "push.json")


def _load():
    try:
        with open(path(), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"key": None, "subscriptions": {}}


def _save(data):
    tmp = path() + ".tmp"
    # Only the web app reads it: it holds the private key.
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path())


def public_key():
    """The key the browser subscribes with (base64url, uncompressed point)."""
    with _lock:
        data = _load()
        if not data["key"]:
            data["key"] = ec.generate_private_key(ec.SECP256R1()).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ).decode()
            _save(data)
    key = serialization.load_pem_private_key(data["key"].encode(), None)
    point = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return jwt.utils.base64url_encode(point).decode()


def subscribe(endpoint, newest):
    """`newest`: the newest inbox ID. A new subscription gets no signal for older SMS."""
    with _lock:
        data = _load()
        if endpoint not in data["subscriptions"]:
            data["subscriptions"][endpoint] = newest
            _save(data)


def unsubscribe(endpoint):
    with _lock:
        data = _load()
        if data["subscriptions"].pop(endpoint, None) is not None:
            _save(data)


def send(endpoint, key):
    """Send one empty push. False: the subscription does not exist any more."""
    url = urlsplit(endpoint)
    token = jwt.encode({
        "aud": f"{url.scheme}://{url.netloc}",
        "exp": int(time.time()) + 3600,
        "sub": "mailto:sms@example.com",  # push services want a contact; give no real one
    }, key, algorithm="ES256")
    public = public_key()
    req = urllib.request.Request(endpoint, data=b"", method="POST", headers={
        "Authorization": f"vapid t={token}, k={public}",
        "TTL": "86400",
        "Urgency": "high",  # wake a sleeping phone
        "Topic": "sms",     # only the last signal waits for an offline phone
    })
    try:
        with urllib.request.urlopen(req, timeout=15):
            return True
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return False
        raise


def once(new_sms):
    """Signal each subscription that has a new SMS. `new_sms(after)` returns the
    newest inbox ID after `after` that deserves a signal, or None. Returns False
    when a signal failed."""
    with _lock:
        data = _load()
    ok = True
    for endpoint, last in data["subscriptions"].items():
        newest = new_sms(last)
        if newest is None:
            continue
        try:
            alive = send(endpoint, data["key"])
        except (OSError, ValueError) as e:
            # No endpoint in the log: who knows it can address the phone.
            print(f"Web Push: not sent: {type(e).__name__} {getattr(e, 'code', '')}", flush=True)
            ok = False
            continue
        with _lock:
            fresh = _load()
            if endpoint not in fresh["subscriptions"]:
                continue  # unsubscribed meanwhile
            if alive:
                fresh["subscriptions"][endpoint] = newest
            else:
                del fresh["subscriptions"][endpoint]
            _save(fresh)
    return ok


def run(new_sms):
    while True:
        try:
            ok = once(new_sms)
        except Exception as e:  # the loop must outlive a locked database or a broken file
            print(f"Web Push: {type(e).__name__}: {e}", flush=True)
            ok = False
        time.sleep(LOOK_SECONDS if ok else PAUSE_SECONDS)


def start(new_sms):
    # shortcut: one loop per process, so more gunicorn workers send duplicates; move it out of the web app then
    threading.Thread(target=run, args=(new_sms,), daemon=True).start()
