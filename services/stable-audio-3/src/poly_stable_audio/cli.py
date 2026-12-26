"""Command line: ``stable-audio serve`` runs the REST API, ``stable-audio openapi`` prints its description."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Optional


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stable-audio", description="Sound effects and music with Stable Audio 3.")
    parser.add_argument("--backend", choices=["stable-audio", "mock"], help="mock makes placeholder tones without a GPU (default: stable-audio).")
    parser.add_argument("--device", help="cuda or cpu (default: auto).")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    p = sub.add_parser("serve", help="Run the REST API.")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    sub.add_parser("openapi", help="Print the description of the REST API (what openapi.json holds).")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.backend:
        os.environ["STABLE_AUDIO_BACKEND"] = args.backend
    if args.device:
        os.environ["STABLE_AUDIO_DEVICE"] = args.device
    from .api import create_app

    if args.command == "openapi":
        sys.stdout.write(json.dumps(create_app().openapi(), indent=2) + "\n")
        return 0
    import uvicorn

    from .backends import BackendError
    from .engine import get_engine

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        engine = get_engine()
    except (BackendError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Stable Audio 3 on http://{args.host}:{args.port}  (API docs: /docs, backend: {engine.backend.name})", file=sys.stderr)
    uvicorn.run(create_app(engine), host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
