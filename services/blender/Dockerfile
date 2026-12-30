# Blender: builds 3D scenes from descriptions, and keeps every version of them in Git. Blender itself runs in containers of its
# own: worker/Dockerfile and worker/desktop.Dockerfile. docker-compose.yml in the repository's root starts them all, and names the folder of
# the code that this one shares:
#
#   docker build --build-context common=../common -t ai-studio-blender .

# ---------------------------------------------------------------------------- build
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1
# Next to each other, as in the repository.
WORKDIR /src/blender
COPY --from=common pyproject.toml /src/common/
COPY --from=common src /src/common/src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-editable --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# The web page that shows the picture of Blender. The same version as in worker/desktop.Dockerfile, but served from here: no model's
# code runs in this container.
FROM debian:trixie-slim AS viewer
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 5 -o /tmp/selkies.tar.gz https://github.com/selkies-project/selkies/releases/download/2.3.1/selkies-2.3.1.tar.gz \
    && echo "b253093c104fa392b4370ae271e067bb574dc3479a60d3c72ca86168b7f52edb  /tmp/selkies.tar.gz" | sha256sum -c - \
    && mkdir /opt/viewer && tar -xzf /tmp/selkies.tar.gz -C /opt/viewer --strip-components=3 --wildcards '*/dist/web/*' \
    && test -s /opt/viewer/index.html && chmod -R a+rX /opt/viewer

# ---------------------------------------------------------------------------- runtime
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# /run/blender: a volume with the worker's socket. It gets its owner from here.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/projects /run/blender \
    && chown -R app:app /data /run/blender

COPY --from=build /opt/venv /opt/venv
COPY --from=viewer /opt/viewer /opt/viewer

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    BLENDER_DATA_DIR=/data/projects

USER app
WORKDIR /data
VOLUME ["/data/projects"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["sh", "-c", "exec blender-studio serve --host 0.0.0.0 --port 8000"]
