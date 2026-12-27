"""The assistant command."""

from __future__ import annotations

import argparse
from typing import Optional

from .config import Settings


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="assistant", description="Assistants with a character of their own. GATEWAY_URL says where AI Studio is.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to allow other machines (default: %(default)s)")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(Settings.from_env()), host=args.host, port=args.port, timeout_graceful_shutdown=5)
