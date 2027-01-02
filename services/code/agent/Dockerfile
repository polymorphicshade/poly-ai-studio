# What a coding agent runs in: Claude Code, OpenCode and the usual tools. The Code service starts one container of it for
# each instance, with a folder for the home and one for the work. There are three images: "agent", "godot" for games, and "reverse" for
# reverse engineering.
FROM ghcr.io/astral-sh/uv:0.8.4 AS uv

# Godot, the same version as in services/godot/worker/Dockerfile. Only the stage "godot" below uses this one.
FROM debian:bookworm-slim AS engine
ARG GODOT_VERSION=4.8
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 5 -o /tmp/godot.zip "https://github.com/godotengine/godot-builds/releases/download/${GODOT_VERSION}-stable/Godot_v${GODOT_VERSION}-stable_linux.x86_64.zip" \
    && echo "df6cc1aa1dab73ae61bfe9607a4cbcd8e9d8312f1c2792bc7234c2c3bb3b8893  /tmp/godot.zip" | sha256sum -c - \
    && mkdir -p /opt/godot && unzip -p /tmp/godot.zip "Godot_v${GODOT_VERSION}-stable_linux.x86_64" >/opt/godot/godot \
    && chmod 755 /opt/godot/godot && rm /tmp/godot.zip

# Ghidra, and the Java it needs. Only the stage "reverse" uses these two.
FROM debian:bookworm-slim AS ghidra
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 5 -o /tmp/ghidra.zip https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.2_build/ghidra_12.2_PUBLIC_20261016.zip \
    && echo "2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67  /tmp/ghidra.zip" | sha256sum -c - \
    && unzip -q /tmp/ghidra.zip -d /tmp/ghidra && mv /tmp/ghidra/ghidra_12.2_PUBLIC /opt/ghidra && rm -r /tmp/ghidra /tmp/ghidra.zip

FROM eclipse-temurin:25-jdk-jammy AS java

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

# ---------------------------------------------------------------------------- reverse
# The same for reverse engineering: REA gives the agents its tools, and Ghidra does the work behind them. "reverse-tools" is
# services/reverse/agent.
FROM agent AS reverse
USER root

# Java wants fonts even without a screen. The rest is for the agents' own scripts.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        fontconfig fonts-dejavu-core libfreetype6 p7zip-full python3-capstone python3-pefile python3-pyelftools xxd \
    && rm -rf /var/lib/apt/lists/*

COPY --from=java /opt/java/openjdk /opt/java
COPY --from=ghidra /opt/ghidra /opt/ghidra
ENV JAVA_HOME=/opt/java \
    GHIDRA_INSTALL_DIR=/opt/ghidra

# For everyone, like the agents above. Nothing that it depends on may run a program while it is installed. The link is for the guide that
# a project begins with.
ARG REA_VERSION=7.2.0
RUN export HOME=/root NPM_CONFIG_PREFIX=/usr/local \
    && npm install -g --no-audit --no-fund --ignore-scripts "rea-agents@${REA_VERSION}" \
    && npm cache clean --force \
    && ln -s /usr/local/lib/node_modules/rea-agents/skills/reverse-engineer-anything /opt/rea-handbook \
    && test -s /opt/rea-handbook/SKILL.md && test -x /opt/ghidra/support/analyzeHeadless \
    && rea --version && /opt/java/bin/java -version

# Claude Code reads these, whoever starts it: REA is there and may be used, except for what runs programs.
COPY --from=reverse-tools managed-mcp.json managed-settings.json /etc/claude-code/

USER agent
