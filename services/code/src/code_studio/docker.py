"""The part of Docker's API that is needed here: https://docs.docker.com/reference/api/engine/"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any

import httpx


class DockerError(Exception):
    """Docker couldn't do it. The message is for people."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class Terminal:
    """The two ways of a program in a container that has a terminal."""

    def __init__(self, docker: Docker, exec_id: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.docker, self.exec_id, self.reader, self.writer = docker, exec_id, reader, writer

    async def read(self) -> bytes:
        """Empty when the program has ended."""
        try:
            return await self.reader.read(65536)
        except ConnectionError:
            return b""

    async def write(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def resize(self, cols: int, rows: int) -> None:
        with contextlib.suppress(DockerError):  # it has just ended
            await self.docker.call("POST", f"/exec/{self.exec_id}/resize", params={"w": cols, "h": rows})

    async def close(self) -> None:
        self.writer.close()
        with contextlib.suppress(OSError):
            await self.writer.wait_closed()


class Docker:
    def __init__(self, host: str):
        """``host``: as in DOCKER_HOST, unix:///var/run/docker.sock or tcp://127.0.0.1:2375"""
        kind, _, self.address = host.partition("://")
        self.unix = kind == "unix"
        transport = httpx.AsyncHTTPTransport(uds=self.address) if self.unix else None
        self.client = httpx.AsyncClient(base_url="http://docker" if self.unix else f"http://{self.address}", transport=transport,
                                        timeout=httpx.Timeout(120, connect=5), trust_env=False)

    async def close(self) -> None:
        await self.client.aclose()

    async def _request(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await self.client.request(method, path, **options)
        except httpx.TransportError as e:
            hint = " Is its socket mounted, and may this service use it?" if self.unix else ""
            raise DockerError(f"Docker can't be reached ({e or type(e).__name__}).{hint}", 503) from e
        if response.status_code >= 400:
            try:
                reason = response.json()["message"]
            except (ValueError, KeyError, TypeError):
                reason = response.reason_phrase
            raise DockerError(f"Docker: {reason}", response.status_code)
        return response

    async def call(self, method: str, path: str, **options: Any) -> Any:
        response = await self._request(method, path, **options)
        return response.json() if "json" in response.headers.get("content-type", "") and response.content else None

    async def _exec(self, container: str, command: list[str], tty: bool, size: tuple[int, int] | None = None) -> str:
        body = {"Cmd": command, "AttachStdin": tty, "AttachStdout": True, "AttachStderr": True, "Tty": tty}
        if size:
            body |= {"ConsoleSize": [size[1], size[0]], "Env": ["TERM=xterm-256color", "COLORTERM=truecolor"]}
        return (await self.call("POST", f"/containers/{container}/exec", json=body))["Id"]

    async def run(self, container: str, command: list[str]) -> tuple[int, str]:
        """Runs a command in a container: its exit code, and what it wrote."""
        exec_id = await self._exec(container, command, tty=False)
        data = (await self._request("POST", f"/exec/{exec_id}/start", json={"Detach": False, "Tty": False})).content
        out, at = [], 0
        while at + 8 <= len(data):  # pieces, each with its kind and its length before it
            size = int.from_bytes(data[at + 4:at + 8], "big")
            out.append(data[at + 8:at + 8 + size])
            at += 8 + size
        code = (await self.call("GET", f"/exec/{exec_id}/json"))["ExitCode"]
        return code or 0, b"".join(out).decode("utf-8", "replace")

    async def terminal(self, container: str, command: list[str], cols: int, rows: int) -> Terminal:
        """Runs a command in a container with a terminal, over a connection that stops being HTTP after the answer."""
        exec_id = await self._exec(container, command, tty=True, size=(cols, rows))
        try:
            if self.unix:
                reader, writer = await asyncio.open_unix_connection(self.address)
            else:
                name, _, port = self.address.rpartition(":")
                reader, writer = await asyncio.open_connection(name, int(port))
        except OSError as e:
            raise DockerError(f"Docker can't be reached ({e})", 503) from e
        try:
            body = json.dumps({"Detach": False, "Tty": True, "ConsoleSize": [rows, cols]}).encode()
            writer.write(b"POST /exec/%s/start HTTP/1.1\r\nHost: docker\r\nContent-Type: application/json\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n"
                         b"Content-Length: %d\r\n\r\n%s" % (exec_id.encode(), len(body), body))
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
            status = int(head.split(None, 2)[1])
            if status not in (101, 200):
                raise DockerError(f"Docker didn't open a terminal ({status})")
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ValueError, IndexError) as e:
            writer.close()
            raise DockerError("Docker didn't open a terminal") from e
        except DockerError:
            writer.close()
            raise
        return Terminal(self, exec_id, reader, writer)
