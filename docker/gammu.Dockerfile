# gammu-smsd with the Pushover hook. Build context: repo root.
#   docker build -f docker/gammu.Dockerfile .
# Mount the config at /etc/gammu-smsdrc and the database directory at /var/lib/gammu.
FROM debian:trixie-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends gammu-smsd libdbd-sqlite3 sqlite3 curl ca-certificates tzdata \
 && rm -rf /var/lib/apt/lists/*

COPY pushover-notify.sh /usr/local/bin/pushover-notify.sh

# Foreground, logs to stderr when the config says "logfile = stderr".
CMD ["gammu-smsd", "--config", "/etc/gammu-smsdrc"]
