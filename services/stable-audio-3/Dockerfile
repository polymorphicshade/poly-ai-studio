# Stable Audio 3: the REST API on an NVIDIA GPU. docker-compose.yml in the repository's root starts it.
#
# The PyTorch CUDA wheels bundle the CUDA runtime, so a slim Python base is enough. The host only needs
# the NVIDIA driver and the NVIDIA Container Toolkit. Model weights are not part of the image: they
# download on first use into /data/cache.

ARG PYTHON_VERSION=3.12

# ---------------------------------------------------------------------------- build
FROM python:${PYTHON_VERSION}-slim-bookworm AS build

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /usr/local/bin/uv

# Install into /opt/venv with the image's Python; torch comes from the CUDA 12.8 index pinned in uv.lock.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /src
# Dependencies first, in their own layer: torch is by far the largest and changes least.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra models --no-install-project

# The attention the medium model is made for. A ready-made wheel for this torch, Python and CUDA; without it, the
# model falls back to PyTorch's own attention, which is slower.
ARG FLASH_ATTN_WHEEL=https://github.com/Dao-AILab/flash-attention/releases/download/v2.8.3/flash_attn-2.8.3+cu12torch2.7cxx11abiTRUE-cp312-cp312-linux_x86_64.whl
RUN uv pip install --python /opt/venv/bin/python --no-deps "$FLASH_ATTN_WHEEL"

# Stability AI's code, at the commit this service was written for.
ARG STABLE_AUDIO_COMMIT=4007b6f2987bcb760626c2b4ae3e3541753984e9
RUN git init -q /opt/vendor/stable-audio-3 \
    && cd /opt/vendor/stable-audio-3 \
    && git fetch -q --depth 1 https://github.com/Stability-AI/stable-audio-3 "$STABLE_AUDIO_COMMIT" \
    && git -c advice.detachedHead=false checkout -q FETCH_HEAD \
    && rm -rf .git \
    && test -f stable_audio_3/model.py

COPY src ./src
# --inexact keeps the wheel above, which uv.lock doesn't know.
RUN uv sync --frozen --no-dev --extra models --no-editable --inexact \
    && find /opt/venv /opt/vendor -name "__pycache__" -type d -prune -exec rm -rf {} + \
    && PYTHONPATH=/opt/vendor/stable-audio-3 PYTHONDONTWRITEBYTECODE=1 /opt/venv/bin/python -c "import stable_audio_3.model, poly_stable_audio.api"

# ---------------------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim-bookworm

# ffmpeg: reads recordings that libsndfile can't, such as M4A and videos.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /data/cache \
    && chown -R app:app /data

COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/vendor /opt/vendor

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/opt/vendor/stable-audio-3 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/data/cache/huggingface \
    TORCH_HOME=/data/cache/torch \
    XDG_CACHE_HOME=/data/cache \
    HF_HUB_DISABLE_TELEMETRY=1 \
    STABLE_AUDIO_SERVE_ARGS=""

USER app
WORKDIR /data
VOLUME ["/data/cache"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

# STABLE_AUDIO_SERVE_ARGS: extra `serve` flags.
CMD ["sh", "-c", "exec stable-audio serve --host 0.0.0.0 --port 8000 $STABLE_AUDIO_SERVE_ARGS"]
