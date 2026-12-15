"""Spam rules for incoming SMS.

The web app and pushover-notify.sh use this one file, so both decide the same.
The rules are in spam-rules.json next to the gammu database:

  {"rules": [{"id": "a1b2c3", "from": "+421900123456", "text": ""},
             {"id": "d4e5f6", "from": "/^promo/", "text": "/bit\\.ly|tinyurl/"}],
   "allow": ["InfoSMS"]}

A rule has a sender condition ("from"), a text condition ("text"), or both.
With both, both must match. A condition is plain text or a /regex/:

  from, plain   the whole sender (numbers compare by their digits)
  text, plain   the message contains it
  /regex/       Python regex, searched in the sender or the text

Case and diacritics do not matter. A sender in "allow" is never spam. The web
app also never puts a contact into spam; the hook does the same with
contacts.tsv.

Environment:
  SPAM_RULES      optional, another path for spam-rules.json
  GAMMU_DB_PATH   spam-rules.json goes into its directory

Usage (for the hook):
  python3 spam.py check RULES_FILE SENDER TEXT    exit 0: spam, 1: not spam

No third-party packages.
"""
import json
import os
import re
import secrets
import sys
import unicodedata

MAX_LEN = 300


def strip_marks(text):
    """Without diacritics: "Štefan" -> "Stefan"."""
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def fold(text):
    """Lowercase without diacritics, for search: "Štefan" -> "stefan"."""
    return strip_marks(text).casefold()


def sender_key(sender):
    """One form for a sender. A number keeps only its digits and +, the same as
    normalize_phone() in contacts_sync.py. A name ("InfoSMS") is folded."""
    key = fold(sender).strip()
    if not any(c.isalpha() for c in key):
        key = re.sub(r"[^\d+]", "", key) or key
    return key


def rules_path():
    if os.environ.get("SPAM_RULES"):
        return os.environ["SPAM_RULES"]
    return os.path.join(os.path.dirname(os.path.abspath(os.environ["GAMMU_DB_PATH"])), "spam-rules.json")


def is_regex(value):
    return len(value) > 2 and value.startswith("/") and value.endswith("/")


def _matcher(value, field):
    """A function subject -> bool for one condition. Raises ValueError."""
    if len(value) > MAX_LEN:
        raise ValueError(f"The {field} condition is too long")
    if is_regex(value):
        try:
            # The subject has no diacritics, so the pattern must have none.
            pattern = re.compile(strip_marks(value[1:-1]), re.IGNORECASE | re.DOTALL)
        except re.error as e:
            raise ValueError(f"The {field} regex is not valid: {e}") from None
        return lambda subject: pattern.search(strip_marks(subject)) is not None
    if field == "from":
        key = sender_key(value)
        return lambda subject: sender_key(subject) == key
    needle = fold(value)
    return lambda subject: needle in fold(subject)


class Rule:
    def __init__(self, sender="", text="", rule_id=None):
        self.sender = (sender or "").strip()
        self.text = (text or "").strip()
        if not self.sender and not self.text:
            raise ValueError("Give a sender, a text, or both")
        self.id = rule_id or secrets.token_hex(4)
        self._from = _matcher(self.sender, "from") if self.sender else None
        self._text = _matcher(self.text, "text") if self.text else None

    def matches(self, sender, text):
        if self._from and not self._from(sender or ""):
            return False
        if self._text and not self._text(text or ""):
            return False
        return True

    def blocks_sender(self, sender):
        """True for a plain rule that blocks only this sender."""
        return bool(self.sender and not self.text and not is_regex(self.sender)
                    and sender_key(self.sender) == sender_key(sender))

    def as_dict(self):
        return {"id": self.id, "from": self.sender, "text": self.text}


class Rules:
    def __init__(self, data=None):
        data = data if isinstance(data, dict) else {}
        self.rules = []
        for r in data.get("rules") or []:
            try:
                self.rules.append(Rule(r.get("from"), r.get("text"), r.get("id")))
            except (ValueError, AttributeError) as e:
                print(f"Warning: spam rule ignored: {e}", file=sys.stderr)
        self.allow = [a for a in data.get("allow") or [] if isinstance(a, str) and a.strip()]
        self._allow_keys = {sender_key(a) for a in self.allow}
        self._memo = {}

    def allowed(self, sender):
        return sender_key(sender) in self._allow_keys

    def match(self, sender, text):
        """The first rule that makes this incoming message spam, or None."""
        if not self.rules:
            return None
        key = (sender, text)
        if key not in self._memo:
            hit = None
            if not self.allowed(sender):
                hit = next((r for r in self.rules if r.matches(sender, text)), None)
            self._memo[key] = hit
        return self._memo[key]

    def as_dict(self):
        return {"rules": [r.as_dict() for r in self.rules], "allow": self.allow}


def load(path):
    """The rules from the file. No file, or a broken one: no rules, so nothing
    is spam and no message hides."""
    try:
        with open(path, encoding="utf-8") as f:
            return Rules(json.load(f))
    except FileNotFoundError:
        return Rules()
    except (OSError, ValueError) as e:
        print(f"Warning: cannot load spam rules from {path}: {e}", file=sys.stderr)
        return Rules()


def save(path, rules, mode=None):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rules.as_dict(), f, ensure_ascii=False, indent=1)
        f.write("\n")
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


if __name__ == "__main__":
    if len(sys.argv) != 5 or sys.argv[1] != "check":
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if load(sys.argv[2]).match(sys.argv[3], sys.argv[4]) else 1)
