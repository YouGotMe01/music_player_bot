# Stage 1: Build React + Vite frontend
FROM node:22-alpine AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Build Python virtualenv (includes gcc only in builder so wheels compile on any arch)
FROM python:3.12-slim AS python-builder
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY backend/requirements.txt /build/requirements.txt
COPY backend/requirements-spotdl.txt /build/requirements-spotdl.txt
RUN grep -vE '^\s*(#|$|pytest)' /build/requirements.txt > /build/requirements.prod.txt \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /build/requirements.prod.txt

RUN python -m venv /opt/spotdl-venv \
    && /opt/spotdl-venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/spotdl-venv/bin/pip install --no-cache-dir -r /build/requirements-spotdl.txt

# Stage 3: Lightweight Python 3.12 runtime
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app/backend \
    FRONTEND_DIST_DIR=/app/frontend/dist

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
COPY --from=python-builder /opt/venv /opt/venv
COPY --from=python-builder /opt/spotdl-venv /opt/spotdl-venv
COPY backend/app /app/backend/app
COPY backend/scripts /app/backend/scripts
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

# Non-root user owning persistent /app/data mount point
RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid appgroup --shell /usr/sbin/nologin --create-home appuser \
    && mkdir -p /app/data/cache /app/data/cache/artwork /app/data/cache/session /app/data/cache/downloads /app/data/cache/cookies \
    && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
