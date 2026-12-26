# What a coding agent runs in: Claude Code, OpenCode and the usual tools. The Code service starts one container of it for
# each instance, with a folder for the home and one for the work.
FROM ghcr.io/astral-sh/uv:0.8.4 AS uv

FROM node:24-bookworm-slim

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
