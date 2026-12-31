"""What other services make for a game, each thing in a project of its own there, and how the result gets into the game:
3D models from Blender in here, and pixel art in sprites.py."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from .gateway import Gateway, GatewayError
from .models import slug
from .store import Busy, NotFound, Store, write_into

log = logging.getLogger("uvicorn.error")
EVERY = 3.0  # seconds between looking how it is going
PATIENCE = 100  # how often that can fail in a row: the service may be starting again
MOST = 500 * 2**20
Files = list[tuple[str, tuple[str, bytes, str]]]  # as httpx takes them
Asking = Callable[[bool], Awaitable[tuple[str, Files]]]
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
    """Who makes these things, unless somebody chose: the same provider and model as the agent's, as far as the other services know it."""
    agent = agent or {}
    provider, model = agent.get("provider", "local"), agent.get("model") or ""
    if provider not in ("local", "anthropic", "openrouter") or agent.get("cli") == "shell" or (provider == "local" and not model):
        return {"provider": "local"}
    return {"provider": provider, "model": model}


class Assets:
    """What all of them have in common. ``game[self.kind]`` is the list."""
    kind = ""       # in game.json
    one = ""        # what to call one of them
    folder = ""     # in the game
    projects = ""   # where the other service has its projects
    tab = ""        # what people know it as
    shows: tuple[str, ...] = ("slug", "name", "description", "project", "state", "error", "updated")

    def __init__(self, store: Store, gateway: Gateway):
        self.store, self.gateway = store, gateway
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}

    def start(self) -> None:
        """Goes on with what was being made when this service stopped."""
        for game in self.store.list():
            for item in game[self.kind]:
                if item["state"] == "building":
                    if item["project"]:
                        self._run(game, item, self._follow(game, item))
                    else:
                        self._ended(game, item, "AI Studio was restarted. Order it again")

    async def leave(self, game_id: str) -> None:
        tasks = [t for (g, _), t in self._tasks.items() if g == game_id]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        for game_id in {g for g, _ in self._tasks}:
            await self.leave(game_id)

    def shown(self, game: dict[str, Any]) -> list[dict[str, Any]]:
        return [{k: item.get(k) for k in self.shows} | self._more(item) for item in game[self.kind]]

    def get(self, game: dict[str, Any], name: str) -> dict[str, Any]:
        found = next((item for item in game[self.kind] if item["slug"] == name), None)
        if found is None:
            raise NotFound(f"No such {self.one}")
        return found

    # ------------------------------------------------------------------ what can be asked for

    def _free(self, game: dict[str, Any], name: str) -> dict[str, Any] | None:
        """The one with this name, if there is one, unless it is being worked on."""
        found = next((item for item in game[self.kind] if item["slug"] == slug(name, self.one)), None)
        if found and found["state"] == "building":
            raise Busy(f"{found['name']} is still being made. Wait until it is done, and then say what should be different")
        return found

    def _new(self, game: dict[str, Any], name: str) -> dict[str, Any]:
        item = {"slug": slug(name, self.one), "name": name, "description": "", "project": None, "version": None, "state": "building", "error": None, "updated": time.time()}
        game[self.kind].append(item)
        return item

    def _order(self, game: dict[str, Any], name: str, description: str, asking: Callable[[dict[str, Any]], Asking]) -> dict[str, Any]:
        item = self._free(game, name) or self._new(game, name)
        item |= {"state": "building", "error": None, "description": description, "updated": time.time()}
        self.store.save(game)
        self._run(game, item, self._build(game, item, asking(item)))
        return item

    async def update(self, game: dict[str, Any], name: str) -> dict[str, Any]:
        """Takes over what was changed in the other service's tab."""
        item = self.get(game, name)
        if item["state"] == "building":
            raise Busy(f"{item['name']} is still being made")
        if not item["project"]:
            raise NotFound(f"This {self.one} has no project in the {self.tab} tab")
        item |= {"state": "building", "error": None}
        await self._or_fail(game, item, self._fetch(game, item))
        return item

    async def remove(self, game: dict[str, Any], name: str) -> None:
        """Out of the game. In the other service, it stays."""
        item = self.get(game, name)
        if task := self._tasks.get((game["id"], name)):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if item in game[self.kind]:
            game[self.kind].remove(item)
        await self._delete(game, item)
        self.store.save(game)

    # ------------------------------------------------------------------ doing it

    def _run(self, game: dict[str, Any], item: dict[str, Any], work) -> None:
        key = (game["id"], item["slug"])

        async def guarded():
            try:
                await work
            except (GatewayError, OSError, KeyError, TypeError, ValueError) as e:
                self._ended(game, item, str(e) or type(e).__name__)

        task = self._tasks[key] = asyncio.create_task(guarded())
        task.add_done_callback(lambda t: self._tasks.pop(key, None) if self._tasks.get(key) is t else None)

    def _ended(self, game: dict[str, Any], item: dict[str, Any], error: str | None) -> None:
        item |= {"state": "failed" if error else "ready", "error": error, "updated": time.time()}
        self.store.save(game)

    async def _or_fail(self, game: dict[str, Any], item: dict[str, Any], work: Awaitable[None]) -> None:
        try:
            await work
        except (GatewayError, OSError) as e:
            self._ended(game, item, str(e))
            raise

    async def _build(self, game: dict[str, Any], item: dict[str, Any], asking: Asking) -> None:
        """``asking`` says what to ask for, and with which files. It is told whether the project is new, so that nobody there knows anything yet."""
        project = None
        if item["project"]:
            with contextlib.suppress(GatewayError):  # it was deleted in the other tab
                project = await self.gateway.json("GET", f"{self.projects}/{item['project']}")
        is_new = project is None
        if project is None:
            title = f"{game['name']}: {item['name']}"[:60].strip()
            project = await self.gateway.json("POST", self.projects, json={"name": title, "settings": game["assets"] or {"provider": "local"}})
        elif game["assets"]:
            await self.gateway.json("PATCH", f"{self.projects}/{project['id']}", json={"settings": game["assets"]})
        text, files = await asking(is_new)
        item |= {"project": project["id"], "version": self._version(item, project)}
        await self.gateway.json("POST", f"{self.projects}/{project['id']}/run", data={"prompt": text}, files=files or None)
        self.store.save(game)
        await self._follow(game, item)

    async def _follow(self, game: dict[str, Any], item: dict[str, Any]) -> None:
        failed = 0
        while True:
            try:
                project = await self.gateway.json("GET", f"{self.projects}/{item['project']}")
                failed = 0
                if project["run"]["state"] == "idle":
                    break
            except GatewayError as e:
                failed += 1
                if e.status == 404 or failed > PATIENCE:
                    raise
            await asyncio.sleep(EVERY)
        await self._done(game, item, project)

    # ------------------------------------------------------------------ what is different for each

    def _more(self, item: dict[str, Any]) -> dict[str, Any]:
        """What else the API shows."""
        raise NotImplementedError

    def _version(self, item: dict[str, Any], project: dict[str, Any]) -> Any:
        """What there is before the work begins, to know afterwards whether something came of it."""
        raise NotImplementedError

    async def _done(self, game: dict[str, Any], item: dict[str, Any], project: dict[str, Any]) -> None:
        """The other service has finished, whether something came of it or not."""
        raise NotImplementedError

    async def _fetch(self, game: dict[str, Any], item: dict[str, Any]) -> None:
        """Puts the newest result into the game."""
        raise NotImplementedError

    async def _delete(self, game: dict[str, Any], item: dict[str, Any]) -> None:
        """Its files in the game."""
        raise NotImplementedError


def said(project: dict[str, Any]) -> str | None:
    """How the model's last answer ended: with what it said, or why it stopped."""
    return next((c.get("error") or c.get("text") for c in reversed(project["chat"]) if c.get("role") == "assistant"), None)


class Models(Assets):
    """3D models, built in Blender."""
    kind, one, folder, projects, tab = "models", "model", "models", "/api/blender/projects", "3D"

    def _more(self, item):
        return {"file": f"{self.folder}/{item['slug']}.glb"}

    def order(self, game: dict[str, Any], name: str, description: str) -> dict[str, Any]:
        def asking(item: dict[str, Any]) -> Asking:
            async def ask(is_new: bool) -> tuple[str, Files]:
                return RULES.format(name=item["name"], description=description) if is_new else description, []
            return ask

        return self._order(game, name, description, asking)

    async def take(self, game: dict[str, Any], name: str, project: str) -> dict[str, Any]:
        """The model of a project that is there already."""
        self._free(game, name)
        found = await self.gateway.json("GET", f"{self.projects}/{project}")
        if not found["versions"]:
            raise NotFound("There is nothing in this project yet")
        model = self._free(game, name) or self._new(game, name)
        model |= {"project": found["id"], "description": "", "state": "building", "error": None, "updated": time.time()}
        await self._or_fail(game, model, self._fetch(game, model))
        return model

    def _version(self, item, project):
        return project["versions"][0]["id"] if project["versions"] else None

    async def _done(self, game, item, project):
        newest = self._version(item, project)
        if newest is None or newest == item["version"]:
            return self._ended(game, item, project["run"].get("error") or said(project) or "Nothing was built")
        await self._fetch(game, item)

    async def _fetch(self, game, item):
        project = await self.gateway.json("GET", f"{self.projects}/{item['project']}")
        data = (await self.gateway.ask("GET", f"{self.projects}/{item['project']}/versions/latest/files/glb", timeout=600)).content
        if not data.startswith(b"glTF") or len(data) > MOST:
            raise GatewayError("Blender sent something else than a model")
        await asyncio.to_thread(write_into, self.store.place(game) / "project", self.folder, f"{item['slug']}.glb", data)
        item["version"] = project["versions"][0]["id"]
        self._ended(game, item, None)

    async def _delete(self, game, item):
        for file in (f"{item['slug']}.glb", f"{item['slug']}.glb.import"):
            await asyncio.to_thread(write_into, self.store.place(game) / "project", self.folder, file, None)
