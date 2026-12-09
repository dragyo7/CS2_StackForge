# Stage 1: Build React + TypeScript + Vite SPA
FROM node:24-slim AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: FastAPI Backend + Static Frontend Monolith
FROM python:3.12.10-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8001 \
    STACKFORGE_REQUIRE_AUTH=1 \
    STACKFORGE_DEMO_DIR=/app/data/demos \
    DATABASE_URL=sqlite:////app/data/stackforge.db

WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY backend/pyproject.toml ./
COPY backend/app ./app
COPY backend/scripts ./scripts
COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

RUN groupadd --system stackforge && \
    useradd --system --gid stackforge --create-home stackforge && \
    mkdir -p /app/data/demos && \
    chown -R stackforge:stackforge /app

# Persist the SQLite database and uploaded demos: docker run -v stackforge-data:/app/data ...
VOLUME ["/app/data"]

USER stackforge

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8001\")}/api/health', timeout=4)"

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001}"]
