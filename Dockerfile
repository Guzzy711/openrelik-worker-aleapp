FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git ca-certificates build-essential libsqlcipher-dev \
    && rm -rf /var/lib/apt/lists/*

# ALEAPP in its own virtual environment, at a pinned release.
ARG ALEAPP_VERSION=v2026.4.6
RUN git clone --depth 1 --branch ${ALEAPP_VERSION} https://github.com/abrignoni/ALEAPP.git /aleapp \
    && python -m venv /aleapp/.venv \
    && /aleapp/.venv/bin/pip install --no-cache-dir -r /aleapp/requirements.txt
ENV ALEAPP_DIR=/aleapp
ENV ALEAPP_PYTHON=/aleapp/.venv/bin/python

WORKDIR /openrelik
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
COPY uv.lock pyproject.toml .python-version ./
RUN uv sync --locked --no-install-project --no-dev
COPY . ./
RUN uv sync --locked --no-dev
ENV PATH="/openrelik/.venv/bin:$PATH"

CMD ["celery", "--app=src.app", "worker", "--task-events", "--concurrency=1", "--loglevel=INFO"]
