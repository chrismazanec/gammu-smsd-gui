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
COPY app.py contacts_sync.py ./
COPY static static
COPY templates templates

ENV PYTHONUNBUFFERED=1
EXPOSE 5001
CMD ["gunicorn", "-b", "0.0.0.0:5001", "--access-logfile", "-", "app:app"]
