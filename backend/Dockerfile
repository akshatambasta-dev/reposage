FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    REPOSAGE_DATA_DIR=/app/data \
    REPOSAGE_DB_PATH=/app/data/reposage.db \
    REPOSAGE_QDRANT_PATH=/app/data/qdrant_storage

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /uvx /bin/

COPY pyproject.toml uv.lock* ./
RUN if [ -f uv.lock ]; then \
        uv sync --frozen --no-dev --no-install-project; \
    else \
        uv venv /app/.venv && uv pip install --python /app/.venv/bin/python --no-cache -r pyproject.toml; \
    fi

COPY app ./app

RUN mkdir -p /app/data/qdrant_storage

# Run from uv venv if created, otherwise system python
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
