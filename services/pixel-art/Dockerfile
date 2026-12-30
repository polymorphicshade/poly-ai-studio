# Pixel Art: SpriteKiln with ComfyUI on an NVIDIA GPU, and a model that uses it with you.
# docker-compose.yml in the repository's root starts it, and names the folder of the code that it shares:
#
#   docker build --build-context common=../common -t ai-studio-pixel-art .
#
# Two Python environments: /opt/venv has the small server that is always there, /opt/comfyui-venv has PyTorch for ComfyUI, which only
# runs while something is made. Model weights are not part of the image: they download on first use into /data/models.

ARG PYTHON_VERSION=3.12
# CUDA 12.8 wheels run on driver >= 570 and support every GPU from Turing to Blackwell.
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu128

# ---------------------------------------------------------------------------- the server
FROM python:${PYTHON_VERSION}-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.8.4 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1
# Next to each other, as in the repository.
WORKDIR /src/pixel-art
COPY --from=common pyproject.toml /src/common/
COPY --from=common src /src/common/src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-editable --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------------------- ComfyUI
FROM python:${PYTHON_VERSION}-slim-bookworm AS comfyui
ARG TORCH_INDEX

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/comfyui-venv
ENV PATH=/opt/comfyui-venv/bin:$PATH

# Torch first, from the CUDA index, in its own layer: it is by far the largest and changes least.
RUN pip install torch==2.11.0 torchvision==0.26.0 --index-url ${TORCH_INDEX}
COPY comfyui.txt ./
RUN pip install -r comfyui.txt \
    && find /opt/comfyui-venv -name "__pycache__" -type d -prune -exec rm -rf {} +

# Exactly these versions belong together. After a change, check what the README says about it.
#   ComfyUI 0.50.0, SpriteKiln 1.0.0, and the packs that some of its tools need: ComfyUI-GGUF (the video models and Qwen Image Edit),
#   rd-flow-64 (tool 29) and comfyui-pixel-art-nodes 0.6.1 (tools 30 and 30b)
RUN set -e; \
    fetch() { mkdir -p "$3"; curl -fsSL --retry 5 "https://github.com/$1/archive/$2.tar.gz" | tar -xz -C "$3" --strip-components=1; }; \
    fetch Comfy-Org/ComfyUI 908b255d84823bcd8449ce149bdd1ef3706a6490 /opt/comfyui; \
    fetch brunocpf/spritekiln 776274d31790029ba3f863a3faa5edaace1455ec /opt/comfyui/custom_nodes/spritekiln; \
    fetch city96/ComfyUI-GGUF 6ea2651e7df66d7585f6ffee804b20e92fb38b8a /opt/comfyui/custom_nodes/ComfyUI-GGUF; \
    fetch Retro-Diffusion/rd-flow-64 5ba5abdb5f07f8fe0c5a292c25b36a18a984d85b /opt/comfyui/custom_nodes/rd-flow-64; \
    fetch thalismind/comfyui-pixel-art-nodes 1e7db64dc71f57404cc0e8476290cb7499a43978 /opt/comfyui/custom_nodes/comfyui-pixel-art-nodes

# Starts ComfyUI once, without a GPU, and writes down which settings its nodes have, so that the page and the model know them while it
# isn't running. This also shows whether everything fits together: if it doesn't, the build ends here.
COPY src/pixel_art/node_info.py /tmp/
RUN python /tmp/node_info.py /opt/comfyui /opt/comfyui/node_info.json

# ---------------------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim-bookworm

# The font is for the pictures that models look at.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /data/models /data/outputs /data/studio \
    && chown -R app:app /data

COPY --from=comfyui /opt/comfyui-venv /opt/comfyui-venv
COPY --from=comfyui /opt/comfyui /opt/comfyui
COPY --from=build /opt/venv /opt/venv
COPY web /opt/web

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/data/models/huggingface \
    HF_HUB_DISABLE_TELEMETRY=1 \
    PIXEL_ART_COMFYUI_DIR=/opt/comfyui \
    PIXEL_ART_COMFYUI_PYTHON=/opt/comfyui-venv/bin/python \
    PIXEL_ART_WEB_DIR=/opt/web \
    PIXEL_ART_MODELS_DIR=/data/models \
    PIXEL_ART_OUTPUTS_DIR=/data/outputs \
    PIXEL_ART_DATA_DIR=/data/studio

USER app
WORKDIR /data
VOLUME ["/data/models", "/data/outputs", "/data/studio"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["sh", "-c", "exec pixel-art serve --host 0.0.0.0 --port 8000"]
