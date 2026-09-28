# AviatoLMS Production Dockerfile
# Phase 4 TG-4.3 / DEC-17: Multi-stage build with frontend + backend + security hardening

# ── Stage 1: Frontend (Node.js) ──────────────────────────────────────────
FROM node:20-alpine AS frontend-builder
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ── Stage 2: Python builder ──────────────────────────────────────────────
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Build dependencies only
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# ── Final stage ─────────────────────────────────────────────────────────
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PATH="/root/.local/bin:${PATH}"

WORKDIR /app

# Runtime deps only (no build tools)
# ffmpeg is required for audio transcoding (WebM/OGG → MP3)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev curl ffmpeg && \
    rm -rf /var/lib/apt/lists/* && \
    # Create non-root user
    groupadd -r aviatolms && useradd -r -g aviatolms aviatolms && \
    mkdir -p /app/logs /app/backups /app/staticfiles && \
    chown -R aviatolms:aviatolms /app

# Copy installed packages from builder
COPY --from=builder /root/.local /root/.local

# Copy application code first (so the frontend layer overrides below)
COPY --chown=aviatolms:aviatolms . .

# Copy frontend build output into the staticfiles directory.
# STATIC_ROOT=static/ and STATICFILES_DIRS=staticfiles/.
# The --from copies override any local static/ directories from the source tree.
COPY --from=frontend-builder /staticfiles/react/ /app/staticfiles/react/
COPY --from=frontend-builder /staticfiles/react/ /app/static/react/

# Collect static files (gathers Django app static + the pre-built react/ directory)
RUN python manage.py collectstatic --noinput --clear || echo "Collectstatic skipped (no DB connection)"

USER aviatolms
EXPOSE 8000

# Health check — verifies HTTP endpoint and ffmpeg/ffprobe availability
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f http://localhost:8000/health/ && ffmpeg -version >/dev/null 2>&1 && ffprobe -version >/dev/null 2>&1 || exit 1

CMD ["gunicorn", "flexicash.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "4", \
     "--worker-class", "sync", \
     "--timeout", "120", \
     "--keep-alive", "5", \
     "--max-requests", "1000", \
     "--max-requests-jitter", "100", \
     "--access-logfile", "-", \
     "--error-logfile", "-", \
     "--log-level", "info"]
