"""Godot, which runs in a container of its own (worker/). What a model wrote runs there, so nothing that comes back is trusted:
it is limited in size, and only ever stored or sent to browsers that keep it apart."""

from __future__ import annotations

import asyncio
import contextlib
import json
import struct
from pathlib import Path
from typing import Any

LENGTHS = struct.Struct(">IQ")
MOST_JSON, MOST_FILE = 8 * 2**20, 4 * 2**30
CHUNK = 2**20


class WorkerError(Exception):
    """Godot can't do it, for a reason that is in the message. ``log`` is what it said."""

    def __init__(self, message: str, log: str = ""):
        super().__init__(message)
        self.log = log


class Godot:
    def __init__(self, url: str):
        self.kind, _, self.place = url.partition("://")

    async def _connect(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        try:
            if self.kind == "unix":
                return await asyncio.open_unix_connection(self.place, limit=CHUNK)
            host, _, port = self.place.rpartition(":")
            return await asyncio.open_connection(host, int(port), limit=CHUNK)
        except (OSError, ValueError, AttributeError) as e:  # the last one: Windows has no such sockets
            raise WorkerError("Godot isn't running. To start it: docker compose up -d godot-worker") from e

    async def problem(self) -> str | None:
        """Why nothing can be exported, if so."""
        try:
            _, writer = await self._connect()
            writer.close()
        except WorkerError as e:
            return str(e)
        return None

    async def ask(self, op: str, game: Path, result: Path, timeout: float, **fields: Any) -> dict[str, Any]:
        """``game``: a TAR with the files of the game. What comes back is written to ``result``."""
        reader, writer = await self._connect()
        try:
            async with asyncio.timeout(timeout * 3 + 60):  # importing and exporting have a limit each, in there
                text = json.dumps({"op": op, "seconds": timeout, **fields}).encode()
                writer.write(LENGTHS.pack(len(text), game.stat().st_size) + text)
                with open(game, "rb") as f:
                    while data := f.read(CHUNK):
                        writer.write(data)
                        await writer.drain()
                size, rest = LENGTHS.unpack(await reader.readexactly(LENGTHS.size))
                if size > MOST_JSON or rest > MOST_FILE:
                    raise WorkerError("Godot's answer is too large")
                answer = json.loads(await reader.readexactly(size))
                with open(result, "wb") as f:
                    while rest:
                        data = await reader.read(min(rest, CHUNK))
                        if not data:
                            raise EOFError
                        f.write(data)
                        rest -= len(data)
        except TimeoutError as e:
            raise WorkerError("It took too long and was stopped") from e
        except (OSError, EOFError, ValueError) as e:
            raise WorkerError("Godot has crashed, or ran out of memory") from e
        finally:
            with contextlib.suppress(OSError):
                writer.close()
        if not isinstance(answer, dict):
            raise WorkerError("Godot gave an answer that makes no sense")
        if problem := answer.get("problem"):
            raise WorkerError(str(problem)[:20_000], str(answer.get("log") or "")[-400_000:])
        return answer
