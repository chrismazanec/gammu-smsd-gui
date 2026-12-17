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
    return max((i for i in inbox if i > after), default=None)


key = push.public_key()
assert key == push.public_key() and len(key) == 87
assert os.stat(push.path()).st_mode & 0o777 == 0o600

push.subscribe(endpoint, 2)
assert push.once(new_sms) and not seen  # nothing for old SMS

inbox.append(3)
status = 500
assert not push.once(new_sms) and len(seen) == 1
status = 201
assert push.once(new_sms) and len(seen) == 2  # sent again after the fault
assert push.once(new_sms) and len(seen) == 2  # and only once

headers, body = seen[-1]
assert body == b"" and headers["Urgency"] == "high"
token = headers["Authorization"].split("t=")[1].split(",")[0]
public = push.serialization.load_pem_private_key(push._load()["key"].encode(), None).public_key()
assert jwt.decode(token, public, algorithms=["ES256"], audience=origin)

inbox.append(4)
status = 410
assert push.once(new_sms) and not push._load()["subscriptions"]  # gone: removed
print("ok")
