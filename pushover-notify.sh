#!/bin/bash
# Called by gammu-smsd via RunOnReceive
# Sends incoming SMS notification to Pushover
#
# Config from the environment (Docker: env_file), or from .env next to this script:
#   PUSHOVER_USER   - your Pushover user key
#   PUSHOVER_TOKEN  - your Pushover app token
#   GAMMU_GUI_URL   - URL to the web UI
#
# gammu-smsd provides:
#   SMS_1_NUMBER - sender phone number
#   SMS_1_TEXT   - message text

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$SCRIPT_DIR/.env" ]; then
    source "$SCRIPT_DIR/.env"
fi

if [ -z "$PUSHOVER_USER" ] || [ -z "$PUSHOVER_TOKEN" ]; then
    echo "PUSHOVER_USER and PUSHOVER_TOKEN must be set in .env" >&2
    exit 1
fi

FROM="${SMS_1_NUMBER:-unknown}"
# Prefer gammu's reassembled concatenated text, fall back to raw part text
TEXT="${DECODED_1_TEXT:-${SMS_1_TEXT:-}}"

# Skip empty continuation parts of multipart SMS (gammu calls this script once per part;
# only the first carries the reassembled text, the rest arrive with empty body)
if [ -z "$TEXT" ]; then
    exit 0
fi

curl -s \
    --form-string "token=$PUSHOVER_TOKEN" \
    --form-string "user=$PUSHOVER_USER" \
    --form-string "title=SMS from $FROM" \
    --form-string "message=$TEXT" \
    --form-string "url=${GAMMU_GUI_URL}/#$FROM" \
    --form-string "url_title=Open conversation" \
    https://api.pushover.net/1/messages.json > /dev/null
