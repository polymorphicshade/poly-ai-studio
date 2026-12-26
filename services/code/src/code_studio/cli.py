"""The code command."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal

from .config import Settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="code", description="Runs coding agents in containers. DOCKER_HOST says where Docker is, GATEWAY_URL where AI Studio is.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API, and the way to the models for the agents")
    serve.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to allow other machines (default: %(default)s)")
    serve.add_argument("--port", type=int, default=8000, help="the API")
    serve.add_argument("--relay-port", type=int, default=8001, help="models, for the agents")
    args = parser.parse_args(argv)
    asyncio.run(run(args.host, args.port, args.relay_port))


async def run(host: str, port: int, relay_port: int) -> None:
    import uvicorn

    from .app import create_app
    from .docker import Docker
    from .instances import Instances
    from .relay import create_relay

    class Server(uvicorn.Server):
        """One of two, so the signals are handled here instead."""

        @contextlib.contextmanager
        def capture_signals(self):
            yield

    settings = Settings.from_env()
    instances = Instances(settings, Docker(settings.docker_host))
    # Terminals stay open, so don't wait for them on the way out.
    common = {"host": host, "timeout_graceful_shutdown": 3, "ws_ping_interval": None}
    servers = [Server(uvicorn.Config(create_app(settings, instances), port=port, **common)),
               Server(uvicorn.Config(create_relay(settings, instances), port=relay_port, **common))]

    def stop(*_) -> None:
        for server in servers:
            server.should_exit = True

    for name in ("SIGINT", "SIGTERM"):
        signal.signal(getattr(signal, name), stop)
    tasks = [asyncio.create_task(server.serve()) for server in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    stop()
    await asyncio.gather(*tasks)
