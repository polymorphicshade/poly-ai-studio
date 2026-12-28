"""Waits for the Godot service, and does one job after the other: job.py, in a folder that is gone afterwards.

A connection is one job: a request, which is JSON and a file, and an answer of the same kind. Each begins with two lengths, >IQ.
When the connection ends, so does the job."""

import argparse
import asyncio
import contextlib
import json
import os
import shutil
import signal
import struct
import sys
import tempfile
from pathlib import Path

JOB = Path(__file__).with_name("job.py")
CHUNK = 1 << 20
LENGTHS = struct.Struct(">IQ")


async def receive(reader, size: int, file: Path) -> None:
    with open(file, "wb") as f:
        while size:
            data = await reader.read(min(size, CHUNK))
            if not data:
                raise EOFError
            f.write(data)
            size -= len(data)


async def answer(writer, said: dict, file: Path | None = None) -> None:
    text = json.dumps(said).encode()
    writer.write(LENGTHS.pack(len(text), file.stat().st_size if file else 0) + text)
    await writer.drain()
    if file:
        with open(file, "rb") as f:
            while data := f.read(CHUNK):
                writer.write(data)
                await writer.drain()


def clean_up() -> None:
    """Ends everything that a game has left running. In the container this is process 1, and there is nothing else."""
    if os.getpid() == 1:
        with contextlib.suppress(ProcessLookupError):
            os.kill(-1, signal.SIGKILL)
        with contextlib.suppress(ChildProcessError):
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass


async def do(reader, writer, lengths: tuple[int, int]) -> None:
    folder = Path(tempfile.mkdtemp(prefix="job-"))
    child = gone = done = None
    try:
        (folder / "request.json").write_bytes(await reader.readexactly(lengths[0]))
        await receive(reader, lengths[1], folder / "game.tar")
        child = await asyncio.create_subprocess_exec(sys.executable, str(JOB), str(folder), stdin=asyncio.subprocess.DEVNULL, start_new_session=True)
        done, gone = asyncio.create_task(child.wait()), asyncio.create_task(reader.read(1))
        await asyncio.wait({done, gone}, return_when=asyncio.FIRST_COMPLETED)
        if not done.done():
            return  # nobody is waiting for it any more
        try:
            said = json.loads((folder / "answer.json").read_text("utf-8"))
        except (OSError, ValueError):
            said = {"problem": "Godot has crashed, or ran out of memory"}
        file = folder / "result"
        await answer(writer, said, file if file.is_file() and not file.is_symlink() else None)
    finally:
        if child and child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            await child.wait()
        for task in (done, gone):
            if task:
                task.cancel()
        clean_up()
        shutil.rmtree(folder, ignore_errors=True)


async def serve(address: str) -> None:
    turn = asyncio.Lock()

    async def connection(reader, writer) -> None:
        with contextlib.suppress(OSError, EOFError):  # one that only looks whether somebody is here says nothing
            lengths = LENGTHS.unpack(await reader.readexactly(LENGTHS.size))
            async with turn:
                await do(reader, writer, lengths)
        with contextlib.suppress(OSError):
            writer.close()
            await writer.wait_closed()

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
    parser.add_argument("--listen", default="unix:///run/godot/godot.sock", help="or tcp://127.0.0.1:0, for tests")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve(parser.parse_args().listen))
