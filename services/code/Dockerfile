# Code: starts and stops the containers of coding agents through Docker's API, and connects their terminals to browsers.
# The agents have an image of their own: agent/Dockerfile. docker-compose.yml in the repository's root builds and starts both.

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

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/config /data/code \
    && chown -R app:app /data

COPY --from=build /opt/venv /opt/venv

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    CODE_CONFIG_DIR=/data/config \
    CODE_DATA_DIR=/data/code

# docker-compose.yml runs it as root, because only root can use Docker's socket everywhere.
USER app
WORKDIR /data
# 8000: the API, for the gateway. 8001: models, for the agents
EXPOSE 8000
EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["sh", "-c", "exec code serve --host 0.0.0.0 --port 8000 --relay-port 8001"]
