# Build from the repository root:  docker build -f server/Dockerfile .

# 1. The web app
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# 2. The server, serving the API and the web app
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LEDGERSTUDIO_DATA_DIR=/data \
    LEDGERSTUDIO_WEB_DIR=/app/web

RUN useradd --system --uid 10001 --home-dir /app ledgerstudio
WORKDIR /app

COPY server/pyproject.toml server/README.md ./server/
COPY server/ledgerstudio ./server/ledgerstudio
RUN pip install --no-cache-dir ./server && mkdir -p /data && chown ledgerstudio /data
COPY --from=web /web/dist ./web

USER ledgerstudio
VOLUME ["/data"]
EXPOSE 8080

# Behind StudioHub (STUDIO_HUB=on) only the gateway may use the app, so the check asks /_studio/health.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:8080' + ('/_studio/health' if os.environ.get('STUDIO_HUB', 'off').lower() in ('on', '1', 'true', 'yes') else '/api/v1/health'))"

CMD ["ledgerstudio", "serve", "--host", "0.0.0.0", "--port", "8080"]
