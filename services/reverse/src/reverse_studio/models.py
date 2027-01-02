from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]*$")]


class NewProject(BaseModel):
    name: Name
    question: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20_000)] = Field("", description="What to find out. The agent begins with this")
    agent: dict[str, Any] | None = Field(None, description="Who does it: cli, provider, model and so on, as in POST /api/code/instances. Without `offline`, it only reaches its model, unless it has to sign in by itself. Empty: nobody yet")
    start: bool = Field(True, description="Let the agent begin at once. false: to give the project its files first, and then POST /api/code/instances/{agent}/start")


class ChangeProject(BaseModel):
    name: Name


def slug(name: str) -> str:
    """For folders."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "project"


def file_name(given: str) -> str:
    """A name without anything that a shell or an agent could take for something else."""
    name = re.sub(r"[^\w.()+-]+", "-", given.replace("\\", "/").rpartition("/")[2]).strip("-").lstrip(".-")
    stem, dot, end = name.rpartition(".")
    return (f"{stem[:80]}{dot}{end[:20]}" if stem else name[:80]) or "file"
