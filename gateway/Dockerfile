# AI Studio's front door: the web UI, the REST API and the turns on the GPU. No models run here.
#
# Built from the repository's root, because the web UI is put together from web/ and every service's ui/ folder:
#
#   docker build -f gateway/Dockerfile -t ai-studio-gateway .

# ---------------------------------------------------------------------------- web UI
FROM node:24-bookworm-slim AS web
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY tsconfig.json vite.config.ts ./
COPY web ./web
COPY services ./services
RUN npm run build
# What the gateway reads of the services: their manifests and API descriptions.
RUN for file in services/*/service.json services/*/openapi.json; do \
        mkdir -p "/manifests/$(dirname "$file")" && cp "$file" "/manifests/$file" || exit 1; \
    done

# ---------------------------------------------------------------------------- packages
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1
WORKDIR /src
COPY gateway/pyproject.toml gateway/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY gateway/src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------------------- runtime
FROM python:3.12-slim-bookworm

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/config/tls /data/outputs /data/models \
    && chown -R app:app /data

COPY --from=build /opt/venv /opt/venv
COPY --from=web /src/dist /app/dist
COPY --from=web /manifests/services /app/services

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    GATEWAY_HOST=0.0.0.0 \
    SERVICES_DIR=/app/services \
    WEB_DIR=/app/dist \
    TLS_DIR=/data/config/tls \
    SETTINGS_FILE=/data/config/settings.json \
    JOBS_DIR=/data/config/jobs \
    OUTPUTS_DIR=/data/outputs \
    MODELS_DIR=/data/models

USER app
WORKDIR /app
# 8080 and 8443: the web UI and the API. 7860 and 8446: the Stable Diffusion WebUI. 7861 and 8447: ExcaliDash. 7862 and 8448: SpriteKiln.
# 7863 and 8449: n8n.
# 8090: only for the other containers.
EXPOSE 8080 8443 7860 8446 7861 8447 7862 8448 7863 8449

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4)"

CMD ["python", "-m", "gateway"]
