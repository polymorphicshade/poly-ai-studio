"""What happens to a project, with the Code service, which runs its agent."""

from __future__ import annotations

import asyncio
from typing import Any, BinaryIO

from . import files
from .config import Settings
from .gateway import Gateway, GatewayError
from .models import NewProject, file_name
from .store import FINDINGS, Store

INSTANCES = "/api/code/instances"
HOME = "reverse"  # not the one that the Code tab's instances share: what is in a target can try to steer an agent, and there are sign-ins in that one
LONGEST = 2 * 2**20  # bytes of the findings that are shown
BEGIN = """Read AGENTS.md first: it says how to work here. The files to look into are in /targets. Then answer this, and write what you find into findings.md.

{question}"""


class Studio:
    def __init__(self, config: Settings, transport: Any = None):
        self.store = Store(config.data_dir)
        self.gateway = Gateway(config.gateway_url, transport)

    async def close(self) -> None:
        await self.gateway.close()

    async def create(self, new: NewProject) -> tuple[dict[str, Any], str | None]:
        """The project, and why it has no agent, if that didn't work."""
        project, error = self.store.create(new.name, new.question), None
        if new.agent is not None:
            try:
                error = await self.hire(project, new.agent, new.start)
            except GatewayError as e:
                error = str(e)
        return project, error

    async def hire(self, project: dict[str, Any], agent: dict[str, Any], start: bool = True) -> str | None:
        """Has the Code service start an agent for this project, instead of the one there was. Returns why it isn't running, if so."""
        before = project["agent"]
        signs_in = agent.get("provider") == "own" and agent.get("cli") != "shell"
        wanted = {"home": HOME, "offline": not signs_in} | {k: v for k, v in agent.items() if k not in ("work", "clone", "game")}
        prompt = BEGIN.format(question=project["question"]) if project["question"] else ""
        made = await self.gateway.json("POST", INSTANCES, json=wanted | {"name": project["name"], "reverse": project["id"], "prompt": prompt, "start": start})
        project["agent"] = made["id"]
        self.store.save(project)
        await self._dismiss(before)
        return made.get("error")

    async def _dismiss(self, agent: str | None) -> None:
        try:
            if agent:
                await self.gateway.ask("DELETE", f"{INSTANCES}/{agent}")
        except GatewayError as e:
            if e.status != 404:
                raise

    async def delete(self, project_id: str) -> None:
        await self._dismiss(self.store.get(project_id)["agent"])  # first: it would go on writing into the folder
        await asyncio.to_thread(files.remove, self.store.forget(project_id))

    # ------------------------------------------------------------------ files

    async def add(self, project: dict[str, Any], given: list[tuple[str, BinaryIO]]) -> list[str]:
        folder, made = self.store.targets(project), []
        try:
            for name, source in given:
                made.append(await asyncio.to_thread(files.stored, folder, file_name(name), source))
        except BaseException:  # all or nothing
            for name in made:
                (folder / name).unlink(missing_ok=True)
            raise
        self.store.save(project)
        return made

    def findings(self, project: dict[str, Any]) -> str:
        try:
            with files.opened(self.store.work(project), FINDINGS) as f:
                return f.read(LONGEST).decode("utf-8", "replace")
        except files.NotFound:
            return ""

    async def shown(self, project: dict[str, Any]) -> dict[str, Any]:
        targets, made = await asyncio.gather(*(asyncio.to_thread(files.listed, folder) for folder in (self.store.targets(project), self.store.work(project))))
        return project | {"targets": [f for f in targets if not f["path"].startswith(".")], "files": made}  # those are on their way
