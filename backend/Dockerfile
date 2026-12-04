# syntax=docker/dockerfile:1
#
# Backend image for the compute server. One image, two entry points:
#
#   API (default):
#     docker run --rm -p 8000:8000 \
#       -v /path/to/backend/.env:/app/.env:ro \
#       ghmes-backend
#
#   MQTT ingester:
#     docker run --rm --restart unless-stopped \
#       -v /path/to/backend/.env:/app/.env:ro \
#       -v /path/to/backend/data:/app/data:ro \
#       ghmes-backend python scripts/ingest_mqtt.py --env-file /app/.env
#
# Build from backend/:
#   docker build -t ghmes-backend .
#
# Behind a slow PyPI mirror (optional):
#   docker build \
#     --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
#     --build-arg UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
#     -t ghmes-backend .
#
# The .env is never baked into the image: mount it at /app/.env (read-only).
# The container runs as uid 10001 (appuser); if the mounted .env is mode 600 and owned by
# another user, make it readable (chmod 644) or run with --user <uid>:<gid>.
#
# Base image is multi-arch, so it builds on the Kylin aarch64 server as-is.
# Domestic mirror example:
#   docker buildx build --platform linux/arm64 \
#     --build-arg PYTHON_IMAGE=docker.1ms.run/library/python:3.12-slim \
#     --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
#     --build-arg UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
#     -t ghmes-backend:latest -f Dockerfile . --load
ARG PYTHON_IMAGE=python:3.12-slim

# ---- dependency builder -------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never

# Optional build-time package index overrides (empty = use the default index).
# UV_VERSION matches the uv that generated uv.lock.
ARG PIP_INDEX_URL
ARG UV_INDEX_URL
ARG UV_VERSION=0.13.10

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir "uv==${UV_VERSION}"

# Dependencies first, so this layer is cached when only app code changes.
# README.md is required by hatchling (pyproject: readme = "README.md").
# dev is excluded on purpose (milvus-lite has no reliable aarch64 wheel);
# mqtt is for the ingester, docs enables PDF/Word corpus builds in build_knowledge.py.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra mqtt --extra docs --no-install-project

# Application code and runtime data.
COPY app ./app
COPY scripts ./scripts
COPY data ./data
RUN uv sync --frozen --no-dev --extra mqtt --extra docs


# ---- runtime ------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=Asia/Shanghai \
    PATH="/app/.venv/bin:${PATH}"

# tzdata: ZoneInfo("Asia/Shanghai") on Linux reads the system zone database.
# libgomp1: runtime for numpy (pulled in by pymilvus).
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata libgomp1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/app /app/app
COPY --from=builder /app/scripts /app/scripts
COPY --from=builder /app/data /app/data

# The API writes Excel reports under REPORTS_DIR (default var/reports).
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin appuser \
 && mkdir -p /app/var/reports \
 && chown -R appuser:appuser /app/var

USER appuser

EXPOSE 8000

# Default: the FastAPI service. Override the command for the MQTT ingester.
CMD ["python", "scripts/run.py"]
