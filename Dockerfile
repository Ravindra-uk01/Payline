# Payline API image. The same image runs the API and, as a one-off command,
# the migrations:  docker run --env MIGRATION_DATABASE_URL=... <image> python scripts/migrate.py
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Install pinned dependencies first (cached layer), exactly as locked.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project --python-preference only-system

COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 payline
USER payline

ENV PORT=8000
EXPOSE 8000
# Shell form so the host platform's $PORT is honoured.
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --no-access-log
