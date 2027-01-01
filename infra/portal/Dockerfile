# syntax=docker/dockerfile:1

ARG PYTHON_VERSION=3

FROM ghcr.io/astral-sh/uv:0.14 AS uv

FROM python:${PYTHON_VERSION}-slim AS dependencies
WORKDIR /app

# Force uv to use the base image's Python so .venv symlinks stay valid in the runtime stage.
ENV UV_PYTHON_DOWNLOADS=never
COPY --from=uv /uv /bin/uv
COPY pyproject.toml uv.lock uv.toml ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

FROM python:${PYTHON_VERSION}-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PORT=8080 \
    FLASK_APP=src.api.app:create_app

EXPOSE 8080

RUN useradd --create-home --uid 10001 appuser

COPY --from=dependencies /app/.venv ./.venv
COPY --chown=appuser:appuser .env .env.staging .env.prod ./
COPY --chown=appuser:appuser migrations ./migrations
COPY --chown=appuser:appuser src ./src

USER appuser

CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "8", "--timeout", "120", "src.api.app:create_app()"]
