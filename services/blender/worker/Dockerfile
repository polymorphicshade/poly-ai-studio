# Blender without a window, for code that a model wrote. docker-compose.yml gives it no network and no folders: all it has is a
# socket, over which the Blender service sends scenes and gets them back.
FROM python:3.13-slim-bookworm

# What Blender's libraries are linked to. It opens no window, but it doesn't load without them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libegl1 libgl1 libglx0 libgomp1 libice6 libopengl0 libsm6 libx11-6 libxext6 libxfixes3 libxi6 libxkbcommon0 libxrender1 libxt6 \
    && rm -rf /var/lib/apt/lists/*

# Blender as a Python module. Its version belongs to the Python version above, to what agent.py tells the models, and to the Blender in
# desktop.Dockerfile.
RUN pip install --no-cache-dir bpy==5.3.1

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /run/blender \
    && chown app:app /run/blender

COPY server.py session.py /app/
ENV PYTHONUNBUFFERED=1

USER app
WORKDIR /home/app

# If something is missing, it is better to know now: this renders a picture.
RUN python -c "import bpy; s = bpy.context.scene; s.render.engine = 'CYCLES'; s.cycles.samples = 1; s.render.resolution_percentage = 5; s.render.filepath = '/tmp/try.png'; bpy.ops.render.render(write_still=True)" \
    && test -s /tmp/try.png && rm /tmp/try.png

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import socket; s = socket.socket(socket.AF_UNIX); s.settimeout(4); s.connect('/run/blender/blender.sock')"

CMD ["python", "/app/server.py", "--listen", "unix:///run/blender/blender.sock"]
