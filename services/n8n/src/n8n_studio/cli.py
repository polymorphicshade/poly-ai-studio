"""The n8n-studio command."""

from __future__ import annotations

import argparse

from .config import Settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="n8n-studio", description="Lets a model and other programs work in n8n. GATEWAY_URL says where AI Studio is, and N8N_SERVER_URL where n8n is.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to allow other machines (default: %(default)s)")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(Settings.from_env()), host=args.host, port=args.port, timeout_graceful_shutdown=5)
