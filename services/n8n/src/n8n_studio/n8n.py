"""n8n's own API, the one that its page uses, as far as it is needed here. Whoever has a workflow open sees what is stored through it."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

MOST_LISTED = 1000
OVER = ("success", "error", "canceled", "crashed")  # of runs. The others are new, running and waiting
AGENT = "Mozilla/5.0 (X11; Linux x86_64) AI Studio"  # n8n gives no answer to what looks like a robot


class N8nError(Exception):
    """n8n didn't do it. The message is for people."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def unflatted(text: str) -> Any:
    """What a run left behind, from the form in which n8n sends it: a list of all values, where a text inside a value is a place in that list."""
    parts = json.loads(text)
    made = [{} if isinstance(p, dict) else [] if isinstance(p, list) else p for p in parts]

    def value(v: Any) -> Any:
        return made[int(v)] if isinstance(v, str) else v

    for part, out in zip(parts, made):
        if isinstance(part, dict):
            out.update({k: value(v) for k, v in part.items()})
        elif isinstance(part, list):
            out.extend(value(v) for v in part)
    return made[0] if made else None


class N8n:
    def __init__(self, url: str, transport: Any = None):
        """``transport``: for tests, instead of the network."""
        self.client = httpx.AsyncClient(base_url=url, transport=transport, timeout=120, trust_env=False, headers={"user-agent": AGENT})

    async def close(self) -> None:
        await self.client.aclose()

    async def _send(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await self.client.request(method, path, **options)
        except httpx.ConnectError as e:
            raise N8nError("n8n is not running, or still starts", 503) from e
        except httpx.HTTPError as e:
            raise N8nError(f"n8n stopped answering: {e or type(e).__name__}") from e
        if response.status_code == 401:
            raise N8nError("n8n doesn't let AI Studio in yet. Try again in a minute, or look at the log of n8n-server", 503)
        return response

    async def _call(self, method: str, path: str, **options: Any) -> Any:
        response = await self._send(method, path, **options)
        try:
            body = response.json() if response.content else {}
        except ValueError as e:
            raise N8nError("n8n still starts" if "starting up" in response.text[:200] else f"n8n gave an answer that can't be read ({response.status_code})", 503) from e
        if response.is_success:
            return body["data"] if isinstance(body, dict) and "data" in body else body
        said = " ".join(str(body[k]) for k in ("message", "description", "hint") if body.get(k)) if isinstance(body, dict) else ""
        raise N8nError(f"n8n: {said or response.reason_phrase}", response.status_code if response.status_code in (400, 403, 404, 409) else 502)

    @staticmethod
    def _path(workflow_id: str) -> str:
        if not re.fullmatch(r"[\w-]{1,100}", workflow_id):
            raise N8nError("No such workflow", 404)
        return f"/rest/workflows/{workflow_id}"

    @staticmethod
    def _run_path(execution_id: str) -> str:
        if not re.fullmatch(r"[\w-]{1,100}", execution_id):
            raise N8nError("No such run", 404)
        return f"/rest/executions/{execution_id}"

    async def problem(self) -> str | None:
        try:
            response = await self._send("GET", "/healthz/readiness", timeout=3)
        except N8nError as e:
            return str(e)
        return None if response.is_success else "n8n still starts"

    # ------------------------------------------------------------------ workflows

    async def list(self) -> list[dict[str, Any]]:
        """Without the archived ones, the one last changed first."""
        rows: list[dict[str, Any]] = []
        while len(rows) < MOST_LISTED:
            page = await self._call("GET", "/rest/workflows", params={"take": 100, "skip": len(rows), "sortBy": "updatedAt:desc", "filter": json.dumps({"isArchived": False})})
            rows += page
            if len(page) < 100:
                break
        return rows

    async def get(self, workflow_id: str) -> dict[str, Any]:
        """With ``nodes``, ``connections``, ``settings``, ``versionId`` and ``checksum``."""
        return await self._call("GET", self._path(workflow_id))

    async def create(self, name: str, nodes: Any = (), connections: Any = None, settings: Any = None) -> dict[str, Any]:
        return await self._call("POST", "/rest/workflows", json={"name": name, "nodes": list(nodes), "connections": connections or {}, "settings": settings or {"executionOrder": "v1"}})

    async def store(self, workflow: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
        """``workflow``: as it was read right before. n8n only compares it with what is there now if it has a licence."""
        more = {"expectedChecksum": workflow["checksum"]} if workflow.get("checksum") else {}
        return await self._call("PATCH", self._path(workflow["id"]), json=new | more)

    async def publish(self, workflow_id: str, version: str | None = None) -> dict[str, Any]:
        """Switches it on, so that its triggers work. ``version``: the newest, if it is left out."""
        version = version or (await self.get(workflow_id))["versionId"]
        return await self._call("POST", f"{self._path(workflow_id)}/activate", json={"versionId": version})

    async def unpublish(self, workflow_id: str) -> dict[str, Any]:
        return await self._call("POST", f"{self._path(workflow_id)}/deactivate", json={})

    async def archive(self, workflow_id: str) -> None:
        """People can get it back in n8n, or delete it there."""
        await self._call("POST", f"{self._path(workflow_id)}/archive", json={})

    async def unarchive(self, workflow_id: str) -> None:
        await self._call("POST", f"{self._path(workflow_id)}/unarchive", json={})

    # ------------------------------------------------------------------ runs

    async def run(self, workflow_id: str, trigger: str, items: list[dict[str, Any]] | None = None) -> str | None:
        """Begins a test run and returns its id. ``items``: what the trigger gives to the next node. Without it, a trigger that waits for something
        from outside goes on waiting, and there is no run yet."""
        start: dict[str, Any] = {"name": trigger}
        if items is not None:
            start["data"] = {"startTime": 0, "executionTime": 0, "executionIndex": 0, "source": [], "executionStatus": "success", "data": {"main": [[{"json": item} for item in items]]}}
        got = await self._call("POST", f"{self._path(workflow_id)}/run", json={"triggerToStartFrom": start})
        return str(got["executionId"]) if got.get("executionId") else None

    async def runs(self, workflow_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """The newest first."""
        if workflow_id:
            self._path(workflow_id)
        return (await self._call("GET", "/rest/executions", params={"limit": limit, **({"filter": json.dumps({"workflowId": workflow_id})} if workflow_id else {})}))["results"]

    async def result(self, execution_id: str) -> dict[str, Any]:
        """A run with everything that went through it, in ``data``."""
        got = await self._call("GET", self._run_path(execution_id))
        if not got or "status" not in got:
            raise N8nError("No such run", 404)
        if isinstance(got.get("data"), str):
            got["data"] = unflatted(got["data"])
        return got

    async def stop(self, execution_id: str) -> None:
        await self._call("POST", f"{self._run_path(execution_id)}/stop", json={})

    # ------------------------------------------------------------------ what there is

    async def credentials(self) -> list[dict[str, Any]]:
        """Only what they are called. What is in them stays in n8n."""
        return [{"id": c["id"], "name": c["name"], "type": c["type"]} for c in await self._call("GET", "/rest/credentials")]

    async def node_types(self, tag: str = "") -> tuple[str, str] | None:
        """All of n8n's nodes, one in each line, and a tag to ask with the next time. Nothing: they are still the same."""
        response = await self._send("GET", "/types/nodes.json", headers={"if-none-match": tag} if tag else {})
        if response.status_code == 304:
            return None
        if not response.is_success:
            raise N8nError("n8n doesn't say which nodes there are", 503)
        return response.text, response.headers.get("etag", "")
