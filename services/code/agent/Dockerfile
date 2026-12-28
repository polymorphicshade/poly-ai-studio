# What a coding agent runs in: Claude Code, OpenCode and the usual tools. The Code service starts one container of it for
# each instance, with a folder for the home and one for the work. There are two images: "agent", and "godot" for games.
FROM ghcr.io/astral-sh/uv:0.8.4 AS uv

# Godot, the same version as in services/godot/worker/Dockerfile. Only the stage "godot" below uses this one.
FROM debian:bookworm-slim AS engine
ARG GODOT_VERSION=4.8
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 5 -o /tmp/godot.zip "https://github.com/godotengine/godot-builds/releases/download/${GODOT_VERSION}-stable/Godot_v${GODOT_VERSION}-stable_linux.x86_64.zip" \
    && echo "df6cc1aa1dab73ae61bfe9607a4cbcd8e9d8312f1c2792bc7234c2c3bb3b8893  /tmp/godot.zip" | sha256sum -c - \
    && mkdir -p /opt/godot && unzip -p /tmp/godot.zip "Godot_v${GODOT_VERSION}-stable_linux.x86_64" >/opt/godot/godot \
    && chmod 755 /opt/godot/godot && rm /tmp/godot.zip

# ---------------------------------------------------------------------------- agent
FROM node:24-bookworm-slim AS agent

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash bash-completion build-essential ca-certificates curl file gh git git-lfs jq less make nano openssh-client \
        patch pkg-config procps python3 python3-dev python3-venv ripgrep rsync tini tmux unzip wget zip \
    && rm -rf /var/lib/apt/lists/* \
    && git lfs install --system \
    && git config --system --add safe.directory '*' \
    && git config --system init.defaultBranch main

COPY --from=uv /uv /uvx /usr/local/bin/

# For everyone, not in the home: that is a folder from outside, which hides what the image has there.
ARG CLAUDE_CODE_VERSION=2.1.358
ARG OPENCODE_VERSION=1.19.6
RUN npm install -g --no-audit --no-fund "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" "opencode-ai@${OPENCODE_VERSION}" \
    && npm cache clean --force \
    && claude --version && opencode --version

COPY tmux.conf /etc/ai-studio/tmux.conf
COPY --chmod=755 start session /usr/local/lib/ai-studio/

RUN userdel --remove node \
    && useradd --create-home --uid 1000 --shell /bin/bash agent \
    && mkdir -p /work \
    && chown agent:agent /work

# What an agent installs goes to its home, so it is still there when the container is replaced.
ENV HOME=/home/agent \
    PATH=/home/agent/.local/bin:/home/agent/.opencode/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    NPM_CONFIG_PREFIX=/home/agent/.local \
    LANG=C.UTF-8 \
    TERM=xterm-256color \
    COLORTERM=truecolor \
    EDITOR=nano \
    DISABLE_AUTOUPDATER=1 \
    OPENCODE_DISABLE_AUTOUPDATE=1

USER agent
WORKDIR /work
ENTRYPOINT ["tini", "--", "/usr/local/lib/ai-studio/start"]

# ---------------------------------------------------------------------------- godot
# The same for games. "game-tools" is services/godot/agent: docker-compose.yml says so.
FROM agent AS godot
USER root

# Godot looks for these while it runs. A screen that isn't there, and Mesa to draw on it, are for pictures of the game.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        fontconfig fonts-dejavu-core libdbus-1-3 libegl1 libfontconfig1 libgl1 libgl1-mesa-dri libudev1 libx11-6 libxcursor1 libxext6 libxi6 \
        libxinerama1 libxkbcommon0 libxrandr2 libxrender1 xauth xvfb \
    && rm -rf /var/lib/apt/lists/*

COPY --from=engine /opt/godot /opt/godot
COPY --from=game-tools --chmod=755 studio /usr/local/bin/studio

# The descriptions of all classes, as text: models know older versions of Godot better than this one.
RUN ln -s /opt/godot/godot /usr/local/bin/godot \
    && mkdir /opt/godot/docs /tmp/docs-home \
    && HOME=/tmp/docs-home godot --headless --doctool /opt/godot/docs \
    && test -s /opt/godot/docs/doc/classes/Node.xml \
    && chmod -R a+rX /opt/godot && rm -r /tmp/docs-home

USER agent
