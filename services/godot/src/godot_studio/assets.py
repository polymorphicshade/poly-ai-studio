"""The 3D models of a game. The Blender service builds them, each in a project of its own, and this puts the result into the game."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from .gateway import Gateway, GatewayError
from .models import slug
from .store import Busy, NotFound, Store, write_into

log = logging.getLogger("uvicorn.error")
API = "/api/blender/projects"
FOLDER = "models"  # in the game
EVERY = 3.0  # seconds between looking how it is going
PATIENCE = 100  # how often that can fail in a row: the service may be starting again
MOST = 500 * 2**20
SHOWN = ("slug", "name", "description", "project", "state", "error", "updated")
RULES = """This is a 3D model for a game made with Godot, which takes it over as a glTF file.

What it is: {name}
{description}

What the game needs:
- Only this one thing. Remove everything else from the scene: no ground, no background, no lights and no camera.
- Real size in metres. It stands on the ground (z = 0), with the origin in the middle below it. Its front looks towards -Y.
- Apply scale and rotation. Give the objects names that say what they are. Parts that move are objects of their own, with the origin where they turn.
- Few polygons, as games need them: a few thousand at most, fewer for small things.
- Materials with the Principled BSDF and plain values or image textures only. glTF doesn't know Blender's procedural textures: bake them if you need them."""


def agent_settings(agent: dict[str, Any] | None) -> dict[str, Any]:
    """Who builds the models, unless somebody chose: the same provider and model as the agent's, as far as Blender knows it."""
    agent = agent or {}
    provider, model = agent.get("provider", "local"), agent.get("model") or ""
    if provider not in ("local", "anthropic", "openrouter") or agent.get("cli") == "shell" or (provider == "local" and not model):
        return {"provider": "local"}
    return {"provider": provider, "model": model}


class Assets:
    def __init__(self, store: Store, gateway: Gateway):
        self.store, self.gateway = store, gateway
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}

    def start(self) -> None:
        """Goes on with what was being built when this service stopped."""
        for game in self.store.list():
            for model in game["models"]:
                if model["state"] == "building":
                    if model["project"]:
                        self._run(game, model, self._follow(game, model))
                    else:
                        self._ended(game, model, "AI Studio was restarted. Order it again")

    async def leave(self, game_id: str) -> None:
        tasks = [t for (g, _), t in self._tasks.items() if g == game_id]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        for game_id in {g for g, _ in self._tasks}:
            await self.leave(game_id)

    def shown(self, game: dict[str, Any]) -> list[dict[str, Any]]:
        return [{k: m.get(k) for k in SHOWN} | {"file": f"{FOLDER}/{m['slug']}.glb"} for m in game["models"]]

    def get(self, game: dict[str, Any], name: str) -> dict[str, Any]:
        found = next((m for m in game["models"] if m["slug"] == name), None)
        if found is None:
            raise NotFound("No such model")
        return found

    # ------------------------------------------------------------------ what can be asked for

    def _free(self, game: dict[str, Any], name: str) -> dict[str, Any] | None:
        """The model with this name, if there is one, unless it is being worked on."""
        found = next((m for m in game["models"] if m["slug"] == slug(name, "model")), None)
        if found and found["state"] == "building":
            raise Busy(f"{found['name']} is still being built. Wait until it is done, and then say what should be different")
        return found

    def _new(self, game: dict[str, Any], name: str) -> dict[str, Any]:
        model = {"slug": slug(name, "model"), "name": name, "description": "", "project": None, "version": None, "state": "building", "error": None, "updated": time.time()}
        game["models"].append(model)
        return model

    def order(self, game: dict[str, Any], name: str, description: str) -> dict[str, Any]:
        model = self._free(game, name) or self._new(game, name)
        model |= {"state": "building", "error": None, "description": description, "updated": time.time()}
        self.store.save(game)
        self._run(game, model, self._build(game, model, description))
        return model

    async def take(self, game: dict[str, Any], name: str, project: str) -> dict[str, Any]:
        """The model of a project that is there already."""
        self._free(game, name)
        found = await self.gateway.json("GET", f"{API}/{project}")
        if not found["versions"]:
            raise NotFound("There is nothing in this project yet")
        model = self._free(game, name) or self._new(game, name)
        model |= {"project": found["id"], "description": "", "state": "building", "error": None, "updated": time.time()}
        await self._fetch_or_fail(game, model)
        return model

    async def update(self, game: dict[str, Any], name: str) -> dict[str, Any]:
        """Takes over what was changed in the 3D tab."""
        model = self.get(game, name)
        if model["state"] == "building":
            raise Busy(f"{model['name']} is still being built")
        if not model["project"]:
            raise NotFound("This model has no project in the 3D tab")
        model |= {"state": "building", "error": None}
        await self._fetch_or_fail(game, model)
        return model

    async def remove(self, game: dict[str, Any], name: str) -> None:
        """Out of the game. Its project in the 3D tab stays."""
        model = self.get(game, name)
        if task := self._tasks.get((game["id"], name)):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if model in game["models"]:
            game["models"].remove(model)
        project = self.store.place(game) / "project"
        for file in (f"{name}.glb", f"{name}.glb.import"):
            await asyncio.to_thread(write_into, project, FOLDER, file, None)
        self.store.save(game)

    # ------------------------------------------------------------------ doing it

    def _run(self, game: dict[str, Any], model: dict[str, Any], work) -> None:
        key = (game["id"], model["slug"])

        async def guarded():
            try:
                await work
            except (GatewayError, OSError, KeyError, TypeError) as e:
                self._ended(game, model, str(e) or type(e).__name__)

        task = self._tasks[key] = asyncio.create_task(guarded())
        task.add_done_callback(lambda t: self._tasks.pop(key, None) if self._tasks.get(key) is t else None)

    def _ended(self, game: dict[str, Any], model: dict[str, Any], error: str | None) -> None:
        model |= {"state": "failed" if error else "ready", "error": error, "updated": time.time()}
        self.store.save(game)

    async def _build(self, game: dict[str, Any], model: dict[str, Any], text: str) -> None:
        project = None
        if model["project"]:
            with contextlib.suppress(GatewayError):  # it was deleted in the 3D tab
                project = await self.gateway.json("GET", f"{API}/{model['project']}")
        if project is None:
            title = f"{game['name']}: {model['name']}"[:60].strip()
            project = await self.gateway.json("POST", API, json={"name": title, "settings": game["assets"] or {"provider": "local"}})
            text = RULES.format(name=model["name"], description=text)
        elif game["assets"]:
            await self.gateway.json("PATCH", f"{API}/{project['id']}", json={"settings": game["assets"]})
        model |= {"project": project["id"], "version": project["versions"][0]["id"] if project["versions"] else None}
        await self.gateway.json("POST", f"{API}/{project['id']}/run", data={"prompt": text})
        self.store.save(game)
        await self._follow(game, model)

    async def _follow(self, game: dict[str, Any], model: dict[str, Any]) -> None:
        failed = 0
        while True:
            try:
                project = await self.gateway.json("GET", f"{API}/{model['project']}")
                failed = 0
                if project["run"]["state"] == "idle":
                    break
            except GatewayError as e:
                failed += 1
                if e.status == 404 or failed > PATIENCE:
                    raise
            await asyncio.sleep(EVERY)
        newest = project["versions"][0]["id"] if project["versions"] else None
        if newest is None or newest == model["version"]:
            said = next((c.get("error") or c.get("text") for c in reversed(project["chat"]) if c.get("role") == "assistant"), None)
            return self._ended(game, model, project["run"].get("error") or said or "Nothing was built")
        await self._fetch(game, model)

    async def _fetch(self, game: dict[str, Any], model: dict[str, Any]) -> None:
        project = await self.gateway.json("GET", f"{API}/{model['project']}")
        data = (await self.gateway.ask("GET", f"{API}/{model['project']}/versions/latest/files/glb", timeout=600)).content
        if not data.startswith(b"glTF") or len(data) > MOST:
            raise GatewayError("Blender sent something else than a model")
        await asyncio.to_thread(write_into, self.store.place(game) / "project", FOLDER, f"{model['slug']}.glb", data)
        model["version"] = project["versions"][0]["id"]
        self._ended(game, model, None)

    async def _fetch_or_fail(self, game: dict[str, Any], model: dict[str, Any]) -> None:
        try:
            await self._fetch(game, model)
        except (GatewayError, OSError) as e:
            self._ended(game, model, str(e))
            raise
