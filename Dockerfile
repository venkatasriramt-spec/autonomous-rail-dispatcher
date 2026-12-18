# ==============================================================================
# Full-Stack Autonomous Railway Traffic Management Platform (v2 Pure-Python)
# Multi-Stage Production Dockerfile for Google Cloud Run
# Stage 1: Build React 19 Frontend with Vite
# Stage 2: Production Python 3.12 Runtime with PyTorch CPU & FastAPI
# ==============================================================================

# ------------------------------------------------------------------------------
# Stage 1: Build React Frontend
# ------------------------------------------------------------------------------
FROM node:22-slim AS frontend-builder

WORKDIR /build

COPY frontend/package*.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# ------------------------------------------------------------------------------
# Stage 2: Production Runtime (Pure-Python RailSimulator + PyTorch + FastAPI)
# ------------------------------------------------------------------------------
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="/app" \
    PORT=8080 \
    HOST=0.0.0.0

RUN apt-get update && apt-get install --no-install-recommends -y \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
COPY backend/requirements.txt /app/backend/requirements.txt

RUN pip install --no-cache-dir --upgrade pip setuptools wheel && \
    pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && \
    pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir -r backend/requirements.txt

COPY . /app
RUN chmod 644 /app/tracks/network_data/*.json
COPY --from=frontend-builder /build/dist /app/frontend/dist

EXPOSE 8080

CMD exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1
