"""Keeps the Blender that people see, and passes the requests of the Blender service on to live.py inside it.

There is one at most. It starts when a project is opened in it, and ends when somebody closes it, so that it takes no memory of the GPU
when nobody needs it. If it ends by itself, or has to be stopped, the scene is still there as the file that live.py has written last."""

import argparse
import asyncio
import contextlib
import json
import os
import struct
import sys
import time
from pathlib import Path

LIVE = Path(__file__).with_name("live.py")
TO_START = 120       # seconds
TO_STOP_CODE = 5
TO_ANSWER = 2        # after that, Blender counts as busy


class Problem(Exception):
    pass


class Closed(Problem):
    """There is no Blender to ask."""


async def read(reader) -> tuple[dict, bytes]:
    lengths = struct.unpack(">II", await reader.readexactly(8))
    return json.loads(await reader.readexactly(lengths[0])), await reader.readexactly(lengths[1])


async def write(writer, message: dict, data: bytes = b"") -> None:
    text = json.dumps(message).encode()
    writer.write(struct.pack(">II", len(text), len(data)) + text)
    writer.write(data)
    await writer.drain()


class Window:
    def __init__(self, command: list[str], scenes: Path):
        self.command, self.scenes = command, scenes
        self.process = self.streams = None
        self.turn, self.starting = asyncio.Lock(), asyncio.Lock()
        self.last: dict = {}
        self.stopping = False
        self.crashes: list[float] = []

    @property
    def runs(self) -> bool:
        return self.process is not None and self.streams is not None

    def notes(self) -> dict:
        """What live.py wrote about the scene that it had open."""
        try:
            return json.loads((self.scenes / "open.json").read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    async def start(self, resume: bool = False) -> None:
        async with self.starting:
            if self.runs:
                return
            self.scenes.mkdir(parents=True, exist_ok=True)
            connected: asyncio.Future = asyncio.get_running_loop().create_future()

            async def hello(reader, writer):
                if connected.done():
                    writer.close()
                else:
                    connected.set_result((reader, writer))

            server = await asyncio.start_server(hello, "127.0.0.1", 0)
            env = os.environ | {"BLENDER_LIVE": f"127.0.0.1:{server.sockets[0].getsockname()[1]}", "BLENDER_SCENES": str(self.scenes)} | ({"BLENDER_RESUME": "1"} if resume else {})
            process = await asyncio.create_subprocess_exec(*self.command, "--disable-autoexec", "--offline-mode", "--python-exit-code", "1", "--python", str(LIVE), env=env)
            ended = asyncio.create_task(process.wait())
            try:
                await asyncio.wait({connected, ended}, timeout=TO_START, return_when=asyncio.FIRST_COMPLETED)
                if not connected.done():
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
                    raise Problem("Blender doesn't start. Its log says why: docker compose logs blender-desktop")
            finally:
                server.close()
            self.process, self.streams, self.last, self.stopping = process, connected.result(), {}, False
            asyncio.create_task(self.watch(process, ended))

    async def watch(self, process, ended) -> None:
        code = await ended
        if self.process is process:
            self.streams[1].close()
            self.process = self.streams = None
        # Whoever closes the window wants it closed. Otherwise it was a crash, or code that couldn't be stopped.
        now = time.monotonic()
        self.crashes = [t for t in self.crashes if now - t < 300]
        if code and not self.stopping and len(self.crashes) < 3:  # more often than that, it's the scene
            self.crashes.append(now)
            print(f"Blender ended with {code} and is started again", flush=True)
            with contextlib.suppress(Problem):
                await self.start(resume=True)

    async def kill(self) -> None:
        if self.process:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
            while self.runs:
                await asyncio.sleep(0.05)

    async def ask(self, request: dict, data: bytes = b"") -> tuple[dict, bytes]:
        """One after the other. Never cancel it: the answer comes in any case."""
        async with self.turn:
            if not self.runs:
                raise Closed("Blender isn't open")
            reader, writer = self.streams
            try:
                await write(writer, request, data)
                answer, file = await read(reader)
            except (OSError, EOFError) as e:
                raise Closed("Blender was closed, or has crashed") from e
            if request["op"] == "status":
                self.last = answer
            elif request["op"] == "open" and "problem" not in answer:
                self.last = {"project": request["project"], "version": request["version"], "touched": False, "asked": 0}
            return answer, file

    async def interrupt(self, work: asyncio.Task) -> None:
        """Ends code that takes too long, or isn't wanted any more."""
        with contextlib.suppress(OSError, TypeError):
            await write(self.streams[1], {"op": "interrupt"})
        if not (await asyncio.wait({work}, timeout=TO_STOP_CODE))[0]:
            await self.kill()
            await self.start(resume=True)

    # ------------------------------------------------------------------ requests

    async def answer(self, request: dict, data: bytes, gone: asyncio.Task) -> tuple[dict, bytes]:
        op = request["op"]
        if op == "status":
            if not self.runs:
                return {**self.notes(), "running": False, "starting": self.starting.locked()}, b""
            process, work = self.process, asyncio.create_task(self.ask(request))
            work.add_done_callback(lambda t: t.exception())
            if (await asyncio.wait({work}, timeout=TO_ANSWER))[0]:
                try:
                    return {**work.result()[0], "running": True}, b""
                except Closed:
                    await self.over(process)
                    return {**self.notes(), "running": False, "starting": self.starting.locked()}, b""
            return {**self.last, "running": True, "busy": True}, b""
        if op == "close":  # whoever asks for it has the scene as a version, or doesn't want it
            self.stopping = True
            await self.kill()
            for file in self.scenes.glob("*"):
                if file.suffix == ".json" or ".blend" in file.name:
                    file.unlink(missing_ok=True)
            return {}, b""
        if op == "open":
            await self.start()
        elif not self.runs and not self.starting.locked():
            return self.without(request)
        if self.starting.locked():
            await self.start(resume=True)  # waits until it has
        work = asyncio.create_task(self.patient(request, data) if op != "python" else self.python(request, data))
        work.add_done_callback(lambda t: t.exception())
        await asyncio.wait({work, gone}, return_when=asyncio.FIRST_COMPLETED)
        if not work.done():
            if op == "python":
                await self.interrupt(work)
            raise ConnectionError
        return work.result()

    async def over(self, process) -> None:
        """Waits until watch() has seen that Blender has ended. By then, it is being started again, if it is at all."""
        end = time.monotonic() + 15
        while process and self.process is process and time.monotonic() < end:
            await asyncio.sleep(0.05)

    async def python(self, request: dict, data: bytes) -> tuple[dict, bytes]:
        """Never twice: it may be the reason why Blender has ended."""
        process = self.process
        try:
            return await self.ask(request, data)
        except Closed:
            await self.over(process)
            if not self.starting.locked() and not self.runs:
                raise
            await self.start(resume=True)
            raise Problem("Blender crashed while this ran, and was started again. The scene is as it was before") from None

    async def patient(self, request: dict, data: bytes) -> tuple[dict, bytes]:
        """Asks again if Blender had to be started again in the meantime."""
        process = self.process
        try:
            return await self.ask(request, data)
        except Closed:
            await self.over(process)
            if not self.starting.locked() and not self.runs:
                raise
            await self.start(resume=True)
            return await self.ask(request, data)

    def without(self, request: dict) -> tuple[dict, bytes]:
        """What can be done after Blender has ended."""
        notes = self.notes()
        if request["op"] == "save" and notes:
            with contextlib.suppress(OSError):
                return {"edits": 0, "same": False}, Path(notes["file"]).read_bytes()
        if request["op"] == "versioned" and notes:
            (self.scenes / "open.json").write_text(json.dumps(notes | {"version": request["version"], "touched": False}), "utf-8")
            return {}, b""
        raise Closed("Blender isn't open")

    async def connection(self, reader, writer) -> None:
        gone = None
        try:
            while True:
                request, data = await read(reader)
                gone = asyncio.create_task(reader.read(1))  # nothing comes before the answer, unless the connection ends
                try:
                    answer, file = await self.answer(request, data, gone)
                except Problem as e:
                    answer, file = {"problem": str(e), "closed": isinstance(e, Closed)}, b""
                gone.cancel()
                await asyncio.wait({gone})
                await write(writer, answer, file)
        except (OSError, EOFError):
            pass
        finally:
            if gone:
                gone.cancel()
            writer.close()


async def serve(address: str, window: Window) -> None:
    kind, _, place = address.partition("://")
    if kind == "unix":
        with contextlib.suppress(FileNotFoundError):
            os.unlink(place)
        server = await asyncio.start_unix_server(window.connection, place, limit=1 << 18)
        os.chmod(place, 0o600)
    else:
        host, _, port = place.rpartition(":")
        server = await asyncio.start_server(window.connection, host, int(port), limit=1 << 18)
        print(f"listening on {server.sockets[0].getsockname()[1]}", flush=True)
    try:
        async with server:
            await server.serve_forever()
    finally:
        window.stopping = True
        await window.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", default="unix:///run/blender/desktop.sock", help="or tcp://127.0.0.1:0, for tests")
    parser.add_argument("--scenes", type=Path, default=Path("/data/scenes"), help="a folder for the open scene")
    parser.add_argument("blender", nargs="*", default=["blender"], help="the command that starts Blender")
    args = parser.parse_args()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve(args.listen, Window(args.blender, args.scenes)))
    sys.exit(0)
