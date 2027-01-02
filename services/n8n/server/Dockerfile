# n8n itself (https://n8n.io, Sustainable Use License), with everything allowed: programs, all nodes, all files and all modules, as root of this container.
#
# n8n's own images have no package manager any more, so what is in one of them goes onto an ordinary Debian here. Take a Node with the same
# first number as in the image, because parts of n8n are compiled for it.
FROM n8nio/n8n:2.49.9-debian@sha256:1a62d5518c164c34c5bea69b2d6cdcf65d8b007cd379b71ac7dad7612d066141 AS n8n

FROM node:26.13.0-trixie-slim@sha256:5adad64f9a1fca2d51972caa65983634c8a774eb300d72b20f7f2a0f60368072

# The first line is what n8n needs, the second is for workflows that run programs.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates fonts-dejavu-core graphicsmagick libaio1t64 liblz4-1 libsasl2-2 libssl3t64 libxxhash0 libzstd1 openssh-client tini tzdata zlib1g \
        curl git jq procps python3 python3-pip python3-venv \
    && rm -rf /var/lib/apt/lists/*

COPY --from=n8n /usr/local/lib/node_modules/n8n /usr/local/lib/node_modules/n8n
RUN ln -s ../lib/node_modules/n8n/bin/n8n /usr/local/bin/n8n && mkdir -p /home/node/.n8n /data/outputs
# start.js and hooks.js: nobody signs in. page.js: tells AI Studio which workflow is open. nodes: the node for AI Studio.
COPY start.js hooks.js page.js /opt/studio/
COPY nodes /opt/studio/nodes

ENV NODE_ENV=production \
    LANG=C.UTF-8 \
    SHELL=/bin/bash \
    N8N_RELEASE_TYPE=stable \
    N8N_USER_FOLDER=/home/node \
    N8N_PORT=5678 \
    N8N_SECURE_COOKIE=false \
    EXTERNAL_HOOK_FILES=/opt/studio/hooks.js \
    EXTERNAL_FRONTEND_HOOKS_URLS=/ai-studio.js \
    N8N_CUSTOM_EXTENSIONS=/opt/studio/nodes

# Where AI Studio is, seen from here. This address needs no password.
ENV AI_STUDIO_URL=http://gateway:8090

# Everything is allowed: Execute Command and Local File Trigger, which n8n leaves out, files anywhere, the environment, and all modules in Code.
# An empty list of folders means: all of them.
ENV NODES_EXCLUDE=[] \
    N8N_RESTRICT_FILE_ACCESS_TO= \
    N8N_BLOCK_FILE_ACCESS_TO_N8N_FILES=false \
    N8N_BLOCK_FILE_PATTERNS= \
    N8N_BLOCK_ENV_ACCESS_IN_NODE=false \
    NODE_FUNCTION_ALLOW_BUILTIN=* \
    NODE_FUNCTION_ALLOW_EXTERNAL=* \
    N8N_COMMUNITY_PACKAGES_ENABLED=true \
    N8N_GIT_NODE_ENABLE_HOOKS=true \
    N8N_GIT_NODE_ENABLE_ALL_CONFIG_KEYS=true \
    N8N_GIT_NODE_DISABLE_BARE_REPOS=false

# Nothing is sent to n8n's makers. The templates come from them when somebody opens that page.
ENV N8N_DIAGNOSTICS_ENABLED=false \
    N8N_PERSONALIZATION_ENABLED=false \
    N8N_VERSION_NOTIFICATIONS_ENABLED=false \
    N8N_DYNAMIC_BANNERS_ENABLED=false \
    N8N_HIRING_BANNER_ENABLED=false

# From .env. N8N_WEB_URL: where browsers find n8n, if that isn't the address that they open it with.
ENV N8N_WEB_URL= \
    GENERIC_TIMEZONE=UTC

USER root
WORKDIR /home/node
VOLUME ["/home/node/.n8n"]
EXPOSE 5678

HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD node -e "fetch('http://127.0.0.1:5678/healthz').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"

ENTRYPOINT ["tini", "--", "node", "/opt/studio/start.js"]
