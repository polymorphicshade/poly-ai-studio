# The Stable Diffusion WebUI and its HTTP API on an NVIDIA GPU. docker-compose.yml in the repository's root
# starts it.
#
# The PyTorch CUDA wheels bundle the CUDA runtime, so a slim Python base is enough. The host only needs
# the NVIDIA driver and the NVIDIA Container Toolkit. Model weights are not part of the image: they
# download into /data/models, the SD 1.5 checkpoint on the first start if there is no other. Everything
# else the webui writes (outputs, extensions, settings) is under /data too.

# The webui is tested on Python 3.10 and warns on anything else.
ARG PYTHON_VERSION=3.10

FROM python:${PYTHON_VERSION}-slim-bookworm

# The webui's default torch build. CUDA 12.1 wheels run on driver >= 530 and support GPUs from
# Maxwell to Ada. For Blackwell (RTX 50xx) build with a CUDA 12.8 torch instead, e.g.
#   --build-arg TORCH_COMMAND="pip install torch==2.7.1 torchvision==0.22.1 --extra-index-url https://download.pytorch.org/whl/cu128"
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cu121
ARG TORCH_COMMAND="pip install torch==2.1.2 torchvision==0.16.2 --extra-index-url ${TORCH_INDEX_URL}"

# git: launch.py clones its repositories, and extensions are git repositories.
# libgl1, libglib2.0-0: OpenCV, pulled in by facexlib and many extensions.
# libtcmalloc-minimal4: lower CPU memory use, as webui.sh does with LD_PRELOAD.
# build-essential: extensions whose install.py builds a native package.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        git libgl1 libglib2.0-0 libtcmalloc-minimal4 build-essential \
    && rm -rf /var/lib/apt/lists/*

# Everything the webui installs is owned by the app user, so installing extensions (and their
# requirements) from the UI keeps working at runtime.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /opt/venv /app /data \
    && chown app:app /opt/venv /app /data

USER app
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# Torch first, in its own layer: it is by far the largest and changes least. launch.py runs the
# same command (with "python -m") when torch is missing.
RUN python -m ${TORCH_COMMAND}

# Then the pinned requirements, so source changes don't reinstall them.
#
# CLIP is installed here rather than by launch.py: its setup.py imports pkg_resources, which
# current setuptools no longer ships, so pip's isolated build fails. Building it against the
# pinned setuptools from requirements_versions.txt (plus wheel) works. Same URL as CLIP_PACKAGE
# in modules/launch_utils.py.
ARG CLIP_PACKAGE=https://github.com/openai/CLIP/archive/d50d76daa670286dd6cacf3bcd80b5e4823fc8e1.zip
WORKDIR /app
COPY --chown=app:app requirements_versions.txt ./
RUN pip install -r requirements_versions.txt wheel \
    && pip install --no-build-isolation ${CLIP_PACKAGE}

# onnxruntime for the extensions that use it (ReActor, ControlNet's DWPose, Rembg). ReActor
# requires exactly this CUDA 12 build, from Microsoft's feed, whenever it sees a GPU.
ARG ONNXRUNTIME_PACKAGE=onnxruntime-gpu==1.17.1
ARG ONNXRUNTIME_INDEX_URL=https://aiinfra.pkgs.visualstudio.com/PublicPackages/_packaging/onnxruntime-cuda-12/pypi/simple/

# The repositories launch.py would clone, in their own layer so that source changes don't download them
# again: only the pinned commits, and with more than one try. The same URLs and commits as in
# modules/launch_utils.py; launch.py fetches what it needs if they differ.
RUN clone() { \
        for wait in 2 5 15 30 0; do \
            rm -rf "repositories/$1"; \
            git init -q "repositories/$1" \
                && git -C "repositories/$1" config core.filemode false \
                && git -C "repositories/$1" remote add origin "$2" \
                && git -C "repositories/$1" fetch -q --depth 1 origin "$3" \
                && git -C "repositories/$1" -c advice.detachedHead=false checkout -q FETCH_HEAD \
                && return 0; \
            echo "Could not clone $2"; \
            sleep $wait; \
        done; \
        return 1; \
    } \
    && clone stable-diffusion-webui-assets https://github.com/AUTOMATIC1111/stable-diffusion-webui-assets.git 6f7db241d2f8ba7457bac5ca9753331f0c266917 \
    && clone stable-diffusion-stability-ai https://github.com/w-e-w/stablediffusion.git cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf \
    && clone generative-models https://github.com/Stability-AI/generative-models.git 45c443b316737a4ab6e40413d7794a7f5657c19f \
    && clone k-diffusion https://github.com/crowsonkb/k-diffusion.git ab527a9a6d347f364e3d185ba6d714e22d80cb3c \
    && clone BLIP https://github.com/salesforce/BLIP.git 48211a1594f1321b00f14c9f7a5b4813144b2fb9

# launch.py does the rest of the setup: xformers, open_clip, and the
# extensions in bundled-extensions.txt with the packages their install.py scripts install. It
# runs again on every start, finds everything in place and moves on.
#
# The pip cache mount only speeds up rebuilds; it is not part of the image. There is no GPU
# while building, so the extensions install the CPU onnxruntime and ReActor records "CPU" as
# its device; both are put right afterwards. ReActor's face-swap model is a download like any
# other model weights, so it is removed here and fetched into the models volume on first start.
COPY --chown=app:app . .
RUN --mount=type=cache,target=/home/app/.cache/pip,uid=1000,gid=1000 \
    env -u PIP_NO_CACHE_DIR python launch.py --skip-torch-cuda-test --xformers --exit \
    && pip uninstall -y onnxruntime onnxruntime-gpu \
    && env -u PIP_NO_CACHE_DIR pip install ${ONNXRUNTIME_PACKAGE} --extra-index-url ${ONNXRUNTIME_INDEX_URL} \
    && rm -f extensions/*/last_device.txt \
    && rm -rf models/insightface \
    && find /opt/venv /app -name "__pycache__" -type d -prune -exec rm -rf {} +

ENV PYTHONUNBUFFERED=1 \
    LD_PRELOAD=libtcmalloc_minimal.so.4 \
    HF_HOME=/data/models/.cache/huggingface \
    TORCH_HOME=/data/models/.cache/torch \
    XDG_CACHE_HOME=/data/models/.cache \
    HF_HUB_DISABLE_TELEMETRY=1 \
    SD_WEBUI_RESTART=tmp/restart \
    COMMANDLINE_ARGS=""

WORKDIR /app
VOLUME ["/data", "/data/models", "/data/outputs"]
EXPOSE 7860

# The first start downloads the SD 1.5 checkpoint (~4 GB) before the server listens.
HEALTHCHECK --interval=30s --timeout=5s --start-period=1200s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/internal/ping', timeout=4)"

# Folders from the host start empty, so what comes with the webui (folders for each kind of model, the small
# models VAE-approx and karlo) is copied into them, never over anything. launch.py does the same for the
# bundled extensions. It also reads more flags from COMMANDLINE_ARGS. SD_WEBUI_RESTART enables the UI's
# restart button: the process exits and the container's restart policy starts it again.
CMD ["sh", "-c", "mkdir -p /data/models/sam /data/models/ControlNet /data/embeddings; \
    cp -Rn /app/models/. /data/models/; \
    cp -Rn /app/embeddings/. /data/embeddings/; \
    exec python launch.py --listen --port 7860 --api --data-dir /data"]
