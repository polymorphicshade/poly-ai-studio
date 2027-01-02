"""Starts and ends the browser that people see, and lets the browser service reach its DevTools. Both over sockets in a folder that only the two containers have.

There is one at most. It starts when somebody opens it, or a model is asked for something, and ends when nobody needs it. Tabs, logins and add-ons are in its
profile, so the next one goes on where it was."""

import asyncio
import contextlib
import json
import os
import shutil
import signal
import sys
from pathlib import Path

PORT = 9222          # of the DevTools, on this container's own address only
TO_START = 60        # seconds
TO_STOP = 15
FLAGS = (
    f"--remote-debugging-port={PORT}",
    "--remote-debugging-address=127.0.0.1",
    "--restore-last-session",
    "--hide-crash-restore-bubble",
    "--no-default-browser-check",
    "--password-store=basic",       # there is no keyring here
    "--start-maximized",
    "--disable-gpu",                # the picture is drawn on the processor, and so is WebGL
    "--enable-unsafe-swiftshader",
)
SANDBOX = ("The browser can't start, because its sandbox doesn't work on this system. It keeps web pages away from the rest of the browser. Either allow user namespaces on the host "
           "(on Ubuntu: sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0), or set BROWSER_SANDBOX=0 in .env to go without it")


class Problem(Exception):
    pass


class Browser:
    def __init__(self, command: list[str], profile: Path, sandbox: bool, port: int = PORT):
        self.command, self.profile, self.sandbox, self.port = command, profile, sandbox, port
        self.process: asyncio.subprocess.Process | None = None
        self.turn = asyncio.Lock()

    @property
    def runs(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def state(self) -> dict:
        return {"running": self.runs and not self.turn.locked(), "starting": self.turn.locked()}

    async def start(self) -> None:
        async with self.turn:
            if self.runs:
                return
            flags = list(FLAGS)
            if not self.sandbox:
                flags.append("--no-sandbox")
            elif not await self._sandboxed():
                raise Problem(SANDBOX)
            self.profile.mkdir(parents=True, exist_ok=True)
            for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):  # from a container that is gone: there is no other browser
                (self.profile / name).unlink(missing_ok=True)
            flags.append(f"--ozone-platform={'wayland' if os.environ.get('WAYLAND_DISPLAY') else 'x11'}")
            self.process = process = await asyncio.create_subprocess_exec(*self.command, f"--user-data-dir={self.profile}", *flags, stdin=asyncio.subprocess.DEVNULL)
            for _ in range(TO_START * 5):
                if process.returncode is not None:
                    break
                with contextlib.suppress(OSError):
                    _, writer = await asyncio.open_connection("127.0.0.1", self.port)
                    writer.close()
                    return
                await asyncio.sleep(0.2)
            await self._end()
            raise Problem("The browser doesn't start. Its log says why: docker compose logs browser-chromium")

    async def stop(self) -> None:
        async with self.turn:
            await self._end()

    async def _end(self) -> None:
        """Asks it first, so that it stores its tabs."""
        if not self.runs:
            return
        self.process.terminate()
        try:
            await asyncio.wait_for(self.process.wait(), TO_STOP)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
            await self.process.wait()

    async def _sandboxed(self) -> bool:
        """Whether programs here can make the namespaces that the sandbox is made of."""
        if not shutil.which("unshare"):
            return True
        test = await asyncio.create_subprocess_exec("unshare", "--user", "--map-root-user", "--pid", "--net", "--fork", "true", stderr=asyncio.subprocess.DEVNULL)
        return await test.wait() == 0

    # ------------------------------------------------------------------ the two sockets

    async def control(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """A line with a request, and a line with the answer."""
        with contextlib.suppress(OSError, ValueError):
            op, answer = json.loads(await reader.readline()).get("op"), {}
            try:
                if op == "start":
                    await self.start()
                elif op == "stop":
                    await self.stop()
            except Problem as e:
                answer["problem"] = str(e)
            writer.write(json.dumps(self.state() | answer).encode() + b"\n")
            await writer.drain()
        writer.close()

    async def devtools(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Passes everything on, in both directions."""
        try:
            there = await asyncio.open_connection("127.0.0.1", self.port)
        except OSError:
            writer.close()
            return
        try:
            _, others = await asyncio.wait({asyncio.create_task(pour(reader, there[1])), asyncio.create_task(pour(there[0], writer))}, return_when=asyncio.FIRST_COMPLETED)
            for task in others:
                task.cancel()
        finally:
            there[1].close()
            writer.close()


async def pour(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        while data := await reader.read(1 << 18):
            writer.write(data)
            await writer.drain()


async def serve(folder: Path, browser: Browser) -> None:
    servers = []  # they end when nobody holds them
    for name, answer in (("devtools", browser.devtools), ("control", browser.control)):
        place = folder / f"{name}.sock"
        place.unlink(missing_ok=True)
        servers.append(await asyncio.start_unix_server(answer, str(place)))
        place.chmod(0o600)
    over = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, over.set)
    try:
        await over.wait()
    finally:
        await browser.stop()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve(Path("/run/browser"), Browser(["helium"], Path("/data/profile"), os.environ.get("BROWSER_SANDBOX", "1").strip().lower() not in ("0", "false", "no", "off"))))
    sys.exit(0)
