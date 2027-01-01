# DecisionLab FastAPI + MCP stdio backend (optimized for Render Free 512 MB RAM)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app

# Install Python dependencies first for better layer caching.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend package and minimal config metadata only.
COPY backend ./backend
COPY pyproject.toml ./

# Run as an unprivileged user.
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /app/data/decisions /app/data/sessions \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Exactly ONE worker: keeps in-memory approval/rate state consistent and
# stays well within Render Free's 512 MB memory allowance.
# --proxy-headers trusts Render's TLS-terminating reverse proxy headers.
CMD ["sh", "-c", "exec uvicorn backend.api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips=*"]
