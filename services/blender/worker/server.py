"""Waits for the Blender service, and gives each of its connections a Blender of its own (session.py).

It only passes bytes on, and ends the Blender when the connection ends: that way, code that never finishes can be stopped."""

import argparse
import asyncio
import contextlib
import os
import sys
from pathlib import Path

SESSION = Path(__file__).with_name("session.py")
CHUNK = 1 << 18


async def pump(reader, writer) -> None:
    with contextlib.suppress(OSError):
        while data := await reader.read(CHUNK):
            writer.write(data)
            await writer.drain()


async def connection(reader, writer) -> None:
    child = await asyncio.create_subprocess_exec(sys.executable, "-u", str(SESSION), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    tasks = [asyncio.create_task(pump(reader, child.stdin)), asyncio.create_task(pump(child.stdout, writer))]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.wait(tasks)
        with contextlib.suppress(ProcessLookupError):
            child.kill()
        await child.wait()
        with contextlib.suppress(OSError):
            writer.close()
            await writer.wait_closed()


async def serve(address: str) -> None:
    kind, _, place = address.partition("://")
    if kind == "unix":
        with contextlib.suppress(FileNotFoundError):
            os.unlink(place)
        server = await asyncio.start_unix_server(connection, place, limit=CHUNK)
        os.chmod(place, 0o600)
    else:
        host, _, port = place.rpartition(":")
        server = await asyncio.start_server(connection, host, int(port), limit=CHUNK)
        print(f"listening on {server.sockets[0].getsockname()[1]}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", default="unix:///run/blender/blender.sock", help="or tcp://127.0.0.1:0, for tests")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve(parser.parse_args().listen))
