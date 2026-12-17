"""Self-check of push.py against a local fake push service: python test_push.py"""
import http.server
import os
import tempfile
import threading

import jwt

tmp = tempfile.TemporaryDirectory()
os.environ["GAMMU_DB_PATH"] = os.path.join(tmp.name, "smsd.db")
import push  # noqa: E402

status, seen = 201, []


class Service(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        seen.append((self.headers, self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(status)
        self.end_headers()

    def log_message(self, *args):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Service)
threading.Thread(target=server.serve_forever, daemon=True).start()
origin = f"http://127.0.0.1:{server.server_port}"
endpoint = origin + "/phone"
inbox = [1, 2]


def new_sms(after):
    return [{"id": i, "text": f"Výhra {i}"} for i in inbox if i > after]


key = push.public_key()
assert key == push.public_key() and len(key) == 87
assert os.stat(push.path()).st_mode & 0o777 == 0o600

browser = push.ec.generate_private_key(push.ec.SECP256R1())
point = push._point(browser)
auth = os.urandom(16)
b64 = lambda b: push.base64url_encode(b).decode()  # noqa: E731
for bad in ("None", b64(b"x" * 65)):
    try:
        push.subscribe(endpoint, bad, b64(auth), 2)
        raise SystemExit("bad key accepted")
    except ValueError:
        pass


def decrypt(body):
    def hkdf(salt, info, length, secret):
        return push.HKDF(push.hashes.SHA256(), length, salt, info).derive(secret)
    salt, server_point = body[:16], body[21:86]
    shared = browser.exchange(push.ec.ECDH(), push.ec.EllipticCurvePublicKey.from_encoded_point(
        push.ec.SECP256R1(), server_point))
    secret = hkdf(auth, b"WebPush: info\0" + point + server_point, 32, shared)
    plain = push.AESGCM(hkdf(salt, b"Content-Encoding: aes128gcm\0", 16, secret)).decrypt(
        hkdf(salt, b"Content-Encoding: nonce\0", 12, secret), body[86:], None)
    assert plain[-1] == 2
    return push.json.loads(plain[:-1])


# A subscription of the first version: only the last ID, so an empty push.
push._save({**push._load(), "subscriptions": {endpoint: 1}})
assert push.once(new_sms) and seen.pop()[1] == b""

push.subscribe(endpoint, b64(point), b64(auth), 99)  # the app sends the keys; the place stays
assert push.once(new_sms) and not seen  # nothing for old SMS

inbox += [3, 4]
status = 500
assert not push.once(new_sms) and len(seen) == 1
status = 201
assert push.once(new_sms) and len(seen) == 3  # both, after the fault
assert push.once(new_sms) and len(seen) == 3  # and only once
assert [decrypt(b)["id"] for _, b in seen[1:]] == [3, 4] and decrypt(seen[-1][1])["text"] == "Výhra 4"

headers, body = seen[-1]
assert headers["Content-Encoding"] == "aes128gcm" and headers["Urgency"] == "high"
token = headers["Authorization"].split("t=")[1].split(",")[0]
public = push.serialization.load_pem_private_key(push._load()["key"].encode(), None).public_key()
assert jwt.decode(token, public, algorithms=["ES256"], audience=origin)

inbox.append(5)
status = 410
assert push.once(new_sms) and not push._load()["subscriptions"]  # gone: removed
print("ok")
