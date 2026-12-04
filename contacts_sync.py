"""Google Contacts sync through the People API.

Downloads your contacts into contacts.json next to the gammu database. The web
app reads that file instead of CONTACTS_CSV when it exists, and reloads it when
it changes.

Environment:
  GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET  OAuth client (type "Desktop app")
  GOOGLE_REFRESH_TOKEN                    from "python contacts_sync.py auth"
  GAMMU_DB_PATH                           contacts.json goes into its directory
  CONTACTS_JSON                           optional, another path for contacts.json

Usage:
  python contacts_sync.py         sync once (for a timer), prints the count
  python contacts_sync.py auth    one-time Google login; prints the refresh token
                                  on stdout, so pipe it into your secret store

Only the scope contacts.readonly is used. No third-party packages.
"""
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CONNECTIONS_URL = "https://people.googleapis.com/v1/people/me/connections"


class SyncError(Exception):
    pass


def normalize_phone(number):
    """Strip everything except digits and leading +."""
    return re.sub(r"[^\d+]", "", number or "")


def sort_key(name):
    """Sort "Štefan" with "Stefan", not after "Z"."""
    folded = unicodedata.normalize("NFD", name).encode("ascii", "ignore").decode()
    return (folded.casefold(), name)


def configured():
    return all(os.environ.get(k) for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"))


def json_path():
    if os.environ.get("CONTACTS_JSON"):
        return os.environ["CONTACTS_JSON"]
    return os.path.join(os.path.dirname(os.path.abspath(os.environ["GAMMU_DB_PATH"])), "contacts.json")


def _post(url, data):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode())
    return _open(req)


def _open(req):
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        # Google's error text names the problem (invalid_grant, API disabled, ...),
        # never the token.
        try:
            body = json.load(e)
            err = body.get("error")
            detail = body.get("error_description") or (err.get("message") if isinstance(err, dict) else err)
        except ValueError:
            detail = ""
        raise SyncError(f"Google returned HTTP {e.code}: {detail}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise SyncError(f"Cannot reach Google: {e}") from None


def access_token():
    tok = _post(TOKEN_URL, {
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": os.environ["GOOGLE_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    })
    return tok["access_token"]


def fetch_people(token):
    people, page = [], None
    while True:
        query = {"personFields": "names,phoneNumbers,organizations", "pageSize": 1000}
        if page:
            query["pageToken"] = page
        req = urllib.request.Request(f"{CONNECTIONS_URL}?{urllib.parse.urlencode(query)}",
                                     headers={"Authorization": f"Bearer {token}"})
        data = _open(req)
        people += data.get("connections", [])
        page = data.get("nextPageToken")
        if not page:
            return people


def to_entries(people):
    """One {name, number, label, aliases} per phone number, sorted by name.

    number is Google's E.164 form when Google could parse the number, so
    "0905 123 456" becomes "+421905123456" and matches gammu's sender numbers.
    aliases holds the number as typed, when it differs.
    """
    entries = []
    for p in people:
        names = p.get("names") or []
        name = names[0].get("displayName", "").strip() if names else ""
        if not name:
            orgs = p.get("organizations") or []
            name = orgs[0].get("name", "").strip() if orgs else ""
        if not name:
            continue
        seen = set()
        for ph in p.get("phoneNumbers") or []:
            typed = normalize_phone(ph.get("value"))
            number = normalize_phone(ph.get("canonicalForm")) or typed
            if not number or number in seen:
                continue
            seen.add(number)
            entries.append({
                "name": name,
                "number": number,
                "label": ph.get("formattedType") or ph.get("type") or "",
                "aliases": [typed] if typed and typed != number else [],
            })
    entries.sort(key=lambda e: (sort_key(e["name"]), e["number"]))
    return entries


def sync():
    """Download the contacts and replace contacts.json. Returns the number of entries."""
    if not configured():
        raise SyncError("Google sync is not configured (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN)")
    entries = to_entries(fetch_people(access_token()))
    path = json_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"synced": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "contacts": entries}, f, ensure_ascii=False)
    db = os.environ.get("GAMMU_DB_PATH")
    if db and os.path.exists(db):
        os.chmod(tmp, os.stat(db).st_mode & 0o666)
    os.replace(tmp, path)
    return len(entries)


def auth():
    """Log in once in the browser and print the refresh token on stdout."""
    import base64
    import hashlib
    import http.server
    import secrets
    import webbrowser

    cid, csec = os.environ["GOOGLE_CLIENT_ID"], os.environ["GOOGLE_CLIENT_SECRET"]
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                result.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this window.")

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
    })
    print(f"Log in to Google in the browser. If it does not open, go to:\n{url}", file=sys.stderr)
    webbrowser.open(url)
    while "code" not in result and "error" not in result:
        srv.handle_request()
    if "error" in result:
        raise SyncError(f"Google returned: {result['error']}")
    tok = _post(TOKEN_URL, {
        "code": result["code"], "client_id": cid, "client_secret": csec, "redirect_uri": redirect,
        "grant_type": "authorization_code", "code_verifier": verifier,
    })
    if "refresh_token" not in tok:
        raise SyncError("Google sent no refresh token")
    sys.stdout.write(tok["refresh_token"])


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["auth"]:
            auth()
        elif not sys.argv[1:]:
            print(f"Synced {sync()} phone numbers to {json_path()}")
        else:
            sys.exit(__doc__)
    except SyncError as e:
        sys.exit(f"contacts_sync: {e}")
