# Talk: the HTTP API on an NVIDIA GPU. docker-compose.yml in the repository's root starts it, and gives it the folder of Character as
# another build context: they share code.
#
# The PyTorch CUDA wheels bring the CUDA libraries, so a slim Python base is enough.
# Model weights are not part of the image: they download on first use into /data/cache.

# FlashHead was written for Python 3.10 and PyTorch 2.7.1. CUDA 12.8 wheels run on driver >= 570 and support every GPU from Turing to Blackwell.
ARG PYTHON_VERSION=3.10
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu128

# ---------------------------------------------------------------------------- build
FROM python:${PYTHON_VERSION}-slim-bookworm AS build
ARG TORCH_INDEX
ARG FLASHHEAD=8ca0f753181ec972eb6eff8455638f0878a74317

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
ENV PATH=/opt/venv/bin:$PATH
# The pip that comes with Python 3.10 is from 2023, and turns down a package of the CUDA index over the spelling of its name.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install pip==26.3.1

# Torch first, from the CUDA index, in its own layer: it is by far the largest and changes least.
RUN pip install torch==2.7.1 torchvision==0.22.1 --index-url ${TORCH_INDEX}

# The model's code is not a package. Its folder is on Python's path below.
RUN git init -q /src/flashhead \
    && cd /src/flashhead \
    && git fetch -q --depth 1 https://github.com/Soul-AILab/SoulX-FlashHead.git ${FLASHHEAD} \
    && git checkout -q FETCH_HEAD \
    && mkdir /opt/flashhead \
    && cp -r flash_head LICENSE /opt/flashhead/

COPY requirements.txt /src/
RUN pip install -r /src/requirements.txt

WORKDIR /src
COPY --from=character pyproject.toml /src/character/
COPY --from=character src /src/character/src
COPY pyproject.toml /src/talk/
COPY src /src/talk/src
RUN pip install --no-deps /src/character /src/talk \
    && find /opt/venv -name "__pycache__" -type d -prune -exec rm -rf {} +

# ---------------------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim-bookworm

# g++: PyTorch compiles the Live model for the GPU with it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /data/cache /data/faces /data/outputs \
    && chown -R app:app /data

COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/flashhead /opt/flashhead

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/opt/flashhead \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/data/cache/huggingface \
    XDG_CACHE_HOME=/data/cache \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TORCHINDUCTOR_CACHE_DIR=/data/cache/compiled/torch \
    TRITON_CACHE_DIR=/data/cache/compiled/triton \
    PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
    TALK_DATA_DIR=/data/faces \
    TALK_OUTPUTS_DIR=/data/outputs

USER app
WORKDIR /data
VOLUME ["/data/cache", "/data/faces", "/data/outputs"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["sh", "-c", "exec talk serve --host 0.0.0.0 --port 8000"]
