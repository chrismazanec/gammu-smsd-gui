#!/bin/bash
# Called by gammu-smsd via RunOnReceive
# Sends incoming SMS notification to Pushover
#
# Config from the environment (Docker: env_file), or from .env next to this script:
#   PUSHOVER_USER   - your Pushover user key
#   PUSHOVER_TOKEN  - your Pushover app token
#   GAMMU_GUI_URL   - URL to the web UI
#   CONTACTS_TSV    - sender names, written by the web app (default /var/lib/gammu/contacts.tsv)
#   SPAM_RULES      - spam rules, written by the web app (default /var/lib/gammu/spam-rules.json)
#   PUSHOVER_SHOW_SENDER - 1: put the sender (name or number) into the title, not the text.
#   PUSHOVER_SHOW_TEXT - 1: put the sender and the text into the notification.
#                     Default: Pushover gets only "New SMS" and a link with the inbox ID.
#
# gammu-smsd provides:
#   SMS_1_NUMBER - sender phone number
#   SMS_1_TEXT   - message text
#   $1           - inbox ID of the received message (SQL backends)

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$SCRIPT_DIR/.env" ]; then
    source "$SCRIPT_DIR/.env"
fi

if [ -z "$PUSHOVER_USER" ] || [ -z "$PUSHOVER_TOKEN" ]; then
    echo "PUSHOVER_USER and PUSHOVER_TOKEN must be set in .env" >&2
    exit 1
fi

FROM="${SMS_1_NUMBER:-unknown}"

# Sender name from contacts.tsv, which the web app writes next to the database
# (number<TAB>name, numbers with only digits and +).
CONTACTS_TSV="${CONTACTS_TSV:-/var/lib/gammu/contacts.tsv}"
TITLE_FROM="$FROM"
NUMBER="$(printf '%s' "$FROM" | tr -cd '0-9+')"
if [ -n "$NUMBER" ] && [ -r "$CONTACTS_TSV" ]; then
    NAME="$(awk -F '\t' -v n="$NUMBER" '$1 == n { print $2; exit }' "$CONTACTS_TSV")"
    if [ -n "$NAME" ]; then
        TITLE_FROM="$NAME ($FROM)"
    fi
fi
# Prefer gammu's reassembled concatenated text, fall back to raw part text
TEXT="${DECODED_1_TEXT:-${SMS_1_TEXT:-}}"

# Skip empty continuation parts of multipart SMS (gammu calls this script once per part;
# only the first carries the reassembled text, the rest arrive with empty body)
if [ -z "$TEXT" ]; then
    exit 0
fi

# No notification for spam. spam.py next to this script decides with the rules
# of the web app; a contact is never spam. Without python3, without spam.py or
# without rules, nothing is spam and the notification goes out.
SPAM_RULES="${SPAM_RULES:-/var/lib/gammu/spam-rules.json}"
if [ -z "$NAME" ] && [ -r "$SPAM_RULES" ] \
    && python3 "$SCRIPT_DIR/spam.py" check "$SPAM_RULES" "$FROM" "$TEXT" 2>/dev/null; then
    exit 0
fi

if [ "$PUSHOVER_SHOW_TEXT" = "1" ]; then
    TITLE="SMS from $TITLE_FROM"
    MESSAGE="$TEXT"
    URL="${GAMMU_GUI_URL}/#$FROM"
else
    # Private: Pushover sees no text (and no sender unless PUSHOVER_SHOW_SENDER=1).
    # The link has only the inbox ID; the app looks up the conversation after login.
    TITLE="SMS"
    if [ "$PUSHOVER_SHOW_SENDER" = "1" ]; then
        TITLE="SMS from $TITLE_FROM"
    fi
    MESSAGE="New SMS"
    URL="${GAMMU_GUI_URL}/"
    if [[ "$1" =~ ^[0-9]+$ ]]; then
        URL="${GAMMU_GUI_URL}/#sms-$1"
    fi
fi

curl -s \
    --form-string "token=$PUSHOVER_TOKEN" \
    --form-string "user=$PUSHOVER_USER" \
    --form-string "title=$TITLE" \
    --form-string "message=$MESSAGE" \
    --form-string "url=$URL" \
    --form-string "url_title=Open conversation" \
    https://api.pushover.net/1/messages.json > /dev/null
