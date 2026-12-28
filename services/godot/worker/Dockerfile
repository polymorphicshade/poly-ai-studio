# Godot, to export games and to take pictures of them. Models wrote these games, and Godot runs parts of a project while it exports it.
# So docker-compose.yml gives it no network and no folders: all it has is a socket, over which the Godot service sends games and gets files.

# Godot and what it puts games into, for each system. The same version as in services/code/agent/Dockerfile.
FROM debian:bookworm-slim AS engine
ARG GODOT_VERSION=4.8
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 5 -o /tmp/godot.zip "https://github.com/godotengine/godot-builds/releases/download/${GODOT_VERSION}-stable/Godot_v${GODOT_VERSION}-stable_linux.x86_64.zip" \
    && echo "df6cc1aa1dab73ae61bfe9607a4cbcd8e9d8312f1c2792bc7234c2c3bb3b8893  /tmp/godot.zip" | sha256sum -c - \
    && mkdir -p /opt/godot && unzip -p /tmp/godot.zip "Godot_v${GODOT_VERSION}-stable_linux.x86_64" >/opt/godot/godot \
    && chmod 755 /opt/godot/godot && rm /tmp/godot.zip
# 1.3 GB, of which these are needed
RUN curl -fsSL --retry 5 -o /tmp/templates.zip "https://github.com/godotengine/godot-builds/releases/download/${GODOT_VERSION}-stable/Godot_v${GODOT_VERSION}-stable_export_templates.tpz" \
    && echo "b8469c093e25fab3b78c8e3e12474cd962550116ba363eac7bb83adc9c730c78  /tmp/templates.zip" | sha256sum -c - \
    && unzip -j /tmp/templates.zip templates/version.txt templates/icudt_godot.dat templates/web_nothreads_release.zip templates/web_nothreads_debug.zip \
        templates/windows_release_x86_64.exe templates/linux_release.x86_64 templates/macos.zip -d /opt/godot/templates \
    && test "$(cat /opt/godot/templates/version.txt)" = "${GODOT_VERSION}.stable" \
    && chmod -R a+rX /opt/godot && rm /tmp/templates.zip

# ---------------------------------------------------------------------------- runtime
FROM python:3.13-slim-bookworm

# Godot looks for these while it runs. A screen that isn't there, and Mesa to draw on it, are for the pictures.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        fontconfig fonts-dejavu-core libdbus-1-3 libegl1 libfontconfig1 libgl1 libgl1-mesa-dri libudev1 libx11-6 libxcursor1 libxext6 libxi6 \
        libxinerama1 libxkbcommon0 libxrandr2 libxrender1 xauth xvfb \
    && rm -rf /var/lib/apt/lists/*

COPY --from=engine /opt/godot /opt/godot

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /run/godot \
    && chown app:app /run/godot

COPY server.py job.py /app/
ENV PYTHONUNBUFFERED=1

USER app
WORKDIR /home/app

# If a library is missing, it is better to know now.
RUN /opt/godot/godot --headless --version

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import socket; s = socket.socket(socket.AF_UNIX); s.settimeout(4); s.connect('/run/godot/godot.sock')"

CMD ["python", "/app/server.py", "--listen", "unix:///run/godot/godot.sock"]
