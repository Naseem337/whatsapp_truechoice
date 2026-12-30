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

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY pyproject.toml ./
COPY app ./app
# Install the dependencies only; the code runs from /srv so clients/ is found next to app/.
RUN pip install --no-cache-dir . && pip uninstall -y dealer-whatsapp-agent
COPY clients ./clients
COPY --from=web /web/out ./web/out

ENV PYTHONUNBUFFERED=1 \
    APP_ENV=railway \
    DATA_DIR=/app/data \
    ALERTS_EVERY_MINUTES=60

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
