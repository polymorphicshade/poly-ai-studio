"""Talking to the services: status, freeing memory, and their OpenAPI documents."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Iterable, Optional

import httpx

from .gpu import GpuGate, read_gpus, read_ram
from .services import Service

QUICK = httpx.Timeout(4.0)
# Generations take minutes and first requests download models, so only connecting has a limit.
PATIENT = httpx.Timeout(None, connect=5.0)


class ServiceError(Exception):
    """A service couldn't be reached, or answered with an error."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if detail:
        return detail if isinstance(detail, str) else json.dumps(detail)
    return f"{response.status_code} {response.reason_phrase}"


class Hub:
    def __init__(self, services: dict[str, Service], transport: Optional[httpx.AsyncBaseTransport] = None):
        self.services = services
        self.gate = GpuGate()
        # Two services that may keep their models loaded side by side: the one that left room, and the one it is for.
        self.sharing: Optional[tuple[str, str]] = None
        # identity: otherwise httpx asks for compressed answers the browser didn't ask for.
        # trust_env off: a system proxy must not get requests for the local services.
        self.client = httpx.AsyncClient(
            transport=transport, timeout=PATIENT, headers={"accept-encoding": "identity"}, trust_env=False,
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=20),
        )

    async def close(self) -> None:
        await self.client.aclose()

    # ------------------------------------------------------------------ status

    async def service_status(self, service: Service) -> dict[str, Any]:
        row = {"id": service.id, "state": "offline", "loaded": None, "vram_gb": None, "error": None,
               "running": self.gate.active[service.id], "waiting": self.gate.waiting[service.id]}
        path = service.status["path"]
        try:
            r = await self.client.get(service.url + path, timeout=QUICK)
        except httpx.TimeoutException:
            return row | {"state": "error", "error": "Not answering: it may be starting up or busy loading a model"}
        except httpx.HTTPError:
            return row
        try:
            r.raise_for_status()
            return row | {"state": "online"} | service.read_status(r.json())
        except (httpx.HTTPStatusError, ValueError, TypeError):
            return row | {"state": "error", "error": f"Unexpected answer from {path} ({r.status_code})"}

    async def status(self) -> dict[str, Any]:
        gpus, *rows = await asyncio.gather(asyncio.to_thread(read_gpus), *(self.service_status(s) for s in self.services.values()))
        return {"gpus": gpus, "ram": read_ram(), "services": rows}

    # ------------------------------------------------------------------ memory

    async def unload(self, service: Service, wait: bool = False) -> dict[str, Any]:
        """Have a service free its models. ``wait``: let its running jobs finish first, instead of a 409."""
        try:
            r = await self.client.post(f"{service.url}/api/unload", params={"wait": str(wait).lower()})
        except httpx.ConnectError as e:
            raise ServiceError(503, f"{service.name} is not running") from e
        except httpx.HTTPError as e:
            raise ServiceError(502, f"{service.name} stopped answering: {e or type(e).__name__}") from e
        if r.status_code != 200:
            raise ServiceError(409 if r.status_code == 409 else 502, _detail(r))
        try:
            body = r.json()
            return {"id": service.id, "unloaded": body.get("unloaded") or [], "vram": body.get("vram")}
        except (ValueError, AttributeError) as e:
            raise ServiceError(502, f"{service.name} answered with something other than JSON") from e

    async def unload_many(self, services: Iterable[Service], wait: bool = False) -> list[dict[str, Any]]:
        """Unload several at once. One that fails gets an ``error``; one that isn't running, ``skipped``.
        Services without models are left out."""

        async def one(service: Service) -> dict[str, Any]:
            try:
                return await self.unload(service, wait)
            except ServiceError as e:
                key = "skipped" if e.status == 503 else "error"
                return {"id": service.id, "unloaded": [], key: str(e), "busy": e.status == 409}

        return list(await asyncio.gather(*(one(s) for s in services if s.uses_gpu)))

    async def free_others(self, service: Service, share: Optional[str] = None) -> list[dict[str, Any]]:
        """Make room for ``service``: every other one finishes what it is doing and drops its models.

        ``share``: what the request's X-Share-GPU header says. With another service's id, this one leaves room for that one,
        and with its own, it uses the room that was left for it. From then on the two leave each other loaded, until a
        request comes that doesn't ask for that."""
        if share == service.id:
            sharing = self.sharing if self.sharing and self.sharing[1] == share else None
        else:
            sharing = (service.id, share) if share in self.services else None
        # When it begins, the other one goes too: it may have more loaded than there will be room for.
        keep = sharing if sharing and sharing == self.sharing else (service.id,)
        self.sharing = sharing
        return await self.unload_many([s for s in self.services.values() if s.id not in keep], wait=True)

    # ------------------------------------------------------------------ API documents

    async def openapi(self, service: Service) -> tuple[Optional[dict[str, Any]], bool]:
        """The service's OpenAPI document, and whether it came from the running service."""
        if path := service.openapi.get("path"):
            try:
                r = await self.client.get(service.url + path, timeout=QUICK)
                doc = r.raise_for_status().json()
                if isinstance(doc, dict) and doc.get("paths"):
                    return doc, True
            except (httpx.HTTPError, ValueError):
                pass
        return service.snapshot(), False
