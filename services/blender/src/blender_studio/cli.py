"""The blender-studio command."""

from __future__ import annotations

import argparse

from .config import Settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="blender-studio", description="Builds 3D scenes in Blender from descriptions. GATEWAY_URL says where AI Studio is.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to allow other machines (default: %(default)s)")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(Settings.from_env()), host=args.host, port=args.port, timeout_graceful_shutdown=5,
                ws_max_size=2**30, ws_ping_interval=None, ws_per_message_deflate=False)  # the picture of Blender is compressed already
