"""Starts the gateway: every web server in one process, because they share the turns on the GPU."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import uvicorn

from .app import create_app, create_embed_app, create_inner_app
from .files import Files
from .hub import Hub
from .preferences import Preferences
from .providers import Providers
from .services import Embed, load_services
from .studio import Studio

log = logging.getLogger("uvicorn.error")
OFF = {"0", "false", "no", "off", ""}


@dataclass(frozen=True)
class Settings:
    host: str
    services_dir: Path
    web_dir: Path
    tls_dir: Path
    settings_file: Path         # what is changed in the web UI
    jobs_dir: Path              # jobs that wait, and what came of the others
    outputs_dir: Path           # the services' results, a folder for each
    models_dir: Path            # the models, a folder for each service, and those for your own
    keep_audio: bool
    auth: str                   # "user:password", empty for none
    free_gpu: bool              # unless changed in the web UI
    https: bool
    tls_names: list[str]
    # Where this process listens. In Docker, docker-compose.yml decides which ports these get on the host.
    port: int
    https_port: int
    lease_port: int
    env: Mapping[str, str]      # which also has the ports of the services' own web UIs

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        def get(name: str, default: str = "") -> str:
            return (env.get(name) or "").strip() or default

        auth = get("AUTH")
        if auth and not all(auth.partition(":")[::2]):
            raise SystemExit("AUTH must be user:password")
        root = Path(__file__).resolve().parents[3]
        return cls(
            host=get("GATEWAY_HOST", "127.0.0.1"),
            services_dir=Path(get("SERVICES_DIR", str(root / "services"))),
            web_dir=Path(get("WEB_DIR", str(root / "dist"))),
            tls_dir=Path(get("TLS_DIR", str(root / "data" / "tls"))),
            settings_file=Path(get("SETTINGS_FILE", str(root / "data" / "config" / "gateway" / "settings.json"))),
            jobs_dir=Path(get("JOBS_DIR", str(root / "data" / "config" / "gateway" / "jobs"))),
            outputs_dir=Path(get("OUTPUTS_DIR", str(root / "data" / "outputs"))), models_dir=Path(get("MODELS_DIR", str(root / "data" / "models"))),
            keep_audio=get("KEEP_AUDIO", "1").lower() not in OFF,
            auth=auth, free_gpu=get("FREE_GPU", "1").lower() not in OFF, https=get("HTTPS", "0").lower() not in OFF,
            tls_names=[n.strip() for n in get("TLS_SAN").split(",") if n.strip()],
            port=int(get("GATEWAY_PORT", "8080")), https_port=int(get("GATEWAY_HTTPS_PORT", "8443")),
            lease_port=int(get("GATEWAY_LEASE_PORT", "8090")), env=env,
        )

    def ports(self, embed: Embed) -> tuple[int, int]:
        """Where this process has a service's own web UI: http and https."""
        return self._number(f"GATEWAY_{embed.setting}_PORT", embed.port), self._number(f"GATEWAY_{embed.setting}_HTTPS_PORT", embed.https_port)

    def public(self, embed: Embed) -> dict[str, Any]:
        """Where browsers find it."""
        port, https_port = self.ports(embed)
        return {"port": self._number(f"{embed.setting}_PORT", port), "https_port": self._number(f"{embed.setting}_HTTPS_PORT", https_port),
                "url": (self.env.get(f"{embed.setting}_URL") or "").strip() or None}

    def _number(self, name: str, default: int) -> int:
        return int((self.env.get(name) or "").strip() or default)


class Server(uvicorn.Server):
    """One of several servers in this process, so ``serve`` handles the signals instead."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


async def serve(settings: Settings) -> None:
    hub = Hub(load_services(settings.services_dir))
    preferences = Preferences(settings.settings_file, settings.auth, settings.free_gpu)
    providers = Providers(preferences)
    embedded = [s for s in hub.services.values() if s.embed]
    ui = create_app(hub, settings.web_dir, preferences, {s.id: settings.public(s.embed) for s in embedded}, settings.outputs_dir, settings.keep_audio, settings.jobs_dir, providers,
                    settings.models_dir)
    apps = [(ui, settings.port, settings.https_port)]
    apps += [(create_embed_app(hub, s, preferences), *settings.ports(s.embed)) for s in embedded]

    # Browser tabs hold connections open, so don't wait for them on the way out. The size: Gradio sends images over a websocket.
    common = {"host": settings.host, "lifespan": "off", "timeout_graceful_shutdown": 3, "ws_max_size": 1024**3, "ws_ping_interval": None,
              "ws_per_message_deflate": False,  # Blender's picture is compressed already
              "log_level": "info", "access_log": False, "server_header": False}
    configs = [uvicorn.Config(app, port=port, **common) for app, port, _ in apps]
    if settings.https:
        from .tls import certificate

        cert, key = certificate(settings.tls_dir, settings.tls_names)
        configs += [uvicorn.Config(app, port=port, ssl_certfile=str(cert), ssl_keyfile=str(key), **common) for app, _, port in apps]
    studio = Studio(hub, ui.state.jobs, Files(settings.outputs_dir, hub.services))
    configs.append(uvicorn.Config(create_inner_app(hub, preferences, providers, studio, ui.state.jobs), port=settings.lease_port, **common))

    servers = [Server(config) for config in configs]

    def stop(*_):
        for server in servers:
            server.should_exit = True

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    tasks = [asyncio.create_task(server.serve()) for server in servers]
    await ui.state.jobs.start()
    try:
        # A server that can't start (its port is taken) ends the others: half a gateway only confuses.
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        stop()
        await asyncio.gather(*tasks)
    finally:
        await ui.state.jobs.close()
        await providers.client.aclose()
        await hub.close()


def main() -> None:
    asyncio.run(serve(Settings.from_env()))


if __name__ == "__main__":
    main()
