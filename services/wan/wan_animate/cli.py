"""The wan command."""

from __future__ import annotations

import argparse
import logging
import tempfile
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    from .models import OFFLOAD_MODES
    from .variants import DEFAULT_VARIANT

    parser = argparse.ArgumentParser(prog="wan", description="Wan2.2-Animate")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to allow other machines (default: %(default)s)")
    serve.add_argument("--port", type=int, default=7860)
    serve.add_argument("--outputs", default="outputs", help="folder for the videos")
    serve.add_argument("--motions", default="motions", help="folder of the motion library")
    serve.add_argument("--variant", default=DEFAULT_VARIANT, help="the model to use unless a request chooses one (default: %(default)s)")
    serve.add_argument("--offload", choices=OFFLOAD_MODES, default="auto", help="none: the whole model stays on the GPU. model: only the part in use")
    serve.add_argument("--preload", action="store_true", help="load the model right away")
    download = commands.add_parser("download", help="download a model beforehand, with everything it needs")
    download.add_argument("variant", nargs="?", default=DEFAULT_VARIANT)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.command == "download":
        from . import dwpose, loras, models
        from .variants import get_variant

        models.download(get_variant(args.variant), print)
        dwpose.download(print)
        for addon in loras.ADDONS.values():
            loras.download(addon, print)
        return 0

    import uvicorn

    from .api import create_app
    from .engine import Engine, Hooks

    engine = Engine(args.variant, args.offload)
    if args.preload:
        engine.load(None, Hooks(Path(tempfile.gettempdir()), status=print))
    uvicorn.run(create_app(engine, args.outputs, args.motions), host=args.host, port=args.port, timeout_graceful_shutdown=5)
    return 0
