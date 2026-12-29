# Chatterbox: the REST API on an NVIDIA GPU. docker-compose.yml in the repository's root starts it.
#
# The PyTorch CUDA wheels bundle the CUDA runtime, so a slim Python base is enough. The host only needs
# the NVIDIA driver and the NVIDIA Container Toolkit. Model weights are not part of the image: they
# download on first use into /data/cache.

ARG PYTHON_VERSION=3.12

# ---------------------------------------------------------------------------- build
FROM python:${PYTHON_VERSION}-slim-bookworm AS build

# git: resemble-perth (the watermarker) is installed from its git repository.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /usr/local/bin/uv

# Install into /opt/venv with the image's Python; torch comes from the CUDA 12.8 index pinned in
# uv.lock (driver >= 570, every GPU from Turing to Blackwell).
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /src
# Dependencies first, in their own layer: torch is by far the largest and changes least.
COPY pyproject.toml uv.lock LICENSE ./
RUN uv sync --frozen --no-dev --extra chatterbox --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra chatterbox --no-editable \
    && find /opt/venv -name "__pycache__" -type d -prune -exec rm -rf {} +

# ---------------------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim-bookworm

# ffmpeg: lets librosa decode compressed reference clips (MP3, M4A etc.).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /data/cache /data/library /data/prompts \
    && chown -R app:app /data

COPY --from=build /opt/venv /opt/venv

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/data/cache/huggingface \
    TORCH_HOME=/data/cache/torch \
    XDG_CACHE_HOME=/data/cache \
    NUMBA_CACHE_DIR=/data/cache/numba \
    HF_HUB_DISABLE_TELEMETRY=1 \
    CHATTERBOX_DATA_DIR=/data/library \
    CHATTERBOX_PROMPTS_DIR=/data/prompts \
    CHATTERBOX_SERVE_ARGS=""

# Without a fixed threshold, glibc keeps the RAM of models that have moved to the GPU or were dropped, in pieces that it
# can't give back.
ENV MALLOC_MMAP_THRESHOLD_=1048576 MALLOC_ARENA_MAX=2

USER app
WORKDIR /data
VOLUME ["/data/cache", "/data/library", "/data/prompts"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

# CHATTERBOX_SERVE_ARGS: extra `serve` flags. Everything else is a CHATTERBOX_* variable.
CMD ["sh", "-c", "exec chatterbox serve --host 0.0.0.0 --port 8000 $CHATTERBOX_SERVE_ARGS"]
