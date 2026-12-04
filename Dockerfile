# Stage 1: Build React + Vite frontend
FROM node:22-alpine AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Lightweight Python 3.12 runtime
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    FRONTEND_DIST_DIR=/app/frontend/dist

WORKDIR /app

# Install runtime Python dependencies (exclude test-only packages)
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir \
    $(grep -vE '^(#|pytest)' /app/backend/requirements.txt)

COPY backend/app /app/backend/app
COPY backend/scripts /app/backend/scripts
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

# Non-root user owning persistent /app/data mount point
RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid appgroup --shell /usr/sbin/nologin --create-home appuser \
    && mkdir -p /app/data/cache /app/data/cache/artwork \
    && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
