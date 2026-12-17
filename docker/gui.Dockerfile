# Web UI. Build context: repo root.
#   docker build -f docker/gui.Dockerfile .
FROM python:3.13-slim

# tzdata: the app converts gammu's UTC InsertIntoDB with SQLite 'localtime', which needs
# the zone files. Set TZ at runtime.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py contacts_sync.py push.py spam.py ./
COPY static static
COPY templates templates

ENV PYTHONUNBUFFERED=1
EXPOSE 5001
# No control socket: the app does not use it, and gunicorn 27 would try to
# make it in $HOME (/), which this user cannot write.
CMD ["gunicorn", "-b", "0.0.0.0:5001", "--access-logfile", "-", "--no-control-socket", "app:app"]
