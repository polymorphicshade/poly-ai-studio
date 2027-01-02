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
import shlex
import shutil
import socket
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, BinaryIO

from . import rea
from .config import Settings
from .docker import Docker, DockerError, Terminal
from .models import NewInstance, Setup, folder_name, short_name

log = logging.getLogger("uvicorn.error")

LABEL = "ai-studio.code"
AGENT = 1000  # the user in the containers
LEAVE = b"\x1b[5;30012~"  # see agent/tmux.conf
LOCAL = "qwen"  # any name does: relay.py says which model it is
DEFAULT_MODEL = "claude-opus-5-6"
ATTACHED = "/attachments"   # where agents find the files that people gave them
MAX_FILE = 500 * 2**20      # bytes
SMALL = 150_000             # tokens: with less room than this, a few long answers of a tool would fill it


class NotFound(LookupError):
    pass


class Conflict(Exception):
    pass


class TooLarge(Exception):
    pass


def _bytes(size: str) -> int:
    """8g, 512m or a number"""
    found = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmgt]?)b?", size.strip().lower())
    if not found:
        raise SystemExit(f"CODE_MEMORY should be like 8g, not {size}")
    return int(float(found[1]) * 1024 ** " kmgt".index(found[2] or " "))


def kind_of(instance: dict[str, Any]) -> str:
    """Which service it is for: game for Godot, reverse for Reverse Engineer, code for this one."""
    return next((kind for kind in ("game", "reverse") if instance.get(kind)), "code")


def file_name(given: str) -> str:
    """A name without anything that a shell or an agent could take for something else."""
    name = re.sub(r"[^\w.()+-]+", "-", given.replace("\\", "/").rpartition("/")[2]).strip("-").lstrip(".-")
    stem, dot, ending = name.rpartition(".")
    return f"{stem[:80]}{dot}{ending[:20]}" if stem else name[:80] or "file"


def _store(folder: Path, name: str, source: BinaryIO) -> str:
    """Returns the name it got."""
    stem, dot, ending = name.rpartition(".") if "." in name else (name, "", "")
    names = (name, *(f"{stem}-{n}{dot}{ending}" for n in range(2, 10_000)))
    name = next(n for n in names if not (folder / n).exists())
    part, size = folder / ".part", 0
    try:
        with open(part, "wb") as out:
            while data := source.read(2**20):
                size += len(data)
                if size > MAX_FILE:
                    raise TooLarge(f"{name} is too large ({MAX_FILE // 2**20} MB at most)")
                out.write(data)
        part.chmod(0o644)  # for the user in the container
        os.replace(part, folder / name)
    finally:
        part.unlink(missing_ok=True)
    return name


def with_files(text: str, paths: list[str]) -> str:
    """What to tell an agent that gets files along with it."""
    return "\n\n".join([*([text] if text else []), "\n".join(["Attached files:", *(f"- {path}" for path in paths)])]) if paths else text


class Instances:
    def __init__(self, settings: Settings, docker: Docker):
        self.settings, self.docker = settings, docker
        self.memory = _bytes(settings.memory) if settings.memory else 0
        if not re.fullmatch(r"\d+[kmgKMG]", settings.ghidra_memory):
            raise SystemExit(f"REVERSE_GHIDRA_MEMORY should be like 2G, not {settings.ghidra_memory}")
        # The image for each kind, and what it is called in docker-compose.yml
        self.images = {"code": (settings.image, "code-agent"), "game": (settings.godot_image, "godot-agent"), "reverse": (settings.reverse_image, "reverse-agent")}
        self.file = settings.config_dir / "instances.json"
        self.homes, self.works = settings.data_dir / "homes", settings.data_dir / "work"
        self.games = settings.data_dir / "games"  # the Godot service makes these, one folder for each game
        self.projects = settings.data_dir / "reverse"  # and the Reverse Engineer service these
        self.attachments = settings.data_dir / "attachments"  # a folder for each instance, which only this service writes to
        for folder in (settings.config_dir, self.homes, self.works):
            self._own(folder)
        self.attachments.mkdir(parents=True, exist_ok=True)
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
        work = new.game or new.reverse or new.work or folder_name(new.name)
        if work not in (new.game, new.reverse, new.work):
            taken = {i["work"] for i in self._all.values()} | {p.name for p in self.works.iterdir()}
            work = next(w for w in (work, *(f"{work}-{n}" for n in range(2, 10_000))) if w not in taken)
        instance = {"id": uuid.uuid4().hex[:12], "name": new.name, "created": time.time(), "work": work, "home": new.home, "clone": new.clone,
                    "game": new.game, "reverse": new.reverse, "prompt": new.prompt,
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
            await asyncio.to_thread(shutil.rmtree, self.attachments / instance_id, ignore_errors=True)

    def folders(self) -> dict[str, list[str]]:
        """The folders there are. Those that can't be chosen, because of their name, are left out."""
        return {kind: sorted(p.name for p in folder.iterdir() if p.is_dir() and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,59}", p.name))
                for kind, folder in (("homes", self.homes), ("work", self.works))}

    # ------------------------------------------------------------------ files that people attach

    def attached(self, instance_id: str) -> list[dict[str, Any]]:
        """The oldest first."""
        folder = self.attachments / self.get(instance_id)["id"]
        files = [(p.stat(), p.name) for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")] if folder.is_dir() else []
        return [{"name": name, "path": f"{ATTACHED}/{name}", "size": stat.st_size} for stat, name in sorted(files, key=lambda f: (f[0].st_mtime_ns, f[1]))]

    async def attach(self, instance_id: str, files: list[tuple[str, BinaryIO]]) -> list[dict[str, Any]]:
        """Stores files where the agent can read them, but not change them. If there is one with the same name, the new one gets another."""
        instance = self.get(instance_id)
        folder = self.attachments / instance_id
        try:
            code, _ = await self.docker.run(self.container(instance), ["test", "-d", ATTACHED])
        except DockerError as e:
            if e.status not in (404, 409):  # those: it isn't running, and gets the folder when it starts
                raise
            code = 0
        if code:
            raise Conflict("This instance was started before files could be attached. Start it again once, then it can get them")
        made = []
        async with self._locks[instance_id]:
            folder.mkdir(parents=True, exist_ok=True)
            try:
                for given, source in files:
                    made.append(await asyncio.to_thread(_store, folder, file_name(given), source))
            except BaseException:  # all or nothing
                for name in made:
                    (folder / name).unlink(missing_ok=True)
                raise
        return [f for f in self.attached(instance_id) if f["name"] in made]

    def detach(self, instance_id: str, name: str) -> None:
        self._attached_one(instance_id, name)
        (self.attachments / instance_id / name).unlink(missing_ok=True)

    def _attached_one(self, instance_id: str, name: str) -> str:
        """Where the agent finds it."""
        found = next((f["path"] for f in self.attached(instance_id) if f["name"] == name), None)
        if found is None:
            raise NotFound(f"No file called {name} is attached")
        return found

    # ------------------------------------------------------------------ containers

    @staticmethod
    def container(instance: dict[str, Any]) -> str:
        return f"ai-studio-code-{instance['id']}"

    async def states(self) -> dict[str, str]:
        """running, restarting or stopped"""
        found = await self.docker.call("GET", "/containers/json", params={"all": "true", "filters": json.dumps({"label": [LABEL]})})
        return {c["Labels"][LABEL]: c["State"] if c["State"] in ("running", "restarting") else "stopped" for c in found or []}

    async def problem(self, kind: str = "code") -> str | None:
        """Why no instance can be started, if so."""
        image, service = self.images[kind]
        try:
            await self.docker.call("GET", f"/images/{image}/json")
        except DockerError as e:
            return f"The image of the agents is missing. Build it with: docker compose build {service}" if e.status == 404 else str(e)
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
            env["AGENT_PROMPT"] = with_files(prompt, [f["path"] for f in self.attached(instance["id"])])
        if instance.get("game"):  # for the program studio, which asks the Godot service: see relay.py
            env |= {"AI_STUDIO_URL": relay, "AI_STUDIO_TOKEN": token}
        reverse = bool(instance.get("reverse"))
        if reverse:
            env |= rea.environment(setup, self.settings.ghidra_memory, self.settings.ghidra_minutes)
        for part, value in (("NAME", setup.git_name), ("EMAIL", setup.git_email)):
            if value:
                env |= {f"GIT_AUTHOR_{part}": value, f"GIT_COMMITTER_{part}": value}
        local = provider == "local"
        model = LOCAL if local else setup.model
        context = self.settings.chat_context if local else setup.context

        if setup.offline:  # so that they don't wait for what they can't reach
            env |= {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "OPENCODE_DISABLE_MODELS_FETCH": "1"}

        if setup.cli == "claude":
            if reverse and context and context < SMALL:  # longer answers of a tool become a file
                env["MAX_MCP_OUTPUT_TOKENS"] = str(context // 6)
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
            readable = (ATTACHED, rea.TARGETS, rea.ANALYSIS) if reverse else (ATTACHED,)
            config: dict[str, Any] = {"$schema": "https://opencode.ai/config.json", "autoupdate": False,
                                      "permission": {"external_directory": {f"{folder}/**": "allow" for folder in readable}}}
            if reverse:
                more = rea.for_opencode(self.settings.ghidra_minutes)
                config |= more | {"permission": config["permission"] | more["permission"]}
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

    def _place(self, instance: dict[str, Any]) -> tuple[str, list[tuple[Path, str, bool]]]:
        """Where it works, and the folders it gets for that: here, there, and whether it can only read them. It has a path of its own,
        because the agents remember conversations by it."""
        if game := instance.get("game"):
            folder = self.games / game
            if not (folder / "project").is_dir():
                raise Conflict(f"There is no game in games/{game}")
            # With its versions, which only the Godot service writes. The game's .git says that they are there.
            return f"/work/games/{game}", [(folder / "project", f"/work/games/{game}", False), (folder / "history.git", "/work/games/history.git", True)]
        if project := instance.get("reverse"):
            folder = self.projects / project
            if not (folder / "work").is_dir():
                raise Conflict(f"There is no project in reverse/{project}")
            for name in ("targets", "analysis"):
                self._own(folder / name)
            return f"/work/reverse/{project}", [(folder / "work", f"/work/reverse/{project}", False), (folder / "targets", rea.TARGETS, True), (folder / "analysis", rea.ANALYSIS, False)]
        work = self.works / instance["work"]
        self._own(work)
        return f"/work/{instance['work']}", [(work, f"/work/{instance['work']}", False)]

    async def start(self, instance_id: str) -> None:
        """In a new container, also if one is running: with the image and the setup as they are now. All that matters is in the folders."""
        instance = self.get(instance_id)
        async with self._locks[instance_id]:
            kind = kind_of(instance)
            if problem := await self.problem(kind):
                raise DockerError(problem, 503)
            place, work = self._place(instance)
            home, attached = self.homes / instance["home"], self.attachments / instance_id
            self._own(home)
            attached.mkdir(parents=True, exist_ok=True)
            mounts = [(home, "/home/agent", False), *work, (attached, ATTACHED, True)]
            host: dict[str, Any] = {
                "Mounts": [{"Type": "bind", "Source": await self._outside_path(folder), "Target": target} | ({"ReadOnly": True} if fixed else {})
                           for folder, target, fixed in mounts],
                "NetworkMode": self.settings.offline_network if instance["setup"].get("offline") else self.settings.network, "RestartPolicy": {"Name": "unless-stopped"},
                "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"], "PidsLimit": 4096,
            }
            if self.memory:
                host |= {"Memory": self.memory, "MemorySwap": self.memory}
            await self._remove(instance)
            name = self.container(instance)
            await self.docker.call("POST", "/containers/create", params={"name": name}, json={
                "Image": self.images[kind][0], "Hostname": instance["work"][:60].strip(".-_").replace("_", "-").replace(".", "-") or "agent",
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

    async def input(self, instance_id: str, text: str, enter: bool, key: str | None, attachments: list[str] | None = None) -> None:
        instance = self.get(instance_id)
        if attachments:
            paths = [self._attached_one(instance_id, name) for name in attachments]
            if instance["setup"]["cli"] == "shell":  # as if somebody had dropped them onto the terminal
                text = " ".join([*([text] if text else []), *map(shlex.quote, paths)])
            else:
                text = with_files(text, paths)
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
        """Whether an address is in one of the agents' networks. They must not reach the API: it could give one the others' terminals."""
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return True  # better than letting someone in
        if ip.is_loopback:
            return False
        if self._agents is None:
            found = []
            for name in (self.settings.network, self.settings.offline_network):
                network = await self.docker.call("GET", f"/networks/{name}")
                subnets = [c["Subnet"] for c in (network.get("IPAM") or {}).get("Config") or [] if c.get("Subnet")]
                if not subnets:
                    raise DockerError(f"The network {name} has no addresses")
                found += [ipaddress.ip_network(s, strict=False) for s in subnets]
            self._agents = found
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return any(ip.version == net.version and ip in net for net in self._agents)
