# n8n: lets a model and other programs build workflows in n8n. n8n itself runs in a container of its own: server/Dockerfile.
# docker-compose.yml in the repository's root starts them all, and names the folder of the code that it shares:
#
#   docker build --build-context common=../common -t ai-studio-n8n .

# ---------------------------------------------------------------------------- build
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1
# Next to each other, as in the repository.
WORKDIR /src/n8n
COPY --from=common pyproject.toml /src/common/
COPY --from=common src /src/common/src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-editable --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------------------- runtime
FROM python:3.12-slim-bookworm

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/chats \
    && chown -R app:app /data

COPY --from=build /opt/venv /opt/venv

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    N8N_DATA_DIR=/data/chats

USER app
WORKDIR /data
VOLUME ["/data/chats"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["sh", "-c", "exec n8n-studio serve --host 0.0.0.0 --port 8000"]
