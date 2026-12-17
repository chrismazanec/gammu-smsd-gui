"""Web Push to the installed app: one encrypted push for each new SMS.

Only the browser that subscribed can decrypt the push (RFC 8291). The push
service (Google for Chrome) sees when one was sent and its size. push.json next
to the database holds the VAPID key, made on first use, and the subscriptions:
{endpoint: {last, p256dh, auth}}, where last is the last inbox ID sent. A failed
push does not move it, so the next round sends it again.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from jwt.utils import base64url_decode, base64url_encode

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
            data = json.load(f)
    except FileNotFoundError:
        return {"key": None, "subscriptions": {}}
    # The first version stored only the last ID. Such a subscription gets an
    # empty push until the app opens and sends its keys.
    data["subscriptions"] = {e: {"last": s} if isinstance(s, int) else s
                             for e, s in data["subscriptions"].items()}
    return data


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
    return base64url_encode(_point(key)).decode()


def _point(private):
    return private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def encrypt(text, p256dh, auth):
    """Encrypt for one browser: RFC 8291, one aes128gcm record (RFC 8188)."""
    def hkdf(salt, info, length, secret):
        return HKDF(hashes.SHA256(), length, salt, info).derive(secret)

    browser = base64url_decode(p256dh)
    own = ec.generate_private_key(ec.SECP256R1())
    point = _point(own)
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), browser))
    secret = hkdf(base64url_decode(auth), b"WebPush: info\0" + browser + point, 32, shared)
    salt = os.urandom(16)
    key = hkdf(salt, b"Content-Encoding: aes128gcm\0", 16, secret)
    nonce = hkdf(salt, b"Content-Encoding: nonce\0", 12, secret)
    header = salt + (4096).to_bytes(4, "big") + bytes([len(point)]) + point
    return header + AESGCM(key).encrypt(nonce, text.encode() + b"\x02", None)


def subscribe(endpoint, p256dh, auth, newest):
    """`newest`: the newest inbox ID. A new subscription gets no push for older
    SMS; a known one keeps its place. Raises ValueError for bad keys."""
    encrypt("", p256dh, auth)
    with _lock:
        data = _load()
        last = data["subscriptions"].get(endpoint, {"last": newest})["last"]
        new = {"last": last, "p256dh": p256dh, "auth": auth}
        if data["subscriptions"].get(endpoint) != new:
            data["subscriptions"][endpoint] = new
            _save(data)


def unsubscribe(endpoint):
    with _lock:
        data = _load()
        if data["subscriptions"].pop(endpoint, None) is not None:
            _save(data)


def send(endpoint, key, body):
    """Send one push. False: the subscription does not exist any more."""
    url = urlsplit(endpoint)
    token = jwt.encode({
        "aud": f"{url.scheme}://{url.netloc}",
        "exp": int(time.time()) + 3600,
        "sub": "mailto:sms@example.com",  # push services want a contact; give no real one
    }, key, algorithm="ES256")
    public = public_key()
    headers = {
        "Authorization": f"vapid t={token}, k={public}",
        "TTL": "86400",
        "Urgency": "high",  # wake a sleeping phone
    }
    if body:
        headers["Content-Encoding"] = "aes128gcm"
    req = urllib.request.Request(endpoint, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15):
            return True
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return False
        raise


def _sent(endpoint, last):
    """Store the last ID sent, or with None remove the dead subscription."""
    with _lock:
        data = _load()
        if endpoint not in data["subscriptions"]:
            return  # unsubscribed meanwhile
        if last is None:
            del data["subscriptions"][endpoint]
        else:
            data["subscriptions"][endpoint]["last"] = last
        _save(data)


def once(new_sms):
    """Send every subscription its new SMS. `new_sms(after)` returns them after
    the inbox ID `after`, oldest first, as dicts with "id" for sw.js. Returns
    False when a push failed."""
    with _lock:
        data = _load()
    ok = True
    for endpoint, sub in data["subscriptions"].items():
        for sms in new_sms(sub["last"]):
            body = b""
            if "p256dh" in sub:
                body = encrypt(json.dumps(sms, ensure_ascii=False), sub["p256dh"], sub["auth"])
            try:
                alive = send(endpoint, data["key"], body)
            except (OSError, ValueError) as e:
                # No endpoint in the log: who knows it can address the phone.
                print(f"Web Push: not sent: {type(e).__name__} {getattr(e, 'code', '')}", flush=True)
                ok = False
                break
            _sent(endpoint, sms["id"] if alive else None)
            if not alive:
                break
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
