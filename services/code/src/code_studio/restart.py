"""Restarts AI Studio's own containers. It is here because this is the only service that can talk to Docker."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
from typing import Any

from .docker import Docker, DockerError

PROJECT, SERVICE, ONE_OFF = "com.docker.compose.project", "com.docker.compose.service", "com.docker.compose.oneoff"
GATEWAY = "gateway"
AT_ONCE = 6     # containers: all of them together would be hard on the disk
SLOWEST = 600   # seconds for one: it may have something to store first
PAUSE = 1.0     # seconds, in which the answer arrives

log = logging.getLogger("uvicorn.error")


def _end() -> None:
    """Docker starts this container again when its program has ended. Asking Docker for that from in here would end in the middle."""
    os.kill(os.getpid(), signal.SIGTERM)


class Restart:
    def __init__(self, docker: Docker, end=_end, pause: float = PAUSE):
        """``end`` and ``pause``: for tests."""
        self.docker, self.end, self.pause = docker, end, pause
        self.task: asyncio.Task | None = None

    async def _containers(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Those of AI Studio that run, without this one, and the gateway's. The agents' aren't among them: they don't belong to the Compose project."""
        try:
            me = await self.docker.call("GET", f"/containers/{socket.gethostname()}/json")
        except DockerError as e:
            if e.status != 404:
                raise
            me = {}
        project = ((me.get("Config") or {}).get("Labels") or {}).get(PROJECT)
        if not project:
            raise DockerError("AI Studio wasn't started with Docker Compose, so its containers can't be found", 409)
        found = await self.docker.call("GET", "/containers/json", params={"filters": json.dumps({"label": [f"{PROJECT}={project}"], "status": ["running"]})})
        others = [c for c in found or [] if c["Id"] != me["Id"] and c["Labels"].get(ONE_OFF, "False") != "True"]
        gateway = next((c for c in others if c["Labels"].get(SERVICE) == GATEWAY), None)
        if gateway is None:
            raise DockerError("The gateway's container can't be found", 409)
        return [c for c in others if c is not gateway], gateway

    async def begin(self) -> list[str]:
        """Returns what will be restarted, and does it in the background: whoever asks is restarted, too."""
        if self.task and not self.task.done():
            raise DockerError("The containers are being restarted already", 409)
        others, gateway = await self._containers()
        self.task = asyncio.create_task(self._all(others, gateway))
        return sorted(c["Labels"].get(SERVICE) or c["Id"][:12] for c in [*others, gateway]) + ["code"]

    async def _all(self, others: list[dict[str, Any]], gateway: dict[str, Any]) -> None:
        await asyncio.sleep(self.pause)
        places = asyncio.Semaphore(AT_ONCE)

        async def one(container: dict[str, Any]) -> None:
            async with places:
                try:
                    # Without t, each gets as long as it has in docker-compose.yml.
                    await self.docker.call("POST", f"/containers/{container['Id']}/restart", timeout=SLOWEST)
                except DockerError as e:
                    log.error("%s couldn't be restarted: %s", container["Labels"].get(SERVICE), e)

        await asyncio.gather(*map(one, others))
        await one(gateway)
        self.end()

    async def close(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.wait({self.task})
