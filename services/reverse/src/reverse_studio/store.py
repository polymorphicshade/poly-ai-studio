"""The projects. Each has a folder:

    targets/        the files to look into. The agent can only read them
    work/           where the agent works, and writes down what it finds. Nothing in it is trusted
    analysis/       what Ghidra has found out about the targets, so that it doesn't have to begin again
    project.json    what else there is to know about it"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .files import NotFound, remove
from .models import slug

log = logging.getLogger("uvicorn.error")
GUIDE = Path(__file__).with_name("guide.md")
FINDINGS = "findings.md"  # the guide says so


class Store:
    """Projects stay in memory as they are in the files. Only the event loop's thread changes them."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._used = folder / ".used"  # the names of deleted projects: the agents remember what was said about a folder with that name
        self._projects: dict[str, dict[str, Any]] = {}
        for file in folder.glob("*/project.json"):
            try:
                project = json.loads(file.read_text("utf-8"))
                if project["id"] != file.parent.name:
                    raise ValueError("it is about another folder")
                self._projects[project["id"]] = {"agent": None, "question": ""} | {k: project[k] for k in ("id", "name", "created", "updated", "agent", "question") if k in project}
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("%s can't be read and is left out: %s", file, e)

    def list(self) -> list[dict[str, Any]]:
        return sorted(self._projects.values(), key=lambda p: p["updated"], reverse=True)

    def get(self, project_id: str) -> dict[str, Any]:
        if project_id not in self._projects:
            raise NotFound("No such project")
        return self._projects[project_id]

    def targets(self, project: dict[str, Any]) -> Path:
        return self.folder / project["id"] / "targets"

    def work(self, project: dict[str, Any]) -> Path:
        return self.folder / project["id"] / "work"

    def create(self, name: str, question: str) -> dict[str, Any]:
        """Its ID is the name of its folder, which people may want to find."""
        base, now = slug(name), time.time()
        taken = {*self._projects, *(self._used.read_text("utf-8").split() if self._used.exists() else ())}
        project_id = next(i for i in (base, *(f"{base}-{n}" for n in range(2, 10_000))) if i not in taken and not (self.folder / i).exists())
        project = {"id": project_id, "name": name, "created": now, "updated": now, "agent": None, "question": question}
        place = self.folder / project_id
        try:
            for part in ("targets", "work", "analysis"):
                (place / part).mkdir(parents=True)
            work = place / "work"
            (work / "AGENTS.md").write_text(GUIDE.read_text("utf-8").replace("{name}", name), "utf-8", newline="\n")
            (work / "CLAUDE.md").write_text("@AGENTS.md\n", "utf-8", newline="\n")
            self._projects[project_id] = project
            self.save(project)
        except BaseException:
            self._projects.pop(project_id, None)
            remove(place)
            raise
        return project

    def save(self, project: dict[str, Any]) -> None:
        if self._projects.get(project["id"]) is not project:
            return  # deleted in the meantime
        project["updated"] = time.time()
        file = self.folder / project["id"] / "project.json"
        part = file.with_suffix(".part")
        part.write_text(json.dumps(project, indent=1), "utf-8")
        os.replace(part, file)

    def forget(self, project_id: str) -> Path:
        """Returns its folder, which is still there."""
        self.get(project_id)
        with open(self._used, "a", encoding="utf-8") as f:
            f.write(f"{project_id}\n")
        del self._projects[project_id]
        return self.folder / project_id
