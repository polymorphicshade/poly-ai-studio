"""The edit command."""

from __future__ import annotations

import argparse
import logging

from .config import Settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="edit", description="A simple video editor, in which any clip can be changed with words. GATEWAY_URL says where AI Studio is.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to allow other machines (default: %(default)s)")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--mock", action="store_true", help="a stand-in for the model, which needs no GPU")
    download = commands.add_parser("download", help="download a model beforehand, with everything it needs")
    download.add_argument("quality", nargs="?", default="fast", choices=("draft", "fast", "best"), help="(default: %(default)s)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env(mock=getattr(args, "mock", False))

    if args.command == "download":
        from .weights import QUALITIES, fetch, files_of

        for file in files_of(QUALITIES[args.quality], settings.variant):
            fetch(file, print)
        return

    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(settings), host=args.host, port=args.port, timeout_graceful_shutdown=5)
