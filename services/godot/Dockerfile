# Godot: games that an agent writes, with every version in Git. Godot itself runs in worker/Dockerfile, and in the container of the
# agent: services/code/agent/Dockerfile. docker-compose.yml in the repository's root starts them all.

# ---------------------------------------------------------------------------- build
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------------------- runtime
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# /run/godot: a volume with the worker's socket. It gets its owner from here.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/games /run/godot \
    && chown -R app:app /data /run/godot

COPY --from=build /opt/venv /opt/venv

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    GODOT_DATA_DIR=/data/games

USER app
WORKDIR /data
VOLUME ["/data/games"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["sh", "-c", "exec godot-studio serve --host 0.0.0.0 --port 8000"]
