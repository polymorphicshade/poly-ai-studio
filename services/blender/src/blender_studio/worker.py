"""Blender, which runs in a container of its own (worker/). What a model wrote runs there, so nothing that comes back is trusted:
it is limited in size, and only ever stored or shown."""

from __future__ import annotations

import asyncio
import contextlib
import json
import struct
from typing import Any

MOST_JSON = 8 * 2**20
MOST_FILE = 2**30


class WorkerError(Exception):
    """Blender can't do it, for a reason that is in the message."""


class Gone(WorkerError):
    """This Blender doesn't exist any more, and neither does what was in it."""


class Closed(WorkerError):
    """There is no Blender to ask any more, and nothing will change that by itself."""


def added(answer: dict[str, Any]) -> list[str]:
    """The names of the objects that a file brought."""
    names = answer.get("added")
    return [str(n) for n in names] if isinstance(names, list) else []


class Session:
    """One Blender. ``ask`` one thing after the other."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer

    async def ask(self, op: str, data: bytes = b"", timeout: float = 120, **fields: Any) -> tuple[dict[str, Any], bytes]:
        try:
            async with asyncio.timeout(timeout):
                text = json.dumps({"op": op, **fields}).encode()
                self.writer.write(struct.pack(">II", len(text), len(data)) + text)
                self.writer.write(data)
                await self.writer.drain()
                lengths = struct.unpack(">II", await self.reader.readexactly(8))
                if lengths[0] > MOST_JSON or lengths[1] > MOST_FILE:
                    raise Gone("Blender's answer is too large")
                answer, file = json.loads(await self.reader.readexactly(lengths[0])), await self.reader.readexactly(lengths[1])
        except TimeoutError as e:
            raise Gone(f"It took longer than {timeout:g} seconds and was stopped") from e
        except (OSError, EOFError, ValueError) as e:
            raise Gone("Blender has crashed, or ran out of memory") from e
        if not isinstance(answer, dict):
            raise Gone("Blender gave an answer that makes no sense")
        if problem := answer.get("problem"):
            if answer.get("closed"):
                raise Closed(str(problem)[:2000])
            raise WorkerError(str(problem)[:2000])
        return answer, file

    def close(self) -> None:
        self.writer.close()


class Blender:
    def __init__(self, url: str, container: str = "blender-worker"):
        self.kind, _, self.place = url.partition("://")
        self.container = container

    async def connect(self) -> Session:
        try:
            if self.kind == "unix":
                return Session(*await asyncio.open_unix_connection(self.place))
            host, _, port = self.place.rpartition(":")
            return Session(*await asyncio.open_connection(host, int(port)))
        except (OSError, ValueError, AttributeError) as e:  # the last one: Windows has no such sockets
            raise Closed(f"Blender isn't running. To start it: docker compose up -d {self.container}") from e

    async def problem(self) -> str | None:
        """Why there is nothing to work with, if so."""
        try:
            (await self.connect()).close()
        except WorkerError as e:
            return str(e)
        return None


class Scene:
    """A scene that survives its Blender: ``blend`` always is the file after the last thing that worked."""

    live = False

    def __init__(self, blender: Blender, blend: bytes, timeout: float):
        self.blender, self.blend, self.timeout = blender, blend, timeout
        self.changed = False
        self._session: Session | None = None

    async def _open(self) -> Session:
        if self._session is None:
            session = await self.blender.connect()
            try:
                await session.ask("open", self.blend, self.timeout)
            except BaseException:
                session.close()
                raise
            self._session = session
        return self._session

    async def ask(self, op: str, data: bytes = b"", timeout: float | None = None, **fields: Any) -> tuple[dict[str, Any], bytes]:
        session = await self._open()
        try:
            return await session.ask(op, data, timeout or self.timeout, **fields)
        except (Gone, asyncio.CancelledError):  # it may still be busy, or answer later
            self.close()
            raise

    async def _keep(self) -> None:
        self.blend = (await self.ask("save"))[1]
        self.changed = True

    async def current(self) -> bytes:
        return self.blend

    async def copied(self, op: str, timeout: float | None = None, **fields: Any) -> tuple[dict[str, Any], bytes]:
        return await self.ask(op, timeout=timeout, **fields)

    async def stored(self, version: str) -> None:
        """``blend`` is a version now, which matters only to a LiveScene."""

    async def replace(self, blend: bytes) -> None:
        """Goes on with another scene."""
        self.blend = blend
        if self._session:
            await self.ask("open", blend)

    async def python(self, code: str, title: str = "") -> dict[str, Any]:
        """Failing is an answer, too: the scene then is what it was."""
        try:
            answer = (await self.ask("python", code=code))[0]
            if answer.get("ok") and answer.get("changed"):
                await self._keep()
            return answer
        except Gone as e:
            return {"ok": False, "output": "", "error": str(e)}

    async def add(self, kind: str, data: bytes) -> list[str]:
        """Puts a file into the scene, and returns the names of its objects. A .blend takes the place of the scene, so all of them are its."""
        names: list[str] = []
        if kind == "blend":
            self.close()
            self.blend = data
        else:
            names = added((await self.ask("add", data, format=kind))[0])
        await self._keep()  # a .blend of an older version is stored as one of this version
        return names

    def close(self) -> None:
        if self._session:
            with contextlib.suppress(OSError):
                self._session.close()
            self._session = None
