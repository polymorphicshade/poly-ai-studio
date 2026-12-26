# The Blender that you see and use in the browser, on the GPU. Selkies makes its screen and streams it, and desktop.py lets the model
# work in it. A model's code runs here, too, so docker-compose.yml gives this container no network either: all it has are two sockets,
# one for the picture with mouse and keyboard, and one for the requests of the Blender service.

# ---------------------------------------------------------------------------- downloads
FROM debian:trixie-slim AS downloads
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils && rm -rf /var/lib/apt/lists/*

# The version belongs to the one in the other Dockerfile, which has to open the same files.
RUN curl -fsSL --retry 5 -o /tmp/blender.tar.xz https://download.blender.org/release/Blender5.3/blender-5.3.1-linux-x64.tar.xz \
    && echo "32949925325bb85ee4273ea4c05841aa7abad81c5549c1543409f6824bc182fe  /tmp/blender.tar.xz" | sha256sum -c - \
    && mkdir /opt/blender && tar -xJf /tmp/blender.tar.xz -C /opt/blender --strip-components=1 && rm /tmp/blender.tar.xz

# The same version as the web page in the Blender service's Dockerfile.
RUN curl -fsSL --retry 5 -o /opt/selkies.deb https://github.com/selkies-project/selkies/releases/download/2.3.1/selkies-2.3.1-amd64.deb \
    && echo "65573350b25c88141990a675d4208a0eabf11582328346b351929600388cca0d  /opt/selkies.deb" | sha256sum -c -

# ---------------------------------------------------------------------------- runtime
FROM debian:trixie-slim

# What Blender needs, then what brings its picture to the GPU. The driver itself comes from the host. Mesa is for a computer
# without one that works: it draws on the processor. libnvidia-egl-gbm1 is in Debian's contrib.
RUN sed -i 's/^Components: main$/Components: main contrib/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 xkb-data adwaita-icon-theme fonts-dejavu-core fonts-noto-cjk \
        libasound2t64 libdbus-1-3 libdecor-0-0 libdecor-0-plugin-1-cairo libice6 libncursesw6 libpulse0 libsm6 libuuid1 libwayland-client0 libwayland-cursor0 \
        libwayland-egl1 libx11-6 libxcursor1 libxext6 libxfixes3 libxi6 libxinerama1 libxkbcommon0 libxkbcommon-x11-0 libxrender1 libxt6t64 libxxf86vm1 \
        libegl1 libgbm1 libgl1 libgl1-mesa-dri libglx0 libglx-mesa0 libegl-mesa0 libopengl0 libvulkan1 mesa-vulkan-drivers \
        libdrm2 libx11-xcb1 libxcb1 libxcb-dri3-0 libxcb-present0 libnvidia-egl-gbm1 libnvidia-egl-wayland1 ocl-icd-libopencl1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=downloads /opt/selkies.deb /tmp/selkies.deb
RUN apt-get update && apt-get install -y --no-install-recommends /tmp/selkies.deb && rm -rf /tmp/selkies.deb /var/lib/apt/lists/*
COPY --from=downloads /opt/blender /opt/blender

# /run/blender: a volume with the sockets. /data: the open scene, and Blender's settings and add-ons.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /run/blender /data /run/user/1000 \
    && chown app:app /run/blender /data /run/user/1000 && chmod 700 /run/user/1000 \
    && ln -s /opt/blender/blender /usr/local/bin/blender

COPY desktop.py live.py session.py /app/
COPY desktop/entrypoint.sh /app/
# The window manager's settings, for Wayland and for X11. autostart is the program that it runs.
COPY desktop/autostart desktop/rc.xml /etc/xdg/labwc/
COPY desktop/autostart desktop/rc.xml /etc/xdg/openbox/

ENV PYTHONUNBUFFERED=1 \
    HOME=/home/app \
    XDG_RUNTIME_DIR=/run/user/1000 \
    BLENDER_USER_RESOURCES=/data/blender \
    __GL_SYNC_TO_VBLANK=0

# Selkies: only the one window and its picture. Everything else that could connect it with your computer is off, such as the
# clipboard, files, sound, printing and running commands, since a model's code could use it, too.
ENV SELKIES_WAYLAND=true \
    SELKIES_AUTO_GPU=true \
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
    SELKIES_UI_SHOW_SIDEBAR=false \
    SELKIES_UI_TITLE=Blender \
    SELKIES_ENABLE_CLIPBOARD=false \
    SELKIES_FILE_TRANSFERS=none \
    SELKIES_AUDIO_ENABLED=false \
    SELKIES_MICROPHONE_ENABLED=false \
    SELKIES_WEBCAM_ENABLED=false \
    SELKIES_GAMEPAD_ENABLED=false \
    SELKIES_PRINTING_ENABLED=false \
    SELKIES_COMMAND_ENABLED=false \
    SELKIES_ENABLE_SHARING=false \
    SELKIES_SECOND_SCREEN=false

WORKDIR /home/app

# If a library is missing, it is better to know now. A window can't be tested here.
RUN setpriv --reuid=1000 --regid=1000 --clear-groups env BLENDER_USER_RESOURCES=/tmp/try blender --background --factory-startup --python-exit-code 1 --python-expr "import bpy, sys; sys.path.insert(0, '/app'); import session" \
    && ! ldd /opt/blender/blender | grep "not found" \
    && selkies --version && rm -rf /tmp/try /tmp/blender-*

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD setpriv --reuid=1000 --regid=1000 --clear-groups python3 -c "import socket; [socket.socket(socket.AF_UNIX).connect(f'/run/blender/{name}.sock') for name in ('desktop', 'stream')]"

# It starts as root only to find out which group may use the GPU, and goes on as user 1000.
CMD ["sh", "/app/entrypoint.sh"]
