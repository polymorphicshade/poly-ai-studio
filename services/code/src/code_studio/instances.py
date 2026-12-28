"""The instances: what somebody wants to have running, in a file, and the containers that Docker has of them."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import Settings
from .docker import Docker, DockerError, Terminal
from .models import NewInstance, Setup, folder_name, short_name

log = logging.getLogger("uvicorn.error")

LABEL = "ai-studio.code"
AGENT = 1000  # the user in the containers
LEAVE = b"\x1b[5;30012~"  # see agent/tmux.conf
LOCAL = "qwen"  # any name does: relay.py says which model it is
DEFAULT_MODEL = "claude-opus-5-6"


class NotFound(LookupError):
    pass


class Conflict(Exception):
    pass


def _bytes(size: str) -> int:
    """8g, 512m or a number"""
    found = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmgt]?)b?", size.strip().lower())
    if not found:
        raise SystemExit(f"CODE_MEMORY should be like 8g, not {size}")
    return int(float(found[1]) * 1024 ** " kmgt".index(found[2] or " "))


class Instances:
    def __init__(self, settings: Settings, docker: Docker):
        self.settings, self.docker = settings, docker
        self.memory = _bytes(settings.memory) if settings.memory else 0
        self.file = settings.config_dir / "instances.json"
        self.homes, self.works = settings.data_dir / "homes", settings.data_dir / "work"
        self.games = settings.data_dir / "games"  # the Godot service makes these, one folder for each game
        for folder in (settings.config_dir, self.homes, self.works):
            self._own(folder)
        self._all: dict[str, dict[str, Any]] = json.loads(self.file.read_text("utf-8")) if self.file.exists() else {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._outside: Path | None = None
        self._agents: list[Any] | None = None

    # ------------------------------------------------------------------ what is wanted

    def _save(self) -> None:
        new = self.file.with_suffix(".new")
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(self._all, f, indent=1)  # with the tokens of the agents
        os.replace(new, self.file)

    def get(self, instance_id: str) -> dict[str, Any]:
        if instance_id not in self._all:
            raise NotFound("No such instance")
        return self._all[instance_id]

    def by_token(self, token: str) -> dict[str, Any] | None:
        """Whose token it is. Compared as hashes, so the time it takes says nothing about the others."""
        given = hashlib.sha256(token.encode()).digest()
        return next((i for i in self._all.values() if hashlib.sha256(i["token"].encode()).digest() == given), None)

    async def create(self, new: NewInstance) -> dict[str, Any]:
        work = new.game or new.work or folder_name(new.name)
        if new.game is None and new.work is None:
            taken = {i["work"] for i in self._all.values()} | {p.name for p in self.works.iterdir()}
            work = next(w for w in (work, *(f"{work}-{n}" for n in range(2, 10_000))) if w not in taken)
        instance = {"id": uuid.uuid4().hex[:12], "name": new.name, "created": time.time(), "work": work, "home": new.home, "clone": new.clone,
                    "game": new.game, "prompt": new.prompt,
                    "token": secrets.token_urlsafe(32), "setup": Setup(**new.model_dump()).model_dump()}
        self._all[instance["id"]] = instance
        self._save()
        return instance

    def change(self, instance_id: str, name: str | None, setup: Setup | None) -> dict[str, Any]:
        instance = self.get(instance_id)
        instance["name"] = name or instance["name"]
        if setup:
            instance["setup"] = setup.model_dump()
        self._save()
        return instance

    async def delete(self, instance_id: str) -> None:
        """Its folders stay."""
        instance = self.get(instance_id)
        async with self._locks[instance_id]:
            await self._remove(instance)
            self._all.pop(instance_id, None)
            self._save()

    def folders(self) -> dict[str, list[str]]:
        """The folders there are. Those that can't be chosen, because of their name, are left out."""
        return {kind: sorted(p.name for p in folder.iterdir() if p.is_dir() and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,59}", p.name))
                for kind, folder in (("homes", self.homes), ("work", self.works))}

    # ------------------------------------------------------------------ containers

    @staticmethod
    def container(instance: dict[str, Any]) -> str:
        return f"ai-studio-code-{instance['id']}"

    async def states(self) -> dict[str, str]:
        """running, restarting or stopped"""
        found = await self.docker.call("GET", "/containers/json", params={"all": "true", "filters": json.dumps({"label": [LABEL]})})
        return {c["Labels"][LABEL]: c["State"] if c["State"] in ("running", "restarting") else "stopped" for c in found or []}

    async def problem(self, game: bool = False) -> str | None:
        """Why no instance can be started, if so."""
        try:
            await self.docker.call("GET", f"/images/{self.settings.godot_image if game else self.settings.image}/json")
        except DockerError as e:
            return f"The image of the agents is missing. Build it with: docker compose build {'godot' if game else 'code'}-agent" if e.status == 404 else str(e)
        return None

    def _own(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "geteuid") and os.geteuid() == 0 and folder.stat().st_uid == 0:
            with contextlib.suppress(OSError):
                os.chown(folder, AGENT, AGENT)

    async def _outside_path(self, folder: Path) -> str:
        """Where the host has a folder of ours: Docker makes the containers there, not in here."""
        if self._outside is None:
            try:
                me = await self.docker.call("GET", f"/containers/{socket.gethostname()}/json")
            except DockerError as e:
                if e.status != 404:
                    raise
                me = {}  # not in a container
            data = self.settings.data_dir.resolve()
            for mount in me.get("Mounts") or []:
                if mount.get("Destination") == data.as_posix():
                    self._outside = mount["Source"]
                    break
            else:
                if me:
                    raise DockerError(f"{data} has to be a folder of the host, mounted into this container")
                self._outside = str(data)
        inner = folder.resolve().relative_to(self.settings.data_dir.resolve()).as_posix()
        return f"{str(self._outside).rstrip('/')}/{inner}"

    def _environment(self, instance: dict[str, Any]) -> dict[str, str]:
        setup, token = Setup(**instance["setup"]), instance["token"]
        relay, provider = self.settings.relay_url, setup.provider
        env = {"AGENT_CLI": setup.cli, "AGENT_CLONE": instance["clone"], "AGENT_ARGS": ""}
        if prompt := instance.get("prompt"):
            env["AGENT_PROMPT"] = prompt
        if instance.get("game"):  # for the program studio, which asks the Godot service: see relay.py
            env |= {"AI_STUDIO_URL": relay, "AI_STUDIO_TOKEN": token}
        for part, value in (("NAME", setup.git_name), ("EMAIL", setup.git_email)):
            if value:
                env |= {f"GIT_AUTHOR_{part}": value, f"GIT_COMMITTER_{part}": value}
        local = provider == "local"
        model = LOCAL if local else setup.model
        context = self.settings.chat_context if local else setup.context

        if setup.cli == "claude":
            if setup.auto_approve:
                env["AGENT_ARGS"] = "--dangerously-skip-permissions"
            if model:
                env["ANTHROPIC_MODEL"] = model
            if provider != "own":
                env |= {"ANTHROPIC_BASE_URL": relay, "ANTHROPIC_AUTH_TOKEN": token}
            if provider in ("local", "openrouter"):  # they don't have the models it uses for small things
                env |= {f"ANTHROPIC_DEFAULT_{size}_MODEL": model for size in ("HAIKU", "SONNET", "OPUS")}
                env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
                if context:
                    env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(context)
        elif setup.cli == "opencode":
            if setup.auto_approve:
                env["AGENT_ARGS"] = "--auto"
            config: dict[str, Any] = {"$schema": "https://opencode.ai/config.json", "autoupdate": False}
            if provider == "own":
                if model:
                    config["model"] = model
            else:
                model = model or DEFAULT_MODEL
                about: dict[str, Any] = {"name": short_name(setup.model) if local else model}
                if context:
                    about["limit"] = {"context": context, "output": min(32_000, context // 4)}
                config |= {"model": f"ai-studio/{model}", "small_model": f"ai-studio/{model}", "provider": {"ai-studio": {
                    "npm": "@ai-sdk/anthropic" if provider == "anthropic" else "@ai-sdk/openai-compatible", "name": "AI Studio",
                    "options": {"baseURL": f"{relay}/v1", "apiKey": "{env:AI_STUDIO_TOKEN}"}, "models": {model: about}}}}
                env["AI_STUDIO_TOKEN"] = token
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
        elif provider != "own":  # for whatever is started in there
            env |= {"AI_STUDIO_URL": relay, "AI_STUDIO_TOKEN": token}
        return env

    async def _remove(self, instance: dict[str, Any]) -> None:
        name = self.container(instance)
        try:
            await self.docker.call("POST", f"/containers/{name}/stop", params={"t": 5})
        except DockerError as e:
            if e.status not in (304, 404):
                raise
        try:
            await self.docker.call("DELETE", f"/containers/{name}", params={"force": "true"})
        except DockerError as e:
            if e.status != 404:
                raise

    async def start(self, instance_id: str) -> None:
        """In a new container, also if one is running: with the image and the setup as they are now. All that matters is in the folders."""
        instance = self.get(instance_id)
        async with self._locks[instance_id]:
            game = instance.get("game")
            if problem := await self.problem(bool(game)):
                raise DockerError(problem, 503)
            home, work = self.homes / instance["home"], self.games / game / "project" if game else self.works / instance["work"]
            place = f"/work/games/{game}" if game else f"/work/{instance['work']}"  # a path of its own, because the agents remember conversations by it
            mounts = [(home, "/home/agent", False), (work, place, False)]
            if game:
                if not work.is_dir():
                    raise Conflict(f"There is no game in games/{game}")
                # Its versions, which only the Godot service writes. The game's .git says that they are there.
                mounts.append((self.games / game / "history.git", "/work/games/history.git", True))
            for folder in (home,) if game else (home, work):
                self._own(folder)
            host: dict[str, Any] = {
                "Mounts": [{"Type": "bind", "Source": await self._outside_path(folder), "Target": target} | ({"ReadOnly": True} if fixed else {})
                           for folder, target, fixed in mounts],
                "NetworkMode": self.settings.network, "RestartPolicy": {"Name": "unless-stopped"},
                "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"], "PidsLimit": 4096,
            }
            if self.memory:
                host |= {"Memory": self.memory, "MemorySwap": self.memory}
            await self._remove(instance)
            name = self.container(instance)
            await self.docker.call("POST", "/containers/create", params={"name": name}, json={
                "Image": self.settings.godot_image if game else self.settings.image, "Hostname": instance["work"][:60].strip(".-_").replace("_", "-").replace(".", "-") or "agent",
                "WorkingDir": place, "Env": [f"{k}={v}" for k, v in self._environment(instance).items()],
                "Labels": {LABEL: instance_id}, "HostConfig": host})
            try:
                await self.docker.call("POST", f"/containers/{name}/start")
            except DockerError:
                await self._remove(instance)
                raise

    async def stop(self, instance_id: str) -> None:
        instance = self.get(instance_id)
        async with self._locks[instance_id]:
            await self._remove(instance)

    async def _tmux(self, instance: dict[str, Any], *command: str) -> str:
        try:
            code, text = await self.docker.run(self.container(instance), ["tmux", "-u", *command])
        except DockerError as e:
            if e.status in (404, 409):
                raise Conflict("The instance isn't running") from e
            raise
        if code:
            raise Conflict(f"The terminal isn't ready: {text.strip()}")
        return text

    async def output(self, instance_id: str, lines: int) -> str:
        """What is in the terminal, with ``lines`` of what has scrolled away."""
        text = await self._tmux(self.get(instance_id), "capture-pane", "-p", "-t", "main", "-S", str(-lines))
        return "\n".join(line.rstrip() for line in text.rstrip().splitlines())

    async def input(self, instance_id: str, text: str, enter: bool, key: str | None) -> None:
        instance = self.get(instance_id)
        if key:
            await self._tmux(instance, "send-keys", "-t", "main", key)
            return
        if text:
            await self._tmux(instance, "send-keys", "-t", "main", "-l", "--", text)
        if enter:
            if text:
                await asyncio.sleep(0.15)  # what comes at once looks pasted, and then Enter is a new line
            await self._tmux(instance, "send-keys", "-t", "main", "Enter")

    async def terminal(self, instance_id: str, cols: int, rows: int) -> Terminal:
        instance = self.get(instance_id)
        for _ in range(20):  # it may have just been started
            with contextlib.suppress(Conflict):
                await self._tmux(instance, "has-session", "-t", "main")
                break
            if (await self.states()).get(instance_id) != "running":
                raise Conflict("The instance isn't running")
            await asyncio.sleep(0.25)
        return await self.docker.terminal(self.container(instance), ["tmux", "-u", "attach-session", "-t", "main"], cols, rows)

    # ------------------------------------------------------------------ who may ask

    async def is_agent(self, address: str) -> bool:
        """Whether an address is in the agents' network. They must not reach the API: it could give one the others' terminals."""
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return True  # better than letting someone in
        if ip.is_loopback:
            return False
        if self._agents is None:
            network = await self.docker.call("GET", f"/networks/{self.settings.network}")
            subnets = [c["Subnet"] for c in (network.get("IPAM") or {}).get("Config") or [] if c.get("Subnet")]
            if not subnets:
                raise DockerError(f"The network {self.settings.network} has no addresses")
            self._agents = [ipaddress.ip_network(s, strict=False) for s in subnets]
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return any(ip.version == net.version and ip in net for net in self._agents)
