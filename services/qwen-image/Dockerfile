# Qwen Image: the HTTP API on an NVIDIA GPU. docker-compose.yml in the repository's root starts it.
#
# The PyTorch CUDA wheels bundle the CUDA runtime, so a slim Python base is enough. The host only needs
# the NVIDIA driver and the NVIDIA Container Toolkit. Model weights are not part of the image: they
# download on first use into /data/cache.

ARG PYTHON_VERSION=3.12
# CUDA 12.8 wheels run on driver >= 570 and support every GPU from Turing to Blackwell.
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu128

# ---------------------------------------------------------------------------- build
FROM python:${PYTHON_VERSION}-slim-bookworm AS build
ARG TORCH_INDEX

# git: diffusers is installed from its main branch (QwenImage21Pipeline is not released yet).
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# Torch first, from the CUDA index, in its own layer: it is by far the largest and changes least.
RUN pip install torch torchvision --index-url ${TORCH_INDEX}

WORKDIR /src
COPY pyproject.toml ./
COPY qwen_image ./qwen_image
RUN pip install . \
    && find /opt/venv -name "__pycache__" -type d -prune -exec rm -rf {} +

# ---------------------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim-bookworm

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/cache /data/outputs \
    && chown -R app:app /data

COPY --from=build /opt/venv /opt/venv

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/data/cache/huggingface \
    TORCH_HOME=/data/cache/torch \
    XDG_CACHE_HOME=/data/cache \
    HF_HUB_DISABLE_TELEMETRY=1 \
    USE_HUB_KERNELS=NO \
    QWEN_IMAGE_SERVE_ARGS=""

# Without a fixed threshold, glibc keeps the RAM of models that have moved to the GPU or were dropped, in pieces that it
# can't give back.
ENV MALLOC_MMAP_THRESHOLD_=1048576 MALLOC_ARENA_MAX=2

USER app
WORKDIR /data
VOLUME ["/data/cache", "/data/outputs"]
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/api/health', timeout=4)"

# QWEN_IMAGE_SERVE_ARGS: extra `serve` flags. QWEN_IMAGE_VARIANT: the default model.
CMD ["sh", "-c", "exec qwen-image serve --host 0.0.0.0 --port 7860 --outputs /data/outputs $QWEN_IMAGE_SERVE_ARGS"]
