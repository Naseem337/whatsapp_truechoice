# The bot plus the staff website, as one always-on container (Railway). Local dev doesn't need this.
# Railway sets PORT; the database lives on a volume mounted at /data.

# 1) Build the staff website (Next.js in web/) into plain files.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
# Same address as the bot, so the site calls /api/v1 on its own host.
ENV NEXT_PUBLIC_API_URL="" NEXT_TELEMETRY_DISABLED=1
RUN npm run build

# 2) The bot server, which also serves the website built above at "/".
FROM python:3.12-slim

# ffmpeg for voice notes and photos; pg_dump 18 (matches Railway's Postgres 18) for the nightly
# database backup. Debian's own client is older, so it comes from PostgreSQL's official apt repository.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y --no-install-recommends postgresql-client-18 \
    && pg_dump --version \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY pyproject.toml ./
COPY app ./app
# Install the dependencies only; the code runs from /srv so clients/ is found next to app/.
RUN pip install --no-cache-dir . && pip uninstall -y dealer-whatsapp-agent
COPY clients ./clients
COPY --from=web /web/out ./web/out

# DATA_DIR is the Railway volume, so the SQLite file, its daily backups and the Postgres
# backups survive a redeploy (anything else in the container is wiped on every deploy).
ENV PYTHONUNBUFFERED=1 \
    APP_ENV=railway \
    DATA_DIR=/data \
    ALERTS_EVERY_MINUTES=60
RUN mkdir -p /data

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
