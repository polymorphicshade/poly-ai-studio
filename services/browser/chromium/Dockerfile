# The browser that you see and use in the web UI, and in which a model works: Helium, which is Chromium with uBlock Origin built in.
# Chromium itself no longer runs the full uBlock Origin, and Helium keeps what it needs. Selkies makes its screen and streams it, on the
# processor: the GPU's memory is for the models. What it may reach is decided in entrypoint.sh.

# ---------------------------------------------------------------------------- downloads
FROM debian:trixie-slim AS downloads
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*

# A browser has to be up to date. New versions: https://github.com/imputnet/helium-linux/releases
RUN curl -fsSL --retry 5 -o /opt/helium.deb https://github.com/imputnet/helium-linux/releases/download/0.23.4.1/helium-bin_0.23.4.1-1_amd64.deb \
    && echo "ef912320c6db0b86cdf8911051295872093f9dd3875edcce5c8b93799c95da4d  /opt/helium.deb" | sha256sum -c -

# The same version as the web page in the Dockerfile of the browser service.
RUN curl -fsSL --retry 5 -o /opt/selkies.deb https://github.com/selkies-project/selkies/releases/download/2.3.1/selkies-2.3.1-amd64.deb \
    && echo "65573350b25c88141990a675d4208a0eabf11582328346b351929600388cca0d  /opt/selkies.deb" | sha256sum -c -

# ---------------------------------------------------------------------------- runtime
FROM debian:trixie-slim

# nftables: to keep the browser out of the local network. GTK: its windows for choosing files. Mesa draws on the processor.
COPY --from=downloads /opt/helium.deb /opt/selkies.deb /tmp/
RUN apt-get update \
    && apt-get install -y --no-install-recommends /tmp/helium.deb /tmp/selkies.deb \
        ca-certificates nftables python3 xkb-data adwaita-icon-theme \
        fonts-liberation fonts-dejavu-core fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji \
        libgtk-3-0t64 libpulse0 libdbus-1-3 libegl1 libegl-mesa0 libgbm1 libgl1 libgl1-mesa-dri libglx-mesa0 \
        libwayland-client0 libwayland-cursor0 libwayland-egl1 \
    && rm -rf /tmp/*.deb /var/lib/apt/lists/*

# /run/browser: a volume with the sockets. /data/profile: tabs, logins and add-ons. /data/downloads: what was downloaded.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /run/browser /data/profile /data/downloads /run/user/1000 /home/app/.config/gtk-3.0 \
    && printf 'file:///data/downloads Downloads\n' > /home/app/.config/gtk-3.0/bookmarks \
    && printf '[Settings]\ngtk-decoration-layout=:close\n' > /home/app/.config/gtk-3.0/settings.ini \
    && chown -R app:app /run/browser /data /run/user/1000 /home/app && chmod 700 /run/user/1000

COPY control.py entrypoint.sh /app/
COPY policies.json /etc/chromium/policies/managed/ai-studio.json
# What the window manager starts, for Wayland and for X11.
COPY autostart /etc/xdg/labwc/
COPY autostart /etc/xdg/openbox/

ENV PYTHONUNBUFFERED=1 \
    HOME=/home/app \
    XDG_RUNTIME_DIR=/run/user/1000

# Selkies: the window, its sound and the clipboard. What else it offers is off.
ENV SELKIES_WAYLAND=true \
    SELKIES_AUTO_GPU=false \
    SELKIES_USE_CPU=true \
    SELKIES_MODE=websockets \
    SELKIES_ENABLE_DUAL_MODE=false \
    SELKIES_ENABLE_BASIC_AUTH=false \
    SELKIES_WM=true \
    SELKIES_WM_MAXIMIZE=true \
    SELKIES_WM_BUTTONS=close \
    SELKIES_WM_MENUS=false \
    SELKIES_WM_KEYBINDS=false \
    SELKIES_APP_RESTART=true \
    SELKIES_SESSION_SWITCH=false \
    SELKIES_KEYBOARD_SHORTCUTS=false \
    SELKIES_RESIZE_MIN_SHORT_SIDE=620 \
    SELKIES_UI_SHOW_SIDEBAR=false \
    SELKIES_UI_TITLE=Browser \
    SELKIES_ENABLE_CLIPBOARD=true \
    SELKIES_FILE_TRANSFERS=none \
    SELKIES_AUDIO_ENABLED=true \
    SELKIES_MICROPHONE_ENABLED=false \
    SELKIES_WEBCAM_ENABLED=false \
    SELKIES_GAMEPAD_ENABLED=false \
    SELKIES_PRINTING_ENABLED=false \
    SELKIES_COMMAND_ENABLED=false \
    SELKIES_ENABLE_SHARING=false \
    SELKIES_SECOND_SCREEN=false

WORKDIR /home/app

# If a library is missing, it is better to know now. A window can't be tested here.
RUN ! ldd /opt/helium/helium | grep "not found" \
    && /usr/bin/helium --version && selkies --version && python3 -c "import sys; sys.path.insert(0, '/app'); import control" \
    && python3 -m json.tool /etc/chromium/policies/managed/ai-studio.json > /dev/null

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD setpriv --reuid=1000 --regid=1000 --clear-groups python3 -c "import socket; [socket.socket(socket.AF_UNIX).connect(f'/run/browser/{name}.sock') for name in ('control', 'stream')]"

# It starts as root only to close the way into the local network, and goes on as user 1000.
CMD ["sh", "/app/entrypoint.sh"]
