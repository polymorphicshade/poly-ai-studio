"""Everything that happens to a game, with the services that take part in it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from .assets import Models, agent_settings
from .builds import Builds
from .config import Settings
from .gateway import Gateway, GatewayError
from .history import HistoryError
from .models import NewGame
from .sprites import Sprites
from .store import NotFound, Store
from .worker import Godot

log = logging.getLogger("uvicorn.error")
INSTANCES = "/api/code/instances"
LOOK_EVERY = 60  # seconds between looking for something to save
FRESH = 10  # seconds that an answer to "has it changed?" is good for
BEGIN = """Read AGENTS.md first: it says how to work on this game. Then make it.

{description}

Begin with something small that can be played, save it as a version, and then go on until everything above is there."""


class Studio:
    def __init__(self, config: Settings, transport: Any = None):
        self.config = config
        self.store = Store(config.data_dir)
        self.gateway, self.godot = Gateway(config.gateway_url, transport), Godot(config.worker_url)
        self.builds = Builds(self.store, self.godot, config.timeout)
        self.models, self.sprites = Models(self.store, self.gateway), Sprites(self.store, self.gateway)
        self._changed: dict[str, tuple[float, bool]] = {}
        self._quiet: dict[str, tuple[str, float]] = {}  # the files of a game as they were when it was looked at, and since when they are like that
        self._watch: asyncio.Task | None = None

    def start(self) -> None:
        self.models.start()
        self.sprites.start()
        if self.config.autosave > 0:
            self._watch = asyncio.create_task(self._look_after())

    async def close(self) -> None:
        if self._watch:
            self._watch.cancel()
            await asyncio.gather(self._watch, return_exceptions=True)
        await self.models.close()
        await self.sprites.close()
        await self.builds.close()
        await self.gateway.close()

    # ------------------------------------------------------------------ games

    async def create(self, new: NewGame) -> tuple[dict[str, Any], str | None]:
        """The game, and why it has no agent, if that didn't work."""
        game = await self.store.create(new.name, new.assets or agent_settings(new.agent))
        self.builds.take_picture(game, (await self.store.history(game).versions())[0])
        error = None
        if new.agent is not None:
            try:
                error = await self.hire(game, new.agent, new.description, new.start)
            except GatewayError as e:
                error = str(e)
        return game, error

    async def hire(self, game: dict[str, Any], agent: dict[str, Any], description: str = "", start: bool = True) -> str | None:
        """Has the Code service start an agent for this game, instead of the one there was. Returns why it isn't running, if so."""
        before = game["agent"]
        prompt = BEGIN.format(description=description) if description else ""
        wanted = {k: v for k, v in agent.items() if k not in ("work", "clone", "start")}
        made = await self.gateway.json("POST", INSTANCES, json=wanted | {"name": game["name"], "game": game["id"], "prompt": prompt, "start": start})
        game["agent"] = made["id"]
        self.store.save(game)
        await self._dismiss(before)
        return made.get("error")

    async def _dismiss(self, agent: str | None) -> None:
        try:
            if agent:
                await self.gateway.ask("DELETE", f"{INSTANCES}/{agent}")
        except GatewayError as e:
            if e.status != 404:
                raise

    async def delete(self, game_id: str) -> None:
        game = self.store.get(game_id)
        await self._dismiss(game["agent"])  # first: it would go on writing into the folder
        await self.models.leave(game_id)
        await self.sprites.leave(game_id)
        await self.builds.leave(game_id)
        self._changed.pop(game_id, None)
        self._quiet.pop(game_id, None)
        self.store.delete(game_id)

    # ------------------------------------------------------------------ versions

    async def changed(self, game: dict[str, Any]) -> bool:
        """Whether something isn't in a version yet."""
        seen = self._changed.get(game["id"])
        if seen is None or time.monotonic() - seen[0] > FRESH:
            history = self.store.history(game)
            try:
                seen = time.monotonic(), await history.tree() != await history.saved_tree()
            except HistoryError:  # saving will say what is wrong
                seen = time.monotonic(), True
            if self.store.has(game):
                self._changed[game["id"]] = seen
        return seen[1]

    async def _new_version(self, game: dict[str, Any], commit: str | None) -> dict[str, Any] | None:
        self._changed.pop(game["id"], None)
        if commit is None:
            return None
        self.store.save(game)
        version = (await self.store.history(game).versions())[0]
        self.builds.take_picture(game, version)
        return version

    async def save(self, game: dict[str, Any], title: str) -> dict[str, Any] | None:
        return await self._new_version(game, await self.store.history(game).save(title or "Changes"))

    async def restore(self, game: dict[str, Any], version: dict[str, Any]) -> None:
        await self._new_version(game, await self.store.history(game).restore(version))

    async def version(self, game: dict[str, Any], version_id: str) -> dict[str, Any]:
        versions = await self.store.history(game).versions()
        found = next((v for v in versions if v["id"] == version_id or version_id == "latest"), None)
        if found is None:
            raise NotFound("No such version")
        return found

    async def _look_after(self) -> None:
        """Saves what an agent forgot to, once it has left the files alone for a while."""
        while True:
            await asyncio.sleep(min(LOOK_EVERY, self.config.autosave * 60))
            for game in self.store.list():
                with contextlib.suppress(HistoryError, OSError, NotFound):
                    await self.look_at(game)

    async def look_at(self, game: dict[str, Any]) -> None:
        history, now = self.store.history(game), time.monotonic()
        tree = await history.tree()
        if tree == await history.saved_tree():
            self._quiet.pop(game["id"], None)
            return
        seen = self._quiet.get(game["id"])
        if seen is None or seen[0] != tree:
            self._quiet[game["id"]] = tree, now
        elif now - seen[1] >= self.config.autosave * 60:
            self._quiet.pop(game["id"], None)
            await self.save(game, "Saved automatically")

    # ------------------------------------------------------------------ what the API shows

    async def shown(self, game: dict[str, Any]) -> dict[str, Any]:
        versions = [{k: v[k] for k in ("id", "time", "title", "text")} | {"picture": self.builds.picture_file(game, v["id"]).is_file()}
                    for v in await self.store.history(game).versions()]
        link = game["link"]
        return {**{k: game[k] for k in ("id", "name", "created", "updated", "agent", "assets")}, "changed": await self.changed(game), "versions": versions,
                "models": self.models.shown(game), "sprites": self.sprites.shown(game), "builds": self.builds.shown(game),
                "link": {"url": f"play/{link['token']}/index.html", "build": link["build"], "time": link["time"]} if link else None}
